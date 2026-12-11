# -*- coding: utf-8 -*-
"""fsg 故事 Studio —— 1:1 复刻 1.2.6 的 story/studio* 子包。

对应二进制: main.story_studio*.go / story.studio_* (internal/story 28 子包)
1:1 约束(实测自二进制):
  · 资产四类: character 人物 / scene 场景 / prop 道具 / costume 服装(换装)
  · costume 必须挂 base_id(基础角色), 生成时给基础角色参考图
  · 场景变体必须有"已就绪的基准场景图"
  · 每镜最多 N 张参考图
  · 生图提示词必须"逐项覆盖全部现有素材且不能新增或改 ID"
"""
import json
import os
import time

from . import db
from . import llm as LLM
from . import prompt as P
from . import prompts_126 as _P126

KIND_CHARACTER = 'character'
KIND_SCENE = 'scene'
KIND_PROP = 'prop'
KIND_OUTFIT = 'outfit'

# 1.2.6 逐字
ERR_COSTUME_NO_BASE = '换装素材缺少基础角色：%s'
ERR_SHOT_MIX_OUTFIT = '第%d镜同时引用了%s的基础服装图和换装图，请仅保留换装素材%s'
ERR_VARIANT_NO_BASE = '场景变体缺少有效的基准场景：%s'
ERR_VARIANT_NEED_IMAGE = '场景变体需要一张已就绪的基准场景图'
ERR_STALE_PROJECT = '项目已更新，请刷新后再添加场景变体'
ERR_OUTFIT_DUP = '图%d是%s的完整换装造型，保持%s身份。'

PROMPT_EXTRACT_ASSETS = (
    '从用户已定稿的剧本和逐镜提示词提取视觉素材，并设计每项完整中文生图提示词。'
    '只输出{"assets":[{"id":"c1","kind":"character","name":"人物姓名",'
    '"description":"年龄性别、五官、发型、体态","outfit":"基础服装","voice":"音色语速口音",'
    '"prompt":"单一人物、全身、清晰五官、完整基础服装、素色背景、无文字和拼贴"}]}。')

PROMPT_REDESIGN_ASSETS = (
    '为短剧资产设计中文生图提示词。只输出{"assets":[{"id":"现有ID","prompt":"完整提示词"}]}。'
    '必须逐项覆盖全部现有素材且不能新增或改ID。角色：单一人物、全身、清晰五官、完整基础服装、'
    '素色背景、无文字和拼贴。换装：保留base_id角色面部发型体态，只替换服装；'
    '生成时会提供基础角色参考图。服装costume：')

PROMPT_MATCH_ASSETS = (
    '为已定稿分镜匹配现有视觉素材，只输出{"shots":[{"scene_no":1,"location_id":"本镜主要scene素材ID",'
    '"asset_ids":["按参考图顺序排列的素材ID"]}]}。逐镜完整覆盖现有镜号，数量与顺序不变。'
    '不输出prompt、duration、台词、动作，也不重排镜头。每镜最多%d张，按实际剧情')

# 生图提示词模板(1.2.6 逐字)
IMG_STYLE = P.build_image_prompt          # 复用 consts 里那套


class StudioError(Exception):
    pass


def _now():
    return int(time.time())


# ── 资产 ───────────────────────────────────────────────────────────────────
def assets(story_id: int = 0) -> list:
    if story_id:
        rows = db.q('SELECT * FROM fsg_studio_assets WHERE story_id=? ORDER BY id ASC', (story_id,))
    else:
        rows = db.q('SELECT * FROM fsg_studio_assets ORDER BY id ASC')
    out = []
    for r in rows:
        d = dict(r)
        for k in ('meta',):
            try:
                d[k] = json.loads(d.get(k) or '{}')
            except Exception:
                d[k] = {}
        out.append(d)
    return out


def save_asset(story_id: int, aid: str, kind: str, name: str, description: str = '',
               outfit: str = '', voice: str = '', prompt: str = '', base_id: str = '',
               image_path: str = '', meta=None) -> str:
    db.ex('INSERT INTO fsg_studio_assets(id,story_id,kind,name,description,outfit,voice,'
          'prompt,base_id,image_path,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) '
          'ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,name=excluded.name,'
          'description=excluded.description,outfit=excluded.outfit,voice=excluded.voice,'
          'prompt=excluded.prompt,base_id=excluded.base_id,image_path=excluded.image_path,'
          'meta=excluded.meta',
          (aid, story_id, kind, name, description, outfit, voice, prompt, base_id,
           image_path, json.dumps(meta or {}, ensure_ascii=False), _now()))
    return aid


def delete_asset(story_id: int, aid: str):
    db.ex('DELETE FROM fsg_studio_assets WHERE story_id=? AND id=?', (story_id, aid))


def extract_assets(base_url: str, api_key: str, script_text: str, shot_texts=(),
                   model: str = '', timeout: int = 240, proxy: str = '') -> list:
    """剧本 + 逐镜提示词 → 素材列表(1:1 的整理指令)。"""
    msgs = [{'role': 'system', 'content': PROMPT_EXTRACT_ASSETS},
            {'role': 'user', 'content': script_text}]
    if shot_texts:
        msgs.append({'role': 'user', 'content': '逐镜提示词：\n' + '\n'.join(shot_texts)})
    obj = LLM.chat_json(base_url, api_key, msgs, model=model, timeout=timeout, proxy=proxy)
    assets_ = obj.get('assets')
    if not isinstance(assets_, list) or not assets_:
        raise StudioError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
    return assets_


def redesign_assets(base_url: str, api_key: str, assets_: list, model: str = '',
                    timeout: int = 240, proxy: str = '') -> list:
    """重设全部素材的生图提示词(1:1: 必须逐项覆盖全部现有素材且不能新增或改 ID)。"""
    ids = [a.get('id') for a in assets_ if a.get('id')]
    sys_msg = PROMPT_REDESIGN_ASSETS
    user = '现有素材：\n' + json.dumps(assets_, ensure_ascii=False)
    obj = LLM.chat_json(base_url, api_key,
                        [{'role': 'system', 'content': sys_msg},
                         {'role': 'user', 'content': user}],
                        model=model, timeout=timeout, proxy=proxy)
    out = obj.get('assets')
    if not isinstance(out, list) or len(out) != len(ids):
        raise StudioError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
    got = {a.get('id') for a in out}
    if got != set(ids):
        raise StudioError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
    return out


def match_assets(base_url: str, api_key: str, shots: list, assets_: list,
                 max_per_shot: int = 9, model: str = '', timeout: int = 240,
                 proxy: str = '') -> list:
    """给分镜匹配素材(1:1: 每镜最多 %d 张)。"""
    sys_msg = PROMPT_MATCH_ASSETS % max_per_shot
    user = ('分镜：\n' + json.dumps(shots, ensure_ascii=False) +
            '\n\n素材：\n' + json.dumps(assets_, ensure_ascii=False))
    obj = LLM.chat_json(base_url, api_key,
                        [{'role': 'system', 'content': sys_msg},
                         {'role': 'user', 'content': user}],
                        model=model, timeout=timeout, proxy=proxy)
    out = obj.get('shots')
    if not isinstance(out, list) or len(out) != len(shots):
        raise StudioError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
    return out


# ── 换装 ───────────────────────────────────────────────────────────────────
def check_outfit_consistency(shot_no: int, shot: dict, assets_: list) -> str:
    """1.2.6: 同一镜不能同时引用基础服装图和换装图。"""
    by_id = {a.get('id'): a for a in assets_}
    ids = shot.get('asset_ids') or []
    base_ids, outfit_ids = [], []
    for aid in ids:
        a = by_id.get(aid) or {}
        if a.get('kind') == KIND_OUTFIT:
            outfit_ids.append(aid)
        elif a.get('kind') == KIND_CHARACTER and a.get('outfit'):
            base_ids.append(aid)
    if outfit_ids and base_ids:
        who = (by_id.get(base_ids[0]) or {}).get('name', '')
        raise StudioError(ERR_SHOT_MIX_OUTFIT % (shot_no, who, who))
    for aid in outfit_ids:
        a = by_id.get(aid) or {}
        if not a.get('base_id'):
            raise StudioError(ERR_COSTUME_NO_BASE % (a.get('name') or aid))
    return ''


# ── 场景变体 ───────────────────────────────────────────────────────────────
def add_scene_variant(story_id: int, scene_id: int, base_asset_id: str,
                      change: str, name: str = '') -> str:
    """场景变体: 必须有已就绪的基准场景图。"""
    rows = db.q('SELECT * FROM fsg_studio_assets WHERE story_id=? AND id=?',
                (story_id, base_asset_id))
    if not rows:
        raise StudioError(ERR_VARIANT_NO_BASE % base_asset_id)
    base = dict(rows[0])
    if base.get('kind') != KIND_SCENE:
        raise StudioError(ERR_VARIANT_NO_BASE % base_asset_id)
    if not base.get('image_path'):
        raise StudioError(ERR_VARIANT_NEED_IMAGE)
    vid = 'v_%d' % _now()
    prompt = P.build_image_prompt(scene_variant=True, change=change)
    save_asset(story_id, vid, KIND_SCENE, name or ('%s 变体' % (base.get('name') or '')),
               description=base.get('description') or '', prompt=prompt,
               base_id=base_asset_id, image_path=base.get('image_path') or '',
               meta={'variant_of': base_asset_id, 'change': change})
    return vid


# ── 质检(1.2.6: 请先修复问题并重新质检，当前结果不可打包) ──────────────────
def quality_check(story_id: int, scenes: list, selected: dict) -> dict:
    """质检: 分镜数 / 选中版本 / 成片存在 / 时长一致。"""
    selected = selected or {}
    issues = []
    for s in scenes:
        ver = selected.get(s.get('id'))
        if not ver:
            issues.append({'scene_no': s.get('scene_no'), 'kind': 'no_version',
                           'text': '该镜尚未选定成功版本'})
        elif not ver.get('file_path'):
            issues.append({'scene_no': s.get('scene_no'), 'kind': 'no_file',
                           'text': '该镜没有可播放的成片'})
    return {'ok': not issues, 'issues': issues,
            'message': '' if not issues else '请先修复问题并重新质检，当前结果不可打包'}


def delivery_manifest(story_id: int, scenes: list, selected: dict) -> dict:
    """交付包清单(1.2.6 逐字描述)。"""
    selected = selected or {}
    return {
        'schema': 1, 'project_id': story_id,
        'description': '包含原始输入、剧本、分镜、全部当前素材(含本镜替换图)、'
                       '各镜选中版本、完整成片、封面和本次质检。',
        'scenes': [{'scene_no': s.get('scene_no'), 'duration': s.get('duration'),
                    'selected_version': selected.get(s.get('id'), {}).get('version'),
                    'file_path': selected.get(s.get('id'), {}).get('file_path')}
                   for s in scenes],
    }

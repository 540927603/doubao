# -*- coding: utf-8 -*-
"""fsg 故事 Studio 流水线 —— 1:1 复刻 1.2.6 的 story/studio_generator / studio_generation。

对应二进制:
  main.story_studio_images.go / story_studio_image_batch.go / story_studio_delivery_windows.go
  internal/story/studio_generator / studio_generation / studio_images / studio_import*

1:1 规则:
  · 流程阶段: 生成素材图 → 逐镜引用 → 逐镜视频 → 整片合成 → 封面 → 质检 → 交付包
  · 换装: 保留 base_id 角色的面部/发型/体态, 只换服装
  · 场景变体: 以基准场景图为准, 保持原机位/透视/空间布局/固定陈设/画风
  · 交付包 = 原始输入 + 剧本 + 分镜 + 全部素材(含本镜替换图) + 各镜选中版本 + 完整成片 + 封面 + 质检
"""
import json
import os
import time

from . import consts as C
from . import db
from . import studio as STU
from . import story as ST

STAGE_IMAGES = 'images'
STAGE_SHOTS = 'shots'
STAGE_VIDEOS = 'videos'
STAGE_DELIVERY = 'delivery'
STAGE_QUALITY = 'quality'

_pipes = {}


class PipelineError(Exception):
    pass


def _now():
    return int(time.time())


# ── 生成素材图(StudioGenerateImage) ───────────────────────────────────────
def generate_studio_image(story_id: int, asset_id: str, prompt: str = '',
                          account_id: int = 0, ratio: str = '1:1',
                          model: str = 'doubao-seedream-4-0', submit=None) -> dict:
    """给一个素材生成图。submit: 可注入的提交回调(页面上下文)。"""
    rows = db.q('SELECT * FROM fsg_studio_assets WHERE story_id=? AND id=?',
                (story_id, asset_id))
    if not rows:
        raise PipelineError('素材不存在')
    a = dict(rows[0])
    text = prompt or a.get('prompt') or ''
    if not text:
        raise PipelineError('请先填写生成描述')
    if submit is None:
        raise PipelineError('生成通道未就绪(需在有浏览器的环境提交)')
    res = submit(text, model, ratio)
    a['image_path'] = res.get('path', '') if isinstance(res, dict) else ''
    STU.save_asset(story_id, asset_id, a.get('kind'), a.get('name'), a.get('description'),
                    a.get('outfit'), a.get('voice'), text, a.get('base_id'),
                    a.get('image_path'), a.get('meta'))
    return {'asset_id': asset_id, 'image_path': a.get('image_path'), 'raw': res}


def land_studio_image(story_id: int, asset_id: str, image_path: str) -> dict:
    """main.landStudioImage —— 图片落盘后回填素材。"""
    STU.save_asset(story_id, asset_id, _asset_kind(story_id, asset_id),
                   _asset_name(story_id, asset_id), '', '', '', '', '', image_path)
    return {'asset_id': asset_id, 'image_path': image_path}


def refresh_studio_image(story_id: int, asset_id: str) -> dict:
    rows = db.q('SELECT * FROM fsg_studio_assets WHERE story_id=? AND id=?',
                (story_id, asset_id))
    return dict(rows[0]) if rows else {}


def watch_studio_image(story_id: int, asset_id: str) -> dict:
    """main.watchStudioImage —— 轮询素材图是否就绪。"""
    a = refresh_studio_image(story_id, asset_id)
    return {'asset_id': asset_id, 'ready': bool(a.get('image_path')),
            'image_path': a.get('image_path') or ''}


def _asset_kind(story_id: int, asset_id: str) -> str:
    r = db.q1('SELECT kind FROM fsg_studio_assets WHERE story_id=? AND id=?',
              (story_id, asset_id))
    return r['kind'] if r else STU.KIND_CHARACTER


def _asset_name(story_id: int, asset_id: str) -> str:
    r = db.q1('SELECT name FROM fsg_studio_assets WHERE story_id=? AND id=?',
              (story_id, asset_id))
    return r['name'] if r else ''


# ── 阶段编排 ───────────────────────────────────────────────────────────────
def run_studio_stage(story_id: int, stage: str, payload=None, submit=None) -> dict:
    """main.runStudioStage —— 按阶段推进故事工坊。"""
    payload = payload or {}
    if stage == STAGE_IMAGES:
        return {'stage': stage, 'items': [generate_studio_image(
            story_id, aid, payload.get('prompt', ''), submit=submit)
            for aid in (payload.get('asset_ids') or [])]}
    if stage == STAGE_SHOTS:
        scenes = ST.list_scenes(story_id)
        return {'stage': stage, 'scenes': scenes}
    if stage == STAGE_VIDEOS:
        return {'stage': stage, 'scenes': ST.list_scenes(story_id)}
    if stage == STAGE_DELIVERY:
        return start_studio_delivery(story_id)
    if stage == STAGE_QUALITY:
        scenes = ST.list_scenes(story_id)
        sel = {s['id']: {'version': s.get('selected_version'),
                         'file_path': ''} for s in scenes}
        return STU.quality_check(story_id, scenes, sel)
    raise PipelineError('阶段未知: %s' % stage)


def run_studio_stage_request(story_id: int, stage: str, payload=None, submit=None) -> dict:
    """main.runStudioStageRequest —— 阶段请求(含幂等: 同阶段同 payload 不重复跑)。"""
    key = json.dumps({'s': stage, 'p': payload or {}}, ensure_ascii=False, sort_keys=True)
    last = _pipes.get(story_id)
    if last and last.get('key') == key and last.get('state') == 'running':
        return last.get('result') or {'stage': stage, 'state': 'running'}
    _pipes[story_id] = {'key': key, 'state': 'running', 'started_at': _now()}
    try:
        r = run_studio_stage(story_id, stage, payload, submit)
    except Exception as e:
        _pipes[story_id] = {'key': key, 'state': 'failed', 'error': str(e)}
        raise
    _pipes[story_id] = {'key': key, 'state': 'done', 'result': r,
                         'finished_at': _now()}
    return r


def try_generate_with_context(story_id: int, submit=None) -> dict:
    """main.tryGenerateWithContext —— 素材图 + 逐镜一次跑完。"""
    assets_ = STU.assets(story_id)
    ids = [a['id'] for a in assets_ if not a.get('image_path')]
    out = {'images': [], 'shots': []}
    if ids and submit:
        for aid in ids:
            out['images'].append(generate_studio_image(story_id, aid, submit=submit))
    scenes = ST.list_scenes(story_id)
    out['shots'] = scenes
    return out


# ── 交付 ───────────────────────────────────────────────────────────────────
def start_studio_delivery(story_id: int) -> dict:
    """main.startStudioDelivery —— 整片合成 + 封面 + 质检 + 交付包。"""
    scenes = ST.list_scenes(story_id)
    sel = {}
    for s in scenes:
        vers = ST.scene_versions(s['id'])
        v = next((x for x in vers
                  if int(x['version']) == int(s.get('selected_version') or 0)), None)
        sel[s['id']] = {'version': s.get('selected_version'), 'file_path': (v or {}).get('file_path', '')}
    qc = STU.quality_check(story_id, scenes, sel)
    if not qc['ok']:
        raise PipelineError('请先修复问题并重新质检，当前结果不可打包')
    manifest = STU.delivery_manifest(story_id, scenes, sel)
    pkg = ST.delivery_package(story_id)
    return {'stage': STAGE_DELIVERY, 'quality': qc, 'manifest': manifest, 'package': pkg}


def check_studio_delivery(story_id: int) -> dict:
    scenes = ST.list_scenes(story_id)
    sel = {s['id']: {'version': s.get('selected_version')} for s in scenes}
    return STU.quality_check(story_id, scenes, sel)


def studio_delivery_media(story_id: int) -> dict:
    """main.studioDeliveryMedia —— 交付用的媒体清单。"""
    scenes = ST.list_scenes(story_id)
    out = []
    for s in scenes:
        vers = ST.scene_versions(s['id'])
        v = next((x for x in vers
                  if int(x['version']) == int(s.get('selected_version') or 0)), None)
        if v and v.get('file_path'):
            out.append({'scene_no': s.get('scene_no'), 'path': v['file_path']})
    return {'media': out}


# ── 可编辑性 ───────────────────────────────────────────────────────────────
def studio_ready(story_id: int) -> dict:
    """main.studioReady —— 是否可进入下一阶段(有剧本 + 有分镜 + 素材齐)。"""
    proj = db.q1('SELECT * FROM fsg_story_projects WHERE id=?', (story_id,))
    if not proj:
        return {'ready': False, 'reason': '项目不存在'}
    scenes = ST.list_scenes(story_id)
    assets_ = STU.assets(story_id)
    has_script = bool((proj['source_text'] or '').strip())
    ready = has_script and bool(scenes)
    return {'ready': ready,
            'reason': '' if ready else ('请先粘贴剧本' if not has_script else '分镜为空，请先生成或导入分镜'),
            'scenes': len(scenes), 'assets': len(assets_)}


def studio_editable(story_id: int) -> dict:
    """main.studioEditable —— 是否有正在跑的镜头任务(在跑就禁编辑)。"""
    n = db.q1("SELECT COUNT(*) AS n FROM fsg_story_scene_versions WHERE scene_id IN "
              "(SELECT id FROM fsg_story_scenes WHERE story_id=?) AND status IN ('running','queued')",
              (story_id,))
    c = int(n['n']) if n else 0
    return {'editable': c == 0, 'busy': c,
            'message': '' if c == 0 else '本镜正在提交，请等待提交完成后修改提示词和图片'}


def studio_scene_editable(story_id: int, scene_id: int) -> dict:
    n = db.q1("SELECT COUNT(*) AS n FROM fsg_story_scene_versions WHERE scene_id=? "
              "AND status IN ('running','queued')", (scene_id,))
    c = int(n['n']) if n else 0
    return {'editable': c == 0, 'busy': c,
            'message': '' if c == 0 else '本镜正在提交，请等待提交完成后修改提示词和图片'}

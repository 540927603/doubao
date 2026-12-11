# -*- coding: utf-8 -*-
"""fsg 故事工坊 —— 1:1 复刻 1.2.6 的 story 模块(核心链路)。

对应二进制:
  doubao-video/internal/story/* (28 个子包)
  main.story_studio.go / story_compose_windows.go / story_download_windows.go
  main.story_full_watermark_windows.go / story_studio_delivery_windows.go

1:1 约束(实测自二进制):
  · 逐镜提示词 15 段模板  → prompt.build_shot_prompt
  · 台词必须逐字保留:
      提取的台词不是原文原句：%s
      第%d句台词与正文原句不一致
      分镜台词核对未通过：已引用%d句，缺失%d句，重复%d句。首个问题：%s。
        全部缺失编号：[%s]；全部重复编号：[%s]。请逐项修正全部编号，完整保留原句与顺序
  · 剧本上限 2400 字 / 导演备注 300 字
  · 交付包 = 原始输入 + 剧本 + 分镜表 + 素材 + 选中版本 + 成片 + 封面 + 质检
"""
import json
import os
import re
import time

from . import consts as C
from . import db
from . import tools
from . import llm as LLM
from . import prompt as P

MAX_SCRIPT = 2400
MAX_DIRECTOR_NOTES = 300

# 台词抽取: 1.2.6 的正则(逐字)。
# 注: Go RE2 的 \p{Han} 在 Python re 不支持, 等价替换为 CJK 统一表意区 [一-鿿]
RE_DIALOGUE = re.compile(
    r'(?m)'
    r'((?:^[\t ]*[一-鿿A-Za-z][一-鿿A-Za-z0-9·_]{0,19}(?:[（(][^）)\r\n]{0,80}[）]))?'
    r'[\t ]*[：:]'
    r'|(?:说道|说出|说|回答|问|喊道|喊|念出|念|台词|对白|开口)[：:，,\t ]{0,6})'
    r'[\t ]*(?:“([^”\r\n]+)”|"([^"\r\n]+)"|‘([^’\r\n]+)’)'
)

# 画面文字: 1.2.6 的正则(逐字)
RE_SCREEN_TEXT = re.compile(
    r'^(?:标牌|招牌|门牌|路牌|屏幕|画面|封面|标签|告示)(?:上|中|内)?(?:的)?'
    r'(?:显示|写着|写有|印着|印有|标注|可见)?(?:的)?(?:文字|字样|标题)?$')


class StoryError(Exception):
    pass


# ── 项目 ───────────────────────────────────────────────────────────────────
def create_project(name: str, source_text: str = '', source_type: str = 'text') -> int:
    now = int(time.time())
    db.ex('INSERT INTO fsg_story_projects(name,folder_name,folder_path,source_type,source_text,'
          'document_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
          (name, '', '', source_type, source_text, '{}', 'draft', now, now))
    row = db.q1('SELECT id FROM fsg_story_projects ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def list_projects() -> list:
    return [dict(r) for r in db.q('SELECT * FROM fsg_story_projects ORDER BY id DESC')]


def get_project(pid: int) -> dict:
    row = db.q1('SELECT * FROM fsg_story_projects WHERE id=?', (pid,))
    if not row:
        raise StoryError('项目不存在')
    d = dict(row)
    d['scenes'] = list_scenes(pid)
    return d


def delete_project(pid: int):
    db.ex('DELETE FROM fsg_story_scenes WHERE story_id=?', (pid,))
    db.ex('DELETE FROM fsg_story_projects WHERE id=?', (pid,))


def update_document(pid: int, doc: dict):
    db.ex('UPDATE fsg_story_projects SET document_json=?, updated_at=? WHERE id=?',
          (json.dumps(doc, ensure_ascii=False), int(time.time()), pid))


def set_script(pid: int, text: str):
    if len(text or '') > MAX_SCRIPT:
        raise StoryError('本段返回过长，只处理当前分段正文；剧本最多%d字、导演备注最多%d字'
                         % (MAX_SCRIPT, MAX_DIRECTOR_NOTES))
    db.ex('UPDATE fsg_story_projects SET source_text=?, updated_at=? WHERE id=?',
          (text or '', int(time.time()), pid))


# ── 分镜 ───────────────────────────────────────────────────────────────────
def list_scenes(pid: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_story_scenes WHERE story_id=? ORDER BY scene_no ASC', (pid,))]


def add_scene(pid: int, scene_no: int, duration: int = 10, prompt: str = '',
              shot_list=None, characters=None) -> int:
    now = int(time.time())
    db.ex('INSERT INTO fsg_story_scenes(story_id,scene_no,duration,prompt,shot_list_json,'
          'characters_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
          (pid, int(scene_no), int(duration), prompt or '',
           json.dumps(shot_list or [], ensure_ascii=False),
           json.dumps(characters or [], ensure_ascii=False), now, now))
    row = db.q1('SELECT id FROM fsg_story_scenes ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def update_scene(scene_id: int, **fields):
    allowed = ('scene_no', 'duration', 'prompt', 'shot_list_json', 'characters_json',
               'selected_version', 'fail_count', 'manual_handle')
    sets = []
    vals = []
    for k, v in fields.items():
        if k in allowed:
            sets.append('%s=?' % k)
            vals.append(v)
    if not sets:
        return
    vals.append(int(time.time()))
    vals.append(scene_id)
    db.ex('UPDATE fsg_story_scenes SET %s, updated_at=? WHERE id=?' % ', '.join(sets), vals)


def mark_manual(scene_id: int, on: bool = True):
    """1.2.6: 标记人工处理后整片合成被阻止。"""
    update_scene(scene_id, manual_handle=1 if on else 0)


# ── 台词核对(1:1 的硬校验) ─────────────────────────────────────────────────
def extract_dialogues(text: str) -> list:
    """从剧本正文抽台词, 返回 [(说话人, 原句)]。"""
    out = []
    for m in RE_DIALOGUE.finditer(text or ''):
        spk = (m.group(1) or '').strip()
        line = m.group(2) or m.group(3) or m.group(4) or ''
        line = line.strip()
        if line:
            out.append((spk, line))
    return out


def check_dialogue_coverage(original_text: str, rewritten_text: str) -> dict:
    """核对改写稿是否逐字保留了原文台词。

    1.2.6 的报错: 分镜台词核对未通过：已引用%d句，缺失%d句，重复%d句。首个问题：%s。
                   全部缺失编号：[%s]；全部重复编号：[%s]。请逐项修正全部编号，完整保留原句与顺序
    """
    orig = [t for _, t in extract_dialogues(original_text)]
    new = [t for _, t in extract_dialogues(rewritten_text)]
    if not orig:
        return {'ok': True, 'total': 0, 'missing': [], 'duplicated': []}
    missing = []
    duplicated = []
    used = set()
    for i, t in enumerate(orig):
        if t in new:
            used.add(t)
        else:
            missing.append(i)
    counts = {}
    for t in new:
        counts[t] = counts.get(t, 0) + 1
    for t, c in counts.items():
        if c > 1 and t in orig:
            duplicated.append(t)
    ok = not missing and not duplicated
    first = ''
    if missing:
        first = '第%d句台词与正文原句不一致' % (missing[0] + 1)
    elif duplicated:
        first = '提取的台词不是原文原句：%s' % duplicated[0]
    return {
        'ok': ok, 'total': len(orig),
        'missing': [i + 1 for i in missing],
        'duplicated': duplicated,
        'message': '' if ok else (
            '分镜台词核对未通过：已引用%d句，缺失%d句，重复%d句。首个问题：%s。'
            '全部缺失编号：[%s]；全部重复编号：[%s]。请逐项修正全部编号，完整保留原句与顺序'
            % (len(orig) - len(missing), len(missing), len(duplicated), first,
               '，'.join(str(i + 1) for i in missing),
               '，'.join(duplicated))),
    }


# ── 素材整理(LLM) ──────────────────────────────────────────────────────────
ORGANIZE_SYSTEM = (
    '统一视觉风格：%s。\n'
    '只输出JSON，结构：\n'
    '{"scenes":[{"scene_no":1,"duration":10,"prompt":"...","shot_list":[],'
    '"characters":[],"dialogues":[]}],"assets":[]}\n'
    '所有character必须填写description完整外形、outfit完整基础穿着和voice音色参考（性别、音域、语速、口音）；'
    '优先照原稿，没有说明时给出一致的创作建议。character的生图提示词包含基础穿着。'
    '普通穿脱衣服用costume与同一character组合；只有明确需要另一个完整人物造型时才增加outfit，'
    '避免为同一套衣服重复建立多种素材。'
)


def organize_script(base_url: str, api_key: str, script_text: str, visual_style: str = '',
                     model: str = '', timeout: int = 180, proxy: str = '') -> dict:
    """剧本 → 分镜 JSON。返回 1.2.6 的结构。"""
    sys_msg = ORGANIZE_SYSTEM % (visual_style or '东方写实电影, 柔和胶片色彩, 固定人物外形')
    obj = LLM.chat_json(base_url, api_key,
                         [{'role': 'system', 'content': sys_msg},
                          {'role': 'user', 'content': script_text}],
                         model=model, timeout=timeout, proxy=proxy)
    scenes = obj.get('scenes')
    if not isinstance(scenes, list) or not scenes:
        raise StoryError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
    for s in scenes:
        if not isinstance(s, dict):
            raise StoryError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。')
        if not s.get('prompt'):
            raise StoryError('第%d镜缺少完整提示词' % tools.to_int(s.get('scene_no'), 0))
    return obj


def apply_scenes(pid: int, scenes: list):
    """把整理结果落成 fsg_story_scenes。"""
    db.ex('DELETE FROM fsg_story_scenes WHERE story_id=?', (pid,))
    for s in scenes:
        add_scene(pid, int(s.get('scene_no') or 1), tools.to_int(s.get('duration'), 10),
                  str(s.get('prompt') or ''), s.get('shot_list'), s.get('characters'))


# ── 逐镜成片 ───────────────────────────────────────────────────────────────
def build_scene_prompt(scene: dict, visual_style: str = '', scene_continues: bool = False,
                       refs=(), keep_outfit=None, t_start=None, t_end=None,
                       action: str = '', shot_desc: str = '', emotion: str = '',
                       sfx: str = '', voice: str = '', line=None,
                       outfit_only=None) -> str:
    """逐镜提示词(1:1 的 15 段模板)。"""
    shot = dict(scene)
    shot_list = shot.get('shot_list')
    if isinstance(shot_list, str):
        try:
            shot_list = json.loads(shot_list)
        except Exception:
            shot_list = []
    characters = shot.get('characters')
    if isinstance(characters, str):
        try:
            characters = json.loads(characters)
        except Exception:
            characters = []
    speaker = role = text = ''
    if line:
        speaker, role, text = line
    elif shot_list:
        d0 = shot_list[0] if isinstance(shot_list, list) else {}
        if isinstance(d0, dict):
            speaker = d0.get('speaker', '') or ''
            role = d0.get('role', '') or ''
            text = d0.get('text', '') or ''
    return P.build_shot_prompt(
        tools.to_int(shot.get('scene_no'), 1), shot.get('title') or '',
        tools.to_int(shot.get('duration'), 10), scene_continues, visual_style,
        ref_items=refs, keep_outfit=keep_outfit,
        t_start=t_start, t_end=t_end, action=action, shot_desc=shot_desc,
        emotion=emotion, sfx=sfx, voice=voice,
        line_speaker=speaker, line_role=role, line_text=text,
        outfit_only=outfit_only)


def scene_versions(scene_id: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_story_scene_versions WHERE scene_id=? ORDER BY version DESC',
        (scene_id,))]


def add_scene_version(scene_id: int, task_id: int = 0, status: str = 'running',
                      file_path: str = '') -> int:
    row = db.q1('SELECT COALESCE(MAX(version),0) AS v FROM fsg_story_scene_versions '
                'WHERE scene_id=?', (scene_id,))
    ver = int(row['v']) + 1 if row else 1
    now = int(time.time())
    db.ex('INSERT INTO fsg_story_scene_versions(scene_id,version,batch_item_id,task_id,status,'
          'file_path,created_at) VALUES(?,?,0,?,?,?,?)',
          (scene_id, ver, task_id, status, file_path, now))
    r2 = db.q1('SELECT id FROM fsg_story_scene_versions ORDER BY id DESC LIMIT 1')
    return int(r2['id']) if r2 else 0


def select_version(scene_id: int, version: int):
    db.ex('UPDATE fsg_story_scenes SET selected_version=? WHERE id=?', (int(version), scene_id))


# ── 交付包 ─────────────────────────────────────────────────────────────────
def delivery_package(pid: int, out_dir: str = '') -> dict:
    """导出交付包: 项目.json / 分镜.csv / manifest.json(带 SHA256) / 质检.json。

    1.2.6: 包含原始输入、剧本、分镜表、当前素材(含本镜替换图)、各镜选中版本、
            完整成片、封面和本次质检。
    """
    import csv
    import hashlib
    import zipfile
    proj = get_project(pid)
    base = out_dir or os.path.join(os.path.expanduser('~'), '.doubaoclient', 'fsg', 'delivery')
    os.makedirs(base, exist_ok=True)
    stem = '故事_%d' % pid

    proj_json = os.path.join(base, '项目.json')
    with open(proj_json, 'w', encoding='utf-8') as f:
        json.dump(proj, f, ensure_ascii=False, indent=1)

    csv_path = os.path.join(base, '分镜.csv')
    with open(csv_path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['镜号', '标题', '时长', '提示词', '选中版本', '状态', '成片'])
        for s in proj['scenes']:
            vers = scene_versions(s['id'])
            sel = next((v for v in vers if int(v['version']) == int(s.get('selected_version') or 0)), None)
            w.writerow([s.get('scene_no'), '', s.get('duration'), s.get('prompt'),
                        s.get('selected_version'), (sel or {}).get('status', ''),
                        (sel or {}).get('file_path', '')])

    qc_path = os.path.join(base, '质检.json')
    with open(qc_path, 'w', encoding='utf-8') as f:
        json.dump({'project_id': pid, 'scenes': len(proj['scenes']),
                   'manual_scene': [s['scene_no'] for s in proj['scenes']
                                    if int(s.get('manual_handle') or 0)],
                   'checked_at': int(time.time())}, f, ensure_ascii=False, indent=1)

    files = [proj_json, csv_path, qc_path]
    manifest = []
    for p in files:
        data = open(p, 'rb').read()
        manifest.append({'name': os.path.basename(p), 'size': len(data),
                         'sha256': hashlib.sha256(data).hexdigest()})
    man_path = os.path.join(base, 'manifest.json')
    with open(man_path, 'w', encoding='utf-8') as f:
        json.dump({'schema': 1, 'files': manifest}, f, ensure_ascii=False, indent=1)

    zip_path = os.path.join(base, stem + '.zip')
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
        for p in files + [man_path]:
            z.write(p, os.path.basename(p))
    return {'zip': zip_path, 'files': [os.path.basename(p) for p in files + [man_path]],
            'manifest': manifest}

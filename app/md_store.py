# -*- coding: utf-8 -*-
"""短剧/漫剧新版四步工作台 · 本地存储层(md_* 表, 不动旧 sb_*/nv_* 表)。

四步主线:
  1 资产参考图(md_assets + md_asset_variants, 全文分段归纳, 三种出图渠道)
  2 15 秒分镜脚本(md_batches 分批跟踪 + md_shots 固定 duration=15)
  3 逐镜视频(md_shot_videos 多版本并存, active_video_id 指采用版)
  4 干净拼接(md_merge_plans 多方案 + md_merge_history 历史记录)
"""
import json
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
import zipfile

PROJECT_MAX = 200
SHOT_DURATION = 15

SCHEMA = """
CREATE TABLE IF NOT EXISTS md_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'novel',
    source_novel_id INTEGER NOT NULL DEFAULT 0,
    style_key TEXT NOT NULL DEFAULT 'real',
    style_prompt TEXT NOT NULL DEFAULT '',
    ratio TEXT NOT NULL DEFAULT '9:16',
    status TEXT NOT NULL DEFAULT 'active',
    step INTEGER NOT NULL DEFAULT 1,
    engine_json TEXT NOT NULL DEFAULT '{}',
    subtitle_enabled INTEGER NOT NULL DEFAULT 1,
    asset_channel TEXT NOT NULL DEFAULT 'doubao',
    sb_channel TEXT NOT NULL DEFAULT 'doubao',
    chapter_ids_json TEXT NOT NULL DEFAULT '[]',
    raw_text TEXT NOT NULL DEFAULT '',
    batch_cursor INTEGER NOT NULL DEFAULT 0,
    asset_cursor INTEGER NOT NULL DEFAULT 0,
    pre_summary TEXT NOT NULL DEFAULT '',
    last_ending TEXT NOT NULL DEFAULT '',
    last_summary_json TEXT NOT NULL DEFAULT '[]',
    sb_running INTEGER NOT NULL DEFAULT 0,
    sb_stop INTEGER NOT NULL DEFAULT 0,
    sb_channel_running TEXT NOT NULL DEFAULT '',
    assets_running INTEGER NOT NULL DEFAULT 0,
    assets_stop INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_projects_upd ON md_projects(updated_at DESC);

CREATE TABLE IF NOT EXISTS md_chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    no INTEGER NOT NULL DEFAULT 1,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    char_start INTEGER NOT NULL DEFAULT 0,
    char_end INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_chapters_pid ON md_chapters(project_id, no);

CREATE TABLE IF NOT EXISTS md_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'role',
    name TEXT NOT NULL DEFAULT '',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    voice_desc TEXT NOT NULL DEFAULT '',
    appearance TEXT NOT NULL DEFAULT '',
    image_path TEXT NOT NULL DEFAULT '',
    image_source TEXT NOT NULL DEFAULT '',
    gen_prompt TEXT NOT NULL DEFAULT '',
    task_id INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    need_image INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'ai',
    extra_note TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_assets_pid ON md_assets(project_id, kind, id);

CREATE TABLE IF NOT EXISTS md_asset_variants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    asset_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    outfit_desc TEXT NOT NULL DEFAULT '',
    image_path TEXT NOT NULL DEFAULT '',
    gen_prompt TEXT NOT NULL DEFAULT '',
    task_id INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    image_source TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_variants_aid ON md_asset_variants(asset_id, id);

CREATE TABLE IF NOT EXISTS md_shots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    shot_no INTEGER NOT NULL DEFAULT 1,
    batch_id INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    duration INTEGER NOT NULL DEFAULT 15,
    summary TEXT NOT NULL DEFAULT '',
    visual_desc TEXT NOT NULL DEFAULT '',
    shot_size TEXT NOT NULL DEFAULT '',
    camera_move TEXT NOT NULL DEFAULT '',
    lighting TEXT NOT NULL DEFAULT '',
    beat1 TEXT NOT NULL DEFAULT '',
    beat2 TEXT NOT NULL DEFAULT '',
    beat3 TEXT NOT NULL DEFAULT '',
    dialogues_json TEXT NOT NULL DEFAULT '[]',
    cast_json TEXT NOT NULL DEFAULT '[]',
    speakers_json TEXT NOT NULL DEFAULT '[]',
    scene_name TEXT NOT NULL DEFAULT '',
    props_json TEXT NOT NULL DEFAULT '[]',
    outfit_json TEXT NOT NULL DEFAULT '{}',
    voice_json TEXT NOT NULL DEFAULT '{}',
    end_state TEXT NOT NULL DEFAULT '',
    prev_link TEXT NOT NULL DEFAULT '',
    transition_from_prev INTEGER NOT NULL DEFAULT 1,
    prompt_override TEXT NOT NULL DEFAULT '',
    custom_ref_images_json TEXT NOT NULL DEFAULT '[]',
    ignore_missing INTEGER NOT NULL DEFAULT 0,
    active_video_id INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    last_error TEXT NOT NULL DEFAULT '',
    sort_no INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_shots_pid ON md_shots(project_id, sort_no, id);

CREATE TABLE IF NOT EXISTS md_shot_videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shot_id INTEGER NOT NULL,
    project_id INTEGER NOT NULL,
    task_id INTEGER NOT NULL DEFAULT 0,
    engine_key TEXT NOT NULL DEFAULT '',
    video_path TEXT NOT NULL DEFAULT '',
    duration INTEGER NOT NULL DEFAULT 15,
    prompt_snapshot TEXT NOT NULL DEFAULT '',
    ref_snapshot TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'generating',
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_sv_shot ON md_shot_videos(shot_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_md_sv_task ON md_shot_videos(task_id);

CREATE TABLE IF NOT EXISTS md_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    batch_no INTEGER NOT NULL DEFAULT 1,
    char_start INTEGER NOT NULL DEFAULT 0,
    char_end INTEGER NOT NULL DEFAULT 0,
    text_len INTEGER NOT NULL DEFAULT 0,
    text TEXT NOT NULL DEFAULT '',
    preview TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    channel TEXT NOT NULL DEFAULT 'doubao',
    task_id INTEGER NOT NULL DEFAULT 0,
    shot_count INTEGER NOT NULL DEFAULT 0,
    charged REAL NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_batches_pid ON md_batches(project_id, batch_no);

CREATE TABLE IF NOT EXISTS md_merge_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    shot_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS md_merge_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    plan_name TEXT NOT NULL DEFAULT '',
    shot_ids_json TEXT NOT NULL DEFAULT '[]',
    output_path TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running',
    progress INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_md_mh_pid ON md_merge_history(project_id, id DESC);

CREATE TABLE IF NOT EXISTS md_kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0
);
"""

ASSET_KINDS = ('role', 'scene', 'prop')
ASSET_KIND_CN = {'role': '角色', 'scene': '场景', 'prop': '道具'}

_CH_HEAD_RE = re.compile(
    r'^\s*(?:#{1,6}\s*)?(第[一二三四五六七八九十百千万零〇两0-9０-９]+[章节集回卷部][^\n]{0,60}|'
    r'序章|楔子|前言|尾声|番外[^\n]{0,40})\s*$')
_SEP_LINE_RE = re.compile(r'^\s*(?:-{3,}|\*{3,}|={3,}|—{3,})\s*$')

_JSON_COLS_SHOT = {
    'dialogues_json': 'dialogues', 'cast_json': 'cast',
    'speakers_json': 'speakers', 'props_json': 'props',
    'outfit_json': 'outfit', 'voice_json': 'voice',
    'custom_ref_images_json': 'custom_ref_images',
}


def now() -> int:
    return int(time.time())


def _jloads(val, default):
    if isinstance(val, (list, dict)):
        return val
    try:
        r = json.loads(val or '')
        return r if isinstance(r, type(default)) else default
    except Exception:  # noqa: BLE001
        return default


def _jlist(val) -> list:
    v = _jloads(val, [])
    return v if isinstance(v, list) else []


def _jdict(val) -> dict:
    v = _jloads(val, {})
    return v if isinstance(v, dict) else {}


def read_text_file(path: str) -> str:
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'utf-8', 'gb18030', 'utf-16'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'ignore')


def read_docx(path: str) -> str:
    paras = []
    ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with zipfile.ZipFile(path) as zf:
        data = zf.read('word/document.xml')
    root = ET.fromstring(data)
    for p in root.iter(ns + 'p'):
        buf = []
        for el in p.iter():
            tag = el.tag
            if tag == ns + 't':
                buf.append(el.text or '')
            elif tag == ns + 'tab':
                buf.append('\t')
            elif tag in (ns + 'br', ns + 'cr'):
                buf.append('\n')
        line = ''.join(buf).strip()
        if line:
            paras.append(line)
    return '\n'.join(paras)


def parse_script_file(path: str) -> dict:
    path = str(path or '')
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise ValueError('文件不存在: %s' % path)
    if ext == '.docx':
        text = read_docx(path)
    elif ext in ('.txt', '.md', '.markdown'):
        text = read_text_file(path)
    elif ext == '.doc':
        raise ValueError('旧版 .doc 格式不支持直接解析, 请用 Word/WPS 另存为 .docx 或 .txt 后再导入(也可直接粘贴全文)')
    else:
        raise ValueError('仅支持 .txt / .md / .docx 剧本文件')
    text = re.sub(r'\r\n?', '\n', text or '').strip()
    if not text:
        raise ValueError('文件内容为空')
    chapters = split_chapters(text)
    base = os.path.splitext(os.path.basename(path))[0]
    return {'title': base[:80], 'text': text, 'chapters': chapters,
            'file_name': os.path.basename(path)}


def split_chapters(text: str) -> list:
    """按「第X章/集/回」等标题行自动分章; 无标题长文按段落智能分段(每段约 1800 字)。"""
    text = str(text or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not text:
        return []
    lines = text.split('\n')
    heads = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        if not s or len(s) > 64:
            continue
        if _CH_HEAD_RE.match(s):
            heads.append((i, s.lstrip('#').strip()))
    chapters = []
    if len(heads) >= 1:
        if heads[0][0] > 0:
            pre = '\n'.join(lines[:heads[0][0]]).strip()
            if pre:
                chapters.append({'title': '开篇', 'content': pre})
        for idx, (ln_no, title) in enumerate(heads):
            end_ln = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
            body = '\n'.join(lines[ln_no + 1:end_ln]).strip()
            if body or title:
                chapters.append({'title': title[:80], 'content': body})
    else:
        # 去掉分隔线, 按非空段落聚合
        paras = [ln.strip() for ln in lines if ln.strip() and not _SEP_LINE_RE.match(ln)]
        if len(text) <= 3200:
            chapters.append({'title': '全本正文' if len(text) > 1200 else '剧本正文',
                             'content': '\n'.join(paras) or text})
        else:
            cur, cur_len, n = [], 0, 1
            for p in paras:
                if cur and cur_len + len(p) > 2000 and cur_len >= 1000:
                    chapters.append({'title': '第%d段' % n, 'content': '\n'.join(cur)})
                    n += 1
                    cur, cur_len = [], 0
                cur.append(p)
                cur_len += len(p)
            if cur:
                chapters.append({'title': '第%d段' % n, 'content': '\n'.join(cur)})
    out = []
    for i, c in enumerate(chapters, 1):
        body = c['content']
        if not body and c['title']:
            body = c['title']
        out.append({'no': i, 'title': c['title'] or ('第%d章' % i), 'content': body})
    return out


def compose_raw_text(chapters: list) -> str:
    """把选中章节按原顺序拼成完整剧本(不截断), 供资产全文扫描与分批拆镜共用。"""
    parts = []
    for ch in chapters or []:
        title = str(ch.get('title') or '').strip()
        content = str(ch.get('content') or '').strip()
        if not content:
            continue
        head = title if (title and title not in content[:len(title) + 4]) else ''
        parts.append((head + '\n' if head else '') + content)
    return '\n\n'.join(parts)


def _slice_by_boundary(text: str, start: int, target: int, hard_max: int) -> int:
    n = len(text)
    if start >= n:
        return n
    hard_end = min(n, start + hard_max)
    if hard_end == n:
        return n
    ideal = min(hard_end, start + target)
    # 优先在 [start+target//2, hard_end] 之间找换行(段落边界)
    window_min = min(hard_end, start + max(400, target // 2))
    pos = text.rfind('\n\n', window_min, hard_end)
    if pos > start:
        return pos + 2
    pos = text.rfind('\n', window_min, hard_end)
    if pos > start:
        return pos + 1
    return hard_end


def split_asset_segments(text: str, target: int = 9000, hard_max: int = 13500) -> list:
    text = str(text or '')
    out = []
    pos, n = 0, len(text)
    while pos < n:
        nxt = _slice_by_boundary(text, pos, target, hard_max)
        seg = text[pos:nxt]
        if seg.strip():
            out.append({'char_start': pos, 'char_end': nxt, 'text': seg})
        pos = nxt
    return out


def split_storyboard_batches(text: str, target: int = 1500,
                             min_len: int = 1100, hard_max: int = 1800) -> list:
    """按 ~1500 字切分批(1200~1800 区间优先在段落/句号边界收口, 绝不超 1800)。"""
    text = str(text or '')
    raw_segs = []
    pos, n = 0, len(text)
    while pos < n:
        hard_end = min(n, pos + hard_max)
        if hard_end == n:
            end = n
        else:
            end = -1
            for sep in ('\n\n', '\n', '。', '！', '？'):
                p = text.rfind(sep, pos + min_len, hard_end)
                if p > pos:
                    end = p + len(sep)
                    break
            if end <= pos:
                end = hard_end
        seg = text[pos:end]
        if seg.strip():
            raw_segs.append({'char_start': pos, 'char_end': end, 'text': seg})
        pos = end
    # 末尾太短的碎批并回上一批(若合并后不超 hard_max)
    if len(raw_segs) >= 2:
        last = raw_segs[-1]
        prev = raw_segs[-2]
        if len(last['text'].strip()) < 600 and (last['char_end'] - prev['char_start']) <= hard_max:
            prev['char_end'] = last['char_end']
            prev['text'] = text[prev['char_start']:last['char_end']]
            raw_segs.pop()
    out = []
    for i, s in enumerate(raw_segs, 1):
        preview = re.sub(r'\s+', ' ', s['text']).strip()[:48]
        out.append({'batch_no': i, 'char_start': s['char_start'], 'char_end': s['char_end'],
                    'text_len': len(s['text']), 'text': s['text'], 'preview': preview})
    return out


class MangaStudioStore:
    def __init__(self, db_file: str, log_fn=None):
        self._db_file = db_file
        self._log = log_fn or (lambda *a, **k: None)
        self._migrate()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db_file, timeout=20)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA busy_timeout=20000')
        return c

    def _migrate(self):
        with self._conn() as c:
            c.execute('PRAGMA journal_mode=WAL')
            c.executescript(SCHEMA)

    def recover_on_boot(self):
        with self._conn() as c:
            c.execute('UPDATE md_projects SET sb_running=0, assets_running=0, updated_at=?'
                      ' WHERE sb_running=1 OR assets_running=1', (now(),))
            c.execute('UPDATE md_batches SET status=\'failed\', error=\'客户端重启中断, 请点续拆或重试\', updated_at=?'
                      ' WHERE status IN (\'queued\', \'running\')', (now(),))
            c.execute('UPDATE md_merge_history SET status=\'interrupted\', error=\'客户端退出导致拼接中断\', updated_at=?'
                      ' WHERE status=\'running\'', (now(),))
            # 生成中资产若队列已丢(重启后队列会重置 pending 继续跑, 这里不动有 task_id 的)
            c.execute('UPDATE md_assets SET status=\'failed\', extra_note=\'任务中断, 请重新生成\', updated_at=?'
                      ' WHERE status=\'generating\' AND task_id=0', (now(),))

    # ── KV(记忆上次引擎配置等) ──
    def kv_get(self, key: str, default=None):
        with self._conn() as c:
            r = c.execute('SELECT v FROM md_kv WHERE k=?', (str(key),)).fetchone()
        return _jloads(r['v'], default) if r else default

    def kv_set(self, key: str, val):
        with self._conn() as c:
            c.execute('INSERT INTO md_kv(k,v,updated_at) VALUES(?,?,?) '
                      'ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated_at=excluded.updated_at',
                      (str(key), json.dumps(val, ensure_ascii=False), now()))

    # ── 项目 CRUD ──
    def create_project(self, title: str, source_type: str, chapters: list,
                       style_key: str = 'real', style_prompt: str = '', ratio: str = '9:16',
                       source_novel_id: int = 0, chapter_ids=None, engine_cfg=None) -> int:
        t = now()
        raw_text = compose_raw_text(chapters)
        ratio = '16:9' if str(ratio) == '16:9' else '9:16'
        with self._conn() as c:
            cnt = c.execute('SELECT COUNT(*) FROM md_projects').fetchone()[0]
            if cnt >= PROJECT_MAX:
                raise ValueError('漫剧项目已达上限(%d 个), 请先清理不用的旧项目' % PROJECT_MAX)
            cur = c.execute(
                'INSERT INTO md_projects(title,source_type,source_novel_id,style_key,style_prompt,'
                'ratio,chapter_ids_json,raw_text,engine_json,created_at,updated_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (str(title or '未命名漫剧').strip()[:80], source_type, int(source_novel_id or 0),
                 style_key or 'real', style_prompt or '', ratio,
                 json.dumps(chapter_ids or [], ensure_ascii=False), raw_text,
                 json.dumps(engine_cfg or {}, ensure_ascii=False), t, t))
            pid = int(cur.lastrowid)
            self._insert_chapters(c, pid, chapters)
        return pid

    def _insert_chapters(self, c, pid: int, chapters: list):
        raw_all = self._raw_of(c, pid)
        pos = 0
        for i, ch in enumerate(chapters or [], 1):
            title = str(ch.get('title') or ('第%d章' % i)).strip()
            content = str(ch.get('content') or '').strip()
            head = title if (title and not raw_all[pos:pos + len(title) + 4].startswith(title)) else ''
            seg_start = raw_all.find((head + '\n' if head else '') + content[:20], pos)
            if seg_start < 0:
                seg_start = pos
            seg_end = seg_start + len(head) + (1 if head else 0) + len(content)
            c.execute('INSERT INTO md_chapters(project_id,no,title,content,char_start,char_end)'
                      ' VALUES(?,?,?,?,?,?)',
                      (int(pid), i, title[:80], content, max(0, seg_start), max(seg_start, seg_end)))
            pos = seg_end + 2

    @staticmethod
    def _raw_of(c, pid: int) -> str:
        r = c.execute('SELECT raw_text FROM md_projects WHERE id=?', (int(pid),)).fetchone()
        return r['raw_text'] if r else ''

    def update_project(self, pid: int, **fields):
        if not fields:
            return
        allowed = {
            'title', 'style_key', 'style_prompt', 'ratio', 'step', 'engine_json',
            'subtitle_enabled', 'asset_channel', 'sb_channel', 'raw_text',
            'batch_cursor', 'asset_cursor', 'pre_summary', 'last_ending',
            'last_summary_json', 'sb_running', 'sb_stop', 'sb_channel_running',
            'assets_running', 'assets_stop', 'status',
        }
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k in ('engine_json', 'last_summary_json') and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False)
            if k in ('subtitle_enabled', 'batch_cursor', 'asset_cursor', 'sb_running',
                     'sb_stop', 'assets_running', 'assets_stop', 'step', 'ignore_missing'):
                v = int(v or 0)
            if k == 'ratio':
                v = '16:9' if str(v) == '16:9' else '9:16'
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(pid))
        with self._conn() as c:
            c.execute('UPDATE md_projects SET %s WHERE id=?' % ','.join(sets), vals)

    def get_project(self, pid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_projects WHERE id=?', (int(pid),)).fetchone()
        if not r:
            return None
        d = dict(r)
        d['engine_cfg'] = _jdict(d.get('engine_json'))
        d['last_summary'] = _jlist(d.get('last_summary_json'))
        d['chapter_ids'] = _jlist(d.get('chapter_ids_json'))
        return d

    def list_projects(self, include_raw: bool = False) -> list:
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT * FROM md_projects ORDER BY updated_at DESC, id DESC').fetchall()]
            stats = {}
            for r in c.execute(
                    'SELECT project_id, COUNT(*) n, '
                    'SUM(CASE WHEN status=\'done\' THEN 1 ELSE 0 END) done_n FROM md_shots '
                    'GROUP BY project_id').fetchall():
                stats[int(r['project_id'])] = (int(r['n'] or 0), int(r['done_n'] or 0))
            astats = {}
            for r in c.execute(
                    'SELECT project_id, COUNT(*) n, '
                    'SUM(CASE WHEN status=\'ready\' OR need_image=0 THEN 1 ELSE 0 END) ok_n '
                    'FROM md_assets GROUP BY project_id').fetchall():
                astats[int(r['project_id'])] = (int(r['n'] or 0), int(r['ok_n'] or 0))
        for d in rows:
            d['engine_cfg'] = _jdict(d.pop('engine_json', '{}'))
            d.pop('last_summary_json', None)
            if not include_raw:
                d['text_len'] = len(d.get('raw_text') or '')
                d['raw_text'] = ''
            s = stats.get(int(d['id']), (0, 0))
            a = astats.get(int(d['id']), (0, 0))
            d['shot_count'], d['shot_done'] = s
            d['asset_count'], d['asset_ok'] = a
        return rows

    def delete_project(self, pid: int):
        pid = int(pid)
        with self._conn() as c:
            c.execute('DELETE FROM md_chapters WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_assets WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_asset_variants WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_shots WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_shot_videos WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_batches WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_merge_plans WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_merge_history WHERE project_id=?', (pid,))
            c.execute('DELETE FROM md_projects WHERE id=?', (pid,))

    def replace_chapters(self, pid: int, chapters: list):
        raw_text = compose_raw_text(chapters)
        with self._conn() as c:
            c.execute('DELETE FROM md_chapters WHERE project_id=?', (int(pid),))
            self._insert_chapters(c, int(pid), chapters)
            c.execute('UPDATE md_projects SET raw_text=?, updated_at=? WHERE id=?',
                      (raw_text, now(), int(pid)))
        return raw_text

    def list_chapters(self, pid: int) -> list:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                'SELECT * FROM md_chapters WHERE project_id=? ORDER BY no, id',
                (int(pid),)).fetchall()]

    # ── 资产 CRUD ──
    @staticmethod
    def _asset_view(r: dict, variants: list = None) -> dict:
        d = dict(r)
        d['aliases'] = [str(x) for x in _jlist(d.get('aliases_json')) if str(x).strip()]
        d['kind_cn'] = ASSET_KIND_CN.get(d.get('kind'), d.get('kind'))
        d['variants'] = variants if variants is not None else []
        d['variant_count'] = len(d['variants'])
        return d

    def upsert_asset(self, pid: int, kind: str, name: str, aliases=None,
                     voice_desc: str = '', appearance: str = '', source: str = 'ai',
                     preserve_manual: bool = True) -> int:
        kind = kind if kind in ASSET_KINDS else 'prop'
        name = re.sub(r'\s+', '', str(name or '')).strip('「」《》""\'\'，,。.、：:；;（）()')
        if not name:
            return 0
        name = name[:30]
        aliases = [str(a).strip() for a in (aliases or []) if str(a).strip() and str(a).strip() != name][:12]
        t = now()
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_assets WHERE project_id=? AND kind=? AND name=?',
                          (int(pid), kind, name)).fetchone()
            if not r and aliases:
                # 同名/别名命中已有资产则合并, 不重复建
                for row in c.execute('SELECT * FROM md_assets WHERE project_id=? AND kind=?',
                                     (int(pid), kind)).fetchall():
                    ex_al = _jlist(row['aliases_json'])
                    if name in ex_al or (set(aliases) & set(ex_al)):
                        r = row
                        break
            if r:
                cur_al = set(_jlist(r['aliases_json'])) | set(aliases)
                cur_al.discard(r['name'])
                new_voice = r['voice_desc']
                new_app = r['appearance']
                if not preserve_manual:
                    new_voice = voice_desc or new_voice
                    new_app = appearance or new_app
                else:
                    # 自动归纳补充空缺外观/声线, 客户手改过的不覆盖
                    if not new_voice and voice_desc:
                        new_voice = str(voice_desc)[:600]
                    if not new_app and appearance:
                        new_app = str(appearance)[:800]
                c.execute('UPDATE md_assets SET aliases_json=?, voice_desc=?, appearance=?, updated_at=?'
                          ' WHERE id=?',
                          (json.dumps(sorted(cur_al), ensure_ascii=False),
                           new_voice, new_app, t, int(r['id'])))
                return int(r['id'])
            cur = c.execute(
                'INSERT INTO md_assets(project_id,kind,name,aliases_json,voice_desc,appearance,'
                'status,source,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (int(pid), kind, name, json.dumps(aliases, ensure_ascii=False),
                 str(voice_desc or '')[:600], str(appearance or '')[:800],
                 'pending', source or 'ai', t, t))
            return int(cur.lastrowid)

    def update_asset(self, aid: int, **fields) -> bool:
        allowed = {'name', 'kind', 'voice_desc', 'appearance', 'gen_prompt', 'image_path',
                   'image_source', 'status', 'need_image', 'task_id', 'extra_note'}
        sets, vals = [], []
        for k, v in fields.items():
            if k == 'aliases':
                k = 'aliases_json'
                v = json.dumps([str(x).strip() for x in (v or []) if str(x).strip()][:12],
                               ensure_ascii=False)
            elif k == 'gen_prompt':
                v = str(v or '')[:2000]
            elif k in ('name',):
                v = str(v or '').strip()[:30]
            elif k in ('voice_desc', 'appearance', 'extra_note'):
                v = str(v or '')[:800]
            if k not in allowed and k != 'aliases_json':
                continue
            if k in ('need_image', 'task_id'):
                v = int(v or 0)
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return False
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(aid))
        with self._conn() as c:
            cur = c.execute('UPDATE md_assets SET %s WHERE id=?' % ','.join(sets), vals)
            return cur.rowcount > 0

    def get_asset(self, aid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_assets WHERE id=?', (int(aid),)).fetchone()
            if not r:
                return None
            vs = [self._variant_view(v) for v in c.execute(
                'SELECT * FROM md_asset_variants WHERE asset_id=? ORDER BY id',
                (int(aid),)).fetchall()]
            return self._asset_view(dict(r), vs)

    def list_assets(self, pid: int) -> list:
        with self._conn() as c:
            rows = c.execute('SELECT * FROM md_assets WHERE project_id=? ORDER BY id',
                             (int(pid),)).fetchall()
            vrows = c.execute('SELECT * FROM md_asset_variants WHERE project_id=? ORDER BY id',
                              (int(pid),)).fetchall()
        vmap = {}
        for v in vrows:
            vmap.setdefault(int(v['asset_id']), []).append(self._variant_view(dict(v)))
        out = []
        kind_order = {'role': 0, 'scene': 1, 'prop': 2}
        raw = [self._asset_view(dict(r), vmap.get(int(r['id']), [])) for r in rows]
        raw.sort(key=lambda a: (kind_order.get(a['kind'], 9), a['id']))
        return raw

    def delete_asset(self, aid: int):
        with self._conn() as c:
            c.execute('DELETE FROM md_asset_variants WHERE asset_id=?', (int(aid),))
            c.execute('DELETE FROM md_assets WHERE id=?', (int(aid),))

    def clear_auto_assets(self, pid: int) -> int:
        with self._conn() as c:
            ids = [int(r['id']) for r in c.execute(
                'SELECT id FROM md_assets WHERE project_id=? AND source!=? AND image_path=\'\'',
                (int(pid), 'manual')).fetchall()]
            for aid in ids:
                c.execute('DELETE FROM md_asset_variants WHERE asset_id=?', (aid,))
                c.execute('DELETE FROM md_assets WHERE id=?', (aid,))
            return len(ids)

    # ── 变体 ──
    @staticmethod
    def _variant_view(r: dict) -> dict:
        d = dict(r)
        return d

    def upsert_variant(self, aid: int, name: str, outfit_desc: str, image_path: str = '') -> int:
        a = self.get_asset(aid)
        if not a:
            return 0
        pid = int(a['project_id'])
        name = str(name or '换装造型').strip()[:40] or '换装造型'
        t = now()
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_asset_variants WHERE asset_id=? AND name=?',
                          (int(aid), name)).fetchone()
            if r:
                ip = image_path or r['image_path']
                st = 'ready' if (ip and os.path.isfile(ip)) else r['status']
                c.execute('UPDATE md_asset_variants SET outfit_desc=?, image_path=?, status=?, updated_at=?'
                          ' WHERE id=?',
                          (str(outfit_desc or r['outfit_desc'])[:600], ip, st, t, int(r['id'])))
                return int(r['id'])
            st = 'ready' if (image_path and os.path.isfile(image_path)) else 'pending'
            cur = c.execute(
                'INSERT INTO md_asset_variants(project_id,asset_id,name,outfit_desc,image_path,'
                'status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
                (pid, int(aid), name, str(outfit_desc or '')[:600], image_path or '', st, t, t))
            return int(cur.lastrowid)

    def update_variant(self, vid: int, **fields):
        allowed = {'name', 'outfit_desc', 'image_path', 'gen_prompt', 'status',
                   'image_source', 'task_id'}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == 'task_id':
                v = int(v or 0)
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(vid))
        with self._conn() as c:
            c.execute('UPDATE md_asset_variants SET %s WHERE id=?' % ','.join(sets), vals)

    def get_variant(self, vid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_asset_variants WHERE id=?', (int(vid),)).fetchone()
            return dict(r) if r else None

    def delete_variant(self, vid: int):
        with self._conn() as c:
            c.execute('DELETE FROM md_asset_variants WHERE id=?', (int(vid),))

    # ── 批次 ──
    def build_batches(self, pid: int, rebuild: bool = False) -> list:
        pid = int(pid)
        with self._conn() as c:
            exist = c.execute('SELECT COUNT(*) FROM md_batches WHERE project_id=?',
                              (pid,)).fetchone()[0]
        if exist and not rebuild:
            return self.list_batches(pid)
        raw = (self.get_project(pid) or {}).get('raw_text') or ''
        segs = split_storyboard_batches(raw)
        t = now()
        with self._conn() as c:
            c.execute('DELETE FROM md_batches WHERE project_id=?', (pid,))
            for s in segs:
                c.execute(
                    'INSERT INTO md_batches(project_id,batch_no,char_start,char_end,text_len,'
                    'text,preview,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (pid, s['batch_no'], s['char_start'], s['char_end'], s['text_len'],
                     s['text'], s['preview'], 'pending', t, t))
        return self.list_batches(pid)

    def list_batches(self, pid: int, with_text: bool = False) -> list:
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT * FROM md_batches WHERE project_id=? ORDER BY batch_no, id',
                (int(pid),)).fetchall()]
        for d in rows:
            if not with_text:
                d.pop('text', None)
        return rows

    def get_batch(self, bid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_batches WHERE id=?', (int(bid),)).fetchone()
            return dict(r) if r else None

    def next_pending_batch(self, pid: int, only_ids=None):
        with self._conn() as c:
            rows = c.execute('SELECT * FROM md_batches WHERE project_id=? '
                             'AND status IN (\'pending\',\'failed\') ORDER BY batch_no, id',
                             (int(pid),)).fetchall()
        only = set(int(x) for x in (only_ids or []) if x)
        for r in rows:
            if only and int(r['id']) not in only:
                continue
            return dict(r)
        return None

    def update_batch(self, bid: int, **fields):
        allowed = {'status', 'channel', 'task_id', 'shot_count', 'charged', 'error'}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k in ('task_id', 'shot_count'):
                v = int(v or 0)
            if k == 'charged':
                v = round(float(v or 0), 4)
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(bid))
        with self._conn() as c:
            c.execute('UPDATE md_batches SET %s WHERE id=?' % ','.join(sets), vals)

    def reset_batches(self, pid: int, batch_ids=None):
        with self._conn() as c:
            if batch_ids:
                q = ','.join('?' * len(batch_ids))
                c.execute('UPDATE md_batches SET status=\'pending\', error=\'\', charged=0, task_id=0 '
                          'WHERE project_id=? AND id IN (%s)' % q,
                          [int(pid)] + [int(x) for x in batch_ids])
            else:
                c.execute('UPDATE md_batches SET status=\'pending\', error=\'\', charged=0, task_id=0 '
                          'WHERE project_id=?', (int(pid),))

    # ── 分镜 ──
    @staticmethod
    def normalize_shot_data(d: dict) -> dict:
        def s(key, n=600):
            return str(d.get(key) or '').strip()[:n]
        cast = []
        for x in (d.get('cast') or []):
            nm = str(x.get('name') if isinstance(x, dict) else x or '').strip()
            if nm and nm not in cast:
                cast.append(nm[:30])
        speakers = []
        dialogues = []
        for x in (d.get('dialogues') or d.get('lines') or []):
            if not isinstance(x, dict):
                continue
            role = str(x.get('role') or x.get('speaker') or '').strip()[:30]
            txt = str(x.get('text') or x.get('line') or '').strip()
            if not role or not txt:
                continue
            txt = txt.strip('“”"\'')
            emo = str(x.get('emotion') or '').strip()[:60]
            dialogues.append({'role': role, 'text': txt[:300], 'emotion': emo})
            if role not in speakers:
                speakers.append(role)
            if role != '旁白' and role not in cast:
                cast.append(role)
        for x in (d.get('speakers') or []):
            nm = str(x or '').strip()[:30]
            if nm and nm not in speakers:
                speakers.append(nm)
        props = []
        for x in (d.get('props') or []):
            nm = str(x.get('name') if isinstance(x, dict) else x or '').strip()
            if nm and nm not in props:
                props.append(nm[:30])
        outfit = d.get('outfit') if isinstance(d.get('outfit'), dict) else {}
        if not outfit and isinstance(d.get('outfits'), dict):
            outfit = d.get('outfits')
        voice = d.get('voice') if isinstance(d.get('voice'), dict) else {}
        scene = s('scene', 40) or s('scene_name', 40)
        return {
            'title': s('title', 60) or s('summary', 24)[:20] or '分镜',
            'duration': SHOT_DURATION,
            'summary': s('summary', 300),
            'visual_desc': s('visual_desc', 800),
            'shot_size': s('shot_size', 40),
            'camera_move': s('camera_move', 60),
            'lighting': s('lighting', 80),
            'beat1': s('beat1', 500),
            'beat2': s('beat2', 500),
            'beat3': s('beat3', 500),
            'dialogues_json': json.dumps(dialogues, ensure_ascii=False),
            'cast_json': json.dumps(cast[:12], ensure_ascii=False),
            'speakers_json': json.dumps(speakers[:12], ensure_ascii=False),
            'scene_name': scene,
            'props_json': json.dumps(props[:10], ensure_ascii=False),
            'outfit_json': json.dumps({str(k)[:30]: str(v)[:200] for k, v in outfit.items() if v},
                                      ensure_ascii=False),
            'voice_json': json.dumps({str(k)[:30]: str(v)[:120] for k, v in voice.items() if v},
                                     ensure_ascii=False),
            'end_state': s('end_state', 300),
            'prev_link': s('prev_link', 300),
        }

    def add_shot(self, pid: int, data: dict, batch_id: int = 0, sort_no: int = 0) -> int:
        nd = self.normalize_shot_data(data)
        with self._conn() as c:
            max_no = c.execute('SELECT COALESCE(MAX(shot_no),0) FROM md_shots WHERE project_id=?',
                               (int(pid),)).fetchone()[0]
            max_sort = c.execute('SELECT COALESCE(MAX(sort_no),0) FROM md_shots WHERE project_id=?',
                                 (int(pid),)).fetchone()[0]
            sno = int(max_no) + 1
            so = int(sort_no or (max_sort + 10))
            t = now()
            cols = ['project_id', 'shot_no', 'batch_id', 'sort_no', 'created_at', 'updated_at'] + list(nd.keys())
            vals = [int(pid), sno, int(batch_id or 0), so, t, t] + [nd[k] for k in nd.keys()]
            cur = c.execute('INSERT INTO md_shots(%s) VALUES(%s)' % (
                ','.join(cols), ','.join('?' * len(cols))), vals)
            return int(cur.lastrowid)

    @staticmethod
    def _shot_view(r: dict) -> dict:
        d = dict(r)
        d['duration'] = SHOT_DURATION
        for col, key in _JSON_COLS_SHOT.items():
            default = {} if key in ('outfit', 'voice') else []
            v = _jloads(d.pop(col, None), default)
            if key in ('outfit', 'voice') and isinstance(v, list):
                v = {}
            d[key] = v
        return d

    def get_shot(self, sid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_shots WHERE id=?', (int(sid),)).fetchone()
            if not r:
                return None
            d = self._shot_view(dict(r))
            vids = [self._video_view(v) for v in c.execute(
                'SELECT * FROM md_shot_videos WHERE shot_id=? ORDER BY id DESC',
                (int(sid),)).fetchall()]
            d['videos'] = vids
            active = next((v for v in vids if int(v['id']) == int(d.get('active_video_id') or 0)), None)
            if not active:
                active = next((v for v in vids if v.get('status') == 'done'
                               and v.get('video_path') and os.path.isfile(v['video_path'])), None)
            d['active_video'] = active
            return d

    def list_shots(self, pid: int) -> list:
        with self._conn() as c:
            rows = [self._shot_view(dict(r)) for r in c.execute(
                'SELECT * FROM md_shots WHERE project_id=? ORDER BY sort_no, shot_no, id',
                (int(pid),)).fetchall()]
            vids = [dict(r) for r in c.execute(
                'SELECT * FROM md_shot_videos WHERE project_id=? ORDER BY id DESC',
                (int(pid),)).fetchall()]
        vmap = {}
        for v in vids:
            vv = self._video_view(v)
            vmap.setdefault(int(v['shot_id']), []).append(vv)
        for d in rows:
            sl = vmap.get(int(d['id']), [])
            d['videos'] = sl
            active = next((v for v in sl if int(v['id']) == int(d.get('active_video_id') or 0)), None)
            if not active:
                active = next((v for v in sl if v.get('status') == 'done'
                               and v.get('video_path') and os.path.isfile(v['video_path'])), None)
            d['active_video'] = active
            if d.get('status') in ('queued', 'generating'):
                if not any(v.get('status') == 'generating' for v in sl):
                    d['status'] = 'done' if active else ('failed' if sl else 'draft')
        return rows

    def update_shot(self, sid: int, **fields):
        allowed_cols = {
            'title', 'summary', 'visual_desc', 'shot_size', 'camera_move', 'lighting',
            'beat1', 'beat2', 'beat3', 'dialogues', 'cast', 'speakers', 'scene',
            'scene_name', 'props', 'outfit', 'outfits', 'voice', 'end_state', 'prev_link',
        }
        direct = {'prompt_override', 'transition_from_prev', 'ignore_missing',
                  'active_video_id', 'status', 'last_error', 'sort_no', 'custom_ref_images'}
        col_map = {
            'scene': 'scene_name', 'scene_name': 'scene_name',
            'dialogues': 'dialogues_json', 'cast': 'cast_json', 'speakers': 'speakers_json',
            'props': 'props_json', 'outfit': 'outfit_json', 'outfits': 'outfit_json',
            'voice': 'voice_json',
        }
        sets, vals = [], []
        norm_in = dict(fields)
        if 'scene' not in norm_in and 'scene_name' in norm_in:
            norm_in['scene'] = norm_in['scene_name']
        if 'outfit' not in norm_in and 'outfits' in norm_in:
            norm_in['outfit'] = norm_in['outfits']
        norm_keys = [k for k in norm_in.keys() if k in allowed_cols]
        if norm_keys:
            cur_row = self.get_shot(int(sid)) or {}
            merged = dict(cur_row)
            merged.update(norm_in)
            nd = self.normalize_shot_data(merged)
            seen_cols = set()
            for k in norm_keys:
                col = col_map.get(k, k)
                if col in seen_cols:
                    continue
                seen_cols.add(col)
                if col in nd:
                    sets.append('%s=?' % col)
                    vals.append(nd[col])
        for k in direct:
            if k in fields:
                if k == 'custom_ref_images':
                    sets.append('custom_ref_images_json=?')
                    vals.append(json.dumps([str(x) for x in (fields[k] or []) if x][:12], ensure_ascii=False))
                    continue
                sets.append('%s=?' % k)
                v = fields[k]
                if k in ('transition_from_prev', 'ignore_missing', 'active_video_id', 'sort_no'):
                    v = int(v or 0)
                elif k == 'prompt_override':
                    v = str(v or '')[:16000]
                else:
                    v = str(v or '')[:4000]
                vals.append(v)
        if 'duration' in fields:
            pass  # 恒 15, 忽略任何时长改动
        if not sets:
            return
        sets.append('duration=15')
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(sid))
        with self._conn() as c:
            c.execute('UPDATE md_shots SET %s WHERE id=?' % ','.join(sets), vals)

    def renumber_shots(self, pid: int):
        shots = self.list_shots(pid)
        with self._conn() as c:
            for i, s in enumerate(shots, 1):
                c.execute('UPDATE md_shots SET shot_no=?, sort_no=?, updated_at=? WHERE id=?',
                          (i, i * 10, now(), int(s['id'])))

    def move_shot(self, sid: int, direction: str):
        s = self.get_shot(sid)
        if not s:
            return
        pid = int(s['project_id'])
        with self._conn() as c:
            rows = c.execute('SELECT id FROM md_shots WHERE project_id=? ORDER BY sort_no, shot_no, id',
                             (pid,)).fetchall()
            ids = [int(r['id']) for r in rows]
            if int(sid) not in ids:
                return
            i = ids.index(int(sid))
            j = i - 1 if direction == 'up' else i + 1
            if 0 <= j < len(ids):
                ids[i], ids[j] = ids[j], ids[i]
            for idx, _id in enumerate(ids, 1):
                c.execute('UPDATE md_shots SET shot_no=?, sort_no=?, updated_at=? WHERE id=?',
                          (idx, idx * 10, now(), _id))

    def delete_shot(self, sid: int):
        with self._conn() as c:
            pid_r = c.execute('SELECT project_id FROM md_shots WHERE id=?', (int(sid),)).fetchone()
            c.execute('DELETE FROM md_shot_videos WHERE shot_id=?', (int(sid),))
            c.execute('DELETE FROM md_shots WHERE id=?', (int(sid),))
            pid = int(pid_r['project_id']) if pid_r else 0
        if pid:
            self.renumber_shots(pid)

    def clear_shots(self, pid: int, only_without_video: bool = True) -> int:
        shots = self.list_shots(pid)
        removed = 0
        for s in shots:
            has_done = any(v.get('status') == 'done' for v in s.get('videos') or [])
            if only_without_video and (has_done or s.get('status') in ('generating', 'queued')):
                continue
            self.delete_shot(int(s['id']))
            removed += 1
        return removed

    # ── 分镜视频版本 ──
    @staticmethod
    def _video_view(r: dict) -> dict:
        d = dict(r)
        try:
            d['ref_snapshot_list'] = json.loads(d.get('ref_snapshot') or '[]')
        except Exception:  # noqa: BLE001
            d['ref_snapshot_list'] = []
        d['exists'] = bool(d.get('video_path') and os.path.isfile(d['video_path']))
        return d

    def add_shot_video(self, sid: int, pid: int, task_id: int, engine_key: str,
                       prompt: str, ref_images: list) -> int:
        t = now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO md_shot_videos(shot_id,project_id,task_id,engine_key,duration,'
                'prompt_snapshot,ref_snapshot,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (int(sid), int(pid), int(task_id), str(engine_key or ''), SHOT_DURATION,
                 str(prompt or ''), json.dumps(ref_images or [], ensure_ascii=False),
                 'generating', t, t))
            return int(cur.lastrowid)

    def set_shot_video_task(self, vid: int, task_id: int):
        with self._conn() as c:
            c.execute('UPDATE md_shot_videos SET task_id=?, updated_at=? WHERE id=?',
                      (int(task_id), now(), int(vid)))

    def get_shot_video_by_task(self, task_id: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_shot_videos WHERE task_id=? ORDER BY id DESC LIMIT 1',
                          (int(task_id),)).fetchone()
            return dict(r) if r else None

    def update_shot_video(self, vid: int, **fields):
        allowed = {'video_path', 'status', 'error', 'task_id'}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == 'task_id':
                v = int(v or 0)
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(vid))
        with self._conn() as c:
            c.execute('UPDATE md_shot_videos SET %s WHERE id=?' % ','.join(sets), vals)

    def use_video(self, sid: int, vid: int) -> bool:
        v = self.get_shot_video(vid)
        if not v or int(v['shot_id']) != int(sid) or v['status'] != 'done':
            return False
        if not (v.get('video_path') and os.path.isfile(v['video_path'])):
            return False
        with self._conn() as c:
            c.execute('UPDATE md_shots SET active_video_id=?, status=\'done\', updated_at=? WHERE id=?',
                      (int(vid), now(), int(sid)))
        return True

    def get_shot_video(self, vid: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM md_shot_videos WHERE id=?', (int(vid),)).fetchone()
            return self._video_view(dict(r)) if r else None

    def list_generating_videos(self) -> list:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                'SELECT * FROM md_shot_videos WHERE status=\'generating\'').fetchall()]

    # ── 拼接方案与历史 ──
    def list_merge_plans(self, pid: int) -> list:
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT * FROM md_merge_plans WHERE project_id=? ORDER BY updated_at DESC, id DESC',
                (int(pid),)).fetchall()]
        for r in rows:
            r['shot_ids'] = [int(x) for x in _jlist(r.get('shot_ids_json'))]
        return rows

    def save_merge_plan(self, pid: int, name: str, shot_ids: list) -> int:
        name = str(name or '').strip()[:60] or '拼接方案'
        ids = [int(x) for x in (shot_ids or [])]
        t = now()
        with self._conn() as c:
            r = c.execute('SELECT id FROM md_merge_plans WHERE project_id=? AND name=?',
                          (int(pid), name)).fetchone()
            if r:
                c.execute('UPDATE md_merge_plans SET shot_ids_json=?, updated_at=? WHERE id=?',
                          (json.dumps(ids), t, int(r['id'])))
                return int(r['id'])
            cur = c.execute('INSERT INTO md_merge_plans(project_id,name,shot_ids_json,created_at,updated_at)'
                            ' VALUES(?,?,?,?,?)',
                            (int(pid), name, json.dumps(ids), t, t))
            return int(cur.lastrowid)

    def delete_merge_plan(self, plan_id: int):
        with self._conn() as c:
            c.execute('DELETE FROM md_merge_plans WHERE id=?', (int(plan_id),))

    def add_merge_history(self, pid: int, plan_name: str, shot_ids: list) -> int:
        t = now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO md_merge_history(project_id,plan_name,shot_ids_json,status,progress,'
                'created_at,updated_at) VALUES(?,?,?,?,?,?,?)',
                (int(pid), str(plan_name or '')[:60], json.dumps([int(x) for x in shot_ids]),
                 'running', 0, t, t))
            return int(cur.lastrowid)

    def update_merge_history(self, hid: int, **fields):
        allowed = {'output_path', 'duration', 'file_size', 'status', 'progress', 'error'}
        sets, vals = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == 'duration':
                v = round(float(v or 0), 2)
            elif k in ('file_size', 'progress'):
                v = int(v or 0)
            sets.append('%s=?' % k)
            vals.append(v)
        if not sets:
            return
        sets.append('updated_at=?')
        vals.append(now())
        vals.append(int(hid))
        with self._conn() as c:
            c.execute('UPDATE md_merge_history SET %s WHERE id=?' % ','.join(sets), vals)

    def list_merge_history(self, pid: int) -> list:
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT * FROM md_merge_history WHERE project_id=? ORDER BY id DESC LIMIT 80',
                (int(pid),)).fetchall()]
        shots = {int(s['id']): s for s in self.list_shots(pid)}
        for r in rows:
            r['shot_ids'] = [int(x) for x in _jlist(r.get('shot_ids_json'))]
            r['shot_nos'] = [shots[i]['shot_no'] for i in r['shot_ids'] if i in shots]
            r['exists'] = bool(r.get('output_path') and os.path.isfile(r['output_path']))
        return rows

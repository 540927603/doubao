# -*- coding: utf-8 -*-
"""小说创作存储层(2026-11-19, JingpinAI 小说创作线同构 · 纯本地落 data.db)。

两个本地表(与任务队列/剧本模式/分镜工作台同库 data.db):
- nv_novels   小说项目(灵感七要素: 书名/主角/性格/世界观/核心冲突/文风/题材)
- nv_chapters 章节(大纲蓝图拆出的逐章: 标题/大纲/正文)

融合点(不是孤岛):
- nv_novels.blueprint_task_id / nv_chapters.task_id 指向现役豆包 chat 任务
  (queue 'chat', 终态回调 novel_role 路由 NovelOrch), 与剧本模式拆剧同引擎;
- 章节正文一键转入漫剧分镜(sb_create_project script_text), 最终出口就是豆包视频。

状态机:
- 小说: draft → blueprinting → ready(蓝图解析成功) / blueprint_failed(可重试)
- 章节: pending → generating → done / failed(重试回 pending)
"""
import json
import sqlite3
import time

# ── 输入上限(与剧本模式同量级口径) ──
MAX_NOVELS = 80            # 小说项目总数上限(防失控堆积)
MAX_TITLE_LEN = 60
MAX_FIELD_LEN = 500        # 七要素单字段
MAX_BLUEPRINT_LEN = 30000  # 全书大纲留档
MAX_CHAPTERS = 100         # 单小说章节数上限
MAX_CHAPTER_TITLE = 120
MAX_CHAPTER_OUTLINE = 2000
MAX_CHAPTER_CONTENT = 40000

# ── 状态 ──
NOVEL_STATUS_CN = {
    'draft': '草稿',
    'blueprinting': '生成大纲中',
    'ready': '就绪',
    'blueprint_failed': '大纲失败',
}
CHAPTER_STATUS_CN = {
    'pending': '待生成',
    'generating': '生成中',
    'done': '已完成',
    'failed': '生成失败',
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS nv_novels (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL DEFAULT '',
    protagonist TEXT NOT NULL DEFAULT '',    -- 主角
    personality TEXT NOT NULL DEFAULT '',    -- 主角性格
    worldview   TEXT NOT NULL DEFAULT '',    -- 世界观
    conflict    TEXT NOT NULL DEFAULT '',    -- 核心冲突
    style_pref  TEXT NOT NULL DEFAULT '',    -- 文风
    genre       TEXT NOT NULL DEFAULT '',    -- 题材
    blueprint   TEXT NOT NULL DEFAULT '',    -- 全书大纲全文(AI 原文留档/可编辑)
    status      TEXT NOT NULL DEFAULT 'draft',
    blueprint_task_id INTEGER NOT NULL DEFAULT 0,
    options_json TEXT NOT NULL DEFAULT '{}', -- {auto_next:0/1 批量逐章}
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS nv_chapters (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id    INTEGER NOT NULL,
    no          INTEGER NOT NULL DEFAULT 0,  -- 章序(1 起, 重建时对齐)
    title       TEXT NOT NULL DEFAULT '',
    outline     TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    task_id     INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_nv_chapters ON nv_chapters(novel_id, no);
"""


def _now() -> int:
    return int(time.time())


class NovelStore:
    """小说创作本地存储。sqlite 连接每次现开(与队列/剧本/分镜存储同范式)。"""

    def __init__(self, db_file: str, log_fn=None):
        self._db_file = db_file
        self._log = log_fn or (lambda *a, **k: None)
        self._migrate()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db_file, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def _migrate(self):
        with self._conn() as c:
            c.executescript(SCHEMA)

    # ══════════ 小说 CRUD ══════════
    def create_novel(self, title, protagonist='', personality='', worldview='',
                     conflict='', style_pref='', genre='') -> int:
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM nv_novels').fetchone()[0]
            if n >= MAX_NOVELS:
                raise ValueError('小说项目已达上限(%d 个), 请先删除不用的项目' % MAX_NOVELS)
            now = _now()
            cur = c.execute(
                'INSERT INTO nv_novels(title, protagonist, personality, worldview,'
                ' conflict, style_pref, genre, status, created_at, updated_at)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                ((title or '未命名小说')[:MAX_TITLE_LEN],
                 (protagonist or '')[:MAX_FIELD_LEN], (personality or '')[:MAX_FIELD_LEN],
                 (worldview or '')[:MAX_FIELD_LEN], (conflict or '')[:MAX_FIELD_LEN],
                 (style_pref or '')[:MAX_FIELD_LEN], (genre or '')[:MAX_FIELD_LEN],
                 'draft', now, now))
            return int(cur.lastrowid)

    def get_novel(self, novel_id: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM nv_novels WHERE id=?', (int(novel_id),)).fetchone()
            return dict(r) if r else None

    def list_novels(self, limit: int = 50) -> list:
        """列表(带章节聚合: 总章数/已完成章数/总字数)。"""
        with self._conn() as c:
            rows = c.execute(
                'SELECT * FROM nv_novels ORDER BY updated_at DESC, id DESC LIMIT ?',
                (max(1, min(int(limit or 50), MAX_NOVELS)),)).fetchall()
            agg = c.execute(
                'SELECT novel_id, COUNT(*) AS n, SUM(CASE WHEN status="done" THEN 1 ELSE 0 END)'
                ' AS done_n, SUM(LENGTH(COALESCE(content,""))) AS chars'
                ' FROM nv_chapters GROUP BY novel_id').fetchall()
            by = {int(r['novel_id']): dict(r) for r in agg}
        out = []
        for r in rows:
            d = dict(r)
            a = by.get(int(d['id'])) or {}
            d['chapter_count'] = int(a.get('n') or 0)
            d['chapter_done'] = int(a.get('done_n') or 0)
            d['char_count'] = int(a.get('chars') or 0)
            out.append(d)
        return out

    def update_novel(self, novel_id: int, **fields):
        """白名单字段更新(全部截断到库层上限, 编排层不做二次校验)。"""
        allow = {'title': MAX_TITLE_LEN, 'protagonist': MAX_FIELD_LEN,
                 'personality': MAX_FIELD_LEN, 'worldview': MAX_FIELD_LEN,
                 'conflict': MAX_FIELD_LEN, 'style_pref': MAX_FIELD_LEN,
                 'genre': MAX_FIELD_LEN, 'blueprint': MAX_BLUEPRINT_LEN,
                 'status': None, 'blueprint_task_id': None,
                 'options_json': None, 'error': None}
        kw, now = {}, _now()
        for k, v in fields.items():
            if k not in allow:
                continue
            if allow[k] is not None:
                kw[k] = str(v or '')[:allow[k]]
            elif k == 'blueprint_task_id':
                kw[k] = int(v or 0)
            elif k == 'options_json':
                kw[k] = json.dumps(v if isinstance(v, dict) else {},
                                   ensure_ascii=False)[:2000]
            else:
                kw[k] = str(v or '')
        if not kw:
            return
        with self._conn() as c:
            kw['updated_at'] = now
            sets = ','.join('%s=?' % k for k in kw)
            c.execute('UPDATE nv_novels SET %s WHERE id=?' % sets,
                      tuple(kw.values()) + (int(novel_id),))

    def delete_novel(self, novel_id: int) -> int:
        """删小说(连带章节)。返回删除章节数。"""
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM nv_chapters WHERE novel_id=?',
                          (int(novel_id),)).fetchone()[0]
            c.execute('DELETE FROM nv_chapters WHERE novel_id=?', (int(novel_id),))
            c.execute('DELETE FROM nv_novels WHERE id=?', (int(novel_id),))
        return int(n)

    def options(self, novel_id: int) -> dict:
        nv = self.get_novel(novel_id)
        try:
            o = json.loads((nv or {}).get('options_json') or '{}')
            return o if isinstance(o, dict) else {}
        except Exception:  # noqa: BLE001 options 损坏按默认
            return {}

    # ══════════ 章节 CRUD ══════════
    def replace_chapters(self, novel_id: int, chapters: list) -> int:
        """蓝图解析结果整表重建(重新生成大纲/重解析都会清掉未完成章节;
        已完成章节正文属于劳动成果 —— 保留同章序 done 章的正文)。"""
        now = _now()
        with self._conn() as c:
            # 同章序已完成的正文保留(重新生成大纲不毁旧稿)
            kept = {}
            for r in c.execute(
                    'SELECT no, title, outline, content FROM nv_chapters'
                    ' WHERE novel_id=? AND status="done" AND LENGTH(COALESCE(content,""))>0'
                    ' ORDER BY no', (int(novel_id),)).fetchall():
                kept[int(r['no'])] = dict(r)
            c.execute('DELETE FROM nv_chapters WHERE novel_id=?', (int(novel_id),))
            n = 0
            for i, ch in enumerate(chapters[:MAX_CHAPTERS], 1):
                title = str(ch.get('title') or ('第%d章' % i))[:MAX_CHAPTER_TITLE]
                outline = str(ch.get('outline') or '')[:MAX_CHAPTER_OUTLINE]
                old = kept.get(i)
                status = 'done' if old else 'pending'
                content = (old or {}).get('content') or ''
                c.execute(
                    'INSERT INTO nv_chapters(novel_id, no, title, outline, content,'
                    ' status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)',
                    (int(novel_id), i, title, outline, content, status, now, now))
                n += 1
            return n

    def get_chapter(self, chapter_id: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM nv_chapters WHERE id=?', (int(chapter_id),)).fetchone()
            return dict(r) if r else None

    def list_chapters(self, novel_id: int) -> list:
        with self._conn() as c:
            rows = c.execute(
                'SELECT * FROM nv_chapters WHERE novel_id=? ORDER BY no, id',
                (int(novel_id),)).fetchall()
            return [dict(r) for r in rows]

    def add_chapter(self, novel_id: int, title: str, outline: str = '') -> int:
        """手动加章(序号排到当前最大 +1)。"""
        with self._conn() as c:
            m = c.execute('SELECT COALESCE(MAX(no),0) FROM nv_chapters WHERE novel_id=?',
                          (int(novel_id),)).fetchone()[0]
            if int(m) >= MAX_CHAPTERS:
                raise ValueError('单本小说章节已达上限(%d 章)' % MAX_CHAPTERS)
            now = _now()
            cur = c.execute(
                'INSERT INTO nv_chapters(novel_id, no, title, outline, status,'
                ' created_at, updated_at) VALUES(?,?,?,?,?,?,?)',
                (int(novel_id), int(m) + 1, str(title or '')[:MAX_CHAPTER_TITLE],
                 str(outline or '')[:MAX_CHAPTER_OUTLINE], 'pending', now, now))
            return int(cur.lastrowid)

    def update_chapter(self, chapter_id: int, **fields):
        allow = {'title': MAX_CHAPTER_TITLE, 'outline': MAX_CHAPTER_OUTLINE,
                 'content': MAX_CHAPTER_CONTENT, 'status': None,
                 'task_id': None, 'error': None}
        kw, now = {}, _now()
        for k, v in fields.items():
            if k not in allow:
                continue
            if allow[k] is not None:
                kw[k] = str(v or '')[:allow[k]]
            elif k == 'task_id':
                kw[k] = int(v or 0)
            else:
                kw[k] = str(v or '')
        if not kw:
            return
        with self._conn() as c:
            kw['updated_at'] = now
            sets = ','.join('%s=?' % k for k in kw)
            c.execute('UPDATE nv_chapters SET %s WHERE id=?' % sets,
                      tuple(kw.values()) + (int(chapter_id),))

    def delete_chapter(self, chapter_id: int) -> bool:
        with self._conn() as c:
            cur = c.execute('DELETE FROM nv_chapters WHERE id=?', (int(chapter_id),))
            return cur.rowcount > 0

    def next_pending_chapter(self, novel_id: int):
        """按章序找第一章待生成(批量逐章链取下一章用)。"""
        with self._conn() as c:
            r = c.execute(
                'SELECT * FROM nv_chapters WHERE novel_id=? AND status IN ("pending","failed")'
                ' ORDER BY no, id LIMIT 1', (int(novel_id),)).fetchone()
            return dict(r) if r else None

    def novel_stats(self, novel_id: int) -> dict:
        with self._conn() as c:
            r = c.execute(
                'SELECT COUNT(*) AS n, SUM(CASE WHEN status="done" THEN 1 ELSE 0 END)'
                ' AS done_n, SUM(LENGTH(COALESCE(content,""))) AS chars'
                ' FROM nv_chapters WHERE novel_id=?', (int(novel_id),)).fetchone()
            return {'chapter_count': int(r['n'] or 0),
                    'chapter_done': int(r['done_n'] or 0),
                    'char_count': int(r['chars'] or 0)}

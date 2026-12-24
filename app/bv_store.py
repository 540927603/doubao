# -*- coding: utf-8 -*-
"""豆包批量视频: 本地分镜清单与批次存储(复用 data.db, 独立 bv_* 表)。"""
import json
import sqlite3
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bv_projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    root        TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    prompts_dir TEXT NOT NULL DEFAULT '',
    assets_dir  TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bv_batches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id     INTEGER NOT NULL DEFAULT 0,
    status         TEXT NOT NULL DEFAULT 'ready',
    stop_requested INTEGER NOT NULL DEFAULT 0,
    stop_reason    TEXT NOT NULL DEFAULT '',
    retry_mode     TEXT NOT NULL DEFAULT 'manual',
    max_rounds     INTEGER NOT NULL DEFAULT 3,
    ratio          TEXT NOT NULL DEFAULT '16:9',
    selection      TEXT NOT NULL DEFAULT '{}',
    created_at     INTEGER NOT NULL DEFAULT 0,
    updated_at     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bv_cards (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL DEFAULT 0,
    batch_id    INTEGER NOT NULL DEFAULT 0,
    card_no     TEXT NOT NULL DEFAULT '',
    episode     INTEGER NOT NULL DEFAULT 0,
    shot_no     INTEGER NOT NULL DEFAULT 0,
    source_file TEXT NOT NULL DEFAULT '',
    raw_text    TEXT NOT NULL DEFAULT '',
    feed_prompt TEXT NOT NULL DEFAULT '',
    refs        TEXT NOT NULL DEFAULT '[]',
    duration    REAL NOT NULL DEFAULT 0,
    ratio       TEXT NOT NULL DEFAULT '16:9',
    status      TEXT NOT NULL DEFAULT 'ready',
    error       TEXT NOT NULL DEFAULT '',
    task_id     INTEGER NOT NULL DEFAULT 0,
    attempt     INTEGER NOT NULL DEFAULT 0,
    video_path  TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(batch_id, card_no)
);
CREATE INDEX IF NOT EXISTS idx_bv_cards_batch ON bv_cards(batch_id, id);
CREATE INDEX IF NOT EXISTS idx_bv_cards_task ON bv_cards(task_id);
"""

_CARD_FIELDS = ('card_no', 'episode', 'shot_no', 'source_file', 'raw_text', 'feed_prompt',
                'refs', 'duration', 'ratio', 'status', 'error', 'task_id', 'attempt',
                'video_path', 'updated_at')
_BATCH_FIELDS = ('status', 'stop_requested', 'stop_reason', 'retry_mode', 'max_rounds',
                 'ratio', 'selection', 'updated_at')


class BvStore:
    def __init__(self, db_file: str):
        self.db_file = db_file
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=10000')
        return conn

    @staticmethod
    def _row(row) -> dict:
        if not row:
            return {}
        d = dict(row)
        if 'refs' in d:
            try:
                d['refs'] = json.loads(d.get('refs') or '[]')
            except ValueError:
                d['refs'] = []
        if 'selection' in d:
            try:
                d['selection'] = json.loads(d.get('selection') or '{}')
            except ValueError:
                d['selection'] = {}
        return d

    # ── 项目 ──
    def get_or_create_project(self, root: str, title: str = '', prompts_dir: str = '',
                              assets_dir: str = '') -> int:
        now = int(time.time())
        with self._conn() as c:
            row = c.execute('SELECT id FROM bv_projects WHERE root=?', (root,)).fetchone()
            if row:
                pid = int(row['id'])
                c.execute('UPDATE bv_projects SET title=?, prompts_dir=?, assets_dir=?, updated_at=? WHERE id=?',
                          (title or '', prompts_dir or '', assets_dir or '', now, pid))
                return pid
            cur = c.execute('INSERT INTO bv_projects(root,title,prompts_dir,assets_dir,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                            (root, title or '', prompts_dir or '', assets_dir or '', now, now))
            return int(cur.lastrowid)

    def get_project(self, project_id: int) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_projects WHERE id=?', (int(project_id),)).fetchone())

    def get_project_by_root(self, root: str) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_projects WHERE root=?', (root,)).fetchone())

    # ── 批次 ──
    def create_batch(self, project_id: int, ratio: str = '16:9', selection: dict = None,
                     retry_mode: str = 'manual', max_rounds: int = 3) -> int:
        now = int(time.time())
        with self._conn() as c:
            cur = c.execute('INSERT INTO bv_batches(project_id,status,retry_mode,max_rounds,ratio,selection,created_at,updated_at) '
                            'VALUES(?,?,?,?,?,?,?,?)',
                            (int(project_id), 'ready', retry_mode or 'manual', int(max_rounds or 3),
                             ratio or '16:9', json.dumps(selection or {}, ensure_ascii=False), now, now))
            return int(cur.lastrowid)

    def get_batch(self, batch_id: int) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_batches WHERE id=?', (int(batch_id),)).fetchone())

    def latest_batch(self, project_id: int) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_batches WHERE project_id=? ORDER BY id DESC LIMIT 1',
                                       (int(project_id),)).fetchone())

    def update_batch(self, batch_id: int, **fields) -> None:
        data = {k: v for k, v in fields.items() if k in _BATCH_FIELDS}
        if 'selection' in data and not isinstance(data['selection'], str):
            data['selection'] = json.dumps(data['selection'] or {}, ensure_ascii=False)
        data.setdefault('updated_at', int(time.time()))
        sets = ', '.join('%s=?' % k for k in data)
        with self._conn() as c:
            c.execute('UPDATE bv_batches SET %s WHERE id=?' % sets, list(data.values()) + [int(batch_id)])

    # ── 卡片 ──
    def replace_cards(self, project_id: int, batch_id: int, cards: list) -> int:
        now = int(time.time())
        with self._conn() as c:
            c.execute('DELETE FROM bv_cards WHERE batch_id=?', (int(batch_id),))
            n = 0
            for it in cards or []:
                c.execute(
                    'INSERT INTO bv_cards(project_id,batch_id,card_no,episode,shot_no,source_file,raw_text,'
                    'feed_prompt,refs,duration,ratio,status,error,task_id,attempt,video_path,created_at,updated_at) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (int(project_id), int(batch_id), it.get('card_no') or '', int(it.get('episode') or 0),
                     int(it.get('shot_no') or 0), it.get('source_file') or '', it.get('raw_text') or '',
                     it.get('feed_prompt') or '', json.dumps(it.get('refs') or [], ensure_ascii=False),
                     float(it.get('duration') or 0), it.get('ratio') or '16:9',
                     it.get('status') or 'ready', it.get('error') or '', 0,
                     int(it.get('attempt') or 0), it.get('video_path') or '', now, now))
                n += 1
            return n

    def list_cards(self, batch_id: int) -> list:
        with self._conn() as c:
            rows = c.execute('SELECT * FROM bv_cards WHERE batch_id=? ORDER BY episode, shot_no, id',
                             (int(batch_id),)).fetchall()
            return [self._row(r) for r in rows]

    def get_card(self, card_id: int) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_cards WHERE id=?', (int(card_id),)).fetchone())

    def get_card_by_task(self, task_id: int) -> dict:
        with self._conn() as c:
            return self._row(c.execute('SELECT * FROM bv_cards WHERE task_id=? ORDER BY id DESC LIMIT 1',
                                       (int(task_id),)).fetchone())

    def update_card(self, card_id: int, **fields) -> None:
        data = {k: v for k, v in fields.items() if k in _CARD_FIELDS}
        if 'refs' in data and not isinstance(data['refs'], str):
            data['refs'] = json.dumps(data['refs'] or [], ensure_ascii=False)
        data['updated_at'] = int(time.time())
        sets = ', '.join('%s=?' % k for k in data)
        with self._conn() as c:
            c.execute('UPDATE bv_cards SET %s WHERE id=?' % sets, list(data.values()) + [int(card_id)])

    def project_done_cards(self, project_id: int) -> list:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM bv_cards WHERE project_id=? AND status='done'", (int(project_id),)).fetchall()
            return [self._row(r) for r in rows]

    # ── 任务表读取(同库 tasks) ──
    def get_tasks(self, task_ids) -> dict:
        ids = [int(x) for x in (task_ids or []) if int(x or 0) > 0]
        if not ids:
            return {}
        ph = ','.join('?' * len(ids))
        with self._conn() as c:
            rows = c.execute('SELECT id,status,progress,error,result,params,account_key FROM tasks WHERE id IN (%s)' % ph, ids).fetchall()
            return {int(r['id']): dict(r) for r in rows}

    def update_task_files(self, task_id: int, old_path: str, new_path: str) -> None:
        """成片归档到项目目录后, 把任务 result 里的路径改成新路径。

        不改的话「豆包视频」任务列表里点那条记录会打开不存在的旧路径(死链)。"""
        if not task_id or not old_path or not new_path:
            return
        with self._conn() as c:
            row = c.execute('SELECT result FROM tasks WHERE id=?', (int(task_id),)).fetchone()
            if not row:
                return
            try:
                res = json.loads(row['result'] or '{}') or {}
            except ValueError:
                return
            if not isinstance(res, dict):
                return
            files = [str(x) for x in (res.get('files') or [])]
            if old_path not in files:
                return
            res['files'] = [new_path if x == old_path else x for x in files]
            c.execute('UPDATE tasks SET result=? WHERE id=?',
                      (json.dumps(res, ensure_ascii=False), int(task_id)))

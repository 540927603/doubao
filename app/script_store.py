# -*- coding: utf-8 -*-
"""剧本模式存储层(2026-11-18, 移植 test10 剧本模式)。

两个本地表(与任务队列同库 data.db):
- script_scripts   剧本主表(拆剧来源/手动来源共用, source 区分)
- script_episodes  集表(拆剧落库 / 手动逐集建)

设计原则(test10 同款): 状态全部落库, 编排器(script_orch)只在任务终态回调里
按库状态推进下一步 —— 不做内存态长流程, 断电/崩溃重启后按库重入。

产物目录: downloads/script/<剧本id>/
  split_answer.md  拆剧豆包全文    chars.json    角色形象(调试留档)
  char_<角色名>.png 定妆照         ep<N>_<taskid>.mp4  每集成片
  merged_<ts>.mp4  合并成片
"""
import json
import os
import re
import sqlite3
import time

# ── 输入上限(test10 DoubaoScript 同款口径) ──
MAX_SCRIPT_LEN = 10000       # 剧本正文
MAX_BIBLE_LEN = 2000         # 人物设定
MAX_TITLE_LEN = 60           # 剧本标题
MAX_EP_CONTENT = 500         # 单集画面(test10 EP_QUALITY_MAX_CHARS)
MAX_EP_SUMMARY = 120         # 单集摘要
MAX_FIXED_EPISODES = 30      # 固定集数上限(客户端口径: 每集=1条豆包视频, 30 集已是
                             # 3-4 个号当日额度的量, 防一键批量把额度烧穿)
MIN_EP_CONTENT = 20          # 手动建集画面下限(太短豆包没东西可拍)

# ── 状态机 ──
# 剧本: draft(手动待加集) splitting(拆剧中) ready(集已齐) split_failed(拆剧终败)
# 集:   pending → submitted → done / failed
# 定妆照(options_json.char_sheet): phase=empty|extracting|ready; status=idle|running|done
SCHEMA = """
CREATE TABLE IF NOT EXISTS script_scripts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL DEFAULT '',
    char_bible  TEXT NOT NULL DEFAULT '',
    script_text TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL DEFAULT 'auto',   -- auto=自动拆剧 / manual=手动逐集
    status      TEXT NOT NULL DEFAULT 'draft',  -- draft/splitting/ready/split_failed
    split_task_id INTEGER NOT NULL DEFAULT 0,   -- 拆剧任务行 id(防重复发起/状态回查)
    split_text  TEXT NOT NULL DEFAULT '',       -- 拆剧豆包全文留档(重新解析用)
    split_rounds INTEGER NOT NULL DEFAULT 0,    -- 拆剧已续答轮数(SPLIT_RESUME_MAX 上限)
    options_json TEXT NOT NULL DEFAULT '{}',    -- {gen:{ratio/sound/...}, char_sheet:{...}, auto_prep, auto_generate}
    error       TEXT NOT NULL DEFAULT '',       -- 最近一次终态错误(split_failed 等)
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS script_episodes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    script_id   INTEGER NOT NULL,
    episode_no  INTEGER NOT NULL,
    summary     TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending/submitted/done/failed
    video_task_id INTEGER NOT NULL DEFAULT 0,
    video_path  TEXT NOT NULL DEFAULT '',
    ref_used_json TEXT NOT NULL DEFAULT '',       -- 本集实际带上的参考素材快照
    error       TEXT NOT NULL DEFAULT '',
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_script_episodes ON script_episodes(script_id, episode_no);
"""


def _now() -> int:
    return int(time.time())


class ScriptStore:
    """剧本/集的本地存储。sqlite 连接每次现开(与队列/MergeManager 同范式)。"""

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

    # ── 剧本 CRUD ──
    def create_script(self, title, script_text, char_bible, source, options) -> int:
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO script_scripts(title, char_bible, script_text, source,'
                ' status, options_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)',
                (title, char_bible, script_text, source, 'draft',
                 json.dumps(options or {}, ensure_ascii=False), now, now))
            return cur.lastrowid

    def get_script(self, script_id):
        with self._conn() as c:
            return dict(c.execute(
                'SELECT * FROM script_scripts WHERE id=?', (script_id,)).fetchone() or {})

    def list_scripts(self, source: str = '', limit: int = 50) -> list:
        q, args = 'SELECT * FROM script_scripts', []
        if source:
            q += ' WHERE source=?'
            args.append(source)
        q += ' ORDER BY id DESC LIMIT ?'
        args.append(int(limit))
        with self._conn() as c:
            return [dict(r) for r in c.execute(q, args).fetchall()]

    def update_script(self, script_id, **fields):
        if not fields:
            return
        fields['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in fields)
        with self._conn() as c:
            c.execute('UPDATE script_scripts SET %s WHERE id=?' % cols,
                      tuple(fields.values()) + (script_id,))

    def set_options(self, script_id, options: dict):
        self.update_script(script_id, options_json=json.dumps(options, ensure_ascii=False))

    def delete_script(self, script_id) -> int:
        """删剧本连带删集; 返回删除的集数。产物目录由调用方清理。"""
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM script_episodes WHERE script_id=?',
                          (script_id,)).fetchone()[0]
            c.execute('DELETE FROM script_episodes WHERE script_id=?', (script_id,))
            c.execute('DELETE FROM script_scripts WHERE id=?', (script_id,))
            return int(n)

    # ── 集 CRUD ──
    def list_episodes(self, script_id) -> list:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                'SELECT * FROM script_episodes WHERE script_id=? ORDER BY episode_no',
                (script_id,)).fetchall()]

    def get_episode(self, ep_id):
        with self._conn() as c:
            return dict(c.execute(
                'SELECT * FROM script_episodes WHERE id=?', (ep_id,)).fetchone() or {})

    def replace_episodes(self, script_id, eps: list):
        """拆剧结果整体落库(test10 replaceEpisodes 同款: delete+重建)。
        eps: [{no, summary, content}]。危险操作 —— 已提交过视频的剧本调用前
        必须由编排器做 force 闸门(集会退回 pending, 关联丢失)。"""
        now = _now()
        with self._conn() as c:
            c.execute('DELETE FROM script_episodes WHERE script_id=?', (script_id,))
            for i, ep in enumerate(eps):
                c.execute(
                    'INSERT INTO script_episodes(script_id, episode_no, summary, content,'
                    " status, updated_at) VALUES(?,?,?,?, 'pending', ?)",
                    (script_id, i + 1, str(ep.get('summary') or '')[:MAX_EP_SUMMARY],
                     str(ep.get('content') or ''), now))

    def add_episode(self, script_id, content, summary='') -> int:
        """手动建集(append 到尾部)。"""
        with self._conn() as c:
            no = c.execute('SELECT COALESCE(MAX(episode_no),0)+1 FROM script_episodes'
                           ' WHERE script_id=?', (script_id,)).fetchone()[0]
            cur = c.execute(
                'INSERT INTO script_episodes(script_id, episode_no, summary, content,'
                " status, updated_at) VALUES(?,?,?,?, 'pending', ?)",
                (script_id, no, (summary or '')[:MAX_EP_SUMMARY], content, _now()))
            return cur.lastrowid

    def update_episode(self, ep_id, **fields):
        if not fields:
            return
        fields['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in fields)
        with self._conn() as c:
            c.execute('UPDATE script_episodes SET %s WHERE id=?' % cols,
                      tuple(fields.values()) + (ep_id,))

    def delete_episode(self, ep_id) -> bool:
        """删集并把剩余集 episode_no 重排为连续 1..K(test10 口径: 断号会让
        前情回顾"第X集"缺档)。删集是剧本级重排, 已生成的集 video_path 保留。"""
        with self._conn() as c:
            row = c.execute('SELECT script_id FROM script_episodes WHERE id=?',
                            (ep_id,)).fetchone()
            if not row:
                return False
            sid = row['script_id']
            c.execute('DELETE FROM script_episodes WHERE id=?', (ep_id,))
            rows = c.execute('SELECT id FROM script_episodes WHERE script_id=?'
                             ' ORDER BY episode_no', (sid,)).fetchall()
            for i, r in enumerate(rows):
                c.execute('UPDATE script_episodes SET episode_no=? WHERE id=?',
                          (i + 1, r['id']))
            return True

    def episode_counts(self, script_id) -> dict:
        with self._conn() as c:
            rows = c.execute('SELECT status, COUNT(*) n FROM script_episodes'
                             ' WHERE script_id=? GROUP BY status', (script_id,)).fetchall()
        d = {r['status']: r['n'] for r in rows}
        d['total'] = sum(d.values())
        return d

    # ── 产物目录 ──
    def script_dir(self, downloads_root: str, script_id: int) -> str:
        d = os.path.join(downloads_root, 'script', str(script_id))
        os.makedirs(d, exist_ok=True)
        return d

    def delete_script_dir(self, downloads_root: str, script_id: int) -> bool:
        d = os.path.join(downloads_root, 'script', str(script_id))
        if os.path.isdir(d):
            import shutil
            shutil.rmtree(d, ignore_errors=True)
            return True
        return False

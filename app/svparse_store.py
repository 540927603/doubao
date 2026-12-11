# -*- coding: utf-8 -*-
"""短视频解析记录存储层(2026-11-20)。

本地表 svparse_history(与任务队列同库 data.db): 每条下载产物(成功/失败)
落一行历史, UI「解析记录」分页展示 —— 工作区在下载终态自动清空后,
生成记录仍可回查(时间/平台/标题/文件/状态)。
"""
import sqlite3
import time

MAX_TITLE = 120
MAX_ERR = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS svparse_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at INTEGER NOT NULL DEFAULT 0,
    platform   TEXT    NOT NULL DEFAULT '',
    title      TEXT    NOT NULL DEFAULT '',
    vid        TEXT    NOT NULL DEFAULT '',
    file_path  TEXT    NOT NULL DEFAULT '',
    file_size  INTEGER NOT NULL DEFAULT 0,
    status     TEXT    NOT NULL DEFAULT 'ok',   -- ok / failed
    error      TEXT    NOT NULL DEFAULT '',
    url        TEXT    NOT NULL DEFAULT ''      -- 源地址(图文为 JSON 数组), 失败重下用
);
CREATE INDEX IF NOT EXISTS idx_svparse_history ON svparse_history(id DESC);
"""


class SvparseStore:
    def __init__(self, db_path: str, log_fn=print):
        self._db = db_path
        self._log = log_fn
        con = sqlite3.connect(self._db)
        try:
            con.executescript(SCHEMA)
            # 旧库迁移: 建表早于 url 字段(2026-11-26 重下功能), 补列
            cols = {r[1] for r in con.execute('PRAGMA table_info(svparse_history)')}
            if 'url' not in cols:
                con.execute("ALTER TABLE svparse_history "
                            "ADD COLUMN url TEXT NOT NULL DEFAULT ''")
            con.commit()
        finally:
            con.close()

    def record(self, platform: str, title: str, vid: str, file_path: str,
               file_size: int = 0, status: str = 'ok', error: str = '',
               url: str = '') -> None:
        try:
            con = sqlite3.connect(self._db)
            try:
                con.execute(
                    'INSERT INTO svparse_history(created_at, platform, title, vid,'
                    ' file_path, file_size, status, error, url)'
                    ' VALUES(?,?,?,?,?,?,?,?,?)',
                    (int(time.time()), str(platform or '')[:20],
                     str(title or '')[:MAX_TITLE], str(vid or '')[:64],
                     str(file_path or ''), int(file_size or 0),
                     'ok' if status == 'ok' else 'failed',
                     str(error or '')[:MAX_ERR], str(url or '')))
                con.commit()
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001 历史记录失败不阻塞下载主流程
            self._log('svparse 历史记录写入失败: %s' % e)

    def list_page(self, page: int = 1, size: int = 10) -> dict:
        page = max(1, int(page or 1))
        size = min(50, max(1, int(size or 10)))
        con = sqlite3.connect(self._db)
        con.row_factory = sqlite3.Row
        try:
            total = con.execute('SELECT COUNT(*) c FROM svparse_history') \
                .fetchone()['c']
            rows = con.execute(
                'SELECT * FROM svparse_history ORDER BY id DESC LIMIT ? OFFSET ?',
                (size, (page - 1) * size)).fetchall()
        finally:
            con.close()
        import math
        pages = max(1, math.ceil(total / size))
        return {'items': [dict(r) for r in rows], 'page': min(page, pages),
                'pages': pages, 'total': total}

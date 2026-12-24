# -*- coding: utf-8 -*-
"""带货/探店短剧(dsd/tds)第二代(2026-12-25): 本地批量队列 + 生成历史 + txt 导出。

**纯本机**: 只读写本机 data.db(独立 dsd_* 表)与本机下载目录,
不调任何云端接口, **不扣算力**。
AI 两步(识别卖点 / 生成分镜)仍由 bridge.py 走服务端 —— 本模块只负责
"排什么队 / 记什么历史 / 导出什么文件"。

对外三个能力:
  1) 队列: 一次多张素材 → 每张素材一个 job(串行跑), 可取消、可单条重试;
  2) 历史: 生成过的卖点 + 分镜存档, 可按 kind 筛, 可打开 / 重试 / 删除;
  3) 导出: 卖点 + 分镜 + 口播稿 → txt, 落到本机下载目录(downloads/dsd/)。

⚠ 与第四十八批的 4 个后端 P0 修复**互不冲突**:
  · 落库仍走 _sb_auto_assets_local(不扣算力) —— 本模块不碰落库链路;
  · hint 第 9 参透传 —— 由 bridge.dsd_points / dsd_script 负责, 本模块只存字符串;
  · 800 字上限不静默截断 —— 上限校验在 bridge + 前端, 本模块不做任何 [:N] 截断;
  · source 按 kind 区分 —— 落库链路不变。
"""
import json
import os
import re
import sqlite3
import time
import uuid

# 队列状态机
ST_PENDING = 'pending'
ST_RUNNING = 'running'
ST_DONE = 'done'
ST_FAILED = 'failed'
ST_CANCELED = 'canceled'

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dsd_batches (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT    NOT NULL DEFAULT 'dsd',
    params     TEXT    NOT NULL DEFAULT '{}',
    total      INTEGER NOT NULL DEFAULT 0,
    done       INTEGER NOT NULL DEFAULT 0,
    failed     INTEGER NOT NULL DEFAULT 0,
    canceled   INTEGER NOT NULL DEFAULT 0,
    status     TEXT    NOT NULL DEFAULT 'running',
    session_id TEXT    NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS dsd_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id   INTEGER NOT NULL DEFAULT 0,
    kind       TEXT    NOT NULL DEFAULT 'dsd',
    seq        INTEGER NOT NULL DEFAULT 0,
    label      TEXT    NOT NULL DEFAULT '',
    image      TEXT    NOT NULL DEFAULT '',
    remote     TEXT    NOT NULL DEFAULT '',
    status     TEXT    NOT NULL DEFAULT 'pending',
    error      TEXT    NOT NULL DEFAULT '',
    attempt    INTEGER NOT NULL DEFAULT 0,
    points     TEXT    NOT NULL DEFAULT '',
    shots      TEXT    NOT NULL DEFAULT '[]',
    charged    TEXT    NOT NULL DEFAULT '0',
    history_id INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dsd_jobs_batch ON dsd_jobs(batch_id, seq, id);
CREATE TABLE IF NOT EXISTS dsd_history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT    NOT NULL DEFAULT '',
    kind       TEXT    NOT NULL DEFAULT 'dsd',
    title      TEXT    NOT NULL DEFAULT '',
    image      TEXT    NOT NULL DEFAULT '',
    points     TEXT    NOT NULL DEFAULT '',
    shots      TEXT    NOT NULL DEFAULT '[]',
    params     TEXT    NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_dsd_history_kind ON dsd_history(kind, id);
"""

_JOB_FIELDS = ('status', 'error', 'attempt', 'points', 'shots', 'charged',
                'history_id', 'label', 'image', 'remote', 'kind')
_BATCH_FIELDS = ('total', 'done', 'failed', 'canceled', 'status', 'params', 'kind')


def _now() -> int:
    return int(time.time())


def _dumps(obj) -> str:
    try:
        return json.dumps(obj, ensure_ascii=False)
    except Exception:      # noqa: BLE001 坏数据不阻断
        return '{}'


def _loads(raw, default):
    try:
        val = json.loads(raw or '')
    except Exception:      # noqa: BLE001
        return default
    return val if isinstance(val, type(default)) else default


def export_text(kind: str, title: str, points: str, shots, params=None,
                created_at: int = 0) -> str:
    """把「卖点 + 分镜 + 口播稿」拼成一份 txt 正文(纯函数, 不落盘)。

    不做任何长度截断 —— 写什么就是什么。
    """
    kind = 'tds' if str(kind) == 'tds' else 'dsd'
    kind_cn = '探店短剧' if kind == 'tds' else '带货短剧'
    p = params if isinstance(params, dict) else {}
    rows = [x for x in (shots or []) if isinstance(x, dict)]
    total = 0
    for s in rows:
        try:
            total += int(s.get('seconds') or 0)
        except (TypeError, ValueError):
            pass
    when = time.strftime('%Y-%m-%d %H:%M:%S',
                         time.localtime(created_at or _now()))
    out = []
    out.append('=' * 46)
    out.append('%s · %s' % (kind_cn, str(title or '').strip() or '(未命名)'))
    out.append('生成时间: %s' % when)
    out.append('=' * 46)
    out.append('')
    out.append('【卖点文案】')
    pts = str(points or '').strip()
    out.append(pts if pts else '(空)')
    out.append('')
    out.append('【分镜脚本】共 %d 镜 / 约 %d 秒' % (len(rows), total))
    out.append('-' * 46)
    for i, s in enumerate(rows):
        sec = s.get('seconds')
        size = str(s.get('size') or '').strip()
        emo = str(s.get('emotion') or '').strip()
        head = '第 %d 镜' % (i + 1)
        meta = [x for x in (('%s 秒' % sec) if sec else '', size, emo) if x]
        if meta:
            head += ' | ' + ' | '.join(meta)
        out.append(head)
        out.append('  画面: %s' % (str(s.get('scene') or '').strip() or '(空)'))
        vo = str(s.get('voiceover') or '').strip()
        out.append('  口播: %s' % (vo if vo else '(空)'))
        out.append('')
    out.append('【口播稿(整篇)】')
    lines = []
    for i, s in enumerate(rows):
        vo = str(s.get('voiceover') or '').strip()
        if vo:
            lines.append('第%d镜: %s' % (i + 1, vo))
    out.append('\n'.join(lines) if lines else '(没有口播稿)')
    out.append('')
    out.append('【成片参数】')
    for label, key in (('画幅', 'ratio'), ('成片时长', 'duration'),
                       ('叙事风格', 'mode'), ('行业品类', 'industry'),
                       ('卖点方向', 'direction'), ('口播人设', 'persona')):
        v = p.get(key)
        if v in (None, '', 0):
            continue
        out.append('%s: %s' % (label, v))
    out.append('')
    return '\n'.join(out)


def safe_filename(name: str, default: str = 'dsd') -> str:
    """导出文件名: 去掉 Windows 非法字符, 保留中文。"""
    raw = str(name or '').strip()
    raw = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', raw)
    raw = raw.strip(' .')
    return raw[:80] or default


class DsdBatch:
    """带货/探店短剧第二批的本地存储(队列 + 历史)。

    构造时会生成一个 session_id —— 用来区分"本次会话"产生的历史。
    """

    def __init__(self, db_file: str, log_fn=None):
        self.db_file = db_file
        self._log = log_fn
        self.session_id = uuid.uuid4().hex[:12]
        with self._conn() as c:
            c.executescript(_SCHEMA)

    # ── 内部 ──
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=10000')
        return conn

    def _log_msg(self, msg: str) -> None:
        if self._log:
            try:
                self._log(msg)
            except Exception:      # noqa: BLE001 日志失败不阻断
                pass

    @staticmethod
    def _job_row(row) -> dict:
        if not row:
            return {}
        d = dict(row)
        d['shots'] = _loads(d.get('shots'), [])
        d['attempt'] = int(d.get('attempt') or 0)
        d['history_id'] = int(d.get('history_id') or 0)
        return d

    @staticmethod
    def _hist_row(row) -> dict:
        if not row:
            return {}
        d = dict(row)
        d['shots'] = _loads(d.get('shots'), [])
        d['params'] = _loads(d.get('params'), {})
        return d

    # ═══════════════ 队列 ═══════════════
    def create_batch(self, kind: str, items: list, params=None) -> dict:
        """建一个批量队列: items 每项 = 一个素材单元(一张图)。

        返回 {batch: {...}, jobs: [...]}。
        """
        k = 'tds' if str(kind) == 'tds' else 'dsd'
        arr = [x for x in (items or []) if isinstance(x, dict)]
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO dsd_batches(kind,params,total,done,failed,canceled,status,'
                'session_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                (k, _dumps(params or {}), len(arr), 0, 0, 0, 'running',
                 self.session_id, now, now))
            bid = int(cur.lastrowid)
            for i, it in enumerate(arr):
                c.execute(
                    'INSERT INTO dsd_jobs(batch_id,kind,seq,label,image,remote,status,error,'
                    'attempt,points,shots,charged,history_id,created_at,updated_at) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (bid, k, i + 1, str(it.get('label') or ''),
                     str(it.get('image') or ''), str(it.get('remote') or ''),
                     ST_PENDING, '', 0, '', '[]', '0', 0, now, now))
        self._log_msg('短剧向导批量队列已建: #%d 共 %d 项' % (bid, len(arr)))
        return self.get_batch(bid)

    def get_batch(self, batch_id: int) -> dict:
        try:
            bid = int(batch_id or 0)
        except (TypeError, ValueError):
            bid = 0
        if bid <= 0:
            return {}
        with self._conn() as c:
            row = c.execute('SELECT * FROM dsd_batches WHERE id=?', (bid,)).fetchone()
            if not row:
                return {}
            batch = dict(row)
            batch['params'] = _loads(batch.get('params'), {})
            batch['canceled'] = int(batch.get('canceled') or 0)
            jobs = c.execute(
                'SELECT * FROM dsd_jobs WHERE batch_id=? ORDER BY seq, id', (bid,)).fetchall()
        return {'batch': batch, 'jobs': [self._job_row(r) for r in jobs]}

    def claim_next(self, batch_id: int):
        """取下一个待跑项并置为 running(队列串行, 一次只领一个)。

        队列被取消 → 返回 None(不再领新活)。
        """
        bid = int(batch_id or 0)
        with self._conn() as c:
            row = c.execute('SELECT * FROM dsd_batches WHERE id=?', (bid,)).fetchone()
            if not row:
                return None
            if int(row['canceled'] or 0):
                return None
            job = c.execute(
                'SELECT * FROM dsd_jobs WHERE batch_id=? AND status=? ORDER BY seq, id LIMIT 1',
                (bid, ST_PENDING)).fetchone()
            if not job:
                return None
            now = _now()
            c.execute('UPDATE dsd_jobs SET status=?, attempt=attempt+1, updated_at=? WHERE id=?',
                      (ST_RUNNING, now, int(job['id'])))
            job = c.execute('SELECT * FROM dsd_jobs WHERE id=?', (int(job['id']),)).fetchone()
        return self._job_row(job)

    def finish_job(self, job_id: int, status: str, points: str = '', shots=None,
                   error: str = '', charged=0) -> dict:
        """把一项标记成 done / failed, 并回写批次计数。"""
        jid = int(job_id or 0)
        if jid <= 0:
            return {}
        now = _now()
        with self._conn() as c:
            job = c.execute('SELECT * FROM dsd_jobs WHERE id=?', (jid,)).fetchone()
            if not job:
                return {}
            bid = int(job['batch_id'])
            c.execute(
                'UPDATE dsd_jobs SET status=?, points=?, shots=?, error=?, charged=?, updated_at=? '
                'WHERE id=?',
                (status, str(points or ''), _dumps(shots or []), str(error or ''),
                 str(charged if charged is not None else 0), now, jid))
            c.execute('UPDATE dsd_batches SET done=done+?, failed=failed+?, updated_at=? WHERE id=?',
                      (1 if status == ST_DONE else 0, 1 if status == ST_FAILED else 0, now, bid))
            batch = c.execute('SELECT * FROM dsd_batches WHERE id=?', (bid,)).fetchone()
            if batch:
                left = c.execute(
                    'SELECT COUNT(*) AS n FROM dsd_jobs WHERE batch_id=? AND status IN (?,?)',
                    (bid, ST_PENDING, ST_RUNNING)).fetchone()
                st = batch['status']
                if int(batch['canceled'] or 0):
                    st = 'canceled'
                elif int(left['n'] or 0) <= 0:
                    st = 'done'
                c.execute('UPDATE dsd_batches SET status=?, updated_at=? WHERE id=?',
                          (st, now, bid))
            row = c.execute('SELECT * FROM dsd_jobs WHERE id=?', (jid,)).fetchone()
        return self._job_row(row)

    def set_job_history(self, job_id: int, history_id: int) -> dict:
        """把生成历史 id 记回队列项(方便从队列跳到历史)。"""
        jid = int(job_id or 0)
        if jid <= 0:
            return {}
        now = _now()
        with self._conn() as c:
            c.execute('UPDATE dsd_jobs SET history_id=?, updated_at=? WHERE id=?',
                      (int(history_id or 0), now, jid))
            row = c.execute('SELECT * FROM dsd_jobs WHERE id=?', (jid,)).fetchone()
        return self._job_row(row)

    def cancel_batch(self, batch_id: int) -> dict:
        """取消队列: 待跑的项直接置 canceled, 已经在跑的跑完就停。"""
        bid = int(batch_id or 0)
        now = _now()
        with self._conn() as c:
            row = c.execute('SELECT * FROM dsd_batches WHERE id=?', (bid,)).fetchone()
            if not row:
                return {'ok': False, 'msg': '队列不存在'}
            c.execute('UPDATE dsd_batches SET canceled=1, status=?, updated_at=? WHERE id=?',
                      ('canceled', now, bid))
            cur = c.execute(
                'UPDATE dsd_jobs SET status=?, updated_at=? WHERE batch_id=? AND status=?',
                (ST_CANCELED, now, bid, ST_PENDING))
            n = int(cur.rowcount or 0)
        self._log_msg('短剧向导批量队列已取消: #%d(作废 %d 项)' % (bid, n))
        return {'ok': True, 'canceled': n, 'batch': self.get_batch(bid)}

    def retry_job(self, batch_id: int, job_id: int) -> dict:
        """单条重试: 把一项重置成 pending(失败的、已取消的都能重来)。"""
        bid = int(batch_id or 0)
        jid = int(job_id or 0)
        now = _now()
        with self._conn() as c:
            job = c.execute('SELECT * FROM dsd_jobs WHERE id=? AND batch_id=?',
                            (jid, bid)).fetchone()
            if not job:
                return {'ok': False, 'msg': '队列里没有这一项'}
            c.execute(
                'UPDATE dsd_jobs SET status=?, error=?, updated_at=? WHERE id=?',
                (ST_PENDING, '', now, jid))
            c.execute('UPDATE dsd_batches SET canceled=0, status=?, updated_at=? WHERE id=?',
                      ('running', now, bid))
            c.execute('UPDATE dsd_batches SET done=MAX(0, done-?), failed=MAX(0, failed-?) '
                      'WHERE id=?',
                      (1 if job['status'] == ST_DONE else 0,
                       1 if job['status'] == ST_FAILED else 0, bid))
            row = c.execute('SELECT * FROM dsd_jobs WHERE id=?', (jid,)).fetchone()
        return {'ok': True, 'job': self._job_row(row),
                'batch': self.get_batch(bid)}

    def delete_batch(self, batch_id: int) -> dict:
        bid = int(batch_id or 0)
        with self._conn() as c:
            c.execute('DELETE FROM dsd_jobs WHERE batch_id=?', (bid,))
            c.execute('DELETE FROM dsd_batches WHERE id=?', (bid,))
        return {'ok': True}

    def latest_batch(self) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT id FROM dsd_batches ORDER BY id DESC LIMIT 1').fetchone()
        return self.get_batch(int(row['id'])) if row else {}

    # ═══════════════ 历史 ═══════════════
    def add_history(self, kind: str, points: str, shots, params=None,
                    title: str = '', image: str = '') -> dict:
        """记一条生成历史(卖点 + 分镜)。返回 {id: n}。"""
        k = 'tds' if str(kind) == 'tds' else 'dsd'
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO dsd_history(session_id,kind,title,image,points,shots,params,'
                'created_at) VALUES(?,?,?,?,?,?,?,?)',
                (self.session_id, k, str(title or ''), str(image or ''),
                 str(points or ''), _dumps(shots or []), _dumps(params or {}), now))
            hid = int(cur.lastrowid)
        return {'id': hid, 'created_at': now}

    def list_history(self, kind: str = '', session_only: bool = False,
                     limit: int = 100) -> list:
        sql = 'SELECT * FROM dsd_history'
        args = []
        if kind in ('dsd', 'tds'):
            sql += ' WHERE kind=?'
            args.append(kind)
        if session_only:
            sql += (' AND session_id=?' if ' WHERE ' in sql else ' WHERE session_id=?')
            args.append(self.session_id)
        sql += ' ORDER BY id DESC LIMIT ?'
        args.append(int(limit or 100))
        with self._conn() as c:
            rows = c.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = self._hist_row(r)
            d['in_session'] = (d.get('session_id') == self.session_id)
            out.append(d)
        return out

    def get_history(self, history_id: int) -> dict:
        try:
            hid = int(history_id or 0)
        except (TypeError, ValueError):
            return {}
        with self._conn() as c:
            row = c.execute('SELECT * FROM dsd_history WHERE id=?', (hid,)).fetchone()
        d = self._hist_row(row)
        if d:
            d['in_session'] = (d.get('session_id') == self.session_id)
        return d

    def delete_history(self, history_id: int) -> dict:
        try:
            hid = int(history_id or 0)
        except (TypeError, ValueError):
            hid = 0
        with self._conn() as c:
            cur = c.execute('DELETE FROM dsd_history WHERE id=?', (hid,))
        return {'ok': int(cur.rowcount or 0) > 0, 'id': hid}

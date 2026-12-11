# -*- coding: utf-8 -*-
"""任务终态事件上报器(2026-11-09 失败专用, 2026-11-19 扩为终态全采)。

目标: 代理后台「失败数量」点击可看到每个用户任务的失败明细, 2026-11-19 起
任务终态(成功/失败/取消)全部采回 /api/user/run_report → task_runs 表,
用户管理「豆包视频发起次数」点击弹窗可分页复盘每次豆包对话链路+会话链接 ——
"客户说已生成但代理看不到现场"(ren123 事故)不再靠猜。

设计:
- SQLite 持久化待发队列(data.db 同目录 fail_queue.db): 断网/未登录/退出都不丢事件,
  下次启动续传 —— 服务端 uk_user_uid 唯一键幂等, 重传不会重复计数
- 后台线程周期聚合上报(单批 ≤50 条, 服务端上限), 全程异常兜底绝不影响任务链路
- status=failed 时服务端同步镜像写 task_failures(失败列表口径不变, 旧 EXE 兼容)
- error(一句话总结, 服务端截 200 字) + detail(原始错误全文/成功摘要, 服务端截 1000 字):
  summarize() 把队列层 "ClassName: msg" 翻成代理看得懂的中文一句话,
  detail 保留原始错误全文 + 最后进度 + 任务元信息(豆包原文本就嵌在错误消息里)
"""
import json
import os
import sqlite3
import threading
import time
import uuid

# 一批最多发多少条(与服务端 run_report/fail_report 的 50 条上限一致)
BATCH_MAX = 50
# 本地待发积压上限(超出丢最旧): 防极端离线场景无界增长
QUEUE_CAP = 500
# 服务端各字段截断长度(客户端先截一遍, 避免白传)
ERR_MAX = 200
DETAIL_MAX = 1000
PROMPT_MAX = 500
# 2026-11-12 全链路上报扩展: prompt_full=完整提示词(不截 500), chain=整条执行链路
# 时间线 JSON(bridge 导出, DUMP_MAX 已限 80000)。服务端 MEDIUMTEXT 存储,
# 客户端再各截一道控制上传包体(单条失败事件最大 ~100KB, 单批 50 条可承受)
PROMPT_FULL_MAX = 20000
CHAIN_MAX = 80000
# 2026-11-23 产物文件名: 只报名称不回传文件(视频/图片等, 逗号分隔),
# 服务端 task_runs.files 截 1000, 客户端同步截一道控制包体
FILES_MAX = 1000

# 内部异常类名 → 代理视角一句话标签(没命中的类名前缀直接剥掉)
_CLASS_LABELS = (
    ('_Rejected', '豆包拒绝或未按预期返回'),
    ('_CaptchaBlocked', '验证码识别被拦'),
    ('_TaskCanceled', '任务被取消'),
    ('ApiError', '服务器接口报错'),
    ('KickedError', '登录已失效'),
)
# 纯技术类名前缀: 一句话总结里剥掉(代理看不懂, 原文保留在 detail 里)
_CLASS_STRIP = ('RuntimeError', 'PlaywrightTimeoutError', 'TimeoutError',
                'ValueError', 'KeyError', 'OSError', 'Exception', 'Error')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fail_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    uid          TEXT NOT NULL,
    biz          TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'failed',
    task_id      INTEGER NOT NULL DEFAULT 0,
    account_name TEXT NOT NULL DEFAULT '',
    prompt       TEXT NOT NULL DEFAULT '',
    prompt_full  TEXT NOT NULL DEFAULT '',
    error        TEXT NOT NULL DEFAULT '',
    detail       TEXT NOT NULL DEFAULT '',
    files        TEXT NOT NULL DEFAULT '',
    chain        TEXT NOT NULL DEFAULT '',
    duration     INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL DEFAULT 0
);
"""


def summarize(err: str) -> str:
    """队列层 error 字符串(如 "_Rejected: 豆包原文…") → 给代理看的一句话总结。

    豆包原文摘录保留在总结里(代理就是要看豆包回了什么), 内部类名翻成中文,
    换行压平, 超 200 截断(与服务端 error 字段宽度一致)。
    """
    s = ' '.join(str(err or '').split()) or '未知错误'
    for cls, label in _CLASS_LABELS:
        if s.startswith(cls + ':'):
            body = s[len(cls) + 1:].strip()
            s = ('%s: %s' % (label, body)) if body else label
            break
    else:
        for cls in _CLASS_STRIP:
            if s.startswith(cls + ':'):
                s = s[len(cls) + 1:].strip()
                break
    return s[:ERR_MAX]


class FailReporter:
    """失败事件持久化队列 + 周期上报线程。add() 线程安全, 永不抛异常。"""

    def __init__(self, api, version: str = '', log_fn=None,
                 flush_interval: float = 10.0):
        self._api = api                      # app.api_client.ApiClient
        self._version = str(version or '')
        self._log = log_fn or (lambda msg: print('[failrep] %s' % msg, flush=True))
        self._interval = max(5.0, float(flush_interval))
        self._db_file = ''   # 真值由 start(db_file) 注入(与 data.db 同目录)
        self._lock = threading.Lock()
        self._thread = None
        self._stop_evt = threading.Event()

    # ── 存储(懒建库: db 文件路径由 start(db_file) 注入, 桥层持有 paths.db_file 同目录) ──
    def start(self, db_file: str):
        self._db_file = db_file
        try:
            os.makedirs(os.path.dirname(db_file) or '.', exist_ok=True)
            with self._conn() as c:
                c.executescript(_SCHEMA)
                # 2026-11-12 存量库升级: 老版 fail_queue.db 没有新列, ALTER 补齐
                # (CREATE TABLE IF NOT EXISTS 不会给已存在的表加列)
                # 2026-11-19 终态全采: status(默认 failed=历史失败事件)/duration 补齐
                cols = {r['name'] for r in c.execute('PRAGMA table_info(fail_events)')}
                for col, ddl in (('prompt_full', 'TEXT'), ('chain', 'TEXT'),
                                 ('status', "TEXT NOT NULL DEFAULT 'failed'"),
                                 ('duration', 'INTEGER NOT NULL DEFAULT 0'),
                                 ('files', "TEXT NOT NULL DEFAULT ''")):
                    if col not in cols:
                        c.execute("ALTER TABLE fail_events ADD COLUMN %s %s" % (col, ddl))
        except Exception as e:  # noqa: BLE001 库损坏也照常起线程(仅丢本地缓存)
            self._log('fail_queue.db 初始化失败(忽略): %s' % e)
        if not (self._thread and self._thread.is_alive()):
            self._stop_evt.clear()
            self._thread = threading.Thread(target=self._flush_loop,
                                            name='t15-fail-reporter', daemon=True)
            self._thread.start()
            left = self.pending_count()
            if left:
                self._log('有 %d 条历史终态事件待续传' % left)
            self._log('终态事件上报线程已启动(每 %ds 一拍, 批量 %d 条)' % (self._interval, BATCH_MAX))

    def stop(self):
        self._stop_evt.set()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=10000')
        return conn

    def pending_count(self) -> int:
        try:
            with self._conn() as c:
                return int(c.execute('SELECT COUNT(*) n FROM fail_events').fetchone()['n'])
        except Exception:  # noqa: BLE001
            return 0

    # ── 入队(任务线程调用, 绝不抛) ──
    def add(self, biz: str, task_id: int, account_name: str, prompt: str,
            error: str, detail: str, prompt_full: str = '', chain: str = '',
            status: str = 'failed', duration: int = 0, files: str = ''):
        try:
            now = int(time.time())
            uid = uuid.uuid4().hex   # 32 位字母数字, 服务端 uk_user_uid 幂等键
            st = str(status or 'failed').lower()
            if st not in ('done', 'failed', 'canceled'):
                st = 'failed'
            with self._lock, self._conn() as c:
                c.execute(
                    'INSERT INTO fail_events(uid, biz, status, task_id, account_name, '
                    'prompt, prompt_full, error, detail, files, chain, duration, created_at) '
                    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (uid, str(biz or ''), st, int(task_id or 0), str(account_name or '')[:100],
                     str(prompt or '')[:PROMPT_MAX], str(prompt_full or '')[:PROMPT_FULL_MAX],
                     summarize(error) if st == 'failed' else '',
                     str(detail or '')[:DETAIL_MAX], str(files or '')[:FILES_MAX],
                     str(chain or '')[:CHAIN_MAX],
                     max(0, min(86400, int(duration or 0))), now))
                # 积压超上限丢最旧(只丢本地缓存, 不丢新事件)
                c.execute('DELETE FROM fail_events WHERE id NOT IN '
                          '(SELECT id FROM fail_events ORDER BY id DESC LIMIT ?)',
                          (QUEUE_CAP,))
                n = int(c.execute('SELECT COUNT(*) n FROM fail_events').fetchone()['n'])
            self._log('终态事件 #%s(status=%s) 已入队待上报: %s'
                      % (task_id, st, (summarize(error) if st == 'failed' else st)[:120]))
            if n >= QUEUE_CAP:
                self._log('终态事件本地积压已达上限 %d, 最旧事件已丢弃' % n)
        except Exception as e:  # noqa: BLE001 入队失败绝不影响任务链路
            self._log('终态事件入队异常(忽略): %s' % e)

    # ── 上报线程 ──
    def _flush_loop(self):
        while not self._stop_evt.wait(self._interval):
            try:
                self.flush_once()
            except Exception as e:  # noqa: BLE001 上报线程绝不退出
                self._log('上报循环异常(忽略): %s' % e)

    def flush_once(self) -> dict:
        """取最旧一批上报, 成功删本地, 失败保留等下拍。返回 {sent, left}。

        2026-11-19 终态全采: 走 /api/user/run_report(task_runs, 成功/失败/取消都存)。
        兜底: 极端场景服务端尚无该接口(路径不存在/方法不存在)时, failed 行回退
        老 /api/user/fail_report, done/canceled 行丢弃(老服务端无落表, 重传无意义)。
        """
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT * FROM fail_events ORDER BY id ASC LIMIT ?', (BATCH_MAX,))]
        if not rows:
            return {'sent': 0, 'left': 0}
        items = [{
            'uid': r['uid'], 'biz': r['biz'],
            'status': r.get('status') or 'failed', 'task_id': r['task_id'],
            'account_name': r['account_name'], 'prompt': r['prompt'],
            'prompt_full': r['prompt_full'], 'error': r['error'], 'detail': r['detail'],
            'files': r.get('files') or '',
            'chain': r['chain'], 'duration': r.get('duration') or 0,
        } for r in rows]
        try:
            self._api.run_report(items, client_version=self._version)
        except Exception as e:  # noqa: BLE001 接口缺失兜底: 老服务端无 run_report
            msg = str(e)
            if ('run_report' not in msg and '404' not in msg
                    and '方法不存在' not in msg and 'route' not in msg.lower()):
                raise
            failed_items = [it for it in items if it['status'] == 'failed']
            if failed_items:
                self._api.fail_report(failed_items, client_version=self._version)
        # 服务端 2xx 才走到这(异常已抛出, 本地记录保留)
        with self._lock, self._conn() as c:
            c.executemany('DELETE FROM fail_events WHERE id=?',
                          [(r['id'],) for r in rows])
            left = int(c.execute('SELECT COUNT(*) n FROM fail_events').fetchone()['n'])
        self._log('终态事件已上报 %d 条, 待发余 %d' % (len(rows), left))
        return {'sent': len(rows), 'left': left}

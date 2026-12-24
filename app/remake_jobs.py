# -*- coding: utf-8 -*-
"""爆品复刻后台任务队列(2026-12-25 · P50 第五十批)。

背景: 客户反馈「爆款复刻」在前台全屏遮罩里同步跑完(上传→拆解→截帧→重绘),
一跑就是几分钟, 整窗卡住不能干别的。本模块把复刻统一改成**后台任务**:

- 状态机: queued(排队) → running(执行中) → succeeded / failed / canceled
- 队列: 同时最多 MAX_CONCURRENCY 个作业(默认 3, 环境变量 T15_RKX_JOB_CONCURRENCY
  可调), 其余排队等待; 前端「正在运行中的任务」列表实时看进度
- 限流: 拆解共享 ANALYZE_MIN_GAP(6 秒)最小间隔(服务端 ANL 限流 5 秒/次, 留余量);
  服务端另有限流 ANALYZE_HOURLY_LIMIT(30 次/小时), 前端必须明示
- 持久化: 独立 SQLite(rkx_jobs 表, 独立 db 文件, 不碰其它模块的表);
  崩溃恢复把 running 标记为 canceled
- 结单: **终态一律回写 remake/finish**(成功 ok=True / 失败·取消 ok=False),
  服务端不再留一堆 analyzed 中间态; 另外把服务端过期仍卡 analyzed 的会话
  自动关单(reconcile_stale)
- 事件: push_fn('rkx_job_event', 作业视图) → 前端原位热更 + 兜底轮询

纯标准库实现(core 回调全部由 bridge 注入), 便于本地 mock 单测;
本模块不 import 任何同包模块(视频截帧/上传等能力全部走 core 注入)。
"""
import base64
import os
import sqlite3
import threading
import time

JOB_EVENT = 'rkx_job_event'         # 前端 __onAuthEvent 分支名
JOB_STATES = ('queued', 'running', 'succeeded', 'failed', 'canceled')
TERMINAL_STATES = ('succeeded', 'failed', 'canceled')

# 并发作业上限(同时最多几个复刻在跑, 其余排队)。2~3 个为宜:
# 太多会同时占满服务端 AI 通道并撞 30 次/小时限流。
try:
    MAX_CONCURRENCY = max(1, min(8, int(os.environ.get('T15_RKX_JOB_CONCURRENCY') or 3)))
except (TypeError, ValueError):
    MAX_CONCURRENCY = 3
ANALYZE_MIN_GAP = 6.0                # 拆解调用最小间隔(服务端 ANL 限流 5 秒/次, 留余量)
ANALYZE_TIMEOUT = 900              # 后台任务拆解超时(前台 330s < 服务端扣费时长, 后台给足窗口)
REDRAW_TIMEOUT = 600               # 后台任务重绘超时(前台 180s < 服务端出图时长)
ANALYZE_HOURLY_LIMIT = 30           # 服务端拆解限流: 30 次/小时(前端必须明示)
JOB_HISTORY_MAX = 100               # 本地任务表保留条数
STALE_SESSION_AGE = 3600            # 服务端 analyzed 中间态超过 1 小时才自动关单
RECONCILE_MIN_GAP = 1800             # 自动关单最多每 30 分钟跑一次


class JobError(Exception):
    """可读失败(失败原因直接透传给用户)。"""


class _Canceled(Exception):
    """用户取消(内部信号, 不对外暴露)。"""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS rkx_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',
    video_path  TEXT NOT NULL DEFAULT '',
    video_name  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'queued',
    stage       TEXT NOT NULL DEFAULT '排队中',
    detail      TEXT NOT NULL DEFAULT '',
    progress    INTEGER NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    token       TEXT NOT NULL DEFAULT '',
    rec_id      TEXT NOT NULL DEFAULT '',
    attempt     INTEGER NOT NULL DEFAULT 1,
    cancel_flag INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL DEFAULT 0,
    started_at  INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_rkx_jobs_status ON rkx_jobs(status, id);
"""


class RemakeJobs:
    """爆品复刻后台任务管理器: SQLite 持久化 + 调度线程 + 作业线程 + 事件推送。

    core 回调由 bridge 注入(与单条/批量流程同一实现, 保持口径一致):
      upload(path)                 → {file,duration,...}
      analyze(file, dur)           → {token,timestamps:[{ts,desc}],...}
      frames_local(path, ts, out)  → 本机截帧产物路径('' = 本机截不出)
      frame_save(b64, ts)          → {url}
      frame_extract(file, ts)      → {url}(服务端 ffmpeg 兜底)
      redraw(token, frames, name)  → {record:{id,...},prompt,...}
      finish(token, ok, err)       → 结单回写(remake/finish)
      cfg()                        → {max_mb,max_seconds,...}
      history(page, size)          → 服务端历史(自动关单用)
    """

    def __init__(self, db_file: str, log_fn, push_fn, cores: dict):
        self._db = db_file
        self._log = log_fn
        self._push = push_fn
        self._upload = cores['upload']
        self._analyze = cores['analyze']
        self._frames_local = cores['frames_local']
        self._frame_save = cores['frame_save']
        self._frame_extract = cores['frame_extract']
        self._redraw = cores['redraw']
        self._finish = cores['finish']
        self._cfg = cores.get('cfg') or (lambda: {})
        self._history = cores.get('history') or (lambda p, s: {})
        self._lock = threading.Lock()
        self._anl_lock = threading.Lock()
        self._anl_at = 0.0           # 上次拆解发起时刻(全作业共享, 防连击限流)
        self._active = set()         # 正在跑的作业 id(调度器视角)
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._last_reconcile = 0.0
        d = os.path.dirname(os.path.abspath(db_file))
        if d:
            os.makedirs(d, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)
        self._recover()
        self._dispatcher = threading.Thread(target=self._dispatch_loop,
                                            name='t15-rkxjob-dispatch', daemon=True)
        self._dispatcher.start()

    # ── SQLite ────────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=10000')
        return conn

    @staticmethod
    def _row(row) -> dict:
        return dict(row) if row else {}

    def _rows(self, sql: str, args=()) -> list:
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def _get(self, job_id: int) -> dict:
        rows = self._rows('SELECT * FROM rkx_jobs WHERE id=?', (int(job_id or 0),))
        return self._row(rows[0]) if rows else {}

    def _update(self, job_id: int, **fields):
        if not fields:
            return
        sets = ', '.join('%s=?' % k for k in fields)
        args = list(fields.values()) + [int(job_id or 0)]
        with self._conn() as c:
            c.execute('UPDATE rkx_jobs SET %s WHERE id=?' % sets, args)

    def _insert(self, job: dict) -> int:
        cols = ('name', 'video_path', 'video_name', 'status', 'stage', 'detail',
                'progress', 'error', 'token', 'rec_id', 'attempt', 'cancel_flag',
                'created_at', 'started_at', 'finished_at')
        vals = [job.get(k) for k in cols]
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO rkx_jobs(%s) VALUES(%s)'
                % (','.join(cols), ','.join('?' * len(cols))), vals)
            return int(cur.lastrowid)

    # ── 崩溃恢复 ──────────────────────────────────────────────
    def _recover(self):
        """上次退出时还在 running 的作业 → canceled, 并把服务端会话结单关掉。

        这一步直接对应「服务端日志一片 analyzed 中间态」的根因:
        客户端异常退出后没人回写 remake/finish, 会话永远停在 analyzed。"""
        rows = self._rows("SELECT * FROM rkx_jobs WHERE status='running'")
        if not rows:
            return
        for r in rows:
            self._update(r['id'], status='canceled', stage='已中断',
                         error='客户端中途退出, 任务中断', finished_at=int(time.time()))
        self._log('复刻任务恢复: %d 个中断作业已标记为已取消' % len(rows))
        toks = [(str(r.get('token') or ''), str(r.get('error') or '')) for r in rows]
        toks = [t for t in toks if t[0]]

        def _close():
            for tok, err in toks:
                self._finish_quiet(tok, False, err or '客户端中途退出, 任务中断')
        if toks:
            threading.Thread(target=_close, name='t15-rkxjob-recover', daemon=True).start()

    # ── 对外视图 ──────────────────────────────────────────────
    @staticmethod
    def view(job: dict) -> dict:
        """精简作业视图(推前端/列表用)。"""
        job = job or {}
        now = int(time.time())
        st = job.get('started_at') or 0
        fin = job.get('finished_at') or 0
        if st and not fin:
            elapsed = max(0, now - st)
        elif st and fin:
            elapsed = max(0, fin - st)
        else:
            elapsed = 0
        return {
            'id': job.get('id'),
            'name': job.get('name'),
            'video_name': job.get('video_name') or '',
            'status': job.get('status') or 'queued',
            'stage': job.get('stage') or '',
            'detail': job.get('detail') or '',
            'progress': int(job.get('progress') or 0),
            'error': job.get('error') or '',
            'rec_id': job.get('rec_id') or '',
            'attempt': int(job.get('attempt') or 1),
            'created_at': int(job.get('created_at') or 0),
            'started_at': int(st or 0),
            'finished_at': int(fin or 0),
            'elapsed': elapsed,
        }

    def list_jobs(self, limit: int = JOB_HISTORY_MAX) -> list:
        rows = self._rows('SELECT * FROM rkx_jobs ORDER BY id DESC LIMIT ?',
                          (int(limit or JOB_HISTORY_MAX),))
        return [self.view(r) for r in rows]

    def get_view(self, job_id: int) -> dict:
        return self.view(self._get(job_id))

    def active_count(self) -> int:
        rows = self._rows("SELECT id FROM rkx_jobs WHERE status IN ('queued','running')")
        return len(rows)

    # ── 生命周期 ──────────────────────────────────────────────
    def start(self, video_path: str, video_name: str = '', name: str = '',
              attempt: int = 1) -> dict:
        """新建复刻作业(入队)。立即返回, 全链在后台线程跑。"""
        p = str(video_path or '')
        if not p or not os.path.isfile(p):
            raise JobError('视频文件不存在, 请重新选择视频')
        try:
            size = os.path.getsize(p)
        except OSError:
            raise JobError('视频文件读取失败')
        if size <= 0:
            raise JobError('视频文件为空')
        cfg = {}
        try:
            cfg = self._cfg() or {}
        except Exception as e:  # noqa: BLE001 取配置失败按默认上限走(服务端还会拦)
            self._log('复刻任务取服务端配置失败(按默认上限走): %s' % e)
        vname = str(video_name or '').strip()[:80] or os.path.basename(p)
        job = {
            'name': str(name or '').strip()[:60] or vname,
            'video_path': p,
            'video_name': vname,
            'status': 'queued',
            'stage': '排队中',
            'detail': '等待空闲执行位(同时最多 %d 个)' % MAX_CONCURRENCY,
            'progress': 0,
            'error': '',
            'token': '',
            'rec_id': '',
            'attempt': int(attempt or 1),
            'cancel_flag': 0,
            'created_at': int(time.time()),
            'started_at': 0,
            'finished_at': 0,
        }
        job['detail'] = '视频 %.1f MB · 同时最多 %d 个任务' % (
            size / 1048576.0, MAX_CONCURRENCY)
        if cfg:
            mb = int(cfg.get('max_mb') or 0)
            if mb and size > mb * 1048576:
                raise JobError('视频 %.1fMB 超过 %dMB 上限, 请压缩后再试'
                               % (size / 1048576.0, mb))
        job_id = self._insert(job)
        self._emit(job_id)
        self._wake.set()
        self._log('复刻任务 #%d 已入队: %s' % (job_id, job['name']))
        return self.get_view(job_id)

    def cancel(self, job_id: int) -> dict:
        """取消任务(排队中直接取消; 执行中在当前步骤后停止)。"""
        jid = int(job_id or 0)
        job = self._get(jid)
        if not job:
            return {'ok': False, 'msg': '任务不存在'}
        if job.get('status') in TERMINAL_STATES:
            return {'ok': False, 'msg': '任务已结束, 无需取消'}
        self._update(jid, cancel_flag=1)
        if job.get('status') == 'queued':
            self._update(jid, status='canceled', stage='已取消',
                         error='用户取消', finished_at=int(time.time()))
            self._emit(jid)
            self._finish_quiet(str(job.get('token') or ''), False, '用户取消')
        else:
            self._update(jid, stage='正在取消…', detail='当前步骤完成后停止')
            self._emit(jid)
        self._log('复刻任务 #%d 收到取消请求' % jid)
        return {'ok': True, 'msg': '正在取消, 当前步骤完成后停止'}

    def delete(self, job_id: int) -> dict:
        """删除任务记录(进行中不可删)。"""
        jid = int(job_id or 0)
        job = self._get(jid)
        if not job:
            return {'ok': False, 'msg': '任务不存在'}
        if job.get('status') in ('queued', 'running'):
            return {'ok': False, 'msg': '任务进行中, 请先取消再删除'}
        with self._conn() as c:
            c.execute('DELETE FROM rkx_jobs WHERE id=?', (jid,))
        self._log('复刻任务 #%d 已删除' % jid)
        return {'ok': True, 'msg': '已删除'}

    def retry(self, job_id: int) -> dict:
        """重试: 用同一视频重新入队一条新作业(attempt+1)。"""
        jid = int(job_id or 0)
        job = self._get(jid)
        if not job:
            return {'ok': False, 'msg': '任务不存在'}
        if job.get('status') in ('queued', 'running'):
            return {'ok': False, 'msg': '任务还在进行中, 无需重试'}
        if not job.get('video_path') or not os.path.isfile(str(job.get('video_path'))):
            return {'ok': False, 'msg': '原视频文件已不在本机, 请重新选择视频'}
        try:
            new = self.start(job.get('video_path'), job.get('video_name'),
                             job.get('name'), int(job.get('attempt') or 1) + 1)
        except JobError as e:
            return {'ok': False, 'msg': str(e)}
        return {'ok': True, 'msg': '已重新排队', 'data': {'job': new}}

    # ── 调度 ──────────────────────────────────────────────────
    def _dispatch_loop(self):
        while not self._stop.is_set():
            try:
                self._dispatch()
            except Exception as e:  # noqa: BLE001 调度异常不杀线程
                self._log('复刻任务调度异常: %s' % e)
            self._wake.wait(1.0)
            self._wake.clear()

    def _dispatch(self):
        """从队头取作业开跑, 并发不超过 MAX_CONCURRENCY。"""
        with self._lock:
            running = len(self._active)
            if running >= MAX_CONCURRENCY:
                return
            queued = self._rows(
                "SELECT id FROM rkx_jobs WHERE status='queued' ORDER BY id ASC")
            for r in queued:
                if running >= MAX_CONCURRENCY:
                    break
                jid = int(r['id'])
                if jid in self._active:
                    continue
                self._active.add(jid)
                running += 1
                threading.Thread(target=self._run, args=(jid,),
                                 name='t15-rkxjob-%d' % jid, daemon=True).start()

    # ── 作业线程 ──────────────────────────────────────────────
    def _emit(self, job_id: int):
        """落库后推送作业视图(前端原位热更)。"""
        try:
            self._push(JOB_EVENT, self.get_view(job_id))
        except Exception as e:  # noqa: BLE001 推送失败不影响流程
            self._log('复刻任务事件推送失败: %s' % e)

    def _stage(self, job_id: int, stage: str, detail: str = '', progress: int = 0):
        self._update(job_id, stage=stage, detail=detail, progress=int(progress or 0))
        self._emit(job_id)

    def _is_canceled(self, job_id: int) -> bool:
        row = self._rows('SELECT cancel_flag FROM rkx_jobs WHERE id=?',
                         (int(job_id or 0),))
        return bool(row and int(row[0].get('cancel_flag') or 0))

    def _check_cancel(self, job_id: int):
        if self._is_canceled(job_id):
            raise _Canceled()

    def _run(self, job_id: int):
        """作业主体: 上传 → 拆解 → 截帧 → 重绘; 终态统一收口并回写结单。"""
        token = ''
        try:
            job = self._get(job_id)
            if not job:
                return
            if job.get('status') != 'queued':
                return
            self._update(job_id, status='running', started_at=int(time.time()),
                         stage='准备中', detail='开始执行')
            self._emit(job_id)
            self._check_cancel(job_id)
            # ── ① 上传 ──
            self._stage(job_id, '上传视频', '视频上传中, 大视频可能需要 1-2 分钟…', 5)
            up = self._upload(job['video_path']) or {}
            file_id = str(up.get('file') or '')
            if not file_id:
                raise JobError('视频上传失败(服务端未返回文件号)')
            duration = float(up.get('duration') or 0)
            self._check_cancel(job_id)
            # ── ② 拆解(共享最小间隔, 防连击撞服务端限流) ──
            self._stage(job_id, 'AI 拆解镜头', 'AI 正在看片拆解镜头, 约 10-60 秒…', 20)
            with self._anl_lock:
                gap = ANALYZE_MIN_GAP - (time.time() - self._anl_at)
                if gap > 0:
                    time.sleep(gap)
                self._anl_at = time.time()
            anl = self._analyze(file_id, duration) or {}
            token = str(anl.get('token') or '')
            if not token:
                raise JobError('拆解失败(服务端未返回会话)')
            self._update(job_id, token=token)
            self._check_cancel(job_id)
            # ── ③ 截帧(本机 ffmpeg 优先, 失败走服务端兜底) ──
            frames = self._grab_frames(job_id, job, file_id, anl)
            self._check_cancel(job_id)
            # ── ④ 重绘 ──
            self._stage(job_id, 'AI 重绘参考图', 'AI 重绘参考图中, 约 20-90 秒…', 80)
            core = self._redraw(token, frames, job.get('name') or '') or {}
            rec = core.get('record') or {}
            rec_id = str(rec.get('id') or '')
            imgs = len(rec.get('images') or [])
            self._update(job_id, status='succeeded', stage='完成', progress=100,
                         detail='重绘 %d 张参考图, 已存入复刻记录' % imgs,
                         rec_id=rec_id, finished_at=int(time.time()))
            self._emit(job_id)
            self._finish_quiet(token, True, '')
            self._log('复刻任务 #%d 完成: %s' % (job_id, job.get('name')))
        except _Canceled:
            self._update(job_id, status='canceled', stage='已取消',
                         error='用户取消', finished_at=int(time.time()))
            self._emit(job_id)
            self._finish_quiet(token, False, '用户取消')
            self._log('复刻任务 #%d 已取消' % job_id)
        except Exception as e:  # noqa: BLE001 单作业失败不拖垮其它作业
            err = str(e)[:200] or '未知错误'
            self._update(job_id, status='failed', stage='失败', error=err,
                         finished_at=int(time.time()))
            self._emit(job_id)
            self._finish_quiet(token, False, err)
            self._log('复刻任务 #%d 失败: %s' % (job_id, err))
        finally:
            with self._lock:
                self._active.discard(job_id)

    def _grab_frames(self, job_id: int, job: dict, file_id: str, anl: dict) -> list:
        """关键帧截取: 本机 ffmpeg 优先, 失败走服务端兜底(与批量流程同口径)。"""
        tss = [t for t in (anl.get('timestamps') or []) if isinstance(t, dict)]
        if not tss:
            raise JobError('拆解未选出关键帧')
        out_dir = os.path.join(os.path.dirname(os.path.abspath(self._db)),
                               'frames', str(job_id))
        frames = []
        for k, fr in enumerate(tss, 1):
            self._check_cancel(job_id)
            ts = float(fr.get('ts') or 0)
            url = ''
            try:
                out = os.path.join(out_dir, 'f%02d.jpg' % k)
                jpg = self._frames_local(job.get('video_path') or '', ts, out) or ''
                if jpg and os.path.isfile(jpg):
                    with open(jpg, 'rb') as f:
                        b64 = base64.b64encode(f.read()).decode('ascii')
                    url = (self._frame_save(b64, ts) or {}).get('url') or ''
            except _Canceled:
                raise
            except Exception as e:  # noqa: BLE001 本机截帧失败 → 服务端兜底
                self._log('复刻任务 #%d 本机截帧失败 ts=%s(%s), 走服务端兜底'
                          % (job_id, ts, str(e)[:80]))
            if not url:
                try:
                    url = (self._frame_extract(file_id, ts) or {}).get('url') or ''
                except Exception as e:  # noqa: BLE001
                    self._log('复刻任务 #%d 服务端截帧失败 ts=%s(%s)'
                              % (job_id, ts, str(e)[:80]))
            if url:
                frames.append({'ts': ts, 'url': url, 'desc': str(fr.get('desc') or '')})
            self._stage(job_id, '截取关键帧(%d/%d)' % (k, len(tss)),
                        '已截到 %d 张' % len(frames), 20 + int(55 * k / len(tss)))
        if not frames:
            raise JobError('关键帧全部截取失败(本机与服务端均失败)')
        return frames

    def _finish_quiet(self, token: str, ok: bool, err: str = ''):
        """结单回写(终态必调; 回写失败仅记日志, 不影响终态)。"""
        if not token:
            return
        try:
            self._finish(token, bool(ok), str(err or '')[:300])
        except Exception as e:  # noqa: BLE001
            self._log('复刻任务结单回写失败 token=%s: %s' % (str(token)[:8], e))

    # ── 服务端残留会话自动关单 ────────────────────────────────
    def reconcile_stale(self, force: bool = False) -> int:
        """把服务端卡在 analyzed 中间态的过期会话结单关掉(客户端漏回写的兜底)。

        服务端只在 remake/finish 时把 analyzed 改成 ok/failed; 客户端异常退出
        就会留下永久 analyzed 的会话(后台日志"一片 analyzed"的根因)。
        这里按 token 把这些会话关掉, 归属本机在跑任务的 token 一律跳过。"""
        now = time.time()
        if not force and now - self._last_reconcile < RECONCILE_MIN_GAP:
            return 0
        self._last_reconcile = now
        try:
            rows = (self._history(1, 50) or {}).get('rows') or []
        except Exception as e:  # noqa: BLE001 拉历史失败不影响主流程
            self._log('复刻任务拉服务端历史失败(跳过自动关单): %s' % e)
            return 0
        mine = set()
        for r in self._rows("SELECT token FROM rkx_jobs WHERE status IN ('queued','running')"):
            if r.get('token'):
                mine.add(str(r['token']))
        n = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            if str(row.get('status') or '') != 'analyzed':
                continue
            tok = str(row.get('token') or '')
            if not tok or tok in mine:
                continue
            try:
                ct = int(row.get('create_time') or 0)
            except (TypeError, ValueError):
                ct = 0
            if ct and now - ct < STALE_SESSION_AGE:
                continue
            self._finish_quiet(tok, False, '客户端未回写结单(会话已过期), 自动关单')
            n += 1
        if n:
            self._log('复刻任务自动关单 %d 个服务端 analyzed 残留会话' % n)
        return n

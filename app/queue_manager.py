# -*- coding: utf-8 -*-
"""任务队列与并发调度(P2-5)。

设计约定(规划文档 docs/EXE_CLIENT_PLAN.md 定案):
- SQLite 持久化(data.db): 重启自动恢复 pending 任务(客户端崩溃/关机不丢任务)
- 任务状态机: pending → running → done / failed / canceled
- 并发规则: 每豆包账号同时仅 1 个生成任务; 全局并发 = min(空闲账号数, workers_limit 默认 3)
- 产出物: downloads/ 无水印图片/视频; 任务结果 JSON 落库, UI 轮询展示

线程模型:
- 调度线程(守护): 1s 一拍, 原子 claim(SQLite UPDATE ... WHERE status='pending') 后起工作线程
- 工作线程: 调 executor(task, on_progress) → dict 即 done; 抛异常即 failed
- executor 由上层注入(bridge: engine.runner.execute), 队列本身不碰浏览器
"""
import json
import os
import sqlite3
import threading
import time
import traceback

from . import account_health, chain, mask, paths, quality, video_merge

STATES = ('pending', 'running', 'done', 'failed', 'canceled')
# 清晰度档位 → 短边目标像素(视频专区-排队多 按短边等比放大: 16:9 → 1920×1080,
# 9:16 → 1080×1920, 4:3 → 1440×1080, 1:1 → 1080×1080 —— 套固定盒会拉变形)
_TIER_SHORT = {'720p': 720, '1080p': 1080, '2k': 1440, '4k': 2160}
# 2026-12-25(第五十一批): 云端专区(5 个云端模型页)接上本机清晰度闭环。
#   云端族的 1080P 档 = "云端出来什么就是什么" —— 原样交付, 本机**不做任何处理**;
#   只有选 2K/4K 才在本机放大到目标清晰度后交付。
#   放大按**短边**等比(云端有 16:9/9:16/1:1 三种画幅, 套固定分辨率盒会把竖屏/方形拉变形)。
_CLOUD_RES_TYPES = ('ai_h3s', 'ai_h3s25', 'ai_h3s26', 'ai_happywan', 'ai_pixverse')
_UPSCALE_TYPES = ('video', 'ai_agnes', 'ai_xcdh', 'ai_rb') + _CLOUD_RES_TYPES
_SHORT_SIDE_TYPES = ('ai_agnes', 'ai_xcdh', 'ai_rb') + _CLOUD_RES_TYPES
# 2026-11-02: ai_image(AI绘图)/ai_dh(AI数字人)走服务器中转接口,
# 2026-11-03: ai_music(AI音乐)同链路 —— 不占豆包账号不碰浏览器(_claim 有专属分支)
# 2026-11-16: novel(小说智能体)/legal(法务智能体)走豆包对话链路(runner 入口归一 chat
# 执行), 占豆包账号额度、纯客户端不经服务器算力
# 2026-11-17: copywriter(文案智能体)同 novel/legal 模式 —— 模板拼结构化提示词 →
# 豆包对话采集全文 → .md 产物落本机(runner 入口归一 chat, 复用全部护栏)
# 2026-11-23: ai_h3(Minimax-H3 视频)同 ai_music 链路 —— 服务器中转出片, 不占豆包账号
# 2026-11-27: ai_h3s(云端Seedance 2.0 fast)同 ai_h3 链路 —— 同平台同中转, 5/10/15 秒可选
# 2026-12-06: ai_xcdh(无限量视频专区)/ ai_xcdh_img(无限量图片专区) —— 中转通道
#              (账号密码 + 滑块破解都在 test11 中转, 本站只转发 + 记账)
# 2026-12-08: ai_agnes(视频专区-排队多) —— 中转通道(API Key 只在 test11)
# 2026-12-10: ai_db_guest(视频专区-豆包) —— 豆包游客通道(直连豆包, 不占豆包账号)
TYPES = ('chat', 'image', 'video', 'ai_image', 'ai_dh', 'ai_music',
         'novel', 'legal', 'copywriter', 'ai_h3', 'ai_h3s', 'ai_h3s25',
         # 2026-12-20: 云端Seedance 2.6 / HappyWan / PixVerse V7(同中转链路, 按秒计费)
         'ai_h3s26', 'ai_happywan', 'ai_pixverse',
         'ai_xcdh', 'ai_xcdh_img', 'ai_xcdh_opt', 'ai_xcdh_polish', 'ai_agnes',
         # 2026-12-13: RB工作流(RunningHub 国内/国际, 客户自带账号, 免积分通道)
         'ai_rb',
         # 2026-12-15: RB国内版任务 · 智能导演(看图写六段式, 走豆包对话通道)
         'ai_rb_director',
         'ai_db_guest')
# 2026-12-12(用户要求): h3/图片/排队多 上游位满时是在 worker 里 sleep 等位的,
# 放多了只会互相抢同一个上游位(上游视频最多 2 个/图片 1 个, 见服务端
# t15_xcdh_upstream_gate), 还白占 worker 槽把豆包浏览器任务饿死。
# 这里按上游真实容量给上限, 超出的留在 pending 按 id 顺序排(先提交先排)。
_RELAY_TYPE_LIMITS = {'ai_xcdh': 2, 'ai_xcdh_img': 1, 'ai_agnes': 2}
# 2026-12-23(第三十五批): 云端中转族(提交后占着 worker 槽轮询上游, 最长 2 小时)
#   没有类型级上限 → 3 单就能把 3 个 worker 槽全占死, 豆包浏览器任务全饿死。
#   下面按"全局并发 - 1"给云端族封顶, 永远给豆包留一个槽。
#   (上游本来就有 30 秒一次 + 12 次/小时的提交频控, 多占一个槽也没用。)
_CLOUD_TYPES = ('ai_h3', 'ai_h3s', 'ai_h3s25', 'ai_h3s26', 'ai_happywan', 'ai_pixverse')
# 中转任务在"等上游任务位"时写的进度文案特征(引擎侧: '任务位已满, 排队等待中…'
# / '上游队列已满, 排队等待中…')。带这个特征的 running 任务只是睡着等位,
# 不算并发占用(见 _eff_limit)。
_WAIT_UPSTREAM_MARK = '排队等待中'
# 中转类任务(免费档 H3 / 图片 / 排队多)在本地 pending 排队的超时上限(秒)。
#
# ★ 2026-12-19 修「提交 6 条, 官方只收到 3 条」:
#   上游同账号只允许 2 个任务同时跑(_RELAY_TYPE_LIMITS), 第 3 单起就在本地 pending 排队。
#   原来"pending 超 15 分钟"直接判失败 —— 于是用户一次交 6 条, 只有轮到的前 3 条真发出去,
#   剩下 3 条在本地被判失败(界面显示"失败"), 用户以为提交了 6 条, 官方只收到 3 条。
#   排队等上游任务位是**正常业务态**(上游限流时会给占位记录, 等 ~45 分钟), 不能按时间判死。
#   这里给中转类单独放宽到 6 小时(匹配: 提交侧排队 3 小时 + 上游占位 45 分钟 + 出片 30 分钟),
#   豆包类(要占账号的)保持原 15 分钟。
_RELAY_PENDING_LIMIT = 6 * 3600
_RELAY_TYPES = ('ai_xcdh', 'ai_xcdh_img', 'ai_agnes')
# 当前队列库文件: QueueManager 建的时候登记 —— 引擎自查取消标记要读**同一个库**,
# 不能各读各的(便携模式/多实例时库路径不是默认值)。
_DB_FILE = ''

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT NOT NULL,               -- chat / image / video / ai_image / ai_dh / ai_music / novel / legal / copywriter
    account_key TEXT NOT NULL DEFAULT '',    -- '' = 调度器自动分配空闲账号
    prompt      TEXT NOT NULL DEFAULT '',
    params      TEXT NOT NULL DEFAULT '{}',  -- JSON: ref_images/duration 等
    status      TEXT NOT NULL DEFAULT 'pending',
    conv_id     TEXT NOT NULL DEFAULT '',
    progress    TEXT NOT NULL DEFAULT '',
    attempts    INTEGER NOT NULL DEFAULT 0,  -- 自动重试已用次数(失败自动回队用)
    edit_retries INTEGER NOT NULL DEFAULT 0, -- 编辑重试链深度(从上一条编辑重试而来时 +1)
    result      TEXT NOT NULL DEFAULT '',    -- JSON: {videos/images/files/lastText}
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    started_at  INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0,
    run_ms      INTEGER NOT NULL DEFAULT 0   -- 本机**实际运行**累计(毫秒): 关掉 exe 的那段时间不算
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, id);
"""

# 命中这些关键词的失败不再自动重试(重试也不可能成功, 需要用户介入):
# 登录态失效(要重新扫码) / 余额额度类 / 页面崩溃反复出现等 /
# 素材格式类(2026-11-17): 伪扩展名素材重传几次都是同一个错, 纯属白烧任务
# 终态错误不自动重试(2026-11-18 黄金1 事故): "额度已用完"是账号月度额度耗尽的
# 终态 —— 重试换会话也不可能有额度, 老版白名单漏了它, 实测把额度错误又自动重试
# 2 次(任务 #1 attempt2/3), 白白多烧两轮发送;"内容涉嫌违规"同属终态(重试无意义)。
_NO_AUTO_RETRY_KEYS = ('登录', '仅支持 JPG/PNG 人像图', '仅支持 MP3/WAV/M4A 音频',
                       '额度已用完', '内容涉嫌违规',
                       # Minimax-H3(2026-11-23): 服务器已按次预扣计费, 超时重试会再扣一次
                       # (上次任务可能仍在上游跑, 不退款); 计费/限流/配置类失败重试也无意义
                       'Minimax-H3 任务超时', 'Minimax-H3 任务失败',
                       # 中转类提交失败不自动重试(2026-11-23): 服务端提交成功即预扣算力,
                       # 客户端超时/响应丢失时上游可能已建单成功, 重试=再扣一次
                       # (兜底: 服务端 2h 兜底扫描会把滞留任务判失败退款); 数字人/音乐/H3 同口径
                       '提交失败',
                       # 素材本地校验终态: 格式不对('实际是 GIF 格式')/超限('超过 10MB 上限')
                       # 重传几次都是同一个错, 纯白烧轮次
                       '实际是', 'MB 上限',
                       # 上游终态失败同样不自动重试(2026-11-23): 服务器按次预扣, 重试会再扣一次;
                       # 下载类失败不在名单 —— 断点续查后只补下载, 不重新提交不计费
                       '余额不足', '提交过于频繁', 'AI 音乐任务失败',
                       '已达上限', '会员已过期', '未配置', '卡密激活',
                       # 无限量视频/图片专区(2026-12-06): 提交失败=上游建单可能已成功
                       # (重提=再占一次上游免费额度), 终态失败重试也没意义 —— 都不自动重试
                       '视频专区-H3 任务失败', '无限量图片专区 任务失败',
                       '视频专区-H3 任务超时', '无限量图片专区 任务超时',
                       '你还有任务在跑',
                       # 视频专区-排队多(2026-12-08): 提交失败=上游可能已建单成功
                       # (重提=再占一次上游额度), 终态失败重试也没意义 —— 都不自动重试
                       '视频专区-排队多 提交失败', '视频专区-排队多 任务失败', '视频专区-排队多 任务超时')
# 2026-12-10(视频专区-豆包): 游客通道**只发一次**, 重发会重复扣豆包额度
# (原版铁律 6: 提交一次不自动重发)。任何失败都不自动重试 —— 要重发由用户
# 手动重新提交(手动提交会开一个全新匿名身份, 与自动重试语义不同)。
_NO_AUTO_RETRY_TYPES = ('ai_db_guest',)
# 任务终态回调(on_finish(task_dict, status)): 桥层接它做 Windows toast + 前端事件


class QueueManager:
    def __init__(self, db_file: str, workers_limit: int = 3, log_fn=None,
                 max_auto_retry: int = 0, on_finish=None):
        self.db_file = db_file
        set_db_file(db_file)        # 引擎自查取消标记要读同一个库
        self.workers_limit = max(1, int(workers_limit))
        self.max_auto_retry = max(0, int(max_auto_retry))   # 远程配置热调(失败自动回队次数)
        self.on_finish = on_finish            # fn(task: dict, status: str) 任务终态回调
        # 僵死任务判失败后的清场回调 fn(task_id: int, params: dict)
        # RB 通道用它删掉 RH 上那条卡住的任务 + 释放账号占位(2026-12-18)
        self.stale_hook = None
        self._log = log_fn or (lambda msg: print('[queue] %s' % msg, flush=True))
        self._lock = threading.RLock()
        self._executor = None            # callable(task: dict, on_progress) -> dict
        self._accounts_free = None       # callable() -> [account_key, ...] 空闲账号列表
        self._sched_thread = None
        self._stop_evt = threading.Event()
        self._workers = {}               # task_id -> Thread
        self._paused = set()             # 登录态失效等异常账号: 暂停派发, UI 可恢复
        self._paused_lock = threading.Lock()
        self._health_notes = {}          # 任务id -> 上次"账号冷却/超限"提示时间(60s 节流)
        self._acct_lru = {}              # account_key -> 上次派发时间戳(自动分配挑最早用的号, 2026-11-24)
        self._need_cache = {}            # 任务id -> 预估秒数(2026-12-03: 见 _need_of)
        account_health.set_log(self._log)
        os.makedirs(os.path.dirname(db_file) or '.', exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)
            self._migrate(c)
        self._recover()

    # ── 连接与恢复 ──
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=10000')
        return conn

    @staticmethod
    def _migrate(c: sqlite3.Connection):
        """旧库增量列(已建库无 attempts 时补齐; 其它迁移照此追加)。"""
        cols = {r[1] for r in c.execute('PRAGMA table_info(tasks)')}
        if 'attempts' not in cols:
            c.execute('ALTER TABLE tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0')
        # 2026-11-27 编辑重试: 记录被"编辑重试"过几次(UI 显示 重试×N)
        if 'edit_retries' not in cols:
            c.execute('ALTER TABLE tasks ADD COLUMN edit_retries INTEGER NOT NULL DEFAULT 0')
        # 2026-12-20: 实际运行时间累计(毫秒) —— 耗时只算 exe 真正在跑的时间,
        # 客户把 exe 关掉的那段时间不算(以前用 created_at→finished_at 墙钟差, 关一夜也算进去)
        if 'run_ms' not in cols:
            c.execute('ALTER TABLE tasks ADD COLUMN run_ms INTEGER NOT NULL DEFAULT 0')

    def _recover(self):
        """启动恢复: 客户端上次异常退出遗留的 running 任务回 pending 重新排队。

        2026-12-20: 顺手把"上次跑到哪"的那段**实际运行**时间记进 run_ms ——
        客户关掉 exe 的那段时间不计入耗时(只记 exe 真的在跑的时间段)。
        """
        with self._conn() as c:
            now = int(time.time())
            for r in c.execute("SELECT id, started_at FROM tasks WHERE status='running'").fetchall():
                seg = (now - int(r['started_at'] or 0)) if r['started_at'] else 0
                if seg > 0:
                    c.execute('UPDATE tasks SET run_ms = run_ms + ? WHERE id = ?',
                              (int(seg * 1000), int(r['id'])))
            n = c.execute(
                "UPDATE tasks SET status='pending', progress='', error='重启恢复', started_at=0 "
                "WHERE status='running'").rowcount
        if n:
            self._log('恢复 %d 个中断任务回 pending' % n)

    def _add_run_ms(self, task_id: int, ms: int):
        """把本段实际运行时间累加进 run_ms(耗时只统计 exe 在跑的时间)。"""
        try:
            ms = int(ms)
        except (TypeError, ValueError):
            return
        if ms <= 0:
            return
        try:
            with self._conn() as c:
                c.execute('UPDATE tasks SET run_ms = run_ms + ? WHERE id = ?', (ms, int(task_id)))
        except Exception:  # noqa: BLE001 记账失败不影响任务终态
            pass

    # ── 任务 CRUD ──
    def add_task(self, type_: str, prompt: str, account_key: str = '',
                 params: dict = None, edit_retries: int = 0) -> int:
        assert type_ in TYPES, '未知任务类型: %s' % type_
        now = int(time.time())
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO tasks(type, account_key, prompt, params, status, created_at, edit_retries) '
                "VALUES(?,?,?,?,'pending',?,?)",
                (type_, account_key or '', prompt or '', json.dumps(params or {}, ensure_ascii=False), now,
                 int(edit_retries or 0)))
            return cur.lastrowid

    def edit_retry_base(self, task_id: int) -> dict:
        """取源记录在"编辑重试链"里的层数(0=原始)。

        语义: edit_retries = 这条记录是第几次编辑重试产生的(新记录 = 源记录层数 + 1)。
        源记录本身不改(它的层数就是它自己被重试的次数), 客户在列表里看到
        「重试×1 / 重试×2 …」即明白这条链重试过几轮。
        """
        with self._conn() as c:
            row = c.execute('SELECT id, edit_retries FROM tasks WHERE id=?', (int(task_id),)).fetchone()
            if not row:
                return {'ok': False, 'msg': '记录不存在'}
            return {'ok': True, 'data': {'id': int(row['id']), 'edit_retries': int(row['edit_retries'] or 0)}}

    def cancel(self, task_id: int) -> dict:
        """pending 直接取消; running 置 canceled 标记, 工作线程感知后自行中止。

        UPDATE 带状态守卫(原子): 避免 SELECT 后任务刚好终态的 TOCTOU ——
        否则会把 progress='canceled' 写到已完成的任务上, UI 出现"完成却显示取消中"。"""
        now = int(time.time())
        with self._conn() as c:
            row = c.execute('SELECT status FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row:
                return {'ok': False, 'msg': '任务不存在'}
            if row['status'] == 'pending':
                cur = c.execute("UPDATE tasks SET status='canceled', finished_at=? "
                                "WHERE id=? AND status='pending'", (now, task_id))
                if cur.rowcount == 1:
                    return {'ok': True, 'msg': '已取消'}
                return {'ok': False, 'msg': '任务状态刚发生变化, 请刷新后重试'}
            if row['status'] == 'running':
                # 立刻置终态: 状态 + 时间一起冻结。
                # (线程可能卡在网络/浏览器里响应不了, 但界面不能一直显示"生成中"、耗时一直加;
                #  置终态后「删除」按钮也会出现)
                cur = c.execute("UPDATE tasks SET status='canceled', progress='canceled', "
                                "finished_at=? WHERE id=? AND status='running'", (now, task_id))
                if cur.rowcount == 1:
                    return {'ok': True, 'msg': '已取消(任务已停止计时)'}
                return {'ok': False, 'msg': '任务刚执行完成, 无需取消'}
            return {'ok': False, 'msg': '任务已是终态(%s)' % row['status']}

    # 僵死任务看门狗: 用户点取消后如果线程卡住不动, 任务会永远停在 running
    # (前端耗时一直加)。上限: ai_rb 60 分钟, 其余 120 分钟。
    #
    # ★ 2026-12-19 放宽中转类: 中转任务一轮要走过"上传素材 → 提交(可能排队等上游位)
    #   → 轮询出片 → 下载到本机"; 上游限流占位 ~45 分钟 + 生成 10~30 分钟, 120 分钟
    #   很容易踩线 → 任务被客户端误判失败, 而上游其实还在跑(实测有一单上游已出片成功,
    #   客户端被判失败, 成片没采回来)。
    STALE_LIMIT = {'ai_rb': 60 * 60,
                   'ai_xcdh': 6 * 3600,
                   'ai_xcdh_img': 4 * 3600,
                   'ai_agnes': 6 * 3600}
    STALE_DEFAULT = 120 * 60

    def sweep_stale(self, pending_too: bool = True) -> list:
        """把跑超时的任务判失败(前端耗时冻结, 队列也不再占着)。

        pending_too=False: 只判 running 僵死, 不碰"排队超过 15 分钟"那条。
            调度线程定时巡检用这个(排队超时仍由任务列表那条路判定)——
            否则队列一忙, 排在后面的正常任务会被误判超时。
        """
        now = int(time.time())
        out = []
        try:
            with self._conn() as c:
                rows = c.execute("SELECT id, type, started_at, status, params FROM tasks "
                                 "WHERE status='running'").fetchall()
        except Exception:
            return out
        # 排队超过阈值还没被派发 → 判失败(豆包类: 没有可用账号可派发)
        # 中转类(视频专区-H3/图片/排队多)例外: 排队等上游任务位是正常业务态,
        # 不能按时间判死(2026-12-19 修「提交 6 条只发出 3 条」—— 后面几单就是被这里判死的)。
        # 排队超时判定(第三十五批收紧): 只有"当前一条都没在跑"时才判超时。
        #   原来不看队列里有没有在跑的任务 —— 一个豆包账号串行跑 5 条视频时,
        #   第 2~5 条是在正常等号(账号级并发=1), 却在 15 分钟后被判死,
        #   客户的任务白排了(用户 2026-12-23 明确: 一个账号本来就该一个一个排)。
        #   现在: 只要还有任务在跑, 排队的就继续等; 一条都没在跑(池子真的
        #   派不出活了)才按原逻辑判超时。
        _running_n = len(rows)
        _pend = (c.execute("SELECT id, type, created_at, status FROM tasks "
                            "WHERE status='pending'").fetchall()
                 if (pending_too and _running_n == 0) else [])
        for row in _pend:
            created = int(row['created_at'] or 0)
            if not created:
                continue
            rtype = str(row['type'] or '')
            is_relay = rtype in _RELAY_TYPES
            limit = _RELAY_PENDING_LIMIT if is_relay else 15 * 60
            if now - created <= limit:
                continue
            try:
                self._set(row['id'], status='failed', progress='失败',
                          finished_at=now,
                          error=('排队超时(超过 %d 分钟还没排到上游任务位)' % (limit // 60)
                                 if is_relay else
                                 '排队超时(15 分钟没有可用账号可派发)'))
                out.append(row['id'])
            except Exception:
                continue
        for row in rows:
            started = int(row['started_at'] or 0)
            if not started:
                continue
            rtype = str(row['type'] or '')
            limit = self.STALE_LIMIT.get(rtype, self.STALE_DEFAULT)
            if now - started <= limit:
                continue
            # ★ 2026-12-23(第三十五批 P0-1): 僵死判定先看**工作线程还活着没** ——
            #   原来只看"跑了多久"、不看线程死活: 线程其实还在驱动浏览器(只是慢),
            #   这边先把 DB 判成 failed → 账号从 busy_accounts 里消失 →
            #   新任务被派给同一个还在干活的账号 → 一个豆包号同时挂两个任务。
            #   (中转类本来就有这个检查, 现在豆包类也补上。)
            th = self._workers.get(int(row['id']))
            if th is not None and th.is_alive():
                continue          # 线程还活着(只是慢), 别动它
            # ★ 2026-12-19: 中转类任务**不判失败**, 改回队列重新续查。
            #   params 里存着上游任务号(_xcdh_no), 引擎 run_video 见到它就走"断点续查"
            #   (只查状态 + 下载成片, 绝不重新提交, 不烧上游额度)。
            #   原来这里直接判失败 → 上游还在跑的单被客户端判死, 成片再也采不回来
            #   (实测有一单上游已出片成功(prog=100), 客户端被判失败, 成片没落地)。
            if rtype in _RELAY_TYPES:
                no = ''
                try:
                    p = json.loads(row['params'] or '{}') or {}
                    # 续查键: 视频专区-H3/图片专区用 _xcdh_no, 视频专区-排队多用 _agnes_no
                    no = str(p.get('_xcdh_no') or '') or str(p.get('_agnes_no') or '')
                except Exception:  # noqa: BLE001 坏 JSON 当没有
                    no = ''
                try:
                    if no:
                        # ⚠ started_at 也要清: 不清的话前端 fmtDur 会把"排队这段"
                        # 当成运行时间继续累加, 重新派发时数字又突然变小(2026-12-20 复查)
                        self._set(row['id'], status='pending', progress='重新排队续查',
                                  started_at=0, finished_at=0, error='')
                        self._log('任务 #%s 僵死(%d 分钟未完成), 重新排队续查(上游任务号 %s)'
                                  % (row['id'], limit // 60, no))
                    else:
                        # 还没提交出去(卡在素材上传/提交前) → 重新排队, 会重新提交
                        self._set(row['id'], status='pending', progress='重新排队',
                                  started_at=0, finished_at=0, error='')
                        self._log('任务 #%s 僵死(%d 分钟未完成), 重新排队'
                                  % (row['id'], limit // 60))
                    out.append(row['id'])
                except Exception:
                    continue
                continue
            try:
                self._set(row['id'], status='failed', progress='失败',
                          finished_at=now,
                          error='运行超时(超过 %d 分钟未完成, 已判定失败)' % (limit // 60))
                out.append(row['id'])
                # 判失败之后清场(RB: 删 RH 上那条任务 + 放号); 没注册回调就是纯本地判失败
                self._notify_stale(row)
            except Exception:
                continue
        return out

    def _notify_stale(self, row):
        """僵死任务判失败后回调清场(2026-12-18)。

        RB 通道的诉求: 判失败只是界面上的事, 真正要收尾的是
          ① RH 上那条任务删掉(RH 每号只留 ~10 条, 留着撞 CREATE_MAX_TASKS_LIMIT 建不了单)
          ② 账号占位放掉(工作线程卡死, 它自己的 finally 跑不到 → 号一直被占着)
        """
        hook = getattr(self, 'stale_hook', None)
        if not hook:
            return
        try:
            params = {}
            try:
                params = json.loads(row['params'] or '{}') or {}
            except Exception:  # noqa: BLE001 坏 JSON 当空
                params = {}
            hook(int(row['id']), params)
        except Exception as e:  # noqa: BLE001 清场失败不影响判失败
            self._log('僵死任务清场回调失败(忽略): %s' % e)

    def update_params(self, task_id, patch: dict):
        """执行器把关键中间态(如上游 task_id/log_id)写回任务 params 落库。

        用途: 服务器中转类任务提交成功即预扣计费, 客户端中途退出/崩溃后重启,
        _recover 回 pending 再执行时凭落库的 task_id 断点续查, 不重新提交不重复扣费。
        保存失败只降级(重启后重新提交), 绝不让任务因此失败。"""
        if not patch:
            return
        try:
            with self._conn() as c:
                row = c.execute('SELECT params FROM tasks WHERE id=?', (int(task_id),)).fetchone()
                try:
                    p = json.loads(row['params'] if row else '{}') or {}
                except ValueError:
                    p = {}
                p.update(patch)
                c.execute('UPDATE tasks SET params=? WHERE id=?',
                          (json.dumps(p, ensure_ascii=False), int(task_id)))
        except Exception as e:  # noqa: BLE001
            self._log('任务 #%s params 落库失败(忽略): %s' % (task_id, e))
        # 参数变了 → 预估秒数缓存失效(下次重新估)
        self._need_cache.pop(int(task_id), None)

    def retry(self, task_id: int) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT status FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row or row['status'] not in ('failed', 'canceled'):
                return {'ok': False, 'msg': '仅失败/取消的任务可重试'}
            c.execute("UPDATE tasks SET status='pending', error='', progress='', "
                      'started_at=0, finished_at=0 WHERE id=?', (task_id,))
            return {'ok': True, 'msg': '已重新排队'}

    def delete_task(self, task_id: int) -> dict:
        """删除单条任务记录(2026-10-29)。只删终态; 进行中/排队中先取消再删。

        注意: 只删数据库记录, downloads/ 里的产物文件不动(文件是共享目录,
        由用户在「打开下载目录」自行管理, 防止误删还要的成片)。
        """
        with self._conn() as c:
            row = c.execute('SELECT status FROM tasks WHERE id=?', (task_id,)).fetchone()
            if not row:
                return {'ok': False, 'msg': '任务不存在'}
            if row['status'] in ('pending', 'running'):
                return {'ok': False, 'msg': '任务进行中, 请先取消再删除'}
            c.execute('DELETE FROM tasks WHERE id=?', (task_id,))
            return {'ok': True, 'msg': '已删除'}

    def clear_tasks(self, type_: str = '') -> dict:
        """一键清空任务记录(2026-10-29): 默认按类型; 只删终态(done/failed/canceled)。

        进行中的任务保留并计数返回, 提示用户先取消; 产物文件同样不动。
        """
        with self._conn() as c:
            if type_:
                n_total = c.execute('SELECT COUNT(*) n FROM tasks WHERE type=?',
                                    (type_,)).fetchone()['n']
                n = c.execute("DELETE FROM tasks WHERE type=? AND status IN "
                              "('done','failed','canceled')", (type_,)).rowcount
            else:
                n_total = c.execute('SELECT COUNT(*) n FROM tasks').fetchone()['n']
                n = c.execute("DELETE FROM tasks WHERE status IN "
                              "('done','failed','canceled')").rowcount
        left = n_total - n
        msg = '已清空 %d 条记录' % n
        if left:
            msg += '; %d 条进行中/排队中的任务未删除(请先取消)' % left
        return {'ok': True, 'msg': msg, 'data': {'deleted': n, 'left': left}}

    def get(self, task_id: int) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
            return dict(row) if row else {}

    # 列表展示用到的列(2026-11-29 性能): prompt/result 是大文本
    # (实测单行约 14KB), 列表一次 50 行就是 0.7MB, 而 UI 每 3 秒轮询一次
    # → 并发发起任务时 SQLite 读取与跨进程传输都被这个放大。
    # 这里只取展示/操作需要的列, prompt 截断到 400 字(表格里本来就只显示摘要,
    # 完整提示词由"查看任务"接口按 id 取), result 只保留列表用到的键。
    # params 里除 _form.prompt 外保留完整: 「编辑重试」要从里面取表单快照(_form)
    # 回填到上方表单。_form.prompt 与任务表的 prompt 列是同一份文本(提交时同一个
    # 来源), 列表里重复带着纯属翻倍体积 —— 列表裁掉它, 编辑重试时按 id 取完整行补齐。
    LIST_COLS = ('id', 'type', 'account_key', 'status', 'progress', 'error',
                 'created_at', 'started_at', 'finished_at', 'run_ms', 'attempts',
                 'edit_retries', 'conv_id', 'params')
    LIST_PROMPT_CHARS = 400
    LIST_RESULT_KEYS = ('files', 'files_wm', 'text', 'lastText', 'images',
                        'videos', 'watermarked', 'mode', 'upscaled',
                        'resolution', 'ratio', 'conv_id', 'duration')

    def list_tasks(self, limit: int = 50, offset: int = 0, status: str = '',
                   type_: str = '') -> list:
        """分页取任务列表; status/type_ 可选过滤(工作台三类生成列表共用)。

        2026-11-29 性能: 走轻量列 + 裁剪大文本, 不再整行 SELECT *。
        """
        # 顺手清一次僵死任务(取消后线程卡住 → 任务永远 running, 前端耗时一直加)
        try:
            self.sweep_stale()
        except Exception:
            pass
        sql = 'SELECT %s, prompt, result FROM tasks' % ', '.join(self.LIST_COLS)
        args = []
        conds = []
        if status:
            conds.append('status=?')
            args.append(status)
        if type_:
            conds.append('type=?')
            args.append(type_)
        if conds:
            sql += ' WHERE ' + ' AND '.join(conds)
        sql += ' ORDER BY id DESC LIMIT ? OFFSET ?'
        args += [int(limit), int(offset)]
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        for r in rows:
            r['prompt'] = (r.get('prompt') or '')[:self.LIST_PROMPT_CHARS]
            r['result'] = self._trim_result(r.get('result') or '')
            r['params'] = self._trim_params(r.get('params') or '')
        return rows

    def _trim_params(self, raw: str) -> str:
        """列表用的 params: 去掉 _form.prompt(与任务 prompt 列重复)。

        「编辑重试」需要完整快照 —— 前端点开时会调 task_get(id) 取完整行补齐,
        列表里不必背着这份重复的大文本。
        """
        if not raw:
            return raw
        try:
            j = json.loads(raw)
        except Exception:  # noqa: BLE001 坏 JSON 原样返回
            return raw
        if not isinstance(j, dict):
            return raw
        f = j.get('_form')
        if isinstance(f, dict) and 'prompt' in f:
            f = dict(f)
            f['prompt'] = ''              # 与任务 prompt 列重复, 列表里去掉
            j = dict(j)
            j['_form'] = f
            try:
                return json.dumps(j, ensure_ascii=False)
            except Exception:  # noqa: BLE001
                return raw
        return raw

    def _trim_result(self, raw: str) -> str:
        """结果 JSON 只保留列表用到的键(2026-11-29 性能)。

        对话全文(text)可能有几万字, 列表里只显示 60 字摘要 —— 完整内容
        由"查看任务"接口按 id 取, 这里截断到 2000 字足够显示与判断产物。
        """
        if not raw:
            return ''
        try:
            j = json.loads(raw)
        except Exception:  # noqa: BLE001 坏 JSON 原样返回(前端容错)
            return raw[:2000]
        if not isinstance(j, dict):
            return raw[:2000]
        out = {}
        for k in self.LIST_RESULT_KEYS:
            if k not in j:
                continue
            v = j[k]
            if k == 'text' and isinstance(v, str):
                v = v[:2000]
            out[k] = v
        try:
            return json.dumps(out, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return raw[:2000]

    def counts(self) -> dict:
        out = {s: 0 for s in STATES}
        with self._conn() as c:
            for r in c.execute('SELECT status, COUNT(*) n FROM tasks GROUP BY status'):
                out[r['status']] = r['n']
        return out

    def type_counts(self) -> dict:
        """按类型统计任务总数(列表 tab 角标): {'all':n,'chat':n,'image':n,'video':n,'ai_image':n}。"""
        out = {t: 0 for t in TYPES}
        with self._conn() as c:
            for r in c.execute('SELECT type, COUNT(*) n FROM tasks GROUP BY type'):
                out[r['type']] = r['n']
        out['all'] = sum(out.values())
        return out

    def type_pending_counts(self) -> dict:
        """按类型统计「排队中 + 生成中」的任务数(左侧菜单角标用)。

        2026-12-23(第三十五批): 菜单角标原来用的是**全局** counts.pending ——
        客户在哪个菜单旁边看到的都是全部任务的排队数, 十几个菜单一起亮同一个
        数字, 完全看不出是哪个菜单在排。这里按类型分开, 哪个菜单有任务就只亮哪个。
        """
        out = {t: 0 for t in TYPES}
        with self._conn() as c:
            for r in c.execute(
                    "SELECT type, COUNT(*) n FROM tasks "
                    "WHERE status IN ('pending','running') GROUP BY type"):
                out[r['type']] = r['n']
        out['all'] = sum(out.values())
        return out

    # ── 异常账号暂停(P1) ──
    def pause_account(self, key: str, reason: str = ''):
        with self._paused_lock:
            if key not in self._paused:
                self._paused.add(key)
                self._log('账号 %s 已暂停派发: %s' % (key, reason or '未说明'))

    def resume_account(self, key: str) -> dict:
        with self._paused_lock:
            self._paused.discard(key)
        return {'ok': True, 'msg': '账号已恢复派发'}

    def account_lru(self) -> dict:
        """账号 → 上次派发时间戳(从未派发的账号不在其中)。

        启动预热据此挑「最近用过的账号」优先开 —— 多账号时不必把全部浏览器
        都拉起来(每个 Chromium 150~300MB), 先把常用账号备好, 其余按需现开。
        """
        with self._lock:
            return dict(self._acct_lru)

    def paused_accounts(self) -> list:
        with self._paused_lock:
            return sorted(self._paused)

    def set_workers_limit(self, n: int):
        """远程配置热调全局并发(下一拍生效, 不中断在跑任务)。"""
        n = max(1, int(n or 1))
        if n != self.workers_limit:
            self.workers_limit = n
            self._log('全局并发上限调整为 %d(远程配置)' % n)

    # ── 调度 ──
    def start(self, executor, accounts_free=None):
        """executor(task: dict, on_progress: fn) -> result dict (失败抛异常)。
        accounts_free() -> [key,...] 返回当前可用(已打开登录态)的账号 key 列表。"""
        self._executor = executor
        self._accounts_free = accounts_free
        self._stop_evt.clear()
        if not (self._sched_thread and self._sched_thread.is_alive()):
            self._sched_thread = threading.Thread(target=self._schedule_loop,
                                                  name='t15-scheduler', daemon=True)
            self._sched_thread.start()
        self._log('调度器已启动(全局并发上限 %d)' % self.workers_limit)

    def stop(self, drain: bool = False, timeout: float = 8.0):
        self._stop_evt.set()
        deadline = time.time() + timeout
        while drain and time.time() < deadline and self._workers:
            time.sleep(0.2)
        # 剩余工作线程是 daemon, 不强杀; SQLite WAL 保证不坏库, 下次启动 _recover 接管

    def _canceled_requested(self, task_id: int) -> bool:
        with self._conn() as c:
            row = c.execute('SELECT progress FROM tasks WHERE id=?', (task_id,)).fetchone()
            return bool(row) and row['progress'] == 'canceled'

    def _health_note(self, task_id: int, key: str, reason: str):
        """账号健康不可派发的进度提示(每任务 60s 节流, 防每秒一拍刷库/刷日志)。"""
        now = time.time()
        if now - self._health_notes.get(task_id, 0) < 60:
            return
        if len(self._health_notes) > 256:
            self._health_notes.clear()
        self._health_notes[task_id] = now
        self._set(task_id, progress=('等待账号 %s: %s' % (str(key)[:20], reason))[:200])
        self._log('任务 #%d 暂不派发, 账号 %s %s' % (task_id, key, reason))

    def _free_accounts(self):
        """账号池 → (keys, name_map)。

        accounts_free 既支持 key 列表, 也支持 [{'key','name'}] 记录列表 ——
        带名字时健康提示能写"是哪个号出的问题"(key 是 acc+hash, 用户看不懂)。
        """
        keys, names = [], {}
        try:
            for a in (self._accounts_free() or []):
                if isinstance(a, dict):
                    k = str(a.get('key') or '')
                    if k:
                        keys.append(k)
                        names[k] = str(a.get('name') or k)
                else:
                    k = str(a or '')
                    if k:
                        keys.append(k)
        except Exception as e:  # noqa: BLE001
            self._log('accounts_free() 异常: %s' % e)
        return keys, names

    def _claim(self) -> dict:
        """原子认领一个可执行任务: 账号空闲(该账号无 running) + 全局并发未满
        + 账号健康准入(冷却中/当日超限的账号不派, 2026-11-19 账号健康管理)。"""
        with self._conn() as c:
            running = c.execute(
                "SELECT account_key, id, type, progress FROM tasks "
                "WHERE status='running'").fetchall()
        busy_accounts = {r['account_key'] for r in running if r['account_key']}
        # 同类型中转任务按上游真实容量限量(见 _RELAY_TYPE_LIMITS):
        # 多放几个只会互相抢同一个上游位, 谁也上不去, 还白占 worker 槽。
        relay_running = {}
        for r in running:
            if r['type'] in _RELAY_TYPE_LIMITS:
                relay_running[r['type']] = relay_running.get(r['type'], 0) + 1
        # 云端中转族占用统计(第三十五批): 这类任务提交后一直占着槽轮询上游,
        #   必须给豆包任务留一个槽, 否则 3 单 h3 就能把队列堵死。
        cloud_running = sum(1 for r in running if r['type'] in _CLOUD_TYPES)
        _cloud_cap = (self.workers_limit - 1) if self.workers_limit > 1 else 0
        # 等上游任务位的中转任务不算并发占用(见 _eff_limit): 否则几单 h3 排队
        # 就能把 worker 槽占死, 豆包浏览器任务全部派不出去。
        _waiting = sum(1 for r in running
                       if _WAIT_UPSTREAM_MARK in str(r['progress'] or ''))
        if len(running) >= self.workers_limit + _waiting:
            return {}
        free_accounts = []
        if self._accounts_free:
            # 只过滤「账号状态」(正忙/已暂停) —— 这两条对所有任务类型都成立。
            # 健康准入(冷却/额度/日上限)**只针对豆包视频**, 不能拿来挡豆包对话/图片,
            # 所以这里不过滤, 留到下面按任务类型再判。
            _keys, acc_names = self._free_accounts()
            free_accounts = [k for k in _keys
                             if k not in busy_accounts and k not in self._paused]
        else:
            acc_names = {}
        with self._conn() as c:
            # 队头阻塞根治(2026-11-25): SQL 层直接排除被点名到 忙碌/暂停 账号的行,
            # 不让卡住的队头占满窗口 —— 否则 oldest-first LIMIT 20 里挤满 blocked 行,
            # 后面本可执行的新任务永远轮不到。窗口 20→200 兜住健康冷却类阻塞。
            blocked = busy_accounts | set(self._paused)
            # 2026-11-29 性能: 只 SELECT 轻量列(id/type/account_key/params),
            # 不再 SELECT * —— prompt/result 是大文本(实测每行约 14KB),
            # 200 行就是 2.8MB, 而这一拍往往只派发得掉 3 个任务。
            # 原来每秒拉 2.8MB 纯属白搬, 任务堆积时还会线性放大。
            # 需要完整行(prompt/result)时再按 id 单条取。
            if blocked:
                ph = ','.join('?' * len(blocked))
                rows = c.execute(
                    "SELECT id, type, account_key FROM tasks "
                    "WHERE status='pending' "
                    "AND (account_key='' OR account_key NOT IN (%s)) "
                    'ORDER BY id ASC LIMIT 200' % ph, tuple(blocked)).fetchall()
            else:
                rows = c.execute(
                    "SELECT id, type, account_key FROM tasks "
                    "WHERE status='pending' "
                    'ORDER BY id ASC LIMIT 200').fetchall()
            for row in rows:
                want = row['account_key']
                if want and (want in busy_accounts or want in self._paused):
                    continue                      # 该账号在跑(每账号 1 个)或已被暂停
                # 中转类(h3/图片/排队多)同类型已达上游容量 → 本条继续排队,
                # 避免几单一起进去抢同一个上游位, 也避免把 worker 槽占死。
                _relay_cap = _RELAY_TYPE_LIMITS.get(row['type'])
                if _relay_cap and relay_running.get(row['type'], 0) >= _relay_cap:
                    continue
                # 云端中转族已占满配额(第三十五批) → 这条继续排队,
                # 把剩下的槽留给豆包任务(不然豆包任务会被云端长轮询饿死)。
                if _cloud_cap and row['type'] in _CLOUD_TYPES and cloud_running >= _cloud_cap:
                    continue
                # 秒数成本(2026-11-24 秒数配额与清晰度调度): 按本任务预估秒数卡
                # 剩余额度 —— 放到"阻塞判断"之后算, 被占用的号不必白估一遍
                try:
                    _need = self._need_of(row['id'])
                except Exception:  # noqa: BLE001 估不出按 0(不卡秒数闸)
                    _need = 0
                # 健康准入(冷却/今日额度/日上限/秒数额度)**只针对豆包视频**:
                # 豆包对话 / 豆包图片 不吃视频配额, 也不该被视频的健康状态挡住
                # (2026-12-03 用户明确要求)。
                is_video = row['type'] == 'video'
                if want and is_video:
                    ok, reason = True, ''
                    try:
                        _snap = account_health.check(want, need_seconds=_need)
                        ok, reason = bool(_snap.get('available')), (_snap.get('reason') or '')
                    except Exception:  # noqa: BLE001 健康判定异常不挡派发
                        ok = True
                    if not ok:
                        # 秒数类等待补一句行动指引(改档位/等恢复), 客户不用猜怎么办
                        if '秒数额度不足' in reason:
                            reason += '; 可改低清晰度档位或等额度明天恢复'
                        self._health_note(row['id'], acc_names.get(want, want), reason)
                        continue                  # 冷却中/当日超限/秒数不足(用户点名账号也只能等)
                if not want:
                    # 2026-11-02: AI绘图/AI数字人经服务器中转出片, 不依赖豆包账号 ——
                    # 没有任何账号(甚至没登录过豆包)也要能正常派发
                    # ai_rb(RunningHub)用的是**客户自己的 RH 账号**, 不占豆包账号 ——
                    # 2026-12-15: 之前漏在这里 → 没有空闲豆包号就一直 pending,
                    # 任务根本没派出去(工作流也没导入 RH)。ai_rb_director 不在此列:
                    # 它走豆包对话, 确实要豆包号。
                    if row['type'] in ('ai_agnes', 'ai_image', 'ai_dh', 'ai_music', 'ai_h3',
                                       'ai_h3s', 'ai_h3s25', 'ai_h3s26', 'ai_happywan',
                                       'ai_pixverse', 'ai_xcdh', 'ai_xcdh_img',
                                       'ai_rb'):
                        want = ''
                    elif row['type'] == 'ai_db_guest':
                        # 视频专区-豆包: 账号模式要账号(归一成 video 链路);
                        # 访客模式(dbg_mode=guest)不占账号
                        try:
                            _dbgp = json.loads(row['params'] or '{}') or {}
                        except Exception:  # noqa: BLE001 params 损坏按账号模式
                            _dbgp = {}
                        if str(_dbgp.get('dbg_mode') or 'account') == 'guest':
                            want = ''
                    elif not free_accounts:
                        continue                  # 无空闲账号可分配
                    else:
                        # 2026-11-24 LRU 轮换 + 秒数配额: 先剔除剩余秒数不够本任务的号
                        # (4K 大单不打到快烧完的号上, 防半途额度枯竭报废), 再挑上次
                        # 派发最早的空闲号, 多账号自动摊匀
                        # ⚠ 健康过滤只对豆包视频生效(见上); 对话/图片照常用这些号
                        _cands = []
                        _why = []
                        for k in free_accounts:
                            if not is_video:
                                _cands.append(k)
                                continue
                            try:
                                _ck = account_health.check(k, need_seconds=_need)
                                if _ck.get('available'):
                                    _cands.append(k)
                                else:
                                    _why.append('%s: %s' % (acc_names.get(k, k[:8]),
                                                             _ck.get('reason') or '不可用'))
                            except Exception:  # noqa: BLE001 判定异常按可用
                                _cands.append(k)
                        if not _cands:
                            # 告诉用户到底为什么等、哪个号什么时候恢复(原来只说一句
                            # 「无可用空闲账号」, 用户不知道该等还是该处理)
                            if _why:
                                self._health_note(
                                    row['id'], '',
                                    '暂无健康可用的豆包号 —— ' + '; '.join(_why[:3])
                                    + ('; 等恢复后自动继续' if len(_why) <= 3 else '; 等恢复后自动继续'))
                            else:
                                self._health_note(
                                    row['id'], '',
                                    ('所有账号今日秒数额度都不够本单(需 %d 秒), 可改低清晰度档位或等额度明天恢复'
                                     % _need) if _need else '无可用空闲账号, 等待账号空闲')
                            continue              # 全员额度不够/不可用, 等下一拍
                        want = min(_cands,
                                   key=lambda k: (self._acct_lru.get(k, 0), k))
                        if want in busy_accounts:
                            continue
                cur = c.execute(
                    "UPDATE tasks SET status='running', account_key=?, started_at=?, "
                    "progress='排队完成, 开始执行' WHERE id=? AND status='pending'",
                    (want, int(time.time()), row['id']))
                if cur.rowcount == 1:             # 原子认领成功
                    # 取完整行(prompt/result 等大文本)交给执行线程 —— 只取这一条,
                    # 不再为一次派发把 200 行的 prompt 全搬进内存。
                    # 必须在**同一个连接**里查: 外层 UPDATE 还没提交,
                    # 另开连接在 WAL 模式下读不到(会拿到空行)。
                    fr = c.execute('SELECT * FROM tasks WHERE id=?',
                                   (int(row['id']),)).fetchone()
                    task = dict(fr) if fr else dict(row)
                    task['account_key'] = want
                    task.setdefault('id', row['id'])
                    task.setdefault('type', row['type'])
                    if want:                      # 被点名/自动分配都记 LRU, 后续自动任务轮开它
                        self._acct_lru[want] = time.time()
                    return task
                continue
        return {}

    def _need_of(self, task_id: int) -> int:
        """本任务的预估秒数成本(清晰度档位加权)。

        ★ 2026-12-03 性能修复: 原先每个 tick 对窗口内**每一行**都查库读提示词来估
          秒数 —— 实测 200 行待发时单次 _claim 要 74ms(每秒一拍 = 白烧 7% 一个核),
          而且搬的是 2.7MB/秒的大文本, 拖慢派发节奏(2026-11-29 那次优化就是为了
          不搬大文本, 秒数额度这版又搬回来了)。
          任务在 pending 期间参数/提示词不变 → **估一次缓存起来**即可;
          update_params 改了参数就失效重估。
        """
        tid = int(task_id)
        cached = self._need_cache.get(tid)
        if cached is not None:
            return cached
        try:
            need = int(quality.estimate_task(
                self._task_params(tid), self._task_prompt(tid)
            ).get('seconds') or 0)
        except Exception:  # noqa: BLE001 估不出按 0(不卡秒数闸)
            need = 0
        if len(self._need_cache) > 2000:
            self._need_cache.clear()
        self._need_cache[tid] = need
        return need

    def _task_params(self, task_id: int):
        """按 id 取任务 params(估秒数用)。

        estimate_task 的时长/清晰度档位都从 params 来, 所以秒数额度判定必须
        带上它 —— 只取这一行, 不是把 200 行的 params 全搬进内存。
        """
        try:
            with self._conn() as c:
                r = c.execute('SELECT params FROM tasks WHERE id=?',
                              (int(task_id),)).fetchone()
            if not r:
                return None
            return json.loads(r['params'] or '{}') or None
        except Exception:  # noqa: BLE001 取不到按无参数处理
            return None

    def _task_prompt(self, task_id: int) -> str:
        """按 id 取任务提示词(估秒数用)。

        estimate_task 的时长优先取 params['duration'], 只有 params 没带时长时
        才需要从提示词里正则抓 —— 绝大多数任务不必再读大文本。
        """
        try:
            with self._conn() as c:
                r = c.execute('SELECT params, prompt FROM tasks WHERE id=?',
                              (int(task_id),)).fetchone()
            if not r:
                return ''
            try:
                _p = json.loads(r['params'] or '{}') or {}
            except Exception:  # noqa: BLE001
                _p = {}
            if _p.get('duration') or _p.get('seconds'):
                return ''                       # params 已带时长, 提示词用不上
            return r['prompt'] or ''
        except Exception:  # noqa: BLE001 取不到按无提示词处理
            return ''

    def _eff_limit(self) -> int:
        """有效并发上限 = workers_limit + 正在等上游任务位的中转任务数。

        2026-12-12(用户要求): h3/排队多 在上游位满时是在 worker 里睡着等位的,
        那不占浏览器也不占 CPU —— 不该算进并发占用。否则几单 h3 排队就能把
        worker 槽全占死, 豆包视频这类浏览器任务全部派不出去(队头阻塞)。
        """
        try:
            with self._conn() as c:
                rows = c.execute(
                    "SELECT progress FROM tasks WHERE status='running'").fetchall()
            waiting = sum(1 for r in rows
                          if _WAIT_UPSTREAM_MARK in str(r['progress'] or ''))
        except Exception:  # noqa: BLE001 查不到就按原上限走
            return self.workers_limit
        return self.workers_limit + waiting

    def _schedule_loop(self):
        _sweep_tick = 0
        while not self._stop_evt.is_set():
            try:
                # 先收割已完成的工作线程(异常在此兜底, 不让调度线程死掉)
                for tid, th in list(self._workers.items()):
                    if not th.is_alive():
                        self._workers.pop(tid, None)
                # ★ 2026-12-23(第三十五批 P1-2): 僵死判定自己跑 ——
                #   原来 sweep_stale 只在 list_tasks(前端拉任务列表)里触发,
                #   客户不开任务列表 → running 僵死任务永远不判 → 账号被长期占住。
                #   现在每 10 拍(约 10 秒)扫一次(只扫 running)。
                _sweep_tick += 1
                if _sweep_tick >= 10:
                    _sweep_tick = 0
                    try:
                        self.sweep_stale(pending_too=True)
                    except Exception as e:  # noqa: BLE001 巡检异常不影响调度
                        self._log('僵死巡检异常(忽略): %s' % e)
                # 一拍内把并发槽占满(突发入队不用等 1s/个)
                if self._executor:
                    while len(self._workers) < self._eff_limit():
                        task = self._claim()
                        if not task:
                            break
                        tid = task['id']
                        th = threading.Thread(target=self._run_task, args=(task,),
                                              name='t15-task-%d' % tid, daemon=True)
                        self._workers[tid] = th
                        th.start()
                        self._log('任务 #%d(%s) 已派发给账号 %s%s'
                                  % (tid, task['type'], task['account_key'],
                                     (' 第%d次尝试' % (int(task.get('attempts') or 0) + 1))
                                     if task.get('attempts') else ''))
            except Exception as e:  # noqa: BLE001 调度线程绝不退出
                self._log('调度循环异常(忽略): %s' % e)
            self._stop_evt.wait(1.0)

    def _upscale_video_result(self, task: dict, result: dict) -> dict:
        """清晰度档位闭环(2026-11-24): video 任务 params.resolution 为 1080p/2k/4k 时,
        成片落盘后本地 ffmpeg lanczos 超分到目标档位(对标竞品清晰度调度)。

        - 720p = 豆包原生直出档, 不处理
        - 源片已不小于目标档位时不缩水(保留原片画质)
        - 超分是增强兜底: 单文件失败只记日志保留原片, 绝不毙单
        - 进度写 progress 字段(不走 on_progress —— 它带取消语义, 产物已生成
          不该再被取消标 canceled)

        2026-12-08(视频专区-排队多): 上游只出 720P, 6 种画幅(16:9/9:16/4:3/3:4/1:1/21:9),
        套固定分辨率盒会把非 16:9 拉变形 → 按**短边**等比超分(短边 1080 → 16:9 得
        1920×1080, 9:16 得 1080×1920, 4:3 得 1440×1080, 1:1 得 1080×1080)。
        """
        if not isinstance(result, dict):
            return result
        ttype = task.get('type') or ''
        # 2026-12-19: RB 国内版任务(ai_rb)也接上本机超分闭环
        if ttype not in _UPSCALE_TYPES:
            return result
        try:
            pp = task.get('params')
            if isinstance(pp, str):
                pp = json.loads(pp) if pp else {}
            tier = quality.normalize((pp or {}).get('resolution'))
        except Exception:  # noqa: BLE001 参数损坏按原生档
            return result
        if ttype == 'ai_rb':
            # RB 图片档出的是图(不是视频) → 不做视频超分
            try:
                _pk = str((pp or {}).get('rb_preset') or '')
            except Exception:  # noqa: BLE001
                _pk = ''
            if _pk in ('h3_t2i', 'h3_edit', 'h3_upscale'):
                return result
        if tier == '720p':
            return result
        # 2026-12-25(第五十一批): 云端专区的 1080P 档 = 原样交付(云端出来什么就是什么),
        # 本机不做任何增强; 只有 2K/4K 档才放大。
        if ttype in _CLOUD_RES_TYPES and tier == '1080p':
            return result
        files = [str(x) for x in (result.get('files') or []) if str(x or '').strip()]
        if not files:
            return result
        tid = task['id']
        label = quality.tier_label(tier)
        n_up = 0
        for i, fp in enumerate(files):
            self._set(tid, progress='清晰度 %s · 处理 %d/%d'
                      % (label, i + 1, len(files)))
            # 豆包: 固定分辨率盒(源片只有 16:9/9:16); 视频专区/排队多: 短边等比(多画幅)
            if ttype in _SHORT_SIDE_TYPES:
                r = video_merge.upscale_file_short_side(
                    fp, _TIER_SHORT.get(tier, 1080),
                    progress_fn=(lambda p, _i=i: self._set(
                        tid, progress='增强 %s: %.0f%% (%d/%d)'
                        % (label, p, _i + 1, len(files)))))
            else:
                r = video_merge.upscale_file(
                    fp, tier,
                    progress_fn=(lambda p, _i=i: self._set(
                        tid, progress='超分 %s: %.0f%% (%d/%d)'
                        % (label, p, _i + 1, len(files)))))
            if r.get('ok') and r.get('upscaled'):
                n_up += 1
                # 2026-12-09: 视频专区/排队多用「增强」措辞(与界面一致), 不出现「超分」
                self._log('任务 #%s 已%s到 %s: %s'
                          % (tid, '增强' if ttype != 'video' else '超分', label, r.get('msg')))
            elif not r.get('ok'):
                self._log('任务 #%s %s降级(保留原片): %s'
                          % (tid, '增强' if ttype != 'video' else '超分', r.get('msg')))
        if n_up:
            result['upscaled'] = True
            result['resolution'] = tier
        return result

    def _set(self, task_id: int, **fields):
        if not fields:
            return
        # 用户已取消的: 不许被工作线程改回 完成/失败(否则界面又变成"生成中/已完成")
        if 'status' in fields and str(fields.get('status')) in ('done', 'failed', 'success'):
            with self._conn() as c:
                row = c.execute('SELECT status FROM tasks WHERE id=?', (task_id,)).fetchone()
                if row and str(row['status']) == 'canceled':
                    fields = {k: v for k, v in fields.items() if k not in ('status',)}
                    if not fields:
                        return
        sets = ', '.join('%s=?' % k for k in fields)
        with self._conn() as c:
            c.execute('UPDATE tasks SET %s WHERE id=?' % sets,
                      tuple(fields.values()) + (task_id,))

    def _run_task(self, task: dict):
        tid = task['id']
        t0 = time.time()
        # 全链路采集(2026-11-12): 工作线程锚定任务上下文, 引擎各模块日志经 bridge tee 入链;
        # 失败/取消/完成的终态事件在这里打点, 失败上报 chain 字段由 bridge 在 on_finish 导出
        chain.begin(tid)
        chain.add('task', '任务开始: type=%s 账号=%s 提示词=%d字 第%d次尝试'
                  % (task.get('type'), task.get('account_key') or '(自动)',
                     len(task.get('prompt') or ''), int(task.get('attempts') or 0) + 1))

        def on_progress(msg: str):
            if self._canceled_requested(tid):
                raise _TaskCanceled()
            chain.add('progress', msg)
            self._set(tid, progress=str(msg)[:200])

        def _finish(row: dict):
            """终态回调(桥层 toast + 前端事件); 回调异常绝不外溢。"""
            if self.on_finish:
                try:
                    self.on_finish(row, row['status'])
                except Exception as e:  # noqa: BLE001
                    self._log('on_finish 回调异常(忽略): %s' % e)

        try:
            if self._canceled_requested(tid):
                raise _TaskCanceled()
            result = self._executor(task, on_progress)
            # 清晰度档位闭环(2026-11-24): 高档位视频产物落盘后本地超分(失败降级不毙单)
            result = self._upscale_video_result(task, result)
            n_files = len((result or {}).get('files') or [])
            # 2026-12-20: 耗时只统计 exe 真正在跑的时间(关 exe 的空档不算)
            self._add_run_ms(tid, int((time.time() - t0) * 1000))
            self._set(tid, status='done', progress='完成', finished_at=int(time.time()),
                      result=json.dumps(result or {}, ensure_ascii=False), error='')
            # 2026-11-19 账号健康: 成功即记账(当日/累计用量+1, 连续失败清零, 冷却解除)
            try:
                _pp = task.get('params')
                if isinstance(_pp, str):
                    _pp = json.loads(_pp) if _pp else None
                _secs = int(quality.estimate_task(_pp, task.get('prompt'))
                            .get('seconds') or 0)
            except Exception:  # noqa: BLE001 估不出不计秒数, 只计次数
                _secs = 0
            # 2026-12-03: 成功记账 —— 「累计成功」所有豆包任务都算(账号活跃度),
            #   但当日用量/秒数额度/连败清零/冷却解除只归豆包视频(健康闸只管视频)
            account_health.record_success(
                task.get('account_key'), seconds=_secs,
                video=(task.get('type') == 'video'))
            chain.add('result', '完成: 产物 %d 个, 耗时 %.1fs' % (n_files, time.time() - t0))
            # 2026-10-29: 完成日志带类型/账号/产物数, 报障时一条日志即可对账
            self._log('任务 #%d 完成(%.1fs) type=%s 账号=%s 产物=%d个'
                      % (tid, time.time() - t0, task['type'],
                         task.get('account_key') or '', n_files))
            _finish(self.get(tid))
        except _TaskCanceled:
            self._add_run_ms(tid, int((time.time() - t0) * 1000))
            self._set(tid, status='canceled', progress='已中止', finished_at=int(time.time()),
                      error='用户取消')
            chain.add('error', '用户取消(执行 %.1fs)' % (time.time() - t0))
            self._log('任务 #%d 已取消(执行 %.1fs)' % (tid, time.time() - t0))
            _finish(self.get(tid))
        except Exception as e:  # noqa: BLE001 工作线程异常 → 任务失败
            # 2026-12-07: 报错文案脱敏(上游域名不能进任务错误 —— 界面/上报都看得到)
            err = mask.mask_text('%s: %s' % (e.__class__.__name__, e))[:500]
            chain.add('error', err)
            # 2026-11-19 账号健康: 失败记账(连续失败+1, 达阈值自动指数退避冷却);
            # key 为空(服务器中转类任务)模块内部直接忽略, 不会误伤无账号链路
            # 2026-12-03: 健康档案只归**豆包视频** —— 豆包对话/豆包图片不记账,
            #   视频的健康状态也不该反过来挡对话/图片(准入闸同样只对 video 生效)。
            if task.get('type') == 'video':
                account_health.record_failure(task.get('account_key'), err)
            # 2026-11-20 额度耗尽终态(任务#16): 豆包明确回复"额度已用完"即当日额度
            # 耗尽 —— 记账号健康终态, 今天不再向该号派发(再提交也只是白烧一轮发送),
            # 明天自动恢复。关键词与 _NO_AUTO_RETRY_KEYS 口径一致。
            if task.get('type') == 'video' and task.get('account_key') and any(
                    k in err for k in ('额度已用完', '开通订阅畅享更多额度')):
                account_health.mark_quota_exhausted(task['account_key'], err)
            # 2026-10-29: 失败必落全堆栈 —— NameError 这类只在堆栈里能看到出错的
            # 文件与行号, 只记 message 排障等于瞎猜(1.0.38 教训)
            self._log('任务 #%d 失败(执行 %.1fs, 账号 %s): %s'
                      % (tid, time.time() - t0, task.get('account_key') or '', err))
            self._log('任务 #%d 堆栈:\n%s' % (tid, traceback.format_exc()))
            # 登录态失效类失败: 暂停该账号派发(重试无意义, 用户重新扫码后在 UI 恢复)
            if '登录' in err and task.get('account_key'):
                self.pause_account(task['account_key'], err[:80])
            # P1 自动重试: 非登录类失败且仍有额度 → 自动回 pending 再排队
            attempts = int(task.get('attempts') or 0)
            if self._canceled_requested(tid):
                # 用户在失败期间点了取消: 尊重取消意图, 不再自动重试(否则任务复活)
                self._add_run_ms(tid, int((time.time() - t0) * 1000))
                self._set(tid, status='canceled', progress='已中止',
                          finished_at=int(time.time()), error='用户取消(失败后取消)')
                chain.add('error', '失败后用户取消, 终止重试')
                _finish(self.get(tid))
                return
            if (self.max_auto_retry > 0 and attempts < self.max_auto_retry
                    and task.get('type') not in _NO_AUTO_RETRY_TYPES
                    and not any(k in err for k in _NO_AUTO_RETRY_KEYS)):
                # 同上: 回 pending 就要清 started_at(自动重试也是"还没开跑")
                self._set(tid, status='pending', progress='失败, 自动重试(%d/%d)'
                          % (attempts + 1, self.max_auto_retry),
                          attempts=attempts + 1, started_at=0, finished_at=0,
                          error='第%d次失败: %s' % (attempts + 1, err[:200]))
                chain.add('retry', '自动重试(%d/%d), 回队列继续(链路事件保留供复盘)'
                          % (attempts + 1, self.max_auto_retry))
                self._add_run_ms(tid, int((time.time() - t0) * 1000))
                self._log('任务 #%d 自动重试(%d/%d): %s'
                          % (tid, attempts + 1, self.max_auto_retry, err[:120]))
                return
            self._add_run_ms(tid, int((time.time() - t0) * 1000))
            self._set(tid, status='failed', progress='失败', finished_at=int(time.time()),
                      error=err)
            chain.add('error', '终态失败(执行 %.1fs)' % (time.time() - t0))
            _finish(self.get(tid))
        finally:
            # 线程复用前解除任务上下文(防下个任务串链); 链路内存由 bridge 终态 clear
            chain.end()


class _TaskCanceled(Exception):
    """内部: 用户请求取消(经 on_progress / _canceled_requested 抛出)。"""


# 供引擎在账号属主线程里自查取消标记(点取消 → 真去豆包页面点「停止生成」)。
# 类名保持 _TaskCanceled: 中转引擎用 __class__.__name__ 认它, 改名会漏判。
TaskCanceled = _TaskCanceled


def set_db_file(path: str):
    """登记当前队列库文件(引擎侧 is_canceled 按它读, 避免读到别的库)。"""
    global _DB_FILE
    _DB_FILE = path or ''


def is_canceled(task_id: int) -> bool:
    """任务是否被用户点了取消(独立于 on_progress 的只读检查, 不抛异常)。

    ⚠ 2026-12-24(第四十六批)修: 原来这里查的是
      `WHERE id=? AND status='running'` —— 但 cancel() 给**正在跑**的任务取消时,
      会**立刻**把 status 也置成 'canceled'(界面不能一直显示"生成中"、耗时不能一直加),
      于是这一行永远查不到了 → 工作线程永远收不到取消标记 →
      **豆包那边继续生成到底**, 客户点了取消, 额度照扣(白烧一次)。
      现在只认 progress='canceled'(这个值只有 cancel() 会写), 不看 status。
      实例方法 _canceled_requested 本来就是这个口径, 现在两边一致了。
    """
    try:
        conn = sqlite3.connect(_DB_FILE or paths.db_file(), timeout=5)
        try:
            row = conn.execute(
                "SELECT progress FROM tasks WHERE id=?", (int(task_id),)).fetchone()
            return bool(row and row[0] == 'canceled')
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 查不到就当没取消, 不影响生成
        return False

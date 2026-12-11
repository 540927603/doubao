# -*- coding: utf-8 -*-
"""任务执行链路采集器(2026-11-12): 每个任务从领取到终态的全部关键事件按时间线记录。

背景(2026-11-11 01:07 反问悬置事故): 失败任务只有最后一条 error 文本, 中间
豆包问了什么/我们回了什么/为什么判死 全无痕迹, 排障只能靠猜。本模块把
"整条链路"采回来, 随失败事件一并上报 /api/user/fail_report, 代理后台
失败详情可展开时间线逐帧复盘。

设计:
- 线程模型: 队列工作线程 + 账号属主线程都要能归因到任务 —— 用 thread-local
  存当前 tid, begin(tid) 在两条线程各锚一次(runner._run_on_worker /
  queue_manager._run_task); 各引擎模块的日志经 bridge 的 tee 包装自动入链,
  无需逐个调用点改造。
- add(stage, msg): stage ∈ progress/log/send/confirm/reject/captcha/download/
  error/result…; msg 单条截 500 字; 每任务最多 400 条(超出丢最旧, 保内存上限)。
- dump(tid): 序列化成紧凑 JSON 字符串(失败上报 chain 字段, 服务端 MEDIUMTEXT);
  空链返回 ''。clear(tid) 在任务终态(成功/失败/取消)由 bridge 清理。
- add()/dump() 全程异常兜底, 绝不影响任务链路(与 fail_reporter 同纪律)。
"""
import json
import threading
import time

from . import mask

# 单任务事件条数上限(超出丢最旧): 3600s 任务按 5s 轮询全打满也才 720 条,
# 400 条只留"关键节点+抽样日志", 足够复盘
EVENTS_MAX = 400
# 单条消息截断(日志行可能带长文案/URL)
MSG_MAX = 500
# dump 总字符上限(上报体积护栏; 服务端 MEDIUMTEXT 远大于此, 控制上传包体)
DUMP_MAX = 80000

_lock = threading.Lock()
_chains = {}                      # {tid: [{'t': 偏移秒, 'stage': str, 'msg': str}, ...]}
_t0 = {}                          # {tid: 首事件时刻(绝对时间戳), 偏移量基准}
_local = threading.local()


def begin(tid: int):
    """锚定当前线程的任务上下文(队列线程与账号属主线程各调一次)。"""
    try:
        _local.tid = int(tid or 0) or None
    except Exception:  # noqa: BLE001
        pass


def end():
    """解除当前线程的任务上下文(线程复用前必须清, 防串链)。"""
    try:
        _local.tid = None
    except Exception:  # noqa: BLE001
        pass


def add(stage: str, msg: str, tid: int = 0):
    """追加一条链路事件。tid=0 时取 thread-local 上下文; 无上下文时静默丢弃。"""
    try:
        _tid = int(tid or 0) or getattr(_local, 'tid', None)
        if not _tid:
            return
        now = time.time()
        with _lock:
            ev = _chains.setdefault(_tid, [])
            _t0.setdefault(_tid, now)
            ev.append({'t': round(now - _t0[_tid], 1),
                       'stage': str(stage or 'log')[:20],
                       # 2026-12-07: 入链前脱敏(上游域名不进链路时间线, 链路会随失败报告上报)
                       'msg': mask.mask_text(msg)[:MSG_MAX]})
            if len(ev) > EVENTS_MAX:
                del ev[0:len(ev) - EVENTS_MAX]
    except Exception:  # noqa: BLE001 链路采集绝不影响任务
        pass


def thread_log(msg: str):
    """日志 tee 入口(bridge 把引擎各模块日志包装后调这里): stage=log。"""
    add('log', msg)


def dump(tid: int) -> str:
    """导出任务链路为紧凑 JSON 字符串(失败上报用); 无记录返回 ''。

    超长时从最旧开始裁剪事件(保留最近的 —— 复盘最要紧的是死前发生了什么)。
    """
    try:
        with _lock:
            ev = list(_chains.get(int(tid or 0)) or [])
        if not ev:
            return ''
        out = json.dumps(ev, ensure_ascii=False, separators=(',', ':'))
        while len(out) > DUMP_MAX and len(ev) > 10:
            ev = ev[len(ev) // 5:]          # 丢最旧 20%
            out = json.dumps(ev, ensure_ascii=False, separators=(',', ':'))
        return out[:DUMP_MAX]
    except Exception:  # noqa: BLE001
        return ''


def clear(tid: int):
    """任务终态后释放内存(bridge 在 on_finish 统一调)。"""
    try:
        with _lock:
            _chains.pop(int(tid or 0), None)
            _t0.pop(int(tid or 0), None)
    except Exception:  # noqa: BLE001
        pass


def pending_count() -> int:
    """在采任务数(诊断用)。"""
    try:
        with _lock:
            return len(_chains)
    except Exception:  # noqa: BLE001
        return 0

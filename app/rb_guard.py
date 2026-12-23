# -*- coding: utf-8 -*-
"""RB 工作流 · 账号治理(2026-12-18)

RH 因为建单太频繁会把账号封掉(登录返回 333「账号违反用户协议，已被限制登录」,
服务端把该号所有 token 作废: 所有接口 code=412 TOKEN_INVALID)。所以要管住三件事:

1. **每日建单次数上限**(默认 8 次/天/号, 客户可在 RB 账号列表自己改, 0 = 不限)
   —— 计数按**自然日**, 跨天自动归零; 上限存在本机账号池行上(daily_limit),
   同时上报服务器(rb_accounts.daily_limit / today_used / today_date),
   总后台账号列表能看能改。
2. **单账号单任务**: 同一时刻一个号只能跑一个 RB 任务(客户原话「单账号只能单任务进行」),
   多账号可以并发 —— 所以每个号要有独立的浏览器 profile, 不能共用。
3. **封号(banned)状态**: 探测到风控文案就标封号, 立刻停止派单, 并把原因上报,
   免得反复拿封号去撞 RH(撞得越多越难解封)。

健康状态取值(沿用 rb_health 的口径, 这里补一个 banned):
    ok / expired / limited / error / unknown / banned
"""
import threading
import time

HEALTH_OK = 'ok'
HEALTH_EXPIRED = 'expired'
HEALTH_LIMITED = 'limited'
HEALTH_ERROR = 'error'
HEALTH_UNKNOWN = 'unknown'
HEALTH_BANNED = 'banned'

DEFAULT_DAILY_LIMIT = 8

# RH 风控封号的特征文案(命中任一即判定 banned)
_BANNED_HINTS = (
    '账号违反用户协议',
    '已被限制登录',
    '限制登录',
    '违反用户协议',
    'USER_BANNED',
    'ACCOUNT_BANNED',
    '已被封禁',
    '账号已被封',
)


def is_banned_error(text: str) -> bool:
    """接口/登录报错 → 是不是「被平台封号」。"""
    t = str(text or '')
    return any(h in t for h in _BANNED_HINTS)


def today_str() -> str:
    return time.strftime('%Y-%m-%d')


def limit_of(account: dict) -> int:
    """这个号的每日建单上限(默认 8; 0 = 不限)。"""
    try:
        return max(0, int(account.get('daily_limit') if account is not None else DEFAULT_DAILY_LIMIT))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_LIMIT


def used_of(account: dict) -> int:
    """今日已建单次数(跨天自动归零)。"""
    row = account or {}
    if str(row.get('today_date') or '') != today_str():
        return 0
    try:
        return max(0, int(row.get('today_used') or 0))
    except (TypeError, ValueError):
        return 0


def left_of(account: dict) -> int:
    """今日还能建几次(limit=0 表示不限 → 返回一个大数)。"""
    lim = limit_of(account)
    if lim <= 0:
        return 999999
    return max(0, lim - used_of(account))


def daily_block_reason(account: dict) -> str:
    """超过每日上限 → 给用户看的原因(空串 = 没超)。"""
    lim = limit_of(account)
    if lim <= 0:
        return ''
    if used_of(account) >= lim:
        return ('账号 %s 今日已用 %d 次(上限 %d 次/天), 明天自动恢复'
                % ((account or {}).get('account_name') or '?', used_of(account), lim))
    return ''


def health_of(account: dict) -> str:
    row = account or {}
    h = str(row.get('health') or HEALTH_UNKNOWN)
    if h == HEALTH_EXPIRED:
        return h
    if int(row.get('banned') or 0) > 0 or str(row.get('status') or '') == 'banned':
        return HEALTH_BANNED
    return h


def is_banned(account: dict) -> bool:
    return health_of(account) == HEALTH_BANNED


def unavailable_reason(account: dict) -> str:
    """这个号现在能不能派单? 不能 → 原因(空串 = 能)。"""
    row = account or {}
    name = str(row.get('account_name') or '?')
    if is_banned(row):
        note = str(row.get('banned_note') or row.get('health_note') or '')
        return '账号 %s 已被平台封号%s' % (name, ('(' + note + ')') if note else '')
    status = str(row.get('status') or '')
    if status in ('disabled',):
        return '账号 %s 已被禁用' % name
    h = health_of(row)
    if h == HEALTH_EXPIRED:
        return '账号 %s 登录态已过期, 需要重新登录' % name
    if h == HEALTH_LIMITED:
        return '账号 %s 赠送桶已空, 换个号或等明天' % name
    if not str(row.get('token') or ''):
        return '账号 %s 没有登录态, 需要重新登录' % name
    return daily_block_reason(row)


def usable(account: dict) -> bool:
    return not unavailable_reason(account)


def mark_used(account: dict) -> dict:
    """记一次建单(今日计数 +1, 跨天归零)。返回写回后的行。"""
    row = dict(account or {})
    if str(row.get('today_date') or '') != today_str():
        row['today_date'] = today_str()
        row['today_used'] = 0
    try:
        row['today_used'] = max(0, int(row.get('today_used') or 0)) + 1
    except (TypeError, ValueError):
        row['today_used'] = 1
    return row


def mark_banned(account: dict, note: str = '') -> dict:
    """标封号(立刻停止派单这个号)。"""
    row = dict(account or {})
    row['banned'] = 1
    row['status'] = 'banned'
    row['health'] = HEALTH_BANNED
    row['banned_note'] = str(note or '')[:240]
    row['health_note'] = row['banned_note'] or '已被平台封号(风控限制)'
    return row


# ── 单账号单任务锁(同机多账号并发时, 一个号同一时刻只跑一个 RB 任务) ──
_LOCK = threading.Lock()
_BUSY = {}          # account_name → task_id
_LOCKS = {}         # account_name → threading.Lock


def _lock_for(name: str) -> threading.Lock:
    with _LOCK:
        lk = _LOCKS.get(name)
        if lk is None:
            lk = threading.Lock()
            _LOCKS[name] = lk
        return lk


def busy_accounts() -> list:
    """当前正被 RB 任务占用的账号名。"""
    with _LOCK:
        return list(_BUSY.keys())


def is_busy(name: str) -> bool:
    with _LOCK:
        return str(name) in _BUSY


class AccountBusy(Exception):
    """指定账号正在跑别的任务(单账号只能单任务)。"""


def acquire(name: str, task_id: int = 0) -> bool:
    """占号; 已被占用 → False。"""
    key = str(name or '')
    if not key:
        return True
    with _LOCK:
        if key in _BUSY:
            return False
        _BUSY[key] = int(task_id or 0)
        return True


def release(name: str) -> None:
    key = str(name or '')
    if not key:
        return
    with _LOCK:
        _BUSY.pop(key, None)


# NaN
# 在途任务登记(2026-12-18)
# NaN
# 「还没拿到视频」的任务就算进行中: 从建单成功到成片落地, 这个号一直被占着。
# 超过 1 小时还没拿到视频 → 肯定卡死了(RH 实例被回收 / 事件流断了 / 网络挂了),
# 这时不能继续等, 要做的是: 判失败 + 删掉 RH 上那条任务 + 把号放出来。
#
# 为什么必须删 RH 任务: RH 每个号只留 ~10 条任务历史, 满了建单直接被拒
# (CREATE_MAX_TASKS_LIMIT, 2026-12-18 实测: /task/list 只回 10 条, 第 11 条建不了)。
INFLIGHT_MAX_AGE_S = 3600

_INFLIGHT = {}          # account_name → {'rh_task_id','local_task_id','label','started'}
_INFLIGHT_LOCK = threading.Lock()


def mark_inflight(account_name, rh_task_id='', local_task_id=0, label=''):
    """登记「这个号上有个还没拿到视频的任务」。"""
    key = str(account_name or '')
    if not key:
        return
    with _INFLIGHT_LOCK:
        _INFLIGHT[key] = {
            'rh_task_id': str(rh_task_id or ''),
            'local_task_id': int(local_task_id or 0),
            'label': str(label or ''),
            'started': time.time(),
        }


def clear_inflight(account_name):
    """任务收尾(成功/失败) → 撤掉登记。"""
    key = str(account_name or '')
    if not key:
        return
    with _INFLIGHT_LOCK:
        _INFLIGHT.pop(key, None)


def inflight_snapshot() -> dict:
    """在途任务快照(账号 → 登记信息), 给诊断/界面用。"""
    with _INFLIGHT_LOCK:
        return {k: dict(v) for k, v in _INFLIGHT.items()}


def inflight_of(account_name) -> dict:
    """某个号当前的在途任务登记(没有就是空 dict)。"""
    with _INFLIGHT_LOCK:
        ent = _INFLIGHT.get(str(account_name or ''))
        return dict(ent) if ent else {}


def release_local_task(local_task_id: int) -> str:
    """看门狗判失败时放号: 按本地任务号找到占着的账号并释放。

    工作线程卡死时它自己 finally 里的 release() 跑不到, 账号会一直被占着 →
    界面看着「这个号一直在跑任务」, 自动选号也永远选不到它。
    返回被释放的账号名(没有就空串)。
    """
    lid = int(local_task_id or 0)
    if not lid:
        return ''
    hit = ''
    with _LOCK:
        for name, tid in list(_BUSY.items()):
            if int(tid or 0) == lid:
                hit = name
                _BUSY.pop(name, None)
    with _INFLIGHT_LOCK:
        for name, ent in list(_INFLIGHT.items()):
            if int(ent.get('local_task_id') or 0) == lid:
                _INFLIGHT.pop(name, None)
                hit = hit or name
    return hit


def sweep_inflight(max_age: int = INFLIGHT_MAX_AGE_S, on_timeout=None) -> list:
    """扫在途任务: 超过 max_age 秒还没拿到视频 → 判失败。

    on_timeout(ent) 用来做清场(删 RH 任务); 回调异常不影响其它条目。
    返回被判超时的条目(带 account_name / rh_task_id / local_task_id / age)。
    """
    now = time.time()
    expired = []
    with _INFLIGHT_LOCK:
        for name, ent in list(_INFLIGHT.items()):
            started = float(ent.get('started') or 0)
            if not started or now - started <= float(max_age):
                continue
            _INFLIGHT.pop(name, None)
            item = dict(ent)
            item['account_name'] = name
            item['age'] = int(now - started)
            expired.append(item)
    for ent in expired:
        if on_timeout:
            try:
                on_timeout(ent)
            except Exception:  # noqa: BLE001 清理失败不影响判失败
                pass
    return expired


def pick_account(accounts, wanted: str = '', busy: list = None, platform: str = 'rh_cn'):
    """选一个能用的号。

    wanted 非空(用户在表单里点名了) → 就用它; 不健康/封号/超限/正忙 → 抛异常说明原因。
    wanted 为空(自动) → 按「今日剩余次数最多 + 最久没用」挑一个健康的号。

    返回 (account, why) —— why 非空表示没选到, why 是给用户看的原因。
    """
    # 2026-12-22: 按平台挑号 —— 国际版(rh_intl)的号不能被国内版任务选中, 反之亦然
    plat = str(platform or 'rh_cn')
    rows = [a for a in (accounts or []) if str(a.get('platform') or plat) == plat]
    rows = [a for a in rows if str(a.get('token') or '')]
    if not rows:
        return None, ('还没有登录 %s 账号, 请先在「%s」页面登录'
                      % ('RH 国际版' if plat == 'rh_intl' else 'RH 国内版',
                         'RB国际版账号' if plat == 'rh_intl' else 'RB国内版账号'))

    busy_names = set(str(x) for x in (busy if busy is not None else busy_accounts()))
    want = str(wanted or '').strip()

    if want:
        hit = None
        for a in rows:
            if str(a.get('account_name') or '') == want:
                hit = a
                break
        if hit is None:
            return None, '账号 %s 不在账号池里, 请重新选择' % want
        reason = unavailable_reason(hit)
        if reason:
            return None, reason
        if want in busy_names:
            return None, '账号 %s 正在跑其它任务(单账号同时只能跑一个任务)' % want
        return hit, ''

    # 自动: 先滤掉不健康/封号/超限/正忙的
    cands = []
    why = []
    for a in rows:
        name = str(a.get('account_name') or '?')
        reason = unavailable_reason(a)
        if reason:
            why.append(reason)
            continue
        if name in busy_names:
            why.append('账号 %s 正在跑其它任务(单账号同时只能跑一个任务)' % name)
            continue
        cands.append(a)
    if not cands:
        return None, ('没有可用账号 —— ' + '; '.join(why[:3]) if why else '没有可用账号')
    # 今日剩余次数多的优先; 一样就按账号名稳定排序(避免每次都挑同一个)
    cands.sort(key=lambda a: (-left_of(a), str(a.get('account_name') or '')))
    return cands[0], ''

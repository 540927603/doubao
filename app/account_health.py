# -*- coding: utf-8 -*-
"""账号健康管理(2026-11-19, 参考竞品 JingpinAI accounts 表模型逆向结论)。

竞品 accounts 表核心字段: used_count/total_limit/daily_used/daily_limit/
cooldown_until/consecutive_failures —— 账号全生命周期健康管理。本模块同思路
移植到 Python 侧:

- record_success: 当日用量+1 / 累计+1, 连续失败清零, 冷却解除(成功即账号健康)
- record_failure: 连续失败+1 并留痕最后错误; 达到阈值自动冷却(指数退避),
  冷却期间调度器不给该账号派新任务 —— 防风控升级连环烧号
- check/is_available: 调度器 _claim 派发前准入(当日用量超限 / 冷却中 → 不可派)
- reset_account: 扫码登录成功(账号记录重新落盘)即重置失败/冷却 —— 新登录态
  视为账号恢复; 当日用量不清(那是额度事实, 不是健康事实)
- forget: 账号删除时清掉健康档案

落盘: data/account_health.json —— 明文 JSON 只含计数/时间戳(无 cookie 类敏感
数据), 进程重启不丢; 原子写(tmp + os.replace)。

配置(服务器 /api/app/config 远程热调, bridge._apply_remote_config 接入):
- daily_limit: 每账号每日成功任务上限(0 = 不限, 默认 0 —— 不拦付费大户)
- fail_threshold: 连续失败多少次触发冷却(默认 3, 竞品口径)
- cooldown_base_min / cooldown_max_min: 冷却时长指数退避的基数/封顶(分钟)

线程安全: 模块级 RLock —— 调度线程(_claim)/任务工作线程(_run_task)/bridge
UI 线程(doubao_accounts)三方并发读写同一份档案。
"""
import json
import os
import threading
import time

from . import paths

# 默认参数(远程配置可覆盖, 见 apply_config)
CFG = {
    'daily_limit': 0,          # 每账号每日成功任务上限, 0=不限
    'daily_limit_seconds': 0,  # 每账号每日生成秒数配额(0=不限; 按清晰度档位加权, 见 quality.py)
    'fail_threshold': 3,       # 连续失败 N 次 → 冷却
    'cooldown_base_min': 10,   # 冷却基数(分钟): 第 N 次触发 = base × 2^(N-threshold)
    'cooldown_max_min': 120,   # 冷却封顶(分钟)
}

_log_fn = lambda msg: print('[health] %s' % msg, flush=True)


def set_log(fn):
    global _log_fn
    _log_fn = fn or _log_fn


def log(msg):
    try:
        _log_fn(msg)
    except Exception:  # noqa: BLE001 日志绝不外溢
        pass


def _file() -> str:
    return os.path.join(paths.data_dir(), 'account_health.json')


_lock = threading.RLock()
_data = None          # {key: {...}} 进程内缓存, 每次变更原子落盘


def _today() -> str:
    return time.strftime('%Y-%m-%d')


def _load():
    global _data
    if _data is None:
        try:
            with open(_file(), 'r', encoding='utf-8') as f:
                _data = json.load(f)
            if not isinstance(_data, dict):
                _data = {}
        except Exception:  # noqa: BLE001 缺文件/损坏 → 空档案起家
            _data = {}
    return _data


def _save():
    global _data
    try:
        tmp = _file() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(_data or {}, f, ensure_ascii=False)
        os.replace(tmp, _file())
    except Exception as e:  # noqa: BLE001 落盘失败只影响持久化, 内存态继续用
        log('健康档案落盘失败(忽略): %s' % e)


def _rec(key: str, today: str) -> dict:
    """取账号档案; 跨天自动滚动「今日」口径的计数(读侧不落盘, 写时才持久化)。

    2026-12-03(用户口径「健康状态当天有效, 24 点后自动刷新」): 跨天重置
      · daily_used / daily_used_seconds —— 今日用量/今日秒数额度
      · consecutive_failures           —— 「今日连败次数」, 隔夜不算昨天的账
    但 **cooldown_until 不重置**: 那是防风控的**实时刹车**(10~120 分钟),
    时间戳到了自然就解冻, 跨夜继续挂着是刻意的(别在 0 点把刚冷却的号放出去烧)。
    """
    d = _load()
    rec = d.get(key)
    if not isinstance(rec, dict):
        rec = {}
        d[key] = rec
    if rec.get('daily_date') != today:
        rec['daily_date'] = today
        rec['daily_used'] = 0
        rec['daily_used_seconds'] = 0  # 秒数配额随天滚动, 防昨日用量虚增今日额度
        rec['consecutive_failures'] = 0  # 「今日连败」隔夜清零(昨天的账不算今天)
    return rec


def apply_config(cfg: dict) -> int:
    """应用远程配置(护栏: 只认数值且夹在安全区间, 防服务端手误)。返回生效项数。"""
    if not isinstance(cfg, dict):
        return 0
    n = 0
    v = cfg.get('daily_limit')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        CFG['daily_limit'] = int(max(0, min(float(v), 999)))
        n += 1
    v = cfg.get('daily_limit_seconds')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        CFG['daily_limit_seconds'] = int(max(0, min(float(v), 86400)))
        n += 1
    v = cfg.get('fail_threshold')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        CFG['fail_threshold'] = int(max(1, min(float(v), 10)))
        n += 1
    v = cfg.get('cooldown_base_min')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        CFG['cooldown_base_min'] = int(max(1, min(float(v), 180)))
        n += 1
    v = cfg.get('cooldown_max_min')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        CFG['cooldown_max_min'] = int(max(5, min(float(v), 1440)))
        n += 1
    return n


def record_success(key: str, seconds: int = 0, video: bool = True):
    """任务成功。

    video=True(豆包视频): 记今日用量/今日秒数额度 + 累计 + 连败清零 + 冷却解除。
    video=False(豆包对话/豆包图片): **只累加「累计成功」通用计数**, 不碰视频口径的
      任何字段 —— 当日用量/秒数额度/连败/冷却都归视频, 对话图片插进来会把视频的
      额度吃掉、也会把视频号的连败计数搅乱(健康闸只对视频生效, 2026-12-03)。
      但「累计成功 N」是账号活跃度, 对话图片也该算进去, 否则只用对话的用户
      看到的一直是「累计成功 0」。
    key 空(服务器中转类任务)直接忽略。"""
    key = str(key or '').strip()
    if not key:
        return
    now = int(time.time())
    try:
        secs = max(0, int(seconds or 0))
    except (TypeError, ValueError):
        secs = 0
    with _lock:
        rec = _rec(key, _today())
        rec['total_used'] = int(rec.get('total_used') or 0) + 1
        if not video:
            rec['last_used_at'] = now
            rec['last_success_at'] = now
            rec['updated_at'] = now
            _save()
            return
        rec['daily_used'] = int(rec.get('daily_used') or 0) + 1
        rec['total_used_seconds'] = int(rec.get('total_used_seconds') or 0) + secs
        rec['daily_used_seconds'] = (int(rec.get('daily_used_seconds') or 0)
                                     if rec.get('daily_date') == _today() else 0) + secs
        had_cooldown = bool(rec.get('cooldown_until'))
        if had_cooldown or int(rec.get('consecutive_failures') or 0):
            log('账号 %s 任务成功: 连续失败已清零%s'
                % (key, '(冷却解除)' if had_cooldown else ''))
        rec['consecutive_failures'] = 0
        rec['cooldown_until'] = 0

        rec['last_error'] = ''
        rec['last_used_at'] = now
        rec['last_success_at'] = now
        rec['updated_at'] = now
        _save()


def mark_quota_exhausted(key: str, error: str = ''):
    """豆包明确回复"额度已用完"(2026-11-20 任务实测: "今日视频生成免费额度已用完。
    开通订阅畅享更多额度。"): 记当日额度终态, 当天不再向该号派发任何任务 ——
    再提交一次也不可能出额度, 白烧一轮发送还容易触发风控。次日自动恢复(平台按天
    发额度); 重新登录不豁免(额度是账号事实, 不是登录态问题)。"""
    key = str(key or '').strip()
    if not key:
        return
    now = int(time.time())
    with _lock:
        rec = _rec(key, _today())
        if rec.get('quota_exhausted_date') != _today():
            log('账号 %s 额度耗尽终态: 今日不再派发, 明天自动恢复: %s'
                % (key, str(error or '今日视频额度已用完')[:100]))
        rec['quota_exhausted_date'] = _today()
        rec['last_error'] = str(error or '今日视频额度已用完')[:200]
        rec['last_used_at'] = now
        rec['updated_at'] = now
        _save()


def record_failure(key: str, error: str = ''):
    """任务失败: 连续失败+1; 达阈值自动冷却(指数退避), 触发瞬间打一条日志。"""
    key = str(key or '').strip()
    if not key:
        return
    now = int(time.time())
    with _lock:
        rec = _rec(key, _today())
        rec['consecutive_failures'] = int(rec.get('consecutive_failures') or 0) + 1
        rec['last_error'] = str(error or '')[:200]
        rec['last_used_at'] = now
        rec['updated_at'] = now
        fails = rec['consecutive_failures']
        if fails >= CFG['fail_threshold']:
            over = fails - CFG['fail_threshold']
            minutes = min(CFG['cooldown_base_min'] * (2 ** min(over, 10)),
                          CFG['cooldown_max_min'])
            rec['cooldown_until'] = now + minutes * 60
            log('账号 %s 连续失败 %d 次, 自动冷却 %d 分钟(至 %s): %s'
                % (key, fails, minutes, time.strftime('%H:%M', time.localtime(rec['cooldown_until'])),
                   str(error or '')[:100]))
        _save()


def check(key: str, need_seconds: int = 0) -> dict:
    """派发准入判定: {'available': bool, 'reason': str, ...健康快照}。

    只读(跨天滚动在内存里做, 不落盘 —— 读侧高频, 避免每秒一拍都写盘)。
    need_seconds(2026-11-24): 本任务预计秒数成本(清晰度档位加权), 配了
    daily_limit_seconds 时做剩余额度准入 —— 剩余不够的号不接大单, 防
    「4K 大单打到快烧完的号上, 前几镜成功后一镜被平台拒」的半途报废。"""
    key = str(key or '').strip()
    now = int(time.time())
    today = _today()
    try:
        need = max(0, int(need_seconds or 0))
    except (TypeError, ValueError):
        need = 0
    with _lock:
        rec = _rec(key, today)
        snap = {'daily_used': int(rec.get('daily_used') or 0),
                'daily_limit': CFG['daily_limit'],
                'total_used': int(rec.get('total_used') or 0),
                'daily_used_seconds': (int(rec.get('daily_used_seconds') or 0)
                                       if rec.get('daily_date') == today else 0),
                'daily_limit_seconds': CFG['daily_limit_seconds'],
                'total_used_seconds': int(rec.get('total_used_seconds') or 0),
                'consecutive_failures': int(rec.get('consecutive_failures') or 0),
                'cooldown_until': int(rec.get('cooldown_until') or 0),
                'last_error': rec.get('last_error') or '',
                'last_success_at': int(rec.get('last_success_at') or 0)}
    if snap['cooldown_until'] > now:
        left = snap['cooldown_until'] - now
        snap['available'] = False
        snap['reason'] = '冷却中(还剩 %d 分钟): %s' % (
            max(1, round(left / 60)), snap['last_error'] or '连续失败')
        return snap
    snap['cooldown_until'] = 0
    if rec.get('quota_exhausted_date') == today:
        # 额度耗尽是平台事实, 优先级高于冷却/日上限 —— 命中即今天别再试这个号
        snap['quota_exhausted'] = True
        snap['available'] = False
        snap['reason'] = '今日视频额度已用完(明天自动恢复)'
        return snap
    if CFG['daily_limit'] and snap['daily_used'] >= CFG['daily_limit']:
        snap['available'] = False
        snap['reason'] = '今日用量已达上限(%d/%d)' % (snap['daily_used'], CFG['daily_limit'])
        return snap
    if CFG['daily_limit_seconds']:
        remain = max(0, CFG['daily_limit_seconds'] - snap['daily_used_seconds'])
        snap['seconds_remain'] = remain
        if need > 0 and remain < need:
            snap['available'] = False
            snap['reason'] = ('今日秒数额度不足(剩 %d 秒, 本次按清晰度需 %d 秒)'
                              % (remain, need))
            return snap
    snap['available'] = True
    snap['reason'] = ''
    return snap


def is_available(key: str) -> bool:
    try:
        return bool(check(key).get('available'))
    except Exception:  # noqa: BLE001 健康模块任何异常都不许挡派发
        return True


def reset_account(key: str):
    """登录成功/账号重新落盘: 重置连续失败与冷却(当日用量保留 —— 额度是事实)。"""
    key = str(key or '').strip()
    if not key:
        return
    with _lock:
        rec = _rec(key, _today())
        if rec.get('consecutive_failures') or rec.get('cooldown_until') or rec.get('last_error'):
            log('账号 %s 重新登录, 失败计数/冷却已重置' % key)
        rec['consecutive_failures'] = 0
        rec['cooldown_until'] = 0
        rec['last_error'] = ''
        rec['updated_at'] = int(time.time())
        _save()


def forget(key: str):
    """账号删除: 健康档案一并清掉。"""
    key = str(key or '').strip()
    if not key:
        return
    with _lock:
        d = _load()
        if key in d:
            d.pop(key, None)
            _save()


def snapshot() -> dict:
    """全量健康档案(UI 展示用), 顺带把冷却过期的条目清零展示。"""
    now = int(time.time())
    today = _today()
    with _lock:
        d = _load()
        out = {}
        for k, rec in d.items():
            if not isinstance(rec, dict):
                continue
            used = int(rec.get('daily_used') or 0) if rec.get('daily_date') == today else 0
            cd = int(rec.get('cooldown_until') or 0)
            used_sec = (int(rec.get('daily_used_seconds') or 0)
                        if rec.get('daily_date') == today else 0)
            out[k] = {'daily_used': used, 'daily_limit': CFG['daily_limit'],
                      'total_used': int(rec.get('total_used') or 0),
                      'daily_used_seconds': used_sec,
                      'daily_limit_seconds': CFG['daily_limit_seconds'],
                      'seconds_remain': (max(0, CFG['daily_limit_seconds'] - used_sec)
                                         if CFG['daily_limit_seconds'] else 0),
                      'total_used_seconds': int(rec.get('total_used_seconds') or 0),
                      'consecutive_failures': int(rec.get('consecutive_failures') or 0),
                      'cooling': bool(cd > now),
                      'cooldown_until': cd if cd > now else 0,
                      'quota_exhausted': rec.get('quota_exhausted_date') == today,
                      'last_error': rec.get('last_error') or ''}
        return out


def state(key: str) -> dict:
    """单账号健康快照(bridge doubao_accounts 每账号注入用)。"""
    c = check(key)
    return {'daily_used': c.get('daily_used'), 'daily_limit': c.get('daily_limit'),
            'total_used': c.get('total_used'),
            'daily_used_seconds': c.get('daily_used_seconds'),
            'daily_limit_seconds': c.get('daily_limit_seconds'),
            'seconds_remain': c.get('seconds_remain') or 0,
            'total_used_seconds': c.get('total_used_seconds'),
            'consecutive_failures': c.get('consecutive_failures'),
            'cooling': bool(c.get('cooldown_until')),
            'cooldown_until': c.get('cooldown_until') or 0,
            'quota_exhausted': bool(c.get('quota_exhausted')),
            'available': bool(c.get('available')),
            'reason': c.get('reason') or ''}

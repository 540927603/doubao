# -*- coding: utf-8 -*-
"""RB 工作流 · 账号池健康状态(2026-12-14)。

RH 账号"不健康"有好几种原因, 处理方式完全不同, 必须分开:
    ok        正常
    expired   登录态过期 —— RH 的 access token 是短期 JWT, 过期后所有接口 401。
              唯一解法是客户自己用「浏览器登录」重新抓凭据(验证码也是客户过)。
    limited   赠送桶空了 —— 换号就行, 不用重新登录。
              (2026-12-23: 免费视频(SKU)流程已删 → 不再看福利vip视频次数)
    error     网络/其它异常 —— 稍后重试。

另外盯一个硬约束: 退积分通道要求 paidPoint 恒为 0。客户自己充了钱(pay_point>0)时,
退积分通道就不该再跑, 这里单独标出来提醒。

状态直接落在本机账号池(rb_store)的行上, 不另开状态文件 —— 账号池本身就是真相。
"""
import time

HEALTH_OK = 'ok'
HEALTH_EXPIRED = 'expired'
HEALTH_LIMITED = 'limited'
HEALTH_ERROR = 'error'
HEALTH_UNKNOWN = 'unknown'
# 2026-12-18: 被平台风控封号(登录 333「账号违反用户协议，已被限制登录」)
#   —— 终态, 重新登录没用, 只能换号, 所以单列一个状态不去混进 expired。
HEALTH_BANNED = 'banned'

HEALTH_TEXT = {
    HEALTH_OK: '正常',
    HEALTH_EXPIRED: '登录态已过期, 需要重新登录',
    HEALTH_LIMITED: '赠送桶已空',
    HEALTH_BANNED: '已被平台封号(风控限制)',
    HEALTH_ERROR: '异常',
    HEALTH_UNKNOWN: '未检测',
}

# 登录态失效的特征(命中任一即判定 expired)
_EXPIRED_HINTS = ('登录凭据无效', '登录已失效', '请重新登录', 'TOKEN_INVALID',
                   'UNAUTHORIZED', '未登录', 'UNAUTHENTICATED', '401')


def _looks_expired(text: str) -> bool:
    t = str(text or '')
    return any(h in t for h in _EXPIRED_HINTS)


def _claim_daily_gift(client) -> bool:
    """赠送桶空的时候顺手领一次每日赠送(领到了返回 True)。

    2026-12-24: 客户问「赠送桶为什么会空?」—— RH 的每日赠送积分**每天 30 分、
    当天零点过期**(实测 nearestExpireTime = 次日 00:00; rb_client.free_snapshot
    的注释也写着「每日赠送积分桶(每天 30 分)」)。桶空最常见是「今天还没领」,
    不是被扣光 → 体检时顺手领一次, 别让能用的号白白闲置。
    claim_daily_gift() 自己会先看 dailyGift.granted, 领过了不会重复领。
    """
    try:
        return bool(client.claim_daily_gift())
    except Exception:  # noqa: BLE001
        return False



def _relogin_check(account: dict) -> dict:
    """用账号密码重登一次: 区分「登录态过期」与「账号被封」。

    封号的号用旧 token 调接口只会拿到 401/TOKEN_INVALID(看起来像过期),
    只有**重新登录**才会拿到「账号违反用户协议, 已被限制登录」的真话。

    返回 {banned, token, client, note}
    """
    from .rb_client import RhClient, RbError, RbBannedError

    platform = str(account.get('platform') or 'rh_cn')
    name = str(account.get('account_name') or '')
    pwd = str(account.get('pwd') or '')
    out = {'banned': False, 'token': '', 'client': None, 'note': ''}
    if platform not in ('rh_cn', 'rh_intl') or not name or not pwd:
        return out
    # 6 小时内查过一次就不再登录(免得反复登录被平台盯上)
    try:
        last = int(account.get('ban_checked_at') or 0)
    except (TypeError, ValueError):
        last = 0
    if last and (int(time.time()) - last) < 6 * 3600:
        return out
    try:
        client = RhClient.login(platform, name, pwd, timeout=20)
    except RbBannedError as e:
        out['banned'] = True
        out['note'] = ('重新登录被拒: %s' % str(e))[:180]
        return out
    except Exception:  # noqa: BLE001
        return out
    out['token'] = str(client.token or '')
    out['client'] = client
    out['note'] = '重新登录成功'
    return out


def _probe_quota(client, out: dict) -> dict:
    """登录态确认之后的额度探测(余额 / 赠送桶 / 付费桶)。"""
    # 2026-12-25: RbError 必须在这里导入 —— 下面三处 except 会用到它,
    #   以前只在 probe() 里局部导入, 这个函数跑到就是 NameError。
    from .rb_client import RbError
    balance = activity = paid = None
    free_video = None
    probe_failed = False
    try:
        pts = client.point_summary()
        balance = pts.get('balance_point')
        activity = pts.get('activity_point')
        paid = pts.get('paid_point')
    except RbError as e:
        probe_failed = True
        out['error'] = str(e)[:160]
    try:
        welfare = client.welfare()
        free_video = (welfare.get('free_video') or {}).get('remaining')
    except RbError:
        pass

    if probe_failed:
        # 额度接口本身挂了 → 这是接口/网络问题, 不是账号没分。
        #   以前这里会接着往下判「赠送桶空了」→ 把好号误标成 limited(号被白白闲置)。
        out.update({'ok': True, 'balance': balance, 'activity': activity,
                    'paid': paid, 'free_video': free_video,
                    'health': HEALTH_OK,
                    'note': '额度接口查询失败(%s) —— 账号本身正常, 赠送桶状态未知, 稍后重试'
                            % out['error']})
        return out

    out.update({'ok': True, 'balance': balance, 'activity': activity,
                'paid': paid, 'free_video': free_video,
                'health': HEALTH_OK, 'note': HEALTH_TEXT[HEALTH_OK]})
    # ③ 赠送桶空了 → limited(但登录态是好的, 不用重新登录)
    #   2026-12-23: 免费视频(SKU)流程删了 → 只看赠送桶, 不再看福利vip视频次数
    #   2026-12-24: 桶空先领一次每日赠送, 领到就不算 limited
    try:
        gift = float(activity or 0)
        if gift <= 0:
            if _claim_daily_gift(client):
                try:
                    pts2 = client.point_summary()
                    balance = pts2.get('balance_point')
                    activity = pts2.get('activity_point')
                    paid = pts2.get('paid_point')
                    gift = float(activity or 0)
                    out.update({'balance': balance, 'activity': activity, 'paid': paid})
                except RbError:
                    pass
            if gift <= 0:
                out['health'] = HEALTH_LIMITED
                out['note'] = ('赠送桶已空(每日赠送每天 30 分、当天零点过期; '
                               '今天领过了或已用完) —— 换号或明天再来')
            else:
                out['note'] = ('正常(今日每日赠送已领, 赠送桶现有 %.2f 分)' % gift)
    except (TypeError, ValueError):
        pass
    # ④ 付费桶被占用 → 提示(不是不健康, 但vip通道该停)
    try:
        if float(paid or 0) > 0:
            out['note'] = '付费积分桶有余额(%.2f), 退积分通道不再消耗它' % float(paid or 0)
    except (TypeError, ValueError):
        pass
    return out


def probe(account: dict) -> dict:
    """探一个 RH 账号: 登录态 + 三个额度桶。

    返回 {ok, health, note, balance, activity, paid, free_video, error}
    """
    from .rb_client import RhClient, RbError, RbBannedError

    platform = str(account.get('platform') or 'rh_cn')
    token = str(account.get('token') or '')
    name = str(account.get('account_name') or '')
    out = {'ok': False, 'health': HEALTH_UNKNOWN, 'note': '', 'balance': None,
           'activity': None, 'paid': None, 'free_video': None, 'error': ''}
    if not token:
        out['health'] = HEALTH_EXPIRED
        out['note'] = '没有登录态, 需要重新登录'
        return out

    client = RhClient(platform, token, team_id=str(account.get('team_id') or ''))
    # ① 登录态
    try:
        info = client.check_account()
    except RbBannedError as e:
        # ★ 被平台风控封号(登录/接口返回 333「账号违反用户协议, 已被限制登录」)
        msg = str(e)
        out['error'] = ('%s: %s' % (name, msg))[:200]
        out['health'] = HEALTH_BANNED
        out['banned'] = True
        out['ban_checked_at'] = int(time.time())
        out['note'] = ('已被平台封号(风控限制): %s'
                       % (msg.split(': ', 1)[-1] if ': ' in msg else msg))[:200]
        return out
    except RbError as e:
        msg = str(e)
        out['error'] = ('%s: %s' % (name, msg))[:200]
        # classify_from_error: banned(封号) / expired(登录态过期) / limited / error
        health = classify_from_error(msg)
        out['health'] = health
        out['note'] = HEALTH_TEXT.get(health) or msg[:120]
        if health == HEALTH_EXPIRED:
            # 登录态失效有两种可能: 只是 token 过期 / 账号被封。
            #   封号的号用旧 token 只报 401 → 只能用密码重登一次才能问出真话。
            again = _relogin_check(account)
            out['ban_checked_at'] = int(time.time())
            if again.get('banned'):
                out['health'] = HEALTH_BANNED
                out['banned'] = True
                out['note'] = ('已被平台封号(风控限制): %s'
                               % str(again.get('note') or '')[:160])
                return out
            if again.get('token'):
                # 只是 token 过期 → 顺手续期(体检完这个号就能直接派单)
                out['health'] = HEALTH_OK
                out['token'] = again['token']
                quota = _probe_quota(again.get('client') or client, out)
                quota['note'] = ('登录态已自动续期(原 token 过期)'
                                 + ((' · ' + str(quota.get('note'))) if quota.get('note') else ''))
                return quota
        return out
    except Exception as e:  # noqa: BLE001
        out['error'] = str(e)[:200]
        out['health'] = HEALTH_ERROR
        out['note'] = str(e)[:120]
        return out

    # ② 额度(登录态确认之后)
    return _probe_quota(client, out)


def classify_from_error(text: str) -> str:
    """接口报错 → 健康状态。"""
    from . import rb_guard as guard
    msg = str(text or '')
    # 封号判定放在最前: 封号后所有接口都是 412 TOKEN_INVALID,
    # 光看 TOKEN_INVALID 会误判成"登录态过期"(让人反复重登, 越试越封)。
    if guard.is_banned_error(msg):
        return HEALTH_BANNED
    if _looks_expired(msg):
        return HEALTH_EXPIRED
    if '余额不足' in msg or '积分不足' in msg or '额度' in msg or 'NOT_ENOUGH' in msg.upper():
        return HEALTH_LIMITED
    return HEALTH_ERROR


def apply(account: dict, health: str, note: str = '', snapshot: dict = None) -> dict:
    """把健康状态写回本机账号池(账号池本身就是真相, 不另开状态文件)。"""
    from . import rb_store as rb_store_mod
    row = dict(account or {})
    row['health'] = health or HEALTH_UNKNOWN
    row['health_note'] = str(note or '')[:240]
    row['health_at'] = int(time.time())
    if row['health'] == HEALTH_BANNED:
        row['status'] = 'banned'
        row['banned'] = 1
        row['banned_note'] = str(note or '')[:240]
    else:
        row['status'] = 'expired' if row['health'] == HEALTH_EXPIRED else 'idle'
    snap = snapshot or {}
    # 体检时重登续期 → 新 token 写回账号池(下次派单直接用新的)
    new_token = str(snap.get('token') or '')
    if new_token:
        row['token'] = new_token
    try:
        checked = int(snap.get('ban_checked_at') or 0)
    except (TypeError, ValueError):
        checked = 0
    if checked:
        row['ban_checked_at'] = checked
    if snap.get('activity') is not None:
        row['activity_point'] = snap.get('activity')
    if snap.get('paid') is not None:
        row['paid_point'] = snap.get('paid')
    if snap.get('free_video') is not None:
        row['free_video_left'] = snap.get('free_video')
    try:
        return rb_store_mod.upsert(row)
    except Exception:  # noqa: BLE001
        return row


def check_all(accounts=None, on_progress=None) -> list:
    """体检所有 RH 账号, 写回状态, 返回每个号的体检结果。"""
    from . import rb_store as rb_store_mod
    if accounts is None:
        accounts = rb_store_mod.load()
    out = []
    for acc in accounts:
        name = str(acc.get('account_name') or '')
        if on_progress:
            on_progress('体检 %s…' % name)
        res = probe(acc)
        row = apply(acc, res['health'], res['note'], res)
        if on_progress:
            # 结果也要落日志: 只记"体检 X…"的话, 出问题时看不出哪个号坏了
            on_progress('体检结果 %s → %s%s'
                        % (name, res['health'],
                           ('(%s)' % res['note']) if res.get('note') else ''))
        out.append({
            'platform': acc.get('platform'),
            'account_name': name,
            'health': res['health'],
            'health_text': HEALTH_TEXT.get(res['health'], res['health']),
            'note': res['note'],
            'balance_point': res.get('balance'),
            'activity_point': res.get('activity'),
            'paid_point': res.get('paid'),
            'free_video_remaining': res.get('free_video'),
            'error': res.get('error') or '',
            'need_login': 1 if res['health'] == HEALTH_EXPIRED else 0,
            # 被封号的号: 体检结果里带上标记 → 桥接层上报服务器(总后台也看得见)
            'banned': 1 if res['health'] == HEALTH_BANNED else 0,
            'banned_note': str(res.get('note') or '')[:240] if res['health'] == HEALTH_BANNED else '',
        })
    return out

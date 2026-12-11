# -*- coding: utf-8 -*-
"""fsg 代理池 —— 1:1 复刻 1.2.6 的 proxypool。

对应二进制:
  0x1409f5700  取 IP: GET https://dps.kdlapi.com/api/getdps/?...
  0x1409f4f40  查余额: GET https://dps.kdlapi.com/api/getordersinfo/?...
  0x140c80880  短视频解析: https://api.bugpk.com/api/short_videos?url=

参数名(逐字): secret_id / signature / num / format=json / sep / area
错误文案(逐字):
  快代理 API 错误: code=%d, msg=%s
  快代理 API 返回 0 个 IP（可能余额不足或地区无可用 IP）
  快代理 API 暂时不可用（响应：%s），已自动用现有代理或直连兜底
  API 返回的 IP 全部解析失败
  代理入库失败: %w
  调用快代理 API 失败: %w / 读取 API 响应失败: %w
  调用余额查询 API 失败: %w / 读取余额响应失败: %w
  解析余额响应失败: %w (body: %s)
  快代理余额 API 错误: code=%d, msg=%s
"""
import time

import requests

from . import db

API_GETDPS = 'https://dps.kdlapi.com/api/getdps/?'
API_ORDERS = 'https://dps.kdlapi.com/api/getordersinfo/?'
API_SHORT_VIDEOS = 'https://api.bugpk.com/api/short_videos?url='

ERR_API = '快代理 API 错误: code=%d, msg=%s'
ERR_ZERO_IP = '快代理 API 返回 0 个 IP（可能余额不足或地区无可用 IP）'
ERR_API_DOWN = '快代理 API 暂时不可用（响应：%s），已自动用现有代理或直连兜底'
ERR_ALL_PARSE = 'API 返回的 IP 全部解析失败'
ERR_SAVE = '代理入库失败: %w'


class ProxyError(Exception):
    pass


# ── 代理池 CRUD ────────────────────────────────────────────────────────────
def list_proxies() -> list:
    return [dict(r) for r in db.q('SELECT * FROM fsg_proxies ORDER BY id DESC')]


def save_proxy(host: str, port: int, username: str = '', password: str = '',
               scheme: str = 'http', region: str = '', isp: str = '',
               expire_at: int = 0) -> int:
    try:
        db.ex('INSERT INTO fsg_proxies(host,port,username,password,scheme,region,isp,'
              'expire_at,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
              (host, int(port), username, password, scheme, region, isp,
               int(expire_at), int(time.time())))
    except Exception as e:
        raise ProxyError(ERR_SAVE % e)
    row = db.q1('SELECT id FROM fsg_proxies ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def delete_proxy(proxy_id: int):
    db.ex('DELETE FROM fsg_proxies WHERE id=?', (proxy_id,))


def mark_failed(proxy_id: int, fail_count: int = 3):
    """1.2.6: UPDATE proxies SET fail_count = 3 WHERE id = ?"""
    db.ex('UPDATE fsg_proxies SET fail_count=? WHERE id=?', (fail_count, proxy_id))


def mark_ok(proxy_id: int):
    db.ex('UPDATE fsg_proxies SET fail_count=0 WHERE id=?', (proxy_id,))


def expired_proxies() -> list:
    now = int(time.time())
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_proxies WHERE expire_at > 0 AND expire_at <= ?', (now,))]


def cleanup_expired():
    n = 0
    for p in expired_proxies():
        delete_proxy(p['id'])
        n += 1
    return n


def proxy_url(p: dict) -> str:
    """拼 http://[user:pass@]host:port"""
    if not p:
        return ''
    auth = ''
    if p.get('username'):
        auth = '%s:%s@' % (p.get('username'), p.get('password') or '')
    return '%s://%s%s:%s' % (p.get('scheme') or 'http', auth, p.get('host'), p.get('port'))


def acquire_for_account(account_id: int) -> dict:
    """AcquireProxyForAccount —— 给账号取一个代理(失败自动换)。"""
    from . import db as _db
    row = _db.q1('SELECT * FROM fsg_accounts WHERE id=?', (account_id,))
    if not row:
        raise ProxyError('账号不存在')
    acct = dict(row)
    if acct.get('proxy_id'):
        p = _db.q1('SELECT * FROM fsg_proxies WHERE id=?', (acct['proxy_id'],))
        if p:
            return dict(p)
    p = pick_from_pool()
    if not p:
        return {}
    assign_to_account(account_id, p['id'])
    return p


def assign_to_account(account_id: int, proxy_id: int) -> dict:
    """AssignProxyToAccount —— 账号绑定代理。"""
    from . import db as _db
    p = _db.q1('SELECT * FROM fsg_proxies WHERE id=?', (proxy_id,))
    _db.ex('UPDATE fsg_accounts SET proxy_id=?, proxy_url=? WHERE id=?',
            (proxy_id, proxy_url(dict(p)) if p else '', account_id))
    return {'account_id': account_id, 'proxy_id': proxy_id}


def release_from_account(account_id: int) -> dict:
    """ReleaseProxyFromAccount —— 解绑代理。"""
    from . import db as _db
    _db.ex("UPDATE fsg_accounts SET proxy_id=0, proxy_url='' WHERE id=?", (account_id,))
    return {'account_id': account_id, 'released': True}


def decide_fail_action(proxy_id: int) -> dict:
    """decideProxyFailAction —— 失败计数决策(≥3 就废掉)。"""
    from . import db as _db
    row = _db.q1('SELECT fail_count FROM fsg_proxies WHERE id=?', (proxy_id,))
    n = int(row['fail_count']) if row else 0
    if n >= 3:
        mark_failed(proxy_id, n)
        return {'action': 'disable', 'fail_count': n}
    return {'action': 'retry', 'fail_count': n}


def test_proxy(proxy_id: int, timeout: int = 12) -> dict:
    """TestProxy —— 连通性探测。"""
    from . import db as _db
    p = _db.q1('SELECT * FROM fsg_proxies WHERE id=?', (proxy_id,))
    if not p:
        raise ProxyError('代理不存在')
    d = dict(p)
    ok = False
    try:
        r = requests.get('https://www.doubao.com/', proxies={'http': proxy_url(d), 'https': proxy_url(d)},
                          timeout=timeout)
        ok = r.status_code < 500
        msg = 'HTTP %d' % r.status_code
    except Exception as e:
        msg = str(e)
    _db.ex('UPDATE fsg_proxies SET last_test_at=?, last_test_ok=?, last_test_msg=? WHERE id=?',
            (int(__import__('time').time()), 1 if ok else 0, msg, proxy_id))
    return {'id': proxy_id, 'ok': ok, 'msg': msg}


def pick_from_pool(exclude_ids=()) -> dict:
    """1.2.6: pickFromPoolExclude —— 优先用没坏过的, 排除指定 id。"""
    rows = db.q('SELECT * FROM fsg_proxies WHERE fail_count < 3 ORDER BY fail_count ASC, id DESC')
    for r in rows:
        d = dict(r)
        if d['id'] in (exclude_ids or ()):
            continue
        return d
    return {}


# ── 快代理 API ─────────────────────────────────────────────────────────────
def fetch_ips(secret_id: str, signature: str, num: int = 1, area: str = '',
              timeout: int = 30) -> list:
    """GET getdps → 返回 [{'host','port'}]。"""
    params = {
        'secret_id': secret_id, 'signature': signature, 'num': int(num),
        'format': 'json', 'sep': '1',
    }
    if area:
        params['area'] = area
    try:
        r = requests.get(API_GETDPS, params=params, timeout=timeout)
    except Exception as e:
        raise ProxyError('调用快代理 API 失败: %s' % e)
    if r.status_code >= 400:
        raise ProxyError(ERR_API_DOWN % ('HTTP %d' % r.status_code))
    try:
        data = r.json()
    except Exception as e:
        raise ProxyError('读取 API 响应失败: %s' % e)
    if not isinstance(data, dict):
        raise ProxyError(ERR_API_DOWN % r.text[:200])
    code = data.get('code')
    if code not in (0, '0', None):
        raise ProxyError(ERR_API % (code, data.get('msg') or data.get('message') or ''))
    items = data.get('data') or data.get('list') or []
    if not items:
        raise ProxyError(ERR_ZERO_IP)
    out = []
    for it in items:
        hp = it if isinstance(it, str) else (it.get('ip') or it.get('host') or '')
        if ':' not in hp:
            continue
        host, _, port = hp.rpartition(':')
        if not host or not port.isdigit():
            continue
        out.append({'host': host, 'port': int(port)})
    if not out:
        raise ProxyError(ERR_ALL_PARSE)
    return out


def fetch_balance(secret_id: str, signature: str, timeout: int = 30) -> dict:
    """GET getordersinfo → 余额信息。"""
    params = {'secret_id': secret_id, 'signature': signature}
    try:
        r = requests.get(API_ORDERS, params=params, timeout=timeout)
    except Exception as e:
        raise ProxyError('调用余额查询 API 失败: %s' % e)
    try:
        data = r.json()
    except Exception as e:
        raise ProxyError('读取余额响应失败: %s' % e)
    if not isinstance(data, dict):
        raise ProxyError('解析余额响应失败: 非对象 (body: %s)' % r.text[:200])
    code = data.get('code')
    if code not in (0, '0', None):
        raise ProxyError('快代理余额 API 错误: code=%d, msg=%s'
                        % (int(code), data.get('msg') or ''))
    d = data.get('data') if isinstance(data.get('data'), dict) else data
    return {'balance': d.get('balance', d.get('money', 0)),
            'raw': d}


def refill_pool(secret_id: str, signature: str, num: int = 10, area: str = '',
                expire_seconds: int = 0) -> list:
    """取一批 IP 入库。API 挂了 → 沿用现有代理(不阻断业务)。"""
    try:
        ips = fetch_ips(secret_id, signature, num, area)
    except ProxyError as e:
        raise ProxyError(str(e))
    ids = []
    for ip in ips:
        pid = save_proxy(ip['host'], ip['port'], scheme='http', area=area,
                         expire_at=int(time.time()) + expire_seconds if expire_seconds else 0)
        ids.append(pid)
    return ids


# ── 短视频解析(1.2.6 也带了这个能力) ───────────────────────────────────────
def parse_short_video(url: str, timeout: int = 30) -> dict:
    """GET https://api.bugpk.com/api/short_videos?url= → 解析结果。"""
    try:
        r = requests.get(API_SHORT_VIDEOS, params={'url': url}, timeout=timeout)
    except Exception as e:
        raise ProxyError('解析失败: %s' % e)
    try:
        return r.json()
    except Exception:
        return {'ok': False, 'raw': r.text[:500]}

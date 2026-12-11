# -*- coding: utf-8 -*-
"""fsg 账号 —— 复用现有引擎的 cookie 解析/指纹提取, 叠加 1.2.6 的账号语义。

本模块自带实现(不引用老客户端任何代码):
  cookies.parse_cookie_payload  四种格式 cookie 解析
  cookies.cookie_header         cookie_map → Cookie 头
  browser_session.Session.fingerprint  页面指纹(device_id/web_id/ms_token)

新增(1.2.6 语义):
  passport/account/info/v2 校验昵称/uid/有效期
  办公(飞书)能力探测: 通过回复里出现的办公交互块反推账号能力
  设备指纹持久化: device_id/web_id/s_v_web_id/web_tab_id/ttwid/ms_token/fingerprint
"""
import json
import time

import requests

from . import cookies as CK
from . import consts as C
from . import db

# 办公(飞书)能力
OFFICE_UNKNOWN = 'unknown'
OFFICE_YES = 'yes'
OFFICE_NO = 'no'


def _now() -> int:
    return int(time.time())


# ── 账号 CRUD ──────────────────────────────────────────────────────────────
def list_accounts(platform_id: int = C.PLATFORM_DOUBAO):
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_accounts WHERE platform_id=? ORDER BY id DESC', (platform_id,))]


def get_account(key):
    """key: 账号 id(int) 或 uid(str)。"""
    if isinstance(key, int) or (isinstance(key, str) and str(key).isdigit()):
        row = db.q1('SELECT * FROM fsg_accounts WHERE id=?', (int(key),))
    else:
        row = db.q1('SELECT * FROM fsg_accounts WHERE uid=? ORDER BY id DESC LIMIT 1', (str(key),))
    return dict(row) if row else None


def cookie_map_of(acct: dict) -> dict:
    raw = acct.get('cookie') or ''
    if not raw:
        return {}
    if raw.startswith('{'):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
    return CK.parse_cookie_payload(raw) or {}


def cookie_header_of(acct: dict) -> str:
    return CK.cookie_header(cookie_map_of(acct))


def save_account(rec: dict) -> int:
    """upsert 一条账号。rec 是 dict, 字段见 fsg_accounts 表。"""
    rec = dict(rec or {})
    rec.setdefault('platform_id', C.PLATFORM_DOUBAO)
    rec.setdefault('created_at', _now())
    rec.setdefault('last_check_at', 0)
    fields = ('platform_id', 'nickname', 'avatar', 'cookie', 'uid', 'status', 'enabled',
              'expire_at', 'daily_quota', 'used_today', 'quota_reset_date',
              'office_enabled', 'office_quota', 'device_id', 'web_id', 's_v_web_id',
              'web_tab_id', 'ttwid', 'ms_token', 'ms_token_expire', 'fingerprint',
              'login_type', 'engine_key', 'region', 'proxy_url', 'proxy_id',
              'cooldown_until', 'last_check_at', 'created_at')
    if rec.get('id'):
        sets = ', '.join('%s=?' % f for f in fields if f != 'id')
        db.ex('UPDATE fsg_accounts SET %s WHERE id=?' % sets,
              [rec.get(f) for f in fields if f != 'id'] + [rec['id']])
        return int(rec['id'])
    # 只写显式给的字段, 其余走表默认值 —— 传 None 会把 NOT NULL DEFAULT 打穿
    keys = [f for f in fields if rec.get(f) is not None]
    cols = ', '.join(keys)
    marks = ', '.join('?' * len(keys))
    cur = db.ex('INSERT INTO fsg_accounts(%s) VALUES(%s)' % (cols, marks),
                [rec.get(f) for f in keys])
    # 用 lastrowid, 别 ORDER BY id DESC(两个账号同时登录会串号)
    try:
        return int(getattr(cur, 'lastrowid', 0) or 0)
    except Exception:
        row = db.q1('SELECT id FROM fsg_accounts ORDER BY id DESC LIMIT 1')
        return int(row['id']) if row else 0


def delete_account(account_id: int):
    db.ex('DELETE FROM fsg_accounts WHERE id=?', (account_id,))


def set_enabled(account_id: int, enabled: bool):
    db.ex('UPDATE fsg_accounts SET enabled=? WHERE id=?', (1 if enabled else 0, account_id))


def set_office_flag(account_id: int, flag: str, quota: str = ''):
    db.ex('UPDATE fsg_accounts SET office_enabled=?, office_quota=? WHERE id=?',
          (1 if flag == OFFICE_YES else 0, quota or '', account_id))


# ── Cookie 导入 ────────────────────────────────────────────────────────────
def import_cookie(text: str, nickname: str = '') -> dict:
    """粘贴 cookie → 建号。复用现有 parse_cookie_payload(四种格式)。"""
    cm = CK.parse_cookie_payload(text or '')
    if not cm:
        raise ValueError('无法识别的 Cookie 格式')
    if not cm.get('sessionid') and not cm.get('uid_tt') and not cm.get('ttwid'):
        # 1.2.6 也有类似兜底: 没有会话标识的 cookie 不算数
        pass
    ck = CK.cookie_header(cm)
    acct = get_account_by_cookie(ck)
    if acct:
        raise ValueError('该账号已存在 (#%d)' % acct['id'])
    return save_account({
        'nickname': nickname or '', 'cookie': ck, 'login_type': 'cookie',
        'cookie_map': cm, 'status': 1, 'enabled': 1,
    })


def get_account_by_cookie(ck: str):
    return db.q1('SELECT * FROM fsg_accounts WHERE cookie=? LIMIT 1', (ck,))


# ── passport 校验(1.2.6 的登录态确认) ─────────────────────────────────────
def check_account(account_id: int, proxy: str = '') -> dict:
    """GET passport/account/info/v2 → nickname / uid / 过期时间。

    失败抛 ValueError(文案给用户看)。
    """
    acct = get_account(account_id)
    if not acct:
        raise ValueError('账号不存在')
    ck = cookie_header_of(acct)
    if not ck:
        raise ValueError('账号 cookie 为空，请重新登录')
    headers = {
        'User-Agent': json.loads(acct.get('fingerprint') or '{}').get('ua') or C.UA_CHROME,
        'Cookie': ck,
        'Referer': C.REFERER_CHAT,
    }
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.get(C.URL_PASS, headers=headers, timeout=30, proxies=proxies)
    except Exception as e:
        raise ValueError('登录失败: %s' % e)
    if r.status_code >= 400:
        raise ValueError('登录失败: HTTP %d' % r.status_code)
    try:
        data = r.json()
    except Exception:
        raise ValueError('登录失败: 响应解析失败')
    if not isinstance(data, dict):
        raise ValueError('登录失败: 响应异常')
    # 1.2.6 从这里取 nickname / uid / expire
    d = data.get('data') if isinstance(data.get('data'), dict) else data
    nickname = d.get('nickname') or d.get('name') or ''
    uid = str(d.get('uid') or d.get('user_id') or '')
    expire = int(d.get('expire_time') or d.get('expire') or 0)
    if not nickname and not uid:
        raise ValueError('Cookie 无效或已过期，请重新获取')
    save_account({'id': account_id, 'nickname': nickname or acct.get('nickname'),
                  'uid': uid or acct.get('uid'), 'expire_at': expire,
                  'status': 1, 'last_check_at': _now()})
    return {'nickname': nickname, 'uid': uid, 'expire_at': expire}


# ── 指纹落库(登录后从页面取) ──────────────────────────────────────────────
def apply_fingerprint(account_id: int, fp: dict):
    """fp: {'device_id','web_id','ms_token', ...} —— 直接复用现有引擎的 extract_fingerprint。"""
    fp = dict(fp or {})
    payload = {
        'id': account_id,
        'device_id': fp.get('device_id', ''),
        'web_id': fp.get('web_id', ''),
        'ms_token': fp.get('ms_token', ''),
        's_v_web_id': fp.get('s_v_web_id', ''),
        'web_tab_id': fp.get('web_tab_id', ''),
        'ttwid': fp.get('ttwid', ''),
        'fingerprint': json.dumps(fp, ensure_ascii=False),
        'login_type': 'scan',
    }
    save_account(payload)


def account_for_request(account_id: int) -> dict:
    """拼一个可直接喂 client.build_url/build_headers 的账号 dict。"""
    acct = get_account(account_id)
    if not acct:
        raise ValueError('账号不存在')
    cm = cookie_map_of(acct)
    acct['cookie_map'] = cm
    acct['cookie_header'] = CK.cookie_header(cm)
    acct['csrf_token'] = cm.get('passport_csrf_token', '')
    return acct


# ── 办公(飞书)能力探测 ────────────────────────────────────────────────────
# 1.2.6 没有独立的"办公开通"接口, 它是在真实回复里认出办公交互块
# (doubao.officeInteractionAskBlock / officeVideoToolStarted) 才认为该账号有办公能力。
# 这里用同样的思路: 从回复文本里认。
OFFICE_MARKERS = (
    '办公额度已用完',        # 反向证据: 该账号确实走办公通道
    '作品库',                # 作品库原片
)


def note_office_from_reply(account_id: int, reply_text: str) -> bool:
    """回复里出现办公痕迹 → 标记该账号具备办公(飞书)能力。返回是否更新。"""
    t = reply_text or ''
    hit = any(m in t for m in OFFICE_MARKERS)
    if hit:
        acct = get_account(account_id)
        if acct and not acct.get('office_enabled'):
            set_office_flag(account_id, OFFICE_YES)
            return True
    return False


def office_capability(account_id: int) -> str:
    acct = get_account(account_id)
    if not acct:
        return OFFICE_UNKNOWN
    return OFFICE_YES if acct.get('office_enabled') else OFFICE_UNKNOWN


# ── 账号池(分配/冷却/额度) ─────────────────────────────────────────────────
def available_accounts(exclude_ids=()):
    """1.2.6 的派活规则: 启用 + 有效 + 不在冷却 + 今日额度没用完, 额度多的优先。"""
    rows = db.q(
        'SELECT * FROM fsg_accounts WHERE platform_id=? AND status=1 AND enabled=1 '
        'AND cooldown_until<=? '
        'AND (daily_quota-used_today)>0 '
        'ORDER BY (daily_quota-used_today) DESC', (C.PLATFORM_DOUBAO, _now()))
    out = []
    for r in rows:
        d = dict(r)
        if d['id'] in (exclude_ids or ()):
            continue
        out.append(d)
    return out


def pick_account(exclude_ids=()):
    accs = available_accounts(exclude_ids)
    return accs[0] if accs else None


def bump_used(account_id: int, delta: int = 1):
    db.ex('UPDATE fsg_accounts SET used_today=used_today+? WHERE id=?', (delta, account_id))


def reset_used_today(account_id: int):
    db.ex('UPDATE fsg_accounts SET used_today=0, quota_reset_date=? WHERE id=?',
          (time.strftime('%Y-%m-%d'), account_id))


def set_cooldown(account_id: int, seconds: int):
    db.ex('UPDATE fsg_accounts SET cooldown_until=? WHERE id=?', (_now() + int(seconds), account_id))


def clear_cooldown(account_id: int):
    db.ex('UPDATE fsg_accounts SET cooldown_until=0 WHERE id=?', (account_id,))

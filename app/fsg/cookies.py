# -*- coding: utf-8 -*-
"""fsg 独立 Cookie 解析 —— 不依赖客户端主包。

支持 1.2.6 允许的全部格式:
  1. Cookie 头串: "a=b; c=d"(可带 "Cookie:" 前缀, 可多行)
  2. JSON object: {"sessionid":"..."}
  3. JSON array:  [{"name":"sessionid","value":"..."}]
  4. storage_state 片段: {"cookies":[...]}
"""
import json


def parse_cookie_payload(text: str):
    """粘贴内容 → cookie_map(name→value)。解析不出返回 None。"""
    s = (text or '').strip()
    if not s:
        return None

    def _pairs(items):
        out = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            n = str(it.get('name') or '').strip()
            v = it.get('value')
            if n and v not in (None, ''):
                out[n] = str(v)
        return out

    try:
        data = json.loads(s)
    except ValueError:
        data = None
    if isinstance(data, list):
        return _pairs(data) or None
    if isinstance(data, dict):
        if isinstance(data.get('cookies'), list):
            return _pairs(data['cookies']) or None
        if data and all(isinstance(v, (str, int, float)) for v in data.values()):
            return {str(k): str(v) for k, v in data.items() if v not in (None, '')}
        return None

    if s.lower().startswith('cookie:'):
        s = s[7:]
    out = {}
    for seg in s.replace('\r', '').replace('\n', '; ').split(';'):
        if '=' not in seg:
            continue
        n, _, v = seg.partition('=')
        n, v = n.strip(), v.strip()
        if n and v:
            out[n] = v
    return out or None


def cookie_header(cm: dict) -> str:
    """cookie_map → 标准 Cookie 头字符串。"""
    return '; '.join('%s=%s' % (k, v) for k, v in (cm or {}).items() if v)


def extract_cookie_value(cm: dict, name: str) -> str:
    return (cm or {}).get(name, '')


def has_session(cm: dict) -> bool:
    """至少有一个会话标识才算登录态。"""
    return any(cm.get(k) for k in ('sessionid', 'sessionid_ss', 'sid_tt', 'sid_guard',
                                   'uid_tt', 'uid_tt_ss'))


def csrf_token(cm: dict) -> str:
    return (cm or {}).get('passport_csrf_token', '')


def is_expired(cm: dict, now: int = None) -> bool:
    """sid_guard 里带过期时间戳(格式 sid|ts|...);过期返回 True。"""
    import time
    sg = (cm or {}).get('sid_guard') or ''
    if not sg:
        return False
    try:
        parts = sg.split('%7C')
        if len(parts) < 2:
            parts = sg.split('|')
        ts = int(parts[1])
    except Exception:
        return False
    return ts <= int(now or time.time())

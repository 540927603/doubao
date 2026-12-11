# -*- coding: utf-8 -*-
"""fsg 独立授权 —— 不依赖客户端主包的 ApiClient。

1.2.6 的 guard: 机器码 + 卡密 + heartbeat, 全部直连授权站点。
站点地址取自 paths.api_base()(FSG_API_BASE → fsg/site.json → 客户端根 site.json, 只读文件)。
"""
import hashlib
import json
import platform
import time
import uuid

import requests

from . import paths


class LicenseError(Exception):
    pass


def machine_code() -> str:
    """机器码(1.2.6 的 GetMachineCode / machine_code 字段)。

    优先取 Windows MachineGuid; 取不到用 hostname+uuid 兜底, 保证稳定且不泄露硬件细节。
    """
    if platform.system() == 'Windows':
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                  r'SOFTWARE\Microsoft\Cryptography')
            val, _ = winreg.QueryValueEx(key, 'MachineGuid')
            return hashlib.sha256(str(val).encode('utf-8')).hexdigest()[:32]
        except Exception:
            pass
    try:
        import subprocess
        out = subprocess.run(['wmic', 'csproduct', 'get', 'UUID', '/value'],
                             capture_output=True, timeout=10)
        raw = out.stdout.decode('utf-8', 'replace')
        for line in raw.split('\n'):
            if 'UUID' in line and '=' in line:
                v = line.split('=', 1)[1].strip()
                if v:
                    return hashlib.sha256(v.encode('utf-8')).hexdigest()[:32]
    except Exception:
        pass
    seed = '%s|%s' % (platform.node(), uuid.getnode())
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()[:32]


def _post(path: str, payload: dict, timeout: int = 30) -> dict:
    base = paths.api_base()
    if not base:
        raise LicenseError('未配置授权站点地址')
    url = base.rstrip('/') + path
    try:
        r = requests.post(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json'}, timeout=timeout)
    except Exception as e:
        raise LicenseError('授权响应无效: %s' % e)
    if r.status_code >= 400:
        raise LicenseError('授权响应无效: HTTP %d' % r.status_code)
    try:
        return r.json()
    except Exception as e:
        raise LicenseError('授权响应无效: %s' % e)


def verify_card(card_key: str) -> dict:
    """校验卡密。"""
    ck = (card_key or '').strip()
    if not ck:
        raise LicenseError('授权标识不匹配')
    payload = {'software': 'doubao-video', 'machine_code': machine_code(),
               'card_key': ck, 'timestamp': int(time.time()),
               'session_id': uuid.uuid4().hex, 'action': 'card'}
    data = _post('/api/license/verify', payload)
    if not data.get('ok') and data.get('code') not in (0, '0', None):
        raise LicenseError(data.get('msg') or '授权标识不匹配')
    return data


def heartbeat() -> dict:
    """心跳(1.2.6 的 guard heartbeat)。"""
    payload = {'software': 'doubao-video', 'machine_code': machine_code(),
               'timestamp': int(time.time()), 'action': 'heartbeat'}
    try:
        return _post('/api/license/heartbeat', payload)
    except LicenseError:
        return {'ok': False}

# -*- coding: utf-8 -*-
"""本地敏感数据加密(豆包账号 Cookie 等): Fernet, 密钥由设备指纹派生。

P2-4 引擎层使用; 加密粒度为"本机可解", 拷贝到其它机器无法还原。
"""
import base64
import hashlib

_SALT = b'doubaoclient.key.v1'

# 2026-11-29 性能: 派生密钥只需算一次。
# 原实现每次 encrypt/decrypt 都现场跑一遍 PBKDF2-HMAC-SHA256(10 万轮, 实测 ~64ms),
# 而账号列表在调度器(每秒)、UI 轮询(每 3 秒 ×2)、任务终态等热路径上被反复调用,
# 每次还要按账号数 N 倍放大 —— N=20 时单次列表 ≈ 1.3 秒 CPU, 直接把界面拖卡。
# device_id 在同一进程内恒定(见 machine.device_id), 派生结果也恒定, 缓存语义完全等价。
_fernet_cache = None


def _fernet():
    global _fernet_cache
    if _fernet_cache is None:
        from cryptography.fernet import Fernet
        from .machine import device_id
        key = hashlib.pbkdf2_hmac('sha256', device_id().encode(), _SALT, 100_000)
        _fernet_cache = Fernet(base64.urlsafe_b64encode(key))
    return _fernet_cache


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode('utf-8')).decode('ascii')


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode('ascii')).decode('utf-8')

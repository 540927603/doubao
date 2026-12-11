# -*- coding: utf-8 -*-
"""强制 IPv4 出口(2026-12-09 用户实测: 成片直链 ConnectTimeout)。

上游给的成片直链走 Cloudflare(rb-r2.coolhs.com / api.agnes-ai.cn), 这些域名
**同时有 AAAA 记录**。国内 IPv6 常常"半通"(能解析、连不上), urllib3 按
getaddrinfo 的顺序逐个试, 第一个 IPv6 地址白等满 connect timeout 才回落
IPv4 —— 表现为「上游已经出片了, 客户端却一直下载超时」。

服务端中转早就踩过同一个坑并绕开了(test11 ahapi.php / agnesapi.php 里
CURLOPT_IPRESOLVE=CURL_IPRESOLVE_V4, 注释写着"本机 IPv6 出口不通"),
客户端这边照做: 把 getaddrinfo 返回的 IPv6 结果剔掉(只有 IPv4 时才剔,
纯 IPv6 的域名不受影响)。

用法: import netfix; netfix.apply()   (进程内全局生效, 重复调用无副作用)
"""
import socket

_ORIG = None
_APPLIED = False


def _filtered_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    """只回 IPv4 结果(调用方没指定 family=AF_INET6 时)。"""
    global _ORIG
    try:
        res = _ORIG(host, port, family, type, proto, flags)
    except Exception:
        raise
    if family == socket.AF_UNSPEC:
        v4 = [r for r in res if r[0] == socket.AF_INET]
        if v4:
            return v4
    return res


def apply() -> bool:
    """打补丁(幂等)。返回是否成功。"""
    global _ORIG, _APPLIED
    if _APPLIED:
        return True
    try:
        _ORIG = socket.getaddrinfo
        socket.getaddrinfo = _filtered_getaddrinfo
        _APPLIED = True
        return True
    except Exception:
        _ORIG = None
        return False


def is_applied() -> bool:
    return _APPLIED

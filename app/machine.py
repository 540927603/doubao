# -*- coding: utf-8 -*-
"""设备指纹 device_id: 同一台 PC 恒定, 用于单 PC 互踢。

Windows: 优先注册表 MachineGuid, 兜底主板序列号/CPU ID;
其它平台: hostname + MAC。最终 sha256 取前 32 位 hex。
"""
import hashlib
import platform
import subprocess

from . import logcenter

_log = logcenter.log_fn('machine')
_source_logged = False
_device_id_cache = ''


def _log_source(source: str) -> None:
    """设备指纹来源只在进程内记一次: 身份变化是排障重点(单PC互踢/授权失效)。"""
    global _source_logged
    if not _source_logged:
        _source_logged = True
        _log('设备指纹来源: %s' % source)


def _win_machine_guid() -> str:
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography')
        val, _ = winreg.QueryValueEx(key, 'MachineGuid')
        winreg.CloseKey(key)
        return str(val)
    except Exception as e:
        _log('注册表 MachineGuid 读取失败, 降级 wmic: %s: %s'
             % (type(e).__name__, e), level='warning')
        return ''


def _win_board_cpu() -> str:
    parts = []
    for cmd in (
        ['wmic', 'baseboard', 'get', 'SerialNumber'],
        ['wmic', 'cpu', 'get', 'ProcessorId'],
    ):
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=8,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            txt = out.stdout.decode('gbk', 'ignore').strip()
            lines = [x.strip() for x in txt.splitlines() if x.strip()]
            if len(lines) >= 2:
                parts.append(lines[1])
            else:
                _log('wmic 无有效输出(%s), rc=%s'
                     % (' '.join(cmd[:2]), out.returncode), level='warning')
        except Exception as e:
            _log('wmic 执行失败(%s): %s: %s'
                 % (' '.join(cmd[:2]), type(e).__name__, e), level='warning')
    return '|'.join(parts)


def device_id() -> str:
    """设备指纹(同一台 PC 恒定)。

    2026-11-29 性能: 结果进程内缓存 —— 原实现每次调用都重读 Windows 注册表
    MachineGuid(读不到还要跑 wmic, 单次可达数百毫秒), 而加密派生密钥与
    单 PC 互踢校验都在热路径上反复调用它。指纹本来就是恒定的, 缓存语义等价。
    """
    global _device_id_cache
    if _device_id_cache:
        return _device_id_cache
    raw = ''
    source = ''
    if platform.system() == 'Windows':
        raw = _win_machine_guid()
        if raw:
            source = 'MachineGuid'
        else:
            raw = _win_board_cpu()
            if raw:
                source = '主板/CPU序列号(wmic)'
    if not raw:
        import uuid
        raw = f'{platform.node()}|{uuid.getnode()}'
        source = 'hostname+MAC(兜底)'
    _log_source(source)
    _device_id_cache = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]
    return _device_id_cache


def device_name() -> str:
    return platform.node() or '未知设备'

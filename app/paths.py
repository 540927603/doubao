# -*- coding: utf-8 -*-
"""客户端本地数据目录: %LOCALAPPDATA%\\doubaoClient (Linux 兜底 ~/.doubaoclient)。"""
import os
import re
import sys

# Windows 保留设备名: 这些名字(带不带扩展名都算)不能当文件名/目录名,
# open('C:\\x\\CON') 直接 OSError [Errno 22] Invalid argument —— 落盘/导出会莫名失败。
_WIN_RESERVED = (('CON', 'PRN', 'AUX', 'NUL')
                 + tuple('COM%d' % i for i in range(1, 10))
                 + tuple('LPT%d' % i for i in range(1, 10)))


def win_safe_name(name: str, default: str = '', max_len: int = 0,
                  replace_space: bool = False) -> str:
    """Windows 安全的文件名/目录名(2026-12-03)。

    ① 非法字符 \\ / : * ? " < > | → 下划线
    ② 保留设备名(CON/PRN/AUX/NUL/COM1-9/LPT1-9, **带扩展名也算**)→ 前缀 _
    ③ 尾部空格/点去掉(Windows 会静默去掉, 落盘后按原名找不回文件)
    ④ 空 → default
    replace_space=True 时空格也换成下划线(定妆照文件名那种要紧凑的场景)。
    """
    raw = str(name or '').strip()
    pat = r'[\\/:*?"<>|\r\n\s]+' if replace_space else r'[\\/:*?"<>|\r\n]+'
    s = re.sub(pat, '_', raw)
    s = s.rstrip(' .')                     # ③ 尾部点/空格
    stem = s.split('.', 1)[0].upper()
    if stem in _WIN_RESERVED:             # ②
        s = '_' + s
    if max_len > 0:
        s = s[:max_len]
    return s or default


def data_dir(sub: str = '') -> str:
    # DOUBAO_DATA_DIR: 便携模式/多实例测试时的数据目录覆盖
    override = os.environ.get('DOUBAO_DATA_DIR')
    if override:
        root = override
    elif sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser(r'~\AppData\Local')
        root = os.path.join(base, 'doubaoClient')
    else:
        root = os.path.expanduser('~/.doubaoclient')
    path = os.path.join(root, sub) if sub else root
    os.makedirs(path, exist_ok=True)
    return path


def session_file() -> str:
    return os.path.join(data_dir(), 'session.json')


def profiles_dir(account_key: str) -> str:
    return data_dir(os.path.join('profiles', account_key))


def downloads_dir() -> str:
    return data_dir('downloads')


def db_file() -> str:
    return os.path.join(data_dir(), 'data.db')

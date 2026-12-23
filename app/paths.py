# -*- coding: utf-8 -*-
"""客户端本地数据目录: %LOCALAPPDATA%\\doubaoClient (Linux 兜底 ~/.doubaoclient)。"""
import json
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


# ── 客户端本地设置(2026-12-23 第三十三批) ──
#   下载目录等"这台机器的偏好"存这里: 重开 EXE 还在, 不用每次重设。
_SETTINGS_FILE = 'client_settings.json'
_settings_cache = {'sig': None, 'data': {}}


def settings_file() -> str:
    return os.path.join(data_dir(), _SETTINGS_FILE)


def _load_settings() -> dict:
    """读本地设置(带 mtime 缓存 —— downloads_dir() 在热路径上被调很多次)。"""
    try:
        st = os.stat(settings_file())
        sig = (st.st_mtime_ns, st.st_size)
    except Exception:  # noqa: BLE001 没有就是没设过
        return {}
    if _settings_cache['sig'] == sig:
        return _settings_cache['data']
    try:
        with open(settings_file(), 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except Exception:  # noqa: BLE001 文件坏/读不了 → 当没设过
        data = {}
    _settings_cache['sig'] = sig
    _settings_cache['data'] = data
    return data


def _save_settings(data: dict) -> bool:
    try:
        with open(settings_file(), 'w', encoding='utf-8') as f:
            json.dump(data or {}, f, ensure_ascii=False, indent=2)
        _settings_cache['sig'] = None   # 让下一次读盘重新加载
        return True
    except Exception:  # noqa: BLE001
        return False


def default_downloads_dir() -> str:
    """默认下载目录(改之前的行为, 一个字没动)。"""
    return data_dir('downloads')


def get_download_dir() -> str:
    """客户自定义的下载目录(空串=没改过, 用默认)。"""
    return str(_load_settings().get('download_dir') or '').strip()


def set_download_dir(path: str) -> str:
    """设置下载目录; 传空串=恢复默认。返回生效后的路径。"""
    p = str(path or '').strip()
    if p:
        try:
            os.makedirs(p, exist_ok=True)
        except Exception:  # noqa: BLE001 建不了就用原样路径, 后面写文件会报错
            pass
    data = dict(_load_settings())
    if p:
        data['download_dir'] = p
    else:
        data.pop('download_dir', None)
    _save_settings(data)
    return downloads_dir()


def downloads_dir() -> str:
    """下载目录: 客户在「卡密」旁边改过就用客户的, 没改用默认。

    自定义目录被删了/换盘了 → 退回默认, 别让下载直接失败。
    """
    custom = str(_load_settings().get('download_dir') or '').strip()
    if custom and os.path.isdir(custom):
        return custom
    return default_downloads_dir()


def db_file() -> str:
    return os.path.join(data_dir(), 'data.db')

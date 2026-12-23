# -*- coding: utf-8 -*-
"""fsg 独立路径 —— 不依赖客户端主包的 paths。

独立数据根:
  Windows %LOCALAPPDATA%\\doubaoclient\\fsg
  Linux   ~/.doubaoclient/fsg
覆盖环境变量: FSG_DATA_DIR
"""
import os
import sys

ENV = 'FSG_DATA_DIR'
ROOT_NAME = 'fsg'


def data_dir(sub: str = '') -> str:
    override = os.environ.get(ENV)
    if override:
        root = override
    elif sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~\\AppData\\Local')
        root = os.path.join(base, 'doubaoclient', ROOT_NAME)
    else:
        root = os.path.join(os.path.expanduser('~'), '.doubaoclient', ROOT_NAME)
    path = os.path.join(root, sub) if sub else root
    os.makedirs(path, exist_ok=True)
    return path


def db_file() -> str:
    return os.path.join(data_dir(), 'fsg.db')


def profiles_dir(account_key: str) -> str:
    return data_dir(os.path.join('profiles', account_key))


def _client_download_dir() -> str:
    """读客户端主设置里的下载目录(2026-12-23 第三十三批)。

    fsg 模块刻意不依赖客户端主包的 paths(独立数据根), 所以这里直接读同一个
    设置文件。读不到/损坏 → 返回空串(用默认目录)。
    """
    try:
        import json
        p = os.path.join(os.path.dirname(os.path.abspath(data_dir())),
                         'client_settings.json')
        with open(p, 'r', encoding='utf-8') as f:
            d = json.load(f)
        v = str((d or {}).get('download_dir') or '').strip()
        if v and os.path.isdir(v):
            return v
    except Exception:   # noqa: BLE001 读不到就用默认
        pass
    return ''


def downloads_dir() -> str:
    """下载目录: 客户在「卡密」旁边改过就用客户的, 没改用默认。"""
    custom = _client_download_dir()
    if custom:
        return custom
    return data_dir('downloads')


def extract_dir() -> str:
    return data_dir('extract')


def logs_dir() -> str:
    return data_dir('logs')


def delivery_dir() -> str:
    return data_dir('delivery')


def cache_dir() -> str:
    return data_dir('cache')


def canvas_dir() -> str:
    return data_dir('canvas')


def site_json() -> str:
    return os.path.join(data_dir(), 'site.json')


def api_base() -> str:
    """授权/更新站点地址。

    独立优先: FSG_API_BASE 环境变量 → fsg/site.json → 客户端根 site.json(仅读文件, 不 import 老代码)。
    """
    env = os.environ.get('FSG_API_BASE')
    if env:
        return env.rstrip('/')
    p = site_json()
    if os.path.isfile(p):
        try:
            import json
            with open(p, 'r', encoding='utf-8') as f:
                d = json.load(f)
            if d.get('site_url'):
                return str(d['site_url']).rstrip('/')
        except Exception:
            pass
    # 仅读文件兜底(不引入老模块)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p2 = os.path.join(root, 'site.json')
    if os.path.isfile(p2):
        try:
            import json
            with open(p2, 'r', encoding='utf-8') as f:
                d = json.load(f)
            if d.get('site_url'):
                return str(d['site_url']).rstrip('/')
        except Exception:
            pass
    return ''

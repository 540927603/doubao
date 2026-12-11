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


def downloads_dir() -> str:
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

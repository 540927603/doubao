# -*- coding: utf-8 -*-
"""站点地址配置读取 —— 客户端站点地址的唯一来源。

site.json(client-src/ 根目录, PyInstaller 打包时进 exe) 是唯一真相:
迁移服务器 / 换域名只改它的 site_url 一处, 代码里不再出现写死的域名。

查找顺序(先命中先用):
  1. <exe 同级>/site.json   —— 便携模式: 放个文件就能切站, 不用重打包
  2. <sys._MEIPASS>/site.json —— 打包后的 exe(PyInstaller onedir 资源目录)
  3. <源码树>/site.json      —— 裸跑(python main.py)
"""
import json
import os
import sys

from . import logcenter

_log = logcenter.log_fn('sitecfg')
_result_logged = False

SITE_JSON = 'site.json'


def _candidate_paths():
    paths = []
    if getattr(sys, 'frozen', False):
        paths.append(os.path.join(os.path.dirname(sys.executable), SITE_JSON))
    meipass = getattr(sys, '_MEIPASS', '')
    if meipass:
        paths.append(os.path.join(meipass, SITE_JSON))
    # app/sitecfg.py 的上级即 client-src/ 根目录
    src_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths.append(os.path.join(src_root, SITE_JSON))
    return paths


def site_url():
    """站点对外地址; 读不到返回空串(调用方自行降级, 不抛异常)。"""
    global _result_logged
    for path in _candidate_paths():
        try:
            with open(path, encoding='utf-8') as fp:
                data = json.load(fp)
        except FileNotFoundError:
            continue
        except Exception as e:
            _log('site.json 存在但解析失败: %s: %s: %s'
                 % (path, type(e).__name__, e), level='warning')
            continue
        url = str((data or {}).get('site_url') or '').strip()
        if url:
            if not _result_logged:
                _result_logged = True
                _log('站点地址命中: %s -> %s' % (path, url))
            return url.rstrip('/')
        _log('site.json 缺少 site_url 字段: %s (keys=%s)'
             % (path, sorted((data or {}).keys())), level='warning')
    if not _result_logged:
        _result_logged = True
        _log('全部候选路径未命中 site_url, 客户端将回退默认接口地址: %s'
             % '; '.join(_candidate_paths()), level='error')
    return ''


def api_base():
    """接口基址 = 站点地址 + /api(与服务端 t15_site_url().'/api' 同一规则)。"""
    url = site_url()
    return (url + '/api') if url else ''

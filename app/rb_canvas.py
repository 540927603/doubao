# -*- coding: utf-8 -*-
"""RB国内版任务 · 导演台画布工作区(1:1 对齐「光影AI / LightShadow Director」的画布)。

工作区结构(与厂商同款, 只是云同步这层我们只落本机):
    {
      "revision": 1,
      "projects": [{
        "id": "p_xxx", "name": "未命名项目", "savedAt": "2026-12-14 12:00:00",
        "items":      [画布节点: 素材 / 分镜 / 示例],
        "groups":     [左侧导航栏的列表与分组],
        "assetLibrary": [素材库条目(本机文件)],
        "generationJobs": [生成过的任务],
        "viewport":   {"panX": 0, "panY": 0, "zoom": 1},
        "messages":   [智能导演的对话],
      }]
    }

落盘位置: 本机数据目录 rb_canvas.json(与账号池同一套加密/目录规则之外, 明文即可 ——
里面只有本机文件路径, 不含凭据)。
"""

import json
import os
import time

from . import paths

WS_FILE = 'rb_canvas.json'


def _path():
    return os.path.join(paths.data_dir(), WS_FILE)


def empty_workspace():
    """空工作区(第一次打开 / 项目全删了)。"""
    return {
        'revision': 1,
        'projects': [{
            'id': 'p_' + str(int(time.time() * 1000)),
            'name': '未命名项目',
            'savedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
            'items': [],
            'groups': [],
            'assetLibrary': [],
            'generationJobs': [],
            'viewport': {'panX': 0, 'panY': 0, 'zoom': 1},
            'messages': [],
        }],
    }


def _valid(data):
    if not isinstance(data, dict):
        return False
    projects = data.get('projects')
    if not isinstance(projects, list) or not projects:
        return False
    for project in projects:
        if not isinstance(project, dict) or not project.get('id'):
            return False
        if not isinstance(project.get('items'), list):
            return False
    return True


def load():
    """读本机工作区(坏了就回落到空工作区, 不能因为一个坏文件打不开客户端)。"""
    path = _path()
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if _valid(data):
            return data
    except (OSError, ValueError):
        pass
    return empty_workspace()


def save(workspace):
    """落盘(原子写: 先写 .tmp 再 replace, 半路断电不留半个文件)。"""
    if not _valid(workspace):
        raise ValueError('工作区结构不合法')
    path = _path()
    text = json.dumps(workspace, ensure_ascii=False, indent=1)
    # 原子写: 先写 .tmp 再 replace。2026-12-15 客户机上出现过
    # PermissionError: rb_canvas.json.tmp(同名 tmp 被占用/被杀软锁住) →
    # 换唯一 tmp 名; 还是不行就直接写目标文件(宁可少一次原子性, 也不能存不进去)。
    for suffix in ('.%d.tmp' % os.getpid(), '.%d.%d.tmp' % (os.getpid(), int(time.time() * 1000))):
        tmp = path + suffix
        try:
            with open(tmp, 'w', encoding='utf-8') as fh:
                fh.write(text)
            os.replace(tmp, path)
            return {'savedAt': time.strftime('%Y-%m-%d %H:%M:%S'), 'path': path}
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            last = e
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(text)
    return {'savedAt': time.strftime('%Y-%m-%d %H:%M:%S'), 'path': path,
            'warn': '原子写失败, 已直接写入: %s' % last}


def current(workspace):
    """当前项目(第一个; 只有一个项目时不做切换逻辑)。"""
    projects = (workspace or {}).get('projects') or []
    return projects[0] if projects else None


def new_id(prefix):
    """节点/分组 id。"""
    return '%s_%d' % (prefix or 'i', int(time.time() * 1000) % 100000000)

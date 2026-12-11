# -*- coding: utf-8 -*-
"""fsg 无限画布(本地侧) —— 1:1 复刻 1.2.6 的 canvas_workspace_windows / 无限画布子应用。

对应二进制:
  main.(*canvasWorkspace)  serveEmbedded / serveHTTP / apiURL / bootstrap / dispatch
  frontend/dist/canvas/    内嵌的 infinite-canvas 前端(第三方开源)
  本地 API: /api/run  /api/reference-match  /api/media/audio/x-wav  /api/short_videos
  本地端口: 127.0.0.1:17371 / :18888 / :23210 / :8188

画布文档用 canvas_workspace(id=1, revision, value) 存,revision 做乐观锁。
节点插件(index.json)与 MCP/Codex 面板属于内嵌前端能力,这里给出配置面。
"""
import json
import os
import time

from . import db

LOCAL_PORTS = (17371, 18888, 23210, 8188)
LOCAL_APIS = ('/api/run', '/api/reference-match', '/api/media/audio/x-wav', '/api/short_videos')
CANVAS_APP_DIR = 'canvas'


class CanvasLocalError(Exception):
    pass


def _now():
    return int(time.time())


# ── 画布文档(乐观锁) ──────────────────────────────────────────────────────
def get_workspace() -> dict:
    row = db.q1('SELECT * FROM fsg_canvas_workspace WHERE id=1')
    if not row:
        db.ex('INSERT OR IGNORE INTO fsg_canvas_workspace(id,revision,value) VALUES(1,0,?)',
              (json.dumps({'nodes': [], 'connections': []}, ensure_ascii=False),))
        row = db.q1('SELECT * FROM fsg_canvas_workspace WHERE id=1')
    d = dict(row)
    try:
        d['doc'] = json.loads(d.get('value') or '{}')
    except Exception:
        d['doc'] = {}
    return d


def save_workspace(doc: dict, expect_revision: int = -1) -> dict:
    """按 revision 乐观锁保存;版本不匹配 → 「项目已更新，请刷新后再添加场景变体」。"""
    cur = get_workspace()
    if expect_revision >= 0 and int(cur['revision']) != int(expect_revision):
        raise CanvasLocalError('项目已更新，请刷新后再添加场景变体')
    rev = int(cur['revision']) + 1
    db.ex('UPDATE fsg_canvas_workspace SET revision=?, value=? WHERE id=1',
          (rev, json.dumps(doc, ensure_ascii=False)))
    return {'revision': rev}


def clear_workspace() -> dict:
    return save_workspace({'nodes': [], 'connections': []})


# ── 节点 ───────────────────────────────────────────────────────────────────
NODE_TYPES = ('text', 'image', 'video', 'audio', 'config', 'group')


def list_nodes() -> list:
    return get_workspace()['doc'].get('nodes') or []


def upsert_node(node: dict) -> dict:
    node = node or {}
    nid = str(node.get('id') or '')
    if not nid:
        raise CanvasLocalError('节点缺少 id')
    doc = get_workspace()['doc']
    nodes = list(doc.get('nodes') or [])
    replaced = False
    for i, n in enumerate(nodes):
        if str(n.get('id')) == nid:
            nodes[i] = {**n, **node}
            replaced = True
            break
    if not replaced:
        nodes.append(node)
    doc['nodes'] = nodes
    return save_workspace(doc)


def remove_node(node_id: str) -> dict:
    doc = get_workspace()['doc']
    doc['nodes'] = [n for n in (doc.get('nodes') or []) if str(n.get('id')) != str(node_id)]
    doc['connections'] = [c for c in (doc.get('connections') or [])
                           if str(c.get('from')) != str(node_id) and str(c.get('to')) != str(node_id)]
    return save_workspace(doc)


def connect_nodes(from_id: str, to_id: str, kind: str = 'reference') -> dict:
    doc = get_workspace()['doc']
    conns = list(doc.get('connections') or [])
    conns.append({'from': from_id, 'to': to_id, 'kind': kind})
    doc['connections'] = conns
    return save_workspace(doc)


# ── 节点插件配置面(1.2.6 的 plugins/index.json + 本地 HTTP 服务) ─────────────
def plugin_dir() -> str:
    return os.path.join(os.path.expanduser('~'), '.doubaoclient', 'fsg', CANVAS_APP_DIR)


def plugin_config() -> dict:
    """本地画布的插件/服务配置(端口、插件清单、MCP 面板)。"""
    path = os.path.join(plugin_dir(), 'plugins', 'index.json')
    plugins = []
    if os.path.isfile(path):
        try:
            plugins = json.load(open(path, 'r', encoding='utf-8'))
        except Exception:
            plugins = []
    return {
        'dir': plugin_dir(),
        'ports': list(LOCAL_PORTS),
        'apis': list(LOCAL_APIS),
        'plugins': plugins,
        'installed': bool(plugins),
    }


def mcp_panel_config() -> dict:
    """MCP / Codex 本地 Agent 面板配置(1.2.6 的 agent 命名空间)。"""
    return {
        'command': 'npx -y @basketikun/canvas-agent@latest',
        'local_url': 'http://127.0.0.1:%d' % LOCAL_PORTS[0],
        'auto_discover': True,
        'skills': {'repo': [], 'user': [], 'system': [], 'admin': []},
    }

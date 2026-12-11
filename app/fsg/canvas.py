# -*- coding: utf-8 -*-
"""fsg 画布(即梦) —— 1:1 复刻 1.2.6 的 canvas_execute / canvas_video / canvas_page_submit。

对应二进制:
  0x14063cbe0  canvas_execute —— tool/exec 请求体字段全集
  0x140649420  canvas_page_submit —— 网页内读画布(doc/get)
  0x14062b720  canvas 启动参数 / 头部字段

端点(逐字):
  POST https://www.doubao.com/creativity/canvas_workspace/tool/exec
  GET/POST /creativity/canvas_workspace/doc/get | /doc/create | /doc/actions
  GET/POST /creativity/user_config/get | /set
  GET      /creativity/resource/get_without_watermark

头部/参数(逐字):
  pc_version=3.46.5 / doubao_pc_version / local_permissions / server_do_compare
  queue_submit_mode / conversation_mode / target_resolution
  技能: 视频_变清晰_workspace_version
  指纹: s_v_web_id=doubao_canvas
"""
import json
import time

import requests

from . import consts as C

# tool/exec 请求体字段(1.2.6 的 canvas_execute 全集)
EXEC_FIELDS = (
    'canvas_workspace_id', 'workspace_version', 'exec', 'execute_request',
    'callback_args', 'binding_item', 'biding_item', 'source_item_ids',
    'source_item_version', 'task_snapshot', 'task_status', 'request_id',
    'operation', 'conversation_id', 'trigger_scene', 'canvas_context',
    'infinite_canvas_video_post_process',
)
# 画布节点字段
NODE_FIELDS = ('items', 'frames', 'id', 'version', 'asset', 'status', 'gen_task_info')
# 视频节点能力
CANVAS_VIDEO_NODE = 'canvas-video'
TRANSFORM_FLIP_V = 'canvas-video:flip_vertical'
TRANSFORM_FLIP_H = 'canvas-video:flip_horizontal'

CANVAS_SKILL = '视频_变清晰_workspace_version'
CANVAS_PC_VERSION = '3.46.5'


class CanvasError(Exception):
    pass


def _headers(acct: dict) -> dict:
    fp = json.loads(acct.get('fingerprint') or '{}')
    h = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': fp.get('ua') or C.UA_CHROME,
        'Referer': C.ORIGIN + '/creativity/canvas_workspace',
        'Origin': C.ORIGIN,
        'Cookie': acct.get('cookie_header') or '',
        'pc_version': CANVAS_PC_VERSION,
        'doubao_pc_version': CANVAS_PC_VERSION,
        'local_permissions': '1',
        'server_do_compare': '1',
    }
    return h


def _post(path: str, acct: dict, payload: dict, timeout: int = 90,
          proxy: str = '') -> dict:
    url = path if path.startswith('http') else C.ORIGIN + path
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.post(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers=_headers(acct), timeout=timeout, proxies=proxies)
    except Exception as e:
        raise CanvasError('%s 请求失败: %s' % (path, e))
    if r.status_code >= 400:
        raise CanvasError('%s HTTP %d: %s' % (path, r.status_code, r.text[:200]))
    try:
        return r.json()
    except Exception as e:
        raise CanvasError('%s 返回解析失败: %s' % (path, e))


def _get(path: str, acct: dict, params: dict = None, timeout: int = 90,
         proxy: str = '') -> dict:
    url = path if path.startswith('http') else C.ORIGIN + path
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.get(url, params=params or {}, headers=_headers(acct),
                         timeout=timeout, proxies=proxies)
    except Exception as e:
        raise CanvasError('%s 请求失败: %s' % (path, e))
    if r.status_code >= 400:
        raise CanvasError('%s HTTP %d: %s' % (path, r.status_code, r.text[:200]))
    try:
        return r.json()
    except Exception as e:
        raise CanvasError('%s 返回解析失败: %s' % (path, e))


# ── 画布文档 ───────────────────────────────────────────────────────────────
def doc_get(acct: dict, workspace_id: str = '', proxy: str = '') -> dict:
    """读本任务画布(doc/get)。1.2.6: 网页读取本任务画布：%w"""
    payload = {'canvas_workspace_id': workspace_id} if workspace_id else {}
    return _post(C.URL_CANVAS_DOC_GET, acct, payload, proxy=proxy)


def doc_create(acct: dict, name: str = '', proxy: str = '') -> dict:
    payload = {'name': name} if name else {}
    return _post(C.URL_CANVAS_DOC_CREATE, acct, payload, proxy=proxy)


def doc_actions(acct: dict, workspace_id: str, actions, proxy: str = '') -> dict:
    payload = {'canvas_workspace_id': workspace_id, 'actions': actions}
    return _post(C.URL_CANVAS_DOC_ACTIONS, acct, payload, proxy=proxy)


def user_config_get(acct: dict, proxy: str = '') -> dict:
    return _post(C.URL_CANVAS_USERCFG_GET, acct, {}, proxy=proxy)


def user_config_set(acct: dict, cfg: dict, proxy: str = '') -> dict:
    return _post(C.URL_CANVAS_USERCFG_SET, acct, {'config': cfg}, proxy=proxy)


# ── 视频节点 ───────────────────────────────────────────────────────────────
def build_video_node(node_id: str, prompt: str, duration: int = 5, ratio: str = '9:16',
                     model: str = 'seedance_2.0_fast',
                     reference_items=(), version: int = 0,
                     transform: str = '') -> dict:
    """构造一个 canvas-video 节点。

    1.2.6 的节点字段: class_type / node_type / tool_name / parent_id / is_finish /
    async_job / sender_id / user_type / _meta / status_str / extra_params
    参考图通过 source_item_ids + source_item_version 绑定。
    """
    node = {
        'class_type': CANVAS_VIDEO_NODE,
        'node_type': 'video',
        'tool_name': CANVAS_SKILL,
        'parent_id': '',
        'is_finish': False,
        'async_job': False,
        'sender_id': '',
        'user_type': '',
        '_meta': {'title': '视频'},
        'status_str': '',
        'extra_params': {
            'prompt': prompt,
            'duration': int(duration),
            'ratio': ratio,
            'model': model,
        },
    }
    if reference_items:
        node['extra_params']['source_item_ids'] = [str(x) for x in reference_items]
        node['extra_params']['source_item_version'] = int(version)
    if transform:
        node['extra_params']['transform'] = transform
    node['id'] = node_id
    return node


def build_exec_request(workspace_id: str, workspace_version: int, nodes,
                        request_id: str = '', conversation_id: str = '',
                        prompt: str = '', mode: str = 'queue_submit_mode') -> dict:
    """tool/exec 请求体。

    1.2.6 的字段全集见 EXEC_FIELDS; 这里按 1.2.6 的形态拼:
      canvas_workspace_id / workspace_version / exec(=节点数组) / execute_request /
      binding_item / source_item_ids / source_item_version / task_snapshot / task_status /
      request_id / operation / conversation_id / trigger_scene / canvas_context
    """
    exec_ids = []
    for n in nodes:
        exec_ids.append(n.get('id') if isinstance(n, dict) else str(n))
    body = {
        'canvas_workspace_id': workspace_id,
        'workspace_version': int(workspace_version),
        'exec': nodes,
        'execute_request': {
            'mode': mode,
            'conversation_mode': 'conversation_mode',
            'queue_submit_mode': 'queue_submit_mode',
            'prompt': prompt,
        },
        'callback_args': {},
        'binding_item': {},
        'source_item_ids': [],
        'source_item_version': 0,
        'task_snapshot': {},
        'task_status': '',
        'request_id': request_id or ('fsg_canvas_%d' % int(time.time() * 1000)),
        'operation': 'canvas-video',
        'conversation_id': conversation_id,
        'trigger_scene': 'canvas',
        'canvas_context': {'workspace_version': int(workspace_version)},
    }
    return body


def exec_tool(acct: dict, body: dict, timeout: int = 120, proxy: str = '') -> dict:
    """POST tool/exec。失败文案与 1.2.6 一致。"""
    try:
        data = _post(C.URL_CANVAS_EXEC, acct, body, timeout=timeout, proxy=proxy)
    except CanvasError as e:
        raise CanvasError('画布执行失败: %s' % e)
    return data


def no_watermark_url(acct: dict, video_id: str, proxy: str = '') -> str:
    """官方无水印原片地址。"""
    data = _get(C.URL_CANVAS_NO_WATERMARK, acct,
                {'vid': video_id, 'aid': C.AID}, proxy=proxy)
    url = ''
    if isinstance(data, dict):
        d = data.get('data') if isinstance(data.get('data'), dict) else data
        for k in ('url', 'video_url', 'download_url', 'play_url'):
            if d.get(k):
                url = d[k]
                break
    return url


def verify_node_version(nodes, node_id: str, version: int) -> bool:
    """1.2.6: 画布节点版本无效：%w —— 节点版本对不上就不提交。"""
    for n in nodes or ():
        if not isinstance(n, dict):
            continue
        if str(n.get('id')) == str(node_id):
            return int(n.get('version') or 0) == int(version)
    return False

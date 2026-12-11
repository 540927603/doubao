# -*- coding: utf-8 -*-
"""fsg ComfyUI 客户端 —— 1:1 复刻 1.2.6 的 comfyui 包。

对应二进制:
  doubao-video/internal/comfyui/{client,jobs,progress,storage,wan22,h3,h3_plan,h3_prompt,
                               h3_media,h3_rewrite,h3_nonverbal,h3_validation_details,
                               h3_local_rewrite,script_chat,enhance,connection_retry}
  main.comfy_video.go / comfy_video_batch / comfy_video_cloud / comfy_video_enhance_windows /
       comfy_video_h3 / comfy_video_media / comfy_video_parameters / comfy_video_plan /
       comfy_video_progress / comfy_video_proxy / comfy_video_reference_media_windows /
       comfy_video_rewrite / comfy_video_storage

1:1 端点(ComfyUI 标准 API):
  POST {base}/prompt      提交
  GET  {base}/history/{prompt_id}   查询
  POST {base}/interrupt   取消
  GET  {base}/view?filename=&subfolder=&type=   取产物

1:1 配置: settings['comfy_video_config'] = {baseURL, apiKey, execution_json, video_platform}

1:1 校验文案:
  请填写有效的 ComfyUI HTTP 或 HTTPS 服务地址
  请导入 ComfyUI API 格式工作流
  ComfyUI 缺少节点 %s / ComfyUI 缺少模型 %s
  ComfyUI 队列任务编号无效 / 取消排队任务返回 HTTP %d / ComfyUI 查询返回 HTTP %d

1:1 H3 模型(文件名逐字):
  minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors
  minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors
  minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors
"""
import json
import re
import time
import uuid

import requests

from . import consts as C
from . import consts_126b as B
from . import consts_126c as C126
from . import db

CFG_KEY = 'comfy_video_config'

# H3 预设(1.2.6 的 comfy_video_plan)
H3_MODELS = {
    'fl2v_4step': 'minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors',
    'fl2v_8step': 'minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors',
    'ref2v_8step': 'minimax_h3_ref2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors',
}
# 工作流必须存在的节点(1.2.6 的 check_workflow)
REQUIRED_NODES = ('UNETLoader', 'CLIPLoader', 'VAELoader', 'KSampler', 'VAEDecode')
REQUIRED_MODELS = ('minimax_h3',)


class ComfyError(Exception):
    pass


# ── 配置 ───────────────────────────────────────────────────────────────────
def get_config() -> dict:
    raw = db.setting(CFG_KEY, '')
    cfg = {'baseURL': '', 'apiKey': '', 'execution_json': '', 'video_platform': 'comfyui'}
    if raw:
        try:
            cfg.update(json.loads(raw))
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> dict:
    cur = get_config()
    cur.update(cfg or {})
    db.set_setting(CFG_KEY, json.dumps(cur, ensure_ascii=False))
    return cur


def check_service(cfg=None) -> dict:
    """CheckComfyVideoService —— 探测服务地址。"""
    cfg = cfg or get_config()
    base = (cfg.get('baseURL') or '').strip()
    if not base.startswith(('http://', 'https://')):
        raise ComfyError('请填写有效的 ComfyUI HTTP 或 HTTPS 服务地址')
    try:
        r = requests.get(base.rstrip('/') + '/system_stats', timeout=15,
                         headers=_headers(cfg))
    except Exception as e:
        raise ComfyError('ComfyUI 服务不可用: %s' % e)
    if r.status_code >= 400:
        raise ComfyError('ComfyUI 查询返回 HTTP %d' % r.status_code)
    try:
        return {'ok': True, 'stats': r.json()}
    except Exception:
        return {'ok': True, 'stats': {}}


def _headers(cfg) -> dict:
    h = {'Content-Type': 'application/json'}
    if (cfg or {}).get('apiKey'):
        h['Authorization'] = 'Bearer %s' % cfg['apiKey']
    return h


# ── 工作流 ─────────────────────────────────────────────────────────────────
def read_workflow(path: str) -> dict:
    """读 ComfyUI API 格式工作流(JSON)。"""
    if not path or not path.endswith('.json'):
        raise ComfyError('请导入 ComfyUI API 格式工作流')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        raise ComfyError('请导入 ComfyUI API 格式工作流: %s' % e)
    if not isinstance(data, dict):
        raise ComfyError('请导入 ComfyUI API 格式工作流')
    return data


def check_workflow(graph: dict) -> dict:
    """1.2.6: ComfyUI 缺少节点 %s / ComfyUI 缺少模型 %s"""
    nodes = set()
    models = []
    if isinstance(graph, dict):
        for nid, n in graph.items():
            if not isinstance(n, dict):
                continue
            ct = n.get('class_type')
            if ct:
                nodes.add(ct)
            for v in (n.get('inputs') or {}).values():
                if isinstance(v, str) and v.endswith('.safetensors'):
                    models.append(v)
    miss_node = next((x for x in REQUIRED_NODES if x not in nodes), '')
    miss_model = ''
    if not any('minimax_h3' in m for m in models):
        miss_model = B.EN_H3_MODEL
    return {'ok': not miss_node and not miss_model,
            'missing_nodes': [miss_node] if miss_node else [],
            'missing_models': [miss_model] if miss_model else [],
            'nodes': sorted(nodes),
            'message': ('ComfyUI 缺少节点 %s' % miss_node if miss_node else
                        ('ComfyUI 缺少模型 %s' % miss_model if miss_model else ''))}


def prepare_graph(cfg=None, overrides=None) -> dict:
    """prepareComfyVideoGraph —— 由配置里的 execution_json 生成提交图。"""
    cfg = cfg or get_config()
    raw = cfg.get('execution_json') or ''
    if not raw:
        raise ComfyError('请导入 ComfyUI API 格式工作流')
    try:
        graph = json.loads(raw) if isinstance(raw, str) else dict(raw)
    except Exception as e:
        raise ComfyError('请导入 ComfyUI API 格式工作流: %s' % e)
    chk = check_workflow(graph)
    if not chk['ok']:
        raise ComfyError(chk['message'])
    if overrides:
        patched = patch_graph(graph, **overrides)
        return patched['graph']
    return graph


def prepare_h3_prompt(script_text: str, base_url: str = '', api_key: str = '',
                      model: str = '', timeout: int = 240) -> dict:
    """prepareComfyH3Prompt —— 用文字模型把中文剧本转成 H3 六字段 JSON。"""
    from . import llm as LLM
    return LLM.rewrite_to_h3(base_url, api_key, script_text, model=model, timeout=timeout)


def freeze_h3_reference_media(prompt: str, refs=()) -> dict:
    """freezeH3ReferenceMedia —— 冻结参考媒体(先取 uri, 提交时不再变)。"""
    items = []
    for i, r in enumerate(refs or (), 1):
        items.append({'no': i, 'id': str(r.get('id') or ''),
                      'uri': r.get('uri') or '', 'path': r.get('path') or '',
                      'name': r.get('name') or ''})
    return {'prompt': prompt, 'references': items, 'frozen_at': int(time.time())}


def normalize_h3_reference(refs=()) -> list:
    """normalizeH3Reference —— 归一化 H3 参考(按图号排序, 去空)。"""
    out = []
    for i, r in enumerate(refs or (), 1):
        uri = r.get('uri') or ''
        if not uri:
            continue
        out.append({'no': i, 'id': str(r.get('id') or ''), 'uri': uri,
                     'name': r.get('name') or ''})
    return out


# ── 提交 / 查询 / 取消 ─────────────────────────────────────────────────────
def submit(graph: dict, cfg=None) -> dict:
    """prepareComfyVideoSubmission / submit —— POST {base}/prompt"""
    cfg = cfg or get_config()
    base = (cfg.get('baseURL') or '').strip().rstrip('/')
    if not base.startswith(('http://', 'https://')):
        raise ComfyError('请填写有效的 ComfyUI HTTP 或 HTTPS 服务地址')
    payload = {'prompt': graph, 'client_id': uuid.uuid4().hex}
    try:
        r = requests.post(base + '/prompt', data=json.dumps(payload).encode('utf-8'),
                          headers=_headers(cfg), timeout=60)
    except Exception as e:
        raise ComfyError('ComfyUI 提交失败: %s' % e)
    if r.status_code >= 400:
        raise ComfyError('ComfyUI 提交返回 HTTP %d: %s' % (r.status_code, r.text[:200]))
    try:
        d = r.json()
    except Exception as e:
        raise ComfyError('parse response failed: %s' % e)
    pid = d.get('prompt_id') or ''
    if not pid:
        raise ComfyError('ComfyUI 队列任务编号无效')
    return {'prompt_id': pid, 'number': d.get('number'), 'node_errors': d.get('node_errors')}


def history(prompt_id: str, cfg=None) -> dict:
    """GET {base}/history/{prompt_id} —— 查询结果。"""
    cfg = cfg or get_config()
    base = (cfg.get('baseURL') or '').strip().rstrip('/')
    try:
        r = requests.get('%s/history/%s' % (base, prompt_id), headers=_headers(cfg), timeout=30)
    except Exception as e:
        raise ComfyError('ComfyUI 查询失败: %s' % e)
    if r.status_code >= 400:
        raise ComfyError('ComfyUI 查询返回 HTTP %d' % r.status_code)
    try:
        return r.json()
    except Exception as e:
        raise ComfyError('parse response failed: %s' % e)


def cancel(prompt_id: str, cfg=None) -> dict:
    """取消排队任务。"""
    cfg = cfg or get_config()
    base = (cfg.get('baseURL') or '').strip().rstrip('/')
    try:
        r = requests.post(base + '/interrupt', headers=_headers(cfg), timeout=15)
    except Exception as e:
        raise ComfyError('取消排队任务返回 HTTP 0: %s' % e)
    if r.status_code >= 400:
        raise ComfyError('取消排队任务返回 HTTP %d' % r.status_code)
    return {'cancelled': True, 'prompt_id': prompt_id}


def media_url(filename: str, subfolder: str = '', type_: str = 'output',
              cfg=None) -> str:
    """取产物 URL。"""
    cfg = cfg or get_config()
    base = (cfg.get('baseURL') or '').strip().rstrip('/')
    return '%s/view?filename=%s&subfolder=%s&type=%s' % (
        base, filename, subfolder, type_)


def collect_outputs(hist: dict) -> list:
    """从 history 里抽产物(视频优先)。"""
    out = []
    for pid, h in (hist or {}).items():
        for node, res in (h.get('outputs') or {}).items():
            for f in (res.get('videos') or []) + (res.get('images') or []) + \
                     (res.get('gifs') or []) + (res.get('audio') or []):
                out.append({'prompt_id': pid, 'node': node,
                            'filename': f.get('filename'), 'subfolder': f.get('subfolder', ''),
                            'type': f.get('type', 'output')})
    return out


def inspect_result(prompt_id: str, cfg=None) -> dict:
    """inspectComfyH3Result —— 检查结果(节点/模型/产物)。"""
    h = history(prompt_id, cfg)
    outs = collect_outputs(h)
    st = ''
    for pid, hh in (h or {}).items():
        st = hh.get('status', {}).get('status_str', '') or ''
    return {'prompt_id': prompt_id, 'status': st, 'outputs': outs,
            'ok': bool(outs) and st in ('success', 'completed')}


def decorate_progress(prompt_id: str, cfg=None) -> dict:
    """decorateComfyVideoProgress / followComfyVideoProgress —— 进度。"""
    try:
        h = history(prompt_id, cfg)
    except ComfyError:
        return {'prompt_id': prompt_id, 'status': 'unknown', 'percent': 0}
    outs = collect_outputs(h)
    st = ''
    for pid, hh in (h or {}).items():
        st = hh.get('status', {}).get('status_str', '') or ''
    pct = 100 if outs else (60 if st == 'running' else 0)
    return {'prompt_id': prompt_id, 'status': st or 'queued', 'percent': pct,
            'outputs': outs}


def create_enhance_task(task_id: int, source_path: str, cfg=None) -> dict:
    """createComfyEnhanceTask —— 建画布增强(高清)任务。"""
    db.ex('INSERT INTO fsg_canvas_runs(id,node_id,platform,request_json,task_id,state,message,created) '
          'VALUES(?,?,?,?,?,?,?,?)',
          ('cv_enh_%d' % task_id, 'canvas-video', 'comfyui',
           json.dumps({'source': source_path}, ensure_ascii=False), task_id, 'preparing', '', int(time.time())))
    return {'task_id': task_id, 'run_id': 'cv_enh_%d' % task_id}


# ══════════════════════════════════════════════════════════════════════════
# prepareComfyVideoGraph —— 导入用户工作流 + 按输入槽位打补丁
# 槽位名(1.2.6 二进制里的节点输入表, 逐字):
#   UNETLoader{unet_name,weight_dtype}  CLIPLoader{clip_name,type,device}
#   VAELoader{vae_name}  CLIPTextEncode{text,clip}  KSamplerSelect{sampler_name}
#   BasicScheduler{model,scheduler,steps,denoise}  RandomNoise{noise_seed}
#   BasicGuider{model}  SamplerCustomAdvanced{noise,guider,sampler,sigmas,latent_image}
#   VAEDecode{samples,vae}  CreateVideo{images,fps,audio}  SaveVideo{...}
#   H3 专有: ref_image_size / protected_slot / nonverbal_only / first_frame /
#             last_frame / strength_model / min_tokens / shift_video / shift_audio /
#             lora_name / turbo_lora / model_name
# ══════════════════════════════════════════════════════════════════════════
RATIO_SIZE = {'9:16': (768, 1344), '16:9': (1344, 768), '1:1': (960, 960),
              '4:3': (1024, 768), '3:4': (768, 1024), '21:9': (1536, 640)}


def _set_input(graph, node_id, key, value):
    n = graph.get(node_id)
    if not isinstance(n, dict):
        return False
    ins = n.setdefault('inputs', {})
    if key not in ins and not any(key == k for k in ins):
        # 槽位不存在则不凭空造(1.2.6 是改已有槽位)
        return False
    for k in list(ins):
        if k == key:
            ins[k] = value
            return True
    return False


def _find_node(graph, class_type):
    for nid, n in graph.items():
        if isinstance(n, dict) and n.get('class_type') == class_type:
            return nid
    return ''


def patch_graph(graph: dict, prompt: str = '', model: str = '', ratio: str = '9:16',
                duration: int = 5, refs=(), seed: int = 0, steps: int = 0,
                denoise: float = 1.0, sampler: str = '', scheduler: str = '',
                width: int = 0, height: int = 0, ref_image_size: str = '',
                protected_slot: int = 0, nonverbal_only: int = 0,
                first_frame: str = '', last_frame: str = '',
                shift_video: float = 0.0, shift_audio: float = 0.0,
                min_tokens: int = 0, lora: str = '', fps: int = 24) -> dict:
    """按槽位打补丁,返回打过的槽位清单(便于自检/排查)。"""
    g = json.loads(json.dumps(graph, ensure_ascii=False))
    w, h = RATIO_SIZE.get(ratio, RATIO_SIZE['9:16'])
    if width:
        w = width
    if height:
        h = height
    touched = []

    def put(node_id, key, val):
        if _set_input(g, node_id, key, val):
            touched.append('%s.%s' % (node_id, key))

    if model:
        for nid in [x for x, n in g.items()
                    if isinstance(n, dict) and n.get('class_type') == 'UNETLoader']:
            put(nid, 'unet_name', model)
        if lora:
            for nid in [x for x, n in g.items()
                        if isinstance(n, dict) and n.get('class_type') == 'UNETLoader']:
                put(nid, 'lora_name', lora)
    for nid, n in g.items():
        if not isinstance(n, dict):
            continue
        ct = n.get('class_type')
        if ct == 'CLIPTextEncode':
            put(nid, 'text', prompt or '')
        elif ct == 'BasicScheduler':
            if scheduler:
                put(nid, 'scheduler', scheduler)
            if steps:
                put(nid, 'steps', steps)
            if denoise:
                put(nid, 'denoise', denoise)
        elif ct == 'RandomNoise':
            put(nid, 'noise_seed', seed or int(time.time()))
        elif ct == 'KSamplerSelect' and sampler:
            put(nid, 'sampler_name', sampler)
        elif ct == 'CreateVideo':
            put(nid, 'fps', fps)
        elif ct in ('SaveVideo', 'VHS_VideoCombine'):
            put(nid, 'filename_prefix', 'fsg_video')
        elif ct in ('LoadImage', 'LoadAudio'):
            if ct == 'LoadImage':
                put(nid, 'image', first_frame or '')
    # 参考图: 依次灌进 LoadImage 节点
    loads = [x for x, n in g.items()
             if isinstance(n, dict) and n.get('class_type') == 'LoadImage']
    for i, r in enumerate(refs or ()):
        if i >= len(loads):
            break
        put(loads[i], 'image', r.get('path') or r.get('uri') or '')
    # H3 专有槽位
    if ref_image_size:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') in ('LoadImage', 'ImageScale'):
                put(nid, 'ref_image_size', ref_image_size)
    if protected_slot:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'LoadImage':
                put(nid, 'protected_slot', protected_slot)
    if nonverbal_only:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'CLIPTextEncode':
                put(nid, 'nonverbal_only', nonverbal_only)
    if min_tokens:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'CLIPTextEncode':
                put(nid, 'min_tokens', min_tokens)
    if last_frame:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'LoadImage':
                put(nid, 'last_frame', last_frame)
    if first_frame:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'LoadImage':
                put(nid, 'first_frame', first_frame)
    if shift_video:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'CreateVideo':
                put(nid, 'shift_video', shift_video)
    if shift_audio:
        for nid, n in g.items():
            if isinstance(n, dict) and n.get('class_type') == 'CreateVideo':
                put(nid, 'shift_audio', shift_audio)
    # 尺寸/时长
    for nid, n in g.items():
        if not isinstance(n, dict):
            continue
        ct = n.get('class_type')
        if ct in ('EmptyLatentImage', 'EmptyHunyuanLatentVideo', 'EmptyLatentVideo'):
            put(nid, 'width', w)
            put(nid, 'height', h)
            put(nid, 'length', int(duration))
    return {'graph': g, 'touched': touched, 'width': w, 'height': h,
            'length': int(duration)}

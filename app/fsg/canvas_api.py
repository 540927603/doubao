# -*- coding: utf-8 -*-
"""fsg 无限画布 · 本地 API —— 内嵌 infinite-canvas 前端(ui/canvas/assets)要的那 11 个路由。

前端是 1.2.6 的原版 infinite-canvas(第三方开源), 它**只**认这 11 个端点, 少一个就白屏:

    GET  /api/bootstrap              → {accounts, comfy, prototype, version, build}
    GET  /api/runs                   → [run]
    POST /api/runs                   → 提交生成 → {id, provider, model}
    GET  /api/run-request?id=        → 生成配方(恢复「原生成记录」用)
    GET  /api/run-details?id=&after= → {logs:[{id,...}], rescueAttempts}
    GET  /api/workspace              → {revision, value}
    PUT  /api/workspace              → {revision}
    POST /api/stop                   → 停本次生成
    POST /api/check                  → {message}
    POST /api/enhance                → 排队高清增强
    POST /api/reference-match        → {pending, issues, references, draft}
    POST /api/recover|/verify|/resume→ {message}
    POST /api/assets                 → 存参考素材 → {id}
    GET  /api/assets/<id>            → 素材原文件

错误一律 {"error": "<中文文案>"} + HTTP 状态码 —— 前端直接 `new Error(o.error)`,
error 要是对象就会变成 "[object Object]"。

前端契约从 ui/canvas/assets/index-18af09b010a6.js 里逐条抠出来的:
  ga(path, opt) → fetch(apiBase + path, {headers:{'X-Canvas-Session':...}}) → r.json()
  前端 apiBase = <meta name="canvas-api-base"> || '/api' —— 本地服务同源, 走 /api。
"""
import json
import os
import re
import time
import uuid

from . import db

API = '/api'
ASSET_DIR = 'canvas_assets'

# fsg 任务状态 → 前端 run.state
#   前端只认: submitting/running/waiting_account/saving/completed/failed/result_error/uncertain
STATE_BY_TASK_STATUS = {
    0: 'submitting',     # 待提交
    1: 'submitting',     # 提交中
    4: 'uncertain',      # 待确认(回执没认出来 → 原任务保留, 不重发)
    5: 'running',        # 运行中
    6: 'waiting_account',  # 待验证(要人工过验证码 → 等账号)
    2: 'completed',
    3: 'failed',
}
STAGE_TEXT = {
    'submitting': '正在提交生成请求',
    'await_result': '已提交, 等待结果',
    'result_ready': '结果已就绪',
    'downloading': '正在下载结果',
    'download_failed': '结果下载失败',
    'await_verification': '等待人工验证',
    'canvas_reserved': '画布额度已预留',
    'canvas_upscaling_wait': '等待增强',
    'canvas_local_upscaling': '正在本地增强',
}
# 前端只认这几个 state, 其余(comfy 的 bound/preparing 等)折算过去
KNOWN_STATES = ('submitting', 'running', 'waiting_account', 'saving',
                'completed', 'failed', 'result_error', 'uncertain')


class CanvasApiError(Exception):
    """业务错误 —— 带 HTTP 状态码, 由 canvas_server 转成 {"error": msg}。"""

    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.msg = str(msg)
        self.code = int(code)


def _now() -> int:
    return int(time.time())


def _i(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _j(v, default=None):
    if isinstance(v, (dict, list)):
        return v
    try:
        out = json.loads(v or '')
    except Exception:
        return default if default is not None else {}
    return out


def _row(r):
    """db.q 返回的是 sqlite3.Row, 一律转成 dict 再用。"""
    return dict(r) if r is not None else {}


# ══════════════════════════════════════════════════════════════════════════
# /bootstrap —— 账号 + ComfyUI 连接设置
# ══════════════════════════════════════════════════════════════════════════
def bootstrap_info() -> dict:
    from . import account as A
    from . import comfy as CF
    accounts = []
    for a in A.list_accounts():
        accounts.append({
            'id': _i(a.get('id')),
            'platformId': _i(a.get('platform_id'), 1),
            'name': a.get('nickname') or ('账号#%d' % _i(a.get('id'))),
            'ready': _i(a.get('status')) == 1,
        })
    cfg = CF.get_config()
    return {
        'accounts': accounts,
        'comfy': {
            'baseUrl': cfg.get('baseURL') or '',
            'mode': cfg.get('mode') or 'standard',
            'preset': cfg.get('preset') or 'minimax-h3',
            'inputMode': cfg.get('inputMode') or 'auto',
            'durationMode': cfg.get('durationMode') or 'script',
            'resolution': cfg.get('resolution') or '768p',
        },
        'prototype': False,
        'version': '1.2.6',
        'build': '2026112645',
    }


# ══════════════════════════════════════════════════════════════════════════
# /runs —— 画布上的生成任务
# ══════════════════════════════════════════════════════════════════════════
def _run_view(r: dict) -> dict:
    """fsg_tasks 一行 → 前端 run 对象。

    前端读: id/taskId/state/kind/platform/nodeId/created/message/url/images/task.*
    """
    req = _j(r.get('request_json'), {})
    kind = req.get('kind') or ('image' if r.get('task_type') == 'image' else 'video')
    own = r.get('state') or ''
    state = own
    t_status = r.get('t_status')
    if t_status is not None:
        mapped = STATE_BY_TASK_STATUS.get(_i(t_status, -1), '')
        # run 自己管状态的(comfy 通道)不被 task 状态覆盖
        if mapped and own not in ('running', 'completed', 'failed'):
            state = mapped
    if state not in KNOWN_STATES:
        state = 'submitting' if state == 'preparing' else 'running'
    view = {
        'id': r.get('id') or '',
        'nodeId': r.get('node_id') or '',
        'platform': r.get('platform') or 'doubao',
        'kind': kind,
        'taskId': _i(r.get('task_id')),
        'state': state or 'submitting',
        'created': _i(r.get('created')) or _i(r.get('created_at')),
        'message': r.get('message') or '',
    }
    task = {}
    stage = r.get('stage') or ''
    if stage:
        task['stage'] = STAGE_TEXT.get(stage, stage)
    acct_name = r.get('acct_nickname')
    if acct_name:
        task['accountName'] = acct_name
    if r.get('updated_at'):
        task['lastCheckedAt'] = _i(r.get('updated_at'))
    if task:
        view['task'] = task
    if state == 'completed':
        url = r.get('video_url') or r.get('download_path') or ''
        if url:
            view['url'] = url
        imgs = _j(r.get('image_urls'), [])
        if kind == 'image' and imgs:
            view['images'] = [_image_view(u, i) for i, u in enumerate(imgs)]
    elif state == 'failed' and r.get('error_msg'):
        view['message'] = r.get('error_msg')
    return view


def _image_view(url: str, idx: int) -> dict:
    return {'url': url, 'width': 0, 'height': 0, 'bytes': 0,
            'mimeType': 'image/jpeg', 'index': idx}


def list_runs() -> list:
    rows = db.q(
        'SELECT r.*, t.status AS t_status, t.video_url, t.image_urls, t.error_msg, '
        '       t.task_type, t.created_at, t.conversation_id, t.question_id, '
        '       rec.stage AS stage, rec.updated_at AS updated_at, '
        '       a.nickname AS acct_nickname '
        'FROM fsg_canvas_runs r '
        'LEFT JOIN fsg_tasks t ON t.id = r.task_id '
        'LEFT JOIN fsg_task_recovery rec ON rec.task_id = r.task_id '
        'LEFT JOIN fsg_accounts a ON a.id = t.account_id '
        'ORDER BY r.created DESC LIMIT 200')
    out = []
    for r in rows:
        d = _row(r)
        if not (d.get('id') or '').strip():
            continue          # 没有 id 的脏行(旧测试残留)别喂给前端
        out.append(_run_view(d))
    return out


def _run_row(run_id: str):
    return _row(db.q1('SELECT * FROM fsg_canvas_runs WHERE id=?', (run_id,)))


def run_request(run_id: str) -> dict:
    """生成配方 —— 前端用它「恢复原生成记录」(把结果再生成一次)。"""
    r = _run_row(run_id)
    if not r:
        raise CanvasApiError('没有这条生成记录', 404)
    req = _j(r.get('request_json'), {})
    out = {
        'prompt': req.get('prompt') or '',
        'kind': req.get('kind') or 'video',
        'platform': r.get('platform') or 'doubao',
        'ratio': req.get('ratio') or '16:9',
        'duration': _i(req.get('duration'), 5),
        'mode': req.get('mode') or '',
        'accountId': _i(req.get('accountId')),
        'assets': list(req.get('assets') or []),
        'videos': list(req.get('videos') or []),
        'audios': list(req.get('audios') or []),
        'voiceIds': list(req.get('voiceIds') or []),
        'model': req.get('model') or '',
        'canvasQuality': req.get('canvasQuality') or '',
        'canvasNoWatermark': bool(req.get('canvasNoWatermark')),
        'comfyUrl': req.get('comfyUrl') or '',
        'comfyPreset': req.get('comfyPreset') or '',
        'h3InputMode': req.get('h3InputMode') or '',
        'h3Resolution': req.get('h3Resolution') or '',
        'durationMode': req.get('durationMode') or '',
    }
    # 已生成完的, 带上原参考素材(前端要拿到 asset id 才能还原节点)
    task = _row(db.q1('SELECT video_url, image_urls FROM fsg_tasks WHERE id=?',
                      (_i(r.get('task_id')),))) if r.get('task_id') else None
    if task and (task['video_url'] or task['image_urls']):
        out['resultUrl'] = task['video_url'] or ''
    return out


def run_details(run_id: str, after: int = 0) -> dict:
    r = _run_row(run_id)
    if not r:
        raise CanvasApiError('没有这条生成记录', 404)
    tid = _i(r.get('task_id'))
    logs = []
    if tid:
        rows = db.q('SELECT id, level, message, created_at FROM fsg_task_logs '
                    'WHERE task_id=? AND id>? ORDER BY id ASC LIMIT 200', (tid, _i(after)))
        for x in rows:
            logs.append({'id': _i(x['id']), 'level': x['level'],
                         'message': x['message'], 'createdAt': _i(x['created_at'])})
    from . import recovery as R
    attempts = 0
    if tid:
        try:
            attempts = _i(R.rescue_count(tid))
        except Exception:
            attempts = 0
    return {'logs': logs, 'rescueAttempts': attempts}


# 前端(画布)用的是显示名, fsg/豆包用的是模型 id
VIDEO_MODEL_IDS = {
    'Seedance 2.0 Fast': 'seedance_2.0_fast',
    'Seedance 2.0 Mini': 'seedance_2.0_mini',
    'seedance_2.0_fast': 'seedance_2.0_fast',
    'seedance_2.0_mini': 'seedance_2.0_mini',
}
IMAGE_MODELS = ('doubao-seedream-4-0', 'doubao-seedream-5-0')


def _video_model(name: str) -> str:
    return VIDEO_MODEL_IDS.get(str(name or '').strip(), 'seedance_2.0_fast')


def _pick_account_id(account_id: int) -> int:
    """accountId=0 = 画布上的「自动选择可用账号」—— 派活规则跟 1.2.6 一样(额度多的优先)。"""
    if account_id > 0:
        return account_id
    from . import account as A
    acc = A.pick_account()
    if not acc:
        raise CanvasApiError('没有可用的豆包账号,请先在「账号管理」里导入并启用', 400)
    return _i(acc.get('id'))


def submit_run(body: dict) -> dict:
    """提交一次生成。前端 POST /runs 之后靠轮询 GET /runs 看结果。"""
    from . import api
    kind = str(body.get('kind') or 'video')
    if kind == 'audio':
        raise CanvasApiError('画布暂不支持直接生成音频', 400)
    platform = str(body.get('platform') or 'doubao')
    run_id = str(body.get('key') or body.get('nodeId') or uuid.uuid4().hex)
    node_id = str(body.get('nodeId') or '')
    prompt = str(body.get('prompt') or '')
    if not prompt.strip():
        raise CanvasApiError('生成描述不能为空', 400)
    if platform == 'comfyui':
        return _submit_comfy(body, run_id, node_id)
    if platform != 'doubao':
        raise CanvasApiError('本机暂不支持该通道(%s),请先用「豆包国内」' % platform, 400)
    ratio = str(body.get('ratio') or '16:9')
    duration = _i(body.get('duration'), 5)
    account_id = _pick_account_id(_i(body.get('accountId')))
    refs = []
    for aid in (body.get('assets') or []):
        path = asset_path(str(aid))
        if path:
            refs.append({'path': path, 'name': os.path.basename(path)})
    if kind == 'video':
        payload = {'account_id': account_id, 'prompt': prompt,
                   'model': _video_model(body.get('model')), 'ratio': ratio,
                   'duration': duration, 'refs': refs}
        r = api.dispatch('video.submit', json.dumps(payload, ensure_ascii=False))
    else:
        if refs:
            raise CanvasApiError('生图通道暂不支持参考图,请去掉参考图后再生成', 400)
        payload = {'account_id': account_id, 'prompt': prompt,
                   'model': 'doubao-seedream-4-0', 'ratio': ratio}
        r = api.dispatch('image.submit', json.dumps(payload, ensure_ascii=False))
    if not r.get('ok'):
        raise CanvasApiError(r.get('error') or '提交生成失败', 400)
    data = r.get('data') or {}
    tid = _i(data.get('task_id'))
    db.ex('INSERT OR REPLACE INTO fsg_canvas_runs'
          '(id,node_id,platform,request_json,task_id,state,message,created) '
          'VALUES(?,?,?,?,?,?,?,?)',
          (run_id, node_id, platform,
           json.dumps(body, ensure_ascii=False), tid, 'submitting', '', _now()))
    return {'id': run_id, 'provider': 'manager',
            'model': _video_model(body.get('model')) if kind == 'video' else 'doubao-seedream-4-0'}


def _submit_comfy(body: dict, run_id: str, node_id: str) -> dict:
    """ComfyUI 通道(本地 MiniMax H3)—— 复用 app/fsg/comfy.py 的工作流。"""
    from . import comfy as CF
    cfg = CF.get_config()
    url = str(body.get('comfyUrl') or cfg.get('baseURL') or '')
    if not url:
        raise CanvasApiError('尚未配置 ComfyUI 服务地址', 400)
    cfg = dict(cfg)
    cfg['baseURL'] = url
    prompt = str(body.get('prompt') or '')
    ratio = str(body.get('ratio') or '16:9')
    try:
        graph = CF.prepare_graph(cfg, {'prompt': prompt, 'ratio': ratio,
                                       'model': str(body.get('comfyPreset') or '')})
        res = CF.submit(graph, cfg)
    except Exception as e:
        raise CanvasApiError(str(e), 400)
    pid = str(res.get('prompt_id') or '')
    now = _now()
    cur = db.ex('INSERT INTO fsg_tasks(platform_id,task_type,prompt,model,status,created_at) '
                'VALUES(?,?,?,?,?,?)', (5, 'video', prompt, 'comfyui', 1, now))
    tid = _i(getattr(cur, 'lastrowid', 0))
    db.ex('INSERT OR REPLACE INTO fsg_canvas_runs'
          '(id,node_id,platform,request_json,task_id,state,message,created) '
          'VALUES(?,?,?,?,?,?,?,?)',
          (run_id, node_id, 'comfyui',
           json.dumps(dict(body, prompt_id=pid), ensure_ascii=False), tid,
           'running', '已提交到 ComfyUI', now))
    _watch_comfy(run_id, tid, pid, cfg)
    return {'id': run_id, 'provider': 'manager', 'model': 'comfyui', 'promptId': pid}


def _watch_comfy(run_id: str, task_id: int, prompt_id: str, cfg: dict,
                 timeout: float = 1800.0) -> None:
    """后台盯 ComfyUI 的产出, 完了把结果写回 run / task(前端轮询 /runs 时就能拿到)。"""
    import threading
    from . import comfy as CF

    def work():
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                r = CF.inspect_result(prompt_id, cfg)
            except Exception as e:
                db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
                      ('failed', str(e), run_id))
                db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', (str(e), task_id))
                return
            if r.get('ok'):
                outs = r.get('outputs') or []
                url = CF.media_url(outs[0].get('filename') or '',
                                   outs[0].get('subfolder') or '',
                                   outs[0].get('type') or 'output', cfg)
                db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
                      ('completed', '已完成', run_id))
                db.ex('UPDATE fsg_tasks SET status=2, video_url=?, completed_at=? WHERE id=?',
                      (url, _now(), task_id))
                return
            time.sleep(3)
        db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
              ('failed', '等待 ComfyUI 超时', run_id))

    threading.Thread(target=work, daemon=True).start()


def stop_run(body: dict) -> dict:
    run_id = str(body.get('id') or '')
    r = _run_row(run_id)
    if not r:
        raise CanvasApiError('没有这条生成记录', 404)
    tid = _i(r.get('task_id'))
    if tid:
        db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?',
              ('用户手动停止', tid))
        db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
              ('failed', '用户手动停止', run_id))
    else:
        db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
              ('failed', '用户手动停止', run_id))
    return {'ok': True, 'message': '已停止本次生成'}


def recover_run(body: dict, action: str) -> dict:
    """recover/verify/resume —— 幂等铁律: 只查原任务, 绝不重发。

    前端发的 action 有 5 种(逐字):
      check              「检查原任务 / 恢复下载」→ 去原对话里看结果
      account            「打开对应账号网页」→ 打开该账号的豆包网页
      locate-watermark   「查看无水印文件」→ 给出无水印文件
      verify / resume    见下
    其余按救援处理。
    """
    from . import pipeline as PL
    from . import recovery as R
    run_id = str(body.get('id') or '')
    r = _run_row(run_id)
    if not r:
        raise CanvasApiError('没有这条生成记录', 404)
    tid = _i(r.get('task_id'))
    act = str(body.get('action') or action or '').strip()   # body 里的 action 优先
    if act == 'verify':
        if not tid:
            raise CanvasApiError('这条记录没有可恢复的原任务', 400)
        PL.resume_verified_task(tid)
        return {'message': '已标记验证通过,继续查原任务', 'action': 'verify'}
    if act == 'resume':
        if not tid:
            raise CanvasApiError('这条记录没有可恢复的原任务', 400)
        PL.continue_video_task(tid)
        return {'message': '继续查询原任务,不会重新发送', 'action': 'resume'}
    if act == 'account':
        # 打开对应账号的豆包网页
        try:
            from . import browser_session as BS
            row = db.q1('SELECT account_id FROM fsg_tasks WHERE id=?', (tid,)) if tid else None
            aid = _i(row['account_id']) if row else 0
            sess = BS.get_session(BS.session_key_for(aid))
            sess.start().open_chat()
            return {'message': '已打开该账号的豆包网页', 'action': 'account'}
        except Exception as e:
            raise CanvasApiError('打开账号网页失败: %s' % e, 502)
    if act == 'locate-watermark':
        row = db.q1('SELECT download_path, video_url FROM fsg_tasks WHERE id=?', (tid,)) if tid else None
        path = str(row['download_path'] or '') if row else ''
        if not path:
            raise CanvasApiError('还没有保存下来的无水印文件', 404)
        return {'message': '无水印文件: %s' % path, 'path': path, 'action': act}
    if act == 'check':
        if not tid:
            raise CanvasApiError('这条记录没有可恢复的原任务', 400)
        poll = PL.poll_video_task_for_recovery(tid)
        return {'message': poll.get('note') or '已检查原任务',
                'action': 'check', 'url': poll.get('url') or '',
                'stage': poll.get('stage') or ''}
    # 默认: 救援(只查原对话, 绝不重发)
    if not tid:
        raise CanvasApiError('这条记录没有可恢复的原任务', 400)
    if not R.should_rescue(tid):
        raise CanvasApiError('救援次数已用完,原任务仍保留', 400)
    level = R.rescue_level(tid)
    PL.continue_video_task(tid)
    R.mark_stage(tid, 'await_result', '第 %d 次救援(只查原对话)' % level)
    return {'message': '第 %d 次救援:继续查询原任务,不会重新发送' % level, 'action': 'recover'}


# ══════════════════════════════════════════════════════════════════════════
# /workspace —— 画布文档(zustand persist 格式), revision 做乐观锁
# ══════════════════════════════════════════════════════════════════════════
# 前端的持久化格式是 {state:{projects:[...],deletedProjects:[...]}, version:N}
# —— 项目里一个画布 = 一个 project(nodes/connections/chatSessions/viewport…)。
EMPTY_STORE = {'state': {'projects': [], 'deletedProjects': []}, 'version': 0}


def workspace_get() -> dict:
    from . import canvas_local
    w = canvas_local.get_workspace()
    value = _j(w.get('value'), None)
    if not isinstance(value, dict) or 'state' not in value:
        value = json.loads(json.dumps(EMPTY_STORE))     # 旧格式(裸 nodes)不认, 给空画布
    return {'revision': _i(w.get('revision')), 'value': value}


def workspace_put(body: dict) -> dict:
    from . import canvas_local
    rev = _i(body.get('revision'), -1)
    value = body.get('value')
    if value is None:
        raise CanvasApiError('缺少画布内容', 400)
    try:
        return canvas_local.save_workspace(value, rev)
    except canvas_local.CanvasLocalError as e:
        raise CanvasApiError(str(e), 409)


# ══════════════════════════════════════════════════════════════════════════
# /check —— 连通性探测
# ══════════════════════════════════════════════════════════════════════════
def check_service(body: dict) -> dict:
    from . import comfy as CF
    platform = str(body.get('platform') or 'comfyui')
    if platform == 'dola':
        raise CanvasApiError('本机暂不支持该通道(Dola 国际)', 400)
    if platform == 'doubao':
        # 豆包通道: 查账号登录态, 别去探 ComfyUI
        from . import account as A
        acct = A.get_account(_i(body.get('accountId'), 0))
        if not acct:
            raise CanvasApiError('没有找到这个豆包账号', 404)
        ok = _i(acct.get('status')) == 1
        return {'message': ('豆包账号可用: %s' % (acct.get('nickname')
                                                 or ('账号#%d' % _i(acct.get('id')))))
                         if ok else '豆包账号未通过校验, 请先在账号管理里校验', 'ok': ok}
    url = str(body.get('comfyUrl') or '')
    if not url:
        cfg = CF.get_config()
        url = str(cfg.get('baseURL') or '')
    if not url:
        raise CanvasApiError('尚未配置 ComfyUI 服务地址', 400)
    try:
        CF.check_service({'baseURL': url})
    except Exception as e:
        raise CanvasApiError(str(e), 502)
    return {'message': '模型服务连接正常', 'ok': True}


# ══════════════════════════════════════════════════════════════════════════
# /enhance —— 高清增强(本地 4K 超分, 复用 canvas.upscale_saved)
# ══════════════════════════════════════════════════════════════════════════
def enhance(body: dict) -> dict:
    key = str(body.get('key') or '')
    node_id = str(body.get('nodeId') or '')
    source = str(body.get('source') or '')
    if not source:
        raise CanvasApiError('没有可增强的成片', 400)
    path = source if os.path.isfile(source) else ''
    if not path and source.startswith(('http://', 'https://')):
        from . import paths
        from . import transcript as TR
        try:
            path = TR.download_video(source, paths.data_dir('canvas'))
        except Exception as e:
            raise CanvasApiError('成片下载失败: %s' % e, 502)
    if not path:
        raise CanvasApiError('成片文件已不在本机,无法增强', 404)
    now = _now()
    cur = db.ex('INSERT INTO fsg_tasks(platform_id,task_type,prompt,status,created_at) '
                'VALUES(?,?,?,?,?)', (5, 'video', '画布高清增强', 1, now))
    tid = _i(getattr(cur, 'lastrowid', 0))    # 用 lastrowid, 别 ORDER BY(并发会串号)
    run_id = key or ('cv_enh_%d' % tid)
    db.ex('INSERT OR REPLACE INTO fsg_canvas_runs'
          '(id,node_id,platform,request_json,task_id,state,message,created) '
          'VALUES(?,?,?,?,?,?,?,?)',
          (run_id, node_id, 'comfyui',
           json.dumps({'source': path}, ensure_ascii=False), tid,
           'running', '正在本地增强', now))
    _watch_enhance(run_id, tid, path)
    return {'ok': True, 'message': '高清增强已排队', 'id': run_id}


def _watch_enhance(run_id: str, task_id: int, src: str) -> None:
    """后台跑本地超分, 完了把成片挂到素材目录(前端按 URL 取)。"""
    import shutil
    import threading
    from . import api

    def work():
        try:
            r = api.dispatch('canvas.upscale_saved', json.dumps({'path': src}))
        except Exception as e:
            r = {'ok': False, 'error': str(e)}
        if not r.get('ok'):
            msg = str(r.get('error') or '增强失败')
            db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
                  ('failed', msg, run_id))
            db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', (msg, task_id))
            return
        out = str((r.get('data') or {}).get('output') or '')
        aid = ''
        if out and os.path.isfile(out):
            aid = '%s.mp4' % uuid.uuid4().hex
            shutil.copyfile(out, os.path.join(_asset_dir(), aid))
        url = ('/api/assets/' + aid) if aid else out
        db.ex('UPDATE fsg_canvas_runs SET state=?, message=? WHERE id=?',
              ('completed', '已完成', run_id))
        db.ex('UPDATE fsg_tasks SET status=2, download_path=?, video_url=?, completed_at=? '
              'WHERE id=?', (out, url, _now(), task_id))

    threading.Thread(target=work, daemon=True).start()


# ══════════════════════════════════════════════════════════════════════════
# /reference-match —— 按分镜名称给参考图配号
# ══════════════════════════════════════════════════════════════════════════
_NUM_RE = re.compile(r'(?:参考图|图)\s*([0-9]{1,2})')


def reference_match(body: dict) -> dict:
    """把提示词里的「参考图N」配到画布上的图片节点。

    请求: {prompt, assets:[{id,name,aliases}], manual:[id], draft:{slots,choices,order}}

    返回(按前端 ui/canvas/assets 的实际读法):
      numbered   匹配上的图号数组(没有就 None —— 前端靠它决定显示哪种选择器)
      slots      [{number, label, reference}]  每个图号一条, reference 是匹配到的素材
      pending    [{name, key, candidates}]     同名候选(name=名字, key=选择键)
      issues     [文案]                        提示词里提到但画布上找不到的
      references [{id,name,aliases}]           已配好的参考图
      draft      配号结果(前端存回节点 metadata.managerReferenceMatching.draft)

    图号怎么找到对应的图:
      ① draft.slots[N].id     —— 用户之前在这个图号上选过的(最高优先)
      ② draft.choices[key]    —— 同名候选里用户选过的
      ③ draft.order[N-1]      —— 参考图顺序表(前端把连过来的图排好序了)
      ④ 按名字/别名匹配
    """
    prompt = str(body.get('prompt') or '')
    catalog = []
    for a in (body.get('assets') or []):
        if not isinstance(a, dict):
            continue
        catalog.append({'id': str(a.get('id') or ''),
                        'name': str(a.get('name') or ''),
                        'aliases': [str(x) for x in (a.get('aliases') or []) if x]})
    by_id = {a['id']: a for a in catalog}
    manual = [str(x) for x in (body.get('manual') or []) if x]
    draft = _j(body.get('draft'), {})
    if not isinstance(draft, dict):
        draft = {}
    slots_in = _j(draft.get('slots'), {})
    if not isinstance(slots_in, dict):
        slots_in = {}
    choices = _j(draft.get('choices'), {})
    if not isinstance(choices, dict):
        choices = {}
    order = [str(x) for x in (draft.get('order') or [])]

    by_name = {}
    for a in catalog:
        for key in [a['name']] + a['aliases']:
            key = (key or '').strip()
            if key:
                by_name.setdefault(key, []).append(a)

    pending = []
    issues = []
    refs = []
    seen = set()
    slots = []
    matched_numbers = []

    def add(a, once=True):
        """once=True 去重(手动选的); once=False 按图号追加 —— 同一张图配到两个图号时
        前端要靠 references 里出现两次来提示「同一图片用于多个图号」。"""
        if not a:
            return
        if once:
            if a['id'] in seen:
                return
            seen.add(a['id'])
        refs.append(a)

    def pick(num, label):
        """按图号找图: 返回 (素材 或 None, pending候选 或 None, 错误文案)"""
        slot = _j(slots_in.get(num), None)
        if isinstance(slot, dict) and slot.get('id'):
            hit = by_id.get(str(slot['id']))
            if hit:
                return hit, None, ''
            return None, None, '第 %s 图选定的图片已从画布上删掉了' % num
        if num.isdigit() and 1 <= int(num) <= len(order):
            hit = by_id.get(order[int(num) - 1])
            if hit:
                return hit, None, ''
            return None, None, '第 %s 图对应的图片已从画布上删掉了' % num
        cand = by_name.get(label) or by_name.get(num)
        if cand and len(cand) == 1:
            return cand[0], None, ''
        if cand:
            return None, cand, ''
        return None, None, ''

    for m in _NUM_RE.finditer(prompt):
        num = m.group(1)
        label = prompt[m.start():m.end()]
        hit, cand, why = pick(num, label)
        if hit:
            add(hit, once=False)
            slots.append({'number': num, 'label': label, 'reference': hit})
            matched_numbers.append(num)
        elif cand:
            key = (cand[0].get('name') or label or num)
            chosen = by_id.get(str(choices.get(key) or ''))
            if chosen:
                add(chosen, once=False)
                slots.append({'number': num, 'label': label, 'reference': chosen})
                matched_numbers.append(num)
            else:
                slots.append({'number': num, 'label': label, 'reference': None})
                pending.append({'name': key, 'key': key,
                                'candidates': [{'id': a['id'], 'name': a['name']}
                                               for a in cand]})
        else:
            slots.append({'number': num, 'label': label, 'reference': None})
            issues.append(why or ('提示词里的「%s」在画布上找不到对应图片' % label))

    # 同名候选(没被图号命中但名字出现在提示词里)
    for name, cand in by_name.items():
        if name not in prompt or len(cand) < 2:
            continue
        if any(p.get('key') == name for p in pending):
            continue
        chosen = by_id.get(str(choices.get(name) or ''))
        if chosen:
            add(chosen)
        else:
            pending.append({'name': name, 'key': name,
                           'candidates': [{'id': a['id'], 'name': a['name']}
                                          for a in cand]})

    # 手动选的永远算
    for mid in manual:
        add(by_id.get(mid))

    return {'numbered': matched_numbers or None,
            'slots': slots,
            'pending': pending,
            'issues': issues,
            'references': refs,
            'draft': {'slots': slots_in, 'choices': choices,
                      'order': [a['id'] for a in refs]}}


# ══════════════════════════════════════════════════════════════════════════
# /assets —— 参考素材(前端二进制直传)
# ══════════════════════════════════════════════════════════════════════════
def _asset_dir() -> str:
    from . import paths
    return paths.data_dir(ASSET_DIR)


def asset_path(asset_id: str) -> str:
    if not asset_id:
        return ''
    name = os.path.basename(asset_id)
    p = os.path.join(_asset_dir(), name)
    return p if os.path.isfile(p) else ''


def save_asset(raw: bytes, ctype: str = '') -> dict:
    if not raw:
        raise CanvasApiError('素材内容为空', 400)
    ext = _ext_of(ctype, raw)
    aid = '%s%s' % (uuid.uuid4().hex, ext)
    path = os.path.join(_asset_dir(), aid)
    with open(path, 'wb') as f:
        f.write(raw)
    return {'id': aid}


def _ext_of(ctype: str, raw: bytes) -> str:
    c = (ctype or '').lower()
    for mime, ext in (('png', '.png'), ('jpeg', '.jpg'), ('jpg', '.jpg'),
                      ('webp', '.webp'), ('gif', '.gif'), ('mp4', '.mp4'),
                      ('webm', '.webm'), ('wav', '.wav'), ('mpeg', '.mp3'),
                      ('mp3', '.mp3')):
        if mime in c:
            return ext
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if raw[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return '.webp'
    return '.bin'


# ══════════════════════════════════════════════════════════════════════════
# 路由表 —— canvas_server 按 (method, path) 查
# ══════════════════════════════════════════════════════════════════════════
# GET  的处理器只吃 query(参数名见下), POST 的只吃 body。
GET_ROUTES = {
    '/bootstrap': lambda q: bootstrap_info(),
    '/runs': lambda q: list_runs(),
    '/run-request': lambda q: run_request(str(q.get('id') or '')),
    '/run-details': lambda q: run_details(str(q.get('id') or ''), _i(q.get('after'))),
    '/workspace': lambda q: workspace_get(),
}
POST_ROUTES = {
    '/runs': submit_run,
    '/workspace': workspace_put,
    '/stop': stop_run,
    '/check': check_service,
    '/enhance': enhance,
    '/reference-match': reference_match,
    '/recover': lambda b: recover_run(b, 'recover'),
    '/verify': lambda b: recover_run(b, 'verify'),
    '/resume': lambda b: recover_run(b, 'resume'),
}
# 二进制素材路由(不走 JSON, canvas_server 直接读字节):
#   POST /assets        存参考素材 → {id}
#   GET  /assets/<id>   取参考素材原文件
BINARY_ROUTES = (('POST', '/assets'), ('GET', '/assets/'))


def call(method: str, path: str, query: dict = None, body: dict = None):
    """统一入口。返回 (status, obj)。

    ⚠ POST 的 body 请用关键字传(body=...): 位置参数第 3 位是 query,
      传错位置会把 body 当成 query(以前就这么踩过)。
    """
    if method != 'GET' and not body and query:
        body, query = query, None
    if method == 'GET':
        fn = GET_ROUTES.get(path)
        if fn is None:
            raise CanvasApiError('该操作不存在。', 404)
        return 200, fn(query or {})
    fn = POST_ROUTES.get(path)
    if fn is None:
        raise CanvasApiError('该操作不存在。', 404)
    return 200, fn(body or {})

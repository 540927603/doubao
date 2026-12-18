"""浏览器同构通道(厂商「光影AI」同款): 在 RH 网页端跑同一个实例, 取**无水印原件**。

厂商 0.4.60 的做法(照抄自他们的源码, 见 lsd/real/0.4.60-src/upscale-probe.js
与 lsd/asar/output-media.js):
  ① 页面里拿到 ComfyUI 的 api 对象(window.app.api), 用 api.getHistory() 找**自己那条**
     prompt 的 outputs → 产物文件对象 {filename, type, subfolder, cos_url};
  ② 产物地址用 api.apiURL('/view?filename=..&type=..&subfolder=..') 拼;
  ③ **原件** = 同一个对象去掉 TOS 的图片处理参数(x-tos-process/format/preview/…),
     也就是 cos_url / storageUrl —— 水印就是那个 transform 加的。

所以本模块:
  - 先把任务用 API 建单(/task/create, 厂商同款);
  - 再在页面里盯实例历史(不点任何按钮);
  - 产物取到后, 优先下 cos_url(原件), 拿不到再退回 /view;
  - 任何一步失败/超时 → 返回 None 或只带 task_id, 调用方退回 API 通道。
"""
import base64
import json
import re
import os
import time
import uuid

DEADLINE_SEC = 3600         # 整条流程最多 60 分钟(厂商 runner.json timeoutMin=60; 15秒文戏实测要跑20分钟)
HISTORY_EVERY = 4           # 轮询实例历史的间隔


def _profile_key(platform: str = 'rh_cn', account_name: str = '') -> str:
    """浏览器 profile 目录键(按账号隔离!)

    2026-12-18: 原来只有平台维度(rb_rh_cn) → 多账号并发时**共用同一个
    Chromium profile**, cookie 互相覆盖, A 任务的页面可能带着 B 账号的登录态。
    改成 平台 + 账号, 每个号一个独立 profile, 才能真正并发。
    """
    key = 'rb_%s' % platform
    name = str(account_name or '').strip()
    if name:
        safe = ''.join(c if (c.isalnum() or c in '-_.') else '_' for c in name)
        key = '%s_%s' % (key, safe[:40])
    return key


def _read_cookie_file(platform: str = 'rh_cn', account_name: str = ''):
    """浏览器 profile 目录里的 cookie 文件(登录时落盘的)。"""
    try:
        from . import paths
        path = paths.profiles_dir(_profile_key(platform, account_name))
        for name in ('cookie.txt', 'cookies.txt'):
            fp = os.path.join(path, name)
            if os.path.exists(fp):
                with open(fp, 'r', encoding='utf-8') as fh:
                    return fh.read().strip()
    except Exception:
        pass
    return ''


def _apply_cookie(ctx, cookie: str, platform: str = 'rh_cn', account_name: str = ''):
    """把 RH 的 cookie 灌进浏览器上下文(登录态跟着账号走, 不靠 profile 残留)。"""
    text = str(cookie or '') or _read_cookie_file(platform, account_name)
    if not text:
        return 0
    items = []
    for part in text.split(';'):
        part = part.strip()
        if '=' not in part:
            continue
        name, value = part.split('=', 1)
        items.append({'name': name.strip(), 'value': value.strip(),
                      'domain': '.runninghub.cn', 'path': '/'})
    if not items:
        return 0
    try:
        ctx.add_cookies(items)
    except Exception:
        return 0
    return len(items)


# ── 常驻浏览器会话(厂商同款) ──────────────────────────────
# 厂商是"每个账号一个常驻网页会话"(web-session.js / 每个账号一个 webview),
# 页面一直开着 → RH 站点自己的 JS 一直盯着实例 → 任务一开始页面就自动挂上。
# 我们之前每次任务新起一个 headless 浏览器、开完就关 → 页面挂的是"打开那一刻"的实例,
# 根本不是我们这条任务的实例 → 一直 0%、收不到事件、拿不到原件。
_BROWSERS = {}


def _close_browsers():
    for st in list(_BROWSERS.values()):
        try:
            st['ctx'].close()
        except Exception:
            pass
        try:
            st['pw'].stop()
        except Exception:
            pass
    _BROWSERS.clear()


def _graph_and_prompt(params):
    # 引擎已经把图拼好(素材已上传成 RH 的 api/xxx) → 直接用引擎那张, 别自己再拼一遍
    graph = params.get('rb_graph')
    prompt = params.get('rb_prompt')
    if isinstance(graph, dict) and graph.get('nodes') and prompt:
        return graph, prompt
    from . import rb_h3
    key = str(params.get('rb_preset') or 'h3_fast')
    rb_params = dict(params.get('rb_params') or {})
    media = {
        'images': list(rb_params.get('ref_images') or []),
        'videos': list(rb_params.get('ref_videos') or []),
        'audios': list(rb_params.get('ref_audios') or []),
    }
    graph, prompt = rb_h3.build(
        key, prompt=str(rb_params.get('prompt') or ''),
        duration=int(rb_params.get('duration') or 15),
        ratio=str(rb_params.get('aspectRatio') or rb_params.get('ratio') or '16:9 (Widescreen)'),
        quality=str(rb_params.get('quality') or '720P'),
        media=media, with_sentinel=False)
    return graph, prompt


def _create_body(workflow_id, prompt, graph):
    """厂商同款的建单 body(create → setContent → getContent → create)。"""
    import uuid
    cid = uuid.uuid4().hex
    envelope = {
        'client_id': cid,
        'prompt': prompt,
        'extra_data': {'extra_pnginfo': {'workflow': graph}},
        'number': 0,
    }
    return {'workflowId': workflow_id, 'prompt': prompt,
            'promptContent': json.dumps(envelope, ensure_ascii=False),
            'clientId': cid, 'instanceType': 'plus', 'usePersonalQueue': False}


def _submit(client, workflow_id, prompt, graph, log):
    """POST /task/create —— 厂商同款建单(页面开着, 实例起来后页面就能看见)。"""
    cid = uuid.uuid4().hex
    envelope = {
        'client_id': cid,
        'prompt': prompt,
        'extra_data': {'extra_pnginfo': {'workflow': graph}},
        'number': 0,
    }
    body = {
        'workflowId': workflow_id, 'prompt': prompt,
        'promptContent': json.dumps(envelope, ensure_ascii=False),
        'clientId': cid, 'instanceType': 'plus', 'usePersonalQueue': False,
    }
    headers = {'Referer': client.origin + '/zh-cn/workflow/' + workflow_id,
               'x-rh-funnel-scene': 'workflow_run'}
    status, result = client.request('POST', '/task/create', body, headers,
                                    raw=True, timeout=90)
    task_id = str((result.get('data') or {}).get('taskId') or '')
    log('浏览器通道: 建单 code=%s task_id=%s' % (result.get('code'), task_id))
    if not task_id:
        log('浏览器通道: 建单没成功(%s)' % (result.get('msg') or ''))
    return task_id


# 页面里取产物: 厂商同款(api.getHistory + 自己那条 prompt 的 outputs)
_JS_HISTORY = """async (pid) => {
  const api = (window.app && window.app.api) || (window.comfyAPI && window.comfyAPI.api && window.comfyAPI.api.api);
  const out = [];
  if (!api) return {err: 'no api'};
  const own = p => { p = String(p || ''); return p === pid || p.startsWith(pid + '_') || p.startsWith(pid); };
  // 每个 await 都要有界: api.getHistory() 在页面崩溃/实例不在时会**永远不 resolve**,
  // 外面 evaluate 就一直等 → 连看门狗都执行不到(2026-12-17 客户机实测卡了 27 分钟)
  const withTimeout = (p, ms) => Promise.race([
    p, new Promise(r => setTimeout(() => r({__timeout: 1}), ms))]);
  try {
    const h = await withTimeout(api.getHistory(30), 8000);
    if (h && h.__timeout) return {files: out, timeout: 1};
    for (const key of Object.keys(h || {})) {
      const rec = h[key] || {};
      const promptId = String((rec.prompt && rec.prompt[1]) || key || '');
      if (!own(promptId) && !own(key)) continue;
      const outs = rec.outputs || {};
      for (const nodeId of Object.keys(outs)) {
        const o = outs[nodeId] || {};
        for (const kind of ['images', 'videos', 'gifs', 'audio']) {
          for (const f of (o[kind] || [])) {
            out.push({filename: f.filename, type: f.type || 'output',
                      subfolder: f.subfolder || '', cos_url: f.cos_url || f.cosUrl || '',
                      node: nodeId, kind: kind});
          }
        }
      }
    }
  } catch (e) { return {err: String(e), files: out}; }
  return {files: out};
}"""

# 页面里下载: 优先 cos_url(原件, 没有水印 transform), 再退回 /view
_JS_DOWNLOAD = """async (f) => {
  const api = (window.app && window.app.api);
  // 厂商逐行: 只带 filename/subfolder/type —— **不带 format / preview / force_size**
  // (带了服务器会转码成预览, 拿到的就不是原文件字节了)
  const params = new URLSearchParams({filename: f.filename, type: f.type || 'output',
                                      subfolder: f.subfolder || ''});
  // 实例的 /view 必须带鉴权(厂商 api.apiURL 会自动加这两个; 不带就是 400)
  if (f.auth) params.set('Rh-Comfy-Auth', f.auth);
  if (f.identify) params.set('Rh-Identify', f.identify);
  let viewUrl = '/view?' + params.toString();
  try { if (api && typeof api.apiURL === 'function') viewUrl = api.apiURL(viewUrl); } catch (e) {}
  const abs = new URL(viewUrl, location.href).href;
  const OK_HOSTS = ['rh-images-tos.xiaoyaoyou.com', 'rh-images.xiaoyaoyou.com',
                    'rh-hk-images.xiaoyaoyou.com'];
  // 厂商 output-media.js 接受: rh-images*.xiaoyaoyou.com 与 rh-comfyui<N>.tos-*.volces.com
  const okHost = (h) => OK_HOSTS.indexOf(h) >= 0
      || (h.indexOf('rh-comfyui') === 0 && h.indexOf('.volces.com') > 0);
  // 前缀型地址(只有目录, 没有文件名) → 拼上文件名就是成品地址
  const join = (u) => {
    try {
      const url = new URL(u, location.href);
      if (!/^https?:$/.test(url.protocol)) return '';
      if (!okHost(url.hostname)) return '';
      const last = decodeURIComponent(url.pathname.split('/').pop());
      if (last !== f.filename && url.pathname.slice(-1) === '/') {
        url.pathname = url.pathname + f.filename;
      }
      for (const k of ['format','force_size','preview','x-tos-process','imageMogr2']) {
        url.searchParams.delete(k);
      }
      return url.href;
    } catch (e) { return ''; }
  };
  const clean = u => {
    const j = join(u);
    if (!j) return false;
    try {
      const url = new URL(j);
      const last = decodeURIComponent(url.pathname.split('/').pop());
      if (last !== f.filename) return false;
      if (!/\/(output|temp)\//i.test(url.pathname)) return false;
      return true;
    } catch (e) { return false; }
  };
  const cands = [];
  // 厂商 originalUrls(): storageUrl 优先(原文件地址, 没有转码参数)
  if (f.storage_url && clean(f.storage_url)) cands.push(f.storage_url);
  // 厂商的 storageUrl = cos_url → 那是**原文件**地址(没有转码参数)
  if (f.cos_url && clean(f.cos_url)) cands.push(f.cos_url);
  try { const cu = new URL(abs).searchParams.get('cos_url'); if (cu && clean(cu)) cands.push(cu); } catch (e) {}
  cands.push(abs);
  // 厂商 resolveFiles(): 还带 fullpath / format / frame_rate -- 少了 fullpath 时
  // RH 的 /view 找不到任务容器里的文件 -> 这条作为兜底再试一次
  if (f.fullpath) {
    const p2 = new URLSearchParams(params);
    p2.set('fullpath', f.fullpath);
    if (f.format) p2.set('format', f.format);
    try { const u2 = new URL('/view?' + p2.toString(), location.href).href;
      if (u2 !== abs) cands.push(u2); } catch (e) {}
  }
  const tried = [];
  for (const c of cands) {
    try {
      const r = await fetch(c, {credentials: 'include'});
      tried.push(c.slice(0, 80) + ' → ' + r.status);
      if (!r.ok) continue;
      const buf = new Uint8Array(await r.arrayBuffer());
      if (buf.length < 1024) continue;
      let bin = '';
      const chunk = 0x8000;
      for (let i = 0; i < buf.length; i += chunk) {
        bin += String.fromCharCode.apply(null, buf.subarray(i, i + chunk));
      }
      return {ok: 1, url: c, size: buf.length, b64: btoa(bin), tried: tried};
    } catch (e) { tried.push(String(e).slice(0, 80)); }
  }
  return {ok: 0, tried: tried};
}"""


# 会写出文件的节点类型(VHS 的 VideoCombine / SaveVideo / SaveImage / RH 的发布节点)
WRITER_TYPES = ('VHS_VideoCombine', 'VideoCombineV2', 'SaveVideo', 'SaveImage',
                'ShellAgentPluginSaveVideoVHS', 'ShellAgentPluginSaveImageVHS')


def primary_writer_ids(graph):
    """厂商规则(workflow-output-policy.js): **第一个写出成片的节点才是交付物**,
    后面顺下来的写入节点(发布节点/我们的嫁接 SaveVideo)只是复制, 不许替换它。

    判定: 在所有"会写文件"的节点里, 找**没有写入者祖先**的那个 —— 它就是第一个写入者。
    """
    graph = graph or {}
    nodes = {str(n.get('id')): n for n in (graph.get('nodes') or [])}
    writers = {nid for nid, n in nodes.items()
               if str(n.get('type') or '') in WRITER_TYPES}
    if not writers:
        return []
    upstream = {}
    for link in (graph.get('links') or []):
        ll = list(link)
        if len(ll) >= 4:
            upstream.setdefault(str(ll[3]), set()).add(str(ll[1]))

    def has_writer_ancestor(nid, seen=None):
        seen = seen if seen is not None else set()
        for up in upstream.get(nid, ()):
            if up in seen:
                continue
            seen.add(up)
            if up in writers:
                return True
            if has_writer_ancestor(up, seen):
                return True
        return False

    primary = [nid for nid in writers if not has_writer_ancestor(nid)]
    primary = primary or list(writers)
    # 返回 [节点id, ...]; 并列时按厂商习惯: VideoCombine 优先
    primary.sort(key=lambda nid: 0 if str(nodes[nid].get('type')) in ('VHS_VideoCombine', 'VideoCombineV2') else 1)
    return sorted(primary)


def pick_output(files, primary_ids=()):
    """从实例产物里挑交付物: 厂商的 primary writer 优先, 跳过哨兵/预览。"""
    prim = {str(x) for x in (primary_ids or ())}
    vhs_ids = {str(x) for x in (primary_ids or ())}

    def usable(f):
        name = str(f.get('filename') or '')
        return (name.lower().endswith(('.mp4', '.webm', '.mov',
                                       '.png', '.jpg', '.jpeg', '.webp'))
                and 'INTENTIONAL_ERROR' not in name
                and 'PREVIEW' not in name.upper())

    def rank(f):
        name = str(f.get('filename') or '')
        is_video = name.lower().endswith(('.mp4', '.webm', '.mov'))
        # 厂商取的 output 节点都是 VHS 的 VideoCombine(编码器), 并列时按它优先
        is_vhs = str(f.get('node')) in vhs_ids
        # 厂商规则: kind = type==='output' ? 'original' : 'temp'
        # type='temp' 的是预览(服务器转码版, 带水印) → 只认 output(原件)
        is_original = str(f.get('type') or 'output') == 'output'
        # ★ 主输出优先(learned_latent_* = 原始字节 = 无水印 ✓);
        #   AnimateDiff_* 是我们嫁接链的产物(重新编码过 → 带水印 ✗) → 排后面
        is_main = name.startswith('learned_latent') or name.startswith('latent')
        return (0 if is_main else 1,
                0 if is_original else 1,
                0 if str(f.get('node')) in prim else 1,
                0 if is_video else 1,
                0 if is_vhs else 1,
                0 if name.startswith('RB-H3') else 1)

    cands = [f for f in (files or []) if usable(f)]
    cands.sort(key=rank)
    return cands[0] if cands else {}


# 页面观察层(厂商 automation.js 同款): 把 fetch / XHR / WebSocket 全钩住,
# 页面的一切通信都落到 window.__rbObs 里 —— 产物、任务号、进度都在里面。
# 厂商是在 Electron 注入层做的, 我们在页面里做同一件事。
_OBS_SCRIPT = r"""
(() => {
  if (window.__rbObs) return;
  const obs = window.__rbObs = {responses: [], ws: [], errors: []};
  const push = (kind, url, text) => {
    try {
      if (!text || text.length > 500000) return;
      obs.responses.push({t: Date.now(), kind: kind, url: String(url || '').slice(0, 300),
                          body: String(text).slice(0, 300000)});
      if (obs.responses.length > 80) obs.responses.shift();
    } catch (e) {}
  };
  try {
    const of = window.fetch;
    if (of) {
      window.fetch = function (...args) {
        return of.apply(this, args).then(async (r) => {
          try {
            const u = (r && r.url) || (args[0] && args[0].url) || '';
            if (String(u).indexOf('runninghub.cn') >= 0) push('fetch', u, await r.clone().text());
          } catch (e) {}
          return r;
        });
      };
    }
  } catch (e) {}
  try {
    const XO = XMLHttpRequest.prototype.open, XS = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function (m, u, ...rest) {
      this.__rbUrl = u; this.__rbMethod = m;
      return XO.call(this, m, u, ...rest);
    };
    XMLHttpRequest.prototype.send = function (...args) {
      this.addEventListener('load', () => {
        try {
          if (String(this.__rbUrl || '').indexOf('runninghub.cn') >= 0) push('xhr', this.__rbUrl, this.responseText);
        } catch (e) {}
      });
      return XS.apply(this, args);
    };
  } catch (e) {}
  try {
    const OW = window.WebSocket;
    if (OW) {
      const Wrapped = function (...args) {
        const ws = new OW(...args);
        try {
          ws.addEventListener('message', (e) => {
            try {
              obs.ws.push({t: Date.now(), data: String(e.data).slice(0, 8000)});
              if (obs.ws.length > 120) obs.ws.shift();
            } catch (x) {}
          });
        } catch (x) {}
        return ws;
      };
      Wrapped.prototype = OW.prototype;
      for (const k of Object.keys(OW)) { try { Wrapped[k] = OW[k]; } catch (e) {} }
      window.WebSocket = Wrapped;
    }
  } catch (e) {}
})();
"""


def _walk_media(data, task_id=''):
    """从任意 JSON 里挖出媒体产物(厂商 automation.js 同款: 页面自己的响应里就有)。

    认这几种形态:
      {filename, type, subfolder, cos_url}      ← ComfyUI 的产物对象
      {fileUrl, outputName, outputType}        ← RH 平台的产物记录
    """
    out = []
    stack = [data]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            name = str(v.get('filename') or v.get('outputName') or '')
            # **必须按 task_id 过滤**: 页面的历史里混着该账号**以前**的任务产物
            # (实测把昨天那只猫的旧片当成本次的交出去了, 2026-12-17)
            if task_id:
                rec_task = str(v.get('taskId') or v.get('task_id') or '')
                if rec_task and rec_task != str(task_id) and not rec_task.startswith(str(task_id)):
                    continue
            if name and (name.lower().endswith(('.mp4', '.webm', '.mov', '.gif', '.png', '.jpg'))):
                # 存储前缀: 页面的记录里 fileUrl 常常是 null, 但另一个字段给的是**目录前缀**
                # (形如 https://rh-images-tos.xiaoyaoyou.com/<identify>/) → 拼上文件名就是成品地址
                prefix = ''
                for key in ('filePreviewUrl', 'storageUrl', 'filePath', 'path', 'dir', 'prefix'):
                    val = str(v.get(key) or '')
                    if val.startswith('http') and 'xiaoyaoyou.com' in val:
                        prefix = val
                        break
                out.append({
                    'filename': name,
                    'type': str(v.get('type') or v.get('outputType') or 'output'),
                    'subfolder': str(v.get('subfolder') or ''),
                    'cos_url': str(v.get('cos_url') or v.get('cosUrl') or ''),
                    'file_url': str(v.get('fileUrl') or v.get('file_url') or ''),
                    'prefix': prefix,
                'task_id': str(v.get('taskId') or v.get('task_id') or ''),
                })
            for item in v.values():
                if isinstance(item, (dict, list)):
                    stack.append(item)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return out


def run_task(platform: str, token: str, params: dict, on_progress=None, log=None,
             client=None, cookie: str = '', account_name: str = ''):
    """浏览器里跑一次并取**无水印原件**。返回 dict(task_id/files) 或 None。"""
    log = log or (lambda msg: None)
    on_progress = on_progress or (lambda msg: None)

    def step(msg):
        try:
            on_progress(msg)
        except Exception:
            pass
        log(msg)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log('没装 Playwright, 浏览器通道不可用')
        return None
    from . import paths
    from .engine import chromium as chromium_mod
    from .rb_client import RhClient

    if client is None:
        client = RhClient(platform, token)
    graph, api_prompt = _graph_and_prompt(params)
    workflow_id = str(params.get('rb_workflow_id') or '')
    if not workflow_id:
        log('浏览器通道需要工作流编号, 跳过')
        return None

    # 自检时给个更短的看门狗(否则 5 条策略要等 35 分钟)
    try:
        _to = int(params.get('rb_browser_timeout') or 0)
    except (TypeError, ValueError):
        _to = 0
    deadline = time.time() + (_to if _to > 0 else DEADLINE_SEC)
    # 实例会话授权(/view 要用): access_key(建单后按 task_id 取) + identify(账号的)
    access_key = ''
    identify = str(params.get('rb_identify') or '')
    ctx = None
    pw = None
    page = None
    task_id = ''
    try:
        # 常驻会话: 有就复用(页面还开着 → RH 站点自己盯着实例), 没有才新起
        # 常驻会话按**账号**分: 一个号一个浏览器实例, 多号并发不串 cookie
        session_key = _profile_key(platform, account_name)
        st = _BROWSERS.get(session_key)
        if st:
            try:
                if st.get('page') and not st['page'].is_closed() and st.get('ctx'):
                    # 页面可能已经崩了(renderer 挂掉) → evaluate 会抛
                    # "cannot switch to a different thread" → 这种就当没有, 重开一个
                    try:
                        st['page'].evaluate('() => 1')
                    except Exception:
                        log('浏览器通道: 常驻页面已死(渲染进程崩了), 重开一个')
                        try:
                            st['ctx'].close()
                        except Exception:
                            pass
                        st = None
                if st and st.get('page') and not st['page'].is_closed():
                    ctx, pw, page = st['ctx'], st['pw'], st['page']
                    log('浏览器通道: 复用常驻会话(页面一直开着)')
                else:
                    st = None
            except Exception:
                st = None
        if ctx is None:
            pw = sync_playwright().start()
            base_kw = {
                'user_data_dir': paths.profiles_dir(session_key),
                'args': chromium_mod.launch_args([], visible=False),
                'viewport': {'width': 1400, 'height': 900},
                'locale': 'zh-CN',
            }
            exe = chromium_mod.ensure(log=log)
            if exe:
                base_kw['executable_path'] = exe
            for extra, headless in (
                    (['--disable-dev-shm-usage', '--disable-gpu', '--headless=new'], False),
                    (['--disable-dev-shm-usage', '--disable-gpu'], True),
                    (['--disable-dev-shm-usage'], True),
                    (['--disable-dev-shm-usage'], False)):
                kwargs = dict(base_kw)
                kwargs['args'] = list(base_kw['args']) + list(extra)
                kwargs['headless'] = headless
                try:
                    ctx = pw.chromium.launch_persistent_context(**kwargs)
                    log('浏览器通道: 启动策略 %s' % ('、'.join(extra) or '默认'))
                    break
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 该策略起不来(%r), 换下一个' % (e,))
            if ctx is None:
                return None
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
        # 原生弹窗不处理会把页面 JS 卡死(厂商把它叫 nativeDialogs:
        # ShellAgentPluginSaveVideoVHS 这个节点会弹窗) —— 一律自动关掉
        try:
            def _on_dialog(dialog):
                try:
                    log('浏览器通道: 关掉原生弹窗 %s' % (dialog.message or '')[:60])
                    dialog.accept()
                except Exception:
                    pass
            page.on('dialog', _on_dialog)
        except Exception:
            pass
        got = _apply_cookie(ctx, cookie, platform, account_name)
        log('浏览器通道: 注入 cookie %d 条' % got)
        # ① 先把工作流内容存到 RH(厂商顺序: create → setContent → getContent → create)
        #    不存就建单 → RH 回 380 WORKFLOW_NOT_EXISTS(2026-12-17 客户机实测踩到)
        try:
            client.save_workflow_content(workflow_id, api_prompt, graph)
            step('浏览器通道: 工作流内容已存')
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 存工作流内容失败(%r), 继续建单' % (e,))

        # ② 先让页面停在这个工作流页上(常驻; 厂商的页面一直开着,
        #    RH 站点自己的 JS 盯着实例 → 任务一开始页面就自动挂上)
        try:
            if 'workflow/%s' % workflow_id not in (page.url or ''):
                page.goto('https://www.runninghub.cn/zh-cn/workflow/%s' % workflow_id,
                          wait_until='domcontentloaded', timeout=90000)
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 打开工作流页失败(%r)' % (e,))

        _seen_tasks = []
        # ③ 建单: **网页通道建单**(厂商同款 —— 厂商 runner.json 明写:
        #    web = 每个账号自己的后台登录页直接调用官网工作台/任务接口(默认, 非会员可用);
        #    而 OpenAPI 那条**只能花付费积分**(RH 原话: 免费积分不可用于 API 调用)
        #    → 退积分模式只能走网页通道 ✓, 也不撞 OpenAPI 的 423 次数上限 ✓)
        #    浏览器这边**只负责挂在实例上等产物**, 不负责建单 ✓
        #    (厂商的分工: 建单走接口/网页, 取产物走页面 ✓)
        step('浏览器通道: 网页通道建单…')
        task_id = str(params.get('rb_task_id') or '').strip()
        if not task_id:
            try:
                _res = client.submit_workflow(
                    workflow_id, api_prompt,
                    instance_type=str(params.get('rb_instance_type') or 'plus'),
                    graph=graph)
                task_id = str((_res or {}).get('task_id') or '')
                log('浏览器通道: 网页通道已建单 task_id=%s ✓(走网页额度)'
                    % (task_id or '(空)'))
            except Exception as e:  # noqa: BLE001
                log('浏览器通道: 网页通道建单失败(%r)' % (e,))
                task_id = ''
        if not task_id:
            log('浏览器通道: 没建到单(网页通道建单失败), 本次放弃')
            return None

        # 装观察层(厂商 automation.js 同款): 页面的一切通信都会被记录
        try:
            page.add_init_script(_OBS_SCRIPT)
            log('浏览器通道: 已注入页面观察层(fetch/XHR/WebSocket)')
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 观察层注入失败(%r)' % (e,))

        # 抓页面自己的 XHR(厂商 automation.js 同款): 页面会自己去拉产物/任务信息,
        # 从这些响应里能看到"这条任务到底有没有产物、文件叫什么名字"
        found = []

        def _on_response(resp):
            try:
                url = resp.url
            except Exception:
                return
            if 'runninghub.cn' not in url:
                return
            if not any(k in url for k in ('output', 'task', 'history', 'instance', 'workflow')):
                return
            log('浏览器通道: 页面请求 %s → %s'
                % (url.replace('https://www.runninghub.cn', '')[:120], resp.status))
            # ★ 把页面请求的**头**打出来: mission 令牌(建单必需)是页面加的请求头,
            # 名字我们不知道 → 抓一次就知道(厂商 web-exec.js 是混淆的, 只能这么看)
            if '/task/' in url or '/api/' in url:
                try:
                    hdrs = resp.request.headers or {}
                    keys = sorted(hdrs.keys())
                    log('浏览器通道: 该请求的头: %s' % json.dumps(keys, ensure_ascii=False)[:600])
                    for k in keys:
                        if re.search(r'mission|task|token|sign|auth|rh-', k, re.I):
                            log('浏览器通道:   %s = %s' % (k, str(hdrs[k])[:80]))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 读请求头失败(%r)' % (e,))
            if '/task/' in url:
                try:
                    import re as _re
                    m = _re.search(r'"taskId"\s*:\s*"?(\d{15,})', resp.text() or '')
                    if m and m.group(1) not in _seen_tasks:
                        _seen_tasks.append(m.group(1))
                        log('浏览器通道: 页面建单 task_id=%s' % m.group(1))
                except Exception:
                    pass
            try:
                body = resp.text()
            except Exception:
                return
            if not body or len(body) > 800000:
                return
            try:
                data = json.loads(body)
            except Exception:
                return
            for hit in _walk_media(data, task_id):
                if hit not in found:
                    found.append(hit)
                    log('浏览器通道: 页面响应里发现产物 %s (%s)'
                        % (hit.get('filename'), (hit.get('cos_url') or hit.get('file_url') or '')[:70]))
        try:
            page.on('response', _on_response)
        except Exception:
            pass


        # 建单之后刷新一次页面: 编辑器要在"有任务在跑"的状态下才会挂上那个实例
        try:
            page.reload(wait_until='domcontentloaded', timeout=90000)
            log('浏览器通道: 已刷新工作流页(等编辑器挂上实例)')
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 刷新页面失败(%r)' % (e,))

        # 建单之后取实例授权(厂商 api.apiURL('/view?...') 会自动带这两个)
        try:
            access_key = client.comfy_access_key(task_id) or ''
            log('浏览器通道: 实例授权 %s' % ('拿到了' if access_key else '没拿到'))
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 取实例授权失败(%r)' % (e,))

        # ② 等编辑器装载完(要 window.app.api 才有历史接口)
        # 厂商原则(account-loading.js): **光看时间没用** —— 页面还在响应就继续等,
        # 只有"文档空白/无响应"持续 dead_ms 才算卡死(重活的大图可能装很久)。
        cf = None
        dead_ms = 180
        last_life = time.time()
        while time.time() < deadline:
            alive = False
            for f in page.frames:
                # 厂商 selectors.json editorFramePathPattern: comfyUI.html 或 comfyuiView/comfyui
                # 实测 RH 的编辑器 iframe 是 https://www.runninghub.cn/comfyUI.html(大写 UI!)
                # 原来用 '/comfyui' in url 判断(大小写敏感) -> 永远找不到这个 iframe
                # -> 浏览器通道从来没真正挂上实例(这就是'跑完没成片'的根因)
                _fu = (f.url or '').lower()
                if '/comfyui.html' in _fu or '/comfyuiview/comfyui' in _fu:
                    cf = f
                    break
            if cf is not None:
                try:
                    alive = bool(cf.evaluate("() => !!(window.app && window.app.api)"))
                except Exception:
                    alive = False
                if alive:
                    break
            if cf is not None:
                # iframe 在、只是还没就绪 → 也算活着(厂商: alive 的页面只重查不刷新)
                last_life = time.time()
            page.wait_for_timeout(2000)
            if time.time() - last_life > dead_ms:
                log('浏览器通道: 页面 %d 秒无响应(判定卡死), 退回 API 通道' % dead_ms)
                break
        if cf is None:
            try:
                urls = [str(f.url or '')[:90] for f in page.frames][:8]
            except Exception:
                urls = []
            log('浏览器通道: 没找到 ComfyUI iframe; 当前 frame: %s' % (urls or '(取不到)'))
            return {'task_id': task_id, 'files': []}

        # ②·5 挂进度钩子(厂商 upscale-probe.js 同款: 监听 ComfyUI 的 progress/executing 事件)
        try:
            cf.evaluate("""() => {
                const api = (window.app && window.app.api);
                if (!api || typeof api.addEventListener !== 'function') return false;
                window.__rbProg = {value: 0, max: 0, percent: 0, node: '', started: 0};
                if (window.__rbProgHooked) return true;
                window.__rbProgHooked = true;
                api.addEventListener('progress', e => {
                    const d = (e && e.detail) || {};
                    const v = Number(d.value) || 0, m = Number(d.max) || 0;
                    window.__rbProg.value = v; window.__rbProg.max = m;
                    window.__rbProg.node = String(d.node || '');
                    if (m > 0) window.__rbProg.percent = Math.round(100 * v / m);
                    if (!window.__rbProg.started) window.__rbProg.started = Date.now();
                });
                api.addEventListener('executing', e => {
                    const d = (e && e.detail) || {};
                    window.__rbProg.node = String(d.node || '');
                });
                // 厂商同款(upscale-probe.js): 监听 executed 事件直接收产物
                // {filename, type, subfolder, cos_url} —— cos_url 就是**原文件**地址
                window.__rbFiles = window.__rbFiles || [];
                api.addEventListener('executed', e => {
                    const d = (e && e.detail) || {};
                    const o = d.output || {};
                    // 厂商 automation.js 逐行: ['gifs','videos','video','images','files']
                    for (const kind of ['gifs', 'videos', 'video', 'images', 'files']) {
                        const arr = Array.isArray(o[kind]) ? o[kind] : [];
                        for (const f of arr.slice(0, 8)) {
                            if (!f || typeof f.filename !== 'string') continue;
                            window.__rbFiles.push({
                                filename: String(f.filename).slice(0, 200),
                                subfolder: String(f.subfolder || '').slice(0, 200),
                                type: String(f.type || 'output').slice(0, 20),
                                format: String(f.format || '').slice(0, 40),
                                fullpath: String(f.fullpath || '').slice(0, 300),
                                cos_url: String(f.cos_url || f.cosUrl || '').slice(0, 12000),
                                storage_url: String(f.storageUrl || f.storage_url || '').slice(0, 12000),
                                tos_url: String(f.tos_url || '').slice(0, 12000),
                                file_url: String(f.file_url || '').slice(0, 12000),
                                url: String(f.url || '').slice(0, 12000),
                                creation_time: f.creation_time || f.createdAt || f.createTime || 0,
                                node: String(d.node || '')});
                        }
                    }
                });
                return true;
            }""")
            log('浏览器通道: 已挂实例进度钩子')
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 进度钩子没挂上(%r)' % (e,))

        # ③ 在页面里盯实例历史(厂商同款, 不点任何按钮)
        step('浏览器通道: 等实例跑完…')
        files = []
        last_pct = -1
        last_snap = 0.0
        while time.time() < deadline:
            try:
                if page.is_closed():
                    log('浏览器通道: 页面已关闭, 退回 API 通道')
                    return {'task_id': task_id, 'files': []}
            except Exception:  # noqa: BLE001
                pass
            # 产物: ① 观察层(网络层, Python 侧捕获 ✓ 不卡) ② 页面里的 ComfyUI 历史(带超时 ✓)
            files = list(found)
            # ★ 厂商同款(automation.js captureExecuted): 主输出节点执行完的**那一刻**
            #   ComfyUI 就把 executed 事件推过来了 —— 里面带 cos_url/storageUrl = **原文件地址**
            #   (RH 不保留原件, 事件不来就永远拿不到 ✓ 这就是之前"跑完没成片"的根因)
            if not files:
                try:
                    ev = cf.evaluate('() => (window.__rbFiles || [])')
                    if ev:
                        for f in ev:
                            if f not in files:
                                files.append(f)
                        log('浏览器通道: 收到 executed 事件产物 %d 个(第一个 %s)'
                            % (len(ev), (ev[0] or {}).get('filename')))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 读 executed 事件异常(%r)' % (e,))
            if not files:
                try:
                    got = cf.evaluate(_JS_HISTORY, task_id)   # 内含 8s 超时竞速 ✓
                    files = list(got.get('files') or [])
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 读实例历史异常(%r)' % (e,))
            if not files:
                # 厂商同款兜底(web-session.js taskHistory):
                #   GET /history/<taskId>?Rh-Comfy-Auth=..&Rh-Identify=..&workflowId=..
                #   失败任务的产物 RH **不登记**(fileUrl=null), 但实例里还有 → 靠这条捞原件
                #   (实例释放后这条就空了 → 它只是兜底, 主路是上面的实时事件 ✓)
                try:
                    hf = client.instance_history(task_id, workflow_id, identify)
                    if hf:
                        files = list(hf)
                        log('浏览器通道: 从实例历史(/history)取到产物 %s'
                            % (hf[0] or {}).get('filename'))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 读实例历史(/history)异常(%r)' % (e,))
            if files:
                break
            time.sleep(2)
        if not files:
            log('浏览器通道: 没在页面响应里看到产物(退回 API 通道)')
            return {'task_id': task_id, 'files': []}
        log('浏览器通道: 实例产物 %s' % json.dumps(
            [{'filename': f.get('filename'), 'sub': f.get('subfolder'),
              'cos': bool(f.get('cos_url'))} for f in files[:6]], ensure_ascii=False)[:400])

        # ④ 下原件(优先 cos_url = 没有水印 transform 的那一份)
        local = []
        # 只认成片: 跳过哨兵/预览那些(文件名带 INTENTIONAL_ERROR 或 PREVIEW 的)
        target = pick_output(files, primary_writer_ids(params.get('rb_graph') or {}))
        for f in ([target] if target else []):
            direct = (str(f.get('storage_url') or '') or str(f.get('file_url') or '')
                     or str(f.get('tos_url') or '') or str(f.get('prefix') or ''))
            data = b''
            # 先用 Python 直链下(不碰页面 JS → 不会被页面忙死)
            if direct.startswith('http'):
                try:
                    import urllib.request
                    req = urllib.request.Request(direct, headers={'User-Agent': 'Mozilla/5.0'})
                    blob = urllib.request.urlopen(req, timeout=180).read()
                    if len(blob) > 1024:
                        data = blob
                        log('浏览器通道: 直链下载成功(%d 字节)' % len(blob))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 直链下载失败(%r)' % (e,))
            if not data and direct.startswith('http'):
                # 页面响应里直接给了成品地址 → 在页面里下(带登录态)
                try:
                    res = cf.evaluate(_JS_DOWNLOAD, dict(f, cos_url=direct,
                                                        auth=access_key or '',
                                                        identify=identify or ''))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 下载异常(%r)' % (e,))
                    continue
                if res.get('ok'):
                    data = base64.b64decode(res['b64'])
            if not data:
                try:
                    res = cf.evaluate(_JS_DOWNLOAD, dict(f, auth=access_key or '',
                                                         identify=identify or ''))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 下载异常(%r)' % (e,))
                    res = {}
                if res.get('ok'):
                    data = base64.b64decode(res['b64'])
            if not data and direct:
                # 页面里下不动(跨域/权限) → 直接用 Python 下这个成品地址
                try:
                    import urllib.request
                    req = urllib.request.Request(direct, headers={'User-Agent': 'Mozilla/5.0'})
                    blob = urllib.request.urlopen(req, timeout=180).read()
                    if len(blob) > 1024:
                        data = blob
                        log('浏览器通道: 直链下载成功(%d 字节)' % len(blob))
                except Exception as e:  # noqa: BLE001
                    log('浏览器通道: 直链下载失败(%r)' % (e,))
            if not data:
                log('浏览器通道: 这个产物没下下来 %s'
                    % json.dumps((res or {}).get('tried') or [], ensure_ascii=False)[:200])
                continue
            name = str(f.get('filename') or 'rb_out.mp4')
            dest = os.path.join(paths.downloads_dir(), name)
            try:
                with open(dest, 'wb') as fh:
                    fh.write(data)
            except Exception as e:  # noqa: BLE001
                log('浏览器通道: 写文件失败(%r)' % (e,))
                continue
            log('浏览器通道: 原件已下到 %s (%d 字节, 来源 %s)'
                % (dest, len(data), (res.get('url') or '')[:90]))
            local.append(dest)
            break
        # 拿到文件后**主动把 RH 上那条任务清掉**(先取消再删除):
        # 否则它在 RH 的任务列表里一直显示"生成中" → 占着账号的"在跑任务"名额
        # → 后面建单会撞 423 CREATE_MAX_TASKS_LIMIT(客户 2026-12-17 看到的现象);
        # 而且 RH 每号只留 ~10 条任务历史, 不删就堆满了(2026-12-18)
        try:
            if client.cancel_task(task_id):
                log('浏览器通道: 已取消 RH 上那条任务(%s), 不让它占名额' % task_id)
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 取消 RH 任务失败(%r)(不影响成片)' % (e,))
        try:
            if client.delete_task(task_id):
                log('浏览器通道: 已删除 RH 上那条任务(%s), 不占 10 条历史额度' % task_id)
        except Exception as e:  # noqa: BLE001
            log('浏览器通道: 删除 RH 任务失败(%r)(不影响成片)' % (e,))
        return {'task_id': task_id, 'files': local}
    except Exception as e:  # noqa: BLE001
        log('浏览器通道失败(退回 API 通道): %r' % (e,))
        # 已经建过单就把 task_id 带回去, 让调用方接着等这一条, 别再建一次单扣双份分
        return {'task_id': task_id, 'files': []} if task_id else None
    finally:
        # 不关: 常驻会话留给下一个任务复用(厂商同款); 进程退出时由 atexit 关
        if ctx is not None and pw is not None:
            _BROWSERS[session_key] = {'pw': pw, 'ctx': ctx, 'page': page}

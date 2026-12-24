# -*- coding: utf-8 -*-
"""RH 实时事件通道(厂商 0.4.60 同款): 建单 -> /task/connect 拿 WebSocket -> 收 executed 取原件。

厂商 0.4.60 的取件路径(lsd/asar/web-task-runtime.decoded.js + web-session.decoded.js):
  1) POST /task/create   -> taskId(就是 ComfyUI 的 prompt_id)
  2) POST /task/connect  -> data.netWssSvc  <- **实时事件 WebSocket 地址**
  3) WebSocket 连上去    -> 'executed' 事件, output.gifs/videos/... 里带
                            cos_url / storageUrl = **对象存储原件地址**
  4) GET /view?filename=..&Rh-Comfy-Auth=..&Rh-Identify=..(厂商 resolveFiles 同款, 兜底)

为什么不用浏览器: 厂商用 Electron 常驻页面收事件; 我们服务器上的 Chromium 会 V8 堆爆,
而且任务一失败 RH 立刻回收实例 -> 事后 /history 返回 {}、/view 404(2026-12-18 实测)。
这条通道是**纯网络**(HTTP + WebSocket), 事件由 RH 主动推 -> 失败那一瞬间也能把原件地址拿到手。

实测(2026-12-18, 账号 18520314905, 5 秒文戏, 全程无浏览器):
  建单 task_id=2133811609926336513
  -> netWssSvc = wss://www.runninghub.cn:443/ws/c_instance?...&Rh-Comfy-Auth=...
  -> executed(node=148) 带 cos_url =
     https://rh-comfyui01.tos-cn-beijing.volces.com/<id>/output/AnimateDiff_*.mp4
  -> execution_error(node=300 哨兵) -> 任务失败 -> RH 退积分
  -> 净消耗 0.00 分, 原件 2.0MB / 1664x928 / 24fps / 5.17s / 带音轨 / 无水印

依赖: **零**。装了 websockets 用它, 没装就用本文件里的标准库实现(_StdWS)。
"""
import base64
import json
import os
import re
import socket
import ssl
import time

DEADLINE_SEC = 3600        # 整条通道最多 60 分钟(厂商 runner.json timeoutMin=60)
PING_EVERY = 20            # 心跳(厂商 web-session 同款: 应用层发 'ping' 文本)
PRIMARY_PREFIX = 'AnimateDiff'
SENTINEL_MARK = 'H3_INTENTIONAL_ERROR_AFTER_PREVIEW'

# 只认 RH 自己的对象存储域名(厂商 originalUrls 不限域名, 我们收紧防 SSRF)
_RH_HOSTS = ('www.runninghub.cn', 'runninghub.cn',
             'www.runninghub.ai', 'runninghub.ai')
# 只认 RH 自己的存储域名(厂商 originalUrls 不限域名, 我们收紧防 SSRF)。
# temp/ 与 output/ 可能在不同桶(rh-comfyui01 / rh-images / rh-hk-images ...),
# 所以按 RH 自有域名族放行, 而不是只认某一个固定桶名。
_STORAGE_RE = re.compile(r'^(?:[\w-]+\.xiaoyaoyou\.com'
                         r'|rh-[\w-]+\.tos-[\w-]+\.volces\.com'
                         r'|rh-[\w-]+\.tos-[\w-]+\.volces\.com\.cn)$')


# ── 厂商 output-media.js originalUrls 的移植 ────────────────────────
def original_urls(candidate):
    """找**原件**地址。

    厂商规则(逐行照抄): storageUrl 优先, 再 url 里的 cos_url; storage 型地址必须
    文件名一致 + 落在 /output/(temp 型放宽到 /temp|output/) + 不带 TOS 的水印处理参数
    (format / force_size / preview / x-tos-process / imageMogr2 —— 水印就是那些参数加的)。
    """
    from urllib.parse import parse_qs, unquote, urlparse
    out = []

    def add(value, storage):
        if not value:
            return
        try:
            u = urlparse(str(value))
            if u.scheme not in ('http', 'https'):
                return
            host = (u.hostname or '').lower()
            if storage:
                if not _STORAGE_RE.match(host):
                    return
                name = unquote(u.path.split('/')[-1])
                want = str(candidate.get('filename') or '')
                if not want or name != want:
                    return
                # 厂商 originalUrls 逐行: kind=temp 放行 /temp|output/, 否则只认 /output/
                kind = str(candidate.get('kind') or '')
                folder = (r'/(?:temp|output)/' if kind == 'temp' else r'/output/')
                if not re.search(folder, u.path, re.I):
                    return
                query = parse_qs(u.query)
                for key in ('format', 'force_size', 'preview',
                            'x-tos-process', 'imageMogr2'):
                    if key in query:
                        return
            elif host not in _RH_HOSTS:
                return
            href = str(value)
            if href not in out:
                out.append(href)
        except Exception:  # noqa: BLE001
            pass

    add(candidate.get('storage_url') or candidate.get('storageUrl'), True)
    add(candidate.get('cos_url') or candidate.get('cosUrl'), True)
    try:
        u = urlparse(str(candidate.get('url') or ''))
        add((parse_qs(u.query).get('cos_url') or [''])[0], True)
    except Exception:  # noqa: BLE001
        pass
    add(candidate.get('url'), False)
    return out


def view_url(candidate, access_key='', identify=''):
    """厂商 viewUrl 同款(automation.js:2583): 只要原文件。

    厂商注释原文: 「只要原文件: 不带 format / preview / force_size 这些参数
    (带了服务器可能转码成预览), 拿到的就是输出文件原样的字节。」
    → **不能**带 format / frame_rate / fullpath, 否则那条路由会转码(=带水印的预览)。
    """
    from urllib.parse import urlencode
    query = {'filename': str(candidate.get('filename') or ''),
             'subfolder': str(candidate.get('subfolder') or ''),
             'type': str(candidate.get('type') or 'output')}
    if access_key:
        query['Rh-Comfy-Auth'] = str(access_key)
    if identify:
        query['Rh-Identify'] = str(identify)
    return 'https://www.runninghub.cn/view?' + urlencode(query)


def primary_output_nodes(graph):
    """厂商 workflow-output-policy.js 同款: **第一个写出者才是交付物**。

    我们图里主输出是 VHS_VideoCombine(filename_prefix='AnimateDiff');
    哨兵(prefix 带 H3_INTENTIONAL_ERROR_AFTER_PREVIEW)是尾链, 不算交付物。
    2026-12-18: 图片档(h3_t2i/h3_edit/h3_upscale)没有 VHS 主输出, 交付物是
    PreviewImage —— 也要算进「主写出者」, 否则取件排序时挑不到 temp 原件
    (会拿到 output/ 里那份带「RunningHub AI生成」水印的)。
    """
    out = []
    for node in (graph or {}).get('nodes') or []:
        if str(node.get('type') or '') not in ('VHS_VideoCombine', 'PreviewImage'):
            continue
        widgets = node.get('widgets_values')
        prefix = ''
        if isinstance(widgets, dict):
            prefix = str(widgets.get('filename_prefix') or '')
        elif isinstance(widgets, list) and widgets:
            prefix = str(widgets[0] or '')
        if SENTINEL_MARK in prefix:
            continue
        out.append(str(node.get('id')))
    return out


def pick_primary(files, graph):
    """从 executed 事件收到的产物里挑出**主成片**(厂商 strictPrimary 同款)。

    厂商规则(workflow-analyzer.js + workflow-output-policy.js + automation.js):
      · 交付物 = **第一个写出者**(消费 H3 输出的那个 VideoCombine = 节点 148)
      · 下游写入者(哨兵 299 / RH 原生保存节点 300)是 tailNodes, **不能替换**交付物
      · 主写出者 save_output=false → 产物在 ComfyUI 的 **temp/** → **无水印原件**
      · 同一节点多个地址时 temp(原件)优先于 output
    """
    nodes = primary_output_nodes(graph)
    videos = []
    for item in files or []:
        name = str(item.get('filename') or '')
        if not name or SENTINEL_MARK in name:
            continue
        if name.lower().endswith(('.mp4', '.mov', '.m4v', '.webm', '.mkv')):
            videos.append(item)
    pool = videos or list(files or [])

    def _rank(item):
        name = str(item.get('filename') or '')
        node = str(item.get('node') or '')
        kind = str(item.get('kind') or '')
        if node and node in nodes:
            # 主写出者: temp 原件(无水印)优先
            return (0 if kind == 'temp' else 1,
                    0 if name.startswith(PRIMARY_PREFIX) else 1)
        if name.startswith(PRIMARY_PREFIX):
            return (2, 0)
        return (3, 0)

    ordered = []
    seen = set()

    def _push(item):
        key = (str(item.get('filename') or ''), str(item.get('node') or ''),
               str(item.get('kind') or ''))
        if key in seen:
            return
        seen.add(key)
        ordered.append(item)

    for item in sorted(pool, key=_rank):
        _push(item)
    return ordered


# ── 标准库 WebSocket 客户端(没装 websockets 时的兜底) ───────────────
class _StdWS(object):
    """纯标准库 WebSocket 客户端: 连 wss://、收文本帧、发文本帧(心跳)。"""

    def __init__(self, url, headers=None, timeout=60):
        from urllib.parse import urlparse
        u = urlparse(str(url))
        host = u.hostname or 'www.runninghub.cn'
        port = u.port or (443 if u.scheme == 'wss' else 80)
        path = u.path or '/'
        if u.query:
            path = path + '?' + u.query
        sock = socket.create_connection((host, port), timeout=timeout)
        if u.scheme == 'wss':
            sock = ssl.create_default_context().wrap_socket(
                sock, server_hostname=host)
        sock.settimeout(timeout)
        self.sock = sock
        self.buf = b''
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        lines = ['GET %s HTTP/1.1' % path, 'Host: %s' % host,
                 'Upgrade: websocket', 'Connection: Upgrade',
                 'Sec-WebSocket-Key: %s' % key, 'Sec-WebSocket-Version: 13']
        for name, value in (headers or {}).items():
            lines.append('%s: %s' % (name, value))
        # HTTP 握手必须用 CRLF(用 LF 会被 nginx 直接掐掉)
        eol = chr(13) + chr(10)
        sock.sendall((eol.join(lines) + eol + eol).encode('utf-8'))
        head = b''
        while b'\r\n\r\n' not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise IOError('WebSocket 握手失败(连接被关闭)')
            head += chunk
        head, _, rest = head.partition(b'\r\n\r\n')
        if b' 101 ' not in head.split(b'\r\n')[0] + b' ':
            raise IOError('WebSocket 握手失败: %s'
                          % head.split(b'\r\n')[0][:120])
        self.buf = rest

    def _read(self, size):
        while len(self.buf) < size:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise IOError('WebSocket 连接断开')
            self.buf += chunk
        out, self.buf = self.buf[:size], self.buf[size:]
        return out

    def _send_frame(self, opcode, payload=b''):
        head = bytes([0x80 | opcode])
        size = len(payload)
        if size < 126:
            head += bytes([size])
        elif size < 65536:
            head += bytes([126]) + size.to_bytes(2, 'big')
        else:
            head += bytes([127]) + size.to_bytes(8, 'big')
        self.sock.sendall(head + payload)

    def recv(self):
        """收一条消息: 文本返回 str, 二进制返回 bytes。"""
        chunks = []
        opcode = 0
        while True:
            first, second = self._read(2)
            fin = bool(first & 0x80)
            op = first & 0x0f
            masked = bool(second & 0x80)
            length = second & 0x7f
            if length == 126:
                length = int.from_bytes(self._read(2), 'big')
            elif length == 127:
                length = int.from_bytes(self._read(8), 'big')
            mask = self._read(4) if masked else None
            data = self._read(length) if length else b''
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 0x8:
                raise IOError('WebSocket 被对端关闭')
            if op == 0x9:
                self._send_frame(0xA, data)
                continue
            if op == 0xA:
                continue
            if op == 0x0:
                chunks.append(data)
            else:
                opcode = op
                chunks = [data]
            if fin:
                raw = b''.join(chunks)
                return raw.decode('utf-8', 'replace') if opcode != 0x2 else raw

    def send(self, text):
        self._send_frame(0x1, str(text).encode('utf-8'))

    def close(self):
        try:
            self._send_frame(0x8, b'')
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


# ── 事件解析(两条实现共用) ──────────────────────────────────────────
def _handle_message(raw, task_id, on_file, on_terminal):
    """处理一条事件; 到达终局返回 True。"""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8', 'replace')
    try:
        msg = json.loads(str(raw))
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(msg, dict):
        return False
    mtype = str(msg.get('type') or '')
    data = msg.get('data') if isinstance(msg.get('data'), dict) else {}
    pid = str(data.get('prompt_id') or msg.get('prompt_id') or '')
    if mtype == 'executed':
        found = []
        output = data.get('output') or {}
        for kind in ('gifs', 'videos', 'video', 'images', 'files'):
            arr = output.get(kind)
            if not isinstance(arr, list):
                continue
            for one in arr:
                if isinstance(one, dict) and one.get('filename'):
                    item = dict(one)
                    item.setdefault('node', str(data.get('node') or ''))
                    # 厂商 automation.js:2615 同款: type=='output' -> original, 否则 temp
                    ftype = str(one.get('type') or 'output')
                    item.setdefault('kind', 'original' if ftype == 'output' else 'temp')
                    found.append(item)
        if found:
            on_file(found)
    elif mtype in ('execution_error', 'execution_success', 'execution_interrupted'):
        if not pid or pid == str(task_id):
            on_terminal(mtype, data)
            return True
    return False


def _watch_ws_lib(url, cookie, task_id, deadline, on_file, on_terminal):
    """有 websockets 时走它(异步)。返回 '' = 正常结束, 其它 = 断开原因。

    2026-12-23: 以前断开了直接 break, **一行日志都没有** → 客户那边只看到
    「已连上事件流」然后 193 秒后就没动静了, 完全不知道发生了什么。
    """
    import asyncio
    import websockets

    headers = {}
    cookie = str(cookie or '').strip()
    if cookie:
        headers['Cookie'] = cookie

    async def _open():
        try:
            return await websockets.connect(
                url, additional_headers=headers, open_timeout=30,
                max_size=32 * 1024 * 1024, ping_interval=None)
        except TypeError:          # 老版本 websockets
            return await websockets.connect(
                url, extra_headers=headers, open_timeout=30,
                max_size=32 * 1024 * 1024, ping_interval=None)

    reason = ''

    async def _run():
        nonlocal reason
        ws = await _open()
        try:
            end = time.time() + deadline
            while time.time() < end:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=PING_EVERY)
                except asyncio.TimeoutError:
                    try:
                        await ws.send('ping')
                    except Exception as e:  # noqa: BLE001
                        reason = '心跳发不出去(连接已断): %r' % e
                        break
                    continue
                except Exception as e:  # noqa: BLE001 ★ 以前直接 break, 一行日志都没有
                    reason = '连接断开: %r' % e
                    break
                if _handle_message(raw, task_id, on_file, on_terminal):
                    return
        finally:
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass

    asyncio.run(_run())
    return reason


def _watch_ws_std(url, cookie, task_id, deadline, on_file, on_terminal):
    """没装 websockets 时用标准库实现(同步)。返回 '' = 正常结束, 其它 = 断开原因。

    2026-12-23: 客户那次任务就是死在这里 —— 「已连上事件流」之后 193 秒
    **一行日志都没有**地退出了(下面那个 except: break 把原因吞了),
    任务被判「没收到产物事件」, 白建一次单。现在: 记下断开原因 + 交给上层重连。
    """
    headers = {}
    cookie = str(cookie or '').strip()
    if cookie:
        headers['Cookie'] = cookie
    ws = _StdWS(url, headers, timeout=PING_EVERY)
    reason = ''
    try:
        end = time.time() + deadline
        while time.time() < end:
            try:
                raw = ws.recv()
            except socket.timeout:
                try:
                    ws.send('ping')
                except Exception as e:  # noqa: BLE001
                    reason = '心跳发不出去(连接已断): %r' % e
                    break
                continue
            except Exception as e:  # noqa: BLE001 ★ 以前直接 break, 一行日志都没有
                reason = '连接断开: %r' % e
                break
            if _handle_message(raw, task_id, on_file, on_terminal):
                return ''
    finally:
        ws.close()
    return reason


# ── 整条通道 ────────────────────────────────────────────────────────
def run_task_ws(client, workflow_id, graph, prompt, instance_type='plus',
                identify='', cookie='', dest_dir='', deadline_sec=DEADLINE_SEC,
                log=None, task_id=''):
    """厂商同款整条通道: 建单 -> 取 WS 地址 -> 收事件 -> 下原件。

    返回 {'task_id', 'files', 'meta', 'terminal', 'error'}。
    """
    log = log or (lambda *a, **k: None)
    files_meta = []
    terminal = {}

    if not task_id:
        # 建单前清掉这个号上的旧任务(RH 每号只留 ~10 条, 第 11 条建单直接被拒
        #   CREATE_MAX_TASKS_LIMIT): 卡死超 1 小时的 → cancel+delete, 已终态只留最近 3 条。
        # 网页内部接口那条路建单前就有这一步(ai_rb.py), WS 通道原来漏了 ——
        #   事件流异常拿不到 task_id 时那条任务删不掉, 越堆越多迟早建不了单。
        try:
            swept = client.purge_account_tasks(3600, 3)
            if swept.get('stale') or swept.get('removed'):
                log('实时事件通道: 建单前清理: 删掉卡死任务 %d 条, 历史任务 %d 条'
                    % (swept.get('stale'), swept.get('removed')))
        except Exception as e:
            log('实时事件通道: 建单前清理失败(忽略): %r' % e)
        # 先把工作流内容存进 RH(厂商同款 create -> setContent -> getContent -> create;
        # 不存这一步 RH 会回 WORKFLOW_NOT_SAVED_OR_NOT_RUNNING)
        try:
            client.save_workflow_content(workflow_id, graph, prompt)
            log('实时事件通道: 工作流内容已存')
        except Exception as e:  # noqa: BLE001
            log('实时事件通道: 存工作流内容失败(%r), 继续建单' % e)
        try:
            result = client.submit_workflow(workflow_id, prompt,
                                            instance_type=instance_type, graph=graph)
        except Exception as e:  # noqa: BLE001
            log('实时事件通道: 建单失败(%r)' % e)
            return {'task_id': '', 'files': [], 'meta': [], 'error': '建单失败: %r' % e}
        task_id = str(result.get('task_id') or '')
        client_id = str(result.get('client_id') or '')
        ws_url = str(result.get('ws_url') or '')
    else:
        client_id = ''
        ws_url = ''
    if not task_id:
        return {'task_id': '', 'files': [], 'meta': [], 'error': '建单失败'}
    log('实时事件通道: 已建单 task_id=%s(网页通道, 0 消耗)' % task_id)

    # /task/connect 给实时事件地址(厂商同款: 建单之后才有 netWssSvc)
    #   2026-12-24: 边等边看任务状态 —— 任务已经终态就别再干等了(原来死等 61 秒),
    #   直接把 RH 那边真正的失败原因(exception_type / 节点 / 报错)带出来。
    #   实测(2026-12-23 客户那条): 等满 61 秒时, RH 上那条任务早已 FAILED,
    #   而 FAILED 是退积分机关**故意**制造的 → 成片其实已经在实例 temp/ 里了。
    _TERMINAL = ('FAILED', 'FAILURE', 'CANCELLED', 'ABORT',
                 'SUCCESS', 'COMPLETED', 'FINISHED', 'DONE')
    failure = {}
    state = ''
    for _i in range(20):
        if ws_url:
            break
        time.sleep(3)
        ws_url = client.task_progress_connect(workflow_id, client_id)
        if ws_url:
            break
        if _i % 3 == 2:          # 每 9 秒查一次任务状态就够, 别把 RH 打太狠
            try:
                failure = client.task_failure_detail(task_id) or {}
            except Exception:  # noqa: BLE001
                failure = {}
            state = str(failure.get('state') or '')
            if state and state.upper() in _TERMINAL:
                log('实时事件通道: RH 上任务已终态(%s), 不再等事件地址' % state)
                break
    if not ws_url:
        if not failure:
            try:
                failure = client.task_failure_detail(task_id) or {}
            except Exception:  # noqa: BLE001
                failure = {}
        state = str(failure.get('state') or state or '')
        extra = ''
        if state:
            extra += ' | RH上任务状态=%s' % state
        msg = str(failure.get('message') or '')
        if msg:
            extra += ' | 失败原因=%s' % msg[:200]
            if failure.get('node_name'):
                extra += '(节点 %s)' % str(failure.get('node_name'))[:120]
        return {'task_id': task_id, 'files': [], 'meta': [],
                'failure': failure,
                'error': 'RH 没给实时事件地址(netWssSvc 为空)%s' % extra}
    log('实时事件通道: 已连上事件流')

    def on_file(items):
        files_meta.extend(items)
        for item in items:
            cos = str(item.get('cos_url') or '')
            folder = ''
            if '/temp/' in cos:
                folder = ' /temp/(无水印原件)'
            elif '/output/' in cos:
                folder = ' /output/(RH 会加水印)'
            log('实时事件通道: 收到产物 node=%s type=%s kind=%s %s%s'
                % (str(item.get('node') or '-'), str(item.get('type') or '-'),
                   str(item.get('kind') or '-'),
                   str(item.get('filename'))[:110], folder))

    def on_terminal(mtype, data):
        terminal['type'] = mtype
        terminal['node'] = str(data.get('node_id') or data.get('node') or '')
        terminal['message'] = str(data.get('exception_message') or '')[:200]
        log('实时事件通道: 任务终局 %s(node=%s) %s'
            % (mtype, terminal['node'], terminal['message']))

    # ── 事件流: 断了要**说清楚** + 自动重连(2026-12-23) ──
    #   实测故障: 客户那次日志里「已连上事件流」之后 193 秒一行日志都没有地退出了
    #   (标准库实现里 except Exception: break 把原因吞了)→ 任务被判「没收到产物事件」,
    #   白建一次单。现在: 断开立刻打日志 + 自动重连(重连要**重新取一次** netWssSvc 地址)。
    use_lib = True
    try:
        import websockets  # noqa: F401
    except ImportError:
        use_lib = False
        log('实时事件通道: 没装 websockets, 用标准库实现')
    ws_deadline = time.time() + deadline_sec
    reconnects = 0
    max_reconnects = 3
    while True:
        remain = int(ws_deadline - time.time())
        if remain <= 0:
            log('实时事件通道: 事件流时限已到, 不再等了')
            break
        reason = ''
        try:
            if use_lib:
                reason = _watch_ws_lib(ws_url, cookie, task_id, remain, on_file, on_terminal)
            else:
                reason = _watch_ws_std(ws_url, cookie, task_id, remain, on_file, on_terminal)
        except Exception as e:  # noqa: BLE001
            reason = '事件流异常: %r' % e
        if not reason:
            log('实时事件通道: 事件流已结束(拿到终局或成片)')
            break
        if files_meta or terminal:
            log('实时事件通道: 事件流断开(%s), 但已经拿到产物/终局, 不用重连' % reason)
            break
        if time.time() >= ws_deadline:
            log('实时事件通道: 事件流断开(%s), 已到总时限, 不再重连' % reason)
            break
        if reconnects >= max_reconnects or not client_id:
            log('实时事件通道: 事件流断开(%s), 放弃重连(已重连 %d 次)' % (reason, reconnects))
            break
        reconnects += 1
        log('实时事件通道: 事件流断开(%s), 第 %d 次重连…' % (reason, reconnects))
        new_url = ''
        try:
            new_url = client.task_progress_connect(workflow_id, client_id)
        except Exception as e:  # noqa: BLE001
            log('实时事件通道: 重连取地址失败(%r), 沿用旧地址' % e)
        if new_url:
            ws_url = new_url
        time.sleep(3)

    picked = pick_primary(files_meta, graph)
    if not picked:
        return {'task_id': task_id, 'files': [], 'meta': files_meta,
                'terminal': terminal, 'error': '没收到产物事件'}

    access_key = ''
    try:
        from urllib.parse import parse_qs, urlparse
        access_key = (parse_qs(urlparse(ws_url).query).get('Rh-Comfy-Auth')
                      or [''])[0]
    except Exception:  # noqa: BLE001
        access_key = ''
    if not access_key:
        try:
            access_key = client.comfy_access_key(task_id) or ''
        except Exception:  # noqa: BLE001
            access_key = ''

    from . import paths
    from .rb_client import download_file
    dest = str(dest_dir or '').strip() or paths.downloads_dir()
    try:
        os.makedirs(dest, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass

    saved = []
    for candidate in picked:
        urls = original_urls(candidate)
        if not urls:
            urls = [view_url(candidate, access_key, identify)]
        for url in urls:
            name = ''
            try:
                from urllib.parse import urlparse
                name = os.path.basename(urlparse(url).path)
            except Exception:  # noqa: BLE001
                name = ''
            name = name or str(candidate.get('filename') or '') or 'rb_out.mp4'
            target = os.path.join(dest, name)
            try:
                download_file(url, target)
                size = os.path.getsize(target)
                if size <= 0:
                    continue
                folder = ('temp' if '/temp/' in url
                          else ('output' if '/output/' in url else '?'))
                log('实时事件通道: 原件已下载 %s (%.1fMB) 来源目录=%s%s'
                    % (target, size / 1048576.0, folder,
                       '(temp = 无水印原件)' if folder == 'temp'
                       else ('(output = RH 会加水印)' if folder == 'output' else '')))
                saved.append(target)
                break
            except Exception as e:  # noqa: BLE001
                log('实时事件通道: 下载失败(%r), 换下一个地址' % e)
    return {'task_id': task_id, 'files': saved, 'meta': files_meta,
            'terminal': terminal}

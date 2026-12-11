# -*- coding: utf-8 -*-
"""fsg 本地画布服务 —— 1:1 复刻 infinite-canvas 的本地服务契约。

前端是 1.2.6 内嵌的 infinite-canvas(第三方开源, ui/canvas/assets),
它只认 11 个 /api/* 路由 + /workspace/* 静态资源 —— 契约见 canvas_api.py。
少任何一个路由,画布页就是白屏/一堆乱码(前端直接 new Error(o.error))。

只监听 127.0.0.1;与老客户端零关联;视频/图片落到 fsg 自己的豆包通道。
"""
import json
import mimetypes
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import canvas_api
from . import paths

PORTS = (17371, 18888, 23210, 8188)
WORKSPACE = '/workspace'
API = '/api'
PROTOCOL_VERSION = '2025-06-18'


def canvas_dir() -> str:
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    d = os.path.join(root, 'ui', 'canvas')
    return d if os.path.isdir(d) else paths.canvas_dir()


def free_port() -> int:
    for p in PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(('127.0.0.1', p)); s.close(); return p
        except OSError:
            try:
                s.close()
            except Exception:
                pass
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0)); p = s.getsockname()[1]; s.close(); return p


class CanvasHandler(BaseHTTPRequestHandler):
    server_version = 'fsg-canvas/1.0'
    root = ''

    def log_message(self, fmt, *args):
        pass

    # ── 基础 ───────────────────────────────────────────────────────────────
    def _send(self, code, body=b'', ctype='application/octet-stream', extra=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'),
                   'application/json; charset=utf-8')

    def _err(self, code=400, msg=''):
        """错误体必须是 {"error": "<文案>"} —— 前端 new Error(o.error), 对象会变 [object Object]。"""
        self._json({'error': str(msg or '该操作不存在。')}, code)

    def _api(self, method, path, query=None, body=None):
        """调 canvas_api, 把业务异常转成 {"error": msg} + 状态码。"""
        try:
            _status, obj = canvas_api.call(method, path, query, body)
        except canvas_api.CanvasApiError as e:
            return self._err(e.code, e.msg)
        except Exception as e:
            return self._err(500, '画布本地服务出错: %s' % e)
        return self._json(obj)

    def _raw(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    def _body(self):
        raw = self._raw()
        try:
            return json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            return {}

    def _has(self, rel):
        """这个相对路径在 root 里是不是真文件(防目录穿越)。"""
        full = os.path.normpath(os.path.join(self.root, rel.lstrip('/') or 'index.html'))
        try:
            if os.path.commonpath([os.path.abspath(full), self.root]) != self.root:
                return None
        except ValueError:
            return None
        return full if os.path.isfile(full) else None

    def _file(self, rel):
        rel = rel.lstrip('/') or 'index.html'
        full = os.path.normpath(os.path.join(self.root, rel))
        # 目录穿越防护: 必须真的在 root 里面(同前缀的兄弟目录也算越界)
        try:
            inside = os.path.commonpath([os.path.abspath(full), self.root]) == self.root
        except ValueError:
            inside = False
        if not inside:
            return self._send(403, b'forbidden', 'text/plain')
        if not os.path.isfile(full):
            return self._send(404, b'not found', 'text/plain')
        ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'application/json'):
            ctype += '; charset=utf-8'
        with open(full, 'rb') as f:
            self._send(200, f.read(), ctype)

    # ── 路由 ───────────────────────────────────────────────────────────────
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        port = self.server.server_address[1]
        if p == '/health':
            return self._json({'ok': True, 'status': 'ok'})
        if p == '/config':
            return self._json({'ok': True, 'protocolVersion': PROTOCOL_VERSION,
                                'url': 'http://127.0.0.1:%d' % port})
        if p == '/config.js':
            return self._send(200, config_js(port), 'application/javascript; charset=utf-8')
        if p.startswith(WORKSPACE + '/'):
            rel = p[len(WORKSPACE) + 1:]
            if rel in ('index.html', ''):
                return self._send(200, canvas_index_html().encode('utf-8'),
                                  'text/html; charset=utf-8')
            return self._file(rel)
        if p.startswith(API + '/assets/'):
            return self._asset(p[len(API + '/assets/'):])
        if p.startswith(API + '/'):
            return self._api('GET', p[len(API):], _query(u))
        if p == '/':
            return self._send(302, b'', 'text/plain', {'Location': WORKSPACE + '/index.html'})
        # 前端路由(SPA 深链, 如 /canvas/<projectId>?mode=recent)一律回 index.html,
        # 否则刷新/收藏这个地址就是 404 —— 画布直接打不开。
        # 带扩展名的(= 静态资源)不回退, 写错的资源路径要看得见 404。
        if self._has(p):
            return self._file(p)
        if '.' not in os.path.basename(p):
            return self._send(200, canvas_index_html().encode('utf-8'),
                              'text/html; charset=utf-8')
        return self._send(404, b'not found', 'text/plain')

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        if p == API + '/assets':
            return self._save_asset()
        if p.startswith(API + '/'):
            return self._api('POST', p[len(API):], _query(u), self._body())
        return self._send(404, b'not found', 'text/plain')

    def do_PUT(self):
        u = urlparse(self.path)
        p = u.path
        if p.startswith(API + '/'):
            return self._api('PUT', p[len(API):], _query(u), self._body())
        return self._err(404, '该操作不存在。')

    # ── 参考素材 ───────────────────────────────────────────────────────────
    def _save_asset(self):
        raw = self._raw()
        try:
            out = canvas_api.save_asset(raw, self.headers.get('Content-Type') or '')
        except canvas_api.CanvasApiError as e:
            return self._err(e.code, e.msg)
        return self._json(out)

    def _asset(self, aid):
        path = canvas_api.asset_path(aid)
        if not path:
            return self._send(404, b'not found', 'text/plain')
        ctype = mimetypes.guess_type(path)[0] or 'application/octet-stream'
        with open(path, 'rb') as f:
            self._send(200, f.read(), ctype)

def _query(u):
    """query string → dict(取第一个值)。"""
    return {k: v[0] for k, v in parse_qs(u.query).items() if v}


def canvas_index_html() -> str:
    """画布首页 + 1:2.6 的 chunk 注入脚本(激活画布自带的"办公"工具)。"""
    from . import prompts_126 as _P126
    p = os.path.join(canvas_dir(), 'index.html')
    try:
        html = open(p, 'r', encoding='utf-8', errors='replace').read()
    except Exception:
        html = '<!doctype html><meta charset="utf-8">'
    if '__dbaiDolaPublicRequire' not in html:
        html = html.replace('</body>', '<script>%s</script>\n</body>' % _P126.CANVAS_CHUNK_JS)
    return html


def config_js(port: int) -> str:
    return ("// fsg 无限画布运行时配置(1:1 复刻 AI视频管家 1.2.6 的 canvas/config.js)\n"
            "window.__CANVAS_CONFIG__ = {\n"
            "  apiBase: '%s',\n  workspace: '%s',\n  localProxy: '%s/proxy/local',\n"
            "  appName: 'AI视频管家 · 无限画布',\n  appVersion: '1.2.6',\n"
            "  build: '2026112645',\n  platform: 'doubao'\n};\n"
            "window.__CANVAS_API_BASE__ = '%s';\nwindow.__CANVAS_WORKSPACE__ = '%s';\n"
            % (API, WORKSPACE, '', API, WORKSPACE))


class CanvasServer:
    def __init__(self, root: str = ''):
        self.root = os.path.abspath(root or canvas_dir())
        self.port = free_port()
        self.httpd = None
        self.thread = None

    @property
    def url(self) -> str:
        return 'http://127.0.0.1:%d%s/index.html' % (self.port, WORKSPACE)

    def start(self) -> dict:
        if self.httpd is not None:
            return {'ok': True, 'url': self.url, 'port': self.port}
        if not os.path.isdir(self.root):
            raise RuntimeError('画布前端未就绪: %s' % self.root)
        handler = type('H', (CanvasHandler,), {'root': self.root})
        self.httpd = CanvasHTTPServer(('127.0.0.1', self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return {'ok': True, 'url': self.url, 'port': self.port, 'root': self.root}

    def stop(self):
        if self.httpd is not None:
            try:
                self.httpd.shutdown(); self.httpd.server_close()
            except Exception:
                pass
        self.httpd = None
        self.thread = None
        return {'ok': True}


class CanvasHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        """客户端中途断开(画布 bundle 2.2MB, 关页面就断)不算错误, 别刷栈。"""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


_server = None


def server() -> CanvasServer:
    global _server
    if _server is None:
        _server = CanvasServer()
    return _server


def start() -> dict:
    return server().start()


def stop() -> dict:
    return server().stop()


def url() -> str:
    return server().url

# -*- coding: utf-8 -*-
"""fsg 独立浏览器会话 —— 与老客户端的账号池 / profile / 任务完全隔离。

1.2.6 的做法(照搬): 每个账号一个**独立 Chrome profile 目录** + 独立调试端口,
账号之间互不共享 cookie/localStorage;登录态、Cookie、指纹全部从本会话里取。

本模块与老客户端的 `app/engine/manager.py` **零交集**:
  · profile 目录: ~/.doubaoclient/fsg/profiles/<account_key>
  · 调试端口:    本模块自己分配空闲端口
  · 账号记录:    只写 fsg_accounts
  · 任务记录:    只写 fsg_tasks / fsg_task_*
"""
import json
import os
import queue
import random
import socket
import subprocess
import threading
import time

from . import consts as C
from . import log as LOG
from . import cookies as CK
from . import paths
from . import tools

# 登录态探测(与 1.2.6 的注入脚本同逻辑)
# ⚠ 2026-12-05: 这段是**逐字**照搬原版 AI.exe 里的 JS(原版登录窗口的判定脚本),
#   只多加了 qr / loginDialog 两个字段(用来自动点开登录弹窗、找二维码)。
JS_LOGIN_STATE = r"""
(() => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden';
  const avatar = [...document.querySelectorAll('img[data-testid="chat_header_avatar_button"]')]
      .filter(visible);
  const name = avatar.length === 1
      ? avatar[0].parentElement?.querySelector(':scope > div > div > span') : null;
  const nickname = visible(name) ? (name.innerText || '').trim() : '';
  const loggedOut = [...document.querySelectorAll('button')].some(e =>
      visible(e) && /^(登录|Log in|Sign in)$/i.test((e.innerText || '').trim()));
  const verification = [...document.querySelectorAll('iframe')].some(e =>
      visible(e) && /captcha|verify/i.test(e.src || ''))
    || [...document.querySelectorAll('[role="dialog"]')].some(e =>
      visible(e) && /verify (?:you|your)|security verification|人机验证|安全验证/i.test(e.innerText || ''));
  // 原版: 页面本身报错(豆包服务挂了)也要认出来
  const pageTexts = [], walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while (node = walker.nextNode()) {
    const parent = node.parentElement;
    if (visible(parent) && !parent.closest('script,style,noscript,[hidden],[aria-hidden="true"],'
        + '[data-testid="receive_message"],[data-testid="chat_input"]')) pageTexts.push(node.textContent);
  }
  const unavailable = /This page is temporarily unavailable|Something went wrong/
      .test(pageTexts.join(' '));
  // 扫码二维码: 登录弹窗里的 qrcode 元素(豆包/飞书 App 扫这个)
  const qr = [...document.querySelectorAll('canvas, img, svg, div')].some(e => {
      if (!visible(e)) return false;
      const r = e.getBoundingClientRect();
      if (r.width < 100 || r.width > 300 || r.height < 100 || r.height > 300) return false;
      const cls = ((e.className || '') + ' ' + (e.id || '') + ' ' + (e.getAttribute('src') || '')).toString();
      return /qrcode|qr-code/i.test(cls);
  });
  return {url: location.href, loggedIn: avatar.length === 1 && nickname !== '',
          loggedOut, nickname, verification, unavailable, qr,
          loginDialog: !!([...document.querySelectorAll('[role="dialog"]')]
              .find(e => visible(e) && /扫码登录|手机号登录|一键登录/.test(e.innerText || '')))};
})()
"""

# 点开「登录」按钮 —— 二维码在登录弹窗里, 不点开就没有二维码
JS_CLICK_LOGIN = r"""
(() => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden';
  // 2026-12-05 实测今天的豆包页: 登录按钮 = button[data-testid="to_login_button"]「登录」
  const byId = document.querySelector('[data-testid="to_login_button"]');
  if (byId && visible(byId)) { byId.click(); return true; }
  const btn = [...document.querySelectorAll('button,[role="button"]')].find(e =>
      visible(e) && /^(登录|Log in|Sign in)$/i.test((e.innerText || '').trim()));
  if (!btn) return false;
  btn.click();
  return true;
})()
"""

# 原对话的消息列表渲染好了没(打开 /chat/<id> 后要等)
JS_CONV_READY = r"""
(() => {
  const msgs = document.querySelectorAll('[data-testid="message_content"]');
  const input = [...document.querySelectorAll('textarea,[contenteditable="true"]')];
  return msgs.length > 0 || input.length > 0;
})()
"""

JS_SET_COOKIES = r"""
((pairs) => {
  for (const [k, v] of pairs) {
    document.cookie = k + '=' + v + '; domain=.doubao.com; path=/; max-age=2592000';
  }
  return document.cookie.length;
})
"""


def free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


class SessionError(Exception):
    pass


# 只有登录后才会有的 cookie(登出态实测只有 11 个: biz_trace_id/s_v_web_id/ttwid 等)
SESSION_COOKIES = ('msToken', 'sessionid', 'sessionid_ss')


def is_nav_error(e) -> bool:
    """是不是「页面正在跳转」导致的执行上下文销毁。

    飞书一键登录是 OAuth: 点下去之后页面会跳, 此刻任何 page.evaluate 都会抛
    「Execution context was destroyed」—— 老代码没兜住, 登录流程直接崩。
    """
    msg = '%s %s' % (type(e).__name__, e)
    return any(k in msg for k in (
        'Execution context was destroyed', 'Target closed', 'Target page, context',
        'navigating and changing the document', 'Cannot find context',
        'Page closed', 'has been closed'))


def _has_session_cookie(cookies: dict) -> bool:
    """cookie 里出现会话标记 → 已登录(DOM 判不出来时的兜底)。"""
    for k in SESSION_COOKIES:
        if (cookies or {}).get(k):
            return True
    return False

class Session:
    """一个账号一条独立浏览器会话。

    ⚠ **Playwright 同步 API 是线程绑定的**: sync_playwright() 创建的对象只能在
    创建它的那个线程里用。pywebview 每次调 bridge 方法都换一个线程 →
    不锁线程就报 "cannot switch to a different thread (which happens to have exited)"。
    所以每个会话有**自己的工作线程**, 所有碰 page/_ctx/_pw 的代码都跑在它上面。
    """

    def __init__(self, account_key: str, headless: bool = False,
                 chrome_path: str = '', profile_dir: str = ''):
        self._lock = threading.Lock()
        self.key = account_key or 'default'
        self.headless = headless
        self.chrome_path = chrome_path or tools.find_chrome()
        self.profile_dir = profile_dir or paths.profiles_dir(self.key)
        self.port = free_port()
        self._pw = None
        self._ctx = None
        self._page = None
        self._proc = None
        self._q = queue.Queue()
        self._worker = None
        self._worker_ready = threading.Event()
        # 关窗口的信号: 所有轮询循环(等扫码/等二维码/等按钮)每一步都看它,
        # 这样 stop() 能在**任何**时刻立刻把等待打断(否则关窗口会排在 180 秒等待后面)
        self._stopped = False

    # ── 工作线程 ───────────────────────────────────────────────────────────
    def _ensure_worker(self):
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker_ready.clear()
                self._worker = threading.Thread(target=self._worker_loop, daemon=True,
                                               name='fsg-browser-%s' % self.key)
                self._worker.start()
        if not self._worker_ready.wait(30):
            raise SessionError('浏览器会话线程启动超时')

    def _worker_loop(self):
        self._worker_ready.set()
        while True:
            item = self._q.get()
            if item is None:            # 退出信号
                break
            fn, args, kwargs, ev, box = item
            try:
                box['r'] = fn(*args, **kwargs)
            except BaseException as e:   # noqa: BLE001 传回调用方
                box['e'] = e
            finally:
                ev.set()

    def run(self, fn, *args, **kwargs):
        """把闭包放到本会话的工作线程上执行, 返回结果。

        用法: sess.run(lambda: BR.send_via_ui(sess.page, text))
        —— 凡是碰 page/_ctx/_pw 的代码都必须这么包。
        """
        if threading.current_thread() is self._worker:
            # 已经在工作线程上 → 直接跑(否则自己等自己 → 死锁)
            return fn(*args, **kwargs)
        self._ensure_worker()
        ev = threading.Event()
        box = {}
        self._q.put((fn, args, kwargs, ev, box))
        if not ev.wait(900):
            raise SessionError('浏览器会话操作超时(15 分钟)')
        if 'e' in box:
            raise box['e']
        return box.get('r')

    # ── 生命周期 ───────────────────────────────────────────────────────────
    def bring_to_front(self) -> bool:
        """把浏览器窗口拉到最前(用户切回本软件看提示时, 再点一次就能拉回来)。"""
        try:
            self.run(lambda: self.page.bring_to_front())
            return True
        except Exception as e:
            LOG.warn('browser', '窗口置前失败', error=str(e)[:120])
            return False

    def start(self):
        # 自检/打包机上不许起浏览器(Windows runner 上会挂 180s 等登录)
        if os.environ.get('FSG_NO_BROWSER'):
            raise SessionError('自检模式: 已禁用浏览器会话')
        self._stopped = False
        self.run(self._start_impl)
        self.bring_to_front()      # 登录窗口直接弹到最前
        return self

    def _start_impl(self):
        if self._ctx is not None:
            return self
        if not self.chrome_path:
            raise SessionError('未检测到 Google Chrome，请安装后重试；账号和原任务已保留')
        os.makedirs(self.profile_dir, exist_ok=True)
        try:
            from playwright.sync_api import sync_playwright
        except Exception as e:
            raise SessionError('浏览器组件不可用: %s' % e)
        self._pw = sync_playwright().start()
        args = [
            '--remote-debugging-port=%d' % self.port,
            '--disable-blink-features=AutomationControlled',
            '--disable-infobars',
            '--no-first-run',
            '--no-default-browser-check',
        ]
        LOG.info('browser', '启动 Chrome', profile=self.profile_dir, port=self.port,
                 chrome=self.chrome_path, key=self.key)
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                user_data_dir=self.profile_dir,
                executable_path=self.chrome_path,
                headless=self.headless,
                args=args,
                viewport={'width': 1440, 'height': 900},
            )
        except Exception as e:
            self._stop_impl()
            LOG.err('browser', 'Chrome 启动失败', profile=self.profile_dir, exc=e)
            raise SessionError('账号网页启动失败：%s' % e)
        self._ctx.set_default_timeout(30000)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self

    def stop(self):
        # 先置位: 正在等扫码/等二维码的循环立刻退出, worker 空出来才能真正关窗口
        self._stopped = True
        try:
            self.run(self._stop_impl)
        except Exception:
            self._stop_impl()
        # 关完窗口把工作线程也收掉(否则每次登录/关闭都漏一个常驻线程)
        # 下次 start() 时 _ensure_worker 会按需再起一个
        try:
            self._q.put(None)
        except Exception:
            pass

    def _stop_impl(self):
        for closer in (getattr(self._ctx, 'close', None),
                       getattr(self._pw, 'stop', None)):
            try:
                if closer:
                    closer()
            except Exception:
                pass
        self._ctx = None
        self._pw = None
        self._page = None

    @property
    def page(self):
        """⚠ 只能在**工作线程**里用(Playwright 同步 API 线程绑定)。

        别的线程要用就跑 sess.run(lambda: ...)。
        """
        if self._page is None:
            raise SessionError('浏览器会话未启动')
        return self._page

    # ── 页面操作 ───────────────────────────────────────────────────────────
    def open_chat(self, timeout_ms: int = 30000):
        return self.run(self._open_chat_impl, timeout_ms)

    def _open_chat_impl(self, timeout_ms: int = 30000):
        """打开豆包聊天页(1.2.6: https://www.doubao.com/chat/)。"""
        if '/doubao.com' not in (self.page.url or ''):
            LOG.info('browser', '打开豆包聊天页')
            try:
                self.page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded',
                               timeout=timeout_ms)
            except Exception as e:
                # 页面正在跳转(OAuth 回跳)时 goto 会抛 —— 不该把整个登录流程带崩
                if not is_nav_error(e):
                    raise
                LOG.warn('browser', '打开聊天页时页面在跳转, 继续', error=str(e)[:120])
        self.wait_login_button(20)
        st = self.login_state()
        LOG.info('browser', '豆包页面就绪', url=(self.page.url or '')[:120],
                 logged_in=bool(st.get('loggedIn')), pages=st.get('pages'),
                 cookies=st.get('cookies'), qr=bool(st.get('qr')),
                 dialog=bool(st.get('loginDialog')))
        return self.page

    def open_conversation(self, conversation_id: str, timeout_ms: int = 30000):
        self.start()
        self.run(self._open_conversation_impl, conversation_id, timeout_ms)
        # 等消息列表渲染出来(调用线程轮询, 不占 worker)
        deadline = time.time() + 20
        while time.time() < deadline and not self._stopped:
            try:
                if self.run(lambda: self.page.evaluate(JS_CONV_READY)):
                    break
            except Exception:
                pass
            time.sleep(0.5)
        return self.page

    def _open_conversation_impl(self, conversation_id: str, timeout_ms: int = 30000):
        """打开原对话(1.2.6: 「继续检查原对话」/「在原对话确认生成」都要先回到原对话)。"""
        cid = str(conversation_id or '').strip()
        if not cid:
            raise SessionError('缺少原对话 id')
        self.page.goto('https://www.doubao.com/chat/%s' % cid,
                       wait_until='domcontentloaded', timeout=timeout_ms)
        return self.page

    def read_last_reply(self) -> dict:
        """读原对话最后一条 assistant 回复(只读)。"""
        from . import browser as BR
        return self.run(lambda: BR.read_last_reply(self.page))

    def click_confirm(self, labels=None) -> dict:
        """在页面上点确认(办公交互块/素材授权卡片)。"""
        from . import browser as BR
        return self.run(lambda: BR.click_confirm(self.page, labels))

    def install_confirmation_service(self) -> dict:
        """把素材授权服务抓出来(1.2.6 同款, rspack 兼容版)。"""
        from . import browser as BR
        r = self.run(lambda: BR.grab_confirmation_service(self.page))
        if r.get('ok'):
            LOG.info('browser', '素材授权服务就位', via=r.get('via'))
        return r

    def wait_login_button(self, timeout_s: float = 20.0):
        """等 SPA 渲染出「登录」按钮(页面是 domcontentloaded 就返回的, 按钮要等 hydration)。

        已登录的账号没有登录按钮 —— 立刻返回, 不能让每次提交都白等。
        轮询在**调用线程**上, 每步只占 worker 一小会儿(否则关不掉窗口)。
        """
        deadline = time.time() + timeout_s
        while time.time() < deadline and not self._stopped:
            try:
                st = self.run(lambda: self.page.evaluate(JS_LOGIN_STATE))
                if isinstance(st, dict) and (st.get('loggedIn') or st.get('loggedOut')):
                    return True
            except Exception:
                pass
            time.sleep(0.4)
        return False

    def ensure_login_dialog(self, timeout_s: float = 30.0) -> dict:
        """把登录弹窗点开 —— 扫码二维码在弹窗里, 不点开用户根本扫不了。

        已登录就直接返回(不点任何东西)。
        状态不明(登录按钮还没渲染 / 探测失配)最多等 8 秒, 不能把每次提交都拖住。
        轮询在**调用线程**上(每步只占 worker 一小会儿) → 关窗口能随时打断。
        """
        start = time.time()
        deadline = start + timeout_s
        st = self.login_state()
        while time.time() < deadline and not self._stopped:
            if st.get('loggedIn'):
                return st
            if st.get('loggedOut'):
                try:
                    clicked = bool(self.run(lambda: self.page.evaluate(JS_CLICK_LOGIN)))
                except Exception:
                    clicked = False
                if clicked:
                    st = self._wait_qr()
                    st['clicked'] = True
                    self.bring_to_front()   # 二维码弹窗要看得见
                    LOG.info('browser', '登录弹窗已打开', qr=bool(st.get('qr')),
                             dialog=bool(st.get('loginDialog')))
                    return st
            elif time.time() - start > 8:
                return st          # 状态不明: 别干等
            time.sleep(0.6)
            st = self.login_state()
        return st

    def _wait_qr(self, timeout_s: float = 40.0) -> dict:
        """等二维码真的渲染出来(调用线程轮询)。

        ⚠ 弹窗比二维码快(弹窗立刻开, 二维码要等服务端下 token 再画 SVG)——
        所以这里只认 qr, 不能拿 loginDialog 当"好了"(否则必然漏掉二维码)。
        """
        deadline = time.time() + timeout_s
        st = self.login_state()
        while time.time() < deadline and not self._stopped:
            st = self.login_state()
            if st.get('qr'):
                return st
            time.sleep(0.5)
        return st

    def login_state(self) -> dict:
        return self.run(self._login_state_impl)

    def _login_state_impl(self) -> dict:
        """登录态 + 昵称 + 是否在验证页。

        ⚠ **所有标签页都看**: 飞书一键登录是 OAuth 流程, 可能在**新标签页/弹窗**里完成,
        只盯着主页面会永远等不到登录成功(2026-12-05 用户实测就是这个现象)。

        DOM 判不出来时退到 cookie 判定(msToken/sessionid 只有登录后才有)。
        """
        pages = []
        try:
            pages = list(self._ctx.pages) if self._ctx else []
        except Exception:
            pages = []
        if self._page is not None and self._page not in pages:
            pages.insert(0, self._page)
        best = None
        for pg in pages:
            try:
                r = pg.evaluate(JS_LOGIN_STATE)
            except Exception:
                continue
            if not isinstance(r, dict):
                continue
            if r.get('loggedIn'):
                r['page_url'] = pg.url
                r['pages'] = len(pages)
                return r
            if best is None:
                best = r
        st = best or {'loggedIn': False, 'loggedOut': True, 'nickname': '',
                      'verification': False, 'unavailable': False}
        ck = self._cookies_impl()
        if not st.get('loggedIn') and _has_session_cookie(ck):
            st['loggedIn'] = True
            st['by_cookie'] = True
            st['loggedOut'] = False
        st['pages'] = len(pages)
        st['cookies'] = len(ck)
        st['page_urls'] = [str(p.url or '')[:120] for p in pages[:4]]
        return st

    def wait_login(self, timeout_s: float = 180.0, poll_s: float = 1.5) -> dict:
        """等用户扫码登录。返回登录态字典; 超时抛错。

        ⚠ 轮询在**调用线程**上, 每步只占 worker 一小会儿 ——
        否则这 180 秒会把 worker 独占住, 「关闭登录窗口」永远排在后面进不去
        (2026-12-05 用户实测: 点关闭没反应)。
        每 5 秒落一条进度日志 —— 用户报障时贴这段日志就能看出卡在哪一步。
        """
        deadline = time.time() + timeout_s
        last_log = 0.0
        n = 0
        while time.time() < deadline:
            if self._stopped:
                raise SessionError('登录窗口已关闭')
            st = self.login_state()
            n += 1
            if st.get('loggedIn'):
                LOG.info('browser', '扫码登录成功', nickname=st.get('nickname') or '',
                         pages=st.get('pages'), cookies=st.get('cookies'),
                         by_cookie=bool(st.get('by_cookie')))
                return st
            if time.time() - last_log >= 5:
                last_log = time.time()
                LOG.info('browser', '等待扫码登录',
                         elapsed='%ds' % int(timeout_s - (deadline - time.time())),
                         pages=st.get('pages'), cookies=st.get('cookies'),
                         logged_out=bool(st.get('loggedOut')),
                         verification=bool(st.get('verification')),
                         unavailable=bool(st.get('unavailable')),
                         qr=bool(st.get('qr')),
                         urls=';'.join(st.get('page_urls') or [])[:200])
            time.sleep(poll_s)
        st = self.login_state()
        LOG.warn('browser', '扫码登录超时', waited='%ds' % int(timeout_s), polls=n,
                 pages=st.get('pages'), cookies=st.get('cookies'),
                 cookie_names=','.join(sorted(self.cookies().keys()))[:400])
        raise SessionError('扫码登录失败: 等待登录超时(%ds)' % int(timeout_s))

    def inject_cookies(self, cm: dict):
        return self.run(self._inject_cookies_impl, cm)

    def _inject_cookies_impl(self, cm: dict):
        """把 cookie 灌进本会话(用于 Cookie 导入的账号, 不必扫码)。"""
        if not cm:
            return False
        pairs = [[k, v] for k, v in cm.items() if v]
        self.page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded',
                       timeout=30000)
        self.page.evaluate(JS_SET_COOKIES, pairs)
        self.page.reload(wait_until='domcontentloaded')
        return True

    def cookies(self) -> dict:
        return self.run(self._cookies_impl)

    def _cookies_impl(self) -> dict:
        """取本会话的 cookie(name→value)。"""
        out = {}
        try:
            for c in self._ctx.cookies():
                if c and c.get('name'):
                    out[c['name']] = c.get('value') or ''
        except Exception:
            pass
        return out

    def fingerprint(self) -> dict:
        return self.run(self._fingerprint_impl)

    def _fingerprint_impl(self) -> dict:
        """取设备指纹(1.2.6 的 fingerprint.Profile: device_id/web_id/fp/ua/...)。"""
        fp = {'ua': C.UA_CHROME, 'fp': '', 'device_id': '', 'web_id': '',
               'ms_token': '', 's_v_web_id': '', 'web_tab_id': '', 'ttwid': '',
               'screen': '1920x1080', 'platform': 'web', 'lang': 'zh',
               'resolution': '1920x1080', 'version': '3.48.1', 'nonce': '', 'extra': ''}
        try:
            st = self.page.evaluate("""(() => ({
              ua: navigator.userAgent,
              screen: screen.width + 'x' + screen.height,
              lang: (navigator.language || 'zh'),
              platform: navigator.platform || 'web'
            }))()""")
            if isinstance(st, dict):
                fp.update({k: v for k, v in st.items() if v})
        except Exception:
            pass
        cm = self._cookies_impl()
        fp['ms_token'] = cm.get('ms_token', '')
        fp['s_v_web_id'] = cm.get('s_v_web_id', '')
        fp['web_id'] = cm.get('s_v_web_id', '')
        fp['ttwid'] = cm.get('ttwid', '')
        fp['device_id'] = cm.get('device_id', '') or str(random.randint(10**18, 10**19 - 1))
        fp['fp'] = _fingerprint_hash(fp)
        return fp

    def close(self):
        self.stop()


def _fingerprint_hash(fp: dict) -> str:
    import hashlib
    seed = '|'.join(str(fp.get(k) or '') for k in
                    ('ua', 'screen', 'lang', 'platform', 'resolution', 'version'))
    return hashlib.sha256(seed.encode('utf-8')).hexdigest()[:32]


# ── 会话池(每个账号一条, 互不共享) ─────────────────────────────────────────
_sessions = {}
_sessions_lock = threading.Lock()


def get_session(account_key: str, headless: bool = False) -> Session:
    """取(或建)某账号的独立会话。

    ⚠ 必须加锁: 两个线程同时给同一个账号建会话 → 起两个 Chrome 用同一个 profile 目录
      → 后一个启动失败(profile 被锁)。
    """
    key = account_key or 'default'
    with _sessions_lock:
        s = _sessions.get(key)
        if s is None:
            s = Session(key, headless=headless)
            _sessions[key] = s
        return s


def rebind_session(old_key: str, new_key: str) -> bool:
    """把会话从临时 key 挪到账号 id 上。

    扫码登录用的 key 是 'scan_xxx', 登录成功后账号才有 id;
    提交时按**账号 id** 找会话 —— 不挪过去, 提交会开一个没登录的 profile。

    返回是否真的挪动了(挪不动时调用方要留后路: 把 key 存进账号行)。
    """
    with _sessions_lock:
        s = _sessions.pop(old_key, None)
        if s is not None:
            _sessions[new_key] = s
            s.key = new_key
    return s is not None


def drop_session(account_key: str):
    with _sessions_lock:
        s = _sessions.pop(account_key, None)
    if s:
        try:
            s.close()
        except Exception:
            pass


def close_all():
    with _sessions_lock:
        keys = list(_sessions.keys())
    for k in keys:
        drop_session(k)


def session_key_for(account_id) -> str:
    """账号 → 会话 key。

    扫码登录的窗口 key 记在 fsg_accounts.engine_key 里(改挂失败时的兜底),
    没有就用账号 id。**用错 key 会开一个没登录的 profile**。
    """
    try:
        from . import db
        row = db.q1('SELECT engine_key FROM fsg_accounts WHERE id=?', (int(account_id or 0),))
        ek = str(row['engine_key']) if row and row['engine_key'] else ''
        if ek:
            return ek
    except Exception:
        pass
    return str(int(account_id or 0))


def active_keys():
    return list(_sessions.keys())

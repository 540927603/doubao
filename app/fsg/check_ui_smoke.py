"""前端真浏览器冒烟 —— 抓「黑屏/白屏」和页面级 JS 异常。

为什么必须有: Vue 挂载失败时页面不是报错, 而是**停在原始模板**(用户看到半屏 +
"{{ kicked }}" 这种没被替换的插值)。静态检查看不出来, 只有真浏览器跑一遍才知道。

做三件事:
  1) 起本地静态服务, 用 playwright 的 chromium 真加载 ui/index.html
  2) 塞一个假 bridge(pywebview.api), 让前端走完 登录 → 工作台 → 19 个 fsg 页
  3) 收集 console.error / pageerror / 404 / 请求失败, 并检查 Vue 是否真的挂载

浏览器不可用时(打包机没装内核)直接跳过, 不算失败。

用法: python3 -m app.fsg.check_ui_smoke
"""
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

# 假 bridge: 所有 API 返回 ok
MOCK = """
(function () {
  const data = {
    me: {user: {id: 1, username: 'tester', membership: {active: true}},
         power: {items: []}, features: []},
    brand: {app_name: '测试', api_base: 'https://example.test'},
  };
  const api = new Proxy({}, {
    get: function (t, name) {
      return function () {
        if (name === 'me') return Promise.resolve({ok: true, data: data.me});
        if (name === 'brand') return Promise.resolve({ok: true, data: data.brand});
        if (name === 'fsg') {
          const op = arguments[0];
          if (op === 'session.start')
            return Promise.resolve({ok: true, data: {state: {qr: true, loggedIn: false}}});
          if (op === 'session.login_wait')
            return new Promise(() => {});      // 一直等(模拟用户还在扫码)
          return Promise.resolve({ok: true, data: {}});
        }
        return Promise.resolve({ok: true, data: {}});
      };
    }
  });
  window.pywebview = {api: api, token: 'tok', ready: Promise.resolve(),
                      events: {ready: function () {}, loaded: function () {}}};
})();
"""

FSG_PAGES = [
    'fsg_dashboard', 'fsg_accounts', 'fsg_generate', 'fsg_generate_image',
    'fsg_tasks', 'fsg_chat', 'fsg_storyboard', 'fsg_canvas', 'fsg_script_chat',
    'fsg_proxy', 'fsg_rescue', 'fsg_transcript', 'fsg_license', 'fsg_settings',
    'fsg_batch', 'fsg_voice', 'fsg_library', 'fsg_office', 'fsg_tutorial',
]


def all_pages(ui_dir):
    """老客户端 + fsg 的全部页面 key(从 app.js 的 nav 里抠出来)。"""
    try:
        with open(os.path.join(ui_dir, 'app.js'), encoding='utf-8') as f:
            js = f.read()
    except OSError:
        return list(FSG_PAGES)
    keys = re.findall(r"\{ key: '([a-z_0-9]+)', ico:", js)
    keys = [k for k in keys if not k.startswith('grp_')]
    return keys or list(FSG_PAGES)


def _ui_dir():
    import sys as _s
    base = getattr(_s, '_MEIPASS', None)
    if base and os.path.isfile(os.path.join(base, 'ui', 'app.js')):
        return os.path.join(base, 'ui')
    return os.path.join(ROOT, 'ui')


def _browser_path():
    """找一个能用的 chromium: playwright 自带的 / 客户端内置的。"""
    from . import tools
    hit = tools._playwright_chromium()
    if hit:
        return hit
    return tools.find_chrome()


def main():
    ui = _ui_dir()
    if not os.path.isfile(os.path.join(ui, 'index.html')):
        print('前端冒烟跳过(找不到 ui/index.html)')
        return 0
    # 只用 playwright 自带的 chromium: 版本必须和 playwright 匹配,
    # 系统 Chrome 太新会协议不兼容(那是环境问题, 不该拦构建)。
    exe = ''
    try:
        from . import tools
        exe = tools._playwright_chromium()
    except Exception:
        exe = ''
    if not exe:
        print('前端冒烟跳过(本机没有 playwright 版 chromium; 装完客户端后 %LOCALAPPDATA%'
              '\\ms-playwright 下就有了)')
        return 0
    try:
        import http.server
        import socketserver
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print('前端冒烟跳过(playwright 不可用: %r)' % (e,))
        return 0

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=ui, **kw)

        def log_message(self, *a):
            pass

    socketserver.TCPServer.allow_reuse_address = True
    try:
        httpd = socketserver.TCPServer(('127.0.0.1', 0), Handler)
    except OSError as e:
        print('前端冒烟跳过(端口占用: %r)' % (e,))
        return 0
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    errors, console = [], []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True, args=['--no-sandbox'],
                                executable_path=exe)
        ctx = b.new_context(viewport={'width': 1440, 'height': 900})
        ctx.add_init_script(MOCK)
        pg = ctx.new_page()
        missing = []

        def _on_console(m):
            console.append('%s: %s' % (m.type, m.text))
            t = m.text or ''
            if m.type == 'error' and 'Failed to load resource' not in t:
                errors.append('console.error: %s' % t)

        pg.on('console', _on_console)
        pg.on('pageerror', lambda e: errors.append('pageerror: %s' % e))
        pg.on('requestfailed', lambda r: errors.append('请求失败: %s' % r.url))

        def _on_resp(r):
            if r.status == 404 and not r.url.endswith('favicon.ico'):
                missing.append(r.url)

        pg.on('response', _on_resp)
        pg.goto('http://127.0.0.1:%d/index.html' % port, wait_until='networkidle')
        pg.wait_for_timeout(2000)
        mounted = pg.evaluate("!!(document.querySelector('#app')"
                              " && document.querySelector('#app').__vue_app__)")
        if not mounted:
            errors.append('Vue 没挂载 —— 用户看到的是原始模板(黑屏/半屏)')
        # 登录 → 工作台
        try:
            pg.fill('input[placeholder="输入用户名"]', 'tester')
            pg.fill('input[placeholder="输入密码"]', 'x')
            pg.get_by_role('button', name='登 录').first.click(timeout=4000)
            pg.wait_for_timeout(1200)
        except Exception as e:
            errors.append('登录流程点不动: %s' % e)
        # 老客户端 + fsg 的全部页面逐个过(改共享 UI 时不能把老页面改崩)
        pages = all_pages(ui)
        for page in pages:
            try:
                pg.evaluate("""(p) => {
                    const app = document.querySelector('#app').__vue_app__;
                    const vm = app._container._vnode.component.proxy;
                    if (vm && vm.goPage) vm.goPage(p);
                    else throw new Error('拿不到 goPage');
                }""", page)
                pg.wait_for_timeout(350)
            except Exception as e:
                errors.append('切页 %s 失败: %s' % (page, e))
        # 账号添加的按钮状态机:
        #   空闲 → 点「打开登录窗口」→ 主按钮变「取消等待」且其它账号操作全部禁用
        #   → 点「取消等待」→ 全部复位(可以马上添加下一个)
        try:
            pg.evaluate("""() => {
                const app = document.querySelector('#app').__vue_app__;
                const vm = app._container._vnode.component.proxy;
                vm.goPage('fsg_accounts');
            }""")
            pg.wait_for_timeout(1200)
            open_btn = pg.get_by_role('button', name='打开登录窗口', exact=True)
            if open_btn.count() != 1:
                errors.append('账号页没有「打开登录窗口」按钮')
            else:
                if open_btn.first.is_disabled():
                    errors.append('空闲态「打开登录窗口」是禁用的')
                # 直接调页面里的函数(按钮有 toast 覆盖时点不到, 这里要验的是状态机)
                pg.evaluate("""() => {
                    const vm = document.querySelector('#app').__vue_app__
                        ._container._vnode.component.proxy;
                    vm.fsgWebLogin();
                }""")
                pg.wait_for_timeout(900)
                cancel_btn = pg.get_by_role('button', name='取消等待', exact=True)
                if cancel_btn.count() != 1:
                    errors.append('等待中主按钮没有变成「取消等待」')
                for nm in ('导入账号', '导出全部 Cookie'):
                    loc = pg.get_by_role('button', name=nm, exact=True)
                    if loc.count() and not loc.first.is_disabled():
                        errors.append('登录进行中「%s」还能点 —— 应禁用' % nm)
                if cancel_btn.count():
                    pg.evaluate("""() => {
                        const vm = document.querySelector('#app').__vue_app__
                            ._container._vnode.component.proxy;
                        vm.fsgWebCancel();
                    }""")
                    pg.wait_for_timeout(700)
                    if not pg.get_by_role('button', name='打开登录窗口', exact=True).count():
                        errors.append('取消等待后没有复位成「打开登录窗口」(加不了下一个)')
                    loc = pg.get_by_role('button', name='导入账号', exact=True)
                    if loc.count() and loc.first.is_disabled():
                        errors.append('取消等待后「导入账号」还是禁用的(状态没复位)')
        except Exception as e:
            errors.append('账号登录按钮状态机检查失败: %s' % e)
        # 对话框/遮罩: 之前它们被挤出 #app(Vue 根提前闭合)→ 永远不渲染。
        # 现在必须能随状态开关。
        try:
            pg.evaluate("""() => {
                const app = document.querySelector('#app').__vue_app__;
                const vm = app._container._vnode.component.proxy;
                vm.openRedeem && vm.openRedeem();
            }""")
            pg.wait_for_timeout(400)
            if not pg.get_by_text('激活 / 续费卡密').first.is_visible():
                errors.append('对话框打不开(卡密激活)—— x-modal 可能又被挤出 Vue 根')
        except Exception as e:
            errors.append('对话框检查失败: %s' % e)
        try:
            pg.evaluate("""() => {
                const app = document.querySelector('#app').__vue_app__;
                const vm = app._container._vnode.component.proxy;
                vm.kicked = '测试文案';
            }""")
            pg.wait_for_timeout(300)
            if not pg.get_by_text('同一账号仅允许登录一台电脑').first.is_visible():
                errors.append('被踢遮罩不响应状态(可能不在 Vue 根内)')
            pg.evaluate("""() => {
                const app = document.querySelector('#app').__vue_app__;
                app._container._vnode.component.proxy.kicked = '';
            }""")
            pg.wait_for_timeout(300)
            if pg.get_by_text('同一账号仅允许登录一台电脑').first.is_visible():
                errors.append('清掉 kicked 后遮罩还在(遮罩没绑状态)')
        except Exception as e:
            errors.append('遮罩检查失败: %s' % e)
        b.close()
    httpd.shutdown()

    for u in missing:
        errors.append('资源 404: %s' % u)
    real = [e for e in errors if 'favicon' not in e]
    if real:
        print('前端冒烟失败 %d 条:' % len(real))
        for e in real[:30]:
            print('  ', e[:300])
        return 1
    print('前端冒烟通过: Vue 已挂载, 登录页 + %d 个页面(含老客户端)无 JS 异常' % len(pages))
    return 0


if __name__ == '__main__':
    sys.exit(main())

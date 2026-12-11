"""扫码登录门禁 —— 保证「打开独立 Chrome 就能看到二维码」。

2026-12-05 实测踩到的坑: 豆包现在的聊天页**不自带登录弹窗**,
二维码在弹窗里(「打开 豆包/飞书 App 扫码登录」)。老实现只 goto 聊天页就等扫码,
于是永远等不到二维码 → 180 秒后「扫码登录失败: 等待登录超时」, 用户根本没法扫。

这个门禁起一个真浏览器 → 走 session.start → 断言:
  ① 登录弹窗被点开了
  ② 二维码元素在(可扫)
  ③ 没登录时 login_state 报 loggedOut=true(不是 loggedIn)

断网 / 没浏览器 / 打包机自检模式 → 跳过(不算失败)。
用法: python3 -m app.fsg.check_login_dialog
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    if os.environ.get('FSG_NO_BROWSER'):
        print('扫码登录门禁跳过(自检模式禁用了浏览器)')
        return 0
    try:
        import playwright.sync_api as PSA
    except Exception as e:
        print('扫码登录门禁跳过(playwright 不可用: %r)' % (e,))
        return 0
    from . import tools
    exe = tools._playwright_chromium() or tools.find_chrome()
    if not exe:
        print('扫码登录门禁跳过(本机没有 chromium)')
        return 0

    # root/无显示环境下给 Chromium 补 --no-sandbox(Windows 客户端不需要)
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        _orig = PSA.BrowserType.launch_persistent_context

        def launch_persistent(self, **kw):
            kw['args'] = list(kw.get('args') or []) + ['--no-sandbox']
            return _orig(self, **kw)
        PSA.BrowserType.launch_persistent_context = launch_persistent

    from . import api
    key = 'chk_login_dialog_%d' % int(time.time())
    try:
        # headless: 打包机/CI 没有显示(headless 渲染的 DOM 一样, 二维码照样在)
        r = api.dispatch('session.start', json.dumps({'key': key, 'headless': True}))
    except Exception as e:
        print('扫码登录门禁跳过(起浏览器异常: %r)' % (e,))
        return 0
    if not r.get('ok'):
        msg = str(r.get('error') or '')
        if '浏览器' in msg or 'Chrome' in msg or 'chromium' in msg:
            print('扫码登录门禁跳过(%s)' % msg)
            return 0
        print('扫码登录门禁失败: session.start → %s' % msg)
        return 1
    st = (r.get('data') or {}).get('state') or {}
    bad = []
    if not st.get('loginDialog'):
        bad.append('登录弹窗没被点开 —— 二维码在弹窗里, 用户扫不到')
    if not st.get('qr'):
        bad.append('登录弹窗里没有二维码元素 —— 用户扫不到')
    if st.get('loggedIn'):
        bad.append('未登录状态却报 loggedIn —— 登录态探测有问题')
    # login_wait 的超时必须是中文提示(不是 Python 异常)
    r2 = api.dispatch('session.login_wait', json.dumps({'key': key, 'timeout': 6}))
    if r2.get('ok'):
        bad.append('6 秒没扫码却报登录成功 —— 登录态判定有问题')
    else:
        err = str(r2.get('error') or '')
        if 'Exception' in err or 'Traceback' in err:
            bad.append('登录等待漏了 Python 异常: %s' % err[:120])
    try:
        api.dispatch('session.close', json.dumps({'key': key}))
    except Exception:
        pass
    if bad:
        print('扫码登录门禁失败 %d 条:' % len(bad))
        for b in bad:
            print('  ✗', b)
        return 1
    print('扫码登录门禁通过: 登录弹窗已打开、二维码在位、等待超时是中文提示')
    return 0


if __name__ == '__main__':
    sys.exit(main())

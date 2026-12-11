"""浏览器会话线程安全门禁。

坑(2026-12-05 用户实测): Playwright **同步 API 是线程绑定的** —— sync_playwright()
创建的对象只能在创建它的那个线程里用。pywebview 每次调 bridge 方法都换一个线程 →
`session.start`(线程 A)成功, `session.login_wait`(线程 B)一碰页面就炸:

    api fsg 失败(0.0s): cannot switch to a different thread (which happens to have exited)

现在每个会话有**自己的工作线程**, 所有页面操作都 run() 到它上面。
这条门禁起两个线程复现那个场景, 断言不再出现线程错误。

用法: python3 -m app.fsg.check_browser_threads
"""
import os
import sys
import threading
import time


def main():
    if os.environ.get('FSG_NO_BROWSER'):
        print('浏览器线程门禁跳过(自检模式禁用了浏览器)')
        return 0
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        print('浏览器线程门禁跳过(playwright 不可用: %r)' % (e,))
        return 0
    from . import browser as BR
    from . import browser_session as BS

    key = 'chk_thread_%d' % int(time.time())
    sess = BS.get_session(key)
    err_a = []
    err_b = []
    err_c = []

    def worker_a():
        # 线程 A: 起浏览器(用户的 session.start 就是这一步)
        try:
            sess.start()
            sess.open_chat()
        except Exception as e:
            err_a.append(repr(e)[:200])

    def worker_b():
        # 线程 B: 另一个线程用页面(用户的 session.login_wait 就是这一步)
        try:
            st = sess.login_state()
            if not isinstance(st, dict) or 'loggedIn' not in st:
                err_b.append('login_state 返回不对: %r' % (st,))
            sess.run(lambda: BR.read_last_reply(sess.page))
        except Exception as e:
            err_b.append(repr(e)[:200])

    try:
        ta = threading.Thread(target=worker_a, name='chk-A')
        ta.start(); ta.join(120)
        if err_a:
            print('浏览器线程门禁失败: 线程 A 起浏览器就挂了')
            for e in err_a:
                print('   ✗', e)
            return 1
        tb = threading.Thread(target=worker_b, name='chk-B')
        tb.start(); tb.join(120)
        if err_b:
            print('浏览器线程门禁失败: 换线程用页面就炸了(Playwright 同步 API 线程绑定)')
            for e in err_b:
                print('   ✗', e)
            return 1
        if sess._worker is None or not sess._worker.is_alive():
            print('浏览器线程门禁失败: 会话的工作线程没活着')
            return 1

        # ── 等待扫码时点「关闭登录窗口」必须**立刻**生效 ──────────────────
        # 坑: 180 秒的等待循环如果独占工作线程, session.close 会排在后面进不去,
        #     用户点关闭没反应(2026-12-05 实测)。
        wait_res = {}

        def worker_wait():
            t0 = time.time()
            try:
                sess.wait_login(60)
                wait_res['r'] = '不该登录成功'
            except Exception as e:
                wait_res['r'] = repr(e)[:80]
                wait_res['dt'] = time.time() - t0

        tw = threading.Thread(target=worker_wait, name='chk-wait')
        tw.start()
        time.sleep(2)                       # 模拟用户点了关闭
        t0 = time.time()
        try:
            sess.stop()
        except Exception as e:
            err_c.append('stop 抛异常: %r' % (e,))
        close_dt = time.time() - t0
        tw.join(30)
        if close_dt > 5:
            print('浏览器线程门禁失败: 点关闭后 %.1fs 才有反应(应 <5s) —— '
                  '等待循环独占了工作线程' % close_dt)
            return 1
        if '已关闭' not in str(wait_res.get('r') or ''):
            print('浏览器线程门禁失败: 关闭后等待线程没被打断: %r' % (wait_res,))
            return 1
        if sess._ctx is not None:
            print('浏览器线程门禁失败: 窗口没真关(_ctx 还在)')
            return 1
        print('浏览器线程门禁通过: 跨线程无异常; 等待扫码时点关闭 %.2fs 生效' % close_dt)
        return 0
    finally:
        try:
            sess.close()
        except Exception:
            pass
        try:
            BS.drop_session(key)
        except Exception:
            pass


if __name__ == '__main__':
    sys.exit(main())

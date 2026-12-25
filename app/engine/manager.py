# -*- coding: utf-8 -*-
"""多账号并发架构(P2-5 定案): 每豆包账号 = 1 个专属常驻线程 = 1 个 persistent context。

为什么必须线程绑定(首轮 E2E 实战踩坑):
- Playwright sync API 内部是 greenlet, 对象严格绑定创建线程, 跨线程调用即
  "Cannot switch to a different thread"。队列"每任务一线程 + 共享 AccountManager"
  的形态必炸(任务各自线程开 context → 互相踩)。
- 定案: AccountWorker 常驻线程内私有 sync_playwright + context, 全部浏览器操作
  (打开/发送/轮询/下载)只在属主线程执行; 其它线程(队列工作线程/UI 线程)经
  manager.dispatch(key, fn) 投递闭包并阻塞等结果。
- 每账号同时仅 1 个生成任务 = 账号线程内天然串行, 与 P2-5 调度约束互为兜底。

登录(qr/import)走临时 context, 同样经专属 '_login' 线程执行, 不污染账号线程。
"""
import os
import queue
import shutil
import sys
import threading
import time

from .. import paths
from . import chromium as chromium_mod
from . import extensions as ext_mod
from . import doubao_auth

LOGIN_WORKER = '_login'

# 监控浮窗每账号的最小截图间隔(秒) —— 2026-11-29 性能:
# 原先浮窗每 1.2 秒对每个账号各截一张全屏 JPEG, 账号多时把 CPU 吃满。
SNAP_MIN_INTERVAL = 3.0

# 账号浏览器空闲回收阈值(秒) —— 2026-11-29 性能:
# 每个账号常驻一个 Chromium(约 150~300MB), 账号一多机器内存/CPU 双双吃紧,
# 客户反馈"账号多起来软件就卡"。超过这个空闲时长且没有任务在跑、
# 窗口也没被调到屏幕上的账号, 自动关掉它的浏览器释放内存;
# 账号线程与 profile 保留, 下次用到时重新打开(profile 有缓存, 比全新开快)。
IDLE_GC_SECONDS = 900
# 空闲回收巡检周期(秒)
IDLE_GC_INTERVAL = 60

def log(*args):
    # 兼容 qr_login 的 (tag, msg) 双参与本模块旧的单参调用(默认 log_fn=None 时)
    print('[manager] %s' % ' '.join(str(a) for a in args), flush=True)


def _rmtree(path):
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def _alive(page) -> bool:
    """页面是否可用(evaluate 探活, runner 同款)。"""
    try:
        page.evaluate('1')
        return True
    except Exception:  # noqa: BLE001
        return False


def _move_window(context, page, on: bool, fullscreen: bool = False,
                 guard: bool = True) -> dict:
    """用 CDP 把 context 的浏览器窗口移到屏幕内/收回屏幕外(不重启浏览器)。

    问题3(2026-10-28): 从 set_scratch_on_screen 抽出, 供 scratch 与账号窗口共用。
    2026-10-29(问题3迭代): 支持 fullscreen —— 「调到屏幕」可带全屏
    (windowState:'fullscreen')。CDP 规则: windowState != 'normal' 时
    left/top/width/height 会被忽略, 且从全屏/最大化/最小化恢复边界必须先发一次
    normal 再设坐标, 所以凡状态切换一律两步走。

    2026-10-30(问题4): 调到屏幕上的窗口会被用户用 Chrome 右上角 ✕ 真关掉(context
    直接死, 窗口没了还要等下次任务才自动重开)。现给"在屏上"的页面挂 beforeunload
    关闭守卫: 点 ✕ / 关标签会先弹 Chrome 原生「离开网站?」确认 —— 误触关不掉,
    确认后才真关(确认关掉也安全: 任务派发时 ensure_open 会自动重新拉起)。
    收回屏幕外时摘掉守卫恢复无感; 程序自身的 context.close() 走 CDP 强杀, 不受影响。
    """
    if page is None:
        return {'ok': False, 'msg': '浏览器没有可用页面'}
    try:
        cdp = context.new_cdp_session(page)
        win = cdp.send('Browser.getWindowForTarget')
        wid = win.get('windowId')
        if wid is None:
            return {'ok': False, 'msg': '未找到浏览器窗口(当前为无头内核)'}
        cur = ((win.get('bounds') or {}).get('windowState') or 'normal')

        def set_bounds(bounds):
            cdp.send('Browser.setWindowBounds', {'windowId': wid, 'bounds': bounds})

        if not on:
            if cur != 'normal':
                set_bounds({'windowState': 'normal'})   # 先恢复, 否则下面坐标被忽略
            set_bounds({'left': -32000, 'top': -32000, 'width': 1500, 'height': 880,
                        'windowState': 'normal'})
        else:
            if cur != 'normal':
                set_bounds({'windowState': 'normal'})
            if fullscreen:
                set_bounds({'windowState': 'fullscreen'})
            else:
                set_bounds({'left': 30, 'top': 30, 'width': 1500, 'height': 880,
                            'windowState': 'normal'})
        # 关闭守卫(只随"在屏上"状态挂/摘; 先摘后挂, 幂等)
        try:
            page.evaluate(r"""(o) => {
                try { window.removeEventListener('beforeunload', window.__t15CloseGuard); } catch (e) {}
                window.__t15CloseGuard = null;
                if (o.on && o.guard) {
                    window.__t15CloseGuard = (e) => { e.preventDefault(); e.returnValue = ' '; };
                    window.addEventListener('beforeunload', window.__t15CloseGuard);
                }
            }""", {'on': bool(on), 'guard': bool(guard)})
        except Exception:  # noqa: BLE001 守卫失败不影响调屏
            pass
        try:
            page.bring_to_front()
        except Exception:  # noqa: BLE001
            pass
        return {'ok': True}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': '移动窗口失败: %s' % str(e)[:120]}


def _auto_open_login_panel(page, log_fn=None):
    """打开豆包页后自动点一下「登录」, 把登录框弹出来(2026-12-23 第四十批)。

    客户要求: 浏览器登录时打开豆包页面就自动把登录框弹出来, 不用自己找入口。
    这里做三件事:
      1. 调 doubao_auth.open_login_panel_verified(多策略点击 + 每次点击后验证);
      2. 再用 login_dialog_visible 独立确认"弹层真的出现了" ——
         open_login_panel_verified 的判据是页面文案, 而豆包首页导航里本来就
         可能带「扫码登录」字样, 会误判成"已打开";
      3. 两轮都没弹出来 → 返回 False, 由调用方提示客户手动点右上角「登录」。
         绝不假装成功, 免得客户对着没有登录框的页面干等。
    """
    _log = log_fn or log
    for attempt in range(3):
        try:
            hit = doubao_auth.open_login_panel_verified(
                page, log_fn=lambda tag, msg: _log('browserlogin', msg),
                deadline_ts=time.time() + 18)
        except Exception as e:  # noqa: BLE001
            _log('browserlogin', '自动弹登录框异常(继续): %s' % str(e)[:100])
            hit = False
        if hit:
            sel = doubao_auth.login_dialog_visible(page)
            if sel:
                _log('browserlogin', '已自动弹出登录框(%s)' % sel)
                return True
            _log('browserlogin', '点了「登录」但没检测到弹层, 重试')
        else:
            _log('browserlogin', '未能自动点开登录框(第 %d 次), 重试' % (attempt + 1))
        try:
            page.wait_for_timeout(2000)
        except Exception:  # noqa: BLE001
            break
    return False


def _minimize_window(context, page) -> dict:
    """把浏览器窗口**最小化到任务栏**(context 不关)。

    2026-12-23(第三十三批): 豆包账号改用浏览器登录后, 登录完成不能关 Chrome ——
    豆包后续的对话要用这个已登录的浏览器。所以这里只"收起", 不"关闭"。
    """
    try:
        cdp = context.new_cdp_session(page)
        win = cdp.send('Browser.getWindowForTarget')
        wid = win.get('windowId')
        if wid is None:
            return {'ok': False, 'msg': '未找到浏览器窗口'}
        cdp.send('Browser.setWindowBounds',
                 {'windowId': wid, 'bounds': {'windowState': 'minimized'}})
        return {'ok': True}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': str(e)[:120]}


def _browser_gone(page, context) -> bool:
    """浏览器是不是被客户手动关掉了(同 rb_browser._browser_gone 口径)。

    登录窗口挂着"防误关"守卫会让客户关不掉 → 登录窗口不挂守卫(guard=False),
    这里就能如实告诉用户"你把浏览器关了, 已取消登录"。
    """
    try:
        if page.is_closed():
            return True
    except Exception:  # noqa: BLE001 连接已断 → 页面必然不在了
        return True
    try:
        pages = context.pages
    except Exception:  # noqa: BLE001 context 已随浏览器一起销毁
        return True
    if pages is None:
        return True
    try:
        br = getattr(context, 'browser', None)
        if br is not None and not br.is_connected():
            return True
    except Exception:  # noqa: BLE001
        return True
    return False


def bring_to_front(context, page) -> dict:
    """把指定 context 的浏览器窗口调到屏幕并前置(人机校验人工处理用)。

    与 set_window_on_screen 的区别: 本函数**不经过 worker 队列**, 必须在持有该
    context 的那个线程(账号 worker 线程)上直接调用 —— 从别的线程走
    manager.submit 会等正在跑任务的 worker, 直接死锁。
    """
    return _move_window(context, page, True)


def _clear_stale_singleton(profile: str):
    """崩溃/断电残留的 profile 进程单例锁(POSIX 是 hostname-pid 符号链接)。

    上次进程还活着就保留(真实并发占用); 指向的 pid 已死才清 —— 否则
    "Failed to create a ProcessSingleton" 直接拒启(首轮 E2E 踩坑)。
    """
    for name in ('SingletonLock', 'SingletonSocket', 'SingletonCookie'):
        p = os.path.join(profile, name)
        if not os.path.lexists(p):
            continue
        alive = False
        try:
            if os.path.islink(p):
                tail = os.readlink(p).rsplit('-', 1)[-1]
                if tail.isdigit():
                    os.kill(int(tail), 0)      # 不杀, 只探活
                    alive = True
            elif sys.platform == 'win32':
                with open(p, 'rb') as f:       # Windows 锁文件内容含 pid
                    digits = ''.join(ch for ch in f.read(64).decode('ascii', 'ignore') if ch.isdigit())
                if digits:
                    os.kill(int(digits[:7]), 0)
                    alive = True
        except OSError:
            alive = False
        except Exception:  # noqa: BLE001 解析不了就当残留清掉
            alive = False
        if not alive:
            try:
                os.remove(p)
            except OSError:
                pass


class AccountWorker(threading.Thread):
    """账号专属常驻线程: 私有 playwright 驱动 + context, 串行执行投递闭包。"""

    def __init__(self, key: str, log_fn=None, ext_names: list = None,
                 account_count: int = 1):
        super().__init__(name='t15-acc-%s' % key[:12], daemon=True)
        self.key = key
        self._log = log_fn or log
        self._ext_names = ext_names     # 品牌配置的扩展白名单(None=全部内置扩展)
        self._account_count = account_count   # 本机账号总数(内存护栏按此收紧)
        self._scratch_ctx = None        # 常驻 scratch context(豆包首页 + 扫码登录复用)
        # 2026-12-25(第五十六批): scratch 本次用的 profile 目录。登录窗口是"一次性"的:
        #   每次「浏览器登录」换一个全新目录 → 用完即删, 天然无痕隔离(两个号不共用浏览器)。
        self._scratch_profile = ''
        self._scratch_on_screen = False  # scratch 窗口是否在屏幕上(监控按钮状态)
        self._scratch_fullscreen = False  # scratch 窗口是否全屏(2026-10-29 问题3)
        self._on_screen = False         # 账号窗口是否在屏幕上
        self._fullscreen = False        # 账号窗口是否全屏(2026-10-29 问题3)
        self._jobs = queue.Queue()
        self._pw = None
        self._chromium_exe = ''
        self.context = None            # 属主线程内使用, 禁止跨线程直接摸
        self.page = None
        self.record = None
        self._snap_cache = None        # 监控浮窗画面复用(见 snapshot 节的间隔说明)
        self._busy = False             # 属主线程正在执行 job(空闲回收据此避让)
        self._last_use = time.time()   # 最后一次"业务使用"时间(监控截图不计)

    # ── 线程主体 ──
    def run(self):
        while True:
            job = self._jobs.get()
            if job is None:
                self._teardown_context()
                if self._pw:
                    try:
                        self._pw.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    self._pw = None
                return
            fn, box = job
            self._busy = True
            try:
                box['result'] = fn(self)
            except Exception as e:  # noqa: BLE001 异常原样回传调用线程
                box['error'] = e
            finally:
                self._busy = False
                box['done'].set()

    def submit(self, fn, timeout: float = None):
        """投递 fn(worker) 到属主线程执行并阻塞等结果(异常原样抛回)。"""
        if not self.is_alive():
            self.start()
        box = {'done': threading.Event(), 'result': None, 'error': None}
        self._jobs.put((fn, box))
        if not box['done'].wait(timeout):
            raise TimeoutError('账号线程 %s 执行超时(%ss)' % (self.key, timeout))
        if box['error']:
            raise box['error']
        return box['result']

    # ── 浏览器生命周期(以下方法只在属主线程内执行) ──
    def snapshot(self):
        """当前页面截图(jpeg dataurl, 供 UI「看看浏览器」弹窗轮询)。

        无 context / 页面失效 / 截图失败一律返回 None(绝不抛出, 监控不能干扰业务)。
        只在属主线程执行; 业务进行中时本调用会排队等当前 playwright 操作结束,
        所以任务执行中的画面刷新会偏慢, 属预期。

        2026-11-29 性能: 加最小截图间隔(默认 3 秒)+ 画面复用。
        监控浮窗原本每 1.2 秒对**每个**账号各截一张全屏 JPEG + 一次 evaluate 探活,
        账号多时(N=20 → 每秒 17 张 JPEG)把 CPU 吃满, 界面明显发卡。
        间隔内直接复用上一帧(只更新窗口状态), 观感几乎无差别, 开销降到 1/3。
        """
        page = self.page
        on_screen = self._on_screen
        fullscreen = self._fullscreen
        if page is None and self._scratch_ctx is not None:
            try:
                page = self._scratch_ctx.pages[0] if self._scratch_ctx.pages else None
                on_screen = self._scratch_on_screen
                fullscreen = self._scratch_fullscreen
            except Exception:  # noqa: BLE001
                page = None
        if page is None:
            return None
        # 间隔未到 → 复用上一帧(不 evaluate、不截图), 只回窗口状态
        now = time.time()
        cached = self._snap_cache
        if cached and (now - cached.get('ts', 0.0)) < SNAP_MIN_INTERVAL:
            out = dict(cached)
            out['on_screen'] = bool(on_screen)
            out['fullscreen'] = bool(fullscreen)
            return out
        try:
            page.evaluate('1')
        except Exception:  # noqa: BLE001
            return None
        try:
            import base64
            png = page.screenshot(type='jpeg', quality=60, timeout=6000)
            try:
                meta = {'url': str(page.url), 'title': page.title() or ''}
            except Exception:  # noqa: BLE001
                meta = {'url': '', 'title': ''}
            out = {'img': 'data:image/jpeg;base64,' + base64.b64encode(png).decode(),
                   'url': meta['url'], 'title': meta['title'],
                   'on_screen': bool(on_screen), 'fullscreen': bool(fullscreen)}
            self._snap_cache = dict(out)
            self._snap_cache['ts'] = now
            return out
        except Exception:  # noqa: BLE001
            return None

    def ensure_open(self, record: dict, fresh: bool = False):
        """确保 context 可用(无效自动重建), 返回 (page, context)。

        fresh=True(2026-11-03): 扫码刚成功的快速通道 —— 跳过 passport 页面校验轮,
        只做 CDP cookie 确认 + goto(commit), 由发送前检查兜底登录态。"""
        if self.context is not None:
            try:
                self.page.evaluate('1')
                return self.page, self.context
            except Exception:  # noqa: BLE001 页面/context 已失效 → 重建
                self._teardown_context()
        self._launch(record, fresh=fresh)
        return self.page, self.context

    def _launch(self, record: dict, fresh: bool = False):
        from playwright.sync_api import sync_playwright
        if self._pw is None:
            self._pw = sync_playwright().start()
            self._chromium_exe = chromium_mod.ensure(log=self._log)
        profile = paths.profiles_dir(self.key)
        _clear_stale_singleton(profile)
        ext_dirs = ext_mod.find_extensions(self._log)
        kwargs = {
            'user_data_dir': profile,
            'args': chromium_mod.launch_args(ext_dirs, visible=False,
                                            account_count=self._account_count),
            'viewport': {'width': 1600, 'height': 900},
            'locale': 'zh-CN',
            # 下载必须显式 accept_downloads(无水印"原图/原视频"走浏览器原生下载)
            'accept_downloads': True,
            # Windows: headed + 屏幕外定位(指纹最好, 客户不可见); 其它平台 headless 省资源
            'headless': (sys.platform != 'win32'),
        }
        # UA 用账号落盘的真实 UA(与 cookie 同源, 降低风控); 不写死的原因(test10 教训):
        # UA 与二进制真实版本不一致会暴露 brands, 字节风控拒绝
        if record.get('user_agent'):
            kwargs['user_agent'] = record['user_agent']
        if self._chromium_exe:
            kwargs['executable_path'] = self._chromium_exe
        _t0 = time.time()
        self._log('启动 Chromium: profile=%s cookie_map=%d条 cookie_list=%d条 ua=%s'
                  % (os.path.basename(profile),
                     len(record.get('cookies') or {}),
                     len(record.get('cookie_list') or []),
                     '有' if record.get('user_agent') else '默认'))
        context = self._pw.chromium.launch_persistent_context(**kwargs)
        try:
            if not doubao_auth.has_session(context):
                # profile 内 cookie 已含登录态; 灌落盘 cookie 兜底(带完整属性回放,
                # 2026-10-28 问题5: 只回放 name→value 会丢 hostOnly/过期 → 豆包不认)
                doubao_auth.inject_cookies(context, record.get('cookies') or {},
                                           cookie_list=record.get('cookie_list') or [])
                page = self._open_verified_page(context, record, fresh=fresh)
            else:
                # profile 里已有 cookie(复开): 也要过一遍权威校验 —— cookie 在
                # 不等于会话活看, 死会话静默复开正是"窗口看着没登录/发任务就败"的来源
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    self._nav_account_page(page, fresh=fresh)
                    doubao_auth.dismiss_popups(page)
                    if fresh:
                        self._log('账号 %s 快速通道: 扫码刚成功, 跳过页面登录校验(发送前检查兜底)'
                                  % self.key)
                    elif not self._wait_logged_in(page, 12):
                        raise RuntimeError(
                            '账号 %s 的登录态已失效, 请在「豆包账号」重新扫码登录'
                            % (record.get('name') or self.key))
                except RuntimeError:
                    raise
                except Exception as e:  # noqa: BLE001 打开慢不在这里判死, 交发送前的检查兜底
                    self._log('账号页打开慢(继续): %s' % e)
        except RuntimeError:
            # 登录校验失败: context 收掉再抛, 别留一个游客窗口占内存
            try:
                context.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        except Exception as e:  # noqa: BLE001
            page = context.pages[0] if context.pages else context.new_page()
            self._log('灌入/打开账号页失败(继续): %s' % e)
        sws = ext_mod.wake_service_workers(context, ext_dirs, log=self._log)
        self.record = record
        self.context = context
        self.page = page
        self._log('账号 %s 已打开: 扩展=%d SW就绪=%d 耗时=%.1fs'
                  % (self.key, len(ext_dirs), len(sws), time.time() - _t0))

    def _nav_account_page(self, page, fresh: bool = False):
        """导航到豆包账号页(已在豆包域则跳过)。

        fresh 快速通道只等 'commit'(首字节即返回, 页面在浏览器进程里继续加载);
        正常路径等 'domcontentloaded' 才进入校验轮。"""
        if '/doubao.com' in (page.url or ''):
            return
        page.goto('https://www.doubao.com/chat/',
                  wait_until='commit' if fresh else 'domcontentloaded', timeout=30000)

    def _open_verified_page(self, context, record: dict, fresh: bool = False):
        """打开账号页并"真校验"登录态(2026-10-28 问题5核心)。

        老版灌完 cookie 等 2s 就返回, 豆包不认(半套 cookie/属性不对/会话被吊销)
        时窗口停在游客态, 用户看到的正是"对应窗口浏览器没登录", 任务一发就败。
        现在: 打开 /chat/ → 轮询确认"无登录墙+无登录按钮"(最多 15s) →
        未确认则重灌 cookie + reload 再来一轮(10s) → 仍游客就明确报错
        (队列按"登录失效"暂停该账号, UI 提示重新扫码), 不再静默带着游客态跑。

        2026-11-03 fresh 快速通道: 扫码成功后几秒内打开, 服务端已确认 uid、
        cookie 是热的, 这套校验轮(慢机实测 goto+passport 轮询 13.2s)纯冗余 ——
        goto 只等 commit, 校验交给发送前检查兜底。启动 45.7s → ~15s 内。
        """
        _t0 = time.time()
        page = context.pages[0] if context.pages else context.new_page()
        try:
            self._nav_account_page(page, fresh=fresh)
        except Exception as e:  # noqa: BLE001 打开慢不阻塞校验
            self._log('账号页打开慢/超时(继续校验): %s' % e)
        if fresh:
            self._log('账号 %s 快速通道打开(%.1fs, 扫码刚成功跳过页面校验)'
                      % (self.key, time.time() - _t0))
            return page
        if self._wait_logged_in(page, 15):
            self._log('账号页登录态确认(首轮, %.1fs)' % (time.time() - _t0))
            return page
        # 一次自愈重灌: 清旧豆包 cookie → 重灌(带属性) → reload → 再确认
        self._log('账号 %s 打开后未确认登录态, 重灌 cookie 重试一次' % self.key)
        try:
            doubao_auth.inject_cookies(context, record.get('cookies') or {},
                                       cookie_list=record.get('cookie_list') or [])
            page.reload(wait_until='domcontentloaded', timeout=30000)
            if self._wait_logged_in(page, 10):
                self._log('账号 %s 重灌后登录态确认' % self.key)
                return page
        except Exception as e:  # noqa: BLE001
            self._log('重灌校验异常(继续判定): %s' % e)
        self._log('账号 %s 两轮校验均未确认登录(共 %.1fs), 判定登录失效'
                  % (self.key, time.time() - _t0))
        raise RuntimeError(
            '账号 %s 打开后未登录(cookie 已灌入但豆包未接受, 可能已失效), '
            '请在「豆包账号」重新扫码登录' % (record.get('name') or self.key))

    def _wait_logged_in(self, page, timeout_s: float) -> bool:
        """登录态确认(2026-10-28 问题5, 权威判据=服务端 passport 接口)。

        首版用"无登录墙+无登录按钮"的页面判据, 实测误判: 游客页顶部的「登录」
        按钮渲染偏晚(3~8s), 打开头几秒恰好两者都为否 → 把游客当成已登录
        (neg 冒烟抓到)。现改为: passport/account/info 有 user_id 才算真登录;
        接口明确返回游客 → 立即判负; 接口异常(网络/307)才退回页面判据双确认。
        """
        deadline = time.time() + timeout_s
        dom_ok_since = 0.0
        dom_prev = False
        while time.time() < deadline:
            try:
                if not _alive(page):
                    return False
                doubao_auth.dismiss_popups(page)
                ps = doubao_auth.passport_session(page)
                st = ps.get('state')
                if st == 'ok' and ps.get('uid'):
                    self._log('passport 确认登录 uid=%s… name=%r'
                              % (str(ps.get('uid'))[:8], ps.get('name') or ''))
                    return True
                if st == 'anonymous':
                    self._log('passport 判定游客(会话无效)')
                    return False          # 服务端明确未登录, 没必要再等
            except Exception:  # noqa: BLE001
                pass
            # passport 接口异常时的兜底: 页面判据需连续 3s 两次为真(等晚渲染的登录按钮)
            dom = doubao_auth.page_logged_in(page)
            if dom:
                dom_ok_since = dom_ok_since or time.time()
                if dom_prev and time.time() - dom_ok_since >= 3.0:
                    return True
            else:
                dom_ok_since = 0.0
            dom_prev = dom
            page.wait_for_timeout(1200)
        return False

    def _teardown_context(self):
        if self.context is not None:
            try:
                self.context.close()
            except Exception as e:  # noqa: BLE001
                self._log('关闭账号 %s context 异常(忽略): %s' % (self.key, e))
        self.context = None
        self.page = None

    def teardown(self):
        self._teardown_context()
        self._close_scratch()

    # ── 常驻 scratch context(2026-10-27): 豆包首页常开 + 扫码登录复用 ──
    # 用户诉求: 没登录豆包时, 监控弹窗里也应该看到内置浏览器开着豆包页面;
    # 扫码登录复用同一 context → 重试秒开 + 扫码后同一页面落 cookie(检测不变)。
    def ensure_scratch(self, profile_tag: str = '_scratch'):
        """确保常驻 scratch context 可用, 返回 (context, page)。只在属主线程执行。

        profile_tag: profile 目录名。默认 '_scratch' 是常驻监控/扫码用的;
        「浏览器登录」传一次性标签(每次新目录) → 登录完即删, 两个豆包号绝不共用浏览器。
        """
        if self._scratch_ctx is not None:
            try:
                self._scratch_ctx.pages[0].evaluate('1')
                page = self._scratch_ctx.pages[0] if self._scratch_ctx.pages \
                    else self._scratch_ctx.new_page()
                return self._scratch_ctx, page
            except Exception:  # noqa: BLE001 失效 → 重建
                self._close_scratch()
        from playwright.sync_api import sync_playwright
        if self._pw is None:
            self._pw = sync_playwright().start()
            self._chromium_exe = chromium_mod.ensure(log=self._log)
        ext_dirs = ext_mod.find_extensions(self._log)
        profile = paths.profiles_dir(str(profile_tag or '_scratch'))
        self._scratch_profile = profile
        _clear_stale_singleton(profile)
        kwargs = {
            'user_data_dir': profile,
            'args': chromium_mod.launch_args(ext_dirs, visible=False),
            'viewport': {'width': 1600, 'height': 900},
            'locale': 'zh-CN',
            'accept_downloads': True,
            'headless': (sys.platform != 'win32'),
        }
        if self._chromium_exe:
            kwargs['executable_path'] = self._chromium_exe
        self._scratch_ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        page = self._scratch_ctx.pages[0] if self._scratch_ctx.pages else self._scratch_ctx.new_page()
        return self._scratch_ctx, page

    def fresh_scratch_page(self):
        """关掉 scratch 里全部旧页面并新开一张干净 page 返回(属主线程执行)。

        2026-11-04 用户实测: 预热/上次失败留下的旧页面带着旧 SPA 状态与受 SW
        控制的旧文档, 复用给扫码时「登录」面板点不开(首扫 105s 9 次点击全无效),
        换全新 page 后 23s 出码。关页+开页 ~0.1s, 浏览器进程不动 —— 既隔离残留
        又不丢预热收益(另起一个 chrome 要重新冷启动 6~30s, 慢机不可接受)。
        context 不可用时返回 None(调用方退回旧页面, 不阻塞扫码)。
        """
        ctx = self._scratch_ctx
        if ctx is None:
            return None
        try:
            pg = ctx.new_page()
        except Exception:  # noqa: BLE001
            return None
        for old in list(ctx.pages):
            if old is pg:
                continue
            try:
                old.close()
            except Exception:  # noqa: BLE001 单页关闭失败不阻塞
                pass
        return pg

    def set_scratch_on_screen(self, on: bool) -> dict:
        """把 scratch 浏览器窗口移到屏幕内(可直接鼠标/键盘操作)或收回屏幕外。

        用 CDP Browser.setWindowBounds 运行时移动, 不重启浏览器、不动页面状态;
        headless/无窗口环境返回 ok=False 的提示信息(监控不受影响)。
        收回屏幕外即退出全屏(2026-10-29 问题3)。
        """
        if self._scratch_ctx is None:
            return {'ok': False, 'msg': '浏览器还没打开, 先点「打开豆包浏览器」或扫码登录'}
        page = self._scratch_ctx.pages[0] if self._scratch_ctx.pages else None
        r = _move_window(self._scratch_ctx, page, on)
        if r.get('ok'):
            self._scratch_on_screen = bool(on)
            if not on:
                self._scratch_fullscreen = False
        return r

    def set_scratch_fullscreen(self, on: bool = None) -> dict:
        """scratch 窗口全屏/退出全屏(2026-10-29 问题3)。on=None=取反。

        全屏必然先把窗口调到屏幕上(否则全屏无意义); 退出全屏回到
        屏幕上 30,30,1500x880 的普通窗口, 不会自动收回屏幕外。
        """
        if self._scratch_ctx is None:
            return {'ok': False, 'msg': '浏览器还没打开, 先点「打开豆包浏览器」或扫码登录'}
        page = self._scratch_ctx.pages[0] if self._scratch_ctx.pages else None
        target = (not self._scratch_fullscreen) if on is None else bool(on)
        r = _move_window(self._scratch_ctx, page, True, fullscreen=target)
        if r.get('ok'):
            self._scratch_on_screen = True
            self._scratch_fullscreen = target
            r['fullscreen'] = target
        return r

    def close_login_browser(self):
        '''回收一次性登录浏览器(关窗口 + 删本次 profile), 顺带复位窗口状态。

        2026-12-25(第五十六批): 「浏览器登录」成功/失败/超时都要走到这里 ——
        只要登录窗口还在, 下一次点「浏览器登录」就可能复用上一个号的浏览器。
        '''
        self._close_scratch()
        self._scratch_on_screen = False
        self._scratch_fullscreen = False

    def close_scratch_idle(self) -> dict:
        """扫码收尾后自动回收 scratch 浏览器(2026-10-29: 用户反馈"登录开一个
        chrome、对话又开一个, 为什么这么多")。

        scratch 窗口的使命(扫码登录/掉队检测)在账号落盘后就结束了, 无人显式
        占用时应主动关掉 —— 释放一整个 Chromium 的内存, 对话期内存=每账号一个。
        保留 profile(HTTP 缓存), 下次扫码/「打开豆包浏览器」仍能快速就绪。
        """
        if self._scratch_ctx is None:
            return {'ok': True, 'closed': False, 'msg': 'scratch 未打开, 无需回收'}
        self._close_scratch(keep_profile=True)
        self._scratch_on_screen = False
        self._scratch_fullscreen = False
        self._log('scratch 登录浏览器已自动回收(账号已落盘, profile 缓存保留)')
        return {'ok': True, 'closed': True, 'msg': 'scratch 已回收'}

    def set_account_on_screen(self, on: bool) -> dict:
        """把本账号自己的浏览器窗口调到屏幕上/收回(问题3: 每窗口独立按钮)。
        收回屏幕外即退出全屏(2026-10-29 问题3)。"""
        if self.context is None or self.page is None:
            return {'ok': False, 'msg': '该账号浏览器还没打开(提交任务或点「打开浏览器」后才有)'}
        try:
            self.page.evaluate('1')
        except Exception:  # noqa: BLE001
            return {'ok': False, 'msg': '该账号浏览器页面已失效, 请重新打开'}
        r = _move_window(self.context, self.page, on)
        if r.get('ok'):
            self._on_screen = bool(on)
            if not on:
                self._fullscreen = False
        return r

    def set_account_fullscreen(self, on: bool = None) -> dict:
        """本账号窗口全屏/退出全屏(2026-10-29 问题3)。on=None=取反; 全屏自动上屏。"""
        if self.context is None or self.page is None:
            return {'ok': False, 'msg': '该账号浏览器还没打开(提交任务或点「打开浏览器」后才有)'}
        try:
            self.page.evaluate('1')
        except Exception:  # noqa: BLE001
            return {'ok': False, 'msg': '该账号浏览器页面已失效, 请重新打开'}
        target = (not self._fullscreen) if on is None else bool(on)
        r = _move_window(self.context, self.page, True, fullscreen=target)
        if r.get('ok'):
            self._on_screen = True
            self._fullscreen = target
            r['fullscreen'] = target
        return r

    def _close_scratch(self, keep_profile: bool = False):
        try:
            if self._scratch_ctx is not None:
                self._scratch_ctx.close()
        except Exception as e:  # noqa: BLE001
            self._log('关闭 scratch context 异常(忽略): %s' % e)
        self._scratch_ctx = None
        prof = self._scratch_profile or paths.profiles_dir('_scratch')
        self._scratch_profile = ''
        if keep_profile:
            # 自动回收路径(2026-10-29): 保留 profile = 保留 HTTP 磁盘缓存,
            # 下次扫码/打开浏览器复用缓存依然秒开; 残留 cookie 由扫码前的
            # deep_clean 统一清掉, 不影响"全新身份"。
            return
        try:
            _rmtree(prof)
        except Exception:  # noqa: BLE001
            pass


class AccountManager:
    """账号工作线程注册表 + 统一 dispatch 入口(线程安全)。"""

    def __init__(self, log_fn=None, ext_names: list = None, busy_check=None):
        self._log = log_fn or log
        self._ext_names = ext_names     # 下发给全部 AccountWorker 的扩展白名单
        self._workers = {}             # key -> AccountWorker
        self._lock = threading.RLock()
        self._gc_stop = threading.Event()
        self._gc_thread = None
        # busy_check(): 有在途/排队任务时返回 True —— 此时不做空闲回收。
        # LRU 轮换下账号可能刚被回收又要冷启动(约 7 秒), 用户批量跑任务时
        # 回收反而拖慢派发; 只在真正空闲(用户没在跑活)时才释放内存。
        self._busy_check = busy_check
        # 2026-12-23(第三十三批): 浏览器登录后那个"收起来但不关"的 Chrome 归哪个账号
        self._scratch_login_key = ''

    def _worker(self, key: str) -> AccountWorker:
        with self._lock:
            w = self._workers.get(key)
            if not w or not w.is_alive():
                w = AccountWorker(key, self._log, account_count=self._account_total())
                w.start()
                self._workers[key] = w
            return w

    def _account_total(self) -> int:
        """本机已落盘的豆包账号总数(内存护栏按账号数收紧 V8 上限)。

        读账号目录的文件名即可, 不解密 —— 每次只数文件, 开销可忽略。
        """
        try:
            d = doubao_auth.accounts_dir()
            if not os.path.isdir(d):
                return 1
            n = sum(1 for fn in os.listdir(d) if fn.endswith('.json'))
            return max(1, n)
        except Exception:  # noqa: BLE001 数不出来按 1 个算
            return 1

    def dispatch(self, key: str, fn, timeout: float = None, business: bool = True):
        """把 fn(worker) 投递到 key 账号的属主线程执行, 阻塞返回结果。

        business=True(默认)记为"业务使用"(刷新该账号的空闲计时);
        business=False 用于监控截图这类旁路调用 —— 它不该把账号一直保活,
        否则空闲回收永远等不到(监控浮窗一直在轮询)。
        """
        w = self._worker(key)
        if business:
            w._last_use = time.time()
        return w.submit(fn, timeout=timeout)

    # ── 空闲回收(2026-11-29 性能) ──────────────────────────────
    def start_idle_gc(self):
        """启动账号浏览器空闲回收巡检(守护线程, 幂等)。

        每个账号常驻一个 Chromium(150~300MB), 账号一多机器就卡。
        这里定期把"长时间没用、且没有任务在跑、窗口没被调到屏幕上"的账号
        浏览器关掉释放内存 —— 账号线程与 profile 都保留, 下次用到重开即可。
        """
        if self._gc_thread is not None:
            return
        self._gc_stop.clear()

        def loop():
            while not self._gc_stop.wait(IDLE_GC_INTERVAL):
                try:
                    self._gc_once()
                except Exception as e:  # noqa: BLE001 回收失败不影响业务
                    self._log('账号空闲回收异常(忽略): %s' % e)

        self._gc_thread = threading.Thread(target=loop, name='t15-idle-gc',
                                           daemon=True)
        self._gc_thread.start()
        self._log('账号浏览器空闲回收已启用(闲置 %ds 自动释放内存)'
                  % IDLE_GC_SECONDS)

    def stop_idle_gc(self):
        self._gc_stop.set()
        self._gc_thread = None

    def _gc_once(self):
        now = time.time()
        try:
            if self._busy_check is not None and self._busy_check():
                return          # 用户正在跑任务 → 本轮不回收(避免冷启动拖慢派发)
        except Exception:  # noqa: BLE001 判定失败 → 保守当作"忙", 本轮不回收
            return
        with self._lock:
            workers = list(self._workers.items())
        for key, w in workers:
            if key == LOGIN_WORKER:
                continue                      # 扫码登录窗口不回收
            try:
                if w._busy:
                    continue                  # 正在跑任务/操作 → 不动
                if (now - w._last_use) < IDLE_GC_SECONDS:
                    continue
                if w._on_screen:
                    continue                  # 用户正看着这个窗口 → 不动
                if w.context is None:
                    continue                  # 已经关过
            except Exception:  # noqa: BLE001
                continue
            try:
                # 回收动作投递到属主线程执行(浏览器对象只能在属主线程操作)。
                # 二次判空闲放在 job 内部做: 检查 _busy 与投递之间可能有新任务进来,
                # 属主线程是串行的, 在 job 里再判一次才准确 —— 避免把刚派发
                # 给这个账号的任务的浏览器关掉(任务要重新冷启动 ~7 秒)。
                def _gc_job(wk):
                    if wk._busy:
                        return False
                    if (time.time() - wk._last_use) < IDLE_GC_SECONDS:
                        return False
                    if wk._on_screen or wk.context is None:
                        return False
                    wk._teardown_context()
                    return True
                if self.dispatch(key, _gc_job, timeout=8, business=False):
                    self._log('账号 %s 闲置超过 %ds, 已释放浏览器内存(下次用到自动重开)'
                              % (key, IDLE_GC_SECONDS))
            except Exception:  # noqa: BLE001 忙/失败 → 下轮再试
                continue

    def set_window_on_screen(self, key: str, on: bool = None) -> dict:
        """问题3(2026-10-28): 按 key 把"某一个"浏览器窗口调到屏幕上/收回。

        key='_scratch'(豆包浏览器/扫码窗口) 或 账号 key。不传 on = 取反。
        只操作已存在的窗口(不为移动新建浏览器)。返回 {ok, on?, msg?}。

        2026-12-23(第四十批, 客户反馈"点调到屏幕总是调出第一个账号"):
        根因不是 z 序, 是**那个账号的 Chrome 根本没开** —— 这里直接报错
        ("该账号浏览器还没打开"), 客户屏幕上原本就开着第一个账号的 Chrome,
        于是误以为"调出来的是第一个账号"。改三处:
        ① 账号浏览器没开 → 先自动把**这个账号**的浏览器打开(冷启动约 7s),
           再调屏 —— 点哪个账号就一定调出哪个账号;
        ② 同屏互斥: 调 A 上屏时, 其它还在屏上的账号窗口自动收回屏幕外,
           屏幕上永远只有一个账号 Chrome, 不会认错;
        ③ 返回值/日志点名账号(备注名 + key), 客户一眼确认调的是谁。
        """
        target = LOGIN_WORKER if key in (LOGIN_WORKER, '_scratch') else key
        with self._lock:
            w = self._workers.get(target)
            alive = bool(w is not None and w.is_alive())
        if not alive and target != LOGIN_WORKER:
            # ① 浏览器没开 → 自动打开这个账号的浏览器(不是别人的)
            rec = self._account_record(target)
            if not rec:
                return {'ok': False,
                        'msg': '找不到账号「%s」的登录态, 请重新登录' % str(target)[:12]}
            try:
                self.dispatch(target, lambda wk: wk.ensure_open(dict(rec)), timeout=150)
            except Exception as e:  # noqa: BLE001
                return {'ok': False,
                        'msg': '账号「%s」的浏览器打开失败: %s'
                               % (str(target)[:12], str(e)[:80])}
            with self._lock:
                w = self._workers.get(target)
        if not w or not w.is_alive():
            return {'ok': False,
                    'msg': '该浏览器窗口还没打开(扫码登录或提交任务后才有)'}

        def job(wk: AccountWorker):
            if target == LOGIN_WORKER:
                cur = wk._scratch_on_screen
                r = wk.set_scratch_on_screen((not cur) if on is None else bool(on))
            else:
                if wk.context is None:
                    return {'ok': False, 'msg': '该账号浏览器还没打开(提交任务或点「打开浏览器」)'}
                cur = wk._on_screen
                r = wk.set_account_on_screen((not cur) if on is None else bool(on))
            if r.get('ok'):
                r['on'] = (not cur) if on is None else bool(on)
                r['name'] = self._label(target, wk)
            self._log('调屏 key=%s on=%s ok=%s msg=%s'
                      % (key, r.get('on'), r.get('ok'), r.get('msg') or ''))
            return r
        r = w.submit(job, timeout=90)
        # ② 同屏互斥: 刚调上来的那个独占屏幕, 其它在屏窗口收回屏幕外
        if isinstance(r, dict) and r.get('ok') and r.get('on') and target != LOGIN_WORKER:
            self._hide_other_windows(target)
        return r

    def _label(self, key: str, wk=None) -> str:
        """账号显示名(优先备注名), 供日志/toast 点名用。"""
        try:
            if wk is not None and getattr(wk, 'record', None):
                nm = str(wk.record.get('name') or '')
                if nm:
                    return '%s(%s)' % (nm, str(key)[:8])
        except Exception:  # noqa: BLE001
            pass
        return str(key)[:8]

    def _account_record(self, key: str):
        """按 key 取账号落盘记录(供"自动打开该账号浏览器"用)。"""
        try:
            rec = doubao_auth.load_account(key)
            if rec:
                return rec
        except Exception:  # noqa: BLE001
            pass
        try:
            for rec in doubao_auth.list_accounts() or []:
                if str(rec.get('key')) == str(key):
                    return rec
        except Exception:  # noqa: BLE001
            pass
        return None

    def _hide_other_windows(self, keep_key: str):
        """同屏互斥: 把其它还在屏幕上的账号窗口收回屏幕外。

        2026-12-23(第四十批): 多个账号窗口都调过屏幕时会叠在同一坐标, 屏幕上
        看着像"一直是第一个账号" —— 只留刚调上来的那个在屏, 其余收回。
        """
        with self._lock:
            others = [(k, w) for k, w in list(self._workers.items())
                      if k != keep_key and w is not None and w.is_alive()
                      and w.context is not None]
        for k, w in others:
            try:
                if not w._on_screen:
                    continue
                w.submit(lambda wk: wk.set_account_on_screen(False), timeout=20)
                self._log('调屏互斥: 账号 %s 的窗口已收回屏幕外' % str(k)[:12])
            except Exception as e:  # noqa: BLE001
                self._log('收回账号 %s 窗口失败(忽略): %s' % (str(k)[:12], e))

    def set_window_fullscreen(self, key: str, on: bool = None) -> dict:
        """2026-10-29 问题3: 按 key 把某个浏览器窗口全屏/退出全屏(on=None=取反)。

        全屏 = 调到屏幕上 + windowState 'fullscreen'; key 语义与
        set_window_on_screen 完全一致('_scratch'/'_login' 或账号 key)。
        """
        target = LOGIN_WORKER if key in (LOGIN_WORKER, '_scratch') else key
        with self._lock:
            w = self._workers.get(target)
            if not w or not w.is_alive():
                return {'ok': False,
                        'msg': '该浏览器窗口还没打开(扫码登录或提交任务后才有)'}

        def job(wk: AccountWorker):
            if target == LOGIN_WORKER:
                r = wk.set_scratch_fullscreen(on)
            else:
                r = wk.set_account_fullscreen(on)
            if r.get('ok'):
                r['name'] = self._label(target, wk)
            self._log('全屏 key=%s fullscreen=%s ok=%s msg=%s'
                      % (key, r.get('fullscreen'), r.get('ok'), r.get('msg') or ''))
            return r
        return w.submit(job, timeout=30)

    def window_states(self) -> dict:
        """全部已存在窗口的在屏/全屏状态快照(2026-10-30 问题4, UI 按钮状态化用)。

        只读 worker 的普通布尔属性(不经 playwright 对象, 无线程安全问题);
        未打开的 key 不出现在结果里, UI 按"屏幕外"处理。
        """
        out = {}
        with self._lock:
            for key, w in list(self._workers.items()):
                if not w.is_alive():
                    continue
                if key == LOGIN_WORKER:
                    out['_scratch'] = {'on_screen': bool(w._scratch_on_screen),
                                       'fullscreen': bool(w._scratch_fullscreen),
                                       'open': w._scratch_ctx is not None}
                else:
                    # 2026-12-23(第四十批): 补 open —— UI 要知道"这个账号的 Chrome
                    # 到底开没开", 才能决定「打开浏览器」按钮该不该出现(已开就别重复给)。
                    out[key] = {'on_screen': bool(w._on_screen),
                                'fullscreen': bool(w._fullscreen),
                                'open': w.context is not None}
        return out

    def snapshot_all(self) -> list:
        """全部"已存在"账号窗口的画面快照(供 UI「看看浏览器」弹窗轮询)。

        只遍历已创建的 worker(不会为了截图去新建线程/浏览器); 某个窗口取图
        失败/超时就跳过, 绝不让监控拖垮业务。login 线程('_login')在扫码期间
        持有登录页 context, 是扫码监控的主要画面来源。
        """
        shots = []
        for key in list(self._workers.keys()):
            try:
                # business=False: 监控截图不算"业务使用", 否则浮窗一直开着
                # 就把每个账号都保活, 空闲回收永远等不到。
                s = self.dispatch(key, lambda w: w.snapshot(), timeout=10,
                                  business=False)
            except Exception:  # noqa: BLE001 单窗口失败不影响其它画面
                continue
            if s:
                s['key'] = key
                shots.append(s)
        return shots

    # ── 兼容 bridge 的对外 API ──
    def open_account(self, record: dict, visible: bool = False,
                     timeout: int = 120, fresh: bool = False) -> dict:
        """打开(或复用)账号 context, 返回轻量快照(对象不出属主线程)。

        timeout 可调: 扫码后的预热打开要走"真校验登录"(最多 ~25s 轮询), 给足余量。
        fresh=True(2026-11-03): 扫码刚成功的快速通道 —— 跳过 passport 校验轮,
        goto 只等 commit, 启动耗时 45.7s → ~15s(慢机实测), 发送前检查兜底登录态。
        """
        key = record.get('key') or doubao_auth.save_account(record)
        self.dispatch(key, lambda w: w.ensure_open(dict(record), fresh=fresh),
                      timeout=timeout)
        return {'key': key, 'name': record.get('name') or key}

    def _close_account_context(self, key: str):
        '''只关已存在 worker 的 context(没有 worker 就不新建线程)。'''
        key = str(key or '')
        if not key:
            return
        with self._lock:
            w = self._workers.get(key)
        if w is None:
            return
        try:
            self.dispatch(key, lambda wk: wk._teardown_context(), timeout=30)
        except Exception as e:  # noqa: BLE001 关不掉不拦后续流程
            self._log('关闭账号 %s context 异常(忽略): %s' % (key, e))

    def close(self, key: str):
        try:
            self.dispatch(key, lambda w: w.teardown(), timeout=30)
        except Exception as e:  # noqa: BLE001
            self._log('关闭账号 %s 异常(忽略): %s' % (key, e))

    def close_all(self):
        for key in list(self._workers.keys()):
            self.close(key)

    def stop(self):
        """关闭全部 context 并结束工作线程(进程退出前调用)。"""
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for w in workers:
            w._jobs.put(None)              # 线程主体收到 None: teardown + pw.stop 后退出
        deadline = time.time() + 10
        for w in workers:
            try:
                w.join(timeout=max(0.1, deadline - time.time()))
            except Exception:  # noqa: BLE001
                pass

    # ── 登录入口(scratch 常驻 context, 专属 '_login' 线程) ──
    def qr_login(self, visible: bool = False, on_qr_png=None, stale=None,
                 on_confirmed=None) -> dict:
        def job(w: AccountWorker):
            from playwright.sync_api import sync_playwright
            _t0 = time.time()
            # 2026-11-04 用户要求多打日志: 预热已移除, 点扫码=按需现开, 每步耗时
            # 落日志, 报障时一眼看出慢在 启动/换页/导航/清理 哪一段
            self._log('qr 收到扫码登录请求, 按需现开登录浏览器(无预热)')
            if w._pw is None:
                w._pw = sync_playwright().start()
                w._chromium_exe = chromium_mod.ensure(log=self._log)
            # 2026-10-28: 深清理已前移到 doubao_auth.qr_login 内(扫码前整站清,
            # 防共享 scratch 残留上个账号的 cookie/localStorage 身份污染新会话)
            _ts = time.time()
            context, page = w.ensure_scratch()
            self._log('qr 登录浏览器就绪(%.1fs, 冷启动或复用)' % (time.time() - _ts))
            # 2026-11-04 用户实测: 预热留下的旧页面(旧 SPA 状态+受 SW 控制的旧文档)
            # 复用给扫码时登录面板点不开 → 105s 失败。扫码一律换全新 page,
            # 旧页面全关(隔离残留, 成本 ~0.1s; 深清理负责站点数据, 这里负责页面状态)。
            _ts = time.time()
            _fp = w.fresh_scratch_page()
            if _fp is not None:
                page = _fp
                self._log('qr 已换全新页面扫码(旧页面已关闭, 隔离预热/上次残留, %.1fs)'
                          % (time.time() - _ts))
            else:
                self._log('qr 全新页面创建失败, 复用现有页面继续(%.1fs)'
                          % (time.time() - _ts))

            def _flow(ctx, pg):
                return doubao_auth.qr_login(ctx, pg, on_qr_png=on_qr_png,
                                            stale=stale, log_fn=self._log,
                                            notify=on_confirmed)
            try:
                rec = _flow(context, page)
            except Exception as e:
                # 2026-11-03 慢机实测: 冷启动后首次 CDP 操作期间浏览器进程偶发崩溃
                # (TargetClosedError), 之前直接把异常抛给 UI → 用户再点一次登录、
                # 又一轮深清理。这里原地重建 scratch(新 context 已暖)自动重试一次,
                # 二轮通常 30s 内出码。只认 TargetClosed, 其它异常原样抛。
                _tc = type(e).__name__
                if 'TargetClosed' not in _tc and 'Target closed' not in str(e):
                    raise
                self._log('qr 登录中浏览器崩溃(%s), 重建 scratch 后自动重试一次' % _tc)
                w._close_scratch(keep_profile=True)
                context, page = w.ensure_scratch()
                _fp = w.fresh_scratch_page()
                if _fp is not None:
                    page = _fp
                rec = _flow(context, page)
            key = doubao_auth.save_account(rec)
            self._log('扫码登录完成: key=%s name=%r cookies=%d条 总耗时=%.1fs'
                      % (key, rec.get('name') or '', len(rec.get('cookies') or {}),
                         time.time() - _t0))
            return {'key': key, 'name': rec.get('name') or '',
                    'avatar': rec.get('avatar') or ''}
        # 2026-10-27: qr_login 复用常驻 scratch context(失败/取消后页面留在豆包
        # 首页, 监控持续有画面, 重试秒开); 三轮等码(55s+45s+40s)+扫码60s。
        # 2026-11-03: 420→600 —— 慢机冷启动深清理能拖 2 分钟(实测 113s), 420s
        # 会在"一切正常只是机器慢"时把还在推进的扫码流程拦腰掐断。
        # 2026-11-18: 600→900 —— 慢机修复新增"面板出码窗口延长"(每轮最多 +40s)
        # 与面板验证窗加长, 慢机最坏总时长上探, 别在流程仍在推进时掐断。
        return self.dispatch(LOGIN_WORKER, job, timeout=900)

    # warm_scratch 已移除(2026-11-04 用户实测 1.0.78 三连翻车): 无账号首启不再
    # 后台预热 scratch 登录浏览器 —— 预热窗口与扫码流程复用同一 scratch, 残留的
    # 旧页面/旧 SPA 状态多次干扰首扫(点不开面板/出不了码/出码后等不到登录确认)。
    # 现在「扫码登录」时按需现开 + 全新 page, 冷启动成本(~6s)由登录流程自身消化,
    # 换取链路确定性; profile 缓存仍在, 二次扫码依然秒开。

    # ── 浏览器登录(RB 式, 2026-12-23 第三十三批) ──────────────────
    def browser_login(self, timeout: int = 300, on_status=None) -> dict:
        """弹一个真正的 Chrome 窗口让客户登录豆包账号(RB 那套「浏览器登录」的路子)。

        跟 RB 唯一的不同(用户 2026-12-23 明确要求): **登录成功后不关 Chrome**,
        只把它收起到任务栏 —— 豆包后续的对话要用这个已登录的浏览器。
        """
        def job(w: AccountWorker):
            from playwright.sync_api import sync_playwright
            _t0 = time.time()
            if w._pw is None:
                w._pw = sync_playwright().start()
                w._chromium_exe = chromium_mod.ensure(log=self._log)
            # ★ 2026-12-25(第五十六批, 用户原话"每次点击豆包浏览器应该是开启一个
            #   无痕浏览器打开, 不然每次点击都是同一个浏览器, 导致登陆不了第二个账号"):
            #   每次「浏览器登录」都开一个**全新的一次性 profile**(独立目录, 用完即删)
            #   —— 等价于无痕窗口: 不带任何上一个号的 cookie / localStorage 身份。
            #   老版复用共享的 '_scratch' profile: 第二个号打开的还是第一个号已登录的
            #   浏览器, 豆包判定"已登录", 客户登不进第二个号(账号之间彻底串了)。
            tag = '_login_%d' % int(time.time() * 1000)
            w.close_login_browser()            # 关掉上一个登录窗口 + 删掉它的 profile
            context, page = w.ensure_scratch(profile_tag=tag)
            self._log('浏览器登录: 已开全新隔离浏览器(profile=%s, 全新身份)' % tag)
            pg = w.fresh_scratch_page()
            if pg is not None:
                page = pg
            # 窗口开到屏幕上, 客户能看见能点(guard=False: 登录窗口不挂"防误关",
            # 客户手动关掉时我们要能如实告诉他"已取消登录")
            _move_window(context, page, True, guard=False)
            try:
                page.goto('https://www.doubao.com/chat/',
                          wait_until='domcontentloaded', timeout=60000)
            except Exception as e:  # noqa: BLE001 页面打不开也继续等(可能是网络抖动)
                self._log('浏览器登录: 打开豆包页失败(继续等登录): %s' % e)
            # 2026-12-23(第四十批): 打开豆包页后自动点一下「登录」, 把登录框弹出来
            # (客户要求: 不用自己满屏找登录入口)。弹不出来也不影响登录流程 ——
            # 客户仍可手动点, 只是状态提示里会写清楚。
            try:
                page.wait_for_timeout(1500)
            except Exception:  # noqa: BLE001
                pass
            popped = _auto_open_login_panel(page, self._log)
            if on_status:
                if popped:
                    on_status('已自动弹出登录框, 请在弹出的浏览器窗口里完成登录')
                else:
                    on_status('请在弹出的浏览器窗口里点右上角「登录」完成登录'
                              '(没能自动弹出登录框)')
            deadline = time.time() + max(60, int(timeout or 300))
            last_note = 0.0
            while time.time() < deadline:
                try:
                    ps = doubao_auth.passport_session(page)
                except Exception:  # noqa: BLE001 页面还在跳转
                    ps = {}
                if ps.get('state') == 'ok':
                    self._log('浏览器登录: 服务端已确认登录(uid=%s…, %.1fs)'
                              % (str(ps.get('uid') or '')[:6], time.time() - _t0))
                    try:
                        lst = doubao_auth.wait_login_cookies(context)
                    except Exception as e:  # noqa: BLE001
                        self._log('浏览器登录: 收尾 cookie 失败(继续): %s' % e)
                        lst = None
                    for _ in range(2):
                        try:
                            if doubao_auth.dismiss_popups(page) == 0:
                                break
                        except Exception:  # noqa: BLE001
                            break
                        page.wait_for_timeout(600)
                    rec = doubao_auth.collect_record(context, page, cookie_list=lst,
                                                     nick=str(ps.get('name') or ''))
                    rec['login_mode'] = 'browser'
                    key = doubao_auth.save_account(rec)
                    # ★ 2026-12-23(第四十批): 登录用的 Chrome **直接关闭** ——
                    #   账号 cookie 已经收进账号记录了, 账号自己的浏览器随后另起一个,
                    #   留着这个登录窗口只会让客户看到两个 Chrome(客户 2026-12-23 反馈)。
                    self._scratch_login_key = ''
                    closed_ok = True
                    try:
                        w._close_scratch()          # 关 context + 清掉 scratch profile
                    except Exception as e:  # noqa: BLE001
                        closed_ok = False
                        self._log('浏览器登录: 关闭登录窗口异常(忽略): %s' % str(e)[:80])
                    w._scratch_on_screen = False
                    w._scratch_fullscreen = False
                    self._log('浏览器登录完成: key=%s 登录窗口已关闭 ok=%s 耗时=%.1fs'
                              % (key, closed_ok, time.time() - _t0))
                    return {'key': key, 'name': rec.get('name') or '',
                            'avatar': rec.get('avatar') or '',
                            'closed': bool(closed_ok)}
                if _browser_gone(page, context):
                    raise RuntimeError('浏览器窗口已被关闭, 已取消登录'
                                       '(要继续请重新点「浏览器登录」)')
                now = time.time()
                if now - last_note > 10:
                    last_note = now
                    if on_status:
                        on_status('等待登录…(还剩 %d 秒)' % max(0, int(deadline - now)))
                time.sleep(2)
            raise RuntimeError('浏览器登录超时(%d 秒), 没检测到登录成功; '
                               '请确认在弹出的窗口里完成了登录' % int(timeout or 300))
        try:
            return self.dispatch(LOGIN_WORKER, job,
                                 timeout=max(180, int(timeout or 300) + 120))
        finally:
            # 失败/超时也必须回收: 登录窗口留着, 下次点「浏览器登录」还会复用它 →
            # 第二个豆包号登不进去(本次要的就是"每次都是新浏览器")。
            try:
                self.dispatch(LOGIN_WORKER, lambda w: w.close_login_browser(),
                              timeout=30)
            except Exception as e:  # noqa: BLE001 回收失败不外溢
                self._log('浏览器登录: 回收一次性浏览器异常(忽略): %s' % str(e)[:80])

    def show_login_browser(self, key: str) -> dict:
        """把浏览器登录时留下的那个 Chrome 叫回屏幕(豆包对话要用)。"""
        key = str(key or '')
        with self._lock:
            owner = self._scratch_login_key
        if owner and key and owner != key:
            return {'ok': False,
                    'msg': '当前登录浏览器属于另一个账号(%s), 先用它或重新登录一次'
                           % owner[:10]}
        def job(w: AccountWorker):
            if w._scratch_ctx is None:
                return {'ok': False, 'msg': '登录用的浏览器已经关闭了, 请重新登录一次'}
            page = w._scratch_ctx.pages[0] if w._scratch_ctx.pages \
                else w._scratch_ctx.new_page()
            r = _move_window(w._scratch_ctx, page, True, guard=False)
            if r.get('ok'):
                try:
                    page.bring_to_front()
                except Exception:  # noqa: BLE001
                    pass
            return r
        return self.dispatch(LOGIN_WORKER, job, timeout=60)

    def set_scratch_on_screen(self, on: bool) -> dict:
        def job(w: AccountWorker):
            return w.set_scratch_on_screen(on)
        return self.dispatch(LOGIN_WORKER, job, timeout=30)

    def scratch_session_state(self) -> dict:
        """scratch 浏览器是否已有豆包会话(扫码后掉队检测轮询)。属主线程执行。"""
        def job(w: AccountWorker):
            if w._scratch_ctx is None:
                return {'session': False}
            try:
                return {'session': bool(doubao_auth.cookie_map(w._scratch_ctx).get('sessionid'))}
            except Exception:  # noqa: BLE001
                return {'session': False}
        return self.dispatch(LOGIN_WORKER, job, timeout=30)

    def collect_scratch_account(self) -> dict:
        """scratch 页已登录 → 组装账号记录并落盘。返回 {key,name,existed}。"""
        def job(w: AccountWorker):
            if w._scratch_ctx is None:
                raise RuntimeError('浏览器未打开')
            page = w._scratch_ctx.pages[0] if w._scratch_ctx.pages else None
            if page is None:
                raise RuntimeError('浏览器没有可用页面')
            # 掉队检测路径可能扫完立刻进来: 同样 passport 权威判定 + 快速收尾(问题1)
            lst = None
            try:
                ps = doubao_auth.passport_session(page)
                if ps.get('state') == 'ok':
                    lst = doubao_auth.wait_login_cookies(w._scratch_ctx)
                else:
                    lst = doubao_auth.wait_cookies_stable(w._scratch_ctx, log_fn=self._log)
            except Exception:  # noqa: BLE001
                pass
            rec = doubao_auth._collect_record(w._scratch_ctx, page, cookie_list=lst)
            self._log('掉队补录采集完成: cookies=%d条 name=%r'
                      % (len(rec.get('cookies') or {}), rec.get('name') or ''))
            import hashlib
            key_hint = 'acc' + hashlib.sha1(
                (rec.get('cookies') or {}).get('sessionid', '').encode()).hexdigest()[:10]
            existed = any(a.get('key') == key_hint for a in doubao_auth.list_accounts())
            key = doubao_auth.save_account(rec)
            return {'key': key, 'name': rec.get('name') or '', 'existed': existed}
        return self.dispatch(LOGIN_WORKER, job, timeout=90)

    def open_scratch_browser(self) -> dict:
        """常驻打开内置浏览器并停在豆包首页(「看看浏览器」的画面来源)。"""
        def job(w: AccountWorker):
            context, page = w.ensure_scratch()
            if '/chat' not in (page.url or ''):
                page.goto('https://www.doubao.com/chat/',
                          wait_until='domcontentloaded', timeout=30000)
            # 首开常弹「下载豆包电脑版」radix dialog, 盖住页面(问题6)
            try:
                doubao_auth.dismiss_popups(page)
            except Exception:  # noqa: BLE001
                pass
            return {'url': page.url}
        return self.dispatch(LOGIN_WORKER, job, timeout=120)

    def close_scratch_idle(self) -> dict:
        """扫码收尾后回收 scratch 浏览器(登录/对话只留账号自己的 chrome)。

        在 _login 属主线程执行; 无 scratch 时幂等返回。失败不外溢(回收只是
        内存优化, 不能影响登录结果)。
        """
        def job(w: AccountWorker):
            return w.close_scratch_idle()
        try:
            return self.dispatch(LOGIN_WORKER, job, timeout=30)
        except Exception as e:  # noqa: BLE001
            self._log('回收 scratch 失败(忽略): %s' % e)
            return {'ok': False, 'msg': str(e)}

    def import_login(self, cookie_map: dict, user_agent: str = '',
                     fingerprint: dict = None, name: str = '', visible: bool = False) -> dict:
        def job(w: AccountWorker):
            from playwright.sync_api import sync_playwright
            if w._pw is None:
                w._pw = sync_playwright().start()
                w._chromium_exe = chromium_mod.ensure(log=self._log)
            ext_dirs = ext_mod.find_extensions(self._log)
            # 一次性临时 profile(毫秒级唯一): 导入用的浏览器跟任何账号的浏览器无关,
            # 导入完整个目录删掉, 不留任何上一个号的 cookie/localStorage。
            profile = paths.profiles_dir('_imp_tmp_%d' % int(time.time() * 1000))
            try:
                _rmtree(profile)          # 上次残留先清干净
            except Exception:  # noqa: BLE001
                pass
            kwargs = {
                'user_data_dir': profile,
                'args': chromium_mod.launch_args(ext_dirs, visible=visible),
                'viewport': {'width': 1600, 'height': 900},
                'locale': 'zh-CN',
                'accept_downloads': True,
                'headless': (sys.platform != 'win32') and not visible,
            }
            if user_agent:
                kwargs['user_agent'] = user_agent
            if w._chromium_exe:
                kwargs['executable_path'] = w._chromium_exe
            context = w._pw.chromium.launch_persistent_context(**kwargs)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                rec = doubao_auth.import_login(context, page, cookie_map, user_agent=user_agent,
                                               fingerprint=fingerprint, name=name)
                # 导入成功: 账号记录落盘 + 正式 profile 现开一个 context(临时 tmp 目录丢弃)
                key = doubao_auth.save_account(rec)
                # ★ 2026-12-25(第五十六批): 导入即重置该账号的浏览器身份 ——
                #   关掉旧窗口 + 删掉旧 profile, 免得新 cookie 叠在旧身份上
                #   (localStorage/IndexedDB 里的 device_id 残留会让豆包判"混装")。
                self._close_account_context(key)
                try:
                    _rmtree(paths.profiles_dir(key))
                except Exception as e:  # noqa: BLE001
                    self._log('cookie 导入: 清旧 profile 异常(忽略): %s' % str(e)[:80])
                self.open_account(rec, visible=visible)
                return {'key': key, 'name': rec.get('name') or '',
                        'avatar': rec.get('avatar') or ''}
            finally:
                try:
                    context.close()
                except Exception:  # noqa: BLE001
                    pass
                _rmtree(profile)
        return self.dispatch(LOGIN_WORKER, job, timeout=180)

# -*- coding: utf-8 -*-
"""豆包九宫格人机校验的「人工处理」链路(2026-12-20)。

背景: 九宫格校验原来走「AI 识图 + 自动拖拽」, 客户全程无感。
按新需求改成: 检测到校验 → EXE 弹窗提示 → 客户点「确定」→ 把该账号的豆包
浏览器调到屏幕并置于 EXE 之上 → 客户手动拖完 → 任务继续。

两个硬约束(踩过才知道):
  ① playwright 的 sync API 只能在创建它的那个线程用。账号浏览器跑在
     「账号 worker 线程」上, 所以调屏必须由那个线程自己做 —— 不能从 UI 线程
     走 manager.submit(), 那会等正在跑本任务的 worker, 直接死锁。
     本模块只提供纯 ctypes 的窗口置顶(不碰 playwright), 调屏由调用线程自行完成。
  ② 跨线程只传 threading.Event, 绝不传 playwright 对象。
"""
import ctypes
import sys
import threading
import time

CHROME_CLASS_PREFIX = 'Chrome_WidgetWin_1'
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_RESTORE = 9
SW_MINIMIZE = 6
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
# 豆包页面标题标记: 弹校验时给页面打的账号标记(「收回浏览器」按它认领窗口)
CAPTCHA_MARKER = '【待人机校验】'
# manager._move_window 把窗口放到屏幕的哪个位置 —— 置顶兜底时按这个位置认领窗口
MOVE_LEFT = 30
MOVE_TOP = 30
# 2026-12-20 复查: EXE 遮罩上的「收回浏览器」卡片在**屏幕正中间**(EXE 窗口居中,
# 卡片在窗口居中)。浏览器一旦置顶就正好压住它 → 客户看不见也点不到那个按钮,
# 功能等于没有。所以置顶前把浏览器挪到屏幕一侧, 给中间让出位置。
CARD_KEEP_CLEAR_W = 300     # 卡片半宽(按 560 宽估)
CARD_KEEP_CLEAR_H = 200     # 卡片半高
MIN_DOCK_WIDTH = 520        # 浏览器窄于此就别挪了(九宫格会显示不下)


class CaptchaGate:
    """一次人机校验的人工处理门闩(跨线程只用 Event 通信)。"""

    def __init__(self, account_key: str = '', account_name: str = ''):
        self.account_key = account_key or ''
        self.account_name = account_name or ''
        self.confirmed = threading.Event()   # 客户在弹窗点了「确定」
        self.opened = threading.Event()       # 浏览器已调到屏幕并置顶
        self.resolved = threading.Event()     # 客户已把校验做完
        self.open_result = {}
        self.title_backup = ''               # 改标题前的原标题(处理完还原)
        self.on_event = None                 # fn(stage, payload) → 推 UI 事件

    # ── UI 线程侧 ──
    def confirm(self):
        self.confirmed.set()

    def wait_confirm(self, timeout: float) -> bool:
        return self.confirmed.wait(timeout)

    # ── 账号 worker 线程侧 ──
    def mark_opened(self, result: dict = None):
        self.open_result = dict(result or {})
        self.opened.set()
        self.notify('opened', self.open_result)

    def mark_resolved(self):
        self.resolved.set()
        self.notify('resolved')

    def notify(self, stage: str, payload: dict = None):
        """把处理阶段推给 UI(opened/resolved/failed); UI 断线也不许抛。"""
        fn = self.on_event
        if fn is None:
            return
        try:
            fn(str(stage), dict(payload or {}))
        except Exception:  # noqa: BLE001 推不动就算了, 主流程不依赖 UI
            pass

    def is_resolved(self) -> bool:
        return self.resolved.is_set()


def _user32():
    """取 user32 并声明好 argtypes/restype。

    64 位下 HWND 是 64 位值, ctypes 默认按 C int(32 位)传参 → 句柄被截断,
    SetWindowPos 会作用到野窗口上(报「无效句柄」或直接失败)。必须显式声明。
    非 Windows 返回 None(整套置顶能力降级为「只调屏不置顶」)。
    """
    if sys.platform != 'win32':
        return None
    try:
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_uint]
        user32.SetWindowPos.restype = ctypes.c_bool
        # 2026-12-20 复查: 「收回浏览器」要**真的收回才算成功**。Win32 失败只返回
        # FALSE、不抛异常 → 光看返回值会误判成功(遮罩被解锁, 浏览器还压着 EXE)。
        # 收回后回头校验窗口状态: 窗口还在? 最小化了? 置顶摘掉了?
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = ctypes.c_bool
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = ctypes.c_bool
        try:
            user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        except Exception:  # noqa: BLE001 老系统没有 64 位版本 → 退 32 位接口
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        user32.EnumWindows.argtypes = [
            ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM),
            wintypes.LPARAM]
        user32.EnumWindows.restype = ctypes.c_bool
        return user32
    except Exception:  # noqa: BLE001
        return None


def _enum_chrome_windows():
    """枚举 Chromium 顶层窗口 → [(hwnd, title, pid, (l, t, r, b))]。"""
    user32 = _user32()
    if user32 is None:
        return []
    try:
        from ctypes import wintypes
    except Exception:  # noqa: BLE001
        return []
    out = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        try:
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            if not (cls_buf.value or '').startswith(CHROME_CLASS_PREFIX):
                return True
            title_buf = ctypes.create_unicode_buffer(512)
            try:
                user32.GetWindowTextW(hwnd, title_buf, 512)
            except Exception:  # noqa: BLE001
                pass
            pid = wintypes.DWORD()
            try:
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            except Exception:  # noqa: BLE001
                pass
            rect = wintypes.RECT()
            try:
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
            except Exception:  # noqa: BLE001
                pass
            out.append((int(hwnd), title_buf.value or '', int(pid.value),
                        (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))))
        except Exception:  # noqa: BLE001 枚举中任何异常都不许中断整轮
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:  # noqa: BLE001
        return []
    return out


def mark_page_title(page, label: str) -> str:
    """给豆包页面标题打个可识别标记(客户一眼知道弹出来的是哪个号的窗口)。

    返回改之前的原标题(处理完可还原); 失败返回空串。
    """
    try:
        old = page.evaluate("() => (document.title || '')")
    except Exception:  # noqa: BLE001
        old = ''
    try:
        page.evaluate("(t) => { try { document.title = t; } catch (e) {} }", label)
    except Exception:  # noqa: BLE001 标题打不上不影响主流程
        return ''
    return str(old or '')


def restore_page_title(page, old_title: str) -> bool:
    """还原页面标题(校验处理完调用)。"""
    if not old_title:
        return False
    try:
        page.evaluate("(t) => { try { document.title = t; } catch (e) {} }", old_title)
        return True
    except Exception:  # noqa: BLE001
        return False


def _pick_chrome_window(hint: str = '', marker: str = '', allow_positional: bool = True,
                        allow_foreground: bool = True):
    """认领要操作的那个豆包浏览器窗口 → (hwnd, title, pid, rect) 或 None。

    认领策略(与「置顶」共用, 抽出来给「收回」复用):
      ① 前台窗口就是刚 bring_to_front 的那个(最准);
      ② 标题命中 hint(我们给页面打的账号标记);
      ③ 标题命中 marker(只要带这个标记的窗口 —— 用于「收回」时只认自家校验窗口);
      ④ 兜底: 屏幕上、且最靠近 manager 调屏用的 (30, 30) 的那个窗口
         (别的账号窗口还留在屏幕外 -32000, 会被这一条筛掉)。
         「收回」时关掉这条 —— 收回会动到别的账号的窗口。

    2026-12-20 复查补:
      · allow_foreground=False → 连「前台窗口」都不认。收回是 UI 线程调的, 那一刻
        焦点不一定在 EXE 上(客户刚点完按钮、或者别的窗口抢了焦点), 前台分支会
        误抓客户自己的 Chrome 或别的账号的窗口。
      · 「收回」时 marker 也要置空: 目标窗口标题含 hint, hint 分支必然先命中 →
        marker 分支数学上**只会命中别的账号的窗口**(等于随机收走别人的校验窗口)。
    """
    user32 = _user32()
    if user32 is None:
        return None
    wins = _enum_chrome_windows()
    if not wins:
        return None
    target = None
    try:
        fg = int(user32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        fg = 0
    if fg and allow_foreground:
        for w in wins:
            if w[0] == fg:
                target = w
                break
    if target is None and hint:
        for w in wins:
            if hint in (w[1] or ''):
                target = w
                break
    if target is None and marker:
        for w in wins:
            if marker in (w[1] or ''):
                target = w
                break
    if target is None and allow_positional:
        best = None
        for w in wins:
            l, t, r, b = w[3]
            if (r - l) < 200 or (b - t) < 200:
                continue          # 太小的是别的辅助窗口
            if l < -1000 or t < -1000:
                continue          # 还在屏幕外 = 别的账号
            dist = abs(l - MOVE_LEFT) + abs(t - MOVE_TOP)
            if best is None or dist < best[0]:
                best = (dist, w)
        if best is not None:
            target = best[1]
    return target


def _dock_chromium_aside(user32, hwnd) -> bool:
    """把浏览器窗口挪到屏幕左侧, 给屏幕正中间(EXE 的提示卡片)让出位置。

    背景: 校验弹窗里那个「收回浏览器」按钮在 EXE 窗口正中间, 而浏览器被置顶后
    正好盖住整个屏幕中央 → 客户根本点不到那个按钮, 整个「收回浏览器」就废了。
    这里把浏览器挪到左边一块, 卡片区域就露出来了(两边同时可见)。

    屏幕太窄(挪完宽度不够显示九宫格)时**不挪**, 保持原样, 别把校验页搞得更难用。
    """
    try:
        from ctypes import wintypes
        sw = int(user32.GetSystemMetrics(0) or 0)      # SM_CXSCREEN
        sh = int(user32.GetSystemMetrics(1) or 0)      # SM_CYSCREEN
    except Exception:  # noqa: BLE001
        return False
    if sw <= 0 or sh <= 0:
        return False
    try:
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        cur_w = int(rect.right - rect.left)
        cur_h = int(rect.bottom - rect.top)
    except Exception:  # noqa: BLE001
        return False
    if cur_w <= 0 or cur_h <= 0:
        return False
    zone_l = sw // 2 - CARD_KEEP_CLEAR_W
    dock_w = min(cur_w, zone_l - 20)
    if dock_w < MIN_DOCK_WIDTH:
        return False          # 屏幕太窄, 挪了九宫格显示不下 → 保持原样
    dock_h = min(cur_h, max(200, sh - 40))
    x = 10
    y = max(0, min(int(rect.top), max(0, sh - dock_h)))
    try:
        # HWND_NOTOPMOST 顺带把置顶摘掉, 等下再置顶(顺序: 先挪位置, 再置顶)
        return bool(user32.SetWindowPos(hwnd, HWND_NOTOPMOST, x, y, dock_w, dock_h,
                                        SWP_NOACTIVATE))
    except Exception:  # noqa: BLE001
        return False


def raise_chromium_above_exe(hint: str = '') -> dict:
    """把豆包浏览器窗口提到 EXE 之上(HWND_TOPMOST)。

    认领目标窗口的三级策略:
      ① 前台窗口就是刚 bring_to_front 的那个(最准);
      ② 标题命中 hint(我们给页面打的账号标记);
      ③ 兜底: 屏幕上、且最靠近 manager 调屏用的 (30, 30) 的那个窗口
         (别的账号窗口还留在屏幕外 -32000, 会被这一条筛掉)。
    """
    user32 = _user32()
    if user32 is None:
        return {'ok': False, 'msg': '非 Windows 平台, 只调屏不置顶'}
    target = _pick_chrome_window(hint)
    if target is None:
        return {'ok': False, 'msg': '没有找到可置顶的浏览器窗口'}
    hwnd = target[0]
    try:
        user32.ShowWindow(hwnd, SW_RESTORE)
        # 2026-12-20 复查: 置顶前先把窗口挪到一侧 —— 不挪的话浏览器会正好压住
        # EXE 遮罩上那个「收回浏览器」按钮(在屏幕正中间), 客户点不到。
        docked = _dock_chromium_aside(user32, hwnd)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:  # noqa: BLE001 前台失败无所谓, TOPMOST 已经压住 EXE
            pass
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': '置顶失败: %s' % str(e)[:80]}
    return {'ok': True, 'hwnd': hwnd, 'title': target[1], 'docked': bool(docked)}


def retract_chromium(hint: str = '', marker: str = CAPTCHA_MARKER) -> dict:
    """把豆包浏览器窗口「收回去」—— 摘掉置顶 + 最小化到任务栏。

    客户在 EXE 弹窗点「收回浏览器」时调用: 窗口收回后 EXE 遮罩才能关掉,
    客户可以继续操作本程序; 还要继续过校验时, 点任务栏上的浏览器图标即可唤回。

    纯 ctypes, 不碰 playwright —— 账号 worker 线程正跑着这个任务, 从 UI 线程
    走 manager.submit 会等那个 worker → 死锁(见本模块顶部约束①)。
    """
    user32 = _user32()
    if user32 is None:
        return {'ok': False, 'msg': '非 Windows 平台, 无法收回浏览器窗口'}
    # ⚠ 2026-12-20 复查: marker 兜底分支数学上只会命中别的账号的窗口 → 收回时不认。
    #   前台窗口也不认(收回是 UI 线程调的, 焦点不一定在 EXE 上)。
    target = _pick_chrome_window(hint, marker='', allow_positional=False,
                                 allow_foreground=False)
    if target is None:
        return {'ok': False, 'msg': '没有找到可收回的浏览器窗口'}
    hwnd = target[0]
    try:
        if not user32.IsWindow(hwnd):
            return {'ok': False, 'msg': '浏览器窗口已不存在, 请重新打开校验'}
        # 先摘置顶再最小化: 只最小化的话, 窗口仍可能压在 EXE 上面
        # SWP_NOACTIVATE: 收回的瞬间别把焦点抢走(否则 EXE 闪一下)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        user32.ShowWindow(hwnd, SW_MINIMIZE)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': '收回失败: %s' % str(e)[:80]}
    # ⚠ 2026-12-20 复查(需求原话「收回成功才解锁」): Win32 失败只返回 FALSE 不抛异常,
    #   原来这里无条件 return ok=True → 收回失败前端也会把遮罩关掉, 浏览器还压着 EXE,
    #   而且按钮已经消失没法重试 = 卡死。现在回头校验窗口状态, 真的收回了才算成功。
    try:
        time.sleep(0.08)          # 等窗口状态落定
        if not user32.IsWindow(hwnd):
            return {'ok': False, 'msg': '浏览器窗口已不存在, 请重新打开校验'}
        if not user32.IsIconic(hwnd):
            return {'ok': False, 'msg': '浏览器窗口没能最小化(可能被系统拦截), 请重试'}
        st = _ex_style(user32, hwnd)
        if st is not None and (int(st) & WS_EX_TOPMOST):
            return {'ok': False, 'msg': '没能摘掉置顶, 浏览器仍压在程序上, 请重试'}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': '收回状态校验失败: %s' % str(e)[:80]}
    return {'ok': True, 'hwnd': hwnd, 'title': target[1]}


def _ex_style(user32, hwnd) -> int:
    """取窗口的扩展样式(判断还挂着 TOPMOST 没有); 取不到返回 None。"""
    try:
        fn = getattr(user32, 'GetWindowLongPtrW', None) or getattr(user32, 'GetWindowLongW', None)
        if fn is None:
            return None
        return int(fn(int(hwnd), GWL_EXSTYLE))
    except Exception:  # noqa: BLE001
        return None


def restore_chromium_zorder() -> dict:
    """取消浏览器窗口的置顶(客户处理完 / EXE 拿回焦点时调用, 免得一直压着)。"""
    user32 = _user32()
    if user32 is None:
        return {'ok': False}
    n = 0
    for w in _enum_chrome_windows():
        try:
            user32.SetWindowPos(w[0], HWND_NOTOPMOST, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
            n += 1
        except Exception:  # noqa: BLE001
            pass
    return {'ok': True, 'count': n}

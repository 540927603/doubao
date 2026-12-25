# -*- coding: utf-8 -*-
"""WebView2 运行时首启自检 + 自动补装(P0 白屏根治)。

背景(2026-12-21 客户实测): 安装期 WebView2 没装上时, 客户端打开直接白屏 ——
pywebview 5.4 的 winforms 平台模块在 webview.start() 时按注册表选后端, WebView2
缺失会静默回退 mshtml(IE)内核, Vue3 页面在 IE 引擎下渲染不出任何内容。

因此本模块必须在 webview.start() 之前完成:
- runtime_present(): 与 pywebview 5.4 _is_chromium 同源的注册表检测
  (.NET >= 4.6.2 且 EdgeUpdate Clients pv >= 86.0.622.0, HKLM/HKCU 两视图都查)
- ensure_runtime(): 缺失时自动补装 —— 优先用安装器随包释放的离线引导器
  ({app}\\webview2\\MicrosoftEdgeWebview2Setup.exe), 没有才联网下载官方引导器
  (~2MB); 引导器是机器级安装, 非管理员自动 UAC runas 提权重跑。
- 补装成功直接继续启动(后端在 start() 时才真正解析, 无需重启进程);
  补不上弹明确指引后退出, 绝不让用户看到白屏。

安装器侧(installer/setup.iss)已同步加固: 引导器打进安装包离线安装 + 安装后
注册表轮询等待生效(引导器在部分系统上先退出、真实安装后台继续, 立即检测
过早会误报"安装未完成")。本模块是最后一道兜底。
"""
import os
import subprocess
import sys
import time

WEBVIEW2_URL = 'https://go.microsoft.com/fwlink/?linkid=2124703'
BOOTSTRAP_EXE = 'MicrosoftEdgeWebview2Setup.exe'
REG_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
# pywebview 5.4 认定的最低可用版本
MIN_VERSION = (86, 0, 622, 0)
NET_RELEASE_MIN = 394802  # .NET Framework 4.6.2

MB_OKCANCEL = 0x1
MB_ICONINFORMATION = 0x40
MB_ICONWARNING = 0x30
MB_TOPMOST = 0x40000
MB_SETFOREGROUND = 0x10000
IDOK, IDCANCEL = 1, 2

CREATE_NO_WINDOW = 0x08000000

# 遮罩 loading 的固定文案(2026-12-21 用户体验: 补装期间给原生遮罩层,
# 防"白屏/卡死"观感与乱点; WebView2 缺失时 pywebview 不可用, 只能用原生窗口)
MASK_TITLE = '正在安装浏览器组件'
MASK_HINT = '首次安装约 1~2 分钟, 完成后自动进入工作台, 请勿关闭本窗口'


def _log():
    try:
        from . import logcenter
        return logcenter.log_fn('webview2')
    except Exception:  # noqa: BLE001 日志不可用绝不阻断主流程
        return lambda *a, **k: None


def _show_mask_and_run(initial: str, work_fn):
    """在全屏原生遮罩 loading 中执行 work_fn(set_status), 返回其结果。

    - tkinter 必须在主线程; 安装/轮询放后台线程, 状态经共享字典交给 UI 刷新
      (跨线程只做 dict 赋值, 不直接碰控件)。
    - tkinter 不可用(打包缺 Tcl/Tk / 极端系统)时退化为无遮罩直接执行, 不阻断。
    - 遮罩无边框置顶半透明, 用户无法误关 —— 各阶段都有超时上限, 不会永久挂住。
    """
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception:  # noqa: BLE001 原生 UI 不可用 → 退化为直接执行
        return work_fn(lambda msg: None)

    state = {'status': initial, 'done': False, 'result': None, 'phase': 0}

    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    root.overrideredirect(True)
    root.geometry('%dx%d+0+0' % (screen_w, screen_h))
    root.attributes('-topmost', True)
    try:
        root.attributes('-alpha', 0.88)
    except Exception:  # noqa: BLE001 旧系统不支持透明则不透明
        pass
    root.configure(bg='#1e2430')

    spin = tk.Label(root, text='', font=('Microsoft YaHei UI', 20),
                    bg='#1e2430', fg='#4f8cff')
    spin.place(relx=0.5, rely=0.42, anchor='center')
    title = tk.Label(root, text=MASK_TITLE, font=('Microsoft YaHei UI', 22, 'bold'),
                     bg='#1e2430', fg='#ffffff')
    title.place(relx=0.5, rely=0.5, anchor='center')
    status = tk.Label(root, text=initial, font=('Microsoft YaHei UI', 13),
                      bg='#1e2430', fg='#a8b3c5')
    status.place(relx=0.5, rely=0.58, anchor='center')
    hint = tk.Label(root, text=MASK_HINT, font=('Microsoft YaHei UI', 11),
                    bg='#1e2430', fg='#7a8496')
    hint.place(relx=0.5, rely=0.66, anchor='center')

    def set_status(msg: str):
        state['status'] = msg

    def worker():
        try:
            state['result'] = work_fn(set_status)
        except Exception:  # noqa: BLE001 兜底视为失败, 由外层弹指引
            state['result'] = False
        finally:
            state['done'] = True

    import threading
    threading.Thread(target=worker, daemon=True).start()

    spin_frames = ['●○○', '○●○', '○○●', '○●○']

    def poll():
        if state['done']:
            root.destroy()
            return
        try:
            status.config(text=state['status'])
            spin.config(text=spin_frames[state['phase'] % len(spin_frames)])
            state['phase'] += 1
        except Exception:  # noqa: BLE001 界面刷新失败不影响安装
            pass
        root.after(400, poll)

    poll()
    root.mainloop()
    return state['result']


def _msgbox(text: str, title: str, flags: int) -> int:
    try:
        import ctypes
        return int(ctypes.windll.user32.MessageBoxW(
            0, text, title, flags | MB_TOPMOST | MB_SETFOREGROUND))
    except Exception:  # noqa: BLE001 弹窗失败不阻断(极罕见)
        return IDOK


def _reg_read_pv(root, path: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(root, path) as k:
            v, _ = winreg.QueryValueEx(k, 'pv')
            return str(v)
    except Exception:  # noqa: BLE001 键不存在/权限不足都按未安装
        return ''


def _version_ge(pv: str, minimum) -> bool:
    try:
        segs = tuple(int(x) for x in pv.split('.')[:4])
        while len(segs) < 4:
            segs = segs + (0,)
        return segs >= tuple(minimum)
    except Exception:  # noqa: BLE001
        return False


def _net_ok() -> bool:
    if sys.platform != 'win32':
        return True
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full') as k:
            release, _ = winreg.QueryValueEx(k, 'Release')
        return int(release) >= NET_RELEASE_MIN
    except Exception:  # noqa: BLE001
        return False


def runtime_present() -> bool:
    """与 pywebview 5.4 winforms._is_chromium 同源的 WebView2 运行时检测。

    x64 机器上 WebView2 的真实注册表路径在 HKLM\\SOFTWARE\\WOW6432Node\\...
    (EdgeUpdate 是 32 位组件, 装在 WOW6432Node 视图下); 32 位 Python 进程的
    HKLM\\SOFTWARE\\Microsoft\\... 会被系统重定向到同一 WOW6432Node 视图。
    三条路径互补覆盖 64 位/32 位进程与用户级安装(HKCU)三种情况。"""
    if sys.platform != 'win32':
        return True  # 非开发目标平台直接放行(打包机自检等场景)
    if not _net_ok():
        return False
    import winreg
    paths = (
        (winreg.HKEY_LOCAL_MACHINE,
         r'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients' + '\\' + REG_GUID),
        (winreg.HKEY_LOCAL_MACHINE,
         r'SOFTWARE\Microsoft\EdgeUpdate\Clients' + '\\' + REG_GUID),
        (winreg.HKEY_CURRENT_USER,
         r'SOFTWARE\Microsoft\EdgeUpdate\Clients' + '\\' + REG_GUID),
    )
    for root, path in paths:
        pv = _reg_read_pv(root, path)
        if pv and _version_ge(pv, MIN_VERSION):
            return True
    return False


def _exe_dir() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _is_admin() -> bool:
    try:
        import ctypes
        return bool(int(ctypes.windll.shell32.IsUserAnAdmin()))
    except Exception:  # noqa: BLE001
        return False


def _shell_execute_runas(path: str, params: str = '') -> bool:
    """UAC 提权拉起(与 bridge._shell_execute_runas 同款), 返回是否交给 Shell。"""
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, 'runas', path, params or None, None, 1)
        return int(rc) > 32
    except Exception:  # noqa: BLE001
        return False


def find_bootstrapper(set_status=None) -> str:
    """定位可用的 WebView2 引导器: 安装包随附 → PyInstaller 附加目录 → 本地缓存 → 联网下载。

    返回本地 exe 路径; 找不到且下载失败返回 ''。"""
    log = _log()

    def _say(msg):
        if set_status:
            try:
                set_status(msg)
            except Exception:  # noqa: BLE001
                pass

    name = BOOTSTRAP_EXE
    candidates = []
    exe_dir = _exe_dir()
    candidates.append(os.path.join(exe_dir, 'webview2', name))
    internal = os.path.join(exe_dir, '_internal')
    if os.path.isdir(internal):
        candidates.append(os.path.join(internal, 'webview2', name))
    try:
        from .paths import data_dir
        cache_dir = data_dir('update')
        candidates.append(os.path.join(cache_dir, name))
    except Exception:  # noqa: BLE001 缓存目录不可用则跳过
        pass
    for c in candidates:
        if os.path.isfile(c) and os.path.getsize(c) > 500 * 1024:
            log('使用本地引导器: %s' % c)
            return c
    # 兜底: 联网下载官方 Evergreen 引导器(~2MB)
    _say('正在联网下载安装组件(约 2MB)…')
    try:
        from .paths import data_dir
        cache_dir = data_dir('update')
    except Exception:  # noqa: BLE001
        cache_dir = os.path.join(os.path.expanduser('~'), 'doubaoclient')
    dest = os.path.join(cache_dir, name)
    log('本地无引导器, 开始联网下载: %s' % WEBVIEW2_URL)
    tmp = dest + '.part'
    try:
        import requests
        with requests.get(WEBVIEW2_URL, stream=True, timeout=(10, 60),
                          allow_redirects=True) as r:
            r.raise_for_status()
            with open(tmp, 'wb') as f:
                for chunk in r.iter_content(256 * 1024):
                    if chunk:
                        f.write(chunk)
        size = os.path.getsize(tmp)
        if not (500 * 1024 <= size <= 20 * 1024 * 1024):
            raise RuntimeError('引导器体积异常: %d bytes' % size)
        with open(tmp, 'rb') as f:
            head = f.read(2)
        if head != b'MZ':
            raise RuntimeError('引导器内容不是合法 PE 程序')
        os.replace(tmp, dest)
        log('引导器下载完成: %s (%d bytes)' % (dest, size))
        return dest
    except Exception as e:  # noqa: BLE001 下载失败不抛, 走人工指引
        log('引导器下载失败: %r' % e, level='warning')
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:  # noqa: BLE001
            pass
        return ''


def _wait_runtime(timeout_seconds: float, set_status=None) -> bool:
    """轮询注册表等待运行时生效(引导器部分系统先退出、真实安装后台继续)。"""
    if set_status:
        try:
            set_status('正在等待系统生效(后台安装中)…')
        except Exception:  # noqa: BLE001
            pass
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if runtime_present():
            return True
        time.sleep(1.0)
    return runtime_present()


def _install_admin(path: str, set_status=None) -> bool:
    """管理员静默安装, 期间与退出后都轮询注册表(应对后台继续安装)。"""
    log = _log()
    log('管理员身份静默安装 WebView2: %s /silent /install' % path)
    if set_status:
        try:
            set_status('正在静默安装 WebView2 运行时…')
        except Exception:  # noqa: BLE001
            pass
    try:
        proc = subprocess.Popen(
            [path, '/silent', '/install'],
            cwd=os.path.dirname(path),
            creationflags=CREATE_NO_WINDOW,
            close_fds=True)
    except Exception as e:  # noqa: BLE001
        log('拉起引导器失败: %r' % e, level='warning')
        return False
    try:
        # 进程运行期间每秒检测一次(装好即提前结束等待)
        while proc.poll() is None:
            if runtime_present():
                log('运行中检测到 WebView2 已就绪, 提前结束等待')
                try:
                    proc.wait(timeout=120)
                except Exception:  # noqa: BLE001
                    pass
                return True
            time.sleep(1.0)
        # 引导器先退、安装后台继续: 再轮询 120 秒
        if _wait_runtime(120, set_status):
            log('WebView2 安装完成(退出后轮询确认)')
            return True
    except Exception as e:  # noqa: BLE001
        log('等待安装过程异常: %r' % e, level='warning')
    return runtime_present()


def _install_elevated(path: str, set_status=None) -> bool:
    """非管理员: UAC 提权重跑静默安装, 最长等 240 秒。"""
    log = _log()
    log('当前非管理员, 走 UAC 提权安装 WebView2')
    if set_status:
        try:
            set_status('若弹出授权窗口请点击"是", 正在安装…')
        except Exception:  # noqa: BLE001
            pass
    if not _shell_execute_runas(path, '/silent /install'):
        log('UAC 被取消或提权拉起失败', level='warning')
        return False
    return _wait_runtime(240, set_status)


def ensure_runtime() -> bool:
    """确保 WebView2 运行时可用; 不可用时自动补装, 仍失败则明确指引并返回 False。

    补装全程套原生遮罩 loading(2026-12-21 用户体验要求), 返回 False 时调用方
    必须直接退出程序 —— 绝不让用户看到 mshtml 白屏。"""
    log = _log()
    if sys.platform != 'win32':
        return True
    if runtime_present():
        log('WebView2 运行时检测通过, 直接启动')
        return True
    log('WebView2 运行时缺失, 进入自动补装流程')
    ret = _msgbox(
        '检测到系统缺少 WebView2 运行时组件, 客户端需要它才能正常显示界面。\n\n'
        '点击"确定"自动安装(约 30 秒 ~ 2 分钟), 安装期间请不要关闭本程序。',
        '初始化组件', MB_ICONINFORMATION | MB_OKCANCEL)
    if ret != IDOK:
        log('用户取消补装', level='warning')
        _msgbox(
            'WebView2 运行时未安装, 客户端无法正常显示界面。\n\n'
            '请重新打开本程序并点击"确定"完成自动安装; 或在浏览器打开\n'
            'https://go.microsoft.com/fwlink/?linkid=2124703\n'
            '手动下载安装"WebView2 Runtime"后再打开本程序。',
            '无法启动', MB_ICONWARNING)
        return False

    def _flow(set_status):
        path = find_bootstrapper(set_status)
        if not path:
            return False, 'no_bootstrapper'
        if _is_admin():
            ok = _install_admin(path, set_status)
            return ok, ''
        ok = _install_elevated(path, set_status)
        return ok, ('' if ok else 'uac_cancelled')

    ok, fail_kind = _show_mask_and_run('正在准备安装组件…', _flow)
    if ok:
        log('WebView2 运行时补装成功, 继续启动')
        return True
    log('补装后仍未检测到 WebView2 运行时(fail=%s)' % fail_kind, level='warning')
    if fail_kind == 'no_bootstrapper':
        _msgbox(
            'WebView2 运行时自动安装失败(组件下载不成功)。\n\n'
            '请检查网络后重新打开本程序重试; 若仍失败, 请在浏览器打开\n'
            'https://go.microsoft.com/fwlink/?linkid=2124703\n'
            '手动下载安装"WebView2 Runtime"后再打开本程序。',
            '初始化失败', MB_ICONWARNING)
    elif fail_kind == 'uac_cancelled':
        _msgbox(
            'WebView2 运行时组件需要管理员权限安装, 刚才的授权被取消。\n\n'
            '请重新打开本程序, 在弹出的授权窗口点击"是"; 若反复失败, 请右键'
            '本程序选择"以管理员身份运行"。',
            '需要授权', MB_ICONWARNING)
    else:
        _msgbox(
            'WebView2 运行时安装未完成, 本次无法正常显示界面。\n\n'
            '请按以下顺序处理:\n'
            '1. 重启电脑后重新打开本程序(部分系统需重启才能生效);\n'
            '2. 关闭正在运行的 Edge/Chrome 等浏览器后重试;\n'
            '3. 仍不行请在浏览器打开\n'
            '   https://go.microsoft.com/fwlink/?linkid=2124703\n'
            '   手动下载安装"WebView2 Runtime"后再打开本程序。',
            '初始化失败', MB_ICONWARNING)
    return False

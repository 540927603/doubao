# -*- coding: utf-8 -*-
"""fsg 独立外部组件定位 —— 不依赖客户端主包。

覆盖: ffmpeg / ffprobe / aria2c / 浏览器(Chrome) / 端口探测
"""
import os
import shutil
import subprocess

FFMPEG_DIRS = [
    'ffmpeg/bin', 'ffmpeg', 'components/ffmpeg', 'tools/ffmpeg',
]
ARIA2_DIRS = [
    'aria2', 'components/aria2', 'tools/aria2',
]
WIN_CHROME = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe',
]


def _tool_dirs(name: str) -> list:
    """某个工具该去哪些子目录找。ffprobe 和 ffmpeg 永远在一起。"""
    if name in ('ffmpeg', 'ffprobe'):
        return FFMPEG_DIRS
    if name == 'aria2c':
        return ARIA2_DIRS
    return []


def _app_root() -> str:
    """安装目录(打包版=exe 所在目录; 裸跑=client-src 根)。"""
    import sys
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _bin(name: str) -> str:
    """找可执行文件: 环境变量 → 安装目录 → 冻结包 → fsg 数据目录。"""
    from . import paths
    exe = name + ('.exe' if os.name == 'nt' else '')
    dirs = _tool_dirs(name)
    cands = []
    # 1) 显式覆盖(指向 exe 或其所在目录)
    override = os.environ.get('DOUBAO_FFMPEG', '').strip()
    if override:
        if os.path.isfile(override):
            cands.append(override)
        else:
            cands.append(os.path.join(override, exe))
    # 2) 安装目录 / 冻结包根下的同名目录
    roots = [_app_root()]
    import sys
    if getattr(sys, 'frozen', False) and getattr(sys, '_MEIPASS', ''):
        roots.append(sys._MEIPASS)
    for root in roots:
        for d in dirs:
            cands.append(os.path.join(root, d, exe))
    # 3) fsg 自己的数据目录
    for d in dirs:
        cands.append(os.path.join(paths.data_dir(d), exe))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ''


def find_ffmpeg() -> str:
    p = _bin('ffmpeg')
    if p:
        return p
    return shutil.which('ffmpeg') or ''


def find_ffprobe() -> str:
    p = _bin('ffprobe')
    if p:
        return p
    return shutil.which('ffprobe') or ''


def find_aria2() -> str:
    p = _bin('aria2c')
    if p:
        return p
    return shutil.which('aria2c') or ''


def _playwright_chromium() -> str:
    """找 playwright 装的 chromium(客户端自带内核就装在这儿, 用户没装 Chrome 也有)。

    布局: <root>/chromium-<rev>/chrome-win64/chrome.exe (新版) 或 chrome-win/chrome.exe (1.47)
    多个 rev 取最大的那个。
    """
    import sys
    roots = []
    local = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~\\AppData\\Local')
    roots.append(os.path.join(local, 'ms-playwright'))
    roots.append(os.path.join(os.path.expanduser('~'), '.cache', 'ms-playwright'))
    base = getattr(sys, '_MEIPASS', '')
    if base:
        roots.append(os.path.join(base, 'playwright', 'driver', 'package', '.local-browsers'))
    subs = (('chrome-win64', 'chrome.exe'), ('chrome-win', 'chrome.exe'),
            ('chrome-linux64', 'chrome'),
            ('chrome-mac', 'Chromium.app', 'Contents', 'MacOS', 'Chromium'))
    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for d in names:
            if not d.startswith('chromium-'):
                continue
            try:
                rev = int(d.rsplit('-', 1)[-1])
            except ValueError:
                continue
            for sub in subs:
                exe = os.path.join(root, d, *sub)
                if os.path.isfile(exe):
                    found.append((rev, exe))
                    break
    if not found:
        return ''
    found.sort(key=lambda x: x[0], reverse=True)
    return found[0][1]


def find_chrome() -> str:
    """浏览器内核: 先系统 Chrome, 再 playwright 自带 chromium(客户端自带内核走这条)。"""
    if os.name == 'nt':
        for p in WIN_CHROME:
            fp = os.path.expandvars(p)
            if os.path.isfile(fp):
                return fp
    hit = shutil.which('google-chrome') or shutil.which('chrome')
    if hit:
        return hit
    return _playwright_chromium()


def chrome_version(path: str) -> str:
    import re
    if not path:
        return ''
    # 先用 --version(wmic 在 Win11 24H2 已被移除, 不能只靠它)
    try:
        out = subprocess.run([path, '--version'], capture_output=True, timeout=15)
        m = re.search(r'(\d+\.\d+\.\d+\.\d+)', out.stdout.decode('utf-8', 'replace'))
        if m:
            return m.group(1)
    except Exception:
        pass
    try:
        if os.name == 'nt':
            out = subprocess.run(['wmic', 'datafile', 'where=name="%s"' % path,
                                  'get', 'Version', '/value'],
                                 capture_output=True, timeout=15)
            m = re.search(r'Version=(\S+)', out.stdout.decode('utf-8', 'replace'))
            return m.group(1) if m else ''
    except Exception:
        pass
    return ''


def to_int(v, default: int = 0) -> int:
    """容错取整: 外部来的字符串(LLM 输出/服务端字段)转 int 失败就按默认值算。"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def run(cmd, timeout: int = 120, **kw):
    """统一的子进程调用(吞异常, 返回 CompletedProcess 或 None)。"""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, **kw)
    except Exception:
        return None


def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, port)) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass

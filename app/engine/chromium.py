# -*- coding: utf-8 -*-
"""内置 Chromium 探测/兜底下载。

设计:
- 安装器(setup.iss)已把 Playwright 官方 Chromium 释放到 %LOCALAPPDATA%\\ms-playwright\\chromium-<rev>\\,
  这里按同款目录约定探测; 探测失败时兜底联网补装(见 install())。
- 为什么要自己找二进制: PyInstaller onedir / 宝塔多用户环境下, playwright 默认走 expanduser("~"),
  root 起进程时会踩 /root/.cache 的空目录(test10 实战教训), 必须显式 executable_path。
"""
import glob
import json
import os
import subprocess
import sys
import time

# playwright 1.47.0 对应 chromium revision(requirements.txt / setup.iss 三处强绑定)
CHROMIUM_REV_FALLBACK = '1134'

# 源码树根目录(app/engine/chromium.py → 上溯三级 = client-src/)。
# 便携释放位随目录走, 不写死绝对路径 —— 换服务器路径不用改代码。
SRC_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _candidate_roots() -> list:
    """ms-playwright 缓存根目录候选(Windows/Linux/macOS 全覆盖)。"""
    roots = []
    home = os.path.expanduser('~')
    if sys.platform == 'win32':
        base = os.environ.get('LOCALAPPDATA') or os.path.join(home, r'AppData\Local')
        roots.append(os.path.join(base, 'ms-playwright'))
    else:
        roots.append(os.path.join(home, '.cache', 'ms-playwright'))
    # 多用户机器: root 起进程但 chromium 装在普通用户家目录(test10 教训)
    if os.name != 'nt':
        roots.append('/root/.cache/ms-playwright')
        roots.extend(sorted(glob.glob('/home/*/.cache/ms-playwright')))
    roots.append(os.path.join(SRC_ROOT, 'browser'))  # 安装器便携释放位(可选)
    seen, out = set(), []
    for r in roots:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


# 各平台的二进制相对路径(按优先级)
_EXE_SUBPATHS = {
    'nt': ('chrome-win64/chrome.exe', 'chrome-win/chrome.exe'),
    'posix': ('chrome-linux64/chrome', 'chrome-linux/chrome', 'chrome-mac64/Chromium.app/Contents/MacOS/Chromium'),
}


def find_executable() -> str:
    """返回首个存在的 chromium 二进制绝对路径, 找不到返回 ''。

    所有候选根目录里的 chromium-* 合并后按 rev 号全局倒序取最新
    (此前"首个根目录优先"会在 root 留旧版时错过 /home/<u> 下的新版, 2026-10-21 实测踩坑)。
    """
    subpaths = _EXE_SUBPATHS['nt' if os.name == 'nt' else 'posix']
    found = []  # (rev, exe)
    for root in _candidate_roots():
        if not os.path.isdir(root):
            continue
        for d in os.listdir(root):
            if not d.startswith('chromium-'):
                continue
            try:
                rev = int(d.split('-')[-1])
            except ValueError:  # noqa: PERF203 非 rev 命名的目录跳过
                continue
            for sub in subpaths:
                exe = os.path.join(root, d, *sub.split('/'))
                if os.path.isfile(exe) and os.access(exe, os.X_OK):
                    found.append((rev, exe))
                    break
    if not found:
        return ''
    found.sort(key=lambda x: x[0], reverse=True)
    return found[0][1]


# ── 打包版兜底下载(P0-5) ─────────────────────────────────────────
# 下载源(与 build_exe.py / setup.iss 同源同序): npmmirror 国内镜像优先, 官方 CDN 兜底
_DL_URLS = (
    'https://registry.npmmirror.com/-/binary/playwright/builds/chromium/%s/chromium-win64.zip',
    'https://cdn.playwright.dev/builds/chromium/%s/chromium-win64.zip',
    'https://playwright.azureedge.net/builds/chromium/%s/chromium-win64.zip',
)


def _bundled_chromium_rev() -> str:
    """解析打包内 playwright 自带 browsers.json 得到 chromium revision(如 1134)。

    build_exe.py --collect-data playwright 会把 playwright/driver/package/browsers.json
    打进包内; 解析失败回退 CHROMIUM_REV_FALLBACK。
    """
    candidates = []
    if getattr(sys, 'frozen', False):
        base = getattr(sys, '_MEIPASS', '') or os.path.dirname(sys.executable)
        candidates.append(os.path.join(base, 'playwright', 'driver', 'package', 'browsers.json'))
        candidates.append(os.path.join(os.path.dirname(sys.executable),
                                       'playwright', 'driver', 'package', 'browsers.json'))
    for fp in candidates:
        try:
            if not os.path.isfile(fp):
                continue
            with open(fp, 'r', encoding='utf-8') as f:
                data = json.load(f)
            for b in data.get('browsers') or []:
                if b.get('name') == 'chromium' and b.get('revision'):
                    return str(b['revision'])
        except Exception:  # noqa: BLE001 换下一个候选
            continue
    return CHROMIUM_REV_FALLBACK


def _rmtree(path: str):
    import shutil
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass


def _download_and_unpack(rev: str, log) -> str:
    """直接拉 chromium-win64.zip 解压到 ms-playwright/chromium-<rev>/(打包版兜底路径)。"""
    import tempfile
    import zipfile

    import requests

    # 目标根目录: 与安装器释放位一致(首个 ms-playwright 候选)
    target_root = next((r for r in _candidate_roots() if 'ms-playwright' in r), '') \
        or os.path.join(os.path.expanduser('~'), 'ms-playwright')
    os.makedirs(target_root, exist_ok=True)
    dest_dir = os.path.join(target_root, 'chromium-%s' % rev)

    zip_path = os.path.join(tempfile.gettempdir(), 'doubao-chromium-%s.zip' % rev)
    last_err = ''
    for tpl in _DL_URLS:
        url = tpl % rev
        log('兜底下载: %s' % url)
        try:
            with requests.get(url, stream=True, timeout=60,
                              headers={'User-Agent': 'doubaoClient-ChromiumFetch'}) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get('Content-Length') or 0)
                done, last_pct = 0, -1
                with open(zip_path + '.part', 'wb') as fp:
                    for chunk in resp.iter_content(262144):
                        if not chunk:
                            continue
                        fp.write(chunk)
                        done += len(chunk)
                        if total:
                            pct = int(done * 100 / total)
                            if pct != last_pct and pct % 5 == 0:   # 每 5% 记一条, 防刷屏
                                last_pct = pct
                                log('下载中 %d%% (%.1f/%.1f MB)'
                                    % (pct, done / 1048576, total / 1048576))
            os.replace(zip_path + '.part', zip_path)
            break
        except Exception as e:  # noqa: BLE001 换下一个源
            last_err = '%s: %s' % (e.__class__.__name__, e)
            log('下载失败(换源): %s' % last_err)
    else:
        raise RuntimeError('全部下载源均失败: %s' % last_err)

    log('下载完成, 解压到 %s …' % dest_dir)
    if os.path.isdir(dest_dir):
        _rmtree(dest_dir)                 # 半成品/旧版清掉重解
    try:
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(dest_dir)
    except Exception as e:
        _rmtree(dest_dir)
        raise RuntimeError('解压失败(zip 可能损坏): %s' % e)
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass

    for sub in _EXE_SUBPATHS['nt']:
        exe = os.path.join(dest_dir, *sub.split('/'))
        if os.path.isfile(exe):
            log('Chromium 兜底安装完成: %s' % dest_dir)
            return exe
    raise RuntimeError('解压完成但未找到 chrome.exe(目录结构异常): %s' % dest_dir)


def install(timeout_s: int = 900, log=None) -> str:
    """兜底安装 Chromium, 返回二进制路径。

    两种路径(P0-5 定案):
    - 裸跑 python(开发机): `playwright install chromium`(npmmirror 优先, 官方回退)
    - PyInstaller 打包版: `sys.executable -m playwright` 会重入自己的 GUI 而不是
      下载(旧逻辑的救命路径实际是坏的) → 改为直接拉 zip 解压到 ms-playwright
    """
    def _log(msg):
        if log:
            log(msg)
        else:
            print('[chromium]', msg, flush=True)

    if getattr(sys, 'frozen', False):
        t0 = time.time()
        exe = _download_and_unpack(_bundled_chromium_rev(), _log)
        _log('兜底安装耗时 %.0fs' % (time.time() - t0))
        return exe

    _log('未找到内置 Chromium, 开始联网下载(playwright install chromium)...')
    cmd = [sys.executable, '-m', 'playwright', 'install', 'chromium']
    env = dict(os.environ)
    # npmmirror 与 playwright 官方 build 目录同步镜像; 保留用户已设值
    env.setdefault('PLAYWRIGHT_DOWNLOAD_HOST',
                   'https://registry.npmmirror.com/-/binary/playwright')
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, env=env)
    t0 = time.time()
    for line in proc.stdout:
        line = line.strip()
        if line:
            _log('  ' + line)
    proc.wait(timeout=timeout_s)
    if proc.returncode != 0:
        raise RuntimeError('playwright install chromium 失败(exit=%d), 请检查网络' % proc.returncode)
    exe = find_executable()
    if not exe:
        raise RuntimeError('下载完成仍未找到 chromium 二进制')
    _log('Chromium 下载完成: %s (耗时 %.0fs)' % (exe, time.time() - t0))
    return exe


def ensure(log=None) -> str:
    """探测 + 兜底下载, 返回二进制路径(不抛异常, 失败返回 '' 交由 Playwright 默认解析)。"""
    exe = find_executable()
    if exe:
        if log:
            log('找到内置 Chromium: %s' % exe)
        return exe
    try:
        return install(log=log)
    except Exception as e:  # noqa: BLE001 下载失败不阻塞启动, 让 Playwright 报它自己的错
        if log:
            log('Chromium 兜底下载失败: %s' % e)
        return ''


def _v8_heap_mb(account_count: int = 1) -> int:
    """单个 renderer 的 V8 老生代上限(MB) —— 按账号数自适应(2026-11-29 性能)。

    账号多时并发跑的 renderer 变多, 每个都占满 384MB 会把内存吃穿
    (客户反馈"账号多起来软件卡")。账号少时保持 384MB 不牺牲单账号性能,
    账号多时逐级收紧。

    下限 256MB: 项目里其它解析器(douyin/kuaishou/xhs)都用 256MB, 豆包前端
    是 SPA 也不能低于这个量 —— V8 老生代不够会直接 JS heap OOM 崩页面,
    那比卡顿更糟(任务直接失败)。宁可少省一点内存, 不能让页面崩。
    """
    try:
        n = int(account_count or 1)
    except Exception:  # noqa: BLE001
        n = 1
    if n <= 2:
        return 384
    if n <= 5:
        return 320
    return 256


def launch_args(ext_dirs: list, visible: bool = False, headless: bool = False,
                account_count: int = 1) -> list:
    """构建 launch_persistent_context 的 args(扩展加载 + 隐身窗口 + 限内存)。

    内存护栏(2026-10-21 E2E 实战: 7G 服务器双账号并发被 OOM 杀 renderer):
    - process-per-site: doubao 单源 → 单 renderer 进程, 每实例省 150~300MB
    - V8 老生代上限: 豆包前端够用, 防 renderer 无界膨胀; 按账号数自适应收紧
    """
    ext_load = ','.join(ext_dirs)
    args = [
        '--no-sandbox',
        '--disable-blink-features=AutomationControlled',
        '--process-per-site',
        '--js-flags=--max-old-space-size=%d' % _v8_heap_mb(account_count),
        # 2026-10-30(提速): 关掉首启无关工作流 —— 首次运行向导/默认浏览器探测/
        # 后台组件更新/同步/指标上报, 每个都省一次启动期 IO/网络往返
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-sync',
        '--disable-background-networking',
        '--disable-component-update',
        '--metrics-recording-only',
        # 2026-11-04 首扫失败截图实锤: 首次加载弹出的「翻译此网页」气泡悬在右上角
        # 「登录」按钮正上方(真鼠标点击会被浏览器原生气泡挡住, JS 直发事件才绕得开),
        # 通知权限气泡也占着顶部。启动即禁掉这两个首载 UI, 少两个干扰源。
        '--disable-features=Translate,TranslateUI',
        '--disable-notifications',
    ]
    if not visible:
        # headless(无 GPU 合成)关掉 GPU 进程, 再省一块常驻内存
        args.append('--disable-gpu')
    if ext_dirs:
        # launch_persistent_context 是 Playwright 加载扩展的唯一方式;
        # --load-extension 加载即默认启用(豆包国际无需手动点击, 与 test10 VNC 的差异点)
        args.append('--disable-extensions-except=%s' % ext_load)
        args.append('--load-extension=%s' % ext_load)
    if visible:
        args += ['--window-size=1600,900', '--window-position=0,0']
    else:
        # 客户不可见: Windows 用屏幕外定位(保留完整 headed 能力, 扩展/下载全可用);
        # headless=new 虽支持扩展但风控指纹更差, 仅作后续可选项
        args += ['--window-size=1600,900', '--window-position=-32000,-32000']
    return args

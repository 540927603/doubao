# -*- coding: utf-8 -*-
"""test15 EXE 客户端入口: 解析自身品牌 trailer → pywebview 加载本地 UI。

- PyInstaller onedir 下 sys.executable 即主 exe(exe 同级含品牌 brand.json, 便携模式
  才回退 exe 尾部 trailer)
- 裸跑(python main.py)无品牌 → 回退默认品牌(api_base 取 site.json 的 site_url)
- 窗口图标来自 exe 自身 PE 资源(安装器 icon_patch.ps1 已按品牌替换), pywebview
  在 Windows(WebView2/WinForms 后端)不支持 icon 参数, 传了会 TypeError 直接闪退
- 全局崩溃兜底: 任何未捕获异常写 %APPDATA% 崩溃日志 + 弹窗提示(打包为无控制台
  窗口的 windowed 程序, 不弹窗用户只会看到进程闪退)
"""
import os
import sys
import time
import traceback

sys.dont_write_bytecode = False

# 2026-10-31(用户实测 1.0.58 问题1): Windows 下 stdout/stderr 是 GBK 编码, 引擎日志里
# 豆包回复中的 emoji(✅❕等) print 时直接 UnicodeEncodeError 把任务炸掉。进程启动即
# 重配为 UTF-8 + errors=replace, 全局一次修复所有 print 路径。
try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)

# 2026-12-09: 强制 IPv4 出口(上游 CDN 有 AAAA 记录, 国内 IPv6 半通 → connect 白等超时)
from app import netfix  # noqa: E402
netfix.apply()

from app.sitecfg import api_base  # noqa: E402  必须在 sys.path 注入之后

# 无品牌(trailer / brand.json 都缺失)时的兜底接口地址。
# 站点地址来自 site.json(见 app/sitecfg.py), 代码里不写死域名 —— 换域名只改 site.json。
DEV_API_BASE = api_base()


def exe_path() -> str:
    """带品牌 trailer 的本体文件: 打包后=主 exe, 裸跑=脚本自身。"""
    if getattr(sys, 'frozen', False):
        return sys.executable
    return os.path.abspath(sys.argv[0])


def ui_dir() -> str:
    if getattr(sys, 'frozen', False):
        base = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
        cand = os.path.join(base, 'ui')
        if os.path.isdir(cand):
            return cand
        return os.path.join(os.path.dirname(sys.executable), 'ui')
    return os.path.join(APP_DIR, 'ui')


def crash_log_path() -> str:
    try:
        from app.paths import data_dir
        return data_dir('crash.log')
    except Exception:
        try:
            return os.path.join(os.path.expanduser('~'), 'doubaoClient-crash.log')
        except Exception:
            return ''


def report_crash(exc: BaseException) -> str:
    """崩溃落盘 + Windows 弹窗(无控制台模式下用户唯一的错误可见渠道)。返回日志路径。"""
    logp = crash_log_path()
    body = '时间: %s\n%s\n' % (__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                              traceback.format_exc())
    try:
        if logp:
            os.makedirs(os.path.dirname(logp), exist_ok=True)
            with open(logp, 'a', encoding='utf-8') as fp:
                fp.write('\n' + body)
    except Exception:
        pass
    if sys.platform == 'win32':
        try:
            import ctypes
            brief = str(exc).strip() or exc.__class__.__name__
            if len(brief) > 300:
                brief = brief[:300] + '...'
            msg = ('程序启动失败, 已记录错误日志。\n\n%s\n\n日志位置:\n%s'
                   % (brief, logp or '(未知)'))
            ctypes.windll.user32.MessageBoxW(0, msg, '程序错误', 0x10)
        except Exception:
            pass
    return logp


def _install_crash_hooks():
    def _hook(tp, val, tb):
        if issubclass(tp, KeyboardInterrupt):
            return
        report_crash(val)

    def _thread_hook(args):
        if isinstance(args.exc_value, SystemExit):
            return
        report_crash(args.exc_value or Exception(args.exc_type))

    sys.excepthook = _hook
    try:
        import threading
        threading.excepthook = _thread_hook
    except Exception:
        pass


def acquire_single_instance() -> bool:
    """单实例互斥(P1): 命名互斥体防多开(双开会导致豆包 context 抢占 + 队列库竞争)。

    - Local\\ 前缀: 仅限当前登录会话(RDP 多会话各自允许一个实例, 合理)
    - 互斥体句柄有意不 Close: 进程存活期间保持持有
    - 互斥机制自身异常不阻断启动(宁可容忍多开, 不能起不来)
    """
    if sys.platform != 'win32':
        return True
    try:
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, 'Local\\doubaoClient-SingleInstance')
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            try:
                ctypes.windll.user32.MessageBoxW(
                    0, '程序已经在运行了, 请从任务栏/托盘找到已打开的窗口。', '提示', 0x40)
            except Exception:
                pass
            return False
    except Exception:
        pass
    return True


def main():
    from app import brand as brand_mod
    from app.bridge import Bridge, setup_mutex_held

    # ── 升级安装进行中守卫(2026-11-23 修复升级死循环) ──
    # 安装器(SetupMutex)生命周期内绝不允许旧版 exe 起进程: 228MB 覆盖安装要
    # 1~3 分钟, 用户见程序自退就手动重开旧版 → 旧进程锁住 {app}\*.exe →
    # 安装器复制文件失败/中止 → 重开仍是旧版 → 又提示升级, 死循环。
    # 这里探测到安装器互斥体时先等 5s(覆盖安装器 ssDone 拉起新版与自身退出
    # 之间互斥体尚未释放的窄窗口), 仍持有则明确告知后退出。
    try:
        deadline = time.time() + 5.0
        while setup_mutex_held() and time.time() < deadline:
            time.sleep(0.4)
        if setup_mutex_held():
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(
                    0, '新版本正在安装中, 请稍候。\n\n'
                       '安装完成后新版本会自动打开, 无需任何操作。',
                    '正在升级', 0x40)
            except Exception:  # noqa: BLE001 弹窗失败也要退出, 不能带着旧版起进程
                pass
            return
    except Exception:  # noqa: BLE001 守卫自身异常不阻断正常启动
        pass

    if not acquire_single_instance():
        return

    exe = exe_path()
    # 安装器释放的品牌 json 与 exe 同级; 便携模式(无安装器)才回退读 exe 尾部 trailer
    raw = brand_mod.read_brand(exe)
    brand = brand_mod.normalize(raw, dev_api_base=DEV_API_BASE)

    # ── 品牌自愈(2026-12-21): 安装期品牌双通道全丢的机器(v开发版)首启自修 ──
    # 服务端按 设备号→代理映射 反查归属代理, 下发该代理最新产物的品牌, 内存级
    # 换品牌 —— 窗口标题/UI 名称/版本号/logo/主题/升级路由全部恢复, 无需重装。
    # 仅打包产物启用(裸跑开发态保持 dev 品牌); 失败静默走原品牌, 不阻断启动。
    if getattr(sys, 'frozen', False) and (not brand.get('agent_code')
                                          or brand.get('version') == 'dev'):
        try:
            from app import machine
            healed = brand_mod.heal_fetch(brand.get('api_base') or DEV_API_BASE,
                                          brand.get('version') or 'dev',
                                          machine.device_id())
            if healed:
                brand = brand_mod.normalize(healed, dev_api_base=DEV_API_BASE)
        except Exception as e:  # noqa: BLE001 自愈异常绝不挡启动
            from app import logcenter
            logcenter.log_fn('brand')('品牌自愈异常: %s: %s' % (type(e).__name__, e),
                                      level='warning')

    bridge = Bridge(brand, dev_api_base=DEV_API_BASE)

    # ── WebView2 运行时自检 + 自动补装(2026-12-21 P0 白屏根治) ──
    # 必须在 webview.start() 之前完成: pywebview 5.4 在 start() 时按注册表选后端,
    # WebView2 缺失会静默回退 mshtml(IE), Vue3 直接白屏。安装器已在安装期装 WebView2,
    # 这里只兜极少数安装期未装上的机器(装好即秒过, 不弹窗不等待)。
    try:
        from app.webview2 import ensure_runtime, runtime_present
        if not runtime_present():
            if not ensure_runtime():
                return  # 补装失败已弹明确指引, 直接退出, 绝不让用户看到白屏
    except Exception:  # noqa: BLE001 自检环节自身异常不阻断正常启动
        try:
            from app import logcenter
            logcenter.log_fn('webview2')('首启自检守卫异常, 放行启动', level='warning')
        except Exception:
            pass

    import webview
    # 问题2(2026-10-27 用户实测 1.0.22): 1280x820 在小屏笔记本上超过屏幕高度,
    # 底边/角的拖拽柄到不了屏内, 视觉上就是"全屏且不能缩放"。这里按屏幕可用
    # 空间钳制默认尺寸并显式 resizable=True(pywebview 5.4 WinForms 后端支持)。
    # 2026-11-03: 菜单项不压缩(用户要求舒适尺寸), 默认高度 780→840,
    # 保证 9 个主菜单 + 4 个底部项全部直接可见; 小屏仍按屏幕钳制 + nav 内部滚动兜底。
    # 2026-11-17: 新增 智能字幕/视频切片/视频工具箱/文案智能体 4 个菜单后主菜单一共 16 项,
    # 默认尺寸 1200x840→1320x960, 保证全部菜单在默认窗口内完整可见(小屏仍按屏幕钳制)。
    win_w, win_h = 1320, 960
    try:
        scr = webview.screens[0]
        win_w = max(960, min(win_w, scr.width - 64))
        win_h = max(620, min(win_h, scr.height - 120))
    except Exception:
        pass
    # 2026-11-19: 主题色(代理打包选择 light/dark), webview 背景色随主题,
    # URL 带 theme= 供 index.html 头部内联脚本在首帧渲染前设置 data-theme 防闪烁。
    # 2026-11-19 修复(1.0.139 用户实测 ERR_FILE_NOT_FOUND): 不能用 ?query 形式 ——
    # WebView2 对 file:// 带 query 的 URL 会整串当路径解析导致加载失败(Chromium 上游
    # 对 file+query 的兼容历史上就不稳), 改用纯客户端的 #fragment, 任何内核都安全。
    theme = 'light' if brand.get('theme') != 'dark' else 'dark'
    ui_url = 'file://' + ui_dir().replace('\\', '/') + '/index.html#theme=' + theme
    window = webview.create_window(
        brand.get('app_name') or 'AI工作台',
        url=ui_url,
        js_api=bridge,
        width=win_w, height=win_h, min_size=(960, 620),
        resizable=True,
        background_color='#eef0f4' if theme == 'light' else '#070a14',
    )
    bridge._window = window  # 下划线前缀: 防 pywebview 把非下划线属性递归枚举成嵌套 api 命名空间
    # P1 关窗保护: 有任务在跑时先确认(handler 返回 False = pywebview 取消本次关闭)
    try:
        window.events.closing += bridge.on_closing
    except Exception:
        pass
    webview.start(debug=bool(os.environ.get('T15_DEV')))


class _Tee:
    """同时写到屏幕和内存(windowed 的 exe 里 stdout 是 None, 屏幕上看不到)。"""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def write(self, s):
        for t in (self.a, self.b):
            try:
                t.write(s)
            except Exception:
                pass

    def flush(self):
        for t in (self.a, self.b):
            try:
                t.flush()
            except Exception:
                pass


def _fsg_selftest() -> int:
    """fsg(豆包飞书账号)模块冒烟自检 —— 打包后/装完在真实 exe 里验证。

    覆盖:模块是否被收进包 / 所有 op 是否可调 / 画布资源是否在 / 1:1 逐字节自检 /
    七道静态门禁 / 诊断包导出。退出码 0 = 全过。
    输出同时落 %%LOCALAPPDATA%%\\doubaoclient\\fsg\\logs\\selftest.log(windowed 的 exe
    屏幕上没有 stdout, 打包机只能靠这个文件定位)。
    """
    import io
    import json
    import os
    import sys
    buf = io.StringIO()
    old_out = sys.stdout
    sys.stdout = _Tee(old_out, buf)
    try:
        rc = _fsg_selftest_body()
    finally:
        sys.stdout = old_out
        try:
            from app.fsg import paths
            d = paths.logs_dir()
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, 'selftest.log'), 'w', encoding='utf-8') as f:
                f.write(buf.getvalue())
        except Exception:
            pass
    return rc


def _fsg_selftest_body() -> int:
    import io
    import json
    import os
    import shutil
    import sys
    import tempfile
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    # 自检会建空项目/空队列/空节点等垃圾数据 → 整个自检跑在临时目录里,
    # 绝不碰用户真实数据(打包机/用户机器上都一样)
    sandbox = tempfile.mkdtemp(prefix='fsg-selftest-')
    os.environ['FSG_DATA_DIR'] = sandbox
    # 2026-12-15: 冻结产物是 windowed exe(没有 stdout) → 自检输出必须自己落文件。
    # 以前打包机只看到一句「fsg 冒烟自检失败(exit=1)」, 查不出是哪一项挂的
    # (GH Actions 日志里连 selftest.log 都读不到)。这里 tee 一份到固定路径。
    try:
        import atexit
        _log_dir = os.path.join(os.environ.get('LOCALAPPDATA') or tempfile.gettempdir(),
                                'doubaoclient', 'fsg', 'logs')
        os.makedirs(_log_dir, exist_ok=True)
        _log_fh = open(os.path.join(_log_dir, 'selftest.log'), 'w',
                        encoding='utf-8', errors='replace')
        atexit.register(lambda: _log_fh.close())

        class _Tee(object):
            def __init__(self, old):
                self.old = old

            def write(self, data):
                try:
                    self.old.write(data)
                except Exception:
                    pass
                try:
                    _log_fh.write(data)
                    _log_fh.flush()
                except Exception:
                    pass

            def flush(self):
                try:
                    self.old.flush()
                except Exception:
                    pass
        sys.stdout = _Tee(sys.stdout)
    except Exception:
        pass
    try:
        from app.fsg import db as _fsgdb
        _fsgdb._conn = None
    except Exception:
        pass
    bad = []
    print('[fsg-selftest] 1.2.6 逐字节自检', flush=True)
    try:
        from app.fsg import selfcheck
        ok, badcnt, miss = selfcheck.l1_bytes()
        fails = selfcheck.l2_behavior()
        print('  L1 逐字节 %d/%d  未命中: %s' % (ok, ok + badcnt, miss or '无'), flush=True)
        print('  L2 行为断言失败 %d 项' % fails, flush=True)
        if badcnt or fails:
            bad.append('1:1 自检未全绿')
    except Exception as e:
        bad.append('自检模块不可用: %r' % (e,))
    print('[fsg-selftest] 依赖闭合', flush=True)
    try:
        from app.fsg import selfcheck as _sc
        missing = _sc._deps_ok()
        print('  依赖: %s' % ('全在' if not missing else '缺 ' + ', '.join(missing)), flush=True)
        if missing:
            bad.append('第三方依赖缺失: %s (批量队列 Excel 等功能会 ModuleNotFoundError)' % ', '.join(missing))
    except Exception as e:
        bad.append('依赖检查不可用: %r' % (e,))
    print('[fsg-selftest] op 遍历', flush=True)
    # 打包机(GH Actions Windows runner)上不许起浏览器, 否则登录等待会挂 180s
    os.environ['FSG_NO_BROWSER'] = '1'
    try:
        from app.fsg import api
        from app.fsg.check_fuzz import SKIP_OPS
        n = 0
        for op in api.OPS:
            if op in SKIP_OPS:
                continue
            try:
                api.dispatch(op, '{}')
                n += 1
            except Exception as e:
                bad.append('op %s: %r' % (op, e))
        print('  op %d 个, 菜单 %d 个' % (len(api.OPS), len(api.MENU)), flush=True)
        print('  可调 %d 个' % n, flush=True)
    except Exception as e:
        bad.append('op 表不可用: %r' % (e,))
    print('[fsg-selftest] 画布资源', flush=True)
    try:
        from app.fsg import canvas_server
        d = canvas_server.canvas_dir()
        need = ['index.html', 'assets/index-18af09b010a6.js', 'config.js', 'assets/manager-video-preferences.js']
        for n2 in need:
            if not os.path.exists(os.path.join(d, n2.replace('/', os.sep))):
                bad.append('画布资源缺失: ' + n2)
        print('  目录 %s  %s' % (d, 'OK' if not bad else '有缺失'), flush=True)
    except Exception as e:
        bad.append('画布模块不可用: %r' % (e,))
    # 静态门禁(每个都是独立模块, 挂了就把名字记下来)
    fail_detail = []
    for mod_name, label in (
            ('check_ui_ops', 'UI op 参数名'),
            ('check_ui_tpl', '前端模板自检'),
            ('check_ops_sig', 'op 表签名'),
            ('check_shapes', '返回形状'),
            ('check_sql', 'SQL 字面量'),
            ('check_fuzz', '畸形 payload'),
            ('check_login_dialog', '扫码登录二维码'),
            ('check_confirm_flow', '二次确认链路'),
            ('check_nav_labels', '菜单改名白名单'),
            ('check_chat_mode', '账号模式判定'),
            ('check_canvas_api', '画布本地 API'),
            ('check_ui_smoke', '前端真浏览器冒烟')):
        print('[fsg-selftest] %s' % label, flush=True)
        cap = io.StringIO()
        old_out = sys.stdout
        sys.stdout = cap
        try:
            mod = __import__('app.fsg.' + mod_name, fromlist=[mod_name])
            rc = mod.main()
        except BaseException as e:      # SystemExit 也会进来, 否则门禁静默死掉
            import traceback
            rc = 1
            cap.write('检查异常: %r\n' % (e,))
            cap.write(''.join(traceback.format_exception(type(e), e, e.__traceback__)))
        finally:
            sys.stdout = old_out
        out = cap.getvalue().strip()
        for ln in out.splitlines():
            print('  ' + ln, flush=True)
        if rc:
            bad.append('%s 不一致' % label)
            fail_detail.append((label, out))
    print('[fsg-selftest] 诊断包', flush=True)
    try:
        from app.fsg import log
        r = log.diagnostics()
        print('  %s (%d bytes)' % (r['path'], r['size']), flush=True)
    except Exception as e:
        bad.append('诊断包导出失败: %r' % (e,))
    if bad:
        print('[fsg-selftest] 失败 %d 项:' % len(bad), flush=True)
        for b in bad[:20]:
            print('   ✗', b, flush=True)
        # 失败门禁的完整输出再打一遍(windowed 的 exe 只能看日志末尾)
        for label, out in fail_detail:
            print('   ---- %s 详情 ----' % label, flush=True)
            for ln in out.splitlines()[:60]:
                print('   ' + ln, flush=True)
        try:
            from app.fsg import log
            print('   日志: %s' % log.log_file(), flush=True)
        except Exception:
            pass
        return 1
    print('[fsg-selftest] 全部通过', flush=True)
    shutil.rmtree(sandbox, ignore_errors=True)
    return 0


if __name__ == '__main__':
    _install_crash_hooks()
    if '--fsg-selftest' in sys.argv:
        sys.exit(_fsg_selftest())
    main()

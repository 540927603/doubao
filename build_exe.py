# -*- coding: utf-8 -*-
"""test15 EXE 客户端打包脚本(在 Windows 打包机上运行)。

产出两个东西:
1. PyInstaller onedir 客户端   dist_t15/doubaoClient/  (doubaoClient.exe + _internal + ui/)
2. Inno Setup 主模板安装器     installer_out/doubao-<ver>.exe   ← 上传总后台「主模板」的文件

用法(Windows, Python 3.10/3.11 64 位):
    python -m venv .venv && .venv\\Scripts\\activate
    pip install -r requirements.txt
    python build_exe.py                 # 仅出 onedir 客户端
    python build_exe.py --installer     # 出 onedir + 调 ISCC 编译安装器(主模板)
    python build_exe.py --check-only    # 结构自检, 不调 PyInstaller/ISCC(Linux 自检也用这个)

品牌说明:
- 主模板安装器不带品牌; 总后台/代理端打包 = 服务端在安装器尾部追加
  <<<T15BRAND_V1>>>{json}<<<T15BRAND_END>>>crc32 trailer + pe_tools 按品牌替换
  安装器图标/版本信息, 安装器 [Code] 自读尾部(brand_reader.ps1)解析出
  agent_code/app_name/logo, 写 {app}\\brand.json, 并用 icon_patch.ps1 把
  {app}\\doubaoClient.exe 的图标资源替换成品牌 logo; 客户端 brand.py 优先读
  同目录 brand.json, 无则回退自身尾部(便携模式)。
- Chromium 打进安装包: 国内源(npmmirror)预下载 playwright 1.47.0 对应
  chromium-1134 zip 到 installer/chromium/, ISCC 一起打进安装器; 安装阶段
  本地解压到 %LOCALAPPDATA%\\ms-playwright\\(零联网), 内置包缺失时安装器
  自动回退联网多源下载, 客户端首启 engine/chromium.py 也有补下兜底。
- 版本常量必须与 requirements.txt / setup.iss 三处同步!!
"""
import argparse
import base64
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zipfile

APP_VERSION = '1.0.0'          # 客户端版本(installer 文件名 + 打包报告)
APP_NAME = 'doubaoClient'
HERE = os.path.dirname(os.path.abspath(__file__))

# 宝塔站点根目录前缀。硬编码门禁要用, 但拆开写 —— 否则本文件自身会被门禁命中。
BT_SITE_PREFIX = '/' + 'www' + '/wwwroot'

# playwright 版本 ↔ chromium revision 强绑定(playwright 官方对应关系)
CHROMIUM_REV = '1134'
# 国内源优先(npmmirror 与 playwright 官方 build 目录同步镜像)
CHROMIUM_URLS = [
    'https://registry.npmmirror.com/-/binary/playwright/builds/chromium/%s/chromium-win64.zip'
    % CHROMIUM_REV,
    'https://cdn.playwright.dev/builds/chromium/%s/chromium-win64.zip' % CHROMIUM_REV,
    'https://playwright.azureedge.net/builds/chromium/%s/chromium-win64.zip' % CHROMIUM_REV,
]
CHROMIUM_ZIP = os.path.join(HERE, 'installer', 'chromium', 'chromium-win64.zip')

# ── 内置 WebView2 引导器(2026-12-21 安装期离线装 WebView2, 白屏根治) ──
# 官方 Evergreen 引导器仅 ~2MB, fwlink 常年稳定; 打包机预下载 → installer/webview2/
# → payload/webview2/ → setup.iss [Files] 条件注入。安装期用它离线静默安装
# (客户端首启 webview2.py 仍会兜底补装, 双保险)。
WEBVIEW2_URL = 'https://go.microsoft.com/fwlink/?linkid=2124703'
WEBVIEW2_BOOTSTRAP = os.path.join(
    HERE, 'installer', 'webview2', 'MicrosoftEdgeWebview2Setup.exe')

# ── 内置 ffmpeg(2026-11-14 本地视频拼接): npmmirror 国内源优先的 win64 静态二进制 ──
# ffmpeg-static b6.1.1 = ffmpeg 6.1.1(gyan 构建, --enable-libx264 已实测在二进制内),
# 拼接引擎的两档(无损 concat / 转码对齐 libx264+aac)所需的全部能力都在。
# 回退源 = gyan.dev GitHub release(zip 内 bin/ffmpeg.exe), 打包机(GH Actions)可达。
FFMPEG_VER = 'b6.1.1'
FFMPEG_SOURCES = [
    ('https://registry.npmmirror.com/-/binary/ffmpeg-static/%s/ffmpeg-win32-x64.gz' % FFMPEG_VER,
     'https://registry.npmmirror.com/-/binary/ffmpeg-static/%s/ffprobe-win32-x64.gz' % FFMPEG_VER),
]
FFMPEG_FALLBACK_ZIP = ('https://github.com/GyanD/codexffmpeg/releases/download/'
                       '6.1.1/ffmpeg-6.1.1-essentials_build.zip')
FFMPEG_DIR = os.path.join(HERE, 'installer', 'ffmpeg')
FFMPEG_MIN_SIZE = 20 * 1024 * 1024          # 单个 exe 低于 20MB 视为下载不完整
FFMPEG_CAPABILITY_MARK = b'--enable-libx264'  # 转码档能力门禁(二进制内实测存在)

# ── 内置 whisper.cpp(2026-11-17 本地工具箱 · 智能字幕/文案提取) ──
# whisper-bin-x64.zip 内含 Release/whisper-cli.exe(+ ggml/whisper 等 dll, 必须同目录)。
# 与 ffmpeg 同模式: 构建机下载 → 落 installer/whisper/ → --add-data 进包。
# 缺席时客户端报"客户端未内置语音识别组件"(whisper_asr.locate_cli 找不到 cli),
# 所以这个组件必须随包走, 不能让用户自己装。
WHISPER_VER = 'v1.7.6'
WHISPER_ZIP_URL = ('https://github.com/ggml-org/whisper.cpp/releases/download/'
                   + WHISPER_VER + '/whisper-bin-x64.zip')
WHISPER_DIR = os.path.join(HERE, 'installer', 'whisper')
WHISPER_MIN_SIZE = 200 * 1024              # whisper-cli.exe 约 470KB, 低于 200KB 视为残件
# whisper-cli.exe 运行期依赖的 dll(缺一个就起不来)
WHISPER_DLLS = ('whisper.dll', 'ggml.dll', 'ggml-cpu.dll', 'ggml-base.dll')

# ── VC++ 运行库(2026-11-17): whisper.cpp 官方包是 MSVC 构建, 依赖
# MSVCP140/VCRUNTIME140/VCOMP140 —— 用户机没装 VC redist 就起不来 whisper-cli。
# 内置 Chromium 是静态链接的(实测 chrome.dll 无 VC 依赖), 所以只有 whisper 有这问题。
#
# 解法 = app-local 部署: 把 VC 运行库 dll 放在 whisper-cli.exe 同目录。
# Windows 默认 SafeDllSearchMode 下, 进程加载依赖 dll 时"先搜 exe 所在目录,
# 再搜系统目录" —— 同目录的 dll 会被优先加载, 不需要管理员权限、不改系统、
# 不写注册表、不影响系统里已有的运行库版本。
#
# 来源: PyPI msvc-runtime 包(微软官方允许再分发的 VC 运行库 dll)。
# 固定版本 + 校验 sha256, 避免上游换包导致构建行为漂移。
VC_DLLS = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'vcomp140.dll')
VC_PKG = 'msvc-runtime'
VC_WHEEL = 'msvc_runtime-14.51.36231-cp313-cp313-win_amd64.whl'
VC_WHEEL_URL = ('https://files.pythonhosted.org/packages/c2/6e/'
                '7ba5696e9d8c1bcb01352f06e441497c308e84f75aba598400646ab31ca7/'
                + VC_WHEEL)
VC_WHEEL_SHA256 = 'f3c3ac4f733a774f6ae209567e533bfde6f72dc1c10977733bfe09ce01e5b624'
VC_DLL_MIN_SIZE = 30 * 1024                 # 最小的 vcruntime140_1.dll 约 49KB, 低于 30KB 视为残件

PYINSTALLER = ['--noconfirm', '--clean',
               '--name', APP_NAME,
               '--distpath', 'dist_t15', '--workpath', 'build_t15',
               '--specpath', 'build_t15',
               # 无控制台黑窗: windowed 模式(崩溃走 main.py 的弹窗+日志, 不闪退无感)
               '--windowed',
               # exe 图标 = 默认品牌(代理品牌由服务端 pe_tools / 安装器 icon_patch 替换)
               '--icon', os.path.join(HERE, 'installer', 'default.ico'),
               # 中文版本资源(资源管理器属性/UAC 展示)
               '--version-file', os.path.join(HERE, 'installer', 'version_info.py'),
               # ui/ 资源进包(浏览器 file:// 直接加载)
               '--add-data', os.pathsep.join([os.path.join(HERE, 'ui'), 'ui']),
               # site.json 进包(客户端站点地址唯一来源, 代码里不写死域名)
               '--add-data', os.pathsep.join([os.path.join(HERE, 'site.json'), '.']),
               # 水印模板内置兜底(engine/wm_repair.py 本地两级去水印; 运行期服务端热更覆盖)
               '--add-data', os.pathsep.join([os.path.join(HERE, 'app', 'wm_templates'), 'wm_templates']),
               # H3 三档工作流图内置(RB国内版任务画布: 极速生成/文戏/武戏)
               '--add-data', os.pathsep.join([os.path.join(HERE, 'app', 'rb_wf'), 'rb_wf']),
               # playwright 驱动(node + browsers.json)必须进包, 否则运行期起不来
               '--collect-data', 'playwright',
               '--collect-submodules', 'playwright',
               # fsg(豆包飞书账号)模块: app/fsg/api.py 的 SIMPLE 表用
               # importlib.import_module('.xxx') 动态加载, PyInstaller 静态分析抓不到
               # → 这些模块不进包, 运行时 ModuleNotFoundError(所有表驱动 op 全炸)。
               # api.py 顶部已显式 import 一次, 这里再加 --hidden-import 双保险。
               # 2026-12-13(RB工作流): 桥里是函数内 import, 补 hidden-import 双保险
               '--hidden-import', 'app.batch_video',
        '--hidden-import', 'app.bv_store',
        '--hidden-import', 'app.rb_client',
               '--hidden-import', 'app.rb_workflow',
               '--hidden-import', 'app.rb_browser',
               '--hidden-import', 'app.rb_store',
               '--hidden-import', 'app.engine.ai_rb',
               # websockets(2026-12-23): RH 实时事件通道优先用这个库
               # (rb_task_ws.py 里是函数内 import, PyInstaller 静态分析抓不到)
               '--hidden-import', 'websockets',
               '--hidden-import', 'app.fsg.api',
               '--hidden-import', 'app.fsg.batch',
               '--hidden-import', 'app.fsg.canvas',
               '--hidden-import', 'app.fsg.canvas_api',
               '--hidden-import', 'app.fsg.canvas_local',
               '--hidden-import', 'app.fsg.check_canvas_api',
               '--hidden-import', 'app.fsg.chat',
               '--hidden-import', 'app.fsg.check_ui_ops',
               '--hidden-import', 'app.fsg.check_ui_tpl',
               '--hidden-import', 'app.fsg.check_ops_sig',
               '--hidden-import', 'app.fsg.check_shapes',
               '--hidden-import', 'app.fsg.check_sql',
               '--hidden-import', 'app.fsg.check_fuzz',
               '--hidden-import', 'app.fsg.check_login_dialog',
               '--hidden-import', 'app.fsg.check_confirm_flow',
               '--hidden-import', 'app.fsg.check_nav_labels',
               '--hidden-import', 'app.fsg.check_browser_threads',
               '--hidden-import', 'app.fsg.check_chat_mode',
               '--hidden-import', 'app.fsg.check_ui_smoke',
               '--hidden-import', 'app.fsg.comfy',
               '--hidden-import', 'app.fsg.consts',
               '--hidden-import', 'app.fsg.consts_126b',
               '--hidden-import', 'app.fsg.consts_126c',
               '--hidden-import', 'app.fsg.cookies',
               '--hidden-import', 'app.fsg.dashboard',
               '--hidden-import', 'app.fsg.db',
               '--hidden-import', 'app.fsg.gate',
               '--hidden-import', 'app.fsg.license',
               '--hidden-import', 'app.fsg.library',
               '--hidden-import', 'app.fsg.lifecycle',
               '--hidden-import', 'app.fsg.llm',
               '--hidden-import', 'app.fsg.log',
               '--hidden-import', 'app.fsg.office',
               '--hidden-import', 'app.fsg.paths',
               '--hidden-import', 'app.fsg.pipeline',
               '--hidden-import', 'app.fsg.postprocess',
               '--hidden-import', 'app.fsg.prompt',
               '--hidden-import', 'app.fsg.prompts_126',
               '--hidden-import', 'app.fsg.proxy',
               '--hidden-import', 'app.fsg.recovery',
               '--hidden-import', 'app.fsg.reference_assets',
               '--hidden-import', 'app.fsg.scriptchat',
               '--hidden-import', 'app.fsg.story',
               '--hidden-import', 'app.fsg.studio',
               '--hidden-import', 'app.fsg.studio_pipeline',
               '--hidden-import', 'app.fsg.tools',
               '--hidden-import', 'app.fsg.transcript',
               '--hidden-import', 'app.fsg.tutorial',
               '--hidden-import', 'app.fsg.voice',
               '--hidden-import', 'app.fsg.watermark',
               # fsg 批量队列的 Excel 导入/导出用 openpyxl(函数内 import, 静态分析抓不到)
               '--hidden-import', 'openpyxl',
               '--collect-submodules', 'openpyxl',
               # pywebview Windows 后端(WebView2/WinForms)动态导入, 显式声明
               '--hidden-import', 'webview.platforms.edgechromium',
               '--hidden-import', 'webview.platforms.winforms',
               '--hidden-import', 'clr_loader',
               '--hidden-import', 'pythonnet',
               # 减体积/降误报: 无关标准库剔除
               '--exclude-module', 'tkinter',
               '--exclude-module', 'matplotlib',
               '--exclude-module', 'numpy',
               'main.py']


def run(cmd, **kw):
    print('+ %s' % ' '.join('"%s"' % c if ' ' in c else c for c in cmd), flush=True)
    return subprocess.run(cmd, **kw).returncode


def check_pyinstaller_available() -> bool:
    try:
        import PyInstaller  # noqa: F401
        return True
    except ImportError:
        return False


def ensure_chromium_zip() -> str:
    """确保内置 Chromium zip 在位(installer/chromium/chromium-win64.zip)。

    缺失时按国内源优先顺序下载(打包机无需任何手工步骤); 返回 zip 路径。
    """
    if os.path.isfile(CHROMIUM_ZIP) and os.path.getsize(CHROMIUM_ZIP) > 100 * 1024 * 1024:
        print('Chromium 内置包已在位: %s (%.1f MB)'
              % (CHROMIUM_ZIP, os.path.getsize(CHROMIUM_ZIP) / 1048576))
        return CHROMIUM_ZIP
    os.makedirs(os.path.dirname(CHROMIUM_ZIP), exist_ok=True)
    import urllib.request
    last_err = None
    for url in CHROMIUM_URLS:
        try:
            print('下载 Chromium %s: %s' % (CHROMIUM_REV, url), flush=True)
            tmp = CHROMIUM_ZIP + '.part'
            req = urllib.request.Request(url, headers={'User-Agent': 't15-builder/1.0'})
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, 'wb') as fp:
                total = int(resp.headers.get('Content-Length') or 0)
                done = 0
                while True:
                    block = resp.read(1024 * 512)
                    if not block:
                        break
                    fp.write(block)
                    done += len(block)
                    if total:
                        print('\r  %.1f%% (%d/%d MB)'
                              % (done * 100.0 / total, done >> 20, total >> 20),
                              end='', flush=True)
            print()
            if not verify_chromium_zip(tmp):
                raise RuntimeError('zip 内容校验失败(缺 chrome.exe)')
            os.replace(tmp, CHROMIUM_ZIP)
            print('Chromium 内置包就绪: %s (%.1f MB)'
                  % (CHROMIUM_ZIP, os.path.getsize(CHROMIUM_ZIP) / 1048576))
            return CHROMIUM_ZIP
        except Exception as e:  # noqa: BLE001 换下一个源继续
            last_err = e
            print('  下载失败: %s' % e, flush=True)
    raise SystemExit('Chromium 内置包下载失败(全部源), 最后错误: %s\n'
                     '可手动放置 %s 后重试' % (last_err, CHROMIUM_ZIP))


def ensure_webview2_bootstrapper() -> str:
    """确保 WebView2 官方引导器在位(installer/webview2/MicrosoftEdgeWebview2Setup.exe)。

    缺失/残件时从官方 fwlink 下载(~2MB); 校验 PE 头与体积区间后落位。"""
    if (os.path.isfile(WEBVIEW2_BOOTSTRAP)
            and 500 * 1024 <= os.path.getsize(WEBVIEW2_BOOTSTRAP) <= 20 * 1024 * 1024):
        print('WebView2 引导器已在位: %s (%.0f KB)'
              % (WEBVIEW2_BOOTSTRAP, os.path.getsize(WEBVIEW2_BOOTSTRAP) / 1024))
        return WEBVIEW2_BOOTSTRAP
    os.makedirs(os.path.dirname(WEBVIEW2_BOOTSTRAP), exist_ok=True)
    import urllib.request
    tmp = WEBVIEW2_BOOTSTRAP + '.part'
    print('下载 WebView2 引导器: %s' % WEBVIEW2_URL, flush=True)
    req = urllib.request.Request(WEBVIEW2_URL, headers={'User-Agent': 't15-builder/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, open(tmp, 'wb') as fp:
            fp.write(resp.read())
    except Exception as e:  # noqa: BLE001
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise SystemExit('WebView2 引导器下载失败: %s\n'
                         '可手动放置 %s 后重试' % (e, WEBVIEW2_BOOTSTRAP))
    size = os.path.getsize(tmp)
    with open(tmp, 'rb') as fp:
        head = fp.read(2)
    if head != b'MZ' or not (500 * 1024 <= size <= 20 * 1024 * 1024):
        os.remove(tmp)
        raise SystemExit('WebView2 引导器下载内容异常(size=%d, head=%r)' % (size, head))
    os.replace(tmp, WEBVIEW2_BOOTSTRAP)
    print('WebView2 引导器就绪: %s (%.0f KB)' % (WEBVIEW2_BOOTSTRAP, size / 1024))
    return WEBVIEW2_BOOTSTRAP


def verify_chromium_zip(path: str) -> bool:
    """轻校验: zip 可打开且内含 chrome.exe(chrome-win / chrome-win64 两种布局)。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            return any(n.endswith('chrome.exe') for n in names)
    except Exception:
        return False


def _is_windows_pe(path: str) -> bool:
    """Windows PE 轻校验: MZ 头 + e_lfanew 处 PE\\0\\0 签名(防 HTML 错误页/截断冒充)。"""
    try:
        with open(path, 'rb') as fp:
            head = fp.read(4096)
        if head[:2] != b'MZ':
            return False
        off = int.from_bytes(head[0x3c:0x40], 'little')
        if off <= 0 or off + 4 > len(head):
            return False
        return head[off:off + 4] == b'PE\x00\x00'
    except OSError:
        return False


def _has_capability(path: str, mark: bytes = FFMPEG_CAPABILITY_MARK) -> bool:
    """二进制内找能力标记(转码档依赖 libx264; essentials 之外的极简构建会缺)。"""
    try:
        with open(path, 'rb') as fp:
            while True:
                block = fp.read(4 * 1024 * 1024)
                if not block:
                    return False
                if mark in block:
                    return True
    except OSError:
        return False


def verify_ffmpeg_dir(d: str = FFMPEG_DIR, deep: bool = True) -> str:
    """内置 ffmpeg 目录校验。返回空串=通过, 否则给失败原因。"""
    ff, fp_ = os.path.join(d, 'ffmpeg.exe'), os.path.join(d, 'ffprobe.exe')
    for p in (ff, fp_):
        if not os.path.isfile(p):
            return '缺 %s' % os.path.basename(p)
        if os.path.getsize(p) < FFMPEG_MIN_SIZE:
            return '%s 只有 %.1fMB(疑似下载不完整)' % (os.path.basename(p),
                                                      os.path.getsize(p) / 1048576)
        if not _is_windows_pe(p):
            return '%s 不是有效 Windows PE(下载源被劫持/CDN 错误页?)' % os.path.basename(p)
    if deep and not _has_capability(ff):
        return 'ffmpeg.exe 内找不到 %s —— 转码对齐档会不可用, 该构建不合用' \
               % FFMPEG_CAPABILITY_MARK.decode('ascii')
    return ''


def ensure_ffmpeg_binaries() -> str:
    """确保内置 ffmpeg/ffprobe 在位(installer/ffmpeg/), 缺失时自动下载并校验。

    国内源(npmmirror ffmpeg-static b6.1.1, 单二进制 .gz)优先; 失败回退
    gyan.dev GitHub release(essentials zip)。全部失败中止构建 —— ffmpeg 缺席
    的安装包, 用户拼接页会直接报"未内置组件", 不允许静默出这种包。
    """
    ok = verify_ffmpeg_dir()
    if not ok:
        print('内置 ffmpeg 已在位并通过校验: %s' % FFMPEG_DIR)
        return FFMPEG_DIR
    print('内置 ffmpeg 缺失/不合格(%s), 开始下载…' % ok)
    os.makedirs(FFMPEG_DIR, exist_ok=True)
    import gzip  # noqa: E402
    import urllib.request  # noqa: E402
    last_err = ''
    for ff_url, fp_url in FFMPEG_SOURCES:
        try:
            for url, name in ((ff_url, 'ffmpeg.exe'), (fp_url, 'ffprobe.exe')):
                dest = os.path.join(FFMPEG_DIR, name)
                print('下载 %s: %s' % (name, url), flush=True)
                req = urllib.request.Request(url, headers={'User-Agent': 't15-builder/1.0'})
                with urllib.request.urlopen(req, timeout=600) as resp:
                    raw = resp.read()
                if len(raw) < FFMPEG_MIN_SIZE:
                    raise RuntimeError('%s 只有 %.1fMB' % (name, len(raw) / 1048576))
                bin_ = gzip.decompress(raw)
                with open(dest, 'wb') as out:
                    out.write(bin_)
                print('  %s: %.1f MB' % (name, len(bin_) / 1048576), flush=True)
            bad = verify_ffmpeg_dir()
            if bad:
                raise RuntimeError(bad)
            print('内置 ffmpeg 就绪(npmmirror): %s' % FFMPEG_DIR)
            return FFMPEG_DIR
        except Exception as e:  # noqa: BLE001 换回退源
            last_err = e
            print('  npmmirror 下载失败: %s' % e, flush=True)
    # 回退: gyan.dev GitHub release(essentials zip, 内含 bin/ffmpeg.exe)
    try:
        import urllib.request  # noqa: E402
        print('回退下载 gyan.dev essentials: %s' % FFMPEG_FALLBACK_ZIP, flush=True)
        req = urllib.request.Request(FFMPEG_FALLBACK_ZIP,
                                     headers={'User-Agent': 't15-builder/1.0'})
        with urllib.request.urlopen(req, timeout=900) as resp:
            raw = resp.read()
        zpath = os.path.join(FFMPEG_DIR, '_essentials.zip')
        with open(zpath, 'wb') as out:
            out.write(raw)
        with zipfile.ZipFile(zpath) as zf:
            for info in zf.infolist():
                base = os.path.basename(info.filename)
                if base in ('ffmpeg.exe', 'ffprobe.exe'):
                    with zf.open(info) as src, open(os.path.join(FFMPEG_DIR, base), 'wb') as out:
                        out.write(src.read())
        os.remove(zpath)
        bad = verify_ffmpeg_dir()
        if bad:
            raise RuntimeError(bad)
        print('内置 ffmpeg 就绪(gyan.dev): %s' % FFMPEG_DIR)
        return FFMPEG_DIR
    except Exception as e:  # noqa: BLE001
        last_err = e
    raise SystemExit('内置 ffmpeg 下载失败(全部源), 最后错误: %s\n'
                     '可手动放置 ffmpeg.exe/ffprobe.exe 到 %s 后重试' % (last_err, FFMPEG_DIR))


def verify_whisper_dir(d: str = WHISPER_DIR) -> str:
    """内置 whisper 目录校验。返回空串=通过, 否则给失败原因。"""
    cli = os.path.join(d, 'whisper-cli.exe')
    if not os.path.isfile(cli):
        return '缺 whisper-cli.exe'
    if os.path.getsize(cli) < WHISPER_MIN_SIZE:
        return 'whisper-cli.exe 只有 %.1fKB(疑似下载不完整)' % (os.path.getsize(cli) / 1024)
    if not _is_windows_pe(cli):
        return 'whisper-cli.exe 不是有效 Windows PE(下载源被劫持/CDN 错误页?)'
    for dll in WHISPER_DLLS:
        p = os.path.join(d, dll)
        if not os.path.isfile(p):
            return '缺 %s(whisper-cli.exe 依赖它, 缺了转写直接起不来)' % dll
    # VC 运行库: 与 whisper-cli.exe 同目录(app-local), 缺了用户机没装 VC redist 就起不来
    for dll in VC_DLLS:
        p = os.path.join(d, dll)
        if not os.path.isfile(p):
            return '缺 VC 运行库 %s(whisper-cli.exe 是 MSVC 构建, 依赖它)' % dll
        if os.path.getsize(p) < VC_DLL_MIN_SIZE:
            return 'VC 运行库 %s 只有 %.1fKB(疑似下载不完整)' % (dll, os.path.getsize(p) / 1024)
        if not _is_windows_pe(p):
            return 'VC 运行库 %s 不是有效 Windows PE' % dll
    return ''


def ensure_vc_runtime(d: str = WHISPER_DIR) -> str:
    """把 VC++ 运行库 dll 放进 whisper 目录(app-local 部署)。

    与 whisper-cli.exe 同目录 → Windows 加载依赖时先搜 exe 所在目录, 命中就用
    随包的这套, 不依赖用户机装没装 VC redist, 也不覆盖系统里已有的版本。
    """
    import urllib.request  # noqa: E402
    print('下载 VC 运行库: %s' % VC_WHEEL, flush=True)
    req = urllib.request.Request(VC_WHEEL_URL, headers={'User-Agent': 't15-builder/1.0'})
    with urllib.request.urlopen(req, timeout=900) as resp:
        raw = resp.read()
    if VC_WHEEL_SHA256:
        got = hashlib.sha256(raw).hexdigest()
        if got != VC_WHEEL_SHA256:
            raise RuntimeError('VC 运行库包 sha256 不匹配(期望 %s 实得 %s)'
                               % (VC_WHEEL_SHA256[:12], got[:12]))
    import io  # noqa: E402
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            base = os.path.basename(name)
            if base not in VC_DLLS:
                continue
            # wheel 里 dll 在 <pkg>.data/data/Scripts/ 下(那是装到 Scripts 的那份)
            with zf.open(name) as src, open(os.path.join(d, base), 'wb') as out:
                out.write(src.read())
    print('VC 运行库就绪: %s' % ', '.join(VC_DLLS))
    return d


def ensure_whisper_binaries() -> str:
    """确保内置 whisper-cli.exe(+ dll + VC 运行库) 在位(installer/whisper/)。

    与 ensure_ffmpeg_binaries 同模式: 构建机一次性下载, 用户端零配置。
    下载失败即中止构建 —— 少了语音识别组件的安装包, 用户进"智能字幕"页
    只会看到"客户端未内置语音识别组件", 不允许静默出这种包。
    """
    ok = verify_whisper_dir()
    if not ok:
        print('内置 whisper 已在位并通过校验: %s' % WHISPER_DIR)
        return WHISPER_DIR
    print('内置 whisper 缺失/不合格(%s), 开始下载…' % ok)
    os.makedirs(WHISPER_DIR, exist_ok=True)
    import urllib.request  # noqa: E402
    last_err = ''
    for url in (WHISPER_ZIP_URL,):
        try:
            print('下载 whisper %s: %s' % (WHISPER_VER, url), flush=True)
            req = urllib.request.Request(url, headers={'User-Agent': 't15-builder/1.0'})
            with urllib.request.urlopen(req, timeout=900) as resp:
                raw = resp.read()
            zpath = os.path.join(WHISPER_DIR, '_whisper.zip')
            with open(zpath, 'wb') as out:
                out.write(raw)
            with zipfile.ZipFile(zpath) as zf:
                for info in zf.infolist():
                    base = os.path.basename(info.filename)
                    if base == 'whisper-cli.exe' or base in WHISPER_DLLS:
                        with zf.open(info) as src, open(os.path.join(WHISPER_DIR, base), 'wb') as out:
                            out.write(src.read())
            os.remove(zpath)
            # VC 运行库与 whisper-cli.exe 同目录(app-local), 见 ensure_vc_runtime 说明
            ensure_vc_runtime(WHISPER_DIR)
            bad = verify_whisper_dir()
            if bad:
                raise RuntimeError(bad)
            print('内置 whisper 就绪: %s' % WHISPER_DIR)
            return WHISPER_DIR
        except Exception as e:  # noqa: BLE001
            last_err = e
            print('  下载失败: %s' % e, flush=True)
    raise SystemExit('内置 whisper 下载失败, 最后错误: %s\n'
                     '可手动放置 whisper-cli.exe 到 %s 后重试' % (last_err, WHISPER_DIR))


def self_test_fsg(exe: str) -> None:
    """在真实 PyInstaller 产物里跑 fsg 冒烟自检, 失败直接中止打包。

    背景: app/fsg/api.py 的 SIMPLE 表用 importlib 动态加载模块, PyInstaller 静态分析
    抓不到就会不进包(运行时 ModuleNotFoundError, 所有表驱动 op 全炸)。
    这里在冻结环境里真跑一遍, 把这类问题挡在打包机, 而不是用户机器上。
    """
    print('[fsg] 冒烟自检: %s --fsg-selftest' % exe, flush=True)
    code = run([exe, '--fsg-selftest'], timeout=900)
    if code != 0:
        # windowed 的 exe 没有 stdout, 自检输出落在 selftest.log 里, 这里打出来
        try:
            import tempfile
            cands = [
                os.path.join(tempfile.gettempdir(), 'doubaoclient', 'fsg', 'logs', 'selftest.log'),
                os.path.join(os.environ.get('LOCALAPPDATA', ''), 'doubaoclient',
                             'fsg', 'logs', 'selftest.log'),
                # fsg 模块自己的日志也在同一目录, 一并打出来(门禁失败原因常在那里面)
                os.path.join(os.environ.get('LOCALAPPDATA', ''), 'doubaoclient',
                             'fsg', 'logs', 'fsg.log'),
            ]
            for lp in cands:
                if not os.path.isfile(lp):
                    continue
                with open(lp, 'r', encoding='utf-8', errors='replace') as f:
                    lines = f.read().splitlines()[-80:]
                print('[fsg] ---- %s 末尾 80 行 ----' % os.path.basename(lp), flush=True)
                for ln in lines:
                    print('   ' + ln, flush=True)
        except Exception as e:
            print('[fsg] 读 selftest.log 失败: %r' % (e,), flush=True)
        raise SystemExit('fsg 冒烟自检失败(exit=%d) —— 未产出包。'
                         '详见上面 selftest.log 与 %%LOCALAPPDATA%%\\doubaoclient\\fsg\\logs\\fsg.log'
                         % code)


def _has_module(internal: str, name: str) -> bool:
    """包内是否带了这个模块(onedir 下在 _internal/ 或 PYZ 里, 这里查前者 + 顶层 exe 旁)"""
    for cand in (os.path.join(internal, name),
                 os.path.join(internal, name + '.py'),
                 os.path.join(internal, name, '__init__.py')):
        if os.path.exists(cand):
            return True
    return False


def verify_onedir() -> str:
    """onedir 结构自检, 返回 doubaoClient.exe 路径; 缺关键文件直接抛错。"""
    exe = os.path.join(HERE, 'dist_t15', APP_NAME,
                       APP_NAME + '.exe' if platform.system() == 'Windows' else APP_NAME)
    if not os.path.isfile(exe):
        raise SystemExit('未找到产物: %s' % exe)
    base = os.path.dirname(exe)
    # PyInstaller 6.x onedir: 数据文件与依赖都在 _internal 下(main.py 运行期经 sys._MEIPASS 读)
    internal = os.path.join(base, '_internal')
    if not os.path.isdir(internal):
        internal = base  # 兼容旧布局(数据直接在 onedir 根)
    must = [os.path.join(internal, 'ui', 'index.html'),
            os.path.join(internal, 'ui', 'app.js')]
    # fsg(豆包飞书账号)模块的 UI 资源(画布前端整包)必须进包
    fsg_ui = [os.path.join(internal, 'ui', 'canvas', 'index.html'),
              os.path.join(internal, 'ui', 'canvas', 'assets')]
    for f in fsg_ui:
        if not os.path.exists(f):
            raise SystemExit('缺少 fsg 画布资源 %s (检查 --add-data ui)' % f)
    # openpyxl 是纯代码包(--collect-submodules 收进 PYZ, _internal 下不会有散文件),
    # 所以这里查不到文件是正常的 —— 真正判据是「冻结后的 exe 里能不能 import」,
    # 由 self_test_fsg() 跑 --fsg-selftest 的依赖闭合检查来判(见 app/fsg/selfcheck._deps_ok)。
    if platform.system() == 'Windows':
        # playwright 驱动(node.exe)必须进包
        driver = os.path.join(internal, 'playwright', 'driver', 'node.exe')
        if not os.path.isfile(driver):
            raise SystemExit('playwright 驱动未进包: %s (检查 --collect-data playwright)' % driver)
        # 内置 ffmpeg 必须进包(本地视频拼接; 引擎经 _MEIPASS/ffmpeg 候选找到)
        bad = verify_ffmpeg_dir(os.path.join(internal, 'ffmpeg'), deep=False)
        if bad:
            raise SystemExit('内置 ffmpeg 未进包: %s (检查 ensure_ffmpeg_binaries/--add-data)' % bad)
        # 2026-12-11: whisper 改为按需下载, 不再要求进包(这里故意不校验)
    for f in must:
        if not os.path.isfile(f):
            raise SystemExit('缺少 %s (检查 --add-data ui)' % f)
    # H3 三档工作流图必须进包(RB国内版任务画布; rb_h3.py 按 _MEIPASS/rb_wf 找)
    rb_wf_dir = os.path.join(internal, 'rb_wf')
    for fn in ('default_workflow.json', 'h3-bf16.json', 'h3-quality-civil.json',
               'h3-quality-combat.json'):
        if not os.path.isfile(os.path.join(rb_wf_dir, fn)):
            raise SystemExit('缺少 H3 工作流图 %s (检查 --add-data rb_wf)' % fn)
    # 内置水印模板必须进包(engine/wm_repair.py 本地两级去水印兜底)
    wm_dir = os.path.join(internal, 'wm_templates')
    if not os.path.isdir(wm_dir) or not any(
            fn.lower().endswith('.png') for fn in os.listdir(wm_dir)):
        raise SystemExit('内置水印模板未进包: %s (检查 --add-data wm_templates)' % wm_dir)
    print('onedir 结构 OK: %s' % base)
    return exe


def self_test_icon_patch(exe: str, version: str) -> None:
    """PS5.1 真实资源写入门禁: 在客户端 exe 副本上跑 icon_patch.ps1 并回读。

    2026-10-24 教训: 安装期脚本一旦在 Windows PowerShell 5.1 报错, 安装照常
    完成而客户端 exe 的名字/图标全是默认值(用户实测 1.0.13 / 1.0.16)。这里用
    真实 PyInstaller 产物在当前打包机跑一遍: 脚本自带写后回读校验, 退出码非 0
    或回读值不是品牌值即中止构建, 绝不产出"装完还是默认品牌"的安装包。
    """
    if platform.system() != 'Windows':
        print('非 Windows 环境, 跳过 icon_patch PS5.1 门禁')
        return
    ps51 = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                        'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    if not os.path.isfile(ps51):
        raise SystemExit('未找到 Windows PowerShell 5.1: %s' % ps51)
    script = os.path.join(HERE, 'installer', 'icon_patch.ps1')
    ico = os.path.join(HERE, 'installer', 'default.ico')
    app_name = '豆包品牌测试'
    b64 = base64.b64encode(app_name.encode('utf-8')).decode('ascii')
    # 杀软实时扫描偶发锁文件 → 同一副本重试一次(每次用全新副本, 脚本自身
    # UpdateResource 失败会回滚, 重试安全)
    last_err = ''
    orig_cookie = read_pyi_cookie(exe)
    if orig_cookie is None:
        raise SystemExit('icon_patch 门禁: %s 尾部没有 PyInstaller cookie, '
                         '打包产物形态异常, 构建中止' % exe)
    for attempt in (1, 2):
        tmpdir = tempfile.mkdtemp(prefix='t15icon_')
        copy = os.path.join(tmpdir, 'brand_test.exe')
        try:
            shutil.copy2(exe, copy)
            p = subprocess.run([ps51, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                '-File', script, '-ExePath', copy, '-IcoPath', ico,
                                '-AppName', app_name, '-Version', version],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            out = p.stdout.decode('utf-8', 'replace')
            print(out)
            if p.returncode != 0:
                last_err = 'icon_patch.ps1 PS5.1 退出码 %d' % p.returncode
            elif 'RT_ICON verified' not in out or 'RT_VERSION verified' not in out:
                last_err = 'icon_patch 输出缺少写后回读标记'
            else:
                # 用 Explorer 同源的 VersionInfo 再读一次(独立进程, 不复用脚本内缓存)
                cmd = ("$e=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%s'));"
                       "$v=(Get-Item -LiteralPath '%s').VersionInfo;"
                       "if($v.ProductName -eq $e -and $v.FileDescription -eq $e){'T15VER:OK'}"
                       "else{'T15VER:BAD product=' + $v.ProductName + ' desc=' + $v.FileDescription}"
                       ) % (b64, copy)
                p2 = subprocess.run([ps51, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                     '-Command', cmd],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                out2 = p2.stdout.decode('utf-8', 'replace')
                print(out2.strip())
                if 'T15VER:OK' in out2:
                    # 字节级完整性(2026-10-26 install-verify 教训): PyInstaller 把
                    # 同一图标名挂在多个语言槽下(实测 0/1033 双份), 只写第一个语言
                    # 的补丁会在第二语言槽留下默认字节(1.0.18 真机字节检查:
                    # exe_icons=14 missing=7, 资源语言回退仍可能显示默认图标)。
                    # 这里用 pefile 权威解析资源目录, 要求 exe 里每个 RT_ICON 槽的
                    # payload 都能对上 ico 里的某张图。
                    import struct as _struct
                    import pefile as _pefile
                    ico_all = open(ico, 'rb').read()
                    _cnt = _struct.unpack_from('<H', ico_all, 4)[0]
                    ico_hashes = set()
                    for _k in range(_cnt):
                        _o = 6 + _k * 16
                        _sz = _struct.unpack_from('<I', ico_all, _o + 8)[0]
                        _off = _struct.unpack_from('<I', ico_all, _o + 12)[0]
                        ico_hashes.add(hashlib.sha256(ico_all[_off:_off + _sz]).hexdigest())
                    _pe = _pefile.PE(copy, fast_load=True)
                    _pe.parse_data_directories(directories=[
                        _pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
                    _exe_bytes = open(copy, 'rb').read()
                    _slots = 0
                    _stale = 0
                    for _typ in _pe.DIRECTORY_ENTRY_RESOURCE.entries:
                        if _typ.id != 3:  # RT_ICON
                            continue
                        for _nm in _typ.directory.entries:
                            for _lg in _nm.directory.entries:
                                _d = _lg.data.struct
                                _foff = _pe.get_offset_from_rva(int(_d.OffsetToData))
                                _slots += 1
                                if hashlib.sha256(
                                        _exe_bytes[_foff:_foff + int(_d.Size)]).hexdigest() not in ico_hashes:
                                    _stale += 1
                    if _slots < _cnt or _stale:
                        last_err = ('icon_patch 字节级不完整: RT_ICON slots=%d ico_images=%d stale_default=%d'
                                    % (_slots, _cnt, _stale))
                        print(last_err)
                    else:
                        # PyInstaller PKG 完整性门禁(2026-10-27 用户实测 1.0.20 启动即报
                        # "Could not load PyInstaller's embedded PKG archive"): Win32
                        # UpdateResource 重写 PE 时会丢掉最后一个节之后的整段 overlay
                        # (正是 PyInstaller CArchive 归档 + cookie 存放的位置)。1.0.20
                        # 安装后取证的 installed_client.exe 里连 MEI cookie 都找不到。
                        # icon_patch.ps1 现在负责整段 overlay 保存/回填; 这里在真实
                        # Windows 上做字节级终验: 补丁后尾部 88 字节必须与补丁前完全一致。
                        new_cookie = read_pyi_cookie(copy)
                        if new_cookie is None or new_cookie[0] != orig_cookie[0]:
                            last_err = ('icon_patch 丢失 PyInstaller PKG cookie(UpdateResource '
                                        '丢弃 overlay 且未回填), 客户端会启动即挂')
                            print(last_err)
                        else:
                            print('PS5.1 icon_patch 门禁通过: 图标/版本资源按品牌写入, '
                                  '%d 个 RT_ICON 槽全部为品牌字节, PyInstaller PKG cookie 完好'
                                  % _slots)
                            return
                    # pefile 完整性未过: 落到下面的重试逻辑(last_err 已设置)
                else:
                    last_err = '版本资源回读不是品牌值: %s' % out2.strip()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if attempt == 1:
            print('icon_patch 门禁第 1 次失败(%s), 换新副本重试...' % last_err)
    raise SystemExit('icon_patch PS5.1 门禁失败, 构建中止(安装期会退回默认品牌): %s'
                     % last_err)


PYI_COOKIE_MAGIC = b'MEI\x0c\x0b\x0a\x0b\x0e'   # PyInstaller CArchive cookie
PYI_COOKIE_SIZE = 88                            # "!8sIIii64s": 8+4+4+4+4+64


def read_pyi_cookie(path: str):
    """读文件尾部 PyInstaller cookie; 返回 (cookie_bytes, pkglen, toc, toclen) 或 None。"""
    try:
        with open(path, 'rb') as fp:
            fp.seek(0, os.SEEK_END)
            size = fp.tell()
            if size < PYI_COOKIE_SIZE:
                return None
            fp.seek(size - PYI_COOKIE_SIZE)
            ck = fp.read(PYI_COOKIE_SIZE)
    except OSError:
        return None
    if ck[:8] != PYI_COOKIE_MAGIC:
        return None
    pkglen, toc, toclen = struct.unpack_from('>III', ck, 8)
    return ck, pkglen, toc, toclen


def self_test_brand_reader_append(exe: str) -> None:
    """PS5.1 真实 PyInstaller exe 上的 trailer 注入门禁(2026-10-27 新增)。

    1.0.20 真机启动即挂 "Could not load PyInstaller's embedded PKG archive
    from the executable":真机取证(安装后 installed_client.exe)里连 MEI
    cookie 都找不到 —— icon_patch.ps1 的 UpdateResource 把整段 overlay(PKG
    归档 + cookie)删掉了,该修复在 icon_patch 的门禁里验证。本门禁再锁住
    brand_reader.ps1 -AppendToExe 的 cookie 感知回写:trailer 追加后 exe 尾部
    必须仍是有效 cookie 且 pkglen 按 [trailer]+[cookie] 调整、archive_start
    不变(真实引导器实测:cookie 丢失必挂,geometry 漂移同理)。失败即中止构建。
    """
    if platform.system() != 'Windows':
        print('非 Windows 环境, 跳过 brand_reader append 门禁')
        return
    before = read_pyi_cookie(exe)
    if before is None:
        raise SystemExit('brand_reader append 门禁: %s 尾部没有 PyInstaller cookie, '
                         '打包产物形态异常, 构建中止' % exe)
    cookie0, pkglen0, toc0, toclen0 = before
    ps51 = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'),
                        'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    if not os.path.isfile(ps51):
        raise SystemExit('未找到 Windows PowerShell 5.1: %s' % ps51)
    script = os.path.join(HERE, 'installer', 'brand_reader.ps1')
    tmpdir = tempfile.mkdtemp(prefix='t15tail_')
    try:
        import json as _json
        import zlib as _zlib
        brand = {'v': 1, 'agent_code': 'AGGATE', 'app_name': '启动门禁',
                 'version': APP_VERSION, 'api_base': 'https://example.invalid/api'}
        jb = _json.dumps(brand, ensure_ascii=False).encode('utf-8')
        trailer = (b'\n<<<T15BRAND_V1>>>' + jb + b'<<<T15BRAND_END>>>'
                   + ('%08x' % (_zlib.crc32(jb) & 0xffffffff)).encode('ascii') + b'\n')
        src = os.path.join(tmpdir, 'trailer_src.exe')
        with open(src, 'wb') as fp:
            fp.write(b'MZ' + b'\x00' * 1024 + trailer)
        target = os.path.join(tmpdir, 'client.exe')
        shutil.copy2(exe, target)
        size0 = os.path.getsize(target)

        def run_reader() -> int:
            p = subprocess.run([ps51, '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                '-File', script, '-ExePath', src,
                                '-OutDir', tmpdir, '-AppendToExe', target],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            print(p.stdout.decode('utf-8', 'replace'))
            return p.returncode

        if run_reader() != 0:
            raise SystemExit('brand_reader append 门禁: PS5.1 第 1 次运行退出码非 0')
        grew = os.path.getsize(target) - size0
        after = read_pyi_cookie(target)
        if grew != len(trailer) + PYI_COOKIE_SIZE or after is None:
            raise SystemExit('brand_reader append 门禁: 追加后尾部没有有效 PyInstaller cookie '
                             '(grew=%s, 期望 %d) —— 客户端会启动即挂, 构建中止'
                             % (grew, len(trailer) + PYI_COOKIE_SIZE))
        cookie1, pkglen1, toc1, toclen1 = after
        if pkglen1 != pkglen0 + len(trailer) + PYI_COOKIE_SIZE or (toc0, toclen0) != (toc1, toclen1):
            raise SystemExit('brand_reader append 门禁: cookie pkglen/toc 未按规则回写 '
                             '(pkglen %s -> %s, 期望 %s)' % (pkglen0, pkglen1,
                                                            pkglen0 + len(trailer) + PYI_COOKIE_SIZE))
        # 归档起点必须与补丁前完全一致(引导器 filesize - pkglen 数学)
        size1 = os.path.getsize(target)
        if size0 - pkglen0 != size1 - pkglen1:
            raise SystemExit('brand_reader append 门禁: archive_start 漂移 '
                             '(%s -> %s)' % (size0 - pkglen0, size1 - pkglen1))
        # 客户端 brand.py 解析路径必须仍能拿到品牌(trailing cookie 不许干扰)
        sys.path.insert(0, HERE)
        from app import brand as _brand  # noqa: E402
        got = _brand.read_brand_tail(target)
        if got.get('agent_code') != 'AGGATE':
            raise SystemExit('brand_reader append 门禁: brand.py 读回失败: %r' % got)
        # 幂等: 第二次运行不得再动文件
        if run_reader() != 0:
            raise SystemExit('brand_reader append 门禁: PS5.1 第 2 次(幂等)运行退出码非 0')
        if os.path.getsize(target) != size1:
            raise SystemExit('brand_reader append 门禁: 幂等运行改变了文件大小')
        print('brand_reader append 门禁通过: PyInstaller cookie 已按规则回写, '
              'archive_start 不变, brand.py 读回 OK, 幂等 OK')
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def assemble_installer_payload():
    """把 onedir + 扩展 + 内置 Chromium 拼成 setup.iss 的 [Files] 源目录。"""
    src = os.path.join(HERE, 'dist_t15', APP_NAME)
    dst = os.path.join(HERE, 'installer_payload')
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    # 扩展按安装器释放位(exe 同级 extensions/)落盘; multi-account(豆包助手)已
    # 下线(2026-10-29), 源码目录保留但不打进安装包(品牌 extensions 白名单也不会加载它)
    shutil.copytree(os.path.join(HERE, 'extensions'),
                    os.path.join(dst, 'extensions'),
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'multi-account'))
    # 安装器自读品牌用的 PowerShell 助手(必须在 InitializeSetup 前可用)
    shutil.copy2(os.path.join(HERE, 'installer', 'brand_reader.ps1'),
                 os.path.join(dst, 'brand_reader.ps1'))
    # 内置 Chromium(国内源预下载)打进安装包 → 安装阶段本地解压, 零联网
    ensure_chromium_zip()
    os.makedirs(os.path.join(dst, 'chromium'), exist_ok=True)
    shutil.copy2(CHROMIUM_ZIP, os.path.join(dst, 'chromium', 'chromium-win64.zip'))
    # 内置 WebView2 引导器(~2MB)打进安装包 → 安装阶段离线静默安装渲染层
    ensure_webview2_bootstrapper()
    os.makedirs(os.path.join(dst, 'webview2'), exist_ok=True)
    shutil.copy2(WEBVIEW2_BOOTSTRAP,
                 os.path.join(dst, 'webview2', 'MicrosoftEdgeWebview2Setup.exe'))
    # 文件清单(2026-11-25): 装机后客户端静默核对存在性+大小, 只写日志(排障用)
    write_files_manifest(dst)
    print('installer_payload 就绪: %s (含内置 Chromium)' % dst)


def write_files_manifest(payload_dir: str) -> str:
    """遍历安装器 payload 写 files.manifest.json(相对路径 → 字节数)。

    装机后该文件随安装目录只读存在, 客户端启动时 app/integrity.py 以它为
    基线静默核对(仅存在性 + 大小, 只写日志); 运行期数据都在 %LOCALAPPDATA%,
    不会进清单造成误报。清单自身不在清单内。
    根级 *.exe 不收录: 安装器 ssPostInstall 会对主 exe 做品牌确定性改造
    (改名 + 尾部追加 + 图标/版本资源替换), 大小必然与打包期不同。"""
    files = {}
    for root, dirs, names in os.walk(payload_dir):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for fn in names:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, payload_dir).replace(os.sep, '/')
            if rel == 'files.manifest.json':
                continue
            if '/' not in rel and rel.lower().endswith('.exe'):
                continue  # 根级主程序 exe: 装机时被品牌流程改造
            try:
                files[rel] = {'size': os.path.getsize(p)}
            except OSError as e:
                print('清单跳过 %s: %s' % (rel, e))
    out = os.path.join(payload_dir, 'files.manifest.json')
    with open(out, 'w', encoding='utf-8') as fp:
        json.dump({'v': 1, 'ts': int(time.time()), 'files': files},
                  fp, ensure_ascii=False, sort_keys=True, indent=1)
    print('文件清单: %d 个文件 → %s' % (len(files), out))
    return out


def build_installer(version: str) -> str:
    """调用 Inno Setup ISCC 编译主模板安装器, 返回产物路径。"""
    iscc = os.environ.get('ISCC', '')
    if not iscc:
        for cand in (r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
                     r'C:\Program Files\Inno Setup 6\ISCC.exe'):
            if os.path.isfile(cand):
                iscc = cand
                break
    if not iscc:
        raise SystemExit('找不到 ISCC.exe, 请安装 Inno Setup 6.3+ 或设 ISCC 环境变量')
    out = os.path.join(HERE, 'installer_out')
    code = run([iscc, '/Qp', '/DAPP_VERSION=%s' % version,
                '/DAPP_PAYLOAD=%s' % os.path.join(HERE, 'installer_payload'),
                # 编译器目录给 setup.iss 探测中文语言包用(替代 ISPP 的 Compiler 预置变量)
                '/DISCC_DIR=%s' % os.path.dirname(iscc),
                os.path.join(HERE, 'installer', 'setup.iss')])
    if code != 0:
        raise SystemExit('ISCC 编译失败(exit=%d)' % code)
    exe = os.path.join(out, 'doubao-%s.exe' % version)
    if not os.path.isfile(exe):
        raise SystemExit('ISCC 产物缺失: %s' % exe)
    print('主模板安装器: %s  → 上传总后台「EXE 打包 → 上传主模板」' % exe)
    return exe


def check_imports() -> list:
    """逐个 import app/ 下的模块, 抓相对导入写错这类"打包机不报错、EXE 启动才炸"的缺陷。

    只做 import(不实例化/不跑 main), 不会开窗也不会调上游。
    """
    import importlib
    import sys
    bad = []
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    for sub, dirs, files in os.walk(os.path.join(HERE, 'app')):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for fn in sorted(files):
            if not fn.endswith('.py'):
                continue
            rel = os.path.relpath(os.path.join(sub, fn), HERE).replace('\\', '/')
            mod = rel[:-3].replace('/', '.')
            if mod.endswith('.__init__'):
                mod = mod[:-9]
            try:
                importlib.import_module(mod)
            except Exception as e:  # noqa: BLE001 任何导入异常都要报出来
                bad.append('模块导入失败 %s: %s: %s(EXE 启动即崩)' % (mod, type(e).__name__, e))
    return bad


def check_undefined_names() -> list:
    """symtable 静态检查: 函数里引用了"任何可见作用域都没绑定过"的名字。

    这类缺陷 py_compile / pyinstaller 全都抓不到(只有运行到那一行才炸
    NameError): 1.0.31 logcenter(日志 NameError 被吞)与 1.0.38 runner
    (任务一发就 NameError 必败)都是同一类。绑定判定用 Symbol.is_local()
    (DEF_BOUND = 赋值 | 形参 | import, 普通赋值判定不含 import 会全盘误报);
    子作用域可见名 = 各祖先作用域已绑定名并集, 引用了不在集合里且非内建的名字即报。
    返回错误列表(空=通过), 由 self_check 并入总门禁。
    """
    import builtins
    import glob
    import symtable
    bltn = set(dir(builtins)) | {'__name__', '__file__', '__doc__', '__package__',
                                 '__spec__', '__loader__', '__builtins__', '__cached__',
                                 '__class__'}
    bad = []

    def scan(tbl, visible: set, path: str):
        here = {s.get_name() for s in tbl.get_symbols()
                if s.is_local() or s.is_parameter()}
        # class 体对方法不是闭包作用域, 但默认参数/装饰器可见; 放行(宁漏报勿误报)
        vis = visible | here
        for sym in tbl.get_symbols():
            n = sym.get_name()
            if not sym.is_referenced() or n in vis or n in bltn:
                continue
            if sym.is_free():
                continue            # 祖先作用域闭包变量, 上层已绑定
            bad.append('%s: %s() 引用未定义名字 %r(运行到必 NameError)'
                       % (path, tbl.get_name(), n))
        for ch in tbl.get_children():
            scan(ch, vis, path)

    pys = [os.path.join(HERE, 'main.py')]
    pys += sorted(glob.glob(os.path.join(HERE, 'app', '*.py')))
    pys += sorted(glob.glob(os.path.join(HERE, 'app', 'engine', '*.py')))
    for fp in pys:
        rel = os.path.relpath(fp, HERE)
        with open(fp, encoding='utf-8') as fh:
            src = fh.read()
        scan(symtable.symtable(src, fp, 'exec'), set(), rel)
        for i, line in enumerate(src.splitlines(), 1):
            s = line.split('#')[0].strip()
            if s.startswith('from ') and s.endswith('import *'):
                bad.append('%s:%d 星号导入会让未定义名检查失真, 请改显式导入' % (rel, i))
    return bad


def self_check():
    """无 PyInstaller 环境也能跑的结构自检(Linux 开发机冒烟)。"""
    errs = []
    must = ['main.py', 'requirements.txt', 'site.json', 'ui/index.html', 'ui/app.js',
            'extensions/doubao-intl/manifest.json',
            'installer/setup.iss', 'installer/brand_reader.ps1',
            'installer/icon_patch.ps1', 'installer/shortcut_fix.ps1',
            'installer/chromium_setup.ps1',
            'installer/default.ico', 'installer/version_info.py']
    for f in must:
        if not os.path.isfile(os.path.join(HERE, f)):
            errs.append('缺少 %s' % f)
    # main.py 不得再给 pywebview 传 icon(Windows 后端不支持 → TypeError 闪退)
    main_src = open(os.path.join(HERE, 'main.py'), encoding='utf-8').read()
    if "create_window(" in main_src and 'icon=' in main_src.split('create_window(', 1)[1].split(')', 1)[0]:
        errs.append('main.py 的 create_window 仍传了 icon 参数(Windows 后端会 TypeError 闪退)')
    # 中文语言包必须是 UTF-8(带 BOM)或纯 ASCII: UTF-16LE 会让 ISCC 报
    # "Illegal null character on line 1" 直接编译中止
    isl = open(os.path.join(HERE, 'installer', 'ChineseSimplified.isl'), 'rb').read()
    if isl[:3] != b'\xef\xbb\xbf' and b'\x00' in isl[:512]:
        errs.append('installer/ChineseSimplified.isl 是 UTF-16 编码, ISCC 无法加载(需转 UTF-8+ BOM)')
    # version_info.py 必须是单个可 eval 表达式(PyInstaller 整文件 eval 反序列化;
    # 混入 docstring/import 会在打包机上 SyntaxError → ValueError 构建失败)
    import ast  # noqa: E402
    try:
        vi_src = open(os.path.join(HERE, 'installer', 'version_info.py'), encoding='utf-8').read()
        ast.parse(vi_src, mode='eval')
    except SyntaxError as e:
        errs.append('installer/version_info.py 不是单个表达式(eval 反序列化会失败): 行 %s %s'
                    % (e.lineno, e.msg))
    if '--windowed' not in ' '.join(PYINSTALLER):
        errs.append('PyInstaller 参数缺 --windowed(会带黑色控制台窗口)')
    # playwright 版本与 chromium revision 常量强绑定(打包脚本/安装器两处一致)
    req = open(os.path.join(HERE, 'requirements.txt'), encoding='utf-8').read()
    m = [l for l in req.splitlines() if l.strip().startswith('playwright==')]
    if not m:
        errs.append('requirements.txt 未锁 playwright 版本')
    else:
        iss = open(os.path.join(HERE, 'installer', 'setup.iss'), encoding='utf-8').read()
        rev = '1134' if '1.47.0' in m[0] else '?'
        if rev != '?' and rev not in iss:
            errs.append('setup.iss 内 CHROMIUM_REV 与 requirements.txt 的 playwright 版本不一致')
    # 内置 Chromium zip: 在位则校验内容
    if os.path.isfile(CHROMIUM_ZIP) and os.path.getsize(CHROMIUM_ZIP) > 1024:
        if not verify_chromium_zip(CHROMIUM_ZIP):
            errs.append('内置 Chromium zip 损坏(缺 chrome.exe): %s' % CHROMIUM_ZIP)
    # 内置 ffmpeg: 在位则深度校验(PE/大小/libx264 能力); 缺失不报错 —— 打包机
    # main() 会 ensure_ffmpeg_binaries() 自动下载, Linux 自检环境允许没下载过
    if os.path.isdir(FFMPEG_DIR):
        bad = verify_ffmpeg_dir(FFMPEG_DIR)
        if bad:
            errs.append('内置 ffmpeg 不合格: %s (删除 %s 后重跑可自动重下)' % (bad, FFMPEG_DIR))
    # 2026-12-11: whisper 二进制改成客户端按需下载, 不再随安装包分发 →
    # 这里原来的"在位则校验"门禁对已经不进包的组件没意义, 而且打包机上残留半份
    # 旧的 installer/whisper/ 时会误杀构建。整段去掉。
    # 拼接引擎模块必须存在(bridge 以 from . import video_merge 引用)
    if not os.path.isfile(os.path.join(HERE, 'app', 'video_merge.py')):
        errs.append('缺少 app/video_merge.py(本地视频拼接引擎)')
    # 品牌 trailer 解析/回写 roundtrip(与服务端 PHP 字节级同格式)
    sys.path.insert(0, HERE)
    from app import brand  # noqa: E402
    from app import sitecfg  # noqa: E402
    import zlib  # noqa: E402
    # 站点地址唯一来源门禁: 只能来自 site.json, 代码里不得再写死域名 / 服务器绝对路径
    site = sitecfg.site_url()
    if not site:
        errs.append('site.json 缺失或 site_url 为空(客户端拿不到站点地址)')
    for rel in ('main.py', 'build_exe.py', 'app/sitecfg.py', 'app/engine/chromium.py'):
        txt = open(os.path.join(HERE, rel), encoding='utf-8').read()
        if site and site in txt:
            errs.append('%s 里写死了站点地址 %s(只能来自 site.json)' % (rel, site))
        if BT_SITE_PREFIX in txt:
            errs.append('%s 里写死了服务器绝对路径(应按 __file__ 推导)' % rel)
    sample = {'v': 1, 'agent_code': 'TESTCODE', 'app_name': '冒烟品牌', 'version': APP_VERSION,
              'api_base': sitecfg.api_base()}
    raw = ('<<<T15BRAND_V1>>>' + json.dumps(sample, ensure_ascii=False)
           + '<<<T15BRAND_END>>>' + '%08x' % (zlib.crc32(
               json.dumps(sample, ensure_ascii=False).encode('utf-8')) & 0xffffffff))
    dummy = os.path.join(HERE, 'build_t15', 'trailer_roundtrip.bin')
    os.makedirs(os.path.dirname(dummy), exist_ok=True)
    with open(dummy, 'wb') as fp:
        fp.write(b'MZ...faked exe payload...')
        fp.write(b'\n' + raw.encode('utf-8') + b'\n')
    got = brand.read_brand_tail(dummy)
    if got.get('agent_code') != 'TESTCODE':
        errs.append('品牌 trailer roundtrip 失败: %r' % got)
    os.remove(dummy)
    # 未定义名静态门禁(symtable): 1.0.31/1.0.38 两次 NameError 任务必败的教训
    errs.extend(check_undefined_names())
    # 导入自检: 相对导入写错(. 与 .. 混淆)py_compile / 未定义名检查都抓不到,
    # 但 EXE 启动链(main→app.bridge→app.engine.runner→各 executor)会直接
    # ImportError 闪退(2026-11-27 ai_h3s.py 写成 from . import paths, 新版一启动就挂)
    errs.extend(check_imports())
    if errs:
        print('\n'.join('✗ ' + e for e in errs))
        raise SystemExit(1)
    print('build_exe 自检通过: 结构/无黑窗/版本绑定/trailer roundtrip 全部 OK')


def ensure_version_file(version: str) -> str:
    """按本次构建版本号生成 PyInstaller 版本资源文件(单个可 eval 表达式)。

    静态 installer/version_info.py 的 filevers 恒为 1.0.0.0 → 客户端 exe 属性页
    版本号永远是 1.0.0.0; 这里按 --version 实参生成, 资源管理器悬停提示/属性页/
    UAC 弹窗全部显示真实版本。代理品牌构建时安装期 icon_patch.ps1 会再按品牌重写。
    """
    nums = []
    for seg in ('%s.' % version).split('.')[:4]:
        digits = ''.join(ch for ch in seg if ch.isdigit())
        nums.append(min(int(digits or 0), 65535))
    while len(nums) < 4:
        nums.append(0)
    a, b, c, d = nums
    ver4 = '%d.%d.%d.%d' % (a, b, c, d)
    content = (
        "# -*- coding: utf-8 -*-\n"
        "# 本文件由 build_exe.py --version %s 自动生成(勿手改): 单个表达式,\n"
        "# PyInstaller 以整文件 eval 反序列化, 混入语句会 SyntaxError 构建失败。\n"
        "VSVersionInfo(\n"
        "    ffi=FixedFileInfo(\n"
        "        filevers=(%d, %d, %d, %d),\n"
        "        prodvers=(%d, %d, %d, %d),\n"
        "        mask=0x3F,\n"
        "        flags=0x0,\n"
        "        OS=0x40004,\n"
        "        fileType=0x1,\n"
        "        subtype=0x0,\n"
        "        date=(0, 0),\n"
        "    ),\n"
        "    kids=[\n"
        "        StringFileInfo([\n"
        "            StringTable('080404b0', [\n"
        "                StringStruct('CompanyName', 'doubaoClient'),\n"
        "                StringStruct('FileDescription', 'AI工作台'),\n"
        "                StringStruct('FileVersion', '%s'),\n"
        "                StringStruct('InternalName', 'doubaoClient'),\n"
        "                StringStruct('LegalCopyright', 'Copyright (C) 2026'),\n"
        "                StringStruct('OriginalFilename', 'doubaoClient.exe'),\n"
        "                StringStruct('ProductName', 'AI工作台'),\n"
        "                StringStruct('ProductVersion', '%s'),\n"
        "            ])\n"
        "        ]),\n"
        "        VarFileInfo([VarStruct('Translation', [2052, 1200])]),\n"
        "    ]\n"
        ")\n"
    ) % (version, a, b, c, d, a, b, c, d, ver4, version)
    import ast  # noqa: E402
    ast.parse(content, mode='eval')   # 不是单个表达式立即失败, 不等打包机
    path = os.path.join(HERE, 'installer', 'version_info_gen.py')
    with open(path, 'w', encoding='utf-8') as fp:
        fp.write(content)
    print('版本资源已生成: %s (FileVersion=%s ProductVersion=%s)' % (path, ver4, version))
    return path


def write_site_json(url: str) -> str:
    """把 --site-url 写回 site.json(客户端站点地址唯一来源)。

    PyInstaller --add-data 在打包时读取 site.json, 所以必须在打包前落盘。
    不传 --site-url 时保留文件现值(改域名 = 改 site.json, 不用改代码)。
    """
    url = url.strip().rstrip('/')
    if not (url.startswith('http://') or url.startswith('https://')):
        raise SystemExit('--site-url 须以 http:// 或 https:// 开头, 收到: %s' % url)
    path = os.path.join(HERE, 'site.json')
    with open(path, 'w', encoding='utf-8') as fp:
        json.dump({'site_url': url}, fp, ensure_ascii=False, indent=2)
        fp.write('\n')
    print('site.json 已更新: site_url=%s (%s)' % (url, path))
    return path


def main():
    ap = argparse.ArgumentParser(description='test15 EXE 客户端打包')
    ap.add_argument('--installer', action='store_true', help='编译 Inno 主模板安装器')
    ap.add_argument('--version', default=APP_VERSION)
    ap.add_argument('--site-url', default='', help='站点地址(如 https://x.com); 不给则用 site.json 现值')
    ap.add_argument('--check-only', action='store_true', help='仅结构自检')
    args = ap.parse_args()

    if args.site_url:
        write_site_json(args.site_url)

    self_check()
    if args.check_only:
        return

    if platform.system() != 'Windows' and not os.environ.get('T15_FORCE_BUILD'):
        print('当前非 Windows(PyInstaller 不支持跨平台出 Windows 包), 只完成了自检。'
              '请在 Windows 打包机运行: python build_exe.py [--installer]')
        return
    if not check_pyinstaller_available():
        raise SystemExit('未安装 pyinstaller, 先: pip install -r requirements.txt')

    # 内置 ffmpeg(本地视频拼接): 缺失自动下载(npmmirror 优先), 校验失败即中止
    ensure_ffmpeg_binaries()
    ffmpeg_add_data = ['--add-data', os.pathsep.join([FFMPEG_DIR, 'ffmpeg'])]
    # 2026-12-11: whisper 二进制不再进安装包 —— 语音识别只是「智能字幕 / 文案提取 /
    # 短剧二创台词识别」三个功能的可选依赖, 却让安装包白白多背 ~70MB。
    # 改成客户端首次使用时按需下载(多源 + 断点续传 + PE 魔数校验, 见
    # app/whisper_asr.py: download_binary/ensure_binary)。
    # 模型(ggml-base-q5_1.bin)本来就是按需下载的, 二进制现在口径一致了。

    pyargs = list(PYINSTALLER)
    pyargs[pyargs.index('--version-file') + 1] = ensure_version_file(args.version)
    pyargs += ffmpeg_add_data
    code = run([sys.executable, '-m', 'PyInstaller'] + pyargs, cwd=HERE)
    if code != 0:
        raise SystemExit('PyInstaller 失败(exit=%d)' % code)
    exe = verify_onedir()
    # fsg(豆包飞书账号)冒烟自检门禁: 在真实冻结 exe 里跑 --fsg-selftest
    # (模块是否进包 / 271 op 是否可调 / 画布资源是否在 / 1:1 逐字节 / 诊断包导出)
    # 失败即中止 —— 不产出坏包, 避免把问题带到用户机器上。
    self_test_fsg(exe)
    # 品牌资源写入门禁: 真实 PyInstaller exe + 真 PS5.1, 失败即中止(不产出坏包)
    self_test_icon_patch(exe, args.version)
    self_test_brand_reader_append(exe)
    assemble_installer_payload()
    if args.installer:
        build_installer(args.version)


if __name__ == '__main__':
    main()

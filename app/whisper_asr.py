# -*- coding: utf-8 -*-
"""本地语音识别引擎(2026-11-17) —— whisper.cpp 纯客户端实现, 全程不经服务器。

能力:
- whisper-cli 定位: DOUBAO_WHISPER 覆盖 → 安装目录 whisper/ → _MEIPASS → PATH 兜底
  (二进制随安装包内置, 与 ffmpeg 同模式)
- 模型管理: ggml-base-q5_1(~60MB) 存 data_dir/whisper/; 首次使用自动下载
  (ModelScope 国内源优先, hf-mirror/官方兜底; 断点续传 + 进度回调; ggml 魔数校验)
- 音频预处理: ffmpeg 抽 16kHz 单声道 pcm_s16le wav(whisper.cpp 要求)
- 转写: whisper-cli -m 模型 --language zh --output-srt --output-txt --print-progress
- 进度: stderr "progress = N%" 逐行解析 → 进度回调(0~100)
- 取消: Windows taskkill /T /F 杀进程树, POSIX terminate→kill
- 停滞兜底: stderr 连续 WHISPER_STALL_S 秒无新输出判失败(防挂死占住唯一并发位)

线程模型: 本模块只提供"一次转写"的同步函数, 由 local_jobs.LocalJobs 在作业线程调用;
同一时刻全局只允许一个本地作业在跑(并发闸在 LocalJobs 层)。
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import logcenter, paths

# 模块级日志(不依赖调用方传 log): 模型多源下载/转写/抽音频的失败全程留痕,
# 客户端报障导出诊断包即可还原链路
_log = logcenter.log_fn('asr')

# ── 下载源(2026-11-20 已实测可达; 国内源优先, 多源兜底防单点) ────────────────
WHISPER_VER = 'v1.7.6'
BIN_URL = ('https://github.com/ggml-org/whisper.cpp/releases/download/'
           + WHISPER_VER + '/whisper-bin-x64.zip')
MODEL_URLS = (
    # ModelScope 国内源(阿里魔搭, LFS 落地 cdn-lfs-cn-1.modelscope.cn 国内 CDN,
    # 已实测: 200 直达/Range 206 续传/ggml 魔数 b'lmgg' 正确/总长 59707625 字节)。
    'https://modelscope.cn/models/iceCream2025/whisper.cpp/resolve/master/'
    'ggml-base-q5_1.bin',
    # hf-mirror 会 302 到海外 Xet CDN, 国内常拉不动, 仅作备用。
    'https://hf-mirror.com/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin',
    'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin',
)
MODEL_NAME = 'ggml-base-q5_1.bin'
MODEL_MIN_BYTES = 30 * 1048576      # 完整模型 ≈59.7MB; 低于 30MB 视为残缺件
LANGS = ('zh', 'auto')              # 转写语言(UI 提供 中文/自动 两档)
WHISPER_STALL_S = 900               # stderr 停滞判定窗(15 分钟无输出判挂死)

_PROGRESS_RE = re.compile(r'progress\s*=\s*([\d.]+)%')


class AsrError(Exception):
    """可读的识别失败(直接回给 UI 的 msg)。"""


def _frozen():
    return sys


def _app_root() -> str:
    """安装目录(打包版=exe 所在目录; 裸跑=client-src 根)。与 video_merge 同口径。"""
    if getattr(_frozen(), 'frozen', False):
        return os.path.dirname(os.path.abspath(_frozen().executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _popens(args, **kw):
    """起进程: Windows 隐藏控制台窗口(打包为 windowed 程序, 弹黑框极难看)。"""
    if sys.platform == 'win32':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        kw.setdefault('creationflags', flags)
    return subprocess.Popen(args, **kw)


def kill_tree(proc) -> None:
    """杀进程树(win: taskkill /T /F; posix: terminate→kill 兜底)。"""
    if not proc:
        return
    try:
        if sys.platform == 'win32':
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)],
                           capture_output=True, timeout=10)
        else:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:  # noqa: BLE001
        pass


# ── 定位与状态 ───────────────────────────────────────────────────
def _cli_candidates() -> list:
    """whisper-cli 候选路径(环境变量 → 按需下载目录 → 安装目录 → _MEIPASS → PATH)。

    2026-12-11: 安装器不再打包 whisper 二进制, 改首次使用时按需下载,
    所以候选里多了 data_dir/whisper_bin/ 这一档(优先级最高, 用户自装的也在那)。
    """
    out = []
    override = os.environ.get('DOUBAO_WHISPER', '').strip()
    if override:
        if os.path.isfile(override):
            out.append(override)
        else:
            out.append(os.path.join(override, 'whisper-cli.exe'))
            out.append(os.path.join(override, 'whisper-cli'))
    d = bin_dir()
    out.append(os.path.join(d, 'whisper-cli.exe'))
    out.append(os.path.join(d, 'whisper-cli'))
    root = _app_root()
    out.append(os.path.join(root, 'whisper', 'whisper-cli.exe'))
    out.append(os.path.join(root, 'whisper', 'whisper-cli'))
    if getattr(_frozen(), 'frozen', False):
        base = getattr(_frozen(), '_MEIPASS', '')
        if base:
            out.append(os.path.join(base, 'whisper', 'whisper-cli.exe'))
            out.append(os.path.join(base, 'whisper', 'whisper-cli'))
    return out


def locate_cli() -> str:
    for p in _cli_candidates():
        if p and os.path.isfile(p):
            return p
    return shutil.which('whisper-cli') or ''


def models_dir() -> str:
    return paths.data_dir('whisper')


def bin_dir() -> str:
    """语音识别二进制目录(按需下载后落这里)。"""
    return paths.data_dir('whisper_bin')


def model_path() -> str:
    return os.path.join(models_dir(), MODEL_NAME)


def model_ready() -> bool:
    p = model_path()
    return os.path.isfile(p) and os.path.getsize(p) >= MODEL_MIN_BYTES


# ── 语音识别二进制按需下载(2026-12-11) ──────────────────────────
# 竞品做法: whisper 不进安装包, 首次用时按需下载(带进度 + 校验 + 可取消)。
# 本项目原来把 whisper-bin-x64.zip 整个塞进安装器(~70MB), 白白撑大安装包 ——
# 而语音识别只是「智能字幕 / 文案提取 / 短剧二创台词识别」三个功能的可选依赖。
# 现在改成: 安装器不打包, 首次点用时自动下载(多源 + 断点续传 + 魔数校验)。
BIN_MIN_BYTES = 200 * 1024        # whisper-cli.exe 约 470KB, 低于 200KB 视为残件
BIN_REQUIRED = ('whisper-cli.exe', 'whisper.dll', 'ggml.dll', 'ggml-cpu.dll')
BIN_MIRRORS = (
    # ghproxy 国内加速优先, 直连 GitHub 兜底
    'https://ghfast.top/https://github.com/ggml-org/whisper.cpp/releases/download/'
    + WHISPER_VER + '/whisper-bin-x64.zip',
    BIN_URL,
)

# ── VC++ 运行库(2026-12-11) ─────────────────────────────────────
# whisper-cli.exe 是 MSVC 构建, 依赖 MSVCP140/VCRUNTIME140/VCRUNTIME140_1/VCOMP140。
# 用户机没装 VC redist 就起不来(退出码 -1073741515)。官方 whisper 包里**不含**
# 这几个 dll —— 原来靠打包时随安装包发一份, 改成按需下载后必须自己补。
# 做法与打包脚本一致: PyPI msvc-runtime 包(微软官方允许再分发的 dll), 固定版本
# + 校验 sha256, app-local 部署(放在 whisper-cli.exe 同目录, 不改系统)。
VC_DLLS = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'vcomp140.dll')
VC_WHEEL_URL = ('https://files.pythonhosted.org/packages/c2/6e/'
                '7ba5696e9d8c1bcb01352f06e441497c308e84f75aba598400646ab31ca7/'
                'msvc_runtime-14.51.36231-cp313-cp313-win_amd64.whl')
VC_WHEEL_SHA256 = 'f3c3ac4f733a774f6ae209567e533bfde6f72dc1c10977733bfe09ce01e5b624'


def binary_ready() -> bool:
    """语音识别二进制是否已就位(在按需下载目录里)。"""
    d = bin_dir()
    for name in BIN_REQUIRED:
        p = os.path.join(d, name)
        if not os.path.isfile(p):
            return False
    cli = os.path.join(d, 'whisper-cli.exe')
    if not os.path.isfile(cli) or os.path.getsize(cli) < BIN_MIN_BYTES:
        return False
    # VC 运行库缺失时 whisper-cli 起不来(退出码 -1073741515)——
    # 官方包不含这几个 dll, 按需下载必须自己补上
    if os.name == 'nt':
        for name in VC_DLLS:
            p = os.path.join(d, name)
            if not os.path.isfile(p) or os.path.getsize(p) < 20 * 1024:
                return False
    return True


def _ensure_vc_runtime(dest: str) -> None:
    """补齐 VC++ 运行库 dll 到 whisper-cli.exe 同目录(app-local 部署)。"""
    import hashlib
    import io
    import zipfile
    if os.name != 'nt':
        return
    missing = [n for n in VC_DLLS
               if not os.path.isfile(os.path.join(dest, n))]
    if not missing:
        return
    _log('下载 VC 运行库: %s' % VC_WHEEL_URL)
    req = urllib.request.Request(VC_WHEEL_URL,
                                 headers={'User-Agent': 't15-client/1.0'})
    with urllib.request.urlopen(req, timeout=600) as resp:
        raw = resp.read()
    if VC_WHEEL_SHA256:
        got = hashlib.sha256(raw).hexdigest()
        if got != VC_WHEEL_SHA256:
            raise AsrError('VC 运行库校验不通过(期望 %s 实得 %s)'
                           % (VC_WHEEL_SHA256[:12], got[:12]))
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            base = os.path.basename(name)
            if base not in VC_DLLS:
                continue
            with zf.open(name) as src, open(os.path.join(dest, base), 'wb') as out:
                out.write(src.read())
    _log('VC 运行库就位: %s' % ', '.join(VC_DLLS))


def _magic_ok(path: str, magic: bytes) -> bool:
    """校验下载物头部魔数(zip=PK, exe=MZ)。"""
    try:
        with open(path, 'rb') as f:
            return f.read(len(magic)) == magic
    except Exception:  # noqa: BLE001
        return False


def download_binary(progress_cb=None, cancel_evt=None) -> str:
    """按需下载语音识别二进制到 data_dir/whisper_bin/。

    progress_cb(done_bytes, total_bytes); cancel_evt 置位 → AsrError('已手动取消')。
    多源依次尝试; 解压后校验必需文件齐全, 缺一重试下一个源。
    """
    if binary_ready():
        return bin_dir()
    d = bin_dir()
    os.makedirs(d, exist_ok=True)
    zip_path = os.path.join(d, '_whisper-bin.zip')
    last_err = ''
    for url in BIN_MIRRORS:
        if cancel_evt is not None and cancel_evt.is_set():
            raise AsrError('已手动取消')
        try:
            _log('下载语音识别组件: %s' % url)
            _download_zip(url, zip_path, progress_cb, cancel_evt)
            _extract_binary(zip_path, d)
            _ensure_vc_runtime(d)      # VC 运行库不在官方包里, 得自己补
            if binary_ready():
                _log('语音识别组件就位: %s' % d)
                return d
            last_err = '解压后缺少必需文件'
        except AsrError as e:
            # 取消是用户意图 → 直接往外抛; 其余是"这个源不行" → 换下一个源
            if cancel_evt is not None and cancel_evt.is_set():
                raise
            last_err = str(e)
            _log('语音识别组件下载失败(换源): %s' % e)
        except Exception as e:  # noqa: BLE001 单源失败换下一个
            last_err = str(e)
            _log('语音识别组件下载失败(换源): %s' % e)
    raise AsrError('语音识别组件下载失败: %s' % (last_err or '未知错误'))


def _download_zip(url: str, dest: str, progress_cb=None, cancel_evt=None) -> None:
    """下载 zip(断点续传 .part 追加)。"""
    part = dest + '.part'
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    if have:
        req.add_header('Range', 'bytes=%d-' % have)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            total = int(r.headers.get('Content-Length') or 0) + have
            mode = 'ab' if (have and r.status == 206) else 'wb'
            if mode == 'wb':
                have = 0
            done = have
            with open(part, mode) as f:
                while True:
                    if cancel_evt is not None and cancel_evt.is_set():
                        raise AsrError('已手动取消')
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total)
    except AsrError:
        raise
    except Exception as e:  # noqa: BLE001
        raise AsrError('下载失败: %s' % str(e)[:120])
    if not _magic_ok(part, b'PK'):
        # 不是 zip(大概率是 CDN 错误页/劫持页), 删残件重来
        try:
            os.remove(part)
        except Exception:  # noqa: BLE001
            pass
        raise AsrError('下载物不是有效的压缩包(源被劫持或 CDN 错误页)')
    try:
        os.replace(part, dest)
    except Exception as e:  # noqa: BLE001
        raise AsrError('落盘失败: %s' % str(e)[:80])


def _extract_binary(zip_path: str, dest: str) -> None:
    """解压 whisper-bin-x64.zip, 只取需要的文件(whisper-cli.exe + 依赖 dll)。"""
    import zipfile
    try:
        with zipfile.ZipFile(zip_path) as z:
            for name in z.namelist():
                base = os.path.basename(name)
                if base in BIN_REQUIRED or base.lower().endswith(('.dll',)):
                    if name.endswith('/'):
                        continue
                    try:
                        z.extract(name, dest)
                    except Exception:  # noqa: BLE001 单文件失败不拦其余
                        continue
    except Exception as e:  # noqa: BLE001
        raise AsrError('解压失败: %s' % str(e)[:120])
    # zip 里是 Release/xxx 结构, 把 Release 下的文件提到 dest 根
    for root, _dirs, files in os.walk(dest):
        if os.path.basename(root).lower() != 'release':
            continue
        for fn in files:
            src = os.path.join(root, fn)
            dst = os.path.join(dest, fn)
            if src == dst:
                continue
            try:
                if os.path.isfile(dst):
                    os.remove(dst)
                os.replace(src, dst)
            except Exception:  # noqa: BLE001
                pass


def ensure_binary(progress_cb=None, cancel_evt=None) -> str:
    """确保二进制可用: 装好的直接用, 没有就按需下载。返回 cli 路径。"""
    cli = locate_cli()
    if cli:
        return cli
    download_binary(progress_cb, cancel_evt)
    return locate_cli()


def status() -> dict:
    """工具可用性诊断(UI 进入字幕/文案页时校验)。"""
    cli = locate_cli()
    ready = model_ready()
    ok = bool(cli) and ready
    msg = ''
    if not cli:
        msg = '语音识别组件未安装(首次使用会自动下载, 约 70MB)'
    elif not ready:
        msg = '识别模型待下载(首次使用自动完成, 约 60MB)'
    return {'cli': cli, 'model': model_path(), 'model_ready': ready,
            'model_size': os.path.getsize(model_path()) if os.path.isfile(model_path()) else 0,
            'bin_ready': bool(cli), 'ok': ok, 'msg': msg}


# ── 模型下载(断点续传 + 进度回调) ────────────────────────────────
def download_model(progress_cb=None, cancel_evt=None) -> str:
    """下载识别模型到 data_dir/whisper/。断点续传(.part 追加), ggml 魔数校验。

    progress_cb(done_bytes, total_bytes); cancel_evt 置位 → AsrError('已手动取消')。
    多源依次尝试: ModelScope 国内源优先, 失败自动切 hf-mirror → 官方源。
    残件自愈: .part 头部魔数不合法(旧源把 302 错误页写进了残件)自动删除重下;
    下载后校验不过同样丢残件换下一个源, 不会卡死在坏残件上。
    """
    dst = model_path()
    os.makedirs(models_dir(), exist_ok=True)
    if model_ready():
        return dst
    part = dst + '.part'
    last_err = ''
    _log('识别模型开始下载: %s (已有断点 %.1fMB)'
         % (dst, os.path.getsize(part) / 1048576.0 if os.path.isfile(part) else 0.0))
    for url in MODEL_URLS:
        try:
            done = os.path.getsize(part) if os.path.isfile(part) else 0
            if done > 0 and not _part_resumable(part):
                # 残件头部不是 ggml 魔数(多为先前源重定向出的 HTML 错误页),
                # 从这里续传只会产出坏文件 → 删除重下。
                try:
                    os.remove(part)
                except OSError:
                    pass
                done = 0
            headers = {'User-Agent': 'doubaoClient/1.0'}
            if done > 0:
                headers['Range'] = 'bytes=%d-' % done
            try:
                resp = urllib.request.urlopen(
                    urllib.request.Request(url, headers=headers), timeout=60)
            except urllib.error.HTTPError as e:
                # 断点续传恰好在文件末尾断开时, 续传起点==全长 → 服务端回 416。
                # 说明 .part 已完整, 校验后直接收编; 校验不过则删残件重头下。
                if e.code == 416 and os.path.isfile(part) \
                        and os.path.getsize(part) >= MODEL_MIN_BYTES:
                    try:
                        _check_ggml(part)
                        os.replace(part, dst)
                        _log('模型 .part 已完整(416), 校验通过直接收编: %s' % dst)
                        return dst
                    except AsrError:
                        try:
                            os.remove(part)
                        except OSError:
                            pass
                        continue
                raise
            total = int(resp.headers.get('Content-Length') or 0)
            # 已按续传起点发了 Range, 服务端若不支持(200 全量)则重头写
            resume = getattr(resp, 'status', 0) == 206 and done > 0
            if resume:
                total += done
            else:
                done = 0
            mode = 'ab' if resume else 'wb'
            with open(part, mode) as f, resp:
                while True:
                    if cancel_evt is not None and cancel_evt.is_set():
                        raise AsrError('已手动取消')
                    chunk = resp.read(1 << 17)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        try:
                            progress_cb(done, total)
                        except Exception:  # noqa: BLE001 回调失败不影响下载
                            pass
            if os.path.getsize(part) < MODEL_MIN_BYTES:
                # 不删残件: 各源文件内容一致, 换下一个源仍可从断点续传。
                raise RuntimeError('模型下载不完整(%d 字节)'
                                   % os.path.getsize(part))
            try:
                _check_ggml(part)
            except AsrError:
                # 内容校验不过 → 丢弃残件换下一个源, 而不是中止全部源。
                try:
                    os.remove(part)
                except OSError:
                    pass
                raise RuntimeError('模型内容校验不通过(残件已删除)')
            os.replace(part, dst)
            _log('识别模型下载完成: %s (%.1fMB)'
                 % (dst, os.path.getsize(dst) / 1048576.0))
            return dst
        except AsrError:
            raise
        except Exception as e:  # noqa: BLE001 换下一个源重试
            last_err = '%s: %s' % (e.__class__.__name__, str(e)[:200])
            _log('模型下载源失败(%s), 换下一个源: %s'
                 % (url.split('/')[2] if '://' in url else url, last_err),
                 level='warning')
            continue
    raise AsrError('识别模型下载失败(%s)。请检查网络后重试' % last_err)


def _part_resumable(path: str) -> bool:
    """残件头部魔数是否合法(与 _check_ggml 同一套判据), 决定能否续传。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(4)
    except OSError:
        return False
    return head in (b'ggml', b'ggmf', b'GGUF') \
        or head[::-1] in (b'ggml', b'ggmf')


def _check_ggml(path: str) -> None:
    """ggml 系模型魔数校验。

    注意字节序: ggml/ggmf 魔数以小端 uint32 写盘, 文件头 4 字节是
    b'lmgg' / b'fmgg'(reverse 后为 'ggml'/'ggmf'); 新容器为 ASCII b'GGUF'。
    """
    try:
        with open(path, 'rb') as f:
            head = f.read(4)
    except OSError as e:
        raise AsrError('模型文件读取失败: %s' % e)
    magic = head[:4]
    if magic not in (b'ggml', b'ggmf', b'GGUF') \
            and magic[::-1] not in (b'ggml', b'ggmf'):
        raise AsrError('模型文件校验不通过(内容异常), 请删除后重新下载')


# ── 音频预处理 ───────────────────────────────────────────────────
def extract_audio(ffmpeg: str, media: str, wav_out: str) -> None:
    """抽 16kHz 单声道 wav(whisper.cpp 标准输入; 音频流解码很快, 不挂进度管道)。"""
    if not os.path.isfile(media):
        raise AsrError('文件不存在或已被移动: %s' % os.path.basename(media))
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-i', media, '-vn', '-ac', '1', '-ar', '16000',
            '-c:a', 'pcm_s16le', wav_out]
    try:
        proc = _popens(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        _, err = proc.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        _log('音频提取超时(600s): %s' % os.path.basename(media), level='error')
        raise AsrError('音频提取超时: %s' % os.path.basename(media))
    except OSError as e:
        _log('无法启动音频提取: %s' % e, level='error')
        raise AsrError('无法启动音频提取: %s' % e)
    if proc.returncode != 0 or not os.path.isfile(wav_out) \
            or os.path.getsize(wav_out) < 1024:
        tail = (err or b'').decode('utf-8', 'ignore').strip().splitlines()
        _log('音频提取失败(ffmpeg 退出码 %d): %s'
             % (proc.returncode, (tail or ['无错误输出'])[-1][:200]), level='error')
        raise AsrError('音频提取失败(ffmpeg 退出码 %d): %s'
                       % (proc.returncode, (tail or ['无错误输出'])[-1][:200]))


# ── 转写 ─────────────────────────────────────────────────────────
def build_cmd(cli: str, model: str, wav: str, out_base: str,
              language: str = 'zh') -> list:
    lang = language if language in LANGS else 'zh'
    return [cli, '-m', model, '-f', wav,
            '--language', lang,
            '--output-file', out_base,
            '--output-srt', '--output-txt',
            '--print-progress']


def transcribe(cli: str, model: str, wav: str, out_base: str,
               language: str = 'zh', progress_cb=None, cancel_evt=None,
               set_proc=None) -> dict:
    """同步转写: 解析 stderr 进度回调, 返回 {'srt','txt'} 产物路径。

    set_proc(proc): 调用方挂进程句柄(取消时杀树); progress_cb(pct 0~100)。
    """
    args = build_cmd(cli, model, wav, out_base, language)
    _log('开始转写: lang=%s, wav=%.1fMB, cli=%s'
         % (language, os.path.getsize(wav) / 1048576.0 if os.path.isfile(wav) else 0.0,
            os.path.basename(cli)))
    proc = _popens(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if set_proc:
        set_proc(proc)
    if cancel_evt is not None and cancel_evt.is_set():
        kill_tree(proc)
        raise AsrError('已手动取消')
    last_pct = -1
    last_out = time.time()
    err_tail = ''
    for raw in iter(proc.stderr.readline, b''):
        if cancel_evt is not None and cancel_evt.is_set():
            kill_tree(proc)
            raise AsrError('已手动取消')
        last_out = time.time()
        line = raw.decode('utf-8', 'ignore').strip()
        if line:
            err_tail = line
        m = _PROGRESS_RE.search(line)
        if m and progress_cb:
            try:
                pct = min(100.0, max(0.0, float(m.group(1))))
            except ValueError:
                continue
            if pct >= last_pct + 1.0:
                last_pct = pct
                progress_cb(pct)
        else:
            # 非进度行也可能间隔很久(长音频分段间隙) —— 停滞兜底放这里轮询
            if time.time() - last_out > WHISPER_STALL_S:
                kill_tree(proc)
                raise AsrError('识别长时间无响应, 已中止(音频可能损坏或过长)')
    rc = proc.wait()
    if cancel_evt is not None and cancel_evt.is_set():
        raise AsrError('已手动取消')
    if rc != 0:
        raise AsrError('识别失败(退出码 %d): %s' % (rc, err_tail[:200]))
    srt, txt = out_base + '.srt', out_base + '.txt'
    if not os.path.isfile(srt):
        raise AsrError('识别完成但未产出字幕文件(音频里可能没有人声)')
    return {'srt': srt, 'txt': txt if os.path.isfile(txt) else ''}

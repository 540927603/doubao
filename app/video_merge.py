# -*- coding: utf-8 -*-
"""本地视频拼接引擎(2026-11-14) —— 纯客户端实现, 全程不经服务器。

能力:
- ffmpeg/ffprobe 路径解析: 安装目录 ffmpeg/ → _MEIPASS → DOUBAO_FFMPEG 覆盖 → PATH 兜底
- 参数探测: ffprobe JSON(width/height/fps/sar/codec/pix_fmt/音频/时长)
- 两档拼接:
  A. 无损 concat demuxer(-c copy): 所有片段编码参数完全一致时秒级拼完, 零画质损失
  B. 转码对齐 concat filter: 多输入 filter_complex, 逐段 scale/pad/fps/format 统一后
     concat; 目标分辨率/fps 取"出现次数最多"(并列取第一个), 缺音频的段自动补静音轨
- 增强档(一键成片): 两 pass 流水线 —— 先逐段标准化, 再 xfade 转场链 + 随机调色滤镜
  + 字幕烧录 + 片头标题 + BGM 混音; 配方随机生成后落库, 可复现且 UI 可见
- 持久化: 与任务队列共用 data.db, 独立 merge_jobs 表; 客户端重启后 running → failed(中断)
- 进度: ffmpeg -progress pipe:1 解析 out_time_us, 按总时长折算百分比, 经 push_fn 推 UI
- 取消: Windows taskkill /T /F 杀进程树, POSIX terminate→kill; 残留 .part/清单即时清理
- 缩略图: ffmpeg 抽帧 360px JPEG, 缓存 data_dir/thumbs/<sha1(路径|mtime)>.jpg

线程模型(与 QueueManager 的调度器不同 —— 拼接是本地 CPU 任务):
- 同一时间只允许 1 个拼接作业在跑(开始新作业前先查, UI 与引擎双重拦截)
- 作业线程: 探测 → 计划 → 起 ffmpeg → 读进度管道 → 收尾(改名/落库/推送)
"""
import base64
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time

from . import paths

STATES = ('running', 'done', 'failed', 'canceled')
# 探测/校验层接受的容器扩展名(超集 —— 最终以 ffprobe 能否解出视频流为准)
VIDEO_EXTS = ('.mp4', '.mov', '.webm', '.mkv', '.avi', '.m4v', '.ts', '.flv')

MAX_FILES = 50                    # 单次拼接段数上限
MAX_SINGLE_GB = 4                 # 单文件大小上限(防误选整部电影把磁盘怼满)

# 与任务队列同库不同表, 解耦 schema(队列 _migrate 不碰本表)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS merge_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',    -- 展示名(默认=输出文件名去扩展名)
    files       TEXT NOT NULL DEFAULT '[]',  -- JSON [{path,name,size}]
    mode        TEXT NOT NULL DEFAULT 'auto',-- auto | copy | transcode
    plan        TEXT NOT NULL DEFAULT '',    -- JSON 探测+计划详情(UI 失败原因定位用)
    status      TEXT NOT NULL DEFAULT 'running',
    progress    REAL NOT NULL DEFAULT 0,     -- 0~100
    stage       TEXT NOT NULL DEFAULT '',    -- 人话进度("转码对齐中 · 目标 1080x1920")
    total_dur   REAL NOT NULL DEFAULT 0,     -- 各段时长之和(秒)
    out_file    TEXT NOT NULL DEFAULT '',
    out_size    INTEGER NOT NULL DEFAULT 0,
    out_dur     REAL NOT NULL DEFAULT 0,
    error       TEXT NOT NULL DEFAULT '',
    enhance     TEXT NOT NULL DEFAULT '',    -- 一键成片原始参数 JSON(空=普通拼接)
    recipe      TEXT NOT NULL DEFAULT '',    -- 一键成片配方摘要 JSON(UI 展示用)
    created_at  INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_merge_jobs_status ON merge_jobs(status, id);
"""

# 老版本 data.db 已建过 merge_jobs 表时补列(CREATE IF NOT EXISTS 不会加新列)
_MIGRATE_COLS = {'enhance': "TEXT NOT NULL DEFAULT ''",
                 'recipe': "TEXT NOT NULL DEFAULT ''"}


class MergeError(Exception):
    """可读的拼接失败(直接回给 UI 的 msg)。"""


class _Canceled(Exception):
    """内部信号: pass1 逐段循环里检测到取消, 由 _run 统一走 canceled 终态。"""


def _now() -> int:
    return int(time.time())


def _readable_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ''
    if n >= 1073741824:
        return '%.2f GB' % (n / 1073741824.0)
    if n >= 1048576:
        return '%.1f MB' % (n / 1048576.0)
    return '%.0f KB' % (n / 1024.0)


# ── ffmpeg/ffprobe 定位 ──────────────────────────────────────────
def _app_root() -> str:
    """安装目录(打包版=exe 所在目录; 裸跑=client-src 根)。"""
    if getattr(sys_frozen(), 'frozen', False):
        return os.path.dirname(os.path.abspath(sys_executable()))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sys_frozen():
    import sys
    return sys


def sys_executable() -> str:
    import sys
    return sys.executable


def _bundled_candidates(tool: str) -> list:
    """内置 ffmpeg 的候选绝对路径(与 chromium.py 的 _MEIPASS 双落位口径一致)。"""
    names = {'ffmpeg': ('ffmpeg.exe', 'ffmpeg'),
             'ffprobe': ('ffprobe.exe', 'ffprobe')}[tool]
    out = []
    # 1) 环境变量显式覆盖(指向 exe 或其所在目录均可; 排障/多版本测试用)
    override = os.environ.get('DOUBAO_FFMPEG', '').strip()
    if override:
        if os.path.isfile(override):
            out.append(override)
        else:
            out.append(os.path.join(override, names[0]))
            out.append(os.path.join(override, names[1]))
    # 2) 安装目录 ffmpeg/(setup.iss 通配 [Files] 已随包释放)
    root = _app_root()
    out.append(os.path.join(root, 'ffmpeg', names[0]))
    out.append(os.path.join(root, 'ffmpeg', names[1]))
    # 3) PyInstaller onedir 兜底(_MEIPASS)
    if getattr(sys_frozen(), 'frozen', False):
        base = getattr(sys_frozen(), '_MEIPASS', '')
        if base:
            out.append(os.path.join(base, 'ffmpeg', names[0]))
            out.append(os.path.join(base, 'ffmpeg', names[1]))
    return out


def _locate(tool: str) -> str:
    for p in _bundled_candidates(tool):
        if p and os.path.isfile(p):
            return p
    hit = shutil.which(tool)
    return hit or ''


def tools_ok() -> dict:
    """工具可用性诊断(UI 首次进入拼接页时校验一次)。"""
    ff, fp = _locate('ffmpeg'), _locate('ffprobe')
    ok = bool(ff) and bool(fp)
    return {'ffmpeg': ff, 'ffprobe': fp, 'ok': ok,
            'msg': '' if ok else '客户端未内置 ffmpeg 组件, 请更新到新版本后再使用拼接'}


def _ff_threads() -> int:
    """ffmpeg 单个转码任务可用线程数(2026-11-29 性能)。

    x264 默认吃满所有核, 与同时在跑的豆包浏览器任务抢 CPU → 界面卡。
    这里按核数留出余量: 4 核以上给一半, 少核机器给 1(别把机器拖死)。
    """
    try:
        n = os.cpu_count() or 2
    except Exception:  # noqa: BLE001
        n = 2
    return max(1, min(4, n // 2))


def _popens(args, **kw):
    """起 ffmpeg 进程: Windows 隐藏控制台窗口(打包为 windowed 程序, 弹黑框极难看)。

    注意: Popen 本身没有 timeout 形参 —— 需要超时的调用方用 communicate(timeout=)。
    """
    if sys.platform == 'win32':
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        kw.setdefault('creationflags', flags)
    return subprocess.Popen(args, **kw)


# ── ffprobe 探测 ─────────────────────────────────────────────────
def _parse_fps(v: str) -> float:
    """'30000/1001' → 29.97; 解析不出返回 0。"""
    try:
        if not v or v in ('0/0', 'N/A'):
            return 0.0
        if '/' in v:
            a, b = v.split('/', 1)
            return float(a) / float(b) if float(b) else 0.0
        return float(v)
    except Exception:  # noqa: BLE001
        return 0.0


def probe_one(ffprobe: str, path: str) -> dict:
    """单文件参数探测。解不出视频流的文件(损坏/伪 mp4)抛 MergeError。"""
    if not os.path.isfile(path):
        raise MergeError('文件不存在或已被移动: %s' % os.path.basename(path))
    size = os.path.getsize(path)
    if size > MAX_SINGLE_GB * 1073741824:
        raise MergeError('「%s」实测 %s, 超过单文件 %dGB 上限'
                         % (os.path.basename(path), _readable_size(size), MAX_SINGLE_GB))
    try:
        p = _popens([ffprobe, '-v', 'error', '-print_format', 'json',
                     '-show_format', '-show_streams', path],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:  # ffprobe 被杀软拦截/磁盘故障等
        raise MergeError('无法启动探测进程: %s' % e)
    # Popen 没有 timeout 形参 —— 超时放在 communicate(timeout=) 上, 超时先杀再排空管道
    try:
        out, err = p.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise MergeError('探测超时: %s' % os.path.basename(path))
    if p.returncode != 0:
        raise MergeError('无法解析(文件损坏或不是视频): %s %s'
                         % (os.path.basename(path), (err or b'').decode('utf-8', 'ignore')[:160].strip()))
    try:
        data = json.loads(out.decode('utf-8', 'ignore'))
    except Exception:  # noqa: BLE001
        raise MergeError('探测输出异常: %s' % os.path.basename(path))
    v = a = None
    for st in data.get('streams') or []:
        if st.get('codec_type') == 'video' and v is None:
            v = st
        elif st.get('codec_type') == 'audio' and a is None:
            a = st
    if not v:
        raise MergeError('没有视频轨(可能是损坏的伪视频): %s' % os.path.basename(path))
    dur = 0.0
    try:
        dur = float((v.get('duration') or data.get('format', {}).get('duration') or 0))
    except (TypeError, ValueError):
        dur = 0.0
    # duration 取不到时按 nb_frames/r_frame_rate 兜底(部分 webm/flv 无 duration 字段)
    if dur <= 0:
        try:
            n, r = int(v.get('nb_frames') or 0), _parse_fps(v.get('r_frame_rate', ''))
            dur = n / r if (n and r) else 0.0
        except Exception:  # noqa: BLE001
            dur = 0.0
    if dur <= 0:
        raise MergeError('读不到时长(文件不完整): %s' % os.path.basename(path))
    w, h = int(v.get('width') or 0), int(v.get('height') or 0)
    if not w or not h:
        raise MergeError('读不到分辨率: %s' % os.path.basename(path))
    return {
        'path': path, 'name': os.path.basename(path), 'size': size, 'dur': round(dur, 3),
        'w': w, 'h': h, 'fps': round(_parse_fps(v.get('r_frame_rate', '')), 3),
        'sar': str(v.get('sample_aspect_ratio') or '0:1'),
        'pix_fmt': str(v.get('pix_fmt') or ''),
        'vcodec': str(v.get('codec_name') or ''),
        'has_audio': bool(a),
        'acodec': str(a.get('codec_name') or '') if a else '',
        'sample_rate': int(a.get('sample_rate') or 0) if a else 0,
        'channels': int(a.get('channels') or 0) if a else 0,
    }


def _same_param(a: dict, b: dict) -> bool:
    """两段参数是否满足无损直拼(编码器/分辨率/fps/SAR/像素格式/音频全一致)。"""
    return (a['vcodec'] == b['vcodec'] and a['w'] == b['w'] and a['h'] == b['h']
            and abs(a['fps'] - b['fps']) <= 0.02 and a['sar'] == b['sar']
            and a['pix_fmt'] == b['pix_fmt']
            and a['has_audio'] == b['has_audio']
            and (not a['has_audio'] or (a['acodec'] == b['acodec']
                                        and a['sample_rate'] == b['sample_rate']
                                        and a['channels'] == b['channels'])))


def plan_merge(probes: list, mode: str) -> dict:
    """决定走哪一档: copy(无损) / transcode(转码对齐)。

    auto: 参数全一致 → copy; 否则 → transcode
    copy: 参数不一致直接抛错(带差异明细, 用户改选"自动对齐"或换片段)
    transcode: 无条件对齐(目标 = 出现次数最多的分辨率/fps, 并列取第一个)
    """
    first = probes[0]
    mismatch = [p['name'] for p in probes[1:] if not _same_param(first, p)]
    copy_ok = not mismatch
    if mode == 'copy':
        if not copy_ok:
            names = ', '.join(mismatch[:5]) + ('…' if len(mismatch) > 5 else '')
            raise MergeError('以下片段与第一段参数不一致, 无法无损拼接: %s。'
                             '可改用「自动转码对齐」后重试' % names)
        return {'kind': 'copy', 'copy_ok': True, 'target': None}
    if mode == 'auto' and copy_ok:
        return {'kind': 'copy', 'copy_ok': True, 'target': None}
    # 统计众数(分辨率/fps): 并列时保持第一段优先(Counter.most_common 保插入序)
    res_cnt, fps_cnt = {}, {}
    for p in probes:
        rk = (p['w'], p['h'])
        fk = round(p['fps'], 2)
        res_cnt[rk] = res_cnt.get(rk, 0) + 1
        fps_cnt[fk] = fps_cnt.get(fk, 0) + 1
    tw, th = max(res_cnt, key=res_cnt.get)
    tfps = max(fps_cnt, key=fps_cnt.get) or 30.0
    return {'kind': 'transcode', 'copy_ok': copy_ok,
            'target': {'w': tw, 'h': th, 'fps': tfps}}


# ── ffmpeg 命令构造 ──────────────────────────────────────────────
def _concat_list_file(tmp_dir: str, probes: list) -> str:
    """concat demuxer 清单: 路径用单引号包裹(' 翻倍转义), 绝对路径需 -safe 0。"""
    fp = os.path.join(tmp_dir, 'concat_list.txt')
    lines = ["ffconcat version 1.0"]
    for p in probes:
        lines.append("file '%s'" % str(p['path']).replace("'", "'\\''"))
    with open(fp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return fp


def build_copy_cmd(ffmpeg: str, list_file: str, out_file: str) -> list:
    # -f mp4: 中间产物是 *.mp4.part, ffmpeg 猜不出封装格式必须显式指定
    return [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1',
            '-f', 'concat', '-safe', '0', '-i', list_file,
            '-c', 'copy', '-movflags', '+faststart', '-f', 'mp4', out_file]


def build_transcode_cmd(ffmpeg: str, probes: list, target: dict, out_file: str) -> list:
    """多输入 filter_complex: 逐段 scale/pad/fps/format 统一 → concat。

    - 目标分辨率不足的段等比缩放后居中加黑边(pad), 不拉伸变形
    - 缺音频的段用 aevalsrc 补一条静音轨(时长=该段视频时长), 有音频的段
      aresample+apad+atrim 锁到视频时长, 防止 concat 因音视频不等长错位
    """
    w, h, fps = target['w'], target['h'], target['fps']
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-threads', str(_ff_threads()), '-filter_threads', '1',
            '-progress', 'pipe:1']
    for p in probes:
        args += ['-i', p['path']]
    chains = []
    labels = []
    for i, p in enumerate(probes):
        dur = max(p['dur'], 0.2)
        chains.append(
            '[%d:v]scale=%d:%d:force_original_aspect_ratio=decrease,'
            'pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%.2f,format=yuv420p[v%d]'
            % (i, w, h, w, h, fps, i))
        if p['has_audio']:
            chains.append(
                '[%d:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                'apad=whole_dur=%.3f,atrim=0:%.3f[a%d]' % (i, dur, dur, i))
        else:
            chains.append(
                'aevalsrc=0:c=stereo:s=44100:d=%.3f[a%d]' % (dur, i))
        labels.append('[v%d][a%d]' % (i, i))
    chains.append('%sconcat=n=%d:v=1:a=1[v][a]' % (''.join(labels), len(probes)))
    args += ['-filter_complex', ';'.join(chains),
             '-map', '[v]', '-map', '[a]',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
             '-c:a', 'aac', '-b:a', '160k',
             '-movflags', '+faststart', '-max_muxing_queue_size', '2048',
             '-f', 'mp4',          # 同 copy 档: .part 后缀猜不出封装, 显式指定
             out_file]
    return args


# ── 增强档(一键成片, 2026-11-14): 转场/滤镜/字幕/BGM/输出规格 ────────────────
# 两 pass 流水线:
#   pass1 逐段标准化(scale/pad/fps/音轨对齐, 每段一进程) —— xfade 要求全部输入
#         同分辨率/同帧率/同像素格式/同音频规格, 先统一后 pass2 才能串接
#   pass2 xfade 转场链 + 全局调色滤镜 + 字幕烧录 + 片头标题 + BGM 混音, 一条命令
# filter_complex 走 -filter_complex_script 文件: 50 段的转场链文本可能超 Windows
# 32K 命令行上限; pass2 工作目录切到 tmp —— 字幕/标题文本全用临时目录内的裸文件名,
# filter 转义问题压缩到只剩 fontfile 一处(绝对路径, 冒号需转义)。

SUB_EXTS = ('.srt', '.ass', '.ssa')
AUDIO_EXTS = ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg')

# 转场池: 全部是 ffmpeg xfade 内置转场名, 视觉幅度都在安全区
TRANSITIONS = ('fade', 'dissolve', 'wipeleft', 'wiperight', 'slideup', 'slidedown',
               'circleopen', 'circleclose', 'radial', 'pixelize',
               'smoothleft', 'smoothright', 'smoothup', 'smoothdown', 'distance')
TRANSITION_CN = {'fade': '淡入淡出', 'dissolve': '溶解', 'wipeleft': '左擦除',
                 'wiperight': '右擦除', 'slideup': '上滑', 'slidedown': '下滑',
                 'circleopen': '圆形展开', 'circleclose': '圆形收拢', 'radial': '径向',
                 'pixelize': '像素化', 'smoothleft': '平滑左', 'smoothright': '平滑右',
                 'smoothup': '平滑上', 'smoothdown': '平滑下', 'distance': '位移'}
# 调色滤镜池: 参数全部压在"轻微"档 —— 一键成片是增强不是毁片, 不做重度风格化
FILTER_POOL = (
    'eq=brightness=0.03:contrast=1.06:saturation=1.12',   # 通透: 微亮+微饱和
    'eq=brightness=-0.02:contrast=1.08:saturation=0.92',  # 沉稳: 微暗+低饱和
    'hue=h=6:s=1.05',                                     # 微暖
    'hue=h=-8:s=1.03',                                    # 微冷
    'vignette=PI/5',                                      # 暗角
    'unsharp=5:5:0.6',                                    # 轻锐化
    'curves=preset=increase_contrast',                    # 提对比
    'curves=preset=vintage',                              # 复古
)
FILTER_NAMES = ('通透', '沉稳', '微暖', '微冷', '暗角', '锐化', '提对比', '复古')
# 档位规格(2026-11-24 对标竞品 720p/1080p/2K/4K): 横屏基准, 竖屏素材由
# resolve_target 自动对调宽高。任务队列清晰度档位共用这套尺寸表。
SPECS = {'720p': (1280, 720), '1080p': (1920, 1080),
         '2k': (2560, 1440), '4k': (3840, 2160)}


def resolve_target(base: dict, spec: str, probes: list) -> dict:
    """输出规格解析: auto=众数; 720p/1080p/2k/4k 按众数横竖屏取向套对应分辨率。"""
    spec = str(spec or 'auto').lower()
    if spec not in SPECS:
        return dict(base)
    w, h = SPECS[spec]
    # 竖屏素材多数(h>w)时套竖屏规格, 不强行横屏
    if base['h'] > base['w']:
        w, h = h, w
    return {'w': w, 'h': h, 'fps': base.get('fps') or 30.0}


# ── 任务产物清晰度超分(2026-11-24): 豆包原生出片最高 720p/1080p, 用户选更高
# 档位时成品落盘后本地 lanczos 超分到目标尺寸(兜底闭环, 不依赖豆包原生档位)。
# 复用安装器内置 ffmpeg, 不引第三方依赖; 失败只降级保留原片, 绝不毙单。
def upscale_file(src: str, tier: str, progress_fn=None) -> dict:
    """把 src 超分/缩放对齐到 tier 档位, 原地替换(经 .part 原子改名)。

    返回 {'ok': bool, 'upscaled': bool, 'path': str, 'msg': str}:
    - upscaled=False + ok=True: 源片已不小于目标档位, 无需处理(不缩水降画质)
    - progress_fn(pct: float 0~100) 可选
    """
    ff = _locate('ffmpeg')
    fp = _locate('ffprobe')
    if not ff or not fp:
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': tools_ok()['msg']}
    if not os.path.isfile(src):
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': '文件不存在'}
    tier = str(tier or '').lower()
    if tier not in SPECS:
        return {'ok': True, 'upscaled': False, 'path': src, 'msg': ''}
    try:
        probe = probe_one(fp, src)
    except MergeError as e:
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': str(e)}
    tw, th = SPECS[tier]
    if probe['h'] > probe['w']:        # 竖屏: 套竖屏规格
        tw, th = th, tw
    if probe['w'] >= tw and probe['h'] >= th:
        return {'ok': True, 'upscaled': False, 'path': src,
                'msg': '源片 %dx%d 已达 %s 档, 无需超分' % (probe['w'], probe['h'], tier)}
    return _run_scale(src, probe, tw, th, progress_fn)


def upscale_file_short_side(src: str, short: int = 1080, progress_fn=None) -> dict:
    """按**短边**等比超分到 short(默认 1080), 原地替换(经 .part 原子改名)。

    与 upscale_file 的区别: 目标尺寸按源片比例算, 不套固定分辨率盒 ——
    16:9 → 1920×1080, 9:16 → 1080×1920, 4:3 → 1440×1080, 1:1 → 1080×1080。
    (Agnes 出片有 6 种画幅, 套固定 1920×1080 会把 4:3/1:1 拉变形。)
    源片短边已 ≥ short 时不动(不缩水降画质)。

    返回同 upscale_file: {'ok','upscaled','path','msg'}。
    """
    short = max(2, int(short or 1080))
    ff = _locate('ffmpeg')
    fp = _locate('ffprobe')
    if not ff or not fp:
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': tools_ok()['msg']}
    if not os.path.isfile(src):
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': '文件不存在'}
    try:
        probe = probe_one(fp, src)
    except MergeError as e:
        return {'ok': False, 'upscaled': False, 'path': src, 'msg': str(e)}
    w, h = int(probe['w']), int(probe['h'])
    if min(w, h) >= short:
        return {'ok': True, 'upscaled': False, 'path': src,
                'msg': '源片 %dx%d 短边已达 %d, 无需超分' % (w, h, short)}
    # 等比放大到短边 short, 宽高取偶数(编码器要求)
    f = float(short) / float(min(w, h))
    tw = max(2, int(round(w * f / 2)) * 2)
    th = max(2, int(round(h * f / 2)) * 2)
    return _run_scale(src, probe, tw, th, progress_fn)


def _run_scale(src: str, probe: dict, tw: int, th: int, progress_fn=None) -> dict:
    """ffmpeg lanczos 缩放到 tw×th, 原地替换 src(经 .part 原子改名)。

    尺寸由调用方给(等比算好的), 这里只管转码 —— 失败降级保留原片, 绝不毙单。
    """
    ff = _locate('ffmpeg')
    part = src + '.up.part'
    fps = probe['fps'] or 30.0
    # lanczos 高质量缩放 + x264 crf18 veryfast(4K 转码 CPU 重, 不用慢档拖死机器)
    # 2026-11-29 性能: 限制 ffmpeg 线程数 —— 不加限制时 x264 默认吃满所有核,
    # 与同时在跑的豆包浏览器任务抢 CPU, 客户反馈"同时发起视频就卡"。
    # 给每个转码留出余量, 其余核留给浏览器与界面。
    args = [ff, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-threads', str(_ff_threads()), '-filter_threads', '1',
            '-progress', 'pipe:1', '-i', src,
            '-vf', 'scale=%d:%d:flags=lanczos,setsar=1,fps=%.2f,format=yuv420p' % (tw, th, fps),
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
            '-c:a', 'aac', '-b:a', '160k',
            '-movflags', '+faststart', '-f', 'mp4', part]
    proc = None
    try:
        proc = _popens(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        last = -1.0
        for raw in iter(proc.stdout.readline, b''):
            line = raw.decode('utf-8', 'ignore').strip()
            if '=' not in line:
                continue
            k, _, v = line.partition('=')
            if k not in ('out_time_us', 'out_time_ms'):
                continue
            try:
                cur = float(v) / 1e6
            except ValueError:
                continue
            if progress_fn and probe['dur'] > 0:
                pct = round(min(99.0, 100.0 * cur / probe['dur']), 1)
                if pct >= last + 1.0:
                    last = pct
                    progress_fn(pct)
        tail = (proc.stderr.read() or b'').decode('utf-8', 'ignore')[-400:]
        rc = proc.wait()
        if rc != 0 or not os.path.isfile(part) or os.path.getsize(part) == 0:
            try:
                os.remove(part)
            except OSError:
                pass
            return {'ok': False, 'upscaled': False, 'path': src,
                    'msg': 'ffmpeg 退出码 %d: %s' % (rc, tail.strip()[-200:] or '无输出')}
        os.replace(part, src)
        return {'ok': True, 'upscaled': True, 'path': src,
                'msg': '%dx%d → %dx%d' % (probe['w'], probe['h'], tw, th)}
    except Exception as e:  # noqa: BLE001 超分是增强兜底, 任何异常都不毙单
        if proc:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
        return {'ok': False, 'upscaled': False, 'path': src,
                'msg': '%s: %s' % (e.__class__.__name__, e)}


# 滤镜能力探测缓存: ffmpeg 路径 → {'drawtext': bool, 'subtitles': bool}
# 第三方静态构建配置不一(gyan essentials 全有, johnvansickle 部分无 drawtext),
# 缺滤镜时对应能力降级跳过并记日志, 拼接主流程不受影响 —— 不把用户卡死在黑屏报错上。
_CAPS_CACHE = {}


def ffmpeg_caps(ffmpeg: str) -> dict:
    """ffmpeg 滤镜能力探测(片头标题 drawtext / 字幕烧录 subtitles), 进程内缓存。"""
    if not ffmpeg:
        return {'drawtext': False, 'subtitles': False}
    hit = _CAPS_CACHE.get(ffmpeg)
    if hit is not None:
        return hit
    caps = {'drawtext': False, 'subtitles': False}
    try:
        p = _popens([ffmpeg, '-hide_banner', '-filters'],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        out, _ = p.communicate(timeout=15)
        text = out.decode('utf-8', 'ignore')
        caps['drawtext'] = ' drawtext ' in text
        caps['subtitles'] = ' subtitles ' in text
    except Exception:  # noqa: BLE001 探测失败按不支持处理(降级安全)
        pass
    _CAPS_CACHE[ffmpeg] = caps
    return caps


def _validate_media(path: str, exts, label: str, max_mb: int) -> str:
    """增强档附加素材(字幕/BGM)校验: 存在/扩展名/大小上限。空串=未提供。"""
    p = str(path or '').strip()
    if not p:
        return ''
    if not os.path.isfile(p):
        raise MergeError('%s不存在或已被移动: %s' % (label, os.path.basename(p)))
    if os.path.splitext(p)[1].lower() not in exts:
        raise MergeError('%s格式不支持「%s」, 仅支持 %s'
                         % (label, os.path.basename(p),
                            ' / '.join(e.lstrip('.').upper() for e in exts)))
    size = os.path.getsize(p)
    if size > max_mb * 1048576:
        raise MergeError('%s实测 %s, 超过 %dMB 上限'
                         % (label, _readable_size(size), max_mb))
    return p


def pick_recipe(enhance: dict) -> dict:
    """生成增强配方(随机池 + 用户显式覆盖混合)。

    enhance: {'random': bool, 'transition': 'random'|name|'', 'filters': 'random'|name|'',
              'spec': 'auto'|'720p'|'1080p'|'2k'|'4k', 'title': bool}
    返回 recipe dict 落库 —— 随机结果固化, 同一作业可复现/可展示。
    """
    rnd = bool(enhance.get('random'))
    trans = str(enhance.get('transition') or '').strip()
    filt = str(enhance.get('filters') or '').strip()
    if rnd:
        picks = random.sample(range(len(FILTER_POOL)), random.choice((1, 2)))
        recipe = {'transition': random.choice(TRANSITIONS), 'filters': [FILTER_POOL[i] for i in picks],
                  'filter_names': [FILTER_NAMES[i] for i in picks]}
    else:
        # 'none' = 用户显式选择"不加滤镜"; 其余未知名一律报错(不静默吞)
        if trans and trans != 'random' and trans not in TRANSITIONS:
            raise MergeError('未知转场类型: %s' % trans)
        if filt and filt not in ('random', 'none') and filt not in FILTER_NAMES:
            raise MergeError('未知滤镜: %s' % filt)
        recipe = {'transition': random.choice(TRANSITIONS) if trans == 'random' else trans,
                  'filters': [], 'filter_names': []}
        if filt == 'random':
            i = random.randrange(len(FILTER_POOL))
            recipe['filters'] = [FILTER_POOL[i]]
            recipe['filter_names'] = [FILTER_NAMES[i]]
        elif filt and filt != 'none':
            i = FILTER_NAMES.index(filt)
            recipe['filters'] = [FILTER_POOL[i]]
            recipe['filter_names'] = [filt]
    recipe['title'] = bool(enhance.get('title', True))
    recipe['spec'] = str(enhance.get('spec') or 'auto').lower()
    if recipe['spec'] not in ('auto',) + tuple(SPECS):
        recipe['spec'] = 'auto'
    # 转场时长(秒): 默认 0.5s; 片段过短的场景由 start() 按最短片段再夹紧
    try:
        td = float(enhance.get('td') or 0.5)
    except (TypeError, ValueError):
        td = 0.5
    recipe['td'] = round(min(max(td, 0.2), 1.5), 2)
    if not recipe['transition']:
        recipe['td'] = 0.0     # 用户显式不加转场 → 退化为直拼 concat
    return recipe


def _pick_font() -> str:
    """片头标题字体: win 用系统微软雅黑/黑体; posix 用 fc-list 第一个可用字体。"""
    if sys.platform == 'win32':
        for c in (r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\msyhbd.ttc',
                  r'C:\Windows\Fonts\simhei.ttf', r'C:\Windows\Fonts\arial.ttf'):
            if os.path.isfile(c):
                return c
        return ''
    try:
        out = subprocess.run(['fc-list', '-f', '%{file}\n', ':'],
                             capture_output=True, text=True, timeout=10).stdout
        for ln in out.splitlines():
            ln = ln.strip()
            if ln and os.path.isfile(ln):
                return ln
    except Exception:  # noqa: BLE001 无 fc-list/无字体 → 标题跳过
        pass
    return ''


def build_normalize_cmd(ffmpeg: str, probe: dict, target: dict, out_file: str) -> list:
    """pass1: 单段标准化到目标规格(与转码档同款对齐口径, 输出中间 mp4)。

    缺音频段用 anullsrc 补静音轨; 有音频段 apad/atrim 锁到视频时长 ——
    pass2 的 acrossfade 要求两路输入音频规格一致且等长, 这里统一保证。
    """
    w, h, fps = target['w'], target['h'], target['fps']
    dur = max(probe['dur'], 0.2)
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-threads', str(_ff_threads()), '-filter_threads', '1',
            '-progress', 'pipe:1']
    if probe['has_audio']:
        args += ['-i', probe['path'],
                 '-af', 'aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,'
                        'apad=whole_dur=%.3f,atrim=0:%.3f' % (dur, dur),
                 '-map', '0:v:0', '-map', '0:a:0']
    else:
        args += ['-i', probe['path'], '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo',
                 '-map', '0:v:0', '-map', '1:a:0', '-shortest']
    args += ['-vf', 'scale=%d:%d:force_original_aspect_ratio=decrease,'
                    'pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%.2f,format=yuv420p'
                    % (w, h, w, h, fps),
             '-t', '%.3f' % dur,      # 硬锁输出时长: 视频/音频都必须等于探测时长
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
             '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '2',
             '-movflags', '+faststart', '-f', 'mp4', out_file]
    return args


def _esc_filter_path(p: str) -> str:
    """filter 选项值里的文件路径转义(仅 fontfile 一处需要): \ → / : → \:。"""
    return p.replace('\\', '/').replace(':', '\\:')


def build_enhance_cmd(ffmpeg: str, seg_files: list, durs: list, recipe: dict,
                      out_file: str, graph_file: str, subtitle: str = '',
                      title_text: str = '', bgm: str = '', font_file: str = '',
                      h: int = 720) -> list:
    """pass2: 标准化片段 → xfade 转场链(或 td=0 退化 concat) → 调色 → 字幕 → 标题 → BGM。

    返回 (args, 预期总时长秒)。graph 写入 graph_file(filter_complex_script),
    调用方须把 Popen 的 cwd 设为 graph_file 所在目录 —— 字幕/标题用裸文件名。
    """
    n = len(seg_files)
    td = float(recipe.get('td') or 0.0)
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1']
    for f in seg_files:
        args += ['-i', f]
    bgm_idx = -1
    if bgm:
        args += ['-stream_loop', '-1', '-i', bgm]
        bgm_idx = n
    chains = []
    if td > 0 and n > 1:
        # 首段直接引用输入流 [0:v]/[0:a] —— 写成任意标签会因"无上游"被当作
        # 流说明符解析, 报 Invalid stream specifier: v0
        vlabel, alabel = '[0:v]', '[0:a]'
        cum = durs[0]
        for i in range(1, n):
            off = max(cum - td, 0.0)
            chains.append('%s[%d:v]xfade=transition=%s:duration=%.2f:offset=%.3f[vx%d]'
                          % (vlabel, i, recipe['transition'], td, off, i))
            chains.append('%s[%d:a]acrossfade=d=%.2f[ax%d]' % (alabel, i, td, i))
            vlabel, alabel = '[vx%d]' % i, '[ax%d]' % i
            cum = off + durs[i]
        total = cum
    else:
        labels = []
        for i in range(n):
            labels += ['[%d:v]' % i, '[%d:a]' % i]
        chains.append('%sconcat=n=%d:v=1:a=1' % (''.join(labels), n))
        vlabel, alabel = '[c0]', '[c1]'
        total = sum(durs)
    # 全局滤镜链: 调色 → 字幕烧录 → 片头标题(顺序固定: 字幕/标题必须压在调色结果之上)
    vsteps = [vlabel]
    vsteps += [f for f in (recipe.get('filters') or [])]
    if subtitle:
        # force_style 的 ASS 样式串里本身就有逗号, 必须整值加引号,
        # 否则 graph 解析器把 ",Outline=1" 当成下一个滤镜报 No option name
        vsteps.append('subtitles=%s:force_style=%s'
                      % (os.path.basename(subtitle),
                         "'Fontsize=%d,Outline=1,Shadow=0'" % max(18, round(h / 24))))
    if title_text and font_file:
        vsteps.append(
            "drawtext=fontfile='%s':textfile=title.txt:fontsize=%d:fontcolor=white:"
            "borderw=2:bordercolor=black@0.6:x=(w-text_w)/2:y=(h*0.40-text_h/2):"
            "alpha='if(lt(t,0.6),0,if(lt(t,1.2),(t-0.6)/0.6,if(lt(t,3.2),1,max(0,(3.8-t)/0.6))))'"
            % (_esc_filter_path(font_file), max(24, round(h / 12))))
    vsteps.append('format=yuv420p')
    # 拼链: 标签后第一个滤镜不加逗号("[vx]eq=..." 合法, "[vx],eq=..." 会解析出空匿名
    # 滤镜直接报 No such filter: '' —— ffmpeg 在全局选项阶段就做语法级解析, 必须拼对)
    chains.append(vsteps[0] + vsteps[1] + ''.join(',' + s for s in vsteps[2:]) + '[vfin]')
    if bgm_idx >= 0:
        chains.append('[%d:a]atrim=0:%.3f,volume=0.32,afade=t=out:st=%.3f:d=2[bg]'
                      % (bgm_idx, total, max(total - 2, 0)))
        chains.append('%s[bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]'
                      % alabel)
    else:
        chains.append('%sanull[aout]' % alabel)
    with open(graph_file, 'w', encoding='utf-8') as f:
        f.write(';\n'.join(chains) + '\n')
    args += ['-filter_complex_script', os.path.basename(graph_file),
             '-map', '[vfin]', '-map', '[aout]',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
             '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '2',
             '-movflags', '+faststart', '-max_muxing_queue_size', '2048',
             '-f', 'mp4', out_file]
    return args, round(total, 3)


def _recipe_view(plan: dict) -> dict:
    """配方摘要(UI 列表/推送展示用, 不带滤镜原始串)。"""
    recipe = (plan or {}).get('recipe') or {}
    if (plan or {}).get('kind') != 'enhance':
        return {}
    return {'transition': TRANSITION_CN.get(recipe.get('transition') or '', recipe.get('transition') or ''),
            'filters': recipe.get('filter_names') or [],
            'title': bool(recipe.get('title')),
            'subtitle': bool((plan or {}).get('subtitle')),
            'bgm': os.path.basename((plan or {}).get('bgm') or ''),
            'spec': recipe.get('spec') or 'auto'}


# ── 作业管理器 ───────────────────────────────────────────────────
class MergeManager:
    def __init__(self, db_file: str, log_fn=None, push_fn=None):
        self.db_file = db_file
        self._log = log_fn or (lambda msg: print('[merge] %s' % msg, flush=True))
        self._push = push_fn or (lambda event, payload: None)  # fn(event, payload) → UI
        self._lock = threading.RLock()
        self._gate = threading.Lock()      # start 串行闸: 探测耗时数秒, 防双击/双开把
                                           # 单并发闸从"检查"到"置位"的空窗钻过去
        self._proc = None                  # 当前 ffmpeg 进程(取消/杀树用)
        self._cancel_evt = threading.Event()
        self._active_id = 0                # 进行中的作业 id(单并发闸)
        os.makedirs(os.path.dirname(db_file) or '.', exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)
        self._migrate_cols()
        self._recover()

    # ── 数据库 ──
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _migrate_cols(self) -> None:
        """老库补列(enhance/recipe): PRAGMA 对账, 缺哪列 ALTER 哪列。"""
        try:
            with self._conn() as c:
                have = {r[1] for r in c.execute('PRAGMA table_info(merge_jobs)').fetchall()}
                for name, ddl in _MIGRATE_COLS.items():
                    if name not in have:
                        c.execute('ALTER TABLE merge_jobs ADD COLUMN %s %s' % (name, ddl))
                        self._log('merge_jobs 补列: %s' % name)
        except Exception as e:  # noqa: BLE001 迁移失败不挡主流程(新库不受影响)
            self._log('merge_jobs 列迁移失败: %s' % e)

    def _row_to_job(self, r) -> dict:
        d = dict(r)
        try:
            d['files'] = json.loads(d.get('files') or '[]')
        except Exception:  # noqa: BLE001
            d['files'] = []
        try:
            d['plan'] = json.loads(d.get('plan') or '{}') if d.get('plan') else {}
        except Exception:  # noqa: BLE001
            d['plan'] = {}
        try:
            d['recipe'] = json.loads(d.get('recipe') or '{}') if d.get('recipe') else {}
        except Exception:  # noqa: BLE001
            d['recipe'] = {}
        return d

    def _recover(self) -> None:
        """崩溃恢复: 上次进程没跑完的作业标记失败 + 清残留 .part。"""
        try:
            with self._conn() as c:
                n = c.execute("UPDATE merge_jobs SET status='failed', "
                              "error='客户端中途退出, 拼接已中断, 请重新拼接', "
                              "finished_at=? WHERE status='running'",
                              (_now(),)).rowcount
            if n:
                self._log('恢复: %d 个未完成作业标记为中断' % n)
        except Exception as e:  # noqa: BLE001
            self._log('恢复失败: %s' % e)
        try:
            d = paths.downloads_dir()
            for fn in os.listdir(d):
                if fn.endswith('.part'):
                    os.remove(os.path.join(d, fn))
        except OSError:
            pass

    def has_running(self) -> bool:
        with self._lock:
            return self._active_id > 0

    # ── 对外 API(bridge 调) ──
    def list_jobs(self, page: int = 1, page_size: int = 10) -> dict:
        page, page_size = max(1, int(page)), max(1, min(50, int(page_size)))
        with self._conn() as c:
            total = c.execute('SELECT COUNT(*) FROM merge_jobs').fetchone()[0]
            rows = c.execute('SELECT * FROM merge_jobs ORDER BY id DESC LIMIT ? OFFSET ?',
                             (page_size, (page - 1) * page_size)).fetchall()
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        return {'items': [self._row_to_job(r) for r in rows],
                'total': total, 'page': page, 'pages': pages, 'page_size': page_size}

    def get_job(self, job_id: int) -> dict:
        with self._conn() as c:
            r = c.execute('SELECT * FROM merge_jobs WHERE id=?', (job_id,)).fetchone()
        return self._row_to_job(r) if r else None

    def view(self, job: dict) -> dict:
        """作业的对外精简视图(bridge 回 UI 用, 不带 probes 大对象)。"""
        return self._public(job)

    def start(self, paths_list, name: str = '', mode: str = 'auto', enhance=None) -> dict:
        """新建拼接作业并后台起跑。同步阶段只做校验+探测, 返回作业行(含 plan)。

        enhance(一键成片): {'enabled': True, 'random': bool, 'transition': str,
                            'filters': str, 'spec': str, 'td': float,
                            'title': bool, 'subtitle': path, 'bgm': path}
        增强档固定走两 pass 转码流水线(plan.kind='enhance'), 不影响 copy 无损路径。
        """
        if mode not in ('auto', 'copy', 'transcode', 'enhance'):
            mode = 'auto'
        enhance = enhance if isinstance(enhance, dict) else {}
        enh_on = bool(enhance.get('enabled')) or mode == 'enhance'
        if enh_on:
            mode = 'enhance'
        paths_list = [str(p or '').strip() for p in (paths_list or [])]
        paths_list = [p for p in paths_list if p]
        # 重复勾选同一文件: 保留顺序去重(同名重复拼接是误操作高发点)
        seen, uniq = set(), []
        for p in paths_list:
            key = os.path.normcase(os.path.normpath(p))
            if key not in seen:
                seen.add(key)
                uniq.append(p)
        if len(uniq) < 2:
            raise MergeError('至少选择 2 个视频才能拼接(当前 %d 个)' % len(uniq))
        if len(uniq) > MAX_FILES:
            raise MergeError('单次最多拼接 %d 个视频(当前 %d 个)' % (MAX_FILES, len(uniq)))
        tools = tools_ok()
        if not tools['ok']:
            raise MergeError(tools['msg'])
        # 探测逐个进行, 坏文件带名字报错(不让用户猜是哪个片段坏了);
        # 全程持串行闸 —— 探测要数秒, 不上闸两个 start 都能穿过"检查-置位"空窗
        with self._gate:
            with self._lock:
                if self._active_id:
                    raise MergeError('已有拼接任务在进行中, 请等它完成或取消后再开始新拼接')
            probes = []
            for p in uniq:
                probes.append(probe_one(tools['ffprobe'], p))
            total_dur = sum(p['dur'] for p in probes)
            subtitle_path = bgm_path = ''
            recipe_json = ''
            if enh_on:
                # 一键成片计划: 素材校验 → 配方随机 → 目标规格 → 转场时长夹紧
                subtitle_path = _validate_media(enhance.get('subtitle'), SUB_EXTS,
                                                '字幕文件', 5)
                bgm_path = _validate_media(enhance.get('bgm'), AUDIO_EXTS,
                                           'BGM 音乐', 100)
                recipe = pick_recipe(enhance)
                base_plan = plan_merge(probes, 'transcode')   # 众数目标规格
                tgt = resolve_target(base_plan['target'], recipe['spec'], probes)
                # xfade 要求每段时长都长于转场时长 —— 按最短片段夹紧(不低于 0.1s)
                shortest = min(p['dur'] for p in probes)
                if recipe['td'] > 0:
                    recipe['td'] = round(min(recipe['td'], max(0.1, shortest * 0.8)), 2)
                # 片头标题文本 = 成品名(截 20 字, 去非法字符); 空名兜底"一键成片"
                title_text = ''
                if recipe.get('title'):
                    base = re.sub(r'[\\/:*?"<>|\r\n]+', ' ', str(name or '').strip()).strip()
                    title_text = (base or '一键成片')[:20]
                plan = {'kind': 'enhance', 'copy_ok': False, 'target': tgt,
                        'recipe': recipe, 'subtitle': subtitle_path, 'bgm': bgm_path,
                        'title_text': title_text, 'font': _pick_font()}
                recipe_json = json.dumps(_recipe_view(plan), ensure_ascii=False)
            else:
                plan = plan_merge(probes, mode)
            out_file = self._out_file(name)
            job = {
                'name': os.path.splitext(os.path.basename(out_file))[0],
                'files': [{'path': p['path'], 'name': p['name'], 'size': p['size']} for p in probes],
                'mode': mode, 'plan': dict(plan, probes=probes, total_dur=round(total_dur, 3)),
                'status': 'running', 'progress': 0,
                'stage': ('一键成片中…' if enh_on
                          else '无损拼接中…' if plan['kind'] == 'copy' else '转码对齐中…'),
                'total_dur': round(total_dur, 3),
                'out_file': '', 'out_size': 0, 'out_dur': 0,
                'error': '', 'created_at': _now(), 'finished_at': 0,
                'enhance': enhance if enh_on else {},        # 内存行为对象, 落库时序列化
                'recipe': json.loads(recipe_json) if recipe_json else {},
            }
            cols = ','.join(job.keys())
            marks = ','.join('?' * len(job))
            row = dict(job)
            row['files'] = json.dumps(job['files'], ensure_ascii=False)
            row['plan'] = json.dumps(job['plan'], ensure_ascii=False)
            row['enhance'] = json.dumps(job['enhance'], ensure_ascii=False) \
                if job['enhance'] else ''
            row['recipe'] = json.dumps(job['recipe'], ensure_ascii=False) \
                if job['recipe'] else ''
            with self._conn() as c:
                job['id'] = c.execute('INSERT INTO merge_jobs (%s) VALUES (%s)'
                                      % (cols, marks), tuple(row.values())).lastrowid
            with self._lock:
                self._active_id = job['id']
        self._cancel_evt.clear()
        self._emit(job)
        t = threading.Thread(target=self._run, args=(job, tools, job['plan']),
                             name='merge-%d' % job['id'], daemon=True)
        t.start()
        return job

    def cancel(self, job_id: int) -> dict:
        with self._lock:
            if self._active_id != job_id:
                return {'ok': False, 'msg': '该任务不在进行中'}
            self._cancel_evt.set()
            proc, self._proc = self._proc, None
        self._kill_tree(proc)
        return {'ok': True, 'msg': '已取消'}

    def delete(self, job_id: int) -> dict:
        job = self.get_job(job_id)
        if not job:
            return {'ok': False, 'msg': '记录不存在'}
        if job['status'] == 'running':
            return {'ok': False, 'msg': '任务进行中, 请先取消再删除'}
        with self._conn() as c:
            c.execute('DELETE FROM merge_jobs WHERE id=?', (job_id,))
        self._log('作业 #%d 记录已删除(成品文件不动)' % job_id)
        return {'ok': True, 'msg': '已删除'}

    # ── 内部: 执行与收尾 ──
    def _out_file(self, name: str) -> str:
        base = re.sub(r'[\\/:*?"<>|\r\n]+', '_', str(name or '').strip())[:60]
        if not base:
            base = time.strftime('拼接_%Y%m%d_%H%M%S')
        d = paths.downloads_dir()
        cand = os.path.join(d, base + '.mp4')
        i = 2
        while os.path.exists(cand):
            cand = os.path.join(d, '%s_%d.mp4' % (base, i))
            i += 1
        return cand

    def _emit(self, job: dict) -> None:
        try:
            self._push('merge_event', self._public(job))
        except Exception:  # noqa: BLE001 推送失败不影响拼接本身
            pass

    @staticmethod
    def _public(job: dict) -> dict:
        """推给 UI 的精简视图(probes 不推 —— 几十条路径没必要实时刷)。"""
        return {k: job.get(k) for k in
                ('id', 'name', 'files', 'mode', 'status', 'progress', 'stage',
                 'total_dur', 'out_file', 'out_size', 'out_dur', 'error',
                 'recipe', 'created_at', 'finished_at')}

    def _update(self, job_id: int, **fields) -> None:
        sets = ','.join('%s=?' % k for k in fields)
        with self._conn() as c:
            c.execute('UPDATE merge_jobs SET %s WHERE id=?' % sets,
                      tuple(fields.values()) + (job_id,))

    @staticmethod
    def _kill_tree(proc) -> None:
        """杀 ffmpeg 进程树(win: taskkill /T /F; posix: terminate→kill 兜底)。"""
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
        except Exception:  # noqa: BLE001 杀不掉就让收尾逻辑兜底(.part 不改名)
            pass

    def _kill_clean(self, job: dict, part_file: str, list_file: str) -> None:
        self._kill_tree(self._proc)
        for fp in (part_file, list_file):
            try:
                if fp and os.path.exists(fp):
                    os.remove(fp)
            except OSError:
                pass

    def _pump(self, proc, job: dict, total: float, base_pct: float, span_pct: float,
              stage: str) -> None:
        """读 ffmpeg -progress 管道 → 折算到 [base, base+span] 区间 → 落库+推送。

        out_time_us 单位微秒; 每涨 1% 才推一次防刷屏。
        """
        last_pct = -1
        for raw in iter(proc.stdout.readline, b''):
            if self._cancel_evt.is_set():
                break
            line = raw.decode('utf-8', 'ignore').strip()
            if '=' not in line:
                continue
            k, _, v = line.partition('=')
            if k not in ('out_time_us', 'out_time_ms'):
                continue
            try:
                cur = float(v) / 1e6
            except ValueError:
                continue
            if total > 0 and span_pct > 0:
                pct = min(base_pct + span_pct - 0.2, base_pct + span_pct * cur / total)
                pct = round(pct, 1)
                if pct >= last_pct + 1.0:
                    last_pct = pct
                    self._update(job['id'], progress=pct, stage=stage)
                    self._emit(dict(job, progress=pct, stage=stage))

    @staticmethod
    def _stderr_tail(proc) -> str:
        try:
            return (proc.stderr.read() or b'').decode('utf-8', 'ignore')[-1500:]
        except Exception:  # noqa: BLE001
            return ''

    def _finish_canceled(self, job: dict, part_file: str, list_file: str) -> None:
        self._kill_clean(job, part_file, list_file)
        self._update(job['id'], status='canceled', stage='', finished_at=_now(),
                     error='已手动取消', out_file='')
        job = dict(job, status='canceled', error='已手动取消', finished_at=_now())
        self._log('作业 #%d 已取消' % job['id'])
        self._emit(job)

    def _pass1_normalize(self, job, tools, plan, tmp_dir, total_dur):
        """增强档 pass1: 逐段标准化到目标规格(进度折算 0~70%)。

        xfade 要求全部输入同分辨率/帧率/像素格式/音频规格, 先逐段统一。
        返回 (seg_files, seg_durs) —— 产物重新探测过的真实时长(xfade offset
        必须按编码后的实际时长算, 与探测值可能有毫秒级出入)。
        """
        probes = plan.get('probes') or []
        tgt = plan['target']
        n = len(probes)
        seg_files = []
        done = 0.0
        safe_total = max(total_dur, 0.1)
        for i, pr in enumerate(probes):
            if self._cancel_evt.is_set():
                raise _Canceled()
            seg = os.path.join(tmp_dir, 'seg_%02d.mp4' % i)
            stage = '一键成片 · 标准化片段 %d/%d' % (i + 1, n)
            pct0 = round(70.0 * done / safe_total, 1)
            self._update(job['id'], stage=stage, progress=pct0)
            self._emit(dict(job, progress=pct0, stage=stage))
            args = build_normalize_cmd(tools['ffmpeg'], pr, tgt, seg)
            proc = _popens(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with self._lock:
                self._proc = proc
            # 取消落在"起进程→挂 self._proc"空窗里的兜底
            if self._cancel_evt.is_set():
                self._kill_tree(proc)
            self._pump(proc, job, pr['dur'], 70.0 * done / safe_total,
                       70.0 * pr['dur'] / safe_total, stage)
            stderr_tail = self._stderr_tail(proc)
            rc = proc.wait()
            with self._lock:
                self._proc = None
            if self._cancel_evt.is_set():
                raise _Canceled()
            if rc != 0 or not os.path.isfile(seg) or os.path.getsize(seg) == 0:
                raise MergeError('标准化片段 %d 失败(ffmpeg 退出码 %d): %s'
                                 % (i + 1, rc,
                                    (stderr_tail.strip().splitlines() or ['无错误输出'])[-1][:300]))
            done += pr['dur']
            seg_files.append(seg)
        real = []
        for f in seg_files:
            p2 = probe_one(tools['ffprobe'], f)
            if p2['w'] != tgt['w'] or p2['h'] != tgt['h']:
                raise MergeError('片段标准化后尺寸异常(%dx%d ≠ 目标 %dx%d), 请重试'
                                 % (p2['w'], p2['h'], tgt['w'], tgt['h']))
            real.append(p2['dur'])
        return seg_files, real

    def _run(self, job: dict, tools: dict, plan: dict) -> None:
        """作业线程: 起 ffmpeg → 解析进度 → 收尾。任何异常都保证落终态+清临时。

        copy/transcode: 单条 ffmpeg 命令, 进度 0~100。
        enhance: pass1 逐段标准化(0~70%) + pass2 转场/滤镜/字幕/BGM 合成(70~100%)。
        """
        job_id = job['id']
        probes = plan.get('probes') or []
        out_file = self._out_file(job['name'])          # 重算: 期间用户可能拼过同名的
        part_file = out_file + '.part'
        list_file = ''
        tmp_job_dir = ''                                # 增强档中间产物目录(finally 清)
        self._update(job_id, out_file=out_file)
        total_dur = job.get('total_dur') or sum(p['dur'] for p in probes) or 0
        ffmpeg = tools['ffmpeg']
        try:
            tmp_dir = paths.data_dir('tmp_merge')
            os.makedirs(tmp_dir, exist_ok=True)
            base_pct, span_pct = 0.0, 100.0
            if plan['kind'] == 'copy':
                list_file = _concat_list_file(tmp_dir, probes)
                args = build_copy_cmd(ffmpeg, list_file, part_file)
                stage = '无损拼接中…'
            elif plan['kind'] == 'transcode':
                tgt = plan['target']
                stage = '转码对齐中 · 目标 %dx%d @%.2ffps' % (tgt['w'], tgt['h'], tgt['fps'])
                args = build_transcode_cmd(ffmpeg, probes, tgt, part_file)
            else:
                # ── 增强档(一键成片): pass1 已跑完, 这里组 pass2 ──
                tmp_job_dir = os.path.join(tmp_dir, 'job_%d' % job_id)
                os.makedirs(tmp_job_dir, exist_ok=True)
                seg_files, seg_durs = self._pass1_normalize(job, tools, plan,
                                                            tmp_job_dir, total_dur)
                recipe = plan.get('recipe') or {}
                caps = ffmpeg_caps(ffmpeg)
                subtitle, bgm = plan.get('subtitle') or '', plan.get('bgm') or ''
                if subtitle and not caps['subtitles']:
                    subtitle = ''     # 能力缺失自动降级: 跳过字幕, 不卡主流程
                    self._log('作业 #%d: ffmpeg 无 subtitles 滤镜, 本次跳过字幕烧录' % job_id)
                if subtitle:
                    # 字幕复制进工作目录改安全名: filter 按裸文件名引用, 原名可能含引号/冒号
                    sub_local = os.path.join(tmp_job_dir, 'subs' +
                                             os.path.splitext(subtitle)[1].lower())
                    shutil.copy2(subtitle, sub_local)
                    subtitle = sub_local
                font = plan.get('font') or ''
                title_text = plan.get('title_text') or ''
                if title_text and (not caps['drawtext'] or not font):
                    title_text = ''   # 无 drawtext/无字体: 跳过片头标题(打包版自带, 不影响)
                    self._log('作业 #%d: 无 drawtext 或系统字体, 本次跳过片头标题' % job_id)
                if title_text:
                    with open(os.path.join(tmp_job_dir, 'title.txt'), 'w',
                              encoding='utf-8') as f:
                        f.write(title_text)
                graph_file = os.path.join(tmp_job_dir, 'graph.txt')
                args, expect_total = build_enhance_cmd(
                    ffmpeg, seg_files, seg_durs, recipe, part_file, graph_file,
                    subtitle=subtitle, title_text=title_text, bgm=bgm,
                    font_file=font, h=plan['target']['h'])
                total_dur = expect_total or total_dur
                base_pct, span_pct = 70.0, 30.0
                parts = []
                if recipe.get('td'):
                    parts.append('%s转场' % TRANSITION_CN.get(
                        recipe.get('transition') or '', recipe.get('transition') or ''))
                if recipe.get('filters'):
                    parts.append('%d 款滤镜' % len(recipe['filters']))
                if subtitle:
                    parts.append('字幕')
                if title_text:
                    parts.append('片头标题')
                if bgm:
                    parts.append('BGM ' + os.path.basename(bgm))
                stage = '一键成片 · ' + ('/'.join(parts) if parts else '合成中')
            self._update(job_id, stage=stage)
            job = dict(job, stage=stage)
            self._log('作业 #%d 开始 %d 段 模式=%s → %s'
                      % (job_id, len(probes), plan['kind'], out_file))
            # pass2 的 filter_complex_script/字幕/标题文本都按裸文件名引用, cwd 切工作目录
            proc = _popens(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=tmp_job_dir or None)
            with self._lock:
                self._proc = proc
            # 取消落在"起进程→挂 self._proc"空窗里的兜底: 这时 cancel() 只置了事件没杀到
            # 进程, 若不在这里补杀, 下面 proc.wait() 会把已点取消的作业拖到自然跑完
            if self._cancel_evt.is_set():
                self._kill_tree(proc)
            self._pump(proc, job, total_dur, base_pct, span_pct, stage)
            stderr_tail = self._stderr_tail(proc)
            rc = proc.wait()
            canceled = self._cancel_evt.is_set()
            with self._lock:
                self._proc = None
                self._active_id = 0
            if canceled:
                self._finish_canceled(job, part_file, list_file)
                return
            if rc != 0 or not os.path.isfile(part_file) or os.path.getsize(part_file) == 0:
                try:
                    os.remove(part_file)
                except OSError:
                    pass
                raise MergeError('ffmpeg 退出码 %d: %s'
                                 % (rc, (stderr_tail.strip().splitlines() or ['无错误输出'])[-1][:300]))
            os.replace(part_file, out_file)
            # 成品回读时长(给 UI 展示; 失败不影响成果)
            out_dur = 0.0
            try:
                out_dur = probe_one(tools['ffprobe'], out_file)['dur']
            except Exception:  # noqa: BLE001
                pass
            done_stage = '一键成片完成' if plan['kind'] == 'enhance' else '拼接完成'
            self._update(job_id, status='done', progress=100, stage=done_stage,
                         out_file=out_file, out_size=os.path.getsize(out_file),
                         out_dur=round(out_dur, 3), finished_at=_now(), error='')
            job = dict(job, status='done', progress=100, stage=done_stage, out_file=out_file,
                       out_size=os.path.getsize(out_file), out_dur=round(out_dur, 3),
                       finished_at=_now())
            self._log('作业 #%d 完成 → %s (%s, %.1fs)'
                      % (job_id, os.path.basename(out_file),
                         _readable_size(os.path.getsize(out_file)), out_dur))
            self._emit(job)
        except _Canceled:
            with self._lock:
                self._proc = None
                self._active_id = 0
            self._finish_canceled(job, part_file, list_file)
        except MergeError as e:
            self._fail(job, part_file, list_file, str(e))
        except Exception as e:  # noqa: BLE001
            self._fail(job, part_file, list_file,
                       '拼接异常: %s: %s' % (e.__class__.__name__, e))
        finally:
            with self._lock:
                self._active_id = 0
                self._proc = None
            if tmp_job_dir:
                shutil.rmtree(tmp_job_dir, ignore_errors=True)

    def _fail(self, job: dict, part_file: str, list_file: str, msg: str) -> None:
        self._log('作业 #%d 失败: %s' % (job['id'], msg))
        for fp in (part_file, list_file):
            try:
                if fp and os.path.exists(fp):
                    os.remove(fp)
            except OSError:
                pass
        self._update(job['id'], status='failed', stage='', error=msg[:800],
                     finished_at=_now(), out_file='')
        job = dict(job, status='failed', error=msg[:800], finished_at=_now())
        with self._lock:
            self._active_id = 0
        self._emit(job)

    # ── 缩略图(选择网格/成品卡用) ──
    def thumb(self, path: str) -> dict:
        """抽帧缩略图 → dataURL。失败返回空串(UI 显示占位图标)。"""
        p = str(path or '')
        if not p or not os.path.isfile(p):
            return {'ok': False, 'msg': '文件不存在'}
        try:
            mtime = int(os.path.getmtime(p) * 1000)
        except OSError:
            return {'ok': False, 'msg': '读取失败'}
        cache_key = hashlib.sha1(('%s|%d' % (os.path.normcase(os.path.normpath(p)),
                                             mtime)).encode('utf-8', 'ignore')).hexdigest()
        cache = os.path.join(paths.data_dir('thumbs'), cache_key + '.jpg')
        url = ''
        try:
            if os.path.isfile(cache) and os.path.getsize(cache) > 512:
                with open(cache, 'rb') as f:
                    url = 'data:image/jpeg;base64,' + base64.b64encode(f.read()).decode('ascii')
            else:
                ffmpeg = _locate('ffmpeg')
                if not ffmpeg:
                    return {'ok': False, 'msg': tools_ok()['msg']}
                os.makedirs(os.path.dirname(cache), exist_ok=True)
                args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
                        '-ss', '1', '-i', p, '-frames:v', '1',
                        '-vf', 'scale=360:-2', '-q:v', '6', cache]
                proc = _popens(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if proc.wait(timeout=30) != 0 or not os.path.isfile(cache):
                    # -ss 1 超出片长时重试从 0 开始(args[7]=`-ss` 的取值位)
                    args[7] = '0'
                    proc = _popens(args, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                    if proc.wait(timeout=30) != 0 or not os.path.isfile(cache):
                        return {'ok': False, 'msg': '抽帧失败'}
                with open(cache, 'rb') as f:
                    url = 'data:image/jpeg;base64,' + base64.b64encode(f.read()).decode('ascii')
        except subprocess.TimeoutExpired:
            return {'ok': False, 'msg': '抽帧超时'}
        except Exception as e:  # noqa: BLE001
            return {'ok': False, 'msg': '%s: %s' % (e.__class__.__name__, e)}
        return {'ok': True, 'data': {'url': url}}

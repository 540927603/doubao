# -*- coding: utf-8 -*-
"""本地工具作业管理器(2026-11-17) —— 音频提取/消音/压缩转格式/倍速/转GIF/视频切片/
智能字幕/文案提取 的统一执行器, 全程不经服务器。

复用 video_merge.MergeManager 的成熟范式:
- tool_jobs 表: 与任务队列同库不同表, 独立 schema(队列 _migrate 不碰本表)
- 单并发闸: 同一时刻只允许 1 个本地作业在跑(UI 与引擎双重拦截; 识别/转码都吃满 CPU)
- 作业线程: 校验 → 计划 → 起进程 → 读进度管道 → 收尾(改名/落库/推送)
- 崩溃恢复: 启动时 running → failed(客户端上次运行被杀), .part 残留清理
- 进度: ffmpeg -progress pipe:1 解析 out_time_us; whisper 走 stderr progress = N%
- 取消: taskkill /T /F 杀进程树, 残留 .part 即时清理
- 推送: tool_event 事件 → UI 原位热更

产物目录(全部在客户端下载根目录下):
- downloads/tools/      音频提取/消音/压缩/倍速/GIF/字幕烧录成片
- downloads/slices/     视频切片(一作业一子目录)
- downloads/subtitles/  智能字幕 .srt
- downloads/copy/       文案提取 .txt

作业类型(kind):
- audio     音频提取: mp3(192/320k)/m4a(256k)/wav 无损
- mute      视频消音: h264/hevc 直接 -c copy 丢音轨, 其它编码转码重封装
- compress  压缩转格式: 清晰度档(轻度/均衡/极限 = crf 21/25/29) + mp4/mkv/mov
- speed     倍速: 0.5~4.0, setpts + atempo 链(>2x 自动级联)
- gif       转 GIF: 两 pass 调色板(palettegen/paletteuse), fps/宽度/起止可选
- slice     视频切片: 按段数均分 / 按定长切 / 自定义起止; 无损(关键帧对齐)或精确转码
- subtitle  智能字幕: whisper 本地识别 → .srt; 可选烧录进视频
- copy      文案提取: whisper 本地识别 → 纯文本(结果文本同时入 result 供 UI 展示)
- model     识别模型下载(独立作业, 字幕/文案发起时若缺模型也会先自动下载)
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time

from . import paths, video_merge, whisper_asr

STATES = ('running', 'done', 'failed', 'canceled')
KINDS = ('audio', 'mute', 'compress', 'speed', 'gif', 'slice',
         'subtitle', 'copy', 'model')

VIDEO_EXTS = video_merge.VIDEO_EXTS
AUDIO_OUT = {'mp3': ('.mp3', 'libmp3lame'), 'm4a': ('.m4a', 'aac'),
             'wav': ('.wav', 'pcm_s16le')}
# 压缩档位 -> CRF。前端 x-seg 给的是 light/mid/deep; high/smooth 是旧键(保留兼容)。
CRF_LEVELS = {'light': 21, 'mid': 25, 'deep': 29, 'high': 21, 'smooth': 29}
FORMATS = ('mp4', 'mkv', 'mov')
SPEED_RANGE = (0.5, 4.0)
# GIF 帧率/宽度档位: 必须覆盖前端能选出来的值(8/12/16 帧, 360/480/640px),
# 否则前端选的 16 帧会被静默改写成 10 帧、640px 被静默改成 480px。
GIF_FPS = (5, 8, 10, 12, 15, 16)
GIF_WIDTHS = (360, 480, 640, 720)
MAX_FILES = 30                    # 切片/工具单文件上限(各作业单源文件)
MAX_SINGLE_GB = 4
MAX_SLICE_SEGS = 30               # 自定义切片段数上限
MAX_GIF_SECONDS = 600             # GIF 时长上限(防手滑怼出 1GB 动图)
SUB_SIZES = {'small': 16, 'mid': 22, 'big': 30}   # 烧录字号档(1080p 基准, 按高度折算)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,               -- KINDS 之一
    name        TEXT NOT NULL DEFAULT '',    -- 展示名(默认=源文件去扩展名)
    src_file    TEXT NOT NULL DEFAULT '',    -- 源文件绝对路径(model 类为空)
    params      TEXT NOT NULL DEFAULT '{}',  -- JSON 入参(UI 失败复现用)
    status      TEXT NOT NULL DEFAULT 'running',
    progress    REAL NOT NULL DEFAULT 0,     -- 0~100
    stage       TEXT NOT NULL DEFAULT '',    -- 人话进度
    result      TEXT NOT NULL DEFAULT '',    -- JSON {files:[{path,name,size}],text?,segs?}
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_tool_jobs_status ON tool_jobs(status, id);
"""

_KIND_CN = {'audio': '音频提取', 'mute': '视频消音', 'compress': '压缩转格式',
            'speed': '倍速', 'gif': '转GIF', 'slice': '视频切片',
            'subtitle': '智能字幕', 'copy': '文案提取', 'model': '识别模型'}


class ToolError(Exception):
    """可读的作业失败(直接回给 UI 的 msg)。"""


class _Canceled(Exception):
    """内部信号: 阶段间/进度循环里检测到取消, 由 _run 统一走 canceled 终态。"""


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


def _safe_name(name: str) -> str:
    # 2026-12-03: 走共享的 win_safe_name(额外挡 Windows 保留设备名 CON/NUL/COM1…)
    return paths.win_safe_name(name, max_len=60)


def _fmt_ts(sec: float) -> str:
    """秒 → 'HH:MM:SS.mmm' 字幕/切片展示用。"""
    sec = max(0.0, float(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return '%02d:%02d:%06.3f' % (int(h), int(m), s)


def _atempo_chain(speed: float) -> list:
    """atempo 单因子只支持 0.5~2 —— 越界自动级联(4.0 → 2.0,2.0)。"""
    chain, rest = [], float(speed)
    while rest > 2.0:
        chain.append(2.0)
        rest /= 2.0
    while rest < 0.5:
        chain.append(0.5)
        rest /= 0.5
    if chain or rest != 1.0:
        chain.append(round(rest, 4))
    return chain or [1.0]


SILENT_MAX_DB = -65.0  # max_volume 低于该值视为静音音轨(数字静音约 -91dB)


def _parse_max_volume(stderr: str):
    """从 volumedetect 输出解析 max_volume(dB); '-inf' 视为 -999。"""
    m = re.search(r'max_volume:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dB', stderr)
    if not m:
        return None
    return -999.0 if m.group(1).endswith('inf') else float(m.group(1))


# ── 参数解析(纯函数: 前端能选出来的值必须原样落地, 不能被静默改写) ──
def resolve_crf(level) -> int:
    """压缩档位 -> CRF 值。未知档位回落到中档(high/smooth 是旧键, 仍兼容)。"""
    return int(CRF_LEVELS.get(str(level or '').strip().lower(), CRF_LEVELS['mid']))


def resolve_scale_h(scale, src_h) -> int:
    """输出分辨率 -> 目标高度(0 = 保持原始分辨率)。

    前端给的是 '1080p'/'720p'(旧值 '1080'/'720' 也认);
    只有源高度 > 目标高度才缩(不放大), 其余保持原始。
    """
    s = str(scale or '').strip().lower()
    if s in ('720', '720p'):
        target = 720
    elif s in ('1080', '1080p'):
        target = 1080
    else:
        return 0
    try:
        h = int(src_h or 0)
    except (TypeError, ValueError):
        return 0
    return target if h > target else 0


def resolve_gif_fps(fps) -> int:
    """GIF 帧率: 前端可选值必须原样通过, 未知值回落 10。"""
    try:
        v = int(fps)
    except (TypeError, ValueError):
        return 10
    return v if v in GIF_FPS else 10


def resolve_gif_width(width) -> int:
    """GIF 输出宽度: 前端可选值必须原样通过, 未知值回落 480。"""
    try:
        v = int(width)
    except (TypeError, ValueError):
        return 480
    return v if v in GIF_WIDTHS else 480


def resolve_gif_span(dur, vdur, start, limit: int = MAX_GIF_SECONDS) -> float:
    """GIF 实际转换跨度(秒) + 时长上限校验。

    dur>0 = 用户指定的截取长度(受片长限制); dur<=0 = 整条视频(start -> 片尾)。
    上限必须落在**实际跨度**上: 整条视频(dur=0)时跨度 = 片长 - 起点,
    否则会绕过上限, 手滑就能怼出 GB 级动图。超限抛 ToolError(中文提示)。
    """
    d = max(0.0, float(dur or 0))
    total = max(0.0, float(vdur or 0))
    st = max(0.0, float(start or 0))
    if d > 0 and total > 0:
        d = min(d, max(total - st, 0.0))
    span = d if d > 0 else max(total - st, 0.0)
    if span > limit:
        raise ToolError('GIF 时长上限 %d 秒(本次实际将转换约 %.0f 秒), '
                        '请缩小选取范围或开启"只转视频中的一段"' % (limit, span))
    return span


NO_AUDIO_SPEED_NOTE = '该视频没有音频轨, 倍速将只处理画面'


def speed_audio_note(probe: dict) -> str:
    """倍速作业的音频轨提示文案(无音轨给中文说明; 有音轨返回空串)。"""
    if (probe or {}).get('has_audio'):
        return ''
    return NO_AUDIO_SPEED_NOTE


def build_audio_result(file_entry: dict, max_db):
    """音频提取作业的 result + 终态文案。

    静音源(实测最高音量 <= SILENT_MAX_DB)也**保留产物文件**: 用户拿得到东西,
    result 里 silent=True 供 UI 提示, 不再"删掉文件再报错"(用户两头落空)。
    """
    silent = max_db is not None and float(max_db) <= SILENT_MAX_DB
    result = {'files': [file_entry], 'audio_max_db': max_db, 'silent': silent}
    stage = ('音频提取完成(源音轨为静音, 建议更换有声源)' if silent
             else '音频提取完成')
    return result, stage


# ── ffmpeg 命令构造(纯函数, 便于单测) ─────────────────────────────
def build_audio_cmd(ffmpeg, src, out, fmt='mp3', bitrate=192):
    ext, codec = AUDIO_OUT.get(fmt, AUDIO_OUT['mp3'])
    # -f 显式指定: 中间产物是 *.part, ffmpeg 猜不出封装格式(与拼接同坑)
    fmux = {'mp3': 'mp3', 'm4a': 'ipod', 'wav': 'wav'}[fmt]
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1', '-i', src,
            '-map', '0:a:0', '-vn', '-sn', '-dn', '-map_metadata', '-1']
    if fmt == 'wav':
        args += ['-c:a', codec]
    else:
        args += ['-c:a', codec, '-b:a', '%dk' % int(bitrate)]
    args += ['-f', fmux, out]
    return args


def build_mute_cmd(ffmpeg, src, out, vcodec):
    """消音: h264/hevc 直接流复制(秒级完成), 其它编码转码保证封装兼容。"""
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1', '-i', src, '-an', '-sn', '-dn']
    if vcodec in ('h264', 'hevc'):
        args += ['-c:v', 'copy', '-movflags', '+faststart']
    else:
        args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20']
    args += ['-f', 'mp4', out]
    return args


def build_compress_cmd(ffmpeg, src, out, crf=25, fmt='mp4', scale_h=0):
    vcodec = 'libx264'
    if fmt == 'webm':
        vcodec, acodec = 'libvpx-vp9', 'libopus'
    else:
        acodec = 'aac'
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1', '-i', src]
    vf = ''
    if scale_h:
        vf = 'scale=-2:%d' % int(scale_h)
    if vf:
        args += ['-vf', vf]
    args += ['-c:v', vcodec]
    if vcodec == 'libx264':
        args += ['-preset', 'veryfast', '-crf', str(int(crf))]
    else:
        args += ['-b:v', '0', '-crf', str(int(crf)), '-row-mt', '1']
    args += ['-c:a', acodec]
    if acodec == 'aac':
        args += ['-b:a', '128k']
    if fmt == 'mp4':
        args += ['-movflags', '+faststart']
    args += ['-f', fmt, out]
    return args


def build_speed_cmd(ffmpeg, src, out, speed=1.5, has_audio=True):
    """倍速: 画面 setpts 变速; 有音轨时声音 atempo 同步变速(不变调)。

    has_audio=False(源视频没有音频轨, 常见于 AI 生成视频): 只做画面变速,
    不 map 音频、不挂 [0:a] 滤镜 —— 否则 ffmpeg 整单失败, 用户拿不到成片。
    """
    sp = max(SPEED_RANGE[0], min(SPEED_RANGE[1], float(speed)))
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1', '-i', src]
    if has_audio:
        chain = ','.join('atempo=%.4f' % s for s in _atempo_chain(sp))
        args += ['-filter_complex',
                 '[0:v]setpts=PTS/%.4f[v];[0:a]%s[a]' % (sp, chain),
                 '-map', '[v]', '-map', '[a]']
    else:
        args += ['-vf', 'setpts=PTS/%.4f' % sp, '-map', '0:v:0']
    args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20']
    if has_audio:
        args += ['-c:a', 'aac', '-b:a', '160k']
    args += ['-movflags', '+faststart', '-f', 'mp4', out]
    return args


def build_gif_cmd(ffmpeg, src, out, palette, fps=10, width=480,
                  start=0.0, dur=0.0):
    """转 GIF 两 pass(调色板法, 色彩明显优于单 pass 直转)。

    pass1 palettegen / pass2 paletteuse; start/dur 选取区间, dur<=0 = 到片尾。
    """
    ss = max(0.0, float(start))
    args_head = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
                 '-nostats', '-progress', 'pipe:1']
    if ss > 0:
        args_head += ['-ss', '%.3f' % ss]
    args_head += ['-i', src]
    if dur > 0:
        args_head += ['-t', '%.3f' % float(dur)]
    vf = 'fps=%d,scale=%d:-2:flags=lanczos' % (int(fps), int(width))
    # -f 显式指定: 中间产物是 *.part, ffmpeg 猜不出封装格式(image2=单帧 png)
    p1 = args_head + ['-vf', vf + ',palettegen', '-f', 'image2', palette]
    p2 = args_head + ['-i', palette, '-lavfi',
                      '%s[x];[x][1:v]paletteuse' % vf, '-f', 'gif', out]
    return p1, p2


def build_slice_cmd(ffmpeg, src, out, start, dur, accurate=False):
    """单段切片: 无损=-ss 前置 + -c copy(关键帧对齐, 秒级); 精确=重编码(逐帧对齐)。"""
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1',
            '-ss', '%.3f' % max(0.0, float(start)), '-i', src,
            '-t', '%.3f' % max(0.2, float(dur))]
    if accurate:
        args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                 '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart']
    else:
        args += ['-c', 'copy']
    args += ['-avoid_negative_ts', 'make_zero', '-f', 'mp4', out]
    return args


def build_burn_cmd(ffmpeg, src, out, srt_name, font_size=22):
    """字幕烧录: cwd 切到 srt 所在临时目录用裸文件名(路径转义只剩 fontsdir 一处)。

    libass 自动按字形回退系统中文字体(与拼接一键成片的字幕烧录同口径, 已实战验证)。
    """
    style = "'FontSize=%d,Outline=1,Shadow=0,MarginV=30'" % int(font_size)
    return [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-nostats', '-progress', 'pipe:1', '-i', src,
            '-vf', 'subtitles=%s:force_style=%s' % (srt_name, style),
            '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
            '-c:a', 'copy', '-movflags', '+faststart', '-f', 'mp4', out]


def plan_slices(dur: float, mode: str, seg_count: int, seg_len: float,
                custom: list) -> list:
    """切片计划 → [{start,dur}]。mode: count(均分段数)/len(定长)/custom(起止列表)。"""
    dur = max(0.0, float(dur))
    segs = []
    if mode == 'custom':
        for seg in (custom or [])[:MAX_SLICE_SEGS]:
            try:
                s = max(0.0, float(seg.get('start') or 0))
                e = float(seg.get('end') or 0)
            except (TypeError, ValueError):
                raise ToolError('切片起止时间格式不正确')
            if e <= s:
                raise ToolError('切片结束时间必须大于开始时间')
            if s >= dur:
                raise ToolError('切片起点 %.1fs 超出视频时长 %.1fs' % (s, dur))
            segs.append({'start': s, 'dur': min(e, dur) - s})
    elif mode == 'len':
        seg_len = float(seg_len or 0)
        if seg_len < 1:
            raise ToolError('每段时长至少 1 秒')
        pos = 0.0
        while pos < dur - 0.05:
            segs.append({'start': pos, 'dur': min(seg_len, dur - pos)})
            pos += seg_len
    else:  # count 均分
        n = int(seg_count or 0)
        if n < 2:
            raise ToolError('至少切成 2 段')
        if n > MAX_SLICE_SEGS:
            raise ToolError('最多切 %d 段(当前 %d 段)' % (MAX_SLICE_SEGS, n))
        each = dur / n
        for i in range(n):
            segs.append({'start': i * each, 'dur': each})
    if not segs:
        raise ToolError('切片计划为空')
    if len(segs) > MAX_SLICE_SEGS:
        raise ToolError('按当前参数将切出 %d 段, 超过 %d 段上限' % (len(segs), MAX_SLICE_SEGS))
    return segs


# ── 作业管理器 ───────────────────────────────────────────────────
class LocalJobs:
    def __init__(self, db_file: str, log_fn=None, push_fn=None):
        self.db_file = db_file
        self._log = log_fn or (lambda msg: print('[tools] %s' % msg, flush=True))
        self._push = push_fn or (lambda event, payload: None)  # fn(event, payload) → UI
        self._lock = threading.RLock()
        self._gate = threading.Lock()      # start 串行闸(防双击钻空窗)
        self._proc = None                  # 当前 ffmpeg/whisper 进程
        self._cancel_evt = threading.Event()
        self._active_id = 0
        os.makedirs(os.path.dirname(db_file) or '.', exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)
        self._recover()

    # ── 数据库 ──
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_file, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _row_to_job(self, r) -> dict:
        d = dict(r)
        try:
            d['params'] = json.loads(d.get('params') or '{}')
        except Exception:  # noqa: BLE001
            d['params'] = {}
        try:
            d['result'] = json.loads(d.get('result') or '{}') if d.get('result') else {}
        except Exception:  # noqa: BLE001
            d['result'] = {}
        return d

    def _recover(self) -> None:
        """崩溃恢复: 上次进程没跑完的作业标记失败 + 清残留 .part/临时目录。"""
        # 2026-12-25(第五十批 S7): 另一个实例正在跑作业时**不能**把它的 running 标成失败
        holder = self._xlock_holder()
        if holder:
            self._log('检测到另一个客户端实例(PID %d)正在跑本地任务, 本次跳过崩溃恢复' % holder)
            return
        try:
            with self._conn() as c:
                n = c.execute("UPDATE tool_jobs SET status='failed', "
                              "error='客户端中途退出, 任务已中断, 请重新发起', "
                              "finished_at=? WHERE status='running'",
                              (_now(),)).rowcount
            if n:
                self._log('恢复: %d 个未完成工具作业标记为中断' % n)
        except Exception as e:  # noqa: BLE001
            self._log('恢复失败: %s' % e)
        for sub in ('tools', 'slices', 'subtitles', 'copy'):
            try:
                d = os.path.join(paths.downloads_dir(), sub)
                if not os.path.isdir(d):
                    continue
                for fn in os.listdir(d):
                    if fn.endswith('.part'):
                        os.remove(os.path.join(d, fn))
            except OSError:
                pass
        shutil.rmtree(paths.data_dir('tmp_tools'), ignore_errors=True)

    def has_running(self) -> bool:
        with self._lock:
            return self._active_id > 0

    def running_kind(self) -> str:
        """进行中作业的类型(UI 提示"已有任务在跑"时展示)。"""
        with self._lock:
            if self._active_id:
                job = self.get_job(self._active_id)
                if job:
                    return job['kind']
        return ''

    # ── 对外 API(bridge 调) ──
    def tools_status(self) -> dict:
        """ffmpeg + whisper 组件状态诊断(UI 页面进入时校验)。"""
        ff = video_merge._locate('ffmpeg')
        fp = video_merge._locate('ffprobe')
        cli = whisper_asr.locate_cli()
        ready = whisper_asr.model_ready()
        ff_ok = bool(ff) and bool(fp)
        return {
            'ffmpeg': ff, 'ffprobe': fp, 'ffmpeg_ok': ff_ok,
            'ffmpeg_msg': '' if ff_ok else '客户端未内置 ffmpeg 组件, 请更新客户端后重试',
            'cli': cli, 'model': whisper_asr.model_path(),
            'model_ready': ready,
            'model_size': os.path.getsize(whisper_asr.model_path())
            if os.path.isfile(whisper_asr.model_path()) else 0,
            'asr_ok': bool(cli),
            'asr_msg': '' if cli else '语音识别组件未安装(首次使用会自动下载, 约 70MB)',
            # 总闸只看 ffmpeg(工具箱功能全依赖); 字幕/文案页另查 asr_ok + model_ready
            'ok': ff_ok,
        }

    def model_download(self) -> dict:
        """手动发起识别模型下载(独立作业, UI 字幕页"下载模型"按钮)。"""
        if whisper_asr.model_ready():
            return {'ok': True, 'msg': '识别模型已就绪', 'data': {'ready': True}}
        return self._start('model', {})

    def list_jobs(self, page: int = 1, page_size: int = 10, kind: str = '') -> dict:
        page, page_size = max(1, int(page)), max(1, min(50, int(page_size)))
        # kind 支持逗号分隔多类型(2026-11-17 UI 三页共用一个列表接口:
        # 字幕页=subtitle,copy,model / 切片页=slice / 工具箱页=5 个功能 kind)
        kinds = sorted({k for k in str(kind or '').split(',') if k in KINDS})
        if kinds:
            marks = ','.join('?' * len(kinds))
            where, args = 'WHERE kind IN (%s)' % marks, kinds
        else:
            where, args = '', []
        with self._conn() as c:
            total = c.execute('SELECT COUNT(*) FROM tool_jobs %s' % where,
                              args).fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)
            # 页码先收敛再算 OFFSET: 否则翻过头时 OFFSET 越界 -> 列表空白
            if page > pages:
                page = pages
            rows = c.execute('SELECT * FROM tool_jobs %s ORDER BY id DESC '
                             'LIMIT ? OFFSET ?' % where,
                             args + [page_size, (page - 1) * page_size]).fetchall()
        return {'items': [self._row_to_job(r) for r in rows],
                'total': total, 'page': page, 'pages': pages, 'page_size': page_size}

    def get_job(self, job_id: int) -> dict:
        with self._conn() as c:
            r = c.execute('SELECT * FROM tool_jobs WHERE id=?', (job_id,)).fetchone()
        return self._row_to_job(r) if r else None

    def view(self, job: dict) -> dict:
        return self._public(job)

    def start(self, kind: str, params: dict) -> dict:
        if kind not in KINDS:
            raise ToolError('未知功能类型: %s' % kind)
        return self._start(kind, params if isinstance(params, dict) else {})

    def cancel(self, job_id: int) -> dict:
        with self._lock:
            if self._active_id != job_id:
                return {'ok': False, 'msg': '该任务不在进行中'}
            self._cancel_evt.set()
            proc, self._proc = self._proc, None
        whisper_asr.kill_tree(proc)
        return {'ok': True, 'msg': '已取消'}

    def delete(self, job_id: int) -> dict:
        job = self.get_job(job_id)
        if not job:
            return {'ok': False, 'msg': '记录不存在'}
        if job['status'] == 'running':
            return {'ok': False, 'msg': '任务进行中, 请先取消再删除'}
        # 切片作业删除时连子目录一起清(一作业一目录, 判定安全)
        if job['kind'] == 'slice':
            segs = (job.get('result') or {}).get('files') or []
            dirs = {os.path.dirname(str(f.get('path') or '')) for f in segs}
            for d in dirs:
                if d and os.path.isdir(d) and os.path.basename(d).startswith('slice_'):
                    shutil.rmtree(d, ignore_errors=True)
        with self._conn() as c:
            c.execute('DELETE FROM tool_jobs WHERE id=?', (job_id,))
        self._log('作业 #%d 记录已删除(产物文件不动)' % job_id)
        return {'ok': True, 'msg': '已删除'}

    # ── start 主流程: 校验 + 建行 + 起线程 ──
    def _start(self, kind: str, params: dict) -> dict:
        src = ''
        probe = None
        stage0 = '准备中…'
        if kind in ('audio', 'mute', 'compress', 'speed', 'gif',
                    'slice', 'subtitle', 'copy'):
            src, probe = self._probe_source(params)
            self._require_ffmpeg()
            if kind == 'audio':
                self._validate_audio_src(probe)
            if kind in ('mute', 'compress', 'speed', 'gif', 'slice') \
                    and not (probe.get('w') and probe.get('h')):
                raise ToolError('该文件是纯音频, 该功能仅支持视频文件')
            if kind == 'speed' and not probe.get('has_audio'):
                # 无音轨源(常见 AI 生成视频): 不拦作业, 改为只处理画面,
                # 中文提示在 stage 上给出来(和 _run_speed 用同一条文案)
                stage0 = '准备中(%s)…' % speed_audio_note(probe)
            if kind == 'subtitle' and params.get('burn'):
                # 烧录能力提前校验(放到识别前, 防白跑几分钟识别后才发现烧不了)
                caps = video_merge.ffmpeg_caps(video_merge._locate('ffmpeg'))
                if not caps['subtitles']:
                    raise ToolError('当前 ffmpeg 缺少字幕滤镜, 无法烧录字幕; '
                                    '可关闭"烧录到视频"仅生成字幕文件')
            name = _safe_name(params.get('name') or '') \
                or os.path.splitext(os.path.basename(src))[0]
        elif kind == 'model':
            name = '识别模型下载'
        else:  # pragma: no cover
            raise ToolError('未知功能类型: %s' % kind)
        job = {
            'kind': kind, 'name': name, 'src_file': src,
            'params': params,
            'status': 'running', 'progress': 0, 'stage': stage0,
            'result': {}, 'error': '',
            'created_at': _now(), 'finished_at': 0,
        }
        if probe:
            job['result'] = {'probe': {'dur': probe['dur'], 'w': probe['w'],
                                       'h': probe['h'], 'has_audio': probe['has_audio']}}
        cols = ','.join(job.keys())
        row = dict(job)
        row['params'] = json.dumps(params, ensure_ascii=False)
        row['result'] = json.dumps(job['result'], ensure_ascii=False)
        marks = ','.join('?' * len(row))
        # 单并发闸(检查+置位都在串行闸内, 防双击/双开钻空窗); model 下载同样占闸
        with self._gate:
            if self.has_running():
                raise ToolError('已有本地任务在进行中(%s), 请等它完成或取消后再发起'
                                % _KIND_CN.get(self.running_kind(), kind))
            # 2026-12-25(第五十批 S7): 跨进程闸 —— 进程内的 threading.Lock 管不到「双开 EXE」,
            #   两个进程会各跑各的 ffmpeg 抢 CPU/磁盘。这里用 PID 锁文件把第二个实例挡住。
            self._xlock_take()
            try:
                with self._conn() as c:
                    job['id'] = c.execute('INSERT INTO tool_jobs (%s) VALUES (%s)'
                                          % (cols, marks), tuple(row.values())).lastrowid
            except Exception:
                self._xlock_release()
                raise
            with self._lock:
                self._active_id = job['id']
        self._cancel_evt.clear()
        self._emit(job)
        t = threading.Thread(target=self._run_x, args=(job,),
                             name='tool-%s-%d' % (kind, job['id']), daemon=True)
        t.start()
        self._log('作业 #%d 开始 kind=%s src=%s params=%s'
                  % (job['id'], kind, os.path.basename(src) if src else '-',
                     str(params)[:200]))
        return job

    # ── 跨进程单实例闸(2026-12-25 第五十批 S7) ─────────────────────────────
    #   原来只有进程内的 threading.Lock, 管不到「双开 EXE」: 两个进程各跑各的
    #   ffmpeg, 抢 CPU/磁盘互相拖慢, 甚至两边都失败。
    #   现在加一个 PID 锁文件(与作业库同目录): 锁里那个 PID 还活着 → 挡住新作业;
    #   那个 PID 已经死了(崩溃残留) → 自动接管。
    def _xlock_path(self) -> str:
        return os.path.join(os.path.dirname(self.db_file) or '.', 'tool_jobs.lock')

    def _xpid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:  # noqa: BLE001
            return False
        return True

    def _xlock_holder(self) -> int:
        """另一个还活着的客户端实例 PID(0 = 没有)。"""
        p = self._xlock_path()
        try:
            if not os.path.isfile(p):
                return 0
            with open(p, 'r', encoding='utf-8') as f:
                txt = (f.read() or '').strip()
            if not txt:
                return 0
            head = txt.split()[0]
            pid = int(head) if head.isdigit() else 0
            if pid and pid != os.getpid() and self._xpid_alive(pid):
                return pid
            return 0
        except Exception:  # noqa: BLE001
            return 0

    def _xlock_take(self) -> None:
        """占跨进程闸: 别的实例还在跑就抛 ToolError。"""
        holder = self._xlock_holder()
        if holder:
            raise ToolError('另一个客户端实例正在跑本地任务(PID %d), '
                            '请先关掉那个窗口再发起' % holder)
        p = self._xlock_path()
        try:
            with open(p, 'w', encoding='utf-8') as f:
                f.write('%d %s' % (os.getpid(), time.strftime('%Y-%m-%d %H:%M:%S')))
                f.flush()
                os.fsync(f.fileno())
        except Exception as e:  # noqa: BLE001 锁文件坏了不该挡住用户
            self._log('跨进程锁写入异常(忽略): %s' % e)

    def _xlock_release(self) -> None:
        p = self._xlock_path()
        try:
            if not os.path.isfile(p):
                return
            with open(p, 'r', encoding='utf-8') as f:
                txt = (f.read() or '').strip()
            head = txt.split()[0] if txt else ''
            pid = int(head) if head.isdigit() else 0
            if pid and pid != os.getpid():
                return          # 已经不是我们的锁了, 别删别人的
            os.remove(p)
        except Exception as e:  # noqa: BLE001
            self._log('跨进程锁释放异常(忽略): %s' % e)

    def _run_x(self, job: dict) -> None:
        """作业线程入口: 跑完(含异常)都要把跨进程锁放掉。"""
        try:
            self._run(job)
        finally:
            self._xlock_release()

    def _probe_source(self, params: dict):
        src = str(params.get('src') or '').strip()
        if not src:
            raise ToolError('请先选择视频文件')
        if not os.path.isfile(src):
            raise ToolError('文件不存在或已被移动: %s' % os.path.basename(src))
        ext = os.path.splitext(src)[1].lower()
        if ext not in VIDEO_EXTS and ext not in ('.mp3', '.wav', '.m4a', '.aac',
                                                 '.flac', '.ogg'):
            raise ToolError('不支持的文件格式「%s」' % ext)
        size = os.path.getsize(src)
        if size > MAX_SINGLE_GB * 1073741824:
            raise ToolError('文件实测 %s, 超过单文件 %dGB 上限'
                            % (_readable_size(size), MAX_SINGLE_GB))
        ffprobe = video_merge._locate('ffprobe')
        if not ffprobe:
            raise ToolError('客户端未内置 ffmpeg 组件, 请更新客户端后重试')
        try:
            probe = video_merge.probe_one(ffprobe, src)
        except video_merge.MergeError as e:
            # 纯音频文件走 ffprobe 视频探测会报"没有视频轨" —— 音频提取/文案提取允许纯音频
            if ext in ('.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'):
                probe = {'path': src, 'name': os.path.basename(src), 'size': size,
                         'dur': self._probe_audio_dur(ffprobe, src), 'w': 0, 'h': 0,
                         'fps': 0, 'sar': '', 'pix_fmt': '', 'vcodec': '',
                         'has_audio': True, 'acodec': '', 'sample_rate': 0,
                         'channels': 0}
            else:
                raise ToolError(str(e))
        return src, probe

    def _probe_audio_dur(self, ffprobe: str, path: str) -> float:
        try:
            proc = video_merge._popens(
                [ffprobe, '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=nw=1:nk=1', path],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            out, _ = proc.communicate(timeout=60)
            return round(float(out.decode('utf-8', 'ignore').strip() or 0), 3)
        except Exception:  # noqa: BLE001
            return 0.0

    def _validate_audio_src(self, probe: dict) -> None:
        if not probe.get('has_audio'):
            raise ToolError('该视频没有音频轨, 无法提取音频')

    def _audio_max_volume(self, ffmpeg: str, path: str):
        """volumedetect 实测最高音量(dB); 解析失败返回 None(不阻断作业)。

        取消感知: 进程挂到 self._proc(取消时能被杀掉), 前后各查一次取消标记 ——
        否则 volumedetect 跑满 900s, 界面一直显示"处理中"。
        """
        self._check_cancel()
        proc = video_merge._popens(
            [ffmpeg, '-hide_banner', '-nostdin', '-nostats', '-loglevel', 'info',
             '-i', path, '-vn', '-sn', '-dn', '-af', 'volumedetect',
             '-f', 'null', '-'],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with self._lock:
            self._proc = proc
        try:
            _, err = proc.communicate(timeout=900)
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        self._check_cancel()
        return _parse_max_volume(err.decode('utf-8', 'ignore'))

    def _require_ffmpeg(self) -> None:
        ff = video_merge._locate('ffmpeg')
        if not ff:
            raise ToolError('客户端未内置 ffmpeg 组件, 请更新客户端后重试')

    # ── 推送/落库小工具 ──
    def _emit(self, job: dict) -> None:
        try:
            self._push('tool_event', self._public(job))
        except Exception:  # noqa: BLE001 推送失败不影响作业本身
            pass

    @staticmethod
    def _public(job: dict) -> dict:
        return {k: job.get(k) for k in
                ('id', 'kind', 'name', 'src_file', 'params', 'status', 'progress',
                 'stage', 'result', 'error', 'created_at', 'finished_at')}

    def _update(self, job_id: int, **fields) -> None:
        sets = ','.join('%s=?' % k for k in fields)
        with self._conn() as c:
            c.execute('UPDATE tool_jobs SET %s WHERE id=?' % sets,
                      tuple(fields.values()) + (job_id,))

    def _step(self, job: dict, **fields) -> None:
        """进度/阶段推进: 落库 + 推送一次。"""
        self._update(job['id'], **fields)
        for k, v in fields.items():
            job[k] = v
        self._emit(job)

    def _check_cancel(self) -> None:
        if self._cancel_evt.is_set():
            raise _Canceled()

    @staticmethod
    def _stderr_tail(proc) -> str:
        try:
            return (proc.stderr.read() or b'').decode('utf-8', 'ignore')[-1500:]
        except Exception:  # noqa: BLE001
            return ''

    @staticmethod
    def _stderr_tail_file(f) -> str:
        """从 stderr 临时文件里取尾部 1500 字符(给用户看的 ffmpeg 报错)。"""
        try:
            f.seek(0)
            return (f.read() or b'').decode('utf-8', 'ignore')[-1500:]
        except Exception:  # noqa: BLE001
            return ''
        finally:
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass

    def _kill_tree(self, proc) -> None:
        whisper_asr.kill_tree(proc)

    def _pump_ffmpeg(self, proc, job, total: float, base_pct: float,
                     span_pct: float, stage: str) -> None:
        """读 ffmpeg -progress 管道 → 折算到 [base, base+span] → 落库+推送。"""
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
                pct = min(base_pct + span_pct - 0.2,
                          base_pct + span_pct * cur / total)
                pct = round(pct, 1)
                if pct >= last_pct + 1.0:
                    last_pct = pct
                    self._update(job['id'], progress=pct, stage=stage)
                    self._emit(dict(job, progress=pct, stage=stage))

    def _run_ffmpeg(self, job: dict, args: list, total: float, base_pct: float,
                    span_pct: float, stage: str, out_file: str,
                    cwd: str = '') -> str:
        """起 ffmpeg → 泵进度 → 校验产物 → 改名落位。

        args 最后一位是 ffmpeg 的输出目标: 先写成 <目标>.part, 成功后改名到 out_file。
        (pass1 产物=中间件时, out_file 传中间件路径; 正常作业传最终成品路径)
        失败抛 ToolError, 取消抛 _Canceled。返回最终产物路径。
        """
        target = args[-1]
        tmp = target + '.part'
        args = args[:-1] + [tmp]
        # stderr 走临时文件而不是 PIPE: 管道写满(约 64KB)会把 ffmpeg 卡死,
        # 长视频会停在某个 % 不动。跑完再读文件尾部拿报错。
        errf = tempfile.TemporaryFile(prefix='t15_ffmpeg_err_')
        try:
            try:
                proc = video_merge._popens(args, stdout=subprocess.PIPE,
                                           stderr=errf, cwd=cwd or None)
            except OSError as e:
                raise ToolError('无法启动 ffmpeg: %s' % e)
            with self._lock:
                self._proc = proc
            self._check_cancel_soft(proc)
            self._pump_ffmpeg(proc, job, total, base_pct, span_pct, stage)
            if self._cancel_evt.is_set():
                # 取消: 先杀进程树再读 stderr(避免读管道阻塞)
                self._kill_tree(proc)
            rc = proc.wait()
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        finally:
            stderr_tail = self._stderr_tail_file(errf)
        self._check_cancel()
        ok = rc == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 0
        if not ok:
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise ToolError('%s失败(ffmpeg 退出码 %d): %s'
                            % (stage.rstrip('…'), rc,
                               (stderr_tail.strip().splitlines() or ['无错误输出'])[-1][:300]))
        if os.path.normcase(os.path.abspath(tmp)) == \
                os.path.normcase(os.path.abspath(out_file)):
            return tmp                      # 产物即中间件(如 pass1 调色板), 不改名
        # 目标被占用(播放器没关)时自动改名避免覆盖失败
        final = out_file
        i = 2
        while os.path.exists(final):
            base, ext = os.path.splitext(out_file)
            final = '%s_%d%s' % (base, i, ext)
            i += 1
        os.replace(tmp, final)
        return final

    def _check_cancel_soft(self, proc) -> None:
        """取消落在"起进程→挂句柄"空窗里的兜底: cancel() 只置了事件没杀到进程。"""
        if self._cancel_evt.is_set():
            self._kill_tree(proc)

    def _finish_ok(self, job: dict, result: dict, stage: str) -> None:
        self._update(job['id'], status='done', progress=100, stage=stage,
                     result=json.dumps(result, ensure_ascii=False),
                     finished_at=_now(), error='')
        job = dict(job, status='done', progress=100, stage=stage, result=result,
                   finished_at=_now())
        files = result.get('files') or []
        self._log('作业 #%d 完成 kind=%s 产物=%s'
                  % (job['id'], job['kind'],
                     '; '.join('%s(%s)' % (os.path.basename(f.get('path') or ''),
                                           _readable_size(f.get('size') or 0))
                               for f in files) or '(无文件)'))
        self._emit(job)

    def _finish_canceled(self, job: dict) -> None:
        self._update(job['id'], status='canceled', stage='', finished_at=_now(),
                     error='已手动取消')
        job = dict(job, status='canceled', error='已手动取消', finished_at=_now())
        self._log('作业 #%d 已取消' % job['id'])
        self._emit(job)

    def _fail(self, job: dict, msg: str) -> None:
        self._log('作业 #%d 失败: %s' % (job['id'], msg))
        self._update(job['id'], status='failed', stage='', error=msg[:800],
                     finished_at=_now())
        job = dict(job, status='failed', error=msg[:800], finished_at=_now())
        with self._lock:
            self._active_id = 0
        self._emit(job)

    def _out_file(self, job: dict, sub: str, suffix: str) -> str:
        base = _safe_name(job['name']) or time.strftime('工具_%Y%m%d_%H%M%S')
        d = os.path.join(paths.downloads_dir(), sub)
        os.makedirs(d, exist_ok=True)
        cand = os.path.join(d, base + suffix)
        i = 2
        while os.path.exists(cand):
            cand = os.path.join(d, '%s_%d%s' % (base, i, suffix))
            i += 1
        return cand

    # ── 作业线程入口 ──
    def _run(self, job: dict) -> None:
        try:
            handler = getattr(self, '_run_%s' % job['kind'])
            handler(job)
        except _Canceled:
            with self._lock:
                self._proc = None
                self._active_id = 0
            self._finish_canceled(job)
        except (ToolError, whisper_asr.AsrError) as e:
            self._fail(job, str(e))
        except Exception as e:  # noqa: BLE001
            self._fail(job, '%s异常: %s: %s'
                       % (_KIND_CN.get(job['kind'], job['kind']),
                          e.__class__.__name__, e))
        finally:
            with self._lock:
                self._active_id = 0
                self._proc = None

    # ── 公共子阶段: 模型下载 + 音频提取 + whisper 转写 ──
    def _ensure_model(self, job, base_pct, span_pct):
        """模型缺失时先下载(占作业进度 [base, base+span]); 返回模型路径。"""
        if whisper_asr.model_ready():
            return whisper_asr.model_path()
        self._step(job, stage='下载识别模型(首次使用, 约 60MB)…', progress=base_pct)

        def cb(done, tot):
            pct = base_pct + span_pct * min(1.0, done / max(tot, 1))
            self._step(job, progress=round(pct, 1),
                       stage='下载识别模型 %s / %s'
                             % (_readable_size(done), _readable_size(tot)))

        # 下载在本作业线程直接跑(单并发闸已保证唯一); 取消经 cancel_evt 传播
        return whisper_asr.download_model(cb, self._cancel_evt)

    def _ensure_binary(self, job, base_pct, span_pct):
        """语音识别二进制缺失时先下载(2026-12-11 起随需下载, 不再随安装包分发)。

        占作业进度 [base, base+span]; 返回 cli 路径。
        """
        cli = whisper_asr.locate_cli()
        if cli:
            return cli
        self._step(job, stage='下载语音识别组件(首次使用, 约 70MB)…', progress=base_pct)

        def cb(done, tot):
            pct = base_pct + span_pct * min(1.0, done / max(tot, 1))
            self._step(job, progress=round(pct, 1),
                       stage='下载语音识别组件 %s / %s'
                             % (_readable_size(done), _readable_size(tot)))

        whisper_asr.download_binary(cb, self._cancel_evt)
        cli = whisper_asr.locate_cli()
        if not cli:
            raise ToolError('语音识别组件下载失败, 请检查网络后重试')
        return cli

    def _asr_run(self, job, probe, base_pct, asr_span, language):
        """whisper 转写公共段: 抽 wav → 转写 → 返回 {srt, txt, workdir, base}."""
        self._require_ffmpeg()
        ffmpeg = video_merge._locate('ffmpeg')
        # 先补二进制(随需下载), 再补模型 —— 两者都是首次使用时的一次性动作
        cli = self._ensure_binary(job, base_pct, asr_span * 0.12)
        pct_after_bin = base_pct + asr_span * 0.12
        model = self._ensure_model(job, pct_after_bin, asr_span * 0.18)
        pct_after_model = pct_after_bin + asr_span * 0.18
        workdir = paths.data_dir('tmp_tools')
        os.makedirs(workdir, exist_ok=True)
        base = 'asr_%d_%d' % (job['id'], int(time.time()))
        wav = os.path.join(workdir, base + '.wav')
        self._step(job, stage='提取音频轨…', progress=round(pct_after_model, 1))
        try:
            whisper_asr.extract_audio(ffmpeg, job['src_file'], wav)
        finally:
            self._check_cancel()
        out_base = os.path.join(workdir, base)
        self._step(job, stage='语音识别中…', progress=round(pct_after_model + 1, 1))

        def cb(p):
            pct = pct_after_model + 1 + asr_span * 0.78 * (p / 100.0)
            self._step(job, progress=round(min(pct, base_pct + asr_span - 0.2), 1),
                       stage='语音识别中 %d%%' % int(p))

        def set_proc(proc):
            with self._lock:
                self._proc = proc
            self._check_cancel_soft(proc)

        try:
            res = whisper_asr.transcribe(cli, model, wav, out_base,
                                         language=language, progress_cb=cb,
                                         cancel_evt=self._cancel_evt,
                                         set_proc=set_proc)
        finally:
            try:
                if os.path.isfile(wav):
                    os.remove(wav)
            except OSError:
                pass
        return res, workdir, base

    # ── 各类型执行器 ──
    def _run_model(self, job: dict) -> None:
        self._ensure_model(job, 0.0, 100.0)
        self._check_cancel()
        self._finish_ok(job, {'files': [], 'model': whisper_asr.model_path()},
                        '识别模型已就绪')

    def _run_audio(self, job: dict) -> None:
        p = job['params']
        fmt = str(p.get('fmt') or 'mp3').lower()
        if fmt not in AUDIO_OUT:
            raise ToolError('不支持的音频格式: %s' % fmt)
        bitrate = 256 if fmt == 'm4a' else max(64, min(320, int(p.get('bitrate') or 192)))
        ffmpeg = video_merge._locate('ffmpeg')
        out = self._out_file(job, 'tools', '_音频' + AUDIO_OUT[fmt][0])
        total = (job.get('result') or {}).get('probe', {}).get('dur') or 0
        final = self._run_ffmpeg(job, build_audio_cmd(ffmpeg, job['src_file'], out,
                                                      fmt, bitrate),
                                 total, 0, 95, '音频提取中…', out)
        self._check_cancel()
        self._step(job, progress=97, stage='音轨校验…')
        max_db = None
        try:
            max_db = self._audio_max_volume(ffmpeg, final)
        except _Canceled:
            raise
        except Exception:  # noqa: BLE001 校验失败不拦成品, 只跳过静音判定
            pass
        # 静音源: 产物照样保留(用户拿得到文件), 只在 result 里标 silent + 文案提示
        result, stage = build_audio_result(_file_entry(final), max_db)
        self._check_cancel()
        self._finish_ok(job, result, stage)

    def _run_mute(self, job: dict) -> None:
        probe = (job.get('result') or {}).get('probe') or {}
        ffmpeg = video_merge._locate('ffmpeg')
        out = self._out_file(job, 'tools', '_消音.mp4')
        total = probe.get('dur') or 0
        final = self._run_ffmpeg(job, build_mute_cmd(ffmpeg, job['src_file'], out,
                                                     probe.get('vcodec') or ''),
                                 total, 0, 100, '消音处理中…', out)
        self._check_cancel()
        self._finish_ok(job, {'files': [_file_entry(final)]}, '消音完成')

    def _run_compress(self, job: dict) -> None:
        p = job['params']
        # 档位/分辨率都走 resolve_*: 前端能选出来的值必须原样生效, 不被静默改写
        crf = resolve_crf(p.get('level') or 'mid')
        fmt = str(p.get('fmt') or 'mp4').lower()
        if fmt not in FORMATS + ('webm',):
            fmt = 'mp4'
        probe = (job.get('result') or {}).get('probe') or {}
        scale_h = resolve_scale_h(p.get('scale') or '', probe.get('h') or 0)
        ffmpeg = video_merge._locate('ffmpeg')
        out = self._out_file(job, 'tools', '_压缩.' + fmt)
        total = probe.get('dur') or 0
        final = self._run_ffmpeg(job, build_compress_cmd(ffmpeg, job['src_file'],
                                                         out, crf, fmt, scale_h),
                                 total, 0, 100, '压缩转码中…', out)
        self._check_cancel()
        self._finish_ok(job, {'files': [_file_entry(final)]}, '压缩完成')

    def _run_speed(self, job: dict) -> None:
        p = job['params']
        try:
            speed = float(p.get('speed') or 0)
        except (TypeError, ValueError):
            speed = 0
        if not SPEED_RANGE[0] <= speed <= SPEED_RANGE[1]:
            raise ToolError('倍速值需在 %.1f ~ %.1f 之间' % SPEED_RANGE)
        ffmpeg = video_merge._locate('ffmpeg')
        out = self._out_file(job, 'tools', '_倍速x%g.mp4' % speed)
        probe = (job.get('result') or {}).get('probe') or {}
        has_audio = bool(probe.get('has_audio'))
        note = speed_audio_note(probe)
        total = (probe.get('dur') or 0) / speed     # 转码时长≈源时长/倍速
        stage = ('倍速处理中(%gx, %s)…' % (speed, note) if note
                 else '倍速处理中(%gx)…' % speed)
        final = self._run_ffmpeg(job, build_speed_cmd(ffmpeg, job['src_file'],
                                                      out, speed, has_audio),
                                 total, 0, 100, stage, out)
        self._check_cancel()
        self._finish_ok(job, {'files': [_file_entry(final)]},
                        '倍速完成(%gx)' % speed)

    def _run_gif(self, job: dict) -> None:
        p = job['params']
        # 帧率/宽度走 resolve_*: 前端选的 16 帧 / 640px 必须原样生效
        fps = resolve_gif_fps(p.get('fps') or 10)
        width = resolve_gif_width(p.get('width') or 480)
        try:
            start = max(0.0, float(p.get('start') or 0))
            dur = max(0.0, float(p.get('dur') or 0))
        except (TypeError, ValueError):
            start, dur = 0.0, 0.0
        probe = (job.get('result') or {}).get('probe') or {}
        vdur = probe.get('dur') or 0
        if start and vdur and start >= vdur:
            raise ToolError('起始时间 %.1fs 超出视频时长 %.1fs' % (start, vdur))
        # 时长上限落在**实际转换跨度**上: dur=0(整条视频)时跨度 = 片长 - 起点,
        # 否则整条长视频会绕过上限, 手滑就怼出 GB 级动图
        real_span = resolve_gif_span(dur, vdur, start)
        dur_arg = real_span if dur > 0 else 0.0     # ffmpeg -t(0 = 到片尾)
        ffmpeg = video_merge._locate('ffmpeg')
        out = self._out_file(job, 'tools', '.gif')
        workdir = paths.data_dir('tmp_tools')
        os.makedirs(workdir, exist_ok=True)
        palette = os.path.join(workdir, 'pal_%d.png' % job['id'])
        span = real_span if real_span > 0 else 0.1
        try:
            p1, p2 = build_gif_cmd(ffmpeg, job['src_file'], out, palette,
                                   fps, width, start, dur_arg)
            self._run_ffmpeg(job, p1, span, 0, 30, '生成调色板…', palette)
            self._check_cancel()
            final = self._run_ffmpeg(job, p2, span, 30, 70, '转GIF中…', out)
        finally:
            try:
                if os.path.isfile(palette):
                    os.remove(palette)
            except OSError:
                pass
        self._check_cancel()
        self._finish_ok(job, {'files': [_file_entry(final)]}, 'GIF 已生成')

    def _run_slice(self, job: dict) -> None:
        p = job['params']
        mode = str(p.get('mode') or 'count').lower()
        probe = (job.get('result') or {}).get('probe') or {}
        dur = probe.get('dur') or 0
        if dur <= 0:
            raise ToolError('读不到视频时长, 无法切片')
        segs = plan_slices(dur, mode,
                           int(p.get('seg_count') or 0),
                           float(p.get('seg_len') or 0),
                           p.get('custom') or [])
        accurate = bool(p.get('accurate'))
        ffmpeg = video_merge._locate('ffmpeg')
        base = _safe_name(job['name']) or 'slice'
        out_dir = os.path.join(paths.downloads_dir(), 'slices',
                               'slice_%d_%s' % (job['id'], base))
        os.makedirs(out_dir, exist_ok=True)
        files = []
        n = len(segs)
        for i, seg in enumerate(segs):
            self._check_cancel()
            stage = '切片 %d/%d · %s → %s' % (i + 1, n,
                                              _fmt_ts(seg['start']),
                                              _fmt_ts(seg['start'] + seg['dur']))
            pct0 = 100.0 * i / n
            out = os.path.join(out_dir, '%s_%02d.mp4' % (base, i + 1))
            final = self._run_ffmpeg(job, build_slice_cmd(ffmpeg, job['src_file'],
                                                          out, seg['start'],
                                                          seg['dur'], accurate),
                                     seg['dur'], pct0, 100.0 / n, stage, out)
            files.append(_file_entry(final, tag='第%d段' % (i + 1)))
        self._check_cancel()
        self._finish_ok(job, {'files': files, 'dir': out_dir,
                              'segs': [{'start': round(s['start'], 2),
                                        'dur': round(s['dur'], 2)} for s in segs]},
                        '切片完成(%d 段)' % n)

    def _run_subtitle(self, job: dict) -> None:
        p = job['params']
        language = str(p.get('language') or 'zh')
        burn = bool(p.get('burn'))
        probe = (job.get('result') or {}).get('probe') or {}
        res, workdir, base = self._asr_run(job, probe, 0.0, 70.0, language)
        self._check_cancel()
        # SRT 落 downloads/subtitles/
        srt_out = self._out_file(job, 'subtitles', '.srt')
        shutil.copy2(res['srt'], srt_out)
        files = [_file_entry(srt_out)]
        result = {'files': files, 'text': _srt_to_text(res['srt'])}
        pct = 72.0
        self._step(job, stage='字幕已生成', progress=pct)
        if burn:
            self._require_ffmpeg()
            if not (probe.get('w') and probe.get('h')):
                burn = False           # 纯音频: 无画面可烧, 降级只出字幕文件
                result['burn_skipped'] = '该文件没有视频画面, 已跳过烧录'
            caps = video_merge.ffmpeg_caps(video_merge._locate('ffmpeg'))
            if burn and not caps['subtitles']:
                burn = False
                result['burn_skipped'] = '当前 ffmpeg 缺少字幕滤镜, 已跳过烧录'
        if burn:
            # srt 复制进工作目录改安全名(cwd 模式, 与拼接一键成片同口径)
            sub_local = os.path.join(workdir, base + '.srt')
            shutil.copy2(res['srt'], sub_local)
            out = self._out_file(job, 'tools', '_sub.mp4')
            h = probe.get('h') or 720
            font_size = max(14, round(SUB_SIZES.get(str(p.get('size') or 'mid')
                                                    or 'mid', 22) * h / 720.0))
            final = self._run_ffmpeg(job, build_burn_cmd(video_merge._locate('ffmpeg'),
                                                         job['src_file'], out,
                                                         os.path.basename(sub_local),
                                                         font_size),
                                     probe.get('dur') or 0, pct, 27.0,
                                     '字幕烧录中…', out, cwd=workdir)
            files.append(_file_entry(final))
            result['burned'] = str(final)
            self._step(job, stage='字幕烧录完成', progress=99)
        self._check_cancel()
        self._finish_ok(job, result, '字幕完成')

    def _run_copy(self, job: dict) -> None:
        p = job['params']
        language = str(p.get('language') or 'zh')
        probe = (job.get('result') or {}).get('probe') or {}
        res, workdir, base = self._asr_run(job, probe, 0.0, 96.0, language)
        self._check_cancel()
        text = _txt_to_copy(res['txt'] or _srt_to_text(res['srt']))
        if not text.strip():
            raise ToolError('没有识别到人声内容(视频可能没有说话)')
        txt_out = self._out_file(job, 'copy', '.txt')
        with open(txt_out, 'w', encoding='utf-8') as f:
            f.write(text + '\n')
        self._check_cancel()
        self._finish_ok(job, {'files': [_file_entry(txt_out)], 'text': text},
                        '文案提取完成')


def _file_entry(path: str, tag: str = '') -> dict:
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    return {'path': path, 'name': os.path.basename(path), 'size': size,
            'tag': tag or ''}


_SRT_TS_RE = re.compile(r'^\d{2}:\d{2}:\d{2}[.,]\d{3}\s*-->')


def _srt_to_text(srt_path: str) -> str:
    """SRT → 纯文本(去序号/时间轴, 按字幕行拼接)。"""
    lines = []
    try:
        with open(srt_path, 'r', encoding='utf-8', errors='ignore') as f:
            for raw in f:
                ln = raw.strip()
                if not ln or _SRT_TS_RE.match(ln) or ln.isdigit():
                    continue
                lines.append(ln)
    except OSError:
        return ''
    return '\n'.join(lines)


def _txt_to_copy(text: str) -> str:
    """转写文本整理为文案: 合并换行成段落(whisper 输出常一行一句, 直排可读性差)。"""
    parts = [ln.strip() for ln in str(text or '').splitlines() if ln.strip()]
    buf, para, count = [], [], 0
    for ln in parts:
        para.append(ln)
        count += len(ln)
        if count >= 120:              # 约 3~4 句合一段, 保持文案可读节奏
            buf.append(''.join(para))
            para, count = [], 0
    if para:
        buf.append(''.join(para))
    return '\n\n'.join(buf)

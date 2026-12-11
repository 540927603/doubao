# -*- coding: utf-8 -*-
"""短剧二创引擎(2026-12-11)—— 竞品 drama-worker.js 的 Python 移植。

做的是同一件事: 把一整部短剧的 N 集原片自动挑出「高光剧情段」拼成成片,
再套一层二创滤镜(调色 / 噪点 / 几何微变形 / 暗角 / 贴纸 / BGM)做出多个
「看起来不一样」的版本, 用于矩阵分发去重。

与竞品的有意差别:
- 竞品把音频特征(rms/flux/music/f0)算出来发给服务端 LLM 打分, 选段完全依赖
  服务端。本移植改成**本地启发式选段**(台词密度 + 静音边界 + 场景起点),
  不依赖服务端也能跑; 有 LLM 口子时(LLM_SPAN_PROMPT)可走模型精挑。
- 竞品用纯 JS FFT 算频谱指纹。本移植直接用 ffmpeg 原生能力:
  silencedetect 给静音区间, 波形相关给片头回顾, 不做纯 Python FFT
  (慢且收益低 —— numpy 不进包, 纯 Python FFT 跑不动)。

流水线(与竞品同构):
  scan → silence → recap(片头回顾) → asr(台词, 可选) → score(选段)
       → snap(吸附静音边界) → cut(切片拼接) → remix(二创版)

全部走 ffmpeg/ffprobe + 本机 whisper, 不上传素材。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

# ── 常量 ──────────────────────────────────────────────────────────
VIDEO_EXTS = ('.mp4', '.mkv', '.ts', '.mov', '.avi', '.flv', '.m4v', '.webm',
              '.wmv', '.rmvb', '.rm', '.mpg', '.mpeg', '.m2ts', '.mts', '.3gp',
              '.vob', '.f4v', '.asf', '.ogv')

# 选段参数默认值
DEF_COUNT = 3
DEF_MIN_SEC = 60
DEF_MAX_SEC = 300
DEF_MAX_OVERLAP = 1
DEF_SNAP_SHIFT = 1.2        # 边界最多往静音中心挪几秒
DEF_EDGE_TOL = 1.5          # 距片头/片尾多少秒内直接算边界
DEF_SILENCE_DB = -40        # 静音判定阈值(dB)
DEF_SILENCE_MIN = 0.25      # 最短静音段(秒)
RECAP_TAIL_SEC = 15         # 上一集尾部取多少秒找回顾
RECAP_HEAD_SEC = 10         # 本集头部取多少秒
RECAP_MIN_SEC = 1.0
RECAP_MAX_SEC = 8.0
RECAP_R_THR = 0.88          # 波形相关阈值
MAX_STICKERS = 3

# 二创预设(与竞品同档位): 轻度=只改像素与色彩 / 标准=加几何微变形 / 强力=加暗角锐化
REMIX_PRESETS = {
    'light': dict(crop_pct=0.0, perspective=False, darken=0.03, eq_contrast=1.06,
                  eq_brightness=0.02, eq_saturation=1.08, warm=0.0, filt='none',
                  noise=5, unsharp=0.0, vignette=0.0, out_height=1080),
    'standard': dict(crop_pct=0.5, perspective=True, darken=0.03, eq_contrast=1.06,
                     eq_brightness=0.02, eq_saturation=1.08, warm=0.0, filt='none',
                     noise=5, unsharp=0.0, vignette=0.0, out_height=1080),
    'strong': dict(crop_pct=0.75, perspective=True, darken=0.03, eq_contrast=1.10,
                   eq_brightness=0.02, eq_saturation=1.10, warm=0.0, filt='none',
                   noise=7, unsharp=0.9, vignette=0.01, out_height=1080),
}

# 13 种调色滤镜(与竞品同款档位)
REMIX_FILTERS = {
    'none': [],
    'film': ['curves=all=\'0/0.03 0.25/0.23 0.75/0.78 1/0.97\'',
             'colorchannelmixer=rr=0.96:gg=1.02:bb=0.96'],
    'cool': ['colortemperature=temperature=8000',
             'colorbalance=rs=-0.06:bs=0.10'],
    'warm': ['colortemperature=temperature=4200',
             'colorbalance=rs=0.10:bs=-0.06'],
    'contrast': ['eq=contrast=1.25:saturation=1.05'],
    'soft': ['gblur=sigma=1.2', 'eq=brightness=0.03'],
    'hk': ['colorchannelmixer=rr=0.95:gg=1.0:bb=1.08',
           'eq=saturation=0.9:contrast=1.15'],
    'jp': ['eq=saturation=1.12:brightness=0.03', 'colorbalance=rs=0.04:gs=0.02:bs=-0.04'],
    'gray': ['hue=s=0', 'eq=contrast=1.1'],
    'gold': ['colorbalance=rs=0.14:gs=0.04:bs=-0.12',
             'eq=saturation=1.1:contrast=1.12'],
    'cyber': ['eq=saturation=1.35:contrast=1.2',
              'colorchannelmixer=rr=0.9:gg=1.0:bb=1.12',
              'noise=alls=4:allf=t+u'],
    'faded': ['eq=contrast=0.88:saturation=0.75:brightness=0.04'],
    'night': ['eq=brightness=-0.06:saturation=0.8:contrast=1.15',
              'colorbalance=rs=-0.08:gs=-0.04:bs=0.12'],
    'sunset': ['colortemperature=temperature=6200',
               'colorbalance=rs=0.14:gs=0.02:bs=-0.08'],
}


class DramaError(Exception):
    """二创引擎的可读错误(直接给用户看)。"""


# ── 中文数字 ──────────────────────────────────────────────────────
_CN_DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
              '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
_CN_UNITS = {'十': 10, '百': 100}


def cn2int(text: str) -> int:
    """中文数字转 int: 三 → 3, 十二 → 12, 二十三 → 23, 一百零五 → 105。

    段内用 section 累计(十/百), 段满百进 total; 「零」只表示空位不占位。
    """
    s = str(text or '').strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    total = section = number = 0
    for ch in s:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            if number == 0:
                number = 1          # 十二 → 十(=10)
            section += number * unit
            number = 0
        elif ch == '万':
            total = (total + section) * 10000
            section = 0
            number = 0
        else:
            return 0
    return total + section + number


_RX_CN = re.compile(r'第\s*([0-9]{1,4}|[零〇一二两三四五六七八九十百]{1,5})\s*[集话話期回]')
_RX_EP = re.compile(r'(?:^|[^a-z])(?:ep|e)[\s._-]{0,3}([0-9]{1,4})(?![0-9])', re.I)
_RX_NUM_JI = re.compile(r'([0-9]{1,4})\s*[集话話期回]')
_RX_ANY = re.compile(r'(?<![0-9])([0-9]{1,4})(?![0-9])')


def parse_episode_index(name: str):
    """从文件名解析集号。解析不出返回 None。"""
    base = os.path.splitext(os.path.basename(str(name or '')))[0]
    m = _RX_CN.search(base)
    if m:
        v = cn2int(m.group(1))
        if v > 0:
            return v
    m = _RX_EP.search(base)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    m = _RX_NUM_JI.search(base)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    m = _RX_ANY.search(base)
    if m:
        v = int(m.group(1))
        # 排除 4K / 1080P 这类规格数字和年份
        tail = base[m.end():m.end() + 1]
        if tail and tail.lower() in ('k', 'p', 'i'):
            return None
        if 1900 <= v <= 2099:
            return None
        return v if v > 0 else None
    return None


def _natural_key(text: str):
    """自然排序: 数字段按数值比, 其余按字典序。"""
    parts = re.split(r'(\d+)', str(text or ''))
    return [int(p) if p.isdigit() else p.lower() for p in parts]


# ── ffmpeg / ffprobe ─────────────────────────────────────────────
def _app_root() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bundled_candidates(tool: str) -> list:
    names = {'ffmpeg': ('ffmpeg.exe', 'ffmpeg'),
             'ffprobe': ('ffprobe.exe', 'ffprobe')}[tool]
    out = []
    override = os.environ.get('DOUBAO_FFMPEG', '').strip()
    if override:
        if os.path.isfile(override):
            out.append(override)
        else:
            out.append(os.path.join(override, names[0]))
            out.append(os.path.join(override, names[1]))
    root = _app_root()
    out.append(os.path.join(root, 'ffmpeg', names[0]))
    out.append(os.path.join(root, 'ffmpeg', names[1]))
    if getattr(sys, 'frozen', False):
        base = getattr(sys, '_MEIPASS', '')
        if base:
            out.append(os.path.join(base, 'ffmpeg', names[0]))
            out.append(os.path.join(base, 'ffmpeg', names[1]))
    return out


def locate(tool: str) -> str:
    """ffmpeg / ffprobe 绝对路径(找不到返回空串)。"""
    for p in _bundled_candidates(tool):
        if p and os.path.isfile(p):
            return p
    return shutil.which(tool) or ''


def tools_ok() -> dict:
    ff, fp = locate('ffmpeg'), locate('ffprobe')
    ok = bool(ff) and bool(fp)
    return {'ffmpeg': ff, 'ffprobe': fp, 'ok': ok,
            'msg': '' if ok else '客户端未内置 ffmpeg 组件, 请更新到新版本后再使用短剧二创'}


def _popen(args, **kw):
    if sys.platform == 'win32':
        kw.setdefault('creationflags', getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return subprocess.Popen(args, **kw)


def _run(args, timeout=120):
    try:
        p = _popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
        return -9, b'', b'timeout'
    except Exception as e:  # noqa: BLE001
        return -1, b'', str(e).encode('utf-8', 'ignore')


def _tail(err: bytes, n=400) -> str:
    return err.decode('utf-8', 'ignore')[-n:].strip()


# ── 1) 扫集 ──────────────────────────────────────────────────────
def probe_video(ffprobe: str, path: str) -> dict:
    """ffprobe 单文件: 时长/宽高/帧率/编码/码率。"""
    args = [ffprobe, '-v', 'error', '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height,r_frame_rate,codec_name:'
                             'format=duration,bit_rate',
            '-of', 'json', path]
    rc, out, err = _run(args, timeout=40)
    if rc != 0:
        raise DramaError('读取失败 %s: %s' % (os.path.basename(path), _tail(err, 120)))
    try:
        data = json.loads(out.decode('utf-8', 'ignore') or '{}')
    except Exception:  # noqa: BLE001
        raise DramaError('解析失败 %s' % os.path.basename(path))
    st = (data.get('streams') or [{}])[0]
    fmt = data.get('format') or {}
    fps = 0.0
    rf = str(st.get('r_frame_rate') or '')
    if '/' in rf:
        a, b = rf.split('/', 1)
        try:
            fps = round(float(a) / float(b), 3) if float(b) else 0.0
        except Exception:  # noqa: BLE001
            fps = 0.0
    try:
        dur = float(fmt.get('duration') or 0)
    except Exception:  # noqa: BLE001
        dur = 0.0
    try:
        br = int(fmt.get('bit_rate') or 0)
    except Exception:  # noqa: BLE001
        br = 0
    return {'dur': dur, 'w': int(st.get('width') or 0), 'h': int(st.get('height') or 0),
            'fps': fps, 'codec': str(st.get('codec_name') or ''), 'bitrate': br}


def scan_episodes(src_dir: str, ffprobe: str = '') -> dict:
    """扫一层目录里的分集视频, 解析集号排序去重。

    返回 {'ok', 'items':[{idx,name,path,dur,w,h,fps,codec,mb}], 'warnings':[...],
           'msg'}。只扫本层(不递归子目录) —— 短剧素材通常是"一集一个文件"平铺。
    """
    src_dir = str(src_dir or '')
    if not os.path.isdir(src_dir):
        return {'ok': False, 'msg': '不是目录: %s' % src_dir, 'items': [], 'warnings': []}
    if not ffprobe:
        ffprobe = locate('ffprobe')
    if not ffprobe:
        return {'ok': False, 'msg': '缺少 ffprobe, 无法扫描素材', 'items': [], 'warnings': []}
    try:
        names = os.listdir(src_dir)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'msg': '目录读取失败: %s' % e, 'items': [], 'warnings': []}
    files = [n for n in names
             if not n.startswith('.') and not n.startswith('~$')
             and os.path.splitext(n)[1].lower() in VIDEO_EXTS
             and os.path.isfile(os.path.join(src_dir, n))]
    if not files:
        subs = [n for n in names if os.path.isdir(os.path.join(src_dir, n))]
        if subs:
            return {'ok': False, 'items': [], 'warnings': [],
                    'msg': '这个文件夹里没有视频, 只有 %d 个子文件夹。'
                           '请选中视频所在的那一层。' % len(subs)}
        return {'ok': False, 'items': [], 'warnings': [],
                'msg': '目录里没有可识别的视频文件(支持 %s)'
                       % ' '.join(VIDEO_EXTS[:6])}
    warnings = []
    parsed = []
    for n in files:
        idx = parse_episode_index(n)
        parsed.append({'idx': idx, 'name': n, 'path': os.path.join(src_dir, n)})
    # 有集号的按集号排, 没集号的接在后面
    with_idx = [p for p in parsed if p['idx']]
    without = [p for p in parsed if not p['idx']]
    with_idx.sort(key=lambda p: (p['idx'], _natural_key(p['name'])))
    seen = {}
    ordered = []
    for p in with_idx:
        if p['idx'] in seen:
            warnings.append('集号 %d 重复, 已跳过 %s(保留 %s)'
                            % (p['idx'], p['name'], seen[p['idx']]))
            continue
        seen[p['idx']] = p['name']
        ordered.append(p)
    last = max(seen) if seen else 0
    for p in without:
        last += 1
        p['idx'] = last
        ordered.append(p)
    items = []
    for p in ordered:
        try:
            info = probe_video(ffprobe, p['path'])
        except Exception as e:  # noqa: BLE001 单集读不出就跳过, 不拦整批
            warnings.append('读不出已跳过: %s (%s)' % (p['name'], e))
            continue
        try:
            mb = os.path.getsize(p['path']) / 1048576.0
        except Exception:  # noqa: BLE001
            mb = 0.0
        p.update(info)
        p['mb'] = round(mb, 1)
        items.append(p)
    if not items:
        return {'ok': False, 'items': [], 'warnings': warnings,
                'msg': '本层扫到 %d 个视频文件, 但全部读取失败' % len(files)}
    return {'ok': True, 'items': items, 'warnings': warnings,
            'msg': '', 'total_sec': round(sum(i['dur'] for i in items), 1)}


# ── 2) 静音检测(ffmpeg silencedetect) ──────────────────────────
_RX_SIL_START = re.compile(r'silence_start:\s*(-?[\d.]+)')
_RX_SIL_END = re.compile(r'silence_end:\s*([\d.]+)')


def detect_silence(ffmpeg: str, path: str, noise_db: int = DEF_SILENCE_DB,
                   min_dur: float = DEF_SILENCE_MIN) -> list:
    """返回静音区间列表 [(start, end)]。ffmpeg 原生 silencedetect, 不用自己做 FFT。"""
    args = [ffmpeg, '-hide_banner', '-nostats', '-nostdin', '-i', path,
            '-af', 'silencedetect=noise=%ddB:d=%.2f' % (int(noise_db), float(min_dur)),
            '-f', 'null', '-']
    rc, _out, err = _run(args, timeout=900)
    if rc not in (0, -9):
        return []
    txt = err.decode('utf-8', 'ignore')
    starts = [float(x) for x in _RX_SIL_START.findall(txt)]
    ends = [float(x) for x in _RX_SIL_END.findall(txt)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else s
        if e > s:
            out.append((round(s, 2), round(e, 2)))
    return out


# ── 3) 片头回顾检测(波形相关) ──────────────────────────────────
def _pcm_window(ffmpeg: str, path: str, start: float, dur: float,
                rate: int = 8000) -> bytes:
    """取一段 8kHz 单声道 PCM(裸 s16le)。"""
    args = [ffmpeg, '-hide_banner', '-nostats', '-nostdin',
            '-ss', '%.3f' % max(0.0, start), '-t', '%.3f' % max(0.1, dur),
            '-i', path, '-vn', '-ac', '1', '-ar', str(rate),
            '-f', 's16le', '-']
    rc, out, _err = _run(args, timeout=120)
    if rc != 0:
        return b''
    return out


def _pearson(a, b) -> float:
    """两组等长样本的皮尔逊相关系数。"""
    n = len(a)
    if n < 16 or n != len(b):
        return 0.0
    sa = sb = 0.0
    for i in range(n):
        sa += a[i]
        sb += b[i]
    ma, mb = sa / n, sb / n
    num = den1 = den2 = 0.0
    for i in range(n):
        x = a[i] - ma
        y = b[i] - mb
        num += x * y
        den1 += x * x
        den2 += y * y
    if den1 <= 0 or den2 <= 0:
        return 0.0
    return num / ((den1 ** 0.5) * (den2 ** 0.5))


def detect_recap(ffmpeg: str, prev_path: str, cur_path: str,
                 prev_dur: float) -> dict:
    """检测本集开头是不是上一集结尾的「片头回顾」。

    做法: 取上一集尾 15s 与本集头 10s 的 8kHz 单声道波形, 在 1~8s 的候选长度上
    找相关系数最高的; 超过阈值就判定是回顾, trim_sec = 该长度。
    返回 {'trim_sec', 'conf', 'silent'}。
    """
    if not prev_path or not cur_path:
        return {'trim_sec': 0.0, 'conf': 0.0, 'silent': False}
    tail_len = min(RECAP_TAIL_SEC, max(0.0, prev_dur))
    head_len = RECAP_HEAD_SEC
    # 候选回顾长度上限随素材长度自适应(短素材也能检, 不是死守 8 秒)
    max_recap = min(RECAP_MAX_SEC, tail_len - 1.0, head_len - 0.5)
    if max_recap < RECAP_MIN_SEC:
        return {'trim_sec': 0.0, 'conf': 0.0, 'silent': False}
    prev_pcm = _pcm_window(ffmpeg, prev_path, max(0.0, prev_dur - tail_len), tail_len)
    cur_pcm = _pcm_window(ffmpeg, cur_path, 0.0, head_len)
    if len(prev_pcm) < 4096 or len(cur_pcm) < 4096:
        return {'trim_sec': 0.0, 'conf': 0.0, 'silent': False}
    rate = 8000
    prev = prev_pcm[-((len(prev_pcm) // 2) * 2):]
    cur = cur_pcm[-((len(cur_pcm) // 2) * 2):]
    best_r, best_len = 0.0, 0.0
    step = 0.1
    L = RECAP_MIN_SEC
    while L <= max_recap + 1e-6:
        n = int(L * rate) * 2
        if n > len(prev) or n > len(cur):
            break
        a = prev[-n:]
        b = cur[:n]
        # 转成 int16 样本序列(纯 Python 列表太慢, 用 array)
        import array
        av = array.array('h')
        av.frombytes(a)
        bv = array.array('h')
        bv.frombytes(b)
        r = _pearson(av, bv)
        if r > best_r:
            best_r, best_len = r, L
        L += step
    if best_r < RECAP_R_THR:
        return {'trim_sec': 0.0, 'conf': round(best_r, 3), 'silent': False}
    # 回顾段是不是静音(是的话说明是静帧回顾, 不值得 trim)
    rms = _pcm_rms(cur[:int(best_len * rate) * 2])
    if rms < 0.02:
        return {'trim_sec': 0.0, 'conf': round(best_r, 3), 'silent': True}
    return {'trim_sec': round(best_len, 1), 'conf': round(best_r, 3), 'silent': False}


def _pcm_rms(pcm: bytes) -> float:
    import array
    a = array.array('h')
    a.frombytes(pcm[-((len(pcm) // 2) * 2):])
    if not a:
        return 0.0
    s = 0.0
    for v in a:
        s += float(v) * float(v)
    return (s / len(a)) ** 0.5 / 32768.0


def detect_all_recaps(ffmpeg: str, items: list) -> dict:
    """对整批集数做片头回顾检测, 汇总成一个"统一 trim"计划。

    返回 {'verdict': none|uniform|sporadic, 'mode_trim', 'conf_rate', 'items': [...]}。
    """
    per = []
    for i in range(1, len(items)):
        prev, cur = items[i - 1], items[i]
        r = detect_recap(ffmpeg, prev['path'], cur['path'], prev.get('dur') or 0)
        r['ep'] = cur['idx']
        per.append(r)
    hits = [r for r in per if r['trim_sec'] > 0]
    rate = (len(hits) / float(len(per))) if per else 0.0
    verdict = 'none'
    mode_trim = 0.0
    if rate >= 0.8:
        verdict = 'uniform'
        if hits:
            s = sorted(r['trim_sec'] for r in hits)
            mode_trim = s[len(s) // 2]
    elif rate >= 0.2:
        verdict = 'sporadic'
    return {'verdict': verdict, 'mode_trim': round(mode_trim, 1),
            'conf_rate': round(rate, 3), 'items': per}


# ── 4) 台词(ASR, 可选) ────────────────────────────────────────
def transcribe(ffmpeg: str, wav_out: str, out_base: str,
               progress_cb=None) -> list:
    """用本机 whisper 转写, 返回 [{start, end, text}]。

    whisper_asr 产出 SRT, 这里解析成段。没装 whisper / 失败 → 返回空列表
    (选段退化成纯静音启发式, 不阻断)。
    """
    try:
        from . import whisper_asr
    except Exception:  # noqa: BLE001 相对导入失败(单文件跑)
        try:
            import whisper_asr  # type: ignore
        except Exception:  # noqa: BLE001
            return []
    cli = ''
    model = ''
    try:
        cli = whisper_asr.locate_cli()
        model = whisper_asr.model_path()
        if not cli:
            # 2026-12-11: 二进制随需下载, 缺就现下(失败不阻断, 选段退化成纯静音启发式)
            cli = whisper_asr.ensure_binary()
    except Exception:  # noqa: BLE001
        try:
            import whisper_asr  # type: ignore
            cli = whisper_asr.locate_cli()
            model = whisper_asr.model_path()
        except Exception:  # noqa: BLE001
            return []
    if not cli or not model or not os.path.isfile(model):
        return []
    try:
        res = whisper_asr.transcribe(cli, model, wav_out, out_base)
    except Exception:  # noqa: BLE001
        return []
    srt = (res or {}).get('srt') or ''
    if not srt or not os.path.isfile(srt):
        return []
    return parse_srt(srt)


_RX_SRT_TIME = re.compile(r'(\d+):(\d+):(\d+)[,.](\d+)')


def parse_srt(srt_path: str) -> list:
    """SRT → [{start, end, text}](秒)。"""
    try:
        with open(srt_path, 'r', encoding='utf-8-sig', errors='ignore') as f:
            txt = f.read()
    except Exception:  # noqa: BLE001
        return []
    out = []
    blocks = re.split(r'\n\s*\n', txt)
    for b in blocks:
        m = re.search(r'(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)', b)
        if not m:
            continue
        lines = [ln.strip() for ln in b.splitlines()]
        ti = 0
        for i, ln in enumerate(lines):
            if '-->' in ln:
                ti = i
                break
        text = ' '.join(lines[ti + 1:]).strip()
        if not text:
            continue
        out.append({'start': _srt_sec(m.group(1)), 'end': _srt_sec(m.group(2)),
                    'text': text})
    return out


def _srt_sec(ts: str) -> float:
    h, mi, rest = ts.split(':')
    s, ms = re.split(r'[,.]', rest)
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms) / 1000.0


# ── 5) 选段(本地启发式) ───────────────────────────────────────
def _merge_gaps(intervals: list, merge_gap: float = 1.5) -> list:
    """把区间按 gap 合并(间隔 ≤ merge_gap 的并成一段)。"""
    out = []
    for s, e in sorted(intervals or []):
        if out and s - out[-1][1] <= merge_gap:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return [(s, e) for s, e in out if e - s >= 1.0]


def _busy_segments(dur: float, silences: list, merge_gap: float = 1.5) -> list:
    """把静音区间的补集切成"有戏"的连续段。"""
    busy = []
    cur = 0.0
    for s, e in sorted(silences or []):
        if s > cur:
            busy.append((cur, min(s, dur)))
        cur = max(cur, e)
    if cur < dur:
        busy.append((cur, dur))
    return _merge_gaps(busy, merge_gap)


def score_spans(items: list, silences_map: dict, count: int = DEF_COUNT,
                min_sec: int = DEF_MIN_SEC, max_sec: int = DEF_MAX_SEC,
                segments_map: dict = None) -> list:
    """本地启发式选段。

    打分口径: 台词密度(非静音占比)× 长度甜度(接近 min~max 区间中值加分)
              × 起点加成(开头紧跟静音 = 场景起点, 切出来更像完整一场戏)。
    segments_map 有 ASR 台词时, 台词密度按"有台词的秒数占比"算, 更准。
    """
    segments_map = segments_map or {}
    cands = []
    for it in items:
        sil = silences_map.get(it['idx']) or []
        busy = _busy_segments(it.get('dur') or 0, sil)
        # 有 ASR 台词时改用"有人在说话"的时间轴(不是静音的补集 —— 那是反的:
        # 台词区间本身就是有戏的地方, 补集恰好是没人说话的空档)
        segs = segments_map.get(it['idx']) or []
        if segs:
            talk = [(float(sg['start']), float(sg['end'])) for sg in segs]
            talk = [(s, e) for s, e in talk if e > s]
            busy = _merge_gaps(talk, 1.5)
        for a, b in busy:
            cands.append({'ep': it['idx'], 'a': a, 'b': b,
                          'path': it['path'], 'dur': it.get('dur') or 0})
    # 组窗: 从每个 busy 段起, 往后(可跨集)凑够 min_sec
    wins = []
    for i, c in enumerate(cands):
        segs = cands[i:]
        total = 0.0
        parts = []
        for s in segs:
            take = s['b'] - s['a']
            if total + take > max_sec and parts:
                break
            take = min(take, max_sec - total)
            if take <= 0:
                break
            parts.append({'ep': s['ep'], 'a': s['a'], 'b': s['a'] + take,
                          'path': s['path'], 'dur': s['dur']})
            total += take
            if total >= min_sec:
                break
        if not parts or total < min_sec:
            continue
        # 长度甜度: 满 min 最好, 超 max 反而扣
        sweet = 1.0 - abs(total - min_sec) / float(max(1, max_sec - min_sec)) * 0.3
        # 起点加成: 起点紧跟一段静音(场景边界)
        start_bonus = 1.0
        first = parts[0]
        sil = silences_map.get(first['ep']) or []
        for s, e in sil:
            if abs(e - first['a']) <= 1.0:
                start_bonus = 1.15
                break
        # 台词密度加成(有 ASR 时): 有人在说话的地方才是高光。
        # 没装 whisper 时没有这一步, 退化成纯静音启发式。
        talk = 0.0
        for p in parts:
            for sg in (segments_map.get(p['ep']) or []):
                lo = max(p['a'], float(sg['start']))
                hi = min(p['b'], float(sg['end']))
                if hi > lo:
                    talk += hi - lo
        talk_ratio = min(1.0, talk / max(1.0, total))
        talk_bonus = 1.0 + 0.5 * talk_ratio
        wins.append({'parts': parts, 'total': round(total, 1),
                     'score': round(max(0.05, sweet * start_bonus * talk_bonus), 3),
                     'talk_ratio': round(talk_ratio, 3),
                     'start_ep': parts[0]['ep'], 'start_sec': round(parts[0]['a'], 2),
                     'end_ep': parts[-1]['ep'], 'end_sec': round(parts[-1]['b'], 2)})
    wins.sort(key=lambda w: (-w['score'], w['total']))
    picked = []
    for w in wins:
        ok = True
        for p in picked:
            if _overlap(p, w) > DEF_MAX_OVERLAP:
                ok = False
                break
        if ok:
            picked.append(w)
        if len(picked) >= max(1, int(count or 1)):
            break
    picked.sort(key=lambda w: (w['start_ep'], w['start_sec']))
    for i, w in enumerate(picked, 1):
        w['no'] = i
    return picked


def _complement(intervals, dur):
    """区间补集(相对 [0, dur])。"""
    out = []
    cur = 0.0
    for s, e in sorted(intervals or []):
        if s > cur:
            out.append((cur, s))
        cur = max(cur, e)
    if cur < dur:
        out.append((cur, dur))
    return out


def _overlap(a, b) -> float:
    """两个窗口重叠秒数(按集号序列近似: 同集才计重叠)。"""
    total = 0.0
    for pa in a['parts']:
        for pb in b['parts']:
            if pa['ep'] != pb['ep']:
                continue
            lo = max(pa['a'], pb['a'])
            hi = min(pa['b'], pb['b'])
            if hi > lo:
                total += hi - lo
    return total


# ── 6) 边界吸附(贴静音) ────────────────────────────────────────
def snap_point(silences: list, t: float, dur: float,
               max_shift: float = DEF_SNAP_SHIFT,
               edge_tol: float = DEF_EDGE_TOL) -> tuple:
    """把边界 t 吸附到附近的静音中心。返回 (新位置, 偏移量, 方式)。"""
    if dur <= 0:
        return t, 0.0, 'keep'
    if t <= edge_tol:
        return 0.0, -t, 'edge'
    if t >= dur - edge_tol:
        return dur, dur - t, 'edge'
    for s, e in (silences or []):
        if s <= t <= e:
            return t, 0.0, 'in_silence'
    best = None
    for s, e in (silences or []):
        c = (s + e) / 2.0
        d = abs(c - t)
        if d <= max_shift and (best is None or d < best[0]):
            best = (d, c)
    if best:
        return max(0.0, min(dur, best[1])), best[1] - t, 'snapped'
    return t, 0.0, 'keep'


def snap_spans(spans: list, items: list, silences_map: dict,
               max_shift: float = DEF_SNAP_SHIFT) -> list:
    """把选段的起止边界吸附到静音中心。"""
    by_idx = {it['idx']: it for it in items}
    out = []
    for sp in spans:
        sp = dict(sp)
        s_ep = by_idx.get(sp['start_ep']) or {}
        e_ep = by_idx.get(sp['end_ep']) or {}
        s_dur = s_ep.get('dur') or 0
        e_dur = e_ep.get('dur') or 0
        if sp['start_sec'] <= 1e-6:
            sp['start_sec'] = 0.0
            sp['snap_start'] = 'edge'
        else:
            t, shift, how = snap_point(silences_map.get(sp['start_ep']) or [],
                                       sp['start_sec'], s_dur, max_shift)
            sp['start_sec'] = round(t, 2)
            sp['snap_start'] = how
            sp['shift_start'] = round(shift, 2)
        if sp['end_sec'] >= e_dur - 1e-3:
            sp['end_sec'] = round(e_dur, 2)
            sp['snap_end'] = 'edge'
        else:
            t, shift, how = snap_point(silences_map.get(sp['end_ep']) or [],
                                       sp['end_sec'], e_dur, max_shift)
            sp['end_sec'] = round(t, 2)
            sp['snap_end'] = how
            sp['shift_end'] = round(shift, 2)
        out.append(sp)
    return out


# ── 7) 切片 + 拼接 ──────────────────────────────────────────────
def has_audio_stream(ffprobe: str, path: str) -> bool:
    """这条片子有没有音轨(没有音轨时二创不能再 map [0:a])。"""
    rc, out, _err = _run([ffprobe, '-v', 'error', '-select_streams', 'a:0',
                          '-show_entries', 'stream=index', '-of', 'csv=p=0', path],
                         timeout=40)
    if rc != 0:
        return False
    return bool(out.decode('utf-8', 'ignore').strip())


def _seg_parts(span: dict, items: list, recap_trim: float = 0.0) -> list:
    """把一个跨集选段拆成逐集的时间片。"""
    by_idx = {it['idx']: it for it in items}
    eps = [i for i in by_idx if sp_start_ep(span) <= i <= sp_end_ep(span)]
    eps.sort()
    parts = []
    for i in eps:
        it = by_idx[i]
        start = span['start_sec'] if i == sp_start_ep(span) else recap_trim
        end = span['end_sec'] if i == sp_end_ep(span) else (it.get('dur') or 0)
        if end - start < 0.5:
            continue
        parts.append({'idx': i, 'path': it['path'], 'start': round(start, 3),
                      'end': round(end, 3), 'dur': round(end - start, 3),
                      'codec': it.get('codec') or ''})
    return parts


def sp_start_ep(span):
    return span.get('start_ep') or (span.get('parts') or [{}])[0].get('ep')


def sp_end_ep(span):
    return span.get('end_ep') or (span.get('parts') or [{}])[-1].get('ep')


def cut_span(ffmpeg: str, ffprobe: str, span: dict, items: list, out_dir: str,
             work_dir: str, recap_trim: float = 0.0, progress_cb=None) -> dict:
    """把一个选段切出来拼成一条 mp4。编码一致 → 无损 stream-copy, 否则重编码。"""
    parts = _seg_parts(span, items, recap_trim)
    if not parts:
        return {'ok': False, 'msg': '第 %s 段没有可切内容' % span.get('no')}
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    ref = items[0] if items else {}
    # 一致性: 编码/分辨率/帧率都一致才能无损拼
    uniform = True
    for p in parts:
        it = next((x for x in items if x['idx'] == p['idx']), None)
        if not it:
            uniform = False
            break
        if it.get('codec') != ref.get('codec') or it.get('w') != ref.get('w') \
                or it.get('h') != ref.get('h') or abs((it.get('fps') or 0) - (ref.get('fps') or 0)) > 0.05:
            uniform = False
            break
    bsf = {'h264': 'h264_mp4toannexb', 'hevc': 'hevc_mp4toannexb'}.get(ref.get('codec') or '')
    if bsf is None:
        uniform = False
    # 重编码的画布基准取**本段第一集**的参数, 不是整部剧的第 1 集 ——
    # 选段可能落在第 3-5 集(分辨率与第 1 集不同), 拿第 1 集的尺寸会把画面拉伸。
    ref = next((x for x in items if x['idx'] == parts[0]['idx']), ref)
    ts_files = []
    try:
        for n, p in enumerate(parts):
            ts = os.path.join(work_dir, 'span%s_%02d_ep%s.ts' % (span.get('no'), n, p['idx']))
            ts_files.append(ts)
            args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
                    '-ss', '%.3f' % p['start'], '-t', '%.3f' % p['dur'], '-i', p['path'],
                    '-map', '0:v:0', '-map', '0:a:0?']
            if uniform:
                args += ['-c', 'copy', '-bsf:v', bsf]
            else:
                rw = int(ref.get('w') or 1280) or 1280
                rh = int(ref.get('h') or 720) or 720
                rfps = ref.get('fps') or 30
                args += ['-vf',
                         'scale=%d:%d:force_original_aspect_ratio=decrease,'
                         'pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=%s'
                         % (rw, rh, rw, rh, ('%.3f' % rfps).rstrip('0').rstrip('.')),
                         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                         '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '160k',
                         '-ar', '48000', '-ac', '2']
            args += ['-f', 'mpegts', ts]
            rc, _o, err = _run(args, timeout=1800)
            if rc != 0:
                return {'ok': False, 'msg': '切片失败(第%s集): %s' % (p['idx'], _tail(err, 200))}
            if progress_cb:
                progress_cb('cut', n + 1, len(parts))
        list_file = os.path.join(work_dir, 'span%s_list.txt' % span.get('no'))
        with open(list_file, 'w', encoding='utf-8') as f:
            for ts in ts_files:
                f.write("file '%s'\n" % os.path.abspath(ts).replace('\\', '/').replace("'", "'\\''"))
        name = '成片_%s_干净版.mp4' % _pad(span.get('no'))
        out = os.path.join(out_dir, name)
        args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
                '-f', 'concat', '-safe', '0', '-i', list_file,
                '-c', 'copy', '-movflags', '+faststart', out]
        rc, _o, err = _run(args, timeout=1800)
        if rc != 0:
            return {'ok': False, 'msg': '拼接失败: %s' % _tail(err, 200)}
        secs = _probe_duration(ffprobe, out)
        exp = round(sum(p['dur'] for p in parts), 1)
        return {'ok': True, 'out': out, 'seconds': secs, 'expected': exp,
                'drift': round(secs - exp, 1), 'parts': len(parts),
                'mode': 'copy' if uniform else 'reencode'}
    finally:
        for ts in ts_files:
            try:
                os.remove(ts)
            except Exception:  # noqa: BLE001
                pass


def _pad(no) -> str:
    try:
        return '%02d' % int(no)
    except Exception:  # noqa: BLE001
        return str(no or 1)


def _probe_duration(ffprobe: str, path: str) -> float:
    rc, out, _err = _run([ffprobe, '-v', 'error', '-show_entries', 'format=duration',
                          '-of', 'json', path], timeout=60)
    if rc != 0:
        return 0.0
    try:
        data = json.loads(out.decode('utf-8', 'ignore') or '{}')
        return round(float((data.get('format') or {}).get('duration') or 0), 1)
    except Exception:  # noqa: BLE001
        return 0.0


# ── 8) 二创版(滤镜) ────────────────────────────────────────────
def _py_round(x: float) -> int:
    """取偶数(视频尺寸必须偶数)。"""
    v = int(round(x))
    return v if v % 2 == 0 else v + 1


def build_remix_args(opts: dict) -> dict:
    """把二创参数归一化 + 夹紧(与竞品同口径的默认值与上下限)。"""
    o = dict(REMIX_PRESETS.get(str(opts.get('strength') or 'standard'), REMIX_PRESETS['standard']))
    for k in ('crop_pct', 'darken', 'eq_contrast', 'eq_brightness', 'eq_saturation',
              'warm', 'noise', 'unsharp', 'vignette'):
        if opts.get(k) is not None:
            o[k] = opts[k]
    o['filt'] = str(opts.get('filt') or o.get('filt') or 'none')
    if o['filt'] not in REMIX_FILTERS:
        o['filt'] = 'none'
    o['crop_pct'] = max(0.0, min(1.2, float(o['crop_pct'] or 0)))
    o['darken'] = max(0.0, min(0.12, float(o['darken'] or 0)))
    o['eq_contrast'] = max(0.8, min(1.4, float(o['eq_contrast'] or 1)))
    o['eq_brightness'] = max(-0.1, min(0.1, float(o['eq_brightness'] or 0)))
    o['eq_saturation'] = max(0.5, min(1.6, float(o['eq_saturation'] or 1)))
    o['warm'] = max(-1.0, min(1.0, float(o['warm'] or 0)))
    o['noise'] = max(0.0, min(24.0, float(o['noise'] or 0)))
    o['unsharp'] = max(0.0, min(2.0, float(o['unsharp'] or 0)))
    o['vignette'] = max(0.0, min(1.0, float(o['vignette'] or 0)))
    o['out_height'] = int(opts.get('out_height') or o.get('out_height') or 1080)
    o['speed'] = max(0.5, min(2.0, float(opts.get('speed') or 1)))
    o['crop_top'] = max(0.0, min(30.0, float(opts.get('crop_top') or 0)))
    o['crop_bottom'] = max(0.0, min(30.0, float(opts.get('crop_bottom') or 0)))
    if o['crop_top'] + o['crop_bottom'] > 60:
        o['crop_bottom'] = max(0.0, 60 - o['crop_top'])
    o['crop_fit'] = 'pad' if str(opts.get('crop_fit') or 'keep') == 'pad' else 'keep'
    o['perspective'] = bool(opts.get('perspective', o.get('perspective')))
    o['stickers'] = (opts.get('stickers') or [])[:MAX_STICKERS]
    o['bgm'] = str(opts.get('bgm') or '')
    o['bgm_gain'] = max(0.0, min(1.0, float(opts.get('bgm_gain') or 0.06)))
    return o


def target_size(probe: dict, opts: dict) -> tuple:
    """二创输出的目标宽高。

    opts['out_height'] 指定输出高度(1080/720/1440); 宽度按源画幅等比算,
    并取偶数(视频尺寸必须偶数)。没指定就用源分辨率。
    """
    sw = int(probe.get('w') or 0)
    sh = int(probe.get('h') or 0)
    if not sw or not sh:
        return (1080, 1920)
    want = int((opts or {}).get('out_height') or 0)
    if want <= 0 or want == sh:
        return (_py_round(sw), _py_round(sh))
    w = int(round(sw * (float(want) / float(sh))))
    return (_py_round(w), _py_round(want))


def build_video_filter(opts: dict, w: int, h: int) -> str:
    """二创视频滤镜链(顺序与竞品一致)。"""
    chain = []
    if opts['crop_pct'] > 0:
        r = 1 - opts['crop_pct'] * 2 / 100.0
        chain.append('crop=trunc(iw*%f/2)*2:trunc(ih*%f/2)*2' % (r, r))
    if opts['crop_top'] > 0 or opts['crop_bottom'] > 0:
        ct = opts['crop_top'] / 100.0
        cb = opts['crop_bottom'] / 100.0
        chain.append('crop=trunc(iw/2)*2:trunc(ih*(1-%f-%f)/2)*2:0:trunc(ih*%f/2)*2'
                     % (ct, cb, ct))
    chain.append('scale=%d:%d:flags=bicubic' % (w, h))
    chain.append('pad=%d:%d:0:(oh-ih)/2:black' % (w, h))
    if opts['perspective']:
        dx = max(4, int(w * 0.003))
        dy = max(3, int(h * 0.002))
        chain.append('perspective=x0=0:y0=0:x1=%d:y1=0:x2=0:y2=%d:x3=%d:y3=%d:'
                     'interpolation=cubic' % (w - dx, h - dy, w, h))
    chain.append('eq=contrast=%f:brightness=%f:saturation=%f:gamma=0.98'
                 % (opts['eq_contrast'], opts['eq_brightness'], opts['eq_saturation']))
    rs = 0.012 + opts['warm'] * 0.015
    bs = 0.01 - opts['warm'] * 0.015
    chain.append('colorbalance=rs=%f:gs=-0.0060:bs=%f' % (rs, bs))
    chain += REMIX_FILTERS.get(opts['filt']) or []
    if opts['unsharp'] > 0:
        chain.append('unsharp=5:5:%f:5:5:0.0' % opts['unsharp'])
    if opts['noise'] > 0:
        chain.append('noise=alls=%d:allf=t+u' % int(opts['noise']))
    if opts['darken'] > 0:
        chain.append('drawbox=x=0:y=0:w=iw:h=ih:color=black@%f:t=fill' % opts['darken'])
    if opts['vignette'] > 0:
        chain.append('vignette=PI/%f' % (6 - 4 * opts['vignette']))
    if opts['speed'] != 1:
        chain.append('setpts=PTS/%f' % opts['speed'])
    chain.append('setsar=1')
    return ','.join(chain)


def remix_clip(ffmpeg: str, src: str, out: str, opts: dict, w: int, h: int,
               has_audio: bool = True, progress_cb=None,
               cancel_evt=None) -> dict:
    """产出二创版 mp4。贴纸最多 3 个, 位置/大小/不透明度按百分比。"""
    o = build_remix_args(opts)
    args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin']
    inputs = []
    for st in o['stickers']:
        f = str(st.get('file') or '')
        if f and os.path.isfile(f):
            inputs.append(f)
    args += ['-i', src]
    for f in inputs:
        args += ['-i', f]
    bgm_idx = -1
    if o['bgm'] and os.path.isfile(o['bgm']):
        bgm_idx = len(inputs) + 1
        args += ['-stream_loop', '-1', '-i', o['bgm']]
    # ── 视频链 ──
    chains = []
    vbase = build_video_filter(o, w, h)
    cur = 'v'
    if inputs:
        chains.append('[0:v]%s[v]' % vbase)
        for n, st in enumerate(o['stickers']):
            if n >= len(inputs):
                break
            sx = max(0.0, min(100.0, float(st.get('x', 50)))) / 100.0
            sy = max(0.0, min(100.0, float(st.get('y', 50)))) / 100.0
            sw = max(1.0, min(1000.0, float(st.get('w', 15)))) / 100.0
            op = max(0.0, min(100.0, float(st.get('opacity', 100)))) / 100.0
            fw = max(2, int(w * sw))
            chains.append('[%d:v]scale=%d:-1,format=rgba,colorchannelmixer=aa=%f[s%d]'
                          % (n + 1, fw, op, n))
            chains.append('[%s][s%d]overlay=%d:%d[v%d]'
                          % (cur, n, int(w * sx - fw / 2), int(h * sy - fw / 2), n + 1))
            cur = 'v%d' % (n + 1)
    else:
        chains.append('[0:v]%s[v]' % vbase)
    vlabel = '[%s]' % cur
    # ── 音频链 ──
    if has_audio:
        a = 'highpass=f=60,lowpass=f=14000'
        if o['speed'] != 1:
            a += ',atempo=%f' % o['speed']
        else:
            a += ',anull'
        if bgm_idx >= 0:
            chains.append('[%d:a]volume=%f[bg]' % (bgm_idx, o['bgm_gain']))
            chains.append('[0:a]%s[main]' % a)
            chains.append('[main][bg]amix=inputs=2:duration=first:'
                          'dropout_transition=0[aout]')
        else:
            chains.append('[0:a]%s[aout]' % a)
    args += ['-filter_complex', ';'.join(chains), '-map', vlabel]
    if has_audio:
        args += ['-map', '[aout]']
    else:
        args += ['-an']
    args += ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
             '-pix_fmt', 'yuv420p', '-profile:v', 'high', '-tag:v', 'avc1',
             '-g', '60', '-movflags', '+faststart', out]
    rc, _o, err = _run(args, timeout=3600)
    if rc != 0:
        return {'ok': False, 'msg': '二创失败: %s' % _tail(err, 300)}
    return {'ok': True, 'out': out, 'opts': o}


# ── 9) 裂变(同源多版本, 尾部去重) ──────────────────────────────
def fission_variants(total_sec: float, cut_min: float, cut_max: float,
                     count: int) -> dict:
    """规划 N 条互不重复的"尾部去除秒数"。返回 {'ok','cuts','msg'}。

    精度 0.1 秒; 每条至少留 1 秒成片; 取值不够就少给几条并说明。
    """
    total = float(total_sec or 0)
    lo, hi = float(cut_min or 0), float(cut_max or 0)
    n = int(count or 0)
    if total <= 1.0:
        return {'ok': False, 'cuts': [], 'msg': '视频太短(不足 2 秒), 无法裂变'}
    max_cut = total - 1.0
    if hi > max_cut:
        hi = max_cut
    if lo > hi:
        return {'ok': False, 'cuts': [],
                'msg': '尾部最多只能去掉 %.1f 秒(视频总长 %.1f, 至少保留 1 秒成片)'
                       % (max_cut, total)}
    lo = max(0.1, lo)
    avail = int(round((hi - lo) / 0.1)) + 1
    if avail <= 0:
        return {'ok': False, 'cuts': [],
                'msg': '区间太窄(至少 0.1 秒精度), 没有可用的取值'}
    if n > avail:
        return {'ok': False, 'cuts': [],
                'msg': '该区间只有 %d 个不重复的取值, 凑不满 %d 条, '
                       '请扩大区间或减少条数' % (avail, n)}
    # 均匀铺开再打乱(保证分散且不重复)
    step = (avail - 1) / float(max(1, n - 1)) if n > 1 else 0
    cuts = []
    for i in range(n):
        idx = int(round(i * step)) if n > 1 else 0
        cuts.append(round(lo + idx * 0.1, 1))
    cuts = sorted(set(cuts))
    return {'ok': True, 'cuts': cuts,
            'msg': '可出 %d 个不重复的秒数值(每条 = 总时长减去对应秒数)' % len(cuts)}

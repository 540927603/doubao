# -*- coding: utf-8 -*-
"""豆包水印去除·本地两级兜底(2026-11-26, 服务端 scripts/wm_remove.py 同款算法搬到 EXE 本机):
L1 JingpinAI 方案: OpenCV 模板匹配定位 → ffmpeg delogo 修复 → 复检残留;
L1 残留 → L2 AIVM 方案: crop 裁掉四周边缘 → Lanczos 放大回原尺寸 → 再复检;
两级均残留判失败, 由 runner 回落服务端 ai/wm_remove。
模板来源: 热更缓存 data_dir/wm_templates(服务端 ai/wm_templates 清单, 每天至多拉一次)
→ 打包内置 wm_templates/ 兜底; 同名以热更缓存为准。
不反噬主产物: 任何异常都只返回 {ok:False, err}, 调用方自行转服务端兜底。
"""
import os
import sys
import json
import time
import subprocess
from urllib.parse import quote

import requests

from ..paths import data_dir

cv2 = None
try:
    import cv2  # 老版本 EXE 未内置 opencv 时优雅降级 → 直接回落服务端
except ImportError:
    pass

THRESH = 0.60
VOTE_BUCKET = 10
PAD = 4
CROP_KEEP = 0.85
FF_TIMEOUT_S = 600
STAMP_FILE = 'stamp.json'
SYNC_INTERVAL_S = 24 * 3600
_NO_WINDOW = 0x08000000 if sys.platform == 'win32' else 0  # CREATE_NO_WINDOW


def _builtin_dir() -> str:
    base = getattr(sys, '_MEIPASS', '')
    if base:
        p = os.path.join(base, 'wm_templates')
        if os.path.isdir(p):
            return p
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     'wm_templates')
    return p if os.path.isdir(p) else ''


def _cache_dir() -> str:
    return data_dir('wm_templates')


def _load_templates():
    ts = {}
    for d in (_builtin_dir(), _cache_dir()):
        if not d or cv2 is None:
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.lower().endswith('.png'):
                continue
            img = cv2.imread(os.path.join(d, fn), cv2.IMREAD_COLOR)
            if img is not None and img.shape[0] >= 4 and img.shape[1] >= 4:
                ts[fn] = img
    return list(ts.values())


def _write_stamp(stamp_file: str, stamp, ts: float) -> None:
    try:
        with open(stamp_file, 'w', encoding='utf-8') as f:
            json.dump({'stamp': stamp, 'ts': ts}, f)
    except OSError:
        pass


def sync_templates(api, log=None) -> None:
    """从服务端拉最新模板清单并增量下载(每天至多一次节流, 失败静默用本地)。"""
    log = log or (lambda *a, **k: None)
    if api is None:
        return
    cache = _cache_dir()
    stamp_file = os.path.join(cache, STAMP_FILE)
    meta = {}
    try:
        with open(stamp_file, 'r', encoding='utf-8') as f:
            meta = json.load(f)
    except Exception:  # noqa: BLE001
        pass
    now = time.time()
    if now - float(meta.get('ts', 0)) < SYNC_INTERVAL_S:
        return
    ret = api.request('ai/wm_templates', auth=True, timeout=15)
    files = [str(x) for x in ((ret or {}).get('templates') or [])
             if str(x).lower().endswith('.png')]
    if not files:
        _write_stamp(stamp_file, meta.get('stamp', 0), now)
        return
    stamp = (ret or {}).get('stamp') or 0
    if meta.get('stamp') == stamp and all(
            os.path.isfile(os.path.join(cache, fn)) for fn in files):
        _write_stamp(stamp_file, stamp, now)
        return
    base = str(getattr(api, 'base_url', '') or '').rstrip('/')
    done = 0
    for fn in files:
        dst = os.path.join(cache, fn)
        if meta.get('stamp') == stamp and os.path.isfile(dst):
            done += 1
            continue
        try:
            with requests.get(base + '/static/wm_templates/' + quote(fn),
                              timeout=(10, 30), stream=True) as r:
                r.raise_for_status()
                tmp = dst + '.part'
                with open(tmp, 'wb') as out:
                    for chunk in r.iter_content(1 << 16):
                        if chunk:
                            out.write(chunk)
            os.replace(tmp, dst)
            done += 1
        except Exception as e:  # noqa: BLE001 单张失败用已有版本
            log('水印模板 %s 下载失败(用已有版本): %s' % (fn, e))
    keep = set(files) | {STAMP_FILE}
    for fn in os.listdir(cache):
        if fn not in keep and (fn.endswith('.png') or fn.endswith('.part')):
            try:
                os.remove(os.path.join(cache, fn))
            except OSError:
                pass
    _write_stamp(stamp_file, stamp, now)
    log('水印模板热更完成: %d/%d (stamp %s)' % (done, len(files), stamp))


def probe_wh(ffprobe: str, path: str):
    out = subprocess.run(
        [ffprobe, '-v', 'error', '-select_streams', 'v:0',
         '-show_entries', 'stream=width,height', '-of', 'json', path],
        capture_output=True, text=True, timeout=60,
        creationflags=_NO_WINDOW)
    st = (json.loads(out.stdout or '{}').get('streams') or [{}])[0]
    return int(st.get('width', 0)), int(st.get('height', 0))


def find_regions(video: str, templates, w: int, h: int, thresh: float):
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise RuntimeError('视频无法打开')
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if total <= 0:
        idxs = None
    else:
        fracs = (0.08, 0.25, 0.4, 0.55, 0.7, 0.9)
        idxs = set(min(total - 1, int(total * f)) for f in fracs)
    votes = {}
    fi = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        hit = (idxs is None and fi % 30 == 0) or (idxs is not None and fi in idxs)
        if hit:
            for t in templates:
                th, tw = t.shape[:2]
                if frame.shape[1] < tw or frame.shape[0] < th:
                    continue
                res = cv2.matchTemplate(frame, t, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(res)
                if mx >= thresh:
                    key = (loc[0] // VOTE_BUCKET, loc[1] // VOTE_BUCKET)
                    votes.setdefault(key, []).append((mx, loc[0], loc[1], tw, th))
        fi += 1
    cap.release()
    if fi <= 0:
        raise RuntimeError('视频无帧')
    if not votes:
        return []
    regions = []
    for arr in votes.values():
        arr.sort(key=lambda v: v[0], reverse=True)
        _, x, y, tw, th = arr[0]
        px = max(0, x - PAD)
        py = max(0, y - PAD)
        pw = min(w - px, tw + PAD * 2)
        ph = min(h - py, th + PAD * 2)
        if pw > 0 and ph > 0:
            regions.append([px, py, pw, ph])
    merged = []
    for r in sorted(regions, key=lambda r: (r[0], r[1])):
        hit = False
        for m in merged:
            if not (r[0] + r[2] < m[0] or m[0] + m[2] < r[0]
                    or r[1] + r[3] < m[1] or m[1] + m[3] < r[1]):
                x0 = min(m[0], r[0])
                y0 = min(m[1], r[1])
                x1 = max(m[0] + m[2], r[0] + r[2])
                y1 = max(m[1] + m[3], r[1] + r[3])
                m[0], m[1], m[2], m[3] = x0, y0, x1 - x0, y1 - y0
                hit = True
                break
        if not hit:
            merged.append(list(r))
    return merged


def clamp_regions(regions, w, h):
    # delogo 约束: x>=1, y>=1, x+w<=width-1, y+h<=height-1
    out = []
    for x, y, rw, rh in regions:
        x = max(1, min(x, w - 2))
        y = max(1, min(y, h - 2))
        rw = max(1, min(rw, w - 1 - x))
        rh = max(1, min(rh, h - 1 - y))
        if rw >= 2 and rh >= 2:
            out.append((x, y, rw, rh))
    return out


def crop_geometry(width: int, height: int):
    """AIVM watermark-repair 原版公式: 四周各保留 85%, 对齐偶数, 水平居中/垂直偏上。"""
    cw = max(2, round(width * CROP_KEEP / 2) * 2)
    ch = max(2, round(height * CROP_KEEP / 2) * 2)
    left = (width - cw) // 4 * 2
    top = min(height - ch, round(height * 100 / 1280 / 2) * 2)
    return left, top, cw, ch


def repair_delogo(inp: str, outp: str, regions, ffmpeg: str) -> None:
    vf = ','.join('delogo=x=%d:y=%d:w=%d:h=%d:show=0' % r for r in regions)
    cmd = [ffmpeg, '-y', '-v', 'error', '-i', inp,
           '-vf', vf, '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
           '-c:a', 'copy', '-movflags', '+faststart', outp]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=FF_TIMEOUT_S,
                       creationflags=_NO_WINDOW)
    if p.returncode != 0 or not os.path.isfile(outp) or os.path.getsize(outp) < 1000:
        raise RuntimeError('delogo 处理失败: %s' % (p.stderr or '')[-300:])


def repair_crop_zoom(inp: str, outp: str, w: int, h: int, ffmpeg: str) -> None:
    left, top, cw, ch = crop_geometry(w, h)
    vf = 'crop=%d:%d:%d:%d,scale=%d:%d:flags=lanczos' % (cw, ch, left, top, w, h)
    cmd = [ffmpeg, '-y', '-v', 'error', '-i', inp, '-vf', vf,
           '-map', '0:v:0', '-map', '0:a?',
           '-c:v', 'libx264', '-preset', 'fast', '-crf', '16',
           '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart', outp]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=FF_TIMEOUT_S,
                       creationflags=_NO_WINDOW)
    if p.returncode != 0 or not os.path.isfile(outp) or os.path.getsize(outp) < 1000:
        raise RuntimeError('crop_zoom 处理失败: %s' % (p.stderr or '')[-300:])


def two_stage(inp: str, outp: str, templates, w: int, h: int, thresh: float,
              ffmpeg: str, ffprobe: str):
    """定位 → L1 delogo → 复检 → 残留则 L2 crop_zoom → 复检。
    返回 (ok, level, regions, err); level 0=未定位到水印, 1=delogo, 2=crop_zoom。"""
    regions = clamp_regions(find_regions(inp, templates, w, h, thresh), w, h)
    if not regions:
        return False, 0, [], '未定位到豆包水印(画面无匹配模板)'
    tmp = outp + '.t.mp4'
    try:
        repair_delogo(inp, tmp, regions, ffmpeg)
        if clamp_regions(find_regions(tmp, templates, w, h, thresh), w, h):
            # L1 仍有残留: 直接吃原视频走 L2, 不叠加 L1 的重编码损失
            level = 2
            os.unlink(tmp)
            repair_crop_zoom(inp, tmp, w, h, ffmpeg)
            left = clamp_regions(find_regions(tmp, templates, w, h, thresh), w, h)
            if left:
                return False, 2, regions, \
                    'delogo 与裁边放大两级方案均未完全去除水印(残留 %d 处)' % len(left)
        else:
            level = 1
        os.replace(tmp, outp)
        return True, level, regions, ''
    finally:
        if os.path.isfile(tmp):
            os.unlink(tmp)


_TEMPLATE_BOX = None


def _template_box():
    """水印框 (x, y, w, h) —— 在画面左上角, 尺寸取模板图(266x37)。"""
    try:
        tpls = _load_templates()
        if not tpls:
            return None
        # 取**最大**的那张(RunningHub 水印模板 266x37 才是我们要遮的那一块)
        h, w = max((t.shape[:2] for t in tpls), key=lambda hw: hw[0] * hw[1])
        return (6, 6, int(w), int(h))
    except Exception:
        return None


def repair(video_path: str, dest_path: str, api=None, log=None) -> dict:
    global _TEMPLATE_BOX
    if _TEMPLATE_BOX is None:
        _TEMPLATE_BOX = _template_box()
    """本地两级去水印入口 → {ok, mode, regions, err}。
    mode: local_delogo / local_crop_zoom; 失败时调用方转服务端兜底。"""
    log = log or (lambda *a, **k: None)
    if cv2 is None:
        # 打包里没带 opencv(太大) → 改用 **ffmpeg 自带的 delogo 滤镜**(ffmpeg 是自带的 ✓)
        try:
            from ..video_merge import _locate as _loc
            ff = _loc('ffmpeg')
            ffprobe = _loc('ffprobe')
            if not ff or not ffprobe:
                return {'ok': False, 'err': '客户端未内置 ffmpeg 组件'}
            box = _TEMPLATE_BOX
            if not box:
                return {'ok': False, 'err': '水印模板里没有位置信息'}
            x, y, bw, bh = box
            import subprocess
            cmd = [ff, '-y', '-i', video_path,
                   '-vf', 'delogo=x=%d:y=%d:w=%d:h=%d' % (x, y, bw, bh),
                   '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18',
                   '-c:a', 'copy', dest_path]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=900)
            if os.path.isfile(dest_path) and os.path.getsize(dest_path) > 1024:
                log('已用 ffmpeg delogo 去水印(%s)' % (dest_path,))
                return {'ok': True, 'mode': 'ffmpeg_delogo', 'regions': [box], 'err': ''}
        except Exception as e:  # noqa: BLE001
            return {'ok': False, 'err': 'ffmpeg 去水印失败: %s' % str(e)[:120]}
    try:
        sync_templates(api, log)
    except Exception as e:  # noqa: BLE001 热更失败不影响本地兜底
        log('水印模板热更跳过(用本地): %s' % e)
    from ..video_merge import _locate
    ffmpeg = _locate('ffmpeg')
    ffprobe = _locate('ffprobe')
    if not ffmpeg or not ffprobe:
        return {'ok': False, 'err': '客户端未内置 ffmpeg 组件'}
    templates = _load_templates()
    if not templates:
        return {'ok': False, 'err': '水印模板缺失(内置+热更缓存均无)'}
    try:
        w, h = probe_wh(ffprobe, video_path)
        if w <= 0 or h <= 0:
            return {'ok': False, 'err': '无法读取视频尺寸'}
        ok, level, regions, err = two_stage(
            video_path, dest_path, templates, w, h, THRESH, ffmpeg, ffprobe)
        if not ok:
            return {'ok': False, 'level': level, 'regions': regions, 'err': err}
        return {'ok': True,
                'mode': {1: 'local_delogo', 2: 'local_crop_zoom'}.get(level, ''),
                'regions': regions, 'err': ''}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'err': str(e)[:300]}

# -*- coding: utf-8 -*-
"""人像风格化 —— 1:1 复刻「无限视界 1.2.14」的 engine/image/{portrait,pencil,strategy}.js。

为什么需要
----------
豆包VIP通道下**真人照片会被内容策略拒绝**(原版注释: 实测 0 成功), 而同一张图
转成铅笔素描后可以正常生成。原版把它做成默认开启的策略:

    portraitStylize: 'auto'  →  只在豆包VIP通道转(账号通道有真实身份, 不必降质)
    portraitStylize: 'on'    →  总是转
    portraitStylize: 'off'   →  不转

转换只改字节, 不改任务里的图片顺序与含义。

移植口径
--------
· portrait.js  → detect_portrait()   纯像素统计, 不依赖任何人脸模型
  (Chromium 的 FaceDetector 默认关闭; 引 dlib/OpenCV/MediaPipe 对桌面端代价过高)
· pencil.js   → to_pencil_sketch()  纯 JS 像素算法, 这里用 numpy 向量化
· strategy.js → maybe_sketch()      三档模式的策略层

⚠ 与原版不是逐字节相同: 原版用 Electron nativeImage 解码, 这里用 Pillow;
  手绘抖动的伪随机数原版是自带的 xorshift, 这里用 numpy 默认 RNG。
  算法本身(轮廓层/调子层/排线层/纸纹)是逐行照搬的, 观感一致。
"""
import io

try:
    import numpy as np
except ImportError:  # noqa: BLE001 没 numpy 就没有风格化(原版同理: 依赖缺失就跳过)
    np = None

from PIL import Image

# —— 原版 portrait.js 的判定阈值 ——
MAX_SIDE = 360          # 判定用的降采样边长
SKIN_MIN_RATIO = 0.005  # 最大肤色块最小面积占比
SKIN_MAX_RATIO = 0.60   # 最大肤色块最大面积占比
TOP_ZONE = 0.55         # 重心必须在上 55% 高度内
MIN_DETAIL = 8.0        # 块内平均梯度下限(低于此视为无结构色块)

MODE_OFF = 'off'
MODE_ON = 'on'
MODE_AUTO = 'auto'


class SketchError(Exception):
    pass


def normalize_mode(raw) -> str:
    """归一化用户设置(原版 strategy.js normalizeMode)。"""
    if raw is True:
        return MODE_ON
    if raw is False:
        return MODE_OFF
    text = str(raw if raw is not None else '').strip().lower()
    if text in ('off', 'false', '0', '关闭', '不转换'):
        return MODE_OFF
    if text in ('on', 'true', '1', '开启', '总是转换'):
        return MODE_ON
    return MODE_AUTO


def should_stylize(mode: str, guest: bool) -> bool:
    """auto 模式只在豆包VIP通道转(原版 strategy.js shouldStylize)。"""
    if mode == MODE_OFF:
        return False
    if mode == MODE_ON:
        return True
    return bool(guest)


def _decode(data: bytes):
    """解码成 (rgb uint8 HxWx3, w, h)。失败抛 SketchError。"""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # noqa: BLE001
        raise SketchError('图片解码失败: %s' % e)
    if img.mode != 'RGB':
        img = img.convert('RGB')
    w, h = img.size
    if not w or not h:
        raise SketchError('图片尺寸无效')
    arr = np.asarray(img, dtype=np.uint8)
    return arr, w, h


def detect_portrait(data: bytes) -> dict:
    """判断图片里有没有真实人像(原版 portrait.js detectPortrait)。

    三个条件必须同时成立才判定为人像:
      · 最大肤色连通块面积占比在 0.5%~60% 之间
      · 该块重心在画面上 55% 高度内(人脸/头肩必然在这个位置)
      · 块内有足够的梯度细节(脸有眼鼻嘴结构, 纯色块没有)

    返回 {hasPerson, reason, skinRatio, detail, centerY, width, height}
    """
    out = {'hasPerson': False, 'reason': 'no-numpy', 'skinRatio': 0.0,
           'detail': 0.0, 'centerY': 1.0, 'width': 0, 'height': 0}
    if np is None:
        return out
    try:
        arr, w0, h0 = _decode(data)
    except SketchError:
        out['reason'] = 'decode-failed'
        return out

    # 降采样到判定边长
    scale = min(1.0, MAX_SIDE / float(max(w0, h0)))
    if scale < 1.0:
        small = Image.fromarray(arr).resize(
            (max(1, int(round(w0 * scale))), max(1, int(round(h0 * scale)))),
            Image.LANCZOS)
        arr = np.asarray(small, dtype=np.uint8)
    h, w = arr.shape[0], arr.shape[1]
    total = w * h
    out['width'], out['height'] = w0, h0

    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    gray = r * 0.299 + g * 0.587 + b * 0.114

    # YCbCr 肤色区间(上限略放宽, 容忍偏冷/偏暖的室内白平衡)
    cb = -0.168736 * r - 0.331264 * g + 0.5 * b + 128.0
    cr = 0.5 * r - 0.418688 * g - 0.081312 * b + 128.0
    skin = (gray > 50) & (cb > 77) & (cb < 132) & (cr > 133) & (cr < 178) & (r > 70)
    skin_flat = skin.ravel()

    if not skin_flat.any():
        out['reason'] = 'no-skin-region'
        return out

    # 最大肤色连通块(4 邻域, 显式栈避免深递归)
    best = None
    seen = np.zeros(total, dtype=bool)
    for start in np.flatnonzero(skin_flat):
        s = int(start)
        if seen[s]:
            continue
        stack = [s]
        seen[s] = True
        pix = []
        minx, maxx, miny, maxy = w, -1, h, -1
        while stack:
            c = stack.pop()
            pix.append(c)
            x = c % w
            y = c // w
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y
            if x > 0 and skin_flat[c - 1] and not seen[c - 1]:
                seen[c - 1] = True
                stack.append(c - 1)
            if x < w - 1 and skin_flat[c + 1] and not seen[c + 1]:
                seen[c + 1] = True
                stack.append(c + 1)
            if y > 0 and skin_flat[c - w] and not seen[c - w]:
                seen[c - w] = True
                stack.append(c - w)
            if y < h - 1 and skin_flat[c + w] and not seen[c + w]:
                seen[c + w] = True
                stack.append(c + w)
        if best is None or len(pix) > len(best[0]):
            best = (pix, minx, maxx, miny, maxy)

    if best is None:
        out['reason'] = 'no-skin-region'
        return out

    pix, minx, maxx, miny, maxy = best
    skin_ratio = len(pix) / float(total)
    cy = (miny + maxy) / 2.0 / h

    # 块内平均梯度: 脸有五官结构, 纯色块没有
    p = np.asarray(pix, dtype=np.int64)
    px = p % w
    py = p // w
    inner = (px >= 1) & (px < w - 1) & (py >= 1) & (py < h - 1)
    if inner.any():
        ii = p[inner]
        gi = gray.ravel()[ii]
        gx = np.abs(gray.ravel()[ii + 1] - gray.ravel()[ii - 1])
        gy = np.abs(gray.ravel()[ii + w] - gray.ravel()[ii - w])
        detail = float((gx + gy).sum() / max(1, ii.size))
    else:
        detail = 0.0

    reasons = []
    if skin_ratio < SKIN_MIN_RATIO:
        reasons.append('too-small')
    if skin_ratio > SKIN_MAX_RATIO:
        reasons.append('too-large')
    if cy >= TOP_ZONE:
        reasons.append('not-upper')
    if detail < MIN_DETAIL:
        reasons.append('no-structure')
    has_person = not reasons
    out.update({'hasPerson': has_person,
                'reason': 'portrait' if has_person else '+'.join(reasons),
                'skinRatio': skin_ratio, 'detail': detail, 'centerY': cy})
    return out


def _gaussian_blur(src, radius: int):
    """可分离高斯模糊(原版 pencil.js gaussianBlur 的镜像边界版)。

    sigma = max(0.8, r/2); 边界按镜像折返(与原版一致, 不是 numpy 的 symmetric)。
    """
    r = max(1, int(radius))
    sigma = max(0.8, r / 2.0)
    k = np.exp(-(np.arange(-r, r + 1, dtype=np.float32) ** 2) / (2.0 * sigma * sigma))
    k = k / k.sum()

    h, w = src.shape
    # 水平: sx 越界按镜像折返
    xs = np.arange(w)[:, None] + np.arange(-r, r + 1)[None, :]
    xs = np.where(xs < 0, -xs, np.where(xs >= w, 2 * w - xs - 2, xs))
    tmp = (src[:, xs] * k[None, None, :]).sum(axis=2)
    # 垂直
    ys = np.arange(h)[:, None] + np.arange(-r, r + 1)[None, :]
    ys = np.where(ys < 0, -ys, np.where(ys >= h, 2 * h - ys - 2, ys))
    out = (tmp[ys, :] * k[None, :, None]).sum(axis=1)
    return out


def to_pencil_sketch(data: bytes) -> bytes:
    """转铅笔素描(原版 pencil.js toPencilSketch 的逐行移植)。

    正确的素描观感是: 白纸 + 深色线条 + 稀疏调子。所以层次以"线条"为主:
      1. 轮廓层(主): 颜色减淡反相法提取边缘, 乘以强度压暗 —— 画面的骨架
      2. 调子层(辅): 只对暗部轻微铺灰, 绝不能覆盖轮廓
      3. 排线层: 仅在暗部叠极淡斜线
    混合原则: 轮廓与调子取"较暗者", 但调子本身要大幅上提(乘 0.22),
    保证平坦区域接近留白。
    """
    if np is None:
        raise SketchError('缺少 numpy, 无法风格化')
    arr, w, h = _decode(data)
    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    gray = r * 0.299 + g * 0.587 + b * 0.114

    short_side = min(w, h)
    radius = max(2, min(14, int(round(short_side * 0.0042))))
    line, tone, hatch, levels = 1.0, 0.22, 0.35, 4
    jitter = max(0, int(round(short_side * 0.0015)))

    # ① 轮廓层: 负片模糊
    neg = 255.0 - gray
    blur_neg = _gaussian_blur(neg, radius)

    # ② 调子层: 灰度分段后大幅上提, 让大片区域接近留白, 只在暗部留一点灰
    step = 255.0 / (levels - 1)
    q = np.round(gray / step) * step
    seg = q * 0.7 + gray * 0.3
    leveled = 255.0 - (255.0 - seg) * min(1.0, tone)

    # ③ 边缘(颜色减淡): 边缘处 b 接近 0, 得到极黑
    den = 255.0 - blur_neg
    edge = np.where(blur_neg >= 254.5, 255.0,
                    np.where(den > 0, gray * 255.0 / np.maximum(den, 1e-6), 255.0))
    edge = np.minimum(edge, 255.0)

    # 手绘抖动: 偏移采样, 线条不完全笔直
    rng = np.random.default_rng(0x51ED27 ^ (w * 17 + h))
    if jitter > 0:
        ox = rng.integers(-jitter, jitter + 1, size=(h, w))
        oy = rng.integers(-jitter, jitter + 1, size=(h, w))
        sx = np.clip(np.arange(w)[None, :] + ox, 0, w - 1)
        sy = np.clip(np.arange(h)[:, None] + oy, 0, h - 1)
        jb = blur_neg[sy, sx]
        je = np.where(jb >= 254.5, 255.0,
                      np.where((255.0 - jb) > 0,
                               gray[sy, sx] * 255.0 / np.maximum(255.0 - jb, 1e-6), 255.0))
        edge = np.minimum(edge, je)   # 取更暗的, 笔触更连贯

    line_val = 255.0 - (255.0 - edge) * line
    v = np.minimum(line_val, leveled)

    # 排线: 暗部叠 45° 斜线
    if hatch > 0:
        yy, xx = np.mgrid[0:h, 0:w]
        hatch_mask = ((xx + yy) % 7) < 2
        dark = (225.0 - leveled) / 225.0
        v = v - np.where(hatch_mask & (leveled < 225.0), dark * hatch * 38.0, 0.0)

    # 纸纹
    v = v + rng.uniform(-2.25, 2.25, size=(h, w))

    out = np.clip(v, 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(out, mode='L').save(buf, format='PNG')
    return buf.getvalue()


def maybe_sketch(data: bytes, mode: str = MODE_AUTO, guest: bool = True,
                 name: str = '') -> tuple:
    """策略层(原版 strategy.js makeStylizer)。

    返回 (bytes, note)。note 为空表示没转(原图照用)。
    风格化失败**不能让任务失败** —— 退回原图, 最坏情况是"和现在一样"。
    """
    if np is None or not should_stylize(normalize_mode(mode), guest):
        return data, ''
    try:
        verdict = detect_portrait(data)
    except Exception:  # noqa: BLE001 判定失败保守处理: 不转
        return data, ''
    if not verdict.get('hasPerson'):
        return data, ''
    try:
        out = to_pencil_sketch(data)
    except Exception:  # noqa: BLE001 转换失败退回原图
        return data, ''
    return out, ('参考图「%s」已转为铅笔素描'
                 % (name or '未命名'))

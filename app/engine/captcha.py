# -*- coding: utf-8 -*-
"""豆包九宫格验证码自动求解(2026-10-28 自 test10 cli/captcha 生产版移植, EXE 本地化)。

与 test10 的差异(EXE 环境约束):
- 统计: Redis HASH → 本地 JSON(paths.data_dir('captcha_stats.json')), 每账号每天 20 次硬限
- LLM 选图: test10 读 MySQL ai:remake 配置 → 这里由服务器 /api/app/config 下发
  `captcha_llm: {api_key, base_url, model}` 经 bridge.set_llm_cfg 注入; 未配置时退回
  test10 2026-09-16 拍板的随机单图策略(单选型拖第 2/3 张 + 提交)
- 像素九宫格检测: PIL 可用才启用(numpy 检测不移植), 失败一律退 iframe 几何估算
- 拟人化拖拽/humanizer 与 test10 逐行同款(含 2026-10-20 密集轨迹修复——否则字节
  verifycenter 按事件序列判机器人, 拖拽被静默丢弃)
  2026-10-30(问题4) 提速: 采点间隔 5~14ms/单次拖拽实测 ~0.9s(旧 ~3s), 预备/收势
  间歇同步收紧 —— 拖太慢会撞豆包验证码超时。

调用: runner 轮询里 captcha_visible(page) 命中 → attempt_solve(page, account_key)。
返回 {solved, attempts_this_call, attempts_today, remaining_today, reason, ...},
语义与 test10 一致: 失败一次即返回, 由调用方刷新页面重发换新验证码。

2026-10-30(问题3/4) 选图链路定案"识别一个拖一个":
- 主路: _server_pick_stream —— 9 线程并发把每张子图 POST /api/ai/captcha(single 通道,
  服务端拆 9 次独立判定并逐张落日志), 判完一张立刻回调拖一张, 拖拽与剩余图推理重叠;
- 兜底: 流式一无所获 → _server_pick(整题通道: split 拆九问/per_cell 合包/merged 大图)
  → 直连 captcha_llm(MiniMax) → 随机单图策略。
"""
import base64
import io
import json
import math
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime

from .. import paths

DAILY_LIMIT = 36               # 每账号每天硬限(2026-10-30 提到 36: 验证码重试轮数上限 6 轮/任务,
                               # 6 轮 × 6 个任务, 原值 20 只够 3 个任务烧完)
SCREENSHOT_KEEP = 100          # 截图环形保留
RANDOM_INDEX_CHOICES = (1, 2)  # 用户拍板: 随机选 index=1/2(第 2/3 张)
SELECT_ALL_MARKERS = ("所有符合", "拖动所有", "选择所有", "所有上述")
RISK_POPUP_KEYWORDS = ("网络环境较差", "网络环境不佳", "更换网络")
MINIMAX_TIMEOUT = 150

# 九宫格子图 DOM 精确截取用的选择器(与拖拽 items 的 _extract_items_via_locator 同一套,
# DOM 序=视觉行序, 编号 1~9 与拖拽下标天然对齐; 2026-10-30 完美解决)
_DOM_ITEM_SELECTORS = (
    "img[class*='captcha']", "img[class*='grid']", "img[class*='puzzle']",
    "img[class*='cell']", "img[class*='item']", "[class*='captcha'] img",
    "[class*='grid'] img", "[class*='nine-grid'] img",
)
_DOM_CONTAINER_SELECTORS = ('#captcha_container', "div[class*='captcha_verify']",
                            "div[id*='captcha']")

# 九宫格标准几何(iframe 380x560 实测, test10 同款缩放)
_GRID_STD_ROWS = ((76, 186), (196, 306), (316, 426))
_GRID_STD_COLS = ((15, 125), (135, 245), (255, 365))
_GRID_STD_SIZE = (380.0, 560.0)
_BADGE_FONT_CANDIDATES = (
    '/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
    r'C:\Windows\Fonts\arialbd.ttf',
    r'C:\Windows\Fonts\msyhbd.ttc',
)

_log_fn = None


def set_log(fn):
    global _log_fn
    _log_fn = fn


def _log(tag, msg):
    line = '[%s][%s] %s' % (datetime.now().strftime('%m-%d %H:%M:%S'), tag, msg)
    if _log_fn:
        try:
            _log_fn(tag, msg)
            return
        except Exception:  # noqa: BLE001 注入的日志通道挂了就退回 print
            pass
    print(line, flush=True)


# ── LLM 视觉配置 ──────────────────────────────────────────────────
# 正式路径(2026-10-28 定案): 走平台「AI 配置管理」——bridge 注入 server_solver,
# 客户端把九宫格截图 POST /api/ai/captcha, 服务端经中转层调模型并落 AI 调用日志
# (总后台 AI 配置管理页可直接看每次识别的题目/判定/成败)。
# 2026-10-30(问题3): payload 带 split=1 时服务端拆九问(9 次单图独立判定并发执行),
# 精度优先; 失败自动落回逐张合包(per_cell)与合并大图(merged)两档兜底。
# 兜底路径: 服务器远程配置 captcha_llm 直连(可选); 都没有 → 随机单图策略。
_LLM_CFG = {}
_SERVER_SOLVER = None
_SHOT_UPLOADER = None


def set_shot_uploader(fn):
    """注入验证码截图上传通道(bridge 接 /api/ai/captcha_shot, 总后台 AI 日志详情可看图)。

    fn(payload {attempt_id, kind, jpg(b64), account_label}) -> dict; 失败静默(排障用, 不影响业务)。
    """
    global _SHOT_UPLOADER
    _SHOT_UPLOADER = fn


def _upload_shot_async(attempt_id: str, shot_path: str, kind: str, account_label: str):
    """后台压缩并上传一张验证码截图(JPEG q60, ≤720px, 80~200KB); 全程静默。"""
    if _SHOT_UPLOADER is None or not shot_path or not os.path.isfile(shot_path):
        return

    def _job():
        try:
            from PIL import Image
            img = Image.open(shot_path).convert('RGB')
            if img.width > 720:
                img = img.resize((720, int(img.height * 720 / img.width)), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=60)
            data = buf.getvalue()
            if len(data) < 2000 or len(data) > 900000:
                return
            _SHOT_UPLOADER({'attempt_id': attempt_id, 'kind': kind,
                            'jpg': base64.b64encode(data).decode('ascii'),
                            'account_label': (account_label or '')[:64]})
        except Exception:  # noqa: BLE001 截图上传失败绝不影响验证码流程
            pass
    threading.Thread(target=_job, name='t15-cap-shot', daemon=True).start()


def set_llm_cfg(cfg: dict):
    """bridge 从 /api/app/config 的 captcha_llm 键注入 {api_key, base_url, model}(直连兜底)。"""
    global _LLM_CFG
    _LLM_CFG = dict(cfg or {}) if isinstance(cfg, dict) else {}


def get_llm_cfg() -> dict:
    return dict(_LLM_CFG or {})


def set_server_solver(fn):
    """注入平台 AI 识别通道: fn(payload) -> data{indices:[1-based], prompt}。
    payload: {cells:[{n,png}...], prompt_png, image, captcha_text, account_label}"""
    global _SERVER_SOLVER
    _SERVER_SOLVER = fn


def _shoot_locator_cells(locs) -> list:
    """对 9 个格子元素逐个 element.screenshot()(像素级精确, 跨 iframe 由 Playwright 处理)。"""
    cells = []
    for i in range(9):
        try:
            png = locs.nth(i).screenshot(timeout=4000)
        except Exception as e:  # noqa: BLE001 单格失败整体退回截图+几何裁剪
            _log('vision', 'DOM 子图截图第%d张失败: %s' % (i + 1, str(e)[:90]))
            return []
        if len(png) < 500:
            return []
        cells.append((i + 1, png))
    return cells


def _dom_cell_shots(page):
    """九宫格子图 DOM 精确截取(2026-10-30 完美解决, 优先于截图+几何裁剪)。

    铁证: 1.0.49 线上实测, 几何带裁出的"第 8 格"是一张根本不在九宫格里的
    会话背景图("帆船模型"), 底行整体下移约半格 —— 380x560 标准几何对豆包
    新版弹窗已失准。改为直接对 iframe 里 9 个格子元素逐个截图, 与布局/DPR/
    弹窗位置完全无关; 选择器与拖拽 items 同源, 编号与拖拽下标天然一致。
    恰好命中 9 格才采用, 否则返回 None 退回老路径。
    """
    for container_sel in _DOM_CONTAINER_SELECTORS:
        try:
            container = page.locator(container_sel).first
            has_container = container.count() > 0
        except Exception:  # noqa: BLE001
            has_container = False
        if has_container:
            for item_sel in _DOM_ITEM_SELECTORS:
                try:
                    locs = container.locator(item_sel)
                    if locs.count() != 9:
                        continue
                    cells = _shoot_locator_cells(locs)
                except Exception:  # noqa: BLE001
                    continue
                if cells:
                    _log('vision', 'DOM 精确截取 9 子图(%s / %s)' % (container_sel, item_sel))
                    return cells
        # 跨域 iframe 内(doubao captcha 常态)
        for item_sel in _DOM_ITEM_SELECTORS:
            try:
                fl = page.frame_locator('%s iframe' % container_sel).first
                locs = fl.locator(item_sel)
                if locs.count() != 9:
                    continue
                cells = _shoot_locator_cells(locs)
            except Exception:  # noqa: BLE001
                continue
            if cells:
                _log('vision', 'DOM 精确截取 9 子图(iframe %s / %s)' % (container_sel, item_sel))
                return cells
    _log('vision', 'DOM 精确截取未命中(退回截图+几何裁剪)')
    return None


def _server_pick(screenshot_path, captcha_text: str, iframe_bb, account_label: str,
                 attempt_id: str = '', cells_ready=None) -> dict:
    """经平台 AI 配置管理识别(POST /api/ai/captcha): 逐张独立判定优先(拆九问),
    合并大图兜底。

    2026-10-30(问题3): per_cell(9 图一次提问)实测仍会多选/误选("存在于古代的生物"
    判了 5 张、"厨房物品"判了 6 张)。新版 payload 带 split=1, 服务端把 9 张子图
    拆成 9 次"单图是/否"独立提问并发执行后合并 —— 每张图获得模型全部注意力,
    判定精度显著提升; 服务端不可用/老版本时客户端自动退回逐张合包与合并大图。
    2026-10-30(完美解决): cells_ready(DOM 精确截取的 9 子图)优先 —— 几何带对
    新版弹窗已失准(1.0.49 实测第 8 格裁到会话背景"帆船模型")。
    """
    if _SERVER_SOLVER is None:
        return {'prompt': '', 'indices': [], 'raw': 'server_solver_not_set'}
    plans = []
    prompt_png = None
    if cells_ready:
        cells, prompt_png = cells_ready
    else:
        grid_bands = _grid_bands(iframe_bb) if iframe_bb else None
        pack = _prepare_vision_cells(screenshot_path, iframe_bb, grid_bands) if grid_bands else None
        if pack:
            cells, prompt_png = pack
        else:
            cells = []
    if cells:
        plans.append(('per_cell_split', {
            'cells': [{'n': n, 'png': base64.b64encode(png).decode('ascii')}
                      for n, png in cells],
            'prompt_png': base64.b64encode(prompt_png).decode('ascii') if prompt_png else '',
            'split': 1,
        }))
        plans.append(('per_cell', {
            'cells': [{'n': n, 'png': base64.b64encode(png).decode('ascii')}
                      for n, png in cells],
            'prompt_png': base64.b64encode(prompt_png).decode('ascii') if prompt_png else '',
        }))
    img_bytes, _mt = _prepare_vision_image(screenshot_path, iframe_bb, grid_bands)
    if img_bytes:
        plans.append(('merged', {'image': base64.b64encode(img_bytes).decode('ascii')}))
    last_raw = ''
    for plan_i, (mode, payload) in enumerate(plans):
        if plan_i:
            # 服务端限流: 单用户 ≥2 秒/次, 连续两方案之间歇 2.2s 免得被限流拒掉
            time.sleep(2.2)
        payload = dict(payload)
        payload['captcha_text'] = captcha_text or ''
        payload['account_label'] = account_label or ''
        payload['attempt_id'] = attempt_id or ''
        _kb = len(json.dumps(payload)) / 1024.0
        _t0 = time.time()
        try:
            data = _SERVER_SOLVER(payload) or {}
            indices = sorted({int(str(i).strip()) - 1 for i in (data.get('indices') or [])
                              if str(i).strip().isdigit() and 1 <= int(str(i).strip()) <= 9})
            _log('ai', '平台识别成功 mode=%s payload=%.0fKB 耗时=%.1fs indices=%s prompt=%r'
                 % (mode, _kb, time.time() - _t0, [i + 1 for i in indices],
                    (data.get('prompt') or '')[:40]))
            # 2026-10-30(问题3观测): 拆九问模式把服务端回传的逐图判定打到日志,
            # 一眼能看到"每张图各判了什么/是否命中", 不用再猜是合包还是拆分。
            desc = data.get('desc')
            if mode == 'per_cell_split' and isinstance(desc, dict) and desc:
                picked = {i + 1 for i in indices}
                parts = []
                for n in sorted(desc.keys()):
                    if not str(n).isdigit():
                        continue
                    mark = '✓' if int(n) in picked else '✗'
                    parts.append('图%s=%s%s' % (n, str(desc[n])[:10], mark))
                _log('ai', '拆九问逐图判定: %s' % ' '.join(parts))
            return {'prompt': str(data.get('prompt') or ''), 'indices': indices, 'raw': ''}
        except Exception as e:  # noqa: BLE001 换下一模式/最终退随机
            last_raw = '%s: %s' % (e.__class__.__name__, str(e)[:120])
            _log('ai', '平台识别失败(%s, payload=%.0fKB, 耗时=%.1fs): %s'
                 % (mode, _kb, time.time() - _t0, last_raw))
    return {'prompt': '', 'indices': [], 'raw': last_raw or 'no_plan'}


def _single_solve(n: int, png_b64: str, captcha_text: str, prompt_png_b64: str,
                  account_label: str, attempt_id: str = ''):
    """单图判定线程体(只做 HTTP, 不碰 playwright, 线程安全): 返回 (n, matched|None, desc)。"""
    payload = {'cells': [{'n': n, 'png': png_b64}],
               'captcha_text': captcha_text or '',
               'account_label': account_label or '',
               'attempt_id': attempt_id or '',
               'single': 1}
    if prompt_png_b64:
        payload['prompt_png'] = prompt_png_b64
    data = _SERVER_SOLVER(payload) or {}
    if 'match' in data:
        matched = bool(data.get('match'))
    else:
        # 老服务端兼容: 无 match 字段时按 indices 是否含 n 判定
        idx = {int(str(i).strip()) for i in (data.get('indices') or [])
               if str(i).strip().isdigit()}
        matched = n in idx
    desc = ''
    d = data.get('desc')
    if isinstance(d, dict):
        desc = str(d.get(str(n)) or d.get(n) or '')
    return n, matched, desc


def _server_pick_stream(screenshot_path, captcha_text: str, iframe_bb, account_label: str,
                        on_verdict, cell_timeout: float = 75.0, attempt_id: str = '',
                        cells_ready=None):
    """识别一个拖一个(2026-10-30 问题3/4): 9 路并发单图判定, 每出一图结果立即回调。

    on_verdict(n, matched, desc) 在调用线程同步执行(matched=None=该图判定失败),
    上层回调里直接拖拽 —— 拖拽耗时与剩余图的推理重叠, 整题耗时≈max(最慢单图,
    首判延迟+全部拖拽时长), 不再"全判完再拖"撞豆包验证码超时。
    返回 (判定成功数, 判定失败数); 全失败由上层走整题通道兜底。
    2026-10-30(完美解决): cells_ready(DOM 精确截取的 9 子图)优先 —— 几何带对
    新版弹窗已失准(1.0.49 实测第 8 格裁到会话背景"帆船模型")。
    """
    if _SERVER_SOLVER is None:
        return 0, 0
    if cells_ready:
        cells, prompt_png = cells_ready
    else:
        grid_bands = _grid_bands(iframe_bb) if iframe_bb else None
        if not grid_bands:
            return 0, 0
        pack = _prepare_vision_cells(screenshot_path, iframe_bb, grid_bands)
        if not pack:
            return 0, 0
        cells, prompt_png = pack
    prompt_b64 = base64.b64encode(prompt_png).decode('ascii') if prompt_png else ''
    ex = ThreadPoolExecutor(max_workers=min(9, len(cells)), thread_name_prefix='t15-cap')
    futs = {ex.submit(_single_solve, n, base64.b64encode(png).decode('ascii'),
                      captcha_text, prompt_b64, account_label, attempt_id): n
            for n, png in cells}
    ok_n = fail_n = 0
    deadline = time.time() + cell_timeout
    pending = set(futs)
    try:
        while pending and time.time() < deadline:
            done, pending = wait(pending, return_when=FIRST_COMPLETED,
                                 timeout=max(0.5, deadline - time.time()))
            for f in done:
                n = futs[f]
                try:
                    _n, matched, desc = f.result()
                    ok_n += 1
                    on_verdict(_n, matched, desc)
                except Exception as e:  # noqa: BLE001 单图失败不拖累其它图
                    fail_n += 1
                    _log('ai', '单图判定失败(图%s): %s' % (n, str(e)[:90]))
                    on_verdict(n, None, '')
        for f in pending:    # 超时未归的按失败处理(不等了, 拖拽不能为它干等)
            fail_n += 1
            on_verdict(futs[f], None, '')
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    _log('ai', '流式判定收官: 成功=%d 失败=%d' % (ok_n, fail_n))
    return ok_n, fail_n


def _vision_model(model):
    m = (model or '').strip()
    return m if 'm3' in m.lower() else 'MiniMax-M3'


# ── 本地统计(每账号每天 20 次, 指数退避) ────────────────────────────
def _stats_file():
    # 注意: paths.data_dir(sub) 会把 sub 当目录 makedirs, 文件路径要手动 join
    return os.path.join(paths.data_dir(), 'captcha_stats.json')


def _load_stats() -> dict:
    try:
        with open(_stats_file(), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_stats(data: dict):
    try:
        with open(_stats_file(), 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001 统计落盘失败不影响主流程, 留痕便于排查
        _log('stats', '统计写入失败(忽略): %s' % e)


def _today() -> str:
    return datetime.now().strftime('%Y-%m-%d')


class _Stats:
    """单账号当天计数(JSON 落盘, 进程重启不丢)。"""

    def __init__(self, account_key: str):
        self.key = account_key or 'default'
        self._d = _load_stats()
        rec = (self._d.get(self.key) or {})
        if rec.get('date') != _today():
            rec = {'date': _today(), 'attempts': 0, 'success': 0, 'fail': 0,
                   'consecutive_fails': 0, 'first_trigger_at': int(time.time())}
            self._d[self.key] = rec
        self._rec = rec

    @property
    def attempts_today(self):
        return int(self._rec.get('attempts') or 0)

    @property
    def consecutive_fails(self):
        return int(self._rec.get('consecutive_fails') or 0)

    def is_quota_exceeded(self, limit=DAILY_LIMIT):
        return self.attempts_today >= limit

    def remaining_today_for(self, limit=DAILY_LIMIT):
        return max(1, limit - self.attempts_today)

    def compute_backoff_seconds(self):
        n = self.consecutive_fails
        if n <= 0:
            return 0.0
        return min(120.0, random.uniform(3, 6) * (2 ** min(n, 6)))

    def record_attempt(self, success: bool):
        self._rec['attempts'] = int(self._rec.get('attempts') or 0) + 1
        if success:
            self._rec['success'] = int(self._rec.get('success') or 0) + 1
            self._rec['consecutive_fails'] = 0
        else:
            self._rec['fail'] = int(self._rec.get('fail') or 0) + 1
            self._rec['consecutive_fails'] = int(self._rec.get('consecutive_fails') or 0) + 1
        _save_stats(self._d)
        return (self._rec['attempts'], self._rec['consecutive_fails'], self._rec['success'])


# ── 拟人化鼠标(humanizer 逐行移植, 含密集轨迹修复) ─────────────────
_DEFAULT_CFG = {
    'pre_action_delay': (0.12, 0.30),
    'drop_jitter_px': (2, 3),
    'post_action_delay': (0.15, 0.35),
    'wiggle_radius': (5, 12),
    'wiggle_duration': (0.15, 0.35),
}


def _bezier_point(sx, sy, mid_x, mid_y, ex, ey, t):
    return (
        (1 - t) ** 3 * sx + 3 * (1 - t) ** 2 * t * mid_x + 3 * (1 - t) * t ** 2 * mid_x + t ** 3 * ex,
        (1 - t) ** 3 * sy + 3 * (1 - t) ** 2 * t * mid_y + 3 * (1 - t) * t ** 2 * mid_y + t ** 3 * ey,
    )


def _bezier_path_dense(start, end):
    """按轨迹长度每 6~14px 采点(250~350px 拖距 → 25~55 个事件, 人类事件密度)。

    test10 实测: 稀疏轨迹(3~5 点, 每步 250~600ms)会被字节 verifycenter 的
    事件序列判定识别为机器人, 拖拽被静默丢弃 —— 这个修复不能省。
    """
    sx, sy = start
    ex, ey = end
    mid_x = (sx + ex) / 2 + random.uniform(-80, 80)
    mid_y = (sy + ey) / 2 + random.uniform(-80, 80)
    probe = [_bezier_point(sx, sy, mid_x, mid_y, ex, ey, i / 32.0) for i in range(33)]
    approx_len = sum(
        math.hypot(probe[i + 1][0] - probe[i][0], probe[i + 1][1] - probe[i][1])
        for i in range(32)
    )
    n = int(approx_len / random.uniform(7, 16))
    n = max(8, min(n, 120))
    return [_bezier_point(sx, sy, mid_x, mid_y, ex, ey, i / (n + 1.0)) for i in range(1, n + 1)]


def humanized_drag(page, source, target):
    """拟人化拖拽: 密集接近 → mousedown → 抓取微调 → 密集贝塞尔 → mouseup(test10 同款)。"""
    time.sleep(random.uniform(*_DEFAULT_CFG['pre_action_delay']))
    sx, sy = source
    ex, ey = target
    ex += random.uniform(*_DEFAULT_CFG['drop_jitter_px']) * random.choice([-1, 1])
    ey += random.uniform(*_DEFAULT_CFG['drop_jitter_px']) * random.choice([-1, 1])
    # 接近段: 从附近随机偏移点密集移入(偏移起点本身就是真人行为)
    ax = sx + random.uniform(25, 70) * random.choice([-1, 1])
    ay = sy + random.uniform(20, 60) * random.choice([-1, 1])
    page.mouse.move(ax, ay)
    for x, y in _bezier_path_dense((ax, ay), (sx, sy)):
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.005, 0.014))
    page.mouse.move(sx, sy)
    time.sleep(random.uniform(0.05, 0.15))
    # mousedown + 抓取微调
    page.mouse.down()
    page.wait_for_timeout(random.randint(80, 180))
    for _ in range(random.randint(2, 4)):
        page.mouse.move(sx + random.uniform(-3, 3), sy + random.uniform(-3, 3))
        time.sleep(random.uniform(0.005, 0.014))
    # 拖拽段
    for x, y in _bezier_path_dense((sx, sy), (ex, ey)):
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.005, 0.014))
    page.mouse.move(ex + random.uniform(-1, 1), ey + random.uniform(-1, 1))
    page.wait_for_timeout(random.randint(50, 150))
    page.mouse.up()
    time.sleep(random.uniform(*_DEFAULT_CFG['post_action_delay']))


def wiggle(page):
    """原地小圆调整手位(test10 同款)。"""
    radius = random.uniform(*_DEFAULT_CFG['wiggle_radius'])
    duration = random.uniform(*_DEFAULT_CFG['wiggle_duration'])
    cx, cy = 100, 100
    try:
        got = page.evaluate('() => [window.__t15Mx || 100, window.__t15My || 100]')
        if isinstance(got, (list, tuple)) and len(got) == 2:
            cx, cy = float(got[0]), float(got[1])
    except Exception as e:  # noqa: BLE001 读不到手位就用默认圆心, 不拦轨迹
        _log('trace', '手位读取失败(用默认 100,100): %s' % type(e).__name__)
    steps = max(8, int(duration * 30))
    angle_start = random.uniform(0, math.pi * 2)
    for i in range(steps):
        angle = angle_start + (i / steps) * math.pi * 2 * random.choice([1, -1])
        page.mouse.move(cx + radius * math.cos(angle) + random.uniform(-1, 1),
                        cy + radius * math.sin(angle) + random.uniform(-1, 1))
        time.sleep(duration / steps)


def humanized_click(page, target):
    """拟人化点击: 贝塞尔接近 + 短停顿 + click。"""
    time.sleep(random.uniform(*_DEFAULT_CFG['pre_action_delay']))
    ex, ey = target
    ax = ex + random.uniform(25, 70) * random.choice([-1, 1])
    ay = ey + random.uniform(20, 60) * random.choice([-1, 1])
    page.mouse.move(ax, ay)
    for x, y in _bezier_path_dense((ax, ay), (ex, ey)):
        page.mouse.move(x, y)
        time.sleep(random.uniform(0.005, 0.014))
    page.mouse.move(ex, ey)
    page.wait_for_timeout(random.randint(80, 200))
    page.mouse.click(ex, ey)
    time.sleep(random.uniform(*_DEFAULT_CFG['post_action_delay']))


# ── 检测/提取(test10 同款) ────────────────────────────────────────
def captcha_visible(page) -> bool:
    """验证码浮层是否在场(doubao_browser._captcha_visible 同款, is_visible 不等待)。"""
    for sel in ("iframe[src*='captcha']", "iframe[class*='captcha']", '#captcha_container',
                "div[class*='captcha_verify']", "div[id*='captcha']"):
        try:
            if page.locator(sel).first.is_visible():
                return True
        except Exception:
            continue
    return False


def _get_iframe_bbox(page):
    """抓豆包 captcha 跨域 iframe 的页面坐标 bbox(抓不到返回 None)。"""
    for sel in ('#captcha_container', "div[id*='captcha']", "div[class*='captcha_verify']"):
        try:
            iframe = page.locator('%s iframe' % sel).first
            if iframe.count() == 0:
                continue
            bb = iframe.bounding_box()
            if bb and bb.get('width', 0) > 100 and bb.get('height', 0) > 100:
                return bb
        except Exception:
            continue
    return None


def _extract_captcha_text(page):
    """遍历所有 frame 读题目文字(豆包 captcha 在跨域 iframe, 主 frame 读不到)。"""
    texts = []
    try:
        frames = list(page.frames)
    except Exception:
        return ''
    for frame in frames:
        try:
            if frame == page.main_frame:
                continue
            t = frame.evaluate(
                "() => { try { return document.body ? document.body.innerText : ''; }"
                " catch (e) { return ''; } }")
        except Exception:
            continue
        if not t:
            continue
        url = getattr(frame, 'url', '') or ''
        if 'verifycenter' in url or 'captcha' in url or any(k in t for k in ('拖动', '符合', '验证码')):
            texts.append(t.strip()[:300])
    return '\n'.join(texts)


def _risk_popup_hit(page):
    """字节全局风控弹窗(5014/502"网络环境较差")关键词命中(空串=未命中)。"""
    for frame in page.frames:
        try:
            text = frame.evaluate(
                "() => { try { return document.body ? document.body.innerText : ''; }"
                " catch (e) { return ''; } }")
        except Exception:
            continue
        if not text:
            continue
        for kw in RISK_POPUP_KEYWORDS:
            if kw in text:
                return kw
    return ''


def _try_dismiss_risk_popup(page):
    js = r"""() => {
        const labels = ['确定', '知道了', '重试'];
        const nodes = document.querySelectorAll('button, div[role="button"], span');
        for (const n of nodes) {
            const t = (n.innerText || '').trim();
            if (!t || t.length > 6) continue;
            if (!labels.some(l => t.includes(l))) continue;
            const st = getComputedStyle(n);
            if (st.display === 'none' || st.visibility === 'hidden') continue;
            const r = n.getBoundingClientRect();
            if (r.width < 5 || r.height < 5) continue;
            n.click();
            return t;
        }
        return '';
    }"""
    for frame in page.frames:
        try:
            hit = frame.evaluate(js)
        except Exception:
            continue
        if hit:
            return hit
    return ''


_STILL_CAPTCHA_JS = r"""() => {
    const iframes = document.querySelectorAll('iframe[src*="verifycenter"]');
    for (const f of iframes) {
        const st = getComputedStyle(f);
        if (st.display === 'none') continue;
        if (st.visibility === 'hidden') continue;
        if (parseFloat(st.opacity || '1') < 0.01) continue;
        const r = f.getBoundingClientRect();
        if (r.width > 50 && r.height > 50) return true;
    }
    return false;
}"""


def _still_captcha(page) -> bool:
    """唯一判据(test10 2026-10-20 定案): 可见的 verifycenter iframe 在=未通过。
    答对 → iframe 被移除; 答错 → 换新题(iframe 还在)。异常按"仍在"处理。"""
    try:
        return bool(page.evaluate(_STILL_CAPTCHA_JS))
    except Exception as e:
        _log('check', 'captcha 状态检测异常(按仍在处理): %s' % e)
        return True


def _popup_clip(page):
    """验证码弹窗区域(iframe 外扩 22px 并夹进视口), 2026-10-30(问题4)。

    用户诉求: 上传总后台的截图只截"豆包弹窗"(题目+九宫格), 不再整页 —— 整页图里
    弹窗只占中间一小块, 日志详情里 9 次判定看到的是同一张全屏图, 没法核对。
    返回 clip dict(带 pad_x/pad_y = iframe 在弹窗截图内的偏移); 拿不到几何返回 None。
    """
    try:
        bb = _get_iframe_bbox(page)
        if not bb:
            return None
        vw, vh = page.evaluate('() => [window.innerWidth || 0, window.innerHeight || 0]')
        pad = 22.0
        ix, iy = float(bb['x']), float(bb['y'])
        iw, ih = float(bb['width']), float(bb['height'])
        x0 = max(0.0, ix - pad)
        y0 = max(0.0, iy - pad)
        x1 = ix + iw + pad
        y1 = iy + ih + pad
        if isinstance(vw, (int, float)) and vw > 0:
            x1 = min(x1, float(vw))
        if isinstance(vh, (int, float)) and vh > 0:
            y1 = min(y1, float(vh))
        w, h = x1 - x0, y1 - y0
        if w < 100 or h < 100:
            return None
        return {'x': x0, 'y': y0, 'width': w, 'height': h,
                'pad_x': ix - x0, 'pad_y': iy - y0}
    except Exception:
        return None


def _save_screenshot(page, label, want_clip: bool = False):
    """截图落盘(paths.data_dir('captcha')/, 环形保留 100 张, 排障用)。

    want_clip=True 只截验证码弹窗区域(2026-10-30 问题4); 返回 (path, clip),
    clip=None 表示整页截图(拿不到弹窗几何/clip 失败时兜底)。
    """
    try:
        d = paths.data_dir('captcha')
        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]
        path = os.path.join(d, '%s_%s.png' % (ts, label))
        clip = _popup_clip(page) if want_clip else None
        if clip:
            try:
                page.screenshot(path=path, clip=clip)
            except Exception as e:  # noqa: BLE001 clip 失败退整页
                _log('shot', '弹窗截图失败(%s), 退整页' % str(e)[:80])
                clip = None
                page.screenshot(path=path)
        else:
            page.screenshot(path=path)
        files = []
        for f in os.listdir(d):
            full = os.path.join(d, f)
            if os.path.isfile(full) and f.endswith('.png'):
                files.append((os.path.getmtime(full), full))
        files.sort()
        while len(files) > SCREENSHOT_KEEP:
            old = files.pop(0)[1]
            try:
                os.remove(old)
            except OSError as e:  # noqa: BLE001 旧图清理失败只留痕, 不影响本次截图
                _log('shot', '旧截图清理失败 %s: %s' % (old, e))
        return path, clip
    except Exception as e:
        _log('shot', '截图失败: %s' % e)
        return '', None


def detect_captcha(page):
    """DOM 检测九图 captcha(9 子图坐标 + 拖放槽 + 提交按钮); 失败返回 None/dict(ok=False)。"""
    try:
        return page.evaluate(r"""() => {
            const containerSelectors = [
                '#captcha_container',
                'div[class*="captcha_verify"]',
                'div[id*="captcha"]:not([id*="container"])',
            ];
            let container = null;
            for (const sel of containerSelectors) {
                const el = document.querySelector(sel);
                if (el && el.offsetParent !== null) { container = el; break; }
            }
            if (!container) return {ok: false, reason: 'no captcha container'};
            const itemSelectors = [
                '[class*="grid-item"]', '[class*="puzzle-piece"]', '[class*="image-cell"]',
                '[class*="captcha-cell"]', 'div[class*="captcha"] > div > div', 'div[class*="captcha"] img',
            ];
            let items = [];
            for (const sel of itemSelectors) {
                const found = container.querySelectorAll(sel);
                if (found.length >= 4 && found.length <= 12) { items = Array.from(found); break; }
            }
            if (items.length < 4) {
                items = Array.from(container.querySelectorAll('div')).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 30 && r.width < 200 && r.height > 30 && r.height < 200;
                });
            }
            if (items.length < 4) return {ok: false, reason: 'items=' + items.length};
            const rects = items.map(el => {
                const r = el.getBoundingClientRect();
                return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
            });
            let target = null;
            for (const sel of ['[class*="target"]', '[class*="slot"]', '[class*="placeholder"]',
                               '[class*="drop-zone"]', '[class*="drop"]']) {
                const el = container.querySelector(sel);
                if (el) {
                    const r = el.getBoundingClientRect();
                    target = {x: r.left + r.width / 2, y: r.top + r.height / 2};
                    break;
                }
            }
            if (!target) {
                const r = container.getBoundingClientRect();
                target = {x: r.left + r.width / 2, y: r.bottom - 50};
            }
            let submit = null;
            for (const sel of ['button[class*="submit"]', 'button[class*="verify"]',
                               'button[class*="confirm"]', '[role="button"][class*="submit"]']) {
                try {
                    const el = container.querySelector(sel);
                    if (el) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            submit = {x: r.left + r.width / 2, y: r.top + r.height / 2};
                            break;
                        }
                    }
                } catch (e) {}
            }
            return {ok: true, items: rects, target, submit, itemCount: items.length};
        }""")
    except Exception as e:
        _log('detect', 'detect 异常: %s' % e)
        return None


def _extract_items_via_locator(page):
    """locator 兜底抓 9 子图(test10 同款: 主 frame → iframe → iframe 几何估算)。"""
    selectors = [
        "img[class*='captcha']", "img[class*='grid']", "img[class*='puzzle']",
        "img[class*='cell']", "img[class*='item']", "[class*='captcha'] img",
        "[class*='grid'] img", "[class*='nine-grid'] img", 'img',
    ]
    items = []
    for container_sel in ('#captcha_container', "div[class*='captcha_verify']",
                          "div[id*='captcha']", "[class*='captcha-dialog']", "[class*='captcha-modal']"):
        try:
            container = page.locator(container_sel).first
            if container.count() == 0:
                continue
            for item_sel in selectors:
                try:
                    count = container.locator(item_sel).count()
                except Exception:
                    continue
                if 4 <= count <= 12:
                    locs = container.locator(item_sel)
                    for i in range(count):
                        try:
                            bb = locs.nth(i).bounding_box()
                            if bb and 30 < bb['width'] < 250:
                                items.append({'x': bb['x'] + bb['width'] / 2,
                                              'y': bb['y'] + bb['height'] / 2,
                                              'w': bb['width'], 'h': bb['height']})
                        except Exception:  # noqa: BLE001 元素可能在遍历间隙消失/被遮挡, 跳过该块
                            pass
                    if items:
                        _log('extract', '主 frame 命中 %s/%s items=%d' % (container_sel, item_sel, len(items)))
                        return items
        except Exception:
            continue

    for container_sel in ('#captcha_container', "div[id*='captcha']", "div[class*='captcha_verify']"):
        try:
            container = page.locator(container_sel).first
            if container.count() == 0:
                continue
            if container.locator('iframe').first.count() == 0:
                continue
            fl = page.frame_locator('%s iframe' % container_sel).first
            _log('extract', '尝试 iframe 内查找: %s' % container_sel)
            for item_sel in selectors:
                try:
                    locs = fl.locator(item_sel)
                    count = locs.count()
                except Exception:
                    continue
                if 4 <= count <= 12:
                    for i in range(count):
                        try:
                            bb = locs.nth(i).bounding_box()
                            if bb and 30 < bb['width'] < 250:
                                items.append({'x': bb['x'] + bb['width'] / 2,
                                              'y': bb['y'] + bb['height'] / 2,
                                              'w': bb['width'], 'h': bb['height']})
                        except Exception:  # noqa: BLE001 元素可能在遍历间隙消失/被遮挡, 跳过该块
                            pass
                    if items:
                        _log('extract', 'iframe 命中 %s items=%d' % (item_sel, len(items)))
                        return items
        except Exception:
            continue

    # 兜底: iframe 几何估算(380x560 实测系数, test10 同款)
    iframe_bb = _get_iframe_bbox(page)
    if iframe_bb and iframe_bb.get('width', 0) > 100 and iframe_bb.get('height', 0) > 100:
        x0, y0 = iframe_bb['x'], iframe_bb['y']
        w, h = iframe_bb['width'], iframe_bb['height']
        cell_w, cell_h = w * 110.0 / 380.0, h * 110.0 / 560.0
        for row in range(3):
            for col in range(3):
                items.append({
                    'x': x0 + w * (0.1974 + 0.3026 * col),
                    'y': y0 + h * (0.2339 + 0.2143 * row),
                    'w': cell_w, 'h': cell_h,
                })
        target = {'x': x0 + w / 2, 'y': y0 + h - 80}
        submit = {'x': x0 + w - 50, 'y': y0 + h - 35}
        _log('extract', 'iframe 几何估算 items=%d' % len(items))
        return {'items': items, 'target': target, 'submit': submit}
    return items


def _grid_bands(iframe_bb):
    w, h = float(iframe_bb['width']), float(iframe_bb['height'])
    sx, sy = w / _GRID_STD_SIZE[0], h / _GRID_STD_SIZE[1]
    rows = [(int(y0 * sy), int(y1 * sy)) for (y0, y1) in _GRID_STD_ROWS]
    cols = [(int(x0 * sx), int(x1 * sx)) for (x0, x1) in _GRID_STD_COLS]
    return rows, cols


# ── MiniMax 视觉选图(远程配置下发才启用) ──────────────────────────
_MINIMAX_PROMPT = (
    "这是豆包'请选择所有符合描述的图片，并拖拽到下方'九宫格人机验证码的截图。"
    "每张候选图片的左上角都盖了一个红色圆形数字徽标(1~9),徽标数字就是该图的编号,"
    "直接按徽标识别,不要自己按位置数格子。"
    "请严格按两步作答:"
    "第一步:读出顶部题目原文,并逐张用不超过 12 个字描述编号 1~9 每张图片的主体"
    "(如'3:一只金毛犬'),描述时只陈述看到的东西,不预先对题;"
    "第二步:基于第一步的描述,判断哪些编号**明确符合**题目描述,判定标准"
    "(验证服务器要求精确匹配,多选任何一张或漏选任何一张都算失败):"
    "a.只选图片主体**本身就是**题目所说类别的物品;"
    "b.区分'类别成员'和'关联物':音箱/唱片机/留声机能播放音乐但不是乐器,"
    "运动鞋/毛巾常出现在健身房但先问'它本身是锻炼器材吗',"
    "鸟窝/鸟笼与鸟相关但不是鸟——关联物、容器、背景道具一律不选;"
    "c.玩具/模型/手办/绘画/刺绣/屏幕画面里的内容不算(除非题目明确包含);"
    "d.答案张数由题目和图片内容决定,1~9 张都可能,不要预设张数;"
    "e.拿不准、勉强沾边、需要脑补联想的坚决不选,但一眼明确符合的一张都不能漏。"
    "只输出一个 JSON 对象,格式:"
    "{\"prompt\":\"题目原文\",\"desc\":{\"1\":\"...\",\"2\":\"...\",...},\"indices\":[编号数字]}"
    ",indices 从小到大排列,不要输出任何其他文字或解释。"
)

_MINIMAX_PROMPT_V3 = (
    "这是豆包'请选择所有符合描述的图片,并拖拽到下方'九宫格人机验证码。"
    "下面先给你题目区域的截图,然后按顺序逐张给出 9 张候选图片:"
    "每张图片前面紧挨着的那行文字'图N'就是该图的编号,编号以文字为准,与位置无关。"
    "请严格按两步作答:"
    "第一步:读出题目原文,并逐张用不超过 12 个字描述图 1~9 每张图片的主体"
    "(如'图3:一只金毛犬'),描述时只陈述看到的东西,不预先对题;"
    "第二步:基于第一步的描述,判断哪些编号**明确符合**题目描述,判定标准"
    "(验证服务器要求精确匹配,多选任何一张或漏选任何一张都算失败):"
    "a.只选图片主体**本身就是**题目所说类别的物品;"
    "b.区分'类别成员'和'关联物':音箱/唱片机/留声机能播放音乐但不是乐器,"
    "运动鞋/毛巾常出现在健身房但先问'它本身是锻炼器材吗',"
    "鸟窝/鸟笼与鸟相关但不是鸟——关联物、容器、背景道具一律不选;"
    "c.玩具/模型/手办/绘画/刺绣/屏幕画面里的内容不算(除非题目明确包含);"
    "d.答案张数由题目和图片内容决定,1~9 张都可能,不要预设张数;"
    "e.拿不准、勉强沾边、需要脑补联想的坚决不选,但一眼明确符合的一张都不能漏。"
    "只输出一个 JSON 对象,格式:"
    "{\"prompt\":\"题目原文\",\"desc\":{\"1\":\"...\",\"2\":\"...\",...},\"indices\":[编号数字]}"
    ",indices 从小到大排列,不要输出任何其他文字或解释。"
)


def _minimax_chat(cfg, content_blocks):
    """调 MiniMax Anthropic Messages 接口, 返回 (text, err)。"""
    url = cfg['base_url'] + '/anthropic/v1/messages'
    model = _vision_model(cfg['model'])
    body = {
        'model': model,
        'messages': [{'role': 'user', 'content': content_blocks}],
        'max_tokens': 16384,
        'temperature': 0.2,
    }
    headers = {
        'Content-Type': 'application/json',
        'anthropic-version': '2023-06-01',
        'Authorization': 'Bearer ' + cfg['api_key'],
        'x-api-key': cfg['api_key'],
    }
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'),
                                 headers=headers, method='POST')
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=MINIMAX_TIMEOUT) as resp:
            data = json.loads(resp.read().decode('utf-8', 'replace'))
    except urllib.error.HTTPError as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8', 'replace')[:300]
        except Exception:  # noqa: BLE001 响应体读不到就只报状态码
            pass
        return '', 'HTTP %s: %s' % (e.code, detail)
    except Exception as e:
        return '', 'request_error: %s' % e
    if data.get('type') == 'error':
        return '', str((data.get('error') or {}).get('message') or 'unknown_error')
    for blk in data.get('content') or []:
        if isinstance(blk, dict) and blk.get('type') == 'text':
            return str(blk.get('text') or ''), None
    return '', '响应无 text 块 stop_reason=%s' % data.get('stop_reason')


def _img_block(png_bytes):
    return {'type': 'image',
            'source': {'type': 'base64', 'media_type': 'image/png',
                       'data': base64.b64encode(png_bytes).decode('ascii'), 'detail': 'high'}}


def _prepare_vision_image(screenshot_path, crop_bbox=None, grid_bands=None):
    """合并大图模式: 裁弹窗 → 裁九宫格(去拖放槽) → 放大 2.5 倍 → 画红色编号徽标。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
        img = Image.open(screenshot_path).convert('RGB')
        if crop_bbox:
            x0, y0 = int(crop_bbox['x']), int(crop_bbox['y'])
            w, h = int(crop_bbox['width']), int(crop_bbox['height'])
            img = img.crop((x0, y0, x0 + w, y0 + h))
        if grid_bands:
            row_bands, col_bands = grid_bands
            gy0, gy1 = row_bands[0][0], row_bands[-1][1]
            gx0, gx1 = col_bands[0][0], col_bands[-1][1]
            img = img.crop((max(0, gx0 - 6), 0, min(img.width, gx1 + 6), min(img.height, gy1 + 6)))
            scale = 2.5
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
            draw = ImageDraw.Draw(img)
            cell_h = (gy1 - gy0) / 3.0 * scale
            font = None
            for fp in _BADGE_FONT_CANDIDATES:
                try:
                    font = ImageFont.truetype(fp, int(cell_h * 0.34))
                    break
                except Exception:
                    continue
            r = int(cell_h * 0.17)
            for ri, (ry0, _ry1) in enumerate(row_bands):
                for ci, (cx0, _cx1) in enumerate(col_bands):
                    num = ri * 3 + ci + 1
                    bx = int((cx0 - (gx0 - 6)) * scale) + r + 4
                    by = int(ry0 * scale) + r + 4
                    draw.ellipse((bx - r, by - r, bx + r, by + r), fill=(230, 30, 30))
                    text = str(num)
                    if font:
                        tw = draw.textlength(text, font=font)
                        th = font.size
                        draw.text((bx - tw / 2, by - th / 2 - font.size * 0.12), text,
                                  font=font, fill=(255, 255, 255))
                    else:
                        draw.text((bx - 4, by - 6), text, fill=(255, 255, 255))
        else:
            img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        return buf.getvalue(), 'image/png'
    except Exception as e:
        _log('vision', '裁剪/放大截图失败, 发原图: %s' % e)
        try:
            with open(screenshot_path, 'rb') as f:
                return f.read(), 'image/png'
        except Exception:
            return None, None


def _prepare_vision_cells(screenshot_path, crop_bbox, grid_bands):
    """逐张子图模式(test10 2026-10-20 定案, 消除合并大图的混叠误判)。"""
    try:
        from PIL import Image
        img = Image.open(screenshot_path).convert('RGB')
        if crop_bbox:
            x0, y0 = int(crop_bbox['x']), int(crop_bbox['y'])
            w, h = int(crop_bbox['width']), int(crop_bbox['height'])
            img = img.crop((x0, y0, x0 + w, y0 + h))
        row_bands, col_bands = grid_bands
        row_bands, col_bands = _normalize_grid_bands(row_bands, col_bands, img.width, img.height)
        cells = []
        for ri, (ry0, ry1) in enumerate(row_bands):
            for ci, (cx0, cx1) in enumerate(col_bands):
                num = ri * 3 + ci + 1
                cell = img.crop((max(0, cx0 - 3), max(0, ry0 - 3),
                                 min(img.width, cx1 + 3), min(img.height, ry1 + 3)))
                cell = cell.resize((cell.width * 3, cell.height * 3), Image.LANCZOS)
                buf = io.BytesIO()
                cell.save(buf, format='PNG')
                cells.append((num, buf.getvalue()))
        if len(cells) != 9:
            return None
        prompt_png = None
        qy1 = row_bands[0][0]
        if qy1 > 24:
            strip = img.crop((0, 0, img.width, qy1))
            strip = strip.resize((strip.width * 2, strip.height * 2), Image.LANCZOS)
            buf = io.BytesIO()
            strip.save(buf, format='PNG')
            prompt_png = buf.getvalue()
        return cells, prompt_png
    except Exception as e:
        _log('vision', '逐张子图裁剪失败, 退回合并大图: %s' % e)
        return None


def _normalize_grid_bands(row_bands, col_bands, max_w, max_h):
    """把像素/几何检测偏窄的行列带补齐到中位带宽(test10 同款, 防裁掉子图一角)。"""
    def _fix(bands, limit):
        widths = sorted(b1 - b0 for b0, b1 in bands)
        med = widths[len(widths) // 2]
        fixed = []
        for i, (b0, b1) in enumerate(bands):
            need = med - (b1 - b0)
            if need > med * 0.15:
                if i == 0:
                    b0 = max(0, b0 - need)
                elif i == len(bands) - 1:
                    b1 = min(limit, b1 + need)
                else:
                    half = need // 2
                    b0 = max(fixed[i - 1][1] + 2, b0 - half)
                    b1 = min(bands[i + 1][0] - 2, b1 + (need - half))
            fixed.append((b0, b1))
        return fixed
    return _fix(list(row_bands), max_h), _fix(list(col_bands), max_w)


def _minimax_pick_images(cfg, screenshot_path, captcha_text='', crop_bbox=None,
                         grid_bands=None, cells_ready=None):
    """视觉判定该拖哪几张: 逐张子图优先, 合并大图兜底。indices 空=判定失败。
    2026-10-30(完美解决): cells_ready(DOM 精确截取)优先于几何裁剪。"""
    plans = []
    if cells_ready:
        cells, prompt_png = cells_ready
        blocks = [{'type': 'text', 'text': _MINIMAX_PROMPT_V3}]
        if captcha_text:
            blocks[0]['text'] += ('\n(参考:DOM 读到的题目文字如下,若与截图一致请以它为准)\n'
                                  + captcha_text[:200])
        if prompt_png:
            blocks.append({'type': 'text', 'text': '题目区域截图:'})
            blocks.append(_img_block(prompt_png))
        for num, png in cells:
            blocks.append({'type': 'text', 'text': '图%d:' % num})
            blocks.append(_img_block(png))
        plans.append(('per_cell', blocks))
    elif grid_bands:
        pack = _prepare_vision_cells(screenshot_path, crop_bbox, grid_bands)
        if pack:
            cells, prompt_png = pack
            blocks = [{'type': 'text', 'text': _MINIMAX_PROMPT_V3}]
            if captcha_text:
                blocks[0]['text'] += ('\n(参考:DOM 读到的题目文字如下,若与截图一致请以它为准)\n'
                                      + captcha_text[:200])
            if prompt_png:
                blocks.append({'type': 'text', 'text': '题目区域截图:'})
                blocks.append(_img_block(prompt_png))
            for num, png in cells:
                blocks.append({'type': 'text', 'text': '图%d:' % num})
                blocks.append(_img_block(png))
            plans.append(('per_cell', blocks))
    img_bytes, media_type = _prepare_vision_image(screenshot_path, crop_bbox, grid_bands)
    if img_bytes:
        blocks = [
            {'type': 'image',
             'source': {'type': 'base64', 'media_type': media_type,
                        'data': base64.b64encode(img_bytes).decode('ascii'), 'detail': 'high'}},
            {'type': 'text', 'text': _MINIMAX_PROMPT},
        ]
        if captcha_text:
            blocks[-1]['text'] += ('\n(参考:DOM 读到的题目文字如下,若与截图一致请以它为准)\n'
                                   + captcha_text[:200])
        plans.append(('merged', blocks))
    if not plans:
        return {'prompt': '', 'indices': [], 'raw': ''}

    text, err = '', None
    for mode, blocks in plans:
        tries = 2 if mode == 'per_cell' else 1
        for try_no in range(1, tries + 1):
            text, err = _minimax_chat(cfg, blocks)
            if not err:
                break
            _log('minimax', '调用失败(%s 第%d次): %s' % (mode, try_no, err))
            if err.startswith('HTTP 4') or try_no >= tries:
                break
            time.sleep(20)
        if not err:
            break
    if err:
        return {'prompt': '', 'indices': [], 'raw': err}
    out = {'prompt': '', 'indices': [], 'raw': text}
    m = re.search(r'\{.*\}', text, re.S)
    if not m:
        return out
    try:
        parsed = json.loads(m.group(0))
    except Exception:
        return out
    out['prompt'] = str(parsed.get('prompt') or '')
    raw_idx = parsed.get('indices')
    if isinstance(raw_idx, (int, str)):
        raw_idx = [raw_idx]
    seen = set()
    for v in raw_idx or []:
        try:
            i1 = int(v)
        except Exception:
            continue
        if 1 <= i1 <= 9 and i1 not in seen:
            seen.add(i1)
            out['indices'].append(i1 - 1)
    out['indices'].sort()
    _log('minimax', '判定成功 prompt=%r indices=%s'
         % (out['prompt'], [i + 1 for i in out['indices']]))
    return out


# ── 主入口 ────────────────────────────────────────────────────────
def attempt_solve(page, account_key: str = '', skip_detect: bool = False,
                  llm_cfg: dict = None, log_fn=None) -> dict:
    """对当前 page 的九宫格验证码自动尝试一次(test10 同款语义: 败一次即返回)。

    llm_cfg: 显式传入优先; 缺省用 set_llm_cfg 注入的远程配置; 都没有 → 随机策略。
    """
    if log_fn:
        set_log(log_fn)
    _t0 = time.time()
    cfg = llm_cfg or get_llm_cfg()
    if not (isinstance(cfg, dict) and cfg.get('api_key') and cfg.get('base_url')):
        cfg = None

    # 本次求解尝试的唯一 ID: 截图上传(before/after)与 AI 判定日志按它关联,
    # 总后台 AI 配置管理日志详情可同时看到截图与逐图判定
    attempt_id = uuid.uuid4().hex[:24]
    stats = _Stats(account_key)
    if stats.is_quota_exceeded():
        _log('summary', '本轮拒绝(今日配额用尽) attempts=%d key=%s'
             % (stats.attempts_today, account_key))
        return {'solved': False, 'attempts_this_call': 0, 'attempts_today': stats.attempts_today,
                'remaining_today': 0, 'screenshot_paths': [], 'reason': 'daily_quota_exceeded'}
    max_attempts = stats.remaining_today_for()

    screenshots = []
    last_reason = ''
    attempt = 0
    for attempt in range(1, max_attempts + 1):
        _log('attempt', '#%d start key=%s consecutive_fails=%d'
             % (attempt, account_key, stats.consecutive_fails))
        sp, sp_clip = _save_screenshot(page, 'before_n%d' % attempt, want_clip=True)
        if sp:
            screenshots.append(sp)
            _upload_shot_async(attempt_id, sp, 'before', account_key)

        info = None
        if not skip_detect:
            info = detect_captcha(page)
        if skip_detect or (info and not info.get('ok')):
            extract_result = _extract_items_via_locator(page)
            if isinstance(extract_result, dict):
                items = extract_result.get('items') or []
                target = extract_result.get('target') or {'x': 0, 'y': 0}
                submit = extract_result.get('submit') or target
            else:
                items = extract_result or []
                bbox = _get_iframe_bbox(page)
                if bbox:
                    target = {'x': bbox['x'] + bbox['width'] / 2,
                              'y': bbox['y'] + bbox['height'] / 2}
                    submit = {'x': bbox['x'] + bbox['width'] / 2,
                              'y': bbox['y'] + bbox['height'] - 30}
                else:
                    target = {'x': 640, 'y': 400}
                    submit = {'x': 640, 'y': 500}
            if items and len(items) >= 2:
                info = {'ok': True, 'items': items, 'target': target, 'submit': submit,
                        'itemCount': len(items)}
            else:
                return {'solved': False, 'attempts_this_call': attempt - 1,
                        'attempts_today': stats.attempts_today,
                        'remaining_today': max(0, DAILY_LIMIT - stats.attempts_today),
                        'screenshot_paths': screenshots, 'reason': 'no_items'}

        if not info or not info.get('ok'):
            # 拿不到 captcha 视为已通过(可能刚好消失), 让主流程继续
            return {'solved': True, 'attempts_this_call': attempt - 1,
                    'attempts_today': stats.attempts_today,
                    'remaining_today': max(0, DAILY_LIMIT - stats.attempts_today),
                    'screenshot_paths': screenshots, 'reason': 'captcha_disappeared'}

        items = info.get('items') or []
        target = info.get('target') or {'x': 0, 'y': 0}
        submit = info.get('submit') or target
        if len(items) < 2:
            stats.record_attempt(success=False)
            last_reason = 'items_too_few(%d)' % len(items)
            break

        # 选图(2026-10-28 定案; 2026-10-30 问题3/4 重构为"识别一个拖一个"):
        # 多选型(题目含"所有符合"等/文字读不到)先走平台单图通道 —— 9 路并发各判一张,
        # 判定一张立刻拖一张(拖拽与剩余图推理重叠, 不再撞豆包验证码超时);
        # 流式一无所获才退整题通道(_server_pick 拆九问/合包 → 直连 captcha_llm),
        # 再退 test10 拍板的随机单图策略(单选型拖第 2/3 张)。
        chosen_list = []
        captcha_text = _extract_captcha_text(page)
        select_all = any(mk in captcha_text for mk in SELECT_ALL_MARKERS)
        _log('attempt', '#%d 题目=%r select_all=%s' % (attempt, captcha_text[:60], select_all))

        slot_x_offsets = (-55.0, 0.0, 55.0)
        tgt = (target['x'], target['y'])
        sub_btn = (submit['x'], submit['y'])
        drag_state = {'count': 0, 'failed': False, 'err': ''}

        def _drag_idx(idx: int) -> bool:
            """拖第 idx 张(0-based, 落点分散 + y 上提, test10 2026-10-20 修复同款)。"""
            chosen = items[idx]
            source = (chosen['x'], chosen['y'])
            k = drag_state['count']
            tgt_n = (tgt[0] + slot_x_offsets[k % 3] + random.uniform(-6, 6),
                     tgt[1] - 15.0 + random.uniform(-7, 7))
            _log('attempt', '#%d drag idx=%d src=%s tgt=%s(第%d张)'
                 % (attempt, idx, source, tgt_n, k + 1))
            try:
                if k:
                    time.sleep(random.uniform(0.2, 0.45))
                wiggle(page)
                humanized_drag(page, source, tgt_n)
                drag_state['count'] += 1
                return True
            except Exception as e:
                drag_state['failed'] = True
                drag_state['err'] = 'drag_error:%s' % e
                return False

        if select_all or not captcha_text:
            # 2026-10-30(完美解决): 优先 DOM 精确截取 9 子图(与拖拽 items 同源选择器,
            # 像素级精确); 失败才退回"弹窗截图+几何带裁剪"(1.0.49 实测几何带已失准,
            # 第 8 格裁到的是会话背景图)。DOM 截图与拖拽用同一批元素, 编号=拖拽下标+1。
            try:
                dom_cells = _dom_cell_shots(page)
            except Exception as e:  # noqa: BLE001 DOM 截图链路任何异常都退回老路径
                _log('vision', 'DOM 精确截取异常(退回几何裁剪): %s' % str(e)[:90])
                dom_cells = None
            cells_ready = (dom_cells, None) if dom_cells else None
            # 2026-10-30(问题4): before 截图已改成"只截弹窗", 视觉裁剪用的 iframe 坐标
            # 必须换成"弹窗图内"坐标(pad 偏移), 否则九宫格裁片区会整体偏移; 弹窗几何
            # 拿不到(整页截图兜底)时沿用视口坐标。
            if sp_clip:
                iframe_bb = {'x': float(sp_clip.get('pad_x') or 0.0),
                             'y': float(sp_clip.get('pad_y') or 0.0),
                             'width': 0.0, 'height': 0.0, '_from_clip': True}
                _full_bb = _get_iframe_bbox(page)
                if _full_bb:
                    iframe_bb['width'] = float(_full_bb['width'])
                    iframe_bb['height'] = float(_full_bb['height'])
                if iframe_bb['width'] <= 0 or iframe_bb['height'] <= 0:
                    iframe_bb = _get_iframe_bbox(page)
            else:
                iframe_bb = _get_iframe_bbox(page)
            verdict_picks = []       # 流式判定命中的子图下标(自愈补拖用, 2026-10-30 问题4)

            def _on_verdict(n, matched, desc):
                if drag_state['failed']:
                    return
                if matched is None:
                    _log('ai', '图%s 未获判定(跳过, 不拖)' % n)
                    return
                _log('ai', '逐图判定: 图%s=%s%s' % (n, str(desc)[:10], '✓' if matched else '✗'))
                if matched and 0 <= n - 1 < len(items):
                    verdict_picks.append(n - 1)
                    _drag_idx(n - 1)

            if _SERVER_SOLVER is not None:
                ok_n, fail_n = _server_pick_stream(sp, captcha_text, iframe_bb,
                                                   account_key, _on_verdict,
                                                   attempt_id=attempt_id,
                                                   cells_ready=cells_ready)
                _log('attempt', '#%d 流式判定收官: 成功=%d 失败=%d 已拖=%d'
                     % (attempt, ok_n, fail_n, drag_state['count']))
            # 自愈补拖(2026-10-30 问题4): 线上 1.0.49 两连实测"单图判定命中 7 张却一张
            # 没拖"(回调链路异常), 然后落到 per_cell 合包链路被误选 6 张拖错。这里不看
            # 原因只看结果 —— 判定在手就直接按判定补拖, 不给误选链路机会。
            if not drag_state['count'] and verdict_picks and not drag_state['failed']:
                _log('attempt', '#%d 流式回调零拖拽但已获判定 %s, 直接按判定补拖'
                     % (attempt, [i + 1 for i in verdict_picks]))
                for _idx in [i for i in verdict_picks if 0 <= i < len(items)]:
                    if not _drag_idx(_idx):
                        break
            # 流式一无所获(通道不可用/无任何判定且没拖上) → 整题通道兜底
            if not drag_state['count'] and not drag_state['failed']:
                picked = None
                if _SERVER_SOLVER is not None:
                    picked = _server_pick(sp, captcha_text, iframe_bb, account_key,
                                          attempt_id=attempt_id, cells_ready=cells_ready)
                    if not picked.get('indices') and cfg:
                        _log('attempt', '平台识别未出结果(%s), 退直连配置'
                             % (picked.get('raw') or '')[:60])
                if not (picked and picked.get('indices')) and cfg:
                    picked = _minimax_pick_images(cfg, sp, captcha_text,
                                                  crop_bbox=iframe_bb,
                                                  grid_bands=_grid_bands(iframe_bb) if iframe_bb else None,
                                                  cells_ready=cells_ready)
                if picked:
                    chosen_list = [i for i in picked.get('indices') or [] if 0 <= i < len(items)]
                    if not chosen_list:
                        _log('attempt', 'AI 判定失败(%s), 退随机策略' % (picked.get('raw') or '')[:80])
        if not chosen_list and not drag_state['count'] and not drag_state['failed']:
            chosen_idx = random.choice(RANDOM_INDEX_CHOICES)
            chosen_list = [min(chosen_idx, len(items) - 1)]

        pre_submit_captcha_text = _extract_captcha_text(page)

        # 兜底链路(整批判定)的批量拖拽; 流式路径已在回调里边判边拖
        for n, chosen_idx in enumerate(chosen_list):
            if drag_state['failed']:
                break
            if not _drag_idx(chosen_idx):
                break
        if drag_state['failed']:
            last_reason = drag_state['err']
            stats.record_attempt(success=False)
            break

        # 提交(拖完登记动画留 0.9~1.6s)
        if info.get('submit'):
            try:
                time.sleep(random.uniform(0.5, 0.9))
                humanized_click(page, sub_btn)
            except Exception as e:
                _log('attempt', '提交点击异常: %s' % e)
        time.sleep(random.uniform(0.8, 1.4))
        sp2, _clip2 = _save_screenshot(page, 'after_n%d' % attempt, want_clip=True)
        if sp2:
            screenshots.append(sp2)
            _upload_shot_async(attempt_id, sp2, 'after', account_key)

        # 字节全局风控双判据(①弹窗关键词 ②题目唯一 ID 没变=提交被吞)
        risk_reason = ''
        risk_kw = _risk_popup_hit(page)
        if not risk_kw:
            time.sleep(1.0)
            risk_kw = _risk_popup_hit(page)
        if risk_kw:
            risk_reason = 'network_risk_popup:%s' % risk_kw
            _try_dismiss_risk_popup(page)
        else:
            try:
                post_text = _extract_captcha_text(page)
            except Exception:
                post_text = ''
            if (pre_submit_captcha_text and post_text
                    and post_text == pre_submit_captcha_text):
                risk_reason = 'network_risk_popup:same_puzzle_id'
        if risk_reason:
            _log('attempt', '#%d 字节风控拦截(%s), 不计失败' % (attempt, risk_reason))
            return {'solved': False, 'attempts_this_call': attempt,
                    'attempts_today': stats.attempts_today,
                    'remaining_today': max(0, DAILY_LIMIT - stats.attempts_today),
                    'next_backoff_seconds': 90.0,
                    'screenshot_paths': screenshots, 'reason': 'network_risk_popup'}

        # 消失判定(可见 verifycenter iframe 为唯一标准, 1.2s 后复检防换题空窗)
        still = _still_captcha(page)
        if not still:
            time.sleep(1.2)
            still = _still_captcha(page)
        if not still:
            _a, _f, _s = stats.record_attempt(success=True)
            _log('summary', '验证码通过 attempts_today=%d success_today=%d key=%s'
                 % (_a, _s, account_key))
            return {'solved': True, 'attempts_this_call': attempt,
                    'attempts_today': _a, 'remaining_today': max(0, DAILY_LIMIT - _a),
                    'screenshot_paths': screenshots, 'reason': 'captcha_disappeared'}

        _a, _f, _s = stats.record_attempt(success=False)
        last_reason = 'captcha_still_visible'
        _log('attempt', '#%d FAIL still_captcha, consecutive_fails=%d attempts=%d'
             % (attempt, _f, _a))
        break   # test10 口径: 败一次即返回, 调用方刷新页面重发换新题

    _log('summary', '本轮未通过 reason=%s attempts=%d key=%s 总耗时=%.1fs'
         % (last_reason or 'exhausted', stats.attempts_today, account_key,
            time.time() - _t0))
    return {'solved': False, 'attempts_this_call': attempt,
            'attempts_today': stats.attempts_today,
            'remaining_today': max(0, DAILY_LIMIT - stats.attempts_today),
            'next_backoff_seconds': stats.compute_backoff_seconds(),
            'screenshot_paths': screenshots, 'reason': last_reason or 'exhausted'}

# -*- coding: utf-8 -*-
"""清晰度档位与秒数成本(2026-11-24, 对标竞品 720p/1080p/2K/4K 档位调度)。

竞品按分辨率档位计费/调度; 我们侧对应为「任务秒数成本 = 成片时长 × 档位
倍率」, 队列派发前用账号剩余秒数配额做准入与择号(见 account_health /
queue_manager._claim)。倍率口径: 分辨率翻档生成成本近似翻倍, 2K≈4×720p、
4K≈8×720p; 远程配置可整体校准(apply_config), 不硬编码死。
"""
import re

# 档位 → 720p 基准倍率
TIERS = {'720p': 1.0, '1080p': 2.0, '2k': 4.0, '4k': 8.0}
DEFAULT_TIER = '720p'
# 单镜兜底时长(秒): 提示词/参数都没带时长时按 5 秒估
DEFAULT_DURATION = 5
# 提示词里的时长表达: "15 秒" / "时长：10s" / "10秒"
_DUR_RE = re.compile(r'(\d{1,3})\s*(?:秒|s\b|s(?![a-z]))', re.IGNORECASE)
# 提示词里的分辨率表达: 720P/1080p/2K/4K。不用 \b —— Python3 把汉字当词字符,
# "分辨率4K" 紧贴汉字时 \b 匹配不到; 改用非字母数字邻接断言(仍防 "128kb"/"4kg" 误伤)
_RES_RE = re.compile(r'(?<![0-9a-zA-Z])(720p|1080p|2160p|1440p|2k|4k)(?![0-9a-zA-Z])',
                     re.IGNORECASE)
_RES_ALIAS = {'1440p': '2k', '2160p': '4k'}


def normalize(v) -> str:
    """任意输入归一到档位 key('2K'→'2k', '1440P'→'2k', 未知→720p)。"""
    v = str(v or '').strip().lower()
    v = _RES_ALIAS.get(v, v)
    return v if v in TIERS else DEFAULT_TIER


def tier_label(v) -> str:
    """档位展示名('2k'→'2K')。"""
    return {'720p': '720P', '1080p': '1080P', '2k': '2K', '4k': '4K'}.get(
        normalize(v), '720P')


def cost_seconds(resolution, duration) -> int:
    """单任务秒数成本 = max(1, ceil(时长 × 档位倍率))。时长非法按兜底 5s。"""
    try:
        dur = float(duration)
    except (TypeError, ValueError):
        dur = 0.0
    if dur <= 0:
        dur = DEFAULT_DURATION
    mult = TIERS[normalize(resolution)]
    return max(1, int(-(-float(dur) * mult // 1)))


def estimate_task(params: dict = None, prompt: str = '') -> dict:
    """估一个任务的(档位, 时长, 秒数成本)。优先 params, 缺失时从提示词抓。

    返回 {'resolution': '1080p', 'duration': 15, 'seconds': 30}。prompt 抓取
    只做兜底: 分镜/画布任务时长常写进提示词("时长：6 秒")。"""
    params = params if isinstance(params, dict) else {}
    res = normalize(params.get('resolution') or params.get('quality')
                    or params.get('tier'))
    dur = params.get('duration') or params.get('seconds') or 0
    try:
        dur = float(dur)
    except (TypeError, ValueError):
        dur = 0.0
    text = str(prompt or '')
    if dur <= 0:
        m = _DUR_RE.search(text)
        dur = float(m.group(1)) if m else 0.0
    if not params.get('resolution') and not params.get('quality') \
            and not params.get('tier'):
        m = _RES_RE.search(text)
        if m:
            res = normalize(m.group(1))
    if dur <= 0:
        dur = DEFAULT_DURATION
    return {'resolution': res, 'duration': dur,
            'seconds': cost_seconds(res, dur)}

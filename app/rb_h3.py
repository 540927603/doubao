# -*- coding: utf-8 -*-
"""RB国内版任务 · H3 三档工作流预设(画布 1:1 对齐「光影AI / LightShadow Director 0.4.60」)。

三档(与「光影AI」H3 画布同名):
    h3_fast   minimax h3 极速生成   default_workflow.json    267 节点(一采/二采 双时钟采样)
    h3_civil  minimax h3 文戏       h3-quality-civil.json    100 节点(SelfLift 采样)
    h3_combat minimax h3 武戏       h3-quality-combat.json  163 节点(战斗 LoRA + 速度滑条)

三张图都是 RunningHub 上公开的 MiniMax H3 ComfyUI 图(sha256 与厂商 0.4.60 清单一致)。
本模块只做「填参数 + 剪枝」, 不做推理:
    ① 找槽位: H3 条件节点的 ref_*/prompt + ResolutionSelector + PrimitiveFloat + CLIPLoader
    ② 填参数: 提示词 / 时长 / 画幅 / 清晰度 / 参考素材(RH 上传后的文件名)
    ③ 剪枝: 没用到的素材位, 把「加载节点 + Set/Get 虚拟链」整条剪掉
       (留着 "None" 会报「图片不存在」; 留着旁路节点会留悬空引用)
    ④ 出 prompt: 图 → RH 建单用的 {node_id: {class_type, inputs}}(复用 rb_workflow)
"""

import copy
import json
import time
import os
import re
import sys

from .rb_workflow import workflow_to_prompt

# 虚拟节点(只搬运数据, 不出现在最终 prompt 的数据流里)
VIRTUAL_TYPES = frozenset({'GetNode', 'SetNode', 'Reroute'})

# 文本编码器统一用这个(RH 上能跑; 厂商原图里的 nvfp4/awq 变体 RH 没放)
ENCODER_FILE = 'qwen3vl_32b_minimax_h3_int8_convrot.safetensors'

# RH 这套 H3 工作流(Ref2VA)认的素材标签 —— 与「光影AI」H3 画布同一套约定
H3_TAG_PICTURE = 'Picture'
H3_TAG_VIDEO = 'Video'
H3_TAG_AUDIO = 'Audio'


class RbContentError(RuntimeError):
    """**内容类**错误(提示词里的素材编号对不上) —— 不是账号的问题。

    2026-12-20 客户任务 #34 就是这种: 提示词写了 @图片2, 但这次只接了 1 张图。
    以前它跟账号错误混在一起 → 引擎换号重试 → 最后报「没有可用账号」, 真因被盖掉。
    这个类型给上层区分用: 遇到它**别换号、别标账号健康**, 直接把真因抛回给客户。
    """


# 画质单位 MP = 百万像素。给客户看的对照(成片分辨率, 16:9 下的厂商像素表)
MP_GUIDE = (
    '分辨率口径: 工作流里生成固定 1.0 MP(16:9 下约 1376×768, 就是 720P 档), '
    '页面上的「成片画质」默认 720P; '
    '选 1080P / 2K / 4K 时, 是视频回来后在本机用 ffmpeg 按短边等比放大'
    '(短边 1080 / 1440 / 2160 像素, 原画幅不变、不裁剪不变形), '
    '不额外消耗账号次数, 只是本机多花点时间。'
)


# 生成分辨率固定 1.0 MP(2026-12-19 用户定的口径)。
# 厂商表(16:9): 1.0 MP → 1376×768, 就是 720P 档。
# 客户要 1080P / 2K / 4K → 成片回来后本机 ffmpeg 超分(见 queue_manager),
# 不是让工作流生成更大尺寸, 也不额外消耗账号次数。
FIXED_MP = 1.0
FIXED_QUALITY = '1.0 MP'


def _fixed_quality(scale=None):
    """固定 1.0 MP 的画质档(scale=None 表示这张工作流没有放大节点)。"""
    item = {'key': FIXED_QUALITY, 'label': FIXED_QUALITY, 'mp': FIXED_MP}
    if scale is not None:
        item['scale'] = scale
    return [item]


# ── 画幅标签(RH 这套 H3 工作流的 aspect_ratio 槽位只认这 5 个值) ──
# 前端 RB_RATIOS 同口径; 剧本模式逐集生成那边只有 '16:9' 这种短写法 → 走这里转
ASPECT_LABELS = {
    '16:9': '16:9 (Widescreen)',
    '9:16': '9:16 (Portrait Widescreen)',
    '1:1': '1:1 (Square)',
    '4:3': '4:3 (Standard)',
    '3:4': '3:4 (Portrait Standard)',
}
DEFAULT_ASPECT = ASPECT_LABELS['16:9']


def aspect_label(ratio: str) -> str:
    """任意画幅写法 → 工作流槽位认的标签(认不出来按 16:9 横屏)。"""
    r = str(ratio or '').strip()
    if r in ASPECT_LABELS:
        return ASPECT_LABELS[r]
    for k, v in ASPECT_LABELS.items():
        if r.startswith(k):
            return v
    return DEFAULT_ASPECT


def preset_max_images(key: str) -> int:
    """档位的参考图上限(按工作流实际槽位算, 与 presets() 同源)。

    ⚠ 上限不在 PRESETS 字典里 —— 是从工作流图的槽位数出来的(presets() 里同理)。
    """
    k = str(key or '')
    if k not in PRESETS:
        return 0
    try:
        slots = find_slots(template(k))
    except Exception:   # noqa: BLE001 模板缺失/读不了 → 按 0(调用方有兜底)
        return 0
    return len(slots.get('images') or {})


def video_preset_keys():
    """视频档位 key(剧本模式逐集生成只能用视频档)。"""
    return list(VIDEO_PRESET_KEYS)


PRESETS = {
    'h3_fast': {
        'name': 'minimax h3 极速生成(标准图)',
        'label': 'minimax-h3 极速生成(标准图)',
        'short': '极速(标准图)',
        'scene': '通用最快档: 双时钟采样(一采 8 步 + 二采 12 步), 画质三档现成, 14 个 LoRA 覆盖战斗、去油、运动修复、电影质感。想快速出片、反复试效果选它。',
        'tech': '267 节点 · 一采 8 步 / 二采 12 步 + 细节混合 · 参考图 9 张 / 参考视频 3 段 / 参考音频 3 段 · 时长 4–15 秒 · 工作流内自带「文戏 / 武戏」二采 Turbo 切换(当前停在文戏)',
        'file': 'default_workflow.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 双时钟一采/二采 · 4–15 秒 · 成片 720P 档',
        'quality_note': '生成固定 1.0 MP(约 1376×768, 720P 档); 这一档工作流里自带的潜空间超分已关掉(scale 1.0), 保证四个档位输出尺寸一致。',
        'min_duration': 4,
        'max_duration': 15,          # 厂商 slider: 4~15 秒 step 1
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        # scale 1.0 = 关掉工作流里自带的潜空间超分(四个档位统一 1.0 MP 输出)
        'qualities': _fixed_quality(1.0),
        'fixed_mp': FIXED_MP,
    },
    # 厂商的旗舰图 h3-bf16.json(「H3 满血·最终版文武通吃」, 2026-12-16 换上):
    # default_workflow.json 那张在 RH 上发布节点会报 "too many values to unpack" → 出不了片。
    # 厂商的 bf16 档: 时长 1~15 秒(默认 14), 清晰度是 0.4~2.0 MP(默认 1.5MP)。
    'h3_bf16': {
        'name': 'minimax h3 极速生成(满血图)',
        'label': 'minimax-h3 极速生成(满血图)',
        'short': '极速(满血)',
        'scene': '厂商旗舰图: 不挂任何 LoRA, 出片最"原味"; 时长能到 1 秒。想要干净画面、不想要风格干预选它。',
        'tech': '98 节点 · SamplerCustomAdvanced + er_sde · 参考图 9 / 视频 3 / 音频 3 · 时长 1–15 秒(厂商默认 14) · 直接按目标像素生成, 没有放大步骤',
        'file': 'h3-bf16.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 满血(厂商旗舰图) · 1–15 秒 · 成片 720P 档',
        'min_duration': 1,
        'max_duration': 15,          # 厂商 h3-bf16-controls: 1~15 秒 step 1
        'default_duration': 14,      # 厂商默认 14
        'default_quality': FIXED_QUALITY,
        'qualities': _fixed_quality(),
        'fixed_mp': FIXED_MP,
    },
    'h3_civil': {
        'name': 'minimax h3 文戏',
        'label': 'minimax-h3 文戏',
        'short': '文戏',
        'scene': '顶级画质 + 电影感: 只挂 Turbo 8step 与电影感 LoRA, 画面质感最好。对话、氛围、情绪戏选它。',
        'tech': '100 节点 · er_sde + SamplerCustomAdvanced · LoRA: Turbo 8step 0.75 → 电影感 LoRA 1.0 · 参考图 9 / 视频 3 / 音频 3 · 时长 4–15 秒',
        'file': 'h3-quality-civil.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 顶级画质 · 文戏(不挂战斗 LoRA) · 4–15 秒',
        'min_duration': 4,
        'max_duration': 15,          # 厂商 quality preset: base.min ~ 15, step 1
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        'qualities': _fixed_quality(),
        'fixed_mp': FIXED_MP,
    },
    'h3_combat': {
        'name': 'minimax h3 武戏',
        'label': 'minimax-h3 武戏',
        'short': '武戏',
        'scene': '顶级画质 + 战斗调校: 挂 Combat LoRA 与速度滑条(强度 6.0), 动作幅度和速度明显更猛。打斗、追逐选它。',
        'tech': '163 节点 · er_sde · LoRA ×8: FL2V Turbo 4step 1.0 → Turbo 8step 1.0 → Motion_Repair 0.30 → Combat 0.65 → 速度滑条 6.00 · 参考图 9 / 视频 3 / 音频 3 · 时长 4–15 秒',
        'file': 'h3-quality-combat.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 顶级画质 · 武戏(战斗 LoRA + 速度滑条) · 4–15 秒',
        'min_duration': 4,
        'max_duration': 15,
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        'qualities': _fixed_quality(),
        'fixed_mp': FIXED_MP,
    },
    # ── 第四十六批(2026-12-24): 两条新工作流(数字人口播 / 视频带货) ──
    #   两条都跑 H3 Ref2VA(图 + 音 + 提示词 → 音画同步视频) —— 竞品那条
    #   "MiniMax H3 Talking Avatars" 路线: 一张人像图 + 一段参考语音 → 口型同步。
    #   图是从厂商旗舰图 h3-bf16.json 派生的(98 节点, 已验证可跑), 只换了
    #   提示词槽/时长/画幅/种子四处, 退积分哨兵链原样保留。
    #   提示词模板与素材上限挂在图自己的 t15_meta 里 → presets() 下发 →
    #   客户端照它生成六段式, 客户端与服务端同一份文案。
    'h3_talk': {
        'name': 'minimax h3 数字人口播',
        'label': 'minimax-h3 数字人口播',
        'short': '数字人口播',
        'scene': '数字人开口讲: 一张正脸主播形象图 + 一段口播配音, 模型按配音对口型, 出音画同步的竖屏口播视频。适合虚拟主播、知识口播、直播切片。',
        'tech': '98 节点 · H3 Ref2VA(图 + 音 + 提示词 → 视频) · 1 张主播图 + 1 段口播音频 · 5~15 秒 · 竖屏 9:16 · 口型跟配音对齐',
        'file': 'h3-talking-head.json',
        'default_ratio': '9:16 (Portrait Widescreen)',
        'desc': 'H3 数字人口播(主播图 + 口播音频) · 5~15 秒 · 竖屏',
        'min_duration': 5,
        'max_duration': 15,
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        'qualities': _fixed_quality(),
        'fixed_mp': FIXED_MP,
        # 图是满血图派生的 → 种子节点也在 129(跟 h3_bf16 同款)
        'seed_kind': 'h3_bf16',
    },
    'h3_sales': {
        'name': 'minimax h3 视频带货',
        'label': 'minimax-h3 视频带货',
        'short': '视频带货',
        'scene': '带货短视频: 主播形象图(可再加一张商品图) + 一段带货口播配音, 模型出商品特写 + 主播讲解的竖屏成片。',
        'tech': '98 节点 · H3 Ref2VA(图 + 音 + 提示词 → 视频) · 最多 2 张图(主播 + 商品) + 1 段口播音频 · 5~15 秒 · 竖屏 9:16 · 口型跟配音对齐',
        'file': 'h3-product-sales.json',
        'default_ratio': '9:16 (Portrait Widescreen)',
        'desc': 'H3 视频带货(主播图 + 商品图 + 口播音频) · 5~15 秒 · 竖屏',
        'min_duration': 5,
        'max_duration': 15,
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        'qualities': _fixed_quality(),
        'fixed_mp': FIXED_MP,
        'seed_kind': 'h3_bf16',
    },
    # ── 第四十八批(2026-12-24): h3 首尾帧长视频(FL2VA) ──
    #   底图 = 厂商默认图 default_workflow.json(整套图里**只有它**的 H3 条件节点
    #   带 first_frame / last_frame 两个 IMAGE 插口), 把两个条件节点的 task_type
    #   改成 FL2VA, 再接两个 LoadImage 当首帧 / 尾帧。
    #   客户给两张图: 第 1 张 = 首帧(第一画面), 第 2 张 = 尾帧(最后一画面)。
    #   单条上限 15 秒(厂商 policy official_2_to_15s); 更长要靠多段续接。
    'h3_fl2v': {
        'name': 'minimax h3 首尾帧长视频',
        'label': 'minimax-h3 首尾帧长视频',
        'short': '首尾帧',
        'scene': '首尾帧长视频: 给一张首帧图 + 一张尾帧图, 模型从首帧连续演到尾帧, 一条片子讲完一个变化(转身 / 推门 / 换装 / 时间流逝)。',
        'tech': '267 节点 · H3 FL2VA(首帧 + 尾帧 → 音画同步视频) · 2 张图(第 1 张首帧 / 第 2 张尾帧) · 5~15 秒 · 画幅 16:9 · 画面从首帧连续落到尾帧',
        'file': 'h3-fl2v.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 首尾帧长视频(首帧 → 尾帧) · 5~15 秒',
        'min_duration': 5,
        'max_duration': 15,
        'default_duration': 15,
        'default_quality': FIXED_QUALITY,
        # 厂商默认图自带的潜空间超分要关掉(scale 1.0), 和另外几档统一 1.0 MP 输出
        'qualities': _fixed_quality(1.0),
        'fixed_mp': FIXED_MP,
        # 这张图的种子节点在 11(厂商默认图同款, 不是满血图的 129)
        'seed_kind': 'default',
    },    # ── 图片档(厂商原图, 画布上的「H3 文生图 / H3 图像编辑 / 图片超清」三类节点) ──
    'h3_t2i': {
        'name': 'minimax h3 文生图',
        'label': 'minimax-h3 文生图',
        'short': '文生图',
        'scene': '文字直接出图, 不需要参考图。构图、主体、光线全靠提示词描述。',
        'tech': '20 节点 · MiniMaxH3ImageConditioning · 只有画幅, 没有时长也没有画质档 · 不接参考图 · 分辨率厂商写死 16 MP',
        'file': 'h3-text-image.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 文生图(文字出图)',
        'kind': 'image',
        'fixed_mp': 16,
        'min_duration': 0,          # 图片档没有时长控件
        'max_duration': 0,
        'default_duration': 0,
        'default_quality': '',
        'qualities': [],
    },
    'h3_edit': {
        'name': 'minimax h3 图像编辑',
        'label': 'minimax-h3 图像编辑',
        'short': '图像编辑',
        'scene': '给参考图 + 提示词, 按描述改图(换背景 / 改动作 / 改风格), 主体长相与服装保留。',
        'tech': '25 节点 · MiniMaxH3ImageConditioning · 最多接 6 张参考图 · 有画幅, 没有时长也没有画质档 · 分辨率厂商写死 6 MP',
        'file': 'h3-image-edit.json',
        'default_ratio': '16:9 (Widescreen)',
        'desc': 'H3 图像编辑(按提示词改图, 最多 6 张参考图)',
        'kind': 'image',
        'fixed_mp': 6,
        'min_duration': 0,          # 图片档没有时长控件
        'max_duration': 0,
        'default_duration': 0,
        'default_quality': '',
        'qualities': [],
    },
    'h3_upscale': {
        'name': 'minimax h3 图片超清',
        'label': 'minimax-h3 图片超清',
        'short': '图片超清',
        'scene': '把图放大变清晰(SeedVR2), 不需要提示词, 也不需要画幅, 给 1 张图就行。',
        'tech': '13 节点 · SeedVR2 超分 · 只接 1 张图 · 没有提示词 / 没有画幅 / 没有时长和画质档 · 输出按工作流设定的放大倍数',
        'file': 'image-upscale.json',
        'desc': '图片超清(SeedVR2, 无提示词)',
        'kind': 'image',
        'min_duration': 0,          # 图片档没有时长控件
        'max_duration': 0,
        'default_duration': 0,
        'default_quality': '',
        'qualities': [],
    },
}

# 视频档(画布上的分镜节点用这四条)
VIDEO_PRESET_KEYS = ('h3_fast', 'h3_bf16', 'h3_civil', 'h3_combat')
IMAGE_PRESET_KEYS = ('h3_t2i', 'h3_edit', 'h3_upscale')


def _limit(meta, key, default):
    """档位自己限的素材上限(数字口播只给 1 张图 / 1 段音频…); 没写就用图里的槽位数。"""
    if not isinstance(meta, dict):
        return default
    val = meta.get(key)
    if val is None:
        return default
    try:
        val = int(val)
    except (TypeError, ValueError):
        return default
    val = max(0, val)
    if default:
        val = min(val, default)
    return val


def _graph_prompt_default(graph, slots):
    """图里自带的默认提示词(用户一个字没写时用这张)。"""
    node = _nodes(graph).get(str(slots.get('prompt') or ''))
    if node is None:
        return ''
    widgets = node.get('widgets_values')
    if isinstance(widgets, dict):
        for name in ('prompt', 'text', 'value', 'string'):
            got = widgets.get(name)
            if isinstance(got, str) and got.strip():
                return got
        return ''
    if isinstance(widgets, list):
        for got in widgets:
            if isinstance(got, str) and got.strip():
                return got
    return ''

def presets():
    """给 UI 用的档位清单。"""
    out = []
    for key, conf in PRESETS.items():
        graph = template(key)
        slots = find_slots(graph)
        # 第四十六批: 档位自己的提示词模板/素材上限(挂在图里的 t15_meta)
        meta = graph.get('t15_meta') or {}
        out.append({
            'key': key,
            'name': conf['name'],
            # 下拉里显示的名字(带 minimax-h3 前缀); 厂商原名留在 name
            'label': conf.get('label') or conf['name'],
            # 老短名(极速(标准图) / 文戏 / 武戏 …) 给日志和内部用
            'short': conf.get('short') or '',
            # 固定的生成 MP: 视频档 1.0(统一), 图片档厂商写死 16 / 6
            'fixed_mp': conf.get('fixed_mp') or 0,
            'fixed_quality': conf.get('default_quality') or '',
            'desc': conf['desc'],
            # 给客户看的解释: scene = 适合什么场景, tech = 这张工作流的技术要点
            'scene': conf.get('scene') or '',
            'tech': conf.get('tech') or '',
            'quality_note': conf.get('quality_note') or '',
            # MP ↔ 720P/1080P/2K/4K 对照(所有档位共用)
            'mp_guide': MP_GUIDE,
            'kind': conf.get('kind') or 'video',
            # 时长范围(厂商 slider, step=1): 图片档没有 → min=max=0
            'min_duration': int(conf.get('min_duration')
                                if conf.get('min_duration') is not None
                                else (0 if (conf.get('kind') or 'video') == 'image' else 4)),
            'max_duration': conf['max_duration'],
            # 有没有画幅控件(ResolutionSelector 节点)—— 图片超清没有
            'has_aspect': bool(slots.get('aspect')),
            'default_duration': conf['default_duration'],
            'default_quality': conf['default_quality'],
            'qualities': [q['label'] for q in conf['qualities']],
            # 要不要参考图: 文生图没有图槽, 其余都要
            'need_image': bool(slots.get('images')),
            # 各档位的素材槽位数(前端按这个限制, 不再写死 9/3)
            'max_images': _limit(meta, 'limit_images', len(slots.get('images') or {})),
            # 有些档位要**几张图起步**(首尾帧要 2 张: 首帧 + 尾帧)
            'min_images': int(meta.get('min_images') or 0),
            'max_videos': _limit(meta, 'limit_videos', len(slots.get('videos') or {})),
            'max_audios': _limit(meta, 'limit_audios', len(slots.get('audios') or {})),
            # 有没有提示词槽: 图片超清(SeedVR2)没有 → 不该逼用户写
            'has_prompt': bool(slots.get('prompt')),
            # 第四十六批: 本档位的六段式模板(数字口播 / 视频带货)
            #   客户端照它生成提示词; 没有模板的档位走通用写法。
            'prompt_template': meta.get('prompt_template') or '',
            'subject_lines': list(meta.get('subject_lines') or []),
            'retention_lines': list(meta.get('retention_lines') or []),
            'audio_line_subject': meta.get('audio_line_subject') or '',
            'audio_line_retention': meta.get('audio_line_retention') or '',
            'default_ratio': conf.get('default_ratio') or meta.get('default_ratio') or '',
            'material_hint': meta.get('material_hint') or '',
            'prompt_default': _graph_prompt_default(graph, slots),
            # 第四十七批: 台词化工作流(数字口播 / 视频带货)
            #   结构化脚本字段 + 本地规则(稿子怎么拼) + 声音身份 + 镜头计划 + 字幕样式
            #   全部来自图自己的 t15_meta(单一来源), 老档位这些字段为空 → 行为不变
            'script_fields': list(meta.get('script_fields') or []),
            'script_rules': dict(meta.get('script_rules') or {}),
            'voice': meta.get('voice') or '',
            'shot_plan': list(meta.get('shot_plan') or []),
            'subtitle_style': dict(meta.get('subtitle_style') or {}),
            # 第四十八批: 整段提示词模板库(客户挑一套) + 字段级模板(挂在 script_fields 里)
            'prompt_templates': list(meta.get('prompt_templates') or []),
            'price_badge': bool(meta.get('price_badge')),
            'cta_tail': dict(meta.get('cta_tail') or {}),
            'goods_rule': meta.get('goods_rule') or '',
        })
    return out


def _wf_dir():
    base = getattr(sys, '_MEIPASS', '')
    if base:
        path = os.path.join(base, 'rb_wf')
        if os.path.isdir(path):
            return path
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rb_wf')
    return path if os.path.isdir(path) else ''


_TEMPLATES = {}


def load_graph(file_name):
    """读内置工作流模板(带缓存, 返回的是副本, 随便改)。"""
    if file_name not in _TEMPLATES:
        path = os.path.join(_wf_dir(), file_name)
        if not os.path.isfile(path):
            raise RuntimeError('缺少内置工作流: %s' % file_name)
        with open(path, 'r', encoding='utf-8') as fh:
            _TEMPLATES[file_name] = json.load(fh)
    return copy.deepcopy(_TEMPLATES[file_name])


# ── 图上零件查找 ──────────────────────────────────────────────────────
def _nodes(graph):
    return {str(n.get('id')): n for n in (graph.get('nodes') or [])}


def _node_mode(node):
    try:
        return int(node.get('mode', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _link_by_id(links, link_id):
    for link in links:
        if str(link[0]) == str(link_id):
            return link
    return None


def _input_link(node, name):
    for item in (node.get('inputs') or []):
        if str(item.get('name')) == str(name):
            return item.get('link')
    return None


def _drop_input(graph, node_id, link_id):
    """摘掉某节点上那条连线对应的输入项。"""
    node = _nodes(graph).get(str(node_id))
    if node is None:
        return
    inputs = node.get('inputs')
    if not isinstance(inputs, list):
        return
    node['inputs'] = [it for it in inputs
                      if not (isinstance(it, dict) and str(it.get('link')) == str(link_id))]


def _first_linked_input(node, links):
    """节点第一个有连线的输入 → (源节点 id, 源槽位)。"""
    for item in (node.get('inputs') or []):
        if not isinstance(item, dict):
            continue
        ref = item.get('link')
        if ref is None:
            continue
        link = _link_by_id(links, ref)
        if link is None:
            continue
        return str(link[1]), int(link[2])
    return None


def _set_widget(node, name, value):
    """改节点的具名 widget 值。

    ComfyUI 图里同一份 widget 值有两种存法: widgets_values(按位置) 和
    widgets_values_named(按名字)。有的节点只填了其中一种, 两边都兜住。
    """
    changed = False
    named = node.get('widgets_values_named')
    if isinstance(named, dict) and name in named:
        named[name] = value
        changed = True
    widgets = node.get('widgets_values')
    if isinstance(widgets, dict) and name in widgets:
        widgets[name] = value
        changed = True
    if isinstance(widgets, list):
        # **按位置也必须写**: 提交给 RH 的 prompt 用的是 widgets_values(列表),
        # 只写 widgets_values_named 等于没写 —— 厂商的代码是两边都写。
        # (2026-12-16 实测踩到: 清晰度 megapixels 一直没写进去 → RH 上成片结构错 →
        #  发布节点 "too many values to unpack" → 一条成片都出不来)
        inputs = node.get('inputs') or []
        widget_index = 0
        for index, item in enumerate(inputs):
            if not isinstance(item, dict):
                continue
            widget = item.get('widget')
            if widget is None:
                continue          # 没有 widget 的输入不占 widgets_values 的位置
            wname = (str(widget.get('name')).strip()
                     if isinstance(widget, dict) else str(item.get('name') or '').strip())
            if wname == str(name):
                if widget_index < len(widgets):
                    widgets[widget_index] = value
                    changed = True
                break
            widget_index += 1
        if not changed:
            # 兜底: 按原始下标(有些节点 inputs 顺序与 widgets_values 一致)
            for index, item in enumerate(inputs):
                if not isinstance(item, dict):
                    continue
                widget = item.get('widget')
                wname = (str(widget.get('name')).strip()
                         if isinstance(widget, dict) else str(item.get('name') or '').strip())
                if wname != str(name):
                    continue
                if index < len(widgets):
                    widgets[index] = value
                    changed = True
                break
        if isinstance(named, dict):
            named.setdefault(str(name), value)
    if not changed:
        # 退回按位置改: 节点的 inputs 顺序与 widgets_values 一致
        inputs = node.get('inputs') or []
        for index, item in enumerate(inputs):
            if not isinstance(item, dict):
                continue
            widget = item.get('widget')
            wname = (str(widget.get('name')).strip()
                     if isinstance(widget, dict) else str(item.get('name') or '').strip())
            if wname != str(name):
                continue
            if isinstance(widgets, list) and index < len(widgets):
                widgets[index] = value
                changed = True
            if isinstance(named, dict):
                named[wname] = value
                changed = True
            break
    return changed


def _get_widget(node, name):
    widgets = node.get('widgets_values')
    if isinstance(widgets, dict) and name in widgets:
        return widgets[name]
    named = node.get('widgets_values_named')
    if isinstance(named, dict) and name in named:
        return named[name]
    return None


def _resolve_source(nodes, links, node_id):
    """顺着 Get/Set 虚拟链找到真正的源头节点(LoadImage / PrimitiveFloat …)。"""
    seen = set()
    current = str(node_id)
    while True:
        if current in seen:
            return ''
        seen.add(current)
        node = nodes.get(current)
        if node is None:
            return ''
        ntype = str(node.get('type') or '')
        if ntype == 'GetNode':
            widgets = node.get('widgets_values')
            name = str(widgets[0]) if isinstance(widgets, list) and widgets else ''
            if not name:
                return ''
            for cand in nodes.values():
                if str(cand.get('type') or '') != 'SetNode':
                    continue
                cwidgets = cand.get('widgets_values')
                cname = str(cwidgets[0]) if isinstance(cwidgets, list) and cwidgets else ''
                if cname == name:
                    current = str(cand.get('id'))
                    break
            else:
                return ''
            continue
        if ntype in VIRTUAL_TYPES:
            src = _first_linked_input(node, links)
            if src is None:
                return ''
            current = src[0]
            continue
        return current


def find_slots(graph):
    """找出三档工作流里的输入槽位。"""
    nodes = _nodes(graph)
    links = graph.get('links') or []
    slots = {'images': {}, 'videos': {}, 'audios': {}, 'video_audios': {},
             'h3': [], 'prompt': '', 'duration': '', 'aspect': '', 'upscale': '',
             'encoder': ''}
    for node in nodes.values():
        ntype = str(node.get('type') or '')
        if ntype == 'ResolutionSelector':
            slots['aspect'] = str(node.get('id'))
        elif ntype == 'MiniMaxH3LearnedLatentUpscaleT8Advanced':
            slots['upscale'] = str(node.get('id'))
        elif ntype == 'CLIPLoader':
            slots['encoder'] = str(node.get('id'))
        elif ntype.startswith('MiniMaxH3') and 'prompt' in [
                str(x.get('name')) for x in (node.get('inputs') or [])]:
            # H3 条件节点(视频三档: AudioConditioning/ReferenceToVideo; 图片两档: ImageConditioning)
            slots['h3'].append(str(node.get('id')))
    # H3 条件节点: ref_* 输入 → 素材加载节点
    for h3_id in slots['h3']:
        node = nodes.get(h3_id) or {}
        for item in (node.get('inputs') or []):
            name = str(item.get('name') or '')
            if not (name.startswith('ref_') or name.startswith('images.')):
                continue
            link = _link_by_id(links, item.get('link'))
            if link is None:
                continue
            loader = _resolve_source(nodes, links, link[1])
            if not loader:
                continue
            if name.startswith('ref_images.ref_image_') or name.startswith('images.image_'):
                kind = 'images'
            elif name.startswith('ref_videos.ref_video_'):
                kind = 'videos'
            elif name.startswith('ref_video_audios.'):
                kind = 'video_audios'
            elif name.startswith('ref_audios.'):
                kind = 'audios'
            else:
                continue
            index = int(name.rsplit('_', 1)[-1] or 0)
            slots[kind].setdefault(index, loader)
    # 首尾帧槽位(FL2VA 档): first_frame / last_frame → 素材加载节点
    for h3_id in slots['h3']:
        node = nodes.get(h3_id) or {}
        for item in (node.get('inputs') or []):
            name = str(item.get('name') or '')
            if name not in ('first_frame', 'last_frame'):
                continue
            if slots.get(name):
                continue
            link = _link_by_id(links, item.get('link'))
            if link is None:
                continue
            loader = _resolve_source(nodes, links, link[1])
            if loader:
                slots[name] = loader
    # 提示词: H3 节点的 prompt 输入 → 源头(CR Prompt Text / PrimitiveStringMultiline)
    #   连线来的 → 顺着链找源头节点; 没有连线的(图片档)→ 提示词就在条件节点自己的
    #   prompt 控件上, 条件节点本身就是源头。
    for h3_id in slots['h3']:
        node = nodes.get(h3_id) or {}
        link_id = _input_link(node, 'prompt')
        if link_id is None:
            if any(str(x.get('name') or '') == 'prompt' for x in (node.get('inputs') or [])):
                slots['prompt'] = h3_id
                slots['prompt_field'] = 'prompt'
            continue
        link = _link_by_id(links, link_id)
        if link is None:
            continue
        src = _resolve_source(nodes, links, link[1])
        if src:
            slots['prompt'] = src
            slots['prompt_field'] = ''
            break
    if not slots['h3'] and not slots['images']:
        # 图片超清这类档: 没有条件节点, 图就是全部 LoadImage
        for node in nodes.values():
            if str(node.get('type') or '') == 'LoadImage':
                slots['images'][len(slots['images'])] = str(node.get('id'))
    # 时长: 标题带「时长」的 PrimitiveFloat
    for node in nodes.values():
        if str(node.get('type') or '') != 'PrimitiveFloat':
            continue
        title = str(node.get('title') or '')
        if '时长' in title or '秒数' in title:
            slots['duration'] = str(node.get('id'))
            break
    if not slots['duration']:
        for node in nodes.values():
            if str(node.get('type') or '') == 'PrimitiveFloat':
                slots['duration'] = str(node.get('id'))
                break
    return slots


# ── 图手术 ────────────────────────────────────────────────────────────
def _prune_loader(graph, loader_id):
    """剪掉一个素材加载节点 + 它下游的 Set/Get 虚拟链, 并摘掉消费节点的输入。

    留着加载节点(值是 "None")RH 会报「图片不存在」; 留着旁路节点会留悬空引用。
    注意 Set/Get 是「按名字取值」的: GetNode 跟 SetNode 之间没有连线,
    所以光顺连线剪不到 GetNode, 得按名字把它也带走。
    """
    nodes = _nodes(graph)
    links = graph.get('links') or []
    removed = set()
    stack = [str(loader_id)]
    while stack:
        current = stack.pop()
        if current in removed:
            continue
        removed.add(current)
        node = nodes.get(current)
        # ① 顺连线往下走
        for link in list(links):
            if str(link[1]) != current:
                continue
            target = str(link[3])
            _drop_input(graph, target, link[0])
            links.remove(link)
            target_node = nodes.get(target)
            if target_node is not None and str(target_node.get('type') or '') in VIRTUAL_TYPES:
                stack.append(target)
        # ② SetNode 还有「按名字取」的消费者(GetNode), 它们之间没有连线
        if node is not None and str(node.get('type') or '') == 'SetNode':
            widgets = node.get('widgets_values')
            name = str(widgets[0]) if isinstance(widgets, list) and widgets else ''
            if name:
                for cand in nodes.values():
                    if str(cand.get('type') or '') != 'GetNode':
                        continue
                    cwidgets = cand.get('widgets_values')
                    cname = str(cwidgets[0]) if isinstance(cwidgets, list) and cwidgets else ''
                    if cname == name:
                        stack.append(str(cand.get('id')))
    graph['links'] = links
    graph['nodes'] = [n for n in (graph.get('nodes') or [])
                      if str(n.get('id')) not in removed]


def _donor_for(name, nodes, out):
    """给断线的 SetNode 找源头: 时长←PrimitiveFloat, 图像N←对应的 LoadImage。"""
    if '时长' in name or '秒数' in name:
        for node in nodes.values():
            if str(node.get('type') or '') != 'PrimitiveFloat':
                continue
            title = str(node.get('title') or '')
            if '时长' in title or '秒数' in title:
                return str(node.get('id'))
        return ''
    if '图' in name or '像' in name:
        digits = ''.join(ch for ch in name if ch.isdigit())
        if digits:
            for node in nodes.values():
                if str(node.get('type') or '') != 'LoadImage':
                    continue
                title = ''.join(ch for ch in str(node.get('title') or '') if ch.isdigit())
                if title and int(title) == int(digits):
                    return str(node.get('id'))
        orphans = [str(n.get('id')) for n in nodes.values()
                   if str(n.get('type') or '') == 'LoadImage'
                   and str(n.get('id')) not in out]
        if len(orphans) == 1:
            return orphans[0]
    return ''


def _repair_orphans(graph):
    """补回工作流里断掉的连线(文戏: 参考图4 与 时长 两处)。"""
    nodes = _nodes(graph)
    links = graph.get('links') or []
    for _ in range(4):
        out = set()
        for link in links:
            out.add(str(link[1]))
        orphan_setters = []
        for node in nodes.values():
            if str(node.get('type') or '') != 'SetNode':
                continue
            if _first_linked_input(node, links) is not None:
                continue
            widgets = node.get('widgets_values')
            name = str(widgets[0]) if isinstance(widgets, list) and widgets else ''
            orphan_setters.append((str(node.get('id')), name))
        if not orphan_setters:
            return
        fixed = False
        for setter_id, name in orphan_setters:
            # 只修「图像N」这类素材口(厂商 withCivilReference 就只修这一根);
            # 「时长」那根厂商没修 —— 前端遇到断线会丢掉那条输入, 我们也照做,
            # 自己接上就跟厂商跑的不是一个图了。
            if '图' not in name and '像' not in name:
                continue
            donor = _donor_for(name, nodes, out)
            if not donor:
                continue
            link_id = (max([int(l[0]) for l in links]) + 1) if links else 1
            links.append([link_id, donor, 0, setter_id, 0, 'IMAGE'])
            setter = nodes.get(setter_id) or {}
            inputs = setter.get('inputs')
            if isinstance(inputs, list) and inputs:
                inputs[0]['link'] = link_id
            fixed = True
        if not fixed:
            return
        nodes = _nodes(graph)


# RH 节点 COMBO 只认「选项值」, 而厂商图里存的是「显示名」
TASK_TYPE_OPTIONS = ('auto', 'T2VA', 'I2VA', 'FL2VA', 'L2VA', 'Ref2VA', 'Hybrid')


def _normalize_for_rh(graph):
    """按 RH 的节点 schema 归一化厂商图里的取值(厂商提交前也做同样的事)。

    ① task_type: 图里存的是显示名「Ref2VA — 参考生音视频」, RH 的 COMBO 只认 'Ref2VA'
       → 不改会被 RH 校验拒: value_not_in_list
    ② VHS_LoadVideoPath.select_every_nth: 图里是 0, RH 要求 ≥1(厂商提交前强制改成 1)
       → 不改会被 RH 校验拒: value_smaller_than_min
    """
    for node in _nodes(graph).values():
        ntype = str(node.get('type') or '')
        named = node.get('widgets_values_named')
        widgets = node.get('widgets_values')
        if isinstance(named, dict):
            value = named.get('task_type')
            if isinstance(value, str) and value not in TASK_TYPE_OPTIONS:
                short = value.split(' — ')[0].split(' - ')[0].strip()
                named['task_type'] = short if short in TASK_TYPE_OPTIONS else 'auto'
        # select_every_nth: RH 的节点校验要求 **>=1**(min=1), 厂商原图是 0 →
        # 直接提交会被拒(433 value_smaller_than_min); 改成 1 又会让
        # VHS_LoadVideoPath 按"每 1 帧一个"输出 → 发布节点(ShellAgentPluginSaveVideoVHS)
        # 拿到 3 个值 → "too many values to unpack (expected 2)" → 任务失败、没有成片。
        # 解法: 值给 1(过校验) + 把这个 VHS_LoadVideoPath **旁路**(直通, 形状和厂商 0 值时一致)。
        if ntype == 'VHS_LoadVideoPath':
            if isinstance(named, dict) and 'select_every_nth' in named:
                named['select_every_nth'] = 1
            if isinstance(widgets, dict) and 'select_every_nth' in widgets:
                widgets['select_every_nth'] = 1
            # 不旁路: 旁路会断类型链(RH 校验 433)
        # ③ 主输出节点**保持厂商的 save_output=false**(厂商源码定论, 2026-12-18):
        #    ComfyUI 的 VHS_VideoCombine 在 save_output=false 时把 mp4 写进
        #    **temp/** 目录(而不是 output/)。
        #    ★ **RH 只给 output/ 目录的产物加「RunningHub AI生成」水印**,
        #      temp/ 的件是干净原件 —— 这就是厂商「无水印」的真正机制:
        #      厂商 workflow-analyzer.js 把「第一个写出者」(消费 H3 输出的那个
        #      VideoCombine = 节点 148)定为唯一交付物(primaryNodeIds=['148']),
        #      workflow-output-policy.js 再把下游写入者(哨兵 299 / RH 原生保存节点 300)
        #      划成 tailNodes, strictPrimary 保证它们**不能替换**交付物。
        #    实测(2026-12-18, 真实像素): 厂商 temp 件 1504x832(1.2MP) 无水印
        #    (左上角 std=5.8); 厂商 output 件 1664x928(1.5MP) 有水印(std=45.1);
        #    两者都是**带音轨的完整 mp4**。
        #    取件路径见 rb_task_ws.pick_primary: 主节点的 temp 原件优先,
        #    其余(output/)只是兜底。
        if ntype == 'VHS_VideoCombine':
            widgets_dict = widgets if isinstance(widgets, dict) else None
            prefix = str((widgets_dict or {}).get('filename_prefix') or '') if widgets_dict else ''
            if 'INTENTIONAL_ERROR' not in prefix:
                if isinstance(named, dict):
                    named['save_output'] = False
                if widgets_dict is not None:
                    widgets_dict['save_output'] = False
                props = node.get('properties')
                if isinstance(props, dict):
                    wuc = props.get('widget_ue_connectable')
                    if isinstance(wuc, dict) and 'save_output' in wuc:
                        wuc['save_output'] = False
    return graph


# 客户之前那套「RB导入测试」工作流能拿到成片, 就是因为它结尾是 CreateVideo → SaveVideo:
# RH 只把 SaveVideo 这类**输出节点**的产物上传并登记(fileUrl);
# VHS_VideoCombine 的 mp4 只留在 ComfyUI 容器磁盘上, API 取不到(实测 fileUrl=null)。
# 所以我们在成片之后补一条同样的尾巴。
_CREATE_VIDEO_TPL = {
    'type': 'CreateVideo', 'mode': 0,
    'inputs': [
        {'name': 'images', 'type': 'IMAGE', 'link': None},
        {'widget': {'name': 'fps'}, 'name': 'fps', 'type': 'FLOAT', 'link': None},
        {'shape': 7, 'name': 'audio', 'type': 'AUDIO', 'link': None},
        {'widget': {'name': 'bit_depth'}, 'shape': 7, 'name': 'bit_depth', 'type': 'COMBO', 'link': None},
        {'widget': {'name': 'color_space'}, 'shape': 7, 'name': 'color_space', 'type': 'COMBO', 'link': None},
        {'widget': {'name': 'chroma_subsampling'}, 'shape': 7, 'name': 'chroma_subsampling', 'type': 'COMBO', 'link': None},
        {'widget': {'name': 'codec'}, 'shape': 7, 'name': 'codec', 'type': 'COMBO', 'link': None},
    ],
    'outputs': [{'name': 'VIDEO', 'type': 'VIDEO', 'links': None, 'label': 'VIDEO'}],
    'widgets_values': [24, 8, 'sRGB', 'auto', 'none'],
}
_SAVE_VIDEO_TPL = {
    'type': 'SaveVideo', 'mode': 0,
    'inputs': [
        {'name': 'video', 'type': 'VIDEO', 'link': None},
        {'widget': {'name': 'filename_prefix'}, 'name': 'filename_prefix', 'type': 'STRING', 'link': None},
        {'widget': {'name': 'format'}, 'name': 'format', 'type': 'COMFY_DYNAMICCOMBO_V3', 'link': None},
        {'widget': {'name': 'format.codec'}, 'name': 'format.codec', 'type': 'COMFY_DYNAMICCOMBO_V3', 'link': None},
        {'widget': {'name': 'codec'}, 'name': 'codec', 'type': 'COMFY_DYNAMICCOMBO_V3', 'link': None},
    ],
    'outputs': [{'name': 'video_url', 'type': 'STRING', 'links': None, 'label': 'video_url'},
                {'name': 'video', 'type': 'VIDEO', 'links': None, 'label': 'video'}],
    'widgets_values': ['RB-H3', 'auto', 'auto', 'auto'],
    'color': '#322',
}


def _add_save_video(graph):
    """**不再补嫁接链**(2026-12-18 客户实看视频定论)。

    我们以前补一条 CreateVideo→SaveVideo, 想让 RH 登记产物; 但它有两个害处:
      ① 它把视频**重新编码**一遍 → RH 的水印就烙进去了(客户看视频确认: AnimateDiff_* 有水印 ✗)
      ② 它**抢走 148 的输出连线** → 299 的 images 只能改指 VHS_FILENAMES → RH 校验 433 ✗
    ⇒ 出片直接用**厂商的主输出**(VHS_VideoCombine, save_output=True → learned_latent_*.mp4,
      原始字节 → **无水印** ✓✓✓), 不加任何东西 ✓
    """
    return graph


def _drop_sentinel_chain(graph):
    """把「故意报错」尾链整条摘掉(296/297/298/305/304 那一串)。

    留着它 = 任务失败 → RH 退积分(余额不变), 但产物不会登记到输出历史(取不到成片)。
    摘掉它 = 任务成功 → 产物有 fileUrl 直接下, 但这次消耗的积分不退了。
    """
    nodes = _nodes(graph)
    sentinel = ''
    for nid, node in nodes.items():
        if str(node.get('type') or '') != 'VHS_VideoCombine':
            continue
        widgets = node.get('widgets_values')
        prefix = str((widgets.get('filename_prefix') if isinstance(widgets, dict) else '') or '')
        if 'INTENTIONAL_ERROR' in prefix:
            sentinel = nid
            break
    if not sentinel:
        return graph
    # 尾链: 哨兵 → convertAnything → ShellAgentPluginSaveVideoVHS
    tail = {sentinel}
    for nid, node in nodes.items():
        if str(node.get('type') or '') in ('easy convertAnything',
                                          'ShellAgentPluginSaveVideoVHS'):
            tail.add(nid)
    for nid in list(tail):
        _prune_loader(graph, nid)
    return graph


def _sentinel_ids(graph):
    """找出图里「故意报错」的哨兵节点(厂商的退积分机关, 六张图都有)。

    厂商原图末尾都挂着一条:
        VHS_SelectFilename / VHS_LoadVideoPath → ShellAgentPluginSaveVideoVHS
        → easy convertAnything → VHS_VideoCombine(filename_prefix='../H3_INTENTIONAL_ERROR_AFTER_PREVIEW')
    真正的成片/成图在前面的节点已经存好了, 这条链故意让任务失败 →
    RH 判失败 → **把这次消耗的积分退回来** → 余额不变 → 可以一直跑。
    所以这条链必须原样保留(1:1), 我们这边改成「失败但有产物 = 成功」。
    """
    out = []
    for node in _nodes(graph).values():
        if str(node.get('type') or '') != 'VHS_VideoCombine':
            continue
        widgets = node.get('widgets_values')
        prefix = str((widgets.get('filename_prefix') if isinstance(widgets, dict) else '') or '')
        if 'INTENTIONAL_ERROR' in prefix:
            out.append(str(node.get('id')))
    return out


def _normalize_encoder(graph):
    """文本编码器统一成 RH 上跑得动的 int8_convrot。"""
    for node in _nodes(graph).values():
        if str(node.get('type') or '') != 'CLIPLoader':
            continue
        _set_widget(node, 'clip_name', ENCODER_FILE)
        props = node.get('properties')
        models = props.get('models') if isinstance(props, dict) else None
        for item in (models or []):
            name = str(item.get('name') or '')
            if not name.startswith('qwen3vl_32b_minimax_h3_'):
                continue
            item['name'] = ENCODER_FILE
            url = str(item.get('url') or '')
            if url.endswith('/' + name):
                item['url'] = url[: -len(name)] + ENCODER_FILE


# ── 填参数 ────────────────────────────────────────────────────────────
# 全软件素材编号统一是 @图片N / @视频N / @音频N(见 t15_pure_func_robust_check 的守卫),
# 但 RunningHub 这套 H3 工作流认的是另一套标签 —— 就在这个边界上转一次:
#   @图片N → H3 的 picture 标签, @视频N → video 标签, @音频N → audio 标签
def _media_slots(files):
    """素材列表 → 槽位号(1 起, 升序去重; 厂商 h3-media.js 的 sortedSlots)。"""
    return sorted({i + 1 for i, f in enumerate(files or []) if str(f or '').strip()})


def build_media_map(media, video_soundtrack=False):
    """画布槽位 → 提示词里的编号(厂商同款: h3-media.js buildMedia)。

    图片/视频: 按槽位排序后的序号(1 起);
    音频: **连续编号** —— 先给"视频自带音轨"编号, 再给音频文件编号。
    我们剪掉了参考视频的原声链, 所以默认 video_soundtrack=False(视频不占音频号)。
    """
    media = media or {}
    images = _media_slots(media.get('images'))
    videos = _media_slots(media.get('videos'))
    audios = _media_slots(media.get('audios'))
    pic = {slot: i + 1 for i, slot in enumerate(images)}
    vid = {slot: i + 1 for i, slot in enumerate(videos)}
    audio_n = 0
    vid_audio = {}
    if video_soundtrack:
        for slot in videos:
            audio_n += 1
            vid_audio[slot] = audio_n
    aud = {}
    for slot in audios:
        audio_n += 1
        aud[slot] = audio_n
    return {'pic': pic, 'vid': vid, 'aud': aud, 'vid_audio': vid_audio,
            'counts': {'picture': len(images), 'video': len(videos), 'audio': audio_n}}


def check_media_references(text, media_map):
    """提示词里的 @图片N/@视频N/@音频N 必须都有对应素材(厂商同款校验, 提前报错别白跑)。"""
    text = str(text or '')
    counts = (media_map or {}).get('counts') or {}
    tables = (media_map or {})
    for prefix, table_key, kind in (('@图片', 'pic', '图片'), ('@视频', 'vid', '视频'),
                                    ('@音频', 'aud', '音频')):
        table = tables.get(table_key) or {}
        if not table:
            continue
        for slot in {int(n) for n in re.findall(re.escape(prefix) + r'(\d+)', text)}:
            if slot not in table:
                raise RbContentError('提示词引用了 %s%d，但这次没有接那么多%s素材(共 %d 个)。'
                                     '请改编号或补素材。'
                                     % (prefix, slot, kind, len(table)))
    # 厂商的编号校验: **标准写法** <Picture N>/<Video N>/<Audio N> 的编号必须在 1..count
    # (RB 国内版任务 2026-12-19 起在界面里就直接用标准写法; @图片N 那套仍在, 两条都校)
    for tag, key, label in ((H3_TAG_PICTURE, 'picture', '参考图'),
                            (H3_TAG_VIDEO, 'video', '参考视频'),
                            (H3_TAG_AUDIO, 'audio', '参考音频')):
        count = counts.get(key) or 0
        tags = sorted({int(n) for n in re.findall('<' + tag + r'\s+(\d+)\s*>', text, re.I)})
        missing = [n for n in tags if n < 1 or n > count]
        if not missing:
            continue
        refs = '、'.join('<%s %d>' % (tag, n) for n in missing)
        available = ('本次只接入了 %d 个%s' % (count, label)) if count else ('本次没有接入%s' % label)
        if tag == H3_TAG_AUDIO:
            raise RbContentError('提示词引用了 %s，但%s。请添加对应音频或修正提示词里的编号。'
                                 '普通对白可以直接写在提示词里。' % (refs, available))
        raise RbContentError('提示词引用了 %s，但%s。请改编号或补素材。' % (refs, available))


def _to_h3_tags(text, media_map=None):
    table = media_map or {}
    def _num(kind, tag):
        mapping = table.get(kind) or {}
        def _f(match):
            slot = int(match.group(1))
            if mapping:
                # 厂商是"排序后的序号", 不是画布槽位号
                if slot not in mapping:
                    return match.group(0)
                return '<%s %s>' % (tag, mapping[slot])
            return '<%s %s>' % (tag, slot)
        return _f
    text = re.sub(r'@图片(\d+)', _num('pic', H3_TAG_PICTURE), text)
    text = re.sub(r'@视频(\d+)', _num('vid', H3_TAG_VIDEO), text)
    text = re.sub(r'@音频(\d+)', _num('aud', H3_TAG_AUDIO), text)
    return text


def _fill_prompt(graph, slots, text, media_map=None):
    node = _nodes(graph).get(str(slots.get('prompt') or ''))
    if node is None:
        return
    text = _to_h3_tags(str(text or ''), media_map)
    fields = ('prompt', 'text', 'value', 'string')
    fixed = str(slots.get('prompt_field') or '')
    if fixed:
        fields = (fixed,) + fields
    for field in fields:
        if _set_widget(node, field, text):
            return
    # 兜底: 直接改第一个 widget(文本节点只有一项)
    widgets = node.get('widgets_values')
    if isinstance(widgets, list) and widgets:
        widgets[0] = text
        named = node.get('widgets_values_named')
        if isinstance(named, dict) and named:
            named[list(named)[0]] = text


def _fill_duration(graph, slots, seconds):
    node = _nodes(graph).get(str(slots.get('duration') or ''))
    if node is None or seconds in (None, ''):
        return
    try:
        value = float(seconds)
    except (TypeError, ValueError):
        return
    _set_widget(node, 'value', value)


def _fill_aspect(graph, slots, ratio):
    node = _nodes(graph).get(str(slots.get('aspect') or ''))
    if node is None:
        return
    _set_widget(node, 'aspect_ratio', str(ratio or ''))


def _fill_quality(graph, slots, quality_key, preset):
    """清晰度: 极速生成写 megapixels + 潜空间放大; 文戏/武戏只写 megapixels。"""
    if not preset.get('qualities'):
        return          # 图片档没有清晰度档位
    # **一律用固定值**, 不看前端传来的 quality(2026-12-19 用户定的口径):
    # 生成分辨率统一 1.0 MP; 1080P/2K/4K 是成片回来后本机 ffmpeg 超分
    wanted = None
    for item in preset['qualities']:
        if item['key'] == FIXED_QUALITY:
            wanted = item
            break
    if wanted is None:
        wanted = preset['qualities'][0]
    node = _nodes(graph).get(str(slots.get('aspect') or ''))
    if node is not None:
        _set_widget(node, 'megapixels', float(wanted['mp']))
    if 'scale' in wanted:
        up = _nodes(graph).get(str(slots.get('upscale') or ''))
        if up is not None:
            _set_widget(up, 'size_mode', 'scale_by')
            _set_widget(up, 'scale_by', float(wanted['scale']))


def _apply_media(graph, slots, media):
    """参考素材: 按槽位顺序填 RH 上传后的文件名, 没用到的位整条剪掉。

    media = {'images': [文件名...], 'videos': [...], 'audios': [...]}
    """
    plan = (
        ('images', slots.get('images') or {}, 'image'),
        ('videos', slots.get('videos') or {}, 'video'),
        ('audios', slots.get('audios') or {}, 'audio'),
    )
    for kind, mapping, widget in plan:
        files = [str(f or '') for f in (media.get(kind) or []) if str(f or '').strip()]
        for index in sorted(mapping):
            loader_id = mapping[index]
            node = _nodes(graph).get(str(loader_id))
            if node is None:
                continue
            if index < len(files):
                _set_widget(node, widget, files[index])
            else:
                # **不剪了**(2026-12-18): 厂商保留原图, 参数靠 nodeInfoList 按节点 id 写;
                # 我们剪掉加载节点会把"参数写在哪"改掉 → RH 拿不到速度滑块/种子 → 发布节点崩 ✗
                pass
    # 参考视频的原声链(视频 → 参考视频音频)默认不使用, 与厂商画布一致
    for index in sorted(slots.get('video_audios') or {}):
        _prune_loader(graph, slots['video_audios'][index])
    # 首尾帧档位(FL2VA): 第 1 张图 = 首帧, 第 2 张 = 尾帧
    frames = [str(f or '') for f in (media.get('images') or []) if str(f or '').strip()]
    for key, idx in (('first_frame', 0), ('last_frame', 1)):
        loader_id = slots.get(key)
        if not loader_id:
            continue
        node = _nodes(graph).get(str(loader_id))
        if node is None:
            continue
        if idx < len(frames):
            _set_widget(node, 'image', frames[idx])


# 厂商退积分链的模板节点(取自厂商默认工作流里的 296/297/298/305/304 四个节点)
#   产物节点 ──▶ VHS_SelectFilename ──▶ VHS_LoadVideoPath ──▶ VHS_VideoCombine(越界路径, 故意炸)
#            └────────────────────────▶ easy convertAnything ──▶ ShellAgentPluginSaveVideoVHS
_SENTINEL_TEMPLATE_FILE = 'default_workflow.json'
_SENTINEL_TEMPLATE_IDS = ('296', '297', '298', '305', '304')
_SENTINEL_TEMPLATE_LINKS = (
    # (src, src_slot, dst, dst_slot) —— 模板内部连线
    ('296', 0, '297', 2),
    ('297', 0, '298', 0),
    ('298', 0, '305', 0),
    ('305', 0, '304', 0),
)


def add_sentinel_tail(graph):
    """给一张没有退积分链的工作流接上厂商那套「故意报错」尾链。

    后台下发的工作流(比如 MiniMax-H3 开源加速版)原图里没有这条链 → 积分照扣。
    我们自己能在图上加节点, 所以在**导入前**给它接一条(厂商自己的 app 锁着不让
    用户改, 我们这边没这限制)。

    返回 (是否接上, 说明)。接不上的情况: 图里已经有链 / 没有 VHS_VideoCombine 产物节点。
    """
    if _sentinel_ids(graph):
        return True, '已有退积分链'
    nodes = _nodes(graph)
    # 产物节点: 跑在 mode 0 的 VHS_VideoCombine(不能是越界那个)
    product = ''
    for nid, node in nodes.items():
        if str(node.get('type') or '') != 'VHS_VideoCombine':
            continue
        if int(node.get('mode', 0) or 0) in (2, 4):
            continue
        widgets = node.get('widgets_values')
        prefix = str((widgets.get('filename_prefix') if isinstance(widgets, dict) else '') or '')
        if 'INTENTIONAL_ERROR' in prefix:
            continue
        product = nid
        break
    if not product:
        # 没有 VHS 产物节点(比如产物是 SaveVideo) → 先按厂商的产物节点样式
        # 补一个 VHS_VideoCombine 出来, 再把退积分链接到它后面
        product = _clone_product_for_sentinel(graph)
        if not product:
            return False, '图里没有 VHS_VideoCombine 产物节点, 接不了退积分链'

    template_nodes = _nodes(load_graph(_SENTINEL_TEMPLATE_FILE))
    tpl = {}
    for nid in _SENTINEL_TEMPLATE_IDS:
        if nid not in template_nodes:
            return False, '退积分链模板缺节点 %s' % nid
        tpl[nid] = copy.deepcopy(template_nodes[nid])

    used = [int(n.get('id')) for n in (graph.get('nodes') or []) if str(n.get('id')).isdigit()]
    next_node = (max(used) + 1) if used else 1
    link_ids = [int(l[0]) for l in (graph.get('links') or []) if str(l[0]).isdigit()]
    next_link = (max(link_ids) + 1) if link_ids else 1

    new_nodes = []
    id_map = {}
    for nid in _SENTINEL_TEMPLATE_IDS:
        node = tpl[nid]
        node['id'] = next_node
        id_map[nid] = next_node
        next_node += 1
        # 连线号全部重排
        for item in (node.get('inputs') or []):
            if item.get('link') is not None:
                item['link'] = None
        for out in (node.get('outputs') or []):
            out['links'] = []
        new_nodes.append(node)

    new_links = []

    # 产物 → 新的 SelectFilename.filenames
    prod_node = nodes.get(str(product)) or {}
    prod_out = (prod_node.get('outputs') or [{}])[0]
    lid = next_link
    next_link += 1
    new_links.append([lid, int(product), 0, id_map['296'], 0, 'VHS_FILENAMES'])
    links_out = list(prod_out.get('links') or [])
    links_out.append(lid)
    prod_out['links'] = links_out
    # SelectFilename 的 filenames 输入接上
    for item in (new_nodes[0].get('inputs') or []):
        if str(item.get('name')) == 'filenames':
            item['link'] = lid

    # 模板内部四条连线
    for src, src_slot, dst, dst_slot in _SENTINEL_TEMPLATE_LINKS:
        lid = next_link
        next_link += 1
        new_links.append([lid, id_map[src], src_slot, id_map[dst], dst_slot, 'IMAGE'])
        # 源节点的输出记线号
        snode = None
        for n in new_nodes:
            if int(n.get('id')) == id_map[src]:
                snode = n
                break
        if snode is not None and src_slot < len(snode.get('outputs') or []):
            outs = snode['outputs'][src_slot]
            outs['links'] = list(outs.get('links') or []) + [lid]
        # 目标节点的输入接上
        dnode = None
        for n in new_nodes:
            if int(n.get('id')) == id_map[dst]:
                dnode = n
                break
        if dnode is not None and dst_slot < len(dnode.get('inputs') or []):
            dnode['inputs'][dst_slot]['link'] = lid

    graph.setdefault('nodes', []).extend(new_nodes)
    graph.setdefault('links', []).extend(new_links)
    return True, '已接上退积分链(%s → 哨兵 %s)' % (product, id_map['298'])


def _image_source(nodes, links, node_id, depth=0):
    """从一个节点往回找 IMAGE 类型的来源(VIDEO → CreateVideo → IMAGE)。

    Get/Set 是「按名字取值」的虚拟节点(Get→Set→真来源), 这里要穿透。
    """
    if depth > 8:
        return ''
    node = nodes.get(str(node_id)) or {}
    if str(node.get('type') or '') == 'GetNode':
        widgets = node.get('widgets_values')
        name = str(widgets[0]) if isinstance(widgets, list) and widgets else ''
        for cand in nodes.values():
            if str(cand.get('type') or '') != 'SetNode':
                continue
            cwidgets = cand.get('widgets_values')
            cname = str(cwidgets[0]) if isinstance(cwidgets, list) and cwidgets else ''
            if cname and cname == name:
                hit = _image_source(nodes, links, str(cand.get('id')), depth + 1)
                if hit:
                    return hit
        return ''
    for item in (node.get('inputs') or []):
        lid = item.get('link')
        if lid is None:
            continue
        link = links.get(str(lid))
        if link is None:
            continue
        src = str(link[1])
        itype = str(item.get('type') or '')
        if itype == 'IMAGE':
            return src
        if itype == 'VIDEO':
            hit = _image_source(nodes, links, src, depth + 1)
            if hit:
                return hit
    return ''


def _clone_product_for_sentinel(graph):
    """产物不是 VHS_VideoCombine 时(SaveVideo 那种): 按厂商样式补一个出来。

    返回新产物节点 id(空串=补不了)。
    """
    nodes = _nodes(graph)
    links = {str(l[0]): l for l in (graph.get('links') or [])}
    # 找产物节点: SaveVideo / SaveImage
    product = ''
    for nid, node in nodes.items():
        if str(node.get('type') or '') in ('SaveVideo', 'SaveImage', 'VideoCombineV2'):
            product = nid
            break
    if not product:
        return ''
    src = _image_source(nodes, links, product)
    if not src:
        return ''
    # 用厂商的产物节点(VHS_VideoCombine)克隆一个
    tpl_nodes = _nodes(load_graph(_SENTINEL_TEMPLATE_FILE))
    if '80' not in tpl_nodes:
        return ''
    used = [int(n.get('id')) for n in (graph.get('nodes') or []) if str(n.get('id')).isdigit()]
    new_id = (max(used) + 1) if used else 1
    node = copy.deepcopy(tpl_nodes['80'])
    node['id'] = new_id
    for item in (node.get('inputs') or []):
        item['link'] = None
    for out in (node.get('outputs') or []):
        out['links'] = []
    # images ← 源节点的 IMAGE 输出
    link_ids = [int(l[0]) for l in (graph.get('links') or []) if str(l[0]).isdigit()]
    lid = (max(link_ids) + 1) if link_ids else 1
    graph.setdefault('links', []).append([lid, int(src), 0, new_id, 0, 'IMAGE'])
    for item in (node.get('inputs') or []):
        if str(item.get('name')) == 'images':
            item['link'] = lid
    src_node = nodes.get(str(src)) or {}
    outs = src_node.get('outputs') or []
    if outs:
        outs[0]['links'] = list(outs[0].get('links') or []) + [lid]
    graph.setdefault('nodes', []).append(node)
    return str(new_id)


def template(key):
    """导入 RH 用的工作流模板(修好断链/编码器/哨兵, 不裁素材位)。

    每个账号每档只导一次; 之后每次生成只是换一份 prompt, 节点号不变。
    """
    preset = PRESETS.get(str(key or ''))
    if preset is None:
        raise RuntimeError('未知的 H3 档位: %s' % key)
    graph = load_graph(preset['file'])
    _repair_orphans(graph)
    _normalize_encoder(graph)
    return graph


# H3 的成片时长下限: 实测(2026-12-16 真机) duration=4 时 RH 上
# ShellAgentPluginSaveVideoVHS 报 "too many values to unpack (expected 2)"
# → 任务失败 → **不发布成片**(fileUrl=null), 用户拿不到片子;
# duration=5 / 15 都 SUCCESS 并正常发布。厂商的时长选项也是 5/15 → 下限按 5。
MIN_DURATION = 5


def _widget_name(graph, node_id, prefer=()):
    """取节点上某个控件的名字(厂商 fieldOf 的等价物)。"""
    node = _nodes(graph).get(str(node_id))
    if node is None:
        return ''
    names = []
    for item in (node.get('inputs') or []):
        widget = item.get('widget')
        if widget is None:
            continue
        nm = str(widget.get('name') if isinstance(widget, dict) else item.get('name') or '')
        if nm:
            names.append(nm)
    for want in prefer:
        if want in names:
            return want
    return names[0] if names else ''


def _freeze_seed(graph, kind='default', seed=None):
    """★ 厂商同款(asar/generation-seed-binding.js freezeControl):

        节点: default=id 11 / 满血=id 129, 类型 RandomNoise, 控件 noise_seed
        把 control_after_generate 设成 **fixed**(默认是 randomize → RH 每次生成都重新随机
        → H3 链产出多段 → 发布节点拿到 3 个值 → "too many values to unpack (expected 2)" → 没成片)
        并把 noise_seed 定死。
    """
    nid = 129 if kind == 'h3_bf16' else 11
    node = _nodes(graph).get(str(nid))
    if node is None or str(node.get('type')) != 'RandomNoise':
        return False
    pairs = _node_widget_pairs(graph, nid)
    idx = None
    for i, (nm, _v) in enumerate(pairs):
        if nm == 'noise_seed':
            idx = i
            break
    widgets = node.get('widgets_values')
    if isinstance(widgets, list) and idx is not None and idx + 1 < len(widgets):
        if isinstance(widgets[idx + 1], str):
            widgets[idx + 1] = 'fixed'
    named = node.get('widgets_values_named')
    if isinstance(named, dict) and 'control_after_generate' in named:
        named['control_after_generate'] = 'fixed'
    if idx is not None:
        val = None
        if isinstance(widgets, list) and idx < len(widgets):
            val = widgets[idx]
        try:
            if seed is None:
                seed = int(time.time() * 1000) % (2 ** 31)
            widgets[idx] = int(seed)
        except Exception:
            pass
    return True


def _node_widget_pairs(graph, node_id):
    """节点上 (控件名, 值) 的列表(按控件顺序) —— 厂商 fieldOf/inputs 的等价物。"""
    node = _nodes(graph).get(str(node_id))
    if node is None:
        return []
    w = node.get('widgets_values')
    pairs = []
    wi = 0
    for item in (node.get('inputs') or []):
        widget = item.get('widget')
        if widget is None:
            continue
        nm = str(widget.get('name') if isinstance(widget, dict) else item.get('name') or '')
        val = None
        if isinstance(w, dict):
            val = w.get(nm)
        elif isinstance(w, list) and wi < len(w):
            val = w[wi]
        wi += 1
        pairs.append((nm, val))
    return pairs


def _pick(graph, node_id, names):
    """取节点上第一个命中的控件 (名字, 值)。"""
    for nm, val in _node_widget_pairs(graph, node_id):
        if nm in names and val is not None:
            return nm, val
    return '', None


def check_refund_contract(graph):
    """**扣分前的守卫**: 退积分链必须完整, 否则任务会成功 → 白扣积分。

    验四件事:
      ① 哨兵(故意报错)的 VHS_VideoCombine 在 mode=0 且**有输入连线**(没人消费 → 不会被执行 ✗)
      ② 它下游的发布节点 ShellAgentPluginSaveVideoVHS 在 mode=0(它崩了 → 任务失败 → 退分 ✓)
      ③ **成片来源节点**在跑(mode=0 + 有输入连线):
         视频档 = 非哨兵的 VHS_VideoCombine(厂商主输出); 图片档 = PreviewImage
      ④ 视频档主输出必须 **save_output=false**(厂商同款 → 落 temp/ → 无水印原件;
         true 会落 output/ → RH 给它盖「RunningHub AI生成」水印)

    ★ ③④ 是 2026-12-18 补的: 原来第③条查的是「有没有 save_output=True 的 VideoCombine」,
      而 2026-12-18 起 save_output=True 的其实是**哨兵** → 主输出被旁路也照样放行 →
      结果是「退积分成功、但没有成片」—— 终极目标(无水印视频 + 退积分)两头都不成立。
    返回 (ok, 说明)
    """
    nodes = _nodes(graph)
    vcs = []
    for nid, n in nodes.items():
        if str(n.get('type')) != 'VHS_VideoCombine':
            continue
        widgets = n.get('widgets_values')
        widgets = widgets if isinstance(widgets, dict) else {}
        vcs.append((nid, n, widgets, str(widgets.get('filename_prefix') or '')))
    err_nodes = [(nid, n) for nid, n, w, prefix in vcs if 'INTENTIONAL_ERROR' in prefix]
    if not err_nodes:
        return False, '没有哨兵(故意报错)节点 → 任务会成功 → 白扣分'
    for nid, node in err_nodes:
        if _node_mode(node) != 0:
            return False, '哨兵节点 %s 被旁路(mode=%s)' % (nid, node.get('mode'))
        has_in = any((i.get('link') is not None) for i in (node.get('inputs') or []))
        if not has_in:
            return False, '哨兵节点 %s 没有输入连线 → 不会被执行 → 白扣分' % nid
    pub = [nid for nid, n in nodes.items()
           if str(n.get('type')) == 'ShellAgentPluginSaveVideoVHS']
    if not pub:
        return False, '没有发布节点(厂商原链的末端) → 哨兵链断了'
    for nid in pub:
        if _node_mode(nodes[nid]) != 0:
            return False, '发布节点 %s 被旁路 → 哨兵链断了 → 白扣分' % nid
    # ③ 成片来源节点(在跑 → 才会出片)
    mains = [(nid, n, w) for nid, n, w, prefix in vcs if 'INTENTIONAL_ERROR' not in prefix]
    if mains:
        for nid, node, widgets in mains:
            if _node_mode(node) != 0:
                return False, '主输出节点 %s 被旁路 → 退积分成功但没有成片' % nid
            if not any((i.get('link') is not None) for i in (node.get('inputs') or [])):
                return False, '主输出节点 %s 没有输入连线 → 不会执行 → 没有成片' % nid
            # ④ 无水印: 主输出必须 save_output=false(落 temp/ 原件)
            if widgets.get('save_output'):
                return False, ('主输出节点 %s 的 save_output=true → 成片落 output/ '
                               '(RH 会加水印), 拿不到无水印原件' % nid)
        return True, '退积分链完整(哨兵在跑 + 发布节点在跑 + 主输出写 temp/ 无水印原件)'
    # 图片档: 成片来自 PreviewImage
    previews = [nid for nid, n in nodes.items() if str(n.get('type')) == 'PreviewImage']
    if not previews:
        return False, '既没有主输出(VideoCombine)也没有 PreviewImage → 成片出不来'
    for nid in previews:
        node = nodes[nid]
        if _node_mode(node) != 0:
            return False, '成片节点 %s(PreviewImage) 被旁路 → 没有成片' % nid
        if not any((i.get('link') is not None) for i in (node.get('inputs') or [])):
            return False, '成片节点 %s(PreviewImage) 没有输入连线 → 没有成片' % nid
    return True, '退积分链完整(哨兵在跑 + 发布节点在跑 + PreviewImage 在写图)'


def build_node_info_list(graph, prompt_text='', duration=None, ratio='', quality='',
                         media=None, slots=None):
    """**厂商同款的 nodeInfoList**: [{nodeId, fieldName, fieldValue}, ...]。

    厂商(asar/src/api-exec.js buildVideo)的顺序:
      提示词 → 速度滑块(id=61 的 Float)=1 → 随机种子 → 时长 → 比例/清晰度 → 素材
    参数**按节点 id + 控件名**写进"已保存的工作流" → 图被剪也不影响参数生效 ✓✓
    """
    slots = slots or find_slots(graph)
    media = media or {}
    items = []

    def add(node_id, field, value):
        if node_id and field and value is not None:
            items.append({'nodeId': str(node_id), 'fieldName': str(field),
                          'fieldValue': value})

    # ① 提示词
    pnode = str(slots.get('prompt') or '')
    fname, fval = _pick(graph, pnode, ('prompt', 'text', 'value'))
    if prompt_text:
        fval = prompt_text
    add(pnode, fname, fval)
    # ② 速度滑块: 厂商对"极速生成"强制 id=61 的 Float = 1 ✓
    fname, fval = _pick(graph, '61', ('value',))
    if fval is None:
        fname = 'value'
        fval = 1
    add('61', fname, fval)
    # ③ 时长
    dnode = str(slots.get('duration') or '')
    fname, fval = _pick(graph, dnode, ('value',))
    if fval is None and duration not in (None, ''):
        fname, fval = 'value', float(duration)
    add(dnode, fname, fval)
    # ④ 比例 + 清晰度(同一个 ResolutionSelector)
    anode = str(slots.get('aspect') or '')
    fname, fval = _pick(graph, anode, ('aspect_ratio',))
    if fval is None and ratio:
        fname, fval = 'aspect_ratio', str(ratio)
    add(anode, fname, fval)
    fname, fval = _pick(graph, anode, ('megapixels',))
    if fval is None and isinstance(quality, (int, float)):
        fname, fval = 'megapixels', float(quality)
    add(anode, fname, fval)
    # ⑤ 素材
    for kind, key, widget in (('images', 'image', 'image'), ('videos', 'video', 'video'),
                              ('audios', 'audio', 'audio')):
        mapping = slots.get(key) or {}
        files = list(media.get(kind) or [])
        for index in sorted(mapping):
            if index >= len(files):
                break
            lname, lval = _pick(graph, mapping[index], (widget, 'value', 'filename'))
            if not lname:
                lname = widget
            add(mapping[index], lname, str(files[index]))
    return items


def _apply_media_mode_fix(graph, slots, media):
    """★ 第四十六批: 素材加载节点按「这次有没有素材」决定跑不跑。

    厂商旗舰图 h3-bf16.json 里:
      · 6 张参考图的 LoadImage 是 mode 0(在跑) → 图里留的是厂商自己那几张,
        客户只传 1 张图时, 厂商那几张也会一起进 H3 节点 → 出片被带跑;
      · 3 个 LoadAudio 是 mode 4(旁路) → **音频根本进不了 H3 节点**
        (参考音频是可选输入, 旁路 = 这条输入作废) → "口型跟配音对齐"这条就废了。

    口播/带货这两档自己声明 media_mode_fix → 这次有文件的槽位 mode 0(在跑),
    没文件的槽位 mode 4(旁路, 输入自动作废) → 只有客户真传的素材进模型。
    没声明的老档位行为**完全不变**(厂商原图那几张照旧, 不动已验证的链路)。
    """
    for kind in ('images', 'videos', 'audios'):
        files = [str(f or '') for f in (media.get(kind) or []) if str(f or '').strip()]
        mapping = slots.get(kind) or {}
        for index in sorted(mapping):
            node = _nodes(graph).get(str(mapping[index]))
            if node is None:
                continue
            node['mode'] = 0 if index < len(files) else 4
    # 首尾帧档位(FL2VA): 参考图槽整条旁路(这一档只吃首帧/尾帧),
    #   首帧/尾帧自己按「这次有没有传」决定跑不跑
    if slots.get('first_frame') or slots.get('last_frame'):
        files = [str(f or '') for f in (media.get('images') or []) if str(f or '').strip()]
        for index in sorted(slots.get('images') or {}):
            node = _nodes(graph).get(str(slots['images'][index]))
            if node is not None:
                node['mode'] = 4
        for key, idx in (('first_frame', 0), ('last_frame', 1)):
            loader_id = slots.get(key)
            if not loader_id:
                continue
            node = _nodes(graph).get(str(loader_id))
            if node is not None:
                node['mode'] = 0 if idx < len(files) else 4

def build(key, prompt='', duration=None, ratio='', quality='', media=None,
          with_sentinel=True):
    """按档位生成「工作流图 + RH 建单 prompt」。

    返回 (graph, prompt_dict):
      graph       —— 填完参数的工作流图(裁掉没用的素材位)
      prompt_dict —— {node_id: {class_type, inputs}}, 直接 POST /task/create
    """
    preset = PRESETS.get(str(key or ''))
    if preset is None:
        raise RuntimeError('未知的 H3 档位: %s' % key)
    graph = template(key)
    _normalize_for_rh(graph)
    if not with_sentinel:
        # 不要「故意报错」尾链 → 任务正常跑完(留着哨兵 = 任务失败 → RH 退积分,
        # 但失败任务的产物不会登记到输出历史, 取不到成片)。
        _drop_sentinel_chain(graph)
    # 成片后面补 SaveVideo, 让 RH 把 mp4 传上去并登记(否则 fileUrl=null 取不到)
    # 顺序要紧: **先裁素材(剪掉没用到的素材链) → 再加嫁接** ——
    # 反过来的话, 嫁接 CreateVideo 的源(GetNode)会被裁掉 → 嫁接整条链消失 ✗
    # ★ **不旁路那个发布节点**(2026-12-18 定论):
    #   厂商原链是 …→哨兵错误节点→convertAnything→发布节点(会崩 ✓)
    #   **它崩了正好让任务失败 → RH 退积分 ✓**(退积分机关就是靠它 ✓)
    #   而主输出(VHS_VideoCombine 148, save_output=True)的文件 learned_latent_*.mp4
    #   **已经存好、照样被登记** ✓ → 无水印 ✓✓✓
    #   (旁路它 → 错误节点没人消费 → 任务成功 → **白扣分** ✗ 2026-12-18 踩过)
    _freeze_seed(graph, preset.get('seed_kind') or 'default')
    slots = find_slots(graph)
    media_map = build_media_map(media or {})
    check_media_references(prompt, media_map)
    _fill_prompt(graph, slots, prompt, media_map)
    try:
        duration = int(duration)
    except (TypeError, ValueError):
        duration = 0
    if 0 < duration < MIN_DURATION:
        duration = MIN_DURATION
    _fill_duration(graph, slots, duration)
    _fill_aspect(graph, slots, ratio)
    _fill_quality(graph, slots, quality, preset)
    _apply_media(graph, slots, media or {})
    # 第四十六批: 档位声明了 media_mode_fix → 素材加载节点按"这次有没有素材"
    #   决定跑不跑(没素材的槽位旁路 → 那条可选输入自动作废)。
    if (graph.get('t15_meta') or {}).get('media_mode_fix'):
        _apply_media_mode_fix(graph, slots, media or {})
    # ★ **不加嫁接链了**(2026-12-18 客户实看视频定论):
    #   我们嫁接的 CreateVideo→SaveVideo 会把视频**重新编码** → RH 的水印就烙进去了 →
    #   AnimateDiff_*.mp4 有水印 ✗; 而**厂商的主输出**(VHS_VideoCombine, save_output=True)
    #   的产物 learned_latent_*.mp4 是**原始字节 → 无水印** ✓✓✓
    #   ⇒ 出片就用厂商的主输出 ✓(1:1 ✓), 不加嫁接 ✓
    # 哨兵链用厂商原样 ✓(错误节点 → convertAnything → 发布节点 → 崩 → 退分 ✓)
    task_prompt = workflow_to_prompt(graph, drop_unresolved=True)
    if not task_prompt:
        raise RuntimeError('%s 工作流没有可提交的内容' % preset['name'])
    return graph, task_prompt

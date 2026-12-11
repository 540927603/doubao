# -*- coding: utf-8 -*-
"""漫剧风格预设库(2026-11-19, JingpinAI 风格库同源移植)。

JingpinAI 的风格系统 = 软件设置风格库(name+remark 提示词模板), 其内置:
  真人剧 / 2D漫画版 / 模式A(3D漫CG) / 模式C(2D漫画版)
  国漫仙侠漫剧2D风格 / 国漫仙侠漫剧3D风格(古代,游戏GC) / 国漫都市漫剧3D风格(现代,游戏GC)
此处把它的内置预设逐条移植并补写成完整可用提示词(其 remark 多为关键词串联,
直接可拼进豆包视频提示词; 全部落到 sb_projects.style, 由 expand_refs 拼进每一镜)。
纯静态资产, 无状态无副作用。
"""

PRESETS = [
    {
        'key': 'real',
        'name': '真人剧',
        'desc': '真实影视剧质感 · 短剧实拍感',
        'prompt': '真实影视剧质感, 真人表演风格, 镜头自然, 光影写实, '
                  '角色表情与动作贴近现实, 电影级调色, 画面干净无文字',
    },
    {
        'key': 'manga2d',
        'name': '2D漫画版',
        'desc': '纯 2D 手绘漫画质感 · 日系/美式笔触',
        'prompt': '全片纯 2D 手绘漫画质感, 精致 2D 线稿上色, 日系/美式插画光影笔触, '
                  '纯正二维平面画风, 禁止真人实拍、3D 渲染、写实真人质感、三维立体建模风格',
    },
    {
        'key': 'cg3d',
        'name': '3D漫CG',
        'desc': 'JingpinAI 模式A · 参考图一致性优先',
        'prompt': '全片统一参考角色场景道具的风格, 角色一定要和参考图角色一模一样, '
                  '3D 动画电影渲染质感, 高精度建模, 影视级灯光, '
                  '严禁真人面部、真人皮肤纹理、实拍摄影、纪录片质感',
    },
    {
        'key': 'xianxia2d',
        'name': '国漫仙侠漫剧 2D',
        'desc': '仙侠古风 · 手绘国漫',
        'prompt': '国漫仙侠漫剧风格, 古代仙侠世界, 全片纯 2D 手绘国漫质感, '
                  '精致线稿上色, 水墨与国风配色, 飘逸服饰与法宝特效, '
                  '禁止真人实拍、3D 渲染、写实真人质感',
    },
    {
        'key': 'xianxia3d',
        'name': '国漫仙侠漫剧 3D',
        'desc': '仙侠古风 · 游戏 CG 质感',
        'prompt': '国漫仙侠漫剧 3D 风格, 古代仙侠世界, 游戏 CG 渲染质感, '
                  '高精度角色建模, 华丽法宝特效与仙气粒子, 影视级灯光运镜, '
                  '角色与参考图完全一致, 禁止真人实拍、写实皮肤纹理',
    },
    {
        'key': 'city3d',
        'name': '国漫都市漫剧 3D',
        'desc': '现代都市 · 游戏 CG 质感',
        'prompt': '国漫都市漫剧 3D 风格, 现代都市背景, 游戏 CG 渲染质感, '
                  '高精度角色建模, 都市霓虹与街景光影, 影视级灯光运镜, '
                  '角色与参考图完全一致, 禁止真人实拍、写实皮肤纹理',
    },
]

PRESET_MAP = {p['key']: p for p in PRESETS}


def compose_style(preset_key: str, custom: str = '') -> str:
    """预设 + 用户自定义备注 → sb_projects.style(≤200 字与库上限同口径)。"""
    p = PRESET_MAP.get(str(preset_key or ''))
    parts = []
    if p:
        parts.append(p['prompt'])
    custom = str(custom or '').strip()
    if custom and custom not in (p['prompt'] if p else ''):
        parts.append(custom)
    return '; '.join(parts)[:200]

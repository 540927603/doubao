# -*- coding: utf-8 -*-
"""fsg 提示词拼装 —— 1:1 照搬 AI视频管家 1.2.6。

对应二进制里的三个函数:
  0x140a4e8e0  逐镜(分镜)提示词 15 段模板
  0x140a49380  生图提示词模板
  0x140c72c60  普通提交正文 + 救援三段
  0x140676840  前缀选择(普通 vs 画布) + 比例追加
  0x140660380  请求体组装(chat_ability.ability_type=17)
  0x140661e40  生图请求体组装(ability_type=1)
"""
import json
import re
import time

from . import consts as C
from . import consts_126b as B


# ── 普通视频提交 ────────────────────────────────────────────────────────────
# ── 提示词清洗(原版 doubao.SanitizePrompt / buildPromptWithPrefix) ───────────
# 原版先把用户描述清洗一遍, 再拼上客户端自己的生成指令前缀 —— 顺序反了就会变成
# 「帮我生成视频：帮我生成视频：一只猫」。这里按同样的顺序做。
_PREFIX_RE = re.compile(
    r'^\s*(?:请\s*)?(?:帮我|帮忙|给我)?\s*(?:使用\s*)?(?:Seedance\s*(?:2\.0)?\s*)?'
    r'(?:帮我\s*)?(?:生成|制作|做)(?:一个|一条|一段)?\s*(?:视频|短片|片子)\s*'
    r'(?:好吗|吧|呗)?\s*[:：]\s*', re.I)


def sanitize_prompt(text: str) -> str:
    """去掉用户描述里已经写好的"生成指令前缀", 并收拾空白/引号。

    只动最前面的那一句指令, 描述本身一个字不改。
    """
    t = (text or '').strip()
    if not t:
        return ''
    t = _PREFIX_RE.sub('', t, count=1).strip()
    # 去掉包裹引号
    if len(t) >= 2 and t[0] in '“"「『' and t[-1] in '”"」』':
        t = t[1:-1].strip()
    return t


def build_video_prompt(user_prompt: str, model: str, ratio: str, extra: str = '',
                       origin_hint: bool = True) -> str:
    """1.2.6 的正文模板: %s。模型：Seedance %s；比例：%s；%s。使用本次附上的原参考图，直接调用视频生成工具。

    origin_hint=True 时前面拼「原任务提示词（场景、人物、动作和声音要求保持不变）：」
    —— 该前缀只用于救援/续发场景(要强调"沿用原稿")。
    """
    p = sanitize_prompt(user_prompt)
    if origin_hint:
        p = C.BODY_ORIGIN_HINT + p
    return C.BODY_MODEL_LINE % (p, model or '', ratio or '', extra or '')


def build_prefix(route: str = C.ROUTE_ORDINARY, user_prompt: str = '',
                 ratio: str = '', tail: str = '') -> str:
    """前缀选择 + 比例追加。

    画布路由 → 使用Seedance2.0帮我生成视频：(全角) / :(半角)
    普通路由 → 帮我生成视频：%s
    两者后面都跟 %s比例 「%s」%s
    """
    if route == C.ROUTE_CANVAS:
        head = C.PREFIX_CANVAS_FULL
    else:
        head = C.PREFIX_VIDEO % (sanitize_prompt(user_prompt) or '')
    if not ratio:
        return head
    return C.PREFIX_RATIO % (head, ratio, tail or '')


# ── 逐镜(分镜)提示词 ───────────────────────────────────────────────────────
def build_shot_prompt(scene_no: int, title: str, total_duration: float,
                      scene_continues: bool, visual_style: str,
                      ref_items=(), keep_outfit=None,
                      t_start=None, t_end=None, action: str = '', shot_desc: str = '',
                      emotion: str = '', sfx: str = '', voice: str = '',
                      line_speaker: str = '', line_role: str = '', line_text: str = '',
                      outfit_only=None) -> str:
    """15 段逐镜提示词。顺序 = 二进制里的字符串顺序, 不要改。

    ref_items: [(序号, 用途名, 说明)]
    keep_outfit: (前缀词, 图号, 服装说明)
    outfit_only: (图号, 角色名, 穿着者, 说明)
    """
    parts = []
    parts.append(C.SHOT_HEADER % (scene_no, title or '', int(total_duration or 0)))
    parts.append(C.SHOT_SCENE_CONT if scene_continues else C.SHOT_SCENE_NEW)
    parts.append(C.SHOT_VISUAL_STYLE % (visual_style or ''))
    parts.append(C.SHOT_NO_BGM)
    parts.append(C.SHOT_REF_RULES)
    for idx, purpose, desc in (ref_items or ()):
        parts.append(C.SHOT_REF_ITEM % (idx, purpose or '', desc or ''))
    if keep_outfit:
        prefix, img_no, outfit_desc = keep_outfit
        parts.append(C.SHOT_KEEP_OUTFIT % (prefix or '', img_no, outfit_desc or ''))
    if t_start is not None and t_end is not None:
        parts.append(C.SHOT_TIME_BLOCK % (t_start, t_end, action or '', shot_desc or ''))
    if emotion:
        parts.append(C.SHOT_EMOTION % emotion)
    if sfx:
        parts.append(C.SHOT_SFX % sfx)
    if voice:
        parts.append(C.SHOT_VOICE % voice)
    if line_text:
        parts.append(C.SHOT_LINE % (line_speaker or '', line_role or '', line_text))
    if outfit_only:
        img_no, who, wearer, desc = outfit_only
        parts.append(C.SHOT_OUTFIT_ONLY % (img_no, who or '', wearer or '', desc or ''))
    return '\n'.join(parts)


# ── 生图提示词 ──────────────────────────────────────────────────────────────
def build_image_prompt(style: str = '', subject: str = '', desc: str = '',
                       outfit_req: str = '', scene_variant: bool = False,
                       change: str = '') -> str:
    parts = []
    if style:
        parts.append(C.IMG_STYLE % style)
    if subject or desc:
        parts.append(C.IMG_SUBJECT % (subject or '', desc or ''))
    if outfit_req:
        parts.append(C.IMG_OUTFIT_REQ % outfit_req)
    if scene_variant:
        parts.append(C.IMG_SCENE_VARIANT)
        if change:
            parts.append(change)
    return '\n'.join(parts)


# ── 救援三段 ────────────────────────────────────────────────────────────────
def build_rescue_prompt(level: int, original_prompt: str = '', duration: int = 0,
                        ratio: str = '', model: str = '', extra: str = '') -> str:
    """level: 1=首次救援 2=二次救援 3=最终确认。

    1.2.6 的阶梯:
      L1  请现在直接调用视频生成工具
      L2  我确认立即生成，请实际调用视频生成工具
      L3  最终确认：我需要实际的视频 + 时长沿用原始提示词要求 / 时长 %d 秒 / 比例：%s；%s / 模型：…
    """
    if level <= 1:
        return C.RESCUE_L1
    if level == 2:
        return C.RESCUE_L2
    parts = [C.RESCUE_FINAL]
    if duration <= 0:
        parts.append(C.RESCUE_DURATION_ORIGIN)
    else:
        parts.append(C.RESCUE_DURATION % duration)
    if ratio:
        parts.append(C.RESCUE_RATIO % (ratio, model or ''))
    elif model:
        parts.append(C.RESCUE_MODEL + model)
    return '\n'.join(parts)


def build_rescue_replay(original_prompt: str, extra: str = '') -> str:
    """「沿用原分镜和参考图重新生成」的长文案 —— 明确禁止二次改写。"""
    return C.RESCUE_REPLAY % (extra or '', original_prompt or '')


# ── 请求体组装 ──────────────────────────────────────────────────────────────
def build_ability_param(prompt: str, model: str, ratio: str, duration: int) -> str:
    """视频能力参数(结构体序列化成字符串)。

    1.2.6 里是 Go struct 序列化, 字段:
      input_box_content.user_input_content / model / ratio / duration
    键序未在二进制里坐实(Go 1.26 反射区布局变了), 这里用字典序稳定输出,
    豆包按 key 取值, 顺序无关。
    """
    obj = {
        'input_box_content': {'user_input_content': prompt or ''},
        'model': model or '',
        'ratio': ratio or '',
        'duration': int(duration or 0),
    }
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def build_blocks(text: str, attachments=()) -> str:
    """content_block 数组(逗号分隔的 JSON 串拼起来的字符串)。

    attachments: [(identifier, uri)]
    """
    blocks = []
    if text:
        blocks.append(C.BLOCK_TEXT % (text, ''))
    if attachments:
        atts = ','.join(C.ATTACHMENT % (ident, uri) for ident, uri in attachments)
        blocks.append(C.BLOCK_IMAGE % (atts, ''))
    return ','.join(blocks)


def build_body(text: str, attachments=(), conversation_id: str = '', bot_id: str = '',
               local_conversation_id: int = 0, local_message_id: str = '',
               model: str = '', ratio: str = '', duration: int = 0,
               fp: str = '', ability_type: int = 17, need_create_conversation: bool = True,
               create_time_ms: int = 0) -> str:
    """完整 chat/completion 请求体。ability_type 17=视频 / 3=普通文本。

    ⚠ ability_param 是**字符串化 JSON**, 塞进外层 JSON 时内部引号必须转义
      —— 1.2.6 用 json.Marshal(struct) 天然做了这层转义, 手写拼接必须自己补。
    """
    # 内层 ability_param 按 ability_type 分别构造(豆包前端枚举, 2026-12-03 实测)
    if ability_type == C.ABILITY_VIDEO_GEN:          # 17 SkillVideoGeneration
        ability = build_ability_param(text, model, ratio, duration)
    elif ability_type == C.ABILITY_IMAGE_GEN:        # 3  SkillImageGen
        ability = (C.ABILITY_IMAGE_RATIO % (ratio or '', model or '')) if ratio \
            else (C.ABILITY_IMAGE_MODEL % (model or ''))
    else:                                            # 0  SkillFreeChat
        ability = json.dumps({'input_box_content': {'user_input_content': text or ''}},
                             ensure_ascii=False, separators=(',', ':'))
    ability = ability.replace('\\', '\\\\').replace('"', '\\"')
    tpl = C.BODY_VIDEO.replace('"ability_type":17', '"ability_type":%d' % int(ability_type))
    now_ms = create_time_ms or int(time.time() * 1000)
    return tpl % (
        int(local_conversation_id or 0),
        conversation_id or '',
        bot_id or '',
        local_message_id or ('local_%d' % now_ms),
        build_blocks(text, attachments),
        now_ms,
        'unique_%d' % now_ms,
        1 if need_create_conversation else 0,
        now_ms // 1000,
        ability,
        fp or '',
    )


def build_image_body(text: str, model: str, ratio: str = '',
                     local_conversation_id: int = 0, conversation_id: str = '',
                     bot_id: str = '') -> str:
    """生图请求体(ability_type=1)。"""
    # ⚠ 外层 ability_type=3 是 **SkillImageGen(生图)**; 内层才是 ability_type=1 的媒体能力
    ability = C.ABILITY_IMAGE_RATIO % (ratio or '', model or '') if ratio \
        else C.ABILITY_IMAGE_MODEL % (model or '')
    ability = ability.replace('\\', '\\\\').replace('"', '\\"')
    tpl = C.BODY_CHAT
    now_ms = int(time.time() * 1000)
    return tpl % (
        int(local_conversation_id or 0), conversation_id or '', bot_id or '',
        'local_%d' % now_ms,
        build_blocks(text, ()),
        now_ms, 'unique_%d' % now_ms, 1, now_ms // 1000, ability, '',
    )


# ── 提示词里的参考图引用解析 ────────────────────────────────────────────────
# 1.2.6 用这个正则从用户提示词里抠出「参考图3：xxx」这类引用
RE_REF_ITEM = re.compile(r'(?m)^[\t \-]*(?:参考图|图)([一二三四五六七八九1-9])[：:][\t ]*([^\r\n]+)')
CN_NUM = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}


def parse_ref_citations(prompt: str):
    """1:1 的参考图引用解析(用二进制里的原正则)。"""
    from . import prompts_126 as _P126
    out = []
    for m in re.finditer(_P126.REF_CITATION_PATTERN, prompt or ''):
        out.append((m.group(0), m.groups()))
    return out


def parse_ref_items(prompt: str):
    """返回 [(图号, 说明)]。图号支持中文数字和阿拉伯数字。"""
    out = []
    for m in RE_REF_ITEM.finditer(prompt or ''):
        raw = m.group(1)
        no = CN_NUM.get(raw, None)
        if no is None:
            try:
                no = int(raw)
            except ValueError:
                continue
        out.append((no, m.group(2).strip()))
    return out

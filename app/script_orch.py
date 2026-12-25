# -*- coding: utf-8 -*-
"""剧本模式编排器(2026-11-18, 移植 test10 DoubaoScript.php 剧本模式)。

链路(全部经任务队列复用现役引擎, 纯本地不经服务器算力):
  拆剧   → chat 任务(params.agent_continue 承接 test10 的同会话续答, SPLIT_RESUME_MAX 轮)
  角色归纳 → chat 任务(失败自动降级正则 parse_characters, 功能不瘫)
  定妆照  → ai_xcdh_img 任务(图片专区, 2026-12-09 用户要求; 每角色 1 张,
            预算 CHAR_SHEET_BUDGET, 超预算角色文字出场)
  每集视频 → video 任务(前情回顾 + 按集出场选图 + 单图防 AI 编程降级, 全套 test10 口径)
  合并    → 委托现役 video_merge.MergeManager

设计原则(script_store 同款): 状态全部落库, 编排器只在任务终态回调 on_task_finish
里按库状态推进下一步; 重启后按库重入(拆剧/角色归纳任务由队列 _recover 重排,
其终态回调自然续上)。

test10 移植要点(逐字对齐):
- 拆剧指令 buildSplitInstruction / 角色归纳指令 buildCharSheetInstruction
- 解析 parseSplitAnswer(集标记只认标题式 + 建议尾巴剥离 + 同号去重留最长)
- 角色解析 parseCharSheetAnswer(逐行状态机, 三坑全保)
- 每集上下文 composeEpisodePrompt(统一人物设定/前情回顾 PRIOR_WINDOW=5/文字出场角色)
- 参考图↔角色映射列表一律不渲染(test10 2026-10-18 定案: 编号列表会把豆包路由进
  AI 编程入口, 张数不是闸门) —— buildRefMapLines 已停用, 此处同样不渲染
- 单张定妆照降级文字出场(test10 2026-10-17: 1 图 + 长提示词确定性误进 AI 编程模式)
"""
import json
import os
import re
import time

from . import paths
from . import quality
from . import rb_h3          # RB 国内版(RunningHub H3 工作流)档位/画幅口径
from .script_store import (ScriptStore, MAX_SCRIPT_LEN, MAX_BIBLE_LEN, MAX_TITLE_LEN,
                           MAX_FIXED_EPISODES, MIN_EP_CONTENT, MAX_EP_SUMMARY)

# ── 与 test10 DoubaoScript.php 同口径常量 ──
PRIOR_WINDOW = 5            # 前情回顾滚动窗口(第 N 集看最近 5 集摘要)
SPLIT_RESUME_MAX = 2        # 拆剧续答轮数(runner params.agent_continue 同会话"继续")
CHAR_SHEET_MAX_CHARS = 12   # 角色归纳上限(超出舍弃戏份最轻的)
CHAR_SHEET_BUDGET = 6       # 定妆照出图预算(每角色 1 张; 9 图位 = 定妆照≤6 + 手传≥2 + 尾帧1)
CHAR_VARIANTS_MAX = 12      # 单角色候选图上限(挑图锁定用, 超出拒绝继续多出)
VIDEO_REFS_MAX = 9          # 豆包单条消息附件上限(runner 同款)
EP_QUALITY_MIN_CHARS = 80   # <80 信息量不足 15 秒容量(test10 同款)
EP_QUALITY_MAX_CHARS = 500  # >500 明显超 15 秒容量
SPLIT_TIMEOUT_S = 900       # 拆剧总超时(RUN_CFG['chat'] 默认 180s 装不下 30 集+续答)
CHAREXT_TIMEOUT_S = 300     # 角色归纳总超时

ADVICE_TAIL_RE = re.compile(
    r'^[ \t]*(?:【[ \t]*(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*】'
    r'|(?:最后给你的)?(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*[:：]'
    r'|[ \t]*(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*$)',
    re.M)

# 视频提示词选项默认值(test15 composeVideoPrompt 表单默认 + test10 剧本默认合并;
# key 与 ui/app.js vidSoundPrompt/vidSubtitlePrompt 一字不差, Python 端逐字移植)
DEFAULT_GEN = {
    # engine: 剧本模式的生成引擎(doubao=豆包视频 / h3=云端Minimax-H3 / h3s=云端Seedance 2.0 fast)
    'engine': 'doubao',
    'ratio': '16:9', 'sound': '1', 'lang': 'zh', 'tone': '自然', 'speed': 'normal',
    'bgm': 'auto', 'sfx': [], 'soundExtra': '',
    'subtitle': 'auto', 'subStyle': 'douyin', 'subLang': 'zh-CN', 'subExtra': '',
    'noText': '1', 'script': '',
    # RB 国内版(RunningHub H3 工作流)档位; 剧本模式逐集生成走 RB 通道时用
    'rb_preset': 'h3_fast',
    # 注意: 这里不放 resolution —— 老剧本存量 gen 没存过档位, 若服务端注入默认值,
    # UI 就无法区分"显式存的 720p"与"默认 720p", 视频模式档位继承会失效。
    # 缺档位统一由 quality.normalize(None)→'720p' 与 UI scrGenFormOf 继承兜底。
}
VID_LANG_TXT = {'zh': '中文', 'en': '英语', 'ja': '日语', 'ko': '韩语', 'mix': '中英双语'}
VID_SPEED_TXT = {'normal': '正常语速', 'slow': '语速偏慢、留出停顿', 'fast': '语速偏快'}


def _seed_gen_tier(options: dict):
    """建剧本时把清晰度档位落进 options.gen(非法值归一, 永远有具体档位)。

    自动逐集生成走 generate_all(script_id) 不带 overrides, 只认存量 options.gen
    —— 不在创建时落库, 用户在视频模式选好的高档位会被 720p 默认值丢掉。"""
    gen = options.get('gen')
    gen = gen if isinstance(gen, dict) else {}
    gen['resolution'] = quality.normalize(gen.get('resolution'))
    options['gen'] = gen
VID_BGM_TXT = {
    'none': '不要任何背景音乐,只保留人声和环境音',
    'auto': '按画面内容自动配一段背景音乐,音量压低不要盖过人声',
    'pop': '轻快的电子风格背景音乐', 'piano': '温柔的治愈钢琴背景音乐',
    'epic': '有节奏冲击感的史诗鼓点背景音乐', 'urban': '都市律动感的背景音乐',
    'guofeng': '国风民乐背景音乐',
}
VID_SUB_STYLE_TXT = {
    'douyin': '白色字体带黑色描边,位于画面底部居中',
    'yellow': '大号黄色字体带黑色描边,位于画面底部居中',
    'plain': '白色字体,底部一条半透明深色底条',
    'top': '白色字体带黑色描边,位于画面顶部居中',
}
VID_SUB_LANG_TXT = {'zh-CN': '简体中文', 'zh-TW': '繁體中文',
                    'en': 'English', 'ja': '日本語', 'ko': '한국어'}


# ══════════════════════ 解析函数(test10 逐字移植, 纯函数) ══════════════════════

def _strip_code_fences(s: str) -> str:
    s = re.sub(r'^```[\w-]*[ \t]*\n?', '', s)
    s = re.sub(r'\n?```\s*$', '', s)
    return s.strip()


def episode_markers(text: str) -> list:
    """集标记扫描:【第1集】/【第 1 集】/ 行首裸「第1集」→ [{'no','off','end'}, ...]

    ⚠ 只认「标题式」标记 —— 标记前面(同一行)只能是行首空白或 【。
    豆包的建议正文里全是「第 3 集可以加钩子」这种行文, 不校验行首会把
    2 集的剧本解析成 4 集(test10 实测教训, 原样移植)。
    """
    if not text:
        return []
    out = []
    for m in re.finditer(r'(?:【[ \t\u3000]*)?第[ \t\u3000]*(\d+)[ \t\u3000]*集', text):
        # 标记之前(同一行)只能是行首空白 —— 行文里的"第 3 集"不是集标题
        if not re.search(r'(?:\A|\n)[ \t\u3000]*\Z', text[:m.start()]):
            continue
        end = m.end()
        if end < len(text) and text[end] == '】':
            end += 1
        out.append({'no': int(m.group(1)), 'off': m.start(), 'end': end})
    return out


def strip_advice_tail(content: str) -> str:
    """剥掉豆包在集列表之外追加的「创作建议 / 总结 / 说明」尾巴(test10 同源教训)。"""
    m = ADVICE_TAIL_RE.search(content or '')
    if not m:
        return content
    return (content[:m.start()]).rstrip()


def strip_trailing_advice_block(answer: str) -> str:
    """切集**之前**先整段切掉末尾的建议块(否则建议里的「第N集」会变成真集)。"""
    m = ADVICE_TAIL_RE.search(answer or '')
    if not m:
        return answer
    adv_at = m.start()
    # 建议块后面没有任何标题式集标记 → 纯尾巴, 整段砍掉
    if not episode_markers(answer[adv_at:]):
        return (answer[:adv_at]).rstrip()
    return answer


def parse_split_answer(answer: str) -> list:
    """豆包拆剧全文 → [{no, summary, content}, ...](test10 parseSplitAnswer 移植)。"""
    s = (answer or '').strip()
    if not s:
        return []
    s = _strip_code_fences(s)
    s = strip_trailing_advice_block(s)
    marks = episode_markers(s)
    if not marks:
        return []
    segs = []
    for i, mk in enumerate(marks):
        start = mk['end']
        end = marks[i + 1]['off'] if i + 1 < len(marks) else len(s)
        segs.append({'no': mk['no'], 'body': s[start:end]})
    out = []
    for seg in segs:
        body = seg['body'].strip()
        if not body:
            continue
        summary = ''
        m = re.search(r'【?摘要】?[:：]?\s*([^\n]+)', body)
        if m:
            summary = m.group(1).strip()
        m = re.search(r'【?画面】?[:：]?[ \t]*([\s\S]+)\Z', body)
        if m:
            content = m.group(1).strip()
        else:
            # 没有「画面」标签: 去掉摘要行后剩余全部当画面
            content = re.sub(r'【?摘要】?[:：]?[^\n]*\n?', '', body).strip()
        if not content:
            continue
        content = strip_advice_tail(content)
        if not content:
            continue
        if not summary:
            first_line = content.split('\n', 1)[0].strip()
            if first_line and len(first_line) <= 40:
                summary = first_line
        out.append({'no': seg['no'], 'summary': summary[:MAX_EP_SUMMARY], 'content': content})
    if not out:
        return []
    # 同号去重(留最长)—— runner 长文续采(acc_segments)拼出的全量答案里, 被截断的
    # 那一集会出现两段: 原答案短版 + 续答完整版。等长时优先有摘要的那段。
    by_no = {}
    for ep in out:
        kept = by_no.get(ep['no'])
        if (kept is None or len(ep['content']) > len(kept['content'])
                or (len(ep['content']) == len(kept['content'])
                    and not kept['summary'] and ep['summary'])):
            by_no[ep['no']] = ep
    out = sorted(by_no.values(), key=lambda e: e['no'])
    for i, ep in enumerate(out):
        ep['no'] = i + 1   # 连续重排, 防豆包跳号/重复号
    return out


def split_five_blocks_complete(content: str) -> bool:
    """尾集画面五项是否齐全(①~⑤ 序号写法或纯关键词写法, 任一全即算完整)。"""
    for words in (('①', '②', '③', '④', '⑤'), ('主体', '场景', '光线', '景别', '情绪')):
        if all(w in (content or '') for w in words):
            return True
    return False


def split_answer_truncated(eps: list, fixed_episodes: int) -> bool:
    """拆剧回复截断检测(test10 同款): 固定集数没出齐 或 尾集五项不全。"""
    if not eps:
        return True
    if fixed_episodes > 0 and len(eps) < fixed_episodes:
        return True
    return not split_five_blocks_complete(eps[-1]['content'])


def prior_window_from(ep_no: int) -> int:
    """前情回顾窗口下界: 第 N 集只看 [max(1, N-PRIOR_WINDOW), N-1]。"""
    return max(1, int(ep_no) - PRIOR_WINDOW)


def parse_characters(bible: str) -> dict:
    """从人物设定里拆角色(纯正则兜底, test10 parseCharacters 移植)。

    切分只按 [;；。\\r\\n], **不按逗号** —— 外貌描述本身就有逗号, 按逗号切会撕碎。
    """
    bible = (bible or '').strip()
    if not bible:
        return {'characters': [], 'style': ''}
    characters = []
    style_parts = []
    named_segs = 0
    for seg in re.split(r'[;；。\r\n]+', bible):
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r'^([^:：,，、。]{1,12})\s*[:：]\s*(.+)$', seg, re.S)
        if not m:
            continue   # 没有「名字:」的段落跳过 —— 硬猜只会产出垃圾角色
        name, desc = m.group(1).strip(), m.group(2).strip()
        if not name or not desc:
            continue
        named_segs += 1
        if re.search(r'(风格|画风|色调|基调|光影|场景|氛围)', name):
            style_parts.append(desc)   # 「整体画面风格:…」是全剧设置, 不是角色
            continue
        characters.append({'name': name, 'desc': desc})
    if not characters and named_segs > 0:
        # 人物设定里其实没写角色, 别把画风当成一个叫「主角」的角色去出定妆照
        return {'characters': [], 'style': ','.join(style_parts).strip()}
    if not characters:
        # 一个「名字:」都没匹配到(空格分隔写法) → 整段当一个角色, 别装看不见
        characters.append({'name': '主角', 'desc': bible})
    return {'characters': characters, 'style': ','.join(style_parts).strip()}


_SHOOT_TERMS_RE = re.compile(
    r'(镜头|特写|近景|中景|全景|远景|俯拍|仰拍|摇摄|推拉|微推|慢推|跟拍|手持|固定机位'
    r'|运镜|转场|切入|切换到|画面右侧|画面左侧|构图|景深|色调|影调)')


def character_appearance(episode_contents: list, name: str, max_len: int = 380) -> str:
    """从剧本正文里挖角色形象描述(test10 移植): 定妆照的形象来源, 与 char_bible 互补。"""
    name = (name or '').strip()
    if not name:
        return ''
    seen = {}
    for content in episode_contents:
        for sentence in re.split(r'[。；;\r\n]+', str(content or '')):
            sentence = sentence.strip()
            if not sentence or name not in sentence:
                continue
            for clause in re.split(r'[，,]', sentence):
                clause = clause.strip()
                if not clause or len(clause) > 46:
                    continue
                if _SHOOT_TERMS_RE.search(clause):
                    continue   # 拍摄术语描述"怎么拍"而不是"长什么样"
                # 只剩角色名本身没有信息量
                if clause == name or (name in clause and len(clause) <= len(name) + 2):
                    continue
                seen[clause] = True
    parts = sorted(seen.keys(), key=len, reverse=True)   # 长描述(最早最完整的外貌句)排前面
    out = ''
    for c in parts:
        if len(out) + len(c) + 1 > max_len:
            continue
        out += (';' if out else '') + c
    return out


def script_style(episode_contents: list, fallback: str = '') -> str:
    """全剧画风: 取各集画面描述开头重复最多的画风句(test10 移植)。"""
    tally = {}
    for content in episode_contents:
        for sentence in re.split(r'[。；;\r\n]+', str(content or '').strip()):
            sentence = sentence.strip()
            if not sentence or len(sentence) > 40:
                continue
            if not re.search(r'(风格|画风|色调|影调|光线|光影|氛围)', sentence):
                continue
            tally[sentence] = tally.get(sentence, 0) + 1
    if not tally:
        return (fallback or '').strip()
    best = max(tally.items(), key=lambda kv: kv[1])[0]
    # 只出现一次多半是某一集的专属描述, 不当作全剧画风
    return best if (max(tally.values()) >= 2 or len(episode_contents) <= 1) else (fallback or '').strip()


def char_episode_count(episode_contents: list, name: str) -> int:
    """角色出场集数(子串匹配, 与 characterAppearance 同口径)。"""
    name = (name or '').strip()
    if not name:
        return 0
    return sum(1 for c in episode_contents if name in str(c or ''))


def sort_chars_by_priority(chars: list) -> list:
    """按戏份排序: 主角(0) < 配角(1) < 群演(2) → 出场集数多者优先 → 原顺序稳定。"""
    lv_w = {'main': 0, 'support': 1, 'extra': 2}

    def key(it):
        i, c = it
        return (lv_w.get(str(c.get('level') or 'support'), 1),
                -int(c.get('ep_count') or 0), i)
    return [c for _, c in sorted(list(enumerate(chars)), key=key)]


def build_char_sheet_prompt(ch: dict, style: str, pose: str, appearance: str = '') -> str:
    """定妆照提示词: 2026-12-21(第七批-11) 客户要求人物图一律出「三视图」。

    一张图里排**正面 / 侧面 / 背面**三个机位(同一套长相与服装), 后面逐镜生成时
    挂这张图当唯一形象依据 —— 客户原话「人物图肯定是三视图比较好的」。
    旧版是"一个机位一张图", 跨镜容易跑脸, 这次改成三视图基准图。
    """
    shots = {'正面半身像': '角色三视图: 正面半身 / 侧面 45 度全身 / 背面全身, 三个机位并排排在同一张图里',
             '侧面全身像': '角色三视图: 正面全身 / 侧面 45 度全身 / 背面全身, 三个机位并排排在同一张图里'}
    shot = shots.get(pose) or shots['正面半身像']
    style_txt = ('整体画风:' + style + '。') if style else ''
    look = ('剧本中这个角色的固定形象:' + appearance + '。') if appearance else ''
    desc = (ch.get('desc') or ch.get('appearance') or '').strip()
    bible_txt = ('人物设定补充:' + desc + '。') if desc else ''
    return (look + bible_txt + style_txt + shot
            + ',三个机位必须是同一个人: 脸型/发型/服装/配色完全一致, 全身清晰可见, '
              '中性表情,均匀柔和的影棚光线,纯浅灰背景,高清写实,单人。'
              '只生成一张图片,只返回一张图即可(正面/侧面/背面三个机位排在这同一张图里),'
              '不要拆成多张图,不要多给备选版本。'
              '不要文字、不要水印、不要边框、不要其他人物。')


def parse_char_sheet_answer(answer: str) -> dict:
    """豆包角色形象回复 → {characters:[{name,appearance,level}], style}(test10 移植)。

    逐行状态机, 三坑全保: ①【画风】单独占行内容在下一行(inStyle 标志) ②裸行画风
    必须带冒号 ③建议/总结类尾巴从该行整段截断。
    """
    answer = (answer or '').strip()
    if not answer:
        return {'characters': [], 'style': ''}
    answer = _strip_code_fences(answer)
    characters = []
    style = ''
    name = ''
    look = ''
    level = 'support'
    in_style = False

    def flush():
        nonlocal name, look, level
        n = re.sub(r'[。,，;；:：]', '', name or '').strip()
        l = (look or '').strip()
        # 名字 ≤16 字(「黑衣雨衣男」这类); 形象必须有内容, 否则这张定妆照没意义
        if n and len(n) <= 16 and l:
            characters.append({'name': n, 'appearance': l[:400], 'level': level})
        name, look, level = '', '', 'support'

    for line in re.split(r'\r?\n', answer):
        line = line.strip()
        if not line:
            continue
        # 坑 3: 建议/总结类尾巴, 从这行开始整段不要
        if re.match(r'^(以上|总结|建议|如需|希望|如果你|以上是|注[:：]|再给我|给我|把这个|告诉我|帮忙|可以再)', line):
            break
        # 坑 1 + 2: 画风(带或不带【】; 裸行必须带冒号)
        m = re.match(r'^【\s*画风\s*】|^(?:画风|风格|色调|影调|光线|基调)\s*[:：]', line)
        if m:
            flush()
            rest = re.sub(r'^【\s*画风\s*】\s*|^(?:画风|风格|色调|影调|光线|基调)\s*[:：]\s*', '', line)
            if rest:
                style = rest.strip()
                in_style = False
            else:
                in_style = True   # 内容在下一行
            continue
        if in_style:
            style = line.strip()
            in_style = False
            continue
        m = re.match(r'^【\s*角色\s*】|^角色\s*[:：]', line)
        if m:
            flush()
            nm = re.sub(r'^【\s*角色\s*】\s*|^角色\s*[:：]\s*', '', line).strip()
            # 没写层级标注就默认配角(比错标主角安全); 名字内含的裸标签不算 ——
            # 「路人甲」是名字不是标注
            level = 'support'
            lm = (re.search(r'[(（【\[]\s*(主角|配角|群演|龙套|路人)\s*[)）】\]]', nm)
                  or re.search(r'\s(主角|配角|群演|龙套|路人)\s*$', nm))
            if lm:
                level = {'主角': 'main', '配角': 'support'}.get(lm.group(1), 'extra')
                nm = re.sub(r'\s*[(（【\[]\s*(主角|配角|群演|龙套|路人)\s*[)）】\]]', '', nm).strip()
                nm = re.sub(r'\s(主角|配角|群演|龙套|路人)\s*$', '', nm).strip()
            name = nm
            continue
        if not name:
            continue   # 还没进角色块, 先忽略(标题、寒暄)
        line = re.sub(r'^形象\s*[:：]\s*', '', line)
        look = line if not look else look + ',' + line
    flush()
    return {'characters': characters, 'style': (style or '')[:120]}


def pick_char_sheet_for_episode(refs: list, ep_content: str, max_n: int = 0,
                                priority_map: dict = None) -> dict:
    """按集出场选图(test10 移植): 本集谁出场带谁的定妆照, 一个都不命中全量兜底。

    refs: [{'char_name': 名, 'path': 图路径}]; 返回 {'paths': [...], 'used': [角色名]}。
    图位不够按 主角>配角>群演 → 出场集数多优先 截断; path 为空的角色降级文字出场。
    """
    named = [{'row': r, 'char_name': str(r.get('char_name') or '').strip()}
             for r in refs if str(r.get('char_name') or '').strip()]
    if not named:
        # 全是老数据/空列表 → 维持旧行为全带
        return {'paths': [str(r.get('path') or '') for r in refs], 'used': []}
    hit = [it for it in named if it['char_name'] in (ep_content or '')]
    if not hit:
        # 本集一个角色名都没出现(代称/叙述句) → 全带兜底, 别裸奔
        return {'paths': [str(r.get('path') or '') for r in refs], 'used': []}
    # 图位不够时按层级截断(优先级都拿不到按原顺序 = 豆包给的戏份序)
    lv_w = {'main': 0, 'support': 1, 'extra': 2}
    priority_map = priority_map or {}

    def key(it):
        i, item = it
        p = priority_map.get(item['char_name']) or {}
        return (lv_w.get(str(p.get('level') or 'support'), 1),
                -int(p.get('ep_count') or 0), i)
    hit = [item for _, item in sorted(list(enumerate(hit)), key=key)]
    if max_n > 0 and len(hit) > max_n:
        hit = hit[:max_n]
    paths, used = [], []
    for it in hit:
        p = str(it['row'].get('path') or '')
        if not p:
            continue   # 没图不进 used, 该角色降级文字出场(防 paths/used 错位)
        paths.append(p)
        used.append(it['char_name'])
    return {'paths': paths, 'used': used}


# ══════════════════════ 提示词组装(test10 指令逐字移植) ══════════════════════

def build_split_instruction(script_text: str, bible: str, fixed_episodes: int = 0) -> str:
    """拆剧指令(test10 buildSplitInstruction 移植)。"""
    bible = (bible or '').strip()
    bible_block = bible if bible else '(无,按剧本内容自行设定,并在全剧保持一致)'
    if fixed_episodes > 0:
        n = int(fixed_episodes)
        mapping = ['第%d段→第%d集' % (i, i) for i in range(1, min(n, 3) + 1)]
        if n > 3:
            mapping += ['…', '第%d段→第%d集' % (n, n)]
        head = ('你是短剧拆集导演。用户指定了固定集数:这次必须把下面的完整剧本拆成'
                '**恰好 %d 集**,一集都不能多、一集都不能少,每集对应一条 15 秒的 AI 短视频。\n\n' % n)
        count_rule = (
            '- **【最高优先级】总集数 = %d 集,必须正好 %d 集,不多不少**\n'
            '- 集号从【第1集】写到【第%d集】,连续编号:不跳号、不重号、不合并、不留空集\n'
            '- 拆法:先把全剧剧情按节奏切成 %d 段(%s),一段一集\n'
            '- 禁止写「第3-5集」这种合并集号 —— 每集都要单独一个标题行\n'
            '- 全剧结尾必须落在【第%d集】里,不许提前收尾、不许省掉结尾剧情\n'
            '- 每集都要有独立剧情,不许拿同一场戏反复充数\n'
            '- **集数是硬要求,画面字数可以让步**(宁可每集写短一点),但一个集标题都不能少\n'
            % (n, n, n, n, ','.join(mapping), n))
    else:
        head = '你是短剧拆集导演。请把下面的完整剧本拆成若干集,每集对应一条 15 秒的 AI 短视频。\n\n'
        count_rule = '- 集数由剧情自然决定;第一集要 3 秒内抓人,最后一集收尾完整\n'
    fixed_fmt = ''
    if fixed_episodes > 0:
        fixed_fmt = ('开头直接是【第1集】,然后逐集往下写,直到【第%d集】为止 —— 整篇回复里必须正好 %d 个集标题,'
                     '标题个数 = %d,不多不少。\n每集固定两行:第一行「摘要:」,第二行「画面:」;画面不能为空(空画面会被系统判成缺集)。\n'
                     % (fixed_episodes, fixed_episodes, fixed_episodes))

    def _one(i):
        return '【第%d集】\n摘要:本集摘要\n画面:本集画面提示词' % i

    if fixed_episodes > 0 and fixed_episodes <= 4:
        fmt_example = '\n'.join(_one(i) for i in range(1, fixed_episodes + 1))
    elif fixed_episodes > 0:
        fmt_example = (_one(1) + '\n' + _one(2)
                       + '\n……(中间各集照这个格式写,集号连续递增)……\n' + _one(fixed_episodes))
    else:
        fmt_example = '【第1集】\n摘要:本集摘要\n画面:本集画面提示词\n【第2集】\n摘要:本集摘要\n画面:本集画面提示词'
    tail_confirm = ''
    if fixed_episodes > 0:
        tail_confirm = ('最后再确认一次:本次共 %d 集,你的最后一个集标题必须是【第%d集】,'
                        '其后不要再有任何文字。\n' % (fixed_episodes, fixed_episodes))
    return (head
            + '【拆集要求】\n'
            + '- 按剧情节奏切分,每集只承载 15 秒能讲完的内容(约 2-4 个镜头),每集结尾留钩子\n'
            + count_rule
            + '- 摘要:不超过 40 字,概括本集剧情(后续集会拿它当前情回顾,要信息完整)\n'
            + '- 画面:写成可直接用于 AI 视频生成的提示词,120-300 字。这一段是**唯一**交给后续出图/出视频模型的输入,所以必须自带全部信息,不能依赖观众常识。\n'
            + '  每条画面提示词必须写全下面五项,缺一项后面就补不回来:\n'
            + '  ① 主体:人物外貌/发型/当集服装(逐集可能换装,要写清这一集穿什么)+ 动作\n'
            + '  ② 场景:**具体的地点和环境**,写出看得见的实物 —— 空间布局、关键陈设、背景里有什么。\n'
            + '     禁止只写氛围词(「阴森的地铁」「压抑的氛围」这种没法出图),要写成看得见的画面,例如:\n'
            + '     「空旷的末班地铁车厢,车厢门、扶手杆、顶灯、成排座椅、隧道壁反光」\n'
            + '  ③ 光线:时间(白天/黄昏/夜晚)、光源(自然光/路灯/霓虹/台灯)、色温与明暗\n'
            + '  ④ 景别与运镜:中景/近景/特写 + 固定/跟拍/推近/拉远/俯拍\n'
            + '  ⑤ 情绪与氛围:用具体可见的表演(表情、姿态、周围人的反应),不要用抽象氛围词\n'
            + '- **同一个地点跨集出现时,场景描述必须复用同一套空间与陈设说法**(同一个地铁站每次都叫\n'
            + '  「末班地铁车厢」,不要一次叫车厢一次叫地铁),只是光线和天气按当集剧情变 —— 这样\n'
            + '  不同集才能拼成同一部戏,否则每一集像发生在不同地方。\n'
            + '- 各集画面风格统一,人物形象严格遵循人物设定\n'
            + '- 画面里禁止出现「画面比例」「需要声音」「需要字幕」这类拍摄参数句(系统统一追加,写了会打架);禁止出现「第X集」这类字样\n\n'
            + '【输出格式】严格遵守:除下面的格式内容外,不要输出任何其它文字、解释或 markdown 代码块。\n'
            + fixed_fmt
            + '尤其不要在最后一集之后追加「创作建议 / 总结 / 点评 / 优化说明」这类段落,系统会把列表之后的全部内容算进最后一集的画面提示词。\n'
            + fmt_example + '\n'
            + tail_confirm
            + '\n【人物设定】\n' + bible_block + '\n\n'
            + '【完整剧本】\n' + script_text)


def build_char_sheet_instruction(bible: str, script_text: str) -> str:
    """角色归纳指令(test10 buildCharSheetInstruction 移植)。"""
    bible_block = bible.strip() if (bible or '').strip() else '(剧本正文里没单独写人物设定,请你自己从正文归纳)'
    return ("你是短剧美术指导。下面给你一部短剧的完整剧本,请把里面**每个有固定形象的角色**的固定形象归纳出来,供后续画人物定妆照使用。\n\n"
            "【要求】\n"
            "- 覆盖三个层级:主角、配角、全剧反复出场的**固定群演**(比如每集都出现的保安大叔、房东、老板娘),都要列。\n"
            "- 每集才出场一次、互相不可替换的路人(路人甲、顾客、行人、士兵A)没有跨集一致性,不用列。\n"
            "- 按戏份**从重到轻排序:主角在最前,配角次之,固定群演最后**;角色名后面用括号标注层级,如【角色】林晓(主角)。\n"
            "- 每个角色只写**贯穿全剧的固定特征**:年龄、性别、脸型五官、发型、体型、服装(颜色/款式/材质)。\n"
            "- 同一个角色在不同集里可能有别名(比如「雨衣男 / 黑衣雨衣男 / 神秘男人 / 男人」),要合并成一个角色,并用最通用的那个名字。\n"
            "- 剧本里写明的关系(比如「面容与某角色完全一致」「其实是同一个人」)要如实写进形象里。\n"
            "- 不要写这一集的动作、表情、场景、镜头语言,那些会变,不是定妆照要的东西。\n"
            "- 最后单独给出全剧的画风基调一句话。\n"
            "- 列多少个由剧本决定:主角/配角/固定群演各有多少就列多少(最多 12 个,超出舍弃戏份最轻的);"
            "没抢到参考图名额的角色后续会按你写的文字描述出场,所以形象描述务必写全。\n"
            "- 严格按下面的格式输出,不要任何解释、markdown 代码块或建议段落。\n"
            "【格式】\n【角色】角色名(主角)\n形象:年龄性别,脸型五官,发型,体型,服装颜色款式\n"
            "【角色】角色名(配角)\n形象:...\n【角色】角色名(群演)\n形象:...\n【画风】\n一句话画风基调\n\n"
            "【人物设定】\n" + bible_block + "\n\n"
            "【完整剧本】\n" + script_text)


def compose_episode_prompt(ep_no: int, ep_content: str, prior_summaries: dict,
                           bible: str, text_chars: list = None,
                           pic_chars: list = None) -> str:
    """第 N 集上下文头部(test10 composeEpisodePrompt 移植)。

    这是"豆包每次新会话没记忆"的解法: 本集之前最近 PRIOR_WINDOW 集的摘要显式带给它。
    参考图↔角色映射列表不渲染(test10 2026-10-18 定案: 编号列表会把豆包路由进
    AI 编程入口/拒单, 张数不是闸门 —— 角色长相靠【统一人物设定】+ 定妆照本身兜底)。

    pic_chars: 本集实际挂上的定妆照角色名(顺序 = 上传顺序 = @图片N 的编号)。
    这里把编号点出来, 豆包才知道「哪张图是哪个角色」—— 不点, 图就只是"参考图",
    人物长相对不上号。
    """
    parts = []
    bible = (bible or '').strip()
    if bible:
        parts.append('【统一人物设定】\n' + bible)
    if prior_summaries:
        lines = ['第%d集:%s' % (no, str(s).strip()) for no, s in sorted(prior_summaries.items())]
        parts.append('【前情回顾】\n' + '\n'.join(lines)
                     + '\n本集必须无缝衔接上面的剧情,人物形象、场景风格与设定严格一致')
    if pic_chars:
        lines = ['@图片%d = %s(定妆照, 外貌/服装以这张图为准)' % (i, str(nm).strip())
                 for i, nm in enumerate(pic_chars, 1)]
        parts.append('【本集参考图】\n' + '\n'.join(lines)
                     + '\n@图片N 就是本条消息里上传的第 N 张参考图, 按上面的编号对上人物')
    # 参考图预算有限, 出不了图的角色把「名字:外貌」写给豆包, 按描述自己生成外形
    for c in (text_chars or []):
        pass  # (占位保持结构, 实际拼接在下方)
    if text_chars:
        lines = [str(c['name']).strip() + ':' + str(c['appearance']).strip() for c in text_chars]
        parts.append('【本集出场但无参考图的角色(严格按文字描述生成外形,全剧保持一致,不要自行发挥)】\n'
                     + '\n'.join(lines))
    parts.append('【本集画面】\n' + (ep_content or '').strip())
    return '\n\n'.join(parts)


_PCT_RATIO_RE = re.compile(r'画面比例\s*\d+\s*[:：]\s*\d+')
_SOUNDKEY_RE = re.compile(r'需要声音|无声音|需要字幕|无字幕')
_SUBWORD_RE = re.compile(r'字幕(文字按照视频内容分析文字。)?')
_NOTEXT_RE = re.compile(r'不要在画面(中)?出现任何(文字|字幕|水印|标志|logo)', re.I)
_VOICEKEY_RE = re.compile(r'人声(语气|语速|语言)[^。]*(。|;|；)?')
_PUNCT_RUN_RE = re.compile(r'([。.!?！？,，;；])[。.!?！？,，;；\s]+')


def _clean_video_base(raw: str) -> str:
    """test15 composeVideoPrompt baseClean 逐字移植: 剥拍摄参数句 + 折叠重复标点。"""
    s = str(raw or '')
    s = _PCT_RATIO_RE.sub('', s)
    s = _SOUNDKEY_RE.sub('', s)
    s = _SUBWORD_RE.sub('', s)
    s = _NOTEXT_RE.sub('', s)
    s = _VOICEKEY_RE.sub('', s)
    s = _PUNCT_RUN_RE.sub(r'\1', s)
    return s.rstrip()


def _sound_prompt(g: dict) -> str:
    """vidSoundPrompt 移植(选项 key 与前端表单一字不差)。"""
    if str(g.get('sound') or '1') != '1':
        return '整条视频不要任何人声(没有说话声、没有旁白、没有配音),画面完全静音。'
    sfx = [str(x) for x in (g.get('sfx') or []) if str(x).strip()]
    extra = str(g.get('soundExtra') or '').strip()
    return ('需要人声。配音语言:' + VID_LANG_TXT.get(g.get('lang') or 'zh', '中文')
            + '。语气:' + (str(g.get('tone') or '').strip() or '自然')
            + '。' + VID_SPEED_TXT.get(g.get('speed') or 'normal', '正常语速')
            + '。' + VID_BGM_TXT.get(g.get('bgm') or 'auto', VID_BGM_TXT['none'])
            + (('。环境音效:' + '、'.join(sfx) + ',音量要轻') if sfx else '')
            + (('。' + extra) if extra else '')
            + '。')


def _subtitle_prompt(g: dict) -> str:
    """vidSubtitlePrompt 移植(台词上屏/无字幕/实景文字分支全保)。"""
    m = g.get('subtitle') or 'auto'
    no_text = str(g.get('noText') or '1') != '0'
    if m == 'none':
        out = '不要任何字幕,画面里也不要出现标题、文字板、贴纸。'
    else:
        extra = str(g.get('subExtra') or '').strip()
        style = VID_SUB_STYLE_TXT.get(g.get('subStyle') or 'douyin', VID_SUB_STYLE_TXT['douyin'])
        lang = VID_SUB_LANG_TXT.get(g.get('subLang') or 'zh-CN', '简体中文')
        out = ('需要字幕,字幕' + style + ',字幕语言使用' + lang
               + ',字幕内容与画面里说话的内容严格同步,一句一条,不要错别字。')
        if m == 'script':
            script_line = str(g.get('script') or '').strip()
            if script_line:
                out = ('字幕必须严格逐字使用下面这段台词,一个字都不要改、不要总结、不要补充、'
                       '不要添加原文没有的内容:「' + script_line + '」'
                       + '。字幕' + style + ',按台词顺序逐句上屏,每句不超过 15 个字。')
            else:
                out = ('需要字幕,字幕' + style
                       + ',字幕内容由你根据画面里说话的内容自动生成。')
        if extra:
            out += extra + '。'
    if no_text and m != 'none':
        out += '除字幕以外,画面里不要出现任何其它文字、水印、logo、标题栏或贴纸。'
    elif not no_text and m == 'none':
        out += '画面里可以保留自然的招牌、路牌等实景文字。'
    return out


def compose_video_prompt(raw: str, gen: dict, n_refs: int = 0) -> str:
    """视频提示词组装(test15 composeVideoPrompt 逐字移植, 引擎端 Python 版)。

    剧本每集与手动视频任务同一条链路: refs 声明 → 画面比例/人声/字幕 → 成片质量
    → 生成方式(直接开始不追问)。runner 侧 _build_prompt 会再加固定前缀
    「生成一个视频，只生成一个，提示词:」, 与手动任务完全一致。
    """
    g = dict(DEFAULT_GEN)
    g.update(gen or {})
    base = _clean_video_base(raw)
    sep = ' ' if re.search(r'[。.!?！？,，;；]$', base) else '。'
    out = ''
    if n_refs > 0:
        out += ('随本条消息上传的图片是视频画面参考图, 用于参考人物形象与画面构图; '
                '上传顺序就是 @图片1、@图片2… 的编号, 按【本集参考图】里的编号对上人物。\n\n')
    parts = [base + sep + '画面比例 ' + str(g.get('ratio') or '16:9') + '。']
    parts.append(_sound_prompt(g))
    parts.append(_subtitle_prompt(g))
    out += ''.join(p for p in parts if p)
    quality = []
    if str(g.get('sound') or '1') != '0':
        quality.append('配音:台词准确无错漏,断句通顺,与字幕同步。')
    if (g.get('subtitle') or 'auto') != 'none':
        quality.append('字幕:' + ('与配音台词一字对应,' if str(g.get('sound') or '1') != '0' else '')
                       + '无错别字,字体清晰锐利,不扭曲、不变形、不模糊,不被裁切或压边。')
    if quality:
        out += '\n\n【成片质量】\n' + '\n'.join(quality)
    out += ('\n\n【生成方式】\n按上面的设定生成一段视频成片。\n'
            '上面的设定就是全部需求,成片画面全部按设定原创生成。\n'
            '直接开始,不要向用户追问或确认。')
    return out


# ── 云端Minimax-H3 六段式提示词(官方 h3-prompt-writing skill 的字段名与顺序一字不差) ──
# 豆包链路吃「【统一人物设定】+【前情回顾】+【本集画面】」的中文段落;
# H3 吃六段式(subject_definitions / summary / retention_analysis /
# detailed_description / overall_soundscape / non_diegetic_music), 且硬规则禁止否定词 ——
# 豆包链路原文里「本集出场但无参考图的角色」正好是否定词, H3 会反着理解。
# 所以 H3 这条链路本地拼六段式: 拆剧出来的每集画面 + 角色定妆照(只写本单真有的编号)
# + 生成设置(音景/配乐) —— 不调豆包、不花豆包额度。
_H3_STYLE_RE = re.compile(r'写实|电影|3D|三维|动画|水墨|赛博|胶片|油画|国风|二次元|像素|纪录片')
_H3_LEVEL_TXT = {'main': '主角', 'support': '配角', 'extra': '群演'}
_H3_MUSIC_TXT = {
    'pop': '轻快的电子风格背景音乐, 节奏干净。',
    'piano': '温柔的治愈钢琴背景音乐, 力度轻。',
    'epic': '有节奏冲击感的史诗鼓点背景音乐。',
    'urban': '都市律动感的背景音乐。',
    'guofeng': '国风民乐背景音乐, 乐器以笛与古筝为主。',
    'auto': '一段贴合画面情绪的轻量配乐, 音量压低, 位于人声之下。',
}


def _h3_shots(text: str, seconds: int = 15) -> str:
    """原稿 → 镜头段([Shot 1] / [Shot 2] At MM:SS.mmm, …)(ui/app.js xcdhShots 移植)。"""
    t = str(text or '').strip()
    if not t:
        return ''
    segs = [s.strip() for s in re.split(r'\n?-{3,}\n?', t) if s.strip()]
    if len(segs) <= 1:
        segs = [s.strip() for s in re.split(r'\n\s*\n', t) if s.strip()]
    if not segs:
        segs = [t]
    segs = [re.sub(r'\s*\n\s*', ' ', s).strip() for s in segs]   # 一镜一行
    step = (float(seconds) or 15) / len(segs)
    out = []
    for i, s in enumerate(segs):
        if i == 0:
            out.append('[Shot 1] ' + s)
        else:
            at = step * i
            out.append('[Shot %d] At %02d:%06.3f, %s'
                       % (i + 1, int(at // 60), at % 60, s))
    return '\n'.join(out)


def _rb_std_tags(text: str) -> str:
    """@图片N → <Picture N>(RB 页面统一 MiniMax-H3 标准写法; @图片N 是豆包那套)。"""
    s = str(text or '')
    s = re.sub(r'@图片(\d+)', r'<Picture \1>', s)
    s = re.sub(r'@视频(\d+)', r'<Video \1>', s)
    s = re.sub(r'@音频(\d+)', r'<Audio \1>', s)
    return s


def compose_h3_prompt(ep_no: int, ep_content: str, ep_summary: str = '',
                       priors: dict = None, bible: str = '', chars: list = None,
                       pic_chars: list = None, gen: dict = None,
                       seconds: int = 15) -> str:
    """云端Minimax-H3 六段式提示词(剧本链路本地拼, 不调豆包)。

    pic_chars: 与 @图片N 顺序一一对应的角色名(第 N 张参考图 = pic_chars[N-1]),
               调用方只传**真正会发上去**的那些, 否则提示词里会点到没传的编号。
    """
    g = dict(DEFAULT_GEN)
    g.update(gen or {})
    ep_content = str(ep_content or '').strip()
    ep_summary = str(ep_summary or '').strip()
    bible = str(bible or '').strip()
    chars = [c for c in (chars or []) if str(c.get('name') or '').strip()]
    pic_chars = [str(x).strip() for x in (pic_chars or []) if str(x).strip()]
    pic_no = {}
    for i, nm in enumerate(pic_chars, 1):
        pic_no.setdefault(nm, i)
    # 本集出场角色: 名字出现在本集画面里的 + 挂了定妆照的
    names = []
    for c in chars:
        nm = str(c['name']).strip()
        if nm in pic_no or nm in ep_content:
            names.append(nm)
    by_name = {str(c['name']).strip(): c for c in chars}

    # ① subject_definitions
    subj, ret = [], []
    for i, nm in enumerate(names, 1):
        c = by_name.get(nm) or {}
        app = str(c.get('appearance') or '').strip()
        lv = _H3_LEVEL_TXT.get(str(c.get('level') or 'support'), '角色')
        head = '<Subject %d> 是%s%s' % (i, lv, nm)
        if app:
            head += ', ' + app
        subj.append(head + ' —— 外貌、发型与服装全片保持一致')
        if nm in pic_no:
            n = pic_no[nm]
            subj.append('@图片%d 是 <Subject %d> 的定妆照参考, 外貌与服装以它为准' % (n, i))
            ret.append('@图片%d (appears in [Shot 1]): fully_preserved - '
                       '人物外貌与画面构图以参考图为准' % n)
        ret.append('<Subject %d> (appears in [Shot 1]): fully_preserved - '
                   '外貌、服装与气质全片与参考保持一致' % i)
    if not names:
        # 没有角色表(没跑角色归纳) → 人物设定只能原样带过去
        subj.append('<Subject 1> 按下面的统一人物设定出场, 外貌与服装全片保持一致'
                    + ((' —— ' + bible[:400]) if bible else ''))
        ret.append('<Subject 1> (appears in [Shot 1]): fully_preserved - '
                   '外貌、服装与气质全片保持一致')

    # ② summary: 方括号任务类型前缀 + 一段短话
    lead = ep_summary or (re.split(r'[。\n]', ep_content)[0] if ep_content else '')
    lead = lead.strip().rstrip('。')
    cont = ''
    if priors:
        last = max(int(k) for k in priors)
        cont = ' 本集承接第%d集剧情, 人物形象与场景与前集保持一致。' % last
    summary = '[reference generation] ' + (lead or '本集画面')
    if names:
        summary += ', 主体是 <Subject 1>'
    summary += '。' + cont

    # ③ detailed_description
    head_lines = []
    if not _H3_STYLE_RE.search(ep_content):
        head_lines.append('写实电影质感，自然光影。')
    if str(g.get('sound') or '1') == '1':
        head_lines.append('人物配音语言: %s, 语气%s, %s。'
                          % (VID_LANG_TXT.get(g.get('lang') or 'zh', '中文'),
                             str(g.get('tone') or '').strip() or '自然',
                             VID_SPEED_TXT.get(g.get('speed') or 'normal', '正常语速')))
    body = _h3_shots(ep_content, seconds)
    detail = '\n'.join(head_lines + ([body] if body else []))

    # ④⑤ 音景 / 配乐
    if str(g.get('sound') or '1') != '1':
        sound, music = 'N/A', 'N/A'
    else:
        sfx = [str(x) for x in (g.get('sfx') or []) if str(x).strip()]
        sound = ('现场环境音: ' + '、'.join(sfx) + ', 与画面里的动作节奏同步。' if sfx
                 else '现场环境音: 脚步声、衣物摩擦、呼吸等物理音, 与画面里的动作节奏同步。')
        music = _H3_MUSIC_TXT.get(str(g.get('bgm') or 'auto'), _H3_MUSIC_TXT['auto'])

    return '\n\n'.join([
        'subject_definitions:\n' + '\n'.join(subj),
        'summary:\n' + summary,
        'retention_analysis:\n' + '\n'.join(ret),
        'detailed_description:\n' + detail,
        'overall_soundscape:\n' + sound,
        'non_diegetic_music:\n' + music,
    ])


def episode_quality(content: str, summary: str) -> dict:
    """拆剧结果质检(test10 episodeQuality 移植, 读时现算不落库)。"""
    issues = []
    content = content or ''
    net = len(re.sub(r'\s+', '', content))
    m_adv = ADVICE_TAIL_RE.search(content)
    adv_off = m_adv.start() if m_adv else -1
    if content == '':
        issues.append({'level': 'bad', 'msg': '画面提示词为空,生成必失败'})
    elif adv_off == 0:
        issues.append({'level': 'bad', 'msg': '本集画面疑似是「创作建议/总结」段落,真正的画面提示词丢了'})
    else:
        if adv_off > 0:
            issues.append({'level': 'warn', 'msg': '提示词里残留「建议/总结」类文字,会一起发给视频模型,建议删掉'})
        if net < EP_QUALITY_MIN_CHARS:
            issues.append({'level': 'warn', 'msg': '画面提示词仅约 %d 字,信息量不足 15 秒容量(建议 120-300 字),建议编辑补充' % net})
        elif net > EP_QUALITY_MAX_CHARS:
            issues.append({'level': 'warn', 'msg': '画面提示词约 %d 字,明显超过 15 秒能承载的容量(建议 120-300 字),建议编辑精简' % net})
        if re.search(r'画面比例|需要声音|需要字幕|第\d+集', content):
            issues.append({'level': 'warn', 'msg': '提示词含拍摄参数句或「第X集」字样(系统统一追加,写了会打架),建议编辑删掉'})
    if not (summary or '').strip() and content:
        issues.append({'level': 'warn', 'msg': '本集摘要为空,后续集的前情回顾会缺本集剧情'})
    level = 'ok'
    for it in issues:
        if it['level'] == 'bad':
            level = 'bad'
            break
        level = 'warn'
    return {'level': level, 'issues': issues}


def _safe_name(name: str) -> str:
    # 2026-12-03: 走共享的 win_safe_name(额外挡 Windows 保留设备名)
    return paths.win_safe_name(name, default='char', max_len=24, replace_space=True)


# ══════════════════════ 编排器(状态机推进, 全部落库) ══════════════════════

class ScriptOrch:
    """剧本模式编排器: 对外提供 bridge 调用面, 对内监听队列终态回调推进流程。"""

    def __init__(self, db_file: str, queue, log_fn=None, push_fn=None):
        self.store = ScriptStore(db_file, log_fn=log_fn)
        self._queue = queue
        self._log = log_fn or (lambda msg: None)
        self._push = push_fn or (lambda ev, data: None)
        self._merge = None       # video_merge.MergeManager, bridge 启动后注入

    def set_merge(self, merge_mgr):
        self._merge = merge_mgr

    # ── 小工具 ──
    def _options(self, script_id: int) -> dict:
        try:
            return json.loads(self.store.get_script(script_id).get('options_json') or '{}') or {}
        except Exception:   # noqa: BLE001 options 损坏按空
            return {}

    def _save_options(self, script_id: int, options: dict):
        self.store.set_options(script_id, options)

    def _emit(self, script_id: int, kind: str, extra: dict = None):
        try:
            data = {'script_id': int(script_id), 'kind': kind}
            if extra:
                data.update(extra)
            self._push('script_event', data)
        except Exception as e:  # noqa: BLE001 推送失败不影响流程
            self._log('script_event 推送异常(忽略): %s' % e)

    def _script_dir(self, script_id: int) -> str:
        return self.store.script_dir(paths.downloads_dir(), script_id)

    @staticmethod
    def _gen_of(options: dict) -> dict:
        g = dict(DEFAULT_GEN)
        g.update(options.get('gen') or {})
        return g

    @staticmethod
    def _merged_gen(script: dict, overrides: dict) -> dict:
        try:
            options = json.loads(script.get('options_json') or '{}') or {}
        except Exception:   # noqa: BLE001
            options = {}
        g = dict(DEFAULT_GEN)
        g.update(options.get('gen') or {})
        g.update(overrides or {})
        return g

    # ══════════ 建剧本(自动拆剧 / 手动逐集) ══════════
    def create_auto(self, title, script_text, char_bible, options=None) -> int:
        title = str(title or '').strip()[:MAX_TITLE_LEN]
        script_text = str(script_text or '').strip()
        char_bible = str(char_bible or '').strip()
        if not script_text:
            raise ValueError('请填写剧本正文')
        if len(script_text) > MAX_SCRIPT_LEN:
            raise ValueError('剧本正文最长 %d 字(当前 %d 字)' % (MAX_SCRIPT_LEN, len(script_text)))
        if len(char_bible) > MAX_BIBLE_LEN:
            raise ValueError('人物设定最长 %d 字(当前 %d 字)' % (MAX_BIBLE_LEN, len(char_bible)))
        options = dict(options or {})
        fixed = int(options.get('fixed_episodes') or 0)
        if fixed:
            if fixed > MAX_FIXED_EPISODES:
                raise ValueError('固定集数最多 %d 集(每集=1条豆包视频, 防一键批量烧穿当日额度)' % MAX_FIXED_EPISODES)
            options['fixed_episodes'] = fixed
        _seed_gen_tier(options)
        sid = self.store.create_script(title, script_text, char_bible, 'auto', options)
        self._log('剧本 #%d 已创建(自动拆剧, %d字, 固定%s集)' % (sid, len(script_text), fixed or '无'))
        self._start_split(sid)
        return sid

    def create_manual(self, title, char_bible, options=None) -> int:
        title = str(title or '').strip()[:MAX_TITLE_LEN]
        char_bible = str(char_bible or '').strip()
        if len(char_bible) > MAX_BIBLE_LEN:
            raise ValueError('人物设定最长 %d 字(当前 %d 字)' % (MAX_BIBLE_LEN, len(char_bible)))
        options = dict(options or {})
        _seed_gen_tier(options)
        sid = self.store.create_script(title, '', char_bible, 'manual', options)
        self._log('剧本 #%d 已创建(手动逐集)' % sid)
        self._emit(sid, 'updated')
        return sid

    # ══════════ 拆剧 ══════════
    def start_split(self, script_id: int, force: bool = False) -> dict:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        if sc['status'] == 'splitting':
            raise ValueError('本剧本正在拆剧中')
        if not str(sc['script_text'] or '').strip():
            raise ValueError('本剧本没有剧本正文, 无法拆剧(手动模式请直接添加集)')
        # force 闸门: 已提交过视频的剧本重拆会把集退回 pending、关联丢失(test10 同款)
        if not force:
            busy = [e for e in self.store.list_episodes(script_id)
                    if e['status'] in ('submitted', 'done')]
            if busy:
                raise ValueError('已有 %d 集提交过视频, 重拆会丢失已生成的关联; 确认请带 force 重试' % len(busy))
        return self._start_split(script_id)

    def _start_split(self, script_id: int) -> dict:
        sc = self.store.get_script(script_id)
        options = self._options(script_id)
        fixed = int(options.get('fixed_episodes') or 0)
        instruction = build_split_instruction(sc['script_text'], sc['char_bible'], fixed)
        # 拆剧=普通 chat 任务 + 长文续采(agent_continue=SPLIT_RESUME_MAX 轮同会话「继续」):
        # runner 采集到稳定全文后若被截断, 同会话自动续答, 全文拼接交 parse_split_answer
        # 同号去重 —— test10 的 submitSplitResume 续答链由现役续采机制原生承接, 零新引擎代码
        params = {'script_id': script_id, 'script_role': 'split',
                  'agent_continue': SPLIT_RESUME_MAX, 'timeout_s': SPLIT_TIMEOUT_S,
                  'fixed_episodes': fixed}
        tid = self._queue.add_task('chat', instruction, '', params)
        self.store.update_script(script_id, status='splitting', split_task_id=tid,
                                 split_text='', split_rounds=0, error='')
        self._log('剧本 #%d 拆剧已入队(任务 #%d, 固定%s集)' % (script_id, tid, fixed or '无'))
        self._emit(script_id, 'splitting', {'task_id': tid})
        return {'ok': True, 'task_id': tid, 'status': 'splitting'}

    def _advance_split(self, task: dict, status: str):
        params = self._task_params(task)
        sid = int(params.get('script_id') or 0)
        sc = self.store.get_script(sid)
        if not sc or int(sc.get('split_task_id') or 0) != int(task.get('id') or 0):
            return   # 剧本已删 / 旧拆剧任务的迟到收尾, 不覆盖新一轮
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:   # noqa: BLE001
                result = {}
            text = str(result.get('text') or result.get('lastText') or '').strip()
            # 全文留档(重新解析/报障对账用)
            self.store.update_script(sid, split_text=text)
            try:
                with open(os.path.join(self._script_dir(sid), 'split_answer.md'),
                          'w', encoding='utf-8') as f:
                    f.write(text + '\n')
            except OSError as e:
                self._log('剧本 #%d 拆剧全文留档失败(忽略): %s' % (sid, e))
            eps = parse_split_answer(text)
            if eps:
                self.store.replace_episodes(sid, eps)
                fixed = int(params.get('fixed_episodes') or 0)
                note = ''
                if fixed and len(eps) < fixed:
                    # 软失败(test10 finishSplitReady soft): 集数不足照常落库可生成,
                    # 用户可编辑/重拆; 续答轮次已烧完, 再硬等只会超时
                    note = '固定 %d 集只拆出 %d 集(豆包输出受限), 可编辑或重拆' % (fixed, len(eps))
                self.store.update_script(sid, status='ready', error=note)
                self._log('剧本 #%d 拆剧完成: %d 集%s' % (sid, len(eps), ('; ' + note) if note else ''))
                self._emit(sid, 'split_done', {'episodes': len(eps), 'note': note})
                self._after_ready(sid)
            else:
                self.store.update_script(sid, status='split_failed',
                                         error='豆包未返回有效剧集(全文已留档, 可重拆或联系代理查看任务链路)')
                self._log('剧本 #%d 拆剧失败: 未解析出任何集' % sid)
                self._emit(sid, 'split_failed')
        elif status == 'failed':
            self.store.update_script(sid, status='split_failed',
                                     error=str(task.get('error') or '拆剧任务失败')[:300])
            self._log('剧本 #%d 拆剧任务失败: %s' % (sid, str(task.get('error') or '')[:120]))
            self._emit(sid, 'split_failed')
        else:   # canceled → 退回草稿可重拆
            self.store.update_script(sid, status='draft', error='拆剧已取消')
            self._emit(sid, 'updated')

    def _after_ready(self, script_id: int):
        """拆剧 ready 后的自动链: auto_prep(默认开)先出定妆照; auto_generate(默认关)
        决定定妆照收尾后是否自动逐集生成 —— 用户拍板默认关闭, 防一键烧穿当日额度。"""
        options = self._options(script_id)
        if options.get('auto_prep', True):
            try:
                self.start_char_sheet(script_id)
                return
            except Exception as e:  # noqa: BLE001 定妆照启动失败不拦生成
                self._log('剧本 #%d 自动定妆照启动失败(继续后续流程): %s' % (script_id, e))
        if options.get('auto_generate'):
            self.generate_all(script_id)

    # ══════════ 人物定妆照(两阶段: 归纳 → 出图) ══════════
    def start_char_sheet(self, script_id: int) -> dict:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        if sc['status'] not in ('ready', 'draft'):
            raise ValueError('剧本尚未就绪(先完成拆剧或添加集)')
        options = self._options(script_id)
        cs = options.get('char_sheet') or {}
        if cs.get('status') in ('extracting', 'running'):
            raise ValueError('角色归纳正在进行中')
        eps = self.store.list_episodes(script_id)
        if not eps:
            raise ValueError('没有集, 先拆剧或添加集')
        instruction = build_char_sheet_instruction(sc['char_bible'], sc['script_text'])
        params = {'script_id': script_id, 'script_role': 'char_extract',
                  'timeout_s': CHAREXT_TIMEOUT_S}
        tid = self._queue.add_task('chat', instruction, '', params)
        cs.update({'status': 'extracting', 'task_id': tid, 'error': '',
                   'characters': cs.get('characters') or [], 'style': cs.get('style') or ''})
        options['char_sheet'] = cs
        self._save_options(script_id, options)
        self._log('剧本 #%d 角色归纳已入队(任务 #%d)' % (script_id, tid))
        self._emit(script_id, 'char_extracting', {'task_id': tid})
        return {'ok': True, 'task_id': tid}

    def _advance_char_extract(self, task: dict, status: str):
        params = self._task_params(task)
        sid = int(params.get('script_id') or 0)
        options = self._options(sid)
        cs = options.get('char_sheet') or {}
        if cs.get('task_id') != int(task.get('id') or 0):
            return   # 旧归纳任务迟到收尾, 不覆盖新一轮
        if status == 'canceled':
            cs['status'] = 'idle'
            options['char_sheet'] = cs
            self._save_options(sid, options)
            self._emit(sid, 'updated')
            return
        parsed = {'characters': [], 'style': ''}
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:   # noqa: BLE001
                result = {}
            parsed = parse_char_sheet_answer(str(result.get('text') or ''))
        if not parsed['characters']:
            # 降级正则(test10 同款: 豆包调用失败/解析为空 → parseCharacters 兜底,
            # 质量打折但功能不瘫), 形象用 bible 描述 + 剧本正文挖出的外貌互补
            sc = self.store.get_script(sid)
            fallback = parse_characters(str(sc.get('char_bible') or ''))
            contents = [str(e.get('content') or '') for e in self.store.list_episodes(sid)]
            chars = []
            for c in fallback['characters']:
                ap = character_appearance(contents, c['name'])
                desc = str(c.get('desc') or '').strip()
                merged = (desc + (';' + ap if ap else ''))[:400]
                chars.append({'name': c['name'], 'appearance': merged,
                              'level': 'main' if len(chars) == 0 else 'support'})
            parsed = {'characters': chars, 'style': script_style(contents, fallback.get('style') or '')}
            if status == 'done' and chars:
                self._log('剧本 #%d 角色归纳降级为正则解析(%d 个角色)' % (sid, len(chars)))
            elif status == 'done':
                self.store.update_script(sid, error='角色归纳未解析到角色(定妆照跳过, 视频走纯文字形象)')
        if parsed['characters'][:CHAR_SHEET_MAX_CHARS]:
            parsed['characters'] = parsed['characters'][:CHAR_SHEET_MAX_CHARS]
            contents = [str(e.get('content') or '') for e in self.store.list_episodes(sid)]
            for c in parsed['characters']:
                c.setdefault('ep_count', char_episode_count(contents, c['name']))
                c.setdefault('path', '')
                c.setdefault('img_status', 'pending')
                c.setdefault('img_task_id', 0)
                c.setdefault('error', '')
            ordered = sort_chars_by_priority(parsed['characters'])
            for i, c in enumerate(ordered):
                # 出图预算: 戏份最重的前 CHAR_SHEET_BUDGET 个出图, 其余文字出场(test10 拍板)
                c['img_status'] = 'pending' if i < CHAR_SHEET_BUDGET else 'text'
            cs.update({'status': 'ready', 'style': parsed.get('style') or '',
                       'characters': ordered, 'task_id': 0, 'error': ''})
        else:
            cs.update({'status': 'failed', 'task_id': 0,
                       'error': '未解析到任何角色(人物设定为空且正文无固定角色)'})
        options['char_sheet'] = cs
        self._save_options(sid, options)
        n_img = sum(1 for c in cs['characters'] if c['img_status'] == 'pending')
        self._log('剧本 #%d 角色归纳收尾: %d 角色, %d 张出图, 其余文字出场'
                  % (sid, len(cs['characters']), n_img))
        self._emit(sid, 'char_ready', {'characters': len(cs['characters']), 'images': n_img})
        if cs['status'] == 'ready' and n_img:
            self._queue_char_images(sid)
        else:
            self._char_settled(sid)

    def _queue_char_images(self, script_id: int):
        """阶段二: 逐角色串行出图(一次只入队一个 image 任务)。

        2026-12-08 串行化(用户实测事故根因): 同时并发多个 image 任务跑在同一
        豆包账号, 会话页会残留多张生成图, collector 扫描「下载原图」只认页面
        最后一个按钮 → 多个角色明明各出各的图, 采集回来全是同一张(都是最后一
        个任务那张)。改为一个角色落库后再接力下一个, 每个任务会话只含一张图。
        """
        self._queue_next_char_image(script_id)

    def _queue_next_char_image(self, script_id: int) -> bool:
        """串行接力: 入队下一个 pending 角色; 没有 pending 则进入收尾。"""
        options = self._options(script_id)
        cs = options.get('char_sheet') or {}
        chars = cs.get('characters') or []
        if any(c.get('img_status') == 'queued' for c in chars):
            return False   # 已有在途定妆照任务, 绝不并发(防采集串图)
        target = None
        for c in chars:
            if c.get('img_status') == 'pending':
                target = c
                break
        if not target:
            self._char_settled(script_id)
            return False
        sdir = self._script_dir(script_id)
        prompt = build_char_sheet_prompt(target, cs.get('style') or '', '正面半身像',
                                         str(target.get('appearance') or ''))
        # 2026-12-09(用户要求): 定妆照走**图片专区**的功能(ai_xcdh_img), 不占豆包号
        params = {'ratio': '1:1', 'tier': 'free', 'dest_dir': sdir, 'script_id': script_id,
                  'script_role': 'char_img', 'char_name': target['name']}
        tid = self._queue.add_task('ai_xcdh_img', prompt, '', params)
        target['img_status'] = 'queued'
        target['img_task_id'] = tid
        target['error'] = ''
        options['char_sheet'] = cs
        self._save_options(script_id, options)
        self._log('剧本 #%d 定妆照串行出图: 角色「%s」入队(任务 #%d), 完成后再出下一张'
                  % (script_id, target['name'], tid))
        self._emit(script_id, 'char_img_queued', {'char_name': target['name'], 'task_id': tid})
        return True

    def requeue_char_image(self, script_id: int, char_name: str,
                           variant: bool = False) -> dict:
        """单张重出(失败重试 / 已有图替换)。
        variant=True = 多版本模式: 已有锁定形象(path)时, 新图进候选池 variants
        不覆盖锁定形象, 供用户挑图锁定(2026-11-26 角色卡系统)。"""
        options = self._options(script_id)
        cs = options.get('char_sheet') or {}
        target = None
        for c in cs.get('characters') or []:
            if c.get('name') == char_name:
                target = c
                break
        if not target:
            raise ValueError('角色不存在: %s' % char_name)
        if target.get('img_status') == 'queued':
            raise ValueError('该角色定妆照正在生成中')
        # 串行约束: 任一角色在途时不允许再发起第二张(并发会串图, 见 _queue_char_images)
        if any(c.get('img_status') == 'queued' for c in (cs.get('characters') or [])):
            raise ValueError('另一个角色的定妆照正在生成中, 等这张完成后再发起')
        if variant and len(target.get('variants') or []) >= CHAR_VARIANTS_MAX:
            raise ValueError('候选图已达 %d 张上限, 请先清理不满意的' % CHAR_VARIANTS_MAX)
        sdir = self._script_dir(script_id)
        prompt = build_char_sheet_prompt(target, cs.get('style') or '', '正面半身像',
                                         str(target.get('appearance') or ''))
        params = {'ratio': '1:1', 'tier': 'free', 'dest_dir': sdir, 'script_id': script_id,
                  'script_role': 'char_img', 'char_name': char_name}
        if variant:
            params['char_img_variant'] = 1
        tid = self._queue.add_task('ai_xcdh_img', prompt, '', params)
        target['img_status'] = 'queued'
        target['img_task_id'] = tid
        target['error'] = ''
        options['char_sheet'] = cs
        self._save_options(script_id, options)
        self._emit(script_id, 'char_img_queued', {'char_name': char_name, 'task_id': tid})
        return {'ok': True, 'task_id': tid}

    def set_char_path(self, script_id: int, char_name: str, path: str) -> dict:
        """挑图锁定(2026-11-26): 把候选池中某张设为锁定形象, 原锁定形象回候选池。
        path 必须是当前 path 或 variants 之一, 否则拒绝(防悬空引用)。"""
        options = self._options(script_id)
        cs = options.get('char_sheet') or {}
        target = None
        for c in cs.get('characters') or []:
            if c.get('name') == char_name:
                target = c
                break
        if not target:
            raise ValueError('角色不存在: %s' % char_name)
        cur = str(target.get('path') or '')
        variants = [str(v) for v in (target.get('variants') or []) if str(v)]
        path = str(path or '')
        if path == cur:
            return {'ok': True, 'msg': '该图已是锁定形象'}
        if path not in variants:
            raise ValueError('所选图不在该角色的候选图中, 请刷新后重试')
        variants = [v for v in variants if v != path]
        if cur and os.path.isfile(cur):
            variants.insert(0, cur)
        target['path'] = path
        target['variants'] = variants[:CHAR_VARIANTS_MAX]
        options['char_sheet'] = cs
        self._save_options(script_id, options)
        self._emit(script_id, 'char_path_set', {'char_name': char_name})
        return {'ok': True, 'msg': '已锁定该形象'}

    def _advance_char_image(self, task: dict, status: str):
        params = self._task_params(task)
        sid = int(params.get('script_id') or 0)
        char_name = str(params.get('char_name') or '')
        is_variant = bool(params.get('char_img_variant'))
        options = self._options(sid)
        cs = options.get('char_sheet') or {}
        target = None
        for c in cs.get('characters') or []:
            if c.get('name') != char_name:
                continue
            if is_variant:
                target = c   # 多版本任务: 按角色名收, img_task_id 已被后续重排顶掉也算数
            elif int(c.get('img_task_id') or 0) == int(task.get('id') or 0):
                target = c
            if target is not None:
                break
        if not target:
            return   # 旧任务迟到收尾(已被重排), 忽略
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:   # noqa: BLE001
                result = {}
            files = [str(p) for p in (result.get('files') or []) if str(p)]
            moved = ''
            if files and os.path.isfile(files[0]):
                src = files[0]
                dst = os.path.join(os.path.dirname(src),
                                   'char_%s_%d%s' % (_safe_name(char_name), int(time.time()),
                                                     os.path.splitext(src)[1] or '.png'))
                try:
                    os.replace(src, dst)
                    moved = dst
                except OSError as e:
                    self._log('定妆照改名失败(用原路径): %s' % e)
                    moved = src
            if moved and os.path.isfile(moved):
                old = str(target.get('path') or '')
                if is_variant and old and os.path.isfile(old):
                    # 多版本模式: 锁定形象不动, 新图进候选池供挑图锁定
                    variants = [str(v) for v in (target.get('variants') or [])
                                if str(v) and os.path.isfile(str(v)) and str(v) != moved]
                    variants.append(moved)
                    target['variants'] = variants[:CHAR_VARIANTS_MAX]
                    target['img_status'] = 'done'
                    self._log('剧本 #%d 定妆照候选图 +1: %s(锁定形象不覆盖)'
                              % (sid, os.path.basename(moved)))
                else:
                    target['path'] = moved
                    target['img_status'] = 'done'
                    self._log('剧本 #%d 定妆照完成: %s → %s'
                              % (sid, char_name, os.path.basename(moved)))
            else:
                target['img_status'] = 'failed'
                target['error'] = '任务完成但产物缺失, 可重出'
        elif status == 'failed':
            target['img_status'] = 'failed'
            target['error'] = str(task.get('error') or '生成失败')[:200]
        else:   # canceled → 标记失败可单张重出, 让串行链继续下一个(不自动重跑这张)
            target['img_status'] = 'failed'
            target['error'] = '已取消, 可单张重出'
        options['char_sheet'] = cs
        self._save_options(sid, options)
        self._emit(sid, 'char_img_done', {'char_name': char_name, 'img_status': target['img_status']})
        if target['img_status'] != 'queued':
            self._queue_next_char_image(sid)   # 串行接力下一张/收尾

    def _char_settled(self, script_id: int):
        """定妆照全部收尾(完成/失败/文字出场) → auto_generate 开关决定是否自动逐集生成。"""
        options = self._options(script_id)
        cs = options.get('char_sheet') or {}
        pending = [c for c in (cs.get('characters') or [])
                   if c.get('img_status') in ('pending', 'queued')]
        if pending:
            return   # 还有图没落地(极端: 重排竞态), 等下一次收尾
        cs['status'] = 'done' if cs.get('status') == 'ready' else cs.get('status')
        options['char_sheet'] = cs
        self._save_options(script_id, options)
        self._emit(script_id, 'char_settled')
        if options.get('auto_generate'):
            self._log('剧本 #%d 定妆照收尾, 自动逐集生成开 → 全集入队' % script_id)
            self.generate_all(script_id)

    # ══════════ 每集视频生成 ══════════
    def _episode_prompt(self, script: dict, ep: dict, gen: dict,
                         engine: str = 'doubao') -> dict:
        """单集提示词组装(test10 generate() 移植): 上下文 + 按集出场选图 + 降级。

        engine=doubao 时额外拼豆包专属指令(配音/字幕/成片质量/生成方式);
        H3/Seedance 走服务器中转, 那些豆包专属指令会误导模型 → 只用基础画面提示词。
        engine=h3 时再换 云端Minimax-H3 官方六段式(本地拼, 不调豆包) —— 豆包那段中文
        里有「无参考图」这种否定词, H3 硬规则禁止否定词, 直发会被反着理解。
        """
        sid = int(script['id'])
        ep_content = str(ep.get('content') or '').strip()
        if not ep_content:
            raise ValueError('本集画面内容为空, 请先编辑本集')
        cs = (self._options(sid).get('char_sheet') or {})
        chars = [c for c in (cs.get('characters') or []) if str(c.get('name') or '').strip()]
        # 前情回顾: 本集最近 PRIOR_WINDOW 集摘要(与生成进度无关, 可任意顺序逐集生成)
        no = int(ep['episode_no'])
        priors = {}
        for e in self.store.list_episodes(sid):
            eno = int(e['episode_no'])
            if prior_window_from(no) <= eno < no and str(e.get('summary') or '').strip():
                priors[eno] = e['summary']
        # 按集出场选图(定妆照路径全部先做存在性校验, 失效的当没图 → 该角色文字出场)
        cs_refs = []
        priority_map = {}
        for c in chars:
            p = str(c.get('path') or '')
            if p and os.path.isfile(p):
                cs_refs.append({'char_name': c['name'], 'path': p})
            priority_map[c['name']] = {'level': str(c.get('level') or 'support'),
                                       'ep_count': int(c.get('ep_count') or 0)}
        picked = pick_char_sheet_for_episode(cs_refs, ep_content, VIDEO_REFS_MAX, priority_map)
        cs_paths, cs_used = picked['paths'], picked['used']
        # H3 参考图上限 8 张(服务端 T15_AI_H3_MAX_REFS): 这里先截, 提示词里点到的
        # @图片N 与真正发上去的图一一对应, 不会点到没传的编号
        if engine == 'h3' and len(cs_paths) > 8:
            cs_paths, cs_used = cs_paths[:8], cs_used[:8]
        # RB 国内版: 参考图上限按**档位实际槽位**截(视频档 9 张);
        #   截完再拼提示词 → 提示词里点到的编号与真正发上去的图一一对应
        if engine == 'rb':
            _rb_cap = rb_h3.preset_max_images(str(gen.get('rb_preset') or 'h3_fast')) or 9
            if len(cs_paths) > _rb_cap:
                cs_paths, cs_used = cs_paths[:_rb_cap], cs_used[:_rb_cap]
        # 单张定妆照降级文字出场(test10 2026-10-17: 1 图 + 长提示词确定性误进 AI 编程模式;
        # 剧本模式无手传图/尾帧, 总附件恰 1 张即此形态)
        # 只对豆包生效: 那是豆包网页端的毛病; H3/Seedance 走的是纯 HTTP 接口,
        # 单张参考图照常带(用户花钱买的就是"人物一致"), 降级等于白扔定妆照。
        if engine == 'doubao' and len(cs_paths) == 1:
            self._log('剧本 #%d 第%d集: 单定妆照降级文字出场(防AI编程模式): %s'
                      % (sid, no, cs_used[0] if cs_used else ''))
            cs_paths, cs_used = [], []
        # 豆包VIP通道是纯 HTTP 画布接口, 没有豆包网页端"1 图 + 长提示词误进 AI 编程模式"
        # 的毛病 —— 单张定妆照照常带(人物一致才是花钱买的), 不降级。
        # 无图角色(没排上图/图失效/被降级)= 本集出场但没带图的 → 文字描述注入
        used_set = set(cs_used)
        text_chars = []
        for c in chars:
            cn = str(c.get('name') or '').strip()
            ap = str(c.get('appearance') or '').strip()
            if not cn or not ap or cn in used_set:
                continue
            if cn not in ep_content:
                continue   # 本集没出场, 不注入
            text_chars.append({'name': cn, 'appearance': ap})
        prompt = compose_episode_prompt(no, ep_content, priors,
                                        str(script.get('char_bible') or ''), text_chars,
                                        cs_used)
        if engine == 'doubao':
            final = compose_video_prompt(prompt, gen, n_refs=len(cs_paths))
        elif engine == 'dbguest':
            # 豆包VIP通道: 基础中文画面提示词(同 Seedance 口径) —— 不拼豆包网页端的
            # 配音/字幕/清晰度指令, 那些是给豆包对话页的, 画布接口不吃
            final = prompt
        elif engine == 'h3':
            final = compose_h3_prompt(no, ep_content, str(ep.get('summary') or ''),
                                      priors, str(script.get('char_bible') or ''),
                                      chars, cs_used, gen, seconds=15)
        elif engine == 'rb':
            # RB 国内版 = RunningHub 上的 MiniMax H3 工作流 → 同样是 H3 官方六段式;
            #   素材编号统一成 RB 口径 <Picture N>(@图片N 是豆包那套写法)
            final = _rb_std_tags(compose_h3_prompt(
                no, ep_content, str(ep.get('summary') or ''),
                priors, str(script.get('char_bible') or ''),
                chars, cs_used, gen, seconds=15))
        else:
            final = prompt   # Seedance 2.0/2.5: 沿用基础中文画面提示词(非 H3 六段式)
        ref_used = [{'kind': 'char', 'path': p, 'char_name': (cs_used[i] if i < len(cs_used) else '')}
                    for i, p in enumerate(cs_paths)]
        return {'prompt': final, 'ref_images': cs_paths, 'ref_used': ref_used}

    def generate_episode(self, ep_id: int, gen_overrides: dict = None) -> dict:
        ep = self.store.get_episode(ep_id)
        if not ep:
            raise ValueError('集不存在')
        sid = int(ep['script_id'])
        script = self.store.get_script(sid)
        if not script:
            raise ValueError('所属剧本不存在')
        if script['status'] not in ('ready', 'draft'):
            raise ValueError('剧本尚未就绪(拆剧中或拆剧失败)')
        if ep['status'] == 'submitted':
            raise ValueError('本集已在生成队列中')
        gen = self._merged_gen(script, gen_overrides)
        # 2026-11-27 剧本模式也能选引擎(之前硬编码豆包 video):
        #   doubao=豆包视频(占账号额度, 带配音/字幕/清晰度指令)
        #   h3=云端Minimax-H3(0.8 算力/集, 固定 15s, 只收图≤8)
        #   h3s=云端Seedance 2.0 fast(1.6 算力/集, 5/10/15s, 只收图≤9)
        #   h3s25=云端Seedance 2.5(0.16 算力/秒 × 秒数, 4~30s, 图≤9/视频≤3/音频≤3)
        engine = str(gen.get('engine') or 'doubao').strip().lower()
        # 2026-12-20: 追加 h3s26/happywan/pixverse(云端视频中转新增的 3 个云端模型)
        if engine not in ('h3', 'h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse', 'dbguest', 'rb'):
            engine = 'doubao'
        ttype = ('ai_h3s26' if engine == 'h3s26' else
                 ('ai_happywan' if engine == 'happywan' else
                  ('ai_pixverse' if engine == 'pixverse' else
                   ('ai_h3s25' if engine == 'h3s25' else
                    ('ai_h3s' if engine == 'h3s' else
                     ('ai_h3' if engine == 'h3' else
                      ('ai_db_guest' if engine == 'dbguest' else 'video')))))))
        composed = self._episode_prompt(script, ep, gen, engine)
        if engine == 'rb':
            ttype = 'ai_rb'
        params = {'ratio': str(gen.get('ratio') or '16:9'), 'script_id': sid,
                  'script_role': 'ep_video', 'ep_id': int(ep_id),
                  # 剧本契约: 每集=一条 15 秒视频; 提示词不带时长文本, 不显式声明
                  # 会被 estimate_task 按 5s 兜底低估 3 倍配额
                  'duration': 15}
        if engine == 'rb':
            # RB 国内版任务(RunningHub H3 工作流)—— 2026-12-21 接进剧本模式逐集生成:
            #   走 RH 账号额度(赠送桶/福利vip次数), **不占服务器算力**。
            rb_preset = str(gen.get('rb_preset') or 'h3_fast').strip() or 'h3_fast'
            if (rb_preset not in rb_h3.PRESETS
                    or (rb_h3.PRESETS[rb_preset].get('kind') or 'video') != 'video'):
                rb_preset = 'h3_fast'
            if not composed['ref_images']:
                # 4 个 RB 视频档位都是 Ref2VA(要参考图) —— 本集没有可用定妆照就别白跑
                raise ValueError('RB 档位需要参考图: 本集没有可用定妆照 —— '
                                 '先生成定妆照, 或换其它引擎')
            params.update({
                # 2026-12-22: 平台跟着页面走 —— 国内版 rb_video / 国际版 rb_intl_video
                #   (前端 scrGenFormOf 按当前页填 rb_platform), 这里不再写死国内版。
                'rb_platform': str(gen.get('rb_platform') or 'rh_cn'),
                'rb_free': 1,                       # 只吃 RH 账号额度(不占服务器算力)
                'rb_preset': rb_preset,
                # 成片档位: 工作流固定 1.0 MP(720P 档), 1080P/2K/4K 是本机 ffmpeg 超分
                'resolution': quality.tier_label(gen.get('resolution')),
                'rb_params': {
                    'prompt': composed['prompt'],
                    'duration': 15,                 # 剧本契约: 每集一条 15 秒
                    'aspectRatio': rb_h3.aspect_label(gen.get('ratio')),
                    'quality': '1.0 MP',            # RB 固定 1.0 MP
                },
                'rb_plain': '0', 'rb_ws': '1', 'rb_browser': '0',
            })
        if engine == 'doubao':
            # 清晰度档位与手动视频任务同口径: runner 注入分辨率意图 + 秒数配额
            # 按档位倍率准入 + 落盘后队列本地超分, 三处全读 params.resolution
            params['resolution'] = quality.normalize(gen.get('resolution'))
        if engine == 'dbguest':
            # 豆包VIP通道(视频专区-豆包)参数口径: 固定 720P 不超分, 时长 4~15 秒,
            # 画幅 6 档 + auto, 参考图 ≤9。不传 resolution —— 队列超分闭环不含该类型。
            params.pop('resolution', None)
            ratio = str(gen.get('ratio') or '16:9')
            if ratio not in ('auto', '9:16', '16:9', '1:1', '3:4', '4:3', '21:9'):
                ratio = '16:9'
            params['ratio'] = ratio
            params['duration'] = max(4, min(15, int(params.get('duration') or 15)))
            params['portrait_stylize'] = 'auto'
        if composed['ref_images']:
            # 参考图上限: ai_h3 8 张, 豆包/豆包VIP通道/ai_h3s 9 张
            lj_max = {'h3s25': 10, 'h3s26': 10, 'happywan': 50, 'pixverse': 30}.get(engine, 9)
            if engine == 'rb':
                lj_max = rb_h3.preset_max_images(str(params.get('rb_preset') or '')) or 9
            params['ref_images'] = composed['ref_images'][:8 if engine == 'h3' else lj_max]
        tid = self._queue.add_task(ttype, composed['prompt'], '', params)
        self.store.update_episode(ep_id, status='submitted', video_task_id=tid,
                                  video_path='', error='',
                                  ref_used_json=json.dumps(composed['ref_used'], ensure_ascii=False))
        self._log('剧本 #%d 第%d集生成已入队(任务 #%d, 参考图 %d 张)'
                  % (sid, ep['episode_no'], tid, len(composed['ref_images'])))
        self._emit(sid, 'ep_submitted', {'ep_id': int(ep_id), 'task_id': tid})
        return {'ok': True, 'task_id': tid}

    def generate_all(self, script_id: int, gen_overrides: dict = None) -> dict:
        script = self.store.get_script(script_id)
        if not script:
            raise ValueError('剧本不存在')
        if script['status'] not in ('ready', 'draft'):
            raise ValueError('剧本尚未就绪(拆剧中或拆剧失败)')
        queued = 0
        errs = []
        for ep in self.store.list_episodes(script_id):
            if ep['status'] not in ('pending', 'failed'):
                continue
            try:
                self.generate_episode(int(ep['id']), gen_overrides)
                queued += 1
            except Exception as e:  # noqa: BLE001 单集失败不拦其余集
                errs.append('第%d集: %s' % (ep['episode_no'], e))
                self.store.update_episode(int(ep['id']), status='failed', error=str(e)[:200])
        self._log('剧本 #%d 全集生成入队: %d 集%s' % (script_id, queued, ('; 跳过 ' + '; '.join(errs)) if errs else ''))
        self._emit(script_id, 'generate_all', {'queued': queued, 'errors': errs})
        return {'ok': True, 'queued': queued, 'errors': errs}

    def _advance_ep_video(self, task: dict, status: str):
        params = self._task_params(task)
        sid = int(params.get('script_id') or 0)
        ep_id = int(params.get('ep_id') or 0)
        ep = self.store.get_episode(ep_id)
        if not ep or int(ep.get('video_task_id') or 0) != int(task.get('id') or 0):
            return   # 集已删/旧任务迟到收尾, 忽略
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:   # noqa: BLE001
                result = {}
            # ⚠ 取值顺序: **先 files 再 videos**。
            # files = 本机绝对路径(豆包VIP通道/中转通道都放这儿);
            # videos = 远端直链或 dict 字符串, 永远不是本机路径。
            # 反过来写会每集都判"任务完成但视频产物缺失"(老代码就是这个顺序, 坑)。
            videos = [str(p) for p in ((result.get('files') or []) + (result.get('videos') or []))
                      if str(p)]
            video_path = ''
            for p in videos:
                if os.path.isfile(p):
                    video_path = p
                    break
            if video_path:
                self.store.update_episode(ep_id, status='done', video_path=video_path, error='')
                self._log('剧本 #%d 第%d集完成: %s' % (sid, ep['episode_no'], os.path.basename(video_path)))
            else:
                self.store.update_episode(ep_id, status='failed', error='任务完成但视频产物缺失, 可重新生成')
        elif status == 'failed':
            self.store.update_episode(ep_id, status='failed',
                                      error=str(task.get('error') or '生成失败')[:300])
            self._log('剧本 #%d 第%d集生成失败: %s' % (sid, ep['episode_no'], str(task.get('error') or '')[:120]))
        else:   # canceled → 回 pending
            self.store.update_episode(ep_id, status='pending', error='已取消')
        self._emit(sid, 'ep_done' if status == 'done' else 'ep_failed',
                   {'ep_id': ep_id, 'episode_no': int(ep['episode_no'])})

    # ══════════ 集编辑(手动模式 / 拆剧结果微调) ══════════
    def add_episode(self, script_id: int, content: str, summary: str = '') -> int:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        content = str(content or '').strip()
        if len(content) < MIN_EP_CONTENT:
            raise ValueError('画面描述太短(至少 %d 字, 太短豆包没东西可拍)' % MIN_EP_CONTENT)
        n = self.store.episode_counts(script_id).get('total', 0)
        if n >= MAX_FIXED_EPISODES:
            raise ValueError('最多 %d 集(每集=1条豆包视频, 防一键批量烧穿当日额度)' % MAX_FIXED_EPISODES)
        ep_id = self.store.add_episode(script_id, content, str(summary or '').strip()[:MAX_EP_SUMMARY])
        self._emit(script_id, 'updated')
        return ep_id

    def update_episode(self, ep_id: int, content: str = None, summary: str = None) -> dict:
        ep = self.store.get_episode(ep_id)
        if not ep:
            raise ValueError('集不存在')
        if ep['status'] == 'submitted':
            raise ValueError('本集正在生成中, 不能编辑')
        fields = {}
        if content is not None:
            content = str(content).strip()
            if len(content) < MIN_EP_CONTENT:
                raise ValueError('画面描述太短(至少 %d 字)' % MIN_EP_CONTENT)
            fields['content'] = content
        if summary is not None:
            fields['summary'] = str(summary).strip()[:MAX_EP_SUMMARY]
        if fields:
            self.store.update_episode(ep_id, **fields)
        self._emit(int(ep['script_id']), 'updated')
        return {'ok': True}

    def delete_episode(self, ep_id: int) -> dict:
        ep = self.store.get_episode(ep_id)
        if not ep:
            raise ValueError('集不存在')
        if ep['status'] == 'submitted':
            raise ValueError('本集正在生成中, 先取消任务再删除')
        self.store.delete_episode(ep_id)
        self._emit(int(ep['script_id']), 'updated')
        return {'ok': True}

    def update_script(self, script_id: int, title: str = None, char_bible: str = None,
                      script_text: str = None, options: dict = None,
                      gen: dict = None, auto_prep: bool = None,
                      auto_generate: bool = None) -> dict:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        fields = {}
        if title is not None:
            fields['title'] = str(title).strip()[:MAX_TITLE_LEN]
        if char_bible is not None:
            char_bible = str(char_bible).strip()
            if len(char_bible) > MAX_BIBLE_LEN:
                raise ValueError('人物设定最长 %d 字' % MAX_BIBLE_LEN)
            fields['char_bible'] = char_bible
        if script_text is not None:
            script_text = str(script_text).strip()
            if len(script_text) > MAX_SCRIPT_LEN:
                raise ValueError('剧本正文最长 %d 字' % MAX_SCRIPT_LEN)
            fields['script_text'] = script_text
        if any(v is not None for v in (options, gen, auto_prep, auto_generate)):
            cur = self._options(script_id)
            if options:
                cur.update(options)
            if gen:
                cur.setdefault('gen', {}).update(gen)
            if auto_prep is not None:
                cur['auto_prep'] = bool(auto_prep)
            if auto_generate is not None:
                cur['auto_generate'] = bool(auto_generate)
            fields['options_json'] = json.dumps(cur, ensure_ascii=False)
        if fields:
            self.store.update_script(script_id, **fields)
        self._emit(script_id, 'updated')
        return {'ok': True}

    def delete_script(self, script_id: int) -> dict:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        # 剧本级任务(拆剧/角色归纳)若还在跑, 先取消, 防终态回调写回已删剧本
        for tid, role_key in ((sc.get('split_task_id'), None),):
            if tid:
                try:
                    self._queue.cancel(int(tid))
                except Exception:   # noqa: BLE001 任务不存在/已终态, 忽略
                    pass
        cs = (self._options(script_id).get('char_sheet') or {})
        if cs.get('task_id'):
            try:
                self._queue.cancel(int(cs['task_id']))
            except Exception:   # noqa: BLE001
                pass
        for c in (cs.get('characters') or []):
            if c.get('img_status') == 'queued' and c.get('img_task_id'):
                try:
                    self._queue.cancel(int(c['img_task_id']))
                except Exception:   # noqa: BLE001
                    pass
        n_eps = self.store.delete_script(script_id)
        self.store.delete_script_dir(paths.downloads_dir(), script_id)
        self._log('剧本 #%d 已删除(含 %d 集)' % (script_id, n_eps))
        self._emit(script_id, 'deleted')
        return {'ok': True, 'episodes': n_eps}

    # ══════════ 合并(委托现役 MergeManager) ══════════
    def episode_video_paths(self, script_id: int) -> list:
        """已完成的集视频路径(按集号序), 供合并/详情用。"""
        out = []
        for ep in self.store.list_episodes(script_id):
            p = str(ep.get('video_path') or '')
            if p and os.path.isfile(p):
                out.append(p)
        return out

    def merge(self, script_id: int, mode: str = 'auto') -> dict:
        if not self._merge:
            raise ValueError('合并模块未就绪')
        script = self.store.get_script(script_id)
        if not script:
            raise ValueError('剧本不存在')
        plist = self.episode_video_paths(script_id)
        if len(plist) < 2:
            raise ValueError('至少要有 2 集已生成视频才能合并(当前 %d)' % len(plist))
        name = (script.get('title') or '剧本-%d' % script_id)
        r = self._merge.start(plist, name=str(name), mode=str(mode) or 'auto')
        self._emit(script_id, 'merge_started')
        return r

    # ══════════ 详情(bridge script_detail 接口) ══════════
    def detail(self, script_id: int) -> dict:
        sc = self.store.get_script(script_id)
        if not sc:
            raise ValueError('剧本不存在')
        options = self._options(script_id)
        eps = []
        for ep in self.store.list_episodes(script_id):
            item = dict(ep)
            item['ref_used'] = self._load_json(ep.get('ref_used_json'))
            item['quality'] = episode_quality(str(ep.get('content') or ''), str(ep.get('summary') or ''))
            eps.append(item)
        counts = self.store.episode_counts(script_id)
        cs = options.get('char_sheet') or {}
        out = {'script': {k: sc[k] for k in
                          ('id', 'title', 'char_bible', 'script_text', 'source', 'status',
                           'split_task_id', 'split_text', 'error', 'created_at', 'updated_at')},
               'options': options,
               'gen': self._gen_of(options),
               'char_sheet': cs,
               'episodes': eps,
               'counts': counts,
               'video_paths': self.episode_video_paths(script_id)}
        return out

    def list_scripts(self, source: str = '') -> dict:
        rows = self.store.list_scripts(source or '')
        for r in rows:
            try:
                r['options'] = json.loads(r.pop('options_json') or '{}') or {}
            except Exception:   # noqa: BLE001
                r['options'] = {}
            r.pop('script_text', None)   # 列表不带正文(大字段), detail 再取
            r.pop('split_text', None)
            r['counts'] = self.store.episode_counts(r['id'])   # 列表行进度摘要("12/30 集完成")
        return {'ok': True, 'data': rows}

    # ══════════ 队列终态回调总路由(bridge._on_task_finish 接入) ══════════
    def on_task_finish(self, task: dict, status: str):
        """队列任务终态 → 按_params.script_role 分发推进(回调异常绝不外溢)。"""
        try:
            role = str(self._task_params(task).get('script_role') or '')
            if not role:
                return
            self._log('剧本编排收尾: role=%s task=#%s status=%s' % (role, task.get('id'), status))
            if role == 'split':
                self._advance_split(task, status)
            elif role == 'char_extract':
                self._advance_char_extract(task, status)
            elif role == 'char_img':
                self._advance_char_image(task, status)
            elif role == 'ep_video':
                self._advance_ep_video(task, status)
        except Exception as e:  # noqa: BLE001 编排收尾绝不影响队列/桥层
            self._log('剧本编排终态处理异常(忽略): %s' % e)

    # ── 静态小工具 ──
    @staticmethod
    def _task_params(task: dict) -> dict:
        try:
            return json.loads(task.get('params') or '{}') or {}
        except Exception:   # noqa: BLE001 params 损坏按空
            return {}

    @staticmethod
    def _load_json(s) -> object:
        try:
            return json.loads(s or '[]')
        except Exception:   # noqa: BLE001
            return []

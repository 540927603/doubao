# -*- coding: utf-8 -*-
"""任务执行器(P2-5): 队列领取任务后跑完整生成链路。

线程模型(定案, 见 manager.py): Runner.run 在队列工作线程被调用, 但所有浏览器操作
经 manager.dispatch 进入账号属主线程执行(_run_on_worker) —— Playwright sync 对象
跨线程调用必炸("Cannot switch to a different thread", 首轮 E2E 实战踩坑)。

链路(全本地, 不走服务器): 打开账号 → 新对话 → 填 prompt 发送 → 轮询采集
→ 按 type 走不同完成判据 → 无水印下载落 downloads/。

完成判据(轮询 scan_conv):
- chat:  lastText 连续稳定(流式渲染结束)
- image: 出现 ≥1 张生成图 → 逐张点「下载原图」
- video: 出现视频卡片 + 「下载无水印视频」按钮 → hover+click 拦 get_download_info

拒单/风控文案(REJECT_RE)一旦命中立即失败, 不空轮询(省额度)。
video 拒单对齐 test10 doubao.php 现役策略(2026-10-21 夜间豆包 web 全量拒单实测):
拒单后自动换新会话重发(豆包进搜索/写作模式后会一直拒, 新会话是唯一重置),
最多重试 2 次, 仍拒才最终失败。

2026-10-30(问题3, test10 1:1 对齐): video 链路删掉"自动先生成参考图再图生视频"的
两段式 —— test10 cmdVideo 现役就是视频消息直接提交(参考图可选), EXE 同样: 有
params.ref_image 就带图发, 没有就纯文字发, 被拒走换新会话重试环, 不再自动生图。

2026-10-22 拒单已实测到三类变体, 全部收敛进 _Rejected → 换新会话重试:
1) 显式拒单文案   → collector.REJECT_RE
2) 伪成功"提示词参考"(回文字不回产物) → collector.REJECT_PROMPTONLY_RE
3) 伪成功"已生成…画面为…"纯文字描述产物(无关键词无产物, 最难缠)
   → REJECT_STALL_S 停滞兜底: lastText 连续 90s 无变化+全程无生成中+无产物。

2026-10-30(问题1/2, 用户实测 1.0.49): 软拒单先劝回 —— "很抱歉，我目前没办法直接生成
图片/视频成片…复制到文生图工具"这类回复, 先在同会话自动回劝回语(FORCE_REPLY_TEXT,
2026-10-31 起为「你直接生成」)再等一轮
(force_replies 次, 远程可调); 劝不动才按上面三条换新会话重试。
2026-11-19(ren123 事故, 6 会话连环烧额度根因链, 全部实测实锤):
1) 回显误判: collector 的 lastText 选择器把"用户消息气泡"当成豆包回复 —— 我们发出的
   748 字视频剧本(含台词"碎了？")被当成豆包回复, 剧本问号触发"反问悬置"判死 →
   连环换新会话重发。修复: 回显识别(_is_prompt_echo), 回显期间不做任何文本判定。
2) 确认后无等待窗: 自动回确认文案后, 豆包组织生成 >90s 没出新回复, 问句原文悬置
   被"反问悬置"判死(4 个会话死在这一刀)。修复: confirm_pending 等待窗(确认后只等
   新回复, confirm_wait 秒才判死, 远程可调)。
3) 确认回复发送失败(输入区被参数确认卡遮挡)曾是 TimeoutError 直接炸任务 → 现在
   只记日志继续轮询, 交确认等待窗/反问悬置兜底。
4) 产物优先: 额度/违规/代码产物文本判定一律排在"页面已有产物"之后 —— 视频已在
   页面上时, 回复文案里的任何词都不再判死任务。
5) 终局收割: 任务判死宣告前回访本次尝试过的全部会话做最后一轮产物收割(ren123
   第 1 个会话视频实际已生成, 豆包 App 可见, 引擎却失败 —— 收割可直接转成功)。
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
import time

from .. import chain, paths, queue_manager
from . import ai_agnes as ai_agnes_mod
from . import ai_dh as ai_dh_mod
from . import ai_h3 as ai_h3_mod
from . import ai_h3s as ai_h3s_mod
from . import ai_h3s25 as ai_h3s25_mod
# 2026-12-20: 云端视频中转新增 3 个视频模型(执行逻辑共用 ai_ljvideo.py)
from . import ai_ljvideo as ai_ljvideo_mod
from . import ai_h3s26 as ai_h3s26_mod
from . import ai_happywan as ai_happywan_mod
from . import ai_pixverse as ai_pixverse_mod
from . import ai_image as ai_image_mod
from . import ai_music as ai_music_mod
from . import ai_rb as ai_rb_mod
from . import ai_xcdh as ai_xcdh_mod
from . import captcha as captcha_mod
from . import captcha_gate as captcha_gate_mod
from . import collector, doubao_auth, manager as manager_mod, selectors
from . import db_guest as db_guest_mod
from . import image_sketch
from . import wm_repair as wm_repair_mod

CHAT_TIMEOUT_S = 180
# 2026-11-16(小说/法务智能体): novel 长文生成(大纲/章节/一键成书多轮续写)实测单轮
# 流式输出 1~3 分钟, 一键成书多轮续写累计可达 15~25 分钟 —— 600s(10 分钟)起步,
# 可经服务器远程配置 timeouts.novel 在 20~7200s 间热调; legal 回复短, 600s 足够。
NOVEL_TIMEOUT_S = 1800
LEGAL_TIMEOUT_S = 600
# 2026-11-17(文案智能体): 与 legal 同量级(单轮结构化生成, 回复短), 600s 起步可远程热调
COPYWRITER_TIMEOUT_S = 600
IMAGE_TIMEOUT_S = 300
# 2026-10-30(用户实测 1.0.49 问题3): 豆包视频生成实测 10~30 分钟才回推送, 旧 660s(11 分钟)
# 等不到 —— 浏览器里视频出来了, 任务已按超时判失败。放宽到 1800s(30 分钟);
# 2026-10-31(用户实测 1.0.52 问题3): 30 分钟仍贴着上界(豆包高峰期实测有 >30 分钟才
# 推送的), 放宽到 3600s(60 分钟); 仍可经服务器远程配置 timeouts.video 在 20~7200s 间热调。
VIDEO_TIMEOUT_S = 3600
POLL_INTERVAL_S = 5.0
# 2026-10-31(用户实测 1.0.58): 伪成功/换皮拒单的停滞判定窗 90s→60s —— 真机日志显示
# 换皮拒单要等满 90s 才换新会话, 用户视角就是"卡住一直生成中"。真受理的任务有
# "生成中"关键词闩锁(ever_generating)与产物出现兜底, 60s 不会误杀。
REJECT_STALL_S = 60
# 2026-10-30(用户实测 1.0.49 问题1/2): 豆包"拒单"很多是可被劝回的软拒绝 ——
# "很抱歉，我目前没办法直接生成图片/视频成片…你可以把提示词复制到文生图/文生视频工具"
# "我暂时没办法直接生成图片哦，你把下面这段完整提示词复制到文生图工具"。这类回复
# 只要再回一句豆包就会直接开生成。老行为是立刻换新会话重发, 重试额度
# (2 次)耗尽即整单失败 —— 用户实测 7 分钟失败就是这条链路烧完了。新行为: 同会话先
# 劝一次, 真不受理再换新会话。
# 2026-10-31(用户实测 1.0.52 问题1, 用户拍板): 劝回语钉死为「你直接生成」——
# "强制生成。"实测劝不动, 用户明确要求匹配到软拒单关键词后回这句。
FORCE_REPLY_TEXT = '你直接生成'
# 长文续采指令(2026-11-16 novel/legal): 同会话回这句让豆包接着写 —— 明确"不要重复/
# 不要总结/不要询问", 防续写轮次被反问/复读浪费(反问轮 UI 侧按短文本不触发续采)。
CONTINUE_TEXT = ('继续，接着上文直接往下写，不要重复已经写过的内容，'
                 '不要总结，不要询问，直接输出后续正文。')


# 2026-12-25(第五十七批): 期望 JSON 的任务(md_assets_chat / md_sb_chat)用它判
# 「豆包这条回复的 JSON 到底完整没有」:
#   complete = JSON 已闭合(直接收工, 绝不再发「继续」)
#   partial = 被截断(可以续写让它把 JSON 补完)
#   none    = 压根没出 JSON(模型跑偏, 续写只会写出正文, 必须停)
def json_out_state(text: str) -> str:
    s = str(text or '').strip()
    if not s:
        return 'none'
    i = s.find('{')
    if i < 0:
        return 'none'
    try:
        obj, _ = json.JSONDecoder().raw_decode(s[i:])
        if isinstance(obj, (dict, list)):
            return 'complete'
    except Exception:  # noqa: BLE001
        pass
    return 'partial'

# 运行参数(P0-4 远程热修点): 服务器 /api/app/config 下发 timeouts/reject_retries
# → bridge 调 apply_config() 热改这里, 引擎各处一律读 RUN_CFG, 不再读上面的旧常量
RUN_CFG = {
    'chat': CHAT_TIMEOUT_S,
    'novel': NOVEL_TIMEOUT_S,
    'legal': LEGAL_TIMEOUT_S,
    'copywriter': COPYWRITER_TIMEOUT_S,
    'image': IMAGE_TIMEOUT_S,
    'video': VIDEO_TIMEOUT_S,
    'ref_image': 150,          # (2026-10-30 子步骤已删, 键保留兼容远程配置下发)
    'stall': REJECT_STALL_S,   # 伪成功停滞判定窗
    'poll_interval': POLL_INTERVAL_S,
    'reject_retries': 2,       # video 拒单换新会话重试次数
    'force_replies': 1,        # 软拒单时同会话回劝回语(你直接生成)的次数(2026-10-30 问题1/2)
    # 2026-11-11(模型降级反问悬置事故): 豆包会连环追问(参数确认→模型降级确认…),
    # 每个"新"问句自动回一次确认, 不同问句累计上限(0~6 远程可调); 同一问法原文不动
    # 走"反问悬置"停滞兜底, 不在这里循环。
    'confirm_replies': 3,
    # 2026-11-19(ren123 事故修复2): 自动回确认后的等待窗(秒)。确认已回、豆包组织
    # 生成期间问句原文会悬置 90s+ 不动, 老逻辑直接被"反问悬置"判死换会话重发
    # (ren123 有 4 个会话死在这一刀, 换新会话重发又触发同款循环 → 连环烧额度)。
    # 窗口期内只等新回复/产物/流式, 到期才判"确认未受理"换新会话; 远程可调 60~600s。
    'confirm_wait': 180,
    # 2026-10-30(用户拍板): 九宫格验证码最多 6 轮(首轮 + 5 轮刷新重发), 6 轮全败才判任务失败。
    # 每轮 = 刷新页面换新题 + 重发对话 + AI 逐图判定 + 拖拽提交; 可经远程配置热调(0~8)。
    'captcha_retries': 5,
    # 视频模型指引(2026-11-12, 模型降级反问事故的提示词侧根治): 代理后台远程下发的
    # 模型名(如 "Seedance 2.0 Mini"), 非空时追加进视频提示词直接点名可用模型,
    # 不给豆包"当前无法使用 XX 已自动改为 YY, 是否确认继续"这类降级反问的机会。
    # 客户端零硬编码 —— 模型线变了改后台配置即可, 无需发版。空 = 不追加(默认)。
    'prompt_model_hint': '',
}


def apply_config(cfg: dict) -> int:
    """应用远程运行参数(护栏: 只认数值且夹在安全区间, 防服务端手误打挂引擎)。"""
    n = 0
    timeouts = cfg.get('timeouts') if isinstance(cfg.get('timeouts'), dict) else {}
    for k in ('chat', 'novel', 'legal', 'copywriter', 'image', 'video',
              'ref_image', 'stall'):
        v = timeouts.get(k, cfg.get(k))
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            RUN_CFG[k] = int(max(20, min(float(v), 7200)))
            n += 1
    v = cfg.get('poll_interval')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['poll_interval'] = float(max(1.0, min(float(v), 30.0)))
        n += 1
    v = cfg.get('reject_retries')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['reject_retries'] = int(max(0, min(float(v), 5)))
        n += 1
    v = cfg.get('force_replies')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['force_replies'] = int(max(0, min(float(v), 3)))
        n += 1
    v = cfg.get('confirm_replies')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['confirm_replies'] = int(max(0, min(float(v), 6)))
        n += 1
    # 2026-11-19(ren123 事故): 确认后等待窗(秒), 远程可调 60~600
    v = cfg.get('confirm_wait', (timeouts or {}).get('confirm_wait'))
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['confirm_wait'] = int(max(60, min(float(v), 600)))
        n += 1
    v = cfg.get('captcha_retries')
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        RUN_CFG['captcha_retries'] = int(max(0, min(float(v), 8)))
        n += 1
    # 视频模型指引(2026-11-12): 字符串键, 键在场才处理(下发了就更新, 含空串=清除;
    # 服务端没配时键不在场 → 保留当前值, 与 nav_labels 的"空缺回退"语义一致)
    if 'prompt_model_hint' in cfg:
        v = str(cfg.get('prompt_model_hint') or '').strip()[:60]
        if v != RUN_CFG['prompt_model_hint']:
            RUN_CFG['prompt_model_hint'] = v
            n += 1
    return n

# 视频任务意图钉死(test10 doubao.php 十余次实战教训): 裸提示词会被豆包当聊天处理,
# 回一大段"成片脚本"文字而非调 Seedance 生成视频 → 永远等不到视频卡片。
# 2026-10-21 实测定案: 豆包 web 已对纯文字请求关闭文生视频(带不带「视频生成」技能 chip
# 都回"我目前不能直接生成视频文件"),唯一稳定入口是图生视频——带参考图 + 视频提示词
# → Seedance 受理(test10 当天 14:42 同账号带图实测成功)。故 video 任务自动拆两段:
# 先生成参考图(纯 image 链路) → 带图发视频请求。
# 2026-10-30(问题2, 对齐 test10): 视频消息 = 固定前缀 + 前端按 #doubao-video 同款
# 配置(画面比例/人声/字幕)拼好的提示词, 不再追加"随本条消息上传的图片是参考图…"——
# test10 cmdVideo 十几轮实战定稿里从无这句, 参考图靠附件本身表达。
VIDEO_PROMPT_PREFIX = '生成一个视频，只生成一个，提示词:'
# image 任务模板(test10 doubao.php cmdImage 现役模板, 2026-10-29 对齐): "帮我画一张图"
# 措辞实测能进图像技能; 不套模板的裸提示词会被意图路由到聊天("全都是对话模式"根因)。
# {sep} 智能分隔与 {ratio} 画面比例同 test10(缺省 1:1)。
IMAGE_PROMPT_TMPL = ('帮我画一张图（只需要生成一张图片，只出一张图片结果，'
                     '不要生成多张备选版本或多个画面比例版本），提示词:{prompt}{sep}画面比例 {ratio}。'
                     '严格遵循提示词，直接执行，不要进行任何修改和自动联想，不需要再咨询我确定，直接生成图片。')
# 图生图模板(2026-11-26): 带参考图的 image 任务在文生图模板基础上注入「参考发送的图片」,
# 提示词描述会被豆包当作对参考图的改动/效果要求而不是全新画面; 文生图模板原样不动。
IMAGE_I2I_TMPL = ('帮我画一张图（只需要生成一张图片，只出一张图片结果，'
                  '不要生成多张备选版本或多个画面比例版本），参考发送的图片，'
                  '提示词:{prompt}{sep}画面比例 {ratio}。'
                  '严格遵循提示词，直接执行，不要进行任何修改和自动联想，不需要再咨询我确定，直接生成图片。')
IMAGE_RATIOS = ('1:1', '16:9', '9:16', '4:3', '3:4', '21:9')
# ── 软拒单根治(2026-10-31 真机实验定案) ────────────────────────────
# composer 工具条有「图像生成 / 视频生成」技能芯片, 点击后输入区出现激活 pill、
# placeholder 变为"描述你想要的图片", 消息**直连 Seedream 生成管线**,
# 不再经过聊天意图路由 —— 软拒单的根源就是意图路由, 芯片模式等于把路由钉死。
# 真机实验定案(2026-10-31):
# - 图片: 芯片模式 22s 出图 0 拒单 → 图片 attempt0 用芯片
# - 视频: 芯片模式回"生成视频：…10s"受理后 24 分钟无产物且会话不入最近列表
#   (疑似走独立任务队列, web 端拿不到结果); 纯文本模式全链路 3 分钟出片已验证
#   → 视频 attempt0 仍走已验证的纯文本链路, 芯片只作第 2 轮拒单重试变体
# 每次拒单换新会话时按阶梯降级尝试(芯片→纯文本, 精简→全模板):
_ATTEMPT_PLAN = {
    'image': [('chip', 'bare'), ('chip', 'tmpl'), ('chat', 'tmpl')],
    'video': [('chat', 'composed'), ('chip', 'composed'), ('chat', 'bare')],
}


def _click_skill_chip(page, type_: str) -> bool:
    """点 composer 工具条技能芯片(图像生成/视频生成), 切到直连生成模式。

    真机实测(2026-10-31): 激活后输入区出现「图像生成 ×」pill 且 placeholder 变为
    "描述你想要的图片"。点击失败不致命 —— 回退纯文本模式(旧行为)。
    """
    name = '图像生成' if type_ == 'image' else '视频生成'
    try:
        # 2026-10-31(用户实测 1.0.61): 模糊 has_text 会撞上侧栏"XX视频生成"会话项
        # (点错地方, 激活态未确认) —— 改 get_by_text 精确匹配芯片自身文本
        chip = page.get_by_text(name, exact=True).last
        chip.click(timeout=3500)
        page.wait_for_timeout(900)
        act = page.evaluate("""(name) => {
            const cands = document.querySelectorAll(
                '[class*="chat_input"] span, [class*="composer"] span, [class*="input"] span');
            for (const el of cands) {
                const t = (el.innerText || '').trim();
                if (t === name) return true;
            }
            return false;
        }""", name)
        if not act:
            # 未确认激活: 在输入工具条范围内再补点一次(按容器收窄, 防侧栏误点)
            try:
                chip2 = page.locator(
                    '[class*="chat_input"] button, [class*="chat_input"] span,'
                    ' [class*="composer"] button, [class*="composer"] span'
                ).filter(has_text=name).last
                chip2.click(timeout=2500)
                page.wait_for_timeout(900)
                act = page.evaluate("""(name) => {
                    const cands = document.querySelectorAll(
                        '[class*="chat_input"] span, [class*="composer"] span, [class*="input"] span');
                    for (const el of cands) {
                        const t = (el.innerText || '').trim();
                        if (t === name) return true;
                    }
                    return false;
                }""", name)
            except Exception:  # noqa: BLE001
                pass
        log_fn('技能芯片「%s」已点击%s' % (name, '(已激活)' if act else '(激活态未确认, 继续)'))
        return True
    except Exception as e:  # noqa: BLE001 芯片点不到就按旧纯文本模式走
        log_fn('技能芯片「%s」点击失败(按纯文本模式继续): %s' % (name, str(e)[:80]))
        return False


def _model_hint_suffix() -> str:
    """远程 prompt_model_hint → 追加进视频提示词的模型指引句(空 = 不追加)。

    2026-11-12(模型降级反问事故): 豆包服务端可能把请求降级到别的模型并反问确认;
    反问已有确认环兜底(runner 确认逻辑), 这里是提示词侧根治 —— 出手前直接点名
    模型, 大幅减少触发"无法使用 XX 已自动改为 YY, 是否确认继续"的概率。
    """
    hint = (RUN_CFG.get('prompt_model_hint') or '').strip()
    if not hint:
        return ''
    return '请直接使用%s生成，不要更换其他模型。' % hint


def renumber_at_images(prompt: str, keep: list) -> str:
    """按"实际保留下来的参考图顺序"重排提示词里的 @图片N。

    背景(2026-12-02): 参考图会**静默丢** —— 豆包链路是"文件不存在就跳过"(test10 口径),
    画布逐镜是"直链下载失败就丢图"。丢一张, 提示词里的 @图片N 就整体错位: 模型拿着
    @图片2 去指第 3 张图, 等于没说。所以丢图后必须把编号重排。

    keep = 保留下来的原编号(1-based, 升序, 对应 @图片1/@图片2/...)。
      · 在 keep 里的 → 改成它的新序号(1,2,3... 按实际挂上的顺序)
      · 不在 keep 里的 → 那张图根本没发出去, 引用直接删掉(不能让模型去猜)
      · keep=[] (一张都没发出去) → 所有 @图片N 引用都删掉, 别留幽灵引用
    尾帧(last_frame)不参与编号, 调用方传 0 或不传即可。
    """
    if not prompt or keep is None:
        return prompt
    pos = {n: i + 1 for i, n in enumerate(keep)}

    def _repl(m):
        n = int(m.group(1))
        sp = m.group(2) or ''
        if n in pos:
            return '@图片' + str(pos[n]) + sp
        return ''      # 那张图根本没发出去 → 引用连同后面的空格一起去掉
    return re.sub(r'@图片(\d+)(?![0-9])( ?)', _repl, prompt)


def _build_prompt(type_: str, prompt: str, ratio: str, variant: str, i2i: bool = False) -> str:
    """按 variant 拼 prompts: bare=极简(芯片模式专用, 无元语言噪声);
    tmpl/composed=test10 全模板(纯文本聊天路由用)。i2i=image 任务带参考图时注入
    「参考发送的图片」(图生图), 文生图链路完全不受影响。"""
    ratio_ok = ratio if ratio in IMAGE_RATIOS else ('1:1' if type_ == 'image' else '16:9')
    if type_ == 'video':
        hint = _model_hint_suffix()
        if variant == 'bare':
            sep = ' ' if re.search(r'[。.!?！？,，;；]$', (prompt or '').rstrip()) else '。'
            return VIDEO_PROMPT_PREFIX + prompt + sep + '画面比例 %s。' % ratio_ok + hint
        return VIDEO_PROMPT_PREFIX + prompt + hint
    if type_ == 'image':
        if variant == 'bare':
            sep = ' ' if re.search(r'[。.!?！？,，;；]$', (prompt or '').rstrip()) else '。'
            return prompt + sep + '画面比例 %s。' % ratio_ok
        if i2i:
            return IMAGE_I2I_TMPL.format(prompt=prompt, sep=_sep_of(prompt), ratio=ratio_ok)
        return IMAGE_PROMPT_TMPL.format(prompt=prompt, sep=_sep_of(prompt), ratio=ratio_ok)
    return prompt
# 豆包反问确认(test10 _looksLikeAsk 口径, 2026-10-29 对齐): 必须带反问语气(问号或强反问词),
# 单向陈述("我将按你…生成视频")不算, test10 id=45/47 教训。
# 2026-11-11(模型降级反问悬置事故): 豆包会连环追问, 第二问实测为
# "…已自动改为可用模型 Seedance 2.0 Mini…是否确认继续生成？"(103字),
# 老正则只有"是否继续"收不齐"是否确认继续/确认继续"变体 → 没回 → 挂满 3600s 总超时。
# 2026-11-19(ren123 事故修复): 剔除"可以开始/开始生成/开始吧/请稍等/即将为你"这类
# 【受理陈述词】—— 它们是豆包受理/进行时的表述而非反问, 长剧本台词里出现即误触发
# 自动确认(白烧 confirm_replies 轮次, 还把回显文本当问句回了"确认…")。真反问都带
# 问号或"请确认/是否/需要确认"类强反问词, 这组足够覆盖。
# 2026-11-19(客户实测: "确认后我再开始生成视频。"没回): "确认后我"只收无标点连排,
# 豆包实际文案"确认后，我再开始生成视频。"(带逗号)/"确认后再开始生成视频。"(无"我")/
# "我将在您确认后开始生成视频。"(语序颠倒)三族全漏 → 改收"确认后[标点](再|我|开始|就…)"
# 家族(等确认语义天然安全, 长度闸+排除受理陈述不变)。
_ASK_CORE = (
    r'请确认|请回复|是否继续|是否确认|确认继续|您是否|是否需要|需要确认|如无|如需|如要'
    r'|确认后[，,、；;\s]*(再|我|开始|就|即|生成|继续|将|会)'
    r'|确认之后[，,、；;\s]*(再|我|开始|就|即|生成|将|会)'
    r'|确认即可|请告诉我')
CONFIRM_ASK_RE = re.compile(r'回复.{0,6}确定|' + _ASK_CORE)
# 视频反问的自动确认文案(test10 2026-10-09 定稿): 顺带叮嘱生成好后主动发送,
# 与"我会主动发送给你"的受理链路配套 —— 只回"确定"实测拿不到后续推送。
VIDEO_CONFIRM_TEXT = '确认，视频生成好后，请主动发送给我。'
# 额度耗尽(2026-11-19 ren123 事故根治): 旧正则收"已用完|不够用|达上限|额度已|次数已"
# 等宽泛词, 用户长剧本台词/回显里出现"已用完"字样就会误判额度 → 终态炸单 + 连环
# 换会话烧光 7 天免费额度(ren123 6 个会话实锤)。现只收豆包额度弹窗/回复的实测精确
# 句芯("近 7 天免费额度已用完，预计 11 月 26 日 09:38 恢复。开通订阅畅享更多额度。"
# 及其同族表述)→ 终态快速失败, 不浪费重试。配合"产物优先"与回显识别双保险。
QUOTA_FULL_RE = re.compile(
    r'近\s*7\s*天免费额度已用完|免费额度已用完|生成额度已用完|额度已用完'
    r'|今日(生成|使用|免费)?额度已?用完|今日视频生成免费额度已用完'
    r'|开通订阅畅享更多额度')
# 内容违规被拒(test10 rejected 规则)→ 终态, 重试无意义
VIOLATION_RE = re.compile(
    r'生成内容中疑似包含侵权|生成内容涉嫌违规|内容.{0,8}违规.{0,8}无法生成'
    r'|内容.{0,8}侵权.{0,8}无法生成|无法返回该内容.{0,12}换个主题|该内容.{0,8}不符合'
    r'|违反.{0,8}社区规范|内容审核未通过')
# 代码产物(test10 _looksLikeCodeArtifact): 豆包误进 AI 编程模式回"已生成代码"而非视频
# → 与拒单同款换新会话重试
CODE_ARTIFACT_RE = re.compile(
    r'已生成(代码|网页|应用|程序|页面)|(代码|网页|应用|程序)已生成|生成了?.{0,3}(代码|网页|应用|程序)')
# 素材授权免责声明(test10 id=86): 豆包回"均已获充分授权…"并渲染「确认生成」按钮,
# 必须点页面按钮(回文字无效)——_click_confirm_generate 每轮都会点, 这里只做识别+日志+受理闩锁
DISCLAIMER_RE = re.compile(
    r'均已获充分授权|无侵权违法风险|豆包使用规范|相关责任需由你自行承担')
# 视频生成参数确认卡(2026-11-19 任务#42 客户实锤): 豆包列出
# "视频生成参数确认 模型： Seedance 2.0 Mini 时长： 15 秒 比例： 9:16 竖屏 人物：…"
# 参数清单等确认, 回文字实测无效(豆包撤卡后 lastText 变空挂起, 或转软拒单) ——
# 必须点卡片上的确认按钮。命中后豁免反问长度闸(参数清单可超 400 字)。
PARAM_CONFIRM_RE = re.compile(r'生成参数确认')
# 豆包受理/生成中文案(test10 generating + wait_push 字典, 2026-10-29 补 wait_push):
# "生成好后我会主动发送给你"这类受理文案必须算"生成中", 否则停滞兜底(90s)会误杀真受理任务
# 2026-10-31 补「生成视频：」—— 技能芯片模式的受理回执前缀("生成视频：…10s，Seedance"),
# 该文案不含任何旧关键词, 不加的话芯片模式视频会被停滞兜底误杀
VIDEO_GENERATING_RE = re.compile(
    r'正在生成|生成中|排队中|渲染中|已开始生成|任务已(创建|启动|提交)|好的.{0,6}开始生成'
    r'|我会主动发送给你|生成好后.{0,10}发(给|送)|完成后.{0,10}发(给|送)'
    r'|视频生成.{0,10}后.{0,8}主动|完成后.{0,10}通知你|已受理|视频生成任务已(启动|提交|创建)'
    # 2026-10-31 真机实测: 纯文本视频的受理确认句("明白, 后续我会直接按已设定的内容
    # 执行, 不再追问或确认。")不含任何旧关键词, 60s 停滞兜底会把还在生成的任务误杀
    r'|后续我会直接|不再追问或确认|按已设定的内容')
# 拒单/停滞的重试次数与判定窗已迁移到 RUN_CFG(支持远程热修), 此处不再设常量。

def _md5_of(path: str) -> str:
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


# 智能体类型 → 中文名(runner 归一 chat 的三类对话型智能体共用)
_AGENT_KIND_CN = {'novel': '小说', 'legal': '法律', 'copywriter': '文案'}


def _write_agent_artifact(task: dict, orig_type: str, result: dict) -> str:
    """novel/legal 对话全文 → Markdown 产物文件(2026-11-16 小说/法务智能体)。

    落 downloads/novel|legal/(dest_dir 已在 run() 入口注入 params), 文件头带元信息
    (标题/功能模式/生成时间/提示词摘要), 正文为豆包回复全文(多轮续采已拼接)。
    返回落盘路径; 文本为空返回 ''(上层按落盘失败记日志, 文本结果不受影响)。
    """
    text = str(result.get('text') or result.get('lastText') or '').strip()
    if not text:
        return ''
    try:
        params = json.loads(task.get('params') or '{}') or {}
    except Exception:  # noqa: BLE001 params 损坏按空参数
        params = {}
    dest_dir = str(params.get('dest_dir') or '').strip() or os.path.join(
        paths.downloads_dir(), orig_type)
    os.makedirs(dest_dir, exist_ok=True)
    mode = str(params.get('mode') or '').strip()
    title = str(params.get('title') or '').strip() or '未命名'
    safe = re.sub(r'[\\/:*?"<>|\r\n]+', '_', title)[:40] or '未命名'
    kind = _AGENT_KIND_CN.get(orig_type, orig_type)
    path = os.path.join(dest_dir, 't%s_%s_%s_%d.md'
                        % (task['id'], orig_type, safe, int(time.time())))
    head = ['# %s%s · %s智能体' % (title, ('（%s）' % mode) if mode else '', kind),
            '',
            '- 生成时间: %s' % time.strftime('%Y-%m-%d %H:%M:%S'),
            '- 提示词: %s' % re.sub(r'\s+', ' ', task.get('prompt') or '')[:200],
            '',
            '---',
            '']
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(head) + text + '\n')
    return path


def _looks_like_ask(text: str) -> bool:
    """test10 _looksLikeAsk 同款反问守卫: 含问号, 或带强反问词(请确认/请回复/是否…等)。

    2026-11-19(ren123 事故): 剔除与 CONFIRM_ASK_RE 同步的宽泛受理词(可以开始/开始
    生成/请稍等/即将为你…) —— 这些是受理陈述不是反问, 长台词/长文里出现即误判。
    2026-11-19(ren123 事故, 长度闸): 超过 ASK_MAX_LEN 的文本一律不按反问处理 ——
    真反问实测 ≤150 字, 超长文本里的问号是台词/正文内容; 同时堵住"超长文本带反问词"
    触发确认环/反问悬置判死两条误杀路径。
    2026-11-19(客户实测"确认后我再开始生成视频。"没回): 强反问词表与 _ASK_CORE 共用
    一份源(防两处漂移), "确认后[标点](再|我|开始|…)"家族同步覆盖标点/语序变体。
    """
    t = text or ''
    if len(t) > ASK_MAX_LEN:
        return False
    if re.search(r'[?？]', t):
        return True
    return bool(re.search(_ASK_CORE, t))


# 反问类文本的长度上限(2026-11-19 ren123 事故): 真反问实测 ≤150 字("是否确认继续生成？"
# 103 字), 超长文本里的问号/反问词多半是台词/正文内容 —— 一律不再按反问处理
# (不自动回确认、不按"反问悬置"判死), 交产物/停滞/总超时兜底。
ASK_MAX_LEN = 400


def _norm_ws(s: str) -> str:
    """归一化去全部空白(回显指纹比对用 —— 豆包渲染会改换行/空格, 不能按原文比)。"""
    return re.sub(r'\s+', '', s or '')


def _is_prompt_echo(text: str, prompt: str) -> bool:
    """回显识别(2026-11-19 ren123 事故修复1, 参考竞品 JingpinAI"产物优先+回显豁免"思路):
    collector 的 lastText 选择器会把"用户消息气泡"(我们自己发出的提示词)当成豆包回复
    —— ren123 的 748 字视频剧本被当成豆包文本后, 剧本台词"碎了？"触发"反问悬置"、
    台词词句命中拒单/额度宽泛词, 引擎连环换新会话重发, 一单烧光账号 7 天免费额度。

    判法: 提示词归一化(去空白)后 ≥80 字才可靠 ——
    - 全文包含 → 回显;
    - 长提示词(≥200 字)放宽为首/尾 100 字双窗口命中(豆包回复里引用全剧本的场景
      同样危险, 引用态下做文本判定一样会误判);
    - 短提示词(确认文案/短指令)指纹太短不判 —— 真回复常含重合字, 宁可漏判不误判。
    """
    p = _norm_ws(prompt)
    if len(p) < 80:
        return False
    t = _norm_ws(text)
    if not t:
        return False
    if p in t:
        return True
    return len(p) >= 200 and p[:100] in t and p[-100:] in t


def _sep_of(prompt: str) -> str:
    """test10 同款智能分隔: 提示词末尾已有标点就不再叠"。"(test10 cmdImage/cmdVideo)。"""
    return ' ' if re.search(r'[。.!?！？,，;；]$', (prompt or '').rstrip()) else '。'


def _fallback_log(msg):
    print('[runner] %s' % msg, flush=True)


log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认, 防 set_log(None) 把引擎日志打没。

    2026-12-07: 各引擎子模块(ai_h3 / ai_image / ai_music / ai_dh / ai_xcdh)自己也有一份
    模块级 log_fn, 以前**没人给它们注入** → 它们的日志只 print 到 stdout,
    打包版没有控制台, 结果 client.log 里一行都没有(用户报障等于没日志)。
    这里统一下发, 引擎日志与队列日志一起进 client.log。
    """
    global log_fn
    log_fn = fn or _fallback_log
    for _m in (ai_rb_mod, ai_h3_mod, ai_image_mod, ai_music_mod, ai_dh_mod, ai_xcdh_mod, ai_agnes_mod,
               db_guest_mod):
        try:
            _m.set_log(log_fn)
        except Exception:  # noqa: BLE001 日志注入失败绝不影响任务
            pass


class Runner:
    """executor 注入 QueueManager: runner.run(task, on_progress) -> result dict。"""

    def __init__(self, manager, report_fn=None, log_fn_=None, api=None, save_params=None,
                 captcha_gate_fn=None):
        self.manager = manager               # engine.manager.AccountManager
        self.report_fn = report_fn           # fn(generated_delta, failed_delta) 统计上报
        self._api = api                      # app.api_client.ApiClient(AI绘图走服务器接口)
        self._save_params = save_params      # fn(task_id, patch) 中间态落库(断点续查)
        # 2026-12-20: 人机校验改人工处理 —— bridge 注入 fn(account_key, account_name)
        # → captcha_gate.CaptchaGate; 没注入(老 UI/异常)则校验直接判失败, 绝不自作主张
        self._captcha_gate_fn = captcha_gate_fn
        if log_fn_:
            set_log(log_fn_)

    def _wm_local_repair(self, wm_path: str, dest_dir: str, base_name: str,
                         on_log=None) -> dict:
        """本地两级去水印(EXE 本机 cv2+ffmpeg, 不传服务器不吃服务端 CPU)。
        成功返回 {file, mode}; 任何失败返回 None 不反噬主产物, 调用方转服务端兜底。"""
        log = on_log or log_fn
        if not (wm_path and os.path.isfile(wm_path)):
            return None
        try:
            dest = os.path.join(dest_dir, '%s_nowm_loc.mp4' % base_name)
            if os.path.isfile(dest):
                try:
                    os.remove(dest)
                except OSError:
                    pass
            log('水印版判定成立, 本机两级去水印(模板匹配+delogo→裁边放大)…')
            r = wm_repair_mod.repair(wm_path, dest, api=self._api, log=log)
            if r.get('ok') and os.path.isfile(dest) and os.path.getsize(dest) >= 10000:
                if _md5_of(dest) == _md5_of(wm_path):
                    log('本机去水印异常: 输出与水印原件 md5 相同(未处理)')
                    try:
                        os.remove(dest)
                    except OSError:
                        pass
                    return None
                log('本机去水印成功: %s (方案 %s, 水印区 %s)'
                    % (os.path.basename(dest), r.get('mode'), r.get('regions')))
                return {'file': dest, 'mode': r.get('mode') or 'local_delogo'}
            log('本机去水印未成功(%s), 转服务端兜底…' % (r.get('err') or '未知'))
            return None
        except Exception as e:  # noqa: BLE001 兜底链路绝不反噬主产物
            log('本机去水印异常(%s), 转服务端兜底…' % e)
            return None

    def _wm_server_repair(self, wm_path: str, dest_dir: str, base_name: str,
                          on_log=None) -> str:
        """豆包水印去除兜底(2026-11-25): 判定水印版后把成片传服务端
        cv2 模板匹配+ffmpeg delogo 修复(JingpinAI/AIVM 同款思路), 成功返回修复件路径。
        任何失败(网络/未定位到水印/次数超限)都只落日志返回 '', 不影响水印版原产物。"""
        log = on_log or log_fn
        if not (wm_path and os.path.isfile(wm_path) and self._api):
            return ''
        try:
            dest = os.path.join(dest_dir, '%s_nowm_srv.mp4' % base_name)
            if os.path.isfile(dest):
                try:
                    os.remove(dest)
                except OSError:
                    pass
            log('水印版判定成立, 启动服务端去水印兜底(上传 %s)…'
                % os.path.basename(wm_path))
            r = self._api.wm_remove(wm_path, dest)
            if not os.path.isfile(dest) or os.path.getsize(dest) < 10000:
                log('服务端去水印兜底失败: 成片未落盘')
                return ''
            if _md5_of(dest) == _md5_of(wm_path):
                log('服务端去水印兜底失败: 成片与水印版 md5 相同(未处理)')
                try:
                    os.remove(dest)
                except OSError:
                    pass
                return ''
            log('服务端去水印兜底成功: %s (方案 %s, 水印区 %s)'
                % (os.path.basename(dest),
                   {1: 'delogo', 2: '裁边放大'}.get(r.get('level'), '未知'),
                   r.get('regions')))
            return dest
        except Exception as e:  # noqa: BLE001 兜底链路绝不反噬主产物
            log('服务端去水印兜底失败: %s' % e)
            return ''

    # ── 入口(队列工作线程) ──
    def run(self, task: dict, on_progress) -> dict:
        orig_type = task['type']
        type_ = orig_type
        # 2026-11-02: AI绘图/AI数字人走服务器中转接口, 不占豆包账号不碰浏览器, 独立链路
        if type_ == 'ai_image':
            return self._run_ai_image(task, on_progress)
        if type_ == 'ai_dh':
            return self._run_ai_dh(task, on_progress)
        if type_ == 'ai_music':
            return self._run_ai_music(task, on_progress)
        # 2026-11-23: 云端Minimax-H3同服务器中转链路(15 秒成片, 不占豆包账号)
        if type_ == 'ai_h3':
            return self._run_ai_h3(task, on_progress)
        # 2026-11-27: 云端Seedance 2.0 fast 同 H3 中转链路(5/10/15 秒可选, 不占豆包账号)
        if type_ == 'ai_h3s':
            return self._run_ai_h3s(task, on_progress)
        # 2026-11-30: 云端Seedance 2.5 同 H3 中转链路(4~30 秒可选, 按秒计费, 不占豆包账号)
        if type_ == 'ai_h3s25':
            return self._run_ai_h3s25(task, on_progress)
        # 2026-12-20: 云端Seedance 2.6 / HappyWan / PixVerse V7 同 H3 中转链路(按秒计费)
        if type_ == 'ai_h3s26':
            return self._run_ai_lj(task, on_progress, ai_h3s26_mod)
        if type_ == 'ai_happywan':
            return self._run_ai_lj(task, on_progress, ai_happywan_mod)
        if type_ == 'ai_pixverse':
            return self._run_ai_lj(task, on_progress, ai_pixverse_mod)
        # 2026-12-13: RB工作流(RunningHub 国内/国际) —— 客户自带账号, 本机登录后回传服务器
        if type_ == 'ai_rb':
            return self._run_ai_rb(task, on_progress)
        # 2026-12-06: 无限量视频/图片专区(中转通道; 账号密码在 test11, 滑块自动破解)
        if type_ == 'ai_xcdh':
            return self._run_ai_xcdh(task, on_progress)
        if type_ == 'ai_xcdh_img':
            return self._run_ai_xcdh_img(task, on_progress)
        # 2026-12-08: 视频专区-排队多(中转通道; API Key 只在 test11)
        if type_ == 'ai_agnes':
            return self._run_ai_agnes(task, on_progress)
        # 2026-12-10(视频专区-豆包): 双通道
        #   guest  = 豆包匿名通道(直连豆包画布接口, 不占账号)
        #   account= 豆包账号通道(归一成 video 类型, 复用账号线程 + CDP 采集 +
        #            拒单重试环 + 验证码重发环 + 终局收割的完整链路)
        # ⚠ 2026-12-11 实测: 豆包已关闭未登录访客的画布能力 ——
        #   doc/create   → 710012000 用户不合法
        #   canvas/exec  → 710012002 系统错误
        #   豆包前端自己的 creativityApiService.CanvasExec → 同样被拒
        #   访客在网页发消息 → 40 秒静默无反应
        #   15 小时后仍失败(不是限流窗口)
        # 结论: 服务端拒绝, 不是客户端能绕的。访客代码保留(等豆包恢复可切回)。
        if type_ == 'ai_db_guest':
            try:
                _dbg_params = json.loads(task.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001 params 损坏按账号模式
                _dbg_params = {}
            if str(_dbg_params.get('dbg_mode') or 'account') == 'guest':
                return self._run_ai_db_guest(task, on_progress)
            log_fn('任务 #%s 走豆包账号通道(video 链路)' % task['id'])
            type_ = 'video'
        # 2026-12-10: 视频专区-豆包(豆包游客通道, 直连豆包, 不占豆包账号)
        if type_ == 'ai_db_guest':
            return self._run_ai_db_guest(task, on_progress)
        # 2026-11-16(小说/法务智能体): 两种智能体本质都是"结构化提示词 + 豆包对话采集",
        # 与 chat 完全同链路(同护栏: 验证码自动过/确认自动回/流式稳定判完), 入口只做
        # 两件事: ①params 注入 dest_dir(downloads/novel|legal)与 agent_continue
        # (长文自动续采轮数) ②归一 type_='chat' 走现役 chat 采集 —— 不重写任何采集逻辑。
        if type_ in ('novel', 'legal', 'copywriter'):
            try:
                _agent_params = json.loads(task.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001 params 损坏按空参数
                _agent_params = {}
            if not _agent_params.get('dest_dir'):
                _agent_params['dest_dir'] = os.path.join(paths.downloads_dir(), type_)
            task['params'] = json.dumps(_agent_params, ensure_ascii=False)
            type_ = 'chat'
        account_key = task['account_key']
        prompt = (task.get('prompt') or '').strip()
        if not prompt:
            raise RuntimeError('提示词为空')
        # 2026-12-07(无限量视频专区): 「AI提示词优化」「AI提示词润色」走豆包对话 ——
        # 原稿 + H3 六段式写法规则(官方 h3-prompt-writing skill)拼成指令发给豆包,
        # 采集回来的正文直接填回提示词框。
        # 与上面几个智能体同链路(归一 chat, 复用同一套验证码/确认/流式判完护栏)。
        # ⚠️ 必须放在 prompt 取值之后 —— 这里的 prompt 要拿原稿去拼指令。
        # 2026-12-15: RB国内版任务 · 智能导演(看图写六段式)
        #   参考图随 params.ref_images 一起挂成豆包消息附件 → 豆包真的"看得到图";
        #   走 chat 通道(普通豆包对话), 不占视频生成链路。
        if type_ == 'ai_rb_director':
            try:
                _dir_params = json.loads(task.get('params') or '{}') or {}
            except ValueError:
                _dir_params = {}
            prompt = ai_xcdh_mod.build_director_prompt(
                prompt, int(_dir_params.get('seconds') or 15),
                str(_dir_params.get('preset_label') or ''),
                _dir_params.get('mats') or None,
                str(_dir_params.get('shot_prompt') or ''),
                str(_dir_params.get('canvas_assets') or ''))
            task['params'] = json.dumps(_dir_params, ensure_ascii=False)
            type_ = 'chat'
        if type_ in ('ai_xcdh_opt', 'ai_xcdh_polish'):
            try:
                _opt_params = json.loads(task.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001 params 损坏按无档位
                _opt_params = {}
            _opt_mode = ('polish' if type_ == 'ai_xcdh_polish'
                         else str(_opt_params.get('mode') or 'opt'))
            prompt = ai_xcdh_mod.build_opt_prompt(
                prompt, int(_opt_params.get('seconds') or 15),
                str(_opt_params.get('preset_label') or ''),
                _opt_mode, _opt_params.get('mats') or None,
                str(_opt_params.get('style') or ''),
                str(_opt_params.get('ref_style') or ''))
            _opt_params['dest_dir'] = os.path.join(paths.downloads_dir(), 'ai_xcdh_opt')
            task['params'] = json.dumps(_opt_params, ensure_ascii=False)
            type_ = 'chat'
        rec = doubao_auth.load_account(account_key)
        _t0 = time.time()
        try:
            _params0 = json.loads(task.get('params') or '{}') or {}
        except Exception:  # noqa: BLE001 params 损坏按无参考图
            _params0 = {}
        _nref = len(_params0.get('ref_images') or []) + (1 if _params0.get('last_frame') else 0)
        if not _nref and _params0.get('ref_image'):
            _nref = 1
        # 清晰度档位(2026-11-24 对标竞品 2K/4K): 高档位时把分辨率意图写进提示词
        # (豆包 Seedance 对"分辨率 4K"类文字参数部分识别, 识别不到由队列完成后的
        # 本地超分兜底, 见 queue_manager._upscale_video_result)
        if type_ == 'video':
            _res = str(_params0.get('resolution') or '').strip().lower()
            if _res in ('1080p', '2k', '4k'):
                _sep = ' ' if re.search(r'[。.!?！？,，;；]$', prompt) else '。'
                prompt += '%s分辨率 %s。' % (_sep, {'2k': '2K', '4k': '4K'}.get(_res, '1080P'))
        log_fn('任务 #%s 开始: type=%s account=%s(%s) prompt=%d字 参考图=%d 参数=%s'
               % (task['id'], type_, account_key, rec.get('name') or '',
                  len(prompt), _nref,
                  str(task.get('params') or '')[:200] or '{}'))
        on_progress('打开豆包账号 %s' % (rec.get('name') or account_key))
        # 整条生成链路投递到账号属主线程; 崩溃/登录墙等异常原样抛回队列线程
        # 全链路采集(2026-11-12): 账号属主线程也锚定任务上下文(与队列线程各锚一次),
        # 引擎日志经 bridge 的 tee 包装自动入链; finally 解锚防属主线程串链
        def _worker_job(w):
            chain.begin(task['id'])
            # 真人照处理(素绘)把参考图转成临时 PNG, 挂图用完即弃, 任务结束统一清掉
            sketch_dir = tempfile.mkdtemp(prefix='t15_sketch_')
            try:
                return self._run_on_worker(w, task, type_, prompt, rec, on_progress,
                                           sketch_dir=sketch_dir)
            finally:
                chain.end()
                shutil.rmtree(sketch_dir, ignore_errors=True)
        try:
            result = self.manager.dispatch(account_key, _worker_job)
        except Exception as e:
            # 失败同样计入统计(首轮 E2E 实测: 异常路径漏报导致 generated/failed 与终态不一致)
            # 2026-10-29: 这里补一条摘要(全堆栈由队列层落盘), 日志两处都能对上号
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        result['conv_id'] = result.get('conv_id', '')
        # 2026-11-16(小说/法务智能体): 成功的对话全文自动落 .md 产物文件(下载目录/
        # novel|legal/)。落盘失败不影响文本结果 —— UI 仍可查看/复制全文。
        if orig_type in ('novel', 'legal', 'copywriter') and result.get('ok'):
            _md, _md_err = None, ''
            try:
                _md = _write_agent_artifact(task, orig_type, result)
            except Exception as e:  # noqa: BLE001
                _md_err = '%s: %s' % (e.__class__.__name__, str(e)[:160])
            if _md:
                result['files'] = [str(_md)]
                result['type'] = orig_type      # 结果 type 对齐任务类型(UI 产物按钮按 type 判断)
                log_fn('任务 #%s %s产物已落盘: %s (%s)'
                       % (task['id'], _AGENT_KIND_CN.get(orig_type, orig_type),
                          _md, _human_size(_md)))
            else:
                log_fn('任务 #%s 产物落盘失败(文本结果不受影响): %s'
                       % (task['id'], _md_err or '豆包回复文本为空'))
        # 2026-10-31(日志增强): 任务终局摘要块 —— 一段日志看全"这单到底产出了什么",
        # 报障时直接把这一段发回来即可, 不用再从头翻
        try:
            _files = []
            for _fp in (result.get('files') or []):
                _files.append('无水印:%s(%s)' % (os.path.basename(str(_fp)),
                             _human_size(_fp)))
            for _fp in (result.get('files_wm') or []):
                _files.append('水印:%s(%s)' % (os.path.basename(str(_fp)),
                              _human_size(_fp)))
            log_fn('════ 任务 #%s 终局 ════\n'
                   '  结果: %s | 类型=%s | 总耗时=%.1fs | 会话=%s\n'
                   '  产物: %s\n'
                   '  标记: watermarked=%s nowm_err=%s 参考文本=%d字\n'
                   '  提示词: %s'
                   % (task['id'],
                      '成功' if result.get('ok') else '失败', orig_type,
                      time.time() - _t0, result.get('conv_id') or '-',
                      ' ; '.join(_files) if _files else '(无文件)',
                      result.get('watermarked', '-'),
                      (str(result.get('nowm_err') or '')[:90]) or '-',
                      len(result.get('text') or result.get('lastText') or ''),
                      (prompt[:100] + ('…' if len(prompt) > 100 else ''))))
        except Exception as e:  # noqa: BLE001 摘要失败绝不影响任务本身
            log_fn('任务 #%s 摘要日志异常(忽略): %s' % (task['id'], e))
        log_fn('任务 #%s 完成: ok=%s files=%d text=%d字 conv=%s 总耗时=%.1fs'
               % (task['id'], result.get('ok'), len(result.get('files') or []),
                  len(result.get('text') or ''), result.get('conv_id') or '-',
                  time.time() - _t0))
        if self.report_fn:
            try:
                self.report_fn(1 if result.get('ok') else 0, 0 if result.get('ok') else 1)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── AI 绘图(2026-11-02, 服务器中转链路, 不碰浏览器) ──
    def _run_ai_image(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        log_fn('任务 #%s 开始: type=ai_image prompt=%d字 (AI绘图 · 服务器中转, 不占豆包账号)'
               % (task['id'], len(prompt)))
        try:
            result = ai_image_mod.run(task, self._api, on_progress)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=ai_image | 总耗时=%.1fs | 模式=%s\n'
               '  产物: 本机%s(%s)\n'
               '  出图URL: %s\n'
               '  提示词: %s'
               % (task['id'], time.time() - _t0, result.get('mode') or '-',
                  result.get('files') and result['files'][0] or '-',
                  _human_size(result.get('files') and result['files'][0] or ''),
                  (result.get('images') or ['-'])[0][:160],
                  (prompt[:100] + ('…' if len(prompt) > 100 else ''))))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── AI 数字人(2026-11-02, 服务器中转链路, 不碰浏览器, mode=std) ──
    def _run_ai_dh(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        log_fn('任务 #%s 开始: type=ai_dh prompt=%d字 (AI数字人 · 服务器中转, 不占豆包账号)'
               % (task['id'], len(prompt)))
        try:
            result = ai_dh_mod.run(task, self._api, on_progress)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=ai_dh | 总耗时=%.1fs | 模式=%s\n'
               '  产物: 本机%s(%s)\n'
               '  视频URL: %s\n'
               '  动作描述: %s'
               % (task['id'], time.time() - _t0, result.get('mode') or '-',
                  result.get('files') and result['files'][0] or '-',
                  _human_size(result.get('files') and result['files'][0] or ''),
                  (result.get('videos') or ['-'])[0][:160],
                  (prompt[:100] + ('…' if len(prompt) > 100 else '')) or '(无)'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── AI 音乐(2026-11-03, 服务器中转链路, 不碰浏览器, 纯文本提交) ──
    def _run_ai_music(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        log_fn('任务 #%s 开始: type=ai_music prompt=%d字 (AI音乐 · 服务器中转, 不占豆包账号)'
               % (task['id'], len(prompt)))
        try:
            result = ai_music_mod.run(task, self._api, on_progress,
                                      save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=ai_music | 总耗时=%.1fs | 模式=%s\n'
               '  产物: %s\n'
               '  音频URL: %s\n'
               '  风格/歌词: %s'
               % (task['id'], time.time() - _t0, result.get('mode') or '-',
                  ' ; '.join('%s(%s)' % (os.path.basename(str(fp)), _human_size(str(fp)))
                             for fp in (result.get('files') or [])) or '(无文件)',
                  ' | '.join((u or '')[:120] for u in (result.get('videos') or [])) or '-',
                  (prompt[:100] + ('…' if len(prompt) > 100 else '')) or '(仅歌词)'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 云端Minimax-H3(2026-11-23, 服务器中转链路, 不碰浏览器, 15 秒成片) ──
    def _run_ai_h3(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '云端Minimax-H3'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 服务器中转, 不占豆包账号)'
               % (task['id'], task.get('type') or 'ai_h3', len(prompt), _label))
        try:
            result = ai_h3_mod.run(task, self._api, on_progress,
                                   save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs | 比例=%s\n'
               '  产物: 本机%s(%s)\n'
               '  视频URL: %s\n'
               '  提示词: %s'
               % (task['id'], _label, time.time() - _t0, result.get('ratio') or '-',
                  result.get('files') and result['files'][0] or '-',
                  _human_size(result.get('files') and result['files'][0] or ''),
                  (result.get('videos') or ['-'])[0][:160],
                  (prompt[:100] + ('…' if len(prompt) > 100 else ''))))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── RB工作流(2026-12-13): RunningHub 快速创作 SKU(免积分通道) ──
    def _run_ai_rb(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = 'RB工作流'
        # 2026-12-14: params.rb_free=1 → 走「vip通道」编排器
        #   (优先福利vip视频额度 0 分, 其次每日赠送桶; 付费积分桶全程不动)
        _free = False
        try:
            _raw = task.get('params') or {}
            if isinstance(_raw, str):
                _raw = json.loads(_raw or '{}')
            _free = bool(isinstance(_raw, dict) and int(_raw.get('rb_free') or 0))
        except Exception:  # noqa: BLE001
            _free = False
        if _free:
            _label = 'RBvip额度'
            log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 只吃vip额度)'
                   % (task['id'], task.get('type') or 'ai_rb', len(prompt), _label))
            try:
                result = ai_rb_mod.run_free(task, self._api, on_progress,
                                            save_params=self._save_params)
            except Exception as e:
                log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
                if self.report_fn:
                    try:
                        self.report_fn(0, 1)
                    except Exception:  # noqa: BLE001
                        pass
                raise
            log_fn('════ 任务 #%s 终局 ════\n'
                   '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
                   '  产物: 本机%s\n'
                   '  通道: %s(扣分 %s)'
                   % (task['id'], _label, time.time() - _t0,
                      result.get('files') and result['files'][0] or '-',
                      result.get('free_channel') or '-',
                      result.get('points_used') or 0))
            if self.report_fn:
                try:
                    self.report_fn(1, 0)
                except Exception as e:  # noqa: BLE001
                    log_fn('统计上报失败(忽略): %s' % e)
            return result
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 客户自带 RH 账号, 免积分)'
               % (task['id'], task.get('type') or 'ai_rb', len(prompt), _label))
        try:
            result = ai_rb_mod.run(task, self._api, on_progress,
                                   save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception:  # noqa: BLE001 统计上报失败不影响任务
                    pass
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
               '  产物: 本机%s\n'
               '  模型: %s'
               % (task['id'], _label, time.time() - _t0,
                  result.get('files') and result['files'][0] or '-',
                  result.get('model') or '-'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 云端Seedance 2.0 fast(2026-11-27, 与 H3 同中转链路, 5/10/15 秒可选) ──
    def _run_ai_h3s(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '云端Seedance 2.0 fast'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 服务器中转, 不占豆包账号)'
               % (task['id'], task.get('type') or 'ai_h3s', len(prompt), _label))
        try:
            result = ai_h3s_mod.run(task, self._api, on_progress,
                                    save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs | 比例=%s | 时长=%s秒\n'
               '  产物: 本机%s(%s)\n'
               '  视频URL: %s\n'
               '  提示词: %s'
               % (task['id'], _label, time.time() - _t0, result.get('ratio') or '-',
                  result.get('duration') or '-',
                  result.get('files') and result['files'][0] or '-',
                  _human_size(result.get('files') and result['files'][0] or ''),
                  (result.get('videos') or ['-'])[0][:160],
                  (prompt[:100] + ('…' if len(prompt) > 100 else ''))))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 无限量视频/图片专区(2026-12-06, 中转通道, 不占豆包账号) ──
    def _run_ai_xcdh(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '视频专区-H3'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 中转通道, 不占豆包账号)'
               % (task['id'], task.get('type') or 'ai_xcdh', len(prompt), _label))
        try:
            result = ai_xcdh_mod.run(task, self._api, on_progress,
                                     save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
               '  产物: 本机%s'
               % (task['id'], _label, time.time() - _t0,
                  result.get('files') and result['files'][0] or '-'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    def _run_ai_xcdh_img(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '无限量图片专区'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 中转通道, 免费档)'
               % (task['id'], task.get('type') or 'ai_xcdh_img', len(prompt), _label))
        try:
            result = ai_xcdh_mod.run(task, self._api, on_progress,
                                     save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
               '  产物: 本机%s'
               % (task['id'], _label, time.time() - _t0,
                  result.get('files') and result['files'][0] or '-'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 视频专区-排队多(2026-12-08, 中转通道; API Key 只在 test11) ──
    def _run_ai_agnes(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '视频专区-排队多'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 中转通道, 不占豆包账号)'
               % (task['id'], task.get('type') or 'ai_agnes', len(prompt), _label))
        try:
            result = ai_agnes_mod.run(task, self._api, on_progress,
                                      save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
               '  产物: 本机%s'
               % (task['id'], _label, time.time() - _t0,
                  result.get('files') and result['files'][0] or '-'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 视频专区-豆包(2026-12-10, 豆包游客通道: 直连豆包画布, 不占豆包账号) ──
    def _run_ai_db_guest(self, task: dict, on_progress) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = '视频专区-豆包'
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 豆包VIP通道, 不占豆包账号)'
               % (task['id'], task.get('type') or 'ai_db_guest', len(prompt), _label))
        try:
            result = db_guest_mod.run(task, self._api, on_progress,
                                      save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs\n'
               '  产物: 本机%s'
               % (task['id'], _label, time.time() - _t0,
                  result.get('files') and result['files'][0] or '-'))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    # ── 云端Seedance 2.5(2026-11-30, 与 H3 同中转链路, 4~30 秒可选, 按秒计费) ──
    def _run_ai_h3s25(self, task: dict, on_progress) -> dict:
        return self._run_ai_lj(task, on_progress, ai_h3s25_mod)

    # ── 云端视频模型族(2026-12-20): 2.6 / HappyWan / PixVerse V7 ──
    # 与 H3 / 2.5 同一条服务器中转链路, 一律按秒计费(计费在服务端, 本模块不碰)
    def _run_ai_lj(self, task: dict, on_progress, mod) -> dict:
        _t0 = time.time()
        prompt = (task.get('prompt') or '').strip()
        _label = getattr(mod, 'label', '云端视频')
        log_fn('任务 #%s 开始: type=%s prompt=%d字 (%s · 服务器中转, 不占豆包账号)'
               % (task['id'], task.get('type') or '', len(prompt), _label))
        try:
            result = mod.run(task, self._api, on_progress,
                             save_params=self._save_params)
        except Exception as e:
            log_fn('任务 #%s 执行异常: %s' % (task['id'], e))
            if self.report_fn:
                try:
                    self.report_fn(0, 1)
                except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                    log_fn('统计上报失败(忽略): %s' % e)
            raise
        log_fn('════ 任务 #%s 终局 ════\n'
               '  结果: 成功 | 类型=%s | 总耗时=%.1fs | 比例=%s | 时长=%s秒\n'
               '  产物: 本机%s(%s)\n'
               '  视频URL: %s\n'
               '  提示词: %s'
               % (task['id'], _label, time.time() - _t0, result.get('ratio') or '-',
                  result.get('duration') or '-',
                  result.get('files') and result['files'][0] or '-',
                  _human_size(result.get('files') and result['files'][0] or ''),
                  (result.get('videos') or ['-'])[0][:160],
                  (prompt[:100] + ('…' if len(prompt) > 100 else ''))))
        if self.report_fn:
            try:
                self.report_fn(1, 0)
            except Exception as e:  # noqa: BLE001 统计上报失败不影响任务
                log_fn('统计上报失败(忽略): %s' % e)
        return result

    def _run_on_worker(self, w, task: dict, type_: str, prompt: str, rec: dict, on_progress,
                       sketch_dir: str = None) -> dict:
        # 1.0.38 严重回归修复: 本方法引用了 account_key 却从未定义(参数表没有、
        # 局部也没有), 任务一进来就在 _send(account_key=account_key) 处炸
        # NameError → 所有任务 0.1s 内必失败。这里显式定义: 任务指定 > worker key。
        account_key = task.get('account_key') or w.key
        # 2026-12-20 人机校验门闩的存放处(每个任务一份, 不跨任务串)
        cap = {'gate': None,
               'name': str(rec.get('name') or '') if isinstance(rec, dict) else ''}
        _t_open = time.time()
        page, context = w.ensure_open(rec)
        # ── 账号模式探测(对话 / 工作)────────────────────────────────────
        # 发起时账号的 Chrome 已经开着(就在 doubao.com 上), 读一下页面上的
        # 「对话/工作」开关就知道这个账号该走哪套流程 —— 不用另开浏览器,
        # 也就一次 page.evaluate 的开销(几毫秒)。
        # 对话模式 → 普通豆包对话通道(现有流程, 不变)
        # 工作模式 → 办公(飞书租户)通道, 出的是作品库原片(见下方收集分支)
        try:
            _mode_info = doubao_auth.detect_chat_mode(page)
            chat_mode = _mode_info.get('mode') or ''
        except Exception as e:  # noqa: BLE001 探测失败绝不影响任务
            chat_mode = ''
            log_fn('账号模式探测异常(忽略, 按对话模式处理): %s' % e)
        if chat_mode:
            rec['chat_mode'] = chat_mode
            log_fn('账号 %s 模式=%s(%s)' % (account_key, chat_mode,
                                            '工作/办公通道' if chat_mode == 'work' else '普通对话通道'))
        # 2026-10-29: 页面就绪耗时+落地 URL 落日志 —— "打开慢/卡在打开"从日志直接可见
        log_fn('任务 #%s 账号页面就绪(%.1fs) url=…%s'
               % (task['id'], time.time() - _t_open, (page.url or '')[-48:]))
        if doubao_auth.page_shows_login_wall(page) and not doubao_auth.has_session(context):
            raise RuntimeError('账号登录态已失效, 请重新扫码登录该豆包账号')

        params = task.get('params') or {}
        if isinstance(params, str):
            try:
                params = json.loads(params or '{}')
            except ValueError:
                params = {}
        # 账号模式(对话/工作)—— 决定走哪套视频生成流程
        params['chat_mode'] = chat_mode or ''
        dest_dir = params.get('dest_dir') or paths.downloads_dir()
        os.makedirs(dest_dir, exist_ok=True)
        # 参考图(2026-10-31 问题3, test10 cmdVideo/DoubaoVideoSubmit 同款):
        # ref_images 数组(≤9, 顺序=豆包附件顺序) + last_frame 尾帧(钉在最后一张);
        # 兼容旧单张字段 ref_image。文件缺失的跳过不毙单(test10 口径), 全缺按纯文字发。
        #
        # 2026-12-02(@素材引用): 参考图会**静默丢**(文件被删/移动, 或尾帧满位挤掉) ——
        # 丢一张, 提示词里的 @图片N 就全部错位(模型拿着 @图片2 去指第 3 张图)。
        # 所以这里保留每张图的**原编号**, 丢图后按"实际挂上的顺序"重排提示词里的 @图片N。
        orig_refs = [str(p).strip() for p in (params.get('ref_images') or [])
                     if str(p or '').strip()]
        attach_pairs = []          # [(原编号, 路径)]; 原编号 = 提示词里 @图片N 的号, 尾帧用 -1
        for idx, p in enumerate(orig_refs):
            if os.path.isfile(p):
                attach_pairs.append((idx + 1, p))
            else:
                log_fn('任务 #%s 参考图文件不存在, 跳过: %s' % (task['id'], p))
        lf = str(params.get('last_frame') or '').strip()
        if lf:
            if os.path.isfile(lf):
                if len(attach_pairs) >= 9:
                    attach_pairs.pop()      # 尾帧必须排最后, 满位时挤掉最后一张(test10 同款)
                attach_pairs.append((-1, lf))
            else:
                log_fn('任务 #%s 尾帧图文件不存在, 跳过: %s' % (task['id'], lf))
        if not attach_pairs:
            legacy = str(params.get('ref_image') or '').strip()
            if legacy and os.path.isfile(legacy):
                attach_pairs = [(-1, legacy)]
        # 2026-12-12(用户要求): 素绘搬到豆包视频 —— 参考图里的真人转铅笔素描过人脸。
        # 只换字节/临时路径, 顺序和编号不变, 后面的 @图片N 重排逻辑完全不受影响。
        if type_ == 'video':
            attach_pairs = _sketch_video_refs(attach_pairs, params, sketch_dir,
                                              task['id'], on_progress)
        # 丢了图 → 提示词里的 @图片N 重排(编号 = 实际挂上去的顺序; 丢掉的直接删掉引用)
        keep_nums = [n for (n, _) in attach_pairs if n > 0]
        if len(keep_nums) != len(orig_refs):
            prompt = renumber_at_images(prompt, keep_nums)
            log_fn('任务 #%s 参考图丢 %d 张, 提示词里的 @图片N 已重排(剩 %d 张)'
                   % (task['id'], len(orig_refs) - len(keep_nums), len(keep_nums)))
        # 重排后编号变连续(1..N), 引擎侧挂载失败再排一次时按连续编号走(别用原号,
        # 否则两段重排叠加会把 @图片N 删错)
        attach_list = [pth for (_, pth) in attach_pairs]
        attach_num = []
        for (n, _) in attach_pairs:
            attach_num.append(keep_nums.index(n) + 1 if n > 0 else 0)

        if type_ == 'video':
            # 2026-10-30(问题3, test10 1:1 对齐): 不再"先生成参考图再图生视频"——
            # test10 cmdVideo 现役行为是视频消息直接提交(参考图可选, 由 ref_images
            # 带入), 无图就纯文字发, 被拒走下方换新会话重试环。
            on_progress('准备发送(%s)' % type_)
        # 2026-11-19 CDP 网络监听兜底(竞品 JingpinAI 思路): video 任务全周期被动
        # 收集页面自然流经的无水印直链 —— 发送/生成/下载期间页面自己请求过的
        # get_download_info 等响应都会被缓存, API/按钮链路全灭时第三条兜底可用。
        cdp_grabber = None
        if type_ == 'video':
            try:
                cdp_grabber = collector.CdpNowmGrabber(context, page)
            except Exception as e:  # noqa: BLE001 监听挂载失败不挡任务
                log_fn('CDP 监听挂载异常(兜底链缺席, 不挡任务): %s' % str(e)[:100])
        # 拒单重试环(test10 doubao.php 现役): 命中 REJECT_RE → 换新会话重发,
        # 重试额度用尽才最终失败; 其余异常(登录墙/页面崩溃/超时)原样上抛不重试。
        # 验证码未通过走独立重发环(captcha_retries): 刷新页面换新题(test10 同款口径)。
        # 2026-10-30: image 也启用拒单重试(豆包出图拒单后新会话同样是唯一重置)。
        retries = RUN_CFG['reject_retries'] if type_ in ('video', 'image') else 0
        attempt = 0
        captcha_rounds = 0
        # 2026-11-19(ren123 事故 P0+/P2): 本次任务尝试过的全部会话 cid ——
        # ①终局收割: 判死宣告前逐一回访做最后一轮产物收割(第一个会话的视频实际
        #   已生成、豆包 App 可见, 引擎却按失败上报 —— 收割可直接转成功);
        # ②链路事件: 每个会话建立即记 session 事件(带可点击的豆包会话链接),
        #   代理后台失败详情时间线直达豆包会话现场核对。
        attempted_cids = []

        def _final_failure(tid_: int, err: Exception):
            """终局收割(2026-11-19 ren123 事故): 任务判死宣告前的最后产物回访。

            逐一会话用短超时(90s)重跑 _wait_and_collect(prompt_src='' 历史会话无
            回显误判风险) —— 页面已有产物就直接走正常下载链路收货并转成功; 全部
            落空才把原异常原样抛回。全程异常兜底, 收割绝不掩盖原始失败原因。"""
            if not attempted_cids:
                raise err
            log_fn('任务 #%s 判死前终局收割: 回访 %d 个会话找已生成产物(%s)'
                   % (tid_, len(attempted_cids), ', '.join(attempted_cids)))
            chain.add('harvest', '终局收割开始: 回访 %d 个会话: %s'
                      % (len(attempted_cids),
                         ' | '.join('https://www.doubao.com/chat/%s' % c
                                    for c in attempted_cids)))
            for hc in attempted_cids:
                try:
                    if not _alive(page):
                        break
                    _hp = dict(params if isinstance(params, dict) else {})
                    _hp['timeout_s'] = 90          # 收割窗: 有产物秒回, 无产物快速落空
                    _hr = self._wait_and_collect(page, context, w, hc, type_, tid_,
                                                 on_progress, _hp,
                                                 cdp_grabber=cdp_grabber, prompt_src='',
                                                 cap=cap)
                    if _hr.get('ok'):
                        _hr['conv_id'] = hc
                        _hr['harvested'] = True
                        log_fn('任务 #%s 终局收割成功: 会话 %s 里已有产物, 直接收货转成功'
                               % (tid_, hc))
                        chain.add('harvest', '收割成功: 会话 %s 已有产物, 转成功 | https://www.doubao.com/chat/%s'
                                  % (hc, hc))
                        return _hr
                except Exception as he:  # noqa: BLE001 单会话落空继续回访下一个
                    log_fn('任务 #%s 收割会话 %s 落空: %s'
                           % (tid_, hc, str(he)[:110]))
                    chain.add('harvest', '收割落空: 会话 %s (%s) | https://www.doubao.com/chat/%s'
                              % (hc, str(he)[:80], hc))
            chain.add('harvest', '全部会话收割落空, 维持原失败判定')
            raise err

        try:
            while True:
                try:
                    cid, sent_prompt = self._send(page, context, prompt, type_, on_progress,
                                                  attach=attach_list, account_key=account_key,
                                                  ratio=str(params.get('ratio') or '1:1'), attempt=attempt,
                                                  attach_num=attach_num, cap=cap)
                    if cid and cid not in attempted_cids:
                        attempted_cids.append(cid)
                        chain.add('session', '会话建立(attempt=%d) cid=%s | 打开会话: https://www.doubao.com/chat/%s'
                                  % (attempt, cid, cid))
                    on_progress('已发送, 等待豆包生成…' +
                                ('(拒单重试 %d/%d)' % (attempt, retries) if attempt else ''))
                    result = self._wait_and_collect(page, context, w, cid, type_,
                                                    task['id'], on_progress, params,
                                                    cdp_grabber=cdp_grabber,
                                                    prompt_src=sent_prompt, cap=cap)
                except _Rejected as rej:
                    attempt += 1
                    if attempt > retries:
                        log_fn('任务 #%s 拒单重试额度(%d)用尽: %s'
                               % (task['id'], retries, rej.text[:120]))
                        chain.add('reject', '拒单重试额度用尽(%d), 判死前收割: %s'
                                  % (retries, re.sub(r'\s+', ' ', rej.text)[:150]))
                        return _final_failure(task['id'], RuntimeError(
                            '豆包持续拒单(已换新会话重试 %d 次仍被拒): %s'
                            % (retries, rej.text[:120])))
                    on_progress('豆包拒单, 换新会话重试(%d/%d)…' % (attempt, retries))
                    log_fn('任务 #%s 第 %d 次拒单, 换新会话重试: %s'
                           % (task['id'], attempt, rej.text[:100]))
                    chain.add('reject', '第 %d/%d 次拒单, 换新会话重试: %s'
                              % (attempt, retries, re.sub(r'\s+', ' ', rej.text)[:150]))
                    continue
                except _CaptchaBlocked as cap:
                    # 验证码自动未通过(test10 口径): 刷新页面重发换新验证码, 原地重试只会加剧风控
                    captcha_rounds += 1
                    if captcha_rounds > RUN_CFG['captcha_retries']:
                        raise RuntimeError(
                            '豆包人机验证(九宫格)自动处理未通过(%s), 每账号每天有自动尝试上限, '
                            '请稍后重试该任务' % str(cap)[:80])
                    on_progress('验证码未通过, 刷新页面重发(%d/%d)…'
                                % (captcha_rounds, RUN_CFG['captcha_retries']))
                    log_fn('任务 #%s 验证码未通过(%s), 刷新重发 %d/%d'
                           % (task['id'], str(cap)[:60], captcha_rounds, RUN_CFG['captcha_retries']))
                    continue
                result['conv_id'] = cid
                return result
        except Exception as e:
            # 用户取消: 不走终局收割(收割要回访历史会话, 最多再拖 90s/个, 点了取消
            # 还干等很久等于没取消), 直接把取消抛回队列(任务立刻判 canceled)。
            if e.__class__.__name__ == '_TaskCanceled':
                raise
            # 2026-11-19(ren123 事故): 一切非成功出口(超时/额度/拒单额度用尽/页面异常)
            # 判死宣告前都先做终局产物收割 —— ren123 第 1 个会话的视频实际已生成,
            # 老版直接按失败上报, 白白丢掉已生成产物。
            return _final_failure(task['id'], e)
        finally:
            if cdp_grabber:
                cdp_grabber.detach()

    # ── 发送 ──
    def _send(self, page, context, prompt: str, type_: str, on_progress, attach=None,
              account_key: str = '', ratio: str = '1:1', attempt: int = 0,
              attach_num=None, cap: dict = None) -> tuple:
        """发送一条生成请求, 返回 (cid, 实发完整提示词)。cid 可为 ''(未能捕获)。
        实发提示词供 _wait_and_collect 做回显识别(_is_prompt_echo)比对基准。
        attach_num: 与 attach 对齐的每张图的**原编号**(@图片N 的号, 尾帧/旧单图用 -1);
        挂载失败时按实际挂上的顺序重排提示词里的 @图片N(见 renumber_at_images)。"""
        # 2026-12-12: 发送阶段被取消也真点一次「停止生成」(豆包可能已开始受理)
        _orig_progress = on_progress

        def on_progress(_msg):
            try:
                return _orig_progress(_msg)
            except Exception as _e:
                if _e.__class__.__name__ == '_TaskCanceled':
                    _click_stop_generation(page)
                raise

        # attach: 单张路径(str, 旧)或路径 list(2026-10-31 问题3 多参考图); 统一成 list
        if isinstance(attach, str):
            attach = [attach] if attach else []
        attach = [str(a) for a in (attach or []) if a]
        if attach_num:
            attach_num = [int(x) for x in list(attach_num)[:len(attach)]]
            # 防御: attach 被过滤掉空串时长度可能变短 → 补齐(0 = 不参与 @图片N 编号),
            # 否则下面取 attach_num[i] 会越界 IndexError 把任务打挂
            if len(attach_num) < len(attach):
                attach_num = attach_num + [0] * (len(attach) - len(attach_num))
        else:
            attach_num = list(range(1, len(attach) + 1))
        # 2026-10-31(软拒单根治): 按拒单重试阶梯选 芯片/纯文本 × 提示词变体
        # (芯片点击必须在 goto /chat/ 重新就绪之后 —— SPA 重建输入区会清掉芯片态)
        mode, variant = _ATTEMPT_PLAN.get(type_, [('chat', 'composed')])[min(max(attempt, 0), 2)]
        if attach:
            # 带参考图的任务走纯文本模式(test10 图生图/图生视频现役, 芯片模式与
            # 附件的共存行为未经验证, 不拿用户任务试)
            mode, variant = 'chat', ('tmpl' if type_ == 'image' else 'composed')
            log_fn('任务带参考图(%d 张), 按纯文本模式发送(test10 现役链路%s)'
                   % (len(attach), ', 图生图' if type_ == 'image' else ''))
        prompt = _build_prompt(type_, prompt, ratio, variant, i2i=bool(attach and type_ == 'image'))
        _hint = (RUN_CFG.get('prompt_model_hint') or '').strip()
        if _hint and type_ == 'video':
            log_fn('视频提示词已追加远程模型指引: %s' % _hint)
        log_fn('发送策略: %s模式 + %s提示词 (attempt=%d) 首句: %s'
               % (mode, variant, attempt, prompt[:60]))
        # 新对话: 直接回 /chat/ 首页(豆包自动建新会话), 避免混入旧会话上下文
        def _wait_composer():
            """等输入框可见即继续(2026-10-30 提速: 固定 2s → 条件等待, 热页 ~0.6s 就绪;
            SPA 慢渲染最多等 5s, 超时兜底 1.2s 交后续发送重试环)。"""
            try:
                page.wait_for_selector(selectors.COMPOSER_CE, timeout=5000, state='visible')
            except Exception:  # noqa: BLE001
                page.wait_for_timeout(1200)
        # 2026-11-03(首条消息 45.4s 修复): 已在全新 /chat/ 落地页(URL 无会话 id)时
        # 不再强制 goto 重载 —— 同 URL goto 也会整页刷新, 慢机白耗 10~15s, 且刷新
        # 后的 SPA 重新水合期正是"编辑器有字但模型/发送键没接上"首发失败的温床。
        # 仅当不在 /chat/ 或停在旧会话(/chat/<cid>)时才重置; 失败重试环仍会 goto。
        # 2026-11-18(feige2026 反问悬置事故根治): 旧守卫用 /chat/\d+ 识别"停在旧会话",
        # 但豆包 local_1692346725523620 这类本地会话 id 以字母开头, 正则不命中 →
        # 守卫把卡死的旧会话误判成"全新落地页", 连 goto 都不做 —— 实测三次拒单重试
        # URL 全程钉死在同一个 local_ 会话里循环, 且后续任务也直接追加进旧会话上下文
        # (旧会话里豆包的反问没人接, 追加消息豆包不再响应, 全部反问悬置失败)。
        # 新口径: URL 去参后不是裸 /chat/ 落地页 = 停在旧会话里, 必须重置;
        # 拒单/悬置重试轮(attempt>0)无条件重置 —— "换新会话重试"的语义就是切新会话,
        # 绝不复用旧会话(test10 现役策略: 新会话是拒单后的唯一重置)。
        _cur_path = (page.url or '').split('#')[0].split('?')[0].rstrip('/')
        _need_reload = attempt > 0 or not _cur_path.endswith('/chat')
        try:
            if _need_reload:
                page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded', timeout=30000)
            _wait_composer()
        except Exception as e:  # noqa: BLE001
            # ERR_INSUFFICIENT_RESOURCES(低内存机器偶发): 等 5s 重试一次, 仍失败再放行交登录墙检查兜底
            if 'ERR_INSUFFICIENT_RESOURCES' in str(e):
                page.wait_for_timeout(5000)
                try:
                    page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded', timeout=30000)
                    _wait_composer()
                except Exception as e2:  # noqa: BLE001
                    log_fn('打开 /chat/ 重试仍失败(继续): %s' % e2)
            else:
                log_fn('打开 /chat/ 慢/超时(继续): %s' % e)
        doubao_auth.dismiss_popups(page)
        if doubao_auth.page_shows_login_wall(page) or doubao_auth.logged_out(page):
            raise RuntimeError('登录态失效(页面是登录墙), 请重新登录豆包账号')
        # 发送前验证码拦截(2026-10-28 问题2): 九宫格弹出时发送必被吞, 先自动过掉
        self._handle_captcha_manual(page, context, account_key, on_progress, cap)
        # 技能芯片(2026-10-31 软拒单根治): 输入区就绪后点击, 消息直连生成管线
        if type_ in ('image', 'video') and mode == 'chip':
            _click_skill_chip(page, type_)

        # SSE cid 捕获: chat/completion 响应里递归找 conversation_id(test10 _walk_node 精简版)
        captured = {'cid': ''}

        def _on_resp(resp):
            try:
                if 'chat/completion' not in resp.url or resp.request.method != 'POST':
                    return
                body = resp.body()
                text = body.decode('utf-8', errors='ignore') if isinstance(body, (bytes, bytearray)) else (body or '')
                for line in text.split('\n'):
                    line = line.strip()
                    if not line.startswith('data:'):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == '[DONE]':
                        continue
                    try:
                        obj = json.loads(payload)
                    except Exception:  # noqa: BLE001
                        continue
                    found = _find_key(obj, 'conversation_id')
                    if found:
                        captured['cid'] = str(found)
                        return
            except Exception:  # noqa: BLE001
                pass

        page.on('response', _on_resp)
        try:
            if attach:
                # 2026-10-31(问题3): 多参考图逐张挂载(顺序=豆包附件顺序, 尾帧已在最后)。
                # 单张挂载失败继续挂下一张(test10 cmdVideo 口径: 失效图跳过不毙单);
                # 一张都没挂上时按纯文字继续(test10: 参考图非必填)。
                ok_n = 0
                ok_nums = []
                for i, ap in enumerate(attach):
                    if _attach_ref_image(page, ap):
                        ok_n += 1
                        ok_nums.append(attach_num[i])
                    else:
                        log_fn('参考图 %d/%d 挂载未获豆包确认(chip 未出现), 跳过: %s'
                               % (i + 1, len(attach), os.path.basename(ap)))
                # 有图没挂上 → 提示词里的 @图片N 按"实际挂上的顺序"重排(2026-12-02)
                num_total = max(attach_num) if attach_num else 0
                keep_nums = [n for n in ok_nums if n > 0]
                if num_total > 0 and len(keep_nums) != num_total:
                    prompt = renumber_at_images(prompt, keep_nums)
                    log_fn('有 %d 张参考图未挂上, 提示词里的 @图片N 已重排(实挂 %d 张)'
                           % (num_total - len(keep_nums), len(keep_nums)))
                if ok_n:
                    log_fn('参考图挂载完成: %d/%d 张' % (ok_n, len(attach)))
                else:
                    log_fn('参考图全部挂载失败(%d 张), 按纯文字继续' % len(attach))
            # 发送重试环(2026-10-28 问题4加固): 输入区未就绪/按钮被遮挡/风控吞消息时
            # 刷新 /chat/ 重发一次; 两次都发不出去才把任务打失败
            sent = False
            last_send_err = ''
            _t_send = time.time()
            for send_attempt in (1, 2):
                # 发送去重(2026-11-19 ren123 事故 P0+): 重试前先核验上一次发送是否
                # 实际已成功 —— SSE 已捕获 cid(会话已被豆包创建=消息已收到)或页面
                # 已进入会话/出现消息气泡时, 绝不再发第二遍。老版"发送校验失败就
                # 重发"会把同一条视频剧本发成两个会话, 双倍烧额度还互相污染上下文
                # (cid 捕获是 Python 闭包变量, 整页 goto 刷新后依然有效)。
                if send_attempt > 1:
                    _dup = False
                    if captured['cid']:
                        _dup = True
                    else:
                        try:
                            _st = page.evaluate(selectors.SENT_STATE_JS)
                            _dup = bool(_st.get('inConv') or (_st.get('bubbles') or 0) > 0)
                        except Exception:  # noqa: BLE001
                            _dup = False
                    if _dup:
                        log_fn('上一次发送实际已成功(cid=%s), 跳过重发防重复会话/重复扣额度'
                               % (captured['cid'] or 'URL确认'))
                        sent = True
                        break
                try:
                    _t_type = time.time()
                    _type_prompt(page, prompt)
                    log_fn('消息已提交(第%d次, 输入+发送 %.1fs, prompt %d字)'
                           % (send_attempt, time.time() - _t_type, len(prompt)))
                    sent = True
                    break
                except Exception as e:  # noqa: BLE001
                    last_send_err = '%s: %s' % (e.__class__.__name__, str(e)[:120])
                    log_fn('消息发送失败(第%d/2次): %s' % (send_attempt, last_send_err))
                    if send_attempt == 1:
                        try:
                            page.goto('https://www.doubao.com/chat/',
                                      wait_until='domcontentloaded', timeout=30000)
                            _wait_composer()
                            doubao_auth.dismiss_popups(page)
                            if doubao_auth.page_shows_login_wall(page) or doubao_auth.logged_out(page):
                                raise RuntimeError('登录态失效(页面是登录墙), 请重新登录豆包账号')
                            self._handle_captcha_manual(page, context, account_key, on_progress, cap)
                        except _CaptchaBlocked:
                            raise
                        except Exception as e2:  # noqa: BLE001
                            if e2.__class__.__name__ == '_TaskCanceled':
                                raise          # 用户取消: 别吞, 吞了会重发一遍
                            log_fn('发送重试前整备失败(继续): %s' % e2)
            if not sent:
                raise RuntimeError('消息发送失败(重试后仍未发出): %s' % last_send_err)
            log_fn('已发送 prompt(%d 字), 等待会话建立' % len(prompt))
            # 发送后立即查一次验证码(风控常在发送瞬间弹出, 吞掉整条消息)
            self._handle_captcha_manual(page, context, account_key, on_progress, cap)
            # 等 cid: SSE 优先, URL 兜底(地址栏会变成 /chat/<cid>)
            deadline = time.time() + 30
            while time.time() < deadline:
                page.wait_for_timeout(1000)
                if captured['cid']:
                    break
                got = collector.extract_conv_id(page.url)
                if got and page.url.rstrip('/').endswith(got):
                    captured['cid'] = got
                    break
            cid = captured['cid'] or collector.extract_conv_id(page.url) or ''
            log_fn('会话建立完成: cid=%s 来源=%s 发送累计 %.1fs'
                   % (cid or '(空)', 'SSE' if captured['cid'] else ('URL' if cid else '无'),
                      time.time() - _t_send))
            if not cid:
                log_fn('未能捕获会话 cid(继续轮询当前页, 结果采集按 URL 现值)')
            # 2026-11-19(ren123 事故): 返回 (cid, 实际发出的完整提示词) —— 实发提示词
            # 是回显识别(_is_prompt_echo)的比对基准, 用户气泡里出现它即豁免全部文本判定
            return cid, prompt
        finally:
            try:
                page.remove_listener('response', _on_resp)
            except Exception:  # noqa: BLE001
                pass

    # ── 九宫格人机校验: 2026-12-20 起改为人工处理 ──────────────────
    # 原来这里走「AI 识图 + 自动拖拽」(captcha.attempt_solve), 已按需求整体去掉:
    # 客户遇到校验时不再由程序代劳, 而是 EXE 弹窗提示 → 客户点「确定」→ 把该账号
    # 的豆包浏览器窗口调到屏幕并置于 EXE 之上 → 客户手动拖完 → 任务自动继续。
    CAPTCHA_CONFIRM_WAIT_S = 300   # 等客户在弹窗里点「确定」(5 分钟)
    CAPTCHA_MANUAL_WAIT_S = 900    # 等客户在浏览器里把校验做完(15 分钟)

    def _handle_captcha_manual(self, page, context, account_key: str, on_progress,
                               cap: dict = None) -> bool:
        """检测到九宫格校验 → 弹窗请客户人工完成。

        返回 True=客户已把校验做完(可继续发消息); 抛 _CaptchaBlocked=没等到客户处理。
        cap: 每个任务一份的存放 dict, 门闩挂在里面(不跨任务串)。
        """
        if not captcha_mod.captcha_visible(page):
            return False
        cap = cap if isinstance(cap, dict) else {}
        gate = cap.get('gate')
        if gate is None:
            name = str(cap.get('name') or '')
            on_progress('检测到豆包人机校验(九宫格), 已弹出提示, 请手动处理')
            log_fn('检测到豆包人机校验(九宫格), 转人工处理(account=%s)' % account_key)
            gate = None
            if self._captcha_gate_fn:
                try:
                    gate = self._captcha_gate_fn(account_key, name)
                except Exception as e:  # noqa: BLE001 推不动弹窗就老老实实判失败
                    log_fn('人机校验弹窗推送失败: %s' % str(e)[:110])
                    gate = None
            if gate is None:
                raise _CaptchaBlocked('检测到豆包人机校验, 需要人工在浏览器中完成')
            cap['gate'] = gate
        # ① 等客户在弹窗里点「确定」
        if not gate.wait_confirm(self.CAPTCHA_CONFIRM_WAIT_S):
            gate.notify('failed', {'msg': '未在弹窗中确认人机校验处理'})
            raise _CaptchaBlocked('未在弹窗中确认人机校验处理')
        # ② 本线程(=账号 worker, 持有 playwright 对象)把浏览器调到屏幕并置于 EXE 之上
        try:
            res = self._open_captcha_browser(page, context, account_key, gate)
        except Exception as e:  # noqa: BLE001 调屏失败也不打死任务, 客户可自己切窗口
            res = {'ok': False, 'msg': '打开浏览器异常: %s' % str(e)[:100]}
        gate.mark_opened(res)
        if res.get('ok'):
            on_progress('已打开豆包浏览器窗口, 请在窗口中完成人机校验')
        else:
            on_progress('浏览器窗口打开异常(%s), 请手动切到豆包窗口处理'
                        % (res.get('msg') or '未知原因'))
        # ③ 等客户在浏览器里把校验做完(校验浮层消失即算完成)
        deadline = time.time() + self.CAPTCHA_MANUAL_WAIT_S
        try:
            while time.time() < deadline:
                if not captcha_mod.captcha_visible(page):
                    on_progress('人机校验已完成, 继续任务')
                    gate.mark_resolved()
                    return True
                page.wait_for_timeout(2000)
            gate.notify('failed', {'msg': '等待人工完成人机校验超时'})
            raise _CaptchaBlocked('等待人工完成人机校验超时')
        finally:
            # 收尾: 标题还原 + 取消置顶(客户处理完了, 浏览器别一直压着 EXE)
            try:
                captcha_gate_mod.restore_page_title(
                    page, getattr(gate, 'title_backup', '') or '')
            except Exception:  # noqa: BLE001
                pass
            try:
                captcha_gate_mod.restore_chromium_zorder()
            except Exception:  # noqa: BLE001
                pass
            # 门闩作废: 本次校验处理完(成功/超时/失败)后, 下一次再弹九宫格要重新
            # 弹窗请客户 —— 沿用旧门闩会让第二次校验不弹窗就自己开浏览器。
            cap['gate'] = None

    def _open_captcha_browser(self, page, context, account_key: str, gate=None) -> dict:
        """把该账号的豆包浏览器调到屏幕并置于 EXE 之上。

        必须在持有该 context 的线程(=账号 worker)上调用 —— playwright 的 sync API
        跨线程用会炸, 而走 manager.submit 会等正在跑本任务的 worker → 死锁。
        """
        res = manager_mod.bring_to_front(context, page)
        if not res.get('ok'):
            return res
        # 窗口标题打个账号标记, 客户一眼知道弹出来的是哪个号的窗口
        # 窗口标题带**账号唯一 key**(2026-12-20 复查): 只用显示名的话, 两个昵称
        # 一样的账号标题完全相同 → 「收回浏览器」会认错窗口, 收走别的账号的校验窗口。
        label = (captcha_gate_mod.CAPTCHA_MARKER
                 + ((getattr(gate, 'account_name', '') or '') or account_key)
                 + '·' + account_key)
        old_title = captcha_gate_mod.mark_page_title(page, label)
        if gate is not None:
            try:
                gate.title_backup = old_title
            except Exception:  # noqa: BLE001
                pass
        top = captcha_gate_mod.raise_chromium_above_exe(label)
        res['topmost'] = bool(top.get('ok'))
        if not top.get('ok'):
            res['msg'] = top.get('msg') or ''
        return res

    # ── 轮询采集 ──
    def _wait_and_collect(self, page, context, w, cid: str, type_: str, tid: int,
                          on_progress, params, cdp_grabber=None, prompt_src: str = '',
                          cap: dict = None) -> dict:
        """prompt_src(2026-11-19 ren123 事故): 原始提示词, 回显识别(_is_prompt_echo)
        用 —— 用户消息气泡被 lastText 选择器命中时豁免全部文本判定。终局收割回访
        历史会话时传 ''(历史会话的回显无判定风险, 且收割不应误跳过文本判定)。"""
        if isinstance(params, str):
            try:
                params = json.loads(params or '{}')
            except ValueError:
                params = {}
        timeout_s = RUN_CFG.get(type_) or RUN_CFG['image']
        timeout_s = int(params.get('timeout_s') or timeout_s)
        chat_mode = str(params.get('chat_mode') or '')   # 对话/工作(账号级)
        dest_dir = params.get('dest_dir') or paths.downloads_dir()
        os.makedirs(dest_dir, exist_ok=True)
        base_name = 't%d_%s_%d' % (tid, type_, int(time.time()))
        profile_dir = paths.profiles_dir(w.key)
        ua = (w.record or {}).get('user_agent') or ''

        stable_since = 0.0
        last_len = -1
        confirm_replied = ''          # 已自动回过确认文案的豆包问句原文(防同一句循环回)
        confirm_rounds = 0            # 已自动确认次数(不同问句各计一次, 上限 RUN_CFG['confirm_replies'])
        force_rounds = 0              # 已自动回劝回语(你直接生成)次数(2026-10-30 问题1/2)
        force_pending = ''            # 非''=已回过强制生成, 记录旧拒单文案; 等新回复覆盖后再恢复判定
        img_rounds = 0                # 图片「下载原图」按钮重试轮数(问题3: 每轮=一次 poll)
        vid_rounds = 0                # 视频下载按钮重试轮数
        stall_prev = ''               # 伪成功停滞判定: 上次 lastText 快照
        stall_since = 0.0             # 停滞起始时刻(0=未停滞)
        empty_since = 0.0             # 全空静默挂起判定: lastText 持续为空的起始时刻(2026-11-18)
        echo_since = 0.0              # 回显悬置判定: lastText=提示词回显且无流式无产物的起始时刻(2026-11-19)
        confirm_pending = ''          # 非''=已自动回过确认的问句原文, 等豆包新回复/产物顶掉(confirm_wait 窗, 2026-11-19)
        confirm_since = 0.0           # 确认等待窗起点(回确认那一刻)
        ever_generating = False       # 本次会话出现过"生成中"状态(闩锁, 防误杀真受理)
        disl_prev = ''                # 免责声明停滞判定: 上次免责文案快照(2026-11-21)
        disl_since = 0.0              # 免责声明文案原样不动的起始时刻(0=未停滞)
        pcard_prev = ''               # 参数确认卡停滞判定: 上次卡片文案快照(2026-11-23)
        pcard_same_since = 0.0        # 参数卡文案原样不动的起始时刻(0=未停滞)
        pcard_clicks_total = 0        # 当前这张参数卡累计点中次数(判死诊断用)
        pcard_toast_scanned = False   # 参数卡停滞期浮层扫描只做一次(2026-11-23)
        pcard_mode = 'js'             # 确认按钮点击方式: js 合成事件 → 停滞升级 mouse 真实点击
        _click_streak = 0             # 同一按钮连续点中轮数(日志降噪: 首击+每5次一条)
        _last_click_txt = ''          # 上次点到的按钮标识(变更才算新点击)
        poll_diag_seen = ''           # 上条轮询诊断日志的回复快照(内容未变不重复打印)
        nav_fail_streak = 0           # 会话页连续打不开计数(≥3 降级扫当前页, 问题4加固)
        acc_segments = []             # 长文续采(2026-11-16 novel/legal): 已完成段落暂存,
        cont_rounds = 0               #   已自动续写轮数(params.agent_continue 总额度)
        reply_seq = 0                 # 已记录的豆包回复条数(2026-11-18 排障增强)
        reply_seen = ''               # 上一条已记录回复的原文(内容变化检测)

        def _dom_snap(d: dict) -> str:
            """轮询 DOM 快照(2026-10-31 日志增强): 一行看清页面当时长什么样,
            远程排障不再只有 lastText 一个维度。"""
            btns = []
            if d.get('nowmBtnSelector'):
                btns.append('nowm')
            if d.get('wmVideoBtnSelector'):
                btns.append('wm')
            if d.get('origImgBtnSelector'):
                btns.append('origimg')
            return ('img=%d vid=%d btn=[%s] card=%d stream=%s'
                    % (len(d.get('images') or []), len(d.get('videos') or []),
                       ','.join(btns) or '-', len(d.get('cards') or []),
                       '1' if d.get('streaming') else '0'))

        t0 = time.time()
        poll_no = 0
        while time.time() - t0 < timeout_s:
            poll_no += 1
            # 2026-12-12(用户要求): 点「取消」不只是打标记 —— 真去豆包页面点停止生成
            _check_cancel(page, tid)
            page_ok = _alive(page)
            if not page_ok:
                raise RuntimeError('浏览器页面已崩溃, 任务中止')
            doubao_auth.dismiss_popups(page)
            # 生成中途也可能弹九宫格验证码(风控在响应中途插入), 每轮先查一次
            self._handle_captcha_manual(page, context, w.key, on_progress, cap)
            # 2026-10-28 修 /chat/x 死跳转: 老代码把 'x' 当占位 cid 传入, 而 scan_conv
            # 对任何非空 cid 都会 goto /chat/<cid> → 浏览器被反复导航到不存在的
            # /chat/x(会话页损坏, 任务必败)。空 cid 才是 scan_conv 约定的"只扫当前页"。
            dom = (collector.scan_conv(page, cid) if cid
                   else collector.scan_conv(page, collector.extract_conv_id(page.url) or ''))
            if dom.get('err'):
                # 问题4加固: 会话页连续打不开(会话被删/风控页/网络) → 降级扫当前页,
                # 不再对着坏会话空转到超时
                nav_fail_streak += 1
                log_fn('poll#%d 导航异常(%d/3): %s' % (poll_no, nav_fail_streak, dom['err']))
                if nav_fail_streak >= 3 and cid:
                    log_fn('会话页连续打不开, 降级为扫当前页继续采集')
                    cid = ''
                    nav_fail_streak = 0
                page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                continue
            nav_fail_streak = 0
            last_text = (dom.get('lastText') or '').strip()
            # 回显识别(2026-11-19 ren123 事故修复1): 本轮 lastText 仍是我们自己发出的
            # 提示词(用户消息气泡被选择器命中)时, 不做任何文本判定 —— 剧本台词的问号
            # 会触发"反问悬置"、台词词句会命中拒单/额度宽泛词, 一单一单连环烧额度。
            # 只等豆包真实回复顶掉回显; 长时间无流式无产物(消息疑似没发进去/豆包不
            # 受理)才按"回显悬置"换新会话。期间照常放行产物/下载判定(见下方分支)。
            if (last_text and prompt_src and _is_prompt_echo(last_text, prompt_src)
                    and not _stall_has_product(dom, type_)):
                if poll_no == 1 or poll_no % 6 == 0:
                    log_fn('poll#%d 提示词回显中(%d字, 用户气泡被命中, 豁免全部文本判定): %s'
                           % (poll_no, len(last_text), re.sub(r'\s+', ' ', last_text)[:80]))
                if dom.get('streaming'):
                    echo_since = 0.0          # 豆包已开始流式输出, 回显即将被顶掉
                else:
                    echo_since = echo_since or time.time()
                    if time.time() - echo_since >= max(RUN_CFG['stall'], 120):
                        raise _Rejected('提示词回显悬置(%ds 无流式无产物, 消息疑似未受理): %s'
                                        % (int(time.time() - echo_since),
                                           re.sub(r'\s+', ' ', last_text)[:100]))
                if poll_no % 3 == 0:
                    on_progress('等待豆包受理(回显等待中)…')
                page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                continue
            echo_since = 0.0
            # 豆包回复内容全记录(2026-11-18, feige2026 排障诉求): 每次回复内容变化
            # 都落一条 reply 事件 + 日志全文预览 —— "豆包到底回了什么"直接可读,
            # 不再只有 lastText=1572字 这种字数盲猜。流式输出中不记(半截文本无意义),
            # 流式结束后文本稳定下来记最终全文(chain 单条 500 字, 足够看清反问/拒单原文)。
            if last_text and last_text != reply_seen and not dom.get('streaming'):
                reply_seen = last_text
                reply_seq += 1
                _flat = re.sub(r'\s+', ' ', last_text)
                # 2026-11-23 日志重构: 豆包内容行统一用【豆包回复#N·字数】前缀,
                # 与 runner 状态行(poll#N …)一眼分开 —— 客户排障时不再混着读
                log_fn('【豆包回复#%d·%d字】%s'
                       % (reply_seq, len(last_text), _flat[:240]))
                chain.add('reply', _flat[:460])
            # 诊断日志(每 3 轮一条): 只报页面形态, 不再整段复读回复内容(2026-11-23
            # 降噪 —— 内容由【豆包回复#N】行负责, 状态行复读让内容淹没在刷屏里)。
            # 内容仅在与上轮不同时附一次预览(流式期间的可见性, poll_diag_seen 去重)。
            if poll_no == 1 or poll_no % 3 == 0:
                _preview = re.sub(r'\s+', ' ', last_text)[:110]
                _content_part = (' 内容: %s' % _preview) if _preview and _preview != poll_diag_seen else ''
                poll_diag_seen = _preview
                log_fn('poll#%d 状态 %s lastText=%d字 url=…%s%s'
                       % (poll_no, _dom_snap(dom), len(last_text),
                          (page.url or '')[-30:], _content_part))
            # 确认类按钮(素材授权卡/视频生成参数确认卡, 2026-11-19 扩候选族)每轮先点:
            # 点中结果留给 confirm 分支用 —— 点中就不回文字(实测回了也无效, 豆包只认按钮)
            # 2026-11-23: 点击方式跟随 pcard_mode(js 合成 → 停滞升级真实鼠标); 日志降噪
            # (首击一条, 同一按钮连续点击每 5 轮一条), 不再每轮刷"已点击确认按钮"
            _confirm_btn_hit = _click_confirm_generate(page, mode=pcard_mode)
            if _confirm_btn_hit.get('hit'):
                pcard_clicks_total += 1
                _txt = _confirm_btn_hit.get('text') or '?'
                if _txt != _last_click_txt:
                    _click_streak = 1
                    _last_click_txt = _txt
                    log_fn('poll#%d 已点击确认按钮「%s」(方式=%s %s标签) 本卡累计%d次'
                           % (poll_no, _txt, _confirm_btn_hit.get('mode') or pcard_mode,
                              _confirm_btn_hit.get('tag') or '?', pcard_clicks_total))
                    chain.add('confirm', '已点击确认按钮「%s」(方式=%s) | 会话: https://www.doubao.com/chat/%s'
                              % (_txt, _confirm_btn_hit.get('mode') or pcard_mode,
                                 cid or '(未捕获)'))
                else:
                    _click_streak += 1
                    if _click_streak % 5 == 0:
                        log_fn('poll#%d 确认按钮「%s」已连续点%d次仍未受理(文案原样不动)'
                               % (poll_no, _txt, _click_streak))

            # 劝回等待窗(2026-10-30 问题1/2): 已回过劝回语时, 旧拒单文案
            # 仍挂在"最后一条回复"位 —— 此时不能拿它做拒单/停滞判定, 必须等豆包新回复
            # 把它顶掉。新回复到达(文案变化)→ 恢复正常判定; 若长时间原样不动(流式已停
            # 且停滞超过 stall 窗) → 视为劝回失败, 换新会话重试。豆包受理时新文案会带
            # "生成中/已开始生成"等字样, 顺手点亮受理闩锁。
            if force_pending:
                if last_text and last_text != force_pending:
                    log_fn('poll#%d 劝回语已见效, 豆包新回复到达(%d字), 恢复判定: %s'
                           % (poll_no, len(last_text), last_text[:60]))
                    force_pending = ''
                    stall_prev = last_text
                    stall_since = time.time() if last_text else 0.0
                else:
                    if VIDEO_GENERATING_RE.search(last_text):
                        ever_generating = True
                    if not dom.get('streaming') and last_text == force_pending:
                        stall_since = stall_since or time.time()
                        if time.time() - stall_since >= RUN_CFG['stall']:
                            raise _Rejected('回劝回语后 %ds 原文不动(劝回失败): %s'
                                            % (RUN_CFG['stall'], last_text[:100]))
                    if poll_no % 3 == 0:
                        on_progress('已回复「%s」, 等待豆包响应…' % FORCE_REPLY_TEXT)
                    page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                    continue

            # 确认等待窗(2026-11-19 ren123 事故修复2): 已自动回过确认后, 问句原文
            # 会作为"最后一条回复"悬置 90s+(豆包组织生成期间页面无新内容), 老版在此
            # 被"反问悬置"判死 → 换新会话重发 → 又触发同款确认/悬置循环, 连环烧光
            # 账号 7 天免费额度(ren123 6 个会话实锤, 4 个死于此刀)。窗口语义:
            # - 新回复/产物/流式到达 → 立即清窗, 本轮起恢复正常判定;
            # - 问句原文未动且无产物 → 只等, 不做任何停滞/反问判定;
            # - 超过 confirm_wait 秒(远程可调 60~600, 默认 180) → 判"确认未受理"
            #   换新会话重试, 不再空挂到总超时。
            if confirm_pending:
                if (last_text and last_text != confirm_pending) or _stall_has_product(dom, type_):
                    log_fn('poll#%d 确认等待窗关闭: 豆包新回复/产物到达(%.0fs), 恢复判定: %s'
                           % (poll_no, time.time() - confirm_since,
                              re.sub(r'\s+', ' ', last_text)[:70] or '(产物出现)'))
                    confirm_pending = ''
                    confirm_since = 0.0
                    stall_prev = last_text
                    stall_since = time.time() if last_text else 0.0
                else:
                    if VIDEO_GENERATING_RE.search(last_text):
                        ever_generating = True
                    _waited = time.time() - confirm_since
                    if _waited >= RUN_CFG['confirm_wait']:
                        # 2026-11-23 判死诊断增强: 判死前扫一次浮层 toast + 带上点击累计
                        # (点了几次/什么方式), 客户日志直接可读"为什么确认没受理"
                        _toasts = _scan_overlay_toast(page)
                        if _toasts:
                            log_fn('poll#%d 确认窗判死前浮层提示: %s'
                                   % (poll_no, ' | '.join(_toasts[:5])))
                        chain.add('confirm', '确认等待窗超时(%.0fs 无新回复无产物) 按钮累计点击%d次(方式=%s)%s | 会话: https://www.doubao.com/chat/%s'
                                  % (_waited, pcard_clicks_total, pcard_mode,
                                     (' 浮层:' + '; '.join(_toasts[:3])) if _toasts else '',
                                     cid or '(未捕获)'))
                        raise _Rejected('确认后 %ds 无新回复无产物(豆包未受理确认, 按钮累计点击%d次/方式%s%s), 换新会话重试: %s'
                                        % (int(_waited), pcard_clicks_total, pcard_mode,
                                           (' 页面浮层:' + '; '.join(_toasts[:3])) if _toasts else '',
                                           last_text[:100]))
                    if poll_no % 3 == 0:
                        on_progress('已回确认, 等待豆包受理(%.0fs/%ds)…'
                                    % (_waited, RUN_CFG['confirm_wait']))
                    page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                    continue

            # test10 回复动作(2026-10-29 对齐, 用户问题3): 额度耗尽/内容违规是终态快速失败;
            # 代码产物与拒单同款换新会话重试; 反问确认自动回确认文案(二次反问=豆包不受理, 判失败);
            # 免责声明由每轮的「确认生成」按钮点击处理, 这里只做受理闩锁+日志。
            # 2026-11-19(ren123 事故修复4, 产物优先): 额度/违规/代码产物的文本判定一律排在
            # 「页面已有产物」之后 —— 视频卡片/生成图已在页面上时, 回复文案里的任何词(含
            # 被豆包引用的剧本台词)都不再判死任务, 先走产物下载把结果收回来(ren123 第 1 个
            # 会话视频实际已生成, 却被文本判定抢先判死 → 收割前先保产物在场)。
            _has_product = bool(type_ != 'chat' and _stall_has_product(dom, type_))
            if type_ != 'chat' and last_text and not _has_product:
                if QUOTA_FULL_RE.search(last_text):
                    chain.add('quota', '额度耗尽终态(产物优先检查通过, 页面确无产物): %s'
                              % re.sub(r'\s+', ' ', last_text)[:180])
                    raise RuntimeError('豆包账号生成额度已用完, 请更换账号或明天再试: %s'
                                       % last_text[:120])
                if VIOLATION_RE.search(last_text):
                    chain.add('reject', '内容违规终态(页面无产物): %s'
                              % re.sub(r'\s+', ' ', last_text)[:180])
                    raise RuntimeError('内容涉嫌违规被豆包拒绝(终态, 重试无意义): %s'
                                       % last_text[:120])
                if type_ == 'video' and CODE_ARTIFACT_RE.search(last_text):
                    log_fn('任务 #%s 命中代码产物(豆包误进编程模式), 换新会话重试: %s'
                           % (tid, last_text[:80]))
                    raise _Rejected('豆包误进编程模式回代码产物: %s' % last_text[:100])
            if type_ != 'chat' and last_text and DISCLAIMER_RE.search(last_text):
                if poll_no % 4 == 1:
                    on_progress('豆包要求素材授权确认, 自动点击「确认生成」…')
                    log_fn('poll#%d 命中免责声明(点「确认生成」按钮, 回文字无效): %s'
                           % (poll_no, last_text[:80]))
                ever_generating = True   # 受理闩锁: 防停滞兜底误杀
                # 免责卡确认兜底(2026-11-21): 每轮点击后免责文案仍原样不动、无流式无产物,
                # 说明「确认生成」按钮始终没被受理(旧版闩锁屏蔽停滞判定, 空转到 3600s 总
                # 超时, 实锤日志 poll#5→#420+ 反复"已点击确认按钮"却纹丝不动)。持续
                # confirm_wait 窗 → 判"确认未受理"换新会话重试, 与确认等待窗同语义。
                if (last_text == disl_prev and not _stall_has_product(dom, type_)
                        and not dom.get('streaming')):
                    disl_since = disl_since or time.time()
                    _disl_waited = time.time() - disl_since
                    if _disl_waited >= RUN_CFG['confirm_wait']:
                        chain.add('confirm', '免责声明「确认生成」点击未受理(%.0fs 文案原样不动无产物), 换新会话: %s | 会话: https://www.doubao.com/chat/%s'
                                  % (_disl_waited, last_text[:120], cid or '(未捕获)'))
                        raise _Rejected('免责声明点击 %.0fs 未受理(确认按钮无效), 换新会话重试: %s'
                                        % (_disl_waited, last_text[:100]))
                else:
                    disl_since = 0.0
                disl_prev = last_text

            # 拒单双正则(2026-10-29 对齐 test10): REJECT_RE 只对 image/video 生效 ——
            # test10 cmdChat 从不做拒单筛查, chat 是问答, 回答内容里完全可以出现
            # "无法/不能"(用户问"为什么视频无法播放")—— 老版会把这些正常回答判成拒单。
            # 伪成功拒单(回提示词文字不回产物)同样只对生成类生效。
            # 2026-10-30(问题1/2): 拒单先在同会话回劝回语(你直接生成)劝一次(用户实测豆包
            # 这类"复制提示词到文生图/文生视频工具"的软拒绝, 劝一句就直接开生成),
            # 劝回额度用尽仍拒才换新会话重发。放在反问确认之前: "需要吗?"这类拒单
            # 文案若先进确认分支会被回"确认…"文不对题。
            # 2026-10-30(问题3): 页面上已有产物(视频卡/生成图)时不再按文案判拒 ——
            # 成功回复常带"可复制到剪映编辑"字样, 老版会因此丢掉已生成的产物换会话重跑。
            rejected = bool(type_ != 'chat' and last_text and not _has_product
                            and collector.REJECT_RE.search(last_text))
            if not rejected and type_ != 'chat' and last_text and not _has_product:
                rejected = bool(collector.REJECT_PROMPTONLY_RE.search(last_text))
            if rejected:
                if force_rounds < RUN_CFG['force_replies']:
                    force_rounds += 1
                    on_progress('豆包拒单, 自动回复「%s」(%d/%d)…'
                                % (FORCE_REPLY_TEXT, force_rounds, RUN_CFG['force_replies']))
                    # 2026-10-31(日志增强): 记录命中哪一族拒单词 + 当时 DOM 快照,
                    # "为什么判成拒单/为什么劝不动"从此一条日志看全
                    log_fn('poll#%d 命中软拒单(第%d/%d次劝回) family=%s %s 回复「%s」: %s'
                           % (poll_no, force_rounds, RUN_CFG['force_replies'],
                              _reject_family(last_text), _dom_snap(dom),
                              FORCE_REPLY_TEXT, last_text[:80]))
                    _type_prompt(page, FORCE_REPLY_TEXT)
                    force_pending = last_text
                    stall_prev = ''
                    stall_since = 0.0
                    page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                    continue
                log_fn('poll#%d 劝回额度(%d)用尽仍拒, 换新会话: family=%s 文案: %s'
                       % (poll_no, RUN_CFG['force_replies'],
                          _reject_family(last_text), last_text[:120]))
                raise _Rejected(last_text[:300])

            # 豆包反问确认 → 自动回确认文案(test10 2026-10-09 定稿口径):
            # 视频回"确认，视频生成好后，请主动发送给我。", 图片/对话回「确定」。
            # 2026-11-11(模型降级反问事故): 豆包会连环追问(先参数确认、再模型降级确认),
            # 老逻辑"视频第二次反问=豆包不受理判失败"会误杀正常多步确认链, 且老正则
            # 收不齐"是否确认继续生成"变体 → 问句没人回, 任务挂满 3600s 总超时。
            # 新口径: 每个"新"问句(文案与上一条已回的不同)都自动回确认, 上限
            # RUN_CFG['confirm_replies']; 同一问法原文不动 → 走 confirm_pending 等待窗。
            # 2026-11-19(ren123 事故修复2/3): ①回完确认进入 confirm_pending 等待窗 ——
            # 豆包组织生成期间问句原文会悬置 90s+, 老版被"反问悬置"判死换会话重发
            # (ren123 4 个会话死在这一刀连环烧额度); 窗口期内只等新回复/产物, 到
            # confirm_wait 秒才判"确认未受理"换会话。②确认文案发送失败(输入区被
            # 参数确认卡遮挡曾是 TimeoutError 直接炸任务)只记日志继续轮询, 交等待窗
            # /反问悬置兜底, 不再一击毙命。
            # 2026-11-19(任务#42 参数确认卡事故): 豆包"视频生成参数确认"卡
            # (模型/时长/比例清单等确认)回文字实测无效 —— 豆包撤卡后 lastText 变空挂起,
            # 或直接转软拒单, 连环换会话烧额度。命中参数卡: 豁免反问长度闸(参数清单
            # 可超 400 字), 优先点卡片按钮(循环顶部已点过, 此处兜底再试), 点中则
            # 不回文字直接进确认等待窗; 点不到才回退文字确认。
            _param_card = bool(PARAM_CONFIRM_RE.search(last_text or ''))
            # 确认卡停滞追踪(2026-11-23 任务#1 事故): 参数确认卡/素材授权免责卡文案连续
            # _PCARD_ESCALATE_S 原样不动 = 每轮 js 合成点击都没被受理(新版豆包卡只信任
            # 真实输入事件, 两类卡同根因)。升级路径: js 合成事件 → 25s 停滞 → 升级
            # page.mouse 真实点击(下一轮生效, 循环顶部点击共用 pcard_mode),
            # 升级时同步扫浮层 toast(额度/风控提示以浮层呈现, lastText 看不到),
            # 额度耗尽直接终态快速失败, 不再傻等 confirm_wait×3 连环烧额度。
            # 卡片消失(被受理/撤卡) → 全部复位回 js 模式。
            _disclaimer_card = bool(DISCLAIMER_RE.search(last_text or ''))
            if _param_card or _disclaimer_card:
                _card_kind = '参数确认卡' if _param_card else '免责卡'
                if last_text == pcard_prev:
                    pcard_same_since = pcard_same_since or time.time()
                else:
                    pcard_prev = last_text
                    pcard_same_since = 0.0
                    pcard_toast_scanned = False
                    pcard_clicks_total = 0   # 新一张卡, 点击计数重新开始
                    _click_streak = 0
                    _last_click_txt = ''
                pcard_stalled = (time.time() - pcard_same_since) if pcard_same_since else 0.0
                if pcard_stalled >= _PCARD_ESCALATE_S and pcard_mode == 'js':
                    pcard_mode = 'mouse'
                    pcard_toast_scanned = True
                    _toasts = _scan_overlay_toast(page)
                    if _toasts:
                        log_fn('poll#%d %s停滞期浮层提示: %s'
                               % (poll_no, _card_kind, ' | '.join(_toasts[:5])))
                        _toast_join = ' '.join(_toasts)
                        if QUOTA_FULL_RE.search(_toast_join):
                            chain.add('quota', '额度耗尽终态(确认卡停滞期浮层提示): %s' % _toast_join[:180])
                            raise RuntimeError('豆包账号生成额度已用完(浮层提示), 请更换账号或明天再试: %s'
                                               % _toast_join[:150])
                    log_fn('poll#%d %s %.0fs 原样不动(js 合成点击未被受理, 已点%d次), 升级真实鼠标点击'
                           % (poll_no, _card_kind, pcard_stalled, pcard_clicks_total))
            else:
                pcard_prev = ''
                pcard_same_since = 0.0
                pcard_toast_scanned = False
                pcard_mode = 'js'
                _last_click_txt = ''
            if (last_text and last_text != confirm_replied
                    and not VIDEO_GENERATING_RE.search(last_text)
                    and (_param_card
                         or (len(last_text) <= ASK_MAX_LEN
                             and CONFIRM_ASK_RE.search(last_text) and _looks_like_ask(last_text)))):
                confirm_rounds += 1
                if confirm_rounds > RUN_CFG['confirm_replies']:
                    chain.add('confirm', '连续 %d 次反问确认均未受理, 判失败: %s'
                              % (RUN_CFG['confirm_replies'],
                                 re.sub(r'\s+', ' ', last_text)[:150]))
                    raise RuntimeError('豆包连续 %d 次反问确认均未受理(已逐条自动确认), 请更换提示词或账号: %s'
                                       % (RUN_CFG['confirm_replies'], last_text[:120]))
                confirm_replied = last_text
                if _param_card:
                    # 2026-11-23: 点击详情可读化(按钮文本/派发方式), 循环顶部没点中才兜底再点
                    _cinfo = _confirm_btn_hit if _confirm_btn_hit.get('hit') \
                        else _click_confirm_generate(page, mode=pcard_mode)
                    if _cinfo.get('hit'):
                        pcard_clicks_total += 1
                        _txt = _cinfo.get('text') or '?'
                        on_progress('豆包参数确认卡, 已点击「%s」…' % _txt)
                        log_fn('poll#%d 参数确认卡命中(第%d次) 已点「%s」(方式=%s) 不回文字(回文字实测无效) 卡片: %s'
                               % (poll_no, confirm_rounds, _txt, _cinfo.get('mode') or pcard_mode,
                                  re.sub(r'\s+', ' ', last_text)[:80]))
                        chain.add('confirm', '参数确认卡(第%d次) 已点「%s」(方式=%s) | 卡片: %s | 会话: https://www.doubao.com/chat/%s'
                                  % (confirm_rounds, _txt, _cinfo.get('mode') or pcard_mode,
                                     re.sub(r'\s+', ' ', last_text)[:120], cid or '(未捕获)'))
                        confirm_pending = last_text
                        confirm_since = time.time()
                        page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                        continue
                    log_fn('poll#%d 参数确认卡按钮未点中(候选文本未覆盖), 回退文字确认' % poll_no)
                    chain.add('confirm', '参数确认卡按钮未点中, 回退文字确认 | 会话: https://www.doubao.com/chat/%s'
                              % (cid or '(未捕获)'))
                reply_text = VIDEO_CONFIRM_TEXT if type_ == 'video' else '确定'
                on_progress('豆包等待确认, 自动回复…')
                log_fn('poll#%d 检测到确认反问(第%d次), 回复「%s」: %s'
                       % (poll_no, confirm_rounds, reply_text, last_text[:80]))
                chain.add('confirm', '反问确认(第%d次) 自动回复「%s」 | 问句: %s | 会话: https://www.doubao.com/chat/%s'
                          % (confirm_rounds, reply_text,
                             re.sub(r'\s+', ' ', last_text)[:120], cid or '(未捕获)'))
                try:
                    _type_prompt(page, reply_text)
                except Exception as e:  # noqa: BLE001 ren123 事故修复3: 发送失败不再炸任务
                    log_fn('poll#%d 确认文案发送失败(输入区被遮挡, 交等待窗兜底继续轮询): %s'
                           % (poll_no, str(e)[:120]))
                    page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                    continue
                # 确认等待窗开启: 问句原文会悬置(豆包组织生成期间不刷新 lastText),
                # 在此期间反问悬置/伪成功停滞一律让路
                confirm_pending = last_text
                confirm_since = time.time()
                page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                continue

            # 伪成功停滞兜底(第三类拒单变体, run4 实测): 豆包回"好的,已根据你上传的
            # 参考图,生成对应的视频：画面为…"纯文字描述产物, 无拒单关键词也永不出现
            # 产物卡片 → lastText 连续 REJECT_STALL_S 无变化 + 全程无"生成中"状态
            # + 无产物 → 视同拒单换新会话。关键词追不完伪成功文案, 靠停滞兜底。
            # ever_generating 闩锁防误杀: 真受理后进度文案可能短暂不含生成关键词,
            # 只要受理过就交给总超时兜底, 不用停滞判死。
            if type_ != 'chat':
                if VIDEO_GENERATING_RE.search(last_text):
                    ever_generating = True
                # 全空静默挂起判定(2026-11-18 黄金1 事故): 豆包回完受理文案后生成请求
                # 可能在服务端静默挂死 —— 页面 lastText 彻底变空、无流式、无生成中卡片、
                # 无产物, 连续 600+ 轮全空直到 3600s 总超时(实测烧掉 1 小时)。
                # 现有停滞兜底全部要求 lastText 非空(_static 判定带 bool(last_text and …)),
                # 全空状态毫无防护。补: 非流式+无文本+无产物 且受理闩锁从未点亮,
                # 持续 ≥ max(停滞窗, 90s) → 视同拒单换新会话重发, 不再空转。
                # 误杀防线: ①受理过(ever_generating 点亮)交给总超时兜底不在此判死;
                # ②生成中的视频卡片 _stall_has_product 把 cards 计入产物, 有卡片就不算挂起;
                # ③刚发送/刚回确认后的空窗只有 1~2 轮轮询(约 16~32s), 远小于 90s 判定窗;
                # ④只对 video 生效 —— image 的 _stall_has_product 只认 images, 生成中占位
                #   卡不在产物判定里, 出图静默 >90s 会被误杀, image 维持原总超时兜底。
                if (type_ == 'video' and not last_text and not ever_generating
                        and not dom.get('streaming')
                        and not _stall_has_product(dom, type_)):
                    empty_since = empty_since or time.time()
                    _empty_stall_s = max(RUN_CFG['stall'], 90)
                    if time.time() - empty_since >= _empty_stall_s:
                        log_fn('poll#%d 全空静默挂起(%ds 无文本/无流式/无产物/无受理状态, '
                               '豆包生成请求疑似挂死), 换新会话重发: %s'
                               % (poll_no, int(time.time() - empty_since), _dom_snap(dom)))
                        raise _Rejected('豆包页面全空静默挂起(%ds 无文本无产物): %s'
                                        % (_empty_stall_s, _dom_snap(dom)))
                else:
                    empty_since = 0.0
                _static = bool(last_text and last_text == stall_prev
                               and not _stall_has_product(dom, type_))
                # 2026-11-11(模型降级反问悬置事故): 问句(带问号)原样悬置 ≥ 停滞窗,
                # 说明豆包在等一个我们没接住/没回成的确认 —— 无论受理闩锁与否都快速失败
                # 换新会话重试, 不能靠闩锁一路挂到总超时(实测挂满 3600s/60 分钟)。
                if (_static and _looks_like_ask(last_text) and not dom.get('streaming')
                        and not VIDEO_GENERATING_RE.search(last_text)):
                    stall_since = stall_since or time.time()
                    if time.time() - stall_since >= RUN_CFG['stall']:
                        raise _Rejected('反问悬置(%ds 未获回复, 豆包在等确认): %s'
                                        % (RUN_CFG['stall'], last_text[:120]))
                elif _static and not ever_generating:
                    stall_since = stall_since or time.time()
                    if time.time() - stall_since >= RUN_CFG['stall']:
                        raise _Rejected('伪成功停滞(%ds 无产物): %s'
                                        % (RUN_CFG['stall'], last_text[:120]))
                else:
                    stall_prev = last_text
                    stall_since = time.time() if last_text else 0.0

            if type_ == 'video':
                if last_text and poll_no % 4 == 1 and VIDEO_GENERATING_RE.search(last_text):
                    on_progress('豆包生成中…')
                # ── 工作模式(办公/飞书租户通道): 成片在**作品库**里 ──────────
                # 创作通道的成片走 aispace 创作目录; 办公通道的作品库原片不在创作目录,
                # aispace 那条路拿不到 → 只能从豆包回复里认作品库链接。
                if chat_mode == 'work':
                    _office_url = collector.find_office_video_url(last_text)
                    if not _office_url:
                        for _c in (dom.get('cards') or []):
                            if isinstance(_c, dict):
                                _office_url = collector.find_office_video_url(
                                    str(_c.get('href') or ''))
                                if _office_url:
                                    break
                    if _office_url:
                        fb = os.path.join(dest_dir, '%s_office.mp4' % base_name)
                        r_off = collector.download_video_url(context, _office_url, fb, ua)
                        if r_off.get('ok') and os.path.isfile(r_off['file']):
                            log_fn('工作模式: 作品库原片已下载: %s' % r_off['file'])
                            return {'ok': True, 'type': type_, 'files': [r_off['file']],
                                    'files_wm': [], 'videos': dom.get('videos', []),
                                    'lastText': last_text, 'office': True,
                                    'office_url': _office_url}
                        log_fn('工作模式: 作品库原片下载失败: %s' % r_off.get('err', ''))
                if dom.get('nowmBtnSelector') or dom.get('wmVideoBtnSelector') or dom.get('videos'):
                    # 2026-10-29(问题4/3): 双下载 —— 无水印走「下载无水印视频」,
                    # 水印走豆包官方「下载视频」按钮, 两份都落库供 UI 分别下载
                    # 2026-10-31(问题3, 用户实测 1.0.52 双双失败): 水印版加「直链保底」
                    # 提前到每一轮 —— test10 DoubaoVideoWatchJob 现役口径就是
                    # "wm = 页面 <video> 的 http src 直下"(豆包 push 的都是带水印转码流),
                    # 旧版只在按钮链路 3 轮全灭后才保底, 且「下载视频」hover 按钮没渲染
                    # 时整条水印链路直接空转。现在按钮有就点按钮, 没有/失败当场直链保底。
                    vid_rounds += 1
                    on_progress('视频已生成, 下载无水印+水印双版本…')
                    # 2026-10-31(日志增强): 页面 <video> 直链清单(水印直链保底的取材来源)
                    _vsrcs = []
                    for _v in (dom.get('videos') or [])[:2]:
                        if isinstance(_v, dict):
                            _vsrcs.append(str(_v.get('src') or '')[-64:] or '(blob/空)')
                    log_fn('进入视频下载(第%d/3轮): 无水印按钮=%s 水印按钮=%s videos=%d 直链=[%s]'
                           % (vid_rounds,
                              '有' if dom.get('nowmBtnSelector') else '无',
                              '有' if dom.get('wmVideoBtnSelector') else '无',
                              len(dom.get('videos') or []),
                              ' | '.join(_vsrcs) or '-'))
                    # 2026-11-03(1.0.74 翻车根因修复): 无水印主路径改为 aispace 纯
                    # API 链(创作目录→视频节点→get_download_info, get_download_info
                    # 背书=真无水印权威)。1.0.74 实测扩展按钮触发的 get_download_info
                    # 走扩展 SW fetch, page.on('response') 拦截不到 → 只剩 chrome_dl
                    # 兜底件(=水印流), md5 守卫拦截后整单降级水印版。API 链不碰按钮
                    # /扩展, 3 个 POST 直达真无水印; 失败才降级回按钮链路(每轮都先试)。
                    r_api = collector.download_nowm_via_api(
                        context, ua, dest_dir, base_name + '_nowm', cid)
                    api_nowm_ok = bool(r_api.get('ok'))
                    if api_nowm_ok:
                        r_nowm = r_api
                    else:
                        r_nowm = collector.click_video_download(
                            page, context, ua, dest_dir, base_name + '_nowm', profile_dir,
                            selector=dom.get('nowmBtnSelector') or '', label='无水印视频')
                    # 2026-11-03 防线: 产物必须磁盘实件在场 —— 收集器自称 ok 但文件缺失
                    # (如下载中断只剩 .part)时按失败算, 交给下方 3 轮重试/水印保底,
                    # 绝不让"终局成功 + 产物缺失"再出客户端(用户实测谎报成功根因)。
                    files = [f for f in ([r_nowm['file']] if r_nowm.get('ok') else [])
                             if os.path.isfile(f) and os.path.getsize(f) > 0]
                    nowm_src = r_nowm.get('source') or ''
                    if not files and cdp_grabber:
                        # 2026-11-19 CDP 网络监听兜底(竞品 JingpinAI 思路, 第三条链):
                        # API 主路径 + 按钮链路全灭后, 从监听缓存取页面自然流经的
                        # 无水印直链带 cookie 直下。get_download_info 响应里的 URL
                        # 与 api 链同源(权威); 其它响应为宽兜底(待验证, 同 chrome_dl 口径)。
                        _cookie_hdr = ''
                        try:
                            _cookie_hdr = collector._cookie_header(context)
                        except Exception:  # noqa: BLE001
                            pass
                        for c_url, c_auth in (cdp_grabber.grab() or [])[:3]:
                            c_dest = os.path.join(dest_dir, '%s_cdp.mp4' % base_name)
                            try:
                                log_fn('CDP 兜底尝试直下: %s' % c_url[:110])
                                collector._download_with_cookie(
                                    c_url, c_dest, ua, _cookie_hdr, min_size=100000)
                                files = [c_dest]
                                nowm_src = 'cdp_auth' if c_auth else 'cdp'
                                log_fn('无水印来源=cdp(%s): %s'
                                       % ('get_download_info 响应背书' if c_auth
                                          else '页面响应宽兜底', c_url[:100]))
                                break
                            except Exception as e:  # noqa: BLE001 换下一条候选
                                log_fn('CDP 兜底直下失败: %s' % str(e)[:120])
                    if not files:
                        log_fn('无水印链路未成功: %s' % r_nowm.get('err', ''))
                    files_wm = []
                    wm_src_used = ''
                    # 2026-11-03: 无水印已由 API 主路径拿到且有 <video> 直链时跳过
                    # 水印按钮点击(实测按钮件与 <video> 直链件 md5 相同, 按钮链路却
                    # 要多耗 50s+ 走下载管理器), 水印版交给下方直链快取; 无直链
                    # (封面态)时仍点按钮补齐水印版 —— 无水印才是交付重点, 水印版
                    # 只是列表里的参考档。
                    if dom.get('wmVideoBtnSelector') and (not api_nowm_ok or not dom.get('videos')):
                        r_wm = collector.click_video_download(
                            page, context, ua, dest_dir, base_name + '_wm', profile_dir,
                            selector=dom.get('wmVideoBtnSelector'), label='水印视频')
                        if r_wm.get('ok') and os.path.isfile(r_wm['file']):
                            files_wm.append(r_wm['file'])
                            wm_src_used = 'button'
                            log_fn('水印版已下载: %s' % r_wm['file'])
                        else:
                            log_fn('水印按钮链路未成功, 转直链保底: %s' % r_wm.get('err', ''))
                    if not files_wm:
                        # 水印直链保底(test10 watch job 同款): 页面 <video> 的 http(s)
                        # src 就是豆包 push 的带水印转码流, 带 cookie 拉回来即水印版。
                        vsrc = ''
                        for v in (dom.get('videos') or []):
                            if isinstance(v, dict) and str(v.get('src') or '').startswith('http'):
                                vsrc = str(v['src'])
                                break
                        if vsrc:
                            fb = os.path.join(dest_dir, '%s_wm_url.mp4' % base_name)
                            rurl = collector.download_video_url(context, vsrc, fb, ua)
                            if rurl.get('ok') and os.path.isfile(rurl['file']):
                                files_wm.append(rurl['file'])
                                wm_src_used = 'url'
                                log_fn('水印版直链保底成功: %s' % rurl['file'])
                            else:
                                log_fn('水印直链保底失败: %s' % rurl.get('err', ''))

                    def _wm_only(reason):
                        files_out = list(files_wm) or list(files)
                        # 2026-11-26 本地优先去水印: EXE 本机跑两级(不吃服务器带宽/CPU,
                        # 无次数与体积限额), 失败回落服务端 wm_remove 兜底;
                        # 修复件当无水印主产物, 水印原件降为 files_wm 附属档
                        wm_src = files_out[0] if files_out else ''
                        loc = self._wm_local_repair(wm_src, dest_dir, base_name, log_fn)
                        if loc:
                            return {'ok': True, 'type': type_, 'files': [loc['file']],
                                    'files_wm': files_out, 'watermarked': False,
                                    'videos': dom.get('videos', []), 'lastText': last_text,
                                    'nowm_err': reason, 'nowm_repair': loc['mode']}
                        # 2026-11-25 服务端兜底: cv2 模板匹配+ffmpeg 两级修复, 成功以修复件当无水印主产物
                        srv = self._wm_server_repair(wm_src,
                                                     dest_dir, base_name, log_fn)
                        if srv:
                            return {'ok': True, 'type': type_, 'files': [srv],
                                    'files_wm': files_out, 'watermarked': False,
                                    'videos': dom.get('videos', []), 'lastText': last_text,
                                    'nowm_err': reason, 'nowm_repair': 'server_delogo'}
                        return {'ok': True, 'type': type_, 'files': files_out,
                                'files_wm': [], 'watermarked': True,
                                'videos': dom.get('videos', []), 'lastText': last_text,
                                'nowm_err': reason + '(服务端去水印兜底未成功)'}

                    # test10 DoubaoVideoDownloadJob 同款 md5 守卫: 无水印候选若与水印文件
                    # 逐字节相同 = 拿到的是水印流(按钮点早/分支走错), 绝不留假无水印
                    if files and files_wm and _md5_of(files[0]) == _md5_of(files_wm[0]):
                        log_fn('无水印候选与水印文件 md5 相同, 判定为水印版(不留假无水印)')
                        return _wm_only('无水印候选与水印文件相同(md5)')
                    if files and nowm_src == 'api':
                        # get_download_info 背书的 URL = 真无水印权威(test10 生产主路径)
                        log_fn('无水印来源=api(get_download_info 背书), 采信为真无水印')
                        return {'ok': True, 'type': type_, 'files': files,
                                'files_wm': files_wm, 'videos': dom.get('videos', []),
                                'lastText': last_text}
                    if files and nowm_src == 'cdp_auth':
                        # 2026-11-19: CDP 监听到的 get_download_info 响应与 api 链同源
                        # 同权威(同一接口的响应体), 采信为真无水印
                        log_fn('无水印来源=cdp_auth(get_download_info 响应背书), 采信为真无水印')
                        return {'ok': True, 'type': type_, 'files': files,
                                'files_wm': files_wm, 'videos': dom.get('videos', []),
                                'lastText': last_text}
                    if files and nowm_src in ('chrome_dl', 'cdp') and files_wm:
                        # 兜底件与水印文件 md5 不同(test10 口径): 按真无水印接受
                        log_fn('无水印来源=chrome_dl(下载管理器兜底), 与水印文件 md5 不同, '
                               '按 test10 口径接受为无水印')
                        return {'ok': True, 'type': type_, 'files': files,
                                'files_wm': files_wm, 'videos': dom.get('videos', []),
                                'lastText': last_text}
                    # 以下都是"无法确认无水印"的情形: 给按钮 3 轮机会, 仍不成则
                    # 以水印版收尾并明确标注 —— 绝不冒充无水印(用户核心诉求)
                    if vid_rounds < 3:
                        log_fn('无水印来源未获权威背书(第%d/3轮), 继续轮询重试按钮' % vid_rounds)
                        page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                        continue
                    if files_wm:
                        log_fn('3 轮未拿到权威无水印, 以水印版收尾(明确标注, 来源=%s)' % wm_src_used)
                        return _wm_only(r_nowm.get('err', '') or '3 轮未拿到权威无水印')
                    # 按钮与直链全灭才真判失败
                    raise RuntimeError('视频已生成但无水印/水印两条下载链路均未成功: %s'
                                       % (r_nowm.get('err', '') or 'get_download_info 无响应且无下载管理器新文件'))
            elif type_ == 'image':
                imgs = dom.get('images') or []
                if imgs:
                    img_rounds += 1
                    on_progress('图片已生成(%d 张), 下载原图(无水印权威链路)…' % len(imgs))
                    if img_rounds == 1:
                        # 2026-10-31(日志增强): 候选图清单 —— "水印版为什么下成这张"
                        # 从候选列表直接可复核(头像过滤是否生效/gen 是否命中)
                        log_fn('图片候选清单(%d 张): %s' % (len(imgs), _img_inventory(imgs)))
                    files_nowm = []
                    # test10 id=83 权威结论(2026-10-29 对齐): 图片 CDN 的 ~tplv-* 模板 URL
                    # 去/改全部 403, 页面「下载原图」按钮是唯一无水印原图入口 —— 之前把
                    # URL 直下当无水印兜底是错误标注, 现在只认按钮产物
                    r = collector.click_orig_image(page, context, profile_dir, dest_dir, base_name,
                                                   label='原图(无水印)')
                    if r.get('ok') and r.get('file'):
                        files_nowm.append(r['file'])
                        log_fn('「下载原图」成功(无水印权威链路): %s' % r['file'])
                    else:
                        log_fn('「下载原图」未成功(第%d/3轮): %s' % (img_rounds, r.get('err', '')))
                    if files_nowm:
                        # 水印(网页预览)版: 页面渲染的 img src 单独成档, UI 双按钮各取所需。
                        # 2026-10-30(问题1, 对齐 test10 DoubaoImageWatchJob): 同一张生成图在
                        # DOM 里会出现 384px 缩略 + 高清预览多个 <img>, 老版取 imgs[0] 经常
                        # 拿到缩略图(用户实测水印版只有 67KB)。SCAN_JS 已按 gen→面积降序,
                        # 这里再显式挑一遍"生成图里面积最大"的 src 当水印版下载源。
                        files_wm = []
                        wm_src = _largest_gen_src(imgs)
                        if wm_src:
                            log_fn('水印版下载源: …%s (从 %d 张候选中挑出)' % (wm_src[-80:], len(imgs)))
                            rw = collector.download_image_url(
                                context, wm_src, os.path.join(dest_dir, '%s_wm.png' % base_name), ua)
                            if rw.get('ok'):
                                # 2026-10-31(问题2) md5 守卫: 水印档与无水印原图逐字节相同
                                # = 拿到的是同一份文件(没资格再叫"水印版"), 丢弃留干净产物
                                if _md5_of(rw['file']) == _md5_of(files_nowm[0]):
                                    os.remove(rw['file'])
                                    log_fn('水印档与无水印原图 md5 相同(同一份文件), 丢弃水印档')
                                else:
                                    files_wm.append(rw['file'])
                                    log_fn('水印(网页预览)版已下载: %s' % rw['file'])
                            else:
                                log_fn('水印版下载失败(不影响无水印主产物): %s' % rw.get('err', ''))
                        return {'ok': True, 'type': type_, 'files': files_nowm,
                                'files_wm': files_wm,
                                'images': [i['src'] for i in imgs], 'lastText': last_text}
                    if img_rounds < 3:
                        # 按钮未成功: 不急着拿网页模板版冒充, 继续轮询重试按钮(每轮一次 poll)
                        on_progress('下载原图未就绪, 重试中(%d/3)…' % img_rounds)
                        continue
                    # 3 轮按钮全败 → 网页模板版收尾, 明确标注"水印", 绝不冒充无水印
                    files_wm = []
                    wm_src = _largest_gen_src(imgs)
                    if wm_src:
                        log_fn('水印版下载源(3 轮兜底): …%s' % wm_src[-80:])
                        rw = collector.download_image_url(
                            context, wm_src, os.path.join(dest_dir, '%s_wm.png' % base_name), ua)
                        if rw.get('ok'):
                            files_wm.append(rw['file'])
                    if files_wm:
                        log_fn('3 轮「下载原图」均失败, 以网页模板版收尾(标注水印)')
                        return {'ok': True, 'type': type_, 'files': list(files_wm),
                                'files_wm': [], 'watermarked': True,
                                'images': [i['src'] for i in imgs], 'lastText': last_text,
                                'nowm_err': '「下载原图」按钮 3 轮均失败'}
                    log_fn('图片下载全链路失败(继续轮询交超时判死)')
            else:  # chat
                if last_text:
                    # test10 同款流式判定(2026-10-29 对齐): 页面还有「停止回答/正在思考」
                    # = 模型没吐完, 不累计稳定时长 —— 防止深度思考的停顿 >6s 被当成
                    # "回复已完成", 落库半截思考内容(test10 row=233 同源教训)。
                    if dom.get('streaming'):
                        stable_since = 0.0
                        last_len = -1
                        if poll_no % 4 == 1:
                            on_progress('豆包思考/流式输出中…')
                    elif len(last_text) == last_len:
                        if stable_since and time.time() - stable_since > 6:
                            # 长文自动续采(2026-11-16 novel/legal): params.agent_continue
                            # = 允许的同会话"继续"轮数(小说章节/一键成书用), 普通 chat
                            # 任务不带该参数 → 行为与原来完全一致。短回复(<100 字, 多为
                            # 反问/确认)不烧续写轮次, 直接完成交上层处理。
                            cont_left = int(params.get('agent_continue') or 0)
                            # 2026-12-25(第五十七批, 用户实测 1.0.368): 期望 JSON 的任务
                            #   已经拿到完整 JSON 就直接收工, 绝不再发「继续」——
                            #   豆包会把「继续」理解成"接着写正文", 于是把 JSON 污染成剧本
                            #   正文, 界面还一直卡在"归纳中"(实测连发 3 次)。
                            if cont_left > 0 and len(last_text) >= 100:
                                if params.get('expect_json'):
                                    _jstate = json_out_state(
                                        '\n\n'.join(acc_segments + [last_text]))
                                    if _jstate != 'partial':
                                        _full = ('\n\n'.join(acc_segments + [last_text])
                                                 if acc_segments else last_text)
                                        log_fn('poll#d 期望JSON: 已是 %s, 不再续写'
                                               % (poll_no, _jstate))
                                        return {'ok': True, 'type': 'chat',
                                                'text': _full, 'lastText': _full}
                                cont_rounds += 1
                                params['agent_continue'] = cont_left - 1
                                acc_segments.append(last_text)
                                _done_chars = sum(len(s) for s in acc_segments)
                                on_progress('已采集 %d 字, 自动续写第 %d 轮…'
                                            % (_done_chars, cont_rounds))
                                log_fn('poll#%d 长文续采: 第%d段(%d字)已暂存, 同会话回「继续」'
                                       ' (剩余 %d 轮)' % (poll_no, cont_rounds,
                                                          len(last_text), cont_left - 1))
                                _type_prompt(page, CONTINUE_TEXT)
                                stable_since = 0.0
                                last_len = -1
                                page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
                                continue
                            full_text = ('\n\n'.join(acc_segments + [last_text])
                                         if acc_segments else last_text)
                            return {'ok': True, 'type': 'chat', 'text': full_text,
                                    'lastText': full_text}
                        stable_since = stable_since or time.time()
                    else:
                        stable_since = 0.0
                        last_len = len(last_text)
                        if poll_no % 4 == 1:
                            on_progress('回复中(%d 字)…' % len(last_text))

            page.wait_for_timeout(RUN_CFG['poll_interval'] * 1000)
        last = (last_text or '')[:120]
        raise RuntimeError('等待超时(%ds): 豆包未在时限内完成生成%s'
                           % (timeout_s, ('; 豆包最后回复: ' + last) if last else ''))


# ── 小工具 ────────────────────────────────────────────────────────
_UI_IMG_SRC_RE = re.compile(
    r'avatar|icon|emoji|favicon|logo|/chat/static/', re.I)


def _reject_family(text: str) -> str:
    """命中哪一族拒单/伪成功词(2026-10-31 日志增强): 报障时直接定位判据来源。"""
    t = text or ''
    if collector.REJECT_RE.search(t):
        return 'REJECT_RE'
    if collector.REJECT_PROMPTONLY_RE.search(t):
        return 'PROMPTONLY'
    if QUOTA_FULL_RE.search(t):
        return 'QUOTA'
    if VIOLATION_RE.search(t):
        return 'VIOLATION'
    if CODE_ARTIFACT_RE.search(t):
        return 'CODE'
    return '?'


def _img_inventory(imgs: list) -> str:
    """候选生成图清单(2026-10-31 日志增强): src 尾段 + 尺寸 + gen 标记, 最多 4 条。"""
    parts = []
    for it in (imgs or [])[:4]:
        if not isinstance(it, dict):
            continue
        src = str(it.get('src') or '')
        parts.append('%s %dx%d gen=%d' % (src[-56:], it.get('w') or 0, it.get('h') or 0,
                                          1 if it.get('gen') else 0))
    return ' | '.join(parts) if parts else '(空)'


def _human_size(path) -> str:
    """文件人读体积(摘要日志用; 取不到就只给存在性)。"""
    try:
        n = os.path.getsize(str(path))
        return ('%.1fMB' % (n / 1048576.0)) if n >= 1048576 else '%dB' % n
    except OSError:
        return '缺失'


def _largest_gen_src(imgs: list) -> str:
    """挑"生成图里面积最大"的 src 当水印版下载源(问题1, test10 DoubaoImageWatchJob 同款)。

    同一张生成图在会话页 DOM 里同时有 384px 缩略与高清预览多个 <img>, 直接取
    imgs[0] 常拿到缩略图(用户实测水印版仅 67KB)。规则: gen(rc_gen_image)优先,
    同档位取 w*h 最大; 没有 gen 图时退回面积最大的任意图。
    2026-10-31(问题2): 再叠一层 UI 资源排除(avatar/icon/emoji/favicon/logo)——
    用户实测水印版下载回来的是豆包对话图标, SCAN_JS 已在源头过滤, 这里兜第二道。
    """
    best, best_key = '', (-1, -1)
    for it in imgs or []:
        if not isinstance(it, dict):
            continue
        src = str(it.get('src') or '')
        if not src.startswith('http') or _UI_IMG_SRC_RE.search(src):
            continue
        key = (1 if it.get('gen') else 0, int(it.get('w') or 0) * int(it.get('h') or 0))
        if key > best_key:
            best, best_key = src, key
    return best


class _Rejected(Exception):
    """豆包拒单(显式 REJECT_RE 命中 / 伪成功停滞兜底)——与登录墙/崩溃/超时区分开,
    上层据此换新会话重试。"""

    def __init__(self, text: str):
        super().__init__(text)
        self.text = text or ''


class _CaptchaBlocked(Exception):
    """九宫格验证码自动处理未通过(2026-10-28 问题2)——上层刷新页面重发换新题,
    重发额度(captcha_retries)用尽才最终失败。带 reason(每日配额/风控拦截/仍可见)。"""

    def __init__(self, reason: str):
        super().__init__(reason or 'captcha_unsolved')
        self.reason = reason or 'captcha_unsolved'


def _stall_has_product(dom: dict, type_: str) -> bool:
    """停滞判定里的"已有产物"检查(有产物就不算停滞, 交正常完成判据)。"""
    if type_ == 'video':
        # cards 也算: 生成中的视频卡片可能尚未渲染出 <video> 元素, 有卡片=受理生成中
        return bool(dom.get('videos') or dom.get('nowmBtnSelector') or dom.get('cards'))
    return bool(dom.get('images'))    # image: 与成功判据一致(任意图即走下载)


def _sketch_video_refs(pairs, params, tmpdir, tid, on_progress):
    """真人照处理(素绘): 豆包视频参考图里的真人转铅笔素描过人脸。

    从「视频专区-豆包」搬来的 image_sketch 策略: 只改字节, 不改图片顺序与
    @图片N 编号; 非人像 / 失败一律用原图。set_input_files 只收路径, 所以
    转换结果落到临时目录, 任务结束由 run() 统一清掉。
    """
    if not tmpdir or not pairs:
        return pairs
    mode = str((params or {}).get('portrait_stylize') or 'auto')
    if mode == 'off':
        return pairs
    out = []
    for i, (num, path) in enumerate(pairs):
        try:
            with open(path, 'rb') as fh:
                raw = fh.read()
            data, note = image_sketch.maybe_sketch(raw, mode, guest=True,
                                                   name=os.path.basename(path))
            if note:
                sketch_path = os.path.join(tmpdir, 'sketch_%d.png' % i)
                with open(sketch_path, 'wb') as fh:
                    fh.write(data)
                log_fn('任务 #%s %s' % (tid, note))
                if on_progress:
                    on_progress(note)
                out.append((num, sketch_path))
                continue
        except Exception as e:  # noqa: BLE001 风格化失败退回原图, 绝不毙单
            if e.__class__.__name__ == '_TaskCanceled':
                raise          # 用户取消: 别吞, 吞了取消就不生效了
            log_fn('任务 #%s 参考图真人照处理失败(用原图): %s' % (tid, str(e)[:120]))
        out.append((num, path))
    return out


def _click_stop_generation(page):
    """用户取消时真去豆包页面点「停止回答 / 停止生成」(能点就点, 点不到不拖累取消)。"""
    try:
        clicked = page.evaluate("""() => {
            const els = document.querySelectorAll('button, span, div, [role="button"]');
            for (const el of els) {
                if (el.childElementCount) continue;
                const t = ((el.innerText || '') + '').trim();
                if (t && t.length <= 12 && /^(停止回答|停止生成)$/.test(t)) {
                    el.click(); return 1;
                }
            }
            return 0;
        }""")
        if clicked:
            log_fn('用户取消: 已点击豆包「停止生成」')
            return True
    except Exception as e:  # noqa: BLE001 页面正在导航/崩溃时按没点到处理
        log_fn('用户取消: 点击停止生成失败(忽略): %s' % str(e)[:100])
    return False


def _check_cancel(page, tid):
    """在账号属主线程里检查取消标记并停掉豆包正在生成的对话。"""
    try:
        if queue_manager.is_canceled(tid):
            _click_stop_generation(page)
            raise queue_manager.TaskCanceled()
    except queue_manager.TaskCanceled:
        raise
    except Exception:  # noqa: BLE001 查标记失败不影响生成
        pass


def _attach_ref_image(page, path: str) -> bool:
    """把本地参考图挂到豆包输入区(test10 _attach_ref_image 精简版)。

    只走策略 A: set_input_files 到 input[type=file](accept 含图片特征优先)。
    关键是挂完必须真判 —— 豆包不认的文件类型 set_input_files 照样"成功",
    DOM 却毫无变化, 消息以纯文字发出(test10 2026-10-01 教训)。
    """
    # 判据(2026-11-29 加固): 主判据 = attachment_area 内的附件 chip 数增加;
    # 兜底判据 = 全页附件 chip 数增加 —— 豆包改版后附件 chip 可能不再挂在
    # attachment_area 里, 原来只看 area 会把"其实挂上了"判成失败 → 附件被丢弃,
    # 消息以纯文字发出(客户反馈: 提示词发了、素材没跟)。
    ref_chip_js = """() => {
        const area = document.querySelector('[data-testid="attachment_area"]');
        const sel = '[data-testid="attachment-image-card"],[data-testid="attachment_file_item"]';
        const inArea = area ? area.querySelectorAll(sel).length : -1;
        const all = document.querySelectorAll(sel).length;
        return {inArea: inArea, all: all};
    }"""
    baseline = -1
    baseline_all = -1
    try:
        _b = page.evaluate(ref_chip_js) or {}
        baseline = int(_b.get('inArea', -1))
        baseline_all = int(_b.get('all', -1))
    except Exception:  # noqa: BLE001
        baseline = -1
        baseline_all = -1
    inputs = page.locator('input[type="file"]')
    cnt = inputs.count()
    if cnt <= 0:                       # SPA 输入区未渲染完, 轮询等 10s(test10 任务293教训)
        deadline = time.time() + 10
        while time.time() < deadline:
            page.wait_for_timeout(500)
            cnt = inputs.count()
            if cnt > 0:
                break
    img_pat = ('image', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.heic')
    cands = []
    for i in range(cnt):
        try:
            acc = (inputs.nth(i).get_attribute('accept') or '').strip().lower()
        except Exception:  # noqa: BLE001
            acc = ''
        cands.append((i, 0 if any(k in acc for k in img_pat) else (2 if acc else 1)))
    cands.sort(key=lambda c: c[1])
    try:
        _fsize = os.path.getsize(path)
    except OSError:
        _fsize = -1
    log_fn('参考图开始挂载: %s (%s, 输入入口 %d 个)' % (os.path.basename(path),
          ('%.1fMB' % (_fsize / 1048576.0)) if _fsize >= 1048576 else '%dB' % _fsize, cnt))
    for i, _prio in cands:
        try:
            inputs.nth(i).set_input_files(path, timeout=6000)
        except Exception as e:  # noqa: BLE001
            log_fn('参考图 set_input_files idx=%d 失败: %s' % (i, str(e)[:120]))
            continue
        try:
            page.wait_for_function(
                """([base, baseAll]) => {
                    const sel = '[data-testid="attachment-image-card"],[data-testid="attachment_file_item"]';
                    const area = document.querySelector('[data-testid="attachment_area"]');
                    if (area && area.querySelectorAll(sel).length > base) return true;
                    // 兜底: 附件 chip 不在 area 里时, 全页计数增加也算挂上
                    return baseAll >= 0 && document.querySelectorAll(sel).length > baseAll;
                }""",
                arg=[baseline, baseline_all], timeout=8000)
            # 2026-10-31(日志增强): 挂载成功的量化证据(chip 计数基线→现值 + 用的哪个入口)
            try:
                _b2 = page.evaluate(ref_chip_js) or {}
                after = int(_b2.get('inArea', -1))
                after_all = int(_b2.get('all', -1))
            except Exception:  # noqa: BLE001
                after = -1
                after_all = -1
            try:
                _acc = (inputs.nth(i).get_attribute('accept') or '')[:40]
            except Exception:  # noqa: BLE001 取 accept 仅用于日志, 失败不回滚挂载结论
                _acc = '?'
            log_fn('参考图已挂载(chip area %d→%d 全页 %d→%d, 入口 idx=%d, accept=%s)'
                   % (baseline, after, baseline_all, after_all, i, _acc))
            return True
        except Exception:  # noqa: BLE001
            log_fn('参考图挂载后 chip 未出现(idx=%d), 换下一个入口' % i)
    return False


def _send_button_state(page) -> str:
    """发送键状态: 'ok' | 'disabled' | 'missing'(2026-11-03 首发失败修复)。

    编辑器里有字但发送键持续 disabled = SPA 水合竞态/模型没接上 —— 这状态
    老链路会白跑完整条发送链(按钮3s+等已发出6s+fill兜底8s+再等6s ≈ 23s)后
    整轮重试(实测首发 45.4s)。提前探出来就能原地自救。"""
    try:
        return page.evaluate(
            '() => { const b = document.querySelector(%s); if (!b) return "missing";'
            ' if (b.disabled || b.getAttribute("aria-disabled") === "true") return "disabled";'
            ' return "ok"; }' % json.dumps(selectors.SEND_BUTTON)) or 'missing'
    except Exception:  # noqa: BLE001 探测失败按老链路走, 不新增故障面
        return 'ok'


def _type_prompt(page, prompt: str):
    """输入框填充 + 发送。

    豆包新版 composer: 可见编辑器是 contenteditable(Lexical), textarea 只是隐藏伴生节点。
    实测: textarea fill / insert_text 只改外观不改编辑器内部模型 → 发送按钮点了也空发;
    逐字键盘事件(ce.type)才真正同步模型。发送优先点 [data-testid=send_button],
    失败回退 Enter; 全链路带"已发出"校验(bubbles/URL), 未发出再走 fill 兜底。

    ⚠️ 2026-10-31(用户实测 1.0.61, 视频提示词"一段段发出去"): ce.type 逐字打字遇到
    \\n 会按下 Enter —— 豆包编辑器里 Enter=发送, 1.0.61 新增的【成片质量】【生成方式】
    多行块(4 个换行)把一条消息切成 4~5 条碎片发出去, 豆包收到半截提示词, 于是连环
    "请把完整指令粘贴到视频生成入口"软拒。改用 CDP insert_text(等价粘贴, 不产生
    Enter keydown, 换行按换行入编辑器)为主路径; 编辑器没接到字再回退逐字 type
    (此时把换行压成单行, 保证只发一条)。

    ⚠️ 2026-11-03(用户慢机实测 1.0.68, 首条消息发送 45.4s): 刚开完的页面 SPA 尚在
    水合, insert_text 后编辑器有字但发送键一直 disabled → 整条发送链空跑 23s →
    整轮 goto 重试又 24s。现在: 点击聚焦后确认焦点真落在编辑器里; 发送键 disabled
    最多等 5s, 仍不行就"原地清空重打"(逐字路径必同步模型), 在同一次尝试内自救。
    """
    ce = page.locator(selectors.COMPOSER_CE).first
    # 2026-11-03 1.0.74 实测: 视频任务刚结束就在同会话发 chat, 残留浮层盖住
    # composer → 物理点击 8s 超时×2 → 整任务失败。进输入流程先清一轮弹窗。
    doubao_auth.dismiss_popups(page)
    try:
        ce.click(timeout=8000)
    except Exception as e:  # noqa: BLE001 遮挡自愈: 清浮层→再点→JS 直接抢焦点
        log_fn('composer 点击超时(疑似浮层遮挡), 清弹窗后重试: %s' % str(e)[:90])
        try:
            doubao_auth.dismiss_popups(page)
        except Exception:  # noqa: BLE001
            pass
        try:
            ce.click(timeout=5000)
        except Exception:  # noqa: BLE001 透明覆盖层拦 hit-test 点击永远无效 → focus 兜底
            log_fn('composer 仍点不中, JS 直接抢焦点(绕过遮挡)')
            page.evaluate('() => { const ce = document.querySelector(%s);'
                          ' if (ce) ce.focus(); }' % json.dumps(selectors.COMPOSER_CE))
    page.wait_for_timeout(200)
    # 焦点确认(2026-11-03): 刚水合的页面 .first contenteditable 可能被 SPA 重渲染
    # 顶掉, 字打进"野"节点 → 后面全链路白跑。焦点不在编辑器就补点一次。
    try:
        _focused = page.evaluate(
            '() => { const a = document.activeElement;'
            ' const ce = document.querySelector(%s);'
            ' return !!(a && ce && (a === ce || ce.contains(a))); }'
            % json.dumps(selectors.COMPOSER_CE))
        if not _focused:
            page.wait_for_timeout(300)
            ce.click(timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    typed = ''
    try:
        page.keyboard.insert_text(prompt)
        page.wait_for_timeout(500)
        typed = page.evaluate(
            '() => { const ce = document.querySelector(%s); return ce ? ((ce.innerText || ce.textContent || "") + "") : ""; }'
            % json.dumps(selectors.COMPOSER_CE))
    except Exception as e:  # noqa: BLE001
        log_fn('insert_text 输入异常(回退逐字): %s' % str(e)[:90])
    if len(typed.strip()) < max(8, len(prompt) // 2):
        # 编辑器没接到(旧版编辑器/异常) → 回退逐字键盘, 但必须压成单行防碎片发送
        single = prompt.replace('\r', '').replace('\n\n', '。').replace('\n', '，')
        log_fn('insert_text 未生效(editor=%d字), 回退逐字 type(单行 %d 字)'
               % (len(typed.strip()), len(single)))
        ce.click(timeout=8000)
        page.wait_for_timeout(200)
        ce.type(single, delay=15)
    page.wait_for_timeout(400)
    # 发送键 disabled 闸(2026-11-03 首发失败修复): 最多等 5s; 仍 disabled 说明
    # 编辑器模型没接上(SPA 水合竞态) —— 原地清空重打一遍(逐字, 必同步模型),
    # 不再放任空跑完整条发送链后整轮重试。
    if _send_button_state(page) == 'disabled':
        _deadline = time.time() + 5
        while time.time() < _deadline and _send_button_state(page) == 'disabled':
            page.wait_for_timeout(400)
        if _send_button_state(page) == 'disabled':
            log_fn('发送键持续 disabled, 原地清空重打一遍(逐字, 模型同步路径)')
            try:
                _single = prompt.replace('\r', '').replace('\n\n', '。').replace('\n', '，')
                ce.click(timeout=5000)
                page.keyboard.press('Control+A')
                page.keyboard.press('Delete')
                page.wait_for_timeout(200)
                ce.type(_single, delay=12)
                page.wait_for_timeout(400)
            except Exception as e:  # noqa: BLE001 原地自救失败交整轮重试兜底
                log_fn('原地重打失败(交整轮重试): %s' % str(e)[:90])
    if _click_send(page):
        return
    # 兜底 1: test10 同款 textarea fill 路径
    try:
        ta = page.locator(selectors.INPUT_TEXTAREA).first
        if not ta.is_visible(timeout=2000):
            ta = page.locator('textarea').first
        ta.fill(prompt, timeout=8000)
        page.wait_for_timeout(300)
        page.keyboard.press('Enter')
        if _wait_sent(page):
            return
    except Exception:  # noqa: BLE001
        pass
    raise RuntimeError('消息发送失败(按钮/Enter/fill 全链路未生效)')


def _click_send(page) -> bool:
    try:
        page.locator(selectors.SEND_BUTTON).first.click(timeout=3000)
    except Exception:  # noqa: BLE001 按钮缺失/被遮挡 → 回车兜底
        page.keyboard.press('Enter')
    return _wait_sent(page)


def _wait_sent(page, tries: int = 6) -> bool:
    """发送校验: URL 进入会话或出现消息气泡(空发时两者都不会出现)。"""
    for _ in range(tries):
        page.wait_for_timeout(1000)
        try:
            st = page.evaluate(selectors.SENT_STATE_JS)
            if st.get('inConv') or (st.get('bubbles') or 0) > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _alive(page) -> bool:
    try:
        page.evaluate('1')
        return True
    except Exception:  # noqa: BLE001
        return False


_CONFIRM_BTN_SPECIFIC = ('确认生成', '立即生成', '开始生成', '确认并生成', '继续生成', '生成视频')
_CONFIRM_BTN_GENERIC = ('确认', '确定')
_PCARD_ESCALATE_S = 25         # 确认卡(参数确认卡/免责卡)文案原样不动到该秒数 → js 合成事件升级真实鼠标点击

# 2026-11-23(任务#1 参数确认卡 180s 不受理事故): 客户日志实锤 —— js 合成 pointer 序列
# 每轮都"点中"却连续 3 个会话 6×180s 纹丝不动, 豆包新版确认卡(Radix 系)只信任
# isTrusted=true 的真实输入设备事件, 合成事件被 React 合成层丢弃。修复:
# - 点击函数不再返回 bool, 改返回详情 dict(按钮文本/标签/坐标/派发方式), 轮询日志
#   直接可读"点到了哪个按钮、用什么方式、第几次";
# - mode='locate' 只定位不点击 → Python 侧 page.mouse 走 CDP 真实鼠标轨迹(可信事件);
# - mode='js' 保留原合成事件序列(pointerover→down→focus→up→click, 2026-11-21 修复),
#   老版本豆包卡仍适用 —— 默认 js, 停滞 25s 后升级 mouse, 渐进降级不破坏已验证链路。

_CLICK_CONFIRM_JS = r"""(cand) => {
    const spec = cand.spec, gen = cand.gen, mode = cand.mode;
    const chrome = (el) => !!el.closest(
        '[class*="chat_input"],[class*="composer"],[class*="input_editor"],'
        + '[class*="send"],[class*="sidebar"],[class*="recommend"],[class*="toolbar"]');
    const isInteractive = (el) => el.tagName === 'BUTTON' || el.tagName === 'A'
        || el.tagName === 'INPUT' || el.getAttribute('role') === 'button';
    let best = null, bestRank = 999, bestInter = false;
    for (const el of document.querySelectorAll('button, a, [role="button"], div, span, p')) {
        const t = (el.innerText || '').replace(/\s+/g, '');
        if (!t || t.length > 8 || chrome(el)) continue;
        let rank = spec.indexOf(t);
        if (rank < 0) {
            const gi = gen.indexOf(t);
            if (gi >= 0) rank = 100 + gi;
        }
        if (rank < 0) continue;
        const inter = isInteractive(el);
        if (rank < bestRank || (rank === bestRank
                && ((inter && !bestInter) || inter === bestInter))) {
            bestRank = rank; best = el; bestInter = inter;
        }
    }
    if (!best) return {found: false};
    if (!isInteractive(best)) {
        const inner = best.querySelector('button,[role="button"],a,input');
        if (inner) { best = inner; }
    }
    try { best.scrollIntoView({block: 'center'}); } catch (e) {}
    const r = best.getBoundingClientRect();
    const info = {
        found: true,
        text: (best.innerText || '').trim().slice(0, 20),
        tag: (best.tagName || '').toLowerCase(),
        role: best.getAttribute('role') || '',
        x: Math.round(r.left + r.width / 2),
        y: Math.round(r.top + r.height / 2),
        w: Math.round(r.width), h: Math.round(r.height)
    };
    if (mode === 'locate') return info;   // 真实点击由 Python page.mouse 完成
    const win = best.ownerDocument.defaultView || window;
    const PE = win.PointerEvent || PointerEvent;
    const cx = info.x, cy = info.y;
    const opts = (type, buttons) => ({
        bubbles: true, cancelable: true, composed: true, view: win,
        pointerId: 1, pointerType: 'mouse', isPrimary: true,
        clientX: cx, clientY: cy, button: 0, buttons: buttons
    });
    try {
        best.dispatchEvent(new PE('pointerover', opts('pointerover', 0)));
        best.dispatchEvent(new PE('pointerenter', opts('pointerenter', 0)));
        best.dispatchEvent(new PE('pointerdown', opts('pointerdown', 1)));
        best.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true, composed: true, view: win, clientX: cx, clientY: cy, button: 0, buttons: 1}));
        try { best.focus({preventScroll: true}); } catch (e) {}
        best.dispatchEvent(new PE('pointerup', opts('pointerup', 0)));
        best.dispatchEvent(new MouseEvent('mouseup', {bubbles: true, cancelable: true, composed: true, view: win, clientX: cx, clientY: cy, button: 0, buttons: 0}));
        best.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, composed: true, view: win, clientX: cx, clientY: cy, button: 0, buttons: 0}));
    } catch (e) {
        best.click();
    }
    return info;
}"""


def _click_confirm_generate(page, mode: str = 'js') -> dict:
    """点对话流里的确认类按钮(有则点无则跳), 返回点击详情 dict。

    返回: {'hit': bool, 'text': 按钮文本, 'tag': 标签, 'x'/'y': 视口坐标,
          'mode': 'js'|'mouse'}; 没找到/异常时 {'hit': False, ...}。
    mode='js' 合成事件序列(默认, 2026-11-21 起验证有效); mode='mouse' 先 locate
    再 page.mouse 真实点击(isTrusted=true), 失败自动回退 js 合成事件。

    2026-11-19(任务#42 参数确认卡事故): 老版只认精确文本「确认生成」(test10 免责卡),
    豆包"视频生成参数确认"卡的按钮(「立即生成」等)全漏 → 回文字又无效(撤卡挂起/
    转软拒单) → 连环换会话烧额度。现扩为候选文本族:
    - 特定文案(确认生成/立即生成/开始生成/确认并生成/继续生成/生成视频): 全页面找;
    - 泛化文案(确认/确定): 必须不在输入区/侧栏等 UI 容器内(防误点弹窗与工具条)。

    2026-11-21(免责卡点击无效事故, 借鉴 JingpinAI cdpClick): 候选取交互元素必胜
    div/span/p, 同档取文档序最后(最新一张卡), 非交互包裹下钻找真实按钮 —— 细节见
    模块顶部 _CLICK_CONFIRM_JS 注释。
    """
    payload = {'spec': list(_CONFIRM_BTN_SPECIFIC), 'gen': list(_CONFIRM_BTN_GENERIC)}
    try:
        if mode == 'mouse':
            info = page.evaluate(_CLICK_CONFIRM_JS, dict(payload, mode='locate')) or {}
            if not info.get('found'):
                return {'hit': False, 'mode': 'mouse'}
            try:
                page.mouse.move(info['x'], info['y'])
                page.wait_for_timeout(50)
                page.mouse.down()
                page.wait_for_timeout(40)
                page.mouse.up()
                info = dict(info)
                info.update(hit=True, mode='mouse')
                return info
            except Exception:  # noqa: BLE001 真实点击失败(元素移位/被遮挡)回退合成事件
                mode = 'js'
        info = page.evaluate(_CLICK_CONFIRM_JS, dict(payload, mode='click')) or {}
        info = dict(info)
        info['hit'] = bool(info.get('found'))
        info['mode'] = 'js'
        return info
    except Exception:  # noqa: BLE001 按钮点不到不致命, 走回文字/等待窗兜底
        return {'hit': False, 'mode': mode}


_OVERLAY_TOAST_JS = r"""() => {
    const seen = [];
    const push = (t) => {
        t = (t || '').replace(/\s+/g, ' ').trim();
        if (t && t.length <= 200 && seen.indexOf(t) < 0) seen.push(t);
    };
    const sel = '[role="alert"], [class*="toast"], [class*="Toast"], [class*="notice"],'
        + ' [class*="Notice"], [class*="snackbar"], [class*="Snackbar"], [class*="message"],'
        + ' [class*="Message"], [class*="popup"], [class*="Popup"]';
    for (const el of document.querySelectorAll(sel)) {
        const st = getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') continue;
        // 只收悬浮层(toast 提示必然浮在文档流之上), 排除聊天消息流里的同名 class
        if (st.position !== 'fixed' && st.position !== 'absolute'
                && el.getAttribute('role') !== 'alert') continue;
        const r = el.getBoundingClientRect();
        if (r.width < 8 || r.height < 8) continue;
        push(el.innerText);
    }
    return seen.slice(0, 8);
}"""


def _scan_overlay_toast(page) -> list:
    """扫页面悬浮层 toast/提示(额度不足/风控告警常以 toast 呈现, lastText 看不到)。

    2026-11-23 参数卡停滞诊断用: 确认按钮点了 N 次不受理时, 先看页面有没有豆包
    自己弹的错误浮层 —— 有则按浮层文案快速定性(额度/违规终态), 别傻等 180s×3。"""
    try:
        return [t for t in (page.evaluate(_OVERLAY_TOAST_JS) or []) if t]
    except Exception:  # noqa: BLE001 浮层扫描失败不影响主流程
        return []


def _find_key(obj, key: str):
    """递归找 key(test10 _walk_node 精简版, 只为抽 conversation_id)。"""
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], (str, int)) and obj[key]:
            return obj[key]
        for v in obj.values():
            got = _find_key(v, key)
            if got:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = _find_key(v, key)
            if got:
                return got
    elif isinstance(obj, str):
        m = re.search(r'"%s"\s*:\s*"?(\d{8,})' % key, obj)
        if m:
            return m.group(1)
    return None

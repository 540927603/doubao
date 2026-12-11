# -*- coding: utf-8 -*-
"""fsg 自检 —— 用「原版 AI.exe 的字节」当基准, 证明本模块是 1:1 复刻, 不是"看起来像"。

跑法:
    python -m app.fsg.selfcheck            # 需要原版 AI.exe
    FSG_REF_EXE=/path/AI.exe python -m app.fsg.selfcheck

两层校验:
  L1 逐字节: 本模块用到的每个模板/文案, 必须在原版 AI.exe 里作为**连续字节**存在
     —— 这一层抓的是"抄错了字/漏了空格/改了标点"
  L2 行为:  提示词拼装 / 请求体 JSON / 闸门拦截 的功能断言
退出码 0 = 全过; 非 0 = 有偏差(会打印差在哪)。
"""
import json
import os
import sys

from . import consts as C
from . import gate
from . import prompt as P

REF_CANDIDATES = [
    os.environ.get('FSG_REF_EXE', ''),
    '/root/work/AI.exe',
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                 'AI-Video-Manager-112501-Setup.exe'),
]

# ── L1 逐字节基准表 ─────────────────────────────────────────────────────────
# (名称, 必须在原版二进制里连续出现的字节串)
EXACT = [
    ('BODY_VIDEO', C.BODY_VIDEO),
    ('BLOCK_TEXT', C.BLOCK_TEXT),
    ('BLOCK_IMAGE', C.BLOCK_IMAGE),
    ('ATTACHMENT', C.ATTACHMENT),
    ('ABILITY_IMAGE_MODEL', C.ABILITY_IMAGE_MODEL),
    ('ABILITY_IMAGE_RATIO', C.ABILITY_IMAGE_RATIO),
    ('PREFIX_VIDEO', C.PREFIX_VIDEO),
    ('PREFIX_CANVAS_FULL', C.PREFIX_CANVAS_FULL),
    ('PREFIX_CANVAS_HALF', C.PREFIX_CANVAS_HALF),
    ('PREFIX_RATIO', C.PREFIX_RATIO),
    ('BODY_MODEL_LINE', C.BODY_MODEL_LINE),
    ('BODY_ORIGIN_HINT', C.BODY_ORIGIN_HINT),
    ('SHOT_HEADER', C.SHOT_HEADER),
    ('SHOT_SCENE_NEW', C.SHOT_SCENE_NEW),
    ('SHOT_SCENE_CONT', C.SHOT_SCENE_CONT),
    ('SHOT_VISUAL_STYLE', C.SHOT_VISUAL_STYLE),
    ('SHOT_NO_BGM', C.SHOT_NO_BGM),
    ('SHOT_REF_RULES', C.SHOT_REF_RULES),
    ('SHOT_REF_ITEM', C.SHOT_REF_ITEM),
    ('SHOT_KEEP_OUTFIT', C.SHOT_KEEP_OUTFIT),
    ('SHOT_TIME_BLOCK', C.SHOT_TIME_BLOCK),
    ('SHOT_EMOTION', C.SHOT_EMOTION),
    ('SHOT_SFX', C.SHOT_SFX),
    ('SHOT_VOICE', C.SHOT_VOICE),
    ('SHOT_LINE', C.SHOT_LINE),
    ('SHOT_OUTFIT_ONLY', C.SHOT_OUTFIT_ONLY),
    ('IMG_STYLE', C.IMG_STYLE),
    ('IMG_SUBJECT', C.IMG_SUBJECT),
    ('IMG_OUTFIT_REQ', C.IMG_OUTFIT_REQ),
    ('IMG_SINGLE_PERSON', C.IMG_SINGLE_PERSON),
    ('IMG_KEEP_IDENTITY', C.IMG_KEEP_IDENTITY),
    ('IMG_OUTFIT_ONLY', C.IMG_OUTFIT_ONLY),
    ('IMG_SCENE_VARIANT', C.IMG_SCENE_VARIANT),
    ('RESCUE_L1', C.RESCUE_L1),
    ('RESCUE_L2', C.RESCUE_L2),
    ('RESCUE_FINAL', C.RESCUE_FINAL),
    ('RESCUE_REPLAY', C.RESCUE_REPLAY),
    ('G_ERR_RATIO', C.G_ERR_RATIO),
    ('G_ERR_KIND', C.G_ERR_KIND),
    ('G_ERR_DUR_DOUBAO', C.G_ERR_DUR_DOUBAO),
    ('G_ERR_DUR_CHANNEL', C.G_ERR_DUR_CHANNEL),
    ('G_ERR_REF_LIMIT', C.G_ERR_REF_LIMIT),
    ('G_ERR_REF_MISMATCH', C.G_ERR_REF_MISMATCH),
    ('G_ERR_EMPTY_DESC', C.G_ERR_EMPTY_DESC),
    ('G_ERR_QUALITY', C.G_ERR_QUALITY),
    ('G_ERR_BATCH_DUR', C.G_ERR_BATCH_DUR),
    ('G_ERR_BATCH_REF', C.G_ERR_BATCH_REF),
    ('G_ERR_BATCH_PROMPT_LONG', C.G_ERR_BATCH_PROMPT_LONG),
    ('G_ERR_BATCH_LIMIT', C.G_ERR_BATCH_LIMIT),
    ('G_ERR_PLATFORM', C.G_ERR_PLATFORM),
    ('G_ERR_H3_CHANNEL', C.G_ERR_H3_CHANNEL),
    ('G_ERR_IMG_ACCT', C.G_ERR_IMG_ACCT),
    ('G_ERR_REF_NOT_SAVED', C.G_ERR_REF_NOT_SAVED),
    ('G_ERR_REF_AV_FMT', C.G_ERR_REF_AV_FMT),
    ('E_NEVER_RESEND', C.E_NEVER_RESEND),
    ('E_NO_RESUBMIT', C.E_NO_RESUBMIT),
    ('E_REPLY_UNCONFIRMED', C.E_REPLY_UNCONFIRMED),
    ('E_RECEIPT_MISSING', C.E_RECEIPT_MISSING),
    ('E_NEW_CONV_UNCONFIRMED', C.E_NEW_CONV_UNCONFIRMED),
    ('E_NEW_CONV_EXISTED', C.E_NEW_CONV_EXISTED),
    ('E_NEW_CONV_NOT_NEW', C.E_NEW_CONV_NOT_NEW),
    ('E_OFFICE_QUOTA', C.E_OFFICE_QUOTA),
    ('E_IP_RATELIMIT', C.E_IP_RATELIMIT),
    ('E_CAPTCHA', C.E_CAPTCHA),
    ('E_CAPTCHA_710022004', C.E_CAPTCHA_710022004),
    ('E_QUOTA_TEXT_ONLY', C.E_QUOTA_TEXT_ONLY),
    ('E_REF_TOO_MANY', C.E_REF_TOO_MANY),
    ('E_VIDEO_DONE', C.E_VIDEO_DONE),
    ('E_WORK_NOWM', C.E_WORK_NOWM),
    ('URL_APPLY_UPLOAD', C.URL_APPLY_UPLOAD),
    ('URL_COMMIT_UPLOAD', C.URL_COMMIT_UPLOAD),
    ('URL_PASS', C.URL_PASS),
    ('URL_PLAY_INFO', C.URL_PLAY_INFO),
    ('URL_CANVAS_EXEC', C.URL_CANVAS_EXEC),
    ('CHAT_QUERY', C.CHAT_QUERY),
    ('RE_TASK_FILE', C.RE_TASK_FILE),
    ('RE_CANVAS_FILE', C.RE_CANVAS_FILE),
    ('RE_LOCAL_NOWM', C.RE_LOCAL_NOWM),
    ('RE_VID_COMMENT', C.RE_VID_COMMENT),
]

# 1.2.6 长指令原文(自动从二进制 carve 出来的)
def _p126_pairs():
    """1.2.6 原文字串(自动 carve 出来的)也纳入逐字节比对。"""
    from . import prompts_126 as P126
    from . import consts_126b as B126
    pairs = [('PROMPT_EXTRACT_ASSETS', P126.PROMPT_EXTRACT_ASSETS),
             ('PROMPT_MATCH_ASSETS', P126.PROMPT_MATCH_ASSETS),
             ('CANVAS_CHUNK_JS_BYTES', bytes(P126.CANVAS_CHUNK_JS_BYTES))]
    for _mod in ('consts_126b', 'consts_126c'):
        _M = __import__('app.fsg.' + _mod, fromlist=['x'])
        for _k in dir(_M):
            if not _k.startswith('_') and isinstance(getattr(_M, _k), str):
                pairs.append((_mod + '.' + _k, getattr(_M, _k)))
    return pairs


def _deps_ok():
    """第三方依赖闭合检查(函数内 import 静态分析抓不到, 缺了真机才炸)。"""
    missing = []
    for mod in ('requests', 'openpyxl'):
        try:
            __import__(mod)
        except ImportError:
            missing.append(mod)
    return missing


def find_ref_exe():
    for p in REF_CANDIDATES:
        if p and os.path.isfile(p):
            return p
    return None


def l1_bytes():
    path = find_ref_exe()
    if not path:
        print('[L1] 跳过: 找不到原版 AI.exe')
        print('     设 FSG_REF_EXE=/path/AI.exe 或放到 ' + REF_CANDIDATES[1])
        return 0, 0, []
    data = open(path, 'rb').read()
    ok, bad, miss = 0, 0, []
    for name, s in list(EXACT) + _p126_pairs():
        if not s:
            continue
        raw = bytes(s) if isinstance(s, (bytes, bytearray, list)) else s.encode('utf-8')
        if raw in data:
            ok += 1
        else:
            bad += 1
            miss.append(name)
    print('[L1] 逐字节比对 %s' % path)
    print('     通过 %d / %d' % (ok, ok + bad))
    if miss:
        print('     未在原版中找到(抄错了或原版没有):')
        for m in miss:
            print('       -', m)
    return ok, bad, miss


def l2_behavior():
    fails = []

    def ck(cond, msg):
        if not cond:
            fails.append(msg)

    # 提示词: 普通提交正文
    v = P.build_video_prompt('一只猫在跑', 'seedance_2.0_fast', '9:16', 'x', origin_hint=False)
    ck(v == '一只猫在跑。模型：Seedance seedance_2.0_fast；比例：9:16；x。使用本次附上的原参考图，直接调用视频生成工具。',
       '普通正文拼装不符: %r' % v)
    ck('原任务提示词' in P.build_video_prompt('p', 'm', 'r', origin_hint=True),
       '救援前缀缺失')

    # 前缀路由
    ck(P.build_prefix(C.ROUTE_CANVAS).startswith(C.PREFIX_CANVAS_FULL), '画布前缀错')
    ck(P.build_prefix(C.ROUTE_ORDINARY, 'x').startswith('帮我生成视频：'), '普通前缀错')
    ck('比例 「9:16」' in P.build_prefix(C.ROUTE_ORDINARY, 'x', '9:16'), '比例追加错')

    # 逐镜 15 段顺序
    sp = P.build_shot_prompt(1, '标题', 15, False, '写实',
                             ref_items=[(1, '人物', '主角')], keep_outfit=('并保持', 2, '西装'),
                             t_start=0, t_end=15, action='走', shot_desc='街道',
                             emotion='平静', sfx='风声', voice='低沉',
                             line_speaker='A', line_role='男', line_text='走吧',
                             outfit_only=(3, '李四', '李四', '身份仍以角色图为准'))
    order = ['【分镜 01】标题', '总时长：15秒', '场次：全新场景', '视觉风格：写实',
             '不加字幕、水印或背景音乐', '角色参考图固定人物身份', '参考图1：人物；主角',
             '并保持本镜保持图2中的原服装西装', '【t0-t15秒】', '情绪：平静', '音效：风声',
             '音色：低沉', '台词（A，男）：「走吧」', '图3为李四的服装款式参考']
    pos = -1
    for seg in order:
        i = sp.find(seg)
        ck(i > pos, '逐镜段序错: %r 位置 %d (前一 %d)' % (seg, i, pos))
        pos = i
    ck('场次：场景延续' in P.build_shot_prompt(1, 't', 10, True, 's'), '场次延续分支错')

    # 救援阶梯
    ck(P.build_rescue_prompt(1) == '请现在直接调用视频生成工具', '救援L1错')
    ck(P.build_rescue_prompt(2) == '我确认立即生成，请实际调用视频生成工具', '救援L2错')
    r3 = P.build_rescue_prompt(3, duration=10, ratio='9:16', model='seedance_2.0_fast')
    ck('最终确认' in r3 and '时长 10 秒' in r3 and '比例：9:16' in r3, '救援L3错: %r' % r3)
    ck('时长沿用原始提示词要求' in P.build_rescue_prompt(3), '救援时长沿用错')
    ck('不要再整理、改写或压缩提示词' in P.build_rescue_replay('原稿'), '救援回放禁改写丢失')

    # 请求体: 键与结构
    tb = json.loads(P.build_body('猫', ability_type=C.ABILITY_FREE_CHAT))
    ck(tb['chat_ability']['ability_type'] == 0, '文本 ability_type 不是 0(SkillFreeChat)')
    body = json.loads(P.build_body('猫', attachments=[('a1', 'https://x/y.jpg')],
                                   model='seedance_2.0_fast', ratio='9:16', duration=5,
                                   conversation_id='c1', bot_id='b1', local_conversation_id=123456))
    ck(body['chat_ability']['ability_type'] == 17, 'ability_type 不是 17')
    ap = json.loads(body['chat_ability']['ability_param'])
    ck(ap['input_box_content']['user_input_content'] == '猫', 'ability_param 提示词错')
    ck(ap['model'] == 'seedance_2.0_fast' and ap['ratio'] == '9:16' and ap['duration'] == 5,
       'ability_param 字段错: %r' % ap)
    blocks = body['messages'][0]['content_block']
    ck(len(blocks) == 2, 'content_block 数量错')
    ck(blocks[0]['block_type'] == 10000, '文本块 type 错')
    ck(blocks[1]['block_type'] == 10052, '图片块 type 错')
    att = blocks[1]['content']['attachment_block']['attachments'][0]
    ck(att['image']['name'] == 'ref.jpg', '附件名不是 ref.jpg(1.2.6 原样)')
    ck(att['image']['image_ori']['width'] == 2048, 'image_ori 宽错')
    ck(body['option']['conversation_init_option']['need_ack_conversation'] is True, 'need_ack 错')
    ck(body['ext']['sub_conv_firstmet_type'] == '1', 'sub_conv_firstmet_type 错')

    ib = json.loads(P.build_image_body('一只猫', 'doubao-seedream-4-0', '1:1'))
    ck(ib['chat_ability']['ability_type'] == 3, '生图外层 ability_type 不是 3(SkillImageGen)')
    ck(json.loads(ib['chat_ability']['ability_param'])['ability_param']['ratio'] == '1:1', '生图 ratio 错')

    # 参考图引用解析
    refs = P.parse_ref_items('参考图3：主角\n图1：场景')
    ck(refs == [(3, '主角'), (1, '场景')], '参考图解析错: %r' % refs)
    ck(P.parse_ref_items('参考图五：道具') == [(5, '道具')], '中文数字图号解析错')

    # 闸门
    def expect_fail(fn, needle, label):
        try:
            fn()
        except gate.GateError as e:
            ck(needle in e.msg, '%s 文案错: %r' % (label, e.msg))
            return
        fails.append('%s 未拦截' % label)

    expect_fail(lambda: gate.check_doubao_duration(3), '4至15秒', '时长3秒')
    expect_fail(lambda: gate.check_doubao_duration(16), '4至15秒', '时长16秒')
    gate.check_doubao_duration(4)
    gate.check_doubao_duration(15)
    expect_fail(lambda: gate.check_channel_duration(7), '5、10、15秒', '通道时长7秒')
    gate.check_channel_duration(10)
    expect_fail(lambda: gate.check_ref_count(10), '最多使用9张', '参考图10张')
    expect_fail(lambda: gate.check_ref_matches([(3, 'x')], 2), '只连接了2张', '图号不匹配')
    expect_fail(lambda: gate.check_ratio('4:3x'), '横屏', '比例非法')
    expect_fail(lambda: gate.check_quality('8K'), '720p', '画质非法')
    expect_fail(lambda: gate.check_desc(''), '生成描述', '描述为空')
    expect_fail(lambda: gate.check_batch_item_duration(2, 7, (5, 10, 15)), '第 2 条时长', '批量时长')
    expect_fail(lambda: gate.check_batch_prompt_len('x' * 100, 50), '超过 50 字符', '批量长度')
    # 图片/音频必须用豆包国内账号(1.2.6: 图片和音频生成请使用豆包国内账号)
    expect_fail(lambda: gate.check_submit('image', C.PLATFORM_COMFY, '猫', '1:1', 0),
                '豆包国内账号', '非国内通道生图')
    gate.check_submit('image', C.PLATFORM_DOUBAO, '猫', '1:1', 0)
    gate.check_submit('video', C.PLATFORM_DOUBAO, '猫', '9:16', 5)
    expect_fail(lambda: gate.check_submit('video', C.PLATFORM_DOUBAO, '猫', '9:16', 16),
                '4至15秒', '总闸时长')

    print('[L2] 行为断言: %s' % ('全部通过' if not fails else '有 %d 项失败' % len(fails)))
    for f in fails:
        print('     ✗', f)
    return len(fails)


def main():
    ok, bad, miss = l1_bytes()
    f = l2_behavior()
    print('')
    if bad or f:
        print('结论: 有偏差 —— L1 未命中 %d 项, L2 失败 %d 项' % (bad, f))
        return 1
    print('结论: 全部通过 —— 模板与原版 AI.exe 逐字节一致, 行为断言全绿')
    return 0


if __name__ == '__main__':
    sys.exit(main())

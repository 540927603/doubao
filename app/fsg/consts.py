# -*- coding: utf-8 -*-
"""fsg 常量表 —— 全部从 AI视频管家 1.2.6 (build 2026112645) 的 AI.exe 静态提取, 逐字照抄。

来源: AI.exe sha256 80b9ae21e859c01ef37d338429c3aa5668239e7b16867194fca2c4a9f7a631e9
提取手段: .pdata 逐函数反汇编 → 字符串字面量有序序列 (func_strings.json, 7153 函数 / 1060 含中文)

本文件是"1:1 复刻"的唯一事实来源。任何改动都要能对回二进制里的原串。
未在本文件出现的字符串 = 二进制里没有 = 不许自己发明。
"""

# ── 平台标识 ────────────────────────────────────────────────────────────────
PLATFORM_DOUBAO = 1          # 豆包国内
PLATFORM_DOLA = 4            # Dola 国际(本模块不实现)
PLATFORM_COMFY = 5           # 本地 ComfyUI

# ── 域名/端点 ───────────────────────────────────────────────────────────────
HOST = 'www.doubao.com'
ORIGIN = 'https://www.doubao.com'
URL_CHAT = 'https://www.doubao.com/chat/'
URL_PASS = 'https://www.doubao.com/passport/account/info/v2/?aid=497858'
URL_WEBID = 'https://mcs.doubao.com/webidwebid'
URL_CDN = 'https://lf-flow-web-cdn.doubao.com'
HOST_RMC = 'https://rmc.bytedance.com'

URL_APPLY_UPLOAD = ('https://www.doubao.com/top/v1?Action=ApplyImageUpload&Version=2018-08-01'
                     '&ServiceId=%s&NeedFallback=true&FileSize=%d&FileExtension=%s&s=w0dx1js0hr')
URL_COMMIT_UPLOAD = ('https://www.doubao.com/top/v1?Action=CommitImageUpload&Version=2018-08-01'
                     '&ServiceId=%s')
URL_ALICE_SIGN = '/alice/resource/v2/sign_url'
URL_ALICE_PREPARE = '/alice/resource/prepare_upload'
URL_ALICE_REGISTER = '/alice/resource/register'
# 素材授权确认(1.2.6 的 AGWUploadAskHumanResult 走的就是这个端点;
# 从原版 AI.exe 抠出来的, 见 PROTOCOL.md §11.1)
URL_ALICE_ASK_HUMAN = '/alice/office/tool_local/upload_ask_human_result'
# 动作栏配置(office/creation 两个 action 的入口; 原版用来选办公通道)
URL_ALICE_ACTION_BAR = '/alice/slot/action_bar_v3/get_item_conf'
URL_PLAY_INFO = ('https://www.doubao.com/samantha/media/get_play_info?aid=497858&device_platform=web'
                 '&samantha_web=1&use-olympus-account=1&version_code=20800&pkg_type=release_version')
URL_CANVAS_EXEC = 'https://www.doubao.com/creativity/canvas_workspace/tool/exec'
URL_CANVAS_DOC_GET = '/creativity/canvas_workspace/doc/get'
URL_CANVAS_DOC_CREATE = '/creativity/canvas_workspace/doc/create'
URL_CANVAS_DOC_ACTIONS = '/creativity/canvas_workspace/doc/actions'
URL_CANVAS_USERCFG_GET = '/creativity/user_config/get'
URL_CANVAS_USERCFG_SET = '/creativity/user_config/set'
URL_CANVAS_NO_WATERMARK = '/creativity/resource/get_without_watermark'

# /chat/completion 的 query —— 两版并存
# CHAT_QUERY      : 1.2.6 原版, 逐字照抄(自检拿它做字节比对)
# CHAT_QUERY_LIVE : 按豆包前端 chat.js 补齐后的实测版(2026-12-03)
#   chat.js 逐字: language / device_platform / doubao_device_platform / aid / os /
#   real_aid / pkg_type / device_id / pc_version / doubao_pc_version / web_id /
#   tea_uuid / region / sys_region / samantha_web / web_platform / use-olympus-account /
#   version_code / web_tab_id (+fp)
CHAT_QUERY = ('aid=%s&device_id=%s&device_platform=web&fp=%s&language=zh'
               '&pc_version=%s&pkg_type=release_version&real_aid=%s&region=CN&samantha_web=1'
               '&sys_region=CN&tea_uuid=%s&use-olympus-account=1&version_code=20800'
               '&web_id=%s&web_platform=browser&web_tab_id=%s')

CHAT_QUERY_LIVE = ('language=%s&device_platform=web&doubao_device_platform=web&aid=%s&os=%s'
                   '&real_aid=%s&pkg_type=%s&device_id=%s&pc_version=%s&doubao_pc_version=%s'
                   '&web_id=%s&tea_uuid=%s&region=%s&sys_region=%s&samantha_web=1'
                   '&web_platform=%s&use-olympus-account=1&version_code=%s&web_tab_id=%s&fp=%s')

# ability_type 语义(豆包前端枚举, 2026-12-03 实测)
ABILITY_FREE_CHAT = 0        # SkillFreeChat      普通文本对话
ABILITY_IMAGE_GEN = 3        # SkillImageGen      生图
ABILITY_VIDEO_GEN = 17       # SkillVideoGeneration 视频生成
# ⚠ 1.2.6 的 body 模板里外层 ability_type=3 是**生图**, 不是普通文本。

# 豆包网页版本伪装(pc_version), 二进制里出现过的三个
PC_VERSIONS = ('3.21.6', '3.39.2', '3.46.5')
VERSION_CODE = '20800'
PKG_TYPE = 'release_version'
USE_OLYMPUS = '1'
AID = '497858'

UA_CHROME = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
             '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
REFERER_CHAT = 'https://www.doubao.com'

# ── 请求头 ──────────────────────────────────────────────────────────────────
HDR_AGW = 'agw-js-conv'                  # 值恒为 'str'
HDR_AGW_VAL = 'str'
HDR_CSRF = 'x-tt-passport-csrf-token'     # 值取 passport_csrf_token cookie
HDR_LOGID = 'x-tt-logid'                 # 响应头, 回执溯源

# ── 请求体模板(逐字) ───────────────────────────────────────────────────────
# 视频生成: chat_ability.ability_type = 17
BODY_VIDEO = (
    '{"client_meta":{"local_conversation_id":"local_%d","conversation_id":"%s","bot_id":"%s",'
    '"last_section_id":"","last_message_index":null},'
    '"messages":[{"local_message_id":"%s","content_block":[%s],"message_status":0}],'
    '"option":{"send_message_scene":"","create_time_ms":%d,"collect_id":"","is_audio":false,'
    '"answer_with_suggest":false,"tts_switch":false,"need_deep_think":0,'
    '"click_clear_context":false,"from_suggest":false,"is_regen":false,"is_replace":false,'
    '"disable_sse_cache":false,"select_text_action":"","resend_for_regen":false,"scene_type":0,'
    '"unique_key":"%s","start_seq":0,"need_create_conversation":%s,'
    '"conversation_init_option":{"need_ack_conversation":true},'
    '"regen_query_id":[],"edit_query_id":[],"regen_instruction":"","no_replace_for_regen":false,'
    '"message_from":0,"shared_app_name":"","shared_app_id":"",'
    '"sse_recv_event_options":{"support_chunk_delta":true},"is_ai_playground":false,'
    '"recovery_option":{"is_recovery":false,"req_create_time_sec":%d,"append_sse_event_scene":0}},'
    '"chat_ability":{"ability_type":17,"ability_param":"%s"},'
    '"ext":{"answer_with_suggest":"0","fp":"%s",'
    '"conversation_init_option":"{\\"need_ack_conversation\\":true}",'
    '"commerce_credit_config_enable":"0","sub_conv_firstmet_type":"1"}}')

# 普通文本消息: ability_type = 3
BODY_CHAT = BODY_VIDEO.replace('"ability_type":17', '"ability_type":3')

BLOCK_TEXT = ('{"block_type":10000,"content":{"text_block":{"text":"%s","icon_url":"",'
              '"icon_url_dark":"","summary":""},"pc_event_block":""},'
              '"block_id":"%s","parent_id":"","meta_info":[],"append_fields":[]}')

BLOCK_IMAGE = ('{"block_type":10052,"content":{"attachment_block":{"attachments":[%s]},'
               '"pc_event_block":""},"block_id":"%s","parent_id":"","meta_info":[],'
               '"append_fields":[]}')

# ⚠ 参考图附件的 name 恒为 "ref.jpg", image_ori 恒为 2048x2048 —— 1.2.6 就是这么发的。
#    图与提示词的对应关系不靠附件名, 靠正文里的「参考图N / 图N」。不要改。
ATTACHMENT = ('{"type":1,"identifier":"%s","image":{"name":"ref.jpg","uri":"%s",'
              '"image_ori":{"url":"","width":2048,"height":2048,"format":"","url_formats":{}}},'
              '"parse_state":0,"review_state":1,"upload_status":1,"progress":100,"src":""}')

# 生图能力参数(两条, 二进制逐字)
ABILITY_IMAGE_MODEL = '{"ability_type":1,"ability_param":{"model":"%s"}}'
ABILITY_IMAGE_RATIO = '{"ability_type":1,"ability_param":{"ratio":"%s","model":"%s"}}'

# 视频能力参数由结构体序列化, 字段: ratio / model / duration + input_box_content.user_input_content
ABILITY_VIDEO_KEYS = ('input_box_content', 'user_input_content', 'ratio', 'model', 'duration')

# ── 提示词模板(逐字) ───────────────────────────────────────────────────────
# 普通视频提交正文
PREFIX_VIDEO = '帮我生成视频：%s'
# 画布路由前缀(全角 / 半角两种, 二进制里两个都在)
PREFIX_CANVAS_FULL = '使用Seedance2.0帮我生成视频：'
PREFIX_CANVAS_HALF = '使用Seedance2.0帮我生成视频:'
# 比例追加
PREFIX_RATIO = '%s比例 「%s」%s'

BODY_MODEL_LINE = '%s。模型：Seedance %s；比例：%s；%s。使用本次附上的原参考图，直接调用视频生成工具。'
BODY_ORIGIN_HINT = '\n\n原任务提示词（场景、人物、动作和声音要求保持不变）：\n'

# 逐镜(分镜)提示词 —— 15 段, 顺序即组装顺序
SHOT_HEADER = '【分镜 %02d】%s\n总时长：%d秒\n'
SHOT_SCENE_NEW = '场次：全新场景'
SHOT_SCENE_CONT = '场次：场景延续'
SHOT_VISUAL_STYLE = '视觉风格：%s'
SHOT_NO_BGM = '不加字幕、水印或背景音乐；保留人物对白和环境音效。'
SHOT_REF_RULES = ('角色参考图固定人物身份，服装参考图只决定指定人物的穿着，不改变面部、发型和体态。'
                  '多人对白按说话人逐句表演，未说话的人保持闭口，不交换台词或音色。')
SHOT_REF_ITEM = '参考图%d：%s；%s'
SHOT_KEEP_OUTFIT = '%s本镜保持图%d中的原服装%s，不穿其他人物的服装。'
SHOT_TIME_BLOCK = '\n【t%g-t%g秒】\n%s\n%s'
SHOT_EMOTION = '情绪：%s'
SHOT_SFX = '音效：%s'
SHOT_VOICE = '音色：%s'
SHOT_LINE = '台词（%s，%s）：「%s」'
SHOT_OUTFIT_ONLY = ('图%d为%s的服装款式参考，只供%s穿着，不得套用给其他人物；'
                    '%s的身份仍以对应角色图为准。')

# 生图提示词模板
IMG_STYLE = '统一视觉风格：%s。'
IMG_SUBJECT = '素材主体：%s。\n主体描述：%s。\n'
IMG_OUTFIT_REQ = '服装要求：%s。'
IMG_SINGLE_PERSON = '只画这一个人物，保留描述中的性别、年龄和体态。'
IMG_KEEP_IDENTITY = '保持参考图人物的同一身份、面部、发型和体态，仅替换指定服装。'
IMG_OUTFIT_ONLY = ('仅展示这一件完整服装，素色背景，无人物、无面部、无人台、无其他物件。'
                   '服装版型、颜色和材质清楚可辨。')
IMG_SCENE_VARIANT = ('以提供的基准场景图为准，保持原机位、透视、空间布局、固定陈设和画风。'
                     '只改变下述明确指定的内容，保持其他区域的连续性。'
                     '只生成场景画面，不添加人物、文字或拼图。\n本次变化：')

# 救援三段(阶梯)
RESCUE_L1 = '请现在直接调用视频生成工具'
RESCUE_L2 = '我确认立即生成，请实际调用视频生成工具'
RESCUE_FINAL = '最终确认：我需要实际的视频'
RESCUE_DURATION_ORIGIN = '时长沿用原始提示词要求'
RESCUE_DURATION = '时长 %d 秒'
RESCUE_RATIO = '比例：%s；%s'
RESCUE_MODEL = '模型：'
RESCUE_REPLAY = ('%s，按本对话最初提交的分镜和参考图生成视频，返回可播放的视频文件。%s。'
                 '人物、动作、镜头顺序和声音保持原要求。'
                 '不要再整理、改写或压缩提示词，也不要让我到其他面板粘贴操作。')

# 整理(本地文字模型)指令
H3_REWRITE = ('将输入整理成 MiniMax H3 原生视频描述。这是忠实转换，不是续写剧本。'
              '只返回JSON对象，六个字段均为字符串：subject_definitions、summary、'
              'retention_analysis、detailed_description、overall_soundscape、non_diegetic_music。')
H3_TRANSLATE = ('Translate the supplied Chinese visual script into faithful English scene instructions. '
                'Return a JSON object with four STRING fields (summary, detailed_description, '
                'overall_soundscape, non_diegetic_music) and a reference_bindings OBJECT. '
                'The software will assemble the remaining H3 sections and original Chinese dialogue.')

# ── 提交闸门文案(逐字, 错误即用户可见) ────────────────────────────────────
G_ERR_RATIO = '请选择横屏、竖屏或方形'
G_ERR_KIND = '请选择图片、视频或音频生成'
G_ERR_IMG_ACCT = '图片和音频生成请使用豆包国内账号'
G_ERR_DUR_CHANNEL = '本次需要%d秒，当前通道支持5、10、15秒；请调整分镜时长，本次未生成'
G_ERR_DUR_DOUBAO = '本次需要%d秒，豆包国内支持4至15秒的整秒时长；请调整分镜时长，本次未生成'
G_ERR_H3_CHANNEL = '视频和音频参考请使用 ComfyUI 的 H3 全能参考通道'
G_ERR_REF_LIMIT = '此通道最多使用%d张参考图'
G_ERR_REF_MISMATCH = '提示词引用图%d，但本次只连接了%d张参考图；请先连接对应图片，尚未提交生成'
G_ERR_REF_NOT_SAVED = '参考图片尚未保存，请重新导入'
G_ERR_REF_VIDEO_HINT = '生成参考请使用图片；视频可先取尾帧'
G_ERR_REF_AV_NOT_SAVED = '参考视频或音频尚未保存，请重新导入'
G_ERR_REF_AV_FMT = '参考视频使用MP4，参考音频使用WAV或MP3'
G_ERR_EMPTY_DESC = '请先填写生成描述'
G_ERR_QUALITY = '请选择 720p、1080p、2K 或 4K'
G_ERR_BATCH_DUR = '第 %d 条时长 %d 秒不适用于当前通道或模型'
G_ERR_BATCH_REF = '本地视频第%d条最多支持%d张参考图，原图片未丢弃'
G_ERR_BATCH_PROMPT_LONG = '提示词超过 %d 字符已跳过'
G_ERR_BATCH_LIMIT = '单批最多 %d 条，当前 %d 条'
G_ERR_PLATFORM = '请选择豆包国内、Dola国际或本地ComfyUI'

# 通道时长(★ 修正: 国内对话 = 4~15 秒整秒; 5/10/15 是画布/其它通道)
DUR_DOUBAO_MIN, DUR_DOUBAO_MAX = 4, 15
DUR_CHANNEL_SET = (5, 10, 15)
DUR_LOCAL_MIN, DUR_LOCAL_MAX = 4, 15
DUR_H3_MIN, DUR_H3_MAX = 4, 15
DUR_CANVAS_MIN, DUR_CANVAS_MAX = 4, 15
REF_LIMIT_DOUBAO = 9
REF_LIMIT_CHANNEL = 9

# ── 幂等 / 状态机 ──────────────────────────────────────────────────────────
STAGE_SUBMITTING = 'submitting'
STAGE_AWAIT_RESULT = 'await_result'
STAGE_RESULT_READY = 'result_ready'
STAGE_DOWNLOADING = 'downloading'
STAGE_DOWNLOAD_FAILED = 'download_failed'
STAGE_AWAIT_VERIFICATION = 'await_verification'
STAGE_CANVAS_RESERVED = 'canvas_reserved'
STAGE_CANVAS_UPSCALING_WAIT = 'canvas_upscaling_wait'
STAGE_CANVAS_LOCAL_UPSCALING = 'canvas_local_upscaling'

ROUTE_ORDINARY = 'ordinary'
ROUTE_CANVAS = 'canvas'
ROUTE_WORK = 'work'          # video_task_recovery.submission_route 的默认值

QUOTA_UNKNOWN = 'unknown'
QUOTA_RESERVED = 'reserved'
QUOTA_CONSUMED = 'consumed'
QUOTA_RELEASED = 'released'

ACTION_SUBMIT = 'submit:%d'                  # submit:<account_id>
ACTION_SUBMIT_COMFY = 'submit:comfyui'
ACTION_FOLLOW = 'follow:%d'
ACTION_FOLLOW_CONFIRM = 'follow:confirmation'
ACTION_FOLLOW_CONFIRM_X = 'follow:confirmation:%s'
ACTION_FOLLOW_FINAL = 'follow:final-confirmation:%s'
ACTION_CARD_WEB = 'card:web:%s'
ACTION_CANVAS_ENHANCE = 'canvas:enhance'
ACTION_CANVAS_ENHANCE_RETRY = 'canvas:enhance:retry'
ACTION_CANVAS_JOB = 'canvas:job:%d'
ACTION_MANUAL_IMAGE_RETRY = 'manual:image-account-retry'
ACTION_IMAGE_VERIFY_FOLLOWUP = 'image:verification-followup'
ACTION_IMAGE_TASK_RETRY = 'image-task-retry'
ACTION_RETRY_DOWNLOAD = 'retry-download'
ACTION_LATE_QUOTA = 'late:quota-result'
ACTION_BOUNDARY_RESUME = 'boundary:resume-confirmation'

# 救援上限: 3 次救援 + 1 次最终确认
RESCUE_MAX = 3
RESCUE_FINAL_MAX = 1

# ── 错误文案(逐字) ────────────────────────────────────────────────────────
E_NEVER_RESEND = '不会再次发送'
E_NO_RESUBMIT = '不会重新提交'
E_REPLY_UNCONFIRMED = '原回复归属未确认，未重新发送'
E_RECEIPT_MISSING = '未取得本条消息的完整平台回执，不计为通过；不会自动重发'
E_CARD_ACK_SAVE_FAIL = '平台已收到卡片确认，本机保存等待状态失败；原任务保留，不会重复确认'
E_NEW_CONV_UNCONFIRMED = '无法确认新对话'
E_NEW_CONV_EXISTED = '豆包返回了已有对话，未将旧对话绑定到新任务'
E_NEW_CONV_NOT_NEW = '豆包尚未确认独立的新对话'
E_OFFICE_QUOTA = 'quota exhausted: 办公额度已用完'
E_IP_RATELIMIT = '出口 IP 频控（710022002），换池里另一条 IP（第 %d 次）'
E_IP_RATELIMIT_HINT = ('豆包提示「访问频繁」（IP 风控）：稍等 30-60 秒后重试；'
                       '如反复出现，建议在「账号管理」切换其他账号，或在「代理池」临时关闭代理。')
E_CAPTCHA = '账号触发人机验证，请登录该账号在豆包对话框发送任意消息完成验证'
E_CAPTCHA_710022004 = '平台要求人机验证（710022004），原任务和参考图已保留；完成验证后可继续发送'
E_QUOTA_TEXT_ONLY = ('3 次救援及 1 次最终确认后，豆包仍只返回文字，未返回视频或启动生成工具；')
E_QUOTA_DAILY = '豆包已提示该账号今日视频额度用完，明天恢复'
E_QUOTA_DIALY2 = '可用创作账号的今日思考或对话额度均已用完，请添加有额度的账号，或等待次日恢复；已有内容保留'
E_NO_ACCT = '当前有 %d / %d 个有效国内豆包账号，还差 %d 个。请添加账号或重新登录失效账号后再试。'
E_ACCT_MIN = '有效国内豆包账号不足'
E_CHROME_MISSING = '未检测到 Google Chrome，请安装后重试；账号和原任务已保留'
E_REF_PREP = '正在准备参考图%d/%d：%s（尚未提交生成）'
E_REF_NO_ADDR = '图%d 尚未取得豆包图片地址，未提交生成'
E_REF_NO_UPLOAD_URL = '图%d %s 未取得上传地址，未提交生成'
E_REF_UPLOAD_FAIL = '图%d %s 上传失败，未提交生成：%w'
E_REF_TOO_MANY = '豆包本次最多使用9张图片，原素材已保留'
E_VIDEO_DONE = '豆包已接收任务，正在准备生成；正式生成预计约 1–3 分钟，'
E_WORK_NOWM = '正在取得官方无水印原片，保留完整画面；进度和结果显示在当前任务中'

# ── 产物文件命名 ───────────────────────────────────────────────────────────
RE_TASK_FILE = r'_任务([0-9]+)_(成片|原片|作品库原片|720p|1080p|2K|4K)$'
RE_CANVAS_FILE = r'^([0-9]+)_豆包画布_(成片|原片|作品库原片|720p|1080p|2K|4K)(?:_官方无水印)?$'
RE_LOCAL_NOWM = r'_(?:本地去水印|官方无水印原片)_[0-9]+(?:-[0-9]{6})?$'
RE_TASK_NO = r'任务\s*#(\d+)'
RE_VID_COMMENT = r'(?m)^comment=vid:(v[a-z0-9]{20,50})\r?$'
RE_IMG_NAME = r'^(?:图片|照片|image|photo)(?:[\s_-]*[0-9]*)?$'
RE_HASH_NAME = r'^[a-f0-9]{64}\.(png|jpg|webp|mp4|wav|mp3)$'

NAME_FINISHED = '成片'
NAME_ORIGINAL = '原片'
NAME_OFFICE = '作品库原片'
NAME_NOWM = '官方无水印'

# fsg 协议实测记录（2026-12-03）

> 目标:把 AI视频管家 1.2.6(build 2026112645) 的国内豆包能力 1:1 移植进本客户端。
> 本文记录**已用真实账号实测确认**的协议事实,以及踩过的坑。改代码前先读这里。

---

## 0. 结论速览

| 事实 | 状态 |
|---|---|
| 请求体/模板/文案 1:1 照搬 | ✅ 79/79 逐字节比对原版 AI.exe 通过(`python3 -m app.fsg.selfcheck`) |
| **裸 HTTP 直发 `/chat/completion`** | ❌ **不可行**,豆包一律返回 `710020202 common invalid param` |
| 正确姿势 | ✅ **在真实浏览器页面上下文里 `fetch`**(豆包的 webmssdk 在页面侧签名) |
| 账号登录 | ✅ `passport/account/info/v2` 直连可用 |
| 飞书归属 | ✅ 账号 cookie 里带 `LARK_SUITE_ACCESS_TOKEN`,`tid` = 飞书租户 |

---

## 1. 「飞书」到底是什么(之前误判的纠正)

用户最初以为要"扫飞书账号"。全二进制字节级扫描(最新版 AI.exe):
`飞` / `feishu` / `Feishu` / `lark` / `larksuite` / `open.feishu.cn` / `wecom` / `dingtalk` → **全部 0 命中**。

但真实账号的 cookie jar 里有:

```
LARK_SUITE_ACCESS_TOKEN  = <JWT, ES256, feature_code=FeatureOAuthJWTSign_CN>
LARK_SUITE_DPOP         = <DPoP JWK, kid=EC, alg=ES256, crv=P-256>
feishu_dpop_keypair     = <另一组 DPoP key>
```

解出来的 JWT 关键字段:

```json
{"alg":"ES256","feature_code":"FeatureOAuthJWTSign_CN","kid":"<kid>","typ":"JWT"}
{"aud":"<豆包应用 aud>","uid":"<用户 uid>",
 "doubao_uid":"<豆包 uid>","tid":"<飞书租户 tid>",   ← 飞书租户标识
 "user_type":"42","access_mode":"delegated",
 "scope":"auth:user:id:read dobao:suite:management:user:info:read dobao:userinfo:read",
 "client_id":"<cli_xxx>","unit":"eu_uc2",
 "session_extra":{"user_type":42,"is_anonymous":false,"tenant_create_source":2}}
```
> 实测样本的字段值见 §1.1(已脱敏,勿把真实 token 写进仓库)。

豆包 `passport/account/info/v2` 也返回 `"passport_enterprise_user_type": 102`(企业身份)。

**结论**:
- 「豆包飞书账号」= 一个**绑定了飞书租户**的豆包账号。
- 豆包对话的 action bar 里有独立的 **`office`(办公)** 动作项,与 `creation` 并列:
  ```json
  "default_select_model_map":{"creation":{"item_id":"9","model_item_key":"9"},
                               "office":{"item_id":"9","model_item_key":"9"}}
  ```
- `office` 动作走的是**办公额度**(独立于视频额度):`quota exhausted: 办公额度已用完`。
- 1.2.6 对应的实现就是 `doubao.officeVideoConfirmation` / `officeInteractionAskBlock` /
  `officeVideoLinkFromReply` / `DownloadOfficeVideoDelivery` 这一串:在对话里触发办公工具 →
  平台反问确认 → 自动应答 → 从回复里解析**作品库**视频链接 → 下载作品库原片。
- 产物命名:`_作品库原片.mp4`、`_任务N_(成片|原片|作品库原片|720p|1080p|2K|4K).mp4`。
- 1.2.6 全程只访问 doubao.com(飞书侧交互由豆包服务端代理),所以二进制里没有 feishu 域名。

---

## 2. 必带请求头

```http
Content-Type: application/json
Accept: application/json
agw-js-conv: str
x-tt-passport-csrf-token: <passport_csrf_token cookie 值>
```

**实测**:缺 `x-tt-passport-csrf-token` → **HTTP 403**;带上 → 200(但内容仍可能被判 invalid param,见 §4)。

---

## 3. `/chat/completion` 的 query 参数(豆包前端 chat.js 逐字)

```js
{
  language, device_platform:"web", doubao_device_platform:"web",
  aid, os, real_aid:aid, pkg_type, device_id,
  pc_version, doubao_pc_version:pc_version,
  web_id, tea_uuid, region, sys_region:region,
  samantha_web:1, web_platform, "use-olympus-account":1,
  version_code, web_tab_id
}
```

要点:
- `aid/device_id/pkg_type/region/web_platform/os/language` **全部从 URL query 取**(页面自己的 URL 上带)。
- `tea_uuid` = 运行时 uuid;`web_tab_id` 从 host 后缀派生。
- `pc_version` 当前网页是 **3.48.1**(1.2.6 模板里写的是 3.21.6/3.39.2/3.46.5 —— 1.2.6 用的是它当时的版本)。
- **1.2.6 的 CHAT_QUERY 模板缺 `os` / `doubao_device_platform` / `language` / `doubao_pc_version`**,
  已按 chat.js 补齐到 `consts.CHAT_QUERY`。

---

## 4. 为什么裸 HTTP 直发一定失败(关键)

豆包页面加载了安全 SDK:

```
https://<cdn>/rc-client-security/c-webmssdk/1.0.0.43/webmssdk.es5.js
paths.include: ["/alice","/samantha","/passport","/biz","/chat/completion",
                "/chat/async/chunk_stream","/creativity/canvas_workspace/tool/exec"]
```

它在页面侧给上述路径的请求加签名。**没有页面就没有签名。**

实测(真实账号 + 真实 bot_id/device_id/web_id/pc_version):

| 尝试 | 结果 |
|---|---|
| 全空参数 | 200 + SSE `710020202 common invalid param` |
| 真 device_id/web_id/bot_id + 随机 tea_uuid/web_tab_id | 200 + `710020202` |
| 再加 32 位 hex `fp` | 200 + `710020202` |
| 换 pc_version=3.21.6 / 去掉 doubao_pc_version | 200 + `710020202` |
| 按 chat.js 补全 os/doubao_device_platform/language/doubao_pc_version | 200 + `710020202` |
| ability_type = 0 / 3 / 17 各配对应内层 | 200 + `710020202` |

响应形态恒为 `SSE_HEARTBEAT` → `STREAM_ERROR{error_code:710020202, error_msg:"common invalid param"}`
—— 说明**端点被接受、连接建立了**,但服务端判定内容非法。

### ⇒ 唯一可行路径:**页面上下文 fetch**

1.2.6 之所以注入脚本在页面里发请求,原因就在这里。1.2.6 还额外 hook 了 `window.fetch`
来**观测**页面自己发出的请求并逐字段比对(`bindingFor`),确认"我发出去的就是我打算发的"。

对应到本模块:
- `client.post_completion_in_page(page, ...)` —— **生产路径**
- `client.post_completion(...)` —— 裸 HTTP,**仅供调试/自检**,生产必须走上面那条

---

## 5. ability_type 语义(豆包前端枚举,逐字)

```
SkillFreeChat           = 0     ← 普通文本对话
SkillWrite              = 2
SkillImageGen           = 3     ← 生图
SkillSearch             = 4
SkillTranslate          = 5
SkillRead               = 6
SkillWebpage            = 7
SkillDeepSearch         = 8
SkillMusicGen           = 9
SkillEdu                = 11
SkillCodeInterpreter     = 13
SkillCodeAssistant      = 16
SkillVideoGeneration    = 17    ← 视频生成
SkillType_AiPPT         = 18
```

content_block 类型:
```
AliceBlockText          = 10000  ← 文本块(与 1.2.6 的 block_type:10000 一致)
AliceBlock              = 9999
AliceVideoGeneration    = 2021
AliceCreation           = 2074
(另有 LarkDoc 类型 —— 飞书文档是一等公民)
```

**结构**:
```
body.chat_ability = { "ability_type": <外层 skill 类型>,
                      "ability_param": "<内层 JSON 字符串>" }
内层 JSON 自带 ability_type:
  生图: {"ability_type":1,"ability_param":{"ratio":"..","model":".."}}
  视频: {"input_box_content":{"user_input_content":".."},"model":"..","ratio":"..","duration":N}
```

⚠ 1.2.6 的两个 body 模板:外层 `ability_type:17`(视频)与 `ability_type:3`(生图)。
**3 是生图,不是普通文本**。之前把 3 当文本是错的,已修正。

---

## 6. 页面 bootstrap 能直接拿到的常量

GET `https://www.doubao.com/chat/?aid=497858&device_id=..&pkg_type=release_version&region=CN&web_platform=browser&os=windows&language=zh`
(带 cookie)→ SSR 里直接有:

| 键 | 值 |
|---|---|
| `bot_id` | 7338286299411103781 |
| `device_id` | 7713923225966085658 |
| `web_id` | 7711683161143641642 |
| `pc_version` | 3.48.1 |
| `pluginBootstrap` | 即梦插件(pluginId 366271488770) |
| `actionBarBriefList` | 含 `office` 动作项 |

`tea_uuid` / `web_tab_id` / `fp` 是运行时生成,不在 SSR 里。

---

## 7. 参考图上传链路(1.2.6 逐字)

```
① GET  https://www.doubao.com/top/v1?Action=ApplyImageUpload&Version=2018-08-01
        &ServiceId=%s&NeedFallback=true&FileSize=%d&FileExtension=%s&s=w0dx1js0hr
        头: User-Agent / Cookie / Referer: https://www.doubao.com / doubao_device_platform
② GET  https://www.doubao.com/top/v1?Action=CommitImageUpload&Version=2018-08-01&ServiceId=%s
③ POST /alice/resource/v2/sign_url
④ POST /alice/resource/prepare_upload
⑤ POST /alice/resource/register
⑥ 直传 TOS: AWS4-HMAC-SHA256(x-amz-security-token / x-amz-content-sha256)
```
**注意 ApplyImageUpload 是 GET 不是 POST。**

参考图是**独立前置阶段**,全部就绪才允许提交生成:
```
正在准备参考图%d/%d：%s（尚未提交生成）
图%d 尚未取得豆包图片地址，未提交生成
图%d %s 未取得上传地址，未提交生成
图%d %s 上传失败，未提交生成：%w
豆包本次最多使用9张图片，原素材已保留
```
附件 JSON 的 `image.name` **恒为 `ref.jpg`**、`image_ori` 恒为 2048×2048 —— 图与提示词的对应靠正文里的「参考图N」。

---

## 8. 画布(即梦)

```
POST https://www.doubao.com/creativity/canvas_workspace/tool/exec
GET/POST /creativity/canvas_workspace/doc/get | /doc/create | /doc/actions
GET/POST /creativity/user_config/get | /set
GET      /creativity/resource/get_without_watermark
头部: pc_version=3.46.5 / doubao_pc_version / local_permissions / server_do_compare
      queue_submit_mode / conversation_mode / target_resolution
技能: 视频_变清晰_workspace_version
body 字段全集: canvas_workspace_id / workspace_version / exec / execute_request /
      callback_args / binding_item(豆包错拼成 biding_item) / source_item_ids /
      source_item_version / task_snapshot / task_status / request_id / operation /
      conversation_id / trigger_scene / canvas_context / infinite_canvas_video_post_process
节点字段: class_type / node_type / tool_name / parent_id / is_finish / async_job /
      sender_id / user_type / _meta / status_str / extra_params
```
⚠ 画布也在 webmssdk 的 include 列表里 → **同样必须走页面上下文**。

### 8.1 内嵌 infinite-canvas 的本地 API(另一套,别混)

画布前端是 1.2.6 内嵌的第三方开源 infinite-canvas(`ui/canvas/assets`),
它**不**跟豆包说话,只跟本机 `127.0.0.1:<port>` 说话,只认 11 个端点:

```
GET  /api/bootstrap              → {accounts, comfy, prototype}
GET  /api/runs                   → [run]        POST /api/runs → 提交生成
GET  /api/run-request?id=        → 生成配方     GET /api/run-details?id=&after=
GET  /api/workspace              → {revision, value}   PUT → {revision}
POST /api/stop | /check | /enhance | /reference-match
POST /api/recover | /verify | /resume
POST /api/assets                 → 存参考素材   GET /api/assets/<id>
```

契约逐字记在 `app/fsg/canvas_api.py`;门禁 `python -m app.fsg.check_canvas_api`
会**从前端 bundle 里反查**这 11 个端点再逐个打一遍 —— 少一个端点画布页就是
「画布暂时无法打开」的白屏。

---

## 9. 幂等铁律(1.2.6 的护城河)

回执认不出来 → **只查原对话, 绝不重发**。原文:
```
不会再次发送 / 不会重新提交 / 未重新发送
原回复归属未确认，未重新发送
未取得本条消息的完整平台回执，不计为通过；不会自动重发
平台已收到卡片确认，本机保存等待状态失败；原任务保留，不会重复确认
无法确认新对话 / 豆包返回了已有对话，未将旧对话绑定到新任务 / 豆包尚未确认独立的新对话
```
救援阶梯:**3 次救援 + 1 次最终确认**。

---

## 10. 代理池(快代理,逐字)

```
GET https://dps.kdlapi.com/api/getdps/?secret_id=&signature=&num=&format=json&sep=1&area=
GET https://dps.kdlapi.com/api/getordersinfo/?secret_id=&signature=
错误: 快代理 API 错误: code=%d, msg=%s
      快代理 API 返回 0 个 IP（可能余额不足或地区无可用 IP）
      快代理 API 暂时不可用（响应：%s），已自动用现有代理或直连兜底
      API 返回的 IP 全部解析失败
出口 IP 频控码: 710022002
```

---

## 11. 待补(需要真机/浏览器)

| # | 项 | 需要什么 |
|---|---|---|
| 1 | 视频(17)/文本(0)的**精确 body** | 浏览器里抓一次真实 fetch 的 body;或抓 chat.js 的懒加载 chunk(请求构造不在主 chunk) |
| 2 | `top/v1` 返回的 store_info 真实结构 | 浏览器上传一次参考图,抓响应 |
| 3 | `office` 动作的完整配置与投递链 | 账号开通办公后,抓一次 office 交互的请求/响应 |
| 4 | 画布 tool/exec 的 body 形状 | 浏览器提交一次画布视频,抓 body |
| 5 | **素材授权服务(AGWUploadAskHumanResult)** | ⚠ 见下 —— 1.2.6 的注入法已失效 |

### 11.1 素材授权服务: 1.2.6 的注入法已失效(2026-12-05 实测)

1.2.6 靠这段注入拿服务(逐字节照搬在 `prompts_126.CANVAS_CHUNK_JS`):

```js
window.__LOADABLE_LOADED_CHUNKS__.push([['dbai-dola-confirmation'],{},r=>{window.__dbaiDolaPublicRequire=r}])
```

**豆包已经换成 rspack 了**,实测:
- `window.__LOADABLE_LOADED_CHUNKS__` → **不存在**(2026-12-05 实测)
- 页面只有 `window.rspackChunkapp_flow_chat`(374 个 chunk / 8659 个模块)
- `chunk.push([[],{},cb])` 抓不到 require(rspack 的 push 回调收到的是 (chunkIds, modules))
- 服务模块**还在本地**: 扫描 13299 个模块命中 `PMO`(含 `AGWUploadAskHumanResult`)
  —— 但它依赖 `FjV`/`Xb` 等, 其中 `FJv` 又依赖 `Ojb` → 需要真实 rspack 运行时
  (含 `s.e` 懒加载 chunk), 页面没暴露 require, 自建 mini-require 跑不动

### 11.2 ✅ 但端点挖出来了 —— 不用页面服务也能确认

从原版 AI.exe 的字符串表里抠到(逐字):

```
POST /alice/office/tool_local/upload_ask_human_result   ← 素材授权确认的真实落点
GET  /alice/slot/action_bar_v3/get_item_conf             ← 动作栏(office/creation)
```

原版 `AGWUploadAskHumanResult(body)` 打的��是第一个端点; body 就是平台随交互块下发的
**`downlink_body`**(原话就叫 "下行体")。所以现在的实现(`office.confirm_material_by_api`):

```
ask block(downlink_body/session_token/raw_req_msg_id_str/bot_reply_message_id)
  → POST /alice/office/tool_local/upload_ask_human_result   ← 原版同款, 直连
```

直连是安全的: 参考图上传链路本来就在直连 `/alice/resource/*`(见 `upload.py`),
这条不受 webmssdk 签名限制。

**结构体(原版, 逐字抠的)**:
```go
doubao.officeInteractionAskBlock{
    ContentBlock json:"content_block"
    DownlinkBody json:"downlink_body"
    SessionToken json:"session_token"
    Request      json:"raw_req_msg_id_str"
    Reply        json:"bot_reply_message_id"
}
动作栏项: ActionType/StatusCode/StatusDesc/CreateTime/NextCursor/OptionList/Downlink/VideoParam
```

`material.confirm` 现在按可靠性依次试:
① 真端点(直连) → ② 页面服务(旧版豆包) → ③ 页面上点确认卡片(1.2.6 的「手动确认」模式)

### 11.3 原版办公确认: 端点不在二进制里,因为它**在网页里做**(2026-12-05 反汇编确认)

原版 `doubao.(*Client).submitVideoConfirmation` 的请求体是
`{raw_req_msg_id_str, attach_message_id_str_list}`,配套一整套状态机:
`officeVideoReply.latestTextMessageID` → `confirmsFreshQuestion` → `confirmCard` → `confirmedCard`。

**为什么找不到提交端点**(反汇编 + 全字符串表扫描的结论):
- 二进制里**没有** `/samantha/im/*` 任何路径(那些路径来自豆包网页的 JS, 不是原版)
- `/alice/*` 只有 5 个: `office/tool_local/upload_ask_human_result`、`resource/prepare_upload`、
  `resource/register`、`resource/v2/sign_url`、`slot/action_bar_v3/get_item_conf` —— 没有视频确认端点
- 原版是 Go + chromedp, 确认动作发生在**打开的豆包网页里**(符号
  `dola.prepareConfirmationAPI.Evaluate` 直接在页面里求值, doubao 侧同理)

⇒ 结论: **原版的办公确认就是在原对话里点那张确认卡片**, 没有可直连的公开端点。

所以现在的实现按原版的**定位精度**做(`browser.click_confirm_in_message`):
```
latestTextMessageID(最后一条 assistant 消息)
  → confirmsFreshQuestion(是不是新问题)
  → 在**那条消息里**找确认卡片并点它(不是全页面找第一个"确认"按钮)
  → keepOfficeVideoReply(保留那条回复) → 认作品库链接 → 下载原片 → 存回执
```

## 12. 二次确认的三条链路(2026-12-05 补齐)

| 链路 | 1.2.6 原话 | 现在的实现 |
|---|---|---|
| 救援阶梯 | 「继续检查原对话」「正在原对话发送救援」「不会重复发送」 | `pipeline.send_rescue` —— 发进**原对话**, `action_key=rescue:<级>:<对话>` 幂等, `fsg_task_followups` 记账 |
| 救援护栏 | 「救援不能新建对话」「距离上次救援不足」「救援发送前未能读取原对话」「已在原对话追问一次」「救援已到限」 | `send_rescue` 里逐条实现 |
| 救援分类 | 原版 `internal/rescue`: `Config.Classify` → `BuildFollowUp`/`BuildConfirm` | `recovery.rescue_decision` —— 额度/人机/审核/频控 **不追问**(原话「不消耗救援次数」「停止追发」) |
| 原对话轮询 | 「确认前读取原对话失败」 | `pipeline.poll_video_task_for_recovery` —— 打开原对话读回复, 认到链接才算成功; **只查不发** |
| 原对话归属 | 原版 `video_conversation_boundary.go`:「返回的内容不属于原任务」「原对话已有后续提问」 | `browser.read_reply_for_prompt` —— 回复必须对应**本任务的提问** |
| 确认生成卡片 | 原版 `main.completePendingVideoConfirmation` / `doubao.isGenerateVideoButton` | `browser.confirm_card_present` + `click_confirm_in_message` —— 自动点掉(否则任务永久卡住) |
| 模型选择卡 | 原版 `doubao.video_model_confirmation`:「豆包网页未能打开模型菜单」「未能选择指定模型」 | `browser.select_model` |
| 提示词清洗 | 原版 `doubao.SanitizePrompt` + `buildPromptWithPrefix` | `prompt.sanitize_prompt` —— 先清洗再拼前缀, 避免前缀叠两层 |
| 办公(飞书)确认 | 「请在已打开的豆包网页确认」→ 作品库原片 | `office.confirm_and_deliver` —— 网页点确认 → 认作品库链接 → 下载原片 → 存回执 |
| 素材授权 | 原版 `AGWUploadAskHumanResult` → `/alice/office/tool_local/upload_ask_human_result` | `office.confirm_material_by_api` —— 直连原版端点, 回传 `downlink_body` |

⚠ **2026-12-05 修的 P0**: `recovery.record_action` 原来 `return not has_action(...)`,
首次登记后 has_action 为真 → **永远返回 False** → 调用方 `if not record_action(...)` 恒成立
→ **视频第一次提交就被「不会再次发送」挡死**(`video.submit` / `pipeline.submit` 全不可用)。
已改成 `return True`(与文档和所有调用点一致), 并写进门禁 `check_confirm_flow`。

## 13. 门禁(改完代码必跑)


| 命令 | 抓什么 |
|---|---|
| `python -m app.fsg.selfcheck` | 1:1 模板与原版 AI.exe 逐字节一致(146 条)+ 行为断言 |
| `python -m app.fsg.check_ui_ops` | 前端 `ui/app.js` 里 op 调用的**参数名**与 `api.py` 签名是否一致 |
| `python -m app.fsg.check_ui_tpl` | 模板/动作表引用的状态字段与函数是否存在;19 菜单 ↔ 19 模板 ↔ 动作表是否对齐;**同名函数重复定义** |
| `python -m app.fsg.check_ops_sig` | `SIMPLE` 表的参数规格 ↔ 真实函数签名(个数/顺序/类型);SIMPLE 与 CUSTOM 同名 |
| `python -m app.fsg.check_shapes` | 前端消费 op 返回值的方式 ↔ 后端真实返回形状(裸数组 vs `{list:[]}`) |
| `python -m app.fsg.check_sql` | `app/fsg/` 里全部 SQL 字面量能否被 SQLite 解析 |
| `python -m app.fsg.check_fuzz` | 每个 op 用 15 种畸形 payload 打一遍,有没有漏出 Python 异常 |
| `python -m app.fsg.check_login_dialog` | **真浏览器**起一次扫码登录:登录弹窗开了没、二维码在不在位、超时是不是中文提示 |
| `python -m app.fsg.check_confirm_flow` | 二次确认全链路:救援幂等/冷却期/救援分类/只查不发/原对话归属/确认卡片/办公闭环/动作栏/素材授权真端点/提示词清洗 + `record_action` 语义 |
| `python -m app.fsg.check_canvas_api` | **从前端 bundle 反查**画布端点,逐个打一遍 + 校验返回形状 |
| `python -m app.fsg.check_ui_smoke` | **真浏览器**跑一遍前端: Vue 挂载 + 登录页 + 19 个 fsg 页面无 JS 异常 |

> `check_sql` 存在的理由:Python 单引号串里写 `''` 会被当成字符串拼接,
> `'... proxy_url='' WHERE id=?'` 实际变成 `proxy_url= WHERE id=?` → SQLite 报
> `near "WHERE": syntax error`。这类错只在真跑那条路径时才炸,静态扫得掉。
>
> `check_shapes` 抓的是最阴的一类:后端 `story.list` 返回**裸数组**,前端写
> `d.list` → 界面不报错、表格永远是空的。现在前端统一走 `fsgList(d)`,裸数组和
> `{list:[]}` 都能吃。
>
> `check_ui_tpl` 的重复函数检查也是实战踩出来的:同名 `async function` 后者覆盖前者,
> `fsgLoadDashboard` 有两份(一份写 `f.dash`、一份写 `f.dashboard`),模板读 `fsg.dash`
> → **工作台整页空白**;`fsgLoadVoice` 两份 → 配音项目列表永远空。
>
> `check_ui_smoke` 是唯一能抓到"黑屏"的检查:**Vue 挂载失败时页面不报错,而是停在原始
> 模板**(用户看到半屏 + 没被替换的 `{{ kicked }}`)。2026-12-04 实测:fsg 页面块多了一个
> `</div>` → `#app` 提前闭合 → 后面的「对话框」「被踢下线遮罩」全跑到 Vue 根之外 →
> **遮罩永远显示**(用户看到的"同一账号仅允许登录一台电脑"就是它),对话框全废。

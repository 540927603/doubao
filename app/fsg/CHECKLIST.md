# fsg 模块 Windows 实机联调清单

> 用途:把 `app/fsg` 模块在**真机(Windows + 真豆包账号)**上跑通,消掉本机(Linux)无法验证的 31 个联网 op。
> 每步都给了**该贴什么回来**。按顺序做,别跳。

## 0. 准备

```bat
:: 1) 装依赖(与主客户端一致)
pip install pywebview==5.4 playwright==1.47.0 requests>=2.31

:: 2) 装 Chromium(playwright 1.47 对应 revision 1134)
playwright install chromium
:: 或把 client-src\installer\chromium\chromium-win64.zip 解到
::    %LOCALAPPDATA%\ms-playwright\

:: 3) 指到原版 AI.exe,让 1:1 自检能跑
set FSG_REF_EXE=D:\AI-Video-Manager-112501-Setup.exe
python -m app.fsg.selfcheck
:: 期望: L1 146/146 + L2 全绿

:: 3.5) 跑静态门禁(都应 exit 0)
python -m app.fsg.selfcheck       :: 1:1 逐字节比对原版 AI.exe
python -m app.fsg.check_ui_ops    :: 前端 op 调用的参数名 vs 后端签名
python -m app.fsg.check_ui_tpl    :: 模板引用的字段/函数/菜单是否都在
python -m app.fsg.check_ops_sig   :: SIMPLE 表参数规格 vs 函数签名
python -m app.fsg.check_shapes    :: 前端消费返回值的形状 vs 后端真实形状
python -m app.fsg.check_sql       :: fsg 里 250 条 SQL 字面量能否被 SQLite 解析
python -m app.fsg.check_fuzz      :: 每个 op × 15 种畸形 payload 不漏 Python 异常
python -m app.fsg.check_login_dialog :: 真浏览器扫码登录: 登录弹窗 + 二维码在位
python -m app.fsg.check_confirm_flow:: 二次确认链路(救援幂等/只查不发/办公闭环)
python -m app.fsg.check_canvas_api:: 画布本地 API(从前端 bundle 反查端点,逐个打)
python -m app.fsg.check_ui_smoke  :: 真浏览器跑前端: Vue 挂载 + 19 个 fsg 页无 JS 异常(黑屏门禁)


:: 4) 起客户端(开发模式)
python main.py
```

## 1. 独立浏览器会话(最底层,先测这个)

**目的**:证明 fsg 自建 profile 的 Chrome 能起来、能登录 —— 这是所有联网 op 的前提。

| 步 | 操作 | 期望 |
|---|---|---|
| 1.1 | UI:侧栏「飞书账号」(位于豆包账号下方) → 账号管理 | 页面能开,菜单 19 项都在 |
| 1.2 | 点「导入账号」,粘贴国内豆包 Cookie | 账号出现在列表,昵称有值 |
| 1.3 | 点「校验」 | `校验通过`,`last_check_at` 有值 |
| 1.4 | 查目录 | `%LOCALAPPDATA%\doubaoclient\fsg\profiles\<key>\` 出现独立 profile |
| 1.5 | **贴回来** | `app/fsg/data.log` 或控制台里 `session.state` 的 `loggedIn` / `nickname` |

> 关键校验点:**这个 Chrome 窗口必须和主客户端「豆包账号」的窗口不是同一个**。是两个独立进程、两个 profile。

## 2. 扫码登录

> ⚠ 2026-12-05 实测: 豆包现在的聊天页**不自带登录弹窗**, 二维码在弹窗里
> (「打开 豆包/飞书 App 扫码登录」)。所以 `session.start` 会**自动点开「登录」**并等二维码出来。
> 老实现只 goto 聊天页 → 永远等不到二维码 → 180 秒后超时, 用户根本没法扫。

| 步 | 操作 | 期望 |
|---|---|---|
| 2.1 | `session.start` → 起 Chrome 打开 `https://www.doubao.com/chat/` | 窗口打开,**登录弹窗自动弹出, 右侧有二维码** |
| 2.2 | `session.login_wait`(timeout 180) | 豆包 App / 飞书 App 扫 → 返回 `account_id` + `nickname` |
| 2.3 | 再 `session.state` | `active:true`,`cookies` 数量 > 20,`loggedIn:true` |
| 2.4 | **贴回来** | `nickname`、`cookies` 数量、是否弹了验证码 |

> 若卡在「等待登录超时」→ 多半是 profile 里没 cookie 或豆包改了登录页选择器,把 `app/fsg/browser_session.py` 的 `JS_LOGIN_STATE` 截图/文本贴回来。
>
> 自动门禁:`python3 -m app.fsg.check_login_dialog` —— 真浏览器起一次, 断言弹窗开了、二维码在位、
> 超时是中文提示(不是 Python 异常)。断网/无浏览器会自动跳过。

## 3. 视频生成(核心)

| 步 | 操作 | 期望 |
|---|---|---|
| 3.1 | `视频生成` 页,选账号,填时长 5,提示词写「一只橘猫在雨中奔跑」 | 提交成功 |
| 3.2 | 看返回 | `receipt_ok:true` + `question_id` 非空 |
| 3.3 | **贴回来** | 完整返回 JSON + `app/fsg/data.log` 里 `task_recovery` 的 stage |

**失败分支对照**:

| 现象 | 含义 | 处理 |
|---|---|---|
| `710020202 common invalid param` | body 不被接受 | 贴 body(见 §6 抓包) |
| `710022004` | 人机验证 | 走 §4 |
| `710022002` | 出口 IP 频控 | 配代理池(§7) |
| `不会再次发送` | 回执没认出来 | 正常,程序只查原对话,**不要手动重发** |
| `扫码登录失败` | profile 登录态没建立 | 回 §2 |

## 4. 人机验证

| 步 | 操作 | 期望 |
|---|---|---|
| 4.1 | `账号管理 → 豆包人机检查` | 状态变化 |
| 4.2 | 账号触发验证时 | 在**该账号的豆包窗口**发任意消息 |
| 4.3 | 点「已验证,继续」 | 原任务继续,`video_task_actions` 里 `submit:<account_id>` 状态转 `confirmed` |
| 4.4 | **贴回来** | `task_actions` 的 state、`verification_decision` |

## 5. 无限画布

> 画布前端 = 1.2.6 内嵌的 infinite-canvas(第三方开源, `ui/canvas/assets`),
> 它**只**认 11 个本地端点,少一个就报「画布暂时无法打开」。端点契约见 `app/fsg/canvas_api.py`。

| 步 | 操作 | 期望 |
|---|---|---|
| 5.1 | 侧栏「飞书账号 → 无限画布」 | 页面直接出画布 UI(进页自动起本地服务) |
| 5.2 | 画布里 | 左侧画布元素 / 顶部工具条 / 右下工具盘 都在,无乱码 |
| 5.3 | F12 Network 看 `/api/bootstrap` | 200,`accounts` 里有本机豆包账号 |
| 5.4 | F12 看 `/api/runs` | 200,数组(没有任务就是 `[]`) |
| 5.5 | F12 看 `/workspace/index.html` 源码 | 末尾有 `__dbaiDolaPublicRequire` 注入脚本 |
| 5.6 | F12 Console | 无 404 / 无 chunk 加载报错 |
| 5.7 | 画布里点「生成视频」 | `/api/runs` POST 200 → 任务进 `/api/runs` 列表 → 完成后节点出片 |
| 5.8 | **贴回来** | 5.3/5.4 的响应 + 5.6 的 console 报错(如果有) |

> 5.5 是验证 1:1 注入脚本是否生效。注入脚本会找 webpack chunk `dbai-dola-confirmation`,
> 并挂 `window.__dbaiDolaConfirmationService`。
> Console 里执行 `!!window.__dbaiDolaConfirmationService` 应为 `true`。
>
> 自动门禁:`python -m app.fsg.check_canvas_api` —— 直接从前端 bundle 里把端点抠出来逐个打,
> 前端加了新端点而后端没跟上,立刻炸。

## 6. 抓一次真实请求(如果 §3 报 710020202)

用 F12 Network 抓豆包页面自己发出的那条 `chat/completion`,把 **Request Body** 原样贴回来。对照点:

```
chat_ability.ability_type        → 应为 17(视频) / 3(生图) / 0(文本)
chat_ability.ability_param        → 字符串化 JSON
  └ input_box_content.user_input_content
  └ model / ratio / duration
option.conversation_init_option.need_ack_conversation → true
option.unique_key / local_conversation_id / bot_id
messages[].content_block[].block_type → 10000(文本) / 10052(图片)
attachments[].image.name → 1.2.6 恒为 "ref.jpg"
```

## 7. 代理池

| 步 | 操作 | 期望 |
|---|---|---|
| 7.1 | `代理池` 页填 secret_id + signature,点「取 IP」 | 入库 N 条 |
| 7.2 | 故意用废代理发一次 | `fail_count` 到 3,自动换号 |
| 7.3 | **贴回来** | `proxy.fetch` 返回 + `fail_count` 变化 |

## 8. 办公(飞书)投递

> 1.2.6 链路: officeInteractionAskBlock → officeVideoConfirmation → 作品库链接 → 下载原片。
> 现在的实现是在**豆包网页里点确认**(2026-12-05: 1.2.6 的 AGWUploadAskHumanResult 服务调用
> 在 rspack 新版豆包下已失效, 详见 PROTOCOL.md §11.1)。

| 步 | 操作 | 期望 |
|---|---|---|
| 8.1 | `办公(飞书)投递` 页,粘贴豆包回复,点「识别回复」 | `office:true` + 作品库链接 |
| 8.2 | 填原对话 id → 点「网页确认并取原片」 | 浏览器打开原对话 → 点掉确认 → 下载 `_作品库原片.mp4` → 回执入库 |
| 8.3 | 点下载 | 落 `作品库原片.mp4` |
| 8.4 | **贴回来** | `office.detect` 的返回 + 真实回复样本 |

> 自动门禁:`python3 -m app.fsg.check_confirm_flow` —— 用假页面跑救援/轮询/办公闭环的逻辑。

## 8.5 二次确认: 救援阶梯(在原对话里追问)

| 步 | 操作 | 期望 |
|---|---|---|
| 8.5.1 | 任务列表 → 某个任务点「查原对话」 | 只读原对话; 认到成片就把任务置成功 |
| 8.5.2 | 点「原对话追问」 | 救援文案**发进原对话**(不是新对话); 同一级不会发第二次 |
| 8.5.3 | 再点一次同一级 | 提示「不会重复发送」 |


## 9. 其它功能页(每页只需 1 次)

| 页 | 最小验证 | 期望 |
|---|---|---|
| 图片生成 | 生图一次 | `ability_type=3` 被接受 |
| 任务列表 | 看任务状态流转 | 状态机与 `stage` 一致 |
| 故事工坊 | 剧本 → 整理分镜 | 台词被逐字核对 |
| 剧本拆分镜 | 发一句 | 文字模型返回分镜 |
| 批量队列 | 导入 Excel | 每条时长校验生效 |
| 配音与口型 | 选原视频+配音 | 时长/口型校验 |
| 素材库/任务库 | 建库 + 加任务 | 名称 ≤30 字 |
| 文案提取 | 提取一次 | `文案提取.txt` / `.srt` |
| 代理池 | 见 §7 | — |
| 救援配置 | 改参数保存 | 生效 |
| 使用教程 | 打开 | 11 段渲染 |

## 10. 要贴回来的东西(汇总)

1. `app/fsg/data.log` 全文(或 `~/.doubaoclient/fsg/logs/`)
2. 每个失败步骤的**完整返回 JSON**
3. 一次真实 `chat/completion` 的 **Request Body**(若 §3 失败)
4. 画布页 F12 的 `/api/channels` 响应 + Console
5. 上面八道门禁的输出

> 有了这些,我能把 31 个联网 op 一次全清,并把 body/字段对齐到与 1.2.6 完全一致。

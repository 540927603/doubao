# -*- coding: utf-8 -*-
"""豆包 DOM 选择器集中管理(热修点: 豆包改版只动这里)。

来源: test10 videoauto/cli/doubao_browser.py 实战沉淀 + 本项目 EXE 引擎适配。
约定: 全部为字符串常量或 JS 源码, 由 engine 各模块引用, 不允许散落硬编码。
"""

# ── 登录墙 / 登录态 ──────────────────────────────────────────────
# 未登录的 /chat/ 页面必渲染的文案(游客态可见, 登录后消失)
WALL_TEXTS = ("扫码登录", "手机号登录", "验证码登录", "短信登录", "立即登录")

# 登录入口按钮(未登录 chat 页右上角)
LOGIN_BTN_SELECTORS = (
    "button:has-text('登录')",
    "a:has-text('登录')",
    "[class*='login']:has-text('登录')",
)

# ── 打开登录面板(2026-11-04 1.0.78 重构, 用户实测首扫 9 次点「登录」全无效) ──
# 旧判据 `childElementCount === 0 && offsetParent !== null` 有三个致命伤:
# 1) 豆包新版「登录」按钮内部嵌 span/div(childElementCount!==0) → 全部被过滤;
# 2) fixed 定位头部里 offsetParent===null → 真按钮被当不可见排除;
# 3) 只发 click 一个事件 → 监听 pointerdown/mousedown 的组件收不到。
# 新版: 文本归一化精确命中 → 向上爬到最近可点击祖先(button/a/[role=button]),
# 可见性用 getBoundingClientRect+computedStyle(fixed 也算可见), 直接派发完整
# 指针事件序列(不被透明浮层 hit-test 拦截)。返回命中描述(如 'button:登录')
# 或 null —— 调用方(doubao_auth.open_login_panel_verified)必须在点击后验证
# 面板真的打开了, 不再"点完即当成功"。
OPEN_LOGIN_PANEL_JS = r"""() => {
    const texts = ['登录', '立即登录'];
    const norm = s => (s || '').replace(/\s+/g, '');
    const CLICKABLE = 'button, a, [role="button"]';
    const vis = el => {
        try {
            const r = el.getBoundingClientRect();
            if (r.width < 4 || r.height < 4) return false;
            if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return false;
            const cs = getComputedStyle(el);
            return cs.display !== 'none' && cs.visibility !== 'hidden' && +cs.opacity !== 0;
        } catch (e) { return false; }
    };
    const fire = el => {
        const r = el.getBoundingClientRect();
        const base = {bubbles: true, cancelable: true, composed: true, view: window,
                      clientX: r.x + r.width / 2, clientY: r.y + r.height / 2};
        const seq = [];
        try { seq.push(new PointerEvent('pointerdown',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mousedown', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new PointerEvent('pointerup',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mouseup', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('click', Object.assign({}, base, {button: 0}))); } catch (e) {}
        for (const ev of seq) { try { el.dispatchEvent(ev); } catch (e) {} }
    };
    const cands = [];
    for (const el of document.querySelectorAll(CLICKABLE)) {
        if (!texts.includes(norm(el.textContent)) || !vis(el)) continue;
        cands.push({el, nest: false, why: el.tagName.toLowerCase() + ':' + norm(el.textContent)});
    }
    if (!cands.length) {
        // 没有现成可点击祖先: 文本节点的最近"可点样式"祖先(嵌套壳按钮), 取 DOM 序第一个
        for (const el of document.querySelectorAll('span, div')) {
            if (el.childElementCount > 1) continue;
            const t = norm(el.textContent);
            if (!texts.includes(t)) continue;
            const p = el.closest(CLICKABLE) || el;
            if (!vis(p)) continue;
            cands.push({el: p, nest: true, why: 'nest:' + p.tagName.toLowerCase() + ':' + t});
            break;
        }
    }
    if (!cands.length) return null;
    cands.sort((a, b) => (a.nest ? 1 : 0) - (b.nest ? 1 : 0));   // 真实控件优先
    const pick = cands[0];
    let target = pick.el;
    if (pick.nest) {
        // 嵌套壳: 顺着唯一可见子链下钻到最深(事件从叶子冒泡, 兼容事件委托)
        while (true) {
            const kids = [...target.children].filter(vis);
            if (kids.length !== 1) break;
            target = kids[0];
        }
    }
    try { target.scrollIntoView({block: 'center'}); } catch (e) {}
    fire(target);
    return pick.why;
}"""

# 登录面板「扫码登录」tab 补点(面板默认停在手机号登录的 AB 变体时不点不出码)。
# 同样走"文本精确命中 + 爬祖先 + 完整指针事件序列", 不再要求叶子节点。
QR_TAB_CLICK_JS = r"""() => {
    const norm = s => (s || '').replace(/\s+/g, '');
    const vis = el => {
        try {
            const r = el.getBoundingClientRect();
            if (r.width < 4 || r.height < 4) return false;
            if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return false;
            const cs = getComputedStyle(el);
            return cs.display !== 'none' && cs.visibility !== 'hidden' && +cs.opacity !== 0;
        } catch (e) { return false; }
    };
    const fire = el => {
        const r = el.getBoundingClientRect();
        const base = {bubbles: true, cancelable: true, composed: true, view: window,
                      clientX: r.x + r.width / 2, clientY: r.y + r.height / 2};
        const seq = [];
        try { seq.push(new PointerEvent('pointerdown',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mousedown', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new PointerEvent('pointerup',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mouseup', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('click', Object.assign({}, base, {button: 0}))); } catch (e) {}
        for (const ev of seq) { try { el.dispatchEvent(ev); } catch (e) {} }
    };
    for (const el of document.querySelectorAll('button, div[role="tab"], a, span, div')) {
        if (norm(el.textContent) !== '扫码登录') continue;
        const target = el.closest('button, div[role="tab"], a, [role="button"]') || el;
        if (!vis(target)) continue;
        fire(target);
        return target.tagName.toLowerCase();
    }
    return null;
}"""

# 面板开着但二维码迟迟不渲染时的"换 tab 重挂载"恢复(2026-11-04 用户失败截图实锤:
# 面板停在扫码登录 tab, 二维码区域只有蓝色占位图, 105s/4 次重导航都没渲染出来;
# 重试一次 23s 出码说明组件重挂载就能唤醒出码)。先切「手机号登录」再切回
# 「扫码登录」→ React 卸载重挂二维码组件 → 重新拉起出码请求。
# 单次 evaluate 内完成(中停 700ms 等 tab 内容渲染), 返回两步是否都命中。
PANEL_TAB_CYCLE_JS = r"""async () => {
    const norm = s => (s || '').replace(/\s+/g, '');
    const vis = el => {
        try {
            const r = el.getBoundingClientRect();
            if (r.width < 4 || r.height < 4) return false;
            if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) return false;
            const cs = getComputedStyle(el);
            return cs.display !== 'none' && cs.visibility !== 'hidden' && +cs.opacity !== 0;
        } catch (e) { return false; }
    };
    const fire = el => {
        const r = el.getBoundingClientRect();
        const base = {bubbles: true, cancelable: true, composed: true, view: window,
                      clientX: r.x + r.width / 2, clientY: r.y + r.height / 2};
        const seq = [];
        try { seq.push(new PointerEvent('pointerdown',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mousedown', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new PointerEvent('pointerup',
            Object.assign({}, base, {pointerId: 1, isPrimary: true, pointerType: 'mouse', button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('mouseup', Object.assign({}, base, {button: 0}))); } catch (e) {}
        try { seq.push(new MouseEvent('click', Object.assign({}, base, {button: 0}))); } catch (e) {}
        for (const ev of seq) { try { el.dispatchEvent(ev); } catch (e) {} }
    };
    const clickText = text => {
        for (const el of document.querySelectorAll('button, div[role="tab"], a, span, div')) {
            if (norm(el.textContent) !== text) continue;
            const target = el.closest('button, div[role="tab"], a, [role="button"]') || el;
            if (!vis(target)) continue;
            fire(target);
            return true;
        }
        return false;
    };
    const phone = clickText('手机号登录');
    await new Promise(r => setTimeout(r, 700));
    const qr = clickText('扫码登录');
    return {phone: phone, qr: qr};
}"""

# 二维码候选(豆包默认登录面板右侧, class 带 hash 后缀)
# 保留旧 combined 列表仅为兼容 selectors_overrides 热修通道; 出码检测已改走
# QR_FIND_BOX_JS(见下), 不再走 combined + locator.first。
QR_SELECTORS = (
    "[class*='qrcode'] svg",   # 豆包默认二维码容器
    "svg[width='162']",        # 兜底: 宽 162 的 svg 通常是二维码
    "canvas",
    "img[src*='qrcode']",
)

# 二维码查找(2026-11-04 出码检测重构): 一次 evaluate 扫描全部候选元素、按优先级
# 取第一个"可见且近方形二维码尺寸"的元素, 返回包围盒 {sel,x,y,width,height} 或 null。
# 为什么不能用旧版 `', '.join(QR_SELECTORS)` + locator.first: 逗号组合选择器的
# .first 取的是 DOM 序第一个命中元素 —— 页面上任何更靠前的隐藏 canvas/svg(播放器/
# 背景动画/弹窗装饰)会把它永久遮蔽, 面板明明已出码也永远判不出(2026-11-04 用户
# 实测: 首扫 105s 报"未找到二维码", 重试一次 69.5s 才出码)。
# 优先级: qrcode 容器后代(信任, 只要求可见) > img[src*='qrcode'] > 162宽svg >
# 近方形裸svg(2026-11-18 加, 面板开着时 100~360px 的近方形 svg 基本只可能是
# 二维码 —— 防豆包 AB 变体改容器 class/宽度后"码在页面上但判不出"; 图标类小
# svg 与插图类大 svg 都被尺寸窗挡掉) > 近方形 canvas(90~520px)。
# 面板未打开(无登录面板文案)时只认 qrcode 容器后代, 防止把装饰性 canvas/svg
# 误当二维码截图给用户扫。
QR_FIND_BOX_JS = r"""() => {
    const sels = ["[class*='qrcode'] svg", "img[src*='qrcode']",
                  "svg[width='162']", "svg", "canvas"];
    const panelOpen = /扫码登录|手机号登录|验证码登录|短信登录/
        .test((document.body && document.body.innerText) || '');
    for (let i = 0; i < sels.length; i++) {
        const relax = (i === 0);
        if (!relax && !panelOpen) break;   // 面板没开时只信 qrcode 容器, 防误判
        const bareSvg = (sels[i] === 'svg');   // 裸 svg 档: 尺寸窗收紧到 100~360
        for (const el of document.querySelectorAll(sels[i])) {
            let r = null;
            try {
                const cs = getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) continue;
                r = el.getBoundingClientRect();
            } catch (e) { continue; }
            const lo = bareSvg ? 100 : 60, hi = bareSvg ? 360 : 520;
            if (!r || r.width < lo || r.height < lo) continue;
            if (r.bottom < 0 || r.right < 0 || r.top > innerHeight || r.left > innerWidth) continue;
            if (!relax) {
                if (r.width > hi || r.height > hi) continue;
                if (Math.abs(r.width - r.height) / Math.max(r.width, r.height) > 0.35) continue;
            }
            return {sel: sels[i], x: r.x, y: r.y, width: r.width, height: r.height};
        }
    }
    return null;
}"""

# ── 弹窗关闭(radix dialog / dialogMask / 无 role 浮层) ─────────────
# 护栏(少一条都会出事):
# - 跳过带二维码/手机号/验证码的容器 —— 那是登录面板, 关了就没码扫了
# - 跳过 class 含 dba- 的 —— 那是我们自己的扩展面板, 不能自己关自己
# - vitalish: 消息气泡/视频卡/下载按钮/编辑器/播放器所在容器是"业务本体",
#   只对它们发 Escape(键盘事件无副作用), 绝不点里面的按钮
# 2026-10-28 问题6修复: 老版把「立即下载」也放进了排除词, 结果「下载豆包电脑版
# 免费领取订阅」弹窗(文案必含"立即下载")永远不关, 盖住输入框挡住发起对话。
# 对齐 test10 现役版(doubao_browser.py _dismiss_popups): 排除词不含 立即下载 ——
# 登录面板已由 svg[class*='qrcode']/canvas/tel输入框/扫码登录 等护栏保住, 不会误关。
# 2026-11-03 1.0.74 实测: 任务#2 chat 在视频任务结束后立即发起, composer 物理点击
# 8s 超时 ×2 → 整任务失败。现有清扫只认 role=dialog/dialogMask, 漏了豆包新版
# 无 role 的全屏引导/更新提示/播放器残留浮层(透明覆盖层照样拦 hit-test)。新增:
# 2) fixed/absolute 且盖住视口≥30% 的大浮层(压住 composer 或近乎全屏才动),
#    优先点右上角×(用户实测: 弹窗右上有关闭钮), 无钮发 Escape;
# 3) 孤儿关闭钮: toast/横幅式提示把×挂在 fixed 容器上, 独立扫一轮。
# 2026-11-04 1.0.78: loginish 护栏加 [class*='qrcode'] —— 登录面板刚 mount、
# 面板文案还没渲染出来的瞬间(慢机实测竞态), 只要有 qrcode 容器在面板里就不许关,
# 防止把刚打开的登录面板当弹窗关掉(首扫失败帮凶之一)。
DISMISS_POPUPS_JS = r"""() => {
    const own = el => !!el.closest('[class*="dba-"]');
    const loginish = el => !!el.querySelector(
            "svg[class*='qrcode'], [class*='qrcode'], canvas, input[type='tel'], input[placeholder*='验证码']")
        || /扫码登录|手机号登录|验证码登录|短信登录|二维码|立即登录/.test(el.innerText || '');
    const vitalish = el => !!el.querySelector(
        "[contenteditable='true'], textarea, [data-testid='receive_message'],"
        + " [data-testid='send_message'], [data-t15-nowm], [data-t15-wm], video");
    const CLOSE_SEL = '[data-slot="dialog-close"], button[aria-label*="关闭"],'
        + ' button[aria-label*="Close"], button[aria-label*="关"],'
        + ' [class*="closeBtn"], [class*="close-btn"], [class*="closeIcon"], button[class*="close"]';
    const visible = el => { const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0; };
    const ESC = {key: 'Escape', code: 'Escape', bubbles: true};
    let n = 0;
    // 关一个弹窗: 能找到关闭钮就点(优先离右上角最近的 —— 用户实测×在右上),
    // 找不到就发 Escape。allowClick=false 时(业务本体)只发 Escape 不点按钮。
    // 已处理过的元素打 data-t15 标记, 同一元素绝不做第二次动作(防重复点/防toggle)。
    const tryClose = (root, allowClick) => {
        if (own(root) || loginish(root)) return;
        if (allowClick) {
            try {
                const cands = Array.from(root.querySelectorAll(CLOSE_SEL)).filter(visible)
                    .filter(b => b.getAttribute('data-t15-dismissed') !== '1');
                if (cands.length) {
                    const rr = root.getBoundingClientRect();
                    cands.sort((a, b) => {
                        const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
                        return ((rr.right - ra.right) ** 2 + (ra.top - rr.top) ** 2)
                            - ((rr.right - rb.right) ** 2 + (rb.top - rr.top) ** 2);
                    });
                    cands[0].setAttribute('data-t15-dismissed', '1');
                    cands[0].click();
                    n++;
                    return;
                }
            } catch (e) {}
        }
        if (root.getAttribute('data-t15-esc') !== '1') {
            root.setAttribute('data-t15-esc', '1');
            root.dispatchEvent(new KeyboardEvent('keydown', ESC));
            n++;
        }
    };
    // ── 1) 常规: radix dialog + dialogMask(老逻辑, 行为保持不变) ──
    const hit = Array.from(document.querySelectorAll(
        '[role="dialog"][data-state="open"], [class*="dialogMask"]'));
    const top = hit.filter(el => !hit.some(o => o !== el && o.contains(el)));
    top.forEach(d => tryClose(d, true));
    // ── 2) 无 role 浮层: fixed/absolute 且盖住视口≥30%, 压住 composer 或近乎全屏
    //      (引导欢迎页/更新提示/播放器残留)才处理, 顶栏侧栏之类的大浮层不碰 ──
    const blocksComposer = r => {
        const ce = document.querySelector("[contenteditable='true']");
        if (!ce) return false;
        const cr = ce.getBoundingClientRect();
        const overlap = !(cr.left > r.right || cr.right < r.left
            || cr.top > r.bottom || cr.bottom < r.top);
        const full = r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9;
        return overlap || full;
    };
    try {
        const vw = innerWidth, vh = innerHeight;
        const floaters = Array.from(document.querySelectorAll('div, section')).filter(el => {
            const cs = getComputedStyle(el);
            if (cs.position !== 'fixed' && cs.position !== 'absolute') return false;
            if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) return false;
            const r = el.getBoundingClientRect();
            if (r.width < vw * 0.3 || r.height < vh * 0.3) return false;
            if (r.width > vw * 1.05 && r.height > vh * 1.05) return false;  // 根容器
            return true;
        });
        floaters.filter(el => !floaters.some(o => o !== el && o.contains(el)))
            .forEach(el => {
                if (!blocksComposer(el.getBoundingClientRect())) return;
                // 含编辑器/消息/视频卡的容器是业务本体: 只发 Escape 防误点
                tryClose(el, !vitalish(el));
            });
    } catch (e) {}
    // ── 3) 孤儿关闭钮: toast/横幅把×挂在 fixed 容器上, 单独扫一轮。
    //      同样必须"压住 composer 或近乎全屏"才动(2026-11-03 证伪: 无此约束会
    //      误点顶栏等正常 fixed 容器里的×) ──
    try {
        Array.from(document.querySelectorAll(CLOSE_SEL)).forEach(b => {
            if (b.getAttribute('data-t15-dismissed') === '1' || !visible(b)) return;
            let p = b.parentElement, fixedHost = null;
            while (p && p !== document.body) {
                if (getComputedStyle(p).position === 'fixed') { fixedHost = p; break; }
                p = p.parentElement;
            }
            if (!fixedHost) return;
            if (own(b) || loginish(fixedHost) || vitalish(fixedHost)) return;
            if (!blocksComposer(fixedHost.getBoundingClientRect())) return;
            b.setAttribute('data-t15-dismissed', '1');
            b.click();
            n++;
        });
    } catch (e) {}
    return n;
}"""

# ── 指纹提取(device_id / web_id / ms_token) ──────────────────────
# 不能瞎编 device_id, 否则 chat API 校验 device_id 与 session 不符会被风控 710022002
EXTRACT_FINGERPRINT_JS = r"""() => {
    const out = {device_id:'', web_id:'', ms_token:''};
    try {
        const tea = localStorage.getItem('__tea_cache_tokens_497858');
        if (tea) { try { const j = JSON.parse(tea); if (j && j.web_id) out.web_id = String(j.web_id); } catch (e) {} }
        const sam = localStorage.getItem('samantha_web_web_id');
        if (!out.web_id && sam) { try { const j = JSON.parse(sam); if (j && j.web_id) out.web_id = String(j.web_id); } catch (e) {} }
        const sl = localStorage.getItem('SLARDARflow_web');
        if (sl) {
            try {
                const padded = sl + '='.repeat((4 - sl.length % 4) % 4);
                const j = JSON.parse(decodeURIComponent(escape(atob(padded))));
                if (j && j.deviceId) out.device_id = String(j.deviceId);
            } catch (e) {}
        }
        out.ms_token = localStorage.getItem('xmst') || localStorage.getItem('msToken') || '';
    } catch (e) {}
    return out;
}"""

# ── 登录态校验(页面层, cookie 层用 context.cookies 判 sessionid) ──
LOGIN_WALL_TEST_JS = r"""() => /扫码登录|手机号登录|验证码登录|短信登录|立即登录/
    .test((document.body && document.body.innerText) || '');"""

# ── 输入框 / 发送(P2-5 实测定案, 2026-10-21 三方法对照实验) ─────────
# 豆包新版 composer: 可见编辑器是 contenteditable(Lexical 富文本), textarea 是隐藏伴生节点。
# 实测: textarea fill / insert_text 只改外观不改编辑器内部模型 → 点发送/回车全部空发;
# 逐字键盘事件(ce.type)才能同步模型 → 点发送按钮后消息真正发出。
COMPOSER_CE = "[contenteditable='true']"
INPUT_TEXTAREA = 'textarea[data-testid="chat_input_input"]'
SEND_BUTTON = '[data-testid="chat_input_send_button"]'

# 发送是否成功: URL 进入会话(/chat/<数字>) 或 出现消息气泡
SENT_STATE_JS = r"""() => ({
    inConv: /^\/chat\/\d+/.test(location.pathname),
    bubbles: document.querySelectorAll(
        '[data-testid="receive_message"], [data-testid="send_message"]').length,
})"""

# ── 服务器远程热修覆盖(P0-4) ─────────────────────────────────────
# 服务器 /api/app/config 下发 selectors_overrides {常量名: 新值}, 豆包改版当天可修,
# 不用重新打包/让几百个客户逐个升级。直接改模块全局: engine 各模块都是
# `selectors.XXX` 属性访问, 改完即全局生效(下次取值读到新选择器)。
OVERRIDES_APPLIED = 0


def apply_overrides(data: dict) -> int:
    """应用服务器下发的选择器覆盖, 返回生效条数。

    护栏: 只接受"已存在的同名常量"且类型匹配(str→str / 列表→元组),
    防止服务端手误注入不存在或类型不对的键把引擎打挂。
    """
    global OVERRIDES_APPLIED
    n = 0
    for k, v in (data or {}).items():
        if not k or k.startswith('_') or k not in globals():
            continue
        cur = globals()[k]
        if isinstance(cur, str) and isinstance(v, str) and v:
            globals()[k] = v
            n += 1
        elif isinstance(cur, (tuple, list)) and isinstance(v, (list, tuple)) and v:
            globals()[k] = tuple(str(x) for x in v)
            n += 1
    OVERRIDES_APPLIED += n
    return n

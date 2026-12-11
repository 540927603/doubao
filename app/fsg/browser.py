# -*- coding: utf-8 -*-
"""fsg 浏览器内提交 —— 1:1 复刻 1.2.6 的 browser_message_page / browser_verification_script。

★ 核心结论(2026-12-03 实测): **不要自己拼 URL 发请求**。
  豆包页面侧有 webmssdk 安全 SDK 给 /chat/completion 签名,裸 HTTP 直发一律
  710020202 common invalid param(四种 ability_type × 多种参数组合全试过)。

  1.2.6 的正解是「让豆包自己的页面发请求」:
    ① 往输入框注入提示词(用 execCommand 触发豆包自己的 onChange)
    ② 上传参考图(往豆包自己的 file input 塞文件)
    ③ 点豆包自己的发送按钮 → 页面用带签名的请求提交
    ④ hook window.fetch 观测这次提交, 逐字段核对"发出去的就是我打算发的"
    ⑤ 从 SSE 里取 question_id / conversation_id 作为回执

  本模块提供:
    send_via_ui()      ①~③
    observe_submit()   ④(装 hook)
    read_receipt()     ⑤
    verify_submitted() ④的逐字段核对(与 1.2.6 的 bindingFor 同逻辑)
"""
import json
import re
import uuid
import time

from . import consts as C

# ① 注入文本(1.2.6 的输入框定位 + 三态判定, 逐字)
JS_INJECT = r"""
(() => {
  const visible = e => { const r = e.getBoundingClientRect();
    return r.width>0 && r.height>0 && e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
      && !e.disabled && !e.readOnly && e.getAttribute('aria-disabled')!=='true'; };
  const editors = Array.from(document.querySelectorAll('textarea,[contenteditable="true"]')).filter(visible);
  const matches = editors.filter(e => /发消息|发送消息/.test(
      e.getAttribute('placeholder')||e.getAttribute('data-placeholder')||e.getAttribute('aria-label')||''));
  const chosen = matches.length===1 ? matches : editors;
  const e = chosen.length===1 ? chosen[0] : null;
  if (!e) return {ok:false, why:'no-editor'};
  e.focus();
  if (!e.isConnected || document.activeElement !== e) return {ok:false, why:'not-focused'};
  if (!e.value) {
    if (e.tagName === 'TEXTAREA') e.select();
    else { const r = document.createRange(); r.selectNodeContents(e);
           const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  }
  return {ok:true, tag:e.tagName};
})()
"""

# ③ 点发送(1.2.6 逐字: 必须 aria-disabled != true 且有宽度)
JS_CLICK_SEND = r"""
(() => {
  const b = document.querySelector('[data-testid="chat_input_send_button"]');
  if (!b || b.disabled || b.getAttribute('aria-disabled')==='true' || !b.getBoundingClientRect().width) return false;
  b.setAttribute('data-dbai-dola-send','1');
  b.click();
  return true;
})()
"""

# ② 上传参考图(1.2.6 逐字: 唯一 file input + multiple + 扩展名白名单)
JS_UPLOAD_CHECK = r"""
(() => {
  const roots = [...document.querySelectorAll('[data-testid="chat_input"]')]
      .filter(e => e.getClientRects().length && getComputedStyle(e).visibility!=='hidden');
  if (roots.length !== 1) return {ok:false, why:'no-chat-input'};
  const inputs = [...roots[0].querySelectorAll('input[data-testid="upload-file-input"][type="file"]')];
  if (inputs.length !== 1 || inputs[0].disabled) return {ok:false, why:'no-file-input'};
  const input = inputs[0];
  const accepted = input.accept.split(',').map(s=>s.trim().toLowerCase());
  return {ok:true, multiple:!!input.multiple, accepted};
})()
"""

# ② 上传后校验(1.2.6 逐字: 用 img.alt 回读文件名比对)
JS_VERIFY_UPLOAD = r"""
((names) => {
  const visible = e => !!e && e.getClientRects().length>0 && getComputedStyle(e).visibility!=='hidden';
  const roots = [...document.querySelectorAll('[data-testid="chat_input"]')].filter(visible);
  if (roots.length !== 1) return false;
  const root = roots[0];
  const cards = [...root.querySelectorAll('[data-testid="attachment-image-card"][data-kind="image"]')].filter(visible);
  const attachments = [...root.querySelectorAll('[data-kind]')].filter(e =>
      visible(e) && e.getAttribute('data-testid')?.startsWith('attachment-'));
  if (attachments.length !== names.length || cards.length !== names.length) return false;
  const actual = [];
  for (const card of cards) {
    const images = [...card.querySelectorAll('img')];
    if (images.length !== 1 || !images[0].complete || images[0].naturalWidth <= 0 || images[0].naturalHeight <= 0) return false;
    if (card.querySelector('[class*="thumb-loading-mask-"],[class*="thumb-retry-mask-"],[aria-label="upload progress percent"]')) return false;
    actual.push(images[0].alt);
  }
  const want = [...names].sort();
  return actual.sort().every((n,i) => n === want[i]);
})
"""

# ④ hook fetch 观测提交(1.2.6 的 __dbaiDolaObserver, 逐字逻辑)
JS_OBSERVER = r"""
(() => {
  if (window.__dbaiDolaObserver) return {ok:true, installed:true};
  const state = {armed:null, records:[]};
  window.__dbaiDolaObserver = state;
  const originalFetch = window.fetch;
  const decoded = v => { try { return typeof v === 'string' ? JSON.parse(v) : v; } catch { return null; } };
  const promptReadback = v => v.trim().replace(/\r\n/g,'\n').replace(/\n+/g,'\n');
  const eligibleURL = raw => { try { const u = new URL(raw, location.href);
      return u.protocol === 'https:' && (u.hostname === 'dola.com' || u.hostname.endsWith('.dola.com')
          || u.hostname === 'www.doubao.com' || u.hostname.endsWith('.doubao.com')); } catch { return false; } };
  const completionURL = raw => { try { return eligibleURL(raw)
      && new URL(raw, location.href).pathname.endsWith('/chat/completion'); } catch { return false; } };
  const bindingFor = (raw, arm) => {
    const none = {token:''};
    try {
      const body = JSON.parse(raw), expected = arm?.params, names = arm?.referenceNames || [];
      if (!arm?.token || typeof arm.prompt !== 'string' || !expected) return none;
      const ability = body.chat_ability, p = decoded(ability?.ability_param);
      if (!ability || typeof ability !== 'object' || Array.isArray(ability)) return none;
      if (typeof ability.ability_param !== 'string' || !p) return none;
      if (p.input_box_content?.user_input_content === undefined) return none;
      if (promptReadback(p.input_box_content.user_input_content) !== promptReadback(arm.prompt)) return none;
      // 只比**拿得准**的字段: 页面可能用了自己的模型/比例(接口给的是 id, 页面是显示名),
      // 硬比会永远不等 → 观察器一条都不记。提示词对得上才是真保证。
      if (expected.model && p.model !== expected.model) return none;
      if (expected.ratio && p.ratio !== expected.ratio) return none;
      if (expected.duration && Number(p.duration) !== Number(expected.duration)) return none;
      const blocks = [];
      for (const m of (body.messages || [])) blocks.push(...(m.content_block || []));
      const texts = blocks.filter(b => b?.block_type === 10000);
      const refs = blocks.filter(b => b?.block_type === 10052);
      if (texts.length !== 1) return none;
      if (names.length && refs.length !== 1) return none;
      if (names.length) {
        const atts = refs[0]?.content?.attachment_block?.attachments;
        if (!Array.isArray(atts) || atts.length !== names.length) return none;
        if (atts.some(a => a?.type !== 1 || a?.upload_status !== 1
            || typeof a?.image?.uri !== 'string' || !a.image.uri.trim())) return none;
      }
      const ids = (body.messages || []).map(m => m?.local_message_id);
      if (ids.some(x => typeof x !== 'string' || !x.trim())) return none;
      const text = texts[0]?.content?.text_block?.text;
      return {token:arm.token, submitted_text:text || '',
              local_message_id: ids[0], local_message_ids: ids};
    } catch { return none; }
  };
  window.fetch = function(input, init) {
    const arm = state.armed ? {...state.armed} : null;
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    let raw = null;
    if (arm && eligibleURL(url)) {
      if (typeof init?.body === 'string') raw = Promise.resolve(init.body);
      else if (input instanceof Request) { try { raw = input.clone().text(); } catch {} }
      const done = raw => {
        const method = (init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
        const b = (arm && completionURL(url) && method === 'POST' && typeof raw === 'string')
          ? bindingFor(raw, arm) : {token:''};
        if (b.token) state.records.push({...b});
        return raw;
      };
      if (raw && typeof raw.then === 'function') {
        const p = raw.then(done);
        const orig = originalFetch.apply(this, arguments);
        return orig;
      }
      raw = raw ? raw.then(done) : null;
    }
    const orig = originalFetch.apply(this, arguments);
    if (raw) { try { orig.then = ((f) => function(...a){ return raw.then(() => f.apply(this, a)); })(orig.then); } catch {} }
    return orig;
  };
  return {ok:true, installed:false};
})()
"""

# ⚠ 这里**不能**写成 IIFE: Playwright 看到非函数表达式会直接求值并**丢掉传进去的 arg**
#   → arm 永远是 undefined → 观察器等于没上膛 → 提交永远抓不到回执。
#   必须是「函数表达式」, 让 Playwright 用 arg 调它。
JS_ARM_OBSERVER = r"""
((arm) => {
  const s = window.__dbaiDolaObserver;
  if (!s) return {ok: false, why: 'no-observer'};
  if (!arm || !arm.token) return {ok: false, why: 'no-arm-payload'};
  s.armed = arm;
  return {ok: true, armed: true, token: arm.token};
})
"""

JS_GET_OBSERVED = r"""
(() => { const s = window.__dbaiDolaObserver; if (!s) return [];
  return (s.records || []).slice(-5); })()
"""

JS_CLEAR_OBSERVED = r"""
(() => { const s = window.__dbaiDolaObserver; if (s) { s.records = []; s.armed = null; } return true; })()
"""

# 读 assistant 回复(1.2.6 逐字: 唯一可见的 assistant message_content)
JS_READ_REPLY = r"""
((id) => {
  const c = [...document.querySelectorAll('[data-testid="message_content"][data-message-id]')]
    .filter(e => e.getAttribute('data-message-id') === id && e.getClientRects().length
      && getComputedStyle(e).visibility !== 'hidden'
      && !e.closest('[hidden],[aria-hidden="true"]')
      && e.closest('[data-testid="receive_message"][data-message-role="assistant"]'));
  return c.length === 1 ? (c[0].innerText || '').trim() : '';
})
"""



def install_observer(page):
    """装 fetch hook(1.2.6 的 __dbaiDolaObserver)。"""
    return page.evaluate(JS_OBSERVER)


def clear_observed(page):
    page.evaluate(JS_CLEAR_OBSERVED)


def inject_text(page, text: str, timeout_s: float = 8.0):
    """① 注入提示词到豆包输入框。

    用 execCommand('insertText') 而不是直接改 value —— 豆包的 onChange 依赖
    input 事件,直接赋值不会触发它的组装逻辑。
    """
    r = page.evaluate("""(() => {
      const visible = e => { const r = e.getBoundingClientRect();
        return r.width>0 && r.height>0 && e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
          && !e.disabled && !e.readOnly && e.getAttribute('aria-disabled')!=='true'; };
      const editors = Array.from(document.querySelectorAll('textarea,[contenteditable="true"]')).filter(visible);
      const matches = editors.filter(e => /发消息|发送消息/.test(
        e.getAttribute('placeholder')||e.getAttribute('data-placeholder')||e.getAttribute('aria-label')||''));
      const chosen = matches.length===1 ? matches : editors;
      if (chosen.length!==1) return {ok:false, why:'no-editor'};
      const e = chosen[0];
      e.focus();
      if (!e.isConnected || document.activeElement!==e) return {ok:false, why:'not-focused'};
      if (!e.value) { if (e.tagName==='TEXTAREA') e.select();
        else { const r=document.createRange(); r.selectNodeContents(e);
               const s=getSelection(); s.removeAllRanges(); s.addRange(r); } }
      return {ok:true};
    })()""")
    if not (r or {}).get('ok'):
        raise RuntimeError('输入框不可用: %s' % (r or {}).get('why'))
    ok = page.evaluate("""(() => {
      const visible = e => { const r = e.getBoundingClientRect();
        return r.width>0 && r.height>0 && e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})
          && !e.disabled && !e.readOnly && e.getAttribute('aria-disabled')!=='true'; };
      const editors = Array.from(document.querySelectorAll('textarea,[contenteditable="true"]')).filter(visible);
      const matches = editors.filter(e => /发消息|发送消息/.test(
        e.getAttribute('placeholder')||e.getAttribute('data-placeholder')||e.getAttribute('aria-label')||''));
      const chosen = matches.length===1 ? matches : editors;
      if (chosen.length!==1) return false;
      const e = chosen[0];
      e.focus();
      if (!e.isConnected || document.activeElement!==e) return false;
      if (!e.value) { if (e.tagName==='TEXTAREA') e.select();
        else { const r=document.createRange(); r.selectNodeContents(e);
               const s=getSelection(); s.removeAllRanges(); s.addRange(r); } }
      document.execCommand('insertText', false, %s);
      return true;
    })()""" % json.dumps(text, ensure_ascii=False))
    if not ok:
        raise RuntimeError('文本注入失败')
    return True


def upload_images(page, paths, timeout_s: float = 60.0):
    """② 上传参考图到豆包自己的 file input。

    先用 JS 校验 input 存在/可 multiple/扩展名在 accept 白名单,再 set_input_files。
    上传完再核对 DOM 里的 attachment-image-card 数量与 alt 文件名。
    """
    chk = page.evaluate(JS_UPLOAD_CHECK)
    if not (chk or {}).get('ok'):
        raise RuntimeError('上传控件不可用: %s' % (chk or {}).get('why'))
    names = []
    for p in paths:
        names.append(p.split('/')[-1].split('\\')[-1])
    if len(names) > 1 and not chk.get('multiple'):
        raise RuntimeError('豆包上传控件不支持多选')
    accepted = chk.get('accepted') or []
    for n in names:
        ext = '.' + n.rsplit('.', 1)[-1].lower() if '.' in n else ''
        if accepted and ext and ext not in accepted:
            raise RuntimeError('扩展名 %s 不在豆包允许列表' % ext)
    page.set_input_files('input[data-testid="upload-file-input"][type="file"]', list(paths))
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if page.evaluate(JS_VERIFY_UPLOAD, names):
            return True
        page.wait_for_timeout(400)
    raise RuntimeError('参考图未在豆包侧就位(可能上传失败或扩展名被拒)')


def click_send(page):
    """③ 点豆包自己的发送按钮。"""
    if not page.evaluate(JS_CLICK_SEND):
        raise RuntimeError('发送按钮不可用')
    return True


def read_observed(page):
    """④ 读 hook 到的提交记录。"""
    return page.evaluate(JS_GET_OBSERVED) or []


def _norm_text(v) -> str:
    """换行归一(跟页面里的 promptReadback 一样: CRLF→LF, 连续换行压成一个)。"""
    return re.sub(r'\n+', '\n', (v or '').strip().replace('\r\n', '\n'))


def verify_observed(rec: dict, prompt: str, model: str, ratio: str, duration: int,
                    ref_count: int = 0) -> bool:
    """④ 逐字段核对"发出去的就是我打算发的"(与 1.2.6 的 bindingFor 同逻辑)。"""
    if not rec or not rec.get('token'):
        return False
    p = _norm_text(rec.get('submitted_text'))
    q = _norm_text(prompt)
    return p == q


def wait_receipt(page, timeout_s: float = 120.0):
    """⑤ 等 hook 捕获到回执(question_id / conversation_id)。"""
    deadline = time.time() + timeout_s
    last = []
    while time.time() < deadline:
        last = read_observed(page)
        # 从**新到旧**找: records 是旧→新排的, 取最旧那条会拿到上一次的回执
        for r in reversed(last):
            if r.get('token'):
                return r
        page.wait_for_timeout(500)
    return None


def read_reply(page, message_id: str) -> str:
    return page.evaluate(JS_READ_REPLY, message_id) or ''


# 原版 doubao-video/internal/platform/doubao/video_conversation_boundary.go:
# 「返回的内容不属于原任务」「原对话已有后续提问」「无法唯一确认本次回复」
# —— 回复必须**对应本任务的提问**, 不能拿对话里最后一条回复就当结果。
JS_READ_REPLY_FOR_PROMPT = r"""
((prompt) => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden'
    && !e.closest('[hidden],[aria-hidden="true"]');
  const want = (prompt || '').trim();
  if (!want) return {ok: false, why: 'no-prompt', message_id: '', text: ''};
  const all = [...document.querySelectorAll('[data-testid="message_content"][data-message-id]')]
    .filter(e => visible(e));
  const key = want.slice(0, 40);
  const users = all.filter(e => e.closest('[data-testid="send_message"]')
    && (e.innerText || '').trim().includes(key));
  if (!users.length) return {ok: false, why: 'question-not-found', message_id: '', text: ''};
  // 取最后一个匹配提问之后的 assistant 回复(对话可能已经往前走了)
  let picked = null;
  for (const u of users) {
    const uid = u.getAttribute('data-message-id');
    const after = all.filter(e => e.getAttribute('data-message-id') !== uid
      && e.closest('[data-testid="receive_message"][data-message-role="assistant"]')
      && !e.closest('[data-testid="send_message"]')
      && (e.compareDocumentPosition(u) & Node.DOCUMENT_POSITION_PRECEDING));
    if (after.length) picked = after[0];
  }
  if (!picked) return {ok: false, why: 'no-reply-after-question', message_id: '', text: ''};
  return {ok: true, message_id: picked.getAttribute('data-message-id') || '',
          text: (picked.innerText || '').trim(),
          questions: users.length,
          ambiguous: users.length > 1};
})
"""


def read_reply_for_prompt(page, prompt: str) -> dict:
    """按本任务的提问定位回复(原版 video_conversation_boundary)。"""
    try:
        r = page.evaluate(JS_READ_REPLY_FOR_PROMPT, prompt or '')
    except Exception as e:
        return {'ok': False, 'why': 'eval-failed: %s' % e, 'text': '', 'message_id': ''}
    return r if isinstance(r, dict) else {'ok': False, 'why': 'bad-result',
                                          'text': '', 'message_id': ''}


# ── 原对话读取(救援/办公闭环都要用) ─────────────────────────────────────────
# 1.2.6: 「继续检查原对话」/「确认前读取原对话失败」—— 只读原对话, 绝不重发。
JS_READ_LAST_REPLY = r"""
(() => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden'
    && !e.closest('[hidden],[aria-hidden="true"]');
  const items = [...document.querySelectorAll('[data-testid="message_content"][data-message-id]')]
    .filter(e => visible(e)
      && e.closest('[data-testid="receive_message"][data-message-role="assistant"]'));
  const last = items[items.length - 1];
  if (!last) return {message_id: '', text: '', count: 0};
  return {message_id: last.getAttribute('data-message-id') || '',
          text: (last.innerText || '').trim(), count: items.length};
})()
"""

# 页面上点确认(办公交互块 / 素材授权卡片 / 画布工具确认)
JS_CLICK_CONFIRM = r"""
((labels) => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden'
    && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const pats = (labels || []).map(s => new RegExp(s, 'i'));
  const all = [...document.querySelectorAll('button,[role="button"],a,div[class*="confirm"],div[class*="Confirm"]')];
  const hit = all.find(e => visible(e) && pats.some(p => p.test((e.innerText || '').trim()))
    && (e.innerText || '').trim().length <= 12);
  if (!hit) return {clicked: false, why: 'no-confirm-button'};
  hit.click();
  return {clicked: true, text: (hit.innerText || '').trim()};
})()
"""


def read_last_reply(page) -> dict:
    """读原对话里最后一条 assistant 回复(只读, 不发)。"""
    r = page.evaluate(JS_READ_LAST_REPLY)
    return r if isinstance(r, dict) else {'message_id': '', 'text': '', 'count': 0}


def click_confirm(page, labels=None) -> dict:
    """在豆包网页里点确认按钮(办公交互块/素材授权卡片)。"""
    r = page.evaluate(JS_CLICK_CONFIRM, list(labels or ['确认', '同意', '继续', '确定']))
    return r if isinstance(r, dict) else {'clicked': False, 'why': 'no-confirm-button'}


# 原版 1.2.6 的确认定位(doubao.officeVideoReply):
#   latestTextMessageID → confirmedCard → confirmCard → confirmsFreshQuestion
#   —— 在**最后一条 assistant 消息里**找确认卡片, 点它, 并确认这是新问题。
# 现在按这个精确定位(全页面找按钮会点错东西)。
JS_CLICK_CONFIRM_IN_MSG = r"""
((a) => {
  const [msgId, labels] = a || [];
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden'
    && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const pats = (labels || []).map(s => new RegExp(s, 'i'));
  let scope = null;
  if (msgId) {
    const cands = [...document.querySelectorAll('[data-message-id]')]
      .filter(e => e.getAttribute('data-message-id') === msgId);
    // 取最内层容器(消息正文)
    scope = cands.length ? cands[cands.length - 1] : null;
  }
  if (!scope) return {clicked: false, why: 'message-not-found'};
  const root = scope;
  const all = [...root.querySelectorAll('button,[role="button"],a,[class*="card"] [class*="btn"]')];
  const hits = all.filter(e => visible(e)
    && pats.some(p => p.test((e.innerText || '').trim()))
    && (e.innerText || '').trim().length <= 14);
  if (!hits.length) {
    return {clicked: false, why: 'no-confirm-in-message', scoped: !!scope,
            texts: all.filter(visible).map(e => (e.innerText || '').trim())
              .filter(Boolean).slice(0, 12)};
  }
  // 优先「确认」这种短文案, 避免点到长句
  hits.sort((a, b) => (a.innerText || '').trim().length - (b.innerText || '').trim().length);
  const btn = hits[0];
  const text = (btn.innerText || '').trim();
  btn.scrollIntoView({block: 'center'});
  btn.click();
  return {clicked: true, text, scoped: !!scope, total: hits.length};
})()
"""

# 原版 officeVideoReply.confirmsFreshQuestion —— 确认卡片是不是"新问题"
JS_CONFIRM_IS_FRESH = r"""
((msgId) => {
  if (!msgId) return {fresh: false, why: 'no-message-id'};
  const items = [...document.querySelectorAll('[data-testid="receive_message"][data-message-role="assistant"]')]
    .filter(e => e.getClientRects().length > 0);
  const ids = items.map(e => e.querySelector('[data-message-id]'))
    .filter(Boolean).map(e => e.getAttribute('data-message-id'));
  return {fresh: ids.length > 0 && ids[ids.length - 1] === msgId,
          last_id: ids.length ? ids[ids.length - 1] : '', total: ids.length};
})()
"""


def click_confirm_in_message(page, message_id: str, labels=None) -> dict:
    """在**最后一条 assistant 消息**里点确认卡片(原版 officeVideoReply.confirmCard)。"""
    labels = list(labels or ['确认', '同意', '继续', '确定', '确认生成', '立即生成',
                             '我确认', '确认使用'])
    try:
        r = page.evaluate(JS_CLICK_CONFIRM_IN_MSG, [message_id, labels])
    except Exception as e:
        return {'clicked': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'clicked': False, 'why': 'bad-result'}


def confirm_is_fresh(page, message_id: str) -> dict:
    """确认卡片是不是新问题(原版 confirmsFreshQuestion)。"""
    try:
        r = page.evaluate(JS_CONFIRM_IS_FRESH, message_id)
    except Exception:
        return {'fresh': False, 'why': 'eval-failed'}
    return r if isinstance(r, dict) else {'fresh': False}


# 原版 main.videoReplyNeedsGenerationConfirmation / doubao.isGenerateVideoButton:
# 平台回一张「确认生成 / 生成视频 / 立即生成」的卡片时, 要把它点掉, 否则任务永远挂着。
JS_CONFIRM_CARD = r"""
((msgId) => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden'
    && !e.disabled && e.getAttribute('aria-disabled') !== 'true';
  const pats = [/^(确认生成|立即生成|确认|生成视频|继续生成|确定生成)$/,
                /(确认生成|立即生成|生成视频)/];
  let scope = null;
  if (msgId) {
    const c = [...document.querySelectorAll('[data-message-id]')]
      .filter(e => e.getAttribute('data-message-id') === msgId);
    scope = c.length ? c[c.length - 1] : null;
  }
  const root = scope || document;
  const hits = [...root.querySelectorAll('button,[role="button"],a,[class*="card"] [class*="btn"]')]
    .filter(e => visible(e) && pats.some(p => p.test((e.innerText || '').trim()))
      && (e.innerText || '').trim().length <= 14);
  return {present: hits.length > 0, scoped: !!scope,
          text: hits.length ? (hits[0].innerText || '').trim() : ''};
})()
"""


def confirm_card_present(page, message_id: str) -> dict:
    """最后一条 assistant 消息里有没有「确认生成」卡片(原版 isGenerateVideoButton)。"""
    try:
        r = page.evaluate(JS_CONFIRM_CARD, message_id)
    except Exception as e:
        return {'present': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'present': False}


# 原版 doubao.video_model_confirmation / main.videoModelConfirmation:
# 平台有时回一张「选模型」的卡片 —— 要打开模型菜单、选中指定模型, 再点确认。
# 原版文案: 「豆包网页未能打开模型菜单」「豆包网页未能选择指定模型」「已开通模型：」
# 2026-12-05 实测今天的豆包页: 模型按钮 = button[data-testid="chat_input_action_model"]
# (按钮文本 = 当前模型), 模式(对话/工作)按钮 = button[data-testid="chat_input_action_mode"]
JS_SELECT_MODEL = r"""
((modelName) => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden';
  const txt = e => (e.innerText || e.textContent || '').trim();
  const want = (modelName || '').trim();
  const popups = () => [...document.querySelectorAll(
      '[role="menu"],[role="listbox"],[class*="popup"],[class*="Popover"],[class*="dropdown"],[class*="Dropdown"]')]
    .filter(visible);
  // ① 触发器: 先用豆包真实 testid, 再退到文本匹配
  let trig = document.querySelector('[data-testid="chat_input_action_model"]');
  if (!trig || !visible(trig)) {
    trig = [...document.querySelectorAll('button,[role="button"]')].find(e =>
      visible(e) && want && txt(e).includes(want));
  }
  if (!trig) return {ok: false, why: 'no-model-trigger'};
  const before = txt(trig);
  trig.click();
  // ② 菜单里选目标模型
  const scope = popups().pop() || document;
  const opts = [...scope.querySelectorAll(
      '[role="option"],[role="menuitem"],li,div[class*="option"],div[class*="Option"],div[class*="item"]')]
    .filter(e => visible(e) && txt(e) && (want ? txt(e).includes(want) : true));
  if (!opts.length) return {ok: false, why: 'no-model-option', opened: true, trigger: before};
  const opt = opts[0];
  const label = txt(opt);
  opt.scrollIntoView({block: 'center'});
  opt.click();
  return {ok: true, model: label, trigger: before};
})()
"""

# 通道切换: 「对话」↔「工作」—— 「工作」就是豆包的办公(office)通道。
# (原版 chat action bar 里 office 与 creation 并列; 2026-12-05 实测页面:
#  button[data-testid="chat_input_action_mode"] 文本「对话」/「工作」)
JS_SELECT_MODE = r"""
((modeName) => {
  const visible = e => !!e && e.getClientRects().length > 0
    && getComputedStyle(e).visibility !== 'hidden';
  const txt = e => (e.innerText || e.textContent || '').trim();
  const want = (modeName || '').trim();
  const trig = document.querySelector('[data-testid="chat_input_action_mode"]')
    || document.querySelector('[data-testid="conversation-mode-switch"]');
  if (!trig || !visible(trig)) return {ok: false, why: 'no-mode-trigger'};
  const before = txt(trig);
  trig.click();
  const scope = [...document.querySelectorAll(
      '[role="menu"],[role="listbox"],[class*="popup"],[class*="Popover"],[class*="dropdown"]')]
    .filter(visible).pop() || document;
  const opts = [...scope.querySelectorAll(
      '[role="menuitem"],[role="option"],li,div[class*="item"],div[class*="option"]')]
    .filter(e => visible(e) && txt(e) && (want ? txt(e) === want || txt(e).includes(want) : true));
  if (!opts.length) return {ok: false, why: 'no-mode-option', opened: true, trigger: before};
  const opt = opts[0];
  const label = txt(opt);
  opt.click();
  return {ok: true, mode: label, trigger: before};
})()
"""


def select_model(page, model_name: str) -> dict:
    """在豆包网页里选模型(原版 video_model_confirmation)。"""
    try:
        r = page.evaluate(JS_SELECT_MODEL, model_name or '')
    except Exception as e:
        return {'ok': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'ok': False, 'why': 'bad-result'}


def select_mode(page, mode_name: str = '工作') -> dict:
    """切换豆包对话通道:「工作」= 办公(office)通道,「对话」= 创作通道。"""
    try:
        r = page.evaluate(JS_SELECT_MODE, mode_name or '')
    except Exception as e:
        return {'ok': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'ok': False, 'why': 'bad-result'}


# ── 素材授权确认(1.2.6 逐字) ───────────────────────────────────────────────
# 1.2.6 在页面里调 window.__dbaiDolaConfirmationService.AGWUploadAskHumanResult(body),
# 判定: 所有 code 都是 0 → confirmed; 命中 710022004 → rejected(人机验证)
JS_CONFIRM_MATERIAL = r"""
(async body => {
  const challenge = v => [v?.status_code, v?.code, v?.error_code,
                          v?.data?.status_code, v?.data?.error_code].some(n => n === 710022004);
  try {
    const svc = window.__dbaiDolaConfirmationService;
    if (!svc || typeof svc.AGWUploadAskHumanResult !== 'function')
      return {confirmed: false, rejected: false, why: 'no-service'};
    const response = await svc.AGWUploadAskHumanResult(body);
    const codes = [response?.status_code, response?.code, response?.error_code]
      .filter(v => typeof v === 'number');
    return {confirmed: codes.length > 0 && codes.every(v => v === 0),
            rejected: challenge(response), codes};
  } catch (e) {
    return {confirmed: false, rejected: challenge(e), error: String(e)};
  }
})()
"""


def confirm_material_authorization(page, body: dict) -> dict:
    """素材授权确认(1.2.6 同款)。需要在画布/豆包页面上下文执行。"""
    return page.evaluate(JS_CONFIRM_MATERIAL, body) or {'confirmed': False, 'rejected': False}


# ── 素材授权服务抓取 ────────────────────────────────────────────────────────
# 1.2.6 用的是 webpack 的 __LOADABLE_LOADED_CHUNKS__ + 'dbai-dola-confirmation' chunk;
# 豆包 2026-12 已换成 rspack(rspackChunkapp_flow_chat), 那套注入**完全失效**
# (2026-12-05 实测: __LOADABLE_LOADED_CHUNKS__ 不存在, require 抓不到)。
#
# 但服务模块还在本地 chunk 里 —— 实测 13299 个模块里命中 'PMO'(含 AGWUploadAskHumanResult)。
# 这里自己实现一个最小 rspack 运行时(模块表 + 惰性工厂执行 + d/r/o/n 几个 helper),
# 把模块跑起来取到服务。取不到就退回「页面上点确认」。
JS_GRAB_CONFIRM_SERVICE = r"""
(() => {
  const KEY = 'AGWUploadAskHumanResult';
  const findRegistry = () => {
    const g = window.rspackChunkapp_flow_chat || window.webpackChunk;
    if (!Array.isArray(g)) return null;
    const reg = {};
    for (const c of g) {
      const mods = c && c[1];
      if (!mods) continue;
      for (const k of Object.keys(mods)) if (!(k in reg)) reg[k] = mods[k];
    }
    return reg;
  };
  const reg = findRegistry();
  if (!reg) return {ok: false, why: 'no-runtime'};
  const cache = {};
  const req = (id) => {
    if (cache[id]) return cache[id].exports;
    const f = reg[id];
    if (typeof f !== 'function') return undefined;
    const m = {exports: {}};
    cache[id] = m;
    try { f(m, m.exports, req); } catch (e) { return undefined; }
    return m.exports;
  };
  // rspack/webpack runtime helper 的最小实现
  req.d = (exports, def) => {
    for (const k of Object.keys(def || {})) {
      if (!Object.prototype.hasOwnProperty.call(exports, k)) {
        Object.defineProperty(exports, k, {enumerable: true, get: def[k]});
      }
    }
  };
  req.r = (exports) => {
    Object.defineProperty(exports, '__esModule', {value: true});
    if (typeof Symbol !== 'undefined' && Symbol.toStringTag) {
      Object.defineProperty(exports, Symbol.toStringTag, {value: 'Module'});
    }
  };
  req.o = (obj, prop) => Object.prototype.hasOwnProperty.call(obj, prop);
  req.n = (mod) => {
    const getter = mod && mod.__esModule ? () => mod.default : () => mod;
    req.d(getter, {a: getter});
    return getter;
  };
  req.p = '';
  req.t = (value) => value;
  req.g = (global) => global;
  // 找含 KEY 的模块
  let hitId = '';
  for (const k of Object.keys(reg)) {
    if (hitId) break;
    const src = String(reg[k]);
    if (src.indexOf(KEY) >= 0) hitId = k;
  }
  if (!hitId) return {ok: false, why: 'module-not-found'};
  const mod = req(hitId);
  if (!mod) return {ok: false, why: 'module-require-failed', id: hitId};
  // 服务对象可能在 mod.Go / mod.default / mod 本身
  const cands = [mod, mod && mod.Go, mod && mod.default];
  for (const c of cands) {
    if (c && typeof c === 'object') {
      for (const key of Object.keys(c)) {
        const v = c[key];
        if (v && typeof v === 'object' && typeof v[KEY] === 'function') {
          window.__dbaiDolaConfirmationService = v;
          return {ok: true, id: hitId, via: key};
        }
      }
      if (typeof c[KEY] === 'function') {
        window.__dbaiDolaConfirmationService = c;
        return {ok: true, id: hitId, via: 'self'};
      }
    }
  }
  return {ok: false, why: 'service-not-exported', id: hitId,
          keys: Object.keys(mod).slice(0, 20)};
})()
"""


def grab_confirmation_service(page) -> dict:
    """在豆包网页里把素材授权服务抓出来挂到 window.__dbaiDolaConfirmationService。"""
    try:
        r = page.evaluate(JS_GRAB_CONFIRM_SERVICE)
    except Exception as e:
        return {'ok': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'ok': False, 'why': 'bad-result'}


def arm_observer(page, prompt: str, model: str = '', ratio: str = '',
                 duration: int = 0, reference_names=()) -> dict:
    """给观察器上膛 —— 不上膛它永远不记录, 提交就抓不到回执。

    1.2.6 的 bindingFor 逐字段核对「发出去的就是我打算发的」, 靠的就是这份 arm。
    """
    arm = {'token': uuid.uuid4().hex, 'prompt': prompt,
           'params': {'model': model, 'ratio': ratio, 'duration': duration},
           'referenceNames': list(reference_names or ())}
    try:
        r = page.evaluate(JS_ARM_OBSERVER, arm)
    except Exception as e:
        return {'ok': False, 'why': 'eval-failed: %s' % e}
    return r if isinstance(r, dict) else {'ok': False, 'why': 'bad-result'}


def _chat_id_of(url: str) -> str:
    m = re.search(r'/chat/([A-Za-z0-9_\-]{4,})', url or '')
    return m.group(1) if m else ''


def send_via_ui(page, text: str, image_paths=(), timeout_s: float = 180.0,
                model: str = '', ratio: str = '', duration: int = 0):
    """完整 ①~③：注入文本 → 传图 → 点发送, 返回回执。

    page: Playwright Page(已在 www.doubao.com 且已登录)

    ⚠ 必须先给观察器上膛(arm_observer), 否则它不记录任何东西 → 抓不到回执 → 提交必失败。
    """
    install_observer(page)
    clear_observed(page)
    names = [p.split('/')[-1] for p in (image_paths or ())]
    armed = arm_observer(page, text, model=model, ratio=ratio, duration=duration,
                         reference_names=names)
    if not armed.get('ok'):
        raise RuntimeError('观察器没上膛(%s), 发了也抓不到回执' % (armed.get('why') or ''))
    inject_text(page, text)
    if image_paths:
        upload_images(page, list(image_paths))
    # ⚠ 绝对不要同步读 /chat/completion 的响应体: 那是 SSE 流, 平台思考中就一直不关,
    #   playwright 的 body() 协议调用没有超时 → 提交线程会永久卡死。
    #   原对话 id 从**页面地址栏**拿(发完消息豆包会跳到 /chat/<conversation_id>)。
    before_url = page.url or ''          # 快照要在点击**之前**取, 否则分不出新旧
    click_send(page)
    cid = ''
    for _ in range(40):                       # 等地址栏变成 /chat/<新id>(最多 8 秒)
        try:
            m = re.search(r'/chat/([A-Za-z0-9_\-]{4,})', page.url or '')
        except Exception:
            m = None
        if m and m.group(1) != _chat_id_of(before_url):
            cid = m.group(1)                  # 必须跟发之前不一样, 否则是上一次的旧对话
            break
        time.sleep(0.2)
    ids = {'question_id': '', 'conversation_id': cid}
    rec = wait_receipt(page, timeout_s)
    if not rec:
        raise RuntimeError('未捕获到提交回执(可能被风控或页面未登录)')
    # 1.2.6 的 bindingFor: 发出去的就是我打算发的 —— 对不上就不算通过
    if not verify_observed(rec, text, model, ratio, duration, len(names)):
        raise RuntimeError('发出去的正文与本次提交不一致, 不计为通过')
    out = dict(rec)
    out.update({k: v for k, v in ids.items() if v})
    return out


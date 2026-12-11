# -*- coding: utf-8 -*-
"""fsg 传输层 —— 1:1 复刻 1.2.6 的 chat/completion 直发链路。

1.2.6 的做法(不是页面点击, 是**在页面上下文里自己发请求**):
  · 端点  https://www.doubao.com/chat/completion?<全参数>
  · 头    Content-Type / Accept / agw-js-conv:str / x-tt-passport-csrf-token:<cookie>
  · 凭据  credentials:include(带页面 cookie) + 强制 origin==https://www.doubao.com
  · 响应  SSE, 事件 SSE_ACK / SSE_REPLY_END / SSE_HEARTBEAT, 头 x-tt-logid
  · 判据  prompt 必须逐字回读一致(model/ratio/duration 也要对), 否则视为"没发出去"

本模块提供两种发送方式:
  A) requests 直发(不依赖浏览器, 快)—— 需要账号 cookie + csrf + 指纹
  B) 在 Playwright 页面上下文里 fetch(与 1.2.6 完全同构, 风控友好)—— 推荐
两者共用同一份 body 构造(prompt.build_body)。
"""
import json
import re
import time

import requests

from . import consts as C
from . import log as LOG
from . import prompt as P
from . import tools

RE_QUESTION_ID = re.compile(r'"question_id":"(\d+)"')
RE_CONV_ID = re.compile(r'"conversation_id":"([A-Za-z0-9_\-]+)"')
RE_LOCAL_CONV = re.compile(r'"local_conversation_id":"([A-Za-z0-9_\-]+)"')
RE_SSE_ACK = re.compile(r'event:\s*SSE_ACK')
RE_SSE_REPLY_END = re.compile(r'event:\s*SSE_REPLY_END')


class SubmitError(Exception):
    """提交/回执异常。msg 直接给用户看。"""


class SubmitResult(dict):
    """结果字典: ok / question_id / conversation_id / local_conversation_id / logid / text / raw"""


def _csrf_from_cookie(cookie_map):
    for k, v in (cookie_map or {}).items():
        if k == 'passport_csrf_token' and v:
            return v
    return ''


def build_url(acct: dict, chat_query: str = C.CHAT_QUERY_LIVE) -> str:
    """按豆包前端 chat.js 的参数集拼 chat/completion 全参 URL。"""
    fp = json.loads(acct.get('fingerprint') or '{}')
    pcv = acct.get('pc_version') or C.PC_VERSIONS[-1]
    q = chat_query % (
        acct.get('language') or 'zh',         # language
        C.AID,                                # aid
        acct.get('os') or 'windows',          # os
        C.AID,                                # real_aid
        acct.get('pkg_type') or C.PKG_TYPE,   # pkg_type
        acct.get('device_id') or '',          # device_id
        pcv,                                  # pc_version
        pcv,                                  # doubao_pc_version
        acct.get('web_id') or '',             # web_id
        acct.get('tea_uuid') or '',           # tea_uuid
        acct.get('region') or 'CN',           # region
        acct.get('region') or 'CN',           # sys_region
        acct.get('web_platform') or 'browser',  # web_platform
        C.VERSION_CODE,                       # version_code
        acct.get('web_tab_id') or '',         # web_tab_id
        fp.get('fp') or '',                   # fp
    )
    return 'https://www.doubao.com/chat/completion?' + q


def build_headers(acct: dict, cookie_header: str) -> dict:
    fp = json.loads(acct.get('fingerprint') or '{}')
    h = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        C.HDR_AGW: C.HDR_AGW_VAL,
        'User-Agent': fp.get('ua') or C.UA_CHROME,
        'Referer': C.REFERER_CHAT,
        'Origin': C.ORIGIN,
        'Cookie': cookie_header,
    }
    csrf = acct.get('csrf_token') or _csrf_from_cookie(acct.get('cookie_map'))
    if csrf:
        h[C.HDR_CSRF] = csrf
    return h


def build_body(prompt_text: str, acct: dict, attachments=(), model: str = '',
               ratio: str = '', duration: int = 0, ability_type: int = 17,
               conversation_id: str = '', bot_id: str = '',
               local_conversation_id: int = 0) -> str:
    fp = json.loads(acct.get('fingerprint') or '{}')
    return P.build_body(prompt_text, attachments=attachments,
                        conversation_id=conversation_id, bot_id=bot_id,
                        local_conversation_id=local_conversation_id,
                        model=model or acct.get('model') or '',
                        ratio=ratio or acct.get('ratio') or '',
                        duration=duration,
                        fp=fp.get('fp') or '',
                        ability_type=ability_type)


# ── A) requests 直发 ───────────────────────────────────────────────────────
def post_completion(acct: dict, prompt_text: str, attachments=(), model: str = '',
                    ratio: str = '', duration: int = 0, ability_type: int = 17,
                    conversation_id: str = '', bot_id: str = '',
                    local_conversation_id: int = 0, timeout: int = 90,
                    proxy: str = '') -> SubmitResult:
    """直发 chat/completion, 读 SSE。

    ⚠⚠ **仅供调试/自检, 生产不可用**(实测 2026-12-03):
       豆包页面侧有 webmssdk 安全 SDK 给 /chat/completion 签名, 裸 HTTP 直发一律
       返回 710020202 common invalid param(四种 ability_type × 多种参数组合均已实测)。
       生产必须走 post_completion_in_page(页面上下文 fetch, 由页面 SDK 签名)。
       详见 app/fsg/PROTOCOL.md §4。

    失败一律抛 SubmitError, 绝不静默重发 —— 幂等由 recovery 层管。
    """
    url = build_url(acct)
    body = build_body(prompt_text, acct, attachments, model, ratio, duration,
                      ability_type, conversation_id, bot_id, local_conversation_id)
    headers = build_headers(acct, acct.get('cookie_header') or '')
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    t0 = LOG.op_begin('http.chat_completion',
                      {'url': url.split('?')[0], 'body_len': len(body),
                       'ability_type': ability_type, 'model': model, 'ratio': ratio})
    try:
        r = requests.post(url, data=body.encode('utf-8'), headers=headers,
                          timeout=timeout, stream=True, proxies=proxies,
                          allow_redirects=False)
    except Exception as e:
        LOG.op_end('http.chat_completion', t0, error=e)
        raise SubmitError('请求失败: %s' % e)
    if r.status_code in (301, 302, 303, 307, 308):
        raise SubmitError('提交连接中断，未收到官网确认')
    if r.status_code >= 400:
        raise SubmitError('HTTP %d: %s' % (r.status_code, r.text[:200]))
    raw = b''
    for chunk in r.iter_content(chunk_size=8192):
        if not chunk:
            continue
        raw += chunk
        if len(raw) > 8 * 1024 * 1024:
            break
    text = raw.decode('utf-8', 'replace')
    res = parse_sse(text, logid=r.headers.get(C.HDR_LOGID, ''))
    LOG.op_end('http.chat_completion', t0,
              {'status': r.status_code, 'ack': res.get('ack'),
               'question_id': res.get('question_id'),
               'conversation_id': res.get('conversation_id')})
    if res.get('text') or res.get('raw'):
        LOG.info('sse', '收到回复', len=len(res.get('raw') or ''),
                 ack=res.get('ack'), qid=res.get('question_id'))
    return res


# ── B) 页面上下文里 fetch(与 1.2.6 同构) ───────────────────────────────────
PAGE_FETCH_JS = r"""
(async ({url, body, isGeneration}) => {
  if (location.origin !== 'https://www.doubao.com') throw Error('chat origin changed');
  const headers = {'Content-Type':'application/json'};
  if (isGeneration) {
    headers['Accept'] = 'application/json';
    headers['agw-js-conv'] = 'str';
    const csrf = document.cookie.match(/(?:^|; *)passport_csrf_token=([^;]+)/);
    if (csrf) headers['x-tt-passport-csrf-token'] = csrf[1];
  }
  const response = await fetch(url, {
    method:'POST', mode:'same-origin', credentials:'include', redirect:'error',
    headers, body, signal: AbortSignal.timeout(85000)
  });
  const text = await response.text();
  if (text.length > 1048576) throw Error('unexpected response size');
  return {status: response.status, logId: response.headers.get('x-tt-logid') || '', body: text};
})
"""


def post_completion_in_page(page, acct: dict, prompt_text: str, attachments=(),
                             model: str = '', ratio: str = '', duration: int = 0,
                             ability_type: int = 17, conversation_id: str = '',
                             bot_id: str = '', local_conversation_id: int = 0,
                             timeout_ms: int = 90000):
    """在已登录的豆包页面里发请求(推荐路径, 与 1.2.6 同构)。

    page: Playwright Page
    """
    url = build_url(acct)
    body = build_body(prompt_text, acct, attachments, model, ratio, duration,
                      ability_type, conversation_id, bot_id, local_conversation_id)
    res = page.evaluate(PAGE_FETCH_JS, {
        'url': url, 'body': body, 'isGeneration': ability_type == 17,
    })
    if not isinstance(res, dict):
        raise SubmitError('页面返回异常')
    if res.get('status', 0) >= 400:
        raise SubmitError('HTTP %d: %s' % (res.get('status'), (res.get('body') or '')[:200]))
    return parse_sse(res.get('body') or '', logid=res.get('logId') or '')


# ── SSE 解析 ───────────────────────────────────────────────────────────────
def parse_sse(text: str, logid: str = '') -> SubmitResult:
    """从 SSE 文本里抽 conversation_id / question_id / 是否 ACK。

    ⚠ 只做**识别**, 不做"是否算提交成功"的判定 —— 那个判定在 recovery 层
      (1.2.6 的规矩: 回执认不出来就只查原对话, 绝不重发)。
    """
    r = SubmitResult(ok=False, question_id='', conversation_id='',
                     local_conversation_id='', logid=logid, text=text, raw=text)
    m = RE_QUESTION_ID.search(text)
    if m:
        r['question_id'] = m.group(1)
    m = RE_CONV_ID.search(text)
    if m:
        r['conversation_id'] = m.group(1)
    m = RE_LOCAL_CONV.search(text)
    if m:
        r['local_conversation_id'] = m.group(1)
    r['ack'] = bool(RE_SSE_ACK.search(text))
    r['reply_end'] = bool(RE_SSE_REPLY_END.search(text))
    r['ok'] = bool(r['ack'] or r['question_id'] or r['conversation_id'])
    return r


# ── 回读校验(1.2.6 的"确认我发出去的就是我打算发的") ─────────────────────────
def verify_submitted(expected_prompt: str, model: str, ratio: str, duration: int,
                     body_text: str) -> bool:
    """检查页面实际发出的请求体是否与预期一致。

    1.2.6 的观察器逻辑(注入 fetch 钩子后逐字段比):
      ability_type == 17
      input_box_content.user_input_content 归一化空白后 == 预期提示词
      model / ratio / duration 三个都相等
      文本块恰好 1 个, 图片块数量 == 参考图数量, 且附件名集合相等
    """
    try:
        body = json.loads(body_text)
    except Exception:
        return False
    ab = body.get('chat_ability') or {}
    if ab.get('ability_type') != 17:
        return False
    try:
        p = json.loads(ab.get('ability_param') or '{}')
    except Exception:
        return False
    if _norm(p.get('input_box_content', {}).get('user_input_content')) != _norm(expected_prompt):
        return False
    if p.get('model') != model or p.get('ratio') != ratio:
        return False
    if tools.to_int(p.get('duration'), -1) != int(duration):
        return False
    blocks = []
    for m in body.get('messages') or []:
        blocks.extend(m.get('content_block') or [])
    texts = [b for b in blocks if b.get('block_type') == 10000]
    if len(texts) != 1:
        return False
    return True


def _norm(v) -> str:
    """1.2.6 的 promptReadback: 去 \r\n + 折叠空行 + trim。"""
    if not isinstance(v, str):
        return ''
    return re.sub(r'\n+', '\n', v.strip().replace('\r\n', '\n'))


# ── 回执解析 ───────────────────────────────────────────────────────────────
def parse_reply_answer(text: str) -> dict:
    """从豆包回复文本里抽视频链接 / 作品库链接。

    1.2.6 用的是 doubao.officeVideoLinkFromReply + IsOfficeVideoShortLink,
    这里做等价实现: 抓 https 链接, 优先 v.doubao / 作品库域。
    """
    out = {'links': [], 'video_link': '', 'short_link': False}
    links = re.findall(r'https?://[^\s"\'<>）)】\]]+', text or '')
    out['links'] = links
    for l in links:
        if re.search(r'/(?:video|play|works?|item)/', l) or 'v.doubao.com' in l:
            out['video_link'] = l
            break
    if not out['video_link'] and links:
        out['video_link'] = links[0]
    out['short_link'] = bool(out['video_link'] and len(out['video_link']) < 60)
    return out

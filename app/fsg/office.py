# -*- coding: utf-8 -*-
"""fsg 办公(飞书)投递 —— 1:1 复刻 1.2.6 的 doubao.office* 系列。

对应二进制:
  doubao.officeVideoConfirmation              提交办公确认
  doubao.officeInteractionAskBlock.UnmarshalJSON  解析回复里的交互询问块
  doubao.officeVideoToolStarted               办公工具已启动
  doubao.pendingOfficeQuestion                待回答问题
  doubao.officeReplyText                      读取回答
  doubao.keepOfficeVideoReply                 保留该回复(幂等)
  doubao.officeVideoLinkFromReply             从回复解析作品库视频链接
  doubao.IsOfficeVideoShortLink               短链判定
  doubao.validOfficeVideoDeliveryURL          投递 URL 校验
  doubao.DownloadOfficeVideoDelivery          下载投递产物

1:1 文案:
  quota exhausted: 办公额度已用完
  当前账号的作品列表未匹配到这条视频；原视频已保留
  原片查询达到作品列表上限，本次未完成匹配，原视频已保留
  已保存豆包作品库原片（%d×%d）
"""
import json
import os
import re
import time
import uuid

from . import client as CL
from . import db

ERR_QUOTA = 'quota exhausted: 办公额度已用完'
ERR_NOT_MATCHED = '当前账号的作品列表未匹配到这条视频；原视频已保留'
ERR_LIST_LIMIT = '原片查询达到作品列表上限，本次未完成匹配，原视频已保留'

RE_LINK = re.compile(r'https?://[^\s"\'<>）)】\]]+')
RE_OFFICE_BLOCK = re.compile(r'(?is)office[_a-z]*|办公')
RE_WORK = re.compile(r'(?i)works?/(\d+)|vid[=:"]+([A-Za-z0-9_\-]{8,})')
RE_VID = re.compile(r'(?m)^comment=vid:(v[a-z0-9]{20,50})\r?$')


class OfficeError(Exception):
    pass


def _now():
    return int(time.time())


def detect_office_block(reply_text: str) -> dict:
    """从豆包回复里认「办公」交互块。

    1.2.6 是按 content_block 结构认的(officeInteractionAskBlock.UnmarshalJSON);
    这里做等价识别: 回复里出现办公/作品库痕迹 + 可解析的视频链接。
    另外把 officeInteractionAskBlock 本身认出来(有它才能提交确认)。
    """
    t = reply_text or ''
    links = RE_LINK.findall(t)
    video_link = ''
    for l in links:
        if re.search(r'/(?:video|play|works?|item)/', l) or 'v.doubao.com' in l:
            video_link = l
            break
    if not video_link and links:
        video_link = links[0]
    vid = ''
    m = RE_VID.search(t)
    if m:
        vid = m.group(1)
    else:
        m2 = RE_WORK.search(t)
        if m2:
            vid = m2.group(1) or m2.group(2) or ''
    is_office = bool(RE_OFFICE_BLOCK.search(t)) or '作品库' in t
    out = {'office': is_office, 'video_link': video_link,
           'short_link': bool(video_link) and len(video_link) < 60,
           'vid': vid, 'links': links[:10]}
    ask = extract_ask_block(t)
    out['ask_block'] = ask.get('block') if ask.get('ok') else None
    return out



def valid_delivery_url(url: str) -> bool:
    """1.2.6: validOfficeVideoDeliveryURL"""
    if not url or not url.startswith('http'):
        return False
    return bool(re.search(r'/(?:video|play|works?|item)/', url) or 'v.doubao.com' in url)


def save_receipt(account_id: int, conversation_id: str, question_id: str,
                 video_link: str, short_link: bool, uri: str = '',
                 downloaded_path: str = '') -> str:
    rid = 'ofc_%s' % uuid.uuid4().hex      # 同一秒两次确认也不会撞主键
    db.ex('INSERT INTO fsg_office_receipts(id,account_id,conversation_id,question_id,'
          'video_link,short_link,uri,downloaded_path,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
          (rid, account_id, conversation_id, question_id, video_link,
           1 if short_link else 0, uri, downloaded_path, _now()))
    return rid


def list_receipts(account_id: int = 0) -> list:
    if account_id:
        return [dict(r) for r in db.q(
            'SELECT * FROM fsg_office_receipts WHERE account_id=? ORDER BY id DESC', (account_id,))]
    return [dict(r) for r in db.q('SELECT * FROM fsg_office_receipts ORDER BY id DESC')]


def note_from_reply(account_id: int, reply_text: str) -> bool:
    """回复里认出办公痕迹 → 标记该账号具备办公(飞书)能力。"""
    from . import account as A
    return A.note_office_from_reply(account_id, reply_text)


def extract_delivery_link(reply_text: str) -> str:
    """1.2.6: officeVideoLinkFromReply —— 从回复里解析作品库视频链接。

    ⚠ 只认**投递 URL**(原版 validOfficeVideoDeliveryURL): 回复里随便一个链接
    (比如 /chat/xxx)不能当成片, 否则任务会被误判成已完成。
    """
    d = detect_office_block(reply_text)
    link = d.get('video_link') or ''
    if link and not valid_delivery_url(link):
        # 兜底: 在所有链接里再找一个像投递地址的
        for l in (d.get('links') or ()):
            if valid_delivery_url(l):
                return l
        return ''
    return link


def download_delivery(link: str, out_path: str, cookie_header: str = '',
                      timeout: int = 180) -> str:
    """1.2.6: DownloadOfficeVideoDelivery —— 下载投递产物。"""
    import requests
    if not valid_delivery_url(link):
        raise OfficeError(ERR_NOT_MATCHED)
    headers = {'User-Agent': CL.C.UA_CHROME}
    if cookie_header:
        headers['Cookie'] = cookie_header
    try:
        r = requests.get(link, headers=headers, timeout=timeout, stream=True)
    except Exception as e:
        raise OfficeError('下载失败: %s' % e)
    try:
        if r.status_code >= 400:
            raise OfficeError('下载失败: HTTP %d' % r.status_code)
        os_dir = out_path.rsplit('/', 1)[0] if '/' in out_path else '.'
        try:
            os.makedirs(os_dir, exist_ok=True)
            with open(out_path, 'wb') as f:
                for c in r.iter_content(1 << 16):
                    if c:
                        f.write(c)
        except OfficeError:
            raise
        except Exception as e:
            raise OfficeError('保存失败: %s' % e)
    finally:
        try:
            r.close()
        except Exception:
            pass
    return out_path


# ── 办公确认闭环(1.2.6: officeVideoConfirmation → 作品库原片) ────────────────
# 1.2.6 的原话: 「请在已打开的豆包网页确认」「按豆包页面提示确认」
# —— 确认动作发生在**豆包网页里**(不是私有 API), 所以这里驱动页面点确认。
def _find_action_items(node, out, depth=0):
    """递归找所有带 action_type 的项(响应结构名不确定, 别写死 key)。"""
    if depth > 6:
        return
    if isinstance(node, dict):
        if 'action_type' in node:
            out.append(node)
        for v in node.values():
            _find_action_items(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _find_action_items(v, out, depth + 1)


def parse_action_bar(data) -> dict:
    """从动作栏配置里认出 office(办公) / creation(创作) 两个 action。

    原版 1.2.6 的 action 项结构(从二进制抠的):
      ActionType json:"action_type"  StatusCode/StatusDesc  CreateTime  NextCursor
      OptionList json:"option_list"  Downlink json:"downlink_body"  VideoParam json:"video_param"
    option_list 里每个 option: {type, value, options:[{show_name,value,background_url}]}

    响应外层 key 名不确定(端点是从原版抠的, 结构没抓到), 所以**递归找**带 action_type 的项,
    不写死 key。
    """
    items = []
    _find_action_items(data, items)
    out = {'office': False, 'creation': False, 'actions': []}
    for it in items:
        at = str(it.get('action_type') or '')
        rec = {'action_type': at,
               'status_code': it.get('status_code'),
               'status_desc': it.get('status_desc'),
               'options': it.get('option_list') or []}
        low = at.lower()
        if 'office' in low:
            out['office'] = True
        elif 'creation' in low:
            out['creation'] = True
        out['actions'].append(rec)
    out['has_office'] = out['office']
    return out


def fetch_action_bar(cookie_header: str, ua: str = CL.C.UA_CHROME,
                     proxy: str = '') -> dict:
    """拉动作栏配置(判断账号有没有办公额度)。"""
    from . import upload as U
    raw = U.action_bar_conf(cookie_header, ua=ua, proxy=proxy)
    out = parse_action_bar(raw)
    out['raw_keys'] = list(raw.keys())[:12] if isinstance(raw, dict) else []
    return out


def select_channel(account_id: int, mode: str = '工作') -> dict:
    """在豆包网页里切换通道:「工作」= 办公(office), 「对话」= 创作(creation)。

    原版 chat 的 action bar 里 office 与 creation 并列(豆包网页上是「对话/工作」两个按钮),
    账号绑了飞书租户才有办公额度 —— 通道选错, 平台就不给办公能力。
    """
    from . import browser as BR
    from . import browser_session as BS
    want = mode or '工作'
    try:
        sess = BS.get_session(BS.session_key_for(account_id))
        sess.start()
        sess.open_chat()
        r = sess.run(lambda: BR.select_mode(sess.page, want))
    except Exception as e:
        return {'ok': False, 'why': '在豆包网页切换通道失败: %s' % e, 'mode': want}
    if not isinstance(r, dict):
        r = {'ok': False, 'why': 'bad-result'}
    r.setdefault('mode', want)
    return r


CONFIRM_LABELS = ('确认', '同意', '继续', '确定', '去确认', '确认使用')

# 素材授权/办公交互块的字段(从原版 AI.exe 的结构体定义逐字抠出来的):
#   doubao.officeInteractionAskBlock{
#       ContentBlock json:"content_block"
#       DownlinkBody json:"downlink_body"
#       SessionToken json:"session_token"
#       Request      json:"raw_req_msg_id_str"
#       Reply        json:"bot_reply_message_id"
#   }
ASK_BLOCK_KEYS = ('downlink_body', 'session_token',
                  'raw_req_msg_id_str', 'bot_reply_message_id')


ASK_SCAN_LIMIT = 262144      # 只扫尾部 256KB(交互块总在回复末尾)
ASK_BRACE_LIMIT = 65536      # 单个候选对象最多扫 64KB


def _match_brace(text: str, start: int) -> int:
    """从 text[start]=='{' 起找配对的 '}'(认字符串里的括号); 找不到返回 -1。"""
    depth = 0
    in_str = False
    esc = False
    limit = min(len(text), start + ASK_BRACE_LIMIT)
    for i in range(start, limit):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == '\\':
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i
    return -1


def extract_ask_block(raw) -> dict:
    """从平台回复里认出 officeInteractionAskBlock。

    raw 可以是: SSE 文本 / 纯 JSON / 已经抠出来的 dict。
    认出来返回 {'ok':True, 'block': {...}}，认不出返回 ok=False。

    实现说明: 以 'downlink_body' 为锚点往两边找配对的花括号 —— 逐个 '{' 重扫是 O(n²),
    大回复(几百 KB 的 SSE)能跑到 100 秒, 会把请求线程挂死。
    """
    if isinstance(raw, dict):
        if all(k in raw for k in ASK_BLOCK_KEYS):
            return {'ok': True, 'block': raw}
        raw = raw.get('raw') or raw.get('text') or json.dumps(raw, ensure_ascii=False)
    if not isinstance(raw, str) or not raw.strip():
        return {'ok': False, 'why': 'empty'}
    text = raw[-ASK_SCAN_LIMIT:]
    idx = 0
    while True:
        i = text.find('downlink_body', idx)
        if i < 0:
            break
        idx = i + 1
        start = text.rfind('{', 0, i)
        tries = 0
        while start >= 0 and tries < 6:
            tries += 1
            end = _match_brace(text, start)
            if end < 0:
                break
            try:
                obj = json.loads(text[start:end + 1])
            except Exception:
                obj = None
            if isinstance(obj, dict) and all(k in obj for k in ASK_BLOCK_KEYS):
                return {'ok': True, 'block': obj}
            start = text.rfind('{', 0, start)
    return {'ok': False, 'why': 'no-ask-block'}


def confirm_material_by_api(cookie_header: str, block: dict,
                            ua: str = CL.C.UA_CHROME, proxy: str = '') -> dict:
    """素材授权确认 —— 走原版的真端点(不是页面服务)。

    原版: AGWUploadAskHumanResult(body) → POST /alice/office/tool_local/upload_ask_human_result
    这里: 直接把平台下发的 downlink_body 回传给同一个端点。
    """
    from . import upload as U
    body = block.get('downlink_body') if isinstance(block, dict) else None
    if not isinstance(body, dict) or not body:
        return {'confirmed': False, 'rejected': False, 'why': 'no-downlink-body'}
    try:
        res = U.upload_ask_human_result(cookie_header, body, ua=ua, proxy=proxy)
    except Exception as e:
        return {'confirmed': False, 'rejected': False, 'error': str(e)}
    if not isinstance(res, dict):
        return {'confirmed': False, 'rejected': False, 'response': res}
    data = res.get('data') if isinstance(res.get('data'), dict) else {}
    codes = [v for v in (data.get('code'), data.get('status_code'),
                         res.get('code'), res.get('status_code'))
             if isinstance(v, int)]
    if 710022004 in codes:            # 人机验证 —— 要人工处理, 别重试
        return {'confirmed': False, 'rejected': True, 'codes': codes}
    if codes and all(v == 0 for v in codes):
        return {'confirmed': True, 'rejected': False, 'codes': codes}
    return {'confirmed': False, 'rejected': False, 'codes': codes, 'response': res}


def confirm_in_page(account_id: int, conversation_id: str,
                    labels=CONFIRM_LABELS) -> dict:
    """在豆包网页里点掉办公确认卡片。

    定位方式照搬原版 1.2.6(doubao.officeVideoReply):
      latestTextMessageID → 确认是不是新问题 → 在**那条消息里**找确认卡片 → 点它
    (不要在全页面找"确认"按钮 —— 会点到别的按钮上)
    """
    from . import browser as BR
    from . import browser_session as BS
    try:
        sess = BS.get_session(BS.session_key_for(account_id))
        sess.open_conversation(conversation_id)
        before = sess.read_last_reply()
        msg_id = (before or {}).get('message_id') or ''
        fresh = (sess.run(lambda: BR.confirm_is_fresh(sess.page, msg_id))
                 if msg_id else {'fresh': False})
        clicked = sess.run(lambda: BR.click_confirm_in_message(sess.page, msg_id, list(labels)))
        if not clicked.get('clicked'):
            # 退一步: 全页面找(原版还有「原对话需要确认选项」的兜底路径)
            clicked = sess.run(lambda: BR.click_confirm(sess.page, list(labels)))
        if not clicked.get('clicked'):
            return {'ok': False, 'message': '豆包网页里没有可点的确认按钮(%s)'
                                         % (clicked.get('why') or ''),
                    'reply': (before or {}).get('text') or ''}
        import time as _t
        _t.sleep(2.0)
        after = sess.read_last_reply()
        return {'ok': True, 'clicked': clicked.get('text') or '',
                'message_id': msg_id, 'fresh': bool(fresh.get('fresh')),
                'reply': (after or {}).get('text') or '',
                'reply_changed': (after or {}).get('text') != (before or {}).get('text')}
    except Exception as e:
        return {'ok': False, 'message': '在豆包网页确认失败: %s' % e}


def confirm_and_deliver(account_id: int, conversation_id: str, out_path: str = '',
                         cookie_header: str = '') -> dict:
    """办公(飞书)确认闭环: 网页点确认 → 认作品库链接 → 下载原片 → 存回执。

    1.2.6 链路: officeInteractionAskBlock → officeVideoConfirmation
              → officeVideoLinkFromReply → DownloadOfficeVideoDelivery
    """
    conv = str(conversation_id or '').strip()
    if not conv:
        raise OfficeError('缺少原对话 id')
    c = confirm_in_page(account_id, conv)
    if not c.get('ok'):
        raise OfficeError(c.get('message') or '确认失败')
    reply = c.get('reply') or ''
    link = extract_delivery_link(reply)
    if not link:
        raise OfficeError(ERR_NOT_MATCHED)
    if not out_path:
        from . import paths
        out_path = os.path.join(paths.data_dir('delivery'), '作品库原片.mp4')
    path = download_delivery(link, out_path, cookie_header)
    rid = save_receipt(account_id, conv, '', link, len(link) < 60, '', path)
    note_from_reply(account_id, reply)
    return {'ok': True, 'receipt_id': rid, 'link': link, 'path': path,
            'reply': reply[:200]}

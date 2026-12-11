# -*- coding: utf-8 -*-
"""fsg 豆包对话 —— 1:1 复刻 1.2.6 的 chat 模块(会话存储 + 流式 + 生成)。

对应二进制:
  doubao.chat.sender_submit_recovered   发送
  doubao.chat.sender_stream_recovered   SSE 流式
  doubao.chat.delta_collector_recovered 增量收集
  doubao.chat.completion_body_recovered 请求体
  doubao.chat.structured_reply           结构化回复
  main.chat_conversations / chat_messages 表

请求体走 ability_type=3(普通文本) —— 与视频(17)同一个模板, 只是 chat_ability.ability_type 不同。
"""
import json
import os
import re
import time

import requests

from . import client as CL
from . import consts as C
from . import db

MODE_CHAT = 'chat'
MODE_IMAGE = 'image'
MODE_VIDEO = 'video'

RE_THINK = re.compile(r'(?s)<think>.*?</think>')
RE_CODE_BLOCK = re.compile(r'(?s)```.*?```')


# ── 会话存储 ───────────────────────────────────────────────────────────────
def list_conversations(account_id: int = 0, limit: int = 50) -> list:
    if account_id:
        rows = db.q('SELECT * FROM fsg_conversations WHERE account_id=? '
                    'ORDER BY last_active_at DESC LIMIT ?', (account_id, limit))
    else:
        rows = db.q('SELECT * FROM fsg_conversations ORDER BY last_active_at DESC LIMIT ?',
                    (limit,))
    return [dict(r) for r in rows]


def create_conversation(account_id: int, title: str = '', mode: str = MODE_CHAT) -> int:
    now = int(time.time())
    db.ex('INSERT INTO fsg_conversations(account_id,doubao_conversation_id,title,mode,'
          'message_count,created_at,updated_at,last_active_at) VALUES(?,?,?,?,0,?,?,?)',
          (account_id, '', title or '新对话', mode, now, now, now))
    row = db.q1('SELECT id FROM fsg_conversations ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def rename_conversation(conv_id: int, title: str):
    db.ex('UPDATE fsg_conversations SET title=?, updated_at=? WHERE id=?',
          (title, int(time.time()), conv_id))


def delete_conversation(conv_id: int):
    db.ex('DELETE FROM fsg_conversations WHERE id=?', (conv_id,))


def add_message(conv_id: int, role: str, content: str, thinking: str = '',
                mode: str = MODE_CHAT, status: str = 'done', error_msg: str = '',
                generations: str = '') -> int:
    now = int(time.time())
    db.ex('INSERT INTO fsg_messages(conversation_id,role,content,thinking_content,mode,'
          'status,error_msg,attachments,created_at,generations) VALUES(?,?,?,?,?,?,?,?,?,?)',
          (conv_id, role, content or '', thinking or '', mode, status, error_msg or '',
           '', now, generations or ''))
    db.ex('UPDATE fsg_conversations SET message_count=message_count+1, updated_at=?, '
          'last_active_at=? WHERE id=?', (now, now, conv_id))
    row = db.q1('SELECT id FROM fsg_messages ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def get_messages(conv_id: int, limit: int = 200) -> list:
    rows = db.q('SELECT * FROM fsg_messages WHERE conversation_id=? ORDER BY id ASC LIMIT ?',
                (conv_id, limit))
    return [dict(r) for r in rows]


def update_message(msg_id: int, content: str, thinking: str = '', status: str = 'done'):
    db.ex('UPDATE fsg_messages SET content=?, thinking_content=?, status=?, error_msg=? WHERE id=?',
          (content, thinking, status, '', msg_id))


# ── 发送 ───────────────────────────────────────────────────────────────────
def send_message(acct: dict, conv_id: int, text: str, mode: str = MODE_CHAT,
                 attachments=(), model: str = '', ratio: str = '', duration: int = 0,
                 proxy: str = '') -> dict:
    """发一条消息。mode=chat 走 ability_type=3; image/video 走 17。

    1.2.6 的规矩: 回执认不出来不重发, 这里只把"发出去"的结果如实返回。
    """
    now = int(time.time())
    add_message(conv_id, 'user', text, mode=mode)
    ability_type = 3 if mode == MODE_CHAT else 17
    full = text
    if mode == MODE_VIDEO:
        full = text
    CL.build_body(full, acct, attachments=attachments, model=model, ratio=ratio,
                  duration=duration, ability_type=ability_type,
                  local_conversation_id=now * 1000 % 10**12)
    try:
        res = CL.post_completion(acct, full, attachments=attachments, model=model,
                                 ratio=ratio, duration=duration,
                                 ability_type=ability_type,
                                 local_conversation_id=now * 1000 % 10**12,
                                 proxy=proxy)
    except CL.SubmitError as e:
        add_message(conv_id, 'assistant', '', mode=mode, status='failed', error_msg=str(e))
        raise
    # 绑定 conversation_id(认领独立新对话, 不绑旧对话)
    if res.get('conversation_id'):
        db.ex('UPDATE fsg_conversations SET doubao_conversation_id=?, updated_at=? WHERE id=?',
              (res['conversation_id'], now, conv_id))
    reply = extract_reply_text(res.get('text') or '')
    add_message(conv_id, 'assistant', reply, thinking=extract_think(res.get('text') or ''),
                mode=mode, status='done')
    return {
        'conversation_id': res.get('conversation_id'),
        'question_id': res.get('question_id'),
        'reply': reply,
        'logid': res.get('logid'),
    }


def stop_generation(conv_id: int) -> dict:
    """ChatStopGeneration —— 停止当前生成。"""
    db.ex('UPDATE fsg_messages SET status=\'stopped\' WHERE conversation_id=? AND status=\'generating\'',
          (conv_id,))
    return {'conversation_id': conv_id, 'stopped': True}


def upload_image(conv_id: int, path: str, name: str = '') -> dict:
    """ChatUploadImage —— 上传图片到对话(走豆包 top/v1)。"""
    from . import upload as U
    from . import account as A
    with open(path, 'rb') as f:
        data = f.read()
    nm = name or os.path.basename(path)
    acct = A.pick_account()
    ck = A.cookie_header_of(acct) if acct else ''
    up = U.upload_reference_image(ck, nm, data)
    add_message(conv_id, 'user', '', attachments=json.dumps([up], ensure_ascii=False))
    return up


def extract_reply_text(sse_text: str) -> str:
    """从 SSE 里把 assistant 正文抽出来。

    1.2.6 用 delta_collector 增量收; 这里做等价: 收集所有 data: 里
    content_block 的 text_block.text 片段(去重保序)。
    """
    out = []
    seen = set()
    for line in (sse_text or '').split('\n'):
        line = line.strip()
        if not line.startswith('data:'):
            continue
        payload = line[5:].strip()
        if not payload or payload in ('[DONE]',):
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        for m in _walk_content_blocks(obj):
            t = (m.get('content') or {}).get('text_block', {}).get('text')
            if t and t not in seen:
                seen.add(t)
                out.append(t)
    return ''.join(out)


def _walk_content_blocks(obj):
    if isinstance(obj, dict):
        cb = obj.get('content_block')
        if isinstance(cb, list):
            for b in cb:
                if isinstance(b, dict):
                    yield b
        for v in obj.values():
            for x in _walk_content_blocks(v):
                yield x
    elif isinstance(obj, list):
        for v in obj:
            for x in _walk_content_blocks(v):
                yield x


def extract_think(sse_text: str) -> str:
    """思考内容。1.2.6 有 thinking_content 字段。"""
    out = []
    for line in (sse_text or '').split('\n'):
        line = line.strip()
        if not line.startswith('data:'):
            continue
        try:
            obj = json.loads(line[5:].strip())
        except Exception:
            continue
        for b in _walk_content_blocks(obj):
            tb = (b.get('content') or {}).get('text_block') or {}
            t = tb.get('text')
            if t:
                out.append(t)
    return ''.join(out)


def strip_think(text: str) -> str:
    """1.2.6: 代码块剥离后为空 —— 也要兜住。"""
    t = RE_THINK.sub('', text or '')
    return RE_CODE_BLOCK.sub('', t).strip()

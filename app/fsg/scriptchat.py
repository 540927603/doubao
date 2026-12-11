# -*- coding: utf-8 -*-
"""fsg 剧本拆分镜 —— 1:1 复刻 1.2.6 的 script_chat(对话式拆镜)。

对应二进制:
  main.script_chat.go
  doubao-video/internal/comfyui/script_chat
  Wails 绑定: ScriptChatNew / ScriptChatList / ScriptChatGet / ScriptChatSend

1.2.6 的 UI 文案:
  剧本拆分镜 · 贴剧本, 拆分镜, 再通过对话修改
  默认保留剧情和原台词, 逐镜给出秒数、景别、画面动作、运镜、台词和音效
  有指定格式或每镜秒数, 可以和剧本一起说明; 后续可直接说"第三镜改成特写"
  本次回复达到长度上限, 可以继续说"从刚才的位置接着拆"
  本次未完成: {error}   → 将原文放回输入框
"""
import json
import re
import time

from . import db
from . import llm as LLM

SYSTEM = (
    '你是专业的视频分镜师。把用户给的剧本拆成逐镜分镜。\n'
    '默认保留剧情和原台词, 逐镜给出秒数、景别、画面动作、运镜、台词和音效。\n'
    '有指定格式或每镜秒数, 可以和剧本一起说明; 后续可直接说"第三镜改成特写"。\n'
    '只输出分镜正文, 不要额外解释。'
)


class ScriptChatError(Exception):
    pass


def new_session(title: str = '', base_url: str = '') -> dict:
    now = int(time.time())
    db.ex('INSERT INTO fsg_script_sessions(title,job_id,base_url,created_at,updated_at) '
          'VALUES(?,?,?,?,?)', (title or '新剧本', '', base_url or '', now, now))
    row = db.q1('SELECT id FROM fsg_script_sessions ORDER BY id DESC LIMIT 1')
    sid = int(row['id']) if row else 0
    return get_session(sid)


def list_sessions() -> list:
    return [dict(r) for r in db.q(
        'SELECT id,title,job_id,base_url,created_at,updated_at FROM fsg_script_sessions '
        'ORDER BY updated_at DESC')]


def get_session(sid: int) -> dict:
    row = db.q1('SELECT * FROM fsg_script_sessions WHERE id=?', (sid,))
    if not row:
        raise ScriptChatError('对话不存在')
    d = dict(row)
    d['messages'] = list_messages(sid)
    return d


def list_messages(sid: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT id,role,content,state,truncated,created_at FROM fsg_script_messages '
        'WHERE session_id=? ORDER BY id ASC', (sid,))]


def add_message(sid: int, role: str, content: str, state: str = 'done',
                truncated: bool = False) -> int:
    now = int(time.time())
    db.ex('INSERT INTO fsg_script_messages(session_id,role,content,state,truncated,created_at) '
          'VALUES(?,?,?,?,?,?)', (sid, role, content or '', state, 1 if truncated else 0, now))
    db.ex('UPDATE fsg_script_sessions SET updated_at=? WHERE id=?', (now, sid))
    row = db.q1('SELECT id FROM fsg_script_messages ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def send(sid: int, text: str, base_url: str = '', api_key: str = '',
         model: str = '', timeout: int = 240, proxy: str = '') -> dict:
    """发一条拆镜对话。

    1.2.6 的语义: 分镜对话按 session 累积; 出错时把原文放回输入框。
    """
    if not (text or '').strip():
        raise ScriptChatError('请输入内容')
    sess = get_session(sid)
    base = base_url or sess.get('base_url') or ''
    add_message(sid, 'user', text)
    msgs = [{'role': 'system', 'content': SYSTEM}]
    for m in sess['messages']:
        if m['role'] in ('user', 'assistant') and m['content']:
            msgs.append({'role': m['role'], 'content': m['content']})
    msgs.append({'role': 'user', 'content': text})
    try:
        reply = LLM.chat(base, api_key, msgs, model=model, timeout=timeout, proxy=proxy)
    except Exception as e:
        add_message(sid, 'assistant', '', state='failed')
        raise ScriptChatError(str(e))
    truncated = False
    if len(reply) > 12000:
        reply = reply[:12000]
        truncated = True
    add_message(sid, 'assistant', reply, state='done', truncated=truncated)
    return get_session(sid)

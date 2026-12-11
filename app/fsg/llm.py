# -*- coding: utf-8 -*-
"""fsg 文字模型客户端 —— OpenAI 兼容。1.2.6 的 script_chat / h3_rewrite 都走它。

对应二进制:
  main.ScriptChatSend(id, text, baseURL)   剧本拆分镜对话
  doubao-video/internal/comfyui/h3_rewrite  H3 改写
  doubao-video/internal/comfyui/script_chat

1.2.6 的 H3 改写指令(逐字):
  Translate the supplied Chinese visual script into faithful English scene instructions.
  Return a JSON object with four STRING fields (summary, detailed_description,
  overall_soundscape, non_diegetic_music) and a reference_bindings OBJECT.
  The software will assemble the remaining H3 sections and original Chinese dialogue.
"""
import json
import re

import requests

from . import consts as C

RE_FENCE = re.compile(r'^\s*```(?:json)?\s*|\s*```\s*$', re.S)


class LlmError(Exception):
    pass


def _strip_fence(text: str) -> str:
    t = (text or '').strip()
    t = re.sub(r'^```(?:json)?\s*', '', t)
    t = re.sub(r'\s*```$', '', t)
    return t.strip()


def chat(base_url: str, api_key: str, messages, model: str = '',
         timeout: int = 180, proxy: str = '') -> str:
    """OpenAI 兼容 chat/completions, 返回 assistant 文本。"""
    base = (base_url or '').rstrip('/')
    if not base:
        raise LlmError('未配置文字模型服务地址')
    if not base.endswith('/v1') and '/v1' not in base:
        base += '/v1'
    url = base + '/chat/completions'
    payload = {'model': model or 'gpt-4o-mini', 'messages': messages,
               'stream': False, 'temperature': 0.3}
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = 'Bearer %s' % api_key
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.post(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise LlmError('连接文字模型失败: %s' % e)
    if r.status_code >= 400:
        raise LlmError('文字模型 HTTP %d: %s' % (r.status_code, r.text[:200]))
    try:
        data = r.json()
    except Exception as e:
        raise LlmError('文字模型返回解析失败: %s' % e)
    try:
        return data['choices'][0]['message']['content'] or ''
    except Exception:
        raise LlmError('文字模型返回结构异常')


def chat_json(base_url: str, api_key: str, messages, model: str = '',
              timeout: int = 180, proxy: str = '') -> dict:
    """要 JSON 的场景。1.2.6: 文字整理格式未通过检查：%w"""
    txt = chat(base_url, api_key, messages, model, timeout, proxy)
    body = _strip_fence(txt)
    try:
        obj = json.loads(body)
    except Exception as e:
        raise LlmError('文字整理格式未通过检查: %s' % e)
    if not isinstance(obj, dict):
        raise LlmError('文字整理格式未通过检查: 根值不是对象')
    return obj


def rewrite_to_h3(base_url: str, api_key: str, script_text: str, model: str = '',
                  timeout: int = 180, proxy: str = '') -> dict:
    """中文视觉剧本 → MiniMax H3 六字段 JSON。

    1.2.6 的中文指令(逐字, 见 consts.H3_REWRITE) + 英文指令(consts.H3_TRANSLATE)。
    """
    sys_msg = C.H3_REWRITE + '\n' + C.H3_TRANSLATE
    obj = chat_json(base_url, api_key,
                    [{'role': 'system', 'content': sys_msg},
                     {'role': 'user', 'content': script_text}],
                    model=model, timeout=timeout, proxy=proxy)
    need = ('subject_definitions', 'summary', 'retention_analysis',
            'detailed_description', 'overall_soundscape', 'non_diegetic_music')
    missing = [k for k in need if not isinstance(obj.get(k), str)]
    if missing:
        raise LlmError('生成结果的字段类型不符合要求，本阶段未完成。已有内容保留。缺少: %s'
                       % ', '.join(missing))
    return obj

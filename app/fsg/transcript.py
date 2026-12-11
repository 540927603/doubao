# -*- coding: utf-8 -*-
"""fsg 文案提取 —— 1:1 复刻 1.2.6 的 transcript 模块(独立实现, 不依赖老客户端)。

对应二进制:
  main.transcript_extract_windows.go / transcript_files_windows.go / transcript_parse_recovered.go
  internal/transcript_extract_windows

1:1 事实(实测自二进制):
  · 提取走**豆包对话里的 chat-extract 工具**,不是本地 whisper
  · 事件: chat-extract:progress / chat-extract:done
    另一条: transcript:progress / transcript:error / transcript:result
  · 中间产物名: transcript_%d.mp4
  · 产物: 文案提取.txt + 文案提取.srt
  · 文案原文模式的补充指令(逐字):
    原文模式补充：不输出script字段，系统会直接保留输入正文。不要重写正文，
    只按出现顺序提取dialogues。每个text必须逐字复制原文台词内部文字和标点，
    不包含外层引号或说话人；不要漏掉任何原文对白。
"""
import json
import os
import re
import time

from . import db
from . import paths

ERR_NO_FILE = '文件不存在、不可读或为空，请重新导入'
ERR_URL = '无效的访问地址'
ERR_DL = '下载源文件不完整'
ERR_EMPTY = '提取的台词为空'

RE_URL = re.compile(r'https?://[^\s"\'<>）)】\]]+')
RE_DY = re.compile(r'(?:doubao\.com|iesdoubao\.com)/video/(\d+)')
RE_BILI = re.compile(r'bilibili\.com/video/(BV[\w]+)')
RE_XHS = re.compile(r'xhslink\.com/[^/\s]+|xiaohongshu\.com/[^/\s]+')
RE_KS = re.compile(r'kuaishou\.com/[^/\s]+')
RE_DY_TIE = re.compile(r'v\.doubao\.com/[^/\s]+/([\w]+)')

PLATFORM_DOUBAO = 'doubao'
PLATFORM_BILIBILI = 'bilibili'
PLATFORM_XHS = 'xiaohongshu'
PLATFORM_KUAISHOU = 'kuaishou'


class TranscriptError(Exception):
    pass


def _now():
    return int(time.time())


# ── URL 解析 ───────────────────────────────────────────────────────────────
def parse_url(url: str) -> dict:
    """TranscriptParseURL —— 解析短视频链接 → 平台 + 视频 id。"""
    u = (url or '').strip()
    if not u:
        raise TranscriptError(ERR_URL)
    m = RE_DY.search(u) or RE_DY_TIE.search(u)
    if m:
        return {'platform': PLATFORM_DOUBAO, 'id': m.group(1), 'url': u}
    m = RE_BILI.search(u)
    if m:
        return {'platform': PLATFORM_BILIBILI, 'id': m.group(1), 'url': u}
    if RE_XHS.search(u):
        return {'platform': PLATFORM_XHS, 'id': u, 'url': u}
    if RE_KS.search(u):
        return {'platform': PLATFORM_KUAISHOU, 'id': u, 'url': u}
    raise TranscriptError(ERR_URL)


# ── 下载 ───────────────────────────────────────────────────────────────────
def download_video(url: str, out_dir: str = '') -> str:
    """TranscriptDownloadVideo —— 下载原视频到本地(aria2 优先)。"""
    info = parse_url(url)
    d = out_dir or paths.downloads_dir()
    os.makedirs(d, exist_ok=True)
    name = 'transcript_%d.mp4' % int(time.time() * 1000)
    out = os.path.join(d, name)
    from . import tools
    aria = tools.find_aria2()
    if aria:
        cmd = [aria, '-x', '4', '-s', '4', '-k', '1M', '-o', name, '--', info['url']]
        r = tools.run(cmd, timeout=900)
        if r is not None and r.returncode == 0 and os.path.isfile(out) \
                and os.path.getsize(out) > 0:
            return out
    # 回落: 直连下载
    import requests
    try:
        with requests.get(info['url'], stream=True, timeout=300) as resp:
            if resp.status_code >= 400:
                raise TranscriptError(ERR_DL)
            with open(out, 'wb') as f:
                for c in resp.iter_content(1 << 16):
                    if c:
                        f.write(c)
    except TranscriptError:
        raise
    except Exception as e:
        raise TranscriptError(ERR_DL + ': %s' % e)
    if not os.path.isfile(out) or os.path.getsize(out) == 0:
        raise TranscriptError(ERR_DL)
    return out


# ── 提取(走豆包对话 chat-extract) ─────────────────────────────────────────
CHAT_EXTRACT_PROMPT = '请提取这个视频的完整文案，输出逐字字幕。'
ORIGIN_MODE_NOTE = (
    '原文模式补充：不输出script字段，系统会直接保留输入正文。不要重写正文，'
    '只按出现顺序提取dialogues。每个text必须逐字复制原文台词内部文字和标点，'
    '不包含外层引号或说话人；不要漏掉任何原文对白。')


def extract(video_path: str, out_dir: str = '', task_id: int = 0,
            submit=None, origin_text: str = '') -> dict:
    """TranscriptExtract —— 把视频交给豆包对话做提取, 落 文案提取.txt/.srt。

    submit: 页面上下文提交回调(由调用方注入), 形如
             submit(text, model, ratio) -> {'text':…, 'srt':…}
    没有 submit → 明确报错, 不静默产出空文件。
    """
    if not video_path or not os.path.isfile(video_path):
        raise TranscriptError(ERR_NO_FILE)
    if submit is None:
        raise TranscriptError('提取通道未就绪(需在有浏览器的环境提交)')
    prompt = CHAT_EXTRACT_PROMPT
    if origin_text:
        prompt = '%s\n%s' % (prompt, ORIGIN_MODE_NOTE)
    res = submit(prompt, '', '')
    if not isinstance(res, dict):
        raise TranscriptError('识别失败: 响应格式异常')
    text = res.get('text') or ''
    srt = res.get('srt') or ''
    if not text.strip():
        raise TranscriptError(ERR_EMPTY)
    d = out_dir or paths.extract_dir()
    os.makedirs(d, exist_ok=True)
    txt_path = os.path.join(d, '文案提取.txt')
    srt_path = os.path.join(d, '文案提取.srt')
    with open(txt_path, 'w', encoding='utf-8') as f:
        f.write(text)
    if srt:
        with open(srt_path, 'w', encoding='utf-8') as f:
            f.write(srt)
    tid = save_transcript(task_id, video_path, text, srt_path, txt_path)
    return {'id': tid, 'text': text, 'text_path': txt_path, 'srt_path': srt_path}


# ── 落库 / 查询 ────────────────────────────────────────────────────────────
def save_transcript(task_id: int, source_path: str, text: str, srt_path: str = '',
                    text_path: str = '', status: str = 'done') -> int:
    db.ex('INSERT INTO fsg_transcripts(task_id,source_path,text_path,srt_path,text,status,'
          'created_at) VALUES(?,?,?,?,?,?,?)',
          (task_id, source_path, text_path, srt_path, text, status, _now()))
    row = db.q1('SELECT id FROM fsg_transcripts ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def list_transcripts(task_id: int = 0) -> list:
    if task_id:
        return [dict(r) for r in db.q('SELECT * FROM fsg_transcripts WHERE task_id=? '
                                       'ORDER BY id DESC', (task_id,))]
    return [dict(r) for r in db.q('SELECT * FROM fsg_transcripts ORDER BY id DESC')]


def parse_srt(srt_text: str) -> str:
    """srt → 纯文本(1.2.6 的 _srt_to_text)。"""
    out = []
    for line in (srt_text or '').split('\n'):
        line = line.strip()
        if not line or '-->' in line or line.isdigit():
            continue
        out.append(line)
    return '\n'.join(out)

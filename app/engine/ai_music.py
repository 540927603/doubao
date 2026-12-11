# -*- coding: utf-8 -*-
"""AI 音乐(Suno V6)执行器(2026-11-03)。

与 AI 绘图/数字人同款思路: 不占豆包账号、不碰浏览器, 纯文本提交 ——
直接调服务器 /api/ai/music_* 接口(总后台「AI 配置管理」的 key, 经音乐专线
中转 llmusicapi.php 调 Suno V6), 生成音频 URL 由客户端下载落用户本机 downloads/。
服务器不留任何音频产物; 上游临时链有时效, 出曲后尽快下载。

链路: 风格描述(prompt) + 可选完整歌词(lyrics, 留空 AI 按 prompt 自动作词)
     → ai/music_submit 拿 task_id(上游创建, 分钟级) → 客户端轮询 ai/music_query
     → 终态拿音频 URL 列表(一次任务上游出 2 首供挑选) → 逐首下载落本机 downloads/。

计费(服务端): 按次预扣算力, 上游提交失败自动退款, 终态失败由查询回写时退款 ——
本模块只管生成与落盘, 不碰计费。

轮询节奏(上游口径 30s~几分钟): 前 10 拍每 5s 一拍, 之后 10s 一拍
(总上限 15 分钟, 覆盖 Suno 常规出曲)。单拍网络/超时异常视为抖动,
记日志继续轮; 仅终态失败/超上限才判任务失败。
"""

import binascii
import json
import os
import re
import time

import requests

from .. import paths

_fallback_log = lambda msg: print('[ai_music] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 提交/查询超时: 服务端对中转是纯转发(T15_AI_MUSIC_TIMEOUT=60s), 放宽兜网络抖动
SUBMIT_TIMEOUT_S = 120
DL_TIMEOUT_S = 180

# 轮询: 间隔与上限(上游常规 30s~几分钟, 上限放 15 分钟兜偶发排队)
POLL_INTERVAL_S = 5.0
POLL_INTERVAL_LATE_S = 10.0
POLL_FAST_BEATS = 10          # 前 10 拍 5s, 之后 10s
POLL_MAX_WAIT_S = 15 * 60

# 产物扩展名: Content-Type 优先, URL 路径兜底, 再兜 mp3
_EXT_OF_MIME = {
    'audio/mpeg': 'mp3', 'audio/mp3': 'mp3', 'audio/mp4': 'm4a',
    'audio/x-m4a': 'm4a', 'audio/wav': 'wav', 'audio/x-wav': 'wav',
    'audio/aac': 'aac', 'audio/ogg': 'ogg', 'audio/flac': 'flac',
}
_URL_EXT_RE = re.compile(r'\.(mp3|m4a|wav|aac|ogg|flac)(?:[?#]|$)', re.I)


def _ext_from_headers(headers: dict, url: str, default: str = 'mp3') -> str:
    """产物扩展名: Content-Type 优先, URL 路径兜底, 再兜 mp3。"""
    mime = str((headers or {}).get('Content-Type') or (headers or {}).get('content-type') or '')
    mime = mime.split(';')[0].strip().lower()
    if mime in _EXT_OF_MIME:
        return _EXT_OF_MIME[mime]
    m = _URL_EXT_RE.search(url or '')
    if m:
        return m.group(1).lower()
    return default


def download_result(url: str, dest_dir: str) -> str:
    """音频 URL 下载落用户本机(产物不落服务器): music_日期_随机.ext。"""
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, 'music_%s_%s.part'
                       % (time.strftime('%Y%m%d_%H%M%S'),
                          binascii.hexlify(os.urandom(3)).decode()))
    with requests.get(url, stream=True, timeout=(15, DL_TIMEOUT_S),
                      headers={'User-Agent': 't15-exe-aimusic'}) as r:
        r.raise_for_status()
        with open(tmp, 'wb') as f:
            for chunk in r.iter_content(1 << 16):
                if chunk:
                    f.write(chunk)
    ext = _ext_from_headers(r.headers, url)
    size = os.path.getsize(tmp)
    if size < 10 * 1024:
        os.remove(tmp)
        raise RuntimeError('音频下载异常(仅 %dB, 不是有效成曲)' % size)
    final = tmp[:-len('.part')] + '.' + ext
    os.replace(tmp, final)
    log_fn('音乐已下载到本机: %s (%s)' % (final, ('%.1fMB' % (size / 1048576.0))
                                         if size >= 1048576 else '%dKB' % (size // 1024)))
    return final


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """队列 executor 入口(与 Runner.run 同签名约定): 成功返回 result dict, 失败抛异常。

    task.prompt = 音乐风格描述(必填其一);
    task.params: {lyrics: 可选完整歌词, mv: v6|v6-wild|v6-mini,
                  make_instrumental: song|instrumental, vocal_gender: auto|m|f,
                  dest_dir: 可选保存目录(默认用户 downloads),
                  _music_task_id/_music_log_id: 上次提交成功的上游任务(断点续查, 自动写入)}。
    save_params = fn(task_id, patch) 中间态落库(queue_manager.update_params), 可为 None。
    """
    if api is None:
        raise RuntimeError('AI 音乐通道未初始化(请重启客户端)')
    params = task.get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or '{}')
        except ValueError:
            params = {}
    prompt = (task.get('prompt') or '').strip()
    lyrics = str(params.get('lyrics') or '').strip()
    if not prompt and not lyrics:
        raise RuntimeError('音乐风格描述与歌词至少填一个')
    mv = str(params.get('mv') or 'v6').strip() or 'v6'
    instr = str(params.get('make_instrumental') or 'song').strip() or 'song'
    gender = str(params.get('vocal_gender') or 'auto').strip() or 'auto'

    log_fn('任务 #%s 开始: type=ai_music mv=%s 模式=%s 演唱=%s 风格=%d字 歌词=%d字'
           % (task['id'], mv, '纯音乐' if instr == 'instrumental' else '歌曲',
              gender, len(prompt), len(lyrics)))

    # 断点续查(与 ai_h3 同款, 2026-11-23): 已有上游 task_id → 跳过提交直接续查防重复扣费
    task_id = str(params.get('_music_task_id') or '').strip()
    log_id = 0
    if task_id:
        try:
            log_id = int(params.get('_music_log_id') or 0)
        except (TypeError, ValueError):
            log_id = 0
        log_fn('任务 #%s 断点续查(重启/重试恢复): task_id=%s log_id=%s'
               % (task['id'], task_id, log_id or '-'))
        on_progress('恢复上次任务, 查询作曲状态…')
    else:
        # 1. 提交创建(服务端经中转调 Suno, 秒级返回 task_id; 计费/退款都在服务端)
        on_progress('提交 AI 音乐任务…')
        try:
            body = {'prompt': prompt, 'lyrics': lyrics, 'mv': mv,
                    'make_instrumental': instr, 'vocal_gender': gender}
            ret = api.request('ai/music_submit', body, auth=True, timeout=SUBMIT_TIMEOUT_S)
        except Exception as e:
            raise RuntimeError('AI 音乐提交失败: %s' % e)
        task_id = str((ret or {}).get('task_id') or '')
        log_id = int((ret or {}).get('log_id') or 0)
        if not task_id:
            raise RuntimeError('AI 音乐提交失败: 服务器未返回任务ID')
        log_fn('任务 #%s 已提交: task_id=%s log_id=%s (上游生成约 1~5 分钟, 每次出 2 首)'
               % (task['id'], task_id, log_id or '-'))
        if save_params:
            try:
                save_params(task['id'], {'_music_task_id': task_id, '_music_log_id': log_id})
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))

    # 2. 轮询终态(网络抖动不毙单, 只认上游明确失败/超上限)
    t0 = time.time()
    beat = 0
    urls = []
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('AI 音乐任务超时(>%d 分钟仍未出曲, 可稍后在后台日志查看)'
                               % (POLL_MAX_WAIT_S // 60))
        wait = POLL_INTERVAL_S if beat < POLL_FAST_BEATS else POLL_INTERVAL_LATE_S
        time.sleep(wait)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('作曲中… 已等待 %d 分钟(task %s)' % (mins, task_id[:12]))
        try:
            ret = api.request('ai/music_query', {'task_id': task_id, 'log_id': log_id},
                              auth=True, timeout=SUBMIT_TIMEOUT_S)
        except Exception as e:
            log_fn('任务 #%s 第 %d 拍查询抖动(继续轮): %s' % (task['id'], beat, e))
            continue
        finished = bool((ret or {}).get('finished'))
        if not finished:
            continue
        urls = [str(u).strip() for u in ((ret or {}).get('urls') or []) if str(u or '').strip()]
        main_url = str((ret or {}).get('url') or '').strip()
        if main_url and main_url not in urls:
            urls.insert(0, main_url)
        if (ret or {}).get('ok') and urls:
            log_fn('任务 #%s 出曲成功(task_id=%s 耗时=%.1fs): %d 首 %s'
                   % (task['id'], task_id, time.time() - t0, len(urls), urls[0][:120]))
            break
        raise RuntimeError('AI 音乐任务失败: %s'
                           % ((ret or {}).get('error') or '上游未返回音频链接'))

    # 3. 下载到用户本机(服务器不留产物): 一次出 2 首全下, 单首失败不毙单
    on_progress('出曲完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    locals_ = []
    errs = []
    for i, u in enumerate(urls[:4]):          # 上游固定 2 首, 上限 4 兜上游扩展
        try:
            on_progress('下载音频(%d/%d)…' % (i + 1, len(urls[:4])))
            locals_.append(download_result(u, dest_dir))
        except Exception as e:  # noqa: BLE001 下载单首失败: 继续下其余
            log_fn('任务 #%s 第 %d 首下载失败(继续): %s' % (task['id'], i + 1, e))
            errs.append(str(e))
    if not locals_:
        raise RuntimeError('音频下载失败: %s' % (' ; '.join(errs[:2]) or '未知错误'))
    return {'ok': True, 'type': 'ai_music', 'files': locals_, 'files_wm': [],
            'videos': urls, 'mode': mv, 'log_id': log_id,
            'lastText': 'AI音乐 · Suno %s · %s'
                        % (mv, '纯音乐' if instr == 'instrumental' else '歌曲')}

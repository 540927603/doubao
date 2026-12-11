# -*- coding: utf-8 -*-
"""AI 数字人(可灵 kling-avatar-image2video)执行器(2026-11-02)。

与 AI 绘图同款思路: 不占豆包账号、不碰浏览器, 直接调服务器 /api/ai/dh_* 接口
(总后台「AI 配置管理」的 key, 经数字人专线中转 llavatarapi.php 调可灵)。
mode 锁 std 标准模式(服务端写死, pro 专家模式不放行)。

链路: 选人像图 + 音频 → ai/dh_ref_upload 各换本站临时公网直链(2 小时 GC)
     → ai/dh_submit 拿 task_id(上游创建, 分钟级) → 客户端轮询 ai/dh_query
     → 终态拿视频 URL → 下载落用户本机 downloads/。
     服务器不留任何视频产物; 上游临时链 24 小时有效。

轮询节奏(客户端自持, 中转/服务端都是纯转发型查询):
- 前 10 拍每 10s 一拍, 之后 15s 一拍(总上限 ~25 分钟, 覆盖 std 模式常规出片)
- 单拍网络/超时异常视为抖动, 记日志继续轮; 仅终态失败/超上限才判任务失败
"""

import base64
import binascii
import json
import os
import re
import time

import requests

from .. import paths

_fallback_log = lambda msg: print('[ai_dh] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 提交/上传超时: 服务端对中转是纯转发(T15_AI_DH_TIMEOUT=60s), 放宽兜网络抖动
SUBMIT_TIMEOUT_S = 120
REF_UPLOAD_TIMEOUT_S = 90
DL_TIMEOUT_S = 300
# 人像图/音频大小上限(与服务端 t15_ai_dh_asset_check 同口径, 这里只初筛)
PORTRAIT_MAX_BYTES = 10 * 1024 * 1024
AUDIO_MAX_BYTES = 5 * 1024 * 1024

# 轮询: 间隔与上限(上游 std 模式常规 1~5 分钟, 上限放 25 分钟兜偶发排队)
POLL_INTERVAL_S = 10.0
POLL_INTERVAL_LATE_S = 15.0
POLL_FAST_BEATS = 10          # 前 10 拍 10s, 之后 15s
POLL_MAX_WAIT_S = 25 * 60

# 产物扩展名: Content-Type 优先, URL 路径兜底, 再兜 mp4
_EXT_OF_MIME = {
    'video/mp4': 'mp4', 'video/quicktime': 'mov', 'video/webm': 'webm',
    'video/x-msvideo': 'avi', 'video/x-matroska': 'mkv',
}
_URL_EXT_RE = re.compile(r'\.(mp4|mov|webm|avi|mkv)(?:[?#]|$)', re.I)


def _ext_from_headers(headers: dict, url: str, default: str = 'mp4') -> str:
    """产物扩展名: Content-Type 优先, URL 路径兜底, 再兜 mp4。"""
    mime = str((headers or {}).get('Content-Type') or (headers or {}).get('content-type') or '')
    mime = mime.split(';')[0].strip().lower()
    if mime in _EXT_OF_MIME:
        return _EXT_OF_MIME[mime]
    m = _URL_EXT_RE.search(url or '')
    if m:
        return m.group(1).lower()
    return default


def sniff_fmt(raw: bytes) -> str:
    """识别素材真实格式名(用于"伪扩展名"精确报错), 与服务端 t15_ai_dh_asset_check
    同口径; '' = 未识别(交服务端权威判定)。mp4 家族(isom/mp42)按音频容器放行,
    由服务端 ffprobe 时长把关; HEIC/AVIF 等图片容器点名拒绝。"""
    if raw[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WAVE':
        return 'wav'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'WebP'
    if raw[:3] == b'ID3' or raw[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2',
                                        b'\xff\xf1', b'\xff\xf9'):
        return 'mp3'
    if raw[4:8] == b'ftyp':
        brand = raw[8:12].upper()
        if brand in (b'HEIC', b'HEIX', b'HEVC', b'HEVX', b'MIF1', b'MSF1'):
            return 'HEIC/HEIF(iPhone 原图)'
        if brand in (b'AVIF', b'AVIS'):
            return 'AVIF'
        return 'mp4/m4a'
    if raw[:3] == b'GIF':
        return 'GIF'
    if raw[:2] == b'BM':
        return 'BMP'
    if raw[:4] in (b'\x49\x49\x2a\x00', b'\x4d\x4d\x00\x2a'):
        return 'TIFF'
    if raw[:4] == b'fLaC':
        return 'FLAC'
    if raw[:4] == b'OggS':
        return 'OGG'
    if raw[:4] == b'%PDF':
        return 'PDF'
    if raw[:2] == b'PK':
        return 'ZIP'
    return ''


# 各素材类型允许的本地初筛格式(与服务端口径一致; ''=未识别时不拦, 服务端权威判定)
_LABEL_FMT_OK = {'人像图': ('jpg', 'png'), '音频': ('mp3', 'wav', 'mp4/m4a')}
_LABEL_FMT_MSG = {'人像图': 'JPG/PNG 人像图', '音频': 'MP3/WAV/M4A 音频'}


def _read_asset(path: str, label: str, max_bytes: int) -> bytes:
    """读素材并做大小初筛 + 本地魔数初筛(2026-11-17)。
    生产实况: 用户把网页 WebP / iPhone HEIC 原图改名 .jpg 上传, 旧链路白传
    10MB 才收到笼统报错。本地先点名真实格式, 服务端魔数/宽高校验仍是权威。"""
    if not path or not os.path.isfile(path):
        raise RuntimeError('%s不存在: %s' % (label, path or '(未选择)'))
    with open(path, 'rb') as f:
        raw = f.read()
    if not raw:
        raise RuntimeError('%s「%s」为空文件' % (label, os.path.basename(path)))
    if len(raw) > max_bytes:
        raise RuntimeError('%s「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再提交'
                           % (label, os.path.basename(path), len(raw) / (1024 * 1024.0),
                              max_bytes // (1024 * 1024)))
    fmt = sniff_fmt(raw)
    if fmt and fmt not in _LABEL_FMT_OK.get(label, ()):
        raise RuntimeError('%s「%s」实际是 %s 格式, 仅支持 %s, 请转换格式后重新选择'
                           % (label, os.path.basename(path), fmt,
                              _LABEL_FMT_MSG.get(label, 'JPG/PNG 人像图或 MP3/WAV/M4A 音频')))
    return raw


def upload_asset(api, path: str, label: str, max_bytes: int, on_progress) -> str:
    """单个素材 base64 上传, 换本站临时公网直链(上游按 URL 自己拉)。"""
    raw = _read_asset(path, label, max_bytes)
    on_progress('上传%s(%s)…' % (label, os.path.basename(path)))
    b64 = base64.b64encode(raw).decode('ascii')
    try:
        ret = api.request('ai/dh_ref_upload', {'img': b64}, auth=True,
                          timeout=REF_UPLOAD_TIMEOUT_S)
    except Exception as e:
        raise RuntimeError('%s上传失败: %s' % (label, e))
    url = str((ret or {}).get('url') or '')
    if not url:
        raise RuntimeError('%s上传失败: 服务器未返回直链' % label)
    log_fn('%s已上传: %s (%.1fKB)' % (label, url[-60:], len(raw) / 1024.0))
    return url


def download_result(url: str, dest_dir: str) -> str:
    """视频 URL 下载落用户本机(产物不落服务器): dh_日期_随机.ext。"""
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, 'dh_%s_%s.part'
                       % (time.strftime('%Y%m%d_%H%M%S'),
                          binascii.hexlify(os.urandom(3)).decode()))
    with requests.get(url, stream=True, timeout=(15, DL_TIMEOUT_S),
                      headers={'User-Agent': 't15-exe-aidh'}) as r:
        r.raise_for_status()
        with open(tmp, 'wb') as f:
            done = 0
            for chunk in r.iter_content(1 << 16):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
    ext = _ext_from_headers(r.headers, url)
    size = os.path.getsize(tmp)
    if size < 10 * 1024:
        os.remove(tmp)
        raise RuntimeError('视频下载异常(仅 %dB, 不是有效成片)' % size)
    final = tmp[:-len('.part')] + '.' + ext
    os.replace(tmp, final)
    log_fn('数字人视频已下载到本机: %s (%s)' % (final, ('%.1fMB' % (size / 1048576.0))
                                               if size >= 1048576 else '%dKB' % (size // 1024)))
    return final


def run(task: dict, api, on_progress) -> dict:
    """队列 executor 入口(与 Runner.run 同签名约定): 成功返回 result dict, 失败抛异常。

    task.prompt = 动作描述(可选, 留空上游按音频内容自然播报);
    task.params: {image: 本地人像图路径, sound: 本地音频路径}。
    """
    if api is None:
        raise RuntimeError('AI 数字人通道未初始化(请重启客户端)')
    params = task.get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or '{}')
        except ValueError:
            params = {}
    prompt = (task.get('prompt') or '').strip()
    image_path = str(params.get('image') or '').strip()
    sound_path = str(params.get('sound') or '').strip()

    log_fn('任务 #%s 开始: type=ai_dh mode=std prompt=%d字 人像图=%s 音频=%s'
           % (task['id'], len(prompt), os.path.basename(image_path) or '-',
              os.path.basename(sound_path) or '-'))

    # 1. 素材 → 本站临时直链(上游按 URL 拉, 服务端魔数/尺寸权威校验)
    image_url = upload_asset(api, image_path, '人像图', PORTRAIT_MAX_BYTES, on_progress)
    sound_url = upload_asset(api, sound_path, '音频', AUDIO_MAX_BYTES, on_progress)

    # 2. 提交创建(服务端经中转调可灵, 秒级返回 task_id)
    on_progress('提交数字人任务…')
    try:
        body = {'image': image_url, 'sound_file': sound_url}
        if prompt:
            body['prompt'] = prompt
        ret = api.request('ai/dh_submit', body, auth=True, timeout=SUBMIT_TIMEOUT_S)
    except Exception as e:
        raise RuntimeError('AI 数字人提交失败: %s' % e)
    task_id = str((ret or {}).get('task_id') or '')
    log_id = int((ret or {}).get('log_id') or 0)
    if not task_id:
        raise RuntimeError('AI 数字人提交失败: 服务器未返回任务ID')
    log_fn('任务 #%s 已提交: task_id=%s log_id=%s (上游生成约 1~5 分钟)'
           % (task['id'], task_id, log_id or '-'))

    # 3. 轮询终态(网络抖动不毙单, 只认上游明确失败/超上限)
    t0 = time.time()
    beat = 0
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('数字人任务超时(>%d 分钟仍未出片, 可稍后在后台日志查看)'
                               % (POLL_MAX_WAIT_S // 60))
        wait = POLL_INTERVAL_S if beat < POLL_FAST_BEATS else POLL_INTERVAL_LATE_S
        time.sleep(wait)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('生成中… 已等待 %d 分钟(task %s)' % (mins, task_id[:12]))
        try:
            ret = api.request('ai/dh_query', {'task_id': task_id, 'log_id': log_id},
                              auth=True, timeout=SUBMIT_TIMEOUT_S)
        except Exception as e:
            log_fn('任务 #%s 第 %d 拍查询抖动(继续轮): %s' % (task['id'], beat, e))
            continue
        finished = bool((ret or {}).get('finished'))
        if not finished:
            continue
        if (ret or {}).get('ok') and str((ret or {}).get('url') or ''):
            url = str(ret['url'])
            log_fn('任务 #%s 出片成功(task_id=%s 耗时=%.1fs): %s'
                   % (task['id'], task_id, time.time() - t0, url[:120]))
            break
        raise RuntimeError('数字人任务失败: %s'
                           % ((ret or {}).get('error') or '上游未返回成片链接'))

    # 4. 下载到用户本机(服务器不留产物)
    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    local = download_result(url, dest_dir)
    return {'ok': True, 'type': 'ai_dh', 'files': [local], 'files_wm': [],
            'videos': [url], 'mode': 'std', 'log_id': log_id,
            'lastText': '数字人视频 · 标准模式'}

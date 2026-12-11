# -*- coding: utf-8 -*-
"""AI 绘图(文生图/图生图)执行器(2026-11-02)。

与 chat/image/video 的豆包浏览器链路不同, AI 绘图不占豆包账号、不碰浏览器:
直接调服务器 /api/ai/* 接口(总后台「AI 配置管理」的 key, 经绘图专线中转
llmimgapi.php 调 tt-image-2.5), 出图 URL 由客户端下载落用户本机 downloads/ ——
服务器不存出图产物, 参考图仅临时承载(2 小时 GC)。

链路: 选本地图 → ai/image_ref_upload(base64, 换本站临时公网直链)
     → ai/image_generate(prompt + 比例 + 参考图URL[]) → 出图 URL → 下载到本机。

限流(服务端): 生成 3s 间隔 + 30 次/小时; 参考图上传 60 次/小时。
失败语义与豆包链路一致: 抛异常即任务失败, 队列层按关键词决定是否自动重试
(KickedError 文案含「登录」→ 不自动重试, 与账号暂停逻辑互不干扰 —— ai_image
任务 account_key 为空, 不会误暂停任何豆包号)。
"""
import base64
import binascii
import json
import os
import re
import threading
import time

import requests

from .. import paths
from .. import sitecfg

_fallback_log = lambda msg: print('[ai_image] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 生成请求: 服务端中转轮询窗口 240s(中转 MAX_WAIT) + 建单, 客户端再放宽一截兜住网络抖动
GEN_TIMEOUT_S = 330
REF_UPLOAD_TIMEOUT_S = 60
DL_TIMEOUT_S = 180
# 出图直链偶发连不上(上游 CDN 抖动) -> 退避重试, 别整单报废
DL_RETRY_DELAYS = (3, 6, 12, 24, 30)
# 参考图单张上限与服务端一致(10MB); 扩展名魔数由服务端嗅探, 这里只做初筛
REF_MAX_BYTES = 10 * 1024 * 1024
EXT_OF_MIME = {
    'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp',
    'image/bmp': 'bmp', 'image/gif': 'gif',
}

_URL_EXT_RE = re.compile(r'\.(png|jpe?g|webp|bmp|gif)(?:[?#]|$)', re.I)

# ── 进程级生成节流(2026-11-13) ──
# 服务端对 image_generate 有「3s 最小间隔」限流(每用户)。队列并发默认 3, 多个
# AI绘图任务(含批量出图)同时跑时请求启动间隔可能 <3s, 被拒「操作过于频繁」→
# 任务直接失败。这里强制生成请求启动间隔 ≥3.5s(跨线程生效), 出图本身要 10-60s,
# 排队等待对总耗时几乎无影响; 再加一次 4s 退避重试兜底偶发抖动。
GEN_MIN_INTERVAL_S = 3.5
_pace_lock = threading.Lock()
_last_gen_at = [0.0]


def _pace_generate():
    """保证 image_generate 请求启动间隔 ≥ GEN_MIN_INTERVAL_S(仅 AI绘图任务间生效)。"""
    with _pace_lock:
        wait = _last_gen_at[0] + GEN_MIN_INTERVAL_S - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_gen_at[0] = time.time()


def _ext_from_headers(headers: dict, url: str, default: str = 'png') -> str:
    """产物扩展名: Content-Type 优先, URL 路径兜底, 再兜 png。"""
    mime = str((headers or {}).get('Content-Type') or (headers or {}).get('content-type') or '')
    mime = mime.split(';')[0].strip().lower()
    if mime in EXT_OF_MIME:
        return EXT_OF_MIME[mime]
    m = _URL_EXT_RE.search(url or '')
    if m:
        ext = m.group(1).lower()
        return 'jpg' if ext == 'jpeg' else ext
    return default


def upload_ref_images(api, paths: list, on_progress) -> list:
    """逐张上传本地参考图, 返回本站临时直链列表(与服务端 images 校验配套)。

    单张失败即整单失败(图生图缺参考图等于文生图, 静默降级会造成"我以为带了图"
    的错图, 不如直接报错让用户重试)。
    """
    urls = []
    total = len(paths)
    for i, p in enumerate(paths):
        on_progress('上传参考图(%d/%d)…' % (i + 1, total))
        with open(p, 'rb') as f:
            raw = f.read()
        if not raw:
            raise RuntimeError('参考图「%s」为空文件' % os.path.basename(p))
        if len(raw) > REF_MAX_BYTES:
            raise RuntimeError('参考图「%s」实测 %.1fMB, 超过 10MB 上限, 请压缩后再提交'
                               % (os.path.basename(p), len(raw) / (1024 * 1024.0)))
        b64 = base64.b64encode(raw).decode('ascii')
        try:
            ret = api.request('ai/image_ref_upload', {'img': b64},
                              auth=True, timeout=REF_UPLOAD_TIMEOUT_S)
        except Exception as e:
            raise RuntimeError('参考图「%s」上传失败: %s' % (os.path.basename(p), e))
        url = str((ret or {}).get('url') or '')
        if not url:
            raise RuntimeError('参考图「%s」上传失败: 服务器未返回直链'
                               % os.path.basename(p))
        log_fn('参考图(%d/%d)已上传: %s (%.1fKB)'
               % (i + 1, total, url[-60:], len(raw) / 1024.0))
        urls.append(url)
    return urls


def _abs_url(url: str) -> str:
    """站内相对路径(/upload/...)拼站点地址; 上游绝对 URL 原样返回。"""
    url = str(url or '').strip()
    if url.startswith('http://') or url.startswith('https://'):
        return url
    root = sitecfg.site_url()
    if not root:
        return url
    return root.rstrip('/') + '/' + url.lstrip('/')


def download_result(url: str, dest_dir: str) -> str:
    """出图 URL 下载落用户本机(产物不落服务器): ai_日期_随机.ext。

    直链偶发连不上(上游 CDN 抖动/连接重置)不该整单报废 —— 退避重试几次:
    直链 24h 有效, 重下不占上游额度, 也不需要再调一次出图 API。
    """
    url = _abs_url(url)
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, 'ai_%s_%s.part'
                       % (time.strftime('%Y%m%d_%H%M%S'), binascii.hexlify(os.urandom(3)).decode()))
    last = None
    for attempt in range(len(DL_RETRY_DELAYS) + 1):
        try:
            with requests.get(url, stream=True, timeout=(15, DL_TIMEOUT_S),
                              headers={'User-Agent': 't15-exe-aiimage'}) as r:
                r.raise_for_status()
                with open(tmp, 'wb') as f:
                    for chunk in r.iter_content(1 << 16):
                        if chunk:
                            f.write(chunk)
                headers = r.headers
            break
        except Exception as e:   # noqa: BLE001 网络抖动/连接重置都归这里
            last = e
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            if attempt >= len(DL_RETRY_DELAYS):
                raise RuntimeError('出图下载失败(重试 %d 次仍失败): %s'
                                   % (attempt, e)) from e
            delay = DL_RETRY_DELAYS[attempt]
            log_fn('出图下载失败, %d 秒后重试(%d/%d): %s'
                   % (delay, attempt + 1, len(DL_RETRY_DELAYS), e))
            time.sleep(delay)
    else:   # pragma: no cover - 循环内必定 break/raise
        raise RuntimeError('出图下载失败: %s' % last)
    ext = _ext_from_headers(headers, url)
    size = os.path.getsize(tmp)
    if size < 512:
        os.remove(tmp)
        raise RuntimeError('出图下载异常(仅 %dB, 不是有效图片)' % size)
    final = tmp[:-len('.part')] + '.' + ext
    os.replace(tmp, final)
    log_fn('出图已下载到本机: %s (%s)' % (final, ('%.1fMB' % (size / 1048576.0)) if size >= 1048576
                                          else '%dKB' % (size // 1024)))
    return final


def run(task: dict, api, on_progress) -> dict:
    """队列 executor 入口(与 Runner.run 同签名约定): 成功返回 result dict, 失败抛异常。

    task.params: {aspect_ratio, ref_images:[本地绝对路径...]}(ref_urls 预留: 已是
    本站临时直链的场景, 目前 UI 未用到)。
    """
    if api is None:
        raise RuntimeError('AI 绘图通道未初始化(请重启客户端)')
    prompt = (task.get('prompt') or '').strip()
    params = task.get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or '{}')
        except ValueError:
            params = {}
    aspect = str(params.get('aspect_ratio') or params.get('ratio') or 'auto').strip()
    if not prompt:
        raise RuntimeError('提示词为空')

    # 1. 参考图: 本地路径 → 本站临时直链(0 张 = 纯文生图)
    ref_paths = []
    for p in (params.get('ref_images') or []):
        p = str(p or '').strip()
        if not p:
            continue
        if not os.path.isfile(p):
            raise RuntimeError('参考图不存在: %s' % p)
        ref_paths.append(p)
    ref_urls = [str(u).strip() for u in (params.get('ref_urls') or []) if str(u or '').strip()]

    log_fn('任务 #%s 开始: type=ai_image prompt=%d字 模式=%s 比例=%s 参考图=%d'
           % (task['id'], len(prompt), '图生图' if (ref_paths or ref_urls) else '文生图',
              aspect, len(ref_paths)))
    on_progress('提交 AI 绘图请求…')
    if ref_paths:
        ref_urls = ref_urls + upload_ref_images(api, ref_paths, on_progress)

    # 2. 生成(服务端经中转调 tt-image-2.5, 同步返回出图 URL)
    on_progress('%s生成中, 等待出图…' % ('图生图' if ref_urls else '文生图'))
    ret = None
    for attempt in (1, 2):
        _pace_generate()
        try:
            ret = api.request('ai/image_generate', {'prompt': prompt, 'aspect_ratio': aspect,
                                                    'images': ref_urls},
                              auth=True, timeout=GEN_TIMEOUT_S)
            break
        except Exception as e:
            msg = str(e)
            # 仅「操作过于频繁」(3s 间隔限流)退避 4s 重试一次; 小时上限/参数/会员/
            # 网络/上游错误保持原语义直接失败, 不浪费等待
            if attempt >= 2 or '频繁' not in msg:
                raise RuntimeError('AI 绘图失败: %s' % e)
            log_fn('任务 #%s 触发服务端限流, 4s 后重试一次: %s' % (task['id'], msg[:120]))
            time.sleep(4)

    url = str((ret or {}).get('url') or '')
    if not url:
        raise RuntimeError('AI 绘图失败: 服务器未返回出图链接')
    mode = str((ret or {}).get('mode') or ('i2i' if ref_urls else 't2i'))
    log_fn('任务 #%s 出图成功(mode=%s log_id=%s 耗时=%sms): %s'
           % (task['id'], mode, (ret or {}).get('log_id') or '-',
              (ret or {}).get('duration_ms') or 0, url[:120]))

    # 3. 下载到用户本机(服务器不留产物)
    on_progress('出图完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    local = download_result(url, dest_dir)
    return {'ok': True, 'type': 'ai_image', 'files': [local], 'files_wm': [],
            'images': [url], 'mode': mode, 'aspect_ratio': aspect,
            'log_id': (ret or {}).get('log_id') or 0,
            'lastText': ('文生图' if mode == 't2i' else '图生图') + ' · ' + aspect}

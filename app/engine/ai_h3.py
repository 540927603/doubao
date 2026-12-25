# -*- coding: utf-8 -*-
"""云端Minimax-H3(15 秒, 云端视频中转)执行器(2026-11-23)。

与 AI 音乐/数字人同款思路: 不占豆包账号、不碰浏览器, 直接调服务器
/api/ai/h3_* 接口(总后台「AI 配置管理」的独立 key, 经云端视频中转转发)。固定 15 秒成片, 按次预扣算力(0.8 算力/次)。

链路: 可选参考图 → ai/h3_ref_upload(base64 落盘临时文件名, 24 小时有效)
     → ai/h3_submit{prompt, ratio, ref_files} 拿 task_id(服务端把本站公网直链
     交给上游按 URL 拉取, 分钟级) → 客户端轮询 ai/h3_query
     → 终态拿视频 URL → 下载落用户本机 downloads/。
     服务器不留任何视频产物; 成片临时链有时效, 出片后尽快下载。

断点续查(2026-11-23): 服务端提交成功即按次预扣算力, 客户端中途退出/崩溃
后 _recover 回 pending 重跑 —— 提交成功后立刻把 task_id/log_id 经
save_params 落库, 重跑时凭它直接续查不再重新提交(不重复扣费, 上游任务
不重复跑); 落库失败仅降级为重新提交。

计费(服务端): 提交前按次预扣算力, 提交失败自动退款, 终态失败由查询回写时
退款 —— 本模块只管生成与落盘, 不碰计费。

轮询节奏(实测 2026-11-23 约 29 分钟, 特惠版排队重): 前 10 拍每 10s 一拍,
之后 15s 一拍(总上限 2 小时兜高峰排队)。单拍网络/超时异常视为抖动,
记日志继续轮; 仅终态失败/超上限才判任务失败。
"""

import base64
import binascii
import json
import os
import re
import time

import requests

from .. import paths

_fallback_log = lambda msg: print('[ai_h3] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 提交/查询超时: 服务端对中转是纯转发(T15_AI_H3_TIMEOUT=90s), 放宽兜网络抖动
SUBMIT_TIMEOUT_S = 120
# 参考素材上传超时(2026-11-25): multipart 流式直传 + base64 兜底均按最坏口径放宽
# —— 30MB 视频 / 1Mbps 慢上行 ≈ 240s 纯传输, 90s 必然写超时(线上 #2 任务事故)
REF_UPLOAD_TIMEOUT_S = 300
DL_TIMEOUT_S = 300
# 参考素材大小上限(与服务端 h3_ref_upload 同口径, 这里只初筛):
# 图 10MB(历史口径) / 视频 30MB(经 base64 走 JSON, PHP 128M 内存的折算上限) / 音频 15MB(上游官方)
REF_MAX_BYTES = 10 * 1024 * 1024
VIDEO_MAX_BYTES = 25 * 1024 * 1024   # 与服务端 h3_ref_upload 的上游上限(25MB)对齐, 客户端不再放行 30MB
AUDIO_MAX_BYTES = 15 * 1024 * 1024
# 全能参考入口数量上限(上游官方: 图 ≤9 我们收到 8, 视频 ≤3 段, 音频 ≤3 段, 混合 ≤12 文件)
MAX_REF_VIDEOS = 3
MAX_REF_AUDIOS = 3

# 画面比例(与服务端 T15_AI_H3_RATIOS 同口径: 上游 /models 目录唯一 variant 只有 16:9/9:16,
# 服务端权威兜 16:9 —— 多档会被上游 400 拒收)
RATIOS = ('16:9', '9:16')

# 轮询: 间隔与上限(实测单次约 29 分钟, 特惠版高峰排队可到 1 小时+, 上限 2 小时)
POLL_INTERVAL_S = 10.0
POLL_INTERVAL_LATE_S = 15.0
POLL_FAST_BEATS = 10          # 前 10 拍 10s, 之后 15s
POLL_MAX_WAIT_S = 120 * 60

# 提交限流瞬态重试(2026-11-25 画布逐镜批量发布): 服务端对 ai_h3 有 30s 提交间隔
# + 12 次/小时两道闸, 批量入队后队列 runner 连续提交必然撞闸。撞闸不算失败 ——
# 等待后自动重试; 仅重试超上限才判失败(任务可手动重试, 断点续查兜底)。
# 间隔闸等 35s(30s+5s 余量防时钟偏差); 小时闸是 1 小时滑动窗口, 等 300s × 12 次
# ≈ 1 小时恰好滑过 —— 无限发布长批次不因限流中断。
RATE_LIMIT_WAIT_S = 35        # 撞「提交过于频繁」(30s 间隔闸)
RATE_LIMIT_HOURLY_WAIT_S = 300  # 撞「已达上限」(12 次/小时滑动窗口闸)
RATE_RETRY_MAX = 12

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
    """识别参考素材真实格式名(用于"伪扩展名"精确报错), 与服务端同口径;
    '' = 未识别(交服务端权威判定)。图: png/jpg/webp; 视频: mp4/mov/webm; 音频: mp3/wav。"""
    if raw[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WAVE':
        return 'wav'
    if raw[4:8] == b'ftyp':
        brand = raw[8:12]
        if brand[:3] in (b'hei', b'mif', b'msf', b'hev') or brand[:4] == b'heim':
            return 'HEIC'
        if brand == b'qt  ':
            return 'mov'
        return 'mp4'
    if raw[:4] == b'\x1aE\xdf\xa3':
        return 'webm'
    if raw[:3] == b'ID3' or (raw[0:1] == b'\xff' and (raw[1] & 0xE0) == 0xE0):
        return 'mp3'
    if raw[:3] == b'GIF':
        return 'GIF'
    if raw[:2] == b'BM':
        return 'BMP'
    return ''


def upload_ref_file(api, path: str, kind: str, on_progress, biz: str = 'h3',
                    trace_id: str = '') -> str:
    """参考素材 base64 上传 → 服务端临时文件名(24 小时有效, submit 时按 kind 带对应字段)。

    kind: 'img'(历史口径, 兼容 upload_ref_image) / 'video' / 'audio'。
    biz:  业务线标记(h3/sd) —— 素材推送是两条线共用的上游通道, 传上去让服务端
          把「云端提交日志」的素材推送流水按 h3/sd 分开。
    trace_id: 任务追踪号(本地任务 id) —— 上传与建单共用, 服务端据此把
          「云端提交日志」按任务聚合。
    返回空串表示没有素材(纯文生视频)。"""
    kind = str(kind or 'img').strip().lower()
    spec = {
        'img':   dict(label='参考图',   max_bytes=REF_MAX_BYTES,
                      exts=('.png', '.jpg', '.jpeg', '.webp'), ok=('jpg', 'png', 'webp')),
        'video': dict(label='参考视频', max_bytes=VIDEO_MAX_BYTES,
                      exts=('.mp4', '.webm', '.mov'), ok=('mp4', 'webm', 'mov')),
        'audio': dict(label='参考音频', max_bytes=AUDIO_MAX_BYTES,
                      exts=('.mp3', '.wav'), ok=('mp3', 'wav')),
    }.get(kind)
    if not spec:
        raise RuntimeError('未知参考素材类型: %s' % kind)
    if not path or not os.path.isfile(path):
        raise RuntimeError('%s不存在: %s' % (spec['label'], path or '(未选择)'))
    with open(path, 'rb') as f:
        raw = f.read()
    if not raw:
        raise RuntimeError('%s「%s」为空文件' % (spec['label'], os.path.basename(path)))
    if len(raw) > spec['max_bytes']:
        raise RuntimeError('%s「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再提交'
                           % (spec['label'], os.path.basename(path), len(raw) / (1024 * 1024.0),
                              spec['max_bytes'] // (1024 * 1024)))
    fmt = sniff_fmt(raw)
    if fmt and fmt not in spec['ok']:
        raise RuntimeError('%s「%s」实际是 %s 格式, 仅支持 %s, 请转换格式后重新选择'
                           % (spec['label'], os.path.basename(path), fmt,
                              '/'.join(e.lstrip('.').upper() for e in spec['exts'])))
    on_progress('上传%s(%s)…' % (spec['label'], os.path.basename(path)))
    fname = ''
    # 主通道: multipart 流式上传(独立短会话, 文件句柄直传不吃内存,
    # 30MB 视频/慢上行不再卡 90s 写超时)。非登录态异常直接抛, 业务失败降级 base64。
    try:
        ret = api.h3_ref_upload(path, kind, biz, trace_id)
        fname = str((ret or {}).get('file') or '')
        if fname:
            log_fn('%s已上传(multipart): %s (%s, %.1fKB)'
                   % (spec['label'], fname, os.path.basename(path), len(raw) / 1024.0))
    except RuntimeError as e:
        raise RuntimeError('%s上传失败: %s' % (spec['label'], e)) from None
    except Exception as e:
        if e.__class__.__name__ in ('KickedError',):
            raise
        log_fn('%s multipart 上传降级 base64(%s: %s)'
               % (spec['label'], e.__class__.__name__, str(e)[:80]))
    if not fname:
        # 兜底: 旧 base64 JSON 通道(服务器旧版无 multipart 支持时仍可用)
        b64 = base64.b64encode(raw).decode('ascii')
        try:
            ret = api.request('ai/h3_ref_upload',
                              {'img': b64, 'kind': kind, 'biz': biz, 'trace_id': trace_id},
                              auth=True, timeout=REF_UPLOAD_TIMEOUT_S)
        except Exception as e:
            raise RuntimeError('%s上传失败: %s' % (spec['label'], e)) from None
        fname = str((ret or {}).get('file') or '')
    if not fname:
        raise RuntimeError('%s上传失败: 服务器未返回文件名' % spec['label'])
    log_fn('%s已上传: %s (%s, %.1fKB)' % (spec['label'], fname, os.path.basename(path),
                                          len(raw) / 1024.0))
    return fname


def upload_ref_image(api, path: str, on_progress) -> str:
    """单张参考图 base64 上传(兼容旧签名, 内部走 upload_ref_file 'img' 通道)。"""
    return upload_ref_file(api, path, 'img', on_progress)


def download_result(url: str, dest_dir: str, on_progress=None) -> str:
    """视频 URL 下载落用户本机(产物不落服务器): h3_日期_随机.ext。

    on_progress 逐块回显下载量 —— 队列的 on_progress 内含取消检查,
    大文件下载只有每块都过一遍回调, 用户点取消才能立刻中止。
    """
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, 'h3_%s_%s.part'
                       % (time.strftime('%Y%m%d_%H%M%S'),
                          binascii.hexlify(os.urandom(3)).decode()))
    with requests.get(url, stream=True, timeout=(15, DL_TIMEOUT_S),
                      headers={'User-Agent': 't15-exe-aih3'}) as r:
        r.raise_for_status()
        with open(tmp, 'wb') as f:
            done = 0
            last_mb = -1
            for chunk in r.iter_content(1 << 16):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    # on_progress 内含取消检查(用户点取消能立刻中止下载);
                    # 每满 1MB 才回调一次, 防每 64KB 刷一次任务进度落库
                    mb = done // 1048576
                    if on_progress and mb != last_mb:
                        last_mb = mb
                        on_progress('下载视频中… %dMB' % mb)
    ext = _ext_from_headers(r.headers, url)
    size = os.path.getsize(tmp)
    if size < 10 * 1024:
        os.remove(tmp)
        raise RuntimeError('视频下载异常(仅 %dB, 不是有效成片)' % size)
    final = tmp[:-len('.part')] + '.' + ext
    os.replace(tmp, final)
    log_fn('H3 视频已下载到本机: %s (%s)' % (final, ('%.1fMB' % (size / 1048576.0))
                                            if size >= 1048576 else '%dKB' % (size // 1024)))
    return final


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """队列 executor 入口(与 Runner.run 同签名约定): 成功返回 result dict, 失败抛异常。

    task.prompt = 视频提示词(必填);
    task.params: {ratio: 服务端 T15_AI_H3_RATIOS 之一(默认 16:9), ref_images: [本地参考图路径...],
                  dest_dir: 可选保存目录(默认用户 downloads),
                  _h3_task_id/_h3_log_id: 上次提交成功的上游任务(断点续查, 自动写入)}。
    save_params = fn(task_id, patch) 中间态落库(queue_manager.update_params), 可为 None。
    """
    if api is None:
        raise RuntimeError('云端Minimax-H3 通道未初始化(请重启客户端)')
    label = '云端Minimax-H3'
    params = task.get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or '{}')
        except ValueError:
            params = {}
    prompt = (task.get('prompt') or '').strip()
    if not prompt:
        raise RuntimeError('请输入视频提示词')
    ratio = str(params.get('ratio') or '16:9').strip()
    if ratio not in RATIOS:
        ratio = '16:9'
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or [])
                 if str(p or '').strip()]
    ref_video_paths = [str(p).strip() for p in (params.get('ref_videos') or [])
                       if str(p or '').strip()][:MAX_REF_VIDEOS]
    ref_audio_paths = [str(p).strip() for p in (params.get('ref_audios') or [])
                       if str(p or '').strip()][:MAX_REF_AUDIOS]

    log_fn('任务 #%s 开始: type=%s ratio=%s prompt=%d字 参考图=%d张 参考视频=%d段 参考音频=%d段'
           % (task['id'], task.get('type') or 'ai_h3', ratio, len(prompt), len(ref_paths),
              len(ref_video_paths), len(ref_audio_paths)))

    # 断点续查: params 里已有上游 task_id(上次提交成功后落库) → 跳过上传/提交直接续查。
    # 服务端提交成功即预扣算力, 重新提交=再扣一次; 续查只读状态零成本。
    task_id = str(params.get('_h3_task_id') or '').strip()
    log_id = 0
    if task_id:
        try:
            log_id = int(params.get('_h3_log_id') or 0)
        except (TypeError, ValueError):
            log_id = 0
        log_fn('任务 #%s 断点续查(重启/重试恢复): task_id=%s log_id=%s'
               % (task['id'], task_id, log_id or '-'))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        # 全能参考规则(上游官方): 音频不能单独提交 —— 必须至少有 1 张参考图或 1 段参考视频
        if ref_audio_paths and not ref_paths and not ref_video_paths:
            raise RuntimeError('参考音频不能单独使用, 请至少搭配 1 张参考图或 1 段参考视频')
        # 任务追踪号: 本地任务 id → 服务端把素材推送与建单提交串成"一次任务"
        # (总后台「云端提交日志」按它聚合, 一行 = 一次任务, 展开看素材明细)
        trace_id = 't%s' % int(task.get('id') or 0)
        # 1. 参考素材 → 服务端临时文件名(24 小时有效; 无素材走纯文生视频)
        ref_files = []
        for i, p in enumerate(ref_paths[:8]):
            on_progress('上传参考图 %d/%d…' % (i + 1, min(len(ref_paths), 8)))
            ref_files.append(upload_ref_file(api, p, 'img', on_progress, 'h3', trace_id))
        ref_video_files = []
        for i, p in enumerate(ref_video_paths):
            on_progress('上传参考视频 %d/%d…' % (i + 1, len(ref_video_paths)))
            ref_video_files.append(upload_ref_file(api, p, 'video', on_progress, 'h3', trace_id))
        ref_audio_files = []
        for i, p in enumerate(ref_audio_paths):
            on_progress('上传参考音频 %d/%d…' % (i + 1, len(ref_audio_paths)))
            ref_audio_files.append(upload_ref_file(api, p, 'audio', on_progress, 'h3', trace_id))

        # 2. 提交创建(服务端把本站公网直链交上游按 URL 拉取后提交, 秒级返回 task_id; 计费在服务端)
        # 撞服务端限流(30s 间隔 / 12 次/小时)自动等待重试, 不判失败
        on_progress('提交 %s 任务…' % label)
        ret = None
        for attempt in range(1, RATE_RETRY_MAX + 1):
            try:
                body = {'prompt': prompt, 'ratio': ratio, 'ref_files': ref_files,
                        'ref_video_files': ref_video_files, 'ref_audio_files': ref_audio_files,
                        'trace_id': trace_id}
                ret = api.request('ai/h3_submit',
                                  body, auth=True, timeout=SUBMIT_TIMEOUT_S)
                break
            except Exception as e:  # noqa: BLE001 仅限流类瞬态错误重试, 其余原样抛
                msg = str(e)
                hourly = '已达上限' in msg
                if not hourly and '提交过于频繁' not in msg:
                    raise RuntimeError('%s 提交失败: %s' % (label, e))
                if attempt >= RATE_RETRY_MAX:
                    raise RuntimeError('%s 提交受限(自动重试 %d 次仍失败): %s'
                                       % (label, RATE_RETRY_MAX, msg))
                wait = RATE_LIMIT_HOURLY_WAIT_S if hourly else RATE_LIMIT_WAIT_S
                log_fn('任务 #%s 撞提交限流(第 %d/%d 次), %ds 后重试: %s'
                       % (task['id'], attempt, RATE_RETRY_MAX, wait, msg))
                on_progress('%s, %d 秒后自动重试(%d/%d)…'
                            % ('本小时次数已满, 排队等待' if hourly else '提交间隔过快',
                               wait, attempt, RATE_RETRY_MAX))
                time.sleep(wait)
        if ret is None:   # 循环耗尽仍未拿到响应(理论不可达, 防御兜底)
            raise RuntimeError('%s 提交失败: 未获得服务器响应' % label)
        task_id = str((ret or {}).get('task_id') or '')
        log_id = int((ret or {}).get('log_id') or 0)
        if not task_id:
            raise RuntimeError('%s 提交失败: 服务器未返回任务ID' % label)
        log_fn('任务 #%s 已提交: task_id=%s log_id=%s (上游生成约 10~30 分钟, 15 秒成片)'
               % (task['id'], task_id, log_id or '-'))
        if save_params:
            try:
                save_params(task['id'], {'_h3_task_id': task_id, '_h3_log_id': log_id})
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))

    # 3. 轮询终态(网络抖动不毙单, 只认上游明确失败/超上限)
    t0 = time.time()
    beat = 0
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('%s 任务超时(>%d 分钟仍未出片, 可稍后在后台日志查看)'
                               % (label, POLL_MAX_WAIT_S // 60))
        wait = POLL_INTERVAL_S if beat < POLL_FAST_BEATS else POLL_INTERVAL_LATE_S
        time.sleep(wait)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('生成中… 已等待 %d 分钟(task %s)' % (mins, task_id[:12]))
        try:
            ret = api.request('ai/h3_query',
                              {'task_id': task_id, 'log_id': log_id},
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
        raise RuntimeError('%s 任务失败: %s'
                           % (label, (ret or {}).get('error') or '上游未返回成片链接'))

    # 4. 下载到用户本机(服务器不留产物)
    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    local = download_result(url, dest_dir, on_progress)
    return {'ok': True, 'type': 'ai_h3', 'files': [local], 'files_wm': [],
            'videos': [url], 'ratio': ratio, 'log_id': log_id,
            'lastText': '云端Minimax-H3 · %s · 15秒' % ratio}

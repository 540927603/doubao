# -*- coding: utf-8 -*-
"""视频专区-排队多执行器(2026-12-08)。

与无限量视频专区(ai_xcdh)同思路: 不占豆包账号、不碰浏览器, 走自家服务器中转。
差别在中间多了一层: 本站(test15) → test11 中转(agnesapi.php, **API Key 只在那边**)
→ 上游站点(域名不写在这里, 也不许出现在客户端任何文案里)。

链路(视频专区-排队多):
    可选参考图/视频/音频 → ai/agnes_ref_upload(本站 public 直链, 上游自己来拉)
    → ai/agnes_submit{prompt, seconds, ratio, images[], audios[], videos[]}
      拿上游任务号 no(唯一标识)
    → 客户端轮询 ai/agnes_query{no}(上游出片后回一个 COS 直链)
    → 直链下载落用户本机 downloads/

产物不落本站服务器 —— 上游直链客户端直接下到本机。

断点续查: 提交成功后立刻把上游任务号 no 经 save_params 落库, 客户端中途退出/
崩溃后 _recover 回 pending 重跑时凭它直接续查, 不重复提交(上游同一条任务不会被
重复跑, 也就不浪费一次额度)。

轮询节奏: 上游实测 5 秒档约 5~10 分钟出片(免费档还常排队), 10s 一拍, 总上限
90 分钟; 单拍网络/超时异常视为抖动, 记日志继续轮; 仅终态失败/超上限才判任务失败。
"""

import binascii
import json
import os
import re
import time

import requests

from .. import mask, paths

_fallback_log = lambda msg: print('[ai_agnes] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 提交超时: 服务端提交最多等上游 180s → 客户端要比它长(否则客户端先超时, 上游那单却建起来了)
SUBMIT_TIMEOUT_S = 240
# 轮询超时: 服务端查任务最多等 120s → 留够余量
POLL_TIMEOUT_S = 200
REF_UPLOAD_TIMEOUT_S = 300
DL_TIMEOUT_S = 600
# 下载重试节奏(秒): 直链连不上时退避重试(直链 24 小时有效, 重下不占上游额度)
DL_RETRY_DELAYS = (3, 6, 12, 24, 30)
# 直链连挂几次后改走「本站代下」(服务器到 CDN 的线路比客户端稳, 早切早拿到)
DL_FALLBACK_AFTER = 2

# 参考素材大小上限(与上游一致: 图片<15MB/张, 视频<50MB, 音频<15MB/段)
# 上游按 URL 反向拉素材, 拉取窗口是分钟级, 素材统一 24 小时 GC(本站 ai_ref 目录)。
REF_MAX_BYTES = 10 * 1024 * 1024
VIDEO_MAX_BYTES = 30 * 1024 * 1024
AUDIO_MAX_BYTES = 15 * 1024 * 1024

# 数量上限: 参考图≤5 / 参考音频≤3 / 参考视频≤1(上游硬限制)
MAX_REF_IMAGES = 5
MAX_REF_AUDIOS = 3
MAX_REF_VIDEOS = 1

# 轮询
POLL_INTERVAL_S = 10.0
# 轮询上限: 上游排队最长等位 3 小时(SUBMIT_QUEUE_MAX_S) + 生成 5~10 分钟,
# 90 分钟不够 —— 原来 90 分钟一到就判超时, 客户端把还在上游跑的单判死, 成片再也采不回来
# (2026-12-19 实测: 上游已出片成功, 客户端超时判失败, 用户白等一晚上)。
POLL_MAX_WAIT_S = 300 * 60

# 提交失败分两类(同无限量视频专区的口径):
#   A 上游排队类(视频队列已满): 继续在本地等位重试 —— 任务可随时取消。
#   B 瞬时抖动类(限流 429 / 5xx / 网络异常): 自己退避重试。
# 其它(参数错/额度不足) 直接失败, 不空等。
SUBMIT_QUEUEABLE = ('队列已满', 'queue_full')
SUBMIT_TRANSIENT = ('限流', 'rate_limit', 'HTTP 5', '连接失败', '连不上服务',
                     'Connection reset', '网络异常', '超时', '429', '503')
# 额度不足是终态 —— 重试多少次都没用(账号没钱), 不自动重试
SUBMIT_FATAL = ('额度不足', 'insufficient_user_quota', '不支持', 'invalid_request')
# 上游排队最长等位(秒): 与无限量视频专区同口径(3 小时)。等满还没排上就失败, 不无限占着。
SUBMIT_QUEUE_MAX_S = 3 * 3600
# 瞬时抖动重试节奏(秒, 逐次退避): 8 次失败已过 ~10 分钟
SUBMIT_RETRY_DELAYS = (5, 10, 20, 40, 60, 120, 180, 240)

_URL_EXT_RE = re.compile(r'\.(mp4|mov|webm)(?:[?#]|$)', re.I)

def _jitter(base: int, pct: float = 0.35) -> int:
    """把固定间隔变成随机间隔(拟人化: 真人重试节奏不可预测)。

    base 秒 ± pct 比例, 最小 1 秒。比例缩放 → 不会突破"排队最长 3 小时"这类上限。
    """
    try:
        b = int(base)
    except Exception:
        b = 5
    if b <= 0:
        return 1
    import random
    lo = max(1, int(b * (1.0 - pct)))
    hi = max(lo, int(b * (1.0 + pct)))
    return random.randint(lo, hi)



def _sniff_fmt(raw: bytes) -> str:
    """素材真实格式(不信扩展名): 图 png/jpg/webp; 视频 mp4/mov/webm; 音频 mp3/wav"""
    if raw[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'webp'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WAVE':
        return 'wav'
    if raw[4:8] == b'ftyp':
        return 'mov' if raw[8:12] == b'qt  ' else 'mp4'
    if raw[:4] == b'\x1aE\xdf\xa3':
        return 'webm'
    if raw[:3] == b'ID3' or (raw[0:1] == b'\xff' and (raw[1] & 0xE0) == 0xE0):
        return 'mp3'
    return ''


def upload_ref_file(api, path: str, kind: str, on_progress) -> str:
    """参考素材上传(本站 public 直链, 上游自己按 URL 来拉) → 直链 URL。"""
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
                           % (spec['label'], os.path.basename(path),
                              len(raw) / (1024 * 1024.0), spec['max_bytes'] // (1024 * 1024)))
    fmt = _sniff_fmt(raw)
    if fmt and fmt not in spec['ok']:
        raise RuntimeError('%s「%s」实际是 %s 格式, 仅支持 %s, 请转换格式后重新选择'
                           % (spec['label'], os.path.basename(path), fmt,
                              '/'.join(e.lstrip('.').upper() for e in spec['exts'])))
    on_progress('上传%s(%s)…' % (spec['label'], os.path.basename(path)))
    ret = api.agnes_ref_upload(path, kind)
    url = str((ret or {}).get('url') or '')
    if not url:
        raise RuntimeError('%s上传失败: 服务器未返回直链' % spec['label'])
    log_fn('%s已上传: %s' % (spec['label'], url))
    return url


def _drop_part(path: str):
    """删掉半截的 .part(彻底失败时)—— 别在下载目录里留垃圾。"""
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def download_to(url: str, dest_dir: str, prefix: str, on_progress=None,
                fallback=None, server=None) -> str:
    """成片落用户本机(产物不落服务器): prefix_日期_随机.ext

    **多路取片, 一路不行自动换下一路**(用户要求「什么方案最稳定就用哪个」):
      ① 本站代下(首选): 服务器先把上游成片落盘再回传 —— 服务器线路稳 + 支持 Range 续传;
         客户端下完, 服务器立刻删掉临时文件。
      ② 直链(兜底): 客户端自己拉上游 CDN(带 Range 续传)。
      ③ 直链也挂 → 旧兜底(本站代下再流回来)。
    """
    os.makedirs(dest_dir, exist_ok=True)
    tmp = os.path.join(dest_dir, '%s_%s_%s.part'
                       % (prefix, time.strftime('%Y%m%d_%H%M%S'),
                          binascii.hexlify(os.urandom(3)).decode()))
    delays = DL_RETRY_DELAYS
    last_err = None
    for attempt in range(len(delays) + 1):
        pos = os.path.getsize(tmp) if os.path.isfile(tmp) else 0
        # ① 本站代下(服务器线路稳 + 能续传)
        if server:
            try:
                if server(tmp, pos):
                    log_fn('已由本站代下: %s' % tmp)
                    return _finish(tmp, url)
                last_err = RuntimeError('本站代下没拿到')
            except Exception as e:  # noqa: BLE001 一路失败不影响下一路
                last_err = e
            log_fn('本站代下失败, 改走直链: %s' % last_err)
        # ② 直链(客户端自己拉上游 CDN)
        try:
            headers = {'User-Agent': 't15-exe-aiagnes'}
            if pos > 0:
                headers['Range'] = 'bytes=%d-' % pos
            with requests.get(url, stream=True, timeout=(15, DL_TIMEOUT_S),
                              headers=headers) as r:
                if r.status_code == 416 and pos > 0:
                    return _finish(tmp, url)
                r.raise_for_status()
                mode = 'ab' if (pos > 0 and r.status_code == 206) else 'wb'
                if mode == 'wb':
                    pos = 0
                with open(tmp, mode) as f:
                    done = pos
                    last_mb = -1
                    for chunk in r.iter_content(1 << 16):
                        if chunk:
                            f.write(chunk)
                            done += len(chunk)
                            # on_progress 内含取消检查, 每满 1MB 才回调一次
                            mb = done // 1048576
                            if on_progress and mb != last_mb:
                                last_mb = mb
                                on_progress('下载中… %dMB' % mb)
            return _finish(tmp, url)
        except Exception as e:
            if e.__class__.__name__ == '_TaskCanceled':
                raise          # 用户点了取消: 别把取消当成下载失败去重试
            last_err = e
            # ⚠️ 临时文件**留着**(下一次 Range 接着下); 彻底失败才删
            if attempt >= len(delays):
                if fallback:
                    log_fn('直链下载失败(%d 次), 改走本站代下: %s' % (attempt + 1, last_err))
                    got = False
                    for fb in range(2):
                        try:
                            if fallback(tmp):
                                got = True
                                break
                        except Exception as e2:  # noqa: BLE001
                            last_err = e2
                        if fb == 0:
                            _wait(on_progress, 5, '本站代下失败, 5 秒后再试…')
                    if got:
                        log_fn('已由本站代下: %s' % tmp)
                        return _finish(tmp, url)
                _drop_part(tmp)
                raise RuntimeError('下载失败(直链与本站代下都不通): %s' % last_err)
            delay = delays[attempt]
            log_fn('下载失败, %d 秒后重试(%d/%d): %s' % (delay, attempt + 1, len(delays), last_err))
            _wait(on_progress, delay, '下载失败, %d 秒后重试…(%d/%d)' % (delay, attempt + 1, len(delays)))
    _drop_part(tmp)
    raise RuntimeError('下载失败(重试 %d 次仍失败): %s' % (len(delays), last_err))


def _finish(tmp: str, url: str) -> str:
    """下载完成: 改后缀 + 体积校验 + 落最终文件。"""
    m = _URL_EXT_RE.search(url or '')
    ext = (m.group(1).lower() if m else 'mp4')
    size = os.path.getsize(tmp)
    if size < 1024:
        os.remove(tmp)
        raise RuntimeError('下载异常(仅 %dB, 不是有效产物)' % size)
    final = tmp[:-len('.part')] + '.' + ext
    os.replace(tmp, final)
    log_fn('已下载到本机: %s (%s)' % (final, ('%.1fMB' % (size / 1048576.0))
                                     if size >= 1048576 else '%dKB' % (size // 1024)))
    return final


def _params_of(task: dict) -> dict:
    params = task.get('params') or {}
    if isinstance(params, str):
        try:
            params = json.loads(params or '{}')
        except ValueError:
            params = {}
    return params if isinstance(params, dict) else {}


def _wait(on_progress, seconds: float, msg: str):
    """按剩余时间切片等待, 每 5 秒回调一次 on_progress。

    on_progress 内部会检查"用户是否点了取消", 抛 _TaskCanceled → 任务立即变 canceled。
    ⚠️ 不能写成 range(秒数 // 10) 的整数除法: 秒数 < 10 时循环体一次都不执行,
    取消永远传不到, 会变成疯狂重试的死循环。
    """
    deadline = time.time() + max(0.0, float(seconds or 0))
    while True:
        left = deadline - time.time()
        if left <= 0:
            return
        time.sleep(min(5.0, left))
        on_progress(msg)


def _poll(api, no: str, on_progress) -> str:
    """轮询到终态, 返回产物直链; 失败抛异常。"""
    t0 = time.time()
    beat = 0
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('视频专区-排队多 任务超时(>%d 分钟仍未出结果)' % (POLL_MAX_WAIT_S // 60))
        time.sleep(POLL_INTERVAL_S)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('生成中… 已等待 %d 分钟(任务 %s)' % (mins, no))
        try:
            ret = api.request('ai/agnes_query', {'no': no}, auth=True, timeout=POLL_TIMEOUT_S)
        except Exception as e:
            if e.__class__.__name__ == 'KickedError':
                raise
            msg = str(e)
            # 永久性错误(任务被删/不属于我)重试多少次都没用, 直接判失败
            if '任务不存在' in msg or '无权' in msg:
                raise RuntimeError('视频专区-排队多 任务已失效: %s' % msg)
            log_fn('第 %d 拍查询抖动(继续轮): %s' % (beat, e))
            continue
        if not (ret or {}).get('finished'):
            if beat % 6 == 0:
                log_fn('视频专区-排队多 任务 #%s 仍在生成(已轮询 %d 次, 约 %d 分钟)'
                       % (no, beat, mins))
            continue
        if (ret or {}).get('ok') and str((ret or {}).get('url') or ''):
            log_fn('视频专区-排队多 任务 #%s 出片成功(轮询 %d 次, 约 %d 分钟)' % (no, beat, mins))
            return str(ret['url'])
        log_fn('视频专区-排队多 任务 #%s 失败: %s' % (no, (ret or {}).get('error') or '上游未返回产物链接'))
        raise RuntimeError('视频专区-排队多 任务失败: %s'
                           % ((ret or {}).get('error') or '上游未返回产物链接'))


def submit_with_retry(api, body: dict, on_progress) -> dict:
    """提交 + 失败重试(同无限量视频专区口径: 能提交或排队, 别秒失败)。

    - 上游队列已满: 在本地等位重试(最长 3 小时)。
    - 瞬时抖动(限流/5xx/网络): 退避重试 8 次(约 10 分钟)。
    - 额度不足/参数错: 直接失败, 不空等。
    """
    waited = 0      # 排队总时长(秒)
    attempt = 0     # 瞬时抖动已重试次数
    while True:
        try:
            return api.request('ai/agnes_submit', body, auth=True, timeout=SUBMIT_TIMEOUT_S)
        except Exception as e:
            msg = str(e)
            if e.__class__.__name__ == 'KickedError':
                raise          # 登录态失效: 交回桥层走"回登录页"流程
            if any(k in msg for k in SUBMIT_FATAL):
                raise RuntimeError('视频专区-排队多 提交失败: %s' % msg)
            if any(k in msg for k in SUBMIT_QUEUEABLE):
                # 上游满员 → 排队等位(不占服务器队列, 用户点取消即时生效)
                waited += 60
                if waited > SUBMIT_QUEUE_MAX_S:
                    raise RuntimeError('视频专区-排队多 提交排队超时(等满 %d 分钟上游仍满)'
                                       % (SUBMIT_QUEUE_MAX_S // 60))
                log_fn('视频专区-排队多 提交排队中(已等 %d 分钟): %s' % (waited // 60, msg))
                _wait(on_progress, 60, '上游队列已满, 排队等待中…(已等 %d 分钟)' % (waited // 60))
                continue
            if not any(k in msg for k in SUBMIT_TRANSIENT):
                raise RuntimeError('视频专区-排队多 提交失败: %s' % msg)
            # 瞬时抖动 → 退避重试(重试用尽才判失败)
            if attempt >= len(SUBMIT_RETRY_DELAYS):
                raise RuntimeError('视频专区-排队多 提交失败(重试 %d 次仍失败): %s' % (attempt, msg))
            delay = _jitter(SUBMIT_RETRY_DELAYS[attempt])
            attempt += 1
            log_fn('视频专区-排队多 提交重试中(%d/8, %d 秒后再试): %s' % (attempt, delay, msg))
            _wait(on_progress, delay, '提交重试中…(%d/8, %d 秒后)' % (attempt, delay))


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """视频专区-排队多执行器。params: {seconds, ratio, ref_images[], ref_videos[], ref_audios[], dest_dir}"""
    if api is None:
        raise RuntimeError('视频专区-排队多通道未初始化(请重启客户端)')
    params = _params_of(task)
    prompt = (task.get('prompt') or '').strip()
    if not prompt:
        raise RuntimeError('请输入视频画面描述')
    seconds = str(params.get('seconds') or '12')
    ratio = str(params.get('ratio') or '16:9')
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or []) if str(p or '').strip()]
    ref_video_paths = [str(p).strip() for p in (params.get('ref_videos') or []) if str(p or '').strip()]
    ref_audio_paths = [str(p).strip() for p in (params.get('ref_audios') or []) if str(p or '').strip()]
    label = '视频专区-排队多'

    log_fn('任务 #%s 开始: %s seconds=%s ratio=%s 参考图=%d 参考视频=%d 参考音频=%d'
           % (task['id'], label, seconds, ratio, len(ref_paths),
              len(ref_video_paths), len(ref_audio_paths)))

    # 断点续查: params 里已有上游任务号 → 跳过上传/提交直接续查
    no = str(params.get('_agnes_no') or '').strip()
    if no:
        log_fn('任务 #%s 断点续查: 上游任务号=%s' % (task['id'], no))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        images = []
        for i, p in enumerate(ref_paths[:MAX_REF_IMAGES]):
            on_progress('上传参考图 %d/%d…' % (i + 1, min(len(ref_paths), MAX_REF_IMAGES)))
            images.append(upload_ref_file(api, p, 'img', on_progress))
        vids = []
        for i, p in enumerate(ref_video_paths[:MAX_REF_VIDEOS]):
            on_progress('上传参考视频 %d/%d…' % (i + 1, min(len(ref_video_paths), MAX_REF_VIDEOS)))
            vids.append(upload_ref_file(api, p, 'video', on_progress))
        auds = []
        for i, p in enumerate(ref_audio_paths[:MAX_REF_AUDIOS]):
            on_progress('上传参考音频 %d/%d…' % (i + 1, min(len(ref_audio_paths), MAX_REF_AUDIOS)))
            auds.append(upload_ref_file(api, p, 'audio', on_progress))

        on_progress('提交 %s 任务…' % label)
        ret = submit_with_retry(api, {
            'prompt': prompt, 'seconds': seconds, 'ratio': ratio,
            'images': images, 'audios': auds, 'videos': vids,
            # 客户端本地任务号: 服务端按它复用同一行(排队重试不会刷出一堆记录)
            'client_key': 't%s' % int(task.get('id') or 0),
            # 用户点提交的时间: 参考素材要先传完才提交, 几单并发时"到达服务端的
            # 先后"跟"点提交的先后"是反的 —— 服务端按这个时间排队列位, 才先提交先排
            'submitted_at': int(task.get('created_at') or 0),
        }, on_progress)
        no = str((ret or {}).get('no') or '')
        if not no:
            raise RuntimeError('%s 提交失败: 服务器未返回任务号' % label)
        log_fn('任务 #%s 已提交: 上游任务号=%s (上游生成约 5~10 分钟)' % (task['id'], no))
        if save_params:
            try:
                save_params(task['id'], {'_agnes_no': no})
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))

    url = _poll(api, no, on_progress)

    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    log_fn('%s 成片直链: %s' % (label, mask.mask_text(url[:160])))
    local = download_to(url, dest_dir, 'agnes_v', on_progress,
                        server=lambda tmp, start: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'agnes'}, tmp, on_progress, start=start),
                        fallback=lambda tmp: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'agnes'}, tmp, on_progress))
    return {'ok': True, 'type': 'ai_agnes', 'files': [local], 'files_wm': [],
            'videos': [url], 'seconds': seconds, 'ratio': ratio,
            'lastText': '视频专区-排队多 · %s秒 · %s' % (seconds, ratio)}

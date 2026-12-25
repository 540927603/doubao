# -*- coding: utf-8 -*-
"""无限量视频/图片专区执行器(2026-12-06)。

与 云端Minimax-H3 同思路: 不占豆包账号、不碰浏览器, 走自家服务器中转。
差别在中间多了一层: 本站(test15)→ test11 中转(ahapi.php, 账号密码+滑块破解
都在那边)→ 上游站点(域名不写在这里, 也不许出现在客户端任何文案里)。

链路(视频专区):
    可选参考图/视频/音频 → ai/xcdh_upload(本站转发到中转, 拿到上游素材标识 ref)
    → ai/xcdh_submit{prompt, preset, images[], ref_videos[], ref_audios[]}
      拿上游任务号 no(唯一标识)
    → 客户端轮询 ai/xcdh_query{no}(服务端按 no 去上游「我的任务」查)
    → 终态拿下载通道1直链 → 下载落用户本机 downloads/
    → ai/xcdh_img_submit / ai/xcdh_img_query 同理(图片专区, 免费档)

产物不落本站服务器 —— 上游直链(24 小时签名)客户端直接下到本机。

断点续查: 提交成功后立刻把上游任务号 no 经 save_params 落库, 客户端中途退出/
崩溃后 _recover 回 pending 重跑时凭它直接续查, 不重复提交(上游同一条任务不会被
重复跑, 也就不浪费一次免费额度)。

轮询节奏: 上游视频实测 10~30 分钟(免费档排队更久), 前 10 拍 10s 一拍, 之后 15s
一拍, 总上限 90 分钟; 图片一般 10 秒内出图, 3s 一拍, 上限 10 分钟。
单拍网络/超时异常视为抖动, 记日志继续轮; 仅终态失败/超上限才判任务失败。
"""

import binascii
import json
import os
import re
import time

import requests

from .. import mask, paths

_fallback_log = lambda msg: print('[ai_xcdh] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


# 提交超时: 服务端提交最多等中转 180s → 客户端必须比它长, 否则客户端先超时重试,
# 而上游那一单其实已经建起来了(白跑一趟, 还得靠 cid 幂等兜底)。
SUBMIT_TIMEOUT_S = 240
# 轮询超时: 服务端查任务最多等中转 120s → 客户端留够余量, 别在服务端刚要回包时超时
POLL_TIMEOUT_S = 200
REF_UPLOAD_TIMEOUT_S = 300
DL_TIMEOUT_S = 600
# 连接超时: 上游 CDN(Cloudflare)在国内常常连不上, 30s 白等 → 15s 早点换路子
DL_CONNECT_TIMEOUT_S = 15
# 下载重试节奏(秒): 直链偶发连不上时退避重试(直链 24 小时有效, 重下不占额度)
DL_RETRY_DELAYS = (3, 6, 12, 24, 30)
# 直链连挂几次后改走「本站代下」(2026-12-10 用户实测: 国内 → 上游 Cloudflare 节点
# 时通时不通, 直链失败两次还死磕要等 1 分半才轮到兜底; 服务器到 CDN 的线路比客户端稳得多,
# 早切早拿到 —— 直链留着当首选, 连挂两次就让服务器代下)
DL_FALLBACK_AFTER = 2
# 上传重试节奏(秒, 逐次退避): 2026-12-20 用户要求「上传失败也要有重试机制」。
# 素材是**串行**一张张传的(顺序 = 提示词里 @图片N 的编号), 这里只加重试, 不改串行。
UPLOAD_RETRY_DELAYS = (3, 8, 20)


def _is_transient_upload_err(e) -> bool:
    """上传失败算不算「瞬时类」(值得重试): 网络异常/5xx 才重试, 业务错不重试。

    业务错(文件太大/格式不支持/上游明确拒绝)重试多少次都一样, 白等;
    网络异常/超时/5xx 是抽风, 重试常常就过了。
    """
    code = getattr(e, 'code', None)
    if code is None:
        code = getattr(e, 'status_code', None)
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = 0
    if code == -1:              # 客户端统一用 -1 表示网络异常
        return True
    if 500 <= code <= 599:      # 服务端/中转 5xx
        return True
    msg = str(e)
    return any(k in msg for k in ('网络异常', '超时', 'Connection', 'HTTP 5',
                                  '未获得服务器响应', 'Remote end closed'))

# 上游同一账号最多 2 个任务同时跑(boot 返回 umax=2): 满员时上游直接拒收。
# 排队放在客户端做(用户要求): 提交不上就一直等, 不占服务器队列; 任务可随时取消。
SUBMIT_FULL_WAIT_S = 60        # 每轮等待间隔
SUBMIT_QUEUE_MAX_S = 3 * 3600  # 最多排队 3 小时(与服务端"排队位只算 3 小时内的"一致)

# 提交报错分两类(2026-12-07 用户实测: 第二个任务秒失败「登录页打不开(HTTP 0)」——
# 上游登录页那会儿正好连不上, 不是这单本身有问题, 直接判失败太亏):
#   A 满员/排队类: 上游同一账号最多 2 个任务, 满了继续在本地等位(用户要求: 能提交或排队)。
#   B 瞬时抖动类: 连接层抽风(登录页打不开/连接被重置/没拿到响应…) —— 自己退避重试,
#     重试用完还不行才判失败。
# 其它(业务错: 没开通/参数错) 直接失败, 不空等。
# 2026-12-20 复查补: 上游"占位后超时"返回的是「账号并发位已满 / 限流」,
# 原来不在这个表里 -> 客户端把它当硬失败, 客户排了 3 小时最后被判死, 成片也丢了。
# 现在一律当"等位"处理, 继续排队等上游空位。
SUBMIT_QUEUEABLE = ('还有任务在跑', '还在生成', '任务位已满',
                    '并发位已满', '账号并发位已满', '限流', '还在排队', '占位')
SUBMIT_TRANSIENT = ('登录页打不开', '登陆页打不开', 'HTTP 0', '连接失败', '连不上服务',
                     'Connection reset', '未获得服务器响应', '中转', '网络异常',
                     '超时', 'HTTP 5')
# 瞬时抖动的重试节奏(秒, 逐次退避): 8 次失败已过 ~10 分钟, 足够扛住上游一次小抖动
SUBMIT_RETRY_DELAYS = (5, 10, 20, 40, 60, 120, 180, 240)

# 参考素材大小上限(与服务端 xcdh_upload 同口径; 2026-12-06 实测上游的真实上限):
#   图片 10MB(上游原话「图片最多 10MB」; 11.5MB 被拒)
#   视频 25MB(25.00MB 能过, 25.81MB 报「上游上传返回异常」)
#   音频 20MB(19.25MB 能过, 23.00MB 被拒)
# 照着上游的上限卡, 用户传超了就当场报错, 别白等一趟上传才失败。
REF_MAX_BYTES = 10 * 1024 * 1024
VIDEO_MAX_BYTES = 25 * 1024 * 1024
AUDIO_MAX_BYTES = 20 * 1024 * 1024
# 数量上限: 上游页面写「参考图最多 9 张」(各档位不同: 15 秒档 7 / 20·30 秒档 9),
# 前端按当前档位卡死(xcdhMaxImg), 这里留上游的绝对上限兜底, 免得以后开了别的档位丢素材
MAX_REF_IMAGES = 9
MAX_REF_VIDEOS = 1
MAX_REF_AUDIOS = 1

# 轮询
VIDEO_POLL_INTERVAL_S = 10.0
VIDEO_POLL_INTERVAL_LATE_S = 15.0
VIDEO_POLL_FAST_BEATS = 10
# 轮询上限: 上游限流时先给"占位记录", 等 ~45 分钟(fake_min)才排上;
# 排上后再生成 10~30 分钟, 再加下载, 总时长轻松超过 90 分钟 ——
# 原来 90 分钟一到就判超时, 任务在客户端被判失败, 成片再也采不回来
# (2026-12-19 实测: 上游已出片成功, 客户端超时判失败, 用户白等一晚上)。
VIDEO_POLL_MAX_WAIT_S = 300 * 60
IMG_POLL_INTERVAL_S = 3.0
# 图片专区轮询上限: 上游出图 5~10 分钟, 但上游同账号只允许 1 个任务位 ——
# 前面还有别的单在跑就得等位, 10 分钟根本不够(原来 10 分钟一到就判超时, 任务被误杀)。
IMG_POLL_MAX_WAIT_S = 60 * 60

# 图片专区画幅比例(上游 image.php 只这 5 个)
IMG_RATIOS = ('1:1', '4:3', '3:4', '16:9', '9:16')
# 图片专区参考图(图生图)数量上限: 官方页面写「最多 3 张 · 只有免费档吃参考图」
IMG_REF_MAX = 3

_URL_EXT_RE = re.compile(r'\.(mp4|mov|webm|png|jpe?g|webp)(?:[?#]|$)', re.I)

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
    """参考素材上传(本站转发到中转, 中转再传到上游) → 上游素材标识 ref。"""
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
    # 2026-12-20 用户要求: 上传失败要有重试机制 —— 串行一张张传, 传成功才继续下一步。
    # 拿不到 ref 绝不继续(不会带着没传成功的素材去提交)。
    ref = ''
    last_err = None
    for attempt in range(len(UPLOAD_RETRY_DELAYS) + 1):
        try:
            ret = api.xcdh_ref_upload(path, kind)
            ref = str((ret or {}).get('ref') or '')
            if ref:
                break
            last_err = RuntimeError('服务器未返回素材标识')
        except Exception as e:  # noqa: BLE001
            if e.__class__.__name__ == '_TaskCanceled':
                raise
            last_err = e
            if not _is_transient_upload_err(e):
                break               # 业务错(太大/格式不对…): 重试没意义, 直接报
        if attempt < len(UPLOAD_RETRY_DELAYS):
            delay = UPLOAD_RETRY_DELAYS[attempt]
            log_fn('%s上传失败, %d 秒后重试(%d/%d): %s'
                   % (spec['label'], delay, attempt + 1, len(UPLOAD_RETRY_DELAYS), last_err))
            on_progress('%s上传失败, %d 秒后重试(%d/%d)…'
                        % (spec['label'], delay, attempt + 1, len(UPLOAD_RETRY_DELAYS)))
            time.sleep(delay)
    if not ref:
        raise RuntimeError('%s上传失败(重试 %d 次仍不行): %s'
                           % (spec['label'], len(UPLOAD_RETRY_DELAYS), last_err))
    log_fn('%s已上传: %s (%s, %.1fKB)'
           % (spec['label'], ref, os.path.basename(path), len(raw) / 1024.0))
    return ref


def _drop_part(path: str):
    """删掉半截的 .part(彻底失败时)—— 别在下载目录里留垃圾。"""
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def _dl_direct(url: str, tmp: str, pos: int, on_progress=None) -> bool:
    """直链下载(带 Range 断点续传)。成功返回 True; 失败抛异常。"""
    headers = {'User-Agent': 't15-exe-aixcdh'}
    if pos > 0:
        headers['Range'] = 'bytes=%d-' % pos
    with requests.get(url, stream=True, timeout=(DL_CONNECT_TIMEOUT_S, DL_TIMEOUT_S),
                      headers=headers) as r:
        if r.status_code == 416 and pos > 0:
            return True                             # 已经下完(服务端说范围不合法)
        r.raise_for_status()
        mode = 'ab' if (pos > 0 and r.status_code == 206) else 'wb'
        if mode == 'wb':
            pos = 0                                 # 服务端没接 Range(回了 200) → 从头写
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
    return True


def download_to(url: str, dest_dir: str, prefix: str, on_progress=None,
                default_ext: str = 'mp4', fallback=None, server=None,
                fast_url: str = '') -> str:
    """成片落用户本机(产物不落服务器): prefix_日期_随机.ext
    default_ext: URL 里认不出扩展名时的兜底(视频 mp4 / 图片 png)

    **多路取片, 一路不行自动换下一路**(用户要求「什么方案最稳定就用哪个, 不行自动重试几个方案」):
      ① 高速直链(2026-12-20 用户要求: 有高速下载先用高速下载): 上游成片页的
         「高速下载」按钮 = 阿里云 OSS 直链, 国内直连比 Cloudflare 稳得多, 客户端自己拉最快。
      ② 本站代下: 服务器先把上游成片落盘再回传 —— 服务器到上游的线路比客户端稳,
         且支持 Range 断点续传; 客户端整个下完, 服务器立刻删掉临时文件。
      ③ 直链(兜底): 客户端自己拉上游 CDN(带 Range 续传)。
      ④ 直链都失败 → 旧兜底(本站代下再流回来)。
      高速直链失败不阻断: 自动往下走旧方案(本站代下 → 直链 → 旧兜底)。
    每路都支持**断点续传**: 临时文件名固定, 断了用 Range 接着下, 不从头再来。
    fallback: 可调用对象(f(tmp_path) -> bool), 传入临时文件路径。
    server:   可调用对象(f(tmp_path, start) -> bool), 本站代下(带续传起点)。
    """
    os.makedirs(dest_dir, exist_ok=True)
    label_hint = prefix
    # 临时文件名在重试之间**不变** → 断了能接着下(Range), 不用从头再来
    tmp = os.path.join(dest_dir, '%s_%s_%s.part'
                       % (prefix, time.strftime('%Y%m%d_%H%M%S'),
                          binascii.hexlify(os.urandom(3)).decode()))
    last_err = None
    fast_tried = False
    for attempt in range(len(DL_RETRY_DELAYS) + 1):
        # 已经下了一半 → 各路都带着 Range 接着下
        pos = os.path.getsize(tmp) if os.path.isfile(tmp) else 0
        # ① 高速直链(有高速下载先用高速下载; 失败不阻断, 往下走旧方案)
        if fast_url and not fast_tried:
            fast_tried = True
            try:
                if _dl_direct(fast_url, tmp, pos, on_progress):
                    log_fn('%s 已由高速下载直链取回: %s' % (label_hint, tmp))
                    return _finish(tmp, fast_url, default_ext, label_hint)
            except Exception as e:  # noqa: BLE001 高速挂了不影响旧方案
                if e.__class__.__name__ == '_TaskCanceled':
                    raise
                last_err = e
            log_fn('%s 高速下载直链失败, 改走旧方案: %s' % (label_hint, last_err))
        # ② 本站代下(服务器线路稳 + 能续传)
        if server:
            try:
                if server(tmp, pos):
                    log_fn('%s 已由本站代下: %s' % (label_hint, tmp))
                    return _finish(tmp, url, default_ext, label_hint)
                last_err = RuntimeError('本站代下没拿到')
            except Exception as e:  # noqa: BLE001 一路失败不影响下一路
                last_err = e
            log_fn('%s 本站代下失败, 改走直链: %s' % (label_hint, last_err))
        # ③ 直链(客户端自己拉上游 CDN)
        try:
            if _dl_direct(url, tmp, pos, on_progress):
                return _finish(tmp, url, default_ext, label_hint)
        except Exception as e:
            if e.__class__.__name__ == '_TaskCanceled':
                raise          # 用户点了取消: 别把取消当成下载失败去重试
            last_err = e
            # ⚠️ 临时文件**留着**(下一次 Range 接着下); 彻底失败才删
            if attempt >= len(DL_RETRY_DELAYS):
                # ③ 直链也挂 → 旧兜底(本站代下再流回来), 也给 2 次机会
                if fallback:
                    log_fn('%s 直链下载失败(%d 次), 改走本站代下: %s'
                           % (label_hint, attempt + 1, last_err))
                    got = False
                    for fb in range(2):
                        try:
                            if fallback(tmp):
                                got = True
                                break
                        except Exception as e2:  # noqa: BLE001 兜底失败照样按下载失败报
                            last_err = e2
                        if fb == 0:
                            _wait(on_progress, 5, '本站代下失败, 5 秒后再试…')
                    if got:
                        log_fn('%s 已由本站代下: %s' % (label_hint, tmp))
                        return _finish(tmp, url, default_ext, label_hint)
                _drop_part(tmp)
                raise RuntimeError('下载失败(直链与本站代下都不通): %s' % last_err)
            delay = DL_RETRY_DELAYS[attempt]
            log_fn('下载失败, %d 秒后重试(%d/%d): %s'
                   % (delay, attempt + 1, len(DL_RETRY_DELAYS), last_err))
            _wait(on_progress, delay,
                  '下载失败, %d 秒后重试…(%d/%d)'
                  % (delay, attempt + 1, len(DL_RETRY_DELAYS)))
    _drop_part(tmp)
    raise RuntimeError('下载失败(重试 %d 次仍失败): %s' % (len(DL_RETRY_DELAYS), last_err))


def _finish(tmp: str, url: str, default_ext: str, label_hint: str) -> str:
    """下载完成: 改后缀 + 体积校验 + 落最终文件。"""
    m = _URL_EXT_RE.search(url or '')
    ext = (m.group(1).lower() if m else default_ext)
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


def _poll(api, path: str, body: dict, on_progress, label: str,
          interval_s: float, late_interval_s: float, fast_beats: int,
          max_wait_s: int, task_id: str) -> tuple:
    """轮询到终态, 返回 (产物直链, 高速下载直链); 失败抛异常。

    高速直链 = 上游成片页「高速下载」按钮给的阿里云 OSS 直链(24h 有效),
    国内直连比 Cloudflare 稳得多 —— 有它就优先用它把成片拉回本机。
    """
    t0 = time.time()
    beat = 0
    while True:
        if time.time() - t0 > max_wait_s:
            raise RuntimeError('%s 任务超时(>%d 分钟仍未出结果)'
                               % (label, max_wait_s // 60))
        wait = interval_s if beat < fast_beats else late_interval_s
        time.sleep(wait)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('生成中… 已等待 %d 分钟(任务 %s)' % (mins, task_id))
        try:
            ret = api.request(path, body, auth=True, timeout=POLL_TIMEOUT_S)
        except Exception as e:
            if e.__class__.__name__ == 'KickedError':
                raise
            msg = str(e)
            # 永久性错误(任务被删/不属于我)重试多少次都没用, 直接判失败;
            # 其余(网络抖动/超时)当抖动继续轮
            if '任务不存在' in msg or '无权' in msg:
                raise RuntimeError('%s 任务已失效: %s' % (label, msg))
            log_fn('第 %d 拍查询抖动(继续轮): %s' % (beat, e))
            continue
        if not (ret or {}).get('finished'):
            # 每分钟记一条(客户端日志进 client.log, 用户报障直接发这段就能定位)
            if beat % 6 == 0:
                log_fn('%s 任务 #%s 仍在生成(已轮询 %d 次, 约 %d 分钟)'
                       % (label, task_id, beat, mins))
            continue
        if (ret or {}).get('ok') and str((ret or {}).get('url') or ''):
            log_fn('%s 任务 #%s 出片成功(轮询 %d 次, 约 %d 分钟)'
                   % (label, task_id, beat, mins))
            # 2026-12-12: 限免时上游把成片搬到了高速存储(阿里云 OSS)——
            # 这条直链 24 小时内有效, 国内直连比 Cloudflare 快得多
            fast_url = str((ret or {}).get('fast_url') or '')
            if not fast_url and (ret or {}).get('fast'):
                # 老服务端只回 fast 布尔位 → 那 url 本身就是高速直链
                fast_url = str(ret['url'])
            if fast_url:
                log_fn('%s 成片走高速直链(24 小时有效)' % label)
            return str(ret['url']), fast_url
        log_fn('%s 任务 #%s 失败: %s' % (label, task_id, (ret or {}).get('error') or '上游未返回产物链接'))
        raise RuntimeError('%s 任务失败: %s'
                           % (label, (ret or {}).get('error') or '上游未返回产物链接'))
    return ''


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


def submit_with_queue(api, path: str, body: dict, on_progress, label: str) -> dict:
    """提交 + 失败重试/排队(用户要求: 能提交或排队, 别秒失败)。

    - 满员(上游同一账号最多 2 个任务): 继续在本地排队等位, 最多等 3 小时。
    - 瞬时抖动(登录页打不开/连接被重置…): 退避重试 8 次(约 10 分钟), 还不行才判失败。
    - 业务错(没开通/参数错): 直接失败, 不空等。
    """
    waited = 0      # 排队总时长(秒)
    attempt = 0     # 瞬时抖动已重试次数
    while True:
        try:
            return api.request(path, body, auth=True, timeout=SUBMIT_TIMEOUT_S)
        except Exception as e:
            msg = str(e)
            if e.__class__.__name__ == 'KickedError':
                raise          # 登录态失效: 交回桥层走"回登录页"流程, 别在这里重试
            if any(k in msg for k in SUBMIT_QUEUEABLE):
                # 满员 → 排队等位(不占服务器队列, 用户点取消即时生效)
                # 2026-12-09: 服务端会带 wait(它按上游账号维度算了该等多久) →
                # 有就按它来, 没有才用本地默认值; 再叠抖动(拟人化)。
                # 2026-12-12: 服务端还会带 ahead(前面还有几单) → 直接显示给客户。
                _data = getattr(e, 'data', None) or {}
                _wait_s = SUBMIT_FULL_WAIT_S
                try:
                    _w = int(_data.get('wait') or 0)
                    if _w > 0:
                        _wait_s = _w
                except Exception:
                    pass
                try:
                    _ahead = int(_data.get('ahead') or 0)
                except Exception:
                    _ahead = 0
                _wait_s = _jitter(_wait_s)
                waited += _wait_s
                if waited > SUBMIT_QUEUE_MAX_S:
                    raise RuntimeError('%s 提交排队超时(等满 %d 分钟上游仍满)'
                                       % (label, SUBMIT_QUEUE_MAX_S // 60))
                log_fn('%s 提交排队中(已等 %d 分钟): %s' % (label, waited // 60, msg))
                # 抖动: 固定间隔 → 上游一眼看出是脚本(2026-12-09 对方反馈)
                _tip = ('前面还有 %d 单, ' % _ahead) if _ahead > 0 else ''
                # 文案要让人看得懂: 为什么在等 / 排第几 / 已经等了多久 / 大概还要等
                _wait(on_progress, _wait_s,
                      '任务位已满, %s排队等待中…(已等 %d 分钟, 约 %d 秒后重试)'
                      % (_tip, waited // 60, _wait_s))
                continue
            if not any(k in msg for k in SUBMIT_TRANSIENT):
                raise RuntimeError('%s 提交失败: %s' % (label, e))
            # 瞬时抖动 → 退避重试(重试用尽才判失败)
            if attempt >= len(SUBMIT_RETRY_DELAYS):
                raise RuntimeError('%s 提交失败(重试 %d 次仍连不上): %s'
                                   % (label, attempt, e))
            delay = _jitter(SUBMIT_RETRY_DELAYS[attempt])
            attempt += 1
            log_fn('%s 提交重试中(%d/%d, %d 秒后再试): %s'
                   % (label, attempt, len(SUBMIT_RETRY_DELAYS), delay, msg))
            _wait(on_progress, delay,
                  '提交重试中…(%d/%d, %d 秒后)' % (attempt, len(SUBMIT_RETRY_DELAYS), delay))


# 上游"限流 / 并发位已满"**不是终态**: 那一单被上游占位后判死, 重新提交就能排上。
# 2026-12-20 复查(生产库实测: 近 7 天 6 单 video 失败里大半都带着上游任务号,
# 错误是「上游限流(账号并发位已满, 提交被上游占位后超时)」)—— 原来一次限流就判失败,
# 客户排了 3 小时最后什么都没拿到, 而上游那一单还占着并发位, 后面全在排队。
RATE_HINTS = ('限流', '并发位已满', '任务位已满', '还在生成')
# 限流后最多重新提交几次(每次都会重新等位, 别无限刷上游)
RATE_MAX_RESUBMIT = 3


def _xcdh_submit_task(api, task, params, prompt, preset, ref_paths,
                      ref_video_paths, ref_audio_paths, on_progress, label,
                      save_params=None, cid_suffix=''):
    """上传参考素材 + 提交上游 → 返回上游任务号(no)。

    参考素材**串行**逐张传, 一张传完拿不到上游 ref 就抛错中止(绝不带着没传成功的
    素材去提交); 传完的顺序 = 上传给上游的顺序 = images[] 的顺序 = 提示词里
    @图片1..N 的编号(上游按序号认素材, 顺序乱了人物就对不上)。别改成并发上传。
    限流重提时会重新传一遍素材(上游的 ref 有有效期, 复用旧 ref 可能已失效)。
    """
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
    ret = submit_with_queue(api, 'ai/xcdh_submit', {
        'prompt': prompt, 'preset': preset,
        'images': images, 'ref_videos': vids, 'ref_audios': auds,
        # 客户端本地任务号: 服务端按它复用同一行(排队重试不会刷出一堆记录)
        'client_key': 't%s' % int(task.get('id') or 0),
        # 限流重提: 换一个 cid, 否则上游的幂等会命中上一单(那一单已经被判死)
        'cid_suffix': cid_suffix,
        # 用户点提交的时间: 参考素材要先传完才提交, 几单并发时"到达服务端的
        # 先后"跟"点提交的先后"是反的 —— 服务端按这个时间排队列位, 才先提交先排
        'submitted_at': int(task.get('created_at') or 0),
    }, on_progress, label)
    no = str((ret or {}).get('no') or '')
    if not no:
        raise RuntimeError('%s 提交失败: 服务器未返回任务号' % label)
    log_fn('任务 #%s 已提交%s: 上游任务号=%s (上游生成约 10~30 分钟)'
           % (task['id'], ('(限流重提%s)' % cid_suffix) if cid_suffix else '', no))
    if save_params:
        try:
            save_params(task['id'], {'_xcdh_no': no})
        except Exception as e:  # noqa: BLE001
            log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))
    return no


def run_video(task: dict, api, on_progress, save_params=None) -> dict:
    """视频专区执行器。params: {preset, ref_images[], ref_videos[], ref_audios[], dest_dir}"""
    if api is None:
        raise RuntimeError('视频专区-H3通道未初始化(请重启客户端)')
    params = _params_of(task)
    prompt = (task.get('prompt') or '').strip()
    if not prompt:
        raise RuntimeError('请输入视频画面描述')
    preset = str(params.get('preset') or '').strip()
    if not preset:
        raise RuntimeError('请选择档位')
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or []) if str(p or '').strip()]
    ref_video_paths = [str(p).strip() for p in (params.get('ref_videos') or []) if str(p or '').strip()]
    ref_audio_paths = [str(p).strip() for p in (params.get('ref_audios') or []) if str(p or '').strip()]
    label = '视频专区-H3'

    log_fn('任务 #%s 开始: %s preset=%s 参考图=%d 参考视频=%d 参考音频=%d'
           % (task['id'], label, preset, len(ref_paths), len(ref_video_paths), len(ref_audio_paths)))

    # 断点续查: params 里已有上游任务号 → 跳过上传/提交直接续查
    no = str(params.get('_xcdh_no') or '').strip()
    if no:
        log_fn('任务 #%s 断点续查: 上游任务号=%s' % (task['id'], no))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        no = _xcdh_submit_task(api, task, params, prompt, preset, ref_paths,
                               ref_video_paths, ref_audio_paths, on_progress, label,
                               save_params)

    # 轮询: 上游"限流"不是终态 → 重新提交等位(2026-12-20 复查)
    resubmit = 0
    while True:
        try:
            url, fast_url = _poll(api, 'ai/xcdh_query', {'no': no}, on_progress, label,
                                   VIDEO_POLL_INTERVAL_S, VIDEO_POLL_INTERVAL_LATE_S,
                                   VIDEO_POLL_FAST_BEATS, VIDEO_POLL_MAX_WAIT_S, no)
            break
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if resubmit >= RATE_MAX_RESUBMIT or not any(k in msg for k in RATE_HINTS):
                raise
            resubmit += 1
            log_fn('%s 上游限流(第 %d 次), 重新提交等位: %s'
                   % (label, resubmit, msg[:140]))
            on_progress('上游限流(并发位已满), 重新提交排队中 · 第 %d 次' % resubmit)
            no = _xcdh_submit_task(api, task, params, prompt, preset, ref_paths,
                                   ref_video_paths, ref_audio_paths, on_progress, label,
                                   save_params, cid_suffix='_r%d' % resubmit)

    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    log_fn('%s 成片直链: %s' % (label, url[:160]))
    local = download_to(url, dest_dir, 'xcdh_v', on_progress,
                        fast_url=fast_url,
                        server=lambda tmp, start: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'video'}, tmp, on_progress, start=start),
                        fallback=lambda tmp: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'video'}, tmp, on_progress))
    return {'ok': True, 'type': 'ai_xcdh', 'files': [local], 'files_wm': [],
            'videos': [mask.mask_text(url)], 'preset': preset,
            'lastText': '视频专区-H3 · %s' % preset}


def upload_img_ref_file(api, path: str, on_progress) -> str:
    """图片专区参考图上传(本站 → 中转 → 上游) → 上游直链 URL。

    官方协议(上游 image.php 页面源码): 上传后拿到一个直链, 提交时以 refs 数组带上
    (最多 3 张, 只有免费档吃参考图)。上游出图后会把参考图删掉 —— 本站留了副本,
    提交前发现失效的会自动补传一次(用户不用重选图)。
    """
    if not path or not os.path.isfile(path):
        raise RuntimeError('参考图不存在: %s' % (path or '(未选择)'))
    with open(path, 'rb') as f:
        raw = f.read()
    if not raw:
        raise RuntimeError('参考图「%s」为空文件' % os.path.basename(path))
    if len(raw) > REF_MAX_BYTES:
        raise RuntimeError('参考图「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再提交'
                           % (os.path.basename(path), len(raw) / (1024 * 1024.0),
                              REF_MAX_BYTES // (1024 * 1024)))
    fmt = _sniff_fmt(raw)
    if fmt and fmt not in ('jpg', 'png', 'webp'):
        raise RuntimeError('参考图「%s」实际是 %s 格式, 仅支持 PNG/JPG/WEBP, 请转换格式后重新选择'
                           % (os.path.basename(path), fmt))
    on_progress('上传参考图(%s)…' % os.path.basename(path))
    ret = api.xcdh_img_ref_upload(path)
    url = str((ret or {}).get('ref') or '')
    if not url:
        raise RuntimeError('参考图上传失败: 服务器未返回参考图地址')
    log_fn('参考图已上传: %s (%s, %.1fKB)'
           % (url[:120], os.path.basename(path), len(raw) / 1024.0))
    return url


def run_image(task: dict, api, on_progress, save_params=None) -> dict:
    """图片专区执行器(免费档)。params: {ratio, tier, ref_images[], dest_dir}"""
    if api is None:
        raise RuntimeError('无限量图片专区通道未初始化(请重启客户端)')
    params = _params_of(task)
    prompt = (task.get('prompt') or '').strip()
    if not prompt:
        raise RuntimeError('请输入画面描述')
    ratio = str(params.get('ratio') or '1:1').strip()
    if ratio not in IMG_RATIOS:
        ratio = '1:1'
    tier = str(params.get('tier') or 'free').strip() or 'free'
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or []) if str(p or '').strip()]
    label = '无限量图片专区'

    log_fn('任务 #%s 开始: %s ratio=%s tier=%s 参考图=%d'
           % (task['id'], label, ratio, tier, len(ref_paths)))

    no = str(params.get('_xcdh_no') or '').strip()
    if no:
        log_fn('任务 #%s 断点续查: 上游任务号=%s' % (task['id'], no))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        # 参考图(图生图): **串行**逐张上传(顺序 = 用户选择的顺序), 拿不到上游直链就中止,
        # 绝不带着没传成功的参考图去提交(官方硬上限 3 张)
        refs = []
        for i, p in enumerate(ref_paths[:IMG_REF_MAX]):
            on_progress('上传参考图 %d/%d…' % (i + 1, min(len(ref_paths), IMG_REF_MAX)))
            refs.append(upload_img_ref_file(api, p, on_progress))
        on_progress('提交 %s 任务…' % label)
        ret = submit_with_queue(api, 'ai/xcdh_img_submit', {
            'prompt': prompt, 'ratio': ratio, 'tier': tier,
            'refs': refs,
            'client_key': 't%s' % int(task.get('id') or 0),
            'submitted_at': int(task.get('created_at') or 0),
        }, on_progress, label)
        no = str((ret or {}).get('no') or '')
        if not no:
            raise RuntimeError('%s 提交失败: 服务器未返回任务号' % label)
        log_fn('任务 #%s 已提交: 上游任务号=%s' % (task['id'], no))
        if save_params:
            try:
                save_params(task['id'], {'_xcdh_no': no})
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))

    url, fast_url = _poll(api, 'ai/xcdh_img_query', {'no': no}, on_progress, label,
                           IMG_POLL_INTERVAL_S, IMG_POLL_INTERVAL_S, 10,
                           IMG_POLL_MAX_WAIT_S, no)

    on_progress('出图完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    log_fn('%s 出图直链: %s' % (label, url[:160]))
    local = download_to(url, dest_dir, 'xcdh_i', on_progress, default_ext='png',
                        fast_url=fast_url,
                        server=lambda tmp, start: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'image'}, tmp, on_progress, start=start),
                        fallback=lambda tmp: api.download_stream(
                            'ai/xcdh_dl', {'no': no, 'kind': 'image'}, tmp, on_progress))
    return {'ok': True, 'type': 'ai_xcdh_img', 'files': [local], 'files_wm': [],
            'images': [mask.mask_text(url)], 'ratio': ratio,
            'lastText': '无限量图片专区 · %s' % ratio}


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """队列 executor 入口: 按任务类型分派视频/图片。"""
    if str(task.get('type') or '') == 'ai_xcdh_img':
        return run_image(task, api, on_progress, save_params=save_params)
    return run_video(task, api, on_progress, save_params=save_params)


# ─────────────────── 豆包对话: H3 六段式提示词(2026-12-07) ───────────────────
# 结构按 MiniMax 官方 h3-prompt-writing skill 的"全参照(Ref2VA)六段式":
#   subject_definitions / summary / retention_analysis / detailed_description
#   / overall_soundscape / non_diegetic_music
# 字段名、段落顺序、参照标签(@图片1 / @视频1 / @音频1)一字不差 ——
# 素材编号统一写 @图片N(跟其它菜单一样, 原样发给上游); 素材点名错了人物就会走样。
# 硬规则来自上游「写法踩坑 · 六条对照」+ 官方指南: 不认否定词 / 不继承第 2 段素材 /
# 不认超过两段 / 台词要包 <d> / 运镜要写类型+幅度+速度。

H3_SIX_FORMAT = """【输出结构: 六段式, 字段名与顺序一字不差】
subject_definitions:
summary:
retention_analysis:
detailed_description:
overall_soundscape:
non_diegetic_music:

【每一段怎么写】
1) subject_definitions —— 逐行定义"要被追踪"的素材, 每行一个编号:
   - 参考图 → @图片1、@图片2…; 参考视频 → @视频1…; 参考音频 → @音频1…
   - 可复用的可见内容(人物 / 动物 / 场景 / 服装 / 道具 / 风格 / 动作)写成 <Subject 1>、<Subject 2>…
     一个 Subject 可以由多个素材共同定义(写清每个素材分别提供什么: 外貌来自 @图片1、走路动作来自 @视频1);
     一个素材也可以拆出多个 Subject。
   - 只用来定义人物或场景的参考图, **不要**单开一行 @图片N, 直接在对应的 <Subject N> 里引用它;
     只有当这张图本身是首帧 / 尾帧 / 关键帧 / 构图锚点时, 才单开一行(如 @图片2 is the first frame of [Shot 1])。
   - 编号一旦定下, 六段里必须始终是同一个含义, 中途不许换号、不许新增没传过的编号。
   - 参考图是"多格拼图/角色卡"(一张图里有多个人物或多个角度)时, 单独给它开一行 @图片N,
     写清每一格是什么, 并让镜头指向具体那一格(如 the shot begins from the full front view in @图片2)。
2) summary —— 一段短话, 开头是方括号任务类型前缀, 例如 [reference generation]、
   [reference generation + audio reference]; 后面用上面定好的编号讲清主体、镜头走向、素材各起什么作用。
   这一段不许出现新编号。
3) retention_analysis —— 每个编号一行, 格式 "<编号> (appears in [Shot 1]): 关系 - 说明":
   这一段只记录"参考素材被保留/转移了什么", **不许写台词歌词, 不许出现 (S1)(S2) 这种说话人编号**, 不许写画面动作。
   - 可见内容(<Subject N> / @图片N / @视频N)的关系词只能用
     fully_preserved(完全保留) / partially_preserved(部分保留) / attribute_transfer(特征转移) / weak_reference(只参考感觉)
   - 音频(@音频N)的关系词只能用 fully_copy(整段照搬) / partially_copy(部分照搬) / reference(只借鉴音色节奏) / weak_reference
4) detailed_description —— 主体正文, 目标 {words} 词左右:
   - 开头先用一到两句定住风格与画面基调, 然后从 [Shot 1] 开始写。
   - 客户原稿里写了风格(写实/电影/3D/动画/水墨/赛博/胶片…)就照他的来, 一个字别改;
     没写风格就按平台默认写「写实电影质感，自然光影。」(与官方模板同款)。
   - 本单只有 1 张参考图且它就是首帧时, 在 [Shot 1] 里点明首帧来自它(如 the shot begins from @图片1);
     有多张图/有视频/有音频时, 人物与场景一律用 <Subject N> 绑定, 不要只靠图片编号。
   - 第一镜不加时间戳; 之后的镜头写成 "[Shot 2] At 00:03.500, …", 切点时间必须严格递增且落在 {sec} 秒内。
     一个切点只写一个时间戳, 不要写区间(别写 [5s-8s]); 每次切镜要带来新的信息
     (主体/空间/状态/视角/时间), 只是距离或角度变了一点就别切, 用运镜代替。
   - 每个镜头依次写清: 构图(景别/机位) → 主体外貌与位置 → 环境与光线 → 动作与状态变化 → 运镜 → 该镜头的同期声。
   - 正文语言跟客户原稿一致(客户写中文就写中文); 字段名、标签、关系词一律用下面的英文原样。
   - 运镜写成一句自然的话, 含"运动类型 + 幅度 + 速度":
     Push In / Pull Out / Pan Left / Pan Right / Truck Left / Truck Right / Tilt Up / Tilt Down /
     Pedestal Up / Arc Shot / Tracking Shot / Static Shot / POV…; 幅度 with small amplitude / with large amplitude;
     速度 at slow speed / at fast speed。幅度与速度只在有意义时才写。
   - 台词: 说话人给稳定编号 (S1)(S2), 身份与说话方式写在 <d> 外面, 台词一律包 <d>[台词语种] 台词</d>;
     台词与歌词保持客户原话原语言, 一个字不许改; 屏幕里出现的文字用英文双引号原样写出。
     · (S1)(S2) 是"声音编号"不是角色编号, 同一个人在所有镜头里都用同一个编号; 两人同时说写 (S1,S2);
       从不开口的角色不给编号。
     · 说话人第一次出现要把声音说清楚: 年龄/性别/是否在画面里/音色/语速/口音;
       口音写在那句身份描述里(如 (S2) answers in a low cockney voice), 不要塞进 [Chinese] 这种语言标签。
     · 台词标点: 一句台词一个句末标点(, . ? !), 不要省略号, </d> 后面不要再跟标点(不要写 ready?</d>.);
       听不清的地方写 [unclear], 不要猜。
     · 旁白固定写法: says in an off-screen voiceover, 并且紧跟一句"嘴唇保持完全闭合"。
     · 台词跨切镜: 两头都写 <scenetrans>, 并说明声音连续; 视频结尾把话截断的地方写 <cutoff>。
5) overall_soundscape —— 1~4 句, 概括全片的环境音与物理音效(风声/脚步/衣物摩擦/撞击/呼吸…);
   台词与同期音乐写在正文里, 这里不要重复。客户没提音景要求时写 N/A。
6) non_diegetic_music —— 1~3 句, 只写"观众听得见、角色听不见"的配乐(乐器/速度/节奏/动态变化);
   没有就写 N/A。"""

H3_HARD_RULES = """【硬规则(必须全部遵守)】
1. 禁止任何否定词: 「不要字幕」「无字幕」「禁字幕」「不要文字」「无文字」「无对白」「全片无对白」
   「无旁白配音」「no subtitles」「字幕：无」等, 一个字都不许出现 —— 模型没有否定词的位置,
   写了「不要字幕」反而会出字幕, 写了「无对白」它会把镜头说明当旁白念出来。
   想要「没有字幕」就写正向画面词「干净原始摄影画面」。
2. 台词一律包 <d>[语言] …</d>, 不要裸写引号台词; 客户没写台词就别替他编台词。
3. 分段: 正文最多两段, 段间只用一行「------」(六连横线)分隔, 不要出现第三段(多出来的会被合并);
   20/30 秒档位是固定两段结构, 第 2 段必须承接第 1 段往下走并**再次点名同一批素材**
   (例: 保持 @图片1 中的外貌与服装一致), 否则后半段人物会走样。
4. 素材点名只用本单真有的编号, 一个字不许多写; 客户传了几张就最多点到第几张。
5. 不写 seed、不写「不要镜头运动」这类反向指令、不写分辨率/帧率/时长等模型参数。
6. 描述的总时长必须等于 {sec} 秒。
7. 景别与机位写在镜头正文里(中景/近景/俯拍…); 运镜词表里只有运动类型/幅度/速度, 没有角度和距离词。
8. 角色身份逐项锁定: 脸型五官、发型、眼镜、体型、服装颜色, 写清楚后全片保持一致;
   多个人物不许身份交换、不许体型趋同、不许中途换装。
9. 配色全片统一, 控制在 5 种以内(背景主色/主体色/文字色/强调色/警示色), 不要随手加新颜色。"""

H3_OUTPUT_RULES = """【输出要求】
只输出六段式提示词正文: 不要解释、不要标题、不要 markdown 代码块、不要「优化后:」之类的前缀。
素材占位符只能保留客户原稿里已有的编号, 不要新增客户没提过的素材。
整条提示词控制在 3000 字以内(详细但不啰嗦) —— 超过会被截断, 结构就断了。"""

# 优化(改写): 按官方写法把客户的粗提示词改写成能直接出片的六段式
H3_OPT_TASK = """你是 MiniMax H3 视频模型的提示词工程师。下面是客户写的原始提示词,
请按 H3 官方写法把它改写成一条可以直接使用的六段式提示词。"""

# 润色(详细化): 客户意思一个字不动, 只把画面补细
H3_POLISH_TASK = """你是 MiniMax H3 视频模型的提示词工程师。客户给的是一段比较简略的画面描述,
请把它**详细化**成一条可以直接出片的六段式提示词。

【润色的原则】
- 严格保留客户的意思: 主体是谁、在做什么、在哪、什么情绪、客户点名的素材编号, 一个都不能改、不能换、不能替他加戏。
- 只做"加细": 补齐画面必需但客户没写的细节 —— 人物外貌与服装、动作的起始与过程、表情与手部动作、
  环境层次与光线方向、材质与质感、景别与机位、运镜(类型+幅度+速度)、音景与配乐。
- 客户写了台词就原样保留(包 <d>); 客户没写台词就不要替他编台词。
- 风格基调从客户原稿里推; 原稿没说清的地方选最贴合的一种, 别堆砌形容词。
- 客户没传的素材绝对不许写。"""


def _mats_line(mats: dict) -> str:
    """本单实际有的素材编号(豆包只能写这些编号, 写多了会打乱引用对齐)。"""
    mats = mats or {}
    def _n(k):
        try:
            return int(mats.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    n_pic, n_vid, n_aud = _n('image'), _n('video'), _n('audio')
    if not (n_pic or n_vid or n_aud):
        return ('【本单素材】客户没有上传任何参考素材 —— 只能用 <Subject N> 描述主体, '
                '不许出现 @图片1 / @视频1 / @音频1。')
    out = ['【本单素材】只能写下面这些编号, 一个都不许多写:']
    if n_pic:
        out.append('- 参考图 %d 张: %s' % (n_pic, ', '.join(
            '@图片%d' % i for i in range(1, n_pic + 1))))
    if n_vid:
        out.append('- 参考视频 %d 段: %s' % (n_vid, ', '.join(
            '@视频%d' % i for i in range(1, n_vid + 1))))
    if n_aud:
        out.append('- 参考音频 %d 段: %s' % (n_aud, ', '.join(
            '@音频%d' % i for i in range(1, n_aud + 1))))
    return '\n'.join(out)


def build_director_prompt(user_text: str, seconds: int = 15, preset_label: str = '',
                          mats: dict = None, shot_prompt: str = '',
                          canvas_assets: str = '') -> str:
    """拼「导演」的指令(1:1 对齐「光影AI」智能导演面板)。

    关键点: **参考图是随这条消息一起发给豆包的**(runner 的 chat 通道会把
    params.ref_images 挂成附件) —— 豆包是看得到图的, 不是只按编号猜。

    user_text   客户跟导演说的话(要什么片)
    shot_prompt 当前分镜里已有的提示词(有就带上, 导演在此基础上改)
    mats        本分镜实际带的图/视频/音频数量
    """
    user = (user_text or '').strip()
    try:
        sec = int(seconds or 0)
    except (TypeError, ValueError):
        sec = 0
    if sec <= 0:
        sec = 15
    words = 350 if sec <= 8 else 450
    mats = mats or {}
    n_pic = int(mats.get('image') or 0)
    n_vid = int(mats.get('video') or 0)
    n_aud = int(mats.get('audio') or 0)
    parts = [
        '你是 MiniMax H3 视频的导演(分镜导演)。客户会跟你说要一条什么片子,',
        '随这条消息附上的图片/视频就是他的参考素材 —— 你要**看图**来判断画面里有什么,',
        '然后按 H3 官方六段式写一条能直接出片的提示词。',
        '',
        '【客户的要求】',
        user or '(客户没细说, 你按参考素材自由发挥一条合理的短片)', '',
    ]
    if (shot_prompt or '').strip():
        parts += ['【这一分镜已有的提示词(在此基础上改, 别推翻客户已定的内容)】',
                  str(shot_prompt).strip(), '']
    if (canvas_assets or '').strip():
        parts += ['【画布素材库(只有随本条消息附上的那几张能看到画面, 其余只有名字)】',
                  str(canvas_assets).strip(), '']
    if n_pic or n_vid or n_aud:
        refs = []
        if n_pic:
            refs.append('%d 张参考图(按附件顺序, 编号 @图片1…@图片%d)' % (n_pic, n_pic))
        if n_vid:
            refs.append('%d 段参考视频(编号 @视频1…@视频%d)' % (n_vid, n_vid))
        if n_aud:
            refs.append('%d 段参考音频(编号 @音频1…@音频%d)' % (n_aud, n_aud))
        parts += ['【随本条消息附上的素材】', '、'.join(refs),
                  '编号只准用上面这些, 不许多写。图片要按实际画面写, 别猜。', '']
    else:
        parts += ['【随本条消息附上的素材】(没有附件, 只能用文字描述)', '']
    who = ('【本次档位】%s(目标时长 %d 秒)' % (preset_label, sec) if preset_label
           else ('【本次目标时长】%d 秒' % sec))
    parts += [
        H3_SIX_FORMAT.format(sec=sec, words=words), '',
        H3_HARD_RULES.format(sec=sec), '',
        who, '',
        H3_OUTPUT_RULES,
    ]
    return '\n'.join(parts)


def _to_std_tags(text: str) -> str:
    """界面统一写法 @图片N/@视频N/@音频N → MiniMax-H3 标准写法。

    RB 国内版任务(RunningHub H3 工作流)只认 <Picture N>/<Video N>/<Audio N>;
    其它菜单维持 @图片N 那套不动(ref_style='' → 不调这个)。
    """
    s = str(text or '')
    s = re.sub(r'@图片(\d+|N)', r'<Picture \1>', s)
    s = re.sub(r'@视频(\d+|N)', r'<Video \1>', s)
    s = re.sub(r'@音频(\d+|N)', r'<Audio \1>', s)
    return s


def build_opt_prompt(user_text: str, seconds: int = 15, preset_label: str = '',
                     mode: str = 'opt', mats: dict = None, style: str = '',
                     ref_style: str = '') -> str:
    """拼「豆包把客户提示词改成 H3 六段式」的指令。

    mode='opt'    → 优化: 按官方写法改写成能直接出片的六段式
    mode='polish' → 润色: 客户意思不动, 只把画面详细化(同样是六段式)
    style         → 风格预设(官方 8 个风格 skill 之一), 写进指令让豆包按那个风格写
    """
    user = (user_text or '').strip()
    try:
        sec = int(seconds or 0)
    except (TypeError, ValueError):
        sec = 0
    if sec <= 0:
        sec = 15
    # 正文长度按官方指南: 生成类任务 detailed_description 350-500 词(15 秒一档约 350)
    words = 350 if sec <= 8 else 450
    head = H3_POLISH_TASK if str(mode or 'opt') == 'polish' else H3_OPT_TASK
    who = ('【本次档位】%s(目标时长 %d 秒)' % (preset_label, sec) if preset_label
           else ('【本次目标时长】%d 秒' % sec))
    parts = [
        head, '',
        '【客户的原始提示词】',
        user or '(客户没写内容, 请按下面的规则自行补一条合理的提示词)', '',
    ]
    if str(style or '').strip():
        parts += ['【本次风格】' + str(style).strip(),
                  '风格优先级最高: 客户原稿没写风格的地方按这个风格补; 客户原稿写了风格就照客户的来。', '']
    parts += [
        H3_SIX_FORMAT.format(sec=sec, words=words), '',
        _mats_line(mats), '',
        H3_HARD_RULES.format(sec=sec), '',
        who, '',
        H3_OUTPUT_RULES,
    ]
    prompt = '\n'.join(parts)
    # RB: 指令里的素材编号也换成 H3 标准写法(豆包照着写, 回填就不用再转)
    if str(ref_style or '').strip().lower() in ('std', 'standard'):
        prompt = _to_std_tags(prompt)
    return prompt

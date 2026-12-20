# -*- coding: utf-8 -*-
"""灵境创作(ai.ljvideo.cn)视频模型族通用执行器(2026-12-20)。

云端Seedance 2.5 / 2.6 / HappyWan / PixVerse V7 四个模型同平台同协议(同中转 ljapi.php、
同密钥、同一请求体 model/variant/prompt/aspect_ratio/duration/media), 差异只有:
  - 服务端接口(每个模型一套 submit/query)
  - 可用的比例/时长档位与默认时长
  - 参考素材上限(图/视频/音频条数)
  - 断点续查键前缀
所以这里只写一份执行逻辑, 每个模型用 CONFIGS 里的一条配置描述,
薄模块 ai_h3s26.py / ai_happywan.py / ai_pixverse.py 只需:
    from . import ai_ljvideo as _lj
    CFG = _lj.CONFIGS['h3s26']

链路: 可选参考图/视频/音频 → ai/h3_ref_upload 落盘临时文件名(24 小时有效)
     → ai/<model>_submit{prompt, ratio, duration, ref_files...} 拿 task_id
     → 客户端轮询 ai/<model>_query → 终态拿视频 URL → 下载落用户本机 downloads/。

断点续查/限流重试/轮询节奏均与 ai_h3 同口径, 见其模块注释。
"""

import json
import time

from . import ai_h3 as _h3
from .. import paths

# 上传/下载复用 H3 助手(同一临时目录/魔数嗅探/分块下载)
upload_ref_file = _h3.upload_ref_file
sniff_fmt = _h3.sniff_fmt
set_log = _h3.set_log

# 轮询节奏与 H3 同口径
POLL_MAX_WAIT_S = _h3.POLL_MAX_WAIT_S

# ── 模型族配置(与服务端 t15_ai_lj_cfg / 前端 LJ_ENG 表同口径) ──
CONFIGS = {
    # 云端Seedance 2.5: 特惠版 seedance-2.5-flash(十万流量包), 按秒计费, 4~15 秒
    'h3s25': {
        'key': 'h3s25',
        'label': '云端Seedance 2.5',
        'type': 'ai_h3s25',
        'submit': 'ai/h3s25_submit',
        'query': 'ai/h3s25_query',
        'biz': 'sd25',
        'ck': '_h3s25',
        'ratios': ('16:9', '9:16', '1:1'),
        'durations': tuple(range(4, 16)),
        'def_duration': 15,
        'max_img': 10,
        'max_vid': 5,
        'max_aud': 5,
    },
    # 云端Seedance 2.6: 特惠版 Seedance 2.6 Flash 满血按秒, 4~30 秒
    'h3s26': {
        'key': 'h3s26',
        'label': '云端Seedance 2.6',
        'type': 'ai_h3s26',
        'submit': 'ai/h3s26_submit',
        'query': 'ai/h3s26_query',
        'biz': 'sd26',
        'ck': '_h3s26',
        'ratios': ('16:9', '9:16', '1:1'),
        'durations': tuple(range(4, 31)),
        'def_duration': 15,
        'max_img': 10,
        'max_vid': 5,
        'max_aud': 5,
    },
    # 云端HappyWan: 特惠版HappyWan(额度多), 5~45 秒, 参考素材上限最宽
    'happywan': {
        'key': 'happywan',
        'label': '云端HappyWan',
        'type': 'ai_happywan',
        'submit': 'ai/happywan_submit',
        'query': 'ai/happywan_query',
        'biz': 'hw',
        'ck': '_happywan',
        'ratios': ('16:9', '9:16', '1:1'),
        'durations': tuple(range(5, 46)),
        'def_duration': 15,
        'max_img': 50,
        'max_vid': 10,
        'max_aud': 10,
    },
    # 云端PixVerse V7: 特惠版PixVerse V7, 10~60 秒, 上游不收参考视频(max_vid=0)
    'pixverse': {
        'key': 'pixverse',
        'label': '云端PixVerse V7',
        'type': 'ai_pixverse',
        'submit': 'ai/pixverse_submit',
        'query': 'ai/pixverse_query',
        'biz': 'pv',
        'ck': '_pixverse',
        'ratios': ('16:9', '9:16', '1:1'),
        'durations': tuple(range(10, 61)),
        'def_duration': 15,
        'max_img': 30,
        'max_vid': 0,
        'max_aud': 5,
    },
}


def run(task: dict, api, on_progress, save_params=None, cfg: dict = None) -> dict:
    """队列 executor 入口(与 ai_h3.run 同签名约定): 成功返回 result dict, 失败抛异常。

    task.params: {ratio, duration, ref_images/ref_videos/ref_audios: [本地素材路径...],
                  dest_dir: 可选保存目录,
                  <ck>_task_id/<ck>_log_id: 断点续查键(自动写入)}。
    """
    cfg = cfg or CONFIGS['h3s25']
    label = cfg['label']
    type_ = cfg['type']
    ck = cfg['ck']
    ratios = cfg['ratios']
    durations = cfg['durations']
    def_duration = cfg['def_duration']
    max_img = cfg['max_img']
    max_vid = cfg['max_vid']
    max_aud = cfg['max_aud']

    if api is None:
        raise RuntimeError('%s 通道未初始化(请重启客户端)' % label)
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
    if ratio not in ratios:
        ratio = '16:9'
    try:
        duration = int(params.get('duration') or def_duration)
    except (TypeError, ValueError):
        duration = def_duration
    if duration not in durations:
        duration = def_duration
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or [])
                 if str(p or '').strip()][:max_img]
    ref_video_paths = [str(p).strip() for p in (params.get('ref_videos') or [])
                       if str(p or '').strip()][:max_vid]
    ref_audio_paths = [str(p).strip() for p in (params.get('ref_audios') or [])
                       if str(p or '').strip()][:max_aud]

    _h3.log_fn('任务 #%s 开始: type=%s ratio=%s duration=%ds prompt=%d字 参考图=%d张 视频=%d段 音频=%d段'
               % (task['id'], task.get('type') or type_, ratio, duration,
                  len(prompt), len(ref_paths), len(ref_video_paths), len(ref_audio_paths)))

    # 断点续查: params 里已有上游 task_id → 跳过上传/提交直接续查(不重复扣费)
    task_id = str(params.get(ck + '_task_id') or '').strip()
    log_id = 0
    if task_id:
        try:
            log_id = int(params.get(ck + '_log_id') or 0)
        except (TypeError, ValueError):
            log_id = 0
        _h3.log_fn('任务 #%s 断点续查(重启/重试恢复): task_id=%s log_id=%s'
                   % (task['id'], task_id, log_id or '-'))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        # 任务追踪号: 本地任务 id → 服务端把素材推送与建单提交串成"一次任务"
        # (总后台「云端提交日志」按它聚合, 一行 = 一次任务, 展开看素材明细)
        trace_id = 't%s' % int(task.get('id') or 0)
        # 1. 参考素材 → 服务端临时文件名(24 小时有效; 无素材走纯文生视频)
        ref_files = []
        for i, p in enumerate(ref_paths):
            on_progress('上传参考图 %d/%d…' % (i + 1, len(ref_paths)))
            ref_files.append(upload_ref_file(api, p, 'img', on_progress, cfg['biz'], trace_id))
        ref_video_files = []
        for i, p in enumerate(ref_video_paths):
            on_progress('上传参考视频 %d/%d…' % (i + 1, len(ref_video_paths)))
            ref_video_files.append(upload_ref_file(api, p, 'video', on_progress, cfg['biz'], trace_id))
        ref_audio_files = []
        for i, p in enumerate(ref_audio_paths):
            on_progress('上传参考音频 %d/%d…' % (i + 1, len(ref_audio_paths)))
            ref_audio_files.append(upload_ref_file(api, p, 'audio', on_progress, cfg['biz'], trace_id))

        # 2. 提交创建(撞服务端限流自动等待重试, 不判失败 —— 同 H3 口径)
        on_progress('提交 %s 任务…' % label)
        ret = None
        for attempt in range(1, _h3.RATE_RETRY_MAX + 1):
            try:
                ret = api.request(cfg['submit'],
                                  {'prompt': prompt, 'ratio': ratio, 'duration': duration,
                                   'ref_files': ref_files, 'ref_video_files': ref_video_files,
                                   'ref_audio_files': ref_audio_files, 'trace_id': trace_id},
                                  auth=True, timeout=_h3.SUBMIT_TIMEOUT_S)
                break
            except Exception as e:  # noqa: BLE001 仅限流类瞬态错误重试, 其余原样抛
                msg = str(e)
                hourly = '已达上限' in msg
                if not hourly and '提交过于频繁' not in msg:
                    raise RuntimeError('%s 提交失败: %s' % (label, e))
                if attempt >= _h3.RATE_RETRY_MAX:
                    raise RuntimeError('%s 提交受限(自动重试 %d 次仍失败): %s'
                                       % (label, _h3.RATE_RETRY_MAX, msg))
                wait = _h3.RATE_LIMIT_HOURLY_WAIT_S if hourly else _h3.RATE_LIMIT_WAIT_S
                _h3.log_fn('任务 #%s 撞提交限流(第 %d/%d 次), %ds 后重试: %s'
                           % (task['id'], attempt, _h3.RATE_RETRY_MAX, wait, msg))
                on_progress('%s, %d 秒后自动重试(%d/%d)…'
                            % ('本小时次数已满, 排队等待' if hourly else '提交间隔过快',
                               wait, attempt, _h3.RATE_RETRY_MAX))
                time.sleep(wait)
        if ret is None:   # 循环耗尽仍未拿到响应(理论不可达, 防御兜底)
            raise RuntimeError('%s 提交失败: 未获得服务器响应' % label)
        task_id = str((ret or {}).get('task_id') or '')
        log_id = int((ret or {}).get('log_id') or 0)
        if not task_id:
            raise RuntimeError('%s 提交失败: 服务器未返回任务ID' % label)
        _h3.log_fn('任务 #%s 已提交: task_id=%s log_id=%s (上游生成约 5~15 分钟, %d 秒成片)'
                   % (task['id'], task_id, log_id or '-', duration))
        if save_params:
            try:
                save_params(task['id'], {ck + '_task_id': task_id, ck + '_log_id': log_id})
            except Exception as e:  # noqa: BLE001
                _h3.log_fn('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (task['id'], e))

    # 3. 轮询终态(网络抖动不毙单, 只认上游明确失败/超上限)
    t0 = time.time()
    beat = 0
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('%s 任务超时(>%d 分钟仍未出片, 可稍后在后台日志查看)'
                               % (label, POLL_MAX_WAIT_S // 60))
        wait = _h3.POLL_INTERVAL_S if beat < _h3.POLL_FAST_BEATS else _h3.POLL_INTERVAL_LATE_S
        time.sleep(wait)
        beat += 1
        mins = int((time.time() - t0) // 60)
        on_progress('生成中… 已等待 %d 分钟(task %s)' % (mins, task_id[:12]))
        try:
            ret = api.request(cfg['query'],
                              {'task_id': task_id, 'log_id': log_id},
                              auth=True, timeout=_h3.SUBMIT_TIMEOUT_S)
        except Exception as e:
            _h3.log_fn('任务 #%s 第 %d 拍查询抖动(继续轮): %s' % (task['id'], beat, e))
            continue
        finished = bool((ret or {}).get('finished'))
        if not finished:
            continue
        if (ret or {}).get('ok') and str((ret or {}).get('url') or ''):
            url = str(ret['url'])
            _h3.log_fn('任务 #%s 出片成功(task_id=%s 耗时=%.1fs): %s'
                       % (task['id'], task_id, time.time() - t0, url[:120]))
            break
        raise RuntimeError('%s 任务失败: %s'
                           % (label, (ret or {}).get('error') or '上游未返回成片链接'))

    # 4. 下载到用户本机(服务器不留产物)
    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    local = _h3.download_result(url, dest_dir, on_progress)
    return {'ok': True, 'type': type_, 'files': [local], 'files_wm': [],
            'videos': [url], 'ratio': ratio, 'duration': duration, 'log_id': log_id,
            'lastText': '%s · %s · %d秒' % (label, ratio, duration)}

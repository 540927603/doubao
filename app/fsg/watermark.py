# -*- coding: utf-8 -*-
"""fsg 水印组件 —— 1:1 复刻 1.2.6 的 watermarkcomponent 包。

对应二进制:
  doubao-video/internal/watermarkcomponent/{component,original}
  main.task_original_watermark_windows.go / task_local_watermark_windows.go /
       task_watermark_cache_windows.go / task_watermark_identity_windows.go /
       task_watermark_state.go / story_full_watermark_windows.go

1:1 事实:
  · 组件: watermark-repair.exe(MI-GAN, 随客户端分发在 watermark/ 目录)
  · 官方无水印原片端点: GET /creativity/resource/get_without_watermark
  · 中转去水印: 自己上传 → 调服务端 → 取回成品
  · 产物命名: _本地去水印_[0-9]+(?:-[0-9]{6})?$  /  _官方无水印原片_...
  · 校验文案:
      去水印结果的尺寸或时长不一致
      去水印服务返回的视频与原文件完全相同，未替换原视频
      去水印视频已保存，原视频保留
      无法启动本地去水印组件: %w
      本故事已有阶段任务正在运行，请完成或停止后再去水印
      中转去水印失败: %v
      parse response failed: %w
"""
import json
import os
import re
import shutil
import subprocess
import time

from . import log as LOG

from . import consts as C
from . import db

RE_LOCAL_NOWM = re.compile(r'_(?:本地去水印|官方无水印原片)_[0-9]+(?:-[0-9]{6})?$')
RE_CANVAS_NOWM = re.compile(
    r'^([0-9]+)_豆包画布_(成片|原片|作品库原片|720p|1080p|2K|4K)(?:_官方无水印)?$')


class WatermarkError(Exception):
    pass


def _ffmpeg() -> str:
    try:
        from . import postprocess as PP
        return PP.find_ffmpeg()
    except Exception:
        return ''


def helper_path() -> str:
    """本地去水印组件路径(watermark/watermark-repair.exe)。"""
    from . import paths
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for d in (os.path.join(root, 'watermark'),
              paths.data_dir('watermark')):
        p = os.path.join(d, 'watermark-repair.exe')
        if os.path.isfile(p):
            return p
        p2 = os.path.join(d, 'watermark-repair')
        if os.path.isfile(p2):
            return p2
    return ''


def task_folder(task_id: int) -> str:
    """watermarkTaskFolder —— 任务的水印工作目录。"""
    from . import paths
    d = os.path.join(paths.data_dir('watermark'), str(task_id))
    os.makedirs(d, exist_ok=True)
    return d


def is_result_file(name: str) -> bool:
    """isWatermarkResultFile —— 判断是否去水印产物。"""
    n = os.path.basename(name or '')
    return bool(RE_LOCAL_NOWM.search(n) or RE_CANVAS_NOWM.search(n))


def fingerprint(path: str) -> str:
    """watermarkIdentity —— 文件指纹(用于缓存/去重)。"""
    import hashlib
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for c in iter(lambda: f.read(1 << 20), b''):
                h.update(c)
        return h.hexdigest()
    except Exception:
        return ''


def cached_verified_watermark(task_id: int, source_path: str) -> dict:
    """cachedVerifiedWatermark —— 命中缓存则直接复用。"""
    fp = fingerprint(source_path)
    if not fp:
        return {'hit': False}
    row = db.q1('SELECT * FROM fsg_task_actions WHERE task_id=? AND action_key=?',
                (task_id, 'watermark:' + fp))
    if not row:
        return {'hit': False, 'fingerprint': fp}
    return {'hit': True, 'fingerprint': fp, 'state': row['state']}


def capture_watermark_event(task_id: int, kind: str, detail: str = '') -> dict:
    """captureWatermarkEvent —— 记一条水印事件(供 UI 展示进度)。"""
    db.ex('INSERT INTO fsg_task_logs(task_id,level,message,created_at) VALUES(?,?,?,?)',
          (task_id, 'info', '[watermark] %s %s' % (kind, detail), int(time.time())))
    return {'captured': True}


def local_repair_fallback(source_path: str, out_path: str = '') -> str:
    """没有 1.2.6 同款 watermark-repair.exe 时,回落现有 engine/wm_repair.py
    (纯 Python delogo 公式 + ffmpeg, 不依赖外部 exe)。"""
    out = out_path or re.sub(r'\.mp4$', '_本地去水印_%d.mp4' % int(time.time()), source_path)
    try:
        from ..engine import wm_repair
    except Exception as e:
        raise WatermarkError('无法启动本地去水印组件: %s' % e)
    try:
        wm_repair.repair(source_path, out)
    except Exception as e:
        raise WatermarkError('本地去水印失败: %s' % e)
    return out


def local_repair(source_path: str, out_path: str = '', timeout: int = 1800,
                 platform: str = 'doubao', cancel_file: str = '',
                 on_progress=None) -> str:
    """调本地 watermark-repair.exe 去水印。

    1.2.6 的 local_watermark.py 行为(反编译自 pyc):
      · OpenCV matchTemplate 多尺度匹配模板(template.png / template-dola.png / template-top.png)
      · 命中角落 → 生成 ffmpeg delogo 滤镜 → 重编码(原视频不动)
      · 用 -progress 管道回传进度; --cancel-file 用于外部取消
    """
    """localWatermarkHelper —— 调本地 watermark-repair.exe 去水印。"""
    exe = helper_path()
    if not exe:
        # 没打包 1.2.6 同款 exe → 回落现有引擎(功能不减,算法不同)
        LOG.warn('wm', '未找到 watermark-repair.exe, 回落 engine/wm_repair')
        return local_repair_fallback(source_path, out_path)
    out = out_path or re.sub(r'\.mp4$', '_本地去水印_%d.mp4' % int(time.time()), source_path)
    # 1:1 参数集(从 watermark-repair.exe 的 local_watermark.pyc 反编译得到):
    #   --input / --output / --ffmpeg / --cancel-file / --platform(doubao|dola) / -loglevel
    cmd = [exe, '--input', source_path, '--output', out]
    ff = _ffmpeg()
    if ff:
        cmd += ['--ffmpeg', ff]
    if platform:
        cmd += ['--platform', platform]
    if cancel_file:
        cmd += ['--cancel-file', cancel_file]
    try:
        if on_progress:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for line in p.stdout:
                line = (line or b'').decode('utf-8', 'replace').strip()
                if line:
                    try:
                        on_progress(line)
                    except Exception:
                        pass
            p.wait()
            r = p
        else:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception as e:
        raise WatermarkError('无法启动本地去水印组件: %s' % e)
    if r.returncode != 0 or not os.path.isfile(out):
        raise WatermarkError('本地去水印失败: %s'
                             % r.stderr.decode('utf-8', 'replace')[-200:])
    return out


def media_info(path: str) -> dict:
    """取尺寸/时长(用于去水印前后比对)。"""
    from . import postprocess as PP
    try:
        return PP.probe(path)
    except Exception:
        return {'duration': 0.0, 'width': 0, 'height': 0}


def validate_result(source_path: str, result_path: str) -> dict:
    """validateLocalWatermarkVideo —— 尺寸/时长必须一致, 且不能与原文件完全相同。"""
    a = media_info(source_path)
    b = media_info(result_path)
    if a.get('width') and b.get('width') and \
            (a['width'], a['height']) != (b['width'], b['height']):
        raise WatermarkError('去水印结果的尺寸或时长不一致')
    if a.get('duration') and b.get('duration') and \
            abs(a['duration'] - b['duration']) > 1.0:
        raise WatermarkError('去水印结果的尺寸或时长不一致')
    if fingerprint(source_path) == fingerprint(result_path):
        raise WatermarkError('去水印服务返回的视频与原文件完全相同，未替换原视频')
    return {'ok': True, 'duration': b.get('duration'), 'width': b.get('width'),
            'height': b.get('height')}


def publish(source_path: str, result_path: str, replace_original: bool = False) -> dict:
    """publishLocalWatermarkVideo / publishFullWatermarkVideo —— 发布产物。"""
    validate_result(source_path, result_path)
    if replace_original:
        shutil.copyfile(result_path, source_path)
        return {'published': True, 'path': source_path, 'replaced': True}
    dst = re.sub(r'\.mp4$', '_官方无水印原片_%d.mp4' % int(time.time()), source_path)
    shutil.copyfile(result_path, dst)
    return {'published': True, 'path': dst, 'replaced': False}


def remove_full_watermark(task_id: int) -> dict:
    """removeFullVideoWatermark —— 撤掉已发布的去水印产物(回滚)。"""
    from . import paths
    d = os.path.join(paths.data_dir('watermark'), str(task_id))
    n = 0
    if os.path.isdir(d):
        for f in os.listdir(d):
            if is_result_file(f):
                try:
                    os.remove(os.path.join(d, f))
                    n += 1
                except Exception:
                    pass
    db.ex("DELETE FROM fsg_task_actions WHERE task_id=? AND action_key LIKE 'watermark:%'",
          (task_id,))
    return {'removed': n}


def remote_without_watermark(base_url: str, vid: str, cookie_header: str = '',
                             timeout: int = 120) -> dict:
    """官方无水印原片地址(1.2.6: /creativity/resource/get_without_watermark)。"""
    import requests
    url = (base_url or C.ORIGIN).rstrip('/') + '/creativity/resource/get_without_watermark'
    params = {'aid': C.AID, 'vid': vid, 'device_platform': 'web', 'samantha_web': 1,
              'use-olympus-account': 1, 'version_code': C.VERSION_CODE,
              'pkg_type': C.PKG_TYPE}
    h = {'User-Agent': C.UA_CHROME, 'Referer': C.REFERER_CHAT}
    if cookie_header:
        h['Cookie'] = cookie_header
    try:
        r = requests.get(url, params=params, headers=h, timeout=timeout)
    except Exception as e:
        raise WatermarkError('中转去水印失败: %s' % e)
    if r.status_code >= 400:
        raise WatermarkError('中转去水印失败: %s' % r.status_code)
    try:
        return r.json()
    except Exception as e:
        raise WatermarkError('parse response failed: %s' % e)

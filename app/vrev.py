# -*- coding: utf-8 -*-
"""视频反推剧本(2026-12-25 第五十批) —— 本地视频 → 压缩 → 上传 → 多模态模型反推剧本

参照软件 AIGC 工作台的「视频反推剧本」, 按本站技术栈落地(不照抄 Electron 实现):
  阶段 preparing → probing → compressing → uploading → 模型调用 → 完成
  限制: 视频 ≤ 50MB, 只支持 mp4/mov/avi/mkv/webm

本模块是内核; 桥层(client-src/app/bridge.py)只做薄封装(vrev_config /
vrev_pick_video / vrev_probe / vrev_run / vrev_cancel / vrev_history / ...)。

复用现有能力(不重造轮子):
  · ffprobe 探测: app/video_merge.py 的 _locate('ffprobe') + probe_one
  · ffmpeg 调用/产物命名/取消检查点: 照 app/local_jobs.py 的写法(独立 .part 产物 + 杀进程树)
  · 上传通道: 复用爆品复刻的 multipart 上传(api/remake/upload)→ 服务端可拉取直链
  · 模型调用: 只经服务端中转(api/vrev/run), EXE 不持有任何 AI 密钥
  · 计费: 服务端按次扣 0.2 算力, 失败自动退款(客户端无计费动作)

硬约束: 本模块不做任何云端/上游 API 直连; 模型调用只发生在服务端。
"""
import os
import subprocess
import threading
import time

from . import paths, video_merge, win_notify


class VrevError(Exception):
    """业务错误(文案直接给用户看)。"""


class _Canceled(Exception):
    """用户取消(内部信号, 不外泄)。"""


class VrevEngine:
    # ── 限制(与服务端同口径) ──
    VIDEO_EXTS = ('.mp4', '.mov', '.avi', '.mkv', '.webm')
    MAX_MB = 50
    MAX_BYTES = 50 * 1024 * 1024
    # ── 压缩契约(参照实现) ──
    CLIP_SECONDS = 12            # 只取前 12 秒
    FPS = 15                    # 抽帧 15fps
    MAX_OUT_BYTES = 700 * 1024  # 压缩后 ≤ 700KB
    # 长边阶梯 + 视频码率(kbps): 480→400 / 360→300 / 240→220 / 240→140
    LADDER = ((480, 400), (360, 300), (240, 220), (240, 140))
    # 模型调用超时(服务端同步等上游, 与爆品复刻拆解同量级)
    RUN_TIMEOUT = 330

    def __init__(self, api=None, push=None, log=None):
        self._api = api
        self._push = push or (lambda event, payload: None)
        self._log = log or (lambda msg: None)
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._proc = None
        self._job = None
        self._seq = 0

    # ── 配置 / 选片 / 探测 ────────────────────────────────────────────
    def config(self) -> dict:
        """页面初始化: 单价/上限/模型列表/内容块字段名/来源/fps(全部服务端下发)。"""
        data = self._api.request('vrev/config', {})
        return data or {}

    def check_file(self, path: str) -> dict:
        """选片校验: 后缀白名单 + 50MB 上限 → {path,name,size}。"""
        p = str(path or '')
        if not p or not os.path.isfile(p):
            raise VrevError('视频文件不存在')
        ext = os.path.splitext(p)[1].lower()
        if ext not in self.VIDEO_EXTS:
            raise VrevError('只支持 mp4/mov/avi/mkv/webm 视频')
        size = os.path.getsize(p)
        if size > self.MAX_BYTES:
            raise VrevError('视频超过 50MB 上限, 请压缩后再选')
        return {'path': p, 'name': os.path.basename(p), 'size': size}

    def probe(self, path: str) -> dict:
        """ffprobe 探测: duration / width / height / sizeBytes。"""
        p = str(path or '')
        if not p or not os.path.isfile(p):
            raise VrevError('视频文件不存在')
        ffprobe = video_merge._locate('ffprobe')
        if not ffprobe:
            raise VrevError('客户端未内置 ffmpeg 组件, 请更新客户端后重试')
        try:
            info = video_merge.probe_one(ffprobe, p)
        except Exception as e:
            raise VrevError('视频识别失败: %s' % e)
        return {
            'duration': round(float(info.get('dur') or 0), 2),
            'width': int(info.get('w') or 0),
            'height': int(info.get('h') or 0),
            'sizeBytes': int(info.get('size') or 0),
            'hasAudio': bool(info.get('has_audio')),
        }

    # ── 作业: 起跑 / 取消 / 状态 ─────────────────────────────────────
    def start(self, path: str, model: str = '') -> dict:
        """起后台线程跑完整条链路; 进度经 vrev_event 推 UI(页面内联, 不锁客户端)。"""
        with self._lock:
            if self._job and self._job.get('status') == 'running':
                raise VrevError('已有任务在跑, 先取消再发起')
            self._seq += 1
            self._cancel.clear()
            self._job = {'id': self._seq, 'status': 'running', 'stage': 'preparing',
                         'pct': 0, 'msg': '准备中…', 'file': os.path.basename(path),
                         'model': model or ''}
        job = self._job
        th = threading.Thread(target=self._worker, args=(str(path or ''), str(model or '')),
                              name='t15-vrev-%d' % self._seq, daemon=True)
        th.start()
        return dict(job)

    def cancel(self) -> dict:
        """取消: 置取消标记 + 杀掉正在跑的 ffmpeg 进程树。"""
        self._cancel.set()
        with self._lock:
            proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001 进程可能已退出
                pass
        return {'ok': True, 'canceled': True}

    def status(self) -> dict:
        with self._lock:
            return dict(self._job or {})

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise _Canceled()

    def _emit(self, stage: str, pct: int, msg: str, **extra) -> None:
        payload = {'stage': stage, 'pct': int(pct), 'msg': msg, 'status': 'running'}
        payload.update(extra)
        with self._lock:
            if self._job:
                self._job.update(payload)
        try:
            self._push('vrev_event', payload)
        except Exception as e:  # noqa: BLE001 推送失败绝不中断作业
            self._log('视频反推进度推送失败(忽略): %s' % e)

    def _finish(self, payload: dict) -> None:
        with self._lock:
            if self._job:
                self._job.update(payload)
        try:
            self._push('vrev_event', payload)
        except Exception as e:  # noqa: BLE001
            self._log('视频反推完成推送失败(忽略): %s' % e)

    # ── 后台线程: 完整链路 ───────────────────────────────────────────
    def _worker(self, path: str, model: str) -> None:
        out = ''
        try:
            self._check_cancel()
            self._emit('preparing', 2, '准备中…')
            self._emit('probing', 8, '识别视频信息…')
            meta = self.probe(path)
            self._check_cancel()
            self._emit('compressing', 14,
                       '压缩视频(长边 480 / 15fps / 前 %d 秒)…' % self.CLIP_SECONDS)
            out = self._compress(path, lambda pct, msg: self._emit(
                'compressing', 14 + int(pct * 0.46), msg))
            self._check_cancel()
            self._emit('uploading', 66, '上传视频…')
            up = self._api.remake_upload(out)
            file_key = str((up or {}).get('file') or '')
            if not file_key:
                raise VrevError('视频上传失败, 请重试')
            self._check_cancel()
            self._emit('model', 78, 'AI 反推剧本中…')
            data = self._api.request('vrev/run', {
                'video_file': file_key,
                'model': model or '',
                'fps': self.FPS,
                'file_name': os.path.basename(path),
            }, timeout=self.RUN_TIMEOUT)
            text = str((data or {}).get('text') or '')
            if not text.strip():
                raise VrevError('AI 未产出剧本, 请重试')
            self._finish({'stage': 'done', 'status': 'done', 'pct': 100,
                          'msg': '反推完成', 'text': text,
                          'id': (data or {}).get('id') or 0,
                          'model': (data or {}).get('model') or model or ''})
            self._log('视频反推完成: %s' % os.path.basename(path))
            try:
                win_notify.toast_async('视频反推剧本完成',
                                       '%s 的剧本已反推出来' % os.path.basename(path),
                                       log=self._log)
            except Exception:  # noqa: BLE001 桌面通知失败不阻断
                pass
        except _Canceled:
            self._finish({'stage': 'canceled', 'status': 'canceled', 'msg': '已取消'})
        except Exception as e:  # noqa: BLE001
            msg = str(e) or '反推失败'
            self._log('视频反推失败: %s' % msg)
            self._finish({'stage': 'failed', 'status': 'failed', 'msg': msg})
        finally:
            if out:
                try:
                    os.remove(out)
                except OSError:
                    pass

    # ── 本地压缩(长边阶梯 + 码率阶梯, 产物 ≤700KB) ──────────────────
    def _compress(self, src: str, on_pct) -> str:
        ffmpeg = video_merge._locate('ffmpeg')
        if not ffmpeg:
            raise VrevError('客户端未内置 ffmpeg 组件, 请更新客户端后重试')
        work = paths.data_dir('tmp_vrev')
        try:
            os.makedirs(work, exist_ok=True)
        except OSError as e:
            raise VrevError('无法创建临时目录: %s' % e)
        base = 'vrev_%d_%d' % (int(time.time()), os.getpid())
        for scale, vbr in self.LADDER:
            self._check_cancel()
            out = os.path.join(work, '%s_%d.mp4' % (base, scale))
            tmp = out + '.part'
            ok = self._encode(ffmpeg, src, tmp, scale, vbr, on_pct)
            if not ok:
                continue
            try:
                size = os.path.getsize(tmp)
            except OSError:
                continue
            if size <= self.MAX_OUT_BYTES:
                try:
                    os.replace(tmp, out)
                except OSError as e:
                    raise VrevError('压缩产物落位失败: %s' % e)
                self._log('视频反推压缩完成: 长边%d 码率%dk 大小%.0fKB'
                          % (scale, vbr, size / 1024.0))
                return out
            # 还是太大 → 降一档重压
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise VrevError('视频压缩后仍超过 700KB, 请换一条视频重试')

    def _encode(self, ffmpeg: str, src: str, out: str, scale: int, vbr: int, on_pct) -> bool:
        vf = ('fps=%d,scale=%d:%d:force_original_aspect_ratio=decrease,'
              'scale=trunc(iw/2)*2:trunc(ih/2)*2'
              % (self.FPS, scale, scale))
        args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin', '-nostats',
                '-progress', 'pipe:1',
                '-t', str(self.CLIP_SECONDS), '-i', src,
                '-vf', vf,
                '-c:v', 'libx264', '-preset', 'veryfast',
                '-b:v', '%dk' % vbr, '-maxrate', '%dk' % int(vbr * 1.25),
                '-bufsize', '%dk' % int(vbr * 2.5), '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', '-b:a', '48k', '-ac', '1',
                '-movflags', '+faststart',
                '-f', 'mp4', out]
        try:
            proc = video_merge._popens(args, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
        except OSError as e:
            raise VrevError('无法启动 ffmpeg: %s' % e)
        with self._lock:
            self._proc = proc
        total = float(self.CLIP_SECONDS)
        try:
            for raw in iter(proc.stdout.readline, b''):
                if self._cancel.is_set():
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                    raise _Canceled()
                line = raw.decode('utf-8', 'ignore').strip()
                if not line.startswith('out_time_us='):
                    continue
                try:
                    us = float(line.split('=', 1)[1])
                except (TypeError, ValueError):
                    continue
                pct = max(0.0, min(100.0, (us / 1000000.0) / total * 100.0))
                on_pct(pct, '压缩中 %d%%…' % int(pct))
            try:
                proc.wait(timeout=180)
            except Exception:  # noqa: BLE001
                pass
        finally:
            with self._lock:
                self._proc = None
        if proc.returncode != 0 or not os.path.isfile(out) or os.path.getsize(out) <= 0:
            try:
                os.remove(out)
            except OSError:
                pass
            return False
        return True

    # ── 历史记录(存服务端: 可改/可删/可清空) ────────────────────────
    def history(self) -> dict:
        data = self._api.request('vrev/history', {})
        return (data or {}).get('items') or []

    def history_update(self, rec_id, text: str) -> dict:
        data = self._api.request('vrev/history_update',
                                  {'id': int(rec_id or 0), 'text': str(text or '')})
        return data or {}

    def history_remove(self, rec_id) -> dict:
        data = self._api.request('vrev/history_remove', {'id': int(rec_id or 0)})
        return data or {}

    def history_clear(self) -> dict:
        data = self._api.request('vrev/history_clear', {})
        return data or {}

    # ── 保存到工作台(本地 .md) ───────────────────────────────────────
    def save_script(self, text: str, name: str = '') -> dict:
        body = str(text or '')
        if not body.strip():
            raise VrevError('剧本内容为空, 没有可保存的内容')
        safe = ''.join(ch for ch in os.path.splitext(os.path.basename(str(name or '')))[0]
                       if ch not in '<>:"/\\|?*')[:60] or '视频反推剧本'
        folder = os.path.join(paths.downloads_dir(), '视频反推剧本')
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            raise VrevError('无法创建保存目录: %s' % e)
        stamp = time.strftime('%Y%m%d_%H%M%S')
        out = os.path.join(folder, '%s_剧本_%s.md' % (safe, stamp))
        with open(out, 'w', encoding='utf-8') as f:
            f.write(body)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        back = ''
        try:
            with open(out, 'r', encoding='utf-8') as f:
                back = f.read()
        except OSError:
            pass
        if back != body:
            raise VrevError('保存后回读校验失败, 请重试')
        self._log('视频反推剧本已保存: %s' % out)
        return {'path': out}

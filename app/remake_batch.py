# -*- coding: utf-8 -*-
"""批量爆品复刻编排(2026-11-16, 2026-11-19 多平台化): 抖音/快手/小红书口令
批量解析 → 批量跑「下载→上传→拆解→本地截帧→重绘→写历史」全链流水线。

设计:
- EXE 侧全自动编排, 服务端 remake 六端点零改动 —— 逐条复用与单条精修
  完全相同的调用(上传 b64 兜底/Qwen 拆解/frame_save/frame_extract/重绘/结单),
  成功记录直接写进单条流程的本地 history.json, 「使用」弹窗无缝复用。
- 解析走 sv_parse 三平台聚合层(bridge 已换), 下载按平台请求头
  (sv_parse.download = douyin_parse.download_video + 平台 UA/Referer),
  图文笔记(kind=image, 无视频流)发起时直接过滤不可复刻。
- 截帧用本机内置 ffmpeg(与视频拼接同源定位), 本机截不出才走服务端兜底;
  无水印视频下载/解析全在本机 Chromium, 不占服务器 CPU。
- 持久化 batch_history.json(上限 50 个作业): 崩溃恢复把 running 标记为
  interrupted; 进度经 push_fn('rkx_batch_event', view) 实时推前端。
- 同一时刻只允许一个批量作业在跑(与拆解限流/账号负载对齐), 二次提交给可读报错。
"""
import json
import os
import shutil
import threading
import time

from . import douyin_parse, sv_parse

BATCH_EVENT = 'rkx_batch_event'      # 前端 __onAuthEvent 分支名
HISTORY_MAX = 50                     # 批量作业持久化上限(含进行中/已完成)
BATCH_MAX_ITEMS = 10                 # 单批条目上限(服务端按次计费 + 拆解限流)
ANALYZE_MIN_GAP = 6.0                # 拆解调用最小间隔(服务端 ANL 限流 5 秒/次, 留余量)


class BatchError(Exception):
    """可读失败(失败原因直接透传给用户)。"""


class RemakeBatch:
    """批量复刻作业管理器: 持久化 + 后台编排线程 + 进度推送。

    core 回调由 bridge 注入(与单条流程同一实现, 保持口径一致):
      upload(path) / analyze(file, dur) / frame_save(b64, ts) /
      frame_extract(file, ts) / redraw(token, frames, name) /
      finish(token, ok, err) / cfg() / hist_load() / hist_save(items)
    """

    def __init__(self, root_dir: str, log_fn, push_fn, cores: dict):
        self._root = root_dir
        self._log = log_fn
        self._push = push_fn
        self._upload = cores['upload']
        self._analyze = cores['analyze']
        self._frame_save = cores['frame_save']
        self._frame_extract = cores['frame_extract']
        self._redraw = cores['redraw']
        self._finish = cores['finish']
        self._cfg = cores['cfg']
        self._hist_load = cores['hist_load']
        self._hist_save = cores['hist_save']
        self._lock = threading.Lock()
        self._anl_lock = threading.Lock()
        self._anl_at = 0.0               # 上次拆解发起时刻(全作业共享, 防连击限流)
        self._jobs = self._load()
        # 崩溃恢复: 上次退出时还在 running 的作业标记 interrupted(明细同步修正)
        changed = False
        for j in self._jobs:
            if j.get('status') == 'running':
                j['status'] = 'interrupted'
                j['error'] = '客户端中途退出, 任务中断'
                for it in j.get('items') or []:
                    if it.get('status') not in ('done', 'failed', 'skipped'):
                        it['status'] = 'failed'
                        it['error'] = '客户端中途退出, 任务中断'
                changed = True
        if changed:
            self._persist()

    # ── 持久化 ────────────────────────────────────────────────
    def _hist_path(self) -> str:
        return os.path.join(self._root, 'batch_history.json')

    def _load(self) -> list:
        try:
            with open(self._hist_path(), 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:  # noqa: BLE001 首次无文件/损坏按空表起
            return []

    def _persist(self):
        try:
            os.makedirs(self._root, exist_ok=True)
            tmp = self._hist_path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self._jobs[:HISTORY_MAX], f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._hist_path())
        except Exception as e:  # noqa: BLE001 持久化失败不影响内存态/推送
            self._log('批量作业持久化失败: %s' % e)

    def _save_push(self, job: dict):
        """落库 + 向前端推送最新作业视图(每步状态变化都推, 前端原位热更新)。"""
        self._persist()
        self._push(BATCH_EVENT, self.view(job))

    # ── 对外视图 ──────────────────────────────────────────────
    @staticmethod
    def view(job: dict) -> dict:
        """精简作业视图(推前端/列表用, 不含 cancel/cfg 等内部字段)。"""
        return {
            'id': job.get('id'), 'name': job.get('name'),
            'status': job.get('status'), 'error': job.get('error') or '',
            'created_at': job.get('created_at'), 'finished_at': job.get('finished_at') or '',
            'total': job.get('total'), 'ok': job.get('ok'), 'fail': job.get('fail'),
            'items': job.get('items') or [],
        }

    def list_jobs(self) -> list:
        with self._lock:
            return [self.view(j) for j in self._jobs[:HISTORY_MAX]]

    # ── 任务生命周期 ──────────────────────────────────────────
    def start(self, items: list, name: str = '') -> dict:
        """新建批量作业并起后台线程。items: sv_parse.parse_many 的成功结果子集
        (视频条目; 图文笔记 kind=image 无视频流, 发起时直接过滤)。"""
        items = [dict(it) for it in (items or [])
                 if isinstance(it, dict) and it.get('ok') and it.get('url')
                 and it.get('kind') != 'image']
        if not items:
            raise BatchError('没有可复刻的解析结果')
        # 同一作品只收一条(短链+完整链双链接漏网的最终防线, 2026-11-20):
        # 解析层已按平台 ID 去重, 这里按 id/直链再拦一次, 一个口令绝不重复计费
        uniq, seen_key = [], set()
        for it in items:
            key = str(it.get('id') or '') or str(it.get('url') or '').split('?')[0]
            if key and key in seen_key:
                self._log('发起去重: 丢弃重复作品 %s《%s》'
                          % (key, str(it.get('title') or '')[:40]))
                continue
            if key:
                seen_key.add(key)
            uniq.append(it)
        items = uniq
        if not items:
            raise BatchError('没有可复刻的解析结果')
        if len(items) > BATCH_MAX_ITEMS:
            raise BatchError('单批最多 %d 条(服务端按次计费 + 拆解限流), 请分批提交'
                             % BATCH_MAX_ITEMS)
        with self._lock:
            if any(j.get('status') == 'running' for j in self._jobs):
                raise BatchError('已有批量任务进行中, 请等它结束或先终止')
        cfg = {}
        try:
            cfg = self._cfg() or {}
        except Exception as e:  # noqa: BLE001 取配置失败按默认上限走(服务端还会拦)
            self._log('批量复刻取服务端配置失败(按默认上限走): %s' % e)
        job = {
            'id': int(time.time() * 1000) % 1000000000,
            'name': str(name or '').strip()[:60]
                    or ('批量复刻 ' + time.strftime('%m-%d %H:%M')),
            'status': 'running', 'error': '',
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'finished_at': '', 'total': len(items), 'ok': 0, 'fail': 0,
            'cancel': False, '_canceled': False,
            'cfg': {'max_mb': int(cfg.get('max_mb') or 100),
                    'max_seconds': int(cfg.get('max_seconds') or 0)},
            'items': [{
                'no': i + 1, 'raw': str(it.get('token') or '')[:120],
                'platform': it.get('platform') or 'douyin',
                'id': it.get('id') or '', 'title': it.get('title') or '',
                'author': it.get('author') or '', 'cover': it.get('cover') or '',
                'duration_ms': it.get('duration_ms') or 0,
                'url': it.get('url') or '', 'backup': it.get('backup') or [],
                'status': 'pending', 'stage': '排队中', 'detail': '',
                'video_path': '', 'video_size': 0, 'rec_id': '', 'error': '',
            } for i, it in enumerate(items)],
        }
        with self._lock:
            self._jobs.insert(0, job)
            self._persist()
        self._push(BATCH_EVENT, self.view(job))
        threading.Thread(target=self._run, args=(job,), name='t15-rkxbatch',
                         daemon=True).start()
        self._log('批量复刻 #%d 开始: %d 条' % (job['id'], job['total']))
        return job

    def cancel(self, job_id: int) -> dict:
        with self._lock:
            job = next((j for j in self._jobs if j.get('id') == int(job_id or 0)), None)
        if not job:
            return {'ok': False, 'msg': '任务不存在'}
        if job.get('status') != 'running':
            return {'ok': False, 'msg': '任务已结束, 无需终止'}
        job['cancel'] = True
        job['_canceled'] = True
        self._log('批量复刻 #%d 收到终止请求(当前条目完成后停止)' % job['id'])
        return {'ok': True, 'msg': '正在终止, 当前条目完成后停止'}

    def delete(self, job_id: int) -> dict:
        with self._lock:
            hit = next((j for j in self._jobs if j.get('id') == int(job_id or 0)), None)
            if not hit:
                return {'ok': False, 'msg': '任务不存在'}
            if hit.get('status') == 'running':
                return {'ok': False, 'msg': '任务进行中, 请先终止再删除'}
            self._jobs.remove(hit)
            self._persist()
        vdir = os.path.join(self._root, 'videos', str(hit['id']))
        if os.path.isdir(vdir):
            shutil.rmtree(vdir, ignore_errors=True)
        self._log('批量复刻 #%d 已删除(连同下载视频)' % hit['id'])
        return {'ok': True}

    # ── 后台编排 ──────────────────────────────────────────────
    def _run(self, job: dict):
        """流水线主体: 逐条跑完整复刻链, 每步落库+推送; 终态统一收口。"""
        try:
            for it in job['items']:
                if job.get('cancel'):
                    self._skip_rest(job, '任务已终止')
                    break
                self._run_item(job, it)
                if job.get('cancel'):
                    self._skip_rest(job, '任务已终止')
                    break
        finally:
            job['finished_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
            job.pop('cancel', None)
            if job.get('_canceled'):
                job['status'] = 'canceled'
            elif job['ok'] and not job['fail']:
                job['status'] = 'done'
            elif job['ok']:
                job['status'] = 'partial'
            else:
                job['status'] = 'failed'
                job['error'] = '全部条目处理失败'
            job.pop('_canceled', None)
            self._save_push(job)
            self._log('批量复刻 #%d 结束: %s ok=%d fail=%d'
                      % (job['id'], job['status'], job['ok'], job['fail']))

    def _run_item(self, job: dict, it: dict):
        """单条流水线(下载→上传→拆解→截帧→重绘), 异常逐条隔离不拖垮整批。"""
        token = ''
        try:
            self._item_download(job, it)
            self._item_upload(job, it)
            token = self._item_analyze(job, it)
            self._item_frames(job, it)
            self._item_redraw(job, it)
            it['status'] = 'done'
            it['stage'] = '完成'
            job['ok'] += 1
        except douyin_parse.DownloadCancelled:
            it['status'] = 'skipped'
            it['stage'] = '任务已终止'
            it['error'] = ''
            self._finish_quiet(token, False, '批量任务被用户终止')
        except Exception as e:  # noqa: BLE001 逐条隔离
            it['status'] = 'failed'
            it['error'] = str(e)[:200]
            it['stage'] = '失败'
            job['fail'] += 1
            self._finish_quiet(token, False, str(e)[:200])
            self._log('批量复刻 #%d 第%d条失败: %s' % (job['id'], it['no'], str(e)[:160]))
        finally:
            it.pop('_frames', None)
            it.pop('_anl', None)
            it.pop('_up', None)
        self._save_push(job)

    def _skip_rest(self, job: dict, why: str):
        for it in job['items']:
            if it.get('status') not in ('done', 'failed', 'skipped'):
                it['status'] = 'skipped'
                it['stage'] = why
        self._save_push(job)

    # ── 各阶段实现 ────────────────────────────────────────────
    def _item_download(self, job: dict, it: dict):
        """无水印直链 → 本机流式落盘(主链失败自动换备用直链; 超上限/取消即中止)。
        按条目 platform 走 sv_parse.download(平台自家 UA/Referer, 三平台通用)。"""
        it['status'] = 'downloading'
        it['stage'] = '下载无水印视频'
        self._save_push(job)
        max_mb = (job.get('cfg') or {}).get('max_mb') or 100
        plat = str(it.get('platform') or 'douyin')
        dest = os.path.join(self._root, 'videos', str(job['id']), '%02d.mp4' % it['no'])
        cancel_fn = lambda: bool(job.get('cancel'))  # noqa: E731 下载分块内轮询
        try:
            sv_parse.download(it.get('url') or '', plat, dest, log=self._log,
                              max_mb=max_mb, should_cancel=cancel_fn)
        except Exception as e:  # noqa: BLE001 主直链失效换备用重试一次
            backup = it.get('backup') or []
            if not backup or isinstance(e, douyin_parse.DownloadCancelled):
                raise
            self._log('第%d条主直链下载失败(%s), 换备用直链重试' % (it['no'], e))
            sv_parse.download(backup[0], plat, dest, log=self._log,
                              max_mb=max_mb, should_cancel=cancel_fn)
        it['video_path'] = dest
        it['video_size'] = os.path.getsize(dest)
        # 本机预检时长(超上限提前拦, 不白传服务器); ffprobe 不可用则跳过预检
        try:
            from . import video_merge
            tools = video_merge.tools_ok()
            if tools.get('ffprobe'):
                meta = video_merge.probe_one(tools['ffprobe'], dest)
                dur = float(meta.get('dur') or 0)
                max_sec = (job.get('cfg') or {}).get('max_seconds') or 0
                if max_sec and dur > max_sec + 0.3:
                    raise BatchError('视频 %.1f 秒超过上限 %d 秒, 请剪短后再复刻'
                                     % (dur, max_sec))
                it['detail'] = '%.1fs · %.1fMB' % (dur, it['video_size'] / 1048576.0)
        except BatchError:
            raise
        except Exception as e:  # noqa: BLE001 预检失败不拦(服务端拆解还会再验)
            self._log('第%d条本地时长预检失败(放行): %s' % (it['no'], e))

    def _item_upload(self, job: dict, it: dict):
        it['status'] = 'uploading'
        it['stage'] = '上传视频'
        self._save_push(job)
        up = self._upload(it['video_path']) or {}
        it['_up'] = {'file': up.get('file') or '', 'duration': up.get('duration') or 0}
        it['detail'] = ((it.get('detail') or '') + ' · 已上传').strip(' ·')

    def _item_analyze(self, job: dict, it: dict) -> str:
        """Qwen 拆解, 返回 token。全作业共享最小间隔, 防快速失败时连击限流。"""
        it['status'] = 'analyzing'
        it['stage'] = 'AI 拆解镜头'
        self._save_push(job)
        with self._anl_lock:
            gap = ANALYZE_MIN_GAP - (time.time() - self._anl_at)
            if gap > 0:
                time.sleep(gap)
            self._anl_at = time.time()
        anl = self._analyze(it['_up']['file'],
                            float(it['_up'].get('duration') or 0)) or {}
        it['_anl'] = {'token': anl.get('token') or '',
                      'timestamps': anl.get('timestamps') or []}
        return it['_anl']['token']

    def _item_frames(self, job: dict, it: dict):
        """关键帧截取: 本机 ffmpeg 优先, 失败走服务端兜底(与单条流程同口径)。"""
        tss = [t for t in (it.get('_anl') or {}).get('timestamps') or []
               if isinstance(t, dict)]
        if not tss:
            raise BatchError('拆解未选出关键帧')
        it['status'] = 'frames'
        cancel_fn = lambda: bool(job.get('cancel'))  # noqa: E731
        frames = []
        tools = None
        for k, fr in enumerate(tss, 1):
            if cancel_fn():
                raise douyin_parse.DownloadCancelled()
            it['stage'] = '截取关键帧(%d/%d)' % (k, len(tss))
            self._save_push(job)
            ts = float(fr.get('ts') or 0)
            url = ''
            try:
                if tools is None:
                    from . import video_merge
                    tools = video_merge.tools_ok()
                jpg = ''
                if tools.get('ffmpeg') and it.get('video_path'):
                    jpg = self._ffmpeg_frame(tools['ffmpeg'], it['video_path'],
                                             ts, job['id'], it['no'], k)
                if jpg:
                    import base64
                    with open(jpg, 'rb') as f:
                        b64 = base64.b64encode(f.read()).decode('ascii')
                    url = (self._frame_save(b64, ts) or {}).get('url') or ''
            except douyin_parse.DownloadCancelled:
                raise
            except Exception as e:  # noqa: BLE001 本机截帧失败 → 服务端兜底
                self._log('第%d条本机截帧失败 ts=%s(%s), 走服务端兜底'
                          % (it['no'], ts, str(e)[:80]))
            if not url:
                url = (self._frame_extract(it['_up']['file'], ts) or {}).get('url') or ''
            if not url:
                self._log('第%d条关键帧 ts=%s 截取失败(本机+服务端均失败), 跳过该帧'
                          % (it['no'], ts))
                continue
            frames.append({'ts': ts, 'url': url, 'desc': str(fr.get('desc') or '')})
        if not frames:
            raise BatchError('关键帧全部截取失败(本机与服务端均失败)')
        it['_frames'] = frames

    def _item_redraw(self, job: dict, it: dict):
        it['status'] = 'redrawing'
        it['stage'] = 'AI 重绘参考图'
        self._save_push(job)
        frames = it.get('_frames') or []
        name = it.get('title') or ('批量第%d条' % it['no'])
        core = self._redraw((it.get('_anl') or {}).get('token') or '', frames, name) or {}
        rec = core.get('record') or {}
        it['rec_id'] = rec.get('id') or ''
        varied = rec.get('varied') or 0
        it['detail'] = '重绘 %d 张%s' % (len(rec.get('images') or []),
                                        (' · 变体 %d' % varied) if varied else '')

    def _finish_quiet(self, token: str, ok: bool, err: str = ''):
        """结单回写(失败也要回写关单, 与单条流程口径一致); 回写失败仅记日志。"""
        if not token:
            return
        try:
            self._finish(token, ok, err)
        except Exception as e:  # noqa: BLE001 结单回写失败不影响流程
            self._log('批量复刻结单回写失败 token=%s: %s' % (token[:8], e))

    # ── 本机 ffmpeg 截帧 ──────────────────────────────────────
    def _ffmpeg_frame(self, ffmpeg: str, video: str, ts: float,
                      job_id: int, no: int, k: int) -> str:
        """-ss 快进到关键点抽 1 帧 jpg(质量 q:v=2), 返回本地路径或 ''。"""
        import subprocess

        from . import video_merge
        out = os.path.join(self._root, 'videos', str(job_id), '%02d_f%02d.jpg' % (no, k))
        cmd = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
               '-ss', ('%.3f' % max(0.0, ts)), '-i', video,
               '-frames:v', '1', '-q:v', '2', out]
        try:
            p = video_merge._popens(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            _, err = p.communicate(timeout=30)
            if p.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1024:
                return out
            self._log('ffmpeg 截帧失败 ts=%.2f: %s'
                      % (ts, (err or b'').decode('utf-8', 'ignore')[:120].strip()))
        except Exception as e:  # noqa: BLE001 超时/杀软拦截等
            self._log('ffmpeg 截帧异常 ts=%.2f: %s' % (ts, e))
        try:
            if os.path.isfile(out):
                os.remove(out)
        except OSError:
            pass
        return ''

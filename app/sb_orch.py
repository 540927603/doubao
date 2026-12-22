# -*- coding: utf-8 -*-
"""分镜工作台一键成片编排器(2026-11-24)。

目标: 一键 = 剧本文案 → 成片产物, 消除工作台全部人工断点:
  ① 分镜表为空 → 自动 AI 分镜(复用 bridge.sb_ai_generate, 服务端按次计费)
  ② 资产无图 → 自动概念图(canvas_shot_image, 按张扣费, 落本地挂回资产)
  ③ 逐镜视频自动入队提速(2026-11-26): 不带 @上一镜头尾帧 引用的镜并行提交
     (上限 3, 队列按空闲账号数调度); 带尾帧引用的镜等前镜 done 再发 → 引用永远有效
  ④ 失败自动重试 1 次, 再失败跳过不拦链路
  ⑤ 全镜收尾 → 自动导出剪映草稿(纯本地复制) → 自动本地拼接(fire-and-forget)

设计原则(script_orch 同范式): 状态全落 sb_projects.options_json.orch, 编排器只在
队列终态回调里按库状态推进; 重启后若仍有 queued 镜, 终态回调自然续上; 无 queued
镜的死锁态由 sb_orch_status 查询时懒重入修复。
"""
import json
import os
import threading
import time

from . import paths
from . import sitecfg
from .storyboard_store import PREV_FRAME_TOKEN

# 资产概念图张数上限(一键模式防烧穿算力; 没图的资产依旧文字描述参与)
ASSET_IMG_BUDGET = 12
# 2026-12-22(第二十批): 资产基准图画面比例 —— 角色/道具 1:1, 场景 16:9。
# 与 bridge._enqueue_asset_img(手动补图)同口径, 两条路出的是同一种图。
ASSET_IMG_RATIO = {'role': '1:1', 'scene': '16:9', 'prop': '1:1'}
# 每镜最大尝试次数(首次 + 1 次自动重试)
MAX_ATTEMPTS = 2
# 重试次数上限(用户在「一键全流程」配置弹窗里可调 0~3)
MAX_RETRY = 3
# 无尾帧引用镜的并行提交上限(与任务队列默认全局并发 3 对齐;
# 带尾帧引用的镜不计入此并行, 由前镜 done 终态驱动)
LAUNCH_PARALLEL = 3

STAGE_CN = {
    'ai': 'AI 分镜生成中',
    'assets': '资产概念图生成中',
    'shots': '逐镜视频生成中',
    'export': '导出剪映草稿 + 拼接中',
    'done': '一键成片完成',
    'canceled': '已停止',
    'failed': '一键成片失败',
}


class StoryboardOrch:
    """一键成片状态机。bridge 构造时注入自身引用, 复用其现役链路不重写。"""

    def __init__(self, store, bridge, log_fn=None, push_fn=None):
        self._sb = store
        self._b = bridge            # bridge 实例(sb_ai_generate/_sb_video_common/_merge/_api...)
        self._log = log_fn or (lambda msg: None)
        self._push = push_fn or (lambda event, payload: None)
        self._lock = threading.RLock()
        # 运行态(与 options_json.orch 双写, 内存态用于线程互斥/尝试计数)
        self._pid = 0
        self._engine = 'doubao'
        self._duration = 15
        self._account = ''
        self._resolution = ''       # 豆包清晰度档位(空=720p, 逐镜/批量/一键成片同口径)
        self._auto_jy = True
        self._auto_merge = True
        self._gen_assets = True
        self._run_ai = True          # 勾了才跑 AI 分镜阶段(空表时)
        self._cancel = False
        self.max_attempts = MAX_ATTEMPTS   # 每镜最大尝试次数(1 + 视频重试次数)
        self.asset_retry = 0             # 资产概念图重试次数
        self._attempts = {}         # shot_id → 已尝试次数
        self._inflight = set()      # 已提交队列、尚未终态的镜 id(并行在跑)

    # ══════════ 入口 ══════════
    _ACTIVE_STAGES = ('ai', 'assets', 'shots', 'export')

    def start(self, project_id: int, engine: str = 'doubao',
              account_key: str = '', auto_jy: bool = True,
              auto_merge: bool = True, gen_assets: bool = True,
              resolution: str = '', duration: int = 15,
              run_ai: bool = True, retry_img: int = 0,
              retry_video: int = 1) -> dict:
        with self._lock:
            if self._pid:
                stage = (self._read_orch().get('stage') or '')
                if stage in self._ACTIVE_STAGES:
                    return {'ok': False, 'msg': '已有作品 #%d 在一键成片中, 先停止或等它完成'
                            % self._pid}
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            shots = self._sb.list_shots(pid)
            queued = [s for s in shots if s['status'] == 'queued']
            if queued:
                return {'ok': False, 'msg': '有 %d 镜还在视频队列中, 等它们完成后再一键成片'
                        % len(queued)}
            if not shots and not str(proj.get('script_text') or '').strip():
                return {'ok': False, 'msg': '作品没有分镜也没有剧本正文, 无法一键成片'}
            # 2026-12-11: 配置弹窗允许关掉「AI 分镜」, 但没分镜时关掉就跑不动了,
            # 这时候直接拦下并说清楚, 别让客户等一个必然失败的流程。
            if not shots and not run_ai:
                return {'ok': False, 'msg': '作品还没有分镜, 不能跳过「AI 分镜」; '
                                           '请先拆镜或勾上 AI 分镜'}
            self._pid = pid
            # 2026-11-27 补 h3s: 原来只认 'h3', 'h3s' 落 doubao → 一键成片跑成豆包(引擎错+扣错费)
            # 2026-11-30 补 h3s25(云端Seedance 2.5)
            _eng = str(engine or '').strip().lower()
            # 2026-12-20: 追加 h3s26/happywan/pixverse(云端视频中转新增的 3 个云端模型)
            self._engine = _eng if _eng in ('h3', 'h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse') else 'doubao'
            self._account = str(account_key or '')
            self._duration = int(duration or 15)
            self._resolution = str(resolution or '')
            self._auto_jy = bool(auto_jy)
            self._auto_merge = bool(auto_merge)
            self._gen_assets = bool(gen_assets)
            self._run_ai = bool(run_ai)
            # 重试预算: 尝试次数 = 1 + 重试次数(0 重试 = 只试一次)
            self.max_attempts = 1 + max(0, min(MAX_RETRY, int(retry_video or 0)))
            self.asset_retry = max(0, min(MAX_RETRY, int(retry_img or 0)))
            self._cancel = False
            self._attempts = {}
            self._inflight = set()
            self._save_orch(stage='ai' if (not shots and self._run_ai) else 'assets', error='',
                            engine=self._engine, account=self._account,
                            resolution=self._resolution,
                            auto_jy=self._auto_jy, auto_merge=self._auto_merge,
                            gen_assets=self._gen_assets, run_ai=self._run_ai,
                            max_attempts=self.max_attempts, asset_retry=self.asset_retry,
                            asset_img={'done': 0, 'total': 0, 'left': 0},
                            cancel=0, attempts={})
        # AI 分镜/概念图是同步 HTTP, 放后台线程跑(不阻塞 js_api 调用线程)
        threading.Thread(target=self._run_head, daemon=True,
                         name='sb-orch-head').start()
        self._log('一键成片启动: 作品 #%d 引擎=%s 资产生图=%s' % (pid, self._engine, gen_assets))
        return {'ok': True, 'msg': '一键成片已启动',
                'data': self.status(pid, _nolock=True)}

    def cancel(self, project_id: int) -> dict:
        with self._lock:
            if not self._pid or self._pid != int(project_id or 0) \
                    or (self._read_orch().get('stage') or '') not in self._ACTIVE_STAGES:
                return {'ok': False, 'msg': '当前没有进行中的一键成片'}
            self._cancel = True
            self._save_orch_field('cancel', 1)
            self._log('一键成片收到停止请求: 作品 #%d(在跑任务跑完即止)' % self._pid)
            return {'ok': True, 'msg': '已请求停止, 正在跑的镜头会跑完, 不再发起新镜头'}

    # ══════════ 状态查询(bridge sb_orch_status / detail 携带) ══════════
    def status(self, project_id: int = 0, _nolock: bool = False) -> dict:
        """返回 orch 运行态; 兼职懒重入: shots 阶段且无 queued 镜 → 推进(重启死锁修复)。"""
        if _nolock:
            return self._status_unlocked(project_id)
        with self._lock:
            return self._status_unlocked(project_id)

    def _status_unlocked(self, project_id: int) -> dict:
        self._attach(int(project_id or 0))
        st = self._read_orch()
        st['stage_cn'] = STAGE_CN.get(st.get('stage') or '', '')
        st['running'] = bool(self._pid and st.get('stage') in ('ai', 'assets', 'shots', 'export'))
        st['canceling'] = bool(self._cancel)
        if not self._pid or (project_id and int(project_id) != self._pid):
            return st
        if st.get('stage') == 'shots' and not self._cancel:
            # 懒重入: 有分镜状态机在 shots 阶段但没有任何 queued 镜 → 推进
            shots = self._sb.list_shots(self._pid)
            if not any(s['status'] == 'queued' for s in shots):
                self._launch_next()
                st = self._read_orch()
                st['stage_cn'] = STAGE_CN.get(st.get('stage') or '', '')
                st['running'] = bool(self._pid and st.get('stage') in ('ai', 'assets', 'shots', 'export'))
        return st

    def detail_summary(self, project_id: int) -> dict:
        """sb_project_detail 携带的只读快照(不做重入推进)。"""
        self._attach(int(project_id or 0))
        st = self._read_orch()
        st['stage_cn'] = STAGE_CN.get(st.get('stage') or '', '')
        st['running'] = bool(self._pid == int(project_id or 0)
                             and st.get('stage') in ('ai', 'assets', 'shots', 'export'))
        st['canceling'] = bool(self._cancel)
        return st

    def _attach(self, project_id: int) -> None:
        """重启接管: 内存运行态为空但库里 orch 处于活动阶段 → 按持久化参数重入。

        queued 镜由队列 _recover 重排, 终态回调自然续上; 头部阶段(ai/assets)线程
        已死, 由 attach 把阶段拨回其产出阶段: ai 失败态重跑无意义 → 拨 shots
        (分镜表空则到 shots 后由 _launch_next 落导出失败, 可重开)。"""
        if self._pid or int(project_id or 0) <= 0:
            return
        pid = int(project_id)
        opts = self._sb.get_options(pid) or {}
        orch = opts.get('orch') or {}
        if not isinstance(orch, dict) or (orch.get('stage') or '') not in self._ACTIVE_STAGES:
            return
        self._pid = pid
        self._engine = str(orch.get('engine') or 'doubao')
        self._account = str(orch.get('account') or '')
        self._resolution = str(orch.get('resolution') or '')
        self._auto_jy = bool(orch.get('auto_jy', True))
        self._auto_merge = bool(orch.get('auto_merge', True))
        self._gen_assets = bool(orch.get('gen_assets', True))
        self._run_ai = bool(orch.get('run_ai', True))
        # 重试预算也要跟着接管(2026-12-11): 否则重启后重试次数退回默认值
        try:
            self.max_attempts = max(1, int(orch.get('max_attempts') or MAX_ATTEMPTS))
            self.asset_retry = max(0, min(MAX_RETRY, int(orch.get('asset_retry') or 0)))
        except Exception:  # noqa: BLE001 损坏按默认
            self.max_attempts = MAX_ATTEMPTS
            self.asset_retry = 0
        self._cancel = bool(orch.get('cancel'))
        # 重启接管恢复每镜重试预算(2026-11-25): 之前重启清零会让已耗尽重试的失败镜
        # 再烧一轮(H3 按次计费=重复扣费), 这里从 orch 持久化里原样恢复
        try:
            self._attempts = {int(k): int(v)
                              for k, v in (orch.get('attempts') or {}).items()}
        except Exception:  # noqa: BLE001 损坏按空(等价旧行为, 不拦接管)
            self._attempts = {}
        self._inflight = set()
        if (orch.get('stage') or '') in ('ai', 'assets'):
            self._save_orch(stage='shots')
            self._log('一键成片重启接管: 作品 #%d 头部阶段已中断, 从逐镜阶段续跑' % pid)
        elif (orch.get('stage') or '') == 'export':
            # 导出阶段中断的死锁修复(2026-11-25): 懒重入只覆盖 shots 阶段,
            # export 卡在活动态会永远"拼接中"。导出/拼接幂等, 后台线程自动续跑。
            threading.Thread(target=self._to_export, daemon=True,
                             name='sb-orch-export-resume').start()
            self._log('一键成片重启接管: 作品 #%d 导出阶段中断, 自动续跑导出' % pid)

    # ══════════ 队列终态回调(bridge _on_task_finish 路由) ══════════
    def on_task_finish(self, task: dict, status: str):
        """逐镜视频任务终态 → 收尾推进(异常绝不外溢)。"""
        try:
            params = self._params(task)
            pid = int(params.get('sb_project_id') or 0)
            sid = int(params.get('sb_shot_id') or 0)
            with self._lock:
                if not self._pid:
                    self._attach(pid)
                if not self._pid or pid != self._pid:
                    return
                st = self._read_orch()
                if st.get('stage') != 'shots':
                    return
                if sid and sid not in self._inflight:
                    return   # 手动单发的任务/旧任务迟到收尾, 不驱动编排
                self._inflight.discard(sid)
                shot = self._sb.get_shot(sid) if sid else {}
                if status == 'failed' and shot:
                    err = str(task.get('error') or '生成失败')[:120]
                    if self._attempts.get(sid, 1) < self.max_attempts and not self._cancel:
                        self._log('一键成片: 分镜 %s 失败自动重试(%s)'
                                  % (shot.get('shot_no') or sid, err))
                        self._resubmit(sid)
                        return
                if self._cancel:
                    shots = self._sb.list_shots(self._pid)
                    if not any(s['status'] == 'queued' for s in shots):
                        self._log('一键成片: 已停止且在跑镜头收尾完毕')
                        self._to_export()
                        return
                self._push_orch_progress()
                self._launch_next()
        except Exception as e:  # noqa: BLE001 编排收尾绝不影响队列/桥层
            self._log('一键成片终态处理异常(忽略): %s' % e)

    # ══════════ 阶段推进 ══════════
    def _run_head(self):
        """头部阶段(AI 分镜 → 资产概念图), 后台线程串行跑完转 shots 阶段。"""
        try:
            with self._lock:
                pid, stage = self._pid, (self._read_orch().get('stage') or '')
            if not pid:
                return
            if stage == 'ai':
                r = self._b.sb_ai_generate(pid, 'generate', '')
                if not r.get('ok'):
                    self._fail('AI 分镜失败: %s' % r.get('msg'))
                    return
                with self._lock:
                    self._save_orch(stage='assets')
            if not self._gen_assets:
                with self._lock:
                    self._begin_shots()
                return
            self._run_assets()
        except Exception as e:  # noqa: BLE001
            self._fail('一键成片头部阶段异常: %s' % e)

    def _run_assets(self):
        """给无图资产出基准图(canvas_shot_image 按张扣费, 下载落本地挂回)。

        2026-12-22(第二十批): 提示词与画面比例改用 bridge._asset_img_prompt 的统一口径
        (角色=设定图 1:1 / 场景=环境全景 16:9 / 道具=设定图 1:1), 服务端走 mode=asset
        不再叠「单帧电影感画面概念图(中景,固定)」+ 强制 16:9 —— 以前一键成片出的角色图
        是横构图电影感画面, 与手动「补基准图」出的设定图完全不是一回事。
        """
        try:
            proj = self._sb.get_project(self._pid) or {}
            todo = [a for a in self._sb.list_assets(self._pid)
                    if not str(a.get('image_path') or '').strip()
                    and (a.get('visual_prompt') or a.get('description') or '').strip()]
            assets = todo[:ASSET_IMG_BUDGET]
            # 2026-12-22(第二十批): 超出上限的部分不再静默丢弃 —— 明确告诉客户还差几张
            left = max(0, len(todo) - len(assets))
            if left:
                self._log('一键成片: 资产图共需 %d 张, 本次上限 %d 张, 还差 %d 张没出图'
                          '(完成后可在资产库点「一键补齐基准图」续补)'
                          % (len(todo), ASSET_IMG_BUDGET, left))
            done = 0
            ddir = self._sb.project_dir(paths.downloads_dir(), self._pid)
            for a in assets:
                if self._cancel:
                    break
                prompt = self._b._asset_img_prompt(proj, a)
                ratio = ASSET_IMG_RATIO.get(str(a.get('kind') or 'role'), '1:1')
                self._push_orch_progress(current='资产 @%s' % (a.get('name') or ''))
                # 生图重试: 服务端偶发 5xx/超时是常态, 重画整张成本高于一次重试
                for attempt in range(self.asset_retry + 1):
                    try:
                        r = self._b._api.canvas_shot_image({
                            'title': str(a.get('name') or '资产'),
                            'prompt': prompt, 'size': '', 'camera': '',
                            'style': '', 'mode': 'asset', 'ratio': ratio})
                        url = str((r or {}).get('url') or '')
                        if not url:
                            raise ValueError('服务端未返回图片地址')
                        img = self._download(self._abs_url(url), os.path.join(
                            ddir, 'asset_%s_%d%s' % (a['id'], int(time.time()),
                                                     os.path.splitext(url)[1] or '.jpg')))
                        if not img:
                            # _download 失败时返回 '' 且不抛异常, 原来这里直接 break
                            # → 生图重试预算(用户可配 0~3 次)永远用不上。抛出来让重试接住。
                            raise ValueError('概念图下载失败')
                        self._sb.update_asset(a['id'], image_path=img)
                        done += 1
                        break
                    except Exception as e:  # noqa: BLE001 单资产失败不拦链路
                        if attempt >= self.asset_retry:
                            self._log('一键成片: 资产 @%s 概念图失败(跳过): %s'
                                      % (a.get('name'), e))
                        else:
                            self._log('一键成片: 资产 @%s 概念图失败, 重试(%d/%d): %s'
                                      % (a.get('name'), attempt + 1, self.asset_retry, e))
            self._log('一键成片: 资产基准图完成 %d/%d 张' % (done, len(assets)))
            with self._lock:
                self._save_orch_field('asset_img', {'done': done,
                                                   'total': len(todo),
                                                   'left': left})
                if self._cancel and not any(
                        s['status'] == 'queued' for s in self._sb.list_shots(self._pid)):
                    self._to_export()
                    return
                self._begin_shots()
        except Exception as e:  # noqa: BLE001
            self._fail('资产概念图阶段异常: %s' % e)

    def _begin_shots(self):
        """进入 shots 阶段并发出第一批镜(须持锁调用)。"""
        if self._cancel:
            self._launch_next()   # 取消路径: 只做收尾转导出
            return
        self._save_orch(stage='shots')
        self._push_orch_progress()
        self._launch_next()

    def _launch_next(self):
        """发射下一批镜(须持锁): 不带 @上一镜头尾帧 引用的镜并行提交
        (上限 LAUNCH_PARALLEL, 队列再按空闲账号数调度), 带引用的镜等前镜
        done 再发 → 尾帧引用永远有效; 无任何可并行镜时按旧串行兜底。"""
        if not self._pid:
            return
        if self._cancel:
            shots_now = self._sb.list_shots(self._pid)
            if not any(s['status'] == 'queued' for s in shots_now):
                self._log('一键成片: 已停止, 不再发起新镜头, 转导出')
                self._to_export()
            return
        shots = self._sb.list_shots(self._pid)
        if any(s['status'] == 'queued' for s in shots) or self._inflight:
            return
        pending = [s for s in shots
                   if s['status'] in ('draft', 'failed')
                   and self._attempts.get(s['id'], 0) < self.max_attempts]
        if not pending:
            self._log('一键成片: 全部分镜收尾完毕, 转导出')
            self._to_export()
            return
        pending_ids = {s['id'] for s in pending}
        # 可并行集合: 不含尾帧引用, 或含引用但前镜已出片(list_shots 按 id 序=镜序)
        launchable = []
        for idx, s in enumerate(shots):
            if s['id'] not in pending_ids:
                continue
            if idx > 0 and PREV_FRAME_TOKEN in (
                    str(s.get('prompt') or '') + str(s.get('description') or '')) \
                    and shots[idx - 1].get('status') != 'done':
                continue
            launchable.append(s)
        batch = launchable[:LAUNCH_PARALLEL] if launchable else pending[:1]
        names = []
        for s in batch:
            self._attempts[s['id']] = self._attempts.get(s['id'], 0) + 1
            self._persist_attempts()
            self._inflight.add(s['id'])
            names.append(str(s.get('shot_no') or s['id']))
        self._push_orch_progress(current='分镜 %s' % '+'.join(names))
        for s in batch:
            r = self._b._sb_video_common(s['id'], self._account, _gate=False,
                                         engine=self._engine,
                                         resolution=self._resolution,
                                         duration=self._duration)
            if not r.get('ok'):
                # 校验类失败(如描述为空)没入队 → 落失败态; 重试预算防死循环
                self._inflight.discard(s['id'])
                self._sb.set_status(s['id'], 'failed',
                                    str(r.get('msg') or '发起失败')[:200])
                self._log('一键成片: 分镜 %s 发起失败: %s'
                          % (s.get('shot_no') or s['id'], r.get('msg')))
        if not self._inflight:
            # 整批都没入队(校验类) → 推进下一轮(重试/跳过/收尾); 有界递归
            self._launch_next()

    def _resubmit(self, sid: int) -> None:
        """失败镜原位重试(须持锁): 单发该镜, 不受其它并行镜在跑影响。"""
        self._attempts[sid] = self._attempts.get(sid, 0) + 1
        self._persist_attempts()
        self._inflight.add(sid)
        self._push_orch_progress(current='分镜 #%d 重试' % sid)
        r = self._b._sb_video_common(sid, self._account, _gate=False,
                                     engine=self._engine,
                                     resolution=self._resolution,
                                     duration=self._duration)
        if not r.get('ok'):
            self._inflight.discard(sid)
            self._sb.set_status(sid, 'failed', str(r.get('msg') or '发起失败')[:200])
            self._log('一键成片: 分镜 #%d 重试发起失败: %s' % (sid, r.get('msg')))
            if not self._inflight:
                self._launch_next()

    def _to_export(self):
        """全镜收尾 → 导出剪映草稿(同步) → 本地拼接(fire-and-forget) → done。"""
        pid = self._pid
        try:
            self._save_orch(stage='export')
            self._push_orch_progress()
            proj = self._sb.get_project(pid) or {}
            shots = self._sb.list_shots(pid)
            done_paths = [s['video_path'] for s in shots
                          if s['status'] == 'done' and str(s.get('video_path') or '')
                          and os.path.isfile(s['video_path'])]
            n_all, n_done = len(shots), len(done_paths)
            if not done_paths:
                self._fail('没有任何分镜生成出视频, 无可导出产物')
                return
            errs = []
            if self._auto_jy:
                r = self._b.sb_export_jianying(pid)
                if not r.get('ok'):
                    errs.append('剪映导出: %s' % (r.get('msg') or '失败'))
                    self._log('一键成片: 剪映导出失败: %s' % r.get('msg'))
            merged = ''
            if self._auto_merge and len(done_paths) >= 2:
                try:
                    mr = self._b._merge.start(done_paths,
                                              name=str(proj.get('title') or '分镜成片'),
                                              mode='auto')
                    merged = str((mr or {}).get('id') or '')
                except Exception as e:  # noqa: BLE001 拼接失败不掩成片成果
                    errs.append('本地拼接: %s' % e)
            with self._lock:
                self._cancel = False   # 终态复位: 取消意图已兑现, 不残留到下一次
                self._save_orch(stage='done', error='; '.join(errs)[:300],
                                done=n_done, total=n_all, merge_job=merged)
            self._push('sb_event', {'event': 'orch_done', 'project_id': pid,
                                    'done': n_done, 'total': n_all,
                                    'merged': bool(merged), 'errors': errs})
            self._log('一键成片完成: 作品 #%d 成片 %d/%d 镜%s'
                      % (pid, n_done, n_all,
                         ('; 注意: ' + '; '.join(errs)) if errs else ''))
        except Exception as e:  # noqa: BLE001
            self._fail('导出阶段异常: %s' % e)

    def _fail(self, msg: str):
        with self._lock:
            self._log('一键成片失败: %s' % msg)
            self._cancel = False   # 终态复位: 取消意图已兑现/无意义, 不残留
            self._save_orch(stage='failed', error=str(msg)[:300])
            self._push('sb_event', {'event': 'orch_failed', 'project_id': self._pid,
                                    'msg': str(msg)[:300]})

    # ══════════ 状态持久化(sb_projects.options_json.orch) ══════════
    def _read_orch(self) -> dict:
        if not self._pid:
            return {'stage': ''}
        opts = self._sb.get_options(self._pid) or {}
        orch = opts.get('orch') or {}
        return orch if isinstance(orch, dict) else {}

    def _save_orch(self, **kv) -> None:
        """合并写 orch 字段; 传 stage 为终态时清运行标记与 cancel 残留。"""
        opts = self._sb.get_options(self._pid) or {}
        orch = opts.get('orch') or {}
        if kv.get('stage') in ('ai', 'assets', 'shots', 'export'):
            orch.pop('done', None)
            orch.pop('total', None)
        if kv.get('stage') in ('done', 'failed'):
            orch.pop('cancel', None)   # 终态清取消标记, 防残留误入下次重启接管
        orch.update({k: v for k, v in kv.items() if v is not None})
        orch['updated_at'] = int(time.time())
        opts['orch'] = orch
        self._sb.set_options(self._pid, **opts)

    def _save_orch_field(self, key, val) -> None:
        opts = self._sb.get_options(self._pid) or {}
        orch = opts.get('orch') or {}
        orch[key] = val
        opts['orch'] = orch
        self._sb.set_options(self._pid, **opts)

    def _push_orch_progress(self, current: str = '') -> None:
        shots = self._sb.list_shots(self._pid)
        total = len(shots)
        done = sum(1 for s in shots if s['status'] == 'done')
        failed = sum(1 for s in shots if s['status'] == 'failed')
        stage = (self._read_orch().get('stage') or '')
        self._push('sb_event', {'event': 'orch', 'project_id': self._pid,
                                'stage': stage, 'stage_cn': STAGE_CN.get(stage, ''),
                                'done': done, 'total': total, 'failed': failed,
                                'canceling': bool(self._cancel),
                                'current': current})

    # ── 小工具 ──
    def _persist_attempts(self) -> None:
        """每镜尝试次数落 orch(重启接管恢复用, 防重启清零导致重复计次)。"""
        try:
            self._save_orch_field(
                'attempts', {str(k): int(v) for k, v in self._attempts.items()})
        except Exception:  # noqa: BLE001 落库失败只降级(重启多试一次), 不拦链路
            pass

    def _abs_url(self, url: str) -> str:
        """站内相对路径(/upload/...)拼站点根域名。

        api.base_url 是「站点 + /api」, 直接拼相对路径会命中 /api/upload/... → 404
        (2026-12-08 客户实测: 上游出图成功, 客户端下载 404)。
        """
        url = str(url or '').strip()
        if url.startswith('http://') or url.startswith('https://'):
            return url
        root = sitecfg.site_url()
        if not root:
            root = str(self._b._api.base_url or '')
            if root.endswith('/api'):
                root = root[:-4]
        return root.rstrip('/') + '/' + url.lstrip('/')

    def _download(self, url: str, dst: str) -> str:
        try:
            import requests
            r = requests.get(url, timeout=60)
            if r.status_code != 200 or len(r.content) < 1024:
                raise ValueError('下载失败 HTTP %s' % r.status_code)
            with open(dst, 'wb') as f:
                f.write(r.content)
            return dst
        except Exception as e:  # noqa: BLE001
            self._log('概念图下载失败: %s' % e)
            return ''

    @staticmethod
    def _params(task: dict) -> dict:
        try:
            return json.loads(task.get('params') or '{}') or {}
        except Exception:   # noqa: BLE001 params 损坏按空
            return {}

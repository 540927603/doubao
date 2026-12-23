# -*- coding: utf-8 -*-
"""一部剧一键全流程(2026-12-22 第二十六批)。

竞品同款「一键全流程」(runFullPipeline), 但粒度是**一部剧**:
  按集序把每一集跑完整链路(AI分镜 → 资产概念图 → 逐镜视频 → 导出剪映+单集拼接),
  一集跑完再跑下一集(队列串行不撞车), 全部跑完再拼一条整剧 mp4。

为什么单开一层调度:
  sb_orch(单集编排器)一次只跑一个作品(self._pid 单值), 状态存在各作品的
  options_json.orch 里。整部剧要的是"按集排队 + 跨集进度 + 跑完再拼整剧",
  所以在它上面加一层薄调度: 自己记进度, 逐集调 orch.start, 等终态再下一集。

纯本地执行(豆包账号额度), 只有 AI 分镜/资产概念图扣服务器算力。
"""
import json
import threading
import time

# 剧集编排的阶段名(与单集编排器 STAGE_CN 对齐, 额外加 merge)
SERIES_STAGE_CN = {
    'wait': '排队中',
    'ai': 'AI 分镜生成中',
    'assets': '资产概念图生成中',
    'shots': '逐镜视频生成中',
    'export': '导出剪映草稿 + 单集拼接中',
    'merge': '整剧拼接中',
    'done': '整部剧完成',
    'failed': '一键跑完整部剧失败',
    'canceled': '已停止',
}

_ACTIVE = ('wait', 'ai', 'assets', 'shots', 'export', 'merge')


class SeriesOrch:
    """整部剧的编排调度器(按集排队, 逐集跑完整链路)。"""

    def __init__(self, store, orch, merge_start=None, log_fn=None, push_fn=None):
        self._sb = store
        self._orch = orch            # 单集编排器(StoryboardOrch)
        self._merge = merge_start    # callable(paths, name, mode) -> job dict
        self._log = log_fn or (lambda msg: None)
        self._push = push_fn or (lambda event, payload: None)
        self._lock = threading.RLock()
        self._thread = None
        self._cancel = False
        self._states = {}            # series_id -> 运行态
        self._poll = 3.0             # 轮询单集状态的间隔(秒; 测试里调小)

    # ══════════ 入口 ══════════
    def start(self, series_id, engine: str = 'doubao', account_key: str = '',
              auto_jy: bool = True, auto_merge: bool = True, gen_assets: bool = True,
              resolution: str = '', duration: int = 15, run_ai: bool = True,
              merge_series: bool = True) -> dict:
        with self._lock:
            sid = int(series_id or 0)
            if not sid:
                return {'ok': False, 'msg': '剧集不存在'}
            cur = self._states.get(sid) or self._load(sid)
            if cur and (cur.get('stage') or '') in _ACTIVE:
                return {'ok': False, 'msg': '这部剧已经在跑一键全流程了, 等它跑完或先停止'}
            eps = self._sb.series_episode_projects(sid)
            if not eps:
                return {'ok': False, 'msg': '这个剧集还没有集 · 先建集再跑'}
            # 2026-12-23(第三十二批): 跑之前先把整剧规格拉齐 —— 客户手动加的集
            # 可能比例不一样, 这里按剧集规格统一, 保证整部剧每一镜的规格一致
            spec = {}
            try:
                spec = self._sb.series_spec(sid) or {}
                self._sb.apply_series_spec(
                    sid, ratio=str(spec.get('ratio') or '') or None,
                    style=str(spec.get('style') or '') or None)
            except Exception as e:  # noqa: BLE001 对齐失败不拦客户跑
                self._log('整剧规格对齐失败(忽略): %s' % e)
            # 已经出片/有分镜的集也要跑(会跳过已完成的部分), 但一集都没内容的跳过
            state = {
                'series_id': sid,
                'series_name': str(self._sb.get_series(sid).get('name') or '剧集'),
                'stage': 'wait',
                'stage_cn': SERIES_STAGE_CN['wait'],
                'cur': -1,
                'total': len(eps),
                'done': 0,
                'failed': 0,
                'episodes': [{'id': int(e['id']), 'title': str(e.get('title') or ''),
                              'stage': 'pending', 'stage_cn': '待跑', 'status': 'pending',
                              'msg': '', 'shot_count': int(e.get('shot_count') or 0),
                              'done_count': int(e.get('done_count') or 0)}
                             for e in eps],
                'merged': False,
                'merge_job': '',
                'error': '',
                'started_at': int(time.time()),
                'updated_at': int(time.time()),
                'opts': {'engine': str(engine or 'doubao'),
                         'account_key': str(account_key or ''),
                         'auto_jy': bool(auto_jy),
                         'auto_merge': bool(auto_merge),
                         'gen_assets': bool(gen_assets),
                         'resolution': str(resolution or '') or str(
                             spec.get('resolution') or ''),
                         'duration': int(duration or 0) or int(
                             spec.get('duration') or 15),
                         'run_ai': bool(run_ai),
                         'merge_series': bool(merge_series)},
            }
            self._states[sid] = state
            self._save(state)
            self._cancel = False
            self._thread = threading.Thread(target=self._run, args=(sid,), daemon=True)
            self._thread.start()
            self._push('sb_event', {'event': 'series_orch_start', 'series_id': sid,
                                    'total': len(eps)})
            return {'ok': True, 'msg': '已开始一键跑完整部剧(共 %d 集)' % len(eps),
                    'data': {'total': len(eps)}}

    def cancel(self, series_id) -> dict:
        with self._lock:
            sid = int(series_id or 0)
            st = self._states.get(sid) or self._load(sid)
            if not st or (st.get('stage') or '') not in _ACTIVE:
                return {'ok': False, 'msg': '当前没有进行中的一键全流程'}
            self._cancel = True
            st['canceling'] = True
            self._save(st)
            self._log('整部剧一键全流程收到停止请求(剧集 #%d)' % sid)
            return {'ok': True, 'msg': '已请求停止, 正在跑的那一集跑完即止'}

    def status(self, series_id) -> dict:
        sid = int(series_id or 0)
        st = self._states.get(sid) or self._load(sid)
        if not st:
            return {'ok': True, 'data': {'stage': '', 'running': False, 'episodes': []}}
        running = (st.get('stage') or '') in _ACTIVE and self._thread \
            and self._thread.is_alive()
        # 线程死了但状态还写着在跑 → 说明上次运行被中断(如客户端退出), 老实说
        if (st.get('stage') or '') in _ACTIVE and not running:
            st['stage'] = 'failed'
            st['stage_cn'] = SERIES_STAGE_CN['failed']
            st['error'] = st.get('error') or '运行被中断(客户端退出或重启), 可以重新跑'
            st['running'] = False
            self._save(st)
        out = dict(st)
        out['running'] = running
        out['stage_cn'] = SERIES_STAGE_CN.get(st.get('stage') or '', st.get('stage_cn') or '')
        return {'ok': True, 'data': out}

    # ══════════ 内部 ══════════
    def _run(self, sid: int):
        try:
            eps = self._sb.series_episode_projects(sid)
            opts = (self._states.get(sid) or {}).get('opts') or {}
            for i, ep in enumerate(eps):
                if self._cancel:
                    break
                pid = int(ep['id'])
                # 每集开跑前再拉齐一次(客户中途改过剧集规格也能跟上)
                # ⚠ spec 是 start() 的局部变量, 这里(另一个方法)根本取不到 ——
                #   原来直接引用它, 一进循环就 NameError, "一键跑完整部剧"必崩。
                #   (2026-12-23 GitHub 构建 run#393 的构建闸门把它拦下来了。)
                #   这里自己拉一次剧集规格, 跟 start() 里那次对齐同一份口径。
                try:
                    _spec = self._sb.series_spec(sid) or {}
                    self._sb.apply_series_spec(
                        sid, ratio=str(_spec.get('ratio') or '') or None,
                        style=str(_spec.get('style') or '') or None)
                except Exception:  # noqa: BLE001
                    pass
                self._set_ep(sid, i, stage='ai', status='running')
                r = self._orch.start(
                    pid,
                    engine=opts.get('engine') or 'doubao',
                    account_key=opts.get('account_key') or '',
                    auto_jy=bool(opts.get('auto_jy', True)),
                    auto_merge=bool(opts.get('auto_merge', True)),
                    gen_assets=bool(opts.get('gen_assets', True)),
                    resolution=opts.get('resolution') or '',
                    duration=int(opts.get('duration') or 15),
                    run_ai=bool(opts.get('run_ai', True)),
                )
                if not r.get('ok'):
                    msg = str(r.get('msg') or '这一集启动失败')
                    self._set_ep(sid, i, stage='failed', status='failed', msg=msg)
                    self._bump(sid, failed=True)
                    continue      # 一集失败不阻断整剧, 继续下一集
                stage = ''
                while True:
                    if self._cancel:
                        try:
                            self._orch.cancel(pid)
                        except Exception:   # noqa: BLE001
                            pass
                        break
                    try:
                        st = self._orch.status(pid)
                        stage = str(st.get('stage') or '')
                    except Exception as e:   # noqa: BLE001
                        stage = ''
                        self._log('整部剧轮询单集状态异常: %s' % e)
                    self._set_ep(sid, i, stage=stage or 'wait')
                    if stage in ('done', 'failed', 'canceled'):
                        break
                    time.sleep(self._poll)
                if stage == 'done':
                    self._set_ep(sid, i, stage='done', status='done')
                    self._bump(sid, done=True)
                elif stage == 'canceled':
                    self._set_ep(sid, i, stage='canceled', status='canceled')
                    break
                else:
                    msg = '这一集跑失败'
                    try:
                        st = self._orch.status(pid)
                        msg = str(st.get('error') or msg)
                    except Exception:   # noqa: BLE001
                        pass
                    self._set_ep(sid, i, stage='failed', status='failed', msg=msg)
                    self._bump(sid, failed=True)
            # 全部跑完 → 整剧拼接
            if not self._cancel and opts.get('merge_series', True):
                self._set_stage(sid, 'merge')
                info = self._sb.series_videos(sid)
                vids = []
                for ep in (info.get('episodes') or []):
                    vids.extend(ep.get('videos') or [])
                if len(vids) >= 2 and self._merge:
                    try:
                        sr = self._sb.get_series(sid)
                        name = str(sr.get('name') or '整剧成片')
                        job = self._merge(vids, name=name, mode='auto')
                        with self._lock:
                            st = self._states.get(sid) or {}
                            st['merged'] = True
                            st['merge_job'] = str((job or {}).get('id') or '')
                            self._save(st)
                    except Exception as e:   # noqa: BLE001 拼接失败不抹掉已出片成果
                        self._log('整剧拼接失败: %s' % e)
                        with self._lock:
                            st = self._states.get(sid) or {}
                            st['error'] = '整剧拼接失败: %s' % e
                            self._save(st)
            if self._cancel:
                self._set_stage(sid, 'canceled')
            else:
                self._set_stage(sid, 'done')
            self._push('sb_event', {'event': 'series_orch_done', 'series_id': sid})
        except Exception as e:   # noqa: BLE001 兜底: 编排线程不能把异常甩出去
            self._log('整部剧一键全流程异常: %s' % e)
            with self._lock:
                st = self._states.get(sid) or {}
                st['stage'] = 'failed'
                st['stage_cn'] = SERIES_STAGE_CN['failed']
                st['error'] = str(e)[:200]
                self._save(st)
            self._push('sb_event', {'event': 'series_orch_failed', 'series_id': sid,
                                    'msg': str(e)[:200]})

    def _set_stage(self, sid: int, stage: str):
        with self._lock:
            st = self._states.get(sid) or self._load(sid)
            if not st:
                return
            st['stage'] = stage
            st['stage_cn'] = SERIES_STAGE_CN.get(stage, stage)
            st['updated_at'] = int(time.time())
            self._save(st)

    def _set_ep(self, sid: int, idx: int, stage: str = '', status: str = '', msg: str = ''):
        with self._lock:
            st = self._states.get(sid) or self._load(sid)
            if not st:
                return
            eps = st.get('episodes') or []
            if 0 <= idx < len(eps):
                e = eps[idx]
                if stage:
                    e['stage'] = stage
                    e['stage_cn'] = SERIES_STAGE_CN.get(stage, stage)
                if status:
                    e['status'] = status
                if msg:
                    e['msg'] = msg[:200]
                st['cur'] = idx
            if stage in _ACTIVE:
                st['stage'] = stage
                st['stage_cn'] = SERIES_STAGE_CN.get(stage, stage)
            st['updated_at'] = int(time.time())
            self._save(st)

    def _bump(self, sid: int, done: bool = False, failed: bool = False):
        with self._lock:
            st = self._states.get(sid) or self._load(sid)
            if not st:
                return
            if done:
                st['done'] = int(st.get('done') or 0) + 1
            if failed:
                st['failed'] = int(st.get('failed') or 0) + 1
            st['updated_at'] = int(time.time())
            self._save(st)

    # ══════════ 持久化(客户端退出后还能看到上次跑到哪) ══════════
    def _load(self, sid: int) -> dict:
        try:
            raw = self._sb.load_series_orch(sid)
        except Exception:   # noqa: BLE001
            raw = ''
        if not raw:
            return {}
        try:
            st = json.loads(raw)
            return st if isinstance(st, dict) else {}
        except Exception:   # noqa: BLE001
            return {}

    def _save(self, st: dict):
        try:
            self._sb.save_series_orch(int(st.get('series_id') or 0), st)
        except Exception as e:   # noqa: BLE001 持久化失败不阻断编排
            self._log('整部剧编排状态落库失败: %s' % e)

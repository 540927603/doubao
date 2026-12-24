# -*- coding: utf-8 -*-
"""短剧/漫剧四步流水线编排器(md_* 接口, 2026-12-24)。

四步链路(状态全部落 md_* 表, 队列终态回调 on_task_finish 按库推进):
  Step1 全剧资产: 豆包 chat 云端归纳 roles/scenes/props → 资产参考图
        (doubao 通道 queue=image / 云端 ai_image, 主图 t2i 价、变体 i2i 价)
  Step2 分镜:    豆包 chat 逐批产出 15 秒固定分镜 JSON → parse_storyboard_json 落库
  Step3 逐镜:    12 引擎(md_prompts.ENGINES)按镜头派发视频任务, 链式推进
        (一段/一批 chat 或镜头视频完成 → 回调派下一批, stop 旗标即停)
  Step4 拼接:    本机 ffmpeg concat 列表成片(进度解析 + 时长校验 + 原子落盘)

设计原则(script_orch 同款): 编排器只在终态回调里推进; md_token 防旧任务迟到
干扰新项目; 队列 cancel 不触发 on_finish → 主动 cancel 后由编排器自结算。
"""
import json
import os
import subprocess
import threading
import time

from . import paths
from . import rb_h3
from .md_store import (MangaStudioStore, split_chapters, compose_raw_text,
                       split_asset_segments, parse_script_file)
from .md_prompts import (ENGINES, ENGINE_MAP, SHOT_DURATION,
                         compile_shot_prompt, build_asset_image_prompt,
                         build_doubao_asset_instruction,
                         build_doubao_sb_instruction,
                         parse_storyboard_json, parse_assets_json,
                         extract_json_obj, clean_style_prompt)
# 2026-12-25(第五十批): md_assets → lib_assets 单向同步(资产图沉淀进全局素材库)
from .md_lib_sync import MdLibSync

ASSET_IMG_TIMEOUT_S = 1800      # 单张资产图链式等待兜底超时
SB_CHAT_TIMEOUT_S = 600         # 分镜 chat 单批超时
MERGE_POLL_S = 1.0              # 拼接进度轮询间隔
VOICE_EXTS = ('.mp3', '.wav', '.m4a', '.aac', '.ogg', '.flac')


class MdOrch:
    """短剧/漫剧编排器: 对外提供 bridge md_* 调用面, 对内监听队列终态推进。"""

    def __init__(self, db_file: str, queue, bridge, log_fn=None, push_fn=None):
        self.store = MangaStudioStore(db_file, log_fn=log_fn)
        self._queue = queue
        self._bridge = bridge            # 借 _membership_gate/power_summary/doubao_accounts
        self._log = log_fn or (lambda msg: print('[md] %s' % msg, flush=True))
        self._push = push_fn or (lambda ev, data: None)
        # 运行态: {pid: {'mode','stop':Event,'token','charged','failed','cur_task'}}
        self._asset_runs = {}
        self._sb_runs = {}
        self._video_runs = {}
        self._runs_lock = threading.RLock()
        self._merge_threads = {}         # {pid: {'stop':Event,'proc':Popen}}
        # 2026-12-25(第五十批): md_assets → lib_assets 单向同步(全局素材库 work_kind='manga')
        self._lib_sync = MdLibSync(db_file, paths.data_dir('library'), log_fn=log_fn)
        self.store.recover_on_boot()

    # ══════════ 小工具 ══════════
    def _emit(self, pid: int, kind: str, extra: dict = None):
        try:
            data = {'pid': int(pid), 'kind': kind}
            if extra:
                data.update(extra)
            self._push('md_event', data)
        except Exception as e:  # noqa: BLE001 推送失败不影响流程
            self._log('md_event 推送异常(忽略): %s' % e)

    @staticmethod
    def _run_state(runs: dict, pid: int, mode: str) -> dict:
        return runs.setdefault(int(pid or 0), {
            'mode': mode, 'stop': threading.Event(), 'token': '',
            'charged': 0.0, 'failed': 0, 'cur_task': 0})

    @staticmethod
    def _jload(s, default=None):
        if isinstance(s, dict):
            return s
        try:
            return json.loads(s) if s else (default if default is not None else {})
        except Exception:  # noqa: BLE001
            return default if default is not None else {}

    def _project_engine_cfg(self, pid: int) -> dict:
        try:
            p = self.store.get_project(int(pid))
            return self._jload(p.get('engine_json'), {})
        except Exception:  # noqa: BLE001
            return {}

    def _assets_dir(self, pid: int) -> str:
        return paths.data_dir(os.path.join('md', str(int(pid)), 'assets'))

    def _shots_dir(self, pid: int) -> str:
        return os.path.join(paths.downloads_dir(), 'md', str(int(pid)), 'shots')

    def _merge_dir(self, pid: int) -> str:
        return os.path.join(paths.downloads_dir(), 'md', str(int(pid)), 'merge')

    @staticmethod
    def _ok(data=None) -> dict:
        return {'ok': True, 'data': data if data is not None else {}}

    # ── 会员/算力地图(启动 Step1/Step3 前取一次, 派发时查缺) ──
    def _power_types(self) -> dict:
        try:
            r = self._bridge.power_summary()
            types = (r.get('data') or {}).get('types') or []
            return {str(t.get('key')): t for t in types if t.get('key')}
        except Exception as e:  # noqa: BLE001 算力接口异常不拦链路
            self._log('power_summary 拉取失败(忽略): %s' % e)
            return {}

    def _voice_samples_map(self, pid: int) -> dict:
        """{角色名或别名: 音频绝对路径}, 供 compile_shot_prompt 选配音样。"""
        out = {}
        try:
            for a in self.store.list_assets(int(pid)):
                if str(a.get('kind') or '') != 'role':
                    continue
                sample = str(a.get('voice_sample') or '').strip()
                if not sample or not os.path.isfile(sample):
                    continue
                names = [str(a.get('name') or '')] + self._jload(a.get('aliases_json'), [])
                for n in names:
                    n = str(n or '').strip()
                    if n and n not in out:
                        out[n] = sample
        except Exception as e:  # noqa: BLE001
            self._log('配音样映射失败(忽略): %s' % e)
        return out

    def _eff_style_prompt(self, project: dict, subtitle_on: bool = True) -> str:
        six = str(project.get('ratio') or '9:16') == '9:16'
        return clean_style_prompt(project, six=six, subtitle_on=subtitle_on)

    def _assets_brief(self, pid: int) -> list:
        """已知资产简表(云端归纳时做 known_json, 避免重复归纳)。"""
        brief = []
        for a in self.store.list_assets(int(pid)):
            brief.append({'kind': a.get('kind'), 'name': a.get('name'),
                          'need_image': 1 if a.get('need_image') else 0})
        return brief

    # ══════════ 项目 CRUD 与总览 ══════════
    def md_overview(self) -> dict:
        projects = []
        for p in self.store.list_projects(include_raw=False):
            pid = int(p.get('id') or 0)
            try:
                shots = self.store.list_shots(pid)
                done = sum(1 for s in shots if s.get('active_video'))
            except Exception:  # noqa: BLE001
                shots, done = [], 0
            try:
                assets = self.store.list_assets(pid)
            except Exception:  # noqa: BLE001
                assets = []
            projects.append({
                'id': pid, 'title': p.get('title'), 'source_type': p.get('source_type'),
                'source_novel_id': p.get('source_novel_id'), 'style_key': p.get('style_key'),
                'ratio': p.get('ratio'), 'created_at': p.get('created_at'),
                'updated_at': p.get('updated_at'),
                'chapters': len(self.store.list_chapters(pid)),
                'assets': len(assets),
                'assets_need_image': sum(1 for a in assets if a.get('need_image')),
                'shots': len(shots), 'shots_done': done,
                'running': self._running_kinds(pid),
            })
        return {'projects': projects, 'engines': [
            {k: e.get(k) for k in ('key', 'label', 'group', 'queue_type', 'power_mode',
                                   'power_key', 'max_images', 'max_audios', 'max_videos',
                                   'supports_audio', 'ratios', 'fixed_sec', 'eff_seconds',
                                   'need_doubao', 'need_membership', 'need_rb', 'note')}
            for e in ENGINES]}

    def _running_kinds(self, pid: int) -> list:
        kinds = []
        with self._runs_lock:
            if int(pid or 0) in self._asset_runs:
                kinds.append('assets')
            if int(pid or 0) in self._sb_runs:
                kinds.append('storyboard')
        return kinds

    def md_project_create(self, title: str, text: str = '', novel_id: int = 0,
                          style_key: str = 'real', style_prompt: str = '',
                          ratio: str = '9:16', chapter_ids=None) -> dict:
        title = str(title or '').strip()[:80]
        novel_id = int(novel_id or 0)
        chapters = []
        if novel_id:
            try:
                for ch in self._bridge._novel.store.list_chapters(novel_id):
                    content = str(ch.get('content') or '').strip()
                    if not content:
                        continue
                    chapters.append({'title': str(ch.get('title') or ('第%s章' % ch.get('no'))),
                                     'content': content, 'no': ch.get('no')})
            except Exception as e:  # noqa: BLE001
                raise ValueError('读取小说章节失败: %s' % e)
            if not chapters:
                raise ValueError('该小说没有可用章节正文')
            source_type = 'novel'
        else:
            text = str(text or '').strip()
            if not text:
                raise ValueError('请填写或粘贴剧本正文')
            chapters = split_chapters(text)
            if not chapters:
                chapters = [{'title': '正文', 'content': text}]
            source_type = 'script'
        if len(chapters) > 120:
            raise ValueError('章节过多(>%d), 请精简或拆分文本' % 120)
        pid = self.store.create_project(
            title or '未命名漫剧', source_type, chapters,
            style_key=str(style_key or 'real'), style_prompt=str(style_prompt or ''),
            ratio='16:9' if str(ratio) == '16:9' else '9:16',
            source_novel_id=novel_id, chapter_ids=chapter_ids)
        self._log('漫剧项目 #%d 已创建(%s, %d 章)' % (pid, source_type, len(chapters)))
        return {'pid': pid, 'chapters': len(chapters)}

    def md_project_create_file(self, path: str, title: str = '',
                               style_key: str = 'real', style_prompt: str = '',
                               ratio: str = '9:16') -> dict:
        path = str(path or '').strip()
        if not path or not os.path.isfile(path):
            raise ValueError('文件不存在: %s' % path)
        parsed = parse_script_file(path)
        text = str(parsed.get('text') or '').strip()
        if not text:
            raise ValueError('文件无可识别正文: %s' % os.path.basename(path))
        if not title:
            title = os.path.splitext(os.path.basename(path))[0][:60]
        chapters = split_chapters(text) or [{'title': '正文', 'content': text}]
        pid = self.store.create_project(
            title, 'script', chapters, style_key=str(style_key or 'real'),
            style_prompt=str(style_prompt or ''),
            ratio='16:9' if str(ratio) == '16:9' else '9:16')
        self._log('漫剧项目 #%d 已由文件创建(%d 章)' % (pid, len(chapters)))
        return {'pid': pid, 'chapters': len(chapters)}

    def md_project_detail(self, pid: int) -> dict:
        p = self.store.get_project(int(pid or 0))
        if not p:
            raise ValueError('项目不存在')
        p.pop('raw_text', None)
        p.pop('engine_json', None)
        return {'project': p,
                'chapters': self.store.list_chapters(int(pid)),
                'batches': self.store.list_batches(int(pid)),
                'shots': self.store.list_shots(int(pid)),
                'assets': self.store.list_assets(int(pid)),
                'merge_history': self.store.list_merge_history(int(pid))}

    def md_project_update(self, pid: int, **kw) -> dict:
        fields = {k: v for k, v in kw.items()
                  if k in ('title', 'style_key', 'style_prompt', 'ratio')}
        if not fields:
            raise ValueError('无可更新字段')
        if 'ratio' in fields:
            fields['ratio'] = '16:9' if str(fields['ratio']) == '16:9' else '9:16'
        self.store.update_project(int(pid or 0), **fields)
        return {'pid': int(pid or 0)}

    def md_project_delete(self, pid: int) -> dict:
        pid = int(pid or 0)
        with self._runs_lock:
            for runs in (self._asset_runs, self._sb_runs):
                st = runs.get(pid)
                if st:
                    st['stop'].set()
                    tid = int(st.get('cur_task') or 0)
                    if tid:
                        try:
                            self._queue.cancel(tid)
                        except Exception:  # noqa: BLE001
                            pass
                    runs.pop(pid, None)
        self.store.delete_project(pid)
        self._log('漫剧项目 #%d 已删除' % pid)
        return {'pid': pid}

    # ══════════ Step1 全剧资产 ══════════
    # 2026-12-25(第五十批): 资产同步到全局素材库(md_assets → lib_assets, work_kind='manga')
    def md_assets_lib_sync(self, pid: int) -> dict:
        """把工作台资产的设定/参考图同步进全局素材库(跨项目可复用)。"""
        pid = int(pid or 0)
        p = self.store.get_project(pid)
        if not p:
            raise ValueError('项目不存在')
        return self._lib_sync.sync_project(pid, str(p.get('title') or ''))

    def _sync_lib_assets(self, pid: int) -> None:
        """资产步骤收尾 → 同步进全局素材库(失败只记日志, 不打断主链路)。"""
        try:
            r = self._lib_sync.sync_project(
                int(pid or 0),
                str((self.store.get_project(int(pid or 0)) or {}).get('title') or ''))
            self._log('项目 #%d 资产已同步到全局素材库(%s 条)'
                      % (int(pid or 0), (r or {}).get('synced')))
        except Exception as e:  # noqa: BLE001 同步失败不影响主线
            self._log('项目 #%d 资产同步素材库失败: %s' % (int(pid or 0), e))

    def md_assets_start(self, pid: int, mode: str = 'cloud', opts: dict = None) -> dict:
        """全剧资产归纳: cloud=服务端 md/assets 按段归纳; doubao=本机豆包 chat 归纳。"""
        pid = int(pid or 0)
        p = self.store.get_project(pid)
        if not p:
            raise ValueError('项目不存在')
        mode = 'doubao' if str(mode) == 'doubao' else 'cloud'
        with self._runs_lock:
            if pid in self._asset_runs:
                raise ValueError('资产归纳已在进行中, 请先停止或等待完成')
            st = self._run_state(self._asset_runs, pid, mode)
            st['stop'].clear()
            st['charged'] = 0.0
            st['failed'] = 0
            st['token'] = 'mda%d_%d' % (pid, int(time.time() * 1000) % 100000)
        segs = split_asset_segments(str(p.get('raw_text') or ''))
        if not segs:
            with self._runs_lock:
                self._asset_runs.pop(pid, None)
            raise ValueError('全剧正文为空, 请先在项目里补充章节内容')
        if mode == 'cloud':
            deny = self._bridge._membership_gate('md_cloud')
            if deny:
                with self._runs_lock:
                    self._asset_runs.pop(pid, None)
                raise ValueError(deny)
            threading.Thread(target=self._assets_cloud_worker, args=(pid, segs, st),
                             daemon=True).start()
        else:
            deny = self._bridge._membership_gate('chat')
            if deny:
                with self._runs_lock:
                    self._asset_runs.pop(pid, None)
                raise ValueError(deny)
            st['segs'] = segs
            st['seg_idx'] = 0
            self._assets_chat_dispatch(pid, st)
        self._emit(pid, 'assets_started', {'mode': mode, 'segments': len(segs)})
        return {'pid': pid, 'mode': mode, 'segments': len(segs)}

    def _assets_cloud_worker(self, pid: int, segs: list, st: dict):
        """服务端归纳 daemon: 逐段调 md/assets, 每段落库后停 2.2s 防打爆。"""
        known = self._assets_brief(pid)
        try:
            for i, seg in enumerate(segs):
                if st['stop'].is_set():
                    self._emit(pid, 'assets_stopped', {'seg_idx': i, 'total': len(segs)})
                    return
                payload = {'text': seg, 'known_json': json.dumps(known, ensure_ascii=False)}
                ret = self._bridge._api.md_assets(payload)
                data = ret or {}
                charged = float(data.get('charged') or 0)
                st['charged'] += charged
                self._apply_cloud_assets(pid, data, source='cloud')
                known = self._assets_brief(pid)
                self._emit(pid, 'assets_progress', {
                    'seg_idx': i + 1, 'total': len(segs),
                    'charged': round(st['charged'], 4),
                    'assets': len(self.store.list_assets(pid))})
                if i + 1 < len(segs):
                    if st['stop'].wait(2.2):
                        self._emit(pid, 'assets_stopped', {'seg_idx': i + 1, 'total': len(segs)})
                        return
            self._emit(pid, 'assets_done', {
                'charged': round(st['charged'], 4),
                'assets': len(self.store.list_assets(pid))})
            self._log('项目 #%d 资产归纳完成(%d 段, 扣算力 %.2f)' % (pid, len(segs), st['charged']))
            self._sync_lib_assets(pid)     # 2026-12-25: 归纳完自动沉淀进全局素材库
        except Exception as e:  # noqa: BLE001 段失败中断链路(服务端已退款的段不计费)
            st['failed'] += 1
            self._log('项目 #%d 资产归纳失败: %s' % (pid, e))
            self._emit(pid, 'assets_error', {'msg': str(e)[:300],
                                             'charged': round(st['charged'], 4)})
        finally:
            with self._runs_lock:
                self._asset_runs.pop(pid, None)

    def _apply_cloud_assets(self, pid: int, data: dict, source: str = 'cloud'):
        """md/assets 返回 {roles,scenes,props} → 落库; 场景/道具默认不出图。"""
        for kind in ('role', 'scene', 'prop'):
            for item in (data.get(kind + 's') or []):
                if not isinstance(item, dict):
                    continue
                name = str(item.get('name') or '').strip()
                if not name:
                    continue
                aid = self.store.upsert_asset(
                    pid, kind, name,
                    aliases=item.get('aliases') or [],
                    voice_desc=str(item.get('voice_desc') or item.get('voice') or ''),
                    appearance=str(item.get('appearance') or ''),
                    source=source)
                if not aid:
                    continue
                need = int(item.get('need_image', 1 if kind == 'role' else 0))
                self.store.update_asset(aid, need_image=1 if need else 0,
                                        extra_note=str(item.get('note') or ''))

    # ── 豆包归纳链式派发 ──
    def _assets_chat_dispatch(self, pid: int, st: dict):
        """派下一段豆包归纳 chat; 全段完成 emit assets_done。"""
        segs = st.get('segs') or []
        idx = int(st.get('seg_idx') or 0)
        if st['stop'].is_set() or idx >= len(segs):
            if idx >= len(segs):
                self._emit(pid, 'assets_done', {'assets': len(self.store.list_assets(pid))})
                self._sync_lib_assets(pid)     # 2026-12-25: 归纳完自动沉淀进全局素材库
            with self._runs_lock:
                self._asset_runs.pop(pid, None)
            return
        known = self.store.list_assets(pid)
        instruction = build_doubao_asset_instruction(
            segs[idx], known, str(self.store.get_project(pid).get('ratio') or '9:16'))
        params = {'md_role': 'md_assets_chat', 'md_pid': pid, 'md_seg_idx': idx,
                  'md_token': st['token'], 'md_attempt': 0, 'agent_continue': 3,
                  'timeout_s': 600, 'dest_dir': self._assets_dir(pid)}
        tid = self._queue.add_task('chat', instruction, '', params)
        st['seg_idx'] = idx + 1
        st['cur_task'] = tid
        self._emit(pid, 'assets_progress', {'seg_idx': idx + 1, 'total': len(segs)})
        self._log('项目 #%d 豆包归纳第 %d/%d 段 → 任务 #%d' % (pid, idx + 1, len(segs), tid))

    def _on_assets_chat_done(self, task: dict, st: dict, ok: bool):
        """豆包归纳 chat 终态: 成功解析落库并派下一段; 失败记 error 继续下一段。"""
        pid = int(st.get('mode_pid') or task['params'].get('md_pid') or 0)
        if ok:
            result = task.get('result') or {}
            try:
                result = json.loads(result) if isinstance(result, str) else result
            except Exception:  # noqa: BLE001
                result = {}
            text = str(result.get('text') or result.get('lastText') or '')
            data = parse_assets_json(text)
            if data.get('roles') or data.get('scenes') or data.get('props'):
                self._apply_cloud_assets(pid, data, source='doubao')
                self._emit(pid, 'assets_progress', {
                    'seg_idx': int(task['params'].get('md_seg_idx') or 0) + 1,
                    'total': len(st.get('segs') or []),
                    'assets': len(self.store.list_assets(pid))})
            else:
                st['failed'] += 1
                self._emit(pid, 'assets_error', {'msg': '第%d段归纳解析为空' % (
                    int(task['params'].get('md_seg_idx') or 0) + 1)})
        else:
            st['failed'] += 1
            self._emit(pid, 'assets_error', {
                'msg': str(task.get('error') or '归纳任务失败')[:300]})
        with self._runs_lock:
            cur = st.pop('cur_task', 0) or 0
        self._assets_chat_dispatch(pid, st)

    def md_assets_stop(self, pid: int) -> dict:
        pid = int(pid or 0)
        with self._runs_lock:
            st = self._asset_runs.pop(pid, None)
        if not st:
            return {'pid': pid, 'stopped': False}
        st['stop'].set()
        tid = int(st.pop('cur_task', 0) or 0)
        if tid:
            try:
                self._queue.cancel(tid)
            except Exception:  # noqa: BLE001
                pass
        self._emit(pid, 'assets_stopped', {})
        self._log('项目 #%d 资产归纳已停止' % pid)
        return {'pid': pid, 'stopped': True}

    # ── 资产参考图(链式: 每张完成回调派下一张) ──
    def md_assets_img_start(self, pid: int, engine: str = 'cloud', opts: dict = None) -> dict:
        """给 need_image=1 且无主图的资产出图; 主图 t2i, 变体 i2i(带主图参考)。"""
        pid = int(pid or 0)
        if not self.store.get_project(pid):
            raise ValueError('项目不存在')
        engine = 'doubao' if str(engine) == 'doubao' else 'cloud'
        opts = dict(opts or {})
        with self._runs_lock:
            if pid in self._asset_runs:
                raise ValueError('资产任务已在进行中, 请先停止')
            st = self._run_state(self._asset_runs, pid, 'img_' + engine)
            st['stop'].clear()
            st['token'] = 'mdi%d_%d' % (pid, int(time.time() * 1000) % 100000)
        n = self._dispatch_asset_img(pid, st, engine, opts)
        if not n:
            with self._runs_lock:
                self._asset_runs.pop(pid, None)
            return {'pid': pid, 'queued': 0, 'msg': '没有待出图资产(全部有主图)'}
        self._emit(pid, 'asset_img_started', {'engine': engine, 'queued': n})
        return {'pid': pid, 'queued': n, 'engine': engine}

    def _pick_asset_img_job(self, pid: int) -> dict:
        """扫库挑下一个出图对象: 无主图资产优先, 其次无图变体。返回
        {'asset':...,'variant':...} 或空。"""
        assets = self.store.list_assets(pid)
        for a in assets:
            if not a.get('need_image'):
                continue
            if str(a.get('status') or '') == 'generating' or int(a.get('task_id') or 0):
                continue
            if not str(a.get('image_path') or ''):
                return {'asset': a, 'variant': None}
        for a in assets:
            if not str(a.get('image_path') or ''):
                continue
            for v in (a.get('variants') or []):
                if str(v.get('image_path') or '') or int(v.get('task_id') or 0):
                    continue
                return {'asset': a, 'variant': v}
        return {}

    def _dispatch_asset_img(self, pid: int, st: dict, engine: str, opts: dict) -> int:
        """派下一张资产图; 返回入队张数(0=全完成)。"""
        job = self._pick_asset_img_job(pid)
        if not job:
            return 0
        asset, variant = job['asset'], job['variant']
        project = self.store.get_project(pid)
        style = self._eff_style_prompt(project, subtitle_on=bool(opts.get('subtitle', 1)))
        ratio = '16:9' if str(asset.get('kind') or '') == 'scene' \
            else str(project.get('ratio') or '9:16')
        prompt = build_asset_image_prompt(asset, variant, style_prompt=style, ratio=ratio)
        dest_dir = self._assets_dir(pid)
        os.makedirs(dest_dir, exist_ok=True)
        if engine == 'doubao':
            params = {'md_role': 'md_asset_img', 'md_pid': pid, 'md_token': st['token'],
                      'md_asset_id': int(asset['id']), 'md_variant_id': int(variant['id']) if variant else 0,
                      'ratio': ratio, 'dest_dir': dest_dir}
            if variant:
                params['ref_images'] = [asset['image_path']]
            tid = self._queue.add_task('image', prompt, '', params)
        else:
            deny = self._bridge._membership_gate('ai_image')
            if deny:
                self._emit(pid, 'asset_img_blocked', {'msg': deny})
                return 0
            params = {'md_role': 'md_asset_img', 'md_pid': pid, 'md_token': st['token'],
                      'md_asset_id': int(asset['id']), 'md_variant_id': int(variant['id']) if variant else 0,
                      'aspect_ratio': ratio, 'dest_dir': dest_dir}
            if variant:
                params['ref_images'] = [asset['image_path']]
            tid = self._queue.add_task('ai_image', prompt, '', params)
        if variant:
            self.store.update_variant(int(variant['id']), task_id=tid, status='generating')
        else:
            self.store.update_asset(int(asset['id']), task_id=tid, status='generating')
        st['cur_task'] = tid
        self._log('项目 #%d 资产 @%s%s 参考图 → 任务 #%d (%s)' % (
            pid, asset.get('name'), '·变体' + str(variant.get('name')) if variant else '',
            tid, engine))
        return 1

    def _on_asset_img_done(self, task: dict, st: dict, ok: bool):
        """资产图终态: 落盘路径回写 → 派下一张; 队尾 emit done。"""
        params = self._jload(task.get('params'), {})
        pid = int(params.get('md_pid') or 0)
        aid = int(params.get('md_asset_id') or 0)
        vid = int(params.get('md_variant_id') or 0)
        engine = 'doubao' if str(st.get('mode') or '').endswith('doubao') else 'cloud'
        opts = {}
        result = task.get('result') or {}
        try:
            result = json.loads(result) if isinstance(result, str) else result
        except Exception:  # noqa: BLE001
            result = {}
        files = [str(f) for f in (result.get('files') or []) if str(f or '').strip()]
        img = files[0] if files else ''
        if ok and img and os.path.isfile(img):
            if vid:
                self.store.update_variant(vid, image_path=img, image_source=engine,
                                          task_id=0, status='done')
            else:
                self.store.update_asset(aid, image_path=img, image_source=engine,
                                        task_id=0, status='done')
            self._emit(pid, 'asset_img_done', {'asset_id': aid, 'variant_id': vid,
                                               'image_path': img})
        else:
            if vid:
                self.store.update_variant(vid, task_id=0, status='failed',
                                          error=str(task.get('error') or '出图失败')[:300])
            else:
                self.store.update_asset(aid, task_id=0, status='failed',
                                        error=str(task.get('error') or '出图失败')[:300])
            st['failed'] += 1
            self._emit(pid, 'asset_img_error', {'asset_id': aid, 'variant_id': vid,
                                                'msg': str(task.get('error') or '出图失败')[:200]})
        with self._runs_lock:
            st.pop('cur_task', 0)
        if st['stop'].is_set():
            self._emit(pid, 'asset_img_stopped', {})
            with self._runs_lock:
                self._asset_runs.pop(pid, None)
            return
        n = self._dispatch_asset_img(pid, st, engine, opts)
        if not n:
            self._emit(pid, 'asset_img_done_all', {
                'failed': st.get('failed', 0)})
            self._log('项目 #%d 资产参考图全部完成(失败 %d)' % (pid, st.get('failed', 0)))
            self._sync_lib_assets(pid)     # 2026-12-25: 参考图出完再同步一次(图入库)
            with self._runs_lock:
                self._asset_runs.pop(pid, None)

    def md_assets_img_stop(self, pid: int) -> dict:
        pid = int(pid or 0)
        with self._runs_lock:
            st = self._asset_runs.pop(pid, None)
        if not st:
            return {'pid': pid, 'stopped': False}
        st['stop'].set()
        tid = int(st.pop('cur_task', 0) or 0)
        if tid:
            try:
                row = self._queue.get(tid) or {}
                params = self._jload(row.get('params'), {})
                aid = int(params.get('md_asset_id') or 0)
                vid = int(params.get('md_variant_id') or 0)
                self._queue.cancel(tid)
                if vid:
                    self.store.update_variant(vid, task_id=0, status='canceled')
                elif aid:
                    self.store.update_asset(aid, task_id=0, status='canceled')
            except Exception:  # noqa: BLE001
                pass
        self._emit(pid, 'asset_img_stopped', {})
        return {'pid': pid, 'stopped': True}

    def md_asset_set_image(self, pid: int, aid: int, vid: int = 0, image_path: str = '') -> dict:
        """手动指定资产/变体参考图(用户从本机选图)。"""
        image_path = str(image_path or '').strip()
        if not image_path or not os.path.isfile(image_path):
            raise ValueError('图片文件不存在: %s' % image_path)
        if int(vid or 0):
            self.store.update_variant(int(vid), image_path=image_path, image_source='manual',
                                      task_id=0, status='done')
        else:
            self.store.update_asset(int(aid or 0), image_path=image_path,
                                    image_source='manual', task_id=0, status='done')
        return {'asset_id': int(aid or 0), 'variant_id': int(vid or 0), 'image_path': image_path}

    def md_asset_need_image(self, aid: int, need: bool) -> dict:
        self.store.update_asset(int(aid or 0), need_image=1 if need else 0)
        return {'asset_id': int(aid or 0), 'need_image': 1 if need else 0}

    # ══════════ Step2 固定 15 秒分镜 ══════════
    SB_SUMMARY_KEY = 'md_sb_summary_%d'

    def md_storyboard_start(self, pid: int, mode: str = 'cloud', opts: dict = None) -> dict:
        """拆分镜: cloud=服务端 md/storyboard 逐批; doubao=本机豆包 chat 链式逐批。"""
        pid = int(pid or 0)
        if not self.store.get_project(pid):
            raise ValueError('项目不存在')
        mode = 'doubao' if str(mode) == 'doubao' else 'cloud'
        batches = self.store.build_batches(pid)
        pending = [b for b in batches if str(b.get('status') or '') in ('pending', 'failed')]
        if not pending:
            raise ValueError('分镜批次已全部生成(如需重拆请先重置批次)')
        with self._runs_lock:
            if pid in self._sb_runs:
                raise ValueError('拆分镜已在进行中, 请先停止或等待完成')
            st = self._run_state(self._sb_runs, pid, 'sb_' + mode)
            st['stop'].clear()
            st['charged'] = 0.0
            st['failed'] = 0
            st['token'] = 'mds%d_%d' % (pid, int(time.time() * 1000) % 100000)
        if mode == 'cloud':
            deny = self._bridge._membership_gate('md_cloud')
            if deny:
                with self._runs_lock:
                    self._sb_runs.pop(pid, None)
                raise ValueError(deny)
            threading.Thread(target=self._sb_cloud_worker, args=(pid, st),
                             daemon=True).start()
        else:
            deny = self._bridge._membership_gate('chat')
            if deny:
                with self._runs_lock:
                    self._sb_runs.pop(pid, None)
                raise ValueError(deny)
            self._sb_chat_dispatch(pid, st)
        self._emit(pid, 'sb_started', {'mode': mode, 'pending': len(pending)})
        return {'pid': pid, 'mode': mode, 'pending': len(pending)}

    def _sb_payload_base(self, pid: int, batch: dict) -> dict:
        """云端/豆包共用的分镜上下文: 资产名录 + 滚动摘要 + 末镜收尾。"""
        project = self.store.get_project(pid)
        assets = self.store.list_assets(pid)
        brief = [{'kind': a.get('kind'), 'name': a.get('name'),
                  'appearance': str(a.get('appearance') or '')[:120],
                  'voice_desc': str(a.get('voice_desc') or '')[:60],
                  'has_image': 1 if a.get('image_path') else 0}
                 for a in assets]
        shots = self.store.list_shots(pid)
        last = shots[-1] if shots else {}
        return {
            'script_text': str(batch.get('text') or ''),
            'style_prompt': self._eff_style_prompt(project, subtitle_on=bool(project.get('subtitle_enabled', 1))),
            'ratio': str(project.get('ratio') or '9:16'),
            'assets': brief,
            'pre_summary': str(self.store.kv_get(self.SB_SUMMARY_KEY % pid, '') or '')[:1500],
            'last_ending': str(last.get('end_state') or '')[:300],
            'last_shots': [{k: last.get(k) for k in ('title', 'summary', 'end_state')} if last else {},
                           {}, {}][:1 if last else 0],
        }

    def _sb_cloud_worker(self, pid: int, st: dict):
        try:
            while True:
                if st['stop'].is_set():
                    self._emit(pid, 'sb_stopped', {'charged': round(st['charged'], 4)})
                    return
                batch = self.store.next_pending_batch(pid)
                if not batch:
                    break
                self.store.update_batch(batch['id'], status='running')
                payload = self._sb_payload_base(pid, batch)
                payload['retry_fix'] = False
                ret = self._bridge._api.md_storyboard(payload)
                data = ret or {}
                charged = float(data.get('charged') or 0)
                st['charged'] += charged
                n = self._apply_storyboard_result(pid, batch, data)
                self.store.update_batch(batch['id'], status='done', shot_count=n,
                                        charged=charged)
                self._emit(pid, 'sb_progress', {
                    'batch_no': batch.get('batch_no'), 'shot_count': n,
                    'charged': round(st['charged'], 4),
                    'shots': len(self.store.list_shots(pid))})
                if st['stop'].wait(2.2):
                    self._emit(pid, 'sb_stopped', {'charged': round(st['charged'], 4)})
                    return
            self._emit(pid, 'sb_done', {
                'charged': round(st['charged'], 4),
                'shots': len(self.store.list_shots(pid))})
            self._log('项目 #%d 分镜拆解完成(扣算力 %.2f)' % (pid, st['charged']))
        except Exception as e:  # noqa: BLE001
            err = str(e)[:300]
            # pending/failed 之外, 正卡在 running 的批也要复位, 否则永远卡死
            stuck = [b for b in self.store.list_batches(pid)
                     if str(b.get('status') or '') == 'running']
            if not stuck:
                nxt = self.store.next_pending_batch(pid)
                stuck = [nxt] if nxt else []
            for b in stuck:
                try:
                    self.store.update_batch(b['id'], status='failed', error=err)
                except Exception:  # noqa: BLE001
                    pass
            st['failed'] += 1
            self._log('项目 #%d 分镜拆解失败: %s' % (pid, e))
            self._emit(pid, 'sb_error', {'msg': err,
                                         'charged': round(st['charged'], 4)})
        finally:
            with self._runs_lock:
                self._sb_runs.pop(pid, None)

    def _apply_storyboard_result(self, pid: int, batch: dict, data: dict) -> int:
        """shots/summary_update/new_assets 落库(cloud dict 与豆包解析结果通用)。"""
        n = 0
        for s in (data.get('shots') or []):
            if not isinstance(s, dict):
                continue
            d = self.store.normalize_shot_data(s)
            if not (str(d.get('summary') or '') or str(d.get('visual_desc') or '')
                    or d.get('dialogues')):
                continue
            self.store.add_shot(pid, d, batch_id=int(batch.get('id') or 0))
            n += 1
        su = str(data.get('summary_update') or '').strip()
        if su:
            self.store.kv_set(self.SB_SUMMARY_KEY % pid, su[:3000])
        na = {'roles': [], 'scenes': [], 'props': []}
        plural = {'role': 'roles', 'scene': 'scenes', 'prop': 'props'}
        for item in (data.get('new_assets') or []):
            if not isinstance(item, dict):
                continue
            kind = str(item.get('kind') or 'prop')
            na[plural.get(kind, 'props')].append(item)
        if any(na.values()):
            self._apply_cloud_assets(pid, na, source='storyboard')
        return n

    def _sb_chat_dispatch(self, pid: int, st: dict):
        batch = self.store.next_pending_batch(pid)
        if not batch or st['stop'].is_set():
            if not batch:
                self._emit(pid, 'sb_done', {'shots': len(self.store.list_shots(pid))})
            with self._runs_lock:
                self._sb_runs.pop(pid, None)
            return
        project = self.store.get_project(pid)
        shots = self.store.list_shots(pid)
        last = shots[-1] if shots else {}
        instruction = build_doubao_sb_instruction(
            str(batch.get('text') or ''), project, self.store.list_assets(pid),
            pre_summary=str(self.store.kv_get(self.SB_SUMMARY_KEY % pid, '') or '')[:1500],
            last_ending=str(last.get('end_state') or '')[:300],
            last_shots=[{k: last.get(k) for k in ('title', 'summary', 'end_state')}] if last else [],
            batch_no=int(batch.get('batch_no') or 1),
            total_batches=int(len(self.store.list_batches(pid))))
        params = {'md_role': 'md_sb_chat', 'md_pid': pid, 'md_batch_id': int(batch['id']),
                  'md_token': st['token'], 'md_attempt': 0, 'agent_continue': 3,
                  'timeout_s': 900, 'dest_dir': self._assets_dir(pid)}
        tid = self._queue.add_task('chat', instruction, '', params)
        self.store.update_batch(batch['id'], status='running', channel='doubao', task_id=tid)
        st['cur_task'] = tid
        self._emit(pid, 'sb_progress', {'batch_no': batch.get('batch_no'), 'running': 1})
        self._log('项目 #%d 分镜批 %s → 豆包 chat #%d' % (
            pid, batch.get('batch_no'), tid))

    def _on_sb_chat_done(self, task: dict, st: dict, ok: bool):
        params = self._jload(task.get('params'), {})
        pid = int(params.get('md_pid') or 0)
        bid = int(params.get('md_batch_id') or 0)
        batch = self.store.get_batch(bid) or {}
        if ok:
            result = task.get('result') or {}
            try:
                result = json.loads(result) if isinstance(result, str) else result
            except Exception:  # noqa: BLE001
                result = {}
            text = str(result.get('text') or result.get('lastText') or '')
            try:
                data = parse_storyboard_json(text)
                n = self._apply_storyboard_result(pid, batch, data)
                self.store.update_batch(bid, status='done', shot_count=n)
                self._emit(pid, 'sb_progress', {
                    'batch_no': batch.get('batch_no'), 'shot_count': n,
                    'shots': len(self.store.list_shots(pid))})
            except Exception as e:  # noqa: BLE001 解析失败记批次错误并继续下一批
                st['failed'] += 1
                self.store.update_batch(bid, status='failed', error=str(e)[:300])
                self._emit(pid, 'sb_error', {
                    'msg': '批 %s 解析失败: %s' % (batch.get('batch_no'), str(e)[:200])})
        else:
            st['failed'] += 1
            self.store.update_batch(bid, status='failed',
                                    error=str(task.get('error') or '拆镜任务失败')[:300])
            self._emit(pid, 'sb_error', {
                'msg': '批 %s 任务失败' % batch.get('batch_no')})
        with self._runs_lock:
            st.pop('cur_task', 0)
        self._sb_chat_dispatch(pid, st)

    def md_storyboard_stop(self, pid: int) -> dict:
        pid = int(pid or 0)
        with self._runs_lock:
            st = self._sb_runs.pop(pid, None)
        if not st:
            return {'pid': pid, 'stopped': False}
        st['stop'].set()
        tid = int(st.pop('cur_task', 0) or 0)
        if tid:
            try:
                row = self._queue.get(tid) or {}
                params = self._jload(row.get('params'), {})
                bid = int(params.get('md_batch_id') or 0)
                self._queue.cancel(tid)
                if bid:
                    self.store.update_batch(bid, status='canceled', error='用户停止', task_id=0)
            except Exception:  # noqa: BLE001
                pass
        self._emit(pid, 'sb_stopped', {})
        self._log('项目 #%d 拆分镜已停止' % pid)
        return {'pid': pid, 'stopped': True}

    def md_storyboard_reset(self, pid: int, batch_ids=None) -> dict:
        pid = int(pid or 0)
        self.store.reset_batches(pid, batch_ids)
        return {'pid': pid}

    # ══════════ Step3 逐镜视频(12 引擎) ══════════
    VIDEO_CONC = {'video': 2, 'ai_db_guest': 2}     # 其余默认 3
    SHOT_VIDEO_CONC = 3

    def _video_conc(self, qtype: str) -> int:
        return self.VIDEO_CONC.get(str(qtype), self.SHOT_VIDEO_CONC)

    def md_video_precheck(self, pid: int, engine_key: str, opts: dict = None) -> dict:
        """逐镜预编译: 统计可生成/缺素材镜头, 不入队(前端弹窗展示用)。"""
        pid = int(pid or 0)
        eng = ENGINE_MAP.get(str(engine_key or ''))
        if not eng:
            raise ValueError('未知引擎: %s' % engine_key)
        opts = dict(opts or {})
        project = self.store.get_project(pid)
        assets = self.store.list_assets(pid)
        voice_samples = self._voice_samples_map(pid)
        shots = [s for s in self.store.list_shots(pid) if not s.get('active_video')]
        ok_n, blocked, missing_list = 0, [], []
        for s in shots:
            c = compile_shot_prompt(s, project, assets, eng['key'], opts,
                                    voice_samples, project.get('subtitle_enabled', 1),
                                    for_preview=True)
            if c.get('ok'):
                ok_n += 1
            else:
                blocked.append({'shot_id': s['id'], 'title': s.get('title') or '',
                                'shot_no': s.get('shot_no'),
                                'msg': str(c.get('msg') or '')[:200],
                                'missing': c.get('missing') or []})
                missing_list.append(s['id'])
        price = ''
        if eng.get('power_key'):
            types = self._power_types()
            t = types.get(eng['power_key']) or {}
            price = str(t.get('price') or t.get('base_price') or '')
        return {'engine': eng['key'], 'total_shots': len(self.store.list_shots(pid)),
                'gen_shots': len(shots), 'ok_shots': ok_n,
                'blocked': blocked[:30], 'blocked_count': len(blocked),
                'price': price, 'conc': self._video_conc(eng['queue_type'])}

    def _engine_gate(self, pid: int, eng: dict, opts: dict) -> None:
        """启动前引擎闸: 豆包号/RH 账号/专区订阅, 不满足直接 ValueError。"""
        if eng.get('need_doubao'):
            r = self._bridge.doubao_accounts()
            accts = ((r.get('data') or {}).get('accounts') or [])
            ok = [a for a in accts
                  if ((a.get('health') or {}).get('available') or a.get('on_screen'))]
            if not ok:
                raise ValueError('没有可用的豆包账号(请先在账号管理里添加并保持在线)')
        if eng.get('need_sub'):
            # agnes 与无限量专区同一套开通状态(服务端 t15_ai_xcdh_sub_active)
            r = self._bridge.xcdh_sub_info()
            if not ((r.get('data') or {}).get('active')):
                label = '无限量视频专区'
                raise ValueError('%s 未开通或已过期, 请先开通订阅' % label)
        if eng.get('need_rb'):
            platform = str(opts.get('rb_platform') or eng['need_rb'])
            r = self._bridge.rb_accounts(platform)
            lst = (r.get('data') or {}).get('list') or []
            if not lst:
                raise ValueError('没有可用的 RH 账号(%s), 请先在 RH 账号管理里添加' % platform)

    def md_video_start(self, pid: int, engine_key: str, opts: dict = None) -> dict:
        pid = int(pid or 0)
        eng = ENGINE_MAP.get(str(engine_key or ''))
        if not eng:
            raise ValueError('未知引擎: %s' % engine_key)
        opts = dict(opts or {})
        if not self.store.get_project(pid):
            raise ValueError('项目不存在')
        shots = self.store.list_shots(pid)
        gen_shots = [s for s in shots if not s.get('active_video')]
        if not shots:
            raise ValueError('还没有分镜, 请先完成第二步拆分镜')
        if not gen_shots:
            raise ValueError('所有镜头都已有视频, 无需再生成')
        self._engine_gate(pid, eng, opts)
        with self._runs_lock:
            if pid in self._video_runs:
                raise ValueError('镜头视频生成已在进行中, 请先停止')
            st = self._run_state(self._video_runs, pid, 'video_' + eng['key'])
            st['stop'].clear()
            st['failed'] = 0
            st['opts'] = opts
            st['token'] = 'mdv%d_%d' % (pid, int(time.time() * 1000) % 100000)
        conc = self._video_conc(eng['queue_type'])
        queued = 0
        for _ in range(conc):
            if st['stop'].is_set():
                break
            try:
                if not self._dispatch_next_shot(pid, st, eng, opts):
                    break
                queued += 1
            except ValueError as e:
                if not queued:
                    with self._runs_lock:
                        self._video_runs.pop(pid, None)
                    raise
                self._emit(pid, 'video_gen_blocked', {'msg': str(e)[:200]})
                break
        if not queued:
            with self._runs_lock:
                self._video_runs.pop(pid, None)
            return {'pid': pid, 'queued': 0, 'msg': '没有可派发的镜头(可能都在队列中)'}
        self._log('项目 #%d 逐镜生成启动(引擎=%s, 首批 %d, 并发 %d)' % (
            pid, eng['key'], queued, conc))
        return {'pid': pid, 'queued': queued, 'engine': eng['key'], 'conc': conc}

    def _next_shot_for_engine(self, pid: int) -> dict:
        for s in self.store.list_shots(pid):
            if s.get('active_video'):
                continue
            vids = s.get('videos') or []
            busy = any(str(v.get('status') or '') == 'generating' for v in vids)
            if not busy:
                return s
        return None

    def _dispatch_next_shot(self, pid: int, st: dict, eng: dict, opts: dict) -> bool:
        """派下一镜; 无可派返回 False, 会员闸拒绝抛 ValueError。"""
        shot = self._next_shot_for_engine(pid)
        if not shot:
            return False
        project = self.store.get_project(pid)
        assets = self.store.list_assets(pid)
        compiled = compile_shot_prompt(shot, project, assets, eng['key'], opts,
                                       self._voice_samples_map(pid),
                                       project.get('subtitle_enabled', 1))
        if not compiled.get('ok'):
            self.store.update_shot(shot['id'], status='missing_ref',
                                   last_error=str(compiled.get('msg') or '')[:300])
            self._emit(pid, 'video_gen_shot_blocked', {
                'shot_id': shot['id'], 'msg': str(compiled.get('msg') or '')[:200]})
            return self._dispatch_next_shot(pid, st, eng, opts)
        deny = self._bridge._membership_gate(eng['queue_type'])
        if deny:
            raise ValueError(deny)
        vid, tid = self._submit_shot_video(pid, st, shot, eng, opts, compiled)
        self._log('项目 #%d 镜 %s → %s 任务 #%d' % (
            pid, shot.get('shot_no'), eng['key'], tid))
        return True

    def _submit_shot_video(self, pid: int, st: dict, shot: dict, eng: dict,
                           opts: dict, compiled: dict):
        """12 引擎任务参数映射 + 入队; 返回 (vid, task_id)。"""
        ratio = self._shot_ratio(shot, self.store.get_project(pid), eng)
        refs = [str(x) for x in (compiled.get('ref_images') or []) if str(x or '').strip()]
        auds = [str(x) for x in (compiled.get('ref_audios') or []) if str(x or '').strip()]
        dest_dir = self._shots_dir(pid)
        os.makedirs(dest_dir, exist_ok=True)
        qtype = eng['queue_type']
        base = {'md_role': 'md_shot', 'md_pid': pid, 'md_shot_id': int(shot['id']),
                'md_token': st['token'], 'dest_dir': dest_dir,
                'duration': int(eng.get('fixed_sec') or 15)}
        key, params = eng['key'], dict(base)
        if key == 'doubao':
            params.update({'ratio': ratio, 'ref_images': refs[:eng['max_images']]})
        elif key == 'dbguest':
            params.update({'dbg_mode': 'account', 'ratio': ratio,
                           'ref_images': refs[:eng['max_images']]})
        elif key in ('h3', 'h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse'):
            params.update({'ratio': ratio, 'ref_images': refs[:eng['max_images']],
                           'ref_videos': []})
            if eng['supports_audio'] and auds:
                params['ref_audios'] = auds[:eng['max_audios']]
            if key != 'h3':
                params['duration'] = int(eng.get('fixed_sec') or 15)
        elif key in ('rb', 'rb_intl'):
            platform = str(opts.get('rb_platform') or eng.get('need_rb') or 'rh_cn')
            rb_params = {'prompt': compiled['prompt'], 'duration': int(eng.get('fixed_sec') or 15),
                         'aspectRatio': rb_h3.aspect_label(ratio), 'quality': '1.0 MP'}
            params.update({'rb_platform': platform, 'rb_free': 1,
                           'resolution': str(opts.get('resolution') or '720P'),
                           'ref_images': refs[:eng['max_images']],
                           'ref_videos': [], 'rb_plain': '0', 'rb_ws': '1', 'rb_browser': '0'})
            if eng['supports_audio'] and auds:
                params['ref_audios'] = auds[:eng['max_audios']]
            if opts.get('rb_model_id'):
                params['rb_model_id'] = str(opts['rb_model_id'])
            else:
                params['rb_preset'] = str(opts.get('rb_preset') or 'h3_fast')
            if opts.get('rb_account'):
                params['rb_account'] = str(opts['rb_account'])
            params['rb_params'] = rb_params
        elif key == 'xcdh':
            preset = self._pick_xcdh_preset(opts, ratio)
            params.update({'preset': str(preset.get('preset')),
                           'ref_images': refs[:int(preset.get('imgs') or eng['max_images'])]})
            if int(preset.get('refa') or 0) > 0 and auds:
                params['ref_audios'] = auds[:int(preset.get('refa'))]
            params.pop('duration', None)
        elif key == 'agnes':
            params.update({'seconds': '12', 'ratio': ratio,
                           'ref_images': refs[:eng['max_images']], 'ref_videos': []})
            if auds:
                params['ref_audios'] = auds[:eng['max_audios']]
            params.pop('duration', None)
        else:
            raise ValueError('引擎 %s 未实现任务参数映射' % key)
        tid = self._queue.add_task(qtype, compiled['prompt'],
                                   str(opts.get('account_key') or ''),
                                   params)
        vid = self.store.add_shot_video(int(shot['id']), pid, int(tid), key,
                                        compiled['prompt'], refs)
        self.store.update_shot(int(shot['id']), status='generating')
        st['cur_task'] = tid
        return vid, tid

    def _shot_ratio(self, shot: dict, project: dict, eng: dict) -> str:
        for cand in (shot.get('shot_size'), project.get('ratio')):
            r = str(cand or '').strip()
            if r in eng.get('ratios') or []:
                return r
        return str(project.get('ratio') or '9:16')

    def _pick_xcdh_preset(self, opts: dict, ratio: str) -> dict:
        r = self._bridge.xcdh_presets()
        presets = (r.get('data') or {}).get('presets') or []
        if not presets:
            raise ValueError('无限量视频专区无可用档位')
        want = str(opts.get('xcdh_preset') or '').strip()
        if want:
            for p in presets:
                if str(p.get('preset')) == want:
                    return p
        vertical = ratio == '9:16'
        for p in presets:
            w, h = int(p.get('w') or 0), int(p.get('h') or 0)
            if int(p.get('sec') or 0) == 15 and w and h and (w < h) == vertical:
                return p
        return presets[0]

    # ── 镜头视频终态回调(队列 cancel 不触发 on_finish → stop 自结算) ──
    def _on_shot_video_done(self, task: dict, ok: bool):
        params = self._jload(task.get('params'), {})
        pid = int(params.get('md_pid') or 0)
        sid = int(params.get('md_shot_id') or 0)
        token = str(params.get('md_token') or '')
        tid = int(task.get('id') or 0)
        with self._runs_lock:
            st = self._video_runs.get(pid)
        stale = (not st) or (token and token != st.get('token'))
        vrow = self.store.get_shot_video_by_task(tid)
        result = task.get('result') or {}
        try:
            result = json.loads(result) if isinstance(result, str) else result
        except Exception:  # noqa: BLE001
            result = {}
        files = [str(f) for f in (result.get('files') or []) if str(f or '').strip()]
        if not files:
            # 坑: 产物先 files 再 videos, 顺序反了会误判产物缺失
            files = [str(f) for f in (result.get('videos') or []) if str(f or '').strip()]
        out = files[0] if files else ''
        if ok and out and os.path.isfile(out):
            if vrow:
                self.store.update_shot_video(int(vrow['id']), video_path=out,
                                             status='done', error='', task_id=0)
                self.store.use_video(sid, int(vrow['id']))
            else:
                nv = self.store.add_shot_video(sid, pid, 0, 'manual', '', [out])
                self.store.update_shot_video(int(nv), video_path=out, status='done',
                                             task_id=0)
                self.store.use_video(sid, int(nv))
            self.store.update_shot(sid, status='done', last_error='')
            self._emit(pid, 'video_gen_shot_done', {'shot_id': sid, 'video_path': out})
        else:
            err = str(task.get('error') or '视频生成失败')[:300]
            if vrow:
                self.store.update_shot_video(int(vrow['id']), status='failed',
                                             error=err, task_id=0)
            self.store.update_shot(sid, status='failed', last_error=err)
            self._emit(pid, 'video_gen_shot_error', {'shot_id': sid, 'msg': err[:200]})
            if not stale and st is not None:
                st['failed'] = int(st.get('failed') or 0) + 1
        if stale or st is None or st['stop'].is_set():
            return
        with self._runs_lock:
            st.pop('cur_task', 0)
        eng = self._video_run_engine(pid, st)
        try:
            moved = self._dispatch_next_shot(pid, st, eng, st.get('opts') or {})
        except ValueError as e:  # noqa: BLE001 会员闸中途拒绝 → 本轮停止
            self._emit(pid, 'video_gen_blocked', {'msg': str(e)[:200]})
            self._finalize_video_run(pid, st)
            return
        if not moved:
            self._finalize_video_run(pid, st)

    def _video_run_engine(self, pid: int, st: dict) -> dict:
        eng = ENGINE_MAP.get(str(st.get('mode') or '').replace('video_', '', 1))
        return eng or ENGINE_MAP['doubao']

    def _finalize_video_run(self, pid: int, st: dict):
        with self._runs_lock:
            self._video_runs.pop(pid, None)
        shots = self.store.list_shots(pid)
        done = sum(1 for s in shots if s.get('active_video'))
        self._emit(pid, 'video_gen_done', {'failed': int(st.get('failed') or 0),
                                           'shots': len(shots), 'shots_done': done})
        self._log('项目 #%d 逐镜生成结束(完成 %d/%d, 失败 %d)' % (
            pid, done, len(shots), st.get('failed') or 0))

    def md_video_stop(self, pid: int) -> dict:
        """停止逐镜生成: cancel 在跑任务(队列 cancel 不触发 on_finish → 这里自结算)。"""
        pid = int(pid or 0)
        with self._runs_lock:
            st = self._video_runs.pop(pid, None)
        if not st:
            return {'pid': pid, 'stopped': False}
        st['stop'].set()
        canceled = 0
        for s in self.store.list_shots(pid):
            for v in (s.get('videos') or []):
                if str(v.get('status') or '') != 'generating':
                    continue
                tid = int(v.get('task_id') or 0)
                if tid:
                    try:
                        self._queue.cancel(tid)
                    except Exception:  # noqa: BLE001
                        pass
                    canceled += 1
                self.store.update_shot_video(int(v['id']), status='failed',
                                             error='用户停止', task_id=0)
            if str(s.get('status') or '') == 'generating':
                self.store.update_shot(int(s['id']), status='pending')
        self._emit(pid, 'video_gen_stopped', {'canceled': canceled})
        self._log('项目 #%d 逐镜生成已停止(取消 %d 个在跑任务)' % (pid, canceled))
        return {'pid': pid, 'stopped': True, 'canceled': canceled}

    def md_shot_generate(self, sid: int, engine_key: str, opts: dict = None) -> dict:
        """单镜(重新)生成: 不建链式 run, 终态只落库。"""
        shot = self.store.get_shot(int(sid or 0))
        if not shot:
            raise ValueError('镜头不存在')
        eng = ENGINE_MAP.get(str(engine_key or ''))
        if not eng:
            raise ValueError('未知引擎: %s' % engine_key)
        opts = dict(opts or {})
        pid = int(shot['project_id'])
        vids = shot.get('videos') or []
        if any(str(v.get('status') or '') == 'generating' for v in vids):
            raise ValueError('本镜视频已在生成中')
        self._engine_gate(pid, eng, opts)
        project = self.store.get_project(pid)
        compiled = compile_shot_prompt(shot, project, self.store.list_assets(pid),
                                       eng['key'], opts, self._voice_samples_map(pid),
                                       project.get('subtitle_enabled', 1))
        if not compiled.get('ok'):
            raise ValueError(str(compiled.get('msg') or '素材缺失, 无法生成本镜'))
        deny = self._bridge._membership_gate(eng['queue_type'])
        if deny:
            raise ValueError(deny)
        mini = {'stop': threading.Event(), 'token': 'mds1_%d' % (int(time.time() * 1000) % 100000),
                'failed': 0}
        vid, tid = self._submit_shot_video(pid, mini, shot, eng, opts, compiled)
        self._log('项目 #%d 单镜 %s 重生成 → %s 任务 #%d' % (pid, shot.get('shot_no'),
                                                            eng['key'], tid))
        return {'shot_id': int(sid), 'vid': vid, 'task_id': tid}

    def md_shot_use_video(self, sid: int, vid: int) -> dict:
        self.store.use_video(int(sid or 0), int(vid or 0))
        return {'shot_id': int(sid or 0), 'active_video_id': int(vid or 0)}

    def md_shot_video_delete(self, vid: int) -> dict:
        v = self.store.get_shot_video(int(vid or 0))
        if not v:
            raise ValueError('视频记录不存在')
        self.store.update_shot_video(int(vid), status='deleted')
        return {'vid': int(vid)}

    # ══════════ Step4 本机 ffmpeg 拼接 ══════════
    MD_MERGE_DIMS = {'9:16': (1080, 1920), '16:9': (1920, 1080)}

    def md_merge_plans(self, pid: int) -> dict:
        return {'plans': self.store.list_merge_plans(int(pid or 0)),
                'history': self.store.list_merge_history(int(pid or 0))}

    def md_merge_plan_save(self, pid: int, name: str, shot_ids: list) -> dict:
        shot_ids = [int(x) for x in (shot_ids or []) if int(x or 0)]
        if not shot_ids:
            raise ValueError('拼接镜头列表为空')
        self.store.save_merge_plan(int(pid or 0), str(name or '').strip()[:60] or '默认方案',
                                   shot_ids)
        return {'pid': int(pid or 0), 'shot_count': len(shot_ids)}

    def md_merge_start(self, pid: int, shot_ids: list = None, plan_name: str = '') -> dict:
        """按镜头顺序本机 ffmpeg 拼接成片(daemon 线程, 进度经 merge_history 推送)。"""
        pid = int(pid or 0)
        if not self.store.get_project(pid):
            raise ValueError('项目不存在')
        if int(pid or 0) in self._merge_threads:
            raise ValueError('本项目拼接已在进行中')
        if shot_ids:
            ids = [int(x) for x in (shot_ids or []) if int(x or 0)]
        else:
            ids = [int(s['id']) for s in self.store.list_shots(pid)
                   if (s.get('active_video') or {}).get('video_path')]
        if not ids:
            raise ValueError('没有可拼接镜头(先完成第三步生成)')
        clips, missing, total = [], [], 0.0
        shots_by_id = {int(s['id']): s for s in self.store.list_shots(pid)}
        for sid in ids:
            s = shots_by_id.get(sid)
            if not s:
                continue
            av = s.get('active_video') or {}
            path = str(av.get('video_path') or '') if isinstance(av, dict) else str(av)
            if not path or not os.path.isfile(path):
                missing.append(s.get('shot_no') or sid)
                continue
            clips.append(path)
            total += self._probe_duration(path)
        if not clips:
            raise ValueError('可拼接视频文件全部缺失')
        dest_dir = self._merge_dir(pid)
        os.makedirs(dest_dir, exist_ok=True)
        title = str(self.store.get_project(pid).get('title') or 'md')
        safe = ''.join(c for c in title if c.isalnum() or c in '_-')[:40] or 'md'
        out_path = os.path.join(dest_dir, '%s_%s.mp4' % (safe, time.strftime('%Y%m%d_%H%M%S')))
        hid = self.store.add_merge_history(
            pid, str(plan_name or '').strip()[:60] or '全片',
            [int(s['id']) for s in self.store.list_shots(pid) if int(s['id']) in set(ids)])
        st = {'stop': threading.Event(), 'proc': None}
        th = threading.Thread(target=self._merge_worker,
                              args=(pid, hid, clips, out_path, total, st), daemon=True)
        self._merge_threads[pid] = st
        th.start()
        self._log('项目 #%d 拼接启动(%d 段, 缺失 %d, 预计 %.1fs)' % (
            pid, len(clips), len(missing), total))
        return {'pid': pid, 'history_id': hid, 'clips': len(clips),
                'missing': missing, 'total_seconds': round(total, 1),
                'output_path': out_path}

    @staticmethod
    def _probe_duration(path: str) -> float:
        try:
            r = subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', path],
                capture_output=True, text=True, timeout=20)
            return float(str(r.stdout).strip() or 0)
        except Exception:  # noqa: BLE001
            return 0.0

    def _merge_worker(self, pid: int, hid: int, clips: list, out_path: str,
                      total: float, st: dict):
        tmp_path = out_path.replace('.mp4', '.part.mp4')
        list_file = out_path.replace('.mp4', '.list.txt')
        ratio = str(self.store.get_project(pid).get('ratio') or '9:16')
        w, h = self.MD_MERGE_DIMS.get(ratio, self.MD_MERGE_DIMS['9:16'])
        try:
            self.store.update_merge_history(hid, status='running', progress=0)
            with open(list_file, 'w', encoding='utf-8') as f:
                for p in clips:
                    f.write("file '%s'\n" % p.replace("'", r"'\''"))
            vf = ('scale=%d:%d:force_original_aspect_ratio=decrease,'
                  'pad=%d:%d:(ow-iw)/2:(oh-ih)/2:black,setsar=1' % (w, h, w, h))
            cmd = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
                   '-f', 'concat', '-safe', '0', '-i', list_file,
                   '-vf', vf, '-r', '30',
                   '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                   '-pix_fmt', 'yuv420p',
                   '-c:a', 'aac', '-b:a', '128k', '-ar', '44100',
                   '-movflags', '+faststart',
                   '-progress', 'pipe:1', '-nostats', tmp_path]
            self._log('项目 #%d 拼接 ffmpeg 启动(%d 段)' % (pid, len(clips)))
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            st['proc'] = proc
            err_lines = []
            stderr_tail = []
            th_err = threading.Thread(target=lambda: self._drain_stderr(proc, stderr_tail),
                                      daemon=True)
            th_err.start()
            last_emit = 0.0
            out_time = 0.0
            for line in proc.stdout:
                line = line.strip()
                if line.startswith('out_time_ms='):
                    try:
                        out_time = float(line.split('=', 1)[1]) / 1e6
                    except Exception:  # noqa: BLE001
                        pass
                elif line.startswith('out_time='):
                    try:
                        out_time = self._hms_to_s(line.split('=', 1)[1])
                    except Exception:  # noqa: BLE001
                        pass
                elif line.startswith('out_time_us='):
                    try:
                        out_time = float(line.split('=', 1)[1]) / 1e6
                    except Exception:  # noqa: BLE001
                        pass
                now = time.time()
                if now - last_emit >= 0.5 and total > 0:
                    last_emit = now
                    pct = min(99, int(out_time / total * 100))
                    self.store.update_merge_history(hid, progress=pct)
                    self._emit(pid, 'merge_progress', {'history_id': hid,
                                                       'progress': pct,
                                                       'seconds': round(out_time, 1)})
            code = proc.wait()
            th_err.join(timeout=3)
            err_text = '\n'.join(stderr_tail[-40:])
            dur = self._probe_duration(tmp_path) if code == 0 else 0.0
            tol = max(2.0, total * 0.05)
            if code != 0 or not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) < 1024 \
                    or (total > 0 and dur < total - tol):
                raise RuntimeError('ffmpeg 退出码=%s 时长=%.1fs/预计=%.1fs %s' % (
                    code, dur, total, err_text[-300:]))
            if st['stop'].is_set():
                raise RuntimeError('用户停止')
            if os.path.isfile(out_path):
                os.remove(out_path)
            os.replace(tmp_path, out_path)
            try:
                os.remove(list_file)
            except OSError:  # noqa: BLE001
                pass
            size = os.path.getsize(out_path)
            self.store.update_merge_history(hid, status='done', progress=100,
                                            output_path=out_path, duration=round(dur, 2),
                                            file_size=size)
            self._emit(pid, 'merge_done', {'history_id': hid, 'output_path': out_path,
                                           'duration': round(dur, 1), 'file_size': size})
            self._log('项目 #%d 拼接完成: %s (%.1fs, %.1fMB)' % (
                pid, os.path.basename(out_path), dur, size / 1048576))
        except Exception as e:  # noqa: BLE001
            try:
                if os.path.isfile(tmp_path):
                    os.remove(tmp_path)
            except OSError:  # noqa: BLE001
                pass
            self.store.update_merge_history(hid, status='failed',
                                            error=str(e)[:300])
            self._emit(pid, 'merge_error', {'history_id': hid, 'msg': str(e)[:300]})
            self._log('项目 #%d 拼接失败: %s' % (pid, str(e)[:400]))
        finally:
            self._merge_threads.pop(pid, None)

    @staticmethod
    def _drain_stderr(proc, tail: list):
        try:
            for line in proc.stderr:
                tail.append(line.rstrip('\n'))
                if len(tail) > 60:
                    del tail[:-40]
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _hms_to_s(s: str) -> float:
        s = str(s or '0').strip()
        if not s or ':' not in s:
            return float(s or 0)
        parts = [float(x or 0) for x in s.split(':')]
        while len(parts) < 3:
            parts.insert(0, 0.0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]

    def md_merge_stop(self, pid: int) -> dict:
        pid = int(pid or 0)
        st = self._merge_threads.get(pid)
        if not st:
            return {'pid': pid, 'stopped': False}
        st['stop'].set()
        proc = st.get('proc')
        if proc:
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        self._emit(pid, 'merge_stopped', {})
        return {'pid': pid, 'stopped': True}

    def md_stop_all(self, pid: int) -> dict:
        return {'assets': self.md_assets_stop(pid), 'img': self.md_assets_img_stop(pid),
                'sb': self.md_storyboard_stop(pid), 'video': self.md_video_stop(pid),
                'merge': self.md_merge_stop(pid)}

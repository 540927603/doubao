# -*- coding: utf-8 -*-
"""整剧交付包导出(2026-12-23 第二十八批)。

一部剧做完了, 客户要的是「一个能直接发出去的文件夹」:
    成片/       每集一个子夹, 里面是这一集已出片的分镜视频
    镜头信息/   每集一份 CSV(镜号/景别/时长/运镜/画面/提示词/台词/视频文件)
    资产图/     人物/ 场景/ 道具/ 三个子夹(基准图原图)
    剧本/       每集一份剧本文本
    说明.txt    这一包里有什么, 客户/助理一看就懂
全部打成一个 zip 落到下载目录。

为什么自己做一个包(而不是让客户自己找文件):
  竞品只能"分批下载视频 + 单独导出图片 zip", 还得自己拼 —— 客户拿到的是一堆散件。
  我们直接给一个能发出去的整包, 一部剧的交付就这一步。

纯本地(不调服务器/不耗算力), 后台线程打包, 进度落库(客户端退出后还能看到上次导到哪)。
"""
import csv
import io
import os
import re
import threading
import time
import zipfile

KIND_DIR = {'role': '人物', 'scene': '场景', 'prop': '道具'}
SHOT_HEADER = ['镜号', '景别', '时长(秒)', '运镜', '画面描述', '视觉提示词',
               '台词', '视频文件', '状态']


def safe_name(name, maxlen=60):
    """文件名清洗(Windows 非法字符 + 长度)。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', '_', str(name or '').strip())
    s = s.lstrip('. ')
    return s[:maxlen] or '未命名'


class SeriesExport:
    """整剧交付包导出器(读 StoryboardStore, 写 zip)。"""

    def __init__(self, store, log_fn=None):
        self._sb = store
        self._log = log_fn or (lambda *a, **k: None)
        self._lock = threading.Lock()
        self._threads = {}
        self._starting = set()      # 正在起线程的剧集(别把"还没 start()"误判成中断)

    # ══════════ 入口: 启动 / 查状态 ══════════
    def start(self, series_id, out_dir='') -> dict:
        sid = int(series_id or 0)
        if not sid:
            return {'ok': False, 'msg': '剧集不存在'}
        with self._lock:
            th = self._threads.get(sid)
            if th is not None and th.is_alive():
                return {'ok': False, 'msg': '正在导出中, 请稍候'}
        cur = self.status(sid)
        if cur.get('running'):
            return {'ok': False, 'msg': '正在导出中, 请稍候'}
        th = threading.Thread(target=self._run, args=(sid, out_dir), daemon=True)
        with self._lock:
            self._threads[sid] = th
            self._starting.add(sid)
        # ★ 先同步把状态置成"在跑"再起线程: 否则 UI 第一次轮询可能读到现在
        #   这条记录还没写, 看到的是"没在跑" → 进度条秒停, 导出其实还在跑。
        self._save(sid, {'running': True, 'msg': '正在打包…', 'error': '',
                         'path': '', 'data': {}})
        try:
            th.start()
        finally:
            with self._lock:
                self._starting.discard(sid)
        return {'ok': True, 'msg': '已开始打包整剧交付包'}

    def status(self, series_id) -> dict:
        sid = int(series_id or 0)
        try:
            state = self._sb.load_series_export(sid) or {}
        except Exception as e:   # noqa: BLE001 读不到就当没导过
            self._log('导出状态读取失败: %s' % e)
            state = {}
        if not state:
            return {'running': False, 'msg': '', 'error': '', 'path': '', 'data': {}}
        with self._lock:
            th = self._threads.get(sid)
            starting = sid in self._starting
        if state.get('running') and not starting and (th is None or not th.is_alive()):
            # 线程没了但状态还写着 running → 上次被中断
            state = dict(state)
            state['running'] = False
            state['error'] = '导出被中断'
            try:
                self._sb.save_series_export(sid, state)
            except Exception:   # noqa: BLE001
                pass
        return state

    # ══════════ 内部 ══════════
    def _run(self, sid, out_dir):
        self._save(sid, {'running': True, 'msg': '正在打包…', 'error': '',
                         'path': '', 'data': {}})
        try:
            r = self.build(sid, out_dir)
        except Exception as e:   # noqa: BLE001 打包异常 → 记成失败, 不炸线程
            r = {'ok': False, 'msg': '导出失败: %s' % e, 'error': str(e),
                 'data': {}}
        self._save(sid, {
            'running': False,
            'msg': r.get('msg') or '',
            'error': (r.get('error') or '') if not r.get('ok') else '',
            'path': (r.get('data') or {}).get('path') or '',
            'data': r.get('data') or {},
        })

    def _save(self, sid, state):
        try:
            self._sb.save_series_export(sid, state)
        except Exception as e:   # noqa: BLE001
            self._log('导出状态落库失败: %s' % e)

    # ══════════ 同步打包(测试直接调这个) ══════════
    def build(self, series_id, out_dir='') -> dict:
        sid = int(series_id or 0)
        sr = self._sb.get_series(sid) or {}
        eps = self._sb.series_episode_projects(sid)
        if not eps:
            return {'ok': False, 'msg': '这个剧集还没有集', 'error': '这个剧集还没有集'}
        sname = safe_name(sr.get('name') or '整剧', 40)
        ts = time.strftime('%Y%m%d_%H%M%S')
        if not out_dir:
            out_dir = os.path.join(os.path.expanduser('~'), 'Downloads')
        os.makedirs(out_dir, exist_ok=True)
        zip_path = os.path.join(out_dir, '%s_整剧交付包_%s.zip' % (sname, ts))
        n_vid = n_img = n_csv = n_txt = 0
        total_shots = 0
        lines = ['《%s》整剧交付包' % (sr.get('name') or '整剧'),
                 '打包时间: %s' % ts, '',
                 '目录说明:',
                 '  成片/     每集一个子夹, 里面是这一集已出片的分镜视频',
                 '  镜头信息/ 每集一份 CSV(镜号/景别/时长/运镜/画面/提示词/台词/视频文件)',
                 '  资产图/   人物 / 场景 / 道具 三个子夹, 是各角色的基准图原图',
                 '  剧本/     每集一份剧本文本', '']
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for i, ep in enumerate(eps, 1):
                pid = int(ep.get('id') or 0)
                proj = self._sb.get_project(pid) or {}
                title = safe_name(ep.get('title') or proj.get('title') or ('第%d集' % i), 40)
                folder = '第%02d集_%s' % (i, title)
                shots = self._sb.list_shots(pid)
                total_shots += len(shots)
                # ① 镜头信息 CSV(带 BOM, Excel 双击直接开不乱码)
                buf = io.StringIO()
                w = csv.writer(buf)
                w.writerow(SHOT_HEADER)
                ep_vid = 0
                for s in shots:
                    vid = str(s.get('video_path') or '')
                    w.writerow([
                        s.get('shot_no') or '', s.get('size') or '',
                        s.get('duration') or '', s.get('camera') or '',
                        s.get('description') or '', s.get('visual_prompt') or '',
                        s.get('dialogue') or '',
                        (os.path.basename(vid) if vid else ''),
                        s.get('status') or '',
                    ])
                zf.writestr('镜头信息/%s_镜头信息.csv' % folder, '\ufeff' + buf.getvalue())
                n_csv += 1
                # ② 成片(这一集已出片的分镜视频)
                for s in shots:
                    vid = str(s.get('video_path') or '')
                    if not vid or not os.path.isfile(vid):
                        continue
                    zf.write(vid, '成片/%s/%s.mp4'
                             % (folder, safe_name(s.get('shot_no') or s.get('id'), 20)))
                    n_vid += 1
                    ep_vid += 1
                # ③ 资产图(基准图原图)
                ep_img = 0
                for a in self._sb.list_assets(pid):
                    ip = str(a.get('image_path') or '')
                    if not ip or not os.path.isfile(ip):
                        continue
                    kd = KIND_DIR.get(str(a.get('kind') or 'role'), '其它')
                    ext = os.path.splitext(ip)[1] or '.png'
                    zf.write(ip, '资产图/%s/%s%s'
                             % (kd, safe_name(a.get('name'), 40), ext))
                    n_img += 1
                    ep_img += 1
                # ④ 剧本正文
                script = str(proj.get('script_text') or '')
                if script.strip():
                    zf.writestr('剧本/%s_剧本.txt' % folder, script)
                    n_txt += 1
                lines.append('第%d集 %s: 镜头 %d · 成片 %d 段 · 资产图 %d 张'
                             % (i, ep.get('title') or '', len(shots), ep_vid, ep_img))
            lines.append('')
            lines.append('合计: %d 集 · %d 镜 · 镜头信息 %d 份 · 成片 %d 段 · 资产图 %d 张 · 剧本 %d 份'
                         % (len(eps), total_shots, n_csv, n_vid, n_img, n_txt))
            zf.writestr('说明.txt', '\n'.join(lines))
        return {'ok': True, 'msg': '交付包已生成: %s' % zip_path,
                'data': {'path': zip_path, 'episodes': len(eps), 'shots': total_shots,
                         'videos': n_vid, 'images': n_img, 'csv': n_csv,
                         'scripts': n_txt, 'size': os.path.getsize(zip_path)}}

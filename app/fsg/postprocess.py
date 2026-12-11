# -*- coding: utf-8 -*-
"""fsg 配音与口型引擎(Postprocess) —— 1:1 复刻 1.2.6 的 postprocess 模块。

对应二进制: main.postprocess_engine.go / postprocess_media_windows.go /
            postprocess_workbench.go / internal/postprocess(store,comfy)

1:1 事实(实测自二进制):
  · 全程本地 ffmpeg,不经服务器、不耗算力
  · 合成产物临时名: .postprocess-mux-*.mp4
  · 虚拟媒体目录: /postprocess-media/   (wails 拖放目标: --wails-drop-target/postprocess-media/)
  · 合成用 -c:v copy + setpts=PTS-STARTPTS 对齐, 取 demux1:a:0 音轨
  · 工作流是 ComfyUI API 格式(JSON)
  · 状态机: state → resolve(解析提交) → start(执行) → refresh(轮询) → 输出
"""
import json
import os
import re
import shutil
import subprocess
import time

from . import db

MUX_PREFIX = '.postprocess-mux-'
MEDIA_DIR = 'postprocess-media'
PROBE_TIMEOUT = 30
MUX_TIMEOUT = 900


class PostprocessError(Exception):
    pass


def _now():
    return int(time.time())


# ── 组件定位 ───────────────────────────────────────────────────────────────
def find_ffmpeg() -> str:
    from . import tools
    return tools.find_ffmpeg()


def find_ffprobe() -> str:
    from . import tools
    return tools.find_ffprobe()


def find_aria2() -> str:
    from . import tools
    return tools.find_aria2()


# ── 状态 ───────────────────────────────────────────────────────────────────
def state() -> dict:
    """PostprocessState —— 当前配置 + 进行中的作业。"""
    row = db.q1('SELECT body FROM fsg_pp_config WHERE id=1')
    cfg = {}
    if row:
        try:
            cfg = json.loads(row['body'] or '{}')
        except Exception:
            cfg = {}
    jobs = [dict(r) for r in db.q('SELECT * FROM fsg_voice_jobs ORDER BY id DESC LIMIT 50')]
    return {'config': cfg, 'jobs': jobs,
            'ffmpeg': bool(find_ffmpeg()), 'ffprobe': bool(find_ffprobe())}


def save_config(cfg: dict):
    db.ex('INSERT INTO fsg_pp_config(id,body) VALUES(1,?) '
          'ON CONFLICT(id) DO UPDATE SET body=excluded.body',
          (json.dumps(cfg, ensure_ascii=False),))
    return cfg


def get_config() -> dict:
    row = db.q1('SELECT body FROM fsg_pp_config WHERE id=1')
    if not row:
        return {}
    try:
        return json.loads(row['body'] or '{}')
    except Exception:
        return {}


# ── 工作流 ─────────────────────────────────────────────────────────────────
def read_workflow(path: str) -> dict:
    """PostprocessReadWorkflow —— 读 ComfyUI API 格式工作流。"""
    if not path or not os.path.isfile(path):
        raise PostprocessError('工作流文件不存在或超过 2MB')
    try:
        if os.path.getsize(path) > 2 * 1024 * 1024:
            raise PostprocessError('工作流文件不存在或超过 2MB')
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except PostprocessError:
        raise
    except Exception as e:
        raise PostprocessError('工作流文件不存在或超过 2MB: %s' % e)
    if not isinstance(data, dict):
        raise PostprocessError('工作流格式无效')
    return data


def check_workflow(data: dict) -> dict:
    """节点 %s 缺少 class_type 或 inputs"""
    issues = []
    nodes = data.get('nodes') if isinstance(data.get('nodes'), list) else []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        if not n.get('class_type') or 'inputs' not in n:
            issues.append('节点 %s 缺少 class_type 或 inputs' % (n.get('id') or n.get('name') or '?'))
    return {'ok': not issues, 'issues': issues,
            'nodes': len(nodes),
            'message': '节点 %s 缺少 class_type 或 inputs' % issues[0] if issues else ''}


def resolve_submission(data: dict, overrides=None) -> dict:
    """PostprocessResolveSubmission —— 把工作流解析成可提交参数。"""
    data = data or {}
    issues = check_workflow(data)
    if not issues['ok']:
        raise PostprocessError(issues['message'])
    payload = dict(data.get('prompt') or data)
    if overrides:
        payload.update(overrides)
    return {'prompt': payload, 'nodes': issues['nodes']}


# ── 媒体探测 ───────────────────────────────────────────────────────────────
def probe(path: str) -> dict:
    """PostprocessProbe —— 读时长/分辨率/音轨。"""
    if not path or not os.path.isfile(path):
        raise PostprocessError('文件不存在、不可读或为空，请重新导入')
    ff = find_ffprobe()
    if not ff:
        raise PostprocessError('未检测到 ffmpeg, 请更新客户端后重试')
    try:
        out = subprocess.run([ff, '-v', 'quiet', '-print_format', 'json',
                              '-show_format', '-show_streams', path],
                             capture_output=True, timeout=PROBE_TIMEOUT)
        data = json.loads(out.stdout.decode('utf-8', 'replace'))
    except Exception as e:
        raise PostprocessError('无法读取有效媒体流的有效时长: %s' % e)
    dur = 0.0
    w = h = 0
    has_audio = False
    for st in data.get('streams') or []:
        if st.get('codec_type') == 'video' and not w:
            w = int(st.get('width') or 0)
            h = int(st.get('height') or 0)
        if st.get('codec_type') == 'audio':
            has_audio = True
    try:
        dur = float(data.get('format', {}).get('duration') or 0)
    except Exception:
        dur = 0.0
    if dur <= 0:
        raise PostprocessError('无法读取有效媒体流的有效时长')
    return {'duration': dur, 'width': w, 'height': h, 'has_audio': has_audio, 'path': path}


# ── 合成 ───────────────────────────────────────────────────────────────────
def mux(video_path: str, audio_path: str, out_path: str = '') -> str:
    """PostprocessMux —— 配音 + 原视频合成(本地 ffmpeg)。

    1.2.6 的合成参数: -c:v copy + 音轨 setpts 对齐 + demux1:a:0;
    产物先写 .postprocess-mux-*.mp4,成功后再改名。
    """
    v = probe(video_path)
    a = probe(audio_path)
    if a['duration'] > v['duration']:
        from .voice import ERR_AUDIO_LONGER, VoiceError
        raise VoiceError(ERR_AUDIO_LONGER % (a['duration'], v['duration']))
    ff = find_ffmpeg()
    if not ff:
        raise PostprocessError('未检测到 ffmpeg, 请更新客户端后重试')
    base = out_path or os.path.dirname(video_path)
    os.makedirs(base, exist_ok=True)
    tmp = os.path.join(base, '%s%s.mp4' % (MUX_PREFIX, '%x' % int(time.time() * 1000)))
    cmd = [ff, '-y', '-i', video_path, '-i', audio_path,
           '-filter_complex', '[0:v]setpts=PTS-STARTPTS[v];[1:a]setpts=PTS-STARTPTS[a]',
           '-map', '[v]', '-map', '[a]', '-c:v', 'copy', '-c:a', 'aac',
           '-shortest', '-movflags', '+faststart', tmp]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=MUX_TIMEOUT)
    except Exception as e:
        raise PostprocessError('合成配音失败：%s' % e)
    if r.returncode != 0 or not os.path.isfile(tmp):
        raise PostprocessError('合成配音失败：%s'
                               % r.stderr.decode('utf-8', 'replace')[-300:])
    final = out_path or (os.path.splitext(video_path)[0] + '_配音.mp4')
    shutil.move(tmp, final)
    return final


# ── 作业 ───────────────────────────────────────────────────────────────────
def start(project_id: int, kind: str = 'mux', input_hash: str = '',
          snapshot=None) -> dict:
    """PostprocessStart —— 建作业并执行。"""
    row = db.q1('SELECT * FROM fsg_voice_projects WHERE id=?', (project_id,))
    if not row:
        raise PostprocessError('配音项目不存在')
    proj = dict(row)
    try:
        json.loads(proj.get('roles_json') or '[]')
    except Exception:
        pass
    if not proj.get('video_path') or not proj.get('audio_path'):
        raise PostprocessError('请先选择原视频和完整配音')
    job_id = _new_job(project_id, kind, input_hash, snapshot)
    try:
        out = mux(proj['video_path'], proj['audio_path'])
    except Exception as e:
        db.ex('UPDATE fsg_voice_jobs SET status=?, error=?, updated_at=? WHERE id=?',
              ('failed', str(e), _now(), job_id))
        raise
    db.ex('UPDATE fsg_voice_jobs SET status=?, output_path=?, updated_at=? WHERE id=?',
          ('done', out, _now(), job_id))
    db.ex('UPDATE fsg_voice_projects SET updated_at=? WHERE id=?', (_now(), project_id))
    return {'job_id': job_id, 'output': out}


def _new_job(project_id: int, kind: str, input_hash: str, snapshot) -> int:
    db.ex('INSERT INTO fsg_voice_jobs(project_id,kind,status,input_hash,snapshot,created_at,'
          'updated_at) VALUES(?,?,?,?,?,?,?)',
          (project_id, kind, 'running', input_hash,
           json.dumps(snapshot or {}, ensure_ascii=False), _now(), _now()))
    row = db.q1('SELECT id FROM fsg_voice_jobs ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def refresh(job_id: int) -> dict:
    """PostprocessRefresh —— 查作业状态。"""
    row = db.q1('SELECT * FROM fsg_voice_jobs WHERE id=?', (job_id,))
    if not row:
        raise PostprocessError('作业不存在')
    return dict(row)


def save_project(pid: int, **fields):
    allowed = ('name', 'video_path', 'audio_path', 'roles_json', 'text')
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append('%s=?' % k)
            vals.append(v)
    if not sets:
        return
    vals.append(_now())
    vals.append(pid)
    db.ex('UPDATE fsg_voice_projects SET %s, updated_at=? WHERE id=?' % ', '.join(sets), vals)


def media_url(path: str) -> str:
    """PostprocessMediaURL —— 本地媒体虚拟地址(供 WebView 播放)。"""
    if not path:
        return ''
    name = os.path.basename(path)
    return '/postprocess-media/%s' % name


def open_file(path: str) -> str:
    """PostprocessOpenFile —— 在系统文件管理器里打开。"""
    try:
        if os.name == 'nt':
            os.startfile(path)          # noqa: S606
        else:
            subprocess.Popen(['xdg-open', path])
    except Exception as e:
        raise PostprocessError('打开失败: %s' % e)
    return path

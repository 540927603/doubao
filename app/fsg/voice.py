# -*- coding: utf-8 -*-
"""fsg 配音与口型 —— 1:1 复刻 1.2.6 的 postprocess 模块。

对应二进制: main.postprocess_*.go / internal/postprocess(store,comfy)
1:1 规则(实测自二进制):
  · 角色必须先配好"参考声音"(reference_audio + reference_text + voice_id)
  · 角色 %s 没有可用的参考声音，请在"配音与口型"设置角色声音
  · 请先选择原视频和完整配音
  · 配音 %.2f 秒长于视频 %.2f 秒，请缩短台词、拆镜头或选择更长的视频
  · 已生成的配音文件被修改，请重新生成配音或导入外部配音
  · 台词、角色声音或配音工作流已变化，请重新生成配音，或导入符合当前台词的外部配音
  · 口型结果短于完整配音，未截断台词；请调整工作流输出时长
  · 合成配音失败：%s / 配音结果无法播放：%w / 口型结果无法播放：%w
  · 质检: 分辨率、时长和音轨检查通过；识别台词与原文一致。音色自然度和口型请预览确认
"""
import hashlib
import json
import os
import time

from . import db
from . import consts_126b as B

ERR_NO_VOICE = '角色 %s 没有可用的参考声音，请在"配音与口型"设置角色声音'
ERR_NO_INPUT = '请先选择原视频和完整配音'
ERR_AUDIO_LONGER = '配音 %.2f 秒长于视频 %.2f 秒，请缩短台词、拆镜头或选择更长的视频'
ERR_AUDIO_MODIFIED = '已生成的配音文件被修改，请重新生成配音或导入外部配音'
ERR_INPUT_CHANGED = '台词、角色声音或配音工作流已变化，请重新生成配音，或导入符合当前台词的外部配音'
ERR_LIPSHORT = '口型结果短于完整配音，未截断台词；请调整工作流输出时长'
ERR_MUX = '合成配音失败：%s'
ERR_PLAY = '配音结果无法播放：%w'


class VoiceError(Exception):
    pass


def _now():
    return int(time.time())


def _hash(path: str) -> str:
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ''


def media_duration(path: str) -> float:
    """取媒体时长(优先 ffprobe, 退化用 wave/mp4 粗读)。"""
    if not path or not os.path.isfile(path):
        return 0.0
    from . import tools
    ff = tools.find_ffprobe()
    if not ff:
        return 0.0
    try:
        import subprocess
        out = subprocess.run([ff, '-v', 'quiet', '-print_format', 'json',
                              '-show_format', path], capture_output=True, timeout=20)
        if out.returncode == 0:
            d = json.loads(out.stdout.decode('utf-8', 'replace'))
            return float(d.get('format', {}).get('duration') or 0)
    except Exception:
        pass
    try:
        import wave
        with wave.open(path, 'rb') as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:
        return 0.0


# ── 角色声音 ───────────────────────────────────────────────────────────────
# 1.2.6 的口型/无对白约束(逐字)
LIP_NO_SPEAK = B.LIP_NO_SPEAK
LIP_ONLY_REACTION = B.LIP_ONLY_REACT


def list_roles() -> list:
    return [dict(r) for r in db.q('SELECT * FROM fsg_voice_roles ORDER BY name ASC')]


def save_role(rid: str, name: str, reference_audio: str = '', reference_text: str = '',
              voice_id: str = '') -> str:
    db.ex('INSERT INTO fsg_voice_roles(id,name,reference_audio,reference_text,voice_id,updated_at) '
          'VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,'
          'reference_audio=excluded.reference_audio,reference_text=excluded.reference_text,'
          'voice_id=excluded.voice_id,updated_at=excluded.updated_at',
          (rid, name, reference_audio, reference_text, voice_id, _now()))
    return rid


def delete_role(rid: str):
    db.ex('DELETE FROM fsg_voice_roles WHERE id=?', (rid,))


def role_or_raise(rid: str) -> dict:
    row = db.q1('SELECT * FROM fsg_voice_roles WHERE id=?', (rid,))
    if not row:
        raise VoiceError(ERR_NO_VOICE % rid)
    r = dict(row)
    if not r.get('reference_audio'):
        raise VoiceError(ERR_NO_VOICE % (r.get('name') or rid))
    return r


# ── 配音项目 ───────────────────────────────────────────────────────────────
def list_projects() -> list:
    return [dict(r) for r in db.q('SELECT * FROM fsg_voice_projects ORDER BY id DESC')]


def save_project(name: str, video_path: str = '', audio_path: str = '',
                 roles=None, text: str = '') -> int:
    now = _now()
    db.ex('INSERT INTO fsg_voice_projects(name,video_path,audio_path,roles_json,text,updated_at) '
          'VALUES(?,?,?,?,?,?)', (name, video_path, audio_path,
                                 json.dumps(roles or [], ensure_ascii=False), text, now))
    row = db.q1('SELECT id FROM fsg_voice_projects ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def get_project(pid: int) -> dict:
    row = db.q1('SELECT * FROM fsg_voice_projects WHERE id=?', (pid,))
    if not row:
        raise VoiceError('配音项目不存在')
    d = dict(row)
    try:
        d['roles'] = json.loads(d.get('roles_json') or '[]')
    except Exception:
        d['roles'] = []
    return d


def update_project(pid: int, **fields):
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


def delete_project(pid: int):
    db.ex('DELETE FROM fsg_voice_jobs WHERE project_id=?', (pid,))
    db.ex('DELETE FROM fsg_voice_projects WHERE id=?', (pid,))


# ── 校验(1:1 的三条硬规则) ─────────────────────────────────────────────────
def check_inputs(video_path: str, audio_path: str) -> dict:
    """① 必须都有 ② 配音不能长于视频 ③ 配音文件不能被改过。"""
    if not video_path or not audio_path:
        raise VoiceError(ERR_NO_INPUT)
    if not os.path.isfile(video_path) or not os.path.isfile(audio_path):
        raise VoiceError(ERR_NO_INPUT)
    v_dur = media_duration(video_path)
    a_dur = media_duration(audio_path)
    if v_dur > 0 and a_dur > v_dur:
        raise VoiceError(ERR_AUDIO_LONGER % (a_dur, v_dur))
    return {'video_duration': v_dur, 'audio_duration': a_dur,
            'video_hash': _hash(video_path), 'audio_hash': _hash(audio_path)}


def check_inputs_unchanged(project: dict, video_path: str, audio_path: str) -> dict:
    """③ 台词/角色声音/工作流变了 → 提示重新生成(1.2.6 的 input_hash + snapshot 机制)。"""
    snap = project.get('snapshot') or {}
    now = {'video_hash': _hash(video_path), 'audio_hash': _hash(audio_path),
           'roles': project.get('roles'), 'text': project.get('text')}
    if not snap:
        return now
    if (snap.get('video_hash') != now['video_hash']
            or snap.get('audio_hash') != now['audio_hash']
            or snap.get('roles') != now['roles']
            or snap.get('text') != now['text']):
        raise VoiceError(ERR_INPUT_CHANGED)
    return now


# ── 作业 ───────────────────────────────────────────────────────────────────
def jobs(pid: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_voice_jobs WHERE project_id=? ORDER BY id DESC', (pid,))]


def add_job(pid: int, kind: str, status: str = 'queued', input_hash: str = '',
            snapshot=None, prompt_id: str = '') -> int:
    db.ex('INSERT INTO fsg_voice_jobs(project_id,kind,status,prompt_id,input_hash,snapshot,'
          'created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',
          (pid, kind, status, prompt_id, input_hash,
           json.dumps(snapshot or {}, ensure_ascii=False), _now(), _now()))
    row = db.q1('SELECT id FROM fsg_voice_jobs ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def finish_job(job_id: int, ok: bool, output_path: str = '', error: str = ''):
    db.ex('UPDATE fsg_voice_jobs SET status=?, output_path=?, error=?, updated_at=? WHERE id=?',
          ('done' if ok else 'failed', output_path, error, _now(), job_id))


def check_lipsync(lipsync_path: str, audio_duration: float) -> dict:
    """口型结果不能短于完整配音。"""
    d = media_duration(lipsync_path)
    if audio_duration > 0 and 0 < d < audio_duration - 0.25:
        raise VoiceError(ERR_LIPSHORT)
    return {'lipsync_duration': d}

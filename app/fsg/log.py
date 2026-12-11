# -*- coding: utf-8 -*-
"""fsg 日志 —— 全量追踪 + 自动脱敏 + 一键导出诊断包。

设计目标:用户在 Windows 上跑出问题时,能把**一个 zip** 发回来,我直接定位。

  · 滚动文件: ~/.doubaoclient/fsg/logs/fsg.log (单文件 8MB, 保留 5 份)
  · 同时输出到 stdout(开发模式控制台可见)
  · **自动脱敏**: cookie / token / 密钥 / 卡密 一律不落盘(只留长度与前缀)
  · 每个 op 记录: op 名 / 入参摘要 / 结果摘要 / 耗时 / 异常堆栈
  · 浏览器 / HTTP / SSE / 画布服务 关键节点都打点
  · fsg.diagnostics op 导出诊断包(zip)
"""
import json
import os
import re
import sys
import threading
import time
import traceback
import zipfile

from . import paths

_lock = threading.RLock()
_MAX = 8 * 1024 * 1024
_KEEP = 5

# 需要脱敏的键(不区分大小写)
SECRET_KEYS = (
    'cookie', 'ck', 'token', 'authorization', 'apikey', 'api_key', 'secret',
    'signature', 'sessionid', 'password', 'passwd', 'csrf', 'passport_csrf_token',
    'mstoken', 'ms_token', 'ttwid', 'uid_tt', 'sid_tt', 'sid_guard', 'card_key',
    'cardkey', 'lark_suite_access_token', 'lark_suite_dpop', 'feishu_dpop_keypair',
    'x-tt-passport-csrf-token', 'auth', 'pwd', 'sampler_token', 'tea_uuid',
)
# 整串里含这些词的也要脱敏 —— 连值一起吃掉, 否则 "ms_token=真值" 只会把
# 名字盖掉、真值照样落盘。
SECRET_PAT = re.compile(
    r'(sessionid|sid_tt|uid_tt|passport_csrf_token|ms_token|ttwid|odin_tt|sid_guard|'
    r'LARK_SUITE_ACCESS_TOKEN|LARK_SUITE_DPOP|feishu_dpop_keypair)'
    r'\s*[=:]\s*[^\s;,]+', re.I)
SECRET_PAT_BEARER = re.compile(r'bearer\s+\S+', re.I)

# 键名判定: 按整词/分段比, 不能用子串 —— 'ck' in 'nickname' 会把备注名也盖掉。
_SECRET_FLAT = {re.sub(r'[-_]', '', x) for x in SECRET_KEYS}
_SECRET_PARTS = {
    'token', 'secret', 'password', 'passwd', 'pwd', 'csrf', 'cookie', 'auth',
    'authorization', 'key', 'signature', 'sessionid', 'mstoken', 'ttwid',
    'odin', 'card', 'guard', 'access', 'dpop', 'keypair', 'bearer',
}


def _is_secret_key(kl: str) -> bool:
    if kl in SECRET_KEYS:
        return True
    if re.sub(r'[-_]', '', kl) in _SECRET_FLAT:
        return True
    parts = set(re.split(r'[-_]', kl))
    return bool(parts & _SECRET_PARTS)


def _mask_value(v):
    if not isinstance(v, str):
        return v
    if len(v) <= 8:
        return '<%d>' % len(v)
    return v[:6] + '…<%d>' % len(v)


def redact(obj, _depth=0):
    """递归脱敏。日志与诊断包都走这个。"""
    if _depth > 8:
        return '<deep>'
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if _is_secret_key(kl):
                out[k] = _mask_value(v) if isinstance(v, str) else '<masked>'
            else:
                out[k] = redact(v, _depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact(x, _depth + 1) for x in obj][:50]
    if isinstance(obj, str):
        s = SECRET_PAT.sub(lambda m: m.group(1)[:6] + '…<masked>', obj)
        s = SECRET_PAT_BEARER.sub('bearer…<masked>', s)
        return s if len(s) <= 2000 else s[:2000] + '…'
    return obj


def log_file() -> str:
    return os.path.join(paths.logs_dir(), 'fsg.log')


def _rotate(path):
    try:
        if os.path.exists(path) and os.path.getsize(path) > _MAX:
            for i in range(_KEEP - 1, 0, -1):
                src = '%s.%d' % (path, i)
                dst = '%s.%d' % (path, i + 1)
                if os.path.exists(src):
                    try:
                        os.replace(src, dst)
                    except Exception:
                        pass
            os.replace(path, '%s.1' % path)
    except Exception:
        pass


def log(tag: str, msg: str, **kw):
    """主入口。tag 是子系统名, kw 里可放结构化上下文(自动脱敏)。"""
    ts = time.strftime('%Y-%m-%d %H:%M:%S')
    level = kw.pop('level', 'INFO')
    exc = kw.pop('exc', None)
    parts = ['[%s] [%-5s] %s' % (ts, level, tag), str(msg)]
    if kw:
        try:
            parts.append(json.dumps(redact(kw), ensure_ascii=False, default=str))
        except Exception:
            parts.append(repr(kw)[:800])
    if exc is not None:
        parts.append('EXC ' + ''.join(traceback.format_exception_only(type(exc), exc)).strip())
        parts.append('TB ' + ''.join(traceback.format_stack(limit=8))[-1200:])
    line = ' | '.join(str(p) for p in parts)
    with _lock:
        path = log_file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _rotate(path)
            with open(path, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except Exception:
            pass
        try:
            sys.stdout.write('[fsg] ' + line + '\n')
            sys.stdout.flush()
        except Exception:
            pass
    return line


def info(tag, msg, **kw):
    return log(tag, msg, **kw)


def warn(tag, msg, **kw):
    kw['level'] = 'WARN'
    return log(tag, msg, **kw)


def err(tag, msg, **kw):
    kw['level'] = 'ERROR'
    return log(tag, msg, **kw)


# ── op 追踪 ────────────────────────────────────────────────────────────────
_OP_SLOW = 1.0


def op_begin(op: str, payload=None):
    t0 = time.time()
    log('op', '→ ' + op, payload=redact(payload or {}))
    return t0


def op_end(op: str, t0: float, result=None, error=None):
    ms = (time.time() - t0) * 1000
    if error is not None:
        log('op', '✗ %s (%.0fms)' % (op, ms), error=str(error), level='ERROR')
    else:
        ok = True
        brief = ''
        if isinstance(result, dict):
            ok = result.get('ok') is not False
            brief = str(result.get('error'))[:300] if not ok else ''
        log('op', '%s %s (%.0fms)%s' % ('✓' if ok else '!', op, ms, (' ' + brief) if brief else ''),
            level='INFO' if ok else 'WARN')
    return ms


# ── 诊断包 ────────────────────────────────────────────────────────────────
def diagnostics(out_dir: str = '') -> dict:
    """导出诊断包(zip): 日志 + 配置 + 任务快照 + 账号快照(脱敏) + 版本信息。"""
    import platform
    import sys as _sys
    from . import api as API
    from . import db as DB

    d = out_dir or os.path.join(paths.data_dir(), 'diagnostics')
    os.makedirs(d, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    zip_path = os.path.join(d, 'fsg-diag-%s.zip' % stamp)

    files = {}
    lg = log_file()
    if os.path.exists(lg):
        files['fsg.log'] = open(lg, 'rb').read()
        for i in range(1, _KEEP):
            p = '%s.%d' % (lg, i)
            if os.path.exists(p):
                files['fsg.log.%d' % i] = open(p, 'rb').read()

    files['meta.json'] = json.dumps({
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'python': _sys.version,
        'platform': platform.platform(),
        'machine': platform.node(),
        'fsg_version': '1.2.6 / build 2026112645',
        'db': DB.db_file(),
        'db_size': os.path.getsize(DB.db_file()) if os.path.exists(DB.db_file()) else 0,
    }, ensure_ascii=False, indent=1).encode('utf-8')

    try:
        rows = DB.q('SELECT * FROM fsg_tasks ORDER BY id DESC LIMIT 100')
        files['tasks.json'] = json.dumps(redact([dict(r) for r in rows]),
                                        ensure_ascii=False, indent=1).encode('utf-8')
    except Exception:
        pass
    try:
        rows = DB.q('SELECT id,platform_id,nickname,uid,status,enabled,login_type,'
                    'device_id,web_id,s_v_web_id,daily_quota,used_today,office_enabled,'
                    'cooldown_until,last_check_at,created_at FROM fsg_accounts')
        files['accounts.json'] = json.dumps(redact([dict(r) for r in rows]),
                                           ensure_ascii=False, indent=1).encode('utf-8')
    except Exception:
        pass
    try:
        rows = DB.q('SELECT task_id,stage,note,updated_at,quota_state,submission_route,'
                    'verification_decision FROM fsg_task_recovery ORDER BY task_id DESC LIMIT 100')
        files['recovery.json'] = json.dumps(redact([dict(r) for r in rows]),
                                           ensure_ascii=False, indent=1).encode('utf-8')
    except Exception:
        pass
    try:
        files['settings.json'] = json.dumps(
            redact({k: DB.setting(k, '') for k in
                    ('comfy_video_config', 'rescue_config', 'proxy_url', 'proxy_enabled')}),
            ensure_ascii=False, indent=1).encode('utf-8')
    except Exception:
        pass

    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    log('diag', '诊断包已导出: ' + zip_path, size=os.path.getsize(zip_path))
    return {'path': zip_path, 'files': sorted(files.keys()),
            'size': os.path.getsize(zip_path)}


def tail(n: int = 200) -> list:
    """读日志尾部(给 UI 看)。"""
    p = log_file()
    if not os.path.exists(p):
        return []
    try:
        with open(p, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
        return [l.rstrip('\n') for l in lines[-n:]]
    except Exception:
        return []

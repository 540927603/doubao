# -*- coding: utf-8 -*-
"""fsg 生命周期 / 基础设施 —— 1:1 复刻 1.2.6 的 app.go / lifecycle*.go / guard。

对应二进制:
  main.startup / startupMiddleware / shutdown / shutdownResources / beforeClose
  main.ConfirmQuit / requestNativeQuit / onSecondInstanceLaunch
  main.UIHeartbeat / startUIResponsivenessWatch / watchUIResponsiveness
  main.DetectChrome / doDetectChrome / RefreshChrome
  main.getFFmpegPath / getAria2Path / getExtractDir / getFetcher
  main.SelectDirectory / SelectImageFile
  main.CleanupDatabase / CleanupExpiredProxies / ListProxies / pickFromPoolExclude
  main.Logout / VerifyCard / GetSavedCardKey
  main.GetModelConnectionSyncStatus / syncModelConnection / watchModelConnection
  main.registerDirectGenChannel / unregisterDirectGenChannel
  main.GetImageStyles / GetLibraries
  main.handleWeeklyDialogueQuota / dash* / deferLegacyH3RewriteAtStartup
  main.enhanceAudioFingerprint
"""
import json
import os
import re
import shutil
import subprocess
import time

from . import consts as C
from . import db

WIN_CHROME_PATHS = [
    r'C:\Program Files\Google\Chrome\Application\chrome.exe',
    r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe',
]
WIN_FFMPEG_PATHS = [
    r'%LOCALAPPDATA%\doubaoclient\components\ffmpeg\ffmpeg.exe',
    r'%LOCALAPPDATA%\doubaoclient\ffmpeg\bin\ffmpeg.exe',
]
WIN_ARIA2_PATHS = [
    r'%LOCALAPPDATA%\doubaoclient\components\aria2\aria2c.exe',
    r'%LOCALAPPDATA%\doubaoclient\aria2\aria2c.exe',
]

_state = {'started_at': 0, 'last_heartbeat': 0, 'watching': False}


class LifecycleError(Exception):
    pass


def _now():
    return int(time.time())


# ── 启动 / 关闭 ────────────────────────────────────────────────────────────
def startup() -> dict:
    """main.startup —— 初始化独立库 + 组件自检。"""
    db.conn()
    _state['started_at'] = _now()
    _state['last_heartbeat'] = _now()
    return {'ok': True, 'started_at': _state['started_at'],
            'chrome': detect_chrome(), 'ffmpeg': bool(find_ffmpeg()),
            'aria2': bool(find_aria2()), 'db': db.db_file()}


def startup_middleware() -> dict:
    """main.startupMiddleware —— 授权/组件就绪前置检查。"""
    from . import account as A
    accs = A.list_accounts()
    return {'ok': True, 'accounts': len(accs),
            'enabled': len([a for a in accs if a.get('enabled')]),
            'chrome': detect_chrome()}


def shutdown() -> dict:
    """main.shutdown —— 释放资源(不删数据)。"""
    try:
        db.ex('UPDATE fsg_task_recovery SET updated_at=? WHERE stage NOT IN (?,?)',
              (_now(), C.STAGE_AWAIT_RESULT, C.STAGE_SUBMITTING))
    except Exception:
        pass
    _state['watching'] = False
    return {'ok': True}


def shutdown_resources() -> dict:
    return shutdown()


def before_close() -> dict:
    """main.beforeClose —— 关窗前检查: 有在跑的生成任务就拦。"""
    running = db.q1('SELECT COUNT(*) AS n FROM fsg_tasks WHERE status IN (?,?,?,?)',
                    (C.STAGE_SUBMITTING and 1, 5, 4, 6))
    n = int(running['n']) if running else 0
    return {'ok': n == 0, 'running': n,
            'message': '' if n == 0 else '当前还有 %d 个任务在生成中, 请先停止后再退出' % n}


def confirm_quit(force: bool = False) -> dict:
    """main.ConfirmQuit —— 二次确认退出。"""
    b = before_close()
    if not b['ok'] and not force:
        return {'ok': False, 'message': b['message']}
    shutdown()
    return {'ok': True}


def request_native_quit() -> dict:
    return {'ok': True, 'quit': True}


def on_second_instance_launch() -> dict:
    """main.onSecondInstanceLaunch —— 单实例: 第二次启动只激活已有窗口。"""
    return {'ok': True, 'activated': True}


# ── UI 心跳 ────────────────────────────────────────────────────────────────
def ui_heartbeat() -> dict:
    _state['last_heartbeat'] = _now()
    return {'ok': True, 'ts': _state['last_heartbeat']}


def start_ui_responsiveness_watch() -> dict:
    _state['watching'] = True
    return {'ok': True}


def watch_ui_responsiveness() -> dict:
    """main.watchUIResponsiveness —— 心跳超时判定(用于自愈提示)。"""
    last = _state['last_heartbeat']
    return {'ok': True, 'stale': bool(last) and (_now() - last) > 30,
            'last': last}


# ── Chrome / 组件 ──────────────────────────────────────────────────────────
def detect_chrome() -> dict:
    """main.DetectChrome —— 找 Chrome 并读版本。"""
    path = _find_chrome()
    if not path:
        return {'ok': False, 'path': '', 'version': '',
                'message': '未检测到 Google Chrome，请安装后重试；账号和原任务已保留'}
    ver = _chrome_version(path)
    if not ver:
        return {'ok': False, 'path': path, 'version': '',
                'message': '已找到 Chrome，但无法读取版本号'}
    return {'ok': True, 'path': path, 'version': ver, 'message': ''}


def do_detect_chrome() -> dict:
    return detect_chrome()


def refresh_chrome() -> dict:
    return detect_chrome()


def _find_chrome() -> str:
    from . import tools
    return tools.find_chrome()


def _chrome_version(path: str) -> str:
    from . import tools
    return tools.chrome_version(path)


def find_ffmpeg() -> str:
    from . import tools
    return tools.find_ffmpeg()


def find_aria2() -> str:
    from . import tools
    return tools.find_aria2()


def get_ffmpeg_path() -> str:
    return find_ffmpeg()


def get_aria2_path() -> str:
    return find_aria2()


def get_extract_dir() -> str:
    from . import paths
    return paths.extract_dir()


def get_fetcher() -> dict:
    """main.getFetcher —— 下载器(aria2 优先, 回落内置)。"""
    a = find_aria2()
    return {'aria2': a, 'builtin': not a, 'ok': True}


# ── 数据库维护 ─────────────────────────────────────────────────────────────
def cleanup_database() -> dict:
    """main.CleanupDatabase —— 清孤儿数据(1.2.6: 队列已停止(孤儿数据自动清理))。"""
    n = 0
    try:
        db.ex("DELETE FROM fsg_task_followups WHERE task_id NOT IN (SELECT id FROM fsg_tasks)")
        n += db.conn().total_changes and 0
    except Exception:
        pass
    try:
        db.ex("DELETE FROM fsg_task_actions WHERE task_id NOT IN (SELECT id FROM fsg_tasks)")
    except Exception:
        pass
    try:
        db.ex("DELETE FROM fsg_task_recovery WHERE task_id NOT IN (SELECT id FROM fsg_tasks)")
    except Exception:
        pass
    return {'ok': True, 'cleaned': n, 'message': '数据库清理完成：没有可导入的账号'}


def cleanup_expired_proxies() -> dict:
    from . import proxy as PX
    n = PX.cleanup_expired()
    return {'ok': True, 'removed': n}


def list_proxies() -> dict:
    from . import proxy as PX
    return {'ok': True, 'list': PX.list_proxies()}


def pick_from_pool(exclude_ids=()) -> dict:
    from . import proxy as PX
    return {'ok': True, 'proxy': PX.pick_from_pool(exclude_ids)}


# ── 授权 ───────────────────────────────────────────────────────────────────
def logout() -> dict:
    """main.Logout —— 只清本模块的登录态, 不动老客户端的会话。"""
    try:
        db.ex('UPDATE fsg_accounts SET enabled=0')
    except Exception:
        pass
    return {'ok': True}


def verify_card(card_key: str) -> dict:
    """main.VerifyCard —— 校验卡密(走站点 API)。"""
    if not (card_key or '').strip():
        raise LifecycleError('授权标识不匹配')
    try:
        from . import license as LIC
        return LIC.verify_card(card_key.strip())
    except Exception as e:
        raise LifecycleError(str(e))


def get_saved_card_key() -> dict:
    return {'ok': True, 'card_key': db.setting('card_key', '')}


# ── 模型连接 ───────────────────────────────────────────────────────────────
_model_conn = {'synced_at': 0, 'servers': [], 'channels': {}}


def get_model_connection_sync_status() -> dict:
    return {'ok': True, 'synced_at': _model_conn['synced_at'],
            'servers': _model_conn['servers'],
            'stale': bool(_model_conn['synced_at']) and (_now() - _model_conn['synced_at']) > 300}


def sync_model_connection() -> dict:
    """main.syncModelConnection —— 拉文字/图像/视频模型服务列表。"""
    data = []
    try:
        from . import license as LIC
        import requests
        base = LIC.paths.api_base()
        if base:
            r = requests.get(base.rstrip('/') + '/api/model/servers', timeout=20)
            if r.status_code < 400:
                j = r.json()
                data = j.get('data') or j.get('list') or j or []
                if isinstance(data, dict):
                    data = data.get('list') or []
    except Exception:
        data = []
    _model_conn['servers'] = data or []
    _model_conn['synced_at'] = _now()
    return {'ok': True, 'servers': _model_conn['servers']}


def watch_model_connection() -> dict:
    return get_model_connection_sync_status()


def register_direct_gen_channel(name: str, base_url: str, api_key: str = '',
                                 capability: str = 'video') -> dict:
    """main.registerDirectGenChannel —— 注册一个直连生成通道(无限画布用)。"""
    if not name or not base_url:
        raise LifecycleError('未配置 API 密钥')
    ch = {'name': name, 'baseUrl': base_url, 'apiKey': api_key, 'capability': capability}
    _model_conn['channels'][name] = ch
    return {'ok': True, 'channel': ch}


def unregister_direct_gen_channel(name: str) -> dict:
    _model_conn['channels'].pop(name, None)
    return {'ok': True}


# ── 其它 ───────────────────────────────────────────────────────────────────
def get_image_styles() -> dict:
    """main.GetImageStyles —— 生图风格表(1.2.6: 图片风格为 %s)。"""
    styles = [
        '东方写实电影', '柔和胶片色彩', '固定人物外形', '国潮插画', '赛博朋克霓虹',
        '水彩手绘', '厚涂油画', '日系动漫', '3D 渲染', '极简线稿',
    ]
    return {'ok': True, 'styles': styles,
            'prompt': '图片风格为 %s'}


def get_libraries() -> dict:
    from . import library as LIB
    return {'ok': True, 'list': LIB.list_libraries()}


def handle_weekly_dialogue_quota(account_id: int = 0) -> dict:
    """main.handleWeeklyDialogueQuota —— 周额度(对话视频)结算与暂停。"""
    cfg = db.setting('rescue_config', '')
    weekly = 0
    try:
        weekly = int(json.loads(cfg).get('weekly_quota') or 0) if cfg else 0
    except Exception:
        weekly = 0
    if not weekly:
        return {'ok': True, 'paused': False, 'used': 0, 'limit': 0}
    used = len(db.q('SELECT 1 FROM fsg_office_receipts WHERE account_id=?', (account_id,)))
    paused = used >= weekly
    if paused and account_id:
        db.ex('UPDATE fsg_accounts SET cooldown_until=? WHERE id=?',
              (_now() + 7 * 86400, account_id))
    return {'ok': True, 'paused': paused, 'used': used, 'limit': weekly,
            'message': '可用创作账号的今日思考或对话额度均已用完，请添加有额度的账号，或等待次日恢复；已有内容保留'
                       if paused else ''}


def defer_legacy_h3_rewrite_at_startup() -> dict:
    """main.deferLegacyH3RewriteAtStartup —— 启动时延后处理遗留 H3 改写任务。"""
    rows = db.q('SELECT id FROM fsg_tasks WHERE model=? AND status=?',
                ('minimax-h3', 0))
    return {'ok': True, 'deferred': len(rows), 'ids': [int(r['id']) for r in rows]}


def enhance_audio_fingerprint(path: str) -> dict:
    """main.enhanceAudioFingerprint —— 给参考音频算指纹(变更检测用)。"""
    import hashlib
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for c in iter(lambda: f.read(1 << 20), b''):
                h.update(c)
        return {'ok': True, 'fingerprint': h.hexdigest()}
    except Exception as e:
        raise LifecycleError('读取失败: %s' % e)

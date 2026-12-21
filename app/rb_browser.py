# -*- coding: utf-8 -*-
"""RB工作流 · 平台浏览器登录台(2026-12-13)。

爱思(Pavo) 原版是「内嵌浏览器人工登录」—— 助手开一个浏览器页让人自己登录,
登录完把 token 抓走。我们没有 QtWebEngine, 用客户端现成的 Playwright + Chromium
开一个**可见**窗口做同样的事:

  ① 打开平台登录页(爱思 https://app.pavo-ai.cn)
  ② 用户自己在窗口里登录(短信/邮箱/扫码, 平台自己弹验证码)
  ③ 轮询 localStorage / cookie, 抓出 token
  ④ 回传服务器 + 本机留档

抓不到就手动粘贴(token 优先, 其次 Cookie), 原版也是留了手工兜底。
"""
import json
import os
import re
import time

# 各平台登录页 + token 可能的存放位置(按优先级)
PLATFORM_LOGIN = {
    'aisi': {
        'url': 'https://app.pavo-ai.cn',
        'origin': 'https://app.pavo-ai.cn',
        'local_keys': ['token', 'access_token', 'accessToken', 'Authorization',
                       'user_token', 'satoken', 'userInfo'],
        'cookie_names': ['token', 'access_token', 'jwt', 'satoken', 'SESSION'],
    },
    # RH 国内/国际: 直接开 SSO 登录页(一次到位, 不用自己找登录按钮)。
    # 抓取清单说明:
    #   Rh-Accesstoken   登录态 access token(JWT) —— 网页通道所有接口的 Bearer
    #   Rh-Refreshtoken  刷新令牌 —— access token 过期后靠它续期, 否则每次都要重新登录
    #   Rh-Expire-In     过期时间戳
    #   Rh-Identify      客户端标识(部分接口要带)
    #   currentTeamId    团队 id(非 0 时要作为 X-Team-Id 头)
    'rh_cn': {
        'url': 'https://www.runninghub.cn/sso-login',
        'origin': 'https://www.runninghub.cn',
        'local_keys': ['Rh-Accesstoken', 'Rh-AccessToken', 'access_token', 'token'],
        'cookie_names': ['token', 'access_token', 'jwt'],
        'refresh_key': 'Rh-Refreshtoken',
        'expire_key': 'Rh-Expire-In',
        'identify_key': 'Rh-Identify',
        'team_key': 'currentTeamId',
    },
    'rh_intl': {
        'url': 'https://www.runninghub.ai/zh-cn/sso-login',
        'origin': 'https://www.runninghub.ai',
        'local_keys': ['Rh-Accesstoken', 'Rh-AccessToken', 'access_token', 'token'],
        'cookie_names': ['token', 'access_token', 'jwt'],
        'refresh_key': 'Rh-Refreshtoken',
        'expire_key': 'Rh-Expire-In',
        'identify_key': 'Rh-Identify',
        'team_key': 'currentTeamId',
    },
}

# localStorage 里像 token 的值(排除 json 对象 / 太短)
_TOKEN_RE = re.compile(r'^[A-Za-z0-9_\-\.]{16,}$')


def _browser_gone(page, context) -> bool:
    """浏览器窗口是不是已经被客户手动关掉了。

    2026-12-21(第七批-1): Playwright 里客户关掉窗口 = 浏览器进程退出 → 连接断开,
    之后 page/context 的任何调用都会抛 "Target page, context or browser has been closed"。
    原来登录循环把异常当"还没抓到 token"吞掉, 结果空转到 300 秒超时, 页面上的
    「登录中…」一直不消失 —— 客户早就关了浏览器, 界面还在转。

    这里只认**明确的证据**(page 明确 closed / context 取不到页面 / browser 断开),
    不猜、不靠异常次数拍脑袋, 免得把正常登录误判成"被关掉了"。
    """
    try:
        if page.is_closed():
            return True
    except Exception:  # noqa: BLE001 连接已断 → 页面必然不在了
        return True
    try:
        pages = context.pages
    except Exception:  # noqa: BLE001 context 已随浏览器一起销毁
        return True
    if pages is None:
        return True
    try:
        br = getattr(context, 'browser', None)
        if br is not None and not br.is_connected():
            return True
    except Exception:  # noqa: BLE001
        return True
    return False


def _pick_token(values, keys):
    """从 localStorage/cookie 里挑最像 token 的一个。"""
    for key in keys:
        value = values.get(key)
        if isinstance(value, str) and _TOKEN_RE.match(value.strip()):
            return value.strip()
    for key, value in values.items():
        if isinstance(value, str) and _TOKEN_RE.match(value.strip()):
            if len(value.strip()) >= 24:
                return value.strip()
    return ''


def _collect(page, cfg):
    """从页面里抓 token + 刷新令牌 + cookie + 团队 id。"""
    out = {'token': '', 'refresh_token': '', 'team_id': '', 'identify': '',
           'expires_at': '', 'cookies': '', 'raw': {}}
    try:
        storage = page.evaluate(
            '() => { const o = {}; try { for (let i = 0; i < localStorage.length; i++) {'
            ' const k = localStorage.key(i); o[k] = localStorage.getItem(k); } } catch (e) {}'
            ' return o; }')
    except Exception:  # noqa: BLE001
        storage = {}
    if isinstance(storage, dict):
        out['raw'] = {k: (v[:60] if isinstance(v, str) else '') for k, v in storage.items()}
        out['token'] = _pick_token(storage, cfg['local_keys'])
        for key, field in (('refresh_key', 'refresh_token'), ('expire_key', 'expires_at'),
                           ('identify_key', 'identify'), ('team_key', 'team_id')):
            name = cfg.get(key)
            if name and isinstance(storage.get(name), str):
                out[field] = storage[name].strip()
    try:
        cookies = page.context.cookies()
    except Exception:  # noqa: BLE001
        cookies = []
    jar = {}
    for cookie in cookies:
        jar[str(cookie.get('name'))] = str(cookie.get('value'))
    out['cookies'] = '; '.join('%s=%s' % (k, v) for k, v in jar.items() if v)
    if not out['token']:
        out['token'] = _pick_token(jar, cfg['cookie_names'])
    # 刷新令牌有时只在 cookie 里
    if not out['refresh_token'] and cfg.get('refresh_key'):
        out['refresh_token'] = str(jar.get(cfg['refresh_key']) or '').strip()
    return out


def _verify(token: str, platform: str, log=None) -> dict:
    """拿抓到的 token 打一次官网接口验活, 并读出账号身份。

    RH: POST /uc/getUserInfo {userId: jwt.sub} → code=0 才算真登录。
    """
    if not token:
        return {'ok': False}
    try:
        from .rb_client import RhClient, RbError
        client = RhClient(platform, token)
        info = client.check_account()
    except Exception as e:  # noqa: BLE001
        if log:
            log('登录态验活失败: %s' % str(e)[:120])
        return {'ok': False, 'error': str(e)[:120]}
    data = info if isinstance(info, dict) else {}
    account = str(data.get('mobile') or data.get('email') or '')
    return {'ok': bool(account), 'account': account,
            'user_id': str(data.get('user_id') or ''),
            'nickname': str(data.get('nickname') or ''),
            'member_type': str(data.get('member_type') or '')}


def login(platform: str, timeout: int = 300, on_status=None, log=None):
    """开浏览器让用户登录, 抓到 token 返回 {'token','cookies','raw'}。

    on_status(text): 给 UI 报进度(如「请在弹出的窗口里登录爱思账号」)。
    """
    cfg = PLATFORM_LOGIN.get(platform)
    if not cfg:
        raise ValueError('该平台不支持浏览器登录: %s' % platform)
    log = log or (lambda msg: None)

    from . import paths
    from .engine import chromium as chromium_mod

    # 登录用**一次性 profile**(干净的 cookie 罐):
    # 复用常驻 profile 的话, 页面还登着上一个账号 → 点登录会直接跳回那个账号,
    # 必须关掉 EXE 重开才能登第二个(客户 2026-12-17 报的)。用临时 profile 就always 是登录页。
    import tempfile
    tmp_login = tempfile.mkdtemp(prefix='rb_login_%s_' % platform)
    profile = os.path.join(tmp_login, 'p')
    os.makedirs(profile, exist_ok=True)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RuntimeError('未安装 Playwright, 无法打开登录窗口')

    pw = sync_playwright().start()
    context = None
    try:
        kwargs = {
            'user_data_dir': profile,
            'args': chromium_mod.launch_args([], visible=True),
            'viewport': {'width': 1400, 'height': 900},
            'locale': 'zh-CN',
            'headless': False,
        }
        exe = chromium_mod.ensure(log=log)
        if exe:
            kwargs['executable_path'] = exe
        context = pw.chromium.launch_persistent_context(**kwargs)
        page = context.pages[0] if context.pages else context.new_page()
        if on_status:
            on_status('请在弹出的浏览器窗口里登录 %s 账号(登录成功后自动捕获)' % platform)
        log('打开登录页: %s' % cfg['url'])
        page.goto(cfg['url'], wait_until='domcontentloaded', timeout=60000)

        deadline = time.time() + timeout
        last_seen = ''
        miss = 0
        while time.time() < deadline:
            try:
                found = _collect(page, cfg)
                miss = 0
            except Exception:  # noqa: BLE001
                found = {'token': '', 'cookies': '', 'raw': {}}
                miss += 1
            # 2026-12-21(第七批-1): 客户手动把浏览器关了 → 立刻收工, 别空转到超时,
            #   否则界面上的「登录中…」一直不消失(客户早就关了, 界面还在转)。
            #   连续 2 次读不到 + 浏览器确实不在了 → 判定"被手动关闭"。
            if miss >= 2 and _browser_gone(page, context):
                msg = '浏览器窗口已被关闭, 已取消登录(要继续请重新点「浏览器登录」)'
                if on_status:
                    on_status(msg)
                log('检测到浏览器窗口已被手动关闭, 取消登录')
                raise RuntimeError(msg)
            token = str(found.get('token') or '')
            if token and token != last_seen:
                # 抓到 token 不等于能用: 必须打一次接口验活, 否则可能抓到
                # 上次登录留下的过期 localStorage。验活失败就继续等用户登录。
                live = _verify(token, platform, log=log)
                if live.get('ok'):
                    found.update(live)
                    found['token'] = token
                    if on_status:
                        on_status('已捕获登录凭据(%s)' % (live.get('account') or platform))
                    log('捕获到可用登录态: %s' % (live.get('account') or platform))
                    return found
                last_seen = token
                if log:
                    log('读到登录信息但尚未通过验活, 继续等待(可能是上次的残留)')
                if on_status:
                    on_status('已读到登录信息, 正在核对是否登录成功…')
            time.sleep(2)
        raise RuntimeError('登录超时, 未捕获到可用登录态(可手动粘贴 token / Cookie)')
    finally:
        try:
            if context is not None:
                context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            pw.stop()
        except Exception:  # noqa: BLE001
            pass


def fetch_output(platform: str, filename: str, subfolder: str = '',
                 timeout: int = 120, log=None, account_name: str = ''):
    """用账号的浏览器登录态取 ComfyUI 容器里的原始输出文件(无 RH 水印)。

    厂商就是全程开浏览器、在 ComfyUI 输出面板里抓 /view 文件; 我们这里复用同一个
    登录 profile, 在页面里 fetch('/view?...', {credentials:'include'}) 拿字节。
    返回 bytes(空 = 没取到)。
    """
    log = log or (lambda msg: None)
    if not filename:
        return b''
    from . import paths
    from .engine import chromium as chromium_mod

    # 2026-12-18: profile 按账号隔离(原来只按平台 → 多账号并发会串 cookie)
    from .rb_web_run import _profile_key
    profile = paths.profiles_dir(_profile_key(platform, account_name))
    if not os.path.isdir(profile):
        return b''
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return b''
    pw = sync_playwright().start()
    context = None
    try:
        kwargs = {
            'user_data_dir': profile,
            'args': chromium_mod.launch_args([], visible=False),
            'viewport': {'width': 1280, 'height': 800},
            'locale': 'zh-CN',
            'headless': True,
        }
        exe = chromium_mod.ensure(log=log)
        if exe:
            kwargs['executable_path'] = exe
        try:
            context = pw.chromium.launch_persistent_context(**kwargs)
        except Exception as e:
            # 登录用的浏览器窗口还开着 → 同 profile 起不来(Chromium profile 锁)。
            # 复制一份到临时目录再试(cookie 会一起带走)。
            import shutil
            import tempfile
            tmp = tempfile.mkdtemp(prefix='rb_profile_')
            try:
                shutil.copytree(profile, os.path.join(tmp, 'p'), dirs_exist_ok=True)
                kwargs['user_data_dir'] = os.path.join(tmp, 'p')
                context = pw.chromium.launch_persistent_context(**kwargs)
                log('原 profile 被占用, 已复制一份再试')
            except Exception:
                raise e
        page = context.pages[0] if context.pages else context.new_page()
        origin = (PLATFORM_LOGIN.get(platform) or {}).get('origin') or 'https://www.runninghub.cn'
        page.goto(origin, wait_until='domcontentloaded', timeout=60000)
        js = """async ([fn, sub, type]) => {
            const q = new URLSearchParams({filename: fn, subfolder: sub || '', type: type || 'output'});
            const r = await fetch('/view?' + q.toString(), {credentials: 'include'});
            if (!r.ok) return {code: r.status, size: 0};
            const buf = new Uint8Array(await r.arrayBuffer());
            let bin = ''; const chunk = 0x8000;
            for (let i = 0; i < buf.length; i += chunk) {
                bin += String.fromCharCode.apply(null, buf.subarray(i, i + chunk));
            }
            return {code: 200, size: buf.length, b64: btoa(bin)};
        }"""
        res = page.evaluate(js, [str(filename), str(subfolder or ''), 'output'])
        if not isinstance(res, dict) or not res.get('b64'):
            return b''
        import base64
        data = base64.b64decode(res['b64'])
        log('浏览器会话取到原始文件 %s (%d bytes)' % (filename, len(data)))
        return data
    except Exception as e:  # noqa: BLE001 取不到不影响主流程
        log('浏览器会话取原始文件失败: %r' % (e,))
        return b''
    finally:
        try:
            if context is not None:
                context.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass


def parse_manual(text: str):
    """手动粘贴的凭据 → {'token','cookies'}。

    接受三种: 纯 token / Cookie 串 / JWT=xxx / JSON
    """
    raw = (text or '').strip()
    if not raw:
        return {'token': '', 'cookies': ''}
    if raw.startswith('{'):
        try:
            data = json.loads(raw)
            for key in ('token', 'access_token', 'accessToken', 'jwt'):
                if data.get(key):
                    return {'token': str(data[key]), 'cookies': ''}
        except ValueError:
            pass
    if raw.lower().startswith('jwt='):
        return {'token': raw[4:].strip(), 'cookies': raw}
    if '=' in raw and ';' in raw:
        return {'token': '', 'cookies': raw}
    return {'token': raw, 'cookies': ''}

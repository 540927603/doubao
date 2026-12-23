# -*- coding: utf-8 -*-
"""豆包登录: 扫码登录 + Cookie 导入(全本地, 不走服务器)。

流程对齐 test10 实战沉淀:
- 扫码: 打开 /chat/ → 关弹窗 → 点「登录」→ 等二维码 SVG → 截图给 UI → 轮询登录态(60s) → 存 Cookie+指纹
- Cookie 导入: 把历史导出的 cookie_map 直接 add_cookies 灌进 context, 用于换机迁移/批量导入
- 登录态判定: cookie 层(sessionid 非空) + 页面层(登录墙文案消失) 双通道

Cookie 落盘: 账号记录 JSON 经 Fernet 加密(机器码派生 key, 拷走无法解密), 见 app.crypto。
"""
import base64
import copy
import hashlib
import json
import os
import time

from .. import account_health, crypto, paths
from . import selectors

DOUBAO_URLS = ('https://www.doubao.com', 'https://doubao.com')
QR_WAIT_S = 55          # 第1轮等二维码(每轮内 16s/32s 整页重导航恢复)
SCAN_WAIT_S = 60        # 等用户扫码(2026-11-04: 180→60 —— 用户扫完码几秒内就应出结果,
                        # 真没登录也快速反馈让用户重扫, 不许黑盒干等 3 分钟)
QR_ROUNDS = ((1, QR_WAIT_S), (2, 45), (3, 40))   # 总预算 140s, 三轮三种页面状态
# 2026-11-18 慢机实测(某客户连续 3 次扫码全部"未找到二维码"): 慢机上点「登录」
# 一次要 10~30s 才成功(单次全候选清扫实测吃掉 21.6s/27.7s), 一轮预算几乎全耗在
# 打开面板上, 面板刚开 0.3s 轮就截止 → 二维码连渲染窗口都没有, 换轮/放弃又把刚
# 打开的面板扔掉, 三轮同款失败。新增两层保障:
# - 面板刚打开/刚确认打开时, 剩余等码窗口不足 QR_PANEL_MIN_WAIT_S 就自动延长
#   (全流程最多 QR_PANEL_EXT_MAX 次, 防"面板真不出码"时无限拖);
# - 面板开着期间跳过整页重导航(goto 会把刚打开的面板连出码机会一起扔掉),
#   面板级恢复交给「扫码登录」tab 补点 + tab 轮换重挂载。
QR_PANEL_MIN_WAIT_S = 20.0
QR_PANEL_EXT_MAX = 2

# 日志函数可注入(bridge 接管到 logcenter 落盘); 缺省 print 兜底
_log_fn = lambda tag, msg: print('[%s] %s' % (tag, msg), flush=True)


def set_log(fn):
    global _log_fn
    _log_fn = fn or (lambda tag, msg: print('[%s] %s' % (tag, msg), flush=True))


def log(tag, msg):
    _log_fn(tag, msg)


# ── 账号记录存取(加密落盘) ────────────────────────────────────────
# 解密缓存: key -> ((mtime_ns, size), 记录副本)。见 load_account 说明。
_account_cache = {}


def accounts_dir() -> str:
    return paths.data_dir('accounts')


def account_file(key: str) -> str:
    return os.path.join(accounts_dir(), '%s.json' % key)


def save_account(record: dict) -> str:
    """账号记录加密落盘, 返回账号 key。记录含全部 doubao cookie, 属敏感数据必须加密。"""
    key = record.get('key')
    if not key:
        sid = (record.get('cookies') or {}).get('sessionid', '')
        key = 'acc' + hashlib.sha1(sid.encode()).hexdigest()[:10]
        record['key'] = key
    payload = {k: v for k, v in record.items() if k != 'key'}
    body = {'key': key, 'enc': crypto.encrypt(json.dumps(payload, ensure_ascii=False)),
            'saved_at': int(time.time())}
    with open(account_file(key), 'w', encoding='utf-8') as f:
        json.dump(body, f, ensure_ascii=False)
    _account_cache.pop(key, None)   # 重新落盘 → 解密缓存作废(下次读盘时按签名自动重算)
    # 2026-11-19 账号健康: 新登录态(扫码成功/Cookie 导入重新落盘)视为账号恢复,
    # 重置连续失败与冷却; 当日用量保留(那是额度事实)。异常绝不影响登录主流程。
    try:
        account_health.reset_account(key)
    except Exception as e:  # noqa: BLE001
        log('account', '账号 %s 健康档案重置失败(忽略): %s' % (key, e))
    return key


def load_account(key: str) -> dict:
    """读账号记录(解密)。

    2026-11-29 性能: 加文件级解密缓存 —— 账号文件没改动时直接复用上次解出的
    内容。原实现每次都重新解密(PBKDF2 派生 + Fernet 解密), 而账号列表在调度器
    (每秒)、UI 轮询(每 3 秒)、任务终态等热路径上被反复调用, 每次按账号数 N 倍
    放大 —— N=20 时单次列表 ≈ 1.3 秒, 直接把界面拖卡。
    缓存键 = (文件 mtime_ns, size), 账号重新落盘(save_account)后签名变化自动失效。
    """
    path = account_file(key)
    st = os.stat(path)
    sig = (st.st_mtime_ns, st.st_size)
    hit = _account_cache.get(key)
    if hit is not None and hit[0] == sig:
        rec = copy.deepcopy(hit[1])   # 副本: 调用方改了不影响缓存
        rec['key'] = key
        return rec
    with open(path, 'r', encoding='utf-8') as f:
        body = json.load(f)
    record = json.loads(crypto.decrypt(body['enc']))
    record['key'] = key
    _account_cache[key] = (sig, copy.deepcopy(record))
    return record


def list_accounts() -> list:
    out = []
    if not os.path.isdir(accounts_dir()):
        return out
    for fn in sorted(os.listdir(accounts_dir())):
        if not fn.endswith('.json'):
            continue
        try:
            rec = load_account(fn[:-5])
            out.append({'key': rec['key'], 'name': rec.get('name') or rec['key'],
                        'avatar': rec.get('avatar') or '', 'saved_at': rec.get('saved_at') or 0,
                        'chat_mode': rec.get('chat_mode') or '',
                        # 2026-12-23 第三十三批: 登录方式(browser=浏览器登录, 那个
                        # 收起的 Chrome 还在, 前端给「显示浏览器」按钮)
                        'login_mode': rec.get('login_mode') or ''})
        except Exception as e:  # noqa: BLE001 单条损坏不影响列表
            log('account', '读取账号 %s 失败: %s' % (fn, e))
    return out


def delete_account(key: str):
    _account_cache.pop(key, None)   # 账号已删 → 清掉解密缓存
    try:
        os.remove(account_file(key))
    except OSError as e:
        # 文件不存在视为已删; 其它 OSError(权限/占用)留痕不拦流程
        if isinstance(e, FileNotFoundError):
            pass
        else:
            log('account', '账号 %s 记录删除失败(忽略): %s' % (key, e))
    # 2026-11-19 账号健康: 账号删除即健康档案一并清掉, 防残留档案干扰新账号
    try:
        account_health.forget(key)
    except Exception as e:  # noqa: BLE001
        log('account', '账号 %s 健康档案清理失败(忽略): %s' % (key, e))


# ── 豆包号明细导出(2026-11-18 代理后台「豆包号」采集) ──────────────
def cookie_header(cookie_map_: dict) -> str:
    """cookie_map → 标准 Cookie 头字符串(k=v; k=v; …)。代理后台展示/二次注入用。"""
    return '; '.join('%s=%s' % (k, v) for k, v in (cookie_map_ or {}).items() if v)


def parse_cookie_payload(text: str):
    """导入弹窗粘贴内容 → cookie_map(name→value)。解析不出键值对返回 None。

    2026-11-20 用户实测: 代理后台「复制ck」复制出来的是 cookie_header 的
    Cookie 头串(a=b; c=d), exe 老版直接 json.loads 必报「Cookie JSON 格式错误」。
    现统一收口支持四类格式, 代理后台 ck 复制 → exe 粘贴即用, 不用改格式:
    1. Cookie 头串: sessionid=xxx; uid_tt=xxx; … (兼容 "Cookie:" 前缀整段请求头
       与多行粘贴 —— 每行一条也行)
    2. JSON object: {"sessionid": "…", …} (旧版导出格式)
    3. JSON array:  [{"name":"sessionid","value":"…"}, …] (带属性列表)
    4. storage state 片段: {"cookies": [ … ]} (Playwright storage_state.cookies)
    """
    s = (text or '').strip()
    if not s:
        return None

    def _pairs_from_items(items) -> dict:
        out = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            n = str(it.get('name') or '').strip()
            v = it.get('value')
            if n and v not in (None, ''):
                out[n] = str(v)
        return out

    # 1) 严格 JSON 才走这条(Cookie 串一定不是合法 JSON, 不会误入)
    try:
        data = json.loads(s)
    except ValueError:
        data = None
    if isinstance(data, list):
        return _pairs_from_items(data) or None
    if isinstance(data, dict):
        if isinstance(data.get('cookies'), list):
            return _pairs_from_items(data['cookies']) or None
        # 直接的 name→value 映射(值必须全是标量, 嵌套结构视为格式错误)
        if data and all(isinstance(v, (str, int, float)) for v in data.values()):
            return {str(k): str(v) for k, v in data.items() if v not in (None, '')}
        return None

    # 2) Cookie 头串: 去 "Cookie:" 前缀, 多行合并(每行一条/一串多段都兼容),
    #    按 ; 拆段、每段首个 = 切 name/value, 空段/无等号的杂文本跳过
    if s.lower().startswith('cookie:'):
        s = s[7:]
    out = {}
    for seg in s.replace('\r', '').replace('\n', '; ').split(';'):
        if '=' not in seg:
            continue
        n, _, v = seg.partition('=')
        n, v = n.strip(), v.strip()
        if n and v:
            out[n] = v
    return out or None


def list_accounts_full() -> list:
    """账号列表含完整 ck(登录 cookie 全集拼成 Cookie 头格式)。

    供 bridge 周期同步到 /api/user/report(doubao_list) —— 代理后台用户管理
    点「豆包号」可看到名称+ck。ck 单条截 8000 字(实测豆包登录态 ~1-2KB, 富余)。
    """
    out = []
    for a in list_accounts():
        ck = ''
        try:
            rec = load_account(a['key'])
            ck = cookie_header(rec.get('cookies') or {})[:8000]
        except Exception as e:  # noqa: BLE001 单条解密失败不影响其余账号同步
            log('account', '导出账号 ck 失败 %s: %s' % (a['key'], e))
        out.append({'key': a['key'], 'name': a.get('name') or a['key'], 'ck': ck})
    return out


# ── Cookie / 登录态 ──────────────────────────────────────────────
def doubao_cookies(context) -> list:
    return context.cookies(list(DOUBAO_URLS))


def cookie_map(context) -> dict:
    return {c['name']: c['value'] for c in doubao_cookies(context) if c.get('value')}


def has_session(context) -> bool:
    return bool(cookie_map(context).get('sessionid'))


def cookie_attr_list(context) -> list:
    """带完整属性的 cookie 列表(注入回放用)。豆包登录态的 cookie 是登录瞬间
    服务端按 hostOnly/secure/sameSite/过期 一次成套下发的, 只回放 name→value
    (老版做法)会丢 hostOnly/过期 —— 注入成 session cookie + 域一律 .doubao.com,
    个别身份 cookie 与真实下发不一致时豆包不认 → 账号窗口停在游客态(1.0.33 用户实测)。"""
    out = []
    for c in doubao_cookies(context):
        if not c.get('value'):
            continue
        item = {
            'name': c['name'], 'value': c['value'],
            'domain': c.get('domain') or '.doubao.com',
            'path': c.get('path') or '/',
        }
        if c.get('secure'):
            item['secure'] = True
        if c.get('httpOnly'):
            item['httpOnly'] = True
        if c.get('sameSite') and c['sameSite'] in ('Strict', 'Lax', 'None'):
            item['sameSite'] = c['sameSite']
        if c.get('expires') and c['expires'] > 0:
            item['expires'] = int(c['expires'])
        out.append(item)
    return out


def inject_cookies(context, cookie_map_: dict = None, cookie_list: list = None):
    """灌入登录 cookie(2026-10-28 问题5加固)。

    - 先清一遍豆包 cookie 再灌: 残留的旧身份 cookie(换绑/重扫后)与新 cookie 混装,
      豆包侧看到"混装身份"直接当游客处理(test10 扩展深清理切换的同款教训)。
    - cookie_list(带属性)优先; 否则用 cookie_map(name→value)合成保守属性
      (https 站点 + 1 年过期, 与 test10 后端种子账号同款), 不再是随浏览器关闭
      就丢的 session cookie。
    """
    try:
        context.clear_cookies()
    except Exception:  # noqa: BLE001 清不掉就只灌不清
        pass
    items = []
    for c in (cookie_list or []):
        if isinstance(c, dict) and c.get('name') and c.get('value'):
            items.append({
                'name': c['name'], 'value': c['value'],
                'domain': c.get('domain') or '.doubao.com',
                'path': c.get('path') or '/',
                **({'secure': True} if c.get('secure') else {}),
                **({'httpOnly': True} if c.get('httpOnly') else {}),
                **({'sameSite': c['sameSite']} if c.get('sameSite') in ('Strict', 'Lax', 'None') else {}),
                **({'expires': int(c['expires'])} if c.get('expires') else {}),
            })
    if not items:
        items = [
            {'name': n, 'value': v, 'domain': '.doubao.com', 'path': '/',
             'secure': True, 'expires': int(time.time()) + 31536000}
            for n, v in (cookie_map_ or {}).items()
        ]
    context.add_cookies(items)


def deep_clean(context, page):
    """豆包站点深度清理(对齐 test10 豆包助手扩展的深清理切换): cookies +
    localStorage/sessionStorage/IndexedDB/ServiceWorker/Cache 全部清掉。

    为什么必须有(1.0.33 用户实测"扫码成功了窗口里却没登录"): 共享 scratch profile
    会残留上一个账号的 localStorage 身份(device_id/web_id)与 SW/IndexedDB,
    新账号扫码后 cookie 是新身份、存储是旧身份, 豆包风控判"混装" → 会话被判废,
    页面停在游客态, 任务一发就报登录失效。扫码前整个清干净 = 每次扫码都是全新身份。
    """
    # 分步计时(2026-11-03 慢机实测首清 113s): 下次日志能直接看出慢在 CDP 清理/
    # 页面 JS 还是 cookie 清除, 不再只有总耗时黑盒
    _t0 = time.time()
    _t_cdp = _t_js = _t_ck = 0.0
    for origin in ('https://www.doubao.com', 'https://doubao.com'):
        _ts = time.time()
        try:
            cdp = context.new_cdp_session(page)
            cdp.send('Storage.clearDataForOrigin',
                     {'origin': origin, 'storageTypes': 'all'})
        except Exception:  # noqa: BLE001 CDP 不可用时退回 page 级清理
            pass
        _t_cdp += time.time() - _ts
    _ts = time.time()
    try:
        page.evaluate("""() => {
            try { localStorage.clear(); } catch (e) {}
            try { sessionStorage.clear(); } catch (e) {}
            try { if (window.caches && caches.keys) caches.keys().then(ks => ks.forEach(k => caches.delete(k))); } catch (e) {}
            try { if (window.indexedDB && indexedDB.databases) indexedDB.databases().then(dbs => dbs.forEach(d => d && d.name && indexedDB.deleteDatabase(d.name))); } catch (e) {}
            if (navigator.serviceWorker && navigator.serviceWorker.getRegistrations) {
                navigator.serviceWorker.getRegistrations().then(rs => rs.forEach(r => r.unregister()));
            }
        }""")
    except Exception:  # noqa: BLE001
        pass
    _t_js = time.time() - _ts
    _ts = time.time()
    try:
        context.clear_cookies()
    except Exception:  # noqa: BLE001
        pass
    _t_ck = time.time() - _ts
    log('clean', '站点深清理完成(cookies+localStorage+sessionStorage+IndexedDB+SW+Cache) '
                 'cdp=%.1fs js=%.1fs cookies=%.1fs 总=%.1fs'
                 % (_t_cdp, _t_js, _t_ck, time.time() - _t0))


def extract_fingerprint(page) -> dict:
    try:
        got = page.evaluate(selectors.EXTRACT_FINGERPRINT_JS)
        if isinstance(got, dict):
            return {k: (v or '') for k, v in got.items()}
    except Exception as e:  # noqa: BLE001
        log('fingerprint', '提取失败(忽略): %s' % e)
    return {'device_id': '', 'web_id': '', 'ms_token': ''}


def dismiss_popups(page) -> int:
    """关掉挡页面的豆包弹窗(下载电脑版/领订阅等 radix dialog), 返回数量。"""
    try:
        n = page.evaluate(selectors.DISMISS_POPUPS_JS)
        if n:
            page.wait_for_timeout(600)
        return int(n or 0)
    except Exception as e:  # noqa: BLE001
        log('popup', '关弹窗失败(忽略): %s' % e)
        return 0


def page_shows_login_wall(page) -> bool:
    try:
        return bool(page.evaluate(selectors.LOGIN_WALL_TEST_JS))
    except Exception:
        return True


def logged_out(page) -> bool:
    """未登录但 composer 可见的新版豆包首页(test10 同款判据):
    页面存在独立「登录」按钮 → 服务端会话已失效, 发送必弹「登录以解锁」窗。
    page_shows_login_wall 只认登录面板文案, 盖不住这种"未登录也能打字"的假可用态。
    2026-11-04: 不再要求 childElementCount===0(新版按钮嵌套结构会漏判),
    改按真实控件(button/a/[role=button])的归一化文本判定。"""
    try:
        return bool(page.evaluate(
            "() => {"
            " const norm = s => (s || '').replace(/\\s+/g, '');"
            " return [...document.querySelectorAll('button, a, [role=\"button\"]')]"
            "   .some(el => { const t = norm(el.textContent);"
            "     return t === '登录' || t === '立即登录'; }));"))
    except Exception:
        return False


def page_logged_in(page) -> bool:
    """页面层已登录(2026-10-28 问题5): 无登录墙文案 + 无独立「登录」按钮。
    注意: 只能当"辅助判据" —— 游客页顶部「登录」按钮渲染偏晚(实测 3~8s),
    刚打开的头几秒两者都可能恰好为否, 会误判成已登录。权威判定用 passport_session()。"""
    return not page_shows_login_wall(page) and not logged_out(page)


# 服务端权威登录态(test10 check_cookie_file 同款接口, 2026-10-28 迁移):
# 页面同源 fetch 带 cookie 调 passport/account/info/v2, 有 user_id 才算真登录。
# 游客返回 ok 但无 user_id; 接口异常/307 时返回 state='error' 交调用方兜底。
PASSPORT_SESSION_JS = r"""async () => {
    try {
        const q = 'aid=497858&device_platform=web&region=CN&account_sdk_source=web&language=zh';
        const resp = await fetch('https://www.doubao.com/passport/account/info/v2?' + q, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: '{}',
            credentials: 'include'
        });
        // http 状态带回(2026-11-04 诊断日志): 307/403/429 等一眼看出风控/跳转
        let j = null;
        try { j = await resp.json(); } catch (e) {
            return {state: 'bad_body', uid: '', name: '', http: resp.status};
        }
        const d = (j && j.data) || {};
        const uid = String(d.user_id || d.user_id_str || '');
        return {state: uid ? 'ok' : 'anonymous', uid,
                name: String(d.name || d.screen_name || ''), http: resp.status};
    } catch (e) {
        return {state: 'error', uid: '', name: '', err: String(e).slice(0, 80), http: 0};
    }
}"""


# 2026-12-23(第四十批): 页面跳转瞬间 evaluate 会抛这类错误 —— 是**瞬时**现象,
# 老版一律按 error 落日志, 客户日志里全是吓人的红字, 实际几秒后就登录成功了。
_NAV_ERR_MARKERS = ('Execution context was destroyed',
                    'Execution context is not available',
                    'Cannot find context',
                    'Target closed',
                    'Target page, context or browser has been closed',
                    'Frame was detached')


def _is_navigating_error(msg: str) -> bool:
    """是不是"页面正在跳转"这类瞬时错误(可重试, 不是真失败)。"""
    m = str(msg or '')
    for k in _NAV_ERR_MARKERS:
        if k in m:
            return True
    return False


def passport_session(page) -> dict:
    """服务端权威登录态判定; 页面失效/接口异常返回 {'state':'error'}。

    2026-12-23(第四十批): 命中"页面正在跳转"类错误就重试一次(最多 2 次),
    仍失败才落日志, 且措辞降级 —— 不再把一次瞬时抖动写成吓人的 ERROR。
    """
    last = ''
    for _attempt in range(2):
        try:
            got = page.evaluate(PASSPORT_SESSION_JS)
            if isinstance(got, dict) and got.get('state'):
                return got
            last = '返回内容异常'
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            last = msg
            if _is_navigating_error(msg):
                log('passport', '页面正在跳转, 稍后重试一次(%s)' % msg.split(':')[0][:60])
                try:
                    page.wait_for_timeout(800)
                except Exception:  # noqa: BLE001
                    pass
                continue
            log('passport', '查询失败(按 error 处理): %s' % msg[:80])
            return {'state': 'error', 'uid': '', 'name': ''}
    log('passport', '页面切换中没取到登录态(继续等待): %s' % last[:80])
    return {'state': 'error', 'uid': '', 'name': ''}


LOGIN_DIALOG_VISIBLE_JS = r"""() => {
  const vis = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (!r || r.width < 60 || r.height < 60) return false;
    const s = getComputedStyle(el);
    if (!s) return false;
    if (s.visibility === 'hidden' || s.display === 'none') return false;
    if (s.opacity !== '' && parseFloat(s.opacity) < 0.15) return false;
    return true;
  };
  const cands = ['.semi-modal', '.semi-modal-content', '[class*="login-modal"]',
                 '[class*="modal-wrap"]', '[class*="loginDialog"]',
                 '[class*="login-container"]', '[class*="LoginPanel"]',
                 '[class*="qrcode"]', '[class*="qr-code"]'];
  for (const c of cands) {
    const el = document.querySelector(c);
    if (vis(el)) return c;
  }
  for (const cv of document.querySelectorAll('canvas')) {
    if (vis(cv)) return 'canvas';
  }
  return '';
}"""


def login_dialog_visible(page) -> str:
    """登录弹层是否真的出现在页面上(返回命中的选择器, 空串 = 没弹出来)。

    2026-12-23(第四十批): open_login_panel_verified 用"页面文案"判面板是否打开,
    而豆包首页本身就带「扫码登录」等字样 → 会把"没弹框"误判成"已打开"。
    这里独立按"可见的弹层/二维码容器"判定, 给浏览器登录链路一个独立的确认口。
    """
    try:
        r = page.evaluate(LOGIN_DIALOG_VISIBLE_JS)
        return str(r or '')
    except Exception as e:  # noqa: BLE001
        log('browserlogin', '登录框检测失败: %s' % str(e)[:80])
        return 


# ── 扫码登录 ─────────────────────────────────────────────────────
# 2026-11-04 1.0.78 重构(用户实测首扫 9 次点「登录」全部无效 → 105s 失败):
# 旧版 `_OPEN_LOGIN_PANEL_JS` 要求 childElementCount===0(叶子节点), 豆包新版
# 「登录」按钮内部嵌 span/div 全被过滤, 点了个寂寞还报成功; 且点完从不验证面板
# 是否真的打开。现在: 点「登录」一律走 open_login_panel_verified —— 多策略点击
# + 每次点击后验证面板真的开了, 没开就换策略, 全部失败明确上报。
PANEL_TEXT_RE = ('扫码登录', '手机号登录', '验证码登录', '短信登录')
PANEL_OPEN_TEST_JS = r"""() => /扫码登录|手机号登录|验证码登录|短信登录/
    .test((document.body && document.body.innerText) || '');"""


def _panel_open(page) -> bool:
    """登录面板是否已打开(打开后不能再点「登录」—— 面板内部也有同名按钮,
    误点会提交空手机号/把面板切没)。
    2026-11-04: 增加"二维码已可见"判据 —— 面板文案是 AB 变体或渲染偏晚时,
    二维码渲染出来了=面板必然已开, 不能误判成没开而反复点「登录」把面板点没。
    检测失败按未打开处理。"""
    try:
        if page.evaluate(PANEL_OPEN_TEST_JS):
            return True
    except Exception as e:  # noqa: BLE001 页面跳转中 evaluate 会抖, 按未打开降级
        log('qr', '面板状态检测失败(按未打开): %s' % type(e).__name__)
    try:
        return bool(page.evaluate(selectors.QR_FIND_BOX_JS))
    except Exception:
        return False


def _wait_panel(page, timeout_s: float) -> bool:
    """轮询等面板打开(面板 mount 有延迟, 点完立刻查会误判)。"""
    dl = time.time() + timeout_s
    while time.time() < dl:
        if _panel_open(page):
            return True
        page.wait_for_timeout(250)
    return _panel_open(page)


def _login_locators(page) -> list:
    """Playwright locator 候选(真实鼠标事件序列点击, 盖住 JS 直发事件命不中的结构)。"""
    import re as _re
    locs = [
        page.get_by_role("button", name="登录", exact=True),
        page.get_by_role("button", name=_re.compile(r"登\s*录|立即登录")),
        page.get_by_text("登录", exact=True),
        page.get_by_text("立即登录", exact=True),
    ]
    locs += [page.locator(sel) for sel in selectors.LOGIN_BTN_SELECTORS]
    return locs


def open_login_panel_verified(page, log_fn=None, deadline_ts: float = None) -> bool:
    """打开登录面板并「验证真的打开了」, 返回面板是否处于打开状态。

    与旧版 _open_login_panel 的本质差异: 旧版点完(哪怕点的是错误元素)就返回
    True, 面板开没开无人知晓 —— 1.0.77 用户实测 9 次点击全部无效、日志全是
    "已点击「登录」入口" 却 140s 一个码都没有。现在每次点击后都等面板出现,
    没出现就换下一个策略, 全部无效返回 False(调用方快速重试/重导航)。

    deadline_ts(2026-11-18): 本轮等码截止时刻。慢机实测单次全候选清扫能吞
    20~30s 把整轮预算吃光 —— 面板开了也没时间等码渲染。预算将尽就提前停手,
    把控制权还给 _find_qr(自动延长出码窗口/换轮), 不再黑盒硬扫。None=不限
    (refresh_qr 路径)。

    策略顺序:
    1. selectors.OPEN_LOGIN_PANEL_JS —— JS 精确命中+完整指针事件序列(约 10ms,
       直接派发不受透明浮层 hit-test 拦截), 命中后验证 2.2s;
    2. Playwright locator 候选逐个真实点击(get_by_role/get_by_text/LOGIN_BTN_SELECTORS);
    3. 游客态点「发送」触发登录面板(豆包增长钩子, test10 实战沉淀; 空输入不会误发消息)。
    """
    _log = log_fn or log
    if _panel_open(page):
        return True
    try:
        hit = page.evaluate(selectors.OPEN_LOGIN_PANEL_JS)
    except Exception:
        hit = None
    if hit:
        # 2026-11-18: 验证窗 1.6→2.2s —— 慢机面板 mount 要 2~5s, 1.6s 判"未开"
        # 会立刻补点第二下, 误点容易把正在打开的面板又点没了
        if _wait_panel(page, 2.2):
            return True
        _log('qr', '「登录」JS 命中(%s)但面板未开, 换真实鼠标点击' % hit)
    locs = _login_locators(page)
    for i, loc in enumerate(locs):
        # 预算将尽提前停手(慢机实测一次清扫吞 20~30s, 是"面板开了没时间等码"的帮凶)
        if deadline_ts is not None and time.time() > deadline_ts - 1.0:
            _log('qr', '等码预算将尽, 停止继续点「登录」(候选 %d/%d 未试)'
                 % (i, len(locs)))
            break
        try:
            first = loc.first
            if not first.is_visible(timeout=400):
                continue
            first.click(timeout=1500)
        except Exception:  # noqa: BLE001 单候选失败换下一个
            continue
        if _wait_panel(page, 2.2):
            _log('qr', '「登录」面板已打开(真实点击 locator#%d)' % i)
            return True
    if deadline_ts is None or time.time() <= deadline_ts - 1.0:
        try:
            snd = page.locator(selectors.SEND_BUTTON).first
            if snd.is_visible(timeout=400):
                snd.click(timeout=1200)
                if _wait_panel(page, 2.2):
                    _log('qr', '「登录」面板已打开(点「发送」触发登录引导)')
                    return True
        except Exception:  # noqa: BLE001
            pass
    return _panel_open(page)


def _click_qr_tab(page) -> bool:
    """登录面板若默认停在「手机号登录」tab, 点「扫码登录」切回二维码。

    2026-11-04: 改走 selectors.QR_TAB_CLICK_JS(文本精确命中+爬可点击祖先+
    完整指针事件序列), 不再要求叶子节点 —— 新版 tab 嵌套结构旧判据全漏。
    只点【精确文本=扫码登录】, 避免误点提示文案。
    """
    try:
        return bool(page.evaluate(selectors.QR_TAB_CLICK_JS))
    except Exception:
        return False


QR_EXPIRED_TEST_JS = r"""() => /二维码\s*(已)?\s*(失效|过期|超时)|点击刷新|刷新二维码|重新获取/
    .test((document.body && document.body.innerText) || '');"""


def qr_expired(page) -> bool:
    """豆包二维码过期(页面上出现失效/刷新提示)。检测失败按未过期处理。"""
    try:
        return bool(page.evaluate(QR_EXPIRED_TEST_JS))
    except Exception:
        return False


QR_SCANNED_TEST_JS = r"""() => /扫描成功|扫码成功|手机上确认|手机上登录/
    .test((document.body && document.body.innerText) || '');"""


def page_scanned(page) -> bool:
    """页面已显示「扫描成功/请在手机上确认」类提示(手机已扫, 等手机端确认)。

    2026-11-04 新增(1.0.78 用户实测出码后 180s 无任何日志): 手机扫了码但没在
    手机上点确认时, 服务端永远 anonymous、cookie 永远不出 —— 老日志里完全看不
    出"用户到底扫没扫"。此判据只用于诊断日志/超时提示, 不作为登录判定。
    """
    try:
        return bool(page.evaluate(QR_SCANNED_TEST_JS))
    except Exception:
        return False


def refresh_qr(page) -> bool:
    """刷新二维码: 优先点页面上的刷新按钮, 失败整页重载并重新打开登录面板。"""
    for sel in ("button:has-text('刷新')", "button:has-text('重新获取')",
                "[class*='refresh']", "button:has-text('点击刷新')"):
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1200):
                loc.click()
                page.wait_for_timeout(1500)
                return True
        except Exception:
            continue
    try:
        # 2026-11-04: reload → goto —— 实测 reload 唤不醒出不了码的页面, 全新 goto 能出码
        page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded', timeout=30000)
        page.wait_for_timeout(2500)
        dismiss_popups(page)
        if not has_session(page.context):
            open_login_panel_verified(page)
            page.wait_for_timeout(2000)
            dismiss_popups(page)
        return True
    except Exception:
        return False


def _shot_qr_box(page, box: dict) -> bytes:
    """按包围盒截图二维码(2026-11-04 重构)。

    Locator.screenshot 会等元素"静止"(element is not stable), 豆包二维码容器
    常驻动画/重渲染 → 30s 超时直接把整个扫码流程炸掉。改用页面 clip 截图
    (只取包围盒, 无稳定等待), 失败再回退整页截图 —— UI 上至少能看到二维码
    在页面什么位置。
    """
    last_err = None
    for _ in range(2):
        try:
            pad = 4
            clip = {
                'x': max(0, box['x'] - pad), 'y': max(0, box['y'] - pad),
                'width': box['width'] + pad * 2, 'height': box['height'] + pad * 2,
            }
            return page.screenshot(clip=clip, timeout=8000)
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(0.5)
    try:
        log('qr', '二维码区域截图失败(%s), 回退整页截图' % (last_err or 'no box'))
        return page.screenshot(timeout=8000)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError('二维码截图失败: %s' % (e or last_err))


def _qr_failshot(page) -> str:
    """失败现场截图落盘(给代理商排查用), 返回路径或空串。"""
    try:
        # data_dir(sub) 会把 sub 当目录创建, 文件要 data_dir()+join
        p = os.path.join(paths.data_dir(), 'qr_fail_%d.png' % int(time.time()))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        page.screenshot(path=p, timeout=8000)
        return p
    except Exception:
        return ''


def _find_qr(page, deadline_ts: float, stale=None, log_fn=None, notify=None):
    """轮询等二维码出现, 返回二维码包围盒 {sel,x,y,width,height} 或 None。

    2026-11-04 出码检测重构(用户实测首扫 105s 失败/重试 69.5s 才出码):
    - 判据: selectors.QR_FIND_BOX_JS 一次 evaluate 扫描全部候选元素取第一个可见者。
      旧版 `combined 选择器 + locator.first` 会被 DOM 里更靠前的隐藏 canvas/svg
      永久遮蔽 —— 面板明明已出码也判不出, reload 几轮都救不回来。
    - 恢复动作升级(旧版 60s/45s 每轮只整页 reload 一次, reload 唤不醒就一直死等):
      2.5s 起每 5s 确保「登录面板」开着(没开补点「登录」)并补点「扫码登录」tab
      (面板默认停手机号登录的 AB 变体, 不点 tab 二维码永远不出来);
      16s / 32s 整页重新 goto(实测 reload 唤不醒的页面 goto 能出码), 之后继续
      面板/tab 补点直到 deadline。每个动作都落日志, 报障时按日志直接定位卡在哪步。
    - notify('qr_wait', {sec}) — 等码进度即时推 UI(每秒一条), 转圈时显示已等
      秒数, 用户不再面对黑盒转圈。
    """
    _log = log_fn or log

    def _ext_window(dl, ext):
        """面板刚打开但等码窗口将尽 → 自动延长(2026-11-18 慢机根因修复)。

        慢机实测: 打开面板耗掉几乎整轮预算, 面板刚开 0.3s 轮就截止, 二维码连
        渲染机会都没有(日志实锤: 23:02:39.607 已打开面板 → 23:02:39.918 放弃,
        连续三轮同款)。这里保证面板打开后至少有 QR_PANEL_MIN_WAIT_S 出码窗口;
        有次数上限, 防"面板真不出码"(风控/断网)时无限拖。返回 (新deadline, 次数)。
        """
        rem = dl - time.time()
        if rem >= QR_PANEL_MIN_WAIT_S or ext >= QR_PANEL_EXT_MAX:
            return dl, ext
        _log('qr', '面板刚打开但等码窗口只剩 %.1fs, 自动延长出码窗口至 %ds(第%d/%d次)'
             % (rem, QR_PANEL_MIN_WAIT_S, ext + 1, QR_PANEL_EXT_MAX))
        return time.time() + QR_PANEL_MIN_WAIT_S, ext + 1

    t0 = time.time()
    next_ensure = 1.2          # 下次「确保面板开着 + 补点 tab」时刻(相对 t0; 提前, 出码更快)
    nav_plan = (16.0, 32.0)    # 整页重新导航的恢复点(相对 t0)
    nav_i = 0
    panel_opens = 0            # 成功打开面板次数(含补点)
    tab_clicks = 0
    cycles = 0                 # 「手机号↔扫码」tab 轮换重挂载次数(唤醒不渲染的二维码)
    panel_ext = 0              # 出码窗口延长次数(有 QR_PANEL_EXT_MAX 上限)
    panel_logged = False
    panel_since = None         # 面板持续开着的起点(出码恢复判据用)
    dismiss_hold_until = 0.0   # 打开面板后短暂停用弹窗清扫(防把刚 mount 的面板当弹窗关掉)
    last_sec = -1
    while time.time() < deadline_ts:
        if stale and stale():
            return None
        if time.time() >= dismiss_hold_until:
            try:
                dismiss_popups(page)   # 弹窗异步弹, 每轮都扫; 登录面板有护栏不会误关
            except Exception:  # noqa: BLE001
                pass
        try:
            box = page.evaluate(selectors.QR_FIND_BOX_JS)
        except Exception:  # noqa: BLE001 页面跳转中 evaluate 会抖, 下一轮再试
            box = None
        if box:
            return box
        now = time.time() - t0
        if int(now) != last_sec:
            last_sec = int(now)
            if notify:
                try:
                    notify('qr_wait', {'sec': last_sec})
                except Exception:  # noqa: BLE001 进度回调失败不影响等码
                    pass
        # 整页重新导航(比 reload 更接近"全新打开", 实测唤得醒出不了码的页面)
        if nav_i < len(nav_plan) and now >= nav_plan[nav_i]:
            if _panel_open(page):
                # 2026-11-18: 面板开着时跳过整页重导航 —— goto 会把刚打开的登录面板
                # 连同即将渲染的二维码一起扔掉(慢机实测三轮全倒在这一点)。面板级
                # 恢复继续走「扫码登录」tab 补点 + tab 轮换重挂载, nav 名额置为已用完。
                nav_i = len(nav_plan)
            else:
                nav_i += 1
                try:
                    _nav_url = str(page.url or '')[:70]
                except Exception:
                    _nav_url = '?'
                _log('qr', '等码 %.0fs 未出, 整页重新导航重试(%d/%d) url=%s'
                     % (now, nav_i, len(nav_plan), _nav_url))
                try:
                    page.goto('https://www.doubao.com/chat/', wait_until='commit', timeout=25000)
                    page.wait_for_timeout(1500)
                except Exception as e:  # noqa: BLE001 导航超时不阻塞, 继续轮询
                    _log('qr', '重新导航失败/超时(继续等待): %s' % type(e).__name__)
                t0 = time.time()
                next_ensure = 1.2
                panel_logged = False
                panel_since = None
                dismiss_hold_until = 0.0
                continue
        # 确保登录面板开着 + 补点「扫码登录」tab(2026-11-04: 验证式, 不再"点完即当成功")
        if now >= next_ensure:
            try:
                if _panel_open(page):
                    if panel_since is None:
                        panel_since = now
                        # 面板刚被确认打开(补点成功后首次轮询到): 出码窗口保底 +
                        # 不再整页重导航(防把面板扔掉)
                        deadline_ts, panel_ext = _ext_window(deadline_ts, panel_ext)
                        nav_i = len(nav_plan)
                    next_ensure = now + 5.0
                    if not panel_logged:
                        panel_logged = True
                        _log('qr', '登录面板已打开, 等二维码渲染(%.1fs)' % now)
                    if _click_qr_tab(page):
                        tab_clicks += 1
                        _log('qr', '面板未出码, 已补点「扫码登录」tab(第%d次, %.1fs)'
                             % (tab_clicks, now))
                    # 2026-11-04 用户失败截图实锤: 面板开着、扫码 tab 也点着, 但二维码
                    # 区域只有蓝色占位图, 105s 都不渲染(重试一次 23s 出码=重挂载可唤醒)。
                    # 面板持续开 10s 仍无码 → 「手机号登录」↔「扫码登录」轮换一圈,
                    # 强制 React 卸载重挂二维码组件、重新拉起出码请求。
                    if now - panel_since >= 10.0:
                        try:
                            r = page.evaluate(selectors.PANEL_TAB_CYCLE_JS) or {}
                        except Exception:
                            r = {}
                        cycles += 1
                        panel_since = now
                        next_ensure = now + 8.0
                        _log('qr', '面板开着 %.0fs 仍无码, 已换 tab 重挂载二维码(第%d次, 命中 phone=%s qr=%s)'
                             % (now, cycles, r.get('phone'), r.get('qr')))
                else:
                    panel_since = None
                    panel_logged = False   # 面板又没了(被弹窗挤掉/误关), 允许重新记日志
                    if open_login_panel_verified(page, log_fn=_log, deadline_ts=deadline_ts):
                        panel_opens += 1
                        # 面板刚 mount, 文案/qrcode 容器未必已渲染 —— 清扫暂停 2.5s,
                        # 防止 dismiss_popups 把刚打开的登录面板当弹窗关掉(竞态)
                        dismiss_hold_until = time.time() + 2.5
                        next_ensure = now + 5.0
                        # 2026-11-18 慢机根因修复: 打开面板可能已耗掉几乎整轮预算,
                        # 面板刚开就截止=二维码零渲染窗口(实测 0.3s 后放弃)。这里
                        # 保底出码窗口, 并停用整页重导航(会把面板扔掉)。
                        deadline_ts, panel_ext = _ext_window(deadline_ts, panel_ext)
                        nav_i = len(nav_plan)
                        _log('qr', '已打开「登录」面板(第%d次, %.1fs), 等二维码渲染'
                             % (panel_opens, now))
                    else:
                        # 全部策略都没能打开面板: 2s 后再试(比成功路径密, 尽快出码)
                        next_ensure = now + 2.0
                        _log('qr', '「登录」面板未打开(%.1fs), %.0fs 后自动重试'
                             % (now, 2.0))
            except Exception as e:  # noqa: BLE001 补点失败不阻塞等码
                next_ensure = now + 2.0
                _log('qr', '面板补点异常(继续等待): %s' % type(e).__name__)
        time.sleep(0.3)
    return None


QR_COOKIES_STABLE_S = 4.0     # 登录 cookie 集齐判定: 连续这么久 cookie 集无变化
QR_COOKIES_MAX_WAIT_S = 12.0  # 集齐等待上限(登录跳转 ?from_login=1 通常 2~4s 完成)


def wait_cookies_stable(context, log_fn=None):
    """(passport 兜底路径)等 cookie 集稳定: 连续 QR_COOKIES_STABLE_S 无变化或到上限。"""
    t0 = time.time()
    last = (None, -1)
    stable_since = 0.0
    while time.time() - t0 < QR_COOKIES_MAX_WAIT_S:
        try:
            lst = cookie_attr_list(context)
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
            continue
        sig = (tuple(sorted(c['name'] for c in lst)), len(lst))
        now = time.time()
        if sig == last[0]:
            if stable_since and now - stable_since >= QR_COOKIES_STABLE_S:
                return lst
            stable_since = stable_since or now
        else:
            stable_since = now
            last = (sig, len(lst))
        time.sleep(0.5)
    if log_fn:
        log_fn('qr: cookie 集合 %ds 未稳定, 按当前集合采集' % QR_COOKIES_MAX_WAIT_S)
    return cookie_attr_list(context)


def wait_login_cookies(context, stable_s: float = 1.0, max_s: float = 3.0) -> list:
    """passport 已确认登录后的快速收尾(2026-10-28 问题1 提速): 等身份 cookie
    短暂收尾(1.0s 不再变化, 上限 3s)即返回 —— 老的 4s/12s 稳定窗是"扫码成功
    提示要等 15 秒"的主要来源。session 有效性已由 passport ok 权威背书,
    这里只补收晚到的身份 cookie, 不必等全量 analytics cookie 停止变化。
    2026-10-30(问题5): 稳定窗 1.5s/4s → 1.0s/3s, 配合 confirmed 即时推送,
    扫码后 1~2s 内 UI 即提示成功。"""
    t0 = time.time()
    last_sig = None
    stable_since = 0.0
    while time.time() - t0 < max_s:
        try:
            lst = cookie_attr_list(context)
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
            continue
        sig = tuple(sorted(c['name'] for c in lst))
        now = time.time()
        if sig == last_sig:
            if now - stable_since >= stable_s:
                return lst
        else:
            stable_since = now
            last_sig = sig
        time.sleep(0.3)
    return cookie_attr_list(context)


def qr_login(context, page, on_qr_png=None, stale=None, log_fn=None, notify=None) -> dict:
    """扫码登录全流程, 成功返回账号记录(cookies/指纹/UA), 失败抛异常。

    on_qr_png(dataurl) — 二维码出现即回调(UI 展示用); stale() 返回 True 时中止(用户取消/重扫)。
    notify(stage, payload) — 关键节点即时回调(不阻塞收尾):
      confirmed{name} = 服务端已确认登录(扫码后 1~2s 内, UI 据此立即提示成功并
      切全局"启动浏览器"loading, 2026-10-30 问题4/5)。
    2026-10-27 加固(用户实测 1.0.23 报"未找到二维码"): 两轮 打开→点登录→等码;
    每轮中途尝试点「扫码登录」tab; 最终失败带上页面地址与截图路径, 便于定位
    是网络问题(about:blank/错误页)还是豆包风控页。
    2026-10-28 提速+加固(问题2/5): 扫码前 deep_clean 深清理(全新身份, 防旧账号
    存储污染新会话); 固定等待改条件轮询(出码更快); 登录后等 cookie 集稳定再落盘。
    2026-11-04 重构(用户实测首扫 105s 失败/重试 69.5s 才出码): 出码判据改
    QR_FIND_BOX_JS 全量可见性扫描(修 .first 被隐藏元素遮蔽); 三轮 55/45/40s,
    每轮 16s/32s 整页重导航 + 每 5s 面板/tab 补点; qr_wait 进度即时推 UI。
    """
    _log = log_fn or log
    _tflow = time.time()
    # 共享 scratch profile 可能残留其它账号的 cookie+localStorage 身份 → 直接进
    # 已登录页或污染新会话; 先整站深清理(2026-10-28: 只清 cookies 不够)
    if has_session(context):
        _log('qr', '检测到已登录会话, 深清理后展示登录二维码')
    else:
        _log('qr', '扫码前深清理站点数据(全新身份)')
    try:
        deep_clean(context, page)
    except Exception as e:  # noqa: BLE001 清理失败不阻塞扫码
        _log('qr', '深清理失败(继续): %s' % e)
    _log('qr', '深清理耗时 %.1fs' % (time.time() - _tflow))
    qr = None
    for rnd, wait_s in QR_ROUNDS:
        _t0 = time.time()
        try:
            # 2026-10-29 提速(问题2): domcontentloaded → commit —— 出码判据是
            # DOM 轮询+补点, 不必等 DCL(冷缓存时 DCL 能拖 5~10s); 页面没渲染完
            # 时补点「登录」的时间表自会等它。预热场景下复用已开页面几乎零等待。
            page.goto('https://www.doubao.com/chat/', wait_until='commit', timeout=25000)
        except Exception as e:  # noqa: BLE001 冷启动 commit 也超时不阻塞扫码
            _log('qr: 第%d轮 登录页加载慢/超时(%.1fs, %s), 不阻塞, 继续等二维码'
                 % (rnd, time.time() - _t0, type(e).__name__))
        _log('qr: 第%d轮 登录页已导航(%.1fs), 开始等二维码'
             % (rnd, time.time() - _t0))

        if not has_session(context):
            dismiss_popups(page)

        qr = _find_qr(page, time.time() + wait_s, stale=stale,
                      log_fn=_log, notify=notify)
        if qr is not None:
            _log('qr: 第%d轮 本轮出码耗时 %.1fs(自扫码流程启动 %.1fs, 命中 %s)'
                 % (rnd, time.time() - _t0, time.time() - _tflow,
                    (qr.get('sel') or '?') if isinstance(qr, dict) else '?'))
            break
        if stale and stale():
            raise RuntimeError('扫码已取消')
        _log('qr: 第%d轮 %ds 未出现二维码, %s'
             % (rnd, wait_s, '换页面状态再试' if rnd < len(QR_ROUNDS) else '放弃'))
    if qr is None:
        shot = _qr_failshot(page)
        try:
            url = str(page.url)
        except Exception:
            url = '?'
        try:
            _ckn = len(cookie_map(context))
        except Exception:
            _ckn = -1
        # 失败时分型(2026-11-18): "面板没打开"和"面板开了但二维码不渲染"是两种
        # 不同病因(前者=点击被浮层/风控挡, 后者=网络慢/出码接口被限), 文案混用
        # 会误导排查 —— 慢机实测三轮都倒在后者, 报错却写着"未出现扫码面板"
        try:
            _panel = _panel_open(page)
        except Exception:
            _panel = False
        _log('qr', '未找到二维码: url=%s cookies=%d 面板=%s shot=%s'
             % (url, _ckn, '已开' if _panel else '未开', shot or 'n/a'))
        if _panel:
            raise RuntimeError(
                '未找到二维码（登录面板已打开, 但二维码始终未渲染 —— 常见于网络慢或'
                '豆包出码被限, 截图可确认面板内容）。页面地址: %s。请检查网络/代理后'
                '重试; 截图与日志: %s' % (url, shot or '日志中心'))
        raise RuntimeError(
            '未找到二维码（豆包页面未出现扫码面板）。页面地址: %s。%s请检查网络/代理后重试;'
            ' 截图与日志: %s' % (url, '已保存失败现场截图, ' if shot else '', shot or '日志中心'))
    _log('qr', '二维码已出现(自扫码流程启动 %.1fs)' % (time.time() - _tflow))
    png = _shot_qr_box(page, qr)
    dataurl = 'data:image/png;base64,' + base64.b64encode(png).decode()
    if on_qr_png:
        try:
            on_qr_png(dataurl)
        except Exception as e:  # noqa: BLE001
            _log('qr', 'on_qr_png 回调失败(忽略): %s' % e)
    _log('qr', '二维码已就绪, 等待扫码(%ds)' % SCAN_WAIT_S)

    deadline = time.time() + SCAN_WAIT_S
    qr_refreshed = 0
    _tscan = 0.0
    _ps_last = 0.0        # 上次 passport 轮询时刻(限频, 防高频请求)
    _ps_err = 0           # passport 连续异常计数(诊断)
    _ps_log_at = 0.0      # 上次诊断日志时刻(10s 一条, 防刷屏)
    _ps_note = '未轮询'   # 最近一次 passport 结果摘要(心跳/超时日志用)
    _hb_at = 0.0          # 上次等待心跳日志时刻(15s 一条, 报障时可看出卡在哪)
    _scanned_logged = False   # 页面是否出现过「扫码成功」提示(诊断+超时提示用)
    while time.time() < deadline:
        time.sleep(0.5)   # 2026-10-30 问题5: 0.8s→0.5s, 扫码后更快感知
        if stale and stale():
            raise RuntimeError('扫码已取消')
        hit = has_session(context)   # 快路径: 本地 cookie 已见 sessionid
        ps = None
        # 2026-11-04 1.0.79 根因修复(用户实测 1.0.78 出码 17.8s 后 180s 零日志超时):
        # 旧版把 has_session(context)(读 context cookie 快照里的 sessionid)当唯一
        # 门卫 —— 登录跳转/重定向期间 Playwright 的 context cookie 快照同步滞后,
        # has_session 长时间 False, 循环永远走不进 passport 权威判定, 只能干等到
        # 超时(日志里 180s 一条 passport 相关日志都没有, 实锤)。现在不再以 cookie
        # 出现为前置: 每 1.5s 直接调 passport/account/info/v2 做服务端权威判定,
        # ok 即登录成功; has_session 只作快路径(命中可立即确认, 省一次接口往返)。
        if not hit and time.time() - _ps_last >= 1.5:
            _ps_last = time.time()
            # 页面被导航出豆包域(登录跳转/异常页)时同源 fetch 带不上凭据, 拉回 /chat/
            try:
                _url = str(page.url or '')
            except Exception:
                _url = ''
            if _url and not _url.startswith(DOUBAO_URLS):
                _log('qr', '页面漂出豆包域(%s), 拉回 /chat/ 再轮询登录态' % _url[:80])
                try:
                    page.goto('https://www.doubao.com/chat/',
                              wait_until='commit', timeout=20000)
                except Exception as e:  # noqa: BLE001 导航失败下轮再试
                    _log('qr', '拉回 /chat/ 失败(下轮再试): %s' % type(e).__name__)
            ps = passport_session(page)
            st = ps.get('state')
            _ps_note = '%s(http=%s)%s' % (
                st, ps.get('http', '?'),
                (' err=' + str(ps.get('err'))[:50]) if ps.get('err') else '')
            if st == 'ok':
                hit = True
            elif st == 'error':
                _ps_err += 1
                if time.time() - _ps_log_at >= 10.0:
                    _ps_log_at = time.time()
                    _log('qr', 'passport 轮询连续异常 %d 次(页面可能在跳转, 继续等): %s'
                         % (_ps_err, _ps_note))
            else:
                _ps_err = 0
        if not hit:
            # 手机是否已扫码(页面提示「扫描成功/请在手机上确认」)—— 只作诊断,
            # 不作登录判定; 出现过就记一条日志, 报障时能区分"没扫上"和"扫了没确认"
            if page_scanned(page):
                if not _scanned_logged:
                    _scanned_logged = True
                    _log('qr', '页面已显示扫码成功提示(手机已扫, 等待手机端确认)')
            _now = time.time()
            if _now - _hb_at >= 15.0:
                _hb_at = _now
                try:
                    _ckm = cookie_map(context)
                except Exception:
                    _ckm = {}
                try:
                    _cur_url = str(page.url or '')
                except Exception:
                    _cur_url = '?'
                _log('qr', '等待扫码中(%d/%ds) url=%s cookies=%d sessionid=%s passport=%s'
                     % (int(SCAN_WAIT_S - (deadline - _now)), SCAN_WAIT_S,
                        (_cur_url[:70] or '?'), len(_ckm),
                        '有' if _ckm.get('sessionid') else '无', _ps_note))
            # 2026-10-27 用户实测: 扫了码却"没反应"最常见原因是展示的二维码已过期
            # (页面刷新/等待太久后, UI 上的静态截图是死码)。检测到过期标记就自动
            # 刷新出新码并重新推给 UI, 用户无需任何操作。
            if qr_refreshed < 8 and qr_expired(page):
                qr_refreshed += 1
                _log('qr', '二维码已过期, 自动刷新出新码(第%d次), 请重新扫描' % qr_refreshed)
                if refresh_qr(page):
                    qr2 = _find_qr(page, time.time() + 25, stale=stale, log_fn=_log)
                    if qr2 is not None and on_qr_png:
                        try:
                            png2 = _shot_qr_box(page, qr2)
                            on_qr_png('data:image/png;base64,' + base64.b64encode(png2).decode())
                        except Exception as e:  # noqa: BLE001
                            _log('qr', '新二维码截图/回调失败(忽略): %s' % e)
            continue
        # ── 登录信号已到(sessionid cookie 或 passport ok), 走确认+收尾 ──
        if not _tscan:
            _tscan = time.time()   # 首次探测到登录信号, 作为"扫码成功"计时起点
            _log('qr', '登录信号命中(来源=%s, 自扫码流程启动 %.1fs)'
                 % ('passport' if (ps is not None and ps.get('state') == 'ok') else 'cookie',
                    time.time() - _tflow))
        # 登录后豆包会跳 ?from_login=1 并弹「下载豆包电脑版」radix dialog
        # 2026-10-28 问题1 提速: 用服务端 passport 接口做权威判定
        # (ok=会话有效, cookie 主集必已齐), 短余量收尾身份 cookie 即落盘提示成功
        # —— 老的 4s/12s 稳定窗让用户扫码后干等 15 秒+。
        if ps is None or ps.get('state') != 'ok':
            ps = passport_session(page)
            if ps.get('state') != 'ok':
                page.wait_for_timeout(800)    # 跳转中/接口抖动, 复核一次
                ps = passport_session(page)
        if ps.get('state') == 'ok':
            _log('qr', '服务端已确认登录(uid=%s…, http=%s), 收尾身份 cookie(扫码后 %.1fs)'
                 % (str(ps.get('uid') or '')[:6], ps.get('http', '?'),
                    time.time() - _tscan))
            # 2026-10-30(问题4/5): 确认登录立刻通知 UI(提示成功 + 全局启动
            # loading), cookie 收尾/账号落盘/账号浏览器启动都在后台继续, 不让用户干等
            if notify:
                try:
                    notify('confirmed', {'name': str(ps.get('name') or '')})
                except Exception as e:  # noqa: BLE001
                    _log('qr', 'confirmed 回调失败(忽略): %s' % e)
            lst = wait_login_cookies(context)
            _log('qr', 'cookie 收尾完成(%d条, 扫码成功累计 %.1fs)'
                 % (len(lst or []), time.time() - _tscan))
            for _ in range(2):
                if dismiss_popups(page) == 0:
                    break
                page.wait_for_timeout(800)
            # 昵称直接复用 passport 结果, 省一次接口往返(问题1 提速)
            return _collect_record(context, page, cookie_list=lst,
                                   nick=str(ps.get('name') or ''))
        # passport 不可用(网络/307): 退回 cookie 稳定窗兜底, 不阻塞登录
        wait_cookies_stable(context, log_fn=_log)
        for _ in range(3):
            if dismiss_popups(page) == 0:
                break
            page.wait_for_timeout(1000)
        return _collect_record(context, page)
    # 超时也要"超时得明白"(2026-11-04 用户要求多打日志好定位): 把最后状态与
    # 最可能原因直接写进异常文案 —— 手机扫了没确认 vs 二维码没被有效扫描 一眼可辨
    try:
        _fin_url = str(page.url or '')[:80]
    except Exception:
        _fin_url = '?'
    try:
        _fin_ck = cookie_map(context)
    except Exception:
        _fin_ck = {}
    if _scanned_logged:
        _hint = ('页面已显示「扫码成功」但服务端始终未确认 —— 多半是手机上没点'
                 '「登录」确认或手机网络异常, 请在手机上确认后重试')
    else:
        _hint = '页面未出现扫码成功提示 —— 二维码可能未被有效扫描(过期/截图滞后), 请重试'
    raise RuntimeError('扫码登录超时（%d 秒）。%s。最后状态: url=%s cookies=%d '
                       'sessionid=%s passport=%s'
                       % (SCAN_WAIT_S, _hint, _fin_url or '?', len(_fin_ck),
                          '有' if _fin_ck.get('sessionid') else '无', _ps_note))


# ── 模式探测(对话模式 / 工作模式) ──────────────────────────────────────────
# 豆包网页右上输入区有个「对话 / 工作」开关, 侧栏还有一个 conversation-mode-switch。
# 豆包**按账号**把这个选择记在 localStorage['mode_select_value'](0=对话, 1=工作),
# 所以登录后读一次就知道这个账号该走哪套视频生成流程:
#   对话模式 → 普通豆包对话通道(现有流程)
#   工作模式 → 办公(飞书租户)通道, 出的是作品库原片
# 三重判据, 任意一个读到就认:
#   ① localStorage['mode_select_value']
#   ② [data-testid="conversation-mode-switch"] 里 data-active="true" 的那个按钮
#   ③ [data-testid="chat_input_action_mode"] 按钮上的文字(它显示的就是当前模式)
MODE_CHAT = 'chat'
MODE_WORK = 'work'

JS_DETECT_MODE = """() => {
  const out = {mode_select_value: null, active_label: '', button_label: '',
               has_switch: false, office_cookie: false, reply_mode: null};
  try { const v = localStorage.getItem('mode_select_value');
        out.mode_select_value = (v === null || v === '') ? null : String(v); } catch (e) {}
  try { const v = localStorage.getItem('default_reply_mode_web_value');
        out.reply_mode = (v === null || v === '') ? null : String(v); } catch (e) {}
  try { const sw = document.querySelector('[data-testid="conversation-mode-switch"]');
        out.has_switch = !!sw;
        if (sw) { const b = sw.querySelector('button[data-active="true"]');
                   out.active_label = b ? (b.innerText || '').trim().slice(0, 10) : ''; } } catch (e) {}
  try { const b = document.querySelector('[data-testid="chat_input_action_mode"]');
        out.button_label = b ? (b.innerText || '').trim().slice(0, 10) : ''; } catch (e) {}
  try { out.office_cookie = document.cookie.includes('LARK_SUITE_ACCESS_TOKEN'); } catch (e) {}
  return out;
}"""


def mode_from_raw(raw: dict) -> str:
    """从原始信号判定模式(纯逻辑, 可单测)。

    ① 开关上高亮的那个(对话/工作) —— 最准
    ② 输入区模式按钮的文字
    ③ localStorage.mode_select_value(0=对话, 1=工作)
    判不出来返回 '' (**不猜**), 上层按默认值走。
    """
    raw = raw if isinstance(raw, dict) else {}
    label = '%s|%s' % (raw.get('active_label') or '', raw.get('button_label') or '')
    if '工作' in label:
        return MODE_WORK
    if '对话' in label:
        return MODE_CHAT
    v = str(raw.get('mode_select_value') or '')
    if v == '1':
        return MODE_WORK
    if v == '0':
        return MODE_CHAT
    return ''


def detect_chat_mode(page) -> dict:
    """探测账号在豆包上是「对话模式」还是「工作模式」。

    返回 {'mode': 'chat'|'work'|'', 'raw': {...}}。探测不到不猜(mode=''), 交由上层按默认值走。
    """
    raw = {}
    try:
        raw = page.evaluate(JS_DETECT_MODE) or {}
    except Exception as e:  # noqa: BLE001 探测失败绝不影响登录
        log('mode', '模式探测失败(忽略): %s' % e)
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    mode = mode_from_raw(raw)
    # 办公 cookie 是旁证(绑了飞书租户才有)—— 只记日志, 不当判据
    log('mode', '账号模式探测: mode=%s raw=%s' % (mode or '未知', json.dumps(raw, ensure_ascii=False)))
    return {'mode': mode, 'raw': raw}


def collect_record(context, page, cookie_list: list = None, nick: str = None) -> dict:
    """公开别名(2026-12-23 第三十三批: 浏览器登录链路在 manager 里调用)。"""
    return _collect_record(context, page, cookie_list=cookie_list, nick=nick)


def _collect_record(context, page, cookie_list: list = None, nick: str = None) -> dict:
    """从已登录 context 提取 cookies+指纹+UA, 组装账号记录(不含 key, 由 save_account 生成)。

    2026-10-28 问题5: 记录新增 cookie_list(带 domain/secure/httpOnly/sameSite/expires
    的完整属性快照), 打开账号窗口时按原属性回放 —— 只回放 name→value 会把 hostOnly/
    过期属性弄丢, 豆包不认, 窗口停在游客态。
    2026-10-28 问题1: 可传入登录环已采集的 cookie_list 与昵称(省一次 passport 往返)。
    """
    cmap = cookie_map(context)
    if not cmap.get('sessionid'):
        raise RuntimeError('未能提取到 sessionid, 登录可能未成功')
    try:
        ua = page.evaluate('navigator.userAgent')
    except Exception:  # noqa: BLE001
        ua = ''
    fp = extract_fingerprint(page)
    # 探测账号模式(对话/工作)—— 决定这个账号走哪套视频生成流程
    mode_info = detect_chat_mode(page)
    # 顺手拿服务端昵称(扫码登录豆包不下发名字, 老版列表里只能显示 key 前缀);
    # 调用方已在登录环做过 passport 判定时直接复用, 不再二次请求
    if nick is None:
        ps = passport_session(page)
        if ps.get('state') == 'ok':
            nick = (ps.get('name') or '')
    nick = (nick or '').strip()
    return {
        'name': nick,
        'avatar': '',
        'chat_mode': mode_info.get('mode') or '',
        'chat_mode_raw': json.dumps(mode_info.get('raw') or {}, ensure_ascii=False),
        'user_agent': ua,
        'device_id': fp.get('device_id') or '',
        'web_id': fp.get('web_id') or fp.get('device_id') or '',
        'ms_token': fp.get('ms_token') or '',
        'cookies': cmap,
        'cookie_list': cookie_list or cookie_attr_list(context),
        'saved_at': int(time.time()),
    }


def import_login(context, page, cookie_map: dict, user_agent: str = '',
                 fingerprint: dict = None, name: str = '') -> dict:
    """Cookie 导入登录: 灌 cookie → 打开 /chat/ 验证 → 采集指纹(缺的回填记录值)。

    2026-10-28: 登录判定改用服务端 passport 接口(权威), 页面墙文案只作接口
    异常时的兜底 —— 游客假可用态(能打字但有「登录」按钮)不再误判为登录成功。
    """
    inject_cookies(context, cookie_map)
    if not (cookie_map or {}).get('sessionid'):
        raise RuntimeError('导入数据缺少 sessionid')
    page.goto('https://www.doubao.com/chat/', wait_until='domcontentloaded', timeout=30000)
    page.wait_for_timeout(2000)
    dismiss_popups(page)
    ps = passport_session(page)
    log('import', 'passport 判定: state=%s uid=%s' % (ps.get('state'), str(ps.get('uid') or '')[:8]))
    if ps.get('state') == 'anonymous':
        raise RuntimeError('Cookie 已失效(服务端判定未登录), 请重新扫码')
    if ps.get('state') != 'ok' and page_shows_login_wall(page):
        raise RuntimeError('Cookie 已失效(页面仍是登录墙), 请重新扫码')
    rec = _collect_record(context, page)
    log('import', '导入采集完成: cookies=%d条 cookie_list=%d条 name=%r'
        % (len(rec.get('cookies') or {}), len(rec.get('cookie_list') or []),
           rec.get('name') or ''))
    fp = fingerprint or {}
    for k in ('device_id', 'web_id', 'ms_token'):
        if not rec.get(k) and fp.get(k):
            rec[k] = fp[k]
    rec['user_agent'] = rec.get('user_agent') or user_agent or ''
    rec['name'] = name or rec.get('name') or ''
    return rec

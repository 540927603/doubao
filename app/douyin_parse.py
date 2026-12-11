# -*- coding: utf-8 -*-
"""抖音链接解析(2026-11-16 批量复刻): 分享口令 → 视频 ID → 无水印直链 → 本机下载。

方案移植自 test10 实战验证的 douyin_browser_parser.py:
- 2026-09 实测: 纯 HTTP(curl/PHP) 请求 www.douyin.com 一律被 TLS 指纹风控拦,
  只有真实 Chromium 页面上下文里的 fetch 才能拿到完整 aweme_detail
  (bit_rate 档位 + douyinvod 无水印直链), 无需 a_bogus 签名。
- EXE 内置 Playwright Chromium(与豆包引擎同款, chromium.ensure() 探测/兜底),
  解析全程在用户本机跑, 不占服务器 CPU, 不经服务器转发。

流程: extract_candidates(粘贴文本去重) → 短链 goto 跳转提 ID →
douyin.com 主页 → 页面上下文 fetch detail 接口(被风控自动 reload 重试) →
归一化输出 → download_video 无水印落盘。
"""
import json
import os
import re

# ── 链接/ID 提取 ─────────────────────────────────────────────────

# 分享文本里的 URL(逗号/中文标点/空白为界; 抖音分享口令整段粘贴也能抓出)
_URL_RE = re.compile(r'https?://[^\s，。,;；）)】\]"\'<>]{6,}', re.I)
# 纯数字行 = 用户直接贴的视频 ID(口令复制时 URL 丢失的兜底)
_BARE_ID_RE = re.compile(r'^\d{6,20}$')
# 从 URL/跳转后的地址提取 aweme_id(覆盖视频页/note/幻灯/分享页/嵌 modal_id)
_ID_PATTERNS = (
    r'/video/(\d+)', r'modal_id=(\d+)', r'/note/(\d+)',
    r'/share/slides/(\d+)', r'/share/video/(\d+)', r'/share/photo/(\d+)',
)
# 只认抖音系域名(别的链接直接报"不是抖音链接", 不浪费浏览器跳转)
_DOUYIN_HOSTS = ('v.douyin.com', 'douyin.com', 'iesdouyin.com')

DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')


def parse_cookie_string(cookie: str) -> list:
    """'k=v; k2=v2' → playwright add_cookies 列表(.douyin.com 单域即可)。"""
    out = []
    for pair in (cookie or '').split(';'):
        pair = pair.strip()
        if not pair or '=' not in pair:
            continue
        name, _, value = pair.partition('=')
        name, value = name.strip(), value.strip()
        if name:
            out.append({'name': name, 'value': value,
                        'domain': '.douyin.com', 'path': '/'})
    return out


def _is_douyin(url: str) -> bool:
    u = (url or '').lower()
    return any(('://' + h) in u or ('.' + h) in u or u.startswith(h) for h in _DOUYIN_HOSTS)


def extract_id(url: str) -> str:
    for pat in _ID_PATTERNS:
        m = re.search(pat, url or '')
        if m:
            return m.group(1)
    return ''


def extract_candidates(text: str) -> list:
    """分享口令整段粘贴 → 有序去重的候选列表([{token,url_or_id}])。

    token 归一化(去尾斜杠)去重; 同一条视频既贴短链又贴完整页链接时,
    先都保留, 解析阶段按 aweme_id 再去重(先到先得)。
    """
    text = str(text or '')
    seen, out = set(), []
    for url in _URL_RE.findall(text):
        url = url.rstrip('.,;、）)]】\'"')
        if not _is_douyin(url):
            continue
        key = url.rstrip('/')
        if key in seen:
            continue
        seen.add(key)
        out.append({'token': key, 'kind': 'url', 'value': url})
    # 剩余行里挖纯数字 ID 行(去掉 URL 后逐行判断)
    rest = _URL_RE.sub(' ', text)
    for line in rest.splitlines():
        line = line.strip().strip('.,;、）)]】\'"')
        if not line or not _BARE_ID_RE.match(line):
            continue
        if line in seen:
            continue
        seen.add(line)
        out.append({'token': line, 'kind': 'id', 'value': line})
    return out


# ── 页面上下文 fetch 详情接口(JS 内归一化, 减小回传体积) ──────────
# 被风控时接口返回非 JSON 文本(如 "Blocked by ..."), 单独分类便于上层重试
_FETCH_DETAIL_JS = r'''
async (vid) => {
    const api = '/aweme/v1/web/aweme/detail/?device_platform=webapp'
              + '&aid=6383&channel=channel_pc_web&version_code=170400&version_name=27.4.0'
              + '&aweme_id=' + encodeURIComponent(vid);
    let r;
    try {
        r = await fetch(api, {credentials: 'include'});
    } catch (e) {
        return {__fetch_error: 'network: ' + String(e)};
    }
    const txt = await r.text();
    let j;
    try {
        j = JSON.parse(txt);
    } catch (e) {
        return {__fetch_error: '非 JSON 响应(HTTP ' + r.status + '): ' + txt.slice(0, 120)};
    }
    if (!j || j.aweme_detail === undefined || j.aweme_detail === null) {
        const fd = j && j.filter_detail ? j.filter_detail : null;
        return {
            __api_status: j ? j.status_code : null,
            filter_reason: fd ? (fd.filter_reason || '') : '',
            notice: fd ? (fd.notice || fd.detail_msg || '') : '',
        };
    }
    const d = j.aweme_detail;
    const v = d.video || {};
    const urlsOf = (node) => (node && (node.url_list || node.urlList)) || [];
    const firstOf = (node) => urlsOf(node)[0] || '';
    const rates = (v.bit_rate || v.bitRateList || []).map(b => ({
        bitRate: b.bit_rate || b.bitRate || 0,
        gear: b.gear_name || b.gear || '',
        urls: urlsOf(b.play_addr || b.playAddr || {}),
    }));
    return {
        desc: d.desc || '',
        author: (d.author && d.author.nickname) || (d.authorInfo && d.authorInfo.nickname) || '',
        cover: firstOf(v.origin_cover) || firstOf(v.cover) || firstOf(v.dynamic_cover) || '',
        duration: v.duration || 0,
        rates: rates,
        play0: firstOf(v.play_addr),
        play_h264: firstOf(v.play_addr_h264),
        play_265: firstOf(v.play_addr_265),
        images: (d.images || []).map(im => firstOf(im)),
    };
}
'''


def _format_result(raw: dict, vid: str) -> dict:
    """FETCH_DETAIL_JS 精简结构 → 统一输出(无水印直链优先 bit_rate 最高档)。"""
    rates = sorted(raw.get('rates') or [], key=lambda x: x.get('bitRate') or 0, reverse=True)
    url = ''
    backup = []
    for r in rates:
        for u in (r.get('urls') or []):
            if not u:
                continue
            if not url:
                url = u
            elif u not in backup:
                backup.append(u)
    if not url:
        url = raw.get('play0') or raw.get('play_h264') or raw.get('play_265') or ''
    if not url:
        return {'ok': False, 'error': '详情接口未返回视频直链'}
    return {
        'ok': True,
        'id': vid,
        'kind': 'image' if (raw.get('images') and not url) else 'video',
        'title': str(raw.get('desc') or '').strip()[:120],
        'author': str(raw.get('author') or '').strip()[:60],
        'duration_ms': int(raw.get('duration') or 0),
        'cover': raw.get('cover') or '',
        'url': url,
        'backup': backup[:5],
    }


# 终态原因映射(作品删除/私密/审核中 —— 不重试直接给用户准确提示)
_FILTER_REASON = {
    'core_dep': '该作品已被作者删除或因违规被平台下架, 无法解析',
    'aweme_not_exist': '该作品不存在或已删除',
    'aweme_private': '该作品为私密作品, 仅作者可见',
    'content_check_failed': '该作品正在审核中或审核未通过, 暂不可见',
}


def parse_many(candidates: list, log=print, timeout_sec: int = 30,
               cookie: str = '') -> list:
    """批量解析候选链接(单个 Chromium 会话跑完全部, 失败逐条隔离不互相拖垮)。

    cookie: 登录态 Cookie 字符串(总后台系统配置下发, 2026-11-18)。
    未带 Cookie 匿名解析仅少数作品可用 —— 详情接口大概率风控拦截;
    带 Cookie 后 fetch aweme/detail 稳定返回完整 aweme_detail(test10 实测)。
    Cookie 失效时接口回非 0 status_code, 上层按"Cookie 已过期"提示。

    返回与候选同序的结果列表: {ok,id,kind,title,author,duration_ms,cover,url,backup}
    或 {ok:False, token, error}。调用方负责并发闸(同一时刻只允许一个解析会话)。
    """
    from playwright.sync_api import sync_playwright

    # chromium 在 engine 子包(2026-11-18 修复: 原 from . import chromium 在
    # app 包下找不到模块, 解析一跑就 ImportError)
    from .engine import chromium as chromium_mod

    cookies = parse_cookie_string(cookie)
    results = [None] * len(candidates)
    if not candidates:
        return results

    exe = chromium_mod.find_executable() or chromium_mod.ensure(log=log)
    launch_kw = {
        'headless': True,
        'args': ['--no-sandbox', '--disable-dev-shm-usage',
                 '--disable-blink-features=AutomationControlled',
                 '--js-flags=--max-old-space-size=256'],
    }
    if exe:
        launch_kw['executable_path'] = exe
    log('抖音解析启动 Chromium(%s), 候选 %d 条'
        % ('内置' if exe else '默认路径', len(candidates)))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kw)
        try:
            ctx = browser.new_context(
                user_agent=DESKTOP_UA,
                viewport={'width': 1920, 'height': 1080},
                locale='zh-CN', timezone_id='Asia/Shanghai')
            ctx.add_init_script(
                'Object.defineProperty(navigator, "webdriver", {get: () => undefined});')
            if cookies:
                ctx.add_cookies(cookies)
                log('已注入抖音登录 Cookie(%d 项)' % len(cookies))
            page = ctx.new_page()
            home_ready = False   # 首次详情 fetch 前 goto 主页, 让页面 JS 写好 msToken

            def _ensure_home():
                nonlocal home_ready
                if home_ready:
                    return
                page.goto('https://www.douyin.com/', wait_until='domcontentloaded',
                          timeout=timeout_sec * 1000)
                page.wait_for_timeout(1500)   # 等 msToken 等风控 cookie 写好
                home_ready = True

            seen_ids = set()   # 解析阶段按 aweme_id 去重(短链+完整链同视频只跑一次)
            for i, cand in enumerate(candidates):
                token = str(cand.get('token') or cand.get('value') or '')
                try:
                    vid = ''
                    if cand.get('kind') == 'id':
                        vid = str(cand.get('value') or '')
                    else:
                        url = str(cand.get('value') or '')
                        vid = extract_id(url)
                        if not vid:
                            # 短链: 跟着跳一次拿真实视频页 URL → 提 ID
                            page.goto(url, wait_until='domcontentloaded',
                                      timeout=timeout_sec * 1000)
                            try:
                                page.wait_for_url('**/video/**', timeout=8000)
                            except Exception:  # noqa: BLE001 note/slides 页不匹配, 从最终 URL 提
                                pass
                            vid = extract_id(page.url)
                            if not vid:
                                log('候选[%d] 短链跳转后仍无 ID: %s' % (i + 1, page.url[:120]))
                    if not vid:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '无法从链接提取视频 ID, 请确认是抖音分享口令'}
                        continue
                    if vid in seen_ids:
                        results[i] = {'ok': False, 'token': token, 'dup': True,
                                      'error': '与前面候选重复, 已跳过'}
                        continue

                    _ensure_home()
                    result = None
                    last_raw = {}
                    for attempt in range(1, 4):
                        try:
                            raw = page.evaluate(_FETCH_DETAIL_JS, vid)
                        except Exception as e:  # noqa: BLE001 页面被导航/崩了 → reload 重试
                            raw = {'__fetch_error': '%s: %s' % (type(e).__name__, e)}
                        if not isinstance(raw, dict):
                            raw = {}
                        last_raw = raw
                        if raw.get('filter_reason'):
                            msg = _FILTER_REASON.get(raw.get('filter_reason'),
                                                     '该作品不可见(原因: %s)'
                                                     % raw.get('filter_reason'))
                            if raw.get('notice'):
                                msg += ' — ' + str(raw['notice'])
                            break
                        retryable = ('__fetch_error' in raw) \
                            or (raw.get('__api_status') not in (None, 0))
                        if not retryable:
                            result = _format_result(raw, vid)
                            break
                        if attempt < 3:
                            # 间歇性风控: reload + 小睡后重 fetch(实测连续快速请求会触发)
                            try:
                                page.reload(wait_until='domcontentloaded', timeout=15000)
                                page.wait_for_timeout(1500)
                            except Exception:  # noqa: BLE001
                                page.wait_for_timeout(1500)

                    if result:
                        seen_ids.add(vid)
                        results[i] = dict(result, token=token)
                        log('候选[%d] 解析成功 id=%s《%s》时长=%.1fs'
                            % (i + 1, vid, result.get('title')[:40],
                               (result.get('duration_ms') or 0) / 1000.0))
                    elif last_raw.get('filter_reason'):
                        results[i] = {'ok': False, 'token': token,
                                      'error': str(last_raw.pop('__msg', '')) or '作品不可见'}
                        log('候选[%d] 作品不可见(filter=%s): %s'
                            % (i + 1, last_raw.get('filter_reason'),
                               results[i]['error'][:120]))
                    elif last_raw.get('__fetch_error'):
                        results[i] = {'ok': False, 'token': token,
                                      'error': '详情接口请求失败: %s' % last_raw['__fetch_error'][:160]}
                        log('候选[%d] 详情接口请求失败(id=%s): %s'
                            % (i + 1, vid, last_raw['__fetch_error'][:200]))
                    elif last_raw.get('__api_status') not in (None, 0):
                        results[i] = {'ok': False, 'token': token,
                                      'error': '抖音接口返回异常状态码 %s(Cookie 已过期或作品不可公开访问, '
                                               '请联系管理员更新 Cookie)' % last_raw.get('__api_status')}
                        log('候选[%d] 接口异常状态码 %s(id=%s, Cookie=%s)'
                            % (i + 1, last_raw.get('__api_status'), vid,
                               '已注入' if cookies else '未注入'))
                    else:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '详情接口未返回可用数据, 请稍后重试'}
                        log('候选[%d] 详情接口无可用数据(id=%s, 原始响应键=%s)'
                            % (i + 1, vid, list(last_raw.keys())[:8]))
                except Exception as e:  # noqa: BLE001 单条失败不拖垮整批
                    results[i] = {'ok': False, 'token': token,
                                  'error': '%s: %s' % (type(e).__name__, e)}
                    log('候选[%d] 解析异常: %s' % (i + 1, e))
        finally:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
    return results


class DownloadCancelled(Exception):
    """下载被用户取消(批量任务终止)。"""


def download_video(url: str, dest: str, log=print, max_mb: int = 100,
                   should_cancel=None, done_cb=None, headers: dict = None) -> str:
    """直链 → 本机流式落盘(超上限/取消即中止并清理半成品)。

    headers: 平台下载头(默认抖音 UA+Referer; 快手/小红书由 sv_parse 传入自家头)。
    """
    import requests

    if headers is None:
        headers = {'User-Agent': DESKTOP_UA, 'Referer': 'https://www.douyin.com/'}
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + '.part'   # 半成品临时文件(失败/取消清理, 全成功才原子改名)
    total = 0
    try:
        with requests.get(url, headers=headers, stream=True,
                          timeout=(30, 60), allow_redirects=True) as r:
            r.raise_for_status()
            ct = (r.headers.get('Content-Type') or '').lower()
            if 'text/html' in ct or 'application/json' in ct:
                raise RuntimeError('直链返回的不是视频(可能已失效或被风控)')
            clen = int(r.headers.get('Content-Length') or 0)
            if clen and clen > max_mb * 1048576:
                raise RuntimeError('视频 %.1fMB 超过 %dMB 上限, 请手动压缩后再复刻'
                                   % (clen / 1048576, max_mb))
            with open(part, 'wb') as fp:
                for chunk in r.iter_content(262144):
                    if should_cancel and should_cancel():
                        raise DownloadCancelled()
                    if not chunk:
                        continue
                    fp.write(chunk)
                    total += len(chunk)
                    if total > max_mb * 1048576:
                        raise RuntimeError('视频超过 %dMB 上限, 请手动压缩后再复刻' % max_mb)
                    if done_cb:
                        done_cb(total, clen)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    os.replace(part, dest)
    log('视频已下载 %s (%.1fMB)' % (os.path.basename(dest), total / 1048576))
    return dest

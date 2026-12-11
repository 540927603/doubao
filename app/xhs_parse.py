# -*- coding: utf-8 -*-
"""小红书链接解析(2026-11-18): 分享口令 → 笔记页渲染 → INITIAL_STATE → 视频直链。

与抖音/快手同一浏览器方案(内置 Playwright Chromium, 本机解析不占服务器):
- 小红书 web 分享页把笔记数据挂在 window.__INITIAL_STATE__.note.noteDetailMap,
  hydration 完成后页面内 evaluate 直接取; 视频笔记走 note.video.media.stream
  (h264 masterUrl 无水印直链), 图文笔记取 imageList。
- 小红书风控比快手松、比抖音紧: 匿名(无 Cookie)能解析大多数公开笔记,
  但少数会弹登录墙/触发"当前笔记暂时无法浏览" —— 这类不重试, 直接给用户
  明确原因(总后台暂未配置小红书 Cookie, 后续如需可扩展)。
- 兜底三层: INITIAL_STATE 主源 → <video>/og:video meta → 网络拦截 mp4。

注意: xhslink.com / xhslink.cn 短链跳转落地时才携带 xsec_token 鉴权参数
(App 实际生成的短链本身不带查询串), 跟随跳转必须保留完整 URL,
否则笔记页会判定无权限 —— 本实现始终 goto 完整原始链接。
"""
import re

_URL_RE = re.compile(r'https?://[^\s，。,;；）)】\]"\'<>]{6,}', re.I)
_ID_PATTERNS = (
    r'/explore/([0-9A-Za-z]+)', r'/discovery/item/([0-9A-Za-z]+)',
    r'/search-result/([0-9A-Za-z]+)',
)
# 小红书 App 实际生成 xhslink.cn 短链(2026-11 实测口令), 老格式 xhslink.com 兼容保留
_XHS_HOSTS = ('xhslink.cn', 'xhslink.com', 'xiaohongshu.com')

DESKTOP_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36')


def parse_cookie_string(cookie: str) -> list:
    """'k=v; k2=v2' → playwright add_cookies 列表(.xiaohongshu.com 单域即可)。

    关键字段 a1(签名种子)/web_session(登录态)/webId, 管理员整串粘贴原样注入。
    """
    out = []
    for pair in (cookie or '').split(';'):
        pair = pair.strip()
        if not pair or '=' not in pair:
            continue
        name, _, value = pair.partition('=')
        name, value = name.strip(), value.strip()
        if name:
            out.append({'name': name, 'value': value,
                        'domain': '.xiaohongshu.com', 'path': '/'})
    return out


def _is_xhs(url: str) -> bool:
    u = (url or '').lower()
    return any(('://' + h) in u or ('.' + h) in u or u.startswith(h) for h in _XHS_HOSTS)


def extract_id(url: str) -> str:
    for pat in _ID_PATTERNS:
        m = re.search(pat, url or '')
        if m:
            return m.group(1)
    return ''


def _decode_redirect_target(page_url: str) -> str:
    """登录页 /login?redirectPath=<URL编码的原始笔记地址> 里解出真实笔记 URL。

    风控 IP/匿名环境下, 短链会被 302 到登录页, 但 redirectPath 参数里
    带着含 xsec_token 的完整笔记地址 —— 解出来直接重试, 不必真登录。
    """
    if '/login' not in (page_url or ''):
        return ''
    m = re.search(r'[?&]redirectPath=([^&]+)', page_url)
    if not m:
        return ''
    from urllib.parse import unquote
    target = unquote(m.group(1))
    return target if (_is_xhs(target) and extract_id(target)) else ''


def extract_candidates(text: str) -> list:
    """分享口令整段粘贴 → 有序去重的候选列表([{token,url_or_id}])。"""
    text = str(text or '')
    seen, out = set(), []
    for url in _URL_RE.findall(text):
        url = url.rstrip('.,;、）)]】\'"')
        if not _is_xhs(url):
            continue
        key = url.rstrip('/')
        if key in seen:
            continue
        seen.add(key)
        out.append({'token': key, 'kind': 'url', 'value': url})
    return out


# ── 页面内提取 JS: INITIAL_STATE 主源, 兼容视频笔记与图文笔记 ──
_EXTRACT_JS = r'''
() => {
    const out = {
        title: document.querySelector('meta[property="og:title"]')?.content || document.title || '',
        desc: document.querySelector('meta[property="og:description"]')?.content || '',
        ogVideo: document.querySelector('meta[property="og:video"]')?.content
              || document.querySelector('meta[property="og:video:url"]')?.content || '',
        ogType: document.querySelector('meta[property="og:type"]')?.content || '',
        ogImage: document.querySelector('meta[property="og:image"]')?.content || '',
        hasVideoEl: !!document.querySelector('video'),
        videoSrc: '', videoPoster: '', videoDuration: 0,
        author: '', images: [], noteId: '', blocked: '',
    };
    // 登录墙/风控页探测(此时 INITIAL_STATE 里没有 note 数据)
    const wall = document.querySelector('.login-container, .auth-container, .login-btn');
    if (wall && !document.querySelector('video')) out.blocked = 'login';
    try {
        const st = window.__INITIAL_STATE__;
        const map = st && st.note && st.note.noteDetailMap;
        if (map && typeof map === 'object') {
            for (const nid of Object.keys(map)) {
                const node = map[nid];
                const note = node && (node.note || node.noteCard);
                if (!note || typeof note !== 'object') continue;
                if (nid && nid !== 'undefined') out.noteId = nid;
                if (note.title && !out.title) out.title = note.title;
                if (note.desc && !out.desc) out.desc = note.desc;
                if (note.user && note.user.nickname && !out.author) out.author = note.user.nickname;
                // 视频笔记: media.stream 里 h264 优先(浏览器兼容最好), h265 兜底
                const stream = note.video && note.video.media && note.video.media.stream;
                if (stream) {
                    const pick = (arr) => (arr || []).find(x => x && x.masterUrl) || null;
                    const item = pick(stream.h264) || pick(stream.h265) || pick(stream.av1);
                    if (item && item.masterUrl) out.videoSrc = item.masterUrl;
                    if (note.video.duration) out.videoDuration = note.video.duration;
                    const cover = note.video && note.video.image
                        && (note.video.image.firstFrame || note.video.image);
                    if (cover && cover.url && !out.videoPoster) out.videoPoster = cover.url;
                }
                // 图文笔记: imageList 逐张取无水印原图(urlDefault 优先)
                if (Array.isArray(note.imageList) && note.imageList.length) {
                    out.images = note.imageList.map(im =>
                        (im && (im.urlDefault || im.url || (im.infoList || [])[1]?.url
                            || (im.infoList || [])[0]?.url)) || '').filter(Boolean);
                }
                break;  // 第一个有效 note 节点就是目标
            }
        }
    } catch (e) {}
    if (!out.videoSrc) {
        const v = document.querySelector('video');
        if (v) out.videoSrc = v.src || v.currentSrc || '';
    }
    return out;
}
'''


def _page_xsec_token(page_url: str) -> str:
    """笔记页 URL 查询串里的 xsec_token(feed API 鉴权必需, base64 含 = 填充)。"""
    m = re.search(r'[?&]xsec_token=([^&]+)', page_url or '')
    if not m:
        return ''
    from urllib.parse import unquote
    return unquote(m.group(1))


# ── A层·免登录 API 直取(2026-11-18): 页面上下文内用小红书自家签名函数
# window._webmsxyw 签出 x-s/x-t 请求头后 fetch feed 接口 —— 走站点自己的
# JS 签名无需逆向算法, 匿名也能拿结构化数据(hydration 被风控打断时的兜底)。
# 响应字段 snake/camel 双兼容(不同版本接口命名不一致)。
_FEED_API_JS = r'''
async (arg) => {
    const url = '/api/sns/web/v1/feed';
    const body = {
        source_note_id: arg.noteId,
        image_formats: ['jpg', 'webp', 'avif'],
        extra: {need_body_topic: 1},
        xsec_source: 'pc_feed',
        xsec_token: arg.xsecToken || '',
    };
    if (typeof window._webmsxyw !== 'function') return {error: 'no_sign_fn'};
    const sign = window._webmsxyw(url, body);
    if (!sign || !sign['x-s']) return {error: 'no_sign'};
    const resp = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json;charset=UTF-8',
            'x-s': sign['x-s'],
            'x-t': String(sign['x-t']),
        },
        body: JSON.stringify(body),
        credentials: 'include',
    });
    if (!resp.ok) return {error: 'http_' + resp.status};
    let j = null;
    try { j = await resp.json(); } catch (e) { return {error: 'bad_json'}; }
    if (!j || j.code !== 0 || !j.data) return {error: (j && j.msg) || ('code_' + (j && j.code))};
    const items = (j.data.items || []);
    let card = null;
    for (const it of items) {
        const c = it && (it.note_card || it.noteCard);
        if (c && (c.id === arg.noteId || c.note_id === arg.noteId)) { card = c; break; }
        if (c && !card) card = c;
    }
    if (!card) return {error: 'empty_items'};
    const out = {
        title: card.title || '', desc: card.desc || '',
        author: (card.user && (card.user.nickname || card.user.nickName)) || '',
        videoSrc: '', videoPoster: '', videoDuration: 0, images: [],
        blocked: '', noteId: arg.noteId,
    };
    // 视频笔记: video.media.stream, h264 优先(h265/av1 兜底), master_url 无水印
    const media = (card.video && card.video.media) || {};
    const stream = media.stream || {};
    const pick = (arr) => (arr || []).find(x => x && (x.masterUrl || x.master_url)) || null;
    const item = pick(stream.h264) || pick(stream.h265) || pick(stream.av1);
    if (item) out.videoSrc = item.masterUrl || item.master_url || '';
    if (card.video && card.video.duration) out.videoDuration = card.video.duration;
    const cover = card.video && card.video.image
        && (card.video.image.firstFrame || card.video.image.first_frame || card.video.image);
    if (cover) out.videoPoster = cover.url || cover.urlDefault || cover.url_default || '';
    // 图文笔记: image_list, url_default 为无水印原图, snake/camel 双兼容
    const imgs = card.image_list || card.imageList || [];
    for (const im of imgs) {
        let u = im.url_default || im.urlDefault || im.url || '';
        if (!u && Array.isArray(im.info_list || im.infoList)) {
            const infos = im.info_list || im.infoList;
            const best = infos.find(x => x && /WB_DFT/i.test(x.image_scene || '')) || infos[0];
            if (best && best.url) u = best.url;
        }
        if (u) out.images.push(u);
    }
    return out;
}
'''


def _format_result(raw: dict, token: str, nid: str, backup: list) -> dict:
    is_img = bool(raw.get('images')) and not raw.get('videoSrc')
    title = str(raw.get('title') or raw.get('desc') or '').strip()[:120]
    out = {
        'ok': True,
        'id': nid or str(raw.get('noteId') or ''),
        'kind': 'image' if is_img else 'video',
        'title': title or '小红书笔记',
        'author': str(raw.get('author') or '').strip()[:60],
        'duration_ms': int(float(raw.get('videoDuration') or 0)),
        'cover': raw.get('videoPoster') or raw.get('ogImage')
                 or (raw.get('images') or [''])[0] or '',
        'url': raw.get('videoSrc') or '',
        'backup': backup[:5],
        'token': token,
    }
    if is_img:
        # 图文笔记: url 字段存首图, images 全量回传(EXE 侧逐张下载)
        out['url'] = raw['images'][0]
        out['images'] = raw['images']
    return out


def parse_many(candidates: list, log=print, timeout_sec: int = 45,
               cookie: str = '') -> list:
    """批量解析候选笔记(单个 Chromium 会话逐条 goto, 失败逐条隔离)。

    cookie: 总后台下发的小红书登录 Cookie(bridge 按需拉取, 2026-11-18),
    注入后等同已登录浏览器, 可过登录墙; 为空时按匿名模式尝试。
    返回与候选同序: {ok,id,kind,title,author,duration_ms,cover,url,images?,backup,token}
    或 {ok:False, token, error}。调用方负责并发闸(同一时刻只允许一个解析会话)。
    """
    from playwright.sync_api import sync_playwright

    # chromium 在 engine 子包(与豆包引擎同款内置浏览器, 见 engine/chromium.py)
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
    log('小红书解析启动 Chromium(%s, %s), 候选 %d 条'
        % ('内置' if exe else '默认路径',
           '已登录' if cookies else '匿名', len(candidates)))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kw)
        try:
            ctx = browser.new_context(
                user_agent=DESKTOP_UA,
                viewport={'width': 1280, 'height': 860},
                locale='zh-CN', timezone_id='Asia/Shanghai')
            ctx.add_init_script(
                'Object.defineProperty(navigator, "webdriver", {get: () => undefined});')
            if cookies:
                # B层·登录态通道: a1/web_session/webId 注入后登录墙直接消失
                ctx.add_cookies(cookies)
                log('已注入小红书登录 Cookie(%d 项)' % len(cookies))
            page = ctx.new_page()

            # 网络拦截兜底: 捕 mp4 直链(视频笔记 stream 没下发时)
            captured = []

            def _on_response(resp):
                try:
                    u = resp.url
                    ct = (resp.headers.get('content-type') or '').lower()
                    if ct.startswith('video/') or '.mp4' in u or '.m3u8' in u:
                        captured.append(u)
                except Exception:  # noqa: BLE001
                    pass

            page.on('response', _on_response)

            seen_ids = set()   # 解析阶段按笔记 ID 去重(短链+完整链同笔记只跑一次)
            for i, cand in enumerate(candidates):
                token = str(cand.get('token') or cand.get('value') or '')
                captured.clear()
                try:
                    url = str(cand.get('value') or '')
                    # 完整页链接自带笔记 ID, 进浏览器前就能判重(短链跳转后判)
                    nid0 = extract_id(url)
                    if nid0 and nid0 in seen_ids:
                        results[i] = {'ok': False, 'token': token, 'dup': True,
                                      'error': '与前面候选重复, 已跳过'}
                        continue
                    # 短链跳转必须保留完整查询串(xsec_token 鉴权), 直接 goto 原链接
                    page.goto(url, wait_until='domcontentloaded',
                              timeout=timeout_sec * 1000)
                    # 风控 IP 下短链会被 302 到 /login, redirectPath 里藏着
                    # 带 xsec_token 的真实笔记地址 —— 解出来直接重试一次
                    target = _decode_redirect_target(page.url)
                    if target:
                        log('  ↳ 短链被重定向到登录页, 解出真实笔记地址重试')
                        url = target
                        page.goto(target, wait_until='domcontentloaded',
                                  timeout=timeout_sec * 1000)
                    # 等 hydration: note 数据或 video 出现(超时继续走兜底)
                    try:
                        page.wait_for_function(
                            '() => !!(document.querySelector("video")'
                            ' || (window.__INITIAL_STATE__ && window.__INITIAL_STATE__.note'
                            ' && window.__INITIAL_STATE__.note.noteDetailMap'
                            ' && Object.keys(window.__INITIAL_STATE__.note.noteDetailMap).length))',
                            timeout=min(15000, timeout_sec * 1000))
                    except Exception:  # noqa: BLE001
                        pass

                    raw = page.evaluate(_EXTRACT_JS)
                    if not isinstance(raw, dict):
                        raw = {}
                    # 登录墙 DOM 晚于 INITIAL_STATE 挂载: 首次既没数据也没探到墙时
                    # 稍候复测一次, 避免把"需要登录"误报成"无法提取笔记 ID"
                    if (not raw.get('videoSrc') and not raw.get('images')
                            and not raw.get('blocked')):
                        page.wait_for_timeout(1500)
                        raw2 = page.evaluate(_EXTRACT_JS)
                        if isinstance(raw2, dict):
                            for k, v in raw2.items():
                                if v and not raw.get(k):
                                    raw[k] = v
                    nid = extract_id(page.url) or nid0
                    if nid and nid in seen_ids:
                        results[i] = {'ok': False, 'token': token, 'dup': True,
                                      'error': '与前面候选重复, 已跳过'}
                        log('候选[%d] 与前面候选重复(同一笔记), 已跳过' % (i + 1))
                        continue
                    if nid:
                        seen_ids.add(nid)
                    video_url = str(raw.get('videoSrc') or '') or str(raw.get('ogVideo') or '')
                    # og:video meta 就是视频笔记的播放直链(2026-11-19 长隆实测:
                    # sns-video-v2 .mp4 16.9MB) —— 之前只用于下方条件判断没写回
                    # raw, _format_result 只看 videoSrc → 视频笔记被误判成图文、
                    # 直链白白丢掉。采信条件: og:type 为 video 系或页面挂了
                    # 播放器, 且 URL 带媒体特征(双重闸门防图文页误挂)
                    if not raw.get('videoSrc') and raw.get('ogVideo'):
                        og = str(raw['ogVideo'])
                        og_media = ('.mp4' in og or '.m3u8' in og
                                    or '/stream/' in og)
                        og_signal = (str(raw.get('ogType') or '').startswith('video')
                                     or raw.get('hasVideoEl'))
                        if og_media and og_signal:
                            raw['videoSrc'] = og
                    backup = []
                    if not video_url and not raw.get('images') and captured:
                        mp4 = [u for u in captured if '.mp4' in u]
                        m3u = [u for u in captured if '.m3u8' in u]
                        pool = mp4 + m3u
                        if pool:
                            video_url = pool[0]
                            backup = pool[1:5]

                    # A层·免登录 API 直取: 页面数据没渲染出来(hydration 被风控打断)
                    # 时, 用站点自家签名函数直取 feed 接口的结构化笔记数据。
                    # 另: 视频笔记的封面图也挂在 imageList 里, hydration 早于
                    # 播放器/video 元素挂载时会抓到"只有封面没有视频流"的样子,
                    # 把视频笔记误判成图文(2026-11-19 长隆实测) —— 凡未取得
                    # 视频流的结果都用 feed 接口复核一次(视频笔记必有 video.media.stream)
                    if not video_url and nid:
                        xsec = _page_xsec_token(page.url) or _page_xsec_token(url)
                        if xsec:
                            try:
                                log('候选[%d] 视频流未取到, 尝试 feed API 直取复核'
                                    % (i + 1))
                                api_raw = page.evaluate(_FEED_API_JS,
                                                        {'noteId': nid, 'xsecToken': xsec})
                                if isinstance(api_raw, dict) and not api_raw.get('error'):
                                    for k in ('title', 'desc', 'author', 'videoSrc',
                                              'videoPoster', 'videoDuration', 'images'):
                                        v = api_raw.get(k)
                                        # raw.images 初始为 [], 空值也会被覆盖
                                        if v and not raw.get(k):
                                            raw[k] = v
                                elif isinstance(api_raw, dict) and api_raw.get('error'):
                                    log('候选[%d] feed API 直取失败: %s'
                                        % (i + 1, api_raw.get('error')))
                            except Exception as ae:  # noqa: BLE001 A层失败不阻断兜底链
                                log('候选[%d] feed API 直取异常: %s' % (i + 1, ae))
                            video_url = str(raw.get('videoSrc') or '') or video_url

                    if video_url or raw.get('images'):
                        results[i] = _format_result(raw, token, nid, backup)
                        log('候选[%d] 解析成功(%s)《%s》'
                            % (i + 1, results[i]['kind'],
                               results[i]['title'][:40]))
                        continue

                    if raw.get('blocked') == 'login' or '/login' in (page.url or ''):
                        # 登录墙: Cookie 已注入=失效/权限不足, 未配置=明确引导管理员
                        err = ('小红书 Cookie 已失效或权限不足, 请联系管理员在'
                               '「系统配置」重新抓取' if cookies
                               else '该笔记需要登录才能浏览(小红书风控), 请联系管理员在'
                                    '「系统配置」配置小红书 Cookie')
                        results[i] = {'ok': False, 'token': token, 'error': err}
                    elif nid:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '笔记数据未下发(可能已被删除/限流/需要登录), 请稍后重试'}
                    else:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '无法从链接提取笔记 ID, 请确认是小红书分享口令'}
                    log('候选[%d] 解析失败: %s' % (i + 1, results[i]['error']))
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

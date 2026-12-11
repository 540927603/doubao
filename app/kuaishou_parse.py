# -*- coding: utf-8 -*-
"""快手链接解析(2026-11-18 移植): 分享口令 → 视频页渲染 → INIT_STATE → 无水印直链。

方案移植自 test10 实战验证的 kuaishou_browser_parser.py:
- 快手新版 web 已迁 Vue SSR + JS hydration, 纯 SSR HTML 拿不到视频元数据;
  且桌面 UA + 桌面分辨率会拿到 SPA 空壳(INIT_STATE 不下发) —— 必须用
  移动 UA + 手机分辨率(390x844 is_mobile), 服务端才会把含 mainMvUrls/
  photoType 的完整数据塞进 window.INIT_STATE(test10 两次实测对比结论)。
- EXE 内置 Playwright Chromium(与豆包引擎同款, chromium.ensure() 探测/兜底),
  解析全程在用户本机跑, 不占服务器 CPU, 不经服务器转发。
- 兜底三层: INIT_STATE 主数据源 → <video> 元素/og:video meta → 网络拦截
  (response 事件捕 mp4/m3u8 + JSON XHR 里的 photoUrl)。

流程: extract_candidates(粘贴文本去重) → 逐条 goto 分享链(短链自动跟随跳转)
→ 等 hydration → 页面内 evaluate 提取 → 归一化输出(与抖音同构)。
"""
import re

# ── 链接/ID 提取 ─────────────────────────────────────────────────

_URL_RE = re.compile(r'https?://[^\s，。,;；）)】\]"\'<>]{6,}', re.I)
# 快手视频 ID 不是纯数字(形如 3xabcdEfgh), 只认 URL 路径
_ID_PATTERNS = (
    r'/short-video/([0-9A-Za-z_-]+)', r'/short/([0-9A-Za-z_-]+)',
    r'photoId=([0-9A-Za-z_-]+)', r'modal_id=([0-9A-Za-z_-]+)',
)
# 只认快手系域名(分享短链 v.kuaishou.com / 主站 / 老域名)
_KUAISHOU_HOSTS = ('v.kuaishou.com', 'kuaishou.com', 'gifshow.com', 'chenzhongtech.com')

# 快手必须移动端身份才下发完整 INIT_STATE(test10 实测结论)
MOBILE_UA = ('Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) '
             'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 '
             'Mobile/15E148 Safari/604.1')


def _is_kuaishou(url: str) -> bool:
    u = (url or '').lower()
    return any(('://' + h) in u or ('.' + h) in u or u.startswith(h) for h in _KUAISHOU_HOSTS)


def extract_id(url: str) -> str:
    for pat in _ID_PATTERNS:
        m = re.search(pat, url or '')
        if m:
            return m.group(1)
    return ''


def extract_candidates(text: str) -> list:
    """分享口令整段粘贴 → 有序去重的候选列表([{token,url_or_id}])。

    token 归一化(去尾斜杠)去重; 快手没有"裸 ID 行"场景(短链必带),
    所以只认 URL, 与抖音不同。
    """
    text = str(text or '')
    seen, out = set(), []
    for url in _URL_RE.findall(text):
        url = url.rstrip('.,;、）)]】\'"')
        if not _is_kuaishou(url):
            continue
        key = url.rstrip('/')
        if key in seen:
            continue
        seen.add(key)
        out.append({'token': key, 'kind': 'url', 'value': url})
    return out


# ── 页面内提取 JS: INIT_STATE 主源 + <video>/og meta 兜底, 一次抓全 ──
_EXTRACT_JS = r'''
() => {
    const out = {
        title: document.querySelector('meta[property="og:title"]')?.content || document.title || '',
        desc: document.querySelector('meta[property="og:description"]')?.content || '',
        ogVideo: document.querySelector('meta[property="og:video"]')?.content
              || document.querySelector('meta[property="og:video:url"]')?.content
              || document.querySelector('meta[property="og:video:secure_url"]')?.content || '',
        ogImage: document.querySelector('meta[property="og:image"]')?.content || '',
        videoSrc: '', videoPoster: '', videoDuration: 0,
        author: '', photoId: '', photoType: '', blockedReason: '',
    };
    const v = document.querySelector('video');
    if (v) {
        out.videoSrc = v.src || v.currentSrc || '';
        if (!out.videoSrc) {
            const src = v.querySelector('source');
            if (src) out.videoSrc = src.src || '';
        }
        out.videoPoster = v.poster || '';
        out.videoDuration = v.duration || 0;
    }
    // INIT_STATE 是快手新版 h5-share 主数据源: key 是混淆串, value.photo 含完整数据
    try {
        const init = window.INIT_STATE;
        if (init && typeof init === 'object') {
            for (const k of Object.keys(init)) {
                const node = init[k];
                if (!node || typeof node !== 'object') continue;
                const ph = node.photo;
                if (!ph || typeof ph !== 'object') continue;
                if (ph.caption && !out.title) out.title = ph.caption;
                if (ph.userName && !out.author) out.author = ph.userName;
                const cover = (ph.coverUrls || [])[0];
                if (cover && cover.url && !out.videoPoster) out.videoPoster = cover.url;
                if (ph.duration && !out.videoDuration) out.videoDuration = ph.duration / 1000;
                // 直链优先级: mainMvUrls[0] > photoUrl > h265 manifest
                if (!out.videoSrc && Array.isArray(ph.mainMvUrls) && ph.mainMvUrls.length) {
                    out.videoSrc = ph.mainMvUrls[0].url || '';
                }
                if (!out.videoSrc && ph.photoUrl) out.videoSrc = ph.photoUrl;
                if (!out.videoSrc && ph.manifest?.adaptationSet?.[0]?.representation?.[0]?.url) {
                    out.videoSrc = ph.manifest.adaptationSet[0].representation[0].url;
                }
                if (ph.photoId) out.photoId = String(ph.photoId);
                if (ph.photoType) out.photoType = ph.photoType;
                // 付费/私密/已删 —— 服务端故意不下发视频地址, 给用户准确原因
                if (ph.photoType === 'PAY_COURSE_VIDEO') {
                    out.blockedReason = '该视频为付费课程, 快手不向 web 分享页下发视频地址, 无法下载';
                } else if (ph.photoType === 'PRIVATE_VIDEO' || ph.photoType === 'FRIEND_ONLY_VIDEO') {
                    out.blockedReason = '该视频为私密/好友可见, 无法解析';
                } else if (ph.photoStatus && ph.photoStatus !== 0 && ph.photoStatus !== 1) {
                    out.blockedReason = '该视频已被作者删除或违规下架';
                }
                break;  // 第一个 photo 节点就是目标
            }
        }
    } catch (e) {}
    // Apollo state 兜底(老版本详情页可能还有)
    try {
        const apollo = window.__APOLLO_STATE__;
        if (apollo && apollo.defaultClient) {
            for (const k of Object.keys(apollo.defaultClient)) {
                const n = apollo.defaultClient[k];
                if (!n || typeof n !== 'object') continue;
                if (k.startsWith('VisionVideoDetailPhoto:') && !out.videoSrc) {
                    if (n.photoUrl) out.videoSrc = n.photoUrl;
                    if (n.coverUrl && !out.videoPoster) out.videoPoster = n.coverUrl;
                    if (n.caption && !out.title) out.title = n.caption;
                    if (n.duration && !out.videoDuration) out.videoDuration = n.duration;
                }
                if (k.startsWith('VisionVideoDetailAuthor:') && n.name && !out.author) {
                    out.author = n.name;
                }
            }
        }
    } catch (e) {}
    return out;
}
'''


def _format_result(raw: dict, token: str, vid: str, backup: list) -> dict:
    title = str(raw.get('title') or raw.get('desc') or '').strip()[:120]
    return {
        'ok': True,
        'id': vid or str(raw.get('photoId') or ''),
        'kind': 'video',
        'title': title or '快手视频',
        'author': str(raw.get('author') or '').strip()[:60],
        'duration_ms': int(float(raw.get('videoDuration') or 0) * 1000),
        'cover': raw.get('videoPoster') or raw.get('ogImage') or '',
        'url': raw.get('videoSrc') or '',
        'backup': backup[:5],
        'token': token,
    }


def parse_many(candidates: list, log=print, timeout_sec: int = 45) -> list:
    """批量解析候选链接(单个 Chromium 会话逐条 goto, 失败逐条隔离)。

    返回与候选同序的结果列表: {ok,id,kind,title,author,duration_ms,cover,url,backup,token}
    或 {ok:False, token, error}。调用方负责并发闸(同一时刻只允许一个解析会话)。
    """
    from playwright.sync_api import sync_playwright

    # chromium 在 engine 子包(与豆包引擎同款内置浏览器, 见 engine/chromium.py)
    from .engine import chromium as chromium_mod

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
    log('快手解析启动 Chromium(%s), 候选 %d 条'
        % ('内置' if exe else '默认路径', len(candidates)))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch_kw)
        try:
            # 关键: 移动 UA + 手机分辨率, 桌面身份只拿 SPA 空壳(test10 实测)
            ctx = browser.new_context(
                user_agent=MOBILE_UA,
                viewport={'width': 390, 'height': 844},
                is_mobile=True, has_touch=True, device_scale_factor=3,
                locale='zh-CN', timezone_id='Asia/Shanghai')
            ctx.add_init_script(
                'Object.defineProperty(navigator, "webdriver", {get: () => undefined});')
            page = ctx.new_page()

            # 网络拦截兜底: 每条候选重置, 捕 mp4/m3u8 直链 + JSON 里的 photoUrl
            captured = []

            def _on_response(resp):
                try:
                    u = resp.url
                    ct = (resp.headers.get('content-type') or '').lower()
                    if (ct.startswith('video/') or u.endswith(('.mp4', '.m3u8', '.flv'))
                            or '.mp4' in u or '.m3u8' in u):
                        captured.append(u)
                except Exception:  # noqa: BLE001 拦截失败绝不影响主流程
                    pass

            page.on('response', _on_response)

            seen_ids = set()   # 解析阶段按作品 ID 去重(短链+完整链同作品只跑一次)
            for i, cand in enumerate(candidates):
                token = str(cand.get('token') or cand.get('value') or '')
                captured.clear()
                try:
                    url = str(cand.get('value') or '')
                    # 完整页链接自带作品 ID, 进浏览器前就能判重(短链跳转后判)
                    vid0 = extract_id(url)
                    if vid0 and vid0 in seen_ids:
                        results[i] = {'ok': False, 'token': token, 'dup': True,
                                      'error': '与前面候选重复, 已跳过'}
                        continue
                    page.goto(url, wait_until='domcontentloaded',
                              timeout=timeout_sec * 1000)
                    # 等 hydration: video 元素或全局状态出现(超时继续, 兜底再抓)
                    try:
                        page.wait_for_function(
                            '() => !!(document.querySelector("video")'
                            ' || window.INIT_STATE || window.__APOLLO_STATE__)',
                            timeout=min(15000, timeout_sec * 1000))
                    except Exception:  # noqa: BLE001
                        pass

                    raw = page.evaluate(_EXTRACT_JS)
                    if not isinstance(raw, dict):
                        raw = {}
                    video_url = str(raw.get('videoSrc') or '') or str(raw.get('ogVideo') or '')
                    backup = []
                    if not video_url and captured:
                        # 优先 mp4 > m3u8(拦截到的直链按序兜底)
                        mp4 = [u for u in captured if '.mp4' in u]
                        m3u = [u for u in captured if '.m3u8' in u]
                        rest = [u for u in captured if u not in mp4 and u not in m3u]
                        pool = mp4 + m3u + rest
                        if pool:
                            video_url = pool[0]
                            backup = pool[1:5]

                    if video_url:
                        vid = extract_id(page.url) or vid0
                        if vid and vid in seen_ids:
                            results[i] = {'ok': False, 'token': token, 'dup': True,
                                          'error': '与前面候选重复, 已跳过'}
                            continue
                        if vid:
                            seen_ids.add(vid)
                        results[i] = _format_result(raw, token, vid, backup)
                        log('候选[%d] 解析成功《%s》时长=%.1fs'
                            % (i + 1, results[i]['title'][:40],
                               (results[i]['duration_ms'] or 0) / 1000.0))
                        continue

                    blocked = str(raw.get('blockedReason') or '')
                    if blocked:
                        results[i] = {'ok': False, 'token': token, 'error': blocked}
                    elif raw.get('photoType') and raw.get('photoType') not in ('VIDEO', 'IMAGE', ''):
                        results[i] = {'ok': False, 'token': token,
                                      'error': '该快手作品类型为 %s(非普通视频), 无法解析视频地址'
                                               % raw.get('photoType')}
                    elif captured:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '捕获到 %d 个视频候选但均不可用(可能需要登录/地区限制/CDN 鉴权)'
                                               % len(captured)}
                    else:
                        results[i] = {'ok': False, 'token': token,
                                      'error': '页面渲染后未捕获到视频地址(可能要求登录/链接已失效)'}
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

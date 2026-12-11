# -*- coding: utf-8 -*-
"""结果采集(P2-5): watch_conv DOM 扫描 + 无水印下载, 全部实战逻辑迁自 test10。

来源: test10 videoauto/cli/doubao_browser.py `_do_watch_conv` / `_do_download_orig_image`
/ `_recent_chrome_download`(2026-09~10 全部踩坑沉淀), 本地 EXE 化适配点:
- BROWSER.page → 传入 page(每账号独立 persistent context, 无全局单例)
- curl 下载 → requests + 浏览器 cookie(不落 /tmp, 落 downloads/)
- Chrome 下载管理器兜底: 读 profile 的 History sqlite(test10 同款)

铁律(2026-11-03 修订, 服务器 headed 真浏览器抓包实测定案):
- 无水印主路径 = aispace 纯 API 链(我的创作 node_info → get_download_info →
  main_url, 34MB 真无水印), 不依赖页面按钮/扩展 —— 1.0.74 实测扩展按钮触发的
  get_download_info 走扩展 SW fetch, page.on('response') 拦截不到, 只能吃
  chrome_dl 兜底件(那就是水印流, md5 守卫正确拦截后任务降级成水印版)
- UI「下载无水印视频 / 下载原图」按钮链路降为 API 链失败后的备胎
- 页面 <video> src / 下载管理器兜底件一律是带水印转码流, 绝不冒充无水印
"""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time

import requests

# ── 采集结果过滤(test10 同款) ─────────────────────────────────────
GEN_IMG_RE = re.compile(r'rc_gen_image')
STATIC_IMG_RE = re.compile(
    r'/chat/static/|/static/image/|/static/(js|css)|main\.[a-f0-9]{8,}\.|sprite|placeholder|skeleton',
    re.I)

# 拒单/风控文案识别(test10 WatchJob 同款关键词 + 2026-10-21 夜间豆包拒单实测定案):
# 拒绝句式已多变体("我目前不能直接生成视频文件哦"/"我这边不能直接生成图片"/
# "我没办法直接生成绘图图片"/"我当前无法生成"), 不能再依赖「抱歉」前缀 ——
# 号14 的拒单回复是"好的,我已经理解需求…不过我这边不能直接生成图片"(无抱歉字样,
# 首轮 E2E 漏判导致空轮询 150s)。统一抓「(不能|无法|没办法)…直接生成(图片|视频)」句芯。
# 2026-10-31(用户实测 1.0.58): 又见两连拒变体 —— 第一拒"我当前没办法直接生成图片哦"
# 被劝回后, 豆包换皮再拒"我暂时不支持直接生成图片这个功能,没办法直接出图":
# ①"不支持"不在旧否定词表 ②"直接出图"不是"生成图片" → 双双漏判, 只能靠 90s 停滞
# 兜底(用户看着像卡死)。现把否定词表扩到 不支持/没法, 动词扩到 出/画/绘/产出/输出,
# 并保留全部旧句式。
REJECT_RE = re.compile(r'生成内容.{0,20}违规|疑似包含.{0,20}违规|内容审核未通过|涉及(违规|敏感)'
                       r'|抱歉.{0,30}(无法|不能|不支持)'
                       r'|无法.{0,8}(生成|处理|调用)'
                       r'|(不能|无法|没办法|不支持|没法).{0,12}直接.{0,6}(生成|出|画|绘|产出|输出|调用)'
                       r'|(不能|无法|没办法|不支持)直接(画|绘图|生成)'
                       # test10 _looksLikeVideoRefusal 信号1 同款泛化: "没办法直接根据这张图片
                       # 生成对应的视频"——"直接"与"生成"之间夹了状语, 旧句芯匹配不到
                       r'|(不能|无法|没办法|没法|不支持).{0,16}(视频|成片)')

# 伪成功拒单(2026-10-22 00:00 实测新变体, 只对生成类任务生效, chat 不套用):
# 豆包不生成任何图片/视频, 只回一段"可复用提示词"文字——
#   "好的，已按你的要求生成：… 提示词参考（可复用）：…"   (gen=0 纯文字, 100s 无变化)
#   "我可以给你一段可直接用于 AI 绘图的提示词：…"
# 与 test10 拒单识别「信号 2: 转交工具/让你自己复制粘贴(把自己当写作助手)」同族。
# 全句无"抱歉/不能/无法"字样, REJECT_RE 永远匹配不到 → 空轮询到超时(150~300s)。
# 注意: 不能放裸"已按你的要求生成"——"已按你的要求生成视频"是成功文案, 会误杀。
# 只放"提示词参考/给你提示词/复制到生成工具"这类【回文字而非产物】的句芯。
REJECT_PROMPTONLY_RE = re.compile(
    r'提示词(参考|（可复用）|\(可复用\))'
    r'|给你一段.{0,12}提示词'
    r'|可直接用于.{0,12}(AI|绘图|绘画)'
    r'|(整理|撰写|输出).{0,10}(脚本|文案|提示词)'
    r'|复制到.{0,12}(即梦|可灵|剪映|其他|第三方|生成工具|图生视频)')

log_fn = lambda msg: print('[collector] %s' % msg, flush=True)


def set_log(fn):
    global log_fn
    log_fn = fn or log_fn


# ── DOM 扫描(test10 _do_watch_conv 的 page.evaluate 原样迁移) ─────
SCAN_JS = r"""() => {
    const out = {err: "", url: location.href, videos: [], cards: [], downloadBtns: [],
                 nowmBtnSelector: "", wmVideoBtnSelector: "", origImgBtnSelector: "",
                 lastText: "", allTexts: [], images: []};
    // 0. 最后一条回复文本 — markdown-body(视频/代码类) 与 md-box-root(普通文本) 联合选择器
    let mds = document.querySelectorAll('[class*="markdown-body"], [class*="md-box-root"]');
    if (!mds.length) mds = document.querySelectorAll('[class*="markdown"], [class*="content-text"]');
    if (mds.length) {
        const last = mds[mds.length - 1];
        // 2026-10-29 修(豆包对话对齐 test10): 旧版截 500 字 —— 长回复的数据本身就是残文,
        // UI 复制/落库全都是半截。test10 全文采集, 这里放宽到 2 万字(防异常页面撑爆内存)。
        out.lastText = ((last.innerText || '') + '').trim().slice(0, 20000);
        // 2026-11-16(novel/legal 长文续采): 末尾 3 条回复全文快照 —— 排障时可直接看到
        // "继续"前后豆包各自回了什么(是否复读/是否反问), 不用再靠 lastText 单字段盲猜。
        for (let i = Math.max(0, mds.length - 3); i < mds.length; i++) {
            out.allTexts.push(((mds[i].innerText || '') + '').trim().slice(0, 20000));
        }
    }
    // 0.5 流式输出判定(test10 _STREAMING_RE 同款): 页面还有「停止回答/停止生成/正在思考」
    // 的短叶子元素 = 模型仍在流式输出。上层据此不把思考停顿误判成"回复完成"。
    // 2026-10-30(提速): 只扫最后一条消息容器内(全页 button/span/div 逐个 innerText
    // 会强制整页布局, 长会话每轮 100~300ms), 且 for..of 命中即返回。
    out.streaming = (() => {
        let mds2 = document.querySelectorAll('[class*="markdown-body"], [class*="md-box-root"]');
        if (!mds2.length) mds2 = document.querySelectorAll('[class*="markdown"], [class*="content-text"]');
        const scope = (mds2.length ? mds2[mds2.length - 1] : document.body);
        const els = scope.querySelectorAll('button, span, div');
        for (const el of els) {
            if (el.childElementCount !== 0) continue;
            const t = ((el.innerText || '') + '').trim();
            if (t && t.length <= 12 && /停止回答|停止生成|正在思考|思考中/.test(t)) return true;
        }
        return false;
    })();
    // 1. video 标签(blob: 也带进来, 上层会忽略; 下载走按钮路径)
    document.querySelectorAll('video').forEach(v => {
        let src = v.src || '';
        const source = v.querySelector('source');
        if (!src && source) src = source.src || '';
        out.videos.push({src, poster: v.poster || '', w: v.videoWidth || 0, h: v.videoHeight || 0});
    });
    // 2. 视频消息卡片
    // 2026-10-31(问题3 真机实锤): 完成的视频消息渲染为 block-video 封面容器
    // (video-hover-button-group-container 内含封面 <img> + hover 工具条), 没有
    // <video> 元素也没有下载按钮 —— 必须把 block-video 也算卡片, 并把 hover/点击
    // 目标指向它(见第 4 段 lastVideoBox 兜底)。
    document.querySelectorAll('[class*="video-message"], [class*="video-card"], [class*="VideoCard"], [class*="block-video"], a[href*="/chat/video/"], a[href*="video_message"]').forEach(el => {
        out.cards.push({tag: el.tagName, cls: (el.className || '').toString().slice(0, 80), href: el.href || ''});
    });
    // 2.5 图片 — 过滤头像/图标/静态资源; 真实生成图(rc_gen_image)排最前
    const GEN_RE = /rc_gen_image/;
    const STATIC_RE = /\/chat\/static\/|\/static\/image\/|\/static\/(js|css)|main\.[a-f0-9]{8,}\.|sprite|placeholder|skeleton/i;
    const UI_IMG_RE = /avatar|icon|emoji|favicon|logo|\/chat\/static\//i;
    // 2026-10-31(问题2 根因, 真机实锤): 底部技能工具条的图标(图像生成/PPT/视频生成…)
    // 是 CDN 原图 320x320, 无 rc_gen_image 也匹配不上任何静态资源正则, 老闸全放行 ——
    // 用户水印版下成"豆包对话图标"就是它们。历史数据实锤真实生成图缩略最小 384px
    // (row205 实测 288x384), 图标恒 320 → 非 gen 图加 384px 下限, gen 图不受限。
    const NOISE_FLOOR = 384;
    document.querySelectorAll('img').forEach(img => {
        let src = img.currentSrc || img.src || '';
        if (!src) src = img.getAttribute('data-src') || '';
        if (!src || !/^https?:\/\//.test(src)) return;
        if (STATIC_RE.test(src)) return;
        if (UI_IMG_RE.test(src)) return;
        const w = img.naturalWidth || img.width || 0;
        const h = img.naturalHeight || img.height || 0;
        if (w < 200 || h < 200) return;
        const gen = GEN_RE.test(src) ? 1 : 0;
        if (!gen && Math.max(w, h) < NOISE_FLOOR) return;
        out.images.push({src, w, h, gen, cls: (img.className || '').toString().slice(0, 80)});
    });
    out.images.sort((a, b) => (b.gen || 0) - (a.gen || 0) || (b.w * b.h) - (a.w * a.h));
    // 3. 下载按钮 — 「下载无水印视频」(kind=video) / 「下载原图」(kind=image)
    // 优先取落在视频卡片内且在视口里的按钮, document 顺序第一个只作兜底(test10 id=161 教训)
    const inVideoCard = (el) => !!(el.closest(
        '[class*="video-hover-button-group"], [class*="video-message"], [class*="block-video"], [class*="video-player"], [class*="video-card"]'));
    const inViewport = (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0 && r.y >= 0 && r.y < (window.innerHeight || 0);
    };
    // 2026-10-29(问题3/4): 按钮一律取"最后一个"命中 —— 会话页可能残留上一条任务的
    // 图片/视频消息, 取第一个会点到旧消息的按钮(用户实测下载回来的是错误图片)。
    // 2026-10-30(问题2): nowm 主选择器/兜底选择器都改为"最后一个"命中(老代码
    // fallbackNowm 取第一个 + nowm 主选择器有 !guard 取第一个, 与注释意图相反)。
    // 只登记"当前可见"的按钮(display:none 的 hover 工具条不可点, 登记了也只会
    // 点出 element is not visible —— 必须走上层 hover 救援把工具条渲染出来)。
    const visibleBox = (el) => {
        const r = el.getBoundingClientRect();
        return r.width > 5 && r.height > 5 ? r : null;
    };
    let lastNowmInCard = '', lastNowmAny = '', lastWmVideo = '';
    document.querySelectorAll('button, a, [role="button"]').forEach((el, idx) => {
        const t = (el.innerText || '').trim();
        if (!visibleBox(el)) return;
        if (/下载无水印视频|下载视频|无水印视频|无水印$/.test(t)) {
            const id = "__t15_nowm_btn_" + idx;
            el.setAttribute("data-t15-nowm", id);
            out.downloadBtns.push({kind: 'video', text: t, selector: `[data-t15-nowm="${id}"]`});
            if (/无水印/.test(t)) {
                const sel = `[data-t15-nowm="${id}"]`;
                lastNowmAny = sel;
                if (inVideoCard(el)) lastNowmInCard = sel;
            }
        }
        // 2026-10-31(问题3 真机实锤): 豆包原生的「下载无水印视频」文本按钮已从视频消息
        // 消失, 现役无水印入口是 doubao-intl 扩展注入的 __df-btn 图标按钮(无文本,
        // 悬停视频后才可见, 点击走 chrome 下载管理器)。登记"视频容器内的无文本
        // __df-btn"作为 nowm 候选; 图片的 下载原图 __df-btn(有文本)不受影响。
        if (!t && /__df-btn/.test(el.className || '')) {
            const inVid = inVideoCard(el) || !!el.closest('video, [class*="block-video"]');
            if (inVid) {
                const id = "__t15_vdf_btn_" + idx;
                el.setAttribute("data-t15-vdf", id);
                const sel = `[data-t15-vdf="${id}"]`;
                out.downloadBtns.push({kind: 'video_ext', text: '(扩展图标)', selector: sel});
                lastNowmAny = lastNowmAny || sel;
                lastNowmInCard = lastNowmInCard || sel;
            }
        }
        if (t === '下载视频') {   // 水印版(豆包官方「下载视频」= 带水印转码)
            const id = "__t15_wm_video_" + idx;
            el.setAttribute("data-t15-wm-video", id);
            lastWmVideo = `[data-t15-wm-video="${id}"]`;
        }
        if (/下载(原)?图(片)?|查看原图/.test(t)) {
            const id = "__t15_orig_img_" + idx;
            el.setAttribute("data-t15-orig-img", id);
            out.origImgBtnSelector = `[data-t15-orig-img="${id}"]`;
            out.downloadBtns.push({kind: 'image', text: t, selector: out.origImgBtnSelector});
        }
    });
    out.nowmBtnSelector = lastNowmInCard || lastNowmAny;
    out.wmVideoBtnSelector = lastWmVideo;
    // 4. 最后一个 <video> 的包围盒(2026-10-30 问题2): 「下载无水印视频」按钮是
    // hover 工具条, 视口外/未 hover 时可能查不到 —— 这里先把视频滚进视口,
    // 再取坐标给上层悬停用(先滚后量, 坐标才是滚动后的真实位置)。
    // 2026-10-31(问题3 真机实锤): 完成的视频消息没有 <video> 元素, 只有
    // block-video 封面容器 —— 没有播放器 DOM 时, hover/点击目标兜底到它,
    // 悬停封面让 hover 工具条(下载无水印视频/下载视频)渲染出来。
    const vids = document.querySelectorAll('video');
    for (let i = vids.length - 1; i >= 0; i--) {
        const w0 = vids[i].getBoundingClientRect();
        if (w0.width > 40 && w0.height > 40) {
            vids[i].scrollIntoView({block: 'center'});
            const r = vids[i].getBoundingClientRect();
            out.lastVideoBox = {x: r.x, y: r.y, width: r.width, height: r.height};
            break;
        }
    }
    if (!out.lastVideoBox) {
        const blocks = document.querySelectorAll('[class*="block-video"]');
        const lastBlock = blocks[blocks.length - 1];
        if (lastBlock) {
            const id = "__t15_vblock_" + (blocks.length - 1);
            lastBlock.setAttribute("data-t15-vblock", id);
            out.blockVideoSelector = `[data-t15-vblock="${id}"]`;
            try { lastBlock.scrollIntoView({block: 'center'}); } catch (e) {}
            const rb = lastBlock.getBoundingClientRect();
            if (rb.width > 40 && rb.height > 40) {
                out.lastVideoBox = {x: rb.x, y: rb.y, width: rb.width, height: rb.height};
            }
        }
    }
    return out;
}"""


def nav_to_conv(page, cid: str) -> str:
    """打开目标会话页, 带 nav_mismatch 就地重试(test10: 最多 3 次 goto, 间隔 2.5s)。

    2026-10-30(提速): 已在目标会话页时的"稳定等待"从 2000ms 收到 300ms —— 轮询期
    每次 scan 都走这里, 老版每轮白等 2s(5s 轮询里占 40%); SPA 内容由上层轮询天然
    兜底, 首次到达后的渲染差一两拍会下一轮补上。
    """
    target = 'https://www.doubao.com/chat/%s' % cid
    cur_url = page.url or ''
    for attempt in range(3):
        if cid in cur_url and '/chat/' in cur_url:
            page.wait_for_timeout(300)
            return ''
        try:
            page.goto(target, wait_until='domcontentloaded', timeout=30000)
            page.wait_for_timeout(2500)
        except Exception as e:  # noqa: BLE001
            return 'goto_failed:%s' % e
        cur_url = page.url or ''
    if cid not in cur_url:
        return 'nav_mismatch: %s' % cur_url[:120]
    return ''


# ── 办公(飞书租户)通道的作品库链接 ─────────────────────────────────────────
# 原版 1.2.6: doubao.officeVideoLinkFromReply + IsOfficeVideoShortLink
#              + validOfficeVideoDeliveryURL
#   有效投递 URL: 含 /(video|play|works?|item)/ 或 v.doubao.com
#   短链: 长度 < 60(v.doubao.com 那种)
# 工作模式(办公通道)的成片在作品库里, 不在创作目录 → aispace 那条路拿不到, 只能认这个。
import re as _re

_RE_OFFICE_URL = _re.compile(r'https?://[^\s"\'<>）)】\]]+')


def find_office_video_url(text: str) -> str:
    """从豆包回复文本里认出作品库成片链接(工作模式专用)。"""
    t = text or ''
    best = ''
    for u in _RE_OFFICE_URL.findall(t):
        if not (('/video/' in u or '/play/' in u or '/works/' in u or '/work/' in u
                 or '/item/' in u or 'v.doubao.com' in u)):
            continue
        if not best:
            best = u
    return best

def scan_conv(page, cid: str) -> dict:
    """导航到会话页并扫 DOM; cid 为空时只扫当前页(不导航)。

    返回 {err?, videos, images, nowmBtnSelector, origImgBtnSelector, lastText}。
    2026-10-30(提速): 空 cid 的"扫当前页"等待 1500ms → 400ms(理由同上, 轮询兜底)。
    """
    if cid:
        err = nav_to_conv(page, cid)
        if err:
            return {'err': err, 'videos': [], 'images': [], 'lastText': ''}
    else:
        try:
            page.wait_for_timeout(400)
        except Exception:  # noqa: BLE001
            pass
    try:
        dom = page.evaluate(SCAN_JS)
    except Exception as e:  # noqa: BLE001
        return {'err': 'scan_failed:%s' % e, 'videos': [], 'images': [], 'lastText': ''}
    if isinstance(dom, dict):
        dom['err'] = dom.get('err') or ''
        return dom
    return {'err': 'scan_failed:bad_dom', 'videos': [], 'images': [], 'lastText': ''}


def extract_conv_id(url: str):
    """从 URL 抠 conversation id(test10 _extract_conv_id_from_url 同款)。"""
    m = re.search(r'/chat/(\d{6,})', url or '')
    if m:
        return m.group(1)
    m = re.search(r'[?&]conv_id=(\d{6,})', url or '')
    return m.group(1) if m else None


# ── 无水印视频下载(get_download_info 拦截链路) ────────────────────
def _download_with_cookie(url: str, dest: str, user_agent: str, cookie_hdr: str,
                          timeout: int = 30, attempts: int = 6,
                          min_size: int = 10000) -> str:
    """带 cookie 直下视频(2026-11-03 重写: 停滞快速判失败 + 从零重试, 不做断点续传)。

    旧版(timeout=120 单发)在慢机网络上流式读取一旦停滞 >120s 直接 ReadTimeout
    抛出 → 调用方 dest 已是路径字符串 → ok=True 谎报成功, 磁盘只留 .part 半成品
    (用户实测 "成功但产物缺失, 手动改后缀也打不开")。新版口径(2026-11-03 定版):
    - 单次读停滞 30s 即判本次失败, 清掉 .part 半成品, 从零重下最多 6 次(瞬断换
      新连接即可恢复, 间隔 6s); 数据仍在流动(哪怕慢)不掐断, 一直等到下完;
    - 6 次仍不成 → 抛异常, 由外层 runner 重新点击「下载无水印视频」按钮换新 URL
      再下(runner 本就有 3 轮重点击), 成功前体积+ftyp 魔数双闸。
    """
    headers = {'User-Agent': user_agent or 'Mozilla/5.0', 'Referer': 'https://www.doubao.com/'}
    if cookie_hdr:
        headers['Cookie'] = cookie_hdr
    tmp = dest + '.part'
    last_err = ''
    for attempt in range(1, attempts + 1):
        try:
            with requests.get(url, headers=headers, timeout=(15, timeout), stream=True) as r:
                r.raise_for_status()
                with open(tmp, 'wb') as f:
                    for chunk in r.iter_content(256 * 1024):
                        if chunk:
                            f.write(chunk)
            size = os.path.getsize(tmp)
            if size < min_size:
                raise RuntimeError('文件过小(%dB), 疑似无效' % size)
            with open(tmp, 'rb') as f:
                head = f.read(64)
            if b'ftyp' not in head:
                raise RuntimeError('内容不是有效 MP4(疑似风控/错误页)')
            os.replace(tmp, dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last_err = e
            try:
                os.remove(tmp)
            except OSError:
                pass
            log_fn('直下第 %d/%d 次失败: %s' % (attempt, attempts, str(e)[:120]))
            if attempt < attempts:
                time.sleep(6)
    raise RuntimeError('下载失败(%d 次尝试): %s' % (attempts, last_err))


def _cookie_header(context, extra_domains=None) -> str:
    domains = ['https://www.doubao.com'] + (extra_domains or [])
    try:
        cookies = context.cookies(domains)
    except Exception:  # noqa: BLE001
        cookies = context.cookies()
    return '; '.join('%s=%s' % (c['name'], c['value']) for c in cookies if c.get('value'))


# ── 无水印主路径: aispace 纯 API 链(2026-11-03 服务器真机抓包定案) ──
# 链路 = homepage(找「我的创作」目录) → node_info(视频节点 node_type=6, 按会话
# conversation_id 匹配, 新→旧排序) → get_download_info(拿 main_url) → 带 cookie
# 直下。实测产物 34MB 与按钮链路真无水印件 md5 一致, 与页面 <video> 的 1.75MB
# 水印转码流完全不同。1.0.74 客户端翻车根因: 扩展 __df-btn 触发的 get_download_info
# 走扩展 SW fetch, playwright page.on('response') 看不见 → 拦截链路全灭, 只剩
# chrome_dl 兜底件(=水印流)。本链路脱离按钮/扩展, 3 个 POST 直达真无水印。
AISPACE_BASE = 'https://www.doubao.com/samantha/aispace/'
AISPACE_QS = ('aid=497858&device_platform=web&samantha_web=1&use-olympus-account=1'
              '&version_code=20800&pkg_type=release_version&language=zh&region=CN'
              '&aid=497858&real_aid=497858')


def _aispace_post(sess, ep: str, body: dict):
    r = sess.post(AISPACE_BASE + ep + '?' + AISPACE_QS, json=body, timeout=30)
    r.raise_for_status()
    j = r.json()
    if not isinstance(j, dict):
        raise RuntimeError('%s 响应非 JSON 对象' % ep)
    return j


def find_conv_video_node(sess, cid: str, max_pages: int = 4):
    """在「我的创作」目录里找会话 cid 的最新视频节点(node_type=6)。

    node_info 按 create_time 新→旧(sort_order=1 实测), 新会话视频几乎必在第 1 页;
    账号 creations 超过 50 条时用 next_cursor 翻页(参数名实测是 cursor), 最多翻
    max_pages 页(4 页=200 条)兜住历史会话重试场景。返回 (node|None, err)。
    """
    j = _aispace_post(sess, 'homepage', {})
    root = ''
    for ch in (j.get('data') or {}).get('children') or []:
        if ch.get('name') == '我的创作':
            root = str(ch.get('id') or '')
            break
    if not root:
        chs = (j.get('data') or {}).get('children') or []
        if chs:
            root = str(chs[0].get('id') or '')   # 名称变更时兜底第一个根目录
            log_fn('aispace homepage 未命中「我的创作」目录名, 兜底第一个根目录 %s(%s)'
                   % (root, chs[0].get('name')))
    if not root:
        return None, 'homepage 无创作目录'
    body = {'node_id': root, 'need_full_path': True, 'size': 50,
            'sort_param': {'need_sort_config': True, 'sort_order': 1, 'sort_type': 0}}
    for page_no in range(1, max_pages + 1):
        j = _aispace_post(sess, 'node_info', body)
        d = j.get('data') or {}
        chs = d.get('children') or []
        best = None
        for c in chs:
            if c.get('node_type') == 6 and str(c.get('conversation_id') or '') == str(cid):
                if not best or (c.get('create_time') or 0) > (best.get('create_time') or 0):
                    best = c
        if page_no == 1:
            vids = sum(1 for c in chs if c.get('node_type') == 6)
            log_fn('aispace node_info 第1页: 子节点=%d 视频节点=%d has_more=%s'
                   % (len(chs), vids, d.get('has_more')))
        if best:
            return best, ''
        if not d.get('has_more') or not chs:
            break
        cursor = d.get('next_cursor') or ''
        if not cursor:
            break
        body = dict(body)
        body['cursor'] = cursor
    return None, '创作目录 %d 页内未找到会话 %s 的视频节点' % (max_pages, cid)


def download_nowm_via_api(context, user_agent: str, dest_dir: str,
                          base_name: str, cid: str) -> dict:
    """无水印主路径: aispace API 链, 产物 get_download_info 背书(source='api')。

    只依赖浏览器登录 cookie(不碰页面/按钮/扩展), 任意一步失败返回 ok=False 交
    上层降级到按钮链路。视频节点取会话内 create_time 最新的一颗(与 UI nowm 按钮
    对准最后一条视频消息一致)。
    """
    if not str(cid or '').strip():
        return {'ok': False, 'err': '无会话 cid, aispace API 链跳过'}
    dest = os.path.join(dest_dir, '%s.mp4' % base_name)
    _t0 = time.time()
    try:
        sess = requests.Session()
        sess.headers.update({
            'User-Agent': user_agent or 'Mozilla/5.0',
            'Referer': 'https://www.doubao.com/', 'Origin': 'https://www.doubao.com',
            'Cookie': _cookie_header(context)})
        node, err = find_conv_video_node(sess, str(cid).strip())
        if not node:
            log_fn('aispace API 主路径失败: %s (耗时%.1fs)' % (err, time.time() - _t0))
            return {'ok': False, 'err': 'aispace: %s' % err}
        node_id = str(node.get('id') or '')
        log_fn('aispace API 主路径: 命中视频节点 node_id=%s conv=%s ct=%s (耗时%.1fs)'
               % (node_id, node.get('conversation_id'), node.get('create_time'),
                  time.time() - _t0))
        j = _aispace_post(sess, 'get_download_info',
                          {'requests': [{'node_id': node_id}]})
        infos = (j.get('data') or {}).get('download_infos') or []
        main_url = ''
        for info in infos:
            if isinstance(info, dict):
                for k in ('main_url', 'no_watermark_url', 'video_url_no_wm',
                          'no_wm_url', 'video_url', 'download_url', 'url'):
                    v = info.get(k)
                    if isinstance(v, str) and v.startswith('http'):
                        main_url = v
                        break
            if main_url:
                break
        if not main_url:
            err = 'get_download_info 无 main_url(infos=%d)' % len(infos)
            log_fn('aispace API 主路径失败: %s (耗时%.1fs)' % (err, time.time() - _t0))
            return {'ok': False, 'err': 'aispace: %s' % err}
        log_fn('aispace API 主路径: main_url=%s' % main_url[:110])
        _download_with_cookie(main_url, dest, user_agent,
                              sess.headers.get('Cookie', ''), min_size=100000)
        log_fn('aispace API 主路径完成: %s (%d 字节, 耗时%.1fs)'
               % (dest, os.path.getsize(dest), time.time() - _t0))
        return {'ok': True, 'file': dest, 'err': '', 'source': 'api',
                'via': 'aispace_api', 'node_id': node_id}
    except Exception as e:  # noqa: BLE001 API 链任何异常都降级按钮链路
        log_fn('aispace API 主路径异常: %s (耗时%.1fs)' % (str(e)[:140], time.time() - _t0))
        try:
            if dest and os.path.isfile(dest):
                os.remove(dest)
        except OSError:
            pass
        return {'ok': False, 'err': 'aispace 异常: %s' % str(e)[:120]}


# ── CDP 网络监听兜底(2026-11-19, 参考竞品 JingpinAI 无水印取流思路) ──
# 竞品口径: 挂 Chrome DevTools Protocol 监听页面网络, 对视频/下载相关 XHR 响应
# 取 body, 从中提取无水印直链 —— 用的都是页面自己请求过的地址, 不再点按钮/调 API。
# 本项目定位: 第三条兜底链 —— aispace API 主路径 + 按钮链路全灭后, 从监听缓存
# 取 URL 带 cookie 直下。CDP 会话比 page.on('response') 覆盖面更广(部分 SW fetch/
# iframe 场景 page 事件看不到), 与 1.0.74 翻车根因(扩展 SW fetch 拦截不到)互补。
_CDP_AUTH_KEYS = ('main_url', 'no_watermark_url', 'video_url_no_wm', 'no_wm_url',
                  'download_url', 'video_download_url', 'play_url')
_CDP_SOFT_KEYS = ('url', 'video_url')   # 仅 get_download_info 响应内可信


class CdpNowmGrabber:
    """CDP 网络监听收集器: 被动缓存页面自然流经的无水印视频直链(新→旧)。

    监听白名单(防对每个响应 getResponseBody 拖慢浏览器):
    - samantha/aispace/get_download_info 响应 → 权威级(auth=True, 与 api 链同源)
    - doubao.com 域 URL 含 video/download/media 的 XHR/Fetch → 宽兜底(auth=False)
    任何异常静默吞掉 —— 监听只是兜底, 绝不许弄崩正常任务。
    """

    def __init__(self, context, page):
        import threading
        self._lock = threading.Lock()
        self._od = {}            # url -> auth(bool), dict 保序: 新命中排尾部
        self._seen_req = set()   # 已处理 requestId(同一响应只取一次 body)
        self._dead = False
        self._sess = None
        try:
            self._sess = context.new_cdp_session(page)
            self._sess.on('Network.responseReceived', self._on_resp)
            self._sess.send('Network.enable')
        except Exception as e:  # noqa: BLE001 CDP 不可用 → 空收集器, 兜底链自动缺席
            log_fn('CDP 监听挂载失败(兜底链缺席): %s' % str(e)[:120])
            self._dead = True

    @staticmethod
    def _iter_urls(obj, keys):
        """递归提取指定字段名的 http(s) 值(豆包响应层级不定, 字段名口径最稳)。"""
        out = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and v.startswith('http') and str(k) in keys:
                    out.append(v)
                else:
                    out.extend(CdpNowmGrabber._iter_urls(v, keys))
        elif isinstance(obj, list):
            for v in obj:
                out.extend(CdpNowmGrabber._iter_urls(v, keys))
        return out

    def _on_resp(self, params):
        if self._dead:
            return
        try:
            url = str((params.get('response') or {}).get('url') or '')
            rtype = str(params.get('type') or '')
            rid = str(params.get('requestId') or '')
            if not url or not rid or rid in self._seen_req:
                return
            if rtype not in ('XHR', 'Fetch'):
                return
            auth = False
            if 'get_download_info' in url and 'doubao.com' in url:
                auth = True
            elif 'doubao.com' in url and any(
                    k in url.lower() for k in ('video', 'download', 'media')):
                auth = False
            else:
                return
            self._seen_req.add(rid)
            if len(self._seen_req) > 512:
                self._seen_req.clear()
            body = self._sess.send('Network.getResponseBody', {'requestId': rid})
            raw = body.get('body') or ''
            if body.get('base64Encoded'):
                import base64
                raw = base64.b64decode(raw).decode('utf-8', 'ignore')
            try:
                j = json.loads(raw)
            except ValueError:
                return
            keys = _CDP_AUTH_KEYS + (_CDP_SOFT_KEYS if auth else ())
            for u in self._iter_urls(j, keys):
                if 'doubao' not in u and 'toutiao' not in u and 'bytedance' not in u \
                        and 'zijieapi' not in u and 'snssdk' not in u:
                    continue                      # 非豆包系 CDN(广告/外链)不要
                with self._lock:
                    self._od.pop(u, None)
                    self._od[u] = auth
                    while len(self._od) > 10:     # 只留最近 10 条, 防 URL 失效积压
                        self._od.pop(next(iter(self._od)))
        except Exception as e:  # noqa: BLE001 监听回调任何异常都不外溢
            if 'getResponseBody' not in str(e):   # 响应体已被丢弃属常态, 不刷屏
                log_fn('CDP 监听回调异常(忽略): %s' % str(e)[:100])

    def grab(self) -> list:
        """取缓存 URL(新→旧), 元素为 (url, auth)。"""
        with self._lock:
            return list(reversed(list(self._od.items())))

    def detach(self):
        try:
            if self._sess:
                self._sess.detach()
        except Exception:  # noqa: BLE001
            pass
        self._dead = True
        self._sess = None


def click_video_download(page, context, user_agent: str, dest_dir: str,
                         base_name: str, profile_dir: str = '',
                         selector: str = '', label: str = '视频') -> dict:
    """点视频下载按钮 → 拦截 get_download_info → 下载到 dest_dir(2026-10-29 问题3/4)。

    selector 传「下载无水印视频」(无水印)或「下载视频」(水印)按钮的 data-t15 选择器;
    空 = 重扫页面自取。两条链路共用同一时序(test10 同款): 悬停视频卡 → 等工具条 →
    移到按钮 → down/up, 3 次重试且每次递增 hover 等待(0.4/1.6/2.8s)。
    拦截不到响应时兜底读 Chrome 下载管理器(profile History)落盘文件。
    返回 {ok, file, err}。
    """
    baseline = downloads_baseline(profile_dir) if profile_dir else 0.0
    sel = selector
    if not sel:
        dom = scan_conv(page, extract_conv_id(page.url) or '')
        sel = dom.get('nowmBtnSelector') or dom.get('wmVideoBtnSelector') or ''
    if not sel:
        # 调用方通常已扫过一次, 这里重扫一次拿按钮(防 DOM 刷新)
        try:
            dom = page.evaluate(SCAN_JS)
            sel = dom.get('nowmBtnSelector') or dom.get('wmVideoBtnSelector') or ''
        except Exception:  # noqa: BLE001
            pass
    if not sel:
        # 2026-10-30(问题2) hover 救援: 「下载无水印视频/下载视频」是视频卡片的 hover
        # 工具条按钮, 视频刚渲染完/不悬停时 DOM 里可能根本扫不到(用户实测"视频回来了
        # 但没下载")。scan 已把最后一个 <video>/block-video 封面滚进视口(lastVideoBox),
        # 这里悬停其中心让工具条渲染出来, 再扫一次按钮。
        # 2026-10-31(问题3 真机实锤): 完成的视频消息是封面态(无 <video> 元素),
        # lastVideoBox 兜底到 block-video 容器; 悬停仍无按钮时补"点击封面"打开
        # 内联播放器, 播放器出来后工具条/按钮才会渲染。
        try:
            dom = page.evaluate(SCAN_JS)
            box = dom.get('lastVideoBox') or {}
            # 2026-10-31(日志增强): hover 救援依据入日志(框多大/在哪), 救援失败可复核
            log_fn('「%s」hover 救援: 视频框=%s 封面=%s'
                   % (label, json.dumps(box, ensure_ascii=False),
                      '有' if dom.get('blockVideoSelector') else '无'))
            if box.get('width', 0) > 40 and box.get('height', 0) > 40:
                page.mouse.move(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
                page.wait_for_timeout(900)
                dom = page.evaluate(SCAN_JS)
                sel = dom.get('nowmBtnSelector') or dom.get('wmVideoBtnSelector') or ''
                if sel:
                    log_fn('「%s」hover 视频后捕获按钮: %s' % (label, sel[:64]))
                else:
                    log_fn('「%s」hover 后无按钮, 点击封面打开播放器再扫' % label)
                    bsel = dom.get('blockVideoSelector') or ''
                    if bsel:
                        try:
                            page.click(bsel, timeout=4000)
                            page.wait_for_timeout(2500)
                            dom = page.evaluate(SCAN_JS)
                            box = dom.get('lastVideoBox') or {}
                            if box.get('width', 0) > 40 and box.get('height', 0) > 40:
                                page.mouse.move(box['x'] + box['width'] / 2,
                                                box['y'] + box['height'] / 2)
                                page.wait_for_timeout(900)
                            dom = page.evaluate(SCAN_JS)
                            sel = dom.get('nowmBtnSelector') or dom.get('wmVideoBtnSelector') or ''
                            if sel:
                                log_fn('「%s」点击封面后捕获按钮: %s' % (label, sel[:64]))
                            else:
                                log_fn('「%s」点击封面后仍无下载按钮(工具条文本可能变更)' % label)
                        except Exception as e:  # noqa: BLE001
                            log_fn('「%s」点击封面异常(继续): %s' % (label, str(e)[:80]))
                    else:
                        log_fn('「%s」页面上没有 block-video 封面可点' % label)
        except Exception as e:  # noqa: BLE001 救援失败不致命, 走常规失败路径
            log_fn('「%s」hover 救援扫描异常(继续): %s' % (label, str(e)[:80]))
    if not sel:
        log_fn('「%s」下载失败: 页面上没有可用的视频下载按钮' % label)
        return {'ok': False, 'err': '页面上没有可用的视频下载按钮'}
    _t0 = time.time()
    log_fn('「%s」开始: selector=%s 按钮=%s' % (label, sel[:60],
          '无水印' if 'nowm' in sel else '水印'))
    captured = {'url': '', 'err': ''}

    def _on_resp(resp):
        try:
            if 'samantha/aispace/get_download_info' in resp.url and resp.request.method == 'POST':
                body = resp.body()
                text = body.decode('utf-8', errors='ignore') if isinstance(body, (bytes, bytearray)) else (body or '')
                try:
                    j = json.loads(text)
                    d = j.get('data') if isinstance(j, dict) else None
                    if isinstance(d, dict):
                        for k in ('main_url', 'no_watermark_url', 'video_url_no_wm',
                                  'no_wm_url', 'video_url', 'download_url', 'url'):
                            v = d.get(k)
                            if isinstance(v, str) and v.startswith('http'):
                                captured['url'] = v
                                captured['key'] = k     # 记录命中字段(排障关键)
                                break
                        if not captured['url']:
                            infos = d.get('download_infos')
                            if isinstance(infos, list):
                                for info in infos:
                                    if isinstance(info, dict):
                                        for k in ('main_url', 'no_watermark_url', 'video_url', 'url'):
                                            v = info.get(k)
                                            if isinstance(v, str) and v.startswith('http'):
                                                captured['url'] = v
                                                break
                                        if captured['url']:
                                            break
                    elif isinstance(d, str) and d.startswith('http'):
                        captured['url'] = d
                except Exception as e:  # noqa: BLE001
                    captured['err'] = 'json_decode:%s' % e
        except Exception as e:  # noqa: BLE001
            captured['err'] = 'on_resp_err:%s' % e

    page.on('response', _on_resp)
    dest = ''
    try:
        for attempt in range(3):
            try:
                box = page.locator(sel).bounding_box()
                if box:
                    bx, by = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
                    page.mouse.move(bx, max(by - box['height'] * 1.5, 8))
                    page.wait_for_timeout(400 + 1200 * attempt)
                    page.mouse.move(bx, by)
                    page.wait_for_timeout(150)
                    page.mouse.down()
                    page.wait_for_timeout(60)
                    page.mouse.up()
                else:
                    page.click(sel, timeout=5000)
                for _ in range(80):          # 最多等 8s 看 get_download_info
                    if captured['url'] or captured['err']:
                        break
                    page.wait_for_timeout(100)
                # 2026-10-31(问题3): 第 3 次物理点击仍无响应时补一发 JS DOM click ——
                # 视频工具条偶发被透明覆盖层挡住("intercepts pointer events", 2026-10-21
                # i2v 实测同款), 物理事件全落空; JS click 直接触发元素的 JS 处理器,
                # 不受覆盖层影响(click_orig_image 的 _fire_click 同款兜底)。
                if not captured['url'] and attempt == 2:
                    try:
                        page.eval_on_selector(sel, 'el => el.click()')
                        log_fn('「%s」第3次物理点击无响应, 已补 JS DOM click' % label)
                        for _ in range(50):      # 再等 5s
                            if captured['url'] or captured['err']:
                                break
                            page.wait_for_timeout(100)
                    except Exception as e:  # noqa: BLE001
                        log_fn('「%s」JS DOM click 兜底失败: %s' % (label, str(e)[:100]))
            except Exception as e:  # noqa: BLE001
                log_fn('无水印按钮第 %d/3 次点击异常: %s' % (attempt + 1, e))
            log_fn('「%s」第%d/3次点击完成, 等待下载响应/落盘(已等%.1fs)'
                   % (label, attempt + 1, time.time() - _t0))
            if captured['url'] or captured['err']:
                break
            if attempt < 2:
                page.wait_for_timeout(2000)

        if captured['url']:
            log_fn('「%s」get_download_info 命中字段=%s url=%s'
                   % (label, captured.get('key', '?'), captured['url'][:110]))
            dest = os.path.join(dest_dir, '%s.mp4' % base_name)
            _download_with_cookie(captured['url'], dest, user_agent,
                                  _cookie_header(context, ['https://v11-vdl.doubao.com']))
            if os.path.getsize(dest) <= 10000:
                os.remove(dest)
                dest = ''
                captured['err'] = '下载文件过小(<10KB), 疑似无效'
            else:
                # 2026-10-28 下载链路补齐: MP4 魔数校验(ftyp box)——上游偶发回风控页/
                # 错误 JSON, 存成 .mp4 客户端播放器打不开还占一个"已完成"
                try:
                    with open(dest, 'rb') as f:
                        head = f.read(64)
                    if b'ftyp' not in head:
                        os.remove(dest)
                        dest = ''
                        captured['err'] = '下载内容不是有效 MP4(疑似风控/错误页)'
                except OSError:
                    pass
        if not dest:
            # 2026-10-29: 按钮点击通常直接走 Chrome 下载管理器(不触发 get_download_info
            # 也能落盘), 读 profile History 兜底拿刚落的文件
            cand = recent_chrome_download(profile_dir, baseline) if profile_dir else ''
            if cand and os.path.isfile(cand):
                dest = os.path.join(dest_dir, '%s.mp4' % base_name)
                shutil.copy2(cand, dest)
                log_fn('「%s」经 Chrome 下载管理器兜底落盘: %s (%d 字节, 来源=%s)'
                       % (label, dest, os.path.getsize(dest), cand))
            else:
                captured['err'] = captured['err'] or \
                    'get_download_info 无响应且下载管理器无新文件(已重试 3 次 hover+click)'
                log_fn('「%s」失败: %s (耗时%.1fs)' % (label, captured['err'], time.time() - _t0))
        if dest:
            log_fn('「%s」完成: %s (%d 字节, 来源=%s, 耗时%.1fs)'
                   % (label, dest, os.path.getsize(dest),
                      'api' if captured.get('url') else 'chrome_dl', time.time() - _t0))
    except Exception as e:  # noqa: BLE001
        captured['err'] = '点击/下载异常: %s' % e
        # 2026-11-03 修复(谎报成功根因): dest 在 _download_with_cookie 之前就被赋值成
        # 路径字符串, 下载中途抛异常(如读停滞超时)时若不清空, 返回 ok=True 谎报成功,
        # 磁盘只留 .part 半成品(用户实测"任务成功但产物缺失")。文件不在场即按失败算。
        if dest and not os.path.isfile(dest):
            dest = ''
        log_fn('「%s」失败: %s (耗时%.1fs)' % (label, captured['err'], time.time() - _t0))
    finally:
        try:
            page.remove_listener('response', _on_resp)
        except Exception:  # noqa: BLE001
            pass
    # source: api = 拿到 get_download_info 背书的 URL(真无水印权威, test10 主路径);
    #         chrome_dl = Chrome 下载管理器兜底件 —— test10 2026-10-09 实测它"常常就是
    #         页面里的水印流", 必须交上层 md5 守卫裁决, 不能直接冒充无水印。
    # 2026-11-03: ok 终审以磁盘实件为准 —— 路径字符串在手但文件不在场一律 ok=False。
    return {'ok': bool(dest) and os.path.isfile(dest), 'file': dest,
            'err': captured.get('err', ''),
            'source': ('api' if captured.get('url') else 'chrome_dl') if dest else ''}


# ── Chrome 下载管理器兜底(profile History sqlite) ─────────────────
def _history_file(profile_dir: str) -> str:
    return os.path.join(profile_dir, 'Default', 'History')


def _query_downloads(history_path: str) -> list:
    if not os.path.isfile(history_path):
        return []
    tmp = tempfile.mktemp(suffix='.db')
    try:
        shutil.copy2(history_path, tmp)
        conn = sqlite3.connect(tmp)
        try:
            return conn.execute(
                'SELECT target_path, total_bytes, end_time, start_time '
                'FROM downloads ORDER BY start_time DESC LIMIT 10').fetchall()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 History 被锁/损坏时兜底失败不算任务失败
        return []
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def recent_chrome_download(profile_dir: str, baseline_mtime: float = 0.0) -> str:
    """取 profile 里比 baseline 新的 Chrome 下载文件(test10 _recent_chrome_download 同款)。"""
    best, best_mtime = '', baseline_mtime
    for path, _size, _end, _start in _query_downloads(_history_file(profile_dir)):
        if not path or not os.path.isfile(path):
            continue
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if mt > best_mtime and os.path.getsize(path) > 10000:
            best, best_mtime = path, mt
    return best


def downloads_baseline(profile_dir: str) -> float:
    base = 0.0
    for path, _s, _e, _st in _query_downloads(_history_file(profile_dir)):
        if path and os.path.isfile(path):
            base = max(base, os.path.getmtime(path))
    return base


def is_valid_image(path: str) -> bool:
    """下载文件是不是真图片(魔数 + 最小体积 20KB, 2026-10-29 问题3)。

    用户实测「下载回来的像是豆包网站的对话图标」—— 按钮点击偶发捕获到页面其它
    小图下载。生成图(512px+)再压缩也远大于 20KB, 图标/角标过不了这个闸。
    """
    try:
        if os.path.getsize(path) <= 20000:
            return False
        with open(path, 'rb') as f:
            head = f.read(16)
        return (head.startswith(b'\x89PNG') or head.startswith(b'\xff\xd8')
                or (head[:4] == b'RIFF' and head[8:12] == b'WEBP'))
    except OSError:
        return False


def fix_image_ext(path: str) -> str:
    """按文件头修正图片扩展名(2026-10-28 下载链路补齐)。

    「下载原图」/URL 直下统一按 .png 命名, 但豆包实际可能回 jpeg/webp ——
    扩展名与内容不符部分播放器/剪辑软件会拒读。PNG/JPEG/WEBP 魔数嗅探后改名。
    """
    try:
        with open(path, 'rb') as f:
            head = f.read(16)
        if head.startswith(b'\x89PNG'):
            ext = '.png'
        elif head.startswith(b'\xff\xd8'):
            ext = '.jpg'
        elif head[:4] == b'RIFF' and head[8:12] == b'WEBP':
            ext = '.webp'
        else:
            return path
        root, _cur = os.path.splitext(path)
        new = root + ext
        if new != path:
            os.replace(path, new)
        return new
    except Exception:  # noqa: BLE001 嗅探失败保持原名
        return path


def click_orig_image(page, context, profile_dir: str, dest_dir: str,
                     base_name: str, label: str = '原图(无水印)') -> dict:
    """点「下载原图」按钮拿无水印原图(test10 _do_download_orig_image 同款)。

    __df-btn 的下载走 Chrome 下载管理器, expect_download 等不到 → 先试 Playwright
    download 事件, 再兜底读 History downloads 表取比 baseline 新的文件。
    2026-10-29: 全链路日志 —— 按钮选择器/每次点击/捕获到的建议文件名/体积魔数
    校验结论/管理器兜底候选, 报障时能完整还原"到底下载了什么"。
    """
    dom = scan_conv(page, extract_conv_id(page.url) or '')
    sel = dom.get('origImgBtnSelector') or ''
    if not sel:
        log_fn('「%s」失败: 页面上没有「下载原图」按钮(本轮扫描 images=%d)'
               % (label, len(dom.get('images') or [])))
        return {'ok': False, 'err': '页面上没有「下载原图」按钮'}
    baseline = downloads_baseline(profile_dir)
    dest = ''
    last_err = ''
    _t0 = time.time()
    log_fn('「%s」开始: selector=%s' % (label, sel[:60]))

    def _fire_click():
        """点 __df-btn: 先常规 click(自动 hover), 被"intercepts pointer events"挡住时
        (2026-10-21 i2v 实测: 覆盖层拦截, 重试 5s 全部落空)退 JS DOM click ——
        __df-btn 的下载是 JS 处理器, DOM click 照样触发, 不受覆盖层影响。"""
        try:
            page.click(sel, timeout=4000)
            return
        except Exception:  # noqa: BLE001
            pass
        try:
            page.locator(sel).first.hover(timeout=2000)
        except Exception:  # noqa: BLE001
            pass
        page.eval_on_selector(sel, 'el => el.click()')

    # 2026-10-31(用户实测 1.0.58): 旧结构先等 expect_download 8s 超时再查 History,
    # 豆包 下载原图 走下载管理器时每次点击白等 16s。改为: download 事件与 History
    # 轮询并行看, 谁先到用谁, 单轮最多 10s。
    captured = {'dl': None}

    def _on_dl(dl):
        captured['dl'] = dl

    page.on('download', _on_dl)

    def _try_finish() -> str:
        """把已到手(事件/管理器)的文件校验落盘; 成功返回最终路径, 失败返回空。"""
        nonlocal dest
        if captured['dl']:
            try:
                suggested = captured['dl'].suggested_filename or '?'
            except Exception:  # noqa: BLE001
                suggested = '?'
            dest = os.path.join(dest_dir, '%s.png' % base_name)
            try:
                captured['dl'].save_as(dest)
            except Exception as e:  # noqa: BLE001 事件件保存失败按未捕获处理
                log_fn('「%s」下载事件落盘失败: %s' % (label, str(e)[:90]))
                captured['dl'] = None
                dest = ''
                return ''
            log_fn('「%s」捕获下载: 建议文件名=%r 落盘=%d 字节'
                   % (label, suggested, os.path.getsize(dest)))
            if is_valid_image(dest):
                final = fix_image_ext(dest)
                log_fn('「%s」完成(下载事件): %s (%d 字节, 耗时%.1fs)'
                       % (label, final, os.path.getsize(final), time.time() - _t0))
                return final
            log_fn('「%s」内容无效(疑似误下小图/图标, %d 字节), 弃用'
                   % (label, os.path.getsize(dest)))
            os.remove(dest)
            dest = ''
            captured['dl'] = None
        return ''

    try:
        for attempt in range(3):
            captured['dl'] = None
            try:
                _fire_click()
            except Exception as e:  # noqa: BLE001 点击失败仍可被管理器兜底捞回
                log_fn('「%s」第%d次点击异常: %s' % (label, attempt + 1, str(e)[:90]))
            deadline = time.time() + 10
            while time.time() < deadline:
                final = _try_finish()
                if final:
                    return {'ok': True, 'file': final, 'err': ''}
                cand = recent_chrome_download(profile_dir, baseline)
                if cand and os.path.isfile(cand):
                    dest = os.path.join(dest_dir, '%s.png' % base_name)
                    shutil.copy2(cand, dest)
                    log_fn('「%s」Chrome 下载管理器兜底: %s (%d 字节)'
                           % (label, dest, os.path.getsize(dest)))
                    if is_valid_image(dest):
                        final = fix_image_ext(dest)
                        log_fn('「%s」完成(管理器兜底): %s (%d 字节, 耗时%.1fs)'
                               % (label, final, os.path.getsize(final), time.time() - _t0))
                        return {'ok': True, 'file': final, 'err': ''}
                    log_fn('「%s」管理器兜底文件同样无效, 弃用' % label)
                    os.remove(dest)
                    dest = ''
                page.wait_for_timeout(500)
            if attempt < 2:
                page.wait_for_timeout(2000)
                dom = page.evaluate(SCAN_JS)
                sel = dom.get('origImgBtnSelector') or sel
        log_fn('「%s」失败: 未落盘有效图片(%s, 耗时%.1fs)'
               % (label, str(last_err)[:80] or '3 轮点击均未产出有效图片', time.time() - _t0))
        return {'ok': False, 'err': '下载原图未落盘: %s' % (last_err or '下载事件与管理器均无新文件')}
    except Exception as e:  # noqa: BLE001
        log_fn('「%s」异常: %s' % (label, e))
        return {'ok': False, 'err': '下载原图异常: %s' % e}
    finally:
        try:
            page.remove_listener('download', _on_dl)
        except Exception:  # noqa: BLE001
            pass


def download_image_url(context, src: str, dest: str, user_agent: str = '') -> dict:
    """带浏览器 cookie 直下图片 URL(网页模板版/水印预览档)。

    2026-10-29 修正(test10 id=83 权威结论): 图片 CDN 的 ~tplv-* 模板 URL 去/改
    全部 403(签名不允许改路径), 页面「下载原图」按钮是唯一无水印原图入口 ——
    本函数下载到的是页面渲染用的模板版, 只配当"水印/预览"档, 不得冒充无水印。
    视频 URL 是带水印转码流, 严禁走此路径(必须点「下载无水印视频」)。
    """
    try:
        import requests
        from urllib.parse import urlparse
        host = 'https://' + (urlparse(src).hostname or 'www.doubao.com')
        cookies = context.cookies(host)
        hdr = '; '.join('%s=%s' % (c['name'], c['value']) for c in cookies)
        log_fn('URL 直下(网页模板版): %s' % src[:110])
        resp = requests.get(src, headers={
            'User-Agent': user_agent or 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            'Referer': 'https://www.doubao.com/', 'Cookie': hdr}, timeout=40)
        # 2026-10-31(日志增强): 响应头 + 魔数入日志 —— "下回来的到底是什么"当场可查
        log_fn('URL 直下响应: status=%s ctype=%s size=%d magic=%s'
               % (resp.status_code, (resp.headers.get('content-type') or '?')[:40],
                  len(resp.content), resp.content[:4].hex()))
        if resp.status_code != 200 or len(resp.content) < 10000:
            log_fn('URL 直下失败: status=%s size=%s' % (resp.status_code, len(resp.content)))
            return {'ok': False, 'err': '直下异常 status=%s size=%s' % (resp.status_code, len(resp.content))}
        with open(dest, 'wb') as f:
            f.write(resp.content)
        # 2026-10-31(问题2): 落盘后真判 —— 拿到 403/风控 HTML/错误占位图时上面的
        # 体积闸放不过小文件, 但 >10KB 的坏内容照样存成 .png 冒充产物(用户实测
        # "水印版下载回来的是豆包对话图标"的另一条来路)。魔数+体积双闸不过即弃。
        if not is_valid_image(dest):
            os.remove(dest)
            log_fn('URL 直下内容无效(魔数/体积不过闸, %d 字节), 弃用: %s'
                   % (len(resp.content), src[:100]))
            return {'ok': False, 'err': '直下内容无效(疑似错误页/占位图, %d 字节)' % len(resp.content)}
        final = fix_image_ext(dest)
        log_fn('URL 直下完成: %s (%d 字节)' % (final, os.path.getsize(final)))
        return {'ok': True, 'file': final, 'err': ''}
    except Exception as e:  # noqa: BLE001
        log_fn('URL 直下异常: %s' % e)
        return {'ok': False, 'err': '直下异常: %s' % e}


def download_video_url(context, src: str, dest: str, user_agent: str = '',
                       timeout: int = 45) -> dict:
    """带浏览器 cookie 直下视频 URL(2026-10-30 问题2 按钮链路全灭时的最后保底)。

    test10 权威结论: 豆包 push 的视频 URL(含全部变体)都是同一份**带水印**转码流,
    真无水印只能走「下载无水印视频」按钮链路 —— 所以本函数产物一律按水印版标注,
    绝不冒充无水印; 拿不到比任务彻底失败强(用户至少有片可看)。
    2026-11-03: 收编进 _download_with_cookie(停滞快判+从零重试), 慢机大视频不再
    一遇流停滞就整次报废。
    """
    try:
        cookies = context.cookies(['https://www.doubao.com', 'https://v11-vdl.doubao.com'])
        hdr = '; '.join('%s=%s' % (c['name'], c['value']) for c in cookies if c.get('value'))
        log_fn('视频 URL 保底直下: %s' % src[:110])
        _download_with_cookie(src, dest, user_agent, hdr, timeout=timeout, min_size=100000)
        log_fn('视频 URL 保底直下完成: %s (%d 字节)' % (dest, os.path.getsize(dest)))
        return {'ok': True, 'file': dest, 'err': ''}
    except Exception as e:  # noqa: BLE001
        log_fn('视频 URL 保底直下失败: %s' % e)
        return {'ok': False, 'err': '保底直下异常: %s' % e}


def write_gradient_png(dest: str, w: int = 1024, h: int = 1024) -> None:
    """纯 stdlib 生成一张柔和渐变 PNG(兜底参考图, 免 PIL 依赖, EXE 内可用)。

    柔和青橙渐变 + 亮部在左上: 图生视频对纯色/低对比图也能出运镜动效。
    """
    import struct
    import zlib
    rows = bytearray()
    for y in range(h):
        rows.append(0)                       # filter type 0
        fy = y / (h - 1)
        for x in range(w):
            fx = x / (w - 1)
            rows += bytes((int(56 + 120 * (1 - fx) + 40 * fy),      # R: 青→橙过渡
                           int(150 - 60 * fx + 40 * fy),
                           int(190 - 90 * fx + 30 * fy)))
    raw = bytes(rows)

    def _chunk(tag, data):
        c = struct.pack('>I', len(data)) + tag + data
        return c + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)

    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)            # 8bit RGB
    png = (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr)
           + _chunk(b'IDAT', zlib.compress(raw, 6)) + _chunk(b'IEND', b''))
    with open(dest, 'wb') as f:
        f.write(png)

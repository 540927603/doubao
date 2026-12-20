# -*- coding: utf-8 -*-
"""豆包九宫格人机校验的「检测」部分(2026-12-20 起不再自动求解)。

变更: 这里原来还带一整套「AI 识图 + 自动拖拽」的求解链路(LLM 选图 / 服务端
判定接口 / 拟人化拖拽 / 每账号每日配额), 按新需求整体去掉 —— 客户遇到九宫格
校验时改为在 EXE 弹窗提示, 由客户自己动手拖, EXE 只负责把那个账号的浏览器
窗口调出来并置于 EXE 之上。

本模块现在只负责「有没有校验」「校验长什么样」的只读检测:
  · captcha_visible(page)    校验浮层是否在场(发送前/轮询里每轮问一次)
  · _still_captcha(page)     verifycenter iframe 是否还在(答对即被移除)
  · detect_captcha(page)     读九宫格结构(子图/拖放槽/提交按钮坐标), 仅供日志排障
  · _risk_popup_hit / _try_dismiss_risk_popup  字节风控弹窗(与校验无关, 顺手关掉)

人工处理链路在同目录 captcha_gate.py(门闩 + 窗口置顶)。
"""
from datetime import datetime

RISK_POPUP_KEYWORDS = ("网络环境较差", "网络环境不佳", "更换网络")

_log_fn = None


def set_log(fn):
    global _log_fn
    _log_fn = fn


def _log(tag, msg):
    line = '[%s][%s] %s' % (datetime.now().strftime('%m-%d %H:%M:%S'), tag, msg)
    if _log_fn:
        try:
            _log_fn(tag, msg)
            return
        except Exception:  # noqa: BLE001 注入的日志通道挂了就退回 print
            pass
    print(line, flush=True)


# ── 检测(test10 同款) ────────────────────────────────────────────
def captcha_visible(page) -> bool:
    """验证码浮层是否在场(doubao_browser._captcha_visible 同款, is_visible 不等待)。"""
    for sel in ("iframe[src*='captcha']", "iframe[class*='captcha']", '#captcha_container',
                "div[class*='captcha_verify']", "div[id*='captcha']"):
        try:
            if page.locator(sel).first.is_visible():
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _get_iframe_bbox(page):
    """抓豆包 captcha 跨域 iframe 的页面坐标 bbox(抓不到返回 None)。"""
    for sel in ('#captcha_container', "div[id*='captcha']", "div[class*='captcha_verify']"):
        try:
            iframe = page.locator('%s iframe' % sel).first
            if iframe.count() == 0:
                continue
            bb = iframe.bounding_box()
            if bb and bb.get('width', 0) > 100 and bb.get('height', 0) > 100:
                return bb
        except Exception:  # noqa: BLE001
            continue
    return None


def _extract_captcha_text(page):
    """遍历所有 frame 读题目文字(豆包 captcha 在跨域 iframe, 主 frame 读不到)。"""
    texts = []
    try:
        frames = list(page.frames)
    except Exception:  # noqa: BLE001
        return ''
    for frame in frames:
        try:
            if frame == page.main_frame:
                continue
            t = frame.evaluate(
                "() => { try { return document.body ? document.body.innerText : ''; }"
                " catch (e) { return ''; } }")
        except Exception:  # noqa: BLE001
            continue
        if not t:
            continue
        url = getattr(frame, 'url', '') or ''
        if 'verifycenter' in url or 'captcha' in url or any(k in t for k in ('拖动', '符合', '验证码')):
            texts.append(t.strip()[:300])
    return '\n'.join(texts)


def _risk_popup_hit(page):
    """字节全局风控弹窗(5014/502「网络环境较差」)关键词命中(空串=未命中)。"""
    for frame in page.frames:
        try:
            text = frame.evaluate(
                "() => { try { return document.body ? document.body.innerText : ''; }"
                " catch (e) { return ''; } }")
        except Exception:  # noqa: BLE001
            continue
        if not text:
            continue
        for kw in RISK_POPUP_KEYWORDS:
            if kw in text:
                return kw
    return ''


def _try_dismiss_risk_popup(page):
    """顺手关掉字节风控弹窗(与九宫格校验无关, 但同属「挡住发送」的一类)。"""
    js = r"""() => {
        const labels = ['确定', '知道了', '重试'];
        const nodes = document.querySelectorAll('button, div[role="button"], span');
        for (const n of nodes) {
            const t = (n.innerText || '').trim();
            if (!t || t.length > 6) continue;
            if (!labels.some(l => t.includes(l))) continue;
            const st = getComputedStyle(n);
            if (st.display === 'none' || st.visibility === 'hidden') continue;
            const r = n.getBoundingClientRect();
            if (r.width < 5 || r.height < 5) continue;
            n.click();
            return t;
        }
        return '';
    }"""
    for frame in page.frames:
        try:
            hit = frame.evaluate(js)
        except Exception:  # noqa: BLE001
            continue
        if hit:
            return hit
    return ''


_STILL_CAPTCHA_JS = r"""() => {
    const iframes = document.querySelectorAll('iframe[src*="verifycenter"]');
    for (const f of iframes) {
        const st = getComputedStyle(f);
        if (st.display === 'none') continue;
        if (st.visibility === 'hidden') continue;
        if (parseFloat(st.opacity || '1') < 0.01) continue;
        const r = f.getBoundingClientRect();
        if (r.width > 50 && r.height > 50) return true;
    }
    return false;
}"""


def _still_captcha(page) -> bool:
    """唯一判据(test10 2026-10-20 定案): 可见的 verifycenter iframe 在=未通过。

    答对 → iframe 被移除; 答错 → 换新题(iframe 还在)。异常按「仍在」处理。
    """
    try:
        return bool(page.evaluate(_STILL_CAPTCHA_JS))
    except Exception:  # noqa: BLE001 读不到就当还在(宁可多等一次)
        return True


def detect_captcha(page):
    """DOM 检测九图 captcha(9 子图坐标 + 拖放槽 + 提交按钮); 失败返回 None/dict(ok=False)。

    只用于日志与排障(人工处理链路不再自动拖拽, 不再需要坐标)。
    """
    try:
        return page.evaluate(r"""() => {
            const containerSelectors = [
                '#captcha_container',
                'div[class*="captcha_verify"]',
                'div[id*="captcha"]:not([id*="container"])',
            ];
            let container = null;
            for (const sel of containerSelectors) {
                const el = document.querySelector(sel);
                if (el && el.offsetParent !== null) { container = el; break; }
            }
            if (!container) return {ok: false, reason: 'no captcha container'};
            const itemSelectors = [
                '[class*="grid-item"]', '[class*="puzzle-piece"]', '[class*="image-cell"]',
                '[class*="captcha-cell"]', 'div[class*="captcha"] > div > div', 'div[class*="captcha"] img',
            ];
            let items = [];
            for (const sel of itemSelectors) {
                const found = container.querySelectorAll(sel);
                if (found.length >= 4 && found.length <= 12) { items = Array.from(found); break; }
            }
            if (items.length < 4) {
                items = Array.from(container.querySelectorAll('div')).filter(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 30 && r.width < 200 && r.height > 30 && r.height < 200;
                });
            }
            if (items.length < 4) return {ok: false, reason: 'items=' + items.length};
            const rects = items.map(el => {
                const r = el.getBoundingClientRect();
                return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height};
            });
            let target = null;
            for (const sel of ['[class*="target"]', '[class*="slot"]', '[class*="placeholder"]',
                               '[class*="drop-zone"]', '[class*="drop"]']) {
                const el = container.querySelector(sel);
                if (el) {
                    const r = el.getBoundingClientRect();
                    target = {x: r.left + r.width / 2, y: r.top + r.height / 2};
                    break;
                }
            }
            if (!target) {
                const r = container.getBoundingClientRect();
                target = {x: r.left + r.width / 2, y: r.bottom - 50};
            }
            let submit = null;
            for (const sel of ['button[class*="submit"]', 'button[class*="verify"]',
                               'button[class*="confirm"]', '[role="button"][class*="submit"]']) {
                try {
                    const el = container.querySelector(sel);
                    if (el) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) {
                            submit = {x: r.left + r.width / 2, y: r.top + r.height / 2};
                            break;
                        }
                    }
                } catch (e) {}
            }
            return {ok: true, items: rects, target, submit, itemCount: items.length};
        }""")
    except Exception as e:  # noqa: BLE001
        _log('detect', 'detect 异常: %s' % e)
        return None

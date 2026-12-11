# -*- coding: utf-8 -*-
"""豆包VIP通道 —— 1:1 复刻「无限视界 1.2.14」的豆包VIP通道视频生成。

来源与口径
----------
原版 = Electron 应用「无限视界」, NSIS 安装包 → app-64.7z → resources/app.asar,
豆包VIP通道的三个字节冻结文件在 1.2.13 → 1.2.14 之间**一个字节都没变**(md5 逐个核对过),
所以本模块按 1.2.14 的字节实现, 协议与原版逐字对齐。

  frozen/anonymous.cjs              指纹生成 + 豆包VIP窗口创建
  frozen/protocol/anonymous-init.js  反检测注入脚本
  frozen/protocol/doubao-api.js     协议适配器(整段注入页面执行)

原版七条铁律(guest.js 注释) → 本模块逐条落点
----------------------------------------------
  1. 一任务一身份   : 每次开一个全新 context, 用完即焚(cookie 不落盘)   GuestSession
  2. 身份自洽       : UA/UA-CH/WebGL/时区/语言/Canvas 噪声一次成型      make_fingerprint
  3. 注入早于页面脚本: context.add_init_script 在任何页面脚本之前执行    GuestSession.open
  4. 必须真实取得 s_v_web_id: 轮询 30 秒, 期间允许 reload 一次          GuestSession.open
  5. 提交节流 ≥5 秒 : 全局共享闸门(跨任务、跨身份)                      SubmitThrottle
  6. 只提交一次、绝不自动重试                                            submit_once
  7. 反检测完整     : 见 ANTI_DETECT_JS                                 ANTI_DETECT_JS

端点(原版逐字)
--------------
  POST /alice/resource/prepare_upload             → 上传凭证(service_id/ak/sk/st)
  GET  /top/v1?Action=ApplyImageUpload            → 上传地址(StoreUri/Auth/Host)
  PUT  https://<upload_host>/upload/v1/<StoreUri>   → 二进制(CRC32 校验头)
  POST /top/v1?Action=CommitImageUpload           → 豆包侧 uri
  POST /alice/message/pre_handle_v2_without_conv  → pre_generate_id
  POST /creativity/canvas/exec                     → 提交生成   ★
  POST /creativity/canvas/query_records            → 查生成结果 ★

与原版的差异(只有两处, 都是环境差异不是协议差异)
------------------------------------------------
  · 原版用 Electron, 请求跑在渲染进程里; 本模块用 Playwright, 同样在**页面上下文**
    里 fetch(cookie / UA / Origin / Referer / TLS 指纹天然一致)。
  · 原版的二进制上传也在页面里 fetch; 本模块用 Python requests 直传 upload_host
    (跨域, Python 不受 CORS 约束; 原版该请求本来就是 credentials:'omit')。
"""
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid

import requests

from .. import paths
from . import image_sketch

# ── 日志 ────────────────────────────────────────────────────────────────────
_log_fn = None


def set_log(fn):
    global _log_fn
    _log_fn = fn


def log(msg):
    if _log_fn:
        try:
            _log_fn(msg)
        except Exception:  # noqa: BLE001 日志失败绝不影响任务
            pass


class GuestError(Exception):
    """豆包VIP通道错误(一律不重试: 重发会重复扣豆包额度)。"""


# ── 常量(原版逐字) ─────────────────────────────────────────────────────────
ORIGIN = 'https://www.doubao.com'
CHAT_URL = ORIGIN + '/chat/'
ROOT_URL = ORIGIN + '/'

AID = '497858'
BOT_ID = '7338286299411103781'
PC_VERSION = '3.46.6'
VERSION_CODE = '20800'

# 原版 guest 通道只用一个模型键(options.js: 豆包VIP通道借用 2.0 的模型键)
GUEST_MODEL_KEY = 'seedance_v2.0'
CANVAS_TYPE = 50
GENERATE_TYPE_INITIAL = 1
TRIGGER_SCENE = 'infinite_canvas_video_generator'

# 上传链路
UPLOAD_SCENE_ID = '5'
UPLOAD_RESOURCE_TYPE = 2
VOLC_REGION = 'cn-north-1'
VOLC_SERVICE = 'imagex'          # 原版 signVolc 用 imagex(不是 tos)

# 额度/节流
SUBMIT_INTERVAL_MS = 5000        # 原版 throttle.js DEFAULT_INTERVAL_MS
INIT_TIMEOUT_MS = 30000          # 原版 guest.js INIT_TIMEOUT_MS
RELOAD_DEADLINE_MS = 10000       # 原版 guest.js RELOAD_DEADLINE_MS
PROBE_INTERVAL_MS = 500          # 原版 guest.js PROBE_INTERVAL_MS
POLL_TICK_S = 10.0                # 轮询一拍(秒)

# 时长/比例/参考图上限(原版 constants.js 豆包VIP通道口径)
DURATION_MIN = 4
DURATION_LIMIT = 15
IMAGE_LIMIT = 9
RATIOS = ('auto', '9:16', '16:9', '1:1', '3:4', '4:3', '21:9')

# 风控信号(原版 normalize.js ACCOUNT_BLOCKED_*)
BLOCKED_HTTP = (401, 403)
BLOCKED_CODES = (710022002, 710022004)

MAX_IMG_BYTES = 10 * 1024 * 1024
MIME_BY_EXT = {
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
    '.webp': 'image/webp', '.gif': 'image/gif', '.bmp': 'image/bmp',
}


# ══════════════════════════════════════════════════════════════════════════
# ① 指纹生成 —— 1:1 移植 anonymous.cjs 的 fingerprint()
# ══════════════════════════════════════════════════════════════════════════
# 4 套平台模板 + 5 档分辨率 + 3 组语言时区, 随机组合。
# 注意: 模板池很小, 连续开几十个身份会重复命中同一套 —— 这是原版的短板,
# 1:1 复刻阶段不动它(先验证能不能跑通), 需要时再扩池子。
_FP_BASES = (
    ('Windows NT 10.0; Win64; x64', 'Win32', 'Windows', 1,
     'Google Inc. (NVIDIA)',
     'ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)', 125),
    ('Windows NT 10.0; Win64; x64', 'Win32', 'Windows', 1,
     'Google Inc. (Intel)',
     'ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0, D3D11)', 124),
    ('Macintosh; Intel Mac OS X 10_15_7', 'MacIntel', 'macOS', 2,
     'Google Inc. (Apple)', 'ANGLE (Apple, Apple M1, OpenGL 4.1)', 125),
    ('Windows NT 10.0; Win64; x64', 'Win32', 'Windows', 1,
     'Google Inc. (AMD)',
     'ANGLE (AMD, AMD Radeon RX 6600 Direct3D11 vs_5_0 ps_5_0, D3D11)', 123),
)
_FP_WIDTHS = (1366, 1440, 1536, 1600, 1920)
_FP_HEIGHTS = {1366: 768, 1440: 900, 1536: 864, 1600: 900, 1920: 1080}
_FP_LOCALES = (
    ('zh-CN', ('zh-CN', 'zh'), 'Asia/Shanghai'),
    ('en-US', ('en-US', 'en'), 'America/New_York'),
    ('en-GB', ('en-GB', 'en'), 'Europe/London'),
)


def _system_locale() -> tuple:
    """按**本机时区**选语言/时区(而不是随机)。

    原版是三选一随机, 但那是它自己的短板: 本机在国内却报 America/New_York +
    en-US, 就是典型的"不自洽" —— 豆包风控看的就是这个。原版 README 自己写着
    「UA 说 Windows、navigator 却说 Mac; 平台版本与 Chrome 版本不匹配……
    结果就是拿不到 s_v_web_id, 通道当场失效」。

    所以这里改成跟随本机时区: 出来永远是自洽的。
    """
    import datetime
    try:
        off = datetime.datetime.now().astimezone().utcoffset()
        hours = int(round((off or datetime.timedelta(0)).total_seconds() / 3600.0))
    except Exception:  # noqa: BLE001
        hours = 8
    if hours == 0:
        return ('en-GB', ['en-GB', 'en'], 'Europe/London')
    if hours <= -6:
        return ('en-US', ['en-US', 'en'], 'America/New_York')
    if hours < 0:
        return ('en-US', ['en-US', 'en'], 'America/New_York')
    # 东八区及以东 → 中文
    return ('zh-CN', ['zh-CN', 'zh'], 'Asia/Shanghai')


def make_fingerprint() -> dict:
    """生成一个豆包VIP身份指纹(原版 anonymous.cjs fingerprint() 的逐字移植)。

    与原版的唯一差别: 语言/时区跟随本机(见 _system_locale 的说明), 其余逐字相同。
    """
    import random
    base = random.choice(_FP_BASES)
    width = random.choice(_FP_WIDTHS)
    height = _FP_HEIGHTS[width]
    major = base[6]
    loc = _system_locale()
    return {
        'userAgent': ('Mozilla/5.0 (%s) AppleWebKit/537.36 (KHTML, like Gecko) '
                      'Chrome/%d.0.0.0 Safari/537.36' % (base[0], major)),
        'platform': base[1],
        'uaPlatform': base[2],
        'devicePixelRatio': base[3],
        'vendor': 'Google Inc.',
        'webglVendor': base[4],
        'webglRenderer': base[5],
        'locale': loc[0],
        'languages': list(loc[1]),
        'timezoneId': loc[2],
        'hardwareConcurrency': random.choice((4, 8, 12, 16)),
        'deviceMemory': random.choice((4, 8, 16)),
        'viewport': {'width': width, 'height': min(height, 1040)},
        'screen': {'width': width, 'height': height,
                   'availWidth': width, 'availHeight': height - 40,
                   'colorDepth': 24},
        'maxTouchPoints': 0,
        'chromeMajor': str(major),
        'uaChBrands': [{'brand': 'Chromium', 'version': str(major)},
                       {'brand': 'Google Chrome', 'version': str(major)},
                       {'brand': 'Not.A/Brand', 'version': '24'}],
        'noiseSeed': random.randint(0, 999999999),
    }


# ══════════════════════════════════════════════════════════════════════════
# ② 反检测注入脚本 —— 1:1 移植 frozen/protocol/anonymous-init.js
# ══════════════════════════════════════════════════════════════════════════
# 原版用 CDP Page.addScriptToEvaluateOnNewDocument 注入(页面脚本之前);
# Playwright 的 context.add_init_script 语义完全一致。
# __FINGERPRINT__ 由 make_fingerprint() 的 JSON 替换进去。
ANTI_DETECT_JS = r"""
(() => {
  const fp = __FINGERPRINT__;
  const defineGet = (obj, prop, val) => {
    try { Object.defineProperty(obj, prop, { get: () => val, configurable: true }); } catch (e) {}
  };
  const nativeStr = Function.prototype.toString;
  const fakeNative = new WeakMap();
  Function.prototype.toString = new Proxy(nativeStr, {
    apply(target, thisArg, args) {
      if (fakeNative.has(thisArg)) return "function " + (fakeNative.get(thisArg) || "") + "() { [native code] }";
      return Reflect.apply(target, thisArg, args);
    },
  });
  const markNative = (fn, name) => { try { fakeNative.set(fn, name || fn.name || ""); } catch (e) {} return fn; };
  markNative(Function.prototype.toString, "toString");

  defineGet(navigator, "webdriver", undefined);
  defineGet(navigator, "platform", fp.platform);
  defineGet(navigator, "vendor", fp.vendor);
  defineGet(navigator, "hardwareConcurrency", fp.hardwareConcurrency);
  defineGet(navigator, "deviceMemory", fp.deviceMemory);
  defineGet(navigator, "languages", Object.freeze(fp.languages.slice()));
  defineGet(navigator, "maxTouchPoints", fp.maxTouchPoints);

  try {
    const brands = fp.uaChBrands.map((b) => ({ brand: b.brand, version: b.version }));
    const uaData = {
      brands,
      mobile: false,
      platform: fp.uaPlatform,
      getHighEntropyValues: (hints) => Promise.resolve({
        architecture: "x86", bitness: "64", model: "",
        platform: fp.uaPlatform, platformVersion: fp.uaPlatform === "macOS" ? "10.15.7" : "10.0.0",
        uaFullVersion: fp.chromeMajor + ".0.0.0",
        fullVersionList: brands.map((b) => ({ brand: b.brand, version: b.version + ".0.0.0" })),
        mobile: false,
      }),
    };
    markNative(uaData.getHighEntropyValues, "getHighEntropyValues");
    defineGet(navigator, "userAgentData", uaData);
  } catch (e) {}

  try {
    defineGet(screen, "width", fp.screen.width);
    defineGet(screen, "height", fp.screen.height);
    defineGet(screen, "availWidth", fp.screen.availWidth);
    defineGet(screen, "availHeight", fp.screen.availHeight);
    defineGet(screen, "colorDepth", fp.screen.colorDepth);
    defineGet(screen, "pixelDepth", fp.screen.colorDepth);
    defineGet(window, "devicePixelRatio", fp.devicePixelRatio);
  } catch (e) {}

  try {
    if (navigator.connection) {
      defineGet(navigator.connection, "rtt", 50 + (fp.noiseSeed % 50));
      defineGet(navigator.connection, "downlink", 10);
      defineGet(navigator.connection, "effectiveType", "4g");
    }
  } catch (e) {}

  try {
    const mk = (arr) => { arr.item = (i) => arr[i]; arr.namedItem = (n) => arr.find((x) => x.name === n) || null; return arr; };
    const pdfPlugins = mk([
      { name: "PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" },
      { name: "Chrome PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" },
      { name: "Chromium PDF Viewer", filename: "internal-pdf-viewer", description: "Portable Document Format" },
    ]);
    const mimes = mk([
      { type: "application/pdf", suffixes: "pdf", description: "Portable Document Format" },
      { type: "application/x-pdf", suffixes: "pdf", description: "Portable Document Format" },
    ]);
    defineGet(navigator, "plugins", pdfPlugins);
    defineGet(navigator, "mimeTypes", mimes);
  } catch (e) {}

  const patchGL = (proto) => {
    if (!proto || !proto.getParameter) return;
    const orig = proto.getParameter;
    const patched = function (p) {
      if (p === 37445) return fp.webglVendor;
      if (p === 37446) return fp.webglRenderer;
      return orig.call(this, p);
    };
    markNative(patched, "getParameter");
    proto.getParameter = patched;
  };
  if (typeof WebGLRenderingContext !== "undefined") patchGL(WebGLRenderingContext.prototype);
  if (typeof WebGL2RenderingContext !== "undefined") patchGL(WebGL2RenderingContext.prototype);

  let seed = fp.noiseSeed >>> 0;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
  const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
  const patchedToDataURL = function (...args) {
    try {
      const ctx = this.getContext("2d");
      if (ctx && this.width && this.height) {
        const img = ctx.getImageData(0, 0, this.width, this.height);
        for (let i = 0; i < img.data.length; i += 4) {
          if (rnd() < 0.02) img.data[i] = img.data[i] ^ 1;
        }
        ctx.putImageData(img, 0, 0);
      }
    } catch (e) {}
    return origToDataURL.apply(this, args);
  };
  markNative(patchedToDataURL, "toDataURL");
  HTMLCanvasElement.prototype.toDataURL = patchedToDataURL;

  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (AC && AC.prototype && typeof AnalyserNode !== "undefined") {
      const origGetFloat = AnalyserNode.prototype.getFloatFrequencyData;
      const patchedGF = function (arr) {
        origGetFloat.call(this, arr);
        for (let i = 0; i < arr.length; i++) arr[i] += (rnd() - 0.5) * 1e-4;
      };
      markNative(patchedGF, "getFloatFrequencyData");
      AnalyserNode.prototype.getFloatFrequencyData = patchedGF;
    }
  } catch (e) {}

  if (!window.chrome) {
    window.chrome = { runtime: {}, loadTimes: function () {}, csi: function () {}, app: { isInstalled: false } };
  }

  try {
    const perms = navigator.permissions;
    const origQuery = perms && perms.query;
    if (origQuery) {
      const patchedQuery = function (params) {
        if (params && params.name === "notifications")
          return Promise.resolve({ state: Notification.permission, onchange: null });
        return origQuery.call(perms, params);
      };
      markNative(patchedQuery, "query");
      perms.query = patchedQuery;
    }
  } catch (e) {}
})();
"""


# ══════════════════════════════════════════════════════════════════════════
# ③ 提交闸门 —— 1:1 移植 provider/throttle.js
# ══════════════════════════════════════════════════════════════════════════
class SubmitThrottle:
    """全局共享的提交闸门(原版 throttle.js)。

    原版注释说明了为什么必须有这一层: 豆包VIP通道一任务一页面, 每个页面的页内计时器
    互相看不见 —— 多个身份会在同一秒内一起发给豆包, 这正是最容易触发风控的行为。

    原版踩过的坑也照抄: 用 promise 链尾接串行化会让并发等待者各自推进时间,
    实际间隔被缩短(实测本该 5000ms 变成 4800ms)。这里用显式锁。
    """

    def __init__(self, interval_ms: int = SUBMIT_INTERVAL_MS):
        self.interval_ms = int(interval_ms) if interval_ms > 0 else SUBMIT_INTERVAL_MS
        self._last_at = None
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._waiting = 0
        self._stopped = False

    def _remaining(self) -> float:
        """距离下次可提交的剩余秒数。"""
        if self._last_at is None:
            return 0.0
        gap = time.monotonic() - self._last_at          # 秒
        if gap != gap:                                  # NaN
            return 0.0
        return max(0.0, (self.interval_ms / 1000.0) - gap)

    def acquire(self) -> bool:
        """排队取得一次提交许可。False = 闸门已停(队列暂停)。"""
        with self._cond:
            if self._stopped:
                return False
            self._waiting += 1
            try:
                while True:
                    if self._stopped:
                        return False
                    rem = self._remaining()
                    if rem <= 0:
                        break
                    self._cond.wait(min(rem, 0.1))
                self._last_at = time.monotonic()
                return True
            finally:
                self._waiting -= 1

    def stop(self):
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    def start(self):
        with self._cond:
            self._stopped = False
            self._cond.notify_all()

    def reset(self):
        with self._cond:
            self._last_at = None

    def pending(self) -> int:
        with self._cond:
            return self._waiting


# 全局: 提交闸门 + 开身份串行锁
# 原版 _runGuests 是完全串行的(一条任务跑完再下一条), 因为每个任务都要开窗口。
# 这里用同一把锁把"开身份 → 备素材 → 提交"整段串起来, 轮询阶段不持锁。
_THROTTLE = SubmitThrottle()
_IDENTITY_LOCK = threading.Lock()

# ══════════════════════════════════════════════════════════════════════════
# ④ 页面内 fetch 片段(所有 JSON 请求的唯一出口)
# ══════════════════════════════════════════════════════════════════════════
# 原版 doubao-api.js 的所有请求都在页面上下文里 fetch —— 请求因此天然带着
# 该身份的 cookie / UA / Origin / Referer / TLS 指纹。这是风控最在意的维度,
# 不能改成 Python requests 直连, 所以这里照搬。
# 超时在 JS 里用 AbortController 做(原版 doubao-api.js 就是这么写的)。
# 不能靠 page.evaluate(timeout=) —— Playwright 1.47 的 evaluate() 没有这个参数。
_JS_POST_JSON = """async (a) => {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), a.timeoutMs || 30000);
  try {
    const r = await fetch(a.url, {
      method: 'POST', credentials: a.credentials || 'include',
      headers: a.headers || { 'content-type': 'application/json' },
      body: JSON.stringify(a.body),
      signal: controller.signal
    });
    let data = null;
    try { data = await r.json(); } catch (_) {}
    return { status: r.status, data: data };
  } finally { clearTimeout(timer); }
}"""

_JS_GET_JSON = """async (a) => {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), a.timeoutMs || 30000);
  try {
    const r = await fetch(a.url, {
      method: 'GET', credentials: a.credentials || 'include',
      headers: a.headers || {},
      signal: controller.signal
    });
    let data = null;
    try { data = await r.json(); } catch (_) {}
    return { status: r.status, data: data };
  } finally { clearTimeout(timer); }
}"""

# 读页面身份(localStorage / cookie), 原版 common() 的数据来源
_JS_IDENTITY = """() => {
  const readStore = (key) => { try { return JSON.parse(localStorage.getItem(key) || '{}'); } catch (e) { return {}; } };
  const readCookie = (name) => {
    const parts = String(document.cookie || '').split(';');
    for (let i = 0; i < parts.length; i += 1) {
      const item = parts[i];
      const eq = item.indexOf('=');
      if (eq < 0) continue;
      if (item.slice(0, eq).trim() !== name) continue;
      const raw = item.slice(eq + 1).trim();
      try { return decodeURIComponent(raw); } catch (e2) { return raw; }
    }
    return '';
  };
  const device = readStore('samantha_web_web_id');
  const tea = readStore('__tea_cache_tokens_497858');
  const fp = readCookie('s_v_web_id');
  let region = '';
  const names = ['flow_user_country', 'store-country-code'];
  for (let i = 0; i < names.length; i += 1) {
    const v = readCookie(names[i]).trim().toUpperCase();
    if (/^[A-Z]{2}$/.test(v)) { region = v; break; }
  }
  return {
    fingerprint: fp,
    hasWebId: !!device.web_id,
    hasTeaId: !!(tea.user_unique_id || tea.web_id),
    webId: String(tea.web_id || tea.user_unique_id || ''),
    teaUuid: String(tea.user_unique_id || tea.web_id || ''),
    deviceId: String(device.web_id || ''),
    region: region,
    pageHasFp: !!window.__s_v_web_id
  };
}"""

# 探针: 原版 guest.js 判"这个身份准备好了没"
_JS_PROBE = """() => ({
  fingerprint: !!(window.__s_v_web_id || String(document.cookie || '').indexOf('s_v_web_id') >= 0),
  hasWebId: !!window.__web_id,
  hasTeaId: !!window.__tea_id
})"""


def _qs(params: dict) -> str:
    from urllib.parse import urlencode
    return urlencode(params)


# ══════════════════════════════════════════════════════════════════════════
# ⑤ AWS4 签名 —— 1:1 移植 doubao-api.js 的 signVolc
# ══════════════════════════════════════════════════════════════════════════
def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def sign_volc(method: str, url: str, amz_date: str, cred: dict,
              payload_hash: str = '') -> str:
    """火山引擎 imagex 的 AWS4-HMAC-SHA256 签名(原版 signVolc 逐字移植)。

    与 fsg/upload.py 的 sign_request 有三处不同, 不能混用:
      · service = 'imagex'(fsg 那份是 'tos')
      · 不签 Host 头(原版只签 x-amz-date / x-amz-security-token / x-amz-content-sha256)
      · canonical query 要按 key 排序
    """
    from urllib.parse import urlparse, parse_qsl
    parsed = urlparse(url)
    raw_q = parsed.query
    canonical_query = '&'.join(sorted(raw_q.split('&'))) if raw_q else ''
    amz_headers = {'x-amz-date': amz_date,
                   'x-amz-security-token': cred.get('session_token', '')}
    if payload_hash:
        amz_headers['x-amz-content-sha256'] = payload_hash
    keys = sorted(amz_headers.keys())
    # 每个 header 一行, 末尾再补一个换行(原版 map(...).join('\n') + '\n')
    canonical_headers = '\n'.join('%s:%s' % (k, amz_headers[k]) for k in keys) + '\n'
    signed_headers = ';'.join(keys)
    body_hash = payload_hash or _sha256_hex(b'')
    canonical_request = '\n'.join([method, parsed.path, canonical_query,
                                   canonical_headers, signed_headers, body_hash])
    scope = '%s/%s/%s/aws4_request' % (amz_date[:8], VOLC_REGION, VOLC_SERVICE)
    string_to_sign = '\n'.join(['AWS4-HMAC-SHA256', amz_date, scope,
                                _sha256_hex(canonical_request.encode('utf-8'))])
    key = _hmac(('AWS4' + cred.get('secret_key', '')).encode('utf-8'), amz_date[:8])
    key = _hmac(key, VOLC_REGION)
    key = _hmac(key, VOLC_SERVICE)
    key = _hmac(key, 'aws4_request')
    signature = hmac.new(key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    return ('AWS4-HMAC-SHA256 Credential=%s/%s, SignedHeaders=%s, Signature=%s'
            % (cred.get('access_key', ''), scope, signed_headers, signature))


def _amz_date_now() -> str:
    return time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())


def _crc32_hex(data: bytes) -> str:
    import zlib
    return '%08x' % (zlib.crc32(data) & 0xFFFFFFFF)


# ══════════════════════════════════════════════════════════════════════════
# ⑥ 游客会话
# ══════════════════════════════════════════════════════════════════════════
# 命中这些码 = 这个出口 IP 被豆包判为"访问频繁"/风控, 换个 IP 重试就有戏
RETRYABLE_CODES = (710012002, 710012000, 710022002, 710022004)
RETRYABLE_MSG = ('访问频繁', '系统错误', '用户不合法', 'frequent')


def is_retryable_error(text: str) -> bool:
    """判断这个失败是不是"换个出口 IP 可能就好"的风控类错误。"""
    t = str(text or '')
    if any(('code=%s' % c) in t or ('code":%s' % c) in t for c in RETRYABLE_CODES):
        return True
    return any(k in t for k in RETRYABLE_MSG)


def _proxy_for_launch(proxy: dict) -> dict:
    """把代理池的一行转成 Playwright launch(proxy=...) 的形状。"""
    if not proxy:
        return {}
    host = str(proxy.get('host') or '').strip()
    port = int(proxy.get('port') or 0)
    if not host or not port:
        return {}
    scheme = str(proxy.get('scheme') or 'http').strip() or 'http'
    out = {'server': '%s://%s:%d' % (scheme, host, port)}
    user = str(proxy.get('username') or '').strip()
    if user:
        out['username'] = user
        out['password'] = str(proxy.get('password') or '')
    return out


def pick_proxy(enabled: bool = True) -> dict:
    """从本项目自带的代理池取一个代理(复用 fsg/proxy.py, 不新增依赖)。

    池子空 → 返回 {} → 直连(和以前一样)。
    """
    if not enabled:
        return {}
    try:
        from ..fsg import proxy as fsg_proxy
        now = int(time.time())
        rows = fsg_proxy.pick_from_pool()
        # pick_from_pool 只按 fail_count 挑, 不保证 host/port 有值、也没排过期
        # —— 池子里混着空壳/过期条目时, 直接拿来用会白跑一次(连接失败)。
        for row in [rows] if rows else []:
            if not row or not str(row.get('host') or '').strip():
                continue
            if not int(row.get('port') or 0):
                continue
            exp = int(row.get('expire_at') or 0)
            if exp and exp < now:
                continue
            return dict(row)
        return {}
    except Exception as e:  # noqa: BLE001 代理池不可用不该挡任务
        log('豆包VIP身份: 取代理失败(直连): %s' % e)
        return {}


def mark_proxy(proxy: dict, ok: bool):
    """代理用完记账(失败累计 3 次会被池子淘汰)。"""
    if not proxy or not proxy.get('id'):
        return
    try:
        from ..fsg import proxy as fsg_proxy
        if ok:
            fsg_proxy.mark_ok(int(proxy['id']))
        else:
            fsg_proxy.mark_failed(int(proxy['id']))
    except Exception:  # noqa: BLE001
        pass


def _sweep_stale_profiles(root: str, max_age_s: int = 3600):
    """清掉上次崩溃残留的豆包VIP profile。

    正常路径 close() 会删掉; 只有进程被强杀才会留下。Chrome profile 一个几十 MB,
    攒多了吃磁盘 —— 所以开新身份前顺手扫一遍 1 小时前的残留。
    """
    import shutil
    try:
        if not os.path.isdir(root):
            return
        now = time.time()
        for name in os.listdir(root):
            if not name.startswith('guest-'):
                continue
            p = os.path.join(root, name)
            try:
                if now - os.path.getmtime(p) < max_age_s:
                    continue
                shutil.rmtree(p, ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001 清理失败不影响任务
        pass


class GuestSession:
    """一个豆包VIP身份 = 一个全新浏览器 context(原版 createGuest 的等价物)。

    生命周期与原版一致:
      open()  → 起浏览器 → 注入指纹 → 访问豆包 → 等 s_v_web_id
      close() → 销毁 context + 浏览器 + 删临时 profile(cookie 一个字节都不留)
    """

    def __init__(self, on_progress=None, proxy=None):
        self.on_progress = on_progress
        # proxy: {'host','port','username','password','scheme'} 或 None
        # 每个游客身份配一个独立出口 IP —— 豆包对同 IP 批量注册访客会判
        # 「当前服务访问频繁」(710022002), 光换 cookie/换指纹没用, 必须换 IP。
        self.proxy = proxy or None
        self.fp = make_fingerprint()
        self.id = str(uuid.uuid4())
        self._pw = None
        self._browser = None
        self._ctx = None
        self._page = None
        self._profile_dir = ''
        self.identity = {}
        self._cookie_header = ''

    # ── 生命周期 ──
    def open(self):
        """起身份。拿不到 s_v_web_id 就抛错(绝不硬闯, 原版铁律 4)。

        可见窗口(屏外)拿不到指纹时, 自动改用无头模式再试一次 ——
        某些机器上屏外窗口根本不渲染页面(事件循环被降频), 无头反而能跑通。
        """
        try:
            return self._open_once(headless=False)
        except GuestError as e:
            if '未取得 s_v_web_id' not in str(e):
                raise
            log('豆包VIP身份: 可见窗口没拿到指纹, 改用无头模式重试一次')
            self.close()
            try:
                return self._open_once(headless=True)
            except GuestError:
                raise

    def _open_once(self, headless: bool = False):
        from playwright.sync_api import sync_playwright
        from ..fsg import tools as fsg_tools

        exe = fsg_tools.find_chrome()
        self._profile_dir = os.path.join(paths.data_dir('guest'),
                                         'guest-%s' % self.id)
        _sweep_stale_profiles(os.path.dirname(self._profile_dir))
        os.makedirs(self._profile_dir, exist_ok=True)
        try:
            self._pw = sync_playwright().start()
            # 原版是"可见但屏外透明"; 这里用 window-position 挪到屏外实现同样效果
            args = [
                '--disable-blink-features=AutomationControlled',
                '--disable-infobars',
                '--no-first-run',
                '--no-default-browser-check',
                '--window-position=-32000,-32000',
            ]
            launch_kw = {}
            px = _proxy_for_launch(self.proxy)
            if px:
                launch_kw['proxy'] = px
                log('豆包VIP身份: 走代理 %s' % px.get('server'))
            self._browser = self._pw.chromium.launch(
                executable_path=exe or None,
                headless=headless,
                args=args,
                **launch_kw,
            )
            ctx = self._browser.new_context(
                user_agent=self.fp['userAgent'],
                locale=self.fp['locale'],
                timezone_id=self.fp['timezoneId'],
                viewport={'width': self.fp['viewport']['width'],
                          'height': self.fp['viewport']['height']},
                device_scale_factor=self.fp['devicePixelRatio'],
            )
            self._ctx = ctx
            # 铁律 3: 注入早于页面脚本
            ctx.add_init_script(ANTI_DETECT_JS.replace('__FINGERPRINT__',
                                                       json.dumps(self.fp)))
            self._page = ctx.new_page()
            # UA-CH 高熵字段(原版 CDP Network.setUserAgentOverride)
            try:
                cdp = ctx.new_cdp_session(self._page)
                cdp.send('Network.setUserAgentOverride', {
                    'userAgent': self.fp['userAgent'],
                    'acceptLanguage': ','.join(self.fp['languages']),
                    'platform': self.fp['platform'],
                    'userAgentMetadata': {
                        'brands': self.fp['uaChBrands'],
                        'fullVersion': '%s.0.0.0' % self.fp['chromeMajor'],
                        'platform': self.fp['uaPlatform'],
                        'platformVersion': ('10.15.7' if self.fp['uaPlatform'] == 'macOS'
                                             else '10.0.0'),
                        'architecture': 'x86', 'model': '', 'mobile': False,
                        'bitness': '64', 'wow64': False,
                    },
                })
            except Exception as e:  # noqa: BLE001 CDP 不支持就退回 UA 头(不影响提交)
                log('豆包VIP身份: UA-CH 覆写失败(忽略): %s' % e)

            self._page.goto(CHAT_URL, wait_until='domcontentloaded', timeout=45000)
            try:
                self._wait_ready()
            except GuestError:
                # /chat/ 是 SPA, 某些网络环境里它不种访客 cookie; 换根地址再试一次
                log('豆包VIP身份: /chat/ 没拿到指纹, 换根地址重试')
                try:
                    self._page.goto(ROOT_URL, wait_until='domcontentloaded', timeout=30000)
                    self._wait_ready(timeout_s=12.0)
                except GuestError:
                    raise
            self._read_identity()
            if not self.identity.get('fingerprint'):
                raise GuestError('豆包VIP会话初始化超时, 未取得 s_v_web_id, 本次不提交\n%s'
                                 % self._diagnose())
            self._cookie_header = self._read_cookie_header()
            log('豆包VIP身份就绪: %s (fp=%s… device_id=%s web_id=%s… tea=%s…)'
                % (self.id[:8], (self.identity.get('fingerprint') or '')[:10],
                   (self.identity.get('deviceId') or '(空)')[:12],
                   (self.identity.get('webId') or '(空)')[:10],
                   (self.identity.get('teaUuid') or '(空)')[:10]))
            return self
        except GuestError:
            self.close()
            raise
        except Exception as e:  # noqa: BLE001
            self.close()
            raise GuestError('豆包VIP身份创建失败: %s' % e)

    def _cookie_names(self) -> list:
        """浏览器上下文里已有的 cookie 名(不靠页面 JS, HttpOnly 也看得见)。"""
        try:
            return sorted({str(c.get('name')) for c in (self._ctx.cookies() or [])
                           if c.get('name')})
        except Exception:  # noqa: BLE001
            return []

    def _has_fingerprint_cookie(self) -> bool:
        """s_v_web_id 是否已经在 cookie 里。

        原版只看 document.cookie, 拿不到 HttpOnly 的。豆包要是把访客 cookie 设成
        HttpOnly, 原版就永远拿不到 —— 这里用浏览器上下文直接查, 多一条路。
        """
        try:
            for c in (self._ctx.cookies() or []):
                if str(c.get('name') or '') == 's_v_web_id' and c.get('value'):
                    return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _diagnose(self) -> str:
        """拿不到 s_v_web_id 时的现场快照(报错要能自证, 不然没法排障)。"""
        info = {'url': '', 'title': '', 'cookies': [], 'body': '', 'js': {}}
        try:
            info['url'] = str(self._page.url or '')
        except Exception:  # noqa: BLE001
            pass
        try:
            info['title'] = str(self._page.title() or '')
        except Exception:  # noqa: BLE001
            pass
        info['cookies'] = self._cookie_names()
        try:
            body = self._page.evaluate(
                "() => (document.body && document.body.innerText || '').slice(0, 400)")
            info['body'] = str(body or '').replace('\n', ' ').strip()
        except Exception:  # noqa: BLE001
            pass
        try:
            info['js'] = self._page.evaluate(_JS_PROBE) or {}
        except Exception:  # noqa: BLE001
            pass
        # 截图留证(失败时用户能直接看到屏幕上是什么)
        shot = ''
        try:
            d = paths.data_dir('guest_logs')
            shot = os.path.join(d, 'guest-%s.png' % self.id[:8])
            self._page.screenshot(path=shot)
        except Exception:  # noqa: BLE001
            shot = ''
        # 常见拦路页关键词
        hint = ''
        blob = (info['title'] + ' ' + info['body']).lower()
        for kw, txt in (('验证', '豆包要求人机验证'),
                        ('captcha', '豆包要求人机验证'),
                        ('网络环境较差', '豆包提示网络环境较差(换网络/关代理)'),
                        ('网络环境不佳', '豆包提示网络环境不佳'),
                        ('更换网络', '豆包提示更换网络'),
                        ('登录', '豆包要求登录'),
                        ('安全验证', '豆包安全验证')):
            if kw.lower() in blob:
                hint = txt
                break
        lines = ['  诊断: url=%s' % (info['url'] or '(空)'),
                 '        title=%s' % (info['title'] or '(空)'),
                 '        cookie=%s' % (','.join(info['cookies'][:14]) or '(无)'),
                 '        js探针=%s' % json.dumps(info['js'], ensure_ascii=False),
                 '        页面文字=%s' % (info['body'][:160] or '(空)')]
        if hint:
            lines.append('        判定=%s' % hint)
        if shot:
            lines.append('        截图=%s' % shot)
        return '\n'.join(lines)

    def _wait_ready(self, timeout_s: float = None):
        """铁律 4: 必须真实取得 s_v_web_id。30 秒内轮询, 期间允许 reload 一次。

        两条取指纹的路: 页面里的 window.__s_v_web_id / document.cookie(原版),
        以及浏览器上下文的 cookie 表(兜 HttpOnly)。任一命中即算就绪。
        """
        limit = float(timeout_s if timeout_s else INIT_TIMEOUT_MS / 1000.0)
        started = time.monotonic()
        deadline = started + limit
        reloaded = False
        last_log = 0.0
        while True:
            probe = None
            try:
                probe = self._page.evaluate(_JS_PROBE)
            except Exception:  # noqa: BLE001 页面正在导航, 下一拍再试
                probe = None
            # 原版铁律 4: 指纹 + web_id/tea_id 都要有才算就绪
            # (光有 s_v_web_id 不够, 查询侧的 web_id/tea_id 缺了会被认成非本人会话)
            if probe and probe.get('fingerprint') \
                    and (probe.get('hasWebId') or probe.get('hasTeaId')):
                return
            if self._has_fingerprint_cookie() and self._identity_ready():
                return
            now = time.monotonic()
            if now - last_log >= 4.0:
                last_log = now
                log('豆包VIP身份等待 s_v_web_id: %.0fs/%.0fs url=%s cookie=%s'
                    % (now - started, limit,
                       (self._page.url or '')[:80] if self._page else '',
                       ','.join(self._cookie_names()[:10]) or '(无)'))
            if now >= deadline:
                raise GuestError('豆包VIP会话初始化超时, 未取得 s_v_web_id, 本次不提交\n%s'
                                 % self._diagnose())
            # reload 别太早: 首次加载可能正在种 cookie, 立刻刷会把种到一半的会话冲掉
            if (not probe or not probe.get('fingerprint')) and not reloaded \
                    and (now - started) >= 3.0 \
                    and now < deadline - RELOAD_DEADLINE_MS / 1000.0:
                reloaded = True
                log('豆包VIP身份: 未见 s_v_web_id, 刷新一次重试')
                try:
                    self._page.reload(wait_until='domcontentloaded', timeout=30000)
                except Exception:  # noqa: BLE001 刷新失败不致命, 继续轮询
                    pass
            time.sleep(PROBE_INTERVAL_MS / 1000.0)

    def _read_identity(self):
        """读页面里的身份字段(原版 common() 的数据源)。

        读失败时**保留上一次的值** —— 页面正在导航时 evaluate 会抛, 那时若把
        identity 清空, 紧接着构造的 query 会带上空的 device_id/web_id, 豆包就回
        「系统错误」。宁可沿用旧值, 也不要凭空造一个空身份。
        """
        try:
            got = self._page.evaluate(_JS_IDENTITY) or {}
        except Exception as e:  # noqa: BLE001
            log('豆包VIP身份: 读取身份字段失败(沿用旧值): %s' % e)
            return
        if got:
            self.identity = got

    def _identity_ready(self) -> bool:
        """身份字段是否齐了(device_id / web_id / tea_uuid 至少有一个, 且指纹在)。

        豆包把这些字段分几处异步写: s_v_web_id 在 cookie, device_id 在
        localStorage.samantha_web_web_id, web_id/tea_uuid 在
        localStorage.__tea_cache_tokens_497858。少哪一样, 请求都会被判成
        「非本会话」→ 豆包回「系统错误」。
        """
        self._read_identity()
        ident = self.identity or {}
        # 三个都要有: query 里 device_id / web_id / tea_uuid 缺一个, 豆包就判
        # 「用户不合法」(实测 710012000) 或直接回「系统错误」。不能有 or 糊弄。
        return bool(ident.get('fingerprint')) \
            and bool(ident.get('deviceId')) \
            and bool(ident.get('webId') or ident.get('teaUuid'))

    def _read_cookie_header(self) -> str:
        try:
            cookies = self._ctx.cookies()
        except Exception:  # noqa: BLE001
            return ''
        return '; '.join('%s=%s' % (c.get('name'), c.get('value'))
                         for c in cookies or [] if c.get('name'))

    def close(self):
        """销毁身份: 关浏览器 + 删临时 profile(原版 close() 的等价物)。"""
        for closer in (self._ctx, self._browser):
            try:
                if closer is not None:
                    closer.close()
            except Exception:  # noqa: BLE001 关不掉也不抛
                pass
        self._ctx = None
        self._browser = None
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self._pw = None
        try:
            if self._profile_dir and os.path.isdir(self._profile_dir):
                import shutil
                shutil.rmtree(self._profile_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()
        return False

    # ── 请求出口 ──
    def query_params(self) -> dict:
        """原版 common() 的公共 query(逐字)。

        ⚠ **必须实时读**, 不能用启动时缓存的那份 —— 原版 common() 每次请求都现读
        localStorage / cookie。豆包页面是异步写的: s_v_web_id 可能先到,
        而 localStorage 里的 samantha_web_web_id(device_id)、__tea_cache_tokens(web_id)
        要晚几百毫秒才落盘。缓存住早期那份 → query 里 device_id 是空的
        → 豆包回「系统错误」(实测踩过)。
        """
        self._read_identity()
        ident = self.identity or {}
        region = (ident.get('region') or 'CN').upper()
        if not re.match(r'^[A-Z]{2}$', region or ''):
            region = 'CN'
        q = {
            'version_code': VERSION_CODE, 'language': 'zh',
            'device_platform': 'web', 'doubao_device_platform': 'web',
            'aid': AID, 'real_aid': AID, 'pkg_type': 'release_version',
            'device_id': ident.get('deviceId') or '',
            'pc_version': PC_VERSION, 'doubao_pc_version': PC_VERSION,
            'web_id': ident.get('webId') or '',
            'tea_uuid': ident.get('teaUuid') or '',
            'region': region, 'sys_region': region,
            'samantha_web': '1', 'web_platform': 'browser',
            'web_tab_id': str(uuid.uuid4()),
            'use-olympus-account': '1',
        }
        fp = ident.get('fingerprint') or ''
        if fp:
            q['fp'] = fp
        return q

    def post_json(self, path: str, body: dict, timeout_ms: int = 30000,
                  headers: dict = None) -> dict:
        """在页面上下文里 POST(唯一出口)。返回 {status, data}。"""
        url = path if path.startswith('http') else ORIGIN + path
        try:
            return self._page.evaluate(
                _JS_POST_JSON,
                {'url': url, 'body': body, 'headers': headers or None,
                 'timeoutMs': int(timeout_ms or 30000)})
        except Exception as e:  # noqa: BLE001
            raise GuestError('请求 %s 失败: %s' % (path, e))

    def get_json(self, url: str, timeout_ms: int = 30000,
                 headers: dict = None) -> dict:
        try:
            return self._page.evaluate(
                _JS_GET_JSON,
                {'url': url, 'headers': headers or None,
                 'timeoutMs': int(timeout_ms or 30000)})
        except Exception as e:  # noqa: BLE001
            raise GuestError('请求 %s 失败: %s' % (url.split('?')[0], e))

    def cookie_header_str(self) -> str:
        return self._cookie_header or ''

# ══════════════════════════════════════════════════════════════════════════
# ⑦ 参考图上传 —— 1:1 移植 doubao-api.js 的 upload()
# ══════════════════════════════════════════════════════════════════════════
def _ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower() or '.png'


def upload_reference(sess: GuestSession, path: str, on_progress=None,
                      data: bytes = None) -> dict:
    """走完 prepare → apply → put → commit → pre_handle, 返回 attachments 用的附件。

    返回 {uri, width, height, identifier, pre_generate_id}
    原版注释强调: identifier 与 pre_generate_id 必须一起带进提交请求,
    缺任何一个豆包都无法把附件和已上传的图关联起来(表现为"加了参考图就生成失败")。
    """
    if not path or not os.path.isfile(path):
        raise GuestError('参考图不存在: %s' % (path or '(未选择)'))
    if data is None:
        with open(path, 'rb') as f:
            data = f.read()
    if not data:
        raise GuestError('参考图「%s」是空文件' % os.path.basename(path))
    if len(data) > MAX_IMG_BYTES:
        raise GuestError('参考图「%s」%.1fMB, 超过 %dMB 上限'
                         % (os.path.basename(path), len(data) / 1048576.0,
                            MAX_IMG_BYTES // 1048576))
    ext = _ext_of(path)
    mime = MIME_BY_EXT.get(ext, 'image/png')
    size = len(data)
    identifier = str(uuid.uuid4())
    local_message_id = str(uuid.uuid4())

    # ① prepare_upload —— 拿 service_id 与临时 AK/SK/ST
    q = sess.query_params()
    q['msToken'] = ''
    ret = sess.post_json('/alice/resource/prepare_upload?' + _qs(q),
                          {'tenant_id': '5', 'scene_id': UPLOAD_SCENE_ID,
                           'resource_type': UPLOAD_RESOURCE_TYPE})
    if ret.get('status') != 200 or (ret.get('data') or {}).get('code') != 0:
        raise GuestError('prepare_upload 失败: %s'
                         % ((ret.get('data') or {}).get('msg') or ret.get('status')))
    pdata = (ret.get('data') or {}).get('data') or {}
    service_id = pdata.get('service_id')
    if not service_id:
        raise GuestError('prepare_upload 返回里没有 service_id')
    cred = pdata.get('upload_auth_token') or {}
    if not (cred.get('access_key') and cred.get('secret_key') and cred.get('session_token')):
        raise GuestError('prepare_upload 没给出可用的 upload_auth_token')
    api_host = pdata.get('upload_host') or ''

    # ② ApplyImageUpload —— 原版先试同源 /top/v1, 失败再试直连 api_host
    #    (两条路由都要带 AWS4 签名头; 'top' 路由还要并入 common() 的公共 query)
    apply_json = None
    apply_route = ''
    failures = []
    for label in ('top', 'direct'):
        if label == 'direct' and not api_host:
            continue
        pairs = [('Action', 'ApplyImageUpload'), ('Version', '2018-08-01'),
                 ('ServiceId', service_id), ('NeedFallback', 'true'),
                 ('FileSize', str(size)), ('FileExtension', ext),
                 ('s', _rand_token())]
        if label == 'top':
            url = ORIGIN + '/top/v1?' + _qs(_merge_common(pairs, sess.query_params()))
            ret = sess.get_json(url, headers=_signed_headers(cred, 'GET', url))
        else:
            url = 'https://%s/?%s' % (api_host, _qs(dict(pairs)))
            ret = _direct_req('GET', url, cred, None, None, sess)
        if ret.get('status') == 200 and (ret.get('data') or {}).get('Result'):
            apply_json = ret['data']
            apply_route = label
            break
        failures.append('%s: HTTP %s' % (label, ret.get('status')))
    if not apply_json:
        raise GuestError('ApplyImageUpload 失败: %s (host=%s)'
                         % (' | '.join(failures), api_host or '(空)'))

    result = apply_json.get('Result') or {}
    upload_address = result.get('UploadAddress') or {}
    stores = upload_address.get('StoreInfos') or []
    store = stores[0] if stores else None
    if not store:
        raise GuestError('ApplyImageUpload missing StoreInfos')
    inner = ((result.get('InnerUploadAddress') or {}).get('UploadNodes') or [{}])[0]
    hosts = upload_address.get('UploadHosts') or []
    upload_host = (hosts[0] if hosts else None) or inner.get('UploadHost')
    if not upload_host:
        raise GuestError('ApplyImageUpload missing UploadHost')
    store_uri = store.get('StoreUri') or ''
    auth = store.get('Auth') or ''
    session_key = upload_address.get('SessionKey') or ''

    # ③ 二进制直传(原版在页面里 fetch; 这里用 requests 直连 upload_host)
    _put_binary(upload_host, store_uri, auth, data, mime)

    # ④ CommitImageUpload —— body 必须是 {"SessionKey": ...}, 并带 AWS4 签名
    commit_pairs = [('Action', 'CommitImageUpload'), ('Version', '2018-08-01'),
                    ('ServiceId', service_id)]
    commit_body = json.dumps({'SessionKey': session_key}, separators=(',', ':'))
    payload_hash = _sha256_hex(commit_body.encode('utf-8'))
    if apply_route == 'top':
        commit_url = ORIGIN + '/top/v1?' + _qs(_merge_common(commit_pairs,
                                                             sess.query_params()))
        ret = sess.post_json(commit_url, json.loads(commit_body), timeout_ms=60000,
                             headers=_signed_headers(cred, 'POST', commit_url,
                                                     payload_hash,
                                                     content_type='application/json'))
    else:
        commit_url = 'https://%s/?%s' % (api_host, _qs(dict(commit_pairs)))
        ret = _direct_req('POST', commit_url, cred, commit_body, payload_hash, sess)
    cdata = ret.get('data') or {}
    if ret.get('status') != 200 or not cdata.get('Result'):
        raise GuestError('CommitImageUpload 失败: HTTP %s' % ret.get('status'))
    plugin = ((cdata['Result'].get('PluginResult') or [{}])[0]) or {}
    results = (cdata['Result'].get('Results') or [{}])[0] or {}
    uri = results.get('Uri') or plugin.get('ImageUri') or store_uri
    width = plugin.get('ImageWidth')
    height = plugin.get('ImageHeight')

    # ⑤ pre_handle_v2_without_conv —— 拿 pre_generate_id(附件必需)
    pre_q = sess.query_params()
    uplink_entity = {
        'entity_type': 2,
        'entity_content': {'image': {'key': uri}},
        'identifier': identifier,
    }
    ret = sess.post_json('/alice/message/pre_handle_v2_without_conv?' + _qs(pre_q),
                          {'uplink_entity': uplink_entity, 'bot_id': BOT_ID,
                           'local_message_id': local_message_id})
    pj = ret.get('data') or {}
    if ret.get('status') != 200 or pj.get('code') != 0:
        raise GuestError('pre_handle 失败: %s' % (pj.get('msg') or ret.get('status')))
    pre_generate_id = ((pj.get('data') or {}).get('pre_generate_id')) or ''

    return {'uri': uri, 'width': width, 'height': height,
            'identifier': identifier, 'pre_generate_id': pre_generate_id}


def _merge_common(pairs, common_q: dict) -> dict:
    """'top' 路由要把 common() 的公共 query 并进去(原版 buildQuery 的 top 分支)。"""
    q = dict(pairs)
    for k, v in (common_q or {}).items():
        if k not in q:
            q[k] = v
    return q


def _signed_headers(cred: dict, method: str, url: str,
                    payload_hash: str = '', content_type: str = '') -> dict:
    """AWS4 签名头(原版 signVolc + 那几个 X-Amz-* 头)。"""
    amz_date = _amz_date_now()
    h = {'X-Amz-Date': amz_date,
         'x-amz-security-token': cred.get('session_token', ''),
         'Authorization': sign_volc(method, url, amz_date, cred, payload_hash)}
    if payload_hash:
        h['X-Amz-Content-Sha256'] = payload_hash
    if content_type:
        h['Content-Type'] = content_type
    return h


def _rand_token() -> str:
    import random
    return ''.join(random.choice('0123456789abcdefghijklmnopqrstuvwxyz')
                   for _ in range(10))


def _direct_req(method: str, url: str, cred: dict, body, payload_hash: str,
                sess: GuestSession) -> dict:
    """直连 api_host(原版的 'direct' 路由): 同样要带 AWS4 签名头。

    body 为 None → GET; 否则是已经序列化好的 JSON 字符串(签名算的就是它)。
    """
    headers = _signed_headers(cred, method, url, payload_hash,
                              content_type='application/json' if body else '')
    headers.update({
        'User-Agent': sess.fp['userAgent'],
        'Cookie': sess.cookie_header_str(),
        'Referer': ORIGIN + '/',
        'Origin': ORIGIN,
    })
    try:
        if method == 'GET':
            r = requests.get(url, headers=headers, timeout=60)
        else:
            r = requests.post(url, data=body.encode('utf-8'), headers=headers, timeout=60)
    except Exception as e:  # noqa: BLE001
        raise GuestError('直连请求失败: %s' % e)
    try:
        return {'status': r.status_code, 'data': r.json()}
    except Exception:  # noqa: BLE001
        return {'status': r.status_code, 'data': None}


def _put_binary(upload_host: str, store_uri: str, auth: str,
                data: bytes, mime: str) -> None:
    """二进制直传 upload_host(原版在页面里 POST/PUT 试两个候选)。"""
    candidates = ('https://%s/upload/v1/%s' % (upload_host, store_uri),
                  'https://%s/%s' % (upload_host, store_uri))
    last = ''
    # 原版顺序: 先 POST 再 PUT(两个候选地址 × 两种方法)
    for url in candidates:
        for method in ('POST', 'PUT'):
            try:
                r = requests.request(method, url, data=data, headers={
                    'Authorization': auth,
                    'Content-CRC32': _crc32_hex(data),
                    'Content-Type': mime,
                }, timeout=180)
                if r.status_code == 200:
                    return
                last = 'HTTP %d' % r.status_code
            except Exception as e:  # noqa: BLE001
                last = str(e)
    raise GuestError('图片二进制上传失败: %s' % last)


# ══════════════════════════════════════════════════════════════════════════
# ⑧ 提交 —— 1:1 移植 doubao-api.js 的 guest_canvas_submit
# ══════════════════════════════════════════════════════════════════════════
def build_operation(prompt: str, duration: int, ratio: str, attachments: list) -> dict:
    """构造 execute_request.operation(原版 payload.js buildCanvasPayload 的 operation 部分)。"""
    atts = []
    for img in attachments or []:
        picked = {}
        for key in ('uri', 'width', 'height', 'identifier', 'pre_generate_id'):
            if img.get(key) is not None:
                picked[key] = img[key]
        atts.append({'attachment_type': 1, 'image': picked})
    return {
        'canvas_type': CANVAS_TYPE,
        'generate_type': GENERATE_TYPE_INITIAL,
        'prompt': prompt,
        'attachments': atts,
        'use_model': GUEST_MODEL_KEY,
        'video_param': {'duration': int(duration), 'ratio': ratio},
    }


def _decision_of(body: dict) -> dict:
    """从响应里取 decision(原版 `data?.decision || data?.data?.decision`)。

    注意 data.data 在查询接口里是**数组**(records), JS 取 .decision 是 undefined,
    Python 直接 .get 会抛 AttributeError —— 必须按类型取。
    """
    if not isinstance(body, dict):
        return {}
    d = body.get('decision')
    if isinstance(d, dict):
        return d
    inner = body.get('data')
    if isinstance(inner, dict):
        d2 = inner.get('decision')
        if isinstance(d2, dict):
            return d2
    return {}


def submit_once(sess: GuestSession, request_id: str, operation: dict) -> dict:
    """提交一次(铁律 6: 只发一次, 永不自动重发)。

    豆包VIP通道不建画布, 画布标识是本地自洽的假 ID, 只用于协议层前后一致地定位记录。
    """
    body = {'exec_req': {'request_id': request_id, 'operation': operation},
            'canvas_id_str': ''}
    url = '/creativity/canvas/exec?' + _qs(sess.query_params())
    ret = sess.post_json(url, body, timeout_ms=60000)
    status = int(ret.get('status') or 0)
    data = ret.get('data') or {}
    code = data.get('code')
    decision = _decision_of(data)

    if status in BLOCKED_HTTP or code in BLOCKED_CODES or decision.get('type') == 'verify':
        raise GuestError('豆包要求人机验证或限流(code=%s, HTTP %s), 已停止本次提交'
                         % (code, status))
    if status < 200 or status >= 300 or code != 0:
        raise GuestError('豆包未接受生成请求: %s (code=%s HTTP=%s device_id=%s web_id=%s)'
                         % (data.get('msg') or '(无 msg)', code, status,
                            (sess.identity or {}).get('deviceId') or '(空)',
                            (sess.identity or {}).get('webId') or '(空)'))
    d = data.get('data') or {}
    if d.get('request_id') != request_id or not d.get('canvas_id') or not d.get('canvas_sub_id'):
        raise GuestError('画布回执标识不完整或不匹配, 不会自动重发')
    return {'request_id': d.get('request_id'),
            'canvas_id': str(d.get('canvas_id')),
            'canvas_sub_id': str(d.get('canvas_sub_id'))}


# ══════════════════════════════════════════════════════════════════════════
# ⑨ 查询 —— 1:1 移植 doubao-api.js 的 guest_canvas_get
# ══════════════════════════════════════════════════════════════════════════
def query_status(sess: GuestSession, canvas_id: str, request_id: str) -> dict:
    """查一次生成状态, 返回 {state, vid, url, width, height, duration, message}。"""
    url = '/creativity/canvas/query_records?' + _qs(sess.query_params())
    ret = sess.post_json(url, {'query_req': {'canvas_id': canvas_id}}, timeout_ms=45000)
    status = int(ret.get('status') or 0)
    data = ret.get('data') or {}
    code = data.get('code')
    decision = _decision_of(data)
    if status in BLOCKED_HTTP or code in BLOCKED_CODES or decision.get('type') == 'verify':
        raise GuestError('豆包要求人机验证, 已停止轮询')
    if status < 200 or status >= 300 or code != 0:
        raise GuestError('查询失败: HTTP %s code %s' % (status, code))
    records = data.get('data')
    if not isinstance(records, list):
        raise GuestError('查询返回结构异常')
    record = None
    for r in records:
        if request_id and r.get('request_id') == request_id:
            record = r
            break
    if record is None:
        for r in records:
            if str(r.get('canvas_id') or '') == str(canvas_id):
                record = r
                break
    if record is None:
        record = records[0] if records else None
    if not record:
        # 原版这里返回一个"还在生成"的占位快照(刚提交时服务端可能还没同步出记录)。
        # 这里区分两种情况: 刚提交几秒内 = 正常等待; 久了 = 身份已失效, 记录查不到。
        return {'state': 'missing', 'vid': '', 'url': '', 'width': 0, 'height': 0,
                'duration': 0, 'message': '查询不到该记录(可能身份已失效)'}

    task_status = int(record.get('task_status') or 0)
    art = (((record.get('result') or {}).get('artifacts') or [{}])[0] or {}).get('video') or {}
    attr = {}
    try:
        attr = json.loads((record.get('result') or {}).get('attributes', {})
                          .get('alice_canvas.video.v1', '{}') or '{}')
    except Exception:  # noqa: BLE001
        attr = {}
    vid = str(art.get('vid') or art.get('video_id') or attr.get('vid') or attr.get('video_id') or '')
    dl = str(art.get('download_url') or art.get('video_url') or art.get('play_url')
             or attr.get('download_url') or attr.get('video_url') or '')
    width = int(art.get('width') or attr.get('width') or 0)
    height = int(art.get('height') or attr.get('height') or 0)
    duration = int(art.get('duration') or attr.get('duration') or 0)
    succeeded = (task_status == 3 and bool(vid))
    failed = (task_status >= 4) or (task_status == 3 and not vid)
    if succeeded:
        return {'state': 'succeeded', 'vid': vid, 'url': dl, 'width': width,
                'height': height, 'duration': duration, 'message': '生成完成'}
    if failed:
        res = record.get('result') or {}
        msg = str(record.get('err_msg') or record.get('fail_msg') or record.get('error_msg')
                  or record.get('fail_reason') or record.get('status_msg')
                  or res.get('err_msg') or res.get('fail_msg') or '')
        code = str(record.get('err_code') or record.get('fail_code')
                   or record.get('error_code') or res.get('err_code') or '')
        # 豆包失败时经常什么都不给(err_msg 为空) —— 光报"生成失败"用户没法自查,
        # 把状态码和原始记录的一小段带出来, 至少能看出是被拒还是排队失败。
        detail = []
        if code:
            detail.append('code=%s' % code)
        detail.append('status=%s' % task_status)
        if not msg:
            try:
                raw = json.dumps(record, ensure_ascii=False)[:300]
            except Exception:  # noqa: BLE001
                raw = ''
            msg = ('豆包未给出失败原因(%s)%s'
                   % (' '.join(detail), (' 原始记录: ' + raw) if raw else ''))
        else:
            msg = '%s(%s)' % (msg, ' '.join(detail))
        return {'state': 'failed', 'vid': '', 'url': '', 'width': 0, 'height': 0,
                'duration': 0, 'message': msg[:600]}
    return {'state': 'running', 'vid': '', 'url': '', 'width': 0, 'height': 0,
            'duration': 0, 'message': '生成中'}


# ══════════════════════════════════════════════════════════════════════════
# ⑩ 水印判定 —— 移植 engine/progress.js watermarked()
# ══════════════════════════════════════════════════════════════════════════
def is_watermarked(url: str) -> bool:
    """对接侧通过查询参数说明水印情况: lr / logo_type 含 watermark 且无否定词。

    解析失败按"带水印"处理 —— 把带水印的当成无水印交给用户是不可接受的。
    (原版用 new URL(), 非法地址直接抛 → catch 里返回 true)
    """
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            raise ValueError('不是合法 URL')
        q = parse_qs(parsed.query)
    except Exception:  # noqa: BLE001
        return True
    for key in ('lr', 'logo_type'):
        vals = q.get(key) or []
        for v in vals:
            if v and re.search(r'watermark', v, re.I) \
                    and not re.search(r'unwatermarked|no_watermark', v, re.I):
                return True
    return False


# ══════════════════════════════════════════════════════════════════════════
# ⑪ 下载落盘 —— 1:1 移植 engine/net/download.js 的校验口径
# ══════════════════════════════════════════════════════════════════════════
# 下载地址来自**远端响应体**, 不是我们拼的 —— 直接 GET 可能被引到内网服务
# (SSRF)。原版 url.js 的三条硬规则照搬: 只允许 https/443、字节系 CDN 白名单、
# 其他域名先做 DNS 解析, 命中内网/保留地址就拒绝。
TRUSTED_SUFFIXES = (
    'snssdk.com', 'doubao.com', 'doubaocdn.com', 'volces.com', 'volccdn.com',
    'volcengine.com', 'volcimagex.com', 'byteeffecttos.com', 'bytedance.com',
    'bytednsdoc.com', 'byteimg.com', 'ibytedtos.com', 'pstatp.com', 'zjcdn.com',
    'feishucdn.com', 'toutiaovod.com', 'douyinvod.com', 'douyinpic.com',
    'bdxiguavod.com', 'huoshanstatic.com', 'oceancloudapi.com', 'jianying.com',
    'capcutapi.com', 'dreamina.com', 'jimeng.com',
)
REDIRECT_STATUS = (301, 302, 303, 307, 308)
MAX_REDIRECTS = 6


def _is_public_ip(address: str) -> bool:
    """是不是公网地址(原版 isPublicIP 的逐字移植, 不依赖标准库的 is_private)。"""
    import ipaddress
    try:
        ip = ipaddress.ip_address(str(address))
    except ValueError:
        return False
    if ip.version == 4:
        a, b = (int(x) for x in str(ip).split('.')[:2])
        if a == 0 or a == 10 or a == 127 or a >= 224:
            return False
        if a == 169 and b == 254:            # 链路本地
            return False
        if a == 172 and 16 <= b <= 31:       # 私有段
            return False
        if a == 192 and b == 168:            # 私有段
            return False
        if a == 100 and 64 <= b <= 127:     # 运营商级 NAT
            return False
        return True
    v = str(ip).lower()
    if v.startswith('::ffff:'):
        return _is_public_ip(v[7:])
    if v in ('::', '::1'):
        return False
    if v.startswith('fc') or v.startswith('fd'):   # 唯一本地
        return False
    if re.match(r'^fe[89ab]', v):                   # 链路本地
        return False
    if v.startswith('ff'):                          # 组播
        return False
    return True


def _is_trusted_host(hostname: str) -> bool:
    h = (hostname or '').lower()
    return any(h == sfx or h.endswith('.' + sfx) for sfx in TRUSTED_SUFFIXES)


def assert_public_url(value: str) -> str:
    """校验并归一化下载地址(原版 assertPublicUrl)。不合法就抛可直接给用户看的错。"""
    import socket
    from urllib.parse import urlparse
    try:
        p = urlparse(str(value or ''))
    except Exception:  # noqa: BLE001
        raise GuestError('视频地址格式不正确')
    if p.scheme != 'https':
        raise GuestError('视频地址必须是 https 地址')
    if p.username or p.password:
        raise GuestError('视频地址不能包含账号信息')
    try:
        port = p.port
    except ValueError:
        raise GuestError('视频地址端口不合法')
    if port and port != 443:
        raise GuestError('视频地址不能使用非标准端口')
    host = (p.hostname or '').strip('[]')
    if not host:
        raise GuestError('视频地址格式不正确')
    if re.match(r'^\d+\.\d+\.\d+\.\d+$', host) or ':' in host:
        if not _is_public_ip(host):
            raise GuestError('拒绝访问本机或局域网地址')
        return str(value)
    if _is_trusted_host(host):
        return str(value)
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except Exception:  # noqa: BLE001
        raise GuestError('视频域名无法解析')
    addrs = set()
    for info in infos or []:
        try:
            addrs.add(info[4][0])
        except Exception:  # noqa: BLE001
            pass
    if not addrs:
        raise GuestError('视频域名无法解析')
    for a in addrs:
        if not _is_public_ip(a):
            raise GuestError('拒绝访问本机或局域网地址')
    return str(value)


def download_video(url: str, dest_dir: str, filename: str, on_progress=None) -> str:
    """下载成片到本机: 逐跳校验 → 临时文件 → 校验 MP4 容器 → 校验长度 → 改名落盘。"""
    from urllib.parse import urljoin
    if not url:
        raise GuestError('缺少视频地址')
    os.makedirs(dest_dir, exist_ok=True)
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', filename or '视频').strip()[:100] or '视频'
    tmp = os.path.join(dest_dir, '.%s.part' % uuid.uuid4().hex)
    headers = {'Referer': ORIGIN + '/', 'Accept': '*/*',
               'User-Agent': _default_ua()}
    try:
        # 手动跟重定向: 每一跳都重新校验(只校验第一跳等于没校验)
        current = assert_public_url(url)
        r = None
        for _hop in range(MAX_REDIRECTS):
            r = requests.get(current, headers=headers, stream=True,
                             timeout=(30, 300), allow_redirects=False)
            if r.status_code in REDIRECT_STATUS:
                loc = r.headers.get('location')
                try:
                    r.close()
                except Exception:  # noqa: BLE001
                    pass
                if not loc:
                    raise GuestError('视频下载重定向缺少目标地址')
                current = assert_public_url(urljoin(current, loc))
                r = None
                continue
            break
        else:
            raise GuestError('视频下载重定向次数过多')
        if r is None:
            raise GuestError('视频下载重定向次数过多')
        with r:
            if r.status_code >= 400:
                raise GuestError('成片下载 HTTP %s' % r.status_code)
            total = int(r.headers.get('content-length') or 0)
            ctype = str(r.headers.get('content-type') or '')
            if re.search(r'text/|json|html', ctype, re.I):
                raise GuestError('下载地址返回的不是视频文件')
            received = 0
            header = b''
            digest = hashlib.sha256()
            with open(tmp, 'wb') as f:
                for chunk in r.iter_content(chunk_size=262144):
                    if not chunk:
                        continue
                    if len(header) < 65536:
                        header += chunk[:65536 - len(header)]
                    received += len(chunk)
                    digest.update(chunk)
                    f.write(chunk)
                    if on_progress:
                        # 队列契约: on_progress 收的是一句话(会被截 200 字写进进度列)
                        try:
                            pct = (int(received * 100 / total) if total
                                   else int(received / 262144))
                            on_progress('下载成片 %d%% (%s)' % (
                                min(99, pct),
                                ('%.1fMB' % (received / 1048576.0))))
                        except Exception:  # noqa: BLE001
                            pass
        if total and received != total:
            raise GuestError('视频大小与声明不一致(收到 %d 字节, 声明 %d 字节)'
                             % (received, total))
        if received < 32 or header[4:8] != b'ftyp':
            raise GuestError('下载内容不是有效的 MP4 视频')
        # 原版口径: 先在临时文件上做 HEVC→H.264, 再改名落盘
        transcoded = to_h264(tmp, on_progress)
        if transcoded:
            received = os.path.getsize(tmp)
        target = _commit_no_overwrite(dest_dir, safe, tmp)
        log('成片已保存: %s (%d 字节, sha256=%s%s)'
            % (target, received, digest.hexdigest()[:16],
               ', 已转 H.264' if transcoded else ''))
        return target
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except Exception:  # noqa: BLE001
            pass


def _default_ua() -> str:
    return ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')


# —— HEVC → H.264(1:1 移植 engine/net/hevc.js 的 toH264) ——
# 豆包下发的成片常常是 HEVC(H.265)。Windows 自带播放器 / 剪映旧版 / 很多手机
# 图库里预览 HEVC 是黑屏或"格式不支持"。所以落盘前检测一次, 是 HEVC 就转 H.264。
#
# 三条原则(原版注释):
#   1. 尽力而为。没有 ffmpeg 就跳过, 转码失败就保留原片 —— 绝不能因为转码失败
#      把已经下好的视频弄丢。
#   2. 转完必须重新校验容器, 转出来的文件不合法就当没转过。
#   3. 不重复编码。已经是 H.264 的直接跳过。
H264_ENCODERS = (
    ('-c:v', 'libx264', '-preset', 'fast', '-crf', '20'),
    ('-c:v', 'h264_mf', '-b:v', '1800k'),
    ('-c:v', 'h264_nvenc', '-b:v', '1800k'),
    ('-c:v', 'h264_amf', '-b:v', '1800k'),
)


def _looks_like_mp4(path: str) -> bool:
    try:
        with open(path, 'rb') as f:
            head = f.read(8)
        return len(head) >= 8 and head[4:8] == b'ftyp'
    except Exception:  # noqa: BLE001
        return False


def _sniff_codec_by_bytes(path: str) -> str:
    """没有 ffprobe 时直接看文件里的 codec 标记(原版 sniffCodecByBytes)。"""
    try:
        with open(path, 'rb') as f:
            data = f.read()
        has_hevc = b'hvc1' in data or b'hev1' in data
        has_avc = b'avc1' in data
        if has_hevc and not has_avc:
            return 'hevc'
        if has_avc:
            return 'h264'
    except Exception:  # noqa: BLE001
        pass
    return ''


def to_h264(path: str, on_progress=None) -> bool:
    """是 HEVC 就转成 H.264 并原地替换。返回 True=转过。

    转码失败保持原片 —— 宁可播放兼容性差一点, 也不能丢文件。
    """
    import subprocess
    from .. import video_merge
    ff = video_merge._locate('ffmpeg')
    fp = video_merge._locate('ffprobe')
    if not ff or not fp:
        log('未找到 ffmpeg, 跳过 HEVC 转码(保留原片)')
        return False
    codec = ''
    try:
        codec = str((video_merge.probe_one(fp, path) or {}).get('vcodec') or '').lower()
    except Exception:  # noqa: BLE001
        codec = ''
    if not codec:
        codec = _sniff_codec_by_bytes(path)
    if codec not in ('hevc', 'h265'):
        return False
    target = path + '.h264.mp4'
    log('检测到 HEVC, 转 H.264: %s' % os.path.basename(path))
    for encoder in H264_ENCODERS:
        cmd = [ff, '-y', '-v', 'error', '-i', path] + list(encoder) + [
            '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart', target]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=600)
        except Exception:  # noqa: BLE001
            continue
        if not os.path.isfile(target):
            continue
        try:
            if os.path.getsize(target) < 1024 or not _looks_like_mp4(target):
                os.unlink(target)
                continue
        except Exception:  # noqa: BLE001
            continue
        # 替换原片: Windows 上目标可能被占用(rename EPERM) → 退回复制
        try:
            os.replace(target, path)
        except OSError:
            try:
                import shutil
                shutil.copyfile(target, path)
                os.unlink(target)
            except Exception:  # noqa: BLE001
                pass
        if on_progress:
            try:
                on_progress('成片已转 H.264(兼容 Windows 播放器)')
            except Exception:  # noqa: BLE001
                pass
        return True
    # 所有编码器都失败 → 保留原片
    try:
        if os.path.isfile(target):
            os.unlink(target)
    except Exception:  # noqa: BLE001
        pass
    log('HEVC 转 H.264 失败, 保留原片')
    return False


def _commit_no_overwrite(dest_dir: str, base: str, tmp: str) -> str:
    """同名加序号, 绝不覆盖用户已有的视频(原版 commitTo 的口径)。"""
    import shutil
    for suffix in range(1000):
        name = ('%s.mp4' % base) if suffix == 0 else ('%s (%d).mp4' % (base, suffix))
        target = os.path.join(dest_dir, name)
        if os.path.exists(target):
            continue
        shutil.move(tmp, target)
        return target
    raise GuestError('同名视频文件过多, 请更换下载目录')


# ══════════════════════════════════════════════════════════════════════════
# ⑫ 执行器入口
# ══════════════════════════════════════════════════════════════════════════
def _wait(on_progress, seconds: float, msg: str):
    """切片等待(带取消检查)。"""
    end = time.monotonic() + seconds
    while True:
        if on_progress:
            on_progress(msg)
        left = end - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(1.0, left))


def _params_of(task: dict) -> dict:
    p = task.get('params')
    if isinstance(p, str):
        try:
            p = json.loads(p or '{}')
        except ValueError:
            p = {}
    return p if isinstance(p, dict) else {}


def run(task: dict, api=None, on_progress=None, save_params=None) -> dict:
    """队列 executor 入口。

    params: {duration, ratio, ref_images[], dest_dir}
    流程(原版 _runGuest 的等价物):
      开身份 → 备参考图 → 提交一次 → 轮询 → 下载落盘
    """
    params = _params_of(task)
    prompt = (task.get('prompt') or '').strip()
    if not prompt:
        raise GuestError('请输入视频画面描述')
    duration = int(params.get('duration') or 15)
    if duration < DURATION_MIN or duration > DURATION_LIMIT:
        duration = 15
    ratio = str(params.get('ratio') or 'auto')
    if ratio not in RATIOS:
        ratio = 'auto'
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or [])
                 if str(p or '').strip()]
    if len(ref_paths) > IMAGE_LIMIT:
        ref_paths = ref_paths[:IMAGE_LIMIT]
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()

    tid = task.get('id')
    log('任务 #%s 开始: 豆包VIP通道 时长=%ss 比例=%s 参考图=%d'
        % (tid, duration, ratio, len(ref_paths)))

    # 断点续查: 上次已提交过(拿到 canvas_id)就直接续查, 不重复提交
    canvas_id = str(params.get('_dbg_canvas_id') or '').strip()
    request_id = str(params.get('_dbg_request_id') or '').strip()

    # 每个任务一个独立出口 IP(复用项目自带代理池)。豆包对同 IP 批量注册访客
    # 会判「当前服务访问频繁」(710022002), 只换 cookie/指纹没用, 必须换 IP。
    res_ok = False
    use_proxy = str(params.get('use_proxy') or 'auto')
    # 换 IP 重试: 豆包对同一出口 IP 的访客做频率限制(710022002「访问频繁」/
    # 710012002「系统错误」), 换一条代理 IP 再来一次就能过。
    # 最多试 N 个出口, 每个出口一个全新身份(新 cookie + 新指纹)。
    max_try = 3 if use_proxy != 'off' else 1
    used_px = []
    last_err = ''
    for attempt in range(max_try):
        px = pick_proxy(use_proxy != 'off')
        if not px:
            # 池子里没有可用代理 → 只能直连, 换 IP 重试没有意义, 别白跑
            if attempt:
                break
            max_try = 1
        if px and any(px.get('id') == u.get('id') for u in used_px):
            px = {}                      # 别用同一个代理反复撞
        if px:
            used_px.append(px)
        try:
            return _run_once(task, params, on_progress, save_params, px, use_proxy,
                             canvas_id, request_id)
        except GuestError as e:
            last_err = str(e)
            # 只在**提交阶段**换 IP 重试: 提交被拒 = 出口 IP 被限, 换 IP 有戏;
            # 轮询/下载阶段失败换 IP 没用(生成记录绑在原身份上, 换了也查不到)。
            if not last_err.startswith('[submit]'):
                raise
            if not is_retryable_error(last_err) or attempt >= max_try - 1:
                raise
            log('任务 #%s 第%d次被风控拒(换出口IP重试): %s'
                % (task.get('id'), attempt + 1, last_err[:120]))
            if on_progress:
                on_progress('当前出口被限流, 换 IP 重试(%d/%d)' % (attempt + 2, max_try))
            time.sleep(3)
    raise GuestError(last_err or '提交失败')


def _run_once(task: dict, params: dict, on_progress, save_params, px: dict,
              use_proxy: str, canvas_id: str = '', request_id: str = '') -> dict:
    """跑一遍完整流程(单次身份)。失败由外层决定要不要换 IP 重试。"""
    tid = task.get('id')
    prompt = (task.get('prompt') or '').strip()
    duration = int(params.get('duration') or 15)
    if duration < DURATION_MIN or duration > DURATION_LIMIT:
        duration = 15
    ratio = str(params.get('ratio') or 'auto')
    if ratio not in RATIOS:
        ratio = 'auto'
    ref_paths = [str(p).strip() for p in (params.get('ref_images') or [])
                 if str(p or '').strip()]
    if len(ref_paths) > IMAGE_LIMIT:
        ref_paths = ref_paths[:IMAGE_LIMIT]
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()

    res_ok = False
    stage = 'prepare'          # prepare → submit → poll → download
    sess = GuestSession(on_progress=on_progress, proxy=px)
    attachments = []
    try:
        # —— 阶段一: 开身份 + 备素材 + 提交(串行, 与原版 _runGuests 一致) ——
        with _IDENTITY_LOCK:
            if on_progress:
                on_progress('正在准备豆包VIP身份…')
            sess.open()

            if ref_paths:
                # 人像风格化: 豆包VIP通道下真人照会被内容策略拒绝(原版实测 0 成功),
                # 转成铅笔素描后才能正常生成。只改字节, 不改图片顺序与含义。
                style_mode = str(params.get('portrait_stylize') or 'auto')
                for i, p in enumerate(ref_paths):
                    if on_progress:
                        on_progress('上传参考图 %d/%d…' % (i + 1, len(ref_paths)))
                    payload = None
                    try:
                        with open(p, 'rb') as fh:
                            raw = fh.read()
                        payload, note = image_sketch.maybe_sketch(
                            raw, style_mode, guest=True, name=os.path.basename(p))
                        if note:
                            log('任务 #%s %s' % (tid, note))
                            if on_progress:
                                on_progress(note)
                    except Exception as e:  # noqa: BLE001 风格化失败退回原图
                        log('任务 #%s 参考图风格化失败(用原图): %s' % (tid, e))
                    attachments.append(upload_reference(sess, p, on_progress,
                                                        data=payload))

            if not canvas_id:
                request_id = 'canvas-video:guest-item-%s:%s' % (
                    uuid.uuid4().hex[:12], uuid.uuid4())
                operation = build_operation(prompt, duration, ratio, attachments)
                if on_progress:
                    on_progress('提交生成请求…')
                # 铁律 5: 全局闸门, 跨任务跨身份统一节奏
                if not _THROTTLE.acquire():
                    raise GuestError('提交队列已暂停, 未发送任何请求')
                stage = 'submit'
                try:
                    ack = submit_once(sess, request_id, operation)
                except GuestError as e:
                    # 打上阶段标记: 外层据此判断"是不是该换个出口 IP 再试"
                    raise GuestError('[submit] %s' % e)
                canvas_id = ack['canvas_id']
                stage = 'poll'
                log('任务 #%s 已提交: request_id=%s canvas_id=%s'
                    % (tid, request_id, canvas_id))
                if save_params:
                    try:
                        save_params(tid, {'_dbg_request_id': request_id,
                                          '_dbg_canvas_id': canvas_id,
                                          '_dbg_submitted_at': int(time.time())})
                    except Exception as e:  # noqa: BLE001
                        log('任务 #%s 提交状态落库失败(重启后需重新提交): %s' % (tid, e))

        # —— 阶段二: 轮询(不持锁) ——
        on_progress and on_progress('生成中…')
        stage = 'poll'
        deadline = time.monotonic() + 1800
        info = {'state': 'running', 'url': '', 'vid': '', 'message': ''}
        missing = 0
        while True:
            if time.monotonic() > deadline:
                raise GuestError('生成超时(30 分钟仍未出结果)')
            _wait(on_progress, POLL_TICK_S, '生成中…')
            info = query_status(sess, canvas_id, request_id)
            state = info.get('state')
            if state in ('succeeded', 'failed'):
                break
            if state == 'missing':
                # 刚提交时服务端可能还没同步出记录; 连续 6 拍(60 秒)查不到就判失败
                missing += 1
                if missing >= 6:
                    raise GuestError('查询不到该生成记录(豆包VIP身份可能已失效), 不会自动重发')
                continue
            missing = 0
        if info.get('state') == 'failed':
            raise GuestError('[%s] %s' % (stage, info.get('message')
                                          or '豆包VIP通道视频生成失败'))

        url = info.get('url')
        if not url:
            raise GuestError('生成完成但未取得成片地址')
        marked = is_watermarked(url)
        on_progress and on_progress('出片完成, 下载到本机…')
        local = download_video(url, dest_dir, 'dbg_v_%d' % int(tid or 0), on_progress)
        res_ok = True

        return {'ok': True, 'type': 'ai_db_guest', 'files': [local], 'files_wm': [],
                'videos': [url], 'watermarked': marked,
                'canvas_id': canvas_id, 'request_id': request_id,
                'resolution': '720p', 'ratio': ratio, 'duration': duration,
                'lastText': '豆包VIP通道 · %ss %s%s'
                           % (duration, ratio, ' · 带水印' if marked else '')}
    finally:
        # 铁律 1: 用完即焚
        ok = bool(locals().get('res_ok'))
        sess.close()
        mark_proxy(px, ok)
        log('任务 #%s 豆包VIP身份已销毁' % tid)

# -*- coding: utf-8 -*-
"""扩展加载 + MV3 ServiceWorker 唤醒。

约定(2026-10-29 起 EXE 只内置一个扩展):
- doubao-intl(豆包国际版): 无水印图片/视频下载 + 强制 15 秒; 必须默认启用 ——
  --load-extension 加载即启用, 再主动唤醒 MV3 ServiceWorker(test10 里靠用户在 VNC 手动点一下, EXE 内不允许)。
- multi-account(豆包助手)已下线: 其账号管理是"单浏览器切多号"老架构遗留,
  在每账号一个 Chrome 的新架构下会把账号窗口的身份换成别的账号(账实错位);
  素材提取/15s 由 doubao-intl 全覆盖。源码目录保留但不打进安装包、不加载。
"""
import hashlib
import os
import time

MANIFESTS = ('doubao-intl',)


def ext_base_dir() -> str:
    """扩展目录: 源码运行时 client-src/extensions/; PyInstaller onedir 后 exe 同级(安装器释放位)。"""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cand = os.path.join(here, 'extensions')
    if os.path.isdir(cand):
        return cand
    import sys
    exe_dir = os.path.dirname(os.path.abspath(getattr(sys, 'executable', here)))
    return os.path.join(exe_dir, 'extensions')


def find_extensions(log=None, enabled: list = None) -> list:
    """返回实际存在的扩展目录列表(顺序 = MANIFESTS)。

    enabled: 品牌配置的扩展名白名单(brand.json bundled.extensions);
    None/空 = 不过滤(向后兼容: 裸模板加载全部内置扩展)。
    """
    names = [n for n in MANIFESTS if not enabled or n in enabled]
    base = ext_base_dir()
    out = []
    for name in names:
        d = os.path.join(base, name)
        if os.path.isfile(os.path.join(d, 'manifest.json')):
            out.append(d)
        elif log:
            log('扩展缺失(跳过): %s' % d)
    return out


def unpacked_ext_id(ext_dir: str) -> str:
    """unpacked 扩展 ID: 绝对路径 sha256 前 32 hex 映射到 a-p(Chrome 算法, test10 实测吻合)。"""
    h = hashlib.sha256(os.path.abspath(ext_dir).encode('utf-8')).hexdigest()[:32]
    return ''.join(chr(ord('a') + int(c, 16)) for c in h)


# 豆包国际扩展的 15 秒模式存储键(background.js broadcastMode/getMode 同键, 2026-10-28 解码核对)
INTL_15S_STORAGE_KEY = 'df_mode15s'


def _seed_intl_15s_default(ext_dir: str, context, page=None, log=None):
    """问题4(2026-10-28): 豆包国际 15 秒模式默认开启 —— 在扩展页上下文里把
    chrome.storage.local['df_mode15s'] 补成 true(仅当尚无显式布尔值时, 不覆盖
    用户显式关闭)。这是 SW 唤醒链路的兜底: 即使扩展自带 bootstrap 未生效
    (老版本构建/SW 未起), 引擎侧也把默认值写进去。失败静默, 不影响业务。"""
    if os.path.basename(os.path.normpath(ext_dir)) != 'doubao-intl':
        return
    try:
        # 优先用已打开的扩展页; SW 已就绪时开个临时页也行(立即关)
        pg = page
        close_after = False
        if pg is None:
            pg = context.new_page()
            pg.goto('chrome-extension://%s/popup.html' % unpacked_ext_id(ext_dir),
                    timeout=8000)
            close_after = True
        try:
            pg.evaluate(
                """async (KEY) => {
                    const cur = await chrome.storage.local.get(KEY);
                    if (typeof cur[KEY] !== 'boolean') {
                        const o = {}; o[KEY] = true;
                        await chrome.storage.local.set(o);
                        return 'defaulted';
                    }
                    return 'kept:' + cur[KEY];
                }""", INTL_15S_STORAGE_KEY)
        finally:
            if close_after:
                try:
                    pg.close()
                except Exception:
                    pass
    except Exception as e:  # noqa: BLE001 种子失败不影响扩展原行为
        if log:
            log('15s默认开启写入失败(忽略): %s' % str(e)[:80])


def wake_service_workers(context, ext_dirs: list, wait_s: float = 8, log=None) -> list:
    """唤醒全部扩展的 MV3 ServiceWorker, 返回已就绪的 sw URL 前缀列表。

    MV3 SW 平时休眠, 不唤醒的话豆包国际的下载/15s 拦截不生效(test10 里用户在 VNC 手动点扩展就是为这个)。
    做法: 为每个扩展开一个临时页加载 popup.html —— 页面上下文会自动拉起 SW, 读完即关。
    2026-10-30(提速): SW 等待上限 20s → 8s —— SW 要起 1~2s 内就起了, 不起的多等
    也白等(每账号启动都走这里, 20s 卡死过慢机启动)。
    """
    ready = []
    for d in ext_dirs:
        ext_id = unpacked_ext_id(d)
        sw_url = 'chrome-extension://%s/' % ext_id
        try:
            if any(str(getattr(sw, 'url', '')).startswith(sw_url) for sw in context.service_workers):
                ready.append(sw_url + '*')
                _seed_intl_15s_default(d, context, log=log)
                continue
            page = context.new_page()
            try:
                page.goto('chrome-extension://%s/popup.html' % ext_id, timeout=10_000)
                page.wait_for_timeout(600)  # popup.js 首次消息唤醒 SW 的余量
                _seed_intl_15s_default(d, context, page=page, log=log)
            finally:
                try:
                    page.close()
                except Exception:
                    pass
            deadline = time.time() + wait_s
            while time.time() < deadline:
                if any(str(getattr(sw, 'url', '')).startswith(sw_url) for sw in context.service_workers):
                    ready.append(sw_url + '*')
                    break
                time.sleep(0.4)
            else:
                if log:
                    log('扩展 SW 未在 %.0fs 内就绪(继续): %s' % (wait_s, ext_id))
        except Exception as e:  # noqa: BLE001 单个扩展失败不影响其它
            if log:
                log('唤醒扩展 SW 失败(继续) %s: %s' % (ext_id, e))
    return ready

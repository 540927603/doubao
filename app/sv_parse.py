# -*- coding: utf-8 -*-
"""短视频解析聚合层(2026-11-18): 抖音/快手/小红书 混合口令一站式解析与下载。

EXE「短视频解析」独立菜单的入口模块:
- extract_candidates: 三平台正则各自提取 → 全局去重(平台+token) → 保持原序;
  分享口令整段粘贴(三平台链接混在一起也行), 自动识别平台归属。
- parse_many: 按平台分组 → 各平台自家 parse_many 顺序跑(每个平台一个
  Chromium 会话; 会话数=涉及平台数, 不随候选数增长), 汇总回原序输出。
  抖音组带总后台下发的登录 Cookie(快手/小红书匿名)。
- download: 统一走 douyin_parse.download_video 流式落盘(平台自家 UA/Referer),
  取消/上限/半成品清理语义与批量复刻一致。

输出结构与抖音解析完全同构: {ok,id,kind,title,author,duration_ms,cover,url,
backup,token,platform}, EXE 前端无需按平台分叉处理。
"""
import os
import re

from . import douyin_parse, kuaishou_parse, xhs_parse

PLATFORM_CN = {'douyin': '抖音', 'kuaishou': '快手', 'xhs': '小红书'}
# 各平台下载请求头(直链 CDN 校验 Referer 来源页, 缺了会被拒)
PLATFORM_HEADERS = {
    'douyin': {'User-Agent': douyin_parse.DESKTOP_UA, 'Referer': 'https://www.douyin.com/'},
    'kuaishou': {'User-Agent': kuaishou_parse.MOBILE_UA, 'Referer': 'https://www.kuaishou.com/'},
    'xhs': {'User-Agent': xhs_parse.DESKTOP_UA, 'Referer': 'https://www.xiaohongshu.com/'},
}

# 每个平台模块的 (extract, parse) 入口
_MODULES = {
    'douyin': douyin_parse,
    'kuaishou': kuaishou_parse,
    'xhs': xhs_parse,
}


def detect_platform(url: str) -> str:
    """单条链接 → 平台 key(douyin/kuaishou/xhs), 认不出返回 ''。"""
    u = (url or '').strip().lower()
    if not u:
        return ''
    if douyin_parse._is_douyin(u):
        return 'douyin'
    if kuaishou_parse._is_kuaishou(u):
        return 'kuaishou'
    if xhs_parse._is_xhs(u):
        return 'xhs'
    return ''


def extract_candidates(text: str) -> list:
    """混合口令整段粘贴 → 有序去重候选([{token,kind,value,platform}])。

    三平台链接可混粘, 按出现顺序输出; 认不出平台的链接直接丢弃
    (前端有"识别到 N 条"提示, 不会静默吞)。
    """
    text = str(text or '')
    seen, out = set(), []
    for plat, mod in _MODULES.items():
        for cand in mod.extract_candidates(text):
            key = (plat, str(cand.get('token') or cand.get('value') or '').rstrip('/'))
            if key in seen:
                continue
            seen.add(key)
            out.append(dict(cand, platform=plat))
    # 按链接在原文里的出现顺序稳定还原(各平台模块独立提取会打乱原序)
    def _pos(c):
        v = str(c.get('value') or c.get('token') or '')
        return text.find(v) if v else 1 << 30
    out.sort(key=_pos)
    return out


def parse_many(candidates: list, log=print, timeout_sec: int = 30,
               douyin_cookie: str = '', xhs_cookie: str = '') -> list:
    """批量解析(按平台分组 → 各平台自家会话顺序跑 → 汇总回原序)。

    douyin_cookie/xhs_cookie: 总后台按需下发的平台登录 Cookie(2026-11-18),
    仅对应平台候选存在时由 bridge 拉取传入, 快手无需。
    返回与候选同序: {ok,id,kind,title,author,duration_ms,cover,url,backup,
    token,platform} 或 {ok:False, token, platform, error}。
    调用方负责并发闸(同一时刻只允许一个解析会话, 与爆品复刻共用锁)。
    """
    results = [None] * len(candidates)
    if not candidates:
        return results

    # 按平台分组(组内保持原序)
    groups = {}   # platform -> [(全局下标, cand)]
    for i, cand in enumerate(candidates):
        plat = str(cand.get('platform') or detect_platform(str(cand.get('value') or '')))
        if not plat:
            token = str(cand.get('token') or cand.get('value') or '')
            results[i] = {'ok': False, 'token': token, 'platform': '',
                          'error': '无法识别平台, 仅支持抖音/快手/小红书分享链接'}
            continue
        groups.setdefault(plat, []).append((i, cand))

    for plat, items in groups.items():
        mod = _MODULES[plat]
        # Cookie 获取失败的平台候选(bridge 预标 preset_error)不再进浏览器, 直接报错
        ok_cands, err_pairs = [], []
        for gi, c in items:
            perr = str(c.get('preset_error') or '')
            if perr:
                token = str(c.get('token') or c.get('value') or '')
                err_pairs.append((gi, {'ok': False, 'token': token,
                                       'platform': plat, 'error': perr}))
            else:
                ok_cands.append((gi, c))
        for gi, r in err_pairs:
            results[gi] = r
        if not ok_cands:
            continue
        cands = [c for _, c in ok_cands]
        log('平台[%s] 解析 %d 条' % (PLATFORM_CN.get(plat, plat), len(cands)))
        try:
            if plat == 'douyin':
                sub = mod.parse_many(cands, log=log, timeout_sec=timeout_sec,
                                     cookie=douyin_cookie)
            elif plat == 'xhs':
                sub = mod.parse_many(cands, log=log, timeout_sec=timeout_sec,
                                     cookie=xhs_cookie)
            else:
                sub = mod.parse_many(cands, log=log, timeout_sec=timeout_sec)
        except Exception as e:  # noqa: BLE001 整组异常逐条标注(调用方仍能渲染)
            sub = [{'ok': False, 'token': str(c.get('token') or c.get('value') or ''),
                    'error': '%s: %s' % (type(e).__name__, e)} for c in cands]
            log('平台[%s] 解析整组异常: %s' % (PLATFORM_CN.get(plat, plat), e))
        for (gi, cand), r in zip(ok_cands, sub):
            if r is None:
                r = {'ok': False, 'token': str(cand.get('token') or cand.get('value') or ''),
                     'error': '平台解析器无输出'}
            r.setdefault('platform', plat)
            results[gi] = r
    # 理论不会发生(每组都会填), 兜底防 None 漏网
    for i, r in enumerate(results):
        if r is None:
            token = str(candidates[i].get('token') or candidates[i].get('value') or '')
            results[i] = {'ok': False, 'token': token, 'error': '解析器内部异常'}
    return results


def download(url: str, platform: str, dest: str, log=print, max_mb: int = 200,
             should_cancel=None, done_cb=None) -> str:
    """按平台请求头下载直链到 dest(复用抖音下载器的流式/取消/清理语义)。"""
    headers = PLATFORM_HEADERS.get(platform or '', PLATFORM_HEADERS['douyin'])
    return douyin_parse.download_video(url, dest, log=log, max_mb=max_mb,
                                       should_cancel=should_cancel,
                                       done_cb=done_cb, headers=headers)


def safe_filename(title: str, fallback: str, max_len: int = 50) -> str:
    """标题 → Windows 安全文件名(去非法字符/控制符, 空则回退 id)。"""
    bad = '<>:"/\\|?*\x00-\x1f'
    out = ''.join('-' if ch in bad else ch for ch in str(title or '')).strip(' .')
    out = re.sub(r'\s+', ' ', out).strip('- .')
    return (out[:max_len] or str(fallback or 'video')).strip()


def open_folder(path: str) -> None:
    """Windows 打开资源管理器(打包环境专用, 非 Windows 静默跳过)。"""
    if not path or not os.path.isdir(path):
        return
    if os.name == 'nt':
        os.startfile(path)  # noqa: S606 仅 Windows 打包环境运行

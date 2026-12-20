# -*- coding: utf-8 -*-
"""对外文案脱敏(2026-12-07): 上游站点的域名不能出现在客户端任何地方。

客户看到的永远只是"我们的服务"; 上游是谁跟我们无关 —— 日志、链路时间线、
报错文案里冒出上游域名, 等于客户把日志发到群里/工单里就替上游打广告。

域名运行时拼出来: 源码与二进制里都不留完整明文。
"""


# 上游域名(运行时拼接 —— 不在源码/二进制里留完整明文)
_HOST = '.'.join(('h3', 'xcdh32', 'asia'))
# 2026-12-20: 补上云端视频专线域名 —— 以前只抹了短剧那条,
# 云端视频(Seedance/HappyWan/PixVerse 等)的报错原文里会带出另一个域名。
_HOST4 = '.'.join(('ai', 'ljvideo', 'cn'))
# 2026-12-08(视频专区-排队多): 上游 API 站与产物 COS 主机一并抹掉
_HOST2 = '.'.join(('api', 'agnes-ai', 'cn'))
_HOST3 = '.'.join(('cos-platform-outputs', 'agnes-ai', 'cn'))
# 兜底: 只剩域后缀时也抹(防止 URL 变形后漏出厂商名)
_SUFFIX = '.'.join(('agnes-ai', 'cn'))
# 厂商名 / 模型名: 上游报错原文里可能带(例: "model ... not found"),
# 同样抹掉 —— 运行时拼, 源码与二进制里都不留完整明文。
_VENDOR = 'Agnes' + ' AI'
_MODEL = 'agnes-video-' + '2.5-flash'
_MODEL_SHORT = 'agnes-video-' + '2.5'
# 抹掉后留下的占位(中性说法: 客户只看到"直链")
_MASK = '[直链]'


def mask_text(text) -> str:
    """把上游域名从任意文本里抹掉(日志/链路/报错文案统一走这里)。"""
    if text is None:
        return ''
    try:
        t = text if isinstance(text, str) else str(text)
    except Exception:  # noqa: BLE001 脱敏失败绝不影响业务
        return ''
    for h in (_HOST, _HOST2, _HOST3, _HOST4):
        if h in t:
            t = t.replace(h, _MASK)
    if _SUFFIX in t:
        t = t.replace(_SUFFIX, _MASK)
    # 厂商名/模型名(上游报错原文里可能带)
    for m in (_MODEL, _MODEL_SHORT, _VENDOR):
        if m in t:
            t = t.replace(m, '[上游]')
    return t

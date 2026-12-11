# -*- coding: utf-8 -*-
"""fsg 提交闸门 —— 1:1 照搬 1.2.6 的 task_video_submit_gate.go。

对应二进制函数 0x140b73a20(提交前校验) + 0x1409b3380(批量队列参数校验)。
"""
import re

from . import consts as C
from . import consts_126b as B
from . import consts_126c as C126


class GateError(Exception):
    """闸门不通过。str(e) 即用户可见文案, 与 1.2.6 逐字一致。"""

    def __init__(self, msg):
        super().__init__(msg)
        self.msg = msg


def _fail(msg):
    raise GateError(msg)


def check_platform(platform_id: int):
    if platform_id not in (C.PLATFORM_DOUBAO, C.PLATFORM_COMFY):
        _fail(C.G_ERR_PLATFORM)


def check_kind(kind: str):
    if kind not in ('image', 'video', 'audio'):
        _fail(C.G_ERR_KIND)


def check_ratio(ratio: str):
    """1.2.6: 请选择横屏、竖屏或方形"""
    if ratio not in ('16:9', '9:16', '1:1', '21:9', '4:3', '3:4'):
        _fail(C.G_ERR_RATIO)


def check_doubao_duration(duration: int):
    """国内对话通道: 4~15 秒整秒。"""
    if not (C.DUR_DOUBAO_MIN <= int(duration) <= C.DUR_DOUBAO_MAX):
        _fail(C.G_ERR_DUR_DOUBAO % int(duration))


def check_channel_duration(duration: int):
    """画布/其它通道: 只支持 5/10/15。"""
    if int(duration) not in C.DUR_CHANNEL_SET:
        _fail(C.G_ERR_DUR_CHANNEL % int(duration))


def check_local_duration(duration: int):
    if not (C.DUR_LOCAL_MIN <= int(duration) <= C.DUR_LOCAL_MAX):
        _fail(C.G_ERR_DUR_DOUBAO % int(duration))


def check_ref_count(count: int, limit: int = C.REF_LIMIT_DOUBAO):
    """1.2.6 两条不同文案: 通用通道 vs 批量本地。"""
    if count > limit:
        _fail(C.G_ERR_REF_LIMIT % limit)


def check_ref_matches(prompt_refs, connected_count: int):
    """提示词引用了图N 但只连了 M 张图 → 阻断。

    1.2.6: 提示词引用图%d，但本次只连接了%d张参考图；请先连接对应图片，尚未提交生成
    """
    if not prompt_refs:
        return
    max_no = max(n for n, _ in prompt_refs)
    if max_no > connected_count:
        _fail(C.G_ERR_REF_MISMATCH % (max_no, connected_count))


def check_desc(desc: str):
    if not (desc or '').strip():
        _fail(C.G_ERR_EMPTY_DESC)


def check_quality(q: str):
    if q not in ('720p', '1080p', '2K', '4K'):
        _fail(C.G_ERR_QUALITY)


def check_batch_item_duration(seq: int, duration: int, allowed):
    """批量条目: 第 %d 条时长 %d 秒不适用于当前通道或模型"""
    if int(duration) not in allowed:
        _fail(C.G_ERR_BATCH_DUR % (seq, int(duration)))


def check_batch_ref(seq: int, count: int, limit: int):
    if count > limit:
        _fail(C.G_ERR_BATCH_REF % (seq, limit))


def check_batch_prompt_len(prompt: str, limit: int):
    if len(prompt or '') > limit:
        _fail(C.G_ERR_BATCH_PROMPT_LONG % limit)


def check_fig_range(fig_no: int):
    """1.2.6: 手动图%d 超出范围，豆包图号应为图1至图9"""
    if not (1 <= int(fig_no) <= 9):
        raise GateError(B.CN_FIG_RANGE % int(fig_no))


def check_cn_language(text: str):
    """1.2.6: 缺少正确的中文语言标记，尚未提交视频"""
    if not re.search(r'[\u4e00-\u9fff]', text or ''):
        raise GateError(B.CN_CN_LANG)


def check_output_node(node: str):
    """1.2.6: 请指定有效的任务编号与最终输出节点"""
    if not (node or '').strip():
        raise GateError(B.CN_OUTPUT_NODE)


def check_comfy_nodes(nodes, models):
    """1.2.6: ComfyUI 缺少节点 %s / ComfyUI 缺少模型 %s"""
    if nodes:
        raise GateError(B.CN_COMFY_NODE % nodes)
    if models:
        raise GateError(B.CN_COMFY_MODEL % models)


def check_comfy_duration(duration: int):
    """1.2.6 的 ComfyUI 通道合法时长: 5/10/15"""
    if int(duration) not in (5, 10, 15):
        raise GateError('第 %d 条时长 %d 秒不适用于当前通道或模型' % (0, int(duration)))


def check_costume_slot(base: str, costume: str, slot: int):
    """1.2.6 的换装槽位: costume[%s %s]slot:%d"""
    return C126.COSTUME_SLOT % (base or '', costume or '', int(slot))


def check_account_pool(count: int, minimum: int):
    """有效国内豆包账号不足。"""
    if count < minimum:
        _fail(C.G_ERR_NO_ACCT % (count, minimum, minimum - count))


def check_submit(kind: str, platform_id: int, desc: str, ratio: str, duration: int,
                 prompt_refs=(), connected_refs=0, quality: str = '',
                 ref_limit: int = C.REF_LIMIT_DOUBAO):
    """提交前总闸。顺序按 1.2.6 校验顺序, 先错先报。"""
    check_platform(platform_id)
    check_kind(kind)
    # 1.2.6: 图片和音频生成请使用豆包国内账号 —— 非国内通道做图/音要拦
    if platform_id != C.PLATFORM_DOUBAO and kind in ('image', 'audio'):
        _fail(C.G_ERR_IMG_ACCT)
    check_desc(desc)
    check_ratio(ratio)
    if kind == 'video':                       # 时长只对视频生效(生图无时长)
        if platform_id == C.PLATFORM_DOUBAO:
            check_doubao_duration(duration)
        else:
            check_local_duration(duration)
    check_ref_matches(prompt_refs, connected_refs)
    check_ref_count(connected_refs, ref_limit)
    if quality:
        check_quality(quality)

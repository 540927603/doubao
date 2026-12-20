# -*- coding: utf-8 -*-
"""云端Seedance 2.5(特惠版seedance-2.5-flash(十万流量包), 按秒计费, ai.ljvideo.cn 中转)执行器。

执行逻辑抽到通用模块 ai_ljvideo.py(与云端Seedance 2.5 / 2.6 / HappyWan / PixVerse V7
共用同一套灵境协议), 本文件只声明本模型的配置与对外入口。
- 服务端接口: ai_h3s25
- 参考素材: ai/h3_ref_upload(biz=sd25)
- 计费: 服务端按秒结算(本模块不碰), 断点续查键 h3s25 前缀
"""

from . import ai_ljvideo as _lj

label = '云端Seedance 2.5'

CFG = _lj.CONFIGS['h3s25']

# 与服务端 t15_ai_lj_cfg 同口径(比例/时长档位/参考素材上限)
RATIOS = CFG['ratios']
DURATIONS = CFG['durations']
MAX_REF_IMAGES = CFG['max_img']
MAX_REF_VIDEOS = CFG['max_vid']
MAX_REF_AUDIOS = CFG['max_aud']


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """队列 executor 入口(与 ai_h3.run 同签名约定): 成功返回 result dict, 失败抛异常。"""
    return _lj.run(task, api, on_progress, save_params=save_params, cfg=CFG)

# -*- coding: utf-8 -*-
"""fsg 二级菜单定义 —— 对应 1.2.6 的 16 个路由 + 拆出的功能页。

顺序与 1.2.6 的路由表一致:
  / /accounts /canvas /chat /dashboard /generate /generate-image /license /proxy
  /rescue /script-chat /settings /storyboard /tasks /transcript /tutorial
另把 1.2.6 里塞在 /generate 与 /tasks 内的批量队列、办公投递、配音口型、素材库
独立成页, 便于定位。
"""

MENU = [
    {'key': 'fsg_dashboard', 'label': '工作台', 'route': '/dashboard', 'icon': 'home',
     'spec': '账号健康/额度/批次/失败TOP/今日概览', 'status': 'ready'},
    {'key': 'fsg_accounts', 'label': '账号管理', 'route': '/accounts', 'icon': 'users',
     'spec': '扫码登录·Cookie导入导出·批量检测·独立浏览器会话·办公(飞书)能力', 'status': 'ready'},
    {'key': 'fsg_generate', 'label': '视频生成', 'route': '/generate', 'icon': 'film',
     'spec': '普通对话通道(4~15秒)·参考图≤9张·比例·救援阶梯·回执幂等', 'status': 'ready'},
    {'key': 'fsg_generate_image', 'label': '图片生成', 'route': '/generate-image', 'icon': 'image',
     'spec': 'Seedream 5.5 / 5.0 Lite 生图, ability_type=3', 'status': 'ready'},
    {'key': 'fsg_tasks', 'label': '任务列表', 'route': '/tasks', 'icon': 'clipboard',
     'spec': '任务状态机/回执/救援日志/无水印原片/换号', 'status': 'ready'},
    {'key': 'fsg_chat', 'label': '豆包对话', 'route': '/chat', 'icon': 'chat',
     'spec': '会话列表·流式回复·图片上传·生成', 'status': 'ready'},
    {'key': 'fsg_storyboard', 'label': '故事工坊', 'route': '/storyboard', 'icon': 'book',
     'spec': '剧本→分镜→资产→逐镜视频→交付包', 'status': 'ready'},
    {'key': 'fsg_canvas', 'label': '无限画布', 'route': '/canvas', 'icon': 'frame',
     'spec': '本地画布 + 豆包画布 tool/exec 双路提交', 'status': 'ready'},
    {'key': 'fsg_script_chat', 'label': '剧本拆分镜', 'route': '/script-chat', 'icon': 'pen',
     'spec': '文字模型对话拆镜', 'status': 'ready'},
    {'key': 'fsg_proxy', 'label': '代理池', 'route': '/proxy', 'icon': 'zap',
     'spec': '代理 API 取 IP·连通性·IP 频控换池', 'status': 'ready'},
    {'key': 'fsg_rescue', 'label': '救援配置', 'route': '/rescue', 'icon': 'alert',
     'spec': '救援阶梯/最终确认/周额度', 'status': 'ready'},
    {'key': 'fsg_transcript', 'label': '文案提取', 'route': '/transcript', 'icon': 'captions',
     'spec': '视频→文案提取.txt/.srt', 'status': 'ready'},
    {'key': 'fsg_license', 'label': '授权', 'route': '/license', 'icon': 'key',
     'spec': '机器码/卡密/授权组件', 'status': 'ready'},
    {'key': 'fsg_settings', 'label': '设置', 'route': '/settings', 'icon': 'wrench',
     'spec': '全局设置/自检', 'status': 'ready'},
    {'key': 'fsg_batch', 'label': '批量队列', 'route': '/generate#batch', 'icon': 'layers',
     'spec': 'Excel 模板·间隔 180s·并发 1·参考图快照·每条时长校验', 'status': 'ready'},
    {'key': 'fsg_voice', 'label': '配音与口型', 'route': '/postprocess', 'icon': 'volume',
     'spec': '角色参考声音·配音时长不超视频·口型不短于配音', 'status': 'ready'},
    {'key': 'fsg_library', 'label': '素材库/任务库', 'route': '/tasks#library', 'icon': 'package',
     'spec': '按名称归类任务·名称 ≤30 字', 'status': 'ready'},
    {'key': 'fsg_office', 'label': '办公(飞书)投递', 'route': '/tasks#office', 'icon': 'receipt',
     'spec': '办公能力识别·作品库链接解析·作品库原片下载', 'status': 'ready'},
    {'key': 'fsg_tutorial', 'label': '使用教程', 'route': '/tutorial', 'icon': 'book',
     'spec': '本模块全部功能的使用说明', 'status': 'ready'},
]

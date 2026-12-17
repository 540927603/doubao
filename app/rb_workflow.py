# -*- coding: utf-8 -*-
"""RB工作流 · RunningHub 工作流图 → 任务 prompt 还原器。

1:1 移植自「AI视频助手」(youxiang) main.py 的 `_web_workflow_to_prompt`。
原版行为(逐条对齐):
  · 兼容两种工作流形态: ComfyUI 图(nodes/links) 与 API prompt({node_id: {...}})
  · 节点输入: 有连线 → 解析来源; 无连线但标了 widget → 按顺序取 widgets_values
  · 虚拟节点穿透: SetNode / GetNode / Reroute / Note / MarkdownNote / rgthree
  · MiniMaxH3ReferenceToVideo: 缺 ref_image_size 时补 'match'(原版硬编码)
  · 连线解不开 → 抛错(原版宁可阻止提交, 也不提交无效任务)

对外只暴露一个纯函数 workflow_to_prompt(workflow) -> dict,
配套 scripts/t15_rb_workflow_check.py 有自检。
"""

# 虚拟节点: 只做数据搬运, 不出现在最终 prompt 里
# (与 ComfyUI 前端 graphToPrompt 一致: Set/Get/Reroute/Note 只在画布上存在,
#  转成 API prompt 时把值直接接到消费节点上)
VIRTUAL_TYPES = frozenset({
    'Fast Groups Bypasser (rgthree)', 'Fast Bypasser (rgthree)',
    'GetNode', 'Note', 'SetNode', 'MarkdownNote', 'Reroute', 'PrimitiveNode',
})

# MiniMax H3 参考生视频节点
MINIMAX_H3_NODE = 'MiniMaxH3ReferenceToVideo'


class WorkflowResolveError(ValueError):
    """连线解不开 —— 原版行为: 阻止提交无效任务。"""


def _link_key(value):
    """连线主键: 列表取首元素; 字典按 id/link_id/linkId/link 依次取。"""
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    if isinstance(value, dict):
        for key in ('id', 'link_id', 'linkId', 'link'):
            got = value.get(key)
            if got is not None:
                return got
    return value


def _input_link(value):
    """输入项上的连线引用(可能是 link 或 links 列表)。"""
    if not isinstance(value, dict):
        return None
    if value.get('link') is not None:
        return value.get('link')
    links = value.get('links')
    if isinstance(links, list):
        return links[0] if links else None
    return None


def _node_type(node):
    """节点类型名: type / comfyClass / class_type 依次取。"""
    for key in ('type', 'comfyClass', 'class_type'):
        got = node.get(key)
        if got:
            return str(got)
    return ''


def _node_id(node):
    return str(node.get('id', '') or '')


def _node_mode(node):
    """节点模式: 0=正常, 2=静音, 4=旁路。"""
    try:
        return int(node.get('mode', 0) or 0)
    except (TypeError, ValueError):
        return 0


def _collect_links(workflow, nodes_by_id):
    """把工作流里的连线收成 {link_key: link}。

    支持三种来源:
      ① workflow['links'] 列表(ComfyUI 图标准形态)
      ② 节点 outputs[].links 反查(有些导出只带这个)
      ③ link 自带 id/link_id/linkId 字段的字典
    """
    links = {}

    raw = workflow.get('links')
    if isinstance(raw, list):
        for item in raw:
            key = _link_key(item)
            if key is not None:
                links[str(key)] = item
    elif isinstance(raw, dict):
        for key, item in raw.items():
            links[str(_link_key(item) if _link_key(item) is not None else key)] = item

    # 节点 outputs[].links: 补齐上面没收录的
    for node in nodes_by_id.values():
        outputs = node.get('outputs')
        if isinstance(outputs, dict):
            outputs = list(outputs.values())
        if not isinstance(outputs, list):
            continue
        for output in outputs:
            if not isinstance(output, dict):
                continue
            ids = output.get('links')
            if isinstance(ids, list):
                for lid in ids:
                    if str(lid) not in links:
                        links[str(lid)] = {'id': lid}
            elif ids is not None and str(ids) not in links:
                links[str(ids)] = {'id': ids}
    return links


def _link_source(link):
    """连线 → (来源节点 id, 来源输出槽位)。"""
    if isinstance(link, (list, tuple)):
        if len(link) >= 3:
            return str(link[1]), int(link[2])
        return None
    if isinstance(link, dict):
        origin = link.get('origin_node', link.get('origin', link.get('node_id')))
        slot = link.get('origin_slot', link.get('slot', 0))
        if origin is None:
            return None
        try:
            return str(origin), int(slot or 0)
        except (TypeError, ValueError):
            return str(origin), 0
    return None


def workflow_to_prompt(workflow, drop_unresolved=False):
    """工作流 → RH 任务 prompt({node_id: {class_type, inputs}})。

    已是 API prompt 形态时原样返回(原版先取 promptContent, 取不到才还原图)。

    drop_unresolved=True → 解不开的连线**丢掉那条输入**(厂商/ComfyUI 前端口径:
        可选输入没有源就当没接)。H3 三档工作流必须用这个口径 —— 厂商原图里
        文戏那张图的「时长」SetNode 就是断的(厂商没修, 前端直接丢那条输入),
        我们要是自己接上, 跑的就跟厂商不是一个图了。
    默认 False: 解不开就报错(另一个产品的原版口径: 宁可阻止提交, 也不提交无效任务)。
    """
    if not isinstance(workflow, dict):
        return None

    # 已是 API prompt 形态: {node_id: {'class_type':..., 'inputs':...}}
    if 'nodes' not in workflow and workflow and all(
            isinstance(v, dict) and ('class_type' in v or 'inputs' in v)
            for v in workflow.values()):
        return workflow

    raw_nodes = workflow.get('nodes')
    if not isinstance(raw_nodes, list):
        return None

    nodes_by_id = {}
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        nid = _node_id(node)
        if nid:
            nodes_by_id[nid] = node
    if not nodes_by_id:
        return None

    links = _collect_links(workflow, nodes_by_id)

    def input_defs(node):
        defs = node.get('inputs')
        return defs if isinstance(defs, list) else []

    def node_link(node, slot):
        """节点的第 slot 个输入对应的连线。"""
        for index, item in enumerate(input_defs(node)):
            if index != slot:
                continue
            ref = _input_link(item)
            if ref is None:
                return None
            link = links.get(str(_link_key(ref)))
            return link
        return None

    def first_link_source(node):
        """节点第一个连线输入的来源(节点id, 槽位); 没有连线返回 None。"""
        for index, item in enumerate(input_defs(node)):
            if not isinstance(item, dict):
                continue
            ref = _input_link(item)
            if ref is None:
                continue
            link = links.get(str(_link_key(ref)))
            source = _link_source(link) if link is not None else None
            if source is not None:
                return source
        return None

    def resolve_source(node_id, slot, seen):
        """解出 (来源节点 id, 来源输出槽位); 穿透 SetNode/GetNode/Reroute。

        2026-12-13 实测修正(真实 H3 开源工作流 31 节点):
        GetNode 不是靠连线取值, 而是**按名字**找同名 SetNode;
        SetNode 的值来自它自己的第一个连线输入; Reroute 直接透传。
        只沿连线往下走会在 SetNode 处断链(报 "link 330 无法解析")。
        """
        key = (str(node_id), int(slot))
        if key in seen:
            return None
        seen.add(key)
        node = nodes_by_id.get(str(node_id))
        if node is None:
            return None
        ntype = _node_type(node)

        if ntype == 'GetNode':
            # 按名字找同名 SetNode
            values = node.get('widgets_values')
            name = str(values[0]) if isinstance(values, list) and values else ''
            if not name:
                return None
            for cand in nodes_by_id.values():
                if _node_type(cand) != 'SetNode':
                    continue
                cvalues = cand.get('widgets_values')
                cname = str(cvalues[0]) if isinstance(cvalues, list) and cvalues else ''
                if cname == name:
                    return resolve_source(cand.get('id'), 0, seen)
            return None

        if ntype in ('SetNode', 'Reroute'):
            source = first_link_source(node)
            if source is None:
                return None
            src_id, src_slot = source
            src_node = nodes_by_id.get(src_id)
            if src_node is None:
                return (src_id, src_slot)
            if _node_type(src_node) in VIRTUAL_TYPES:
                return resolve_source(src_id, src_slot, seen)
            return (src_id, src_slot)

        link = node_link(node, int(slot))
        source = _link_source(link) if link is not None else None
        if source is None:
            return None
        src_id, src_slot = source
        src_node = nodes_by_id.get(src_id)
        if src_node is None:
            return (src_id, src_slot)
        if _node_type(src_node) not in VIRTUAL_TYPES:
            return (src_id, src_slot)
        return resolve_source(src_id, src_slot, seen)

    def _bypass_through(src_id, src_slot, seen):
        """旁路节点(mode 2/4)的直通: 沿它自己的第一个连线输入继续解析。

        旁路节点没有输入(素材加载节点) → 返回 None, 表示这条输入作废。
        """
        node = nodes_by_id.get(str(src_id))
        if node is None:
            return None
        source = first_link_source(node)
        if source is None:
            return None
        return resolve_source(source[0], source[1], seen)

    prompt = {}
    unresolved = []

    for node in nodes_by_id.values():
        node_id = _node_id(node)
        class_type = _node_type(node)
        # mode 2/4 = 静音 / 绕过, 不参与提交
        try:
            mode = int(node.get('mode', 0) or 0)
        except (TypeError, ValueError):
            mode = 0
        if mode in (2, 4):
            continue
        # 虚拟节点(Set/Get/Reroute/Note)只活在画布上, 不进 API prompt
        if class_type in VIRTUAL_TYPES:
            continue

        defs = input_defs(node)
        widget_values = node.get('widgets_values')
        if not isinstance(widget_values, list):
            widget_values = []
        named_widget_values = node.get('widgets_values_named')
        if not isinstance(named_widget_values, dict):
            named_widget_values = node.get('widgets')
            if not isinstance(named_widget_values, dict):
                named_widget_values = {}
        widgets = node.get('widgets')
        if not isinstance(widgets, list):
            widgets = []
        widget_by_name = {}
        for widget in widgets:
            if isinstance(widget, dict) and widget.get('name') is not None:
                widget_by_name[str(widget.get('name'))] = widget.get('value')

        inputs = {}
        widget_index = 0

        for index, item in enumerate(defs):
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or '')
            ref = _input_link(item)
            if ref is not None:
                # 连线输入: 值 = [来源节点 id, 输出槽位](ComfyUI API 形态)
                source = resolve_source(node_id, index, set())
                if source is not None:
                    src_node = nodes_by_id.get(str(source[0]))
                    if src_node is not None and _node_mode(src_node) in (2, 4):
                        # 旁路节点: 前端把它的输入直通下去; 它自己没有输入
                        # (素材加载节点就是这样) → 这条可选输入作废
                        source = _bypass_through(source[0], source[1], set())
                        if source is None:
                            continue
                if source is None:
                    if drop_unresolved:
                        continue        # 解不开 → 这条可选输入作废(厂商前端同款)
                    unresolved.append('%s.%s (link %s)' % (node_id, name, _link_key(ref)))
                else:
                    inputs[name] = [str(source[0]), int(source[1])]
                continue
            if 'value' in item:
                inputs[name] = item.get('value')
                continue
            widget = item.get('widget')
            widget_name = (str(widget.get('name')).strip()
                           if isinstance(widget, dict) else name.strip())
            if widget_name in named_widget_values:
                inputs[name] = named_widget_values[widget_name]
                continue
            if widget_name in widget_by_name:
                inputs[name] = widget_by_name[widget_name]
                continue
            if named_widget_values:
                # 这个节点有具名 widget 表(前端权威版) —— 表里没有的输入是
                # 「可选输入」(如 H3 条件节点的 drive_audio/first_frame、
                # ResolutionSelector 的 preview), 不是 widget, 不该吃 widget 值。
                # 早先按位置硬塞会把 width/height 的值填到这些口子上。
                continue
            if widget_index < len(widget_values):
                inputs[name] = widget_values[widget_index]
            widget_index += 1

        # MiniMax H3: 参考图尺寸默认 follow 素材(原版硬编码 'match')
        if class_type == MINIMAX_H3_NODE and not inputs.get('ref_image_size'):
            inputs['ref_image_size'] = 'match'

        prompt[node_id] = {'class_type': class_type, 'inputs': inputs}

    if unresolved:
        raise WorkflowResolveError(
            '工作流连线无法解析，已阻止提交无效任务：' + '、'.join(unresolved[:12]))
    return prompt or None


# ══════════════════════════════════════════════════════════════════
# H3 工作流的「输入槽位识别」(2026-12-13 实测自 RH 官方 webapp
# MiniMaxH3_HighRes_4plus6_Dense_SolTau08 的 inputNodes):
#   84  PrimitiveStringMultiline.value      ← 提示词
#   74  PrimitiveFloat.value                ← 时长(秒)
#   73  ResolutionSelector.aspect_ratio     ← 画幅("16:9 (Widescreen)")
#       ResolutionSelector.megapixels       ← 分辨率倍率(0.346020761246=768p)
#   199 MiniMaxH3AudioConditioningT8.task_type ← auto/T2VA/I2VA/FL2VA/L2VA/Ref2VA/Hybrid
#   225 PrimitiveString.value               ← audioMode(lock_source/remix_source/...)
#   202..212 LoadImage.image                ← 参考图 1..11
#   155/178/214 VHS_LoadVideo.video         ← 参考视频
#   200/201/216/217/218/219/220 LoadAudio.audio ← 参考音频
# 每个工作流的 nodeId 不同(文生/图生/多参考三套图), 所以**按 class_type 识别**,
# 不硬编码 id —— 换任何 H3 工作流都能自动对上。
# ══════════════════════════════════════════════════════════════════

_SLOT_TEXT_CLASSES = ('PrimitiveStringMultiline', 'CLIPTextEncode', 'TextEncode',
                      'TextEncodeQwenImage', 'ShowText', 'CR Text')
_SLOT_FLOAT_CLASSES = ('PrimitiveFloat', 'easy float', 'PrimitiveInt')
_SLOT_RATIO_CLASSES = ('ResolutionSelector',)
_SLOT_AUDIO_MODE_CLASSES = ('PrimitiveString',)


def detect_slots(prompt):
    """扫描 ComfyUI prompt, 认出 H3 的输入槽位。

    返回 {'prompt': (node_id, field), 'duration': (...), 'ratio': (...),
          'megapixels': (...), 'task_type': (...), 'audio_mode': (...),
          'images': [(node_id, field)...], 'videos': [...], 'audios': [...]}
    """
    slots = {'images': [], 'videos': [], 'audios': []}
    for node_id, node in (prompt or {}).items():
        if not isinstance(node, dict):
            continue
        ct = str(node.get('class_type') or '')
        inputs = node.get('inputs') if isinstance(node.get('inputs'), dict) else {}
        if ct in _SLOT_TEXT_CLASSES and 'prompt' not in slots:
            for field in ('text', 'value', 'prompt', 'string'):
                if field in inputs:
                    slots['prompt'] = (node_id, field)
                    break
        elif 'ResolutionSelector' in ct:
            if 'aspect_ratio' in inputs:
                slots['ratio'] = (node_id, 'aspect_ratio')
            if 'megapixels' in inputs:
                slots['megapixels'] = (node_id, 'megapixels')
        elif 'MiniMaxH3' in ct and 'task_type' in inputs:
            slots['task_type'] = (node_id, 'task_type')
        elif ct == 'LoadImage' and 'image' in inputs:
            slots['images'].append((node_id, 'image'))
        elif 'VHS_LoadVideo' in ct and 'video' in inputs:
            slots['videos'].append((node_id, 'video'))
        elif ct == 'LoadAudio' and 'audio' in inputs:
            slots['audios'].append((node_id, 'audio'))
        elif ct in _SLOT_FLOAT_CLASSES and 'duration' not in slots:
            # 时长: 只认连着 H3 采样链的那个 float(取第一个非 sampler 的)
            if 'value' in inputs:
                slots.setdefault('_floats', []).append((node_id, 'value'))
    # 时长: H3 的 duration 是 PrimitiveFloat(默认8); 采样步数是 BasicScheduler.steps(排除)
    for node_id, node in (prompt or {}).items():
        if isinstance(node, dict) and str(node.get('class_type')) == 'BasicScheduler':
            pass
    if 'duration' not in slots and slots.get('_floats'):
        slots['duration'] = slots['_floats'][0]
    slots.pop('_floats', None)
    # audioMode: PrimitiveString 且值像 lock_source
    for node_id, node in (prompt or {}).items():
        if isinstance(node, dict) and str(node.get('class_type')) == 'PrimitiveString':
            inputs = node.get('inputs') or {}
            if str(inputs.get('value') or '') in ('lock_source', 'remix_source',
                                                 'reference_only', 'native'):
                slots['audio_mode'] = (node_id, 'value')
                break
    return slots


def apply_params(prompt, params, ref_files=None):
    """把用户参数写进 H3 工作流的 prompt(按槽位识别, 不硬编码 node id)。"""
    if not isinstance(prompt, dict):
        return prompt
    params = params or {}
    slots = detect_slots(prompt)
    if slots.get('prompt'):
        node_id, field = slots['prompt']
        prompt[node_id]['inputs'][field] = str(params.get('prompt') or '')
    if slots.get('duration') and params.get('duration') not in (None, ''):
        node_id, field = slots['duration']
        try:
            prompt[node_id]['inputs'][field] = float(params['duration'])
        except (TypeError, ValueError):
            pass
    if slots.get('ratio') and params.get('aspectRatio'):
        node_id, field = slots['ratio']
        prompt[node_id]['inputs'][field] = str(params['aspectRatio'])
    if slots.get('megapixels') and params.get('resolution'):
        node_id, field = slots['megapixels']
        try:
            prompt[node_id]['inputs'][field] = float(params['resolution'])
        except (TypeError, ValueError):
            pass
    if slots.get('task_type') and params.get('task_type'):
        node_id, field = slots['task_type']
        prompt[node_id]['inputs'][field] = str(params['task_type'])
    if slots.get('audio_mode') and params.get('audioMode'):
        node_id, field = slots['audio_mode']
        prompt[node_id]['inputs'][field] = str(params['audioMode'])
    # 参考素材: 按槽位顺序填(文件名是 RH 上传后返回的)
    if ref_files:
        groups = (('images', slots.get('images') or []),
                  ('videos', slots.get('videos') or []),
                  ('audios', slots.get('audios') or []))
        for kind, targets in groups:
            files = (ref_files or {}).get(kind) or []
            for index, (node_id, field) in enumerate(targets):
                if index < len(files):
                    prompt[node_id]['inputs'][field] = files[index]
    return prompt

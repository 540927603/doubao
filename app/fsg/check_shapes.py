"""检查前端消费 op 返回值的方式, 与后端真实返回形状是否对得上。

坑:后端列表 op 有的返回裸数组(`story.list` → data 是数组),有的返回
`{list:[...]}`(`account.list`)。前端一律写 `d.list` 的话, 裸数组那批
的表格永远是空的 —— 界面看着正常, 数据全空。

做法:
  1. 从 ui/app.js 里抓 `const V = await fsgCall('op', ...)` 及其后续对 V 的属性访问
  2. 真跑一遍该 op(空 payload / 探针 payload), 拿到 data 的真实形状
  3. 比对: 后端给裸数组时前端只能整体用(经 fsgList), 给 dict 时访问的键必须存在

用法: python3 -m app.fsg.check_shapes
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APPJS = os.path.join(ROOT, 'ui', 'app.js')

PROBE = {'id': 1, 'story_id': 1, 'task_id': 1, 'account_id': 1, 'lib_id': 1,
         'queue_id': 1, 'scene_id': 1, 'asset_id': 'a1', 'name': 'x',
         'path': '/tmp/fsg-probe', 'prompt': 'x', 'text': 'x', 'cookie': 'x'}


def _ui_dir():
    import sys as _s
    base = getattr(_s, '_MEIPASS', None)
    if base and os.path.isfile(os.path.join(base, 'ui', 'app.js')):
        return os.path.join(base, 'ui')
    return os.path.join(ROOT, 'ui')


def state_to_op():
    """state 字段 ← 哪个 op 填的。`f.x = fsgList(d)` 且 d 来自 fsgCall('op')。"""
    path = os.path.join(_ui_dir(), 'app.js')
    with open(path, encoding='utf-8') as f:
        js = f.read()
    lines = js.split('\n')
    out = {}
    for i, line in enumerate(lines):
        m = re.search(r"(\w+)\s*=\s*fsgList\((\w+)\)", line)
        if not m:
            continue
        key, var = m.group(1), m.group(2)
        # 往前找这个 var 是在哪儿 await 来的
        for j in range(i, max(i - 6, -1), -1):
            mm = re.search(r"(?:const|let|var)\s+%s\s*=\s*await\s+fsg(?:Call|Do)\('([^']+)'" % re.escape(var), lines[j])
            if mm:
                out.setdefault(key, mm.group(1))
                break
    return out


def template_item_fields():
    """{state 键: {字段: {该字段下的二级字段}}}"""
    path = os.path.join(_ui_dir(), 'index.html')
    with open(path, encoding='utf-8') as f:
        h = f.read()
    start = h.find("page.indexOf('fsg_')")
    end = h.find('<!-- 启动提示', start)
    tpl = h[start:end] if start >= 0 else h
    blocks = re.split(r"(?=<template v-if=\"page === 'fsg_)", tpl)
    out = {}
    for b in blocks:
        for v in re.finditer(r'v-for="([A-Za-z_][A-Za-z0-9_]*)\s+in\s+fsg\.([A-Za-z_][A-Za-z0-9_]*)', b):
            var, lst = v.group(1), v.group(2)
            # 只看这一行(<tr>)里用到的字段 —— 同一页里别的表可能复用同名变量
            seg = b[v.start():]
            e2 = seg.find('</tr>')
            if e2 > 0:
                seg = seg[:e2]
            fields = {}
            for m in re.finditer(r'\b%s\.([A-Za-z_][A-Za-z0-9_]*)' % re.escape(var), seg):
                f = m.group(1)
                before = seg[max(0, m.start() - 3):m.start()]
                after = seg[m.end():m.end() + 3]
                if '||' in before or '||' in after:
                    continue
                fields.setdefault(f, set())
                # 二级: var.field.sub
                for m2 in re.finditer(r'\b%s\.%s\.([A-Za-z_][A-Za-z0-9_]*)'
                                     % (re.escape(var), re.escape(f)), seg):
                    sub = m2.group(1)
                    b2 = seg[max(0, m2.start() - 3):m2.start()]
                    a2 = seg[m2.end():m2.end() + 3]
                    if '||' in b2 or '||' in a2:
                        continue
                    fields[f].add(sub)
            out.setdefault(lst, {}).update(fields)
    return out


def item_keys(op):
    """op 返回的列表项里有哪些键 + 首项样本(取不到返回 (None, None))。"""
    from . import api
    for payload in ('{}', json.dumps(PROBE, ensure_ascii=False)):
        try:
            r = api.dispatch(op, payload)
        except Exception:
            return None, None
        if not isinstance(r, dict) or r.get('ok') is False:
            continue
        d = r.get('data')
        items = None
        if isinstance(d, dict) and isinstance(d.get('list'), list):
            items = d['list']
        elif isinstance(d, list):
            items = d
        if items is None:
            continue
        if not items:
            return None, None    # 空列表验不了
        if isinstance(items[0], dict):
            if not items[0]:
                return None, None      # 空字典验不了
            return set(items[0].keys()), items[0]
        return None, None
    return None


def state_dict_fields():
    """{state 键: {op, 模板里用到的字段}} —— 形如 f.dash = await fsgCall('dashboard.summary')"""
    path = os.path.join(_ui_dir(), 'app.js')
    with open(path, encoding='utf-8') as f:
        js = f.read()
    out = {}
    for m in re.finditer(r"f\.([A-Za-z_][A-Za-z0-9_]*)\s*=\s*await\s+fsg(?:Call|Do)\('([^']+)'", js):
        out.setdefault(m.group(1), m.group(2))
    # 模板里读到的字段
    hpath = os.path.join(_ui_dir(), 'index.html')
    with open(hpath, encoding='utf-8') as f:
        h = f.read()
    st = h.find("page.indexOf('fsg_')")
    en = h.find('<!-- 启动提示', st)
    tpl = h[st:en] if st >= 0 else h
    fields = {}
    for m in re.finditer(r'\bfsg\.([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)', tpl):
        fields.setdefault(m.group(1), set()).add(m.group(2))
    return out, fields


def frontend_sites():
    """[(op, 变量名, 被访问的键集合)]"""
    path = os.path.join(_ui_dir(), 'app.js')
    with open(path, encoding='utf-8') as f:
        lines = f.read().split('\n')
    sites = []
    for i, line in enumerate(lines):
        for m in re.finditer(r"(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*await\s+fsg(?:Call|Do)\('([^']+)'", line):
            var, op = m.group(1), m.group(2)
            keys = set()
            for j in range(i, min(i + 12, len(lines))):
                ln = lines[j]
                if j > i and re.match(r'\s*(async\s+)?function\s', ln):
                    break           # 出了本函数
                if j > i and 'await fsg' in ln:
                    break           # 下一次 op 调用
                if 'fsgList(' + var + ')' in ln:
                    continue          # 整体交给 fsgList, 不算属性访问
                for p in re.finditer(r'\b%s\.([A-Za-z_][A-Za-z0-9_]*)' % re.escape(var), ln):
                    keys.add(p.group(1))
            sites.append((op, var, keys))
    return sites


def backend_shape(op):
    """返回 (kind, keys); kind ∈ list/dict/str/int/None/unknown"""
    from . import api
    for payload in ('{}', json.dumps(PROBE, ensure_ascii=False)):
        try:
            r = api.dispatch(op, payload)
        except Exception:
            return ('unknown', set())
        if not isinstance(r, dict) or r.get('ok') is False:
            continue
        d = r.get('data')
        if isinstance(d, dict):
            return ('dict', set(d.keys()))
        if isinstance(d, list):
            return ('list', set())
        return (type(d).__name__, set())
    return ('unknown', set())


def main():
    sites = frontend_sites()
    bad = []
    seen = set()
    for op, var, keys in sites:
        if (op, tuple(sorted(keys))) in seen:
            continue
        seen.add((op, tuple(sorted(keys))))
        if not keys:
            continue
        kind, dkeys = backend_shape(op)
        print('  [形状] %-22s %-8s %s' % (op, kind, sorted(dkeys)[:8]))
        if kind == 'unknown':
            continue
        if kind == 'list':
            bad.append((op, var, '后端返回裸数组, 前端却按对象取 %s' % sorted(keys)))
            continue
        if kind == 'dict':
            miss = sorted(k for k in keys if k not in dkeys)
            if miss:
                bad.append((op, var, '后端没有这些键: %s (实际有 %s)'
                            % (miss, sorted(dkeys))))
    if bad:
        print('返回形状对不上 %d 处:' % len(bad))
        for op, var, why in bad:
            print('  %-24s %-6s %s' % (op, var, why))
        return 1
    print('返回形状全对: %d 处调用' % len(seen))

    # 模板里列表项用到的字段, 后端得真的有
    s2op = state_to_op()
    item_bad = []
    n_item = 0
    for key, fields in sorted(template_item_fields().items()):
        op = s2op.get(key)
        if not op:
            continue
        n_item += 1
        keys, sample = item_keys(op)
        if keys is None:
            continue
        miss = sorted(f for f in fields if f not in keys)
        if miss:
            item_bad.append((key, op, miss, sorted(keys)))
            continue
        # 二级字段(item.field.sub)
        for f, subs in sorted(fields.items()):
            if not subs or not sample:
                continue
            sub_val = sample.get(f)
            if not isinstance(sub_val, dict):
                continue
            smiss = sorted(x for x in subs if x not in sub_val)
            if smiss:
                item_bad.append((key, op, ['%s.%s' % (f, x) for x in smiss],
                                 sorted(sub_val)))
    # 直接塞进 state 的字典(形如 f.dash = await fsgCall(...)), 核对模板用到的字段
    s2op2, tpl_fields = state_dict_fields()
    dict_bad = []
    n_dict = 0
    for key, op in sorted(s2op2.items()):
        used = tpl_fields.get(key)
        if not used:
            continue
        n_dict += 1
        kind, dkeys = backend_shape(op)
        if kind != 'dict':
            continue
        miss = sorted(f for f in used if f not in dkeys)
        if miss:
            dict_bad.append((key, op, miss, sorted(dkeys)))
    if dict_bad:
        print('state 字典字段对不上 %d 处:' % len(dict_bad))
        for key, op, miss, keys in dict_bad:
            print('  fsg.%-14s op=%-22s 缺 %s (实际 %s)' % (key, op, miss, keys))
        return 1
    print('state 字典字段全对: %d 个' % n_dict)

    if item_bad:
        print('列表项字段对不上 %d 处:' % len(item_bad))
        for key, op, miss, keys in item_bad:
            print('  fsg.%-14s op=%-22s 缺 %s (实际 %s)' % (key, op, miss, keys))
        return 1
    print('列表项字段全对: %d 个列表' % n_item)
    return 0


if __name__ == '__main__':
    sys.exit(main())

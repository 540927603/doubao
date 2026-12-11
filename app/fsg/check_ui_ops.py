"""检查 ui/app.js 里 FSG_ACTIONS / FSG_FIELDS 声明的 op 与参数名是否与 api.py 一致。

前端写错参数名不会报错,只会静默走空参数分支 —— 这个脚本把这种错一次性挑出来。

用法: python3 -m app.fsg.check_ui_ops
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APPJS = os.path.join(ROOT, 'ui', 'app.js')

from . import api  # noqa: E402

# api.py 的 SIMPLE 表: op -> (模块, 函数, 参数规格)
# 参数规格 'int:x' / 'str:x' / 'kw:x' → 参数名 x
SPEC_RE = re.compile(r'^\w+:(.+)$')


def simple_params(op):
    spec = api.SIMPLE.get(op)
    if not spec:
        return None
    out = []
    for a in spec[2]:
        m = SPEC_RE.match(a)
        out.append(m.group(1) if m else a)
    return out


def custom_params(op):
    """CUSTOM op 的入参是 p.get('xxx'),从源码里抓出来。冻结包里没有源码 → 返回 None。"""
    fn = api.CUSTOM.get(op)
    if fn is None:
        return None
    import inspect
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return None
    return sorted(set(re.findall(r"p\.get\('([a-zA-Z0-9_]+)'\)", src)))


def _balanced(src, i):
    """src[i] == '{', 返回配对 '}' 的下标(跳过字符串字面量)。"""
    depth = 0
    q = None
    while i < len(src):
        c = src[i]
        if q:
            if c == '\\':
                i += 2
                continue
            if c == q:
                q = None
        elif c in '"\'':
            q = c
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _top_keys(body):
    """只取对象最外层的键(嵌套对象/数组不展开)。body 不含最外层花括号。"""
    keys, depth = [], 1
    i = 0
    q = None
    while i < len(body):
        c = body[i]
        if q:
            if c == '\\':
                i += 2
                continue
            if c == q:
                q = None
        elif c in '"\'':
            q = c
        elif c in '{[':
            depth += 1
        elif c in '}]':
            depth -= 1
        elif depth == 1 and c == ':':
            m = re.search(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*$', body[:i])
            if m:
                keys.append(m.group(1))
        i += 1
    return keys


def extract_actions(js):
    """从 app.js 抓 FSG_ACTIONS 块: 返回 [(op, [参数名...])]。"""
    start = js.index('const FSG_ACTIONS = {')
    i = js.index('{', start)
    end = _balanced(js, i)
    block = js[start:end]
    out = []
    for m in re.finditer(r"op:\s*'([^']+)'", block):
        op = m.group(1)
        seg = block[m.end():m.end() + 400]
        am = re.search(r'args:\s*\(\)\s*=>\s*\(\s*\{', seg)
        if not am:
            out.append((op, []))
            continue
        b = seg.index('{', am.end() - 1)
        e = _balanced(seg, b)
        out.append((op, _top_keys(seg[b + 1:e]), 'act'))
    return out


def extract_calls(js):
    """抓手写的 fsgDo('op', {...}) / fsgCall('op', {...}) 调用。"""
    out = []
    for m in re.finditer(r"fsg(?:Do|Call)\('([^']+)'\s*,\s*\{", js):
        op = m.group(1)
        b = js.index('{', m.end() - 1)
        e = _balanced(js, b)
        out.append((op, _top_keys(js[b + 1:e]), 'fn'))
    return out


def main():
    with open(APPJS, encoding='utf-8') as f:
        js = f.read()
    actions = extract_actions(js) + extract_calls(js)
    bad = []
    seen = set()
    for op, keys, kind in actions:
        if (op, tuple(keys)) in seen:
            continue
        seen.add((op, tuple(keys)))
        spec = simple_params(op)
        if spec is not None:
            want = set(spec)
            got = set(keys)
            extra = got - want
            if extra:
                bad.append((op, kind, '多余参数 %s' % sorted(extra), '需要 %s' % sorted(want)))
            continue
        cust = custom_params(op)
        if cust is None:
            if op not in api.CUSTOM:
                bad.append((op, kind, 'op 不存在', ''))
            # 冻结包里读不到源码 → 跳过 CUSTOM 的参数名核对
            continue
        extra = set(keys) - set(cust)
        if extra:
            bad.append((op, kind, '多余参数 %s' % sorted(extra), '可接受 %s' % cust))
    if bad:
        print('参数名不一致 %d 处:' % len(bad))
        for op, kind, why, need in bad:
            print('  %-26s %-4s %s %s' % (op, kind, why, need))
        return 1
    print('UI op 参数名全对: %d 处调用' % len(actions))
    return 0


if __name__ == '__main__':
    sys.exit(main())

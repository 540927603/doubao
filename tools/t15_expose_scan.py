# -*- coding: utf-8 -*-
"""第三十七批 · 工具: 扫「模板在调、但没挂到 setup 返回值」的函数。

为什么要有这个(客户 2026-12-23 报的 "navGroupClick is not a function"):
  模板里调一个没 return 出去的名字 → 模板编译成 _ctx.xxx(), 调用 undefined →
  TypeError 被 Vue 错误处理吃掉 → **页面不白屏, 只是那一块 UI 静默不渲染**。
  源码级断言(字符串包含)全绿, 真机一点才炸 —— navGroupClick 挂了整整两个批次。

判定: 只报「app.js 里有函数定义」且「模板里以 NAME( 调用」的名字,
      并排除 v-for 循环变量(那是模板自己的作用域)。

v2 修的 bug(第三十七批):
  老版 setup_exposed() 只按花括号切顶层, 没跳过字符串/注释,
  顶层字段全粘成一大坨 → 正则锚点匹配不到 → 「setup 暴露 0 个」→ 误报 366 个。
  现在按词法扫(跳过字符串/模板串/注释) + 顶层逗号切, 并且
  找不到 setup 返回值时**直接报错退出**, 不再静默返回空集(空集 = 全量误报)。

用法: python3 t15_expose_scan.py <ui 目录>
"""
import os
import re
import sys

# 引号三兄弟: 双引号 / 单引号 / 反引号(模板串)
QUOTES = '"\'\x60'

GLOBALS = set("""
true false null undefined Math Date JSON Number String Boolean Array Object
parseInt parseFloat isNaN encodeURIComponent decodeURIComponent
console window document setTimeout clearTimeout setInterval clearInterval
Promise Map Set Symbol Error
""".split())

NAME_RE = re.compile(r'^([A-Za-z_$][\w$]*)\s*(?::|$)')


def collect_template_ids(html):
    ids = set()
    vfor_vars = set()
    for m in re.finditer(r'(?<![\w:-])([@:v][\w.:-]*)="([^"]*)"', html):
        expr = m.group(2)
        if not expr:
            continue
        for mm in re.finditer(r'(?<![\w.$])([A-Za-z_$][\w$]*)\s*\(', expr):
            ids.add(mm.group(1))
        # v-for="x in y" / "x of y": x 是模板局部变量, y 是模板可见名
        for mm in re.finditer(r'\b(?:in|of)\s+([A-Za-z_$][\w$]*)', expr):
            vfor_vars.add(mm.group(1))
        for mm in re.finditer(r'v-for="\(\s*([A-Za-z_$][\w$]*)\s*,', expr):
            vfor_vars.add(mm.group(1))
    return ids - vfor_vars, vfor_vars


def _skip_literal(src, i, n):
    """src[i] 是引号。返回该字符串字面量之后的下标。"""
    q = src[i]
    i += 1
    while i < n:
        if src[i] == '\\':
            i += 2
            continue
        if src[i] == q:
            return i + 1
        i += 1
    return n


def find_object_end(src, j):
    """j 指向 '{'; 返回匹配的 '}' 下标。跳过字符串/模板串/行注释/块注释。找不到返回 -1。"""
    depth = 0
    i = j
    n = len(src)
    while i < n:
        c = src[i]
        if c in QUOTES:
            i = _skip_literal(src, i, n)
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '/':
            while i < n and src[i] != '\n':
                i += 1
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '*':
            i += 2
            while i + 1 < n and not (src[i] == '*' and src[i + 1] == '/'):
                i += 1
            i += 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def split_top_level(body):
    """按顶层逗号切一段 JS 对象字面量的内容(跳字符串/注释, 括号内不切)。"""
    parts = []
    depth = 0
    cur = []
    i = 0
    n = len(body)
    while i < n:
        c = body[i]
        if c in QUOTES:
            j = _skip_literal(body, i, n)
            cur.append(body[i:j])
            i = j
            continue
        if c == '/' and i + 1 < n and body[i + 1] == '/':
            while i < n and body[i] != '\n':
                i += 1
            continue
        if c == '/' and i + 1 < n and body[i + 1] == '*':
            i += 2
            while i + 1 < n and not (body[i] == '*' and body[i + 1] == '/'):
                i += 1
            i += 2
            continue
        if c in '{([':
            depth += 1
        elif c in '})]':
            depth -= 1
        if c == ',' and depth == 0:
            parts.append(''.join(cur))
            cur = []
            i += 1
            continue
        cur.append(c)
        i += 1
    if cur:
        parts.append(''.join(cur))
    return parts


def obj_names(src, open_brace):
    """取对象字面量 { ... } 顶层的字段名(含 'a: x' 与裸 'a')。"""
    end = find_object_end(src, open_brace)
    if end < 0:
        return set(), -1
    body = src[open_brace + 1:end]
    out = set()
    for part in split_top_level(body):
        part = part.strip()
        if not part or part.startswith('...'):
            continue
        mm = NAME_RE.match(part)
        if mm:
            out.add(mm.group(1))
    return out, end


def setup_exposed(appjs):
    """setup() 返回对象里暴露给模板的名字。找不到就抛异常(不再静默返回空集)。"""
    i = appjs.find('return { ...toRefs(state)')
    if i < 0:
        raise RuntimeError('app.js 里找不到 "return { ...toRefs(state)" —— setup 返回值结构变了, 扫描器要跟着改')
    j = appjs.find('{', i)
    names, _end = obj_names(appjs, j)
    return names


def state_keys_of(appjs):
    """reactive({ ... }) 里 state 的顶层键 —— 通过 ...toRefs(state) 暴露给模板。"""
    keys = set()
    for m in re.finditer(r'(?:const|let|var)\s+state\s*=\s*(?:reactive|ref)\s*\(\s*\{', appjs):
        j = appjs.find('{', m.start())
        names, _ = obj_names(appjs, j)
        keys |= names
    return keys


def defined_names(appjs):
    """app.js 里定义过的函数名(function xxx / const xxx = () => / const xxx = function)。"""
    out = set(re.findall(r'function\s+([A-Za-z_$][\w$]*)\s*\(', appjs))
    for mm in re.finditer(
            r'(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\b|\()',
            appjs):
        out.add(mm.group(1))
    return out


def main():
    ui = sys.argv[1] if len(sys.argv) > 1 else '/www/wwwroot/test15.5ghcy.com/client-src/ui'
    html = open(os.path.join(ui, 'index.html'), encoding='utf-8').read()
    appjs = open(os.path.join(ui, 'app.js'), encoding='utf-8').read()
    used, vfor_vars = collect_template_ids(html)
    try:
        exposed = setup_exposed(appjs)
    except RuntimeError as e:
        print('!! %s' % e)
        return 2
    state_keys = state_keys_of(appjs)
    known = exposed | state_keys | GLOBALS
    defined = defined_names(appjs)
    missing = sorted(x for x in used if x not in known and x in defined)
    print('模板调用的名字 %d 个(v-for 局部变量 %d 个已排除)' % (len(used), len(vfor_vars)))
    print('setup 暴露 %d 个 + state 顶层键 %d 个 + app.js 定义过的函数 %d 个'
          % (len(exposed), len(state_keys), len(defined)))
    if len(exposed) < 50:
        print('!! setup 暴露数异常偏少(%d), 扫描结果不可信' % len(exposed))
        return 2
    if not missing:
        print('OK 模板调用的函数都在 setup 返回名单里(没有漏挂)')
        return 0
    print('\n❌ 模板在调、但没挂到 setup 返回值: %d 个' % len(missing))
    for x in missing:
        print('  %s' % x)
    return 1


if __name__ == '__main__':
    sys.exit(main())

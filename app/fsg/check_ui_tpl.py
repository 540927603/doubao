"""检查 ui/index.html 的 fsg 模板引用的状态字段 / 函数是否真的存在。

模板里写错一个字段名(Vue 3 里 `fsg.foo.bar` 遇 undefined 会直接抛错白屏),
写错一个函数名(setup 没暴露)也是运行时才炸。这两样静态扫得掉。

用法: python3 -m app.fsg.check_ui_tpl
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APPJS = os.path.join(ROOT, 'ui', 'app.js')
HTML = os.path.join(ROOT, 'ui', 'index.html')


def _frozen_fallback(root):
    """冻结包里 ui/ 在 _MEIPASS 根下。"""
    import sys as _s
    base = getattr(_s, '_MEIPASS', None)
    if base and os.path.isfile(os.path.join(base, 'ui', 'app.js')):
        return os.path.join(base, 'ui')
    return root


def load():
    ui = _frozen_fallback(os.path.join(ROOT, 'ui'))
    appjs = os.path.join(ui, 'app.js')
    html = os.path.join(ui, 'index.html')
    if not os.path.isfile(appjs):
        raise SystemExit('找不到 ui/app.js (%s)' % appjs)
    with open(appjs, encoding='utf-8') as f:
        js = f.read()
    with open(html, encoding='utf-8') as f:
        h = f.read()
    return js, h


def _balanced(src, i):
    depth, q = 0, None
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


def _obj_keys(block):
    """对象字面量的顶层键。"""
    keys, depth = [], 1
    i, q = 0, None
    while i < len(block):
        c = block[i]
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
            m = re.search(r'([A-Za-z_][A-Za-z0-9_]*)\s*$', block[:i])
            if m:
                keys.append(m.group(1))
        i += 1
    return keys


def fsg_state_keys(js):
    """state.fsg 初始对象里的键。"""
    m = re.search(r'\bfsg\s*:', js)
    if not m:
        return set()
    i = js.index('{', m.end())
    e = _balanced(js, i)
    return set(_obj_keys(js[i + 1:e]))


def setup_exports(js):
    """setup() return 里暴露的顶层名字(含 ...toRefs(state) 展开的全部 state 键)。"""
    k = js.index('setup(')
    # setup 的 return 是 4 空格缩进, 嵌套函数的 return 缩进更深
    m = re.search(r'\n    return\s*\{', js[k:])
    if not m:
        return set()
    i = js.index('{', k + m.end() - 1)
    e = _balanced(js, i)
    block = js[i + 1:e]
    names = set()
    for mm in re.finditer(r'([A-Za-z_][A-Za-z0-9_]*)\s*(?=,|\s*$)', block):
        names.add(mm.group(1))
    # ...toRefs(state) → state 的所有顶层键都暴露
    st = re.search(r'state\s*:\s*\{', js)
    if st:
        j = js.index('{', st.end())
        je = _balanced(js, j)
        for key in _obj_keys(js[j + 1:je]):
            names.add(key)
    return names


def fsg_form_keys(js):
    """state.fsg.form 里的键(取最后一个 form: —— 对象字面量同名键后者生效)。"""
    m = re.search(r'\bfsg\s*:', js)
    if not m:
        return set()
    i = js.index('{', m.end())
    e = _balanced(js, i)
    block = js[i + 1:e]
    forms = list(re.finditer(r'\bform\s*:\s*\{', block))
    if not forms:
        return set()
    fm = forms[-1]
    j = block.index('{', fm.end() - 1)
    je = _balanced(block, j)
    return set(_obj_keys(block[j + 1:je]))


def main():
    js, html = load()
    # 只看 fsg 页面块
    start = html.find("page.indexOf('fsg_')")
    if start < 0:
        raise SystemExit('找不到 fsg 页面块')
    end = html.find('<!-- 启动提示', start)
    if end < 0:
        end = len(html)
    tpl = html[start:end]

    state_keys = fsg_state_keys(js)
    exports = setup_exports(js)
    # FSG_FIELDS 里定义的 form 字段 + state.fsg.form 的初始键 都算合法
    form_keys = set(re.findall(r"\{k:\s*'([A-Za-z0-9_]+)'", js)) | fsg_form_keys(js)

    # 1) 模板里调用的 fsgXxx(  —— 必须在 setup 暴露
    called = set(re.findall(r'\b(fsg[A-Z][A-Za-z0-9_]*)\s*\(', tpl))
    missing_fn = sorted(c for c in called if c not in exports)

    # 2) 模板里读的 fsg.xxx —— 必须是 state.fsg 的键 或 form 字段
    used = set(re.findall(r'\bfsg\.([A-Za-z_][A-Za-z0-9_]*)', tpl))
    used |= set(re.findall(r'\bfsg\.form\.([A-Za-z_][A-Za-z0-9_]*)', tpl))
    missing_state = sorted(k for k in used if k not in state_keys and k not in form_keys)

    # 3) 菜单 key ↔ 页面模板 ↔ FSG_ACTIONS/FIELDS
    menu_keys = set(re.findall(r"key:\s*'(fsg_[a-z0-9_]+)'", js))
    tmpl_keys = set(re.findall(r"page === '(fsg_[a-z0-9_]+)'", html))
    acts = set(re.findall(r'^\s{6}(fsg_[a-z0-9_]+):\s*\[', js, re.M))
    fields = set(re.findall(r'^\s{6}(fsg_[a-z0-9_]+):\s*\[', js, re.M))
    no_tpl = sorted(menu_keys - tmpl_keys)
    no_act = sorted(menu_keys - acts)
    # 动作表/字段表里的 key 必须对应一个**真实存在的页面**(有模板)。
    # 2026-12-09(用户要求): 「飞书账号」组只留「无限画布」, 其余 17 个 fsg 页面从菜单里去掉了,
    # 但页面模板/动作表原样保留(上架时把子项放回 nav 即可) —— 这种"暂时下架"是正常的,
    # 不能算不一致; 只有指向一个根本不存在的页面才算错。
    stray = sorted((acts | fields) - menu_keys - tmpl_keys)

    bad = False
    if missing_fn:
        bad = True
        print('模板调用了 setup 没暴露的函数 %d 个: %s' % (len(missing_fn), missing_fn))
    if missing_state:
        bad = True
        print('模板读了 fsg 上不存在的状态字段 %d 个: %s' % (len(missing_state), missing_state))
    if no_tpl:
        bad = True
        print('菜单有 key 但页面没有模板: %s' % no_tpl)
    if no_act:
        bad = True
        print('菜单有 key 但 FSG_ACTIONS 没有动作: %s' % no_act)
    if stray:
        bad = True
        print('FSG_ACTIONS/FIELDS 里有菜单之外的 key: %s' % stray)
    # 4) 同一个函数被定义两次 → 后者覆盖前者(实测踩过: fsgLoadDashboard 写 f.dashboard,
    #    模板读 fsg.dash → 工作台整页空白)
    dup = []
    seen_fn = {}
    for m in re.finditer(r'^\s{4}(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(',
                         js, re.M):
        nm = m.group(1)
        seen_fn.setdefault(nm, []).append(m.start())
    for nm, poss in seen_fn.items():
        if len(poss) > 1:
            dup.append(nm)
    if dup:
        bad = True
        print('同名函数被重复定义 %d 个(后者覆盖前者): %s' % (len(dup), sorted(dup)))
    # 5) 动作表的 after 回调 / 模板里调的函数, 必须真的有定义
    defined = set(re.findall(r'^\s{4}(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(',
                             js, re.M))
    afters = set(re.findall(r"after:\s*'([A-Za-z_][A-Za-z0-9_]*)'", js))
    miss_after = sorted(a for a in afters if a not in defined)
    if miss_after:
        bad = True
        print('动作表 after 指向不存在的函数: %s' % miss_after)
    called = set(re.findall(r'\b(fsg[A-Z][A-Za-z0-9_]*)\s*\(', tpl))
    miss_called = sorted(c for c in called if c not in defined)
    if miss_called:
        bad = True
        print('模板调用了不存在的函数: %s' % miss_called)
    if bad:
        return 1
    print('前端模板自检通过: 菜单 %d / 模板 %d / 动作页 %d / 状态字段 %d'
          % (len(menu_keys), len(tmpl_keys), len(acts), len(state_keys)))
    return 0


if __name__ == '__main__':
    sys.exit(main())

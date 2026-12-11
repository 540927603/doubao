"""检查 api.py 的 SIMPLE 表: 参数规格与真实函数签名是否对得上。

SIMPLE 表靠位置传参(spec 里写的名字只决定从 payload 取哪个键),所以:
  · spec 的名字必须和前端传的键一致 —— 那是 check_ui_ops 的活
  · spec 的**个数和顺序**必须和函数签名一致 —— 这里查
  · spec 的类型前缀(int/str/list/obj)必须和函数形参的预期类型一致

对不上时,dispatch 会在运行时 TypeError 或静默传错值。

用法: python3 -m app.fsg.check_ops_sig
"""
import importlib
import inspect
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

from . import api  # noqa: E402

SPEC_RE = re.compile(r'^(\w+):(.+)$')

# 参数名 → 期望的 python 类型关键字
KIND_OK = {
    'int': ('int', 'bool'),
    'str': ('str',),
    'list': ('list', 'tuple'),
    'obj': ('dict', 'list', 'str', 'int', 'float', 'bool'),
    'kw': (),
}


def _sig(fn):
    try:
        return inspect.signature(fn)
    except (TypeError, ValueError):
        return None


def main():
    bad = []
    # 同一个 op 名既在 SIMPLE 又在 CUSTOM -> dispatch 只走 CUSTOM, SIMPLE 那份是死代码
    for op in sorted(set(api.SIMPLE) & set(api.CUSTOM)):
        bad.append((op, 'SIMPLE 与 CUSTOM 同名(dispatch 只走 CUSTOM, SIMPLE 是死代码)'))
    n = 0
    for op, spec in sorted(api.SIMPLE.items()):
        mod_name, fn_name, args = spec
        n += 1
        try:
            mod = importlib.import_module('.' + mod_name, __package__)
        except Exception as e:
            bad.append((op, '模块导不进: %r' % (e,)))
            continue
        fn = getattr(mod, fn_name, None)
        if fn is None:
            bad.append((op, '%s 里没有 %s' % (mod_name, fn_name)))
            continue
        sig = _sig(fn)
        if sig is None:
            continue
        params = list(sig.parameters.values())
        positional = [p for p in params
                      if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
        has_varargs = any(p.kind == p.VAR_POSITIONAL for p in params)
        has_varkw = any(p.kind == p.VAR_KEYWORD for p in params)

        specs = []
        for a in args:
            m = SPEC_RE.match(a)
            if m:
                specs.append((m.group(2), m.group(1)))   # (payload 键, 类型前缀)
            else:
                specs.append((a, 'raw'))

        # 位置参数个数
        npos = sum(1 for _, k in specs if k != 'kw')
        if not has_varargs and npos > len(positional):
            bad.append((op, 'spec 位置参数 %d 个 > 函数形参 %d 个'
                        % (npos, len(positional))))
            continue
        if not has_varargs and npos < len(positional):
            # 形参有默认值时没问题; 全必填则不够
            required = [p for p in positional if p.default is p.empty]
            if npos < len(required):
                bad.append((op, 'spec 只传 %d 个, 函数必填 %d 个'
                            % (npos, len(required))))
            continue

        # 类型前缀 vs 形参默认值/注解
        for i, (key, kind) in enumerate(specs):
            if kind == 'kw':
                if not has_varkw:
                    bad.append((op, '用了 kw: 但 %s 没有 **kwargs' % fn_name))
                continue
            if i >= len(positional):
                break
            p = positional[i]
            ann = p.annotation
            if ann is inspect.Parameter.empty:
                continue
            ann_s = ann if isinstance(ann, str) else getattr(ann, '__name__', '')
            ok = KIND_OK.get(kind)
            if not ok:
                continue
            if ann_s in ok:
                continue
            # int 形参接 str 前缀: 允许(int('5') 也能work), 但 int 形参接 obj 危险
            if kind in ('int', 'str', 'list') and ann_s not in ok:
                bad.append((op, '第 %d 个 spec %s:%s → 形参 %s: %s'
                            % (i + 1, kind, key, p.name, ann_s)))
    if bad:
        print('SIMPLE 表签名对不上 %d 处:' % len(bad))
        for op, why in bad:
            print('  %-26s %s' % (op, why))
        return 1
    print('SIMPLE 表签名全对: %d 条' % n)
    return 0


if __name__ == '__main__':
    sys.exit(main())

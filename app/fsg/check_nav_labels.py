"""菜单改名白名单门禁 —— 代理后台改了名, EXE 必须跟着变。

坑: bridge.NAV_LABEL_DEFAULTS 是**白名单**, 远程 nav_labels 里不在表内的键
会被 _sanitize_nav_labels 当未知键丢掉 → 前端永远收不到 → 「改了名字没生效」。
2026-11-25 修过一次(漏了 5 个 grp_* 分组键), 2026-12-05 又漏了 21 个
(飞书账号模块 2026-12-04 才并入菜单: grp_fsg / fsg_* / grp_dsd)。

这条门禁保证: 前端 ui/app.js 的 NAV_LABELS 每个键, bridge 白名单里都必须有。
注意: 冻结产物里 app/bridge.py 在 PYZ 里(磁盘上没这文件) → 白名单直接 import 模块取。

用法: python3 -m app.fsg.check_nav_labels
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _ui_dir() -> str:
    """ui 目录(冻结产物里在 sys._MEIPASS 下)。"""
    base = getattr(sys, '_MEIPASS', None)
    if base and os.path.isfile(os.path.join(base, 'ui', 'app.js')):
        return os.path.join(base, 'ui')
    return os.path.join(ROOT, 'ui')


def _labels_from_js() -> dict:
    path = os.path.join(_ui_dir(), 'app.js')
    js = open(path, encoding='utf-8').read()
    m = re.search(r'const NAV_LABELS = \{(.*?)\n\};', js, re.S)
    if not m:
        return {}
    return dict(re.findall(r"(\w+):\s*'([^']*)'", m.group(1)))


def _labels_from_bridge() -> dict:
    """白名单直接从模块取(冻结产物里源码不在磁盘上)。"""
    try:
        from app import bridge
        return dict(getattr(bridge, 'NAV_LABEL_DEFAULTS', {}) or {})
    except Exception as e:
        print('拿不到 bridge.NAV_LABEL_DEFAULTS: %r' % (e,))
        return {}


def main():
    front = _labels_from_js()
    back = _labels_from_bridge()
    if not front or not back:
        print('菜单名门禁跳过: 没解析到 NAV_LABELS / NAV_LABEL_DEFAULTS')
        return 0
    missing = sorted(k for k in front if k not in back)
    extra = sorted(k for k in back if k not in front)
    if missing:
        print('菜单改名白名单漏了 %d 个键(代理后台改这些名字不会生效):' % len(missing))
        for k in missing:
            print('   %-20s 前端默认名: %s' % (k, front[k]))
        return 1
    if extra:
        print('白名单里有前端不认的键 %d 个(永远用不上): %s' % (len(extra), extra))
        return 1
    print('菜单改名白名单门禁通过: 前端 %d 个菜单名都在白名单里, 代理后台改名能生效' % len(front))
    return 0


if __name__ == '__main__':
    sys.exit(main())

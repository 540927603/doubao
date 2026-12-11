"""检查 app/fsg/ 里所有 SQL 字面量能不能被 SQLite 解析。

起因: proxy.py 里曾写成 '... proxy_url='' WHERE ...',Python 把 '' 吃成字符串拼接,
SQLite 报 "near WHERE: syntax error"。这种错只在真跑那条路径时才炸。

做法: 把 fsg 的 schema 灌进内存库,把所有 db.ex/q/q1 的 SQL 字面量拿来做
EXPLAIN —— 语法错立刻报出来(表/列缺失不报,那是另一类)。

用法: python3 -m app.fsg.check_sql
"""
import ast
import glob
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

SQL_START = re.compile(r'^(SELECT|INSERT|UPDATE|DELETE|WITH)\s', re.I)


def _schema():
    from . import db
    return db._SCHEMA


def _sql_literals(path):
    """取文件里所有看起来像 SQL 的字符串常量。"""
    out = []
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value.strip()
            if not SQL_START.match(s):
                continue
            if '%' in s or ';' in s:      # 动态拼的模板 / 多语句, 静态验不了
                continue
            out.append((node.lineno, s))
    return out


def main():
    files = sorted(glob.glob(os.path.join(HERE, '*.py')))
    if not files:
        # 冻结包里只有 .pyc, 没有源码 —— 静态扫不了, 别假装通过
        print('SQL 字面量检查跳过(当前环境无 .py 源码, 冻结包内跑不了)')
        return 0
    conn = sqlite3.connect(':memory:')
    conn.executescript(_schema())
    bad = []
    n = 0
    for path in files:
        for lineno, sql in _sql_literals(path):
            n += 1
            try:
                conn.execute('EXPLAIN ' + sql, tuple('?' * sql.count('?')))
            except sqlite3.Error as e:
                msg = str(e)
                # 表/列不存在是「数据没准备好」,不是语法错
                if 'no such table' in msg or 'no such column' in msg:
                    continue
                bad.append((os.path.basename(path), lineno, msg, sql[:90]))
    if bad:
        print('SQL 语法错 %d 处:' % len(bad))
        for f, ln, msg, sql in bad:
            print('  %s:%d  %s\n      %s' % (f, ln, msg, sql))
        return 1
    print('SQL 字面量全可解析: %d 条' % n)
    return 0


if __name__ == '__main__':
    sys.exit(main())

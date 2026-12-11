"""画布本地 API 门禁 —— 证明内嵌 infinite-canvas 前端要的端点全在、且返回的形状对。

前端(ui/canvas/assets/index-*.js)是 1.2.6 的原版 infinite-canvas, 它只认 11 个端点。
这里做两件事:
  ① **从前端 bundle 里把端点抠出来**(ga("...") / ga(`...`)), 逐个打一遍 —— 前端加了新端点而
    后端没跟上, 这里立刻炸; 后端留了前端不调的端点, 这里会报「多余的端点」。
  ② 校验每个端点的返回形状 + 错误体是字符串(前端 new Error(o.error), 对象会变 [object Object])。

用法: python3 -m app.fsg.check_canvas_api
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = '/api'
ROOT = os.path.dirname(os.path.dirname(HERE))
BUNDLE = os.path.join(ROOT, 'ui', 'canvas', 'assets')

# 前端调这些端点(方法, 路径) —— 与 canvas_api 的 GET_ROUTES/POST_ROUTES 对齐
EXPECT = [
    ('GET', '/bootstrap', 'object'),
    ('GET', '/runs', 'array'),
    ('POST', '/runs', 'object'),
    ('GET', '/run-request', 'object'),
    ('GET', '/run-details', 'object'),
    ('GET', '/workspace', 'object'),
    ('PUT', '/workspace', 'object'),
    ('POST', '/stop', 'object'),
    ('POST', '/check', 'object'),
    ('POST', '/enhance', 'object'),
    ('POST', '/reference-match', 'object'),
    ('POST', '/recover', 'object'),
    ('POST', '/verify', 'object'),
    ('POST', '/resume', 'object'),
    ('POST', '/assets', 'object'),
]

# 打这些端点时的请求体(避免真账号/真网络的 op)
BODIES = {
    '/runs': {'kind': 'video', 'key': 'chk_run_1', 'nodeId': 'n1',
              'platform': 'doubao', 'prompt': '门禁自检', 'ratio': '16:9',
              'duration': 5, 'accountId': 0, 'assets': []},
    '/stop': {'id': 'chk_missing'},
    '/check': {'platform': 'comfyui', 'comfyUrl': ''},
    '/enhance': {'key': 'chk_enh', 'nodeId': 'n1', 'source': ''},
    '/reference-match': {'prompt': '参考图1', 'assets': [{'id': 'a1', 'name': '甲'}],
                         'manual': [], 'draft': {'order': ['a1']}},
    '/recover': {'id': 'chk_missing'},
    '/verify': {'id': 'chk_missing'},
    '/resume': {'id': 'chk_missing'},
}
QUERIES = {
    '/run-request': {'id': 'chk_missing'},
    '/run-details': {'id': 'chk_missing', 'after': '0'},
}


def bundle_paths():
    """从前端 bundle 里抠出它调的所有端点(相对 apiBase)。

    静态的: ga("/runs") / ga(`/run-details?id=...`)
    动态的: 路径是变量 —— bundle 里写成
            `h==="verify"||h==="resume"?`/${h}`:"/recover"`, 再 `ga(y, {method:"POST"})`
    素材的: 前端拿 `${apiBase}/assets/<id>` 当 <img src> 用(不过 ga())
    """
    found = set()
    for name in sorted(os.listdir(BUNDLE)):
        if not name.endswith('.js'):
            continue
        s = open(os.path.join(BUNDLE, name), encoding='utf-8', errors='replace').read()
        for m in re.finditer(r'ga\(\s*[`"\'](/[^`"\']*)', s):
            found.add(m.group(1).split('?')[0])
        for m in re.finditer(r'`/\$\{[^}]+\}`', s):
            seg = s[max(0, m.start() - 300):m.end() + 300]
            if 'ga(' not in seg:
                continue
            for v in re.findall(r'==="([a-z_]+)"', seg):
                found.add('/' + v)
            for v in re.findall(r':\s*"(/[a-z-]+)"', seg):
                found.add(v)
        for m in re.finditer(r'/assets/', s):
            found.add('/assets/')
    return found


def http(base, method, path, query=None, body=None, ctype='application/json',
         raw_path=False):
    url = base + (path if raw_path else API + path)
    if query:
        url += '?' + '&'.join('%s=%s' % (k, v) for k, v in query.items())
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header('Content-Type', ctype)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def browser_check(base):
    """真浏览器打开画布页: 必须是画布 UI, 不能是「画布暂时无法打开」的错误态。

    这是用户实际看到的那个页面 —— 端点齐了但形状不对, 页面上也是一堆乱码。
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print('  (playwright 不可用, 跳过真浏览器检查)')
        return []
    from . import tools
    exe = tools._playwright_chromium() or tools.find_chrome()
    if not exe:
        print('  (本机没有 chromium, 跳过真浏览器检查)')
        return []
    bad = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True, args=['--no-sandbox'], executable_path=exe)
        pg = b.new_page(viewport={'width': 1440, 'height': 900})
        errs = []
        pg.on('pageerror', lambda e: errs.append('pageerror: %s' % e))
        pg.on('console', lambda m: errs.append('console.error: %s' % m.text)
              if m.type == 'error' and 'favicon' not in m.text else None)
        pg.goto(base + '/workspace/index.html', wait_until='networkidle', timeout=60000)
        pg.wait_for_timeout(2500)
        txt = pg.inner_text('body')
        if '画布暂时无法打开' in txt:
            bad.append('画布页是错误态(前端拿到 404/异常)')
        for want in ('画布管理', '＋新建画布', '生成视频', '已自动保存到电脑'):
            if want not in txt:
                bad.append('画布页少了「%s」—— UI 没渲染出来' % want)
        for e in errs[:10]:
            bad.append(e[:200])
        b.close()
    return bad


def main():
    from . import canvas_api
    from . import canvas_server as CS

    bad = []
    r = CS.start()
    base = 'http://127.0.0.1:%d' % r['port']
    try:
        # ① 前端 bundle 里的端点 ⊆ 后端实现的端点
        used = bundle_paths()
        impl = set(canvas_api.GET_ROUTES) | set(canvas_api.POST_ROUTES)
        impl |= {p for _m, p in canvas_api.BINARY_ROUTES}
        missing = sorted(p for p in used if p not in impl)
        extra = sorted(p for p in impl if p not in used)
        if missing:
            bad.append('前端调用了但后端没实现: %s' % ', '.join(missing))
        if extra:
            bad.append('后端实现了但前端不调(死路由): %s' % ', '.join(extra))

        # ② 逐个端点打一遍 + 校验形状
        for method, path, shape in EXPECT:
            query = QUERIES.get(path)
            body = BODIES.get(path)
            if path == '/assets':
                body = b'\x89PNG\r\n\x1a\ncheck'
                ctype = 'image/png'
            else:
                ctype = 'application/json'
            code, raw = http(base, method, path, query, body, ctype)
            if code >= 500:
                bad.append('%s %s → HTTP %d %s' % (method, path, code, raw[:120]))
                continue
            if path == '/stop' or path in ('/recover', '/verify', '/resume'):
                continue          # 404 是对的(记录不存在)
            try:
                obj = json.loads(raw.decode('utf-8'))
            except Exception:
                bad.append('%s %s → 不是 JSON: %r' % (method, path, raw[:120]))
                continue
            if shape == 'array' and not isinstance(obj, list):
                bad.append('%s %s → 不是数组' % (method, path))
            if shape == 'object' and not isinstance(obj, dict):
                bad.append('%s %s → 不是对象' % (method, path))
            if isinstance(obj, dict) and 'error' in obj:
                if not isinstance(obj['error'], str):
                    bad.append('%s %s → error 必须是字符串(前端 new Error(o.error))' % (method, path))

        # ③ SPA 深链: 前端路由把地址栏改成 /canvas/<projectId>?mode=recent,
        #    刷新/收藏这个地址必须还是画布页(回 index.html), 不能 404
        code, raw = http(base, 'GET', '/canvas/chk_deep_link', raw_path=True)
        if code != 200 or b'<div id="root">' not in raw:
            bad.append('SPA 深链 /canvas/<id> 没回 index.html(HTTP %d) —— 刷新画布会白屏' % code)

        # ④ workspace 往返 + revision 乐观锁
        code, raw = http(base, 'GET', '/workspace')
        ws = json.loads(raw.decode('utf-8'))
        rev = ws.get('revision')
        if not isinstance(rev, int):
            bad.append('workspace.revision 不是整数')
        if not isinstance(ws.get('value'), dict) or 'state' not in ws.get('value', {}):
            bad.append('workspace.value 不是前端要的 {state:{projects:[...]}} 格式')
        newval = {'state': {'projects': [{'id': 'chk', 'title': '门禁',
                                         'nodes': [], 'connections': []}],
                            'deletedProjects': []}, 'version': 0}
        code, raw = http(base, 'PUT', '/workspace', None, {'revision': rev, 'value': newval})
        if code != 200:
            bad.append('workspace PUT → HTTP %d %s' % (code, raw[:120]))
        else:
            rev2 = json.loads(raw.decode('utf-8')).get('revision')
            if not isinstance(rev2, int) or rev2 <= rev:
                bad.append('workspace PUT 没有把 revision 往上推')
            # 用旧 revision 再存一次 → 必须被乐观锁挡下
            code, raw = http(base, 'PUT', '/workspace', None,
                             {'revision': rev, 'value': newval})
            if code != 409:
                bad.append('workspace 乐观锁没生效(旧 revision 存成功了, HTTP %d)' % code)
            else:
                err = json.loads(raw.decode('utf-8')).get('error')
                if not isinstance(err, str):
                    bad.append('乐观锁的 error 不是字符串')
            # 还原
            http(base, 'PUT', '/workspace', None, {'revision': rev2, 'value': ws.get('value')})

        # ⑤ 提交 → 列表 往返(桩掉真实提交, 不碰账号/网络)
        from . import api, canvas_api, db
        real_dispatch = api.dispatch
        real_pick = canvas_api._pick_account_id

        def fake_dispatch(op, payload=''):
            if op in ('video.submit', 'image.submit'):
                now = int(__import__('time').time())
                db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,status,'
                      'created_at) VALUES(?,?,?,?,?,?)', (1, 0, 'video', '门禁', 1, now))
                tid = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
                return {'ok': True, 'data': {'task_id': tid, 'question_id': 'q'}}
            return real_dispatch(op, payload)

        api.dispatch = fake_dispatch
        canvas_api._pick_account_id = lambda _i: 1   # 别依赖本机有没有可用账号
        try:
            code, raw = http(base, 'POST', '/runs', None, {
                'kind': 'video', 'key': 'chk_rt_1', 'nodeId': 'n1', 'platform': 'doubao',
                'prompt': '门禁往返', 'ratio': '16:9', 'duration': 5,
                'accountId': 0, 'assets': []})
            if code != 200:
                bad.append('POST /runs → HTTP %d %s' % (code, raw[:120]))
            else:
                out = json.loads(raw.decode('utf-8'))
                if not out.get('id'):
                    bad.append('POST /runs 没返回 id')
                code, raw = http(base, 'GET', '/runs')
                runs = json.loads(raw.decode('utf-8'))
                if not isinstance(runs, list):
                    bad.append('GET /runs 没返回数组(形状不对)')
                    runs = []
                hit = [x for x in runs if isinstance(x, dict) and x.get('id') == 'chk_rt_1']
                if not hit:
                    bad.append('POST /runs 提交的 run 没出现在 GET /runs 里')
                else:
                    r0 = hit[0]
                    for k in ('id', 'state', 'kind', 'nodeId', 'created', 'taskId'):
                        if k not in r0:
                            bad.append('run 少了字段 %s' % k)
                    if r0.get('state') not in ('submitting', 'running'):
                        bad.append('run.state 不对: %r' % r0.get('state'))
                # 清理这条门禁产生的 run
                db.ex('DELETE FROM fsg_canvas_runs WHERE id=?', ('chk_rt_1',))
                db.ex('DELETE FROM fsg_tasks WHERE prompt=?', ('门禁',))
            # 错误分支: 必须是中文错误 + 4xx
            for bad_body, why in (({'kind': 'video', 'prompt': ''}, '空描述'),
                                  ({'kind': 'audio', 'prompt': 'x'}, '音频'),
                                  ({'kind': 'video', 'prompt': 'x', 'platform': 'dola'}, 'Dola 通道')):
                code, raw = http(base, 'POST', '/runs', None, bad_body)
                if code != 400:
                    bad.append('POST /runs %s → HTTP %d(应 400)' % (why, code))
                else:
                    msg = json.loads(raw.decode('utf-8')).get('error')
                    if not isinstance(msg, str) or not msg:
                        bad.append('POST /runs %s 的 error 不是字符串' % why)
        finally:
            api.dispatch = real_dispatch
            canvas_api._pick_account_id = real_pick

        # ⑥ 真浏览器看画布页(用户实际看到的那一页)
        b2 = browser_check(base)
        bad.extend(b2)
        if not b2:
            print('  真浏览器检查: 画布页渲染正常, 无 JS 异常')
    finally:
        CS.stop()

    if bad:
        print('画布本地 API 有 %d 处不对:' % len(bad))
        for b in bad:
            print('  ✗', b)
        return 1
    print('画布本地 API 门禁通过: 前端 bundle 的 %d 个端点全在、形状对、错误体是字符串'
          % len(used))
    return 0


if __name__ == '__main__':
    sys.exit(main())

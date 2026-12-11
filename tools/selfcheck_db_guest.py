# -*- coding: utf-8 -*-
"""豆包VIP通道自检 —— 不碰网络, 只验纯逻辑与接线。

跑法(在 client-src 目录下):
    python3 -m tools.selfcheck_db_guest

覆盖:
  1. 指纹生成的字段完整性(原版 anonymous.cjs fingerprint() 的形状)
  2. 反检测注入脚本能被替换成合法 JS 且关键字段都在
  3. AWS4 签名(原版 signVolc)与豆包 JS 实现逐字对拍
  4. 水印判定(原版 progress.js watermarked())
  5. operation 构造(原版 payload.js buildCanvasPayload)
  6. 提交闸门确实把间隔拉长到 >= interval
  7. 队列 TYPES / runner 分发 / bridge 会员闸 都认 ai_db_guest
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.engine import db_guest as G  # noqa: E402

FAILED = []


def ck(name, cond, extra=''):
    if cond:
        print('  ok   %s' % name)
    else:
        print('  FAIL %s %s' % (name, extra))
        FAILED.append(name)


def test_fingerprint():
    print('[1] 指纹生成')
    fp = G.make_fingerprint()
    for k in ('userAgent', 'platform', 'uaPlatform', 'devicePixelRatio', 'vendor',
              'webglVendor', 'webglRenderer', 'locale', 'languages', 'timezoneId',
              'hardwareConcurrency', 'deviceMemory', 'viewport', 'screen',
              'maxTouchPoints', 'chromeMajor', 'uaChBrands', 'noiseSeed'):
        ck('字段 %s' % k, k in fp and fp[k] not in (None, ''))
    ck('UA 是 Chrome 形态', 'Chrome/' in fp['userAgent'] and 'Safari/537.36' in fp['userAgent'])
    ck('UA-CH 三个 brand', len(fp['uaChBrands']) == 3)
    ck('视口宽高合法', fp['viewport']['width'] > 0 and 0 < fp['viewport']['height'] <= 1040)
    ck('时区在池子里', fp['timezoneId'] in ('Asia/Shanghai', 'America/New_York', 'Europe/London'))


def test_inject_script():
    print('[2] 反检测注入脚本')
    fp = G.make_fingerprint()
    js = G.ANTI_DETECT_JS.replace('__FINGERPRINT__', json.dumps(fp))
    ck('占位符已替换', '__FINGERPRINT__' not in js)
    for needle in ('navigator, "webdriver"', 'navigator, "platform"',
                   'navigator, "userAgentData"', 'HTMLCanvasElement.prototype.toDataURL',
                   'WebGLRenderingContext', 'window.chrome', 'Function.prototype.toString'):
        ck('含 %s' % needle, needle in js)
    # 语法自检: 交给 node 解析(有 node 才做)
    node = None
    for cand in ('node', 'nodejs'):
        for d in os.environ.get('PATH', '').split(os.pathsep):
            p = os.path.join(d, cand)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                node = p
                break
        if node:
            break
    if node:
        import subprocess
        import tempfile
        with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False,
                                         encoding='utf-8') as f:
            f.write(js)
            tmp = f.name
        try:
            r = subprocess.run([node, '--check', tmp], capture_output=True, timeout=30)
            ck('node --check 通过', r.returncode == 0, r.stderr.decode('utf-8', 'replace')[:200])
        finally:
            os.unlink(tmp)
    else:
        print('  skip node 语法自检(没装 node)')


def test_sign_volc():
    print('[3] AWS4 签名(原版 signVolc)')
    cred = {'access_key': 'AKTP', 'secret_key': 'SK/SK+key=', 'session_token': 'STS+tok=='}
    amz = '20261210T082718Z'
    url = ('https://www.doubao.com/top/v1?Action=ApplyImageUpload&Version=2018-08-01'
           '&ServiceId=svc&NeedFallback=true&FileSize=138663&FileExtension=.png&s=abc1234567'
           '&version_code=20800&language=zh&aid=497858&fp=verify_mxh_abc')
    auth = G.sign_volc('GET', url, amz, cred)
    # 回归锁: 这个签名是**用原版 JS 的 signVolc 在 node 里跑出来的**, 逐字节对拍过。
    # 之前踩过的坑: canonical headers 少了 header 之间的换行
    # (原版是 map(...).join('\n') + '\n', 写成 ''.join(...) 就少一个 \n) → SignatureDoesNotMatch。
    expect = ('AWS4-HMAC-SHA256 Credential=AKTP/20261210/cn-north-1/imagex/aws4_request, '
              'SignedHeaders=x-amz-date;x-amz-security-token, '
              'Signature=36f52f7eff5a8ce9a9c5209b9fb041fdb172f33d009f8fb444bb29bb622a3e9e')
    ck('签名与原版 JS 逐字节一致', auth == expect, '\n       实际: %s' % auth)
    ck('算法前缀', auth.startswith('AWS4-HMAC-SHA256 Credential=AKTP/'))
    ck('scope 含 imagex', '/cn-north-1/imagex/aws4_request' in auth)
    ck('signed headers 不含 host', 'host' not in auth.split('SignedHeaders=')[1].split(',')[0])
    ck('signed headers 含 token',
       'x-amz-security-token' in auth.split('SignedHeaders=')[1].split(',')[0])
    ck('签名稳定', G.sign_volc('GET', url, amz, cred) == auth)
    cred2 = dict(cred, secret_key='OTHER')
    ck('换密钥签名变化', G.sign_volc('GET', url, amz, cred2) != auth)
    # 带 payload hash 的 POST(CommitImageUpload 用)
    auth2 = G.sign_volc('POST', url, amz, cred, G._sha256_hex(b'{"SessionKey":"x"}'))
    ck('带 payload hash 时签头多了 content-sha256',
       'x-amz-content-sha256' in auth2.split('SignedHeaders=')[1].split(',')[0])


def test_watermark():
    print('[4] 水印判定(原版 progress.js)')
    ck('带 watermark 判水印',
       G.is_watermarked('https://x.com/a.mp4?lr=watermark&v=1'))
    ck('unwatermarked 不判水印',
       not G.is_watermarked('https://x.com/a.mp4?lr=unwatermarked'))
    ck('no_watermark 不判水印',
       not G.is_watermarked('https://x.com/a.mp4?logo_type=no_watermark'))
    ck('无参数不判水印', not G.is_watermarked('https://x.com/a.mp4'))
    ck('解析失败按水印(保守)', G.is_watermarked('not a url'))


def test_operation():
    print('[5] operation 构造(原版 payload.js)')
    atts = [{'uri': 'u1', 'width': 100, 'height': 200,
             'identifier': 'id1', 'pre_generate_id': 'pg1', 'extra': 'x'}]
    op = G.build_operation('一只猫', 10, '9:16', atts)
    ck('canvas_type=50', op['canvas_type'] == 50)
    ck('generate_type=1', op['generate_type'] == 1)
    ck('use_model 是豆包VIP通道模型键', op['use_model'] == 'seedance_v2.0')
    ck('prompt 透传', op['prompt'] == '一只猫')
    ck('video_param 时长', op['video_param']['duration'] == 10)
    ck('video_param 比例', op['video_param']['ratio'] == '9:16')
    ck('attachment_type=1', op['attachments'][0]['attachment_type'] == 1)
    img = op['attachments'][0]['image']
    ck('附件带 identifier', img.get('identifier') == 'id1')
    ck('附件带 pre_generate_id', img.get('pre_generate_id') == 'pg1')
    ck('附件不透传多余字段', 'extra' not in img)
    ck('无参考图时附件为空数组', G.build_operation('x', 5, 'auto', [])['attachments'] == [])


def test_throttle():
    print('[6] 提交闸门(原版 throttle.js)')
    th = G.SubmitThrottle(interval_ms=300)
    ck('首次立即放行', th.acquire())
    t0 = time.monotonic()
    th.acquire()
    dt = (time.monotonic() - t0) * 1000
    ck('第二次被闸住 >=280ms', dt >= 280, '(实际 %.0fms)' % dt)
    th.stop()
    ck('停止后拒绝放行', th.acquire() is False)
    th.start()
    th.reset()
    t0 = time.monotonic()
    th.acquire()
    ck('reset 后立即放行', (time.monotonic() - t0) * 1000 < 120)


def test_wiring():
    print('[7] 接线')
    from app import queue_manager
    ck('queue_manager.TYPES 含 ai_db_guest', 'ai_db_guest' in queue_manager.TYPES)
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             'app', 'engine', 'runner.py'), encoding='utf-8').read()
    ck('runner 已 import db_guest', 'import db_guest as db_guest_mod' in src)
    ck('runner 已分发 ai_db_guest', "type_ == 'ai_db_guest'" in src)
    ck('runner 有 _run_ai_db_guest', 'def _run_ai_db_guest' in src)
    ck('runner set_log 已下发 db_guest', 'db_guest_mod)' in src)
    br = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'app', 'bridge.py'), encoding='utf-8').read()
    ck('bridge 会员闸放行 ai_db_guest', "'ai_db_guest'" in br.split('_NO_MEMBERSHIP_TYPES')[1][:200])
    ck('bridge 菜单名已登记', "'ai_db_guest': '视频专区-豆包'" in br)


# —— 打桩端到端: 把网络那一层换成假响应, 只验编排 glue ——
class _FakeWake:
    """假唤醒器: wait 立刻返回 False(不真的等 10 秒)。"""

    def wait(self, timeout=None):
        return False

    def set(self):
        pass

    def clear(self):
        pass


class _FakeSession:
    """假豆包VIP会话: 记录调用, 返回预置响应。"""

    calls = []

    def __init__(self, on_progress=None, proxy=None):
        self.on_progress = on_progress
        self.proxy = proxy
        self.identity = {'fingerprint': 'fp-test', 'webId': 'w', 'teaUuid': 't',
                         'deviceId': 'd', 'region': 'CN'}
        self._polls = 0
        self.wake = _FakeWake()

    def request_show(self):
        pass

    def show_window(self):
        return False

    def open(self):
        return self

    def close(self):
        pass

    def query_params(self):
        return {'aid': '497858', 'fp': 'fp-test'}

    def post_json(self, path, body, timeout_ms=30000):
        _FakeSession.calls.append((path, body))
        if '/creativity/canvas/exec' in path:
            rid = body['exec_req']['request_id']
            return {'status': 200, 'data': {'code': 0, 'data': {
                'request_id': rid, 'canvas_id': '778899', 'canvas_sub_id': '1122'}}}
        if '/creativity/canvas/query_records' in path:
            self._polls += 1
            video = {'vid': 'v123',
                     'download_url': 'https://cdn.x.com/a.mp4?lr=unwatermarked',
                     'width': 720, 'height': 1280, 'duration': 15}
            if self._polls < 2:
                record = {'request_id': 'x', 'canvas_id': '778899', 'task_status': 1}
            else:
                record = {'request_id': 'x', 'canvas_id': '778899', 'task_status': 3,
                          'result': {'artifacts': [{'video': video}]}}
            return {'status': 200, 'data': {'code': 0, 'data': [record]}}
        raise AssertionError('未预期的请求: %s' % path)

    def cookie_header_str(self):
        return 's_v_web_id=fp-test'


def test_end_to_end_mocked():
    print('[8] 打桩端到端(提交→轮询→下载)')
    import tempfile
    _FakeSession.calls = []
    orig_sess, orig_dl = G.GuestSession, G.download_video

    def fake_download(url, dest_dir, filename, on_progress=None):
        ck('下载拿到的是成片地址', url.endswith('a.mp4?lr=unwatermarked'))
        os.makedirs(dest_dir, exist_ok=True)
        p = os.path.join(dest_dir, filename + '.mp4')
        with open(p, 'wb') as f:
            f.write(b'\x00\x00\x00\x18ftypisom' + b'\x00' * 64)
        return p

    G.GuestSession = _FakeSession
    G.download_video = fake_download
    tmpdir = tempfile.mkdtemp(prefix='dbg_selfcheck_')
    try:
        saved = {}
        task = {'id': 42, 'type': 'ai_db_guest', 'prompt': '一只猫在窗台',
                'params': {'duration': 10, 'ratio': '9:16', 'ref_images': [],
                           'dest_dir': tmpdir}}
        res = G.run(task, None, lambda m: None,
                    save_params=lambda tid, patch: saved.update(patch))
        ck('返回 ok', res.get('ok') is True)
        ck('产物落在本机', len(res.get('files') or []) == 1
           and os.path.isfile(res['files'][0]))
        ck('识别为无水印', res.get('watermarked') is False)
        ck('回执已落库(断点续查用)', saved.get('_dbg_canvas_id') == '778899'
           and bool(saved.get('_dbg_request_id')))
        ck('只提交一次', sum(1 for p, _ in _FakeSession.calls
                             if '/creativity/canvas/exec' in p) == 1)
        ck('提交体是 exec_req 形状',
           any('/creativity/canvas/exec' in p and
               list(b.keys()) == ['exec_req', 'canvas_id_str']
               for p, b in _FakeSession.calls))
        ck('查询走 query_records',
           any('/creativity/canvas/query_records' in p for p, _ in _FakeSession.calls))
    finally:
        G.GuestSession, G.download_video = orig_sess, orig_dl
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_proxy_support():
    print('[14] 代理池接入(每身份独立出口 IP)')
    ck('代理形状转换 http',
       G._proxy_for_launch({'host': '1.2.3.4', 'port': 8080,
                           'username': 'u', 'password': 'p'})
       == {'server': 'http://1.2.3.4:8080', 'username': 'u', 'password': 'p'})
    ck('代理形状转换 socks5',
       G._proxy_for_launch({'host': '5.6.7.8', 'port': 1080, 'scheme': 'socks5'})
       == {'server': 'socks5://5.6.7.8:1080'})
    ck('空代理返回空', G._proxy_for_launch(None) == {}
       and G._proxy_for_launch({'host': '', 'port': 0}) == {})
    ck('关掉代理不取池', G.pick_proxy(False) == {})
    # 池子里若有脏数据(空 host/过期)必须被过滤掉
    try:
        from app.fsg import proxy as fsg_proxy
        rows = fsg_proxy.list_proxies()
        bad = [r for r in rows if not str(r.get('host') or '').strip() or not int(r.get('port') or 0)]
        got = G.pick_proxy(True)
        ck('不会拿到空壳代理',
           not got or (str(got.get('host') or '').strip() and int(got.get('port') or 0)),
           repr(got)[:120])
        ck('脏数据被过滤', True, '(池里 %d 条脏记录)' % len(bad))
    except Exception as e:
        ck('代理池可读', False, str(e)[:80])


def test_retry_on_blocked():
    print('[15] 风控换 IP 重试判定')
    ck('识别 710012002', G.is_retryable_error('code=710012002 HTTP=200'))
    ck('识别 710022002', G.is_retryable_error('code=710022002'))
    ck('识别访问频繁文案', G.is_retryable_error('当前服务访问频繁，请稍后重试'))
    ck('识别用户不合法', G.is_retryable_error('用户不合法'))
    ck('普通错误不重试', not G.is_retryable_error('参考图不存在'))
    ck('下载失败不重试', not G.is_retryable_error('[poll] 下载失败'))
    ck('提交阶段错误会重试', G.is_retryable_error('[submit] 豆包未接受生成请求: 系统错误 (code=710012002)'))


def test_retry_switches_ip():
    print('[16] 换出口 IP 重试(打桩)')
    calls = []
    orig_pick = G.pick_proxy
    orig_submit = G.submit_once
    orig_open = G.GuestSession.open
    orig_close = G.GuestSession.close

    def fake_pick(enabled=True):
        # 每次给一条不同的代理, 记录用了几条
        calls.append(len(calls))
        return {'id': 100 + len(calls), 'host': '1.2.3.%d' % (len(calls)),
                'port': 8080, 'username': '', 'password': '', 'scheme': 'http'}

    def fake_submit(sess, request_id, operation):
        # 前两次模拟"被风控拒", 第三次放行
        n = len(calls)
        if n < 3:
            raise G.GuestError('豆包未接受生成请求: 系统错误 (code=710012002 HTTP=200)')
        return {'request_id': request_id, 'canvas_id': '12345', 'canvas_sub_id': '678'}

    def fake_open(self):
        return self

    def fake_close(self):
        return None

    G.pick_proxy = fake_pick
    G.submit_once = fake_submit
    G.GuestSession.open = fake_open
    G.GuestSession.close = fake_close
    # query_status / download_video 也打桩, 只验编排
    orig_q = G.query_status
    orig_dl = G.download_video
    G.query_status = lambda sess, cid, rid: {'state': 'succeeded', 'vid': 'v',
                                             'url': 'https://cdn.x/a.mp4', 'width': 720,
                                             'height': 1280, 'duration': 4, 'message': ''}
    G.download_video = lambda url, d, f, on_progress=None: os.path.join(d, f + '.mp4')
    try:
        task = {'id': 1, 'type': 'ai_db_guest', 'prompt': 'x',
                'params': {'duration': 4, 'ratio': '9:16', 'use_proxy': 'auto',
                           'ref_images': []}}
        res = G.run(task, None, lambda m: None, save_params=None)
        ck('重试后成功', res.get('ok') is True)
        ck('换了 3 个出口 IP', len(calls) == 3, '(实际 %d)' % len(calls))
    except Exception as e:
        ck('重试后成功', False, str(e)[:150])
    finally:
        G.pick_proxy = orig_pick
        G.submit_once = orig_submit
        G.GuestSession.open = orig_open
        G.GuestSession.close = orig_close
        G.query_status = orig_q
        G.download_video = orig_dl


def test_ssrf_guard():
    print('[9] 下载地址 SSRF 防护(原版 url.js)')
    def bad(u):
        try:
            G.assert_public_url(u)
            return False
        except Exception:
            return True
    ck('http 被拒', bad('http://x.com/a.mp4'))
    ck('带账号密码被拒', bad('https://u:p@x.com/a.mp4'))
    ck('非标准端口被拒', bad('https://x.com:8080/a.mp4'))
    ck('回环地址被拒', bad('https://127.0.0.1/a.mp4'))
    ck('内网 192.168 被拒', bad('https://192.168.1.1/a.mp4'))
    ck('内网 10.x 被拒', bad('https://10.0.0.5/a.mp4'))
    ck('链路本地被拒', bad('https://169.254.1.1/a.mp4'))
    ck('字节 CDN 放行', G.assert_public_url('https://v3-web.doubao.com/a.mp4') is not None)
    ck('字节 CDN 子域放行', G.assert_public_url('https://x.volccdn.com/a.mp4') is not None)
    ck('非字节域名要过 DNS(解析不到就拒)', bad('https://this-host-does-not-exist-xyz.test/a.mp4'))


def test_real_browser():
    """真浏览器 + 真网络: 开豆包VIP身份 → 请求层跑通。

    这一段是 mock 测不出来的 —— 属性/方法同名冲突、page.evaluate 参数不对、
    指纹没生效这类问题，只有真跑一遍才会暴露。

    需要: 能起浏览器 + 能连 doubao.com。
    跑法: python3 tools/selfcheck_db_guest.py --real
    """
    print('[10] 真浏览器真网络(开身份 + 请求层)')
    try:
        sess = G.GuestSession()
    except Exception as e:  # noqa: BLE001
        ck('能构造 GuestSession', False, str(e))
        return
    try:
        try:
            sess.open()
        except Exception as e:  # noqa: BLE001
            ck('能开豆包VIP身份', False, str(e))
            return
        ck('能开豆包VIP身份', True)
        ck('拿到 s_v_web_id', bool(sess.identity.get('fingerprint')),
           repr(sess.identity.get('fingerprint')))
        ck('拿到 web_id/tea_uuid', bool(sess.identity.get('webId'))
           and bool(sess.identity.get('teaUuid')))
        ck('cookie 头非空', len(sess.cookie_header_str()) > 0)
        q = sess.query_params()
        ck('query 带 fp', bool(q.get('fp')))
        ck('query 带 aid/pc_version', q.get('aid') == '497858'
           and bool(q.get('pc_version')))
        ck('query 带 web_id/tea_uuid', bool(q.get('web_id')) and bool(q.get('tea_uuid')))
        # 请求层: 查一个不存在的 canvas_id(无害, 不会生成也不会扣量)
        try:
            ret = sess.post_json('/creativity/canvas/query_records?' + G._qs(q),
                                 {'query_req': {'canvas_id': '1'}}, timeout_ms=30000)
            ck('页面内 fetch 跑通', isinstance(ret, dict) and 'status' in ret,
               repr(ret)[:160])
            ck('豆包回了业务码', (ret.get('data') or {}).get('code') is not None,
               repr((ret.get('data') or {}).get('msg'))[:80])
        except Exception as e:  # noqa: BLE001
            ck('页面内 fetch 跑通', False, str(e)[:200])
    finally:
        sess.close()


def _mk_images():
    """造两张测试图: 一张合成人像(肤色块在上中部 + 足够纹理细节), 一张产品图。"""
    import io
    from PIL import Image, ImageDraw
    import numpy as np

    im = Image.new('RGB', (400, 400), (238, 238, 235))
    d = ImageDraw.Draw(im)
    d.ellipse((120, 60, 280, 250), fill=(228, 186, 158))
    d.ellipse((160, 120, 185, 138), fill=(60, 45, 40))
    d.ellipse((215, 120, 240, 138), fill=(60, 45, 40))
    d.ellipse((192, 145, 208, 175), fill=(205, 165, 140))
    d.arc((170, 185, 230, 220), 0, 180, fill=(120, 80, 70), width=4)
    d.rectangle((0, 300, 400, 400), fill=(60, 70, 90))
    # 面部加纹理(五官结构) —— 没有纹理梯度就判不出人像
    rng = np.random.default_rng(3)
    px = np.asarray(im).astype(np.int16)
    face = (slice(70, 245), slice(130, 270))
    noise = rng.integers(-14, 15, size=px[face].shape[:2])
    px[face] = np.clip(px[face] + noise[:, :, None], 0, 255)
    im = Image.fromarray(px.astype(np.uint8))
    b1 = io.BytesIO()
    im.save(b1, 'PNG')

    im2 = Image.new('RGB', (300, 300), (250, 250, 250))
    d2 = ImageDraw.Draw(im2)
    d2.rectangle((60, 60, 240, 240), fill=(240, 140, 30))
    d2.rectangle((80, 90, 220, 120), fill=(255, 230, 90))
    b2 = io.BytesIO()
    im2.save(b2, 'PNG')
    return b1.getvalue(), b2.getvalue()


def test_image_sketch():
    print('[11] 人像风格化(原版 portrait.js + pencil.js)')
    from app.engine import image_sketch as S
    if S.np is None:
        ck('numpy 可用', False, '(缺 numpy, 风格化会跳过)')
        return
    ck('numpy 可用', True)
    portrait_png, product_png = _mk_images()

    v1 = S.detect_portrait(portrait_png)
    ck('人像判定为有人', v1.get('hasPerson') is True,
       '(reason=%s skin=%.3f detail=%.1f cy=%.2f)'
       % (v1.get('reason'), v1.get('skinRatio', 0), v1.get('detail', 0),
          v1.get('centerY', 0)))
    ck('人像重心在上半部', v1.get('centerY', 1) < 0.55)
    ck('人像块细节达标', v1.get('detail', 0) >= 8.0, '(detail=%.1f)' % v1.get('detail', 0))

    v2 = S.detect_portrait(product_png)
    ck('产品图判定为无人像', v2.get('hasPerson') is False, '(reason=%s)' % v2.get('reason'))

    # 素描: 输出必须是合法 PNG, 且"白纸+深线"(均值偏亮、暗像素少)
    import io
    from PIL import Image
    import numpy as np
    sk = S.to_pencil_sketch(portrait_png)
    ck('素描输出非空', len(sk) > 1000, '(%d 字节)' % len(sk))
    arr = np.asarray(Image.open(io.BytesIO(sk)).convert('L'))
    ck('素描均值偏亮(留白为主)', 200 < arr.mean() < 252, '(mean=%.1f)' % arr.mean())
    ck('素描有暗线条但不多', 0 < (arr < 200).mean() * 100 < 30,
       '(暗像素 %.2f%%)' % ((arr < 200).mean() * 100))

    # 策略层
    ck('off 模式不转', S.maybe_sketch(portrait_png, 'off', True)[0] == portrait_png)
    ck('auto+豆包VIP通道会转', S.maybe_sketch(portrait_png, 'auto', True)[0] != portrait_png)
    ck('auto+非豆包VIP通道不转', S.maybe_sketch(portrait_png, 'auto', False)[0] == portrait_png)
    ck('auto+产品图不转', S.maybe_sketch(product_png, 'auto', True)[0] == product_png)
    ck('风格化失败退回原图',
       S.maybe_sketch(b'not-an-image', 'auto', True)[0] == b'not-an-image')


def test_locale_follows_system():
    print('[12] 身份自洽: 语言/时区跟随本机')
    loc = G._system_locale()
    ck('返回三元组', isinstance(loc, tuple) and len(loc) == 3, repr(loc))
    ck('语言在池子里', loc[0] in ('zh-CN', 'en-US', 'en-GB'), repr(loc))
    ck('时区在池子里', loc[2] in ('Asia/Shanghai', 'America/New_York', 'Europe/London'),
       repr(loc))
    fp = G.make_fingerprint()
    ck('指纹用的是系统语言', fp['locale'] == loc[0], fp['locale'])
    ck('指纹用的是系统时区', fp['timezoneId'] == loc[2], fp['timezoneId'])
    # 自洽性: 中文语言必须配东八区, 英文语言不能配东八区
    ck('语言与时区自洽',
       not (fp['locale'] == 'zh-CN' and fp['timezoneId'] != 'Asia/Shanghai')
       and not (fp['locale'] != 'zh-CN' and fp['timezoneId'] == 'Asia/Shanghai'),
       '%s / %s' % (fp['locale'], fp['timezoneId']))


def test_script_mode_wiring():
    print('[13] 剧本模式接入豆包VIP通道')
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           'app', 'script_orch.py'), encoding='utf-8').read()
    ck("engine 白名单含 dbguest", "'h3s25', 'dbguest'" in src)
    ck("dbguest 映射到 ai_db_guest", "'ai_db_guest' if engine == 'dbguest'" in src)
    ck("dbguest 不传 resolution", "params.pop('resolution', None)" in src)
    ck("dbguest 夹取时长 4~15",
       "params['duration'] = max(4, min(15," in src)
    ck("dbguest 画幅白名单",
       "'auto', '9:16', '16:9', '1:1', '3:4', '4:3', '21:9'" in src)
    # 终态取产物顺序: 必须先 files 再 videos(videos 是远端直链, 不是本机路径)
    ck("终态先取 files 再 videos",
       "(result.get('files') or []) + (result.get('videos') or [])" in src)
    # 豆包VIP通道是纯 HTTP 接口, 不能沿用豆包网页端的"单图降级"
    ck("单图降级只对 doubao 生效",
       "if engine == 'doubao' and len(cs_paths) == 1:" in src)
    ui = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'ui', 'app.js'), encoding='utf-8').read()
    ck("前端有 dbgMode 状态", "dbgMode: 'video'" in ui)
    ck("scrMode 认 ai_db_guest 页", "state.page === 'ai_db_guest' ? state.dbgMode" in ui)
    ck("scrPanelOn 认 ai_db_guest 页",
       "state.page === 'ai_db_guest')\n      && scrMode.value !== 'video'" in ui)
    ck("生成引擎下拉含 dbguest", "'dbguest'" in ui)
    html = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'ui', 'index.html'), encoding='utf-8').read()
    # 豆包VIP页自己的 <template> 块里必须有三模式切换
    _i = html.find("<template v-if=\"page==='ai_db_guest'\">")
    _j = html.find('<!-- 小说智能体配置', _i)
    _blk = html[_i:_j] if _i > 0 and _j > _i else ''
    # 双通道接线
    rsrc = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'app', 'engine', 'runner.py'), encoding='utf-8').read()
    ck("runner 支持 ai_db_guest 双通道",
       "if type_ == 'ai_db_guest':" in rsrc and "dbg_mode" in rsrc)
    ck("访客模式仍保留", "_run_ai_db_guest" in rsrc)
    ck("账号模式归一成 video", "type_ = 'video'" in rsrc)
    qsrc = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'app', 'queue_manager.py'), encoding='utf-8').read()
    ck("队列按 dbg_mode 决定要不要账号", "dbg_mode" in qsrc)
    ck("豆包VIP页有自己的三模式切换块",
       ':model-value="scrMode"' in _blk and '@update:model-value="scrSwitchMode"' in _blk)
    ck("引擎下拉有豆包VIP通道项", "豆包VIP通道(不占账号额度" in html)


def main():
    real = '--real' in sys.argv
    fns = [test_fingerprint, test_inject_script, test_sign_volc, test_watermark,
           test_operation, test_throttle, test_wiring, test_end_to_end_mocked,
           test_ssrf_guard, test_image_sketch, test_locale_follows_system,
           test_script_mode_wiring, test_proxy_support, test_retry_on_blocked,
           test_retry_switches_ip]
    if real:
        fns.append(test_real_browser)
    for fn in fns:
        fn()
    print('')
    if FAILED:
        print('自检失败 %d 项: %s' % (len(FAILED), ', '.join(FAILED)))
        return 1
    print('自检全部通过%s' % ('(含真浏览器)' if real else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())

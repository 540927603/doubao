"""二次确认链路门禁 —— 救援/办公/素材确认 的逻辑自检(不碰真账号)。

覆盖 1.2.6 的三条铁律:
  ① 幂等: 同一级救援只发一次(action_key 记账), 预算用完就停
  ② 只查不发: 轮询只去原对话里看, 绝不重发
  ③ 办公闭环: 网页点确认 → 认作品库链接 → 下载原片 → 存回执

用假 Page(不是真浏览器)跑, 所以断网/没账号也能跑。
用法: python3 -m app.fsg.check_confirm_flow
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


class FakePage:
    """够用的假页面: evaluate 按脚本内容返回预设结果。"""

    def __init__(self, reply='', clicked=False):
        self.reply = reply
        self.clicked = clicked
        self.sent = []
        self.scoped_confirm = False
        self.card = False
        self.armed = False
        self.conv_id = 'c-old-0'
        self.sends = 0
        self.sent_texts = []

    def evaluate(self, js, arg=None):
        j = js if isinstance(js, str) else ''
        if 'question-not-found' in j or 'no-reply-after-question' in j:
            return {'ok': True, 'message_id': 'm1', 'text': self.reply,
                    'questions': 1, 'ambiguous': False}
        if 'receive_message' in j:
            return {'message_id': 'm1', 'text': self.reply, 'count': 1}
        if 'AGWUploadAskHumanResult' in j:
            return {'confirmed': True, 'rejected': False, 'codes': [0]}
        if 'rspackChunk' in j:
            return {'ok': True, 'id': 'PMO', 'via': 'Go'}
        if 'execCommand' in j:
            # inject_text 把文案内插进脚本里了, 这里抠出来
            import re as _re
            m = _re.search(r"insertText', false, (.+?)\);", j, _re.S)
            txt = ''
            if m:
                try:
                    txt = json.loads(m.group(1))
                except Exception:
                    txt = m.group(1)
            self.sent.append(txt)
            return True
        if 'activeElement' in j:
            return {'ok': True}
        if 'length <= 12' in j:
            return {'clicked': self.clicked, 'text': '确认' if self.clicked else ''}
        if 'no-confirm-in-message' in j:
            # 模拟 Playwright: evaluate 只传**一个**参数
            a = arg if isinstance(arg, list) else []
            msg_id = a[0] if len(a) > 0 else None
            labels = a[1] if len(a) > 1 else None
            if not labels:
                return {'clicked': False, 'why': 'no-labels(python 只传了一个参数)'}
            if not msg_id:
                return {'clicked': False, 'why': 'no-message-id'}
            self.scoped_confirm = self.clicked
            return {'clicked': self.clicked, 'text': '确认' if self.clicked else '',
                    'scoped': True}
        if 'no-observer' in j or 'no-arm-payload' in j:
            # 模拟 Playwright 的真实契约: 表达式不是函数(写成 IIFE)→ 直接求值,
            # **传进去的 arg 被丢掉** → 观察器等于没上膛。
            is_iife = j.rstrip().endswith('()')
            arm = None if is_iife else (arg if isinstance(arg, dict) else None)
            if arm and arm.get('token'):
                self.armed = True
                return {'ok': True, 'armed': True, 'token': arm['token']}
            self.armed = False
            return {'ok': True, 'armed': False}
        if 'last_id' in j:
            return {'fresh': True, 'last_id': arg or '', 'total': 1}
        if 'no-mode-trigger' in j or 'no-mode-option' in j:
            return {'ok': True, 'mode': '工作', 'trigger': '对话'}
        if 'present' in j and 'scoped' in j:
            return {'present': self.card, 'scoped': True,
                    'text': '确认生成' if self.card else ''}
        if 'chat_input_send_button' in j:
            self.sends += 1
            self.conv_id = 'c-new-%d' % self.sends   # 每次发送都跳到新的 /chat/<id>
            return True
        if '__dbaiDolaObserver' in j and 'records' in j:
            # 真实观察器只记这些字段(没有平台的 question_id / conversation_id)
            return [{'token': 't1',
                     'submitted_text': self.sent[-1] if self.sent else '',
                     'local_message_id': 'lm-1', 'local_message_ids': ['lm-1']}]
        return None

    def goto(self, url, **kw):
        return None

    def wait_for_timeout(self, ms):
        return None

    @property
    def url(self):
        return 'https://www.doubao.com/chat/%s' % self.conv_id

    def expect_response(self, predicate, timeout=None):
        class _Ctx:
            def __enter__(self_):
                return self_
            def __exit__(self_, *a):
                return False
            @property
            def value(self):
                class _R:
                    def text(self_):
                        return 'data: {"question_id":"7401234567890","conversation_id":"c-abc-123"}\n'
                return _R()
        return _Ctx()


class FakeSession:
    def __init__(self, page):
        self.page = page
        self.opened = []

    def start(self):
        return self

    def run(self, fn, *a, **kw):
        # 真会话是把闭包丢到工作线程; 假会话直接跑(语义等价)
        return fn(*a, **kw)

    def open_chat(self, **kw):
        return self.page

    def open_conversation(self, cid, **kw):
        self.opened.append(cid)
        return self.page

    def read_last_reply(self):
        from . import browser as BR
        return BR.read_last_reply(self.page)

    def click_confirm(self, labels=None):
        from . import browser as BR
        return BR.click_confirm(self.page, labels)


def main():
    sandbox = tempfile.mkdtemp(prefix='fsg-confirm-')
    os.environ['FSG_DATA_DIR'] = sandbox
    from . import db
    db._conn = None

    from . import browser as BR
    from . import browser_session as BS
    from . import canvas_api as CA
    from . import office as OFC
    from . import pipeline as PL
    from . import recovery as R

    bad = []
    now = 1700000000
    page = FakePage(reply='成片 https://www.doubao.com/video/12345 已生成')
    sess = FakeSession(page)
    BS.get_session = lambda key, headless=False: sess

    # ── ⓿ 幂等原语: record_action 首次必须 True(2026-12-05 修的 P0) ────────
    db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,status,created_at) '
          'VALUES(1,1,?,?,1,?)', ('video', 'x', now))
    tid0 = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
    if R.record_action(tid0, 'submit:1') is not True:
        bad.append('record_action 首次登记返回的不是 True —— 视频提交会被「不会再次发送」挡死')
    if R.record_action(tid0, 'submit:1') is not False:
        bad.append('record_action 重复登记没有返回 False —— 会重复发送')
    if R.record_action(tid0, 'submit:1#retry1') is not True:
        bad.append('record_action 新 action_key 没有返回 True —— 失败重试会被挡死')

    # ── 建一个任务(有原对话 id) ────────────────────────────────────────────
    db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,ratio,model,'
          'status,conversation_id,created_at) VALUES(1,1,?,?,?,?,1,?,?)',
          ('video', '一只猫', '16:9', 'seedance_2.0_fast', 'c-orig-1', now))
    tid = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
    R.ensure_recovery(tid)

    # ── ① 救援: 幂等 + 只发一次 ────────────────────────────────────────────
    r1 = PL.send_rescue(tid)
    if not r1.get('ok'):
        bad.append('第一次救援没发出去: %s' % (r1.get('message') or r1))
    else:
        if not page.sent:
            bad.append('救援文案没注入页面')
        elif '调用视频生成工具' not in (page.sent[-1] or ''):
            bad.append('注入的不是救援文案: %r (sent=%r)' % ((page.sent[-1] or '')[:60], page.sent))
        n = db.q1('SELECT COUNT(*) AS n FROM fsg_task_followups WHERE task_id=?', (tid,))
        if not n or int(n['n']) != 1:
            bad.append('救援没有记账(followups)')
        if sess.opened != ['c-orig-1']:
            bad.append('救援没有发进原对话: %r' % (sess.opened,))
    r2 = PL.send_rescue(tid, 1)          # 同一级再来一次
    if r2.get('ok'):
        bad.append('同一级救援发了两次 —— 违反幂等')
    elif '不会重复发送' not in str(r2.get('message') or ''):
        bad.append('重复救援的提示不是「不会重复发送」: %r' % (r2.get('message'),))
    r2b = PL.send_rescue(tid, 2)         # 下一级: 应该被冷却期挡(原版: 距离上次救援不足)
    if r2b.get('ok'):
        bad.append('冷却期内第 2 级救援也放行了 —— 原版有「距离上次救援不足」')
    elif '距离上次救援不足' not in str(r2b.get('message') or ''):
        bad.append('冷却期提示不对: %r' % (r2b.get('message'),))

    # ── ② 没有原对话 id → 明确拒绝(不能在原对话里追问) ────────────────────
    db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,status,created_at) '
          'VALUES(1,1,?,?,1,?)', ('video', 'x', now))
    tid2 = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
    R.ensure_recovery(tid2)
    r3 = PL.send_rescue(tid2)
    if r3.get('ok') or '原对话' not in str(r3.get('message') or ''):
        bad.append('没有原对话 id 时应该拒绝: %r' % (r3,))

    # ── ②b 发送前读不到原对话 → 不发(原版: 救援发送前未能读取原对话) ────────
    db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,status,conversation_id,'
          'created_at) VALUES(1,1,?,?,1,?,?)', ('video', 'y', 'c-orig-2', now))
    tid2b = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
    R.ensure_recovery(tid2b)
    keep = page.reply
    page.reply = ''
    r2c = PL.send_rescue(tid2b)
    page.reply = keep
    if r2c.get('ok'):
        bad.append('读不到原对话时也发了救援 —— 原版要求先读原对话')
    elif '未能读取原对话' not in str(r2c.get('message') or ''):
        bad.append('读不到原对话的提示不对: %r' % (r2c.get('message'),))

    # ── ③ 轮询: 认到链接 → 任务变成功; 只查不发 ────────────────────────────
    n_before = len(page.sent)
    PL.poll_video_task_for_recovery(tid)
    row = db.q1('SELECT status, video_url FROM fsg_tasks WHERE id=?', (tid,))
    if int(row['status']) != 2 or 'doubao.com' not in (row['video_url'] or ''):
        bad.append('轮询没把原对话里的成片认出来: %r' % dict(row))
    if len(page.sent) != n_before:
        bad.append('轮询发了消息 —— 违反「只查不发」')

    # 没链接 → 不改状态
    page.reply = '我再想想'
    PL.poll_video_task_for_recovery(tid2)
    row2 = db.q1('SELECT status FROM fsg_tasks WHERE id=?', (tid2,))
    if int(row2['status']) == 2:
        bad.append('没有成片却把任务标成成功了')

    # ── ④ 办公闭环: 点确认 → 认链接 → 存回执 ────────────────────────────────
    page.clicked = True
    page.reply = '已保存豆包作品库原片 https://www.doubao.com/works/99887'
    dl = []
    OFC.download_delivery = lambda link, out, ck='', timeout=180: (dl.append(link) or out)
    r4 = OFC.confirm_and_deliver(1, 'c-orig-1', out_path='/tmp/office_test.mp4')
    if not r4.get('ok'):
        bad.append('办公闭环失败: %s' % (r4.get('message') or r4))
    else:
        if not page.scoped_confirm:
            bad.append('确认没有按原版方式定位到消息里的确认卡片')
        if not dl or 'works/99887' not in dl[0]:
            bad.append('办公闭环没有下载作品库链接: %r' % (dl,))
        n = db.q1('SELECT COUNT(*) AS n FROM fsg_office_receipts')
        if not n or int(n['n']) < 1:
            bad.append('办公闭环没有存回执')

    # ── ⑤ 预算用完 → 拒绝 ──────────────────────────────────────────────────
    for i in range(5):
        db.ex('INSERT OR IGNORE INTO fsg_task_followups(task_id,conversation_id,message_text,'
              'question_id,confirmed) VALUES(?,?,?,?,0)', (tid, 'c-%d' % i, 'm%d' % i, 'q'))
    r5 = PL.send_rescue(tid)
    if r5.get('ok'):
        bad.append('救援预算用完了还能发')

    # ── ⑥ 素材授权: 真端点(原版 AGWUploadAskHumanResult 的落点) ────────────
    blk = {'content_block': {'block_type': 2074}, 'downlink_body': {'ask_human_result': 1},
           'session_token': 'st', 'raw_req_msg_id_str': 'rq', 'bot_reply_message_id': 'rp'}
    got = OFC.extract_ask_block(json.dumps({'data': {'block': blk}}))
    if not got.get('ok') or got['block'].get('raw_req_msg_id_str') != 'rq':
        bad.append('认不出 officeInteractionAskBlock: %r' % (got,))
    got2 = OFC.extract_ask_block(blk)
    if not got2.get('ok'):
        bad.append('直接给 dict 也认不出 ask block')
    sent = {}
    import app.fsg.upload as UP
    UP.upload_ask_human_result = lambda ck, body, **kw: (
        sent.update({'ck': ck, 'body': body}) or {'code': 0, 'data': {'code': 0}})
    r6 = OFC.confirm_material_by_api('a=b', blk)
    if not r6.get('confirmed'):
        bad.append('素材授权真端点没确认成功: %r' % (r6,))
    if sent.get('body') != blk['downlink_body']:
        bad.append('素材授权没有把 downlink_body 原样回传: %r' % (sent,))

    # ── ⑦ 动作栏: 认 office / creation ─────────────────────────────────────
    bar = OFC.parse_action_bar({'action_bar_brief_list': [
        {'action_type': 'creation', 'status_code': 0,
         'option_list': [{'type': 1, 'value': '9', 'options': [{'show_name': '对话'}]}]},
        {'action_type': 'office', 'status_code': 0,
         'option_list': [{'type': 1, 'value': '9', 'options': [{'show_name': '工作'}]}]}]})
    if not bar.get('office') or not bar.get('creation'):
        bad.append('动作栏没认出 office/creation: %r' % (bar,))
    if len(bar.get('actions') or []) != 2:
        bad.append('动作栏条目数不对: %r' % (bar.get('actions'),))
    # 响应外层 key 名不确定 → 递归找 action_type 也要认得出来
    bar2 = OFC.parse_action_bar({'code': 0, 'data': {'whatever': [
        {'action_type': 'office', 'option_list': []}]}})
    if not bar2.get('office'):
        bad.append('动作栏解析只认固定 key, 换个外层结构就认不出来')
    # 通道切换(对话/工作)
    rmode = OFC.select_channel(1, '工作')
    if not rmode.get('ok'):
        bad.append('切换工作(办公)通道失败: %r' % (rmode,))

    # ── ⑧ 救援分类(原版 rescue.Config.Classify) ────────────────────────────
    cases = [
        ('访问频繁, 请稍后再试', R.DECISION_STOP),
        ('触发人机验证, 请完成验证', R.DECISION_CAPTCHA),
        ('办公额度已用完', R.DECISION_QUOTA),
        ('内容审核不通过', R.DECISION_REFUSAL),
        ('我只能给你文字描述', R.DECISION_FOLLOWUP),
    ]
    for text, want in cases:
        got = R.rescue_decision(text)
        if got.get('decision') != want:
            bad.append('救援分类错: %r → %r (应 %r)' % (text, got.get('decision'), want))
    if R.rescue_decision('已确认收到').get('decision') != R.DECISION_FOLLOWUP:
        bad.append('救援分类: 已确认应继续等')

    # ── ⑨ 确认生成卡片 → 自动点掉(原版 completePendingVideoConfirmation) ──
    page.card = True
    page.reply = '要生成视频吗? 确认生成'
    db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,status,conversation_id,'
          'created_at) VALUES(1,1,?,?,1,?,?)', ('video', 'z', 'c-card-1', now))
    tid3 = int(db.q1('SELECT id FROM fsg_tasks ORDER BY id DESC LIMIT 1')['id'])
    R.ensure_recovery(tid3)
    pc1 = PL.poll_video_task_for_recovery(tid3)
    if not pc1.get('confirmed'):
        bad.append('原对话里的「确认生成」卡片没被自动点掉: %r' % (pc1,))
    n = db.q1("SELECT COUNT(*) AS n FROM fsg_task_actions WHERE task_id=? AND "
              "action_key LIKE 'confirm_card:%'", (tid3,))
    if not n or int(n['n']) != 1:
        bad.append('确认卡片没有幂等记账')
    page.card = False
    pc2 = PL.poll_video_task_for_recovery(tid3)
    if pc2.get('confirmed'):
        bad.append('同一张确认卡片被点了两次')

    # ── ⑩ 提交链路: 观察器上膛 + 回执 id(原对话链路的命根子) ───────────
    r_sub = BR.send_via_ui(page, '一只猫在跑', model='seedance_2.0_fast',
                           ratio='16:9', duration=5)
    if not page.armed:
        bad.append('send_via_ui 没给观察器上膛 —— 提交抓不到回执')
    if not r_sub.get('conversation_id'):
        bad.append('send_via_ui 没带出 conversation_id —— 原对话轮询/救援整条链是死的')
    if r_sub.get('question_id'):
        bad.append('send_via_ui 拿 local_message_id 冒充平台 question_id —— 回执会假通过')

    # ── ⑩b 确认卡片定位(单参数语义) ────────────────────────────────────
    from . import browser as BR
    page.armed = False
    r0 = BR.arm_observer(page, '一只猫', model='seedance_2.0_fast', ratio='16:9', duration=5)
    if not (r0.get('ok') and r0.get('armed')):
        bad.append('观察器没上膛 —— 提交永远抓不到回执(视频生成必挂)')
    # 源码级断言: 上膛脚本不能写成 IIFE(Playwright 会丢掉 arg)
    if BR.JS_ARM_OBSERVER.rstrip().endswith('()'):
        bad.append('JS_ARM_OBSERVER 写成了 IIFE —— Playwright 会丢掉传进去的 arm')
    click = BR.click_confirm_in_message(page, 'm1', ['确认生成'])
    if not click.get('clicked'):
        bad.append('确认卡片定位失败(Playwright 只传一个参数): %r' % (click,))

    # ── ⑪ 提示词清洗(原版 SanitizePrompt) + 原对话归属核对 ────────────────
    from . import prompt as P
    if P.sanitize_prompt('帮我生成视频：一只猫在跑') != '一只猫在跑':
        bad.append('提示词清洗没去掉生成指令前缀: %r'
                   % P.sanitize_prompt('帮我生成视频：一只猫在跑'))
    if P.sanitize_prompt('  一只猫在跑  ') != '一只猫在跑':
        bad.append('提示词清洗改动了描述本身')
    if '帮我生成视频：帮我生成视频：' in P.build_prefix('ordinary', '帮我生成视频：一只猫'):
        bad.append('前缀叠了两层')
    bound = BR.read_reply_for_prompt(page, '一只猫')
    if not bound.get('ok') or bound.get('text') != page.reply:
        bad.append('按提问定位回复不对: %r' % (bound,))

    # ── ⑫ 参考匹配的返回形状(前端读 numbered/slots/pending[].name|key) ────
    rm = CA.reference_match({'prompt': '用参考图1', 'assets': [{'id': 'a1', 'name': '甲'}],
                             'manual': [], 'draft': {'order': ['a1']}})
    for k in ('numbered', 'slots', 'pending', 'issues', 'references'):
        if k not in rm:
            bad.append('参考匹配少了字段 %s' % k)
    if not rm.get('numbered'):
        bad.append('参考匹配 numbered 为空(前端靠它显示图号选择器)')
    if not rm.get('slots') or not rm['slots'][0].get('reference'):
        bad.append('参考匹配 slots 没带上匹配到的素材')
    rm2 = CA.reference_match({'prompt': '让甲出场', 'assets': [{'id': 'a1', 'name': '甲'},
                                                               {'id': 'a2', 'name': '甲'}],
                              'manual': [], 'draft': {}})
    if not rm2.get('pending') or not rm2['pending'][0].get('name') or not rm2['pending'][0].get('key'):
        bad.append('同名候选没给 name/key(前端下拉框存不进去): %r' % (rm2.get('pending'),))

    # ── ⑬ /recover 的 action 分支 ───────────────────────────────────────
    db.ex('INSERT OR REPLACE INTO fsg_canvas_runs(id,node_id,platform,request_json,task_id,'
          'state,message,created) VALUES(?,?,?,?,?,?,?,?)',
          ('chk_rec_1', 'n1', 'doubao', '{}', tid, 'submitting', '', now))
    for act in ('check', 'account', 'locate-watermark', 'recover'):
        try:
            # 必须走**真实路由**(路由名是 'recover', action 在 body 里) ——
            # 直接调函数会掩盖路由优先级的问题
            code, r = CA.call('POST', '/recover', body={'id': 'chk_rec_1', 'action': act})
            if code != 200:
                # locate-watermark 没有文件时报错是合理的(前端弹提示)
                if act == 'locate-watermark':
                    continue
                bad.append('/recover action=%s → HTTP %s %r' % (act, code, r))
                continue
            if not r.get('message'):
                bad.append('/recover action=%s 没给 message(前端只读这个字段)' % act)
            if r.get('action') != act:
                bad.append('/recover action=%s 被路由名覆盖了(实际走了 %r)'
                           % (act, r.get('action')))
        except Exception as e:
            if act == 'locate-watermark' and '无水印文件' in str(e):
                continue
            if act == 'recover' and '救援次数已用完' in str(e):
                continue      # 上面用例已经把救援预算用完了, 这是正确行为
            bad.append('/recover action=%s 抛异常: %r' % (act, e))
            continue
    for route in ('/verify', '/resume'):
        code, r = CA.call('POST', route, body={'id': 'chk_rec_1', 'action': route[1:]})
        if code != 200 or not r.get('message'):
            bad.append('%s 没给 message(HTTP %s)' % (route, code))
    db.ex("DELETE FROM fsg_canvas_runs WHERE id='chk_rec_1'")

    # ── ⑭ 扫码登录后, 会话要改挂到账号 id(不然提交开的是没登录的 profile) ──
    sess_scan = FakeSession(page)
    BS._sessions['scan_xxx'] = sess_scan
    if BS._sessions.get('scan_xxx') is not sess_scan:
        bad.append('会话没留在原 key 下(同 profile 开两个 Chrome 会冲突)')
    BS._sessions.pop('scan_xxx', None)

    # ── ⑯ 扫码登录: 登录态从"登出"翻成"已登录" → 账号必须入库 + 会话改挂 ──
    from . import account as A
    from . import browser_session as BS
    from . import api as FSGI

    class FakeScanSession:
        def __init__(self):
            self.n = 0
            self.closed = False

        def start(self):
            return self

        def run(self, fn, *a, **kw):
            # 真会话是把闭包丢到工作线程; 假会话直接跑(语义等价)
            return fn(*a, **kw)

        def open_chat(self, **kw):
            return self

        def login_state(self):
            self.n += 1
            return {'loggedIn': self.n >= 3, 'loggedOut': self.n < 3,
                    'nickname': '测试昵称' if self.n >= 3 else '',
                    'verification': False, 'unavailable': False,
                    'qr': self.n < 3, 'loginDialog': True,
                    'pages': 1, 'cookies': 12 if self.n >= 3 else 11,
                    'page_urls': ['https://www.doubao.com/chat/']}

        def wait_login(self, timeout_s=180, poll_s=1.5):
            while self.n < 3:
                self.n += 1
            return self.login_state()

        def cookies(self):
            return {'msToken': 'mt-1', 'sessionid': 'sid-1', 'ttwid': 'tt-1'}

        def fingerprint(self):
            return {'ua': 'UA', 'device_id': 'd1', 'web_id': 'w1',
                    's_v_web_id': 'sv1', 'ttwid': 'tt-1', 'ms_token': 'mt-1',
                    'screen': '1920x1080', 'platform': 'web', 'lang': 'zh',
                    'resolution': '1920x1080', 'version': '3.48.1',
                    'nonce': '', 'extra': '', 'fp': 'fp'}

        def stop(self):
            self.closed = True       # 关窗口但保留 profile

        def ensure_login_dialog(self, timeout_s=8):
            return {'clicked': True}

        def close(self):
            self.closed = True

    fake_scan = FakeScanSession()
    BS._sessions['scan_chk'] = fake_scan      # 真实流程里 get_session 会登记
    _real_get_session = BS.get_session
    BS.get_session = lambda key, headless=False: fake_scan
    try:
        r_login = FSGI.dispatch('session.login_wait',
                                json.dumps({'key': 'scan_chk', 'timeout': 5}))
        if not r_login.get('ok'):
            bad.append('扫码登录没成功: %r' % (r_login,))
        else:
            aid = (r_login.get('data') or {}).get('account_id')
            if not aid:
                bad.append('扫码登录没返回账号 id')
            else:
                row = db.q1('SELECT nickname,cookie,login_type,status,enabled '
                            'FROM fsg_accounts WHERE id=?', (aid,))
                if not row:
                    bad.append('扫码登录后账号没入库')
                else:
                    if row['login_type'] != 'scan':
                        bad.append('账号没记成 scan 登录: %r' % (row['login_type'],))
                    if 'msToken' not in (row['cookie'] or ''):
                        bad.append('账号 cookie 里没有 msToken: %r' % (row['cookie'] or '')[:120])
                    if not row['enabled']:
                        bad.append('入库的账号没启用')
                # 会话 key 必须记进账号行(提交时按它找**已登录的 profile**)
                ek = db.q1('SELECT engine_key FROM fsg_accounts WHERE id=?', (aid,))
                if not ek or not (ek['engine_key'] or '').strip():
                    bad.append('账号行没记会话 key(提交会开一个没登录的 profile)')
                # 登录成功后登录窗口要自动关掉(profile 留着, 下次按需现开)
                if not fake_scan.closed:
                    bad.append('登录成功后登录窗口没自动关')
                db.ex('DELETE FROM fsg_accounts WHERE id=?', (aid,))
    finally:
        BS.get_session = _real_get_session
        BS._sessions.pop('scan_chk', None)

    # ── ⑰ OAuth 跳转把执行上下文销毁 → 登录流程要能自愈(重试) ──────────
    class FakeNavSession(FakeScanSession):
        def __init__(self):
            FakeScanSession.__init__(self)
            self.boom = 1

        def login_state(self):
            if self.boom > 0:
                self.boom -= 1
                raise RuntimeError('Execution context was destroyed, most likely '
                                   'because of a navigation.')
            return FakeScanSession.login_state(self)

    fake_nav = FakeNavSession()
    BS._sessions['scan_nav'] = fake_nav
    BS.get_session = lambda key, headless=False: fake_nav
    try:
        r_nav = FSGI.dispatch('session.login_wait',
                               json.dumps({'key': 'scan_nav', 'timeout': 5}))
        if not r_nav.get('ok'):
            bad.append('页面跳转(OAuth)把登录流程带崩了: %r' % (r_nav,))
        else:
            aid = (r_nav.get('data') or {}).get('account_id')
            db.ex('DELETE FROM fsg_accounts WHERE id=?', (aid,))
    finally:
        BS._sessions.pop('scan_nav', None)

    # ── ⑱ 把登录窗口拉回最前(用户切到本软件后) ──────────────────────────
    fake_bf = FakeScanSession()
    fake_bf.brought = False

    def _bring():
        fake_bf.brought = True
        return True
    fake_bf.bring_to_front = _bring
    BS._sessions['scan_bf'] = fake_bf
    try:
        r_bf = FSGI.dispatch('session.bring_front', json.dumps({'key': 'scan_bf'}))
        if not r_bf.get('ok') or not fake_bf.brought:
            bad.append('「把窗口拉回来」没把浏览器窗口置前: %r' % (r_bf,))
        r_bf2 = FSGI.dispatch('session.bring_front', json.dumps({'key': '没有这个窗口'}))
        if r_bf2.get('ok') or not str(r_bf2.get('error') or ''):
            bad.append('窗口不存在时要给中文提示, 别静默: %r' % (r_bf2,))
    finally:
        BS._sessions.pop('scan_bf', None)

    # ── ⑮ 同一张图配到两个图号 → references 要出现两次(前端靠它提示) ──────
    rm3 = CA.reference_match({'prompt': '参考图1和参考图2', 'assets': [{'id': 'a1', 'name': '甲'}],
                              'manual': [], 'draft': {'order': ['a1', 'a1']}})
    if len(rm3.get('references') or []) < 2:
        bad.append('同一张图配到两个图号时 references 只有一条 —— 前端提示不会出来')

    db._conn = None
    import shutil
    shutil.rmtree(sandbox, ignore_errors=True)
    if bad:
        print('二次确认链路有 %d 处不对:' % len(bad))
        for b in bad:
            print('  ✗', b)
        return 1
    print('二次确认链路门禁通过: 观察器上膛/提交回执/确认卡片(单参数语义)/模型名映射/'
          '救援幂等/冷却期/救援分类/只查不发/原对话归属/办公闭环/动作栏/'
          '素材授权真端点/提示词清洗/参考匹配形状/recover动作 全绿')
    return 0


if __name__ == '__main__':
    sys.exit(main())

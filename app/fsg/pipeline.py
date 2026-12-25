# -*- coding: utf-8 -*-
"""fsg 视频管线 —— 1:1 对齐 1.2.6 的 main 包内部管线函数命名。

1.2.6 里这些是 main 包的私有函数(不暴露给前端),但**结构决定行为**,
本模块按同名实现, 保证流程顺序、幂等点、状态迁移完全一致。

对应(main.*):
  beginVideoSubmission / executeVideoTask / executeTask / executeImageTask
  continueVideoTask / acceptVideoTaskConversation / awaitCompletedVideoURL
  finishVideoFailure / finishVideoFailureWithCanvasPause / finishVideoResultChecks
  finishRefetched / emitVideoEvent / notifyVideoWaiting / notifyBatchTaskFinished
  decorateTaskMedia / observeTaskVideoQuota / videoResultFollowUps
  pollTask / pollImageTask / pollVideoTaskForRecovery / pollFailedVideoResult
  retryFailedVideoGeneration / retryImageTask / retryVideoTextTask / refetchImageResult
  resumeVerifiedTask / resumeVerifiedVideoTask / resumeVerifiedImageTask
  resumeImageFollowupOnce / resumeVideoProgress / showVerifiedTaskConversation
  requestVideoStop / wakeVideoTask / waitForBackgroundVideo / waitVideoPoll
  waitForPendingCanvasEnhancement / waitProxyActivated
  rejectBackgroundVideoFollowUp / canRescueFinalVideoTextReply
  composeRescueMessage / composeVideoRescueMessage / composeStoryFull
  executeImageTask / imageTaskContext / videoClient / verifiedImageAccount
"""
import json
import os
import time
import re

from . import consts as C
from . import db
from . import recovery as R


# ── 事件 / 通知 ────────────────────────────────────────────────────────────
def emit_video_event(task_id: int, kind: str, payload=None) -> dict:
    """emitVideoEvent —— 向前端推事件(写 task_run_logs, UI 轮询)。"""
    msg = json.dumps(payload or {}, ensure_ascii=False)
    db.ex('INSERT INTO fsg_task_logs(task_id,level,message,created_at) VALUES(?,?,?,?)',
          (task_id, 'info', '[%s] %s' % (kind, msg), int(time.time())))
    return {'event': kind, 'task_id': task_id, 'payload': payload or {}}


def notify_video_waiting(task_id: int, reason: str = '') -> dict:
    """notifyVideoWaiting —— 告知"等回执中"。"""
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, reason or '等待平台回执')
    return emit_video_event(task_id, 'video:waiting', {'reason': reason})


def notify_batch_task_finished(task_id: int) -> dict:
    return emit_video_event(task_id, 'batch:finished')


def decorate_task_media(task_id: int) -> dict:
    """decorateTaskMedia —— 给任务补封面/媒体信息。"""
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        return {}
    d = dict(row)
    d['has_video'] = bool(d.get('video_url') or d.get('download_path'))
    d['cover'] = d.get('cover_url') or ''
    return d


def observe_task_video_quota(task_id: int) -> dict:
    """observeTaskVideoQuota —— 观察额度消耗。"""
    row = db.q1('SELECT quota_state, quota_date, quota_account_id FROM fsg_task_recovery WHERE task_id=?',
                (task_id,))
    if not row:
        return {'state': C.QUOTA_UNKNOWN}
    return {'state': row['quota_state'], 'date': row['quota_date'],
            'account_id': row['quota_account_id']}


def video_result_followups(task_id: int) -> list:
    """videoResultFollowUps —— 结果追问列表。"""
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_task_followups WHERE task_id=? ORDER BY rowid DESC', (task_id,))]


# ── 提交生命周期 ───────────────────────────────────────────────────────────
def begin_video_submission(task_id: int, prompt: str, model: str = '',
                           ratio: str = '', duration: int = 0) -> dict:
    """beginVideoSubmission —— 提交前:闸门 + 快照 + 幂等登记。"""
    from . import gate
    from . import prompt as P
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        raise RuntimeError('任务不存在')
    task = dict(row)
    refs = []
    try:
        refs = json.loads(task.get('ref_images') or '[]')
    except Exception:
        refs = []
    gate.check_submit('video', C.PLATFORM_DOUBAO, prompt, ratio or task.get('ratio'),
                      duration, prompt_refs=P.parse_ref_items(prompt),
                      connected_refs=len(refs))
    R.ensure_recovery(task_id)
    R.snapshot_request(task_id, {'prompt': prompt, 'model': model, 'ratio': ratio,
                                 'duration': duration, 'refs': refs})
    aid = int(task.get('account_id') or 0)
    key = C.ACTION_SUBMIT % aid
    if not R.record_action(task_id, key):
        return {'allowed': False, 'reason': C.E_NEVER_RESEND, 'action_key': key}
    R.mark_stage(task_id, C.STAGE_SUBMITTING, '已登记提交')
    return {'allowed': True, 'action_key': key, 'snapshot': R.load_request(task_id)}


def execute_video_task(task_id: int, submit=None, p=None) -> dict:
    """executeVideoTask —— 提交 + 记账(回执判定在 recovery)。"""
    from . import client as CL
    from . import account as A
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        raise RuntimeError('任务不存在')
    task = dict(row)
    acct = A.account_for_request(int(task.get('account_id') or 0))
    req = R.load_request(task_id)
    res = submit(acct, req.get('prompt', ''), req.get('model', ''),
                 req.get('ratio', ''), int(req.get('duration') or 0), task_id) if submit else {}
    ok = R.receipt_ok(res.get('question_id'), res.get('conversation_id'))
    if ok:
        R.set_ack(task_id, res.get('conversation_id'), res.get('question_id'))
        R.set_initial_question(task_id, res.get('question_id'))
        db.ex('UPDATE fsg_tasks SET conversation_id=?, question_id=? WHERE id=?',
              (res.get('conversation_id'), res.get('question_id'), task_id))
    else:
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, C.E_RECEIPT_MISSING)
    return {'task_id': task_id, 'receipt_ok': ok, 'question_id': res.get('question_id'),
            'conversation_id': res.get('conversation_id')}


def execute_task(task_id: int, submit=None, p=None) -> dict:
    """executeTask —— 按 task_type 分发。"""
    row = db.q1('SELECT task_type FROM fsg_tasks WHERE id=?', (task_id,))
    tt = (row['task_type'] if row else 'video')
    if tt == 'image':
        return execute_image_task(task_id, submit, p)
    return execute_video_task(task_id, submit, p)


def execute_image_task(task_id: int, submit=None, p=None) -> dict:
    """executeImageTask —— 生图提交。"""
    from . import account as A
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        raise RuntimeError('任务不存在')
    task = dict(row)
    acct = A.account_for_request(int(task.get('account_id') or 0))
    res = submit(acct, task.get('prompt', ''), task.get('model', ''),
                 task.get('ratio', ''), 0, task_id) if submit else {}
    if R.receipt_ok(res.get('question_id'), res.get('conversation_id')):
        R.set_ack(task_id, res.get('conversation_id'), res.get('question_id'))
    return {'task_id': task_id, 'receipt_ok': R.receipt_ok(res.get('question_id'),
                                                          res.get('conversation_id'))}


def image_task_context(task_id: int) -> dict:
    """imageTaskContext —— 生图上下文。"""
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    return dict(row) if row else {}


def video_client(task_id: int = 0) -> dict:
    """videoClient —— 视频通道客户端。"""
    from . import client as CL
    return {'host': C.HOST, 'ability_type': C.ABILITY_VIDEO_GEN,
            'url': CL.build_url({'device_id': '', 'web_id': '', 'web_tab_id': '',
                                 'fingerprint': '{}'})}


def verified_image_account() -> dict:
    """verifiedImageAccount —— 取一个可用的生图账号。"""
    from . import account as A
    a = A.pick_account()
    return {'account_id': a['id'] if a else 0, 'nickname': (a or {}).get('nickname')}


# ── 结果与失败 ─────────────────────────────────────────────────────────────
def finish_video_result_checks(task_id: int) -> dict:
    """finishVideoResultChecks —— 成功前的最后校验(有封面/有链接)。"""
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        raise RuntimeError('任务不存在')
    d = dict(row)
    if not (d.get('video_url') or d.get('download_path')):
        raise RuntimeError('没有有效的提示词' if not d.get('prompt') else '视频链接不存在')
    return {'ok': True, 'task': d}


def finish_video_failure(task_id: int, reason: str = '') -> dict:
    """finishVideoFailure —— 失败落库(释放额度)。"""
    db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', (reason or '生成失败', task_id))
    R.set_quota(task_id, 0, '', C.QUOTA_RELEASED)
    R.log(task_id, '生成失败: %s' % reason, 'error')
    return {'task_id': task_id, 'failed': True, 'reason': reason}


def finish_video_failure_with_canvas_pause(task_id: int, reason: str = '') -> dict:
    """finishVideoFailureWithCanvasPause —— 画布链路失败:暂停而不是彻底失败。"""
    db.ex('UPDATE fsg_tasks SET status=6, error_msg=? WHERE id=?', (reason or '等待验证', task_id))
    R.mark_stage(task_id, C.STAGE_AWAIT_VERIFICATION, reason)
    return {'task_id': task_id, 'paused': True}


def finish_refetched(task_id: int, result: dict) -> dict:
    """finishRefetched —— 重取结果后落库。"""
    db.ex('UPDATE fsg_tasks SET status=2, video_url=?, download_path=?, completed_at=? WHERE id=?',
          (str(result.get('video_url') or ''), str(result.get('download_path') or ''),
           int(time.time()), task_id))
    R.mark_stage(task_id, C.STAGE_RESULT_READY, '已重取结果')
    return {'task_id': task_id, 'ok': True}


# ── 轮询 / 等待 ────────────────────────────────────────────────────────────
def poll_task(task_id: int) -> dict:
    """pollTask —— 轮询任务状态。"""
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        raise RuntimeError('任务不存在')
    return {'task': dict(row), 'recovery': R.ensure_recovery(task_id)}


def poll_image_task(task_id: int) -> dict:
    return poll_task(task_id)


def poll_video_task_for_recovery(task_id: int) -> dict:
    """pollVideoTaskForRecovery —— 恢复态轮询(不重发)。

    1.2.6 的原话: 「继续检查原对话」「确认前读取原对话失败」
    —— 回执没认出来时**只去原对话里看**, 绝不重新发送。
    """
    rec = R.ensure_recovery(task_id)
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        return {'task_id': task_id, 'stage': rec.get('stage'), 'note': '任务不存在',
                'next_check_at': rec.get('next_check_at')}
    conv = str(row['conversation_id'] or '')
    if not conv:
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '还没有原对话 id, 只能等回执')
        return {'task_id': task_id, 'stage': rec.get('stage'), 'note': '还没有原对话 id',
                'next_check_at': rec.get('next_check_at')}
    try:
        from . import browser_session as BS
        from . import office as OFC
        sess = BS.get_session(BS.session_key_for(row['account_id']))
        sess.open_conversation(conv)
        rep = sess.read_last_reply()
    except Exception as e:
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '确认前读取原对话失败: %s' % e)
        return {'task_id': task_id, 'stage': rec.get('stage'),
                'note': '确认前读取原对话失败: %s' % e, 'next_check_at': rec.get('next_check_at')}
    text = (rep or {}).get('text') or ''
    msg_id = (rep or {}).get('message_id') or ''
    req = R.load_request(task_id)
    # 原对话归属核对(原版 video_conversation_boundary):
    # 回复必须对应**本任务的提问**; 对话里如果用户又问了别的, 不能拿那条回复当结果。
    own_prompt = str(req.get('prompt') or '')
    if own_prompt:
        try:
            from . import browser as BR
            bound = sess.run(lambda: BR.read_reply_for_prompt(sess.page, own_prompt))
        except Exception:
            bound = {'ok': False}
        if bound.get('ok'):
            text = bound.get('text') or ''
            msg_id = bound.get('message_id') or msg_id
        elif bound.get('why') in ('question-not-found', 'no-reply-after-question'):
            R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '原对话里找不到本任务的提问和回复')
            return {'task_id': task_id, 'stage': C.STAGE_AWAIT_RESULT,
                    'note': '原对话里找不到本任务的提问和回复',
                    'reply': text[:200], 'next_check_at': rec.get('next_check_at')}
    if not text:
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '原对话还没有新回复')
        return {'task_id': task_id, 'stage': rec.get('stage'), 'note': '原对话还没有新回复',
                'reply': '', 'next_check_at': rec.get('next_check_at')}
    # 认视频链接(普通成片 / 作品库原片)
    link = OFC.extract_delivery_link(text)
    if link:
        db.ex('UPDATE fsg_tasks SET video_url=?, cover_url=?, status=2, completed_at=? '
              'WHERE id=?', (link, '', int(time.time()), task_id))
        R.mark_stage(task_id, C.STAGE_RESULT_READY, '已在原对话里认到成片')
        return {'task_id': task_id, 'stage': C.STAGE_RESULT_READY, 'note': '已在原对话里认到成片',
                'url': link, 'reply': text[:200], 'next_check_at': 0}
    # 平台回的是「确认生成」卡片 → 把它点掉(原版 main.completePendingVideoConfirmation)
    try:
        from . import browser as BR
        card = sess.run(lambda: BR.confirm_card_present(sess.page, msg_id))
    except Exception:
        card = {'present': False}
    if card.get('present'):
        # 卡片里可能还要先选模型(原版 video_model_confirmation)
        # 页面上的模型名是显示名("Seedance 2.0 Mini"), 任务里存的是 id
        want_model = _model_display_name(str(req.get('model') or ''))
        if want_model and ('模型' in text or '已开通模型' in text):
            try:
                sel = sess.run(lambda: BR.select_model(sess.page, want_model))
            except Exception:
                sel = {'ok': False}
            if not sel.get('ok'):
                R.mark_stage(task_id, C.STAGE_AWAIT_RESULT,
                             '豆包网页未能选择指定模型(%s)' % (sel.get('why') or ''))
                return {'task_id': task_id, 'stage': C.STAGE_AWAIT_RESULT,
                        'note': '豆包网页未能选择指定模型(%s)' % (sel.get('why') or ''),
                        'reply': text[:200], 'next_check_at': rec.get('next_check_at')}
        key = 'confirm_card:%s' % (msg_id or card.get('text') or '')
        if R.has_action(task_id, key):
            R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '确认卡片已点过, 等待平台出片')
            return {'task_id': task_id, 'stage': C.STAGE_AWAIT_RESULT,
                    'note': '确认卡片已点过, 等待平台出片', 'reply': text[:200],
                    'next_check_at': rec.get('next_check_at')}
        R.record_action(task_id, key)
        clicked = sess.run(lambda: BR.click_confirm_in_message(
            sess.page, msg_id, ['确认生成', '立即生成', '确认', '生成视频', '继续生成']))
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '已在原对话确认生成, 等待结果')
        return {'task_id': task_id, 'stage': C.STAGE_AWAIT_RESULT,
                'note': '已在原对话确认生成, 等待结果',
                'confirmed': bool(clicked.get('clicked')),
                'reply': text[:200], 'next_check_at': rec.get('next_check_at')}
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '原对话里还没有成片')
    return {'task_id': task_id, 'stage': rec.get('stage') or C.STAGE_AWAIT_RESULT,
            'note': '原对话里还没有成片', 'reply': text[:200],
            'next_check_at': rec.get('next_check_at')}


def send_rescue(task_id: int, level: int = 0) -> dict:
    """把救援文案发进**原对话**(1.2.6: 「正在原对话发送救援」)。

    原版护栏(逐条照搬 1.2.6 的文案与行为):
      · 救援不能新建对话          → 只在原对话里发
      · 救援只能继续原视频对话
      · 距离上次救援不足          → 冷却期没到不发
      · 救援发送前未能读取原对话  → 发之前先读原对话核对
      · 已在原对话追问一次        → 同一级只发一次(action_key 记账)
      · 救援已到限                → 预算用完不发
      · 不会重新发送 / 不会重新生成
    """
    from . import browser_session as BS
    from . import prompt as P
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (task_id,))
    if not row:
        return {'ok': False, 'level': 0, 'message': '任务不存在', 'budget_left': 0}
    cfg = _rescue_config()
    if not R.should_rescue(task_id):
        return {'ok': False, 'level': 0, 'message': C.E_QUOTA_TEXT_ONLY, 'budget_left': 0}
    lvl = int(level) or R.rescue_level(task_id)
    conv = str(row['conversation_id'] or '')
    if not conv:
        return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                'message': '救援不能新建对话: 还没有原对话 id'}
    # 幂等: 同一级救援只发一次(先只读检查, 登记放到真要发之前)
    key = 'rescue:%d:%s' % (lvl, conv)
    if R.has_action(task_id, key):
        return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                'message': '已在原对话追问一次, 不会重复发送'}

    # 冷却期: 距离上次救援不足
    gap = int(cfg.get('min_interval_sec') or 0)
    if gap > 0:
        # 上次救援时间: fsg_task_actions 里 rescue:* 那几行的 created_at
        last = db.q1("SELECT MAX(created_at) AS t FROM fsg_task_actions "
                     "WHERE task_id=? AND action_key LIKE 'rescue:%'", (task_id,))
        last_t = int(last['t'] or 0) if last else 0
        if last_t and (int(time.time()) - last_t) < gap:
            return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                    'message': '距离上次救援不足 %d 秒' % gap}
    req = R.load_request(task_id)
    # 原版 rescue.Config.Classify: 有些失败**不该追问**(额度/人机/审核/频控)
    verdict = R.rescue_decision(R.last_reply_text(task_id),
                                 str((R.ensure_recovery(task_id) or {}).get('note') or ''))
    if verdict['decision'] in (R.DECISION_QUOTA, R.DECISION_CAPTCHA,
                               R.DECISION_REFUSAL, R.DECISION_STOP):
        return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                'decision': verdict['decision'],
                'message': '本次不追问: %s' % verdict['reason']}
    msg = P.build_rescue_prompt(lvl, duration=int(req.get('duration') or 0),
                                ratio=req.get('ratio', ''), model=req.get('model', ''))
    try:
        sess = BS.get_session(BS.session_key_for(row['account_id']))
        sess.open_conversation(conv)
        # 发送前先读原对话: 读不到就不发(1.2.6: 「救援发送前未能读取原对话」)
        before = sess.read_last_reply()
        if not (before or {}).get('text'):
            R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '救援发送前未能读取原对话')
            return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                    'message': '救援发送前未能读取原对话, 本次救援未发送'}
        # 真要发了才登记(登记后就不再允许同级别再发)
        if not R.record_action(task_id, key):
            return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                    'message': '已在原对话追问一次, 不会重复发送'}
        from . import browser as BR
        # ⚠ 整段跑在会话的工作线程里(Playwright 同步 API 换线程用就炸)
        def _send():
            BR.install_observer(sess.page)
            armed = BR.arm_observer(sess.page, msg, model=str(req.get('model') or ''),
                                    ratio=str(req.get('ratio') or ''),
                                    duration=int(req.get('duration') or 0))
            if not armed.get('ok'):
                raise RuntimeError('观察器没上膛(%s)' % (armed.get('why') or ''))
            BR.inject_text(sess.page, msg)
            BR.click_send(sess.page)
            return BR.wait_receipt(sess.page, timeout_s=60)
        rec = sess.run(_send)
        if not rec:
            raise RuntimeError('没拿到平台回执, 救援消息未确认发出')
    except Exception as e:
        R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '救援消息提交失败: %s' % e)
        return {'ok': False, 'level': lvl, 'budget_left': R.rescue_budget_left(task_id),
                'message': '救援消息提交失败: %s' % e}
    R.record_followup(task_id, conv, msg, (rec or {}).get('question_id') or '')
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '第 %d 次救援已发进原对话' % lvl)
    return {'ok': True, 'level': lvl, 'message': msg,
            'question_id': (rec or {}).get('question_id') or '',
            'conversation_id': conv,
            'budget_left': R.rescue_budget_left(task_id)}


def _model_display_name(model_id: str) -> str:
    """模型 id → 豆包页面上的显示名。

    id: seedance_2.0_mini  →  显示: Seedance 2.0 Mini
    """
    from . import canvas_api as CA
    for disp, mid in CA.VIDEO_MODEL_IDS.items():
        if mid == model_id:
            return disp
    return model_id


def _rescue_config() -> dict:
    cfg = {'max_rescue': C.RESCUE_MAX, 'final_confirm': C.RESCUE_FINAL_MAX,
           'weekly_quota': 0, 'enable_final': True, 'min_interval_sec': 180,
           'max_concurrency': 1}
    raw = db.setting('rescue_config', '')
    if raw:
        try:
            cfg.update(json.loads(raw))
        except Exception:
            pass
    return cfg


def poll_failed_video_result(task_id: int) -> dict:
    """pollFailedVideoResult —— 失败结果的补救查询。"""
    return poll_video_task_for_recovery(task_id)


def await_completed_video_url(task_id: int, timeout_s: float = 600.0) -> str:
    """awaitCompletedVideoURL —— 等到出视频链接(只查不发)。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        row = db.q1('SELECT video_url, download_path FROM fsg_tasks WHERE id=?', (task_id,))
        if row and (row['video_url'] or row['download_path']):
            return row['video_url'] or row['download_path']
        time.sleep(2)
    return ''


def wait_for_background_video(task_id: int, timeout_s: float = 600.0) -> str:
    return await_completed_video_url(task_id, timeout_s)


def wait_video_poll(task_id: int, timeout_s: float = 600.0) -> str:
    return await_completed_video_url(task_id, timeout_s)


def wait_for_pending_canvas_enhancement(task_id: int, timeout_s: float = 900.0) -> dict:
    """waitForPendingCanvasEnhancement —— 等画布增强结果。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        rows = db.q('SELECT * FROM fsg_canvas_runs WHERE task_id=?', (task_id,))
        for r in rows:
            if r['state'] in ('done', 'completed'):
                return dict(r)
        time.sleep(2)
    return {}


def wait_proxy_activated(task_id: int, timeout_s: float = 60.0) -> bool:
    """waitProxyActivated —— 等代理生效。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        row = db.q1('SELECT proxy_url FROM fsg_accounts WHERE id=(SELECT account_id FROM fsg_tasks WHERE id=?)',
                    (task_id,))
        if row and row['proxy_url']:
            return True
        time.sleep(1)
    return False


def wake_video_task(task_id: int) -> dict:
    """wakeVideoTask —— 唤醒被暂停的任务。"""
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '已唤醒')
    return {'task_id': task_id, 'woken': True}


# ── 继续 / 恢复 ────────────────────────────────────────────────────────────
def continue_video_task(task_id: int) -> dict:
    """continueVideoTask —— 继续原任务(不重发,只查)。"""
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '继续检查原任务')
    return {'task_id': task_id, 'continued': True}


def accept_video_task_conversation(task_id: int, conversation_id: str) -> dict:
    """acceptVideoTaskConversation —— 认领原对话(只认独立新对话)。"""
    rec = R.ensure_recovery(task_id)
    expected_local = ''
    try:
        expected_local = (json.loads(rec.get('request_json') or '{}') or {}).get(
            'local_conversation_id', '') or ''
    except Exception:
        expected_local = ''
    if not R.new_conversation_confirmed(conversation_id, expected_local, conversation_id):
        return {'accepted': False, 'reason': C.E_NEW_CONV_NOT_NEW}
    db.ex('UPDATE fsg_tasks SET conversation_id=? WHERE id=?', (conversation_id, task_id))
    return {'accepted': True, 'conversation_id': conversation_id}


def show_verified_task_conversation(task_id: int) -> dict:
    """showVerifiedTaskConversation —— 打开已验证的原对话。"""
    row = db.q1('SELECT conversation_id FROM fsg_tasks WHERE id=?', (task_id,))
    return {'task_id': task_id,
            'conversation_id': (str(row['conversation_id']) if row else '') or ''}


def resume_verified_task(task_id: int) -> dict:
    """resumeVerifiedTask —— 验证通过后恢复。"""
    db.ex('UPDATE fsg_tasks SET status=1 WHERE id=?', (task_id,))
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '验证通过,继续原任务')
    return {'task_id': task_id, 'resumed': True}


def resume_verified_video_task(task_id: int) -> dict:
    return resume_verified_task(task_id)


def resume_verified_image_task(task_id: int) -> dict:
    return resume_verified_task(task_id)


def resume_image_followup_once(task_id: int) -> dict:
    """resumeImageFollowupOnce —— 生图追问只续一次。"""
    return {'task_id': task_id, 'resumed_once': True}


def resume_video_progress(task_id: int) -> dict:
    """resumeVideoProgress —— 恢复进度显示。"""
    return {'task_id': task_id, 'stage': R.get_stage(task_id)}


# ── 重试 / 停止 ────────────────────────────────────────────────────────────
def retry_failed_video_generation(task_id: int) -> dict:
    """retryFailedVideoGeneration —— 失败重试(新 action_key,允许再发一次)。"""
    row = db.q1('SELECT account_id FROM fsg_tasks WHERE id=?', (task_id,))
    aid = int(row['account_id']) if row and row['account_id'] else 0
    key = '%s#retry%d' % (C.ACTION_SUBMIT % aid, task_id)
    allowed = R.record_action(task_id, key)
    db.ex('UPDATE fsg_tasks SET status=1, error_msg=? WHERE id=?', ('', task_id))
    R.mark_stage(task_id, C.STAGE_SUBMITTING, '失败重试')
    return {'task_id': task_id, 'allowed': allowed}


def retry_image_task(task_id: int) -> dict:
    return retry_failed_video_generation(task_id)


def retry_video_text_task(task_id: int) -> dict:
    """retryVideoTextTask —— 纯文字任务重试(不发视频请求)。"""
    db.ex('UPDATE fsg_tasks SET status=1, error_msg=? WHERE id=?', ('', task_id))
    return {'task_id': task_id, 'allowed': True}


def refetch_image_result(task_id: int) -> dict:
    """refetchImageResult —— 重取生图结果。"""
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, '重取生图结果')
    return {'task_id': task_id, 'refetching': True}


def request_video_stop(task_id: int) -> dict:
    """requestVideoStop —— 请求停止。"""
    db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', ('用户手动停止', task_id))
    R.set_quota(task_id, 0, '', C.QUOTA_RELEASED)
    return {'task_id': task_id, 'stopped': True}


# ── 救援文案 ────────────────────────────────────────────────────────────────
def can_rescue_final_video_text_reply(task_id: int) -> bool:
    """canRescueFinalVideoTextReply —— 是否还能发最终确认。"""
    return R.rescue_budget_left(task_id) > 0


def compose_rescue_message(task_id: int) -> str:
    """composeRescueMessage —— 组装救援文案。"""
    req = R.load_request(task_id)
    level = R.rescue_level(task_id)
    if level >= 2 and req.get('prompt'):
        return R.rescue_prompt(level, duration=int(req.get('duration') or 0),
                              ratio=req.get('ratio', ''), model=req.get('model', ''))
    return R.rescue_prompt(level)


def compose_video_rescue_message(task_id: int) -> str:
    """composeVideoRescueMessage —— 「沿用原分镜和参考图」的长文案。"""
    from . import prompt as P
    req = R.load_request(task_id)
    return P.build_rescue_replay(req.get('prompt', ''), '')


def compose_story_full(task_id: int) -> dict:
    """composeStoryFull —— 合成整片。"""
    from . import story as ST
    try:
        return ST.delivery_package(task_id)
    except Exception as e:
        return {'error': str(e)}


def reject_background_video_followup(task_id: int) -> dict:
    """rejectBackgroundVideoFollowUp —— 后台任务的追问被拒(不再发)。"""
    R.log(task_id, '后台追问被拒,不再发送', 'warn')
    return {'rejected': True}


# ══════════════════════════════════════════════════════════════════════════
# 补齐最后 12 个(1.2.6 的 main/comfyui/batch/story 私有函数, 同名实现)
# ══════════════════════════════════════════════════════════════════════════
def complete_local_canvas_upscale(task_id: int, path: str = '') -> dict:
    """completeLocalCanvasUpscale —— 本地增强完成记账。"""
    db.ex('UPDATE fsg_tasks SET download_path=?, status=2, completed_at=? WHERE id=?',
          (path, int(time.time()), task_id))
    R.mark_stage(task_id, C.STAGE_RESULT_READY, '本地增强完成')
    return {'task_id': task_id, 'done': True, 'path': path}


def preview_batch_video_references(item_id: int) -> dict:
    """PreviewBatchVideoReferences —— 预览该条冻结的参考图快照。"""
    from . import batch as BA
    return BA.preview_refs(item_id)


def recheck_late_quota_video(task_id: int) -> dict:
    """recheckLateQuotaVideo —— 迟到额度结果复查(只查不发)。"""
    rec = R.ensure_recovery(task_id)
    if rec.get('quota_state') == C.QUOTA_CONSUMED:
        R.mark_stage(task_id, C.STAGE_RESULT_READY, '额度已恢复,复查结果')
    return {'task_id': task_id, 'quota_state': rec.get('quota_state'),
            'stage': R.get_stage(task_id)}


def recover_late_canvas_enhancements(task_id: int) -> dict:
    """recoverLateCanvasEnhancements —— 收集迟到的画布增强结果。"""
    rows = db.q('SELECT * FROM fsg_canvas_runs WHERE task_id=? AND state IN (?,?)',
                (task_id, 'running', 'bound'))
    out = []
    for r in rows:
        d = dict(r)
        try:
            d['request'] = json.loads(d.get('request_json') or '{}')
        except Exception:
            d['request'] = {}
        out.append(d)
    return {'task_id': task_id, 'list': out, 'count': len(out)}


def recover_story_video_results(story_id: int) -> dict:
    """recoverStoryVideoResults —— 故事里各镜视频结果恢复。"""
    from . import story as ST
    scenes = ST.list_scenes(story_id)
    out = []
    for s in scenes:
        vers = ST.scene_versions(s['id'])
        out.append({'scene_no': s.get('scene_no'), 'versions': vers,
                    'selected': s.get('selected_version')})
    return {'story_id': story_id, 'scenes': out}


def select_comfy_h3_reference_files(refs=()) -> dict:
    """SelectComfyH3ReferenceFiles —— 选 H3 参考素材(前端选择器 + 后端登记)。"""
    return {'list': list(refs or ()), 'need_pick': not refs}


def select_directory(path: str = '') -> dict:
    """SelectDirectory —— 选目录(前端选择器)。"""
    if path and not os.path.isdir(path):
        return {'path': '', 'error': '目录不存在'}
    return {'path': path or '', 'need_pick': not path}


def select_video_reference_files(refs=()) -> dict:
    """SelectVideoReferenceFiles —— 选视频参考素材。"""
    return {'list': list(refs or ()), 'need_pick': not refs}


def stopped_video_worker(task_id: int) -> dict:
    """stoppedVideoWorker —— 视频 worker 停止(收尾)。"""
    R.mark_stage(task_id, C.STAGE_AWAIT_RESULT, 'worker 已停止')
    db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', ('已停止', task_id))
    return {'task_id': task_id, 'stopped': True}


def switch_image_account(task_id: int) -> dict:
    """switchImageAccount —— 生图换号。"""
    from . import account as A
    acct = A.pick_account()
    if not acct:
        return {'ok': False, 'error': '当前没有可用的豆包账号'}
    db.ex('UPDATE fsg_tasks SET account_id=? WHERE id=?', (acct['id'], task_id))
    return {'ok': True, 'task_id': task_id, 'account_id': acct['id']}


def transcode_video_h264(path: str, out_path: str = '') -> str:
    """transcodeVideoH264 —— 本地 ffmpeg 转 H.264。"""
    from . import postprocess as PP
    import subprocess
    src = path or ''
    dst = out_path or (src.rsplit('.', 1)[0] + '_h264.mp4' if src else '')
    ff = PP.find_ffmpeg()
    if not ff:
        raise RuntimeError('未检测到 ffmpeg')
    r = subprocess.run([ff, '-y', '-i', src, '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', '-movflags', '+faststart', dst],
                       capture_output=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError('转码失败: %s' % r.stderr.decode('utf-8', 'replace')[-200:])
    return dst


def try_dispatch_story_task(story_id: int) -> dict:
    """tryDispatchStoryTask —— 故事任务派发(挑下一镜)。"""
    from . import story as ST
    scenes = ST.list_scenes(story_id)
    for s in scenes:
        if not s.get('selected_version'):
            return {'story_id': story_id, 'scene_no': s.get('scene_no'),
                    'dispatched': True}
    return {'story_id': story_id, 'dispatched': False,
            'reason': '故事 %d 尚未拆分镜，无法启动' % story_id}


# ── 1.2.6 原方法名 ↔ 本模块函数名 ──────────────────────────────────────────
def _camel_to_snake(name: str) -> str:
    """emitVideoEvent → emit_video_event"""
    s = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', name)
    s = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', '_', s)
    return s.lower()


def _snake_to_camel(name: str) -> str:
    """notify_batch_task_finished → notifyBatchTaskFinished"""
    parts = [x for x in name.split('_') if x]
    return parts[0] + ''.join(x[:1].upper() + x[1:] for x in parts[1:])


def _orig_map() -> dict:
    """1.2.6 原方法名 → 本模块函数名。

    函数 docstring 头里写着原名(`emitVideoEvent —— ...`)的直接取;
    没写的按 camel→snake 推。
    """
    out = {}
    for fname, fn in list(globals().items()):
        if fname.startswith('_') or not callable(fn):
            continue
        doc = (fn.__doc__ or '')
        m = re.match(r'([A-Za-z][A-Za-z0-9_]*)\s*\u2014\u2014', doc)
        if m:
            out[m.group(1)] = fname          # docstring 里写的原名(最准)
        else:
            out[_snake_to_camel(fname)] = fname
        out.setdefault(fname, fname)          # 本模块的 snake 名也能用
    return out


ORIG_NAMES = _orig_map()


def resolve(name: str) -> str:
    """把 1.2.6 的方法名解析成本模块的函数名; 解析不出来返回原样。"""
    name = str(name or '')
    if name in ORIG_NAMES:
        return ORIG_NAMES[name]
    sn = _camel_to_snake(name)
    if sn in ORIG_NAMES:
        return ORIG_NAMES[sn]
    if name in globals() and callable(globals()[name]):
        return name
    return sn


def list_functions() -> list:
    """本模块可被 pipeline.call 调用的全部函数(含 1.2.6 原名)。"""
    out = []
    for fname, fn in sorted(globals().items()):
        if fname.startswith('_') or fname in ('resolve', 'list_functions'):
            continue
        if not callable(fn):
            continue
        out.append({'fn': fname, 'orig': fname})
    rev = {}
    for orig, local in ORIG_NAMES.items():
        rev.setdefault(local, orig)      # 第一个就是原名(camel)
    for it in out:
        it['orig'] = rev.get(it['fn'], it['fn'])
    return out

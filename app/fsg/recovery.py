# -*- coding: utf-8 -*-
"""fsg 幂等 / 状态机 / 回执 —— 1:1 复刻 1.2.6 的 video_task_recovery 三表。

这是整个产品真正的护城河: **回执认不出来就只查原对话, 绝不重发**。
1.2.6 的原文规矩(逐字):
  不会再次发送 / 不会重新提交 / 未重新发送
  原回复归属未确认，未重新发送
  未取得本条消息的完整平台回执，不计为通过；不会自动重发
  平台已收到卡片确认，本机保存等待状态失败；原任务保留，不会重复确认
  无法确认新对话 / 豆包返回了已有对话，未将旧对话绑定到新任务 / 豆包尚未确认独立的新对话

三张表(1.2.6 原名 → 本模块名):
  video_task_recovery → fsg_task_recovery
  video_task_actions  → fsg_task_actions
  video_task_followups→ fsg_task_followups
"""
import json
import re
import time

from . import consts as C
from . import db

# 失败分类
FAIL_QUOTA = 'quota'
FAIL_CAPTCHA = 'captcha'
FAIL_TEXT_ONLY = 'text_only'
FAIL_NO_CHARGE = 'no_charge'
FAIL_IP_RATELIMIT = 'ip_ratelimit'
FAIL_GENERATION = 'generation'
FAIL_UNKNOWN = 'unknown'

RE_710022004 = re.compile(r'710022004')
RE_710022002 = re.compile(r'710022002')
RE_QUOTA_TEXT = re.compile(r'(额度不足|配额不足|额度已用完|配额已用完|可用额度已用完|'
                         r'账号配额已用完|办公额度已用完|订阅要求|quota exhausted)')
RE_RATELIMIT = re.compile(r'(访问频繁|请求过于频繁|操作太频繁|稍后再试)')
RE_CAPTCHA_TEXT = re.compile(r'(验证码|人机验证|安全验证|滑块|拖动滑块)')
RE_REFUSAL = re.compile(r'(内容审核|审核不通过|安全策略|无法创作|不支持该|违规|'
                        r'无法返回该内容|无法返回此内容|无法提供该内容|不支持上传真实|不支持真实人脸)')

# 原版 doubao-video/internal/rescue 的判定结果(Decision.String 的取值)
DECISION_FOLLOWUP = 'followup'      # 继续追问(平台只给了文字)
DECISION_CONFIRM = 'confirm'        # 发最终确认
DECISION_STOP = 'stop'              # 停止追发(平台在处理别的任务/对话已前进)
DECISION_QUOTA = 'quota'            # 额度/配额问题 → 换号, 不消耗救援次数
DECISION_CAPTCHA = 'captcha'        # 要人机验证 → 等人工
DECISION_REFUSAL = 'refusal'        # 内容审核拒绝 → 不追问


def rescue_decision(reply_text: str = '', note: str = '') -> dict:
    """原版 rescue.Config.Classify —— 把平台回复归类, 决定要不要追问。

    原版的规矩(逐字):
      「停止追发」「额度不足回复对应的救援」「不消耗救援次数」
      「原对话已有后续提问」「平台后续回复未生成」
    """
    t = '%s\n%s' % (reply_text or '', note or '')
    if RE_CAPTCHA_TEXT.search(t) or RE_710022004.search(t):
        return {'decision': DECISION_CAPTCHA, 'reason': '要人机验证, 等人工处理'}
    if RE_QUOTA_TEXT.search(t) or 'quota exhausted' in t:
        return {'decision': DECISION_QUOTA, 'reason': '额度/配额不足, 换号重试'}
    if RE_REFUSAL.search(t):
        return {'decision': DECISION_REFUSAL, 'reason': '平台内容审核拒绝, 不追问'}
    if RE_RATELIMIT.search(t) or RE_710022002.search(t):
        return {'decision': DECISION_STOP, 'reason': '平台要求降低请求频率, 停止追发'}
    if '原对话已有后续提问' in t or '原对话已有新进展' in t:
        return {'decision': DECISION_STOP, 'reason': '原对话已有后续提问, 停止追发'}
    if '已确认' in t or '确认收到' in t:
        return {'decision': DECISION_FOLLOWUP, 'reason': '平台已确认, 继续等结果'}
    return {'decision': DECISION_FOLLOWUP, 'reason': '平台只回了文字, 继续追问'}


def last_reply_text(task_id: int) -> str:
    """任务最近一次平台回复(日志里的最后一条 error/info)。"""
    row = db.q1('SELECT message FROM fsg_task_logs WHERE task_id=? ORDER BY id DESC LIMIT 1',
                 (task_id,))
    return str(row['message'] or '') if row else ''


# ── stage ──────────────────────────────────────────────────────────────────
def mark_stage(task_id: int, stage: str, note: str = ''):
    db.ex('UPDATE fsg_task_recovery SET stage=?, note=?, updated_at=?, progress_at=? '
          'WHERE task_id=?', (stage, note or '', int(time.time()), int(time.time()), task_id))


def get_stage(task_id: int) -> str:
    row = db.q1('SELECT stage FROM fsg_task_recovery WHERE task_id=?', (task_id,))
    return row['stage'] if row else ''


def ensure_recovery(task_id: int) -> dict:
    row = db.q1('SELECT * FROM fsg_task_recovery WHERE task_id=?', (task_id,))
    if row:
        return dict(row)
    db.ex('INSERT OR IGNORE INTO fsg_task_recovery(task_id) VALUES(?)', (task_id,))
    return dict(db.q1('SELECT * FROM fsg_task_recovery WHERE task_id=?', (task_id,)))


# ── request 快照(防重复提交的关键) ─────────────────────────────────────────
def snapshot_request(task_id: int, request_obj: dict):
    """把本次提交的原文落库。救援/续发时原样复用, 绝不二次改写。"""
    db.ex('UPDATE fsg_task_recovery SET request_json=?, updated_at=? WHERE task_id=?',
          (json.dumps(request_obj, ensure_ascii=False), int(time.time()), task_id))


def load_request(task_id: int) -> dict:
    row = db.q1('SELECT request_json FROM fsg_task_recovery WHERE task_id=?', (task_id,))
    if not row or not row['request_json']:
        return {}
    try:
        return json.loads(row['request_json'])
    except Exception:
        return {}


# ── 动作幂等 ───────────────────────────────────────────────────────────────
def has_action(task_id: int, action_key: str) -> bool:
    return bool(db.q1('SELECT 1 FROM fsg_task_actions WHERE task_id=? AND action_key=?',
                      (task_id, action_key)))


def record_action(task_id: int, action_key: str, question_id: str = '',
                  state: str = 'attempted') -> bool:
    """登记一个动作。同 (task_id, action_key) 只允许一次。

    返回 True = 本次是首次登记(允许执行); False = 已经做过(禁止重发)。

    ⚠ 2026-12-05 修: 原来这里 `return not has_action(...)` —— 首次登记后 has_action 为真,
    于是**永远返回 False**, 调用方 `if not record_action(...)` 恒成立 →
    视频第一次提交就被「不会再次发送」挡死(video.submit / pipeline.submit 都不可用)。
    """
    cur = db.ex('INSERT OR IGNORE INTO fsg_task_actions(task_id,action_key,state,created_at,question_id) '
                'VALUES(?,?,?,?,?)', (task_id, action_key, state, int(time.time()), question_id or ''))
    try:
        return int(cur.rowcount or 0) > 0     # 原子: 真插进去才算首次登记
    except Exception:
        return not has_action(task_id, action_key)


def set_action_state(task_id: int, action_key: str, state: str):
    db.ex('UPDATE fsg_task_actions SET state=? WHERE task_id=? AND action_key=?',
          (state, task_id, action_key))


def action_state(task_id: int, action_key: str) -> str:
    row = db.q1('SELECT state FROM fsg_task_actions WHERE task_id=? AND action_key=?',
                (task_id, action_key))
    return row['state'] if row else ''


# ── 追问/救援 ──────────────────────────────────────────────────────────────
def record_followup(task_id: int, conversation_id: str, message_text: str,
                    question_id: str = '', confirmed: bool = False):
    db.ex('INSERT OR IGNORE INTO fsg_task_followups'
          '(task_id,conversation_id,message_text,question_id,confirmed) VALUES(?,?,?,?,?)',
          (task_id, conversation_id, message_text, question_id or '', 1 if confirmed else 0))


def followup_confirmed(task_id: int, conversation_id: str, message_text: str) -> bool:
    row = db.q1('SELECT confirmed FROM fsg_task_followups '
                'WHERE task_id=? AND conversation_id=? AND message_text=?',
                (task_id, conversation_id, message_text))
    return bool(row and row['confirmed'])


def confirmed_followup(task_id: int, conversation_id: str, message_text: str):
    db.ex('UPDATE fsg_task_followups SET confirmed=1 '
          'WHERE task_id=? AND conversation_id=? AND message_text=?',
          (task_id, conversation_id, message_text))


def rescue_count(task_id: int) -> int:
    row = db.q1('SELECT COUNT(*) AS n FROM fsg_task_followups WHERE task_id=?', (task_id,))
    return int(row['n']) if row else 0


def rescue_budget_left(task_id: int) -> int:
    """还能追问几次。1.2.6: 3 次救援 + 1 次最终确认。"""
    return max(0, C.RESCUE_MAX + C.RESCUE_FINAL_MAX - rescue_count(task_id))


def should_rescue(task_id: int) -> bool:
    return rescue_budget_left(task_id) > 0


def rescue_level(task_id: int) -> int:
    """1=首次救援 2=二次 3=最终确认。"""
    n = rescue_count(task_id)
    if n <= 0:
        return 1
    if n < C.RESCUE_MAX:
        return 2
    return 3


# ── 回执判定 ───────────────────────────────────────────────────────────────
def receipt_ok(question_id: str = '', conversation_id: str = '',
               ack_conversation_id: str = '', ack_question_id: str = '') -> bool:
    """回执认账吗?

    1.2.6 的判定要点:
      必须拿到 question_id(提问编号) 才能认定"这条确实发出去了";
      且 conversation_id 要和 ACK 的 conversation 对得上;
      认不出 → 返回 False, 调用方**只能去查原对话, 不许重发**。
    """
    if not question_id:
        return False
    if ack_question_id and question_id != ack_question_id:
        return False
    if ack_conversation_id and conversation_id and ack_conversation_id != conversation_id:
        return False
    return True


def set_ack(task_id: int, conversation_id: str, question_id: str):
    db.ex('UPDATE fsg_task_recovery SET ack_conversation_id=?, ack_question_id=?, updated_at=? '
          'WHERE task_id=?', (conversation_id or '', question_id or '', int(time.time()), task_id))


def set_initial_question(task_id: int, question_id: str):
    db.ex('UPDATE fsg_task_recovery SET initial_question_id=?, updated_at=? WHERE task_id=?',
          (question_id or '', int(time.time()), task_id))


def new_conversation_confirmed(returned_conversation_id: str, expected_local_id: str,
                               returned_local_id: str = '') -> bool:
    """豆包返回的是不是**独立的新对话**?

    1.2.6: 豆包返回了已有对话，未将旧对话绑定到新任务 / 豆包尚未确认独立的新对话
    判定: 返回的 local_conversation_id 必须和本次请求的一致(且非空),
          否则视为"平台返回了旧对话", 不认领。
    """
    if not returned_local_id:
        return False
    if expected_local_id and returned_local_id != expected_local_id:
        return False
    return True


# ── 失败分类 ───────────────────────────────────────────────────────────────
def classify_failure(err_text: str) -> str:
    t = err_text or ''
    if RE_710022004.search(t) or '人机验证' in t or 'captcha' in t.lower():
        return FAIL_CAPTCHA
    if RE_710022002.search(t) or '访问频繁' in t or 'IP 频控' in t:
        return FAIL_IP_RATELIMIT
    if '办公额度已用完' in t:
        return FAIL_QUOTA
    if RE_QUOTA_TEXT.search(t) or '额度不足' in t or '配额不足' in t:
        return FAIL_QUOTA
    if '未扣除' in t:
        return FAIL_NO_CHARGE
    if '只返回文字' in t or '未返回视频' in t:
        return FAIL_TEXT_ONLY
    if '生成失败' in t or '生成错误' in t:
        return FAIL_GENERATION
    return FAIL_UNKNOWN


def quota_blocked(task_id: int) -> bool:
    """额度用尽 → 这个账号今天不要再派活。"""
    row = db.q1('SELECT quota_state FROM fsg_task_recovery WHERE task_id=?', (task_id,))
    return bool(row and row['quota_state'] in (C.QUOTA_CONSUMED, C.QUOTA_RESERVED))


def set_quota(task_id: int, account_id: int, quota_date: str, state: str):
    db.ex('UPDATE fsg_task_recovery SET quota_account_id=?, quota_date=?, quota_state=?, '
          'updated_at=? WHERE task_id=?',
          (account_id or 0, quota_date or '', state or C.QUOTA_UNKNOWN, int(time.time()), task_id))


def reset_for_canvas(task_id: int, request_json: str = '',
                     dialogue_conversation_id: str = '', quota_account_id: int = 0,
                     quota_date: str = '') -> None:
    """1.2.6 的画布路由 recovery 重置(逐字对应其 UPDATE 语句)。

    submission_route='canvas' / stage='queued' / quota_state='canvas_reserved',
    并清空 execution_json / remote_id / reply_signature / initial_question_id /
    ack_conversation_id / ack_question_id / background_* / recovery_checks /
    next_check_at / verification_decision
    """
    db.ex("UPDATE fsg_task_recovery SET request_json=?, submission_route='canvas',"
          " dialogue_conversation_id=?, stage='queued', quota_account_id=?,"
          " quota_date=?, quota_state='canvas_reserved', progress_at=?,"
          " execution_json='', remote_id='', reply_signature='', initial_question_id='',"
          " ack_conversation_id='', ack_question_id='', background_started_at=0,"
          " background_wait_until=0, background_card_question_id='',"
          " recovery_checks=0, next_check_at=0, verification_decision=''"
          " WHERE task_id=?", (request_json or '', dialogue_conversation_id or '',
                               int(quota_account_id or 0), quota_date or '', int(time.time()),
                               task_id))


def release_quota(task_id: int):
    set_quota(task_id, 0, '', C.QUOTA_RELEASED)


# ── 日志 ───────────────────────────────────────────────────────────────────
def log(task_id: int, message: str, level: str = 'info'):
    db.ex('INSERT INTO fsg_task_logs(task_id,level,message,created_at) VALUES(?,?,?,?)',
          (task_id, level, message, int(time.time())))


def logs(task_id: int, limit: int = 200):
    return db.q('SELECT level,message,created_at FROM fsg_task_logs WHERE task_id=? '
                'ORDER BY id DESC LIMIT ?', (task_id, limit))

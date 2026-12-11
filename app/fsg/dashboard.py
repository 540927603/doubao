# -*- coding: utf-8 -*-
"""fsg 工作台统计 —— 1:1 复刻 1.2.6 的 dashboard_recovered.go。

对应二进制符号:
  main.dashTodayOverview    今日概览
  main.dashAccountDaily     账号日维度
  main.dashBatchOverview    批次概览
  main.dashFailureTopN      失败 TOP N
  main.dashQuotaOverview    额度概览
  main.dashAvailability     可用性
"""
import time
from collections import Counter, defaultdict

from . import account as A
from . import db

# 任务状态(1.2.6 的 tasks.status)
ST_PENDING = 0
ST_SUBMITTING = 1
ST_SUCCESS = 2
ST_FAILED = 3
ST_CONFIRM = 4
ST_RUNNING = 5
ST_VERIFY = 6

STATUS_TEXT = {
    ST_PENDING: '待提交', ST_SUBMITTING: '提交中', ST_SUCCESS: '成功',
    ST_FAILED: '失败', ST_CONFIRM: '待确认', ST_RUNNING: '运行中', ST_VERIFY: '待验证',
}


def _today_bounds() -> tuple:
    t = time.localtime()
    start = int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))
    return start, start + 86400


def today_overview() -> dict:
    """今日概览: 任务总数/成功/失败/在跑 + 账号数 + 今日额度消耗。"""
    s, e = _today_bounds()
    row = db.q1(
        "SELECT COUNT(*) AS total,"
        " SUM(CASE WHEN status IN (2) THEN 1 ELSE 0 END) AS success,"
        " SUM(CASE WHEN status = 3 THEN 1 ELSE 0 END) AS failed,"
        " SUM(CASE WHEN status IN (0,1,4,5,6) THEN 1 ELSE 0 END) AS running"
        " FROM fsg_tasks WHERE created_at >= ? AND created_at < ?", (s, e))
    row = dict(row) if row else {'total': 0, 'success': 0, 'failed': 0, 'running': 0}
    accs = A.list_accounts()
    row['accounts'] = len(accs)
    row['accounts_enabled'] = len([a for a in accs if a.get('enabled')])
    row['quota_total'] = sum(int(a.get('daily_quota') or 0) for a in accs)
    row['quota_used'] = sum(int(a.get('used_today') or 0) for a in accs)
    return row


def account_daily() -> list:
    """账号维度: 每个号的启用态/额度/冷却/办公能力。"""
    out = []
    now = int(time.time())
    for a in A.list_accounts():
        out.append({
            'id': a['id'], 'nickname': a.get('nickname') or '',
            'enabled': a.get('enabled'), 'status': a.get('status'),
            'daily_quota': a.get('daily_quota'), 'used_today': a.get('used_today'),
            'left': max(0, int(a.get('daily_quota') or 0) - int(a.get('used_today') or 0)),
            'cooldown_left': max(0, int(a.get('cooldown_until') or 0) - now),
            'office_capability': A.office_capability(a['id']),
            'last_check_at': a.get('last_check_at') or 0,
        })
    return out


def batch_overview() -> list:
    """按模型/比例聚合的任务概览。"""
    rows = db.q('SELECT model, ratio, status, COUNT(*) AS n FROM fsg_tasks '
                'GROUP BY model, ratio, status')
    agg = defaultdict(lambda: {'total': 0, 'success': 0, 'failed': 0, 'running': 0})
    for r in rows:
        d = dict(r)
        k = (d['model'], d['ratio'])
        agg[k]['total'] += int(d['n'])
        if int(d['status']) == ST_SUCCESS:
            agg[k]['success'] += int(d['n'])
        elif int(d['status']) == ST_FAILED:
            agg[k]['failed'] += int(d['n'])
        else:
            agg[k]['running'] += int(d['n'])
    return [{'model': k[0], 'ratio': k[1], **v} for k, v in agg.items()]


def failure_topn(n: int = 10) -> list:
    """失败 TOP N: 按错误文案归类计数。"""
    rows = db.q("SELECT error_msg FROM fsg_tasks WHERE status=? AND COALESCE(error_msg,'')<>'' "
                "ORDER BY id DESC LIMIT 500", (ST_FAILED,))
    c = Counter()
    for r in rows:
        msg = (r['error_msg'] or '').strip()
        if not msg:
            continue
        c[msg.split('：')[0].split(':')[0][:40]] += 1
    return [{'reason': k, 'count': v} for k, v in c.most_common(int(n))]


def quota_overview() -> dict:
    """额度概览: 账号池总额度 / 已用 / 剩余 + 画布额度。"""
    accs = A.list_accounts()
    total = sum(int(a.get('daily_quota') or 0) for a in accs)
    used = sum(int(a.get('used_today') or 0) for a in accs)
    canvas = db.q1('SELECT COALESCE(SUM(seconds),0) AS s, COUNT(*) AS n FROM fsg_canvas_video_quota')
    return {
        'account_total': total, 'account_used': used, 'account_left': max(0, total - used),
        'canvas_seconds': int(canvas['s']) if canvas else 0,
        'canvas_rows': int(canvas['n']) if canvas else 0,
    }


def availability() -> dict:
    """可用性: 现在能不能派活。"""
    accs = A.available_accounts()
    return {
        'eligible': len(accs),
        'minimum': 1,
        'ok': len(accs) > 0,
        'message': ('有效国内豆包账号不足' if not accs else ''),
    }


def summary() -> dict:
    return {
        'today': today_overview(),
        'accounts': account_daily(),
        'batches': batch_overview(),
        'failures': failure_topn(),
        'quota': quota_overview(),
        'availability': availability(),
    }

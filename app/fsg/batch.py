# -*- coding: utf-8 -*-
"""fsg 批量队列 —— 1:1 复刻 1.2.6 的 batch_recovered / batch_excel_recovered。

对应二进制: main.batch_*.go / internal/batch(8 子包)
1:1 规则(实测自二进制):
  · Excel 模板列: 提示词 / 时长 / 标题  (含表头只有列名 → 无数据行)
  · 单批最多 %d 条;  提示词超过 %d 字符已跳过;  空白行已跳过
  · 每条: 序号 / 提示词 / 比例 / 模型 / 时长 / 参考图 / 参考图快照
  · 队列默认: min_interval_sec=180, max_concurrency=1, ratio=9:16, model=seedance_2.0_fast
  · 每条时长必须适用于当前通道或模型 → "第 %d 条时长 %d 秒不适用于当前通道或模型"
  · 参考图超限 → "本地视频第%d条最多支持%d张参考图，原图片未丢弃"
"""
import io
import json
import os
import time

from . import consts as C
from . import db
from . import gate

EXCEL_HEADER = ['提示词', '时长', '标题']
MAX_BATCH = 100
MAX_PROMPT_LEN = 2000

ERR_OPEN_XLSX = '打开 Excel 失败: %s'
ERR_NO_SHEET = 'Excel 没有任何工作表'
ERR_ONLY_HEADER = 'Excel 仅有表头，没有数据行'
ERR_NO_ROWS = 'Excel 没有任何有效数据行'
ERR_EMBED_IMG = '读取 Excel 内嵌图片失败: %s'
ERR_GENERATE_TPL = '生成模板失败: %s'
ERR_SAVE_TPL = '保存模板失败: %s'


class BatchError(Exception):
    pass


def _now():
    return int(time.time())


# ── 队列 CRUD ──────────────────────────────────────────────────────────────
def list_queues() -> list:
    return [dict(r) for r in db.q('SELECT * FROM fsg_batch_queues ORDER BY id DESC')]


def get_queue(qid: int) -> dict:
    row = db.q1('SELECT * FROM fsg_batch_queues WHERE id=?', (qid,))
    if not row:
        raise BatchError('队列不存在')
    d = dict(row)
    d['items'] = list_items(qid)
    return d


def create_queue(name: str, ratio: str = '9:16', model: str = 'seedance_2.0_fast',
                 duration: int = 0, min_interval_sec: int = 180,
                 max_concurrency: int = 1, platform: str = 'doubao') -> int:
    db.ex('INSERT INTO fsg_batch_queues(name,status,platform,ratio,model,duration,'
          'min_interval_sec,max_concurrency,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
          (name, 'pending', platform, ratio, model, int(duration),
           int(min_interval_sec), int(max_concurrency), _now()))
    row = db.q1('SELECT id FROM fsg_batch_queues ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def update_queue(qid: int, **fields):
    allowed = ('name', 'status', 'paused_reason', 'ratio', 'model', 'duration',
               'min_interval_sec', 'max_concurrency', 'platform',
               'canvas_quality', 'canvas_no_watermark')
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append('%s=?' % k)
            vals.append(v)
    if not sets:
        return
    vals.append(qid)
    db.ex('UPDATE fsg_batch_queues SET %s WHERE id=?' % ', '.join(sets), vals)


def delete_queue(qid: int):
    db.ex('DELETE FROM fsg_batch_items WHERE queue_id=?', (qid,))
    db.ex('DELETE FROM fsg_batch_queues WHERE id=?', (qid,))


def list_items(qid: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT * FROM fsg_batch_items WHERE queue_id=? ORDER BY seq ASC', (qid,))]


def append_item(qid: int, prompt: str, ratio: str = '', model: str = '',
                duration: int = 0, ref_uris=()) -> int:
    seq = len(list_items(qid)) + 1
    db.ex('INSERT INTO fsg_batch_items(queue_id,seq,prompt,ratio,model,status,'
          'ref_image_uris,reference_snapshot_json,duration,created_at) '
          'VALUES(?,?,?,?,?,0,?,?,?,?)',
          (qid, seq, prompt, ratio, model,
           json.dumps(list(ref_uris), ensure_ascii=False),
           json.dumps({'uris': list(ref_uris), 'at': _now()}, ensure_ascii=False),
           int(duration), _now()))
    row = db.q1('SELECT id FROM fsg_batch_items WHERE queue_id=? AND seq=?', (qid, seq))
    return int(row['id']) if row else 0


def delete_item(item_id: int):
    db.ex('DELETE FROM fsg_batch_items WHERE id=?', (item_id,))


def update_item(item_id: int, **fields):
    allowed = ('prompt', 'ratio', 'model', 'status', 'task_id', 'error_msg',
               'ref_image_uris', 'reference_snapshot_json', 'duration', 'seq')
    sets, vals = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append('%s=?' % k)
            vals.append(v)
    if not sets:
        return
    vals.append(item_id)
    db.ex('UPDATE fsg_batch_items SET %s WHERE id=?' % ', '.join(sets), vals)


def abort_queue(qid: int) -> dict:
    """BatchAbort —— 放弃队列(已提交的不回滚)。"""
    update_queue(qid, status='aborted')
    return get_queue(qid)


def pause_queue(qid: int, reason: str = '') -> dict:
    """BatchPause —— 暂停(1.2.6: 队列已停止(孤儿数据自动清理))。"""
    update_queue(qid, status='paused', paused_reason=reason or '已暂停')
    return get_queue(qid)


def resume_queue(qid: int) -> dict:
    update_queue(qid, status='pending', paused_reason='')
    return get_queue(qid)


def retry_item(item_id: int) -> dict:
    """BatchRetryItem —— 重试一条(状态清零, 换号重发)。"""
    update_item(item_id, status=0, task_id=0, error_msg='')
    row = db.q1('SELECT * FROM fsg_batch_items WHERE id=?', (item_id,))
    return dict(row) if row else {}


def reorder_items(qid: int, order_ids) -> dict:
    """BatchReorderItems —— 按给定 id 顺序重排 seq。"""
    for i, iid in enumerate(order_ids or (), 1):
        update_item(int(iid), seq=i)
    return get_queue(qid)


def clear_history(qid: int) -> dict:
    """BatchClearHistory —— 清已完成条目。"""
    db.ex('DELETE FROM fsg_batch_items WHERE queue_id=? AND status IN (2,3)', (qid,))
    q = get_queue(qid)
    update_queue(qid, total=len(q['items']), success=0, failed=0)
    return get_queue(qid)


def preview_refs(item_id: int) -> dict:
    """PreviewBatchVideoReferences —— 预览该条冻结的参考图快照。"""
    snap = snapshot_refs(item_id)
    return {'uris': (snap or {}).get('uris', []), 'at': (snap or {}).get('at', 0)}


def snapshot_refs(item_id: int):
    """参考图快照(1.2.6: batch_items.reference_snapshot_json) —— 提交时冻结, 防止中途被改。"""
    row = db.q1('SELECT reference_snapshot_json FROM fsg_batch_items WHERE id=?', (item_id,))
    if not row:
        return {}
    try:
        return json.loads(row['reference_snapshot_json'] or '{}')
    except Exception:
        return {}


# ── Excel 模板 ─────────────────────────────────────────────────────────────
def export_template(path: str = '') -> str:
    """生成 Excel 模板(列: 提示词 / 时长 / 标题)。"""
    try:
        from openpyxl import Workbook
    except ImportError as e:
        raise BatchError('缺少 openpyxl, 批量队列 Excel 不可用(%s)' % e)
    except Exception as e:
        raise BatchError(ERR_GENERATE_TPL % e)
    wb = Workbook()
    ws = wb.active
    ws.title = '批量'
    ws.append(EXCEL_HEADER)
    ws.column_dimensions['A'].width = 60
    ws.column_dimensions['B'].width = 10
    ws.column_dimensions['C'].width = 30
    ws.append(['一只橘猫在雨中的屋檐下奔跑，特写，暖色调', 5, '示例镜'])
    out = path or os.path.join(os.path.expanduser('~'), '.doubaoclient', 'fsg', '批量模板.xlsx')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    try:
        wb.save(out)
    except Exception as e:
        raise BatchError(ERR_SAVE_TPL % e)
    return out


def parse_excel(path: str, ratio: str = '9:16', model: str = 'seedance_2.0_fast',
                default_duration: int = 5, max_refs: int = 9) -> list:
    """解析 Excel → 条目列表。1.2.6 的全部报错逐字。"""
    try:
        from openpyxl import load_workbook
    except ImportError as e:
        raise BatchError('缺少 openpyxl, 批量队列 Excel 不可用(%s)' % e)
    except Exception as e:
        raise BatchError(ERR_OPEN_XLSX % e)
    try:
        wb = load_workbook(path, data_only=True)
    except Exception as e:
        raise BatchError(ERR_OPEN_XLSX % e)
    if not wb.sheetnames:
        raise BatchError(ERR_NO_SHEET)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise BatchError(ERR_ONLY_HEADER)
    header = [str(c or '').strip() for c in rows[0]]
    idx = {}
    for i, h in enumerate(header):
        if h in EXCEL_HEADER:
            idx[h] = i
    if '提示词' not in idx:
        raise BatchError(ERR_NO_ROWS)
    body = rows[1:]
    if not body:
        raise BatchError(ERR_ONLY_HEADER)
    out = []
    skipped = 0
    for r in body:
        if not r or all(c is None or str(c).strip() == '' for c in r):
            skipped += 1
            continue
        prompt = str(r[idx['提示词']] or '').strip() if idx['提示词'] < len(r) else ''
        if not prompt:
            skipped += 1
            continue
        if len(prompt) > MAX_PROMPT_LEN:
            skipped += 1
            continue
        dur = default_duration
        if '时长' in idx and idx['时长'] < len(r) and r[idx['时长']] is not None:
            try:
                dur = int(float(r[idx['时长']]))
            except Exception:
                dur = default_duration
        title = ''
        if '标题' in idx and idx['标题'] < len(r) and r[idx['标题']] is not None:
            title = str(r[idx['标题']]).strip()
        out.append({'prompt': prompt, 'duration': dur, 'title': title,
                    'ratio': ratio, 'model': model})
    if not out:
        raise BatchError(ERR_NO_ROWS)
    if len(out) > MAX_BATCH:
        raise BatchError('单批最多 %d 条，当前 %d 条' % (MAX_BATCH, len(out)))
    # 闸门: 每条时长必须适用
    allowed = (C.DUR_CHANNEL_SET if model != 'seedance_2.0_fast'
               else tuple(range(C.DUR_DOUBAO_MIN, C.DUR_DOUBAO_MAX + 1)))
    for i, it in enumerate(out, 1):
        gate.check_batch_item_duration(i, it['duration'], allowed)
    return out


def import_excel(qid: int, path: str, **kw) -> dict:
    items = parse_excel(path, **kw)
    for it in items:
        append_item(qid, it['prompt'], it['ratio'], it['model'], it['duration'])
    q = get_queue(qid)
    update_queue(qid, total=len(q['items']))
    return {'queue_id': qid, 'imported': len(items)}


# ── 调度 ───────────────────────────────────────────────────────────────────
def next_runnable(qid: int, allowed_durations=None) -> dict:
    """取下一条该跑的(间隔 180s / 并发 1)。"""
    q = get_queue(qid)
    if q['status'] not in ('pending', 'running'):
        return {}
    running = [i for i in q['items'] if int(i['status']) == 1]
    if len(running) >= int(q['max_concurrency'] or 1):
        return {}
    last = db.q1('SELECT MAX(created_at) AS t FROM fsg_batch_items '
                 'WHERE queue_id=? AND status IN (1,2,4)', (qid,))
    last_t = int(last['t'] or 0) if last else 0
    if last_t and (_now() - last_t) < int(q['min_interval_sec'] or 0):
        return {}
    for it in q['items']:
        if int(it['status']) == 0:
            return it
    return {}


def mark_item(item_id: int, status: int, task_id: int = 0, error: str = ''):
    update_item(item_id, status=status, task_id=task_id, error_msg=error)
    row = db.q1('SELECT queue_id FROM fsg_batch_items WHERE id=?', (item_id,))
    if row:
        qid = int(row['queue_id'])
        q = get_queue(qid)
        update_queue(qid,
                     total=len(q['items']),
                     success=len([i for i in q['items'] if int(i['status']) == 2]),
                     failed=len([i for i in q['items'] if int(i['status']) == 3]))

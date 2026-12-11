# -*- coding: utf-8 -*-
"""fsg 参考素材执行文本 —— 对应 1.2.6 的 prepareVideoReferenceRequest / referenceassets 包。

1:1 规则:
  · 提交前把「参考图 + 提示词」整理成执行文本, UI 上显示「查看本次将发送的文字」
  · 图号用「参考图N / 图N」, 附件本身 name 恒为 ref.jpg(见 consts.ATTACHMENT)
  · 引用图号必须与实际连接数一致, 否则闸门拦截(见 gate.check_ref_matches)
"""
import json
import time

from . import db
from . import prompt as P


def list_assets(active_only: bool = True) -> list:
    sql = 'SELECT * FROM fsg_reference_assets'
    if active_only:
        sql += ' WHERE active=1'
    sql += ' ORDER BY created_at, id'
    return [dict(r) for r in db.q(sql)]


def prepare_request(task_id: int, refs=()) -> dict:
    """生成"本次将发送的文字"+ 图号快照。"""
    assets_ = list_assets()
    items = []
    for i, r in enumerate(refs or (), 1):
        rid = str(r.get('id') or '')
        a = next((x for x in assets_ if x['id'] == rid), None)
        items.append({'no': i, 'id': rid,
                      'name': (a or {}).get('name') or r.get('name') or '',
                      'uri': (a or {}).get('uri') or r.get('uri') or '',
                      'path': (a or {}).get('path') or r.get('path') or '',
                      'voice_audio': (a or {}).get('voice_audio') or ''})
    return {'task_id': task_id, 'items': items, 'execution_text': '',
            'snapshot_at': int(time.time()),
            'hint': '提示词正文由调用方传入, 本函数只负责图号与素材快照'}

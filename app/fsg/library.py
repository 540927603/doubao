# -*- coding: utf-8 -*-
"""fsg 素材库 / 任务库 —— 1:1 复刻 1.2.6 的 library_recovered / task_library_recovered。

对应二进制: main.library_recovered.go / task_library_recovered.go
1:1 规则: 素材库名称不能为空 / 素材库名称不能超过 30 字
"""
import time

from . import db

ERR_NAME_EMPTY = '素材库名称不能为空'
ERR_NAME_LONG = '素材库名称不能超过 30 字'
MAX_NAME = 30


class LibraryError(Exception):
    pass


def list_libraries() -> list:
    out = []
    for r in db.q('SELECT * FROM fsg_libraries ORDER BY sort ASC, id ASC'):
        d = dict(r)
        d['task_count'] = len(list_tasks(d['id']))
        out.append(d)
    return out


def create_library(name: str, icon: str = '') -> int:
    name = (name or '').strip()
    if not name:
        raise LibraryError(ERR_NAME_EMPTY)
    if len(name) > MAX_NAME:
        raise LibraryError(ERR_NAME_LONG)
    db.ex('INSERT INTO fsg_libraries(name,icon,sort,created_at) VALUES(?,?,?,?)',
          (name, icon, len(list_libraries()), int(time.time())))
    row = db.q1('SELECT id FROM fsg_libraries ORDER BY id DESC LIMIT 1')
    return int(row['id']) if row else 0


def rename_library(lib_id: int, name: str):
    name = (name or '').strip()
    if not name:
        raise LibraryError(ERR_NAME_EMPTY)
    if len(name) > MAX_NAME:
        raise LibraryError(ERR_NAME_LONG)
    db.ex('UPDATE fsg_libraries SET name=? WHERE id=?', (name, lib_id))


def delete_library(lib_id: int):
    db.ex('DELETE FROM fsg_task_libraries WHERE library_id=?', (lib_id,))
    db.ex('DELETE FROM fsg_libraries WHERE id=?', (lib_id,))


def add_task(lib_id: int, task_id: int):
    db.ex('INSERT OR IGNORE INTO fsg_task_libraries(task_id,library_id,added_at) '
          'VALUES(?,?,?)', (task_id, lib_id, int(time.time())))


def remove_task(lib_id: int, task_id: int):
    db.ex('DELETE FROM fsg_task_libraries WHERE library_id=? AND task_id=?', (lib_id, task_id))


def list_tasks(lib_id: int) -> list:
    return [dict(r) for r in db.q(
        'SELECT t.* FROM fsg_tasks t JOIN fsg_task_libraries tl ON tl.task_id=t.id '
        'WHERE tl.library_id=? ORDER BY t.id DESC', (lib_id,))]


def task_library_ids(task_id: int) -> list:
    return [int(r['library_id']) for r in db.q(
        'SELECT library_id FROM fsg_task_libraries WHERE task_id=?', (task_id,))]

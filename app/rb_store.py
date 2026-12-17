# -*- coding: utf-8 -*-
"""RB工作流 · 本地账号池存储。

客户在 EXE 本机登录的平台账号(RH国内/RH国际/爱思/Vidu)落在这里, 供:
  · 客户端复用登录态(刷新额度/重登, 不再让用户反复输密码)
  · 账号凭据回传服务器(rb_accounts 表, 总后台「Rb工作流」可查)

落盘用 crypto.encrypt(设备指纹派生的 Fernet) 加密敏感字段, 拷到别的机器解不开。
"""

import json
import os
import threading
import time

from . import crypto, paths

_LOCK = threading.RLock()
_FILE = 'rb_accounts.json'
_SENSITIVE = ('pwd', 'token', 'api_key', 'cookie', 'refresh_token')


def _path():
    return os.path.join(paths.data_dir(), _FILE)


def _decode(value):
    if not value:
        return ''
    try:
        return crypto.decrypt(value)
    except Exception:
        return ''


def _encode(value):
    if not value:
        return ''
    try:
        return crypto.encrypt(str(value))
    except Exception:
        return ''


def load():
    """读本地账号列表(敏感字段已解密)。"""
    with _LOCK:
        try:
            with open(_path(), 'r', encoding='utf-8') as fh:
                rows = json.load(fh)
        except (OSError, ValueError):
            return []
        if not isinstance(rows, list):
            return []
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            for key in _SENSITIVE:
                item[key] = _decode(item.get(key))
            out.append(item)
        return out


def save(rows):
    """写本地账号列表(敏感字段加密)。"""
    with _LOCK:
        payload = []
        for row in rows or []:
            item = dict(row)
            for key in _SENSITIVE:
                item[key] = _encode(item.get(key))
            payload.append(item)
        tmp = _path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, _path())
    return True


def upsert(row):
    """按 (platform, account_name) 覆盖写入, 返回落库后的整条记录。"""
    with _LOCK:
        rows = load()
        key = (str(row.get('platform') or ''), str(row.get('account_name') or ''))
        merged = None
        out = []
        for item in rows:
            if (str(item.get('platform') or ''), str(item.get('account_name') or '')) == key:
                merged = dict(item)
                merged.update(row)
                out.append(merged)
            else:
                out.append(item)
        if merged is None:
            merged = dict(row)
            out.append(merged)
        save(out)
        return merged


def remove(platform, account_name):
    """删掉一个本地账号。"""
    with _LOCK:
        rows = load()
        out = [r for r in rows
               if not (str(r.get('platform') or '') == str(platform)
                       and str(r.get('account_name') or '') == str(account_name))]
        save(out)
        return True


def find(platform, account_name):
    """按 (platform, account_name) 取一条。"""
    for row in load():
        if (str(row.get('platform') or '') == str(platform)
                and str(row.get('account_name') or '') == str(account_name)):
            return row
    return None


# ── 本地导入到 RH 的工作流映射(model_id → workflow_id) ──
_WF_MAP_FILE = 'rb_workflows.json'


def _wf_map_path():
    return os.path.join(paths.data_dir(), _WF_MAP_FILE)


def load_workflow_map():
    """读本地已导入的工作流映射 {"platform|account|model": {...}}。"""
    with _LOCK:
        try:
            with open(_wf_map_path(), 'r', encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}


def _wf_key(platform, account_name, model_id):
    return '%s|%s|%s' % (platform or '', account_name or '', model_id)


def get_workflow_id(platform, account_name, model_id):
    """取「这个账号上这个模型的工作流 id」(没有返回 '')。"""
    entry = load_workflow_map().get(_wf_key(platform, account_name, model_id))
    if not isinstance(entry, dict):
        return ''
    return str(entry.get('workflow_id') or '')


def save_workflow_id(model_id, workflow_id, platform='', account_name=''):
    """记住「该模型在这个 RH 账号里的工作流 id」(每个账号各自一份)。"""
    with _LOCK:
        data = load_workflow_map()
        data[_wf_key(platform, account_name, model_id)] = {
            'workflow_id': str(workflow_id), 'platform': str(platform),
            'account_name': str(account_name), 'model_id': str(model_id),
            'at': time.strftime('%Y-%m-%d %H:%M:%S')}
        tmp = _wf_map_path() + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, _wf_map_path())
        return data[_wf_key(platform, account_name, model_id)]

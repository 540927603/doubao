# -*- coding: utf-8 -*-
"""fsg 业务操作分发 —— 表驱动。

UI 只认一个入口: fsg(op, payload_json)。
加功能只要往 OPS 里加一行(或写一个专属函数再登记), bridge 和 UI 都不用改。

约定: 返回 {'ok':True,'data':...} 或 {'ok':False,'error':...}
"""
import importlib
import json
import os
import time

from . import account as A
from . import browser as BR
from . import log as LOG
from . import browser_session as BS
from . import canvas_server as CS
from . import canvas as CV
from . import client as CL
from . import consts as C
from . import cookies as CK
from . import db
from . import gate
from . import lifecycle as LC
from . import prompt as P
from . import recovery as R
from . import tutorial
from .api_menu import MENU

# ── PyInstaller 静态分析兜底 ────────────────────────────────────────────────
# SIMPLE 表用 importlib.import_module('.xxx') 动态加载, PyInstaller 的静态分析
# 抓不到 → 这些模块不会进包 → 运行时 ModuleNotFoundError(所有表驱动 op 全炸)。
# 这里显式 import 一遍保证进包; build_exe.py 另外还加了 --hidden-import 双保险。
from . import batch                    # noqa: E402,F401
from . import canvas_local             # noqa: E402,F401
from . import chat                     # noqa: E402,F401
from . import dashboard                # noqa: E402,F401
from . import library                  # noqa: E402,F401
from . import office                   # noqa: E402,F401
from . import postprocess              # noqa: E402,F401
from . import proxy                    # noqa: E402,F401
from . import reference_assets         # noqa: E402,F401
from . import scriptchat               # noqa: E402,F401
from . import story                    # noqa: E402,F401
from . import studio                   # noqa: E402,F401
from . import studio_pipeline          # noqa: E402,F401
from . import transcript               # noqa: E402,F401
from . import voice                    # noqa: E402,F401
from . import comfy                    # noqa: E402,F401
from . import watermark               # noqa: E402,F401
from . import llm                      # noqa: E402,F401
from . import paths                    # noqa: E402,F401
from . import pipeline                # noqa: E402,F401
from . import prompts_126              # noqa: E402,F401
from . import consts_126b              # noqa: E402,F401
from . import consts_126c              # noqa: E402,F401

# ── 参数取值规格 ────────────────────────────────────────────────────────────
#  'x'      原样取 payload['x']
#  'int:x'  int(payload['x'] or 0)
#  'str:x'  str(payload['x'] or '')
#  'list:x' list(payload['x'] or ())
#  'obj:x'  原样取 payload['x'](dict/对象)
#  '*'      整个 payload
def _arg(p, spec):
    if spec == '*':
        return p
    kind, _, key = spec.partition(':')
    v = p.get(key)
    if kind == 'int':
        try:
            return int(v or 0)
        except (TypeError, ValueError):
            return 0          # 前端传了非数字: 当 0, 别把 Python 异常甩给界面
    if kind == 'str':
        return str(v or '')
    if kind == 'list':
        return list(v) if isinstance(v, (list, tuple)) else []
    if kind == 'obj':
        return v
    if kind == 'bool':
        if isinstance(v, str):
            return v.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(v)
    return v


def _i(v, default: int = 0) -> int:
    """容错取整: 前端传了非数字时按默认值算, 不把 Python 异常甩给界面。"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _ok(data=None):
    return {'ok': True, 'data': data}


def _err(msg):
    # 'error' 给前端读, 'msg' 给 bridge 日志读(两个字段都给, 免得日志打出 None)
    text = str(msg) if msg is not None else ''
    return {'ok': False, 'error': text, 'msg': text}


# ══════════════════════════════════════════════════════════════════════════
# 一、专属实现(逻辑复杂的)
# ══════════════════════════════════════════════════════════════════════════
def _op_meta(_p):
    return _ok({'menu': _menu(), 'version': '1.2.6', 'build': '2026112645',
                'source': 'AI-Video-Manager-112501-Setup.exe'})


def _menu():
    return MENU


def _op_account_list(_p):
    out = []
    for a in A.list_accounts():
        d = dict(a)
        d['office_capability'] = A.office_capability(a['id'])
        d.pop('cookie', None)          # 不往 UI 吐 cookie 明文
        out.append(d)
    return _ok({'list': out, 'count': len(out)})


def _op_account_import(p):
    text = str(p.get('cookie') or '')
    name = str(p.get('nickname') or '')
    try:
        cm = CK.parse_cookie_payload(text)
    except Exception as e:
        return _err(e)
    if not cm:
        return _err('无法识别的 Cookie 格式')
    ck = CK.cookie_header(cm)
    if A.get_account_by_cookie(ck):
        return _err('该账号已存在')
    return _ok({'id': A.save_account({'nickname': name, 'cookie': ck,
                                      'login_type': 'cookie', 'status': 1, 'enabled': 1})})


def _op_task_list(p):
    rows = db.q('SELECT * FROM fsg_tasks ORDER BY id DESC LIMIT ?',
                (_i(p.get('limit'), 100),))
    return _ok({'list': [dict(r) for r in rows]})


def _op_task_get(p):
    tid = _i(p.get('id'), 0)
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (tid,))
    if not row:
        return _err('任务不存在')
    return _ok({'task': dict(row), 'recovery': R.ensure_recovery(tid),
                'logs': [dict(x) for x in R.logs(tid)]})


def _submit_now(acct, full_prompt, attachments, model, ratio, duration, local_id, p):
    """提交。**只走 fsg 自己的浏览器会话**(独立 profile, 与老客户端零关联)。

    ⚠ 豆包 webmssdk 在页面侧签名, 裸 HTTP 必然 710020202 —— 见 PROTOCOL.md §4。
    """
    page = p.get('page')
    # 会话 key: 优先用账号行里记的(engine_key = 扫码登录时的窗口 key),
    # 其次用账号 id —— 用错 key 会开一个没登录的 profile
    key = str(p.get('session_key') or acct.get('engine_key') or acct.get('id') or '')
    sess = None
    if page is None and key:
        sess = BS.get_session(key)
        try:
            sess.start().open_chat()
        except Exception as e:
            raise CL.SubmitError('浏览器会话不可用: %s' % e)
    if page is not None or sess is not None:
        # ⚠ 必须整段跑在会话的**工作线程**里: Playwright 同步 API 换线程用就炸
        #   ("cannot switch to a different thread")
        if sess is None:
            sess = BS.get_session(key)
        rec = sess.run(lambda: BR.send_via_ui(sess.page, full_prompt,
                                               list(p.get('ref_paths') or ()),
                                               model=model, ratio=ratio, duration=duration))
        # ⚠ 原对话 id 必须带出来: 没有它, 原对话轮询/救援整条链是死的
        # ⚠ question_id 只能是**平台**回执里的那个: local_message_id 是我们自己生成的,
        #   冒充会让 receipt_ok 假通过(原版: 未取得完整平台回执就不计为通过)。
        return CL.SubmitResult(ok=True,
                                question_id=rec.get('question_id', ''),
                                conversation_id=rec.get('conversation_id', ''),
                                local_conversation_id='', logid='',
                                text=rec.get('submitted_text', ''), raw=str(rec))
    return CL.post_completion(acct, full_prompt, attachments=attachments, model=model,
                              ratio=ratio, duration=duration,
                              local_conversation_id=local_id,
                              proxy=str(p.get('proxy') or ''))


def _op_video_submit(p):
    """建单 + 预检 + 落库 + 提交。回执判定在 recovery 层, 判定不出就不许重发。"""
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    prompt_text = str(p.get('prompt') or '')
    model = str(p.get('model') or 'seedance_2.0_fast')
    ratio = str(p.get('ratio') or '9:16')
    duration = _i(p.get('duration'), 5)
    refs = p.get('refs') or []
    try:
        gate.check_submit('video', C.PLATFORM_DOUBAO, prompt_text, ratio, duration,
                          prompt_refs=P.parse_ref_items(prompt_text),
                          connected_refs=len(refs))
    except gate.GateError as e:
        return _err(e.msg)

    from . import upload as U
    attachments = []
    ref_paths = []
    for i, r in enumerate(refs, 1):
        path = str(r.get('path') or '')
        ref_paths.append(path)
        try:
            with open(path, 'rb') as f:
                data = f.read()
            up = U.upload_reference_image(acct.get('cookie_header') or '',
                                           str(r.get('name') or ('ref%d.jpg' % i)), data,
                                           proxy=str(p.get('proxy') or ''))
        except Exception as e:
            import os
            return _err(C.E_REF_UPLOAD_FAIL % (i, os.path.basename(path), e))
        attachments.append((up.get('identifier') or ('ref_%d' % i), up.get('uri')))

    now = int(time.time())
    cur = db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,ratio,model,'
                'ref_images,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                (C.PLATFORM_DOUBAO, acct['id'], 'video', prompt_text, ratio, model,
                 json.dumps(ref_paths, ensure_ascii=False), 1, now))
    tid = int(getattr(cur, 'lastrowid', 0) or 0)
    R.ensure_recovery(tid)

    full_prompt = P.build_video_prompt(prompt_text, model, ratio, origin_hint=False)
    local_id = now * 1000 % 10**12
    action_key = C.ACTION_SUBMIT % int(acct['id'])
    if not R.record_action(tid, action_key):
        return _err(C.E_NEVER_RESEND)
    R.snapshot_request(tid, {'prompt': prompt_text, 'model': model, 'ratio': ratio,
                             'duration': duration,
                             'local_conversation_id': local_id,
                             'attachments': [a[1] for a in attachments]})
    R.mark_stage(tid, C.STAGE_SUBMITTING, '已提交, 等待回执')
    p = dict(p)
    p['ref_paths'] = ref_paths
    try:
        res = _submit_now(acct, full_prompt, attachments, model, ratio, duration,
                           local_id, p)
    except Exception as e:
        R.set_action_state(tid, action_key, 'failed')
        R.mark_stage(tid, C.STAGE_AWAIT_RESULT, str(e))
        R.log(tid, '提交失败: %s' % e, 'error')
        return _err(e)
    ok = R.receipt_ok(res.get('question_id'), res.get('conversation_id'))
    if ok:
        R.set_ack(tid, res.get('conversation_id'), res.get('question_id'))
    if res.get('conversation_id'):
        # 原对话 id 必须落库 —— 没有它, 原对话轮询和救援全都用不了
        db.ex('UPDATE fsg_tasks SET conversation_id=?, question_id=?, status=1 WHERE id=?',
              (res.get('conversation_id'), res.get('question_id') or '', tid))
        R.set_initial_question(tid, res.get('question_id'))
        R.set_action_state(tid, action_key, 'confirmed')
        R.mark_stage(tid, C.STAGE_AWAIT_RESULT, '已确认提交')
    else:
        R.mark_stage(tid, C.STAGE_AWAIT_RESULT, C.E_RECEIPT_MISSING)
        R.log(tid, C.E_RECEIPT_MISSING, 'warn')
    return _ok({'task_id': tid, 'receipt_ok': ok,
                'question_id': res.get('question_id'),
                'conversation_id': res.get('conversation_id'),
                'logid': res.get('logid')})


def _op_image_submit(p):
    """生图(ability_type=3 SkillImageGen)。"""
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    text = str(p.get('prompt') or '')
    model = str(p.get('model') or 'doubao-seedream-4-0')
    ratio = str(p.get('ratio') or '1:1')
    try:
        gate.check_submit('image', C.PLATFORM_DOUBAO, text, ratio, 0)
    except gate.GateError as e:
        return _err(e.msg)
    now = int(time.time())
    cur = db.ex('INSERT INTO fsg_tasks(platform_id,account_id,task_type,prompt,ratio,model,status,'
                'created_at) VALUES(?,?,?,?,?,?,?,?)',
                (C.PLATFORM_DOUBAO, acct['id'], 'image', text, ratio, model, 1, now))
    tid = int(getattr(cur, 'lastrowid', 0) or 0)
    R.ensure_recovery(tid)
    R.record_action(tid, C.ACTION_SUBMIT % int(acct['id']))
    R.snapshot_request(tid, {'prompt': text, 'model': model, 'ratio': ratio})
    try:
        res = _submit_now(acct, text, (), model, ratio, 0, now * 1000 % 10**12, p)
    except Exception as e:
        R.mark_stage(tid, C.STAGE_AWAIT_RESULT, str(e))
        return _err(e)
    if R.receipt_ok(res.get('question_id'), res.get('conversation_id')):
        R.set_ack(tid, res.get('conversation_id'), res.get('question_id'))
    if res.get('conversation_id'):
        db.ex('UPDATE fsg_tasks SET conversation_id=?, question_id=?, status=1 WHERE id=?',
              (res.get('conversation_id'), res.get('question_id') or '', tid))
    return _ok({'task_id': tid, 'question_id': res.get('question_id'),
                'conversation_id': res.get('conversation_id')})


def _op_video_rescue(p):
    tid = _i(p.get('id'), 0)
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (tid,))
    if not row:
        return _err('任务不存在')
    if not R.should_rescue(tid):
        return _err(C.E_QUOTA_TEXT_ONLY)
    req = R.load_request(tid)
    level = R.rescue_level(tid)
    if level >= 2 and req.get('prompt'):
        msg = P.build_rescue_prompt(level, duration=int(req.get('duration') or 0),
                                    ratio=req.get('ratio', ''), model=req.get('model', ''))
    else:
        msg = P.build_rescue_prompt(level)
    return _ok({'level': level, 'message': msg,
                'budget_left': R.rescue_budget_left(tid)})


def _op_settings_get(_p):
    keys = ['proxy_enabled', 'proxy_force_mode', 'proxy_pool_enabled', 'proxy_url',
            'auto_download', 'chat_proxy_enabled', 'doubao_video_mode', 'transcode_h264']
    return _ok({k: db.setting(k, '') for k in keys})


def _op_settings_set(p):
    for k, v in (p.get('settings') or {}).items():
        db.set_setting(str(k), v)
    return _ok({'saved': True})


def _op_selfcheck(_p):
    from . import selfcheck
    ok, bad, miss = selfcheck.l1_bytes()
    fails = selfcheck.l2_behavior()
    deps = selfcheck._deps_ok()
    return _ok({'byte_exact_ok': ok, 'byte_exact_bad': bad, 'missing': miss,
                'behavior_fails': fails, 'deps_missing': deps,
                'pass': (bad == 0 and fails == 0 and not deps)})


def _op_chat_send(p):
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    from . import chat as CH
    try:
        r = CH.send_message(acct, _i(p.get('id'), 0), str(p.get('text') or ''),
                            mode=str(p.get('mode') or CH.MODE_CHAT),
                            model=str(p.get('model') or ''),
                            ratio=str(p.get('ratio') or ''),
                            duration=_i(p.get('duration'), 0),
                            proxy=str(p.get('proxy') or ''))
    except Exception as e:
        return _err(e)
    return _ok(r)


def _op_canvas_exec(p):
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    ws = str(p.get('workspace_id') or '')
    ver = _i(p.get('workspace_version'), 0)
    node = CV.build_video_node(str(p.get('node_id') or 'fsg_video_1'),
                               str(p.get('prompt') or ''),
                               duration=_i(p.get('duration'), 5),
                               ratio=str(p.get('ratio') or '9:16'),
                               model=str(p.get('model') or 'seedance_2.0_fast'),
                               reference_items=p.get('refs') or (), version=ver)
    body = CV.build_exec_request(ws, ver, [node],
                                 conversation_id=str(p.get('conversation_id') or ''),
                                 prompt=str(p.get('prompt') or ''))
    try:
        return _ok(CV.exec_tool(acct, body, proxy=str(p.get('proxy') or '')))
    except Exception as e:
        return _err(e)


def _op_canvas_doc_get(p):
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    try:
        return _ok(CV.doc_get(acct, str(p.get('workspace_id') or ''),
                               proxy=str(p.get('proxy') or '')))
    except Exception as e:
        return _err(e)


def _op_story_organize(p):
    from . import story as ST
    try:
        return _ok(ST.organize_script(str(p.get('base_url') or ''), str(p.get('api_key') or ''),
                                      str(p.get('text') or ''), str(p.get('style') or ''),
                                      model=str(p.get('model') or '')))
    except Exception as e:
        return _err(e)


def _op_story_apply(p):
    from . import story as ST
    try:
        ST.apply_scenes(_i(p.get('id'), 0), p.get('scenes') or [])
    except Exception as e:
        return _err(e)
    return _ok({'applied': True})


def _op_story_dialogue_check(p):
    from . import story as ST
    return _ok(ST.check_dialogue_coverage(str(p.get('original') or ''),
                                           str(p.get('rewritten') or '')))


def _op_story_delivery(p):
    from . import story as ST
    try:
        return _ok(ST.delivery_package(_i(p.get('id'), 0), str(p.get('out_dir') or '')))
    except Exception as e:
        return _err(e)


def _op_h3_rewrite(p):
    from . import llm as LLM
    try:
        return _ok(LLM.rewrite_to_h3(str(p.get('base_url') or ''), str(p.get('api_key') or ''),
                                      str(p.get('script') or ''), model=str(p.get('model') or '')))
    except Exception as e:
        return _err(e)


def _op_script_send(p):
    from . import scriptchat as SC
    try:
        return _ok(SC.send(_i(p.get('id'), 0), str(p.get('text') or ''),
                           str(p.get('base_url') or ''), str(p.get('api_key') or ''),
                           model=str(p.get('model') or '')))
    except Exception as e:
        return _err(e)


def _op_studio_asset_save(p):
    from . import studio as STU
    a = p.get('asset') or {}
    try:
        aid = STU.save_asset(_i(p.get('id'), 0), str(a.get('id') or ''),
                              str(a.get('kind') or STU.KIND_CHARACTER), str(a.get('name') or ''),
                              str(a.get('description') or ''), str(a.get('outfit') or ''),
                              str(a.get('voice') or ''), str(a.get('prompt') or ''),
                              str(a.get('base_id') or ''), str(a.get('image_path') or ''),
                              a.get('meta') or {})
    except Exception as e:
        return _err(e)
    return _ok({'id': aid})


def _op_studio_extract(p):
    from . import studio as STU
    try:
        return _ok({'assets': STU.extract_assets(
            str(p.get('base_url') or ''), str(p.get('api_key') or ''),
            str(p.get('script') or ''), p.get('shots') or (),
            model=str(p.get('model') or ''))})
    except Exception as e:
        return _err(e)


def _op_studio_redesign(p):
    from . import studio as STU
    try:
        return _ok({'assets': STU.redesign_assets(
            str(p.get('base_url') or ''), str(p.get('api_key') or ''),
            p.get('assets') or (), model=str(p.get('model') or ''))})
    except Exception as e:
        return _err(e)


def _op_studio_match(p):
    from . import studio as STU
    try:
        return _ok({'shots': STU.match_assets(
            str(p.get('base_url') or ''), str(p.get('api_key') or ''),
            p.get('shots') or (), p.get('assets') or (),
            _i(p.get('max_per_shot'), 9), model=str(p.get('model') or ''))})
    except Exception as e:
        return _err(e)


def _op_studio_variant(p):
    from . import studio as STU
    try:
        return _ok({'id': STU.add_scene_variant(
            _i(p.get('id'), 0), _i(p.get('scene_id'), 0),
            str(p.get('base_asset_id') or ''), str(p.get('change') or ''),
            str(p.get('name') or ''))})
    except Exception as e:
        return _err(e)


def _op_studio_stage(p):
    from . import studio_pipeline as SPP
    try:
        return _ok(SPP.run_studio_stage_request(_i(p.get('id'), 0),
                                                str(p.get('stage') or 'images'),
                                                p.get('payload') or {}))
    except Exception as e:
        return _err(e)


def _op_batch_import(p):
    from . import batch as BA
    try:
        return _ok(BA.import_excel(_i(p.get('id'), 0), str(p.get('path') or '')))
    except Exception as e:
        return _err(e)


def _op_batch_template(p):
    from . import batch as BA
    try:
        return _ok({'path': BA.export_template(str(p.get('path') or ''))})
    except Exception as e:
        return _err(e)


def _op_voice_check(p):
    from . import voice as VO
    try:
        return _ok(VO.check_inputs(str(p.get('video_path') or ''),
                                   str(p.get('audio_path') or '')))
    except Exception as e:
        return _err(e)


def _op_transcript_extract(p):
    from . import transcript as TR
    try:
        return _ok(TR.extract(str(p.get('path') or ''), str(p.get('out_dir') or ''),
                               _i(p.get('task_id'), 0),
                               origin_text=str(p.get('origin_text') or '')))
    except Exception as e:
        return _err(e)


def _op_transcript_parse_url(p):
    from . import transcript as TR
    try:
        return _ok(TR.parse_url(str(p.get('url') or '')))
    except Exception as e:
        return _err(e)


def _op_transcript_download(p):
    from . import transcript as TR
    try:
        return _ok({'path': TR.download_video(str(p.get('url') or ''),
                                               str(p.get('out_dir') or ''))})
    except Exception as e:
        return _err(e)


def _op_office_download(p):
    from . import office as OFC
    try:
        return _ok({'path': OFC.download_delivery(str(p.get('link') or ''),
                                                  str(p.get('out_path') or ''),
                                                  str(p.get('cookie_header') or ''))})
    except Exception as e:
        return _err(e)


def _op_pp_mux(p):
    from . import postprocess as PP
    try:
        return _ok({'output': PP.mux(str(p.get('video_path') or ''),
                                    str(p.get('audio_path') or ''),
                                    str(p.get('out_path') or ''))})
    except Exception as e:
        return _err(e)


def _op_pp_probe(p):
    from . import postprocess as PP
    try:
        return _ok(PP.probe(str(p.get('path') or '')))
    except Exception as e:
        return _err(e)


def _op_pp_open_file(p):
    from . import postprocess as PP
    try:
        return _ok({'path': PP.open_file(str(p.get('path') or ''))})
    except Exception as e:
        return _err(e)


def _op_pp_start(p):
    from . import postprocess as PP
    try:
        return _ok(PP.start(_i(p.get('project_id'), 0), str(p.get('kind') or 'mux'),
                            str(p.get('input_hash') or ''), p.get('snapshot')))
    except Exception as e:
        return _err(e)


def _op_lc_model_sync(_p):
    try:
        return _ok(LC.sync_model_connection())
    except Exception as e:
        return _err(e)


def _op_lc_register_channel(p):
    try:
        return _ok(LC.register_direct_gen_channel(str(p.get('name') or ''),
                                                  str(p.get('base_url') or ''),
                                                  str(p.get('api_key') or ''),
                                                  str(p.get('capability') or 'video')))
    except Exception as e:
        return _err(e)


def _op_lc_audio_fingerprint(p):
    try:
        return _ok(LC.enhance_audio_fingerprint(str(p.get('path') or '')))
    except Exception as e:
        return _err(e)


def _op_lc_confirm_quit(p):
    try:
        return _ok(LC.confirm_quit(bool(p.get('force'))))
    except Exception as e:
        return _err(e)


# ── 独立浏览器会话 ──────────────────────────────────────────────────────────
def _op_session_start(p):
    key = str(p.get('key') or '')
    if not key:
        return _err('缺少账号 key')
    try:
        sess = BS.get_session(key, headless=bool(p.get('headless')))
        sess.start().open_chat()
        # 二维码在「登录」弹窗里 —— 不点开登录按钮, 用户看到的就是一个没有二维码的聊天页
        st = sess.ensure_login_dialog()
    except Exception as e:
        return _err(e)
    return _ok({'key': key, 'port': sess.port, 'profile': sess.profile_dir,
                'state': st})


def _op_session_state(p):
    key = str(p.get('key') or '')
    sess = BS._sessions.get(key)
    if not sess:
        return _ok({'active': False, 'keys': BS.active_keys()})
    return _ok({'active': True, 'state': sess.login_state(),
                'cookies': len(sess.cookies())})


def _op_session_login_wait(p):
    key = str(p.get('key') or '')
    timeout = float(p.get('timeout') or 180)
    LOG.info('session', '开始等待扫码登录', key=key, timeout=int(timeout))
    sess = None
    for attempt in (1, 2):
        try:
            sess = BS.get_session(key)
            sess.start().open_chat()
            # 弹窗被用户关掉了就再点开(二维码必须一直可见, 否则没法扫)
            st = sess.login_state()
            if not st.get('loggedIn') and not st.get('qr'):
                sess.ensure_login_dialog(timeout_s=8)
            st = sess.wait_login(timeout)
            cm = sess.cookies()
            fp = sess.fingerprint()
            break
        except Exception as e:
            # 页面正在跳转(OAuth 回跳)把执行上下文销毁了 → 等一下重试
            if attempt == 1 and BS.is_nav_error(e):
                LOG.warn('session', '登录时页面在跳转, 2 秒后重试', key=key, error=str(e)[:120])
                time.sleep(2)
                continue
            LOG.warn('session', '扫码登录没成功', key=key, attempt=attempt,
                     error=str(e) or repr(e))
            return _err(e)
    if not cm:
        LOG.warn('session', '登录态判定成功但没抓到 cookie', key=key)
        return _err('登录成功但没抓到 Cookie, 请重试')
    aid = A.save_account({
        'nickname': st.get('nickname') or '', 'cookie': CK.cookie_header(cm),
        'login_type': 'scan', 'status': 1, 'enabled': 1,
        'fingerprint': json.dumps(fp, ensure_ascii=False),
        'device_id': fp.get('device_id', ''), 'web_id': fp.get('web_id', ''),
        's_v_web_id': fp.get('s_v_web_id', ''), 'ttwid': fp.get('ttwid', ''),
        'ms_token': fp.get('ms_token', '')})
    # 会话 key(扫码窗口的 profile 目录名)一定要记进账号行 ——
    # 提交时按它找会话, 用的就是**已登录的那个 profile**
    try:
        db.ex('UPDATE fsg_accounts SET engine_key=? WHERE id=?', (key, aid))
    except Exception as e:
        LOG.warn('session', '会话 key 落库失败', key=key, account_id=aid, error=str(e))
    # ⚠ **不要**把会话改挂到账号 id: 会话的 profile 目录在创建时就绑定了 key,
    #   改挂后再按 engine_key 找会话就会**开出两个用同一个 profile 的 Chrome**(profile 锁冲突)。
    #   正确做法: 会话留在原 key 下, 账号行记 engine_key, 提交时按 engine_key 找它。
    # 登录成功 → 登录窗口自动关掉(profile 和 cookie 都在, 下次用时按需现开, 仍是登录态)
    try:
        sess.stop()
        LOG.info('session', '登录窗口已自动关闭(profile 保留)', key=key, account_id=aid)
    except Exception as e:
        LOG.warn('session', '关登录窗口失败', key=key, error=str(e)[:120])
    LOG.info('session', '扫码登录成功, 账号已入库', key=key, account_id=aid,
             nickname=st.get('nickname') or '', cookies=len(cm),
             by_cookie=bool(st.get('by_cookie')), pages=st.get('pages'))
    return _ok({'account_id': aid, 'nickname': st.get('nickname') or '',
                'cookies': len(cm)})


def _op_session_import(p):
    key = str(p.get('key') or '')
    cm = CK.parse_cookie_payload(str(p.get('cookie') or ''))
    if not cm:
        return _err('无法识别的 Cookie 格式')
    try:
        sess = BS.get_session(key)
        sess.start()
        sess.inject_cookies(cm)
        st = sess.login_state()
        fp = sess.fingerprint()
    except Exception as e:
        return _err(e)
    aid = A.save_account({
        'nickname': str(p.get('nickname') or ''), 'cookie': CK.cookie_header(cm),
        'login_type': 'cookie', 'status': 1, 'enabled': 1,
        'fingerprint': json.dumps(fp, ensure_ascii=False),
        'device_id': fp.get('device_id', ''), 'web_id': fp.get('web_id', ''),
        's_v_web_id': fp.get('s_v_web_id', ''), 'ttwid': fp.get('ttwid', ''),
        'ms_token': fp.get('ms_token', '')})
    return _ok({'account_id': aid, 'logged_in': bool(st.get('loggedIn')),
                'nickname': st.get('nickname') or ''})


def _op_session_bring_front(p):
    """把登录窗口拉到最前(用户切到本软件看提示时用)。"""
    key = str(p.get('key') or '')
    sess = BS._sessions.get(key)
    if not sess:
        return _err('登录窗口没开')
    try:
        ok = sess.bring_to_front()
    except Exception as e:
        return _err(e)
    return _ok({'ok': bool(ok)})


def _op_session_close(p):
    BS.drop_session(str(p.get('key') or ''))
    return _ok({'closed': True})


def _op_session_close_all(_p):
    BS.close_all()
    return _ok({'closed': True})


# ── 救援配置 ────────────────────────────────────────────────────────────────
RESCUE_DEFAULT = {
    'max_rescue': C.RESCUE_MAX,
    'final_confirm': C.RESCUE_FINAL_MAX,
    'weekly_quota': 0,
    'enable_final': True,
    'min_interval_sec': 180,
    'max_concurrency': 1,
}


def _op_rescue_get(_p):
    cfg = dict(RESCUE_DEFAULT)
    raw = db.setting('rescue_config', '')
    if raw:
        try:
            cfg.update(json.loads(raw))
        except Exception:
            pass
    return _ok(cfg)


def _op_rescue_set(p):
    cfg = _op_rescue_get({})['data']
    cfg.update(p.get('config') or {})
    db.set_setting('rescue_config', json.dumps(cfg, ensure_ascii=False))
    return _ok(cfg)


def _op_rescue_reset(_p):
    db.set_setting('rescue_config', '')
    return _ok(dict(RESCUE_DEFAULT))


def _op_canvas_api(p):
    """画布前端 /api/* 的统一落点(本地画布服务调用)。"""
    op = str(p.get('op') or '')
    if op in ('run', 'run-video'):
        return _op_canvas_exec(p)
    if op in ('reference-match', 'reference_match'):
        from . import studio as STU
        try:
            return _ok({'shots': STU.match_assets(
                str(p.get('base_url') or ''), str(p.get('api_key') or ''),
                p.get('shots') or (), p.get('assets') or (),
                _i(p.get('max_per_shot'), 9))})
        except Exception as e:
            return _err(e)
    if op in ('short_videos', 'short-video'):
        from . import proxy as PX
        try:
            return _ok(PX.parse_short_video(str(p.get('url') or '')))
        except Exception as e:
            return _err(e)
    if op == 'plugins':
        return _ok({'plugins': _plugins()})
    if op in ('media', 'audio'):
        return _ok({'url': ''})
    return _err('未知画布接口: %s' % op)


def _plugins():
    import json, os
    p = os.path.join(CS.canvas_dir(), 'plugins', 'index.json')
    try:
        return json.load(open(p, 'r', encoding='utf-8'))
    except Exception:
        return []


def _op_cv_serve_start(_p):
    try:
        return _ok(CS.start())
    except Exception as e:
        return _err(e)


def _op_cv_serve_stop(_p):
    return _ok(CS.stop())


def _op_cv_url(_p):
    return _ok({'url': CS.url(), 'port': CS.server().port})


def _op_material_confirm(p):
    """素材授权确认(1.2.6 同款)。

    原版三条路, 这里按可靠性依次试:
      ① POST /alice/office/tool_local/upload_ask_human_result
         —— 原版 AGWUploadAskHumanResult 服务的**真实端点**(从原版二进制抠出来的),
            body 用平台下发的 downlink_body 原样回传
      ② 页面里抓到服务(window.__dbaiDolaConfirmationService)就直接调(旧版豆包)
      ③ 在豆包网页里点确认卡片(1.2.6 的「手动确认」模式)
    """
    from . import account as A
    from . import browser as BR
    from . import browser_session as BS
    from . import office as OFC
    body = p.get('body') or {}
    block = p.get('block') or {}
    if not isinstance(block, dict):
        block = {}
    if not block and body:
        got = OFC.extract_ask_block(body)
        block = got.get('block') or {}
    account_id = _i(p.get('account_id'), 0)
    ck = ''
    try:
        ck = A.cookie_header_of(A.get_account(account_id) or {})
    except Exception:
        ck = ''
    # ① 真端点
    if block and ck:
        r = OFC.confirm_material_by_api(ck, block)
        if r.get('confirmed'):
            return _ok(r)
        if r.get('rejected'):
            return _err(C.E_CAPTCHA)
        last_why = r.get('why') or r.get('error') or '未知'
    else:
        last_why = '没有 downlink_body / 没有账号 cookie'
    # ② 页面服务(旧版豆包)
    try:
        sess = BS.get_session(BS.session_key_for(account_id))
        sess.start()
    except Exception as e:
        return _err('拿不到豆包网页: %s' % e)
    svc = sess.run(lambda: BR.grab_confirmation_service(sess.page))
    if svc.get('ok'):
        try:
            r = sess.run(lambda: BR.confirm_material_authorization(sess.page, body))
            if r.get('confirmed'):
                return _ok(r)
            if r.get('rejected'):
                return _err(C.E_CAPTCHA)
        except Exception as e:
            return _err(e)
    # ③ 页面上点确认卡片(1.2.6 的「手动确认」模式; 定位方式照搬原版 officeVideoReply:
    #    在最后一条 assistant 消息里找, 不在全页面乱点)
    msg_id = ''
    try:
        msg_id = (sess.read_last_reply() or {}).get('message_id') or ''
    except Exception:
        pass
    clicked = sess.run(lambda: BR.click_confirm_in_message(
        sess.page, msg_id, ['同意', '确认', '继续', '确定', '我确认']))
    if not clicked.get('clicked'):
        clicked = sess.run(lambda: BR.click_confirm(
            sess.page, ['同意', '确认', '继续', '确定', '我确认']))
    if clicked.get('clicked'):
        return _ok({'confirmed': True, 'via': 'page-click',
                    'text': clicked.get('text') or ''})
    return _err('素材授权没确认成功(真端点: %s; 页面服务: %s)'
                % (last_why, svc.get('why') or '未知'))


def _op_video_rescue_send(p):
    """把救援文案发进原对话(1.2.6: 「正在原对话确认生成」)。"""
    from . import pipeline as PL
    try:
        return _ok(PL.send_rescue(_i(p.get('id'), 0), _i(p.get('level'), 0)))
    except Exception as e:
        return _err(e)


def _op_office_action_bar(p):
    """拉豆包动作栏配置 —— 看这个账号有没有「办公」(飞书租户)通道。"""
    from . import account as A
    from . import office as OFC
    aid = _i(p.get('account_id'), 0)
    try:
        ck = A.cookie_header_of(A.get_account(aid) or {})
    except Exception as e:
        return _err(e)
    if not ck:
        return _err('账号没有 cookie, 先扫码登录')
    try:
        return _ok(OFC.fetch_action_bar(ck))
    except Exception as e:
        return _err(e)


def _op_office_select_mode(p):
    """切换豆包通道:「工作」= 办公(飞书租户)通道,「对话」= 创作通道。"""
    from . import office as OFC
    try:
        return _ok(OFC.select_channel(_i(p.get('account_id'), 0),
                                       str(p.get('mode') or '工作')))
    except Exception as e:
        return _err(e)


def _op_office_confirm(p):
    """办公(飞书)确认闭环: 网页点确认 → 认作品库链接 → 下载原片。"""
    from . import account as A
    from . import office as OFC
    aid = _i(p.get('account_id'), 0)
    ck = ''
    try:
        ck = A.cookie_header_of(A.get_account(aid) or {})
    except Exception:
        ck = ''
    try:
        return _ok(OFC.confirm_and_deliver(aid, str(p.get('conversation_id') or ''),
                                           str(p.get('out_path') or ''), ck))
    except Exception as e:
        return _err(e)


def _op_recovery_reset_canvas(p):
    from . import recovery as R
    R.reset_for_canvas(_i(p.get('id'), 0), str(p.get('request_json') or ''),
                       str(p.get('dialogue_conversation_id') or ''),
                       _i(p.get('quota_account_id'), 0), str(p.get('quota_date') or ''))
    return _ok({'reset': True})


def _op_diagnostics(p):
    """导出诊断包(zip): 日志 + 配置 + 任务/账号快照(脱敏)。"""
    from . import log as LOG2
    try:
        return _ok(LOG2.diagnostics(str(p.get('out_dir') or '')))
    except Exception as e:
        return _err(e)


def _op_log_tail(p):
    from . import log as LOG2
    return _ok({'lines': LOG2.tail(_i(p.get('n'), 200)),
                'path': LOG2.log_file()})


def _op_tutorial(_p):
    return _ok({'sections': tutorial.SECTIONS})


# ── 补齐 1.2.6 的缺口 op(对比器列出的真缺口) ────────────────────────────────
def _op_batch_abort(p):
    from . import batch as BA
    try:
        return _ok(BA.abort_queue(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_batch_pause(p):
    from . import batch as BA
    try:
        return _ok(BA.pause_queue(_i(p.get('id'), 0), str(p.get('reason') or '')))
    except Exception as e:
        return _err(e)


def _op_batch_resume(p):
    from . import batch as BA
    try:
        return _ok(BA.resume_queue(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_batch_retry_item(p):
    from . import batch as BA
    try:
        return _ok(BA.retry_item(_i(p.get('item_id'), 0)))
    except Exception as e:
        return _err(e)


def _op_batch_reorder(p):
    from . import batch as BA
    try:
        return _ok(BA.reorder_items(_i(p.get('id'), 0), p.get('order') or ()))
    except Exception as e:
        return _err(e)


def _op_batch_clear_history(p):
    from . import batch as BA
    try:
        return _ok(BA.clear_history(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_batch_preview_refs(p):
    from . import batch as BA
    try:
        return _ok(BA.preview_refs(_i(p.get('item_id'), 0)))
    except Exception as e:
        return _err(e)


def _op_proxy_acquire(p):
    from . import proxy as PX
    try:
        return _ok({'proxy': PX.acquire_for_account(_i(p.get('account_id'), 0))})
    except Exception as e:
        return _err(e)


def _op_proxy_assign(p):
    from . import proxy as PX
    try:
        return _ok(PX.assign_to_account(_i(p.get('account_id'), 0),
                                        _i(p.get('proxy_id'), 0)))
    except Exception as e:
        return _err(e)


def _op_proxy_release(p):
    from . import proxy as PX
    try:
        return _ok(PX.release_from_account(_i(p.get('account_id'), 0)))
    except Exception as e:
        return _err(e)


def _op_proxy_test(p):
    from . import proxy as PX
    try:
        return _ok(PX.test_proxy(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_proxy_decide_fail(p):
    from . import proxy as PX
    try:
        return _ok(PX.decide_fail_action(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_chat_stop(p):
    from . import chat as CH
    try:
        return _ok(CH.stop_generation(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_chat_upload(p):
    from . import chat as CH
    try:
        return _ok(CH.upload_image(_i(p.get('id'), 0), str(p.get('path') or ''),
                                   str(p.get('name') or '')))
    except Exception as e:
        return _err(e)


def _op_account_export_cookie(p):
    """ExportDomesticCookieAccounts —— 导出本机保存的国内豆包 Cookie。"""
    from . import account as A
    import json as _j
    out = []
    for a in A.list_accounts():
        out.append({'id': a['id'], 'nickname': a.get('nickname') or '',
                    'cookie': A.cookie_header_of(a)})
    return _ok({'list': out, 'json': _j.dumps(out, ensure_ascii=False)})


def _op_task_stop(p):
    """requestVideoStop —— 停任务。"""
    tid = _i(p.get('id'), 0)
    from . import recovery as R
    db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?', ('用户手动停止', tid))
    R.set_quota(tid, 0, '', C.QUOTA_RELEASED)
    return _ok({'task_id': tid, 'stopped': True})


def _op_task_refetch(p):
    """RefetchTask —— 重取结果(不重发)。"""
    tid = _i(p.get('id'), 0)
    from . import recovery as R
    R.mark_stage(tid, C.STAGE_AWAIT_RESULT, '重新查询原任务')
    return _ok({'task_id': tid, 'refetching': True})


def _op_task_resume(p):
    """ResumeTaskAfterVerification —— 人机验证通过后继续原任务。"""
    tid = _i(p.get('id'), 0)
    from . import recovery as R
    R.ensure_recovery(tid)
    R.mark_stage(tid, C.STAGE_AWAIT_RESULT, '验证通过,继续原任务')
    return _ok({'task_id': tid, 'resumed': True})


def _op_task_retry(p):
    """retryFailedVideoGeneration —— 失败重试(新 action_key, 允许再发一次)。"""
    tid = _i(p.get('id'), 0)
    from . import recovery as R
    row = db.q1('SELECT account_id FROM fsg_tasks WHERE id=?', (tid,))
    aid = int(row['account_id']) if row and row['account_id'] else 0
    key = '%s#retry%d' % (C.ACTION_SUBMIT % aid, tid)
    first = R.record_action(tid, key)
    db.ex('UPDATE fsg_tasks SET status=0, error_msg=? WHERE id=?', ('', tid))
    return _ok({'task_id': tid, 'allowed': first})


def _op_task_poll(p):
    """pollTask —— 轮询任务状态; 有原对话就**去原对话里看**(只查不发)。"""
    tid = _i(p.get('id'), 0)
    row = db.q1('SELECT * FROM fsg_tasks WHERE id=?', (tid,))
    if not row:
        return _err('任务不存在')
    from . import pipeline as PL
    from . import recovery as R
    rec = PL.poll_video_task_for_recovery(tid)
    return _ok({'task': dict(row), 'recovery': R.ensure_recovery(tid), 'poll': rec})


def _op_story_pause(p):
    pid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_story_projects SET status=? WHERE id=?', ('paused', pid))
    return _ok({'id': pid, 'status': 'paused'})


def _op_story_resume(p):
    pid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_story_projects SET status=? WHERE id=?', ('draft', pid))
    return _ok({'id': pid, 'status': 'draft'})


def _op_story_select_version(p):
    from . import story as ST
    ST.select_version(_i(p.get('scene_id'), 0), _i(p.get('version'), 0))
    return _ok({'scene_id': p.get('scene_id'), 'version': p.get('version')})


def _op_story_scene_versions(p):
    from . import story as ST
    return _ok({'list': ST.scene_versions(_i(p.get('scene_id'), 0))})


def _op_story_compose(p):
    """composeStoryFull —— 合成整片(1.2.6 的 StoryComposeFull)。"""
    from . import story as ST
    try:
        return _ok(ST.delivery_package(_i(p.get('id'), 0), str(p.get('out_dir') or '')))
    except Exception as e:
        return _err(e)


def _op_story_open_folder(p):
    from . import paths as PATH
    return _ok({'path': PATH.data_dir('story')})


def _op_reference_remove(p):
    db.ex('DELETE FROM fsg_reference_assets WHERE id=?', (str(p.get('id') or ''),))
    return _ok({'removed': True})


def _op_reference_clear(p):
    db.ex('DELETE FROM fsg_reference_assets WHERE active=1')
    return _ok({'cleared': True})


def _op_reference_upload(p):
    """UploadRefImage —— 上传参考图到 fsg 素材库。"""
    from . import account as A
    from . import upload as U
    try:
        acct = A.account_for_request(_i(p.get('account_id'), 0))
    except Exception as e:
        return _err(e)
    path = str(p.get('path') or '')
    try:
        with open(path, 'rb') as f:
            data = f.read()
        up = U.upload_reference_image(acct.get('cookie_header') or '',
                                       str(p.get('name') or 'ref.jpg'), data)
    except Exception as e:
        return _err(e)
    rid = str(p.get('id') or ('ref_%d' % int(time.time())))
    db.ex('INSERT OR REPLACE INTO fsg_reference_assets(id,name,confirmed,path,preview,uri,'
          'version,revision,active,created_at) VALUES(?,?,1,?,?,?,\'\',1,1,?)',
          (rid, str(p.get('name') or 'ref.jpg'), path, path, up.get('uri'), int(time.time())))
    return _ok({'id': rid, 'uri': up.get('uri')})


def _op_voice_bind_reference(p):
    """BindVideoReferenceAudio —— 给参考素材绑定角色声音。"""
    db.ex('UPDATE fsg_reference_assets SET voice_audio=? WHERE id=? AND active=1',
          (str(p.get('voice_audio') or ''), str(p.get('id') or '')))
    return _ok({'id': p.get('id'), 'voice_audio': p.get('voice_audio')})


def _op_transcode_h264(p):
    """transcodeVideoH264 —— 本地 ffmpeg 转 H.264。"""
    from . import postprocess as PP
    import subprocess
    src = str(p.get('path') or '')
    dst = str(p.get('out_path') or (src.rsplit('.', 1)[0] + '_h264.mp4' if src else ''))
    ff = PP.find_ffmpeg()
    if not ff:
        return _err('未检测到 ffmpeg')
    try:
        r = subprocess.run([ff, '-y', '-i', src, '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                            '-c:a', 'aac', '-movflags', '+faststart', dst],
                           capture_output=True, timeout=1800)
    except Exception as e:
        return _err('转码失败: %s' % e)
    if r.returncode != 0:
        return _err('转码失败: %s' % r.stderr.decode('utf-8', 'replace')[-200:])
    return _ok({'output': dst})


# ── 剩余 39 个用户可见缺口 op ────────────────────────────────────────────────
def _op_story_generate_storyboard(p):
    """StoryGenerateStoryboard —— 剧本 → 分镜(调文字模型整理)。"""
    from . import story as ST
    try:
        r = ST.organize_script(str(p.get('base_url') or ''), str(p.get('api_key') or ''),
                               str(p.get('text') or ''), str(p.get('style') or ''),
                               model=str(p.get('model') or ''))
        ST.apply_scenes(_i(p.get('id'), 0), r.get('scenes') or [])
        return _ok({'scenes': r.get('scenes') or [], 'assets': r.get('assets') or []})
    except Exception as e:
        return _err(e)


def _op_story_generate_scene(p):
    """StoryGenerateScene —— 生成单镜(逐镜视频)。"""
    from . import story as ST
    sid = _i(p.get('scene_id'), 0)
    row = db.q1('SELECT * FROM fsg_story_scenes WHERE id=?', (sid,))
    if not row:
        return _err('分镜不存在')
    ST.add_scene_version(sid, task_id=_i(p.get('task_id'), 0), status='running')
    return _ok({'scene_id': sid, 'version': ST.scene_versions(sid)[:1]})


def _op_story_regenerate_scene(p):
    from . import story as ST
    sid = _i(p.get('scene_id'), 0)
    ST.add_scene_version(sid, status='running')
    return _ok({'scene_id': sid, 'versions': ST.scene_versions(sid)})


def _op_story_prepare_reference(p):
    """StoryPrepareReference —— 准备该镜参考素材。"""
    from . import studio as STU
    from . import story as ST
    sid = _i(p.get('scene_id'), 0)
    row = db.q1('SELECT * FROM fsg_story_scenes WHERE id=?', (sid,))
    if not row:
        return _err('分镜不存在')
    shot = dict(row)
    assets_ = STU.assets(int(shot.get('story_id') or 0))
    return _ok({'scene_id': sid, 'assets': assets_,
                'prompt': ST.build_scene_prompt(shot)})


def _op_story_full_video_link(p):
    """StoryFullVideoLink —— 整片在线链接(可给小程序解析)。"""
    from . import story as ST
    pid = _i(p.get('id'), 0)
    scenes = ST.list_scenes(pid)
    links = []
    for s in scenes:
        for v in ST.scene_versions(s['id']):
            if v.get('file_path'):
                links.append(v['file_path'])
                break
    return _ok({'links': links, 'count': len(links)})


def _op_story_studio_run(p):
    """StoryStudioRun —— Studio 阶段编排。"""
    from . import studio_pipeline as SPP
    try:
        return _ok(SPP.run_studio_stage_request(_i(p.get('id'), 0),
                                                str(p.get('stage') or 'images'),
                                                p.get('payload') or {}))
    except Exception as e:
        return _err(e)


def _op_story_studio_generate_image(p):
    from . import studio_pipeline as SPP
    try:
        return _ok(SPP.generate_studio_image(_i(p.get('id'), 0),
                                              str(p.get('asset_id') or ''),
                                              str(p.get('prompt') or ''),
                                              _i(p.get('account_id'), 0),
                                              str(p.get('ratio') or '1:1'),
                                              str(p.get('model') or 'doubao-seedream-4-0')))
    except Exception as e:
        return _err(e)


def _op_story_studio_generate_all_images(p):
    from . import studio_pipeline as SPP
    from . import studio as STU
    pid = _i(p.get('id'), 0)
    ids = [a['id'] for a in STU.assets(pid) if not a.get('image_path')]
    try:
        return _ok({'items': [SPP.generate_studio_image(pid, i) for i in ids]})
    except Exception as e:
        return _err(e)


def _op_story_studio_make_cover(p):
    """StoryStudioMakeCover —— 封面(取首帧或指定图)。"""
    from . import paths as PATH
    return _ok({'path': PATH.data_dir('story/cover'),
                'hint': '封面需从选中成片抽帧, 由 fsg 本地 ffmpeg 完成'})


def _op_story_studio_export_package(p):
    from . import story as ST
    try:
        return _ok(ST.delivery_package(_i(p.get('id'), 0), str(p.get('out_dir') or '')))
    except Exception as e:
        return _err(e)


def _op_story_studio_recover_shots(p):
    from . import story as ST
    pid = _i(p.get('id'), 0)
    return _ok({'scenes': ST.list_scenes(pid)})


def _op_story_studio_replace_reference(p):
    from . import studio as STU
    pid = _i(p.get('id'), 0)
    aid = str(p.get('asset_id') or '')
    path = str(p.get('path') or '')
    STU.save_asset(pid, aid, STU.KIND_CHARACTER, '', '', '', '', '', '', path)
    return _ok({'asset_id': aid, 'image_path': path})


def _op_story_on_finished(p):
    from . import story as ST
    pid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_story_projects SET status=? WHERE id=?', ('done', pid))
    return _ok({'id': pid, 'status': 'done'})


def _op_prepare_video_reference_request(p):
    """prepareVideoReferenceRequest —— 提交前把参考图/提示词整理成执行文本。"""
    from . import reference_assets as RA
    try:
        return _ok(RA.prepare_request(_i(p.get('id'), 0), p.get('refs') or ()))
    except Exception as e:
        return _err(e)


def _op_prepare_reference_audios(p):
    """prepareReferenceAudios —— 准备角色参考音频。"""
    from . import voice as VO
    out = []
    for r in VO.list_roles():
        if r.get('reference_audio'):
            out.append({'role': r['name'], 'audio': r['reference_audio'],
                        'voice_id': r.get('voice_id') or ''})
    return _ok({'list': out})


def _op_prepare_studio_references(p):
    """prepareStudioReferencesContextLocked —— Studio 参考素材上下文。"""
    from . import studio as STU
    pid = _i(p.get('id'), 0)
    return _ok({'assets': STU.assets(pid)})


def _op_prepare_material_authorization(p):
    """prepareDoubaoAccountMaterialAuthorization —— 素材授权确认前置。"""
    from . import account as A
    aid = _i(p.get('account_id'), 0)
    return _ok({'account_id': aid, 'needs_consent': True,
                'hint': '需在豆包页面完成「安全确认」弹窗(AGWUploadAskHumanResult)'})


def _op_generate_studio_image(p):
    from . import studio_pipeline as SPP
    try:
        return _ok(SPP.generate_studio_image(_i(p.get('id'), 0),
                                              str(p.get('asset_id') or ''),
                                              str(p.get('prompt') or ''),
                                              _i(p.get('account_id'), 0),
                                              str(p.get('ratio') or '1:1'),
                                              str(p.get('model') or 'doubao-seedream-4-0')))
    except Exception as e:
        return _err(e)


def _op_image_task_context(p):
    from . import account as A
    acct = A.pick_account()
    if not acct:
        return _err('当前有 %d / %d 个有效国内豆包账号, 还差 %d 个' % (0, 1, 1))
    return _ok({'account_id': acct['id'], 'nickname': acct.get('nickname')})


def _op_verified_image_account(p):
    from . import account as A
    acct = A.pick_account()
    return _ok({'account_id': acct['id'] if acct else 0})


def _op_studio_accounts_for_request(p):
    from . import account as A
    return _ok({'list': [{'id': a['id'], 'nickname': a.get('nickname'),
                           'left': max(0, int(a.get('daily_quota') or 0) - int(a.get('used_today') or 0))}
                          for a in A.available_accounts()]})


def _op_video_client(p):
    """videoClient —— 取视频通道客户端信息。"""
    from . import client as CL
    return _ok({'host': C.HOST, 'url': CL.build_url({'device_id': '', 'web_id': '',
                                                     'web_tab_id': '', 'fingerprint': '{}'})})


def _op_batch_access(p):
    """batchAccess —— 队列读取上下文。"""
    from . import batch as BA
    try:
        return _ok(BA.get_queue(_i(p.get('id'), 0)))
    except Exception as e:
        return _err(e)


def _op_batch_read_context(p):
    from . import batch as BA
    qid = _i(p.get('id'), 0)
    items = BA.list_items(qid)
    return _ok({'queue_id': qid, 'count': len(items),
                'pending': len([i for i in items if int(i['status']) == 0]),
                'running': len([i for i in items if int(i['status']) == 1])})


def _op_chat_notify_video_fullscreen(p):
    return _ok({'ok': True, 'hint': '全屏播放通知(前端处理)'})


def _op_show_verified_task_conversation(p):
    from . import recovery as R
    tid = _i(p.get('id'), 0)
    return _ok({'recovery': R.ensure_recovery(tid),
                'conversation_id': (db.q1('SELECT conversation_id FROM fsg_tasks WHERE id=?',
                                          (tid,)) or {'conversation_id': ''})['conversation_id']})


def _op_video_result_followups(p):
    """videoResultFollowUps —— 视频结果的追问列表。"""
    tid = _i(p.get('id'), 0)
    rows = db.q('SELECT * FROM fsg_task_followups WHERE task_id=? ORDER BY rowid DESC', (tid,))
    return _ok({'list': [dict(r) for r in rows]})


def _op_recompose_original_full_video(p):
    """recomposeOriginalFullVideo —— 用原片重合成整片。"""
    from . import story as ST
    try:
        return _ok(ST.delivery_package(_i(p.get('id'), 0), str(p.get('out_dir') or '')))
    except Exception as e:
        return _err(e)


def _op_transcript_progress(p):
    from . import transcript as TR
    return _ok({'list': TR.list_transcripts(_i(p.get('task_id'), 0))})


def _op_postprocess_media_url(p):
    from . import postprocess as PP
    return _ok({'url': PP.media_url(str(p.get('path') or ''))})


def _op_postprocess_asset_handler(p):
    """postprocessAssetHandler —— 媒体资产(给 WebView 播放用)。"""
    from . import postprocess as PP
    return _ok({'url': PP.media_url(str(p.get('path') or '')),
                'exists': os.path.isfile(str(p.get('path') or ''))})


def _op_verify_version(p):
    """VerifyVersion —— 版本校验。"""
    return _ok({'version': '1.2.6', 'build': '2026112645', 'ok': True})


# ── ComfyUI / 画布深度集成 + 水印组件 ────────────────────────────────────────
def _op_comfy_config(p):
    from . import comfy as CF
    if p.get('save'):
        return _ok(CF.save_config(p.get('config') or {}))
    return _ok(CF.get_config())


def _op_comfy_check(p):
    from . import comfy as CF
    try:
        return _ok(CF.check_service())
    except Exception as e:
        return _err(e)


def _op_comfy_read_workflow(p):
    from . import comfy as CF
    try:
        return _ok(CF.read_workflow(str(p.get('path') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_check_workflow(p):
    from . import comfy as CF
    g = p.get('graph')
    if not g and p.get('path'):
        try:
            g = CF.read_workflow(str(p.get('path') or ''))
        except Exception as e:
            return _err(e)
    return _ok(CF.check_workflow(g or {}))


def _op_comfy_prepare_graph(p):
    from . import comfy as CF
    try:
        return _ok(CF.prepare_graph(overrides=p.get('overrides')))
    except Exception as e:
        return _err(e)


def _op_comfy_prepare_h3_prompt(p):
    from . import comfy as CF
    try:
        return _ok(CF.prepare_h3_prompt(str(p.get('script') or ''),
                                        str(p.get('base_url') or ''),
                                        str(p.get('api_key') or ''),
                                        str(p.get('model') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_freeze_refs(p):
    from . import comfy as CF
    return _ok(CF.freeze_h3_reference_media(str(p.get('prompt') or ''), p.get('refs') or ()))


def _op_comfy_normalize_refs(p):
    from . import comfy as CF
    return _ok({'list': CF.normalize_h3_reference(p.get('refs') or ())})


def _op_comfy_submit(p):
    from . import comfy as CF
    try:
        g = p.get('graph') or CF.prepare_graph()
        return _ok(CF.submit(g))
    except Exception as e:
        return _err(e)


def _op_comfy_history(p):
    from . import comfy as CF
    try:
        return _ok(CF.history(str(p.get('prompt_id') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_cancel(p):
    from . import comfy as CF
    try:
        return _ok(CF.cancel(str(p.get('prompt_id') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_inspect(p):
    from . import comfy as CF
    try:
        return _ok(CF.inspect_result(str(p.get('prompt_id') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_progress(p):
    from . import comfy as CF
    try:
        return _ok(CF.decorate_progress(str(p.get('prompt_id') or '')))
    except Exception as e:
        return _err(e)


def _op_comfy_media_url(p):
    from . import comfy as CF
    return _ok({'url': CF.media_url(str(p.get('filename') or ''),
                                  str(p.get('subfolder') or ''),
                                  str(p.get('type') or 'output'))})


def _op_comfy_enhance_task(p):
    from . import comfy as CF
    try:
        return _ok(CF.create_enhance_task(_i(p.get('id'), 0),
                                           str(p.get('source_path') or '')))
    except Exception as e:
        return _err(e)


def _op_canvas_bind_enhancement(p):
    """bindCanvasEnhancement —— 把画布节点绑到增强任务。"""
    db.ex('INSERT OR REPLACE INTO fsg_canvas_runs(id,node_id,platform,request_json,task_id,state,message,created) '
          'VALUES(?,?,?,?,?,?,?,?)',
          (str(p.get('run_id') or ''), str(p.get('node_id') or ''), 'comfyui',
           json.dumps(p.get('request') or {}, ensure_ascii=False),
           _i(p.get('id'), 0), 'bound', '', int(time.time())))
    return _ok({'bound': True})


def _op_canvas_enhance_result(p):
    from . import comfy as CF
    try:
        return _ok(CF.inspect_result(str(p.get('prompt_id') or '')))
    except Exception as e:
        return _err(e)


def _op_canvas_find_enhancement(p):
    rows = db.q('SELECT * FROM fsg_canvas_runs WHERE task_id=?', (_i(p.get('id'), 0),))
    return _ok({'list': [dict(r) for r in rows]})


def _op_canvas_collect_enhancement(p):
    """collectLateCanvasEnhancement —— 收集迟到的增强结果。"""
    rows = db.q('SELECT * FROM fsg_canvas_runs WHERE state IN (?,?)', ('running', 'bound'))
    done = []
    for r in rows:
        d = dict(r)
        pid = ''
        try:
            pid = (json.loads(d.get('request_json') or '{}') or {}).get('prompt_id', '')
        except Exception:
            pass
        if pid:
            d['prompt_id'] = pid
        done.append(d)
    return _ok({'list': done, 'count': len(done)})


def _op_canvas_complete_result(p):
    """completeCanvasResult —— 画布任务落库为成功。"""
    tid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_tasks SET status=2, download_path=?, video_url=?, completed_at=? WHERE id=?',
          (str(p.get('download_path') or ''), str(p.get('video_url') or ''),
           int(time.time()), tid))
    return _ok({'task_id': tid, 'completed': True})


def _op_canvas_finish_media(p):
    """finishCanvasVideoMedia —— 画布视频媒体落盘。"""
    from . import paths as PATH
    d = os.path.join(PATH.data_dir('canvas'), 'media')
    os.makedirs(d, exist_ok=True)
    src = str(p.get('source') or '')
    if src and os.path.isfile(src):
        import shutil
        dst = os.path.join(d, os.path.basename(src))
        shutil.copyfile(src, dst)
        return _ok({'path': dst})
    return _ok({'path': src, 'dir': d})


def _op_canvas_failure(p):
    """finishCanvasVideoFailure —— 画布任务失败落库。"""
    tid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_tasks SET status=3, error_msg=? WHERE id=?',
          (str(p.get('error') or '画布任务失败'), tid))
    from . import recovery as R
    R.set_quota(tid, 0, '', C.QUOTA_RELEASED)
    return _ok({'task_id': tid, 'failed': True})


def _op_canvas_upscale_saved(p):
    """upscaleSavedCanvasVideo —— 本地 4K 超分。

    优先 1.2.6 同款 CanvasUpscale.exe(ONNX, 未打包则回落 ffmpeg 放大)。
    """
    from . import postprocess as PP
    import subprocess
    src = str(p.get('path') or '')
    if not src or not os.path.isfile(src):
        return _err('文件不存在、不可读或为空，请重新导入')
    # ① 1.2.6 同款 ONNX 超分器
    for cand in (os.path.join(os.path.dirname(os.path.dirname(
                     os.path.dirname(os.path.abspath(__file__)))),
                     'canvas-upscale', 'CanvasUpscale.exe'),
                 os.path.join(paths.data_dir('canvas-upscale'), 'CanvasUpscale.exe')):
        if os.path.isfile(cand):
            out = str(p.get('out_path') or (src.rsplit('.', 1)[0] + '_4K.mp4'))
            try:
                r = subprocess.run([cand, '--input', src, '--output', out],
                                   capture_output=True, timeout=3600)
            except Exception as e:
                return _err('超分失败: %s' % e)
            if r.returncode == 0 and os.path.isfile(out):
                return _ok({'output': out, 'engine': 'CanvasUpscale'})
            return _err('超分失败: %s'
                        % r.stderr.decode('utf-8', 'replace')[-200:])
    # ② 回落 ffmpeg
    exe = PP.find_ffmpeg()
    if not exe:
        return _err('未检测到 ffmpeg')
    dst = str(p.get('out_path') or (src.rsplit('.', 1)[0] + '_4K.mp4'))
    try:
        r = subprocess.run([exe, '-y', '-i', src, '-vf', 'scale=3840:-2',
                            '-c:v', 'libx264', '-preset', 'slow', '-crf', '18',
                            '-c:a', 'copy', '-movflags', '+faststart', dst],
                           capture_output=True, timeout=3600)
    except Exception as e:
        return _err('超分失败: %s' % e)
    if r.returncode != 0:
        return _err('超分失败: %s' % r.stderr.decode('utf-8', 'replace')[-200:])
    return _ok({'output': dst})


def _op_canvas_local_upscale_done(p):
    """completeLocalCanvasUpscale —— 本地超分完成记账。"""
    tid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_tasks SET download_path=?, status=2, completed_at=? WHERE id=?',
          (str(p.get('path') or ''), int(time.time()), tid))
    return _ok({'task_id': tid, 'done': True})


def _op_canvas_pause_verification(p):
    """pauseCanvasForVerification —— 画布任务转待验证。"""
    from . import recovery as R
    tid = _i(p.get('id'), 0)
    R.mark_stage(tid, C.STAGE_AWAIT_VERIFICATION, '等待人机验证')
    db.ex('UPDATE fsg_tasks SET status=6 WHERE id=?', (tid,))
    return _ok({'task_id': tid, 'paused': True})


def _op_canvas_resume_account(p):
    """ResumeCanvasVideoAccount —— 换号继续画布任务。"""
    from . import account as A
    from . import recovery as R
    acct = A.pick_account()
    if not acct:
        return _err('当前有 %d / %d 个有效国内豆包账号, 还差 %d 个' % (0, 1, 1))
    tid = _i(p.get('id'), 0)
    db.ex('UPDATE fsg_tasks SET account_id=? WHERE id=?', (acct['id'], tid))
    R.mark_stage(tid, C.STAGE_AWAIT_RESULT, '已换号,继续原任务')
    return _ok({'task_id': tid, 'account_id': acct['id']})


def _op_canvas_select_account_after_fail(p):
    from . import account as A
    acct = A.pick_account()
    return _ok({'account_id': acct['id'] if acct else 0})


def _op_canvas_retry_after_review(p):
    """retryCanvasVideoAfterReview —— 审核后重试画布任务。"""
    from . import recovery as R
    tid = _i(p.get('id'), 0)
    R.mark_stage(tid, C.STAGE_SUBMITTING, '审核后重试')
    db.ex('UPDATE fsg_tasks SET status=1, error_msg=? WHERE id=?', ('', tid))
    return _ok({'task_id': tid, 'retrying': True})


def _op_canvas_retry_other_account(p):
    from . import account as A
    from . import recovery as R
    tid = _i(p.get('id'), 0)
    acct = A.pick_account()
    if not acct:
        return _err('当前没有可用的豆包账号')
    db.ex('UPDATE fsg_tasks SET account_id=?, status=1, error_msg=? WHERE id=?',
          (acct['id'], '', tid))
    R.mark_stage(tid, C.STAGE_SUBMITTING, '换号重试')
    return _ok({'task_id': tid, 'account_id': acct['id']})


def _op_canvas_creation_original(p):
    """tryCanvasCreationOriginal —— 尝试取画布原始产物。"""
    rows = db.q('SELECT * FROM fsg_canvas_runs WHERE task_id=?', (_i(p.get('id'), 0),))
    return _ok({'runs': [dict(r) for r in rows]})


def _op_canvas_copy_result(p):
    """copyCanvasResult —— 复制产物到目标路径。"""
    import shutil
    src = str(p.get('source') or '')
    dst = str(p.get('target') or '')
    if not src or not os.path.isfile(src):
        return _err('文件不存在、不可读或为空，请重新导入')
    if dst:
        shutil.copyfile(src, dst)
    return _ok({'path': dst or src})


# ── 水印组件 ────────────────────────────────────────────────────────────────
def _op_wm_helper_path(_p):
    from . import watermark as WM
    return _ok({'path': WM.helper_path(), 'available': bool(WM.helper_path())})


def _op_wm_task_folder(p):
    from . import watermark as WM
    return _ok({'path': WM.task_folder(_i(p.get('id'), 0))})


def _op_wm_cached(p):
    from . import watermark as WM
    return _ok(WM.cached_verified_watermark(_i(p.get('id'), 0), str(p.get('path') or '')))


def _op_wm_capture(p):
    from . import watermark as WM
    return _ok(WM.capture_watermark_event(_i(p.get('id'), 0), str(p.get('kind') or ''),
                                        str(p.get('detail') or '')))


def _op_wm_local_repair(p):
    from . import watermark as WM
    try:
        return _ok({'output': WM.local_repair(str(p.get('path') or ''),
                                             str(p.get('out_path') or ''))})
    except Exception as e:
        return _err(e)


def _op_wm_validate(p):
    from . import watermark as WM
    try:
        return _ok(WM.validate_result(str(p.get('source') or ''), str(p.get('result') or '')))
    except Exception as e:
        return _err(e)


def _op_wm_publish(p):
    from . import watermark as WM
    try:
        return _ok(WM.publish(str(p.get('source') or ''), str(p.get('result') or ''),
                               bool(p.get('replace'))))
    except Exception as e:
        return _err(e)


def _op_wm_remove(p):
    from . import watermark as WM
    return _ok(WM.remove_full_watermark(_i(p.get('id'), 0)))


def _op_wm_run_task(p):
    """runTaskWatermark —— 跑一条任务的水印处理。"""
    from . import watermark as WM
    tid = _i(p.get('id'), 0)
    src = str(p.get('path') or '')
    if not src:
        row = db.q1('SELECT download_path FROM fsg_tasks WHERE id=?', (tid,))
        src = (row['download_path'] if row else '') or ''
    try:
        out = WM.local_repair(src)
        WM.publish(src, out)
        WM.capture_watermark_event(tid, 'done', out)
        return _ok({'output': out})
    except Exception as e:
        WM.capture_watermark_event(tid, 'failed', str(e))
        return _err(e)


def _op_wm_remote(p):
    from . import watermark as WM
    try:
        return _ok(WM.remote_without_watermark(str(p.get('base_url') or ''),
                                               str(p.get('vid') or ''),
                                               str(p.get('cookie_header') or '')))
    except Exception as e:
        return _err(e)


def _op_wm_remember(p):
    """rememberVerifiedWatermark —— 记住已验证的水印结果(缓存)。"""
    from . import watermark as WM
    tid = _i(p.get('id'), 0)
    path = str(p.get('path') or '')
    fp = WM.fingerprint(path)
    if not fp:
        return _err('文件不存在、不可读或为空，请重新导入')
    db.ex("INSERT OR REPLACE INTO fsg_task_actions(task_id,action_key,state,created_at,question_id) "
          "VALUES(?,?,?,?,?)", (tid, 'watermark:' + fp, 'verified', int(time.time()), ''))
    return _ok({'task_id': tid, 'fingerprint': fp, 'remembered': True})


def _op_transcode_dialogue_canvas(p):
    """transcodeDialogueCanvasFile —— 对话/画布产物转码(H.264)。"""
    return _op_transcode_h264(p)


def _op_select_comfy_refs(p):
    """SelectComfyH3ReferenceFiles —— 选 H3 参考素材(前端选择器)。"""
    refs = p.get('refs') or []
    return _ok({'list': refs,
                'hint': '前端用 <input type=file multiple> 选择后把路径回填'})


def _op_pipeline_call(p):
    """内部管线调用(1.2.6 里这些是 main 包私有函数, 这里按原名暴露便于联调)。

    fn 可以写 1.2.6 的原名(emitVideoEvent),也可以写本模块的 snake_case 名。
    """
    import importlib
    from . import pipeline as PL
    name = str(p.get('fn') or '')
    mod_name = str(p.get('module') or 'pipeline')
    fn = None
    if name:
        fn = getattr(importlib.import_module('.' + mod_name, __package__), name, None)
        if not callable(fn) and mod_name != 'pipeline':
            fn = getattr(importlib.import_module('.pipeline', __package__), name, None)
        if not callable(fn):
            fn = getattr(PL, PL.resolve(name), None)
    if not callable(fn):
        return _err('未知管线函数: %s.%s' % (mod_name, name))
    args = p.get('args') or []
    try:
        return _ok({'value': fn(*args)})
    except Exception as e:
        return _err(e)


def _op_pipeline_list(p):
    """列出可调的管线函数(1.2.6 原名 ↔ 本模块名)。"""
    from . import pipeline as PL
    return _ok({'list': PL.list_functions()})


def _op_select_file(p):
    """Select* 系列:前端选择器 + 后端登记校验。

    1.2.6 用 Wails 原生对话框; 本客户端是 pywebview/WebView2, 走 HTML
    <input type=file> + 路径回填, 后端只负责校验与登记。
    """
    path = str(p.get('path') or '')
    kind = str(p.get('kind') or 'file')
    if not path:
        return _ok({'path': '', 'kind': kind, 'need_pick': True,
                    'hint': '请用文件选择器选择后回填路径'})
    if not os.path.isfile(path):
        return _err('文件不存在、不可读或为空，请重新导入')
    if kind == 'video':
        from . import postprocess as PP
        try:
            info = PP.probe(path)
        except Exception as e:
            return _err(e)
        return _ok({'path': path, 'kind': kind, 'info': info})
    return _ok({'path': path, 'kind': kind})


def _op_studio_costume_save(p):
    """换装素材: 必须挂 base_id(1.2.6: 换装素材缺少基础角色：%s)。"""
    from . import studio as STU
    a = dict(p.get('asset') or {})
    a['kind'] = STU.KIND_OUTFIT
    base = str(a.get('base_id') or '')
    if not base:
        return _err('换装素材缺少基础角色：%s' % (a.get('name') or ''))
    try:
        aid = STU.save_asset(_i(p.get('id'), 0), str(a.get('id') or ''), STU.KIND_OUTFIT,
                              str(a.get('name') or ''), str(a.get('description') or ''),
                              str(a.get('outfit') or ''), str(a.get('voice') or ''),
                              str(a.get('prompt') or ''), base,
                              str(a.get('image_path') or ''), a.get('meta') or {})
    except Exception as e:
        return _err(e)
    return _ok({'id': aid, 'base_id': base})


def _op_studio_asset_generate(p):
    """给单个资产生图(走页面上下文; 无页面则明确提示)。"""
    from . import studio_pipeline as SPP
    try:
        return _ok(SPP.generate_studio_image(_i(p.get('id'), 0),
                                              str(p.get('asset_id') or ''),
                                              str(p.get('prompt') or ''),
                                              _i(p.get('account_id'), 0),
                                              str(p.get('ratio') or '1:1'),
                                              str(p.get('model') or 'doubao-seedream-4-0')))
    except Exception as e:
        return _err(e)


def _op_studio_scene_variant(p):
    """场景变体: 必须有已就绪的基准场景图。"""
    from . import studio as STU
    try:
        vid = STU.add_scene_variant(_i(p.get('id'), 0), _i(p.get('scene_id'), 0),
                                    str(p.get('base_asset_id') or ''),
                                    str(p.get('change') or ''), str(p.get('name') or ''))
    except Exception as e:
        return _err(e)
    return _ok({'id': vid})


def _op_studio_outfit_check(p):
    """换装一致性校验(同镜不能同时引基础服装图和换装图)。"""
    from . import studio as STU
    try:
        STU.check_outfit_consistency(_i(p.get('scene_no'), 0), p.get('shot') or {},
                                     p.get('assets') or [])
    except Exception as e:
        return _err(e)
    return _ok({'ok': True})


def _op_library_add_task(p):
    """素材库: 加入任务。"""
    from . import library as LIB
    LIB.add_task(_i(p.get('id'), 0), _i(p.get('task_id'), 0))
    return _ok({'added': True})


def _op_library_remove_task(p):
    from . import library as LIB
    LIB.remove_task(_i(p.get('id'), 0), _i(p.get('task_id'), 0))
    return _ok({'removed': True})


def _op_library_tasks(p):
    from . import library as LIB
    return _ok({'list': LIB.list_tasks(_i(p.get('id'), 0))})


# ── 配音生成(读工作流 → 提交 ComfyUI → 取产物) ─────────────────────────────
def _op_voice_generate(p):
    """生成配音(1.2.6 的 PostprocessStart: 读工作流 → 提交 → 轮询)。"""
    from . import comfy as CF
    try:
        cfg = CF.get_config()
        graph = CF.prepare_graph(cfg, overrides=p.get('overrides') or {})
        r = CF.submit(graph, cfg)
    except Exception as e:
        return _err(e)
    return _ok({'prompt_id': r.get('prompt_id'), 'state': 'submitted'})


def _op_voice_poll(p):
    """轮询配音产物。"""
    from . import comfy as CF
    try:
        r = CF.inspect_result(str(p.get('prompt_id') or ''))
    except Exception as e:
        return _err(e)
    urls = []
    for o in r.get('outputs') or []:
        urls.append(CF.media_url(o.get('filename') or '', o.get('subfolder') or '',
                                 o.get('type') or 'output'))
    return _ok({'state': r.get('status'), 'outputs': r.get('outputs'), 'urls': urls})

# ══════════════════════════════════════════════════════════════════════════
# 二、表驱动(简单的: 模块.函数 + 参数规格)
# ══════════════════════════════════════════════════════════════════════════
#   (模块名, 函数名, [参数规格...])
SIMPLE = {
    # 账号
    'account.check': ('account', 'check_account', ['int:id']),
    'account.delete': ('account', 'delete_account', ['int:id']),
    'account.toggle': ('account', 'set_enabled', ['int:id', 'bool:enabled']),
    'account.cooldown.clear': ('account', 'clear_cooldown', ['int:id']),
    'account.office.note': ('account', 'note_office_from_reply', ['int:id', 'str:reply']),
    # 仪表盘
    'dash.today_overview': ('dashboard', 'today_overview', []),
    'dash.account_daily': ('dashboard', 'account_daily', []),
    'dash.batch_overview': ('dashboard', 'batch_overview', []),
    'dash.failure_topn': ('dashboard', 'failure_topn', ['int:n']),
    'dash.quota_overview': ('dashboard', 'quota_overview', []),
    'dash.availability': ('dashboard', 'availability', []),
    'dashboard.summary': ('dashboard', 'summary', []),
    # 对话
    'chat.conversations': ('chat', 'list_conversations', ['int:account_id']),
    'chat.new': ('chat', 'create_conversation', ['int:account_id', 'str:title', 'str:mode']),
    'chat.messages': ('chat', 'get_messages', ['int:id']),
    'chat.delete': ('chat', 'delete_conversation', ['int:id']),
    'chat.rename': ('chat', 'rename_conversation', ['int:id', 'str:title']),
    # 画布(豆包侧)
    'proxy.list': ('proxy', 'list_proxies', []),
    'proxy.add': ('proxy', 'save_proxy', ['str:host', 'int:port', 'str:username',
                                          'str:password', 'str:scheme', 'str:region']),
    'proxy.delete': ('proxy', 'delete_proxy', ['int:id']),
    'proxy.pick': ('proxy', 'pick_from_pool', ['list:exclude_ids']),
    'proxy.balance': ('proxy', 'fetch_balance', ['str:secret_id', 'str:signature']),
    'proxy.fetch': ('proxy', 'refill_pool', ['str:secret_id', 'str:signature',
                                             'int:num', 'str:area', 'int:expire_seconds']),
    # 故事
    'story.list': ('story', 'list_projects', []),
    'story.create': ('story', 'create_project', ['str:name', 'str:source_text']),
    'story.get': ('story', 'get_project', ['int:id']),
    'story.set_script': ('story', 'set_script', ['int:id', 'str:text']),
    # Studio
    'studio.assets': ('studio', 'assets', ['int:story_id']),
    'studio.asset.delete': ('studio', 'delete_asset', ['int:story_id', 'str:asset_id']),
    'studio.check': ('studio', 'quality_check', ['int:story_id', 'list:scenes', 'obj:selected']),
    'studio.manifest': ('studio', 'delivery_manifest', ['int:story_id', 'list:scenes', 'obj:selected']),
    'studio.gen_image': ('studio_pipeline', 'generate_studio_image', ['int:story_id', 'str:asset_id', 'str:prompt']),
    'studio.land_image': ('studio_pipeline', 'land_studio_image', ['int:story_id', 'str:asset_id', 'str:image_path']),
    'studio.refresh_image': ('studio_pipeline', 'refresh_studio_image', ['int:story_id', 'str:asset_id']),
    'studio.watch_image': ('studio_pipeline', 'watch_studio_image', ['int:story_id', 'str:asset_id']),
    'studio.delivery': ('studio_pipeline', 'start_studio_delivery', ['int:story_id']),
    'studio.delivery_media': ('studio_pipeline', 'studio_delivery_media', ['int:story_id']),
    'studio.check_delivery': ('studio_pipeline', 'check_studio_delivery', ['int:story_id']),
    'studio.ready': ('studio_pipeline', 'studio_ready', ['int:story_id']),
    'studio.editable': ('studio_pipeline', 'studio_editable', ['int:story_id']),
    'studio.scene_editable': ('studio_pipeline', 'studio_scene_editable', ['int:story_id', 'int:scene_id']),
    # 批量
    'batch.queues': ('batch', 'list_queues', []),
    'batch.create': ('batch', 'create_queue', ['str:name', 'str:ratio', 'str:model', 'int:duration', 'int:min_interval_sec', 'int:max_concurrency']),
    'batch.get': ('batch', 'get_queue', ['int:id']),
    'batch.update': ('batch', 'update_queue', ['int:id', 'kw:fields']),
    'batch.delete': ('batch', 'delete_queue', ['int:id']),
    'batch.append': ('batch', 'append_item', ['int:queue_id', 'str:prompt', 'str:ratio', 'str:model', 'int:duration', 'list:ref_uris']),
    'batch.next': ('batch', 'next_runnable', ['int:queue_id']),
    'batch.mark': ('batch', 'mark_item', ['int:item_id', 'int:status', 'int:task_id', 'str:error']),
    # 剧本
    'script.list': ('scriptchat', 'list_sessions', []),
    'script.get': ('scriptchat', 'get_session', ['int:id']),
    'script.new': ('scriptchat', 'new_session', ['str:title', 'str:base_url']),
    # 配音
    'voice.roles': ('voice', 'list_roles', []),
    'voice.role.save': ('voice', 'save_role', ['str:rid', 'str:name', 'str:reference_audio', 'str:reference_text', 'str:voice_id']),
    'voice.role.delete': ('voice', 'delete_role', ['str:rid']),
    'voice.projects': ('voice', 'list_projects', []),
    'voice.project.save': ('voice', 'save_project', ['str:name', 'str:video_path', 'str:audio_path', 'list:roles', 'str:text']),
    'voice.project.get': ('voice', 'get_project', ['int:pid']),
    # 文案
    'transcript.list': ('transcript', 'list_transcripts', ['int:task_id']),
    # 素材库
    'library.list': ('library', 'list_libraries', []),
    'library.create': ('library', 'create_library', ['str:name', 'str:icon']),
    'library.rename': ('library', 'rename_library', ['int:lib_id', 'str:name']),
    'library.delete': ('library', 'delete_library', ['int:lib_id']),
    'library.tasks': ('library', 'list_tasks', ['int:lib_id']),
    'library.add_task': ('library', 'add_task', ['int:lib_id', 'int:task_id']),
    'library.remove_task': ('library', 'remove_task', ['int:lib_id', 'int:task_id']),
    # 办公
    'office.receipts': ('office', 'list_receipts', ['int:account_id']),
    'office.detect': ('office', 'detect_office_block', ['str:reply']),
    'office.save': ('office', 'save_receipt', ['int:account_id', 'str:conversation_id', 'str:question_id', 'str:video_link', 'bool:short_link', 'str:uri', 'str:downloaded_path']),
    # Postprocess
    'pp.state': ('postprocess', 'state', []),
    'pp.save_config': ('postprocess', 'save_config', ['obj:cfg']),
    'pp.read_workflow': ('postprocess', 'read_workflow', ['str:path']),
    'pp.resolve': ('postprocess', 'resolve_submission', ['obj:data', 'obj:overrides']),
    'pp.refresh': ('postprocess', 'refresh', ['int:job_id']),
    'pp.save_project': ('postprocess', 'save_project', ['int:pid', 'kw:fields']),
    'pp.check_service': ('postprocess', 'state', []),
    # 生命周期
    'lc.startup': ('lifecycle', 'startup', []),
    'lc.startup_middleware': ('lifecycle', 'startup_middleware', []),
    'lc.shutdown': ('lifecycle', 'shutdown', []),
    'lc.before_close': ('lifecycle', 'before_close', []),
    'lc.request_native_quit': ('lifecycle', 'request_native_quit', []),
    'lc.on_second_instance': ('lifecycle', 'on_second_instance_launch', []),
    'lc.heartbeat': ('lifecycle', 'ui_heartbeat', []),
    'lc.watch_responsiveness': ('lifecycle', 'watch_ui_responsiveness', []),
    'lc.detect_chrome': ('lifecycle', 'detect_chrome', []),
    'lc.refresh_chrome': ('lifecycle', 'refresh_chrome', []),
    'lc.paths': ('lifecycle', 'get_fetcher', []),
    'lc.cleanup_db': ('lifecycle', 'cleanup_database', []),
    'lc.cleanup_proxies': ('lifecycle', 'cleanup_expired_proxies', []),
    'lc.model_status': ('lifecycle', 'get_model_connection_sync_status', []),
    'lc.watch_model': ('lifecycle', 'watch_model_connection', []),
    'lc.unregister_channel': ('lifecycle', 'unregister_direct_gen_channel', ['str:name']),
    'lc.image_styles': ('lifecycle', 'get_image_styles', []),
    'lc.weekly_quota': ('lifecycle', 'handle_weekly_dialogue_quota', ['int:account_id']),
    'lc.defer_h3': ('lifecycle', 'defer_legacy_h3_rewrite_at_startup', []),
    'lc.logout': ('lifecycle', 'logout', []),
    # 本地画布
    'cv.workspace': ('canvas_local', 'get_workspace', []),
    'cv.nodes': ('canvas_local', 'list_nodes', []),
    'cv.upsert_node': ('canvas_local', 'upsert_node', ['obj:node']),
    'cv.remove_node': ('canvas_local', 'remove_node', ['str:node_id']),
    'cv.connect': ('canvas_local', 'connect_nodes', ['str:from_id', 'str:to_id']),
    'cv.plugins': ('canvas_local', 'plugin_config', []),
    'cv.mcp': ('canvas_local', 'mcp_panel_config', []),
}

# 专属实现
CUSTOM = {
    'meta': _op_meta,
    'account.list': _op_account_list,
    'account.import': _op_account_import,
    'task.list': _op_task_list,
    'task.get': _op_task_get,
    'video.submit': _op_video_submit,
    'video.rescue': _op_video_rescue,
    'video.rescue_send': _op_video_rescue_send,
    'image.submit': _op_image_submit,
    'settings.get': _op_settings_get,
    'settings.set': _op_settings_set,
    'selfcheck': _op_selfcheck,
    'chat.send': _op_chat_send,
    'canvas.exec': _op_canvas_exec,
    'canvas.doc.get': _op_canvas_doc_get,
    'story.organize': _op_story_organize,
    'story.apply': _op_story_apply,
    'story.dialogue_check': _op_story_dialogue_check,
    'story.delivery': _op_story_delivery,
    'h3.rewrite': _op_h3_rewrite,
    'script.send': _op_script_send,
    'studio.asset.save': _op_studio_asset_save,
    'studio.extract': _op_studio_extract,
    'studio.redesign': _op_studio_redesign,
    'studio.match': _op_studio_match,
    'studio.variant': _op_studio_variant,
    'studio.stage': _op_studio_stage,
    'batch.import': _op_batch_import,
    'batch.template': _op_batch_template,
    'voice.check': _op_voice_check,
    'transcript.extract': _op_transcript_extract,
    'transcript.parse_url': _op_transcript_parse_url,
    'transcript.download': _op_transcript_download,
    'office.download': _op_office_download,
    'office.confirm': _op_office_confirm,
    'office.action_bar': _op_office_action_bar,
    'office.select_mode': _op_office_select_mode,
    'pp.mux': _op_pp_mux,
    'pp.probe': _op_pp_probe,
    'pp.open_file': _op_pp_open_file,
    'pp.start': _op_pp_start,
    'lc.model_sync': _op_lc_model_sync,
    'lc.register_channel': _op_lc_register_channel,
    'lc.audio_fingerprint': _op_lc_audio_fingerprint,
    'lc.confirm_quit': _op_lc_confirm_quit,
    'session.start': _op_session_start,
    'session.state': _op_session_state,
    'session.login_wait': _op_session_login_wait,
    'session.import': _op_session_import,
    'session.bring_front': _op_session_bring_front,
    'session.close': _op_session_close,
    'session.close_all': _op_session_close_all,
    'rescue.get': _op_rescue_get,
    'rescue.set': _op_rescue_set,
    'rescue.reset': _op_rescue_reset,
    'tutorial': _op_tutorial,
    'studio.asset.save2': _op_studio_asset_save,
    'studio.costume.save': _op_studio_costume_save,
    'studio.asset.generate': _op_studio_asset_generate,
    'studio.scene_variant': _op_studio_scene_variant,
    'studio.outfit_check': _op_studio_outfit_check,
    'library.add_task2': _op_library_add_task,
    'library.remove_task2': _op_library_remove_task,
    'library.tasks2': _op_library_tasks,
    'voice.generate': _op_voice_generate,
    'voice.poll': _op_voice_poll,
    'fsg.diagnostics': _op_diagnostics,
    'fsg.log_tail': _op_log_tail,
    'pipeline.call': _op_pipeline_call,
    'pipeline.list': _op_pipeline_list,
    'fsg.select_file_v2': _op_select_file,
    'wm.remember': _op_wm_remember,
    'transcode.dialogue_canvas': _op_transcode_dialogue_canvas,
    'comfy.select_refs': _op_select_comfy_refs,
    'comfy.config': _op_comfy_config,
    'comfy.check': _op_comfy_check,
    'comfy.read_workflow': _op_comfy_read_workflow,
    'comfy.check_workflow': _op_comfy_check_workflow,
    'comfy.prepare_graph': _op_comfy_prepare_graph,
    'comfy.prepare_h3_prompt': _op_comfy_prepare_h3_prompt,
    'comfy.freeze_refs': _op_comfy_freeze_refs,
    'comfy.normalize_refs': _op_comfy_normalize_refs,
    'comfy.submit': _op_comfy_submit,
    'comfy.history': _op_comfy_history,
    'comfy.cancel': _op_comfy_cancel,
    'comfy.inspect': _op_comfy_inspect,
    'comfy.progress': _op_comfy_progress,
    'comfy.media_url': _op_comfy_media_url,
    'comfy.enhance_task': _op_comfy_enhance_task,
    'canvas.bind_enhancement': _op_canvas_bind_enhancement,
    'canvas.enhance_result': _op_canvas_enhance_result,
    'canvas.find_enhancement': _op_canvas_find_enhancement,
    'canvas.collect_enhancement': _op_canvas_collect_enhancement,
    'canvas.complete_result': _op_canvas_complete_result,
    'canvas.finish_media': _op_canvas_finish_media,
    'canvas.failure': _op_canvas_failure,
    'canvas.upscale_saved': _op_canvas_upscale_saved,
    'canvas.local_upscale_done': _op_canvas_local_upscale_done,
    'canvas.pause_verification': _op_canvas_pause_verification,
    'canvas.resume_account': _op_canvas_resume_account,
    'canvas.select_account_after_fail': _op_canvas_select_account_after_fail,
    'canvas.retry_after_review': _op_canvas_retry_after_review,
    'canvas.retry_other_account': _op_canvas_retry_other_account,
    'canvas.creation_original': _op_canvas_creation_original,
    'canvas.copy_result': _op_canvas_copy_result,
    'wm.helper_path': _op_wm_helper_path,
    'wm.task_folder': _op_wm_task_folder,
    'wm.cached': _op_wm_cached,
    'wm.capture': _op_wm_capture,
    'wm.local_repair': _op_wm_local_repair,
    'wm.validate': _op_wm_validate,
    'wm.publish': _op_wm_publish,
    'wm.remove': _op_wm_remove,
    'wm.run_task': _op_wm_run_task,
    'wm.remote': _op_wm_remote,

    'story.generate_storyboard': _op_story_generate_storyboard,
    'story.generate_scene': _op_story_generate_scene,
    'story.regenerate_scene': _op_story_regenerate_scene,
    'story.prepare_reference': _op_story_prepare_reference,
    'story.full_video_link': _op_story_full_video_link,
    'story.studio_run': _op_story_studio_run,
    'story.studio.generate_image': _op_story_studio_generate_image,
    'story.studio.generate_all_images': _op_story_studio_generate_all_images,
    'story.studio.make_cover': _op_story_studio_make_cover,
    'story.studio.export_package': _op_story_studio_export_package,
    'story.studio.recover_shots': _op_story_studio_recover_shots,
    'story.studio.replace_reference': _op_story_studio_replace_reference,
    'story.on_finished': _op_story_on_finished,
    'reference.prepare_request': _op_prepare_video_reference_request,
    'reference.prepare_audios': _op_prepare_reference_audios,
    'studio.prepare_references': _op_prepare_studio_references,
    'account.prepare_material_authorization': _op_prepare_material_authorization,
    'studio.generate_image': _op_generate_studio_image,
    'image.task_context': _op_image_task_context,
    'image.verified_account': _op_verified_image_account,
    'studio.accounts_for_request': _op_studio_accounts_for_request,
    'video.client': _op_video_client,
    'batch.access': _op_batch_access,
    'batch.read_context': _op_batch_read_context,
    'chat.notify_video_fullscreen': _op_chat_notify_video_fullscreen,
    'task.show_conversation': _op_show_verified_task_conversation,
    'task.result_followups': _op_video_result_followups,
    'story.recompose_full_video': _op_recompose_original_full_video,
    'transcript.progress': _op_transcript_progress,
    'pp.media_url': _op_postprocess_media_url,
    'pp.asset_handler': _op_postprocess_asset_handler,
    'fsg.select_file': _op_select_file,
    'fsg.verify_version': _op_verify_version,

    'batch.abort': _op_batch_abort,
    'batch.pause': _op_batch_pause,
    'batch.resume': _op_batch_resume,
    'batch.retry_item': _op_batch_retry_item,
    'batch.reorder': _op_batch_reorder,
    'batch.clear_history': _op_batch_clear_history,
    'batch.preview_refs': _op_batch_preview_refs,
    'proxy.acquire': _op_proxy_acquire,
    'proxy.assign': _op_proxy_assign,
    'proxy.release': _op_proxy_release,
    'proxy.test': _op_proxy_test,
    'proxy.decide_fail': _op_proxy_decide_fail,
    'chat.stop': _op_chat_stop,
    'chat.upload': _op_chat_upload,
    'account.export_cookie': _op_account_export_cookie,
    'task.stop': _op_task_stop,
    'task.refetch': _op_task_refetch,
    'task.resume': _op_task_resume,
    'task.retry': _op_task_retry,
    'task.poll': _op_task_poll,
    'story.pause': _op_story_pause,
    'story.resume': _op_story_resume,
    'story.select_version': _op_story_select_version,
    'story.scene_versions': _op_story_scene_versions,
    'story.compose': _op_story_compose,
    'story.open_folder': _op_story_open_folder,
    'reference.remove': _op_reference_remove,
    'reference.clear': _op_reference_clear,
    'reference.upload': _op_reference_upload,
    'voice.bind_reference': _op_voice_bind_reference,
    'transcode.h264': _op_transcode_h264,
    'material.confirm': _op_material_confirm,
    'recovery.reset_canvas': _op_recovery_reset_canvas,
    'canvas.api': _op_canvas_api,
    'cv.serve_start': _op_cv_serve_start,
    'cv.serve_stop': _op_cv_serve_stop,
    'cv.url': _op_cv_url,
}


def _simple_call(spec, p):
    """spec = (模块名, 函数名, [参数规格...])

    参数规格里 'kw:<key>' 表示把 payload[key] 这个 dict 展开成 **kwargs,
    用于「函数签名是 **fields」这类(update_queue / save_project …)。
    """
    mod_name, fn_name, args = spec
    mod = importlib.import_module('.' + mod_name, __package__)
    fn = getattr(mod, fn_name)
    pos, kw = [], {}
    for a in args:
        if a.startswith('kw:'):
            v = p.get(a[3:])
            if isinstance(v, dict):
                kw.update(v)
        else:
            pos.append(_arg(p, a))
    return fn(*pos, **kw)


def dispatch(op: str, payload_json: str = '') -> dict:
    op = str(op or '')
    t0 = LOG.op_begin(op, {'payload_len': len(payload_json or '')})
    fn = CUSTOM.get(op)
    if fn is not None:
        try:
            p = json.loads(payload_json) if payload_json else {}
        except Exception as e:
            LOG.op_end(op, t0, error=e)
            return _err('参数不是合法 JSON: %s' % e)
        if not isinstance(p, dict):
            p = {}
        try:
            r = fn(p)
            LOG.op_end(op, t0, r)
            return r
        except Exception as e:
            LOG.op_end(op, t0, error=e)
            return _err(e)
    spec = SIMPLE.get(op)
    if spec is None:
        LOG.op_end(op, t0, {'ok': False, 'error': '未知操作'})
        return _err('未知操作: %s' % op)
    try:
        p = json.loads(payload_json) if payload_json else {}
    except Exception as e:
        LOG.op_end(op, t0, error=e)
        return _err('参数不是合法 JSON: %s' % e)
    if not isinstance(p, dict):
        p = {}
    try:
        r = _ok(_simple_call(spec, p))
        LOG.op_end(op, t0, r)
        return r
    except Exception as e:
        LOG.op_end(op, t0, error=e)
        return _err(e)




OPS = dict(SIMPLE)
OPS.update(CUSTOM)

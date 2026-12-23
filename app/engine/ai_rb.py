# -*- coding: utf-8 -*-
"""RB工作流 · RunningHub 视频生成执行器(2026-12-13)。

链路(协议已对 runninghub.cn 实测跑通, MiniMax H3 免积分出片):
    本机账号(rb_store) → POST /task/quick-creation/prepare(费用预检: free/welfareFree)
                      → POST /task/quick-creation/commit(拿 taskId)
                      → POST /task/quick-creation/list(轮询到 SUCCESS/FAILED)
                      → 下载成片到本机 downloads/

模型配置从服务器下发(/api/rb/models): bindingId + skuId + 字段定义(mappedApiParamKey)。
参考素材先 POST /task/openapi/upload 换成 RH 文件名, 再塞进对应字段(如 refImage1)。

计费: 服务端按 ai_rb 类型扣算力; 客户端只管生成与落盘。
断点续查: 提交成功后立刻把 task_id 经 save_params 落库, 重跑时凭它直接续查(不重复提交)。
"""

import json
import os
import time

from .. import paths
from ..rb_client import RhClient, RbError, download_file

_fallback_log = lambda msg: print('[ai_rb] %s' % msg, flush=True)  # noqa: E731

log_fn = _fallback_log

SUBMIT_TIMEOUT_S = 60
DL_TIMEOUT_S = 300
POLL_INTERVAL_S = 10
POLL_MAX_WAIT_S = 3600
# 参考素材大小上限(RH 上传接口实测可吃 bigger, 这里保守卡一道)
REF_MAX_BYTES = 20 * 1024 * 1024

# 平台 → 分类(快速创作 SKU 的 categoryId)
CATEGORY_ID = {'rh_cn': 'VIDEO', 'rh_intl': 'VIDEO'}
# 2026-12-22: RB 国际版(runninghub.ai) —— 平台中文名/菜单页名(报错文案用)
PLATFORM_CN = {'rh_cn': 'RH 国内版', 'rh_intl': 'RH 国际版'}
PLATFORM_PAGE_CN = {'rh_cn': 'RB国内版账号', 'rh_intl': 'RB国际版账号'}
# 2026-12-22: 日志里的平台标识 —— 国内版/国际版的任务与清理日志要能一眼分开
PLATFORM_ORIGIN = {'rh_cn': 'runninghub.cn', 'rh_intl': 'runninghub.ai'}


def platform_tag(platform: str) -> str:
    """日志里的平台长标记: rh_intl(RH 国际版 · runninghub.ai)"""
    p = str(platform or 'rh_cn')
    return '%s(%s · %s)' % (p, PLATFORM_CN.get(p, p), PLATFORM_ORIGIN.get(p, '—'))


def platform_short(platform: str) -> str:
    """日志行里的平台短标记: [rh_intl]"""
    return '[%s]' % str(platform or 'rh_cn')


def set_log(fn):
    """注入 bridge 日志通道; None/空值回退默认。"""
    global log_fn
    log_fn = fn or _fallback_log


def _task_account_name(task) -> str:
    """从任务参数里取这次用的账号名(清理日志要能对上号)。"""
    try:
        p = (task or {}).get('params')
        if isinstance(p, str):
            p = json.loads(p or '{}')
        return str((p or {}).get('rb_account_used') or '')
    except Exception:  # noqa: BLE001 参数坏了按空
        return ''


def _cancel_miss_text(client, tid) -> str:
    """cancel_task 返回 False —— 分辨「已经结束了(不用取消)」与「还在跑但取消不掉」。

    2026-12-23: 客户看到「取消未成功(可能已终态)」完全不知道发生了什么。
      · 已经跑完/已经失败 → 「已结束(不用取消)」: 拿到成片后本来就该是这样, 属正常;
      · 还在跑但取消不掉 → 「取消失败(还在跑)」: 这才是要客户关注的问题;
      · 查不到状态      → 「状态未知」: 如实说不知道, 别猜。
    """
    try:
        running = client.task_running_state(tid)
    except Exception:  # noqa: BLE001
        running = None
    if running is True:
        return '取消失败(任务还在跑, 没停掉)'
    if running is False:
        return '已结束(不用取消)'
    return '取消未成功(状态未知, 可稍后在 RH 网页上确认)'


def _drop_rh_task(client, task_id, task=None, reason='', account_name=''):
    """把 RH 上那条任务从任务列表里清掉(RH 每个号只留 ~10 条任务历史)。

    顺序: 先 cancel(停掉还在跑的实例, 别占着"在跑任务"名额) 再 delete(从列表里删)。
    2026-12-18 实测: /task/list 只回 10 条, 第 11 条建单直接被拒(CREATE_MAX_TASKS_LIMIT)。
    客户要求: 拿到视频就把任务删了, 任何失败场景也要删 —— 不删这个号很快就堆到上限。

    2026-12-22(客户要求): 取消/删除的**结果**都要进日志 —— 以前只看得到「删成功」,
    取消成没成功、删除返回 False 都没痕迹, 客户发日志回来也看不出号清没清干净。
    现在统一 [RH清理] 前缀, 一行看清两边结果:
      [RH清理][rh_cn] 任务 #34 账号 18925090910 RH 任务 abc123 | 取消成功 | 删除成功(已拿到成片)
    """
    tid = str(task_id or '').strip()
    if not tid or client is None:
        return False
    acc = str(account_name or _task_account_name(task) or '')
    who = (' 账号 ' + acc) if acc else ''
    # 2026-12-22: 带平台 —— 国内版/国际版清的是不同站点的任务, 别混
    ptag = platform_short(str(getattr(client, 'platform', '') or 'rh_cn'))
    # ① 取消: 还在跑的实例先停掉(取消失败不影响删除)
    try:
        cancelled = bool(client.cancel_task(tid))
        if cancelled:
            cancel_txt = '取消成功'
        else:
            # ★ 2026-12-23: 以前一律写「取消未成功(可能已终态)」→ 客户分不清
            #   「早就跑完了(正常)」还是「还在跑但取消不掉(真有问题)」。分开写。
            cancel_txt = _cancel_miss_text(client, tid)
    except Exception as e:  # noqa: BLE001
        cancelled = False
        cancel_txt = '取消异常(%s)' % str(e)[:80]
    # ② 删除: 从任务列表里删掉
    try:
        ok = bool(client.delete_task(tid))
        delete_txt = '删除成功' if ok else '删除未成功'
    except Exception as e:  # noqa: BLE001
        log_fn('[RH清理]%s 任务 #%s%s RH 任务 %s | %s | 删除异常(%s)(忽略)'
               % (ptag, (task or {}).get('id'), who, tid, cancel_txt, str(e)[:120]))
        return False
    log_fn('[RH清理]%s 任务 #%s%s RH 任务 %s | %s | %s%s'
           % (ptag, (task or {}).get('id'), who, tid, cancel_txt, delete_txt,
              ('(%s)' % reason) if reason else ''))
    return ok


# 已计入当日次数的**本地任务号**(同一条任务只算一次)
#   2026-12-23(客户口径): 「失败应该不算次数的, 现在把失败的记录算进去了」→
#   计数点从「建单成功」挪回「**拿到成片**」。
#   去重键也换了: 以前用 RH task_id, 现在用**本地任务号** ——
#   同一条任务失败后队列会自动重试、换通道接着跑, 最后拿到成片时只算 1 次
#   (不是重试几次算几次)。
_COUNTED_TASKS = set()


def _count_task_once(api, account, platform: str = 'rh_cn', task_no: str = '') -> bool:
    """拿到成片 → 当日次数 +1(**失败不算次数**; 同一条任务只算一次)。

    这是「一个号每天只跑 N 条」的计数点: 2026-12-18 RH 因为建单太频繁把号封了
    (登录返回 333「账号违反用户协议，已被限制登录」), 所以必须有硬上限。
    """
    key = str(task_no or '').strip()
    if not key:
        return False
    if key in _COUNTED_TASKS:
        return False          # 同一条任务换通道接着跑(WS→API) → 不重复计
    _COUNTED_TASKS.add(key)
    if len(_COUNTED_TASKS) > 2000:
        _COUNTED_TASKS.clear()
    try:
        mark_daily_use(api, account, platform)
        log_fn('任务 #%s 成片已拿到 → 账号 %s 今日次数计 1 条(跑失败的不计)'
               % (key, str((account or {}).get('account_name') or '')))
        return True
    except Exception as e:  # noqa: BLE001 记账失败不影响出片
        log_fn('每日用量记账失败(忽略): %r' % e)
        return False


# 今日**建单**次数(只记不拦) —— 2026-12-23
#   客户口径是「失败不算次数」, 但 RH 风控看的始终是**建单频次**。
#   这个数单独记着: 超过客户自己设的上限时在日志里提醒一句, 但**不拦**
#   (拦了客户会以为系统坏了, 而且客户既然改了口径就不该由系统替他决定)。
_SUBMIT_COUNT = {}


def _note_submit_once(account, platform: str = 'rh_cn', rh_task_id: str = '') -> int:
    """建单成功 → 记一次「今日建单次数」(只记不拦, 供日志提醒)。"""
    from .. import rb_guard as guard
    name = str((account or {}).get('account_name') or '')
    if not name:
        return 0
    try:
        day = guard.today_str()
    except Exception:  # noqa: BLE001
        day = ''
    key = (str(platform or 'rh_cn'), name, day)
    try:
        n = int(_SUBMIT_COUNT.get(key) or 0) + 1
    except Exception:  # noqa: BLE001
        return 0
    _SUBMIT_COUNT[key] = n
    if len(_SUBMIT_COUNT) > 500:
        _SUBMIT_COUNT.clear()
    try:
        lim = int(guard.limit_of(account or {}) or 0)
    except Exception:  # noqa: BLE001
        lim = 0
    if lim > 0 and n > lim:
        log_fn('⚠ 账号 %s 今日已建单 %d 次(客户设的上限 %d 条)—— RH 风控看建单频次, '
               '建议换个号或等额度恢复' % (name, n, lim))
    return n


def _mark_inflight(account_name, rh_task_id, task=None, save_params=None, label=''):
    """登记在途任务(建单成功 → 拿到视频之间, 这个号一直被占着)。

    超过 1 小时还没拿到视频 → 判失败(队列看门狗 + rb_guard.sweep_inflight)。
    同时把 task_id 落库: 客户端崩了/看门狗判失败时, 才知道该删 RH 上哪条任务。
    """
    from .. import rb_guard as guard
    account_name = str(account_name or '')
    rh_task_id = str(rh_task_id or '')
    if not account_name or not rh_task_id:
        return
    guard.mark_inflight(account_name, rh_task_id,
                        int((task or {}).get('id') or 0), label)
    if save_params:
        try:
            save_params(int((task or {}).get('id') or 0), {'_rb_task_id': rh_task_id})
        except Exception as e:  # noqa: BLE001 落库失败不影响出片
            log_fn('任务 #%s 在途 task_id 落库失败(忽略): %s'
                   % ((task or {}).get('id'), e))


def _sweep_inflight(accounts=None):
    """扫在途任务: 超过 1 小时还没拿到视频 → 判失败清场(2026-12-18)。

    在途 = 建单成功但还没拿到视频。这种任务一直占着账号, 卡住不动就表现为
    「这个号一直在跑任务」; 超过 1 小时肯定不正常 → 删掉 RH 上那条任务放人。
    """
    from .. import rb_guard as guard
    from .. import rb_store as rb_store_mod
    rows = {str(a.get('account_name') or ''): a
            for a in (accounts if accounts is not None else rb_store_mod.load())}

    def on_timeout(ent):
        name = str(ent.get('account_name') or '')
        tid = str(ent.get('rh_task_id') or '')
        row = rows.get(name) or {}
        if tid and str(row.get('token') or ''):
            try:
                client = RhClient(str(row.get('platform') or 'rh_cn'),
                                  str(row.get('token') or ''))
                _drop_rh_task(client, tid, None, '在途超过 1 小时没拿到视频', name)
            except Exception as e:  # noqa: BLE001
                log_fn('账号 %s 在途任务 %s 清理失败(%r)(忽略)' % (name, tid, e))
        guard.clear_inflight(name)

    return guard.sweep_inflight(guard.INFLIGHT_MAX_AGE_S, on_timeout)


def _params(task):
    raw = task.get('params') or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or '{}')
        except ValueError:
            raw = {}
    return raw if isinstance(raw, dict) else {}


def _pick_model(models, model_id, sku_id):
    """按 id / skuId 找模型配置(服务端下发)。"""
    for model in models or []:
        if model_id and str(model.get('id')) == str(model_id):
            return model
    for model in models or []:
        if sku_id and str(model.get('sku_id') or model.get('skuId')) == str(sku_id):
            return model
    return None


def _rh_fields(client, model):
    """实时拉 RH 模型目录, 拿字段定义(mappedApiParamKey)。

    服务端只配 sku_id/binding_id, 字段定义从 RH 实时取 —— RH 改版不用我们改代码。
    """
    model_key = str((model or {}).get('model_key') or '')
    sku_id = str((model or {}).get('sku_id') or '')
    try:
        catalog = client.models(model_key)
    except RbError as e:
        log_fn('RH 模型目录拉取失败(用服务端兜底字段): %s' % e)
        catalog = []
    for item in catalog:
        if sku_id and str(item.get('skuId') or '') == sku_id:
            return _norm_fields(item.get('fields') or [])
    if catalog and len(catalog) == 1:
        return _norm_fields(catalog[0].get('fields') or [])
    return []


def _norm_fields(fields):
    out = []
    for field in fields or []:
        if not isinstance(field, dict):
            continue
        out.append({
            'field_key': field.get('fieldKey') or field.get('field_key') or '',
            'mappedApiParamKey': field.get('mappedApiParamKey') or field.get('mapped_api_param_key') or '',
            'fieldType': field.get('fieldType') or '',
            'required': bool(field.get('required')),
            'visible': field.get('visible'),
            'options': field.get('options') or [],
            'default_value': field.get('defaultValue'),
        })
    return out


def _model_params(model, task_params, uploaded):
    """按模型的字段定义(mappedApiParamKey)拼提交参数。"""
    out = {}
    values = dict(task_params or {})
    for field in (model or {}).get('fields') or []:
        key = field.get('mappedApiParamKey') or field.get('field_key')
        if not key:
            continue
        name = field.get('field_key') or key
        if name in values:
            out[key] = values[name]
        elif key in values:
            out[key] = values[key]
        elif field.get('default_value') not in (None, ''):
            out[key] = field.get('default_value')
    # 参考图/音/视频: 已上传的 RH 文件名覆盖
    for key, value in (uploaded or {}).items():
        if key in out:
            out[key] = value
    return out


def run(task: dict, api, on_progress, save_params=None) -> dict:
    """队列 executor 入口: 成功返回 result dict, 失败抛异常。"""
    if api is None:
        raise RuntimeError('RB 通道未初始化(请重启客户端)')
    params = _params(task)
    platform = str(params.get('rb_platform') or 'rh_cn')
    label = 'RB工作流'
    # 2026-12-22: 开跑先说清楚是哪个平台(国内 runninghub.cn / 国际 runninghub.ai)
    log_fn('[RB平台] 任务 #%s 平台=%s 通道=普通(用客户自己的 RH 积分)'
           % (task.get('id'), platform_tag(platform)))

    from .. import rb_store as rb_store_mod
    from .. import rb_guard as guard

    # ── 1. 取本机已登录账号(客户自带账号) ──
    # 2026-12-18: 选号统一走 rb_guard ——
    #   · 自动(表单不选): 挑健康的、今天没超次数的、此刻没在跑别的任务的号
    #   · 指定(表单点了某个号): 先校验它健康/没封号/没超次数/没在跑,
    #     不合格直接把原因告诉用户(单账号同时只能跑一个任务)
    accounts = [a for a in rb_store_mod.load() if a.get('platform') == platform]
    if not accounts:
        raise RuntimeError('还没有登录 %s 账号, 请先在「RB工作流」页面登录'
                           % platform)
    # 上次留下的在途任务(建单了但一直没拿到视频) → 超过 1 小时判失败清场
    try:
        for ent in _sweep_inflight(accounts):
            log_fn('[RB平台]%s 账号 %s 的在途任务 %s 超过 1 小时没拿到视频, 已判失败并清理'
                   % (platform_short(platform), ent.get('account_name'),
                      ent.get('rh_task_id') or '-'))
    except Exception as e:  # noqa: BLE001
        log_fn('在途任务超时清扫失败(忽略): %s' % e)
    account, why = guard.pick_account(accounts, str(params.get('rb_account') or ''),
                                   platform=platform)
    if not account:
        raise RuntimeError(why or ('%s 没有能用的账号(都被封了/都在跑别的任务/今天已经跑满)'
                                   % PLATFORM_CN.get(platform, platform)))
    account_name = str(account.get('account_name') or '')
    token = str(account.get('token') or '')
    if not token:
        raise RuntimeError('账号 %s 没有登录态, 请重新登录' % account_name)
    # 单账号单任务: 占号(多账号可以并发, 各自独立)
    if not guard.acquire(account_name, int(task.get('id') or 0)):
        raise RuntimeError('账号 %s 正在跑其它任务(单账号同时只能跑一个任务)'
                           % account_name)
    ok = False
    try:
        res = _run_with_account(task, api, on_progress, save_params,
                                platform, token, params, account, account_name,
                                accounts)
        ok = True
        return res
    finally:
        # 失败收尾: 把 RH 上那条任务删掉。
        #   RH 每个号只留 ~10 条任务历史, 留着迟早撞 CREATE_MAX_TASKS_LIMIT 建不了单;
        #   客户要求「任何场景失败的时候也去删掉任务」。
        if not ok:
            try:
                ent = guard.inflight_of(account_name)
                rh_task_id = str(ent.get('rh_task_id') or params.get('_rb_task_id') or '')
                if rh_task_id:
                    _drop_rh_task(RhClient(platform, token), rh_task_id, task,
                                  '失败收尾')
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 失败收尾删 RH 任务失败(忽略): %s'
                       % (task.get('id'), e))
        guard.release(account_name)
        guard.clear_inflight(account_name)


def _run_with_account(task, api, on_progress, save_params, platform, token,
                      params, account, account_name, accounts=None):
    # 已选定账号后的执行主体(原来 run() 里选号之后的那段)
    label = 'RB工作流'
    # 2026-12-18: 回写「这条任务实际用了哪个号」→ 任务列表的「账号」列。
    #   自动选号时前端拿不到, 只能由引擎跑起来后写进任务 params。
    try:
        _write_account_used(task, save_params, account_name)
        log_fn('[RB平台]%s 任务 #%s 使用账号: %s'
               % (platform_short(platform), task.get('id'), account_name))
    except Exception as e:  # noqa: BLE001 回写失败不影响出片
        log_fn('任务账号回写失败(忽略): %s' % e)

    # 爱思/Vidu 走各自平台客户端, 不吃 RH 的 SKU 模型配置
    if platform in ('aisi', 'vidu'):
        return _run_pavo_or_vidu(task, api, on_progress, platform, token, params,
                                account, save_params)

    # 2026-12-14: H3 三档预设(极速生成/文戏/武戏) —— 本地工作流图, 不用后台模型配置
    if str(params.get('rb_preset') or '').strip():
        return _run_h3_preset(task, api, on_progress, platform, token, params,
                              account, save_params)

    # 网页通道(原版同款): 后台配了 workflow_id 就走「导入/复制的工作流 + 网页内部接口」
    #   ① 复制/解析工作流(归属当前账号) ② getContent 还原 ComfyUI prompt
    #   ③ 按 class_type 识别槽位填参 ④ POST /task/connect + /task/create
    #   ⑤ POST /task/list 轮询 + /api/output/v2/history 取片
    # 计费走「活动积分」(每日赠送那桶) —— 官方 OpenAPI 明确禁止vip积分(821),
    # 只有网页通道能用vip积分, 这就是"免积分工作流"的入口。
    # 网页通道: 优先用「本账号已导入的工作流」, 没有就**自动导入**(客户新号免手动)
    model_id = str(params.get('rb_model_id') or '')
    workflow_id = _local_workflow_id(api, platform, account_name, model_id)
    if not workflow_id:
        workflow_id = _auto_import_workflow(api, platform, token, account_name,
                                            model_id, params)
    if not workflow_id:
        workflow_id = str(model_workflow_id(api, platform) or '')
    if workflow_id:
        return _run_web_workflow(task, api, on_progress, platform, token, params,
                                 account, workflow_id, save_params)

    # ── 2. 取模型配置(服务器下发) ──
    models_resp = api.request('rb/models', {'platform': platform}, auth=True, timeout=30)
    models = (models_resp or {}).get('models') or []
    model = _pick_model(models, params.get('rb_model_id'), params.get('rb_sku'))
    if not model:
        raise RuntimeError('模型配置不存在或已下架, 请重新获取配置')
    sku_id = str(model.get('sku_id') or model.get('skuId') or '')
    binding_id = str(model.get('binding_id') or model.get('bindingId') or '')
    category = str(model.get('category') or 'VIDEO')
    if not sku_id or not binding_id:
        raise RuntimeError('模型配置缺少 skuId/bindingId')
    log_fn('任务 #%s 使用模型: %s(sku=%s binding=%s)'
           % (task['id'], model.get('name'), sku_id, binding_id))

    client = RhClient(platform, token)

    # ── 3. 断点续查(上次已提交过) ──
    task_id = str(params.get('_rb_task_id') or '').strip()
    if task_id:
        log_fn('任务 #%s 断点续查: task_id=%s' % (task['id'], task_id))
        on_progress('恢复上次任务, 查询生成状态…')
    else:
        # 3.1 上传参考素材(拿到 RH 文件名)
        uploaded = {}
        api_key = ''
        try:
            api_key = client.api_key()
        except RbError as e:
            log_fn('任务 #%s API KEY 获取失败(无素材时不影响): %s' % (task['id'], e))
        ref_files = []
        for kind in ('ref_images', 'ref_audios', 'ref_videos'):
            for path in (params.get(kind) or []):
                path = str(path or '').strip()
                if not path or not os.path.isfile(path):
                    continue
                if os.path.getsize(path) > REF_MAX_BYTES:
                    raise RuntimeError('参考素材超过 %dMB: %s'
                                       % (REF_MAX_BYTES // 1048576, os.path.basename(path)))
                ref_files.append((kind, path))
        if ref_files and not api_key:
            raise RuntimeError('有参考素材但拿不到 API KEY, 无法上传')
        for index, (kind, path) in enumerate(ref_files):
            on_progress('上传素材 %d/%d…' % (index + 1, len(ref_files)))
            name = client.upload(api_key, path)
            uploaded.setdefault(kind, []).append(name)
        # 3.2 费用预检 + 提交
        fields = _rh_fields(client, model)
        if not fields:
            fields = _norm_fields((model.get('fields') or []))
        model_params = _model_params({'fields': fields}, params.get('rb_params') or {}, {})
        # 参考素材按顺序塞进 refImageN/refAudioN/refVideoN/firstFrameUrl/lastFrameUrl
        _apply_refs(model_params, {'fields': fields}, uploaded)
        on_progress('提交 %s 任务…' % label)

        # 积分不足 → 自动换下一个号(原版只在爱思有换号逻辑, RH 靠远端租号;
        # 这里我们自己补: 客户自带多个号时轮换着跑)
        prepare_token = fee = request = None
        quota_errors = []
        for account_row in accounts:
            try:
                prepare_token, fee, request = client.prepare(
                    sku_id, binding_id, category or CATEGORY_ID.get(platform, 'VIDEO'), model_params)
                break
            except RbError as e:
                msg = str(e)
                quota_errors.append('%s: %s' % (account_row.get('account_name'), msg))
                if '积分不足' in msg or '额度不足' in msg or '余额' in msg:
                    log_fn('任务 #%s 账号 %s 额度不足, 换下一个号'
                           % (task['id'], account_row.get('account_name')))
                    # 顺手领每日vip积分(原版 414 分支同逻辑), 再试这个号
                    try:
                        if client.claim_daily_gift():
                            prepare_token, fee, request = client.prepare(
                                sku_id, binding_id,
                                category or CATEGORY_ID.get(platform, 'VIDEO'), model_params)
                            break
                    except RbError as e2:
                        quota_errors.append('%s(领积分后): %s' % (account_row.get('account_name'), e2))
                    continue
                raise RuntimeError('%s 提交准备失败: %s' % (label, msg))
        if not prepare_token:
            # 额度不足: 把每个号的余额都报出来, 方便客户知道该换号/该充什么
            balances = []
            for account_row in accounts:
                try:
                    probe = RhClient(platform, str(account_row.get('token') or ''))
                    st = probe.pool_status()
                    balances.append('%s(积分%.0f/vip视频%s)'
                                    % (account_row.get('account_name'),
                                       float((st.get('points') or {}).get('balance_point') or 0),
                                       (st.get('free_video') or {}).get('remaining', '?')))
                except Exception:  # noqa: BLE001
                    balances.append('%s(未知)' % account_row.get('account_name'))
            raise RuntimeError('%s 所有账号额度不足: %s | 各号余额: %s'
                               % (label, ' | '.join(quota_errors)[:240],
                                  ', '.join(balances)[:200]))
        if fee and fee.get('passed') is False:
            raise RuntimeError('%s 额度不足: %s'
                               % (label, fee.get('insufficient_type')
                                  or fee.get('insufficientType') or '未知'))
        log_fn('任务 #%s 费用预检: free=%s welfareFree=%s 剩余vip=%s 需算力=%s'
               % (task['id'], fee.get('free'), fee.get('welfareFree'),
                  fee.get('freeQuotaRemaining'), fee.get('requiredRhAmount')))
        try:
            task_info = client.commit(prepare_token, request)
        except RbError as e:
            raise RuntimeError('%s 提交失败: %s' % (label, e))
        task_id = task_info['task_id']
        log_fn('任务 #%s 已提交: task_id=%s vip=%s 扣算力=%s'
               % (task['id'], task_id, task_info.get('is_free'), task_info.get('rh_amount')))
        # 登记在途任务(还没拿到视频就算进行中, 超过 1 小时判失败)
        _mark_inflight(str((account or {}).get('account_name') or ''), task_id,
                       task, save_params, label)
        # ★ 建单成功 → 只记「今日建单次数」(当日次数改成拿到成片才计)
        _note_submit_once(account, platform, task_id)

    # ── 4. 轮询到终态 ──
    t0 = time.time()
    url = ''
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('%s 任务超时(>%d 分钟), 可稍后在后台日志查看'
                               % (label, POLL_MAX_WAIT_S // 60))
        time.sleep(POLL_INTERVAL_S)
        on_progress('%s 生成中… 已等待 %d 秒' % (label, int(time.time() - t0)))
        try:
            record = client.task_detail(task_id)
        except RbError as e:
            log_fn('任务 #%s 轮询异常(继续): %s' % (task['id'], e))
            continue
        status = str(record.get('task_status') or record.get('taskStatus') or '')
        if status.upper() in ('SUCCESS', 'COMPLETED', 'FINISHED', 'DONE'):
            url = client.output_video(record)
            if url:
                break
            raise RuntimeError('%s 任务成功但未返回成片地址' % label)
        if status.upper() in ('FAILED', 'FAILURE', 'ERROR', 'CANCELLED', 'ABORT'):
            raise RuntimeError('%s 任务失败: %s'
                               % (label, record.get('task_result_desc')
                                  or record.get('taskResultDesc') or status))

    # ── 5. 下载到本机 ──
    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    if not os.path.isdir(dest_dir):
        os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(url.split('?')[0]) or ('rb_%s.mp4' % task['id'])
    final = os.path.join(dest_dir, name)
    local, size = download_file(url, final, DL_TIMEOUT_S)
    log_fn('任务 #%s 成片已下载: %s (%.1fMB)' % (task['id'], local, size / 1048576.0))
    # ★ 拿到成片 → 当日次数 +1(2026-12-23 客户口径: 跑失败的不占次数)
    _count_task_once(api, account, platform, task['id'])
    # 拿到视频 → 把 RH 上那条任务删掉(RH 每号只留 ~10 条历史, 留着建不了单)
    _drop_rh_task(client, task_id, task, '已拿到成片')
    return {'ok': True, 'type': 'ai_rb', 'files': [local], 'files_wm': [],
            'videos': [url], 'model': model.get('name') or '',
            'rb_task_id': task_id, 'lastText': 'RB工作流 · %s' % (model.get('name') or '')}


def _apply_refs(model_params, model, uploaded):
    """把上传好的素材按字段顺序塞进提交参数。"""
    groups = (('ref_images', ('refImage1', 'refImage2', 'refImage3', 'refImage4', 'refImage5',
                              'refImage6', 'refImage7', 'refImage8', 'refImage9')),
              ('ref_audios', ('refAudio1', 'refAudio2', 'refAudio3', 'refVideoAudio1', 'refVideoAudio2')),
              ('ref_videos', ('refVideo1', 'refVideo2', 'refVideo3')))
    fields = {f.get('mappedApiParamKey') or f.get('field_key'): f
              for f in (model or {}).get('fields') or []}
    for kind, names in groups:
        names_in_model = [n for n in names if n in fields]
        files = uploaded.get(kind) or []
        for index, name in enumerate(names_in_model):
            if index < len(files):
                model_params[name] = files[index]
    # 首尾帧(图生视频): 第一张/最后一张
    images = uploaded.get('ref_images') or []
    if 'firstFrameUrl' in fields and images:
        model_params['firstFrameUrl'] = images[0]
    if 'lastFrameUrl' in fields and len(images) > 1:
        model_params['lastFrameUrl'] = images[-1]
    return model_params


def _run_pavo_or_vidu(task, api, on_progress, platform, token, params, account,
                     save_params=None):
    """爱思(Pavo) / Vidu 通道(1:1 移植原版 PavoClient / ViduClient)。"""
    from .. import rb_client as rc
    label = '爱思' if platform == 'aisi' else 'Vidu'
    prompt = str((params.get('rb_params') or {}).get('prompt') or task.get('prompt') or '').strip()
    if not prompt:
        raise RuntimeError('请输入提示词')
    ref_images = [str(p) for p in (params.get('ref_images') or []) if str(p or '').strip()]
    ref_audios = [str(p) for p in (params.get('ref_audios') or []) if str(p or '').strip()]

    if platform == 'aisi':
        client = rc.PavoClient(token, str(account.get('cookie') or ''))
        uploaded = []
        for index, path in enumerate(ref_images[:5]):
            on_progress('上传素材 %d/%d…' % (index + 1, min(len(ref_images), 5)))
            uploaded.append(client.upload_file(path))
        on_progress('提交 %s 任务…' % label)
        result = client.generate(
            prompt, images=uploaded,
            ratio=str((params.get('rb_params') or {}).get('ratio') or '9:16'),
            resolution=str((params.get('rb_params') or {}).get('resolution') or '720P'),
            model=str((params.get('rb_params') or {}).get('model') or 'agnes-video-new-flash'),
            on_event=lambda ev: on_progress('%s 生成中…' % label))
        url = result.get('video') or ''
        if not url:
            raise RuntimeError('%s 未返回成片链接' % label)
    else:
        client = rc.ViduClient(token, str(account.get('cookie') or ''))
        images = []
        for index, path in enumerate(ref_images[:rc.VIDU_MAX_IMAGES]):
            on_progress('上传参考图 %d/%d…' % (index + 1, min(len(ref_images), rc.VIDU_MAX_IMAGES)))
            images.append(client.upload_file(path))
        audios = []
        for index, path in enumerate(ref_audios[:rc.VIDU_MAX_AUDIOS]):
            on_progress('上传参考音频 %d/%d…' % (index + 1, min(len(ref_audios), rc.VIDU_MAX_AUDIOS)))
            audios.append(client.upload_file(path))
        on_progress('提交 %s 任务…' % label)
        task = client.submit(prompt, images=images, audios=audios,
                             params=params.get('rb_params') or {})
        task_id = task['task_id']
        if save_params:
            try:
                save_params(task['id'], {'_rb_task_id': task_id})
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s 提交状态落库失败: %s' % (task['id'], e))
        url = client.wait_video(task_id, on_progress=on_progress)
        try:
            client.delete_task(task_id)
        except Exception:  # noqa: BLE001
            pass

    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    if not os.path.isdir(dest_dir):
        os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(url.split('?')[0]) or ('%s_%s.mp4' % (platform, task['id']))
    local, size = rc.download_file(url, os.path.join(dest_dir, name))
    log_fn('任务 #%s 成片已下载: %s (%.1fMB)' % (task['id'], local, size / 1048576.0))
    return {'ok': True, 'type': 'ai_rb', 'files': [local], 'files_wm': [],
            'videos': [url], 'model': label, 'lastText': '%s · %s' % (label, name)}


def ensure_token(account, token: str, on_progress=None, platform: str = 'rh_cn'):
    """保证拿到一个**没过期**的 access token。

    浏览器登录会一起抓到 Rh-Refreshtoken; access token 快过期时用刷新令牌换新的,
    客户不用反复登录。刷新不了就明确报"登录态过期, 请重新登录"。
    """
    from ..rb_client import RhClient, RbError
    token = str(token or '')
    if not token:
        raise RuntimeError('账号 %s 没有登录态, 请重新登录' % (account or {}).get('account_name'))
    client = RhClient(platform, token, team_id=str((account or {}).get('team_id') or ''))
    left = client.session_expires_in(token)
    if left >= 0 and left > 600:          # 还早得很, 不用刷
        return token, client
    refresh = str((account or {}).get('refresh_token') or '')
    if not refresh:
        if left >= 0 and left > 0:
            return token, client
        raise RuntimeError('账号 %s 登录态已过期, 请用「浏览器登录」重新登录'
                           % (account or {}).get('account_name'))
    if on_progress:
        on_progress('登录态即将过期, 自动续期…')
    try:
        fresh = client.refresh_session(refresh)
    except RbError as e:
        raise RuntimeError('登录态续期失败(%s), 请用「浏览器登录」重新登录' % e)
    new_token = str(fresh.get('token') or '')
    if not new_token:
        raise RuntimeError('登录态续期未返回新 token, 请重新登录')
    # 续期结果写回本机账号池
    try:
        from .. import rb_store as rb_store_mod
        row = dict(account or {})
        row['token'] = new_token
        if fresh.get('refresh_token'):
            row['refresh_token'] = fresh['refresh_token']
        row['expires_at'] = fresh.get('expires_at') or ''
        row['status'] = 'idle'
        rb_store_mod.upsert(row)
    except Exception as e:  # noqa: BLE001
        log_fn('续期结果写回账号池失败(忽略): %s' % e)
    log_fn('账号 %s 登录态已续期' % (account or {}).get('account_name'))
    return new_token, RhClient(platform, new_token, team_id=str((account or {}).get('team_id') or ''))


def model_workflow_id(api, platform):
    """从服务器模型配置里取该平台第一个配了 workflow_id 的模型。"""
    try:
        models = (api.request('rb/models', {'platform': platform}, auth=True, timeout=30)
                  or {}).get('models') or []
    except Exception:  # noqa: BLE001
        return ''
    for model in models:
        if str(model.get('workflow_id') or '').strip():
            return str(model['workflow_id']).strip()
    return ''


def _run_web_workflow(task, api, on_progress, platform, token, params, account,
                      workflow_id, save_params=None, prompt_override=None,
                      graph_override=None, task_id_override=''):
    """网页通道(外壳): 负责收尾 —— 成功/失败都把 RH 上那条任务删掉。

    RH 每个号只留 ~10 条任务历史, 留着迟早撞 CREATE_MAX_TASKS_LIMIT 建不了单。
    所以这条通道不管成没成, 最后都要把 task_id 那条任务清掉。
    """
    box = {'task_id': str(task_id_override or ''), 'client': None}
    try:
        return _run_web_workflow_body(task, api, on_progress, platform, token, params,
                                      account, workflow_id, save_params,
                                      prompt_override, graph_override,
                                      task_id_override, box=box)
    finally:
        try:
            _drop_rh_task(box.get('client'), str(box.get('task_id') or ''),
                          task, '网页通道收尾')
        except Exception:  # noqa: BLE001 清理失败不影响出片
            pass


def _run_web_workflow_body(task, api, on_progress, platform, token, params, account,
                           workflow_id, save_params=None, prompt_override=None,
                           graph_override=None, task_id_override='', box=None):
    """网页通道: 自己导入/复制的工作流 + 网页内部接口(原版同款)。

    prompt_override: 本地已经拼好的 prompt(H3 三档预设走这条) —— 不再从工作流内容还原,
                     工作流是自己导入到本账号的, 也不需要再 copy 一份。
    """
    import uuid
    from ..rb_client import RhClient, RbError, download_file
    from ..rb_workflow import apply_params, workflow_to_prompt
    from .. import paths

    box = box if box is not None else {}
    label = 'RB工作流(网页版)'
    # 登录态可能过期(浏览器登录抓的是短期 JWT) → 提交前先续期
    token, client = ensure_token(account, token, on_progress, platform)
    box['client'] = client
    task_id = str(params.get('_rb_task_id') or '').strip()
    box['task_id'] = task_id

    # 额度快照: vip视频额度(freeVideo)剩几次 —— 决定这次能不能 0 分
    quota = {}
    try:
        welfare = client.welfare()
        free_video = welfare.get('free_video') or {}
        quota = {'free_video_remaining': free_video.get('remaining'),
                 'free_video_model': (free_video.get('modelNames') or [''])[0],
                 'daily_gift': (welfare.get('daily_gift') or {}).get('amount')}
        if free_video.get('remaining'):
            log_fn('任务 #%s 账号 %s 还有 %s 次vip视频额度(可用 RH 权重模型吃额度 → 0 积分)'
                   % (task['id'], account.get('account_name'), free_video.get('remaining')))
    except Exception as e:  # noqa: BLE001
        log_fn('任务 #%s 额度查询失败(忽略): %s' % (task['id'], e))

    graph = graph_override if graph_override is not None else {}
    prompt = prompt_override if prompt_override is not None else ''
    if not task_id:
        if prompt_override is not None:
            # 本地拼好的 prompt(H3 预设): 直接建单
            prompt = prompt_override
            graph = graph_override if graph_override is not None else {}
            resolved = str(workflow_id)
        else:
            # ① 工作流必须归属当前账号(没归属就 copy 一份)
            try:
                resolved = client.resolve_workflow(workflow_id,
                                                   str(params.get('rb_user_id') or ''))
            except RbError:
                resolved = workflow_id
            on_progress('读取工作流…')
            try:
                content = client.get_workflow_content(resolved)
            except RbError as e:
                raise RuntimeError('%s 读取工作流失败: %s' % (label, e))
            raw = content.get('workflowContent')
            graph = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(graph, dict):
                graph = {}
            prompt = workflow_to_prompt(graph)
            if not prompt:
                raise RuntimeError('%s 工作流没有可提交的任务内容' % label)
            # ② 参考素材先上传(网页通道也是 /task/openapi/upload)
            uploaded = {}
            api_key = ''
            try:
                api_key = client.api_key()
            except RbError:
                pass
            if api_key:
                for index, path in enumerate(params.get('ref_images') or []):
                    path = str(path or '').strip()
                    if path and os.path.isfile(path):
                        on_progress('上传素材 %d/%d…' % (index + 1, len(params['ref_images'])))
                        uploaded.setdefault('images', []).append(client.upload(api_key, path))
            # ③ 按 class_type 识别槽位填参
            rb_params = dict(params.get('rb_params') or {})
            # 提示词里自动补 @image1 / @audio1(工作流默认文案就是按这个引用的)
            text = str(rb_params.get('prompt') or '')
            if text and ('@image1' in text or '@audio1' in text):
                if uploaded.get('images'):
                    text = text.replace('@image1', '@image1(图)')
                rb_params['prompt'] = text
            apply_params(prompt, rb_params, uploaded)
        # ④ 工作流内容先「存」进 RH(厂商同款: setContent → getContent → create)
        #    不存这一步, RH 会回 WORKFLOW_NOT_SAVED_OR_NOT_RUNNING
        #    (2026-12-15 客户机实测: 只 upload 文件 → 建单被拒 6 次)
        if graph:
            try:
                client.save_workflow_content(resolved, graph, prompt)
                client.read_workflow_content(resolved)
                log_fn('任务 #%s 工作流已保存到 RH(编号 %s)' % (task['id'], resolved))
            except RbError as e:
                if 'NOT_FOUND' not in str(e).upper():
                    raise RuntimeError('%s 保存工作流内容失败: %s' % (label, e))
                # 缓存的工作流编号在 RH 上已经失效(删过/换号) → 重新建一个再存
                log_fn('任务 #%s 工作流 %s 在 RH 上已失效, 重新建一个' % (task['id'], resolved))
                resolved = client.create_workflow(label)
                client.save_workflow_content(resolved, graph, prompt)
                client.read_workflow_content(resolved)
                log_fn('任务 #%s 新建工作流并保存成功(编号 %s)' % (task['id'], resolved))
        else:
            log_fn('任务 #%s 没拿到工作流图, 跳过保存步骤' % task['id'])
        # ⑤ 建单前清掉这个号上的旧任务(RH 报 423 CREATE_MAX_TASKS_LIMIT)
        #   RH 每号只留 ~10 条: ① 卡死超过 1 小时还在跑的 → cancel + delete
        #                        ② 已终态的历史 → 只留最近 3 条, 其余 delete
        try:
            swept = client.purge_account_tasks(3600, 3)
            if swept.get('stale') or swept.get('removed'):
                log_fn('任务 #%s 建单前清理: 删掉卡死任务 %d 条, 历史任务 %d 条'
                       % (task['id'], swept.get('stale'), swept.get('removed')))
        except Exception as e:  # noqa: BLE001
            log_fn('清理旧任务失败(忽略): %s' % e)
        # ⑤ 网页内部接口建单
        client_id = uuid.uuid4().hex
        status, connected = client.post('/task/connect',
                                        {'workflowId': resolved, 'clientId': client_id})
        client_id = str(_resp(connected, ('clientId', 'client_id')) or client_id)
        # 2026-12-15 实测(真实 RH 账号): promptContent 必须是**信封**
        #   {client_id, prompt, extra_data:{extra_pnginfo:{workflow}}, number:0}
        # 发裸 prompt → RH 回 803 "prompt is null" → 建单被拒(之前一直查不到原因)。
        envelope = {
            'client_id': client_id,
            'prompt': prompt,
            'extra_data': {'extra_pnginfo': {'workflow': graph or {}}},
            'number': 0,
        }
        body = {'workflowId': resolved, 'prompt': prompt,
                'promptContent': json.dumps(envelope, ensure_ascii=False),
                'clientId': client_id,
                'instanceType': str((params.get('rb_params') or {}).get('instance_type')
                                    or 'plus'),
                'usePersonalQueue': False}
        # 建单: ① 刚导入的工作流异步落库未就绪(810) → 等一下重试
        #       ② 积分不足(414) → 领每日积分 → 换下一个号继续
        task_id = str(task_id_override or '').strip()
        box['task_id'] = task_id
        quota_msgs = []
        # ★ 厂商同款建单: POST /task/openapi/create + nodeInfoList
        #   (参数按节点 id + 控件名写进"已保存的工作流" → 图被剪也不影响参数生效 ✓;
        #    而且这是**另一套额度池** → 不撞网页那条的 423 建单上限 ✓)
        # OpenAPI 那条**只能用付费积分**(RH 原话: vip积分不可用于 API 调用) → 有付费余额才试
        try:
            _snap = client.free_snapshot()
            _paid = float(_snap.get('paid_point') or 0)
        except Exception:
            _paid = 0.0
        if not task_id and graph and _paid > 0:
            try:
                from .. import rb_h3 as _rb_h3
                _slots = _rb_h3.find_slots(graph)
                _list = _rb_h3.build_node_info_list(graph, '', None, None, None, None, _slots)
                if _list:
                    task_id = client.create_task_openapi(resolved, _list)
                    log_fn('任务 #%s OpenAPI 建单 task_id=%s(参数 %d 项)'
                           % (task['id'], task_id, len(_list)))
            except Exception as e:  # noqa: BLE001
                log_fn('任务 #%s OpenAPI 建单失败(%r), 改用网页建单' % (task['id'], e))
        elif not task_id and graph:
            log_fn('任务 #%s 走网页建单(vip积分不能用 OpenAPI: RH 明确vip积分不可用于 API 调用)' % task['id'])
        for attempt in range(1, 7):
            if task_id:
                break
            status, result = client.request(
                'POST', '/task/create', body,
                {'Referer': client.origin + '/zh-cn/workflow/' + resolved,
                 'x-rh-funnel-scene': 'workflow_run'}, raw=True, timeout=60)
            task_id = str(_resp(result, ('taskId', 'task_id')) or '')
            if task_id:
                break
            code = str(result.get('code', '0'))
            msg = str(result.get('msg') or '')
            if code == '423':
                # 账号有任务堆着(僵尸任务没清) → 达到建单上限。
                # 厂商那套是"每个账号一个网页会话 + 页面里管任务", 不会堆; 我们先把卡住的取消掉。
                stale = client.running_tasks()
                log_fn('任务 #%s 建单被拒(code=423 CREATE_MAX_TASKS_LIMIT): '
                       '**RH 侧**限制(这个号今天建单/在跑的任务到上限了), 不是我们程序拒的; '
                       '在跑的 %d 个, 先清掉再试' % (task['id'], len(stale)))
                for item in stale:
                    if item.get('task_id') and client.cancel_task(item['task_id']):
                        log_fn('任务 #%s 已取消卡住的 RH 任务 %s' % (task['id'], item['task_id']))
                if attempt < 6:
                    # 可能是速率限制 → 等久一点再试(30s/60s/…)
                    wait = min(120, 20 * attempt)
                    log_fn('任务 #%s %ds 后重试建单(423)' % (task['id'], wait))
                    time.sleep(wait)
                    continue
            if code == '810' and attempt < 6:
                log_fn('任务 #%s 工作流尚未就绪(%s), %ds 后重试(%d/6)'
                       % (task['id'], msg, 6, attempt))
                if 'WORKFLOW_NOT_SAVED' in str(msg):
                    log_fn('任务 #%s 提示: RH 说工作流没保存好 —— 已改为先 setContent 保存再建单'
                           % task['id'])
                time.sleep(6)
                continue
            if code == '414' and 'POWER_VALUE' in msg.upper():
                # 算力/积分不足: 领每日vip积分, 再试; 还不行就换号
                quota_msgs.append('%s: %s' % (account.get('account_name'), msg))
                try:
                    if client.claim_daily_gift():
                        log_fn('任务 #%s 已领取每日vip积分, 重试建单' % task['id'])
                        time.sleep(2)
                        continue
                except Exception as e:  # noqa: BLE001
                    log_fn('任务 #%s 领取每日积分失败: %s' % (task['id'], e))
                break
            raise RuntimeError('%s 建单失败(code=%s): %s'
                               % (label, code, msg or result.get('message') or '无返回'))
        if not task_id:
            raise RuntimeError('%s 账号额度不足: %s'
                               % (label, ' | '.join(quota_msgs)[:240]))
        log_fn('任务 #%s 网页通道已提交: task_id=%s' % (task['id'], task_id))
        log_fn('[RB退分] 任务 #%s 已建单 task_id=%s(退积分链生效时任务会判失败, 属正常)' % (task['id'], task_id))
        box['task_id'] = task_id
        # 登记在途任务(还没拿到视频就算进行中, 超过 1 小时判失败)
        _mark_inflight(str((account or {}).get('account_name') or ''), task_id,
                       task, save_params, label)
        # ★ 建单成功 → 只记「今日建单次数」(当日次数改成拿到成片才计)
        _note_submit_once(account, platform, task_id)

    # ⑤ 轮询(网页通道用 /task/list) + 回传取片
    before = None
    try:
        before = client.point_snapshot()
    except Exception:  # noqa: BLE001
        pass
    t0 = time.time()
    url = ''
    raw_bytes = b''
    refunded = False
    while True:
        if time.time() - t0 > POLL_MAX_WAIT_S:
            raise RuntimeError('%s 任务超时' % label)
        time.sleep(POLL_INTERVAL_S)
        on_progress('%s 生成中… 已等待 %d 秒' % (label, int(time.time() - t0)))
        status, result = client.post('/task/list',
                                     {'taskId': task_id, 'page': 1, 'pageSize': 20})
        records = ((result.get('data') or {}).get('records') or [])
        record = records[0] if records else {}
        state = str(record.get('taskStatus') or '')
        if state.upper() in ('SUCCESS', 'COMPLETED', 'FINISHED', 'DONE'):
            url = _wait_output(client, task_id, _output_kinds(params), on_progress=on_progress)
            if url:
                break
            raise RuntimeError('%s 任务成功但未取到成片' % label)
        if state.upper() in ('FAILED', 'FAILURE', 'CANCELLED', 'ABORT'):
            # H3 三档工作流末尾那条「故意报错」链就是让任务失败的(为了退积分)——
            # 产物已经在前面的节点存好了, 这里当成功处理, 别把成片丢了。
            url = _wait_output(client, task_id, _output_kinds(params), on_progress=on_progress)
            if not url:
                # 失败任务的产物不在输出历史里 → 用 ComfyUI 会话按文件名取(厂商同款)
                url = _comfy_pick_output(client, task_id, graph,
                                        (account or {}).get('identify') or '')
            if url:
                refunded = True
                log_fn('任务 #%s 故意报错触发退积分(产物已在, 按成功处理)' % task['id'])
                break
            raise RuntimeError('%s 任务失败: %s'
                               % (label, record.get('taskResultDesc') or state))

    # ⑤·5 先抢**容器里的原始文件**(没有 RH 上传时盖的「RunningHub AI生成」水印)。
    #     必须趁容器还活着取(任务刚结束那几秒), 晚了容器就被回收。
    if not raw_bytes:
        try:
            rec = client.output_record(task_id)
            name = str((rec or {}).get('outputName') or '')
            if not name:
                # 真机实测: outputName 是 null → 从 fileUrl 的 basename 取
                fu = str((rec or {}).get('fileUrl') or '') or url
                name = os.path.basename(fu.split('?')[0]) if fu else ''
            if name:
                raw_bytes = client.raw_output(task_id, name)
                if raw_bytes:
                    log_fn('任务 #%s 取到容器原始文件(无水印): %s (%d bytes)'
                           % (task['id'], name, len(raw_bytes)))
        except Exception as e:  # noqa: BLE001 取原始文件失败不影响出片
            log_fn('任务 #%s 取容器原始文件失败(退回带水印的 TOS 件): %s' % (task['id'], e))

    # ⑥ 积分回流检测(这是"积分循环"的关键观测点)
    used = None
    try:
        after = client.point_snapshot()
        used = round(float((before or {}).get('balance') or 0)
                     - float(after.get('balance') or 0), 2)
        # 注意别叫 refunded —— 上面那个是布尔标记(是不是故意报错退分), 这里用别的名
        refund_records = [r for r in (after.get('gained') or [])
                          if str(r.get('sourceType') or '').upper() in ('REFUND', 'TASK_CANCELLED')]
        log_fn('任务 #%s 积分: 扣了 %s, 退款记录 %d 条' % (task['id'], used, len(refund_records)))
        for rec in refund_records[:3]:
            log_fn('   退款: %s %s分' % (rec.get('sourceTypeDesc'), rec.get('amountPoint')))
    except Exception as e:  # noqa: BLE001
        log_fn('积分快照对比失败(不影响出片): %s' % e)
    _log_refund(task, account, (before or {}).get('balance'), (after or {}).get('balance'),
                url, refunded, used)
    log_fn('[RB诊断]%s 任务 #%s 终局: %s | 退积分=%s | 本次扣分=%s | 产物=%s'
           % (platform_short(platform), task['id'],
              '失败(产物已取回, 按成功处理)' if refunded else '成功',
              '是' if refunded else '否',
              ('%.2f' % used) if used is not None else '?',
              (url or '')[:120]))

    on_progress('出片完成, 下载到本机…')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    if not os.path.isdir(dest_dir):
        os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(url.split('?')[0]) or ('rb_%s.mp4' % task['id'])
    if raw_bytes:
        # 容器原始文件(无水印) —— 直接落盘, 不走 RH 的带水印件
        local = os.path.join(dest_dir, name)
        with open(local, 'wb') as fh:
            fh.write(raw_bytes)
        size = len(raw_bytes)
        log_fn('任务 #%s 用的是无水印原始文件: %s (%.1fMB)'
               % (task['id'], local, size / 1048576.0))
    else:
        local, size = download_file(url, os.path.join(dest_dir, name))
    log_fn('任务 #%s 成片已下载: %s (%.1fMB)' % (task['id'], local, size / 1048576.0))
    # ★ 拿到成片 → 当日次数 +1(2026-12-23 客户口径: 跑失败的不占次数)
    _count_task_once(api, account, platform, task['id'])
    is_img = not name.lower().endswith('.mp4')
    return {'ok': True, 'type': 'ai_rb', 'files': [local], 'files_wm': [],
            'videos': [] if is_img else [url], 'images': [url] if is_img else [],
            'model': '网页版工作流',
            'rb_task_id': task_id, 'quota': quota,
            'lastText': 'RB工作流(网页版) · %s%s' % (name,
                (' · vip额度剩 %s' % quota['free_video_remaining']) if quota.get('free_video_remaining') else '')}


def _run_web_browser(task, api, on_progress, platform, token, params, account,
                     save_params=None, client=None):
    """浏览器同构跑法(厂商同款): 在 RH 网页端的 ComfyUI 实例里跑, 再从同一实例取原件。

    为什么非走浏览器不可: RH 每个任务跑在独立 ComfyUI 实例上, 纯 HTTP 的 /view 一律 404;
    只有浏览器会话能碰到那个容器 → 也只有这样才拿得到**没有「RunningHub AI生成」水印**的原件。
    浏览器扛不住(内存/渲染)时返回 None, 调用方退回 API 通道。
    """
    try:
        from .. import rb_web_run
    except Exception as e:  # noqa: BLE001
        log_fn('浏览器通道不可用: %r' % (e,))
        return None
    try:
        return rb_web_run.run_task(
            platform, token, params, on_progress=on_progress, log=log_fn, client=client,
            cookie=str((account or {}).get('cookie') or ''),
            # 2026-12-18: profile 按账号隔离(多账号并发时各自独立, 不串 cookie)
            account_name=str((account or {}).get('account_name') or ''))
    except Exception as e:  # noqa: BLE001
        log_fn('浏览器通道失败(退回 API 通道): %r' % (e,))
        return None


def _run_h3_preset(task, api, on_progress, platform, token, params, account,
                   save_params=None, client=None):
    """H3 三档预设(极速生成 / 文戏 / 武戏): 本地工作流图 → 导入 RH 账号 → 网页通道建单。

    1:1 对齐「光影AI」H3 画布: 档位选的是哪张 ComfyUI 图, 参考素材按槽位顺序填,
    没用到的素材位整条剪掉(留着 "None" 会报「图片不存在」)。
    """
    import json as _json
    from .. import rb_h3
    from .. import rb_store as rb_store_mod
    from ..rb_client import RhClient, RbError

    key = str(params.get('rb_preset') or '').strip()
    preset = rb_h3.PRESETS.get(key)
    if preset is None:
        raise RuntimeError('未知的 H3 档位: %s' % key)
    label = preset['name']
    rb_params = dict(params.get('rb_params') or {})

    if client is None:
        token, client = ensure_token(account, token, on_progress, platform)

    log_fn('[RB诊断]%s 任务 #%s 档位=%s 时长=%s 画幅=%s 清晰度=%s 提示词=%d字 '
           '素材(图%d/视%d/音%d) 账号=%s'
           % (platform_short(platform), task['id'], label,
              rb_params.get('duration'), rb_params.get('aspectRatio'),
              rb_params.get('quality'), len(str(rb_params.get('prompt') or '')),
              len(params.get('ref_images') or []), len(params.get('ref_videos') or []),
              len(params.get('ref_audios') or []), (account or {}).get('account_name')))

    # ① 参考素材上传 RH(拿回文件名, 填进加载节点)
    uploaded = {'images': [], 'videos': [], 'audios': []}
    groups = (('ref_images', 'images'), ('ref_videos', 'videos'), ('ref_audios', 'audios'))
    need = [(kind, path) for kind, _ in groups
            for path in (params.get(kind) or [])
            if str(path or '').strip() and os.path.isfile(str(path).strip())]
    # ★ 预检: 提示词里的素材编号必须在(**上传之前**就拦 —— 别白传素材、别白等)
    #   (真校验在 rb_h3.build 里, 那里拿到的是 RH 上传后的真名单; 这里是提前一拍)
    pre_map = rb_h3.build_media_map({
        'images': ['x'] * len([p for k, p in need if k == 'ref_images']),
        'videos': ['x'] * len([p for k, p in need if k == 'ref_videos']),
        'audios': ['x'] * len([p for k, p in need if k == 'ref_audios']),
    })
    try:
        rb_h3.check_media_references(str(rb_params.get('prompt') or ''), pre_map)
    except rb_h3.RbContentError as e:
        raise rb_h3.RbContentError('%s: %s' % (label, e))
    if need:
        api_key = ''
        try:
            api_key = client.api_key()
        except RbError as e:
            log_fn('任务 #%s API KEY 获取失败: %s' % (task['id'], e))
        if not api_key:
            raise RuntimeError('有参考素材但拿不到 API KEY, 无法上传')
        for index, (kind, path) in enumerate(need):
            on_progress('上传素材 %d/%d…' % (index + 1, len(need)))
            bucket = {'ref_images': 'images', 'ref_videos': 'videos',
                      'ref_audios': 'audios'}[kind]
            uploaded[bucket].append(client.upload(api_key, str(path).strip()))

    if any(uploaded.values()):
        log_fn('[RB诊断]%s 任务 #%s 素材已上传 RH: 图=%s 视=%s 音=%s'
               % (platform_short(platform), task['id'], uploaded['images'],
                  uploaded['videos'], uploaded['audios']))

    # ② 本地填参数 → RH 建单用的 prompt
    duration = rb_params.get('duration')
    if duration in (None, ''):
        duration = preset['default_duration']
    duration = min(int(float(duration)), int(preset['max_duration']))
    quality = str(rb_params.get('quality') or preset['default_quality'])
    ratio = str(rb_params.get('aspectRatio') or '')
    on_progress('按「%s」拼工作流…' % label)
    try:
        # 退积分(挂哨兵)是**显式选择**, 默认不挂:
        #   挂了哨兵 → 任务判失败 → 积分原样退回 ✓, 但发布节点也不执行 →
        #   **文件不会上传到 TOS** → 成片只在实例里 → 只能靠浏览器通道取;
        #   不挂 → 任务正常成功 → 发布节点把成片传上 TOS → API 通道直接下载 ✓。
        # 退积分是**默认**(厂商同款): 挂哨兵 → 任务判失败 → 积分原样退回(0 消耗),
        # 成片由浏览器通道从 RH 实例里取。只有用户明确选"普通模式"才不挂哨兵。
        # **只做退积分**(客户 2026-12-18 明确): 挂哨兵 → 任务失败 → 积分原样退回(0 消耗) ✓
        want_refund = True
        graph, prompt = rb_h3.build(key, prompt=str(rb_params.get('prompt') or ''),
                                     duration=duration, ratio=ratio, quality=quality,
                                     media=uploaded, with_sentinel=want_refund)
    except rb_h3.RbContentError as e:
        # 内容类错误(提示词引用了不存在的素材编号) —— **不是账号的问题**:
        #   换号/重试都一样失败 → 保留类型往上抛, 上层据此不换号、不标账号健康
        raise rb_h3.RbContentError('%s: %s' % (label, e))
    except Exception as e:  # noqa: BLE001
        raise RuntimeError('%s 工作流拼装失败: %s' % (label, e))

    # ★ 扣分前的守卫: 退积分链不完整就别提交(提交了任务会成功 → 白扣积分)
    try:
        _ok, _why = rb_h3.check_refund_contract(graph)
        if not _ok:
            raise RuntimeError('%s 退积分链不完整(%s) —— 已放弃提交, 避免白扣积分' % (label, _why))
        log_fn('任务 #%s 退积分链校验通过: %s' % (task['id'], _why))
    except RuntimeError:
        raise
    except Exception as e:  # noqa: BLE001
        log_fn('任务 #%s 退积分链校验异常(%r)(忽略)' % (task['id'], e))

    log_fn('[RB诊断]%s 任务 #%s 工作流图已拼好: %d 节点 / %d 连线'
           % (platform_short(platform), task['id'], len(graph.get('nodes') or []),
              len(graph.get('links') or [])))

    # ③ 工作流导入到本账号(每个号每档只导一次, 之后复用)
    account_name = str(account.get('account_name') or '')
    store_key = 'h3_%s' % key
    workflow_id = ''
    try:
        workflow_id = str(rb_store_mod.get_workflow_id(platform, account_name, store_key) or '')
    except Exception:  # noqa: BLE001
        workflow_id = ''
    if workflow_id:
        # 缓存的工作流编号可能已经在 RH 上没了(用户删过/换号) → 存内容会 NOT_FOUND,
        # 这时重新建一个(2026-12-16 实测踩到)
        try:
            client.read_workflow_content(workflow_id)
        except Exception:  # noqa: BLE001
            log_fn('任务 #%s 缓存的工作流 %s 在 RH 上已失效, 重新建一个'
                   % (task['id'], workflow_id))
            workflow_id = ''
    if not workflow_id:
        on_progress('导入工作流到 RH 账号…')
        try:
            # 厂商同款: create 拿编号(内容在建单前 setContent 存进去)
            workflow_id = client.create_workflow(label)
        except RbError as e:
            raise RuntimeError('%s 工作流导入失败: %s' % (label, e))
        try:
            rb_store_mod.save_workflow_id(store_key, workflow_id, platform, account_name)
        except Exception as e:  # noqa: BLE001
            log_fn('任务 #%s 工作流编号落库失败(忽略): %s' % (task['id'], e))
        log_fn('任务 #%s 已导入工作流「%s」: %s' % (task['id'], label, workflow_id))
        log_fn('[RB退分] 任务 #%s 账号=%s 档位=%s 退积分链=%s 工作流编号=%s'
               % (task['id'], account_name or '?', label,
                  '有' if rb_h3._sentinel_ids(rb_h3.template(key)) else '无', workflow_id))

    # ③·4.5 先清掉这个号上**卡住**的僵尸任务(我们退积分模式建单就走, RH 那边会一直"生成中",
    #        占名额 → 攒几个就撞 423 建单上限)
    try:
        for item in client.stale_tasks(600):
            tid = item.get('task_id')
            if tid and client.cancel_task(tid):
                log_fn('任务 #%s 清掉了卡住的旧任务 %s(%s, 挂了 %d 分钟)'
                       % (task['id'], tid, item.get('status'), item.get('age', 0) // 60))
    except Exception as e:  # noqa: BLE001
        log_fn('任务 #%s 清理旧任务失败(%r)(忽略)' % (task['id'], e))

    # ③·5 取原件通道(厂商同款): 纯 HTTP + RH 实时事件 WebSocket(**不开浏览器**)
    #   厂商 0.4.60 就是靠 /task/connect 返回的 netWssSvc 收 'executed' 事件拿原件
    #   (web-task-runtime.decoded.js: /task/create → /task/connect → WebSocket)。
    #   2026-12-18 实测: 任务一失败 RH 立刻回收实例 → 事后 /history 返回 {}、/view 404,
    #   浏览器通道也抓不到 → **只有建单时就挂上事件流**才拿得到成片(厂商就是这么干的)。
    #   好处: 纯网络, 服务器上的 Chromium V8 堆爆不再影响出片。
    web_task_id = ''
    _rb = str((params or {}).get('rb_browser') or '0')
    _rb_ws = str((params or {}).get('rb_ws') or '1')
    want_ws = (_rb_ws != '0')
    # 浏览器通道退成兜底(默认不开): 它重、会被 V8 堆爆, 而且抓到的事件更少。
    want_browser = (_rb == '1')
    if want_ws:
        ws_result = None
        try:
            from .. import rb_task_ws
            ws_result = rb_task_ws.run_task_ws(
                client, workflow_id, graph, prompt,
                instance_type=str((params or {}).get('rb_instance_type') or 'plus'),
                identify=str((account or {}).get('identify') or ''),
                cookie=str((account or {}).get('cookie') or ''),
                dest_dir=str((params or {}).get('dest_dir') or ''),
                log=log_fn)
        except Exception as e:  # noqa: BLE001
            log_fn('任务 #%s 实时事件通道失败(%r)' % (task['id'], e))
            ws_result = None
        if ws_result and ws_result.get('task_id'):
            # 登记在途任务(建单成功 → 拿到视频之间算进行中, 超过 1 小时判失败)
            _mark_inflight(str((account or {}).get('account_name') or ''),
                           str(ws_result.get('task_id') or ''), task, save_params, label)
            # ★ 建单成功 → 只记「今日建单次数」(当日次数改成拿到成片才计)
            _note_submit_once(account, platform,
                              str(ws_result.get('task_id') or ''))
        if ws_result and ws_result.get('files'):
            got = ws_result['files'][0]
            # ★ 拿到成片 → 当日次数 +1(2026-12-23 客户口径: 跑失败的不占次数)
            _count_task_once(api, account, platform, task['id'])
            # 拿到视频 → 把 RH 上那条任务**删掉**(不只是取消):
            #   RH 每个号只留 ~10 条任务历史, 留着迟早撞 CREATE_MAX_TASKS_LIMIT 建不了单
            _drop_rh_task(client, str(ws_result.get('task_id') or ''), task, '已拿到成片')
            # ★ **不做本地去水印**(2026-12-18 客户定论): 无水印原件必须从 RH 的
            #   **temp/** 目录原件拿(厂商同款: 主输出节点 save_output=false),
            #   不是在本地把已带水印的件压一遍。这里只记日志。
            log_fn('任务 #%s 实时事件通道已取到原件: %s (RH 侧任务 %s 已失败 → 积分已退回)'
                   % (task['id'], got, ws_result.get('task_id') or '-'))
            return {'ok': True, 'type': 'ai_rb', 'files': list(ws_result['files']),
                    'files_wm': [], 'model': label,
                    'rb_task_id': str(ws_result.get('task_id') or ''),
                    'lastText': 'RB国内版任务 · %s · 无水印原件' % label}
        if ws_result and ws_result.get('task_id'):
            web_task_id = str(ws_result.get('task_id'))
            log_fn('任务 #%s 实时事件通道没拿到原件(task_id=%s)'
                   % (task['id'], web_task_id))
        if want_refund and not want_browser:
            # 退积分模式: 成片只在 ComfyUI 实例里, 实时事件流是**唯一**出路。
            # 拿不到就立刻失败 —— 绝不往下走到会扣分的 API 通道
            # (那边既拿不到成片, 还会白等三轮, 每次 6 分钟)。
            # 失败也要把 RH 上那条任务删掉(不然它一直挂在列表里占名额)
            _drop_rh_task(client, web_task_id, task, '失败收尾')
            raise RuntimeError(
                '%s 退积分模式下实时事件通道没拿到成片(task_id=%s)。%s'
                '任务已按设计失败, 积分已退回; 成片只在 ComfyUI 实例里, '
                '要靠事件流在任务跑的时候挂着才抓得到。'
                % (label, web_task_id or '-',
                   ('原因: %s。' % str(ws_result.get('error'))[:120]) if ws_result else ''))
    if want_browser:
        web_params = dict(params or {})
        web_params['rb_workflow_id'] = workflow_id
        web_params['rb_identify'] = str((account or {}).get('identify') or '')
        # 把引擎拼好的图/提示词给浏览器通道(素材已是 RH 的 api/xxx, 不能再拼一遍)
        web_params['rb_graph'] = graph
        web_params['rb_prompt'] = prompt
        web = _run_web_browser(task, api, on_progress, platform, token, web_params,
                              account, save_params, client)
        if web and web.get('task_id'):
            _mark_inflight(str((account or {}).get('account_name') or ''),
                           str(web.get('task_id') or ''), task, save_params, label)
            # ★ 建单成功 → 只记「今日建单次数」(当日次数改成拿到成片才计)
            _note_submit_once(account, platform, str(web.get('task_id') or ''))
        if web:
            if web.get('files'):
                got = web['files'][0]
                # ★ 拿到成片 → 当日次数 +1(2026-12-23 客户口径: 跑失败的不占次数)
                _count_task_once(api, account, platform, task['id'])
                # 拿到视频 → 把 RH 上那条任务**删掉**(不只是取消):
                #   RH 每个号只留 ~10 条任务历史, 留着迟早撞 CREATE_MAX_TASKS_LIMIT 建不了单
                _drop_rh_task(client, str(web.get('task_id') or ''), task, '已拿到成片')
                log_fn('任务 #%s 浏览器通道已取到原件: %s (RH 侧任务 %s 失败 → 积分已退回)'
                       % (task['id'], got, web.get('task_id') or '-'))
                return {'ok': True, 'type': 'ai_rb', 'files': list(web['files']),
                        'files_wm': [], 'model': label,
                        'rb_task_id': str(web.get('task_id') or ''),
                        'lastText': 'RB国内版任务 · %s · 无水印原件' % label}
            # 浏览器已经建了单, 但没拿到原件 → 用同一个 task_id 继续等(别重复建单扣分)
            web_task_id = str(web.get('task_id') or '') or web_task_id
            if want_refund:
                # 退积分模式: 成片只在实例里, 实时事件流是**唯一**出路;
                # 拿不到就直接失败 —— **绝不退回 API 通道**(那边既拿不到成片, 还会撞次数上限)
                # 失败也要把 RH 上那条任务删掉(不然它一直挂在列表里占名额)
                _drop_rh_task(client, web_task_id, task, '失败收尾')
                raise RuntimeError(
                    '%s 退积分模式下实时事件通道没拿到成片(task_id=%s)。'
                    '任务已按设计失败, 积分已退回; 成片只在 ComfyUI 实例里, '
                    '要靠事件流在任务跑的时候挂着才抓得到。'
                    % (label, web_task_id or '-'))

    # ④ 建单 + 轮询 + 下载(复用网页通道)
    # RH 侧的 H3 链**偶发失败**(实测同一个图成功过、也失败过, 失败点还不同:
    # 一次在发布节点 ShellAgentPluginSaveVideoVHS 的 unpack, 一次在 H3 音频条件节点的 ValueError)。
    # 哨兵失败即退积分(0 成本), 所以这里**自动重试几轮**, 撞到成功那一次就交付。
    last_err = None
    result = None
    for attempt in range(1, 4):
        try:
            result = _run_web_workflow(task, api, on_progress, platform, token, params,
                                        account, workflow_id, save_params,
                                        prompt_override=prompt, graph_override=graph,
                                        task_id_override=web_task_id)
            break
        except RuntimeError as e:
            last_err = e
            if web_task_id:
                break          # 浏览器通道已经建过单, 不重复建
            log_fn('任务 #%s 第 %d/3 次跑失败(%s), 换一次重试(哨兵失败不扣分)'
                   % (task['id'], attempt, str(e)[:100]))
            on_progress('第 %d 次没跑成, 自动重试…' % attempt)
            time.sleep(3)
    if result is None:
        # 三轮都没成 → 最后再试一次"不带哨兵"(这次真扣分, 但能拿到文件):
        # 用户要的是"先出片"。
        err = last_err
        # 先看余额够不够这次"不带哨兵"的跑(要真扣分): 不够就别白跑一趟
        try:
            snap = client.free_snapshot()
            left = float(snap.get('activity_point') or 0) + float(snap.get('paid_point') or 0)
        except Exception:  # noqa: BLE001
            left = 0.0
        if left < 30:
            raise RuntimeError('%s 连跑 3 次都没成(%s); 余额 %.2f 分不够再跑一次(不带哨兵要真扣分)'
                               % (label, str(err)[:120], left))
        if str((params or {}).get('rb_plain') or '0') != '1':
            # 退积分模式不"去掉哨兵"重跑(那会真扣分, 而成片还得靠浏览器通道)
            raise RuntimeError('%s 连跑 3 次都没成(%s); 退积分模式保持 0 消耗, 不改普通模式重跑'
                               % (label, str(err)[:120]))
        log_fn('任务 #%s 连跑 3 次都没成(%s) → 去掉哨兵再跑一次, 保证出片'
               % (task['id'], str(err)[:100]))
        on_progress('重试仍失败, 去掉退积分链再跑一次…')
        graph2, prompt2 = rb_h3.build(
            key, prompt=str(rb_params.get('prompt') or ''), duration=duration,
            ratio=ratio, quality=quality, media=uploaded, with_sentinel=False)
        result = _run_web_workflow(task, api, on_progress, platform, token, params,
                                    account, workflow_id, save_params,
                                    prompt_override=prompt2, graph_override=graph2)
    result['model'] = label
    result['lastText'] = 'RB国内版任务 · %s' % label
    return result


def _fmt_point(value):
    try:
        return '%.2f' % float(value)
    except (TypeError, ValueError):
        return '?'


def _log_refund(task, account, before, after, url, refunded, points_used=None):
    """退积分专项日志(客户把 client.log 发回来就能核对)。

    统一用 [RB退分] 前缀, 便于 grep。
    """
    log_fn('[RB退分] 任务 #%s 账号=%s | %s | 产物=%s | 积分 %s → %s(本次扣 %s)'
           % (task.get('id'),
              (account or {}).get('account_name') or '?',
              '退积分生效(故意报错→RH 退分)' if refunded else '正常结算',
              (url or '-')[:140],
              _fmt_point(before), _fmt_point(after),
              _fmt_point(points_used) if points_used is not None else '?'))


def _comfy_pick_output(client, task_id, graph, identify: str = ''):
    """失败任务的产物不在输出历史里(fileUrl=null) → 用 ComfyUI 会话按文件名取。

    成片节点的 filename_prefix 形如 'MiniMaxH3/xxx' → 产物名 '<xxx>_00001_.mp4'。
    厂商是开浏览器会话取的; 我们用 /api/instance/access/auth 拿授权直接取字节。
    """
    prefix = ''
    for node in (graph or {}).get('nodes') or []:
        if str(node.get('type')) != 'VHS_VideoCombine':
            continue
        widgets = node.get('widgets_values')
        value = str((widgets.get('filename_prefix') if isinstance(widgets, dict) else '') or '')
        if 'INTENTIONAL_ERROR' in value:
            continue
        prefix = value
        break
    if not prefix:
        return ''
    sub = ''
    name = prefix
    if '/' in prefix:
        sub, name = prefix.split('/', 1)
    access = client.comfy_access_key(task_id)
    if not access:
        return ''
    for index in range(1, 6):
        fn = '%s_%05d_.mp4' % (name, index)
        data = b''
        # ★ 先取 temp/(无水印原件: VHS save_output=false 写那儿), 再退 output/(带水印)
        for kind in ('temp', 'output'):
            data = client.comfy_view(fn, sub, access, identify, type=kind)
            if data:
                break
        if data:
            log_fn('产物已从 ComfyUI 会话取到: %s (%d bytes)' % (fn, len(data)))
            dest = os.path.join(paths.downloads_dir(), fn)
            try:
                with open(dest, 'wb') as fh:
                    fh.write(data)
                return dest
            except OSError:
                return ''
    return ''


def _output_kinds(params):
    """这次任务要找什么产物: 视频档找 mp4, 图片档连图一起找。"""
    if str((params or {}).get('rb_preset') or '') in ('h3_t2i', 'h3_edit', 'h3_upscale'):
        return ('mp4', 'png', 'jpg', 'jpeg', 'webp')
    return ('mp4',)


def _wait_output(client, task_id, kinds=('mp4',), attempts=8, gap=4, on_progress=None):
    """取成片地址(三条路任一成功):
      ① RH 的产物记录(getOutputs) → TOS 上的成品(任务成功时才有)
      ② 实例会话(/view + 实例授权) → 实例里的原文件(任务失败/退积分时用这条)
      ③ 产物登记是异步的 → 轮询等几拍
    """
    """等 RH 的产物记录出现。

    坑(2026-12-16 实测): 任务判失败/成功的那一刻, 输出历史里**可能还没有**那一行
    (上传是异步的) —— 查一次查不到就抛"任务失败"会把成片丢掉。必须轮询等几拍。
    """
    url = ''
    for i in range(max(1, int(attempts))):
        url = _output_url(client, task_id, kinds)
        if url:
            return url
        if i + 1 < attempts:
            if on_progress:
                try:
                    on_progress('等 RH 跑完并上传成片…(%d/%d)' % (i + 1, attempts))
                except Exception:
                    pass
            time.sleep(gap)
    return url


def _output_url(client, task_id, kinds=('mp4',)):
    """取任务产物里的成片/成图(失败任务里也有!)

    H3 三档工作流末尾挂着一条「故意报错」链(厂商原图自带, **别删**):
        真正的成片在前面的节点已经存好 → 这条链故意让任务失败
        → RH 判失败 → **把这次消耗的积分退回来** → 余额不变, 可以一直跑。
    所以「失败但产物在」= 成功, 这里统一从产物历史里找。
    """
    try:
        url = client.history_video(task_id)
    except Exception:  # noqa: BLE001
        url = ''
    if url:
        return url
    try:
        status, hist = client.post('/api/output/v2/history',
                                   {'taskId': str(task_id), 'page': 1, 'pageSize': 20})
        rows = ((hist or {}).get('data') or [])
        # **必须按 task_id 过滤**: 这个接口会把该账号最近的产物一起返回(实测同一次返回里有
        # 别的任务的记录), 不过滤就会把上一次的成片当成这次的交出去(2026-12-16 实测踩到)。
        # 注意: 产物记录里的 taskId 其实是 **prompt_id**, 和 RH 的 task_id 不是同一个号
        # (实测: task_id=2133126091639050241 的任务, 产物记录 taskId=2133128949931397121),
        # 所以两个都要认。
        want = {str(task_id)}
        try:
            st2, tl = client.post('/task/list', {'taskId': str(task_id), 'page': 1, 'pageSize': 5})
            for rec in ((tl.get('data') or {}).get('records') or []):
                raw = str(rec.get('promptResponse') or '')
                if not raw:
                    continue
                try:
                    pid = (json.loads(raw) or {}).get('prompt_id')
                except Exception:
                    pid = None
                if pid:
                    want.add(str(pid))
        except Exception:  # noqa: BLE001
            pass
        mine = [it for it in rows
                if not str(it.get('taskId') or '').strip()
                or str(it.get('taskId')) in want]
        for item in mine:
            if str(item.get('outputType') or '').lower() in kinds:
                hit = str(item.get('fileUrl') or '')
                if hit:
                    return hit
    except Exception:  # noqa: BLE001
        pass
    return ''


def _resp(payload, names):
    if not isinstance(payload, dict):
        return None
    for name in names:
        if payload.get(name) not in (None, ''):
            return payload[name]
    data = payload.get('data')
    if isinstance(data, dict):
        for name in names:
            if data.get(name) not in (None, ''):
                return data[name]
    return None


def _local_workflow_id(api, platform, account_name='', model_id=''):
    """本账号上已导入的工作流 id(没有返回 '')。"""
    from .. import rb_store as rb_store_mod
    try:
        if model_id:
            wid = rb_store_mod.get_workflow_id(platform, account_name, model_id)
            if wid:
                return wid
        mapping = rb_store_mod.load_workflow_map()
    except Exception:  # noqa: BLE001
        return ''
    best = ''
    for value in mapping.values():
        if str(value.get('platform') or '') != str(platform):
            continue
        if account_name and str(value.get('account_name') or '') != account_name:
            continue
        # H3 三档预设的工作流是单独一档, 别让普通任务捡去用
        if str(value.get('model_id') or '').startswith('h3_'):
            continue
        wid = str(value.get('workflow_id') or '')
        if wid:
            best = wid
    return best


def _auto_import_workflow(api, platform, token, account_name, model_id, params):
    """自动把后台的魔改工作流导入到「这个 RH 账号」, 并记住 id。

    客户新加一个号 → 第一次发起生成时自动导入 → 之后直接用本账号的工作流。
    """
    from ..rb_client import RhClient, RbError
    from .. import rb_store as rb_store_mod
    if not model_id:
        return ''
    try:
        data = api.request('rb/workflow_json', {'id': int(model_id)}, auth=True, timeout=30)
    except Exception as e:  # noqa: BLE001
        log_fn('取魔改工作流 JSON 失败: %s' % e)
        return ''
    wf_json = str((data or {}).get('workflow_json') or '')
    if not wf_json.strip():
        return ''
    # 2026-12-15: 后台下发的工作流原图没有「故意报错→退积分」那条尾链 →
    # 积分照扣。厂商自己的 app 锁着不让用户改, 我们这边能在导入前接一条。
    try:
        from .. import rb_h3
        graph = json.loads(wf_json) if isinstance(wf_json, str) else wf_json
        if isinstance(graph, dict) and graph.get('nodes'):
            ok_sen, why = rb_h3.add_sentinel_tail(graph)
            log_fn('[RB退分] 后台工作流「%s」接退积分链: %s'
                   % (str((data or {}).get('name') or ''), why))
            wf_json = json.dumps(graph, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001 接链失败照常导入(不加链只是不退积分)
        log_fn('[RB退分] 后台工作流接退积分链失败(照常导入, 积分照扣): %s' % e)
    try:
        client = RhClient(platform, token)
        # 厂商同款: create 拿编号, 内容在建单前 setContent 存进去
        # (只 upload 文件的话 RH 会回 WORKFLOW_NOT_SAVED_OR_NOT_RUNNING)
        wid = client.create_workflow(str((data or {}).get('name') or 'RB工作流'))
        rb_store_mod.save_workflow_id(model_id, wid, platform, account_name)
        log_fn('已自动导入工作流到账号 %s: %s' % (account_name, wid))
        return wid
    except RbError as e:
        log_fn('自动导入工作流失败(%s): %s' % (account_name, e))
        return ''


# ══════════════════════ vip通道(RH国内·真vip) ══════════════════════
# 2026-12-14 新增。三类vip来源, 扣分口径完全不同, 优先级固定:
#   ① freeVideo  福利vip视频额度(RH 快速创作模型专用) → 计费 sumPoint=0, 真·0 积分
#   ② dailyGift  每日赠送积分桶(每天 30 分)   → 只扣赠送桶, 付费桶全程不动
#   ③ newbieTask 新人任务赠送(一次性)         → 一次性
# 官方 OpenAPI 明确禁止vip积分用于 API 调用(code 821), 所以:
#   - 想吃 freeVideo vip额度 → 必须走 SKU 通道(prepare 的 feePreview.welfareFree)
#   - 想用赠送桶跑长视频     → 必须走网页通道(自己导入的工作流 + /task/create)
# 两条通道各取所长, 由本模块按账号额度自动编排。

FREE_CHANNEL_SKU = 'sku_free'   # SKU 通道吃福利vip视频额度(0 分)
FREE_CHANNEL_WEB = 'web'        # 网页通道吃每日赠送桶
FREE_SRC_FV = 'free_video'
FREE_SRC_GIFT = 'daily_gift'
FREE_SRC_ACTIVITY = 'activity'
FREE_SRC_NONE = 'none'


def _free_config(api, platform: str = 'rh_cn'):
    """取总后台下发的vip通道策略(拿不到就用保守默认)。

    2026-12-22: 策略按平台分开存 —— 国内版(rh_cn)与国际版(rh_intl)各一套,
    其它平台继承国内版的基础策略(同口径)。
    """
    platform = str(platform or 'rh_cn')
    cfg = {
        'enabled': 1, 'platform': platform, 'model_id': 0, 'sku_model_id': 0,
        'claim_gift': 1, 'auto_switch': 1, 'only_free': 1, 'max_switch': 6,
        'models': [], 'note': '',
    }
    try:
        data = api.request('rb/free_config', {'platform': platform},
                           auth=True, timeout=20) or {}
        if isinstance(data.get('config'), dict):
            cfg.update(data['config'])
        elif isinstance(data.get('data'), dict):
            cfg.update(data['data'])
        for key in ('models',):
            if isinstance(data.get(key), list):
                cfg[key] = data[key]
    except Exception as e:  # noqa: BLE001
        log_fn('取vip通道策略失败(用默认值): %s' % e)
    return cfg


def _free_report_quota(api, items):
    """把账号vip额度快照上报总后台(rb_free_quota 表)。"""
    if not items:
        return
    try:
        api.request('rb/free_snapshot', {'items': items}, auth=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        log_fn('vip额度快照上报失败(忽略): %s' % e)


def _free_report_task(api, payload):
    """vip通道任务流水上报(rb_free_tasks 表, 用来核对付费桶没被动过)。"""
    try:
        api.request('rb/free_task', payload, auth=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        log_fn('vip任务流水上报失败(忽略): %s' % e)


def _free_accounts(platform: str = 'rh_cn'):
    """本机已登录的 RH 账号(按平台分)。"""
    from .. import rb_store as rb_store_mod
    out = []
    for acc in rb_store_mod.load():
        if str(acc.get('platform') or '') == str(platform) and str(acc.get('token') or ''):
            out.append(acc)
    return out


def _free_pick(accounts, cfg, platform: str = 'rh_cn'):
    """按"还能白嫖几次"给账号排序: freeVideo 剩余多的优先, 其次赠送桶多的。"""
    scored = []
    for acc in accounts:
        try:
            snap = RhClient(str(platform or 'rh_cn'),
                            str(acc.get('token') or '')).free_snapshot()
        except Exception as e:  # noqa: BLE001
            log_fn('账号 %s vip额度读取失败: %s' % (acc.get('account_name'), e))
            continue
        # 只在"真故障"时跳过这个号; rate_limited(官网限流)照排, 不然会白丢一个可用号
        if snap.get('status') == 'error' and not snap.get('activity_point'):
            continue
        snap['account_name'] = str(acc.get('account_name') or '')
        # vip视频额度 = 真 0 分; 赠送桶 = 次优
        snap['_rank'] = (int(snap.get('free_video_remaining') or 0) > 0,
                         float(snap.get('activity_point') or 0))
        scored.append((snap, acc))
    scored.sort(key=lambda x: x[0]['_rank'], reverse=True)
    return scored


def _daily_usage_sync(api, account, platform: str = 'rh_cn'):
    """把本机账号的「今日已用次数 / 每日上限」同步到服务器。

    - 客户端建单成功时调 mark_daily_use() 把本地计数 +1, 再调这里上报,
      总后台账号列表就能看到「今日已用 3/8」。
    - 每日上限客户可以自己在 RB 账号列表改(写回本机账号池), 这里一并上报。
    """
    from .. import rb_guard as guard
    row = dict(account or {})
    try:
        api.request('rb/account_sync', {
            'id': 0,
            'platform': platform,
            'account_name': str(row.get('account_name') or ''),
            'daily_limit': guard.limit_of(row),
            'today_used': guard.used_of(row),
            'today_date': guard.today_str(),
        }, auth=True, timeout=20)
    except Exception as e:  # noqa: BLE001 上报失败不影响出片
        log_fn('每日用量上报失败(忽略): %s' % e)


def mark_daily_use(api, account, platform: str = 'rh_cn'):
    """建单成功 → 本地今日计数 +1, 并同步服务器。

    这是「一个号每天只跑 N 次」的计数点: 2026-12-18 RH 因为建单太频繁把号封了
    (登录返回 333「账号违反用户协议，已被限制登录」), 所以必须有硬上限。
    """
    from .. import rb_guard as guard
    from .. import rb_store as rb_store_mod
    row = guard.mark_used(account or {})
    try:
        rb_store_mod.upsert(row)
    except Exception as e:  # noqa: BLE001
        log_fn('每日用量写回本机账号池失败(忽略): %s' % e)
    try:
        log_fn('账号 %s 今日已用 %d 次(上限 %d 次/天)'
               % (row.get('account_name'), guard.used_of(row), guard.limit_of(row)))
    except Exception:  # noqa: BLE001
        pass
    _daily_usage_sync(api, row, platform)
    return row


def mark_banned(api, account, note: str, platform: str = 'rh_cn'):
    """探测到 RH 风控封号 → 标 banned(立刻不再派单) + 上报服务器。

    2026-12-18 实测: 封号后登录返回 code=333「账号违反用户协议，已被限制登录」,
    并且服务端把这个号的所有 token 都作废(所有接口 code=412 TOKEN_INVALID)。
    """
    from .. import rb_guard as guard
    from .. import rb_store as rb_store_mod
    row = guard.mark_banned(account or {}, note)
    try:
        rb_store_mod.upsert(row)
    except Exception as e:  # noqa: BLE001
        log_fn('封号状态写回本机账号池失败(忽略): %s' % e)
    log_fn('账号 %s 已被平台封号, 停止派单(%s)'
           % (row.get('account_name'), str(note)[:80]))
    try:
        api.request('rb/account_sync', {
            'id': 0,
            'platform': platform,
            'account_name': str(row.get('account_name') or ''),
            'banned': 1,
            'banned_note': str(note)[:240],
        }, auth=True, timeout=20)
    except Exception as e:  # noqa: BLE001
        log_fn('封号状态上报失败(忽略): %s' % e)
    return row


def _mark_health(account, error_text: str, platform: str = 'rh_cn', api=None):
    """接口报错 → 标账号健康状态(登录态过期 / 额度用尽 / 其它)。

    标完 UI 账号池就会显示「登录态过期」并给出「重新登录」按钮。
    """
    try:
        from ..rb_health import apply as apply_health, classify_from_error
        from .. import rb_guard as guard
        # 2026-12-18: RH 风控封号(code=333「账号违反用户协议，已被限制登录」)
        #   是**终态** —— 重新登录也没用, 必须单独标 banned, 立刻停止派单。
        if guard.is_banned_error(error_text):
            try:
                mark_banned(api, account, str(error_text)[:200], platform)
            except Exception:  # noqa: BLE001
                pass
            return
        health = classify_from_error(error_text)
        if health == 'error':
            return
        apply_health(account or {}, health, str(error_text)[:200])
        log_fn('账号 %s 健康状态 → %s (%s)'
               % ((account or {}).get('account_name'), health, str(error_text)[:80]))
    except Exception as e:  # noqa: BLE001
        log_fn('标记账号健康状态失败(忽略): %s' % e)


def _free_bucket_delta(before, after):
    """两个积分桶的净变化(after - before)。正数=被扣, 负数=被退。"""
    def d(key):
        try:
            return round(float(after.get(key) or 0) - float(before.get(key) or 0), 2)
        except (TypeError, ValueError):
            return 0.0
    return {'activity_delta': d('activity_point'), 'paid_delta': d('paid_point')}


def _free_failure_was_free(before, after):
    """这次失败到底扣没扣分? —— 靠余额实测, 不猜。

    余额没动(或变多) = 失败vip(上游退了) → 留在本号重试即可;
    余额少了       = 失败照样扣 → 必须换号。
    这条正面回答「取消/失败能不能拿回积分」: 退款是 RH 的行为, 我们用余额实测出来。
    """
    delta = _free_bucket_delta(before, after)
    spent = delta['activity_delta'] + delta['paid_delta']
    return (spent <= 0), delta


def _classify_rb_fail(msg: str) -> str:
    """把 RH 的报错翻译成人能懂的一层。"""
    m = str(msg or '')
    if 'unpack' in m or 'ShellAgentPluginSaveVideoVHS' in m:
        return '任务挂在厂商发布节点(select_every_nth 那条链)'
    if 'value_smaller_than_min' in m or 'prompt_outputs_failed_validation' in m:
        return 'RH 校验拒绝(工作流参数不合法)'
    if 'CREATE_MAX_TASKS_LIMIT' in m or '"423"' in m:
        return 'RH 建单上限(该号今天建单数到顶 → 换号/明天)'
    if 'NOT_ENOUGH_POWER' in m or '额度' in m:
        return '积分/额度不够'
    if 'TIMEOUT' in m.upper() or 'timeout' in m.lower():
        return '超时'
    if '已失效' in m or 'NOT_FOUND' in m:
        return '工作流编号失效(已自动重建)'
    return '其它失败'


# 自检要跑的一组策略(全部 0 消耗: 都挂哨兵, 失败即退分)
SELFTEST_PLANS = (
    # 全部走**厂商那条路**: 退积分(挂哨兵, 失败即退分 → 0 消耗) + 浏览器通道取原件。
    # 不跑纯 API 流程: 退积分模式下 API 拿不到成片(文件只在实例里), 测它没意义。
    ('文戏 · 5 秒', {'preset': 'h3_civil', 'duration': 5}),
    ('文戏 · 15 秒', {'preset': 'h3_civil', 'duration': 15}),
    ('极速标准图 · 5 秒', {'preset': 'h3_fast', 'duration': 5}),
    ('满血图 · 5 秒', {'preset': 'h3_bf16', 'duration': 5}),
    ('武戏图 · 5 秒', {'preset': 'h3_combat', 'duration': 5}),
)


def selfcheck(task: dict, api, on_progress, save_params=None) -> dict:
    """**一键自检**: 依次跑多个策略, 出一张表 —— 一次点击把各层都测一遍(全部 0 消耗)。

    每种策略都挂哨兵 → 失败即退积分, 所以随便试都不花钱。
    表里能看出: 建单过没过 / 卡在哪个节点 / 成片有没有 / 净扣分多少。
    """
    rows = []
    for name, opt in SELFTEST_PLANS:
        probe = dict(task or {})
        params = dict(probe.get('params') or {})
        rp = dict(params.get('rb_params') or {})
        rp['duration'] = int(opt.get('duration') or rp.get('duration') or 5)
        rp.setdefault('prompt', '一只猫在雪地里跑')
        params['rb_params'] = rp
        params['rb_preset'] = opt.get('preset') or params.get('rb_preset') or 'h3_civil'
        params['rb_plain'] = '0'        # 退积分(默认)
        params['rb_browser'] = '1'       # 浏览器通道(厂商那条路)
        params['rb_browser_timeout'] = '210'   # 自检时每条最多等 3.5 分钟
        probe['params'] = params
        probe['prompt'] = rp.get('prompt') or probe.get('prompt') or ''
        row = {'name': name}
        try:
            res = run_free(probe, api, on_progress, save_params)
            files = list(res.get('files') or [])
            row['ok'] = bool(files)
            row['stage'] = '成片已拿到' if files else '跑完但没成片(退积分模式下成片只在实例里)'
            row['files'] = files
            row['points'] = float(res.get('points_used') or 0.0)
        except Exception as e:  # noqa: BLE001
            row['ok'] = False
            row['stage'] = _classify_rb_fail(str(e))
            row['msg'] = str(e)[:300]
            row['points'] = 0.0
        rows.append(row)
        try:
            on_progress('自检: %s → %s' % (name, row['stage']))
        except Exception:
            pass
    return {'ok': any(r.get('ok') for r in rows), 'rows': rows,
            'summary': ' | '.join('%s:%s' % (r['name'].split('(')[0], r['stage'][:18]) for r in rows)}


def _write_account_used(task: dict, save_params, account_name: str) -> None:
    """把「这条任务实际用了哪个号」写回任务 params → 任务列表的「账号」列。

    自动选号时前端拿不到号(只有空串), 只有引擎跑起来后才知道真正用的是哪个,
    所以由引擎回写; 失败换号会再写一次, 最后一次即最终生效的号。
    """
    if not save_params or not account_name:
        return
    try:
        save_params(int((task or {}).get('id') or 0),
                    {'rb_account_used': str(account_name)})
    except Exception as e:  # noqa: BLE001 回写失败不影响出片
        log_fn('任务账号回写失败(忽略): %s' % e)


def _free_block_reason(acc: dict) -> str:
    """vip通道的「这个号现在不能派单」判定(空串 = 能用)。

    与 rb_guard.unavailable_reason 的唯一区别: 登录态过期(expired)在这里**不算死**
    —— vip通道的 ensure_token 会用 refreshToken 续期, 续期成功照样能跑。
    真正要挡的是: 平台封号 / 被禁用 / 今日次数超上限。
    """
    from .. import rb_guard as guard
    row = acc or {}
    name = str(row.get('account_name') or '?')
    if guard.is_banned(row):
        return '账号 %s 已被平台封号' % name
    if str(row.get('status') or '') == 'disabled':
        return '账号 %s 已被禁用' % name
    return guard.daily_block_reason(row)


def _free_govern(ranked, wanted: str = ''):
    """vip通道的账号治理(2026-12-18)。

    - 指定了账号(wanted) → 只用它; 不在池子里 / 被封 / 超次数 / 正忙 → 报错。
    - 没指定(自动) → 滤掉被封 / 超每日上限 / 正忙的号, 保留「vip额度优先」的排序。

    返回 (ranked, why): ranked 空时 why 是给用户看的原因。
    """
    from .. import rb_guard as guard
    want = str(wanted or '').strip()
    kept = []
    why = []
    names = []
    for snap, acc in ranked:
        name = str(acc.get('account_name') or '?')
        names.append(name)
        if want and name != want:
            continue
        reason = _free_block_reason(acc)
        if reason:
            why.append(reason)
            continue
        if guard.is_busy(name):
            why.append('账号 %s 正在跑其它任务(单账号同时只能跑一个任务)' % name)
            continue
        kept.append((snap, acc))
    if want:
        if kept:
            return kept, ''
        if want not in names:
            return [], '账号 %s 不在账号池里, 请重新选择' % want
        return [], ('; '.join(why) if why else '账号 %s 现在不可用' % want)
    if not kept:
        return [], ('没有可用账号 —— ' + '; '.join(why[:3]) if why else '没有可用账号')
    return kept, ''


def run_free(task: dict, api, on_progress, save_params=None) -> dict:
    """vip通道入口: 只消耗vip来源, 付费积分桶全程不动。

    编排:
      1. 读总后台策略(按平台) + 本机该平台的 RH 账号
      2. 逐号读vip额度快照(freeVideo 剩余 / 赠送桶 / 付费桶)
      3. 按优先级挑号:
           有 freeVideo 剩余 → SKU 通道吃福利额度(0 分)
           赠送桶够        → 网页通道跑自己的工作流(扣赠送桶)
      4. 额度不足 → 自动领每日赠送 → 重试 → 仍不足换下一个号
      5. 成功后回传快照 + 流水; 付费桶被动过就明确告警
    """
    params = _params(task)
    from .. import rb_guard as guard
    from ..rb_h3 import RbContentError
    # 2026-12-22: 国际版(runninghub.ai)与国内版完全同口径 ——
    #   只吃赠送桶/福利免费视频额度, 付费积分桶全程不动; 平台按任务参数走。
    platform = str(params.get('rb_platform') or 'rh_cn')
    if platform not in ('rh_cn', 'rh_intl'):
        raise RuntimeError('vip通道暂不支持该平台: %s' % platform)
    log_fn('[RB平台] 任务 #%s 平台=%s 通道=免费额度(赠送桶/福利免费视频额度, 付费积分桶不动)'
           % (task.get('id'), platform_tag(platform)))
    cfg = _free_config(api, platform)
    if not int(cfg.get('enabled') or 0):
        raise RuntimeError('vip通道已被总后台关闭')

    accounts = _free_accounts(platform)
    if not accounts:
        raise RuntimeError('还没有登录 %s 账号, 请先在「RB无限量专区 → %s」登录'
                           % (PLATFORM_CN.get(platform, platform),
                              PLATFORM_PAGE_CN.get(platform, 'RB国内版账号')))

    max_switch = max(1, int(cfg.get('max_switch') or 6))
    only_free = int(cfg.get('only_free') or 0) == 1
    claim_gift = int(cfg.get('claim_gift') or 0) == 1
    auto_switch = int(cfg.get('auto_switch') or 0) == 1

    on_progress('读取vip额度…')
    ranked = _free_pick(accounts, cfg, platform)
    if not ranked:
        raise RuntimeError('%s 没有能用的账号(登录态都失效了), 请到「%s」页重新登录'
                           % (PLATFORM_CN.get(platform, platform),
                              PLATFORM_PAGE_CN.get(platform, 'RB国内版账号')))
    # 2026-12-18: 账号治理 —— UI 表单固定走vip通道(rb_free=1), 所以治理必须在这里做,
    #   否则「每日次数上限 / 封号 / 单号单任务」在这条真机通道上形同虚设。
    #   指定了账号 → 就用它; 没指定(自动) → 挑没被封 / 没超次数 / 没在跑的号。
    ranked, gov_why = _free_govern(ranked, str(params.get('rb_account') or '').strip())
    if not ranked:
        raise RuntimeError(gov_why or ('%s 没有能用的账号(全被封了/都在跑别的任务/今天已经跑满)'
                                       % PLATFORM_CN.get(platform, platform)))
    _free_report_quota(api, [
        {k: v for k, v in snap.items() if not k.startswith('_')}
        for snap, _ in ranked
    ])

    total_free_video = sum(int(s.get('free_video_remaining') or 0) for s, _ in ranked)
    total_gift = sum(float(s.get('activity_point') or 0) for s, _ in ranked)
    log_fn('[RB平台]%s vip通道: %d 个账号, vip视频额度 %d 次, 赠送桶合计 %.2f 分'
           % (platform_short(platform), len(ranked), total_free_video, total_gift))

    errors = []
    tried = 0
    retried_free = 0   # 失败没扣分的重试次数(留在本号, 不换号)
    last_err = ''      # ★ 最后一个失败原因 —— 换号/重试别把它弄丢了
    for snap, acc in ranked:
        if tried >= max_switch:
            break
        tried += 1
        account_name = str(acc.get('account_name') or '')
        token = str(acc.get('token') or '')
        has_fv = int(snap.get('free_video_remaining') or 0) > 0
        gift_left = float(snap.get('activity_point') or 0)
        try:
            token, client = ensure_token(acc, token, on_progress, platform)
        except Exception as e:  # noqa: BLE001
            log_fn('账号 %s 登录态不可用: %s' % (account_name, e))
            _mark_health(acc, str(e), platform, api)
            errors.append('%s: %s' % (account_name, e))
            if not auto_switch:
                break
            continue

        # 单号单任务: 占号(同一个号同时只跑一个任务)
        if not guard.acquire(account_name, int(task.get('id') or 0)):
            log_fn('账号 %s 正在跑其它任务, 跳过' % account_name)
            errors.append('%s: 正在跑其它任务' % account_name)
            if not auto_switch:
                break
            continue
        # 任务列表「账号」列: 这条任务实际用了哪个号 —— 自动选号时前端只有空串,
        # 只有引擎跑起来后才知道, 由引擎写回 task.params。
        _write_account_used(task, save_params, account_name)

        try:
            # ── ① 优先吃福利vip视频额度(SKU 通道, 真·0 分) ──
            # H3 三档预设走的是「自己的工作流」, vip视频额度绑定的是指定模型 → 不走这条
            if has_fv and not params.get('rb_preset'):
                on_progress('用vip视频额度跑(0 积分)…')
                sku_model_id = int(cfg.get('sku_model_id') or 0)
                try:
                    result = _run_free_sku(task, api, on_progress, client, acc, cfg,
                                           sku_model_id, save_params, platform)
                    _free_report_quota(api, [{
                        k: v for k, v in client.free_snapshot().items()
                        if not k.startswith('_')}])
                    _free_report_task(api, {
                        'task_ref': str(task.get('id') or ''),
                        'platform': platform, 'account_name': account_name,
                        'rh_task_id': str(result.get('rh_task_id') or result.get('rb_task_id') or ''),
                        'model_id': sku_model_id,
                        'model_name': str(result.get('model_name') or result.get('model') or ''),
                        'channel': FREE_CHANNEL_SKU, 'source': FREE_SRC_FV,
                        'points_used': float(result.get('points_used') or 0),
                        'paid_used': float(result.get('paid_used') or 0),
                        'billing_sec': int(result.get('billing_sec') or 0),
                        'duration_sec': int(result.get('duration_sec') or 0),
                        'free_video_remaining': int(result.get('free_video_remaining') or 0),
                        'status': 'SUCCESS', 'error': '',
                        'media_path': str(result.get('media_path') or ''),
                        'client_version': str(params.get('client_version') or ''),
                    })
                    if only_free and float(result.get('paid_used') or 0) > 0:
                        log_fn('⚠ 本次动用了付费积分 %.2f —— vip通道本该 0 消耗, 请核对'
                               % float(result.get('paid_used') or 0))
                    result['free_channel'] = FREE_CHANNEL_SKU
                    result['free_source'] = FREE_SRC_FV
                    return result
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    # 失败到底扣没扣分? 量余额 —— 退了就在本号再来一次, 没退才换号
                    try:
                        after_fail = client.free_snapshot()
                    except Exception:  # noqa: BLE001
                        after_fail = {}
                    was_free, fail_delta = _free_failure_was_free(snap, after_fail)
                    log_fn('账号 %s vip视频额度建单失败: %s (净扣 %s 分, %s)'
                           % (account_name, msg,
                              fail_delta['activity_delta'] + fail_delta['paid_delta'],
                              '失败vip→本号重试' if was_free else '失败要扣→换号'))
                    last_err = msg      # ★ 留底(同上)
                    if was_free and retried_free < 2:
                        retried_free += 1
                        continue
                    errors.append('%s: %s' % (account_name, msg))

            # ── ② 赠送桶跑网页通道 ──
            if gift_left <= 0 and claim_gift:
                on_progress('赠送桶见底, 领取每日积分…')
                try:
                    if client.claim_daily_gift():
                        log_fn('账号 %s 已领取每日赠送积分' % account_name)
                        snap = client.free_snapshot()
                        gift_left = float(snap.get('activity_point') or 0)
                    else:
                        log_fn('账号 %s 今日赠送积分未能领取' % account_name)
                except Exception as e:  # noqa: BLE001
                    log_fn('账号 %s 领取每日赠送失败: %s' % (account_name, e))
            if gift_left <= 0:
                errors.append('%s: 赠送桶见底且今日赠送已领过' % account_name)
                if not auto_switch:
                    break
                continue

            preset_key = str(params.get('rb_preset') or '').strip()
            workflow_id = ''
            if not preset_key:
                workflow_id = _local_workflow_id(api, platform, account_name,
                                                str(params.get('rb_model_id') or cfg.get('model_id') or ''))
                if not workflow_id:
                    workflow_id = _auto_import_workflow(api, platform, token, account_name,
                                                        str(params.get('rb_model_id') or cfg.get('model_id') or ''),
                                                        params)
                if not workflow_id:
                    errors.append('%s: 没有可用的工作流(后台也没配)' % account_name)
                    if not auto_switch:
                        break
                    continue

            on_progress('用赠送桶跑(约 %.2f 分)…' % gift_left)
            try:
                if preset_key:
                    # H3 三档预设: 本地工作流图(极速生成/文戏/武戏)
                    result = _run_h3_preset(task, api, on_progress, platform, token,
                                            params, acc, save_params, client=client)
                else:
                    result = _run_web_workflow(task, api, on_progress, platform, token, params,
                                               acc, workflow_id, save_params)
            except RbContentError as e:
                # ★ 内容类错误(提示词引用了不存在的素材编号等) —— **不是账号的问题**:
                #   换号/重试都一样失败, 标账号健康也是误伤 → 直接把真因抛给任务
                log_fn('账号 %s 任务内容有误(不换号、不标账号健康): %s' % (account_name, e))
                raise
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                _mark_health(acc, msg, platform, api)
                # 失败扣没扣分: 量余额 —— 退了就在本号重试(vip失败不浪费额度)
                try:
                    after_fail = client.free_snapshot()
                except Exception:  # noqa: BLE001
                    after_fail = {}
                was_free, fail_delta = _free_failure_was_free(snap, after_fail)
                log_fn('账号 %s 网页通道失败: %s (净扣 %s 分, %s)'
                       % (account_name, msg,
                          fail_delta['activity_delta'] + fail_delta['paid_delta'],
                          '失败vip→本号重试' if was_free else '失败要扣→换号'))
                last_err = msg          # ★ 留底: 循环走完时报真因, 别只剩一句「没有可用账号」
                if was_free and retried_free < 2:
                    retried_free += 1
                    continue
                errors.append('%s: %s' % (account_name, msg))
                if not auto_switch:
                    break
                continue
            try:
                after = client.free_snapshot()
            except Exception:  # noqa: BLE001
                after = {}
            # 净消耗用余额实测(赠送桶/付费桶各自的 delta), 不用估算
            delta = _free_bucket_delta(snap, after)
            used = max(0.0, delta['activity_delta'])
            paid_used = max(0.0, delta['paid_delta'])
            _free_report_quota(api, [{
                k: v for k, v in after.items() if not k.startswith('_')}])
            _free_report_task(api, {
                'task_ref': str(task.get('id') or ''),
                'platform': platform, 'account_name': account_name,
                'rh_task_id': str(result.get('rh_task_id') or result.get('rb_task_id') or ''),
                'model_id': int(params.get('rb_model_id') or cfg.get('model_id') or 0),
                'model_name': str(result.get('model_name') or result.get('model') or ''),
                'workflow_id': workflow_id,
                'channel': FREE_CHANNEL_WEB, 'source': FREE_SRC_ACTIVITY,
                'points_used': round(used, 2),
                'paid_used': round(paid_used, 2),
                'billing_sec': int(result.get('billing_sec') or 0),
                'duration_sec': int(result.get('duration_sec') or 0),
                'free_video_remaining': int(after.get('free_video_remaining') or 0),
                'status': 'SUCCESS', 'error': '',
                'media_path': str(result.get('media_path')
                                  or (result.get('files') or [''])[0]),
                'client_version': str(params.get('client_version') or ''),
            })
            result['free_channel'] = FREE_CHANNEL_WEB
            result['free_source'] = FREE_SRC_ACTIVITY
            result['points_used'] = round(used, 2)
            return result

        finally:
            guard.release(account_name)
            # 在途登记也要撤(普通通道在 run() 的 finally 里就撤了)——
            #   不撤的话这个号会被「在途超时清扫」误判成卡死, 凭空判失败。
            guard.clear_inflight(account_name)

    log_fn('[RB诊断]%s 免费额度通道: %d 个账号都试过了, 都没拿到成片'
           % (platform_short(platform), len(ranked)))
    # ★ 2026-12-23: 错误文案改成客户看得懂的。
    #   以前是「vip通道跑不通: 没有可用账号」—— 客户完全不知道发生了什么、该干嘛。
    #   现在: 说清楚「试了几个号都没成片」+ 把最后一次的真实原因带出来 + 给下一步动作。
    detail = '; '.join(errors) if errors else (last_err or '')
    raise RuntimeError(
        'RB免费额度通道没跑通: %d 个账号都试过了, 都没拿到成片%s'
        % (len(ranked),
           ('。最后一次失败原因: ' + detail[:300]) if detail
           else '。多半是赠送桶/免费视频额度不够, 或这个号被 RH 风控了 —— '
                '请到账号页点「刷新额度」看余额, 或换个号、等额度恢复'))


def _run_free_sku(task, api, on_progress, client, account, cfg, sku_model_id,
                 save_params=None, platform: str = 'rh_cn'):
    """SKU 通道吃福利vip视频额度(真·0 积分)。

    走 /task/quick-creation/prepare 的费用预检:
      feePreview.free / feePreview.welfareFree 为真 → requiredRhAmount=0, 提交不扣分。
    官方 OpenAPI 禁止vip积分用于 API 调用(code 821), 但**福利vip视频额度**走的是
    快速创作 SKU 通道, 预检里 welfareFree=true 时 requiredRhAmount=0, 这是真·0 积分。
    """
    models = list(cfg.get('models') or [])
    model = None
    for m in models:
        if sku_model_id and str(m.get('id')) == str(sku_model_id):
            model = m
            break
    if model is None:
        for m in models:
            if m.get('sku_id') and m.get('binding_id'):
                model = m
                break
    if not model:
        raise RuntimeError('后台没配可吃vip额度的模型(SKU 通道需要 skuId/bindingId)')

    params = _params(task)
    sku_id = str(model.get('sku_id') or model.get('skuId') or '')
    binding_id = str(model.get('binding_id') or model.get('bindingId') or '')
    if not sku_id or not binding_id:
        raise RuntimeError('模型配置缺少 skuId/bindingId')

    task_id = str(params.get('_rb_task_id') or '').strip()
    points_used = 0.0
    if not task_id:
        fields = _rh_fields(client, model)
        if not fields:
            fields = _norm_fields((model.get('fields') or []))
        model_params = _model_params({'fields': fields}, params.get('rb_params') or {}, {})
        # 参考素材(有图才上传)
        api_key = ''
        try:
            api_key = client.api_key()
        except RbError:
            api_key = ''
        uploaded = {}
        for kind in ('ref_images', 'ref_audios', 'ref_videos'):
            for path in (params.get(kind) or []):
                path = str(path or '').strip()
                if not path or not os.path.isfile(path):
                    continue
                if api_key:
                    uploaded.setdefault(kind, []).append(client.upload(api_key, path))
        _apply_refs(model_params, {'fields': fields}, uploaded)

        on_progress('费用预检(vip额度)…')
        prepare_token, fee, request = client.prepare(
            sku_id, binding_id,
            str(model.get('category') or CATEGORY_ID.get(platform, 'VIDEO')), model_params)
        if fee.get('passed') is False:
            raise RuntimeError('费用预检没过: %s'
                               % (fee.get('insufficient_type') or fee.get('msg') or '未知原因'))
        free_ok = bool(fee.get('free')) or bool(fee.get('welfareFree'))
        if int(cfg.get('only_free') or 0) == 1 and not free_ok:
            raise RuntimeError('本次不满足vip条件(预检 free=false welfareFree=false), 换号或等额度恢复')
        points_used = float(fee.get('requiredRhAmount') or 0)
        log_fn('费用预检: free=%s welfareFree=%s 剩余vip=%s 需算力=%s'
               % (fee.get('free'), fee.get('welfareFree'),
                  fee.get('freeQuotaRemaining'), fee.get('requiredRhAmount')))
        committed = client.commit(prepare_token, request)
        task_id = str(committed.get('task_id') or '')
        if not task_id:
            raise RuntimeError('提交没拿到 taskId')
        # ★ 建单成功 → 只记「今日建单次数」(当日次数改成拿到成片才计)
        _note_submit_once(account, platform, task_id)
        points_used = float(committed.get('rh_amount') or points_used or 0)
        if save_params:
            try:
                # 连账号一起落库: 看门狗判失败时才知道该删哪个号上的哪条 RH 任务
                save_params(task['id'], {'_rb_task_id': task_id,
                                         'rb_account_used': str((account or {}).get('account_name') or '')})
            except Exception as e:  # noqa: BLE001
                log_fn('提交状态落库失败(忽略): %s' % e)
        log_fn('vip额度提交成功: task_id=%s isFree=%s 扣算力=%s'
               % (task_id, committed.get('is_free'), committed.get('rh_amount')))

    on_progress('等待生成…')
    record = {}
    t0 = time.time()
    while time.time() - t0 < POLL_MAX_WAIT_S:
        time.sleep(POLL_INTERVAL_S)
        try:
            record = client.task_detail(task_id)
        except RbError as e:
            log_fn('轮询异常(继续): %s' % e)
            continue
        status = str(record.get('task_status') or record.get('taskStatus') or '').upper()
        if status in ('SUCCESS', 'COMPLETED', 'FINISHED', 'DONE'):
            break
        if status in ('FAILED', 'FAILURE', 'ERROR', 'CANCELLED', 'ABORT'):
            _drop_rh_task(client, task_id, task, '失败收尾')
            raise RuntimeError('vip额度任务失败: %s'
                               % (record.get('task_result_desc') or record.get('taskResultDesc') or status))
    else:
        _drop_rh_task(client, task_id, task, '失败收尾')
        raise RuntimeError('vip额度任务超时')

    url = client.output_video(record)
    if not url:
        _drop_rh_task(client, task_id, task, '失败收尾')
        raise RuntimeError('任务成功但未返回成片地址')
    dest_dir = str(params.get('dest_dir') or '').strip() or paths.downloads_dir()
    if not os.path.isdir(dest_dir):
        os.makedirs(dest_dir, exist_ok=True)
    final = os.path.join(dest_dir, os.path.basename(url.split('?')[0]) or ('rb_free_%s.mp4' % task_id))
    local, _size = download_file(url, final, DL_TIMEOUT_S)
    # ★ 拿到成片 → 当日次数 +1(2026-12-23 客户口径: 跑失败的不占次数)
    _count_task_once(api, account, platform, task['id'])
    # 拿到视频 → 删掉 RH 上那条任务(RH 每号只留 ~10 条, 留着建不了单)
    _drop_rh_task(client, task_id, task, '已拿到成片')
    try:
        snap = client.free_snapshot()
        fv_left = int(snap.get('free_video_remaining') or 0)
    except Exception:  # noqa: BLE001
        snap = {}
        fv_left = 0
    return {
        'ok': True, 'type': 'ai_rb', 'files': [local], 'files_wm': [],
        'videos': [url], 'model': model.get('name') or '',
        'rb_task_id': task_id, 'rh_task_id': task_id, 'media_path': local,
        'lastText': 'RBvip额度 · %s' % (model.get('name') or ''),
        'points_used': round(points_used, 2),
        'paid_used': round(max(0.0, points_used), 2),
        'billing_sec': 0, 'duration_sec': 0, 'free_video_remaining': fv_left,
        'model_name': str(model.get('name') or ''),
    }

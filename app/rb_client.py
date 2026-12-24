# -*- coding: utf-8 -*-
"""RB工作流 · RunningHub 国内/国际 平台客户端(协议已对 runninghub.cn 实测跑通)。

本文件是「AI视频助手」(youxiang) 原版逻辑的 1:1 移植 + 实测校正, 关键结论:

① 登录: 密码 MD5 → POST /uc/pwdLogin(国内, 字段 **mobile**) / POST /uc/abroad/pwdLogin(国际, 字段 email)
   → 返回 access_token(JWT), 用户 id = JWT 的 sub(不是接口返回的)
② 账号校验: POST /uc/getUserInfo {"userId": <jwt.sub>}   ← 必须 POST + userId, GET 一律 PARAMS_INVALID
③ API KEY:  POST /uc/apiKey/get  {"userId": <jwt.sub>}
   → normalApiKey 返回是**打码的**(如 6e4c****b21c);
     要拿全量 KEY 走: GET /uc/openapi/reset → data 就是完整 KEY
   (原版就是靠 [\\s*•●…] 掩码判断来触发 reset)
④ **免积分的真机制**(实测): POST /api/welfare/summary → data.freeVideo = {remaining, entry, modelKey, modelNames}
   每账号 1 次vip视频额度(freeVideo) + 3 次vip图片(freeImage) + 每日积分(dailyGift, 30 POINT/天)
   → POST /api/welfare/daily-gift/claim 领每日积分(原版在 414 算力不足时自动领+重试)
⑤ MiniMax-H3 走「快速创作 SKU」通道(实测成功, isFree=true / rhAmount=0 / cashAmount=0):
   POST /api/qc/v2/models                      → 模型目录(含 bindingId/skuId/字段定义 mappedApiParamKey)
   POST /task/quick-creation/prepare  {skuId,bindingId,categoryId,params} → {prepareToken, feePreview}
        feePreview.free / welfareFree / freeQuotaRemaining / requiredRhAmount 决定扣不扣算力
   POST /task/quick-creation/commit  {prepareToken, createRequest}          → {taskId}
   POST /task/quick-creation/list    {taskId} → {records:[{taskStatus, outputList:[{fileUrl}]}]}
⑥ 原版那套「工作流模式」也保留(1:1): /api/workflow/getContent → /api/workflow/copy(copyMode=1)
   → /task/connect + /task/create(promptContent) → /api/output/v2/history
   用于跑任意第三方 ComfyUI 工作流(含 MiniMaxH3ReferenceToVideo 节点)。
"""

import base64
import hashlib
import json
import os
import re
import time
import uuid

import requests

RH_ORIGINS = {
    'rh_cn':   'https://www.runninghub.cn',
    'rh_intl': 'https://www.runninghub.ai',
}
PLATFORM_LABELS = {
    'rh_cn':   'RH国内',
    'rh_intl': 'RH国际',
    'aisi':    '爱思',
    'vidu':    'Vidu',
}
RH_USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                 '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36')
VIDU_ORIGIN = 'https://service.vidu.cn'

# 终态(与原版 _web_is_failed / _web_is_generating 同口径)
_FAILED_WORDS = ('FAILED', 'FAILURE', 'ERROR', 'OOM', 'OUT_OF_MEMORY', 'CANCEL',
                 'ABORT', 'TERMINAT', 'STOP', '失败', '错误', '取消', '终止')
_DONE_WORDS = ('SUCCESS', 'COMPLETED', 'FINISHED', 'DONE', '成功', '完成')
# KEY 打码字符(原版: [\s*•●…]|\.\.\.)
_MASKED_KEY = re.compile(r'[\s*•●…]|\.\.\.')


class RbError(RuntimeError):
    """RB 平台调用失败。"""


def _is_rate_limited(error) -> bool:
    """官网限流(429 / FREQUENT_OPERATIONS)判定 —— 不当成网络故障。"""
    text = str(error or '')
    return bool(re.search(r'429|FREQUENT_OPERATIONS|TOO_MANY_REQUESTS|RATE_LIMIT|'
                          r'操作频繁|操作过于频繁|请求过于频繁|请求频繁', text, re.I))


class RbLoginError(RbError):
    """登录/凭据问题(可引导用户重登)。"""


def _b64url_decode(text):
    pad = '=' * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def rh_user_id(token):
    """从 JWT access_token 里取 user id(sub)。

    原版 _rh_user_id: 失败抛「登录凭据无效，请重新登录 RH国际」。
    """
    try:
        payload = json.loads(_b64url_decode(str(token).split('.')[1]).decode('utf-8'))
        uid = str(payload.get('sub') or '').strip()
        if uid:
            return uid
    except Exception:  # noqa: BLE001
        pass
    raise RbLoginError('登录凭据无效, 请重新登录')


def _nonce():
    ts = '%x' % int(time.time() * 1000)
    return '%s-%s' % (ts, uuid.uuid4().hex)


def _response_value(payload, names):
    """在若干信封形态里找第一个非空值(原版 _web_response_value)。"""
    if not isinstance(payload, dict):
        return None
    for name in names:
        if name in payload and payload[name] not in (None, ''):
            return payload[name]
    for key in ('data', 'result', 'content'):
        sub = payload.get(key)
        if isinstance(sub, dict):
            for name in names:
                if name in sub and sub[name] not in (None, ''):
                    return sub[name]
    return None


def _decode_json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    return value


def _task_age(rec: dict, now: float = 0.0) -> int:
    """任务年龄(秒)。createTime 认 'YYYY-MM-DD HH:MM:SS' 和 epoch 秒/毫秒。"""
    now = float(now or time.time())
    ts = rec.get('createTime') if isinstance(rec, dict) else None
    if ts in (None, ''):
        return 0
    try:
        num = float(ts)
        if num > 1e11:          # epoch 毫秒
            return int(now - num / 1000.0)
        if num > 1e8:           # epoch 秒
            return int(now - num)
    except (TypeError, ValueError):
        pass
    try:
        return int(now - time.mktime(time.strptime(str(ts)[:19], '%Y-%m-%d %H:%M:%S')))
    except Exception:
        return 0



class RbBannedError(RbError):
    """RH 风控封号(code=333「账号违反用户协议, 已被限制登录」)。

    这是**终态**: 重新登录没用, 只能换号 → 上层必须立刻停止给这个号派单。
    """


# 风控封号的固定返回码 + 特征文案(与 rb_guard._BANNED_HINTS 同口径)
BANNED_CODES = ('333',)
BANNED_HINTS = ('账号违反用户协议', '已被限制登录', '限制登录', '违反用户协议',
                'USER_BANNED', 'ACCOUNT_BANNED', '已被封禁', '账号已被封')


def _all_strings(obj, out=None, depth=0):
    """递归收集响应里的所有字符串(封号文案可能藏在 data/result/message 里)。"""
    if out is None:
        out = []
    if depth > 6:
        return out
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for key in ('msg', 'message', 'data', 'result', 'content', 'error', 'code'):
            if key in obj:
                _all_strings(obj.get(key), out, depth + 1)
        for key, val in obj.items():
            if key not in ('msg', 'message', 'data', 'result', 'content', 'error', 'code'):
                _all_strings(val, out, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for val in obj:
            _all_strings(val, out, depth + 1)
    return out


def _has_banned_code(obj, depth=0) -> bool:
    """响应里任何一层的 code == 333 都算封号(信封形态不固定)。"""
    if depth > 6:
        return False
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key == 'code' and str(val).strip() in BANNED_CODES:
                return True
            if _has_banned_code(val, depth + 1):
                return True
    elif isinstance(obj, (list, tuple)):
        return any(_has_banned_code(val, depth + 1) for val in obj)
    return False


def banned_reason(payload) -> str:
    """RH 响应体 → 被风控封号的原因文案(空串 = 没封)。

    两种认法:
      ① code == 333(RH 封号的固定码)
      ② 响应里任何地方出现「账号违反用户协议 / 已被限制登录」这类文案
    """
    if not isinstance(payload, dict):
        return ''
    code = str(payload.get('code', '') or '').strip()
    if code in BANNED_CODES or _has_banned_code(payload):
        for text in _all_strings(payload):
            if text.strip():
                return text.strip()[:160]
        return 'code=333(账号已被平台限制登录)'
    for text in _all_strings(payload):
        for hint in BANNED_HINTS:
            if hint in text:
                return text.strip()[:160]
    return ''


class RhClient:
    """RunningHub 单平台会话(国内/国际同一套接口, 仅 origin 与登录字段不同)。"""

    def __init__(self, platform: str, token: str = '', team_id: str = ''):
        if platform not in RH_ORIGINS:
            raise ValueError('不支持的平台: %s' % platform)
        self.platform = platform
        self.origin = RH_ORIGINS[platform]
        self.token = token or ''
        self.team_id = str(team_id or '')
        self.session = requests.Session()
        # 原版 RhClient.__init__ 的会话头(逐字对齐)
        self.session.headers.update({
            'User-Agent': RH_USER_AGENT,
            'Origin': self.origin,
            'Referer': self.origin + '/zh-cn',
            'Accept': 'application/json, text/plain, */*',
            'client': 'WEB',
            'x-rh-lang': 'zh',
            'user-language': 'zh_CN',
        })
        if self.token:
            self.session.headers['Authorization'] = 'Bearer ' + self.token
        # 团队 id(浏览器登录抓到 currentTeamId 时带; 原版 web-session 同款)
        if self.team_id and self.team_id not in ('0', 'null', 'undefined'):
            self.session.headers['X-Team-Id'] = self.team_id

    # ── 底层(对齐原版 RhClient.request) ────────────────────────
    def request(self, method: str, endpoint: str, body=None, headers=None,
                raw: bool = False, timeout: int = 30):
        params = {'_%s_request_nonce' % self.platform: _nonce()}
        hdr = dict(headers or {})
        hdr['X-%s-Request-ID' % self.platform.upper()] = _nonce()
        url = self.origin + endpoint
        try:
            resp = self.session.request(method, url, json=body, params=params,
                                        headers=hdr, timeout=timeout,
                                        allow_redirects=False)
        except requests.RequestException as e:
            raise RbError('%s 请求失败: %s' % (PLATFORM_LABELS.get(self.platform, self.platform), e))
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            raise RbError('接口返回了无效数据')
        # ★ 风控封号(2026-12-24): RH 返回 code=333「账号违反用户协议, 已被限制登录」
        #   任何接口都可能撞上(登录、查额度、建单…) → 在最底层就抛专用异常,
        #   上层统一按「封号」处理: 标 banned + 立刻停止派单。
        reason = banned_reason(payload)
        if reason:
            raise RbBannedError('账号已被平台限制登录(%s): %s'
                                % (PLATFORM_LABELS.get(self.platform, self.platform), reason))
        return resp.status_code, payload

    def post(self, endpoint: str, body=None, headers=None, timeout: int = 30):
        return self.request('POST', endpoint, body if body is not None else {},
                            headers, timeout=timeout)

    def get(self, endpoint: str, headers=None, timeout: int = 30):
        return self.request('GET', endpoint, None, headers, timeout=timeout)

    # ── 登录 / 账号 ───────────────────────────────────────────
    @classmethod
    def login(cls, platform: str, account: str, password: str, timeout: int = 20):
        """账号密码自动登录(密码只发 MD5)。

        国内 /uc/pwdLogin 用 mobile 字段; 国际 /uc/abroad/pwdLogin 用 email 字段。
        """
        account = (account or '').strip()
        password = password or ''
        if not account or not password:
            raise RbLoginError('请输入账号和密码')
        pwd_hash = hashlib.md5(password.encode('utf-8')).hexdigest()
        client = cls(platform)
        if platform == 'rh_cn':
            endpoint = '/uc/pwdLogin'
            body = {'mobile': account, 'password': pwd_hash, 'channel': None, 'inviteCode': None}
        else:
            endpoint = '/uc/abroad/pwdLogin'
            body = {'email': account, 'password': pwd_hash}
        status, result = client.request('POST', endpoint, body, timeout=timeout)
        token = _response_value(result, ('access_token', 'accessToken'))
        if not token:
            msg = str(result.get('msg') or result.get('message') or '')
            # 被封号(request 里已经抛了, 这里再兜一层, 防止响应形态变)
            reason = banned_reason(result)
            if reason:
                raise RbBannedError('账号已被平台限制登录(%s): %s'
                                    % (PLATFORM_LABELS.get(platform, platform), reason))
            code = str(result.get('code', '0'))
            if 'CAPTCHA_VERIFY_ERROR' in (msg + code).upper():
                raise RbLoginError('官网要求图形验证, 请在浏览器完成验证后重试')
            if 'PASSWORD_INCORRECT' in (msg + code).upper():
                raise RbLoginError('账号或密码不正确')
            raise RbLoginError('%s 登录失败: %s' % (PLATFORM_LABELS.get(platform, platform),
                                                 msg or ('HTTP %s' % status)))
        client.token = str(token)
        client.session.headers['Authorization'] = 'Bearer ' + client.token
        return client

    def check_account(self):
        """核对登录态与账号(原版: userId 来自 JWT, 与接口返回的 id 不一致直接报错)。"""
        uid = rh_user_id(self.token)
        status, result = self.post('/uc/getUserInfo', {'userId': uid})
        info = result.get('data')
        if not isinstance(info, dict):
            raise RbLoginError('账号信息响应无效, 请重新登录')
        user_id = str(info.get('id') or '')
        email = str(info.get('email') or '')
        mobile = str(info.get('mobile') or '')
        if not user_id and not email and not mobile:
            raise RbLoginError('账号信息响应无效, 请重新登录')
        if user_id and user_id != uid:
            raise RbLoginError('登录凭据与账号信息不匹配')
        return {'user_id': user_id or uid, 'email': email, 'mobile': mobile,
                'nickname': str(info.get('nickName') or ''),
                'member_type': str((info.get('memberInfo') or {}).get('userType') or ''),
                'virtual_coin': int(info.get('virtualCoin') or 0)}

    def api_key(self, reset: bool = False):
        """取完整 API KEY。

        /uc/apiKey/get 返回的是打码值(6e4c****b21c) → 走 GET /uc/openapi/reset 拿全量
        (原版就是靠掩码判断触发 reset, 逻辑一致)。
        """
        uid = rh_user_id(self.token)
        status, result = self.post('/uc/apiKey/get', {'userId': uid})
        data = result.get('data')
        if not isinstance(data, dict):
            raise RbError('账号配置响应无效, 无法确认是否需要创建 KEY')
        key = str(data.get('normalApiKey') or '')
        if key and not _MASKED_KEY.search(key) and not reset:
            return key
        status, result = self.get('/uc/openapi/reset')
        full = str(result.get('data') or '')
        if full and not _MASKED_KEY.search(full):
            return full
        status, result = self.post('/uc/apiKey/createConsumer', {})
        full = str(result.get('data') or '')
        if full and not _MASKED_KEY.search(full):
            return full
        raise RbError('未能获取完整 API KEY, 请在账号页重新登录/检测')

    # ── 福利 / 积分 ───────────────────────────────────────────
    def welfare(self):
        """POST /api/welfare/summary —— vip额度与每日积分现状。"""
        status, result = self.post('/api/welfare/summary', {})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        return {
            'daily_gift': data.get('dailyGift') or {},
            'free_video': data.get('freeVideo') or {},
            'free_image': data.get('freeImage') or {},
            'member': data.get('member') or {},
        }

    def point_summary(self):
        """POST /uc/point/summary —— 积分余额(余额/活动/赠送分桶)。"""
        status, result = self.post('/uc/point/summary', {})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        return {
            'balance_point': float(data.get('balancePoint') or 0),
            'activity_point': float(data.get('activityPoint') or 0),
            'paid_point': float(data.get('paidPoint') or 0),
            'expire_at': str(data.get('nearestExpireTime') or ''),
        }

    def refresh_session(self, refresh_token: str, timeout: int = 20):
        """POST /uc/token/refresh —— 用刷新令牌换新的 access token。

        RH 的 access token 是短期 JWT; 浏览器登录抓到 Rh-Refreshtoken 后,
        靠这个接口续期, 客户不用反复登录。
        """
        token = str(refresh_token or '').strip()
        if not token:
            raise RbError('没有刷新令牌, 需要重新登录')
        status, result = self.post('/uc/token/refresh', {'refreshToken': token}, timeout=timeout)
        if str(result.get('code', '0')) != '0':
            raise RbError('刷新登录态失败: %s' % (result.get('msg') or status))
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        access = str(data.get('access_token') or '')
        if not access:
            raise RbError('刷新登录态未返回新 token')
        expires = 0
        try:
            import base64 as _b64
            import json as _json
            payload = access.split('.')[1]
            payload += '=' * (-len(payload) % 4)
            claims = _json.loads(_b64.urlsafe_b64decode(payload).decode('utf-8', 'replace'))
            expires = int(claims.get('exp') or 0)
        except Exception:  # noqa: BLE001
            expires = 0
        return {'token': access,
                'refresh_token': str(data.get('refresh_token') or token),
                'expires_at': expires,
                'identify': str(data.get('identify') or '')}

    def session_expires_in(self, token: str) -> int:
        """access token 还能用多少秒(读 JWT 的 exp; 读不到返回 -1)。"""
        try:
            import base64 as _b64
            import json as _json
            payload = str(token or '').split('.')[1]
            payload += '=' * (-len(payload) % 4)
            claims = _json.loads(_b64.urlsafe_b64decode(payload).decode('utf-8', 'replace'))
            exp = int(claims.get('exp') or 0)
        except Exception:  # noqa: BLE001
            return -1
        if not exp:
            return -1
        return exp - int(time.time())

    def pool_status(self):
        """账号池状态汇总: 积分余额 + vip额度(供客户端显示「哪个号还能跑」)。"""
        out = {'points': {}, 'free_video': {}, 'free_image': {}, 'daily_gift': {}}
        try:
            out['points'] = self.point_summary()
        except RbError as e:
            out['points'] = {'error': str(e)}
        try:
            welfare = self.welfare()
            out['free_video'] = welfare.get('free_video') or {}
            out['free_image'] = welfare.get('free_image') or {}
            out['daily_gift'] = welfare.get('daily_gift') or {}
        except RbError as e:
            out['free_video'] = {'error': str(e)}
        return out

    def free_snapshot(self):
        """vip额度统一快照(2026-12-14)。

        把「还剩多少vip额度」一次拉齐, 字段与总后台 rb_free_quota 表一一对应:
          freeVideo  福利vip视频额度(RH 快速创作模型专用; total/used/remaining 由官网给) → 真·0 积分
          dailyGift  每日赠送积分桶(每天 30 分)             → 只扣赠送桶
          newbieTask 新人任务赠送(一次性)                  → 一次性
          activityPoint / paidPoint  两个积分桶余额(vip通道里 paidPoint 必须不动)
        """
        out = {
            'platform': getattr(self, 'platform', ''),
            'account_name': '',
            'free_video_total': 0, 'free_video_used': 0, 'free_video_remaining': 0,
            'free_video_model': '', 'free_image_remaining': 0,
            'daily_gift_amount': '', 'daily_gift_granted': 0, 'daily_gift_expire': '',
            'activity_point': 0.0, 'paid_point': 0.0, 'balance_point': 0.0,
            'newbie_status': '', 'newbie_point': '',
            'free_period_no': 0, 'free_period_end': '',
            'status': 'idle', 'error': '',
        }
        try:
            status, result = self.post('/api/welfare/summary', {})
            data = result.get('data') if isinstance(result.get('data'), dict) else {}
            gift = data.get('dailyGift') or {}
            fv = data.get('freeVideo') or {}
            fi = data.get('freeImage') or {}
            fp = data.get('freePeriod') or {}
            nb = data.get('newbieTask') or {}
            names = fv.get('modelNames') or []
            out.update({
                'free_video_total': int(fv.get('total') or 0),
                'free_video_used': int(fv.get('used') or 0),
                'free_video_remaining': int(fv.get('remaining') or 0),
                'free_video_model': str(names[0] if names else (fv.get('modelKey') or '')),
                'free_image_remaining': int(fi.get('remaining') or 0),
                'daily_gift_amount': str(gift.get('amount') or ''),
                'daily_gift_granted': 1 if gift.get('granted') else 0,
                'daily_gift_expire': str(gift.get('expireTime') or ''),
                'newbie_status': str(nb.get('status') or ''),
                'newbie_point': str(nb.get('point') or ''),
                'free_period_no': int(fp.get('periodNo') or 0),
                'free_period_end': str(fp.get('endTime') or ''),
            })
        except RbError as e:
            # 2026-12-14: 官网限流(429)不是账号故障 —— 别把它当成"这个号不能用"。
            # 光影AI 0.4.25「修复无法免费使用问题」就是栽在这里: 领取每日赠送被限流后
            # 账号被判成异常 → vip通道整条链断掉。这里单独标记, 编排器照常排它。
            if _is_rate_limited(e):
                out['status'] = 'rate_limited'
                out['error'] = '官网操作频繁, 稍后重试'
            else:
                out['status'] = 'error'
                out['error'] = str(e)[:200]
        try:
            pts = self.point_summary()
            out['activity_point'] = float(pts.get('activity_point') or 0)
            out['paid_point'] = float(pts.get('paid_point') or 0)
            out['balance_point'] = float(pts.get('balance_point') or 0)
        except RbError as e:
            if out['status'] != 'rate_limited':
                out['status'] = 'error'
                out['error'] = (out['error'] + ' ' + str(e))[:200]
        return out

    def claim_daily_gift(self):
        """领每日vip积分(原版 /api/welfare/daily-gift/claim, 最多 3 次×3s)。"""
        status, result = self.post('/api/welfare/summary', {})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        if (data.get('dailyGift') or {}).get('granted'):
            return False
        for _ in range(3):
            status, payload = self.post('/api/welfare/daily-gift/claim', {})
            if status == 200 and str(payload.get('code', '0')) in ('0', '200'):
                sub = payload.get('data')
                if sub is True or (isinstance(sub, dict) and sub.get('success') is True):
                    return True
            if status in (408, 429) or status >= 500:
                time.sleep(3)
                continue
            break
        return False

    # ── 模型目录(快速创作 SKU) ────────────────────────────────
    def models(self, model_key: str = ''):
        """POST /api/qc/v2/models —— 模型目录(含 bindingId/skuId/字段定义)。

        返回 [{bindingId, skuId, name, fields:[{fieldKey, mappedApiParamKey, options, defaultValue}], pricing}]
        """
        status, result = self.post('/api/qc/v2/models', {'modelKey': model_key} if model_key else {})
        data = result.get('data')
        out = []
        if not isinstance(data, dict):
            return out

        def walk(node):
            if isinstance(node, dict):
                if node.get('type') == 'model' and node.get('skuId'):
                    out.append(node)
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(data)
        return out

    # ── 快速创作(SKU)建单 ─────────────────────────────────────
    def prepare(self, sku_id: str, binding_id: str, category_id: str, params: dict):
        """POST /task/quick-creation/prepare → {prepareToken, feePreview}。

        feePreview.free / welfareFree / freeQuotaRemaining / requiredRhAmount
        决定这次是否扣算力 —— 免积分就是看这里。
        """
        request = {
            'skuId': str(sku_id),
            'bindingId': str(binding_id),
            'categoryId': str(category_id),
            'params': params,
            'skipProjectAutoCreate': True,
        }
        status, result = self.post('/task/quick-creation/prepare', request, timeout=40)
        if str(result.get('code', '0')) != '0':
            raise RbError('建单准备失败: %s' % (result.get('msg') or status))
        data = result.get('data') or {}
        token = str(data.get('prepareToken') or '')
        if not token:
            raise RbError('建单准备未返回 prepareToken')
        return token, data.get('feePreview') or {}, request

    def commit(self, prepare_token: str, request: dict):
        """POST /task/quick-creation/commit → {taskId, isFree, rhAmount, cashAmount}。"""
        status, result = self.post('/task/quick-creation/commit',
                                   {'prepareToken': prepare_token, 'createRequest': request},
                                   timeout=40)
        if str(result.get('code', '0')) != '0':
            raise RbError('任务提交失败: %s' % (result.get('msg') or status))
        data = result.get('data') or {}
        task_id = str(data.get('taskId') or '')
        if not task_id:
            raise RbError('任务提交失败: 未返回任务编号')
        return {'task_id': task_id,
                'is_free': bool(data.get('isFree')),
                'rh_amount': data.get('rhAmount'),
                'cash_amount': data.get('cashAmount'),
                'task_status': str(data.get('taskStatus') or ''),
                'fee_preview': data.get('feePreview') or {}}

    def task_detail(self, task_id: str):
        """POST /task/quick-creation/list → {taskStatus, outputList, taskName, ...}。"""
        status, result = self.post('/task/quick-creation/list', {'taskId': str(task_id)})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        records = data.get('records') or []
        return records[0] if records else {}

    def output_video(self, record):
        """从任务记录里取视频直链。"""
        for item in (record.get('outputList') or []):
            url = str(item.get('fileUrl') or '')
            if url and ('.mp4' in url.lower() or str(item.get('outputType') or '').lower() == 'mp4'):
                return url
        for item in (record.get('outputList') or []):
            url = str(item.get('fileUrl') or '')
            if url:
                return url
        return ''

    # ── 工作流模式(原版 1:1) ──────────────────────────────────
    def get_workflow_content(self, workflow_id: str):
        status, result = self.post('/api/workflow/getContent',
                                   {'workflowId': str(workflow_id), 'contentType': 'json'})
        if str(result.get('code', '0')) != '0':
            raise RbError('获取工作流失败: %s' % (result.get('msg') or status))
        data = result.get('data')
        if not isinstance(data, dict):
            raise RbError('获取工作流失败: 响应缺少 data')
        return data

    def resolve_workflow(self, workflow_id: str, account_id: str = ''):
        """把公共工作流复制到当前账号名下(RH 要求工作流归属本人才能建单)。"""
        workflow_id = str(workflow_id or '').strip()
        if not workflow_id:
            raise RbError('当前模型未配置有效的工作流编号')
        data = self.get_workflow_content(workflow_id)
        owner = str(data.get('userId') or '')
        if account_id and owner and owner == account_id:
            return str(data.get('id') or workflow_id)
        status, result = self.post('/api/workflow/copy',
                                   {'workflowId': workflow_id, 'copyMode': 1},
                                   headers={'client': 'WEB'})
        if str(result.get('code', '0')) != '0':
            raise RbError('参考工作流失败: %s' % (result.get('msg') or status))
        copied = result.get('data') if isinstance(result.get('data'), dict) else {}
        new_id = str(copied.get('id') or '')
        if not new_id:
            raise RbError('参考工作流未返回有效编号')
        if account_id:
            check = self.get_workflow_content(new_id)
            if str(check.get('userId') or '') != account_id:
                raise RbError('参考后的工作流不属于当前账号')
        return new_id

    def build_prompt(self, workflow_id: str):
        """取工作流 → 还原成 RH 建单用的 prompt(原版 _web_prompt_content)。"""
        from .rb_workflow import workflow_to_prompt
        data = self.get_workflow_content(workflow_id)
        workflow = _decode_json(_response_value(
            data, ('workflowContent', 'workflow_content', 'workflowJson', 'workflow')) or data)
        prompt = _decode_json(_response_value(
            data, ('promptContent', 'prompt_content', 'promptJson', 'prompt_json',
                   'promptData', 'prompt_data', 'prompt')))
        if isinstance(prompt, dict) and isinstance(prompt.get('prompt'), dict):
            prompt = prompt['prompt']
        elif isinstance(prompt, dict) and isinstance(prompt.get('output'), dict):
            prompt = prompt['output']
        if not isinstance(prompt, dict):
            prompt = workflow_to_prompt(workflow)
        if not isinstance(prompt, dict):
            raise RbError('工作流没有可提交的任务内容')
        return prompt, workflow

    # ── 工作流导入/保存(厂商同款三步: create → setContent → getContent) ──
    def create_workflow(self, name: str) -> str:
        """POST /api/workflow/create —— 在本账号名下新建一个工作流。

        厂商(光影AI)导入内置工作流就是这么做的: 先 create 拿到编号, 再 setContent
        把图存进去。**只 upload 文件是不够的** —— RH 会回
        WORKFLOW_NOT_SAVED_OR_NOT_RUNNING(工作流没保存/没在跑状态)。
        """
        status, result = self.post('/api/workflow/create',
                                   {'workflowName': str(name or 'RB工作流')[:80]})
        if str(result.get('code', '0')) != '0':
            raise RbError('新建工作流失败: %s' % (result.get('msg') or status))
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        wid = str(data.get('id') or data.get('workflowId') or '')
        if not wid:
            raise RbError('新建工作流没有返回编号')
        return wid

    def save_workflow_content(self, workflow_id: str, graph, prompt=None,
                              attempts: int = 5, gap: float = 2.0) -> None:
        """POST /api/workflow/setContent —— 把工作流内容(含本次参数)存进 RH。

        刚 create 出来的工作流在 RH 上要一会儿才落库, 立刻存会回 NOT_FOUND
        (2026-12-16 第一次用新档位时踩到) → 这里重试几次。
        """
        last = ''
        for attempt in range(max(1, int(attempts))):
            try:
                return self._save_workflow_content_once(workflow_id, graph, prompt)
            except RbError as e:
                last = str(e)
                if 'NOT_FOUND' not in last.upper() and 'WORKFLOW' not in last.upper():
                    raise
                time.sleep(gap)
        raise RbError('保存工作流内容失败: %s' % last)

    def _save_workflow_content_once(self, workflow_id: str, graph, prompt=None) -> None:
        """POST /api/workflow/setContent —— 把工作流内容(含本次参数)存进 RH。

        不做这一步, /task/create 会回 WORKFLOW_NOT_SAVED_OR_NOT_RUNNING。
        promptContent 的结构与厂商一致:
            {client_id:'', prompt:<API prompt>, extra_data:{extra_pnginfo:{workflow:<图>}}, number:0}
        """
        content = json.dumps(graph, ensure_ascii=False)
        prompt_content = json.dumps({
            'client_id': '', 'prompt': prompt or {},
            'extra_data': {'extra_pnginfo': {'workflow': graph}},
            'number': 0,
        }, ensure_ascii=False)
        status, result = self.post('/api/workflow/setContent', {
            'workflowId': str(workflow_id),
            'workflowContent': content,
            'promptContent': prompt_content,
        })
        if str(result.get('code', '0')) != '0':
            raise RbError('保存工作流内容失败: %s' % (result.get('msg') or status))

    def read_workflow_content(self, workflow_id: str) -> dict:
        """POST /api/workflow/getContent —— 读回核验(厂商存完都要读一次)。"""
        status, result = self.post('/api/workflow/getContent',
                                   {'workflowId': str(workflow_id)})
        if str(result.get('code', '0')) != '0':
            raise RbError('读回工作流失败: %s' % (result.get('msg') or status))
        data = result.get('data')
        return data if isinstance(data, dict) else {}

    def comfy_access_key(self, task_id: str = '') -> str:
        """POST /api/instance/access/auth —— 拿 ComfyUI 会话授权(厂商同款)。

        失败任务的产物不会登记到输出历史(fileUrl=null), 只能靠这个授权去
        ComfyUI 的 /view 按文件名取原文件 —— 厂商就是用浏览器会话这么取的。
        """
        try:
            status, result = self.post('/api/instance/access/auth',
                                       {'taskId': str(task_id or '')})
            data = result.get('data') if isinstance(result.get('data'), dict) else {}
            return str(data.get('accessKey') or '')
        except RbError:
            return ''

    def instance_history(self, task_id: str, workflow_id: str = '',
                         identify: str = '') -> list:
        """GET /history/<taskId> -- ComfyUI 实例里那条 prompt 的产物(厂商同款)。

        退积分模式的关键: 任务失败 -> RH **不登记**产物(fileUrl=null) -> 成片只在
        ComfyUI 实例里 -> 厂商就靠这条把原件捞出来(web-session.js taskHistory)。
        鉴权用实例授权 accessKey(Rh-Comfy-Auth) + 账号标识(Rh-Identify)。
        注意: 实例释放后这条就空了 -> 它只是兜底, 主路是实时的 executed 事件。
        """
        task_id = str(task_id or '').strip()
        if not task_id:
            return []
        try:
            access_key = self.comfy_access_key(task_id) or ''
        except Exception:  # noqa: BLE001
            access_key = ''
        if not access_key:
            return []
        try:
            from urllib.parse import quote, urlencode
        except ImportError:  # pragma: no cover
            return []
        query = [('Rh-Comfy-Auth', access_key), ('Rh-Identify', str(identify or ''))]
        if workflow_id:
            query.append(('workflowId', str(workflow_id)))
        path = '/history/%s?%s' % (quote(task_id), urlencode(query))
        try:
            status, result = self.request('GET', path, None, None, timeout=30)
        except RbError:
            return []
        if status != 200 or not isinstance(result, dict):
            return []
        rec = result.get(task_id)
        if not isinstance(rec, dict):
            return []
        outs = rec.get('outputs')
        if not isinstance(outs, dict):
            return []
        out = []
        for node_id, o in outs.items():
            if not isinstance(o, dict):
                continue
            for kind in ('gifs', 'videos', 'video', 'images', 'files'):
                for f in (o.get(kind) or []):
                    if not isinstance(f, dict) or not f.get('filename'):
                        continue
                    out.append({
                        'filename': str(f.get('filename')),
                        'type': str(f.get('type') or 'output'),
                        'subfolder': str(f.get('subfolder') or ''),
                        'cos_url': str(f.get('cos_url') or ''),
                        'tos_url': str(f.get('tos_url') or ''),
                        'url': str(f.get('url') or ''),
                        'file_url': str(f.get('file_url') or ''),
                        'storage_url': str(f.get('storageUrl') or f.get('storage_url') or ''),
                        'node': str(node_id),
                        'kind': kind,
                    })
        return out

    def delete_task(self, task_id: str) -> bool:
        """POST /task/delete —— RH 账号只留 ~10 条任务历史, 满了就 CREATE_MAX_TASKS_LIMIT。

        2026-12-18 实测: /task/list 只回 10 条, 第 11 条建单直接被拒。
        """
        task_id = str(task_id or '').strip()
        if not task_id:
            return False
        try:
            status, result = self.post('/task/delete', {'taskId': task_id})
        except RbError:
            return False
        return str(result.get('code', '0')) == '0'

    def cleanup_tasks(self, keep: int = 3) -> int:
        """清掉这个号上已终态的旧任务, 只留最近 keep 条(留点给用户查历史)。

        不清就会撞 CREATE_MAX_TASKS_LIMIT 建不了单(退积分模式的任务全是失败态,
        越跑越多 → 第 11 条就锁死)。
        """
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': 50})
        except RbError:
            return 0
        records = ((result.get('data') or {}).get('records') or [])
        if len(records) <= int(keep):
            return 0
        records = sorted(records, key=lambda x: str(x.get('createTime') or ''),
                         reverse=True)
        removed = 0
        for rec in records[int(keep):]:
            tid = str(rec.get('taskId') or '')
            stt = str(rec.get('taskStatus') or '').upper()
            if not tid or stt in ('RUNNING', 'QUEUED', 'PENDING', 'WAITING',
                                  'SUBMITTING', 'CREATING'):
                continue
            if self.delete_task(tid):
                removed += 1
        return removed

    def purge_account_tasks(self, max_age: int = 3600, keep: int = 3) -> dict:
        """清理这个号上的任务列表(RH 每号只留 ~10 条, 不清就撞建单上限)。

        两种清理:
          ① **还在跑但超过 max_age 秒**的 → cancel + delete(卡死的老任务, 一直占着
             "在跑任务"名额; 客户那边表现成「这个号一直在跑任务」)
          ② **已终态**的 → 只留最近 keep 条, 其余 delete(历史越堆越多,
             第 11 条建单直接被拒 CREATE_MAX_TASKS_LIMIT)
        返回 {'stale': 删掉的卡死任务数, 'removed': 删掉的历史任务数}
        """
        out = {'stale': 0, 'removed': 0}
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': 50})
        except RbError:
            return out
        records = ((result.get('data') or {}).get('records') or [])
        running = ('RUNNING', 'QUEUED', 'PENDING', 'WAITING', 'SUBMITTING', 'CREATING')
        done = []
        now = time.time()
        for rec in records:
            if not isinstance(rec, dict):
                continue
            stt = str(rec.get('taskStatus') or '').upper()
            tid = str(rec.get('taskId') or '')
            if not tid:
                continue
            if stt in running:
                if _task_age(rec, now) < int(max_age):
                    continue            # 刚建的 / 还在正常跑 → 不动
                try:
                    self.cancel_task(tid)
                except Exception:  # noqa: BLE001
                    pass
                if self.delete_task(tid):
                    out['stale'] += 1
                continue
            done.append(rec)
        if len(done) > int(keep):
            done.sort(key=lambda x: str(x.get('createTime') or ''), reverse=True)
            for rec in done[int(keep):]:
                tid = str(rec.get('taskId') or '')
                if tid and self.delete_task(tid):
                    out['removed'] += 1
        return out

    def stale_tasks(self, older_than: int = 600) -> list:
        """这个号上**卡住**的任务(还在跑/排队, 且创建超过 older_than 秒)。

        我们退积分模式是"建单→拿文件→走人", 任务在 RH 上会一直挂"生成中",
        每次都占一个"在跑任务"名额 → 攒几个就撞 423 CREATE_MAX_TASKS_LIMIT。
        """
        out = []
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': 50})
        except RbError:
            return out
        now = time.time()
        for rec in ((result.get('data') or {}).get('records') or []):
            st = str(rec.get('taskStatus') or '').upper()
            if st not in ('RUNNING', 'QUEUED', 'PENDING', 'WAITING', 'SUBMITTING', 'CREATING'):
                continue
            ts = str(rec.get('createTime') or '')
            age = 0
            if ts:
                try:
                    age = now - time.mktime(time.strptime(ts[:19], '%Y-%m-%d %H:%M:%S'))
                except Exception:
                    age = 0
            if age and age < older_than:
                continue
            out.append({'task_id': str(rec.get('taskId') or ''), 'status': st, 'age': int(age)})
        return out

    def create_task_openapi(self, workflow_id: str, node_info_list=None,
                            api_key: str = '') -> str:
        """**厂商同款建单**: POST /task/openapi/create + nodeInfoList。

        厂商(rh-api.js createTask):
            body = { apiKey, workflowId, instanceType:'plus', nodeInfoList:[{nodeId,fieldName,fieldValue}] }
        与我们的 promptContent 信封是**两套额度池** ✓ → 走这条不会再撞 423 建单上限 ✓
        参数按 **节点 id + 控件名** 逐项写, 所以**图被剪枝也不影响参数生效** ✓✓
        """
        api_key = str(api_key or '')
        if not api_key:
            try:
                api_key = self.api_key()
            except Exception:
                api_key = ''
        body = {'apiKey': api_key, 'workflowId': str(workflow_id), 'instanceType': 'plus'}
        if node_info_list:
            body['nodeInfoList'] = list(node_info_list)
        try:
            status, result = self.post('/task/openapi/create', body, timeout=90)
        except RbError as e:
            raise RbError('OpenAPI 建单失败: %s' % e)
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        task_id = str(data.get('taskId') or '')
        if not task_id:
            raise RbError('OpenAPI 建单没拿到任务号: %s' % (result.get('msg') or result.get('code') or ''))
        return task_id

    def cancel_task_detail(self, task_id: str):
        """取消 RH 上的任务 → (ok, code, msg)。

        2026-12-23: 把 RH 接口的**原始返回**带出来 —— 取消失败时, 客户把日志发回来
        就能看到 RH 到底回了个什么(code/msg), 不用再猜。
        """
        try:
            status, result = self.post('/task/cancel', {'taskId': str(task_id)})
        except RbError as e:
            return False, '', str(e)[:160]
        code = str(result.get('code', '0'))
        msg = str(result.get('msg') or result.get('message') or '')[:160]
        return code in ('0', '200'), code, msg

    def cancel_task(self, task_id: str) -> bool:
        """取消 RH 上的任务(账号里堆了僵尸任务时用, 否则建单会被 423 挡)。"""
        ok, _code, _msg = self.cancel_task_detail(task_id)
        return ok

    def task_state(self, task_id: str):
        """这条 RH 任务现在的状态 → (status, running)。

        status = RH 上显示的任务状态(RUNNING/SUCCESS/FAILED/…)，
        running = True(还在跑) / False(已终态) / None(查不到, 别乱下结论)。
        """
        tid = str(task_id or '').strip()
        if not tid:
            return '', None
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': 50})
        except RbError:
            return '', None
        data = result.get('data')
        records = (data.get('records') if isinstance(data, dict) else data) or []
        if not records:
            return '', None            # 列表是空的 → 查不到
        for rec in records:
            if not isinstance(rec, dict):
                continue
            if str(rec.get('taskId') or '') != tid:
                continue
            st = str(rec.get('taskStatus') or rec.get('status') or '').upper()
            running = st in ('RUNNING', 'QUEUED', 'PENDING', 'WAITING',
                             'SUBMITTING', 'CREATING')
            return st, running
        return '', False               # 列表里没有它 → 已经跑完/失败, 不在跑

    def task_running_state(self, task_id: str):
        """这条 RH 任务现在还在跑吗? → True(还在跑) / False(已终态) / None(查不到)。

        2026-12-23: [RH清理] 日志以前一律写「取消未成功(可能已终态)」→
        客户分不清「自己早就跑完了(正常)」和「还在跑但取消不掉(真有问题)」。
        这个方法把两种情况分开。
        """
        st, running = self.task_state(task_id)
        return running

    def task_failure_detail(self, task_id: str) -> dict:
        """RH 上这条任务的失败详情 -> {state, exception_type, node_name, node_id, message, raw}。

        2026-12-24: 客户看到「netWssSvc 为空」根本不知道任务到底为什么挂的。
        RH 的 /task/list 记录里 taskResultDesc 带着完整失败详情(异常类型/节点/报错),
        这里解析出来放进日志 —— 客户发一行回来我们就能定位。
        """
        tid = str(task_id or '').strip()
        out = {'state': '', 'exception_type': '', 'node_name': '',
               'node_id': '', 'message': '', 'raw': ''}
        if not tid:
            return out
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': 50})
        except RbError:
            return out
        data = result.get('data')
        records = (data.get('records') if isinstance(data, dict) else data) or []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            if str(rec.get('taskId') or '') != tid:
                continue
            out['state'] = str(rec.get('taskStatus') or rec.get('status') or '')
            desc = rec.get('taskResultDesc')
            if isinstance(desc, str) and desc.strip():
                out['raw'] = desc[:600]
                try:
                    obj = json.loads(desc)
                except (ValueError, TypeError):
                    obj = None
                if isinstance(obj, dict):
                    out['exception_type'] = str(obj.get('exception_type') or '')[:80]
                    out['node_name'] = str(obj.get('node_name') or '')[:140]
                    out['node_id'] = str(obj.get('node_id') or '')[:20]
                    out['message'] = str(obj.get('exception_message') or '')[:300]
            return out
        return out

    def running_tasks(self, limit: int = 20) -> list:
        """列这个账号上还在跑/排队的任务(RH 建单上限用)。"""
        try:
            status, result = self.post('/task/list', {'page': 1, 'pageSize': int(limit)})
        except RbError:
            return []
        data = result.get('data')
        records = (data.get('records') if isinstance(data, dict) else data) or []
        out = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            st = str(rec.get('taskStatus') or rec.get('status') or '').upper()
            if st in ('RUNNING', 'QUEUED', 'PENDING', 'WAITING', 'SUBMITTING', 'CREATING'):
                out.append({'task_id': str(rec.get('taskId') or ''), 'status': st})
        return out

    def output_record(self, task_id: str) -> dict:
        """取任务的产物记录(getOutputs): {'fileUrl','outputName','outputType'}。"""
        try:
            status, result = self.post('/api/output/getOutputs', {'taskId': str(task_id)})
        except RbError:
            return {}
        data = result.get('data')
        records = (data.get('records') if isinstance(data, dict) else data) or []
        for rec in records:
            if isinstance(rec, dict) and (rec.get('fileUrl') or rec.get('outputName')):
                return rec
        return {}

    def raw_output(self, task_id: str, filename: str, subfolder: str = '',
                   identify: str = '') -> bytes:
        """从 ComfyUI 容器取**原始**输出文件(没有 RH 上传时盖的「RunningHub AI生成」水印)。

        必须趁容器还活着的时候取(任务刚结束那会儿), 晚了容器就被回收 → 404。

        ★ **先取 temp/**(2026-12-18 补): VHS 在 save_output=false 时把成片写进
          temp/ → 那才是无水印原件; output/ 里的是 RH 上传时盖过水印的成品。
          之前这里写死 type=output → 永远取不到原件, 只能退回带水印的件。
        """
        access = self.comfy_access_key(task_id)
        if not access:
            return b''
        for kind in ('temp', 'output'):
            data = self.comfy_view(filename, subfolder, access, identify, type=kind)
            if data:
                return data
        return b''

    def comfy_view(self, filename: str, subfolder: str = '', access_key: str = '',
                   identify: str = '', type: str = 'output') -> bytes:
        """GET /comfyui/view —— 取 ComfyUI 输出目录里的**原文件**字节(空 = 没拿到)。

        关键: RH 网页端的实例是同源反代 /comfyui/*, 原件要走
        /comfyui/view?filename=..&Rh-Comfy-Auth=..&Rh-Identify=.. (两个参数都要带),
        直接打 /view 是 404(平台根路由不是实例路由)。

        type = ComfyUI 的目录类型(2026-12-18 补):
          · 'temp'   —— VHS 在 **save_output=false** 时把成片写在这儿 → **无水印原件**
                        (RH 只给 output/ 目录的产物盖「RunningHub AI生成」水印)
          · 'output' —— RH 上传过的成品 → **带水印**
        """
        if not access_key:
            return b''
        params = {'filename': str(filename), 'subfolder': str(subfolder or ''),
                  'type': str(type or 'output'), 'Rh-Comfy-Auth': access_key}
        if identify:
            params['Rh-Identify'] = identify
        try:
            resp = self.session.get(self.origin + '/comfyui/view', params=params,
                                   headers={'Accept': '*/*', 'client': 'WEB',
                                            'User-Agent': 'Mozilla/5.0',
                                            'Referer': self.origin + '/zh-cn'},
                                   timeout=120)
        except requests.RequestException:
            return b''
        if resp.status_code != 200 or len(resp.content) < 1024:
            return b''
        return resp.content

    def upload(self, api_key: str, path: str):
        """POST /task/openapi/upload(原版同接口: multipart file + input=media)。"""
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1]
        if not ext or len(ext) > 9:
            ext = '.bin'
        upload_name = 'rh-media-%d%s' % (int(time.time() * 1000), ext)
        headers = {'User-Agent': 'Mozilla/5.0'}
        # 实测(2026-12-13 国内版): apiKey 必须放**表单字段**, 放 Bearer 头/查询参数
        # 都会返回 400 {"code":-1,"msg":"apiKey is required"}
        try:
            with open(path, 'rb') as fh:
                resp = self.session.post(
                    self.origin + '/task/openapi/upload',
                    files={'file': (upload_name, fh, 'application/octet-stream')},
                    data={'input': 'media', 'apiKey': api_key}, headers=headers, timeout=180)
        except (OSError, requests.RequestException) as e:
            raise RbError('素材上传失败: %s' % e)
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code != 200:
            raise RbError('素材上传失败 HTTP %s: %s'
                          % (resp.status_code, payload.get('msg') or payload.get('message') or ''))
        uploaded = _response_value(payload, ('fileName', 'file_name', 'name', 'path'))
        if not uploaded:
            raise RbError('素材上传未返回文件名')
        return str(uploaded)

    def submit_workflow(self, workflow_id: str, prompt: dict, instance_type: str = 'plus',
                        graph=None, client_id: str = ''):
        """工作流模式建单: /task/connect + /task/create(原版同协议)。

        2026-12-15 实测(真实 RH 账号): /task/create 的 promptContent 必须是**信封**:
            {client_id, prompt:<API prompt>, extra_data:{extra_pnginfo:{workflow:<图>}}, number:0}
        发裸 prompt 会被 RH 拒: 803 "Cannot invoke JsonObject.entrySet() because prompt is null"。
        (厂商 web-exec 就是这么发的。) 顶层同时带上 prompt 对象, 兼容只认顶层的老接口。
        """
        client_id = str(client_id or uuid.uuid4().hex)
        status, connected = self.post('/task/connect',
                                      {'workflowId': str(workflow_id), 'clientId': client_id})
        client_id = str(_response_value(connected, ('clientId', 'client_id')) or client_id)
        envelope = {
            'client_id': client_id,
            'prompt': prompt,
            'extra_data': {'extra_pnginfo': {'workflow': graph or {}}},
            'number': 0,
        }
        body = {
            'workflowId': str(workflow_id),
            'prompt': prompt,
            'promptContent': json.dumps(envelope, ensure_ascii=False),
            'clientId': client_id,
            'instanceType': str(instance_type or 'plus'),
            'usePersonalQueue': False,
        }
        headers = {'Referer': self.origin + '/zh-cn/workflow/' + str(workflow_id),
                   'x-rh-funnel-scene': 'workflow_run'}
        # 建单前先清掉这个号上已终态的旧任务(RH 只留 ~10 条, 满了直接 CREATE_MAX_TASKS_LIMIT)
        try:
            removed = self.cleanup_tasks(3)
            if removed:
                time.sleep(1)
        except Exception:  # noqa: BLE001
            pass
        task_id = ''
        result = {}
        status = 0
        # 建单可能撞 RH 的"同时在跑任务"上限 → 先清掉这个号上卡住的旧任务再重试
        for attempt in range(1, 4):
            status, result = self.request('POST', '/task/create', body, headers, raw=True)
            task_id = _response_value(result, ('taskId', 'task_id', 'promptId', 'prompt_id'))
            msg = str(result.get('msg') or result.get('message') or '')
            if task_id:
                break
            if (str(result.get('code', '0')) == '414' or status == 414) and                     'TASK_CREATE_FAILED_BY_NOT_ENOUGH_POWER_VALUE' in msg:
                if self.claim_daily_gift():
                    continue
            if 'CREATE_MAX_TASKS_LIMIT' in msg and attempt < 3:
                try:
                    for item in self.stale_tasks(600):
                        if item.get('task_id'):
                            self.cancel_task(str(item['task_id']))
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(10)
                continue
            break
        if not task_id:
            raise RbError('任务提交失败: %s' % (result.get('msg') or result.get('message')
                                             or ('HTTP %s' % status)))
        ws_url = ''
        try:
            ws_url = self.task_progress_connect(workflow_id, client_id)
        except RbError:
            ws_url = ''
        return {'task_id': str(task_id), 'workflow_id': str(workflow_id),
                'client_id': client_id, 'ws_url': ws_url}

    def task_progress_connect(self, workflow_id: str, client_id: str) -> str:
        """厂商 web-task-runtime 同款: /task/connect -> data.netWssSvc(实时事件 WS 地址)。

        厂商顺序: /task/create 拿 taskId -> 再 /task/connect 拿 netWssSvc ->
        用这个地址开 WebSocket 收 executed 事件(事件里带 cos_url = 无水印原件)。
        建单前 connect 时 netWssSvc 是空的, 建单后才有。
        """
        if not workflow_id or not client_id:
            return ''
        try:
            status, result = self.post('/task/connect',
                                       {'workflowId': str(workflow_id),
                                        'clientId': str(client_id)})
        except RbError:
            return ''
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        return str(data.get('netWssSvc') or data.get('netWssUrl') or '')

    # ── 工作流导入 / 官方 OpenAPI / 回流检测 ──────────────────
    def upload_workflow(self, name: str, workflow_json: str, api_key: str = ''):
        """导入工作流到本账号(2026-12-13 实测)。

        RH 前端 UploadWorkflow 组件用的是 **FormData**:
            workflowFile = <工作流 JSON 文件>
            workflowName = <名称>
        (参数名写 'file' 会返回 500 UNKNOWN_ERROR, 写 'workflowFile' 才成功)
        返回新工作流 id。
        """
        payload = workflow_json
        if not isinstance(payload, str):
            payload = json.dumps(payload, ensure_ascii=False)
        headers = {'User-Agent': 'Mozilla/5.0', 'Referer': self.origin + '/zh-cn'}
        try:
            resp = self.session.post(
                self.origin + '/api/workflow/upload',
                files={'workflowFile': ('workflow.json', payload.encode('utf-8'),
                                        'application/json')},
                data={'workflowName': str(name or 'RB工作流')[:80]},
                headers=headers, timeout=120)
        except (OSError, requests.RequestException) as e:
            raise RbError('工作流导入失败: %s' % e)
        try:
            data = resp.json()
        except ValueError:
            raise RbError('工作流导入返回非 JSON')
        if str(data.get('code', '0')) != '0':
            raise RbError('工作流导入失败: %s' % (data.get('msg') or resp.status_code))
        wid = str((data.get('data') or {}).get('id') or '')
        if not wid:
            raise RbError('工作流导入未返回 id')
        return wid

    def openapi(self, endpoint: str, body: dict, api_key: str, timeout: int = 60):
        """官方 OpenAPI: POST {origin}/openapi/v2/{endpoint}(只认 API Key)。"""
        if not api_key:
            raise RbError('缺少 API KEY')
        headers = {'Authorization': 'Bearer ' + api_key,
                   'Content-Type': 'application/json',
                   'User-Agent': RH_USER_AGENT}
        url = self.origin + '/openapi/v2/' + str(endpoint).lstrip('/')
        try:
            resp = self.session.post(url, json=body or {}, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            raise RbError('OpenAPI 请求失败: %s' % e)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            raise RbError('OpenAPI 返回非 JSON')

    def openapi_query(self, task_id: str, api_key: str):
        """POST /openapi/v2/query —— 官方查任务(自带退款/消耗信息)。"""
        status, payload = self.openapi('query', {'taskId': str(task_id)}, api_key)
        return payload

    def billing_records(self, page: int = 1, page_size: int = 10):
        """POST /api/billing/usage/wideDetails —— 任务账单(含 sumPoint/各钱包扣费)。"""
        status, result = self.post('/api/billing/usage/wideDetails',
                                   {'page': int(page), 'pageSize': int(page_size)})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        return data.get('records') or []

    def point_records(self, kind: str = 'gain'):
        """积分收支流水(kind: gain|consume) —— 用来看 REFUND 是否回流。"""
        endpoint = '/uc/point/gainList' if kind == 'gain' else '/uc/point/consumeList'
        status, result = self.post(endpoint, {'page': 1, 'pageSize': 20})
        data = result.get('data') if isinstance(result.get('data'), dict) else {}
        return data.get('records') or []

    def point_snapshot(self):
        """积分快照(余额 + 最近收支), 用于「跑完是否退回来」检测。"""
        snap = {'balance': None, 'gained': [], 'consumed': []}
        try:
            snap['balance'] = self.point_summary().get('balance_point')
        except RbError:
            pass
        try:
            snap['gained'] = self.point_records('gain')
        except RbError:
            pass
        try:
            snap['consumed'] = self.point_records('consume')
        except RbError:
            pass
        return snap

    def history_video(self, task_id: str):
        """取任务的成片地址(2026-12-15 真机实测: 必须走 getOutputs / history)。

        坑: 之前一直用 /api/output/v2/history —— 它返回的是"壳"行(fileUrl=null),
        明明有产物也取不到。RH 前端真正用的是:
            POST /api/output/getOutputs {taskId}   ← 有 fileUrl
            POST /api/output/history   {taskId}   ← 同上
        顺带把失败(哨兵退积分)的任务也覆盖了: 它的产物同样登记着。
        """
        for endpoint in ('/api/output/getOutputs', '/api/output/history',
                         '/api/output/v2/history'):
            try:
                status, result = self.post(endpoint, {'taskId': str(task_id)})
            except RbError:
                continue
            url = _media_url_for_task(result, task_id, extra_ids=(self._prompt_ids(task_id) or ()))
            if url:
                return url
        return ''

    def _prompt_ids(self, task_id: str) -> list:
        """这个 RH 任务对应的 prompt_id(产物记录里的 taskId 就是它)。"""
        try:
            status, tl = self.post('/task/list', {'taskId': str(task_id), 'page': 1, 'pageSize': 5})
        except RbError:
            return []
        out = []
        for rec in ((tl.get('data') or {}).get('records') or []):
            raw = str(rec.get('promptResponse') or '')
            if not raw:
                continue
            try:
                pid = (json.loads(raw) or {}).get('prompt_id')
            except Exception:
                pid = None
            if pid:
                out.append(str(pid))
        return out

    def task_status(self, task_id: str):
        """查任务状态(工作流模式: 历史回传兜底)。"""
        status, result = self.post('/api/output/v2/history',
                                   {'taskId': str(task_id), 'page': 1, 'pageSize': 20})
        text = json.dumps(result, ensure_ascii=False)
        upper = text.upper()
        for word in _FAILED_WORDS:
            if word in upper:
                return 'failed', text
        for word in _DONE_WORDS:
            if word in upper:
                return 'done', text
        return 'running', text


def _media_url_for_task(payload, task_id, exts=('.mp4',), extra_ids=()):
    """按 task_id 过滤后再找成片。

    坑(2026-12-16 实测): /api/output/getOutputs 会把**该账号最近的其它任务产物**一起返回,
    不过滤就会把上一次的成片当成这次的交出去(文件名带随机串, 很容易看漏)。
    """
    data = payload.get('data') if isinstance(payload, dict) else None
    rows = []
    if isinstance(data, dict):
        rows = data.get('records') or []
    elif isinstance(data, list):
        rows = data
    if not rows:
        return _find_media_url(payload, exts)
    mine = [r for r in rows if isinstance(r, dict)
            and (not str(r.get('taskId') or '').strip()
                 or str(r.get('taskId')) == str(task_id)
                 or str(r.get('taskId')) in {str(x) for x in (extra_ids or ())})]
    if not mine:
        return ''
    return _find_media_url({'data': mine}, exts)


def _find_media_url(payload, exts=('.mp4',)):
    """在接口返回里找成片地址(优先 mp4, 找不到图也认)。"""
    stack = [payload]
    while stack:
        value = stack.pop(0)
        if isinstance(value, dict):
            for key, sub in value.items():
                if key in ('fileUrl', 'filePreviewUrl', 'url') and isinstance(sub, str):
                    if any(ext in sub.lower() for ext in exts):
                        return sub
                if isinstance(sub, (dict, list)):
                    stack.append(sub)
        elif isinstance(value, list):
            stack.extend(value)
    return ''


def download_file(url: str, output_path: str, timeout: int = 300):
    """下载成片到本地(原版 _download_once 同口径: 校验是不是视频)。"""
    resp = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=timeout, stream=True)
    if resp.status_code != 200:
        raise RbError('下载失败 HTTP %s' % resp.status_code)
    part = output_path + '.part'
    total = 0
    with open(part, 'wb') as fh:
        for chunk in resp.iter_content(65536):
            if chunk:
                fh.write(chunk)
                total += len(chunk)
    if total <= 0:
        os.remove(part)
        raise RbError('下载内容为空')
    os.replace(part, output_path)
    return output_path, total


def vidu_credits(jwt: str, timeout: int = 20):
    """Vidu: 用 JWT 查积分/套餐(原版 ViduAccountTab.refresh_credits)。"""
    headers = {
        'Cookie': 'JWT=' + jwt,
        'x-platform': 'web',
        'x-app-version': '-',
        'Accept': 'application/json',
        'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                       '(KHTML, like Gecko) Chrome/122.0.6261.95 Safari/537.36'),
        'Origin': 'https://www.vidu.cn',
        'Referer': 'https://www.vidu.cn/',
    }
    try:
        resp = requests.get(VIDU_ORIGIN + '/credit/v1/credits/me', headers=headers, timeout=timeout)
        credits = resp.json() if resp.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        credits = {}
    try:
        resp2 = requests.get(VIDU_ORIGIN + '/credit/v1/subscriptions/me', headers=headers, timeout=timeout)
        plan = resp2.json() if resp2.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        plan = {}
    return {'credits': credits, 'plan': plan}


# ══════════════════════════════════════════════════════════════════
# 爱思(Pavo / aisi) —— 1:1 移植原版 main.py 的 PavoClient
# 原版: 浏览器手动登录拿 token → 本地存 → 回传服务器; 生成走 SSE 流式事件
# ══════════════════════════════════════════════════════════════════
PAVO_API = 'https://api.pavo-ai.cn'
PAVO_WEB = 'https://app.pavo-ai.cn'
# 原版 _video_from_preview / find_video 里的路径特征
PAVO_VIDEO_PATH = '/pavo/cos_video_transcode/self-v03_videos/'
PAVO_PREVIEW_RE = r'https?://[^/\\"\'\s]+/pavo/(?:self-v03-gifs|self-v03-first-frames)/pavo-[A-Za-z0-9-]+\.(?:gif|jpe?g|png|webp)'


class PavoClient:
    """爱思(Pavo)平台会话。"""

    def __init__(self, token: str = '', cookies: str = '', timeout: int = 60):
        self.token = token or ''
        self.cookies = cookies or ''
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            'Content-Type': 'application/json',
            'Accept-Language': 'zh',
            'User-Agent': RH_USER_AGENT,
            'Origin': PAVO_WEB,
            'Referer': PAVO_WEB + '/',
            'X-Client-Time-Ms': str(int(time.time() * 1000)),
        })
        if self.token:
            self.session.headers['Authorization'] = 'Bearer ' + self.token
        if self.cookies:
            self.session.headers['Cookie'] = self.cookies

    def _request(self, method: str, path: str, **kwargs):
        url = PAVO_API + path
        kwargs.setdefault('timeout', self.timeout)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as e:
            raise RbError('爱思请求失败: %s' % e)
        try:
            payload = resp.json()
        except ValueError:
            raise RbError('爱思返回了非 JSON 数据')
        if isinstance(payload, dict) and str(payload.get('code', '0')) not in ('', '0', '000000'):
            raise RbError('爱思返回失败: %s' % (payload.get('message') or payload.get('code')))
        return payload

    def presigned_url(self, filename: str, content_type: str = 'image/jpeg'):
        """取直传地址(原版同名方法)。"""
        data = self._request('POST', '/api/v1/file/presigned-url',
                             json={'filename': filename, 'contentType': content_type})
        url = (data.get('data') or {}).get('upload_url') or (data.get('data') or {}).get('url')
        if not url:
            raise RbError('爱思未返回上传地址')
        return url

    def upload_file(self, path: str):
        """上传素材 → 公网直链(原版同名方法)。"""
        name = os.path.basename(path)
        if not os.path.isfile(path):
            raise RbError('素材不存在: %s' % path)
        with open(path, 'rb') as fh:
            content = fh.read()
        url = self.presigned_url(name, 'application/octet-stream')
        resp = requests.put(url, data=content, timeout=self.timeout,
                            headers={'Content-Type': 'application/octet-stream'})
        if resp.status_code >= 300:
            raise RbError('素材上传失败 HTTP %s' % resp.status_code)
        data = self._request('POST', '/api/v1/file/inspect',
                             json={'filename': name, 'type': 'chat_attachment'})
        public = (data.get('data') or {}).get('public_url')
        if not public:
            raise RbError('素材上传未返回公网地址')
        return str(public)

    def conversation(self, title: str = 'AI 视频生成'):
        """建会话(原版同名方法)。"""
        data = self._request('POST', '/api/v1/chat/conversation', json={'title': title})
        cid = (data.get('data') or {}).get('conversation_id') or (data.get('data') or {}).get('id')
        if not cid:
            raise RbError('爱思未返回会话 ID')
        return str(cid)

    def delete_project(self, conversation_id: str = ''):
        """删会话(原版同名方法)。"""
        try:
            self._request('DELETE', '/api/v1/chat/projects',
                          json={'id': conversation_id, 'type': 'ai_creation'})
        except RbError:
            pass

    def stream(self, body: dict, on_event=None):
        """SSE 流式生成(原版同名方法)。"""
        headers = dict(self.session.headers)
        headers['Accept'] = 'text/event-stream'
        headers['Cache-Control'] = 'no-cache'
        resp = self.session.post(PAVO_API + '/api/v1/chat/stream', json=body,
                                 headers=headers, stream=True, timeout=self.timeout)
        if resp.status_code >= 300:
            raise RbError('爱思生成请求失败 HTTP %s' % resp.status_code)
        for raw in resp.iter_lines(decode_unicode=True):
            if not raw:
                continue
            line = raw.strip()
            if line.startswith('data:'):
                line = line[5:].strip()
            if line.startswith('event:'):
                line = line[6:].strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                payload = {'text': line}
            if on_event:
                on_event(payload)
        return True

    def find_video(self, value):
        """从流式事件里找视频直链(原版 find_video)。"""
        stack = [value]
        while stack:
            item = stack.pop(0)
            if isinstance(item, dict):
                for key, sub in item.items():
                    if isinstance(sub, str) and sub.endswith('.mp4'):
                        return sub
                    if isinstance(sub, (dict, list)):
                        stack.append(sub)
            elif isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, str):
                match = re.search(r'https?://[^\s"\'<>]+', item)
                if match and '.mp4' in match.group(0):
                    return match.group(0).rstrip(',)}]')
        return ''

    def generate(self, prompt: str, images=None, videos=None, audios=None,
                 ratio: str = '9:16', resolution: str = '720P',
                 model: str = 'agnes-video-new-flash',
                 gen_mode: str = 'first_last_reference', on_event=None):
        """爱思生成(原版 PavoClient.generate 同款参数)。"""
        conversation_id = self.conversation()
        payload = {
            'conversationId': conversation_id,
            'prompt': prompt,
            'ratio': ratio,
            'resolution': resolution,
            'model': model,
            'gen_mode': gen_mode,
            'images': list(images or []),
            'videos': list(videos or []),
            'audios': list(audios or []),
            'creative_prompt_json': '',
        }
        video = ''
        try:
            self.stream(payload, on_event)
        finally:
            self.delete_project(conversation_id)
        return {'conversation_id': conversation_id, 'video': video}


# ══════════════════════════════════════════════════════════════════
# Vidu —— 1:1 移植原版 main.py 的 ViduClient
# 原版: 粘贴 JWT/Cookie 登录 → 上传素材 → /vidu/v1/tasks 建单 → SSE 状态流
# ══════════════════════════════════════════════════════════════════
VIDU_API = 'https://service.vidu.cn'
VIDU_WEB = 'https://www.vidu.cn'
VIDU_MODEL = '3.4'          # 原版: 当前只确认 Q4(3.4)
VIDU_DURATIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16)
VIDU_RATIOS = ('16:9', '9:16', '1:1', '4:3', '3:4', '21:9')
VIDU_RESOLUTIONS = ('720p', '1080p')
VIDU_MAX_IMAGES = 15
VIDU_MAX_AUDIOS = 3


class ViduClient:
    """Vidu 平台会话(JWT Cookie 登录)。"""

    def __init__(self, token: str = '', cookies: str = '', timeout: int = 60):
        self.token = token or ''
        self.cookies = cookies or ''
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            'Accept': '*/*',
            'Accept-Language': 'zh',
            'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                           '(KHTML, like Gecko) Chrome/122.0.6261.95 Safari/537.36'),
            'Origin': VIDU_WEB,
            'Referer': VIDU_WEB + '/create/character2video',
            'x-platform': 'web',
            'x-app-version': '-',
        })
        if self.token:
            self.session.headers['Authorization'] = 'Bearer ' + self.token
        if self.cookies:
            self.session.headers['Cookie'] = self.cookies

    def request(self, method: str, path: str, **kwargs):
        url = VIDU_API + path
        kwargs.setdefault('timeout', self.timeout)
        try:
            resp = self.session.request(method, url, **kwargs)
        except requests.RequestException as e:
            raise RbError('Vidu 请求失败: %s' % e)
        try:
            payload = resp.json()
        except ValueError:
            if 'text/html' in (resp.headers.get('content-type') or ''):
                raise RbError('Vidu 返回了 HTML 页面, 可能是登录跳转或访问拦截')
            raise RbError('Vidu 返回了无法解析的内容')
        return resp.status_code, payload

    # ── 登录态 / 积分 ──
    def check_login(self):
        """用 JWT 查积分与套餐(原版 refresh_credits)。"""
        info = vidu_credits(self.token or self.cookies.replace('JWT=', ''))
        if not info.get('credits'):
            raise RbLoginError('Vidu Cookies 无效或已过期, 请重新获取')
        return info

    def credits(self):
        """GET /vidu/v1/tasks/credits —— 当前账号能不能提交(原版 submit 前置校验)。"""
        status, payload = self.request('GET', '/vidu/v1/tasks/credits',
                                       params={'type': 'character2video'})
        data = payload.get('data') if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise RbError('Vidu 积分接口返回无效')
        return data

    # ── 素材上传 ──
    def upload_file(self, path: str):
        """POST /tools/v1/files/uploads → PUT → /finish(原版 _upload_file)。"""
        name = os.path.basename(path)
        if not os.path.isfile(path):
            raise RbError('素材不存在: %s' % path)
        with open(path, 'rb') as fh:
            content = fh.read()
        status, payload = self.request('POST', '/tools/v1/files/uploads',
                                       json={'fileName': name, 'size': len(content)})
        data = payload.get('data') if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise RbError('Vidu 上传地址无效')
        put_url = str(data.get('put_url') or '')
        file_id = str(data.get('id') or '')
        if not put_url or not file_id:
            raise RbError('Vidu 上传地址或文件 ID 无效')
        resp = requests.put(put_url, data=content, timeout=self.timeout,
                            headers={'Content-Type': 'application/octet-stream'})
        if resp.status_code >= 300:
            raise RbError('Vidu 素材上传失败 HTTP %s' % resp.status_code)
        if not resp.headers.get('ETag'):
            raise RbError('Vidu 上传未返回 ETag, 无法确认素材')
        status, payload = self.request('POST', '/tools/v1/files/uploads/%s/finish' % file_id,
                                       json={})
        data = payload.get('data') if isinstance(payload, dict) else None
        uri = str((data or {}).get('uri') or '')
        if not uri:
            raise RbError('Vidu 素材确认返回的 URI 无效')
        return uri

    # ── 建单 / 查询 ──
    def settings(self, params: dict):
        """Vidu Q4 参数校验(原版 ViduClient.settings)。"""
        duration = int(params.get('duration') or 5)
        if duration not in VIDU_DURATIONS:
            duration = 5
        resolution = str(params.get('resolution') or '1080p').lower()
        if resolution not in VIDU_RESOLUTIONS:
            resolution = '1080p'
        ratio = str(params.get('ratio') or '16:9')
        if ratio not in VIDU_RATIOS:
            ratio = '16:9'
        model = str(params.get('model') or VIDU_MODEL)
        if model != VIDU_MODEL:
            model = VIDU_MODEL
        return {'duration': duration, 'resolution': resolution, 'ratio': ratio,
                'model': model, 'schedule_mode': 'normal', 'codec': 'h265'}

    def submit(self, prompt: str, images=None, audios=None, params: dict = None):
        """POST /vidu/v1/tasks 建单(原版 submit)。"""
        images = list(images or [])[:VIDU_MAX_IMAGES]
        audios = list(audios or [])[:VIDU_MAX_AUDIOS]
        if not images and not audios:
            raise RbError('Vidu 参考生视频需要参考图片或音频')
        settings = self.settings(params or {})
        body = {
            'type': 'character2video',
            'settings': settings,
            'prompt': prompt,
            'images': images,
            'audios': audios,
        }
        status, payload = self.request('POST', '/vidu/v1/tasks', json=body)
        data = payload.get('data') if isinstance(payload, dict) else None
        task_id = str((data or {}).get('id') or '')
        if not task_id:
            raise RbError('Vidu 提交未返回有效任务 ID')
        return {'task_id': task_id, 'settings': settings}

    def task_state(self, task_id: str):
        """GET /vidu/v1/tasks/state(SSE 兜底: 原版 task_states)。"""
        status, payload = self.request('GET', '/vidu/v1/tasks/state', params={'id': task_id})
        data = payload.get('data') if isinstance(payload, dict) else None
        return data or {}

    def wait_video(self, task_id: str, timeout: int = 3600, on_progress=None):
        """轮询任务直到出片(原版 wait_video)。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            status, payload = self.request('GET', '/vidu/v1/tasks/%s' % task_id)
            data = payload.get('data') if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                raise RbError('Vidu 查询返回的任务 ID 不匹配')
            state = str(data.get('state') or data.get('status') or '')
            if on_progress:
                on_progress('Vidu 状态: %s' % (state or '-'))
            if state == 'success':
                url = self.output_url(data)
                if not url:
                    raise RbError('Vidu 任务成功但未返回可下载的视频地址')
                return url
            if state in ('failed', 'error', 'canceled'):
                raise RbError('Vidu 官方生成失败: %s'
                             % (data.get('err_msg') or data.get('err_code') or state))
            time.sleep(10)
        raise RbError('Vidu 等待超时')

    def output_url(self, creation: dict):
        """从结果里取视频直链(原版 output_url)。"""
        for item in (creation.get('creations') or []):
            if str(item.get('type') or '') == 'video':
                url = str(item.get('url') or '')
                if url:
                    return url
        return ''

    def delete_task(self, task_id: str):
        """DELETE /vidu/v1/tasks/{id}(原版同名方法)。"""
        try:
            self.request('DELETE', '/vidu/v1/tasks/%s' % task_id)
        except RbError:
            pass

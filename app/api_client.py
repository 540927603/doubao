# -*- coding: utf-8 -*-
"""服务器 API 封装: X-Token 注入 + HTTP 401 / body 401 双通道感知互踢。"""
import base64
import os
import time
from urllib.parse import urlencode

import requests

from . import logcenter, netfix

# 2026-12-09: 强制 IPv4 出口(上游 CDN 有 AAAA 记录, 国内 IPv6 半通 → 连不上白等超时)
netfix.apply()

DEFAULT_TIMEOUT = 20
# 爆品复刻长请求超时(服务端同步等上游 AI, EXE 只能放宽等待):
UP_TIMEOUT = 600        # 100MB 视频 multipart 流式上传(慢机宽带兜到底)
ANL_TIMEOUT = 330       # Qwen 拆解(实测 10-60s, 上游 300s 超时 + 余量)
RDW_TIMEOUT = 180       # image-01 9 张并发重绘(实测 20-90s)
FRAME_TIMEOUT = 60      # canvas 截帧 base64 落盘 / ffmpeg 兜底抽帧
H3_UP_TIMEOUT = 300     # H3 参考素材 multipart 流式上传(最大 30MB, 慢上行兜到底)
XCDH_TIMEOUT = 240      # 视频专区档位(服务端 boot 要登录上游+滑块, 实测 >20s)

# HTTP 层日志(2026-11-06): 失败必落 path+code+耗时 —— 上游排障时
# "算力不足/超时/5xx" 到底卡在哪一步, grep '[api]' 一眼定位; 成功不落(除慢请求)
_log = logcenter.log_fn('api')


class ApiError(Exception):
    """业务失败: body code != 0, msg 为服务器提示。"""

    def __init__(self, msg: str, code: int = 400, data=None):
        super().__init__(msg)
        self.code = code
        # 服务器带的附加数据(如排队位要等多少秒) —— 客户端据此决定等多久再试
        self.data = data if isinstance(data, dict) else {}


class KickedError(Exception):
    """登录态失效/被挤下线: HTTP 401 或 body code 401, 客户端应回登录页。"""


class ApiClient:
    def __init__(self, base_url: str, token: str = '', device_id: str = '',
                 agent_code: str = ''):
        self.base_url = (base_url or '').rstrip('/')
        self.token = token or ''
        # 设备指纹: 让服务器能分辨「被别的设备挤掉」和「令牌本来就失效」
        self.device_id = device_id or ''
        # 代理码(2026-12-21 多租户隔离): 本客户端属于哪个代理。
        # 随请求头 X-Agent-Code 上报, 服务端核对「账号归属代理 == 客户端归属代理」。
        self.agent_code = (agent_code or '').strip().upper()
        self.session = requests.Session()

    def set_token(self, token: str):
        self.token = token or ''

    def set_agent_code(self, agent_code: str):
        self.agent_code = (agent_code or '').strip().upper()

    def request(self, path: str, data: dict = None, auth: bool = True,
                timeout: int = DEFAULT_TIMEOUT) -> dict:
        headers = {'Content-Type': 'application/json'}
        if auth and self.token:
            headers['X-Token'] = self.token
        if self.device_id:
            headers['X-Device-Id'] = self.device_id
        # 代理身份(2026-12-21): 服务端据此做「客户端归属代理 == 账号归属代理」核对
        if self.agent_code:
            headers['X-Agent-Code'] = self.agent_code
        url = self.base_url + '/' + path.lstrip('/')
        t0 = time.time()
        try:
            resp = self.session.post(url, json=(data or {}), headers=headers,
                                     timeout=timeout)
        except requests.RequestException as e:
            _log('POST %s 网络异常(%.1fs, timeout=%ds): %s'
                 % (path, time.time() - t0, timeout, e.__class__.__name__),
                 level='error')
            raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path=path, t0=t0, timeout=timeout)
        except (ApiError, KickedError) as e:
            _log('POST %s 失败(%.1fs): HTTP %d, %s'
                 % (path, time.time() - t0, resp.status_code, e), level='error')
            raise

    def _parse_resp(self, resp, path: str = '', t0: float = 0.0,
                    timeout: int = DEFAULT_TIMEOUT) -> dict:
        """HTTP 401 / body 401 双通道互踢感知, body code!=0 → ApiError。"""
        if t0 and (time.time() - t0) > 10.0:
            _log('POST %s 慢请求(%.1fs, timeout=%ds) HTTP %d'
                 % (path, time.time() - t0, timeout, resp.status_code))
        if resp.status_code == 401:
            # 401 有两种: 被别的设备挤掉 / 令牌本来就失效。
            # 服务器会带 msg 过来(见 api/controller/Base.php), 这里原样带上去,
            # 前端才能分别处理(被挤 → 提示遮罩; 失效 → 清会话回登录页)。
            msg = '登录已失效'
            try:
                b = resp.json()
                if isinstance(b, dict) and b.get('msg'):
                    msg = str(b['msg'])
            except Exception:
                pass
            raise KickedError(msg)
        try:
            body = resp.json()
        except ValueError:
            raise ApiError(f'服务器响应异常 HTTP {resp.status_code}', -2)
        code = int(body.get('code', -1))
        if code == 401:
            raise KickedError(str(body.get('msg') or '登录已失效'))
        if code != 0:
            raise ApiError(str(body.get('msg') or '操作失败'), code, body.get('data'))
        return body.get('data') or {}

    # ── 便捷方法 ──
    def register(self, username, password, agent_code, dev_id, dev_name):
        return self.request('auth/register', {
            'username': username, 'password': password,
            'agent_code': agent_code, 'device_id': dev_id, 'device_name': dev_name,
        }, auth=False)

    def login(self, username, password, dev_id, dev_name, agent_code=''):
        # agent_code(2026-12-21 多租户隔离): 登录必须自报客户端归属代理,
        # 服务端据此校验账号是否属于该代理 —— 代理A 的用户不能登代理B 的客户端。
        return self.request('auth/login', {
            'username': username, 'password': password,
            'agent_code': (agent_code or self.agent_code or ''),
            'device_id': dev_id, 'device_name': dev_name,
        }, auth=False)

    def logout(self):
        return self.request('auth/logout', {})

    def change_password(self, old_pwd, new_pwd):
        return self.request('auth/password', {'old_password': old_pwd, 'new_password': new_pwd})

    def me(self):
        return self.request('user/me', {}, auth=False) if not self.token else self.request('user/me')

    def heartbeat(self):
        return self.request('user/heartbeat', {})

    def redeem(self, code: str):
        return self.request('card/redeem', {'code': code})

    def report(self, doubao_accounts, doubao_names, videos_generated, videos_failed,
               doubao_list=None, client_version=''):
        # doubao_list(2026-11-18): [{key,name,ck}] 全量镜像 → user_doubao_accounts 表,
        # 代理后台用户管理点「豆包号」可查看名称+ck; 首次/周期上报均携带
        payload = {'doubao_accounts': doubao_accounts, 'doubao_names': doubao_names,
                   'videos_generated': videos_generated, 'videos_failed': videos_failed,
                   'client_version': str(client_version or '')[:20]}
        if doubao_list:
            payload['doubao_list'] = doubao_list
        return self.request('user/report', payload)

    def fail_report(self, items: list, client_version: str = ''):
        """任务失败事件批量上报(2026-11-09): 代理后台失败明细的数据源。

        items: [{uid, biz, task_id, account_name, prompt, error, detail}, ...]
        服务端按 (user_id, uid) 唯一键幂等, 重传不重复计数; 单批上限 50 条。
        """
        return self.request('user/fail_report', {
            'items': items, 'client_version': client_version,
        })

    def run_report(self, items: list, client_version: str = ''):
        """任务终态全量上报(2026-11-19, 成功/失败/取消都采): 代理后台
        「豆包视频发起次数」弹窗的数据源, 每次豆包对话链路+会话链接都可复盘。

        items: [{uid, biz, status(done/failed/canceled), task_id, account_name,
                 prompt, prompt_full, error, detail, files, chain, duration}, ...]
        files(2026-11-23): 成功任务产物文件名(仅名称逗号分隔, 不回传文件本体),
        代理后台发起/成功列表「产物文件」列显示。
        服务端按 (user_id, uid) 唯一键幂等, 重传不重复计数; 单批上限 50 条。
        """
        return self.request('user/run_report', {
            'items': items, 'client_version': client_version,
        })

    # ── 个人中心 · 算力(只读查询, 计费全部在服务端) ──
    def power_summary(self):
        return self.request('power/summary', {})

    def power_logs(self, page=1, page_size=10, biz_type='', ai_type=''):
        return self.request('power/logs', {
            'page': page, 'page_size': page_size,
            'biz_type': biz_type, 'ai_type': ai_type,
        })

    # ── P2-7: 启动公告 / 版本检查(免登录开放接口) ──
    def app_notice(self, agent_code=''):
        # 代理品牌包带 agent_code → 服务端定向返回该代理公告, 无则回退总后台全局公告
        return self.request('app/notice', {'agent_code': agent_code}, auth=False)

    def check_update(self, version, agent_code=''):
        return self.request('app/check_update',
                            {'version': version, 'agent_code': agent_code}, auth=False)

    # ── P0-4: 远程配置热修(免登录, 代理品牌包带 agent_code 自动定向) ──
    def app_config(self, agent_code=''):
        return self.request('app/config', {'agent_code': agent_code}, auth=False)

    # ── 短视频解析(2026-11-18): 平台 Cookie 按需下发(登录态, 不走全局广播) ──
    def svparse_cookie(self, platform: str = 'douyin'):
        """拉取总后台配置的平台 Cookie → {platform, configured, cookie}。
        platform: 'douyin'(默认, 兼容旧服务端) | 'xhs'(小红书, 2026-11-18)。
        仅已登录客户端按需调用(解析对应平台候选前), 未配置时 cookie=''。"""
        return self.request('svparse/cookie', {'platform': platform})

    # ── 爆品复刻(2026-11-04): 拆解/截帧/重绘全走服务端中转, EXE 不接触 AI 密钥 ──
    def remake_config(self):
        """页面初始化参数 → {price,max_mb,max_seconds,frame_count,max_frames}"""
        return self.request('remake/config', {})

    def remake_upload(self, video_path: str) -> dict:
        """multipart 流式上传本地视频(文件句柄直传, 100MB 不吃内存)
        → {file,url,mb,duration,width,height,has_audio}
        每次尝试独立短会话: 复用池中半死连接会 SSLError 或烧满整个 timeout 才报错。"""
        url = self.base_url + '/remake/upload'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(video_path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(
                        url, files={'video': (os.path.basename(video_path), f)},
                        headers=headers, timeout=UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST remake/upload 网络异常(%.1fs): %s (%s)'
                     % (time.time() - t0, os.path.basename(video_path),
                        e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='remake/upload', t0=t0, timeout=UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST remake/upload 失败(%.1fs): %s (%s)'
                 % (time.time() - t0, os.path.basename(video_path), e), level='error')
            raise

    def remake_upload_b64(self, video_path: str) -> dict:
        """b64 兜底上传(multipart 被服务器/中间层拦或网络层反复失败时用, 仅小视频)。
        同样用独立短会话, 保证兜底重试不吃上一条半死连接。"""
        with open(video_path, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode('ascii')
        ext = os.path.splitext(video_path)[1].lstrip('.').lower()
        headers = {}
        if self.token:
            headers['X-Token'] = self.token
        t0 = time.time()
        try:
            with requests.Session() as sess:
                resp = sess.post(self.base_url + '/remake/upload',
                                 json={'b64': b64, 'ext': ext},
                                 headers=headers, timeout=UP_TIMEOUT)
        except requests.RequestException as e:
            _log('POST remake/upload(b64) 网络异常(%.1fs): %s (%s)'
                 % (time.time() - t0, os.path.basename(video_path),
                    e.__class__.__name__), level='error')
            raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='remake/upload(b64)', t0=t0,
                                    timeout=UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST remake/upload(b64) 失败(%.1fs): %s (%s)'
                 % (time.time() - t0, os.path.basename(video_path), e), level='error')
            raise

    def remake_analyze(self, video_file: str, duration: float = 0, model: str = ''):
        """Qwen 拆解+选帧(按次计费在服务端, 失败自动退款)
        → {token,shots,timestamps,prompt_ai,aspect,charged}"""
        return self.request('remake/analyze',
                            {'video_file': video_file, 'duration': duration,
                             'model': model}, timeout=ANL_TIMEOUT)

    def h3_ref_upload(self, path: str, kind: str = 'img', biz: str = '',
                      trace_id: str = '') -> dict:
        """H3 参考素材 multipart 流式上传(图/视频/音频共用, 文件句柄直传
        10-30MB 不吃内存, 慢上行不再 base64 膨胀 33%) → {file}
        biz: 业务线标记(h3/sd) —— 素材推送是两条线共用的上游通道, 传上去让服务端
             把「云端提交日志」的流水按 h3/sd 分开(后台分得清哪条是谁的)。
        trace_id: 任务追踪号(本地任务 id) —— 素材上传与建单提交共用, 服务端据此
             把「云端提交日志」按任务聚合(一行 = 一次任务, 展开看素材明细)。
        每次尝试独立短会话: 复用池中半死连接会烧满整个 timeout 才报错。"""
        url = self.base_url + '/ai/h3_ref_upload'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(
                        url, files={'file': (os.path.basename(path), f)},
                        data={'kind': kind, 'biz': biz, 'trace_id': trace_id}, headers=headers,
                        timeout=H3_UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST ai/h3_ref_upload 网络异常(%.1fs): %s (%s)'
                     % (time.time() - t0, os.path.basename(path),
                        e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='ai/h3_ref_upload', t0=t0,
                                    timeout=H3_UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST ai/h3_ref_upload 失败(%.1fs): %s (%s)'
                 % (time.time() - t0, os.path.basename(path), e), level='error')
            raise

    def xcdh_ref_upload(self, path: str, kind: str = 'img') -> dict:
        """无限量视频/图片专区 参考素材 multipart 上传 → {ref}(上游素材标识)
        kind: img / video / audio。独立短会话: 复用池中半死连接会烧满整个 timeout。"""
        url = self.base_url + '/ai/xcdh_upload'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(url, files={'file': (os.path.basename(path), f)},
                                     data={'kind': kind}, headers=headers,
                                     timeout=H3_UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST ai/xcdh_upload 网络异常(%.1fs): %s (%s)'
                     % (time.time() - t0, os.path.basename(path),
                        e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='ai/xcdh_upload', t0=t0,
                                    timeout=H3_UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST ai/xcdh_upload 失败(%.1fs): %s'
                 % (time.time() - t0, e), level='error')
            raise

    def xcdh_img_ref_upload(self, path: str) -> dict:
        """无限量图片专区 参考图上传(本站 → 中转 → 上游) → {ref}(上游直链)
        官方协议(上游 image.php): 参考图最多 3 张, 只免费档生效; 上传出图后会删参考图。"""
        url = self.base_url + '/ai/xcdh_img_upload'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(url, files={'file': (os.path.basename(path), f)},
                                     headers=headers, timeout=H3_UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST ai/xcdh_img_upload 网络异常(%.1fs): %s (%s)'
                     % (time.time() - t0, os.path.basename(path),
                        e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='ai/xcdh_img_upload', t0=t0,
                                    timeout=H3_UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST ai/xcdh_img_upload 失败(%.1fs): %s' % (time.time() - t0, e), level='error')
            raise

    def agnes_ref_upload(self, path: str, kind: str = 'img') -> dict:
        """视频专区-排队多 参考素材 multipart 上传 → {url}(本站公网直链, 上游自己来拉)
        kind: img / video / audio。独立短会话: 复用池中半死连接会烧满整个 timeout。"""
        url = self.base_url + '/ai/agnes_ref_upload'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(url, files={'file': (os.path.basename(path), f)},
                                     data={'kind': kind}, headers=headers,
                                     timeout=H3_UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST ai/agnes_ref_upload 网络异常(%.1fs): %s'
                     % (time.time() - t0, e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        try:
            return self._parse_resp(resp, path='ai/agnes_ref_upload', t0=t0,
                                    timeout=H3_UP_TIMEOUT)
        except (ApiError, KickedError) as e:
            _log('POST ai/agnes_ref_upload 失败(%.1fs): %s'
                 % (time.time() - t0, e), level='error')
            raise

    def xcdh_presets(self):
        """无限量视频/图片专区 档位列表(服务端透传上游 boot: 登录+滑块+目录)。

        这条比别的接口慢(要真的登录上游, 上游慢/要重登时 20s 不够) ——
        用长超时, 网络抖动再重试一次(纯读, 重试无副作用)。
        """
        last = None
        for attempt in (1, 2):
            try:
                return self.request('ai/xcdh_presets', {}, auth=True, timeout=XCDH_TIMEOUT)
            except ApiError as e:
                last = e
                # 只有网络类失败(-1)才重试; 业务失败(鉴权/参数)重试没意义
                if e.code != -1 or attempt >= 2:
                    raise
                time.sleep(3)
        raise last

    def xcdh_sub_info(self):
        """无限量视频/图片专区: 开通状态 + 可买套餐 + 账号模式"""
        return self.request('ai/xcdh_sub_info', {})

    # ── RB工作流(2026-12-13): 账号池回传 + 模型配置 ──
    def rb_account_login(self, account: dict):
        """本地登录成功后回传凭据(账号/密码/令牌) → 服务器账号池。

        服务端按 (user_id, platform, account_name) upsert, 重复回传即更新。
        """
        return self.request('rb/account_login', account)

    def rb_account_sync(self, account_id: int, patch: dict):
        """同步额度/状态(积分、算力、冷却)。"""
        payload = dict(patch or {})
        payload['id'] = int(account_id)
        return self.request('rb/account_sync', payload)

    def rb_accounts(self, platform: str = ''):
        """本机账号在服务器侧的记录。"""
        return self.request('rb/accounts', {'platform': str(platform or '')})

    def rb_account_remove(self, account_id: int):
        """删除服务器侧账号记录。"""
        return self.request('rb/account_remove', {'id': int(account_id)})

    def rb_models(self, platform: str = ''):
        """模型/工作流配置(客户端渲染模型下拉)。"""
        return self.request('rb/models', {'platform': str(platform or '')})

    def rb_workflow_json(self, model_id: int):
        """取后台配置的魔改工作流 JSON(客户端导入到 RH 账号)。"""
        return self.request('rb/workflow_json', {'id': int(model_id)})

    def rb_config(self):
        """RB 开关/版本/平台放行(客户端菜单门禁)。"""
        return self.request('rb/config', {})

    def rb_free_config(self):
        """vip通道策略(2026-12-14): 工作流/自动领赠送/换号/只吃vip来源。"""
        return self.request('rb/free_config', {})

    def rb_free_snapshot(self, items):
        """上报账号vip额度快照(福利vip视频/每日赠送/两个积分桶)。"""
        return self.request('rb/free_snapshot', {'items': list(items or [])})

    def xcdh_subscribe(self, plan_id: int):
        """购买套餐(扣算力 + 开通): → {expire_at, amount, balance_after}"""
        return self.request('ai/xcdh_subscribe', {'plan_id': int(plan_id or 0)})

    def download_stream(self, path: str, params: dict, dest: str,
                        on_progress=None, timeout=(30, 900), start: int = 0) -> bool:
        """GET 二进制流落盘(带 X-Token): 本站代下直链时用。

        2026-12-09: 客户端直连上游 CDN 常常 connect 超时 → 本站代下一遍再流回来。
        2026-12-10: 本站改成「先落盘再回传」→ 支持 Range 断点续传: start>0 时带
        Range 头, 服务端回 206 就接着写(没接住就重头写)。
        返回 True=落盘成功; 失败只记日志不抛(调用方自己决定要不要再走直链)。
        """
        url = self.base_url + '/' + path.lstrip('/')
        if params:
            url += '?' + urlencode(params)
        headers = {'X-Token': self.token} if self.token else {}
        if self.device_id:
            headers['X-Device-Id'] = self.device_id
        if start > 0:
            headers['Range'] = 'bytes=%d-' % start
        try:
            with requests.get(url, headers=headers, stream=True, timeout=timeout) as r:
                if r.status_code == 416 and start > 0:
                    return True    # 服务端说越界 = 已经下完
                if r.status_code not in (200, 206):
                    _log('GET %s 下载代理返回 HTTP %d' % (path, r.status_code), level='error')
                    return False
                mode = 'ab' if (start > 0 and r.status_code == 206) else 'wb'
                done = start if mode == 'ab' else 0
                with open(dest, mode) as f:
                    last_mb = -1
                    for chunk in r.iter_content(1 << 16):
                        if chunk:
                            f.write(chunk)
                            done += len(chunk)
                            mb = done // 1048576
                            if on_progress and mb != last_mb:
                                last_mb = mb
                                on_progress('下载中… %dMB(本站代下)' % mb)
            # 代理可能把上游的 JSON 错误当 200 回回来 → 体积不对就当失败, 别写出一个坏文件
            if not os.path.isfile(dest) or os.path.getsize(dest) < 1024:
                _log('GET %s 下载代理返回的不是成片(太小)' % path, level='error')
                try:
                    if os.path.isfile(dest):
                        os.remove(dest)
                except OSError:
                    pass
                return False
            return True
        except Exception as e:  # noqa: BLE001 代理失败不抛, 交给调用方兜底
            _log('GET %s 下载代理异常: %s' % (path, e.__class__.__name__), level='error')
            try:
                if os.path.isfile(dest):
                    os.remove(dest)
            except OSError:
                pass
            return False

    def wm_remove(self, video_path: str, dest_path: str) -> dict:
        """豆包水印去除兜底: 水印版 multipart 直传服务端(cv2 定位+ffmpeg delogo),
        成片按返回 url 流式下载落本机 → {file, size, regions}。
        两段都走独立短会话, 5MB 成片端到端约 10-40s(视频越长越慢)。"""
        url = self.base_url + '/ai/wm_remove'
        headers = {'X-Token': self.token} if self.token else {}
        t0 = time.time()
        with open(video_path, 'rb') as f:
            try:
                with requests.Session() as sess:
                    resp = sess.post(
                        url, files={'file': (os.path.basename(video_path), f)},
                        headers=headers, timeout=H3_UP_TIMEOUT)
            except requests.RequestException as e:
                _log('POST ai/wm_remove 网络异常(%.1fs): %s (%s)'
                     % (time.time() - t0, os.path.basename(video_path),
                        e.__class__.__name__), level='error')
                raise ApiError(f'网络异常: {e.__class__.__name__}', -1)
        data = self._parse_resp(resp, path='ai/wm_remove', t0=t0,
                                timeout=H3_UP_TIMEOUT)
        dl_url = str(data.get('url') or '')
        if not dl_url.startswith('http'):
            raise ApiError('服务端未返回成片地址', -1)
        try:
            with requests.Session() as sess:
                dresp = sess.get(dl_url, headers=headers, timeout=(30, 600), stream=True)
                dresp.raise_for_status()
                size = 0
                with open(dest_path, 'wb') as out:
                    for chunk in dresp.iter_content(chunk_size=1 << 20):
                        if chunk:
                            out.write(chunk)
                            size += len(chunk)
        except requests.RequestException as e:
            try:
                if os.path.isfile(dest_path):
                    os.remove(dest_path)
            except OSError:
                pass
            raise ApiError('成片下载失败: %s' % e.__class__.__name__, -1)
        if size < 10000:
            try:
                os.remove(dest_path)
            except OSError:
                pass
            raise ApiError('成片下载不完整(%d 字节)' % size, -1)
        data['file'] = dest_path
        data['size'] = size
        _log('wm_remove 完成: %.1fs regions=%s size=%d'
             % (time.time() - t0, data.get('regions'), size))
        return data

    def remake_frame_save(self, img_b64: str, ts: float):
        """EXE canvas 截帧 base64 落盘 → {file,url,ts}"""
        return self.request('remake/frame_save', {'img': img_b64, 'ts': ts},
                            timeout=FRAME_TIMEOUT)

    def remake_frame_extract(self, video_file: str, ts: float):
        """服务端 ffmpeg 兜底抽帧(canvas 截不出的时间点) → {url,ts}"""
        return self.request('remake/frame_extract',
                            {'video_file': video_file, 'ts': ts},
                            timeout=FRAME_TIMEOUT)

    def remake_redraw(self, token: str, frames: list):
        """image-01 逐张 AI 重绘(防撞平台重复内容规则)+组装可提交提示词
        → {prompt,images[],varied,failed,dropped,shots}"""
        return self.request('remake/redraw', {'token': token, 'frames': frames},
                            timeout=RDW_TIMEOUT)

    def remake_finish(self, token: str, ok: bool, error: str = ''):
        """结单回写(EXE 提交成功 ok=true / 用户放弃或失败 ok=false+error)"""
        return self.request('remake/finish',
                            {'token': token, 'ok': bool(ok), 'error': error})

    def remake_history(self, page: int = 1, size: int = 20):
        """服务端备份历史(分页; 全量含图片文件在 EXE 本地)"""
        return self.request('remake/history', {'page': page, 'size': size})

    # ── 无限画布(2026-11-05): 分镜板数据 + AI 分镜 —— 建单/计费走现有豆包视频链路 ──
    def image_ref_upload(self, img_b64: str):
        """参考图临时上传(Ai.image_ref_upload, ai_ref 2h GC) → {url, file}
        画布节点先存这个直链, canvas/save 时服务端自动复制进 upload/canvas/ 持久目录。"""
        return self.request('ai/image_ref_upload', {'img': img_b64}, timeout=FRAME_TIMEOUT)

    def canvas_config(self):
        """页面初始化参数 → {price_canvas,max_nodes,max_images,total_seconds,max_shots}"""
        return self.request('canvas/config', {})

    def canvas_list(self):
        """我的画布列表 → {list:[{id,title,shots,chars,duration,update_time}]}"""
        return self.request('canvas/list', {})

    def canvas_load(self, canvas_id: int):
        """读一个画布 → {canvas:{id,title,nodes,characters,global_prompt}}"""
        return self.request('canvas/load', {'id': int(canvas_id)})

    def canvas_save(self, payload: dict):
        """保存画布(服务端清洗节点+15s裁剪+ai_ref 图持久化→upload/canvas/)
        payload: {id,title,nodes,characters,global_prompt}
        → {canvas:{id,nodes,characters,shots,duration}, dropped}"""
        return self.request('canvas/save', payload, timeout=30)

    def canvas_delete(self, canvas_id: int):
        """删画布(持久图跟随清理)"""
        return self.request('canvas/delete', {'id': int(canvas_id)})

    def canvas_preview(self, nodes: list, global_prompt: str = '',
                       characters: list = None, style: str = '', mode: str = ''):
        """拼最终提示词(不建单不扣费) → {prompt,images[URL],duration,shots,dropped}
        style = 全局画面风格(2026-11-06 P1-2, 服务端拼进全片提示词)
        mode='per_shot'(2026-11-25 画布逐镜批量发布) → {shots:[{title,duration,prompt,images[]}],count}"""
        return self.request('canvas/preview', {
            'nodes': nodes, 'global_prompt': global_prompt,
            'characters': characters or [], 'style': style or '',
            'mode': str(mode or ''),
        }, timeout=30)

    def canvas_ai_shots(self, idea: str, count: int = 4):
        """AI 写分镜(按次扣 T15_POWER_CANVAS, 失败服务端自动退款)
        → {shots:[{title,prompt,duration,size,camera,transition}], charged, power_after}"""
        return self.request('canvas/ai_shots', {'idea': idea, 'count': int(count)},
                            timeout=120)

    def canvas_shot_image(self, payload: dict):
        """AI 概念图(2026-11-06 P1-1): 单镜 → tt-image-2.5 文生图, 服务端落 canvas 持久目录。
        仅画布预览 —— 不进提示词、不占 9 张参考图预算(按张扣 T15_POWER_T2I)
        payload: {title,prompt,size,camera,style} → {url:'/upload/canvas/x.jpg', power_after}
        2026-12-22(第二十批): payload 带 mode='asset' 时, 服务端按客户端拼好的完整提示词出图,
        画面比例取 payload['ratio'](1:1/16:9/9:16) —— 资产基准图走这条
        (角色/道具 1:1, 场景 16:9); 不带 mode 的默认分支(镜头概念图)行为不变。"""
        return self.request('canvas/shot_image', payload, timeout=120)

    def canvas_templates(self):
        """内置分镜模板库(2026-11-06 P1-4) → {list:[{key,name,desc,global,style,nodes[]}]}"""
        return self.request('canvas/templates', {}, timeout=30)

    def sb_generate(self, action: str, script_text: str = '', style: str = '',
                    ratio: str = '9:16', assets: list = None, shots: list = None,
                    instruction: str = '', black_first: bool = True):
        """剧本分镜 AI(2026-11-18, 竞品协议适配): generate 全量/append 续写/modify 定向。
        服务端按次扣 T15_POWER_CANVAS 失败自动退款, 提示词资产在服务端 StoryboardAi(防解包)
        → {update:{storyboards,roles,scenes,props,targetedPatches}, charged, power_after}"""
        return self.request('canvas/sb_generate', {
            'action': action, 'script_text': str(script_text or ''),
            'style': str(style or ''), 'ratio': str(ratio or '9:16'),
            'assets': assets or [], 'shots': shots or [],
            'instruction': str(instruction or ''), 'black_first': bool(black_first),
        }, timeout=180)

    # ── 短剧向导(2026-11-25): 带货短剧/探店短剧 AI 两环 —— 视频生成走现有引擎链路 ──
    def dsd_points(self, kind: str, images: list, hint: str = ''):
        """看图识别卖点(按次扣 T15_POWER_CANVAS, 失败服务端自动退款)
        images: 公网直链(image_ref_upload 产物, ≤5 张) → {points, charged, power_after}"""
        return self.request('dsd/points', {'kind': str(kind or 'dsd'),
                                           'images': images or [],
                                           'hint': str(hint or '')[:200]}, timeout=120)

    def dsd_script(self, payload: dict):
        """生成短剧分镜(按次扣 T15_POWER_CANVAS, 失败服务端自动退款)
        payload: {kind,points,industry,mode,duration,direction,image_count}
        → {shots:[{seconds,size,scene,voiceover,emotion}], charged, power_after}"""
        return self.request('dsd/script', payload, timeout=180)

    def md_assets(self, payload: dict):
        """漫剧工作台·云端AI资产归纳(按段扣 price_sb, 失败服务端自动退款)
        payload: {text, known_json} → {roles, scenes, props, charged, power_after}"""
        return self.request('md/assets', payload or {}, timeout=260)

    def md_storyboard(self, payload: dict):
        """漫剧工作台·云端AI拆15s分镜(按批扣 price_sb, 失败服务端自动退款)
        → {shots, summary_update, new_assets, charged, power_after}"""
        return self.request('md/storyboard', payload or {}, timeout=260)

    # ── 视频模板库(2026-11-12): 短视频带货剧情模板, 选模板→换商品名→填豆包视频页 ──
    def vtpl_list(self):
        """全量启用模板(列表带全文, 一次拉完本地缓存)
        → {list:[{id,title,category,duration,product,cover,demo,summary,text}],categories[]}"""
        return self.request('vtpl/list', {}, timeout=30)

    def vtpl_rewrite(self, tpl_id: int, product: str = ''):
        """商品名占位替换(服务端确定性替换, 不用 LLM)
        → {prompt,replaced,product,title,duration}"""
        return self.request('vtpl/rewrite',
                            {'id': int(tpl_id), 'product': str(product or '').strip()},
                            timeout=30)

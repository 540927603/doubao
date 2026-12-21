# -*- coding: utf-8 -*-
"""认证服务: 登录/注册/改密/登出 + 30s 心跳线程 + 本地会话持久化。

互踢感知链路: 其它设备登录 → 服务器清空本设备 token → 本地下一次心跳收到
HTTP 401 / body 401 → KickedError → on_kicked 回调 → 前端遮罩回登录页。
"""
import json
import threading
import time

from . import logcenter, paths
from .api_client import ApiClient, ApiError, KickedError

HEARTBEAT_INTERVAL = 30

# 认证生命周期日志(2026-11-06): 登录/登出/心跳/被踢全落 client.log。
# 排障刚需 —— "登不上/老被踢/开着开着回登录页" 这类反馈此前无任何痕迹。
_auth_log = logcenter.log_fn('auth')


class AuthService:
    def __init__(self, api: ApiClient, brand: dict, dev_id: str, dev_name: str,
                 on_kicked=None, on_membership=None):
        self.api = api
        self.brand = brand
        self.dev_id = dev_id
        self.dev_name = dev_name
        self.on_kicked = on_kicked            # fn(msg) 登录态失效(被挤/改密/禁用)
        self.on_membership = on_membership    # fn(membership) 心跳回报会员状态
        self.session = self._load_session()   # {token, username, agent_code}
        if self.session.get('token'):
            api.set_token(self.session['token'])
            _auth_log('已从本地恢复会话: %s (agent=%s)'
                      % (self.session.get('username'),
                         self.session.get('agent_code') or '-'))
        self._hb_stop = threading.Event()
        self._hb_thread = None
        self._lock = threading.Lock()

    # ── 会话持久化 ──
    def _load_session(self) -> dict:
        try:
            with open(paths.session_file(), 'r', encoding='utf-8') as fp:
                return json.load(fp)
        except Exception:
            return {}

    def _save_session(self):
        try:
            with open(paths.session_file(), 'w', encoding='utf-8') as fp:
                json.dump(self.session, fp, ensure_ascii=False)
        except Exception:
            pass

    @property
    def is_logged_in(self) -> bool:
        return bool(self.session.get('token'))

    @property
    def username(self) -> str:
        return self.session.get('username') or ''

    # ── 对外动作 ──
    def register(self, username: str, password: str, agent_code: str = '') -> dict:
        # agent_code 显式传参(2026-11-09): 安装包丢品牌(brand.json/trailer 均缺失)时,
        # 注册页允许用户手动输入代理商提供的代理码 —— 覆盖空 brand 值并回写 brand,
        # 让本次注册 + 后续 check_update/config/notice 全链路立刻带上正确代理身份。
        eff = (agent_code or '').strip().upper()
        if eff:
            self.brand['agent_code'] = eff
        data = self.api.register(username, password, self.brand.get('agent_code') or '',
                                 self.dev_id, self.dev_name)
        return self._on_auth_ok(data, username)

    def login(self, username: str, password: str, agent_code: str = '') -> dict:
        # agent_code(2026-12-21 多租户隔离): 客户端归属代理, 登录时上报给服务端核对。
        # 优先用安装包自带的 brand 值; 品牌丢失时用登录页手填的兜底值。
        eff = (agent_code or '').strip().upper() or str(self.brand.get('agent_code') or '').strip().upper()
        data = self.api.login(username, password, self.dev_id, self.dev_name, eff)
        return self._on_auth_ok(data, username)

    def _on_auth_ok(self, data: dict, username: str) -> dict:
        token = str(data.get('token') or '')
        if not token:
            _auth_log('%s 登录态异常: 服务器未返回令牌' % username, level='error')
            raise ApiError('登录态异常: 未返回令牌', -3)
        # agent_code 快照优先用 brand 里的实时值(手动输入的代理码已在 register 回写),
        # 服务端返回的 agent 信息若带 agent_code 则以服务端为准(防本地包品牌串号)。
        srv_agent = str((data.get('user') or {}).get('agent_code')
                        or (data.get('agent') or {}).get('agent_code') or '')
        self.session = {'token': token, 'username': username,
                        'agent_code': srv_agent or self.brand.get('agent_code') or ''}
        if srv_agent:
            self.brand['agent_code'] = srv_agent
        # 登录成功即把归属代理固化到 ApiClient(2026-12-21): 之后每个请求都带
        # X-Agent-Code, 服务端持续核对客户端与账号是否同一代理。
        if self.session.get('agent_code'):
            try:
                self.api.set_agent_code(self.session['agent_code'])
            except AttributeError:
                pass
        self.api.set_token(token)
        self._save_session()
        self.start_heartbeat()
        _auth_log('%s 登录成功 (agent=%s, 设备=%s)'
                  % (username, self.session.get('agent_code') or '-', self.dev_name))
        return data

    def logout(self):
        _auth_log('%s 登出' % (self.username or '(未登录)'))
        try:
            self.api.logout()
        except Exception:
            pass  # token 已失效也照常清本地
        self._clear()

    def change_password(self, old_pwd: str, new_pwd: str):
        self.api.change_password(old_pwd, new_pwd)

    def redeem(self, code: str) -> dict:
        return self.api.redeem(code)

    def me(self) -> dict:
        return self.api.me()

    def _clear(self):
        self.session = {}
        self.api.set_token('')
        self._save_session()
        self.stop_heartbeat()

    # ── 心跳线程 ──
    def start_heartbeat(self):
        with self._lock:
            if self._hb_thread and self._hb_thread.is_alive():
                return
            self._hb_stop.clear()
            self._hb_thread = threading.Thread(target=self._heartbeat_loop,
                                               name='t15-heartbeat', daemon=True)
            self._hb_thread.start()

    def stop_heartbeat(self):
        self._hb_stop.set()

    def _heartbeat_loop(self):
        hb_fail_streak = 0   # 连续失败计数: 恢复时能报"恢复", 失败不刷屏(每 30s 一条可接受)
        while not self._hb_stop.wait(HEARTBEAT_INTERVAL):
            if not self.is_logged_in:
                break
            try:
                data = self.api.heartbeat()
                if hb_fail_streak:
                    _auth_log('心跳恢复(此前连续失败 %d 次)' % hb_fail_streak)
                hb_fail_streak = 0
            except KickedError as e:
                _auth_log('心跳被踢下线: %s (用户=%s)' % (e, self.username or '?'),
                          level='error')
                self._clear()
                if self.on_kicked:
                    self.on_kicked(str(e) or '账号已在其它设备登录')
                break
            except ApiError as e:
                hb_fail_streak += 1
                _auth_log('心跳失败(第 %d 次连续): %s' % (hb_fail_streak, e),
                          level='warning')
                continue  # 网络抖动/限流: 静默重试
            except Exception as e:
                hb_fail_streak += 1
                _auth_log('心跳未知异常(第 %d 次连续): %s: %s'
                          % (hb_fail_streak, e.__class__.__name__, e), level='warning')
                continue
            if self.on_membership:
                try:
                    self.on_membership(data.get('membership') or {})
                except Exception:
                    pass

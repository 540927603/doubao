# -*- coding: utf-8 -*-
"""fsg 参考图上传 —— 1:1 复刻 1.2.6 的 top/v1 + /alice/resource + TOS(AWS4) 链路。

1.2.6 的顺序(实测自二进制 0x14067bce0 及 upload.go / signer.go):
  ① GET  https://www.doubao.com/top/v1?Action=ApplyImageUpload&Version=2018-08-01
           &ServiceId=%s&NeedFallback=true&FileSize=%d&FileExtension=%s&s=w0dx1js0hr
        头: User-Agent / Cookie / Referer: https://www.doubao.com / doubao_device_platform
        → 返回 store_info(AccessKey / SecretKey / ServiceID / UploadHosts)
  ② GET  https://www.doubao.com/top/v1?Action=CommitImageUpload&Version=2018-08-01&ServiceId=%s
  ③ POST /alice/resource/v2/sign_url      → 拿到上传凭证(临时 AK/SK/host)
  ④ POST /alice/resource/prepare_upload
  ⑤ POST /alice/resource/register        → 豆包侧图片地址(uri)
  ⑥ 直传 TOS: AWS4-HMAC-SHA256 签名 (x-amz-security-token / x-amz-content-sha256 / crc32)

参考图是**独立前置阶段**: 全部就绪后才允许提交生成请求。
1.2.6 的原文:
  正在准备参考图%d/%d：%s（尚未提交生成）
  图%d 尚未取得豆包图片地址，未提交生成
  图%d %s 未取得上传地址，未提交生成
  图%d %s 上传失败，未提交生成：%w
"""
import datetime
import hashlib
import hmac
import json
import os

import requests

from . import consts as C
from . import log as LOG

ALGO = 'AWS4-HMAC-SHA256'


class UploadError(Exception):
    pass


# ── AWS4 签名(TOS / 火山引擎) ───────────────────────────────────────────────
def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode('utf-8'), hashlib.sha256).digest()


def derive_signing_key(secret_key: str, date_stamp: str, region: str,
                        service: str = 'tos') -> bytes:
    """1.2.6 里叫 deriveSigningKey。"""
    k_date = _hmac(('AWS4' + secret_key).encode('utf-8'), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    return _hmac(k_service, 'aws4_request')


def sign_request(method: str, host: str, path: str, query: str, headers: dict,
                 payload: bytes, access_key: str, secret_key: str,
                 session_token: str, region: str = 'cn-north-1',
                 service: str = 'tos', now=None) -> dict:
    """生成 AWS4 签名头。1.2.6 的 signer.go 用的是同一套。"""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    amzdate = now.strftime('%Y%m%dT%H%M%SZ')
    datestamp = now.strftime('%Y%m%d')
    payload_hash = _sha256(payload)
    h = dict(headers or {})
    h['Host'] = host
    h['X-Amz-Date'] = amzdate
    h['X-Amz-Content-Sha256'] = payload_hash
    if session_token:
        h['X-Amz-Security-Token'] = session_token
    signed_names = sorted(k.lower() for k in h)
    canonical_headers = ''.join('%s:%s\n' % (k, str(h[[kk for kk in h if kk.lower() == k][0]]).strip())
                                 for k in signed_names)
    signed_headers = ';'.join(signed_names)
    canonical_request = '\n'.join([method, path, query, canonical_headers,
                                   signed_headers, payload_hash])
    scope = '%s/%s/%s/aws4_request' % (datestamp, region, service)
    string_to_sign = '\n'.join([ALGO, amzdate, scope, _sha256(canonical_request.encode('utf-8'))])
    signing_key = derive_signing_key(secret_key, datestamp, region, service)
    signature = hmac.new(signing_key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()
    h['Authorization'] = '%s Credential=%s/%s, SignedHeaders=%s, Signature=%s' % (
        ALGO, access_key, scope, signed_headers, signature)
    return h


def crc32(data: bytes) -> int:
    """1.2.6 里 upload.go 有 crc32Sum(校验用的 crc32)。"""
    import zlib
    return zlib.crc32(data) & 0xFFFFFFFF


# ── 第①步: ApplyImageUpload (GET) ──────────────────────────────────────────
def apply_image_upload(cookie_header: str, service_id: str, filename: str,
                       size: int, ext: str, ua: str = C.UA_CHROME,
                       device_platform: str = 'web', timeout: int = 60,
                       proxy: str = '') -> dict:
    """GET top/v1?Action=ApplyImageUpload → 返回 store_info。

    ⚠ 1.2.6 用的是 **GET** 不是 POST(容易踩坑)。
    """
    url = C.URL_APPLY_UPLOAD % (service_id, int(size), ext)
    headers = {
        'User-Agent': ua,
        'Cookie': cookie_header,
        'Referer': C.REFERER_CHAT,
        'doubao_device_platform': device_platform,
    }
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    t0 = LOG.op_begin('upload.apply', {'url': url.split('?')[0], 'size': size, 'ext': ext})
    try:
        r = requests.get(url, headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        LOG.op_end('upload.apply', t0, error=e)
        raise UploadError('ApplyImageUpload 请求失败: %s' % e)
    if r.status_code >= 400:
        raise UploadError('ApplyImageUpload HTTP %d: %s' % (r.status_code, r.text[:200]))
    try:
        data = r.json()
    except Exception as e:
        raise UploadError('parse ApplyImageUpload response failed: %s' % e)
    info = _find_key(data, ('store_info', 'StoreInfo', 'storeInfo'))
    if not info:
        raise UploadError('ApplyImageUpload returned empty store info')
    return info


def commit_image_upload(cookie_header: str, service_id: str, ua: str = C.UA_CHROME,
                        device_platform: str = 'web', timeout: int = 60,
                        proxy: str = '') -> dict:
    url = C.URL_COMMIT_UPLOAD % service_id
    headers = {
        'User-Agent': ua,
        'Cookie': cookie_header,
        'Referer': C.REFERER_CHAT,
        'doubao_device_platform': device_platform,
    }
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.get(url, headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise UploadError('CommitImageUpload 请求失败: %s' % e)
    if r.status_code >= 400:
        raise UploadError('CommitImageUpload HTTP %d: %s' % (r.status_code, r.text[:200]))
    try:
        return r.json()
    except Exception:
        return {}


def _find_key(obj, keys):
    """递归找第一个存在的 key(豆包返回结构层级不稳定, 1.2.6 也是这么兜的)。"""
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k]:
                return obj[k]
        for v in obj.values():
            got = _find_key(v, keys)
            if got:
                return got
    elif isinstance(obj, list):
        for v in obj:
            got = _find_key(v, keys)
            if got:
                return got
    return None


# ── 第③⑤步: /alice/resource/* ─────────────────────────────────────────────
def _alice_post(path: str, cookie_header: str, payload: dict, ua: str = C.UA_CHROME,
                timeout: int = 60, proxy: str = '', referer: str = C.REFERER_CHAT) -> dict:
    url = C.ORIGIN + path
    headers = {
        'Content-Type': 'application/json',
        'User-Agent': ua,
        'Cookie': cookie_header,
        'Referer': referer,
        'Origin': C.ORIGIN,
    }
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.post(url, data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise UploadError('%s 请求失败: %s' % (path, e))
    if r.status_code >= 400:
        raise UploadError('%s HTTP %d: %s' % (path, r.status_code, r.text[:200]))
    try:
        return r.json()
    except Exception as e:
        raise UploadError('%s 返回解析失败: %s' % (path, e))


def register_resource(cookie_header: str, filename: str, size: int, mime: str,
                      ua: str = C.UA_CHROME, timeout: int = 60, proxy: str = '') -> dict:
    """POST /alice/resource/register —— 拿豆包侧图片地址(uri)。"""
    payload = {'file_name': filename, 'size': int(size), 'content_type': mime}
    return _alice_post(C.URL_ALICE_REGISTER, cookie_header, payload, ua, timeout, proxy)


def prepare_upload(cookie_header: str, filename: str, size: int, mime: str,
                   ua: str = C.UA_CHROME, timeout: int = 60, proxy: str = '') -> dict:
    payload = {'file_name': filename, 'size': int(size), 'content_type': mime}
    return _alice_post(C.URL_ALICE_PREPARE, cookie_header, payload, ua, timeout, proxy)


def sign_url(cookie_header: str, service_id: str, filename: str, size: int,
             ua: str = C.UA_CHROME, timeout: int = 60, proxy: str = '') -> dict:
    payload = {'service_id': service_id, 'file_name': filename, 'size': int(size)}
    return _alice_post(C.URL_ALICE_SIGN, cookie_header, payload, ua, timeout, proxy)


# ── 素材授权确认 / 动作栏(1.2.6 同款端点) ──────────────────────────────────
def upload_ask_human_result(cookie_header: str, body: dict,
                             ua: str = C.UA_CHROME, timeout: int = 60,
                             proxy: str = '') -> dict:
    """POST /alice/office/tool_local/upload_ask_human_result —— 素材授权确认。

    1.2.6 是调页面里的 AGWUploadAskHumanResult 服务; 那个服务最后打的也是这个端点
    (原版 AI.exe 里字符串 '/alice/office/tool_local/upload_ask_human_result' 逐字存在)。
    body 用平台下发的 downlink_body 原样回传(平台给你什么就回什么)。
    """
    if not isinstance(body, dict) or not body:
        raise UploadError('缺少素材授权的 downlink_body')
    return _alice_post(C.URL_ALICE_ASK_HUMAN, cookie_header, body, ua, timeout, proxy)


def action_bar_conf(cookie_header: str, ua: str = C.UA_CHROME, timeout: int = 30,
                    proxy: str = '') -> dict:
    """GET /alice/slot/action_bar_v3/get_item_conf —— 动作栏配置。

    里面有 office(办公) / creation(创作) 两个 action 及其 option_list,
    用来判断这个账号有没有办公额度、该走哪条通道。
    """
    url = C.ORIGIN + C.URL_ALICE_ACTION_BAR
    headers = {'User-Agent': ua, 'Cookie': cookie_header,
               'Referer': C.REFERER_CHAT, 'Origin': C.ORIGIN}
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.get(url, headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise UploadError('%s 请求失败: %s' % (C.URL_ALICE_ACTION_BAR, e))
    if r.status_code >= 400:
        raise UploadError('%s HTTP %d: %s' % (C.URL_ALICE_ACTION_BAR, r.status_code,
                                               r.text[:200]))
    try:
        return r.json()
    except Exception as e:
        raise UploadError('%s 返回解析失败: %s' % (C.URL_ALICE_ACTION_BAR, e))


# ── 第⑥步: TOS 直传(AWS4) ─────────────────────────────────────────────────
def put_to_tos(cred: dict, data: bytes, content_type: str = 'image/jpeg',
               proxy: str = '', timeout: int = 120) -> str:
    """用 sign_url 返回的凭证直传 TOS, 返回可访问的 url。

    cred 需要含: host / access_key / secret_key / session_token(可选) / path / region
    """
    host = cred.get('host') or cred.get('Host') or ''
    if not host:
        raise UploadError('上传凭证缺少 host')
    access_key = cred.get('access_key') or cred.get('AccessKey') or ''
    secret_key = cred.get('secret_key') or cred.get('SecretKey') or ''
    token = cred.get('session_token') or cred.get('SessionToken') or ''
    path = cred.get('path') or cred.get('key') or cred.get('Path') or ''
    region = cred.get('region') or 'cn-north-1'
    if not path.startswith('/'):
        path = '/' + path
    headers = sign_request('PUT', host, path, '', {'Content-Type': content_type},
                           data, access_key, secret_key, token, region)
    url = ('https://%s%s' % (host, path)) if not path.startswith('http') else path
    proxies = {'http': proxy, 'https': proxy} if proxy else None
    try:
        r = requests.put(url, data=data, headers=headers, timeout=timeout, proxies=proxies)
    except Exception as e:
        raise UploadError('TOS 上传失败: %s' % e)
    if r.status_code >= 400:
        raise UploadError('TOS 上传 HTTP %d: %s' % (r.status_code, r.text[:200]))
    return url


# ── 编排: 一张参考图的完整上传 ─────────────────────────────────────────────
def upload_reference_image(cookie_header: str, filename: str, data: bytes,
                            service_id: str = '', ua: str = C.UA_CHROME,
                            proxy: str = '') -> dict:
    """完整走一遍 ①→⑥, 返回 {'uri':…, 'url':…, 'identifier':…}。

    uri 给豆包(attachment_block.image.uri), url 是 TOS 原图地址。
    """
    ext = os.path.splitext(filename)[1].lstrip('.') or 'jpg'
    mime = 'image/%s' % ('jpeg' if ext.lower() in ('jpg', 'jpeg') else ext.lower())
    size = len(data)

    store = apply_image_upload(cookie_header, service_id, filename, size, ext, ua=ua, proxy=proxy)
    commit_image_upload(cookie_header, service_id, ua=ua, proxy=proxy)

    ak = _find_key(store, ('access_key', 'AccessKey', 'AccessKeyId')) or ''
    sk = _find_key(store, ('secret_key', 'SecretKey')) or ''
    host = _find_key(store, ('upload_host', 'UploadHost', 'host', 'Host')) or ''
    hosts = _find_key(store, ('upload_hosts', 'UploadHosts')) or []
    if isinstance(hosts, list) and hosts and not host:
        host = hosts[0]
    sid = _find_key(store, ('service_id', 'ServiceID', 'ServiceId')) or service_id

    cred = sign_url(cookie_header, sid, filename, size, ua=ua, proxy=proxy)
    cred = cred.get('data') or cred.get('result') or cred
    access = _find_key(cred, ('access_key', 'AccessKey', 'AccessKeyId')) or ak
    secret = _find_key(cred, ('secret_key', 'SecretKey')) or sk
    token = _find_key(cred, ('session_token', 'SessionToken', 'x-amz-security-token')) or ''
    up_host = _find_key(cred, ('host', 'Host', 'upload_host')) or host
    path = _find_key(cred, ('path', 'key', 'Path', 'object_key')) or ''
    region = _find_key(cred, ('region', 'Region')) or 'cn-north-1'
    if not path:
        raise UploadError('上传凭证缺少 path')

    url = put_to_tos({'host': up_host, 'access_key': access, 'secret_key': secret,
                       'session_token': token, 'path': path, 'region': region},
                      data, content_type=mime, proxy=proxy)

    reg = register_resource(cookie_header, filename, size, mime, ua=ua, proxy=proxy)
    uri = _find_key(reg, ('uri', 'Url', 'url', 'image_uri')) or url
    identifier = _find_key(reg, ('identifier', 'Identifier', 'id')) or ''
    return {'uri': uri, 'url': url, 'identifier': identifier, 'filename': filename}

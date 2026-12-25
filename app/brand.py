# -*- coding: utf-8 -*-
"""品牌 trailer 解析: 与服务器 PHP t15_brand_trailer_read 字节级一致。

trailer 追加在 exe 尾部:
    \\n<<<T15BRAND_V1>>>{json}<<<T15BRAND_END>>>{crc32 hex 8位}\\n
解析规则: 只读文件尾部 2MB, 从后往前找 V1 标记(rfind), END 标记后取 8 字节 crc,
zlib.crc32(json_bytes) 与之不符则视为无效。
"""
import json
import zlib

from . import logcenter
from . import sitecfg

_log = logcenter.log_fn('brand')

MARK_V1 = b'<<<T15BRAND_V1>>>'
MARK_END = b'<<<T15BRAND_END>>>'
TAIL_MAX = 2 * 1024 * 1024


def read_brand_tail(path: str) -> dict:
    """从 exe 自身尾部解析品牌; 无效返回空 dict(裸模板走开发默认品牌)。"""
    try:
        import os
        size = os.path.getsize(path)
        with open(path, 'rb') as fp:
            fp.seek(max(0, size - TAIL_MAX))
            tail = fp.read()
        pos = tail.rfind(MARK_V1)
        if pos < 0:
            _log('尾部无品牌 trailer(裸模板走开发默认): %s size=%.1fMB'
                 % (os.path.basename(path), size / 1048576))
            return {}
        end = tail.find(MARK_END, pos)
        if end < 0:
            _log('trailer 损坏: V1 标记后缺 END 标记: %s' % path, level='warning')
            return {}
        raw = tail[pos + len(MARK_V1):end]
        crc = tail[end + len(MARK_END):end + len(MARK_END) + 8]
        if len(crc) != 8:
            _log('trailer 损坏: END 后 crc 不足 8 字节(len=%d): %s'
                 % (len(crc), path), level='warning')
            return {}
        crc_txt = crc.decode('ascii', 'ignore')
        actual = '%08x' % (zlib.crc32(raw) & 0xffffffff)
        if actual != crc_txt:
            _log('trailer crc 不符(写入=%s 实算=%s): %s'
                 % (crc_txt, actual, path), level='warning')
            return {}
        data = json.loads(raw.decode('utf-8'))
        if not isinstance(data, dict):
            _log('trailer JSON 非对象: %s' % type(data).__name__, level='warning')
            return {}
        _log('品牌 trailer 解析成功: agent=%s app=%s'
             % (data.get('agent_code'), data.get('app_name')))
        return data
    except Exception as e:
        _log('品牌 trailer 解析异常: %s: %s: %s'
             % (path, type(e).__name__, e), level='error')
        return {}


def read_brand_file(path: str) -> dict:
    """读安装器释放的 brand.json(PS5 UTF8 带 BOM, 用 utf-8-sig 兼容); 无效返回空 dict。"""
    try:
        with open(path, encoding='utf-8-sig') as fp:
            data = json.load(fp)
        if not isinstance(data, dict):
            _log('brand.json 非 JSON 对象: %s' % path, level='warning')
            return {}
        _log('brand.json 读取成功: agent=%s app=%s'
             % (data.get('agent_code'), data.get('app_name')))
        return data
    except FileNotFoundError:
        return {}
    except Exception as e:
        _log('brand.json 解析失败: %s: %s: %s'
             % (path, type(e).__name__, e), level='warning')
        return {}


def _ver_key(v) -> tuple:
    """'1.0.159' → (1,0,159); 非数字版本('dev'/异常) → () 恒视为最小。"""
    try:
        return tuple(int(x) for x in str(v or '').strip().split('.'))
    except ValueError:
        return ()


def read_brand(exe: str = '', sidecar: str = '') -> dict:
    """brand.json 优先; 但 exe 尾部 trailer 版本更新时以 trailer 为准。

    2026-11-25 真机升级验证定位的升级死循环兜底: 安装层 brand.json 覆盖一旦
    失败(FileCopy FailIfDestExists 语义坑), {app}\brand.json 停在旧版本, 而它
    优先级高于每次升级必然重注入的 exe trailer → 客户端自报旧版 → 服务端永远
    提示更新。客户端按版本取两者中更新的一侧, 安装层任何同类 bug 不再卡死升级。
    """
    import os
    if not sidecar and exe:
        sidecar = os.path.join(os.path.dirname(exe), 'brand.json')
    side = read_brand_file(sidecar)
    tail = read_brand_tail(exe)
    if side and tail:
        if _ver_key(tail.get('version')) > _ver_key(side.get('version')):
            _log('brand.json 版本(%s)落后于 exe trailer(%s), 以 trailer 为准'
                 % (side.get('version'), tail.get('version')))
            return tail
        return side
    return side or tail


def heal_fetch(api_base: str, current_version: str, device_id: str = '') -> dict:
    """品牌丢失自愈(2026-12-21): 向服务端 /app/brand 拉取本机归属代理的品牌。

    服务端解析顺序: 代理码 → 设备→代理映射(公告/配置/升级接口曾带 agent_code 登记)。
    返回与 brand.json 同构的 trailer dict; 失败/无效返回 {}(不阻断启动)。
    """
    try:
        import requests
        base = (api_base or '').rstrip('/')
        if not base:
            return {}
        headers = {'Content-Type': 'application/json'}
        if device_id:
            headers['X-Device-Id'] = device_id
        resp = requests.post(base + '/app/brand',
                             json={'version': current_version or ''},
                             headers=headers, timeout=8)
        body = resp.json()
        if int(body.get('code', -1)) != 0:
            _log('品牌自愈被拒: %s' % body.get('msg'), level='warning')
            return {}
        data = body.get('data') or {}
        b = data.get('brand')
        if not isinstance(b, dict) or not (b.get('agent_code') and b.get('version')):
            _log('品牌自愈响应缺 brand/agent_code', level='warning')
            return {}
        _log('品牌自愈成功: agent=%s app=%s ver=%s (build %s)'
             % (b.get('agent_code'), b.get('app_name'), b.get('version'),
                data.get('build_id')))
        return b
    except Exception as e:
        _log('品牌自愈请求异常: %s: %s' % (type(e).__name__, e), level='warning')
        return {}


def normalize(brand: dict, dev_api_base: str = '') -> dict:
    """补齐缺省字段, 裸模板(无 trailer)回退开发默认值。"""
    bundled = brand.get('bundled') or {}
    return {
        'agent_code': brand.get('agent_code', ''),
        'agent_id': int(brand.get('agent_id', 0) or 0),
        'app_name': brand.get('app_name') or 'AI工作台',
        'version': brand.get('version') or 'dev',
        'api_base': brand.get('api_base') or dev_api_base,
        # 站点对外地址(2026-11-27 画布图片裂开修复): normalize 白名单原来漏了它,
        # 前端 cvImgSrc() 只读 brand.site_url → 恒 undefined → 相对路径 /upload/canvas/x
        # 在 file:// 页面里解析成 file:///upload/canvas/x → 分镜图/角色卡全裂。
        # api_base 是 site_url + /api, 取不到时从 site.json 兜底。
        'site_url': (brand.get('site_url') or sitecfg.site_url()
                     or (brand.get('api_base') or dev_api_base).rstrip('/').rsplit('/api', 1)[0]),
        'logo_ico_b64': brand.get('icon_ico_b64') or brand.get('logo_ico_b64') or '',
        # 品牌 logo 图片地址(服务端站点), UI 登录页/顶栏展示用; 加载失败自动回退文字徽标
        'icon_png_url': brand.get('icon_png_url') or '',
        # 安装阶段一律内置离线解压(安装包自带 Chromium zip), 绝不允许安装期联网下载;
        # 仅客户端首启 engine/chromium.py 保留"内核缺失才补下"的兜底
        'chromium_download_at_install': False,
        'extensions': bundled.get('extensions') or ['doubao-intl'],
        'doubao_intl_default_on': bool(bundled.get('doubao_intl_default_on', True)),
        # 主题: light(默认浅色工作台) / dark(经典深色); agent 打包时选择
        'theme': 'light' if str(brand.get('theme') or '').lower() != 'dark' else 'dark',
    }

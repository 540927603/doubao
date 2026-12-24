# -*- coding: utf-8 -*-
"""小说书源适配器框架(2026-12-25 第五十二批)。

参照软件「AIGC工作台」的「小说内容下载」功能 1:1 复刻:
    搜索(书名/作者) → 详情页 → 章节列表 → 读单章正文 → 合并全书 → 按章拆分

为什么做成适配器框架(而不是把 25 个站硬写死在一个函数里):
  · 加一个站 = 加一个 BookSource 子类, 不动调度/下载/拆分/UI 任何一行
  · 每个源把「取数」(联网) 与「解析」(纯函数) 分开 —— 解析层可离线用 mock 门禁验证,
    不必真连小说站(真连容易被封 IP, 也拖慢开发)
  · 统一字段契约, 上层(下载器 / UI)对所有书源一视同仁

统一契约(所有书源都必须返回这些字段, 少一个上层就补默认值):
    search(keyword, page) -> [ {source, source_name, book_id, title, author,
                                 url, cover, intro, latest, chapter_count} ]
    detail(ref)           -> {source, book_id, title, author, intro, cover,
                               tags[], latest, chapter_count}
    chapters(detail)      -> [ {index, id, title, url, source, book_id} ]
    chapter_text(chapter) -> str(正文纯文本, 已去广告/脚本/标签)

本次接 3 个源:
  · qimao    七猫小说 —— 走逆向 API 网关 api-bc.wtzw.com / api-ks.wtzw.com
  · xbiqugu  笔趣阁   —— www.xbiqugu.la  (/modules/article/waps.php)
  · dxmwx    小说阅读 —— www.dxmwx.org  (/search.html /book/ /chapter/)

⚠ 开发期只做过离线 mock 验证(见 scripts/t15_novel_dl_check.py):
  没有对任何真实小说站发过请求。上线后第一次真连留给用户/代理自己跑。
"""
import hashlib
import json
import re
import time
from html import unescape
from urllib.parse import urljoin

try:  # requests 不是硬依赖: 解析层(门禁用)不需要它
    import requests
except Exception:  # noqa: BLE001
    requests = None


DEFAULT_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')

DEFAULT_TIMEOUT = 15          # 单次 HTTP 超时(秒)
CHAPTER_TIMEOUT = 20         # 单章正文超时上限(秒)
MAX_RETRY = 2                 # 单章失败重试次数


class SourceError(Exception):
    """书源取数失败(可直接回给 UI 的 msg)。"""


# ─────────────────────────────────────────────────────────────
# HTTP 助手
# ─────────────────────────────────────────────────────────────

def _decode_body(raw: bytes, ctype: str = '') -> str:
    """按 charset 解码(小说站 GBK/UTF-8 混用很常见)。"""
    enc = ''
    m = re.search(r'charset=["\']?([\w-]+)', ctype or '', re.I)
    if m:
        enc = m.group(1)
    if not enc:
        m = re.search(rb'charset=["\']?([\w-]+)', raw[:4096], re.I)
        if m:
            enc = m.group(1).decode('ascii', 'ignore')
    for e in ([enc] if enc else []) + ['utf-8', 'gb18030']:
        try:
            return raw.decode(e)
        except Exception:  # noqa: BLE001
            continue
    return raw.decode('utf-8', 'ignore')


def http_get(url, params=None, headers=None, timeout=DEFAULT_TIMEOUT) -> str:
    """GET 一个网页/接口, 返回解码后的文本。失败抛 SourceError。"""
    if requests is None:
        raise SourceError('缺少 requests 依赖, 无法联网取数')
    hdr = {'User-Agent': DEFAULT_UA,
           'Accept-Language': 'zh-CN,zh;q=0.9',
           'Accept': 'text/html,application/json,application/xhtml+xml,*/*;q=0.8'}
    hdr.update(headers or {})
    try:
        r = requests.get(url, params=params, headers=hdr, timeout=timeout)
    except Exception as e:  # noqa: BLE001 网络异常统一转 SourceError
        raise SourceError('请求失败: %s' % str(e)[:160])
    if r.status_code != 200:
        raise SourceError('HTTP %d: %s' % (r.status_code, url))
    return _decode_body(r.content, r.headers.get('Content-Type', ''))


def http_get_json(url, params=None, headers=None, timeout=DEFAULT_TIMEOUT) -> dict:
    """GET 一个 JSON 接口。失败抛 SourceError。"""
    txt = http_get(url, params=params, headers=headers, timeout=timeout)
    try:
        data = json.loads(txt)
    except Exception:  # noqa: BLE001
        raise SourceError('返回不是合法 JSON: %s' % txt[:120])
    return data if isinstance(data, dict) else {'data': data}



# ─────────────────────────────────────────────────────────────
# HTML 纯函数(离线可测)
# ─────────────────────────────────────────────────────────────

_SCRIPT_RE = re.compile(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>')
_TAG_RE = re.compile(r'<[^>]+>')


def strip_tags(html: str) -> str:
    """HTML → 纯文本(去脚本/样式/标签, 保留段落换行)。"""
    s = _SCRIPT_RE.sub('', html or '')
    s = re.sub(r'(?i)<br\s*/?>', '\n', s)
    s = re.sub(r'(?i)</(p|div|li|tr|h[1-6])>', '\n', s)
    s = _TAG_RE.sub('', s)
    s = unescape(s)
    s = s.replace('\u3000', ' ').replace('\xa0', ' ')
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r' *\n *', '\n', s)
    s = re.sub(r'\n{3,}', '\n\n', s)
    return s.strip()


def first_match(html: str, patterns, flags=re.S) -> str:
    """按顺序试多个正则, 取第一个非空捕获组(纯函数, 门禁直接测)。"""
    for pat in patterns:
        m = re.search(pat, html or '', flags)
        if m:
            try:
                v = m.group(1)
            except IndexError:
                v = ''
            v = unescape(v or '').strip()
            if v:
                return v
    return ''


def text_of(html: str, patterns) -> str:
    """first_match + 去标签(正文块常用)。"""
    raw = first_match(html, patterns)
    return strip_tags(raw) if raw else ''


def abs_url(base: str, href: str) -> str:
    try:
        return urljoin(base, href or '')
    except Exception:  # noqa: BLE001
        return href or ''


# ─────────────────────────────────────────────────────────────
# 书源基类
# ─────────────────────────────────────────────────────────────

class BookSource:
    """书源适配器基类。加一个新站 = 写一个子类 + 注册到 SOURCES。"""

    key = ''
    name = ''
    base = ''
    desc = ''

    # ── 四个必须实现的方法 ──
    def search(self, keyword, page=1):
        raise NotImplementedError

    def detail(self, ref):
        raise NotImplementedError

    def chapters(self, detail):
        raise NotImplementedError

    def chapter_text(self, chapter, timeout=None):
        """读单章正文。timeout=None 时用该源默认超时(见 CHAPTER_TIMEOUT)。"""
        raise NotImplementedError

    # ── 公共小工具 ──
    def make_result(self, title, author='', book_id='', url='', **kw):
        r = {'source': self.key, 'source_name': self.name,
             'book_id': str(book_id or ''), 'title': str(title or '').strip(),
             'author': str(author or '').strip(), 'url': url or '',
             'cover': '', 'intro': '', 'latest': '', 'chapter_count': 0}
        r.update(kw)
        return r

    def make_chapter(self, index, cid, title, url='', book_id=''):
        return {'index': int(index), 'id': str(cid or ''),
                'title': str(title or '').strip(), 'url': url or '',
                'source': self.key, 'book_id': str(book_id or '')}

    def info(self) -> dict:
        return {'key': self.key, 'name': self.name, 'base': self.base,
                'desc': self.desc}


# ─────────────────────────────────────────────────────────────
# 七猫(专用模式): 走 api-bc.wtzw.com / api-ks.wtzw.com 逆向网关
# ─────────────────────────────────────────────────────────────

class QiMaoSource(BookSource):
    """七猫小说。

    网关契约(公开逆向资料整理, 见文件头说明):
      搜索  GET  https://api-bc.wtzw.com/search/v1/words
            参数 extend/tab/gender/refresh_state/page/wd/is_short_story_user + sign
            返回 data.books[] (id / original_title / author / image_link / introduction)
      章节  GET  https://www.qimao.com/api/book/chapter-list?book_id=<id>
            返回 data.chapters[] (chapter_id / chapter_title)
      正文  GET  https://api-ks.wtzw.com/api/v1/chapter/content
            参数 id / chapterId + sign
            返回 data.content = base64(AES-CBC(iv) 密文), 解密后是正文

    sign = md5(''.join('k=v' for k,v in sorted(params)) + SIGN_KEY)
    """

    key = 'qimao'
    name = '七猫小说'
    base = 'https://www.qimao.com'
    desc = '七猫专用模式 · 走 api-bc/api-ks 逆向网关'

    API_BC = 'https://api-bc.wtzw.com'
    API_KS = 'https://api-ks.wtzw.com'
    SEARCH_URL = API_BC + '/search/v1/words'
    DETAIL_URL = API_BC + '/api/v4/book/detail'
    CHAPTER_LIST_URL = base + '/api/book/chapter-list'
    CONTENT_URL = API_KS + '/api/v1/chapter/content'

    SIGN_KEY = 'd3dGiJc651gSQ8w1'
    AES_KEY_HEX = '32343263636238323330643730396531'   # ascii "242ccb8230d709e1"

    # ── 签名 ──
    @classmethod
    def make_sign(cls, params: dict) -> str:
        s = ''.join('%s=%s' % (k, params[k]) for k in sorted(params))
        return hashlib.md5((s + cls.SIGN_KEY).encode('utf-8')).hexdigest()

    @classmethod
    def api_headers(cls) -> dict:
        return {'platform': 'android', 'reg': '0', 'net-env': '1',
                'channel': 'unknown', 'app-version': '51110',
                'AUTHORIZATION': '', 'application-id': 'com.kmxs.reader',
                'Referer': cls.base + '/'}

    # ── 正文解密 ──
    @classmethod
    def decrypt_content(cls, encrypted: str) -> str:
        """base64 → hex → iv(前 32 hex) + 密文 → AES-CBC 解密 → PKCS7 去填充。"""
        import base64
        try:
            raw = base64.b64decode(encrypted or '')
        except Exception as e:  # noqa: BLE001
            raise SourceError('正文 base64 解码失败: %s' % str(e)[:120])
        hexs = raw.hex()
        if len(hexs) < 64:
            raise SourceError('正文密文长度异常')
        iv = bytes.fromhex(hexs[:32])
        data = bytes.fromhex(hexs[32:])
        try:
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        except Exception as e:  # noqa: BLE001
            raise SourceError('缺少 cryptography 依赖, 无法解密正文: %s' % str(e)[:120])
        try:
            d = Cipher(algorithms.AES(bytes.fromhex(cls.AES_KEY_HEX)),
                       modes.CBC(iv)).decryptor()
            out = d.update(data) + d.finalize()
        except Exception as e:  # noqa: BLE001
            raise SourceError('正文解密失败: %s' % str(e)[:120])
        pad = out[-1] if out else 0
        if 0 < pad <= 16 and out[-pad:] == bytes([pad]) * pad:
            out = out[:-pad]
        return out.decode('utf-8', 'ignore').strip()

    # ── 解析纯函数(门禁直接测) ──
    @classmethod
    def parse_search(cls, data) -> list:
        books = ((data or {}).get('data') or {}).get('books') or []
        out = []
        for b in books:
            if not isinstance(b, dict):
                continue
            if str(b.get('show_type', '0')) not in ('0', ''):
                continue        # show_type != 0 是短剧/有声书, 不是小说
            bid = str(b.get('id') or '').strip()
            if not bid:
                continue
            try:
                cnt = int(b.get('chapter_number') or 0)
            except (TypeError, ValueError):
                cnt = 0
            out.append({
                'source': cls.key, 'source_name': cls.name, 'book_id': bid,
                'title': str(b.get('original_title') or b.get('title') or '').strip(),
                'author': str(b.get('author') or '').strip(),
                'url': '%s/shuku/%s/' % (cls.base, bid),
                'cover': str(b.get('image_link') or '').strip(),
                'intro': str(b.get('introduction') or '').strip(),
                'latest': str(b.get('last_chapter_title')
                              or b.get('update_title') or '').strip(),
                'chapter_count': cnt,
            })
        return out

    @classmethod
    def parse_chapter_list(cls, data, book_id='') -> list:
        chs = ((data or {}).get('data') or {}).get('chapters') or []
        out = []
        for c in chs:
            if not isinstance(c, dict):
                continue
            cid = str(c.get('chapter_id') or c.get('id') or '').strip()
            if not cid:
                continue
            out.append({'index': len(out) + 1, 'id': cid,
                        'title': str(c.get('chapter_title')
                                     or c.get('title') or '').strip(),
                        'url': '', 'source': cls.key, 'book_id': str(book_id)})
        return out

    @classmethod
    def parse_chapter_content(cls, data) -> str:
        content = ((data or {}).get('data') or {}).get('content') or ''
        if not content:
            return ''
        return cls.decrypt_content(content)

    @classmethod
    def parse_detail_json(cls, data) -> dict:
        d = (data or {}).get('data') or {}
        if not isinstance(d, dict):
            d = {}
        tags = d.get('tags') or d.get('tag_list') or []
        if not isinstance(tags, list):
            tags = []
        try:
            cnt = int(d.get('chapter_number') or 0)
        except (TypeError, ValueError):
            cnt = 0
        return {'source': cls.key, 'source_name': cls.name,
                'book_id': str(d.get('id') or d.get('book_id') or '').strip(),
                'title': str(d.get('book_name') or d.get('title')
                             or d.get('original_title') or '').strip(),
                'author': str(d.get('author') or '').strip(),
                'intro': str(d.get('introduction') or d.get('intro')
                             or d.get('description') or '').strip(),
                'cover': str(d.get('image_link') or d.get('cover') or '').strip(),
                'tags': [str(t) for t in tags if isinstance(t, (str, int))],
                'latest': str(d.get('last_chapter_title') or '').strip(),
                'chapter_count': cnt}

    @classmethod
    def parse_detail_html(cls, html, book_id='') -> dict:
        """详情页 HTML 兜底解析(www.qimao.com/shuku/<id>/)。"""
        title = text_of(html, [
            r'<span[^>]*class="[^"]*book-name[^"]*"[^>]*>(.*?)</span>',
            r'<span[^>]*class="[^"]*\btxt\b[^"]*"[^>]*>(.*?)</span>',
            r'<h1[^>]*class="[^"]*book-title[^"]*"[^>]*>(.*?)</h1>',
        ])
        author = text_of(html, [
            r'<span[^>]*class="[^"]*book-author[^"]*"[^>]*>(.*?)</span>',
            r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>',
            r'<div[^>]*class="[^"]*sub-title[^"]*"[^>]*>.*?作者[:：]?\s*([^<]{1,30})',
        ])
        intro = text_of(html, [
            r'<div[^>]*class="[^"]*book-introduction-item[^"]*"[^>]*>.*?'
            r'<div[^>]*class="[^"]*qm-with-title-tb[^"]*"[^>]*>(.*?)</div>',
            r'<p[^>]*class="[^"]*book-intro[^"]*"[^>]*>(.*?)</p>',
        ])
        cover = first_match(html, [
            r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*wrap-pic[^"]*"',
            r'<img[^>]*class="[^"]*wrap-pic[^"]*"[^>]*src="([^"]+)"',
        ])
        tag = text_of(html, [r'<div[^>]*class="[^"]*qm-tag[^"]*"[^>]*>(.*?)</div>'])
        latest = text_of(html, [
            r'<div[^>]*class="[^"]*update-info[^"]*"[^>]*>(.*?)</div>',
        ])
        return {'source': cls.key, 'source_name': cls.name,
                'book_id': str(book_id or ''), 'title': title, 'author': author,
                'intro': intro, 'cover': cover,
                'tags': [t for t in re.split(r'[,、/|\s]+', tag) if t],
                'latest': latest, 'chapter_count': 0}

    # ── 四个主方法 ──
    def search(self, keyword, page=1):
        kw = str(keyword or '').strip()
        if not kw:
            return []
        params = {'extend': '', 'tab': '0', 'gender': '0', 'refresh_state': '8',
                  'page': int(page or 1), 'wd': kw, 'is_short_story_user': '0'}
        params['sign'] = self.make_sign(params)
        data = http_get_json(self.SEARCH_URL, params=params,
                             headers=self.api_headers())
        return self.parse_search(data)

    def detail(self, ref):
        book_id = str(ref or '').strip()
        if not book_id:
            raise SourceError('缺少书籍 ID')
        # 1) 网关详情(七猫专用模式)
        try:
            params = {'id': book_id}
            params['sign'] = self.make_sign(params)
            data = http_get_json(self.DETAIL_URL, params=params,
                                 headers=self.api_headers())
            d = self.parse_detail_json(data)
            if d.get('title'):
                d['book_id'] = d.get('book_id') or book_id
                return d
        except Exception:  # noqa: BLE001 网关路径没命中就走 HTML 兜底
            pass
        # 2) 详情页 HTML 兜底
        html = http_get('%s/shuku/%s/' % (self.base, book_id))
        d = self.parse_detail_html(html, book_id)
        if not d.get('title'):
            raise SourceError('详情解析失败: %s' % book_id)
        return d

    def chapters(self, detail):
        book_id = str((detail or {}).get('book_id') or '').strip()
        if not book_id:
            raise SourceError('缺少书籍 ID, 取不到章节')
        data = http_get_json(self.CHAPTER_LIST_URL, params={'book_id': book_id},
                             headers=self.api_headers())
        return self.parse_chapter_list(data, book_id)

    def chapter_text(self, chapter, timeout=None):
        c = chapter or {}
        params = {'id': str(c.get('book_id') or ''),
                  'chapterId': str(c.get('id') or '')}
        params['sign'] = self.make_sign(params)
        data = http_get_json(self.CONTENT_URL, params=params,
                             headers=self.api_headers(),
                             timeout=timeout or DEFAULT_TIMEOUT)
        return self.parse_chapter_content(data)


# ─────────────────────────────────────────────────────────────
# 通用站 1: 笔趣阁 www.xbiqugu.la
# ─────────────────────────────────────────────────────────────

class XbiquguSource(BookSource):
    """笔趣阁(www.xbiqugu.la)—— 苹果CMS 手机版模板。

    搜索 GET /modules/article/waps.php?searchkey=<kw>&searchtype=all
    详情 GET /book/<id>/
    章节 GET /book/<id>/  (页面里的 /read/<id>/ 链接)
    正文 GET /read/<id>/
    """

    key = 'xbiqugu'
    name = '笔趣阁'
    base = 'https://www.xbiqugu.la'
    desc = '通用书源 · www.xbiqugu.la'

    SEARCH_URL = base + '/modules/article/waps.php'

    # ── 解析纯函数 ──
    @classmethod
    def parse_search(cls, html) -> list:
        out = []
        seen = set()
        blocks = re.split(r'(?i)<div[^>]*class="[^"]*module-item[^"]*"', html or '')
        for blk in blocks[1:]:
            href = first_match(blk, [r'<a[^>]*href="(/book/\d+/?)"'])
            title = text_of(blk, [
                r'<a[^>]*class="[^"]*module-item-title[^"]*"[^>]*>(.*?)</a>',
                r'<a[^>]*href="/book/\d+/?[^"]*"[^>]*>(.*?)</a>',
            ])
            if not href or not title:
                continue
            book_id = re.search(r'/book/(\d+)', href)
            book_id = book_id.group(1) if book_id else ''
            if not book_id or book_id in seen:
                continue
            seen.add(book_id)
            author = text_of(blk, [
                r'<p[^>]*class="[^"]*module-item-author[^"]*"[^>]*>(.*?)</p>',
                r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>',
            ])
            author = re.sub(r'^(作者|作\s*者)[:：]\s*', '', author).strip()
            latest = text_of(blk, [
                r'<p[^>]*class="[^"]*module-item-last[^"]*"[^>]*>(.*?)</p>',
            ])
            latest = re.sub(r'^(最新章节|更新至|最新)[:：]?\s*', '', latest).strip()
            out.append(cls._result(title, author, book_id, latest))
        if out:
            return out
        # 兜底: 直接扫 /book/<id>/ 链接
        for m in re.finditer(r'<a[^>]*href="(/book/(\d+)/?)"[^>]*>(.*?)</a>',
                             html or '', re.S):
            bid = m.group(2)
            if bid in seen:
                continue
            seen.add(bid)
            t = strip_tags(m.group(3))
            if t:
                out.append(cls._result(t, '', bid, ''))
        return out

    @classmethod
    def _result(cls, title, author, book_id, latest) -> dict:
        return {'source': cls.key, 'source_name': cls.name, 'book_id': str(book_id),
                'title': str(title or '').strip(), 'author': str(author or '').strip(),
                'url': '%s/book/%s/' % (cls.base, book_id),
                'cover': '', 'intro': '', 'latest': str(latest or '').strip(),
                'chapter_count': 0}

    @classmethod
    def parse_detail(cls, html, book_id='') -> dict:
        title = text_of(html, [
            r'<h1[^>]*class="[^"]*booktitle[^"]*"[^>]*>.*?<span[^>]*>(.*?)</span>',
            r'<h1[^>]*class="[^"]*book-title[^"]*"[^>]*>(.*?)</h1>',
            r'<h1[^>]*>(.*?)</h1>',
        ])
        author = text_of(html, [
            r'<span[^>]*class="[^"]*book-author[^"]*"[^>]*>.*?'
            r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>',
            r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>',
        ])
        author = re.sub(r'^(作者|作\s*者)[:：]\s*', '', author).strip()
        intro = text_of(html, [
            r'<p[^>]*class="[^"]*book-intro[^"]*"[^>]*>(.*?)</p>',
            r'<div[^>]*class="[^"]*book-intro[^"]*"[^>]*>(.*?)</div>',
        ])
        cover = first_match(html, [
            r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*wrap-pic[^"]*"',
            r'<img[^>]*class="[^"]*wrap-pic[^"]*"[^>]*src="([^"]+)"',
        ])
        latest = text_of(html, [
            r'<span[^>]*class="[^"]*book-last[^"]*"[^>]*>(.*?)</span>',
        ])
        return {'source': cls.key, 'source_name': cls.name,
                'book_id': str(book_id or ''), 'title': title, 'author': author,
                'intro': intro, 'cover': cover, 'tags': [],
                'latest': latest, 'chapter_count': 0}

    @classmethod
    def parse_chapters(cls, html, book_id='') -> list:
        out = []
        seen = set()
        for m in re.finditer(r'<a[^>]*href="(/read/(\d+)/?)"[^>]*>(.*?)</a>',
                             html or '', re.S):
            cid = m.group(2)
            if cid in seen:
                continue
            seen.add(cid)
            title = strip_tags(m.group(3))
            out.append({'index': len(out) + 1, 'id': cid, 'title': title,
                        'url': '%s/read/%s/' % (cls.base, cid),
                        'source': cls.key, 'book_id': str(book_id or '')})
        return out

    @classmethod
    def parse_chapter_text(cls, html) -> str:
        raw = first_match(html, [
            r'<div[^>]*id="content"[^>]*>(.*)',
            r'<div[^>]*class="[^"]*read-content[^"]*"[^>]*>(.*)',
            r'<div[^>]*class="[^"]*chapter-content[^"]*"[^>]*>(.*)',
            r'<article[^>]*>(.*)',
        ])
        if not raw:
            return ''
        # 截到正文块结束标志
        for stop in ('<div class="page', '<div class="foot', '<!--', '</article>'):
            i = raw.find(stop)
            if i > 0:
                raw = raw[:i]
        return strip_tags(raw)

    # ── 四个主方法 ──
    def search(self, keyword, page=1):
        kw = str(keyword or '').strip()
        if not kw:
            return []
        html = http_get(self.SEARCH_URL, params={'searchkey': kw, 'searchtype': 'all'})
        return self.parse_search(html)

    def detail(self, ref):
        book_id = str(ref or '').strip()
        if not book_id:
            raise SourceError('缺少书籍 ID')
        html = http_get('%s/book/%s/' % (self.base, book_id))
        d = self.parse_detail(html, book_id)
        d['book_id'] = book_id
        return d

    def chapters(self, detail):
        book_id = str((detail or {}).get('book_id') or '').strip()
        html = http_get('%s/book/%s/' % (self.base, book_id))
        return self.parse_chapters(html, book_id)

    def chapter_text(self, chapter, timeout=None):
        c = chapter or {}
        url = c.get('url') or ('%s/read/%s/' % (self.base, c.get('id', '')))
        html = http_get(url, timeout=timeout or DEFAULT_TIMEOUT)
        return self.parse_chapter_text(html)


# ─────────────────────────────────────────────────────────────
# 通用站 2: 小说阅读网 www.dxmwx.org
# ─────────────────────────────────────────────────────────────

class DxmwxSource(BookSource):
    """小说阅读网(www.dxmwx.org)。

    搜索 GET /search.html?searchkey=<kw>   (拿不到结果再试 keyword=)
    详情 GET /book/<id>/
    章节 GET /book/<id>/
    正文 GET /chapter/<id>/
    """

    key = 'dxmwx'
    name = '小说阅读网'
    base = 'https://www.dxmwx.org'
    desc = '通用书源 · www.dxmwx.org'

    SEARCH_URL = base + '/search.html'

    @classmethod
    def parse_search(cls, html) -> list:
        out = []
        seen = set()
        # 1) dl.booklist 结构
        for blk in re.split(r'(?i)<dl[^>]*class="[^"]*booklist[^"]*"[^>]*>', html or '')[1:]:
            blk = blk.split('</dl>')[0]
            m = re.search(r'<a[^>]*href="(/book/(\d+)/?)"[^>]*>(.*?)</a>', blk, re.S)
            if not m:
                continue
            bid = m.group(2)
            if bid in seen:
                continue
            seen.add(bid)
            title = strip_tags(m.group(3))
            author = text_of(blk, [r'(?:作\s*者|author)[^<]{0,6}[:：]?\s*([\u4e00-\u9fffA-Za-z·\s]{1,20})'])
            latest = text_of(blk, [r'(?:最新章节|更新至)[^<]{0,6}[:：]?\s*([^<]{1,60})'])
            out.append(cls._result(title, author, bid, latest))
        if out:
            return out
        # 2) 兜底: 扫 /book/<id>/ 链接
        for m in re.finditer(r'<a[^>]*href="(/book/(\d+)/?)"[^>]*>(.*?)</a>',
                             html or '', re.S):
            bid = m.group(2)
            if bid in seen:
                continue
            seen.add(bid)
            t = strip_tags(m.group(3))
            if t:
                out.append(cls._result(t, '', bid, ''))
        return out

    @classmethod
    def _result(cls, title, author, book_id, latest) -> dict:
        return {'source': cls.key, 'source_name': cls.name, 'book_id': str(book_id),
                'title': str(title or '').strip(), 'author': str(author or '').strip(),
                'url': '%s/book/%s/' % (cls.base, book_id),
                'cover': '', 'intro': '', 'latest': str(latest or '').strip(),
                'chapter_count': 0}

    @classmethod
    def parse_detail(cls, html, book_id='') -> dict:
        title = text_of(html, [
            r'<h1[^>]*class="[^"]*booktitle[^"]*"[^>]*>\s*<span[^>]*>(.*?)</span>',
            r'<h1[^>]*class="[^"]*booktitle[^"]*"[^>]*>(.*?)</h1>',
            r'<h1[^>]*class="[^"]*book-title[^"]*"[^>]*>(.*?)</h1>',
            r'<h1[^>]*>(.*?)</h1>',
        ])
        author = text_of(html, [
            r'<li[^>]*>\s*(?:作\s*者|author)[:：]\s*([^<]{1,30})',
            r'<span[^>]*class="[^"]*author[^"]*"[^>]*>(.*?)</span>',
        ])
        author = author.strip()
        intro = text_of(html, [
            r'<p[^>]*class="[^"]*bookintro[^"]*"[^>]*>(.*?)</p>',
            r'<div[^>]*class="[^"]*book-intro[^"]*"[^>]*>(.*?)</div>',
        ])
        cover = first_match(html, [
            r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*bookimg[^"]*"',
            r'<img[^>]*class="[^"]*bookimg[^"]*"[^>]*src="([^"]+)"',
        ])
        latest = text_of(html, [
            r'<li[^>]*>\s*(?:最新章节|更新至)[:：]\s*([^<]{1,60})',
        ])
        return {'source': cls.key, 'source_name': cls.name,
                'book_id': str(book_id or ''), 'title': title, 'author': author,
                'intro': intro, 'cover': cover, 'tags': [],
                'latest': latest.strip(), 'chapter_count': 0}

    @classmethod
    def parse_chapters(cls, html, book_id='') -> list:
        out = []
        seen = set()
        for m in re.finditer(r'<a[^>]*href="(/chapter/(\d+)/?)"[^>]*>(.*?)</a>',
                             html or '', re.S):
            cid = m.group(2)
            if cid in seen:
                continue
            seen.add(cid)
            out.append({'index': len(out) + 1, 'id': cid,
                        'title': strip_tags(m.group(3)),
                        'url': '%s/chapter/%s/' % (cls.base, cid),
                        'source': cls.key, 'book_id': str(book_id or '')})
        return out

    @classmethod
    def parse_chapter_text(cls, html) -> str:
        raw = first_match(html, [
            r'<div[^>]*id="content"[^>]*>(.*)',
            r'<div[^>]*class="[^"]*\bcontent\b[^"]*"[^>]*>(.*)',
            r'<div[^>]*class="[^"]*chapter-content[^"]*"[^>]*>(.*)',
            r'<article[^>]*>(.*)',
        ])
        if not raw:
            return ''
        for stop in ('<div class="page', '<div class="foot', '<!--', '</article>'):
            i = raw.find(stop)
            if i > 0:
                raw = raw[:i]
        return strip_tags(raw)

    def search(self, keyword, page=1):
        kw = str(keyword or '').strip()
        if not kw:
            return []
        html = http_get(self.SEARCH_URL, params={'searchkey': kw})
        out = self.parse_search(html)
        if not out:
            try:
                html2 = http_get(self.SEARCH_URL, params={'keyword': kw})
                out = self.parse_search(html2)
            except SourceError:
                pass
        return out

    def detail(self, ref):
        book_id = str(ref or '').strip()
        if not book_id:
            raise SourceError('缺少书籍 ID')
        html = http_get('%s/book/%s/' % (self.base, book_id))
        d = self.parse_detail(html, book_id)
        d['book_id'] = book_id
        return d

    def chapters(self, detail):
        book_id = str((detail or {}).get('book_id') or '').strip()
        html = http_get('%s/book/%s/' % (self.base, book_id))
        return self.parse_chapters(html, book_id)

    def chapter_text(self, chapter, timeout=None):
        c = chapter or {}
        url = c.get('url') or ('%s/chapter/%s/' % (self.base, c.get('id', '')))
        html = http_get(url, timeout=timeout or DEFAULT_TIMEOUT)
        return self.parse_chapter_text(html)


# ─────────────────────────────────────────────────────────────
# 注册表
# ─────────────────────────────────────────────────────────────

SOURCES = {}


def register_source(src: BookSource) -> BookSource:
    SOURCES[src.key] = src
    return src


for _cls in (QiMaoSource, XbiquguSource, DxmwxSource):
    register_source(_cls())


def list_sources() -> list:
    return [s.info() for s in SOURCES.values()]


def get_source(key: str):
    src = SOURCES.get(str(key or '').strip())
    if not src:
        raise SourceError('未知书源: %s' % key)
    return src


def search_many(keys, keyword, page=1, on_error=None) -> list:
    """多书源并行搜索(一个源挂了不影响别的源)。"""
    import threading
    results = []
    lock = threading.Lock()

    def _one(k):
        try:
            items = get_source(k).search(keyword, page)
        except Exception as e:  # noqa: BLE001 单源失败只记不抛
            if on_error:
                on_error(k, str(e)[:160])
            items = []
        with lock:
            results.extend(items)

    threads = [threading.Thread(target=_one, args=(k,), daemon=True)
               for k in (keys or [])]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    return results

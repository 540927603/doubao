# -*- coding: utf-8 -*-
"""豆包批量视频(路线A): 本地项目夹读取 -> 自动识别编号资产 -> 分镜清单 -> 入队现役 video 任务。

对应 Edge 扩展「海枫视频卡准备」的核心规则(读取/编号/时长/进度文件名),
提交与收片复用 EXE 现有豆包视频队列(runner + account_health + downloads)。
"""
import json
import math
import os
import re
import shutil
import threading
import time

from . import paths
from .bv_store import BvStore

MAX_IMG_BYTES = 20 * 1024 * 1024
MAX_REFS = 9
MAX_CARDS = 500
MIN_SEC, MAX_SEC = 4, 30
SKIP_DIR_RE = re.compile(r'(_底图|_弃用|_缓存|缩略图|thumbnail|^thumbs$|^preview$)', re.I)
IMG_EXTS = ('.png', '.jpg', '.jpeg', '.webp')
CARD_TOKEN = r'\d{1,3}-\d{1,4}'

STATUS_TEXT = {'ready': '待提交', 'error': '准备失败', 'queued': '排队中', 'running': '生成中',
               'done': '成功', 'failed': '失败', 'archive_failed': '已完成未归档'}

# ── 失败自动重投策略(防重复扣额度/无限烧额度) ──
# manual 模式失败后重投前要等的秒数 = RETRY_BACKOFF_BASE * 已失败次数, 上限 RETRY_BACKOFF_MAX
RETRY_BACKOFF_BASE = 30
RETRY_BACKOFF_MAX = 600
# 这些失败原因属于「原稿/资产本身的问题」, 重投也不会好转 → 重投只是白烧额度, 不再自动重投
HOPELESS_ERR_KEYS = (
    # 资产缺失: 重投还是缺同一张图
    '资产缺失', '缺少资产', '资产不存在', '找不到资产', '缺少参考图', '参考图缺失',
    # 解析失败: 原稿/参数解析不了, 重投解析还是失败
    '解析失败', '无法解析', '解析异常',
    # 时长非法: 原稿时长不合规, 重投还是非法
    '时长非法', '时长无效', '时长不合法', '请求时长',
)


class BatchError(Exception):
    """业务错误(直接显示给用户)."""


# ══════════════════════════ 通用工具 ══════════════════════════
def _read_text(path):
    with open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode('utf-8', 'replace')


def _write_if_changed(path, text):
    try:
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as f:
                if f.read() == text:
                    return False
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        return True
    except Exception:
        return False


def parse_card_no(filename):
    stem = os.path.splitext(os.path.basename(str(filename or '')))[0]
    m = re.search(r'第\s*(\d{1,3})\s*集\s*[-_ ]?\s*第\s*(\d{1,4})\s*[条镜]', stem)
    if not m:
        m = re.match(r'^\s*EP\s*(\d{1,3})\s*[-_]\s*(\d{1,4})(?:\D|$)', stem, re.I)
    if not m:
        m = re.match(r'^\s*(\d{1,3})\s*集\s*[-_ ]?\s*(\d{1,4})\s*[条镜]', stem)
    if not m:
        m = re.match(r'^\s*(\d{1,3})\s*[-_]\s*(\d{1,4})(?:\D|$)', stem)
    if not m:
        return None
    ep, shot = int(m.group(1)), int(m.group(2))
    if ep <= 0 or shot <= 0:
        return None
    return ep, shot


def fmt_card_no(ep, shot):
    return '%02d-%02d' % (int(ep), int(shot))


def parse_card_token(token):
    m = re.match(r'^\s*(\d{1,3})\s*-\s*(\d{1,4})\s*$', str(token or ''))
    if not m:
        return None
    ep, shot = int(m.group(1)), int(m.group(2))
    if ep <= 0 or shot <= 0:
        return None
    return ep, shot


# 从路径推断集号(EP01 / 第01集 / 01集 目录名), 推断不出返回 0
def _ep_from_path(p):
    parts = [x for x in re.split(r'[\\/]', str(p or '')) if x]
    for seg in reversed(parts[:-1]):
        m = (re.search(r'EP\s*(\d{1,3})', seg, re.I)
             or re.search(r'第\s*(\d{1,3})\s*集', seg)
             or re.match(r'^\s*(\d{1,3})\s*集\s*$', seg))
        if m:
            return int(m.group(1))
    return 0


def _sort_key_no(no):
    p = parse_card_token(no)
    return p if p else (999999, 999999)


# ══════════════════════════ 重试/输出根策略 ══════════════════════════
def hopeless_error(err):
    """失败原因是否属于「重投也不会好转」(重投只会重复烧额度)。"""
    s = str(err or '')
    return any(k in s for k in HOPELESS_ERR_KEYS)


def retry_backoff(attempt):
    """失败后再次重投前要等的秒数(随失败次数递增, 有上限, 不会无限等)。"""
    n = int(attempt or 0)
    if n < 1:
        n = 1
    return min(RETRY_BACKOFF_MAX, RETRY_BACKOFF_BASE * n)


def out_root_from_dir(dirpath):
    """输出根跟着最新选的提示词/资产目录走(标准结构取上一级, 否则取目录本身)。"""
    d = os.path.abspath(str(dirpath or '').strip())
    if not d:
        return ''
    if os.path.basename(d) in ('提示词', '资产图', '资产', '素材图'):
        parent = os.path.dirname(d)
        if parent:
            return parent
    return d


# ══════════════════════════ 资产编号 ══════════════════════════
_ASSET_LETTER_RE = re.compile(r'^([A-Za-z]{1,6})\s*[-_]\s*(\d+)(?:(-\d+)|([-_][vV]\d+))?(?:[-_](.*))?$')
_ASSET_TU_RE = re.compile(r'^(图\s*\d+)(?:([-_][vV]\d+))?(?:[-_](.*))?$')


def normalize_asset_ref(token):
    """把提示词里的资产编号归一成与文件识别一致的 ID; 不合法返回 ''."""
    s = str(token or '').strip().strip('"\'“”‘’()（）[]【】')
    if not s:
        return ''
    m = re.match(r'^(图\s*\d+)(?:([-_][vV]\d+))?$', s)
    if m:
        base = re.sub(r'\s+', '', m.group(1))
        ver = (m.group(2) or '').lower()
        return base + ver
    m = re.match(r'^([A-Za-z]{1,6})\s*-\s*(\d+)(?:(-\d+)|([-_][vV]\d+))?$', s)
    if not m:
        return ''
    out = '%s-%02d' % (m.group(1).upper(), int(m.group(2)))
    if m.group(3):
        out += m.group(3)
    elif m.group(4):
        out += '_v' + str(int(m.group(4)[2:]))
    return out


def parse_asset_filename(filename):
    """P-01_人物.png / P-01-10.png / P-01_v1.png / 图05-EP01-角色-xxx.png -> (id, desc)."""
    stem = os.path.splitext(os.path.basename(str(filename or '')))[0].strip()
    if not stem:
        return '', ''
    m = re.match(r'^(图\s*\d+)(?:([-_][vV]\d+))?(?:[-_](.*))?$', stem)
    if m:
        base = re.sub(r'\s+', '', m.group(1))
        ver = (m.group(2) or '').lower()
        return base + ver, (m.group(3) or '').strip()
    m = _ASSET_LETTER_RE.match(stem)
    if not m:
        return '', ''
    prefix = m.group(1).upper()
    num = int(m.group(2))
    suffix = ''
    if m.group(3):
        suffix = m.group(3)
    elif m.group(4):
        suffix = '_v' + str(int(m.group(4)[2:]))
    desc = (m.group(5) or '').strip()
    if suffix.startswith('-'):
        # P-01-10 的尾巴是完整编号一部分; 其后的 _描述 已在 group5
        pass
    return '%s-%02d%s' % (prefix, num, suffix), desc


# ══════════════════════════ 文件夹扫描 ══════════════════════════
def _is_skip_dir(name):
    return bool(SKIP_DIR_RE.search(str(name or '')))


def scan_prompts_dir(dirpath, ep=0):
    items, skipped, unparsed = [], [], []
    if not dirpath or not os.path.isdir(dirpath):
        return items, skipped, unparsed
    for base, dirs, files in os.walk(dirpath):
        dirs[:] = [d for d in dirs if not d.startswith('.') and not _is_skip_dir(d)]
        for fn in sorted(files):
            if fn.startswith('.') or not fn.lower().endswith('.txt'):
                continue
            parsed = parse_card_no(fn)
            if not parsed:
                unparsed.append(fn)
                continue
            fp = os.path.join(base, fn)
            try:
                text = _read_text(fp)
            except Exception as e:
                items.append({'file': fp, 'rel': os.path.relpath(fp, dirpath), 'ep': parsed[0],
                              'shot': parsed[1], 'card_no': fmt_card_no(*parsed), 'folder_ep': ep,
                              'text': '', 'read_error': '读取失败: %s' % e})
                continue
            items.append({'file': fp, 'rel': os.path.relpath(fp, dirpath), 'ep': parsed[0],
                          'shot': parsed[1], 'card_no': fmt_card_no(*parsed), 'folder_ep': ep, 'text': text})
    return items, skipped, unparsed


def scan_assets_dir(dirpath, ep=0):
    assets, errors, skipped = {}, {}, []
    if not dirpath or not os.path.isdir(dirpath):
        return assets, errors, skipped
    for base, dirs, files in os.walk(dirpath):
        keep = []
        for d in sorted(dirs):
            if d.startswith('.') or _is_skip_dir(d):
                skipped.append(os.path.relpath(os.path.join(base, d), dirpath))
            else:
                keep.append(d)
        dirs[:] = keep
        for fn in sorted(files):
            if fn.startswith('.') or not fn.lower().endswith(IMG_EXTS):
                continue
            aid, desc = parse_asset_filename(fn)
            if not aid:
                continue
            fp = os.path.join(base, fn)
            try:
                size = os.path.getsize(fp)
            except OSError:
                size = 0
            rec = {'path': fp, 'name': fn, 'size': size, 'desc': desc,
                   'rel': os.path.relpath(fp, dirpath), 'ep': ep}
            if size > MAX_IMG_BYTES:
                errors.setdefault(aid, []).append('图片超过20MB: %s' % fn)
            assets.setdefault(aid, []).append(rec)
    return assets, errors, skipped


def scan_project(root, prompts_dir='', assets_dir=''):
    """按项目根目录(或显式指定目录)扫描提示词与资产."""
    root = os.path.abspath(root) if root else ''
    ep_mode = False
    if not prompts_dir and not assets_dir and root and os.path.isdir(root):
        if os.path.isdir(os.path.join(root, '提示词')):
            prompts_dir = os.path.join(root, '提示词')
            for nm in ('资产图', '资产', '素材图'):
                if os.path.isdir(os.path.join(root, nm)):
                    assets_dir = os.path.join(root, nm)
                    break
            if not assets_dir:
                assets_dir = os.path.join(root, '资产图')
        else:
            subs = []
            for d in sorted(os.listdir(root)):
                dp = os.path.join(root, d)
                if os.path.isdir(dp) and (os.path.isdir(os.path.join(dp, '提示词')) or os.path.isdir(os.path.join(dp, '资产图'))):
                    subs.append(dp)
            if subs:
                ep_mode = True
                prompts_dir = [os.path.join(dp, '提示词') for dp in subs if os.path.isdir(os.path.join(dp, '提示词'))]
                assets_dir = [os.path.join(dp, '资产图') for dp in subs if os.path.isdir(os.path.join(dp, '资产图'))]
            else:
                prompts_dir = root
                assets_dir = os.path.join(root, '资产图')
                if not os.path.isdir(assets_dir) and os.path.isdir(os.path.join(root, '资产')):
                    assets_dir = os.path.join(root, '资产')
    pdirs = prompts_dir if isinstance(prompts_dir, list) else [prompts_dir]
    adirs = assets_dir if isinstance(assets_dir, list) else [assets_dir]
    prompts, assets, asset_errors, skipped = [], {}, {}, []
    unparsed_all = []
    seen_prompt = {}
    for pd in pdirs:
        if not pd or not os.path.isdir(pd):
            continue
        got, sk, unp = scan_prompts_dir(pd, _ep_from_path(pd))
        skipped.extend(sk)
        unparsed_all.extend(unp)
        for it in got:
            if it['card_no'] in seen_prompt:
                it['dup_error'] = '提示词编号重复: %s 与 %s' % (os.path.basename(seen_prompt[it['card_no']]), os.path.basename(it['file']))
            else:
                seen_prompt[it['card_no']] = it['file']
            prompts.append(it)
    for ad in adirs:
        if not ad or not os.path.isdir(ad):
            continue
        a, errs, sk = scan_assets_dir(ad, _ep_from_path(ad))
        skipped.extend(sk)
        for k, v in a.items():
            assets.setdefault(k, []).extend(v)
        for k, v in errs.items():
            asset_errors.setdefault(k, []).extend(v)
    prompts.sort(key=lambda x: (x['ep'], x['shot'], x['file']))
    episodes = sorted({it['ep'] for it in prompts})
    warnings = []
    if unparsed_all:
        warnings.append('%d 个 txt 未识别到分镜编号(示例: %s), 已忽略; 文件名需带编号, 如 01-01.txt / 17-005.txt / 第01集第01镜.txt'
                       % (len(unparsed_all), '、'.join(unparsed_all[:3])))
    if not prompts:
        warnings.append('提示词文件夹内没有识别到编号 TXT（支持 17-005.txt / 01-01.txt / 第17集-第05条.txt）')
    if not assets:
        warnings.append('资产图文件夹内没有识别到编号图片（支持 P-01_人物.png / S-20.png / D-03.png / 图05.png）')
    return {'root': root, 'prompts_dir': prompts_dir if isinstance(prompts_dir, str) else '|'.join(pdirs),
            'assets_dir': assets_dir if isinstance(assets_dir, str) else '|'.join(adirs),
            'prompts': prompts, 'assets': assets, 'asset_errors': asset_errors,
            'episodes': episodes, 'skipped_dirs': skipped, 'warnings': warnings}


# ══════════════════════════ 提示词解析 ══════════════════════════
_REF_LINE_RE = re.compile(r'图片\s*(\d+)\s*[=＝]\s*([^\s｜|；;，,。（(\n]+)')
_PLACEHOLDER_LINE_RE = re.compile(r'^\s*图片\s*(\d+)\s*(?:是|代表|对应|：|:)\s*(.+?)\s*$')
_IMAGE_MENTION_RE = re.compile(r'@?图片\s*(\d+)')


def _frac(s):
    if not s:
        return 0.0
    return float('0.' + s)


def parse_duration(text):
    """返回 (秒数, 错误消息)."""
    t = str(text or '')
    sec = None
    m = re.search(r'(?:平台)?请求时长\s*[=：:]?\s*(\d+(?:\.\d+)?)\s*秒', t)
    if m:
        sec = float(m.group(1))
    if sec is None:
        segs = []
        for mm in re.finditer(r'(?<![\d.])(\d+(?:\.\d+)?)\s*s\s*[-–—~～至]\s*(\d+(?:\.\d+)?)\s*s', t):
            segs.append((float(mm.group(1)), float(mm.group(2))))
        if not segs:
            for mm in re.finditer(r'(\d{1,2}):(\d{2})(?:\.(\d+))?\s*[-–—~～至]\s*(\d{1,2}):(\d{2})(?:\.(\d+))?', t):
                a = int(mm.group(1)) * 60 + int(mm.group(2)) + _frac(mm.group(3))
                b = int(mm.group(4)) * 60 + int(mm.group(5)) + _frac(mm.group(6))
                segs.append((a, b))
        if segs:
            segs.sort(key=lambda x: (x[0], x[1]))
            if segs[0][0] > 0.06:
                return 0, '时间轴需从 0s 开始（当前第一段起点 %.2fs）' % segs[0][0]
            prev = 0.0
            for i, (a, b) in enumerate(segs):
                if b <= a:
                    return 0, '时间轴第 %d 段结束时间不大于开始时间' % (i + 1)
                if i > 0 and abs(a - prev) > 0.06:
                    kind = '缺口' if a > prev else '重叠'
                    return 0, '时间轴有%s（第 %d 段起点 %.2fs，上一段终点 %.2fs）' % (kind, i + 1, a, prev)
                prev = b
            sec = prev
    if sec is None:
        return 0, '未找到请求时长（请写「请求时长N秒」或连续时间轴 0s-4s / 镜头1（00:00-00:02.26））'
    if sec <= 0:
        return 0, '请求时长无效'
    if sec > MAX_SEC + 1e-6:
        return 0, '请求时长 %.2f 秒超过 %d 秒上限（原稿未改动，不自动截短）' % (sec, MAX_SEC)
    if sec < MIN_SEC - 1e-6:
        return 0, '请求时长 %.2f 秒不足 %d 秒' % (sec, MIN_SEC)
    return int(math.ceil(sec - 1e-9)), ''


def _fuzzy_pick_asset(desc, assets, exclude=()):
    desc = str(desc or '').strip()
    if not desc:
        return ''
    # 1) 描述里直接出现完整编号
    hits = []
    for aid in assets:
        if aid in exclude:
            continue
        if aid in desc:
            hits.append(aid)
    if len(hits) == 1:
        return hits[0]
    # 2) 文件名描述与文本互相包含
    scored = []
    for aid, files in assets.items():
        if aid in exclude:
            continue
        score = 0
        for f in files:
            fd = str(f.get('desc') or '').strip()
            stem = os.path.splitext(f.get('name') or '')[0]
            if fd and len(fd) >= 2 and fd in desc:
                score = max(score, 100 + len(fd))
            if len(desc) >= 2 and desc in fd:
                score = max(score, 80 + len(desc))
            if len(desc) >= 2 and desc in stem:
                score = max(score, 60 + len(desc))
        if score:
            scored.append((score, aid))
    scored.sort(reverse=True)
    if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return ''


def parse_refs(text, assets, card_ep=0):
    """解析 图片N=资产编号 / 【素材指代】 -> (refs, errors, warnings)."""
    t = str(text or '')
    decl = {}
    order = []
    errors = []
    for line in t.splitlines():
        for m in _REF_LINE_RE.finditer(line):
            idx = int(m.group(1))
            raw = m.group(2).strip()
            aid = normalize_asset_ref(raw)
            if not aid:
                errors.append('图片%d 的资产编号「%s」无法识别' % (idx, raw[:20]))
                continue
            tail = line[m.end():].strip()
            desc = ''
            if tail and tail[0] in '｜|':
                desc = tail.lstrip('｜| ').split('；')[0].split(';')[0].strip()
            desc = re.sub(r'^(人物|角色|场景|道具|物体)[:：]?', lambda mm: mm.group(0), desc)[:60]
            if idx in decl and decl[idx]['asset_id'] != aid:
                errors.append('图片%d 对应了多个资产编号（%s / %s）' % (idx, decl[idx]['asset_id'], aid))
                continue
            if idx not in decl:
                decl[idx] = {'index': idx, 'asset_id': aid, 'desc': desc, 'from': 'decl'}
                order.append(idx)
            elif desc and not decl[idx]['desc']:
                decl[idx]['desc'] = desc
    if not decl:
        ph = []
        for line in t.splitlines():
            if '=' in line or '＝' in line:
                continue
            m = _PLACEHOLDER_LINE_RE.match(line)
            if m:
                idx = int(m.group(1))
                if idx >= 1 and idx not in [p[0] for p in ph]:
                    ph.append((idx, m.group(2).strip()))
        if ph:
            for idx, d in sorted(ph):
                aid = _fuzzy_pick_asset(d, assets)
                if not aid:
                    errors.append('素材指代 图片%d「%s」无法确定对应资产，请写成 图片%d=P-01 的形式' % (idx, d[:24], idx))
                    continue
                decl[idx] = {'index': idx, 'asset_id': aid, 'desc': d[:60], 'from': 'placeholder'}
                order.append(idx)
    mentioned = sorted({int(x) for x in _IMAGE_MENTION_RE.findall(t)})
    if not order and mentioned:
        errors.append('提示词提到了 图片%s，但没有「图片N=资产编号」的对应声明' % mentioned[0])
        return [], errors, []
    if not order:
        return [], errors, []
    order = sorted(order)
    for pos, idx in enumerate(order):
        if idx != pos + 1:
            errors.append('参考图编号需从 图片1 连续编号（缺少 图片%d）' % (pos + 1))
            break
    if len(order) > MAX_REFS:
        errors.append('参考图 %d 张，超过豆包视频单条 %d 张上限' % (len(order), MAX_REFS))
    refs = []
    for idx in order:
        d = decl[idx]
        aid = d['asset_id']
        files = assets.get(aid) or []
        if not files:
            errors.append('缺少资产: %s（提示词 图片%d）' % (aid, idx))
            refs.append({'index': idx, 'asset_id': aid, 'desc': d['desc'], 'name': '', 'path': '', 'ok': False})
            continue
        # 按集目录放资产时(EP01/资产图 与 EP02/资产图 各有一份 P-01):
        # 同集优先, 同集没有再回退到其它集(跨集复用), 仍多张才判重名。
        same = [x for x in files if int(x.get('ep') or 0) == int(card_ep or 0)]
        pool = same if same else files
        if len(pool) > 1:
            names = '、'.join(x['name'] for x in pool[:3])
            errors.append('资产编号重名: %s（%d 个文件：%s），请保证同一完整编号唯一' % (aid, len(pool), names))
            refs.append({'index': idx, 'asset_id': aid, 'desc': d['desc'], 'name': pool[0]['name'], 'path': '', 'ok': False})
            continue
        f = pool[0]
        desc = d['desc'] or f.get('desc') or ''
        if f.get('size', 0) > MAX_IMG_BYTES:
            errors.append('图片超过20MB: %s' % f['name'])
        refs.append({'index': idx, 'asset_id': aid, 'desc': desc[:60], 'name': f['name'],
                     'path': f['path'], 'ok': f.get('size', 0) <= MAX_IMG_BYTES})
    return refs, errors, []


def build_feed_prompt(raw_text, refs, ratio):
    parts = [str(raw_text or '').strip()]
    ok_refs = [r for r in refs if r.get('asset_id')]
    if ok_refs:
        legend = []
        for r in ok_refs:
            s = '图片%d=%s' % (r['index'], r['asset_id'])
            if r.get('desc'):
                s += '｜' + r['desc']
            legend.append(s)
        parts.append('【参考图顺序】' + '；'.join(legend))
    parts.append('【画面比例】' + (ratio or '16:9'))
    return '\n\n'.join(p for p in parts if p)


def parse_prompt_item(item, assets):
    raw = item.get('text') or ''
    errors = []
    if item.get('read_error'):
        errors.append(item['read_error'])
    if item.get('dup_error'):
        errors.append(item['dup_error'])
    refs, rerr, rwarn = (parse_refs(raw, assets, int(item.get('folder_ep') or 0))
                        if raw else ([], ['提示词为空'], []))
    errors.extend(rerr)
    sec, derr = parse_duration(raw) if raw else (0, '')
    if raw and derr:
        errors.append(derr)
    if re.search(r'^\s*模型\s*[=：:]\s*(?!Seedance\s*2\.5)\S+', raw, re.M):
        errors.append('提示词声明了非 Seedance 2.5 模型，本批量页面只支持默认模型')
    ratio = '16:9'
    return {'card_no': item['card_no'], 'episode': int(item['ep']), 'shot_no': int(item['shot']),
            'source_file': item['file'], 'raw_text': raw, 'refs': refs, 'duration': sec,
            'feed_prompt': build_feed_prompt(raw, refs, ratio),
            'status': 'error' if errors else 'ready', 'error': '；'.join(errors), 'ratio': ratio}


# ══════════════════════════ 选取 ══════════════════════════
def _split_tokens(text):
    return [x.strip() for x in re.split(r'[,，;；\n\r]+', str(text or '')) if x.strip()]


def select_card_nos(all_nos, present_set, mode, range_text, rework_text, start_no, count, episode):
    """返回 (编号列表, 提示消息)."""
    present = set(present_set)
    ep_filter = int(episode) if str(episode or '').strip().isdigit() else 0
    pool = [n for n in sorted(all_nos, key=_sort_key_no)
            if (not ep_filter or parse_card_token(n)[0] == ep_filter)]
    chosen = []
    notes = []
    if mode == 'count':
        c = int(count or 0)
        if c < 1 or c > MAX_CARDS:
            raise BatchError('片段数量需为 1 至 %d 的整数' % MAX_CARDS)
        st = parse_card_token(str(start_no or '').strip())
        if not st:
            raise BatchError('请填写起始编号，例如 01-01')
        start = fmt_card_no(*st)
        if start not in pool:
            raise BatchError('起始编号 %s 不存在于当前范围/集数内' % start)
        cand = [n for n in pool if _sort_key_no(n) >= _sort_key_no(start)]
        if len(cand) > c:
            cand = cand[:c]
        else:
            notes.append('起始 %s 后仅剩 %d 条，按实际数量选取' % (start, len(cand)))
        chosen.extend(cand)
    else:
        rt = str(range_text or '').strip()
        if rt:
            for part in _split_tokens(rt):
                segs = [x.strip() for x in re.split(r'\s*(?:至|到|~|～|—>|->|—)\s*', part) if x.strip()]
                if len(segs) == 1:
                    p = parse_card_token(segs[0])
                    if not p:
                        raise BatchError('范围填写无法识别: %s（示例: 01-01 至 01-10 或 01-01,01-03）' % part)
                    no = fmt_card_no(*p)
                    if no not in pool:
                        raise BatchError('范围内编号不存在: %s' % no)
                    if no not in chosen:
                        chosen.append(no)
                elif len(segs) == 2:
                    a = parse_card_token(segs[0])
                    b = parse_card_token(segs[1])
                    if not a or not b:
                        raise BatchError('范围起止编号无法识别: %s' % part)
                    if _sort_key_no(fmt_card_no(*a)) > _sort_key_no(fmt_card_no(*b)):
                        raise BatchError('范围起止颠倒: %s' % part)
                    sa, sb = fmt_card_no(*a), fmt_card_no(*b)
                    if sa not in pool or sb not in pool:
                        missing = sa if sa not in pool else sb
                        raise BatchError('范围起止编号不存在于当前范围/集数内: %s' % missing)
                    seg = [n for n in pool if _sort_key_no(sa) <= _sort_key_no(n) <= _sort_key_no(sb)]
                    for n in seg:
                        if n not in chosen:
                            chosen.append(n)
                else:
                    raise BatchError('范围填写无法识别: %s' % part)
        rw = str(rework_text or '').strip()
        if rw:
            for tok in re.split(r'[,，;；\s]+', rw):
                if not tok:
                    continue
                p = parse_card_token(tok)
                if not p:
                    raise BatchError('补出编号无法识别: %s（示例: 01-05,02-03）' % tok)
                no = fmt_card_no(*p)
                if no not in present:
                    raise BatchError('补出编号不存在于项目提示词内: %s' % no)
                if no not in chosen:
                    chosen.append(no)
        if not chosen:
            if not rt and not rw:
                # 范围/补出都留空 = 当前集数全选(UI 上这两项标的是"可选", 留空不该报错)
                chosen.extend(pool)
                notes.append('未填范围/补出编号：按当前集数全选 %d 条' % len(pool))
            else:
                raise BatchError('请填写准备范围/补出编号，或切换为「起始编号+片段数量」')
    if len(chosen) > MAX_CARDS:
        raise BatchError('一次最多准备 %d 张，当前 %d 张，请缩小范围' % (MAX_CARDS, len(chosen)))
    return chosen, '；'.join(notes)


# ══════════════════════════ 批量引擎 ══════════════════════════
class BatchEngine:
    def __init__(self, db_file, queue, log_fn=None, push_fn=None):
        self._log = log_fn or (lambda *a: None)
        self._push = push_fn or (lambda *a: None)
        self._queue = queue
        self._store = BvStore(db_file)
        self._lock = threading.RLock()
        self._thread = None
        self._root = ''
        self._out_root = ''
        self._prompts_dir = ''
        self._assets_dir = ''
        self._scan = None
        self._parsed = {}      # card_no -> parsed card
        self._project_id = 0
        self._batch_id = 0

    # ── 配置缓存(上次项目) ──
    def _cfg_path(self):
        return os.path.join(paths.data_dir(), 'bv_config.json')

    def _save_cfg(self):
        try:
            with open(self._cfg_path(), 'w', encoding='utf-8') as f:
                json.dump({'root': self._root, 'prompts_dir': self._prompts_dir,
                           'assets_dir': self._assets_dir, 'project_id': self._project_id}, f, ensure_ascii=False)
        except Exception:
            pass

    def _load_cfg(self):
        try:
            with open(self._cfg_path(), 'r', encoding='utf-8') as f:
                return json.load(f) or {}
        except Exception:
            return {}

    def _ensure_loaded(self):
        if self._scan is not None:
            return
        cfg = self._load_cfg()
        if cfg.get('root') and os.path.isdir(cfg.get('root')):
            try:
                self.open_project(cfg['root'], save=False)
            except Exception as e:  # noqa: BLE001
                self._log('恢复上次批量项目失败(忽略): %s' % e)

    # ── 项目/来源 ──
    def open_project(self, root, save=True):
        root = os.path.abspath(str(root or '').strip())
        if not root or not os.path.isdir(root):
            raise BatchError('项目文件夹不存在: %s' % root)
        return self._apply_scan(root, '', '', save=save, out_root=root)

    def set_prompts_dir(self, dirpath):
        dirpath = os.path.abspath(str(dirpath or '').strip())
        if not dirpath or not os.path.isdir(dirpath):
            raise BatchError('提示词文件夹不存在: %s' % dirpath)
        return self._apply_scan(self._root, dirpath, self._assets_dir, save=True,
                                out_root=out_root_from_dir(dirpath))

    def set_assets_dir(self, dirpath):
        dirpath = os.path.abspath(str(dirpath or '').strip())
        if not dirpath or not os.path.isdir(dirpath):
            raise BatchError('资产图文件夹不存在: %s' % dirpath)
        return self._apply_scan(self._root, self._prompts_dir, dirpath, save=True,
                                out_root=out_root_from_dir(dirpath))

    def _apply_scan(self, root, prompts_dir, assets_dir, save=True, out_root=None):
        with self._lock:
            scan = scan_project(root, prompts_dir, assets_dir)
            prompts = scan['prompts']
            assets = scan['assets']
            parsed = {}
            for it in prompts:
                card = parse_prompt_item(it, assets)
                card['ratio'] = '16:9'
                parsed[card['card_no']] = card
            # 同一卡号重复文件: 两个都标错
            seen = {}
            for it in prompts:
                seen.setdefault(it['card_no'], []).append(it)
            for no, its in seen.items():
                if len(its) > 1 and no in parsed:
                    parsed[no]['status'] = 'error'
                    parsed[no]['error'] = ('；'.join(x for x in [parsed[no]['error'], '提示词编号重复: %d 个文件' % len(its)] if x))
            self._scan = scan
            self._parsed = parsed
            self._root = root or ''
            self._prompts_dir = scan['prompts_dir']
            self._assets_dir = scan['assets_dir']
            # B18: 换了提示词/资产目录时, 输出根跟着最新选的目录走(否则成片串到上一个项目)
            self._out_root = (out_root if out_root is not None
                              else (self._root or (self._prompts_dir.split('|')[0] if self._prompts_dir else '')))
            key_root = self._root or ('local://' + (self._prompts_dir or self._assets_dir))
            title = os.path.basename(self._root.rstrip('/\\')) if self._root else os.path.basename(self._prompts_dir)
            pid = self._store.get_or_create_project(key_root, title, self._prompts_dir, self._assets_dir)
            self._project_id = pid
            prev_batch = self._store.latest_batch(pid)
            self._batch_id = int(prev_batch.get('id') or 0)
            if save:
                self._save_cfg()
            return self._summary(scan, parsed)

    def _summary(self, scan, parsed):
        assets = scan.get('assets') or {}
        asset_errors = scan.get('asset_errors') or {}
        eps = []
        for ep in scan.get('episodes') or []:
            eps.append({'ep': ep, 'label': '第%02d集' % ep,
                        'count': sum(1 for c in parsed.values() if c['episode'] == ep)})
        return {'root': self._root, 'prompts_dir': self._prompts_dir, 'assets_dir': self._assets_dir,
                'prompt_count': len(parsed), 'asset_count': len(assets),
                'episodes': eps, 'skipped_dirs': (scan.get('skipped_dirs') or [])[:30],
                'warnings': scan.get('warnings') or [],
                'asset_problems': sum(len(v) for v in asset_errors.values()),
                'error_count': sum(1 for c in parsed.values() if c['status'] == 'error')}

    # ── 构建清单 ──
    def build_plan(self, payload=None):
        payload = payload or {}
        with self._lock:
            self._ensure_loaded()
            if self._scan is None:
                raise BatchError('请先选择项目文件夹（或分别选择提示词/资产文件夹）')
            mode = 'count' if str(payload.get('mode') or '') == 'count' else 'range'
            episode = str(payload.get('episode') or '').strip()
            all_nos = sorted(self._parsed.keys(), key=_sort_key_no)
            chosen, note = select_card_nos(
                all_nos, set(all_nos), mode, payload.get('range') or '', payload.get('rework') or '',
                payload.get('start_no') or '', payload.get('count') or 20, episode)
            ratio = '9:16' if str(payload.get('ratio') or '') == '9:16' else '16:9'
            retry_mode = str(payload.get('retry_mode') or 'manual')
            if retry_mode not in ('manual', 'until_quota', 'until_success', 'limited'):
                retry_mode = 'manual'
            try:
                max_rounds = int(payload.get('max_rounds') or 3)
            except Exception:
                max_rounds = 3
            max_rounds = max(1, min(100, max_rounds))
            cards = []
            # B1: 同项目「已成功台账」里的卡绝不能回到 ready ——
            # 否则改范围重跑会把已成功的卡重投一遍(重复生成 + 重复扣额度)
            done_ledger = {c['card_no']: c for c in self._store.project_done_cards(self._project_id)}
            for no in chosen:
                base = dict(self._parsed[no])
                base['ratio'] = ratio
                base['feed_prompt'] = build_feed_prompt(base.get('raw_text') or '', base.get('refs') or [], ratio)
                done = done_ledger.get(no)
                if done:
                    base['status'] = 'done'
                    base['error'] = ''
                    base['video_path'] = done.get('video_path') or ''
                    base['attempt'] = int(done.get('attempt') or 0)
                cards.append(base)
            sel = {'mode': mode, 'episode': episode, 'range': payload.get('range') or '',
                   'rework': payload.get('rework') or '', 'start_no': payload.get('start_no') or '',
                   'count': payload.get('count') or '', 'note': note}
            bid = self._store.create_batch(self._project_id, ratio, sel, retry_mode, max_rounds)
            self._store.replace_cards(self._project_id, bid, cards)
            self._batch_id = bid
            self._save_cfg()
            self._sync_progress_files()
            self._log('批量视频清单已生成: 批#%d %d 张(ratio=%s)' % (bid, len(cards), ratio))
            out = self.status()
            out['notice'] = note
            return out

    # ── 入队 ──
    def _enqueue_card(self, card, batch):
        ratio = batch.get('ratio') or '16:9'
        feed = build_feed_prompt(card.get('raw_text') or '', card.get('refs') or [], ratio)
        ep = int(card.get('episode') or 1)
        root_out = self._out_root or self._root
        if not root_out:
            raise BatchError('缺少项目输出目录')
        dest_dir = os.path.join(root_out, '视频', '第%02d集' % ep)
        try:
            os.makedirs(dest_dir, exist_ok=True)
        except Exception as e:
            raise BatchError('无法创建视频输出目录: %s' % e)
        refs = [r.get('path') for r in (card.get('refs') or []) if r.get('path') and r.get('ok')]
        params = {
            'ratio': ratio, 'resolution': '720p', 'portrait_stylize': 'auto',
            '_raw_prompt': card.get('raw_text') or '', 'ref_images': refs,
            'bv_role': 'card', 'bv_card_id': int(card['id']), 'bv_project_id': int(card['project_id']),
            'bv_batch_id': int(card['batch_id']), 'dest_dir': dest_dir,
        }
        tid = int(self._queue.add_task('video', feed, '', params))
        self._store.update_card(int(card['id']), status='queued', task_id=tid,
                                attempt=int(card.get('attempt') or 0) + 1, error='', feed_prompt=feed)
        self._log('批量视频: 卡 %s → 任务 #%d（第%d次，参考图%d张）'
                  % (card.get('card_no'), tid, int(card.get('attempt') or 0) + 1, len(refs)))
        return tid

    def start(self, payload=None):
        payload = payload or {}
        with self._lock:
            self._ensure_loaded()
            if not self._batch_id:
                raise BatchError('请先选择项目并点击「开始准备」生成分镜清单')
            batch = self._store.get_batch(self._batch_id)
            if not batch:
                raise BatchError('批次不存在，请重新点击「开始准备」')
            cards = self._store.list_cards(self._batch_id)
            # B13: 启动不清 stop_requested —— 用户点过「停止」后自动重试不该复活;
            #      真要重新开跑请显式传 restart=1(重新「开始准备」生成新批次也是新开跑)
            restart = bool(payload.get('restart') or payload.get('clear_stop'))
            stop_fields = {'stop_requested': 0, 'stop_reason': ''} if restart else {}
            card_id = int(payload.get('card_id') or 0)
            if card_id:
                card = next((c for c in cards if int(c['id']) == card_id), None)
                if not card:
                    raise BatchError('分镜卡不存在')
                if card['status'] == 'error':
                    raise BatchError('该卡准备失败，请先修正原稿/资产后点「重试准备失败卡」')
                if card['status'] == 'done':
                    raise BatchError('该卡已成功生成，无需重复提交')
                if card['status'] in ('queued', 'running'):
                    raise BatchError('该卡正在%s中' % STATUS_TEXT.get(card['status'], '处理'))
                self._enqueue_card(card, batch)
                if batch.get('status') != 'running':
                    self._store.update_batch(self._batch_id, status='single', **stop_fields)
                self._push('bv_event', {'event': 'single_started', 'card_id': card_id})
            else:
                todo = [c for c in cards if c['status'] in ('ready', 'failed')]
                if not todo:
                    err_n = sum(1 for c in cards if c['status'] == 'error')
                    arch_n = sum(1 for c in cards if c['status'] == 'archive_failed')
                    if err_n and err_n + sum(1 for c in cards if c['status'] == 'done') == len(cards):
                        raise BatchError('没有可提交的卡：%d 张准备失败，请先修正后重试' % err_n)
                    if arch_n:
                        raise BatchError('没有可提交的卡（%d 张已生成但归档失败，重跑会重复扣额度，'
                                         '请先手动归档成片）' % arch_n)
                    raise BatchError('没有可提交的卡（已成功的不会重复提交）')
                n = 0
                for c in todo:
                    if c['status'] == 'ready':
                        self._enqueue_card(c, batch)
                        n += 1
                self._store.update_batch(self._batch_id, status='running', **stop_fields)
                self._push('bv_event', {'event': 'batch_started', 'count': n})
            self._ensure_thread()
            out = self.status()
            if not restart and int(out['batch'].get('stop_requested') or 0):
                out['notice'] = ('本批仍是「已停止自动重试」状态，自动重试未恢复；'
                                 '要重新开跑请重新点「开始准备」生成新批次')
            return out

    def stop(self):
        with self._lock:
            if not self._batch_id:
                raise BatchError('当前没有批次')
            batch = self._store.get_batch(self._batch_id)
            if not batch:
                raise BatchError('批次不存在')
            cards = self._store.list_cards(self._batch_id)
            active = any(c['status'] in ('queued', 'running') for c in cards)
            self._store.update_batch(self._batch_id, stop_requested=1,
                                     status='stopping' if active else 'stopped',
                                     stop_reason='用户手动停止自动重试')
            self._log('批量视频: 用户停止自动重试(仍有 %d 张在生成中会继续收片)'
                      % sum(1 for c in cards if c['status'] in ('queued', 'running')))
            if active:
                self._ensure_thread()
            return self.status()

    def retry_prepare(self):
        with self._lock:
            self._ensure_loaded()
            if self._batch_id and self._scan is not None:
                cards = self._store.list_cards(self._batch_id)
                assets = (self._scan or {}).get('assets') or {}
                fixed = 0
                for c in cards:
                    if c['status'] != 'error':
                        continue
                    raw = c.get('raw_text') or ''
                    item = {'card_no': c['card_no'], 'ep': c['episode'], 'shot': c['shot_no'],
                            'file': c.get('source_file') or '', 'text': raw}
                    fresh = parse_prompt_item(item, assets)
                    feed = build_feed_prompt(raw, fresh['refs'], c.get('ratio') or '16:9')
                    self._store.update_card(int(c['id']), refs=fresh['refs'], duration=fresh['duration'],
                                            feed_prompt=feed, status=fresh['status'], error=fresh['error'])
                    if fresh['status'] == 'ready':
                        fixed += 1
                out = self.status()
                out['notice'] = '已重新解析错误卡，修复 %d 张' % fixed
                return out
            raise BatchError('当前没有可重试的批次')

    # ── 监控/收片 ──
    def _ensure_thread(self):
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name='t15-bv-monitor', daemon=True)
        self._thread.start()

    def _loop(self):
        while True:
            time.sleep(1.5)
            with self._lock:
                try:
                    if self._sync_once():
                        self._thread = None
                        return
                except Exception as e:  # noqa: BLE001
                    self._log('批量视频监控异常(继续): %s' % e)

    def _can_retry(self, card, batch, any_done):
        if int(batch.get('stop_requested') or 0):
            return False
        if batch.get('status') not in ('running', 'single'):
            return False
        if card.get('status') != 'failed' or int(card.get('attempt') or 0) <= 0:
            return False
        err = str(card.get('error') or '')
        if '登录' in err:
            return False
        # B14: 原稿/资产本身的问题(资产缺失/解析失败/时长非法)重投也不会好转 →
        #       不再自动重投(否则每秒重投一次, 一直烧额度直到手动停止)
        if hopeless_error(err):
            return False
        mode = batch.get('retry_mode') or 'manual'
        if mode == 'limited':
            return int(card.get('attempt') or 0) < int(batch.get('max_rounds') or 3)
        if mode == 'until_success':
            return not any_done
        if mode == 'until_quota' and ('额度已用完' in err or '额度不足' in err):
            return False
        return True

    def _retry_delay(self, card, batch):
        """失败后再次重投前要等的秒数(manual 模式退避递增且有上限)。"""
        if (batch.get('retry_mode') or 'manual') == 'manual':
            return retry_backoff(card.get('attempt'))
        return 1

    def _settle_done(self, card, row):
        try:
            res = json.loads(row.get('result') or '{}') or {}
        except Exception:
            res = {}
        files = res.get('files') or []
        src = next((f for f in files if f and os.path.isfile(f)), '')
        if not src:
            return '', '任务完成但未找到成片文件'
        ep = int(card.get('episode') or 1)
        shot = int(card.get('shot_no') or 0)
        base = '%02d-%02d' % (ep, shot)
        out_root = self._out_root or self._root
        out_dir = os.path.join(out_root, '视频', '第%02d集' % ep)
        try:
            os.makedirs(out_dir, exist_ok=True)
            maxv = 0
            for fn in os.listdir(out_dir):
                m = re.match(r'^%s_V(\d+)\.mp4$' % re.escape(base), fn, re.I)
                if m:
                    maxv = max(maxv, int(m.group(1)))
            dest = os.path.join(out_dir, '%s_V%d.mp4' % (base, maxv + 1))
            shutil.move(src, dest)
            # 任务记录里的路径改成归档后的新路径(否则任务列表点开是死链)
            try:
                self._store.update_task_files(int(card.get('task_id') or 0), src, dest)
            except Exception as e:  # noqa: BLE001 改路径失败不影响归档结果
                self._log('批量视频: 更新任务文件路径失败(忽略): %s' % e)
            return dest, ''
        except Exception as e:  # noqa: BLE001
            return '', '成片归档失败: %s' % e

    def _progress_paths(self):
        root = self._out_root or self._root
        if not root or not os.path.isdir(root):
            return None
        return {
            'root': root,
            'progress_json': os.path.join(root, '视频生成进度.json'),
            'progress_dir': os.path.join(root, '.海枫视频进度'),
            'round_json': os.path.join(root, '本轮视频进度.json'),
            'pending_all': os.path.join(root, '未成功视频编号.txt'),
            'pending_round': os.path.join(root, '本轮未成功视频编号.txt'),
            'rework': os.path.join(root, '重出视频编号.txt'),
            'merge': os.path.join(root, '待重出合并编号.txt'),
        }

    def _read_list_file(self, path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return [x.strip() for x in re.split(r'[,，\s]+', f.read()) if x.strip()]
        except Exception:
            return []

    def _sync_progress_files(self):
        P = self._progress_paths()
        if not P:
            return
        try:
            os.makedirs(P['progress_dir'], exist_ok=True)
        except Exception:
            pass
        cards = self._store.list_cards(self._batch_id) if self._batch_id else []
        all_done = {}
        for c in self._store.project_done_cards(self._project_id):
            all_done[c['card_no']] = c.get('video_path') or ''
        existing = {}
        try:
            with open(P['progress_json'], 'r', encoding='utf-8') as f:
                existing = json.load(f) or {}
            if not isinstance(existing.get('success'), dict):
                existing = {}
        except Exception:
            existing = {}
        success = dict(existing.get('success') or {})
        now = int(time.time())
        for no, vp in all_done.items():
            success[no] = {'video': vp, 'updated': now}
        progress = {'schema': 'haifeng-bv-1', 'engine': 'exe-batch', 'updated': now, 'success': success}
        _write_if_changed(P['progress_json'], json.dumps(progress, ensure_ascii=False, indent=1))
        _write_if_changed(os.path.join(P['progress_dir'], 'latest.json'),
                          json.dumps({'batch_id': self._batch_id, 'updated': now, 'cards': cards},
                                     ensure_ascii=False, indent=1))
        all_nos = sorted(self._parsed.keys(), key=_sort_key_no)
        pending_all = [n for n in all_nos if n not in success]
        # B15: 「本轮未成功编号」只统计真正投过但没成的卡(queued/running/failed/archive_failed);
        #       ready(还没跑)不算 —— 否则用户照单补稿白补
        round_failed = [c['card_no'] for c in cards
                        if c.get('status') in ('queued', 'running', 'failed', 'archive_failed')]
        rework = [x for x in self._read_list_file(P['rework']) if x in set(all_nos) and x not in success]
        merge = sorted(set(pending_all) | set(rework), key=_sort_key_no)
        _write_if_changed(P['pending_all'], ','.join(pending_all))
        _write_if_changed(P['pending_round'], ','.join(round_failed))
        _write_if_changed(P['rework'], ','.join(sorted(set(rework), key=_sort_key_no)))
        _write_if_changed(P['merge'], ','.join(merge))
        _write_if_changed(P['round_json'], json.dumps(
            {'schema': 'haifeng-bv-1', 'updated': now, 'batch_id': self._batch_id,
             'cards': [{'card_no': c['card_no'], 'status': c.get('status'), 'task_id': c.get('task_id'),
                        'error': c.get('error') or ''} for c in cards]}, ensure_ascii=False, indent=1))

    def _sync_once(self):
        if not self._batch_id:
            return True
        batch = self._store.get_batch(self._batch_id)
        if not batch:
            return True
        cards = self._store.list_cards(self._batch_id)
        rows = self._store.get_tasks([c.get('task_id') for c in cards])
        changed = False
        now = int(time.time())
        any_done = any(c.get('status') == 'done' for c in cards)
        for c in cards:
            st = c.get('status')
            if st in ('queued', 'running'):
                row = rows.get(int(c.get('task_id') or 0)) or {}
                ts = row.get('status') or ''
                if ts == 'running' and st != 'running':
                    self._store.update_card(int(c['id']), status='running')
                    c['status'] = 'running'
                    changed = True
                elif ts == 'pending' and st == 'running':
                    self._store.update_card(int(c['id']), status='queued')
                    c['status'] = 'queued'
                    changed = True
                elif ts == 'done':
                    dest, err = self._settle_done(c, row)
                    if dest:
                        self._store.update_card(int(c['id']), status='done', video_path=dest, error='')
                        c['status'] = 'done'
                        c['video_path'] = dest
                        any_done = True
                        self._push('bv_event', {'event': 'card_done', 'card_id': c['id'], 'card_no': c['card_no'],
                                                'video_path': dest})
                        self._log('批量视频: 卡 %s 成功 → %s' % (c['card_no'], dest))
                    else:
                        # B19: 上游任务已成功(=已扣额度), 只是归档没找到成片文件 ——
                        #       绝不能改判成可重投的 failed(否则 manual 会为同一张视频再扣一次额度)
                        self._store.update_card(int(c['id']), status='archive_failed', error=err)
                        c['status'] = 'archive_failed'
                        c['error'] = err
                        self._log('批量视频: 卡 %s 任务已完成但归档失败(不自动重投, 避免重复扣额度): %s'
                                  % (c.get('card_no'), err))
                    changed = True
                elif ts in ('failed', 'canceled'):
                    err = (row.get('error') or '') or ('任务已取消' if ts == 'canceled' else '任务失败')
                    self._store.update_card(int(c['id']), status='failed', error=str(err)[:400])
                    c['status'] = 'failed'
                    c['error'] = str(err)[:400]
                    changed = True
                    self._log('批量视频: 卡 %s 失败: %s' % (c['card_no'], str(err)[:120]))
            elif st == 'archive_failed':
                # 上游已扣过额度: 只在本地再试一次归档, 绝不重新提交任务(避免重复扣额度)
                row = rows.get(int(c.get('task_id') or 0)) or {}
                dest, _err = self._settle_done(c, row)
                if dest:
                    self._store.update_card(int(c['id']), status='done', video_path=dest, error='')
                    c['status'] = 'done'
                    c['video_path'] = dest
                    any_done = True
                    self._push('bv_event', {'event': 'card_done', 'card_id': c['id'], 'card_no': c['card_no'],
                                            'video_path': dest})
                    changed = True
            elif st == 'failed' and not int(batch.get('stop_requested') or 0):
                err = str(c.get('error') or '')
                if '登录' in err and batch.get('status') in ('running', 'single'):
                    active = any(x.get('status') in ('queued', 'running') for x in cards)
                    self._store.update_batch(self._batch_id, stop_requested=1,
                                             status='stopping' if active else 'stopped',
                                             stop_reason='账号登录失效，已停止自动重试')
                    batch = self._store.get_batch(self._batch_id)
                    changed = True
                    continue
                if (batch.get('retry_mode') == 'until_quota' and ('额度已用完' in err or '额度不足' in err)
                        and batch.get('status') in ('running', 'single')):
                    active = any(x.get('status') in ('queued', 'running') for x in cards)
                    self._store.update_batch(self._batch_id, stop_requested=1,
                                             status='stopping' if active else 'stopped',
                                             stop_reason='额度不足，已停止自动重试')
                    batch = self._store.get_batch(self._batch_id)
                    changed = True
                    continue
                if self._can_retry(c, batch, any_done):
                    # B14: manual 模式按失败次数退避(30s 起, 递增, 有上限), 不再每秒重投
                    if now - int(c.get('updated_at') or 0) >= self._retry_delay(c, batch):
                        try:
                            self._enqueue_card(c, batch)
                            c['status'] = 'queued'
                            changed = True
                        except Exception as e:  # noqa: BLE001
                            self._log('批量视频: 卡 %s 重试入队失败: %s' % (c.get('card_no'), e))
        active = any(c.get('status') in ('queued', 'running') for c in cards)
        any_done = any(c.get('status') == 'done' for c in cards)
        retryable = any(c.get('status') == 'failed' and self._can_retry(c, batch, any_done) for c in cards)
        status_now = batch.get('status')
        if status_now in ('running', 'single') and not int(batch.get('stop_requested') or 0):
            if not active and not retryable:
                self._store.update_batch(self._batch_id, status='done')
                status_now = 'done'
                changed = True
        elif status_now == 'stopping' or int(batch.get('stop_requested') or 0):
            if not active:
                if status_now != 'stopped':
                    self._store.update_batch(self._batch_id, status='stopped')
                    status_now = 'stopped'
                    changed = True
        if changed:
            self._sync_progress_files()
        return status_now not in ('running', 'single', 'stopping') and not active

    def on_task_finish(self, task, status):
        """桥层任务终态回调(按 params.bv_batch_id 定位批次)."""
        try:
            params = task.get('params') or '{}'
            if isinstance(params, str):
                params = json.loads(params or '{}')
        except Exception:
            params = {}
        if str(params.get('bv_role') or '') != 'card':
            return
        with self._lock:
            try:
                bid = int(params.get('bv_batch_id') or 0)
                if bid and self._batch_id != bid and self._store.get_batch(bid):
                    self._batch_id = bid
                if self._batch_id == bid:
                    self._sync_once()
            except Exception as e:  # noqa: BLE001
                self._log('批量视频终态处理异常(忽略): %s' % e)
            self._push('bv_event', {'event': 'task_finished', 'task_id': task.get('id'), 'status': status,
                                    'batch_id': params.get('bv_batch_id') or 0})

    def mark_rework(self, numbers):
        with self._lock:
            self._ensure_loaded()
            if self._scan is None:
                raise BatchError('请先选择项目文件夹')
            all_set = set(self._parsed.keys())
            toks = re.split(r'[,，;；\s]+', str(numbers or ''))
            good, bad = [], []
            for tok in toks:
                if not tok:
                    continue
                p = parse_card_token(tok)
                no = fmt_card_no(*p) if p else ''
                if no and no in all_set:
                    good.append(no)
                else:
                    bad.append(tok)
            if bad:
                raise BatchError('不合格编号不存在于项目提示词内: %s' % '、'.join(bad[:5]))
            P = self._progress_paths()
            if not P:
                raise BatchError('项目目录不可用')
            cur = self._read_list_file(P['rework'])
            merged = sorted(set(cur) | set(good), key=_sort_key_no)
            _write_if_changed(P['rework'], ','.join(merged))
            self._sync_progress_files()
            out = self.status()
            out['notice'] = '已标记重出: %s' % ','.join(sorted(set(good), key=_sort_key_no))
            return out

    # ── 状态汇总 ──
    def status(self):
        with self._lock:
            self._ensure_loaded()
            batch = self._store.get_batch(self._batch_id) if self._batch_id else {}
            cards = self._store.list_cards(self._batch_id) if self._batch_id else []
            rows = self._store.get_tasks([c.get('task_id') for c in cards])
            out_cards = []
            summ = {'total': len(cards), 'ready': 0, 'error': 0, 'queued': 0, 'running': 0, 'done': 0,
                    'failed': 0, 'archive_failed': 0}
            for c in cards:
                st = c.get('status') or 'ready'
                summ[st] = summ.get(st, 0) + 1
                row = rows.get(int(c.get('task_id') or 0)) or {}
                out_cards.append({
                    'id': c['id'], 'card_no': c['card_no'], 'episode': c['episode'], 'shot_no': c['shot_no'],
                    'preview': (c.get('raw_text') or '')[:220],
                    'duration': c.get('duration') or 0, 'ratio': c.get('ratio') or '16:9',
                    'status': st, 'status_text': STATUS_TEXT.get(st, st), 'error': c.get('error') or '',
                    'task_id': c.get('task_id') or 0, 'attempt': c.get('attempt') or 0,
                    'video_path': c.get('video_path') or '',
                    'progress': (row.get('progress') or '') if st in ('queued', 'running') else '',
                    'refs': [{'index': r.get('index'), 'asset_id': r.get('asset_id'), 'desc': r.get('desc') or '',
                              'name': r.get('name') or '', 'ok': bool(r.get('ok'))} for r in (c.get('refs') or [])],
                })
            P = self._progress_paths() or {}
            pending_all = ','.join(self._read_list_file(P.get('pending_all', ''))) if P else ''
            pending_round = ','.join(self._read_list_file(P.get('pending_round', ''))) if P else ''
            rework = ','.join(self._read_list_file(P.get('rework', ''))) if P else ''
            merge = ','.join(self._read_list_file(P.get('merge', ''))) if P else ''
            # 有活动任务/运行中时确保监控线程在跑(重启恢复场景)
            if self._batch_id and (any(c['status'] in ('queued', 'running') for c in cards)
                                   or (batch.get('status') in ('running', 'single', 'stopping')
                                       and not int(batch.get('stop_requested') or 0) and any(c['status'] == 'failed' for c in cards))):
                self._ensure_thread()
            summary = self._summary(self._scan, self._parsed) if self._scan is not None else {
                'root': '', 'prompts_dir': '', 'assets_dir': '', 'prompt_count': 0, 'asset_count': 0,
                'episodes': [], 'skipped_dirs': [], 'warnings': [], 'asset_problems': 0, 'error_count': 0}
            return {
                'summary': summary,
                'batch': {'id': self._batch_id, 'status': batch.get('status') or 'none',
                          'stop_requested': int(batch.get('stop_requested') or 0),
                          'stop_reason': batch.get('stop_reason') or '',
                          'retry_mode': batch.get('retry_mode') or 'manual',
                          'max_rounds': int(batch.get('max_rounds') or 3),
                          'ratio': batch.get('ratio') or '16:9',
                          'selection': batch.get('selection') or {}},
                'cards': out_cards, 'counts': summ,
                'pending_all': pending_all, 'pending_round': pending_round,
                'rework': rework, 'pending_merge': merge,
            }

SAMPLE_TXT_1 = """图片1=P-01｜陈观（主角，黑色风衣）
图片2=S-01｜陈家院子（傍晚，老宅门前）

【镜头1】00:00-00:04  镜头缓慢推近，陈观站在老宅门前，抬头看向门匾，风吹动他的风衣下摆。
【镜头2】00:04-00:15  镜头横移跟拍，陈观推开院门走进院子，院中落叶被风卷起，光影斑驳。

请求时长15秒
"""

SAMPLE_TXT_2 = """图片1=P-01｜陈观（主角）
图片2=D-01｜一把旧铜钥匙

【镜头1】00:00-00:03  镜头特写陈观手中的旧铜钥匙，钥匙齿上刻着模糊的「陈」字。
【镜头2】00:03-00:10  镜头缓慢拉远，陈观在院中石桌前停下，目光落在石桌上的信封。

请求时长10秒
"""

SAMPLE_TXT_3 = """图片1=图05｜角色四格设定图
图片2=S-01｜陈家院子

【镜头1】00:00-00:12  镜头从角色四格设定图缓缓推入，穿过画格之间的留白，落到院中陈观的背影。
【镜头2】00:12-00:20  镜头缓缓上升，院中灯笼逐个亮起，暖光铺满整个院落。

请求时长20秒
"""

SAMPLE_README = """【本文件不是分镜稿 —— 文件名没有编号，程序会自动忽略它】
【豆包批量视频 · 文件怎么放、怎么写（照着做即可）】

一、文件放哪
  提示词文件夹： 放分镜提示词的 .txt 稿
  资产图文件夹：  放角色/场景/道具参考图（PNG / JPG / WebP）

二、提示词文件怎么命名（必须带编号，编号就是分镜号）
  01-01.txt        第01集第01镜（推荐写法）
  17-005.txt       第17集第05镜
  第17集-第05条.txt  中文写法，也能识别
  没有编号的文件名（如 备注.txt）会被忽略

三、参考图文件怎么命名（必须带编号，同一编号只能有一张）
  P-01_人物.png    编号 P-01，描述可省略
  S-01_院子.png    编号 S-01
  D-01_道具.png    编号 D-01
  图05_角色四格.png 编号 图05
  多个版本请写 P-01_v1.png / P-01_v2.png
  单张 ≤20MB；_底图 / _弃用 / _缓存 / 缩略图 目录会被自动跳过

四、提示词正文怎么写
  参考图对应： 图片1=P-01｜陈观（从图片1连续编号，最多9张）
  时长：      请求时长15秒   或   连续时间轴 00:00-00:04 / 00:04-00:15
  时长范围：  4–30 秒，缺口或重叠会报错

五、怎么开始生成
  改完文件 → 客户端「豆包批量视频」→「选择项目文件夹」选中本文件夹
  → 点「开始准备」看分镜清单 → 确认无误后「单独跑」或「批量全部跑」
"""


def _solid_png(path, rgb=(70, 110, 170), size=160):
    """写一张纯色 PNG 占位图(不依赖 Pillow)."""
    import struct
    import zlib
    w = h = int(size)
    row = bytes(rgb) * w
    raw = b''.join(b'\x00' + row for _ in range(h))

    def chunk(tag, data):
        body = tag + data
        return (struct.pack('>I', len(data)) + body
                + struct.pack('>I', zlib.crc32(body) & 0xffffffff))

    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)
    png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr)
           + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))
    with open(path, 'wb') as f:
        f.write(png)


def create_sample_project(dest):
    """按标准结构生成示例项目(提示词/资产图 + 示例稿 + 占位图), 供客户照着建。"""
    dest = os.path.abspath(str(dest or '').strip())
    if not dest:
        raise BatchError('请先选择要生成示例文件夹的位置')
    prompts = os.path.join(dest, '提示词')
    assets = os.path.join(dest, '资产图')
    os.makedirs(prompts, exist_ok=True)
    os.makedirs(assets, exist_ok=True)
    written = []
    for fn, body in (('01-01.txt', SAMPLE_TXT_1), ('01-02.txt', SAMPLE_TXT_2),
                     ('02-01.txt', SAMPLE_TXT_3), ('资产编号对照.txt', SAMPLE_README)):
        fp = os.path.join(prompts, fn)
        with open(fp, 'w', encoding='utf-8', newline='\n') as f:
            f.write(body)
        written.append(fp)
    for fn, rgb in (('P-01_人物.png', (60, 90, 150)), ('S-01_院子.png', (90, 120, 90)),
                    ('D-01_道具.png', (150, 110, 60)), ('图05_角色四格.png', (110, 80, 140))):
        fp = os.path.join(assets, fn)
        _solid_png(fp, rgb)
        written.append(fp)
    return {'root': dest, 'prompts_dir': prompts, 'assets_dir': assets, 'files': written}

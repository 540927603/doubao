# -*- coding: utf-8 -*-
"""小说下载 / 按章拆分任务管理器(2026-12-25 第五十二批)。

纯本地动作, 不经服务器、不耗算力、不产生任何计费。

落盘口径(复用客户端现有的「下载目录」设置, 不另造一套):
    <客户端下载目录>/小说/<书名>.txt        ← 全书合并(UTF-8)
    <客户端下载目录>/小说/<书名>/<章节>.txt  ← 按章拆分(同目录的子目录)

任务状态机(阶段进度):
    preparing → downloading → done
                            → error
                            → cancelled
    (done/error/cancelled 可以被「补章重试」重新打开成 downloading)

韧性要求(参照软件的口径):
  · 单章超时上限 CHAPTER_TIMEOUT, 单章总预算 CHAPTER_DEADLINE —— 慢站不会把整本拖死
  · 单章失败最多重试 CHAPTER_RETRY 次, 失败就记下来继续下一章(一章挂掉不废整本)
  · 收尾报告「N 章成功 / M 章失败」, 失败章节可以单独重试
"""
import os
import re
import threading
import time

from . import paths
from .novel_sources import (SOURCES, SourceError, get_source, list_sources,
                            search_many)

# ── 状态机 ──
TASK_STATES = ('preparing', 'downloading', 'done', 'error', 'cancelled')
_ALLOWED_TRANS = {
    'preparing': ('downloading', 'error', 'cancelled'),
    'downloading': ('done', 'error', 'cancelled'),
    'done': ('downloading',),
    'error': ('downloading',),
    'cancelled': ('downloading',),
}

# ── 参数 ──
NOVEL_SUBDIR = '小说'
CHAPTER_TIMEOUT = 20          # 单章正文单次请求超时上限(秒)
CHAPTER_DEADLINE = 45         # 单章总预算(秒, 含重试)—— 超了就不再重试
CHAPTER_RETRY = 2             # 单章失败重试次数
CHAPTER_PAUSE = 0.35          # 礼貌间隔(别把站点打挂)
TXT_ENCODING = 'utf-8'
MAX_FAILED_KEEP = 200         # 失败明细最多留这么多条(防任务 payload 爆)

# 章节标题行: 第N章 / 第一回 / 第1节 …… 最多 80 字
CH_TITLE_RE = re.compile(
    r'^\s*第\s*[0-9零一二三四五六七八九十百千万两]{1,12}\s*[章回节卷部篇][^\n]{0,80}\s*$')


class NovelTaskError(Exception):
    """任务相关可读失败(直接回给 UI 的 msg)。"""


# ─────────────────────────────────────────────────────────────
# 纯函数(门禁直接测, 不联网)
# ─────────────────────────────────────────────────────────────

def split_txt_by_chapters(text: str) -> list:
    """整本 txt → 章节列表。

    返回 [{index, title, text, preamble?}]。
    preamble = 第一章之前的内容(书名/作者等书籍信息), 只挂在第 1 章上。
    识别不到任何章节标记时返回空列表(调用方给"没找到章节标记"提示)。
    """
    s = str(text or '')
    if not s:
        return []
    lines = s.split('\n')
    marks = []
    for i, ln in enumerate(lines):
        if CH_TITLE_RE.match(ln):
            marks.append((i, ln.strip()))
    if not marks:
        return []
    out = []
    for k, (i, title) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = '\n'.join(lines[i + 1:end]).strip('\n')
        item = {'index': k + 1, 'title': title, 'text': body}
        if k == 0:
            item['preamble'] = '\n'.join(lines[:i]).strip('\n')
        out.append(item)
    return out


def chapter_header(index: int, title: str) -> str:
    """统一章节标题行 —— 必须是 CH_TITLE_RE 能认出来的形态, 否则拆分会漏章。"""
    t = re.sub(r'\s+', ' ', str(title or '')).strip()[:80]
    if not t:
        return '第%d章' % int(index)
    if CH_TITLE_RE.match(t):
        return t
    return '第%d章 %s' % (int(index), t)


def chapter_filename(title: str, index: int, used=None) -> str:
    """章节 → 文件名(Windows 安全 + 同名去重)。"""
    base = paths.win_safe_name(str(title or '').strip(), default='', max_len=80)
    if not base:
        base = '第%03d章' % int(index)
    if not base.lower().endswith('.txt'):
        base = base + '.txt'
    used = used if used is not None else set()
    name = base
    n = 1
    while name.lower() in used:
        n += 1
        stem = base[:-4] if base.lower().endswith('.txt') else base
        name = '%s(%d).txt' % (stem, n)
    used.add(name.lower())
    return name


def readable_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return '0 KB'
    if n >= 1073741824:
        return '%.2f GB' % (n / 1073741824.0)
    if n >= 1048576:
        return '%.1f MB' % (n / 1048576.0)
    if n >= 1024:
        return '%.0f KB' % (n / 1024.0)
    return '%d B' % int(n)


def _now() -> int:
    return int(time.time())


def list_source_keys():
    """全部书源 key(前端没指定书源时默认全用)。"""
    return list(SOURCES.keys())


def search_sources(keys, keyword, page=1, on_error=None):
    """多书源并行搜索(单个源失败只记不抛, 不影响其它源)。"""
    return search_many(keys, keyword, page, on_error)




# ─────────────────────────────────────────────────────────────
# 任务管理器
# ─────────────────────────────────────────────────────────────

class NovelTasks:
    """小说下载/拆分任务队列(内存态; 客户端重启后任务清空, 产物文件保留)。"""

    def __init__(self, log_fn=None):
        self._lock = threading.RLock()
        self._tasks = {}
        self._order = []
        self._seq = 0
        self._log = log_fn or (lambda *a, **k: None)

    # ── 内部工具 ──
    def _next_id(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def _new_task(self, **fields) -> dict:
        t = {'id': self._next_id(), 'kind': 'download', 'title': '', 'author': '',
             'source': '', 'source_key': '', 'book_id': '', 'book_url': '',
             'status': 'preparing', 'stage': '准备中', 'progress': 0.0,
             'total': 0, 'done': 0, 'failed': 0, 'failed_items': [],
             'error': '', 'file': '', 'size': 0, 'created_at': _now(),
             'finished_at': 0, 'cancel_requested': False,
             'chapters': [], 'parts': {}, 'only': None,
             'split_path': '', 'split_start': 0, 'split_end': 0,
             'split_dir': '', 'generated': 0, 'skipped': 0}
        t.update(fields)
        with self._lock:
            self._tasks[t['id']] = t
            self._order.insert(0, t['id'])
        return t

    def _set_status(self, task: dict, status: str, stage: str = '') -> None:
        """状态机守卫: 非法跃迁直接拒绝(不静默改状态)。"""
        if status not in TASK_STATES:
            raise NovelTaskError('未知状态: %s' % status)
        cur = task.get('status')
        if cur != status and status not in _ALLOWED_TRANS.get(cur, ()):
            raise NovelTaskError('非法状态跃迁: %s → %s' % (cur, status))
        task['status'] = status
        if stage:
            task['stage'] = stage
        if status in ('done', 'error', 'cancelled'):
            task['finished_at'] = _now()

    def _update(self, task: dict, **fields) -> None:
        with self._lock:
            task.update(fields)

    def _public(self, task: dict) -> dict:
        """给 UI 的精简视图(不带 chapters/parts 这种大字段)。"""
        return {k: task.get(k) for k in (
            'id', 'kind', 'title', 'author', 'source', 'source_key', 'book_id',
            'status', 'stage', 'progress', 'total', 'done', 'failed',
            'failed_items', 'error', 'file', 'size', 'created_at', 'finished_at',
            'generated', 'skipped', 'split_path', 'split_start', 'split_end')}

    def _canceled(self, task: dict) -> bool:
        return bool(task.get('cancel_requested'))

    def _alive(self, task: dict) -> bool:
        """任务被删掉了就不要再写盘。"""
        with self._lock:
            return self._tasks.get(task['id']) is task

    # ── 对外: 查询 ──
    def list_tasks(self) -> list:
        with self._lock:
            ids = list(self._order)
            return [self._public(self._tasks[i]) for i in ids if i in self._tasks]

    def get(self, task_id) -> dict:
        with self._lock:
            t = self._tasks.get(int(task_id or 0))
            return self._public(t) if t else {}

    def progress(self, task_id) -> dict:
        return self.get(task_id)

    # ── 对外: 下载 ──
    def start_download(self, source_key: str, book: dict, chapters=None,
                       only=None) -> dict:
        b = book or {}
        title = str(b.get('title') or '').strip() or '未命名小说'
        t = self._new_task(kind='download', title=title,
                           author=str(b.get('author') or '').strip(),
                           source=str(b.get('source_name') or b.get('source') or ''),
                           source_key=str(source_key or ''),
                           book_id=str(b.get('book_id') or ''),
                           book_url=str(b.get('url') or ''),
                           stage='准备中')
        t['chapters'] = list(chapters or [])
        t['only'] = list(only) if only else None
        th = threading.Thread(target=self._run_download, args=(t['id'],),
                               daemon=True)
        th.start()
        return self._public(t)

    def retry_failed(self, task_id) -> dict:
        """把失败章节单独重试(同一个任务重新打开; 成功后重写整本)。"""
        with self._lock:
            t = self._tasks.get(int(task_id or 0))
            if not t:
                return {'ok': False, 'msg': '任务不存在'}
            if t.get('kind') != 'download':
                return {'ok': False, 'msg': '只有下载任务可以补章重试'}
            if t.get('status') not in ('done', 'error', 'cancelled'):
                return {'ok': False, 'msg': '任务还在跑, 不能补章'}
            fails = list(t.get('failed_items') or [])
            if not fails:
                return {'ok': False, 'msg': '这个任务没有失败章节'}
            ids = set(int(f.get('index') or 0) for f in fails)
        t['failed_items'] = []
        t['failed'] = 0
        t['cancel_requested'] = False
        self._set_status(t, 'downloading', '补章重试 0/%d 章' % len(ids))
        th = threading.Thread(target=self._run_download,
                              args=(t['id'], sorted(ids)), daemon=True)
        th.start()
        return {'ok': True, 'msg': '开始重试 %d 个失败章节' % len(ids),
                'data': {'task': self._public(t)}}

    # ── 对外: 取消/删除/清空 ──
    def cancel(self, task_id) -> dict:
        with self._lock:
            t = self._tasks.get(int(task_id or 0))
            if not t:
                return {'ok': False, 'msg': '任务不存在'}
            if t.get('status') in ('done', 'error', 'cancelled'):
                return {'ok': False, 'msg': '任务已经结束了'}
            t['cancel_requested'] = True
            if t.get('status') == 'preparing':
                self._set_status(t, 'cancelled', '已取消')
            return {'ok': True, 'msg': '已请求取消'}

    def remove(self, task_id) -> dict:
        with self._lock:
            tid = int(task_id or 0)
            t = self._tasks.get(tid)
            if not t:
                return {'ok': False, 'msg': '任务不存在'}
            t['cancel_requested'] = True
            if t.get('status') in ('preparing', 'downloading'):
                try:
                    self._set_status(t, 'cancelled', '已取消')
                except NovelTaskError:
                    pass
            self._tasks.pop(tid, None)
            if tid in self._order:
                self._order.remove(tid)
        return {'ok': True, 'msg': '任务已删除'}

    def clear_done(self) -> dict:
        with self._lock:
            ids = [i for i in self._order
                   if i in self._tasks and self._tasks[i].get('status') == 'done']
            for i in ids:
                self._tasks.pop(i, None)
            self._order = [i for i in self._order if i not in set(ids)]
        return {'ok': True, 'msg': '已清空 %d 个已完成任务' % len(ids),
                'data': {'removed': len(ids)}}

    # ── 对外: 拆分 ──
    def start_split(self, txt_path: str, start=0, end=0, title='') -> dict:
        p = str(txt_path or '').strip()
        if not p or not os.path.isfile(p):
            raise NovelTaskError('找不到要拆分的 txt: %s' % (p or '(空)'))
        p = os.path.abspath(p)
        root = os.path.abspath(paths.downloads_dir())
        if not self._under(p, root):
            raise NovelTaskError('只能拆分下载目录里的 txt: %s' % p)
        t = self._new_task(kind='split',
                           title=str(title or '').strip()
                           or os.path.splitext(os.path.basename(p))[0],
                           source='本地拆分', source_key='local',
                           split_path=p, split_start=int(start or 0),
                           split_end=int(end or 0), stage='准备中')
        th = threading.Thread(target=self._run_split, args=(t['id'],), daemon=True)
        th.start()
        return self._public(t)

    @staticmethod
    def _under(path: str, root: str) -> bool:
        try:
            return os.path.commonpath([os.path.abspath(path),
                                       os.path.abspath(root)]) == os.path.abspath(root)
        except Exception:  # noqa: BLE001
            return False

    def split_preview(self, txt_path: str) -> dict:
        """拆分预览: 只读文件、只报章节清单, 不落盘。"""
        p = str(txt_path or '').strip()
        if not p or not os.path.isfile(p):
            raise NovelTaskError('找不到要拆分的 txt: %s' % (p or '(空)'))
        with open(p, 'r', encoding=TXT_ENCODING, errors='replace') as f:
            text = f.read()
        chapters = split_txt_by_chapters(text)
        return {'ok': True, 'data': {
            'path': os.path.abspath(p),
            'total': len(chapters),
            'size': os.path.getsize(p),
            'chapters': [{'index': c['index'], 'title': c['title'],
                          'chars': len(c['text'])} for c in chapters]}}

    # ── 落盘 ──
    def _novel_dir(self) -> str:
        d = os.path.join(paths.downloads_dir(), NOVEL_SUBDIR)
        os.makedirs(d, exist_ok=True)
        return d

    def _book_path(self, title: str) -> str:
        d = self._novel_dir()
        name = paths.win_safe_name(str(title or '').strip(), default='未命名小说',
                                   max_len=80)
        return os.path.join(d, name + '.txt')

    def _split_dir(self, task: dict) -> str:
        d = self._novel_dir()
        name = paths.win_safe_name(str(task.get('title') or '').strip(),
                                   default='未命名小说', max_len=80)
        out = os.path.join(d, name)
        os.makedirs(out, exist_ok=True)
        return out

    def _write_text(self, path: str, text: str) -> int:
        """原子落盘: 先写 .part, flush+fsync, 再 rename。"""
        tmp = path + '.part'
        with open(tmp, 'w', encoding=TXT_ENCODING, newline='\n') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return os.path.getsize(path)

    # ── 下载 worker ──
    def _run_download(self, task_id: int, retry_ids=None) -> None:
        with self._lock:
            t = self._tasks.get(int(task_id or 0))
        if not t:
            return
        try:
            src = get_source(t.get('source_key') or '')
        except SourceError as e:
            self._fail(t, str(e))
            return
        try:
            chapters = list(t.get('chapters') or [])
            if not chapters:
                self._update(t, stage='获取章节列表')
                detail = src.detail(t.get('book_id') or t.get('book_url') or '')
                chapters = src.chapters(detail)
                t['chapters'] = chapters
            if not chapters:
                raise SourceError('这个书源没返回章节列表')
            targets = chapters
            if retry_ids:
                want = set(int(x) for x in retry_ids)
                targets = [c for c in chapters if int(c.get('index') or 0) in want]
                if not targets:
                    raise SourceError('没找到要重试的章节')
            self._update(t, total=len(chapters))
            if not retry_ids:
                self._set_status(t, 'downloading', '下载正文 0/%d 章' % len(targets))
            ok_count = sum(1 for p in t.get('parts', {}).values() if p.get('ok'))
            fail_items = list(t.get('failed_items') or [])
            processed = 0
            for ch in targets:
                if not self._alive(t):
                    return
                if self._canceled(t):
                    self._set_status(t, 'cancelled', '已取消')
                    return
                text, err = self._fetch_one(t, src, ch)
                idx = int(ch.get('index') or 0)
                processed += 1
                if text:
                    ok_count += 1
                    t['parts'][idx] = {'title': ch.get('title') or '',
                                       'text': text, 'ok': True, 'error': ''}
                else:
                    fail_items.append({'index': idx, 'id': ch.get('id') or '',
                                       'title': ch.get('title') or '',
                                       'url': ch.get('url') or '',
                                       'book_id': ch.get('book_id') or t.get('book_id') or '',
                                       'error': err or '正文为空'})
                    t['parts'][idx] = {'title': ch.get('title') or '',
                                       'text': '', 'ok': False, 'error': err or '正文为空'}
                fail_count = sum(1 for p in t['parts'].values() if not p.get('ok'))
                done_n = processed
                self._update(t, done=done_n, failed=fail_count,
                             failed_items=fail_items[:MAX_FAILED_KEEP],
                             progress=round(100.0 * done_n / max(1, len(targets)), 1),
                             stage='下载正文 %d/%d 章' % (done_n, len(targets)))
                time.sleep(CHAPTER_PAUSE)
            # ── 合并全书 ──
            path = t.get('file') or self._book_path(t.get('title'))
            merged = self._merge_text(t)
            size = self._write_text(path, merged)
            self._update(t, file=path, size=size,
                         done=len(t['parts']),
                         failed=sum(1 for p in t['parts'].values() if not p.get('ok')),
                         failed_items=fail_items[:MAX_FAILED_KEEP],
                         progress=100.0)
            nf = sum(1 for p in t['parts'].values() if not p.get('ok'))
            self._set_status(t, 'done', '已保存(%d 章 / %s)%s'
                             % (len(t['parts']) - nf, readable_size(size),
                                '' if not nf else ' · %d 章失败' % nf))
            self._log('小说下载完成 #%d %s → %s' % (t['id'], t.get('title'), path))
        except Exception as e:  # noqa: BLE001 任何异常都不许把任务卡在中间态
            self._fail(t, str(e)[:300])

    def _fetch_one(self, task, src, ch):
        """抓一章: 单次超时 CHAPTER_TIMEOUT, 总预算 CHAPTER_DEADLINE, 最多重试 CHAPTER_RETRY 次。"""
        deadline = time.monotonic() + CHAPTER_DEADLINE
        err = ''
        for attempt in range(CHAPTER_RETRY + 1):
            if self._canceled(task):
                break
            left = deadline - time.monotonic()
            if left <= 0:
                err = err or '单章超时(超过 %ds 预算)' % CHAPTER_DEADLINE
                break
            try:
                text = src.chapter_text(ch, timeout=int(min(CHAPTER_TIMEOUT, max(3, left))))
                if text and text.strip():
                    return text, ''
                err = '正文为空'
            except Exception as e:  # noqa: BLE001
                err = str(e)[:160] or '抓取失败'
            if attempt < CHAPTER_RETRY and time.monotonic() < deadline:
                time.sleep(1.0 + attempt)
        return '', err

    def _merge_text(self, t) -> str:
        parts = t.get('parts') or {}
        chapters = t.get('chapters') or []
        order = []
        for c in chapters:
            i = int(c.get('index') or 0)
            if i in parts:
                order.append((i, parts[i]))
        for i in sorted(parts):
            if i not in [o[0] for o in order]:
                order.append((i, parts[i]))
        nf = sum(1 for _, p in order if not p.get('ok'))
        out = ['《%s》' % (t.get('title') or '未命名小说')]
        if t.get('author'):
            out.append('作者：%s' % t['author'])
        if t.get('source'):
            out.append('来源：%s' % t['source'])
        out.append('下载时间：%s' % time.strftime('%Y-%m-%d %H:%M:%S'))
        out.append('共 %d 章(成功 %d / 失败 %d)' % (len(order), len(order) - nf, nf))
        out.append('')
        for i, p in order:
            out.append(chapter_header(i, p.get('title') or ''))
            body = (p.get('text') or '').strip()
            out.append(body if body else '（本章内容获取失败）')
            out.append('')
        return '\n'.join(out)

    def _fail(self, t: dict, msg: str) -> None:
        try:
            self._set_status(t, 'error', '失败')
        except NovelTaskError:
            t['status'] = 'error'
            t['stage'] = '失败'
        self._update(t, error=str(msg)[:300])
        self._log('小说任务失败 #%d: %s' % (t.get('id'), msg))

    # ── 拆分 worker ──
    def _run_split(self, task_id: int) -> None:
        with self._lock:
            t = self._tasks.get(int(task_id or 0))
        if not t:
            return
        try:
            self._set_status(t, 'preparing', '读取整本')
            path = t['split_path']
            with open(path, 'r', encoding=TXT_ENCODING, errors='replace') as f:
                text = f.read()
            chapters = split_txt_by_chapters(text)
            if not chapters:
                raise SourceError('这份 txt 里没找到章节标记, 无法拆分')
            start = max(1, int(t.get('split_start') or 1))
            end = int(t.get('split_end') or len(chapters))
            end = min(end, len(chapters))
            if start > end:
                raise SourceError('起止章范围不对(起始 %d > 结束 %d)' % (start, end))
            sel = chapters[start - 1:end]
            self._update(t, total=len(chapters))
            outdir = self._split_dir(t)
            self._update(t, split_dir=outdir)
            self._set_status(t, 'downloading', '拆分 0/%d 章' % len(sel))
            used = set()
            gen = 0
            skip = 0
            for c in sel:
                if not self._alive(t):
                    return
                if self._canceled(t):
                    self._set_status(t, 'cancelled', '已取消')
                    return
                fn = chapter_filename(c['title'], c['index'], used)
                fp = os.path.join(outdir, fn)
                if os.path.exists(fp):
                    skip += 1
                else:
                    body = c.get('text') or ''
                    if c.get('preamble'):
                        body = c['preamble'] + '\n\n' + body
                    with open(fp, 'w', encoding=TXT_ENCODING, newline='\n') as f:
                        f.write(body)
                        f.flush()
                        os.fsync(f.fileno())
                    gen += 1
                done_n = gen + skip
                self._update(t, generated=gen, skipped=skip, done=done_n,
                             progress=round(100.0 * done_n / max(1, len(sel)), 1),
                             stage='拆分 %d/%d 章' % (done_n, len(sel)))
            size = 0
            try:
                for fn in os.listdir(outdir):
                    fp = os.path.join(outdir, fn)
                    if os.path.isfile(fp):
                        size += os.path.getsize(fp)
            except OSError:
                pass
            self._update(t, file=outdir, size=size, progress=100.0)
            self._set_status(t, 'done', '已生成 %d 章，跳过 %d 章（已存在）' % (gen, skip))
            self._log('小说拆分完成 #%d → %s' % (t['id'], outdir))
        except Exception as e:  # noqa: BLE001
            self._fail(t, str(e)[:300])

# ── 全局单例 ──
_TASKS = None
_TASKS_LOCK = threading.Lock()


def get_tasks():
    '''全局任务队列单例(桥层每次调用拿同一个队列)。'''
    global _TASKS
    with _TASKS_LOCK:
        if _TASKS is None:
            _TASKS = NovelTasks()
        return _TASKS

# -*- coding: utf-8 -*-
"""小说创作编排器(2026-11-19, JingpinAI 小说创作线移植 · 全链路本机豆包引擎)。

链路(全部经任务队列复用现役 chat 引擎, 纯本地不经服务器算力):
  生成大纲  → chat 任务(novel_role=blueprint, agent_continue 续采长文)
  逐章正文  → chat 任务(novel_role=chapter, 前情回顾=上一章尾段, 单章 1500-2500 字)
  批量逐章  → 章终态回调自动发起下一章(失败即停, 防系统性错误烧账号额度)
  导出 Word → novel_docx 纯本地 zip 组装(零第三方依赖)

设计原则(script_orch 同款): 状态全部落库(novel_store), 编排器只在任务终态回调
on_task_finish 里按库状态推进下一步; 迟到收尾(task_id 不匹配)忽略, 重启后
novel 页重新点生成即可(生成中状态由 UI 重置按钮/重试链路兜底)。

test 顺延要点:
- 拆剧 SPLIT_RESUME_MAX 续答机制直接复用(runner agent_continue), 大纲长文不截断;
- 大纲解析失败不瘫: 原文留档 novel.blueprint, 用户可手编蓝图重新解析;
- 批量逐章失败即停(auto_next 清零): 豆包额度/账号异常时绝不做无谓重试烧额度。
"""
import json
import os
import re

from . import paths
from .novel_store import (NovelStore, MAX_CHAPTERS, MAX_CHAPTER_CONTENT,
                          MAX_BLUEPRINT_LEN)

BLUEPRINT_RESUME_MAX = 2    # 大纲续答轮数(同拆剧 agent_continue 口径)
CHAPTER_RESUME_MAX = 1      # 单章续答(2000 字级基本一轮够)
BLUEPRINT_TIMEOUT_S = 900   # 大纲总超时(同拆剧)
CHAPTER_TIMEOUT_S = 420     # 单章总超时
CHAPTER_MIN_CHARS = 300     # 正文低于此值视为无效输出(解析失败)
PRIOR_TAIL_CHARS = 600      # 前情回顾取上一章正文尾段长度

# 章尾"建议/总结"尾巴剥离(与 script_orch.ADVICE_TAIL_RE 同口径)
ADVICE_TAIL_RE = re.compile(
    r'^[ \t]*(?:【[ \t]*(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*】'
    r'|(?:最后给你的)?(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*[:：]'
    r'|[ \t]*(?:创作|优化|修改|改进|补充|整体)?(?:建议|总结|备注|说明|点评|审核|思考|分析|提示|注意事项|免责声明)[ \t]*$)',
    re.M)

# 章头"第N章 标题"行(AI 无视"只输出正文"指令时兜底剥掉)
_HEADING_RE = re.compile(r'^\s*【?\s*第[0-9一二三四五六七八九十百千]+章\s*】?\s*[^\n]{0,80}\n?', re.M)


def build_blueprint_instruction(novel: dict, chapter_count: int = 12) -> str:
    """大纲生成指令: 七要素 → 分章大纲(严格格式, 章数可指定)。"""
    lines = [
        '你是一名资深网文主编。请根据下面这部小说的设定, 规划全书分章大纲。',
        '',
        '【书名】%s' % (novel.get('title') or '未命名'),
    ]
    if novel.get('genre'):
        lines.append('【题材】%s' % novel['genre'])
    if novel.get('protagonist'):
        lines.append('【主角】%s' % novel['protagonist'])
    if novel.get('personality'):
        lines.append('【主角性格】%s' % novel['personality'])
    if novel.get('worldview'):
        lines.append('【世界观】%s' % novel['worldview'])
    if novel.get('conflict'):
        lines.append('【核心冲突】%s' % novel['conflict'])
    if novel.get('style_pref'):
        lines.append('【文风】%s' % novel['style_pref'])
    count = max(2, min(int(chapter_count or 12), MAX_CHAPTERS))
    lines += [
        '',
        '规划要求:',
        '1. 全书共 %d 章, 每章给出章节标题和 100-150 字剧情大纲;' % count,
        '2. 大纲要环环相扣: 每章有明确的冲突或转折, 主角有阶段性目标与成长;',
        '3. 最后一章完成主线收束, 不烂尾不强行续;',
        '4. 严格按以下格式输出, 不要输出任何其它内容(不要前言/总结/建议):',
        '',
        '【第1章】章节标题',
        '大纲: 本章剧情大纲……',
        '【第2章】章节标题',
        '大纲: 本章剧情大纲……',
    ]
    return '\n'.join(lines)


def parse_blueprint(text: str) -> list:
    """解析大纲答案 → [{no,title,outline}...]。

    主格式: 【第N章】标题 \\n 大纲: xxx(大纲可多行, 直到下一个【第 或结尾);
    兼容: 第N章：标题 / 第N章 标题 / "大纲:"缺省(标题行后非章头行都算大纲)。
    解析失败返回 [] (调用方原文留档让用户手编重析)。
    """
    if not text:
        return []
    chapters = []
    head_re = re.compile(
        r'^\s*【?\s*第\s*([0-9]+)\s*章\s*】?\s*[:：、.]?\s*(.*?)[ \t]*$')
    cur = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        m = head_re.match(line)
        if m:
            if cur:
                chapters.append(cur)
            title = re.sub(r'^[:：、.\-\s]+', '', m.group(2) or '').strip()
            cur = {'no': int(m.group(1)), 'title': title or ('第%s章' % m.group(1)),
                   'outline': ''}
            continue
        if cur is None:
            continue
        body = re.sub(r'^\s*(?:大纲|剧情大纲|梗概|内容)\s*[:：]\s*', '', line.strip())
        cur['outline'] = (cur['outline'] + '\n' + body).strip() if cur['outline'] else body
    if cur:
        chapters.append(cur)
    # 同号去重留最长(与拆剧同口径), 章序重排 1..N
    by_no = {}
    for ch in chapters:
        k = ch['no']
        if k not in by_no or len(ch['outline']) + len(ch['title']) > \
                len(by_no[k]['outline']) + len(by_no[k]['title']):
            by_no[k] = ch
    out = [by_no[k] for k in sorted(by_no)]
    for i, ch in enumerate(out, 1):
        ch['no'] = i
        ch['outline'] = ch['outline'].strip()[:2000]
    return out


def build_chapter_instruction(novel: dict, chapter: dict, prev_tail: str) -> str:
    """单章正文指令: 七要素 + 全书大纲 + 本章大纲 + 前情回顾。"""
    lines = [
        '你是一名网文作家。请根据以下设定与大纲, 写出这一章的正文。',
        '',
        '【书名】%s' % (novel.get('title') or '未命名'),
    ]
    if novel.get('genre'):
        lines.append('【题材】%s' % novel['genre'])
    if novel.get('protagonist'):
        lines.append('【主角】%s' % novel['protagonist'])
    if novel.get('personality'):
        lines.append('【主角性格】%s' % novel['personality'])
    if novel.get('worldview'):
        lines.append('【世界观】%s' % novel['worldview'])
    if novel.get('conflict'):
        lines.append('【核心冲突】%s' % novel['conflict'])
    if novel.get('style_pref'):
        lines.append('【文风】%s' % novel['style_pref'])
    if (novel.get('blueprint') or '').strip():
        bp = novel['blueprint'].strip()
        lines.append('【全书大纲】\n%s' % (bp[:3000] + ('\n…(已截断)' if len(bp) > 3000 else '')))
    lines.append('【本章标题】%s' % (chapter.get('title') or ''))
    lines.append('【本章大纲】\n%s' % (chapter.get('outline') or '(无, 按全书大纲推进)'))
    if prev_tail:
        lines.append('【前情回顾(上一章结尾)】\n%s' % prev_tail)
    else:
        lines.append('【前情回顾】本章是全书第一章, 无前情。')
    lines += [
        '',
        '写作要求:',
        '1. 只输出本章正文本身, 不要输出章节号、章节标题、大纲、建议或任何解释;',
        '2. 正文 1500-2500 字, 自然分段, 有对话有画面有细节;',
        '3. 严格按本章大纲推进剧情, 承接前情, 人物言行符合性格设定;',
        '4. 章末留下钩子, 让读者想看下一章。',
    ]
    return '\n'.join(lines)


def clean_chapter_content(text: str) -> str:
    """正文清理: 剥章头标题行 + 剥尾部建议段 + 压首尾空行。"""
    t = str(text or '').strip()
    t = _HEADING_RE.sub('', t, count=1)
    # 尾部建议段: 从首个建议类行开始整段剥(与 script_orch 同口径)
    m = ADVICE_TAIL_RE.search(t)
    if m and m.start() > 100:   # 建议行出现在正文前部时不是尾巴, 不剥
        t = t[:m.start()].rstrip()
    return t.strip()


class NovelOrch:
    """小说创作编排器(bridge 持有; chat 任务终态按 novel_role 路由进来)。"""

    def __init__(self, db_file: str, queue, log_fn=None, push_fn=None):
        self.store = NovelStore(db_file, log_fn=log_fn)
        self._queue = queue
        self._log = log_fn or (lambda *a, **k: None)
        self._push = push_fn or (lambda *a, **k: None)

    # ── 事件推送(novel 页实时刷新; 前端另有 3s 轮询兜底) ──
    def _emit(self, novel_id: int, kind: str, extra: dict = None):
        try:
            payload = {'event': kind, 'novel_id': int(novel_id)}
            if extra:
                payload.update(extra)
            self._push('nv_event', payload)
        except Exception as e:  # noqa: BLE001 推送失败绝不影响编排
            self._log('小说事件推送异常(忽略): %s' % e)

    def _task_params(self, task: dict) -> dict:
        try:
            p = json.loads(task.get('params') or '{}')
            return p if isinstance(p, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    # ══════════ 小说 CRUD(bridge 直通) ══════════
    def create_novel(self, title, **fields) -> int:
        nid = self.store.create_novel(title, **fields)
        self._log('小说 #%d 已创建: %s' % (nid, str(title or '')[:30]))
        return nid

    def delete_novel(self, novel_id: int) -> int:
        n = self.store.delete_novel(novel_id)
        self._log('小说 #%d 已删除(连带 %d 章)' % (novel_id, n))
        return n

    # ══════════ 大纲蓝图 ══════════
    def start_blueprint(self, novel_id: int, chapter_count: int = 12,
                        force: bool = False, account_key: str = '',
                        auto_body: bool = True) -> dict:
        nv = self.store.get_novel(novel_id)
        if not nv:
            raise ValueError('小说不存在')
        if nv['status'] == 'blueprinting' and not force:
            raise ValueError('本小说正在生成大纲中')
        if not any((nv.get(k) or '').strip() for k in
                   ('protagonist', 'worldview', 'conflict', 'title')):
            raise ValueError('请先填写小说设定(书名/主角/世界观/核心冲突至少一项)')
        count = max(2, min(int(chapter_count or 12), MAX_CHAPTERS))
        # 2026-12-25(第五十六批): "大纲完成后自动把正文一个个生成好"开关落库 ——
        #   客户只要点一次「生成大纲」, 正文也自动一章一章写出来(排队, 采完一个接一个)。
        opts = self.store.options(novel_id)
        opts['auto_body'] = 1 if auto_body else 0
        opts['auto_body_acc'] = str(account_key or '')
        self.store.update_novel(novel_id, options_json=opts)
        instruction = build_blueprint_instruction(nv, count)
        params = {'novel_id': novel_id, 'novel_role': 'blueprint',
                  'agent_continue': BLUEPRINT_RESUME_MAX,
                  'timeout_s': BLUEPRINT_TIMEOUT_S, 'chapter_count': count}
        tid = self._queue.add_task('chat', instruction, str(account_key or ''), params)
        self.store.update_novel(novel_id, status='blueprinting',
                                blueprint_task_id=tid, error='')
        self._log('小说 #%d 大纲已入队(任务 #%d, 规划%d章)' % (novel_id, tid, count))
        self._emit(novel_id, 'blueprinting', {'task_id': tid})
        return {'ok': True, 'task_id': tid}

    def _advance_blueprint(self, task: dict, status: str):
        params = self._task_params(task)
        nid = int(params.get('novel_id') or 0)
        nv = self.store.get_novel(nid)
        if not nv or int(nv.get('blueprint_task_id') or 0) != int(task.get('id') or 0):
            return   # 小说已删 / 迟到收尾, 不覆盖新一轮
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:  # noqa: BLE001
                result = {}
            text = str(result.get('text') or result.get('lastText') or '').strip()
            chapters = parse_blueprint(text)
            if chapters:
                # 全文留档(手编蓝图/重新解析对账用)
                self.store.update_novel(nid, blueprint=text[:MAX_BLUEPRINT_LEN],
                                        status='ready', error='')
                n = self.store.replace_chapters(nid, chapters)
                self._log('小说 #%d 大纲完成: %d 章(正文保留续写)' % (nid, n))
                self._emit(nid, 'blueprint_done', {'chapters': n})
                # ★ 2026-12-25(第五十六批): 大纲出完自动接"逐章生成正文" ——
                #   一个一个排队(采完一章接下一章), 失败即停, 客户全程有进度框看着。
                self._auto_body(nid, str(task.get('account_key') or ''))
            else:
                self.store.update_novel(
                    nid, blueprint=text[:MAX_BLUEPRINT_LEN], status='ready',
                    error='大纲格式解析失败, 全文已留档 — 可手动编辑蓝图后点「从蓝图解析章节」')
                self._log('小说 #%d 大纲解析失败: 未匹配到章头格式(原文已留档)' % nid)
                self._emit(nid, 'blueprint_parse_failed')
        elif status == 'failed':
            self.store.update_novel(nid, status='blueprint_failed',
                                    error=str(task.get('error') or '大纲任务失败')[:300])
            self._log('小说 #%d 大纲任务失败: %s' % (nid, str(task.get('error') or '')[:120]))
            self._emit(nid, 'blueprint_failed')
        else:   # canceled → 回草稿可重生成
            self.store.update_novel(nid, status='draft', error='大纲生成已取消')
            self._emit(nid, 'updated')

    def _auto_body(self, novel_id: int, account_key: str = ''):
        """大纲完成 → 自动逐章生成正文(串行, 一章一章来; 失败即停)。

        开关存在小说 options 里(auto_body), 客户在界面上可以随时关掉。
        """
        opts = self.store.options(novel_id)
        if not opts.get('auto_body'):
            return
        acc = str(account_key or opts.get('auto_body_acc') or '')
        try:
            self.start_all_chapters(novel_id, acc)
            self._log('小说 #%d 大纲完成, 自动开始逐章生成正文' % novel_id)
            self._emit(novel_id, 'auto_body_started')
        except ValueError as e:
            # 没有待生成章节 / 已有章节在生成中 —— 不算错, 只是不用再起
            self._log('小说 #%d 自动逐章正文未启动: %s' % (novel_id, e))
        except Exception as e:  # noqa: BLE001 编排异常不外溢
            self._log('小说 #%d 自动逐章正文启动失败: %s' % (novel_id, e))

    def reparse_blueprint(self, novel_id: int) -> dict:
        """用户手编蓝图后重新解析(不改状态, 只重建章节表)。"""
        nv = self.store.get_novel(novel_id)
        if not nv:
            raise ValueError('小说不存在')
        text = nv.get('blueprint') or ''
        chapters = parse_blueprint(text)
        if not chapters:
            raise ValueError('蓝图里没有匹配到「【第N章】标题 + 大纲:」格式, 请检查后重试')
        n = self.store.replace_chapters(novel_id, chapters)
        self._log('小说 #%d 蓝图重新解析: %d 章' % (novel_id, n))
        self._emit(novel_id, 'blueprint_done', {'chapters': n})
        return {'ok': True, 'chapters': n}

    # ══════════ 章节正文 ══════════
    def start_chapter(self, chapter_id: int, account_key: str = '') -> dict:
        ch = self.store.get_chapter(chapter_id)
        if not ch:
            raise ValueError('章节不存在')
        if ch['status'] == 'generating':
            raise ValueError('本章正在生成中')
        nv = self.store.get_novel(ch['novel_id'])
        if not nv:
            raise ValueError('所属小说不存在')
        # 前情回顾: 上一章(按章序)已完成正文的尾段
        prev_tail = ''
        for p in self.store.list_chapters(ch['novel_id']):
            if p['no'] < ch['no'] and p['status'] == 'done' and p['content']:
                prev_tail = p['content'][-PRIOR_TAIL_CHARS:]
        instruction = build_chapter_instruction(nv, ch, prev_tail)
        params = {'novel_id': ch['novel_id'], 'novel_role': 'chapter',
                  'chapter_id': chapter_id, 'agent_continue': CHAPTER_RESUME_MAX,
                  'timeout_s': CHAPTER_TIMEOUT_S}
        tid = self._queue.add_task('chat', instruction, str(account_key or ''), params)
        self.store.update_chapter(chapter_id, status='generating',
                                  task_id=tid, error='')
        self._log('小说 #%d 第%d章已入队(任务 #%d)' % (ch['novel_id'], ch['no'], tid))
        self._emit(ch['novel_id'], 'chapter_queued',
                   {'chapter_id': chapter_id, 'task_id': tid})
        return {'ok': True, 'task_id': tid}

    def start_all_chapters(self, novel_id: int, account_key: str = '') -> dict:
        """批量逐章: 只发起第一章, 终态回调自动续下一章(串行, 保持前情连贯);
        失败即停(auto_next 清零) — 系统性错误时绝不做无谓重试烧账号额度。"""
        nv = self.store.get_novel(novel_id)
        if not nv:
            raise ValueError('小说不存在')
        chs = self.store.list_chapters(novel_id)
        if not chs:
            raise ValueError('还没有章节, 先「生成大纲」或手动添加')
        gen = [c for c in chs if c['status'] == 'generating']
        if gen:
            raise ValueError('有 %d 章正在生成中, 等完成后再批量' % len(gen))
        nxt = self.store.next_pending_chapter(novel_id)
        if not nxt:
            raise ValueError('所有章节都已完成, 无需批量生成')
        opts = self.store.options(novel_id)
        opts['auto_next'] = 1
        self.store.update_novel(novel_id, options_json=opts)
        r = self.start_chapter(nxt['id'], str(account_key or ''))
        self._log('小说 #%d 批量逐章启动: 从第%d章开始(终态自动续)' % (novel_id, nxt['no']))
        return r

    def _advance_chapter(self, task: dict, status: str):
        params = self._task_params(task)
        cid = int(params.get('chapter_id') or 0)
        ch = self.store.get_chapter(cid)
        if not ch or int(ch.get('task_id') or 0) != int(task.get('id') or 0):
            return   # 章节已删 / 迟到收尾
        nid = int(ch['novel_id'])
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:  # noqa: BLE001
                result = {}
            text = clean_chapter_content(
                str(result.get('text') or result.get('lastText') or ''))
            if len(text) >= CHAPTER_MIN_CHARS:
                self.store.update_chapter(cid, content=text[:MAX_CHAPTER_CONTENT],
                                          status='done', error='')
                self._log('小说 #%d 第%d章完成: %d 字' % (nid, ch['no'], len(text)))
                self._emit(nid, 'chapter_done', {'chapter_id': cid})
                self._auto_next(nid, params, task.get('account_key') or '')
            else:
                self.store.update_chapter(
                    cid, status='failed',
                    error='豆包返回正文过短(%d 字), 已留任务原文, 可重试' % len(text))
                self._log('小说 #%d 第%d章正文过短(%d 字)' % (nid, ch['no'], len(text)))
                self._emit(nid, 'chapter_failed', {'chapter_id': cid})
                self._stop_auto(nid, '第%d章正文过短, 批量已停' % ch['no'])
        elif status == 'failed':
            self.store.update_chapter(cid, status='failed',
                                      error=str(task.get('error') or '章节任务失败')[:300])
            self._log('小说 #%d 第%d章任务失败: %s' % (nid, ch['no'],
                                                    str(task.get('error') or '')[:120]))
            self._emit(nid, 'chapter_failed', {'chapter_id': cid})
            self._stop_auto(nid, '第%d章生成失败, 批量已停' % ch['no'])
        else:   # canceled
            self.store.update_chapter(cid, status='pending', error='生成已取消')
            self._emit(nid, 'updated')

    def _auto_next(self, novel_id: int, params: dict, account_key: str = ''):
        opts = self.store.options(novel_id)
        if not opts.get('auto_next'):
            return
        nxt = self.store.next_pending_chapter(novel_id)
        if not nxt:
            self._stop_auto(novel_id, None)
            self._log('小说 #%d 批量逐章完成: 全部章节就绪' % novel_id)
            self._emit(novel_id, 'all_done')
            return
        try:
            self.start_chapter(nxt['id'], str(account_key or ''))
        except Exception as e:  # noqa: BLE001 续章失败停链不外溢
            self._stop_auto(novel_id, str(e))
            self._log('小说 #%d 自动续章失败(批量停): %s' % (novel_id, e))

    def _stop_auto(self, novel_id: int, reason):
        opts = self.store.options(novel_id)
        if opts.get('auto_next'):
            opts['auto_next'] = 0
            self.store.update_novel(novel_id, options_json=opts)
        if reason:
            self._log('小说 #%d %s' % (novel_id, reason))
            self._emit(novel_id, 'auto_stopped', {'reason': str(reason)})

    def cancel_auto(self, novel_id: int) -> dict:
        """用户手动停止批量链(生成中的那一章照常收尾, 后续不再续)。"""
        self._stop_auto(novel_id, None)
        return {'ok': True, 'msg': '批量生成已停止(生成中的一章会正常收尾)'}

    # ══════════ 队列终态路由(bridge._on_task_finish 调用) ══════════
    def on_task_finish(self, task: dict, status: str):
        params = self._task_params(task)
        role = str(params.get('novel_role') or '')
        try:
            if role == 'blueprint':
                self._advance_blueprint(task, status)
            elif role == 'chapter':
                self._advance_chapter(task, status)
        except Exception as e:  # noqa: BLE001 编排异常绝不影响队列/桥层
            self._log('小说编排收尾异常(忽略): %s' % e)

    # ══════════ 导出 Word(纯本地 docx) ══════════
    def export_docx(self, novel_id: int) -> dict:
        from . import novel_docx
        nv = self.store.get_novel(novel_id)
        if not nv:
            raise ValueError('小说不存在')
        chs = [c for c in self.store.list_chapters(novel_id)
               if c['status'] == 'done' and (c['content'] or '').strip()]
        if not chs:
            raise ValueError('还没有已完成正文的章节, 先生成章节再导出')
        out_dir = paths.data_dir(os.path.join('downloads', 'novel'))
        os.makedirs(out_dir, exist_ok=True)
        out_path = novel_docx.export(
            out_dir, nv['title'] or ('小说 #%d' % novel_id), nv, chs)
        self._log('小说 #%d 已导出 Word: %s (%d 章)' % (novel_id, out_path, len(chs)))
        return {'ok': True, 'path': out_path, 'chapters': len(chs)}

    # ══════════ 章节正文 → 漫剧剧本文案(出口对接豆包视频) ══════════
    def compose_script_text(self, novel_id: int, chapter_ids=None,
                            max_len: int = 10000) -> dict:
        """选定章节拼接成分镜剧本文案(sb_projects.script_text 同上限 10000 字)。
        chapter_ids 为空 = 全部已完成章节; 超长截断并在返回里说明。"""
        nv = self.store.get_novel(novel_id)
        if not nv:
            raise ValueError('小说不存在')
        chs = self.store.list_chapters(novel_id)
        if chapter_ids:
            want = {int(i) for i in (chapter_ids or [])}
            chs = [c for c in chs if int(c['id']) in want]
        chs = [c for c in chs if (c['content'] or '').strip()]
        if not chs:
            raise ValueError('选中的章节还没有正文, 先生成正文再转漫剧')
        parts, total, truncated = [], 0, False
        for c in chs:
            piece = '第%d章 %s\n%s' % (c['no'], c['title'] or '', c['content'].strip())
            if total + len(piece) > max_len:
                truncated = True
                break
            parts.append(piece)
            total += len(piece)
        return {'ok': True, 'script_text': '\n\n'.join(parts),
                'chapters': len(parts), 'truncated': truncated}

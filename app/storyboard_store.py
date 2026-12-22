# -*- coding: utf-8 -*-
"""分镜工作台存储层(2026-11-18, 竞品分镜工作台协议适配 + 本项目范式融合)。

三个本地表(与任务队列/剧本模式同库 data.db):
- sb_projects  分镜作品(剧本文案来源: 手动粘贴 / 从剧本模式 script_scripts 导入)
- sb_assets    资产库(角色 role / 场景 scene / 道具 prop, 支持挂参考图)
- sb_shots     分镜表(shotNo/景别/时长/机位/描述/视觉提示词/台词/参考/视频产物)

融合点(不是孤岛):
- sb_shots.video_task_id 指向现役豆包视频任务(queue 'video'), 终态回调回写 video_path;
- sb_assets.image_path 可挂剧本模式定妆照等本地图, 发起视频时自动并进参考素材;
- 剪映草稿直写读取 sb_shots 视频 + 台词, 与视频拼接同定位(产物出口)。

@引用协议(竞品同款, test12 @素材 同交互):
- 分镜提示词/描述里用 @名字 引用资产, @上一镜头尾帧 引用前一镜头末帧;
- expand_refs() 发起视频前展开: @名字 → "名字(资产视觉描述)", 资产图片并入参考图;
- 引用合法性: 只认现有资产名(test12 同款 (?![0-9]) 负向断言防 @角色12 误伤)。

产物目录: downloads/storyboard/<作品id>/
  shot_<shotNo>_<taskid>.mp4  每镜头视频     shot_<shotNo>.png  镜头参考图
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time

# ── 输入上限(与剧本模式同量级口径) ──
MAX_TITLE_LEN = 60        # 作品标题
MAX_SCRIPT_LEN = 10000    # 剧本文案
MAX_STYLE_LEN = 200       # 画面风格
MAX_SHOTS = 30            # 单作品分镜上限(15s 成片 1-3s 每镜, 30 已远超需要)
MAX_ASSETS = 60           # 单作品资产上限(角色+场景+道具合计)
MAX_ASSET_NAME = 30
MAX_ASSET_DESC = 400
MAX_ASSET_PROMPT = 600
MAX_SHOT_DESC = 600
MAX_SHOT_PROMPT = 900
MAX_DIALOGUE = 300
MAX_VIDEO_SECONDS = 300   # 分镜视频时长上限(单镜, 内部合成/合并用)
MIN_SHOT_SECONDS = 4      # 单镜视频下限(秒) —— 豆包低于 4 秒不产片
MAX_SHOT_SECONDS = 15     # 单镜视频上限(秒) —— 豆包/Seedance 整条就 15 秒
DEFAULT_SHOT_SECONDS = 15  # 新建/AI 分镜的默认单镜时长(秒)
MAX_VIDEO_REFS = 9        # 豆包视频参考图上限(H3 8 张由桥层再截)
SCRIPT_CONTEXT_MAX = 240  # 逐镜生成时注入的剧情背景长度(剧本正文起头截取)

SIZES = ('特写', '近景', '中景', '全景', '远景', '空镜')
CAMERAS = ('固定', '推镜', '拉镜', '摇镜', '移镜', '跟拍', '手持')
PREV_FRAME_TOKEN = '@上一镜头尾帧'

# 剧集(series): 一个剧集 = 一部连续剧的 N 集, 每集 = 一个 sb_projects 作品。
# 2026-12-11 引入 —— 竞品同款「剧集库 → 剧集 → 集」两级结构; 之前 sb_projects
# 是平表, 做 30 集连续剧时第 12 集没法左右翻集, 生产效率断崖。
DEFAULT_SERIES_ID = 0     # 0 = 未归组(旧作品默认落这里)

# 一部剧的六个阶段(2026-12-22 第二十四批): 剧集工作台里每集/整剧一眼看清
# "卡在哪一步"。竞品靠「剧本总览」那张表隐含表达, 我们直接摆成阶段灯 + 待办。
EP_STAGES = (
    ('script', '剧本'),
    ('shot', '分镜'),
    ('asset', '资产'),
    ('base', '基准图'),
    ('ff', '首帧图'),
    ('video', '视频'),
)


def _episode_progress(ep: dict) -> dict:
    """给一集算六阶段完成情况 + 待办清单(整剧总控用, 纯本地统计不花钱)。"""
    e = dict(ep or {})
    shots = int(e.get('shot_count') or 0)
    assets = int(e.get('asset_count') or 0)
    noimg = int(e.get('asset_noimg') or 0)
    ff = int(e.get('ff_count') or 0)
    done = int(e.get('done_count') or 0)
    has_script = bool(e.get('script_id')) or bool((e.get('script_text') or '').strip())
    flags = {
        'script': has_script,
        'shot': shots > 0,
        'asset': assets > 0,
        'base': assets > 0 and noimg == 0,
        'ff': shots > 0 and ff >= shots,
        'video': shots > 0 and done >= shots,
    }
    stages = []
    cur = 1
    for i, (k, name) in enumerate(EP_STAGES):
        ok = bool(flags.get(k))
        stages.append({'key': k, 'name': name, 'done': ok})
        if ok and cur == i + 1:
            cur = i + 2
    todo = []
    if not has_script:
        todo.append('缺剧本正文')
    if shots <= 0:
        todo.append('还没分镜')
    if assets <= 0:
        todo.append('还没资产')
    elif noimg > 0:
        todo.append('缺基准图 %d 张' % noimg)
    if shots > 0 and ff < shots:
        todo.append('缺首帧图 %d 张' % (shots - ff))
    if shots > 0 and done < shots:
        todo.append('待出片 %d 镜' % (shots - done))
    e['stages'] = stages
    e['ff_count'] = ff
    e['todo'] = todo
    idx = min(cur, len(EP_STAGES)) - 1
    e['stage_no'] = idx + 1
    e['stage_key'] = EP_STAGES[idx][0]
    e['stage_name'] = EP_STAGES[idx][1]
    try:
        grids = json.loads(e.get('options_json') or '{}').get('grids') or []
    except Exception:   # noqa: BLE001 脏 options 当没宫格
        grids = []
    e['grid_count'] = len(grids)
    return e

# ── 提示词方案 slot(2026-12-11) ──
# 竞品同款「提示词方案」机制: 一套方案 = 多个 slot 的提示词, 换题材就整套换。
# 本项目只收"客户端真正会用到"的 slot —— AI 分镜的提示词在服务端(不可本地改),
# 所以这里收的是: 画面风格 / 三类资产基准图模板 / 首帧图前后缀 / 视频提示词前后缀。
PROMPT_SLOTS = (
    ('style', '画面风格', '整片统一的画面风格, 拼进每一镜的提示词'),
    ('role_tpl', '角色基准图模板', '给角色生成基准图时用的模板'),
    ('scene_tpl', '场景基准图模板', '给场景生成基准图时用的模板'),
    ('prop_tpl', '道具基准图模板', '给道具生成基准图时用的模板'),
    ('ff_prefix', '首帧图前缀', '拼在首帧图提示词最前面'),
    ('ff_suffix', '首帧图后缀', '拼在首帧图提示词最后面'),
    ('video_prefix', '视频提示词前缀', '拼在逐镜视频提示词最前面'),
    ('video_suffix', '视频提示词后缀', '拼在逐镜视频提示词最后面'),
)
PROMPT_SLOT_KEYS = tuple(k for k, _l, _d in PROMPT_SLOTS)

# ── 状态机 ──
# 作品: active / (无终态, 直接删)
# 分镜: draft → queued → done / failed(重试回 draft)
SCHEMA = """
CREATE TABLE IF NOT EXISTS sb_projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL DEFAULT '',
    script_id   INTEGER NOT NULL DEFAULT 0,    -- 从剧本模式导入时源剧本 id(可回查)
    script_text TEXT NOT NULL DEFAULT '',
    style       TEXT NOT NULL DEFAULT '',
    ratio       TEXT NOT NULL DEFAULT '9:16',
    black_first INTEGER NOT NULL DEFAULT 0,    -- S1 纯黑屏起手(0=直接开画, 2026-11-20 默认改直接开画)
    options_json TEXT NOT NULL DEFAULT '{}',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sb_assets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'role',  -- role/scene/prop
    name        TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    visual_prompt TEXT NOT NULL DEFAULT '',
    image_path  TEXT NOT NULL DEFAULT '',      -- 参考图(定妆照/场景图), 发起视频并入参考素材
    inherit_src INTEGER NOT NULL DEFAULT 0,   -- 第二十一批: 继承来源作品 id(0=本集原创, >0=沿用同剧集其它集)
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sb_assets ON sb_assets(project_id, kind);
CREATE TABLE IF NOT EXISTS sb_asset_variants (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id    INTEGER NOT NULL,
    name        TEXT NOT NULL DEFAULT '',      -- 形态名(如 西装 / 婚纱 / 战斗装)
    shot_from   INTEGER NOT NULL DEFAULT 0,    -- 适用镜号起(S 号的数字, 0=不限)
    shot_to     INTEGER NOT NULL DEFAULT 0,    -- 适用镜号止(0=不限)
    visual_prompt TEXT NOT NULL DEFAULT '',    -- 该形态的外貌描述(拼进提示词)
    image_path  TEXT NOT NULL DEFAULT '',      -- 该形态的基准图
    identity_ref TEXT NOT NULL DEFAULT '',     -- 锁身份参考图路径(形态1的图 → 形态2 复用)
    img_task_id INTEGER NOT NULL DEFAULT 0,    -- 基准图在途任务 id
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sb_variants ON sb_asset_variants(asset_id);
CREATE TABLE IF NOT EXISTS sb_prompt_profiles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',
    builtin     INTEGER NOT NULL DEFAULT 0,    -- 1=内置方案(不可删)
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sb_prompt_slots (
    profile_id  INTEGER NOT NULL,
    slot        TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (profile_id, slot)
);
CREATE TABLE IF NOT EXISTS sb_series (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sb_series ON sb_series(name);
CREATE TABLE IF NOT EXISTS sb_series_orch (
    series_id INTEGER PRIMARY KEY,
    state_json TEXT NOT NULL DEFAULT '{}',   -- 整部剧一键全流程的运行态(可跨重启看进度)
    updated_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sb_shots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL,
    shot_no     TEXT NOT NULL DEFAULT '',      -- S1/S2/...(AI 生成或重排)
    size        TEXT NOT NULL DEFAULT '中景',
    duration    REAL NOT NULL DEFAULT 8,   -- 单镜时长(秒) 4~15, 低于 4 秒豆包不产片
    camera      TEXT NOT NULL DEFAULT '固定',
    description TEXT NOT NULL DEFAULT '',
    visual_prompt TEXT NOT NULL DEFAULT '',
    dialogue    TEXT NOT NULL DEFAULT '',      -- 台词|角色|内容|情绪
    refs_json   TEXT NOT NULL DEFAULT '[]',    -- 手动加挂的参考图路径
    assets_json TEXT NOT NULL DEFAULT '[]',    -- 第二十三批: 本镜挂接的资产名(角色/场景/道具)
    video_task_id INTEGER NOT NULL DEFAULT 0,
    video_path  TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'draft', -- draft/queued/done/failed
    error       TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sb_shots ON sb_shots(project_id, id);
"""


def _now() -> int:
    return int(time.time())



# ── 本地工具(宫格合成/资产图用) ────────────────────────────────
def _app_root() -> str:
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def downloads_dir() -> str:
    """下载目录(与 app.paths 同源, 这里做薄封装避免循环导入)。"""
    try:
        from . import paths
        return paths.downloads_dir()
    except Exception:  # noqa: BLE001 单文件跑时兜底
        return os.path.join(os.path.expanduser('~'), 'Downloads')


def locate_ffmpeg() -> str:
    """内置 ffmpeg 绝对路径(安装目录 → _MEIPASS → PATH)。"""
    names = ('ffmpeg.exe', 'ffmpeg')
    out = []
    override = os.environ.get('DOUBAO_FFMPEG', '').strip()
    if override:
        out.append(override if os.path.isfile(override)
                   else os.path.join(override, names[0]))
    root = _app_root()
    out.append(os.path.join(root, 'ffmpeg', names[0]))
    out.append(os.path.join(root, 'ffmpeg', names[1]))
    if getattr(sys, 'frozen', False):
        base = getattr(sys, '_MEIPASS', '')
        if base:
            out.append(os.path.join(base, 'ffmpeg', names[0]))
    for p in out:
        if p and os.path.isfile(p):
            return p
    return shutil.which('ffmpeg') or ''


def _run_ffmpeg(args, timeout: int = 300) -> int:
    """跑一条 ffmpeg 命令, 返回退出码(-1=起不来)。"""
    try:
        p = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE,
                             stdin=subprocess.DEVNULL)
        _out, err = p.communicate(timeout=timeout)
        if p.returncode != 0:
            print('[sb] ffmpeg 失败: %s'
                  % err.decode('utf-8', 'ignore')[-200:].strip(), flush=True)
        return p.returncode
    except subprocess.TimeoutExpired:
        try:
            p.kill()
        except Exception:  # noqa: BLE001
            pass
        return -9
    except Exception as e:  # noqa: BLE001
        print('[sb] ffmpeg 起不来: %s' % e, flush=True)
        return -1


# ── @引用解析(test12 sanitizePromptRefs 同款负向断言: @角色12 不吞掉数字) ──
# 2026-11-29: 分隔符集与客户端体检正则( ui/app.js SB_REF_RX / sbPreflightAll)完全一致 ——
# 原来两边排除的符号不同(客户端多排除 : ( ) " ' 等), 同一段文本在"体检"和"实际展开"
# 两处判定不一致 → 体检误报「@引用找不到对应资产」而实际展开又是好的。
_REF_SPLIT = re.compile(
    r'(@[^@\s,，。;；!！?？、:："\'()（）]{1,%d})(?![0-9])' % MAX_ASSET_NAME)

# 占位词形式: 模型爱把协议示例词("@角色名: 林烟然")照抄 —— 通用 token 正则在
# 冒号处就截断, 只剩 "@角色名", 体检/展开都查不到资产。必须先整体吃掉
# 「@占位词 + 冒号 + 名字」再按已知资产名还原(与服务端 StoryboardAi 同口径)。
_REF_PLACEHOLDER = re.compile(
    r'@(角色名|场景名|道具名|资产名|人物名|地点名)\s*[:：]?\s*'
    r'([^\s,，。;；!！?？、:："\'()（）]{1,%d})' % MAX_ASSET_NAME)


def _normalize_placeholders(text: str, assets: dict) -> str:
    """占位词形式归一(与服务端 StoryboardAi::normalizeRefs / 客户端体检同口径):
    模型爱把协议示例词("@角色名: 林烟然")照抄 —— 通用 token 正则在冒号处截断,
    只剩 "@角色名", 体检/展开都查不到资产。先整体吃掉「@占位词 + 冒号 + 名字」,
    按已知资产名还原成 "@真实名"; 查不到就退化成普通文字(不留坏引用)。"""
    if not text or '@' not in text:
        return text

    def _ph(m):
        rest = m.group(2)
        hit = _match_asset_prefix(rest, assets)
        if hit:
            a, tail = hit
            return '@' + a['name'] + tail
        return rest

    return _REF_PLACEHOLDER.sub(_ph, text)


def _match_asset_prefix(name: str, assets: dict):
    """token 里的资产名按最长前缀匹配真实资产(模型常写 "@林烟然拿着伞")。
    返回 (资产 dict, 余下普通文字) 或 None。"""
    best = None
    for aname, a in assets.items():
        if aname and name.startswith(aname) and (best is None or len(aname) > len(best[0])):
            best = (aname, a)
    if not best:
        return None
    aname, a = best
    return a, name[len(aname):]


class StoryboardStore:
    """分镜工作台本地存储。sqlite 连接每次现开(与队列/剧本存储同范式)。"""

    def __init__(self, db_file: str, log_fn=None):
        self._db_file = db_file
        self._log = log_fn or (lambda *a, **k: None)
        self._migrate()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db_file, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def _migrate(self):
        with self._conn() as c:
            c.executescript(SCHEMA)
            # 2026-12-11(资产形态变体): 变体基准图异步任务 id
            try:
                c.execute("ALTER TABLE sb_asset_variants ADD COLUMN img_task_id"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-12-11(剧集两级结构): 作品挂到剧集下, 旧作品 series_id=0(未归组)
            try:
                c.execute("ALTER TABLE sb_projects ADD COLUMN series_id"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-11-19(短剧/漫剧菜单): source 标记作品来源(''=手动/'manga'=漫剧入口
            # 创建), 漫剧页列表按此过滤; 旧库幂等补列
            try:
                c.execute("ALTER TABLE sb_projects ADD COLUMN source TEXT"
                          " NOT NULL DEFAULT ''")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-11-26(逐镜首帧图两段式): 先出静态首帧图确认形象再烧视频额度
            try:
                c.execute("ALTER TABLE sb_shots ADD COLUMN first_frame TEXT"
                          " NOT NULL DEFAULT ''")
            except Exception:  # noqa: BLE001 列已存在
                pass
            try:
                c.execute("ALTER TABLE sb_shots ADD COLUMN ff_task_id"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-12-08(资产基准图异步队列): 记录在途任务 id, 防重复入队,
            # 终态按 task_id 匹配回写(与首帧图 ff_task_id 同款防竞态)
            try:
                c.execute("ALTER TABLE sb_assets ADD COLUMN img_task_id"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-12-22(第二十三批·资产↔分镜结构化挂接): 本镜挂接的资产名清单。
            # 以前只靠提示词里的 @名字 —— AI 一漏写, 该镜就挂不上角色基准图,
            # 同一角色跨镜换脸(整剧人物不统一的根因之一)。
            try:
                c.execute("ALTER TABLE sb_shots ADD COLUMN assets_json"
                          " TEXT NOT NULL DEFAULT '[]'")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-12-22(第二十一批·整剧贯穿): 资产继承来源作品 id
            # (0=本集原创; >0=沿用同剧集其它集那份 → 跨集同一个人/同一个场景/同一件道具)
            try:
                c.execute("ALTER TABLE sb_assets ADD COLUMN inherit_src"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-11-29: 修复历史脏数据 —— AI 分镜留下的 2 秒碎镜
            # (豆包单镜物理出片 15 秒, 2 秒的镜模型只会把内容硬塞前 2 秒、后面呆板)。
            # 未生成视频的镜直接纠正到 15 秒; 已生成视频的镜不动(已有成片)。
            try:
                # 只改"从未出过片"的镜: 有 video_path 的镜已经出片, 改它会让
                # 成片(15 秒)与分镜标称(2 秒)对不上。原条件里的 status='draft'
                # 会误伤"出过片又退回草稿"的镜 —— 去掉, 只看 video_path。
                c.execute("UPDATE sb_shots SET duration=? WHERE duration < ?"
                          " AND (video_path IS NULL OR video_path='')",
                          (float(DEFAULT_SHOT_SECONDS), float(MIN_SHOT_SECONDS)))
            except Exception:  # noqa: BLE001 老库无该列
                pass

    # ══════════ 资产形态变体 CRUD(2026-12-11) ══════════
    # 一个角色在连续剧里会换装: 第 1-12 镜西装 / 第 13-24 镜婚纱。
    # 变体 = 该角色在某个镜段下的另一种形象, 各自有基准图和描述;
    # 形态2+ 可以把形态1的图作为"锁身份"参考图, 保证脸还是那张脸。
    def get_variant(self, variant_id) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_asset_variants WHERE id=?',
                            (int(variant_id or 0),)).fetchone()
        return dict(row) if row else {}

    def list_variants(self, asset_id) -> list:
        with self._conn() as c:
            rows = c.execute('SELECT * FROM sb_asset_variants WHERE asset_id=?'
                             ' ORDER BY id', (int(asset_id or 0),)).fetchall()
            return [dict(r) for r in rows]

    def list_project_variants(self, project_id) -> list:
        """作品下全部资产的变体(前端一次拉完, 避免 N+1 查询)。"""
        with self._conn() as c:
            rows = c.execute(
                'SELECT v.* FROM sb_asset_variants v'
                ' JOIN sb_assets a ON a.id=v.asset_id'
                ' WHERE a.project_id=? ORDER BY v.asset_id, v.id',
                (int(project_id or 0),)).fetchall()
            return [dict(r) for r in rows]

    def add_variant(self, asset_id, name, shot_from=0, shot_to=0,
                    visual_prompt='', image_path='', identity_ref='') -> int:
        aid = int(asset_id or 0)
        if not aid:
            raise ValueError('资产不存在')
        nm = (name or '').strip()[:MAX_ASSET_NAME]
        if not nm:
            raise ValueError('形态名不能为空')
        with self._conn() as c:
            if not c.execute('SELECT 1 FROM sb_assets WHERE id=?', (aid,)).fetchone():
                raise ValueError('资产不存在, 不能挂形态')
        lo = max(0, int(shot_from or 0))
        hi = max(0, int(shot_to or 0))
        if lo and hi and lo > hi:      # 区间反了 → 规整, 否则永远匹配不到
            lo, hi = hi, lo
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO sb_asset_variants(asset_id, name, shot_from, shot_to,'
                ' visual_prompt, image_path, identity_ref, img_task_id,'
                ' created_at, updated_at)'
                ' VALUES(?,?,?,?,?,?,?,0,?,?)',
                (aid, nm, lo, hi,
                 (visual_prompt or '')[:MAX_ASSET_PROMPT], str(image_path or ''),
                 str(identity_ref or ''), now, now))
            return int(cur.lastrowid)

    def mark_variant_img_queued(self, variant_id, task_id: int) -> None:
        with self._conn() as c:
            c.execute('UPDATE sb_asset_variants SET img_task_id=?, updated_at=? WHERE id=?',
                      (int(task_id or 0), _now(), int(variant_id or 0)))

    def settle_variant_image(self, variant_id, task_id: int, status: str,
                             task: dict) -> bool:
        """形态基准图任务终态 → 回写 image_path。img_task_id 不匹配按迟到收尾忽略。"""
        vid = int(variant_id or 0)
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_asset_variants WHERE id=?', (vid,)).fetchone()
            var = dict(row) if row else {}
        if not var or int(var.get('img_task_id') or 0) != int(task_id):
            return False
        with self._conn() as c:
            c.execute('UPDATE sb_asset_variants SET img_task_id=0, updated_at=? WHERE id=?',
                      (_now(), vid))
        if status != 'done':
            if status == 'failed':
                self._log('形态 %s 基准图生成失败: %s'
                          % (var.get('name'), str(task.get('error') or '')[:120]))
            return True
        try:
            result = json.loads(task.get('result') or '{}')
        except Exception:   # noqa: BLE001
            result = {}
        files = [str(p) for p in (result.get('files') or []) if str(p)]
        if not (files and os.path.isfile(files[0])):
            self._log('形态 %s 基准图任务完成但产物缺失' % var.get('name'))
            return True
        src = files[0]
        dst = os.path.join(os.path.dirname(src),
                           'sb_variant_%s_%d%s' % (
                               re.sub(r'[^A-Za-z0-9_-]', '', str(vid) or 'x'),
                               int(time.time()), os.path.splitext(src)[1] or '.png'))
        try:
            os.replace(src, dst)
        except OSError as e:
            self._log('形态 %s 基准图归位失败: %s' % (var.get('name'), e))
            return True
        with self._conn() as c:
            c.execute('UPDATE sb_asset_variants SET image_path=?, updated_at=? WHERE id=?',
                      (dst, _now(), vid))
        return True

    def update_variant(self, variant_id, **fields) -> None:
        allow = ('name', 'shot_from', 'shot_to', 'visual_prompt',
                 'image_path', 'identity_ref')
        sets = {}
        for k, v in fields.items():
            if k not in allow or v is None:
                continue
            if k == 'name':
                v = str(v).strip()[:MAX_ASSET_NAME]
                if not v:
                    raise ValueError('形态名不能为空')
            elif k in ('shot_from', 'shot_to'):
                v = max(0, int(v or 0))
            elif k == 'visual_prompt':
                v = str(v)[:MAX_ASSET_PROMPT]
            else:
                v = str(v)
            sets[k] = v
        if not sets:
            return
        sets['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in sets)
        with self._conn() as c:
            c.execute('UPDATE sb_asset_variants SET %s WHERE id=?' % cols,
                      tuple(sets.values()) + (int(variant_id or 0),))

    def delete_variant(self, variant_id) -> None:
        with self._conn() as c:
            c.execute('DELETE FROM sb_asset_variants WHERE id=?',
                      (int(variant_id or 0),))

    def pick_variant(self, variants: list, shot_no) -> dict:
        """按镜号挑形态: 镜号落在 [shot_from, shot_to] 区间内且区间非空则命中;
        shot_from/shot_to 为 0 表示不限。多个命中取镜号区间最窄的(最具体优先)。"""
        try:
            n = int(str(shot_no or '').lstrip('Ss') or 0)
        except Exception:  # noqa: BLE001
            n = 0
        if not n:
            return {}
        best = None
        for v in variants or []:
            lo, hi = int(v.get('shot_from') or 0), int(v.get('shot_to') or 0)
            # lo=hi=0 表示"全部镜次"(UI 上就是这么标的)→ 命中, 但优先级最低
            # (下面 width 给 10**6, 具体区间的形态永远优先)
            if (lo and n < lo) or (hi and n > hi):
                continue
            width = (hi - lo) if (lo and hi) else 10 ** 6
            if best is None or width < best[0]:
                best = (width, v)
        return best[1] if best else {}

    # ══════════ 提示词方案 CRUD(2026-12-11) ══════════
    def list_prompt_profiles(self) -> list:
        """全部方案 + 每个方案的 slot 正文(一次查完, 前端不 N+1)。"""
        with self._conn() as c:
            profs = c.execute('SELECT * FROM sb_prompt_profiles ORDER BY builtin DESC, id'
                              ).fetchall()
            slots = c.execute('SELECT profile_id, slot, body FROM sb_prompt_slots'
                              ).fetchall()
        by = {}
        for r in slots:
            by.setdefault(int(r['profile_id']), {})[r['slot']] = r['body']
        out = []
        for p in profs:
            d = dict(p)
            d['slots'] = {k: by.get(int(p['id']), {}).get(k, '') for k in PROMPT_SLOT_KEYS}
            out.append(d)
        return out

    def get_prompt_profile(self, profile_id) -> dict:
        for p in self.list_prompt_profiles():
            if int(p['id']) == int(profile_id or 0):
                return p
        return {}

    def create_prompt_profile(self, name: str, slots: dict = None,
                              builtin: int = 0) -> int:
        nm = (name or '').strip()[:MAX_TITLE_LEN]
        if not nm:
            raise ValueError('方案名不能为空')
        now = _now()
        with self._conn() as c:
            cur = c.execute('INSERT INTO sb_prompt_profiles(name, builtin,'
                            ' created_at, updated_at) VALUES(?,?,?,?)',
                            (nm, 1 if builtin else 0, now, now))
            pid = int(cur.lastrowid)
            for k in PROMPT_SLOT_KEYS:
                body = str((slots or {}).get(k) or '')
                if body:
                    c.execute('INSERT OR REPLACE INTO sb_prompt_slots'
                              '(profile_id, slot, body) VALUES(?,?,?)', (pid, k, body))
        return pid

    def save_prompt_profile(self, profile_id, name=None, slots=None) -> dict:
        pid = int(profile_id or 0)
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_prompt_profiles WHERE id=?', (pid,)).fetchone()
            if not row:
                raise ValueError('方案不存在')
            if int(row['builtin'] or 0):
                raise ValueError('内置方案不可修改')
            if name is not None:
                nm = str(name).strip()[:MAX_TITLE_LEN]
                if not nm:
                    raise ValueError('方案名不能为空')
                c.execute('UPDATE sb_prompt_profiles SET name=?, updated_at=? WHERE id=?',
                          (nm, _now(), pid))
            if slots is not None:
                for k in PROMPT_SLOT_KEYS:
                    if k in slots:
                        c.execute('INSERT OR REPLACE INTO sb_prompt_slots'
                                  '(profile_id, slot, body) VALUES(?,?,?)',
                                  (pid, k, str(slots.get(k) or '')[:MAX_ASSET_PROMPT * 3]))
            c.execute('UPDATE sb_prompt_profiles SET updated_at=? WHERE id=?', (_now(), pid))
        return self.get_prompt_profile(pid)

    def delete_prompt_profile(self, profile_id) -> dict:
        pid = int(profile_id or 0)
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_prompt_profiles WHERE id=?', (pid,)).fetchone()
            if not row:
                return {'ok': False, 'msg': '方案不存在'}
            if int(row['builtin'] or 0):
                return {'ok': False, 'msg': '内置方案不可删除'}
            c.execute('DELETE FROM sb_prompt_slots WHERE profile_id=?', (pid,))
            c.execute('DELETE FROM sb_prompt_profiles WHERE id=?', (pid,))
        return {'ok': True}

    def apply_prompt_profile(self, project_id, profile_id) -> dict:
        """把方案落到作品(options_json.prompts): 风格写回 sb_projects.style,
        其余 slot 存进 options_json, 供出图/首帧/视频组装时读取。"""
        prof = self.get_prompt_profile(profile_id)
        if not prof:
            return {'ok': False, 'msg': '方案不存在'}
        pid = int(project_id or 0)
        slots = prof.get('slots') or {}
        cur = self.get_options(pid) or {}
        prompts = dict(cur.get('prompts') or {})
        for k in PROMPT_SLOT_KEYS:
            if k in slots:
                prompts[k] = slots[k]
        prompts['profile_id'] = int(prof['id'])
        prompts['profile_name'] = prof.get('name') or ''
        # 只写 prompts 这一个键: 整份 options 读改写会把编排器并发写进去的
        # orch(stage/attempts) 用旧值盖回去, 重启后可能接管一个已结束的作业。
        self.set_options(pid, prompts=prompts)
        style = str(slots.get('style') or '').strip()
        if style:
            self.update_project(pid, style=style)
        return {'ok': True, 'msg': '已应用方案「%s」' % (prof.get('name') or ''),
                'data': {'profile_id': int(prof['id']), 'prompts': prompts}}

    def project_prompts(self, project_id) -> dict:
        """作品当前生效的提示词 slot(出图/首帧/视频组装时读)。"""
        cur = self.get_options(int(project_id or 0)) or {}
        p = cur.get('prompts') or {}
        return {k: str(p.get(k) or '') for k in PROMPT_SLOT_KEYS}

    # ══════════ 四宫格分镜图(2026-12-11) ══════════
    # 竞品做法: 每段生成一张 2x2 宫格图(四格 = 四个关键镜头), 发视频时当参考图
    # ("图1是宫格分镜图")。本移植改成**本地合成**: 把已出的首帧图按 4 张一组
    # 用 ffmpeg 拼成 2x2 宫格, 零算力零等待, 效果同款(还能当分镜总览图给人看)。
    GRID_SIZE = 4          # 每宫格 4 格(2x2)

    def project_grids(self, project_id) -> list:
        cur = self.get_options(int(project_id or 0)) or {}
        return list(cur.get('grids') or [])

    def compose_grids(self, project_id, ffmpeg: str = '',
                      group_size: int = 0) -> dict:
        """把有首帧图的镜按 group_size 张一组拼成 2x2 宫格图(存 downloads/storyboard/<pid>/)。

        返回 {'ok', 'grids':[{no, path, shots:[shot_no...]}], 'msg'}。
        """
        pid = int(project_id or 0)
        g = int(group_size or self.GRID_SIZE)
        if g != 4:
            return {'ok': False, 'msg': '宫格只支持 2x2(四格)'}
        shots = self.list_shots(pid)
        usable = [s for s in shots
                  if str(s.get('first_frame') or '').strip()
                  and os.path.isfile(str(s.get('first_frame') or ''))]
        if not usable:
            return {'ok': False, 'msg': '还没有首帧图, 先点「一键首帧」出图后再拼宫格'}
        if len(usable) < 4:
            return {'ok': False, 'msg': '首帧图不足 4 张(现有 %d 张), 拼不出宫格'
                    % len(usable)}
        if not ffmpeg:
            return {'ok': False, 'msg': '缺少 ffmpeg, 无法合成宫格'}
        out_dir = os.path.join(downloads_dir(), "storyboard", str(pid))
        os.makedirs(out_dir, exist_ok=True)
        grids = []
        for gi in range(0, len(usable) - 3, g):
            grp = usable[gi:gi + g]
            out = os.path.join(out_dir, 'grid_%02d.png' % (len(grids) + 1))
            args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin']
            for s in grp:
                args += ['-i', str(s.get('first_frame'))]
            # 2x2: 上排 0/1 下排 2/3
            fc = ('[0:v]scale=540:960:force_original_aspect_ratio=decrease,'
                  'pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1[a];'
                  '[1:v]scale=540:960:force_original_aspect_ratio=decrease,'
                  'pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1[b];'
                  '[2:v]scale=540:960:force_original_aspect_ratio=decrease,'
                  'pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1[c];'
                  '[3:v]scale=540:960:force_original_aspect_ratio=decrease,'
                  'pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1[d];'
                  '[a][b]hstack[t];[c][d]hstack[u];[t][u]vstack[o]')
            args += ['-filter_complex', fc, '-map', '[o]', '-frames:v', '1', out]
            rc = _run_ffmpeg(args)
            if rc != 0:
                continue
            grids.append({'no': len(grids) + 1, 'path': out,
                          'shots': [str(s.get('shot_no') or '') for s in grp],
                          'shot_ids': [int(s.get('id') or 0) for s in grp]})
        if not grids:
            return {'ok': False, 'msg': '宫格合成失败'}
        self.set_options(pid, grids=grids)   # 只写这一个键(见 apply_prompt_profile 的说明)
        return {'ok': True, 'grids': grids,
                'msg': '已合成 %d 张宫格图(每张含 4 个分镜)' % len(grids)}

    def grid_for_shot(self, project_id, shot_id) -> dict:
        """某镜所属宫格(该镜在宫格里的组)。"""
        sid = int(shot_id or 0)
        for g in self.project_grids(project_id):
            if sid in (g.get('shot_ids') or []):
                return g
        return {}

    # ══════════ 剧集 CRUD(2026-12-11) ══════════
    def create_series(self, name: str) -> int:
        nm = (name or '').strip()[:MAX_TITLE_LEN]
        if not nm:
            raise ValueError('剧集名不能为空')
        now = _now()
        with self._conn() as c:
            cur = c.execute('INSERT INTO sb_series(name, created_at, updated_at)'
                            ' VALUES(?,?,?)', (nm, now, now))
            return int(cur.lastrowid)

    def rename_series(self, series_id, name: str) -> dict:
        nm = (name or '').strip()[:MAX_TITLE_LEN]
        if not nm:
            raise ValueError('剧集名不能为空')
        with self._conn() as c:
            c.execute('UPDATE sb_series SET name=?, updated_at=? WHERE id=?',
                      (nm, _now(), int(series_id or 0)))
        return {'ok': True, 'id': int(series_id or 0), 'name': nm}

    def delete_series(self, series_id) -> dict:
        """删剧集只解绑作品(作品本身留着, 归到「未归组」), 不误伤成片。"""
        sid = int(series_id or 0)
        if not sid:
            return {'ok': False, 'msg': '剧集不存在'}
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM sb_projects WHERE series_id=?',
                          (sid,)).fetchone()[0]
            c.execute('UPDATE sb_projects SET series_id=0, updated_at=? WHERE series_id=?',
                      (_now(), sid))
            c.execute('DELETE FROM sb_series WHERE id=?', (sid,))
        return {'ok': True, 'released': int(n)}

    def series_overview(self) -> list:
        """剧集总览(2026-12-22 第二十三批): 每个剧集一行的汇总 + 各集明细。

        竞品同款「剧集库」: 一部剧 = 一个剧集, 剧集里放多集, 资产在剧集内复用。
        我们以前剧集只是个筛选标签, 没有总览 —— 客户做一部剧时看不到全貌,
        也不知道「第几集还差什么」。这里把 集/镜/成片/资产/缺图 一次算清。
        """
        with self._conn() as c:
            series = [dict(r) for r in c.execute(
                'SELECT * FROM sb_series ORDER BY updated_at DESC, id DESC').fetchall()]
            projs = [dict(r) for r in c.execute(
                'SELECT p.id, p.title, p.script_id, p.series_id, p.created_at,'
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id) AS shot_count,'
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id'
                "   AND s.status='done') AS done_count,"
                ' (SELECT COUNT(*) FROM sb_assets a WHERE a.project_id=p.id) AS asset_count,'
                ' (SELECT COUNT(*) FROM sb_assets a WHERE a.project_id=p.id'
                "   AND (a.image_path IS NULL OR a.image_path='')) AS asset_noimg,"
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id'
                "   AND s.first_frame IS NOT NULL AND s.first_frame<>'') AS ff_count,"
                ' p.script_text, p.options_json'
                ' FROM sb_projects p ORDER BY p.id ASC').fetchall()]
        by_sid = {}
        for p in projs:
            p = _episode_progress(p)
            by_sid.setdefault(int(p.get('series_id') or 0), []).append(p)

        def _sum(eps):
            return {
                'work_count': len(eps),
                'shot_count': sum(int(e.get('shot_count') or 0) for e in eps),
                'done_count': sum(int(e.get('done_count') or 0) for e in eps),
                'asset_count': sum(int(e.get('asset_count') or 0) for e in eps),
                'asset_noimg': sum(int(e.get('asset_noimg') or 0) for e in eps),
            }

        out = []
        for sr in series:
            eps = by_sid.get(int(sr['id']), [])
            row = {'id': int(sr['id']), 'name': str(sr.get('name') or ''),
                   'created_at': int(sr.get('created_at') or 0),
                   'updated_at': int(sr.get('updated_at') or 0)}
            row.update(_sum(eps))
            row['episodes'] = eps
            out.append(row)
        # 未归组的作品也摆出来(客户可能还没建剧集, 别让作品"消失")
        loose = by_sid.get(0, [])
        if loose:
            row = {'id': 0, 'name': '未归组', 'created_at': 0, 'updated_at': 0}
            row.update(_sum(loose))
            row['episodes'] = loose
            out.append(row)
        return out

    def series_videos(self, series_id) -> dict:
        """整剧成片(2026-12-22 第二十五批): 按集序收集各集已出片的分镜视频。

        一部剧的交付物 = 各集分镜视频按集序拼成的一条 mp4(纯本地 ffmpeg, 不耗算力)。
        没出片的镜跳过(不做占位), 缺图的集在结果里标出来, 界面能说清"少了几集"。
        """
        sid = int(series_id or 0)
        rows = []
        with self._conn() as c:
            projs = [dict(r) for r in c.execute(
                'SELECT id, title FROM sb_projects WHERE series_id=? ORDER BY id ASC',
                (sid,)).fetchall()]
            for p in projs:
                shots = [dict(r) for r in c.execute(
                    'SELECT id, shot_no, video_path, status FROM sb_shots'
                    ' WHERE project_id=? ORDER BY id ASC',
                    (int(p.get('id') or 0),)).fetchall()]
                vids = []
                for s in shots:
                    vp = str(s.get('video_path') or '')
                    if s.get('status') == 'done' and vp and os.path.isfile(vp):
                        vids.append(vp)
                rows.append({'id': int(p.get('id') or 0),
                             'title': str(p.get('title') or ''),
                             'shot_count': len(shots),
                             'done': len(vids),
                             'videos': vids})
        return {'series_id': sid, 'episodes': rows,
                'total': sum(len(r['videos']) for r in rows),
                'ready_eps': sum(1 for r in rows if r['videos']),
                'missing_eps': sum(1 for r in rows if not r['videos'])}

    def series_episode_projects(self, series_id) -> list:
        """整剧一键全流程用: 按集序列出这个剧集下的作品(每集的镜数/已出片数)。"""
        sid = int(series_id or 0)
        with self._conn() as c:
            rows = [dict(r) for r in c.execute(
                'SELECT p.id, p.title, p.script_id, p.series_id,'
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id) AS shot_count,'
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id'
                "   AND s.status='done') AS done_count"
                ' FROM sb_projects p WHERE p.series_id=? ORDER BY p.id ASC',
                (sid,)).fetchall()]
        return rows

    def save_series_orch(self, series_id, state: dict) -> bool:
        """整部剧编排运行态落库(客户端退出后还能看到上次跑到哪)。"""
        with self._conn() as c:
            c.execute('INSERT OR REPLACE INTO sb_series_orch(series_id, state_json, updated_at)'
                      ' VALUES(?,?,?)',
                      (int(series_id or 0),
                       json.dumps(state or {}, ensure_ascii=False), _now()))
        return True

    def load_series_orch(self, series_id) -> str:
        with self._conn() as c:
            row = c.execute('SELECT state_json FROM sb_series_orch WHERE series_id=?',
                            (int(series_id or 0),)).fetchone()
        return str(row['state_json']) if row else ''

    def list_series(self) -> list:
        """剧集列表 + 每集下的作品数(剧集库网格用)。"""
        with self._conn() as c:
            rows = c.execute(
                'SELECT s.*, (SELECT COUNT(*) FROM sb_projects p WHERE p.series_id=s.id)'
                ' AS work_count FROM sb_series s ORDER BY s.updated_at DESC, s.id DESC'
            ).fetchall()
            return [dict(r) for r in rows]

    def get_series(self, series_id) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_series WHERE id=?',
                            (int(series_id or 0),)).fetchone()
        return dict(row) if row else {}

    # ══════════ 作品 CRUD ══════════
    def create_project(self, title, script_text, style='', ratio='9:16',
                       black_first=True, script_id=0, source='',
                       series_id=0) -> int:
        now = _now()
        with self._conn() as c:
            cur = c.execute(
                'INSERT INTO sb_projects(title, script_id, script_text, style, ratio,'
                ' black_first, source, series_id, created_at, updated_at)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?)',
                ((title or '未命名作品')[:MAX_TITLE_LEN], int(script_id or 0),
                 (script_text or '')[:MAX_SCRIPT_LEN], (style or '')[:MAX_STYLE_LEN],
                 '16:9' if ratio == '16:9' else '9:16', 1 if black_first else 0,
                 (source or '')[:20], int(series_id or 0), now, now))
            return cur.lastrowid

    def get_project(self, project_id):
        with self._conn() as c:
            return dict(c.execute('SELECT * FROM sb_projects WHERE id=?',
                                  (project_id,)).fetchone() or {})

    def list_projects(self, limit: int = 50, source: str = '',
                      series_id: int = -1) -> list:
        with self._conn() as c:
            # source='manga' 过滤漫剧入口创建的作品; 其它值(含 '')不过滤
            where, args = '', []
            if source == 'manga':
                where, args = " WHERE p.source='manga'", []
            # series_id >= 0 时按剧集过滤; -1 = 不按剧集过滤(全量)
            if series_id >= 0:
                where = (where + ' AND ' if where else ' WHERE ') + 'p.series_id=?'
                args.append(int(series_id))
            rows = c.execute(
                'SELECT p.*, '
                ' (SELECT COUNT(*) FROM sb_shots s WHERE s.project_id=p.id) AS shot_count,'
                ' (SELECT COUNT(*) FROM sb_shots s2 WHERE s2.project_id=p.id'
                "   AND s2.status='done') AS done_count"
                ' FROM sb_projects p%s ORDER BY p.id DESC LIMIT ?' % where,
                tuple(args) + (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def update_project(self, project_id, **fields):
        allow = ('title', 'script_text', 'style', 'ratio', 'black_first', 'script_id',
                 'series_id')
        sets = {}
        for k, v in fields.items():
            if k not in allow or v is None:
                continue
            if k == 'title':
                v = str(v)[:MAX_TITLE_LEN]
            elif k == 'script_text':
                v = str(v)[:MAX_SCRIPT_LEN]
            elif k == 'style':
                v = str(v)[:MAX_STYLE_LEN]
            elif k == 'ratio':
                v = '16:9' if v == '16:9' else '9:16'
            elif k == 'black_first':
                v = 1 if v else 0
            elif k == 'series_id':
                v = max(0, int(v or 0))
            sets[k] = v
        if not sets:
            return
        sets['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in sets)
        with self._conn() as c:
            c.execute('UPDATE sb_projects SET %s WHERE id=?' % cols,
                      tuple(sets.values()) + (project_id,))

    def get_options(self, project_id) -> dict:
        """作品级 options_json 读取(一键成片编排器状态落这里)。"""
        with self._conn() as c:
            row = c.execute('SELECT options_json FROM sb_projects WHERE id=?',
                            (project_id,)).fetchone()
        try:
            return json.loads(row[0] if row else '{}') or {}
        except Exception:   # noqa: BLE001 损坏按空
            return {}

    def set_options(self, project_id, **kv) -> None:
        """作品级 options_json 合并写(None 值剔除)。"""
        cur = self.get_options(project_id)
        cur.update({k: v for k, v in kv.items() if v is not None})
        with self._conn() as c:
            c.execute('UPDATE sb_projects SET options_json=?, updated_at=? WHERE id=?',
                      (json.dumps(cur, ensure_ascii=False), _now(), project_id))

    def delete_project(self, project_id) -> int:
        """删作品连带资产/分镜; 返回删除的分镜数。产物目录由调用方清理。"""
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM sb_shots WHERE project_id=?',
                          (project_id,)).fetchone()[0]
            c.execute('DELETE FROM sb_shots WHERE project_id=?', (project_id,))
            # 形态挂资产下, 资产一起删(否则留孤儿行)
            c.execute('DELETE FROM sb_asset_variants WHERE asset_id IN'
                      ' (SELECT id FROM sb_assets WHERE project_id=?)', (project_id,))
            c.execute('DELETE FROM sb_assets WHERE project_id=?', (project_id,))
            c.execute('DELETE FROM sb_projects WHERE id=?', (project_id,))
            return int(n)

    def project_dir(self, downloads_root: str, project_id: int) -> str:
        d = os.path.join(downloads_root, 'storyboard', str(project_id))
        os.makedirs(d, exist_ok=True)
        return d

    # ══════════ 资产库 CRUD ══════════
    def get_asset(self, asset_id) -> dict:
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_assets WHERE id=?', (int(asset_id),)).fetchone()
            return dict(row) if row else {}

    def list_assets(self, project_id, kind: str = '') -> list:
        q, args = 'SELECT * FROM sb_assets WHERE project_id=?', [project_id]
        if kind in ('role', 'scene', 'prop'):
            q += ' AND kind=?'
            args.append(kind)
        q += ' ORDER BY id'
        with self._conn() as c:
            return [dict(r) for r in c.execute(q, args).fetchall()]

    def find_asset_by_name(self, project_id, name) -> dict:
        """按名字找资产(不分类型): 同一作品里同名资产只应有一条,
        类型对不上时要能找回并纠正(第二十批 upsert_assets 归位用)。"""
        nm = (name or '').strip().lstrip('@').strip()[:MAX_ASSET_NAME]
        if not nm:
            return {}
        with self._conn() as c:
            row = c.execute(
                'SELECT * FROM sb_assets WHERE project_id=? AND name=? ORDER BY id LIMIT 1',
                (int(project_id or 0), nm)).fetchone()
        return dict(row) if row else {}

    def add_asset(self, project_id, kind, name, description='', visual_prompt='',
                  image_path='') -> int:
        if kind not in ('role', 'scene', 'prop'):
            raise ValueError('资产类型必须是 角色/场景/道具')
        # 资产名可能自带 @ 前缀(模型写 "@雨夜街头")—— 入库名必须去掉 @,
        # 否则资产名与分镜里的 @引用 对不上, 体检照样误报「找不到对应资产」。
        name = (name or '').strip().lstrip('@').strip()[:MAX_ASSET_NAME]
        if not name:
            raise ValueError('资产名称不能为空')
        with self._conn() as c:
            # 2026-12-22(第二十批): 重名判定改成「不分类型」——
            # 同名角色 + 同名道具并存会让资产库两个页签各挂一条同名, 客户看着就是「乱」。
            dup = c.execute('SELECT id, kind FROM sb_assets WHERE project_id=? AND name=?',
                            (project_id, name)).fetchone()
            if dup:
                dk = str(dup['kind'] or 'role')
                if dk not in ('role', 'scene', 'prop'):
                    dk = 'role'
                raise ValueError('已有同名%s: %s' % ({'role': '角色', 'scene': '场景',
                                                      'prop': '道具'}[dk], name))
            n = c.execute('SELECT COUNT(*) FROM sb_assets WHERE project_id=?',
                          (project_id,)).fetchone()[0]
            if n >= MAX_ASSETS:
                raise ValueError('资产数量已达上限(%d), 请先清理不用的资产' % MAX_ASSETS)
            cur = c.execute(
                'INSERT INTO sb_assets(project_id, kind, name, description, visual_prompt,'
                ' image_path, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)',
                (project_id, kind, name, (description or '')[:MAX_ASSET_DESC],
                 (visual_prompt or '')[:MAX_ASSET_PROMPT], (image_path or ''), _now(), _now()))
            return cur.lastrowid

    def update_asset(self, asset_id, **fields):
        allow = {'name': MAX_ASSET_NAME, 'description': MAX_ASSET_DESC,
                 'visual_prompt': MAX_ASSET_PROMPT, 'image_path': None,
                 'kind': None}
        sets = {}
        for k, v in fields.items():
            if k not in allow or v is None:
                continue
            if k == 'kind':
                # 类型只允许 角色/场景/道具(第二十批: 同名异类归位靠这个字段)
                kv = str(v).strip()
                if kv not in ('role', 'scene', 'prop'):
                    continue
                sets[k] = kv
                continue
            lim = allow[k]
            sets[k] = str(v)[:lim] if lim else str(v)
        if not sets:
            return
        sets['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in sets)
        with self._conn() as c:
            c.execute('UPDATE sb_assets SET %s WHERE id=?' % cols, tuple(sets.values()) + (asset_id,))

    def delete_asset(self, asset_id) -> bool:
        # 连带删形态(2026-12-11): 形态挂在资产下, 资产没了形态就是孤儿行
        with self._conn() as c:
            c.execute('DELETE FROM sb_asset_variants WHERE asset_id=?', (int(asset_id or 0),))
            return c.execute('DELETE FROM sb_assets WHERE id=?',
                             (asset_id,)).rowcount > 0

    # ══════════ 资产基准图异步任务回写(2026-12-08) ══════════
    def mark_asset_img_queued(self, asset_id, task_id: int):
        """基准图任务入队: img_task_id 标记在途, 防重复点击/重复扣算力。"""
        with self._conn() as c:
            c.execute('UPDATE sb_assets SET img_task_id=?, updated_at=? WHERE id=?',
                      (int(task_id), _now(), int(asset_id)))

    def settle_asset_image(self, asset_id, task_id: int, status: str, task: dict) -> bool:
        """基准图任务终态 → 回写 image_path。img_task_id 不匹配按迟到收尾忽略。"""
        with self._conn() as c:
            row = c.execute('SELECT * FROM sb_assets WHERE id=?', (int(asset_id),)).fetchone()
            asset = dict(row) if row else {}
        if not asset or int(asset.get('img_task_id') or 0) != int(task_id):
            return False
        with self._conn() as c:
            c.execute('UPDATE sb_assets SET img_task_id=0, updated_at=? WHERE id=?',
                      (_now(), int(asset_id)))
        if status != 'done':
            if status == 'failed':
                self._log('资产 @%s 基准图生成失败: %s'
                          % (asset.get('name'), str(task.get('error') or '')[:120]))
            return True
        try:
            result = json.loads(task.get('result') or '{}')
        except Exception:   # noqa: BLE001
            result = {}
        files = [str(p) for p in (result.get('files') or []) if str(p)]
        if not (files and os.path.isfile(files[0])):
            self._log('资产 @%s 基准图任务完成但产物缺失' % asset.get('name'))
            return True
        src = files[0]
        dst = os.path.join(os.path.dirname(src),
                           'sb_asset_%s_%d%s' % (
                               re.sub(r'[^A-Za-z0-9_-]', '', str(asset_id) or 'x'),
                               int(time.time()), os.path.splitext(src)[1] or '.png'))
        try:
            os.replace(src, dst)
        except OSError as e:
            self._log('资产基准图改名失败(用原路径): %s' % e)
            dst = src
        self.update_asset(int(asset_id), image_path=dst)
        self._log('资产 @%s 基准图就绪: %s' % (asset.get('name'), os.path.basename(dst)))
        return True

    # ══════════ 跨集继承(2026-12-22 第二十一批·整剧贯穿) ══════════
    def list_series_assets(self, project_id) -> list:
        """同剧集其它作品里的资产(跨集沿用来源)。

        2026-12-22: 一个剧集 = 一部连续剧的 N 集, 但资产原来是「作品级」的 ——
        第 2 集 AI 分镜时看不到第 1 集的角色, 模型会重新起名、重新描述,
        全剧形象就漂了(同名异类乱象也是这么来的)。
        这里把同剧集其它作品的资产列出来, 供「沿用」和「喂给模型」用。
        同名只留最早建立的那份(第一集 = 主设定)。
        """
        pid = int(project_id or 0)
        if not pid:
            return []
        sid = 0
        with self._conn() as c:
            row = c.execute('SELECT series_id FROM sb_projects WHERE id=?',
                            (pid,)).fetchone()
        if row:
            try:
                sid = int(row['series_id'] or 0)
            except Exception:  # noqa: BLE001 旧行无该列
                sid = 0
        if not sid:
            return []
        with self._conn() as c:
            rows = c.execute(
                'SELECT a.* FROM sb_assets a JOIN sb_projects p ON p.id = a.project_id'
                ' WHERE p.series_id=? AND a.project_id<>? ORDER BY a.id ASC',
                (sid, pid)).fetchall()
        out, seen = [], set()
        for r in rows:
            d = dict(r)
            if d.get('name') in seen:
                continue
            seen.add(d.get('name'))
            out.append(d)
        return out

    def find_inherited_asset(self, project_id, name) -> dict:
        """同剧集其它作品里的同名资产(沿用来源); 没有返回 {}。"""
        nm = (name or '').strip().lstrip('@').strip()[:MAX_ASSET_NAME]
        if not nm:
            return {}
        for a in self.list_series_assets(project_id):
            if str(a.get('name') or '') == nm:
                return a
        return {}

    def clone_asset(self, project_id, src: dict) -> int:
        """把别的作品里的资产复制到本作品(含基准图与形态), 并标记继承来源。

        图要**复制**不能引用: 源作品删了资产/删了作品都会带走文件,
        引用过去就悬空(素材库导入那条路也是复制, 同款)。
        形态一起复制: 形态的 identity_ref 是「形态1的脸锁给形态2」的机制,
        不复制的话跨集换装角色会丢脸。
        """
        pid = int(project_id or 0)
        name = str(src.get('name') or '')[:MAX_ASSET_NAME]
        img = str(src.get('image_path') or '')
        pdir = self.project_dir(downloads_dir(), pid)
        if img and os.path.isfile(img):
            try:
                os.makedirs(pdir, exist_ok=True)
                dst = os.path.join(pdir, 'asset_inh_%d_%d%s' % (
                    int(src.get('id') or 0), int(time.time()),
                    os.path.splitext(img)[1] or '.png'))
                shutil.copyfile(img, dst)
                img = dst
            except OSError as e:
                self._log('继承资产基准图复制失败(引用原路径): %s' % e)
        aid = self.add_asset(pid, str(src.get('kind') or 'role'), name,
                             str(src.get('description') or ''),
                             str(src.get('visual_prompt') or ''), img)
        with self._conn() as c:
            c.execute('UPDATE sb_assets SET inherit_src=? WHERE id=?',
                      (int(src.get('project_id') or 0), aid))
        # 形态一起继承(锁脸图也复制一份, 别指向别的作品的文件)
        try:
            for v in self.list_project_variants(int(src.get('project_id') or 0)):
                if int(v.get('asset_id') or 0) != int(src.get('id') or 0):
                    continue
                idref = str(v.get('identity_ref') or '')
                if idref and os.path.isfile(idref):
                    try:
                        dst2 = os.path.join(pdir, 'asset_inh_v%d_%d%s' % (
                            int(v.get('id') or 0), int(time.time()),
                            os.path.splitext(idref)[1] or '.png'))
                        shutil.copyfile(idref, dst2)
                        idref = dst2
                    except OSError:
                        pass
                vimg = str(v.get('image_path') or '')
                if vimg and os.path.isfile(vimg):
                    try:
                        dst3 = os.path.join(pdir, 'asset_inh_vi%d_%d%s' % (
                            int(v.get('id') or 0), int(time.time()),
                            os.path.splitext(vimg)[1] or '.png'))
                        shutil.copyfile(vimg, dst3)
                        vimg = dst3
                    except OSError:
                        pass
                self.add_variant(aid, str(v.get('name') or ''),
                                 int(v.get('shot_from') or 0),
                                 int(v.get('shot_to') or 0),
                                 str(v.get('visual_prompt') or ''),
                                 vimg, idref)
        except Exception as e:  # noqa: BLE001 形态继承失败不拦资产继承
            self._log('继承资产形态失败(忽略): %s' % e)
        return aid

    def sync_inherited_asset(self, project_id, asset_row: dict) -> int:
        """继承来的资产: 把源侧(第一集 = 主设定)最新的描述与形态同步过来。

        2026-12-22(第二十二批): 跨集继承是「一次性复制」——
        第一集建完资产后又新增了形态(换装/少年期/受伤), 第二集继承的那份就停在旧形态;
        而 AI 归纳只产角色/场景/道具三类、不含形态, 不主动同步就永远补不上,
        全剧同一个角色到第二集就换了个样。
        这里在每次归纳落库时对齐一次:
          - 源侧有、本地没有的形态 → 复制过来(锁脸图/形态图都复制成副本,
            不能引用别的作品的文件: 源作品删了, 引用就悬空);
          - 两边同名的形态 → 提示词/锁脸图跟着源侧更新(源侧改了, 各集一起跟上)。
        返回同步过来的形态数(描述/提示词的同步不计数)。
        """
        row = asset_row or {}
        src_pid = int(row.get('inherit_src') or 0)
        local_id = int(row.get('id') or 0)
        name = str(row.get('name') or '')
        if not src_pid or not local_id or not name:
            return 0
        src = self.find_asset_by_name(src_pid, name)
        if not src:
            return 0
        src_id = int(src.get('id') or 0)
        if not src_id or src_id == local_id:
            return 0
        # 主设定的描述/提示词跟着源侧走 ——
        #   「改第一集那份, 各集重新 AI 分镜就跟着更新」这句话以前没兑现:
        #   继承后就冻住了, 客户改了第一集的形象, 第二集永远还是老的。
        #   现在兑现: 本集 AI 的产出仍然改不了它, 但主设定改了会同步下来。
        changed = {}
        sdesc = str(src.get('description') or '')
        if sdesc and sdesc != str(row.get('description') or ''):
            changed['description'] = sdesc
        svp = str(src.get('visual_prompt') or '')
        if svp and svp != str(row.get('visual_prompt') or ''):
            changed['visual_prompt'] = svp
        # 基准图也跟主设定走(2026-12-22 第二十五批):
        #   第一集重出了定妆照, 各集还挂着旧图 —— 同一角色跨集换脸,
        #   这是跨集一致性最大的坑(描述能同步, 图不同步等于没同步)。
        #   规则: 源侧有图 且 (本地没图 或 本地图是继承来的副本) → 复制源图过来。
        #   本地图若是客户自己换过的(文件名不是 asset_inh_ 开头), 一律不动 ——
        #   不覆盖客户自己的选择。
        simg = str(src.get('image_path') or '')
        limg = str(row.get('image_path') or '')
        if simg and os.path.isfile(simg):
            is_copy = (not limg) or ('asset_inh_' in os.path.basename(limg))
            if is_copy and os.path.abspath(simg) != os.path.abspath(limg):
                try:
                    pdir = self.project_dir(downloads_dir(),
                                            int(row.get('project_id') or 0))
                    os.makedirs(pdir, exist_ok=True)
                    dst = os.path.join(pdir, 'asset_sync_%d_%d%s' % (
                        int(local_id), int(time.time()),
                        os.path.splitext(simg)[1] or '.png'))
                    shutil.copyfile(simg, dst)
                    changed['image_path'] = dst
                except OSError as e:
                    self._log('继承资产基准图同步失败(忽略): %s' % e)
        if changed:
            try:
                self.update_asset(local_id, **changed)
            except Exception:   # noqa: BLE001
                pass
        pid = int(project_id or 0)
        pdir = self.project_dir(downloads_dir(), pid)
        local_vars = {}
        for v in self.list_variants(local_id):
            local_vars[str(v.get('name') or '')] = v
        n = 0
        for v in self.list_variants(src_id):
            vname = str(v.get('name') or '')
            if not vname:
                continue
            idref = str(v.get('identity_ref') or '')
            vimg = str(v.get('image_path') or '')
            hit = local_vars.get(vname)
            if hit:
                # 同名形态: 提示词/锁脸图跟随源侧
                changed = {}
                svp = str(v.get('visual_prompt') or '')
                if svp and svp != str(hit.get('visual_prompt') or ''):
                    changed['visual_prompt'] = svp
                if idref and os.path.isfile(idref) and                         idref != str(hit.get('identity_ref') or ''):
                    try:
                        os.makedirs(pdir, exist_ok=True)
                        dst = os.path.join(pdir, 'asset_sync_ref%d_%d%s' % (
                            int(v.get('id') or 0), int(time.time()),
                            os.path.splitext(idref)[1] or '.png'))
                        shutil.copyfile(idref, dst)
                        changed['identity_ref'] = dst
                    except OSError:
                        pass
                if changed:
                    try:
                        self.update_variant(int(hit['id']), **changed)
                    except Exception:   # noqa: BLE001
                        pass
                continue
            # 源侧有、本地没有 → 复制形态过来(图和锁脸图都复制成副本)
            if idref and os.path.isfile(idref):
                try:
                    os.makedirs(pdir, exist_ok=True)
                    dst = os.path.join(pdir, 'asset_sync_ref%d_%d%s' % (
                        int(v.get('id') or 0), int(time.time()),
                        os.path.splitext(idref)[1] or '.png'))
                    shutil.copyfile(idref, dst)
                    idref = dst
                except OSError:
                    pass
            if vimg and os.path.isfile(vimg):
                try:
                    os.makedirs(pdir, exist_ok=True)
                    dst = os.path.join(pdir, 'asset_sync_img%d_%d%s' % (
                        int(v.get('id') or 0), int(time.time()),
                        os.path.splitext(vimg)[1] or '.png'))
                    shutil.copyfile(vimg, dst)
                    vimg = dst
                except OSError:
                    pass
            try:
                self.add_variant(local_id, vname,
                                 int(v.get('shot_from') or 0),
                                 int(v.get('shot_to') or 0),
                                 str(v.get('visual_prompt') or ''),
                                 vimg, idref)
                n += 1
            except Exception:   # noqa: BLE001
                continue
        return n

    def upsert_assets(self, project_id, assets: list) -> dict:
        """AI 产出资产批量落库(2026-12-22 第二十批改口径)。

        老口径: 只插入, 重名跳过, 上游新描述/新提示词直接丢弃 → 改了剧本重跑 AI 分镜,
        资产库里的描述还是老的; 同名不同类型还会多出一条重复资产(角色页/道具页各一条同名)。

        新口径:
          - 同名(不分类型)只留一条: 类型对得上 → 刷新描述/提示词(已有基准图不动);
            类型对不上 → 纠正类型(老作品重跑一次 AI 分镜即自动归位), 不再新建第二条;
          - 返回统计 {added, updated, moved, skipped}。
        """
        stats = {'added': 0, 'updated': 0, 'moved': 0, 'skipped': 0, 'inherited': 0}
        for a in (assets or []):
            if not isinstance(a, dict):
                continue
            kind = str(a.get('kind') or 'role').strip()
            if kind not in ('role', 'scene', 'prop'):
                kind = 'role'
            name = (a.get('name') or '').strip().lstrip('@').strip()[:MAX_ASSET_NAME]
            if not name:
                stats['skipped'] += 1
                continue
            desc = (a.get('description') or '')[:MAX_ASSET_DESC]
            vprompt = (a.get('visualPrompt') or a.get('visual_prompt') or '')[:MAX_ASSET_PROMPT]
            hit = self.find_asset_by_name(project_id, name)
            if not hit:
                # 第二十一批: 本集没有 → 看同剧集其它集有没有同名资产。
                # 有就沿用(复制描述/提示词/基准图/形态) → 全剧同一个人、同一场景、同一件道具。
                src = self.find_inherited_asset(project_id, name)
                if src:
                    try:
                        aid = self.clone_asset(project_id, src)
                    except ValueError:
                        stats['skipped'] += 1
                        continue
                    hit = self.get_asset(aid)
                    stats['inherited'] += 1
            if hit:
                if str(hit.get('kind') or 'role') != kind:
                    # 同名异类 → 只纠正类型(已有基准图不动, 不重出图)
                    self.update_asset(int(hit['id']), kind=kind)
                    stats['moved'] += 1
                if int(hit.get('inherit_src') or 0):
                    # 继承来的 = 全剧统一的主设定, 不许被本集改写
                    # (要改就改主设定那份, 改完各集重新 AI 分镜就会跟着更新)
                    # 第二十二批: 但「形态」要跟着主设定同步 ——
                    #   第一集后来加了「少年期/换装」形态, 第二集继承的那份停在旧形态,
                    #   而 AI 归纳只产角色/场景/道具三类、不含形态, 不主动同步就永远补不上。
                    try:
                        self.sync_inherited_asset(project_id, hit)
                    except Exception:  # noqa: BLE001 形态同步失败不拦资产落库
                        pass
                    continue
                changed = {}
                if desc and desc != str(hit.get('description') or ''):
                    changed['description'] = desc
                if vprompt and vprompt != str(hit.get('visual_prompt') or ''):
                    changed['visual_prompt'] = vprompt
                if changed:
                    self.update_asset(int(hit['id']), **changed)
                    stats['updated'] += 1
                continue
            try:
                self.add_asset(project_id, kind, name, desc, vprompt)
                stats['added'] += 1
            except ValueError:
                stats['skipped'] += 1   # 超上限/其它约束
        return stats

    # ══════════ 分镜 CRUD ══════════
    def list_shots(self, project_id) -> list:
        with self._conn() as c:
            return [dict(r) for r in c.execute(
                'SELECT * FROM sb_shots WHERE project_id=? ORDER BY id',
                (project_id,)).fetchall()]

    def add_shot(self, project_id, row: dict) -> int:
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM sb_shots WHERE project_id=?',
                          (project_id,)).fetchone()[0]
            if n >= MAX_SHOTS:
                raise ValueError('分镜数量已达上限(%d)' % MAX_SHOTS)
            now = _now()
            cur = c.execute(
                'INSERT INTO sb_shots(project_id, shot_no, size, duration, camera,'
                ' description, visual_prompt, dialogue, refs_json, assets_json,'
                ' created_at, updated_at)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (project_id,
                 (row.get('shotNo') or row.get('shot_no') or '')[:8],
                 row.get('size') if row.get('size') in SIZES else '中景',
                 _clamp_duration(row.get('duration')),
                 (row.get('camera') or '固定')[:12],
                 (row.get('description') or '')[:MAX_SHOT_DESC],
                 (row.get('visualPrompt') or row.get('visual_prompt')
                  or row.get('prompt') or '')[:MAX_SHOT_PROMPT],
                 (row.get('dialogue') or '')[:MAX_DIALOGUE],
                 json.dumps(row.get('refs') or [], ensure_ascii=False),
                 json.dumps(self._clean_asset_names(row.get('assets')), ensure_ascii=False),
                 now, now))
            return cur.lastrowid

    @staticmethod
    def _clean_asset_names(names) -> list:
        """资产名清单归一(去 @ 前缀/去重/截断)。"""
        out = []
        src = names
        if isinstance(src, str):
            try:
                src = json.loads(src or '[]')
            except Exception:   # noqa: BLE001 脏数据当空
                src = []
        if not isinstance(src, (list, tuple)):
            src = []
        for n in src:
            nm = str(n or '').strip().lstrip('@').strip()[:MAX_ASSET_NAME]
            if nm and nm not in out:
                out.append(nm)
        return out

    def shot_asset_names(self, shot: dict) -> list:
        """取某镜挂接的资产名清单(前端展示用)。"""
        row = shot or {}
        raw = row.get('assets_json')
        if raw is None:
            raw = row.get('assets')
        return self._clean_asset_names(raw)

    def set_shot_assets(self, shot_id, names) -> list:
        """设置某镜挂接的资产名(第二十三批·资产↔分镜结构化挂接, 免费手动路径)。

        竞品同款「AI匹配分段」的手动版: 客户在资产卡上勾「挂到分镜」→ 这里落库,
        发起视频时该镜自动带上这些资产的基准图/形态图, 不用再在提示词里手写 @名字。
        """
        vid = int(shot_id or 0)
        if not vid:
            raise ValueError('分镜不存在')
        out = self._clean_asset_names(names)
        with self._conn() as c:
            if not c.execute('SELECT 1 FROM sb_shots WHERE id=?', (vid,)).fetchone():
                raise ValueError('分镜不存在')
            c.execute('UPDATE sb_shots SET assets_json=?, updated_at=? WHERE id=?',
                      (json.dumps(out, ensure_ascii=False), _now(), vid))
        return out

    def update_shot(self, shot_id, **fields):
        # 白名单 = UI 可编辑字段; video_path/video_task_id 等任务态字段
        # 走 settle_video 专用 SQL, 不从这里过(防 UI 入口误改任务态)。
        allow = ('shot_no', 'size', 'duration', 'camera', 'description',
                 'visual_prompt', 'dialogue', 'assets')
        sets = {}
        for k, v in fields.items():
            if k not in allow or v is None:
                continue
            if k == 'shot_no':
                v = str(v)[:8]
            elif k == 'assets':
                v = json.dumps(self._clean_asset_names(v), ensure_ascii=False)
                k = 'assets_json'      # 列名是 assets_json, 别把字段名当列名
            elif k == 'size':
                if v not in SIZES:
                    continue
            elif k == 'duration':
                v = _clamp_duration(v)
            elif k == 'camera':
                v = str(v)[:12]
            elif k == 'description':
                v = str(v)[:MAX_SHOT_DESC]
            elif k == 'visual_prompt':
                v = str(v)[:MAX_SHOT_PROMPT]
            elif k == 'dialogue':
                v = str(v)[:MAX_DIALOGUE]
            sets[k] = v
        if not sets:
            return
        sets['updated_at'] = _now()
        cols = ','.join('%s=?' % k for k in sets)
        with self._conn() as c:
            c.execute('UPDATE sb_shots SET %s WHERE id=?' % cols,
                      tuple(sets.values()) + (shot_id,))

    def clear_shots(self, project_id) -> int:
        """清空某作品的全部分镜(视频反推剧本覆盖用)。返回清掉的镜数。"""
        with self._conn() as c:
            n = c.execute('SELECT COUNT(*) FROM sb_shots WHERE project_id=?',
                          (int(project_id or 0),)).fetchone()[0]
            c.execute('DELETE FROM sb_shots WHERE project_id=?', (int(project_id or 0),))
            return int(n)

    def delete_shot(self, shot_id: int) -> bool:
        with self._conn() as c:
            return c.execute('DELETE FROM sb_shots WHERE id=?', (shot_id,)).rowcount > 0

    def move_shot(self, shot_id: int, direction: str) -> bool:
        """分镜上移/下移一行: 列表顺序 = id 顺序, 这里对调相邻两行的内容字段
        (含产物/任务态), 视频成品跟着内容走。任一行在队列中时禁止(防终态回写竞态)。"""
        direction = 'up' if direction == 'up' else 'down'
        with self._conn() as c:
            rows = c.execute('SELECT id, status FROM sb_shots WHERE project_id=?'
                             ' ORDER BY id', (self._proj_of(shot_id),)).fetchall()
            ids = [r['id'] for r in rows]
            i = ids.index(shot_id)
            j = i - 1 if direction == 'up' else i + 1
            if j < 0 or j >= len(ids):
                return False
            by_id = {r['id']: r['status'] for r in rows}
            if by_id[ids[i]] == 'queued' or by_id[ids[j]] == 'queued':
                raise ValueError('分镜在生成队列中, 完成后再调整顺序')
            SWAP = ('shot_no', 'size', 'duration', 'camera', 'description',
                    'visual_prompt', 'dialogue', 'refs_json', 'video_task_id',
                    'video_path', 'status', 'error')
            a = self.get_shot(ids[i]); b = self.get_shot(ids[j])
            now = _now()
            for k in SWAP:
                c.execute('UPDATE sb_shots SET %s=? WHERE id=?' % k, (b[k], ids[i]))
                c.execute('UPDATE sb_shots SET %s=? WHERE id=?' % k, (a[k], ids[j]))
            c.execute('UPDATE sb_shots SET updated_at=? WHERE id IN (?,?)',
                      (now, ids[i], ids[j]))
            return True

    def _proj_of(self, shot_id: int) -> int:
        row = self.get_shot(shot_id)
        if not row:
            raise ValueError('分镜不存在')
        return int(row['project_id'])

    def add_refs(self, shot_id, paths: list):
        """分镜追加参考图(去重)。"""
        with self._conn() as c:
            row = c.execute('SELECT refs_json FROM sb_shots WHERE id=?', (shot_id,)).fetchone()
            if not row:
                raise ValueError('分镜不存在')
            try:
                refs = json.loads(row['refs_json'] or '[]')
            except Exception:   # noqa: BLE001
                refs = []
            for p in (paths or []):
                p = str(p or '').strip()
                if p and p not in refs:
                    refs.append(p)
            refs = refs[:9]   # 与豆包参考图 9 张预算同口径
            c.execute('UPDATE sb_shots SET refs_json=?, updated_at=? WHERE id=?',
                      (json.dumps(refs, ensure_ascii=False), _now(), shot_id))

    def set_refs(self, shot_id, paths: list):
        """分镜参考图覆盖式设置(UI 增删后整列表写回, 去重+9 张上限)。"""
        with self._conn() as c:
            if not c.execute('SELECT id FROM sb_shots WHERE id=?', (shot_id,)).fetchone():
                raise ValueError('分镜不存在')
            refs = []
            for p in (paths or []):
                p = str(p or '').strip()
                if p and p not in refs:
                    refs.append(p)
            c.execute('UPDATE sb_shots SET refs_json=?, updated_at=? WHERE id=?',
                      (json.dumps(refs[:9], ensure_ascii=False), _now(), shot_id))

    def get_shot(self, shot_id):
        with self._conn() as c:
            return dict(c.execute('SELECT * FROM sb_shots WHERE id=?',
                                  (shot_id,)).fetchone() or {})

    def apply_update(self, project_id, update: dict, mode: str = 'replace') -> dict:
        """应用 AI agent_update: 分镜(replace/append) + 资产(合并) + targetedPatches(定向打点)。
        定向修改 target 优先 id(shotNo), 无 id 才按 index —— 竞品协议同款。"""
        rows = list(update.get('storyboards') or [])
        if mode == 'append':
            with self._conn() as c:
                start = c.execute('SELECT COUNT(*) FROM sb_shots WHERE project_id=?',
                                  (project_id,)).fetchone()[0] + 1
            added = 0
            for r in rows:
                if start + added > MAX_SHOTS:
                    break
                self.add_shot(project_id, r)
                added += 1
        elif mode == 'replace' and rows:
            with self._conn() as c:
                c.execute('DELETE FROM sb_shots WHERE project_id=?', (project_id,))
            for r in rows:
                self.add_shot(project_id, r)
        # mode='modify': 分镜行不动, 只走资产合并 + targetedPatches 定向打点

        # 2026-12-22(第二十批): 三类资产不再把三个数组合成一个列表直接入库 ——
        # 老口径一旦上游丢了 kind 字段, upsert_assets 的 'role' 兜底会把三类资产全存成角色,
        # 场景页/道具页永远是空的。这里逐个数组取, 并给每个元素补上确定的 kind。
        # 取值优先级: 元素自带 kind 优先(上游对类型的判断最权威, 也是同名异类归位的依据),
        # 元素没带 kind 才回退到「来源数组」定类型 —— 上游漏字段时的兜底。
        asset_rows = []
        for _key, _kind in (('roles', 'role'), ('scenes', 'scene'), ('props', 'prop')):
            for _a in (update.get(_key) or []):
                if not isinstance(_a, dict):
                    continue
                _row = dict(_a)
                _ek = str(_row.get('kind') or '').strip()
                _row['kind'] = _ek if _ek in ('role', 'scene', 'prop') else _kind
                asset_rows.append(_row)
        _astats = self.upsert_assets(project_id, asset_rows)
        added_assets = int(_astats.get('added') or 0)

        patched = 0
        shots = self.list_shots(project_id)
        # 服务端 parseUpdate 输出驼峰名(shotNo/visualPrompt), DB 列是蛇形名;
        # 不做别名归一的话定向修改的提示词 patch 会被下面的白名单静默丢弃
        patch_alias = {'shotNo': 'shot_no', 'shot_no': 'shot_no',
                       'visualPrompt': 'visual_prompt', 'visual_prompt': 'visual_prompt',
                       'prompt': 'visual_prompt', 'desc': 'description',
                       'camera': 'camera', 'size': 'size', 'duration': 'duration',
                       'description': 'description', 'dialogue': 'dialogue'}
        allow = ('shot_no', 'size', 'duration', 'camera',
                 'description', 'visual_prompt', 'dialogue')
        for p in (update.get('targetedPatches') or []):
            target = p.get('target') or {}
            hit = self._resolve_target(shots, target)
            if not hit:
                continue
            fields = {}
            for k, v in (p.get('patches') or {}).items():
                k = patch_alias.get(k, k)
                if k in allow and v is not None:
                    fields[k] = v
            if not fields:
                continue
            self.update_shot(hit['id'], **fields)
            patched += 1
        return {'shots': len(rows) if mode != 'modify' else 0,
                'assets': added_assets, 'patched': patched,
                'asset_stats': _astats}

    @staticmethod
    def _resolve_target(shots: list, target: dict):
        """定向修改定位: 优先真实编号(shotNo), 次选 index(1 基), 最后名字模糊兜底。"""
        tid = str(target.get('id') or '').strip().upper()
        if tid:
            for s in shots:
                if str(s['shot_no'] or '').strip().upper() == tid:
                    return s
        idx = int(target.get('index') or 0)
        if idx > 0 and idx <= len(shots):
            return shots[idx - 1]
        name = str(target.get('name') or '').strip()
        if name:
            for s in shots:
                if name in (s['description'] or '') or name in (s['visual_prompt'] or ''):
                    return s
        return None

    # ══════════ 视频任务终态回写(与 script_orch 同款状态机模式) ══════════
    def mark_video_queued(self, shot_id, task_id: int):
        with self._conn() as c:
            c.execute("UPDATE sb_shots SET status='queued', video_task_id=?, error='',"
                      ' updated_at=? WHERE id=?', (int(task_id), _now(), shot_id))

    # ══════════ 首帧图任务终态回写(两段式第一阶段, 2026-11-26) ══════════
    def mark_ff_queued(self, shot_id, task_id: int):
        """首帧图任务入队: ff_task_id 标记在途, 不动 status(视频状态机独立)。"""
        with self._conn() as c:
            c.execute("UPDATE sb_shots SET ff_task_id=?, updated_at=? WHERE id=?",
                      (int(task_id), _now(), shot_id))

    def settle_first_frame(self, shot_id, task_id: int, status: str, task: dict) -> bool:
        """首帧图任务终态 → 回写 first_frame。ff_task_id 不匹配按迟到收尾忽略
        (重出竞态防护, 与 settle_video 同款)。done 时产物改名归位(shot_ff_*)。"""
        shot = self.get_shot(shot_id)
        if not shot or int(shot.get('ff_task_id') or 0) != int(task_id):
            return False
        with self._conn() as c:
            c.execute('UPDATE sb_shots SET ff_task_id=0, updated_at=? WHERE id=?',
                      (_now(), shot_id))
        if status != 'done':
            if status == 'failed':
                self._log('分镜 %s 首帧图生成失败: %s'
                          % (shot.get('shot_no'), str(task.get('error') or '')[:120]))
            return True
        try:
            result = json.loads(task.get('result') or '{}')
        except Exception:   # noqa: BLE001
            result = {}
        files = [str(p) for p in (result.get('files') or []) if str(p)]
        if not (files and os.path.isfile(files[0])):
            self._log('分镜 %s 首帧图任务完成但产物缺失' % shot.get('shot_no'))
            return True
        src = files[0]
        dst = os.path.join(os.path.dirname(src),
                           'shot_ff_%s_%d%s' % (
                               re.sub(r'[^A-Za-z0-9_-]', '', str(shot_id) or 'x'),
                               int(time.time()), os.path.splitext(src)[1] or '.png'))
        try:
            os.replace(src, dst)
        except OSError as e:
            self._log('首帧图改名失败(用原路径): %s' % e)
            dst = src
        self.set_first_frame(shot_id, dst)
        self._log('分镜 %s 首帧图就绪: %s' % (shot.get('shot_no'), os.path.basename(dst)))
        return True

    def settle_video(self, shot_id, task_id: int, status: str, task: dict) -> bool:
        """豆包视频任务终态 → 分镜行回写。task_id 不匹配按迟到收尾忽略(防重排竞态)。"""
        shot = self.get_shot(shot_id)
        if not shot or int(shot.get('video_task_id') or 0) != int(task_id):
            return False
        if status == 'done':
            try:
                result = json.loads(task.get('result') or '{}')
            except Exception:   # noqa: BLE001
                result = {}
            # 本地产物在 files(无水印优先, 全灭时兜底水印版); result.videos 是页面
            # 远程流 src(dict), 不是本地路径 —— 2026-11-19 修复: 原先读 videos 恒
            # isfile=False, 分镜视频任务完成后会被误标"产物缺失"失败(script_orch
            # 同款收尾读 files, 与其对齐)
            files = [str(p) for p in (result.get('files') or []) if str(p)]
            if files and os.path.isfile(files[0]):
                # video_path 不在 update_shot 白名单(UI 入口), 直接 SQL 落库
                with self._conn() as c:
                    c.execute('UPDATE sb_shots SET video_path=?, video_task_id=0,'
                              ' updated_at=? WHERE id=?',
                              (files[0], _now(), shot_id))
                self.set_status(shot_id, 'done')
            else:
                self.set_status(shot_id, 'failed', '任务完成但产物缺失, 可重新生成')
        elif status == 'failed':
            self.set_status(shot_id, 'failed', str(task.get('error') or '生成失败')[:200])
        else:   # canceled → 回 draft 可重发
            self.set_status(shot_id, 'draft')
            # video_task_id 不在 update_shot 白名单(UI 编辑入口), 直接 SQL 清零
            with self._conn() as c:
                c.execute('UPDATE sb_shots SET video_task_id=0, updated_at=? WHERE id=?',
                          (_now(), shot_id))
        return True

    def set_status(self, shot_id, status: str, error: str = ''):
        with self._conn() as c:
            c.execute('UPDATE sb_shots SET status=?, error=?, updated_at=? WHERE id=?',
                      (status, (error or '')[:200], _now(), shot_id))

    # ══════════ @引用展开(发起视频前) ══════════
    def expand_refs(self, project_id, shot: dict) -> dict:
        """把分镜行整成豆包视频任务入参:
        - @资产名 → 名字(视觉描述) 拼进提示词; 资产挂图并进参考素材;
        - @上一镜头尾帧 → 前一镜头视频抽尾帧图并进参考素材(本机 ffmpeg);
        - 本镜首帧图(first_frame, 两段式) → 置顶第一张参考图;
        - 参考图超预算(9 张)时角色形象图优先保留, 其余按顺序挤掉;
        返回 {prompt, ref_images, warnings}。"""
        assets = {}
        for a in self.list_assets(project_id):
            assets[a['name']] = a
        # 形态变体(2026-12-11): 同一角色在不同镜段用不同形象。
        # 按资产 id 归组, expand 时按本镜镜号挑命中的形态(挑不到用基础资产)。
        variants_by_asset = {}
        for v in self.list_project_variants(project_id):
            variants_by_asset.setdefault(int(v.get('asset_id') or 0), []).append(v)
        shot_no = shot.get('shot_no') or ''

        def _variant_of(a):
            return self.pick_variant(variants_by_asset.get(int(a.get('id') or 0)), shot_no)

        prompt = (shot.get('visual_prompt') or shot.get('description') or '').strip()
        ref_images = []
        ref_roles = []       # 与 ref_images 对齐: True=角色形象图(预算紧张时优先保留)
        warnings = []

        def _repl(m):
            tok = m.group(0)
            name = tok[1:].strip()
            if name == '上一镜头尾帧':
                return tok   # 尾帧单独处理
            a = assets.get(name)
            tail = ''
            if not a:
                # 前缀匹配(2026-11-29): 模型常写 "@林烟然拿着伞", 资产名其实是
                # "林烟然" —— token 边界吃到标点为止, 所以整串查不到。
                # 按最长资产名前缀切出资产名, 余下部分当普通文字保留。
                hit = _match_asset_prefix(name, assets)
                if hit:
                    a, tail = hit
                    name = a['name']
                else:
                    warnings.append('引用的资产不存在, 已原样保留: %s' % tok)
                    return tok
            # 形态优先: 命中的形态用自己的基准图 + 描述; 形态没图则回退基础资产图
            var = _variant_of(a)
            img = str(var.get('image_path') or '') if var else ''
            if not img or not os.path.isfile(img):
                img = str(a.get('image_path') or '')
            if img and os.path.isfile(img) and img not in ref_images:
                ref_images.append(img)
                ref_roles.append(a.get('kind') == 'role')
            desc = ''
            if var:
                desc = str(var.get('visual_prompt') or '') or str(
                    a.get('visual_prompt') or a.get('description') or '')
                if var.get('name'):
                    desc = (desc + ' ' if desc else '') + '（当前形态：%s）' % var['name']
            else:
                desc = a.get('visual_prompt') or a.get('description') or ''
            return ('%s(%s)' % (name, desc) if desc else name) + tail

        prompt = _normalize_placeholders(prompt, assets)
        prompt = _REF_SPLIT.sub(_repl, prompt)
        desc = (shot.get('description') or '').strip()
        if desc and desc != prompt:
            expanded_desc = _normalize_placeholders(desc, assets)
            expanded_desc = _REF_SPLIT.sub(_repl, expanded_desc)
            prompt = prompt + '\n画面内容: ' + expanded_desc

        # ── 第二十三批: 分镜↔资产结构化挂接 ──
        #   AI 分镜会给出「这一镜用到哪些资产」; 以前只靠提示词里的 @名字,
        #   AI 一漏写图就挂不上 → 同一角色跨镜换脸。这里把名单里的资产补挂进来
        #   (基准图/形态图), 并在提示词里点名, 保证模型知道谁/什么在场。
        for _nm in self.shot_asset_names(shot):
            _a = assets.get(_nm)
            if not _a:
                _hit = _match_asset_prefix(_nm, assets)
                _a = _hit[0] if _hit else None
            if not _a:
                continue
            _var = _variant_of(_a)
            _img = str(_var.get('image_path') or '') if _var else ''
            if not _img or not os.path.isfile(_img):
                _img = str(_a.get('image_path') or '')
            if _img and os.path.isfile(_img) and _img not in ref_images:
                ref_images.append(_img)
                ref_roles.append(_a.get('kind') == 'role')
            if ('@' + _a['name']) in prompt:
                continue     # 提示词里已经 @ 过 → 展开时已带描述, 不重复点名
            _desc = ''
            if _var:
                _desc = str(_var.get('visual_prompt') or '') or str(
                    _a.get('visual_prompt') or _a.get('description') or '')
                if _var.get('name'):
                    _desc = (_desc + ' ' if _desc else '') + '（当前形态：%s）' % _var['name']
            else:
                _desc = str(_a.get('visual_prompt') or _a.get('description') or '')
            prompt += ('\n本镜在场资产：%s(%s)' % (_a['name'], _desc) if _desc
                       else '\n本镜在场资产：%s' % _a['name'])

        # 本镜首帧图(两段式第一阶段产物): 钉在参考图第一位, 豆包以首图为起始画面
        ff = str(shot.get('first_frame') or '').strip()
        has_ff = bool(ff and os.path.isfile(ff))
        if ff and not has_ff:
            warnings.append('本镜首帧图文件不存在, 已按纯文字+参考图生成')
        if has_ff and ff not in ref_images:
            ref_images.insert(0, ff)
            ref_roles.insert(0, True)

        # 四宫格分镜图(2026-12-11): 本镜所属的 2x2 宫格图钉在参考图第一位 ——
        # 一张图说清这一段四个关键镜头, 模型对整段的把握比逐张看更准。
        grid = self.grid_for_shot(project_id, shot.get('id') or 0)
        gpath = str(grid.get('path') or '')
        if gpath and os.path.isfile(gpath) and gpath not in ref_images:
            # 插在首帧图**后面**: 首帧是本镜的起始画面, 优先级最高(两段式设计的核心)
            ref_images.insert(1 if ref_images else 0, gpath)
            ref_roles.insert(1 if ref_roles else 0, True)

        # 上一镜头尾帧: 前一镜头有产物视频 → ffmpeg 抽末帧; 有参考图直接用
        if PREV_FRAME_TOKEN in (prompt + desc):
            prev = self._prev_shot(project_id, shot)
            frame = ''
            if prev:
                if prev.get('video_path') and os.path.isfile(prev['video_path']):
                    frame = self._extract_last_frame(prev['video_path'], shot.get('id') or 0)
                    if not frame:
                        warnings.append('上一镜头尾帧抽取失败, 已跳过该引用')
                elif prev.get('video_path'):
                    warnings.append('上一镜头视频文件不存在, 尾帧引用已跳过')
                else:
                    warnings.append('上一镜头还未生成视频, 尾帧引用已跳过')
            else:
                warnings.append('没有上一镜头, 尾帧引用已跳过')
            prompt = prompt.replace(PREV_FRAME_TOKEN, '').replace(
                '@上一镜头尾帧', '')
            if desc:
                desc = desc.replace(PREV_FRAME_TOKEN, '')
            if frame:
                ref_images.append(frame)
                ref_roles.append(False)
            prompt = prompt.strip()

        # 手动加挂参考图 + 作品级设定(风格/片头/剧情背景) + 时长标注 + 直接生成指令
        try:
            for p in json.loads(shot.get('refs_json') or '[]'):
                if p and os.path.isfile(p) and p not in ref_images:
                    ref_images.append(p)
                    ref_roles.append(False)
        except Exception:   # noqa: BLE001
            pass
        if len(ref_images) > MAX_VIDEO_REFS:
            # 角色形象图优先保留(保证全片同一个人), 从尾部回填挤掉非角色图
            head, head_roles = ref_images[:MAX_VIDEO_REFS], ref_roles[:MAX_VIDEO_REFS]
            for p, is_role in zip(ref_images[MAX_VIDEO_REFS:], ref_roles[MAX_VIDEO_REFS:]):
                if is_role:
                    for i in range(len(head) - 1, -1, -1):
                        if not head_roles[i]:
                            head[i], head_roles[i] = p, True
                            break
            dropped = len(ref_images) - MAX_VIDEO_REFS
            ref_images, ref_roles = head, head_roles
            warnings.append('参考图超出 %d 张上限, 已按角色图优先裁掉 %d 张'
                            % (MAX_VIDEO_REFS, dropped))
        proj = self.get_project(project_id) or {}
        head = []
        # 2026-11-29 修复(客户实测: 发了提示词但素材没跟豆包走):
        #   ① 参考图用途声明必须**独立成段并放在最前面** —— 豆包靠这句话识别
        #      "下面附的图片要当参考图用"。原先它排在剧情背景/风格之后, 且用
        #      ''.join(head) 拼接(段与段之间没有换行), 结果声明被黏进
        #      「剧情背景(...): 雨夜随本条消息上传的图片是...」的括号里,
        #      豆包当成背景描述, 附件等于没发。与「豆包视频」菜单的
        #      composeVideoPrompt 口径对齐(那边声明在最前 + 空行分隔)。
        #   ② 各段之间用换行分隔, 别让上下文说明把声明挤到句子中间。
        if has_ff:
            head.append('随本条消息上传的第一张图片是本镜首帧画面, 视频以它为起始画面展开, '
                        '保持画面主体与首帧一致; 其余图片是人物/场景形象参考。')
        elif ref_images:
            head.append('随本条消息上传的图片是视频画面参考图,用于参考人物形象与画面构图。')
        style = str(proj.get('style') or '').strip()
        if style:
            head.append('全片画面风格: ' + style + '。')
        # 片头设定落在首镜: 黑屏起手 = 开头黑场淡入; 直接开画不加任何说明
        if bool(proj.get('black_first')) and not self._prev_shot(project_id, shot):
            head.append('本镜是全片第一镜, 视频开头先以纯黑画面起手, 约0.5秒后淡入正片画面。')
        script_text = str(proj.get('script_text') or '').strip()
        if script_text:
            head.append('剧情背景(供理解上下文, 画面不要逐字念出): '
                        + ' '.join(script_text[:SCRIPT_CONTEXT_MAX].split()))
        dur = float(shot.get('duration') or 2)
        body = prompt.rstrip() + '\n镜头时长约 %s 秒, 景别%s, 运镜%s。' % (
            _fmt_sec(dur), shot.get('size') or '中景', shot.get('camera') or '固定')
        # 台词/口播(2026-11-20 #18): 有填写就注入提示词, 让豆包按台词做口型/口播, 而不是自己编
        dlg = (shot.get('dialogue') or '').strip()
        if dlg:
            body += '\n本镜台词(画面中人物以此口播/对白, 声音同步, 画面不加字幕): ' + ' '.join(dlg.split())
        prompt = ('\n'.join(head) + '\n' if head else '') + body
        # 提示词方案的视频前后缀(2026-12-11): 整套换题材时只改方案, 不必逐镜改
        pp = self.project_prompts(project_id)
        if pp.get('video_prefix'):
            prompt = pp['video_prefix'] + '\n' + prompt
        if pp.get('video_suffix'):
            prompt = prompt + '\n' + pp['video_suffix']
        prompt = prompt.rstrip().rstrip('。') + '，请不要询问是否生成，请直接生成视频'
        return {'prompt': prompt, 'ref_images': ref_images, 'warnings': warnings}

    # ══════════ 逐镜首帧图(两段式第一阶段) ══════════
    def compose_first_frame(self, project_id, shot: dict) -> dict:
        """首帧静态图任务入参: 静态画面提示词 + 本镜引用的形象参考图(图生图垫
        角色/场景图, 保证首帧人物形象与全片一致)。"""
        proj = self.get_project(project_id) or {}
        assets = {a['name']: a for a in self.list_assets(project_id)}
        prompt = (shot.get('visual_prompt') or shot.get('description') or '').strip()
        ref_images = []

        def _repl(m):
            tok = m.group(0)
            name = tok[1:].strip()
            if name == '上一镜头尾帧':
                return ''    # 首帧图没有前镜承接, 尾帧引用剔除
            a = assets.get(name)
            if not a:
                return tok
            if a.get('image_path') and os.path.isfile(a['image_path']) \
                    and a['image_path'] not in ref_images:
                ref_images.append(a['image_path'])
            desc = a.get('visual_prompt') or a.get('description') or ''
            return '%s(%s)' % (name, desc) if desc else name

        prompt = _normalize_placeholders(prompt, assets)
        prompt = _REF_SPLIT.sub(_repl, prompt)
        desc = (shot.get('description') or '').strip()
        if desc and desc != (shot.get('visual_prompt') or '').strip():
            prompt = prompt + '\n画面内容: ' + _REF_SPLIT.sub(
                _repl, _normalize_placeholders(desc, assets))
        prompt = prompt.replace(PREV_FRAME_TOKEN, '').replace('@上一镜头尾帧', '')
        head = []
        # 2026-11-29: 参考图用途声明独立成段并放在最前, 各段用换行分隔
        # (原来用 ''.join(head) 拼接, 声明黏在上一段句尾, 模型读不出是"附件用途")
        if ref_images:
            head.append('随本条消息上传的图片是人物/场景形象参考, 出图人物形象须与参考图一致。')
        style = str(proj.get('style') or '').strip()
        if style:
            head.append('全片画面风格: ' + style + '。')
        head.append('生成一张静态首帧画面图(单张图片, 不要生成视频): 画面定格在本镜'
                    '开始的瞬间, 构图完整、主体清晰, 将作为后续视频的起始画面。')
        head.append('景别%s。' % (shot.get('size') or '中景'))
        script_text = str(proj.get('script_text') or '').strip()
        if script_text:
            head.append('剧情背景(供理解上下文): '
                        + ' '.join(script_text[:SCRIPT_CONTEXT_MAX].split()))
        # 提示词方案的前后缀(2026-12-11): 客户可整套换题材, 不必逐镜改
        pp = self.project_prompts(project_id)
        if pp.get('ff_prefix'):
            head.insert(0, pp['ff_prefix'])
        body = '\n'.join([h for h in head if h]) + '\n' + prompt
        if pp.get('ff_suffix'):
            body = body + '\n' + pp['ff_suffix']
        return {'prompt': body,
                'ref_images': ref_images[:9]}

    def set_first_frame(self, shot_id, path: str) -> bool:
        """首帧图回写/清除(专用 SQL: 与 video_path 一样不进 update_shot 白名单)。"""
        with self._conn() as c:
            cur = c.execute('UPDATE sb_shots SET first_frame=?, updated_at=? WHERE id=?',
                            (str(path or '')[:500], _now(), int(shot_id or 0)))
            return cur.rowcount > 0

    def _prev_shot(self, project_id, shot: dict):
        shots = self.list_shots(project_id)
        for i, s in enumerate(shots):
            if s['id'] == shot.get('id'):
                return shots[i - 1] if i > 0 else None
        return None

    def _extract_last_frame(self, video_path: str, shot_id) -> str:
        """ffmpeg 抽视频最后一帧(黑屏起手 S1 的承接链路用)。失败返回 ''。"""
        from . import video_merge   # 延迟导入: 复用安装目录/_MEIPASS/PATH 三级 ffmpeg 定位
        out_dir = os.path.dirname(video_path)
        out = os.path.join(out_dir, 'shot_tail_%s_%d.jpg'
                           % (re.sub(r'[^A-Za-z0-9_-]', '', str(shot_id) or 'x'), int(time.time())))
        try:
            import subprocess
            exe = video_merge._locate('ffmpeg')
            cmd = [exe, '-y', '-sseof', '-0.2', '-i', video_path,
                   '-frames:v', '1', '-q:v', '3', out]
            creationflags = 0x08000000 if os.name == 'nt' else 0   # CREATE_NO_WINDOW
            r = subprocess.run(cmd, capture_output=True, timeout=60,
                               creationflags=creationflags)
            if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 1024:
                return out
        except Exception as e:   # noqa: BLE001
            self._log('尾帧抽取失败: %s' % e)
        return ''


def _clamp_duration(v) -> float:
    """分镜单镜时长钳到 4~15 秒(2026-11-29 修正):
    原口径 0.05~300 秒, AI 分镜产出 2 秒的碎镜也照收, 豆包直接不出片
    (客户反馈"AI 分镜每镜只有 2 秒")。0.5 秒步进。"""
    try:
        d = float(v)
    except (TypeError, ValueError):
        d = 8.0
    if d <= 0:
        d = 8.0
    d = max(float(MIN_SHOT_SECONDS), min(float(MAX_SHOT_SECONDS), d))
    return round(d * 2) / 2   # 0.5 秒步进


def _fmt_sec(d: float) -> str:
    return ('%g' % d)

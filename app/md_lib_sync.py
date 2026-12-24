# -*- coding: utf-8 -*-
"""md_assets → lib_assets 单向同步(2026-12-25 第五十批 · 短剧/漫剧工作台独立成页)。

背景: 全站有三套资产, 互相零同步:
  lib_assets  全局素材库(跨项目复用) —— asset_library.py
  sb_assets   短剧/分镜作品资产       —— sb_series / sb_orch
  md_assets   短剧/漫剧工作台资产     —— md_store.py
asset_library.py 里 work_kind='manga' 这一档一直**没有任何写入方**(死代码),
正好是「漫剧工作台 → 全局素材库」的现成对接点 —— 本模块就是那个写入方。

本模块只做 md_assets → lib_assets 的**单向**同步(照 asset_library.py 的
save_from_sb_asset() 模式写):
  · 一条 md_assets → 一条 lib_assets(work_kind='manga' + work_id=md 项目 id)
  · 同项目 / 同 kind / 同 name → 幂等更新(反复同步不会灌爆素材库)
  · 参考图复制进 data/library/ 统一管理(与 asset_library._absorb_image 同口径)
  · **不覆盖**已有参考图(客户在素材库里手改过的图不能被工作台冲掉)
反向(lib_assets → md_assets)不做: 工作台资产是"按剧本整理"出来的事实来源,
回灌会覆盖客户在项目里手改的描述。

两个库同库(md_store / asset_library 都用 paths.db_file()), 所以这里直接
读写同一个 sqlite 文件, 不引入跨库连接。

用法:
    sync = MdLibSync(db_file, paths.data_dir('library'), log_fn=logger)
    sync.sync_project(pid, project_title)    # 整部剧一次性同步
    sync.save_from_md_asset(md_asset_row, pid, title)   # 单条收藏
"""
import os
import shutil
import sqlite3
import time

MAX_NAME = 60
MAX_DESC = 400
MAX_PROMPT = 600
KINDS = ('role', 'scene', 'prop')
WORK_KIND = 'manga'          # lib_assets.work_kind 这一档(原来没有写入方)
SOURCE = 'md'                # lib_assets.source 标记(2026-12-25 新增)

_LIB_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS lib_assets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL DEFAULT 'role',
    name        TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    visual_prompt TEXT NOT NULL DEFAULT '',
    image_path  TEXT NOT NULL DEFAULT '',
    img_task_id INTEGER NOT NULL DEFAULT 0,
    source      TEXT NOT NULL DEFAULT 'manual',
    work_id     INTEGER NOT NULL DEFAULT 0,
    work_kind   TEXT NOT NULL DEFAULT '',
    work_title  TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
)
"""


def _now() -> int:
    return int(time.time())


class MdLibSync:
    """工作台资产 → 全局素材库单向同步器(与 md_store / asset_library 同库)。"""

    def __init__(self, db_file: str, img_dir: str = '', log_fn=None):
        self._db_file = db_file
        self._img_dir = str(img_dir or '')
        self._log = log_fn or (lambda *a, **k: None)
        if self._img_dir:
            try:
                os.makedirs(self._img_dir, exist_ok=True)
            except OSError:
                pass
        self._ensure_table()

    # ── 内部: 连接 / 表结构 ──
    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db_file, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def _ensure_table(self):
        """lib_assets 的 work_id/work_kind/work_title 是历史 ALTER 补的列,
        老库里可能还没有 —— 缺列先补(和 asset_library._migrate 同口径)。"""
        try:
            with self._conn() as c:
                c.execute(_LIB_TABLE_SQL)
                for col, ddl in (('work_id', ' INTEGER NOT NULL DEFAULT 0'),
                                 ('work_kind', " TEXT NOT NULL DEFAULT ''"),
                                 ('work_title', " TEXT NOT NULL DEFAULT ''"),
                                 ('img_task_id', ' INTEGER NOT NULL DEFAULT 0')):
                    try:
                        c.execute('ALTER TABLE lib_assets ADD COLUMN %s%s' % (col, ddl))
                    except Exception:  # noqa: BLE001 列已存在
                        pass
        except Exception as e:  # noqa: BLE001 表结构检查失败不该拖垮启动
            self._log('素材库表结构检查失败: %s' % e)

    # ── 图片入库: 复制进 data/library/ 统一管理(照 asset_library._absorb_image) ──
    def _absorb_image(self, path: str) -> str:
        p = str(path or '').strip()
        if not p or not os.path.isfile(p):
            return ''
        if not self._img_dir:
            return p
        try:
            if os.path.abspath(p).startswith(os.path.abspath(self._img_dir)):
                return p                      # 已在库目录内则原样引用(不重复拷贝)
        except Exception:  # noqa: BLE001
            pass
        ext = os.path.splitext(p)[1].lower() or '.png'
        if ext not in ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'):
            ext = '.png'
        name = 'mda_%d%s' % (int(time.time() * 1000) % 10 ** 12, ext)
        dest = os.path.join(self._img_dir, name)
        try:
            shutil.copy2(p, dest)
            return dest
        except OSError as e:
            self._log('素材库图片入库失败(引用原路径): %s' % e)
            return p                           # 拷不走就引用原路径, 功能不瘫

    # ── 单条写入(幂等) ──
    def _upsert_lib(self, kind: str, name: str, description: str,
                    visual_prompt: str, image_path: str,
                    work_id: int, work_title: str):
        """写一条 lib_assets; 同(项目,kind,name) 命中则更新。返回 (是否新增, 行 id)。"""
        now = _now()
        with self._conn() as c:
            r = c.execute(
                'SELECT id, image_path FROM lib_assets WHERE work_kind=? AND work_id=?'
                ' AND kind=? AND name=?',
                (WORK_KIND, int(work_id or 0), kind, name)).fetchone()
            img = self._absorb_image(image_path) if image_path else ''
            if r:
                old_img = str(r['image_path'] or '')
                # 已有图不覆盖(客户手改过的不被工作台冲掉); 工作台没图也不清空
                new_img = img or old_img
                c.execute(
                    'UPDATE lib_assets SET description=?, visual_prompt=?, image_path=?,'
                    ' source=?, work_title=?, updated_at=? WHERE id=?',
                    (str(description or '')[:MAX_DESC],
                     str(visual_prompt or '')[:MAX_PROMPT],
                     new_img, SOURCE, str(work_title or '')[:MAX_NAME],
                     now, int(r['id'])))
                return False, int(r['id'])
            cur = c.execute(
                'INSERT INTO lib_assets(kind, name, description, visual_prompt,'
                ' image_path, source, work_id, work_kind, work_title,'
                ' created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (kind, name, str(description or '')[:MAX_DESC],
                 str(visual_prompt or '')[:MAX_PROMPT], img, SOURCE,
                 int(work_id or 0), WORK_KIND, str(work_title or '')[:MAX_NAME],
                 now, now))
            return True, int(cur.lastrowid)

    @staticmethod
    def _asset_text(a: dict) -> str:
        """md_assets 的 appearance(外形/设定) + voice_desc(声线) → 素材库描述。"""
        app = str(a.get('appearance') or '').strip()
        voice = str(a.get('voice_desc') or '').strip()
        if app and voice:
            return (app + ' | 声线: ' + voice)
        return app or voice

    # ══════════ 对外接口 ══════════
    def save_from_md_asset(self, md_asset: dict, work_id: int = 0,
                           work_title: str = '') -> int:
        """项目资产 → 素材库收藏(source=md)。md_asset 是 md_assets 行 dict。"""
        a = md_asset or {}
        kind = str(a.get('kind') or 'role')
        if kind not in KINDS:
            kind = 'role'
        name = str(a.get('name') or '').strip()[:MAX_NAME]
        if not name:
            raise ValueError('资产名称不能为空')
        _is_new, lib_id = self._upsert_lib(
            kind, name, self._asset_text(a),
            str(a.get('gen_prompt') or ''),
            str(a.get('image_path') or ''),
            int(work_id or 0), str(work_title or ''))
        return lib_id

    def sync_project(self, pid: int, project_title: str = '') -> dict:
        """把一个 md 项目的全部资产同步进全局素材库(work_kind='manga')。

        幂等: 同一项目反复同步只更新不新增; 素材库里手改过的参考图不会被冲掉。
        """
        pid = int(pid or 0)
        if pid <= 0:
            raise ValueError('项目 id 无效')
        title = str(project_title or '').strip()[:MAX_NAME]
        try:
            with self._conn() as c:
                rows = [dict(r) for r in c.execute(
                    'SELECT * FROM md_assets WHERE project_id=? ORDER BY kind, id',
                    (pid,)).fetchall()]
        except Exception as e:  # noqa: BLE001
            raise ValueError('读取工作台资产失败: %s' % e)
        n_new = n_upd = n_skip = 0
        for a in rows:
            kind = str(a.get('kind') or 'role')
            name = str(a.get('name') or '').strip()[:MAX_NAME]
            if kind not in KINDS or not name:
                n_skip += 1
                continue
            try:
                is_new, _lib_id = self._upsert_lib(
                    kind, name, self._asset_text(a),
                    str(a.get('gen_prompt') or ''),
                    str(a.get('image_path') or ''),
                    pid, title)
            except Exception as e:  # noqa: BLE001 单条失败不中断整批
                self._log('资产 @%s 同步失败: %s' % (name, e))
                n_skip += 1
                continue
            if is_new:
                n_new += 1
            else:
                n_upd += 1
        res = {'pid': pid, 'synced': n_new + n_upd, 'created': n_new,
               'updated': n_upd, 'skipped': n_skip, 'total': len(rows)}
        self._log('项目 #%d 资产同步到全局素材库: 新增 %d / 更新 %d / 跳过 %d'
                  % (pid, n_new, n_upd, n_skip))
        return res

    def count_synced(self, pid: int) -> int:
        """这个项目已同步进素材库的条数(给界面显示用)。"""
        try:
            with self._conn() as c:
                r = c.execute('SELECT COUNT(*) FROM lib_assets WHERE work_kind=? AND work_id=?',
                              (WORK_KIND, int(pid or 0))).fetchone()
                return int(r[0] or 0)
        except Exception:  # noqa: BLE001
            return 0
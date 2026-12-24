# -*- coding: utf-8 -*-
"""全局素材库(2026-11-19, JingpinAI assetLibrary 同构 · 跨项目资产复用)。

JingpinAI 的 assetLibrary:* (init/listAll/upsert/delete) + asset:* (upload/
importLocal/download/revealInFolder) 承载的是"跨作品复用"的全局素材; 我们的
sb_assets 是项目内资产, 角色描述/视觉提示词/参考图换个作品就得重填 —— 这里
补上全局层, 双向打通:

  素材库 → 项目   al_attach_to_project: 勾选素材一键导入 sb_assets(复制语义)
  项目 → 素材库   al_save_from_sb_asset: 项目资产收藏进素材库(下次换作品直接导入)
  本地 → 素材库   al_import_local: 选本地图片注册(复制到 data/library 统一管理)
  定妆照 → 素材库  al_save_image: 剧本模式定妆照一键入库(角色形象跨剧本复用)

存储: data.db 新表 lib_assets(与 sb_assets 同字段面 + source 来源标记);
图片文件统一复制到 data/library/ 下管理(重命名入库, 防源文件被挪走后引用悬空)。
"""
import os
import shutil
import sqlite3
import time

MAX_ASSETS = 500           # 全库素材上限
MAX_NAME = 60
MAX_DESC = 400
MAX_PROMPT = 600
KINDS = ('role', 'scene', 'prop')
KIND_CN = {'role': '角色', 'scene': '场景', 'prop': '道具'}
# 来源标记: manual 手工 / sb 项目资产收藏 / charsheet 定妆照 / local 本地导入
#   / md 漫剧工作台资产收藏(2026-12-25 第五十批, 由 md_lib_sync.py 写入)
SOURCES = ('manual', 'sb', 'charsheet', 'local', 'md')

SCHEMA = """
CREATE TABLE IF NOT EXISTS lib_assets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL DEFAULT 'role',  -- role/scene/prop
    name        TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    visual_prompt TEXT NOT NULL DEFAULT '',
    image_path  TEXT NOT NULL DEFAULT '',      -- 统一管理在 data/library/
    img_task_id INTEGER NOT NULL DEFAULT 0,    -- 基准图在途任务 id(防重复入队/重复扣算力)
    source      TEXT NOT NULL DEFAULT 'manual',
    -- 所属剧本/作品(2026-12-23 第三十三批): 客户要"先选剧本, 再看这个剧本的资产"
    work_id     INTEGER NOT NULL DEFAULT 0,   -- 0=未归档
    work_kind   TEXT NOT NULL DEFAULT '',     -- sb=分镜作品 / script=剧本 / manga=漫剧作品
    work_title  TEXT NOT NULL DEFAULT '',     -- 冗余存一份标题(作品改名后仍看得懂)
    created_at  INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_lib_assets ON lib_assets(kind, name);
-- 注: work_kind/work_id 的索引**不能**写在这里 —— 老库里这两列是 _migrate
--   里 ALTER 补的, executescript(SCHEMA) 先跑就会报"no such column"。
--   索引在 _migrate 补完列之后再建。
"""


def _now() -> int:
    return int(time.time())


class AssetLibrary:
    """全局素材库。db_file 与队列/剧本/分镜同库; img_dir 统一图片目录。"""

    def __init__(self, db_file: str, img_dir: str, log_fn=None):
        self._db_file = db_file
        self._img_dir = img_dir
        self._log = log_fn or (lambda *a, **k: None)
        os.makedirs(img_dir, exist_ok=True)
        self._migrate()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db_file, timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def _migrate(self):
        with self._conn() as c:
            c.executescript(SCHEMA)
            # 2026-12-22(第二十一批): 素材库也能出基准图 → 需要在途任务 id 防重复扣算力
            try:
                c.execute("ALTER TABLE lib_assets ADD COLUMN img_task_id"
                          " INTEGER NOT NULL DEFAULT 0")
            except Exception:  # noqa: BLE001 列已存在
                pass
            # 2026-12-23(第三十三批): 素材归属到具体剧本/作品
            for _c, _d in (('work_id', ' INTEGER NOT NULL DEFAULT 0'),
                           ('work_kind', " TEXT NOT NULL DEFAULT ''"),
                           ('work_title', " TEXT NOT NULL DEFAULT ''")):
                try:
                    c.execute('ALTER TABLE lib_assets ADD COLUMN %s%s' % (_c, _d))
                except Exception:  # noqa: BLE001 列已存在
                    pass
            # 列补齐之后再建索引(见 SCHEMA 里的说明)
            try:
                c.execute('CREATE INDEX IF NOT EXISTS idx_lib_assets_work'
                          ' ON lib_assets(work_kind, work_id)')
            except Exception:  # noqa: BLE001
                pass

    # ── 图片入库: 复制进 data/library/ 统一管理, 返回新路径 ──
    def _absorb_image(self, path: str) -> str:
        p = str(path or '').strip()
        if not p or not os.path.isfile(p):
            return ''
        # 已在库目录内则原样引用(避免重复拷贝)
        try:
            if os.path.abspath(p).startswith(os.path.abspath(self._img_dir)):
                return p
        except Exception:  # noqa: BLE001
            pass
        ext = os.path.splitext(p)[1].lower() or '.png'
        if ext not in ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'):
            ext = '.png'
        name = 'lib_%d%s' % (int(time.time() * 1000) % 10 ** 12, ext)
        dest = os.path.join(self._img_dir, name)
        try:
            shutil.copy2(p, dest)
            return dest
        except OSError as e:
            self._log('素材库图片入库失败(引用原路径): %s' % e)
            return p   # 拷不走就引用原路径, 功能不瘫

    # ══════════ CRUD(JingpinAI assetLibrary:listAll/upsert/delete 同面) ══════════
    def list_all(self, kind: str = '', search: str = '', limit: int = 200,
                 work: str = '') -> list:
        """素材列表。work: ''=全部 / 'none'=未归档 / 'sb:12'=某个剧本(分镜作品)。"""
        with self._conn() as c:
            where, args = [], []
            if kind in KINDS:
                where.append('kind=?')
                args.append(kind)
            q = str(search or '').strip()
            if q:
                where.append('(name LIKE ? OR description LIKE ?)')
                args += ['%%%s%%' % q, '%%%s%%' % q]
            w = str(work or '').strip()
            if w == 'none':
                where.append('work_id=0')
            elif w:
                wk, _, wid = w.partition(':')
                try:
                    wid_i = int(wid or 0)
                except Exception:  # noqa: BLE001 脏串(如 'sb:abc')不当异常, 查不到而已
                    wid_i = 0
                where.append('work_kind=? AND work_id=?')
                args += [wk, wid_i]
            rows = c.execute(
                'SELECT * FROM lib_assets%s ORDER BY updated_at DESC, id DESC LIMIT ?'
                % (' WHERE ' + ' AND '.join(where) if where else ''),
                tuple(args) + (max(1, min(int(limit or 200), MAX_ASSETS)),)).fetchall()
            return [dict(r) for r in rows]

    def upsert(self, asset_id: int = 0, kind: str = 'role', name: str = '',
               description: str = '', visual_prompt: str = '',
               image_path: str = '', source: str = 'manual',
               work_id: int = 0, work_kind: str = '',
               work_title: str = '') -> int:
        """新增/编辑一条素材; image_path 非空时复制入库统一管理。

        work_id/work_kind/work_title: 归属的剧本/作品(2026-12-23 第三十三批)。
        """
        kind = kind if kind in KINDS else 'role'
        source = source if source in SOURCES else 'manual'
        name = str(name or '').strip()[:MAX_NAME]
        if not name:
            raise ValueError('素材名称不能为空')
        description = str(description or '')[:MAX_DESC]
        visual_prompt = str(visual_prompt or '')[:MAX_PROMPT]
        now = _now()
        with self._conn() as c:
            if int(asset_id or 0) > 0:
                old = c.execute('SELECT * FROM lib_assets WHERE id=?',
                                (int(asset_id),)).fetchone()
                if not old:
                    raise ValueError('素材不存在')
                img = self._absorb_image(image_path) if image_path \
                    else (old['image_path'] or '')
                c.execute(
                    'UPDATE lib_assets SET kind=?, name=?, description=?,'
                    ' visual_prompt=?, image_path=?, work_id=?, work_kind=?,'
                    ' work_title=?, updated_at=? WHERE id=?',
                    (kind, name, description, visual_prompt, img,
                     int(work_id or 0), str(work_kind or ''),
                     str(work_title or '')[:MAX_NAME], now, int(asset_id)))
                return int(asset_id)
            n = c.execute('SELECT COUNT(*) FROM lib_assets').fetchone()[0]
            if n >= MAX_ASSETS:
                raise ValueError('素材库已达上限(%d 条), 请先清理' % MAX_ASSETS)
            img = self._absorb_image(image_path)
            cur = c.execute(
                'INSERT INTO lib_assets(kind, name, description, visual_prompt,'
                ' image_path, source, work_id, work_kind, work_title,'
                ' created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (kind, name, description, visual_prompt, img, source,
                 int(work_id or 0), str(work_kind or ''),
                 str(work_title or '')[:MAX_NAME], now, now))
            return int(cur.lastrowid)

    def count_by_work(self, work_kind: str, work_id: int) -> int:
        """某个剧本名下已归档的素材条数。"""
        with self._conn() as c:
            r = c.execute('SELECT COUNT(*) FROM lib_assets'
                          ' WHERE work_kind=? AND work_id=?',
                          (str(work_kind or ''), int(work_id or 0))).fetchone()
            return int(r[0] or 0)

    def work_groups(self) -> list:
        """库里已出现的剧本分组(按素材数倒序)。"""
        with self._conn() as c:
            rows = c.execute(
                'SELECT work_kind, work_id, MAX(work_title) AS work_title,'
                ' COUNT(*) AS cnt FROM lib_assets WHERE work_id<>0'
                ' GROUP BY work_kind, work_id ORDER BY cnt DESC, work_id DESC'
            ).fetchall()
            return [dict(r) for r in rows]

    # ══════════ 基准图异步任务(2026-12-22 第二十一批) ══════════
    @property
    def img_dir(self) -> str:
        return self._img_dir

    def mark_img_queued(self, asset_id: int, task_id: int):
        """基准图任务入队: img_task_id 标记在途, 防重复点击/重复扣算力。"""
        with self._conn() as c:
            c.execute('UPDATE lib_assets SET img_task_id=?, updated_at=? WHERE id=?',
                      (int(task_id), _now(), int(asset_id)))

    def settle_asset_image(self, asset_id: int, task_id: int, status: str, task: dict) -> bool:
        """基准图任务终态 → 回写 image_path(产物复制进 data/library/ 统一管理)。"""
        with self._conn() as c:
            row = c.execute('SELECT * FROM lib_assets WHERE id=?',
                            (int(asset_id),)).fetchone()
            item = dict(row) if row else {}
        if not item or int(item.get('img_task_id') or 0) != int(task_id):
            return False
        with self._conn() as c:
            c.execute('UPDATE lib_assets SET img_task_id=0, updated_at=? WHERE id=?',
                      (_now(), int(asset_id)))
        if status != 'done':
            if status == 'failed':
                self._log('素材 @%s 基准图生成失败: %s'
                          % (item.get('name'), str(task.get('error') or '')[:120]))
            return True
        try:
            import json
            result = json.loads(task.get('result') or '{}')
        except Exception:   # noqa: BLE001
            result = {}
        files = [str(p) for p in (result.get('files') or []) if str(p)]
        if not (files and os.path.isfile(files[0])):
            self._log('素材 @%s 基准图任务完成但产物缺失' % item.get('name'))
            return True
        img = self._absorb_image(files[0])
        if not img:
            return True
        with self._conn() as c:
            c.execute('UPDATE lib_assets SET image_path=?, updated_at=? WHERE id=?',
                      (img, _now(), int(asset_id)))
        self._log('素材 @%s 基准图就绪: %s' % (item.get('name'), os.path.basename(img)))
        return True

    def delete(self, asset_id: int) -> bool:
        """删一条素材。

        2026-12-03: 连图一起清 —— data/library/ 里是入库时**复制**进来的独立文件,
        删了素材不删文件 → 磁盘上留一堆没人引用的孤儿图(删得越多堆得越快)。
        但同一张图可能被别的素材行引用(_absorb_image 对"已经在库目录里的源文件"
        是直接引用不复制), 所以要先确认没有别的行再用它再删。
        """
        with self._conn() as c:
            row = c.execute('SELECT image_path FROM lib_assets WHERE id=?',
                            (int(asset_id),)).fetchone()
            cur = c.execute('DELETE FROM lib_assets WHERE id=?', (int(asset_id),))
            ok = cur.rowcount > 0
            img = str((row['image_path'] if row else '') or '')
            if ok and img:
                try:
                    used = c.execute(
                        'SELECT COUNT(*) FROM lib_assets WHERE image_path=? AND id<>?',
                        (img, int(asset_id))).fetchone()[0]
                except Exception:  # noqa: BLE001 查不到就宁可不删文件
                    used = 1
                if not used:
                    try:
                        os.remove(img)
                    except OSError:
                        pass    # 文件本来就不在/删不掉 → 无所谓
            return ok

    def get(self, asset_id: int):
        with self._conn() as c:
            r = c.execute('SELECT * FROM lib_assets WHERE id=?',
                          (int(asset_id),)).fetchone()
            return dict(r) if r else None

    # ══════════ 双向打通 ══════════
    def save_from_sb_asset(self, sb_asset: dict, work_id: int = 0,
                           work_title: str = '') -> int:
        """项目资产 → 素材库收藏(source=sb)。sb_asset 是 sb_assets 行 dict。"""
        return self.upsert(
            kind=str(sb_asset.get('kind') or 'role'),
            name=str(sb_asset.get('name') or ''),
            description=str(sb_asset.get('description') or ''),
            visual_prompt=str(sb_asset.get('visual_prompt') or ''),
            image_path=str(sb_asset.get('image_path') or ''),
            source='sb', work_id=int(work_id or 0), work_kind='sb',
            work_title=str(work_title or ''))

    def save_image(self, kind: str, name: str, image_path: str,
                   description: str = '', visual_prompt: str = '',
                   source: str = 'charsheet') -> int:
        """单图入库(定妆照/任意本地图)。同名素材存在则直接更新它的图。"""
        name = str(name or '').strip()[:MAX_NAME]
        if not name:
            raise ValueError('素材名称不能为空')
        with self._conn() as c:
            r = c.execute('SELECT id FROM lib_assets WHERE name=? AND kind=?',
                          (name, kind if kind in KINDS else 'role')).fetchone()
            if r:
                return self.upsert(asset_id=int(r['id']), kind=kind, name=name,
                                   description=description,
                                   visual_prompt=visual_prompt,
                                   image_path=image_path, source=source)
        return self.upsert(kind=kind, name=name, description=description,
                           visual_prompt=visual_prompt, image_path=image_path,
                           source=source)

    def import_local(self, paths: list, kind: str = 'role') -> int:
        """本地多选图片批量入库(名称取文件名, 后续可编辑补描述)。"""
        n = 0
        for p in (paths or [])[:20]:
            try:
                self.upsert(kind=kind, name=os.path.splitext(os.path.basename(p))[0],
                            image_path=p, source='local')
                n += 1
            except ValueError:
                continue   # 名称空/超限跳过, 不中断整批
        return n

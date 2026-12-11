# -*- coding: utf-8 -*-
"""fsg 独立数据库 —— 与主库 data.db 完全隔离, 表名统一 fsg_ 前缀。

对应 1.2.6 的 33 张表, 本模块只落地「账号 + 视频任务 + 幂等 + 画布」这一条主链需要的表。
story/comfy/postprocess/chat 等在各自功能落地时再按需加表, 不提前建空壳。
"""
import os
import sqlite3
import threading

from . import paths

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fsg_accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform_id INTEGER NOT NULL DEFAULT 1,
  nickname TEXT, avatar TEXT,
  cookie TEXT NOT NULL DEFAULT '',
  uid TEXT,
  status INTEGER DEFAULT 1,
  enabled INTEGER DEFAULT 1,
  expire_at INTEGER DEFAULT 0,
  daily_quota INTEGER DEFAULT 10,
  used_today INTEGER DEFAULT 0,
  quota_reset_date TEXT DEFAULT '',
  office_enabled INTEGER DEFAULT 0,      -- 办公(飞书)能力探测结果
  office_quota TEXT DEFAULT '',
  device_id TEXT DEFAULT '',
  web_id TEXT DEFAULT '',
  s_v_web_id TEXT DEFAULT '',
  web_tab_id TEXT DEFAULT '',
  ttwid TEXT DEFAULT '',
  ms_token TEXT DEFAULT '',
  ms_token_expire INTEGER DEFAULT 0,
  fingerprint TEXT DEFAULT '',
  login_type TEXT DEFAULT 'scan',          -- scan | cookie
  engine_key TEXT DEFAULT '',             -- 现有引擎里的账号 key(复用同一浏览器 profile)
  region TEXT DEFAULT '',
  proxy_url TEXT DEFAULT '',
  proxy_id INTEGER DEFAULT 0,
  cooldown_until INTEGER DEFAULT 0,
  last_check_at INTEGER DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  platform_id INTEGER NOT NULL DEFAULT 1,
  account_id INTEGER,
  task_type TEXT DEFAULT 'video',
  prompt TEXT NOT NULL DEFAULT '',
  ratio TEXT DEFAULT '9:16',
  model TEXT DEFAULT 'seedance_2.0_fast',
  style TEXT,
  ref_images TEXT DEFAULT '[]',
  status INTEGER DEFAULT 0,                -- 0待提交 1提交中 2成功 3失败 4待确认 5运行中 6待验证
  conversation_id TEXT DEFAULT '',
  local_conversation_id TEXT DEFAULT '',
  question_id TEXT DEFAULT '',
  vid TEXT DEFAULT '',
  video_url TEXT DEFAULT '',
  cover_url TEXT DEFAULT '',
  image_urls TEXT DEFAULT '',
  duration REAL DEFAULT 0,
  width INTEGER DEFAULT 0,
  height INTEGER DEFAULT 0,
  download_path TEXT DEFAULT '',
  error_msg TEXT DEFAULT '',
  note TEXT DEFAULT '',
  created_at INTEGER NOT NULL DEFAULT 0,
  completed_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_task_recovery(
  task_id INTEGER PRIMARY KEY REFERENCES fsg_tasks(id) ON DELETE CASCADE,
  request_json TEXT NOT NULL DEFAULT '',
  stage TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL DEFAULT 0,
  progress_at INTEGER NOT NULL DEFAULT 0,
  started_at INTEGER NOT NULL DEFAULT 0,
  next_check_at INTEGER NOT NULL DEFAULT 0,
  recovery_checks INTEGER NOT NULL DEFAULT 0,
  reply_signature TEXT NOT NULL DEFAULT '',
  quota_account_id INTEGER NOT NULL DEFAULT 0,
  quota_date TEXT NOT NULL DEFAULT '',
  quota_state TEXT NOT NULL DEFAULT 'unknown',
  ack_conversation_id TEXT NOT NULL DEFAULT '',
  ack_question_id TEXT NOT NULL DEFAULT '',
  verification_decision TEXT NOT NULL DEFAULT '',
  submission_route TEXT NOT NULL DEFAULT 'work',
  initial_question_id TEXT NOT NULL DEFAULT '',
  dialogue_conversation_id TEXT NOT NULL DEFAULT '',
  execution_json TEXT NOT NULL DEFAULT '',
  remote_id TEXT NOT NULL DEFAULT '',
  background_started_at INTEGER NOT NULL DEFAULT 0,
  background_wait_until INTEGER NOT NULL DEFAULT 0,
  background_card_question_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS fsg_task_actions(
  task_id INTEGER NOT NULL REFERENCES fsg_tasks(id) ON DELETE CASCADE,
  action_key TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'attempted',
  created_at INTEGER NOT NULL,
  question_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(task_id, action_key)
);

CREATE TABLE IF NOT EXISTS fsg_task_followups(
  task_id INTEGER NOT NULL REFERENCES fsg_tasks(id) ON DELETE CASCADE,
  conversation_id TEXT NOT NULL,
  message_text TEXT NOT NULL,
  question_id TEXT NOT NULL DEFAULT '',
  confirmed INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(task_id, conversation_id, message_text)
);

CREATE TABLE IF NOT EXISTS fsg_task_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES fsg_tasks(id) ON DELETE CASCADE,
  level TEXT NOT NULL, message TEXT NOT NULL, created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fsg_reference_assets(
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  confirmed INTEGER DEFAULT 0,
  path TEXT DEFAULT '', preview TEXT DEFAULT '', uri TEXT DEFAULT '',
  version TEXT DEFAULT '', revision INTEGER DEFAULT 1,
  voice_audio TEXT DEFAULT '',
  active INTEGER DEFAULT 1, created_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_canvas_runs(
  id TEXT PRIMARY KEY, node_id TEXT NOT NULL, platform TEXT NOT NULL,
  request_json TEXT NOT NULL, task_id INTEGER DEFAULT 0,
  state TEXT NOT NULL, message TEXT DEFAULT '', created INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_canvas_workspace(
  id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, value TEXT
);

CREATE TABLE IF NOT EXISTS fsg_canvas_video_quota(
  task_id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL,
  quota_date TEXT NOT NULL, seconds INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fsg_proxies(
  id INTEGER PRIMARY KEY AUTOINCREMENT, host TEXT NOT NULL, port INTEGER NOT NULL,
  username TEXT DEFAULT '', password TEXT DEFAULT '', scheme TEXT DEFAULT 'http',
  region TEXT DEFAULT '', isp TEXT DEFAULT '', expire_at INTEGER DEFAULT 0,
  last_test_at INTEGER DEFAULT 0, last_test_ok INTEGER DEFAULT 0,
  last_test_msg TEXT DEFAULT '', fail_count INTEGER DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_settings(
  key TEXT PRIMARY KEY, value TEXT
);

CREATE INDEX IF NOT EXISTS fsg_idx_actions_task ON fsg_task_actions(task_id);
CREATE INDEX IF NOT EXISTS fsg_idx_followups_task ON fsg_task_followups(task_id);
CREATE INDEX IF NOT EXISTS fsg_idx_logs_task ON fsg_task_logs(task_id);
CREATE INDEX IF NOT EXISTS fsg_idx_tasks_status ON fsg_tasks(status, platform_id);

CREATE TABLE IF NOT EXISTS fsg_studio_assets(
  id TEXT PRIMARY KEY, story_id INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL DEFAULT 'character', name TEXT NOT NULL DEFAULT '',
  description TEXT DEFAULT '', outfit TEXT DEFAULT '', voice TEXT DEFAULT '',
  prompt TEXT DEFAULT '', base_id TEXT DEFAULT '', image_path TEXT DEFAULT '',
  meta TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_batch_queues(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', paused_reason TEXT NOT NULL DEFAULT '',
  platform TEXT NOT NULL DEFAULT 'doubao',
  total INTEGER NOT NULL DEFAULT 0, success INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0, skipped INTEGER NOT NULL DEFAULT 0,
  min_interval_sec INTEGER NOT NULL DEFAULT 180,
  max_concurrency INTEGER NOT NULL DEFAULT 1,
  ratio TEXT NOT NULL DEFAULT '9:16',
  model TEXT NOT NULL DEFAULT 'seedance_2.0_fast',
  duration INTEGER NOT NULL DEFAULT 0,
  canvas_quality TEXT NOT NULL DEFAULT '720p',
  canvas_no_watermark INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0, finished_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_batch_items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, queue_id INTEGER NOT NULL,
  seq INTEGER NOT NULL, prompt TEXT NOT NULL, ratio TEXT NOT NULL,
  model TEXT NOT NULL, status INTEGER NOT NULL DEFAULT 0,
  task_id INTEGER NOT NULL DEFAULT 0, error_msg TEXT NOT NULL DEFAULT '',
  ref_image_uris TEXT NOT NULL DEFAULT '',
  reference_snapshot_json TEXT NOT NULL DEFAULT '{}',
  duration INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_voice_roles(
  id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
  reference_audio TEXT DEFAULT '', reference_text TEXT DEFAULT '',
  voice_id TEXT DEFAULT '', updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_voice_projects(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '',
  video_path TEXT DEFAULT '', audio_path TEXT DEFAULT '',
  roles_json TEXT NOT NULL DEFAULT '[]', text TEXT DEFAULT '',
  updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_voice_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, project_id INTEGER NOT NULL,
  kind TEXT NOT NULL, status TEXT NOT NULL, prompt_id TEXT NOT NULL DEFAULT '',
  output_path TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '',
  input_hash TEXT NOT NULL DEFAULT '', snapshot TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_libraries(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
  icon TEXT DEFAULT '', sort INTEGER DEFAULT 0, created_at INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_task_libraries(
  task_id INTEGER NOT NULL, library_id INTEGER NOT NULL, added_at INTEGER DEFAULT 0,
  PRIMARY KEY(task_id, library_id)
);

CREATE TABLE IF NOT EXISTS fsg_office_receipts(
  id TEXT PRIMARY KEY, account_id INTEGER NOT NULL, conversation_id TEXT DEFAULT '',
  question_id TEXT DEFAULT '', video_link TEXT DEFAULT '', short_link INTEGER DEFAULT 0,
  uri TEXT DEFAULT '', downloaded_path TEXT DEFAULT '',
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_transcripts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL DEFAULT 0,
  source_path TEXT DEFAULT '', text_path TEXT DEFAULT '', srt_path TEXT DEFAULT '',
  text TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'done',
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS fsg_idx_studio_assets ON fsg_studio_assets(story_id, kind);
CREATE INDEX IF NOT EXISTS fsg_idx_batch_items_q ON fsg_batch_items(queue_id, status);

CREATE TABLE IF NOT EXISTS fsg_conversations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  doubao_conversation_id TEXT DEFAULT '',
  doubao_section_id TEXT DEFAULT '',
  title TEXT NOT NULL DEFAULT '', mode TEXT NOT NULL DEFAULT 'chat',
  message_count INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0,
  last_active_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id INTEGER NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '',
  thinking_content TEXT DEFAULT '', mode TEXT NOT NULL DEFAULT 'chat',
  status TEXT NOT NULL DEFAULT 'done', error_msg TEXT DEFAULT '',
  attachments TEXT DEFAULT '', created_at INTEGER NOT NULL DEFAULT 0,
  generations TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS fsg_story_projects(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL, folder_name TEXT NOT NULL DEFAULT '',
  folder_path TEXT NOT NULL DEFAULT '', source_type TEXT NOT NULL DEFAULT 'text',
  source_text TEXT NOT NULL DEFAULT '', document_json TEXT NOT NULL DEFAULT '{}',
  auto_compose INTEGER NOT NULL DEFAULT 1, batch_id INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'draft',
  video_account_id INTEGER NOT NULL DEFAULT 0,
  video_model TEXT NOT NULL DEFAULT 'seedance_2.0_fast',
  video_ratio TEXT NOT NULL DEFAULT '9:16',
  created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_story_scenes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  story_id INTEGER NOT NULL, scene_no INTEGER NOT NULL,
  duration INTEGER NOT NULL DEFAULT 10, prompt TEXT NOT NULL DEFAULT '',
  shot_list_json TEXT NOT NULL DEFAULT '[]', characters_json TEXT NOT NULL DEFAULT '[]',
  selected_version INTEGER NOT NULL DEFAULT 0, fail_count INTEGER NOT NULL DEFAULT 0,
  manual_handle INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_story_scene_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scene_id INTEGER NOT NULL, version INTEGER NOT NULL,
  batch_item_id INTEGER NOT NULL DEFAULT 0, task_id INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'queued', file_path TEXT NOT NULL DEFAULT '',
  error_msg TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL DEFAULT 0, finished_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_script_sessions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL DEFAULT '', job_id TEXT NOT NULL DEFAULT '',
  base_url TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_script_messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'done', truncated INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS fsg_rescue_config(
  id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fsg_pp_config(
  id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS fsg_idx_msg_conv ON fsg_messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS fsg_idx_conv_acct ON fsg_conversations(account_id, last_active_at);
CREATE INDEX IF NOT EXISTS fsg_idx_scene_story ON fsg_story_scenes(story_id, scene_no);
CREATE INDEX IF NOT EXISTS fsg_idx_scene_ver ON fsg_story_scene_versions(scene_id, version);
"""

_lock = threading.RLock()
_conn = None

# 老库补列: CREATE TABLE IF NOT EXISTS 不会给已存在的表加列
_MIGRATE = (
    ('fsg_task_recovery', 'dialogue_conversation_id', "TEXT NOT NULL DEFAULT ''"),
    ('fsg_task_recovery', 'execution_json', "TEXT NOT NULL DEFAULT ''"),
    ('fsg_task_recovery', 'remote_id', "TEXT NOT NULL DEFAULT ''"),
    ('fsg_reference_assets', 'voice_audio', "TEXT DEFAULT ''"),
)


def db_file() -> str:
    # ⚠ paths.data_dir(sub) 会把 sub 当目录名建出来 —— 这里先要目录再拼文件名
    return os.path.join(paths.data_dir('fsg'), 'fsg.db')


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            path = db_file()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute('PRAGMA journal_mode=WAL')
            _conn.execute('PRAGMA foreign_keys=ON')
            _conn.executescript(_SCHEMA)
            for table, col, decl in _MIGRATE:
                cols = {r[1] for r in _conn.execute('PRAGMA table_info(%s)' % table)}
                if cols and col not in cols:
                    _conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, col, decl))
            _conn.commit()
        return _conn


def q(sql, args=()):
    with _lock:
        return conn().execute(sql, args).fetchall()


def q1(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def ex(sql, args=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur


def exmany(sql, seq):
    with _lock:
        c = conn()
        c.executemany(sql, seq)
        c.commit()


def setting(key, default=''):
    row = q1('SELECT value FROM fsg_settings WHERE key=?', (key,))
    return row['value'] if row else default


def set_setting(key, value):
    ex('INSERT INTO fsg_settings(key,value) VALUES(?,?) '
       'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, str(value)))


def reset():
    """清库(调试用)。"""
    with _lock:
        c = conn()
        for t in ('fsg_task_followups', 'fsg_task_actions', 'fsg_task_recovery',
                  'fsg_task_logs', 'fsg_tasks', 'fsg_reference_assets',
                  'fsg_canvas_runs', 'fsg_canvas_workspace', 'fsg_canvas_video_quota',
                  'fsg_accounts', 'fsg_proxies'):
            c.execute('DELETE FROM %s' % t)
        c.commit()

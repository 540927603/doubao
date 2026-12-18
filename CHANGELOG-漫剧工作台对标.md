# 漫剧工作台对标改造 · 改动清单

> 本文件由 `manifest.py` 脚本自动扫描生成，行号可直接定位核对。
> 仓库已于本次改造结束时 `git init` 并提交（commit `51605c3`），**此后每次改动都可 diff**。
> 改造前无版本控制、也无备份，故无法提供"改前 vs 改后"的逐行 diff；本清单 + git 基线是可回溯依据。

## 怎么自己核对

```bash
cd client-src
git log --oneline                      # 看基线 commit
git show --stat 51605c3               # 看这次改了哪些文件
git diff 51605c3 -- <文件>            # 之后每次改动的 diff

# 按本清单抽查某个锚点
grep -n "sb-ov-row" ui/index.html
grep -n "def compose_grids" app/storyboard_store.py
grep -n "def drama_start" app/bridge.py
```

## 改了什么（一句话版）

| 类别 | 内容 |
|---|---|
| **UI 5 项** | 分镜总览表（表/卡切换）、一键全流程配置弹窗、剧集两级（剧集库+集tab条）、资产形态变体（锁身份）、提示词方案（8 slot） |
| **新增页面 1 个** | 「短剧二创」（菜单：视频工具 → 短剧二创），含高光二创 + 裂变去重两个子页 |
| **新增子系统 1 个** | `app/drama_engine.py` 短剧二创引擎（扫集→静音→片头回顾→选段→吸附→切片→二创滤镜） |
| **新增能力 4 项** | 四宫格分镜图（本地 2×2 合成）、视频反推剧本、剧本资产库独立入口、全局 JS 异常自愈 |
| **打包 1 项** | whisper 二进制改按需下载 → 安装包瘦身约 70MB |
| **修复的既有 bug** | 浅色主题状态色不翻转（28 处硬编码 hex 收进令牌）、总览表资产缓存不失效、删资产/删作品留孤儿形态 |
| **自查发现并修的 bug** | 21 个（5 个功能级致命：打包后 `sys.executable()` 崩溃 / 取消后页面卡死 / 组件检测 ok 被吞 / 剧集「全部」只显示未归组 / 反推剧本无确认清空分镜） |

---


━━━ 【新增文件】短剧二创引擎  (app/drama_engine.py) 50 处
  31     VIDEO_EXTS = ('.mp4', '.mkv', '.ts', '.mov', '.avi', '.flv', '.m4v', '.webm',
  36     DEF_COUNT = 3
  37     DEF_MIN_SEC = 60
  38     DEF_MAX_SEC = 300
  39     DEF_MAX_OVERLAP = 1
  40     DEF_SNAP_SHIFT = 1.2        # 边界最多往静音中心挪几秒
  41     DEF_EDGE_TOL = 1.5          # 距片头/片尾多少秒内直接算边界
  42     DEF_SILENCE_DB = -40        # 静音判定阈值(dB)
  43     DEF_SILENCE_MIN = 0.25      # 最短静音段(秒)
  44     RECAP_TAIL_SEC = 15         # 上一集尾部取多少秒找回顾
  45     RECAP_HEAD_SEC = 10         # 本集头部取多少秒
  46     RECAP_MIN_SEC = 1.0
  47     RECAP_MAX_SEC = 8.0
  48     RECAP_R_THR = 0.88          # 波形相关阈值
  49     MAX_STICKERS = 3
  52     REMIX_PRESETS = {
  65     REMIX_FILTERS = {
  92     class DramaError(Exception):
  97     _CN_DIGITS = {'零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
  99     _CN_UNITS = {'十': 10, '百': 100}
  102    def cn2int(text: str) -> int:
  131    _RX_CN = re.compile(r'第\s*([0-9]{1,4}|[零〇一二两三四五六七八九十百]{1,5})\s*[集话話期回]')
  132    _RX_EP = re.compile(r'(?:^|[^a-z])(?:ep|e)[\s._-]{0,3}([0-9]{1,4})(?![0-9])', re.I)
  133    _RX_NUM_JI = re.compile(r'([0-9]{1,4})\s*[集话話期回]')
  134    _RX_ANY = re.compile(r'(?<![0-9])([0-9]{1,4})(?![0-9])')
  137    def parse_episode_index(name: str):
  203    def locate(tool: str) -> str:
  211    def tools_ok() -> dict:
  244    def probe_video(ffprobe: str, path: str) -> dict:
  279    def scan_episodes(src_dir: str, ffprobe: str = '') -> dict:
  354    _RX_SIL_START = re.compile(r'silence_start:\s*(-?[\d.]+)')
  355    _RX_SIL_END = re.compile(r'silence_end:\s*([\d.]+)')
  358    def detect_silence(ffmpeg: str, path: str, noise_db: int = DEF_SILENCE_DB,
  414    def detect_recap(ffmpeg: str, prev_path: str, cur_path: str,
  477    def detect_all_recaps(ffmpeg: str, items: list) -> dict:
  504    def transcribe(ffmpeg: str, wav_out: str, out_base: str,
  545    _RX_SRT_TIME = re.compile(r'(\d+):(\d+):(\d+)[,.](\d+)')
  548    def parse_srt(srt_path: str) -> list:
  606    def score_spans(items: list, silences_map: dict, count: int = DEF_COUNT,
  722    def snap_point(silences: list, t: float, dur: float,
  746    def snap_spans(spans: list, items: list, silences_map: dict,
  780    def has_audio_stream(ffprobe: str, path: str) -> bool:
  808    def sp_start_ep(span):
  812    def sp_end_ep(span):
  816    def cut_span(ffmpeg: str, ffprobe: str, span: dict, items: list, out_dir: str,
  920    def build_remix_args(opts: dict) -> dict:
  953    def target_size(probe: dict, opts: dict) -> tuple:
  970    def build_video_filter(opts: dict, w: int, h: int) -> str:
  1008   def remix_clip(ffmpeg: str, src: str, out: str, opts: dict, w: int, h: int,
  1077   def fission_variants(total_sec: float, cut_min: float, cut_max: float,

━━━ 分镜存储层 新增表/方法  (app/storyboard_store.py) 33 处
  63     PROMPT_SLOTS = (
  73     PROMPT_SLOT_KEYS = tuple(k for k, _l, _d in PROMPT_SLOTS)
  103    CREATE TABLE IF NOT EXISTS sb_asset_variants (
  117    CREATE TABLE IF NOT EXISTS sb_prompt_profiles (
  124    CREATE TABLE IF NOT EXISTS sb_prompt_slots (
  130    CREATE TABLE IF NOT EXISTS sb_series (
  288    c.execute("ALTER TABLE sb_asset_variants ADD COLUMN img_task_id"
  294    c.execute("ALTER TABLE sb_projects ADD COLUMN series_id"
  340    def get_variant(self, variant_id) -> dict:
  346    def list_variants(self, asset_id) -> list:
  352    def list_project_variants(self, project_id) -> list:
  362    def add_variant(self, asset_id, name, shot_from=0, shot_to=0,
  389    def mark_variant_img_queued(self, variant_id, task_id: int) -> None:
  394    def settle_variant_image(self, variant_id, task_id: int, status: str,
  434    def update_variant(self, variant_id, **fields) -> None:
  460    def delete_variant(self, variant_id) -> None:
  465    def pick_variant(self, variants: list, shot_no) -> dict:
  487    def list_prompt_profiles(self) -> list:
  504    def get_prompt_profile(self, profile_id) -> dict:
  510    def create_prompt_profile(self, name: str, slots: dict = None,
  528    def save_prompt_profile(self, profile_id, name=None, slots=None) -> dict:
  551    def delete_prompt_profile(self, profile_id) -> dict:
  563    def apply_prompt_profile(self, project_id, profile_id) -> dict:
  587    def project_prompts(self, project_id) -> dict:
  599    def project_grids(self, project_id) -> list:
  603    def compose_grids(self, project_id, ffmpeg: str = '',
  656    def grid_for_shot(self, project_id, shot_id) -> dict:
  665    def create_series(self, name: str) -> int:
  675    def rename_series(self, series_id, name: str) -> dict:
  684    def delete_series(self, series_id) -> dict:
  697    def list_series(self) -> list:
  706    def get_series(self, series_id) -> dict:
  1002   def clear_shots(self, project_id) -> int:

━━━ 桥层 新增 API  (app/bridge.py) 25 处
  4310   def sb_series_list(self) -> dict:
  4315   def sb_series_create(self, name: str) -> dict:
  4322   def sb_series_rename(self, series_id, name: str) -> dict:
  4328   def sb_series_delete(self, series_id) -> dict:
  4337   def save_text_file(self, file_name: str, content: str) -> dict:
  4366   def pick_text_file(self) -> dict:
  4394   def sb_reverse_from_video(self, video_file: str, duration: float = 0,
  4470   def sb_grid_compose(self, project_id) -> dict:
  4481   def sb_prompt_profiles(self) -> dict:
  4489   def sb_prompt_profile_create(self, name: str, slots=None) -> dict:
  4496   def sb_prompt_profile_save(self, profile_id, name=None, slots=None) -> dict:
  4502   def sb_prompt_profile_delete(self, profile_id) -> dict:
  4510   def sb_prompt_profile_apply(self, profile_id, project_id) -> dict:
  4520   def sb_asset_variants(self, asset_id) -> dict:
  4634   def log_client_error(self, message: str) -> dict:
  4644   def select_directory(self) -> dict:
  4665   def drama_tools_ok(self) -> dict:
  4673   def drama_scan(self, src: str) -> dict:
  4684   def drama_analyze(self, src: str) -> dict:
  4770   def drama_status(self) -> dict:
  4790   def drama_cancel(self) -> dict:
  4807   def drama_start(self, src: str, out_dir: str, count: int = 3,
  4940   def drama_fission_plan(self, file_path: str, cut_min: float, cut_max: float,
  4959   def drama_fission_run(self, file_path: str, cut_min: float, cut_max: float,
  4997   def drama_open_folder(self, path: str) -> dict:

━━━ 一键成片编排器 改动  (app/sb_orch.py) 24 处
  64     self._run_ai = True          # 勾了才跑 AI 分镜阶段(空表时)
  66     self.max_attempts = MAX_ATTEMPTS   # 每镜最大尝试次数(1 + 视频重试次数)
  67     self.asset_retry = 0             # 资产概念图重试次数
  74     def start(self, project_id: int, engine: str = 'doubao',
  78     run_ai: bool = True, retry_img: int = 0,
  99     if not shots and not run_ai:
  113    self._run_ai = bool(run_ai)
  115    self.max_attempts = 1 + max(0, min(MAX_RETRY, int(retry_video or 0)))
  116    self.asset_retry = max(0, min(MAX_RETRY, int(retry_img or 0)))
  120    self._save_orch(stage='ai' if (not shots and self._run_ai) else 'assets', error='',
  124    gen_assets=self._gen_assets, run_ai=self._run_ai,
  125    max_attempts=self.max_attempts, asset_retry=self.asset_retry,
  200    self._run_ai = bool(orch.get('run_ai', True))
  203    self.max_attempts = max(1, int(orch.get('max_attempts') or MAX_ATTEMPTS))
  204    self.asset_retry = max(0, min(MAX_RETRY, int(orch.get('asset_retry') or 0)))
  206    self.max_attempts = MAX_ATTEMPTS
  207    self.asset_retry = 0
  248    if self._attempts.get(sid, 1) < self.max_attempts and not self._cancel:
  304    for attempt in range(self.asset_retry + 1):
  319    raise ValueError('概念图下载失败')
  324    if attempt >= self.asset_retry:
  329    % (a.get('name'), attempt + 1, self.asset_retry, e))
  366    and self._attempts.get(s['id'], 0) < self.max_attempts]
  550    self._log('概念图下载失败: %s' % e)

━━━ 语音识别 按需下载  (app/whisper_asr.py) 10 处
  136    def bin_dir() -> str:
  157    BIN_MIRRORS = (
  170    VC_DLLS = ('msvcp140.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'vcomp140.dll')
  177    def binary_ready() -> bool:
  197    def _ensure_vc_runtime(dest: str) -> None:
  228    def _magic_ok(path: str, magic: bytes) -> bool:
  237    def download_binary(progress_cb=None, cancel_evt=None) -> str:
  273    def _download_zip(url: str, dest: str, progress_cb=None, cancel_evt=None) -> None:
  315    def _extract_binary(zip_path: str, dest: str) -> None:
  348    def ensure_binary(progress_cb=None, cancel_evt=None) -> str:

━━━ 本地作业 改动  (app/local_jobs.py) 2 处
  784    def _ensure_binary(self, job, base_pct, span_pct):
  811    cli = self._ensure_binary(job, base_pct, asr_span * 0.12)

━━━ 打包脚本 改动  (build_exe.py) 3 处
  546    # 2026-12-11: whisper 改为按需下载, 不再要求进包(这里故意不校验)
  991    # 2026-12-11: whisper 二进制改成客户端按需下载, 不再随安装包分发 →
  1136   # 2026-12-11: whisper 二进制不再进安装包 —— 语音识别只是「智能字幕 / 文案提取 /

━━━ 前端 新增 state/函数  (ui/app.js) 26 处
  505    series: [], seriesId: 0, siblings: [],
  521    prDlg: false, prRows: [], prSlotDefs: [], prCurrent: null, prSaving: false,
  524    vDlg: false, vAsset: null, vRows: [], vLoading: false, vSaving: false,
  549    viewMode: 'cards',      // 分镜时间线视图: cards 竖排卡片 | table 总览表(2026-12-11)
  550    gridBusy: false,         // 四宫格分镜图合成中(2026-12-11)
  551    reverseBusy: false,      // 视频反推剧本进行中
  573    dr: {
  582    _pollTimer: null,       // 二创轮询定时器(单一轮询源, 2026-12-11)
  7179   function sbPromptPick(p) {
  7186   function sbPromptNew() {
  7251   function sbVariantOpen(a) {
  7270   function sbVariantNew() {
  7298   function sbVariantEdit(v) {
  7332   function sbVariantLockIdentity(v) {
  7338   function sbVariantRange(v) {
  7385   function drOnEvent(p) {
  7430   function drDur(sec) {
  7547   function drResetOpts() {
  7614   function sbSeriesOpen(s) {
  7656   function sbSiblingGo(pid) {
  7661   function sbSiblingMove(dir) {
  8190   function sbShotAssets(s) {
  8225   function sbViewModeSet(v) {
  8718   function sbOrchCfgOpen() {
  8735   function sbOrchCfgClose() {
  8739   function sbOrchCfgCost() {

━━━ 前端 新增 UI 区块  (ui/index.html) 12 处
  2944   <div class="sb-series-bar">
  2990   <div class="sb-ep-tabs" v-if="sb.siblings.length > 1">
  3021   <button class="btn" @click="sbPromptOpen" title="提示词方案: 一套方案 = 多个 slot 的提示词, 换题材整套换">
  3131   <button class="btn sm" @click="sbReverseOpen" :disabled="sb.reverseBusy"
  3134   <button class="btn sm" @click="sbGridCompose" :disabled="sb.gridBusy"
  3163   <div class="sb-ov-hd">
  3173   <div v-for="(s, i) in sb.shots" :key="s.id" class="sb-ov-row" :class="'st-' + s.status">
  3644   <x-modal v-model="sb.prDlg" title="提示词方案" width="820px">
  3687   <x-modal v-model="sb.vDlg" :title="'形态 · @' + (sb.vAsset ? (sb.vAsset.name || '') : '')" width="660px">
  3751   <x-modal v-model="sb.seriesDlg" :title="sb.seriesDlgId ? '重命名剧集' : '新建剧集'" width="420px">
  3767   <x-modal v-model="sb.orchCfg.dlg" title="🎬 一键全流程" width="720px">
  5163   <div v-else-if="page==='drama'" class="page">

━━━ 主题样式 新增令牌/组件  (ui/vendor/t15-theme.css) 76 处
  44     --violet: #a78bfa;          /* 之前只在使用处写 var(--violet, #a78bfa) 兜底, :root 没定义 */
  45     --ok-t: #7ee2a8;            /* 已完成 / 成功 文字 */
  48     --info-t: #8ab4ff;          /* 生成中 / 进行中 文字 */
  51     --bad-t: #ffb3c2;           /* 失败 文字 */
  54     --warn-t: #ffd58a;          /* 提示 / 金色 tag 文字 */
  1894   .sb-ov { margin-top: 12px; }
  1895   .sb-ov-hd, .sb-ov-row {
  1901   .sb-ov-hd {
  1905   .sb-ov-row {
  1909   .sb-ov-row:hover { background: rgba(0, 229, 192, .05); border-color: rgba(0, 229, 192, .14); }
  1910   .sb-ov-row.st-done { border-left: 3px solid var(--ok); }
  1911   .sb-ov-row.st-queued { border-left: 3px solid var(--info-t); }
  1912   .sb-ov-row.st-failed { border-left: 3px solid var(--bad); }
  1913   .sb-ov-row .c1 { display: flex; flex-direction: column; gap: 3px; align-items: flex-start; min-width: 0; }
  1914   .sb-ov-row .c2 { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  1915   .sb-ov-row .c8 { display: flex; gap: 4px; justify-content: flex-end; flex-wrap: wrap; }
  1960   .sb-series-bar { display: flex; flex-wrap: wrap; gap: 7px; margin: 10px 0 4px; }
  1961   .sb-series-chip {
  1967   .sb-series-chip:hover { border-color: rgba(0, 229, 192, .45); background: rgba(0, 229, 192, .06); }
  1968   .sb-series-chip.on {
  1972   .sb-series-chip .n {
  1976   .sb-series-chip .ops {
  1979   .sb-series-chip .ops:hover { opacity: 1; background: rgba(255, 255, 255, .1); }
  1980   .sb-series-chip .ops.danger:hover { background: var(--bad-b); color: var(--bad-t); }
  1981   .sb-series-chip.add { border-style: dashed; color: var(--muted); }
  1983   .sb-ep-tabs {
  1988   .sb-ep-tabs::-webkit-scrollbar { height: 4px; }
  1995   .sb-ep-tab {
  2001   .sb-ep-tab:hover { background: rgba(0, 229, 192, .06); color: var(--text); }
  2002   .sb-ep-tab.on {
  2006   .sb-ep-tab .pg { width: 6px; height: 6px; border-radius: 50%; background: var(--muted2); flex: none; }
  2007   .sb-ep-tab .pg.done { background: var(--ok); box-shadow: 0 0 6px var(--ok); }
  2010   .sb-variant-list { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
  2011   .sb-variant {
  2015   .sb-variant-img {
  2019   .sb-variant-img.inline { width: 54px; display: inline-block; vertical-align: middle; margin-right: 6px; }
  2020   .sb-variant-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
  2021   .sb-variant-img .skl { width: 100%; height: 100%; }
  2022   .sb-variant-img .noimg {
  2026   .sb-variant-bd { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 5px; }
  2027   .sb-variant-bd .t1 { display: flex; align-items: center; gap: 7px; font-size: 13px; font-weight: 650; color: v
  2028   .sb-variant-bd .t2 {
  2033   .sb-variant-bd .acts { display: flex; gap: 8px; margin-top: auto; }
  2034   .sb-variant-form { margin-top: 14px; padding-top: 12px; border-bottom: 1px solid var(--line-soft); }
  2037   .dr-items { display: flex; flex-direction: column; gap: 4px; margin-top: 10px;
  2039   .dr-item {
  2043   .dr-item .no { font-weight: 700; color: var(--a1); min-width: 52px; }
  2044   .dr-item .nm { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis;
  2046   .dr-item .dim { color: var(--muted2); font-size: 11px; }
  2047   .dr-bar { display: flex; align-items: center; gap: 10px; margin-top: 12px; }
  2048   .dr-bar .bar { flex: 1; height: 6px; border-radius: 999px; overflow: hidden;
  2050   .dr-bar .fill { height: 100%; border-radius: 999px;
  2052   .dr-bar .txt { font-size: 12px; color: var(--text2); }
  2053   .dr-stickers { display: flex; flex-direction: column; gap: 6px; }
  2054   .dr-sticker { display: flex; align-items: center; gap: 6px; }
  2055   .dr-sticker .inp { flex: 1; }
  2056   .dr-sticker .inp[type="number"] { flex: none; }
  2059   .sb-pr { display: grid; grid-template-columns: 190px 1fr; gap: 16px; }
  2060   .sb-pr-list { min-width: 0; }
  2061   .sb-pr-item {
  2066   .sb-pr-item:hover { background: rgba(0, 229, 192, .06); color: var(--text); }
  2067   .sb-pr-item.on {
  2071   .sb-pr-item .nm { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  2072   .sb-pr-item .ops { opacity: .45; padding: 0 3px; }
  2073   .sb-pr-item .ops:hover { opacity: 1; }
  2074   .sb-pr-item .ops.danger:hover { color: var(--bad-t); }
  2075   .sb-pr-edit { min-width: 0; }
  2076   .sb-pr-slots { display: flex; flex-direction: column; gap: 9px; margin-top: 10px;
  2078   .sb-pr-slot .lb { display: block; font-size: 11.5px; color: var(--text2); margin-bottom: 4px; }
  2079   .sb-pr-slot .lb .opt { font-size: 10.5px; }
  2080   .sb-pr-slot textarea { resize: vertical; }
  2250   --violet: #7b5cff;
  2251   --ok-t: #0e8a54;
  2254   --info-t: #2563eb;
  2257   --bad-t: #cf3d47;
  2260   --warn-t: #a06a10;

============================================================
合计锚点 261 处


## 2026-12-18 · RB 国内版任务: 退积分 + 出片同时成立(实时事件通道)

**问题**: RB国内版任务(minimax h3 文戏)跑完是「退积分成立、成片拿不到」,
最后报 `RuntimeError: 免费通道跑不通: 没有可用账号`。

**根因(逐行对齐厂商 0.4.60 `lsd/asar/web-task-runtime.decoded.js` 定位)**:

1. 厂商取原件走的是 `POST /task/connect` 返回的 `data.netWssSvc` → 连 WebSocket →
   收 `'executed'` 事件里的 `cos_url`。我们此前只有浏览器通道, 而 ComfyUI iframe
   的匹配写成了大小写敏感的 `'/comfyui'`(真实 URL 是 `/comfyUI.html`)→
   浏览器**从来没挂上实例**, 事件一条也收不到。
2. 任务一失败 RH 立刻回收实例 → 事后 `GET /history/<taskId>` 返回 `{}`、
   `GET /view?...` 返回 404。**只有建单时就挂上事件流才抓得到原件。**

**改动(锚点可直接 grep 核对)**:

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_task_ws.py` | `def run_task_ws` | 新增: 纯 HTTP + WebSocket 取件通道(网页通道建单 → `/task/connect` 取 `netWssSvc` → 收 `executed` → 按厂商 `originalUrls` 规则取 `cos_url` 原件 → 兜底 `/view`) |
| `app/rb_task_ws.py` | `class _StdWS` | 纯标准库 WebSocket 客户端(**握手必须 CRLF**, 用 LF 会被 nginx 直接掐断); 装了 `websockets` 就用它, 没装也能跑 → **零新依赖** |
| `app/rb_task_ws.py` | `def original_urls` | 厂商 `output-media.js originalUrls` 移植: 优先 `storageUrl`/`cos_url`, 要求文件名一致 + 落在 `/output/` + 不带 `format`/`force_size`/`preview`/`x-tos-process`/`imageMogr2` 这些加水印的参数 |
| `app/rb_client.py` | `def task_progress_connect` | 厂商同款: 建单后再 `/task/connect` 才拿得到 `netWssSvc` |
| `app/rb_client.py` | `def delete_task` / `def cleanup_tasks` | RH 账号只留约 10 条任务历史, 满了直接 `CREATE_MAX_TASKS_LIMIT` → 建单前先清已终态旧任务 |
| `app/rb_client.py` | `def submit_workflow` | 支持复用 `client_id` 并回传 `ws_url`; 撞 `CREATE_MAX_TASKS_LIMIT` 自动清理后重试 |
| `app/rb_client.py` | `def instance_history` | 厂商 `web-session taskHistory` 同款(`/history/<taskId>?Rh-Comfy-Auth=..&Rh-Identify=..&workflowId=..`) |
| `app/engine/ai_rb.py` | ③·5 取原件通道 | 取件通道改为「实时事件 WebSocket」优先, 浏览器通道降为兜底; **退积分模式下拿不到成片就直接失败, 绝不回落会扣分的 API 通道** |
| `app/rb_web_run.py` | `DEADLINE_SEC` | 删掉假「点运行」逻辑(原来只 evaluate 了 `#app`, 根节点其实是 `#appVue`, 还写了误导日志); ComfyUI iframe 匹配改大小写不敏感; 超时 420s → 3600s |
| `ui/app.js` | `rb_ws: '1'` | 前端默认走实时事件通道, 浏览器通道默认关闭 |

**验收**(账号 18520314905, minimax h3 文戏 5 秒, 真任务):

- 退积分成立: 净消耗 **0.00 分**(赠送桶 30.0 → 30.0)
- 出片成立: **1664x928 / 24fps / 5.17s / 带音轨 / 2.1MB**, 水印相关度 **0.344(无水印)**
- `websockets` 库路径与**纯标准库**路径各跑通一次
- 回归自检: `scripts/t15_rb_h3_check.py`(三档工作流 + 退积分链守卫, 全通)
- 端到端验收: `scripts/t15_rb_refund_check.py`(`rb_ws=1`)

## 2026-12-18 · RB 国内版任务: 无水印视频(还原厂商取原件机制)

**问题**: RB 国内版(minimax h3)虽然「退积分 + 出片」都成立了, 但交付给客户的 mp4
左上角带「RunningHub AI生成」水印(真实像素验证: 左上角 420x70 区标准差 21.8~45.1)。

**根因(逐行对齐厂商 RunningHub 0.4.60 源码定位, 不是猜)**:

1. **RH 只给 `output/` 目录的产物加「RunningHub AI生成」水印**, `temp/` 目录的件是干净原件。
   厂商 `lsd/real/0.4.60-src/h3-quality-civil.json` 的主输出节点 148
   (`VHS_VideoCombine`, prefix `AnimateDiff`) 的 `save_output` 就是 **false**
   → ComfyUI 把 mp4 写进 **temp/**, 绕开 output/ 的水印。
   我们 `app/rb_h3.py` 的 `_normalize_for_rh` 却强制把它改成 **true** → 落进 output/ → 带水印。
2. **厂商只认「第一个写出者」**: `workflow-analyzer.js` 用
   `outputs = writers.filter(n => !trace(sources(n, /^(images|video)$/), isVideoWriter).found.length)`
   判定「消费 H3 输出的那个 VideoCombine」= 节点 148, 写进 `primaryNodeIds=['148']`;
   `workflow-output-policy.js` 再把下游写入者(哨兵 299 / RH 原生保存节点 300)划成 `tailNodes`,
   并置 `strictPrimary:true` —— 下游产物**不能替换**交付物。
3. **取件地址**: `output-media.js originalUrls` 只认**不带转码参数**的存储地址
   (`format`/`force_size`/`preview`/`x-tos-process`/`imageMogr2` 才是加水印的那几个参数),
   兜底是 `automation.js:2583 viewUrl` 的 `/view?filename&subfolder&type`
   (厂商注释: 「不带 format / preview / force_size 这些参数, 拿到的就是输出文件原样的字节」)。

**实测(真实像素, 服务器 cv2 + ffmpeg)**:

| 文件 | 分辨率 | 档位 | 码率 | 音轨 | 左上角 std | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| 厂商 temp 件 | 1504x832 | 1.2MP | 8.87 Mbps | 有 | **5.8** | **无水印(完整 mp4, 不是预览)** |
| 厂商 output 件 | 1664x928 | 1.5MP | 4.00 Mbps | 有 | 45.1 | 有水印 |
| 我们 output 成片 | 1664x928 | 1.5MP | 3.09 Mbps | 有 | 21.8 | 有水印 |

(分辨率差异只是两次运行的清晰度档位不同, 厂商图里的 megapixels 对照表:
1.2MP=1504x832 / 1.5MP=1664x928 —— temp/ 是**同档位的完整成片**, 不是降档预览。)

**改动(锚点可直接 grep 核对)**:

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_h3.py` | `_normalize_for_rh` | 主输出节点**恢复厂商的 `save_output=false`**(原来强制 true = 水印的根因); 哨兵 299 仍保持 true |
| `app/rb_task_ws.py` | `def pick_primary` | 对齐厂商 `strictPrimary`: 只认主写出者(节点 148)的产物, 其余(tailNodes)降级; 主节点多个地址时 **temp 原件优先于 output** |
| `app/rb_task_ws.py` | `def original_urls` | 厂商逐行: `kind=='temp'` 放行 `/temp|output/`, 否则只认 `/output/` |
| `app/rb_task_ws.py` | `def view_url` | 厂商 `viewUrl` 同款: 只带 `filename/subfolder/type` + `Rh-Comfy-Auth/Rh-Identify`, **不再带** `format/frame_rate/fullpath`(带了会被转码成带水印的预览) |
| `app/rb_task_ws.py` | `_handle_message` | 事件里的 `kind` 按厂商 `automation.js:2615` 算: `type=='output'` → `original`, 否则 `temp` |
| `app/rb_task_ws.py` | 下载日志 | 标出原件来源目录(`temp` = 无水印原件 / `output` = RH 会加水印) |
| `app/engine/ai_rb.py` | 取件通道 | **去掉本地去水印**(`_maybe_delogo` 调用点与函数一并删除): 无水印必须从 RH 的 temp/ 原件拿, 不在本地压编码 |
| `scripts/t15_rb_nowm_check.py` | 新增 | 端到端验收: ①prompt 的 save_output=false ②事件里 type=temp 且 cos_url 落 /temp/ ③成片左上角 std<=15 ④净扣分 0.00 |

**验收状态**: 代码与自检已通过(`scripts/t15_rb_h3_check.py` 全绿); 真实成片验收待新账号
(原账号 18520314905 被 RH 风控限制登录: `code=333 账号违反用户协议，已被限制登录`,
且服务端已把该账号所有 token 作废: `code=412 TOKEN_INVALID`)。

## 2026-12-18 · RB 账号治理(每日次数上限 / 选号 / 单号单任务 / 封号状态)

**背景**: RH 因为建单太频繁把账号封了 —— 登录返回 `code=333 账号违反用户协议，已被限制登录`,
且服务端把该号所有 token 作废(所有接口 `code=412 TOKEN_INVALID`)。之前一个号一天能建十条单,没有任何上限。

**改动(锚点可直接 grep 核对)**:

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_guard.py` | 新增 | 账号治理模块: 每日上限(默认 8/0=不限)、跨天归零、健康判定、单账号单任务锁、选号(自动/指定) |
| `app/engine/ai_rb.py` | `def run` | 选号改走 `rb_guard.pick_account()`: 自动挑健康+空闲的号, 指定则校验(不合格直接报原因) |
| `app/engine/ai_rb.py` | `mark_daily_use` / `mark_banned` | 建单成功→今日用量+1(并上报服务器); 风控文案→标封号并停止派单 |
| `app/engine/ai_rb.py` | `_run_with_account` | 回写“这条任务实际用了哪个号”→任务 params |
| `app/rb_health.py` | `HEALTH_BANNED` | 新增封号状态; `classify_from_error` 封号判定放最前(否则封号后的 412 TOKEN_INVALID 会被误判成“登录态过期”, 让人反复重登越试越封) |
| `app/bridge.py` | `rb_accounts` / `rb_account_limit` | 账号列表带出每日上限/今日已用/封号; 新增设每日次数接口 |
| `app/rb_web_run.py` | `_profile_key` | **Chrome profile 按账号隔离**(原来只按平台 → 多号并发时 cookie 互相覆盖) |
| `app/rb_browser.py` | `fetch_output` | profile 同样按账号隔离 |
| `ui/index.html` | RB 任务列表 | 加「账号」列; 表单加 RB 账号下拉(默认自动); 账号表加「今日用量」可编辑列 |
| `ui/app.js` | `rbTaskAccount` / `rbUsableAccounts` / `rbSetAccLimit` | 前端助手函数; 提交前校验指定号(健康/封号/超上限) |
| `scripts/t15_rb_guard_check.py` | 新增 | 账号治理自检(30 项, 全绿) |
| `scripts/t15_rb_guard_e2e.py` | 新增 | 端到端模拟验证(7 个真实场景) |

**验收**: 账号治理自检 30 项全绿; 端到端模拟 7 场景全绿; 旧回归 `scripts/t15_rb_h3_check.py` 全绿(三档工作流 245 个 prompt 节点 + 退积分链守卫); `node --check ui/app.js` 通过。

## 2026-12-18 · RH 任务清理 + 在途超时判失败(解决「工作流任务超 10 个」上限)

**背景**: RH 每个账号只留 ~10 条任务历史, 满了建单直接被拒(`CREATE_MAX_TASKS_LIMIT`,
实测 `/task/list` 只回 10 条, 第 11 条建不了单)。我们的退积分模式是「建单→拿文件→走人」,
任务在 RH 上一直挂「生成中」, 每跑一次就多占一条 → 很快就把账号的 10 条额度占满。
同时: 卡住的任务(超过 1 小时还没拿到视频)会一直占着账号, 界面看着「这个号一直在跑任务」。

**改动(锚点可直接 grep 核对)**:

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_guard.py` | `mark_inflight` / `clear_inflight` / `inflight_of` / `inflight_snapshot` | **在途任务登记**: 建单成功→拿到视频之间, 这个号被占着 |
| `app/rb_guard.py` | `release_local_task` | 看门狗判失败时按本地任务号放号(工作线程卡死, 它自己的 finally 跑不到) |
| `app/rb_guard.py` | `sweep_inflight` | **在途超过 1 小时 → 判失败**(超过 1 小时还没拿到视频肯定不正常) |
| `app/rb_client.py` | `_task_age` | 任务年龄解析(`YYYY-MM-DD HH:MM:SS` / epoch 秒 / epoch 毫秒) |
| `app/rb_client.py` | `purge_account_tasks` | 建单前清理: 卡死超 1 小时还在跑的 → cancel+delete; 已终态的历史 → 只留最近 3 条 |
| `app/engine/ai_rb.py` | `_drop_rh_task` | **先 cancel 再 delete**: 拿到视频、失败、超时, 任何收尾都把 RH 上那条任务删掉 |
| `app/engine/ai_rb.py` | `_mark_inflight` | 建单后登记在途 + 把 task_id 落库(崩了/判失败时知道该删哪条) |
| `app/engine/ai_rb.py` | `_sweep_inflight` | 选号前清扫超时在途任务 |
| `app/engine/ai_rb.py` | `_run_web_workflow` / `_run_web_workflow_body` | 网页通道拆出外壳: 成功/失败都在 finally 里删 RH 任务 |
| `app/engine/ai_rb.py` | `run` | 失败兜底: 从在途登记里取出 RH task_id 并删掉 |
| `app/queue_manager.py` | `STALE_LIMIT` / `sweep_stale` | ai_rb 跑超 60 分钟判失败(已有); 判失败后回调 `stale_hook` 清场 |
| `app/queue_manager.py` | `_notify_stale` | 判失败后把任务号与 params 交给清场回调 |
| `app/bridge.py` | `_on_rb_stale` | 清场: 删掉 RH 上那条任务 + 释放账号占位 |
| `scripts/t15_rb_task_cleanup_check.py` | 新增 | 自检(在途登记/超时判失败/看门狗回调/成功失败都删/建单前清理/时间解析) |

**验收**: `t15_rb_task_cleanup_check.py` 全绿; `t15_rb_h3_check.py` 全绿并新增两条断言
(建单前有清理、拿到视频后有删任务); `t15_rb_guard_check.py` / `t15_rb_guard_e2e.py` 全绿。

## 2026-12-18 · 「无水印成片 + 退积分」契约核对(发现并修掉两处真问题)

**终极目标**: 一次任务同时满足 ①成片无水印 ②退积分(0 消耗)。这次逐环节核对, 发现两处真问题。

### 问题 1: 网页通道取件一直找错目录(拿不到无水印原件)

`rb_client.comfy_view` 把 `type` 写死成 `'output'` —— 而无水印原件在 **temp/**
(VHS 在 `save_output=false` 时把成片写进 temp/, RH 只给 output/ 目录的产物盖
「RunningHub AI生成」水印)。结果: 网页通道的容器取件永远找不到原件, 只能退回带水印的 TOS 件。

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_client.py` | `comfy_view` | 新增 `type` 参数(temp/output) |
| `app/rb_client.py` | `raw_output` | **先取 temp/ 再退 output/** |
| `app/engine/ai_rb.py` | `_comfy_pick_output` | 同上: 先 temp 后 output |

### 问题 2: 退积分守卫放行了「主输出被旁路」的图

`check_refund_contract` 第③条查的是「有没有 `save_output=True` 的 VideoCombine」—— 但 2026-12-18
起主输出改成了 `save_output=false`, 满足这条的其实是**哨兵**。于是主输出被旁路也照样放行,
结果就是「退积分成功、但没有成片」, 终极目标两头都不成立。

| 文件 | 锚点 | 改动 |
| --- | --- | --- |
| `app/rb_h3.py` | `check_refund_contract` | 补③成片来源节点在跑(视频档=主输出 VideoCombine / 图片档=PreviewImage); 补④视频档主输出必须 `save_output=false` |
| `scripts/t15_rb_nowm_contract_check.py` | 新增 | 「无水印+退积分」契约核对(七档工作流 + 四种破坏必须拒绝 + temp 取件 + 无本地去水印) |

### 核对结论(静态, 不需要真账号)

| 环节 | 结论 |
| --- | --- |
| 主输出 `save_output` | 四个视频档均为 **false** → 落 temp/ → 无水印原件 ✓ |
| 提交给 RH 的 prompt | 主输出节点 `inputs.save_output=false` ✓(执行时才落 temp/) |
| 退积分机关 | 七档哨兵 `mode=0` + 有输入连线 + `save_output=true`; 发布节点 `mode=0` ✓ |
| 成片来源 | 视频档主输出 `mode=0` + 有输入连线; 图片档 `PreviewImage` 在跑 ✓ |
| 取件 | `pick_primary` 把 temp 排第一; `view_url` 带 `type=temp` 且不带 format/preview ✓ |
| 本地去水印 | 全链路无任何去水印调用(无水印靠 RH 的 temp/ 机制) ✓ |

**验收**: `t15_rb_nowm_contract_check.py` 全绿; `t15_rb_h3_check.py` / `t15_rb_task_cleanup_check.py` /
`t15_rb_guard_check.py` / `t15_rb_guard_e2e.py` 全绿。

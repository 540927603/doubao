/* ============================================================
   test15 EXE 客户端前端 · PRISM v5 (2026-10-31 图标系统升级)
   - 移除 emoji 图标(Windows 下观感 low), 换内置 SVG 线性图标(x-ico, lucide 风)
   - 业务逻辑(桥调用/事件流/拼装)与既有版本一致
   ============================================================ */
const { createApp, reactive, toRefs, computed, onMounted, watch } = Vue;

let _toastSeq = 0;

/* 线性图标库(24x24, stroke=currentColor) */
const ICO = {
  // 2026-11-27 补 3 个缺失图标(file/copy/play 之前没在表里 → 渲染成空 svg, 图标区一片空白)
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="14" y2="17"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  play: '<polygon points="5 3 19 12 5 21 5 3"/>',
  home: '<path d="M3 12l9-9 9 9"/><path d="M5 10v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V10"/>',
  chev: '<polyline points="6 9 12 15 18 9"/>',
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
  chat: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
  film: '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 4v16M17 4v16M2 9h20M2 15h20"/>',
  layers: '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
  scale: '<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="M7 21h10"/><path d="M12 3v18"/><path d="M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2"/>',
  key: '<path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/>',
  folder: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>',
  refresh: '<path d="M23 4v6h-6"/><path d="M1 20v-6h6"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10"/><path d="M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/>',
  zap: '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>',
  gem: '<path d="M6 3h12l4 6-10 13L2 9z"/><path d="M2 9h20"/><path d="M12 22L8 9"/><path d="M12 22l4-13"/>',
  alert: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>',
  lock: '<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
  volume: '<path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/>',
  captions: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 12h4"/><path d="M6 16h8"/><path d="M14 12h4"/>',
  plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
  x: '<path d="M18 6L6 18"/><path d="M6 6l12 12"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/>',
  smartphone: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>',
  clipboard: '<path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><rect x="8" y="2" width="8" height="4" rx="1"/>',
  cookie: '<circle cx="12" cy="12" r="9"/><path d="M8.5 8.5h.01"/><path d="M15.5 10h.01"/><path d="M10 15.5h.01"/><path d="M14 14h.01"/><path d="M12 11h.01"/>',
  package: '<path d="M16.5 9.4L7.55 4.24"/><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><path d="M3.27 6.96L12 12.01l8.73-5.05"/><path d="M12 22.08V12"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
  monitor: '<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8"/><path d="M12 17v4"/>',
  maximize: '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/>',
  brush: '<path d="M9.06 11.9l8.07-8.06a2.85 2.85 0 1 1 4.03 4.03l-8.06 8.08"/><path d="M7.07 14.94c-1.66 0-3 1.35-3 3.02 0 1.33-2.5 1.52-2 2.02 1.08 1.1 2.49 2.02 4 2.02 2.2 0 4-1.8 4-4.04a3.01 3.01 0 0 0-3-3.02z"/>',
  avatar: '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="10" r="3"/><path d="M6.8 19.2a6.5 6.5 0 0 1 10.4 0"/><path d="M17.5 8.5h.01"/>',
  music: '<path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
  // 算力(闪电币): 个人中心余额/价格/流水
  coin: '<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>',
  receipt: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1z"/><path d="M8 7h8"/><path d="M8 11h8"/><path d="M8 15h5"/>',
  // 爆品复刻(AI 魔棒, lucide wand-2)
  wand: '<path d="M15 4V2"/><path d="M15 16v-2"/><path d="M8 9h2"/><path d="M20 9h2"/><path d="M17.8 11.8L19 13"/><path d="M17.8 6.2L19 5"/><path d="M12.2 6.2L11 5"/><path d="m3 21 9-9"/><path d="M12.2 11.8L11 13"/>',
  // 短视频解析(2026-11-18, lucide link-2): 三平台分享链接一站式解析下载
  mlink: '<path d="M9 17H7A5 5 0 0 1 7 7h2"/><path d="M15 7h2a5 5 0 1 1 0 10h-2"/><line x1="8" x2="16" y1="12" y2="12"/>',
  // 无限画布(lucide frame): 分镜板画框
  frame: '<path d="M22 6H2"/><path d="M22 18H2"/><path d="M6 2v20"/><path d="M18 2v20"/>',
  // 无限画布 · 连接(节点连线, lucide spline)
  spline: '<circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><path d="M5 17A12 12 0 0 1 17 5"/>',
  // 无限画布 · AI 分镜(星火, lucide sparkles)
  sparkles: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/><path d="M4 17v2"/><path d="M5 18H3"/>',
  undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6.74 3.06L3 13"/>',
  redo: '<path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6.74 3.06L21 13"/>',
  // 文案智能体(lucide pen-line)
  pen: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  // 视频切片(lucide scissors)
  scissors: '<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/><path d="M20 4 8.12 8.12"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>',
  // 视频工具箱(lucide wrench)
  wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  // 短剧向导(2026-11-25, lucide shopping-bag/store): 带货短剧/探店短剧
  bag: '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/><path d="M3 6h18"/><path d="M16 10a4 4 0 0 1-8 0"/>',
  store: '<path d="m2 7 4.41-4.41A2 2 0 0 1 7.83 2h8.34a2 2 0 0 1 1.42.59L22 7"/><path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><path d="M15 22v-4a2 2 0 0 0-2-2h-2a2 2 0 0 0-2 2v4"/><path d="M2 7h20"/><path d="M22 7v3a2 2 0 0 1-2 2a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 16 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 12 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 8 12a2.7 2.7 0 0 1-1.59-.63.7.7 0 0 0-.82 0A2.7 2.7 0 0 1 4 12a2 2 0 0 1-2-2V7"/>',
};

// ── 菜单名默认值(2026-11-12): 左侧菜单/页头内置文案, 远程 nav_labels(代理后台自定义)覆盖后仍可回退 ──
// 2026-11-19(菜单二级化): grp_* 为分组标题默认名, 同样开放给代理后台自定义
const NAV_LABELS = {
  // 2026-12-25(第五十二批): 小说内容下载(独立顶级菜单, 与服务端 NAV_TREE 同步)
  novel_dl: '小说内容下载',
  home: '工作台', profile: '个人中心', accs: '豆包账号', chat: '豆包对话',
  copywriter: '文案智能体', novel: '小说智能体', legal: '法务智能体',
  image: '豆包图片', video: '豆包视频', merge: '视频拼接',
  // 2026-12-20: 豆包批量视频 —— 之前漏在这里, 代理后台改了名, 菜单变了但页头标题不变
  bv: '豆包批量视频',
  subtitle: '智能字幕', slice: '视频切片', tools: '视频工具箱', drama: '短剧二创',
  remake: '爆品复刻', vrev: '视频反推剧本', svparse: '短视频解析', canvas: '分镜画布',
  // 2026-12-25(第五十六批): 「短剧/漫剧制作」组解散 —— 只留一级项「写小说/剧本」。
  //   ①一部剧总控台 / ③单集工作台 / ④角色场景道具 暂时下线(页面代码保留, 要上架放回 nav 即可)。
  manga: '写小说/剧本',
  // 2026-12-25(第五十批): 漫剧工作台从「短剧/漫剧制作」里**完全拆出**, 提为独立顶级菜单
  //   「短剧/漫剧工作台」(用户原话: "漫剧工作台 这个单独一个菜单自己做吧, 别混入现在的
  //   短剧/漫剧制作了")。页面 key = workbench, 第一屏 = 项目总览(先建短剧/漫剧)。
  //   四层键同步: NAV_LABELS / bridge.NAV_LABEL_DEFAULTS / bridge.NAV_SIDEBAR_KEYS /
  //   Clientcfg::NAV_TREE / state.nav; 旧键 md 已下线(goPage('md') 仍作别名兼容)。
  workbench: '短剧/漫剧工作台',
  dsd: '带货短剧', tds: '探店短剧',
  vtpl: '视频模板', ai_image: 'AI绘图', ai_dh: 'AI数字人', ai_music: 'AI音乐',
  ai_h3: '云端Minimax-H3', ai_h3s: '云端Seedance 2.0 fast', ai_h3s25: '云端Seedance 2.5',
  // 2026-12-20(云端视频中转新增 3 个视频模型): 同中转同协议, 一律按秒计费
  ai_h3s26: '云端Seedance 2.6', ai_happywan: '云端HappyWan', ai_pixverse: '云端PixVerse V7',
  // 2026-12-06(无限量视频/图片专区): 中转通道
  ai_xcdh: 'H3 视频专区', ai_xcdh_img: 'H3 图片专区', grp_xcdh: '云端无限量专区',
  // 2026-12-08(视频专区-排队多): 中转通道
  ai_agnes: '视频专区-排队多',
  // 2026-12-10(视频专区-豆包): 豆包游客通道(直连豆包画布, 不占豆包账号)
  ai_db_guest: '视频专区-豆包',
  grp_create: '豆包创作专区', grp_tools: '视频工具',
  grp_asset: '素材灵感', grp_ai: 'AI 应用', grp_dsd: '带货/探店短剧',
  // 2026-12-04(飞书账号): fsg 菜单并入豆包账号下并改名后登记内置名 ——
  // 页头顶栏标题不再为空, 代理后台 nav_labels 也可按 key 改名
  grp_fsg: '飞书账号',
  // 2026-12-13: RB工作流(RunningHub 国内/国际 + 爱思 + Vidu)
  // 2026-12-14(改名): RH国内 → RB国内版账号; 免费额度 → RB国内版任务(画布);
  //                   账号池 / 额度与积分 / 授权与配置 三个菜单下线
  grp_rb: 'RB 工作流专区', rb_cn: 'RB国内版账号', rb_video: 'RB任务-视频', rb_image: 'RB任务-图片',
  // 2026-12-22: RB国际版(RunningHub 国际版 runninghub.ai) —— 流程与国内版完全一致,
  //   只是登录网址/接口域名不同; 工作流与档位共用同一批内置 JSON。
  rb_intl: 'RB国际版账号', rb_intl_video: 'RB国际版-视频', rb_intl_image: 'RB国际版-图片',
  fsg_dashboard: '工作台', fsg_accounts: '账号管理', fsg_generate: '视频生成',
  fsg_generate_image: '图片生成', fsg_tasks: '任务列表', fsg_chat: '豆包对话',
  fsg_storyboard: '故事工坊', fsg_canvas: '无限画布', fsg_script_chat: '剧本拆分镜',
  fsg_proxy: '代理池', fsg_rescue: '救援配置', fsg_transcript: '文案提取',
  fsg_license: '授权', fsg_settings: '设置', fsg_batch: '批量队列',
  fsg_voice: '配音与口型', fsg_library: '素材库/任务库', fsg_office: '办公(飞书)投递',
  fsg_tutorial: '使用教程',
};

/* ── 云端视频模型族(2026-12-20) ──
 * 云端Seedance 2.5 / 2.6 / HappyWan / PixVerse V7: 同中转()同协议, 一律按秒计费。
 * 引擎键 → 页面(=任务类型)/计费类型/时长档位/参考素材上限。
 * ★ 清晰度(480P/720P/1080P)由服务端固定, 页面**不出现任何分辨率选项**。
 * 与服务端 t15_ai_lj_cfg、客户端 app/engine/ai_ljvideo.py 同口径。
 */
const LJ_ENG = {
  h3s25:    { key: 'h3s25',    type: 'ai_h3s25',    label: '云端Seedance 2.5', price: 0.16,
               defDur: 15, minDur: 4,  maxDur: 30, maxImg: 10, maxVid: 5,  maxAud: 5 },
  h3s26:    { key: 'h3s26',    type: 'ai_h3s26',    label: '云端Seedance 2.6', price: 0.20,
               defDur: 15, minDur: 4,  maxDur: 30, maxImg: 10, maxVid: 5,  maxAud: 5 },
  happywan: { key: 'happywan', type: 'ai_happywan', label: '云端HappyWan',    price: 0.24,
               defDur: 15, minDur: 5,  maxDur: 45, maxImg: 50, maxVid: 10, maxAud: 10 },
  pixverse: { key: 'pixverse', type: 'ai_pixverse', label: '云端PixVerse V7', price: 0.20,
               defDur: 15, minDur: 10, maxDur: 60, maxImg: 30, maxVid: 0,  maxAud: 5 },
};
function ljIs(engine) { return !!LJ_ENG[engine]; }
// 时长档位下拉选项(与服务端该模型的可用区间同口径)
function ljDurOpts(engine) {
  const c = LJ_ENG[engine];
  if (!c) return [];
  const out = [];
  for (let i = c.minDur; i <= c.maxDur; i++) out.push({ value: i, label: i + ' 秒' });
  return out;
}

// ── 小说/法务智能体模板库(2026-11-16): 纯客户端拼结构化提示词, 走豆包对话链路采集 ──
const NOVEL_TPLS = [
  { value: 'outline', label: '一键大纲',   desc: '题材 + 主题创意 → 世界观 / 人物表 / 主线 / 20 章分章大纲' },
  { value: 'chapter', label: '章节续写',   desc: '前文 + 本章要点 → 直接输出本章正文(可自动续写加厚)' },
  { value: 'persona', label: '人物设定卡', desc: '姓名身份 + 要点 → 结构化人物档案(性格 / 经历 / 弧光)' },
  { value: 'style',   label: '风格仿写',   desc: '粘贴示例文本 + 主题 → 只仿文风不抄情节的同款创作' },
  { value: 'book',    label: '一键成书',   desc: '书名 + 章节数 → 同会话自动逐章连写整本, 全文合并落 .md' },
];
const NOVEL_GENRES = ['都市', '玄幻', '仙侠', '科幻', '悬疑', '历史', '言情', '游戏', '末世', '现实题材'];
const LEGAL_TPLS = [
  { value: 'consult',  label: '法律咨询', desc: '事情经过 → 争议焦点定性 / 法条依据 / 维权步骤 / 时效提示' },
  { value: 'contract', label: '合同审查', desc: '合同全文 → 逐条风险审查表(等级/说明/修改建议) + 缺失条款提醒' },
  { value: 'doc',      label: '文书生成', desc: '文书类型 + 事实要素 → 起诉状 / 答辩状 / 律师函等规范文书全文' },
  { value: 'law',      label: '法条速查', desc: '场景描述 → 相关法条原文 + 适用要点 + 维权途径' },
];
const LEGAL_DOC_TYPES = ['民事起诉状', '民事答辩状', '律师函', '劳动仲裁申请书', '律师声明函',
                         '催款函', '法律意见书', '授权委托书', '和解协议', '遗嘱'];

// ── 文案智能体模板库(2026-11-17): 短视频文案场景, 结构化提示词 → 豆包对话采集 → .md 产物 ──
const COPY_TPLS = [
  { value: 'koubo',  label: '带货口播', desc: '商品 / 卖点 → 黄金 3 秒开头钩子 + 痛点卖点口播 + 行动号召, 一次出 3 版' },
  { value: 'title',  label: '爆款标题', desc: '主题 / 内容 → 一次出 10 条带钩子结构的标题, 每条附适用场景说明' },
  { value: 'script', label: '分镜脚本', desc: '商品 / 主题 → 镜头号 / 时长 / 画面 / 口播 / 字幕 的完整拍摄脚本表' },
  { value: 'topic',  label: '口播干货', desc: '知识主题 → 按时长折算字数的口播稿, 分段讲解, 结尾带关注引导' },
  { value: 'style',  label: '爆款仿写', desc: '粘贴爆款原文案 + 你的商品 → 只仿结构节奏, 换成你的卖点' },
];
const COPY_STYLES = ['种草带货', '知识干货', '情感共鸣', '幽默搞笑', '专业权威', '接地气大白话'];

// ── 本地工具作业(2026-11-17): 字幕/切片/工具箱三页共用 tool_* API ──
// 工具箱功能页签(对应 local_jobs.KINDS 的 audio/mute/compress/speed/gif)
const TOOL_KINDS = [
  { value: 'audio',    label: '音频提取', ico: 'music',   desc: '从视频里提出 mp3 / m4a / wav 音频' },
  { value: 'mute',     label: '视频消音', ico: 'volume',  desc: '去掉视频的声音, 画面不动' },
  { value: 'compress', label: '压缩转格式', ico: 'package', desc: '压小体积 / 转 mp4 / mkv / mov / webm' },
  { value: 'speed',    label: '倍速', ico: 'zap',      desc: '0.5x ~ 4x 变速, 声音同步变速不变调' },
  { value: 'gif',      label: '转GIF', ico: 'image',    desc: '选取片段转成动图, 调色板两遍法色彩好' },
];
// 全部作业类型中文名(列表展示 + toast)
const TOOL_KIND_CN = { audio: '音频提取', mute: '视频消音', compress: '压缩转格式',
                       speed: '倍速', gif: '转GIF', slice: '视频切片',
                       subtitle: '智能字幕', copy: '文案提取', model: '识别模型' };

// ── 剧本分镜工作台(2026-11-18): 景别/机位/资产类型/分镜状态(与 storyboard_store 同口径) ──
const SB_SIZES = ['特写', '近景', '中景', '全景', '远景', '空镜'];
const SB_CAMERAS = ['固定', '推镜', '拉镜', '摇镜', '移镜', '跟拍', '手持'];
const SB_KIND_CN = { role: '角色', scene: '场景', prop: '道具' };
const SB_VID_INFLIGHT = new Set();   // 发起视频在途镜id, 防确认弹窗期间双击重复计次
// 分镜状态 → [中文名, chip 样式类](draft/queued/done/failed, 与 settle_video 状态机一致)
const SB_STATUS_CN = { draft: ['待生成', ''], queued: ['排队生成中', 'run'],
                       done: ['已完成', 'ok'], failed: ['生成失败', 'bad'] };
const SB_SIZE_OPTS = SB_SIZES.map(v => ({ value: v, label: v }));
const SB_CAM_OPTS = SB_CAMERAS.map(v => ({ value: v, label: v }));
const SB_PREV_FRAME = '@上一镜头尾帧';   // 尾帧引用令牌(storyboard_store.PREV_FRAME_TOKEN 同款)
// 作品比例只开竖/横两档(与剪映草稿 1080x1920 / 1920x1080、store 白名单同口径)
const SB_RATIO_OPTS = [{ value: '9:16', label: '9:16 竖屏' }, { value: '16:9', label: '16:9 横屏' }];
// 2026-12-22(第十二批): 画布级"全片比例" —— 分镜画布以前没有比例设置,
//   逐镜发布直接沿用通用豆包视频页表单的当前比例(默认 16:9 横屏), 于是同一个客户
//   在「剧本分镜」出的是 9:16 竖屏、在「分镜画布」出的是 16:9 横屏, 全片比例对不上。
//   现在画布自己有一个比例, 预览发起 / 逐镜批量出片都用它 → 全片统一。
const CV_RATIO_OPTS = [{ value: '9:16', label: '9:16 竖屏' }, { value: '16:9', label: '16:9 横屏' }];

// ── 分镜工作台增强(2026-11-26, 映刻 story-workbench 同款思路移植) ──
// 画面风格预设(datalist 联想, 不替换自由输入; 点输入框可见候选)
const SB_STYLE_PRESETS = [
  '电影写实: 电影感画面, 浅景深, 电影级调色, 自然光影, 画面干净无文字',
  '清新日常: 明亮通透, 日常自然光, 奶油色系, 轻松生活感, 画面干净无文字',
  '纪实自然: 手持纪实质感, 真实光线, 低饱和自然色, 无摆拍痕迹',
  '复古胶片: 胶片颗粒感, 暖黄怀旧色调, 轻微暗角, 90年代复古氛围',
  '国风雅致: 中国风水墨意境, 淡雅配色, 传统美学构图, 画面干净无文字',
  '动画质感: 精美动画风格, 柔和渐变光影, 色彩明快, 细节丰富',
  '商业棚拍: 商业摄影棚拍, 布光均匀, 背景简洁, 产品质感突出',
  '极简设计: 极简构图, 大面积留白, 单色背景, 现代设计感',
  '温暖治愈: 暖色调柔光, 治愈系氛围, 温柔光线, 画面舒适',
  '悬疑氛围: 冷色调低照度, 强明暗对比, 雾气氛围, 悬疑感构图',
  '水彩插画: 水彩插画风格, 柔和晕染笔触, 纸纹质感, 清新配色',
  '赛博未来: 赛博朋克, 霓虹光效, 深夜都市, 高科技未来感',
];
// 资产基准图模板预设(P1-5): 按类型给结构化基准图提示词, 点选即填(可再改)
const SB_ASSET_TPLS = {
  role: [
    { label: '角色三视图', tpl: '角色基准图: 正面半身照, 纯浅灰背景, 正面/侧面/背面三视图排布, 全身清晰可见, 均匀柔光, 面部细节清晰, 服装造型完整, 无文字无水印' },
    { label: '角色半身像', tpl: '角色基准图: 正面半身像, 纯色简洁背景, 均匀柔光, 面部五官清晰, 发型服装细节完整, 表情自然, 无文字无水印' },
    { label: '角色全身立绘', tpl: '角色基准图: 全身立绘站姿, 正面视角, 纯浅灰背景, 头到脚完整入画, 服装配饰细节清晰, 均匀布光, 无文字无水印' },
  ],
  scene: [
    { label: '场景全景', tpl: '场景基准图: 场景全景, 广角视角, 光线氛围自然, 空间层次分明, 环境细节完整, 无人无文字无水印' },
    { label: '场景氛围', tpl: '场景基准图: 场景环境氛围图, 黄金时刻光线, 纵深感构图, 材质纹理清晰, 整体色调统一, 无人无文字无水印' },
  ],
  prop: [
    { label: '道具棚拍', tpl: '道具基准图: 商品棚拍图, 纯白背景, 均匀无影布光, 45度角展示, 材质质感清晰, 居中构图, 无文字无水印' },
    { label: '道具细节', tpl: '道具基准图: 商品特写, 微距质感细节, 纯色简洁背景, 柔光均匀, 边缘轮廓清晰, 无文字无水印' },
  ],
};
// 按标点拆镜正则(映刻同款: 句末标点/分号/换行后切分)
const SB_SPLIT_RX = /(?<=[。！？!?；;\n])/u;

// ── 短剧向导(2026-11-25): 叙事模式/时长枚举(与服务端 DsdAi::MODES_* 白名单同口径) ──
const DSD_MODES = [
  { value: 'contrast',   label: '反差反转', desc: '先抑后扬, 中段反转, 反转后惊喜推荐商品' },
  { value: 'pain_point', label: '痛点解决', desc: '直击痛点场景, 演示商品如何解决' },
  { value: 'avoid_pit',  label: '避坑省钱', desc: '先踩坑再避坑, 对比算账突出省钱' },
  { value: 'unbox',      label: '开箱体验', desc: '第一视角开箱, 展示细节质感' },
  { value: 'daily',      label: '日常种草', desc: '日常场景自然带出商品, 闺蜜安利口吻' },
  { value: 'warm',       label: '温情叙事', desc: '情感故事线贯穿, 商品作为情感载体' },
  { value: 'suspense',   label: '悬念钩子', desc: '黄金3秒抛悬念, 步步揭晓, 结尾扣回商品' },
];
const TDS_MODES = [
  { value: 'reversal',   label: '反转种草', desc: '先抑后扬, 反转后惊喜推荐门店' },
  { value: 'treasure',   label: '寻宝捡漏', desc: '探索发现隐藏好店, 制造惊喜感' },
  { value: 'immersive',  label: '沉浸式场景', desc: '第一视角带入, 感受店铺氛围' },
  { value: 'pain_point', label: '痛点解决', desc: '直击消费痛点, 给出到店方案' },
  { value: 'welfare',    label: '福利逼单', desc: '限时优惠引流, 制造紧迫感' },
  { value: 'nostalgic',  label: '怀旧回忆', desc: '老味道老场景, 唤起情感共鸣' },
];
// 成片时长 → 镜头数(服务端 DURATION_MAP 同口径, 仅作提示文案)
const DSD_DURATIONS = [{ value: 15, label: '15 秒', shots: 3 }, { value: 30, label: '30 秒', shots: 5 },
                       { value: 45, label: '45 秒', shots: 7 }, { value: 60, label: '60 秒', shots: 9 }];
// P2-8: 卖点快捷句式(点击追加一行到卖点文案, 用户再改成自家商品的真实卖点)
const DSD_POINT_TPL = {
  dsd: ['一物多用, 通勤旅行都合适', '对比同价位便宜一大截', '亲肤材质, 敏感肌安心用',
        '累了一天, 回家立刻用上', '手残党也能一次上手'],
  tds: ['人均不高, 吃到扶墙出', '藏在巷子里的宝藏老店', '环境出片, 随手拍都好看',
        '排队也值得的招牌菜', '周末遛娃聚会好去处'],
};
// P2-6: 叙事模式智能推荐(卖点/线索/剧情方向关键词命中即推荐, 纯前端启发式零成本)
const DSD_MODE_HINTS = {
  dsd: [
    [/价|便宜|省|优惠|折扣|划算|平价|性价比/, 'avoid_pit'],
    [/开箱|拆封|质感|细节|新品|上手/, 'unbox'],
    [/痛点|累|麻烦|难|不好用|问题|解决/, 'pain_point'],
    [/反转|没想到|居然|竟然|意外/, 'contrast'],
    [/悬念|秘密|真相|到底|揭秘/, 'suspense'],
    [/温|感动|妈妈|家人|爱|治愈|情感/, 'warm'],
  ],
  tds: [
    [/优惠|便宜|团购|划算|人均|福利|折扣/, 'welfare'],
    [/宝藏|隐藏|小众|发现|冷门|捡漏/, 'treasure'],
    [/氛围|沉浸|体验|环境|出片/, 'immersive'],
    [/痛点|排队|难约|抢|火爆/, 'pain_point'],
    [/反转|居然|没想到|竟然/, 'reversal'],
    [/老字号|怀旧|童年|回忆|小时候/, 'nostalgic'],
  ],
};
// P2-C: 换个创意轮换指令(拼在剧情方向前发给 AI, 避免每次生成雷同脚本)
const DSD_VARY_HINTS = [
  '换一种全新的叙事角度和开场方式, 不要重复常见套路。',
  '换一个出人意料的场景切入, 台词更口语化更有网感。',
  '换一组镜头编排节奏, 首镜 3 秒钩子冲击力拉满。',
];

// ── 免费功能清单(2026-11-18): 个人中心「免费功能」面板数据 ──
// 这些功能走豆包浏览器账号额度或本地引擎, 全程不经服务器计费, 不耗算力。
// 名称取 state.pageNames —— 代理后台改了菜单名(nav_labels), 这里自动跟随。
const FREE_FEATURES = [
  { key: 'chat',      desc: '多账号豆包对话机器人 · 提问 / 追问答复, 走豆包浏览器' },
  { key: 'copywriter',desc: '带货口播 / 爆款标题 / 分镜脚本 / 口播干货 / 爆款仿写' },
  { key: 'novel',     desc: '一键大纲 / 章节续写 / 人物设定卡 / 一键成书' },
  { key: 'legal',     desc: '法律咨询 / 合同审查 / 文书生成 / 法条速查' },
  { key: 'image',     desc: '豆包网页生图 · 文生图 / 图生图' },
  { key: 'video',     desc: '豆包网页生视频 · 含剧本模式 / 自动剧本模式' },
  { key: 'merge',     desc: '本地 ffmpeg 直拼多段视频 · 100% 离线' },
  { key: 'subtitle',  desc: '本地 whisper 语音转文字 · 出字幕 / 提取文案' },
  { key: 'slice',     desc: '一条长视频按规则切多段短视频 · 本地处理' },
  { key: 'tools',     desc: '音频提取 / 消音 / 压缩转格式 / 倍速 / 转GIF · 本地处理' },
  { key: 'vtpl',      desc: '带货剧情模板库 · 换商品名后直接去豆包视频发起' },
  { key: 'svparse',   desc: '抖音/快手/小红书口令解析 · 无水印下载到本机' },
  { key: 'canvas',    desc: '画布编排 / 保存 / 预览 / 发起视频免费 · 仅 AI 分镜收费' },
  { key: 'sb',        desc: '③ 单集工作台 · 编辑 / 资产库 / 逐镜视频 / 剪映导出免费 · 仅 AI 分镜收费' },
];

// 2026-12-13(RB工作流): 菜单分组工厂 —— 总后台停用时整组从导航里摘掉, 启用时再放回去
function rbNavGroup() {
  return {
    key: 'grp_rb', ico: 'package', label: 'RB 工作流专区', children: [
      { key: 'rb_cn', ico: 'film', label: 'RB国内版账号' },
      // 2026-12-14: 「RB国内版任务」= 画布(参考素材 + H3 三档工作流生成)
      // 2026-12-19: RB国内版任务拆成两个菜单(视频/图片), 页面里选项按档位分流
      { key: 'rb_video', ico: 'film', label: 'RB任务-视频' },
      { key: 'rb_image', ico: 'image', label: 'RB任务-图片' },
      // 2026-12-22: RB国际版(RunningHub 国际版 runninghub.ai) —— 流程与国内版完全一致,
      //   登录网址不同(https://www.runninghub.ai/zh-cn/sso-login), 工作流/档位同一批内置 JSON。
      { key: 'rb_intl', ico: 'film', label: 'RB国际版账号' },
      { key: 'rb_intl_video', ico: 'film', label: 'RB国际版-视频' },
      { key: 'rb_intl_image', ico: 'image', label: 'RB国际版-图片' },
      // 2026-12-19: 按需求下线「RH国际 / 爱思 / Vidu / 工作流库 / 任务与日志」五个菜单
      //   (页面代码都留着, 以后要开回来把 children 加回即可)
    ],
  };
}

const app = createApp({
  setup() {
    // 升级下载测速基准(上次进度事件的时间/字节), 非响应式
    const dlMark = { t: 0, r: 0 };
    const state = reactive({
      view: 'login',            // login | register | work
      page: 'home',
      // 豆包九宫格人机校验: 弹窗请客户人工处理(2026-12-20)
      // stage: confirm(等点确定) → opening(正在打开浏览器) → opened(已在浏览器里处理)
      captcha: { open: false, key: '', name: '', stage: '', msg: '' },
      // ── 菜单(2026-11-19 二级化): 一级 = 单页或分组(带 children), 二级手风琴展开 ──
      // 分组按工作流归属: 走豆包额度的生成类 / 分镜编排类 / 本地视频工具 / 素材模板来源 / 云端算力类
      // goPage 入口不变(key 没动), 代理后台 nav_labels 仍按功能 key 改名
      // ── fsg(豆包飞书账号)模块 ────────────────────────────────────────────
      // 1:1 复刻 AI视频管家 1.2.6(build 2026112645)。独立库 fsg.db + 独立表 fsg_*,
      // 与老功能(豆包账号/豆包视频/…)零耦合; 老功能一行未动。
      fsg: reactive({
        page: '', menu: [], accounts: [], tasks: [], sel: 0,
        busy: false, err: '', notice: '',
        // 2026-12-04(网页登录): 扫码窗口 key 保留到登录成功/取消 —— 超时后可继续等同一窗口
        scanKey: '', scanWaiting: false,
        meta: { version: '', build: '' },
        last: null, settings: {}, selfcheckMsg: '',
        selId: 0, selPath: '', selLink: '', batchId: 0, scriptId: 0, storyId: 0,
               sceneId: 0, taskId: 0, promptId: '', comfyOverrides: {},
        chatId: 0, acts: [], fields: [], accounts: [], tasks: [], proxies: [],
        conversations: [], messages: [], stories: [], scripts: [], officeReceipts: [],
        transcriptList: [], voiceRoles: [], libraries: [], rescue: {},
        dash: null, proxies: [], rescue: {}, conversations: [], chatId: 0, chatText: '',
        messages: [], stories: [], storyId: 0, organized: null, scripts: [], scriptId: 0,
        scriptText: '', scriptSession: null, proxyCfg: { secret_id: '', signature: '', num: 10, area: '', balance: '' },
        llm: { base_url: '', api_key: '', model: '' },
        batches: [], batch: null, batchId: 0,
        studioAssets: [], studioReady: null, studioAsset: { id: '', kind: 'character', name: '', description: '', outfit: '', voice: '', prompt: '', base_id: '' },
        cvNodes: [], cvPlugins: null, cvUrl: '', cvPort: 0,
        voiceRoles: [], voiceProjects: [], voiceRole: { id: '', name: '', reference_audio: '', reference_text: '', voice_id: '' },
        libraries: [], officeReceipts: [], officeDetect: null, officeConv: '',
        officeActionBar: null, tutorial: [],
        form: { prompt: '', model: 'seedance_2.0_fast', ratio: '9:16', duration: 5,
                account_id: 0, cookie: '', nickname: '', image_model: 'doubao-seedream-4-0',
                workspace_id: '', name: '', style: '', script: '', batch_name: '', lib_name: '', reply: '' },
      }),

      // 2026-12-13(RB工作流): 客户自带账号 —— 本机登录平台账号, 凭据回传服务器。
      // platform=当前平台页(rb_cn/rb_intl/rb_aisi/rb_vidu), account/pwd=登录凭据
      rb: { platform: 'rh_cn', account: '', password: '', busy: false, msg: '',
            loading: false, claiming: false,
            // 2026-12-23: 「每日上限」改成看得懂、会改的交互
            //   (点「改上限」展开输入框 -> 填数 -> 「保存」; 以前是个裸数字框, 客户完全不知道那是什么)
            limitEdit: {}, limitDraft: {},
            // 2026-12-19: 提示词优化/润色(豆包)的任务号 + 忙碌态
            optTaskId: 0, polishTaskId: 0, optBusy: false, polishBusy: false,
            accounts: [], allModels: [],
            cfg: { enabled: true, version: '', platforms: [], all: [] },
            status: [],
            health: { list: [], loading: false },
            // 2026-12-15: RB国内版任务表单(跟「视频专区-H3」同款: 参数+提示词+素材+任务列表)
            form: { preset: 'h3_fast', ratio: '16:9 (Widescreen)', quality: '1.0 MP',
                    // 2026-12-24: 客户自己选过画幅 = true → 换档位也不覆盖
                    ratioUserSet: false,
                    // 成片清晰度档位(2026-12-19): 生成固定 1.0 MP = 720P 档,
                    // 1080P/2K/4K 是视频回来后在本机 ffmpeg 超分
                    resolution: '720P',
                    duration: 15, prompt: '', refImages: [], refVideos: [], refAudios: [],
                    // 2026-12-24(第四十七批): 结构化脚本 → 台词(精准口播 / 带货)
                    //   script = 客户填的结构化字段; lines = 本地规则拼出来的三句台词
                    //   scriptDirty = 客户改过脚本, 提示词里的台词已经过期
                    script: {}, lines: [], scriptDirty: false,
                    // 2026-12-24(第四十八批): 字幕开关 + 选中的提示词模板
                    subtitle: true, promptTpl: '',
                    // 2026-12-18: RB 账号选择('' = 自动挑健康空闲号)
                    account: '',
                    busy: false, smarting: false, smartTask: 0,
                    browser: false,   // 浏览器通道(兜底, 默认不用)
                    },
            // 2026-12-14: RB国内版任务 · 导演台画布(导航栏 + 画布 + 智能导演)
            canvas: { preset: 'h3_fast', ratio: '16:9 (Widescreen)', quality: '1.0 MP',
                       duration: 15, presets: [], ws: null, name: '未命名项目', savedAt: '',
                       search: '', openList: '', sel: '', view: 'canvas', zoom: 0.79, panX: 0, panY: 0,
                       draft: '', messages: [], dirty: false, drag: null, optTasks: {},
                       preview: '' } },
      rbTasks: [],

      // 2026-12-20: 代理后台「EXE菜单名称自定义」可把一级/二级菜单对客户隐藏(远程 nav_hidden 下发)
      // 2026-12-25(第五十二批): 小说内容下载(纯本机下载, 不耗算力, 无计费)
      nv: {
        kw: '', searching: false, msg: '', err: '',
        sources: [], on: [], results: [], sel: [],
        cur: null, chapters: [], chSel: [], chLoading: false,
        preview: null, previewLoading: false,
        tasks: [], splitTask: null, splitStart: '', splitEnd: '', splitPreview: null,
      },

      navHidden: [],
      // 2026-12-20: 启动预热遮罩可以「转后台运行」关掉(界面不锁死)
      prewarmBg: false,

      nav: [
        { key: 'home', ico: 'home', label: '工作台' },
        // 2026-11-02(算力计费): 个人中心 = 余额 + 4类单价 + 算力流水(紧跟工作台, 2026-11-03)
        { key: 'profile', ico: 'avatar', label: '个人中心' },
        // 2026-12-07: 无限量专区(视频/图片)按要求改名并移到「豆包账号」下面
        { key: 'grp_xcdh', ico: 'mlink', label: '云端无限量专区', children: [
          { key: 'ai_xcdh', ico: 'film', label: 'H3 视频专区' },
          // 2026-12-08(视频专区-排队多): 通道, 逻辑与视频专区一致(排队/下载到本机)
          { key: 'ai_agnes', ico: 'film', label: '视频专区-排队多' },
          // 2026-12-10(视频专区-豆包): 豆包游客通道, 直连豆包画布(不占豆包账号)
          // 2026-12-11 暂时隐藏: 豆包已对未登录访客关闭画布生成能力
          //   doc/create → 710012000 用户不合法 / canvas/exec → 710012002 系统错误
          //   豆包前端自己的 creativityApiService.CanvasExec 同样被拒, 15h 不恢复
          //   ⇒ 服务端拒绝, 客户端绕不过。代码全套保留(见 app/engine/db_guest.py),
          //   豆包恢复后把下面这行取消注释即可。
          // { key: 'ai_db_guest', ico: 'film', label: '视频专区-豆包' },
          { key: 'ai_xcdh_img', ico: 'image', label: 'H3 图片专区' },
        ]},
        // 2026-12-04(飞书账号): 原「豆包飞书账号」组移到豆包账号下面并改名; key 不变,
        // 代理后台 nav_labels / 已展开状态 / 各页跳转全部无感
        // 2026-12-09(用户要求): 本组(后台改名「内测」)只保留「无限画布」, 其余菜单全部去掉。
        // 页面代码/后端接口原样保留(需要上架把子项放回 nav 即可)。
        { key: 'grp_fsg', ico: 'sparkles', label: '飞书账号', children: [
          { key: 'fsg_canvas', ico: 'frame', label: '无限画布' },
        ]},
        // 2026-12-13(RB工作流): 1:1 复刻「AI视频助手」四平台账号池体系。
        // 客户在 EXE 本机登录自己的 RH国内/RH国际/爱思/Vidu 账号 → 凭据回传服务器 →
        // 总后台「Rb工作流」按代理商分页查看。平台各自独立二级页, 与原版平台页签一致。
        rbNavGroup(),
        // 2026-12-25(第五十六批, 用户原话"现在的短剧/漫剧制作 改成一级菜单吧, 就留
        //   写小说/剧本就可以了, 其它菜单都先隐藏不要了"):
        //   「短剧/漫剧制作」组解散 —— 侧栏只留一个一级项「写小说/剧本」。
        //   原组里的 ①一部剧总控台 / ③单集工作台 / ④角色场景道具 暂时下线
        //   (页面代码全部保留, 以后要上架把行放回 nav 即可)。
        { key: 'manga', ico: 'book', label: '写小说/剧本' },
        // 2026-12-25(第五十批): 漫剧工作台从「短剧/漫剧制作」组里完全拆出, 提为独立顶级菜单
        //   「短剧/漫剧工作台」—— 用户原话: "别混入现在的短剧/漫剧制作了"。
        //   页面 key = workbench; 第一屏 = 项目总览(先建短剧/漫剧 → 资产图 → 分镜 →
        //   逐镜视频 → 拼接)。组内 ①-④ 顺序不动;「短剧/漫剧制作」本身保留待下架。
        { key: 'workbench', ico: 'film', label: '短剧/漫剧工作台' },
        // 2026-11-25(短剧向导, 竞品带货/探店短剧同源移植): 3 步向导(识卖点→AI分镜→一键应用)
        // 2026-11-25(二级化): 两个一级项收进「带货/探店短剧」分组(手风琴, 首次默认收起)
        // 2026-12-25(第五十二批): 小说内容下载 —— 独立顶级菜单(不是 manga 页里的子页签)
        //   key/label 必须与 NAV_LABELS / pageNames / bridge.NAV_LABEL_DEFAULTS /
        //   服务端 Clientcfg::NAV_TREE 四处同步, 少一处代理后台就改不到这个名字
        { key: 'novel_dl', ico: 'book', label: '小说内容下载' },
        { key: 'grp_dsd', ico: 'bag', label: '带货/探店短剧', children: [
          { key: 'dsd', ico: 'bag', label: '带货短剧' },
          { key: 'tds', ico: 'store', label: '探店短剧' },
        ]},
        { key: 'grp_create', ico: 'chat', label: '豆包创作专区', children: [
          // 2026-12-21(第七批-7): 「豆包账号」从一级挪进「豆包创作」组, 组名改「豆包无限量专区」
          { key: 'accs', ico: 'users', label: '豆包账号' },
          // 2026-11-16(小说/法务智能体): 结构化提示词 → 豆包对话采集 → .md 产物落本机
          // (走豆包账号额度, 全程不经服务器算力; 引擎侧归一 chat 链路复用全部护栏)
          { key: 'chat', ico: 'chat', label: '豆包对话' },
          { key: 'copywriter', ico: 'pen', label: '文案智能体' },
          { key: 'novel', ico: 'book', label: '小说智能体' },
          { key: 'legal', ico: 'scale', label: '法务智能体' },
          { key: 'image', ico: 'image', label: '豆包图片' },
          { key: 'video', ico: 'film', label: '豆包视频' },
          // 豆包批量视频(2026-12-15): 本地项目夹读取/编号资产匹配/分镜清单/单条或批量入队豆包视频队列
          { key: 'bv', ico: 'film', label: '豆包批量视频' },
        ]},
        // 2026-12-22(第十批): 「剧本分镜」挪进「短剧/漫剧制作」组后, 「分镜工作台」只剩一个子项,
        // 单子项分组没必要 —— 直接提为一级项(和「工作台」「个人中心」同级)。
        // 2026-11-05(分镜画布): 分镜板拖拽编排 → 拼提示词 → 复用豆包视频链路建单
        // 2026-12-22 改名: 侧栏原本有两个「无限画布」(本项 + 飞书账号组里的 RB 无限画布), 客户分不清 ——
        //   本项就是编排分镜用的画布, 改叫「分镜画布」; RB 那个「无限画布」保持不动。
        { key: 'canvas', ico: 'frame', label: '分镜画布' },
        // 2026-12-25(第五十批): 视频反推剧本 —— 独立顶级菜单(参照软件 AIGC 工作台同款)
        { key: 'vrev', ico: 'film', label: '视频反推剧本' },
        { key: 'grp_tools', ico: 'wrench', label: '视频工具', children: [
          // 2026-11-14(视频拼接): 本地 ffmpeg 直拼多段视频为一条, 全程不经服务器/不耗算力
          { key: 'merge', ico: 'layers', label: '视频拼接' },
          // 2026-12-11(短剧二创): 整部短剧自动挑高光段拼成片 + 二创滤镜出多版本(矩阵去重)
          { key: 'drama', ico: 'film', label: '短剧二创' },
          // 2026-11-17(本地工具三件套): 智能字幕(whisper 语音识别)/视频切片/视频工具箱
          { key: 'subtitle', ico: 'captions', label: '智能字幕' },
          { key: 'slice', ico: 'scissors', label: '视频切片' },
          { key: 'tools', ico: 'wrench', label: '视频工具箱' },
        ]},
        { key: 'grp_asset', ico: 'mlink', label: '素材灵感', children: [
          // 2026-11-04(爆品复刻): 视频拆解 → canvas 截帧 → AI 重绘, 全程不占豆包账号
          { key: 'remake', ico: 'wand', label: '爆品复刻' },
          // 2026-11-18(短视频解析): 抖音/快手/小红书口令一站式解析+无水印下载, 本机 Chromium 直跑
          { key: 'svparse', ico: 'mlink', label: '短视频解析' },
          // 2026-11-12(视频模板库): 剧情模板 → 换商品名 → 一键填豆包视频页
          { key: 'vtpl', ico: 'grid', label: '视频模板' },
        ]},
        // 2026-12-06(无限量视频/图片专区): 中转通道(账号密码+滑块破解在 test11)
        { key: 'grp_ai', ico: 'brush', label: 'AI 应用', children: [
          // 2026-11-02(AI绘图): 云端出图, 不占豆包账号
          { key: 'ai_image', ico: 'brush', label: 'AI绘图' },
          // 2026-11-19(AI数字人下架): 用户要求先隐藏 —— 页面代码/任务链路原样保留,
          // 需要重新上架把下面这行放回 nav 即可
          // { key: 'ai_dh', ico: 'avatar', label: 'AI数字人' },
          // 2026-11-03(AI音乐): Suno V6 纯文本提交, 一次出 2 首自动下载到本机
          { key: 'ai_music', ico: 'music', label: 'AI音乐' },
          // 2026-11-23(云端Minimax-H3): 云端视频中转 , 15 秒成片, 不占豆包账号
          { key: 'ai_h3', ico: 'film', label: '云端Minimax-H3' },
          // 2026-11-27(云端Seedance 2.0 fast): 同云端视频中转 seedance2.0 族特惠版, 成片 15 秒, 不占豆包账号
          { key: 'ai_h3s', ico: 'film', label: '云端Seedance 2.0 fast' },
          // 2026-11-30(云端Seedance 2.5): 同云端视频中转 seedance2.5 族特惠版(按秒计费), 时长 4~30 秒
          { key: 'ai_h3s25', ico: 'film', label: '云端Seedance 2.5' },
          // 2026-12-20(云端视频中转新增 3 个视频模型): 一律按秒计费, 页面不出现分辨率档位
          { key: 'ai_h3s26', ico: 'film', label: '云端Seedance 2.6' },
          { key: 'ai_happywan', ico: 'film', label: '云端HappyWan' },
          { key: 'ai_pixverse', ico: 'film', label: '云端PixVerse V7' },
        ]},
      ],
      // 分组展开状态(手风琴): 持久化到 localStorage, goPage 进子页时自动展开所在组
      navOpen: {},
      // ── 豆包批量视频(2026-12-15, 路线A: 读取本地项目夹→自动识别编号资产→分镜清单→单条/批量入队) ──
      bv: {
        inited: false, root: '', promptsDir: '', assetsDir: '', promptCount: 0, assetCount: 0,
        episodes: [], episode: '', skippedDirs: [], warnings: [], assetProblems: 0, errorCount: 0,
        scanned: false, mode: 'range', range: '', rework: '', startNo: '', count: 20, ratio: '16:9',
        retryMode: 'manual', maxRounds: 3,
        cards: [], counts: { total: 0, ready: 0, error: 0, queued: 0, running: 0, done: 0, failed: 0 },
        batch: { id: 0, status: 'none', stop_requested: 0, stop_reason: '', retry_mode: 'manual', max_rounds: 3, ratio: '16:9' },
        pendingAll: '', pendingRound: '', reworkList: '', pendingMerge: '',
        rejectInput: '', notice: '', busy: '', tutOpen: false,
        // ── 第四十八批(2026-12-24): 批量视频页重写 ──
        selected: [],        // 清单里勾选的卡 id
        filter: '',          // 清单筛选(''=全部)
        page: 1,             // 清单分页
        pageSize: 50,        // 清单每页条数
        progOpen: false,     // 项目进度清单是否展开
        presets: [],         // 参数模板(只存本机 localStorage)
        presetName: '',      // 参数模板名输入
        lastRoot: '',        // 上次读到的项目根目录(换项目时重置集数/勾选)
      },
      // ── 视频反推剧本(2026-12-25, 第五十批) ────────────────────────
      vrev: {
        inited: false,      // 配置只拉一次
        cfg: null,          // {price,max_mb,models,fps,source,block_field}
        file: null,         // {path,name,size,duration,width,height}
        running: false,     // 跑批中(页面内联进度, 不锁客户端)
        stage: '',          // preparing/probing/compressing/uploading/model/done/failed/canceled
        pct: 0,             // 进度 0-100
        msg: '',            // 阶段说明
        result: '',         // 反推出的剧本(可编辑)
        resultId: 0,        // 当前结果对应的记录 id
        editId: 0,          // 正在编辑的记录 id(非 0 = 编辑模式)
        model: '',          // 选中的反推模型
        hist: [],           // 反推记录(服务端存, 可改/可删/可清空)
        histLoading: false,
        err: '',
      },
      pageNames: { vrev: '视频反推剧本', home: '工作台', accs: '豆包账号', novel_dl: '小说内容下载', chat: '豆包对话', image: '豆包图片', video: '豆包视频', bv: '豆包批量视频', ai_image: 'AI绘图', ai_dh: 'AI数字人', ai_music: 'AI音乐', ai_h3: '云端Minimax-H3', ai_h3s: '云端Seedance 2.0 fast', ai_h3s25: '云端Seedance 2.5', ai_h3s26: '云端Seedance 2.6', ai_happywan: '云端HappyWan', ai_pixverse: '云端PixVerse V7', ai_xcdh: 'H3 视频专区', ai_xcdh_img: 'H3 图片专区', grp_xcdh: '云端无限量专区', ai_agnes: '视频专区-排队多', ai_db_guest: '视频专区-豆包', remake: '爆品复刻', svparse: '短视频解析', canvas: '分镜画布', manga: '写小说/剧本', dsd: '带货短剧', tds: '探店短剧', vtpl: '视频模板', merge: '视频拼接', profile: '个人中心', novel: '小说智能体', legal: '法务智能体', copywriter: '文案智能体', subtitle: '智能字幕', slice: '视频切片', tools: '视频工具箱', grp_fsg: '飞书账号', fsg_dashboard: '工作台', fsg_accounts: '账号管理', fsg_generate: '视频生成', fsg_generate_image: '图片生成', fsg_tasks: '任务列表', fsg_chat: '豆包对话', fsg_storyboard: '故事工坊', fsg_canvas: '无限画布', fsg_script_chat: '剧本拆分镜', fsg_proxy: '代理池', fsg_rescue: '救援配置', fsg_transcript: '文案提取', fsg_license: '授权', fsg_settings: '设置', fsg_batch: '批量队列', fsg_voice: '配音与口型', fsg_library: '素材库/任务库', fsg_office: '办公(飞书)投递', fsg_tutorial: '使用教程', grp_rb: 'RB 工作流专区', rb_cn: 'RB国内版账号', rb_video: 'RB任务-视频', rb_image: 'RB任务-图片', rb_intl: 'RB国际版账号', rb_intl_video: 'RB国际版-视频', rb_intl_image: 'RB国际版-图片',
                       drama: '短剧二创', workbench: '短剧/漫剧工作台',
                       grp_dsd: '带货/探店短剧',
                       grp_create: '豆包创作专区', grp_tools: '视频工具',
                       grp_asset: '素材灵感', grp_ai: 'AI 应用' },
      // 初始值先占位: get_brand 回来前 cvImgSrc() 拿不到域名会返回裸相对路径(裂图)
      brand: { app_name: 'AI工作台', version: '', agent_code: '',
               site_url: '', api_base: '', icon_png_url: '' },
      deviceId: '',
      me: null,
      busy: false,
      kicked: '',
      loginErr: '',
      redeemDlg: false, cardCode: '',
      pwdDlg: false,
      pwdForm: { old: '', n1: '', n2: '' },
      // 2026-12-23(第三十三批): 下载目录(客户在「卡密」旁边改, 存本地, 重开还在)
      dlDir: '',
      // agent_code(2026-12-21 多租户隔离): 登录页可手填代理码 ——
      // 安装包丢品牌时靠它自报归属代理; 带品牌的专属包不显示这个输入框。
      loginForm: { username: '', password: '', agent_code: '' },
      regForm: { username: '', password: '', password2: '', agent_code: '' },
      notice: null, noticeDlg: false,
      update: null, updateDlg: false, updating: false, dlPct: 0,
      dlRecv: 0, dlTotal: 0, dlSpeed: 0,   // 下载明细: 已下载/总字节/平滑速度(bytes/s)
      upPhase: 'idle',       // 升级阶段: idle(未开始/信息页) → download(下载中) → verify(校验中)
                             // → install(自动安装中) → done(完成); error(失败, 可重试/手动安装)
      upMsg: '',             // 当前阶段实时文案(python update_progress 事件推送, 2026-11-20)
      upErr: '',             // 升级失败提示(失败后留在弹窗内可见, 可重试/手动安装)
      upResult: null,        // 升级结果回执(新版/老版启动时 python 回读落盘状态推送, 2026-11-20)
      upResultDlg: false,    // 升级结果弹窗(成功=庆祝; 失败=原因+手动安装/打开文件夹出路)
      logoErr: false,
      // ── 工作台 ──
      // ── @素材引用(2026-11-26, 移植 test12): 提示词光标处插入 @图片N/@视频N/@音频N ──
      promptCaret: { s: null, e: null },   // 提示词 textarea 失焦时记忆的光标(点「@素材」按钮必失焦)
      // ── 引入素材(2026-12-02): 一个浮层三个来源(本次素材 / 剧本资产库 / 本地文件) ──
      //    test12 的「引入素材 @」+ 本机剧本资产库(al_list)接到一起, 各栏共用。
      assetPick: {
        open: false, tab: 'cur', ctx: null,   // ctx = 目标栏(表单/画布)的适配层
        libRows: [], libKind: '', libSearch: '', libLoading: false,
        x: 0, y: 0, busy: false, keep: false,
        // at = 输入 @ 触发的候选模式: {from,to,kw} 是待替换的「@关键词」区间
        at: null, kw: '', hi: 0,
      },
      assetCaret: { s: null, e: null },        // 浮层打开瞬间记下的光标(点按钮会失焦)
      accounts: [],
      taskCounts: {},
      // 2026-12-23(第三十五批): 按类型分的「排队中+生成中」数(左侧菜单角标)
      taskPending: {},
      // ── 个人中心 · 算力(只读查询, 计费全部在服务端) ──
      power: { balance: '0.00', total_granted: '0.00', total_used: '0.00', types: [], loading: false, loadedAt: 0 },
      powerLogQ: { biz_type: '', ai_type: '' }, powerLogPage: 1, powerLogSize: 10,
      powerLogs: { rows: [], total: 0, loading: false },
      // ── 爆品复刻(2026-11-04): 选视频→上传→AI拆解→canvas截帧→AI重绘→本地历史 ──
      rkx: {
        cfg: null,               // {price,max_mb,max_seconds,frame_count,max_frames}
        name: '',                // 爆品复刻名称(用户起, 列表区分用, 空则回退视频名)
        video: null,             // {path,name,size} 本地选中的爆品视频
        up: null,                // 上传返回 {file,url,mb,duration,...}
        anl: null,               // 拆解返回 {token,timestamps,shots,prompt_ai,aspect,charged,...} + video_file/url
        stage: '',               // '' | uploading | analyzing | frames | redrawing | done
        stageMsg: '',
        stageStart: 0,           // loading 框计时起点(ms)
        elapsed: 0,              // loading 框已耗时(秒, 每秒跳动)
        _tick: null,             // 计时器句柄(不参与渲染)
        capturing: false,        // 截帧循环进行中(阻塞选视频/重置)
        redrawing: false,        // AI 重绘进行中(阻塞选视频/重置)
        frames: [],              // [{ts,desc,status,url,srv,msg}] status: wait|cap|ok|fail
        history: [], histLoading: false,
        histPage: 1, histSize: 10,   // 本地历史分页(前端切页)
        _thumbs: {},             // rec.id → dataURL 缩略缓存(列表缩略懒加载)
        useDlg: false, useRec: null, useThumbs: [], usePrompt: '', useAuto: false,  // 「使用」弹窗
        // ── 批量复刻(2026-11-16, 2026-11-19 多平台化): 三平台口令逐条添加 →
        // 本机解析去重 → 勾选 → 全自动流水线 ──
        mode: 'single',          // single(单条精修, 原流程) | batch(批量复刻)
        batchName: '',           // 批量作业名(选填, 默认按发起时间)
        batchTokens: [''],       // 口令条目列表(每行一条; 粘贴含多链接文案会自动拆行)
        batchParsing: false,     // 解析进行中(本机 Chromium 打开目标平台, 较慢)
        batchResults: [],        // 解析结果 [{ok,platform,kind,id,title,author,cover,duration_ms,url,backup,_cerr} 或 {ok:false,token,platform,dup,error}]
        batchSel: [],            // 勾选的解析结果下标(≤10, 与后端 BATCH_MAX_ITEMS 同口径)
        batchStarting: false,    // 发起防重
        batchJobs: [],           // 批量作业列表(rkx_batch_event 原位热更)
        batchLoading: false,
        batchOpen: 0,            // 展开明细的作业 id(0=全部收起)
        // ── 后台复刻任务队列(2026-12-25 · P50-RKJOB): 单条/批量复刻都转后台, 前台不卡 ──
        jobs: [],                // 正在运行中的任务(rkx_job_event 原位热更 + 兜底轮询)
        jobLoading: false,
        jobStarting: false,      // 发起防重
        jobId: 0,                // 当前盯着的任务 id(0=没盯)
        jobOverlayHide: false,   // 用户点了「转后台运行」→ 收遮罩, 任务继续跑
        jobEngines: {},          // 引擎→任务类型(桥层下发 = LJ_ENGINE_TYPE 单一来源)
        jobTimer: null,          // 兜底轮询句柄(没有任务在跑时自停)

      },
      // ── 短视频解析(2026-11-18, 移植 test10): 抖音/快手/小红书口令一站式解析+下载 ──
      // 解析在本机 Chromium 直跑(与爆品复刻共用会话锁), 下载本机直链落 data/svparse/;
      // 抖音候选存在时 bridge 自动按需拉总后台配置的登录 Cookie, 前端无感。
      svp: {
        text: '',                // 粘贴的混合口令原文(三平台可混粘)
        parsing: false,          // 解析进行中(打开本机浏览器, 较慢)
        results: [],             // 解析结果 [{ok,platform,id,kind,title,author,duration_ms,cover,url,backup,images?,_cerr} 或 {ok:false,token,platform,error}]
        sel: [],                 // 勾选的可用结果下标
        dlRunning: false,        // 下载进行中(svparse_download_event 维护)
        dlDone: 0, dlTotal: 0,   // 下载总进度(完成条数/总数)
        dlRows: [],              // 每条下载行 {idx,total,seq,name,mb,pct,ok,error,file,done}
        dlMsg: '',               // 收尾提示(全部完成/已取消)
        hist: { items: [], page: 1, pages: 1, total: 0, loading: false },   // 解析记录(本地落库, 分页)
      },
      // ── 剧本分镜工作台(2026-11-18, 竞品协议适配): 剧本文案 → AI 分镜 → 资产库@引用
      // → 逐镜豆包视频(复用现役 video 队列) → 剪映草稿直写(纯本地, 剪映重启即见)。
      // 作品/资产/分镜落本地 data.db(sb_projects/sb_assets/sb_shots); 编辑/发起/导出全免费,
      // 仅 AI 分镜走服务端按次计费(失败自动退款)。
      // ── 跨页接力(2026-12-22 第十一批): 跳到别的页面时, 把"你从哪来 / 已经做了什么 / 下一步做什么"
      //   一起带过去, 落地页顶部显示一条横幅。纯前端 state, 不落库、不调接口、不动任何计费语义。
      handoff: null,
      sb: {
        view: 'list',            // list 作品列表 | work 作品工作台
        rows: [], loading: false,        // 作品列表(sb_projects)
        // 剧集(2026-12-11): seriesId=0 表示"全部"; 作品可挂到剧集下,
        // 工作台顶部的集 tab 条在同剧集作品间左右翻
        series: [], seriesId: 0, siblings: [],
        // 第二十三批: 剧集工作台(一部剧的总控台) —— 剧集库 → 剧集 → 集列表
        seriesOv: { list: [], loading: false, cur: null, newName: '',
                    renaming: false, renameName: '', merging: false,
                    orch: null, orchTimer: 0,
                    export: null, exportTimer: 0 },   // 第二十八批: 交付包导出态
        // 第二十二批: 新建作品可挂剧本(script_list 行) —— 正文自动带入 + 角色卡落成角色资产
        scripts: [],
        scripts: [], seriesDlg: false, seriesDlgId: 0, seriesDlgName: '', seriesDlgSaving: false,
        // 2026-12-23(第三十二批): 剧集级"规格"表单 —— 一部剧一套规格
        seriesSpec: { ratio: '9:16', style: '', resolution: '', duration: 15 },
        seriesSpecSaving: false,
        // 新建/编辑作品表单(弹窗用, 工作台头部直接绑 form 热改)
        dlg: false, dlgSaving: false,
        // 2026-12-22(第十三批): 「补基准图」按张扣算力 → 卡片级在途锁; 一键成片是全站最贵的编排 → 启动锁
        assetImgBusy: {}, orchStarting: false,
        form: { title: '', script_text: '', style: '', ratio: '9:16', black_first: false,
                 series_id: 0, script_id: 0, theme_id: 0 },
        id: 0,                   // 当前作品 id(0 = 未打开工作台)
        proj: null,              // 当前作品行(sb_project_detail.project)
        assets: [],              // 资产列表(kind: role/scene/prop)
        shots: [],               // 分镜列表(数组顺序 = 时间线顺序, 与导出剪映一致)
        detailLoading: false, saving: false,
        account: '',             // 逐镜视频豆包账号(空 = 队列自动分配)
        assetTab: 'role',        // 资产库页签: role | scene | prop
        aDlg: false, aSaving: false,
        aForm: { id: 0, kind: 'role', name: '', description: '', visual_prompt: '', image_path: '' },
        // 提示词方案(2026-12-11): 一套方案 = 多个 slot, 换题材整套换
        // 第二十七批: 内置题材库(5 分组 34 题材) + 通用词库 + 两级下拉
        prDlg: false, prRows: [], prSlotDefs: [], prCurrent: null, prSaving: false,
        prForm: { id: 0, name: '', slots: {} },
        prGroups: [], prGroup: '', prCommon: [],
        seriesThemeDlg: false, seriesThemeBusy: false,
        // 资产形态变体(2026-12-11): 角色在连续剧里换装, 每段镜用不同形象
        vDlg: false, vAsset: null, vRows: [], vLoading: false, vSaving: false,
        vForm: { id: 0, name: '', shot_from: 0, shot_to: 0, visual_prompt: '',
                 image_path: '', identity_ref: '' },
        vImgBusy: {},
        sDlg: false, sSaving: false,
        // 第二十九批: 分镜正文导入 / 全篇编辑
        segDlg: false, segText: '', segCount: 0, segMode: 'import',
        sForm: { id: 0, shot_no: '', size: '中景', duration: 15, camera: '固定',
                 description: '', visual_prompt: '', dialogue: '', refs: [] },
        sRefField: 'visual_prompt',   // @引用芯片插入的目标字段(画面描述/视觉提示词)
        aiDlg: false, aiAction: 'generate', aiInstruction: '', aiBusy: false,
        aiText: '', aiIssues: null, aiPatched: 0,   // 多套提示词: 助手回答/质检报告/定向修改数
        jyDlg: false, jyChecking: false, jyCheck: null,   // 剪映导出预检(sb_jy_check)
        jyBusy: false, jyProgress: '', jyResult: null, jyErr: '',
        jyCustom: '',            // 预检弹窗里的自定义草稿根目录输入(空 = 自动探测)
        scriptDlg: false,        // 剧本正文编辑弹窗(工作台头部「剧本正文」入口)
        playDlg: false, playShot: null,   // 分镜视频预览弹窗
        // 发起前全量体检(2026-11-26): issues=[{level,title,detail}], chkThen=通过后回调
        chkDlg: false, chkIssues: null, chkThen: null, chkBusy: false,
        // 按标点拆镜弹窗(免费, 前端正则切分): total=目标总时长(秒)
        splitDlg: false, splitBusy: false, splitOver: null,
        matchBusy: false,        // 一键批量匹配 @素材 进行中
        assetImgBusy: false,     // 一键补齐资产基准图 进行中
        ffBusy: false,           // 批量出首帧图进行中(2026-11-26 两段式)
        libDlg: false, libRows: [], libLoading: false, libSaving: false,
        libSel: {}, libSearch: '',   // 素材库导入弹窗: 勾选 id→true + 搜索词
        cm: { show: false, x: 0, y: 0, shot: null },   // 分镜卡片右键菜单
        viewMode: 'cards',      // 分镜时间线视图: cards 竖排卡片 | table 总览表(2026-12-11)
        gridBusy: false,         // 四宫格分镜图合成中(2026-12-11)
        grids: [],               // 第二十四批: 本集的四宫格图(总览表「宫格图」列)
        reverseBusy: false,      // 视频反推剧本进行中
        multi: false,            // 分镜多选模式开关(右键菜单进入)
        pbDlg: false, pbBusy: false, pbMode: 'prefix', pbText: '', pbFind: '', // 批量改提示词(第三十一批)
        selIds: {},              // 分镜多选: 勾选 id→true(批量出首帧/批量删除)
        orch: { stage: '', stage_cn: '', running: false, canceling: false,
                done: 0, total: 0, failed: 0, error: '' },   // 一键成片编排状态(2026-11-24)
        // 一键全流程配置弹窗(2026-12-11): 跑之前先让客户看清要跑哪几步/烧多少算力
        orchCfg: {
          dlg: false,
          engine: 'doubao', res: '720p',
          accMode: 'rotate', accKey: '',
          ai: true, assets: true, shots: true, jy: true, merge: true,
          retryImg: 0, retryVideo: 1,
        },
        _projEditId: 0,          // 作品弹窗编辑态(>0 = 编辑既有作品)
        _formSync: 0,            // 表单已同步过的作品 id(防轮询覆盖用户编辑)
        thumbs: {},              // 本地图片缩略缓存(path → dataURL, 懒加载)
        vthumbs: {},             // 分镜视频抽帧缩略缓存(video_path → dataURL, 懒加载)
        _thumbBusy: {},          // 缩略加载去重(path → true)
        _vtBusy: {},             // 视频抽帧去重(path → true)
        _vtFail: {},             // 抽帧失败时间戳(path → ms), 60s 内不重试防空跑 ffmpeg
      },
      // ── 短剧二创(2026-12-11): 整部短剧挑高光段 + 二创滤镜多版本(矩阵去重) ──
      dr: {
        tab: 'remix',            // remix 高光二创 | fission 裂变去重
        tools: null,             // ffmpeg 组件状态
        src: '', outDir: '',
        items: [], scanned: false, analyzed: false,
        count: 3, minMin: 1, maxMin: 3, useAsr: 0,
        recap: null,
        busy: false,
        job: { stage: '', stage_cn: '', pct: 0, msg: '', error: '' },
        _pollTimer: null,       // 二创轮询定时器(单一轮询源, 2026-12-11)
        results: [],
        opts: { strength: 'standard', filt: 'none', noise: 5, crop_pct: 0.5,
                unsharp: 0, warm: 0, out_height: 1080, no_remix: false },
        vignettePct: 0,
        stickers: [],
        // 裂变
        fis: { file: '', cutMin: 1.0, cutMax: 3.0, count: 3, cuts: [], hint: '',
               items: [], busy: false, done: false },
      },
      // ── 短剧/漫剧(2026-11-19, JingpinAI 3.3.0 同源移植) ──
      // 三个子页签: novel 小说创作(七要素→大纲蓝图→逐章正文→docx/转漫剧)
      // works 漫剧作品(source=manga 分镜作品, 进 sb 工作台逐镜生成)
      // lib 剧本资产库(跨作品角色/场景/道具复用, 与 sb_assets 双向打通)
      // 小说/素材全落本地 data.db; 大纲/正文走 chat 队列(豆包引擎纯本地执行);
      // nv_event 推送 + 3s 轮询兜底驱动详情页状态刷新。
      manga: {
        tab: 'novel',            // novel | works | lib
        // ── 小说创作 ──
        novels: [], nvLoading: false,
        nvDlg: false, nvSaving: false,
        nvForm: { id: 0, title: '', protagonist: '', personality: '',
                  worldview: '', conflict: '', style_pref: '', genre: '' },
        id: 0,                   // 当前打开的小说(0 = 列表视图)
        proj: null, chapters: [], stats: null, options: {},
        bpDlg: false, bpSaving: false, bpText: '',        // 蓝图编辑弹窗
        previewDlg: false, previewText: '', previewChapters: 0, previewTruncated: false, // 剧本文案预览(第三十一批)
        chDlg: false, chSaving: false,
        chBusy: false,          // 2026-12-22(第十三批): 生成正文在途锁(双击会重复排豆包任务)
        chForm: { id: 0, title: '', outline: '', content: '' },
        planCount: 12,           // 生成大纲的规划章数
        accKey: '',              // 发起豆包任务用的豆包号(空=调度器自动分配)
        nvBusy: false,           // 生成大纲/批量逐章按钮忙碌锁
        // 2026-12-25(第五十六批): 大纲写完后自动逐章写正文(默认开) + 进度遮罩
        autoBody: true,
        genHide: false,
        // ── 漫剧作品 ──
        works: [], worksLoading: false,
        mkDlg: false, mkSaving: false,
        mkForm: { novel_id: 0, title: '', preset_key: 'xianxia3d',
                  style_custom: '' },
        // 转漫剧后的「下一步」引导(2026-12-20: 客户说漫剧制作看不懂)
        nextDlg: { show: false, pid: 0, title: '', chapters: 0, truncated: false },
        presets: [], presetsLoading: false,
        // ── 剧本资产库 ──
        libRows: [], libKind: '', libSearch: '', libLoading: false,
        // 2026-12-23(第三十三批): 剧本资产库按剧本分组 —— libWork=当前选中的剧本
        //   (''=全部 / 'none'=未归档 / 'sb:12'=某个分镜作品), libWorks=剧本清单
        libWork: '', libWorks: [], libAllCount: 0, libNoneCount: 0,
        libSel: {},             // 素材库多选导入: 勾选 id→true(2026-11-26)
        libToProjDlg: false, libToProjRows: [], libToProjLoading: false,
        libToProjSaving: false, libToProj: 0,
        libDlg: false, libSaving: false,
        libForm: { id: 0, kind: 'role', name: '', description: '',
                   visual_prompt: '', image_path: '' },
        libPullDlg: false, libPullProj: 0,   // 「从分镜作品收藏」弹窗
        libPullLoading: false,
        libImgBusy: {},         // 素材库基准图在途锁(按张扣算力, 防重复入队)
        pullRows: [],           // 收藏弹窗里的分镜作品候选(sb_projects 全量)
        _mkTitle: '',           // 转漫剧弹窗里来源书名(占位符展示用)
        _mkNovel: null,         // 转漫剧弹窗的目标小说(不在列表里时单独兜底, 不污染 novels)
        glossaryOpen: false,    // 名词对照表展开(2026-12-21 第八批 UI 重整)
      },
      // ── 漫剧工作台(2026-12-24, 四步流水线): manga 页第 4 个子页签 ──
      // ① 全剧资产+参考图 → ② 固定15秒分镜 → ③ 12引擎逐镜生成视频 → ④ 本机 ffmpeg 拼接成片。
      // 全走 md_* 桥接口: md_event 推送 + 3s 轮询兜底; 不动四层 nav 键集合。
      md: {
        tab: 'list',            // list=项目列表 | ws=项目工作台
        step: 1,               // 2026-12-25(第五十五批): 工作台分步 Tab(1资产 2分镜 3出片 4拼接)
        page: 1,               // 项目列表分页
        lock: { open: false, title: '', tip: '' },   // 全局 loading 遮罩(归纳/出图在后台队列跑)
        db: { checked: false, ok: true, count: 0 }, // 豆包号绑定状态(发起前查)
        dbDlg: false,          // 没绑豆包号时的提示弹窗
        manualDlg: false, manualBusy: false,
        manualForm: { role: '', scene: '', prop: '' },
        thumbs: {},            // 本地图片路径 → dataURL(资产缩略图)
        libSynced: 0,          // 已同步进全局角色库的条数
        _assetCnt: -1,         // 资产条数(变了才去问一次同步条数)
        loading: false,
        createKind: 'manga',    // drama=新建短剧 | manga=新建漫剧(决定画风默认值)
        libSyncing: false,      // 同步到角色场景道具库进行中
        projects: [], engines: [],
        pid: 0, detail: null,   // detail = md_project_detail 返回
        createDlg: false, creating: false,
        createMode: 'novel',    // novel=从小说 / text=粘贴剧本 / file=剧本文件
        createForm: { title: '', novel_id: 0, style_key: 'real', ratio: '9:16', text: '' },
        createScriptPath: '',
        assetMode: 'doubao',    // ① 资产归纳(第五十五批): 默认豆包会话(客户原话"默认豆包会话吧")
        assetImgEng: 'doubao',  // ① 参考图(第五十五批): 默认豆包图片
        // 2026-12-25(第五十六批): 豆包会话用哪个豆包号(空=自动挑空闲的号)
        accKey: '',
        // 2026-12-25(第五十七批): 单镜提示词预览弹窗(@图片N 对照表 + 未匹配/缺图警告)
        shotDlg: { open: false, loading: false, data: null, shot: null },
        _nameSet: null, _nsFor: null,   // 资产名索引缓存(按 detail 失效)
        sbMode: 'cloud',        // ② 分镜: cloud=服务端 / doubao=本机豆包会话
        engKey: '',             // ③ 选中引擎 key
        precheck: null, prechecking: false,
        planName: '',           // ④ 拼接方案名(留空=默认全选已生成镜头)
        busy: false,
        _detailAt: 0,           // 推送→详情刷新节流
      },
      // ── 无限画布(2026-11-05): 分镜板拖拽编排 → 拼提示词 → 复用豆包视频链路建单 ──
      // 数据口径与服务端 CanvasProject 对齐: 节点={id,x,y,title,prompt,duration,
      // images[],size,camera,transition,collapsed,characters}; 总时长硬上限 15 秒。
      cv: {
        cfg: null,               // {price_canvas,price_t2i,max_nodes,max_images,total_seconds,max_shots}
        id: 0,                   // 当前画布 id(0 = 还没落库的新画布)
        title: '',               // 画布名称(列表区分用)
        global: '',              // 全局提示词(风格/主题/氛围)
        style: '',               // 全局画面风格(2026-11-06 P1-2, 服务端拼进全片提示词)
        ratio: '9:16',           // 2026-12-22(第十二批): 全片比例(本机设置, 每一镜都按它生成)
        pubBusy: false,          // 2026-12-22(第十三批): 逐镜批量出片在途锁(真正扣费的 canvas_batch_publish)
        nodes: [],               // 镜头节点(数组顺序 = 分镜顺序, x/y 只是画布摆放)
        chars: [],               // 角色卡 [{id,type,name,desc,img}]
        view: { x: 40, y: 20, z: 1 },   // 画布视口(平移+缩放)
        sel: null,               // 选中节点 id
        seq: 0,                  // 节点 id 序号
        list: [], listLoading: false, listDlg: false,   // 我的画布列表
        dirty: false, saving: false, saveTxt: '自动保存已开',
        states: [], pos: -1, lastPush: 0,               // 撤销/重做栈
        aiDlg: false, aiIdea: '', aiCount: 4, aiBusy: false,   // AI 写分镜
        aiResult: null,                                          // AI 分镜结果(镜头数组)
        prevDlg: false, prevLoading: false, prevData: null,    // 预览弹窗 {prompt,shots,duration,images}
        newDlg: false, newName: '',    // 新建画布弹窗(2026-11-06): 先命名创建再操作
        launching: false,        // 发起视频(下载参考图 → 填豆包视频表单)进行中
        batchBusy: false,        // 逐镜批量出片(拆镜→选引擎→逐镜入队)进行中(2026-11-25)
        uploading: 0,            // 参考图上传计数(>0 时节点图区显示上传中)
        genId: null,             // AI 概念图生成中的节点 id(2026-11-06 P1-1, 一次只生成一张)
        trying: null,            // 单镜试拍进行中的节点 id(2026-11-06 P1-3)
        styleDlg: false,         // 全局风格弹窗(2026-11-06 P1-2)
        tplDlg: false, tplList: [], tplLoading: false,  // 画布模板库(2026-11-06 P1-4)
        moreOpen: false,        // 工具条「⋯ 更多」下拉是否展开(第十五批)
      },
      // ── 视频模板库(2026-11-12): 剧情模板浏览 → 换商品名 → 一键填豆包视频页 ──
      // 列表一次拉全量(32套≈110KB)前端缓存, 分类/搜索全在本地过滤不再发请求;
      // 商品名替换走服务端确定性替换(不用 LLM); 封面/演示视频远程直链直载不落盘。
      vt: {
        list: [], categories: [], loading: false, err: '',
        cat: '',                // 当前分类筛选('' = 全部)
        kw: '',                 // 标题/卖点关键词(本地过滤)
        dlg: false,             // 模板详情弹窗
        cur: null,              // 当前查看的模板(完整含 text)
        product: '',            // 用户填的商品名
        prompt: '',             // 最终提示词(替换预览后, 可手改)
        replaced: false,        // 服务端是否做了替换
        busy: false,            // 替换请求进行中
        coverErr: {},           // tplId → true 封面加载失败(占位图兜底)
        tips: [],               // 2026-11-12 模板参考图建议(详情弹窗展示 + 填入豆包视频页后横幅)
        tipsShow: false,        // 豆包视频页建议横幅开关(用户可关闭)
        tipsTitle: '',          // 建议来源模板名(横幅展示)
      },
      // ── 短剧向导(2026-11-25, 竞品带货/探店短剧同源移植): 3 步向导状态 ──
      // dsd(带货)/tds(探店)共用一套状态, dsdEnter(kind) 切换时重置流程;
      // AI 两环走服务端 DsdAi(T15_POWER_CANVAS 按次, 失败自动退款), 图片复用
      // ai_ref 直链(canvas_upload_image 同款); 第3步应用二选一:
      //   A 落分镜工作台(dsd_to_sb → 白送逐镜生成/一键成片/剪映导出)
      //   B 逐镜批量出片(canvas_batch_publish → engSelOpen 选豆包/H3, 无限发布同链路)
      dsd: {
        kind: 'dsd',           // dsd=带货短剧 / tds=探店短剧
        step: 1,                 // 1 素材 / 2 方案 / 3 结果
        imgBusy: false,          // 图片上传中(计数)
        images: [],              // [{path(本机), url(base64预览), remote(ai_ref直链)}]
        hint: '',                // 补充线索(商品名/店铺名/类目)
        points: '',              // 卖点文案(AI 识别结果, 可手编)
        pointsBusy: false,
        industry: '',            // 行业/品类(可空)
        mode: '',                // 叙事风格 key(DSD_MODES/TDS_MODES)
        duration: 30,            // 成片时长 15/30/45/60
        direction: '',           // 卖点方向/剧情方向(可空)
        persona: '',             // 口播人设(可空)
        scriptText: '',          // 用户自己的口播稿(可空)
        ratio: '9:16',           // 画幅 9:16 / 16:9 / 1:1
        genBusy: false,          // 分镜生成中
        _autoMode: false,        // 本次风格是自动推荐的(不写进记忆参数)
        prefMode: '',            // 记忆里的风格(卡片上标「上次用的」)
        _prefsLoaded: false,      // 偏好是否已从 localStorage 拉过
        shots: [],               // 兼容字段(旧模板已不直接用)
        title: '',               // 作品标题(落分镜工作台用)
        applyBusy: false,        // 落库/发布进行中
        autoBusy: false,         // 一键跑完整批进行中
        varyCount: 0,            // 换个创意计数(>0 后每次生成都带轮换变化指令)
        shopName: '',            // 商品名 / 店铺名
        shopAddr: '',            // 探店: 地址 / 商圈
        shopLink: '',            // 带货: 商品链接(选填)
        priceAnchor: '',         // 价格锚点(到手价 / 人均)
        previewOn: false,        // 第 3 步显示每镜实际提示词
        // ── 第二代的批量队列 / 历史 / 导出(2026-12-25) ──
        items: [],               // 队列项 [{id,seq,label,image,remote,status,error,points,shots,params}]
        batchId: 0,              // 当前队列 id(桥端)
        batchBusy: false,        // 队列运行中
        cancelFlag: false,       // 取消标记(跑完当前这条就停)
        hist: [],                // 生成历史
        histKind: '',            // 历史筛选('' = 全部 / dsd / tds)
        histOpen: 0,             // 正在查看的历史 id
        lastExport: '',          // 最近一次导出的文件路径
      },
      // ── 剧本模式(2026-11-18, 移植 test10 DoubaoScript): 豆包视频页三模式 ──
      // 拆剧(chat)/角色归纳(chat)/定妆照(image)/逐集视频(video)全部经本地队列复用豆包引擎
      // (纯本地执行, 不经服务器算力); 状态落 data.db(script_scripts/script_episodes),
      // 流程推进在 ScriptOrch(队列终态回调), UI 只读写 + 呈现 + script_event 实时推送。
      // 2026-12-09(用户要求): 豆包视频的「创作模式」迁到「视频专区」——
      // 两个页面各自的模式互不干扰(剧本/详情数据共用)。
      xcdhMode: 'video',       // video(视频模式, 默认) | auto(自动剧本) | manual(剧本模式)
      rbMode: 'video',         // RB任务-视频 的创作模式(2026-12-19 从视频专区-H3 搬来)
      // 2026-12-10(视频专区-豆包): 同一套三模式, 但逐集视频走豆包VIP通道
      dbgMode: 'video',        // video | auto | manual
      scr: {
        mode: 'video',          // video(视频模式, 默认) | auto(自动剧本) | manual(剧本模式)
        list: [], listLoading: false,    // 剧本列表(script_list, 列表不带正文大字段)
        detailId: 0,            // 当前打开的剧本 id(0 = 列表/新建视图)
        detail: null,           // script_detail 结果 {script, options, gen, char_sheet, episodes, counts, video_paths}
        detailLoading: false,
        genForm: null,          // 生成设置表单(与 typeForms.video 同构, 存进 options.gen)
        autoForm: { title: '', scriptText: '', bible: '', fixedEpisodes: 0, autoGenerate: '0' },
        manualForm: { title: '', bible: '' },
        epForm: { content: '', summary: '' },   // 手动加集(集号自动排)
        editDlg: false, editForm: null,         // 单集编辑弹窗 {id, episode_no, content, summary}
        metaDlg: false, metaForm: null,         // 剧本信息编辑弹窗 {title, char_bible, script_text}
        playDlg: false, playEp: null,           // 集视频预览弹窗(episode 行)
        // 第三十批: 剧本整本转成一部剧
        seriesDlg: false, seriesSaving: false,
        seriesForm: { name: '', profile_id: 0, ratio: '9:16' },
        expandEp: 0,            // 展开正文预览的集 id(0=全部收起)
        busy: false, genBusy: false,
        overlayHide: false,     // 拆剧/角色归纳全屏遮罩是否已手动收起(下次发起自动复位)
        _thumbs: {},            // path → dataURL 缩略缓存(定妆照)
      },
      // ── 视频拼接(2026-11-14): 本地 ffmpeg 直拼, 纯本地不经服务器/不耗算力 ──
      // 数据口径与 bridge merge_* API 对齐: picks=选片队列(数组顺序=拼接顺序, 可拖拽),
      // thumbs 缓存抽帧 dataURL; merge_event 推送实时刷 running 行, 终态自动刷新列表。
      mg: {
        tools: null,            // merge_tools 结果 {ok, ffmpeg, ffprobe, msg}(null=检测中)
        picks: [],              // [{path,name,size}] 选片队列(去重, ≤50 段)
        thumbs: {},             // path → dataURL 缩略缓存(选片网格 + 任务列表成片共用)
        thumbBusy: {},          // path → true 抽帧进行中(防并发重复起 ffmpeg)
        name: '',               // 成品名称(空=服务端按时间生成「拼接_时间」)
        mode: 'auto',           // auto智能 | copy无损(参数一致) | transcode强制转码
        starting: false,        // 提交按钮转圈(同步探测阶段秒级)
        dragIdx: -1, overIdx: -1,   // 拖拽排序状态(源下标 / 悬停目标下标)
        jobs: [], loading: false,   // 任务列表(当前页 10 条)
        page: 1, pages: 1, total: 0,
        runningId: 0,           // 在跑作业 id(merge_event 维护, 跨页也知道有任务在跑)
        enhOpen: false,         // 一键成片高级选项面板展开
        // 一键成片(2026-11-14): 转场/滤镜/字幕/BGM 全自动或手动, 参数口径与
        // video_merge.pick_recipe 对齐; subtitle/bgm 存本地绝对路径(不上传)
        enh: {
          on: false,            // 启用一键成片(固定走本地两 pass 转码流水线)
          random: true,         // 随机配方: 转场+1~2 款轻滤镜自动挑选(轻微档不毁片)
          transition: 'random', // random | 转场名 | ''(不加转场)
          filters: 'random',    // random | 滤镜名 | 'none'(不加滤镜)
          spec: 'auto',         // auto | 720p | 1080p
          td: 0.5,              // 转场时长(秒, 片段过短引擎会自动夹紧)
          title: true,          // 片头标题(取成品名, 前 3.8 秒淡入淡出)
          subtitle: '', subtitleName: '',   // 字幕文件路径/展示名(.srt/.ass/.ssa)
          bgm: '', bgmName: '',             // BGM 路径/展示名(循环铺满+自动压音量)
        },
      },
      // ── 智能字幕/视频切片/视频工具箱(2026-11-17): 三页共用 tool_* API 与 ts 状态 ──
      // 与视频拼接同范式: 选文件(本地路径直用) → bridge 起本地 ffmpeg/whisper → tool_event
      // 推进度 → 产物落 downloads/。单并发闸: 同一时刻只跑一个本地任务(拼接/工具共用语义各自独立)。
      ts: {
        status: null,           // tool_status 结果 {ffmpeg_ok,asr_ok,model_ready,running,running_kind,ok}(null=检测中)
        file: null,             // {path,name,size} 当前选中源文件(单文件口径)
        thumb: '',              // 源视频抽帧预览(merge_thumb 复用, 音频为空)
        busy: false,            // 提交防重(选文件/发起期间)
        jobs: [], loading: false,   // 任务列表(当前页 10 条, 三页各看各的 kind 过滤)
        page: 1, pages: 1, total: 0,
        runningId: 0,           // 在跑作业 id(tool_event 维护, 跨页也知道有任务在跑)
        srcPath: '',            // 最近一次发起作业的源文件路径(终态后清空输入组件用)
        // 智能字幕页: mode=subtitle 出字幕 | copy 提文案(P0-4 文案提取并入本页, 同走 whisper)
        subMode: 'subtitle',
        subLang: 'zh', subBurn: false, subSize: 'mid',
        // 视频切片页: slMode=count 均分段数 | len 固定时长 | custom 自定义起止(单段)
        slMode: 'count', slSegs: 5, slLen: 60, slStart: '', slEnd: '', slAccurate: true,
        // 视频工具箱页: tbTab=功能页签(audio/mute/compress/speed/gif) + 各自参数
        tbTab: 'audio',
        tbFmt: 'mp3', tbBr: 192,
        cmLevel: 'mid', cmFmt: 'mp4', cmScale: '',
        spRate: 1,
        gfFps: 12, gfW: 480, gfClip: false, gfStart: '', gfDur: 10,
        // ── 第四十八批(2026-12-24): 视频工具箱重写 ──
        multi: [],              // 工具箱多文件清单(批量处理)
        queue: [],              // 批量待发队列
        queueCurId: 0,          // 批量队列当前作业 id
        queueRunning: false,    // 批量队列进行中
        queueDone: 0,           // 批量队列已完成个数
        filterKind: '',         // 工具箱任务列表按功能过滤(空=全部)
        reqSeq: 0,              // tsJobs 请求序号(只认最后一次响应, 防旧响应覆盖新列表)
        tabMem: {},             // 每个功能页签各自的参数(切走再切回不丢)
        presets: [],            // 参数预设(只存本机 localStorage)
        presetName: '',         // 预设名输入
        outDir: '',             // 输出目录(从已完成作业反推)
        srcPage: '',            // 发起作业时的页面(跨页清空保护)
        doneTip: '',            // 上一次作业完成提示
        pollTimer: null,        // 工具页轮询定时器
      },
      typePages: {
        chat: { noun: '对话', hint: '直接向豆包提问, 回复全文可一键复制',
                ph: '输入问题, 如: 帮我写一条农产品带货文案…' },
        image: { noun: '图片', hint: '文生图 / 图生图 · 图生图按上传的参考图出图',
                 ph: '输入画面描述, 如: 赛博朋克风格的城市夜景, 霓虹雨夜…' },
        video: { noun: '视频', hint: '按下方配置拼装专业提示词直接提交, 完成自动下载成片',
                 ph: '输入视频画面描述, 如: 一只橘猫在窗台伸懒腰, 阳光洒进来…' },
        // 2026-11-02(AI绘图): 中转 tt-image-2.5, 出图 URL 由客户端下载落本机, 不占豆包账号
        ai_image: { noun: 'AI绘图', hint: '文生图 / 图生图 · 云端出图自动下载到本机, 无需豆包账号',
                    ph: '输入画面描述, 如: 国风水墨山水, 大面积留白, 远山如黛, 高清细节…' },
        // 2026-11-02(AI数字人): 人像图+音频 → 可灵 kling-avatar 标准模式播报视频
        ai_dh: { noun: 'AI数字人', hint: '人像图 + 音频 → 数字人播报视频(标准模式), 出片自动下载到本机, 无需豆包账号',
                 ph: '动作描述(可选, 留空按音频内容自然播报), 如: 微笑着面对镜头说话, 偶尔配合内容做手势…' },
        // 2026-11-03(AI音乐): Suno V6 纯文本提交, 风格描述与歌词至少填一个
        ai_music: { noun: 'AI音乐', hint: '风格描述 + 可选歌词 → Suno V6 一次生成 2 首, 自动下载到本机, 无需豆包账号',
                    ph: '输入音乐风格描述(留空则必须填歌词), 如: 流行电子风, 节奏轻快, 适合短视频卡点…' },
        // 2026-11-23(云端Minimax-H3): 云端视频中转, 15 秒成片; 全能参考(图≤8/视频≤3/音频≤3)
        ai_h3: { noun: '云端Minimax-H3', hint: '画面描述(可选参考图/视频/音频) → 云端Minimax-H3 一次出 15 秒成片, 自动下载到本机, 无需豆包账号',
                 ph: '输入视频画面描述, 如: 一辆红色跑车在海边公路飞驰, 落日余晖, 电影质感…' },
        // 2026-11-27(云端Seedance 2.0 fast): 同云端视频中转 seedance2.0 族特惠版, 图≤9, 成片 15 秒
        ai_h3s: { noun: '云端Seedance 2.0 fast', hint: '画面描述(可选参考图≤9) → Seedance 2.0 fast 一次出片(15 秒), 自动下载到本机, 无需豆包账号',
                  ph: '输入视频画面描述, 如: 一只橘猫在铺满落叶的院子里追蝴蝶, 阳光斑驳, 治愈系…' },
        // 2026-11-30(云端Seedance 2.5): 按秒计费(0.16 算力/秒), 时长 4~30 秒可选
        // 2026-12-20: 参考素材上限按上游目录放宽到 图≤10 / 视频≤5 / 音频≤5
        ai_h3s25: { noun: '云端Seedance 2.5', hint: '画面描述(可选参考图≤10/视频≤5/音频≤5; 图 PNG/JPG/WEBP≤10MB, 视频 MP4/MOV/WEBM≤25MB, 音频 MP3/WAV≤15MB) → Seedance 2.5 一次出片(4~30 秒), 自动下载到本机, 无需豆包账号',
                    ph: '输入视频画面描述, 如: 一只橘猫在铺满落叶的院子里追蝴蝶, 阳光斑驳, 治愈系…' },
        // 2026-12-20(云端视频中转新增): 云端Seedance 2.6 / HappyWan / PixVerse V7
        ai_h3s26: { noun: '云端Seedance 2.6', hint: '画面描述(可选参考图≤10/视频≤5/音频≤5) → Seedance 2.6 一次出片(4~30 秒), 自动下载到本机, 无需豆包账号',
                    ph: '输入视频画面描述, 如: 一只橘猫在铺满落叶的院子里追蝴蝶, 阳光斑驳, 治愈系…' },
        ai_happywan: { noun: '云端HappyWan', hint: '画面描述(可选参考图≤50/视频≤10/音频≤10) → HappyWan 一次出片(5~45 秒), 自动下载到本机, 无需豆包账号',
                    ph: '输入视频画面描述, 如: 一只橘猫在铺满落叶的院子里追蝴蝶, 阳光斑驳, 治愈系…' },
        ai_pixverse: { noun: '云端PixVerse V7', hint: '画面描述(可选参考图≤30/参考音频≤5, 不收参考视频) → PixVerse V7 一次出片(10~60 秒), 自动下载到本机, 无需豆包账号',
                    ph: '输入视频画面描述, 如: 一只橘猫在铺满落叶的院子里追蝴蝶, 阳光斑驳, 治愈系…' },
        // 2026-12-06(无限量视频/图片专区): 中转通道, 档位动态下发(拉取一次)
        ai_xcdh: { noun: 'H3 视频专区', hint: '画面描述(可选参考图/视频/音频) → 免费档 H3 一次出片, 自动下载到本机, 无需豆包账号',
                   ph: '输入视频画面描述, 如: 一只橘猫在窗台伸懒腰, 阳光洒进来, 电影感…' },
        ai_xcdh_img: { noun: 'H3 图片专区', hint: '画面描述 → 免费档出图, 自动下载到本机, 无需豆包账号',
                       ph: '输入画面描述, 如: 清晨的海边木栈道, 穿白裙的女孩背影, 暖色晨光, 胶片质感…' },
        // 2026-12-08(视频专区-排队多): 通道, 逻辑与视频专区一致
        ai_agnes: { noun: '视频专区-排队多', hint: '画面描述(可选参考图/视频/音频) → 一次出片, 自动下载到本机, 无需豆包账号',
                    ph: '输入视频画面描述, 如: 一只橘猫在窗台伸懒腰, 阳光洒进来, 电影感…' },
        // 2026-12-10(视频专区-豆包): 豆包游客通道, 直连豆包画布, 不占豆包账号
        ai_db_guest: { noun: '视频专区-豆包', hint: '画面描述(可选参考图≤9) → 豆包匿名身份出片, 自动下载到本机, 无需豆包账号',
                       ph: '输入视频画面描述, 如: 一只橘猫在窗台伸懒腰, 阳光洒进来, 电影感…' },
        // 2026-11-16(小说智能体): 模板化提示词 → 豆包对话采集全文, 自动落 .md 产物
        novel: { noun: '小说', hint: '选模板填要素 → 自动拼结构化提示词发给豆包, 全文自动续写采集并落 .md 到本机',
                 ph: '书名 / 主题 / 核心创意, 如: 都市重生文, 主角重回2015年高考前夕…' },
        // 2026-11-16(法务智能体): 模板化提示词 → 豆包对话采集全文, 自动落 .md 产物
        legal: { noun: '法务', hint: '选模板填要素 → 自动拼结构化提示词发给豆包, 分析全文采集并落 .md 到本机',
                 ph: '按模板填写: 事情经过 / 合同全文 / 事实与要素 / 场景描述…' },
        // 2026-11-17(文案智能体): 短视频文案场景模板, 拼结构化提示词 → 豆包采集 → .md
        copywriter: { noun: '文案', hint: '选模板填要素 → 自动拼结构化提示词发给豆包, 文案全文采集并落 .md 到本机',
                      ph: '按模板填写: 商品名称与卖点 / 视频主题 / 爆款原文案…' },
        // 2026-12-25(第五十批): 视频反推剧本 —— 独立顶级菜单页(页面块在 typePages 分支之前,
        //   不会进这个通用生成表单; 这里只登记页面说明, 菜单/页头名对得上)
        vrev: { noun: '视频反推剧本', hint: '选一条本地视频 → 自动压缩上传 → 多模态模型反推出可拍摄的中文剧本',
                ph: '' },
      },
      typeForms: {
        vrev: { prompt: '', account_key: '' },   // 2026-12-25(第五十批): 视频反推剧本(独立页, 占位防通用代码取空)
        chat: { prompt: '', account_key: '' },
        // 2026-11-26(图生图): mode=t2i 文生图(原逻辑不变) / i2i 图生图(参考图必选,
        // 引擎发送时提示词自动附带「参考发送的图片」); refImages 与视频页同款结构
        image: { prompt: '', account_key: '', ratio: '1:1', mode: 't2i', refImages: [] },
        // test10 admin #doubao-video 视频模式配置(提交时按 test10 口径拼提示词)
        // 2026-11-02(问题2): 移除尾帧图选项, 仅保留参考图(≤9)
        video: {
          prompt: '', account_key: '', ratio: '16:9',
          // 清晰度档位(2026-11-24 对标竞品 720P/1080P/2K/4K): 720p=豆包原生直出;
          // 更高档位生成完本地 ffmpeg 超分到目标尺寸(队列闭环), 成本按档位倍率计秒
          resolution: '720p',
          sound: '1', subtitle: 'auto',
          lang: 'zh', speed: 'normal', bgm: 'auto', tone: '自然', sfx: [],
          soundExtra: '',
          subLang: 'zh-CN', subStyle: 'douyin', script: '', subExtra: '',
          noText: '1',
          refImages: [],          // [{path, name, url}] url=缩略图 dataURL(预览用)
          // 2026-12-12(用户要求): 把「视频专区-豆包」的真人照处理(素绘)挪到豆包视频,
          // 参考图里的真人转铅笔素描过人脸; auto=只转人像 / on=全转 / off=不处理
          portrait_stylize: 'auto',
        },
        // 2026-11-02(AI绘图): t2i=文生图 / i2i=图生图; 比例 auto=按提示词智能
        // 2026-11-13(批量出图): batchTab=single单个|batch批量; batchText=批量提示词(每行一张)
        ai_image: { prompt: '', mode: 't2i', ratio: 'auto', refImages: [],
                    batchTab: 'single', batchText: '' },
        // 2026-11-02(AI数字人): 人像图/音频单选({path,name,url}), prompt=动作描述可选
        ai_dh: { prompt: '', image: null, sound: null },
        // 2026-11-03(AI音乐): prompt=风格描述 / lyrics=完整歌词(至少一个);
        // mv=模型版本, instr=song歌曲|instrumental纯音乐, gender=演唱者(纯音乐时忽略)
        ai_music: { prompt: '', lyrics: '', mv: 'v6', instr: 'song', gender: 'auto' },
        // 2026-11-23(云端Minimax-H3): ratio=画面比例, refImages≤8(本地绝对路径, 引擎逐张上传)
        // 2026-11-25(云端Minimax-H3 全能参考): refVideos≤3 / refAudios≤3(本地绝对路径, 引擎逐个上传);
        // 只有 H3 表单自己持有这两个字段 —— 画布/逐镜跳转等入口不赋值, 不影响其它模版链路
        ai_h3: { prompt: '', ratio: '16:9', resolution: '1080p', refImages: [], refVideos: [], refAudios: [] },
        // 2026-11-27(云端Seedance 2.0 fast): ratio 含 1:1, duration 固定 15 秒, refImages≤9(只收图)
        ai_h3s: { prompt: '', ratio: '16:9', duration: 15, resolution: '1080p', refImages: [] },
        // 2026-11-30(云端Seedance 2.5): ratio 含 1:1, duration 4~30 秒, 参考图≤9 + 参考视频/音频≤3
        ai_h3s25: { prompt: '', ratio: '16:9', duration: 15, resolution: '1080p', refImages: [], refVideos: [], refAudios: [] },
        // 2026-12-20(云端视频中转新增 3 个视频模型): 同样是 ratio + duration + 参考素材
        // (PixVerse V7 上游不收参考视频 → 表单里没有 refVideos)
        ai_h3s26: { prompt: '', ratio: '16:9', duration: 15, resolution: '1080p', refImages: [], refVideos: [], refAudios: [] },
        ai_happywan: { prompt: '', ratio: '16:9', duration: 15, resolution: '1080p', refImages: [], refVideos: [], refAudios: [] },
        ai_pixverse: { prompt: '', ratio: '16:9', duration: 15, resolution: '1080p', refImages: [], refAudios: [] },
        // 2026-12-06(无限量视频专区): preset=上游档位(动态下发), resolution=清晰度(720p~4k, 本机增强),
        // refImages≤7(跟档位走)/refVideos≤1/refAudios≤1
        ai_xcdh: { prompt: '', preset: '', resolution: '720p', refImages: [], refVideos: [], refAudios: [] },
        // 2026-12-06(无限量图片专区): ratio=画幅比例, tier 固定免费档
        ai_xcdh_img: { prompt: '', ratio: '1:1', refImages: [] },
        // 2026-12-08(视频专区-排队多): seconds=时长(4~12秒), ratio=画幅,
        // refImages≤5/refVideos≤1/refAudios≤3(本地绝对路径, 引擎逐个上传换公网直链)
        ai_agnes: { prompt: '', seconds: '12', ratio: '16:9', resolution: '1080p',
                    refImages: [], refVideos: [], refAudios: [] },
        // 2026-12-10(视频专区-豆包): duration=时长(4~15秒, 游客通道硬上限15),
        // ratio=画幅(游客通道支持 auto), refImages≤9(本地绝对路径, 引擎逐张上传换豆包附件)
        // 清晰度固定 720p(游客通道只有 720P, 1080P 仅 Seedance 2.5 账号通道支持)
        ai_db_guest: { prompt: '', duration: 15, ratio: '9:16', refImages: [],
                       portrait_stylize: 'auto', use_proxy: 'auto',
                       dbg_mode: 'account' },
        // 2026-11-16(小说智能体): tpl=功能模板(outline大纲/chapter续写/persona人设/style仿写/book成书)
        // genre=题材, style=风格基调, words=单章字数, chapters=成书总章数, cont=续写轮数,
        // prev=前文/大纲(chapter), sample=示例文本(style); 缺键会导致页面模板读
        // typeForms.novel.tpl 直接 TypeError → 整页黑屏(1.0.125 修复)
        novel: { tpl: 'outline', genre: '都市', style: '', words: 2000, chapters: 10,
                 cont: 2, prompt: '', prev: '', sample: '', account_key: '' },
        // 2026-11-16(法务智能体): tpl=功能模板(consult咨询/contract合同审查/doc文书/law法条)
        // docType=文书类型, focus=合同审查特别关注点
        legal: { tpl: 'consult', docType: '起诉状', prompt: '', focus: '', account_key: '' },
        // 2026-11-17(文案智能体): tpl=功能模板(koubo带货口播/title爆款标题/script分镜脚本/
        // topic口播干货/style爆款仿写), style=文案风格, sample=爆款原文(style 模板必填)
        copywriter: { tpl: 'koubo', style: '种草带货', dur: 60, prompt: '', sample: '', account_key: '' },
      },
      // 无限量视频/图片专区(2026-12-06): 上游档位(动态下发) + 开通状态/套餐/账号模式
      xcdhPresets: [], xcdhPresetsLoaded: false, xcdhPresetsErr: '',
      xcdhSub: { active: false, loaded: false, expire_at: 0, expire_at_txt: '', days_left: 0,
                 plans: [], balance: '0.00', account_mode: 'shared', account_mask: '' },
      xcdhSubAt: 0,          // 上次拉开通状态的时间(提交前超过 60s 就刷新一次)
      xcdhSubDlg: { show: false, buying: false, planId: 0 },
      // 豆包改写成片级(豆包对话): 没豆包号时的引导弹窗 + 正在跑的任务号
      xcdhOptDlg: { show: false },
      xcdhOptTaskId: 0, xcdhOptBusy: false,
      // 豆包细化画面: 客户意思不动, 只把画面详细化(2026-12-07)
      xcdhPolishTaskId: 0, xcdhPolishBusy: false,
      // 2026-12-09: 优化/润色 是异步任务(要排队等豆包号), 给个全屏遮罩,
      // 不然用户点了没反馈, 以为没点上又点一次。
      xcdhOptOverlayHide: false,
      // 风格预设(官方 8 个风格 skill) + H3 提示词体检器(2026-12-07)
      xcdhStyle: '',
      xcdhLintDlg: { show: false, items: [], before: '', after: '' },
      // 2026-12-07: 共享账号提示(进视频专区弹一次, 可关闭)
      xcdhSharedDlg: { show: false },
      // 无限量视频专区: 提示词模板 + 一键优化
      xcdhTplDlg: { show: false, cur: null },
      xcdhFixDlg: { show: false, fixes: [], warns: [], before: '', after: '' },
      typeTasks: { chat: [], image: [], video: [], ai_image: [], ai_dh: [], ai_music: [], ai_h3: [], ai_h3s: [], ai_h3s25: [], ai_h3s26: [], ai_happywan: [], ai_pixverse: [], ai_xcdh: [], ai_xcdh_img: [], ai_agnes: [], ai_db_guest: [], novel: [], legal: [], copywriter: [], vrev: [] },
      typeLimits: { chat: 20, image: 20, video: 20, ai_image: 20, ai_dh: 20, ai_music: 20, ai_h3: 20, ai_h3s: 20, ai_h3s25: 20, ai_h3s26: 20, ai_happywan: 20, ai_pixverse: 20, ai_xcdh: 20, ai_xcdh_img: 20, ai_agnes: 20, ai_db_guest: 20, novel: 20, legal: 20, copywriter: 20, vrev: 20 },
      typeHasMore: { chat: false, image: false, video: false, ai_image: false, ai_dh: false, ai_music: false, ai_h3: false, ai_h3s: false, ai_h3s25: false, ai_h3s26: false, ai_happywan: false, ai_pixverse: false, ai_xcdh: false, ai_xcdh_img: false, ai_agnes: false, ai_db_guest: false, novel: false, legal: false, copywriter: false, vrev: false },
      typeAdding: false, taskTimer: null,
      engineDone: 0, engineTotal: 0,
      qrOpening: false,          // 扫码成功 → 账号浏览器启动 loading
      chatDlg: false, chatViewText: '', copying: false,
      prodDlg: false, prodRow: null,
      // 引擎选择弹窗(2026-11-23): 模板/爆品复刻/画布/分镜等「发起视频」入口统一先选引擎
      // ctx = { title, prompt, ratio, images:[{path,name}], go(豆包链路填充), close(关来源弹窗) }
      engSel: false, engSelCtx: null,
      // 编辑重试(2026-11-27): 任务列表点「编辑重试」→ 渲染到该引擎页上方表单 → 提交时记来源
      edRetry: { src: null, type: '', partial: false },
      engSelRes: '720p',           // 弹窗内豆包清晰度档位(默认继承视频页当前档位, 用户只设一次)
      engSelAccMode: 'rotate',     // 豆包账号模式(批量入口): rotate=LRU多号轮换 / single=单号排队
      engSelAccKey: '',            // 单号排队选定的账号 key
      // 任务失败详情弹窗(2026-11-12): 一句话总结 + 豆包回复 + 错误全文 + 链路时间线
      failDlg: false, failRow: null, failChain: [], failChainLoading: false, failCopying: false,
      qrDlg: false, qrImg: '', qrStage: 'loading', qrMsg: '', qrLoading: false,
      // 2026-12-23(第三十三批): 浏览器登录豆包账号(RB 式, 登录完 Chrome 收起到任务栏)
      blLoading: false, blMsg: '',
      qrWaitSec: 0,              // 等二维码已等秒数(qr_wait 进度, 2026-11-04)
      qrJobRunning: false,       // 扫码登录任务在引擎侧进行中(防重复点击排队, 2026-11-03)
      cookieDlg: false, cookieForm: { name: '', user_agent: '', json: '' },
      pausedAccounts: [],
      engineReady: true,
      tutDlg: false, tutStep: 0,
      tutSteps: [
        { ico: 'package', title: '安装即内置 Chromium 内核',
          desc: '安装包已<b>内置</b>约 145MB 的 Chromium 内核压缩包, 安装阶段直接<b>本地解压</b>到程序目录, <u>全程零联网、零下载</u>, 断网也能装完。' },
        { ico: 'zap', title: '内核按需自动启动',
          desc: '程序启动不占内存; 点「扫码登录」或提交任务时, 自动拉起内置内核(Chromium <code>1134</code> / Playwright 1.47.0), 无需手动配置。' },
        { ico: 'smartphone', title: '打开豆包 · 扫码登录账号',
          desc: '进入「豆包账号」页, 用抖音/手机号<b>扫码登录</b>; 登录成功自动校验并打开账号窗口, 支持多账号轮换。' },
        { ico: 'grid', title: '自动挂载扩展',
          desc: '内核启动时自动挂载「豆包扩展」。' },
        { ico: 'chat', title: '进入豆包聊天页',
          desc: '登录后自动进入豆包对话页, 输入框、参考图上传、视频生成入口与网页版一致。' },
        { ico: 'film', title: '任务队列就绪 · 开始生成',
          desc: '提交的任务进入本地队列自动排队执行, 生成完成自动下载<b>无水印</b>成片。遇到问题请联系你的代理商。' },
      ],
      // 全屏通用遮罩(2026-12-21 审查): 凡是要等云端/LLM 返回的操作都盖住整窗,
      //   防止客户以为没点上又点一次 → 重复扣算力/重复提交。
      genLock: { open: false, title: '', tip: '', kind: '' },
      // 吐司 + 确认框(自研)
      toasts: [],
      confirmDlg: false, confirmOpt: { title: '', message: '', okText: '', danger: false },
      _confirmResolve: null,
    });

    // 升级下载剩余时间(样本足够且速度稳定后才给, 避免开头乱跳)
    // 无限量视频专区 档位下拉项(中转下发: 档位/时长/分辨率都可能变)
    // 2026-12-07: 按要求只留两个 15 秒档位(横屏/竖屏), 其余时长不展示
    const xcdhPresetOptions = computed(() => xcdhPresetList().map(p => ({
      value: p.preset,
      label: (p.label || p.preset) + (p.w ? (' · ' + p.w + '×' + p.h) : ''),
    })));
    // 提示词长度上限(2026-12-21 审查): 必须与服务端截断口径**完全一致**。
    //   原来图片专区 UI 允许 2000, 服务端只收前 1500(Ai.php xcdh_img_submit) →
    //   客户写 1800 字界面显示 1800/2000, 尾巴 300 字被**静默丢掉**, 成片与预期不符还查不出原因。
    //   服务端口径: ai_dh/ai_music 1000 · ai_xcdh/ai_agnes/ai_db_guest 5000 · ai_xcdh_img 1500 · 其它 2000
    const typePromptMax = computed(() => {
      const p = state.page;
      if (p === 'ai_dh' || p === 'ai_music') return 1000;
      if (p === 'ai_xcdh' || p === 'ai_agnes' || p === 'ai_db_guest') return 5000;
      if (p === 'ai_xcdh_img') return 1500;
      return 2000;
    });
    // 档位说明(2026-12-21 审查): 客户看得懂「档位」是啥; 拉不到时知道为什么 + 怎么办
    const xcdhPresetTip = computed(() => {
      const list = xcdhPresetList();
      if (!list.length) {
        if (state.xcdhPresetsErr) {
          return '⚠ 档位列表没取到: ' + state.xcdhPresetsErr
            + ' 点「重新拉取档位」重试; 一直失败请联系代理检查上游账号/专区配置。';
        }
        if (!state.xcdhPresetsLoaded) {
          return '正在拉取档位列表…(上游要登录, 最长可能等 2~4 分钟, 别重复点提交)';
        }
        return '⚠ 上游当前没有可用档位(只保留 15 秒档)。请联系代理确认上游档位配置。';
      }
      const ps = xcdhPreset();
      const names = list.map(p => (p.label || p.preset) + (p.sec ? (' ' + p.sec + '秒') : '')).join(' / ');
      return '档位 = 上游出片档位, 决定成片时长与分辨率, 参考图上限也跟着档位走(当前 '
        + (ps ? (Number(ps.imgs) || 7) : 7) + ' 张)。当前可选: ' + names + '。';
    });

    // ── 全屏通用遮罩控制器(2026-12-21 审查) ──────────────────────────────
    // 为什么要它: EXE 里有一批"点一下要等云端返回"的按钮(AI 识别卖点 / AI 生成分镜 /
    //   视频反推 / 一键直出 …), 原来只有一个 4 秒 toast 甚至什么都不显示 →
    //   客户以为没点上, 再点一次 → **重复扣算力**。
    //   这里统一: 等云端期间盖住整窗, 写清"正在做什么 + 大概多久 + 会不会扣费"。
    // 用栈而不是布尔: 一键直出 = 识别卖点 + 生成分镜 两次计费串联, 内层遮罩关了
    //   外层还得留着, 否则中间那一小段"没遮罩"又会被客户再点一次。
    const _genLockStack = [];
    function genLockSync() {
      const top = _genLockStack[_genLockStack.length - 1];
      if (top) {
        state.genLock.open = true;
        state.genLock.title = top.title;
        state.genLock.tip = top.tip;
        state.genLock.kind = top.kind;
      } else {
        state.genLock.open = false;
        state.genLock.title = '';
        state.genLock.tip = '';
        state.genLock.kind = '';
      }
    }
    function genLockOpen(title, tip, kind) {
      _genLockStack.push({ title: title || '处理中…', tip: tip || '', kind: kind || '' });
      genLockSync();
    }
    function genLockSet(tip) {
      const top = _genLockStack[_genLockStack.length - 1];
      if (top) { top.tip = tip || ''; state.genLock.tip = top.tip; }
    }
    function genLockClose() { _genLockStack.pop(); genLockSync(); }
    // genLockBack: 关掉当前遮罩并回到上一层(留接口, 供"换个创意"这类内层操作回退)
    function genLockBack() { _genLockStack.pop(); genLockSync(); }
    const dlEta = computed(() => {
      const left = state.dlTotal - state.dlRecv;
      if (!(state.dlTotal > 0 && state.dlRecv > 1048576 && state.dlSpeed > 0 && left > 0)) return '';
      const sec = Math.ceil(left / state.dlSpeed);
      if (sec < 5) return '马上就好';
      if (sec < 60) return sec + ' 秒';
      if (sec < 3600) { const m = Math.round(sec / 60); return m + ' 分钟'; }
      return Math.floor(sec / 3600) + ' 小时 ' + Math.round((sec % 3600) / 60) + ' 分钟';
    });
    const memberActive = computed(() => {
      const m = state.me && state.me.user && state.me.user.membership;
      return !!(m && m.is_active);
    });
    // 2026-12-09(用户要求): 无限量专区三个菜单(视频专区 / 视频专区-排队多 / 图片专区)
    // 不需要卡密会员激活 —— 它们单独卖套餐(专区开通状态在页面顶部「立即开通」)。
    // 所以这三个页面不弹「会员未激活」的全屏锁定层, 其余页面照旧。
    const XCDH_FREE_PAGES = ['ai_xcdh', 'ai_agnes', 'ai_xcdh_img'];
    const memberLockOn = computed(() => !memberActive.value && !XCDH_FREE_PAGES.includes(state.page));
    // 永久会员(服务端按 expires_at=2099 判定 is_permanent): 顶栏/首页显示「永久」而非 2.6 万天
    const memberPerm = computed(() => {
      const m = state.me && state.me.user && state.me.user.membership;
      return !!(m && m.is_permanent);
    });
    const greeting = computed(() => {
      const h = new Date().getHours();
      if (h < 5) return '夜深了';
      if (h < 11) return '早上好';
      if (h < 14) return '中午好';
      if (h < 18) return '下午好';
      return '晚上好';
    });
    // 免费功能(2026-11-18 个人中心): 名称跟随 nav_labels 代理改名, 说明固定文案
    const freeFeatures = computed(() => FREE_FEATURES.map(f => ({
      ...f, name: state.pageNames[f.key] || f.key,
    })));
    const prodNowmFiles = computed(() => {
      const j = resultOf(state.prodRow);
      return j.watermarked ? [] : (j.files || []);
    });
    const prodWmFiles = computed(() => {
      const j = resultOf(state.prodRow);
      return j.watermarked ? (j.files || []) : (j.files_wm || []);
    });
    const prodText = computed(() => {
      const j = resultOf(state.prodRow);
      return String(j.lastText || j.text || '').slice(0, 3000);
    });
    // 本机文件 → file:// URL(2026-12-20 视频专区-H3「成片播不出来」根因修复)
    // 客户端界面是 pywebview 加载的 file://…/ui/index.html; 直接把 Windows 绝对路径
    // 当 <video>/<img> 的 src, Chromium 按 WHATWG URL 解析会当成 "c:xxx" 未知协议 →
    // 媒体加载静默失败(界面上就是一个黑方块, 文件其实早就下到本机了)。
    // 这里统一转成 file:///C:/… 形式, Windows/macOS 通吃。
    function localFileUrl(p) {
      let s = String(p == null ? '' : p).trim();
      if (!s) return '';
      if (/^(https?:|file:|blob:|data:)/i.test(s)) return s;
      s = s.replace(/\\/g, '/');
      if (/^[a-zA-Z]:\//.test(s)) return 'file:///' + s;   // C:/... → file:///C:/...
      if (s.charAt(0) !== '/') s = '/' + s;                 // 相对路径 → 绝对
      return 'file://' + s;
    }
    const accountOptions = computed(() =>
      state.accounts.map(a => {
        const label = a.name || a.key.slice(0, 10);
        // 健康标注只对**豆包视频**有意义(对话/图片不吃视频配额, 也不受健康闸影响),
        // 别在对话页显示「冷却中」吓人 —— 2026-12-03
        if (state.page !== 'video') return { value: a.key, label };
        const st = accStatus(a.key);
        return { value: a.key, label: st === '正常' ? label : label + ' · ' + st };
      }));
    // 引擎弹窗豆包账号模式(2026-11-26): 下拉带健康标注, 轮换可用号数与单号预警
    const engAccOptions = computed(() =>
      (state.accounts || []).map(a => {
        const st = accStatus(a.key);
        return { value: a.key, label: (a.name || a.key.slice(0, 10)) + (st === '正常' ? '' : ' · ' + st) };
      }));
    // 该号现在能不能接**豆包视频**任务(与队列的健康准入同口径):
    // 暂停 / 冷却中 / 今日视频额度用完 / 今日任务数达上限 → 不能接。
    // 「连续失败N」「今日 x/y」还在额度内 → 能接, 不算不健康。
    function accUsable(key) {
      if (state.pausedAccounts.includes(key)) return false;
      const h = accHealth(key);
      if (!h) return true;
      if (h.quota_exhausted) return false;
      if (h.cooling) return false;
      if (h.daily_limit && h.daily_used >= h.daily_limit) return false;
      return true;
    }
    const engHealthyAccCount = computed(() => (state.accounts || []).filter(a =>
      accUsable(a.key)).length);
    const engSelAccWarn = computed(() => engAccWarnText(state.engSelAccKey));
    const imageRatioOptions = computed(() =>
      ['1:1', '16:9', '9:16', '4:3', '3:4', '21:9'].map(r => ({ value: r, label: '画面比例 ' + r })));
    const videoRatioOptions = computed(() => {
      const names = { '16:9': '16:9 横屏', '9:16': '9:16 竖屏', '1:1': '1:1 方图', '4:3': '4:3', '3:4': '3:4', '21:9': '21:9 宽屏' };
      return ['16:9', '9:16', '1:1', '4:3', '3:4', '21:9'].map(r => ({ value: r, label: names[r] }));
    });
    // 2026-11-02(AI绘图): 上游 tt-image-2.5 支持的比例全集(auto=按提示词智能匹配)
    const aiRatioOptions = computed(() => {
      const names = { auto: '智能比例(按描述自动)' };
      return ['auto', '1:1', '16:9', '9:16', '4:3', '3:4', '2:3', '3:2', '5:4', '4:5',
              '2:1', '1:2', '21:9', '9:21'].map(r => ({ value: r, label: names[r] || r }));
    });
    // 2026-11-13(AI绘图批量出图): 批量文本框有效行数(实时显示 N/10)
    const aiBatchCount = computed(() => aiBatchLines().length);
    // ── 小说/法务智能体(2026-11-16): 模板库 + 当前模板描述(页头下方说明行) ──
    const novelTpls = NOVEL_TPLS;
    const novelGenres = NOVEL_GENRES;
    const legalTpls = LEGAL_TPLS;
    const legalDocTypes = LEGAL_DOC_TYPES;
    const novelTplDesc = computed(() =>
      (NOVEL_TPLS.find(t => t.value === state.typeForms.novel.tpl) || NOVEL_TPLS[0]).desc);
    const legalTplDesc = computed(() =>
      (LEGAL_TPLS.find(t => t.value === state.typeForms.legal.tpl) || LEGAL_TPLS[0]).desc);
    // ── 文案智能体(2026-11-17): 模板库 + 当前模板描述 ──
    const copyTpls = COPY_TPLS;
    const copyStyles = COPY_STYLES;
    const copyTplDesc = computed(() =>
      (COPY_TPLS.find(t => t.value === state.typeForms.copywriter.tpl) || COPY_TPLS[0]).desc);
    // 2026-11-04(问题3): 全流程进行中 → 阻塞式 loading 框(阶段标题 + 耗时秒数实时跳动)
    // P50(2026-12-25): 后台复刻任务 —— 复刻已转后台队列, 遮罩只展示进度
    const rkxJobActive = computed(() =>
      state.rkx.jobs.some(j => j && (j.status === 'queued' || j.status === 'running')));
    const rkxJobRunningCount = computed(() =>
      state.rkx.jobs.filter(j => j && j.status === 'running').length);
    const rkxJobCurrent = computed(() => {
      const rk = state.rkx;
      return rk.jobs.find(j => j && j.id === rk.jobId) || rk.jobs[0] || null;
    });
    const rkxJobStageText = computed(() => {
      const j = rkxJobCurrent.value;
      return (j && j.stage) || rkxStageText.value;
    });
    const rkxJobStageMsg = computed(() => {
      const j = rkxJobCurrent.value;
      return (j && j.detail) || '';
    });
    const rkxJobProgress = computed(() => {
      const j = rkxJobCurrent.value;
      return Math.max(0, Math.min(100, Number((j && j.progress) || 0)));
    });
    const rkxJobElapsedText = computed(() => {
      const j = rkxJobCurrent.value;
      if (!j) return '0 秒';
      const st = Number(j.started_at || 0);
      const fin = Number(j.finished_at || 0);
      const end = fin || Math.floor(Date.now() / 1000);
      const s = st ? Math.max(0, end - st) : 0;
      return s >= 60 ? (Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒') : (s + ' 秒');
    });
    const rkxLoading = computed(() => {
      const rk = state.rkx;
      if (rk.jobOverlayHide) return false;      // P50: 已点「转后台运行」→ 收遮罩, 任务照跑
      // P50: 遮罩只盯"用户刚发起的那条任务"; 后台跑着的历史任务不再弹遮罩
      // (用户进页面看到列表就行, 别再把整窗盖住)
      if (rk.jobId) {
        return rk.jobs.some(j => j && j.id === rk.jobId
          && (j.status === 'queued' || j.status === 'running'));
      }
      return rk.stage === 'uploading' || rk.stage === 'analyzing' || rk.stage === 'redrawing'
        || rk.capturing;
    });
    const rkxStageText = computed(() => {
      const rk = state.rkx;
      if (rk.stage === 'uploading') return '上传爆品视频';
      if (rk.stage === 'analyzing') return 'AI 拆解镜头';
      if (rk.stage === 'frames' || rk.capturing) return '截取关键帧';
      if (rk.stage === 'redrawing') return 'AI 重绘参考图';
      return '处理中';
    });
    // 截帧进度(0-100): loading 框里的进度条
    const rkxFramePct = computed(() => {
      const rk = state.rkx;
      if (!rk.frames.length) return 0;
      return Math.round(rk.frames.filter(f => f.status === 'ok').length * 100 / rk.frames.length);
    });
    const rkxElapsedText = computed(() => {
      const s = state.rkx.elapsed || 0;
      return s >= 60 ? Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒' : s + ' 秒';
    });
    // 本地历史分页(前端切页) + 失败记录只展示不参与「使用」
    const rkxHistRows = computed(() => {
      const rk = state.rkx;
      const start = (rk.histPage - 1) * rk.histSize;
      return rk.history.slice(start, start + rk.histSize);
    });
    const rkxHistPages = computed(() =>
      Math.max(1, Math.ceil(state.rkx.history.length / (state.rkx.histSize || 10))));
    // ── 批量复刻 computed ──
    // 可用=视频条目(图文笔记 kind=image 无视频流, 不计可用也不计失败)
    const rkxBatchOkCount = computed(() =>
      state.rkx.batchResults.filter(r => r && r.ok && r.kind !== 'image').length);
    const rkxBatchFailCount = computed(() => state.rkx.batchResults.filter(r => r && !r.ok).length);
    const rkxBatchRunning = computed(() => state.rkx.batchJobs.some(j => j && j.status === 'running'));
    // 口令输入框里至少有一条非空内容才允许解析
    const rkxBatchHasInput = computed(() =>
      state.rkx.batchTokens.some(t => String(t || '').trim()));

    // ── 吐司 + 确认框 ──
    function toast(msg, type) {
      const id = ++_toastSeq;
      state.toasts.push({ id, msg: String(msg || ''), type: type || 'info', out: false });
      setTimeout(() => {
        const t = state.toasts.find(x => x.id === id);
        if (t) t.out = true;
        setTimeout(() => { const i = state.toasts.findIndex(x => x.id === id); if (i >= 0) state.toasts.splice(i, 1); }, 260);
      }, 3200);
    }
    window.__novaToast = toast;   // 子组件(x-select 上限提示)复用
    function toastIcon(t) { return { success: '✓', error: '✕', warn: '!', info: '◈' }[t] || '◈'; }
    function toastIcoName(t) { return { success: 'check', error: 'x', warn: 'alert', info: 'info' }[t] || 'info'; }
    function askConfirm(opt) {
      state.confirmOpt = Object.assign({ title: '确认操作', message: '', okText: '确定', danger: false }, opt || {});
      state.confirmDlg = true;
      return new Promise(resolve => { state._confirmResolve = resolve; });
    }
    function confirmResolve(v) {
      state.confirmDlg = false;
      if (state._confirmResolve) { const r = state._confirmResolve; state._confirmResolve = null; r(v); }
    }

    // ── 桥调用 ──
    function bridge() { return window.pywebview && window.pywebview.api; }
    // 2026-12-22(第十四批): 写接口在途防重入兜底 ──
    //   各处都补锁容易漏(63 个动作函数里有一半靠按钮禁用, 双击/并发仍能穿透),
    //   这里在桥调用层统一拦一次: 下面这些接口"同一个在途时再调一次"一定是重复操作
    //   (会重复建记录 / 重复扣算力), 直接拦掉并给明确提示。
    //   ★ 读接口一律不在表里 → 正常并发(轮询/多页同时拉)完全不受影响。
    const ACT_API_GUARD = {
      // 分镜作品: 建 / 删
      sb_create_project: 1, sb_delete_project: 1, sb_delete_shot: 1, sb_delete_asset: 1,
      sb_delete_variant: 1, sb_add_shot: 1, sb_add_asset: 1, sb_add_variant: 1,
      sb_series_create: 1, sb_series_delete: 1, sb_series_spec_set: 1,
      sb_prompt_profile_create: 1, sb_prompt_profile_delete: 1,
      // 花钱的: AI 分镜 / 补基准图 / 编排
      sb_ai_generate: 1, sb_gen_asset_image: 1, sb_gen_asset_images: 1, sb_gen_variant_image: 1,
      sb_orch_start: 1,
      // 素材库出基准图(2026-12-22 第二十一批): 按张扣算力, 必须防重复入队
      al_gen_asset_image: 1, al_gen_asset_images: 1,
      // 小说 / 漫剧: 建 / 删 / 生成
      nv_create: 1, nv_delete: 1, nv_add_chapter: 1, nv_delete_chapter: 1,
      nv_to_storyboard: 1, nv_start_chapter: 1, nv_start_all_chapters: 1, nv_start_blueprint: 1,
      // 剧本(飞书侧): 建 / 删 / 生成
      script_create_manual: 1, script_create_auto: 1, script_delete: 1,
      script_episode_add: 1, script_generate_all: 1, script_generate_episode: 1,
      // 资产库: 导入
      al_import_local: 1,
      // 套餐 / 积分 / 批量复刻
      xcdh_subscribe: 1, rb_claim_gift: 1, rb_claim_all_gifts: 1,
      remake_batch_start: 1, remake_redraw_frames: 1,
      remake_job_start: 1,  // P50-RKJOB 后台复刻任务发起防重
    };
    const ACT_API_INFLIGHT = new Set();
    async function callApi(name, ...args) {
      const guarded = !!ACT_API_GUARD[name];
      if (guarded) {
        if (ACT_API_INFLIGHT.has(name)) {
          return { ok: false, msg: '上一个操作还在进行中, 请等它完成再点' };
        }
        ACT_API_INFLIGHT.add(name);
      }
      try {
        for (let tries = 0; ; tries++) {
          const api = bridge();
          if (api) {
            try { return await api[name](...args); }
            catch (e) { return { ok: false, msg: '客户端调用异常: ' + (e && e.message ? e.message : e) }; }
          }
          if (tries >= 20) return { ok: false, msg: '客户端桥未就绪, 请重启程序' };
          await new Promise(r => setTimeout(r, 150));
        }
      } finally {
        if (guarded) ACT_API_INFLIGHT.delete(name);
      }
    }

    function applyMe(me) {
      state.me = me;
      if (me && me.user && me.user.membership) {
        state.kicked = '';
        if (state.view !== 'work' && state.view !== 'login') state.view = 'work';
      }
    }

    // ── 认证 ──
    async function doLogin() {
      if (!state.loginForm.username || !state.loginForm.password) { state.loginErr = '请输入账号和密码'; return; }
      // 代理码兜底(2026-12-21 多租户隔离): 服务端按「客户端归属代理」核对账号归属,
      // 装错代理的包会直接被拒(「该账号不属于当前代理」)。品牌丢失时让用户手填。
      const ac = (state.loginForm.agent_code || '').trim().toUpperCase();
      if (!state.brand.agent_code && !ac) {
        state.loginErr = '请填写代理码(向代理商索取), 或重新下载专属安装包';
        return;
      }
      state.loginErr = '';
      state.busy = true;
      try {
        const r = await callApi('login', state.loginForm.username, state.loginForm.password, ac);
        if (!r.ok) { state.loginErr = r.msg || '登录失败'; return; }
        toast('登录成功', 'success');
        state.loginForm.password = '';
        await refreshMe(true);
      } finally { state.busy = false; }
    }
    async function doRegister() {
      const f = state.regForm;
      if (!f.username || !f.password) { state.loginErr = '请填写完整'; return; }
      if (f.password !== f.password2) { state.loginErr = '两次密码不一致'; return; }
      // 代理码兜底(2026-11-09): 安装包丢品牌时必须手动填写代理商提供的代理码
      const ac = (f.agent_code || '').trim().toUpperCase();
      if (!state.brand.agent_code && !ac) {
        state.loginErr = '请填写代理码(向代理商索取), 或重新下载专属安装包';
        return;
      }
      state.loginErr = '';
      state.busy = true;
      try {
        const r = await callApi('register', f.username, f.password, ac);
        if (!r.ok) { state.loginErr = r.msg || '注册失败'; return; }
        toast('注册成功, 已自动登录', 'success');
        f.password = f.password2 = '';
        // 注册成功即以服务端权威值更新本地品牌展示(专属版标识/代理码角标立刻生效)
        const srvAc = (r.data && r.data.user && r.data.user.agent_code) || ac;
        if (srvAc) state.brand.agent_code = srvAc;
        await refreshMe(true);
      } finally { state.busy = false; }
    }
    async function doLogout() {
      await callApi('logout');
      state.me = null;
      state.view = 'login';
    }
    async function doRedeem() {
      if (!state.cardCode.trim()) return toast('请输入卡密', 'warn');
      state.busy = true;
      try {
        const r = await callApi('redeem', state.cardCode.trim().toUpperCase());
        if (!r.ok) return toast(r.msg || '激活失败', 'error');
        toast(r.msg || '激活成功', 'success');
        state.cardCode = '';
        state.redeemDlg = false;
        await refreshMe(false);
      } finally { state.busy = false; }
    }
    async function doChangePwd() {
      const f = state.pwdForm;
      if (!f.old || !f.n1) return toast('请填写完整', 'warn');
      if (f.n1 !== f.n2) return toast('两次新密码不一致', 'error');
      state.busy = true;
      try {
        const r = await callApi('change_password', f.old, f.n1);
        if (!r.ok) return toast(r.msg || '修改失败', 'error');
        toast(r.msg || '密码已修改', 'success');
        state.pwdDlg = false;
        state.pwdForm = { old: '', n1: '', n2: '' };
      } finally { state.busy = false; }
    }
    async function refreshMe(goWork) {
      const r = await callApi('me');
      if (r.ok) {
        applyMe(r.data);
        if (goWork) { state.view = 'work'; loadWork(); }
        loadPowerSummary(true);   // 登录/激活后强制拉最新生效单价(可能换了代理/账号)
      } else if (r.kicked) {
        // 401 有两种: ①被别的设备挤掉(服务器文案含"其它设备") ②令牌本来就失效
        //   (装了新版/换了账号/服务端清了 token)。②不该弹"同一账号仅允许登录一台电脑",
        //   那是误导; 直接清掉本地会话回登录页, 用户重新登录即可。
        const msg = r.msg || '';
        if (msg.indexOf('其它设备') >= 0) {
          state.kicked = msg;
        } else {
          state.kicked = '';
          state.me = null;
          state.view = 'login';
          try { callApi('logout').catch(() => {}); } catch (e) { /* ignore */ }
          toast(msg || '登录已失效, 请重新登录', 'error');
        }
      }
    }
    function backToLogin() { state.kicked = ''; state.me = null; state.view = 'login'; }
    function openRedeem() { state.cardCode = ''; state.redeemDlg = true; }

    // ── 教程 / 监控 / 日志 ──
    function openTutorial() { state.tutStep = 0; state.tutDlg = true; }
    function tutPrev() { if (state.tutStep > 0) state.tutStep--; }
    function tutNext() { if (state.tutStep < state.tutSteps.length - 1) state.tutStep++; }
    function openMonitor() {
      callApi('open_monitor').then(r => { if (!r.ok) toast(r.msg || '打开监控窗口失败', 'error'); });
    }
    // 2026-12-23(第三十三批): 下载目录 —— 客户点「卡密」旁边的「下载目录」弹文件夹选择,
    //   选完存到本地配置, 下次开 EXE 不用再改一次。
    async function pickDownloadDir() {
      const r = await callApi('app_download_dir_pick');
      if (!r.ok) {
        const m = String(r.msg || '');
        if (m.indexOf('未选择') >= 0) toast('没有选择目录, 下载路径保持不变', 'warn');
        else toast(m || '选择失败', 'error');
        return;
      }
      state.dlDir = (r.data && r.data.path) || '';
      toast(r.msg || '下载目录已改', 'success');
    }
    async function loadDownloadDir() {
      try {
        const r = await callApi('app_download_dir');
        if (r.ok) state.dlDir = (r.data && r.data.path) || '';
      } catch (e) { /* 读不到不影响主流程 */ }
    }
    function openLogFolder() {
      callApi('open_log_folder').then(r => {
        r.ok ? toast(r.msg || '日志文件夹已打开', 'success') : toast(r.msg || '打开失败', 'error');
      });
    }
    async function doUpdate() {
      const b = state.update && state.update.build;
      if (!b || !b.download_url) return toast('升级信息缺失, 请稍后重试', 'error');
      state.updating = true;
      state.upPhase = 'download';
      state.dlPct = 0;
      state.dlRecv = 0; state.dlTotal = 0; state.dlSpeed = 0;
      dlMark.t = 0; dlMark.r = 0;
      state.upErr = '';
      state.upMsg = '正在准备下载升级包…';
      try {
        const r = await callApi('download_update', b.download_url, b.sha256 || '', String(b.version || ''));
        if (r.ok && r.data && r.data.launched) {
          // 2026-11-20: 校验通过已拉起静默安装器(python 侧 2 秒存活检测会把
          // 杀软拦截/安装包损坏秒退转成 error phase 推回), 弹窗锁定在安装阶段;
          // 客户端 4s 后自退 → 安装器接管 → 装完自动重启新版并弹结果庆祝
          state.upPhase = 'install';
          state.dlPct = 100;
        } else if (r.ok) {
          // 安装包下好了但自动安装没拉起来(UAC 被拒/启动失败): 解锁弹窗可重试
          state.updating = false;
          state.upPhase = 'error';
          state.upErr = (r.data && r.data.msg) || '升级包已下载, 但自动安装未启动';
          toast(state.upErr, 'error');
        } else {
          // 下载/校验失败(断点已保留, 服务端支持续传): 留在弹窗内明示原因,
          // 可直接再点「立即升级」续传, 或点「手动安装」兜底
          state.updating = false;
          state.upPhase = 'error';
          state.upErr = r.msg || '下载失败, 请稍后重试';
          toast(state.upErr, 'error');
        }
      } catch (e) {
        state.updating = false;
        state.upPhase = 'error';
        state.upErr = '升级失败, 请稍后重试';
        toast('升级失败, 请稍后重试', 'error');
      }
    }
    // 兜底5: 手动安装 —— 自动链路(下载/静默装/UAC)挂死时, 直接拉起本地
    // 升级包(完整向导)或打开升级目录, 保证用户永远有办法升到最新版
    function updateOpenInstaller() {
      callApi('update_open_installer').then(r => {
        if (r.ok) { toast(r.msg || '安装包已启动', 'success'); state.updateDlg = false; }
        else toast(r.msg || '未找到可安装的升级包', 'error');
      });
    }
    // 兜底6: 打开升级目录(2026-11-20) —— 安装包丢失/损坏时让用户自己看目录,
    // 重新去官网/代理处下载, 不再是"点了没反应"的黑盒
    function updateOpenFolder() {
      callApi('update_open_folder').then(r => {
        if (r.ok) toast(r.msg || '升级目录已打开', 'success');
        else toast(r.msg || '打开升级目录失败', 'error');
      });
    }
    // 兜底7: 导出诊断包(2026-11-20) —— 升级失败/任何异常一键打包 logs + crash.log,
    // 用户把 zip 直接发回来即可远程排查, 不用手翻 %LOCALAPPDATA% 目录
    function exportDiagnose() {
      callApi('export_diagnose').then(r => {
        r.ok ? toast(r.msg || '诊断包已导出', 'success') : toast(r.msg || '导出失败', 'error');
      });
    }
    // 升级结果回执弹窗里点「立即重试」: 关回执 → 重开升级弹窗走可视化流程
    function retryUpdate() {
      state.upResultDlg = false;
      if (state.update && state.update.build) {
        state.upPhase = 'idle';
        state.upErr = '';
        state.updating = false;
        state.updateDlg = true;
      }
    }

    // ── 工作台数据 ──
    // 轮询兜底可能重叠(慢响应 > 3s 拍距): 用递增序号做"最新响应胜出", 旧响应丢弃不回写
    let _accSeq = 0;
    async function loadAccounts() {
      const seq = ++_accSeq;
      const r = await callApi('doubao_accounts');
      if (seq !== _accSeq) return;
      if (r.ok) state.accounts = (r.data && r.data.accounts) || [];
    }
    // 侧栏菜单名: 在 "/" 后插零宽空格 —— 长分组名(如「无限量视频/图片专区」)
    // 折行时断在斜杠后面, 不会把「图片」两个字拆开
    function navLabel(s) {
      const t = String(s || '');
      // 只有「长到必然折行」的名字才在斜杠后补空格 —— 让浏览器断在斜杠后面,
      // 而不是把「图片」两个字拆开(短名字保持原样, 不多占地方)
      return t.length > 8 ? t.replace(/\//g, ' / ') : t;
    }
    // 2026-12-23(第三十五批): 菜单角标 = 这个菜单自己的「排队中 + 生成中」任务数。
    //   原来用的是全局 counts.pending → 十几个菜单同时亮同一个数字, 看不出
    //   是哪个菜单在排。哪个菜单有任务就只亮哪个。
    function navBadge(key) {
      return Number((state.taskPending || {})[key] || 0);
    }
    // 轻量刷新: 只查本地库分组统计, 3 秒轮询也不费劲(不取任务列表)
    let _badgeSeq = 0;
    async function loadNavBadges() {
      const seq = ++_badgeSeq;
      const r = await callApi('nav_badges');
      if (seq !== _badgeSeq) return;
      if (r && r.ok) state.taskPending = (r.data && r.data.type_pending) || {};
    }
    function isTypePage(p) { return !!state.typePages[p]; }
    let _statsSeq = 0;
    async function loadWorkStats() {
      const seq = ++_statsSeq;
      const r = await callApi('task_list', 1, 0, '', '');
      if (seq !== _statsSeq) return;
      if (r.ok) {
        state.taskCounts = (r.data && r.data.counts) || {};
        state.taskPending = (r.data && r.data.type_pending) || {};
      }
    }
    // ── 个人中心 · 算力 ──
    // 60s 内复用同一份生效单价 + 并发请求合并: H3/Seedance 页来回切换不再重复打接口;
    // 登录/激活/个人中心「刷新」传 force=true 强制拉最新(代理改价后手动刷新即生效)。
    const POWER_SUMMARY_TTL = 60000;
    let powerSummaryReq = null;
    async function loadPowerSummary(force) {
      if (!force && state.power.loadedAt && Date.now() - state.power.loadedAt < POWER_SUMMARY_TTL) return;
      if (powerSummaryReq) return powerSummaryReq;
      state.power.loading = true;
      powerSummaryReq = (async () => {
        try {
          const r = await callApi('power_summary');
          if (r.ok) state.power = { ...(r.data || {}), loading: false, loadedAt: Date.now() };
          else state.power.loading = false;
        } finally { powerSummaryReq = null; }
      })();
      return powerSummaryReq;
    }
    // 单价文案(2026-12-23 第四十三批): 服务端价没到位时**不写金额**。
    //   之前这类文案回退到内置兜底价 —— 而那套兜底价正好就是"总后台基准价",
    //   代理自定义价可能跟它差好几倍 → 客户看到的一直是基准价,
    //   就以为"代理改了价, 客户端没变化"。宁可写"见个人中心", 也不写一个可能错的数。
    function powerPriceText(key) {
      const t = (state.power.types || []).find(x => x.key === key);
      const v = t ? parseFloat(t.price) : NaN;
      if (!isFinite(v)) return '单价见个人中心';
      return v + ' ' + (powerUnit(key) || '算力/次');
    }
    // "本次预计消耗"文案(同 powerPriceText 的理由: 价没到就不写金额)
    function powerEstText(key, qty) {
      if (!powerPriceKnown(key)) return '以个人中心单价为准';
      return powerCost(key, qty) + ' 算力';
    }
    // 基准价对比(2026-12-23 第四十三批): 代理自定义价 ≠ 总后台基准价时,
    //   在单价表里标出来, 客户一眼看出"我的价比平台价便宜/贵多少"。
    function powerBaseNote(t) {
      if (!t) return '';
      const b = parseFloat(t.base_price), p = parseFloat(t.price);
      if (!isFinite(b) || !isFinite(p) || b === p) return '';
      return '总后台基准 ' + b;
    }
    // 个人中心停留时自动刷新生效单价(2026-12-23 第四十三批):
    //   代理在 /agent 改完价, 客户端一直开着不动时, 之前永远看不到变化
    //   (只在进页面时拉一次, 还被 60 秒 TTL 挡着)。现在停在个人中心就每 45 秒拉一次, 换页自动停。
    let powerTimer = null;
    function powerAutoRefresh(on) {
      if (powerTimer) { clearInterval(powerTimer); powerTimer = null; }
      if (!on) return;
      powerTimer = setInterval(() => { loadPowerSummary(true); }, 45000);
    }
    // 动态算力单价(2026-11-30): 一律读服务端生效价(后台调价/代理自定义即时跟随), 未加载时回退内置默认值,
    // 杜绝客户端写死单价与后台配置不一致(如云端Seedance 2.0 fast 后台 2.40 而文案仍写 1.6)。
    // 兜底价(2026-12-22 第十七批): 补齐原来缺的 7 项, 并把 ai_h3s 的过期值 1.6 改成现网真实价 2.40。
    //   这只是"价还没拉到时"的过渡值 —— 拉到 power_summary 后一律以服务端生效价为准。
    const POWER_PRICE_FALLBACK = {
      doubao_captcha: 0.02, ai_image_t2i: 0.04, ai_image_i2i: 0.04, ai_dh: 0.80,
      ai_music: 1.00, remake: 0.50, canvas: 0.10, sb_ai: 0.10, dsd: 0.10,
      ai_h3: 0.80, ai_h3s: 2.40, ai_h3s25: 0.16, ai_h3s26: 0.20,
      ai_happywan: 0.24, ai_pixverse: 0.20,
    };
    function powerPrice(key) {
      const t = (state.power.types || []).find(x => x.key === key);
      const v = t ? parseFloat(t.price) : NaN;
      if (isFinite(v)) return v;
      return POWER_PRICE_FALLBACK[key] !== undefined ? POWER_PRICE_FALLBACK[key] : 0;
    }
    // ── 算力消耗标识(2026-12-22 第十七批)────────────────────────────
    //   目标: 凡是要扣算力的提交按钮, 旁边直接写明"本次一共扣多少算力"。
    //   按秒计费的按当前秒数实时乘出来 —— 客户改秒数, 角标立刻跟着变(纯本地算, 不发任何请求)。
    //   单价/单位全部读服务端 power_summary(后台调价即时跟随), 拉不到先用本地兜底价。
    const POWER_UNIT_FALLBACK = {
      ai_dh: '算力/秒', ai_h3s25: '算力/秒', ai_h3s26: '算力/秒',
      ai_happywan: '算力/秒', ai_pixverse: '算力/秒',
    };
    function powerUnit(key) {
      const t = (state.power.types || []).find(x => x.key === key);
      const u = t ? (t.unit || '') : '';
      if (u) return u;
      return POWER_UNIT_FALLBACK[key] || '算力/次';
    }
    // 本次一共扣多少算力 = 单价 × 数量(按次默认 1 次)
    function powerCost(key, qty) {
      const p = Number(powerPrice(key)) || 0;
      if (!p) return 0;
      const n = (qty === undefined || qty === null || qty === '') ? 1 : (Number(qty) || 0);
      return Math.round(p * n * 100) / 100;
    }
    // 角标文案。⚠ 涉及钱, 两条硬规矩:
    //   ①服务端价还没到(刚进程序/接口失败) → 只写"扣算力", 绝不写兜底金额 ——
    //     代理自定义价可能高于总后台基准价, 兜底价(基准价)会比实扣低, 写出来就是在骗客户。
    //   ②服务端价到了但确实是 0 → 写"免费", 绝不写"扣 0 算力"。
    function powerFee(key, qty, note) {
      const t = (state.power.types || []).find(x => x.key === key);
      if (!t) return '扣算力';
      const p = Number(t.price) || 0;
      if (!p) return '免费';
      let s = '本次扣 ' + powerCost(key, qty) + ' 算力';
      if (note) s += ' · ' + note;
      return s;
    }
    // 服务端价是否已下达到这个类型(用于"价没到就不写金额"的两处判断)
    function powerPriceKnown(key) {
      const t = (state.power.types || []).find(x => x.key === key);
      return !!(t && isFinite(parseFloat(t.price)));
    }
    // ── 各入口"本次消耗"换算(按页给, 页内按用户当前参数实时算)────────
    // 通用生成页(云端/豆包 10 个页共用一个提交按钮)
    function typePageFee(p) {
      const f = state.typeForms[p] || {};
      if (p === 'ai_h3') return powerFee('ai_h3', 1, '1 次');
      if (p === 'ai_h3s') return powerFee('ai_h3s', 1, '1 次');
      if (p === 'ai_h3s25' || p === 'ai_h3s26' || p === 'ai_happywan' || p === 'ai_pixverse') {
        const sec = ljDur(p.replace('ai_', ''));
        return powerFee(p, sec, sec + '秒');
      }
      if (p === 'ai_image') {
        const k = (f.mode === 'i2i') ? 'ai_image_i2i' : 'ai_image_t2i';
        if (f.batchTab === 'batch') {
          const n = aiBatchCount.value || 0;
          return n ? powerFee(k, n, n + ' 张') : powerFee(k, 1, '1 张');
        }
        return powerFee(k, 1, '1 张');
      }
      if (p === 'ai_music') return powerFee('ai_music', 1, '1 次 · 出 2 首');
      if (p === 'ai_dh') {
        // 数字人已下架, 服务端 power_summary 也不下发这个类型 → 不写死金额,
        // 只写清按音频时长结算(真上架那天再按服务端价显示)
        return '扣算力 · 按音频时长结算';
      }
      return '';
    }
    // 剧本分镜: AI 分镜(按次) / 概念图·首帧(按张)
    function sbAiFee() { return powerFee('sb_ai', 1, '1 次'); }
    // 一键补齐基准图: 还要补几张(和 sbGenAssetImages 的真实过滤条件保持一致:
      //   没图 + 不在途 + 有提示词 —— 没有提示词的那张根本生成不出来, 不能算进金额)
    function sbAssetImgTodo() {
      const sb = state.sb;
      return (sb.assets || []).filter(a => !String(a.image_path || '').trim()
        && !Number(a.img_task_id || 0)
        && String(a.visual_prompt || a.description || '').trim()).length;
    }
    // 资产库状态总览(第二十批): 三类各几个 / 有图 / 缺图 / 还能补几张。
    // 「待补齐」口径与 sbAssetImgTodo 一致(没图 + 不在途 + 有提示词),
    // 两处数字必须一致, 否则角标金额和总览对不上。
    function sbAssetStat() {
      const sb = state.sb;
      const r = { role: 0, scene: 0, prop: 0, with_img: 0, without_img: 0, todo: 0, inflight: 0, inherited: 0 };
      for (const a of (sb.assets || [])) {
        if (a.kind === 'role' || a.kind === 'scene' || a.kind === 'prop') r[a.kind]++;
        const hasImg = !!String(a.image_path || '').trim();
        if (hasImg) r.with_img++;
        else r.without_img++;
        if (Number(a.inherit_src || 0)) r.inherited++;   // 沿用同剧集其它集那份
        if (hasImg) continue;                      // 已有基准图的不算「待补齐」
        if (Number(a.img_task_id || 0)) r.inflight++;
        else if (String(a.visual_prompt || a.description || '').trim()) r.todo++;
      }
      return r;
    }
    // 第二十一批: 只归纳角色/场景/道具, 不动分镜表(按次扣算力)。
    // 爆品复刻 / 带货短剧转过来的作品有分镜没资产, 用这个补齐;
    // 改完剧本后也可以只刷资产描述, 分镜保持不动。
    async function sbAssetsOnly() {
      const sb = state.sb;
      if (sb.aiBusy) return;
      if (!sb.id) return toast('先打开一个作品', 'warn');
      const yes = await askConfirm({
        title: '只归纳资产', okText: '开始归纳',
        message: 'AI 按现有分镜 / 剧本文案归纳角色、场景、道具三类资产(不动分镜表)。\n'
                 + '本次' + shortFee('sb_ai') + '。\n\n'
                 + '同一部剧里已有的资产会自动沿用 —— 全剧同一个人、同一场景、同一件道具。'
      });
      if (!yes) return;
      sb.aiBusy = true;
      try {
        const r = await callApi('sb_ai_generate', sb.id, 'assets_only', '');
        if (!r.ok) return toast(r.msg || '归纳失败', 'error');
        const st = ((r.data || {}).applied || {}).asset_stats || {};
        toast('资产已更新 · 新增 ' + (st.added || 0) + ' · 沿用其它集 ' + (st.inherited || 0)
              + ' · 刷新 ' + (st.updated || 0), 'success');
        sbLoadDetail(sb.id);
      } finally { sb.aiBusy = false; }
    }
    // 一键成片里的资产概念图: 和服务端 sb_orch 的真实筛选一致(没图 + 有提示词), 且最多 12 张
    function sbOrchImgTodo() {
      const sb = state.sb;
      const n = (sb.assets || []).filter(a => !String(a.image_path || '').trim()
        && String(a.visual_prompt || a.description || '').trim()).length;
      return Math.min(n, 12);
    }
    // 一键首帧: 还要出几张(和 sbFirstFrameAll 的过滤条件保持一致)
    function sbFfTodo() {
      const sb = state.sb;
      return (sb.shots || []).filter(s => s.status !== 'queued'
        && !Number(s.ff_task_id || 0)
        && ((s.visual_prompt || '').trim() || (s.description || '').trim())).length;
    }
    function sbImgFee(n) { const c = n || 1; return powerFee('ai_image_t2i', c, c + ' 张'); }
    // 一键成片: AI分镜(按次) + 概念图(按张×N) + 视频(按引擎, 精确金额在配置弹窗里按引擎算)
    function sbOrchFee() {
      const sb = state.sb;
      // 2026-12-22(第十八批): 只报「已知部分」——
      //   已有分镜时 AI 分镜那一步会跳过(不收这 1 次); 概念图按「还差几张资产没图」算, 不按镜数猜。
      const hasShots = (sb.shots || []).length > 0;
      const nImg = sbOrchImgTodo();
      // 服务端价没到 → 不写金额(同 powerFee 的规矩)
      if (!powerPriceKnown('sb_ai') || !powerPriceKnown('ai_image_t2i')) return '扣算力';
      const tot = Math.round((powerCost('sb_ai', hasShots ? 0 : 1) + powerCost('ai_image_t2i', nImg)) * 100) / 100;
      if (!tot) return '本次不扣算力 · 视频按引擎计费';
      return '本次扣 ' + tot + ' 算力 · 视频按引擎计费';
    }
    // 逐镜批量出片: 待发镜数(精确金额取决于选哪个引擎 → 在选引擎弹窗里按引擎算)
    function sbShotsTodoCount() {
      const sb = state.sb;
      return sb.shots.filter(s => s.status === 'draft' || s.status === 'failed').length;
    }
    // 分镜画布: AI 分镜(按次) / 概念图(按张)
    function cvAiFee() { return powerFee('canvas', 1, '1 次'); }
    function cvImgFee() { return powerFee('ai_image_t2i', 1, '1 张'); }
    // 小按钮用的短版角标(只报金额, 免得撑破按钮)
    //   同样守规矩: 服务端价没到 → 只写"扣算力"; 价到了是 0 → 写"免费"
    function shortFee(key, qty) {
      const t = (state.power.types || []).find(x => x.key === key);
      if (!t) return '扣算力';
      const p = Number(t.price) || 0;
      if (!p) return '免费';
      const n = (qty === undefined || qty === null) ? 1 : (Number(qty) || 0);
      return '扣 ' + (Math.round(p * n * 100) / 100) + ' 算力';
    }
    // 画布节点上的按钮很小 → 短版(只报金额)
    function cvImgFeeShort() { return shortFee('ai_image_t2i'); }
    // 带货/探店: 只有「AI 生成分镜」扣 1 次 dsd;
    //   「AI 识别卖点」服务端 2026-11-26 起合并计费, 不再单独收算力(界面必须写免费, 别乱标)
    function dsdFeeBadge() { return powerFee('dsd', 1, '1 次'); }
    // 一键直出 = 识别卖点(免费) + 生成分镜(1 次) + 逐镜发布(按所选引擎计费)
    function dsdOneShotFee() {
      return powerFee('dsd', 1, '1 次') + ' · 视频按引擎计费';
    }
    // 爆品复刻: 按次
    function remakeFeeBadge() { return powerFee('remake', 1, '1 次'); }
    // 选引擎弹窗: 这次操作(按镜数)用某个引擎一共扣多少算力
    function engSelCost(engine) {
      const ctx = state.engSelCtx || {};
      const shots = Number(ctx.shots) || 1;
      if (engine === 'doubao') return '';
      if (engine === 'h3') return powerFee('ai_h3', shots, shots + ' 镜');
      if (engine === 'h3s') return powerFee('ai_h3s', shots, shots + ' 镜');
      const ljc = LJ_ENG[engine];
      if (!ljc) return '';
      const sec = ljDur(engine);
      return powerFee(ljc.type, sec * shots, shots + ' 镜 × ' + sec + '秒');
    }
    // ── 云端视频模型族(2026-12-20)辅助: 时长(按各模型档位收敛)/单价 ──
    function ljDur(engine) {
      const c = LJ_ENG[engine];
      if (!c) return 15;
      const d = Number((state.typeForms[c.type] || {}).duration);
      return (d >= c.minDur && d <= c.maxDur) ? d : c.defDur;
    }
    function ljUnit(engine) {
      const c = LJ_ENG[engine];
      return c ? powerPrice(c.type) : 0;
    }
    async function loadPowerLogs() {
      state.powerLogs.loading = true;
      const r = await callApi('power_logs', state.powerLogPage, state.powerLogSize,
        state.powerLogQ.biz_type || '', state.powerLogQ.ai_type || '');
      if (r.ok) state.powerLogs = { rows: (r.data && r.data.list) || [], total: (r.data && r.data.total) || 0, loading: false };
      else state.powerLogs.loading = false;
    }
    function powerLogReset() {
      state.powerLogQ.biz_type = ''; state.powerLogQ.ai_type = '';
      state.powerLogPage = 1; loadPowerLogs();
    }
    function powerBizText(b) {
      return ({ admin_grant_agent: '总后台分配代理', agent_grant_user: '分配用户', user_consume: '算力消费', user_refund: '消费退款' })[b] || b;
    }
    function powerAiText(t) {
      const hit = (state.power.types || []).find(x => x.key === t);
      return hit ? hit.name : (t || '—');
    }
    // 风格预设: 官方 MiniMax-AI/MiniMax-H3 仓库里的 8 个风格化 skill(2026-12-07)
    // 选一个 = 豆包按那个风格的官方写法来写六段式。
    const XCDH_STYLES = [
      { value: '', label: '不指定风格(按客户原稿)' },
      { value: '极简产品广告(Apple 风产品展示): 干净留白的构图、缓慢推轨、精致材质高光、无字幕、克制配乐',
        label: '极简产品广告' },
      { value: '品牌宣传短片: 产品/界面/LOGO 的可核验事实、精确节拍分镜、清晰展示功能与使用场景',
        label: '品牌宣传片' },
      { value: '3D 动画短片: 角色卡与场景卡保持一致、镜头表节奏明确、动作与音画配合',
        label: '3D 动画短片' },
      { value: '手绘发光动画与实拍融合: 平面手绘角色在真实空间里连续变形、蜡笔粉笔质感、慢半拍手持追拍',
        label: '手绘×实拍融合' },
      { value: '高级纸拼贴讲解动画: 高级半调纸拼贴、大色块纸面、黑白半调剪影、定格组装与纸片音效',
        label: '纸拼贴讲解' },
      { value: '纸艺定格科普: 分层纸雕布景、纸偶定格动作、立体书式展开、纸片层间投影',
        label: '纸艺定格科普' },
      { value: '音乐美学 MV: 随节奏变化的空间字幕、歌词贴字排版、情绪化镜头与卡点',
        label: '音乐美学 MV' },
      { value: '双人合作游戏主菜单开场: 两位角色身份锁定、主菜单 UI 与配色联动、点击反馈与背景音',
        label: '游戏开场(双人菜单)' },
    ];
    const xcdhStyleOptions = computed(() => XCDH_STYLES.map(x => ({ value: x.value, label: x.label })));

    // ── 无限量视频专区: MiniMax H3 六段式提示词(2026-12-07) ──
    // ① 否定词清理: 模型没有否定词位, 正文写「不要字幕」反而出字幕。
    // ② 素材编号: 全软件统一写 @图片1 / @视频1 / @音频1(跟其它菜单一样, 原样发给上游)
    // ③ 六段式: subject_definitions / summary / retention_analysis /
    //    detailed_description / overall_soundscape / non_diegetic_music
    //    (官方 h3-prompt-writing skill 的"全参照六段式", 字段名一字不差)
    const XCDH_NEG_WORDS = [
        { re: /(不要|不加|无需|禁止|别加|不生成|不出现|无|不)\s*(硬)?字幕/gi, why: '否定词「字幕」会让模型打开字幕' },
        { re: /(不要|不加|无需|禁止|不出现|无|不)\s*(任何)?(文字|文案|水印字)/gi, why: '否定词「文字」会让模型加字' },
        { re: /no\s+subtitles?/gi, why: '否定词 no subtitles 会被当反义处理' },
        { re: /without\s+subtitles?/gi, why: '否定词 without subtitles 会被当反义处理' },
        { re: /字幕\s*[:：]\s*(无|无字幕|不要)/gi, why: '「字幕：」这种写法等于打开字幕' },
        { re: /(全片)?(无对白|没有对白|不要对白|无旁白配音|不要旁白|无旁白|人声不读描述|不要人声旁白)/gi, why: '「无对白」模型理解不了, 反而会把镜头说明当旁白念' },
    ];
    const XCDH_POSITIVE = '干净原始摄影画面';

    // 素材编号: 全软件统一 @图片N / @视频N / @音频N(只有这一种写法)
    function xcdhRefNums(text, kind) {
      const re = kind === 'image' ? /@图片(\d+)/g
        : (kind === 'video' ? /@视频(\d+)/g : /@音频(\d+)/g);
      const out = [];
      let m;
      const s = String(text || '');
      while ((m = re.exec(s))) out.push(parseInt(m[1], 10));
      return out;
    }
    // 素材编号: 界面统一 @图片N / @视频N / @音频N;
    // RB 页面(RunningHub H3 工作流)用 MiniMax-H3 标准写法 <Picture N>/<Video N>/<Audio N>
    // —— 两种都认, 体检/六段式重排对两边都对
    const XCDH_REF_TAG_RE = /@(图片|视频|音频)\d+|<(Picture|Video|Audio)\s+\d+>/g;
    // 已经是成型的 H3 提示词了(自己写过/套了模板/豆包返回过) → 不再重排
    function xcdhIsSix(text) {
      const t = String(text || '');
      return /subject_definitions\s*[:：]/.test(t)
        || /integrated_multimodal_description\s*[:：]/.test(t);
    }

    /**
     * 提示词自动优化(视频专区)· 提交前的轻量清理
     * 只改"写法踩坑"的地方, 不动客户写的内容结构。
     * @param {string} text 原始提示词
     * @param {object} counts {image, video, audio} 已上传素材数
     * @returns {object} {text, fixes:[], warns:[]}
     */
    function xcdhOptimize(text, counts) {
        const c = counts || {};
        let t = String(text || '');
        const fixes = [];
        const warns = [];
        // ① 否定词清理 → 换成正向画面词
        XCDH_NEG_WORDS.forEach(w => {
            if (!w.re.test(t)) return;
            const hit = t.match(w.re) || [];
            t = t.replace(w.re, XCDH_POSITIVE);
            fixes.push('删掉了 ' + hit.slice(0, 2).join('、') + '(' + w.why + ')');
        });
        // ② 素材编号: 界面统一 @图片1 / @视频1 / @音频1(转接口写法是引擎的事, 界面不转)
        // ③ 台词格式: 有引号/说: 但没包 <d> → 提醒(模型会把裸台词当旁白)
        if (!/<d>/i.test(t) && /[“"「].{2,}[”"」]/.test(t)) {
            warns.push('正文里有引号台词但没用 <d>[Chinese] ...</d> 包起来, 模型可能把它当旁白念出来');
        }
        // ④ 两段式: 第 2 段没点名素材 → 提醒(平台不继承第 1 段的素材)
        const segs = t.split(/\n?-{3,}\n?/);
        const tagRe = XCDH_REF_TAG_RE;
        if (segs.length === 2) {
          const tags = (segs[0].match(tagRe) || []);
          const uniq = Array.from(new Set(tags));
          if (uniq.length && !uniq.some(t2 => segs[1].indexOf(t2) >= 0)) {
                warns.push('两段结构里第 2 段没点名素材(' + uniq.join('、') + '), 平台不继承第 1 段的素材, 人物会走样');
          }
        }
        if (segs.length > 2) {
            warns.push('正文有 ' + segs.length + ' 段, 20/30 秒档位是固定两段结构, 多出来的段会被合并');
        }
        // ⑤ 点名了没传的素材 → 提醒
        const has = { '图片': c.image || 0, '视频': c.video || 0, '音频': c.audio || 0 };
        Object.keys(has).forEach(k => {
            const kind = k === '图片' ? 'image' : (k === '视频' ? 'video' : 'audio');
            xcdhRefNums(t, kind).forEach(n => {
                if (n > has[k]) warns.push('正文点了 @' + k + n + ', 但只上传了 ' + has[k] + ' 个' + k + '素材');
            });
        });
        // ⑥ 参考图 + 参考视频同时传 → 提醒(普通档位里视频动作信号会压过图片外观)
        if ((c.image || 0) > 0 && (c.video || 0) > 0) {
            warns.push('同时传了参考图和参考视频, 普通档位里视频的动作信号会压过图片的外观约束(锁人物建议只传 1-3 张参考图)');
        }
        return { text: t, fixes: fixes, warns: warns };
    }

    // 风格基调: 官方指南要求 detailed_description 开头先定住风格。
    // 客户原稿里没写风格就补一句平台同款的开场(写实电影质感 —— 上游八套模板都是这个开头);
    // 原稿写了风格词(写实/电影/3D/动画/水墨/赛博/胶片/二次元…)就一个字都不加, 别跟客户打架。
    const XCDH_STYLE_WORDS = /(写实|电影|影视|实拍|3D|三维|CG|动画|二次元|水墨|油画|赛博|赛璐璐|胶片|油画风|国风|古风|都市|治愈|暗黑|3D动画|clip)/i;
    const XCDH_DEFAULT_STYLE = '写实电影质感，自然光影。';

    // 客户原稿 → 镜头段([Shot 1] / [Shot 2] At MM:SS.mmm, …)
    // 分段依据: 平台的「------」两段标记; 没有就用空行分段(客户常这么写两段)
    function xcdhShots(text, seconds) {
        const t = String(text || '').trim();
        let segs = t.split(/\n?-{3,}\n?/).map(s => s.trim()).filter(Boolean);
        if (segs.length <= 1) {
            const paras = t.split(/\n\s*\n/).map(s => s.trim()).filter(Boolean);
            if (paras.length > 1) segs = paras;
        }
        if (segs.length <= 1) segs = [t];
        const head = XCDH_STYLE_WORDS.test(t) ? '' : XCDH_DEFAULT_STYLE;
        const body = segs.map((s, i) => {
            if (i === 0) return '[Shot 1] ' + s;
            const step = (Number(seconds) || 15) / segs.length;
            const at = step * i;
            const mm = String(Math.floor(at / 60)).padStart(2, '0');
            const ss = (at % 60).toFixed(3).padStart(6, '0');
            return '[Shot ' + (i + 1) + '] At ' + mm + ':' + ss + ', ' + s;
        }).join('\n');
        return head ? head + '\n' + body : body;
    }

    /**
     * 六段式拆解(本地, 不用豆包): 把客户的一段画面描述拆成官方六段式。
     * 只做结构化 + 挂素材编号, **不编造剧情/台词/细节**(编内容交给豆包那两个按钮)。
     */
    function xcdhSixSection(text, counts, seconds) {
        const c = counts || {};
        const t = String(text || '').trim();
        if (!t) return '';
        const nPic = c.image || 0, nVid = c.video || 0, nAud = c.audio || 0;
        const first = (t.split(/[\n。!！?？]/).filter(s => s.trim())[0] || t).trim();
        const subj = first.length > 120 ? first.slice(0, 120) + '…' : first;
        // subject_definitions: 主体 + 每个素材一行(素材编号用界面统一的 @图片N 写法)
        const defs = ['<Subject 1> is the main subject and scene of the target video, as described in the request: ' + subj];
        for (let i = 1; i <= nPic; i++) {
            defs.push('@图片' + i + ' is the appearance and composition reference for <Subject 1>'
                + (i === 1 ? ', anchoring [Shot 1].' : ', keeping the same identity, costume and styling.'));
        }
        if (nVid) defs.push('@视频1 is the motion reference for <Subject 1>, providing the action rhythm and camera path.');
        if (nAud) defs.push('@音频1 is the audio reference for the target video, providing the ambience and sound texture.');
        // retention_analysis: 每个编号一行
        const ret = ['<Subject 1> (appears in [Shot 1]): fully_preserved - the appearance, costume and scene described in the request are retained throughout.'];
        for (let i = 1; i <= nPic; i++) {
            ret.push('@图片' + i + ' ([Shot 1] appearance reference): fully_preserved - the appearance and composition follow the reference image.');
        }
        if (nVid) ret.push('@视频1 (motion reference): fully_preserved - the action rhythm and camera path follow the reference video.');
        if (nAud) ret.push('@音频1: reference - its ambience and sound texture guide the target audio, without copying the original signal.');
        // summary: 方括号任务类型前缀 + 一段短话
        const summary = '[reference generation] The target video shows <Subject 1> as described in the request'
            + (nPic ? ', with the appearance anchored by the reference image' : '')
            + (nVid ? ' and the action guided by the reference video' : '')
            + (nAud ? ', using the reference audio as an ambience guide' : '') + '.';
        // 音景/配乐: 客户写过就沿用, 没写就别替他编(各条视频要求都不一样)
        const soundM = t.match(/overall_soundscape\s*[:：][^\n]*/i);
        const musicM = t.match(/non_diegetic_music\s*[:：][^\n]*/i);
        const sound = soundM ? soundM[0].trim()
            : 'Natural ambient sound of the environment shown in [Shot 1], matching the visible scene and actions.';
        const music = musicM ? musicM[0].trim() : 'N/A';
        return [
            'subject_definitions:', defs.join('\n'), '',
            'summary:', summary, '',
            'retention_analysis:', ret.join('\n'), '',
            'detailed_description:', xcdhShots(t, seconds), '',
            'overall_soundscape:', sound, '',
            'non_diegetic_music:', music,
        ].join('\n');
    }

    // 提示词模板: 列表 → 选中 → 看正文 → 应用到提示词框
    function xcdhTplOpen() {
      state.xcdhTplDlg = { show: true, cur: null };
    }
    function xcdhTplPick(tpl) {
      state.xcdhTplDlg = { show: true, cur: tpl };
    }
    function xcdhTplApply() {
      const tpl = state.xcdhTplDlg.cur;
      if (!tpl) return;
      const f = state.typeForms.ai_xcdh;
      if (f.prompt && f.prompt.trim() && !confirm('套用模板会覆盖当前提示词, 继续?')) return;
      f.prompt = tpl.text;
      state.xcdhTplDlg = { show: false, cur: null };
      toast('已套用模板「' + tpl.name + '」, 把 @图片1 换成你上传的素材', 'success');
    }
    // 一键优化 = **一键到底**(2026-12-07): 点一次就完事, 不用再点第二次
    //   ① 本地秒拆官方六段式(先给个能用的, 免费、不需要豆包号)
    //   ② 自动派豆包按官方指南改写成成片级版本(350~500 词正文)
    //   ③ 豆包回来自动回填 + 自动体检验收(不合规则当场说)
    function xcdhPromptFix() {
      const f = state.typeForms.ai_xcdh;
      if (!f.prompt.trim()) return toast('先写点画面描述', 'warn');
      const counts = xcdhMats();
      const ps = xcdhPreset();
      const sec = ps ? (Number(ps.sec) || 15) : 15;
      const before = f.prompt;
      const r = xcdhOptimize(before, counts);
      const fixes = r.fixes.slice();
      let after = r.text;
      if (!xcdhIsSix(after)) {
        after = xcdhSixSection(after, counts, sec);
        fixes.unshift('按 MiniMax H3 官方六段式重排了提示词(subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music)');
      }
      // 本地版直接写进提示词框(先有个能用的)
      f.prompt = after;
      state.xcdhFixDlg = { show: true, fixes: fixes, warns: r.warns, before: before, after: after, auto: true };
      if (!fixes.length && !r.warns.length) {
        state.xcdhFixDlg.show = false;
      }
      // 自动接豆包改写(有豆包号才派; 没有就弹引导)
      if (!state.accounts.length) {
        state.xcdhFixDlg.show = false;
        state.xcdhOptDlg = { show: true };
        toast('已拆成六段式; 加个豆包号, 点一次就能自动改成成片级版本', 'info');
        return;
      }
      xcdhOptRun();
    }
    function xcdhFixApply() {
      state.typeForms.ai_xcdh.prompt = state.xcdhFixDlg.after;
      state.xcdhFixDlg.show = false;
      toast('已按建议优化提示词', 'success');
    }
    // 豆包回来的提示词自动验收(体检 + 能修的自动修), 不合格当场说
    function xcdhAccept(text, tag) {
      const f = state.typeForms.ai_xcdh;
      let t = String(text || '');
      const before = t;
      const ps = xcdhPreset();
      const sec = ps ? (Number(ps.sec) || 15) : 15;
      const items0 = xcdhLint(t, xcdhMats(), sec);
      const fixable = items0.some(x => x.fix);
      if (fixable) t = xcdhLintFix(t);          // 否定词/标点/省略号/缺音景段 → 自动修
      f.prompt = t;
      const items = xcdhLint(t, xcdhMats(), sec);
      const bad = items.filter(x => x.lv === 'bad');
      if (bad.length) {
        toast(tag + '完成, 但还有 ' + bad.length + ' 处不合官方规则, 点「提示词体检」看', 'warn');
      } else {
        toast(tag + '完成并已通过体检, 确认后即可提交', 'success');
      }
      return t !== before;
    }
    // 本单实际有的素材(豆包只能写这些编号)
    function xcdhMats() {
      const f = state.typeForms.ai_xcdh;
      return {
        image: (f.refImages || []).length,
        video: (f.refVideos || []).length,
        audio: (f.refAudios || []).length,
      };
    }

    // ── H3 提示词体检器(2026-12-07) ──
    // 把官方指南(h3-prompt-writing skill + 两份官方 writing guide)的硬规则
    // 做成提交前自检: 不合规就点名说清楚, 能自动改的直接改。
    // 规则来源(全部来自官方文档):
    //   六段顺序/字段名 · 参照标签 · 关系词表 · 镜头时间戳递增且在时长内 ·
    //   否定词禁令 · 台词 <d> 格式与标点 · retention_analysis 不许写台词/(Sx) ·
    //   音景两段齐全 · 20/30 秒两段式第 2 段要再点名素材
    const XCDH_LINT_HEADS = ['subject_definitions', 'summary', 'retention_analysis',
      'detailed_description', 'overall_soundscape', 'non_diegetic_music'];
    const XCDH_KEEP_MARKERS = ['fully_preserved', 'partially_preserved', 'attribute_transfer',
      'weak_reference', 'fully_copy', 'partially_copy', 'reference'];
    function xcdhLint(text, counts, seconds) {
      const c = counts || {};
      const t = String(text || '');
      const items = [];     // {lv:'bad'|'warn'|'ok', msg, fix?}
      const isSix = xcdhIsSix(t);
      // ① 六段齐全 + 顺序
      if (isSix) {
        let last = -1, ok = true, missing = '';
        XCDH_LINT_HEADS.forEach(h => {
          const p = t.search(new RegExp('^' + h + '\\s*[:：]', 'm'));
          if (p < 0) { ok = false; missing = h; return; }
          if (p < last) ok = false;
          last = p;
        });
        items.push(ok && !missing
          ? { lv: 'ok', msg: '六段齐全, 顺序正确(subject_definitions → summary → retention_analysis → detailed_description → overall_soundscape → non_diegetic_music)' }
          : { lv: 'bad', msg: '六段结构不对' + (missing ? '(缺 ' + missing + ')' : '(顺序乱了)') });
      } else {
        items.push({ lv: 'warn', msg: '还不是六段式 —— 点「本地拆六段式」可自动拆成六段式' });
      }
      // ② 素材编号: 写了没传的编号 = 硬伤; 传了没写 = 漏绑(编号写法 @图片1/@视频1/@音频1)
      const has = { '图片': c.image || 0, '视频': c.video || 0, '音频': c.audio || 0 };
      Object.keys(has).forEach(k => {
        const kind = k === '图片' ? 'image' : (k === '视频' ? 'video' : 'audio');
        const nums = xcdhRefNums(t, kind);
        const max = nums.length ? Math.max.apply(null, nums) : 0;
        const used = Array.from(new Set(nums));
        if (max > has[k]) {
          items.push({ lv: 'bad', msg: '写了没传的素材 @' + k + max + '(本单只有 ' + has[k] + ' 个), 会打乱引用对齐' });
        } else if (has[k] > 0 && max === 0) {
          items.push({ lv: 'warn', msg: '传了 ' + has[k] + ' 个' + k + '素材, 但正文一次都没点名(素材绑不上, 等于白传)' });
        } else if (has[k] > 0 && used.length < has[k]) {
          items.push({ lv: 'warn', msg: '有 ' + (has[k] - used.length) + ' 个' + k + '素材没被点名' });
        }
      });
      // ③ retention_analysis: 关系词合法 + 不许有台词/(Sx)
      const retM = t.match(/^retention_analysis\s*[:：]([\s\S]*?)(?=^\w+\s*[:：]|\Z)/m);
      if (retM) {
        const body = retM[1];
        const badMarker = body.split('\n').map(x => x.trim()).filter(Boolean)
          .filter(l => l.indexOf(':') > 0 && !XCDH_KEEP_MARKERS.some(k => l.indexOf(k) >= 0));
        if (badMarker.length) {
          items.push({ lv: 'bad', msg: 'retention_analysis 里的关系词不合法(只能用 ' + XCDH_KEEP_MARKERS.join(' / ') + '): ' + badMarker[0].slice(0, 40) });
        }
        if (/\(S\d/.test(body) || /<d>/i.test(body)) {
          items.push({ lv: 'bad', msg: 'retention_analysis 里不许出现台词或说话人编号(只记录素材被保留了什么)' });
        }
      }
      // ④ 镜头时间戳: 单个时间戳、严格递增、落在时长内
      const shots = t.match(/\[Shot\s+\d+\](\s+At\s+(\d{2}):(\d{2}(?:\.\d+)?))?/g) || [];
      if (shots.length) {
        let prev = -1, bad = '';
        shots.forEach(sh => {
          const m2 = sh.match(/At\s+(\d{2}):(\d{2}(?:\.\d+)?)/);
          if (!m2) return;
          const at = parseInt(m2[1], 10) * 60 + parseFloat(m2[2]);
          if (at <= prev) bad = '镜头切点时间没有严格递增';
          if (at > (Number(seconds) || 15)) bad = '镜头切点 ' + m2[0] + ' 超出了成片时长';
          prev = at;
        });
        if (bad) items.push({ lv: 'bad', msg: bad });
        else items.push({ lv: 'ok', msg: '镜头切点时间递增且在成片时长内(' + shots.length + ' 个镜头)' });
      }
      // ⑤ 否定词残留
      const neg = [];
      XCDH_NEG_WORDS.forEach(w => {
        const hit = t.match(w.re);
        if (hit) neg.push(hit[0]);
      });
      if (neg.length) {
        items.push({ lv: 'bad', msg: '还有否定词「' + neg.slice(0, 3).join('、') + '」—— 模型没有否定词位, 会照着反着来',
          fix: 'neg' });
      }
      // ⑥ 台词: 引号裸台词 / </d> 后多余标点 / 省略号
      if (!/<d>/i.test(t) && /[“"「].{2,}[”"」]/.test(t)) {
        items.push({ lv: 'warn', msg: '有引号台词但没包 <d>[Chinese] ...</d>, 模型可能把它当旁白念' });
      }
      if (/<\/d>[.。!！?？,，]/.test(t)) {
        items.push({ lv: 'warn', msg: '</d> 后面又跟了标点(官方要求标点写在 </d> 前面)', fix: 'dtag' });
      }
      if (/<d>[^<]*\.\.\.|<d>[^<]*……/.test(t)) {
        items.push({ lv: 'warn', msg: '台词里用了省略号(官方: 省略号会伤可懂度)', fix: 'ellipsis' });
      }
      // ⑦ 音景两段
      const hasSound = /overall_soundscape\s*[:：]/i.test(t);
      const hasMusic = /non_diegetic_music\s*[:：]/i.test(t);
      if (!hasSound || !hasMusic) {
        items.push({ lv: 'warn', msg: '音景/配乐两段不齐全(官方: 两段都写明确, 模型才不会乱念镜头说明)',
          fix: 'audio' });
      }
      // ⑧ 正文长度(官方: detailed_description 350-500 词)
      const ddM = t.match(/^detailed_description\s*[:：]([\s\S]*?)(?=^\w+\s*[:：]|\Z)/m);
      const dd = ddM ? ddM[1] : t;
      const nChar = dd.replace(/\s/g, '').length;
      if (nChar < 120) {
        items.push({ lv: 'warn', msg: '正文只有 ' + nChar + ' 字, 官方建议 350~500 词 —— 太短模型会飘, 建议点「豆包细化画面」补细节' });
      } else {
        items.push({ lv: 'ok', msg: '正文 ' + nChar + ' 字(官方建议 350~500 词, 越细越稳)' });
      }
      // ⑨ 20/30 秒两段式: 第 2 段必须再点名素材
      if ((Number(seconds) || 15) >= 20) {
        const segs = t.split(/\n?-{3,}\n?/);
        if (segs.length === 2) {
          const tags = Array.from(new Set(segs[0].match(XCDH_REF_TAG_RE) || []));
          if (tags.length && !tags.some(x => segs[1].indexOf(x) >= 0)) {
            items.push({ lv: 'bad', msg: '两段式的第 2 段没再点名素材(' + tags.join('、') + '), 平台不继承第 1 段的素材绑定, 后半段人物会走样' });
          }
        }
      }
      return items;
    }
    // 体检能自动改的(否定词 / </d> 后标点 / 省略号 / 缺音景段)→ 直接改掉
    function xcdhLintFix(text) {
      let t = String(text || '');
      XCDH_NEG_WORDS.forEach(w => { t = t.replace(w.re, XCDH_POSITIVE); });
      t = t.replace(/<\/d>([.。!！?？,，])/g, '</d>');
      t = t.replace(/(<d>[^<]*?)\.{2,}/g, '$1');
      t = t.replace(/(<d>[^<]*?)…+/g, '$1');
      if (!/overall_soundscape\s*[:：]/i.test(t)) {
        t += (t ? '\n\n' : '') + 'overall_soundscape: Natural ambient sound of the environment shown in [Shot 1], matching the visible scene and actions.';
      }
      if (!/non_diegetic_music\s*[:：]/i.test(t)) {
        t += (t ? '\n\n' : '') + 'non_diegetic_music: N/A';
      }
      return t.trim();
    }
    function xcdhLintRun() {
      const f = state.typeForms.ai_xcdh;
      const ps = xcdhPreset();
      const sec = ps ? (Number(ps.sec) || 15) : 15;
      const items = xcdhLint(f.prompt, xcdhMats(), sec);
      state.xcdhLintDlg = { show: true, items: items, before: f.prompt, after: f.prompt };
    }
    function xcdhLintFixApply() {
      const d = state.xcdhLintDlg;
      // target='rb' → 体检的是 RB 表单的提示词(2026-12-19 从视频专区-H3 搬来)
      if (d.target === 'rb') {
        state.rb.form.prompt = rbPromptToStandard(xcdhLintFix(d.before));
        d.after = state.rb.form.prompt;
        d.items = xcdhLint(d.after, rbMats(), Number(state.rb.form.duration) || 15);
      } else {
        const f = state.typeForms.ai_xcdh;
        f.prompt = xcdhLintFix(d.before);
        d.after = f.prompt;
        d.items = xcdhLint(f.prompt, xcdhMats(), 15);
      }
      toast('已自动修正可修的问题, 其余请照着提示手改', 'success');
    }
    function xcdhLintApplyAll() {
      const d = state.xcdhLintDlg;
      if (d.target === 'rb') {
        state.rb.form.prompt = rbPromptToStandard(d.after);
      } else {
        state.typeForms.ai_xcdh.prompt = d.after;
      }
      d.show = false;
      toast('体检结果已写进提示词框', 'success');
    }
    // 当前档位允许的参考图数量(上游每个档位给的不一样: 15 秒档 7 张 / 20·30 秒档 9 张 …)
    const xcdhMaxImg = computed(() => {
      const p = (typeof xcdhPreset === 'function') ? xcdhPreset() : null;
      return p ? (Number(p.imgs) || 7) : 7;
    });
    // 无限量视频专区: 档位由中转下发(时长/参考素材上限都可能变), 进页拉一次
    // 2026-12-07: 只留 15 秒档位(横/竖两条) —— 用户要求只给两个 15 秒的
    function xcdhPresetList() {
      return (state.xcdhPresets || []).filter(p => Number(p.sec) === 15);
    }
    // ── RB工作流(2026-12-13) ──
    // 客户自带账号: 本机登录 → 凭据回传服务器 → 总后台「Rb工作流」按代理商分页查看
    // 2026-12-24(第四十五批): 爱思/Vidu 的账号页早下线了(rb_aisi/rb_vidu 这两个键
    //   客户端菜单树和服务端菜单树里都没有) → 留着就是僵尸键, 去掉。
    const RB_PLATFORM_PAGE = { rb_cn: 'rh_cn', rb_intl: 'rh_intl' };
    const RB_PLATFORM_NAME = { rh_cn: 'RB国内版', rh_intl: 'RB国际版', aisi: '爱思', vidu: 'Vidu' };
    // 2026-12-22: RB 任务页(视频/图片)的平台表 —— 与账号页的 RB_PLATFORM_PAGE 分开:
    //   任务页复用同一个表单模板, 不能跟账号页抢 v-if 分支。
    //   rb_video/rb_image = 国内版(runninghub.cn), rb_intl_* = 国际版(runninghub.ai)。
    const RB_FORM_PLATFORM = { rb_video: 'rh_cn', rb_image: 'rh_cn',
                               rb_intl_video: 'rh_intl', rb_intl_image: 'rh_intl' };
    // RB 任务页统一走退积分模式(挂哨兵让RH判失败→积分原样退回, 0消耗), 与国内版完全同口径:
    //   付费积分桶全程不动。1 = 退积分通道, 0 = 用客户自己的积分。
    const RB_FORM_FREE = { rb_video: 1, rb_image: 1, rb_intl_video: 1, rb_intl_image: 1 };

    function rbPlatformOf(page) { return RB_PLATFORM_PAGE[page] || ''; }

    // RB 任务页当前平台(国内版 rh_cn / 国际版 rh_intl)
    function rbFormPlatform() { return RB_FORM_PLATFORM[state.page] || 'rh_cn'; }
    // RB 任务页走不走退积分通道(1 = 退积分模式, 0 = 用客户自己的积分)
    function rbFormFree() {
      const v = RB_FORM_FREE[state.page];
      return v === undefined ? 1 : v;
    }

    // 2026-12-22(第十四批): RB 配置 60s 内复用 + 并发合并 —— RB 子页来回切不再每次重拉
    const RB_CACHE_TTL = 60000;
    let _rbCfgAt = 0, _rbCfgReq = null, _rbPresetAt = 0;
    async function loadRbConfig() {
      if (Date.now() - _rbCfgAt < RB_CACHE_TTL) return;
      if (_rbCfgReq) return _rbCfgReq;
      _rbCfgReq = (async () => {
        try {
          const r = await callApi('rb_config');
          if (r && r.ok) { state.rb.cfg = Object.assign({}, state.rb.cfg, r.data || {}); _rbCfgAt = Date.now(); }
          // 总后台停用 RB → 客户端隐藏「RB工作流」整组(需求方: 留配置即可, 不做卡密权限位)
          const on = state.rb.cfg.enabled !== false;
          const has = state.nav.some(n => n.key === 'grp_rb');
          if (!on && has) state.nav = state.nav.filter(n => n.key !== 'grp_rb');
          else if (on && !has) state.nav.push(rbNavGroup());
        } finally { _rbCfgReq = null; }
      })();
      return _rbCfgReq;
    }

    function rbPlatformHint(platform) {
      return {
        rh_cn: 'RunningHub 国内版账号(浏览器登录)',
        rh_intl: 'RunningHub 国际版账号(浏览器登录)',
        aisi: '爱思账号(浏览器登录, 或粘贴 token / Cookie)',
        vidu: 'Vidu 账号(粘贴 JWT / Cookie)',
      }[platform] || '账号';
    }

    // 爱思/Vidu 没有账号密码登录: 靠粘贴登录后的 token / JWT
    function rbNeedsPaste(platform) {
      return platform === 'vidu' || platform === 'aisi';
    }

    // Vidu 没做浏览器登录(登录页抓不到 JWT)
    function rbHasBrowser(platform) {
      return platform !== 'vidu';
    }

    // RH 快速创作 SKU 的 resolution 取值是 RH 内部的倍率值(实测自 /api/qc/v2/models)
    const RB_RESOLUTIONS = [
      { value: '0.135164359862', label: '480p' },
      { value: '0.346020761246', label: '768p' },
      { value: '0.684269571799', label: '1080p' },
    ];
    const RB_RATIOS = [
      { value: '16:9 (Widescreen)', label: '16:9 横屏' },
      { value: '9:16 (Portrait Widescreen)', label: '9:16 竖屏' },
      { value: '1:1 (Square)', label: '1:1 方形' },
      { value: '4:3 (Standard)', label: '4:3 标准' },
      { value: '3:4 (Portrait Standard)', label: '3:4 竖版' },
    ];
    // 成片清晰度档位(2026-12-19 用户定的口径): 工作流里生成固定 1.0 MP(720P 档),
    // 选 1080P/2K/4K 时是视频回来后在本机 ffmpeg 超分到目标尺寸(不额外占账号次数)
    const RB_RES_TIERS = [
      { value: '720P', label: '720P' },
      { value: '1080P', label: '1080P' },
      { value: '2K', label: '2K' },
      { value: '4K', label: '4K' },
    ];
    // 实际放大目标: **短边像素**(app/video_merge.upscale_file_short_side 的口径)
    // 源片是 1.0 MP(16:9 下 1376×768), 短边等比放大 →
    //   1080P → 短边 1080(16:9 源约 1936×1080) · 2K → 1440(约 2580×1440)
    //   4K → 2160(约 3870×2160); 竖屏/方图同理, 画幅不变不裁剪不变形
    const RB_RES_SHORT = { '720P': 720, '1080P': 1080, '2K': 1440, '4K': 2160 };

    async function loadRbAllModels() {
      const r = await callApi('rb_models', '');
      state.rb.allModels = (r && r.ok && r.data && r.data.models) || [];
    }

    async function loadRbTasks() {
      const r = await callApi('task_list', 50, 0, '', '');
      const tasks = (r && r.ok && r.data && r.data.tasks) || [];
      state.rbTasks = tasks.filter(t => String(t.type || '').indexOf('ai_rb') === 0);
    }

    async function loadRbAccounts(platform) {
      const plat = platform || state.rb.platform || '';
      const r = await callApi('rb_accounts', plat);
      state.rb.accounts = (r && r.ok && r.data && r.data.list) || [];
    }

    async function rbLogin() {
      const f = state.rb;
      if (!f.account) { toast('请输入账号', 'error'); return; }
      f.busy = true; f.msg = '';
      try {
        const r = await callApi('rb_login', f.platform, f.account, f.password);
        if (r && r.ok) {
          f.msg = '登录成功, 凭据已回传服务器(总后台「Rb工作流」可查)';
          f.password = '';
          loadRbAccounts();
        } else {
          f.msg = (r && r.msg) || '登录失败';
        }
      } catch (e) { f.msg = String(e); }
      f.busy = false;
    }

    async function rbClaimGift(row) {
      const r = await callApi('rb_claim_gift', row.platform, row.account_name);
      if (r && r.ok) { toast(r.msg || '已领取', 'success'); loadRbAccounts(); rbPoolStatus(); }
      else toast((r && r.msg) || '领取失败', 'error');
    }

    // 2026-12-18: RB国内版任务页的「额度概览」面板与「账号额度」表按需求下线。
    //   免费额度的三类来源与记账口径不变(见 app/bridge.py: rb_free_snapshot),
    //   领赠送改在「RB工作流-账号池」页用「领积分 / 一键领取」按钮。

    // ── RB国内版任务 · 导演台画布(2026-12-14) ──
    // 1:1 对齐「光影AI」导演台: 左侧导航栏(列表/分组/文件树) + 中间画布(可拖拽节点/
    // 缩放/小地图) + 右侧智能导演(对话 + 草稿提案)。工作区落本机, 重开还在。
    let rbNodeSeq = 0;

    // 三档 H3 预设(本地内置, 不等后台下发)
    async function loadRbPresets() {
      // 2026-12-22(第十四批): 档位是服务端下发的只读配置, 60s 内复用(切页不再重复拉)
      if (_rbPresetAt && Date.now() - _rbPresetAt < RB_CACHE_TTL) return;
      const r = await callApi('rb_h3_presets');
      if (r && r.ok) _rbPresetAt = Date.now();
      const list = (r && r.ok && r.data && r.data.presets) || [];
      const c = state.rb.canvas;
      c.presets = list;
      if (!list.length) return;
      const cur = list.find(p => p.key === state.rb.form.preset)
               || list.find(p => p.key === c.preset) || list[0];
      state.rb.form.preset = cur.key;
      c.preset = cur.key;
      if ((cur.qualities || []).indexOf(state.rb.form.quality) < 0) {
        state.rb.form.quality = cur.default_quality;
      }
      if (Number(cur.max_duration)
          && Number(state.rb.form.duration) > Number(cur.max_duration)) {
        state.rb.form.duration = cur.default_duration;
      }
      c.quality = state.rb.form.quality;
      c.duration = state.rb.form.duration;
      rbFormSyncPreset();
    }

    function rbPreset() {
      // 档位以**表单下拉框选的**为准(2026-12-18):
      //   下拉框绑的是 rb.form.preset, 而画布那个 rb.canvas.preset 没有自己的选择器
      //   → 以前两边各看各的: 选了「文戏」, 清晰度下拉还是极速的 720P/1080P/2K
      //   → 清晰度传错, 引擎只能静默改用该档位默认值。
      const c = state.rb.canvas;
      const list = c.presets || [];
      const key = state.rb.form.preset || c.preset;
      return list.find(p => p.key === key) || list[0] || null;
    }
    // 表单里可选的时长(按档位自己的范围, 厂商 step=1)
    function rbFormDurations() {
      const p = rbPreset();
      if (!p || (p.kind || 'video') === 'image') return [];
      // 第四十七批: 台词化档位只有 5、10、15 三档(厂商 20/30 秒是固定两段结构, 不用)
      const opts = rbFormScriptRules().duration_options || [];
      if (opts.length) return opts.map(Number).filter(n => n > 0);
      const min = Math.max(1, Number(p.min_duration || 1));
      const max = Math.max(min, Number(p.max_duration || min));
      const out = [];
      for (let s = min; s <= max; s++) out.push(s);
      return out;
    }
    // 这个档位要不要画幅控件
    function rbFormHasAspect() {
      const p = rbPreset();
      if (!p) return true;
      if (p.has_aspect === false) return false;
      return (p.kind || 'video') !== 'image' || !!p.has_aspect;
    }

    function rbWs() { return state.rb.canvas.ws; }
    function rbProjects() {
      const ws = rbWs();
      return (ws && ws.projects) || [];
    }
    function rbProject() {
      const list = rbProjects();
      if (!list.length) return null;
      const id = state.rb.canvas.projectId;
      return list.find(p => p.id === id) || list[0];
    }
    function rbSelectProject(id) {
      state.rb.canvas.projectId = String(id || '');
      rbCanvasSave();
    }
    function rbNewProject() {
      const c = state.rb.canvas;
      const ws = rbWs();
      if (!ws) return;
      ws.projects = ws.projects || [];
      const p = {
        id: 'p_' + Date.now(), name: '新项目', savedAt: '',
        items: [], groups: [], assetLibrary: [], generationJobs: [],
        viewport: { panX: 0, panY: 0, zoom: 0.79 }, messages: [],
      };
      ws.projects.push(p);
      c.projectId = p.id;
      c.messages = [];
      rbCanvasSave();
    }
    function rbRemoveProject(id) {
      const ws = rbWs();
      const list = rbProjects();
      if (list.length <= 1) return toast('至少留一个项目', 'warn');
      const at = list.findIndex(p => p.id === id);
      if (at < 0) return;
      list.splice(at, 1);
      state.rb.canvas.projectId = (list[0] || {}).id || '';
      rbCanvasSave();
    }
    function rbItems() {
      const p = rbProject();
      return (p && p.items) || [];
    }
    function rbAssets() {
      const p = rbProject();
      return (p && p.assetLibrary) || [];
    }
    function rbGroups() {
      const p = rbProject();
      return (p && p.groups) || [];
    }
    function rbNode(id) {
      return rbItems().find(n => n.id === id) || null;
    }
    function rbAsset(id) {
      return rbAssets().find(a => a.id === id) || null;
    }
    function rbNewId(prefix) {
      rbNodeSeq += 1;
      return (prefix || 'n') + '_' + Date.now() + '_' + rbNodeSeq;
    }

    // ── 工作区: 读/存 ──
    async function rbCanvasLoad() {
      const r = await callApi('rb_canvas_load');
      const c = state.rb.canvas;
      if (r && r.ok && r.data) {
        c.ws = r.data;
        const p = rbProject();
        if (p) {
          c.savedAt = p.savedAt || '';
          c.name = p.name || '未命名项目';
          c.messages = p.messages || [];
          const vp = p.viewport || {};
          c.zoom = Number(vp.zoom || 0.79);
          c.panX = Number(vp.panX || 0);
          c.panY = Number(vp.panY || 0);
        }
      }
      // 2026-12-15: 老工作区里可能留着「素材节点 / 来图文件节点」(语义重复),
      // 统一成「画布 = 分镜节点墙」→ 载入时清掉(素材还在左侧素材库里, 不会丢)
      const p = rbProject();
      if (p && Array.isArray(p.items)) {
        const before = p.items.length;
        p.items = p.items.filter(n => n.kind === 'shot');
        if (p.items.length !== before) {
          c.dirty = true;
          rbCanvasSave();
        }
      }
      c.dirty = false;
    }

    async function rbCanvasSave() {
      const c = state.rb.canvas;
      const p = rbProject();
      if (!p) return;
      p.name = c.name || p.name;
      p.savedAt = '';
      p.viewport = { panX: c.panX, panY: c.panY, zoom: c.zoom };
      p.messages = c.messages || [];
      const r = await callApi('rb_canvas_save', c.ws);
      if (r && r.ok) {
        c.savedAt = (r.data && r.data.savedAt) || '';
        p.savedAt = c.savedAt;
        c.dirty = false;
        return;
      }
      toast((r && r.msg) || '保存失败', 'error');
    }

    // ── 导航栏: 列表 / 分组 / 文件树 ──
    function rbLists() {
      return rbGroups().filter(g => g.kind === 'list');
    }
    function rbGroupsOf(listId) {
      return rbGroups().filter(g => g.kind === 'group' && g.parentId === listId);
    }
    function rbFilesOf(groupId) {
      const kw = String(state.rb.canvas.search || '').trim().toLowerCase();
      return rbAssets().filter(a => (a.groupId || '') === (groupId || '')
        && (!kw || String(a.name || '').toLowerCase().indexOf(kw) >= 0));
    }
    function rbNewList() {
      const c = state.rb.canvas;
      rbGroups().push({ id: rbNewId('list'), name: '新建列表', kind: 'list', parentId: '' });
      c.dirty = true;
      rbCanvasSave();
    }
    function rbNewGroup(parentId) {
      const c = state.rb.canvas;
      const lists = rbLists();
      const parent = parentId || (lists[0] && lists[0].id) || '';
      rbGroups().push({ id: rbNewId('grp'), name: '新建分组', kind: 'group', parentId: parent });
      if (parent) c.openList = parent;      // 建完就把这个列表展开, 立刻看得见
      c.dirty = true;
      rbCanvasSave();
    }
    function rbRemoveGroup(id) {
      const c = state.rb.canvas;
      const groups = rbGroups();
      const hit = groups.find(g => g.id === id);
      if (!hit) return;
      groups.splice(groups.indexOf(hit), 1);
      // 组里的文件回到未分组
      rbAssets().forEach(a => { if (a.groupId === id) a.groupId = ''; });
      c.dirty = true;
      rbCanvasSave();
    }
    function rbAssetToGroup(assetId, groupId) {
      const a = rbAsset(assetId);
      if (!a) return;
      a.groupId = groupId || '';
      state.rb.canvas.dirty = true;
      rbCanvasSave();
    }

    // ── 素材: 选文件 → 登记进素材库 + 画布上放「来图文件」节点 ──
    async function rbAddAsset(kind) {
      const c = state.rb.canvas;
      const r = kind === 'image'
        ? await callApi('pick_ref_images', true)
        : await callApi('pick_h3_media', kind === 'video' ? 'video' : 'audio');
      const items = (r && r.ok && r.data && r.data.items) || [];
      if (!items.length) return;
      const added = [];
      for (const it of items) {
        const asset = {
          id: rbNewId('as'), name: it.name, path: it.path, media: kind,
          groupId: '', thumb: '', at: Date.now(),
        };
        if (kind === 'image') {
          const tr = await callApi('read_image_dataurl', it.path);
          if (tr && tr.ok && tr.data && tr.data.url) asset.thumb = tr.data.url;
        }
        rbAssets().push(asset);
        added.push(asset);
      }
      // 2026-12-15: 上传只进左侧素材库, **不再**在画布上自动冒一个「来图文件」节点
      // (跟「点导航栏文件放到画布」是两套语义, 客户反馈很乱) → 统一成:
      //   素材只进素材库; 点素材 = 加进当前分镜的参考素材。
      c.dirty = true;
      rbCanvasSave();
      toast('已加入素材库 ' + added.length + ' 个(点它就能加进当前分镜)', 'success');
    }

    // 导航栏里点文件 → 加进「当前分镜」的参考素材(没有分镜就新建一个)
    function rbAssetToCanvas(asset) {
      if (!asset) return;
      const c = state.rb.canvas;
      let shot = rbNode(c.sel);          // 当前选中的分镜(2026-12-15 修: 之前写成 active, 永远是空 → 每次都新建一个分镜)
      if (!shot || shot.kind !== 'shot') {
        shot = rbNewShot();
        if (!shot) return;
      }
      rbToggleRef(shot, asset);
      c.dirty = true;
      rbCanvasSave();
    }

    // ── 分镜节点 ──
    function rbNewShot() {
      const c = state.rb.canvas;
      const node = {
        id: rbNewId('nd'), kind: 'shot', x: 40 + (rbItems().length % 3) * 330,
        y: 40 + Math.floor(rbItems().length / 3) * 250,
        title: '新建分镜', prompt: '', refs: [], status: '', msg: '', taskId: 0, video: '',
      };
      rbItems().push(node);
      c.sel = node.id;
      c.dirty = true;
      rbCanvasSave();
      return node;
    }

    function rbRemoveNode(id) {
      const c = state.rb.canvas;
      const items = rbItems();
      const hit = items.find(n => n.id === id);
      if (!hit) return;
      items.splice(items.indexOf(hit), 1);
      if (c.sel === id) c.sel = '';
      c.dirty = true;
      rbCanvasSave();
    }

    function rbSelect(id) {
      state.rb.canvas.sel = id;
    }

    // 节点用的素材(分镜的参考图 / 素材节点)
    function rbNodeAssets(node) {
      if (!node) return [];
      if (node.kind === 'files') {
        return (node.assetIds || []).map(rbAsset).filter(Boolean);
      }
      if (node.kind === 'shot') {
        return (node.refs || []).map(rbAsset).filter(Boolean);
      }
      return [];
    }

    function rbToggleRef(node, asset) {
      if (!node || !asset) return;
      const at = (node.refs || []).indexOf(asset.id);
      if (at >= 0) { node.refs.splice(at, 1); return; }
      const limit = asset.media === 'image' ? 9 : 3;
      const same = (node.refs || []).filter(id => (rbAsset(id) || {}).media === asset.media).length;
      if (same >= limit) {
        return toast('参考' + (asset.media === 'image' ? '图' : asset.media === 'video' ? '视频' : '音频')
          + '最多 ' + limit + ' 个', 'warn');
      }
      node.refs.push(asset.id);
      state.rb.canvas.dirty = true;
    }

    // ── 画布: 拖拽 / 缩放 / 小地图 ──
    function rbNodeDragStart(e, node) {
      const c = state.rb.canvas;
      c.sel = node.id;
      const box = e.currentTarget.closest('.rb-stage');
      if (!box) return;
      const rect = box.getBoundingClientRect();
      c.drag = {
        id: node.id, dx: e.clientX - rect.left - node.x, dy: e.clientY - rect.top - node.y,
      };
      const move = (ev) => {
        const n = rbNode(c.drag.id);
        if (!n) return;
        n.x = Math.max(0, (ev.clientX - rect.left - c.drag.dx) / c.zoom);
        n.y = Math.max(0, (ev.clientY - rect.top - c.drag.dy) / c.zoom);
      };
      const up = () => {
        c.drag = null;
        window.removeEventListener('mousemove', move);
        window.removeEventListener('mouseup', up);
        rbCanvasSave();
      };
      window.addEventListener('mousemove', move);
      window.addEventListener('mouseup', up);
      e.preventDefault();
    }

    function rbStageDragStart(e) {
      // 空白处拖 → 平移画布
      if (e.target !== e.currentTarget) return;
      const c = state.rb.canvas;
      const box = e.currentTarget.getBoundingClientRect();
      const sx = e.clientX, sy = e.clientY, px = c.panX, py = c.panY;
      const move = (ev) => {
        c.panX = px + (ev.clientX - sx);
        c.panY = py + (ev.clientY - sy);
      };
      const up = () => {
        window.removeEventListener('mousemove', move);
        window.removeEventListener('mouseup', up);
        rbCanvasSave();
      };
      window.addEventListener('mousemove', move);
      window.addEventListener('mouseup', up);
      e.preventDefault();
    }

    function rbZoom(delta) {
      const c = state.rb.canvas;
      c.zoom = Math.min(2.2, Math.max(0.25, Math.round((Number(c.zoom) + delta) * 100) / 100));
      c.dirty = true;
    }

    // 顶栏视图: 画布 / 列表 / 图库(原版顶栏就是这三块)
    function rbSetView(view) {
      state.rb.canvas.view = view || 'canvas';
    }

    function rbZoomFit() {
      const c = state.rb.canvas;
      const items = rbItems();
      if (!items.length) { c.zoom = 0.79; c.panX = 0; c.panY = 0; return; }
      const maxX = Math.max.apply(null, items.map(n => (n.x || 0) + 300));
      const maxY = Math.max.apply(null, items.map(n => (n.y || 0) + 220));
      c.zoom = Math.max(0.25, Math.min(1.2, Math.min(1100 / (maxX || 1), 560 / (maxY || 1))));
      c.panX = 0;
      c.panY = 0;
      c.dirty = true;
      rbCanvasSave();
    }

    // ── 预览弹窗(原版: 点节点出预览, 视频播放器 + 提示词 + 重新生成) ──
    function rbPreview(node) {
      if (!node) return;
      state.rb.canvas.preview = node.id;
    }
    function rbPreviewClose() {
      state.rb.canvas.preview = '';
    }

    // ── 六段式模板(结构对齐原版 Ref2VA: 主体=<Subject K> / 镜头=[Shot N] …) ──
    function rbPromptTemplate(node) {
      const refs = rbNodeAssets(node).filter(a => a.media === 'image');
      const vids = rbNodeAssets(node).filter(a => a.media === 'video');
      const auds = rbNodeAssets(node).filter(a => a.media === 'audio');
      const subjects = [];
      const retention = [];
      refs.forEach((a, i) => {
        subjects.push('<Subject ' + (i + 1) + '> 是 <Picture ' + (i + 1) + '> 里的主体'
          + '(脸部、发型、服装、体型、配色都按这张图来, 不要重新设计)。');
        retention.push('<Subject ' + (i + 1) + '>: fully_preserved。'
          + '保持身份、造型与配色, 允许自然表情、肢体动作与物理合理的衣料运动。');
      });
      vids.forEach((a, i) => {
        subjects.push('<Video ' + (i + 1) + '> 是参考视频 ' + (i + 1) + '(只参考它的动作与节奏)。');
        retention.push('<Video ' + (i + 1) + '>: 动作与节奏参考它, 画面按上面的主体走。');
      });
      auds.forEach((a, i) => {
        subjects.push('<Audio ' + (i + 1) + '> 是参考音频 ' + (i + 1) + '(按它的情绪与节奏走)。');
        retention.push('<Audio ' + (i + 1) + '>: 情绪与节奏参考它。');
      });
      const c = state.rb.canvas;
      const dur = Number(c.duration) || 15;
      const cut1 = Math.max(2, Math.round(dur / 3));
      const cut2 = Math.max(cut1 + 1, Math.round(dur * 2 / 3));
      const ratioTxt = (c.ratio || '').indexOf('9:16') === 0 ? '竖屏' : '横屏';
      return [
        'subject_definitions:',
        subjects.length ? subjects.join('\n') : '<Subject 1> 是画面里的主角。',
        '',
        'summary:',
        '[reference generation] 一段 ' + dur + ' 秒、' + ratioTxt + ' 的电影感短片: '
          + '说清谁、在哪、做什么、什么情绪(用一句话)。',
        '',
        'retention_analysis:',
        retention.length ? retention.join('\n') : '<Subject 1>: fully_preserved。',
        '',
        'detailed_description:',
        '[Shot 1] 0-' + cut1 + ' 秒: 景别 + 机位 + 主体动作 + 情绪 + 光线。',
        '[Shot 2] ' + cut1 + '-' + cut2 + ' 秒: 动作推进, 情绪变化, 镜头怎么跟。',
        '[Shot 3] ' + cut2 + '-' + dur + ' 秒: 收尾, 情绪落点, 画面怎么停。',
        '',
        'overall_soundscape:',
        '环境声与画面里的动静(脚步、风、远处人声、器物声)。',
        '',
        'non_diegetic_music:',
        '无背景音乐。',
      ].join('\n');
    }

    // ── RB国内版任务 · 表单(2026-12-15) ──
    // ── RB 两个页面(2026-12-19): RB任务-视频 / RB任务-图片 ──
    // 2026-12-22: 国际版任务页复用同一套表单模板, 只按 kind 分视频/图片
    const RB_FORM_PAGES = { rb_video: 'video', rb_image: 'image',
                            rb_intl_video: 'video', rb_intl_image: 'image' };
    function rbPageKind() { return RB_FORM_PAGES[state.page] || ''; }
    // RB 视频任务页(国内版 rb_video / 国际版 rb_intl_video)—— 剧本模式等按页面分流时统一用它
    function isRbVideoPage() { return rbPageKind() === 'video'; }
    function isRbFormPage() { return !!rbPageKind(); }
    // 当前页面能选的档位: 视频页只给视频档, 图片页只给图片档
    function rbFormPresets() {
      const kind = rbPageKind();
      const list = state.rb.canvas.presets || [];
      if (!kind) return list;
      return list.filter(p => (p.kind || 'video') === kind);
    }
    // 进页面时把档位切到本页第一个(别把上一页的档位带过来)
    function rbFormPresetSync() {
      const list = rbFormPresets();
      if (!list.length) return;
      const cur = rbPreset();
      if (cur && list.some(p => p.key === cur.key)) return;
      state.rb.form.preset = list[0].key;
      rbFormSyncPreset();
    }
    // 厂商自己文档里的 MP → 16:9 输出像素对照表
    // (抄自 h3-quality-civil.json 里那张 MarkdownNote, multiple=32 对齐)
    const RB_MP_PIXELS_16_9 = {
      '0.2': '608×352', '0.3': '736×416', '0.4': '864×480', '0.5': '960×544',
      '0.6': '1056×608', '0.7': '1152×640', '0.8': '1216×672', '0.9': '1280×736',
      '0.98': '1344×768', '1': '1376×768', '1.2': '1504×832', '1.5': '1664×928',
      '1.8': '1824×1024', '2': '1920×1088',
    };
    // 从画质名里抠出 MP 数字('0.5 MP' / '0.5 MP + 1.2× 超分' → 0.5)
    function rbMpNumber(q) {
      const m = String(q || '').match(/([\d.]+)\s*MP/i);
      return m ? Number(m[1]) : NaN;
    }
    // 从画质名里抠出超分倍数('0.5 MP + 1.2× 超分' → 1.2; 没写就是 1)
    function rbScaleOf(q) {
      const m = String(q || '').match(/([\d.]+)\s*×/);
      return m && Number(m[1]) > 0 ? Number(m[1]) : 1;
    }
    // 画质单位 MP = 百万像素 → 按当前画幅换算成约多少 × 多少像素
    function rbPixelEq(mp, ratio) {
      const num = Number(mp);
      if (!isFinite(num) || num <= 0) return '';
      const m = String(ratio || '').match(/(\d+)\s*[:：]\s*(\d+)/);
      const rw = m ? Number(m[1]) : 16, rh = m ? Number(m[2]) : 9;
      if (rw === 16 && rh === 9) {
        const hit = RB_MP_PIXELS_16_9[String(Math.round(num * 100) / 100)];
        if (hit) return hit;
      }
      // 其它画幅厂商只给了 16:9 的表 → 按同样的像素总数折算(标个"约")
      const total = num * 1e6;
      const w = Math.max(8, Math.round(Math.sqrt(total * rw / rh) / 8) * 8);
      const h = Math.max(8, Math.round(total / w / 8) * 8);
      return w + '×' + h;
    }
    // 本组档位一览(给客户对比"这几个工作流到底差在哪")
    function rbFormPresetRows() {
      const cur = (rbPreset() || {}).key;
      return rbFormPresets().map(p => {
        const q = p.qualities || [];
        const qtxt = q.length > 4
          ? (q[0] + ' ~ ' + q[q.length - 1] + ' 共 ' + q.length + ' 档')
          : q.join(' / ');
        return {
          key: p.key,
          label: p.label || p.name,
          scene: p.scene || '',
          tech: p.tech || '',
          qtxt: qtxt,
          dtxt: Number(p.max_duration)
            ? (p.min_duration + '–' + p.max_duration + ' 秒') : '',
          imgs: Number(p.max_images || 0),
          vids: Number(p.max_videos || 0),
          auds: Number(p.max_audios || 0),
          hasAspect: p.has_aspect !== false,
          cur: p.key === cur,
        };
      });
    }
    // 任务列表按页面分流(视频页只列视频任务, 图片页只列图片任务)
    function rbTaskKind(row) {
      try {
        const p = JSON.parse(row.params || '{}') || {};
        const key = String(p.rb_preset || '');
        const hit = (state.rb.canvas.presets || []).find(x => x.key === key);
        // 认不出来的老任务一律算视频 → 任务不会凭空消失
        return hit ? (hit.kind || 'video') : 'video';
      } catch (e) { return 'video'; }
    }
    // 2026-12-22: 这条任务属于哪个平台(老任务没有 rb_platform → 算国内版)
    function rbTaskPlatform(row) {
      try {
        const p = JSON.parse(row.params || '{}') || {};
        return String(p.rb_platform || 'rh_cn');
      } catch (e) { return 'rh_cn'; }
    }
    function rbFormTasks() {
      const kind = rbPageKind();
      const plat = rbFormPlatform();
      let list = state.rbTasks || [];
      if (kind) list = list.filter(t => rbTaskKind(t) === kind);
      // 国际版页面只看国际版任务, 国内版页面只看国内版任务
      return list.filter(t => rbTaskPlatform(t) === plat);
    }
    function rbQualities() {
      const p = rbPreset();
      return (p && p.qualities) || [];
    }
    function rbFormPresetName() {
      const p = rbPreset();
      return (p && p.name) || 'H3';
    }
    // ── 账号治理(2026-12-18) ───────────────────────────────────────
    // 任务用了哪个号: 发起时选的号写在 params.rb_account; 自动选的号由引擎
    // 跑起来后回写(rb_account_used), 两个都读。
    function rbTaskAccount(row) {
      try {
        let p = row.params;
        if (typeof p === 'string') p = JSON.parse(p || '{}');
        if (!p || typeof p !== 'object') p = {};
        return String(p.rb_account_used || p.rb_account || '');
      } catch (e) { return ''; }
    }
    // 能选的号(健康 + 没封号 + 今日没超次数)
    function rbUsableAccounts() {
      return (state.rb.accounts || []).filter(a => {
        if (a.banned) return false;
        if (a.status === 'disabled' || a.status === 'banned') return false;
        if (a.health && a.health !== 'ok') return false;
        const lim = Number(a.daily_limit || 0);
        const used = Number(a.today_used || 0);
        if (lim > 0 && used >= lim) return false;
        return true;
      });
    }
    // 下拉里显示「今日已用 x/上限」
    function rbAccUsageText(a) {
      const lim = Number(a.daily_limit || 0);
      const used = Number(a.today_used || 0);
      if (lim > 0) return (' (' + used + '/' + lim + ')');
      return ' (今日 ' + used + ')';
    }
    function rbAccDailyText(a) {
      const lim = Number(a.daily_limit || 0);
      const used = Number(a.today_used || 0);
      if (a.banned) return '已封号';
      // 2026-12-23: 计数口径改成「跑成功才算 1 条」(失败不计数), 文案跟着改成「条」
      if (lim > 0) return '已跑 ' + used + '/' + lim + ' 条';
      return '已跑 ' + used + ' 条(不限)';
    }
    // ── 每日上限的编辑交互(2026-12-23) ──
    //   以前那个格子是一个裸数字框(没标签、没说明、没保存按钮)→ 客户完全不知道
    //   那是什么、怎么改、改完要不要点哪里。现在: 点「改上限」→ 填数 → 「保存」。
    function rbAccLimitEditing(a) { return !!state.rb.limitEdit[a.account_name]; }
    function rbAccLimitDraft(a) {
      const k = a.account_name;
      const v = state.rb.limitDraft[k];
      if (v !== undefined && v !== null && v !== '') return v;
      return String(a.daily_limit === 0 ? 0 : (a.daily_limit || 8));
    }
    function rbAccLimitEdit(a) {
      state.rb.limitEdit[a.account_name] = true;
      state.rb.limitDraft[a.account_name] = String(a.daily_limit === 0 ? 0 : (a.daily_limit || 8));
    }
    function rbAccLimitDraftSet(a, v) { state.rb.limitDraft[a.account_name] = v; }
    function rbAccLimitCancel(a) {
      delete state.rb.limitEdit[a.account_name];
      delete state.rb.limitDraft[a.account_name];
    }
    async function rbSetAccLimit(a, val) {
      const lim = Number(val);
      if (!isFinite(lim) || lim < 0 || lim > 999) {
        toast('每日次数要填 0~999 的数字', 'warn');
        loadRbAccounts();
        return;
      }
      const r = await callApi('rb_account_limit', a.platform || 'rh_cn', a.account_name, lim);
      if (r && r.ok) {
        toast('账号 ' + a.account_name + ' 每天最多 ' + (lim === 0 ? '不限' : (lim + ' 条')) + ' · 已保存', 'success');
        loadRbAccounts();
      } else {
        toast((r && r.msg) || '设置失败', 'error');
        loadRbAccounts();
      }
    }
    async function rbAccLimitSave(a) {
      const raw = String(rbAccLimitDraft(a)).trim();
      if (!/^[0-9]+$/.test(raw)) {
        toast('请填 0~999 的整数(0 = 不限)', 'warn');
        return;
      }
      const lim = Number(raw);
      if (!isFinite(lim) || lim < 0 || lim > 999) {
        toast('请填 0~999 的整数(0 = 不限)', 'warn');
        return;
      }
      await rbSetAccLimit(a, lim);
      rbAccLimitCancel(a);
    }

    function rbTaskPreset(row) {
      try {
        const p = JSON.parse(row.params || '{}') || {};
        const key = String(p.rb_preset || '');
        const hit = (state.rb.canvas.presets || []).find(x => x.key === key);
        const nm = hit ? (hit.label || hit.name) : (key || '—');
        const tier = String(p.resolution || '');
        return tier ? (nm + ' · ' + tier) : nm;
      } catch (e) { return '—'; }
    }

    async function rbFormPickImages() {
      const f = state.rb.form;
      const cap = rbFormMaxImages();
      if (!cap) return toast('这个档位不需要参考图', 'warn');
      if (f.refImages.length >= cap) return toast('参考图最多 ' + cap + ' 张', 'warn');
      const r = await callApi('pick_ref_images', true);
      const items = (r && r.ok && r.data && r.data.items) || [];
      for (const it of items) {
        if (f.refImages.length >= cap) break;
        f.refImages.push({ path: it.path, name: it.name, url: '' });
      }
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
    }
    async function rbFormPickVideos() {
      const f = state.rb.form;
      const cap = rbFormMaxVideos();
      if (!cap) return toast('这个档位不支持参考视频', 'warn');
      if (f.refVideos.length >= cap) return toast('参考视频最多 ' + cap + ' 段', 'warn');
      const r = await callApi('pick_h3_media', 'video');
      const items = (r && r.ok && r.data && r.data.items) || [];
      for (const it of items) {
        if (f.refVideos.length >= cap) break;
        f.refVideos.push({ path: it.path, name: it.name, url: '' });
      }
    }
    async function rbFormPickAudios() {
      const f = state.rb.form;
      const cap = rbFormMaxAudios();
      if (!cap) return toast('这个档位不支持参考音频', 'warn');
      if (f.refAudios.length >= cap) return toast('参考音频最多 ' + cap + ' 段', 'warn');
      const r = await callApi('pick_h3_media', 'audio');
      const items = (r && r.ok && r.data && r.data.items) || [];
      for (const it of items) {
        if (f.refAudios.length >= cap) break;
        f.refAudios.push({ path: it.path, name: it.name, url: '' });
      }
    }

    // RB 删素材: 提示词里的 <Picture N>/<Video N>/<Audio N> 跟着重排
    // (被删那一项的引用直接去掉, 后面的编号全部 -1 —— 跟其它菜单的 @图片N 重排同款)
    function rbPromptRenumber(kind, removedIdx) {
      const tag = RB_TAG_CN[kind];
      if (!tag) return;
      const n = removedIdx + 1;
      const f = state.rb.form;
      const re = new RegExp('<' + tag + '\\s+(\\d+)\\s*>', 'gi');
      f.prompt = String(f.prompt || '').replace(re, (m, num) => {
        const v = parseInt(num, 10);
        if (v === n) return '';                       // 被删的那一项
        if (v > n) return '<' + tag + ' ' + (v - 1) + '>';
        return m;
      });
      // 中文写法 @图片N —— 客户手敲的那套, 删素材后同样要重排
      // (不重排 → 留下悬空编号 → 引擎报「引用了 @图片2 但这次只接了 1 张」)
      const cn = { image: '图片', video: '视频', audio: '音频' }[kind];
      const reCn = new RegExp('@' + cn + '(\\d+)', 'g');
      f.prompt = f.prompt.replace(reCn, (m, num) => {
        const v = parseInt(num, 10);
        if (v === n) return '';
        if (v > n) return '@' + cn + (v - 1);
        return m;
      });
      // 去掉删除后留下的多余空格(这段要原样发给模型)
      f.prompt = f.prompt.replace(/[ \t]{2,}/g, ' ').replace(/ +([,.;，。])/g, '$1');
    }
    function rbFormRemoveAsset(kind, idx) {
      const f = state.rb.form;
      const arr = kind === 'image' ? f.refImages : (kind === 'video' ? f.refVideos : f.refAudios);
      if (!arr || idx < 0 || idx >= arr.length) return;
      arr.splice(idx, 1);
      rbPromptRenumber(kind, idx);
    }
    // 提交前校验: 提示词引用了不存在的编号直接拦下(厂商同款, 别白跑一次)
    function rbPromptRefCheck() {
      const f = state.rb.form;
      const s = String(f.prompt || '');
      const counts = {
        Picture: (f.refImages || []).length,
        Video: (f.refVideos || []).length,
        Audio: (f.refAudios || []).length,
      };
      // ★ 两套写法都要校:
      //   ① 标准写法 <Picture 1>/<Video 1>/<Audio 1>(RB 页面口径)
      //   ② 中文写法 @图片1/@视频1/@音频1(客户手敲 / 从别的菜单拷过来的)
      // 以前只校 ① → 客户写 @图片2 但只接了 1 张图 → 页面放行 → 引擎才炸(客户任务 #34)
      const cnName = { Picture: '图片', Video: '视频', Audio: '音频' };
      const bad = (raw, tag, v, count) => '提示词引用了 ' + raw + '(第 ' + v + ' 个), 但这次只接了 '
        + count + ' 个' + (RB_TAG_LABEL[tag] || '素材') + ' —— 请改编号或补素材。';
      for (const tag of Object.keys(counts)) {
        const re = new RegExp('<' + tag + '\\s+(\\d+)\\s*>', 'gi');
        let m;
        while ((m = re.exec(s))) {
          const v = parseInt(m[1], 10);
          if (v < 1 || v > counts[tag]) {
            return bad(m[0], tag, v, counts[tag]);
          }
        }
        const reCn = new RegExp('@' + cnName[tag] + '(\\d+)', 'g');
        while ((m = reCn.exec(s))) {
          const v = parseInt(m[1], 10);
          if (v < 1 || v > counts[tag]) {
            return bad(m[0], tag, v, counts[tag]);
          }
        }
      }
      return '';
    }
    // 六段式模板(素材编号按本表单的素材顺序)
    // 2026-12-24(第四十六批): 档位自带模板时(数字口播 / 视频带货)按档位的写法来 ——
    //   模板与写法都在服务端 PRESETS 里(挂在工作流图的 t15_meta 上), presets() 下发,
    //   客户端照它拼 → 客户端与服务端永远同一份文案。
    //   没有模板的档位走下面那套通用写法(行为完全不变)。
    // 画幅下拉的回调(2026-12-24): 记下「客户自己选过」→ 换档位时不覆盖
    function rbFormPickRatio(v) {
      const f = state.rb.form;
      f.ratio = v;
      f.ratioUserSet = true;
    }

    // ── 第四十七批(2026-12-24): 结构化脚本 → 台词(精准口播 / 带货) ──
    // 视频自带 TTS, 燃料是提示词里的 <d> 台词 —— 没有台词, 模型就自己随便说。
    // 稿子按档位 t15_meta.script_rules 在**本地**拼(不调豆包、不花钱、秒出、可预期)。
    function rbFormScriptFields() {
      const p = rbPreset() || {};
      return p.script_fields || [];
    }
    function rbFormHasScript() { return rbFormScriptFields().length > 0; }
    function rbFormScriptRules() {
      const p = rbPreset() || {};
      return p.script_rules || {};
    }
    function rbScriptTextLines(text) {
      return String(text || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    }
    function rbScriptVals() {
      const f = state.rb.form;
      return Object.assign({}, f.script || {});
    }
    // 语气 → 音色: 把档位 voice 里默认音色那一整段换成选中的
    //   (年龄/性别/是否在画面里不动 —— 换了会变人, 就不是同一条视频了)
    function rbScriptVoice() {
      const p = rbPreset() || {};
      const rules = rbFormScriptRules();
      const voice = String(p.voice || '');
      if (!voice) return '';
      const map = rules.tone_map || {};
      const keys = Object.keys(map);
      if (!keys.length) return voice;
      const tone = String(rbScriptVals().tone || '');
      const want = tone ? String(map[tone] || '') : '';
      const def = String(map[keys[0]] || '');
      if (!want || !def || want === def) return voice;
      return voice.split(def).join(want);
    }
    // 每句台词的字数预算(总预算 = 时长 × chars_per_sec, 按 share 分)
    // 第五十一批: 再压一道「一句一行」的上限 —— 台词一行放不下,
    //   模型烧出来的字幕也会挤成两行(最容易画糊)。上限取档位字幕样式的 max_chars_per_line。
    function rbScriptBudget() {
      const rules = rbFormScriptRules();
      const cps = Number(rules.chars_per_sec || 4.5);
      const dur = Number(state.rb.form.duration) || 15;
      const total = Math.round(cps * dur);
      const st = (rbPreset() || {}).subtitle_style || {};
      const cap = Number(st.max_chars_per_line || 0);
      return (rules.lines || []).map(l => {
        let b = Math.max(1, Math.round(total * Number(l.share || 0)));
        if (cap > 0 && b > cap) b = cap;
        return b;
      });
    }
    // 必填项还差什么
    function rbScriptMissing() {
      const vals = state.rb.form.script || {};
      const miss = [];
      rbFormScriptFields().forEach(fd => {
        if (!fd.required) return;
        if (!String(vals[fd.key] || '').trim()) miss.push(fd.label || fd.key);
      });
      return miss;
    }
    // 本地规则拼稿子: 结构化字段 → 三句台词
    function rbScriptBuild() {
      const rules = rbFormScriptRules();
      const defs = rules.lines || [];
      if (!defs.length) return [];
      const miss = rbScriptMissing();
      if (miss.length) {
        toast('还差「' + miss.join('」「') + '」, 填完再生成台词', 'warn');
        return null;
      }
      const vals = rbScriptVals();
      const fb = rules.fallback || {};
      const budget = rbScriptBudget();
      const pts = rbScriptTextLines(vals.points);
      const point = (i) => (pts[i] || fb['point' + (i + 1)] || '');
      // 取值优先级: 客户填的 > 规则算出来的 > fallback
      const ctx = Object.assign({}, fb);
      Object.keys(vals).forEach(k => {
        const v = String(vals[k] === undefined || vals[k] === null ? '' : vals[k]).trim();
        if (v) ctx[k] = v;
      });
      // 价格句: 有价格才插价格, 优惠跟在后面
      if (ctx.price) ctx.price_line = String(rules.price_tpl || '').replace(/\{price\}/g, ctx.price);
      else ctx.price_line = fb.price_line || '';
      if (ctx.offer) ctx.price_line = (ctx.price_line ? ctx.price_line + ', ' : '') + ctx.offer;
      const out = [];
      defs.forEach((ld, i) => {
        let s = String(ld.tpl || '');
        s = s.replace(/\{point(\d+)\}/g, (m, n) => point(Number(n) - 1));
        s = s.replace(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g,
                     (m, k) => (ctx[k] === undefined ? '' : String(ctx[k])));
        s = s.replace(/\s+/g, ' ').trim();
        s = s.replace(/^[\s,，、;；]+/, '').replace(/[\s,，、;；]+$/g, '');
        if (!s) s = fb['point' + (i + 1)] || '';
        // 一句台词一个句末标点
        if (!/[。！？!?]$/.test(s)) s += '。';
        const b = budget[i] || 0;
        out.push({
          key: ld.key || ('line' + (i + 1)),
          label: ld.label || ('第 ' + (i + 1) + ' 句'),
          text: s,
          budget: b,
          chars: s.length,
          over: b > 0 && s.length > b,
        });
      });
      state.rb.form.lines = out;
      state.rb.form.scriptDirty = true;
      return out;
    }
    // 按预算收紧超字的台词(在最近的标点处断)
    function rbScriptTrim() {
      const lines = state.rb.form.lines || [];
      let n = 0;
      lines.forEach(l => {
        if (!l.over || l.budget <= 0) return;
        const b = l.budget;
        let s = l.text.slice(0, b);
        const cut = Math.max(s.lastIndexOf(','), s.lastIndexOf('，'), s.lastIndexOf(' '));
        if (cut >= Math.floor(b * 0.5)) s = s.slice(0, cut);
        s = s.replace(/[\s,，、;；]+$/g, '');
        // 还要补句末标点 → 先给它留一个字, 免得补完又超预算
        if (!/[。！？!?]$/.test(s) && s.length >= b) s = s.slice(0, b - 1);
        if (!/[。！？!?]$/.test(s)) s += '。';
        l.text = s;
        l.chars = s.length;
        l.over = l.chars > l.budget;
        n++;
      });
      if (n) state.rb.form.scriptDirty = true;
      return n;
    }
    // 切点: 按台词**实测字数**累计(第五十一批)
    //   以前按 share 固定比例切 → 台词短的那句念完了画面还空着,
    //   字幕悬在半空 = "字幕不稳定"的头号来源。现在每镜长度正比于它那句台词。
    function rbScriptCuts() {
      const rules = rbFormScriptRules();
      const cps = Number(rules.chars_per_sec || 4.5);
      const dur = Number(state.rb.form.duration) || 15;
      const defs = rules.lines || [];
      const lines = state.rb.form.lines || [];
      const out = [];
      let acc = 0;
      for (let i = 0; i < defs.length - 1; i++) {
        const l = lines[i] || null;
        const chars = l ? Number(l.chars || String(l.text || '').length || 0) : 0;
        acc += chars;
        let ms = Math.round(acc / cps * 1000);
        if (ms < 800) ms = 800;            // 一个镜头至少 0.8 秒
        if (ms >= dur * 1000) ms = dur * 1000 - 1;
        out.push(ms);
      }
      return out;
    }
    // 毫秒 → "05.100"(模板里写成 At 00:{t1})
    function rbScriptTimeStr(ms) {
      const v = Math.max(0, Math.round(Number(ms) || 0));
      return String(Math.floor(v / 1000)).padStart(2, '0') + '.'
        + String(v % 1000).padStart(3, '0');
    }
    function rbScriptCutsText() {
      const cuts = rbScriptCuts();
      if (!cuts.length) return '';
      return '切点 ' + cuts.map(c => '00:' + rbScriptTimeStr(c)).join(' · ');
    }
    // 台词实需时长(秒): 总字数 ÷ 每秒字数 + 0.3 秒尾巴
    function rbScriptNeedSec() {
      const rules = rbFormScriptRules();
      const cps = Number(rules.chars_per_sec || 4.5);
      const lines = state.rb.form.lines || [];
      let chars = 0;
      lines.forEach(l => { chars += Number(l.chars || String(l.text || '').length || 0); });
      if (!chars) return 0;
      return chars / cps + 0.3;
    }
    // 时长贴着台词走(第五十一批): 台词只够 N 秒就别按更长的时长出片
    //   —— 念完了画面还空着, 字幕就悬在半空。客户选得比台词还短时尊重客户(有超预算提示)。
    function rbScriptFitDuration() {
      const f = state.rb.form;
      const opts = rbFormDurations();
      if (!opts.length) return Number(f.duration) || 15;
      const need = rbScriptNeedSec();
      const cur = Number(f.duration) || opts[opts.length - 1];
      if (!need) return cur;
      const fit = opts.filter(s => s >= need).shift() || opts[opts.length - 1];
      if (cur > fit) f.duration = fit;
      return fit;
    }
    // 字幕文案(工作流内烧录, 第五十一批): 官方写法 ——
    //   画面里真出现的文字用**双引号包住、原文照抄**, 逐镜给一句: 只出一行、贴下三分之一。
    //   不再另开一段「字幕要求」(官方没有这个语法, 字体/字号/行数这类元指令只是噪声)。
    function rbFormSubtitleLine(idx) {
      const st = (rbPreset() || {}).subtitle_style || {};
      if (!rbFormSubtitleOn()) return '';
      const tpl = String(st.text_on || '');
      if (!tpl) return '';
      const lines = state.rb.form.lines || [];
      const l = lines[(Number(idx) || 1) - 1];
      if (!l) return '';
      let text = String(l.text || '').trim();
      text = text.replace(/[。！？!?]+$/g, '').trim();
      if (!text) return '';
      text = text.replace(/[“”"]/g, "'");   // 双引号会破坏包裹
      return tpl.replace(/\{text\}/g, text);
    }
    // 客户改脚本字段
    function rbScriptSet(key, val) {
      const f = state.rb.form;
      f.script = f.script || {};
      f.script[key] = val;
      f.scriptDirty = true;
    }

    // ── 第四十八批(2026-12-24): 字段模板 + 字幕开关 + 提示词模板库 ──
    // 客户不会写 → 给模板; 模板填进去还能接着改(输入框一直在下面)。
    function rbScriptTplOptions(fd) {
      const list = [{ value: '', label: fd.tpl_ph || '选个模板填进去(可再改)' }];
      (fd.templates || []).forEach(t => list.push({ value: String(t), label: String(t) }));
      list.push({ value: '__custom__', label: '自己填写(清空这一项)' });
      return list;
    }
    // 下拉当前选中项: 只有值正好是某个模板时才选中它(客户改过 → 显示空, 让他重选)
    function rbScriptTplCurrent(fd) {
      const v = String((state.rb.form.script || {})[fd.key] || '');
      if ((fd.templates || []).indexOf(v) >= 0) return v;
      return '';
    }
    function rbScriptTplPick(fd, val) {
      const f = state.rb.form;
      f.script = f.script || {};
      const v = String(val || '');
      if (v === '__custom__') f.script[fd.key] = '';
      else if (v) f.script[fd.key] = v;
      f.scriptDirty = true;
    }
    // 换档位时: 只留新档位也有的字段, 缺的用档位自己的默认值
    function rbScriptSyncFields() {
      const f = state.rb.form;
      const keep = {};
      rbFormScriptFields().forEach(fd => {
        const v = String((f.script || {})[fd.key] || '');
        if (v) keep[fd.key] = v;
      });
      rbFormScriptFields().forEach(fd => {
        if (!keep[fd.key] && fd.default) keep[fd.key] = String(fd.default);
      });
      f.script = keep;
    }
    // ── 提示词模板库(整段模板, 客户挑一套) ──
    function rbFormPromptTpls() {
      const p = rbPreset() || {};
      return p.prompt_templates || [];
    }
    function rbFormPromptTplOptions() {
      const list = [{ value: '', label: '默认模板' }];
      rbFormPromptTpls().forEach(t => {
        list.push({ value: String(t.id || t.label || ''), label: String(t.label || t.id || '') });
      });
      return list;
    }
    // 当前选中的那套提示词模板(没选 → null, 用档位自带那套)
    function rbFormPromptTpl() {
      const id = String(state.rb.form.promptTpl || '');
      if (!id) return null;
      return rbFormPromptTpls().find(t => String(t.id || t.label || '') === id) || null;
    }
    function rbPromptTplPick(v) {
      const f = state.rb.form;
      f.promptTpl = String(v || '');
      f.scriptDirty = true;      // 换了模板 → 提示词里的内容过期, 要重新生成
    }
    // ── 字幕开关(默认开; 字幕要求写进提示词) ──
    function rbFormSubtitleDefault() {
      const st = (rbPreset() || {}).subtitle_style || {};
      return st.enabled === false ? false : true;
    }
    function rbFormSubtitleOn() {
      const f = state.rb.form;
      if (f.subtitle === undefined || f.subtitle === null) return rbFormSubtitleDefault();
      return !!f.subtitle;
    }
    function rbFormSubtitleToggle() {
      const f = state.rb.form;
      f.subtitle = !rbFormSubtitleOn();
      f.scriptDirty = true;      // 字幕变了 → 提示词里的字幕要求过期
    }
    function rbFormSubtitleText() {
      // 第五十一批: 字幕改成**逐镜内联**(见 rbFormSubtitleLine)——
      //   这里不再输出一整段「字幕要求」, 提示词里也不该出现「字幕」两个字以外的元指令。
      return '';
    }
    // 台词有没有超预算
    function rbScriptOver() {
      return (state.rb.form.lines || []).some(l => l.over);
    }
    // 提示词里有没有台词(没有 → 模型会自己随便说)
    function rbScriptPromptHasLines() {
      return /<d>\[/.test(String(state.rb.form.prompt || ''));
    }
    // 模板按钮文案(台词化档位写「生成台词并套用模板」)
    function rbFormTemplateBtnText() {
      return rbFormHasScript() ? '生成台词并套用模板' : '套用六段式模板';
    }
    function rbFormTemplate() {
      const f = state.rb.form;
      const p = rbPreset() || {};
      const pics = f.refImages || [];
      const vids = f.refVideos || [];
      const auds = f.refAudios || [];
      const subjects = [];
      const retention = [];
      const subLines = p.subject_lines || [];
      const retLines = p.retention_lines || [];
      pics.forEach((a, i) => {
        const n = i + 1;
        const tag = '<Picture ' + n + '>';
        const sl = subLines.length ? (subLines[i] || subLines[subLines.length - 1]) : '';
        const rl = retLines.length ? (retLines[i] || retLines[retLines.length - 1]) : '';
        subjects.push(sl
          ? sl.replace(/\{n\}/g, String(n)).replace(/\{tag\}/g, tag)
          : '<Subject ' + n + '> 是 ' + tag + ' 里的主体'
            + '(脸部、发型、服装、体型、配色都按这张图来, 不要重新设计)。');
        retention.push(rl
          ? rl.replace(/\{n\}/g, String(n)).replace(/\{tag\}/g, tag)
          : '<Subject ' + n + '>: fully_preserved。'
            + '保持身份、造型与配色, 允许自然表情、肢体动作与物理合理的衣料运动。');
      });
      vids.forEach((a, i) => {
        subjects.push('<Video ' + (i + 1) + '> 是参考视频 ' + (i + 1) + '(只参考它的动作与节奏)。');
        retention.push('<Video ' + (i + 1) + '>: 动作与节奏参考它, 画面按上面的主体走。');
      });
      auds.forEach((a, i) => {
        // 档位给了音频写法(口播/带货要强调口型跟配音对齐)就用档位的, 没给用通用写法。
        // 服务端那行写的是 <Audio 1>, 这里按实际序号改掉。
        const as = p.audio_line_subject || '';
        const ar = p.audio_line_retention || '';
        const atag = '<Audio ' + (i + 1) + '>';
        subjects.push(as
          ? as.replace(/\{n\}/g, String(i + 1)).replace(/<Audio 1>/g, atag)
          : '<Audio ' + (i + 1) + '> 是参考音频 ' + (i + 1) + '(按它的情绪与节奏走)。');
        retention.push(ar
          ? ar.replace(/\{n\}/g, String(i + 1)).replace(/<Audio 1>/g, atag)
          : '<Audio ' + (i + 1) + '>: 情绪与节奏参考它。');
      });
      let dur = Number(f.duration) || 15;
      const cut1 = Math.max(2, Math.round(dur / 3));
      const cut2 = Math.max(cut1 + 1, Math.round(dur * 2 / 3));
      const ratioTxt = (f.ratio || '').indexOf('9:16') === 0 ? '竖屏' : '横屏';
      // 档位自带模板 → 按模板拼(占位符 {subjects} {retention} {dur} {ratio} {c1} {c2})
      // 档位自带模板 → 按模板拼(占位符统一走一张表替换)
      // 第四十八批: 客户可以在提示词模板库里挑一套(没挑就用档位默认那套)
      const tplSrc = (rbFormPromptTpl() || {}).tpl || p.prompt_template;
      if (tplSrc) {
        const map = {};
        map.subjects = subjects.join('\n');
        map.retention = retention.join('\n');
        map.dur = String(dur);
        map.dur2 = dur.toFixed(2);       // FL2VA 的图片对齐行要两位小数
        map.ratio = ratioTxt;
        map.c1 = String(cut1);
        map.c2 = String(cut2);
        // 第四十七批: 台词化档位 —— 先本地拼稿子, 再把台词/音色/切点填进模板
        if (rbFormHasScript()) {
          let lines = rbScriptBuild();
          if (!lines) return;            // 必填项没填 → 已经提示过了, 别覆盖已有提示词
          // 第五十一批: 时长贴着台词走(台词只够 N 秒就别按更长的时长出片)
          const durBefore = Number(f.duration) || 0;
          dur = rbScriptFitDuration();
          if (dur !== durBefore) {
            // 时长变了 → 每句的字数预算也变了 → 重算一次(台词文本不变, 只是预算/超预算标记刷新)
            lines = rbScriptBuild() || lines;
          }
          map.dur = String(dur);
          map.dur2 = dur.toFixed(2);
          map.voice = rbScriptVoice();
          lines.forEach(l => { map[l.key] = l.text; });
          rbScriptCuts().forEach((ms, i) => { map['t' + (i + 1)] = rbScriptTimeStr(ms); });
          // 第四十八批: 脚本字段的值也能当占位符用(带货的 {goods_hand} 等)
          const svals = rbScriptVals();
          rbFormScriptFields().forEach(fd => {
            const v = String(svals[fd.key] || '').trim();
            if (!v) return;
            if (fd.value_map && fd.value_map[v] !== undefined) map[fd.key] = String(fd.value_map[v]);
            else map[fd.key] = v;
            if (fd.phrase_map && fd.phrase_map[v]) {
              const ph = fd.phrase_map[v] || {};
              Object.keys(ph).forEach(k => { map[k] = String(ph[k]); });
            }
          });
          // 第五十一批: 字幕逐镜内联 —— 台词念到哪, 画面里就烧哪一行(一次只出一行)
          lines.forEach((l, i) => { map['sub' + (i + 1)] = rbFormSubtitleLine(i + 1); });
        }
        f.prompt = String(tplSrc).replace(
          /\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g,
          (m, k) => (map[k] === undefined ? '' : String(map[k])));
        // 占位符空掉会留下多余空格 → 收一收(模型对连续空格敏感)
        f.prompt = f.prompt.replace(/[ \t]{2,}/g, ' ').replace(/[ \t]+$/gm, '');
        // 字幕关掉 → 把「字幕要求」那一段整个去掉(老模板兼容)
        if (!rbFormSubtitleOn()) {
          f.prompt = f.prompt.replace(/[ \t]*subtitle_requirements:[ \t]*\n?/gi, '').trim();
        }
        state.rb.form.scriptDirty = false;
        return;
      }
      f.prompt = [
        'subject_definitions:',
        subjects.length ? subjects.join('\n') : '<Subject 1> 是画面里的主角。',
        '',
        'summary:',
        '[reference generation] 一段 ' + dur + ' 秒、' + ratioTxt + ' 的电影感短片: 说清谁、在哪、做什么、什么情绪。',
        '',
        'retention_analysis:',
        retention.length ? retention.join('\n') : '<Subject 1>: fully_preserved。',
        '',
        'detailed_description:',
        '[Shot 1] 0-' + cut1 + ' 秒: 景别 + 机位 + 主体动作 + 情绪 + 光线。',
        '[Shot 2] ' + cut1 + '-' + cut2 + ' 秒: 动作推进, 情绪变化, 镜头怎么跟。',
        '[Shot 3] ' + cut2 + '-' + dur + ' 秒: 收尾, 情绪落点, 画面怎么停。',
        '',
        'overall_soundscape:',
        '环境声与画面里的动静(脚步、风、远处人声、器物声)。',
        '',
        'non_diegetic_music:',
        '无背景音乐。',
      ].join('\n');
    }

    // 智能写提示词(豆包六段式; 带参考图 → 豆包看得到)
    async function rbFormSmartPrompt() {
      const f = state.rb.form;
      if (!state.accounts.length) return toast('先在「豆包账号」里登录一个号, 豆包才能替你写提示词', 'warn');
      if (f.smarting) return;
      if (Number(f.smartTask || 0)) return toast('豆包还在写, 等它写完再提交', 'warn');
      const params = {
        seconds: Number(f.duration) || 15,
        preset_label: rbFormPresetName(),
        mats: { image: f.refImages.length, video: f.refVideos.length, audio: f.refAudios.length },
        shot_prompt: String(f.prompt || ''),
        ref_images: f.refImages.map(x => x.path),
      };
      f.smarting = true;
      try {
        const r = await callApi('task_add', 'ai_rb_director',
                                String(f.prompt || '').trim() || '按这些参考素材写一条短片', '', params, 0);
        if (!r || !r.ok) return toast((r && r.msg) || '提交失败', 'error');
        const tid = Number((r.data && r.data.id) || 0);
        if (tid) {
          f.smartTask = tid;
          toast('豆包在写六段式提示词, 跑完自动填回', 'info');
        }
      } finally {
        f.smarting = false;
      }
    }

    // ── RB 提示词工具(2026-12-19 从视频专区-H3 搬来) ──
    // 本单实际有的素材(RB 用 <Picture N>/<Video N>/<Audio N>)
    function rbMats() {
      const f = state.rb.form;
      return {
        image: (f.refImages || []).length,
        video: (f.refVideos || []).length,
        audio: (f.refAudios || []).length,
      };
    }
    // 本地拆六段式(本地秒出): 拆成 H3 六段式, 素材编号转标准写法
    function rbPromptFix() {
      const f = state.rb.form;
      if (!String(f.prompt || '').trim()) return toast('先写点画面描述', 'warn');
      const counts = rbMats();
      const sec = Number(f.duration) || 15;
      const r = xcdhOptimize(String(f.prompt || ''), counts);
      const fixes = r.fixes.slice();
      let after = r.text;
      if (!xcdhIsSix(after)) {
        after = xcdhSixSection(after, counts, sec);
        fixes.unshift('按 MiniMax H3 官方六段式重排了提示词(subject_definitions / summary / '
          + 'retention_analysis / detailed_description / overall_soundscape / non_diegetic_music)');
      }
      after = rbPromptToStandard(after);
      f.prompt = after;
      const bad = xcdhLint(after, counts, sec).filter(x => x.lv === 'bad');
      toast('已按 MiniMax H3 六段式重排' + (fixes.length ? '(' + fixes.length + ' 处调整)' : '')
        + (bad.length ? ', 还有 ' + bad.length + ' 处不合规范' : ''),
        bad.length ? 'warn' : 'success');
    }
    // 豆包改写成片级: 跟视频专区-H3 同一套后端任务, 只是素材编号用标准写法
    async function rbPromptOptRun() {
      const f = state.rb.form;
      if (!String(f.prompt || '').trim()) {
        return toast('先写点画面描述, 豆包才知道要优化什么', 'warn');
      }
      if (!state.accounts.length) { state.xcdhOptDlg = { show: true }; return; }
      if (state.rb.optTaskId) return toast('上一个优化任务还在跑, 等它完成', 'info');
      const p = rbPreset() || {};
      const params = {
        preset: f.preset || '',
        preset_label: p.label || p.name || '',
        seconds: Number(f.duration) || 15,
        mode: 'opt',
        mats: rbMats(),
        style: state.xcdhStyle || '',
        ref_style: 'std',     // ← 素材编号用 <Picture N>/<Video N>/<Audio N>
      };
      state.rb.optBusy = true;
      state.xcdhOptOverlayHide = false;
      try {
        const r = await callApi('task_add', 'ai_xcdh_opt', f.prompt, '', params, 0);
        if (!r.ok) { toast(r.msg || '提交失败', 'error'); return; }
        state.rb.optTaskId = (r.data && r.data.id) || 0;
        toast('已交给豆包优化提示词(按 H3 六段式 + 标准素材标签), 跑完自动填回', 'info');
      } finally { state.rb.optBusy = false; }
    }
    // 豆包细化画面: 意思不动, 只把画面详细化
    async function rbPromptPolishRun() {
      const f = state.rb.form;
      if (!String(f.prompt || '').trim()) {
        return toast('先写点画面描述, 豆包才知道要润色什么', 'warn');
      }
      if (!state.accounts.length) { state.xcdhOptDlg = { show: true }; return; }
      if (state.rb.polishTaskId) return toast('上一个润色任务还在跑, 等它完成', 'info');
      const p = rbPreset() || {};
      const params = {
        preset: f.preset || '',
        preset_label: p.label || p.name || '',
        seconds: Number(f.duration) || 15,
        mode: 'polish',
        mats: rbMats(),
        style: state.xcdhStyle || '',
        ref_style: 'std',
      };
      state.rb.polishBusy = true;
      state.xcdhOptOverlayHide = false;
      try {
        const r = await callApi('task_add', 'ai_xcdh_polish', f.prompt, '', params, 0);
        if (!r.ok) { toast(r.msg || '提交失败', 'error'); return; }
        state.rb.polishTaskId = (r.data && r.data.id) || 0;
        toast('已交给豆包润色提示词(详细化, 同样按 H3 六段式), 跑完自动填回', 'info');
      } finally { state.rb.polishBusy = false; }
    }
    // 豆包优化/润色结果 → 填回 RB 提示词框(素材编号兜底转标准写法)
    function rbPromptOptDone(task) {
      const j = resultOf(task || {});
      const sec = Number(state.rb.form.duration) || 15;
      state.rb.optTaskId = 0;
      let t = rbPromptToStandard(xcdhCleanReply(j.text || ''));
      if (!t) { toast('豆包没返回内容, 可以在任务列表里看看', 'warn'); return; }
      if (xcdhLint(t, rbMats(), sec).some(x => x.fix)) {
        t = rbPromptToStandard(xcdhLintFix(t));
      }
      state.rb.form.prompt = t;
      const bad = xcdhLint(t, rbMats(), sec).filter(x => x.lv === 'bad');
      toast('豆包优化完成并已填回提示词框'
        + (bad.length ? ', 还有 ' + bad.length + ' 处不合规范' : ''),
        bad.length ? 'warn' : 'success');
    }
    function rbPromptPolishDone(task) {
      const j = resultOf(task || {});
      const sec = Number(state.rb.form.duration) || 15;
      state.rb.polishTaskId = 0;
      let t = rbPromptToStandard(xcdhCleanReply(j.text || ''));
      if (!t) { toast('豆包没返回内容, 可以在任务列表里看看', 'warn'); return; }
      if (xcdhLint(t, rbMats(), sec).some(x => x.fix)) {
        t = rbPromptToStandard(xcdhLintFix(t));
      }
      state.rb.form.prompt = t;
      const bad = xcdhLint(t, rbMats(), sec).filter(x => x.lv === 'bad');
      toast('豆包润色完成并已填回提示词框'
        + (bad.length ? ', 还有 ' + bad.length + ' 处不合规范' : ''),
        bad.length ? 'warn' : 'success');
    }
    // 提示词体检(RB): 复用视频专区-H3 的体检器, 改回 RB 提示词框
    function rbPromptLintRun() {
      const f = state.rb.form;
      const sec = Number(f.duration) || 15;
      const items = xcdhLint(String(f.prompt || ''), rbMats(), sec);
      state.xcdhLintDlg = { show: true, items: items, before: f.prompt, after: f.prompt, target: 'rb' };
    }
    // 豆包那边回的素材编号是 @图片N 那套中文写法 → RB 页面统一用 MiniMax-H3 标准写法
    function rbPromptToStandard(text) {
      let s = String(text || '');
      s = s.replace(/@图片(\d+)/g, (m, n) => '<Picture ' + n + '>');
      s = s.replace(/@视频(\d+)/g, (m, n) => '<Video ' + n + '>');
      s = s.replace(/@音频(\d+)/g, (m, n) => '<Audio ' + n + '>');
      return s;
    }
    // RB 表单「智能写提示词」回填(跟着全局 3 秒轮询走)
    async function rbFormSmartTick() {
      const f = state.rb.form;
      const tid = Number(f.smartTask || 0);
      if (!tid) return;
      const r = await callApi('task_list', 30, 0, '', '');
      const tasks = (r && r.ok && r.data && r.data.tasks) || [];
      const t = tasks.find(x => Number(x.id) === tid);
      if (!t) return;
      if (t.status === 'done' || t.status === 'success') {
        f.smartTask = 0;
        const txt = xcdhCleanReply((resultOf(t) || {}).text || '');
        if (!txt) return toast('豆包写完了, 但没取到正文', 'warn');
        f.prompt = rbPromptToStandard(txt);
        toast('豆包写好的六段式提示词已填回', 'success');
      } else if (t.status === 'failed' || t.status === 'cancelled') {
        f.smartTask = 0;
        toast('豆包写提示词失败: ' + (t.error || ''), 'error');
      }
    }
    // 每个档位的素材上限(后端 presets() 按工作流实际槽位算好)
    function rbFormMaxImages() {
      const p = rbPreset();
      return p ? Number(p.max_images || 0) : 0;
    }
    function rbFormMaxVideos() {
      const p = rbPreset();
      return p ? Number(p.max_videos || 0) : 0;
    }
    function rbFormMaxAudios() {
      const p = rbPreset();
      return p ? Number(p.max_audios || 0) : 0;
    }
    // 提示词槽: 图片超清(SeedVR2)没有提示词 → 不该逼用户写
    function rbFormHasPrompt() {
      const p = rbPreset();
      if (!p) return true;
      return p.has_prompt !== false;
    }
    // 素材说明文案(按当前档位)
    function rbFormMaterialHint() {
      const p = rbPreset();
      if (!p) return '';
      const bits = [];
      if (rbFormMaxImages() > 0) bits.push('参考图最多 ' + rbFormMaxImages() + ' 张');
      if (rbFormMaxVideos() > 0) bits.push('参考视频 ' + rbFormMaxVideos() + ' 段');
      if (rbFormMaxAudios() > 0) bits.push('参考音频 ' + rbFormMaxAudios() + ' 段');
      // 2026-12-24(第四十六批): 档位自己的素材说明(口播/带货怎么摆图、音频要不要传)
      const hint = p.material_hint || '';
      if (hint) bits.push(hint);
      if (!bits.length) return '这个档位不需要任何参考素材';
      return bits.join(' · ');
    }
    function rbFormSyncPreset() {
      // 表单的清晰度/时长要跟**选中的档位**走(每个档位规格不同:
      // 极速 720P/1080P/2K + 4~15 秒; 文戏/武戏 0.2~2.0MP + 4~15 秒;
      // 满血 0.4~2.0MP + 1~15 秒; 图片档没有时长也没有清晰度)
      const p = rbPreset();
      if (!p) return;
      const f = state.rb.form;
      // 第四十八批: 记一下换没换档位(换了才重置字幕开关/提示词模板/字段)
      const switched = state.rb.canvas.preset !== p.key;
      // 素材按当前档位的槽位上限截断(图像编辑 6 张 / 图片超清 1 张 / 视频档 9 张)
      const capI = Number(p.max_images || 0);
      const capV = Number(p.max_videos || 0);
      const capA = Number(p.max_audios || 0);
      if (f.refImages.length > capI) f.refImages = f.refImages.slice(0, capI);
      if (f.refVideos.length > capV) f.refVideos = f.refVideos.slice(0, capV);
      if (f.refAudios.length > capA) f.refAudios = f.refAudios.slice(0, capA);
      const qs = p.qualities || [];
      if ((p.kind || 'video') === 'image') {
        // 图片档: 没有时长/清晰度 → 清掉, 别把上一档的值带过去
        f.quality = '';
        f.duration = 0;
        f.refVideos = [];
        f.refAudios = [];
        state.rb.canvas.quality = '';
        state.rb.canvas.duration = 0;
        state.rb.canvas.preset = p.key;
        return;
      }
      // 2026-12-24(第四十六批): 画幅跟档位走(口播/带货 = 竖屏 9:16, 其余 16:9)。
      //   客户自己选过画幅的**不覆盖**(跟时长一个口径: 选过的保留, 没选过的跟档位)。
      if (p.default_ratio && !f.ratioUserSet) {
        f.ratio = p.default_ratio;
      }
      // 第四十七批: 语气默认取 tone_map 第一个(那就是档位自己的默认音色)
      if (rbFormHasScript()) {
        const tmap = rbFormScriptRules().tone_map || {};
        const tkeys = Object.keys(tmap);
        if (tkeys.length) {
          f.script = f.script || {};
          if (!String(f.script.tone || '')) f.script.tone = tkeys[0];
        }
      }
      // 第四十八批: 换档位 → 字段对齐(只留新档位也有的字段, 缺的用档位默认值) +
      //   字幕开关 / 提示词模板回到新档位的默认
      if (switched) {
        rbScriptSyncFields();
        f.promptTpl = '';
        f.subtitle = rbFormSubtitleDefault();
      }
      // 画质固定: 生成分辨率统一 1.0 MP(2026-12-19 用户定的口径), 页面不给客户选
      f.quality = p.default_quality || '1.0 MP';
      const ds = rbFormDurations();
      if (ds.length && ds.indexOf(Number(f.duration)) < 0) {
        f.duration = Number(p.default_duration) || ds[ds.length - 1];
      }
      if (!ds.length) f.duration = 0;
      // 画布跟着表单走(画布自己没有档位选择器)
      state.rb.canvas.preset = p.key;
      state.rb.canvas.quality = f.quality;
      state.rb.canvas.duration = f.duration;
    }
    // 提交成功后清空表单(2026-12-19): 只清"这次的内容"(提示词 + 参考素材),
    // 档位 / 画幅 / 时长 / 成片画质 / 账号 是设置, 留着省得每次重选
    function rbFormReset() {
      const f = state.rb.form;
      f.prompt = '';
      f.refImages = [];
      f.refVideos = [];
      f.refAudios = [];
      // 第四十七批: 台词也算「这次的内容」—— 清掉, 下次提交必须重新生成台词
      f.lines = [];
      // 第四十八批: 结构化字段(主题/受众/钩子/卖点…)也算「这次的内容」——
      //   不清的话第二条视频还带着上一条的主题与卖点, 客户得手动一个个删。
      f.script = {};
      const tmap = rbFormScriptRules().tone_map || {};
      const tkeys = Object.keys(tmap);
      if (tkeys.length) f.script.tone = tkeys[0];
      f.scriptDirty = true;
      // 提示词模板选择与字幕开关回到档位默认
      f.promptTpl = '';
      f.subtitle = rbFormSubtitleDefault();
    }
    // RB 任务「编辑重试」(2026-12-19): 把这条任务的提示词 + 参考素材回填到表单,
    // 客户改完再点「发起生成」发一条新的(原任务保留)
    function rbEdRetryOpen(row) {
      if (!row) return;
      let p = {};
      try { p = JSON.parse(row.params || '{}') || {}; } catch (e) { p = {}; }
      const preset = String(p.rb_preset || '');
      if (!preset) return toast('这条任务没有档位信息, 无法回填', 'warn');
      const rp = p.rb_params || {};
      const hit = (state.rb.canvas.presets || []).find(x => x.key === preset);
      const kind = hit ? (hit.kind || 'video') : 'video';
      // 视频/图片是两个菜单 → 先切到对应页面
      // 2026-12-22: 回填要切到「同平台」的对应页面(国际版任务不能切到国内版页面)
      const tplat = rbTaskPlatform(row);
      const want = (tplat === 'rh_intl')
        ? (kind === 'image' ? 'rb_intl_image' : 'rb_intl_video')
        : (kind === 'image' ? 'rb_image' : 'rb_video');
      if (state.page !== want) goPage(want);
      const f = state.rb.form;
      f.preset = preset;
      // 回填也统一口径: 老任务里可能是 @图片N 那套(豆包/别的菜单拷来的)
      f.prompt = rbPromptToStandard(String(rp.prompt || row.prompt || ''));
      if (rp.aspectRatio) f.ratio = String(rp.aspectRatio);
      f.resolution = String(p.resolution || '720P');
      if (kind !== 'image') {
        const d = Number(rp.duration || 0);
        if (d > 0) f.duration = d;
        f.quality = (hit && hit.default_quality) || '1.0 MP';
      }
      // 素材: 任务里存的是本机路径 → 回填成素材项
      const mk = (arr) => (arr || [])
        .map(x => {
          const path = String(x || '');
          const nm = path.split(/[\\/]/).pop() || path;
          return { path: path, name: nm, url: '' };
        })
        .filter(x => x.path);
      f.refImages = mk(p.ref_images);
      f.refVideos = mk(p.ref_videos);
      f.refAudios = mk(p.ref_audios);
      // 缩略图异步补上(参考图/视频有预览, 音频没有)
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      for (let i = 0; i < f.refVideos.length; i++) loadThumbAt(f.refVideos, i);
      rbFormSyncPreset();
      const nRef = f.refImages.length + f.refVideos.length + f.refAudios.length;
      toast('已把这条任务回填到上方表单(提示词 + ' + nRef + ' 个素材), '
        + '改完点「发起生成」发一条新的', 'success');
      const el = document.getElementById('rbFormPanel');
      if (el && el.scrollIntoView) {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
    async function rbFormSubmit() {
      rbFormSyncPreset();
      const f = state.rb.form;
      // 提示词: 图片超清(SeedVR2)没有提示词槽 → 不逼用户写
      if (rbFormHasPrompt() && !String(f.prompt || '').trim()) return toast('请先写提示词', 'warn');
      // 第四十七批: 台词化档位 —— 稿子没拼 / 台词过期 / 台词超预算, 都不许提交
      //   (台词是模型自带 TTS 的燃料; 念不完 = 念一半被截断 = 白烧额度)
      if (rbFormHasScript()) {
        const miss = rbScriptMissing();
        if (miss.length) return toast('还差「' + miss.join('」「') + '」, 填完再提交', 'warn');
        const sl = f.lines || [];
        if (!sl.length) return toast('还没生成台词, 点「生成台词并套用模板」', 'warn');
        if (f.scriptDirty) return toast('脚本改过了, 点「生成台词并套用模板」把提示词更新一下', 'warn');
        if (!rbScriptPromptHasLines()) return toast('提示词里没有台词, 点「生成台词并套用模板」', 'warn');
        const over = sl.filter(l => l.over);
        if (over.length) {
          const no = over.map(l => (String(l.label).match(/(\d+)/) || ['', '?'])[1]).join('、');
          return toast('第 ' + no + ' 句超了字数预算(念不完就白烧额度), 点「按预算收紧」或改短', 'warn');
        }
      }
      // 素材引用编号必须存在(标准写法 <Picture 1>/<Video 1>/<Audio 1>;
      // 客户手敲的 @图片N 那套也一起校 —— 别让这种错白跑一次 RH)
      const badRef = rbPromptRefCheck();
      if (badRef) return toast(badRef, 'warn');
      // 提交前统一口径: @图片N → <Picture N>(引擎两套都认, 统一后日志/重试/回填同一套编号)
      const promptStd = rbPromptToStandard(f.prompt);
      if (promptStd !== f.prompt) f.prompt = promptStd;
      // 参考图按**档位**要: 视频档都要; 文生图(h3_t2i)没有图槽 → 不能强制
      const curPreset = rbPreset() || {};
      if (curPreset.need_image !== false && !f.refImages.length) {
        return toast('「' + (curPreset.name || '这个档位') + '」要用参考图: 至少加 1 张', 'warn');
      }
      // 首尾帧这类档位要**两张**(第 1 张首帧 / 第 2 张尾帧) → 少一张就别提交
      const minI = Number(curPreset.min_images || 0);
      if (minI > 1 && f.refImages.length < minI) {
        return toast('「' + (curPreset.name || '这个档位') + '」要 ' + minI
          + ' 张图: 第 1 张首帧、第 2 张尾帧', 'warn');
      }
      // 2026-12-18: 指定了账号就先校验(健康 / 没封号 / 今日没超次数 / 没在跑)
      if (f.account) {
        const hit = (state.rb.accounts || []).find(a => a.account_name === f.account);
        if (!hit) return toast('账号 ' + f.account + ' 不在账号池里, 请重新选择', 'warn');
        if (hit.banned) return toast('账号 ' + f.account + ' 已被平台封号, 换个号', 'warn');
        const lim = Number(hit.daily_limit || 0);
        const used = Number(hit.today_used || 0);
        if (lim > 0 && used >= lim) {
          return toast('账号 ' + f.account + ' 今日已用 ' + used + ' 次(上限 ' + lim + ' 次/天), 明天自动恢复', 'warn');
        }
      }
      if (f.busy) return;
      f.busy = true;
      try {
        const params = {
          rb_platform: rbFormPlatform(),   // 国内版 rh_cn / 国际版 rh_intl
          rb_free: rbFormFree(),           // 走退积分通道(挂哨兵→积分原样退回)
          rb_preset: f.preset,
          // 成片清晰度档位(720P/1080P/2K/4K): 视频回来后本机超分用
          resolution: String(f.resolution || '720P'),
          // 2026-12-18: 指定 RB 账号('' = 自动挑健康且没在跑的号)
          rb_account: String(f.account || ''),
          rb_params: {
            prompt: String(f.prompt),
            // 图片档没有时长控件 → 传 0(引擎会跳过, 没有时长槽)
            duration: (rbPreset() || {}).kind === 'image' ? 0 : (Number(f.duration) || 15),
            aspectRatio: f.ratio,
            quality: f.quality,
          },
          // 素材按当前档位的槽位上限发, 图片档不带视频/音频
          ref_images: rbFormMaxImages() ? f.refImages.map(x => x.path) : [],
          ref_videos: rbFormMaxVideos() ? f.refVideos.map(x => x.path) : [],
          ref_audios: rbFormMaxAudios() ? f.refAudios.map(x => x.path) : [],
          // 只做退积分(厂商同款): 挂哨兵 → 任务失败 → 积分原样退回(0 消耗),
          // 成片由 RH 实时事件 WebSocket 通道从执行事件里的 cos_url 取回(纯网络, 不用浏览器)
          rb_plain: '0',
          rb_ws: '1',
          // 浏览器通道降为兜底(默认不开): 它重、会被 V8 堆爆, 需要时再手动传 rb_browser='1'
          rb_browser: '0',
        };
        const r = await callApi('task_add', 'ai_rb', f.prompt, '', params, 0);
        if (!r || !r.ok) return toast((r && r.msg) || '提交失败', 'error');
        // 提交成功 → 表单内容清空(提示词/素材), 下次直接写新的
        rbFormReset();
        toast('已加入队列(' + (rbPreset() || {}).name + '), 跑完自动下载到本机; 表单已清空', 'success');
        loadRbTasks();
      } finally {
        f.busy = false;
      }
    }

    // ── 智能导演(右侧面板): 豆包按画布上下文写六段式, 回填分镜 ──
    async function rbOptRun(node) {
      if (!node) return;
      if (!state.accounts.length) return toast('先在「豆包账号」里登录一个号, 豆包才能替你写提示词', 'warn');
      const c = state.rb.canvas;
      const refs = rbNodeAssets(node);
      const mats = {
        image: refs.filter(a => a.media === 'image').length,
        video: refs.filter(a => a.media === 'video').length,
        audio: refs.filter(a => a.media === 'audio').length,
      };
      if (!mats.image && !mats.video && !mats.audio) {
        return toast('先给这个分镜加素材, 豆包才知道按哪几张图写', 'warn');
      }
      const params = {
        seconds: Number(c.duration) || 15,
        preset_label: (rbPreset() || {}).name || '',
        mats: mats,
        shot_prompt: String(node.prompt || ''),
        // 参考图随消息一起发 → 豆包真的看得到图(不是只按编号猜)
        ref_images: refs.filter(a => a.media === 'image').map(a => a.path),
      };
      const r = await callApi('task_add', 'ai_rb_director',
                              String(node.prompt || '').trim() || '按上面这些素材写一条短片', '', params, 0);
      if (!r || !r.ok) return toast((r && r.msg) || '提交失败', 'error');
      const tid = Number((r.data && r.data.id) || 0);
      if (!tid) return;
      c.optTasks[tid] = { kind: 'shot', id: node.id };
      node.status = '豆包写提示词中…';
      toast('豆包在写六段式提示词, 跑完自动填回这个分镜', 'info');
    }

    // 智能导演对话: 把画布上下文(素材清单 + 选中分镜)一起发给豆包
    async function rbDirectorSend() {
      const c = state.rb.canvas;
      const text = String(c.draft || '').trim();
      if (!text) return toast('先跟导演说你要什么', 'warn');
      if (!state.accounts.length) return toast('先在「豆包账号」里登录一个号', 'warn');
      const sel = rbNode(c.sel);
      const assets = rbAssets();
      // 画布素材清单(导演看得见名字; 画面靠随消息附上的图)
      const assetLines = assets.map((a, i) => (a.media === 'image' ? '@图片' + (i + 1)
        : a.media === 'video' ? '@视频' + (i + 1) : '@音频' + (i + 1)) + ' = ' + a.name).join('\n');
      c.messages.push({ role: 'user', text: text, at: Date.now() });
      c.draft = '';
      // 导演是"看图"的: 把当前分镜的参考图一起挂成豆包消息附件
      const selRefs = sel && sel.kind === 'shot' ? rbNodeAssets(sel) : [];
      const params = {
        seconds: Number(c.duration) || 15,
        preset_label: (rbPreset() || {}).name || '',
        mats: {
          image: selRefs.filter(a => a.media === 'image').length,
          video: selRefs.filter(a => a.media === 'video').length,
          audio: selRefs.filter(a => a.media === 'audio').length,
        },
        shot_prompt: sel && sel.kind === 'shot' ? String(sel.prompt || '') : '',
        canvas_assets: assetLines,
        ref_images: selRefs.filter(a => a.media === 'image').map(a => a.path),
      };
      const r = await callApi('task_add', 'ai_rb_director', text, '', params, 0);
      if (!r || !r.ok) return toast((r && r.msg) || '提交失败', 'error');
      const tid = Number((r.data && r.data.id) || 0);
      if (tid) {
        c.optTasks[tid] = { kind: 'director' };
        rbCanvasSave();
      }
    }

    // 导演的话 → 回填到选中的分镜
    function rbDirectorApply(text) {
      const c = state.rb.canvas;
      let target = rbNode(c.sel);
      if (!target || target.kind !== 'shot') target = rbNewShot();
      target.prompt = text;
      target.status = '';
      c.dirty = true;
      rbCanvasSave();
      toast('导演写的提示词已填回分镜', 'success');
    }

    // ── 生成: 分镜 → RB 工作流 ──
    async function rbCanvasSubmit(node) {
      if (!node) return;
      const c = state.rb.canvas;
      if (!String(node.prompt || '').trim()) return toast('请先写提示词', 'warn');
      const refs = rbNodeAssets(node);
      const cur = rbPreset() || {};
      if (cur.need_image && !refs.some(a => a.media === 'image')) {
        return toast('「' + (cur.name || '这个档位') + '」要用参考图: 至少给这个分镜加 1 张', 'warn');
      }
      const cp = rbPreset() || {};
      // 2026-12-18: 素材按当前档位的槽位上限截断(多传的引擎会静默丢掉, 用户看不出来)
      const imgs = refs.filter(a => a.media === 'image');
      const vids = refs.filter(a => a.media === 'video');
      const auds = refs.filter(a => a.media === 'audio');
      const capI = rbFormMaxImages();
      const capV = rbFormMaxVideos();
      const capA = rbFormMaxAudios();
      if (imgs.length > capI || vids.length > capV || auds.length > capA) {
        toast('「' + (cp.name || '这个档位') + '」最多 ' + capI + ' 张图 / ' + capV
              + ' 段视频 / ' + capA + ' 段音频, 多余的这次不生效', 'warn');
      }
      const params = {
        rb_platform: rbFormPlatform(),  // 国内版 rh_cn / 国际版 rh_intl
        rb_free: rbFormFree(),          // 走退积分通道(挂哨兵→积分原样退回)
        rb_preset: cp.key || c.preset,   // 跟表单选的那个档位走(画布自己没有选择器)
        resolution: String(state.rb.form.resolution || '720P'),
        rb_params: {
          prompt: String(node.prompt),
          duration: (cp.kind || 'video') === 'image' ? 0
                    : (Number(state.rb.form.duration) || Number(c.duration) || 15),
          aspectRatio: state.rb.form.ratio || c.ratio,
          quality: state.rb.form.quality || c.quality,
        },
        ref_images: capI ? imgs.slice(0, capI).map(a => a.path) : [],
        ref_videos: capV ? vids.slice(0, capV).map(a => a.path) : [],
        ref_audios: capA ? auds.slice(0, capA).map(a => a.path) : [],
      };
      node.status = '排队中';
      node.msg = '';
      const r = await callApi('task_add', 'ai_rb', node.prompt, '', params, 0);
      if (!r || !r.ok) {
        node.status = '失败';
        node.msg = (r && r.msg) || '提交失败';
        return toast(node.msg, 'error');
      }
      node.taskId = Number((r.data && r.data.id) || 0);
      toast('已加入队列 · ' + ((rbPreset() || {}).name || ''), 'success');
    }

    // 画布回填(跟着全局 3 秒轮询走)
    async function rbCanvasTick() {
      const c = state.rb.canvas;
      const shots = rbItems().filter(n => n.kind === 'shot' && n.taskId);
      const optIds = Object.keys(c.optTasks || {});
      if (!shots.length && !optIds.length) return;
      const r = await callApi('task_list', 30, 0, '', '');
      const tasks = (r && r.ok && r.data && r.data.tasks) || [];
      for (const node of shots) {
        const t = tasks.find(x => Number(x.id) === Number(node.taskId));
        if (!t) continue;
        node.status = t.progress || t.status || node.status;
        node.msg = t.error || node.msg;
        if (t.status === 'done' || t.status === 'success') {
          try {
            const res = JSON.parse(t.result || '{}');
            if (res && res.videos && res.videos[0]) node.video = res.videos[0];
          } catch (e) { /* 结果不是 JSON 就先不显示 */ }
        }
      }
      for (const tid of optIds) {
        const t = tasks.find(x => Number(x.id) === Number(tid));
        if (!t) continue;
        const job = c.optTasks[tid] || {};
        if (t.status === 'done' || t.status === 'success') {
          delete c.optTasks[tid];
          const txt = xcdhCleanReply((resultOf(t) || {}).text || '');
          if (job.kind === 'director') {
            c.messages.push({ role: 'assistant', text: txt, at: Date.now() });
            rbCanvasSave();
          } else if (job.id) {
            const node = rbNode(job.id);
            if (node && txt) {
              node.prompt = txt;
              node.status = '';
              toast('豆包写好的六段式提示词已填回分镜', 'success');
              rbCanvasSave();
            }
          }
        } else if (t.status === 'failed' || t.status === 'cancelled') {
          delete c.optTasks[tid];
          if (job.id) {
            const node = rbNode(job.id);
            if (node) { node.status = ''; node.msg = t.error || '写提示词失败'; }
          }
          toast('豆包写提示词失败: ' + (t.error || ''), 'error');
        }
      }
    }


    // ── RB 账号健康(2026-12-14) ──
    // expired = 登录态过期(RH 的 access token 是短期 JWT) → 只能让客户自己
    // 用浏览器重新登录(图形验证也是客户过, 我们不碰验证码)
    // 2026-12-23(客户要求): 「健康」列只有两个状态 —— 正常 / 已封号。
    //   以前还有「额度用尽」—— 那不是健康问题, 是额度用完了, 归「今日用量」列管;
    //   「登录态过期 / 检测异常 / 额度用完」挪到「状态」列显示(要客户动手处理的那几件事)。
    const RB_HEALTH_TEXT = { ok: '正常', banned: '已封号' };
    function rbHealthOf(name) {
      const hit = (state.rb.health.list || []).find(x => x.account_name === name);
      return hit || null;
    }
    function rbHealthChip(name) {
      const h = rbHealthOf(name);
      if (!h) return { text: '正常', cls: '' };
      if (h.health === 'banned') return { text: '已封号', cls: 'bad' };
      return { text: '正常', cls: 'ok' };
    }
    // 「状态」列: 账号本身的状态 + 要客户动手处理的事(重新登录/额度用完/检测异常)
    function rbStateText(a) {
      const h = rbHealthOf(a.account_name);
      if (a.banned) return '已封号';
      if (h && h.health === 'expired') return '登录态过期';
      if (h && h.health === 'error') return '检测异常';
      if (h && h.health === 'limited') return '赠送桶已空';
      return (a.status || 'idle');
    }
    // 2026-12-24: 状态列光有「赠送桶已空」几个字, 客户不知道为啥空 ——
    //   把体检的 note 挂成 chip 的 title(悬停就能看到原因)。
    function rbStateNote(a) {
      const h = rbHealthOf(a.account_name);
      if (a.banned) return a.banned_note || '已被平台风控限制';
      if (h && h.note) return h.note;
      return '';
    }
    function rbStateCls(a) {
      const h = rbHealthOf(a.account_name);
      if (a.banned) return 'warn';
      if (h && (h.health === 'expired' || h.health === 'error' || h.health === 'limited')) return 'warn';
      return (a.status === 'idle') ? 'ok' : 'warn';
    }
    async function rbHealthCheck() {
      state.rb.health.loading = true;
      try {
        const r = await callApi('rb_health_check', state.rb.platform || 'rh_cn');
        if (r && r.ok) {
          state.rb.health.list = (r.data && r.data.list) || [];
          loadRbAccounts();
          const bad = state.rb.health.list.filter(x => x.health === 'expired').length;
          toast(bad ? (bad + ' 个账号需要重新登录') : '账号池体检完成',
                bad ? 'warn' : 'success');
        } else {
          toast((r && r.msg) || '体检失败', 'error');
        }
      } finally {
        state.rb.health.loading = false;
      }
    }
    async function rbRelogin(row) {
      // 重新登录 = 打开浏览器让客户自己登录(验证码由客户处理)
      const plat = (row && row.platform) || state.rb.platform || 'rh_cn';
      state.rb.busy = true;
      state.rb.msg = '正在打开浏览器, 请在弹出的窗口里登录(图形验证请自行完成)…';
      try {
        const r = await callApi('rb_browser_login', plat, 300);
        if (r && r.ok) {
          state.rb.msg = '重新登录成功, 凭据已更新';
          loadRbAccounts();
          rbHealthCheck();
          toast('重新登录成功', 'success');
        } else {
          state.rb.msg = (r && r.msg) || '重新登录失败';
          toast(state.rb.msg, 'error');
        }
      } finally {
        state.rb.busy = false;
      }
    }

    async function rbBrowserLogin() {
      // 爱思等平台: 开浏览器人工登录, 抓到 token 自动回传
      const f = state.rb;
      f.busy = true; f.msg = '正在打开浏览器, 请在弹出的窗口里登录…';
      try {
        const r = await callApi('rb_browser_login', f.platform, 300);
        if (r && r.ok) {
          f.msg = '浏览器登录成功, 凭据已回传服务器';
          loadRbAccounts();
          toast('登录成功', 'success');
        } else {
          f.msg = (r && r.msg) || '浏览器登录失败';
          toast(f.msg, 'error');
        }
      } catch (e) { f.msg = String(e); toast(f.msg, 'error'); }
      f.busy = false;
    }

    async function rbPoolStatus() {
      state.rb.loading = true;              // 2026-12-15: 按钮要有 loading, 否则不知道在请求
      try {
        const r = await callApi('rb_pool_status', state.rb.platform || '');
        state.rb.status = (r && r.ok && r.data && r.data.list) || [];
        if (!r || !r.ok) toast((r && r.msg) || '查询额度失败', 'error');
      } finally {
        state.rb.loading = false;
      }
    }

    function rbStatusOf(name) {
      const hit = (state.rb.status || []).find(x => x.account_name === name);
      if (!hit) return null;
      if (hit.error) return { text: hit.error, cls: 'warn' };
      // 2026-12-23(客户要求): 额度列只留「积分」。
      //   以前还挂着「免费视频 0」(恒为 0, 纯噪音)和「约还能跑 N 条(粗估)」
      //   (拿 3.91 分/条去猜, 但我们的工作流是按算力秒计费的, 压根对不上) ——
      //   客户看着以为欠费, 全删。额度还剩多少看「今日用量」列。
      const parts = [];
      if (hit.balance_point !== null && hit.balance_point !== undefined) parts.push('积分 ' + hit.balance_point);
      const pt = Number(hit.balance_point);
      return { text: parts.join(' · ') || '—', cls: (isFinite(pt) && pt > 0) ? 'ok' : '' };
    }

    async function rbRemoveAcc(row) {
      const r = await callApi('rb_remove', row.platform, row.account_name);
      if (r && r.ok) { toast('已删除', 'success'); loadRbAccounts(); }
      else toast((r && r.msg) || '删除失败', 'error');
    }

    async function rbSyncAcc(row) {
      // 2026-12-15: 账号密码框已下线, 「刷新」不能再走 rb_login(它要账号密码 →
      // 报「请输入账号和密码」)。改成用**已存的登录态**重读一次 RH 的额度与健康。
      state.rb.loading = true;
      try {
        const r = await callApi('rb_account_refresh', row.platform, row.account_name);
        if (r && r.ok) {
          const probe = (r.data && r.data.probe) || {};
          const gift = (r.data && r.data.gift) || {};
          const amount = gift.daily_gift_amount || '?';
          toast('已刷新: ' + (probe.health === 'ok' ? '正常' : (probe.note || probe.health || '-'))
            + ' · 积分 ' + (probe.balance === null || probe.balance === undefined ? '?' : probe.balance)
            + ' · 赠送桶 ' + (probe.activity === null || probe.activity === undefined ? '?' : probe.activity)
            + ' · 每日赠送 ' + (gift.daily_gift_granted ? ('已领 ' + amount + ' 分') : ('未领 ' + amount + ' 分')),
            'success');
          loadRbAccounts();
          rbPoolStatus();
          rbHealthCheck();
        } else {
          toast((r && r.msg) || '刷新失败', 'error');
        }
      } finally {
        state.rb.loading = false;
      }
    }

    // 一键领积分: 把本机 RH 账号的每日赠送全领一遍(逐个领)
    async function rbClaimAllGifts() {
      state.rb.claiming = true;
      try {
        const r = await callApi('rb_claim_all_gifts', state.rb.platform || '');
        const d = (r && r.ok && r.data) || {};
        const list = d.list || [];
        const okCount = Number(d.claimed || 0);
        const total = Number(d.total || 0);
        const failed = list.filter(x => x.message && /失败|没有登录态/.test(x.message));
        toast('领完 ' + list.length + ' 个账号: 新领 ' + okCount + ' 个, 合计 ' + total + ' 分'
          + (failed.length ? '(' + failed.length + ' 个没领到)' : ''), failed.length ? 'warn' : 'success');
        loadRbAccounts();
        rbPoolStatus();
      } catch (e) {
        toast('一键领积分失败: ' + e, 'error');
      } finally {
        state.rb.claiming = false;
      }
    }

    async function loadXcdhPresets(force) {
      if (state.xcdhPresetsLoaded && !force) return;
      try {
        const r = await callApi('xcdh_presets');
        if (!r.ok) {
          // 2026-12-21(审查): 失败原因原来只弹一个 toast 就没了 —— 客户看到下拉里
          // 「暂无可选项」, 分不清是网络问题/上游没档位/自己没开通。记进 state,
          // 页面上的 xcdhPresetTip 会一直显示原因 + 「重新拉取档位」按钮。
          state.xcdhPresetsErr = String(r.msg || '取档位失败');
          toast(state.xcdhPresetsErr, 'error');
          return;
        }
        state.xcdhPresets = (r.data && r.data.presets) || [];
        state.xcdhPresetsLoaded = true;
        state.xcdhPresetsErr = '';
        const list = xcdhPresetList();
        const f = state.typeForms.ai_xcdh;
        // 档位可能增删: 选中的档位要是没了, 自动落到第一个(别拿着过期档位去提交)
        if (list.length && !list.some(p => p.preset === f.preset)) f.preset = list[0].preset;
        if (!list.length) f.preset = '';
      } catch (e) {
        state.xcdhPresetsErr = '取档位失败(网络异常)';
        toast(state.xcdhPresetsErr, 'error');
      }
    }
    // 无限量专区: 拉开通状态 + 套餐 + 账号模式
    async function loadXcdhSub(force) {
      if (!force && state.xcdhSubAt && Date.now() - state.xcdhSubAt < 60000) return;
      const r = await callApi('xcdh_sub_info');
      state.xcdhSubAt = Date.now();
      if (!r.ok) { state.xcdhSub = { active: false, loaded: false, expire_at: 0, expire_at_txt: '', days_left: 0, plans: [], balance: '0.00', account_mode: 'shared', account_mask: '' }; return; }
      const d = r.data || {};
      state.xcdhSub = {
        active: !!d.active, loaded: true, expire_at: d.expire_at || 0,
        expire_at_txt: d.expire_at_txt || '', days_left: d.days_left || 0,
        plans: d.plans || [], balance: d.balance || '0.00',
        account_mode: d.account_mode || 'shared', account_mask: d.account_mask || '',
      };
    }
    // 2026-12-07(用户要求): 共享账号进视频专区提示一句"请联系管理员升级到独立账号"
    // (可关闭; 独立账号不提示)
    // 2026-12-09(用户要求): 5 小时内最多弹一次 —— 每次进页面都弹太吵, 运营会烦。
    const XCDH_SHARED_TIP_LS = 't15_xcdh_shared_tip_at';
    const XCDH_SHARED_TIP_GAP_MS = 5 * 60 * 60 * 1000;
    function xcdhSharedCheck() {
      if (state.xcdhSub.account_mode === 'own') return;
      const now = Date.now();
      let last = 0;
      try { last = Number(localStorage.getItem(XCDH_SHARED_TIP_LS) || 0) || 0; } catch (e) { last = 0; }
      if (last && (now - last) < XCDH_SHARED_TIP_GAP_MS) return;   // 5 小时内不重复弹
      try { localStorage.setItem(XCDH_SHARED_TIP_LS, String(now)); } catch (e) { /* 无痕模式忽略 */ }
      state.xcdhSharedDlg.show = true;
    }
    function xcdhSubOpen() {
      state.xcdhSubDlg = { show: true, buying: false, planId: (state.xcdhSub.plans[0] || {}).id || 0 };
      loadXcdhSub();
    }
    async function xcdhSubBuy() {
      const pid = state.xcdhSubDlg.planId;
      if (!pid) return toast('请选择套餐', 'warn');
      state.xcdhSubDlg.buying = true;
      try {
        const r = await callApi('xcdh_subscribe', pid);
        if (!r.ok) { toast(r.msg || '开通失败', 'error'); return; }
        state.xcdhSubDlg.show = false;
        toast((r.msg || '已开通') + (r.data && r.data.amount ? ('(扣 ' + r.data.amount + ' 算力)') : ''), 'success');
        await loadXcdhSub();
        loadPowerSummary(true);
      } finally { state.xcdhSubDlg.buying = false; }
    }
    // ── 豆包改写成片级(豆包对话能力, 2026-12-07) ──
    // 流程: 没有豆包号 → 弹引导(去添加); 有 → 丢一个 chat 任务给豆包
    // (豆包号都在忙就排队等空闲号, 豆包对话没有额度/健康限制), 跑完自动填回提示词框。
    async function xcdhOptRun() {
        const f = state.typeForms.ai_xcdh;
        if (!f.prompt.trim()) return toast('先写点画面描述, 豆包才知道要优化什么', 'warn');
        if (!state.accounts.length) {
            state.xcdhOptDlg = { show: true };
            return;
        }
        // 2026-12-22(第十三批): optTaskId 要等服务端回包才写入, 往返窗口内双击会派两个任务 → 补早退
        if (state.xcdhOptBusy) return toast('正在提交, 稍等一下', 'warn');
        if (state.xcdhOptTaskId) return toast('上一个优化任务还在跑, 等它完成', 'info');
        const ps = xcdhPreset();
        const params = {
            preset: f.preset || '',
            preset_label: ps ? (ps.label || ps.preset || '') : '',
            seconds: ps ? (Number(ps.sec) || 15) : 15,
            mode: 'opt',
            mats: xcdhMats(),
            style: state.xcdhStyle || '',
        };
        state.xcdhOptBusy = true;
        state.xcdhOptOverlayHide = false;
        try {
            const r = await callApi('task_add', 'ai_xcdh_opt', f.prompt, '', params, 0);
            if (!r.ok) { toast(r.msg || '提交失败', 'error'); return; }
            state.xcdhOptTaskId = (r.data && r.data.id) || 0;
            toast('已交给豆包优化提示词(按 H3 六段式), 跑完自动填回提示词框', 'info');
        } finally { state.xcdhOptBusy = false; }
    }
    // ── 豆包细化画面: 客户意思一个字不动, 只把画面详细化 ──
    // 比「优化」多一步: 优化是改写(踩坑写法 → 官方写法), 润色是加细
    // (外貌/动作/环境/光线/运镜/音景都补齐), 输出同样是 H3 六段式。
    async function xcdhPolishRun() {
        const f = state.typeForms.ai_xcdh;
        if (!f.prompt.trim()) return toast('先写点画面描述, 豆包才知道要润色什么', 'warn');
        if (!state.accounts.length) {
            state.xcdhOptDlg = { show: true };
            return;
        }
        if (state.xcdhPolishTaskId) return toast('上一个润色任务还在跑, 等它完成', 'info');
        const ps = xcdhPreset();
        const params = {
            preset: f.preset || '',
            preset_label: ps ? (ps.label || ps.preset || '') : '',
            seconds: ps ? (Number(ps.sec) || 15) : 15,
            mode: 'polish',
            mats: xcdhMats(),
            style: state.xcdhStyle || '',
        };
        state.xcdhPolishBusy = true;
        state.xcdhOptOverlayHide = false;
        try {
            const r = await callApi('task_add', 'ai_xcdh_polish', f.prompt, '', params, 0);
            if (!r.ok) { toast(r.msg || '提交失败', 'error'); return; }
            state.xcdhPolishTaskId = (r.data && r.data.id) || 0;
            toast('已交给豆包润色提示词(详细化, 同样按 H3 六段式), 跑完自动填回', 'info');
        } finally { state.xcdhPolishBusy = false; }
    }
    function xcdhOptGoAcc() {
        state.xcdhOptDlg = { show: false };
        goPage('accs');
        // 2026-12-22(第十三批): 去扫码登录之后要能回来继续(原来跳过去就没下文了)
        setHandoff('ai_xcdh', '无限量视频专区', '去登录豆包号',
                   '登录完回来点「豆包改写成片级」', '回来继续', function () { goPage('ai_xcdh'); });
    }
    // 豆包回来的正文: 去掉 markdown 代码块外壳(只要提示词本身)
    // 超长(服务端上限 5000 字)就在行尾截断 —— 截在半句上六段式结构会断, 宁可少一段也别写坏。
    const XCDH_PROMPT_MAX = 5000;
    function xcdhCleanReply(txt) {
        let t = String(txt || '').trim();
        t = t.replace(/^```[a-zA-Z]*\s*\n?/, '').replace(/\n?```\s*$/, '');
        t = t.trim();
        if (t.length > XCDH_PROMPT_MAX) {
            const cut = t.slice(0, XCDH_PROMPT_MAX);
            const nl = cut.lastIndexOf('\n');
            t = (nl > 1000 ? cut.slice(0, nl) : cut).trim();
            toast('豆包返回太长, 已按 ' + XCDH_PROMPT_MAX + ' 字截断(建议再润一次)', 'warn');
        }
        return t;
    }
    // 优化结果落到提示词框(自动验收)
    function xcdhOptDone(task) {
        const j = resultOf(task || {});
        const txt = xcdhCleanReply(j.text || '');
        state.xcdhOptTaskId = 0;
        state.xcdhFixDlg.show = false;         // 本地版预览关掉(豆包版已经填进来了)
        if (!txt) { toast('豆包没返回内容, 可以在任务列表里看看', 'warn'); return; }
        xcdhAccept(txt, '豆包优化');
    }
    // 润色结果落到提示词框(自动验收)
    function xcdhPolishDone(task) {
        const j = resultOf(task || {});
        const txt = xcdhCleanReply(j.text || '');
        state.xcdhPolishTaskId = 0;
        if (!txt) { toast('豆包没返回内容, 可以在任务列表里看看', 'warn'); return; }
        xcdhAccept(txt, '豆包润色');
    }
    // 当前选中档位的上游限制(参考图/视频/音频各能带几个)
    function xcdhPreset() {
      return (state.xcdhPresets || []).find(x => x.preset === state.typeForms.ai_xcdh.preset) || null;
    }
    const _typeTaskSeq = {};
    // 2026-12-09(用户要求: "不是最新的先排, 应该先提交的先排队"):
    // 排队中/生成中的按提交先后(id 升序)排前面, 已完成的按新→旧排后面。
    function sortQueueRows(rows) {
      const live = (r) => r.status === 'pending' || r.status === 'running';
      return (rows || []).slice().sort((a, b) => {
        const la = live(a), lb = live(b);
        if (la !== lb) return la ? -1 : 1;
        if (la) return (a.id || 0) - (b.id || 0);
        return (b.id || 0) - (a.id || 0);
      });
    }
    async function loadTypeTasks(t) {
      if (!isTypePage(t)) return;
      const seq = (_typeTaskSeq[t] = (_typeTaskSeq[t] || 0) + 1);
      const lim = state.typeLimits[t] || 20;
      const r = await callApi('task_list', lim, 0, '', t);
      // 视频专区把「豆包改写成片级」「豆包细化画面」的任务也一并显示(同一页里能看到豆包的结果)
      let opt = null, pol = null;
      if (t === 'ai_xcdh') {
        try { opt = await callApi('task_list', 20, 0, '', 'ai_xcdh_opt'); } catch (e) { opt = null; }
        try { pol = await callApi('task_list', 20, 0, '', 'ai_xcdh_polish'); } catch (e) { pol = null; }
      }
      if (seq !== _typeTaskSeq[t]) return;   // 已有更新的请求在途, 旧响应丢弃防乱序回写
      if (r.ok) {
        const rows = (r.data && r.data.tasks) || [];
        const extra = [];
        if (opt && opt.ok) extra.push.apply(extra, (opt.data && opt.data.tasks) || []);
        if (pol && pol.ok) extra.push.apply(extra, (pol.data && pol.data.tasks) || []);
        state.typeTasks[t] = sortQueueRows(extra.length ? rows.concat(extra) : rows);
        state.taskCounts = (r.data && r.data.counts) || {};
        state.taskPending = (r.data && r.data.type_pending) || {};
        state.typeHasMore[t] = state.typeTasks[t].length >= lim;
      }
    }
    function loadMoreTypeTasks() {
      const t = state.page;
      if (state.typeLimits[t] >= 300) return toast('最多展示最近 300 条记录', 'info');
      state.typeLimits[t] += 20;
      loadTypeTasks(t);
    }
    function resultOf(row) {
      try { return JSON.parse((row && row.result) || '{}') || {}; } catch (e) { return {}; }
    }
    function statusChip(st) {
      return { pending: { cls: '', txt: '排队' }, running: { cls: 'run', txt: '生成中' },
               done: { cls: 'ok', txt: '完成' }, failed: { cls: 'bad', txt: '失败' },
               canceled: { cls: 'warn', txt: '已取消' } }[st] || { cls: '', txt: st };
    }
    // 豆包号昵称(2026-11-02 问题1): 后端已回填 account_name; 空账号=排队中自动分配
    function accName(row) {
      if (row.type === 'ai_image') return 'AI云端';      // AI绘图不占豆包账号
      if (row.type === 'ai_dh') return 'AI数字人';       // AI数字人不占豆包账号
      if (row.type === 'ai_music') return 'AI云端';      // AI音乐不占豆包账号
      if (row.type === 'ai_h3') return 'AI云端';      // H3 不占豆包账号
      if (row.type === 'ai_h3s') return 'AI云端';     // Seedance 2.0 fast 同样不占豆包账号
      if (row.type === 'ai_h3s25') return 'AI云端';   // Seedance 2.5 同样不占豆包账号
      // 2026-12-20: 新增 3 个云端模型同样不占豆包账号
      if (row.type === 'ai_h3s26') return 'AI云端';
      if (row.type === 'ai_happywan') return 'AI云端';
      if (row.type === 'ai_pixverse') return 'AI云端';
      if (row.type === 'ai_xcdh') return 'H3 视频专区'; // 视频专区-H3 不占豆包账号
      if (row.type === 'ai_xcdh_img') return 'H3 图片专区'; // 无限量图片专区不占豆包账号
      if (row.type === 'ai_agnes') return '视频专区-排队多'; // 视频专区-排队多不占豆包账号
      if (row.type === 'ai_db_guest') return '豆包VIP通道'; // 视频专区-豆包不占豆包账号
      if (row.account_name) return row.account_name;
      if (row.account_key) return row.account_key.slice(0, 10);
      return '自动分配';
    }
    // 2026-12-25(第五十一批): 云端专区清晰度标注 ——
    //   1080P 原生档本机不处理, 不标; 只有 2K/4K 本机增强成功(result.resolution 写回)才标。
    function cloudResBadge(out, j) {
      if (!j || !j.resolution) return out;
      const lbl = { '2k': '2K', '4k': '4K' }[j.resolution];
      if (!lbl) return out;
      return out + ' · 已增强至' + lbl;
    }
    function fmtResult(row) {
      if (row.status !== 'done' || !row.result) return '';
      const j = resultOf(row);
      if (row.type === 'chat') return (j.text || '').slice(0, 60) || '';
      if (row.type === 'ai_image') {
        // 2026-11-02(AI绘图): "文生图 · 1:1" / "图生图 · 1:1" + 本机产物数
        const n = (j.files || []).length;
        const tag = j.lastText || (j.mode === 't2i' ? '文生图' : '图生图');
        return n ? (tag + ' · 产物×' + n) : tag;
      }
      if (row.type === 'ai_dh') {
        // 2026-11-02(AI数字人): "数字人视频 · 标准模式 · 产物×1"
        const n = (j.files || []).length;
        const tag = j.lastText || '数字人视频';
        return n ? (tag + ' · 产物×' + n) : tag;
      }
      if (row.type === 'ai_music') {
        // 2026-11-03(AI音乐): "AI音乐 · Suno v6 · 歌曲 · 产物×2"
        const n = (j.files || []).length;
        const tag = j.lastText || 'AI音乐';
        return n ? (tag + ' · 产物×' + n) : tag;
      }
      if (row.type === 'ai_h3') {
        // 2026-12-25(第五十四批): 云端Minimax-H3 —— "云端Minimax-H3 · 16:9 · 15秒 · 产物×1"
        const n = (j.files || []).length;
        const tag = j.lastText || '云端Minimax-H3';
        let out = n ? (tag + ' · 产物×' + n) : tag;
        // 2026-12-25(第五十四批): 云端专区本机增强成功才写 result.resolution
        out = cloudResBadge(out, j);
        return out;
      }
      if (row.type === 'ai_h3s') {
        // 2026-11-27(云端Seedance 2.0 fast): lastText 引擎已拼 "云端Seedance 2.0 fast · 16:9 · 5秒"
        const n = (j.files || []).length;
        const tag = j.lastText || '云端Seedance 2.0 fast';
        let out = n ? (tag + ' · 产物×' + n) : tag;
        // 2026-12-25(第五十一批): 云端专区本机增强成功才写 result.resolution
        out = cloudResBadge(out, j);
        return out;
      }
      if (row.type === 'ai_h3s25') {
        // 2026-11-30(云端Seedance 2.5): lastText 引擎已拼 "云端Seedance 2.5 · 16:9 · 15秒"
        const n = (j.files || []).length;
        const tag = j.lastText || '云端Seedance 2.5';
        let out = n ? (tag + ' · 产物×' + n) : tag;
        // 2026-12-25(第五十一批): 云端专区本机增强成功才写 result.resolution
        out = cloudResBadge(out, j);
        return out;
      }
      if (row.type === 'ai_h3s26' || row.type === 'ai_happywan' || row.type === 'ai_pixverse') {
        // 2026-12-20(新增 3 个云端模型): lastText 引擎已拼 "<模型名> · 16:9 · N秒"
        const n = (j.files || []).length;
        const tag = j.lastText || (NAV_LABELS[row.type] || row.type);
        let out = n ? (tag + ' · 产物×' + n) : tag;
        // 2026-12-25(第五十一批): 云端专区本机增强成功才写 result.resolution
        out = cloudResBadge(out, j);
        return out;
      }
      if (row.type === 'ai_xcdh_opt' || row.type === 'ai_xcdh_polish') {
        const n3 = (j.text || '').length;
        const tag3 = row.type === 'ai_xcdh_polish' ? '豆包细化画面' : '豆包改写成片级';
        return n3 ? (tag3 + ' · ' + n3 + ' 字') : tag3;
      }
      if (row.type === 'ai_xcdh' || row.type === 'ai_xcdh_img' || row.type === 'ai_agnes') {
        // 2026-12-06(无限量视频/图片专区): lastText 引擎已拼 "无限量视频专区 · 档位"
        const n2 = (j.files || []).length;
        const tag2 = j.lastText || '无限量专区';
        let out2 = n2 ? (tag2 + ' · 产物×' + n2) : tag2;
        // 档位确权标注(2026-12-08): 视频专区/视频专区-排队多 本地放大成功才写 result.resolution
        if ((row.type === 'ai_agnes' || row.type === 'ai_xcdh') && j.resolution && j.resolution !== '720p') {
          const lbl2 = { '1080p': '1080P', '2k': '2K', '4k': '4K' }[j.resolution];
          if (lbl2) out2 += ' · 已增强至' + lbl2;
        }
        return out2;
      }
      if (row.type === 'ai_db_guest') {
        // 2026-12-10(视频专区-豆包): lastText 引擎已拼 "豆包游客通道 · 15秒 9:16"
        const n4 = (j.files || []).length + (j.files_wm || []).length;
        const tag4 = j.lastText || '豆包VIP通道';
        return n4 ? (tag4 + ' · 产物×' + n4 + (j.watermarked ? ' · 带水印' : '')) : tag4;
      }
      const n = (j.files || []).length;
      const m = (j.files_wm || []).length;
      if (!n && !m) return '';
      if (j.watermarked) return '水印版×' + (n + m) + '(未获取到无水印)';
      const parts = [];
      if (n) parts.push('无水印×' + n);
      if (m) parts.push('水印×' + m);
      let out = '产物 ' + parts.join(' / ');
      // 2026-12-21(第七批-4): 客户要求 RB 任务列表里不要「已超分 1080P」这类档位标注
      //   (ai_xcdh / ai_agnes 有自己的分支写「已增强至」, 只有 ai_rb 走这个兜底分支) —— 直接去掉。
      return out;
    }
    function openTaskView(row) {
      // 2026-11-16(智能体): novel/legal 产物是对话全文, 与 chat 同走文本弹窗
      if (row.type === 'chat' || row.type === 'novel' || row.type === 'legal') {
        state.chatViewText = resultOf(row).text || '(这条任务没有返回内容)';
        state.chatDlg = true;
      } else {
        state.prodRow = row;
        state.prodDlg = true;
      }
    }
    // ── 任务失败详情(2026-11-12): 列表失败行「查看失败」弹窗 ──
    // 一句话总结: 与客户端 fail_reporter.summarize 同口径的 JS 版 —— 内部异常类名
    // 翻成人话, 豆包原文摘录保留(就是要看豆包回了什么)。
    const FAIL_LABELS = [
      ['_Rejected:', '豆包拒绝或未按预期返回: '],
      ['_CaptchaBlocked:', '验证码识别被拦: '],
      ['_TaskCanceled:', '任务被取消: '],
      ['ApiError:', '服务器接口报错: '],
      ['KickedError:', '登录已失效: '],
    ];
    const FAIL_STRIP = ['RuntimeError:', 'PlaywrightTimeoutError:', 'TimeoutError:',
      'ValueError:', 'KeyError:', 'OSError:', 'Exception:', 'Error:'];
    function failSummary(row) {
      let s = String((row && row.error) || '').replace(/\s+/g, ' ').trim() || '未知错误';
      let hit = false;
      for (const [k, label] of FAIL_LABELS) {
        if (s.startsWith(k)) { s = label + s.slice(k.length).trim(); hit = true; break; }
      }
      if (!hit) {
        for (const k of FAIL_STRIP) {
          if (s.startsWith(k)) { s = s.slice(k.length).trim(); break; }
        }
      }
      return s.slice(0, 160);
    }
    function failDoubaoReply(row) {
      const s = String((row && row.error) || '');
      const m = s.match(/豆包(?:最后回复|回复|返回|原文)[:：]\s*([\s\S]+)$/);
      return m ? m[1].trim() : '';
    }
    // ── RB 任务的失败详情(2026-12-18) ───────────────────────────────
    function isRbTask(row) {
      return String((row && row.type) || '').indexOf('ai_rb') === 0;
    }
    function failAccName(row) {
      if (isRbTask(row)) return rbTaskAccount(row) || '(RH 账号还没回写)';
      return accName(row);
    }
    function rbFailInfo(row) {
      if (!row) return '';
      let p = {};
      try { p = JSON.parse(row.params || '{}') || {}; } catch (e) { p = {}; }
      if (typeof p !== 'object') p = {};
      const res = resultOf(row) || {};
      const lines = [];
      lines.push('档位: ' + (rbTaskPreset(row) || '—'));
      lines.push('RH 账号: ' + (rbTaskAccount(row) || '(还没回写, 任务没跑到选号那步)'));
      const rhTaskId = String(res.rb_task_id || p._rb_task_id || p.rb_task_id || '');
      lines.push('RH 任务号: ' + (rhTaskId || '(没建单)'));
      lines.push('退积分链: ' + (String(p.rb_plain || '1') === '0'
        ? '已挂哨兵(任务按设计失败 → 积分原样退回)' : '普通模式(不挂哨兵)'));
      lines.push('通道: ' + (res.free_channel || res.model || '—'));
      if (res.points_used !== undefined && res.points_used !== null) {
        lines.push('本次扣分: ' + res.points_used);
      }
      lines.push('最后进度: ' + (row.progress || '—'));
      return lines.join('\n');
    }
    async function openFailView(row) {
      state.failRow = row;
      state.failChain = [];
      state.failDlg = true;
      state.failChainLoading = true;
      try {
        // 链路事件 = 终态时 bridge 内存快照(最近 30 个终态任务)/运行中任务实时采集
        const r = await callApi('task_chain', row.id);
        const evs = (r && r.ok && r.data && r.data.events) || [];
        state.failChain = Array.isArray(evs) ? evs : [];
      } catch (e) {
        state.failChain = [];
      } finally {
        state.failChainLoading = false;
      }
    }
    async function copyFailDetail() {
      const row = state.failRow;
      if (!row) return;
      state.failCopying = true;
      try {
        const lines = [
          '【失败报告】任务 #' + row.id + ' · ' + ((state.typePages[row.type] || {}).noun || row.type),
          '【一句话总结】' + failSummary(row),
        ];
        const reply = failDoubaoReply(row);
        if (reply) lines.push('【豆包最后回复】' + reply);
        lines.push('【错误信息】' + (row.error || '(无错误信息)'));
        if (state.failChain.length) {
          lines.push('【执行链路】');
          for (const ev of state.failChain) lines.push(`+${ev.t}s [${ev.stage}] ${ev.msg}`);
        }
        (await copyText(lines.join('\n')))
          ? toast('失败报告已复制', 'success')
          : toast('复制失败, 请手动选择文本复制', 'error');
      } finally { state.failCopying = false; }
    }
    async function copyText(text) {
      try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* 回退 */ }
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus(); ta.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      return ok;
    }
    async function copyChatView() {
      state.copying = true;
      try {
        (await copyText(state.chatViewText || ''))
          ? toast('已复制全文, 可直接粘贴', 'success')
          : toast('复制失败, 请在正文里手动选择复制', 'error');
      } finally { state.copying = false; }
    }
    async function copyRow(row) {
      // 列表接口的 prompt 被裁到 400 字(省带宽), 直接复制会拿到半截提示词 ——
      // 没有成片全文时按 id 取一次完整任务。
      let t = resultOf(row).text || '';
      if (!t) {
        t = row.prompt || '';
        try {
          const g = await callApi('task_get', row.id);
          if (g && g.ok && g.data && (g.data.prompt || '').length > (row.prompt || '').length) {
            t = g.data.prompt;
          }
        } catch (e) { /* 取不到就用列表里的(已裁短) */ }
      }
      (await copyText(t)) ? toast('已复制', 'success') : toast('复制失败', 'error');
    }
    async function revealTaskFile(row, key) {
      const files = resultOf(row)[key] || [];
      if (!files.length) return toast('该文件不存在(下载可能未完成)', 'warn');
      const r = await callApi('reveal_path', files[0]);
      if (!r.ok) toast(r.msg || '打开失败', 'error');
    }
    function revealWmTask(row) {
      const j = resultOf(row);
      const f = (j.files_wm && j.files_wm.length ? j.files_wm : j.files) || [];
      if (!f.length) return toast('该文件不存在(下载可能未完成)', 'warn');
      callApi('reveal_path', f[0]).then(r => { if (!r.ok) toast(r.msg || '打开失败', 'error'); });
    }
    async function delTask(row) {
      const r = await callApi('task_delete', row.id);
      if (r.ok) { toast(r.msg || '已删除', 'success'); loadTypeTasks(state.page); loadWorkStats(); }
      else toast(r.msg || '删除失败', 'error');
    }
    async function clearTypeTasks() {
      const yes = await askConfirm({
        title: '一键删除「' + (state.typePages[state.page] || {}).noun + '」记录',
        message: '将清空本页全部「已完成/失败/已取消」的任务记录(进行中的会保留, 已下载的文件不受影响), 继续?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('task_clear', state.page);
      if (r.ok) { toast(r.msg || '已清空', 'success'); loadTypeTasks(state.page); loadWorkStats(); }
      else toast(r.msg || '清空失败', 'error');
    }
    async function loadPaused() {
      const r = await callApi('paused_accounts');
      if (r.ok) state.pausedAccounts = (r.data && r.data.list) || [];
    }
    async function resumeAccount(key) {
      const r = await callApi('resume_account', key);
      if (r.ok) { toast('账号已恢复派发', 'success'); loadPaused(); }
      else toast(r.msg || '恢复失败', 'error');
    }
    function loadWork() {
      loadAccounts(); loadPaused(); loadWorkStats();
      if (!state.taskTimer) {
        state.taskTimer = setInterval(() => {
          // 2026-11-13(性能): 窗口最小化/切后台时跳过轮询, 回前台下一拍自动恢复 ——
          // 后台挂机不再每 3s 白跑一遍任务列表+暂停账号查询
          if (document.hidden) return;
          if (state.view === 'work' && !state.kicked) {
            // 2026-12-23(第三十五批): 菜单角标按类型分开刷新(轻量本地查询)
            loadNavBadges();
            if (isTypePage(state.page)) loadTypeTasks(state.page);
            // RB 的页面(rb_free / rb_tasks)不是 typePage → 以前从不刷新,
            // 任务跑完/失败了列表状态要切菜单才更新(客户 2026-12-16 报的)
            if (isRbFormPage() || state.page === 'rb_tasks') loadRbTasks();
            loadPaused();
            // 2026-11-19 账号健康管理: 账号页停留时健康态/冷却倒计时随轮询自动刷新
            if (state.page === 'accs') loadAccounts();
            // 剧本模式兜底轮询(2026-11-18): script_event 推送丢失时也能刷出最新状态
            if (state.page === 'video') scrTick();
            // 分镜工作台兜底轮询(2026-11-18): sb_event 推送丢失时也能刷出分镜状态
            if (state.page === 'sb') sbTick();
            // 短剧/漫剧兜底轮询(2026-11-19): nv_event 推送丢失时也能刷出章节/大纲状态
            if (state.page === 'manga') mnTick();
            // 2026-12-25(第五十批): 漫剧工作台独立成页 → 兜底轮询跟着新页 key 走
            //   (原来挂在 mnTick 里的 mg.tab==='md' 分支, 拆页后必须单独调 mdTick)
            if (state.page === 'workbench') mdTick();
            // RB国内版任务画布: 节点状态/成片回填(2026-12-14)
            if (isRbFormPage()) {
              // 画布是多镜头视频编排, 只在视频页跑
              if (rbPageKind() === 'video') rbCanvasTick();
              rbFormSmartTick();
            }
          }
        }, 3000);
      }
    }
    // ── 二级菜单(2026-11-19 菜单二级化) ──
    // 页面 key → 所属分组 key(goPage 进子页时自动展开所在分组, 不会让用户找不到当前位置)
    const NAV_PARENT = {};
    state.nav.forEach(n => (n.children || []).forEach(c => { NAV_PARENT[c.key] = n.key; }));
    // 展开状态持久化: localStorage 下次打开保持用户上次的展开习惯; 首次启动默认全收起
    // (2026-11-20 用户反馈: 首次进去全展开显得乱, 默认收起, 点分组标题或进子页自动展开)
    // 2026-11-20(换 key v3): 旧 v2 残留的全展开表作废 —— 老用户也能立即看到"默认收起"
    const NAV_OPEN_LS = 't15_nav_open_v3';
    function navPersist() {
      try { localStorage.setItem(NAV_OPEN_LS, JSON.stringify(state.navOpen)); } catch (e) { /* 无痕模式等 localStorage 不可写时静默 */ }
    }
    function navRestoreOpen() {
      try {
        const saved = JSON.parse(localStorage.getItem(NAV_OPEN_LS) || 'null');
        // 2026-11-20(加固): 只采信值为 boolean 的键 —— 旧版本/扩展写入的字符串 'false'、null 等
        // 脏值会让 !== false 判定失真, 一律忽略回退默认展开, 保证菜单永不隐形
        if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
          state.nav.forEach(n => {
            if (n.children && typeof saved[n.key] === 'boolean') state.navOpen[n.key] = saved[n.key];
          });
        }
      } catch (e) { /* 解析失败走默认全收起 */ }
      // 显式补齐全部分组 key: 缺失/undefined 一律视为收起(2026-11-20 首次默认关)
      state.nav.forEach(n => { if (n.children && state.navOpen[n.key] === undefined) state.navOpen[n.key] = false; });
      // 当前所在分组强制展开: 用户收起后重启回子页, 位置仍然可见
      if (NAV_PARENT[state.page]) state.navOpen[NAV_PARENT[state.page]] = true;
      navPersist();
    }
    // 分组标题点击: 展开/收起手风琴(显式布尔, 不依赖 !undefined 的隐式翻转)
    function toggleGroup(key) {
      state.navOpen[key] = state.navOpen[key] === false;
      navPersist();
    }
    // 2026-12-23(第三十三批): 点分组标题(旗舰组) → 照旧展开/收起, 同时进这个组的首页。
    //   原来点「短剧/漫剧制作」只展开菜单, 底下页面还停在「剧本资产库」页签上,
    //   客户看着就是"两个菜单点出来一模一样"。
    function navGroupClick(n) {
      if (!n) return;
      const first = (n.children && n.children[0]) || null;
      if (n.solo && first) {
        // 2026-12-24(第四十五批): 原来是「切换展开 + 跳第一个子页」, 但 goPage 里
        //   会把所在分组重新展开 → 点了永远收不起来(体检发现的 bug)。
        //   现在: 展开时跳这个组的第一个子页; 已经展开着 → 只收起, 留在当前页。
        const wasOpen = state.navOpen[n.key] !== false;
        toggleGroup(n.key);
        if (wasOpen) return;
        goPage(first.key);
        return;
      }
      toggleGroup(n.key);
    }
    // 分组内是否有当前页(高亮分组标题, 子页藏起来也能看出归属)
    function groupHasOn(n) {
      return !!(n.children && n.children.some(c => c.key === state.page));
    }
    // 侧栏高亮判定(2026-12-22 第十批): 「短剧/漫剧」与「剧本资产库」是同一页(manga)的两个子页签,
    //   收进分组后也要能分别点亮 —— 一级页/二级项统一走这个函数, 两处渲染口径一致。
    function navOn(k) {
      if (state.page === k) return true;
      if (state.page === 'manga' && state.manga) {
        if (k === 'manga') return state.manga.tab !== 'lib' && state.manga.tab !== 'md';
        if (k === 'manga_lib') return state.manga.tab === 'lib';
        if (k === 'md') return state.manga.tab === 'md';
      }
      return false;
    }

    async function fsgLoadDashboard() {
      const f = state.fsg;
      try {
        // 兜底形状: 后端少给一个字段, 模板里 fsg.dash.today.total 就直接 TypeError → 整页渲染崩(白屏)
        f.dash = Object.assign({today: {}, quota: {}, accounts: [], failures: [], batches: []},
                               await fsgCall('dashboard.summary', {}));
      }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadProxies() {
      const f = state.fsg;
      try { const d = await fsgCall('proxy.list', {}); f.proxies = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadRescue() {
      const f = state.fsg;
      try { f.rescue = await fsgCall('rescue.get', {}); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadChat() {
      const f = state.fsg;
      try {
        const d = await fsgCall('chat.conversations', { account_id: f.form.account_id });
        f.conversations = fsgList(d);
        if (f.conversations.length && !f.chatId) f.chatId = f.conversations[0].id;
        if (f.chatId) { const m = await fsgCall('chat.messages', { id: f.chatId }); f.messages = fsgList(m); }
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadStory() {
      const f = state.fsg;
      try { const d = await fsgCall('story.list', {}); f.stories = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadScript() {
      const f = state.fsg;
      try {
        const d = await fsgCall('script.list', {});
        f.scripts = fsgList(d);
        if (!f.scriptId && f.scripts.length) f.scriptId = f.scripts[0].id;
        if (f.scriptId) {
          const s = await fsgCall('script.get', { id: f.scriptId });
          f.scriptSession = s || null;
        }
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgNewChat() {
      const f = state.fsg;
      const d = await fsgDo('chat.new', { account_id: f.form.account_id }, '已新建对话');
      if (d) { f.chatId = d; f.messages = []; await fsgLoadChat(); }
    }
    async function fsgSendChat() {
      const f = state.fsg;
      if (!f.chatText.trim()) return;
      const txt = f.chatText; f.chatText = '';
      const d = await fsgDo('chat.send', { id: f.chatId, account_id: f.form.account_id, text: txt, mode: 'chat' }, '');
      if (d) await fsgLoadChat();
    }
    async function fsgSubmitImage() {
      const f = state.fsg;
      const d = await fsgDo('image.submit', {
        account_id: f.form.account_id, prompt: f.form.prompt,
        model: f.form.image_model || 'doubao-seedream-4-0', ratio: f.form.ratio,
      }, '生图已提交');
      if (d) f.last = d;
    }
    async function fsgCanvasExec() {
      const f = state.fsg;
      const d = await fsgDo('canvas.exec', {
        account_id: f.form.account_id, workspace_id: f.form.workspace_id,
        prompt: f.form.prompt, duration: Number(f.form.duration) || 5, ratio: f.form.ratio,
      }, '画布已提交');
      if (d) f.last = d;
    }
    async function fsgProxyFetch() {
      const f = state.fsg;
      const d = await fsgDo('proxy.fetch', {
        secret_id: f.proxyCfg.secret_id, signature: f.proxyCfg.signature,
        num: Number(f.proxyCfg.num) || 10, area: f.proxyCfg.area,
      }, '代理已取回');
      if (d) { await fsgLoadProxies(); f.proxyCfg.balance = (await fsgCall('proxy.balance', f.proxyCfg).catch(()=>({}))).balance; }
    }
    async function fsgRescueSave() {
      const f = state.fsg;
      await fsgDo('rescue.set', { config: f.rescue }, '救援配置已保存');
    }
    async function fsgStoryCreate() {
      const f = state.fsg;
      const d = await fsgDo('story.create', { name: f.form.name || '未命名项目', source_text: f.form.script || '' }, '项目已创建');
      if (d) { f.storyId = d; await fsgLoadStory(); }
    }
    async function fsgStoryOrganize() {
      const f = state.fsg;
      const d = await fsgDo('story.organize', {
        base_url: f.llm.base_url, api_key: f.llm.api_key, text: f.form.script || '', style: f.form.style,
      }, '分镜已生成');
      if (d) { f.organized = d; f.form.script = f.form.script || ''; }
    }
    async function fsgStoryApply() {
      const f = state.fsg;
      if (!f.organized || !f.organized.scenes) return;
      const d = await fsgDo('story.apply', { id: f.storyId, scenes: f.organized.scenes }, '分镜已保存');
      if (d) await fsgLoadStory();
    }
    async function fsgScriptSend() {
      const f = state.fsg;
      if (!f.scriptText.trim()) return;
      const d = await fsgDo('script.send', {
        id: f.scriptId, text: f.scriptText,
        base_url: f.llm.base_url, api_key: f.llm.api_key,
      }, '');
      if (d) { f.scriptText = ''; f.scriptSession = d; f.scriptId = d.id || f.scriptId; }
    }

    async function fsgLoadBatch() {
      const f = state.fsg;
      try { const d = await fsgCall('batch.queues', {}); f.batches = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgNewBatch() {
      const f = state.fsg;
      const d = await fsgDo('batch.create', { name: f.form.batch_name || '批量队列' }, '队列已创建');
      if (d) { f.batchId = d; await fsgLoadBatch(); }
    }
    async function fsgOpenBatch(id) {
      const f = state.fsg;
      const d = await fsgDo('batch.get', { id: id });
      if (d) { f.batch = d; f.batchId = id; }
    }
    async function fsgBatchTemplate() {
      const f = state.fsg;
      const d = await fsgDo('batch.template', {}, '模板已生成');
      if (d) f.notice = '模板: ' + d.path;
    }
    async function fsgBatchAppend() {
      const f = state.fsg;
      if (!f.batchId) { f.err = '先选一个队列'; return; }
      const d = await fsgDo('batch.append', { queue_id: f.batchId, prompt: f.form.prompt, duration: Number(f.form.duration) || 5 }, '已加入队列');
      if (d) await fsgOpenBatch(f.batchId);
    }
    async function fsgLoadVoice() {
      const f = state.fsg;
      try {
        const r = await fsgCall('voice.roles', {}); f.voiceRoles = fsgList(r);
        const pr = await fsgCall('voice.projects', {}); f.voiceProjects = fsgList(pr);
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgVoiceSaveRole() {
      const f = state.fsg;
      const d = await fsgDo('voice.role.save', { rid: f.voiceRole.id || ('r_' + Date.now()), name: f.voiceRole.name, reference_audio: f.voiceRole.reference_audio, reference_text: f.voiceRole.reference_text, voice_id: f.voiceRole.voice_id }, '角色声音已保存');
      if (d) await fsgLoadVoice();
    }
    async function fsgLoadLibrary() {
      const f = state.fsg;
      try { const d = await fsgCall('library.list', {}); f.libraries = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgNewLibrary() {
      const f = state.fsg;
      const d = await fsgDo('library.create', { name: f.form.lib_name }, '素材库已创建');
      if (d) { f.form.lib_name = ''; await fsgLoadLibrary(); }
    }
    async function fsgLoadOffice() {
      const f = state.fsg;
      try { const d = await fsgCall('office.receipts', { account_id: f.form.account_id }); f.officeReceipts = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgOfficeDetect() {
      const f = state.fsg;
      const d = await fsgDo('office.detect', { reply: f.form.reply }, '');
      if (d) f.officeDetect = d;
    }
    async function fsgLoadTutorial() {
      const f = state.fsg;
      try { const d = await fsgCall('tutorial', {}); f.tutorial = d.sections || []; }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadStudio() {
      const f = state.fsg;
      try {
        const d = await fsgCall('studio.assets', { story_id: f.storyId }); f.studioAssets = fsgList(d);
        const r = await fsgCall('studio.ready', { story_id: f.storyId }); f.studioReady = r;
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgStudioExtract() {
      const f = state.fsg;
      const d = await fsgDo('studio.extract', {
        base_url: f.llm.base_url, api_key: f.llm.api_key, script: f.form.script || '',
      }, '素材已提取');
      if (d) { f.studioAssets = d.assets || []; }
    }
    async function fsgStudioSaveAsset() {
      const f = state.fsg;
      const d = await fsgDo('studio.asset.save', { id: f.storyId, asset: f.studioAsset }, '素材已保存');
      if (d) await fsgLoadStudio();
    }
    async function fsgVoiceGenerated() {
      const f = state.fsg;
      if (f.last && f.last.prompt_id) f.promptId = f.last.prompt_id;
    }
    async function fsgCanvasServeStart() {
      const f = state.fsg;
      const d = await fsgDo('cv.serve_start', {}, '画布服务已启动');
      if (d) { f.cvUrl = d.url; f.cvPort = d.port; }
    }
    async function fsgCanvasServeStop() {
      const f = state.fsg;
      await fsgDo('cv.serve_stop', {}, '画布服务已停止');
      f.cvUrl = ''; f.cvPort = 0;
    }
    async function fsgLoadAccounts() {
      const f = state.fsg;
      try { const d = await fsgCall('account.list', {}); f.accounts = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadTranscript() {
      const f = state.fsg;
      try { const d = await fsgCall('transcript.list', {}); f.transcriptList = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgLoadCanvasLocal() {
      const f = state.fsg;
      try {
        const d = await fsgCall('cv.nodes', {}); f.cvNodes = fsgList(d);
        const p2 = await fsgCall('cv.plugins', {}); f.cvPlugins = p2;
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
      // 画布本地服务(内嵌 infinite-canvas)没起就起一个 —— 进页即用, 不用先点按钮
      if (!f.cvUrl) {
        try {
          const s = await fsgCall('cv.serve_start', {});
          if (s && s.url) { f.cvUrl = s.url; f.cvPort = s.port; }
        } catch (e) { f.err = e && e.message ? e.message : String(e); }
      }
    }
    async function fsgLoadTasks() {
      const f = state.fsg;
      try { const d = await fsgCall('task.list', { limit: 50 }); f.tasks = fsgList(d); }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }

    // ══════════════════════════════════════════════════════════════════════
    // fsg 前端交互: 声明式动作表 + 通用渲染(19 个页面共用)
    // 每个动作 = {label, op, args(), danger?, need?}; need = 需要的表单字段
    // ══════════════════════════════════════════════════════════════════════
    const FSG_FIELDS = {
      fsg_accounts: [
        {k: 'nickname', label: '备注名', ph: '可选'},
        {k: 'cookie', label: 'Cookie', ph: 'Cookie 头串 / JSON / storage_state', type: 'textarea'},
      ],
      fsg_generate: [
        {k: 'account_id', label: '账号', type: 'account'},
        {k: 'model', label: '模型', type: 'select', opts: ['seedance_2.0_fast', 'seedance_2.0_mini']},
        {k: 'ratio', label: '比例', type: 'select', opts: ['9:16', '16:9', '1:1']},
        {k: 'duration', label: '时长(4~15)', type: 'number'},
        {k: 'prompt', label: '提示词', type: 'textarea'},
      ],
      fsg_generate_image: [
        {k: 'account_id', label: '账号', type: 'account'},
        {k: 'model', label: '模型', type: 'select', opts: ['doubao-seedream-4-0', 'doubao-seedream-5-0']},
        {k: 'ratio', label: '比例', type: 'select', opts: ['1:1', '9:16', '16:9']},
        {k: 'prompt', label: '图片描述', type: 'textarea'},
      ],
      fsg_tasks: [],
      fsg_chat: [
        {k: 'account_id', label: '账号', type: 'account'},
        {k: 'text', label: '消息', type: 'textarea'},
      ],
      fsg_storyboard: [
        {k: 'change', label: '变体要改什么', ph: '例如: 打开门, 露出雨中的外廊'},
        {k: 'variant_name', label: '变体名'},
        {k: 'shot_ids', label: '本镜资产ID(逗号分隔)', ph: 'a1,a2'},
      ],
      fsg_canvas: [
        {k: 'account_id', label: '账号', type: 'account'},
        {k: 'workspace_id', label: 'canvas_workspace_id'},
        {k: 'prompt', label: '视频描述', type: 'textarea'},
        {k: 'ratio', label: '比例', type: 'select', opts: ['9:16', '16:9', '1:1']},
        {k: 'duration', label: '时长', type: 'number'},
      ],
      fsg_script_chat: [
        {k: 'base_url', label: '文字模型 base_url', ph: 'http://127.0.0.1:11434/v1'},
        {k: 'api_key', label: 'api_key'},
        {k: 'text', label: '剧本', type: 'textarea'},
      ],
      fsg_proxy: [
        {k: 'secret_id', label: '快代理 secret_id'},
        {k: 'signature', label: 'signature'},
        {k: 'num', label: '取几条', type: 'number'},
        {k: 'area', label: '地区(可选)'},
      ],
      fsg_rescue: [
        {k: 'max_rescue', label: '最大救援次数', type: 'number'},
        {k: 'final_confirm', label: '最终确认次数', type: 'number'},
        {k: 'weekly_quota', label: '周额度', type: 'number'},
      ],
      fsg_transcript: [],
      fsg_settings: [],
      fsg_batch: [
        {k: 'name', label: '队列名'},
        {k: 'prompt', label: '提示词', type: 'textarea'},
        {k: 'duration', label: '时长', type: 'number'},
      ],
      fsg_voice: [
        {k: 'name', label: '角色名'},
        {k: 'reference_audio', label: '参考音频路径'},
        {k: 'reference_text', label: '参考文本'},
        {k: 'voice_id', label: '音色编号'},
        {k: 'comfy_url', label: 'ComfyUI 地址', ph: 'http://127.0.0.1:8188'},
        {k: 'comfy_key', label: 'ComfyUI api_key(可选)'},
      ],
      fsg_library: [
        {k: 'name', label: '素材库名称'},
        {k: 'taskId', label: '任务 ID', type: 'number'},
      ],
      fsg_office: [
        {k: 'reply', label: '豆包回复(识别办公痕迹)', type: 'textarea'},
      ],
      fsg_tutorial: [],
      fsg_dashboard: [],
    };

    const FSG_ACTIONS = {
      fsg_accounts: [
        {label: '导入账号', op: 'account.import', args: () => ({cookie: state.fsg.form.cookie, nickname: state.fsg.form.nickname}), ok: '账号已导入', after: 'fsgLoadAccounts'},
        {label: '校验账号', op: 'account.check', args: () => ({id: state.fsg.selId}), ok: '校验通过', after: 'fsgLoadAccounts'},
        {label: '导出 Cookie', op: 'account.export_cookie', args: () => ({}), ok: '已导出'},
        {label: '删除账号', op: 'account.delete', args: () => ({id: state.fsg.selId}), danger: true, after: 'fsgLoadAccounts'},
      ],
      fsg_generate: [
        {label: '提交生成', op: 'video.submit', args: () => ({account_id: state.fsg.form.account_id, prompt: state.fsg.form.prompt, model: state.fsg.form.model, ratio: state.fsg.form.ratio, duration: Number(state.fsg.form.duration) || 5}), ok: '已提交'},
        {label: '刷新任务', op: 'task.list', args: () => ({}), after: 'fsgLoadTasks'},
      ],
      fsg_generate_image: [
        {label: '提交生图', op: 'image.submit', args: () => ({account_id: state.fsg.form.account_id, prompt: state.fsg.form.prompt, model: state.fsg.form.model, ratio: state.fsg.form.ratio}), ok: '已提交'},
      ],
      fsg_tasks: [
        {label: '停止任务', op: 'task.stop', args: () => ({id: state.fsg.selId}), danger: true, after: 'fsgLoadTasks'},
        {label: '重试任务', op: 'task.retry', args: () => ({id: state.fsg.selId}), after: 'fsgLoadTasks'},
        {label: '重新查询', op: 'task.refetch', args: () => ({id: state.fsg.selId}), after: 'fsgLoadTasks'},
        {label: '查看回执', op: 'task.get', args: () => ({id: state.fsg.selId})},
      ],
      fsg_chat: [
        {label: '新建会话', op: 'chat.new', args: () => ({account_id: state.fsg.form.account_id}), after: 'fsgLoadChat'},
        {label: '发送消息', op: 'chat.send', args: () => ({id: state.fsg.chatId, account_id: state.fsg.form.account_id, text: state.fsg.form.text}), after: 'fsgLoadChat'},
        {label: '停止生成', op: 'chat.stop', args: () => ({id: state.fsg.chatId}), after: 'fsgLoadChat'},
      ],
      fsg_storyboard: [
        {label: '新建项目', op: 'story.create', args: () => ({name: state.fsg.form.name, source_text: state.fsg.form.script}), after: 'fsgLoadStory'},
        {label: '保存资产', op: 'studio.asset.save', args: () => ({id: state.fsg.storyId, asset: state.fsg.studioAsset}), after: 'fsgLoadStudio'},
        {label: '保存换装(需基础角色)', op: 'studio.costume.save', args: () => ({id: state.fsg.storyId, asset: state.fsg.studioAsset}), after: 'fsgLoadStudio'},
        {label: '给资产生图', op: 'studio.asset.generate', args: () => ({id: state.fsg.storyId, asset_id: state.fsg.studioAsset.id, prompt: state.fsg.studioAsset.prompt, account_id: state.fsg.form.account_id}), after: 'fsgLoadStudio'},
        {label: '加场景变体', op: 'studio.scene_variant', args: () => ({id: state.fsg.storyId, scene_id: state.fsg.sceneId, base_asset_id: state.fsg.studioAsset.base_id || state.fsg.studioAsset.id, change: state.fsg.form.change, name: state.fsg.form.variant_name}), after: 'fsgLoadStudio'},
        {label: '换装一致性校验', op: 'studio.outfit_check', args: () => ({scene_no: state.fsg.sceneId, shot: {asset_ids: String(state.fsg.form.shot_ids || '').split(/[,\s]+/).filter(Boolean)}, assets: state.fsg.studioAssets})},
        {label: '整理成分镜', op: 'story.generate_storyboard', args: () => ({id: state.fsg.storyId, base_url: state.fsg.llm.base_url, api_key: state.fsg.llm.api_key, text: state.fsg.form.script, style: state.fsg.form.style}), after: 'fsgLoadStory'},
        {label: '合成整片', op: 'story.compose', args: () => ({id: state.fsg.storyId})},
        {label: '导出交付包', op: 'story.studio.export_package', args: () => ({id: state.fsg.storyId})},
      ],
      fsg_canvas: [
        {label: '启动画布服务', op: 'cv.serve_start', args: () => ({}), ok: '画布服务已启动'},
        {label: '停止画布服务', op: 'cv.serve_stop', args: () => ({}), ok: '已停止'},
        {label: '提交画布任务', op: 'canvas.exec', args: () => ({account_id: state.fsg.form.account_id, workspace_id: state.fsg.form.workspace_id, prompt: state.fsg.form.prompt, ratio: state.fsg.form.ratio, duration: Number(state.fsg.form.duration) || 5}), ok: '已提交'},
        {label: '本地 4K 增强', op: 'canvas.upscale_saved', args: () => ({path: state.fsg.selPath}), ok: '增强完成'},
      ],
      fsg_script_chat: [
        {label: '新建剧本会话', op: 'script.new', args: () => ({base_url: state.fsg.form.base_url}), after: 'fsgLoadScript'},
        {label: '拆成分镜', op: 'script.send', args: () => ({id: state.fsg.scriptId, text: state.fsg.form.text, base_url: state.fsg.form.base_url, api_key: state.fsg.form.api_key})},
      ],
      fsg_proxy: [
        {label: '取 IP', op: 'proxy.fetch', args: () => ({secret_id: state.fsg.form.secret_id, signature: state.fsg.form.signature, num: Number(state.fsg.form.num) || 10, area: state.fsg.form.area}), ok: '已取回', after: 'fsgLoadProxies'},
        {label: '查余额', op: 'proxy.balance', args: () => ({secret_id: state.fsg.form.secret_id, signature: state.fsg.form.signature})},
        {label: '刷新', op: 'proxy.list', args: () => ({}), after: 'fsgLoadProxies'},
      ],
      fsg_rescue: [
        {label: '保存配置', op: 'rescue.set', args: () => ({config: {max_rescue: Number(state.fsg.form.max_rescue) || 3, final_confirm: Number(state.fsg.form.final_confirm) || 1, weekly_quota: Number(state.fsg.form.weekly_quota) || 0}}), ok: '已保存', after: 'fsgLoadRescue'},
        {label: '重置', op: 'rescue.reset', args: () => ({}), ok: '已重置', after: 'fsgLoadRescue'},
      ],
      fsg_transcript: [
        {label: '提取列表', op: 'transcript.list', args: () => ({}), after: 'fsgLoadTranscript'},
      ],
      fsg_settings: [
        {label: '跑 1:1 自检', op: 'selfcheck', args: () => ({}), ok: '自检完成'},
      ],
      fsg_batch: [
        {label: '新建队列', op: 'batch.create', args: () => ({name: state.fsg.form.name}), ok: '队列已创建', after: 'fsgLoadBatch'},
        {label: '加入一条', op: 'batch.append', args: () => ({queue_id: state.fsg.batchId, prompt: state.fsg.form.prompt, duration: Number(state.fsg.form.duration) || 5}), after: 'fsgLoadBatch'},
        {label: '生成 Excel 模板', op: 'batch.template', args: () => ({}), ok: '模板已生成'},
        {label: '暂停', op: 'batch.pause', args: () => ({id: state.fsg.batchId}), after: 'fsgLoadBatch'},
        {label: '继续', op: 'batch.resume', args: () => ({id: state.fsg.batchId}), after: 'fsgLoadBatch'},
        {label: '放弃队列', op: 'batch.abort', args: () => ({id: state.fsg.batchId}), danger: true, after: 'fsgLoadBatch'},
      ],
      fsg_voice: [
        {label: '保存角色声音', op: 'voice.role.save', args: () => ({rid: state.fsg.form.role_id || 'r_' + Date.now(), name: state.fsg.form.name, reference_audio: state.fsg.form.reference_audio, reference_text: state.fsg.form.reference_text, voice_id: state.fsg.form.voice_id}), ok: '已保存', after: 'fsgLoadVoice'},
        {label: '生成配音', op: 'voice.generate', args: () => ({overrides: state.fsg.comfyOverrides || {}}), after: 'fsgVoiceGenerated'},
        {label: '轮询配音产物', op: 'voice.poll', args: () => ({prompt_id: state.fsg.promptId})},
        {label: '保存ComfyUI配置', op: 'comfy.config', args: () => ({save: true, config: {baseURL: state.fsg.form.comfy_url, apiKey: state.fsg.form.comfy_key}}), ok: '已保存'},
        {label: '探测ComfyUI', op: 'comfy.check', args: () => ({}), ok: '服务可用'},
        {label: '查组件', op: 'wm.helper_path', args: () => ({})},
        {label: '本地去水印', op: 'wm.local_repair', args: () => ({path: state.fsg.selPath}), ok: '去水印完成'},
      ],
      fsg_library: [
        {label: '新建素材库', op: 'library.create', args: () => ({name: state.fsg.form.name}), ok: '已创建', after: 'fsgLoadLibrary'},
        {label: '加入任务', op: 'library.add_task', args: () => ({lib_id: state.fsg.selId, task_id: Number(state.fsg.form.taskId) || 0}), after: 'fsgLoadLibrary'},
        {label: '移出任务', op: 'library.remove_task', args: () => ({lib_id: state.fsg.selId, task_id: Number(state.fsg.form.taskId) || 0}), after: 'fsgLoadLibrary'},
        {label: '查看任务', op: 'library.tasks', args: () => ({lib_id: state.fsg.selId})},
        {label: '重命名', op: 'library.rename', args: () => ({lib_id: state.fsg.selId, name: state.fsg.form.name}), after: 'fsgLoadLibrary'},
        {label: '删除', op: 'library.delete', args: () => ({lib_id: state.fsg.selId}), danger: true, after: 'fsgLoadLibrary'},
      ],
      fsg_office: [
        {label: '识别办公痕迹', op: 'office.detect', args: () => ({reply: state.fsg.form.reply})},
        {label: '查看回执', op: 'office.receipts', args: () => ({account_id: state.fsg.form.account_id}), after: 'fsgLoadOffice'},
        {label: '下载作品库原片', op: 'office.download', args: () => ({link: state.fsg.selLink, out_path: state.fsg.selPath}), ok: '已下载'},
      ],
      fsg_tutorial: [],
      fsg_dashboard: [
        {label: '刷新', op: 'dashboard.summary', args: () => ({}), after: 'fsgLoadDashboard'},
      ],
    };

    // fsg 动作表的 after 钩子(2026-12-23 第三十一批):
    // 原来写的是 typeof fsg[a.after] —— fsg 不是 setup 里的变量(状态在 state.fsg),
    //  typeof 走的是属性访问, 会直接抛 ReferenceError: fsg is not defined,
    //  所有带 after 的动作(校验账号/停止任务/新建会话/暂停队列…)点一下就炸, 钩子也从来没跑过。
    const FSG_AFTER = {
      fsgLoadAccounts, fsgLoadTasks, fsgLoadChat, fsgLoadStory, fsgLoadStudio,
      fsgLoadScript, fsgLoadDashboard, fsgLoadBatch, fsgLoadLibrary, fsgLoadOffice,
      fsgLoadProxies, fsgLoadRescue, fsgLoadTranscript, fsgLoadVoice, fsgVoiceGenerated,
    };

    async function fsgAct(a) {
      const f = state.fsg;
      if (!a || !a.op) return;
      if (a.danger && !confirm('确认执行「' + a.label + '」?')) return;
      f.err = ''; f.notice = '';
      let args = {};
      try { args = a.args ? a.args() : {}; } catch (e) { f.err = String(e); return; }
      f.busy = true;
      try {
        const r = await fsgCall(a.op, args);
        if (a.ok) f.notice = a.ok;
        f.last = r;
        if (a.after && typeof FSG_AFTER[a.after] === 'function') await FSG_AFTER[a.after]();
      } catch (e) {
        f.err = e && e.message ? e.message : String(e);
      } finally { f.busy = false; }
    }

    // ── fsg(豆包飞书账号)模块 ────────────────────────────────────────────────
    let fsgTimer = null;

    async function fsgCall(op, payload) {
      const r = await callApi('fsg', op, JSON.stringify(payload || {}));
      if (r && r.ok === false) throw new Error(r.error || r.msg || '操作失败');
      return (r && r.data !== undefined) ? r.data : r;
    }
    function fsgList(d) {
      return Array.isArray(d) ? d : ((d && d.list) || []);
    }
    async function fsgEnter() {
      const f = state.fsg;
      f.err = ''; f.busy = true;
      try {
        const meta = await fsgCall('meta', {});
        f.menu = meta.menu || []; f.meta = { version: meta.version, build: meta.build };
        if (f.page === 'fsg_accounts') await fsgLoadAccounts();
        else if (f.page === 'fsg_tasks' || f.page === 'fsg_dashboard') await fsgLoadTasks();
        else if (f.page === 'fsg_settings') await fsgLoadSettings();
      } catch (e) { f.err = e && e.message ? e.message : String(e); }
      finally { f.busy = false; }
    }
    async function fsgLoadSettings() {
      const f = state.fsg;
      try { const d = await fsgCall('settings.get', {}); f.settings = d || {}; }
      catch (e) { f.err = e && e.message ? e.message : String(e); }
    }
    async function fsgDo(op, payload, okMsg) {
      const f = state.fsg;
      f.err = ''; f.notice = ''; f.busy = true;
      try {
        const d = await fsgCall(op, payload || {});
        if (okMsg) f.notice = okMsg;
        f.last = d;
        return d;
      } catch (e) { f.err = e && e.message ? e.message : String(e); return null; }
      finally { f.busy = false; }
    }
    async function fsgImportAccount() {
      const f = state.fsg;
      if (!f.form.cookie.trim()) { f.err = '请粘贴 Cookie'; return; }
      const d = await fsgDo('account.import', { cookie: f.form.cookie, nickname: f.form.nickname }, '账号已导入');
      if (d) { f.form.cookie = ''; f.form.nickname = ''; await fsgLoadAccounts(); }
    }
    async function fsgCheckAccount(id) {
      const d = await fsgDo('account.check', { id: id }, '账号校验通过');
      if (d) await fsgLoadAccounts();
    }
    async function fsgDeleteAccount(id) {
      const a = (state.fsg.accounts || []).find(x => x.id === id) || {};
      const yes = await askConfirm({ title: '删除账号', danger: true, okText: '删除',
        message: '删除账号「' + (a.nickname || ('账号#' + id)) + '」? 只删本机登录记录, '
               + '删了要用这个号生成视频得重新扫码登录。' });
      if (!yes) return;
      const d = await fsgDo('account.delete', { id: id }, '账号已删除');
      if (d) await fsgLoadAccounts();
    }
    // 导出全部 Cookie = 把所有账号的登录凭据明文写文件, 必须先确认
    async function fsgExportCookies() {
      const n = (state.fsg.accounts || []).length;
      const yes = await askConfirm({ title: '导出 Cookie', danger: true, okText: '导出',
        message: '会把 ' + n + ' 个账号的 Cookie 明文导出到文件, 给别人就等于把登录权也给了。确定导出?' });
      if (!yes) return;
      await fsgAct(FSG_ACTIONS.fsg_accounts[2]);
    }
    // 2026-12-04(网页登录): 与 1.2.6 参考软件一致 —— 打开独立 Chrome 登录窗口,
    // 用户扫码后自动检测登录态、抓 Cookie/指纹落库(login_type=scan), 不只能导 CK。
    // 超时保留同一窗口, 再点「继续等待扫码」复用会话, 不会重复开窗口/重复建号。
    async function fsgWebLogin() {
      const f = state.fsg;
      if (f.scanWaiting) { fsgWebCancel(); return; }   // 等待中再点 = 取消(不再单独放"取消登录"按钮)
      f.err = ''; f.notice = '';
      if (!f.scanKey) f.scanKey = 'scan_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
      const key = f.scanKey;
      f.scanWaiting = true; f.busy = true;
      try {
        const st = await fsgCall('session.start', { key: key });
        f.last = st;
        const s0 = (st && st.state) || {};
        f.notice = s0.qr
          ? '二维码已弹出, 请用豆包/飞书 App 扫码; 或用弹窗里的其它登录方式'
          : '登录窗口已打开, 请在窗口里用手机号/飞书/抖音/扫码任选一种登录';
        toast('豆包登录窗口已打开(切到其它窗口时会跑到后面, 再点一次「打开登录窗口」能拉回来)', 'info');
      } catch (e) {
        f.scanWaiting = false; f.busy = false; f.scanKey = '';
        f.err = e && e.message ? e.message : String(e);
        return;
      }
      f.busy = false;
      // 后台等登录(不锁界面): 1.2.6 同款做法, 检测到登录即落库后刷新账号表。
      // 全部回调都核对 key: 用户中途取消/重开时, 旧会话的迟到结果不会串到新尝试上
      fsgCall('session.login_wait', { key: key, timeout: 180 }).then(async (r) => {
        if (f.scanKey !== key) return;
        f.last = r;
        f.notice = '扫码登录成功' + (r && r.nickname ? '（' + r.nickname + '）' : '')
          + (r && r.account_id ? ', 账号 #' + r.account_id + ' 已加入账号池, 登录窗口已自动关闭' : ', 账号已加入账号池');
        f.form.cookie = ''; f.form.nickname = '';
        f.scanKey = '';
        await fsgLoadAccounts();
      }).catch((e) => {
        if (f.scanKey !== key) return;   // 已取消: 迟到超时不算错误
        f.err = (e && e.message ? e.message : String(e))
          + '（登录窗口仍开着, 扫码完成后再点「继续等待扫码」即可）';
      }).finally(async () => {
        if (f.scanKey === key) f.scanWaiting = false;
        if (!f.scanKey) {
          try { await fsgCall('session.close', { key: key }); } catch (e2) { /* 窗口已关 */ }
        }
      });
    }
    // 登录窗口跑到后台了 → 拉回最前
    async function fsgBringFront() {
      const f = state.fsg;
      if (!f.scanKey) { toast('登录窗口没开', 'warn'); return; }
      try {
        await fsgCall('session.bring_front', { key: f.scanKey });
        toast('已把豆包登录窗口拉到最前', 'info');
      } catch (e) {
        toast((e && e.message) || '拉回窗口失败', 'error');
      }
    }
    async function fsgWebCancel() {
      const f = state.fsg;
      if (!f.scanKey) return;
      const key = f.scanKey;
      f.scanKey = ''; f.scanWaiting = false;
      await fsgDo('session.close', { key: key }, '已关闭登录窗口');
    }
    // ── 二次确认: 只查原对话 / 在原对话追问一次 ────────────────────────────
    // 1.2.6: 「继续检查原对话」「正在原对话确认生成」「不会重复发送」
    // 任务状态 → 中文(1:1 复刻 fsg_tasks.status 的语义)
    const FSG_TASK_STATUS = {
      0: {t: '待提交', c: 'st-wait'}, 1: {t: '已提交', c: 'st-send'},
      2: {t: '已完成', c: 'st-ok'},   3: {t: '失败', c: 'st-err'},
      4: {t: '待确认', c: 'st-wait'}, 5: {t: '生成中', c: 'st-send'},
      6: {t: '待验证', c: 'st-wait'},
    };
    function fsgTaskStatus(st) {
      const s = FSG_TASK_STATUS[Number(st)] || {t: ('状态' + st), c: 'st-wait'};
      return s;
    }
    // 账号添加进行中: 这一页的其他账号操作都不能再点(避免连点/状态串)
    function fsgAdding() { return state.fsg.busy || state.fsg.scanWaiting; }
    async function fsgTaskPoll(id) {
      const f = state.fsg;
      const d = await fsgDo('task.poll', { id: id }, '');
      if (!d) return;
      const p = (d.poll || {});
      f.notice = p.note || ('原对话阶段: ' + (p.stage || '—'));
      if (p.url) f.notice = '已在原对话里认到成片: ' + p.url;
      await fsgLoadTasks();
    }
    async function fsgTaskRescue(id) {
      const f = state.fsg;
      const d = await fsgDo('video.rescue_send', { id: id }, '');
      if (!d) return;
      if (d.ok) {
        f.notice = '第 ' + d.level + ' 次救援已发进原对话: ' + (d.message || '')
          + '(还能追问 ' + (d.budget_left || 0) + ' 次)';
      } else {
        f.err = d.message || '救援没发出去';
      }
      await fsgLoadTasks();
    }
    // ── 办公(飞书): 在豆包网页里点确认 → 取作品库原片 ──────────────────────
    async function fsgOfficeConfirm() {
      const f = state.fsg;
      const conv = (f.officeConv || '').trim();
      if (!conv) { f.err = '需要原对话 id(从豆包网页地址栏复制)'; return; }
      const aid = (f.accounts && f.accounts[0] && f.accounts[0].id) || 0;
      const d = await fsgDo('office.confirm', { account_id: aid, conversation_id: conv },
        '已确认并保存作品库原片');
      if (d) { f.last = d; await fsgLoadOffice(); }
    }
    async function fsgOfficeActionBar() {
      const f = state.fsg;
      const aid = (f.accounts && f.accounts[0] && f.accounts[0].id) || 0;
      const d = await fsgDo('office.action_bar', { account_id: aid }, '');
      if (d) { f.officeActionBar = d; f.notice = d.has_office ? '这个账号有办公(飞书)通道' : '这个账号没有办公通道'; }
    }
    async function fsgOfficeSelectMode() {
      const f = state.fsg;
      const aid = (f.accounts && f.accounts[0] && f.accounts[0].id) || 0;
      const d = await fsgDo('office.select_mode', { account_id: aid, mode: '工作' }, '');
      if (d) { f.last = d; f.notice = d.ok ? ('已切到「' + (d.mode || '工作') + '」通道') : ('切换失败: ' + (d.why || '')); }
    }
    // 素材授权确认: 用回复里的 officeInteractionAskBlock 走原版真端点
    async function fsgMaterialConfirm() {
      const f = state.fsg;
      const blk = (f.officeDetect && f.officeDetect.ask_block) || null;
      if (!blk) { f.err = '这段回复里没有可确认的交互块'; return; }
      const aid = (f.accounts && f.accounts[0] && f.accounts[0].id) || 0;
      await fsgDo('material.confirm', { account_id: aid, block: blk }, '授权已确认');
    }
    async function fsgSubmitVideo() {
      const f = state.fsg;
      if (!f.form.prompt.trim()) { f.err = '请填写生成描述'; return; }
      const d = await fsgDo('video.submit', {
        account_id: f.form.account_id, prompt: f.form.prompt, model: f.form.model,
        ratio: f.form.ratio, duration: Number(f.form.duration) || 5, refs: [],
      }, '已提交, 等待回执');
      if (d) { f.last = d; await fsgLoadTasks(); }
    }
    async function fsgSelfCheck() {
      const f = state.fsg;
      const d = await fsgDo('selfcheck', {}, '');
      if (d) {
        f.selfcheckMsg = (d.pass ? '1:1 自检通过: ' : '自检有偏差: ') +
          '逐字节 ' + (d.byte_exact_ok) + '/' + (d.byte_exact_ok + d.byte_exact_bad) +
          ', 行为失败 ' + (d.behavior_fails);
      }
    }

    // 页头标题(2026-12-24 第四十五批): 「② 写小说/剧本」页里还有「角色场景道具」页签,
    //   页头一直写 ② → 客户在④里却看着②的标题, 以为自己在错的地方。按当前页签给名字。
    function pageTitle() {
      const p = state.page;
      if (p === 'manga' && state.manga && state.manga.tab === 'lib') {
        return state.pageNames['manga_lib'] || '④ 角色场景道具';
      }
      // 2026-12-25(第五十批): 漫剧工作台独立成页 → 页头按新页 key 取名
      if (p === 'workbench') {
        return state.pageNames['workbench'] || '短剧/漫剧工作台';
      }
      return state.pageNames[p] || '';
    }

    function goPage(p, skipDsdGuard) {
      // 2026-12-25(第五十批): 旧菜单键 'md'(漫剧工作台原是 manga 页的 md 子页签)已下线,
      //   新顶级菜单键 = 'workbench'; 老链接 / 代理后台存量排序里还留着 'md' 的当别名映射过去。
      if (p === 'md') p = 'workbench';
      // 2026-12-22(第十批): 带货↔探店是两个业务, 切换会把当前进度(图/卖点/分镜)整个清空 ——
      //   原来一点就没, 客户白干。现在有内容时先问一句, 不确认就不换页。
      if (!skipDsdGuard && (p === 'dsd' || p === 'tds') && state.page !== p && state.dsd.kind !== p
          && (state.dsd.images.length || state.dsd.points || state.dsd.shots.length)) {
        dsdAskSwitch(p);
        return;
      }
      // 2026-12-22(第十一批): 换页默认清掉上一条接力横幅(跳转点会在 goPage 之后重新写上)
      state.handoff = null;
      // 2026-12-20: 被代理隐藏的菜单进不去(当前页刚好被隐藏 → 拉回可见页)
      if (navPageHidden(p)) {
        toast('该功能已被隐藏', 'warn');
        state.page = navFallbackPage();
        return;
      }
      // 2026-12-11: 短剧/漫剧制作 与 剧本资产库 共用同一页(不同子页签)。
      // 同页再点另一个入口时不能直接 return, 得把子页签切回去,
      // 否则点「短剧/漫剧制作」还停在「剧本资产库」页签上。
      if (state.page === p) {
        if (p === 'manga') { state.manga.tab = 'novel'; }
        else if (p === 'manga_lib') { state.manga.tab = 'lib'; }
        // 2026-12-25(第五十批): 再点一次「短剧/漫剧工作台」回到项目总览(第一屏)
        else if (p === 'workbench') {
          state.md.tab = 'list'; state.md.pid = 0; state.md.detail = null;
          mdOverview();
        }
        return;
      }
      // 智能字幕/切片/工具箱是独立菜单组件: 互相切换不共享已选源文件(2026-11-20 修复串台)
      if (TS_PAGES.includes(state.page) && TS_PAGES.includes(p)) { tsSaveFile(state.page); tsLoadFile(p); }
      assetClose();                    // 「引入素材」浮层别飘到别的页上去
      state.page = p;
      // 2026-12-23(第四十三批): 停在个人中心时自动刷新生效单价(代理改价后不用重登/不用退页)
      powerAutoRefresh(p === 'profile');
      // 二级菜单: 进子页自动展开所在分组(用户手动收起后点侧栏其它入口也能看到当前位置)
      const parent = NAV_PARENT[p];
      if (parent && !state.navOpen[parent]) { state.navOpen[parent] = true; navPersist(); }
      // 付费 H3/Seedance 页面: 进页刷新一次生效单价(代理改价后无需重登)
      if (p === 'ai_h3' || p === 'ai_h3s' || p === 'ai_h3s25' || p === 'ai_h3s26'
          || p === 'ai_happywan' || p === 'ai_pixverse') loadPowerSummary();
      // 2026-12-06: 无限量视频专区 —— 档位由中转下发, 进页拉一次(每次进页刷新, 档位变了立刻生效)
      if (p === 'drama') drEnter();
      // 2026-12-25(第五十批): 视频反推剧本页初始化(拉配置 + 历史 + 生效单价)
      if (p === 'vrev') vrevEnter();
      // 2026-12-25(第五十二批): 进「小说内容下载」页拉一次书源 + 任务列表
      if (p === 'novel_dl') nvEnter();
      // 第二十三批: 剧集工作台进页拉一次总览(剧集库 + 各集进度)
      if (p === 'sb_series') sbSeriesOvLoad();
      // 剧本资产库: 跳到短剧/漫剧页的「剧本资产库」子页(独立菜单 → 同页不同 tab)
      // 2026-12-23(第三十四批): 这里原来直接 return, 一个接口都不调 ——
      //   客户从侧栏点「剧本资产库」进去看到的是空页面(左栏"还没有带资产的剧本"、
      //   右栏"素材库还是空的"), 像是功能坏了。剧本清单 + 素材一起拉。
      if (p === 'manga_lib') { state.manga.tab = 'lib'; state.page = 'manga'; mnLibEnter(); return; }
      // 2026-12-25(第五十批): 漫剧工作台已是独立顶级菜单(page key='workbench'),
      //   不再是 manga 页的 md 子页签。进入的第一屏 = 项目总览(先建短剧/漫剧),
      //   绝不能一进来就落在「角色场景道具」页 —— 那是用户明确骂过的点。
      if (p === 'workbench') {
        state.page = 'workbench';
        state.md.tab = 'list'; state.md.pid = 0; state.md.detail = null;
        mdEnter();
        return;
      }
      // 2026-12-23(第三十三批): 「短剧/漫剧制作」和「剧本资产库」是同一页的两个子页签。
      //   从别的页面进来时必须把页签拨回默认(写小说) —— 否则点「短剧/漫剧制作」
      //   看到的还是上次的「剧本资产库」页签, 客户反馈"两个菜单点出来一模一样"。
      if (p === 'manga') { state.manga.tab = 'novel'; }
      // 2026-12-13: RB工作流 —— 平台页带入该平台, 拉账号/模型/开关
      if (p && p.indexOf('rb_') === 0) {
        const plat = RB_PLATFORM_PAGE[p] || '';
        if (plat) state.rb.platform = plat;
        loadRbConfig();
        // 2026-12-22(第十三批): RB 任务页(rb_video/rb_image/rb_intl_*)下面会按平台再拉一次账号列表,
        //   这里这次是纯浪费(RB 子页来回切一次就多一个请求, 页面发木) → 这两页跳过。
        if (!isRbFormPage()) loadRbAccounts();
        if (p === 'rb_flows') loadRbAllModels();
        if (p === 'rb_tasks') loadRbTasks();
        // 2026-12-19: RB 国内版任务拆成「RB任务-视频 / RB任务-图片」两个页面
        //   进页拉本地 H3 预设档位 + 任务列表(额度展示已下线), 并把档位切到本页那一类
        if (isRbFormPage()) {
          state.rb.platform = rbFormPlatform();
          loadRbTasks();
            // 2026-12-18: 下拉里要列出可用的 RH 账号(含今日用量/封号状态)
            loadRbAccounts(state.rb.platform);
          if (rbPageKind() === 'video') rbCanvasLoad();
          // 档位跟着页面走(视频页只给视频档, 图片页只给图片档)
          loadRbPresets().then(function () { rbFormPresetSync(); });
        }
        // RB 平台页进页体检一次(登录态/额度), 不健康的在账号池里显示「重新登录」
        if (plat) rbHealthCheck();
      }
      if (p === 'ai_xcdh') loadXcdhPresets(true);
      if (p === 'ai_xcdh' || p === 'ai_xcdh_img' || p === 'ai_agnes') {
        loadXcdhSub(true).then(() => {
          // 2026-12-12(用户要求): 无限量专区下面这三个菜单不卡卡密激活, 只看套餐 ——
          // 买过套餐直接进页面, 没买过就弹出套餐让他选一个买(算力付款)。
          // 状态没拉到(网络/服务异常)不弹: 那会让客户以为"没套餐可买"。
          if (state.xcdhSub.loaded && !state.xcdhSub.active) { xcdhSubOpen(); return; }
          // 2026-12-07: 共享账号进视频专区提示升级独立账号(可关闭)
          if (p === 'ai_xcdh') xcdhSharedCheck();
        });
      }
      if (isTypePage(p)) { loadAccounts(); loadTypeTasks(p); }
      else if (p === 'home') { loadAccounts(); loadPaused(); loadWorkStats(); }
      else if (p === 'accs') { loadAccounts(); loadPaused(); }
      else if (p && p.indexOf('fsg_') === 0) {
        state.fsg.page = p; fsgEnter();
        // 每页各自的 loader(声明式表驱动)
        const L = {
          fsg_dashboard: fsgLoadDashboard, fsg_accounts: fsgLoadAccounts,
          fsg_tasks: fsgLoadTasks, fsg_chat: fsgLoadChat, fsg_storyboard: fsgLoadStory,
          fsg_script_chat: fsgLoadScript, fsg_proxy: fsgLoadProxies,
          fsg_rescue: fsgLoadRescue, fsg_transcript: fsgLoadTranscript,
          fsg_settings: null, fsg_batch: fsgLoadBatch,
          fsg_voice: fsgLoadVoice, fsg_library: fsgLoadLibrary,
          fsg_office: fsgLoadOffice, fsg_tutorial: fsgLoadTutorial,
          fsg_generate: fsgLoadAccounts, fsg_generate_image: fsgLoadAccounts,
          fsg_canvas: fsgLoadCanvasLocal,
        };
        if (L[p]) L[p]();
        if (p === 'fsg_storyboard') fsgLoadStudio();
        // 任务页自动轮询(3 秒)
        if (fsgTimer) { clearInterval(fsgTimer); fsgTimer = null; }
        if (p === 'fsg_tasks') fsgTimer = setInterval(() => fsgLoadTasks(), 3000);
      }
      // 2026-12-23(第四十三批): 进个人中心**强制**拉最新生效单价 —— 原来不 force,
      //   60 秒 TTL 内进页面拿到的还是旧价, 代理刚改完价客户切进来看到的仍是旧数字。
      else if (p === 'profile') { loadPowerSummary(true); loadPowerLogs(); loadXcdhSub(true); }
      else if (p === 'remake') { rkxEnter(); }
      // 2026-11-05(无限画布): 拉配置 + 绑定全局指针监听
      // 2026-11-06(流程收口): 空画布不再自动铺镜头, 先弹「新建画布」命名创建
      else if (p === 'canvas') { cvEnter(); }
      // 2026-11-12(视频模板库): 首次进入拉全量模板(之后前端缓存, 手动刷新才重拉)
      else if (p === 'vtpl') { vtEnter(); }
      // 2026-11-14(视频拼接): 每次进入都校验本地 ffmpeg + 拉最新任务列表
      else if (p === 'merge') { mgEnter(); }
      // 2026-11-17(智能字幕/切片/工具箱): 每次进入都校验本地组件 + 拉任务列表
      else if (p === 'subtitle' || p === 'slice' || p === 'tools') { toolEnter(); }
      // 2026-11-20(短视频解析): 回页补拉解析记录
      else if (p === 'svparse') { svpHist(); }
      // 2026-11-18(剧本分镜): 拉作品列表(工作台开着回来还在原作品里)
      else if (p === 'sb') { sbEnter(); }
      // 2026-11-19(短剧/漫剧): 小说创作 + 漫剧作品 + 剧本资产库(JingpinAI 同源)
      else if (p === 'manga') { mnEnter(); }
      // 2026-11-25(短剧向导): 带货短剧/探店短剧 3 步向导(切换 kind 时重置流程)
      else if (p === 'dsd' || p === 'tds') { dsdEnter(p); }
      if (p === 'bv') bvEnter();
    }

    // ── 爆品复刻(2026-11-04): 全流程交互 ──
    // 分工: 计费/Qwen拆解/image-01重绘全在服务端(EXE 不碰 AI 密钥, 不做音频);
    // EXE 只做: 选视频 → 上传 → 嵌入式 Chromium canvas 截帧(失败走服务端 ffmpeg 兜底)
    // → 重绘产物下载落本机 → 本地历史持久化(数据/图片都在用户电脑, 随时复用)。
    async function rkxEnter() {
      if (!state.rkx.cfg) {
        const r = await callApi('remake_config');
        if (r.ok) state.rkx.cfg = r.data;
      }
      rkxHistory();
      if (state.rkx.mode === 'batch') rkxBatchList();   // 批量模式下回来补拉作业列表
      // P50(2026-12-25): 后台复刻任务 —— 列表常驻, 进页面补拉一次 + 兜底轮询
      rkxJobList();
      if (!state.rkx.jobEngines || !Object.keys(state.rkx.jobEngines).length) rkxJobEngines();
      rkxJobTimerOn();
    }
    async function rkxHistory() {
      state.rkx.histLoading = true;
      const r = await callApi('remake_local_list');
      state.rkx.histLoading = false;
      if (r.ok) {
        state.rkx.history = (r.data && r.data.items) || [];
        // 分页保护: 记录变少(删除/清理)后当前页越界时回退到最后一页
        const pages = Math.max(1, Math.ceil(state.rkx.history.length / (state.rkx.histSize || 10)));
        if (state.rkx.histPage > pages) state.rkx.histPage = pages;
      }
    }
    // 放弃当前会话(token 已产生且还没结单时, 给服务端回写一个 failed 终态)
    function rkxAbandonIfNeeded() {
      const rk = state.rkx;
      if (rk.anl && rk.anl.token && rk.stage !== 'done') {
        callApi('remake_finish', rk.anl.token, false, '用户重新开始');
      }
    }
    // loading 框计时(2026-11-04 问题3): 流程进行中每秒跳动, 结束即停
    function rkxTickStart() {
      const rk = state.rkx;
      rk.stageStart = Date.now();
      rk.elapsed = 0;
      rkxTickStop();
      rk._tick = setInterval(() => {
        rk.elapsed = Math.floor((Date.now() - rk.stageStart) / 1000);
      }, 1000);
    }
    function rkxTickStop() {
      const rk = state.rkx;
      if (rk._tick) { clearInterval(rk._tick); rk._tick = null; }
    }
    // 清空整个复刻会话(静默版: 完成/「使用」跳转后调用, 无需确认/守卫)
    function rkxClearSession() {
      rkxTickStop();
      const rk = state.rkx;
      rk.video = null; rk.up = null; rk.anl = null; rk.frames = [];
      rk.stage = ''; rk.stageMsg = ''; rk.elapsed = 0;
      rk.name = '';   // 会话即用即清: 复刻名称已随本单落库, 不清会残留到下一单
    }
    async function rkxPickVideo() {
      const rk = state.rkx;
      if (rk.stage === 'uploading' || rk.stage === 'analyzing' || rk.capturing || rk.redrawing) {
        return toast('当前流程进行中, 请稍候', 'warn');
      }
      const r = await callApi('remake_pick_video');
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = r.data && r.data.item;
      if (!it) return;                       // 用户取消选择
      rkxAbandonIfNeeded();
      rk.video = it;
      rk.up = null; rk.anl = null; rk.frames = [];
      rk.stage = ''; rk.stageMsg = '';
      rkxRunBackground();                    // P50-RKJOB 选完即转后台任务(不卡前台页面)
    }
    async function rkxRun() {
      const rk = state.rkx;
      if (!rk.video) return toast('请先选择爆品视频', 'warn');
      rkxTickStart();
      // ── ① 上传(multipart 流式, 大视频 1-2 分钟; 被拦时 ≤16MB 自动 b64 兜底) ──
      rk.stage = 'uploading';
      rk.stageMsg = '视频上传中, 大视频可能需要 1-2 分钟…';
      const r1 = await callApi('remake_upload_video', rk.video.path);
      if (!r1.ok) { rkxClearSession(); return toast(r1.msg || '视频上传失败', 'error'); }
      rk.up = r1.data;
      // ── ② Qwen 拆解(按次计费在服务端, 失败自动全额退款) ──
      rk.stage = 'analyzing';
      rk.stageMsg = 'AI 正在看片拆解镜头, 约 10-60 秒, 请勿关闭窗口…';
      const r2 = await callApi('remake_analyze_video', rk.up.file, rk.up.duration || 0);
      if (!r2.ok) { rkxClearSession(); return toast(r2.msg || '拆解失败(未扣算力)', 'error'); }
      rk.anl = Object.assign({ video_file: rk.up.file, video_url: rk.up.url }, r2.data);
      rk.frames = (r2.data.timestamps || []).map(t => ({
        ts: t.ts, desc: t.desc || '', status: 'wait', url: '', srv: false, msg: '',
      }));
      rk.stage = 'frames'; rk.stageMsg = '正在截取 ' + rk.frames.length + ' 个关键帧…';
      // ── ③ 自动截帧 → ④ 自动 AI 重绘(免二次确认, 全程一个 loading 框) ──
      rkxSetVideoSrc(rk.up.url);
      await rkxCaptureAll();
      const okFrames = rk.frames.filter(f => f.status === 'ok' && f.url);
      if (!okFrames.length) {
        // 一帧都没截到: 结单 + 记失败历史, 让列表给出明确反馈
        rk.stage = ''; rk.stageMsg = '';
        rkxTickStop();
        callApi('remake_finish', rk.anl.token, false, '截帧全部失败');
        callApi('remake_local_fail', rk.anl.token, rk.name, rk.video.name, '截帧全部失败, 请换一条视频重试');
        state.rkx.histPage = 1;
        rkxHistory();
        toast('截帧全部失败, 已记录到历史', 'error');
        return;
      }
      rkxRedraw();                           // 自动进入 AI 重绘
    }

    // ═══════════ 后台复刻任务队列(2026-12-25 · P50 第五十批) ═══════════
    // 单条复刻不再在前台同步跑: 选完视频即入队(remake_job_start), 全链在
    // 客户端后台线程执行, 前台只展示进度; 复刻页下方「正在运行中的任务」列表
    // 常驻, 可取消/重试/删除, 成功后点「使用」→ 复用 engSelOpen 选引擎直接走完。
    async function rkxRunBackground() {
      const rk = state.rkx;
      if (!rk.video) return toast('请先选择爆品视频', 'warn');
      if (rk.jobStarting) return toast('上一个任务正在发起中, 请稍候', 'warn');
      rk.jobStarting = true;
      try {
        const r = await callApi('remake_job_start', rk.video.path,
                                rk.video.name || '', rk.name || '');
        if (!r.ok) return toast(r.msg || '发起失败', 'error');
        const job = (r.data && r.data.job) || {};
        rk.jobId = job.id || 0;
        rk.jobOverlayHide = false;        // 新任务 → 重新显示遮罩(带「转后台运行」)
        if (job.id) {
          const idx = rk.jobs.findIndex(x => x.id === job.id);
          if (idx >= 0) rk.jobs.splice(idx, 1, job); else rk.jobs.unshift(job);
        }
        rk.video = null;                  // 会话交给后台, 前台回初始态
        rk.stage = ''; rk.stageMsg = '';
        toast('已转入后台队列 · 下方「正在运行中的任务」可看进度', 'success');
        rkxJobTimerOn();
      } finally { rk.jobStarting = false; }
    }
    // 任务列表(事件推送 + 兜底轮询共用同一份数据)
    async function rkxJobList() {
      const rk = state.rkx;
      rk.jobLoading = true;
      try {
        const r = await callApi('remake_job_list');
        if (r.ok) rk.jobs = (r.data && r.data.jobs) || [];
      } finally { rk.jobLoading = false; }
    }
    // 兜底轮询: 只在有任务在跑时继续, 空转就停(离开页面也不会空转)
    function rkxJobTimerOn() {
      const rk = state.rkx;
      if (rk.jobTimer) return;
      rk.jobTimer = setInterval(() => rkxJobTick(), 5000);
    }
    function rkxJobTick() {
      const rk = state.rkx;
      if (!rk.jobTimer) return;
      const busy = rk.jobs.some(j => j && (j.status === 'queued' || j.status === 'running'));
      if (!busy) { clearInterval(rk.jobTimer); rk.jobTimer = null; return; }
      rkxJobList();
    }
    // 引擎 → 任务类型: 桥层下发(单一来源 = bridge.LJ_ENGINE_TYPE), 前端不另造映射
    async function rkxJobEngines() {
      const r = await callApi('remake_job_engines');
      if (r.ok && r.data && r.data.engines) state.rkx.jobEngines = r.data.engines;
    }
    function rkxJobType(engine) {
      const m = state.rkx.jobEngines || {};
      return (m[engine] && m[engine].type) || '';
    }
    // 状态徽标(状态机与 bridge 端一致)
    function rkxJobStatus(st) {
      return { queued: { cls: '', txt: '排队中' }, running: { cls: 'run', txt: '执行中' },
               succeeded: { cls: 'ok', txt: '已完成' }, failed: { cls: 'bad', txt: '失败' },
               canceled: { cls: '', txt: '已取消' } }[st] || { cls: '', txt: st || '未知' };
    }
    function rkxJobElapsed(j) {
      const s = Math.max(0, Math.floor(Number((j && j.elapsed) || 0)));
      return s >= 60 ? (Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒') : (s + ' 秒');
    }
    // 「转后台运行」: 收掉全屏遮罩, 任务照跑(照 xcdhOptOverlayBack / scrOverlayBack 同款)
    function rkxJobBack() {
      const rk = state.rkx;
      rk.jobOverlayHide = true;
      toast('已转后台运行, 可在下方「正在运行中的任务」查看进度', 'info');
    }
    async function rkxJobCancel(j) {
      const yes = await askConfirm({ title: '取消复刻任务',
        message: '取消后不再继续(已产生的扣费按服务端规则退)。确定取消「'
                 + (j.name || ('#' + j.id)) + '」吗?', okText: '取消', danger: true });
      if (!yes) return;
      const r = await callApi('remake_job_cancel', j.id);
      if (!r.ok) return toast(r.msg || '取消失败', 'error');
      toast(r.msg || '正在取消', 'info');
    }
    async function rkxJobDelete(j) {
      const yes = await askConfirm({ title: '删除复刻任务',
        message: '删除这条任务记录(已写入「复刻记录」的重绘结果不受影响)。确定删除「'
                 + (j.name || ('#' + j.id)) + '」吗?', okText: '删除', danger: true });
      if (!yes) return;
      const r = await callApi('remake_job_delete', j.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      state.rkx.jobs = state.rkx.jobs.filter(x => x.id !== j.id);
      toast('已删除', 'success');
    }
    async function rkxJobRetry(j) {
      const r = await callApi('remake_job_retry', j.id);
      if (!r.ok) return toast(r.msg || '重试失败', 'error');
      const job = (r.data && r.data.job) || null;
      if (job) {
        const idx = state.rkx.jobs.findIndex(x => x.id === job.id);
        if (idx >= 0) state.rkx.jobs.splice(idx, 1, job); else state.rkx.jobs.unshift(job);
      }
      toast(r.msg || '已重新排队', 'success');
      rkxJobTimerOn();
    }
    // 任务行「使用」: 产物已进「复刻记录」→ 复用现有 engSelOpen 选引擎,
    // 选定后**直接走完**(填表 + 自动提交), 不用再去目标页点一次提交。
    async function rkxJobUse(j) {
      const rk = state.rkx;
      if (!j || !j.rec_id) return toast('这条任务还没有可用产物', 'warn');
      let rec = rk.history.find(x => x && x.id === j.rec_id);
      if (!rec) { await rkxHistory(); rec = rk.history.find(x => x && x.id === j.rec_id); }
      if (!rec) return toast('没找到这次复刻的产物(可能已被删除)', 'warn');
      rkxUseOpen(rec, { autoSubmit: true });
    }
    // 「使用」→ 选引擎 → 直接走完: 填表后自动提交(只有任务行「使用」带
    // autoSubmit; 复刻记录里的「使用」保持原行为: 只填表, 用户自己点提交)。
    function rkxUseAutoSubmit(engine) {
      const rk = state.rkx;
      if (!rk.useAuto) return;
      const t = rkxJobType(engine) || '';
      if (!t) { toast('该引擎的提交类型未知, 已填好表单, 请手动提交', 'warn'); return; }
      setTimeout(() => { addTypeTask(t); }, 60);
    }
    // 隐藏 <video id="rkxVideo" crossorigin="anonymous">: 源=本站直链(nginx 已带 CORS),
    // file:// 源的 WebView2 里 canvas.toDataURL 才不会被 taint —— 这是截帧能导出的关键。
    function rkxVideoEl() { return document.getElementById('rkxVideo'); }
    function rkxSetVideoSrc(url) {
      const v = rkxVideoEl();
      if (!v || !url) return;
      const abs = String(url);
      if (v.getAttribute('src') !== abs) {
        v.setAttribute('src', abs);
        try { v.load(); } catch (e) { /* noqa */ }
      }
    }
    function rkxWaitMeta(v) {
      return new Promise(resolve => {
        if (v.readyState >= 1 && v.videoWidth) return resolve(true);
        let done = false;
        const finish = ok => { if (done) return; done = true;
          v.removeEventListener('loadedmetadata', okFn); v.removeEventListener('error', errFn);
          clearTimeout(timer); resolve(ok); };
        const okFn = () => finish(!!(v.videoWidth || v.videoHeight));
        const errFn = () => finish(false);
        const timer = setTimeout(() => finish(false), 15000);
        v.addEventListener('loadedmetadata', okFn);
        v.addEventListener('error', errFn);
      });
    }
    async function rkxCaptureOne(fr, v) {
      // seek → 等渲染 → canvas 导出 JPEG; 任一步失败返回 ''(由调用方走服务端兜底)
      await new Promise(resolve => {
        let done = false;
        const finish = () => { if (done) return; done = true;
          v.removeEventListener('seeked', onSeek); clearTimeout(timer); resolve(); };
        const onSeek = () => finish();
        const timer = setTimeout(finish, 8000);
        v.addEventListener('seeked', onSeek);
        try {
          const max = (v.duration && isFinite(v.duration)) ? Math.max(0.05, v.duration - 0.1) : Math.max(0.1, fr.ts);
          v.currentTime = Math.min(Math.max(0.05, Number(fr.ts) || 0.05), max);
        } catch (e) { finish(); }
      });
      try {
        const c = document.createElement('canvas');
        c.width = v.videoWidth || 1280;
        c.height = v.videoHeight || 720;
        c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
        const url = c.toDataURL('image/jpeg', 0.9);
        return (url && url.length > 2000) ? url : '';
      } catch (e) { return ''; }             // SecurityError(taint)/黑帧都算失败
    }
    async function rkxCaptureAll() {
      const rk = state.rkx;
      if (rk.capturing) return;
      rk.capturing = true;
      try {
        // 页面往返后 video 元素会被 Vue 重建(src 丢失), 这里按需重挂源再等元数据
        let v = rkxVideoEl();
        if (v && !v.getAttribute('src') && rk.up && rk.up.url) { rkxSetVideoSrc(rk.up.url); v = rkxVideoEl(); }
        const playable = !!(v && await rkxWaitMeta(v));
        callApi('ui_log', '复刻截帧通道: ' + (playable ? '本地canvas可用 video=' + v.videoWidth + 'x' + v.videoHeight : '本地不可用(元数据加载失败), 全部走服务端ffmpeg兜底'));
        let nLocal = 0, nSrv = 0, nFail = 0;
        if (!playable) toast('本地截帧通道不可用, 自动改用服务端截帧', 'warn');
        for (const fr of rk.frames) {
          if (fr.status === 'ok') continue;  // 重试时跳过已成功的
          fr.status = 'cap';
          let saved = null;
          if (playable) {
            const dataurl = await rkxCaptureOne(fr, v);
            if (dataurl) {
              const r = await callApi('remake_frame_save', dataurl, fr.ts);
              if (r.ok) saved = r.data;
            }
          }
          if (!saved) {                      // 服务端 ffmpeg 兜底
            const r2 = await callApi('remake_frame_extract', rk.anl.video_file, fr.ts);
            if (r2.ok) saved = { url: r2.data.url, ts: fr.ts, srv: true };
          }
          if (saved) { fr.url = saved.url; fr.srv = !!saved.srv; fr.status = 'ok'; if (fr.srv) nSrv++; else nLocal++; }
          else { fr.status = 'fail'; fr.msg = (playable ? '本地canvas截帧失败且ffmpeg兜底也失败' : '本地截帧通道不可用且ffmpeg兜底也失败'); nFail++; }
        }
        callApi('ui_log', '复刻截帧完成: 共' + rk.frames.length + '帧 本地canvas=' + nLocal
          + ' 服务端兜底=' + nSrv + ' 失败=' + nFail);
      } finally { rk.capturing = false; }
    }
    function rkxRemoveFrame(i) { state.rkx.frames.splice(i, 1); }
    function rkxFrameStatus(fr) {
      return { wait: '排队截取', cap: '截帧中…', ok: (fr.srv ? '服务端截取' : '已截取'), fail: '失败·已跳过' }[fr.status] || fr.status;
    }
    function rkxFrameTs(ts) {
      const s = Number(ts) || 0;
      return s >= 60 ? Math.floor(s / 60) + '分' + (s % 60).toFixed(1) + '秒' : s.toFixed(1) + 's';
    }
    async function rkxRedraw() {
      const rk = state.rkx;
      const frs = rk.frames.filter(f => f.status === 'ok' && f.url);
      if (!frs.length) return toast('还没有截好的参考帧, 请先截帧', 'warn');
      if (rk.redrawing) return;
      rk.redrawing = true;
      rk.stage = 'redrawing';
      rk.stageMsg = 'AI 重绘 ' + frs.length + ' 张参考图中, 约 20-90 秒, 请勿关闭窗口…';
      callApi('ui_log', '复刻重绘开始 token=' + rk.anl.token + ' 帧=' + frs.length + '张(全部经 image-01 AI重绘)');
      try {
        // 2026-11-04(问题3): 带上用户输入的复刻名称(空则桥侧回退视频名)
        const r = await callApi('remake_redraw_frames', rk.anl.token,
          frs.map(f => ({ ts: f.ts, url: f.url, video_name: rk.video ? rk.video.name : '' })), rk.name || '');
        if (!r.ok) {
          // 2026-11-04(问题3): 失败也落一条本地历史(status=failed), 列表有明确反馈;
          // 服务端 token 同步结单, 本次算力由服务端退款
          callApi('remake_finish', rk.anl.token, false, (r.msg || '重绘失败').slice(0, 200));
          callApi('remake_local_fail', rk.anl.token, rk.name,
            rk.video ? rk.video.name : '', r.msg || 'AI 重绘失败');
          rk.stage = ''; rk.stageMsg = '';
          state.rkx.histPage = 1;
          rkxHistory();
          return toast(r.msg || '重绘失败, 已记录到历史, 可重新选择视频再试', 'error');
        }
        rk.stage = 'done'; rk.stageMsg = '';
        callApi('ui_log', '复刻重绘完成: 成功=' + ((r.data && r.data.record && r.data.record.images) || []).length
          + '张 失败=' + (r.data && r.data.failed || 0) + ' 已存本地历史');
        callApi('remake_finish', rk.anl.token, true, '');
        state.rkx.histPage = 1;              // 新记录置顶, 回到第一页让用户立刻看到
        rkxHistory();                        // 桥侧已写入本地历史, 刷新列表(成功记录直接进列表)
        toast('复刻完成, 已存入下方列表 · 点「使用」查看提示词和参考图', 'success');
        rkxClearSession();                   // 会话即用即清: 列表是唯一出口, 页面回初始态
      } finally { rk.redrawing = false; rkxTickStop(); }
    }
    // ── 「使用」弹窗(2026-11-04 问题3): 列表点「使用」→ 弹窗看提示词+成功重绘图 →
    // 点「发起视频」才带数据跳到豆包视频页; 失败的图片直接丢弃, 只保留成功的。
    function rkxUseOpen(rec, opts) {  // P50-RKJOB opts.autoSubmit: 任务行「使用」直接走完
      const rk = state.rkx;
      const imgs = (rec.images || []).filter(x => x.local);   // 失败/丢图的直接不展示
      if (!rec.prompt && !imgs.length) return toast('这条记录没有可复用的内容', 'warn');
      rk.useRec = rec;
      rk.usePrompt = rec.prompt || '';
      rk.useThumbs = imgs.map(() => '');
      rk.useDlg = true;
      rk.useAuto = !!(opts && opts.autoSubmit);  // P50-RKJOB
      imgs.forEach((im, i) => {
        callApi('read_image_dataurl', im.local).then(r => {
          if (r.ok && r.data && r.data.url && rk.useRec && rk.useRec.id === rec.id
              && rk.useThumbs[i] === '') {
            rk.useThumbs[i] = r.data.url;
          }
        });
      });
    }
    // 弹窗里点「发起视频」: 先选引擎(豆包/云端Minimax-H3), 选定后带提示词+参考图
    // 填入对应页; 同时清空复刻页上方已选视频(列表是唯一入口, 页面回初始态)。
    function rkxUseGo() {
      const rk = state.rkx;
      const rec = rk.useRec;
      if (!rec) return;
      const prompt = rk.usePrompt || rec.prompt || '';
      const images = rec.images || [];
      if (!prompt && !images.some(x => x.local)) return toast('这条记录没有可复用的内容', 'warn');
      // 2026-11-27: 本弹窗与引擎弹窗同为 modal-mask(z 90), DOM 又在引擎弹窗之后 →
      // 引擎弹窗被整个盖住, 客户点下去"没反应"(死锁: 关本弹窗的逻辑写在选完引擎之后)。
      // 修: 先收掉来源弹窗再开引擎弹窗(引擎弹窗另加了 z=120 兜底)。
      rk.useDlg = false;
      rk.useRec = null;
      const ctx = {
        title: rec.name || rec.video_name || '爆品复刻',
        shots: 1,
        prompt,
        images: images.filter(x => x.local).map(im => ({
          path: im.local, name: '复刻帧_' + rkxFrameTs(im.ts) + '.png' })),
        go: () => {
          rk.useDlg = false;
          rk.useRec = null;
          rkxClearSession();
          rkxFillVideo(prompt, images);
          rkxUseAutoSubmit('doubao');
        },
        // P50(2026-12-25): 补 h3 分支(原来只有云端模型族有回调, H3 走默认填表
        // 分支); 任务行「使用」选定引擎后直接走完(填表 + 自动提交)。
        goH3: () => { engSelFillH3(ctx); rkxUseAutoSubmit('h3'); },
        goH3s: () => { rkxUseCloud('h3s', prompt, images); rkxUseAutoSubmit('h3s'); },
        goH3s25: () => { rkxUseCloud('h3s25', prompt, images); rkxUseAutoSubmit('h3s25'); },
        goH3s26: () => { rkxUseCloud('h3s26', prompt, images); rkxUseAutoSubmit('h3s26'); },
        goHappywan: () => { rkxUseCloud('happywan', prompt, images); rkxUseAutoSubmit('happywan'); },
        goPixverse: () => { rkxUseCloud('pixverse', prompt, images); rkxUseAutoSubmit('pixverse'); },
        close: () => { rk.useDlg = false; rk.useRec = null; },
      };
      engSelOpen(ctx);
    }
    // 复刻「使用」→ 云端模型族(2.0 fast / 2.5 / 2.6 / HappyWan / PixVerse V7):
    // 带提示词 + 复刻帧参考图跳对应页(参考图按各模型上限裁, 提示词 @图片N 同步重排)
    function rkxUseCloud(engine, prompt, images) {
      const c = LJ_ENG[engine] || null;
      rkxClearSession();
      const ctx = {
        prompt: prompt || '',
        images: (images || []).filter(x => x.local).map(im => ({
          path: im.local, name: '复刻帧_' + rkxFrameTs(im.ts) + '.png' })),
      };
      if (engine === 'h3s') engSelFillH3s(ctx);
      else engSelFillLj(ctx, engine);
      const nm = c ? c.label : '云端Seedance 2.0 fast';
      const nf = (c ? state.typeForms[c.type] : state.typeForms.ai_h3s) || {};
      toast('已填入 ' + nm + '(提示词+' + ((nf.refImages || []).length) + ' 张参考图), 确认后提交', 'success');
    }
    // 列表行缩略图(懒加载 + 按 rec.id 缓存, 渲染函数内调用安全: 占位防重复请求)
    function rkxRecThumb(rec) {
      const rk = state.rkx;
      if (!rk._thumbs) rk._thumbs = {};
      const hit = (rec.images || []).find(x => x.local);
      if (!hit) return '';
      if (rk._thumbs[rec.id] !== undefined) return rk._thumbs[rec.id];
      rk._thumbs[rec.id] = '';
      callApi('read_image_dataurl', hit.local).then(r => {
        if (r.ok && r.data && r.data.url) rk._thumbs[rec.id] = r.data.url;
      });
      return rk._thumbs[rec.id];
    }
    // 把复刻结果(提示词 + 重绘图)填进豆包视频页 —— 图片带本机绝对路径,
    // 提交时引擎会逐张上传到站端临时参考图(2h 自动清理)。
    function rkxFillVideo(prompt, images) {
      const f = state.typeForms.video;
      const all = images || [];
      const imgs = all.filter(x => x.local);
      if (!prompt && !imgs.length) return toast('这条记录没有可复用的内容', 'warn');
      // 丢帧(本机文件没了) → 提示词里的 @图片N 按"实际带上的顺序"重排, 否则编号全歪
      const keep = [];
      all.forEach((im, i) => { if (im.local) keep.push(i + 1); });
      if (prompt) f.prompt = renumberAtImages(prompt, keep);
      f.refImages = [];
      imgs.forEach(im => {
        f.refImages.push({ path: im.local, name: '复刻帧_' + rkxFrameTs(im.ts) + '.png', url: '' });
        loadThumbAt(f.refImages, f.refImages.length - 1);
      });
      goPage('video');
      toast('已填入豆包视频(提示词+' + f.refImages.length + ' 张参考图), 确认后提交', 'success');
    }
    function rkxHistOpen(rec) {
      const hit = (rec.images || []).find(x => x.local);
      if (!hit) return toast('本机图片文件已丢失', 'warn');
      callApi('reveal_path', hit.local).then(r => { if (!r.ok) toast(r.msg || '打开失败', 'error'); });
    }
    async function rkxHistDel(rec) {
      const yes = await askConfirm({
        title: '删除本地复刻记录',
        message: '将删除「' + (rec.name || rec.video_name || rec.id) + '」的记录和本机重绘图片, 服务端历史不受影响, 继续?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('remake_local_delete', rec.id);
      if (r.ok) { toast('已删除', 'success'); rkxHistory(); }
      else toast(r.msg || '删除失败', 'error');
    }
    // 复刻记录一键转分镜工作台(2026-11-26): 拆解分镜表+本机重绘图落 sb,
    // 拥有逐镜生成/一键成片/剪映导出全家桶(与短剧向导 dsd_to_sb 同口径)。
    async function rkxToSb(rec) {
      const r = await callApi('remake_to_storyboard', rec.id);
      if (!r.ok) return toast(r.msg || '转换失败', 'error');
      toast((r.data && r.data.msg) || '已保存到单集工作台', 'success');
      // 第二十二批: 转分镜后后台自动归纳角色/场景/道具(按次扣算力) —— 界面写清扣多少
      if (r.data && r.data.auto_assets) {
        toast('已自动开始归纳角色/场景/道具 · 本次' + shortFee('sb_ai'), 'info');
      }
      goPage('sb');
      // 2026-12-22(第十三批): 跨页接力 —— 跟 dsd→sb 同口径, 落地页说清"从哪来 / 已做什么 / 下一步"
      setHandoff('remake', '爆品复刻', '作品已转成分镜(重绘图已挂到对应镜头)',
                 '下一步: 一键成片, 或逐镜生成视频', '一键成片', function () { sbOrchOpen(); });
      await sbOpen((r.data && r.data.id) || 0);   // 深链直达新作品工作台
      const n = (r.data && r.data.shots) || 0;
      const yes = await askConfirm({ title: '已保存到单集工作台', okText: '直接一键成片',
        message: '作品已创建(共 ' + n + ' 镜, 重绘图已挂对应镜头参考图)。要现在直接启动一键成片吗?\n全自动: 资产概念图 → 逐镜生成视频(尾帧引用自动生效) → 导出剪映草稿+本地拼接。' });
      if (yes) sbOrchOpen();
    }

    // ═══════════ 批量复刻(2026-11-16, 2026-11-19 多平台化): 三平台口令 → 本机解析去重
    // → 勾选 → 全自动流水线 ═══════════
    // 后端: sv_parse 三平台聚合层(本机 Chromium 解析) + remake_batch(后台编排线程,
    // 复用单条流程内核, 服务端接口零改动)。前端只做: 逐条添加口令/解析/勾选/发起/进度展示。
    // 口令条目式交互: 点「添加口令」加一行, 整段粘进某行会自动拆出全部链接分行。
    // 同一时刻只允许一个批量作业(后端硬拦), 进度经 rkx_batch_event 原位热更。
    function rkxModeSwitch(v) {
      state.rkx.mode = (v === 'batch') ? 'batch' : 'single';
      if (state.rkx.mode === 'batch') rkxBatchEnter();
    }
    async function rkxBatchEnter() {
      if (!state.rkx.cfg) {
        const r = await callApi('remake_config');
        if (r.ok) state.rkx.cfg = r.data;
      }
      rkxBatchList();
    }
    async function rkxBatchList() {
      state.rkx.batchLoading = true;
      try {
        const r = await callApi('remake_batch_list');
        if (r.ok) state.rkx.batchJobs = (r.data && r.data.jobs) || [];
      } finally { state.rkx.batchLoading = false; }
    }
    /* ── 口令条目管理(2026-11-19): 一条一行, 拆分绝不含糊 ── */
    function rkxTokenAdd() {
      const tk = state.rkx.batchTokens;
      if (tk.length >= 10) return toast('单批最多 10 条口令', 'warn');
      tk.push('');
    }
    function rkxTokenRemove(i) {
      const tk = state.rkx.batchTokens;
      tk.splice(i, 1);
      if (!tk.length) tk.push('');   // 至少保留一个空行, 界面不留死角
    }
    // 往某行里粘贴: 含链接的整段文案自动拆行(第一行放第一条, 其余追加新行),
    // 纯文本/单链接放行默认粘贴行为不打扰
    function rkxTokenPaste(i, e) {
      const rk = state.rkx;
      const dt = e.clipboardData;
      const txt = String(dt && dt.getData ? dt.getData('text') : '') || '';
      if (!txt.trim()) return;
      const links = extractShareLinks(txt);
      if (!links.length) return;     // 无链接 → 用户可能在粘纯 ID 口令, 原样进输入框
      e.preventDefault();
      const tk = rk.batchTokens;
      const room = Math.max(0, 10 - tk.length);   // 追加新行的剩余容量(当前行也算一条)
      const take = links.slice(0, room + 1);
      tk[i] = take[0];
      for (let k = 1; k < take.length; k++) tk.push(take[k]);
      const dropped = links.length - take.length;
      toast('已自动识别 ' + links.length + ' 条链接'
            + (dropped > 0 ? ', 超出单批 10 条上限丢弃 ' + dropped + ' 条' : ''),
            dropped > 0 ? 'warn' : 'success');
    }
    async function rkxBatchParse() {
      const rk = state.rkx;
      if (rk.batchParsing) return;
      const text = rk.batchTokens.map(t => String(t || '').trim())
        .filter(Boolean).join('\n');
      if (!text) return toast('请先添加至少一条分享口令', 'warn');
      rk.batchParsing = true;
      try {
        const r = await callApi('remake_batch_parse', text);
        if (!r.ok) return toast(r.msg || '解析失败', 'error');
        rk.batchResults = (r.data && r.data.results) || [];
        // 可用视频条目默认全勾(图文笔记 kind=image 无视频流不可复刻, 不勾)
        rk.batchSel = rk.batchResults
          .map((it, i) => (it && it.ok && it.kind !== 'image') ? i : -1)
          .filter(i => i >= 0);
        const nImg = rk.batchResults.filter(it => it && it.ok && it.kind === 'image').length;
        toast((r.msg || '解析完成') + (nImg ? (' · ' + nImg + ' 条图文笔记不支持复刻') : ''),
              rk.batchSel.length ? 'success' : 'warn');
      } finally { rk.batchParsing = false; }
    }
    function rkxBatchToggleSel(i) {
      const arr = state.rkx.batchSel;
      const it = state.rkx.batchResults[i];
      if (it && it.ok && it.kind === 'image')
        return toast('图文笔记没有视频流, 暂不支持爆品复刻', 'warn');
      const k = arr.indexOf(i);
      if (k >= 0) { arr.splice(k, 1); return; }
      if (arr.length >= 10) return toast('单批最多 10 条, 请先取消部分勾选', 'warn');
      arr.push(i);
    }
    function rkxBatchClear() {
      const rk = state.rkx;
      rk.batchTokens = [''];
      rk.batchResults = [];
      rk.batchSel = [];
    }
    async function rkxBatchStart() {
      const rk = state.rkx;
      if (rk.batchStarting) return;
      const items = rk.batchSel.map(i => rk.batchResults[i])
        .filter(it => it && it.ok && it.kind !== 'image');
      if (!items.length) return toast('请先勾选要复刻的解析结果', 'warn');
      if (rkxBatchRunning.value) return toast('已有批量任务进行中, 请等它结束或先终止', 'warn');
      // 同作品只发一条(短链+完整链漏网的兜底, 与后端 start 去重同口径)
      const seen = new Set();
      const uniq = [];
      for (const it of items) {
        const key = it.id || (it.url || '').split('?')[0];
        if (key && seen.has(key)) continue;
        if (key) seen.add(key);
        uniq.push(it);
      }
      rk.batchStarting = true;
      try {
        // 只传后端需要的字段(与 sv_parse.parse_many 成功结果同构, platform 供下载头)
        const payload = uniq.map(it => ({
          ok: true, token: it.token || '', platform: it.platform || 'douyin',
          kind: it.kind || 'video', id: it.id || '',
          title: it.title || '', author: it.author || '', cover: it.cover || '',
          duration_ms: it.duration_ms || 0, url: it.url || '', backup: it.backup || [],
        }));
        const r = await callApi('remake_batch_start', payload, rk.batchName);
        if (!r.ok) return toast(r.msg || '发起失败', 'error');
        toast('批量复刻已开始, 逐条完成后自动进「复刻记录」', 'success');
        rk.batchTokens = ['']; rk.batchResults = []; rk.batchSel = []; rk.batchName = '';
        const job = r.data && r.data.job;
        if (job) { rk.batchJobs.unshift(job); rk.batchOpen = job.id; }
      } finally { rk.batchStarting = false; }
    }
    async function rkxBatchCancel(j) {
      const yes = await askConfirm({
        title: '终止批量任务',
        message: '当前条目完成后停止, 已完成的条目和记录会保留。确定终止「'
                 + (j.name || ('#' + j.id)) + '」吗?',
        okText: '终止', danger: true,
      });
      if (!yes) return;
      const r = await callApi('remake_batch_cancel', j.id);
      if (!r.ok) return toast(r.msg || '终止失败', 'error');
      toast(r.msg || '正在终止', 'info');
    }
    async function rkxBatchDelete(j) {
      const yes = await askConfirm({
        title: '删除批量作业',
        message: '将删除作业记录并清理本机下载的视频; 已写进「复刻记录」的重绘结果不受影响。确定删除「'
                 + (j.name || ('#' + j.id)) + '」吗?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('remake_batch_delete', j.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      state.rkx.batchJobs = state.rkx.batchJobs.filter(x => x.id !== j.id);
      if (state.rkx.batchOpen === j.id) state.rkx.batchOpen = 0;
      toast('已删除', 'success');
    }
    function rkxBatchToggle(j) {
      state.rkx.batchOpen = (state.rkx.batchOpen === j.id) ? 0 : j.id;
    }
    function rkxBatchSec(ms) {
      const s = (Number(ms) || 0) / 1000;
      if (!s) return '';
      return s >= 60 ? Math.floor(s / 60) + '分' + Math.round(s % 60) + '秒'
                     : s.toFixed(1) + '秒';
    }
    function rkxBatchStatus(st) {
      return { running: { cls: 'run', txt: '进行中' }, done: { cls: 'ok', txt: '全部成功' },
               partial: { cls: 'warn', txt: '部分成功' }, failed: { cls: 'bad', txt: '失败' },
               canceled: { cls: '', txt: '已终止' }, interrupted: { cls: 'warn', txt: '已中断' } }[st]
             || { cls: '', txt: st || '未知' };
    }
    function rkxBatchItChip(it) {
      const s = (it && it.status) || 'pending';
      if (s === 'done') return { cls: 'ok', txt: '成功' };
      if (s === 'failed') return { cls: 'bad', txt: '失败' };
      if (s === 'skipped') return { cls: '', txt: '跳过' };
      return { cls: 'run', txt: (it && it.stage) || '排队中' };
    }

    /* ── 分享口令粘贴自动提取链接(2026-11-19, 移植 test10 SingleVideoAdder) ──
       test10 前台同款体验: 整段分享文案粘贴进来 → 自动抽出纯链接回填,
       分享文案噪音(【xx的作品】/ 06:04 复制打开抖音 / xsr: 乱码尾巴)不再干扰。
       扩展为多条提取(svparse/批量复刻都是批量口令场景), 无链接的纯 ID 口令原样保留。 */
    function extractShareLinks(text) {
      const raw = String(text || '');
      const out = [], seen = new Set();
      for (const m of raw.match(/https?:\/\/[^\s"'<>)\]】」』,，。；;！？、：:…]+/gi) || []) {
        let url = m;
        // 去尾部中英文标点(分享文案末尾常带「!。,」之类)
        url = url.replace(/[，。！？、；…!?,;:：\.\u3002\uFF01\uFF1F]+$/, '');
        // 再剥尾部引号 / 反引号
        url = url.replace(/["'`「」『』\u201C\u201D\u2018\u2019]+$/, '');
        // 抖音分享文案末尾常带 "/:1pm Q@K..." 这种冒号引导的乱码, 剥掉 "/:" 尾巴
        url = url.replace(/\/:+$/, '/');
        if (!/^https?:\/\/./i.test(url)) continue;
        const key = url.replace(/\/+$/, '');
        if (!key || seen.has(key)) continue;
        seen.add(key);
        out.push(url);
      }
      return out;
    }
    // 粘贴事件统一处理(@paste → 值已进 v-model 后清洗回填; 无变化不提示)
    function pasteExtractShareLinks(current, apply) {
      setTimeout(() => {
        const raw = String(current() || '');
        if (!raw.trim()) return;
        const links = extractShareLinks(raw);
        const joined = links.join('\n');
        if (links.length && joined !== raw.trim()) {
          apply(joined);
          toast(links.length > 1 ? ('已自动识别 ' + links.length + ' 条链接')
                                 : '已自动识别链接', 'success');
        }
      }, 0);
    }
    function svpOnPaste() {
      pasteExtractShareLinks(() => state.svp.text, v => { state.svp.text = v; });
    }
    // 批量复刻已改条目式口令(2026-11-19): 整段粘贴拆行走 rkxTokenPaste, 不再要 rkxOnPaste

    /* ── 短视频解析(2026-11-18): 抖音/快手/小红书口令一站式解析+无水印下载 ── */
    // 平台中文名/角标样式(解析结果行展示)
    function svpPlat(p) {
      if (p === 'douyin') return { cn: '抖音', cls: 'bad' };
      if (p === 'kuaishou') return { cn: '快手', cls: 'warn' };
      if (p === 'xhs') return { cn: '小红书', cls: 'ok' };
      return { cn: p || '未知', cls: '' };
    }
    async function svpParse() {
      const sp = state.svp;
      if (sp.parsing) return;
      if (!sp.text.trim()) return toast('请先粘贴分享口令', 'warn');
      sp.parsing = true;
      try {
        const r = await callApi('svparse_parse', sp.text);
        if (!r.ok) return toast(r.msg || '解析失败', 'error');
        sp.results = (r.data && r.data.results) || [];
        sp.sel = sp.results.map((it, i) => (it && it.ok) ? i : -1).filter(i => i >= 0);
        sp.dlRows = []; sp.dlMsg = '';
        // 成功后清空口令框(2026-11-20): 结果面板即所见即所得, 残留旧口令再粘贴会
        // 新旧混解析 —— 用户看到的就是"图片标题没变"的旧视频行
        sp.text = '';
        toast(r.msg || '解析完成', sp.sel.length ? 'success' : 'warn');
      } finally { sp.parsing = false; }
    }
    function svpToggleSel(i) {
      const arr = state.svp.sel;
      const k = arr.indexOf(i);
      if (k >= 0) arr.splice(k, 1); else arr.push(i);
    }
    function svpToggleAll() {
      const sp = state.svp;
      const okIdx = sp.results.map((it, i) => (it && it.ok) ? i : -1).filter(i => i >= 0);
      sp.sel = (sp.sel.length === okIdx.length && okIdx.every(i => sp.sel.includes(i))) ? [] : okIdx;
    }
    function svpClear() {
      const sp = state.svp;
      sp.text = ''; sp.results = []; sp.sel = []; sp.dlRows = []; sp.dlMsg = '';
    }
    async function svpDownload() {
      const sp = state.svp;
      if (sp.dlRunning) return toast('已有下载在进行中', 'warn');
      const items = sp.sel.map(i => sp.results[i]).filter(it => it && it.ok);
      if (!items.length) return toast('请先勾选要下载的条目', 'warn');
      // 只传下载需要的字段(images 非空=小红书图文笔记, 逐张落盘)
      const payload = items.map(it => ({
        url: it.url || '', platform: it.platform || '',
        title: it.title || '', id: it.id || '',
        images: Array.isArray(it.images) ? it.images : [],
      }));
      const r = await callApi('svparse_download', payload);
      if (!r.ok) return toast(r.msg || '发起下载失败', 'error');
      sp.dlRunning = true;
      sp.dlDone = 0; sp.dlTotal = payload.length;
      sp.dlRows = payload.map((it, i) => ({
        idx: i, total: payload.length, seq: '', name: it.title || ('#' + (i + 1)),
        mb: 0, pct: 0, ok: false, error: '', file: '', done: false,
      }));
      toast(r.msg || '开始下载', 'success');
    }
    async function svpCancelDownload() {
      const r = await callApi('svparse_download_cancel');
      if (!r.ok) return toast(r.msg || '取消失败', 'error');
      toast(r.msg || '正在收尾', 'info');
    }
    async function svpOpenFolder() {
      const r = await callApi('svparse_open_folder');
      if (!r.ok) toast(r.msg || '打开失败', 'error');
    }
    // 下载事件原位热更(svparse_download_event): 单行进度/终态 + 总进度条 + 收尾提示
    function svpOnDownloadEvent(p) {
      const sp = state.svp;
      if (p.finished) {
        const fails = sp.dlRows.filter(x => x.done && !x.ok).length;
        const msg = p.canceled ? '下载已取消'
          : (fails ? ('下载完成: ' + (sp.dlRows.length - fails) + ' 成功 · ' + fails + ' 失败')
                   : '全部下载完成');
        toast(msg, fails ? (p.canceled ? 'info' : 'warn') : 'success');
        // 终态(成功/失败/取消)重置清空工作区(2026-11-20), 生成记录已落库可回查
        sp.text = ''; sp.results = []; sp.sel = [];
        sp.dlRows = []; sp.dlMsg = ''; sp.dlRunning = false;
        sp.dlDone = 0; sp.dlTotal = 0;
        sp.hist.page = 1;
        svpHist();
        return;
      }
      const i = p.idx;
      if (typeof i !== 'number' || i < 0 || i >= sp.dlRows.length) return;
      const row = sp.dlRows[i];
      const before = row.done;
      Object.assign(row, {
        seq: p.seq || row.seq, name: p.name || row.name,
        mb: typeof p.mb === 'number' ? p.mb : row.mb,
        pct: typeof p.pct === 'number' ? p.pct : row.pct,
        ok: !!p.ok, error: p.error || '',
        file: p.file || row.file,
        done: !!p.done,
      });
      if (p.done && !before && p.ok) sp.dlDone++;
    }
    async function svpHist() {                    // 解析记录分页(本地库, 成功/失败都留痕)
      const h = state.svp.hist;
      h.loading = !h.items.length;
      const r = await callApi('svparse_history', h.page, 10);
      h.loading = false;
      if (!r.ok || !r.data) { if (!h.items.length) h.items = []; return; }
      h.items = (r.data.items || []).map(x => Object.assign({}, x, {
        time: fmtTime(x.created_at), size: svpSizeB(x.file_size),
      }));
      h.page = r.data.page || 1; h.pages = r.data.pages || 1; h.total = r.data.total || 0;
    }
    function svpHistGo(p) {
      const h = state.svp.hist;
      if (p < 1 || p > h.pages || p === h.page) return;
      h.page = p;
      svpHist();
    }
    function svpOpenHist(row) {                   // 打开记录产物: 文件高亮 / 目录直开
      const f = row && row.file_path;
      if (!f) return toast('该记录没有本地文件', 'warn');
      revealFile(f);
    }
    // 失败条目一键重下(2026-11-26): 用记录里留存的源地址重跑下载管线
    async function svpRedownload(rows) {
      const sp = state.svp;
      if (sp.dlRunning) return toast('已有下载在进行中', 'warn');
      const list = (Array.isArray(rows) ? rows : [rows]).filter(r => r && r.url);
      if (!list.length) return toast('该记录没有留存源地址(旧版本记录不支持重下)', 'warn');
      const payload = list.map(r => ({
        id: r.vid || '', url: r.url, platform: r.platform || '',
        title: r.title || '', vid: r.vid || '',
      }));
      const r = await callApi('svparse_redownload', payload);
      if (!r.ok) return toast(r.msg || '发起重下失败', 'error');
      sp.dlRunning = true;
      sp.dlDone = 0; sp.dlTotal = payload.length;
      sp.dlRows = payload.map((it, i) => ({
        idx: i, total: payload.length, seq: '', name: it.title || ('#' + (i + 1)),
        mb: 0, pct: 0, ok: false, error: '', file: '', done: false,
      }));
      toast(r.msg || '开始重下', 'success');
    }
    // 图文笔记张数描述(下载按钮 hint)
    function svpKindOf(it) {
      if (!it) return '';
      if (Array.isArray(it.images) && it.images.length) return '图文·' + it.images.length + '张';
      return it.kind === 'note' ? '图文' : '视频';
    }
    function svpSizeB(n) {                        // 字节 → 展示大小(KB/MB)
      const v = Number(n) || 0;
      if (!v) return '';
      return v >= 1048576 ? (v / 1048576).toFixed(1) + 'MB' : Math.max(1, Math.round(v / 1024)) + 'KB';
    }
    function svpSec(ms) {
      const s = (Number(ms) || 0) / 1000;
      if (!s) return '';
      return s >= 60 ? Math.floor(s / 60) + '分' + Math.round(s % 60) + '秒' : s.toFixed(1) + '秒';
    }
    function svpItChip(it) {
      if (it && it.ok) return { cls: 'ok', txt: '可下载' };
      if (it && it.dup) return { cls: 'warn', txt: '口令重复' };
      return { cls: 'bad', txt: '解析失败' };
    }
    function rkxBatchRunningItem(j) {
      const it = (j.items || []).find(x => x && x.status !== 'done'
        && x.status !== 'failed' && x.status !== 'skipped' && x.status !== 'pending');
      if (!it) return '';
      return '第 ' + it.no + ' 条 · ' + ((it.stage || '处理中') + (it.title ? ' · ' + it.title : ''));
    }

    // ═══════════ 无限画布(2026-11-05): 分镜板拖拽编排 → 拼提示词 → 复用豆包视频链路 ═══════════
    // 分工: 画布数据 / AI 分镜 / 提示词拼装全在服务端(CanvasProject/CanvasAi, 计费在服务端);
    // EXE 只做: 节点拖拽编排 / 参考图选图上传 / 预览弹窗 / 「发起视频」带数据跳豆包视频页。
    // 时长硬约束: 豆包视频固定 15 秒 —— 所有镜头时长之和 ≤ 15, 前端拦截 + 服务端裁剪双保险。
    // 交互与 test12.5ghcy.com canvas.js 同款: 平移/缩放/拖拽/吸附网格/撤销重做/自动保存。
    const CV_SIZES = ['特写', '近景', '中景', '全景', '远景'];
    const CV_CAMS = ['固定', '推镜', '拉镜', '摇镜', '移镜', '跟拍', '手持'];
    const CV_TRANS = ['无', '硬切', '叠化', '淡入淡出'];
    const CV_STEP_X = 348, CV_STEP_Y = 320;      // 自动布局网格步进
    let cvDrag = null;                            // 拖拽会话 {type:'pan'|'node', ...}
    let cvBound = false;                          // window 级指针/键盘监听只绑一次
    let cvSaveTimer = null;
    // P0-2(2026-11-06): 自动保存失败后的静默重试 —— 网络抖动/限流/服务端瞬断不再要求
    // 用户手动改内容触发; 最多重试 3 次, 用户有新改动时取消(1.5s 防抖保存接管)
    let cvRetryTimer = null;
    let cvRetryLeft = 0;
    const CV_RETRY_MAX = 3, CV_RETRY_DELAY = 8000;

    function cvMaxNodes() { return (state.cv.cfg && state.cv.cfg.max_nodes) || 30; }
    function cvMaxImgs() { return (state.cv.cfg && state.cv.cfg.max_images) || 4; }
    // 节点提示词 textarea 的 DOM 引用(node.id → el): 「引入素材」要拿光标位置,
    // 放在 state 里会被 Vue 代理 DOM 节点, 用普通对象存(非响应式, 撤销重做也不影响)。
    const cvTaMap = {};
    function cvTaSet(n, el) { if (n && n.id && el) cvTaMap[n.id] = el; }
    // 单镜时长口径(2026-11-29 修正): 每镜独立成片 → 4~15 秒。
    // 原逻辑把节点时长锁在"全片 15 秒总预算"的剩余额度里, 5 个镜头时每镜上限
    // 只剩 3 秒, 客户反馈"单分镜固定 3 秒、怎么都调不大"。
    // 现在单镜时长自由 4~15 秒; 「整片成片」那条路由服务端按比例压到 15 秒。
    const CV_MIN_DUR = 4, CV_MAX_DUR = 15, CV_DEF_DUR = 5;
    function cvDurOf(n) {
      return Math.max(CV_MIN_DUR, Math.min(CV_MAX_DUR, parseInt(n.duration, 10) || CV_DEF_DUR));
    }
    function cvTotal() { return state.cv.nodes.reduce((a, n) => a + cvDurOf(n), 0); }
    // 相对路径(/upload/canvas/x.jpg) → 可显示的绝对地址(file:// 源里必须带站点域名)
    // 2026-11-27: brand.site_url 曾恒为 undefined(brand.normalize 白名单漏了它) → 全裂;
    // 现在 site_url 由 bridge 下发, 再用 api_base 去掉尾部 /api 兜底。
    function cvSiteBase() {
      const b = state.brand || {};
      if (b.site_url) return String(b.site_url).replace(/\/+$/, '');
      const ab = String(b.api_base || '');
      return ab.replace(/\/+$/, '').replace(/\/api$/, '');
    }
    function cvImgSrc(p) {
      const s = String(p || '');
      if (!s) return '';
      return /^https?:/i.test(s) ? s : (cvSiteBase() + s);
    }
    function cvNid() {
      state.cv.seq++;
      return ('n' + Date.now().toString(36) + state.cv.seq.toString(36)).slice(0, 32);
    }
    function cvPosAt(i) {   // 第 i 个镜头的自动摆放坐标(5 列网格)
      return { x: 60 + (i % 5) * CV_STEP_X, y: 80 + Math.floor(i / 5) * CV_STEP_Y };
    }
    function cvHasContent() {
      const cv = state.cv;
      return !!(cv.id || cv.title.trim() || cv.global.trim() || cv.nodes.length || cv.chars.length);
    }

    // ── 页面进入 / 状态复位 ──
    // 画布是否已就绪(可操作): 走过「新建画布」弹窗落库(id>0)或已有内容(打开旧画布)
    function cvReady() { const cv = state.cv; return !!(cv.id || cvHasContent()); }
    // ═══ 分镜画布的流程条(2026-12-22 第十一批) ═══
    // 分镜画布以前**完全没有流程表达** —— 客户进来只看到一排按钮, 不知道现在该干哪一步。
    // 现在按全站统一的主线(定内容 → 拆分镜 → 配素材 → 逐镜出片 → 导出成片)把状态说清楚。
    function cvNow() {
      const cv = state.cv;
      const nodes = cv.nodes || [];
      const hasContent = nodes.some(n => String((n.prompt || n.title || '')).trim());
      const hasImg = nodes.some(n => ((n.images || []).length) > 0);
      const hasChar = ((cv.chars || []).length) > 0;
      let no = 1;
      if (!nodes.length) no = 1;
      else if (!hasContent) no = 1;
      else if (!hasImg && !hasChar) no = 3;
      else no = 4;
      const title = no === 1 ? '定内容'
        : no === 3 ? '配素材'
        : '逐镜出片';
      const tip = no === 1
        ? (nodes.length ? '每个镜头写一句画面描述 —— 描述越具体, 出片越准' : '先新建画布, 再加镜头 / 用模板库铺一套')
        : no === 3
        ? '给每镜挂参考图或角色卡, 同一个形象全片统一'
        : '每镜单独发一条任务, 队列串行生成, 出片自动下载到本机';
      const fee = no === 1 ? '免费(新建画布 / 写画面描述不收费)'
        : no === 3 ? '参考图免费; AI 概念图按张扣算力'
        : '默认花你自己豆包账号的额度; H3/云端模型按次或按秒扣算力';
      // 角标用哪一档(全站统一取值): free / dou / pow / mix
      const feeKind = no === 3 ? 'mix' : (no === 4 ? 'dou' : 'free');
      const stateText = no === 1 ? (nodes.length ? '镜头还没写内容' : '还没建画布')
        : no === 3 ? '还没配参考图 / 角色卡'
        : (nodes.length + ' 镜可以发了');
      const actText = no === 1 ? (cv.id ? '加一个镜头' : '新建画布')
        : no === 3 ? '去给镜头加参考图'
        : '逐镜批量出片';
      const act = function () {
        if (no === 1) { if (cv.id) cvAddNode(); else cvOpenNew(); return; }
        if (no === 3) {
          toast('在下面每个镜头卡片里加参考图 / 角色卡', 'info');
          const el = document.querySelector('.cv-stage-panel');
          if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
          return;
        }
        cvBatchPublish();
      };
      return { no: no, total: FLOW_MAIN.length, title: title, tip: tip, fee: fee, feeKind: feeKind,
               ratio: (cv.ratio || '9:16'),
               state: no >= 4 ? 'doing' : 'todo', stateText: stateText,
               actText: actText, act: act };
    }
    async function cvEnter() {
      cvBindGlobal();
      cvMoreBind();          // 第十五批: 「⋯ 更多」点外面/Esc 收起
      if (!state.cv.cfg) {
        const r = await callApi('canvas_config');
        if (r.ok) state.cv.cfg = r.data;
      }
      // 2026-11-06(流程收口): 先新建画布再操作 —— 进来还没有画布就自动弹「新建画布」,
      // 不再自动铺空镜头(此前直接改内容会落成无名草稿)
      if (!cvReady()) cvOpenNew(true);
    }
    function cvResetAll() {
      const cv = state.cv;
      clearTimeout(cvSaveTimer);
      clearTimeout(cvRetryTimer); cvRetryLeft = 0;
      cv.id = 0; cv.title = ''; cv.global = ''; cv.style = '';
      cv.nodes = []; cv.chars = []; cv.sel = null;
      cv.view = { x: 40, y: 20, z: 1 };
      cv.states = []; cv.pos = -1; cv.dirty = false;
      cv.saveTxt = '自动保存已开'; cv.aiResult = null;
      cv.genId = null; cv.trying = null;
    }

    // ── 撤销 / 重做(快照栈, 文字输入 700ms 内合并成一步) ──
    function cvSnap() {
      const cv = state.cv;
      return JSON.stringify({ nodes: cv.nodes, chars: cv.chars, global: cv.global, title: cv.title, style: cv.style });
    }
    function cvPush(force, label) {
      const cv = state.cv;
      const now = Date.now();
      if (!force && now - cv.lastPush < 700) { cv.lastPush = now; return; }
      cv.states = cv.states.slice(0, cv.pos + 1);
      cv.states.push({ snap: cvSnap(), label: label || '' });
      if (cv.states.length > 60) cv.states.shift();
      cv.pos = cv.states.length - 1;
      cv.lastPush = now;
    }
    function cvRestore(idx) {
      const cv = state.cv;
      if (idx < 0 || idx >= cv.states.length) return;
      try {
        const d = JSON.parse(cv.states[idx].snap);
        cv.nodes = d.nodes || []; cv.chars = d.chars || [];
        cv.global = d.global || ''; cv.title = d.title || '';
        cv.style = d.style || '';                  // 风格也随快照回退(2026-11-06 P1-2)
        cv.pos = idx;
      } catch (e) { /* 快照损坏直接忽略 */ }
    }
    function cvUndo() { if (state.cv.pos > 0) { cvRestore(state.cv.pos - 1); cvMarkDirty(); } }
    function cvRedo() {
      const cv = state.cv;
      if (cv.pos < cv.states.length - 1) { cvRestore(cv.pos + 1); cvMarkDirty(); }
    }
    // 画布页快捷键(2026-11-06 P0-3):
    //   Ctrl+Z/Y 撤销重做 · Ctrl+S 立即保存 · Ctrl+D 复制选中镜头 · Delete 删除选中镜头
    //   Esc 取消选中 · 方向键微移选中镜头(10px 网格步进, Shift=40px)
    // 文字框/下拉聚焦时不抢键: Ctrl 组合键(系统级语义)保留, 其余让位给输入
    function cvKeydown(e) {
      if (state.page !== 'canvas' || state.view !== 'work') return;
      const k = (e.key || '').toLowerCase();
      const cv = state.cv;
      if (e.ctrlKey || e.metaKey) {
        if (e.shiftKey) return;
        if (k === 'z') { e.preventDefault(); cvUndo(); }
        else if (k === 'y') { e.preventDefault(); cvRedo(); }
        else if (k === 's') { e.preventDefault(); if (cvReady()) cvSave(false); }
        else if (k === 'd') {
          const n = cv.nodes.find(x => x.id === cv.sel);
          if (n) { e.preventDefault(); cvDupNode(n); }
        }
        return;
      }
      const t = e.target || {};
      const typing = /^(input|textarea|select)$/i.test(t.tagName || '') || !!t.isContentEditable;
      if (typing) return;
      if (k === 'escape') { cv.sel = null; return; }
      const n = cv.nodes.find(x => x.id === cv.sel);
      if (!n) return;
      if (k === 'delete' || k === 'backspace') { e.preventDefault(); cvDelNode(n); return; }
      const step = e.shiftKey ? 40 : 10;           // 与拖拽的 10px 吸附网格一致
      const mv = { arrowleft: [-step, 0], arrowright: [step, 0], arrowup: [0, -step], arrowdown: [0, step] }[k];
      if (mv) {
        e.preventDefault();
        n.x = Math.max(-20000, Math.min(20000, n.x + mv[0]));
        n.y = Math.max(-20000, Math.min(20000, n.y + mv[1]));
        cvPush(false, '移动镜头'); cvMarkDirty();
      }
    }
    function cvBindGlobal() {
      if (cvBound) return;
      cvBound = true;
      window.addEventListener('pointermove', cvPointerMove);
      window.addEventListener('pointerup', cvPointerUp);
      window.addEventListener('keydown', cvKeydown);
    }

    // ── 画布舞台交互: 平移 / 缩放 / 拖节点(10px 网格吸附) ──
    function cvStageEl() { return document.getElementById('cvStage'); }
    function cvStageDown(e) {
      // 节点/缩放条自己处理, 空白处按下 = 平移 + 取消选中
      if (e.target.closest('.cv-node') || e.target.closest('.cv-zoombar')) return;
      state.cv.sel = null;
      cvDrag = { type: 'pan', x: e.clientX, y: e.clientY, vx: state.cv.view.x, vy: state.cv.view.y };
    }
    function cvWheel(e) {
      const el = cvStageEl();
      if (!el) return;
      const r = el.getBoundingClientRect();
      const mx = e.clientX - r.left, my = e.clientY - r.top;
      const v = state.cv.view;
      const nz = Math.min(2, Math.max(0.3, v.z * (e.deltaY < 0 ? 1.12 : 1 / 1.12)));
      const wx = (mx - v.x) / v.z, wy = (my - v.y) / v.z;
      v.x = mx - wx * nz; v.y = my - wy * nz; v.z = nz;
    }
    function cvHeadDown(e, n) {
      if (e.target.closest('button') || e.target.closest('input')) return;
      state.cv.sel = n.id;
      cvDrag = { type: 'node', x: e.clientX, y: e.clientY, nx: n.x, ny: n.y, n };
      e.preventDefault();
    }
    function cvPointerMove(e) {
      if (!cvDrag) return;
      const cv = state.cv;
      if (cvDrag.type === 'pan') {
        cv.view.x = cvDrag.vx + (e.clientX - cvDrag.x);
        cv.view.y = cvDrag.vy + (e.clientY - cvDrag.y);
      } else {
        const nx = cvDrag.nx + (e.clientX - cvDrag.x) / cv.view.z;
        const ny = cvDrag.ny + (e.clientY - cvDrag.y) / cv.view.z;
        cvDrag.n.x = Math.round(nx / 10) * 10;    // 吸附 10px 网格, 手抖也不排歪
        cvDrag.n.y = Math.round(ny / 10) * 10;
      }
    }
    function cvPointerUp() {
      if (cvDrag && cvDrag.type === 'node') { cvPush(true, '移动镜头'); cvMarkDirty(); }
      cvDrag = null;
    }
    function cvZoom(delta) {
      const cv = state.cv;
      const el = cvStageEl();
      const r = el ? el.getBoundingClientRect() : { width: 800, height: 480 };
      const mx = r.width / 2, my = r.height / 2;
      const nz = Math.min(2, Math.max(0.3, cv.view.z * (delta > 0 ? 1.2 : 1 / 1.2)));
      const wx = (mx - cv.view.x) / cv.view.z, wy = (my - cv.view.y) / cv.view.z;
      cv.view.x = mx - wx * nz; cv.view.y = my - wy * nz; cv.view.z = nz;
    }
    function cvZoomReset() { state.cv.view = { x: 40, y: 20, z: 1 }; }

    // ── 镜头节点增删改 ──
    function cvNewNode(x, y) {
      const cv = state.cv;
      if (cv.nodes.length >= cvMaxNodes()) { toast('最多 ' + cvMaxNodes() + ' 个镜头', 'warn'); return null; }
      // 单镜时长独立 4~15 秒(逐镜发布每镜一条独立视频), 不再被"全片 15 秒"额度卡住
      return {
        id: cvNid(), x: Math.round(x), y: Math.round(y), title: '', prompt: '',
        duration: CV_DEF_DUR, images: [], size: '', camera: '',
        transition: '', collapsed: false, characters: null, preview: '',
      };
    }
    function cvAddNode(silent) {
      const cv = state.cv;
      if (!silent && !cvGate()) return null;
      const n = cvNewNode(cvPosAt(cv.nodes.length).x, cvPosAt(cv.nodes.length).y);
      if (!n) return null;
      cv.nodes.push(n);
      cv.sel = n.id;
      if (!silent) { cvPush(true, '加镜头'); cvMarkDirty(); }
      else cvPush(true);
      return n;
    }
    function cvDelNode(n) {
      const cv = state.cv;
      cv.nodes = cv.nodes.filter(x => x.id !== n.id);
      if (cv.sel === n.id) cv.sel = null;
      cvPush(true, '删镜头'); cvMarkDirty();
    }
    function cvDupNode(n) {
      const cv = state.cv;
      if (cv.nodes.length >= cvMaxNodes()) return toast('最多 ' + cvMaxNodes() + ' 个镜头', 'warn');
      const copy = JSON.parse(JSON.stringify(n));
      copy.id = cvNid();
      copy.x += 40; copy.y += 40;
      cv.nodes.splice(cv.nodes.indexOf(n) + 1, 0, copy);
      cvPush(true, '复制镜头'); cvMarkDirty();
    }
    function cvMoveNode(n, dir) {
      const cv = state.cv;
      const i = cv.nodes.indexOf(n), j = i + dir;
      if (j < 0 || j >= cv.nodes.length) return;
      cv.nodes.splice(i, 1); cv.nodes.splice(j, 0, n);
      cvPush(true, '调整顺序'); cvMarkDirty();
    }
    function cvFold(n) { n.collapsed = !n.collapsed; cvPush(true, '折叠镜头'); cvMarkDirty(); }
    function cvTouch(label) { cvPush(false, label); cvMarkDirty(); }
    function cvMetaChange() { cvPush(true); cvMarkDirty(); }
    function cvSetDuration(n, v, input) {
      // 单镜时长 4~15 秒(逐镜发布每镜独立成片); 「整片成片」由服务端按比例压到 15 秒
      v = Math.max(CV_MIN_DUR, Math.min(CV_MAX_DUR, parseInt(v, 10) || CV_DEF_DUR));
      n.duration = v;
      if (input && parseInt(input.value, 10) !== v) input.value = v;
      cvTouch('改时长');
    }
    function cvLayout() {
      const cv = state.cv;
      cv.nodes.forEach((n, i) => { const p = cvPosAt(i); n.x = p.x; n.y = p.y; });
      cvZoomReset();
      cvPush(true, '整理布局'); cvMarkDirty();
    }

    // ── 节点参考图: 本机选图 → 桥上传站端 ai_ref 临时直链 → 存进节点 ──
    async function cvPickImages(n) {
      const left = cvMaxImgs() - (n.images || []).length;
      if (left <= 0) return toast('每个镜头最多 ' + cvMaxImgs() + ' 张参考图', 'warn');
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;                     // 用户取消
      state.cv.uploading++;
      try {
        for (const it of items) {
          if (n.images.length >= cvMaxImgs()) { toast('每个镜头最多 ' + cvMaxImgs() + ' 张, 多余的未添加', 'warn'); break; }
          const up = await callApi('canvas_upload_image', it.path);
          if (!up.ok) { toast(up.msg || '参考图上传失败', 'error'); continue; }
          const url = up.data && up.data.url;
          if (url && !n.images.includes(url)) n.images.push(url);
        }
      } finally { state.cv.uploading--; }
      cvPush(true, '加参考图'); cvMarkDirty();
    }
    function cvRemoveImg(n, j) { n.images.splice(j, 1); cvPush(true, '删参考图'); cvMarkDirty(); }

    // ── 角色卡(角色图自动出现在每一镜, 保证全片同一个人) ──
    function cvAddChar() {
      const cv = state.cv;
      if (!cvGate()) return;
      if (cv.chars.length >= 8) return toast('最多 8 张角色卡', 'warn');
      cv.chars.push({
        id: ('c' + Date.now().toString(36) + Math.floor(Math.random() * 999)).slice(0, 32),
        type: 'char', name: '', desc: '', img: '',
      });
      cvPush(true, '加角色卡'); cvMarkDirty();
    }
    function cvDelChar(c) {
      state.cv.chars = state.cv.chars.filter(x => x.id !== c.id);
      cvPush(true, '删卡片'); cvMarkDirty();
    }
    async function cvPickCharImg(c) {
      const r = await callApi('pick_ref_images', false);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = r.data && r.data.items && r.data.items[0];
      if (!it) return;                               // 用户取消
      const up = await callApi('canvas_upload_image', it.path);
      if (!up.ok) return toast(up.msg || '图片上传失败', 'error');
      c.img = (up.data && up.data.url) || '';
      cvPush(true, '换卡片图'); cvMarkDirty();
    }
    function cvRmCharImg(c) { c.img = ''; cvPush(true, '删卡片图'); cvMarkDirty(); }
    function cvTouchChar() { cvTouch('改卡片'); }
    // 这个角色在这一镜上不上镜(null=全部上镜; []=一个都不上镜; 数组=只有列出的上镜)
    function cvToggleChar(n, cid) {
      const all = state.cv.chars.filter(c => c.type === 'char').map(c => c.id);
      const cur = (n.characters === null || n.characters === undefined) ? all.slice() : n.characters.slice();
      const i = cur.indexOf(cid);
      if (i >= 0) cur.splice(i, 1); else cur.push(cid);
      n.characters = (cur.length === all.length) ? null : cur;
      cvPush(true, '改本镜角色'); cvMarkDirty();
    }
    function cvCharOn(n, c) { return !n.characters || n.characters.indexOf(c.id) >= 0; }

    // ── 自动保存(1.5s 防抖): 服务端清洗节点 + 15 秒裁剪 + ai_ref 图持久化 ──
    function cvMarkDirty() {
      const cv = state.cv;
      cv.dirty = true;
      cv.saveTxt = '未保存…';
      clearTimeout(cvSaveTimer);
      // 有新改动 → 取消旧的重试计划, 交给 1.5s 防抖保存(避免双重保存打架)
      clearTimeout(cvRetryTimer); cvRetryLeft = 0;
      cvSaveTimer = setTimeout(() => { cvSave(true); }, 1500);
    }
    function scheduleCvRetry() {
      const cv = state.cv;
      clearTimeout(cvRetryTimer);
      if (cvRetryLeft >= CV_RETRY_MAX) {
        cv.saveTxt = '保存失败·请手动改一处重试';
        return;
      }
      cvRetryLeft++;
      cv.saveTxt = '保存失败·8秒后自动重试';
      cvRetryTimer = setTimeout(() => {
        if (cv.dirty) cvSave(true);              // 失败时 dirty 仍为 true → 重试
        else cvRetryLeft = 0;                    // 内容已被后续保存接管, 不再重试
      }, CV_RETRY_DELAY);
    }
    async function cvSave(silent) {
      const cv = state.cv;
      if (!cvHasContent()) return { ok: true };      // 空画布不落库, 免得列表堆垃圾草稿
      if (cv.saving) { cvMarkDirty(); return { ok: true }; }
      cv.saving = true;
      let r;
      try {
        r = await callApi('canvas_save', {
          id: cv.id, title: cv.title, global_prompt: cv.global, style: cv.style,
          nodes: cv.nodes, characters: cv.chars,
        });
      } finally { cv.saving = false; }
      if (!r.ok) {
        cv.saveTxt = '保存失败·改动后重试';
        if (!silent) toast(r.msg || '保存失败', 'error');
        else scheduleCvRetry();                    // P0-2: 自动保存失败 → 静默延迟重试
        return r;
      }
      const d = r.data || {};
      cv.id = (d.canvas && d.canvas.id) || 0;
      clearTimeout(cvRetryTimer); cvRetryLeft = 0; // 保存成功 → 重试计划清零
      // 服务端可能裁剪超时长节点 / 把 ai_ref 图改写成 canvas 持久路径 —— 原地同步
      if (d.canvas && d.canvas.nodes) cv.nodes = d.canvas.nodes;
      if (d.canvas && d.canvas.characters) cv.chars = d.canvas.characters;
      if (d.dropped) toast(d.dropped + ' 个镜头在整片成片(15 秒)时被裁掉, 逐镜发布不受影响', 'warn');
      cv.dirty = false;
      cv.saveTxt = '已保存 ' + new Date().toTimeString().slice(0, 5);
      cvPush(true);                                  // 服务端改写后同步撤销栈顶
      return r;
    }

    // ── 我的画布列表 ──
    // 列表时间: 今天只报 时:分, 今年报 月-日 时:分, 更早带年份
    function cvListTime(ts) {
      const t = toTs(ts);
      if (!t) return '—';
      const d = new Date(t * 1000), now = new Date();
      const p = x => String(x).padStart(2, '0');
      const hm = p(d.getHours()) + ':' + p(d.getMinutes());
      if (d.toDateString() === now.toDateString()) return '今天 ' + hm;
      const md = (d.getMonth() + 1) + '-' + d.getDate() + ' ' + hm;
      return d.getFullYear() === now.getFullYear() ? md : d.getFullYear() + '-' + md;
    }
    async function cvOpenList() {
      const cv = state.cv;
      cv.listDlg = true; cv.listLoading = true;
      const r = await callApi('canvas_list');
      cv.listLoading = false;
      if (r.ok) cv.list = (r.data && r.data.list) || [];
      else toast(r.msg || '列表加载失败', 'error');
    }
    function cvListDur(rec) { return rec.duration || 0; }
    async function cvListOpenItem(rec) {
      const r = await callApi('canvas_load', rec.id);
      if (!r.ok) return toast(r.msg || '读取失败', 'error');
      const c = (r.data && r.data.canvas) || {};
      cvResetAll();
      state.cv.id = c.id || rec.id;
      state.cv.title = c.title || '';
      state.cv.global = c.global_prompt || '';
      state.cv.style = c.style || '';               // 全局画面风格(2026-11-06 P1-2)
      state.cv.nodes = (c.nodes || []).map(n => Object.assign({
        id: 'n', x: 0, y: 0, title: '', prompt: '', duration: CV_DEF_DUR, images: [],
        size: '', camera: '', transition: '', collapsed: false, characters: null,
        preview: '',                                // AI 概念图(旧数据没有该字段)
      }, n));
      state.cv.chars = c.characters || [];
      state.cv.listDlg = false;
      cvPush(true);                                  // 建立初始快照(撤销栈从此起步)
      state.cv.saveTxt = '已加载·改动后自动保存';
      toast('画布「' + (c.title || rec.title || '未命名') + '」已载入', 'success');
    }
    async function cvListDelItem(rec) {
      const yes = await askConfirm({
        title: '删除画布',
        message: '将删除「' + (rec.title || '未命名画布') + '」及其参考图, 不可恢复, 继续?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('canvas_delete', rec.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('已删除', 'success');
      if (state.cv.id === rec.id) cvResetAll();   // 删的是当前画布 → 回空画布(需先新建才能再操作)
      cvOpenList();
    }
    // ── 新建画布(2026-11-06): 弹窗输入画布名称 → 创建并落库 → 画布内容全部重置 ──
    // 2026-11-06(流程收口): 未建画布时所有改动入口统一拦到「新建画布」弹窗
    function cvGate() {
      if (cvReady()) return true;
      cvOpenNew(true);
      toast('请先新建画布', 'warn');
      return false;
    }
    async function cvOpenNew(auto) {
      const cv = state.cv;
      if (!auto && cv.dirty && cvHasContent()) {
        const yes = await askConfirm({
          title: '新建画布',
          message: '当前画布有未保存的改动, 新建后这些改动会丢失(已保存的部分仍在「我的画布」), 继续?',
          okText: '新建',
        });
        if (!yes) return;
      }
      cv.newName = '';
      cv.newDlg = true;
    }
    async function cvCreateCanvas() {
      const cv = state.cv;
      const name = (cv.newName || '').trim();
      if (!name) return toast('先给画布起个名字', 'warn');
      cvResetAll();                                  // 画布内容全部重置(镜头/角色/提示词/撤销栈)
      cv.title = name;
      cvPush(true);                                  // 建立初始快照(撤销栈从此起步)
      const r = await cvSave(true);                  // 立即落库: 「我的画布」立即可见
      if (!r.ok) cvMarkDirty();                      // 落库失败不阻断, 下次改动自动重试
      cv.newDlg = false;
      toast('画布「' + name + '」已创建, 点「新镜头」或「AI 分镜」开始编排', 'success');
    }

    // ── AI 写分镜: 一句话创意 → N 个镜头(总时长恰好 15 秒, 服务端按次扣费) ──
    function cvAiOpen() {
      const cv = state.cv;
      if (!cvGate()) return;
      cv.aiIdea = ''; cv.aiResult = null;
      cv.aiDlg = true;
    }
    async function cvAiRun() {
      const cv = state.cv;
      const idea = cv.aiIdea.trim();
      if (!idea) return toast('先描述一下你想要的视频创意', 'warn');
      if (cv.aiBusy) return;
      cv.aiBusy = true;
      try {
        const r = await callApi('canvas_ai_shots', idea, cv.aiCount);
        if (!r.ok) return toast(r.msg || 'AI 分镜失败', 'error');
        cv.aiResult = (r.data && r.data.shots) || [];
        if (r.data && r.data.power_after) state.power.balance = r.data.power_after;
        toast('已生成 ' + cv.aiResult.length + ' 个镜头'
          + (r.data && r.data.charged ? ', 扣算力 ' + r.data.charged : ''), 'success');
      } finally { cv.aiBusy = false; }
    }
    function cvAiUse(mode) {
      const cv = state.cv;
      const shots = cv.aiResult || [];
      if (!shots.length) return;
      const mk = (s, i) => Object.assign(cvNewNodeFromShot(s), cvPosAt(
        mode === 'replace' ? i : cv.nodes.length + i));
      if (mode === 'replace') {
        cv.nodes = shots.map((s, i) => mk(s, i));
        toast('画布已替换为 AI 分镜', 'success');
      } else {
        const add = [];
        for (const s of shots) {
          if (cv.nodes.length + add.length >= cvMaxNodes()) break;
          add.push(cvNewNodeFromShot(s, cvPosAt(cv.nodes.length + add.length)));
        }
        if (!add.length) return toast('最多 ' + cvMaxNodes() + ' 个镜头', 'warn');
        cv.nodes.push(...add);
        toast('已追加 ' + add.length + ' 个镜头', 'success');
      }
      cv.aiDlg = false;
      cvPush(true, 'AI 分镜'); cvMarkDirty();
    }
    // AI 分镜结果 → 画布节点(放置坐标由调用方给定)
    function cvNewNodeFromShot(s, pos) {
      return {
        id: cvNid(),
        x: pos ? pos.x : 60, y: pos ? pos.y : 80,
        title: s.title || '', prompt: s.prompt || '',
        duration: Math.max(CV_MIN_DUR, Math.min(CV_MAX_DUR, parseInt(s.duration, 10) || CV_DEF_DUR)),
        images: [], size: s.size || '', camera: s.camera || '',
        transition: s.transition || '', collapsed: false, characters: null, preview: '',
      };
    }

    // ── 预览(不建单不扣费) + 发起视频(带数据跳豆包视频页) ──
    async function cvPreview() {
      const cv = state.cv;
      if (!cvGate()) return;
      if (!cv.nodes.length) return toast('画布上还没有镜头, 先添加一个吧', 'warn');
      cv.prevDlg = true; cv.prevLoading = true; cv.prevData = null;
      try {
        const r = await callApi('canvas_preview', cv.nodes, cv.global, cv.chars, cv.style);
        if (!r.ok) { cv.prevDlg = false; return toast(r.msg || '预览失败', 'error'); }
        cv.prevData = r.data;
      } finally { cv.prevLoading = false; }
    }
    async function cvLaunch() {
      const cv = state.cv;
      const d = cv.prevData;
      if (!d || !d.prompt) return toast('没有可发起的内容, 先预览一次', 'warn');
      if (cv.launching) return;
      cv.launching = true;
      try {
        // 先落一次库: 参考图持久化 + 画布记录可追溯(失败不阻断发起 —— 图片直链仍可用)
        await cvSave(true);
        await cvApplyToVideoForm(d);
        cv.prevDlg = false;
      } finally { cv.launching = false; }
    }
    // 预览数据 → 先弹引擎选择(豆包/云端Minimax-H3); 参考图两引擎都收 —— 公网直链图
    // 下载成本机文件 → 按本机路径挂参考图(豆包传站端临时直链, H3 传服务端临时文件名)
    function cvApplyToVideoForm(d) {
      engSelOpen({
        title: '分镜画布 · 全片 ' + ((state.cv && state.cv.ratio) || '9:16'),
        shots: 1,
        prompt: d.prompt || '',
        // 2026-12-22(第十二批): 比例跟着画布走, 不再沿用通用视频页表单的当前比例
        ratio: (state.cv && state.cv.ratio) || '9:16',
        go: () => cvApplyPick('doubao', d),
        goH3: () => cvApplyPick('h3', d),
        goH3s: () => cvApplyPick('h3s', d),      // 云端Seedance 2.0 fast(2026-11-27)
        goH3s25: () => cvApplyPick('h3s25', d),  // 云端Seedance 2.5(2026-11-30)
        // 2026-12-20: 新增 3 个云端模型(画布发起也按引擎分流)
        goH3s26: () => cvApplyPick('h3s26', d),
        goHappywan: () => cvApplyPick('happywan', d),
        goPixverse: () => cvApplyPick('pixverse', d),
      });
      return true;
    }
    // 2026-12-22(第十三批): 画布 → 发片页的跨页接力:
    //   落地页说清"这是第几镜 / 已经带了什么 / 下一步干什么", 提交完还能一键回画布。
    function cvApplyHandoff(shotLabel, imgCount, pageName) {
      setHandoff('canvas', '分镜画布',
                 (shotLabel || '这一镜') + '的提示词和 ' + (imgCount || 0) + ' 张参考图已经带到「' + pageName + '」',
                 '下一步: 核对参数后点「提交」, 这一镜就会进队列', '回到画布',
                 function () { goPage('canvas'); });
    }
    async function cvApplyPick(engine, d) {
      // 2026-12-22(第十一批): 跨页接力 —— 从画布跳到通用发片页, 原来客户不知道"这是第几镜"
      const _cvNodes = (state.cv && state.cv.nodes) || [];
      const _cvIdx = (d && d.id != null) ? _cvNodes.findIndex(n => n.id === d.id) : -1;
      const shotLabel = (_cvIdx >= 0) ? ('第 ' + (_cvIdx + 1) + ' / ' + _cvNodes.length + ' 镜 ') : '';
      // 2026-12-22(第十二批): 全片比例只有一个来源 = 画布的 ratio(默认 9:16 竖屏)
      const _cvRatio = (state.cv && state.cv.ratio) || '9:16';
      let items = [];
      if ((d.images || []).length) {
        const r = await callApi('canvas_download_images', d.images);
        if (!r.ok) { toast(r.msg || '参考图下载失败, 请重试', 'error'); return false; }
        items = (r.data && r.data.items) || [];
      }
      if (engine === 'h3') {
        const f = state.typeForms.ai_h3;
        f.ratio = _cvRatio;            // 2026-12-22(第十二批): 全片统一比例
        const kept = items.slice(0, 8);
        f.prompt = renumberAtImages(d.prompt || '', kept.map((_, i) => i + 1));
        f.refImages = kept.map(it => ({ path: it.local, name: '画布参考_' + it.name + '.png', url: '' }));
        for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
        goPage('ai_h3');
        cvApplyHandoff(shotLabel, f.refImages.length, '云端Minimax-H3');
        if (items.length > 8) toast('参考图超出 8 张上限, 只带了前 8 张(提示词里的 @图片N 已重排)', 'warn');
        toast('已带' + shotLabel + '提示词和 ' + f.refImages.length + ' 张参考图跳转 云端Minimax-H3, 确认后提交', 'success');
        return true;
      }
      if (engine === 'h3s') {
        // 云端Seedance 2.0 fast: 只收图(≤9), 比例多 1:1, 时长固定 15 秒
        const f = state.typeForms.ai_h3s;
        f.ratio = _cvRatio;            // 2026-12-22(第十二批): 全片统一比例
        const kept = items.slice(0, 9);
        f.prompt = renumberAtImages(d.prompt || '', kept.map((_, i) => i + 1));
        f.refImages = kept.map(it => ({ path: it.local, name: '画布参考_' + it.name + '.png', url: '' }));
        for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
        goPage('ai_h3s');
        cvApplyHandoff(shotLabel, f.refImages.length, '云端Seedance 2.0 fast');
        if (items.length > 9) toast('参考图超出 9 张上限, 只带了前 9 张(提示词里的 @图片N 已重排)', 'warn');
        toast('已带' + shotLabel + '提示词和 ' + f.refImages.length + ' 张参考图跳转 云端Seedance 2.0 fast, 确认后提交', 'success');
        return true;
      }
      if (engine === 'h3s25' || engine === 'h3s26' || engine === 'happywan' || engine === 'pixverse') {
        // 云端模型族(2.5/2.6/HappyWan/PixVerse V7): 只收图, 比例多 1:1, 时长按各模型档位
        const c = LJ_ENG[engine];
        const f = state.typeForms[c.type];
        f.ratio = _cvRatio;            // 2026-12-22(第十二批): 全片统一比例
        const kept = items.slice(0, c.maxImg);
        f.prompt = renumberAtImages(d.prompt || '', kept.map((_, i) => i + 1));
        f.refImages = kept.map(it => ({ path: it.local, name: '画布参考_' + it.name + '.png', url: '' }));
        for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
        goPage(c.type);
        cvApplyHandoff(shotLabel, f.refImages.length, c.label);
        if (items.length > c.maxImg) toast('参考图超出 ' + c.maxImg + ' 张上限, 只带了前 ' + c.maxImg + ' 张(提示词里的 @图片N 已重排)', 'warn');
        toast('已带' + shotLabel + '提示词和 ' + f.refImages.length + ' 张参考图跳转 ' + c.label + ', 确认后提交', 'success');
        return true;
      }
      const f = state.typeForms.video;
      f.ratio = _cvRatio;              // 2026-12-22(第十二批): 全片统一比例(不再随视频页表单漂移)
      f.prompt = renumberAtImages(d.prompt || '', items.map((_, i) => i + 1));
      f.refImages = items.map(it => ({ path: it.local, name: '画布参考_' + it.name + '.png', url: '' }));
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      goPage('video');
      cvApplyHandoff(shotLabel, f.refImages.length, '豆包视频');
      // 豆包视频参考图上限 9 张: 服务端已按「角色图优先」裁过, 这里只负责告诉用户裁了多少
      if (d.images_dropped) toast('参考图超出 9 张上限, 只带了前 9 张(角色图优先)', 'warn');
      toast('已带' + shotLabel + '提示词和 ' + f.refImages.length + ' 张参考图跳转豆包视频, 确认后提交', 'success');
      return true;
    }
    // ── 逐镜批量出片(2026-11-25, 竞品「无限发布」等价体验) ──
    // 每镜一条自包含提示词 + 本镜参考图 → 选引擎(豆包/云端Minimax-H3) → 桥端逐镜
    // 下载参考图并独立入队, 队列串行生成, 出片自动落 downloads/。与「预览并发起」
    // (整条 15 秒提示词填表单)互补: 这是一键多任务无人值守, 那是单任务手动微调。
    async function cvBatchPublish() {
      const cv = state.cv;
      if (!cvGate()) return;
      if (!cv.nodes.length) return toast('画布上还没有镜头, 先添加一个吧', 'warn');
      if (cv.batchBusy) return toast('批量发布正在进行中, 请勿重复点击', 'warn');
      cv.batchBusy = true;
      try {
        // 先落库(参考图持久化 + 画布记录可追溯), 再拿逐镜拆分数据(每镜独立提示词+参考图直链)
        await cvSave(true);
        const r = await callApi('canvas_preview', cv.nodes, cv.global, cv.chars, cv.style, 'per_shot');
        if (!r.ok) return toast(r.msg || '逐镜拆分失败', 'error');
        const shots = (r.data && r.data.shots) || [];
        if (!shots.length) return toast('没有可发布的镜头, 每镜至少要有画面描述或填全局提示词', 'warn');
        engSelOpen({
          title: '逐镜批量出片 · ' + shots.length + ' 镜',
          shots: shots.length,
          prompt: '每镜一条独立任务(自包含提示词 + 本镜参考图), 队列串行生成, 出片自动下载到本机。'
                  + '选豆包=占账号额度可选清晰度; 选 H3=按次计费, 提交撞限流自动等待重试。',
          accountModes: true,                      // 豆包账号模式选择(多号轮换/单号排队)
          ratio: (state.cv && state.cv.ratio) || '9:16',
          go: (res, acc) => cvBatchPublishGo(shots, 'doubao', res, acc),
          goH3: () => cvBatchPublishGo(shots, 'h3', '', null),
          goH3s: () => cvBatchPublishGo(shots, 'h3s', '', null),
          goH3s25: () => cvBatchPublishGo(shots, 'h3s25', '', null),
          // 2026-12-20: 新增 3 个云端模型(按秒计费, 逐镜各一条任务)
          goH3s26: () => cvBatchPublishGo(shots, 'h3s26', '', null),
          goHappywan: () => cvBatchPublishGo(shots, 'happywan', '', null),
          goPixverse: () => cvBatchPublishGo(shots, 'pixverse', '', null),
        });
      } finally { cv.batchBusy = false; }
    }
    // 2026-12-22(第十三批): 真正扣费的 canvas_batch_publish 原来完全裸奔 → 连点会重复入队重复扣费。
    //   锁只加在这一层; engine/resolution/ratio/account/duration 任何一个入参都不动。
    async function cvBatchPublishGo(shots, engine, resolution, acc) {
      if (state.cv.pubBusy) return toast('批量发布正在进行中, 请勿重复点击', 'warn');
      state.cv.pubBusy = true;
      try {
        await cvBatchPublishGoReal(shots, engine, resolution, acc);
      } finally { state.cv.pubBusy = false; }
    }
    async function cvBatchPublishGoReal(shots, engine, resolution, acc) {
      const n = shots.length;
      if (engine === 'h3' || engine === 'h3s' || ljIs(engine)) {
        // H3 0.8 算力/镜 / Seedance2.0 1.6 算力/镜 / 云端模型族按秒计费(单价 × 秒数)
        const isS = engine === 'h3s';
        const ljc = LJ_ENG[engine] || null;
        const form = ljc ? state.typeForms[ljc.type] : (isS ? state.typeForms.ai_h3s : state.typeForms.ai_h3);
        const secs = ljc ? ljDur(engine) : 15;
        const unit = ljc ? powerPrice(ljc.type) : (isS ? powerPrice('ai_h3s') : powerPrice('ai_h3'));
        const cost = (ljc ? (n * unit * secs) : (n * unit)).toFixed(2).replace(/\.00$/, '');
        const engName = ljc ? ljc.label : (isS ? '云端Seedance 2.0 fast' : '云端Minimax-H3');
        const billText = ljc ? ('按秒计费 ' + unit + ' 算力/秒 × ' + secs + ' 秒')
                             : ('按次计费 ' + unit + ' 算力/镜');
        const yes = await askConfirm({ title: '逐镜批量出片(' + engName + ')', okText: '出片 ' + n + ' 镜',
          message: '将逐镜发起 ' + n + ' 镜 ' + engName + ' 视频, ' + billText
                 + ', 预计消耗 ' + cost
                 + ' 算力(比例 ' + ((form && form.ratio) || '16:9')
                 + ')。\n每镜独立任务, 提交撞限流自动排队重试, 出片落本机 downloads。确认发布?' });
        if (!yes) return;
      } else {
        // 豆包账号模式说明(2026-11-26): 轮换=LRU摊匀防风控 / 单号=固定一号串行
        const accText = engAccModeText(acc, n);
        const yes = await askConfirm({ title: '逐镜批量出片(豆包)', okText: '出片 ' + n + ' 镜',
          message: '将逐镜发起 ' + n + ' 镜豆包视频任务, 队列串行生成, 清晰度 '
                 + ({ '720p': '720P', '1080p': '1080P', '2k': '2K', '4k': '4K' }[resolution] || '720P')
                 + '。' + (accText ? accText + '\n' : '') + '确认发布?' });
        if (!yes) return;
      }
      const ljc2 = LJ_ENG[engine] || null;
      // 2026-12-22(第十二批): 比例只有一个来源 = 画布的"全片比例"(默认 9:16 竖屏)。
      //   原来读通用豆包视频页表单的当前比例(默认 16:9 横屏) → 同一客户在剧本分镜出竖屏、
      //   在画布出横屏, 全片比例对不上。
      const ratio = (state.cv && state.cv.ratio) || '9:16';
      const account = (engine === 'h3' || engine === 'h3s' || ljIs(engine)) ? '' : engAccKeyOf(acc, '');
      const duration = ljc2 ? ljDur(engine)
                      : engine === 'h3s25' ? (Number((state.typeForms.ai_h3s25 || {}).duration) || 15)
                      : engine === 'h3s' ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
      const r = await callApi('canvas_batch_publish', shots, engine, resolution || '', ratio, account, duration);
      toast(r.msg || (r.ok ? '已逐镜入队' : '发布失败'), r.ok ? 'success' : 'error');
      if (r.ok) {
        goPage('home');
        // 2026-12-22(第十一批): 跨页接力 —— 告诉客户片子去哪了
        setHandoff('canvas', '分镜画布', n + ' 镜已入队, 队列串行生成',
                   '出片会自动下载到本机; 进度看首页「排队 / 生成中」', '打开下载目录', function () { revealDownloads(); });
      }
    }

    // 「我的画布」列表: 不打开画布, 直接把一条已保存画布应用到豆包视频(同爆品复刻「使用」)
    async function cvListApplyVideo(rec) {
      const r0 = await callApi('canvas_load', rec.id);
      if (!r0.ok) return toast(r0.msg || '读取失败', 'error');
      const c = (r0.data && r0.data.canvas) || {};
      const nodes = c.nodes || [];
      if (!nodes.length) return toast('这个画布还没有镜头, 先打开补一补吧', 'warn');
      toast('正在拼装「' + (rec.title || '未命名画布') + '」的分镜提示词…');
      const r = await callApi('canvas_preview', nodes, c.global_prompt || '', c.characters || [],
        c.style || '');
      if (!r.ok) return toast(r.msg || '预览失败', 'error');
      state.cv.listDlg = false;
      await cvApplyToVideoForm(r.data || {});
      if (r.data && r.data.dropped) toast(r.data.dropped + ' 个镜头在整片成片(15 秒)时没带上, 逐镜发布不受影响', 'warn');
    }
    function cvCopyPrompt() {
      const cv = state.cv;
      const p = (cv.prevData && cv.prevData.prompt) || '';
      if (!p) return;
      navigator.clipboard.writeText(p).then(
        () => toast('提示词已复制', 'success'),
        () => toast('复制失败, 请手动选择复制', 'error'));
    }

    // ── 全局画面风格(P1-2): 拼进全片提示词的统一风格, 预设一键选 / 自由填写 ──
    // 预设只是快捷入口, 服务端 normalizeStyle 允许 500 字内自由文本
    const CV_STYLES = [
      { name: '电影写实', style: '电影写实, 自然光影, 浅景深, 电影级调色' },
      { name: '国风水墨', style: '国风水墨画, 大面积留白, 淡雅青绿, 宣纸质感' },
      { name: '赛博朋克', style: '赛博朋克, 霓虹灯光, 雨夜反射, 高对比冷暖撞色' },
      { name: '日系清新', style: '日系清新, 柔和自然光, 低饱和奶油色, 胶片颗粒' },
      { name: '复古胶片', style: '复古胶片质感, 颗粒感, 暖黄调, 轻微漏光' },
      { name: '3D动画', style: '3D 卡通渲染, 明快色彩, 柔和阴影, 动画电影质感' },
      { name: '商业大片', style: '商业广告大片, 精修布光, 高饱和, 质感细节锐利' },
      { name: '暗黑悬疑', style: '暗黑悬疑氛围, 高对比布光, 冷色调, 重阴影' },
    ];
    function cvStyleOpen() {
      if (!cvGate()) return;
      state.cv.styleDlg = true;
    }
    function cvStylePick(s) {
      state.cv.style = s;
      cvPush(true, '改画面风格'); cvMarkDirty();
      toast(s ? '画面风格已设置' : '画面风格已清空', 'success');
    }
    function cvStyleSave() {
      state.cv.styleDlg = false;
      cvPush(true, '改画面风格'); cvMarkDirty();
    }

    // ── AI 概念图(P1-1): 单镜 → tt-image-2.5 出一张静态概念图挂到节点上 ──
    // 仅画布视觉预览: 不进提示词、不占 9 张参考图预算(服务端只认 images 字段)
    async function cvShotImage(n) {
      if (!cvGate()) return;
      if (!(n.prompt || '').trim()) return toast('先写这一镜的画面描述, 再生成概念图', 'warn');
      const cv = state.cv;
      if (cv.genId) return toast('有一张概念图正在生成, 等它完成再试', 'warn');
      cv.genId = n.id;
      try {
        const r = await callApi('canvas_shot_image', {
          title: n.title || '', prompt: n.prompt, size: n.size || '',
          camera: n.camera || '', style: cv.style || '',
        });
        if (!r.ok) return toast(r.msg || '概念图生成失败', 'error');
        n.preview = (r.data && r.data.url) || '';
        if (r.data && r.data.power_after) state.power.balance = r.data.power_after;
        cvPush(true, 'AI概念图'); cvMarkDirty();
        toast('概念图已挂到这一镜(仅预览, 不占参考图预算)', 'success');
      } finally { cv.genId = null; }
    }
    function cvRmShotImage(n) { n.preview = ''; cvPush(true, '删概念图'); cvMarkDirty(); }

    // ── 单镜试拍(P1-3): 只带这一镜(描述+参考图+角色图)跳豆包视频快速验证 ──
    // 复用预览拼装(不扣费不建单), 试完不满意回画布继续改
    async function cvTryShot(n) {
      if (!cvGate()) return;
      if (!(n.prompt || '').trim()) return toast('先写这一镜的画面描述, 再试拍', 'warn');
      const cv = state.cv;
      if (cv.trying) return;
      cv.trying = n.id;
      try {
        const r = await callApi('canvas_preview', [n], cv.global, cv.chars, cv.style);
        if (!r.ok) return toast(r.msg || '试拍失败', 'error');
        const ok = await cvApplyToVideoForm(r.data || {});
        if (ok !== false) toast('已把「' + (n.title || '这一镜') + '」带到豆包视频试拍', 'success');
      } finally { cv.trying = null; }
    }

    // ── 内置模板库(P1-4): 6 套 15 秒成片结构, 一键铺满画布 ──
    async function cvTplOpen() {
      const cv = state.cv;
      cv.tplDlg = true;
      if (cv.tplList.length) return;                 // 服务端静态数据, 拉一次就够
      cv.tplLoading = true;
      const r = await callApi('canvas_templates');
      cv.tplLoading = false;
      if (r.ok) cv.tplList = (r.data && r.data.list) || [];
      else toast(r.msg || '模板加载失败', 'error');
    }
    function cvTplDur(tpl) {
      return (tpl.nodes || []).reduce((a, n) => a + (parseInt(n.duration, 10) || 0), 0);
    }
    function cvTplUse(tpl, mode) {
      const cv = state.cv;
      const shots = tpl.nodes || [];
      if (!shots.length) return;
      if (mode === 'replace') {
        cv.nodes = shots.map((s, i) => Object.assign(cvNewNodeFromShot(s), cvPosAt(i)));
        cv.chars = [];                               // 模板不带角色, 替换时清掉旧角色防串戏
        cv.global = tpl.global || '';
        cv.style = tpl.style || '';
        cv.sel = null;
        toast('已套用「' + tpl.name + '」: ' + shots.length + ' 镜 / ' + cvTplDur(tpl) + ' 秒', 'success');
      } else {
        const add = [];
        for (const s of shots) {
          if (cv.nodes.length + add.length >= cvMaxNodes()) break;
          add.push(cvNewNodeFromShot(s, cvPosAt(cv.nodes.length + add.length)));
        }
        if (!add.length) return toast('最多 ' + cvMaxNodes() + ' 个镜头', 'warn');
        cv.nodes.push(...add);
        toast('已追加 ' + add.length + ' 个镜头', 'success');
      }
      cv.tplDlg = false;
      cvZoomReset();
      cvPush(true, '套用模板'); cvMarkDirty();
    }

    // ── 视频模板库(2026-11-12): 剧情模板浏览 → 换商品名 → 一键填豆包视频页 ──
    // 分工: 模板维护在总后台, 商品名替换走服务端确定性替换(不用 LLM);
    // EXE 只做: 全量拉取本地缓存 → 分类/搜索过滤 → 详情预览 → 提示词填豆包视频表单。
    async function vtEnter() {
      const v = state.vt;
      if (v.list.length || v.loading) return;        // 拉一次就缓存, 「刷新」按钮才重拉
      await vtLoad();
    }
    async function vtLoad() {
      const v = state.vt;
      v.loading = true; v.err = '';
      const r = await callApi('vtpl_list');
      v.loading = false;
      if (r.ok) {
        v.list = (r.data && r.data.list) || [];
        v.categories = (r.data && r.data.categories) || [];
      } else {
        v.err = r.msg || '模板加载失败';
      }
    }
    async function vtReload() {                      // 总后台刚更新的模板手动同步
      state.vt.list = []; state.vt.categories = [];
      await vtLoad();
      if (!state.vt.err) toast('已同步最新模板 ' + state.vt.list.length + ' 套', 'success');
    }
    // 分类 + 关键词本地过滤(模板渲染函数内调用: 读响应式依赖, 数据变化自动重渲染)
    function vtRows() {
      const v = state.vt;
      const kw = v.kw.trim().toLowerCase();
      return v.list.filter(t =>
        (!v.cat || t.category === v.cat) &&
        (!kw || ((t.title + ' ' + t.summary).toLowerCase().includes(kw))));
    }
    function vtOpen(t) {                             // 详情弹窗: 默认原文, 未做替换
      const v = state.vt;
      v.cur = t;
      v.product = '';
      v.prompt = t.text || '';
      v.replaced = false;
      v.dlg = true;
    }
    async function vtRewrite() {                     // 商品名替换预览(服务端确定性替换)
      const v = state.vt;
      if (!v.cur) return;
      if (!v.cur.product) return toast('该模板未配置原商品名, 请直接在提示词里自行修改', 'warn');
      const product = v.product.trim();
      if (!product) return toast('请先填写你的商品名', 'warn');
      v.busy = true;
      const r = await callApi('vtpl_rewrite', v.cur.id, product);
      v.busy = false;
      if (!r.ok) return toast(r.msg || '替换失败', 'error');
      const d = r.data || {};
      v.prompt = d.prompt || v.prompt;
      v.replaced = !!d.replaced;
      if (v.replaced) toast('已把「' + v.cur.product + '」替换为「' + product + '」, 确认无误后填入豆包视频页', 'success');
      else if (product === v.cur.product) toast('模板本来就是「' + product + '」, 无需替换', 'info');
      else toast('模板剧情里没有出现「' + v.cur.product + '」, 提示词未改动, 可直接手改', 'info');
    }
    function vtGo() {                                // 最终提示词 → 先选引擎(豆包/H3)再填对应页
      const v = state.vt;
      if (!v.cur) return;
      const prompt = (v.prompt || '').trim();
      if (!prompt) return toast('提示词为空, 请先选择模板', 'warn');
      const tips = Array.isArray(v.cur.ref_tips) ? v.cur.ref_tips.slice(0, 8) : [];
      engSelOpen({
        title: v.cur.title || '',
        shots: 1,
        prompt,
        go: () => {
          state.typeForms.video.prompt = prompt;
          // 参考图建议跟到豆包视频页: 按建议上传对应图片(用户可关闭横幅)
          v.tips = tips;
          v.tipsTitle = v.cur.title || '';
          v.tipsShow = tips.length > 0;
          v.dlg = false;
          goPage('video');
          toast('已填入豆包视频(模板「' + v.cur.title + '」), 按上方建议上传参考图后提交', 'success');
        },
        goH3: () => {
          engSelFillH3({ prompt });
          if (tips.length) toast('已填入 云端Minimax-H3(模板「' + v.cur.title + '」)。建议参考图: ' + tips.join('、'), 'info');
        },
        // 2026-12-20: 云端模型族(2.0 fast / 2.5 / 2.6 / HappyWan / PixVerse V7)同样可选
        goH3s: () => vtGoCloud('h3s', v.cur.title || '', prompt, tips),
        goH3s25: () => vtGoCloud('h3s25', v.cur.title || '', prompt, tips),
        goH3s26: () => vtGoCloud('h3s26', v.cur.title || '', prompt, tips),
        goHappywan: () => vtGoCloud('happywan', v.cur.title || '', prompt, tips),
        goPixverse: () => vtGoCloud('pixverse', v.cur.title || '', prompt, tips),
        close: () => { v.dlg = false; },
      });
    }
    // 视频模板 → 云端模型族: 带最终提示词跳对应页
    // (模板只给「建议参考图」文案, 图由客户自己上传; 参考图建议一并提示)
    function vtGoCloud(engine, title, prompt, tips) {
      if (engine === 'h3s') engSelFillH3s({ prompt });
      else engSelFillLj({ prompt }, engine);
      const nm = engine === 'h3s' ? '云端Seedance 2.0 fast' : ((LJ_ENG[engine] || {}).label || '云端模型');
      if (tips && tips.length)
        toast('已填入 ' + nm + '(模板「' + title + '」)。建议参考图: ' + tips.join('、'), 'info');
      else
        toast('已填入 ' + nm + '(模板「' + title + '」), 确认后提交', 'success');
    }
    function vtTipsClose() {                         // 关闭豆包视频页的参考图建议横幅
      state.vt.tipsShow = false;
    }
    function vtCoverFail(t) {                        // 远程封面挂了 → 占位图兜底
      state.vt.coverErr[t.id] = true;
    }


    // ── 编辑重试(2026-11-27) ─────────────────────────────────────────
    // 点「编辑重试」→ 把这条记录的提示词 + 素材 + 表单配置 **渲染到该引擎页上方的表单**,
    // 客户在上方改完点「提交」→ 发起一条新的生成记录(原记录保留)。
    // 为什么不用独立弹窗: 表单组件(提示词框/参考图条/比例档位/配音字幕/模板选择)现成一套,
    // 弹窗就得抄一遍, 抄漏一个字段就是"点了没反应"那类静默失效; 直接渲染到上方表单 0 重复组件。
    // 素材与提示词都在本机(params 里是本机绝对路径), 不落服务器。
    //
    // 表单状态快照: 提交时把用户填的表单原样存进 params._form(本机 sqlite, 不上服务器),
    // 编辑重试按快照 1:1 回填 —— 视频的配音/字幕/台词、小说的模板/题材这些都进快照,
    // 少了就是"回填完跟原任务不是一回事", 等于白回填。
    const ED_FORM_FIELDS = {
      chat: ['prompt', 'account_key'],
      image: ['prompt', 'ratio', 'mode', 'refImages', 'account_key'],
      video: ['prompt', 'ratio', 'resolution', 'sound', 'subtitle', 'lang', 'speed', 'bgm', 'tone',
              'sfx', 'soundExtra', 'subLang', 'subStyle', 'script', 'subExtra', 'noText', 'refImages',
              'portrait_stylize', 'account_key'],
      ai_image: ['prompt', 'mode', 'ratio', 'refImages'],
      ai_dh: ['prompt', 'image', 'sound'],
      ai_music: ['prompt', 'lyrics', 'mv', 'instr', 'gender'],
      ai_h3: ['prompt', 'ratio', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_h3s: ['prompt', 'ratio', 'duration', 'resolution', 'refImages'],
      ai_h3s25: ['prompt', 'ratio', 'duration', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_h3s26: ['prompt', 'ratio', 'duration', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_happywan: ['prompt', 'ratio', 'duration', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_pixverse: ['prompt', 'ratio', 'duration', 'resolution', 'refImages', 'refAudios'],
      ai_xcdh: ['prompt', 'preset', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_xcdh_img: ['prompt', 'ratio', 'refImages'],
      ai_agnes: ['prompt', 'seconds', 'ratio', 'resolution', 'refImages', 'refVideos', 'refAudios'],
      ai_db_guest: ['prompt', 'duration', 'ratio', 'refImages', 'portrait_stylize',
                     'use_proxy', 'dbg_mode'],
      novel: ['prompt', 'tpl', 'genre', 'style', 'words', 'chapters', 'cont', 'prev', 'sample',
              'account_key'],
      legal: ['prompt', 'tpl', 'docType', 'focus', 'account_key'],
      copywriter: ['prompt', 'tpl', 'style', 'dur', 'sample', 'account_key'],
    };
    // 编排器自己派生的子任务(剧本/小说/分镜/画布)不是用户手填的表单, 不给编辑重试
    const ED_INTERNAL_ROLES = ['script_role', 'novel_role', 'sb_role', 'cv_role'];
    // 文件型字段(值是 {path,name,url} 对象): 与普通标量字段分开处理。
    // 注意 video.sound 是"人声开关"('0'/'1'), ai_dh.sound 是音频文件 —— 同名不同义, 必须按类型区分。
    const ED_FILE_FIELDS = { ai_dh: ['image', 'sound'] };
    function edIsFileField(t, k) {
      return (ED_FILE_FIELDS[t] || []).indexOf(k) >= 0;
    }
    function edRetryType(row) {
      if (!row) return false;
      const t = String(row.type || '');
      if (!ED_FORM_FIELDS[t]) return false;
      if (row.status === 'pending' || row.status === 'running') return false;
      let p = {};
      try { p = JSON.parse(row.params || '{}') || {}; } catch (e) { p = {}; }
      for (const k of ED_INTERNAL_ROLES) if (p[k]) return false;
      return true;
    }
    // 表单快照: 只存可序列化的表单字段(素材只存路径, 不存缩略图 dataURL)
    function edFormSnapshot(t) {
      const f = state.typeForms[t] || {};
      const list = ED_FORM_FIELDS[t] || [];
      const s = {};
      list.forEach(k => {
        const v = f[k];
        if (k === 'refImages' || k === 'refVideos' || k === 'refAudios') {
          s[k] = (v || []).map(x => ({ path: x.path || '', name: x.name || '', size: x.size || 0 }));
        } else if (edIsFileField(t, k)) {
          s[k] = (v && v.path) ? { path: v.path, name: v.name || '' } : null;
        } else {
          s[k] = Array.isArray(v) ? v.slice() : (v === undefined || v === null ? '' : v);
        }
      });
      return s;
    }
    // 快照回填: 字段名与表单同名, 直接写回 typeForms[t]
    // aliveKeys: 当前本机真实存在的豆包号 key 集合(外部传入, 由调用方查桥层拿);
    //             为 null 表示还没查到, 这时不擅自清用户的选号。
    function edApplySnapshot(t, s, aliveKeys) {
      const f = state.typeForms[t];
      if (!f || !s) return;
      (ED_FORM_FIELDS[t] || []).forEach(k => {
        if (!(k in s)) return;
        const v = s[k];
        if (k === 'refImages' || k === 'refVideos' || k === 'refAudios') {
          f[k] = (v || []).map(x => ({ path: x.path || '', name: x.name || '', size: x.size || 0, url: '' }));
        } else if (edIsFileField(t, k)) {
          f[k] = (v && v.path) ? { path: v.path, name: v.name || '', url: '' } : null;
        } else if (Array.isArray(v)) {
          f[k] = v.slice();
        } else {
          f[k] = v;
        }
      });
      // 豆包号: 快照里记的是用户提交时选的那个; 号已被删则清空(让引擎自动分配),
      // 否则提交必失败(账号文件不存在 → load_account 抛错 → 任务白跑)。
      if ('account_key' in f && f.account_key && aliveKeys && !aliveKeys.has(f.account_key)) {
        f.account_key = '';
      }
    }
    // 老记录(快照功能上线前建的)没有 _form: 按各类型从 params/已拼装提示词尽力还原。
    // 视频/文案类提示词是拼装过的, 反推得出原始输入; 还原不全的标 partial, 提示用户核对。
    function edLegacySnapshot(t, p, row) {
      const s = {};
      const raw = String(row.prompt || '');
      if (t === 'chat') { s.prompt = raw; return s; }
      if (t === 'image') {
        s.prompt = raw; s.ratio = p.ratio || '1:1';
        s.mode = (p.ref_images || []).length ? 'i2i' : 't2i';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'video') {
        s.prompt = String(p._raw_prompt || '').trim() || edStripVideoMachine(raw);
        s.ratio = p.ratio || '16:9'; s.resolution = p.resolution || '720p';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        Object.assign(s, edParseVideoSettings(raw));
        return s;
      }
      if (t === 'ai_image') {
        s.prompt = raw; s.ratio = p.ratio || 'auto'; s.mode = p.mode || 't2i';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_dh') {
        s.prompt = raw;
        s.image = p.image ? { path: p.image, name: '' } : null;
        s.sound = p.sound ? { path: p.sound, name: '' } : null;
        return s;
      }
      if (t === 'ai_music') {
        s.prompt = raw; s.lyrics = p.lyrics || '';
        s.mv = p.mv || 'v6'; s.instr = p.make_instrumental || 'song'; s.gender = p.vocal_gender || 'auto';
        return s;
      }
      if (t === 'ai_h3') {
        s.prompt = raw; s.ratio = p.ratio || '16:9';
        // 2026-12-25(第五十四批): 云端Minimax-H3 接上本机清晰度档位(老记录回填, 脏值回落 1080p)
        s.resolution = ['1080p', '2k', '4k'].includes(p.resolution) ? p.resolution : '1080p';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        s.refVideos = (p.ref_videos || []).map(x => ({ path: x, name: '' }));
        s.refAudios = (p.ref_audios || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_h3s') {
        s.prompt = raw; s.ratio = p.ratio || '16:9';
        s.duration = [5, 10, 15].indexOf(Number(p.duration)) >= 0 ? Number(p.duration) : 5;
        // 2026-12-25(第五十一批): 云端专区清晰度档位(1080p 原生 / 2k / 4k 增强)
        s.resolution = ['1080p', '2k', '4k'].includes(p.resolution) ? p.resolution : '1080p';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_h3s25' || t === 'ai_h3s26' || t === 'ai_happywan' || t === 'ai_pixverse') {
        // 2026-12-20: 云端模型族统一回填(时长按各模型档位收敛)
        const c = LJ_ENG[t.replace('ai_', '')] || null;
        const dd = Number(p.duration);
        s.prompt = raw; s.ratio = p.ratio || '16:9';
        s.duration = (c && dd >= c.minDur && dd <= c.maxDur) ? dd : (c ? c.defDur : 15);
        // 2026-12-25(第五十一批): 云端专区清晰度档位(1080p 原生 / 2k / 4k 增强)
        s.resolution = ['1080p', '2k', '4k'].includes(p.resolution) ? p.resolution : '1080p';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        s.refVideos = (p.ref_videos || []).map(x => ({ path: x, name: '' }));
        s.refAudios = (p.ref_audios || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_xcdh') {
        s.prompt = raw; s.preset = p.preset || '';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        s.refVideos = (p.ref_videos || []).map(x => ({ path: x, name: '' }));
        s.refAudios = (p.ref_audios || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_xcdh_img') {
        s.prompt = raw; s.ratio = p.ratio || '1:1';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      if (t === 'ai_agnes') {
        s.prompt = raw;
        s.seconds = (Number(p.seconds) >= 4 && Number(p.seconds) <= 12) ? String(Number(p.seconds)) : '12';
        s.ratio = p.ratio || '16:9';
        s.resolution = ['720p', '1080p', '2k', '4k'].includes(p.resolution) ? p.resolution : '1080p';
        s.refImages = (p.ref_images || []).map(x => ({ path: x, name: '' }));
        s.refVideos = (p.ref_videos || []).map(x => ({ path: x, name: '' }));
        s.refAudios = (p.ref_audios || []).map(x => ({ path: x, name: '' }));
        return s;
      }
      // novel / legal / copywriter: 提示词是拼装过的, 按模板标签把原始输入抠出来
      const labels = ED_AGENT_LABELS[t] && ED_AGENT_LABELS[t][p.tpl];
      if (!labels) return null;
      Object.keys(labels).forEach(k => { s[k] = edAfterLabel(raw, labels[k]); });
      if (t === 'novel') {
        s.tpl = p.tpl || 'outline';
        const w = raw.match(/约\s*(\d+)\s*字/); if (w) s.words = Number(w[1]);
        const c = raw.match(/【总章数】\s*(\d+)\s*章/); if (c) s.chapters = Number(c[1]);
        // agent_continue: book 模板存的是章数, 其它模板存的是续写轮数
        if (s.tpl === 'book') { s.chapters = s.chapters || 10; s.cont = 0; }
        else s.cont = Number(p.agent_continue || 0);
      } else if (t === 'legal') {
        s.tpl = p.tpl || 'consult';
      } else {
        s.tpl = p.tpl || 'koubo';
        const sec = raw.match(/约\s*(\d+)\s*秒/);
        if (sec) s.dur = Number(sec[1]);
        else {
          // koubo 模板只写了字数(4.5 字/秒), 反推时长
          const cw = raw.match(/约\s*(\d+)\s*字/);
          if (cw) s.dur = Math.max(15, Math.min(300, Math.round(Number(cw[1]) / 4.5)));
        }
      }
      return s;
    }
    // 智能体三类模板: 原始输入在拼装提示词里的标签位置(取标签后、下一个【标签】前)
    const ED_AGENT_LABELS = {
      novel: {
        outline: { prompt: '【书名 / 主题 / 核心创意】', genre: '【题材类型】', style: '【风格基调】' },
        chapter: { prompt: '【本章剧情要点】', prev: '【前文内容 / 大纲】', genre: '【题材类型】', style: '【风格基调】' },
        persona: { prompt: '【人物姓名 / 身份】', genre: '【题材类型】', style: '【补充要点】' },
        style: { prompt: '【创作主题 / 情节】', sample: '【示例文本】', genre: '【题材类型】' },
        book: { prompt: '【书名 / 主题 / 核心创意】', genre: '【题材类型】', style: '【风格基调】' },
      },
      legal: {
        consult: { prompt: '【事情经过】' },
        contract: { prompt: '【合同全文】', focus: '【特别关注点】' },
        doc: { prompt: '【基本事实与要素】', docType: '【文书类型】' },
        law: { prompt: '【场景描述】' },
      },
      copywriter: {
        koubo: { prompt: '【商品名称与卖点】', style: '【文案风格】' },
        title: { prompt: '【视频主题 / 内容】' },
        script: { prompt: '【商品 / 主题】', style: '【文案风格】' },
        topic: { prompt: '【知识主题】' },
        style: { prompt: '【我的商品 / 主题】', sample: '【爆款原文案】', style: '【文案风格】' },
      },
    };
    function edAfterLabel(text, label) {
      const s = String(text || '');
      const i = s.indexOf(label);
      if (i < 0) return '';
      let rest = s.slice(i + label.length).replace(/^\n/, '');
      let cut = -1;
      ['\n【', '\n输出'].forEach(stop => {
        const j = rest.indexOf(stop);
        if (j >= 0 && (cut < 0 || j < cut)) cut = j;
      });
      if (cut >= 0) rest = rest.slice(0, cut);
      return rest.trim();
    }
    // 老视频记录: 拼装提示词里剥掉机器指令块, 取回用户自己写的那句画面描述
    function edStripVideoMachine(comp) {
      let s = String(comp || '');
      s = s.replace(/^随本条消息上传的图片是视频画面参考图[^\n]*\n+/, '');
      const i = s.indexOf('画面比例 ');
      if (i > 0) s = s.slice(0, i);
      return s.replace(/[。.]\s*$/, '').trim();
    }
    // 老视频记录: 从拼装提示词反推配音/字幕/音效等档位(还原不全就留默认值)
    function edParseVideoSettings(comp) {
      const s = String(comp || '');
      const out = {};
      if (s.includes('整条视频不要任何人声')) out.sound = '0';
      else if (s.includes('需要人声。')) out.sound = '1';
      const ml = s.match(/配音语言:([^。]*)。/);
      if (ml) {
        const k = Object.keys(VID_LANG_TXT).find(x => VID_LANG_TXT[x] === ml[1]);
        if (k) out.lang = k;
      }
      const mt = s.match(/语气:([^。]*)。/);
      if (mt) out.tone = mt[1];
      Object.keys(VID_SPEED_TXT).forEach(k => { if (!out.speed && s.includes(VID_SPEED_TXT[k])) out.speed = k; });
      Object.keys(VID_BGM_TXT).forEach(k => { if (!out.bgm && s.includes(VID_BGM_TXT[k])) out.bgm = k; });
      const ms = s.match(/环境音效:([^。]*)音量要轻/);
      if (ms) out.sfx = ms[1].split('、').map(x => x.replace(/[,，、]$/, '')).filter(Boolean);
      if (s.includes('不要任何字幕')) out.subtitle = 'none';
      else if (s.includes('字幕必须严格逐字使用下面这段台词')) {
        out.subtitle = 'script';
        const m = s.match(/「([^」]*)」/);
        if (m) out.script = m[1];
      } else if (s.includes('需要字幕')) out.subtitle = 'auto';
      if (s.includes('除字幕以外,画面里不要出现任何其它文字')) out.noText = '1';
      else if (s.includes('画面里可以保留自然的招牌、路牌等实景文字')) out.noText = '0';
      Object.keys(VID_SUB_STYLE_TXT).forEach(k => {
        if (!out.subStyle && s.includes('字幕' + VID_SUB_STYLE_TXT[k])) out.subStyle = k;
      });
      return out;
    }
    // 取完整记录 + 快照 → 回填上方表单(「编辑重试」与「一键重试」共用同一套)
    async function edRestore(row) {
      // 2026-11-29 性能: 列表接口的 params 裁掉了 _form.prompt(与任务 prompt 列重复,
      // 列表一次 50 行就是几百 KB, 而 UI 每 3 秒轮询一次)。重试要完整快照,
      // 这里按 id 取一次完整任务补齐 —— 只在用户点「重试」时才发生。
      let fullRow = null;
      try {
        const gr = await callApi('task_get', row.id);
        if (gr && gr.ok && gr.data) fullRow = gr.data;
      } catch (e) { fullRow = null; }
      const src = fullRow || row;
      const t = String(src.type || row.type || '');
      let p = {};
      try { p = JSON.parse(src.params || '{}') || {}; } catch (e) { p = {}; }
      const f = state.typeForms[t];
      if (!f) return { t: t, err: 'no_type' };
      const snap = (p._form && typeof p._form === 'object') ? p._form : null;
      const legacy = !snap;
      const s = snap || edLegacySnapshot(t, p, src);
      if (!s) return { t: t, err: 'no_snapshot' };
      // 素材路径可能已被删除/移动: 先在本机核一遍, 别渲染出"看着在、提交就报错"的假象
      const paths = [];
      ['refImages', 'refVideos', 'refAudios'].forEach(k => {
        (s[k] || []).forEach(x => { if (x && x.path) paths.push(x.path); });
      });
      (ED_FILE_FIELDS[t] || []).forEach(k => {
        if (s[k] && s[k].path) paths.push(s[k].path);
      });
      let missing = [];
      if (paths.length) {
        const r = await callApi('check_local_files', paths);
        if (r.ok && r.data) missing = r.data.missing || [];
      }
      // 本机现存的豆包号(快照里的号可能已被删 → 提交必失败, 查实后清空让引擎自动分配)
      let aliveKeys = null;
      if (s.account_key) {
        const ar = await callApi('doubao_accounts');
        if (ar.ok && ar.data) {
          aliveKeys = new Set(((ar.data && ar.data.accounts) || []).map(a => a.key));
        }
      }
      edApplySnapshot(t, s, aliveKeys);
      // 素材条: 剔除本机已不存在的, 避免提交时才报"文件不存在"
      ['refImages', 'refVideos', 'refAudios'].forEach(k => {
        if (!Array.isArray(f[k]) || !missing.length) return;
        f[k] = f[k].filter(x => !missing.includes(x.path));
      });
      if (f.image && missing.includes(f.image.path)) f.image = null;
      if (f.sound && missing.includes(f.sound.path)) f.sound = null;
      // 缩略图重新加载(快照里只存了路径)
      if (Array.isArray(f.refImages)) {
        for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      }
      if (f.image && f.image.path) {
        const tr = await callApi('read_image_dataurl', f.image.path);
        if (tr.ok && tr.data && tr.data.url && f.image) f.image.url = tr.data.url;
      }
      return { t: t, f: f, missing: missing, legacy: legacy, src: src };
    }
    // 视频页有 视频/自动剧本/剧本 三模式, 非视频模式时表单是隐藏的 → 切回视频模式
    // AI绘图有 单个/批量 两个 tab, 批量 tab 下提示词框是隐藏的 → 切回单个
    function edShowForm(t) {
      if (t === 'video' && state.scr.mode !== 'video') scrSwitchMode('video');
      if (t === 'ai_image' && state.typeForms.ai_image.batchTab !== 'single') state.typeForms.ai_image.batchTab = 'single';
    }
    async function edRetryOpen(row) {
      if (!row) return;
      const r = await edRestore(row);
      if (!r || r.err === 'no_type') return toast('这条记录的类型当前不支持回填', 'warn');
      if (r.err === 'no_snapshot') return toast('这条记录没有保存表单快照, 无法回填到上方表单(仅支持本功能上线后新建的记录)', 'warn');
      edShowForm(r.t);
      // 记住"这次提交是这条记录的编辑重试" → 提交时记 _retry_of + 层数(重试×N)
      state.edRetry = { src: row, type: r.t, partial: r.legacy };
      const nRef = ['refImages', 'refVideos', 'refAudios'].reduce((n, k) =>
        n + (Array.isArray(r.f[k]) ? r.f[k].length : 0), 0);
      let msg = '已把这条记录渲染到上方表单(提示词 + ' + nRef + ' 个素材), 请查看上方信息, 调整后点「提交」发起新的生成记录';
      if (r.missing.length) msg += '(本机已不存在的 ' + r.missing.length + ' 个素材已跳过)';
      if (r.legacy) msg += '(旧记录, 仅还原了可还原的参数, 请核对后再提交)';
      toast(msg, 'success');
      // 表格在表单下方, 渲染完把表单滚进视野, 用户直接看到回填结果
      const el = document.getElementById('edFormPanel');
      if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    // 一键重试(2026-12-10): 跟「编辑重试」同一套回填, 回填完**直接提交** —— 原来的
    // 提示词 + 参考素材原样再发一条, 不用用户改。提交走正常的提交闸(缺账号/超上限照样拦)。
    async function edRetrySubmit(row) {
      if (!row) return;
      const r = await edRestore(row);
      if (!r || r.err === 'no_type') return toast('这条记录的类型当前不支持一键重试', 'warn');
      if (r.err === 'no_snapshot') return toast('这条记录没有保存表单快照, 无法一键重试', 'warn');
      edShowForm(r.t);
      state.edRetry = { src: row, type: r.t, partial: r.legacy, oneClick: true };
      await addTypeTask(r.t);
    }
    function edRetryCancel() {
      state.edRetry = { src: null, type: '', partial: false };
      toast('已取消编辑重试, 表单内容保留, 直接点「提交」按新任务发起', 'info');
    }
    // ── 引擎选择弹窗(2026-11-23): 所有「带内容发起视频」入口统一先选引擎 ──
    // doubao=豆包视频(占豆包账号额度) / h3=云端Minimax-H3(算力计费, 不占账号)。
    // 各入口把「目标页填充动作」闭包进 ctx.go(豆包)/走 engSelFillH3(H3),
    // 弹窗自己不感知来源 —— 新入口只需 engSelOpen({prompt, go, close})。
    function engSelOpen(ctx) {
      state.engSelCtx = ctx || {};
      // 档位智能继承: 每次打开默认带视频页当前档位, 用户不改就无缝沿用
      state.engSelRes = (state.typeForms.video && state.typeForms.video.resolution) || '720p';
      // 豆包账号模式(2026-11-26): 每次打开重置为轮换(推荐默认), 单号需显式再选
      state.engSelAccMode = 'rotate';
      state.engSelAccKey = '';
      // sb/cv/dsd 页跳转不走 loadAccounts, 批量入口打开时顺手刷新账号健康态,
      // 避免"多号轮换 N 个健康号/单号下拉"拿到上次停留页的旧数据
      if (ctx && ctx.accountModes) { loadAccounts(); loadPaused(); }
      state.engSel = true;
    }
    function engSelClose() {
      state.engSel = false;
      state.engSelCtx = null;
    }
    // 参考图上限被裁时, 提示词里的 @图片N 引用会错位(编号 > 上限 → 提交前校验直接拦下)。
    // 复刻/分镜这类提示词带【参考素材】@图片1(...);@图片2(...)…, 裁尾保留的是前 N 张,
    // 所以只需把编号 > N 的引用块删掉, 剩下的编号天然连续。
    function promptTrimRefs(prompt, keepCount, tag) {
      let s = String(prompt || '');
      if (!s) return s;
      const re = new RegExp('@' + tag + '(\\d+)(?![0-9])(\\([^()]*\\))?', 'g');
      s = s.replace(re, (m, n) => (parseInt(n, 10) <= keepCount ? m : ''));
      return s.replace(/;{2,}/g, ';').replace(/;\s*。/g, '。').replace(/【参考素材】\s*。/g, '');
    }
    // H3 填充: 提示词 + 参考图(≤8) + 可带比例(分镜/项目传入), 跳 云端Minimax-H3页
    function engSelFillH3(ctx) {
      const f = state.typeForms.ai_h3;
      const imgs = (ctx.images || []).filter(x => x.path || x.local).slice(0, 8);
      f.prompt = promptTrimRefs(ctx.prompt || '', imgs.length, '图片');
      f.refImages = imgs
        .map(im => ({ path: im.path || im.local,
                      name: im.name || (im.path || im.local || '').split(/[\\/]/).pop(), url: '' }));
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      if (['16:9', '9:16'].includes(String(ctx.ratio || ''))) f.ratio = ctx.ratio;
      goPage('ai_h3');
    }
    // 云端Seedance 2.0 fast 填充: 提示词 + 参考图(≤9) + 比例(多 1:1) + 时长(固定 15 秒)
    function engSelFillH3s(ctx) {
      const f = state.typeForms.ai_h3s;
      const imgs = (ctx.images || []).filter(x => x.path || x.local).slice(0, 9);
      f.prompt = promptTrimRefs(ctx.prompt || '', imgs.length, '图片');
      f.refImages = imgs
        .map(im => ({ path: im.path || im.local,
                      name: im.name || (im.path || im.local || '').split(/[\\/]/).pop(), url: '' }));
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      if (['16:9', '9:16', '1:1'].includes(String(ctx.ratio || ''))) f.ratio = ctx.ratio;
      if (![5, 10, 15].includes(Number(f.duration) || 5)) f.duration = 5;
      goPage('ai_h3s');
    }
    // 云端Seedance 2.5 填充: 提示词 + 参考图 + 比例(多 1:1) + 时长(4~30 秒)
    function engSelFillH3s25(ctx) {
      engSelFillLj(ctx, 'h3s25');
    }
    // 2026-12-20: 云端视频模型族通用填充(2.5 / 2.6 / HappyWan / PixVerse V7)
    function engSelFillLj(ctx, engine) {
      const c = LJ_ENG[engine];
      if (!c) return;
      const f = state.typeForms[c.type];
      if (!f) return;
      const imgs = (ctx.images || []).filter(x => x.path || x.local).slice(0, c.maxImg);
      f.prompt = promptTrimRefs(ctx.prompt || '', imgs.length, '图片');
      f.refImages = imgs
        .map(im => ({ path: im.path || im.local,
                      name: im.name || (im.path || im.local || '').split(/[\\/]/).pop(), url: '' }));
      for (let i = 0; i < f.refImages.length; i++) loadThumbAt(f.refImages, i);
      if (['16:9', '9:16', '1:1'].includes(String(ctx.ratio || ''))) f.ratio = ctx.ratio;
      const d = Number(f.duration);
      if (!(d >= c.minDur && d <= c.maxDur)) f.duration = c.defDur;
      goPage(c.type);
    }
    function engSelPick(engine) {
      const ctx = state.engSelCtx || {};
      const res = state.engSelRes || '720p';
      // 豆包账号模式(2026-11-26): accountModes 入口把轮换/单号选择随 go 回调下传;
      // 非批量入口 acc=null, 原有单发行为不变
      const acc = ctx.accountModes
        ? { mode: state.engSelAccMode === 'single' ? 'single' : 'rotate',
            key: String(state.engSelAccKey || '') }
        : null;
      // 防呆: 单号排队必须真的选了号, 否则任务会静默变成轮换派发
      if (engine !== 'h3' && engine !== 'h3s' && engine !== 'h3s25' && acc && acc.mode === 'single' && !acc.key) {
        return toast('单号排队请先在「豆包账号模式」里选择一个豆包号', 'warn');
      }
      engSelClose();
      if (ctx.close) ctx.close();                    // 来源弹窗(模板/复刻使用窗等)收口
      if (engine === 'h3') {
        if (ctx.goH3) { ctx.goH3(); return; }        // 分镜等强关联入口: 直接入队
        engSelFillH3(ctx);
        toast('已填入 云端Minimax-H3页, 确认后提交', 'success');
        return;
      }
      if (engine === 'h3s') {
        if (ctx.goH3s) { ctx.goH3s(); return; }      // 分镜等强关联入口: 直接入队
        engSelFillH3s(ctx);
        toast('已填入 云端Seedance 2.0 fast 页, 确认后提交', 'success');
        return;
      }
      if (engine === 'h3s25') {
        if (ctx.goH3s25) { ctx.goH3s25(); return; }  // 分镜等强关联入口: 直接入队
        engSelFillH3s25(ctx);
        toast('已填入 云端Seedance 2.5 页, 确认后提交', 'success');
        return;
      }
      // 2026-12-20: 新增 3 个云端模型(2.6 / HappyWan / PixVerse V7)同款分流
      if (engine === 'h3s26' || engine === 'happywan' || engine === 'pixverse') {
        const cbName = engine === 'h3s26' ? 'goH3s26' : (engine === 'happywan' ? 'goHappywan' : 'goPixverse');
        const cb = ctx[cbName];
        if (cb) { cb(); return; }                    // 分镜等强关联入口: 直接入队
        engSelFillLj(ctx, engine);
        toast('已填入 ' + LJ_ENG[engine].label + ' 页, 确认后提交', 'success');
        return;
      }
      // 豆包链路: 弹窗选的档位回写视频页表单(画布/模板等"填表单"类入口自动继承),
      // 直接入队类入口(分镜)经 go(res, acc) 穿透到 bridge
      const vf = state.typeForms.video;
      if (vf) vf.resolution = res;
      if (ctx.go) ctx.go(res, acc);                  // 豆包链路: 各入口自带原填充
    }

    // ── 豆包账号模式(2026-11-26): 批量发起/逐镜发布的轮换与单号选择 ──
    // 轮换=账号传空调度器 LRU 自动摊匀健康号(每个号内部依然串行);
    // 单号=显式指定一个号串行排队(该号生成节奏与额度占用不变)。
    function accNameOf(key) {
      const a = (state.accounts || []).find(x => x.key === key);
      return (a && (a.name || a.key)) || key || '未选号';
    }
    function engAccWarnText(key) {                   // 单号模式的健康预警(确认弹窗/下拉下方共用)
      if (!key) return '还没有选择豆包号';
      if (state.pausedAccounts.includes(key)) return '该号已暂停(登录态失效), 排队任务不会派发';
      const h = (state.accounts || []).find(x => x.key === key);
      const hl = h && h.health;
      if (hl && hl.quota_exhausted) return '该号今日视频额度已用完, 排队任务今天不会生成(明天自动恢复)';
      if (hl && hl.cooling) {
        const m = hl.cooldown_until ? Math.max(1, Math.ceil((hl.cooldown_until * 1000 - Date.now()) / 60000)) : 0;
        return '该号冷却中' + (m ? '(约 ' + m + ' 分钟后恢复)' : '') + ', 排队任务会等它恢复后自动继续';
      }
      return '';
    }
    // 批量入口的账号模式说明文案(确认弹窗用): 如实预告派发行为, 不玩文字游戏
    function engAccModeText(acc, n) {
      if (!acc) return '';
      if (acc.mode === 'single') {
        let t = '\n账号模式: 单号排队 — ' + n + ' 镜全部固定在「' + accNameOf(acc.key)
                + '」上串行生成, 该号生成节奏与额度占用不变。';
        const w = engAccWarnText(acc.key);
        if (w) t += '\n⚠ ' + w;
        return t;
      }
      const m = (state.accounts || []).filter(a => accUsable(a.key)).length;
      return '\n账号模式: 多号轮换 — 任务自动摊到 ' + m + ' 个健康号(LRU 轮换防风控), 每个号内部依然串行'
             + (m <= 1 ? '(当前仅 1 个健康号, 实际等于单号排队)' : '') + '。';

    }
    function engAccKeyOf(acc, fallback) {            // 批量发起最终下发账号: 单号=key, 轮换=空(LRU)
      if (acc && acc.mode === 'single') return acc.key;
      if (acc) return '';                            // 显式轮换优先于工作台手选号
      return fallback || '';
    }

    // ── 视频拼接(2026-11-14): 本地 ffmpeg 直拼交互 ──
    // 分工: 选片/排序/参数在 UI; 探测/起 ffmpeg/进度解析/落库全在 bridge 本地线程;
    // 服务端仅提交前会员校验, 视频文件与成片全程不出用户电脑。与引擎限额对齐:
    // MG_MAX=单次最多 50 段, MG_MAX_GB=单文件 4GB(超出直接不进队列, 不等到提交才报错)。
    const MG_MAX = 50, MG_MAX_GB = 4;
    async function mgEnter() {
      // ffmpeg 可用性每次进入都校验(开发机/旧版包可能没有; 探测是本地命令, 秒级)
      callApi('merge_tools').then(r => { state.mg.tools = (r && r.ok && r.data) ? r.data : { ok: false, msg: r.msg || '本地组件检测失败' }; });
      await mgJobs();
    }
    async function mgPick() {                        // 系统对话框多选视频 → 追加进队列
      const r = await callApi('merge_pick');
      if (!r.ok) return toast(r.msg || '选择视频失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;                     // 用户取消/未选, 不提示
      const mg = state.mg;
      const exist = new Set(mg.picks.map(p => p.path));
      const skippedDup = [], skippedBig = [], skippedMax = [];
      for (const it of items) {
        if (exist.has(it.path)) { skippedDup.push(it.name); continue; }
        if ((it.size || 0) > MG_MAX_GB * 1024 * 1024 * 1024) { skippedBig.push(it.name); continue; }
        if (mg.picks.length >= MG_MAX) { skippedMax.push(it.name); continue; }
        exist.add(it.path);
        mg.picks.push({ path: it.path, name: it.name, size: it.size || 0 });
      }
      mgThumbQueue(mg.picks.map(p => p.path));       // 新选的片补抽帧(缓存的秒回)
      if (skippedMax.length) toast('单次最多拼接 ' + MG_MAX + ' 段, 已忽略: ' + skippedMax.slice(0, 3).join('、') + (skippedMax.length > 3 ? ' 等' + skippedMax.length + '个' : ''), 'warn');
      if (skippedBig.length) toast('单文件最大 ' + MG_MAX_GB + 'GB, 已忽略: ' + skippedBig.slice(0, 3).join('、') + (skippedBig.length > 3 ? ' 等' + skippedBig.length + '个' : ''), 'warn');
      else if (skippedDup.length) toast(skippedDup.length + ' 个重复视频已跳过', 'info');
    }
    // 抽帧缩略队列: 并发 3 顺序跑(几十段一起起 ffmpeg 会把用户 CPU 打满)
    async function mgThumbQueue(paths_) {
      const mg = state.mg;
      const list = paths_.filter(p => !(p in mg.thumbs) && !mg.thumbBusy[p]);
      let i = 0;
      const worker = async () => {
        while (i < list.length) {
          const p = list[i++];
          mg.thumbBusy[p] = true;
          try {
            const r = await callApi('merge_thumb', p);
            // 失败也落 '' 占位, 不再反复重试(损坏文件重试也是白抽)
            mg.thumbs[p] = (r && r.ok && r.data && r.data.url) || '';
          } finally { delete mg.thumbBusy[p]; }
        }
      };
      await Promise.all(Array.from({ length: Math.min(3, list.length) }, worker));
    }
    function mgThumbOf(p) { return state.mg.thumbs[p] || ''; }
    function mgRemove(i) { state.mg.picks.splice(i, 1); }
    function mgClear() {
      state.mg.picks = [];
      state.mg.name = '';
      state.mg.dragIdx = -1; state.mg.overIdx = -1;
    }
    function mgDragStart(i, ev) {                    // 拖拽排序: HTML5 DnD(WebView2 原生支持)
      state.mg.dragIdx = i;
      try { ev.dataTransfer.effectAllowed = 'move'; ev.dataTransfer.setData('text/plain', String(i)); } catch (e) {}
    }
    function mgDrop(i) {
      const mg = state.mg;
      const from = mg.dragIdx;
      if (from >= 0 && from !== i) {
        const [m] = mg.picks.splice(from, 1);
        mg.picks.splice(i, 0, m);
      }
      mg.dragIdx = -1; mg.overIdx = -1;
    }
    function mgDragEnd() { state.mg.dragIdx = -1; state.mg.overIdx = -1; }
    async function mgStart() {                       // 提交: bridge 同步探测+计划, 后台线程拼接
      const mg = state.mg;
      if (!mg.picks.length) return toast('请先选择要拼接的视频', 'warn');
      if (mg.runningId > 0 || mg.jobs.some(j => j.status === 'running'))
        return toast('已有拼接任务进行中, 完成后再发起下一个', 'warn');
      // 一键成片参数(参数名与 video_merge.pick_recipe 口径一致): 随机档忽略手动选择
      const enh = mg.enh.on ? {
        enabled: true,
        random: !!mg.enh.random,
        transition: mg.enh.random ? 'random' : mg.enh.transition,
        filters: mg.enh.random ? 'random' : mg.enh.filters,
        spec: mg.enh.spec,
        td: Number(mg.enh.td) || 0.5,
        title: !!mg.enh.title,
        subtitle: mg.enh.subtitle || '',
        bgm: mg.enh.bgm || '',
      } : null;
      mg.starting = true;
      try {
        const r = await callApi('merge_start', mg.picks.map(p => p.path), mg.name.trim(),
                                mg.enh.on ? 'enhance' : mg.mode, enh);
        if (!r.ok) return toast(r.msg || '拼接发起失败', 'error');
        toast(mg.enh.on ? '一键成片已开始, 转场/滤镜/BGM 自动合成中' : '拼接已开始, 完成后自动保存到下载目录', 'success');
        mgClear();
        state.mg.enhOpen = false;
        state.mg.page = 1;
        await mgJobs();
      } finally { mg.starting = false; }
    }
    async function mgPickAsset(kind) {               // 一键成片: 选字幕/BGM(系统对话框, 路径本地直用)
      const r = await callApi('merge_pick_asset', kind);
      if (!r.ok) return toast(r.msg || '选择文件失败', 'error');
      const it = r.data && r.data.item;
      if (!it) return;                               // 用户取消, 不提示
      if (kind === 'subtitle') { state.mg.enh.subtitle = it.path; state.mg.enh.subtitleName = it.name; }
      else { state.mg.enh.bgm = it.path; state.mg.enh.bgmName = it.name; }
    }
    function mgClearAsset(kind) {
      if (kind === 'subtitle') { state.mg.enh.subtitle = ''; state.mg.enh.subtitleName = ''; }
      else { state.mg.enh.bgm = ''; state.mg.enh.bgmName = ''; }
    }
    // 配方摘要文本(任务列表展示: 本次用了什么转场/滤镜/字幕/BGM —— 落库可复现)
    function mgRecipeText(j) {
      let r = j && j.recipe;
      if (typeof r === 'string') { try { r = JSON.parse(r || '{}'); } catch (e) { r = null; } }
      if (!r || !Object.keys(r).length) return '';
      const parts = [];
      if (r.transition) parts.push(r.transition);
      if (r.filters && r.filters.length) parts.push(r.filters.join('+'));
      if (r.title) parts.push('片头');
      if (r.subtitle) parts.push('字幕');
      if (r.bgm) parts.push('BGM ' + r.bgm);
      if (r.spec && r.spec !== 'auto') parts.push(r.spec.toUpperCase());
      return parts.join(' · ');
    }
    async function mgJobs() {                        // 分页列表(新→旧)
      const mg = state.mg;
      mg.loading = !mg.jobs.length;
      const r = await callApi('merge_list', mg.page, 10);
      mg.loading = false;
      if (!r.ok || !r.data) { if (!mg.jobs.length) mg.jobs = []; return; }
      const d = r.data;
      mg.jobs = d.items || [];
      mg.page = d.page || 1; mg.pages = d.pages || 1; mg.total = d.total || 0;
      const run = mg.jobs.find(j => j.status === 'running');
      if (run) mg.runningId = run.id;
      else if (mg.runningId && !mg.jobs.some(j => j.id === mg.runningId && j.status === 'running')) mg.runningId = 0;
      // 成片缩略懒加载(仅当前页 done 行, 服务器同样无涉)
      mgThumbQueue(mg.jobs.filter(j => j.status === 'done' && j.out_file).map(j => j.out_file));
    }
    function mgPageGo(p) {
      const mg = state.mg;
      if (p < 1 || p > mg.pages || p === mg.page) return;
      mg.page = p;
      mgJobs();
    }
    async function mgCancel(j) {
      const yes = await askConfirm({
        title: '取消拼接任务',
        message: '「' + (j.name || ('拼接#' + j.id)) + '」正在拼接中, 取消后本次进度作废, 需要 重新拼接。继续?',
        okText: '取消任务', danger: true,
      });
      if (!yes) return;
      const r = await callApi('merge_cancel', j.id);
      if (!r.ok) return toast(r.msg || '取消失败', 'error');
      // 不在此处 toast: 引擎收尾会推 canceled 的 merge_event, 事件处理器统一提示
      mgJobs();
    }
    async function mgDelete(j) {
      const yes = await askConfirm({
        title: '删除拼接记录',
        message: '删除「' + (j.name || ('拼接#' + j.id)) + '」的任务记录(已生成的成片文件仍保留在下载目录), 继续?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('merge_delete', j.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('已删除拼接记录', 'success');
      const mg = state.mg;
      if (mg.page > 1 && mg.jobs.length === 1) mg.page--;   // 页尾删空回退一页, 不停在空页
      mgJobs();
    }
    // ── 拼接页格式化 ──
    function mgFmtSize(n) {
      n = Number(n) || 0;
      if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
      if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
      if (n >= 1024) return Math.round(n / 1024) + ' KB';
      return n + ' B';
    }
    function mgFmtDur(sec) {
      sec = Math.round(Number(sec) || 0);
      if (sec <= 0) return '0秒';
      const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
      return (h ? h + '时' : '') + (m ? m + '分' : '') + (!h || s ? s + '秒' : '');
    }
    function mgTotalText() {                         // 选片统计: N 段 · 合计大小
      const mg = state.mg;
      const sum = mg.picks.reduce((a, p) => a + (p.size || 0), 0);
      return mg.picks.length + ' 段 · 合计 ' + mgFmtSize(sum);
    }
    function mgModeText(j) {                         // 列表模式列: 实际执行档(有 plan 时)优先
      const kind = j && j.plan && j.plan.kind;
      if (kind === 'copy') return '无损';
      if (kind === 'transcode') return '转码';
      if (kind === 'enhance' || (j && j.mode) === 'enhance') return '一键成片';
      const m = (j && j.mode) || 'auto';
      return { auto: '智能', copy: '无损', transcode: '转码', enhance: '一键成片' }[m] || m;
    }
    function mgModeChip(j) {                         // 无损=绿 / 转码=紫 / 一键成片=金 / 未定=蓝
      const kind = j && j.plan && j.plan.kind;
      if (kind === 'copy' || (!kind && j && j.mode === 'copy')) return 'ok';
      if (kind === 'transcode' || (!kind && j && j.mode === 'transcode')) return 'violet';
      if (kind === 'enhance' || (j && j.mode === 'enhance')) return 'gold';
      return 'run';
    }
    function mgStatus(st) {
      return { running: { cls: 'run', txt: '拼接中' }, done: { cls: 'ok', txt: '完成' },
               failed: { cls: 'bad', txt: '失败' }, canceled: { cls: 'warn', txt: '已取消' } }[st]
             || { cls: '', txt: st || '未知' };
    }
    function mgHasRunning() { return state.mg.runningId > 0 || state.mg.jobs.some(j => j.status === 'running'); }

    // ── 智能字幕/视频切片/视频工具箱(2026-11-17): 三页共用 tool_* API ──
    // 分工与拼接一致: 选文件/参数在 UI, 探测/起 ffmpeg/whisper/进度/落库全在 bridge 本地线程;
    // tool_event 推精简作业视图; 单并发闸(模型下载也占闸)由 LocalJobs 保证。
    // 各页的作业 kind 过滤(tool_list 支持逗号分隔多 kind):
    //   智能字幕页 = 字幕 + 文案提取(P0-4 并入本页, 同走 whisper) + 识别模型下载;
    //   切片页 = slice; 工具箱页 = 5 个功能 kind。
    const TS_PAGE_KINDS = {
      subtitle: 'subtitle,copy,model',
      slice: 'slice',
      tools: 'audio,mute,compress,speed,gif',
    };
    const TS_AUDIO_EXTS = ['.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg'];
    const TS_PAGES = ['subtitle', 'slice', 'tools'];
    // 第四十八批(2026-12-24): 工具箱任务列表的功能过滤 chip
    const TS_FILTERS = [
      { value: '', label: '全部' },
      { value: 'audio', label: '音频提取' },
      { value: 'mute', label: '视频消音' },
      { value: 'compress', label: '压缩转格式' },
      { value: 'speed', label: '倍速' },
      { value: 'gif', label: '转GIF' },
    ];
    const TS_PRESET_KEY = 't15_tool_presets_v1';
    function tsKindCn(k) { return TOOL_KIND_CN[k] || k || '本地任务'; }
    function tsHasRunning() {
      const s = state.ts.status;
      return !!(s && s.running);
    }
    function tsRunningCn() {
      const s = state.ts.status;
      return (s && s.running_kind) ? tsKindCn(s.running_kind) : '本地任务';
    }
    function tsIsAudio() {                        // 纯音频文件(视频专属功能的前置拦截)
      const f = state.ts.file;
      if (!f) return false;
      const m = String(f.name || '').toLowerCase().match(/\.[^.]+$/);
      return !!m && TS_AUDIO_EXTS.includes(m[0]);
    }
    async function toolEnter() {                  // 每次进入: 校验本地组件 + 拉任务列表
      const ts = state.ts;
      callApi('tool_status').then(r => {
        ts.status = (r && r.ok && r.data) ? r.data
          : { ok: false, ffmpeg_ok: false, asr_ok: false, model_ready: false,
              ffmpeg_msg: (r && r.msg) || '本地组件检测失败' };
      });
      tsLoadPresets();
      tsPollStart();
      await tsJobs();
    }
    // 第四十八批(2026-12-24): tool_event 推送在部分环境下会静默丢失 → 列表不刷新、
    //   进度条卡在某个百分比不动。补一个轻量轮询兜底(只有这三页在跑时才有开销)。
    function tsPollStart() {
      const ts = state.ts;
      if (ts.pollTimer) return;
      ts.pollTimer = setInterval(() => {
        tsQueuePoll();
        if (TS_PAGES.indexOf(state.page) < 0) return;
        tsJobs();
      }, 3000);
    }
    function tsPollStop() {
      const ts = state.ts;
      if (ts.pollTimer) { clearInterval(ts.pollTimer); ts.pollTimer = null; }
    }
    async function tsRefreshStatus() {            // 模型就绪等状态变化后手动刷新
      const r = await callApi('tool_status');
      if (r && r.ok && r.data) state.ts.status = r.data;
    }
    function tsListKind() {                       // 当前列表的 kind 过滤(工具箱页可按功能筛)
      const ts = state.ts;
      if (state.page === 'tools' && ts.filterKind) return ts.filterKind;
      return TS_PAGE_KINDS[state.page] || '';
    }
    async function tsJobs() {                     // 分页列表(新→旧, 按当前页 kind 过滤)
      const ts = state.ts;
      const seq = ++ts.reqSeq;                   // 并发去重: 只认最后一次响应
      ts.loading = !ts.jobs.length;
      const r = await callApi('tool_list', ts.page, 10, tsListKind());
      if (seq !== ts.reqSeq) return;              // 已经有更新的请求了, 丢弃这次旧响应
      ts.loading = false;
      if (!r.ok || !r.data) { if (!ts.jobs.length) ts.jobs = []; return; }
      const d = r.data;
      ts.jobs = d.items || [];
      ts.page = d.page || 1; ts.pages = d.pages || 1; ts.total = d.total || 0;
      tsJobsSyncDir();
    }
    function tsPageGo(p) {
      const ts = state.ts;
      if (p < 1 || p > ts.pages || p === ts.page) return;
      ts.page = p;
      tsJobs();
    }
    async function tsPick() {                     // 系统对话框单选媒体文件(本地路径直用)
      const ts = state.ts;
      if (ts.busy) return;
      ts.busy = true;
      try {
        const r = await callApi('tool_pick');
        if (!r.ok) return toast(r.msg || '选择文件失败', 'error');
        const it = r.data && r.data.item;
        if (!it) return;                          // 用户取消, 不提示
        const f = { path: it.path, name: it.name || '未命名文件', size: it.size || 0 };
        // 第四十八批(2026-12-24): 工具箱支持一次加多个文件(批量处理);
        //   字幕/切片页仍是单文件(一次处理一条片子)。
        if (state.page === 'tools') {
          if (ts.multi.some(x => x.path === f.path)) return toast('这个文件已经在清单里了', 'warn');
          if (ts.multi.length >= 30) return toast('一次最多处理 30 个文件', 'warn');
          ts.multi = ts.multi.concat([f]);
          return;
        }
        ts.file = f;
        ts.thumb = '';
        tsLoadThumb();                            // 视频文件补抽帧预览(音频自动跳过)
      } finally { ts.busy = false; }
    }
    function tsMultiRemove(p) {                  // 工具箱清单里移除某个文件
      const ts = state.ts;
      ts.multi = (ts.multi || []).filter(x => x.path !== p);
    }
    function tsMultiClear() { state.ts.multi = []; }
    // 2026-12-22(第十四批): 三页各记各的源文件 —— 原来互切就清空, 客户来回看一眼
    //   选好的文件没了得重选(慢); 但直接共用又会串台(字幕能选音频、切片只能选视频)。
    //   现在按页存放: 回到哪页就恢复哪页自己选的文件, 既不丢也不串。
    function tsSaveFile(pg) {
      const ts = state.ts;
      const m = ts.files || (ts.files = {});
      m[pg || state.page] = { file: ts.file, thumb: ts.thumb, multi: ts.multi || [] };
    }
    function tsLoadFile(pg) {
      const ts = state.ts;
      const m = ts.files || (ts.files = {});
      const r = m[pg || state.page];
      ts.file = r ? r.file : null;
      ts.thumb = r ? r.thumb : '';
      ts.multi = (r && r.multi) ? r.multi : [];
    }
    function tsClearFile() {
      state.ts.file = null; state.ts.thumb = '';
      const m = state.ts.files || (state.ts.files = {});
      delete m[state.page];          // 同步清掉"这一页记住的文件"
    }
    async function tsLoadThumb() {
      const ts = state.ts;
      if (!ts.file || tsIsAudio()) return;
      try {
        const r = await callApi('merge_thumb', ts.file.path);
        if (ts.file) ts.thumb = (r && r.ok && r.data && r.data.url) || '';
      } catch (e) { /* 预览失败不影响主流程 */ }
    }
    async function tsModelDl() {                  // 手动下载识别模型(独立作业, 占同一并发闸)
      if (tsHasRunning()) return toast('已有本地任务在进行中(' + tsRunningCn() + '), 完成后再下载模型', 'warn');
      const r = await callApi('tool_model_download');
      if (!r.ok) return toast(r.msg || '模型下载发起失败', 'error');
      if (r.data && r.data.ready) { toast('识别模型已就绪, 可以直接发起任务', 'success'); return tsRefreshStatus(); }
      toast('模型下载已开始, 在下方任务列表可看进度', 'success');
      state.ts.page = 1;
      await tsJobs();
    }
    // 第四十八批(2026-12-24): 组件「检测中」(status 还是 null)和「组件缺失」(status.ok=false)
    //   原来走同一句"本地组件未就绪, 请更新客户端后重试" —— 客户刚进页面就点开始, 看到的是
    //   "请更新客户端", 纯属误导。两种情况分开说。
    function tsEngineReady() {
      const st = state.ts.status;
      if (!st) { toast('正在检测本地组件, 稍等一下再发起', 'warn'); return false; }
      if (!st.ok) { toast(st.ffmpeg_msg || '本地组件未就绪, 请更新客户端后重试', 'error'); return false; }
      return true;
    }
    function tsBuildParams(kind) {               // 当前功能页签的参数(不含源文件)
      const ts = state.ts;
      const p = {};
      if (kind === 'audio') {
        p.fmt = ts.tbFmt;
        if (ts.tbFmt === 'mp3') p.bitrate = Number(ts.tbBr) || 192;
      } else if (kind === 'compress') {
        p.level = ts.cmLevel; p.fmt = ts.cmFmt; p.scale = ts.cmScale || '';
      } else if (kind === 'speed') {
        p.speed = Number(ts.spRate) || 1;
      } else if (kind === 'gif') {
        p.fps = Number(ts.gfFps) || 10;
        p.width = Number(ts.gfW) || 480;
        if (ts.gfClip) { p.start = Number(ts.gfStart) || 0; p.dur = Number(ts.gfDur) || 0; }
      }
      return p;
    }
    function tsValidateParams(kind, p) {         // 参数校验(通过返回空串, 否则返回错误文案)
      const ts = state.ts;
      if (kind === 'speed') {
        const sp = Number(p.speed);
        if (!(sp >= 0.5 && sp <= 4)) return '倍速值需在 0.5 ~ 4 之间';
      }
      if (kind === 'gif' && ts.gfClip) {
        if (!(Number(p.start) >= 0)) return '起始时间需不小于 0 秒';
        if (!(Number(p.dur) > 0)) return '片段时长需大于 0 秒';
        if (Number(p.dur) > 600) return 'GIF 片段最长 600 秒, 请缩小选取范围';
      }
      return '';
    }
    function tsFileIsAudio(f) {                  // 按文件名判断是不是纯音频
      const m = String((f && f.name) || '').toLowerCase().match(/\.[^.]+$/);
      return !!m && TS_AUDIO_EXTS.indexOf(m[0]) >= 0;
    }
    async function tsStart() {                    // 提交: 按当前页分派
      const ts = state.ts;
      const page = state.page;
      if (page === 'tools') return tsStartTools();
      if (!ts.file) return toast('请先选择视频/音频文件', 'warn');
      if (tsHasRunning()) return toast('已有本地任务在进行中(' + tsRunningCn() + '), 完成或取消后再发起', 'warn');
      const src = ts.file.path;
      let kind = '', params = { src };
      if (page === 'subtitle') {
        // 字幕/文案提取同走本地语音识别: 组件齐 + 模型就绪才允许发起
        if (!tsEngineReady()) return;
        const st = ts.status;
        if (!st.asr_ok) return toast('语音识别组件未就绪, 请更新客户端后重试', 'error');
        if (!st.model_ready) return toast('语音识别模型还未下载, 请先点击「下载识别模型」', 'warn');
        if (ts.subMode === 'copy') { kind = 'copy'; params.language = ts.subLang; }
        else {
          kind = 'subtitle';
          params.language = ts.subLang;
          params.burn = !!ts.subBurn;
          params.size = ts.subSize;
        }
      } else if (page === 'slice') {
        if (!tsEngineReady()) return;
        if (tsIsAudio()) return toast('切片功能仅支持视频文件, 请选择一个视频', 'warn');
        kind = 'slice';
        if (ts.slMode === 'count') {
          const n = Math.floor(Number(ts.slSegs) || 0);
          if (n < 2) return toast('分段数至少 2 段', 'warn');
          if (n > 30) return toast('分段数最多 30 段', 'warn');
          params.mode = 'count'; params.seg_count = n;
        } else if (ts.slMode === 'len') {
          const l = Number(ts.slLen);
          if (!(l >= 1)) return toast('每段时长至少 1 秒', 'warn');
          params.mode = 'len'; params.seg_len = l;
        } else {
          const s = Number(ts.slStart), e = Number(ts.slEnd);
          if (!(s >= 0) || !(e > s)) return toast('请填写正确的开始/结束时间(结束必须大于开始)', 'warn');
          params.mode = 'custom'; params.custom = [{ start: s, end: e }];
        }
        params.accurate = !!ts.slAccurate;
      } else return;
      ts.busy = true;
      try {
        const r = await callApi('tool_start', kind, params);
        if (!r.ok) return toast(r.msg || '发起失败', 'error');
        ts.srcPath = src;
        ts.srcPage = page;
        toast('任务已开始, 完成后自动保存到下载目录', 'success');
        ts.page = 1;
        await tsJobs();
      } finally { ts.busy = false; }
    }
    async function tsStartTools() {              // 工具箱: 单个或批量(队列串行, 本机同时只跑一个)
      const ts = state.ts;
      const list = ts.multi || [];
      if (!list.length) return toast('请先添加要处理的视频/音频文件', 'warn');
      if (tsHasRunning()) return toast('已有本地任务在进行中(' + tsRunningCn() + '), 完成或取消后再发起', 'warn');
      if (!tsEngineReady()) return;
      const kind = ts.tbTab;
      if (kind !== 'audio' && list.some(tsFileIsAudio)) {
        return toast('「' + tsKindCn(kind) + '」仅支持视频文件, 音频处理请用「音频提取」', 'warn');
      }
      const base = tsBuildParams(kind);
      const err = tsValidateParams(kind, base);
      if (err) return toast(err, 'warn');
      if (list.length === 1) {
        ts.busy = true;
        try {
          const r = await callApi('tool_start', kind, Object.assign({}, base, { src: list[0].path }));
          if (!r.ok) return toast(r.msg || '发起失败', 'error');
          ts.srcPath = list[0].path;
          ts.srcPage = 'tools';
          toast('任务已开始, 完成后自动保存到下载目录', 'success');
          ts.page = 1;
          await tsJobs();
        } finally { ts.busy = false; }
        return;
      }
      // 批量: 排队串行(本地引擎同一时刻只允许 1 个作业)
      ts.queue = list.map(f => ({ path: f.path, name: f.name, params: Object.assign({}, base) }));
      ts.queueDone = 0;
      ts.queueRunning = true;
      ts.queueCurId = 0;
      await tsQueueNext();
    }
    async function tsQueueNext() {                // 批量队列: 发下一个
      const ts = state.ts;
      if (!ts.queueRunning) return;
      if (!ts.queue.length) {
        ts.queueRunning = false;
        ts.queueCurId = 0;
        toast('批量处理完成, 共 ' + (ts.queueDone || 0) + ' 个文件', 'success');
        return;
      }
      const item = ts.queue[0];
      const r = await callApi('tool_start', ts.tbTab, Object.assign({}, item.params, { src: item.path }));
      if (!r.ok) {
        toast('「' + item.name + '」发起失败: ' + (r.msg || '未知原因'), 'error');
        ts.queue.shift();
        return tsQueueNext();
      }
      ts.queue.shift();
      const job = (r.data && r.data.job) || null;
      const jid = (job && job.id) || 0;
      if (!jid) {
        // 没拿到作业编号: 宁可停队列也不能盲目再发一个(会重复处理同一个文件)
        ts.queueRunning = false;
        ts.queue = [];
        toast('批量队列已暂停: 没能拿到作业编号, 请重试', 'error');
        return;
      }
      ts.queueCurId = jid;
      ts.srcPath = item.path;
      ts.srcPage = 'tools';
      ts.page = 1;
      await tsJobs();
    }
    async function tsQueuePoll() {                // 轮询当前队列作业(tool_event 推送在部分环境会丢)
      const ts = state.ts;
      if (!ts.queueRunning || !ts.queueCurId) return;
      const r = await callApi('tool_get', ts.queueCurId);
      if (!r.ok || !r.data) return;
      const j = r.data.job || r.data;
      if (!j || !j.status || j.status === 'running') return;
      ts.queueDone = (ts.queueDone || 0) + 1;
      ts.queueCurId = 0;
      setTimeout(() => { tsQueueNext(); }, 300);
    }
    function tsQueueStop() {                      // 停止剩余(不杀已经发起的那个)
      const ts = state.ts;
      if (!ts.queueRunning) return;
      ts.queueRunning = false;
      ts.queue = [];
      toast('已停止继续处理剩余文件', 'info');
    }
    async function tsCancel(j) {
      const yes = await askConfirm({
        title: '取消任务',
        message: '「' + (j.name || (tsKindCn(j.kind) + ' #' + j.id)) + '」正在处理中, 取消后本次进度作废, 需要 重新发起。继续?',
        okText: '取消任务', danger: true,
      });
      if (!yes) return;
      const r = await callApi('tool_cancel', j.id);
      if (!r.ok) return toast(r.msg || '取消失败', 'error');
      // 不在此处 toast: 引擎收尾会推 canceled 的 tool_event, 事件处理器统一提示
      tsJobs();
    }
    async function tsDelete(j) {
      const yes = await askConfirm({
        title: '删除任务记录',
        message: '删除「' + (j.name || ('#' + j.id)) + '」的任务记录(已生成的文件仍保留在下载目录), 继续?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('tool_delete', j.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('已删除任务记录', 'success');
      const ts = state.ts;
      if (ts.page > 1 && ts.jobs.length === 1) ts.page--;   // 页尾删空回退一页
      tsJobs();
    }
    // ── 工具页格式化 ──
    function tsFmtSize(n) {
      n = Number(n) || 0;
      if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
      if (n >= 1048576) return (n / 1048576).toFixed(1) + ' MB';
      if (n >= 1024) return Math.round(n / 1024) + ' KB';
      return n + ' B';
    }
    function tsStatus(st) {
      return { running: { cls: 'run', txt: '处理中' }, done: { cls: 'ok', txt: '完成' },
               failed: { cls: 'bad', txt: '失败' }, canceled: { cls: 'warn', txt: '已取消' } }[st]
             || { cls: '', txt: st || '未知' };
    }
    function tsResultText(j) {                    // 列表结果列: 按类型一句话概括产物
      if (!j || j.status !== 'done') return '';
      const res = j.result || {};
      const n = (res.files || []).length;
      if (j.kind === 'slice') return '切出 ' + n + ' 段, 已存切片目录';
      if (j.kind === 'subtitle') return res.burned ? 'SRT 字幕 + 烧录视频' : 'SRT 字幕文件';
      if (j.kind === 'copy') return '已提取' + (res.text ? ' ' + res.text.length + ' 字文案' : ' 文案');
      if (j.kind === 'model') return '识别模型已就绪';
      // 第四十八批(2026-12-24): 原来 5 个工具全落到兜底"产物 N 个文件", 看不出到底出了什么
      if (j.kind === 'audio') return res.silent ? '音频已提取(源音轨为静音)' : '音频已提取';
      if (j.kind === 'mute') return '已去音轨, 画面不动';
      if (j.kind === 'compress') {
        const p = j.params || {};
        const lv = { light: '轻度', mid: '均衡', deep: '极限' }[p.level] || '';
        return '已压缩' + (lv ? '(' + lv + ')' : '') + (p.scale ? ' · 压到 ' + p.scale : '');
      }
      if (j.kind === 'speed') return '已变速 ' + ((j.params || {}).speed || 1) + 'x';
      if (j.kind === 'gif') return 'GIF 已生成';
      return n ? '产物 ' + n + ' 个文件' : '已完成';
    }
    function tsOpenOut(j, i) {                    // 打开产物: 单产物直开文件; 切片开目录
      const res = (j && j.result) || {};
      const files = res.files || [];
      if (j.kind === 'slice' && res.dir) return revealFile(res.dir);
      const f = files[i >= 0 ? i : 0];
      if (f && f.path) revealFile(f.path);
      else if (res.dir) revealFile(res.dir);
    }
    function tsHasOut(j) {
      const res = (j && j.result) || {};
      return !!(res.dir || ((res.files || []).length));
    }
    function tsCanJy(j) {                         // 字幕任务可导剪映草稿: 源有画面且有 SRT 产物
      const res = (j && j.result) || {};
      const probe = res.probe || {};
      if (!(probe.w && probe.h)) return false;
      return !!(res.files || []).some(f => String(f.path || '').toLowerCase().endsWith('.srt'));
    }
    async function tsExportJy(j) {                // 字幕成果 → 剪映草稿(源视频 + 可编辑字幕文本轨)
      const r = await callApi('subtitle_export_jianying', j.id);
      if (!r.ok) return toast(r.msg || '导出剪映草稿失败', 'error');
      toast(r.msg || '已写入剪映草稿, 打开剪映即可看到', 'success');
    }
    function tsOutSize(j) {                       // 列表大小列: 产物合计(model 作业无产物文件)
      const res = (j && j.result) || {};
      if (j.kind === 'model') return '';
      const files = res.files || [];
      if (!files.length) return '';
      const total = files.reduce((s, f) => s + (Number(f && f.size) || 0), 0);
      if (!total) return '';
      return files.length > 1 ? (tsFmtSize(total) + ' × ' + files.length) : tsFmtSize(total);
    }
    // ── 第四十八批(2026-12-24): 视频工具箱重写配套 ──
    async function tsRetry(j) {                   // 失败/取消的作业按原参数再跑一次
      const ts = state.ts;
      if (tsHasRunning()) return toast('已有本地任务在进行中, 完成或取消后再发起', 'warn');
      const params = Object.assign({}, (j && j.params) || {});
      if (!params.src) return toast('这条任务没有记录源文件, 无法重跑', 'warn');
      const r = await callApi('tool_start', j.kind, params);
      if (!r.ok) return toast(r.msg || '重跑失败', 'error');
      toast('已按相同参数重新发起: ' + (j.name || tsKindCn(j.kind)), 'success');
      ts.page = 1;
      await tsJobs();
    }
    function tsJobsSyncDir() {                   // 从已完成作业反推输出目录(状态条显示用)
      const ts = state.ts;
      for (const j of ts.jobs || []) {
        const res = (j && j.result) || {};
        if (res.dir) { ts.outDir = res.dir; return; }
        const f = (res.files || [])[0];
        if (f && f.path) {
          const p = String(f.path);
          const k = Math.max(p.lastIndexOf(String.fromCharCode(92)), p.lastIndexOf('/'));
          if (k > 0) { ts.outDir = p.slice(0, k); return; }
        }
      }
    }
    function tsOutDir() { return state.ts.outDir || ''; }
    function tsOpenOutDir() {                    // 打开输出目录(还没产物时退回下载目录)
      const d = tsOutDir();
      if (d) return revealFile(d);
      revealDownloads();
    }
    // ── 功能页签各自记参数(切走再切回不丢) ──
    function tsSaveTabMem() {
      const ts = state.ts;
      ts.tabMem = ts.tabMem || {};
      ts.tabMem[ts.tbTab] = {
        tbFmt: ts.tbFmt, tbBr: ts.tbBr,
        cmLevel: ts.cmLevel, cmFmt: ts.cmFmt, cmScale: ts.cmScale,
        spRate: ts.spRate,
        gfFps: ts.gfFps, gfW: ts.gfW, gfClip: ts.gfClip, gfStart: ts.gfStart, gfDur: ts.gfDur,
      };
    }
    function tsLoadTabMem() {
      const ts = state.ts;
      const m = (ts.tabMem || {})[ts.tbTab];
      if (!m) return;
      Object.keys(m).forEach(k => { if (ts[k] !== undefined) ts[k] = m[k]; });
    }
    function tsTabPick(k) {                      // 切功能页签: 各自记参数
      const ts = state.ts;
      if (!k || k === ts.tbTab) return;
      tsSaveTabMem();
      ts.tbTab = k;
      tsLoadTabMem();
    }
    // ── 参数预设(只存本机 localStorage, 不上服务器) ──
    function tsLoadPresets() {
      const ts = state.ts;
      let arr = [];
      try { arr = JSON.parse(localStorage.getItem(TS_PRESET_KEY) || '[]'); }
      catch (e) { arr = []; }
      ts.presets = (Array.isArray(arr) && arr.length) ? arr : [];
    }
    function tsSavePresets() {
      try { localStorage.setItem(TS_PRESET_KEY, JSON.stringify(state.ts.presets || [])); }
      catch (e) { /* 无痕模式写不了, 忽略 */ }
    }
    function tsPresetSave() {
      const ts = state.ts;
      const name = String(ts.presetName || '').trim();
      if (!name) return toast('先给这个预设起个名字', 'warn');
      const item = { name: name, tab: ts.tbTab, params: tsBuildParams(ts.tbTab) };
      const i = ts.presets.findIndex(p => p.name === name);
      if (i >= 0) ts.presets.splice(i, 1, item); else ts.presets.push(item);
      tsSavePresets();
      toast('预设「' + name + '」已保存', 'success');
    }
    function tsPresetApply(p) {
      const ts = state.ts;
      if (!p) return;
      ts.tabMem = ts.tabMem || {};
      ts.tabMem[p.tab] = Object.assign({}, ts.tabMem[p.tab] || {}, p.params || {});
      tsTabPick(p.tab);
      tsLoadTabMem();
      toast('已套用预设「' + p.name + '」', 'success');
    }
    function tsPresetDel(p) {
      const ts = state.ts;
      const i = ts.presets.findIndex(x => x.name === (p && p.name));
      if (i < 0) return;
      ts.presets.splice(i, 1);
      tsSavePresets();
      toast('预设已删除', 'success');
    }
    function tsFilterPick(k) {                   // 工具箱任务列表按功能过滤
      const ts = state.ts;
      ts.filterKind = k || '';
      ts.page = 1;
      tsJobs();
    }
    // ── 计算属性: 连线 / 时间轴 / 撤销可用 / @图片N 编号 ──
    const cvEdges = computed(() => {
      const ns = state.cv.nodes;
      const out = [];
      for (let i = 0; i < ns.length - 1; i++) {
        const a = ns[i], b = ns[i + 1];
        const x1 = a.x + 320, y1 = a.y + 34, x2 = b.x, y2 = b.y + 34;
        const dx = Math.max(40, Math.abs(x2 - x1) / 2);
        out.push('M' + x1 + ' ' + y1 + ' C' + (x1 + dx) + ' ' + y1 + ',' + (x2 - dx) + ' ' + y2 + ',' + x2 + ' ' + y2);
      }
      return out;
    });
    const cvSegs = computed(() => {
      const ns = state.cv.nodes;
      const total = cvTotal() || 1;
      return ns.map((n, i) => ({
        id: n.id, no: i + 1, pct: (cvDurOf(n) / total) * 100,
        tip: (i + 1) + '镜 ' + (n.title || '未命名') + ' · ' + cvDurOf(n) + 's',
      }));
    });
    const cvCanUndo = computed(() => state.cv.pos > 0);
    const cvCanRedo = computed(() => state.cv.pos < state.cv.states.length - 1);
    // 参考图 @图片N 编号(与服务端 CanvasProject::collectImages 同一算法: 角色图在前)
    const cvImgIndex = computed(() => {
      const list = [], map = {};
      for (const c of state.cv.chars) {
        if (c.img && !list.includes(c.img)) list.push(c.img);
      }
      for (const n of state.cv.nodes) {
        for (const p of (n.images || [])) {
          if (p && !list.includes(p)) list.push(p);
        }
      }
      for (const c of state.cv.chars) if (c.img) map[c.id] = list.indexOf(c.img) + 1;
      return { list, map, count: list.length };
    });
    // 参考图 9 张预算(2026-11-06 P0-1): 角色图优先保留, 编号靠后的镜头图超限不下发 ——
    // 与服务端 buildPrompt 的 images 截断(MAX_REF_IMAGES=9)同一套算法, 这里只做可视化
    const CV_REF_MAX = 9;
    const cvBudget = computed(() => {
      const list = cvImgIndex.value.list;
      const nodes = {};
      for (const n of state.cv.nodes) {
        nodes[n.id] = (n.images || []).map(p => {
          const i = list.indexOf(p);
          return { no: i + 1, over: i + 1 > CV_REF_MAX };   // 同图共用编号(服务端去重同理)
        });
      }
      return {
        max: CV_REF_MAX,
        used: Math.min(list.length, CV_REF_MAX),
        total: list.length,
        dropped: Math.max(0, list.length - CV_REF_MAX),
        nodes,
      };
    });
    // 节点第 j 张缩略图的编号/超限信息(模板里避免深链长表达式)
    function cvThumbNo(n, j) {
      const arr = cvBudget.value.nodes[n.id];
      return arr ? arr[j] : null;
    }
    const cvStatText = computed(() => {
      const cv = state.cv;
      const t = cvTotal();
      const b = cvBudget.value;
      return {
        nodes: cv.nodes.length,
        maxNodes: cvMaxNodes(),
        text: '共 ' + cv.nodes.length + ' 镜 · 单镜合计 ' + t
          + ' 秒 · 参考图 ' + b.used + '/' + b.max,
        over: false,
        imgs: b.total, imgsUsed: b.used, imgsDropped: b.dropped,
        imgsOver: b.dropped > 0,
      };
    });
    const cvHasChars = computed(() => state.cv.chars.some(c => c.type === 'char'));

    // ── 视频提示词拼装(test10 admin #doubao-video 逐字移植) ──
    const VID_LANG_TXT = { zh: '中文', en: '英语', ja: '日语', ko: '韩语', mix: '中英双语' };
    const VID_SPEED_TXT = { normal: '正常语速', slow: '语速偏慢、留出停顿', fast: '语速偏快' };
    const VID_BGM_TXT = {
      none: '不要任何背景音乐,只保留人声和环境音',
      auto: '按画面内容自动配一段背景音乐,音量压低不要盖过人声',
      pop: '轻快的电子风格背景音乐', piano: '温柔的治愈钢琴背景音乐',
      epic: '有节奏冲击感的史诗鼓点背景音乐', urban: '都市律动感的背景音乐', guofeng: '国风民乐背景音乐',
    };
    const VID_SUB_STYLE_TXT = {
      douyin: '白色字体带黑色描边,位于画面底部居中',
      yellow: '大号黄色字体带黑色描边,位于画面底部居中',
      plain: '白色字体,底部一条半透明深色底条',
      top: '白色字体带黑色描边,位于画面顶部居中',
    };
    function vidSoundPrompt(f) {
      if (f.sound !== '1') return '整条视频不要任何人声(没有说话声、没有旁白、没有配音),画面完全静音。';
      const sfx = Array.isArray(f.sfx) ? f.sfx : [];
      return '需要人声。配音语言:' + (VID_LANG_TXT[f.lang] || '中文')
        + '。语气:' + (f.tone || '自然')
        + '。' + (VID_SPEED_TXT[f.speed] || '正常语速')
        + '。' + (VID_BGM_TXT[f.bgm] || VID_BGM_TXT.none)
        + (sfx.length ? '。环境音效:' + sfx.join('、') + ',音量要轻' : '')
        + ((f.soundExtra || '').trim() ? '。' + f.soundExtra.trim() : '')
        + '。';
    }
    function vidSubtitlePrompt(f) {
      const m = f.subtitle || 'auto';
      const noText = f.noText !== '0';
      let out = '';
      if (m === 'none') {
        out = '不要任何字幕,画面里也不要出现标题、文字板、贴纸。';
      } else {
        const extra = (f.subExtra || '').trim();
        out = '需要字幕,字幕' + (VID_SUB_STYLE_TXT[f.subStyle] || VID_SUB_STYLE_TXT.douyin)
          + ',字幕语言使用' + ({ 'zh-CN': '简体中文', 'zh-TW': '繁體中文', en: 'English', ja: '日本語', ko: '한국어' }[f.subLang] || '简体中文')
          + ',字幕内容与画面里说话的内容严格同步,一句一条,不要错别字。';
        if (m === 'script') {
          const script = (f.script || '').trim();
          if (script) out = '字幕必须严格逐字使用下面这段台词,一个字都不要改、不要总结、不要补充、不要添加原文没有的内容:「' + script + '」'
            + '。字幕' + (VID_SUB_STYLE_TXT[f.subStyle] || VID_SUB_STYLE_TXT.douyin) + ',按台词顺序逐句上屏,每句不超过 15 个字。';
          else out = '需要字幕,字幕' + (VID_SUB_STYLE_TXT[f.subStyle] || VID_SUB_STYLE_TXT.douyin) + ',字幕内容由你根据画面里说话的内容自动生成。';
        }
        if (extra) out += extra + '。';
      }
      if (noText && m !== 'none') {
        out += '除字幕以外,画面里不要出现任何其它文字、水印、logo、标题栏或贴纸。';
      } else if (!noText && m === 'none') {
        out += '画面里可以保留自然的招牌、路牌等实景文字。';
      }
      return out;
    }
    function composeVideoPrompt(raw, f) {
      const baseClean = String(raw || '')
        .replace(/画面比例\s*\d+\s*[:：]\s*\d+/g, '')
        .replace(/需要声音|无声音|需要字幕|无字幕/g, '')
        .replace(/字幕(文字按照视频内容分析文字。)?/g, '')
        .replace(/不要在画面(中)?出现任何(文字|字幕|水印|标志|logo)[。.]?/gi, '')
        .replace(/人声(语气|语速|语言)[^。]*(。|;|;)?/g, '')
        .replace(/([。.!?！？,，;；])[。.!?！？,，;；\s]+/g, '$1')
        .replace(/\s+$/, '')
        .replace(/^[。.!?！？,，;；\s]+/, '');
      const sep = baseClean === '' ? '' : (/[。.!?！？,，;；]$/.test(baseClean) ? ' ' : '。');
      const refs = Array.isArray(f.refImages) ? f.refImages : [];
      // 2026-10-31(问题3) 以下两段按 test10 DoubaoVideoSubmit::create 逐字移植:
      // ① 参考图用途声明(防豆包把"工程词+多图"路由进 AI 编程入口, 2026-10-18 教训)
      // ②【成片质量】+【生成方式】尾部指令块(2026-10-19/20 极简版)
      // 2026-11-02(问题2): 移除尾帧图首尾帧构图句(选项已下线)
      let out = '';
      if (refs.length) {
        out += '随本条消息上传的图片是视频画面参考图,用于参考人物形象与画面构图。\n\n';
      }
      const parts = [baseClean + sep + '画面比例 ' + (f.ratio || '16:9') + '。'];
      parts.push(vidSoundPrompt(f));
      parts.push(vidSubtitlePrompt(f));
      out += parts.filter(Boolean).join('');
      const quality = [];
      if (f.sound !== '0') quality.push('配音:台词准确无错漏,断句通顺,与字幕同步。');
      if ((f.subtitle || 'auto') !== 'none') {
        quality.push('字幕:' + (f.sound !== '0' ? '与配音台词一字对应,' : '')
          + '无错别字,字体清晰锐利,不扭曲、不变形、不模糊,不被裁切或压边。');
      }
      if (quality.length) out += '\n\n【成片质量】\n' + quality.join('\n');
      out += '\n\n【生成方式】\n按上面的设定生成一段视频成片。\n'
        + '上面的设定就是全部需求,成片画面全部按设定原创生成。\n'
        + '直接开始,不要向用户追问或确认。';
      return out;
    }

    // ── 小说智能体提示词组装(2026-11-16): 5 个功能模板 → 结构化提示词 ──
    // 交给豆包的输出要求写死在提示词里(编号清单/字数约束/禁止说明), 采集层只管收全文。
    function composeNovelPrompt(f) {
      const genre = f.genre || '都市';
      const style = (f.style || '').trim() || '按该题材的典型网文风格';
      const words = Math.max(500, Math.min(Number(f.words) || 2000, 6000));
      const p = (f.prompt || '').trim();
      if (f.tpl === 'outline') {
        return [
          '你是一位资深网文作家。请为下列小说创作一份完整的创作大纲。',
          '【题材类型】' + genre,
          '【书名 / 主题 / 核心创意】' + p,
          '【风格基调】' + style,
          '输出要求（Markdown 分节）：',
          '1. 书名与一句话简介；',
          '2. 世界观 / 背景设定；',
          '3. 主要人物表（每人：姓名 / 身份 / 性格 / 目标 / 秘密）；',
          '4. 核心冲突与主线走向（起承转合）；',
          '5. 分章大纲：按 20 章规划，每章用 2~3 句概括剧情推进点。',
          '直接输出大纲内容，不要解释创作思路。',
        ].join('\n');
      }
      if (f.tpl === 'chapter') {
        const prev = (f.prev || '').trim() || '（无前文，直接按本章要点开写）';
        return [
          '你是一位资深网文作家。请根据以下信息撰写小说正文。',
          '【题材类型】' + genre,
          '【前文内容 / 大纲】' + prev,
          '【本章剧情要点】' + p,
          '【风格基调】' + style,
          '输出要求：直接输出本章正文（约 ' + words + ' 字），分段自然、有对话有细节、画面感强，结尾留悬念；不要输出章节标题以外的任何说明，不要总结。',
        ].join('\n');
      }
      if (f.tpl === 'persona') {
        return [
          '你是一位资深网文作家。请为下列人物创建详细设定卡。',
          '【人物姓名 / 身份】' + p,
          '【题材类型】' + genre,
          '【补充要点】' + ((f.style || '').trim() || '无'),
          '输出要求（Markdown 分节）：基本信息（姓名 / 年龄 / 外貌 / 身份）、性格特质（3~6 条）、背景经历、核心欲望与恐惧、人物关系、语言习惯与口头禅、人物弧光（成长线）。直接输出设定卡，不要解释。',
        ].join('\n');
      }
      if (f.tpl === 'style') {
        return [
          '请先研读下面示例文本的写作风格，再模仿该风格创作。',
          '【示例文本】\n' + (f.sample || '').trim(),
          '【创作主题 / 情节】' + p,
          '【题材类型】' + genre,
          '输出要求：直接输出仿写正文（约 ' + words + ' 字），只模仿文风（叙事节奏、用词习惯、句式、对话风格），不得沿用示例中的情节与人名；不要任何说明。',
        ].join('\n');
      }
      // book 一键成书: 第一轮出人物表+第1章, 之后靠引擎同会话自动回「继续」逐章连写
      const chs = Math.max(3, Math.min(Number(f.chapters) || 10, 20));
      return [
        '你是一位资深网文作家。请创作一部网络小说，并按以下规则分多轮输出。',
        '【书名 / 主题 / 核心创意】' + p,
        '【题材类型】' + genre,
        '【风格基调】' + style,
        '【总章数】' + chs + ' 章，每章约 ' + words + ' 字',
        '输出规则（必须严格遵守）：',
        '1. 第一轮输出：书名、一句话简介、主要人物表，然后直接输出「第1章」完整正文（章节标题用「第N章 标题」格式）；',
        '2. 我每次回复「继续」时，你只输出下一章完整正文，章节号依次递增，不得重复已写内容；',
        '3. 情节连贯推进、伏笔要有回收，每章结尾留钩子；',
        '4. 全程不要总结、不要询问是否继续、不要输出与正文无关的任何内容。',
      ].join('\n');
    }

    // ── 法务智能体提示词组装(2026-11-16): 4 个功能模板 → 结构化提示词 ──
    function composeLegalPrompt(f) {
      const p = (f.prompt || '').trim();
      if (f.tpl === 'contract') {
        const focus = (f.focus || '').trim();
        return [
          '你是一名资深合同审查律师（中国大陆法律体系）。请逐条审查以下合同文本。',
          '【合同全文】\n' + p,
          focus ? '【特别关注点】' + focus : '',
          '输出要求（Markdown）：',
          '一、逐条风险审查表：表格列 = 序号 | 条款位置 | 条款原文摘录 | 风险等级(高/中/低) | 风险说明 | 修改建议；',
          '二、高风险条款给出可直接替换使用的修改后条款文本；',
          '三、总体结论：合同可签 / 需修改后签 / 建议勿签（一句话说明理由）；',
          '四、缺失条款提醒：应加未加的关键条款清单。',
          '只挑有风险或缺失的条款，不要罗列无风险条款；文末注明「以上审查仅供参考，不构成正式法律意见」。',
        ].filter(Boolean).join('\n');
      }
      if (f.tpl === 'doc') {
        return [
          '你是一名资深中国执业律师。请按中国大陆司法实践格式起草以下法律文书。',
          '【文书类型】' + (f.docType || '民事起诉状'),
          '【基本事实与要素】\n' + p,
          '输出要求：',
          '1. 按该文书的标准司法格式输出全文（标题 / 当事人信息栏 / 请求事项 / 事实与理由 / 落款等，按文书类型组织）；',
          '2. 信息缺失处用「____」或【待补充】标注，不要编造姓名、日期、金额；',
          '3. 法条引用写明法律法规全称与条款号；',
          '4. 直接输出文书全文，不要解释、不要说明。',
        ].join('\n');
      }
      if (f.tpl === 'law') {
        return [
          '你是一名中国法律法规检索专家。请根据下列场景检索并整理适用的法律条文。',
          '【场景描述】\n' + p,
          '输出要求（Markdown 分节）：',
          '1. 场景定性（一句话）；',
          '2. 相关法条清单：每条包含「法律 / 法规 / 司法解释名称 + 条款号 + 条文原文 + 适用要点」，按相关性排序，共 5~10 条；',
          '3. 维权途径与管辖机关；',
          '4. 重要时效 / 期限提示。',
          '条文以现行有效版本为准，不确定的注明「以官方现行文本为准」；文末注明「以上检索结果仅供参考」。',
        ].join('\n');
      }
      // consult 法律咨询
      return [
        '你是一名资深中国执业律师。请就下列情况提供专业法律分析。',
        '【事情经过】\n' + p,
        '输出要求（Markdown 分节）：',
        '1. 事实梳理（简明扼要）；',
        '2. 法律关系与争议焦点定性；',
        '3. 法律依据（写明法律法规名称与具体条款）；',
        '4. 各方责任与风险分析；',
        '5. 维权 / 应对建议（分步骤，含证据保全提示）；',
        '6. 时效提示（诉讼时效 / 仲裁时效）。',
        '分析具体、结论明确，不要用模糊表述回避问题；文末注明「以上分析仅供参考，不构成正式法律意见」。',
      ].join('\n');
    }

    // ── 文案智能体提示词组装(2026-11-17): 5 个短视频文案模板 → 结构化提示词 ──
    // 口播字数按 4.5 字/秒折算(dur 秒 ≈ 4.5*dur 字), 与行业口播语速一致。
    function composeCopywriterPrompt(f) {
      const p = (f.prompt || '').trim();
      const style = f.style || '种草带货';
      const dur = Math.max(15, Math.min(Number(f.dur) || 60, 300));
      const words = Math.round(dur * 4.5);
      if (f.tpl === 'koubo') {
        return [
          '你是一名资深短视频带货文案操盘手。请为下列商品创作带货口播文案。',
          '【商品名称与卖点】' + p,
          '【文案风格】' + style,
          '输出要求（Markdown 分节, 一次给 3 版, 每版结构如下）：',
          '1. 黄金 3 秒开头钩子（一句话抓住注意力, 制造不看下去就亏的感觉）；',
          '2. 口播正文（痛点/卖点/场景/信任状, 口语化、有画面感、节奏紧凑, 约 ' + words + ' 字）；',
          '3. 行动号召结尾（引导点击购物车/小黄车/关注）。',
          '3 版开头钩子要用不同打法（悬念/反差/利益点各一）；直接输出文案, 不要解释创作思路。',
        ].join('\n');
      }
      if (f.tpl === 'title') {
        return [
          '你是一名爆款短视频标题专家。请围绕下列主题创作 10 条高点击率标题。',
          '【视频主题 / 内容】' + p,
          '输出要求（Markdown 编号列表）：',
          '1. 每条标题不超过 25 字, 带钩子结构（悬念 / 反差 / 数字 / 利益点）;',
          '2. 每条标题后面用一句话标注「钩子类型 + 适用场景」;',
          '3. 至少覆盖 3 种不同钩子类型, 不要 10 条同质化;',
          '直接输出标题清单, 不要解释。',
        ].join('\n');
      }
      if (f.tpl === 'script') {
        return [
          '你是一名短视频编导。请为下列商品/主题写一条可直接开拍的分镜脚本。',
          '【商品 / 主题】' + p,
          '【文案风格】' + style,
          '输出要求（Markdown 表格: 镜头号 | 时长 | 画面内容 | 口播台词 | 字幕/花字）：',
          '1. 总时长约 ' + dur + ' 秒, 共 5~10 个镜头, 每个镜头 2~6 秒;',
          '2. 前 3 秒必须有钩子镜头, 结尾有行动号召镜头;',
          '3. 口播台词口语化、念着顺口, 字幕/花字给短句;',
          '直接输出脚本表格, 不要解释。',
        ].join('\n');
      }
      if (f.tpl === 'topic') {
        return [
          '你是一名知识类短视频口播撰稿人。请就下列主题写一篇口播稿。',
          '【知识主题】' + p,
          '【文案风格】' + style,
          '【口播时长】约 ' + dur + ' 秒(约 ' + words + ' 字)',
          '输出要求：',
          '1. 开头一句话抛出结论或反常识钩子;',
          '2. 分 3~5 个要点展开, 每个要点先给结论再给理由/例子;',
          '3. 结尾一句话总结 + 关注引导;',
          '4. 全文口语化、可直接照着念, 直接输出口播稿, 不要解释。',
        ].join('\n');
      }
      // style 爆款仿写
      return [
        '你是一名短视频文案专家。请先拆解下面爆款原文案的结构与节奏, 再仿写新文案。',
        '【爆款原文案】\n' + (f.sample || '').trim(),
        '【我的商品 / 主题】' + p,
        '【文案风格】' + style,
        '输出要求（一次给 2 版）：',
        '1. 只仿原文案的钩子结构、句式节奏、情绪推进, 不沿用原文案的商品与具体卖点;',
        '2. 每版先用一句话标注「仿写的结构点」, 再给全文;',
        '3. 全文口语化可直接口播, 长度与原文案相近;',
        '直接输出仿写文案, 不要解释。',
      ].join('\n');
    }

    // ── 参考图(test10 #doubao-video 同款) ──
    // 注意: loadThumbAt 必须经数组下标(响应式代理)赋值, 直接改原始对象不会触发视图更新
    async function loadThumbAt(arr, idx) {
      const item = arr[idx];
      if (!item || !item.path) return;
      const r = await callApi('read_image_dataurl', item.path);
      if (r.ok && r.data && r.data.url && arr[idx]) item.url = r.data.url;
    }
    // 2026-11-02(AI绘图): 参考图选择器同时服务 豆包图片 / 豆包视频 / AI绘图 / 云端Minimax-H3
    // (2026-11-26 新增豆包图片页签; H3 上限 8 张, 豆包/AI绘图 9 张; ai_image 表单字段同名 refImages)
    function refForm() {
      if (state.page === 'image') return state.typeForms.image;
      if (state.page === 'ai_image') return state.typeForms.ai_image;
      if (state.page === 'ai_h3') return state.typeForms.ai_h3;
      if (state.page === 'ai_h3s') return state.typeForms.ai_h3s;
      if (state.page === 'ai_h3s25') return state.typeForms.ai_h3s25;
      // 2026-12-20: 新增 3 个云端模型页(素材操作落到各自的表单)
      if (state.page === 'ai_h3s26') return state.typeForms.ai_h3s26;
      if (state.page === 'ai_happywan') return state.typeForms.ai_happywan;
      if (state.page === 'ai_pixverse') return state.typeForms.ai_pixverse;
      if (state.page === 'ai_xcdh') return state.typeForms.ai_xcdh;
      if (state.page === 'ai_agnes') return state.typeForms.ai_agnes;
      if (state.page === 'ai_xcdh_img') return state.typeForms.ai_xcdh_img;
      if (state.page === 'ai_db_guest') return state.typeForms.ai_db_guest;
      return state.typeForms.video;
    }
    function refMax() {
      // H3 上限 8; Seedance 2.0 fast / 2.5 / 豆包/AI绘图 为 9;
      // 无限量视频专区: 上游每个档位给的上限不一样(7 / 9 …) → 跟档位走;
      // 视频专区-排队多 参考图上限 5(上游硬限制)
      if (state.page === 'ai_h3') return 8;
      // 2026-12-20: 云端模型族按上游目录上限(2.5/2.6 图≤10, HappyWan 图≤50, PixVerse 图≤30)
      if (state.page === 'ai_h3s25' || state.page === 'ai_h3s26') return 10;
      if (state.page === 'ai_happywan') return 50;
      if (state.page === 'ai_pixverse') return 30;
      if (state.page === 'ai_agnes') return 5;
      if (state.page === 'ai_xcdh_img') return 3;   // 图片专区: 官方「最多 3 张」
      if (state.page === 'ai_xcdh') return xcdhMaxImg.value;
      if (state.page && state.page.indexOf('rb_') === 0) return 9;  // RH 多参考模型最多 9 张
      return 9;   // 视频专区-豆包: 豆包VIP通道参考图上限 9
    }
    async function pickRefImages() {
      const f = refForm();
      const max = refMax();
      if (f.refImages.length >= max) return toast('参考图最多 ' + max + ' 张', 'warn');
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;
      for (const it of items) {
        if (f.refImages.length >= max) { toast('参考图最多 ' + max + ' 张, 多余的未添加', 'warn'); break; }
        if (f.refImages.some(x => x.path === it.path)) continue;   // 同一张不重复加
        f.refImages.push({ path: it.path, name: it.name || it.path.split(/[\\/]/).pop(), url: '' });
        loadThumbAt(f.refImages, f.refImages.length - 1);
      }
    }
    function removeRefImage(i) {
      refForm().refImages.splice(i, 1);
      promptRefsRenumber('image', i);   // 豆包视频/H3 删图后 @图片N 自动重排(ai_image 无 @引用, 内部自跳过)
    }

    // ── 云端Minimax-H3 全能参考(2026-11-25): 参考视频≤3 / 参考音频≤3 ──
    // 大小/扩展名上限在桥层 pick_h3_media 里已挡(视频≤25MB 音频≤15MB, 超限直接弹错),
    // 这里只做数量上限与去重; 音频不能单独用(须搭配图或视频)的校验在提交时做。
    function h3Size(n) {
      n = Number(n) || 0;
      if (!n) return '';
      if (n >= 1048576) return (n / 1048576).toFixed(1) + 'MB';
      return Math.max(1, Math.round(n / 1024)) + 'KB';
    }
    async function h3PickMedia(kind) {
      const f = h3CurForm();
      const list = kind === 'video' ? f.refVideos : f.refAudios;
      // 无限量视频专区: 上游只收 1 段参考视频 / 1 段参考音频
      // 视频专区-排队多: 参考视频≤1 / 参考音频≤3
      let max = 3;
      if (state.page === 'ai_xcdh') max = 1;
      else if (state.page === 'ai_agnes') max = (kind === 'video') ? 1 : 3;
      // 2026-12-20: 云端模型族按上游目录上限(2.5/2.6 视频≤5 音频≤5, HappyWan ≤10/≤10;
      // PixVerse V7 上游不收参考视频 → 视频上限 0, 音频≤5)
      else if (state.page === 'ai_h3s25' || state.page === 'ai_h3s26') max = 5;
      else if (state.page === 'ai_happywan') max = 10;
      else if (state.page === 'ai_pixverse') max = (kind === 'video') ? 0 : 5;
      const cname = kind === 'video' ? '参考视频' : '参考音频';
      if (list.length >= max) return toast(cname + '最多 ' + max + ' 段', 'warn');
      const r = await callApi('pick_h3_media', kind);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;
      for (const it of items) {
        if (list.length >= max) { toast(cname + '最多 ' + max + ' 段, 多余的未添加', 'warn'); break; }
        if (list.some(x => x.path === it.path)) continue;          // 同一文件不重复加
        list.push({ path: it.path, name: it.name || it.path.split(/[\\/]/).pop(), size: it.size || 0 });
      }
    }
    function h3RemoveMedia(kind, i) {
      const f = h3CurForm();
      (kind === 'video' ? f.refVideos : f.refAudios).splice(i, 1);
      promptRefsRenumber(kind, i);      // 删素材后 @视频N/@音频N 自动重排
    }
    function h3CurForm() {
      // 云端Seedance 2.5 也有参考视频/音频面板(同 H3), 素材操作落到各自的表单
      if (state.page === 'ai_h3s25') return state.typeForms.ai_h3s25;
      // 2026-12-20: 新增 3 个云端模型页(素材操作落到各自的表单)
      if (state.page === 'ai_h3s26') return state.typeForms.ai_h3s26;
      if (state.page === 'ai_happywan') return state.typeForms.ai_happywan;
      if (state.page === 'ai_pixverse') return state.typeForms.ai_pixverse;
      if (state.page === 'ai_xcdh') return state.typeForms.ai_xcdh;
      if (state.page === 'ai_agnes') return state.typeForms.ai_agnes;
      return state.typeForms.ai_h3;
    }

    // ── @素材引用(2026-11-26, 移植 test12): 提示词光标处插入 @图片N/@视频N/@音频N ──
    // 光标记忆是关键: 点「@素材」按钮 textarea 必失焦, 部分浏览器失焦后 selectionStart
    // 被重置, 不记忆的话插入会落到文本末尾(test12 同款踩坑)。插入后光标落在 token 尾部。
    // 2026-12-02: 覆盖面扩到 豆包图片/AI绘图(仅图生图模式 —— 文生图没有参考图位,
    // 编号无处可指), 统一由「引入素材」浮层承载(见下方 引入素材 段)。
    function promptRefPageOn() {
      const p = state.page;
      if (p === 'video') return state.scr.mode === 'video';
      if (p === 'ai_xcdh') return !scrPanelOn.value;
      if (p === 'image' || p === 'ai_image') return state.typeForms[p].mode === 'i2i';
      return p === 'ai_h3' || p === 'ai_h3s' || p === 'ai_h3s25' || p === 'ai_h3s26'
        || p === 'ai_happywan' || p === 'ai_pixverse' || p === 'ai_xcdh' || p === 'ai_agnes'
        || p === 'ai_db_guest';
    }
    function promptCaretSave() {
      const ta = document.getElementById('promptTa') || document.getElementById('rbPromptTa');
      if (ta) { state.promptCaret.s = ta.selectionStart; state.promptCaret.e = ta.selectionEnd; }
    }
    // 删素材后重排(test12 dropAssetRef 同款): 被删素材的引用直接移除, 其后编号全部 -1;
    // (?![0-9]) 负向断言防 @图片1 误伤 @图片12。ai_image 等无 @引用的页内部自跳过。
    // 被删那一项连同**后面一个空格**一起去掉 —— 否则「@图片1 @图片2」删掉第一个
    // 会剩下两个连续空格, 这段是要原样发给模型的。
    function promptRefsRenumber(kind, removedIdx) {
      if (!promptRefPageOn()) return;
      const page = state.page;
      const f = state.typeForms[page];
      const n = removedIdx + 1;
      // 素材编号统一 @图片N/@视频N/@音频N(全软件一个写法, 原样发给上游)
      const word = ASSET_KIND_CN[kind];
      f.prompt = String(f.prompt || '').replace(
        new RegExp('@' + word + n + '(?![0-9]) ?'), '');
      f.prompt = f.prompt.replace(
        new RegExp('@' + word + '(\\d+)', 'g'), (m, num) => {
        const v = parseInt(num, 10);
        return v > n ? ('@' + word + (v - 1)) : m;
      });
    }
    // 提交校验(test12 是服务端 422 拒收, 这里客户端等价): 引用了不存在编号直接阻断,
    // 普通「视频」「音频」文字说明不按编号强制校验
    function promptRefValidate(prompt, counts, page) {
      const cn = { image: '张参考图', video: '段参考视频', audio: '段参考音频' };
      const s = String(prompt || '');
      for (const k of Object.keys(cn)) {
        if (counts[k] == null) continue;
        const word = ASSET_KIND_CN[k];
        const re = new RegExp('@' + word + '(\\d+)(?![0-9])', 'g');
        let m;
        while ((m = re.exec(s))) {
          const v = parseInt(m[1], 10);
          const label = '@' + word + m[1];
          if (v < 1 || v > counts[k]) return label + ' 不存在(当前 ' + counts[k] + ' ' + cn[k] + ')';
        }
      }
      return '';
    }

    // ══════════════════════════════════════════════════════════════════
    // 引入素材(2026-12-02): test12「引入素材 @」+ 本机剧本资产库(al_list)
    // ══════════════════════════════════════════════════════════════════
    // 一个浮层, 三个来源:
    //   本次素材 —— 当前这一栏已挂的参考图/视频/音频, 点一下插 @图片N/@视频N/@音频N
    //   素材库   —— 本机剧本资产库(跨作品复用), 点一下「挂上去 + 插编号」
    //   本地文件 —— 选本地图, 挂上去 + 插编号(一步到位, 不用先加参考图再点 @)
    // 各栏语义不同(表单类插编号 / 画布加角色卡 / 分镜用 @资产名), 由 ctx 适配层收口。
    const ASSET_KIND_CN = { image: '图片', video: '视频', audio: '音频', char: '角色' };

    // 表单类栏位(豆包视频/豆包图片/H3/云端Seedance/AI绘图):
    // 提示词在 typeForms[page].prompt, 参考图在 refImages(视频/音频参考只 H3 与 2.5 有)
    function assetCtxForm(page) {
      const f = state.typeForms[page];
      if (!f) return null;
      const ta = document.getElementById(page === 'ai_image' ? 'aiImgPromptTa' : 'promptTa');
        const media = page === 'ai_h3' || page === 'ai_h3s25' || page === 'ai_h3s26'
          || page === 'ai_happywan' || page === 'ai_xcdh' || page === 'ai_agnes';
        // 各页参考图上限不一样(H3 8 / 排队多 5 / 视频专区跟档位走 / 云端模型族按上游目录 / 其它 9)
        // —— 跟 refMax() 同口径, 不然这里能加到 9 张, 提交时又被上限拦下, 白忙活
        const maxRef = (page === 'ai_h3') ? 8
          : (page === 'ai_agnes') ? 5
          : (page === 'ai_xcdh') ? (xcdhMaxImg.value || 7)
          : (page === 'ai_h3s25' || page === 'ai_h3s26') ? 10
          : (page === 'ai_happywan') ? 50
          : (page === 'ai_pixverse') ? 30 : 9;
      return {
        kind: 'form', page, ta,
        get: () => f.prompt || '',
        set: (v) => { f.prompt = v; },
        list: () => {
          const out = [];
          (f.refImages || []).forEach((it, i) => out.push({
            kind: 'image', i, name: it.name || '', path: it.path, thumb: it.url || '' }));
          if (media) {
            (f.refVideos || []).forEach((it, i) => out.push({
              kind: 'video', i, name: it.name || '', path: it.path, thumb: '' }));
            (f.refAudios || []).forEach((it, i) => out.push({
              kind: 'audio', i, name: it.name || '', path: it.path, thumb: '' }));
          }
          return out;
        },
        add: async (m) => {
          if ((f.refImages || []).length >= maxRef)
            return { ok: false, msg: '参考图最多 ' + maxRef + ' 张' };
          if ((f.refImages || []).some(x => x.path === m.path))
            return { ok: false, msg: '这张已经在参考图里了' };
          f.refImages.push({ path: m.path, name: m.name || '', url: '' });
          await loadThumbAt(f.refImages, f.refImages.length - 1);
          return { ok: true, kind: 'image', idx: f.refImages.length - 1 };
        },
        // 素材编号统一 @图片N / @视频N / @音频N(所有菜单一个写法; 发上游前引擎转接口写法)
        tag: (kind, i) => ('@' + ASSET_KIND_CN[kind] + (i + 1)),
        tagExample: '@图片1',
        hint: '编号 = 参考图上传顺序(@图片1 = 第 1 张参考图, @视频1 = 第 1 段参考视频, @音频1 = 第 1 段参考音频)。'
          + '删掉某张后, 提示词里的编号会自动重排。'
          + '也可以直接在提示词里输入 @ 挑素材。',
      };
    }

    // ── RB国内版任务(2026-12-19): 引入素材 + @ 能力 ──
    // 编号用 **MiniMax-H3 标准写法**: <Picture N> / <Video N> / <Audio N>
    // (厂商 tags.json: picture "<Picture {n}>" / video "<Video {n}>" / audio "<Audio {n}>";
    //  "现在的 T8 Ref2VA 工作流认 <Video N> / <Audio N>", 所以默认 true)
    // 其它菜单仍是 @图片N / @视频N / @音频N 那套中文写法, 一律不动。
    const RB_TAG_CN = { image: 'Picture', video: 'Video', audio: 'Audio' };
    const RB_TAG_LABEL = { Picture: '参考图', Video: '参考视频', Audio: '参考音频' };
    function rbAssetTag(kind, i) {
      return '<' + (RB_TAG_CN[kind] || 'Picture') + ' ' + (i + 1) + '>';
    }
    function assetCtxRb() {
      const f = state.rb.form;
      if (!f) return null;
      const ta = document.getElementById('rbPromptTa');
      return {
        kind: 'form', page: state.page, ta,
        get: () => f.prompt || '',
        set: (v) => { f.prompt = v; },
        list: () => {
          const out = [];
          (f.refImages || []).forEach((it, i) => out.push({
            kind: 'image', i, name: it.name || '', path: it.path, thumb: it.url || '' }));
          (f.refVideos || []).forEach((it, i) => out.push({
            kind: 'video', i, name: it.name || '', path: it.path, thumb: '' }));
          (f.refAudios || []).forEach((it, i) => out.push({
            kind: 'audio', i, name: it.name || '', path: it.path, thumb: '' }));
          return out;
        },
        add: async (m) => {
          const path = String((m && m.path) || '');
          if (!path) return { ok: false, msg: '这条素材没有文件' };
          const cap = rbFormMaxImages();
          if (!cap) return { ok: false, msg: '这个档位不需要参考图' };
          if ((f.refImages || []).length >= cap)
            return { ok: false, msg: '参考图最多 ' + cap + ' 张' };
          if ((f.refImages || []).some(x => x.path === path))
            return { ok: false, msg: '这张已经在参考图里了' };
          f.refImages.push({ path, name: (m && m.name) || '', url: '' });
          await loadThumbAt(f.refImages, f.refImages.length - 1);
          return { ok: true, kind: 'image', idx: f.refImages.length - 1 };
        },
        tag: (kind, i) => rbAssetTag(kind, i),
        tagExample: '<Picture 1>',
        hint: 'RB 国内版走 RunningHub 的 H3 工作流, 只认 MiniMax-H3 标准写法: '
          + '<Picture 1> = 第 1 张参考图, <Video 1> = 第 1 段参考视频, <Audio 1> = 第 1 段参考音频。'
          + '删掉某张后, 提示词里的编号会自动重排。也可以直接在提示词里输入 @ 挑素材。',
      };
    }
    // 无限画布的一镜: @图片N 由服务端统一编号(角色图在前、镜头图在后, 全片/逐镜两套),
    // 所以画布不给用户手写编号 —— 「引入素材」= 加成角色卡, 发起时服务端自动写成
    // 「(名字 @图片N)」; 无名的本地文件走本镜参考图(服务端写进【参考素材】清单)。
    function assetCtxCanvas(node) {
      const cv = state.cv;
      if (!node || !cv) return null;
      return {
        kind: 'canvas', node, ta: cvTaMap[node.id] || null,
        get: () => node.prompt || '',
        set: (v) => { node.prompt = v; },
        list: () => (cv.chars || []).map((c, i) => ({
          kind: 'char', i, name: c.name || ('角色' + (i + 1)),
          path: c.img || '', thumb: c.img || '', on: !!c.img })).filter(x => x.on),
        add: async (m) => {
          if (!m.path) return { ok: false, msg: '这条素材没有图片' };
          const up = await callApi('canvas_upload_image', m.path);
          if (!up.ok) return { ok: false, msg: up.msg || '图片上传失败' };
          const url = (up.data && up.data.url) || '';
          if (!url) return { ok: false, msg: '图片上传失败' };
          // 素材库条目(有名字) → 加成角色卡: 服务端统一编号成「(名字 @图片N)」;
          // 本地无名文件 → 挂成本镜参考图(服务端写进【参考素材】清单)
          if (m.asChar) {
            if ((cv.chars || []).length >= 8) return { ok: false, msg: '最多 8 张角色卡' };
            const c = {
              id: ('c' + Date.now().toString(36) + Math.floor(Math.random() * 999)).slice(0, 32),
              type: 'char', name: m.name, desc: m.desc || '', img: url,
            };
            cv.chars.push(c);
            // 新角色默认每一镜都上镜(跟画布里手动加角色卡同口径)
            cv.nodes.forEach(n => { if (Array.isArray(n.characters)) n.characters.push(c.id); });
            cvPush(true, '加角色卡'); cvMarkDirty();
            return { ok: true, kind: 'char', idx: cv.chars.length - 1 };
          }
          if ((node.images || []).length >= cvMaxImgs())
            return { ok: false, msg: '每镜最多 ' + cvMaxImgs() + ' 张参考图' };
          node.images.push(url);
          cvPush(true, '加参考图'); cvMarkDirty();
          return { ok: true, kind: 'image', idx: node.images.length - 1 };
        },
        tag: (kind, i) => (kind === 'char' ? ((cv.chars || [])[i] || {}).name || '' : ''),
        tagExample: '@角色名',
        hint: '画布的 @图片N 由服务端统一编号(角色图在前), 不用手写 —— 点角色名插进提示词, '
          + '发起时自动变成「(名字 @图片N)」; 无名图片挂成本镜参考图。',
      };
    }

    // 剧本分镜的一镜: 按**名字**引用作品资产(@名字), 不是编号 —— 服务端 expand_refs
    // 会把 @名字 展开成「名字(视觉描述)」并把资产图挂进参考图; 作品资产从
    // 「从素材库导入」进, 所以这一栏不接剧本资产库(候选只列作品资产)。
    function assetCtxSb() {
      const sb = state.sb;
      if (!sb || !sb.sDlg) return null;
      const fld = sb.sRefField === 'description' ? 'description' : 'visual_prompt';
      const ta = document.querySelector('.modal textarea[data-sbfield="' + fld + '"]');
      return {
        kind: 'sb', ta, noLib: true,
        get: () => sb.sForm[fld] || '',
        set: (v) => { sb.sForm[fld] = v; },
        list: () => (sb.assets || []).map((a, i) => ({
          kind: 'asset', i, name: a.name || '', path: a.image_path || '',
          thumb: (a.image_path && sb.thumbs[a.image_path]) || '' })),
        add: async () => ({ ok: false, msg: '新素材请先用「从素材库导入」进本作品' }),
        tag: (kind, i) => '@' + (((sb.assets || [])[i] || {}).name || ''),
        tagExample: '@名字',
        hint: '分镜里按名字引用作品资产(@名字): 发起视频时自动展开成视觉描述, 并把资产图挂进参考图。'
          + '新素材先点「从素材库导入」进本作品。',
      };
    }

    // 提示词里的 @图片N 按"实际保留下来的编号"重排(丢掉的引用直接删掉)。
    // 与引擎侧 runner.renumber_at_images 同口径 —— 少带一张图, 编号就必须跟着走,
    // 否则模型拿着 @图片2 去指第 3 张图。keep = 保留的编号(1-based 升序)。
    function renumberAtImages(prompt, keep) {
      const s = String(prompt || '');
      if (!s) return s;
      const pos = {};
      (keep || []).forEach((n, i) => { pos[n] = i + 1; });
      return s.replace(/@图片(\d+)(?![0-9])( ?)/g, (m, num, sp) => {
        const n = parseInt(num, 10);
        return pos[n] ? '@图片' + pos[n] + sp : '';
      });
    }
    // 打开浮层: 记住光标(点按钮会失焦, 部分浏览器失焦后 selectionStart 被重置)
    function assetOpen(ctx, ev) {
      if (!ctx) return;
      const ap = state.assetPick;
      ap.ctx = ctx;
      ap.open = true;
      ap.tab = 'cur';
      ap.at = null;         // 按钮进来 = 浏览模式(三个来源 tab); 输入 @ 进来 = 候选模式
      ap.keep = true;   // 本次 mousedown 是"打开"动作, 别被下面的"点外面收起"误关
      setTimeout(function () { ap.keep = false; }, 0);   // 兜底: 没被那次 mousedown 消费掉也会清
      const ta = ctx.ta;
      if (ta && typeof ta.selectionStart === 'number') {
        state.assetCaret.s = ta.selectionStart;
        state.assetCaret.e = ta.selectionEnd;
      }
      const el = ev && ev.currentTarget;
      if (el && el.getBoundingClientRect) {
        const r = el.getBoundingClientRect();
        const w = 400, h = 430;
        ap.x = Math.max(8, Math.min(r.left, window.innerWidth - w - 12));
        ap.y = r.bottom + 6 + h > window.innerHeight
          ? Math.max(8, r.top - h - 6) : r.bottom + 6;
      }
      if (ap.tab === 'lib' || !ap.libRows.length) assetLibLoad();
    }
    function assetClose() {
      state.assetPick.open = false;
      state.assetPick.busy = false;
      state.assetPick.at = null;
      state.assetPick.hi = 0;
    }
    // ── 输入 @ → 弹候选(test12 workbench.js atMaybe/atDetect 同款) ──
    // 光标前有「@xxx」就弹; 手写「@图片1」这种编号时不弹(别挡着人家打字)。
    function assetAtDetect(ta) {
      if (!ta || typeof ta.selectionStart !== 'number') return null;
      const pos = ta.selectionStart;
      const s = String(ta.value || '').slice(0, pos);
      const m = s.match(/@([^\s@]{0,20})$/);
      if (!m) return null;
      const at = pos - m[0].length;
      // @ 前面不能紧挨字母/数字/下划线 —— 那是邮箱或 @账号, 不是在挑素材
      if (at > 0 && /[A-Za-z0-9_]/.test(s.charAt(at - 1))) return null;
      return { from: at, to: pos, kw: m[1] };
    }
    function assetAtMaybe(ctx, ta) {
      const ap = state.assetPick;
      const hit = assetAtDetect(ta);
      if (!hit) { if (ap.open && ap.at) assetClose(); return; }
      if (/^(图片|视频|音频)\d/.test(hit.kw)) { if (ap.open && ap.at) assetClose(); return; }
      const changed = !ap.at || ap.at.kw !== hit.kw;
      ap.ctx = ctx;
      ap.at = hit;
      ap.kw = hit.kw;
      if (changed) ap.hi = 0;
      ap.open = true;
      // ⚠ 这里不能置 keep: 打字不是 mousedown, 置了会让"点外面收起"被吞掉一次
      //   (输完 @ 再点一下别处, 浮层不消失, 要点第二下)
      assetPlace(ta);
      if (!ap.libRows.length) assetLibLoad();
    }
    // 浮层贴着输入框摆(候选模式用)
    function assetPlace(el) {
      const ap = state.assetPick;
      if (!el || !el.getBoundingClientRect) return;
      const r = el.getBoundingClientRect();
      const w = 400, h = 430;
      ap.x = Math.max(8, Math.min(r.left, window.innerWidth - w - 12));
      ap.y = r.bottom + 6 + h > window.innerHeight
        ? Math.max(8, r.top - h - 6) : r.bottom + 6;
    }
    // 候选模式列表 = 本次已挂素材 + 素材库, 按关键词过滤(输 @林 找「林烟然」)
    function assetAtItems(ctx) {
      const ap = state.assetPick;
      const kw = (ap.kw || '').trim().toLowerCase();
      const out = [];
      const cur = ctx ? (ctx.list() || []) : [];
      // 已经挂在这一栏的素材, 素材库那条就不重复列了(不然点它只会报"已经在参考图里了")
      const usedPath = {}, usedName = {};
      cur.forEach(it => {
        if (it.path) usedPath[it.path] = 1;
        if (it.name) usedName[it.name] = 1;
      });
      cur.forEach(it => {
        const tag = ctx.tag(it.kind, it.i);
        const name = it.name || '';
        if (kw && (tag + ' ' + name).toLowerCase().indexOf(kw) < 0) return;
        out.push({ key: 'c' + it.kind + it.i, src: 'cur', kind: it.kind, i: it.i,
          tag, name, thumb: it.thumb || '' });
      });
      if (ctx && ctx.noLib) return out;   // 分镜那栏只认作品资产, 不列角色场景道具
      (ap.libRows || []).forEach(a => {
        const name = a.name || '';
        const blob = ((a.name || '') + ' ' + (a.description || '') + ' ' + (a.visual_prompt || '')).toLowerCase();
        if (kw && blob.indexOf(kw) < 0) return;
        if (a.image_path && usedPath[a.image_path]) return;
        if (name && usedName[name]) return;
        // 缩略图在 assetLibLoad() 里已经预热过, 这里不再调 sbThumb ——
        // 模板渲染期间改响应式状态会触发 Vue 的渲染期写告警
        out.push({ key: 'l' + a.id, src: 'lib', a, tag: '@' + (name || '未命名'),
          name: a.visual_prompt || a.description || '暂无描述',
          thumb: (state.sb.thumbs || {})[a.image_path] || '' });
      });
      return out;
    }
    // 候选里选中一条: 把「@关键词」整段换成 @编号(素材库条目顺带挂上)
    async function assetPickAt(it) {
      const ap = state.assetPick, ctx = ap.ctx;
      if (!ctx || !it) return;
      if (ap.busy) return;            // 连点两下别挂两次
      const at = ap.at;
      if (it.src === 'lib') {
        const a = it.a;
        if (!a.image_path) return toast('这条素材没有图片, 先给它选一张', 'warn');
        let r = null;
        ap.busy = true;
        try {
          r = await ctx.add({ path: a.image_path, name: a.name || '', asChar: true,
                              desc: a.visual_prompt || a.description || '' });
        } catch (e) {
          r = { ok: false, msg: '挂载失败: ' + (e && e.message ? e.message : e) };
        } finally { ap.busy = false; }
        if (!r || !r.ok) return toast((r && r.msg) || '挂载失败', 'error');
        const tag = ctx.tag(r.kind, r.idx);
        assetClose();
        if (tag) assetInsert(ctx, tag, at);
        toast('已引入素材「' + (a.name || '未命名') + '」', 'success');
        return;
      }
      assetClose();
      assetInsert(ctx, it.tag, at);
    }
    // ↑↓ 移动高亮
    function assetMoveHi(d) {
      const ap = state.assetPick;
      const n = assetAtItems(ap.ctx).length;
      if (!n) return;
      ap.hi = (ap.hi + d + n) % n;
      Vue.nextTick(() => {
        const el = document.querySelector('.asset-pop .asset-item.hi');
        if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' });
      });
    }
    // 在 ctx 的提示词光标处插入 token(走模型写回, Vue v-model 同步)
    // range 给了就整段替换(候选模式: 把「@关键词」换成 @编号)
    // 前后补空格(test12 workbench 的 sepPrev/sepNext 同款): 紧挨空白/标点就不补,
    // 所以出来是「雨夜街头 @图片1 霓虹」而不是「雨夜街头@图片1霓虹」。
    const ASSET_NO_SPACE_BEFORE = /[\s　，,。!;；:：?？、)\]}）】》」』"'’”]$/;
    const ASSET_NO_SPACE_AFTER = /^[\s　，,。!;；:：?？、([{（【《「『"'‘“]/;
    function assetInsert(ctx, tag, range) {
      if (!ctx || !tag) return;
      const cur = String(ctx.get() || '');
      const ta = ctx.ta;
      let from, to;
      if (range && range.from != null) {
        from = Math.max(0, Math.min(range.from, cur.length));
        to = Math.max(from, Math.min(range.to, cur.length));
      } else {
        to = cur.length;
        if (ta && document.activeElement === ta && typeof ta.selectionStart === 'number') {
          to = Math.min(ta.selectionStart, cur.length);
        } else if (state.assetCaret.s != null) {
          to = Math.min(state.assetCaret.s, cur.length);
        }
        from = to;
      }
      const before = cur.slice(0, from);
      const after = cur.slice(to);
      const glue = before && !ASSET_NO_SPACE_BEFORE.test(before) ? ' ' : '';
      const sepNext = ASSET_NO_SPACE_AFTER.test(after) ? '' : ' ';
      const ins = glue + tag + sepNext;
      ctx.set(cur.slice(0, from) + ins + cur.slice(to));
      const np = from + ins.length;
      state.assetCaret.s = state.assetCaret.e = np;
      Vue.nextTick(() => {
        if (!ta) return;
        try { ta.focus(); ta.setSelectionRange(np, np); } catch (e) { /* ignore */ }
      });
    }
    // 浮层「本次素材」列表(带 @编号标签)
    function assetItems(ctx) {
      if (!ctx) return [];
      return (ctx.list() || []).map(it => ({
        kind: it.kind, i: it.i, name: it.name || '', thumb: it.thumb || '',
        tag: ctx.tag(it.kind, it.i),
      }));
    }
    // 素材库(本机全局, 跨作品复用) —— 缩略图复用 sb.thumbs 缓存
    async function assetLibLoad() {
      const ap = state.assetPick;
      ap.libLoading = true;
      let r = null;
      try { r = await callApi('al_list', ap.libKind || '', ap.libSearch || ''); }
      finally { ap.libLoading = false; }
      if (!r || !r.ok) return toast((r && r.msg) || '素材库读取失败', 'error');
      ap.libRows = (r.data && r.data.list) || [];
      ap.libRows.forEach(a => { if (a.image_path) sbThumb(a.image_path); });
    }
    function assetLibFiltered() {
      const kw = (state.assetPick.libSearch || '').trim().toLowerCase();
      const rows = state.assetPick.libRows || [];
      if (!kw) return rows;
      return rows.filter(a => ((a.name || '') + ' ' + (a.description || '')
        + ' ' + (a.visual_prompt || '')).toLowerCase().includes(kw));
    }
    // 点已挂素材 → 只插编号(不重复挂)
    function assetPickCur(it) {
      const ctx = state.assetPick.ctx;
      if (!ctx || !it.tag) return;
      assetClose();
      assetInsert(ctx, it.tag);
    }
    // 点素材库条目 → 挂上去 + 插编号(一步到位)
    async function assetPickLib(a) {
      const ap = state.assetPick, ctx = ap.ctx;
      if (!ctx) return;
      if (!a.image_path) return toast('这条素材没有图片, 先给它选一张', 'warn');
      ap.busy = true;
      const r = await ctx.add({
        path: a.image_path, name: a.name || '', asChar: true,
        desc: a.visual_prompt || a.description || '',
      });
      ap.busy = false;
      if (!r.ok) return toast(r.msg || '挂载失败', 'error');
      assetClose();
      const tag = ctx.tag(r.kind, r.idx);
      if (tag) assetInsert(ctx, tag);
      toast('已引入素材「' + (a.name || '未命名') + '」', 'success');
    }
    // 本地选文件 → 挂上去 + 插编号(选了几张就插几个编号)
    async function assetPickLocal() {
      const ap = state.assetPick, ctx = ap.ctx;
      if (!ctx) return;
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;
      const tags = [];
      let n = 0;
      ap.busy = true;
      try {
        for (const it of items) {
          let res = null;
          try { res = await ctx.add({ path: it.path, name: it.name || '' }); }
          catch (e) { res = { ok: false, msg: '挂载失败' }; }
          if (!res || !res.ok) { toast((res && res.msg) || '挂载失败', 'warn'); continue; }
          n++;
          const t = ctx.tag(res.kind, res.idx);
          if (t) tags.push(t);
        }
      } finally { ap.busy = false; }
      if (!n) return;
      assetClose();
      // 一次插一个: 插完等一拍(nextTick)让 DOM 光标跟上, 否则第二个会插到同一个位置
      for (const t of tags) {
        assetInsert(ctx, t);
        await Vue.nextTick();
      }
      toast('已引入 ' + n + ' 个素材', 'success');
    }
    // 点浮层外面收起
    document.addEventListener('mousedown', (e) => {
      const ap = state.assetPick;
      if (!ap.open) return;
      if (ap.keep) { ap.keep = false; return; }   // 刚被"打开"按钮/打字触发的那一次
      if (e.target.closest && e.target.closest('.asset-pop')) return;
      assetClose();
    });
    // 输入 @ → 弹候选(全局监听: 提示词框用 data-asset-* 标出自己的归属栏)
    function assetCtxOf(el) {
      if (!el || !el.dataset) return null;
      const d = el.dataset;
      if (d.assetForm) {
        const p = d.assetForm === '1' ? state.page : d.assetForm;
        if (p !== state.page || !promptRefPageOn()) return null;
        return assetCtxForm(p);
      }
      if (d.assetRb) {
        // RB国内版任务: 编号用 MiniMax-H3 标准写法(<Picture 1>), 不走 typeForms 那套
        if (!isRbFormPage()) return null;
        return assetCtxRb();
      }
      if (d.assetCanvas) {
        if (state.page !== 'canvas') return null;
        const n = (state.cv.nodes || []).find(x => x.id === d.assetCanvas);
        return n ? assetCtxCanvas(n) : null;
      }
      if (d.assetSb) {
        if (state.page !== 'sb') return null;
        return assetCtxSb();
      }
      return null;
    }
    document.addEventListener('input', (e) => {
      const el = e.target;
      if (!el || el.tagName !== 'TEXTAREA') return;
      const ctx = assetCtxOf(el);
      if (!ctx) return;
      assetAtMaybe(ctx, el);
    });
    // 候选模式的键盘操作(↑↓ 选 / Enter 选中 / Esc 关掉)
    document.addEventListener('keydown', (e) => {
      const ap = state.assetPick;
      if (!ap.open || !ap.at) return;
      if (e.key === 'Escape') { e.preventDefault(); assetClose(); return; }
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        assetMoveHi(e.key === 'ArrowDown' ? 1 : -1);
        return;
      }
      if (e.key === 'Enter') {
        const items = assetAtItems(ap.ctx);
        if (!items.length) return;
        e.preventDefault();
        assetPickAt(items[ap.hi] || items[0]);
      }
    });

    // 2026-11-02(AI数字人): 人像图/音频单选(独立于参考图选择器, 口径不同)
    async function pickDhAsset(kind) {
      const f = state.typeForms.ai_dh;
      const r = await callApi('pick_dh_asset', kind);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = r.data && r.data.item;
      if (!it) return;                       // 用户取消
      if (kind === 'image') {
        f.image = { path: it.path, name: it.name || it.path.split(/[\\/]/).pop(), url: '' };
        const tr = await callApi('read_image_dataurl', it.path);
        if (tr.ok && tr.data && tr.data.url && f.image && f.image.path === it.path) f.image.url = tr.data.url;
      } else {
        f.sound = { path: it.path, name: it.name || it.path.split(/[\\/]/).pop() };
      }
    }
    function removeDhAsset(kind) {
      if (kind === 'image') state.typeForms.ai_dh.image = null;
      else state.typeForms.ai_dh.sound = null;
    }

    // ═══════════ 剧本模式(2026-11-18, 移植 test10): 自动剧本 + 剧本模式 ═══════════
    // 后端编排: script_orch.py(拆剧/角色归纳/定妆照/逐集生成状态机, 队列终态回调推进);
    // 这里只做表单校验 + js_api 调用 + script_event 呈现, 3s 轮询兜底推送丢失。
    const SCR_NAME_FALLBACK = (id) => {
      const hit = state.scr.list.find(x => x.id === id);
      return hit ? (hit.title || ('剧本 #' + id)) : ('剧本 #' + id);
    };
    // 脚本状态文案/徽章(与 test10 scrStatusText 同口径)
    function scrScriptStatus(sc) {
      const s = (sc && sc.status) || 'draft';
      const map = {
        draft: { cls: 'warn', txt: sc && sc.source === 'auto' ? '待拆剧' : '草稿' },
        splitting: { cls: 'run', txt: '拆剧中' },
        ready: { cls: 'ok', txt: '已就绪' },
        split_failed: { cls: 'bad', txt: '拆剧失败' },
      };
      return map[s] || { cls: 'run', txt: s };
    }
    function scrEpStatus(st) {
      const map = {
        pending: { cls: 'warn', txt: '待生成' },
        submitted: { cls: 'run', txt: '生成中' },
        done: { cls: 'ok', txt: '完成' },
        failed: { cls: 'bad', txt: '失败' },
      };
      return map[st] || { cls: 'run', txt: st };
    }
    function scrImgStatus(c) {
      const map = {
        text: { cls: 'warn', txt: '文字出场' },
        pending: { cls: 'warn', txt: '待出图' },
        queued: { cls: 'run', txt: '出图中' },
        done: { cls: 'ok', txt: '已出图' },
        failed: { cls: 'bad', txt: '出图失败' },
      };
      return map[(c && c.img_status) || ''] || { cls: 'run', txt: '-' };
    }
    function scrCsText(cs) {
      const s = (cs && cs.status) || '';
      if (s === 'extracting') return '角色归纳中';
      if (s === 'ready') return '定妆照出图中';
      if (s === 'done') return '定妆照完成';
      return '未归纳';
    }
    // 集数进度摘要("12/30 集完成", 列表行与详情头共用; counts 由 script_list/script_detail 带出)
    function scrEpSummary(sc) {
      const c = (sc && sc.counts) || {};
      if (!c.total) return '';
      return (c.done || 0) + '/' + c.total + ' 集完成';
    }
    // 待提交集数 = 待生成 + 失败(生成中/已完成的跳过) —— 详情头「批量提交」按钮用
    const scrTodoCount = computed(() => {
      const c = ((state.scr.detail && state.scr.detail.counts) || {});
      return (c.pending || 0) + (c.failed || 0);
    });
    // 三模式切换: video=视频模式(现状, 默认) / auto=自动剧本 / manual=剧本模式
    // 2026-12-09: 视频专区(ai_xcdh)也有这三个模式 —— 页面上用 scrMode 读写,
    // 豆包视频用 scr.mode, 视频专区用 xcdhMode, 两边互不干扰(剧本数据共用)。
    const scrMode = computed({
      get: () => (state.page === 'ai_xcdh' ? state.xcdhMode
                : (state.page === 'ai_db_guest' ? state.dbgMode
                : (isRbVideoPage() ? state.rbMode : state.scr.mode))),
      set: (v) => {
        if (state.page === 'ai_xcdh') state.xcdhMode = v;
        else if (state.page === 'ai_db_guest') state.dbgMode = v;
        else if (isRbVideoPage()) state.rbMode = v;
        else state.scr.mode = v;
      },
    });
    // 剧本面板是否显示(视频专区/豆包视频/RB任务-视频, 模式≠视频模式时显示)
    const scrPanelOn = computed(() =>
      (state.page === 'video' || state.page === 'ai_xcdh' || state.page === 'ai_db_guest'
        || isRbVideoPage())
      && scrMode.value !== 'video');
    function scrSwitchMode(m) {
      if (scrMode.value === m) return;
      scrMode.value = m;
      state.scr.detailId = 0;   // 切模式退出详情(test10 同款: 切 tab 同时退出详情/拼接)
      state.scr.expandEp = 0;
      if (m !== 'video') {
        // 2026-12-09(用户要求): 点「自动剧本/剧本模式」就提示绑豆包号(拆剧要豆包对话)
        scrNeedDoubao();
        scrList(true);
      }
    }
    const scrModeHint = computed(() => {
      // 2026-12-10(视频专区-豆包): 拆剧/角色归纳/定妆照仍走原来的豆包对话与图片专区,
      // 只有"逐集生成"换成豆包VIP通道 —— 逐集视频不占豆包账号额度。
      const _tail = (state.page === 'ai_db_guest')
        ? '逐集生成走豆包VIP通道(不占豆包账号额度, 固定 720P, 提交间隔 ≥5 秒)。'
        : '';
      if (scrMode.value === 'auto') {
        return '当前:自动剧本模式 —— 整部剧本粘贴进来, 豆包拆成 15 秒一集 → 角色定妆 → 逐集生成(自动带前情回顾)。' + _tail;
      }
      if (scrMode.value === 'manual') {
        return '当前:剧本模式 —— 先建剧名, 进详情自己逐集添加画面描述(集号自动排), 再逐集生成(自动带前情回顾)。' + _tail;
      }
      return '';
    });
    // 拆剧/角色归纳进行中 → 全屏 loading 遮罩(2026-12-08 用户反馈: 点了没反馈像卡死)。
    // 状态由后端 script_detail 驱动, 拆剧完成自动切换成角色归纳, 都结束自动消失;
    // 长时间等待可点「后台运行」收起遮罩, 下次发起操作自动复位。
    const scrOverlay = computed(() => {
      const scr = state.scr;
      if (scr.overlayHide || !scr.detail) return null;
      const st = String((scr.detail.script || {}).status || '');
      const cs = String((scr.detail.char_sheet || {}).status || '');
      if (st === 'splitting') {
        return { key: 'split', need: 0, total: 0, title: '豆包正在拆剧…',
          sub: '正在把剧本拆成 15 秒一集的分集分镜(集数多时需几分钟), 完成后自动进入角色归纳, 不需要重复点击。' };
      }
      if (cs === 'extracting') {
        return { key: 'char', need: 0, total: 0, title: '豆包正在归纳角色…',
          sub: '正在从剧本里归纳主要角色与固定形象, 完成后自动按预算逐张出定妆照。' };
      }
      return null;
    });
    function scrOverlayBack() {
      if (scrOverlay.value) {
        state.scr.overlayHide = true;
        toast('已转后台运行, 可在剧本列表查看进度', 'info');
      }
    }
    // 豆包改写成片级/润色 进行中 → 全屏 loading 遮罩(2026-12-09 用户反馈: 点了没反馈像卡死)
    // 转后台运行后收起遮罩, 任务照跑, 跑完照样自动填回提示词框。
    const xcdhOptOverlay = computed(() => {
      if (state.xcdhOptOverlayHide) return null;
      if (state.rb.polishTaskId) {
        return { key: 'polish', title: '豆包正在润色提示词…',
          sub: '润色是在不改你原意的前提下把画面写细(外貌/动作/环境/光线/音景), 完成后自动填回提示词框。' };
      }
      if (state.rb.optTaskId) {
        return { key: 'opt', title: '豆包正在优化提示词…',
          sub: '优化是把你的画面描述改写成 H3 六段式写法, 完成后自动填回提示词框, 不用重复点击。' };
      }
      if (state.xcdhPolishTaskId) {
        return { key: 'polish', title: '豆包正在润色提示词…',
          sub: '润色是在不改你原意的前提下把画面写细(外貌/动作/环境/光线/音景), 完成后自动填回提示词框。' };
      }
      if (state.xcdhOptTaskId) {
        return { key: 'opt', title: '豆包正在优化提示词…',
          sub: '优化是把你的画面描述改写成 H3 六段式写法, 完成后自动填回提示词框, 不用重复点击。' };
      }
      return null;
    });
    function xcdhOptOverlayBack() {
      if (xcdhOptOverlay.value) {
        state.xcdhOptOverlayHide = true;
        toast('已转后台运行, 跑完会自动填回提示词框', 'info');
      }
    }
    // 剧本列表(按当前 tab 过滤 source: 自动剧本页只看 auto, 剧本模式页只看 manual)
    const scrRows = computed(() => {
      const src = scrMode.value === 'manual' ? 'manual' : 'auto';
      return state.scr.list.filter(x => (x.source || 'auto') === src);
    });
    async function scrList(loading) {
      const scr = state.scr;
      if (loading) scr.listLoading = true;
      const r = await callApi('script_list');
      if (loading) scr.listLoading = false;
      if (r.ok && r.data && Array.isArray(r.data.data)) scr.list = r.data.data;
      else if (!r.ok) toast(r.msg || '剧本列表读取失败', 'error');
    }
    // 详情页生成设置表单(与 typeForms.video 同构; 台词上屏选项不进剧本 —— 每集画面就是"台词")
    // 清晰度智能继承: 老剧本存量数据没存过 resolution 时, 默认带视频模式当前档位,
    // 用户在视频模式设过 4K 就全局 4K, 不用再来剧本页重复设置
    function scrGenFormOf(g) {
      g = g || {};
      return {
        ratio: g.ratio || '16:9', sound: g.sound || '1',
        lang: g.lang || 'zh', speed: g.speed || 'normal',
        bgm: g.bgm || 'auto', tone: g.tone || '自然',
        sfx: Array.isArray(g.sfx) ? g.sfx : [], soundExtra: g.soundExtra || '',
        subtitle: g.subtitle === 'none' ? 'none' : 'auto',
        subLang: g.subLang || 'zh-CN', subStyle: g.subStyle || 'douyin',
        subExtra: g.subExtra || '', noText: g.noText || '1',
        resolution: g.resolution || (state.typeForms.video && state.typeForms.video.resolution) || '720p',
        // 2026-11-27: 剧本模式也能选引擎(豆包/H3/Seedance 2.0), 之前硬编码豆包
        // 2026-11-30: 追加 云端Seedance 2.5(按秒计费)
        // 2026-12-10: 追加 豆包VIP通道(dbguest, 不占豆包账号额度, 固定 720P)
        // 2026-12-21: 追加 rb(RB 国内版 · RunningHub H3 工作流; 走 RH 账号额度, 不占算力)
        engine: ['doubao', 'dbguest', 'h3', 'h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse', 'rb'].indexOf(String(g.engine || '')) >= 0
          ? g.engine : (state.page === 'ai_db_guest' ? 'dbguest' : (isRbVideoPage() ? 'rb' : 'doubao')),
        // RB 档位(RunningHub H3 工作流); 逐集生成只用视频档
        rb_preset: String(g.rb_preset || 'h3_fast'),
        // 2026-12-22: 平台跟着当前页面走(国内版 rh_cn / 国际版 rh_intl)——
        //   强制用当前页, 别用剧本里存着的旧值(同一剧本在国内/国际页之间切会串台)
        rb_platform: rbFormPlatform(),
      };
    }
    // RB 视频档位(剧本模式逐集生成用; 与 RB 任务页同一份 presets())
    const scrRbPresetOptions = computed(() =>
      (state.rb.canvas.presets || [])
        .filter(p => (p.kind || 'video') === 'video')
        .map(p => ({ value: p.key, label: p.label || p.name })));
    async function scrOpenDetail(id) {
      const scr = state.scr;
      scr.detailLoading = true;
      const r = await callApi('script_detail', id);
      scr.detailLoading = false;
      if (!r.ok) return toast(r.msg || '剧本详情读取失败', 'error');
      scr.detailId = id;
      scr.detail = r.data;
      scr.expandEp = 0;
      scr.overlayHide = false;   // 重新进详情: 在拆剧/归纳中则重新显示遮罩
      scr.genForm = scrGenFormOf(r.data.gen);
      // 剧本模式选 RB 通道时要档位清单(与 RB 任务页同一份 presets())
      if (!(state.rb.canvas.presets || []).length) loadRbPresets();
      // 定妆照缩略图加载(缓存命中不重读; 候选版本一并预载)
      (r.data.char_sheet.characters || []).forEach(c => {
        if (c.path) scrThumb(c.path);
        (c.variants || []).forEach(v => { if (v && v !== c.path) scrThumb(v); });
      });
    }
    function scrCloseDetail() {
      state.scr.detailId = 0;
      state.scr.detail = null;
      state.scr.expandEp = 0;
    }
    // 安静刷新(轮询/推送兜底用): 详情开着刷详情, 否则刷列表; 不转圈不弹错
    async function scrTick() {
      const scr = state.scr;
      if (state.view !== 'work' || (state.page !== 'video' && state.page !== 'ai_xcdh') || document.hidden) return;
      if (scr.detailId && scr.detail) {
        const r = await callApi('script_detail', scr.detailId);
        if (r.ok && scr.detailId === (r.data && r.data.script && r.data.script.id)) {
          scr.detail = r.data;
          if (!scr.genForm) scr.genForm = scrGenFormOf(r.data.gen);
          (r.data.char_sheet.characters || []).forEach(c => {
            if (c.path) scrThumb(c.path);
            (c.variants || []).forEach(v => { if (v && v !== c.path) scrThumb(v); });
          });
        }
      } else if (scrMode.value !== 'video') {
        const r = await callApi('script_list');
        if (r.ok && r.data && Array.isArray(r.data.data)) scr.list = r.data.data;
      }
    }
    // script_event 推送 → 轻提示 + 防抖刷新(300ms 合并生成全集时的连续推送)
    let _scrTickT = null;
    function scrTickSoon() {
      if (_scrTickT) return;
      _scrTickT = setTimeout(() => { _scrTickT = null; scrTick(); }, 300);
    }
    function scrOnEvent(p) {
      p = p || {};
      const nm = SCR_NAME_FALLBACK(p.script_id);
      if (p.kind === 'split_done') toast('「' + nm + '」拆剧完成: 共 ' + (p.episodes || 0) + ' 集' + (p.note ? '(' + p.note + ')' : ''), 'success');
      else if (p.kind === 'split_failed') toast('「' + nm + '」拆剧失败, 进详情查看原因后可重新拆剧', 'error');
      else if (p.kind === 'char_ready') toast('「' + nm + '」角色归纳完成: ' + (p.characters || 0) + ' 个角色, 其中 ' + (p.images || 0) + ' 张出定妆照', 'success');
      else if (p.kind === 'char_settled') toast('「' + nm + '」定妆照全部收尾, 可以逐集生成了', 'success');
      else if (p.kind === 'ep_done') {
        if (state.page !== 'video' && state.page !== 'ai_xcdh') toast('「' + nm + '」第 ' + (p.episode_no || '') + ' 集视频完成', 'success');
      } else if (p.kind === 'ep_failed') {
        toast('「' + nm + '」第 ' + (p.episode_no || '') + ' 集生成失败, 进详情可重试', 'error');
      } else if (p.kind === 'generate_all') {
        if ((p.errors || []).length) toast('「' + nm + '」全集生成入队 ' + (p.queued || 0) + ' 集, ' + (p.errors.length) + ' 集失败', 'warn');
      } else if (p.kind === 'merge_started') {
        toast('「' + nm + '」集数合并已开始, 成片自动落下载目录', 'info');
      } else if (p.kind === 'deleted') {
        if (state.scr.detailId === p.script_id) scrCloseDetail();
        toast('剧本已删除', 'info');
      }
      scrTickSoon();
    }
    // 2026-12-09(用户要求): 剧本流水线要豆包对话拆剧/归纳角色 —— 没有豆包号先拦一下,
    // 免得点了没反应。定妆照走图片专区(不占豆包号)。
    function scrNeedDoubao() {
      if (state.accounts.length) return true;
      toast('请先到「豆包账号」扫码登录豆包账号(自动剧本要用豆包对话拆剧), 登录后再来', 'warn');
      return false;
    }
    async function scrCreateAuto() {
      if (!scrNeedDoubao()) return;
      const f = state.scr.autoForm;
      const txt = (f.scriptText || '').trim();
      if (!txt) return toast('请粘贴整部剧本正文', 'warn');
      if (txt.length > 10000) return toast('剧本正文最长 10000 字(当前 ' + txt.length + ' 字)', 'warn');
      if ((f.bible || '').length > 2000) return toast('人物设定最长 2000 字(当前 ' + (f.bible || '').length + ' 字)', 'warn');
      const fixed = Math.max(0, Math.min(parseInt(f.fixedEpisodes, 10) || 0, 30));
      if (parseInt(f.fixedEpisodes, 10) > 30) return toast('固定集数最多 30 集', 'warn');
      state.scr.busy = true;
      // 建剧即落档位(继承视频模式当前清晰度): 勾了自动逐集生成时, 全集入队只认
      // 存量 options.gen, 不在创建时带上就会被 720p 默认丢掉用户选的高档位
      // 2026-12-10(视频专区-豆包): 建剧时把宿主页面的默认引擎带进去 ——
      // 在豆包VIP页建的剧本, 逐集生成默认走豆包VIP通道(不占账号额度), 不用再手动改
      const _gf = scrGenFormOf();
      const r = await callApi('script_create_auto', (f.title || '').trim(), txt, (f.bible || '').trim(),
        { fixed_episodes: fixed, auto_generate: f.autoGenerate === '1',
          gen: { resolution: _gf.resolution, engine: _gf.engine } });
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '创建失败', 'error');
      toast('剧本已创建, 拆剧已开始(豆包拆剧中, 可关闭本页稍后回来)', 'success');
      f.title = ''; f.scriptText = ''; f.bible = ''; f.fixedEpisodes = 0; f.autoGenerate = '0';
      await scrList(true);
      await scrOpenDetail(r.data.id);
    }
    async function scrCreateManual() {
      const f = state.scr.manualForm;
      if ((f.bible || '').length > 2000) return toast('人物设定最长 2000 字(当前 ' + (f.bible || '').length + ' 字)', 'warn');
      state.scr.busy = true;
      const _gf = scrGenFormOf();
      const r = await callApi('script_create_manual', (f.title || '').trim(), (f.bible || '').trim(),
        { gen: { resolution: _gf.resolution, engine: _gf.engine } });
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '创建失败', 'error');
      toast('剧本已创建, 进详情逐集添加画面描述', 'success');
      f.title = ''; f.bible = '';
      await scrList(true);
      await scrOpenDetail(r.data.id);
    }
    async function scrStartSplit(force) {
      if (!scrNeedDoubao()) return;
      const scr = state.scr;
      if (force) {
        const yes = await askConfirm({ title: '重新拆剧', danger: true,
          message: '会用豆包重新拆一遍剧本, 现有的全部集数(含已生成的视频进度)将被覆盖。确定继续吗?' });
        if (!yes) return;
      }
      scr.busy = true;
      const r = await callApi('script_split', scr.detailId, !!force);
      scr.busy = false;
      if (!r.ok) return toast(r.msg || '拆剧发起失败', 'error');
      scr.overlayHide = false;
      toast('拆剧已开始(豆包对话采集, 30 集+续答可能要几分钟)', 'success');
      scrTickSoon();
    }
    async function scrStartCharSheet() {
      if (!scrNeedDoubao()) return;
      state.scr.busy = true;
      const r = await callApi('script_char_sheet', state.scr.detailId);
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '角色归纳发起失败', 'error');
      state.scr.overlayHide = false;
      toast('角色归纳已开始(豆包对话采集, 之后自动按预算出定妆照)', 'success');
      scrTickSoon();
    }
    async function scrRequeueCharImg(c) {
      if (!c || !c.name) return;
      state.scr.busy = true;
      const r = await callApi('script_char_img_requeue', state.scr.detailId, c.name);
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '重出失败', 'error');
      toast('「' + c.name + '」定妆照重新出图中', 'success');
      scrTickSoon();
    }
    // 多出一张候选(锁定形象不动, 新图进候选条; 上限 CHAR_VARIANTS_MAX 由服务端守)
    async function scrCharVariant(c) {
      if (!c || !c.name) return;
      state.scr.busy = true;
      const r = await callApi('script_char_variant', state.scr.detailId, c.name);
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '出候选图失败', 'error');
      toast('「' + c.name + '」正在多出一张候选, 完成后进下方候选条挑图', 'success');
      scrTickSoon();
    }
    // 把候选图设为锁定形象(原形象回候选池)
    async function scrCharSetPath(c, path) {
      if (!c || !c.name || !path) return;
      const r = await callApi('script_char_set_path', state.scr.detailId, c.name, path);
      if (!r.ok) return toast(r.msg || '设为形象失败', 'error');
      scrThumb(path);
      toast('「' + c.name + '」形象已更新, 后续全集出图按新形象统一', 'success');
      scrTickSoon();
    }
    // 保存生成设置(对本剧本全部集生效; 逐集生成还会带当前表单即时生效, 双保险)
    // script_update 位置参数: (script_id, title, char_bible, script_text, options, gen, auto_prep, auto_generate)
    async function scrSaveGen() {
      const scr = state.scr;
      if (!scr.detail) return;
      scr.genBusy = true;
      const r = await callApi('script_update', scr.detailId, null, null, null, null,
        scrGenFormOf(scr.genForm));
      scr.genBusy = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('生成设置已保存, 对本剧本全部集生效', 'success');
      scrTickSoon();
    }
    async function scrGenEpisode(ep) {
      if (!ep) return;
      if ((ep.content || '').trim().length < 20) return toast('本集画面描述太短, 先编辑补充再生成', 'warn');
      state.scr.busy = true;
      const r = await callApi('script_generate_episode', ep.id, scrGenFormOf(state.scr.genForm));
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '生成发起失败', 'error');
      toast('第 ' + ep.episode_no + ' 集已入队生成', 'success');
      scrTickSoon();
    }
    // 批量提交: 把所有没完成的集(待生成 + 失败)一次性入队逐集生成
    // 生成中的跳过, 已完成的跳过 —— 不重复提交
    async function scrBatchSubmit() {
      const scr = state.scr;
      const todo = scrTodoCount.value;
      if (!todo) return toast('没有待生成/失败的集, 全部都在队列或已完成', 'warn');
      const sEng = String((state.scr.genForm && state.scr.genForm.engine) || 'doubao');
      const sEngTxt = sEng === 'h3' ? '云端Minimax-H3(按次计费 ' + powerPrice('ai_h3') + ' 算力/集, 不占账号额度)'
                      : sEng === 'h3s' ? '云端Seedance 2.0 fast(按次计费 ' + powerPrice('ai_h3s') + ' 算力/集, 不占账号额度)'
                      : LJ_ENG[sEng] ? (LJ_ENG[sEng].label + ' 视频(按秒计费 ' + powerPrice(LJ_ENG[sEng].type) + ' 算力/秒, 不占账号额度)')
                      : '豆包视频(每集占 1 次账号额度)';
      const yes = await askConfirm({ title: '批量提交分集', danger: false,
        message: '将把 ' + todo + ' 个没完成的集(待生成 + 失败)全部加入队列逐集生成(每集=1 条' + sEngTxt
                 + ', 共 ' + todo + ' 集)。确定继续吗?' });
      if (!yes) return;
      scr.busy = true;
      const r = await callApi('script_generate_all', scr.detailId, scrGenFormOf(scr.genForm));
      scr.busy = false;
      if (!r.ok) return toast(r.msg || '发起失败', 'error');
      toast('已批量提交: ' + (r.data.queued || 0) + ' 集入队生成', 'success');
      scrTickSoon();
    }
    // 列表行: 该剧本还没完成的集数(待生成 + 失败) —— 列表页的「批量提交」按钮用
    function scrRowTodo(sc) {
      const c = (sc && sc.counts) || {};
      return (c.pending || 0) + (c.failed || 0);
    }
    // 列表页批量提交: 不进详情也能把一个剧本没完成的集一次性入队。
    // 用**该剧本保存过的生成设置**(options.gen) —— 列表页没有生成设置表单。
    async function scrRowBatchSubmit(sc) {
      if (!sc) return;
      const todo = scrRowTodo(sc);
      if (!todo) return toast('没有待生成/失败的集, 全部都在队列或已完成', 'warn');
      const yes = await askConfirm({ title: '批量提交分集', danger: false,
        message: '把《' + (sc.title || ('剧本 #' + sc.id)) + '》的 ' + todo
               + ' 个没完成的集(待生成 + 失败)一次性加入队列逐集生成(按这个剧本保存过的生成设置)。确定继续吗?' });
      if (!yes) return;
      state.scr.busy = true;
      const r = await callApi('script_generate_all', sc.id, null);
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '发起失败', 'error');
      toast('已批量提交: ' + ((r.data && r.data.queued) || 0) + ' 集入队生成', 'success');
      scrList(true);
    }
    async function scrAddEpisode() {
      const f = state.scr.epForm;
      const content = (f.content || '').trim();
      if (content.length < 20) return toast('画面描述至少 20 字(太短豆包没东西可拍)', 'warn');
      if ((f.summary || '').length > 120) return toast('本集摘要最长 120 字', 'warn');
      state.scr.busy = true;
      const r = await callApi('script_episode_add', state.scr.detailId, content, (f.summary || '').trim());
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '添加失败', 'error');
      f.content = ''; f.summary = '';
      toast('第 ' + (r.data && r.data.episode_no || '') + ' 集已添加', 'success');
      scrTickSoon();
    }
    // 剧本某集 → 直接开一个分镜作品(2026-12-22 第二十五批)
    // 以前剧本页和分镜页是两条不通的河: 剧本写了 12 集, 到分镜页只能整本重写。
    // 这里把这一集的正文直接带进「新建作品」弹窗, 并带上剧本 id
    // (角色卡定妆照会一并落成角色资产), 选个所属一部剧就能建这一集。
    // 剧本整本转成一部剧(第三十批): 一次建好剧集 + 每一集的分镜作品
    function scrToSeriesOpen() {
      const sc = state.scr;
      const d = sc.detail || {};
      const eps = d.episodes || [];
      if (!eps.length) return toast('这个剧本还没有集 · 先在下面写好每一集', 'warn');
      sc.seriesDlg = true;
      // 2026-12-23(第三十二批): 比例默认继承剧本页选的那一个(客户在剧本页
      // 已经选过比例了, 转剧不该再换成另一个), 客户也能在弹窗里改
      const _sr = String(((d.gen || {}).ratio) || '');
      const _ratio = (_sr === '9:16' || _sr === '16:9') ? _sr
                     : (state.sb.seriesSpec.ratio || '9:16');
      sc.seriesForm = { name: (((d.script || {}).title || '剧本') + ' · 第一季'),
                        profile_id: 0, ratio: _ratio };
      if (!(state.sb.prGroups || []).length) sbLoadProfiles();
    }
    async function scrToSeriesGo() {
      const sc = state.scr;
      const d = sc.detail || {};
      const sid = Number((d.script || {}).id || sc.detailId || 0);
      if (!sid) return toast('剧本 id 取不到', 'warn');
      sc.seriesSaving = true;
      const r = await callApi('sb_series_from_script', sid,
                              sc.seriesForm.name || '',
                              Number(sc.seriesForm.profile_id || 0),
                              sc.seriesForm.ratio || '9:16');
      sc.seriesSaving = false;
      if (!r.ok) return toast(r.msg || '建剧失败', 'error');
      toast(r.msg || '已建成一部剧', 'success');
      sc.seriesDlg = false;
      // 直接跳到剧集工作台, 打开刚建好的这部剧
      goPage('sb_series');
      await sbSeriesOvLoad();
      const ov = state.sb.seriesOv;
      const hit = (ov.list || []).find(x => Number(x.id) === Number(((r.data || {}).series_id) || 0));
      if (hit) sbSeriesOvOpen(hit);
    }
    function scrToStoryboard(ep) {
      const d = state.scr && state.scr.detail;
      const sc = (d && d.script) || {};
      const no = Number(ep.episode_no || 0);
      const sname = String(sc.title || '剧本');
      sbProjOpen({
        title: sname + ' · 第' + no + '集',
        script_text: String(ep.content || ep.summary || ''),
        style: '',
        ratio: '9:16',
        black_first: false,
        series_id: 0,
        script_id: Number(sc.id || 0)
      });
      goPage('sb');
      toast('已把「第' + no + '集」正文带进来 · 选个所属一部剧就能建这一集', 'info');
    }
    function scrEditEpOpen(ep) {
      state.scr.editForm = { id: ep.id, episode_no: ep.episode_no,
        content: ep.content || '', summary: ep.summary || '' };
      state.scr.editDlg = true;
    }
    async function scrEditEpSave() {
      const f = state.scr.editForm;
      if (!f) return;
      const content = (f.content || '').trim();
      if (content.length < 20) return toast('画面描述至少 20 字', 'warn');
      state.scr.busy = true;
      const r = await callApi('script_episode_update', f.id, content, (f.summary || '').trim());
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.scr.editDlg = false;
      toast('第 ' + f.episode_no + ' 集已保存', 'success');
      scrTickSoon();
    }
    async function scrDelEpisode(ep) {
      const yes = await askConfirm({ title: '删除第 ' + ep.episode_no + ' 集', danger: true,
        message: '删除后本集从列表移除(已生成的视频文件一并移除引用)。确定删除吗?' });
      if (!yes) return;
      const r = await callApi('script_episode_delete', ep.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('第 ' + ep.episode_no + ' 集已删除', 'success');
      scrTickSoon();
    }
    function scrMetaOpen() {
      const s = (state.scr.detail && state.scr.detail.script) || {};
      state.scr.metaForm = { title: s.title || '', char_bible: s.char_bible || '',
        script_text: s.script_text || '' };
      state.scr.metaDlg = true;
    }
    async function scrMetaSave() {
      const f = state.scr.metaForm;
      if (!f) return;
      if ((f.title || '').trim().length > 60) return toast('剧本名最长 60 字', 'warn');
      if ((f.char_bible || '').length > 2000) return toast('人物设定最长 2000 字', 'warn');
      const isAuto = state.scr.detail && state.scr.detail.script.source === 'auto';
      if (isAuto && (f.script_text || '').trim().length > 10000) return toast('剧本正文最长 10000 字', 'warn');
      state.scr.busy = true;
      const r = await callApi('script_update', state.scr.detailId, (f.title || '').trim(),
        (f.char_bible || '').trim(), isAuto ? (f.script_text || '').trim() : null);
      state.scr.busy = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.scr.metaDlg = false;
      toast('剧本信息已保存', 'success');
      scrTickSoon();
    }
    async function scrDelete(sc) {
      const nm = (sc && sc.title) || ('#' + (sc && sc.id));
      const yes = await askConfirm({ title: '删除剧本「' + nm + '」', danger: true,
        message: '将删除剧本、全部集数与已生成的定妆照/视频产物目录, 不可恢复。确定删除吗?' });
      if (!yes) return;
      const r = await callApi('script_delete', sc.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('剧本「' + nm + '」已删除', 'success');
      if (state.scr.detailId === sc.id) scrCloseDetail();
      scrList(true);
    }
    async function scrMerge() {
      const scr = state.scr;
      const n = ((scr.detail && scr.detail.counts) || {}).done || 0;
      if (n < 2) return toast('至少要有 2 集已完成视频才能合并(当前 ' + n + ' 集)', 'warn');
      scr.busy = true;
      const r = await callApi('script_merge', scr.detailId, 'auto');
      scr.busy = false;
      if (!r.ok) return toast(r.msg || '合并发起失败', 'error');
      toast('合并已开始(本地 ffmpeg 智能拼接, 完成自动落下载目录)', 'success');
    }
    function scrPlayVideo(ep) {
      if (!ep || !ep.video_path) return;
      state.scr.playEp = ep;
      state.scr.playDlg = true;
    }
    // 定妆照缩略(本地绝对路径 → dataURL, 模板经 scr._thumbs[path] 取)
    async function scrThumb(path) {
      if (!path) return;
      const t = state.scr._thumbs;
      if (t[path]) return;
      t[path] = '';
      const r = await callApi('read_image_dataurl', path);
      if (r.ok && r.data && r.data.url) t[path] = r.data.url;
    }

    // ══ 剧本分镜工作台(2026-11-18, 竞品协议适配) ══
    // 与剧本模式同范式: 这里只做校验 + js_api 调用 + sb_event 呈现, 3s 轮询兜底。
    // 作品/资产/分镜落本地库(纯编辑全免费); AI 分镜按次计费在服务端;
    // 逐镜视频复用现役 video 队列(纯本机执行); 剪映导出纯本地文件操作。

    async function sbEnter() {
      loadAccounts();
      // 工作台开着回来(切页再回来)不丢现场
      if (state.sb.view === 'work' && state.sb.id) { sbLoadDetail(state.sb.id); return; }
      state.sb.view = 'list';
      sbSeriesLoad();
      sbList();
    }
    async function sbList() {
      state.sb.loading = true;
      // seriesId=0 是「全部」(不限剧集), 不是「未归组」——
      // 直接把 0 传给后端会变成 WHERE series_id=0, 剧集里的作品在「全部」页全看不见。
      const sid = Number(state.sb.seriesId) || 0;
      const r = await callApi('sb_projects', '', 0, sid > 0 ? sid : -1);
      state.sb.loading = false;
      if (r.ok) state.sb.rows = (r.data && r.data.list) || [];
    }
    // ── 提示词方案(2026-12-11) / 内置题材库(第二十七批) ──
    // 竞品同款: 「题材」= 预填充好的方案 —— 5 个分组 34 个题材, UI 走两级下拉。
    // 我们同款: 内置题材随客户端装好就有, 不用先建方案再手填 8 个格子。
    async function sbLoadProfiles() {
      const sb = state.sb;
      const r = await callApi('sb_prompt_profiles');
      if (!r.ok) { toast(r.msg || '方案加载失败', 'error'); return false; }
      sb.prRows = (r.data && r.data.list) || [];
      sb.prGroups = (r.data && r.data.groups) || [];
      sb.prSlotDefs = (r.data && r.data.slots) || [];
      sb.prCommon = (r.data && r.data.common) || [];
      if (!sb.prGroup || !sb.prGroups.some(g => g.name === sb.prGroup)) {
        sb.prGroup = sb.prGroups.length ? sb.prGroups[0].name : '';
      }
      return true;
    }
    async function sbPromptOpen() {
      const sb = state.sb;
      sb.prDlg = true;
      if (!(await sbLoadProfiles())) return;
      if (!sb.prCurrent && sb.prRows.length) sbPromptPick(sb.prRows[0]);
    }
    // 两级下拉: 先选分组, 再选这一组里的方案
    function sbPromptGroup(name) {
      const sb = state.sb;
      sb.prGroup = name || '';
      const rows = sbPromptRows();
      const cur = sb.prCurrent;
      if (!cur || !rows.some(p => Number(p.id) === Number(cur.id))) {
        if (rows.length) sbPromptPick(rows[0]);
      }
    }
    function sbPromptRows() {
      const sb = state.sb;
      const g = (sb.prGroups || []).find(x => x.name === sb.prGroup);
      return g ? (g.items || []) : (sb.prRows || []);
    }
    function sbPromptBuiltin() {
      const p = state.sb.prCurrent;
      return !!(p && Number(p.builtin || 0));
    }
    function sbPromptCommonName() {
      const p = state.sb.prCurrent;
      return (p && p.common_name) || '';
    }
    // 内置题材不能改 → 复制一份成「我的方案」再改
    async function sbPromptCopy() {
      const sb = state.sb;
      const p = sb.prCurrent;
      if (!p) return;
      const r = await callApi('sb_prompt_profile_copy', p.id);
      if (!r.ok) return toast(r.msg || '复制失败', 'error');
      toast(r.msg || '已复制为我的方案', 'success');
      sb.prGroup = '我的方案';
      await sbLoadProfiles();
      const np = sbPromptRows().find(x => Number(x.id) === Number((r.data && r.data.id) || 0));
      if (np) sbPromptPick(np);
    }
    // 当前上下文里的剧集 id(剧集工作台页 → 当前剧; 否则当前作品所属剧)
    function sbSeriesCtxId() {
      const sb = state.sb;
      const ov = sb.seriesOv || {};
      if (ov.cur && Number(ov.cur.id) > 0) return Number(ov.cur.id);
      if (sb.proj && Number(sb.proj.series_id) > 0) return Number(sb.proj.series_id);
      return 0;
    }
    async function sbPromptApplySeries() {
      const sb = state.sb;
      const p = sb.prCurrent;
      if (!p) return;
      const sid = sbSeriesCtxId();
      if (!sid) return toast('当前不在一部剧里 · 先在「① 一部剧总控台」打开一部剧', 'warn');
      const yes = await askConfirm({ title: '套用到整部剧', okText: '套用',
        message: '把「' + (p.name || '') + '」套到这部剧的每一集:\n'
                 + '每一集的画面风格 / 角色·场景·道具基准图模板 / 首帧与视频提示词前后缀\n'
                 + '全部按这套题材走, 整剧人物与画风自然统一。\n'
                 + '不耗算力, 随时能换别的题材。' });
      if (!yes) return;
      const r = await callApi('sb_prompt_profile_apply_series', sid, p.id);
      if (!r.ok) return toast(r.msg || '套用失败', 'error');
      toast(r.msg || '已套用', 'success');
      sb.prDlg = false;
      await sbSeriesOvLoad();
    }
    function sbPromptPick(p) {
      const sb = state.sb;
      sb.prCurrent = p;
      const slots = {};
      for (const d of (sb.prSlotDefs || [])) slots[d.key] = (p.slots || {})[d.key] || '';
      sb.prForm = { id: p.id, name: p.name || '', slots: slots };
    }
    function sbPromptNew() {
      const sb = state.sb;
      const slots = {};
      for (const d of (sb.prSlotDefs || [])) slots[d.key] = '';
      sb.prForm = { id: 0, name: '', slots: slots };
      sb.prCurrent = null;
    }
    async function sbPromptSave() {
      const sb = state.sb, f = sb.prForm;
      const nm = (f.name || '').trim();
      if (!nm) return toast('请填写方案名', 'warn');
      sb.prSaving = true;
      const r = f.id
        ? await callApi('sb_prompt_profile_save', f.id, nm, f.slots)
        : await callApi('sb_prompt_profile_create', nm, f.slots);
      sb.prSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('方案已保存', 'success');
      sb.prGroup = '我的方案';
      await sbLoadProfiles();
    }
    async function sbPromptDel(p) {
      const yes = await askConfirm({ title: '删除方案', okText: '删除',
        message: '将删除提示词方案「' + (p.name || '') + '」。' });
      if (!yes) return;
      const r = await callApi('sb_prompt_profile_delete', p.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      if (state.sb.prCurrent && state.sb.prCurrent.id === p.id) state.sb.prCurrent = null;
      await sbLoadProfiles();
    }
    async function sbPromptApply(p) {
      const sb = state.sb;
      const r = await callApi('sb_prompt_profile_apply', p.id, sb.id);
      if (!r.ok) return toast(r.msg || '应用失败', 'error');
      toast(r.msg || '已应用', 'success');
      sb.prDlg = false;
      // 应用方案会写回作品的 style, 但 sbLoadDetail 只在 _formSync!==id 时同步表单,
      // 不强制同步的话头部输入框还是旧值, 用户下次点「保存」会把旧风格写回去。
      sb._formSync = 0;
      await sbLoadDetail(sb.id);
    }
    async function sbPromptExport() {
      const sb = state.sb;
      const f = sb.prForm;
      const payload = { name: f.name || '方案', slots: f.slots || {} };
      const txt = JSON.stringify(payload, null, 2);
      const r = await callApi('save_text_file', '提示词方案_' + (f.name || '未命名') + '.json', txt);
      if (!r.ok) return toast(r.msg || '导出失败', 'error');
      toast('已导出', 'success');
    }
    async function sbPromptImport() {
      const sb = state.sb;
      const r = await callApi('pick_text_file');
      if (!r.ok) return;
      const txt = r.data && (r.data.text || r.data.content || '');
      if (!txt) return toast('文件是空的', 'warn');
      let obj;
      try { obj = JSON.parse(txt); } catch (e) { return toast('不是合法的方案 JSON', 'error'); }
      const slots = {};
      for (const d of (sb.prSlotDefs || [])) slots[d.key] = String((obj.slots || {})[d.key] || '');
      sb.prForm = { id: 0, name: String(obj.name || '导入的方案'), slots: slots };
      toast('已读入, 点「保存方案」落库', 'success');
    }
    // ── 资产形态变体(2026-12-11) ──
    function sbVariantOpen(a) {
      const sb = state.sb;
      sb.vAsset = a;
      sb.vRows = [];
      // 表单必须重置: 上一个资产编辑到一半的形态还在 sb.vForm 里,
      // 换资产后表单还显示旧的 → 「保存形态」会改到上一个资产的形态上去。
      sb.vForm = { id: 0, name: '', shot_from: 0, shot_to: 0, visual_prompt: '',
                   image_path: '', identity_ref: '' };
      sb.vDlg = true;
      sb.vLoading = true;
      callApi('sb_asset_variants', a.id).then(r => {
        // 慢响应回来时用户可能已经切到别的资产了, 别把 A 的形态显示到 B 上。
        // 注意只能比 id —— Vue 会把对象包成响应式代理, `sb.vAsset !== a` 恒为真,
        // 那样 vLoading 永远置不了 false, 弹窗会一直卡在「形态加载中…」。
        if (!sb.vAsset || sb.vAsset.id !== a.id) return;
        sb.vLoading = false;
        if (r.ok) sb.vRows = (r.data && r.data.list) || [];
      });
    }
    function sbVariantNew() {
      const sb = state.sb;
      // 形态2+ 默认把形态1的图设为锁身份参考图(保证还是同一张脸)
      const first = (sb.vRows || [])[0];
      sb.vForm = { id: 0, name: '', shot_from: 0, shot_to: 0, visual_prompt: '',
                   image_path: '',
                   identity_ref: first ? (first.image_path || '') : '' };
    }
    async function sbVariantSave() {
      const sb = state.sb, f = sb.vForm;
      const nm = (f.name || '').trim();
      if (!nm) return toast('请填写形态名', 'warn');
      sb.vSaving = true;
      const r = f.id
        ? await callApi('sb_update_variant', f.id, nm, Number(f.shot_from) || 0,
                        Number(f.shot_to) || 0, f.visual_prompt || '',
                        f.image_path || '', f.identity_ref || '')
        : await callApi('sb_add_variant', sb.vAsset.id, nm, Number(f.shot_from) || 0,
                        Number(f.shot_to) || 0, f.visual_prompt || '',
                        f.image_path || '', f.identity_ref || '');
      sb.vSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('形态已保存', 'success');
      const rr = await callApi('sb_asset_variants', sb.vAsset.id);
      if (rr.ok) sb.vRows = (rr.data && rr.data.list) || [];
      sb.vForm = { id: 0, name: '', shot_from: 0, shot_to: 0, visual_prompt: '',
                   image_path: '', identity_ref: '' };
    }
    function sbVariantEdit(v) {
      const sb = state.sb;
      sb.vForm = { id: v.id, name: v.name || '', shot_from: Number(v.shot_from) || 0,
                   shot_to: Number(v.shot_to) || 0, visual_prompt: v.visual_prompt || '',
                   image_path: v.image_path || '', identity_ref: v.identity_ref || '' };
      if (v.image_path) sbThumb(v.image_path);
    }
    async function sbVariantDel(v) {
      const yes = await askConfirm({
        title: '删除形态', okText: '删除',
        message: '将删除形态「' + (v.name || '') + '」。删除后该镜段回落到角色的基础形象。'
      });
      if (!yes) return;
      const r = await callApi('sb_delete_variant', v.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      const rr = await callApi('sb_asset_variants', state.sb.vAsset.id);
      if (rr.ok) state.sb.vRows = (rr.data && rr.data.list) || [];
    }
    async function sbVariantGenImg(v) {
      const sb = state.sb;
      sb.vImgBusy[v.id] = true;
      const r = await callApi('sb_gen_variant_image', v.id);
      sb.vImgBusy[v.id] = false;
      if (!r.ok) return toast(r.msg || '生成失败', 'error');
      toast(r.msg || '已加入队列', 'success');
    }
    async function sbVariantPickImg() {
      const r = await callApi('pick_ref_images', false);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = ((r.data && r.data.items) || [])[0];
      if (!it) return;
      state.sb.vForm.image_path = it.path;
      sbThumb(it.path);
    }
    function sbVariantLockIdentity(v) {
      // 锁身份: 用某个已有形态的图当参考图
      state.sb.vForm.identity_ref = v.image_path || '';
      if (v.image_path) sbThumb(v.image_path);
      toast('已用「' + (v.name || '') + '」的图锁身份', 'success');
    }
    function sbVariantRange(v) {
      const lo = Number(v.shot_from) || 0, hi = Number(v.shot_to) || 0;
      if (!lo && !hi) return '全部镜次';
      if (lo && hi) return '第 ' + lo + '-' + hi + ' 镜';
      if (lo) return '第 ' + lo + ' 镜起';
      return '至第 ' + hi + ' 镜';
    }
    // ── 视频反推剧本(2026-12-11) ──
    // 宫格图(第二十四批): 总览表「宫格图」列 —— 一镜属于哪张 2x2 宫格
    async function sbGridsLoad(pid) {
      const r = await callApi('sb_project_grids', pid);
      const list = (r.ok && r.data && Array.isArray(r.data.list)) ? r.data.list : [];
      state.sb.grids = list;
      list.forEach(function (g) { if (g && g.path) sbThumb(g.path); });
    }
    function sbGridOfShot(s) {
      const grids = (state.sb && state.sb.grids) || [];
      const sid = Number((s && s.id) || 0);
      if (!sid) return null;
      for (const g of grids) {
        const ids = g.shot_ids || [];
        if (ids.indexOf(sid) >= 0) return g;
      }
      return null;
    }
    // 全剧阶段条(第二十四批): 六个阶段各完成几集 —— 一部剧走到哪一步一眼看到
    function sbSeriesStages() {
      const ov = state.sb && state.sb.seriesOv;
      const cur = ov && ov.cur;
      const eps = (cur && cur.episodes) || [];
      const keys = [['script', '剧本'], ['shot', '分镜'], ['asset', '资产'],
                    ['base', '基准图'], ['ff', '首帧图'], ['video', '视频']];
      return keys.map(function (kv) {
        const k = kv[0];
        const done = eps.filter(function (e) {
          return (e.stages || []).some(function (s) { return s.key === k && s.done; });
        }).length;
        return { key: k, name: kv[1], done: done, total: eps.length,
                 pct: eps.length ? Math.round(done * 100 / eps.length) : 0 };
      });
    }
    // 全剧待办(第二十四批): 哪一集还差什么, 点一下直达那一集
    function sbSeriesTodo() {
      const ov = state.sb && state.sb.seriesOv;
      const cur = ov && ov.cur;
      const eps = (cur && cur.episodes) || [];
      const out = [];
      eps.forEach(function (e, i) {
        const todo = e.todo || [];
        if (!todo.length) return;
        out.push({ id: e.id, ep: e, title: e.title || ('第' + (i + 1) + '集'),
                  msg: todo.join(' · ') });
      });
      return out;
    }
    async function sbGridCompose() {
      const sb = state.sb;
      if (!sb.shots.length) return toast('还没有分镜', 'warn');
      sb.gridBusy = true;
      const r = await callApi('sb_grid_compose', sb.id);
      sb.gridBusy = false;
      if (!r.ok) return toast(r.msg || '合成失败', 'error');
      toast(r.msg || '已合成宫格图', 'success');
      await sbLoadDetail(sb.id);
    }
    async function sbReverseOpen() {
      const sb = state.sb;
      // 反推会覆盖当前作品的全部分镜 —— 必须先问一句, 不然一键点掉半条片子
      if (sb.shots.length) {
        const yes = await askConfirm({
          title: '覆盖当前分镜', okText: '覆盖并反推',
          message: '反推剧本会清掉当前作品的 ' + sb.shots.length
                   + ' 个分镜, 然后用视频拆解出的新分镜替换。\n'
                   + '已生成的视频文件不会被删除, 但分镜对应关系会变。\n'
                   + '建议先去「③ 单集工作台」新建一个空作品再反推。确认继续?'
        });
        if (!yes) return;
      }
      const r = await callApi('remake_pick_video');
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = r.data && r.data.item;
      if (!it || !it.path) return;
      sb.reverseBusy = true;
      // 2026-12-21(审查): 反推复用"爆品复刻"的云端看片链路, 实测 1~5 分钟。
      //   原来只有一条 4 秒 toast 就没了 → 客户以为卡死, 又点一次 → 重复扣算力。
      genLockOpen('正在看片拆解…', '这一步会调用云端看片模型, 约 1~5 分钟。完成后自动回到分镜列表, 中途请勿关闭程序。', 'ai');
      let r2 = null;
      try {
        r2 = await callApi('sb_reverse_from_video', it.path, 0, sb.id || 0);
      } catch (e) {
        genLockClose();
        sb.reverseBusy = false;
        return toast('反推异常: ' + ((e && e.message) || e), 'error');
      }
      genLockClose();
      sb.reverseBusy = false;
      if (!r2.ok) return toast(r2.msg || '反推失败(未扣算力)', 'error');
      toast(r2.msg || '已反推', 'success');
      const pid = (r2.data && r2.data.project_id) || sb.id;
      if (pid !== sb.id) { sb.id = pid; }
      sb.view = 'work';
      await sbLoadDetail(pid);
    }
    // ── 短剧二创(2026-12-11) ──
    function drOnEvent(p) {
      const dr = state.dr;
      if (p.event === 'progress') {
        dr.job.stage = p.stage || '';
        dr.job.stage_cn = p.msg || dr.job.stage_cn;
        dr.job.msg = p.msg || '';
        if (p.total) dr.job.pct = Math.round((p.cur || 0) * 100 / p.total);
        dr.busy = true;
      } else if (p.event === 'analyzed') {
        dr.analyzed = true;
        dr.busy = false;
        dr.job.stage = 'analyzed';
        dr.job.stage_cn = '分析完成';
        dr.job.pct = 100;
        if (p.recap_verdict) {
          dr.recap = { verdict: p.recap_verdict, mode_trim: p.recap_trim || 0,
                       conf_rate: 0 };
        }
        // toast 交给 drPoll 统一弹(这里再弹一次用户会看到两条一样的提示)
      } else if (p.event === 'done') {
        dr.results = p.results || [];
        dr.busy = false;
        dr.job.stage = 'done';
        dr.job.stage_cn = '完成';
        dr.job.pct = 100;
        // toast 交给 drPoll 统一弹
      } else if (p.event === 'failed') {
        dr.busy = false;
        dr.job.error = p.msg || '失败';
        dr.job.stage_cn = '失败';
      } else if (p.event === 'canceled') {
        dr.busy = false;
        dr.job.stage = 'canceled';
        dr.job.stage_cn = '已停止';
      }
    }
    const DR_FILTERS = [
      { value: 'none', label: '原色' }, { value: 'film', label: '胶片' },
      { value: 'cool', label: '冷调' }, { value: 'warm', label: '暖调' },
      { value: 'contrast', label: '高对比' }, { value: 'soft', label: '柔和' },
      { value: 'hk', label: '港片' }, { value: 'jp', label: '日系' },
      { value: 'gray', label: '黑白' }, { value: 'gold', label: '黑金' },
      { value: 'cyber', label: '赛博' }, { value: 'faded', label: '褪色' },
      { value: 'night', label: '夜景' }, { value: 'sunset', label: '落日' },
    ];
    function drDur(sec) {
      const s = Math.max(0, Math.floor(Number(sec) || 0));
      return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
    }
    async function drEnter() {
      const dr = state.dr;
      if (!dr.tools) {
        const r = await callApi('drama_tools_ok');
        dr.tools = r.ok ? (r.data || {}) : { ok: false, msg: '检测失败' };
      }
    }
    async function drPickSrc() {
      const r = await callApi('select_directory');
      if (!r.ok) return;
      state.dr.src = r.data && r.data.path ? r.data.path : (r.path || '');
      state.dr.items = [];
      state.dr.analyzed = false;
      state.dr.scanned = false;
      await drScan();
    }
    async function drPickOut() {
      const r = await callApi('select_directory');
      if (!r.ok) return;
      state.dr.outDir = r.data && r.data.path ? r.data.path : (r.path || '');
    }
    async function drScan() {
      const dr = state.dr;
      if (!dr.src) return;
      const r = await callApi('drama_scan', dr.src);
      if (!r.ok) return toast(r.msg || '扫描失败', 'error');
      dr.items = (r.data && r.data.items) || [];
      dr.scanned = true;
      dr.analyzed = false;
      dr.recap = null;
      if (dr.items.length) {
        dr.minMin = Math.max(1, Math.min(59, Math.round((dr.items[0].dur || 60) / 60)));
        dr.maxMin = Math.max(dr.minMin + 1, Math.min(59, dr.minMin * 3));
      }
    }
    async function drAnalyze() {
      const dr = state.dr;
      if (!dr.src) return toast('先选素材目录', 'warn');
      dr.busy = true;
      dr.job = { stage: 'analyze', stage_cn: '分析中', pct: 0, msg: '', error: '' };
      const r = await callApi('drama_analyze', dr.src);
      dr.busy = false;
      if (!r.ok) { dr.job.error = r.msg || '分析失败'; return toast(r.msg || '分析失败', 'error'); }
      drPoll();
    }
    async function drPoll() {
      const dr = state.dr;
      // 单一轮询源: 已有轮询在跑就直接返回, 免得两条 setTimeout 链并行
      if (dr._pollTimer) return;
      const r = await callApi('drama_status');
      if (!r.ok) { dr._pollTimer = null; return; }
      const j = r.data || {};
      dr.job.stage = j.stage || '';
      dr.job.stage_cn = j.stage_cn || '';
      dr.job.pct = j.pct || 0;
      dr.job.msg = j.msg || '';
      dr.job.error = j.error || '';
      dr.busy = !!j.running;
      if (j.recap) dr.recap = j.recap;
      if (j.stage === 'analyzed') {
        dr.analyzed = true;
        dr.busy = false;
        dr._pollTimer = null;
        toast('素材分析完成', 'success');
        return;
      }
      if (j.stage === 'failed') {
        dr.busy = false;
        dr._pollTimer = null;
        toast(j.error || '失败', 'error');
        return;
      }
      if (j.stage === 'canceled') {
        dr.busy = false;
        dr._pollTimer = null;
        toast('已停止', 'info');
        return;
      }
      if (j.stage === 'done') {
        dr.results = j.results || [];
        dr.busy = false;
        dr._pollTimer = null;
        toast('二创完成', 'success');
        return;
      }
      if (j.running) {
        dr._pollTimer = setTimeout(() => { dr._pollTimer = null; drPoll(); }, 1200);
      } else {
        dr._pollTimer = null;
      }
    }
    async function drRun() {
      const dr = state.dr;
      if (!dr.items.length) return toast('先选素材目录', 'warn');
      const opts = Object.assign({}, dr.opts, {
        vignette: (Number(dr.vignettePct) || 0) / 100,
        stickers: dr.stickers.filter(s => s && s.file),
      });
      dr.busy = true;
      dr.job = { stage: 'run', stage_cn: '选段中', pct: 0, msg: '', error: '' };
      const r = await callApi('drama_start', dr.src, dr.outDir || '',
                              Number(dr.count) || 3,
                              Math.round((Number(dr.minMin) || 1) * 60),
                              Math.round((Number(dr.maxMin) || 3) * 60),
                              opts, !!Number(dr.useAsr));
      if (!r.ok) { dr.busy = false; dr.job.error = r.msg || '启动失败'; return toast(r.msg || '启动失败', 'error'); }
      drPoll();
    }
    async function drCancel() {
      const r = await callApi('drama_cancel');
      if (!r.ok) return toast(r.msg || '停止失败', 'warn');
      toast('已请求停止', 'info');
    }
    function drResetOpts() {
      const dr = state.dr;
      dr.opts = { strength: 'standard', filt: 'none', noise: 5, crop_pct: 0.5,
                  unsharp: 0, warm: 0, out_height: 1080, no_remix: false };
      dr.vignettePct = 0;
    }
    async function drPickSticker(i) {
      const r = await callApi('pick_ref_images', false);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = ((r.data && r.data.items) || [])[0];
      if (it) state.dr.stickers[i].file = it.path;
    }
    async function drOpenPath(p) {
      if (!p) return;
      await callApi('drama_open_folder', p);
    }
    async function drOpenOut() {
      const dr = state.dr;
      const first = (dr.results || []).find(r => r.remix || r.out);
      if (first) drOpenPath(first.remix || first.out);
    }
    async function drPickFisFile() {
      // 必须用视频选择器(之前错用了图片选择器, 根本选不出视频)
      const r = await callApi('remake_pick_video');
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = r.data && r.data.item;
      if (!it || !it.path) return;
      state.dr.fis.file = it.path;
      await drFisPlan();
    }
    async function drFisPlan() {
      const f = state.dr.fis;
      if (!f.file) return;
      const r = await callApi('drama_fission_plan', f.file,
                              Number(f.cutMin) || 0, Number(f.cutMax) || 0,
                              Number(f.count) || 1);
      f.hint = r.msg || '';
      f.cuts = (r.ok && r.data && r.data.cuts) || [];
      if (!r.ok) f.cuts = [];
    }
    async function drFisRun() {
      const f = state.dr.fis;
      if (!f.cuts.length) return toast('先计算可用取值', 'warn');
      f.busy = true;
      f.done = false;
      const r = await callApi('drama_fission_run', f.file,
                              Number(f.cutMin) || 0, Number(f.cutMax) || 0,
                              Number(f.count) || 1);
      f.busy = false;
      f.done = true;
      f.items = (r.ok && r.data && r.data.items) || [];
      f.hint = r.msg || '';
      toast(r.msg || (r.ok ? '裂变完成' : '裂变失败'), r.ok ? 'success' : 'error');
    }
    // ── 剧集工作台(2026-12-22 第二十三批) ──
    // 一部剧 = 一个剧集; 剧集里放多集; 角色/场景/道具在剧集内自动沿用。
    // 竞品同款「剧集库」: 先看剧集, 再点进去看集, 每集一眼看清还差什么。
    async function sbSeriesOvLoad() {
      const ov = state.sb.seriesOv;
      ov.loading = true;
      const r = await callApi('sb_series_overview');
      ov.loading = false;
      if (r.ok && r.data && Array.isArray(r.data.list)) {
        ov.list = r.data.list;
        if (ov.cur) {            // 当前打开的剧集也刷一下(改名/新建集后数字要跟上)
          const hit = ov.list.find(x => Number(x.id) === Number(ov.cur.id));
          if (hit) ov.cur = hit;
        }
      } else {
        ov.list = [];
      }
    }
    function sbSeriesPct(s) {
      const t = Number(s && s.shot_count) || 0;
      const d = Number(s && s.done_count) || 0;
      if (!t) return 0;
      return Math.min(100, Math.round(d * 100 / t));
    }
    function sbSeriesOvOpen(s) {
      state.sb.seriesOv.cur = s;
      state.sb.seriesOv.renaming = false;
      sbSeriesSpecLoad();
      sbSeriesOrchPoll();
      sbSeriesExportPoll();      // 第二十八批: 上次导到哪了(退出重开也能看到)
    }
    // 2026-12-23(第四十一批): 总控台第一屏的「现在该做什么」——
    //   客户 2026-12-23 21:54 反馈"短剧/漫剧 UI 和流程还是乱"。这里只回答三件事:
    //   整部剧从哪开始 / 本机现在有几部剧 / 下一步点哪个。
    function sbSeriesNext() {
      const ov = state.sb && state.sb.seriesOv;
      const list = (ov && ov.list) || [];
      if (!list.length) {
        return { state: 'todo', stateText: '还没开始',
          title: '先建一部剧',
          tip: '一部剧 = 若干集。建好剧, 往里一集一集加: 写剧本 → 拆分镜 → 出视频; '
             + '全部出完还能一键拼成一条整剧成片、导出交付包。',
          actText: '新建一部剧',
          act: function () { sbSeriesFocusNew(); } };
      }
      let sumWork = 0, sumShot = 0, sumDone = 0, sumNoimg = 0;
      list.forEach(function (s) {
        sumWork += Number(s.work_count) || 0;
        sumShot += Number(s.shot_count) || 0;
        sumDone += Number(s.done_count) || 0;
        sumNoimg += Number(s.asset_noimg) || 0;
      });
      const first = list[0] || {};
      const name = first.name || '未命名';
      const pending = Math.max(0, sumShot - sumDone);
      return { state: pending ? 'doing' : 'done',
        stateText: pending ? ('还有 ' + pending + ' 镜没出') : '都已出片',
        title: (list.length > 1 ? '继续做《' : '《') + name + '》',
        tip: '本机共 ' + list.length + ' 部剧 · ' + sumWork + ' 集 · ' + sumShot
             + ' 镜(已出 ' + sumDone + ' 镜)'
             + (sumNoimg ? (' · 还有 ' + sumNoimg + ' 张基准图没补') : '')
             + '。点下面的剧名进去, 哪一集还差什么、卡在哪一步, 页面会直接列出来。',
        actText: '进《' + name + '》',
        act: function () { sbSeriesOvOpen(first); } };
    }
    // 2026-12-23(第四十二批): 首屏 hero 的统计条 —— 一部剧/集/镜/待出片/缺基准图
    function sbSeriesStats() {
      const list = (state.sb && state.sb.seriesOv && state.sb.seriesOv.list) || [];
      let eps = 0, shots = 0, done = 0, noimg = 0;
      list.forEach(function (s) {
        eps += Number(s.work_count) || 0;
        shots += Number(s.shot_count) || 0;
        done += Number(s.done_count) || 0;
        noimg += Number(s.asset_noimg) || 0;
      });
      return { series: list.length, eps: eps, shots: shots, done: done, noimg: noimg,
               pending: Math.max(0, shots - done) };
    }
    function sbSeriesFocusNew() {
      const el = document.querySelector('#sbSeriesNewName');
      if (el && el.focus) { el.focus(); return; }
      toast('在下面的输入框填个剧名, 点「新建一部剧」', 'info');
    }
    // 2026-12-23(第三十二批): 剧集规格表单 ← 当前这部剧的规格
    function sbSeriesSpecLoad() {
      const cur = state.sb && state.sb.seriesOv && state.sb.seriesOv.cur;
      if (!cur || !cur.id) return;
      state.sb.seriesSpec = {
        ratio: cur.ratio || '9:16',
        style: cur.style || '',
        resolution: cur.resolution || '',
        duration: Number(cur.duration) || 15 };
    }
    // 2026-12-23(第三十二批): 保存剧集规格 → 服务端自动把整剧各集拉齐
    async function sbSeriesSpecSave() {
      const sb = state.sb;
      const cur = sb.seriesOv.cur;
      if (!cur || !cur.id) return;
      const sp = sb.seriesSpec || {};
      if ((sp.style || '').length > 200) return toast('画面风格最长 200 字', 'warn');
      sb.seriesSpecSaving = true;
      const r = await callApi('sb_series_spec_set', cur.id, sp.ratio || '9:16',
                              sp.style || '', sp.resolution || '',
                              Number(sp.duration) || 0);
      sb.seriesSpecSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast(r.msg || '整部剧规格已更新', 'success');
      await sbSeriesOvLoad();
      sbSeriesSpecLoad();
    }
    // 作品弹窗里: 挂了剧集就显示"继承剧集规格"
    function sbSeriesSpecChip() {
      const sb = state.sb;
      const sid = Number((sb.form || {}).series_id || 0);
      if (!sid) return '';
      const s = (sb.series || []).find(x => Number(x.id) === sid);
      if (!s) return '';
      const r = s.ratio || '9:16';
      return '继承整部剧规格 ' + (r === '16:9' ? '16:9 横屏' : '9:16 竖屏');
    }
    // 选剧集 → 立刻把这一集的比例/风格对齐剧集规格
    function sbSeriesPickChanged(v) {
      const sb = state.sb;
      const sid = Number(v || 0);
      const s = (sb.series || []).find(x => Number(x.id) === sid);
      if (!s) return;
      if (s.ratio) sb.form.ratio = s.ratio;
      if (s.style) sb.form.style = s.style;
    }
    function sbSeriesOvBack() {
      state.sb.seriesOv.cur = null;
      state.sb.seriesOv.renaming = false;
    }
    function sbSeriesOvCreate() {
      // 2026-12-23(第三十二批): 建剧时就把画面比例/风格定下来(弹窗里选),
      // 所以这里只收集名字, 再打开弹窗让客户补规格
      const nm = (state.sb.seriesOv.newName || '').trim();
      if (!nm) return toast('请先填剧名', 'warn');
      state.sb.seriesOv.newName = '';
      sbSeriesOpen(null);
      state.sb.seriesDlgName = nm;
    }
    function sbSeriesOvRename() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      ov.renaming = true;
      ov.renameName = ov.cur.name || '';
    }
    async function sbSeriesOvRenameSave() {
      const ov = state.sb.seriesOv;
      const nm = (ov.renameName || '').trim();
      if (!nm) return toast('请填写剧名', 'warn');
      const r = await callApi('sb_series_rename', ov.cur.id, nm);
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      ov.renaming = false;
      toast('剧名已改', 'success');
      await sbSeriesOvLoad();
      await sbSeriesLoad();
    }
    async function sbSeriesOvDel() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      const yes = await askConfirm({
        title: '删除这部剧', okText: '删除', danger: true,
        message: '将把「' + (ov.cur.name || '未命名剧') + '」下的 ' + (ov.cur.work_count || 0)
                 + ' 个作品移回「未归组」, 作品本身和成片都不会删除。确认删除?'
      });
      if (!yes) return;
      const r = await callApi('sb_series_delete', ov.cur.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast(r.msg || '一部剧已删除', 'success');
      ov.cur = null;
      await sbSeriesOvLoad();
      await sbSeriesLoad();
    }
    // ── 分镜正文导入 / 全篇编辑(第二十九批) ──
    function sbSegOpen(mode) {
      const sb = state.sb;
      if (!sb.id) return toast('先打开一个作品', 'warn');
      sb.segDlg = true;
      sb.segMode = mode || 'import';
      if (mode === 'edit') sbSegLoadCurrent();
      else sbSegPreview();
    }
    function sbSegPreview() {
      const sb = state.sb;
      const txt = sb.segText || '';
      const a = txt.match(/^###[ \t]+/gm);
      const b = txt.match(/^第\s*\d+\s*段/gm);
      sb.segCount = (a && a.length) ? a.length : ((b && b.length) ? b.length : 0);
    }
    async function sbSegPickFile() {
      const r = await callApi('pick_text_file');
      if (!r.ok) return;
      const txt = r.data && (r.data.text || r.data.content || '');
      if (!txt) return toast('文件是空的', 'warn');
      state.sb.segText = txt;
      sbSegPreview();
      toast('已读入文件, 核对段数后点导入', 'success');
    }
    async function sbSegLoadCurrent() {
      const sb = state.sb;
      const r = await callApi('sb_shots_to_text', sb.id);
      if (!r.ok) return toast(r.msg || '读取失败', 'error');
      sb.segText = (r.data && r.data.text) || '';
      sbSegPreview();
    }
    async function sbSegImport(mode) {
      const sb = state.sb;
      if (!sb.segCount) return toast('没识别到分段标记', 'warn');
      const yes = await askConfirm({
        title: mode === 'replace' ? '覆盖导入' : '追加导入', okText: '导入',
        message: (mode === 'replace'
                  ? '这一集现有的分镜会被这份正文替换。'
                  : '这份正文会追加到现有分镜后面。')
                 + '\n识别到 ' + sb.segCount + ' 段。\n'
                 + '已经出过片的镜不会被删(删了成片就丢了)。'
      });
      if (!yes) return;
      const r = await callApi('sb_import_shots_text', sb.id, sb.segText, mode);
      if (!r.ok) return toast(r.msg || '导入失败', 'error');
      toast(r.msg || '已导入', 'success');
      sb.segDlg = false;
      await sbLoadDetail(sb.id);
    }
    // 整剧交付包导出(第二十八批): 成片/镜头信息/资产图/剧本 打一个 zip
    async function sbSeriesExportStart() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return toast('先打开一部剧', 'warn');
      const n = Number(ov.cur.work_count || 0);
      if (!n) return toast('这部剧还没有集 · 先建集', 'warn');
      const yes = await askConfirm({
        title: '导出整剧交付包', okText: '开始打包',
        message: '把「' + (ov.cur.name || '这部剧') + '」打成一个交付包:\n'
                 + '每集已出片的分镜视频 + 每集一份镜头信息表(CSV)\n'
                 + '全剧人物/场景/道具基准图 + 每集剧本文本\n'
                 + '打成一个 zip 落到下载目录, 客户拿到就能直接用。\n'
                 + '纯本地打包, 不耗算力。'
      });
      if (!yes) return;
      const r = await callApi('sb_series_export_start', ov.cur.id);
      if (!r.ok) return toast(r.msg || '启动失败', 'error');
      toast(r.msg || '已开始打包', 'success');
      sbSeriesExportPoll();
    }
    function sbSeriesExportPoll() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      if (ov.exportTimer) { clearTimeout(ov.exportTimer); ov.exportTimer = 0; }
      callApi('sb_series_export_status', ov.cur.id).then(function (r) {
        const d = (r && r.ok && r.data) || null;
        ov.export = d;
        if (d && d.running) {
          ov.exportTimer = setTimeout(function () { sbSeriesExportPoll(); }, 1500);
        }
      });
    }
    async function sbSeriesExportOpenPath() {
      const ov = state.sb.seriesOv;
      const p = ov.export && ov.export.path;
      if (!p) return toast('还没有生成交付包', 'warn');
      const r = await callApi('reveal_path', p);
      if (!r.ok) toast(r.msg || '打开目录失败', 'error');
    }
    // ── 整剧题材(第二十七批) ──
    // 一部剧 = 同一套题材。选一个题材 → 套到全部集 → 整剧风格统一。
    async function sbSeriesThemeOpen() {
      const sb = state.sb;
      const ov = sb.seriesOv || {};
      if (!ov.cur) return toast('先打开一部剧', 'warn');
      if (!(await sbLoadProfiles())) return;
      sb.seriesThemeDlg = true;
    }
    function sbThemeGroups() {
      return (state.sb.prGroups || []).filter(g => g.builtin);
    }
    function sbThemeApplied(p) {
      const ov = state.sb.seriesOv || {};
      const eps = (ov.cur && ov.cur.episodes) || [];
      if (!eps.length) return false;
      const nm = (p && p.name) || '';
      return eps.every(e => e.profile_name === nm);
    }
    async function sbSeriesThemeApply(p) {
      const sb = state.sb;
      const ov = sb.seriesOv || {};
      if (!ov.cur || !p) return;
      const n = Number(ov.cur.work_count || 0);
      if (!n) return toast('这部剧还没有集 · 先建集', 'warn');
      const yes = await askConfirm({
        title: '整剧套题材', okText: '套用',
        message: '把「' + (p.name || '') + '」套到「' + (ov.cur.name || '这部剧') + '」的全部 '
                 + n + ' 集。\n'
                 + '每集的画面风格 / 角色·场景·道具基准图模板 / 首帧与视频提示词前后缀\n'
                 + '全部按这套题材走, 整剧风格统一。\n'
                 + '不耗算力, 随时能换别的题材。'
      });
      if (!yes) return;
      sb.seriesThemeBusy = true;
      const r = await callApi('sb_prompt_profile_apply_series', ov.cur.id, p.id);
      sb.seriesThemeBusy = false;
      if (!r.ok) return toast(r.msg || '套用失败', 'error');
      toast(r.msg || '已套用', 'success');
      sb.seriesThemeDlg = false;
      await sbSeriesOvLoad();
    }
    // 一键跑完整部剧(第二十六批): 按集依次跑完整链路, 跑完拼整剧
    //   竞品同款「一键全流程」, 粒度是一整部剧。
    async function sbSeriesOrchStart() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      const n = Number(ov.cur.work_count || 0);
      if (!n) return toast('这部剧还没有集 · 先建集再跑', 'warn');
      const yes = await askConfirm({
        title: '一键跑完整部剧', okText: '开始跑',
        message: '按集序把「' + (ov.cur.name || '这部剧') + '」的 ' + n + ' 集依次跑完整链路:\n'
                 + '每一集: AI分镜 → 资产概念图 → 逐镜视频 → 导出剪映 + 单集拼接\n'
                 + '全部跑完再拼一条整剧 mp4(纯本地 ffmpeg, 不耗算力)。\n'
                 + '本次扣算力: AI分镜 ' + n + ' 次(' + shortFee('sb_ai') + '/次)'
                 + ' + 资产概念图若干张(按张计, 张数要等分镜跑完才知道)\n'
                 + '逐镜视频走豆包账号额度(不扣服务器算力)。'
      });
      if (!yes) return;
      const r = await callApi('sb_series_orch_start', ov.cur.id);
      if (!r.ok) return toast(r.msg || '启动失败', 'error');
      toast(r.msg || '已开始跑整部剧', 'success');
      sbSeriesOrchPoll(true);
    }
    async function sbSeriesOrchStop() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      const r = await callApi('sb_series_orch_cancel', ov.cur.id);
      toast(r.msg || (r.ok ? '已请求停止' : '当前没有在跑的整剧任务'), r.ok ? 'info' : 'warn');
      sbSeriesOrchPoll();
    }
    function sbSeriesOrchPoll() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      if (ov.orchTimer) { clearTimeout(ov.orchTimer); ov.orchTimer = 0; }
      callApi('sb_series_orch_status', ov.cur.id).then(function (r) {
        const d = (r && r.ok && r.data) || null;
        ov.orch = d;
        if (d && d.running) ov.orchTimer = setTimeout(function () { sbSeriesOrchPoll(); }, 3000);
      });
    }
    // 整剧成片(第二十五批): 各集分镜视频按集序拼成一条 mp4(纯本地 ffmpeg, 不耗算力)
    async function sbSeriesMerge() {
      const ov = state.sb.seriesOv;
      if (!ov.cur) return;
      if (ov.merging) return;
      const n = sbSeriesVideoCount();
      if (n < 2) {
        return toast('可拼接的视频不足 2 段(现在 ' + n + ' 段) · 先把各集的镜出片', 'warn');
      }
      const yes = await askConfirm({
        title: '整剧成片', okText: '开始拼接',
        message: '把「' + (ov.cur.name || '这部剧') + '」各集已出片的分镜视频按集序拼成一条 mp4。\n'
                 + '共 ' + n + ' 段视频 · 纯本地 ffmpeg, 不耗算力。\n'
                 + '没出片的镜会跳过(不补空镜)。'
      });
      if (!yes) return;
      ov.merging = true;
      const r = await callApi('sb_series_merge', ov.cur.id);
      ov.merging = false;
      if (!r.ok) return toast(r.msg || '拼接失败', 'error');
      toast(r.msg || '已开始拼接整部剧', 'success');
    }
    // 整剧可拼接的视频段数(各集已出片的分镜数之和)
    function sbSeriesVideoCount() {
      const ov = state.sb && state.sb.seriesOv;
      const cur = ov && ov.cur;
      const eps = (cur && cur.episodes) || [];
      return eps.reduce(function (n, e) { return n + (Number(e.done_count) || 0); }, 0);
    }
    // 新建一集: 复用新建作品弹窗(可写正文 / 可挂已有剧本), 预置所属剧集
    function sbSeriesOvNewEp() {
      const sb = state.sb;
      if (!sb.seriesOv.cur) return;
      sbFormReset();
      sbScriptsLoad();
      sb.form.series_id = Number(sb.seriesOv.cur.id || 0);
      // 2026-12-23(第三十二批): 新建一集直接按剧集规格来(比例/风格都跟剧集一致),
      // 不让客户在这一集上选出一个跟别的集不一样的比例
      sb.form.ratio = sb.seriesOv.cur.ratio || '9:16';
      sb.form.style = sb.seriesOv.cur.style || '';
      sb._projEditId = 0;
      sb.dlg = true;
    }
    // 进某一集的工作台
    async function sbEpOpen(e) {
      goPage('sb');
      await sbOpen(e.id);
    }
    // 某一集一键成片
    async function sbEpOrch(e) {
      goPage('sb');
      await sbOpen(e.id);
      sbOrchOpen();
    }
    // 2026-12-23(第四十一批): 「剧集」这个叫法在两个页面各有一套 —— sb 工作台里叫
    //   「剧集」(作品分组), 总控台里叫「一部剧」。查过是**同一张 sb_series 表**,
    //   同一份数据两个名字, 客户必然懵。这批统一叫「一部剧」, 并把创建/查看
    //   入口收敛到总控台(一部剧只有一个创建入口 = 一条主线)。
    function sbSeriesCtx() {
      const ov = state.sb && state.sb.seriesOv;
      const cur = ov && ov.cur;
      if (!cur || !cur.id) return null;
      const eps = cur.episodes || [];
      const pid = Number(state.sb && state.sb.id) || 0;
      let idx = -1;
      eps.forEach(function (e, i) { if (Number(e.id) === pid) idx = i; });
      if (idx < 0) return null;          // 不属于任何一部剧(比如从小说直接转来的散件)
      return { name: cur.name || '未命名', ep: idx + 1, total: eps.length, id: cur.id };
    }
    function sbGoSeriesOvCur() {
      const ov = state.sb && state.sb.seriesOv;
      const cur = ov && ov.cur;
      goPage('sb_series');
      if (!cur) return;
      setTimeout(function () { sbSeriesOvOpen(cur); }, 200);
    }
    function sbGoSeriesOv(s) {
      goPage('sb_series');
      const id = Number(s && s.id) || 0;
      const list = (state.sb && state.sb.seriesOv && state.sb.seriesOv.list) || [];
      const hit = list.find(function (x) { return Number(x.id) === id; });
      if (hit) { sbSeriesOvOpen(hit); return; }
      setTimeout(function () {
        const l2 = (state.sb && state.sb.seriesOv && state.sb.seriesOv.list) || [];
        const h2 = l2.find(function (x) { return Number(x.id) === id; });
        if (h2) sbSeriesOvOpen(h2);
      }, 400);
    }
    function sbGoSeriesOvNew() {
      goPage('sb_series');
      setTimeout(function () { sbSeriesFocusNew(); }, 400);
    }
    // ── 剧集(2026-11-11) ──
    async function sbSeriesLoad() {
      const r = await callApi('sb_series_list');
      if (r.ok) state.sb.series = (r.data && r.data.list) || [];
    }
    async function sbSeriesFilter(id) {
      state.sb.seriesId = Number(id) || 0;
      await sbList();
    }
    const sbSeriesOpts = computed(() => [
      { value: 0, label: '未归组' },
      ...(state.sb.series || []).map(s => ({ value: Number(s.id) || 0, label: s.name || '未命名剧' })),
    ]);
    // 第二十二批: 新建作品挂剧本 —— 剧本(正文+角色卡+定妆照) → 分镜作品 → 成片。
    // 第二十七批: 新建作品选题材(内置题材库 → 画面风格/模板整套)
    const sbThemeOpts = computed(() => {
      const out = [{ value: 0, label: '不指定(自己写画面风格)' }];
      for (const g of (state.sb.prGroups || [])) {
        if (!g.builtin) continue;
        for (const p of (g.items || [])) {
          out.push({ value: Number(p.id) || 0, label: g.name + ' · ' + (p.name || '') });
        }
      }
      return out;
    });
    const sbScriptOpts = computed(() => [
      { value: 0, label: '不关联剧本' },
      ...(state.sb.scripts || []).map(s => ({
        value: Number(s.id) || 0,
        label: (s.title || '未命名剧本') + ' · ' + ((s.counts && s.counts.total) || 0) + ' 集'
      })),
    ]);
    function sbScriptRow(id) {
      return (state.sb.scripts || []).find(x => Number(x.id) === Number(id)) || null;
    }
    function sbScriptHint(id) {
      const s = sbScriptRow(id);
      if (!s) return '';
      const n = (s.counts && s.counts.total) || 0;
      const cs = (s.options && s.options.char_sheet) || {};
      const chars = cs.characters || [];
      const imgs = chars.filter(c => String(c.path || '').trim()
                                || c.img_status === 'done').length;
      return '《' + (s.title || '未命名剧本') + '》' + n + ' 集 · 角色卡 ' + chars.length + ' 个'
             + (imgs ? '(定妆照 ' + imgs + ' 张)' : '(还没出定妆照)')
             + ' —— 创建后正文与角色自动带入, 定妆照直接当角色基准图';
    }
    async function sbScriptsLoad() {
      const r = await callApi('script_list');
      if (r.ok && r.data && Array.isArray(r.data.data)) state.sb.scripts = r.data.data;
      else state.sb.scripts = [];
    }
    // 选了剧本 → 正文/画面风格空着就自动带入(客户自己填过的不动)
    async function sbScriptPick(id) {
      const sid = Number(id || 0);
      if (!sid) return;
      const f = state.sb.form;
      if (String(f.script_text || '').trim()) return;   // 客户自己填了正文 → 不覆盖
      const r = await callApi('script_detail', sid);
      if (!r.ok || !r.data) return;
      const sc = r.data.script || {};
      const text = String(sc.script_text || '').trim();
      if (text) f.script_text = text;
      if (!String(f.style || '').trim()) {
        const cs = r.data.char_sheet || {};
        const st = String(cs.style || '').trim();
        if (st) f.style = st;
      }
    }
    watch(() => state.sb.form.script_id, (v) => { sbScriptPick(v); });
    // 第二十七批: 选了题材 → 画面风格自动带上(用户还能自己改)
    watch(() => state.sb.form.theme_id, (v) => {
      const tid = Number(v || 0);
      if (!tid) return;
      const tp = (state.sb.prRows || []).find(x => Number(x.id) === tid);
      const tstyle = tp ? String((tp.slots || {}).style || '') : '';
      if (tstyle && !(state.sb.form.style || '').trim()) state.sb.form.style = tstyle;
    });
    function sbSeriesOpen(s) {
      state.sb.seriesDlgId = s ? (s.id || 0) : 0;
      state.sb.seriesDlgName = s ? (s.name || '') : '';
      if (s) {
        // 2026-12-23(第三十二批): 打开一部已有剧 → 把它的规格带进表单
        state.sb.seriesSpec = {
          ratio: s.ratio || '9:16', style: s.style || '',
          resolution: s.resolution || '', duration: Number(s.duration) || 15 };
      }
      state.sb.seriesDlg = true;
    }
    async function sbSeriesSave() {
      const sb = state.sb;
      const nm = (sb.seriesDlgName || '').trim();
      if (!nm) return toast('请填写剧名', 'warn');
      sb.seriesDlgSaving = true;
      const r = sb.seriesDlgId
        ? await callApi('sb_series_rename', sb.seriesDlgId, nm)
        : await callApi('sb_series_create', nm,
                        (sb.seriesSpec || {}).ratio || '9:16',
                        (sb.seriesSpec || {}).style || '');
      sb.seriesDlgSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      sb.seriesDlg = false;
      toast(sb.seriesDlgId ? '剧名已改'
                           : '一部剧已创建 · 整剧按这个规格出片', 'success');
      await sbSeriesLoad();
      sbSeriesOvLoad();
    }
    async function sbSeriesDel(s) {
      if (!s || !s.id) return;
      const yes = await askConfirm({
        title: '删除这部剧', okText: '删除',
        message: '将把「' + (s.name || '') + '」下的 ' + (s.work_count || 0)
                 + ' 个作品移回「未归组」, 作品本身和成片都不会删除。确认删除?'
      });
      if (!yes) return;
      const r = await callApi('sb_series_delete', s.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast(r.msg || '一部剧已删除', 'success');
      if (state.sb.seriesId === s.id) state.sb.seriesId = 0;
      await sbSeriesLoad();
      await sbList();
      sbSeriesOvLoad();
    }
    // 工作台集 tab 条: 拉同剧集下的其他作品
    async function sbSiblingsLoad(pid) {
      const p = state.sb.proj;
      const sid = Number((p && p.series_id) || 0);
      if (!sid) { state.sb.siblings = []; return; }
      const r = await callApi('sb_projects', '', 0, sid);
      const list = (r.ok && r.data && r.data.list) || [];
      // 第二十二批: 集号按创建顺序排(第1集→第N集)——
      //   服务端 sb_projects 默认按 id 倒序, tab 条会变成「最新一集在最左边」, 客户看着是反的。
      list.sort((x, y) => (Number(x.id) || 0) - (Number(y.id) || 0));
      state.sb.siblings = list;
    }
    function sbSiblingGo(pid) {
      if (!pid || pid === state.sb.id) return;
      state.sb.id = pid;
      sbLoadDetail(pid);
    }
    function sbSiblingMove(dir) {
      const list = state.sb.siblings || [];
      if (!list.length) return;
      let i = list.findIndex(s => s.id === state.sb.id);
      if (i < 0) i = 0;
      const j = i + (dir === 'prev' ? -1 : 1);
      if (j < 0 || j >= list.length) return;
      sbSiblingGo(list[j].id);
    }
    function sbFormReset() {
      state.sb.form = { title: '', script_text: '', style: '',
                        ratio: '9:16', black_first: false, series_id: 0, script_id: 0,
                        theme_id: 0 };
    }
    // 新建/编辑作品弹窗(编辑时带 id, 保存走 update)
    function sbProjOpen(p) {
      sbFormReset();
      sbScriptsLoad();
      // 第二十七批: 题材下拉要有内置题材可选
      if (!(state.sb.prGroups || []).length) sbLoadProfiles();
      if (p) state.sb.form = { title: p.title || '', script_text: p.script_text || '',
                               style: p.style || '', ratio: p.ratio || '9:16',
                               black_first: !!p.black_first, theme_id: 0,
                               series_id: Number(p.series_id || 0),
                               script_id: Number(p.script_id || 0) };
      state.sb._projEditId = p ? p.id : 0;
      state.sb.dlg = true;
    }
    async function sbProjSave() {
      const f = state.sb.form;
      const title = (f.title || '').trim();
      if (!title) return toast('请填写作品名称', 'warn');
      if ((f.script_text || '').length > 10000) return toast('剧本文案最长 10000 字', 'warn');
      if ((f.style || '').length > 200) return toast('画面风格最长 200 字', 'warn');
      const editing = state.sb._projEditId;
      state.sb.dlgSaving = true;
      const sid = Number(f.series_id || 0);
      const r = editing
        ? await callApi('sb_update_project', editing, f.title.trim(), f.script_text || '',
                        f.style || '', f.ratio, !!f.black_first, sid)
        : await callApi('sb_create_project', f.title.trim(), f.script_text || '',
                        f.style || '', f.ratio, !!f.black_first,
                        Number(f.script_id || 0), sid);
      state.sb.dlgSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.sb.dlg = false;
      toast(r.msg || (editing ? '作品已保存' : '作品已创建'), 'success');
      if (editing) {
        if (state.sb.id === editing) { state.sb.form = { ...state.sb.form }; sbLoadDetail(editing); }
        else sbList();
      } else {
        const nid = (r.data && r.data.id) || 0;
        // 第二十七批: 新建时选了题材 → 创建后立刻整套套上
        // (画面风格 / 角色·场景·道具基准图模板 / 首帧·视频提示词前后缀)
        const tid = Number(f.theme_id || 0);
        if (tid && nid) {
          const tp = (state.sb.prRows || []).find(x => Number(x.id) === tid);
          const tstyle = tp ? String((tp.slots || {}).style || '') : '';
          const tr = await callApi('sb_prompt_profile_apply', tid, nid);
          if (!tr.ok) toast(tr.msg || '题材套用失败', 'warn');
          else if (tstyle && (f.style || '').trim() && (f.style || '').trim() !== tstyle) {
            // 用户在弹窗里手改过风格 → 尊重用户的手改
            await callApi('sb_update_project', nid, f.title.trim(), f.script_text || '',
                          f.style, f.ratio, !!f.black_first, sid);
          }
        }
        // 第二十三批: 从「剧集工作台」新建的一集 → 直接进这一集的工作台
        // (竞品同款: 建集 → 进该集写剧本拆镜); 其他入口维持原样。
        if (state.page === 'sb_series') {
          goPage('sb');
          sbSeriesOvLoad();
        }
        sbOpen(nid);    // 新建完直接进工作台
      }
    }
    async function sbOpen(id) {
      if (!id) return;
      const sb = state.sb;
      if (sb.id !== id) sb._formSync = 0;      // 换作品打开时强制同步一次编辑表单
      sb.id = id;
      sb.view = 'work';
      await sbLoadDetail(id);
    }
    async function sbLoadDetail(id) {
      const sb = state.sb;
      sb.detailLoading = true;
      const r = await callApi('sb_project_detail', id);
      sb.detailLoading = false;
      if (!r.ok) { toast(r.msg || '作品读取失败', 'error'); sb.view = 'list'; sbList(); return; }
      if (r.data && r.data.project && r.data.project.id === sb.id) {
        sb.proj = r.data.project;
        sb.assets = r.data.assets || [];
        sb.shots = r.data.shots || [];
        sb.orch = Object.assign(sb.orch, r.data.orch || {});   // 一键成片编排态(轮询兜底刷新)
        // 首次进工作台时把作品信息同步进编辑表单(轮询刷新不覆盖用户正在改的表单)
        if (sb._formSync !== sb.id) {
          sb._formSync = sb.id;
          sb.form = { title: sb.proj.title || '', script_text: sb.proj.script_text || '',
                      style: sb.proj.style || '', ratio: sb.proj.ratio || '9:16',
                      black_first: !!sb.proj.black_first,
                      script_id: Number(sb.proj.script_id || 0) };
        }
        // 资产图 / 分镜参考图 / 首帧图 / 视频首帧缩略懒加载
        sb.assets.forEach(a => { if (a.image_path) sbThumb(a.image_path); });
        sb.shots.forEach(s => {
          (sbShotRefsOf(s) || []).forEach(p => sbThumb(p));
          if (s.first_frame) sbThumb(s.first_frame);
          if (s.video_path) sbVThumb(s.video_path);
        });
        sbSiblingsLoad(id);
        sbGridsLoad(id);
      }
    }
    function sbBackList() {
      state.sb.view = 'list';
      state.sb.id = 0;
      state.sb.proj = null;
      sbList();
    }
    function sbDel(p) {
      askConfirm({ title: '删除作品', danger: true, okText: '删除',
        message: '删除「' + (p.title || '未命名作品') + '」?\n作品下的全部分镜、资产记录将一并删除(已生成的视频文件保留在下载目录)。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('sb_delete_project', p.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('作品已删除', 'info');
          if (state.sb.id === p.id) { state.sb.id = 0; state.sb.view = 'list'; state.sb.proj = null; }
          sbList();
        });
    }
    // 2026-12-22(第十二批): 作品比例"全片锁定" ——
    //   客户反馈"三个分镜生成的视频, 有竖屏有横屏"。根因: 作品头的比例随时能改,
    //   改完只影响**之后**新发起的镜, 已经出片的镜保持旧比例 → 同一个作品出现两种比例。
    //   现在只要有镜已经出片 / 在队列里, 比例就锁死: 界面改成只读, 保存也拦一道。
    function sbRatioLocked() {
      const shots = (state.sb && state.sb.shots) || [];
      return shots.filter(s => s.status === 'done' || s.status === 'queued'
                            || s.status === 'processing').length;
    }
    // 2026-12-22(第十四批): 表格视图与卡片视图共用一个文案函数
    //   (原来一个叫「发起」一个叫「发起视频」, 同一个动作两个名字)
    // 画布工具条「⋯ 更多」(第十五批):
    //   原来用 <details> 做下拉, 结果浏览器把 details 的内容单独当成一层,
    //   整个菜单被画布舞台(排在后面的兄弟节点)整片盖住 —— 客户看得见「⋯ 更多」却点不到。
    //   现在改成普通 div + v-if, 层级完全自己说了算。
    //   点完里面的动作自动收起 / 点外面收起 / Esc 收起, 都不会一直挂着挡页面。
    let _cvMoreBound = false;
    function cvMoreToggle() {
      state.cv.moreOpen = !state.cv.moreOpen;
    }
    function cvMoreClose() {
      state.cv.moreOpen = false;
    }
    function cvMoreBind() {
      if (_cvMoreBound) return;
      _cvMoreBound = true;
      document.addEventListener('click', (e) => {
        if (!state.cv.moreOpen) return;
        const box = document.querySelector('.cv-more');
        if (box && box.contains(e.target)) return;
        state.cv.moreOpen = false;
      }, true);
      document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        if (!state.cv.moreOpen) return;
        if (document.querySelector('.modal-mask')) return;   // 弹窗在上层, Esc 先关弹窗
        state.cv.moreOpen = false;
      });
    }
    function sbShotVidLabel(s) {
      return (s && s.video_path) ? '重新出片' : '出这一镜';
    }
    function sbRatioCn() {
      const r = ((state.sb && state.sb.proj && state.sb.proj.ratio)
                 || (state.sb && state.sb.form && state.sb.form.ratio) || '9:16');
      return r === '16:9' ? '16:9 横屏' : '9:16 竖屏';
    }
    function sbRatioLockTip() {
      const n = sbRatioLocked();
      if (!n) return '全片统一这个比例, 每一镜都按它生成';
      return ('已有 ' + n + ' 镜按 ' + sbRatioCn() + ' 生成, 改比例会造成全片不一致; 如需换比例请新建作品');
    }
    // 工作台头部保存(标题/风格/比例/黑屏起手, 剧本正文弹窗也走这里)
    async function sbProjSaveHead() {
      const sb = state.sb;
      const f = sb.form;
      const title = (f.title || '').trim();
      if (!title) return toast('作品名称不能为空', 'warn');
      // 2026-12-22(第十二批): 已出片的作品不许改比例(防同一作品出现两种比例)
      const curRatio = (sb.proj && sb.proj.ratio) || '';
      if (curRatio && f.ratio && f.ratio !== curRatio && sbRatioLocked() > 0) {
        return toast(sbRatioLockTip(), 'warn');
      }
      if ((f.style || '').length > 200) return toast('画面风格最长 200 字', 'warn');
      if ((f.script_text || '').length > 10000) return toast('剧本文案最长 10000 字', 'warn');
      sb.saving = true;
      const r = await callApi('sb_update_project', sb.id, title, f.script_text || '',
                              f.style || '', f.ratio, !!f.black_first);
      sb.saving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('作品信息已保存', 'success');
      sbLoadDetail(sb.id);
    }
    // 剧本正文弹窗打开时同步一次当前正文(打开瞬间, 不覆盖之后的编辑)
    function sbScriptOpen() {
      state.sb.form.script_text = (state.sb.proj && state.sb.proj.script_text) || '';
      state.sb.scriptDlg = true;
    }

    // 单作品分镜硬上限(服务端 storyboard_store.py MAX_SHOTS=30), 前端必须跟住,
    //   否则客户点"免费拆镜"跑到一半才被服务端拒绝。
    const SB_MAX_SHOTS = 30;
    // ── 免费按标点拆镜(2026-11-26, 映刻同款思路; 纯前端正则切分零成本) ──
    // 句末标点/分号/换行后切分, 每句一镜; 秒数按目标总时长均分并钳到 4~15s
    // (豆包单镜 4~15s、H3 固定 15s, 单镜硬上限 15s)。
    function sbSplitSentences(text) {
      return String(text || '').split(SB_SPLIT_RX)
        .map(s => s.replace(/\s+/g, ' ').trim())
        .filter(s => s && /[\u4e00-\u9fa5a-zA-Z0-9]/.test(s));
    }
    function sbSplitPreview() {
      const sb = state.sb;
      const parts = sbSplitSentences((sb.proj && sb.proj.script_text) || '');
      const n = parts.length;
      // 每镜独立成片(豆包物理出片 15 秒) → 每镜默认 15 秒, 镜数即总长。
      // 不再按目标总时长均分(均分正是把每镜压成 2~3 秒的根因)。
      const per = n ? 15 : 0;
      return { n, per, first: parts[0] || '' };
    }
    function sbSplitOpen() {
      const sb = state.sb;
      if (sb.orch.running) return toast('一键成片进行中, 暂不能拆镜', 'warn');
      const text = ((sb.proj && sb.proj.script_text) || '').trim();
      if (!text) return toast('还没有剧本正文, 先在工作台头部「剧本正文」填写', 'warn');
      if (!sbSplitSentences(text).length) return toast('剧本正文没有可拆分的句子(需要有句读/换行)', 'warn');
      const queued = sb.shots.filter(s => s.status === 'queued').length;
      if (queued) return toast('有 ' + queued + ' 镜还在视频队列中, 等它们完成后再拆镜, 否则在途任务会作废', 'warn');
      // 2026-12-21(审查 P0-1): 真实正文一拆动辄 80~500 句, 而服务端单作品**硬上限 30 镜**
      //   (storyboard_store.py MAX_SHOTS=30)。原来这里直接弹一句"请把剧本按段落拆短些"——
      //   客户根本不知道要在哪操作, 免费拆镜这条路等于死胡同。
      //   现在打开弹窗就把超限摆出来, 并给出**真能落地**的降级: 只拆前 30 句成镜,
      //   剩下的句子原样留在正文里(不删正文!), 可以新建作品接着拆。
      const n = sbSplitSentences(text).length;
      sb.splitOver = n > SB_MAX_SHOTS
        ? { total: n, keep: SB_MAX_SHOTS, rest: n - SB_MAX_SHOTS }
        : null;
      sb.splitDlg = true;
    }

    // ── 工作台「现在第几步」条(2026-12-21 审查 P1-3) ──────────────────
    // 剧本分镜工作台顶部原来只有一堆按钮, 客户不知道自己"现在该做哪一步 / 上一步去哪"。
    // 这里按**真实数据**算出当前步, 顶部一条把「第 N/5 步 + 这一步要做什么 + 上一步」说清。
    // ═══ 主流程 5 阶段(2026-12-22 第十一批) ═══
    // 客户从 4 个入口进来(短剧/漫剧 / 剧本分镜 / 分镜画布 / 带货探店), 以前每页各摆各的一套步骤词,
    //   互相看不懂, 也说不清彼此是什么关系。现在全站统一成同一条主线:
    //   ① 定内容 → ② 拆分镜 → ③ 配素材 → ④ 逐镜出片 → ⑤ 导出成片
    // 收费口径也统一 4 档: 免费 / 用豆包额度 / 扣算力 / 免费或扣算力。
    //   免费 = 完全不扣; 用豆包额度 = 花你自己豆包账号的额度(不扣服务器算力); 扣算力 = 扣服务器余额。
    const FLOW_MAIN = [
      { key: 'content', no: 1, title: '定内容',   desc: '写脚本 / 大纲 / 正文 / 卖点 —— 内容定下来才能往下走' },
      { key: 'split',   no: 2, title: '拆分镜',   desc: '把内容切成一句一镜, 后面每镜单独出一条视频' },
      { key: 'asset',   no: 3, title: '配素材',   desc: '角色 / 场景 / 道具 / 参考图 —— 形象统一, 出片更稳' },
      { key: 'video',   no: 4, title: '逐镜出片', desc: '每一镜单独生成一条视频, 队列自动往下跑' },
      { key: 'export',  no: 5, title: '导出成片', desc: '拼成一条完整视频 / 导出剪映草稿, 本地完成' }
    ];
    const FLOW_FEE = {
      free: '免费',
      dou: '用豆包额度',
      pow: '扣算力',
      mix: '免费或扣算力'
    };
    // 剧本分镜工作台的 5 步 —— 与上面主线一一对应, 顺序也一致
    const SB_WF_STEPS = [
      { key: 'text',  title: '定内容',   tip: '写剧本正文 —— 一句一镜就靠它, 全免费' },
      { key: 'split', title: '拆镜',   tip: '按标点拆免费零扣费; AI 分镜更准但要扣算力' },
      { key: 'mat',   title: '配素材',   tip: '给每镜补画面描述 / 角色 / 参考图, 出片更稳' },
      { key: 'video', title: '逐镜出片', tip: '每镜一条, 默认花你自己豆包账号的额度; 换 H3/Seedance 才扣算力' },
      { key: 'exp',   title: '导出成片', tip: '拼成整条视频 / 导出剪映草稿, 本地完成全免费' }
    ];
    // 收费角标统一取值(全站 4 个创作页共用): 免费 / 用豆包额度 / 扣算力 / 免费或扣算力
    function flowFee(kind) { return FLOW_FEE[kind] || ''; }
    // 阶段号 → 阶段名(模板里显示"第 N 阶段 · XXX")
    function flowPhaseName(no) {
      const p = (FLOW_MAIN || []).find(x => x.no === Number(no));
      return p ? p.title : '';
    }
    // 2026-12-22(第十五批): 全局主线进度条 ——
    //   让客户在任何页面都看得见"整条流程走到哪、现在该做什么", 不用自己猜下一步。
    //   manga / sb / canvas / dsd 这四页自己已经有流程条, 就不重复显示。
    //   每个阶段的"主场页": content→短剧/漫剧, split→剧本分镜, asset→分镜画布,
    //   video→豆包视频, export→视频拼接。点阶段名直接跳过去。
    const MAIN_STAGE_HOME = { content: 'manga', split: 'sb', asset: 'canvas', video: 'video', export: 'merge' };
    // 每页属于主线的哪一步 + 一句话「现在该做」。
    //   拿不准的页面就不挂主线进度条 —— 宁可少显示一条, 也不要给客户错的指引。
    const PAGE_MAIN = {
      // ① 定内容
      copywriter: { stage: 'content', now: '先把文案写出来' },
      novel: { stage: 'content', now: '先把正文写出来' },
      legal: { stage: 'content', now: '先把问题写清楚' },
      svparse: { stage: 'content', now: '先选一条要拆解的视频' },
      remake: { stage: 'content', now: '先选一条要复刻的视频' },
      drama: { stage: 'content', now: '先选一部要二创的剧' },
      vtpl: { stage: 'content', now: '先挑一个视频模板' },
      // ③ 配素材 —— 图片 / 形象 / 音频 都是素材, 素材齐了出片才稳
      image: { stage: 'asset', now: '写好画面提示词 → 生成, 图片存进素材库' },
      ai_image: { stage: 'asset', now: '写好画面提示词 → 生成, 图片存进素材库' },
      ai_xcdh_img: { stage: 'asset', now: '写好画面提示词 → 生成, 图片存进素材库' },
      rb_image: { stage: 'asset', now: '写好画面提示词 → 生成, 图片存进素材库' },
      rb_intl_image: { stage: 'asset', now: '写好画面提示词 → 生成, 图片存进素材库' },
      ai_dh: { stage: 'asset', now: '选好形象与声音 → 生成数字人视频' },
      ai_music: { stage: 'asset', now: '写好曲风提示词 → 生成, 音频下载到本机' },
      // ④ 逐镜出片
      video: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      bv: { stage: 'video', now: '先选卡片, 再批量出片' },
      rb_cn: { stage: 'video', now: '先把 RB 账号填好, 再去批量出片' },
      rb_video: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      rb_intl: { stage: 'video', now: '先把 RB 国际版账号填好, 再去批量出片' },
      rb_intl_video: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_xcdh: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_agnes: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_db_guest: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_h3: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_h3s: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_h3s25: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_h3s26: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_happywan: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      ai_pixverse: { stage: 'video', now: '写好提示词 → 提交, 出片自动下载到本机' },
      // ⑤ 导出成片
      merge: { stage: 'export', now: '选好片段 → 开始拼接' },
    };
    function pageMain(p) {
      const m = PAGE_MAIN[p];
      if (!m) return null;
      const st = (FLOW_MAIN || []).find(x => x.key === m.stage);
      if (!st) return null;
      return { stage: m.stage, no: st.no, now: m.now,
               home: MAIN_STAGE_HOME[m.stage] || '', stages: FLOW_MAIN };
    }
    function mainGo(stage) {
      const home = MAIN_STAGE_HOME[stage] || '';
      if (home) goPage(home);
    }
    // 跨页接力(2026-12-22 第十一批): 跳页时把"从哪来 / 已经做了什么 / 下一步做什么"带过去。
    // 只写前端 state —— 不调接口、不落库、不动任何计费或退款语义。
    function setHandoff(from, fromLabel, what, next, actText, act) {
      state.handoff = { from: from || '', fromLabel: fromLabel || '', what: what || '',
                        next: next || '', actText: actText || '', act: act || null };
    }
    function handoffClose() { state.handoff = null; }
    function sbSplitCount() {
      return sbSplitSentences((state.sb.proj && state.sb.proj.script_text) || '').length;
    }
    function sbStepNow() {
      const sb = state.sb;
      const shots = sb.shots || [];
      const text = (sb.proj && sb.proj.script_text) || '';
      let no = 1;
      if (text.trim() && !shots.length) no = 2;
      else if (shots.length && shots.some(s => !(s.visual_prompt || s.description || '').trim())) no = 3;
      else if (shots.length && shots.some(s => s.status !== 'done' || !s.video_path)) no = 4;
      else if (shots.length) no = 5;
      else no = 1;
      const st = SB_WF_STEPS[no - 1];
      // 2026-12-22(第十一批): 结论条补三样 —— 现在什么状态 / 本步收不收钱 / 下一步点哪个。
      //   状态和收费都按真实数据算, 不写死; 点一下直接到那一步该干的事。
      const doneCnt = shots.filter(s => s.status === 'done' && s.video_path).length;
      const stateText = no === 1 ? (text.trim() ? '正文已写好, 可以拆镜' : '还没写正文')
        : no === 2 ? '还没拆镜'
        : no === 3 ? (shots.length + ' 镜里还有画面没写全')
        : no === 4 ? ('已出 ' + doneCnt + ' / ' + shots.length + ' 镜')
        : '全部出完, 可以导出';
      const fee = no === 1 ? '免费'
        : no === 2 ? '免费拆镜零扣费(想更准可用 AI 分镜, 扣算力)'
        : no === 3 ? '免费(自动出概念图按张扣算力)'
        : no === 4 ? '默认花你自己豆包账号的额度; 换 H3/Seedance 才扣算力'
        : '免费';
      // 角标用哪一档(全站统一取值): free / dou / pow / mix
      const feeKind = no === 2 ? 'mix' : (no === 4 ? 'dou' : 'free');
      const actText = no === 1 ? '写剧本正文'
        : no === 2 ? '免费拆镜'
        : no === 3 ? '去看分镜卡片'
        : no === 4 ? '逐镜批量出片'
        : '导出剪映草稿';
      const act = function () {
        if (no === 1) { sbScriptOpen(); return; }
        if (no === 2) { sbSplitOpen(); return; }
        if (no === 3) {
          sb.view = 'work';
          const el = document.querySelector('.sb-shots');
          if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
          toast('在下面每镜卡片里补画面描述 / 参考图', 'info');
          return;
        }
        if (no === 4) { sbShotsVideoAll(); return; }
        sbJyOpen();
      };
      return { no: no, total: SB_WF_STEPS.length, title: st.title, tip: st.tip,
               state: no >= 5 ? 'done' : (no === 4 ? 'doing' : 'todo'),
               stateText: stateText, fee: fee, feeKind: feeKind, actText: actText, act: act };
    }
    function sbGoPrev() {
      const sb = state.sb;
      const cur = sbStepNow();
      if (cur.no <= 1) return toast('已经是第 1 步(定内容)了', 'info');
      const prev = SB_WF_STEPS[cur.no - 2].key;
      if (prev === 'text') { sbScriptOpen(); return; }
      if (prev === 'split') { sbSplitOpen(); return; }
      // 第 3/4 步都在分镜卡片区, 直接滚到那里并说清要做什么
      sb.view = 'work';
      const el = document.querySelector('.sb-shots');
      if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      toast(prev === 'mat'
        ? '上一步: 配素材 —— 在下面每镜卡片里补画面描述 / 参考图'
        : '上一步: 逐镜出片 —— 在每镜卡片上点「生成视频」', 'info');
    }
    // 2026-12-21(审查 P0-1): 超过 30 句时**不再直接失败**, 给"只拆前 30 句"的降级:
    //   剩下的句子原样留在正文里(正文一个字都不删), 客户可以新建作品接着拆。
    async function sbSplitGo(opts) {
      const sb = state.sb;
      const o = opts || {};
      const parts = sbSplitSentences((sb.proj && sb.proj.script_text) || '');
      if (!parts.length) { sb.splitDlg = false; return toast('剧本正文没有可拆分的句子', 'warn'); }
      let keep = parts;
      let rest = 0;
      if (parts.length > SB_MAX_SHOTS) {
        if (o.mode !== 'first') {
          // 还没确认 → 把情况摆出来(弹窗里的 .split-over 块), 等客户点"只拆前 30 句"
          sb.splitOver = { total: parts.length, keep: SB_MAX_SHOTS, rest: parts.length - SB_MAX_SHOTS };
          return;
        }
        keep = parts.slice(0, SB_MAX_SHOTS);
        rest = parts.length - SB_MAX_SHOTS;
      }
      sb.splitOver = null;
      const pv = sbSplitPreview();
      const per = pv.per;
      sb.splitBusy = true;
      try {
        // 覆盖式重建: 先清空旧镜(打开弹窗时已拦在途任务), 再逐句落镜
        for (const s of [...sb.shots]) await callApi('sb_delete_shot', s.id);
        let added = 0, lastErr = '';
        for (let i = 0; i < keep.length; i++) {
          const r = await callApi('sb_add_shot', sb.id, {
            shotNo: 'S' + (i + 1), size: '中景', camera: '固定', duration: per,
            description: keep[i], visualPrompt: keep[i], dialogue: '', refs: [] });   // 2026-12-20: 顺手把这一句也填进"画面提示词", 客户不用再一镜一镜手敲
          if (r.ok) added++; else lastErr = r.msg || '写入失败';
        }
        sb.splitDlg = false;
        sb.splitBusy = false;
        if (!added) return toast('拆镜失败: ' + (lastErr || '未知错误'), 'error');
        toast('已按标点拆出 ' + added + ' 镜, 每镜 ' + sbDurText(per) + 's'
              + (lastErr ? '(' + (keep.length - added) + ' 句写入失败: ' + lastErr + ')' : '')
              + (rest ? ('。正文还有 ' + rest + ' 句没拆(单作品上限 ' + SB_MAX_SHOTS + ' 镜), 正文原样保留, 可新建作品接着拆') : ''),
              'success');
        sbLoadDetail(sb.id);
      } catch (e) {
        sb.splitBusy = false;
        toast('拆镜异常: ' + ((e && e.message) || e), 'error');
      }
    }

    // ── 一键批量匹配 @素材(2026-11-26, 免费): 扫每镜文本里的 @资产名,
    //    把有基准图的资产图自动挂成该镜参考图(≤9 张, 已挂不重复)。
    //    令牌口径与服务端 expand_refs 同款: @后到空白/逗句标点为止(≤30字),
    //    精确同名才算命中(@林烟然拿起 不算, 与服务端展开行为一致) ──
    // @引用 token 口径 —— 2026-11-29 与服务端 expand_refs / 服务端 StoryboardAi
    // 完全统一(分隔符集 + 30 字上限 + 数字负向断言)。
    // 原来客户端三处正则各不相同(体检那处还多排除 : ( ) 等), 同一段文本在
    // "体检"与"实际展开"判定不一致 → 体检误报「N 处 @引用找不到对应资产」。
    const SB_REF_RX = /@[^@\s,，。;；!！?？、:："'()（）]{1,30}(?![0-9])/g;
    // @引用占位词还原(与服务端 StoryboardAi::normalizeRefs 同口径):
    // 模型爱把协议示例词("@角色名: 林烟然")照抄, 客户端 token 在冒号处截断 →
    // 只剩 "@角色名", 体检误报「找不到对应资产」并阻断一键成片。
    // 这里按已知资产名把占位词形式还原成 "@真实名"。
    // 占位词形式: "@角色名: 林烟然站在街头" —— 通用 token 正则在冒号处就截断了,
    // 必须先整体吃掉「@占位词 + 冒号 + 名字」, 再按已知资产名还原。
    const SB_REF_PLACEHOLDER_RX = /@(角色名|场景名|道具名|资产名|人物名|地点名)\s*[:：]?\s*([^\s,，。;；!！?？、:："'()（）]{1,30})/g;
    function sbRefNormalize(text, names) {
      if (!text || !text.includes('@')) return text;
      const list = names instanceof Set ? Array.from(names) : (names || []);
      const longestPrefix = (rest) => {
        let best = '';
        for (const n of list) {
          if (n && rest.startsWith(n) && n.length > best.length) best = n;
        }
        return best;
      };
      // ① 占位词形式 → 还原成 @真实名(查不到就退化成普通文字)
      let out = text.replace(SB_REF_PLACEHOLDER_RX, (m0, ph, rest) => {
        const best = longestPrefix(rest);
        return best ? '@' + best + rest.slice(best.length) : rest;
      });
      // ② 普通形式 → 按最长资产名前缀切分(「@林烟然拿着伞」→ "@林烟然" + "拿着伞")
      //    查不到资产的 token **原样保留**(不能去掉 @)—— 否则正文里的邮箱
      //    (test@example.com)会被改写成 testexample.com, 属用户文本被篡改。
      out = out.replace(SB_REF_RX, (tok) => {
        const nm = tok.slice(1);
        if (nm === '上一镜头尾帧') return tok;
        const best = longestPrefix(nm);
        return best ? '@' + best + nm.slice(best.length) : tok;
      });
      return out;
    }
    // 一键给无图资产生成基准图(2026-11-29): AI 分镜产出的资产没有图,
    // 「匹配@素材」无事可做 → 客户以为匹配成功但素材没发给豆包。这里提供一条直达路径。
    async function sbGenAssetImages() {
      const sb = state.sb;
      if (sb.assetImgBusy) return;
      const noImg = sb.assets.filter(a => !a.image_path).length;
      if (!noImg) return toast('所有资产都已有基准图', 'info');
      const yes = await askConfirm({
        title: '一键补齐资产基准图', okText: '开始生成',
        message: '有 ' + noImg + ' 个资产还没有基准图。\n\n'
                 + '会用 AI 绘图(云端出图)逐张生成基准图, 完成后自动存进资产库'
                 + '(角色/场景/道具卡片上可见), 发起视频时作为参考图使用。\n'
                 + '本操作按张扣算力(每张一个基准图), 不占豆包账号额度, 可后台运行。\n\n确认生成?' });
      if (!yes) return;
      sb.assetImgBusy = true;
      try {
        // 2026-12-08: 改为异步队列 —— 立即返回, 每张完成由 asset_image_settled
        // 事件刷新资产卡片; 不再让 UI 卡十几分钟等循环同步出图。
        const r = await callApi('sb_gen_asset_images', sb.id);
        if (!r.ok) { toast(r.msg || '生成失败', 'error'); return; }
        await sbLoadDetail(sb.id);
        toast(r.msg || '已加入队列', 'success');
      } finally {
        sb.assetImgBusy = false;
      }
    }

    // 单个资产补基准图(2026-12-08): 卡片「补基准图」→ AI 异步生成, 完成后自动回显
    // 2026-12-22(第十三批): 这条按张扣算力, 原来没有在途锁 → 往返窗口内双击 = 两次请求两次扣费。
    //   只加锁: 接口名/入参/计费口径一个都不动。
    async function sbGenOneAssetImage(a) {
      const sb = state.sb;
      if (!a || a.img_task_id) return;
      if (sb.assetImgBusy[a.id]) return toast('正在生成中, 请勿重复点击', 'warn');
      if (!(a.visual_prompt || a.description)) {
        return toast('该资产没有视觉提示词/描述, 先点「编辑」补充后再生成', 'warn');
      }
      const yes = await askConfirm({
        title: '补基准图', okText: '开始生成',
        message: '会用 AI 绘图(云端出图)为 @' + a.name + ' 生成一张基准图。\n\n'
                 + '按张扣算力, 不占豆包账号额度; 完成后自动显示在资产卡片上。' });
      if (!yes) return;
      sb.assetImgBusy[a.id] = 1;
      try {
        const r = await callApi('sb_gen_asset_image', a.id);
        if (!r.ok) return toast(r.msg || '生成失败', 'error');
        toast(r.msg || '已加入队列', 'success');
        sbLoadDetail(sb.id);
      } finally { delete sb.assetImgBusy[a.id]; }
    }

    async function sbMatchAssetsAll() {
      const sb = state.sb;
      if (sb.matchBusy) return;
      if (!sb.shots.length) return toast('还没有分镜, 先拆镜或 AI 分镜', 'warn');
      const byName = {};
      for (const a of sb.assets) {
        if (a.name && !(a.name in byName)) byName[a.name] = a;   // 同名取先建的
      }
      if (!Object.keys(byName).length) return toast('资产库为空, 先添加角色/场景/道具', 'warn');
      const plan = [];
      const hitAssets = new Set();
      for (const s of sb.shots) {
        if (s.status === 'queued') continue;                    // 在途镜不动
        const text = sbRefNormalize((s.visual_prompt || '') + ' ' + (s.description || ''),
                                    Object.keys(byName));
        const have = sbShotRefsOf(s);
        const adds = [];
        const toks = text.match(SB_REF_RX) || [];
        for (const raw of toks) {
          const nm = raw.slice(1).trim();
          if (nm === '上一镜头尾帧') continue;
          // 前缀匹配(与体检/展开同口径): "@林烟然拿着伞" → 资产 "林烟然"
          let key = nm, a = byName[nm];
          if (!a) {
            let best = '';
            for (const n of Object.keys(byName)) {
              if (n && nm.startsWith(n) && n.length > best.length) best = n;
            }
            if (best) { key = best; a = byName[best]; }
          }
          if (!a || !a.image_path || have.includes(a.image_path) || adds.includes(a.image_path)) continue;
          if (have.length + adds.length >= 9) break;
          adds.push(a.image_path);
          hitAssets.add(key);
        }
        if (adds.length) plan.push({ s, refs: [...have, ...adds] });
      }
      if (!plan.length) {
        // 2026-11-29: 一件事都没有时, 分清两种原因并给出可操作的下一步 ——
        // 客户反馈"匹配了但发起视频没素材", 实际是 AI 产出的资产压根没有基准图,
        // 匹配无事可做。这里点名缺哪些图, 并直接把资产编辑弹窗打开。
        const noImg = Object.keys(byName).filter(nm => !byName[nm].image_path);
        if (noImg.length) {
          const first = noImg[0];
          const a0 = byName[first];
          const yes = await askConfirm({
            title: '没有可挂的参考图', okText: '去补基准图',
            message: '这些资产还没有基准图, 发起视频时不会作为参考图发给豆包:\n'
                     + noImg.slice(0, 8).join('、') + (noImg.length > 8 ? ' 等' : '') + '\n\n'
                     + '给资产补一张基准图(本机图片)后, 再点「匹配@素材」即可自动挂到分镜。\n'
                     + '现在去编辑「' + first + '」吗?' });
          if (yes) {
            sb.assetTab = a0.kind || sb.assetTab;
            sbAssetOpen(sb.assetTab, a0, true);
          }
          return;
        }
        return toast('没有可新挂的参考图(引用过的资产图都已挂)', 'warn');
      }
      const imgN = plan.reduce((t, p) => t + (p.refs.length - sbShotRefsOf(p.s).length), 0);
      // 有图但部分资产缺图 → 一并告知, 免得客户以为"匹配了全部"
      const missImg = Object.keys(byName).filter(nm => !byName[nm].image_path);
      const yes = await askConfirm({ title: '批量匹配 @素材', okText: '匹配 ' + imgN + ' 张',
        message: '扫出 ' + plan.length + ' 镜引用了 ' + hitAssets.size + ' 个有基准图的资产, '
                 + '将自动挂 ' + imgN + ' 张参考图(每镜上限 9 张, 已挂的不会重复)。'
                 + (missImg.length
                   ? '\n\n注意: ' + missImg.slice(0, 8).join('、')
                     + (missImg.length > 8 ? ' 等' : '') + ' 这些资产还没有基准图, 不会被挂上。'
                   : '')
                 + '\n\n确认匹配?' });
      if (!yes) return;
      sb.matchBusy = true;
      let okN = 0, lastErr = '';
      for (const p of plan) {
        const r = await callApi('sb_shot_refs', p.s.id, p.refs);
        if (r.ok) okN++; else lastErr = r.msg || '写入失败';
      }
      sb.matchBusy = false;
      sbLoadDetail(sb.id);
      if (!okN) return toast('匹配失败: ' + (lastErr || '未知错误'), 'error');
      toast('已为 ' + okN + ' 镜自动挂参考图' + (lastErr ? '(' + lastErr + ')' : '')
            + (missImg.length ? '; ' + missImg.length + ' 个资产缺基准图未挂上' : ''), 'success');
    }

    // ── 发起前全量体检(2026-11-26, 免费, 批量发起/一键成片共用) ──
    // 纯前端静态检查零成本: 空提示词 / @引用未定义 / 资产缺基准图 /
    // 首镜引用尾帧 / 时长越界, 分 blocker(阻断)与 warn(可继续)。
    function sbPreflightAll(skipEmpty) {
      const sb = state.sb;
      const errs = [], warns = [];
      if (!sb.shots.length && !skipEmpty)
        errs.push({ t: '还没有分镜', d: '先「按标点拆镜」或「AI 分镜」生成镜头再发起' });
      const names = new Set(sb.assets.map(a => a.name).filter(Boolean));
      const noImgNames = new Set(sb.assets.filter(a => a.name && !a.image_path).map(a => a.name));
      // @引用按最长资产名前缀匹配(2026-11-29): 模型常写 "@林烟然拿着伞",
      // 资产名其实是 "林烟然" —— token 边界吃到标点为止, 整串查不到会被
      // 误判成「@引用找不到对应资产」并阻断一键成片。
      // 口径与客户端 expand_refs(app/storyboard_store.py _match_asset_prefix)一致。
      const sbRefName = (tok) => {
        if (names.has(tok)) return tok;
        let best = '';
        for (const n of names) {
          if (n && tok.startsWith(n) && n.length > best.length) best = n;
        }
        return best;
      };
      let emptyPrompt = 0, badRef = 0, noImgRef = 0, prevFrameFirst = 0, badDur = 0, refAll = 0;
      for (const s of sb.shots) {
        if (!(s.visual_prompt || '').trim() && !(s.description || '').trim()) emptyPrompt++;
        const text = (s.visual_prompt || '') + ' ' + (s.description || '');
        const toks = sbRefNormalize(text, names).match(SB_REF_RX) || [];
        for (const raw of toks) {
          const nm = raw.slice(1);
          if (nm === '上一镜头尾帧') {
            refAll++;
            if (sb.shots[0] && sb.shots[0].id === s.id) prevFrameFirst++;
            continue;
          }
          const hit = sbRefName(nm);
          if (hit) {
            refAll++;
            if (noImgNames.has(hit)) noImgRef++;
            continue;
          }
          // 2026-11-29: 只把"像资产引用"的 token 算成坏引用。
          // 判据: 与某个已知资产名有前缀关系(像是引用了但资产被改名/删了),
          // 或整体就是资产名形态(短、无空格)。像邮箱(test@example.com)、
          // @某人 这类正文内容不算引用 —— 否则客户正文里写个邮箱就被判成
          // "找不到对应资产"并阻断一键成片。
          const looksLikeRef = names.size === 0
            ? false
            : (Array.from(names).some(n => n && nm.startsWith(n)))
              || (nm.length <= 12 && !/[\.\/\\]/.test(nm) && !/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$/.test(nm));
          if (looksLikeRef) badRef++;
          else refAll++;
        }
        const d = Number(s.duration);
        if (!(d >= 4 && d <= 15)) badDur++;
      }
      if (emptyPrompt) errs.push({ t: emptyPrompt + ' 镜画面描述和提示词都是空的', d: '空提示词发起视频会白耗一次生成, 先补齐内容' });
      if (badRef) errs.push({ t: badRef + ' 处 @引用找不到对应资产', d: '发起时无法展开成视觉描述, 检查资产名是否被改名/删除' });
      if (prevFrameFirst) warns.push({ t: '第一镜引用了 @上一镜头尾帧', d: '第一镜没有上一镜, 发起时会自动去掉该引用, 不影响生成' });
      if (noImgRef) warns.push({ t: noImgRef + ' 处引用的资产还没有基准图', d: '仍会以文字描述参与生成, 挂上基准图形象更统一' });
      if (badDur) warns.push({ t: badDur + ' 镜时长不在 4~15 秒内', d: '发起时会被自动钳到 4~15s(H3 固定 15s)' });
      if (refAll >= 20) warns.push({ t: '@引用较多(' + refAll + ' 处)', d: '引用越多提示词越长, 注意豆包提示词长度预算' });
      return { errs, warns };
    }
    function sbCheckGate(then, skipEmpty) {
      const sb = state.sb;
      const { errs, warns } = sbPreflightAll(skipEmpty);
      if (!errs.length && !warns.length) { then(); return; }
      sb.chkIssues = [...errs.map(x => ({ level: 'err', ...x })),
                      ...warns.map(x => ({ level: 'warn', ...x }))];
      sb.chkThen = then;
      sb.chkDlg = true;
    }
    function sbCheckGo() {
      const sb = state.sb;
      sb.chkDlg = false;
      const then = sb.chkThen;
      sb.chkThen = null;
      if (then) then();
    }


    // ── 资产库 ──
    function sbAssetsOf(kind) {
      return state.sb.assets.filter(a => a.kind === kind);
    }
    function sbAssetOpen(kind, a, pickImg) {
      state.sb.aForm = a
        ? { id: a.id, kind: a.kind, name: a.name || '', description: a.description || '',
            visual_prompt: a.visual_prompt || '', image_path: a.image_path || '' }
        : { id: 0, kind: kind || state.sb.assetTab, name: '', description: '',
            visual_prompt: '', image_path: '' };
      if (a && a.image_path) sbThumb(a.image_path);
      state.sb.aDlg = true;
      // 「补基准图」进来的: 直接把系统选图框拉起来, 少点一次
      if (pickImg) {
        Vue.nextTick(() => { sbAssetPickImg(); });
      }
    }
    async function sbAssetSave() {
      const sb = state.sb, f = sb.aForm;
      const name = (f.name || '').trim();
      if (!name) return toast('请填写资产名称', 'warn');
      if ((f.description || '').length > 400) return toast('描述最长 400 字', 'warn');
      if ((f.visual_prompt || '').length > 600) return toast('视觉提示词最长 600 字', 'warn');
      sb.aSaving = true;
      const r = f.id
        ? await callApi('sb_update_asset', f.id, name, f.description || '',
                        f.visual_prompt || '', f.image_path || '')
        : await callApi('sb_add_asset', sb.id, f.kind, name, f.description || '',
                        f.visual_prompt || '', f.image_path || '');
      sb.aSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      sb.aDlg = false;
      toast(f.id ? '资产已保存' : '资产已添加', 'success');
      sbLoadDetail(sb.id);
    }
    function sbAssetDel(a) {
      askConfirm({ title: '删除资产', danger: true, okText: '删除',
        message: '删除' + (SB_KIND_CN[a.kind] || '资产') + '「' + a.name + '」?\n分镜提示词里的 @' + a.name + ' 引用将无法展开, 已挂的参考图不受影响。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('sb_delete_asset', a.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('资产已删除', 'info');
          sbLoadDetail(state.sb.id);
        });
    }
    async function sbAssetPickImg() {
      const r = await callApi('pick_ref_images', false);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = ((r.data && r.data.items) || [])[0];
      if (!it) return;
      state.sb.aForm.image_path = it.path;
      sbThumb(it.path);
    }
    // 基准图模板预设(2026-11-26, 免费): 点选即填视觉提示词, 仍可手改
    function sbAssetTplPick(tpl) {
      state.sb.aForm.visual_prompt = tpl;
    }

    // ── 缩略图缓存(资产图/参考图 → dataURL; 分镜视频 → ffmpeg 首帧) ──
    async function sbThumb(path) {
      if (!path) return;
      const t = state.sb.thumbs;
      if (t[path] !== undefined) return;
      t[path] = '';
      const r = await callApi('read_image_dataurl', path);
      if (r.ok && r.data && r.data.url) t[path] = r.data.url;
      else delete t[path];   // 失败清掉占位, 下次渲染重试(文件稍后可用时不至于永久空白)
    }
    async function sbVThumb(path) {
      if (!path) return;
      const sb = state.sb;
      const t = sb.vthumbs;
      if (t[path] !== undefined || sb._vtBusy[path]) return;
      // 失败节流: 60s 内不重试, 防文件缺失/损坏时每 3s 轮询空跑 ffmpeg
      if (sb._vtFail[path] && Date.now() - sb._vtFail[path] < 60000) return;
      sb._vtBusy[path] = true;
      const r = await callApi('merge_thumb', path);
      sb._vtBusy[path] = false;
      if (r.ok && r.data && (r.data.url || r.data.dataurl)) {
        delete sb._vtFail[path];
        t[path] = r.data.url || r.data.dataurl;
      } else {
        sb._vtFail[path] = Date.now();
      }
    }

    // ── 分镜时间线 ──
    function sbShotRefsOf(s) {
      try { return JSON.parse(s.refs_json || '[]') || []; }
      catch (e) { return []; }
    }
    // 总览表用: 把一镜里 @引用到的资产按 角色/场景/道具 归类。
    // 口径与「匹配@素材」完全一致(最长资产名前缀切分), 免得表里显示的和
    // 实际挂上的参考图对不上。
    // 第二十三批: 本镜「挂接的资产」名单(AI 分镜给的, 结构化, 不靠文本 @名字)。
    function sbShotAssetNames(s) {
      try { return JSON.parse((s && s.assets_json) || '[]') || []; }
      catch (e) { return []; }
    }
    const _sbOvCache = { key: '', map: {} };
    function sbShotAssets(s) {
      const sb = state.sb;
      // key 必须含镜头正文: 改了某镜的提示词/画面描述后, 表里的资产 tag 要跟着重算,
      // 只用 shots.length 会在改稿后显示陈旧结果。
      const key = sb.id + '|' + sb.assets.map(a => a.id + ':' + a.name + ':' + a.kind).join(',')
                 + '|' + sb.shots.map(x => x.id + ':' + (x.visual_prompt || '')
                                       + ':' + (x.description || '')
                                       + ':' + (x.assets_json || '')).join('|');
      if (_sbOvCache.key === key) return _sbOvCache.map[s.id] || { role: [], scene: [], prop: [] };
      const byName = {};
      for (const a of sb.assets) if (a.name && !(a.name in byName)) byName[a.name] = a;
      const names = Object.keys(byName);
      const map = {};
      for (const sh of sb.shots) {
        const out = { role: [], scene: [], prop: [] };
        const text = sbRefNormalize((sh.visual_prompt || '') + ' ' + (sh.description || ''), names);
        const toks = text.match(SB_REF_RX) || [];
        for (const raw of toks) {
          const nm = raw.slice(1).trim();
          if (!nm || nm === '上一镜头尾帧') continue;
          let a = byName[nm], key2 = nm;
          if (!a) {                       // 前缀匹配: "@林烟然拿着伞" → 资产 "林烟然"
            let best = '';
            for (const n of names) if (n && nm.startsWith(n) && n.length > best.length) best = n;
            if (best) { key2 = best; a = byName[best]; }
          }
          if (!a) continue;
          const bucket = out[a.kind] || out[a.kind === 'role' ? 'role' : (a.kind === 'scene' ? 'scene' : 'prop')];
          if (bucket && !bucket.some(x => x.id === a.id)) bucket.push(a);
        }
        // 第二十三批: 再并上「结构化挂接」的名单 ——
        //   AI 分镜会明确给出这一镜用到哪些资产; 以前只认文本里的 @名字,
        //   AI 一漏写, 这镜就挂不上角色图 → 同一角色跨镜换脸。
        for (const nm of sbShotAssetNames(sh)) {
          let a = byName[nm];
          if (!a) {                       // 前缀匹配: "林烟然" → "林烟然(女主)"
            let best = '';
            for (const n of names) if (n && nm.startsWith(n) && n.length > best.length) best = n;
            if (best) a = byName[best];
          }
          if (!a) continue;
          const bucket = out[a.kind] || out[a.kind === 'role' ? 'role' : (a.kind === 'scene' ? 'scene' : 'prop')];
          if (bucket && !bucket.some(x => x.id === a.id)) bucket.push(a);
        }
        map[sh.id] = out;
      }
      _sbOvCache.key = key;
      _sbOvCache.map = map;
      return map[s.id] || { role: [], scene: [], prop: [] };
    }
    function sbViewModeSet(v) {
      state.sb.viewMode = v === 'table' ? 'table' : 'cards';
    }
    function sbNextNo() {
      return 'S' + (state.sb.shots.length + 1);
    }
    function sbShotOpen(s) {
      const sb = state.sb;
      // 单镜时长钳 4~15 秒(2026-11-29): 豆包单镜物理出片 15 秒, 低于 4 秒不产片;
      // 历史脏数据(AI 分镜留下的 2 秒)在这里回填时一并纠正。
      sb.sForm = s
        ? { id: s.id, shot_no: s.shot_no || sbNextNo(), size: s.size || '中景',
            duration: Math.max(4, Math.min(15, Number(s.duration) || 15)),
            camera: s.camera || '固定',
            description: s.description || '', visual_prompt: s.visual_prompt || '',
            dialogue: s.dialogue || '', refs: [...sbShotRefsOf(s)],
            assets: [...sbShotAssetNames(s)] }
        : { id: 0, shot_no: sbNextNo(), size: '中景', duration: 15, camera: '固定',
            description: '', visual_prompt: '', dialogue: '', refs: [], assets: [] };
      sb.sRefField = 'visual_prompt';
      sb.sForm.refs.forEach(p => sbThumb(p));
      sb.sDlg = true;
    }
    async function sbShotSave() {
      const sb = state.sb, f = sb.sForm;
      const row = {
        shotNo: (f.shot_no || '').trim() || sbNextNo(),
        size: f.size, camera: f.camera,
        duration: Math.max(4, Math.min(15, Number(f.duration) || 15)),
        description: f.description || '',
        visualPrompt: f.visual_prompt || '',
        dialogue: f.dialogue || '',
      };
      if (!row.description.trim() && !row.visualPrompt.trim()) {
        return toast('画面描述和视觉提示词至少填一个', 'warn');
      }
      if (f.refs.length > 9) return toast('参考图最多 9 张(与豆包预算同口径)', 'warn');
      sb.sSaving = true;
      const r = f.id
        ? await callApi('sb_update_shot', f.id, {
            shot_no: row.shotNo, size: row.size, duration: row.duration,
            camera: row.camera, description: row.description,
            visual_prompt: row.visualPrompt, dialogue: row.dialogue,
            assets: [...(f.assets || [])] })
        : await callApi('sb_add_shot', sb.id, { ...row, refs: [...f.refs],
                                                assets: [...(f.assets || [])] });
      if (r.ok && f.id) {
        const rr = await callApi('sb_shot_refs', f.id, [...f.refs]);
        if (!rr.ok) toast('参考图保存失败(' + (rr.msg || '未知错误') + '), 分镜本体已保存, 请重新编辑挂参考图', 'warn');
      }
      sb.sSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      sb.sDlg = false;
      toast(f.id ? '分镜已保存' : '分镜已添加', 'success');
      sbLoadDetail(sb.id);
    }
    // 第二十三批: 勾选/取消「本镜挂接的资产」(免费, 纯本地)
    function sbShotAssetToggle(a) {
      const f = state.sb.sForm;
      if (!f) return;
      f.assets = f.assets || [];
      const i = f.assets.indexOf(a.name);
      if (i >= 0) f.assets.splice(i, 1);
      else f.assets.push(a.name);
    }
    // 卡片视图上直接把资产挂到本镜(不打开编辑弹窗)
    async function sbShotAssetBind(s, a) {
      const names = sbShotAssetNames(s).slice();
      const i = names.indexOf(a.name);
      if (i >= 0) names.splice(i, 1); else names.push(a.name);
      const r = await callApi('sb_shot_assets_set', s.id, names);
      if (!r.ok) return toast(r.msg || '挂接失败', 'error');
      toast(i >= 0 ? '已取消挂接 ' + a.name : '已挂接 ' + a.name + ' · 发起视频时会带上它的基准图', 'success');
      sbLoadDetail(state.sb.id);
    }
    function sbShotDel(s) {
      askConfirm({ title: '删除分镜', danger: true, okText: '删除',
        message: '删除 ' + (s.shot_no || '该镜') + '?\n仅删除分镜记录, 已生成的视频文件保留在下载目录。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('sb_delete_shot', s.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('分镜已删除', 'info');
          sbLoadDetail(state.sb.id);
        });
    }
    async function sbShotMove(s, dir) {
      const r = await callApi('sb_move_shot', s.id, dir);
      if (!r.ok) return toast(r.msg || '调整失败', 'error');
      sbLoadDetail(state.sb.id);
    }
    // @引用插入(2026-11-20 改光标插入): 取目标输入框的实时光标位置, 原位插入并把
    // 光标落回插入点之后; 画面描述/视觉提示词获得焦点时自动切换插入目标
    function sbPickRefField(f) { state.sb.sRefField = f; }
    function sbInsertRef(tok) {
      const sb = state.sb;
      if (!sb.sDlg) return;
      const f = sb.sRefField === 'description' ? 'description' : 'visual_prompt';
      const el = document.querySelector('.modal textarea[data-sbfield="' + f + '"]');
      const cur = String(sb.sForm[f] || '');
      let pos = cur.length;
      if (el && typeof el.selectionStart === 'number') {
        pos = Math.min(el.selectionStart, cur.length);
      }
      const glue = pos > 0 && !/\s$/.test(cur.slice(0, pos)) ? ' ' : '';
      sb.sForm[f] = cur.slice(0, pos) + glue + tok + cur.slice(pos);
      const caret = pos + glue.length + tok.length;
      Vue.nextTick(() => {
        if (!el) return;
        try { el.focus(); el.setSelectionRange(caret, caret); } catch (e) { /* ignore */ }
      });
    }
    async function sbShotPickRefs() {
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;
      const refs = state.sb.sForm.refs;
      for (const it of items) {
        if (refs.includes(it.path)) continue;
        if (refs.length >= 9) { toast('参考图最多 9 张, 超出的未加入', 'warn'); break; }
        refs.push(it.path);
        sbThumb(it.path);
      }
    }
    function sbShotRemoveRef(i) {
      state.sb.sForm.refs.splice(i, 1);
    }
    // 分镜卡上的参考图增删(编辑弹窗同款, 整列表写回)
    async function sbShotAddRefCard(s) {
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const items = (r.data && r.data.items) || [];
      if (!items.length) return;
      const refs = [...sbShotRefsOf(s)];
      for (const it of items) {
        if (refs.includes(it.path)) continue;
        if (refs.length >= 9) { toast('参考图最多 9 张, 超出的未加入', 'warn'); break; }
        refs.push(it.path);
      }
      const rr = await callApi('sb_shot_refs', s.id, refs);
      if (!rr.ok) return toast(rr.msg || '参考图更新失败', 'error');
      refs.forEach(p => sbThumb(p));
      sbLoadDetail(state.sb.id);
    }
    async function sbShotRmRefCard(s, i) {
      const refs = [...sbShotRefsOf(s)];
      refs.splice(i, 1);
      const rr = await callApi('sb_shot_refs', s.id, refs);
      if (!rr.ok) return toast(rr.msg || '参考图更新失败', 'error');
      sbLoadDetail(state.sb.id);
    }

    // ── 分镜首帧图(2026-11-26 两段式): 先出首帧图(图片队列, 不占豆包账号),
    // 发起视频时首帧图钉在参考图第一位, 保证豆包以其为起始画面 ──
    async function sbFirstFrame(s) {
      if (!s) return;
      state.sb.ffBusy = true;
      const r = await callApi('sb_first_frame_compose', s.id, false);
      state.sb.ffBusy = false;
      if (!r.ok) return toast(r.msg || '首帧图发起失败', 'error');
      toast('第 ' + s.shot_no + ' 镜首帧图已入队(图片队列, 不占豆包账号)', 'success');
      sbTickSoon();
    }
    async function sbFfRedo(s) {
      if (!s) return;
      const yes = await askConfirm({ title: '重出首帧图', danger: false,
        message: '第 ' + s.shot_no + ' 镜已有首帧图, 重出会用当前画面描述+参考图重新生成一张(不占豆包账号)。继续吗?' });
      if (!yes) return;
      state.sb.ffBusy = true;
      const r = await callApi('sb_first_frame_compose', s.id, true);
      state.sb.ffBusy = false;
      if (!r.ok) return toast(r.msg || '重出失败', 'error');
      toast('第 ' + s.shot_no + ' 镜首帧图重出中', 'success');
      sbTickSoon();
    }
    async function sbFfClear(s) {
      if (!s) return;
      const r = await callApi('sb_set_first_frame', s.id, '');
      if (!r.ok) return toast(r.msg || '清除失败', 'error');
      toast('已清除第 ' + s.shot_no + ' 镜首帧图, 发起视频按纯文字+参考图生成', 'info');
      sbTickSoon();
    }
    async function sbFfPick(s) {
      if (!s) return;
      const r = await callApi('pick_ref_images', true);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const it = ((r.data && r.data.items) || [])[0];
      if (!it) return;
      const rr = await callApi('sb_set_first_frame', s.id, it.path);
      if (!rr.ok) return toast(rr.msg || '首帧图设置失败', 'error');
      sbThumb(it.path);
      toast('第 ' + s.shot_no + ' 镜首帧图已手动指定, 发起视频将以其为起始画面', 'success');
      sbTickSoon();
    }
    async function sbFirstFrameAll() {
      const sb = state.sb;
      const todo = sb.shots.filter(s => s.status !== 'queued'
        && !Number(s.ff_task_id || 0)
        && ((s.visual_prompt || '').trim() || (s.description || '').trim()));
      if (!todo.length) return toast('没有可出首帧的分镜(有画面描述且不在视频队列)', 'warn');
      const yes = await askConfirm({ title: '一键首帧', danger: false,
        message: '将给 ' + todo.length + ' 个有画面描述的分镜批量出首帧图(图片队列逐张生成, 不占豆包账号); 已有首帧的镜自动跳过。继续吗?' });
      if (!yes) return;
      sb.ffBusy = true;
      const r = await callApi('sb_first_frame_compose_all', sb.id, false);
      sb.ffBusy = false;
      if (!r.ok) return toast(r.msg || '一键首帧失败', 'error');
      toast(r.msg || '首帧图已批量入队', 'success');
      sbTickSoon();
    }

    // ── 素材库 → 作品导入(2026-11-26 角色卡系统闭环): 勾选素材库条目落成作品资产,
    // 同名同类型跳过不覆盖已挑定的形象图 ──
    async function sbLibImportOpen() {
      const sb = state.sb;
      sb.libSel = {}; sb.libSearch = '';
      sb.libDlg = true;
      sb.libLoading = true;
      const r = await callApi('al_list', sb.assetTab || '', '');
      sb.libLoading = false;
      if (!r.ok) { sb.libDlg = false; return toast(r.msg || '素材库读取失败', 'error'); }
      sb.libRows = (r.data && r.data.list) || [];
      sb.libRows.forEach(a => { if (a.image_path) sbThumb(a.image_path); });
    }
    function sbLibFiltered() {
      const kw = (state.sb.libSearch || '').trim().toLowerCase();
      if (!kw) return state.sb.libRows;
      return state.sb.libRows.filter(a =>
        ((a.name || '') + ' ' + (a.description || '')).toLowerCase().includes(kw));
    }
    function sbLibToggle(a) { state.sb.libSel[a.id] = !state.sb.libSel[a.id]; }
    function sbLibSelCount() { return Object.values(state.sb.libSel).filter(Boolean).length; }
    function sbLibAll(on) {
      state.sb.libSel = {};
      if (on) state.sb.libRows.forEach(a => { state.sb.libSel[a.id] = true; });
    }
    async function sbLibImportGo() {
      const sb = state.sb;
      const ids = Object.keys(sb.libSel).filter(k => sb.libSel[k]).map(Number);
      if (!ids.length) return toast('请先勾选要导入的素材', 'warn');
      sb.libSaving = true;
      const r = await callApi('al_attach_to_project', sb.id, ids);
      sb.libSaving = false;
      if (!r.ok) return toast(r.msg || '导入失败', 'error');
      sb.libDlg = false;
      toast(r.msg || '已导入', 'success');
      sbLoadDetail(sb.id);
    }

    // ── 分镜右键菜单 + 多选批量(2026-11-26 UX 批次) ──
    // 右键菜单: 编辑/出首帧/复制提示词/上移/下移/多选/删除; 多选后顶部出批量条
    const SB_CM_ITEMS = [
      { k: 'edit', t: '编辑这一镜' },
      { k: 'ff', t: '出首帧图(不占豆包账号)' },
      { k: 'copy', t: '复制提示词' },
      { k: 'up', t: '上移一镜' },
      { k: 'down', t: '下移一镜' },
      { k: 'multi', t: '多选(含本镜)' },
      { k: 'del', t: '删除这一镜', danger: true },
    ];
    function sbCmItems() { return SB_CM_ITEMS; }
    function sbCmOpen(ev, s) {
      const sb = state.sb;
      if (!s || s.status === 'queued') return;
      const mw = 172, mh = SB_CM_ITEMS.length * 30 + 12;
      const x = Math.min(ev.clientX, window.innerWidth - mw - 8);
      const y = Math.min(ev.clientY, window.innerHeight - mh - 8);
      sb.cm = { show: true, x, y, shot: s };
    }
    function sbCmClose() { state.sb.cm.show = false; }
    function sbCmDo(k) {
      const sb = state.sb, s = sb.cm.shot;
      sbCmClose();
      if (!s) return;
      if (k === 'edit') sbShotOpen(s);
      else if (k === 'ff') { Number(s.ff_task_id || 0) ? toast('本镜首帧图正在生成中', 'info')
          : (s.first_frame ? sbFfRedo(s) : sbFirstFrame(s)); }
      else if (k === 'copy') {
        copyText(s.visual_prompt || s.description || '').then(ok =>
          ok ? toast('已复制提示词', 'success') : toast('复制失败', 'error'));
      } else if (k === 'up' || k === 'down') sbShotMove(s, k);
      else if (k === 'multi') { sb.multi = true; sb.selIds = { [s.id]: true }; toast('已进入多选: 勾选其它镜后用顶部批量条操作', 'info'); }
      else if (k === 'del') sbShotDel(s);
    }
    function sbSelToggle(s) { state.sb.selIds[s.id] = !state.sb.selIds[s.id]; }
    function sbSelCount() { return Object.values(state.sb.selIds).filter(Boolean).length; }
    function sbSelAll() {
      const sb = state.sb;
      const all = sb.shots.length && sb.shots.every(s => sb.selIds[s.id]);
      sb.selIds = all ? {} : Object.fromEntries(sb.shots.map(s => [s.id, true]));
    }
    function sbSelClear() { state.sb.selIds = {}; state.sb.multi = false; }
    async function sbSelFf() {
      const sb = state.sb;
      const ids = Object.keys(sb.selIds).filter(k => sb.selIds[k]).map(Number);
      if (!ids.length) return;
      const shots = sb.shots.filter(s => ids.includes(s.id) && s.status !== 'queued'
        && !Number(s.ff_task_id || 0) && !s.first_frame
        && ((s.visual_prompt || '').trim() || (s.description || '').trim()));
      if (!shots.length) return toast('所选镜没有可出首帧的(已生成/生成中/无画面描述的自动跳过)', 'warn');
      sb.ffBusy = true;
      let ok = 0;
      for (const s of shots) {
        const r = await callApi('sb_first_frame_compose', s.id, false);
        if (r.ok) ok++;
      }
      sb.ffBusy = false;
      toast('已为 ' + ok + ' 镜入队首帧图(图片队列不占豆包账号)', ok ? 'success' : 'warn');
      sbTickSoon();
    }
    // ── 批量改提示词(2026-12-23 第三十一批) ──────────────────────────
    // 竞品没有这个能力。多选几镜 → 统一加前缀/加后缀/整体替换/查找替换/清空,
    // 改的是「视觉提示词」(发给视频模型的那段文字), 纯本地改字, 不调云端、不扣算力。
    function sbPromptBatchOpen() {
      const sb = state.sb;
      if (!sbSelCount()) return toast('先勾选要改的镜', 'warn');
      sb.pbMode = 'prefix';
      sb.pbText = '';
      sb.pbFind = '';
      sb.pbDlg = true;
    }
    async function sbPromptBatchRun() {
      const sb = state.sb;
      const ids = Object.keys(sb.selIds || {}).filter(k => sb.selIds[k]).map(Number).filter(Boolean);
      if (!ids.length) return toast('先勾选要改的镜', 'warn');
      const t = String(sb.pbText || '');
      if (sb.pbMode === 'find' && !String(sb.pbFind || '').trim()) return toast('填一下要找的字', 'warn');
      if (sb.pbMode !== 'clear' && sb.pbMode !== 'find' && !t.trim()) return toast('填一下要写的内容', 'warn');
      sb.pbBusy = true;
      const r = await callApi('sb_shots_prompt_batch', sb.id, ids, sb.pbMode, t, String(sb.pbFind || ''));
      sb.pbBusy = false;
      if (!r.ok) return toast(r.msg || '批量改提示词失败', 'error');
      const n = (r.data && r.data.changed) || 0;
      toast(n ? ('已改 ' + n + ' 镜的视觉提示词') : '内容没变化, 没改任何镜', n ? 'success' : 'warn');
      sb.pbDlg = false;
      await sbLoadDetail(sb.id);
    }
    function sbSelDel() {
      const sb = state.sb;
      const n = sbSelCount();
      if (!n) return;
      askConfirm({ title: '批量删除分镜', danger: true, okText: '删除 ' + n + ' 镜',
        message: '删除已勾选的 ' + n + ' 镜?\n仅删除分镜记录, 已生成的视频文件保留在下载目录。' })
        .then(async yes => {
          if (!yes) return;
          const ids = Object.keys(sb.selIds).filter(k => sb.selIds[k]).map(Number);
          let ok = 0;
          for (const id of ids) {
            const r = await callApi('sb_delete_shot', id);
            if (r.ok) ok++;
          }
          sb.multi = false; sb.selIds = {};
          toast('已删除 ' + ok + '/' + ids.length + ' 镜', ok === ids.length ? 'success' : 'warn');
          sbLoadDetail(sb.id);
        });
    }

    // ── AI 分镜(服务端按次计费, 七动作: 全量/续写/定向 + 助手/三类质检) ──
    function sbAiOpen(action) {
      const sb = state.sb;
      if (action !== 'generate' && action !== 'chat' && action !== 'script_check' && !sb.shots.length) {
        return toast('还没有分镜, 请先用「全量生成」', 'warn');
      }
      sbAiPick(action);
    }
    function sbAiPick(action) {
      const sb = state.sb;
      sb.aiAction = action;
      sb.aiInstruction = '';
      sb.aiText = '';
      sb.aiIssues = null;
      sb.aiPatched = 0;
      sb.aiDlg = true;
    }
    async function sbAiRun() {
      const sb = state.sb;
      const act = sb.aiAction;
      const isCheck = act.indexOf('_check') > 0;
      if (act !== 'generate' && act !== 'script_check' && !(sb.aiInstruction || '').trim()) {
        return toast(act === 'chat' ? '请输入要问 AI 助手的内容' : '请填写本次要修改/续写的内容', 'warn');
      }
      sb.aiBusy = true;
      sb.aiText = '';
      sb.aiIssues = null;
      sb.aiPatched = 0;
      // 时长硬约束(2026-11-29 修正): 豆包单镜物理出片 15 秒 → 每镜 duration 统一 15 秒。
      // 原口径"4~15 秒按内容节奏分配"让模型给 2~3 秒的碎镜(豆包出不了片),
      // 提示词会把内容硬塞进前几秒、后面大段呆板。
      let instruction = sb.aiInstruction || '';
      if (act === 'generate' || act === 'append') {
        instruction += (instruction ? '\n\n' : '') +
          '[时长硬约束] 本机引擎单镜视频出片长度固定 15 秒: 每个分镜的 duration 一律填 15 秒, '
          + '不要出现 15 秒以下的碎镜头(豆包出不了这么短的片)。';
      }
      const r = await callApi('sb_ai_generate', sb.id, act, instruction);
      sb.aiBusy = false;
      if (!r.ok) return toast(r.msg || 'AI 分镜失败', 'error');
      const d = (r.data || {});
      const ap = d.applied || {};
      if (act === 'chat') {
        sb.aiText = d.text || '';
        sb.aiPatched = ap.patched || 0;
        if (!sb.aiText && !sb.aiPatched) {
          sb.aiDlg = false;
          return toast('AI 没有给出有效回答, 换个说法再试', 'warn');
        }
        sbLoadDetail(sb.id);
        return;
      }
      if (isCheck) {
        sb.aiIssues = d.issues || null;
        if (!sb.aiIssues) {
          sb.aiDlg = false;
          return toast('AI 没有给出检测报告, 再试一次', 'warn');
        }
        toast('检测完成: ' + sb.aiIssues.score + ' 分 · ' + (sb.aiIssues.passed ? '通过' : '未通过'), sb.aiIssues.passed ? 'success' : 'warn');
        return;
      }
      sb.aiDlg = false;
      toast('AI 分镜完成: +' + (ap.shots || 0) + ' 镜 +' + (ap.assets || 0) + ' 资产'
            + (ap.patched ? ' · 定向修改 ' + ap.patched + ' 处' : ''), 'success');
      sbLoadDetail(sb.id);
    }

    // ── 逐镜视频(2026-11-23 先选引擎: 豆包走原 video 队列, H3 走 ai_h3 队列,
    //    均由 bridge 直接入队并保持分镜行关联, 终态统一回写) ──
    async function sbShotVideo(s) {
      engSelOpen({
        title: '分镜 ' + (s.shot_no || '') + ' · 发起视频(全片 ' + sbRatioCn() + ')',
        shots: 1,
        prompt: (s.visual_prompt || s.description || '').trim(),
        ratio: (state.sb.proj && state.sb.proj.ratio) || '',
        go: (res) => sbShotVideoGo(s, 'doubao', res),
        goH3: () => sbShotVideoGo(s, 'h3'),
        goH3s: () => sbShotVideoGo(s, 'h3s'),     // 云端Seedance 2.0 fast(2026-11-27)
        goH3s25: () => sbShotVideoGo(s, 'h3s25'), // 云端Seedance 2.5(2026-11-30)
        // 2026-12-20: 新增 3 个云端模型
        goH3s26: () => sbShotVideoGo(s, 'h3s26'),
        goHappywan: () => sbShotVideoGo(s, 'happywan'),
        goPixverse: () => sbShotVideoGo(s, 'pixverse'),
      });
    }
    async function sbShotVideoGo(s, engine, resolution) {
      // 发起前预检: 排队/生成中的镜不允许重复发起(双击或旧数据都会导致重复计次)
      if (s.status === 'queued' || s.status === 'processing')
        return toast('分镜 ' + (s.shot_no || '') + ' 正在生成中, 完成前不能重复发起', 'warn');
      if (SB_VID_INFLIGHT.has(s.id))
        return toast('分镜 ' + (s.shot_no || '') + ' 正在发起中, 请勿重复点击', 'warn');
      SB_VID_INFLIGHT.add(s.id);
      try {
        const ljc = LJ_ENG[engine] || null;
        if (engine === 'h3' || engine === 'h3s' || ljc) {
          // 与批量发起同口径: H3 0.8 / Seedance2.0 1.6 算力/次 / 云端模型族按秒计费
          const isS = engine === 'h3s';
          const unit = ljc ? powerPrice(ljc.type) : (isS ? powerPrice('ai_h3s') : powerPrice('ai_h3'));
          const nm = ljc ? ljc.label : (isS ? '云端Seedance 2.0 fast' : '云端Minimax-H3');
          const secs = ljc ? ljDur(engine) : 15;
          const billText = ljc ? ('按秒计费 ' + unit + ' 算力/秒 × ' + secs + ' 秒')
                               : ('按次计费 ' + unit + ' 算力/次');
          const yes = await askConfirm({ title: '发起视频(' + nm + ')', okText: '发起',
            message: '把分镜发到 ' + nm + '视频队列, ' + billText
                   + ', 不占豆包账号额度。\n本作品全片统一 ' + sbRatioCn() + ', 每一镜都按它生成。确认发起?' });
          if (!yes) return;
        }
        const duration = ljc ? ljDur(engine)
                      : engine === 'h3s25' ? (Number((state.typeForms.ai_h3s25 || {}).duration) || 15)
                      : engine === 'h3s' ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
        const r = await callApi('sb_shot_video', s.id, '', engine, resolution || '', duration);
        if (!r.ok) return toast(r.msg || '发起失败', 'error');
        toast(r.msg || '已加入队列', 'success');
        sbLoadDetail(state.sb.id);
      } finally { SB_VID_INFLIGHT.delete(s.id); }
    }
    async function sbShotsVideoAll() {
      const sb = state.sb;
      const n = sb.shots.filter(s => s.status === 'draft' || s.status === 'failed').length;
      if (!n) return toast('没有可发起的分镜(草稿/失败状态)', 'warn');
      // 发起前全量体检(免费): 有问题先弹体检报告, 通过后再选引擎
      sbCheckGate(() => engSelOpen({
        title: '批量发起 ' + n + ' 镜视频(全片 ' + sbRatioCn() + ')',
        shots: n,
        prompt: '',
        accountModes: true,                        // 豆包账号模式选择(多号轮换/单号排队)
        ratio: (sb.proj && sb.proj.ratio) || '',
        go: (res, acc) => sbShotsVideoAllGo('doubao', res, acc),
        goH3: () => sbShotsVideoAllGo('h3'),
        goH3s: () => sbShotsVideoAllGo('h3s'),
        goH3s25: () => sbShotsVideoAllGo('h3s25'),
        // 2026-12-20: 新增 3 个云端模型
        goH3s26: () => sbShotsVideoAllGo('h3s26'),
        goHappywan: () => sbShotsVideoAllGo('happywan'),
        goPixverse: () => sbShotsVideoAllGo('pixverse'),
      }));
    }
    function sbShotsVideoAllGo(engine, resolution, acc) {
      const sb = state.sb;
      const n = sb.shots.filter(s => s.status === 'draft' || s.status === 'failed').length;
      const ljc = LJ_ENG[engine] || null;
      const engName = ljc ? (ljc.label + '(按秒计费)')
                     : engine === 'h3' ? '云端Minimax-H3(按次计费)'
                     : engine === 'h3s' ? '云端Seedance 2.0 fast(按次计费)' : '豆包';
      const resName = { '720p': '720P', '1080p': '1080P', '2k': '2K', '4k': '4K' }[resolution] || '720P';
      if (SB_VID_INFLIGHT.has('__batch__')) return toast('批量出片已在进行中, 请勿重复点击', 'warn');
      SB_VID_INFLIGHT.add('__batch__');
      // 豆包账号模式说明(2026-11-26): 轮换=LRU摊匀防风控 / 单号=固定一号串行, 如实预告
      const accText = (engine === 'h3' || engine === 'h3s' || ljc) ? '' : engAccModeText(acc, n);
      askConfirm({ title: '逐镜批量出片', okText: '出片 ' + n + ' 镜',
        message: '把 ' + n + ' 个草稿/失败分镜逐镜发到' + engName + '视频队列?' + accText
                 + '\n本作品全片统一 ' + sbRatioCn() + ', 每一镜都按它生成(不会出现一镜竖屏一镜横屏)'
                 + '\n队列串行生成, 每镜一条任务'
                 + ((engine === 'h3' || engine === 'h3s' || ljc)
                    ? (ljc
                       ? ', 按秒计费 ' + powerPrice(ljc.type) + ' 算力/秒 × ' + ljDur(engine) + ' 秒/镜。'
                       : ', 按次计费 ' + (engine === 'h3s' ? powerPrice('ai_h3s') : powerPrice('ai_h3')) + ' 算力/镜。')
                    : ', 全程本机执行, 清晰度 ' + resName + '。') })
        .then(async yes => {
          try {
            if (!yes) return;
            const account = engAccKeyOf(acc, sb.account || '');
            const duration = ljc ? ljDur(engine)
                          : engine === 'h3s25' ? (Number((state.typeForms.ai_h3s25 || {}).duration) || 15)
                          : engine === 'h3s' ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
            const r = await callApi('sb_shots_video_all', sb.id, account, engine, resolution || '', duration);
            toast(r.msg || (r.ok ? '已入队' : '发起失败'), r.ok ? 'success' : 'error');
            sbLoadDetail(sb.id);
          } finally { SB_VID_INFLIGHT.delete('__batch__'); }
        });
    }
    function sbShotPlay(s) {
      if (!s || !s.video_path) return;
      state.sb.playShot = s;
      state.sb.playDlg = true;
    }
    async function sbRevealShot(s) {
      if (!s || !s.video_path) return toast('该分镜还没有视频, 生成完成后才能打开所在目录', 'warn');
      const r = await callApi('reveal_path', s.video_path);
      if (!r.ok) toast(r.msg || '打开目录失败', 'error');
    }
    async function sbRevealDraft() {
      const r = state.sb.jyResult;
      if (!r || !r.draft_path) return toast('还没有可打开的剪映草稿, 导出成功后再试', 'warn');
      const rr = await callApi('reveal_path', r.draft_path);
      if (!rr.ok) toast(rr.msg || '打开草稿目录失败', 'error');
    }

    // ── 一键成片(2026-11-24): AI分镜(空表时)→资产概念图→逐镜串行视频→自动导出剪映+拼接 ──
    function sbOrchOpen() {
      const sb = state.sb;
      if (sb.orch.running) return toast('一键成片正在进行中', 'warn');
      if (!sb.shots.length && !((sb.proj && sb.proj.script_text) || '').trim())
        return toast('作品还没有剧本正文或分镜, 先填剧本正文再一键成片', 'warn');
      // 2026-12-11: 跑之前先弹配置面板(步骤勾选 / 重试次数 / 引擎 / 预估消耗),
      // 别让客户对着一个黑盒按钮猜它要烧多少算力。
      sbCheckGate(() => sbOrchCfgOpen(), !sb.shots.length);
    }
    function sbOrchCfgOpen() {
      const sb = state.sb;
      const c = sb.orchCfg;
      c.engine = 'doubao';
      c.res = (state.typeForms.video && state.typeForms.video.resolution) || '720p';
      c.accMode = 'rotate';
      c.accKey = '';
      c.ai = !sb.shots.length;      // 没分镜时 AI 分镜必勾
      c.assets = true;
      c.shots = true;
      c.jy = true;
      c.merge = true;
      c.retryImg = 0;
      c.retryVideo = 1;
      loadAccounts(); loadPaused();
      c.dlg = true;
    }
    function sbOrchCfgClose() {
      state.sb.orchCfg.dlg = false;
    }
    // 预估消耗: H3/Seedance 按次(或按秒)计费, 豆包不烧算力但占账号额度
    function sbOrchCfgCost() {
      const sb = state.sb, c = sb.orchCfg;
      if (c.engine === 'doubao') return { text: '豆包引擎不消耗算力, 但会占用豆包账号的免费生成额度', num: 0 };
      let n = sb.shots.filter(s => s.status === 'draft' || s.status === 'failed').length;
      if (!n && !sb.shots.length) n = Number(sb.aiCount) || 4;
      const isS = c.engine === 'h3s';
      const ljc = LJ_ENG[c.engine] || null;
      const unit = ljc ? powerPrice(ljc.type) : (isS ? powerPrice('ai_h3s') : powerPrice('ai_h3'));
      const secs = ljc ? ljDur(c.engine) : 15;
      const num = ljc ? (n * unit * secs) : (n * unit);
      const per = ljc ? ('按秒计费 ' + unit + ' 算力/秒 × ' + secs + ' 秒/镜')
                      : ('按次计费 ' + unit + ' 算力/镜');
      return { text: n + ' 镜 · ' + per + ' · 预计 ' + num.toFixed(2).replace(/\.00$/, '') + ' 算力',
               num: num };
    }
    // 2026-12-22(第十三批): 一键成片是全站最贵的编排(AI 分镜扣算力 + N 镜视频),
    //   原来启动按钮没有锁 → 连点会启动两轮编排。加锁; sb_orch_start 的入参一个都不动。
    async function sbOrchCfgGo() {
      const sb = state.sb, c = sb.orchCfg;
      if (sb.orchStarting) return toast('一键成片正在启动, 请勿重复点击', 'warn');
      if (!c.shots) return toast('「逐镜视频」是成片的必要步骤, 不能跳过', 'warn');
      if (c.accMode === 'single' && !c.accKey)
        return toast('单号排队请先选择一个豆包号', 'warn');
      sb.orchStarting = true;
      c.dlg = false;
      try {
        await sbOrchStart(c.engine, c.res);
      } finally { sb.orchStarting = false; }
    }
    async function sbOrchStart(engine, resolution) {
      const sb = state.sb;
      const c = sb.orchCfg;
      const acc = c.accMode === 'single' ? String(c.accKey || '') : '';
      // H3 按次计费(0.8 算力/镜): 启动前按真实待生成镜数报总价, 防误触烧钱
      if (engine === 'h3' || engine === 'h3s' || LJ_ENG[engine]) {
        const cost = sbOrchCfgCost();
        const yes = await askConfirm({ title: '启动一键成片', okText: '启动',
          message: (cost.text || '') + '\n\n'
                   + '已提交的任务无法撤回, 失败重试也会计次。确认启动?' });
        if (!yes) return;
      }
      // 账号固定传空 = 调度器 LRU 自动轮换健康号(2026-11-24), 不跟随工作台手动选号锁死
      const duration = LJ_ENG[engine] ? ljDur(engine)
                      : engine === 'h3s25' ? (Number((state.typeForms.ai_h3s25 || {}).duration) || 15)
                      : engine === 'h3s' ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
      const r = await callApi('sb_orch_start', sb.id, engine, acc,
                              c.jy, c.merge, c.assets, resolution || '', duration,
                              c.ai, c.retryImg, c.retryVideo);
      if (!r.ok) return toast(r.msg || '启动失败', 'error');
      toast('一键成片已启动, 全程自动推进, 可随时停止', 'success');
      sbLoadDetail(sb.id);
    }
    function sbOrchPct() {
      const o = state.sb.orch;
      if (o.stage === 'done') return 100;
      if (o.stage === 'failed') return 100;
      if (o.stage === 'export') return 96;
      if (o.stage === 'shots' && o.total) return Math.round((o.done / o.total) * 92) + 2;
      if (o.stage === 'assets') return 8;
      if (o.stage === 'ai') return 3;
      return o.running ? 2 : 0;
    }
    function sbOrchEngLabel() {          // 进度条上的引擎·档位标注(H3 无档位不显)
      const o = state.sb.orch || {};
      if (!o.engine) return '';
      if (o.engine === 'h3') return '云端Minimax-H3';
      if (o.engine === 'h3s') return '云端Seedance 2.0 fast';
      if (o.engine === 'h3s25') return '云端Seedance 2.5';
      if (LJ_ENG[o.engine]) return LJ_ENG[o.engine].label;
      const tier = { '720p': '720P', '1080p': '1080P', '2k': '2K', '4k': '4K' }[o.resolution] || '720P';
      return '豆包 · ' + tier;
    }
    async function sbOrchStop() {
      const sb = state.sb;
      const yes = await askConfirm({ title: '停止一键成片', okText: '停止',
        message: '停止后不再发起新镜头, 正在生成的镜头会跑完, 然后自动导出已完成的成片。确认停止?' });
      if (!yes) return;
      const r = await callApi('sb_orch_cancel', sb.id);
      toast(r.msg || (r.ok ? '已请求停止' : '停止失败'), r.ok ? 'info' : 'error');
    }

    // ── 剪映草稿直写(纯本地) ──
    async function sbJyOpen() {
      const sb = state.sb;
      sb.jyDlg = true;
      sb.jyChecking = true;
      sb.jyCheck = null;
      sb.jyResult = null;
      sb.jyErr = '';
      sb.jyCustom = '';
      const r = await callApi('sb_jy_check', sb.id);
      sb.jyChecking = false;
      if (r.ok) {
        sb.jyCheck = r.data || null;
        sb.jyCustom = (r.data && r.data.custom_root) || '';
      } else {
        toast(r.msg || '预检失败', 'error');
      }
    }
    async function sbJyPickRoot() {
      const sb = state.sb;
      const r = await callApi('sb_jy_pick_root');
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      const p = (r.data && r.data.path) || '';
      if (!p) return;                                   // 用户取消
      const rr = await callApi('sb_jy_set_root', p);
      if (!rr.ok) return toast(rr.msg || '保存失败', 'error');
      sb.jyCustom = p;
      toast('草稿目录已设置', 'success');
      sbJyOpen();                                       // 重新预检刷新根目录/就绪数
    }
    async function sbJySaveRoot() {
      const sb = state.sb;
      const p = (sb.jyCustom || '').trim();
      const r = await callApi('sb_jy_set_root', p);
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast(p ? '草稿目录已设置' : '已恢复自动探测', 'success');
      sbJyOpen();
    }
    let _jyBusyT = null;
    function sbJyBusyStart(progress) {
      const sb = state.sb;
      sb.jyBusy = true;
      sb.jyErr = '';
      sb.jyResult = null;
      sb.jyProgress = progress || '准备导出…';
      // 看门狗: 3 分钟无完成事件/无返回则强制解除占用, 防按钮永久锁死
      if (_jyBusyT) clearTimeout(_jyBusyT);
      _jyBusyT = setTimeout(() => {
        _jyBusyT = null;
        if (state.sb.jyBusy) {
          state.sb.jyBusy = false;
          state.sb.jyProgress = '';
          state.sb.jyErr = '导出超时(3分钟无响应), 已解除占用, 请重试';
        }
      }, 3 * 60 * 1000);
    }
    function sbJyBusyEnd() {
      if (_jyBusyT) { clearTimeout(_jyBusyT); _jyBusyT = null; }
      state.sb.jyBusy = false;
      state.sb.jyProgress = '';
    }
    async function sbJyExport() {
      const sb = state.sb;
      sbJyBusyStart();
      try {
        const r = await callApi('sb_export_jianying', sb.id);
        if (!r.ok) {
          sbJyBusyEnd();
          sb.jyErr = r.msg || '导出失败';
          return toast(sb.jyErr, 'error');
        }
        sbJyBusyEnd();
        sb.jyResult = r.data || null;
        toast('已写入剪映草稿: ' + ((r.data && r.data.draft_name) || '草稿'), 'success');
      } catch (e) {
        sbJyBusyEnd();
        sb.jyErr = (e && e.message) || '导出异常';
        toast(sb.jyErr, 'error');
      }
    }

    // ── 事件呈现(sb_event 推送 + task_event 兜底 + 3s 轮询兜底) ──
    // 分镜时长展示(0.05s 步进, 去 trailing 0: 2 → '2', 1.5 → '1.5')
    function sbDurText(d) {
      const n = Number(d) || 0;
      return String(n % 1 ? n.toFixed(2).replace(/0+$/, '').replace(/\.$/, '') : n);
    }
    async function sbTick() {
      const sb = state.sb;
      if (state.view !== 'work' || state.page !== 'sb' || document.hidden) return;
      if (sb.view === 'work' && sb.id) await sbLoadDetail(sb.id);
      else sbList();
    }
    let _sbTickT = null;
    function sbTickSoon() {
      if (_sbTickT) return;
      _sbTickT = setTimeout(() => { _sbTickT = null; sbTick(); }, 300);
    }
    function sbOnEvent(p) {
      p = p || {};
      if (p.event === 'ai_applied') {
        const ap = p.applied || {};
        if (state.page !== 'sb') {
          toast('单集工作台: AI 生成完成(+' + (ap.shots || 0) + ' 镜)', 'success');
        }
      } else if (p.event === 'auto_assets') {
        // 第二十二批: 爆品复刻/带货短剧转分镜后后台自动归纳资产(按次扣算力)的回执
        if (p.ok) {
          const st = p.stats || {};
          toast('自动归纳资产完成 · 新增 ' + (st.added || 0) + ' · 沿用其它集 '
                + (st.inherited || 0) + ' · 刷新 ' + (st.updated || 0), 'success');
        } else if (state.page !== 'sb') {
          toast('自动归纳资产未完成: ' + (p.msg || '到资产库手动点「归纳资产」'), 'warn');
        }
        sbTickSoon();
      } else if (p.event === 'shot_queued') {
        if (state.page !== 'sb') toast('分镜视频已入队(任务 #' + (p.task_id || '') + ')', 'info');
      } else if (p.event === 'first_frame_queued') {
        if (state.page !== 'sb') toast('分镜首帧图已入队(任务 #' + (p.task_id || '') + ')', 'info');
      } else if (p.event === 'first_frame_settled') {
        if (p.status === 'done' && state.page !== 'sb') toast('分镜首帧图已生成, 可发起视频了', 'success');
        else if (p.status !== 'done' && state.page !== 'sb') toast('分镜首帧图未生成成功, 进工作台可重出', 'error');
      } else if (p.event === 'first_frame_set') {
        if (state.page !== 'sb') toast('分镜首帧图已更新', 'info');
      } else if (p.event === 'asset_image_queued') {
        if (state.page !== 'sb') toast('资产基准图已加入队列(' + (p.count || 0) + ' 张)', 'info');
        sbTickSoon();
      } else if (p.event === 'asset_image_settled') {
        // 单张资产基准图完成: 刷新资产卡片(图片/生成中角标), 全部完成时提示去挂分镜
        if (p.status === 'done') toast('资产基准图已生成', 'success');
        else if (p.status === 'failed') toast('资产基准图生成失败, 可点「补基准图」重试', 'error');
        sbTickSoon();
      } else if (p.event === 'lib_asset_image_settled') {
        // 素材库基准图完成: 刷新素材库列表(图片/缺图角标)
        if (p.status === 'done') toast('素材基准图已生成', 'success');
        else if (p.status === 'failed') toast('素材基准图生成失败, 可点「补基准图」重试', 'error');
        if (state.page === 'manga') mnLib();
      } else if (p.event === 'variant_image_queued') {
        toast('形态基准图已加入队列', 'info');
      } else if (p.event === 'variant_image_settled') {
        // 形态基准图完成: 刷新形态列表(图片/缺图角标)
        if (p.status === 'done') toast('形态基准图已生成', 'success');
        else if (p.status === 'failed') toast('形态基准图生成失败, 可点「出基准图」重试', 'error');
        if (state.sb.vDlg && state.sb.vAsset) {
          callApi('sb_asset_variants', state.sb.vAsset.id).then(r => {
            if (r.ok) state.sb.vRows = (r.data && r.data.list) || [];
          });
        }
        sbTickSoon();
      } else if (p.event === 'orch') {
        // 一键成片进度推送(2026-11-24): 阶段/镜数实时热更(轮询兜底)
        const o = state.sb.orch;
        o.stage = p.stage || o.stage;
        o.stage_cn = p.stage_cn || o.stage_cn;
        o.running = ['ai', 'assets', 'shots', 'export'].includes(o.stage);
        o.canceling = !!p.canceling;
        if (p.total) { o.done = p.done || 0; o.total = p.total; o.failed = p.failed || 0; }
        if (state.page !== 'sb' && p.current) toast('一键成片: ' + (p.stage_cn || '') + ' ' + p.current, 'info');
      } else if (p.event === 'orch_done') {
        const o = state.sb.orch;
        o.stage = 'done'; o.stage_cn = '一键成片完成'; o.running = false;
        o.done = p.done || 0; o.total = p.total || 0;
        if (state.page !== 'sb') {
          toast('一键成片完成: ' + (p.done || 0) + '/' + (p.total || 0) + ' 镜成片'
                + (p.errors && p.errors.length ? '(有告警)' : ''), 'success');
        }
      } else if (p.event === 'orch_failed') {
        const o = state.sb.orch;
        o.stage = 'failed'; o.stage_cn = '一键成片失败'; o.running = false; o.error = p.msg || '';
        toast('一键成片失败: ' + (p.msg || ''), 'error');
      } else if (p.event === 'jy_export') {
        if (p.stage === 'start') {
          sbJyBusyStart('正在写入 ' + (p.total || 0) + ' 镜视频…');
        }
      } else if (p.event === 'jy_export_done') {
        sbJyBusyEnd();
        if (p.ok) {
          state.sb.jyResult = { draft_path: p.draft_path, draft_name: p.draft_name,
                                video_count: p.video_count,
                                duration_seconds: p.duration_seconds };
          if (state.page !== 'sb') toast('剪映草稿已生成: ' + (p.draft_name || ''), 'success');
        } else {
          state.sb.jyErr = p.msg || '导出失败';
          if (state.page !== 'sb') toast('剪映导出失败: ' + state.sb.jyErr, 'error');
        }
      }
      sbTickSoon();
    }

    // ══ 短剧/漫剧(2026-11-19, JingpinAI 3.3.0 同源移植) ══
    // 与剧本分镜同范式: 校验 + js_api + nv_event 呈现, 3s 轮询兜底。
    // 小说/章节/素材落本地 data.db(纯编辑全免费); 大纲/正文走 chat 队列
    // (复用现役豆包引擎纯本地执行); 转漫剧 = 建 source=manga 分镜作品,
    // 进 sb 工作台逐镜生成(复用现役链路, 不新增引擎)。
    const MN_STATUS_CN = { draft: '草稿', blueprinting: '生成大纲中',
                           ready: '大纲就绪', blueprint_failed: '大纲失败' };
    const MN_CH_CN = { pending: '待生成', generating: '生成中',
                       done: '已完成', failed: '失败' };
    const MN_KIND_CN = { role: '角色', scene: '场景', prop: '道具' };
    const MN_PRESET_OPTS = [
        { value: 'real', label: '真人剧 · 短剧实拍感' },
        { value: 'manga2d', label: '2D漫画版 · 手绘笔触' },
        { value: 'cg3d', label: '3D漫CG · 参考图一致性优先' },
        { value: 'xianxia2d', label: '国漫仙侠漫剧 2D · 古风手绘' },
        { value: 'xianxia3d', label: '国漫仙侠漫剧 3D · 古风游戏CG' },
        { value: 'city3d', label: '国漫都市漫剧 3D · 现代游戏CG' }];

    function mnEnter() {
      // 2026-12-22(第十四批): 原来每次进页都拉 5 个接口(作品/资产库这两个页签的内容
      //   点到才用得到), 来回切页就白拉一遍 → 改成按当前页签按需拉。
      // 2026-12-25(第五十六批): 写小说/剧本 页只保留「写小说/剧本」一个页签
      state.manga.tab = 'novel';
      loadAccounts(); mnNovels(); mnLoadPresets();
      if (state.manga.tab === 'works') mnWorks();
      else if (state.manga.tab === 'lib') mnLibEnter();
      else if (state.manga.tab === 'md') mdEnter();
    }
    async function mnNovels() {
      state.manga.nvLoading = true;
      const r = await callApi('nv_novels');
      state.manga.nvLoading = false;
      if (r.ok) state.manga.novels = (r.data && r.data.list) || [];
    }
    async function mnLoadPresets() {
      if (state.manga.presets.length) return;
      state.manga.presetsLoading = true;
      const r = await callApi('manga_presets');
      state.manga.presetsLoading = false;
      if (r.ok) state.manga.presets = (r.data && r.data.list) || [];
    }
    function mnFormReset() {
      state.manga.nvForm = { id: 0, title: '', protagonist: '', personality: '',
                             worldview: '', conflict: '', style_pref: '', genre: '' };
    }
    function mnNewOpen() { mnFormReset(); state.manga.nvDlg = true; }
    function mnEditOpen() {
      const p = state.manga.proj;
      if (!p) return;
      state.manga.nvForm = { id: p.id, title: p.title || '',
        protagonist: p.protagonist || '', personality: p.personality || '',
        worldview: p.worldview || '', conflict: p.conflict || '',
        style_pref: p.style_pref || '', genre: p.genre || '' };
      state.manga.nvDlg = true;
    }
    async function mnSave() {
      const f = state.manga.nvForm;
      const title = (f.title || '').trim();
      if (!title) return toast('请填写书名', 'warn');
      state.manga.nvSaving = true;
      const r = f.id
        ? await callApi('nv_update', f.id, { title: title,
            protagonist: f.protagonist || '', personality: f.personality || '',
            worldview: f.worldview || '', conflict: f.conflict || '',
            style_pref: f.style_pref || '', genre: f.genre || '' })
        : await callApi('nv_create', title, f.protagonist || '',
            f.personality || '', f.worldview || '', f.conflict || '',
            f.style_pref || '', f.genre || '');
      state.manga.nvSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.manga.nvDlg = false;
      toast(f.id ? '设定已保存' : '小说已创建, 先「生成大纲」或手动加章', 'success');
      // 新书要先进列表, 否则「一键转漫剧」的下拉里没有它(2026-12-20)
      // ⚠ 2026-12-20 复查: 这两个调用原来都没 await → 新建完立刻点「一键转漫剧」时
      //   mg.proj 可能还是 null(列表还没回包), 只能靠兜底救。改成串行, 时序上有保证。
      if (!f.id && r.data && r.data.id) { await mnNovels(); await mnOpen(r.data.id); }
      else { await mnNovels(); if (state.manga.id) await mnDetail(); }
    }
    async function mnOpen(id) {
      state.manga.id = id;
      state.manga.proj = null; state.manga.chapters = []; state.manga.stats = null;
      await mnDetail();
    }
    // 2026-12-20: 以前只清 id, proj 还留着"上一次打开的小说" →
    // 「一键转漫剧」无参调用时默认选中的是它, 客户看到"选到旧篇"。
    function mnBack() {
      state.manga.id = 0; state.manga.proj = null;
      state.manga.chapters = []; state.manga.stats = null;
      mnNovels();
    }
    async function mnDetail() {
      const id = state.manga.id;
      if (!id) return;
      const r = await callApi('nv_detail', id);
      if (!r.ok) return toast(r.msg || '加载失败', 'error');
      if (state.manga.id !== id) return;   // 用户已切走, 不覆盖现场
      state.manga.proj = (r.data && r.data.novel) || null;
      state.manga.chapters = (r.data && r.data.chapters) || [];
      state.manga.stats = (r.data && r.data.stats) || null;
      state.manga.options = (r.data && r.data.options) || {};
      const _bp = state.manga.proj && state.manga.proj.status === 'blueprinting';
      const _run = (state.manga.chapters || []).some(c => c.status === 'generating');
      if (!_bp && !_run) state.manga.genHide = false;
    }
    function mnDel(n) {
      askConfirm({ title: '删除小说', danger: true, okText: '删除',
        message: '删除「' + (n.title || '未命名') + '」?\n全部章节与正文将一并删除(已导出的 Word 文件保留)。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('nv_delete', n.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('小说已删除', 'info');
          if (state.manga.id === n.id) mnBack(); else mnNovels();
        });
    }
    // ── 大纲蓝图 ──
    async function mnBlueprint() {
      const mg = state.manga;
      if (!mg.id || !mg.proj) return;
      if (!mnAccGate()) return;
      mg.nvBusy = true;
      const r = await callApi('nv_start_blueprint', mg.id, Number(mg.planCount) || 12,
                              true, mnAccKey(), !!mg.autoBody);
      mg.nvBusy = false;
      if (!r.ok) return toast(r.msg || '生成大纲失败', 'error');
      toast('大纲生成已入队, 在豆包里排队执行中', 'success');
      mnDetail();
    }
    function mnBpOpen() {
      state.manga.bpText = (state.manga.proj && state.manga.proj.blueprint) || '';
      state.manga.bpDlg = true;
    }
    async function mnBpSave() {
      const mg = state.manga;
      mg.bpSaving = true;
      const r = await callApi('nv_save_blueprint', mg.id, mg.bpText || '', true);
      mg.bpSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      mg.bpDlg = false;
      toast('蓝图已保存并重建章节列表', 'success');
      mnDetail();
    }
    // ── 重新解析蓝图(2026-12-23 第三十一批) ──────────────────────────
    // 面板副标题一直写着「可手编后重新解析」, 但界面上没有这个按钮,
    // 桥层的 nv_reparse_blueprint 从上线到现在一次都没被调过 —— 功能是有的, 只是够不着。
    async function mnBpReparse() {
      const mg = state.manga;
      if (!mg.id) return;
      const yes = await askConfirm({ title: '重新解析蓝图', okText: '重新解析',
        message: '按当前留档的蓝图全文重新切分章节(已经写好的正文会保留)。确定重新解析吗?' });
      if (!yes) return;
      mg.nvBusy = true;
      const r = await callApi('nv_reparse_blueprint', mg.id);
      mg.nvBusy = false;
      if (!r.ok) return toast(r.msg || '重新解析失败', 'error');
      toast(r.msg || '蓝图已重新解析', 'success');
      mnDetail();
    }
    // ── 预览剧本文案(2026-12-23 第三十一批) ──────────────────────────
    // 转漫剧之前先看一眼「正文拼起来到底长什么样」, 原来只能盲转, 转完才发现文案不对。
    async function mnPreviewScript() {
      const mg = state.manga;
      if (!mg.id) return;
      mg.nvBusy = true;
      const r = await callApi('nv_compose_script', mg.id, null);
      mg.nvBusy = false;
      if (!r.ok) return toast(r.msg || '读取失败', 'error');
      const txt = String(r.script_text || '');
      if (!txt) return toast('还没有已完成的章节正文', 'warn');
      mg.previewText = txt;
      mg.previewChapters = Number(r.chapters) || 0;
      mg.previewTruncated = !!r.truncated;
      mg.previewDlg = true;
    }
    // ── 章节 ──
    function mnChOpen(c) {
      state.manga.chForm = c
        ? { id: c.id, title: c.title || '', outline: c.outline || '', content: c.content || '' }
        : { id: 0, title: '', outline: '', content: '' };
      state.manga.chDlg = true;
    }
    async function mnChSave() {
      const f = state.manga.chForm;
      if (!(f.title || '').trim()) return toast('请填写章节标题', 'warn');
      state.manga.chSaving = true;
      const r = f.id
        ? await callApi('nv_update_chapter', f.id,
            { title: f.title.trim(), outline: f.outline || '', content: f.content || '' })
        : await callApi('nv_add_chapter', state.manga.id, f.title.trim(), f.outline || '');
      state.manga.chSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.manga.chDlg = false;
      toast(f.id ? '章节已保存' : '章节已添加', 'success');
      mnDetail();
    }
    function mnChDel(c) {
      askConfirm({ title: '删除章节', danger: true, okText: '删除',
        message: '删除「' + (c.title || ('第' + c.no + '章')) + '」? 已生成的正文将一并删除。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('nv_delete_chapter', c.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('章节已删除', 'success');
          mnDetail();
        });
    }
    // 短剧/漫剧发起豆包任务统一走这里: 无豆包号先拦, 带上选中的豆包号
    function mnAccGate() {
      if (!state.accounts.length) {
        toast('请先到「豆包账号」扫码登录豆包账号, 登录后再生成', 'warn');
        return false;
      }
      return true;
    }
    function mnAccKey() { return state.manga.accKey || ''; }
    // ── 写小说: 生成进度(2026-12-25 第五十六批) ──
    //   大纲 → 逐章正文 都在后台队列里跑, 客户点完看不到"在运行中",
    //   以为没点上又点一次(再点一次 = 多烧一份豆包额度)。这里盖一个整窗遮罩,
    //   实时显示"第几章 / 共几章", 并给"停止"按钮。
    function mnGenInfo() {
      const mg = state.manga;
      const proj = mg.proj || {};
      const chs = mg.chapters || [];
      const total = chs.length;
      let done = 0;
      const running = [];
      for (const c of chs) {
        if (c.status === 'done') done++;
        else if (c.status === 'generating') running.push(c);
      }
      const bp = proj.status === 'blueprinting';
      const active = (bp || running.length > 0) && !mg.genHide;
      let title = '正在生成大纲…';
      let tip = 'AI 正在写全书分章大纲, 写完自动开始逐章写正文';
      if (!bp && running.length) {
        title = '正在写第 ' + (running[0].no || (done + 1)) + ' 章正文…';
        tip = '已完成 ' + done + ' / ' + total + ' 章 · 写完这一章自动接下一章';
      } else if (!bp && !running.length && total) {
        title = '正在排队写正文…';
        tip = '已完成 ' + done + ' / ' + total + ' 章';
      }
      return { active: active, title: title, tip: tip, done: done, total: total };
    }
    function mnGenHide() { state.manga.genHide = true; }
    // 2026-12-22(第十三批): 生成正文会真排一个豆包任务, 原来无在途锁 → 双击排两次。
    async function mnChGen(c) {
      if (!mnAccGate()) return;
      const mg = state.manga;
      if (mg.chBusy) return toast('上一章还在生成中, 请稍候', 'warn');
      mg.chBusy = true;
      try {
        const r = await callApi('nv_start_chapter', c.id, mnAccKey());
        if (!r.ok) return toast(r.msg || '发起失败', 'error');
        toast('第' + c.no + '章正文生成已入队', 'success');
        mnDetail();
      } finally { mg.chBusy = false; }
    }
    async function mnStartAll() {
      if (!mnAccGate()) return;
      state.manga.nvBusy = true;
      const r = await callApi('nv_start_all_chapters', state.manga.id, mnAccKey());
      state.manga.nvBusy = false;
      if (!r.ok) return toast(r.msg || '批量启动失败', 'error');
      toast('批量逐章已启动: 完成一章自动接下一章, 失败自动停', 'success');
      mnDetail();
    }
    async function mnStopAuto() {
      const r = await callApi('nv_cancel_auto', state.manga.id);
      if (!r.ok) return toast(r.msg || '操作失败', 'error');
      toast('已停止自动续章(生成中的一章会正常收尾)', 'info');
      mnDetail();
    }
    async function mnExport() {
      state.manga.nvBusy = true;
      const r = await callApi('nv_export_docx', state.manga.id);
      state.manga.nvBusy = false;
      if (!r.ok) return toast(r.msg || '导出失败', 'error');
      toast('Word 已导出(' + ((r.data && r.data.chapters) || 0) + ' 章)', 'success');
      if (r.data && r.data.path) callApi('reveal_path', r.data.path);
    }
    // ── 转漫剧(小说 → source=manga 分镜作品, 进 sb 工作台) ──
    function mnMkOpen(nv) {
      mnLoadPresets();
      // 来源标记(2026-12-21): 小说详情页的「转漫剧」明确针对当前这本;
      // 列表页/工作台的「一键转漫剧」没有明确来源 → 默认选最新创建的一本(见下)。
      // ⚠ 2026-12-21(第八批 P0): const mg 原来写在下一行, 而上面这行已经用了 mg
      //   → TDZ ReferenceError(Cannot access 'mg' before initialization),
      //   「一键转漫剧」三个入口一点就炸、弹窗根本打不开。声明必须提到最前面。
      const mg = state.manga;
      mg._mkFromProj = !nv;
      // ⚠ 2026-12-21 修正: 原来无显式来源时回落到 mg.proj(当前打开的那本),
      // 于是开着旧书点「一键转漫剧」仍会选到旧篇 —— 客户报的原问题在另一条路径上复现。
      // 现在**没有显式来源就一律用最新创建的一本**; 详情页入口才用 mg.proj。
      const useProj = !nv && !!mg.proj && mg._mkFromProj === true;
      const nid = nv ? nv.id : (useProj ? mg.proj.id : 0);
      const ntitle = nv ? nv.title : (useProj ? mg.proj.title : '');
      // 2026-12-20(客户反馈「一键转漫剧默认选到旧小说」): 没有明确来源时默认选**最新建的一本**。
      // ⚠ 复查修正: 列表服务端是按 updated_at DESC 排的, 而"最近更新"≠"最近创建" ——
      //   旧书的后台任务(大纲/正文)一完成就会把它的 updated_at 顶到最新, 于是这里
      //   又选回旧书, 客户报的原问题在另一条路径上复现。这里自己按 created_at DESC 重排。
      const byNewest = (mg.novels || []).slice().sort((a, b) => {
        const ca = Number(a.created_at || 0), cb = Number(b.created_at || 0);
        if (ca && cb && ca !== cb) return cb - ca;
        return (Number(b.id || 0) - Number(a.id || 0));
      });
      const latest = byNewest[0] || null;
      const pickId = nid || (latest ? latest.id : 0);
      const pickTitle = ntitle || (latest ? latest.title : '');
      // 目标不在列表里(刚建还没刷新) → 只把它加进下拉选项, **不污染 mg.novels**
      // (污染会在小说列表里多出一行"题材—、状态草稿、更新时间空"的假行)
      mg._mkNovel = (pickId && !(mg.novels || []).some(n => Number(n.id) === Number(pickId)))
        ? { id: pickId, title: pickTitle || ('小说 #' + pickId) } : null;
      mg.mkForm = { novel_id: pickId, title: '', preset_key: 'xianxia3d', style_custom: '' };
      mg._mkTitle = pickTitle || '';
      mg.mkDlg = true;
    }
    async function mnMkSave() {
      const mg = state.manga;
      const f = mg.mkForm;
      const nid = Number(f.novel_id) || 0;
      if (!nid) return toast('请选择要转成项目的小说', 'warn');
      const _nv = (mg.novels || []).find(n => Number(n.id) === nid)
                || (mg._mkNovel && Number(mg._mkNovel.id) === nid ? mg._mkNovel : null);
      const title = (f.title || '').trim()
                 || (((_nv && _nv.title) || '未命名') + ' · 漫剧');
      state.manga.mkSaving = true;
      // 2026-12-25(第五十六批): 「一键转漫剧」现在转成**短剧/漫剧工作台**的项目 ——
      //   工作台才是现在的主线(归纳全剧资产 → 拆分镜 → 逐镜出视频 → 拼接成片),
      //   而「③ 单集工作台」已随「短剧/漫剧制作」组一起下线。
      //   项目绑定这本小说(source_novel_id) → 第①步归纳资产时用的就是**全部章节正文**。
      const r = await callApi('md_project_create', title, '', nid,
                              f.preset_key || 'real', f.style_custom || '', '9:16');
      state.manga.mkSaving = false;
      if (!r.ok) return toast(r.msg || '创建失败', 'error');
      state.manga.mkDlg = false;
      const pid = (r.data && r.data.pid) || 0;
      toast('项目已创建, 正在进入短剧/漫剧工作台…', 'success');
      if (pid) {
        goPage('workbench');
        await mdOverview();
        mdOpen(pid);
        setHandoff('manga', '写小说 / 剧本',
                   '正文已经带进工作台项目《' + title + '》',
                   '下一步: 归纳全剧资产(读的是全部章节正文)', '去归纳资产',
                   function () { state.md.step = 1; });
        mg.nextDlg = { show: true, pid: pid, title: title,
                       chapters: (r.data && r.data.chapters) || 0, truncated: false };
      }
    }
    // ── 转漫剧后的「下一步」(2026-12-20) ──
    // 客户原话: "我本来就有剧本正文了, 不用 AI 分镜/一键成片, 怎么免费把正文变成分镜?"
    // 答案: 「按标点拆镜」是纯前端正则切句, 零调用零扣费 —— 这里直接把入口递过去。
    // 2026-12-25(第五十六批): 转完的去向改成「工作台第①步: 归纳全剧资产」 ——
    //   旧的去向是「③ 单集工作台」(已下线), 客户会被扔进一个侧栏里没有的页面。
    async function mnNextAssets() {
      state.manga.nextDlg.show = false;
      goPage('workbench');
      state.md.step = 1;
    }
    function mnNextClose() { state.manga.nextDlg.show = false; }
    // ═══ 漫剧流程步骤条(2026-12-20 客户第二次反馈「流程还是看不懂」) ═══
    // 原来顶部只有一堵 ①②③ 的文字墙 —— 现在换成 7 张卡片, 每张都写清四件事:
    //   这一步做什么 / 收什么钱 / 现在到哪一步 / 点了直接跳过去。
    // 状态全部来自真实数据(小说列表 / 大纲 / 章节统计 / 漫剧作品 / 分镜), 不写死。
    function mnFlowSteps() {
      const mg = state.manga;
      const novels = mg.novels || [];
      const proj = mg.proj || null;
      const stats = mg.stats || null;
      const works = mg.works || [];
      const work = works[0] || null;                 // 最近一个漫剧作品
      const pid = (work && work.id) || (mg.nextDlg && mg.nextDlg.pid) || 0;
      // 2026-12-21(审查 P0-2): 这 7 张流程卡**只在「漫剧」页渲染**(state.page==='manga'),
      //   原来这里用 `state.page === 'sb'` 判断"客户是不是在工作台里" → 永远 false →
      //   shotAll 永远是 0 → 第 6 步永远显示"还没发起"、第 7 步永远"等视频出完"。
      //   现在统一以**服务端返回的作品计数**(works[0].shot_count / done_count)为准,
      //   只有真的停在工作台页时才叠加实时分镜状态。
      const inWork = (state.page === 'sb' && state.sb.id === pid && !!state.sb.proj);
      const liveShots = inWork ? (state.sb.shots || []) : [];
      const shotAll = (work && Number(work.shot_count)) || liveShots.length;
      const shotDone = (work && Number(work.done_count)) || liveShots.filter(s => s.status === 'done' && s.video_path).length;
      const shotRun = liveShots.filter(s => s.status === 'queued' || s.status === 'processing').length;
      const shotKnown = (work && Number(work.shot_count)) || shotAll;
      const S = [];
      // 跨页步骤的操作位置说明(本轮菜单结构不动, 必须写清去哪个菜单找, 否则客户以为功能不见了)
      // 2026-12-22(第十批): 「剧本分镜」已挪进「短剧/漫剧制作」组, 路径文案同步改, 别让客户照着旧路径找不到
      // 2026-12-23(第四十一批): 菜单改名/重排后路径文案必须同步(否则客户照着旧名找不到)
      const WHERE_SB = '在左侧菜单「短剧/漫剧制作 → ③ 单集工作台」里操作(配素材也在那里)';
      const WHERE_SERIES = '在左侧菜单「短剧/漫剧制作 → ① 一部剧总控台」里操作';

      S.push({
        key: 'novel', no: 1, title: '写小说设定', phase: 1,
        desc: '填书名、主角、性格、世界观、冲突、文风 —— 存在本机，不花钱',
        fee: 'free', feeText: '免费',
        state: novels.length ? 'done' : 'todo',
        stateText: novels.length ? ('已建 ' + novels.length + ' 本') : '还没开始',
        // 2026-12-21(审查 P2-9): 原来这里"回到列表"调 mnBack() → **把客户正在写的小说直接关掉**
        //   (正文 / 大纲全没了, 又得重写)。改成只打开小说列表, 不动当前打开的小说。
        actText: mg.id ? '打开小说列表' : (novels.length ? '管理小说' : '新建小说'),
        primary: !novels.length,
        act: function () { if (!novels.length) mnNewOpen(); else mnNovels(); }
      });

      const bpDoing = !!(proj && proj.status === 'blueprinting');
      const bpDone = !!(proj && proj.blueprint);
      S.push({
        key: 'bp', no: 2, title: '生成全书大纲', phase: 1,
        desc: 'AI 按你的设定先排出章节结构 —— 这一步只排结构，不写正文',
        fee: 'dou', feeText: '用豆包额度',
        state: bpDoing ? 'doing' : (bpDone ? 'done' : 'todo'),
        stateText: bpDoing ? '生成中…' : (bpDone ? '大纲已生成' : (proj ? '待生成' : '先完成第 1 步')),
        actText: bpDone ? '看 / 改大纲' : (proj ? '生成大纲' : ''),
        // 2026-12-21(审查 P2-8): 没打开小说时这一步一个按钮都没有 → 死胡同。
        //   给一条直达键: 打开当前小说 / 打开小说列表, 客户不用自己猜去哪。
        act2Text: proj ? '' : (mg.id ? '刷新当前小说' : '打开小说列表'),
        primary: !!proj && !bpDone && !bpDoing,
        act: function () { if (bpDone) mnBpOpen(); else if (proj) mnBlueprint(); },
        act2: function () { if (mg.id) mnDetail(); else mnNovels(); }
      });

      const cc = (stats && Number(stats.chapter_count)) || 0;
      const cd = (stats && Number(stats.chapter_done)) || 0;
      S.push({
        key: 'text', no: 3, title: '逐章写正文', phase: 1,
        desc: '按大纲一章一章写正文，中途可停、随时能改',
        fee: 'dou', feeText: '用豆包额度',
        state: cc ? (cd >= cc ? 'done' : 'doing') : 'todo',
        stateText: cc ? ('已写 ' + cd + ' / ' + cc + ' 章') : (proj ? '待生成' : '先做第 2 步'),
        actText: (proj && cc && cd < cc) ? '批量写正文' : '',
        act2Text: proj ? '' : (mg.id ? '刷新当前小说' : '打开小说列表'),
        primary: !!(proj && cc && cd < cc),
        act: function () { mnStartAll(); },
        act2: function () { if (mg.id) mnDetail(); else mnNovels(); }
      });

      S.push({
        key: 'mk', no: 4, title: '转成漫剧', phase: 1,
        desc: '用正文建一个分镜作品并套一套画面风格 —— 这一步不花钱',
        fee: 'free', feeText: '免费',
        state: works.length ? 'done' : 'todo',
        stateText: works.length ? ('已建 ' + works.length + ' 个作品') : '还没转',
        actText: '一键转漫剧', primary: !works.length,
        act: function () { mnMkOpen(); }
      });

      S.push({
        key: 'split', no: 5, title: '把正文拆分镜', phase: 2,
        desc: '把正文切成一句一镜, 每镜 15 秒。「免费拆镜」按标点切句, 本机完成零扣费;「AI 分镜」更准但扣服务器算力',
        fee: 'free', feeText: '免费拆镜免费', feeMore: 'AI 分镜扣算力',
        where: WHERE_SB,
        state: shotKnown ? 'done' : 'todo',
        stateText: shotKnown ? ('已拆 ' + shotKnown + ' 镜') : (pid ? '还没拆' : '先做第 4 步'),
        actText: pid ? '免费拆镜' : '',
        primary: !!pid && !shotKnown,
        act: function () { mnGoSplit(pid); }
      });

      S.push({
        key: 'video', no: 6, title: '逐镜生成视频', phase: 4,
        desc: '每一镜单独出一条视频: 默认走豆包号额度(不扣算力); 换 H3 / Seedance 引擎才按次扣算力',
        fee: 'dou', feeText: '用豆包额度',
        where: WHERE_SB,
        state: shotAll ? (shotDone >= shotAll ? 'done' : (shotRun ? 'doing' : 'todo')) : 'todo',
        stateText: shotAll ? ('已出 ' + shotDone + ' / ' + shotAll + ' 条') : (pid ? '还没发起' : '先做第 5 步'),
        actText: pid ? '去逐镜批量出片' : '',
        primary: !!pid && !!shotAll && shotDone < shotAll,
        act: function () { mnGoSb(pid); }
      });

      S.push({
        key: 'export', no: 7, title: '导出成片', phase: 5,
        desc: '把分镜拼成一条完整视频，导出剪映草稿',
        fee: 'free', feeText: '免费',
        where: WHERE_SB,
        state: (shotAll && shotDone >= shotAll) ? 'done' : 'todo',
        stateText: (shotAll && shotDone >= shotAll) ? '可以导出了' : '等视频出完',
        actText: pid ? '去导出成片' : '',
        primary: false,
        act: function () { mnGoSb(pid); }
      });

      // 2026-12-23(第四十一批): 这条线原来到「导出成片」就断了 —— 走完只是一集,
      //   不是一部剧; 而「整剧成片 / 导出交付包」只在另一个菜单里, 客户两头找。
      //   现在补第 8 步把口径接上: 一集一集做完后 → 去①一部剧总控台拼整部剧。
      S.push({
        key: 'series', no: 8, title: '拼成整部剧', phase: 6,
        desc: '一集一集做完以后, 到总控台把它们拼成一条整剧成片, 或导出交付包',
        fee: 'free', feeText: '免费',
        where: WHERE_SERIES,
        state: (shotAll && shotDone >= shotAll) ? 'todo' : 'wait',
        stateText: (shotAll && shotDone >= shotAll) ? '可以拼整剧了' : '做完一集再来拼',
        actText: (shotAll && shotDone >= shotAll) ? '去拼整部剧' : '',
        primary: false,
        act: function () { goPage('sb_series'); }
      });
      // ── 第八批 UI 重整(2026-12-21): 7 张横排卡 → 2 个阶段面板 + 「现在该做什么」结论条 ──
      //   客户原话: "短剧/漫剧制作那个菜单里面的所有功能都很难用, 特别是漫剧里面的,
      //              根本都看不懂, 也不知道每个功能是干嘛的, 位置对不对"
      //   老结构的问题:
      //     · 7 张卡横排一屏, 视觉份量比页面上任何实际按钮都重, 却只描述"流程"不回答"我现在点哪";
      //     · 收费说法四种混用(免费 / 扣算力 / 豆包额度 或 算力 / 免费 或 扣算力);
      //     · 跨页步骤(拆分镜 / 逐镜视频 / 导出)点了会跳去另一个菜单, 客户以为功能不见了。
      //   新结构:
      //     1) 阶段①写剧本(3 步) / 阶段②做分镜成片(4 步), 每步一行 —— 这步干嘛 / 收不收钱 / 现在到哪;
      //     2) 页首给结论「现在该做第几步 + 点哪个按钮」, 不用客户自己扫;
      //     3) 收费角标统一三档: 免费 / 用豆包额度 / 扣算力;
      //     4) 跨页步骤标明"在左侧菜单「短剧/漫剧制作 → 剧本分镜」里操作"。
      //   状态全部来自真实数据(小说 / 大纲 / 章节 / 作品 / 分镜), 不写死。
      // 2026-12-22(第十二批): 流程面板**按页签分开** ——
      //   原来 7 步面板在「写小说 / 漫剧作品 / 剧本资产库」三个页签上一直显示,
      //   客户在「剧本资产库」里看到的却是「第 1/7 步 写小说设定」, 跟当前操作完全对不上。
      //   现在: 写小说页签只显示写剧本 3 步, 漫剧作品页签只显示做分镜成片 4 步,
      //   剧本资产库不是流程中的一步 → 不显示流程面板(改成一句定位说明)。
      const renum = (arr) => arr.map((s, i) => Object.assign({}, s, { no: i + 1 }));
      const ALL_STAGES = [
        { key: 'write', no: '阶段①', title: '写剧本', tab: 'novel',
          hint: '写设定 / 排大纲 / 写正文 —— 编辑全免费, AI 生成花你自己豆包号的额度(不扣服务器算力)',
          steps: renum(S.slice(0, 3)) },
        { key: 'make', no: '阶段②', title: '做分镜成片', tab: 'works',
          hint: '拆镜免费, AI 分镜扣算力, 逐镜视频走豆包号额度 —— 后面 3 步都在「③ 单集工作台」里做',
          steps: renum(S.slice(3)) }
      ];
      const stages = ALL_STAGES.filter(x => x.tab === (mg.tab || 'novel'));
      const stageSteps = stages.length ? stages[0].steps : [];
      // 「现在该做什么」: 取当前页签里第一个没做完的步骤
      let cur = null;
      for (const s of stageSteps) { if (s.state !== 'done') { cur = s; break; } }
      if (!cur && stageSteps.length) cur = stageSteps[stageSteps.length - 1];
      if (!cur) {
        return { stages: [], cur: { no: 0, total: 0, title: '角色场景道具', tip: '', state: 'todo',
                                    stateText: '', where: '', phase: 0, phaseName: '',
                                    actText: '', act: null, act2Text: '', act2: null } };
      }
      const c = {
        no: cur.no, total: stageSteps.length, title: cur.title, tip: cur.desc,
        state: cur.state, stateText: cur.stateText, where: cur.where || '',
        phase: cur.phase || 0, phaseName: cur.phase ? flowPhaseName(cur.phase) : '',
        actText: cur.actText || '', act: cur.act,
        act2Text: cur.act2Text || '', act2: cur.act2
      };
      // 这一步只有次按钮 → 次按钮顶上来当主按钮(别让结论条空着)
      if (!c.actText && c.act2Text) {
        c.actText = c.act2Text; c.act = c.act2; c.act2Text = ''; c.act2 = null;
      }
      return { stages: stages, cur: c };
    }
    // 名词对照表(2026-12-21 第八批): 新客户的卡点不是功能少, 是不知道这些词什么意思。
    // 折叠在漫剧页右上角「名词对照表」按钮里, 想看才展开, 不占版面。
    function mnGlossary() {
      return [
        { k: '分镜', v: '把一段正文拆成一个个画面, 每个画面就是一"镜"' },
        { k: '镜头', v: '分镜表里的一行 = 一个镜头 = 一条视频' },
        { k: '资产', v: '角色 / 场景 / 道具, 放进资产库, 分镜里用 @名字 引用' },
        { k: '基准图', v: '资产的参考图, 发起视频时自动挂给豆包, 保证全片形象一致' },
        { k: '首帧', v: '每镜视频的第一帧图, 可以先批量出图, 起始画面更稳' },
        { k: '豆包额度', v: '你自己登录的豆包账号的额度, 用它生成不扣服务器算力' },
        { k: '算力', v: '服务器的扣费余额, 只有 AI 分镜 / AI 绘图这类服务器侧操作才扣它' },
        { k: '一键成片', v: '全自动流水线: AI分镜 → 自动出资产图 → 逐镜视频 → 导出, 其中只有 AI 分镜那步扣算力' }
      ];
    }
    function mnGoSb(pid) {
      if (!pid) return;
      goPage('sb');
      setHandoff('manga', '短剧 / 漫剧制作', '来自「② 写小说/剧本」的作品', '下一步: 逐镜出片(默认花你自己豆包账号的额度)', '去逐镜批量出片',
                 function () { if (state.sb.shots && state.sb.shots.length) sbShotsVideoAll(); else toast('先拆镜才有镜头可以发起', 'info'); });
      sbOpen(pid);
    }
    async function mnGoSplit(pid) {
      if (!pid) return;
      goPage('sb');
      await sbOpen(pid);        // sbOpen 里已 await sbLoadDetail(正文/分镜都到齐)
      setHandoff('manga', '短剧 / 漫剧制作', '来自「② 写小说/剧本」的作品', '已打开「免费拆镜」窗口 —— 拆完就能逐镜出片', '', null);
      sbSplitOpen();
    }
    // ── 漫剧作品(source=manga 分镜作品) ──
    async function mnWorks() {
      state.manga.worksLoading = true;
      const r = await callApi('sb_projects', 'manga');
      state.manga.worksLoading = false;
      if (r.ok) state.manga.works = (r.data && r.data.list) || [];
    }
    function mnWorksOpen(p) {
      goPage('sb');
      setHandoff('manga', '短剧 / 漫剧制作', '来自「漫剧作品」列表', '下一步: 逐镜出片(默认花你自己豆包账号的额度)', '去逐镜批量出片',
                 function () { if (state.sb.shots && state.sb.shots.length) sbShotsVideoAll(); else toast('先拆镜才有镜头可以发起', 'info'); });
      sbOpen(p.id);
    }
    function mnWorksDel(p) {
      askConfirm({ title: '删除漫剧作品', danger: true, okText: '删除',
        message: '删除「' + (p.title || '未命名作品') + '」?\n全部分镜、资产记录将一并删除(已生成的视频文件保留)。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('sb_delete_project', p.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          toast('漫剧作品已删除', 'info');
          mnWorks();
        });
    }
    // ── 剧本资产库(lib_assets, 与 sb_assets 双向打通) ──
    // 2026-12-23(第三十三批): 改成「先选剧本 → 看/改这个剧本的参考图与资产」
    // 2026-12-23(第三十四批): 剧本资产库进页 —— 剧本清单 + 素材一起拉(单一入口, 别漏一边)。
    function mnLibEnter() { mnLibWorks(); mnLib(); }
    async function mnLib() {
      const mg = state.manga;
      mg.libLoading = true;
      const r = await callApi('al_list', mg.libKind || '', mg.libSearch || '',
                              mg.libWork || '');
      mg.libLoading = false;
      if (!r.ok) return;
      mg.libRows = (r.data && r.data.list) || [];
      // 缩略图复用 sb.thumbs 缓存(同 read_image_dataurl 链路, 不另起一套)
      mg.libRows.forEach(a => { if (a.image_path) sbThumb(a.image_path); });
    }
    // 拉剧本清单(分镜作品 + 库里已有归属的分组)
    async function mnLibWorks() {
      const mg = state.manga;
      const r = await callApi('al_works');
      if (!r.ok) return;
      mg.libWorks = (r.data && r.data.list) || [];
      mg.libAllCount = Number((r.data && r.data.total) || 0);
      mg.libNoneCount = Number((r.data && r.data.none) || 0);
    }
    // 选剧本
    function mnLibPickWork(key) {
      state.manga.libWork = String(key || '');
      mnLib();
    }
    function libWorkStyle(k) {
      return 'display:flex;align-items:center;gap:6px;padding:6px 8px;border-radius:7px;'
        + 'cursor:pointer;font-size:12.5px;line-height:1.45;'
        + (state.manga.libWork === k
            ? 'background:rgba(255,255,255,.10);font-weight:600;' : '');
    }
    function libWorkName() {
      const mg = state.manga;
      if (!mg.libWork) return '全部素材';
      if (mg.libWork === 'none') return '未归档';
      const w = (mg.libWorks || []).find(x => x.key === mg.libWork);
      return w ? (w.title || '未命名剧本') : '当前剧本';
    }
    function mnLibOpen(a) {
      state.manga.libForm = a
        ? { id: a.id, kind: a.kind || 'role', name: a.name || '',
            description: a.description || '', visual_prompt: a.visual_prompt || '',
            image_path: a.image_path || '', work: a.work_key || '' }
        : { id: 0, kind: state.manga.libKind || 'role', name: '',
            description: '', visual_prompt: '', image_path: '',
            // 新增素材默认归到当前选中的剧本(第三十三批)
            work: (state.manga.libWork && state.manga.libWork !== 'none')
                    ? state.manga.libWork : '' };
      state.manga.libDlg = true;
    }
    async function mnLibSave() {
      const f = state.manga.libForm;
      if (!(f.name || '').trim()) return toast('请填写素材名称', 'warn');
      state.manga.libSaving = true;
      const r = f.id
        ? await callApi('al_update', f.id, { kind: f.kind, name: f.name.trim(),
            description: f.description || '', visual_prompt: f.visual_prompt || '',
            image_path: f.image_path || '', work: f.work || '' })
        : await callApi('al_save', f.kind, f.name.trim(), f.description || '',
            f.visual_prompt || '', f.image_path || '', f.work || '');
      state.manga.libSaving = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      state.manga.libDlg = false;
      toast('素材已入库', 'success');
      mnLib();
    }
    function mnLibDel(a) {
      askConfirm({ title: '删除素材', danger: true, okText: '删除',
        message: '从「角色场景道具」删除「' + (a.name || '') + '」?\n只删素材库记录, 不影响各作品里已引用的资产。' })
        .then(async yes => {
          if (!yes) return;
          const r = await callApi('al_delete', a.id);
          if (!r.ok) return toast(r.msg || '删除失败', 'error');
          mnLib();
        });
    }
    async function mnLibImg() {
      const f = state.manga.libForm;
      // asset_id>0 = 给已有素材换图; 0 = 先落库再接着编辑(避免二次保存产生孤儿)
      const r = await callApi('al_pick_image', f.id || 0, f.kind || 'role',
                              (f.name || '').trim());
      if (!r.ok) return toast(r.msg || '选图失败', 'error');
      const it = r.data && r.data.item;
      if (!it) return toast('未选择图片', 'info');
      state.manga.libForm = { id: it.id, kind: it.kind || f.kind, name: it.name || f.name,
        description: f.description || '', visual_prompt: f.visual_prompt || '',
        image_path: it.image_path || '' };
      toast('图片已入库', 'success');
    }
    // 素材库基准图(第二十一批): 与作品资产同一套口径
    // (角色 1:1 设定图 / 场景 16:9 环境全景 / 道具 1:1 设定图)
    function mnLibImgTodo() {
      const mg = state.manga;
      return (mg.libRows || []).filter(a => !String(a.image_path || '').trim()
        && !Number(a.img_task_id || 0)
        && String(a.visual_prompt || a.description || '').trim()).length;
    }
    async function mnLibGenOne(a) {
      const mg = state.manga;
      if (!a || mg.libImgBusy[a.id]) return;
      mg.libImgBusy[a.id] = 1;
      try {
        const r = await callApi('al_gen_asset_image', a.id);
        if (!r.ok) return toast(r.msg || '生成失败', 'error');
        toast(r.msg || '已加入队列', 'success');
        mnLib();
      } finally { delete mg.libImgBusy[a.id]; }
    }
    async function mnLibGenAll() {
      const n = mnLibImgTodo();
      if (!n) return toast('没有需要补图的素材(要么已有图, 要么没写提示词)', 'warn');
      const yes = await askConfirm({
        title: '一键补齐素材基准图', okText: '补齐 ' + n + ' 张',
        message: '给 ' + n + ' 个还没有基准图的素材逐张生成(按张扣算力, 不占豆包账号)。\n'
                 + '本次' + shortFee('ai_image_t2i', n) + '。\n\n'
                 + '出完图可以「导入到作品」, 发起视频时就会作为参考图发给豆包。'
      });
      if (!yes) return;
      const r = await callApi('al_gen_asset_images');
      if (!r.ok) return toast(r.msg || '加入队列失败', 'error');
      toast(r.msg || '已加入队列', 'success');
      mnLib();
    }
    async function mnLibImport() {
      const kind = state.manga.libKind || 'role';
      const r = await callApi('al_import_local', kind);
      if (!r.ok) return toast(r.msg || '导入失败', 'error');
      const n = (r.data && r.data.count) || 0;
      toast(n ? ('已导入 ' + n + ' 张素材') : '未选择图片', n ? 'success' : 'info');
      if (n) mnLib();
    }
    async function mnLibPullOpen() {
      const mg = state.manga;
      mg.libPullProj = 0;
      mg.pullRows = [];
      mg.libPullLoading = true;
      mg.libPullDlg = true;
      const r = await callApi('sb_projects', '', 500);
      mg.libPullLoading = false;
      if (!r.ok) { mg.libPullDlg = false; return toast(r.msg || '分镜作品列表加载失败', 'error'); }
      mg.pullRows = (r.data && r.data.list) || [];
      if (!mg.pullRows.length)
        toast('还没有任何分镜作品 · 先到「③ 单集工作台」创建作品后再来收藏', 'info');
    }
    async function mnLibPull() {
      const pid = Number(state.manga.libPullProj) || 0;
      if (!pid) return toast('请选择分镜作品', 'warn');
      const r = await callApi('al_pull_from_project', pid);
      if (!r.ok) return toast(r.msg || '收藏失败', 'error');
      state.manga.libPullDlg = false;
      toast('已收藏 ' + ((r.data && r.data.count) || 0) + ' 条素材到「角色场景道具」', 'success');
      // 收藏完直接切到那个剧本(客户"点进剧本看它的资产"的直觉)
      const wk = String((r.data && r.data.work) || '');
      if (wk) state.manga.libWork = wk;
      mnLibEnter();
    }
    // 素材库多选 → 导入分镜作品(2026-11-26): 点卡片勾选, 再选目标作品落库
    function mnLibToggle(a) { state.manga.libSel[a.id] = !state.manga.libSel[a.id]; }
    function mnLibSelCount() { return Object.values(state.manga.libSel).filter(Boolean).length; }
    async function mnLibToProjOpen() {
      const mg = state.manga;
      const ids = Object.keys(mg.libSel).filter(k => mg.libSel[k]).map(Number);
      if (!ids.length) return toast('先点素材卡左上角勾选要导入的素材', 'warn');
      mg.libToProj = 0;
      mg.libToProjDlg = true;
      mg.libToProjLoading = true;
      const r = await callApi('sb_projects', '', 500);
      mg.libToProjLoading = false;
      if (!r.ok) { mg.libToProjDlg = false; return toast(r.msg || '作品列表加载失败', 'error'); }
      mg.libToProjRows = (r.data && r.data.list) || [];
    }
    async function mnLibToProjGo() {
      const mg = state.manga;
      const pid = Number(mg.libToProj) || 0;
      if (!pid) return toast('请选择目标作品', 'warn');
      const ids = Object.keys(mg.libSel).filter(k => mg.libSel[k]).map(Number);
      mg.libToProjSaving = true;
      const r = await callApi('al_attach_to_project', pid, ids);
      mg.libToProjSaving = false;
      if (!r.ok) return toast(r.msg || '导入失败', 'error');
      mg.libToProjDlg = false;
      mg.libSel = {};
      toast(r.msg || '已导入', 'success');
    }
    // ── 呈现辅助 ──
    function mnStatusCn(s) { return MN_STATUS_CN[s] || s || '草稿'; }
    function mnChCn(s) { return MN_CH_CN[s] || s || '待生成'; }
    function mnKindCn(k) { return MN_KIND_CN[k] || k || ''; }
    function mnNovelOpts() {
      const rows = (state.manga.novels || []).map(n => ({ value: n.id, label: n.title || ('#' + n.id) }));
      // 转漫剧弹窗的目标小说可能还没进列表 → 补进选项首位(只补选项, 不动 novels 本身)
      const extra = state.manga._mkNovel;
      if (extra && !rows.some(o => String(o.value) === String(extra.id))) {
        rows.unshift({ value: extra.id, label: extra.title || ('#' + extra.id) });
      }
      return rows;
    }
    function mnPresetName(key) {
      const p = (state.manga.presets || []).find(x => x.key === key);
      return (p && p.name) || (MN_PRESET_OPTS.find(x => x.value === key) || {}).label || key;
    }
    async function mnTick() {
      const mg = state.manga;
      if (state.page !== 'manga' || document.hidden) return;
      if (mg.tab === 'novel' && mg.id) await mnDetail();
      else if (mg.tab === 'works') mnWorks();
      // 2026-12-25(第五十批): 漫剧工作台已独立成页, 不再是 manga 页的 md 子页签
      //   (原来这一行把 mdTick 挂在 mnTick 里, 拆页后必须由独立的页 key 轮询)
    }
    function mnOnEvent(p) {
      p = p || {};
      const mg = state.manga;
      const mine = !mg.id || !p.novel_id || Number(p.novel_id) === Number(mg.id);
      if (p.event === 'blueprint_done' && !mine) {
        toast('小说「' + ((mg.novels.find(n => n.id === p.novel_id) || {}).title || p.novel_id)
              + '」大纲已生成', 'success');
      } else if (p.event === 'chapter_done' && mine) {
        toast('章节正文已生成', 'success');
      } else if (p.event === 'all_done' && mine) {
        toast('批量逐章完成: 全部章节就绪, 可导出 Word 或转漫剧', 'success');
      } else if (p.event === 'auto_stopped' && mine) {
        toast('批量逐章已停: ' + (p.reason || '生成失败'), 'error');
      } else if (p.event === 'blueprint_parse_failed' && mine) {
        toast('大纲解析失败 — 全文已留档, 点「编辑蓝图」核对后保存即可自动重建章节列表', 'error');
      } else if ((p.event === 'chapter_failed' || p.event === 'blueprint_failed') && mine) {
        toast('生成失败, 详情见小说页错误信息', 'error');
      }
      if (mine && state.page === 'manga') mnTick();
    }

    // ══ 漫剧工作台(2026-12-24, 四步流水线): ①资产 ②分镜 ③逐镜视频 ④拼接 ══
    // 与剧本分镜同范式: 校验 + js_api + md_event 呈现, 3s 轮询兜底。
    // 严禁在这里直连云端视频 API —— 全部经 md_* 桥方法, 由编排器排队扣费。
    const MD_STYLES = [
      { value: 'real',      label: '真人剧' },
      { value: 'manga2d',   label: '2D漫画版' },
      { value: 'cg3d',      label: '3D漫CG' },
      { value: 'xianxia2d', label: '国漫仙侠漫剧 2D' },
      { value: 'xianxia3d', label: '国漫仙侠漫剧 3D' },
      { value: 'city3d',    label: '国漫都市漫剧 3D' },
    ];
    const MD_AST_CN = { role: '角色', scene: '场景', prop: '道具' };
    const MD_BATCH_CN = { pending: '待生成', running: '生成中', done: '完成', failed: '失败', canceled: '已停止' };
    const MD_SHOT_CN = {
      draft: '待分镜', pending: '排队中', generating: '生成中', done: '已出片',
      failed: '失败', missing_ref: '缺参考图',
    };
    const MD_MERGE_CN = { running: '拼接中', done: '完成', failed: '失败', canceled: '已取消' };
    function mdStyles() { return MD_STYLES; }
    function mdStyleName(k) { return (MD_STYLES.find(x => x.value === k) || {}).label || (k || ''); }
    function mdAstCn(k) { return MD_AST_CN[k] || k || ''; }
    function mdBatchCn(s) { return MD_BATCH_CN[s] || s || ''; }
    function mdShotCn(s) { return MD_SHOT_CN[s] || s || '待分镜'; }
    function mdMergeCn(s) { return MD_MERGE_CN[s] || s || ''; }
    // 同步取详情数据(渲染用); 异步拉取是下方 async mdDetail(force) —— 两者绝不可同名, 函数声明提升会让后者覆盖前者
    function mdDetailData() { const d = state.md.detail; return d || {}; }
    function mdRunning(pid) {
      const p = (state.md.projects || []).find(x => Number(x.id) === Number(pid));
      return (p && p.running) || [];
    }
    function mdRunText(k) {
      return { assets: '归纳资产', img: '生成参考图', storyboard: '拆分镜', video: '逐镜生成', merge: '拼接中' }[k] || k;
    }
    // 引擎下拉: 12 引擎(md_overview.engines), 标签带计费口径, 豆包引擎注明走豆包号
    function mdEngOpts() {
      return (state.md.engines || []).map(e => ({
        value: e.key,
        label: (e.label || e.key)
          + (Number(e.need_doubao) ? ' · 豆包额度' : ' · 扣算力')
          + (e.fixed_sec ? ' · ' + e.fixed_sec + '秒/镜' : ''),
      }));
    }
    function mdEngCur() {
      return (state.md.engines || []).find(e => e.key === state.md.engKey) || null;
    }
    async function mdEnter() {
      const md = state.md;
      if (!md.engines.length) mdOverview();
      if (!(state.manga.novels || []).length && !state.manga.nvLoading) mnNovels();
      mdDbCheck();                      // 豆包号有没有绑 —— 横幅提前提示
      if (md.tab === 'ws' && md.pid) mdDetail(true);
    }
    async function mdOverview() {
      state.md.loading = true;
      const r = await callApi('md_overview');
      state.md.loading = false;
      if (r.ok) {
        state.md.projects = (r.data && r.data.projects) || [];
        state.md.engines = (r.data && r.data.engines) || [];
        if (!state.md.engKey && state.md.engines.length) state.md.engKey = state.md.engines[0].key;
        if (state.md.page > mdPages()) state.md.page = mdPages();   // 删项目后页码越界回收
      } else if (r.msg) toast(r.msg, 'error');
    }
    async function mdOpen(pid) {
      state.md.pid = Number(pid) || 0;
      state.md.tab = 'ws';
      state.md.step = 1;        // 每次打开都从第①步(资产归纳)开始
      state.md.detail = null;
      state.md.precheck = null;
      state.md.planName = '';
      mdDetail(true);
    }
    function mdBack() {
      state.md.tab = 'list';
      state.md.pid = 0;
      state.md.detail = null;
      mdOverview();
    }
    // 2026-12-25(第五十批): 「新建短剧」「新建漫剧」两个入口(用户要求工作台第一屏先建剧)。
    //   短剧 = 真人剧画风(style_key='real'), 漫剧 = 2D漫画版('manga2d') —— 同一套 md 项目
    //   体系, 只是画风默认不同, 不新建第二套后端。
    function mdKindCn(p) {
      return String((p || {}).style_key || '') === 'real' ? '短剧' : '漫剧';
    }
    function mdCreateTitle() {
      return state.md.createKind === 'drama' ? '新建短剧' : '新建漫剧';
    }
    function mdCreateOpen(kind) {
      const k = (kind === 'drama') ? 'drama' : 'manga';
      state.md.createKind = k;
      state.md.createForm = {
        title: '', novel_id: 0,
        style_key: k === 'drama' ? 'real' : 'manga2d',
        ratio: '9:16', text: '',
      };
      state.md.createMode = 'novel';
      state.md.createScriptPath = '';
      state.md.createDlg = true;
    }
    function mdCreateMode(m) {
      state.md.createMode = m;
      state.md.createScriptPath = '';
    }
    async function mdPickScriptFile() {
      const r = await callApi('md_pick_script_file');
      const p = (r.ok && r.data && r.data.path) || '';
      if (p) state.md.createScriptPath = p;
    }
    async function mdCreate() {
      const f = state.md.createForm;
      const title = (f.title || '').trim();
      if (!title) return toast('请填写' + (state.md.createKind === 'drama' ? '短剧' : '漫剧') + '名称', 'warn');
      const mode = state.md.createMode;
      if (mode === 'novel' && !f.novel_id) return toast('请选择来源小说', 'warn');
      if (mode === 'text' && !(f.text || '').trim()) return toast('请粘贴剧本正文', 'warn');
      if (mode === 'file' && !state.md.createScriptPath) return toast('请先选择剧本文本文件(.txt/.md)', 'warn');
      state.md.creating = true;
      let r;
      if (mode === 'novel') {
        r = await callApi('md_project_create', title, '', f.novel_id, f.style_key, '', f.ratio);
      } else if (mode === 'text') {
        r = await callApi('md_project_create', title, f.text || '', 0, f.style_key, '', f.ratio);
      } else {
        r = await callApi('md_project_create_file', state.md.createScriptPath, title, f.style_key, '', f.ratio);
      }
      state.md.creating = false;
      if (!r.ok) return toast(r.msg || '创建失败', 'error');
      state.md.createDlg = false;
      toast((state.md.createKind === 'drama' ? '短剧' : '漫剧') + '已创建, 共 '
        + ((r.data && r.data.chapters) || 0) + ' 章 — 从第①步开始', 'success');
      await mdOverview();
      mdOpen((r.data && r.data.pid) || 0);
    }
    // ── 资产同步到角色场景道具库(2026-12-25 第五十批): md_assets → lib_assets ──
    // 「按剧本整理所有资产图」要成为一步, 关键就是这一步能把资产沉淀进角色场景道具库
    // (work_kind='manga'), 换个项目还能直接复用, 不再每部剧重画一遍。
    async function mdLibSync() {
      if (!state.md.pid) return toast('先打开一个项目', 'warn');
      state.md.libSyncing = true;
      const r = await callApi('md_assets_lib_sync', state.md.pid);
      state.md.libSyncing = false;
      if (!r.ok) return toast(r.msg || '同步失败', 'error');
      const d = r.data || {};
      toast('已同步 ' + (d.synced || 0) + ' 条资产到角色场景道具库(新增 ' + (d.created || 0)
        + ' · 更新 ' + (d.updated || 0) + ')', 'success');
      mdDetail(true);
    }
    async function mdProjectSave() {
      const p = mdDetailData().project;
      if (!p) return;
      state.md.busy = true;
      const r = await callApi('md_project_update', state.md.pid, {
        title: (p.title || '').trim() || ('漫剧 #' + state.md.pid),
        style_key: p.style_key || 'real', ratio: p.ratio || '9:16',
      });
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('项目设置已保存', 'success');
      mdDetail(true); mdOverview();
    }
    async function mdProjectDel(p) {
      if (!p || !p.id) return;
      if (!confirm('删除漫剧「' + (p.title || ('#' + p.id)) + '」? 已生成的镜头/参考图/成片记录都会一并删除, 不可恢复。')) return;
      const r = await callApi('md_project_delete', p.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('已删除', 'success');
      if (state.md.pid === p.id) mdBack(); else mdOverview();
    }
    async function mdStopAll() {
      if (!state.md.pid) return;
      state.md.busy = true;
      const r = await callApi('md_stop_all', state.md.pid);
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '停止失败', 'error');
      toast('已请求全部停止', 'success');
      mdDetail(true); mdOverview();
    }
    // ── 详情与刷新(推送热更 + 3s 轮询兜底共用) ──
    function mdDetailSoon() {
      const md = state.md;
      const now = Date.now();
      if (now - (md._detailAt || 0) < 900) return;
      md._detailAt = now;
      mdDetail(true);
    }
    async function mdDetail(force) {
      const md = state.md;
      if (!md.pid) return;
      if (!force && document.hidden) return;
      const r = await callApi('md_project_detail', md.pid);
      if (!r.ok) {
        if (r.msg) toast(r.msg, 'error');
        return;
      }
      if (r.data) state.md.detail = r.data;
      // 详情带回 running → 顺手更新列表里的运行态(步骤条/状态条才能实时显示"进行中")
      const run = (r.data && r.data.running) || null;
      if (run) {
        const pr = (state.md.projects || []).find(x => Number(x.id) === Number(state.md.pid));
        if (pr) pr.running = run;
      }
      // 引擎在列表页没加载出来时(直达详情)补一次
      if (!state.md.engines.length) mdOverview();
      // 资产缩略图(本地图 → dataURL)
      mdLoadThumbs();
      // 已同步进全局角色库的条数(资产条数变了才去问, 不每秒轮询)
      const cnt = ((state.md.detail || {}).assets || []).length;
      if (state.md._assetCnt !== cnt) {
        state.md._assetCnt = cnt;
        const lr = await callApi('md_assets_lib_synced', state.md.pid);
        state.md.libSynced = (lr.ok && lr.data && Number(lr.data.synced)) || 0;
      }
    }
    async function mdTick() {
      const md = state.md;
      // 2026-12-25(第五十批): 独立页后页 key 变了 —— 还写 'manga' 会让兜底轮询永远不跑
      if (state.page !== 'workbench' || md.tab !== 'ws' || !md.pid || document.hidden) return;
      await mdDetail(true);
    }
    function mdOnEvent(p) {
      p = p || {};
      const pid = Number(p.pid || 0);
      // 不是当前打开的项目: 只给终态轻提醒
      if (!pid || pid !== state.md.pid) {
        const finalKinds = { assets_done: '全剧资产归纳完成', sb_done: '分镜拆解完成',
                            video_gen_done: '逐镜生成完成' };
        if (finalKinds[p.kind]) toast('漫剧: ' + finalKinds[p.kind], 'success');
        return;
      }
      const k = String(p.kind || '');
      if (k === 'assets_started') mdLockSet('已入队, 正在逐段读取剧本…');
      else if (k === 'assets_progress') mdLockSet('已归纳 ' + (p.seg_idx || 0) + '/' + (p.total || 0) + ' 段, 共 ' + (p.assets || 0) + ' 条资产');
      else if (k === 'assets_done') {
        mdLockClose();
        const _fa = Number(p.failed || 0);
        toast('第①步 全剧资产归纳完成 · ' + (p.assets || 0) + ' 条资产'
              + (_fa ? ' · ' + _fa + ' 段失败' : ''), _fa ? 'warn' : 'success');
      }
      else if (k === 'assets_stopped') { mdLockClose(); toast('资产归纳已停止', 'info'); }
      else if (k === 'assets_error') { mdLockClose(); toast('资产归纳失败: ' + (p.msg || '未知原因'), 'error'); }
      else if (k === 'assets_manual') { /* 手动归纳: 界面自己刷新 */ }
      else if (k === 'asset_img_started') mdLockSet('已入队, 正在逐张出图…');
      else if (k === 'asset_img_done') mdLockSet('已出一张, 队列继续跑…');
      else if (k === 'asset_img_done_all') {
        mdLockClose();
        toast(Number(p.only_asset) ? '参考图已生成' : '第①步 参考图已全部生成', 'success');
      }
      else if (k === 'asset_img_stopped') { mdLockClose(); toast('参考图生成已停止', 'info'); }
      else if (k === 'asset_img_blocked') { mdLockClose(); toast('参考图被拦截: ' + (p.msg || '部分素材未生成'), 'warn'); }
      else if (k === 'asset_img_error') { /* 单张失败, 不关遮罩(队列还在跑) */ }
      else if (k === 'sb_done') toast('第②步 分镜拆解完成', 'success');
      else if (k === 'sb_stopped') toast('分镜拆解已停止', 'info');
      else if (k === 'sb_error') toast('分镜拆解失败: ' + (p.msg || '未知原因'), 'error');
      else if (k === 'video_gen_done') toast('第③步 逐镜生成完成, 可去第④步拼接成片', 'success');
      else if (k === 'video_gen_stopped') toast('逐镜生成已停止', 'info');
      else if (k === 'video_gen_blocked') toast('逐镜生成被拦截: ' + (p.msg || '请看预检结果'), 'warn');
      else if (k === 'video_gen_shot_done') { /* 单镜完成, 静默刷新 */ }
      else if (k === 'video_gen_shot_error') toast('镜头生成失败: ' + (p.msg || '未知原因'), 'error');
      mdDetailSoon();
    }
    // ── 第①步 全剧资产 ──
    function mdAssets(kind) {
      return (mdDetailData().assets || []).filter(a => a.kind === kind);
    }
    function mdAstImgStat(a) {
      if (a.image_path) return { text: '有图', cls: 'ok' };
      if (!Number(a.need_image)) return { text: '不需要图', cls: 'dim' };
      if (a.status === 'generating') return { text: '生成中', cls: 'run' };
      if (a.status === 'failed') return { text: '生成失败', cls: 'bad' };
      return { text: '缺图', cls: 'warn' };
    }
    function mdAnyRun(kind) { return mdRunning(state.md.pid).includes(kind); }

    // ── 工作台分步(Tab · 2026-12-25 第五十五批) ──
    //   客户原话「不能一个页面排完全部步骤啊, 那样很乱的」→ 四步拆成四个 Tab,
    //   每步只露自己那部分, 顶上再给一条步骤条(做完/在跑/待开始 一眼可见)。
    const MD_STEPS = [
      { no: 1, t: '资产归纳', d: '角色 / 场景 / 道具 + 参考图' },
      { no: 2, t: '分镜脚本', d: '固定 15 秒一镜' },
      { no: 3, t: '逐镜出片', d: '挑引擎批量生成' },
      { no: 4, t: '拼接成片', d: '本机 ffmpeg 免费拼' },
    ];
    const MD_ASSET_KINDS = [
      { k: 'role', t: '角色', ico: 'avatar', d: '每镜出镜的人, 默认要参考图' },
      { k: 'scene', t: '场景', ico: 'image', d: '拍发生的空间, 默认不用图' },
      { k: 'prop', t: '道具', ico: 'package', d: '手里 / 桌上的东西, 默认不用图' },
    ];
    function mdSteps() { return MD_STEPS; }
    function mdAssetKinds() { return MD_ASSET_KINDS; }
    function mdGoStep(n) {
      const no = Number(n) || 1;
      if (no < 1 || no > MD_STEPS.length) return;
      state.md.step = no;
      state.md.precheck = null;
    }
    function mdStepTitle(no) {
      const s = MD_STEPS.find(x => x.no === Number(no));
      return s ? (s.t + ' · ' + s.d) : '';
    }
    function mdStepDone(no) {
      const d = mdDetailData();
      if (Number(no) === 1) return (d.assets || []).length > 0;
      if (Number(no) === 2) return (d.shots || []).length > 0;
      if (Number(no) === 3) {
        const s = d.shots || [];
        return s.length > 0 && s.every(x => x.active_video && x.active_video.video_path);
      }
      if (Number(no) === 4) return (d.merge_history || []).some(h => h.status === 'done');
      return false;
    }
    function mdStepRun(no) {
      if (Number(no) === 1) return mdAnyRun('assets') || mdAnyRun('img');
      if (Number(no) === 2) return mdAnyRun('storyboard');
      if (Number(no) === 3) return mdAnyRun('video');
      if (Number(no) === 4) return mdAnyRun('merge');
      return false;
    }
    function mdStepCls(no) {
      if (mdStepRun(no)) return 'run';
      if (mdStepDone(no)) return 'ok';
      return '';
    }
    function mdStepState(no) {
      if (mdStepRun(no)) return '进行中';
      if (mdStepDone(no)) return '已完成';
      return '待开始';
    }
    // 归纳和出图共用同一个项目级运行槽, 后端把种类分开报(assets / img)
    function mdImgRunning() { return mdAnyRun('img'); }
    function mdAssetImgOpts() {
      return [
        { value: 'doubao', label: '豆包图片(用豆包额度)' },
        { value: 'cloud', label: 'AI 绘图(扣算力)' },
      ];
    }
    function mdNeedImgCount() {
      return (mdDetailData().assets || []).filter(a => Number(a.need_image) && !a.image_path).length;
    }
    function mdImgDoneCount() {
      return (mdDetailData().assets || []).filter(a => a.image_path).length;
    }
    // ── 全局 loading 遮罩(工作台专用) ──
    //   归纳 / 出图都是「后台队列」在跑: 点下去先盖整窗, 客户知道在运行,
    //   不会以为没点上再点一次(再点一次 = 多扣一份豆包额度)。
    function mdLockOpen(title, tip) {
      state.md.lock.open = true;
      state.md.lock.title = title || '正在处理…';
      state.md.lock.tip = tip || '';
    }
    function mdLockSet(tip) { if (state.md.lock.open) state.md.lock.tip = tip || ''; }
    function mdLockClose() { state.md.lock.open = false; state.md.lock.tip = ''; }
    function mdLockBack() { state.md.lock.open = false; }   // 转后台运行
    // ── 豆包号绑定检查(发起前拦一道) ──
    // 2026-12-25(第五十六批, 用户原话"我明明绑定了, 却提示我没有绑定豆包账号"):
    //   老版把结果**永久缓存**在 md.db 里 —— 第一次查的时候(引擎还没起来/接口报错)
    //   就把"没绑号"钉死了, 后来绑好了也一直弹这个提示, 客户怎么点都没用。
    //   现在: 查失败不再是"没绑号"(把接口错误原样透出); 失败结果不缓存(下次重查);
    //   账号文件在但读不出来(设备指纹变了)单独给"重新导入 Cookie"的提示。
    async function mdDbCheck(force) {
      const md = state.md;
      if (md.db && md.db.checked && md.db.ok && !force) return md.db;
      let r = null;
      try { r = await callApi('doubao_accounts'); } catch (e) { r = null; }
      if (!r || !r.ok) {
        md.db = { checked: true, ok: false, count: 0, unreadable: 0,
                  msg: (r && r.msg) || '查询本机豆包号失败(客户端异常), 请重启客户端后再试' };
        return md.db;
      }
      const data = r.data || {};
      const accts = data.accounts || [];
      const unreadable = Number(data.unreadable || 0);
      md.db = { checked: true, ok: accts.length > 0, count: accts.length,
                unreadable: unreadable,
                msg: accts.length ? '' : (unreadable > 0
                  ? ('本机有 ' + unreadable + ' 个豆包号的登录态读不出来(设备指纹可能变了), 请到「豆包账号」重新导入 Cookie 登录')
                  : '本机还没有绑定豆包号 —— 豆包会话 / 豆包图片这两条通道都要用已登录的豆包账号。') };
      return md.db;
    }
    // 全剧资产归纳的**数据源**(2026-12-25 第五十六批 理清):
    //   · 绑定小说的项目 → 小说**全部**章节正文(有几章就分析几章, 不截断)
    //   · 客户自己的剧本 → 剧本原文(整体切段)
    // 界面上写清楚, 客户不用猜"AI 到底读的是哪部分"。
    function mdSourceInfo() {
      const d = state.md.detail || {};
      const p = d.project || {};
      const chs = d.chapters || [];
      let chars = 0;
      for (const c of chs) chars += (c.content || '').length;
      const kn = Math.round(chars / 1000);
      if (p.source_type === 'novel') {
        return { kind: 'novel', chapters: chs.length, chars: chars,
                 text: '分析来源: 小说《' + (p.title || '') + '》· 全部 ' + chs.length
                       + ' 章正文 · ' + kn + ' 千字' };
      }
      return { kind: 'script', chapters: chs.length, chars: chars,
               text: '分析来源: 剧本原文 · ' + chs.length + ' 段 · ' + kn + ' 千字' };
    }
    // 豆包号选项(2026-12-25 第五十六批): 自动(空) + 已绑定的号
    function mdAccOptions() {
      const list = [];
      try {
        const acc = accountOptions && accountOptions.value ? accountOptions.value : [];
        for (const a of acc) list.push({ value: a.value, label: a.label });
      } catch (e) { /* 账号还没拉下来就只给自动项 */ }
      return [{ value: '', label: '自动选择(空闲的豆包号优先)' }].concat(list);
    }
    function mdDbGoBind() {
      state.md.dbDlg = false;
      goPage('accs');
    }
    // ── 手动归纳(客户自己报角色/场景/道具名字) ──
    function mdManualOpen() {
      state.md.manualForm = { role: '', scene: '', prop: '' };
      state.md.manualDlg = true;
    }
    function mdManualParse(text, kind) {
      const out = [];
      String(text || '').split(/\r?\n/).forEach(line => {
        const s = String(line || '').trim();
        if (!s) return;
        const parts = s.split(/[|｜]/);
        const name = (parts[0] || '').trim();
        const appearance = parts.slice(1).join(' ').trim();
        if (!name) return;
        out.push({ kind: kind, name: name, appearance: appearance,
                   need_image: kind === 'role' ? 1 : 0 });
      });
      return out;
    }
    async function mdManualSave() {
      const f = state.md.manualForm;
      const items = []
        .concat(mdManualParse(f.role, 'role'))
        .concat(mdManualParse(f.scene, 'scene'))
        .concat(mdManualParse(f.prop, 'prop'));
      if (!items.length) return toast('请至少填一个资产名字', 'warn');
      state.md.manualBusy = true;
      const r = await callApi('md_assets_manual', state.md.pid, items);
      state.md.manualBusy = false;
      if (!r.ok) return toast(r.msg || '添加失败', 'error');
      state.md.manualDlg = false;
      toast('已手动添加 ' + ((r.data && r.data.added) || items.length) + ' 条资产', 'success');
      mdDetail(true);
    }
    // ── 资产缩略图(本地图 → dataURL; file:// 外链在 WebView2 受限) ──
    function mdAssetThumb(a) {
      const p = (a && a.image_path) || '';
      if (!p) return '';
      return state.md.thumbs[p] || '';
    }
    async function mdLoadThumbs() {
      const md = state.md;
      const list = mdDetailData().assets || [];
      for (const a of list) {
        const p = a.image_path || '';
        if (!p || md.thumbs[p] !== undefined) continue;
        try {
          const r = await callApi('read_image_dataurl', p);
          md.thumbs[p] = (r.ok && r.data && r.data.url) || '';
        } catch (e) { md.thumbs[p] = ''; }
      }
    }
    // ── 项目列表分页 ──
    function mdPageSize() { return 12; }
    function mdPages() {
      return Math.max(1, Math.ceil((state.md.projects || []).length / mdPageSize()));
    }
    function mdProjectsPage() {
      const p = Math.max(1, Number(state.md.page) || 1);
      const size = mdPageSize();
      return (state.md.projects || []).slice((p - 1) * size, p * size);
    }
    // ── 本镜绑定的资产(第五十七批): 界面即时显示, 不用等接口 ──
    //   资产名索引(名字 + 别名) → 判断"这一镜写的名字在资产库里有没有"。
    function mdAssetNameSet() {
      const d = state.md.detail;
      if (state.md._nameSet && state.md._nsFor === d) return state.md._nameSet;
      const set = {};
      const list = (d && d.assets) || [];
      for (const a of list) {
        const put = (nm) => {
          const k = String(nm || '').replace(/^@/, '').trim().toLowerCase();
          if (k) set[k] = true;
        };
        put(a.name);
        for (const al of (a.aliases || [])) put(al);
      }
      state.md._nameSet = set;
      state.md._nsFor = d;
      return set;
    }
    function mdNameKnown(name, set) {
      const raw = String(name || '').replace(/^@/, '').trim();
      if (!raw) return true;
      const k = raw.toLowerCase();
      if (set[k]) return true;
      for (const kk in set) {
        if (!kk) continue;
        if (kk.length >= 2 && kk.indexOf(k) >= 0) return true;
        if (k.length >= 2 && k.indexOf(kk) >= 0) return true;
      }
      return false;
    }
    function mdShotBind(shot) {
      if (!shot) return { parts: [], unmatched: [] };
      const set = mdAssetNameSet();
      const parts = [], unmatched = [];
      const push = (nm, kind, sp) => {
        const t = String(nm || '').trim();
        if (!t) return;
        const ok = mdNameKnown(t, set);
        if (!ok) unmatched.push(t);
        parts.push({ t: t, k: kind, sp: !!sp, ok: ok });
      };
      const sps = shot.speakers || [];
      for (const n of sps) push(n, 'role', true);
      for (const n of (shot.cast || [])) {
        if (sps.indexOf(n) >= 0) continue;
        push(n, 'role', false);
      }
      push(shot.scene_name, 'scene', false);
      for (const p of (shot.props || [])) push(p, 'prop', false);
      return { parts: parts, unmatched: unmatched };
    }
    function mdShotBindText(shot) {
      const b = mdShotBind(shot);
      if (!b.parts.length) return '—';
      return b.parts.map(p => (p.sp ? p.t + '(说话)' : p.t) + (p.ok ? '' : ' ⚠未匹配')).join(' · ');
    }
    // 单镜提示词预览(只读 · 不派任务 · 不扣费)
    async function mdShotPromptOpen(shot) {
      if (!shot) return;
      state.md.shotDlg = { open: true, loading: true, data: null, shot: shot };
      const eng = state.md.engKey || 'doubao';
      const r = await callApi('md_shot_prompt', state.md.pid, shot.id, eng);
      state.md.shotDlg.loading = false;
      if (!r.ok) { toast(r.msg || '读取失败', 'error'); state.md.shotDlg.open = false; return; }
      state.md.shotDlg.data = r.data || {};
    }
    function mdShotDlgClose() {
      state.md.shotDlg.open = false;
      state.md.shotDlg.data = null;
      state.md.shotDlg.loading = false;
    }
    async function mdShotIgnore(shot, on) {
      if (!shot) return;
      const r = await callApi('md_shot_set_ignore_missing', shot.id, !!on);
      if (!r.ok) return toast(r.msg || '设置失败', 'error');
      toast(on ? '已忽略本镜缺失参考图(会有变脸风险)' : '已恢复严格校验', 'success');
      await mdShotPromptOpen(shot);
      mdDetail(true);
    }
    function mdShotsIgnoreState() {
      const list = mdShots();
      if (!list.length) return 0;
      let on = 0;
      for (const s of list) if (Number(s.ignore_missing)) on++;
      return on === list.length ? 1 : (on > 0 ? 2 : 0);
    }
    async function mdShotsIgnoreToggle() {
      const r = await callApi('md_shots_set_ignore_missing', state.md.pid,
                              mdShotsIgnoreState() !== 1);
      if (!r.ok) return toast(r.msg || '设置失败', 'error');
      toast(mdShotsIgnoreState() === 1 ? '已恢复严格校验(缺参考图会被拦下)' : '已全片忽略缺失参考图(会有变脸风险)', 'success');
      mdDetail(true);
    }
    // 选中的豆包号可能已经被删了 —— 不在就退回"自动选择",
    // 否则队列会一直等一个不存在的号, 任务永远派不出去(客户看着像卡死)。
    function mdAccKey() {
      const k = state.md.accKey || '';
      if (!k) return '';
      const list = state.accounts || [];
      if (!list.length) return k;              // 账号列表还没拉下来, 先按选的走
      if (list.some(a => a && a.key === k)) return k;
      state.md.accKey = '';
      toast('选中的豆包号已经不在了, 改用自动选择', 'info');
      return '';
    }
    async function mdAssetsStart() {
      if (mdAnyRun('assets') || mdAnyRun('img')) return toast('资产任务正在进行中, 请等它结束', 'warn');
      if (!mdDetailData().project) return;
      mdLockOpen('正在归纳全剧资产…', '按章节逐段读剧本, 抽出角色 / 场景 / 道具');
      if (state.md.assetMode === 'doubao') {
        const db = await mdDbCheck();
        if (!db.ok) { mdLockClose(); state.md.dbDlg = true; return; }
      }
      state.md.busy = true;
      const r = await callApi('md_assets_start', state.md.pid, state.md.assetMode,
                              { account_key: mdAccKey() });
      state.md.busy = false;
      if (!r.ok) { mdLockClose(); return toast(r.msg || '启动失败', 'error'); }
      toast('已开始归纳全剧资产(' + (state.md.assetMode === 'cloud' ? '服务端 AI' : '豆包会话') + ')', 'success');
      mdDetail(true);
    }
    async function mdAssetsStop() {
      const r = await callApi('md_assets_stop', state.md.pid);
      if (!r.ok) return toast(r.msg || '停止失败', 'error');
      toast('已请求停止归纳', 'info');
    }
    async function mdAssetsImgStart() {
      // img 与资产归纳共用同一个项目级运行槽(_asset_runs), 守卫同款
      if (mdAnyRun('assets') || mdAnyRun('img')) return toast('资产/参考图任务正在进行中', 'warn');
      if (!mdNeedImgCount()) return toast('没有待出图的资产(全部已有参考图)', 'warn');
      mdLockOpen('正在生成参考图…', '后台队列逐张出图, 角色图固定出人物三视图');
      if (state.md.assetImgEng === 'doubao') {
        const db = await mdDbCheck();
        if (!db.ok) { mdLockClose(); state.md.dbDlg = true; return; }
      }
      state.md.busy = true;
      const r = await callApi('md_assets_img_start', state.md.pid, state.md.assetImgEng, {});
      state.md.busy = false;
      if (!r.ok) { mdLockClose(); return toast(r.msg || '启动失败', 'error'); }
      toast('已开始生成参考图(' + (state.md.assetImgEng === 'cloud' ? 'AI绘图·扣算力' : '豆包图片') + ')', 'success');
      mdDetail(true);
    }

    // ── 单条资产出图(卡片上的「生成」按钮) ──
    async function mdAssetImgOne(a) {
      if (!a) return;
      if (mdAnyRun('assets') || mdAnyRun('img')) return toast('资产任务正在进行中, 请等它结束', 'warn');
      mdLockOpen('正在生成参考图…', '「' + (a.name || '') + '」出图中');
      if (state.md.assetImgEng === 'doubao') {
        const db = await mdDbCheck();
        if (!db.ok) { mdLockClose(); state.md.dbDlg = true; return; }
      }
      state.md.busy = true;
      const r = await callApi('md_asset_img_one', state.md.pid, a.id, state.md.assetImgEng);
      state.md.busy = false;
      if (!r.ok) { mdLockClose(); return toast(r.msg || '启动失败', 'error'); }
      toast('「' + (a.name || '') + '」已入队出图', 'success');
      mdDetail(true);
    }

    // ── 删掉一条资产 ──
    async function mdAssetDel(a) {
      if (!a) return;
      if (!confirm('删除资产「' + (a.name || '') + '」? 之后可以重新归纳或手动添加回来。')) return;
      const r = await callApi('md_asset_delete', state.md.pid, a.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      toast('已删除', 'success');
      mdDetail(true);
    }
    async function mdAssetsImgStop() {
      const r = await callApi('md_assets_img_stop', state.md.pid);
      if (!r.ok) return toast(r.msg || '停止失败', 'error');
      toast('已请求停止参考图', 'info');
    }
    async function mdAssetPick(a) {
      const r = await callApi('md_asset_pick_image', state.md.pid, a.id);
      if (!r.ok) return toast(r.msg || '选择失败', 'error');
      if (r.data && r.data.path) { toast('参考图已更新', 'success'); mdDetail(true); }
    }
    async function mdAssetNeedToggle(a) {
      const r = await callApi('md_asset_need_image', a.id, !Number(a.need_image));
      if (!r.ok) return toast(r.msg || '设置失败', 'error');
      mdDetail(true);
    }
    // ── 第②步 固定15秒分镜 ──
    function mdBatches() { return mdDetailData().batches || []; }
    function mdShots() { return mdDetailData().shots || []; }
    async function mdSbStart() {
      if (mdAnyRun('storyboard')) return toast('分镜拆解正在进行中', 'warn');
      state.md.busy = true;
      const r = await callApi('md_storyboard_start', state.md.pid, state.md.sbMode,
                              { account_key: mdAccKey() });
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '启动失败', 'error');
      toast('已开始拆分镜(' + (state.md.sbMode === 'cloud' ? '服务端·扣算力' : '豆包会话') + ')', 'success');
      mdDetail(true);
    }
    async function mdSbStop() {
      const r = await callApi('md_storyboard_stop', state.md.pid);
      if (!r.ok) return toast(r.msg || '停止失败', 'error');
      toast('已请求停止拆分镜', 'info');
    }
    async function mdSbReset() {
      if (!confirm('重置会清空全部已拆镜头与批次, 重新从第①步的资产开始拆。确定继续?')) return;
      state.md.busy = true;
      const r = await callApi('md_storyboard_reset', state.md.pid);
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '重置失败', 'error');
      toast('分镜已重置, 可重新拆解', 'success');
      state.md.precheck = null;
      mdDetail(true);
    }
    // ── 第③步 12 引擎逐镜生成视频 ──
    function mdEngNote(e) {
      if (!e) return '';
      const bits = [];
      if (e.note) bits.push(e.note);
      if (Number(e.supports_audio)) bits.push('支持音频');
      if (Number(e.max_images)) bits.push('参考图≤' + e.max_images);
      return bits.join(' · ');
    }
    async function mdPrecheck() {
      if (!state.md.engKey) return toast('请先选择生成引擎', 'warn');
      state.md.prechecking = true;
      const r = await callApi('md_video_precheck', state.md.pid, state.md.engKey, {});
      state.md.prechecking = false;
      if (!r.ok) return toast(r.msg || '预检失败', 'error');
      state.md.precheck = r.data || null;
      const pc = r.data || {};
      if (!pc.ok) toast('预检未通过: ' + (pc.blocked_count || 0) + ' 个镜头被拦截', 'warn');
      else toast('预检通过: ' + (pc.gen_shots || 0) + ' 镜待生成, 预计扣 ' + (pc.price || 0) + ' 算力', 'success');
    }
    async function mdVideoStart() {
      if (mdAnyRun('video')) return toast('逐镜生成正在进行中', 'warn');
      if (!state.md.engKey) return toast('请先选择生成引擎', 'warn');
      state.md.busy = true;
      const r = await callApi('md_video_start', state.md.pid, state.md.engKey, {});
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '启动失败', 'error');
      toast('已开始逐镜生成(' + ((mdEngCur() || {}).label || state.md.engKey) + ')', 'success');
      mdDetail(true);
    }
    async function mdVideoStop() {
      const r = await callApi('md_video_stop', state.md.pid);
      if (!r.ok) return toast(r.msg || '停止失败', 'error');
      toast('已请求停止逐镜生成', 'info');
    }
    async function mdShotRetry(s) {
      if (!state.md.engKey) return toast('请先选择生成引擎', 'warn');
      const r = await callApi('md_shot_generate', s.id, state.md.engKey, {});
      if (!r.ok) return toast(r.msg || '重试失败', 'error');
      toast('镜头 ' + s.shot_no + ' 已重新入队', 'success');
      mdDetail(true);
    }
    async function mdShotReveal(s) {
      const av = s.active_video || {};
      if (!av.video_path) return toast('该镜头还没有可用成片', 'warn');
      const r = await callApi('reveal_path', av.video_path);
      if (!r.ok) toast(r.msg || '打开失败', 'error');
    }
    // ── 第④步 拼接成片(本机 ffmpeg, 免费) ──
    function mdMergeHistory() { return mdDetailData().merge_history || []; }
    function mdDoneShots() {
      return mdShots().filter(s => s.active_video && s.active_video.video_path);
    }
    async function mdMergeStart() {
      if (mdAnyRun('merge')) return toast('拼接正在进行中', 'warn');
      const shots = mdDoneShots();
      if (!shots.length) return toast('还没有镜头出片, 先完成第③步', 'warn');
      state.md.busy = true;
      const r = await callApi('md_merge_start', state.md.pid, [], (state.md.planName || '').trim());
      state.md.busy = false;
      if (!r.ok) return toast(r.msg || '拼接启动失败', 'error');
      const d = r.data || {};
      if (d.missing && Number(d.missing.length)) {
        toast('有 ' + d.missing.length + ' 个镜头缺成片已跳过, 其余 ' + (d.clips || shots.length) + ' 镜开始拼接', 'warn');
      } else {
        toast('开始拼接 ' + (d.clips || shots.length) + ' 个镜头(本机 ffmpeg·免费)', 'success');
      }
      mdDetail(true);
    }
    async function mdMergeReveal(h) {
      if (!h || !h.output_path) return;
      const r = await callApi('reveal_path', h.output_path);
      if (!r.ok) toast(r.msg || '打开失败', 'error');
    }
    function mdFmtDur(sec) {
      const n = Number(sec) || 0;
      return n >= 60 ? Math.floor(n / 60) + '分' + Math.round(n % 60) + '秒' : Math.round(n * 10) / 10 + '秒';
    }

    // ═══════════════════════════════════════════════════════════════
    // 带货/探店短剧 第二代(2026-12-25): 单页三步流 + 批量队列 + 历史 + 导出
    //   ① 素材(商品图/店铺图/口播稿, 一次多张) → ② 方案(卖点方向/行业/风格/时长/画幅/口播人设)
    //   → ③ 结果(分镜卡片 + 一键落库 + 跳分镜工作台出片)
    //   顶部进度条常驻; 一次多素材按队列串行跑, 进度可见 / 可取消 / 失败单条可重试;
    //   生成历史可按 kind 筛, 可打开 / 重试 / 删除; 卖点+分镜+口播稿可导出 txt。
    // ⚠ 只有 AI 两步会扣算力(识别卖点 / 生成分镜); 上传/排队/落库/导出/历史 都免费。
    // ⚠ 第四十八批的 4 个 P0 一个都不动: 落库仍走 _sb_auto_assets_local(不扣算力);
    //   hint 仍走第 9 参透传; 卖点 800 字超限仍明确报错(不静默截断); source 仍按 kind 写。
    // ═══════════════════════════════════════════════════════════════

    // 字数上限(与 bridge.py 的 DSD_MAX_* 一一对应, 门禁会比对两处是否一致)
    const DSD2_MAX_POINTS = 800;     // 卖点文案
    const DSD2_MAX_HINT = 200;       // 商品卡 + 补充线索 + 口播人设 合计
    const DSD2_MAX_DIRECTION = 200;  // 卖点方向 + 口播稿 + 画幅提示 合计
    const DSD2_MAX_INDUSTRY = 30;    // 行业/品类
    const DSD2_MAX_IMAGES = 5;       // 素材张数上限
    const DSD2_RATIOS = [{ value: '9:16', label: '9:16 竖屏' },
                         { value: '16:9', label: '16:9 横屏' },
                         { value: '1:1', label: '1:1 方形' }];

    function dsdEnter(kind) {
      const d = state.dsd;
      if (d.kind !== kind || !d._prefsLoaded) {
        if (d.kind !== kind) {
          // 切业务: 两类短剧脚本口径不同(AI 提示词按 kind 分流), 全量重置防串台
          d.kind = kind; d.step = 1;
          d.images = []; d.hint = ''; d.points = '';
          d.industry = ''; d.mode = ''; d.direction = ''; d.persona = '';
          d.scriptText = ''; d.ratio = '9:16'; d.title = ''; d.varyCount = 0;
          d.shopName = ''; d.shopAddr = ''; d.shopLink = ''; d.priceAnchor = '';
          d.prefMode = '';
          d.items = []; d.batchId = 0; d.batchBusy = false; d.cancelFlag = false;
          d.hist = []; d.histOpen = 0; d.lastExport = '';
          d._prefsLoaded = false;
        }
        dsdLoadPrefs();
        d._prefsLoaded = true;
      }
    }
    function dsdKindCn() { return state.dsd.kind === 'tds' ? '探店短剧' : '带货短剧'; }
    // 单价(服务端 T15_POWER_DSD = 'dsd', 按次; 失败自动退)
    function dsdFee() {
      const p = powerPrice('dsd');
      return p > 0 ? ('约 ' + p + ' 算力/次') : '按次计费';
    }
    // 三步说明(步骤条上显示)
    function dsdStepList() {
      return [
        { no: 1, t: '素材', d: '商品图 / 店铺图 + 口播稿' },
        { no: 2, t: '方案', d: '卖点方向 / 行业 / 风格 / 时长 / 画幅 / 人设' },
        { no: 3, t: '结果', d: '分镜卡片 + 落库 + 导出' },
      ];
    }
    function dsdStepDone(no) {
      const d = state.dsd;
      if (no === 1) return d.images.length > 0 || !!String(d.scriptText || '').trim();
      if (no === 2) return !!(d.mode && (d.images.length || String(d.points || '').trim()));
      return dsdDoneCount() > 0;
    }
    // 「现在该做什么」结论条 —— 常驻页面顶部
    const dsdNow = computed(() => {
      const d = state.dsd;
      if (d.step === 1) {
        if (!d.images.length && !String(d.scriptText || '').trim()) {
          return { no: 1, title: '先准备素材',
                   tip: '上传 1-5 张' + (d.kind === 'tds' ? '店铺 / 菜品' : '商品') + '图, 或写一段口播稿。',
                   fee: '上传素材免费, 不扣算力',
                   actText: '上传素材', act: function () { dsdPickImages(); } };
        }
        return { no: 1, title: '素材已就绪',
               tip: '下一步定方案(卖点方向 / 行业 / 风格 / 时长 / 画幅 / 口播人设)。',
               fee: '第 1 步不扣算力',
               actText: '去第 2 步: 设定方案', act: function () { dsdGoStep(2); } };
      }
      if (d.step === 2) {
        const miss = [];
        if (!d.mode) miss.push('叙事风格');
        if (!d.images.length && !String(d.points || '').trim()) miss.push('卖点(或图片)');
        if (miss.length) {
          return { no: 2, title: '还差: ' + miss.join(' + '),
                   tip: '缺 ' + miss.join(' + ') + ' —— 补齐了就能开跑。',
                   fee: 'AI 生成分镜扣 1 次算力(' + dsdFee() + ')' };
        }
        const n = d.images.length || 1;
        return { no: 2, title: '点「开始生成」跑队列',
               tip: '本批 ' + n + ' 条, 串行跑, 随时可取消, 失败的能单条重试。',
               fee: '每条 1 次 AI 分镜, 本批 ' + n + ' 次(' + dsdFee() + '/条)',
               actText: '开始生成', act: function () { dsdBatchStart(); } };
      }
      return { no: 3, title: '结果已就绪',
             tip: '共 ' + d.items.length + ' 条, 成功 ' + dsdDoneCount() + ' 条。每条都能改分镜、落库、导出。',
             fee: '落库 / 导出 / 历史 本步免费',
             actText: '去第 3 步: 看结果', act: function () { dsdGoStep(3); } };
    });
    // 步骤跳转: 三步都能点回去 —— 回第 2 步不会清掉已跑出来的结果
    function dsdGoStep(n) {
      const d = state.dsd;
      if (n === 3 && !d.items.length) {
        toast('还没有结果 —— 先在第 2 步生成', 'warn');
        return;
      }
      d.step = n;
      if (n === 3) dsdHistLoad();
    }
    // 切换带货/探店前确认(会清空当前进度)
    async function dsdAskSwitch(kind) {
      const d = state.dsd;
      const toCn = kind === 'tds' ? '探店短剧' : '带货短剧';
      const ok = await askConfirm({ title: '切到' + toCn, okText: '切换(清空当前进度)',
        message: '当前' + dsdKindCn() + '的进度(已上传素材 / 已识别卖点 / 已跑出来的分镜)会被清空, 确认切换?' });
      if (!ok) return;
      dsdEnter(kind);          // 这里做全量重置
      goPage(kind, true);     // skipDsdGuard: 已经确认过, 别再问一遍
    }
    // 「重新开始」二次确认
    async function dsdResetAsk() {
      const ok = await askConfirm({ title: '重新开始', okText: '清空重来',
        message: '会清掉当前已上传的素材、卖点和全部结果。确认重来?' });
      if (ok) dsdReset();
    }
    function dsdReset() {
      const d = state.dsd;
      d.step = 1; d.images = []; d.points = ''; d.hint = ''; d.shots = [];
      d.industry = ''; d.mode = ''; d.direction = ''; d.persona = '';
      d.scriptText = ''; d.ratio = '9:16'; d.title = ''; d.varyCount = 0;
      d.shopName = ''; d.shopAddr = ''; d.shopLink = ''; d.priceAnchor = '';
      d.items = []; d.batchId = 0; d.batchBusy = false; d.cancelFlag = false;
      d.hist = []; d.histOpen = 0; d.lastExport = '';
      d._prefsLoaded = false;
      toast('已重新开始', 'info');
    }
    // ── 叙事风格 / 时长 / 标题 ──
    function dsdModePick(m) {
      const d = state.dsd;
      d.mode = m.value;
      d._autoMode = false;
      dsdSavePrefs();
    }
    function dsdModeList() { return state.dsd.kind === 'tds' ? TDS_MODES : DSD_MODES; }
    function dsdModeCn(key) { const m = dsdModeList().find(x => x.value === key); return (m && m.label) || key; }
    function dsdDurCn(v) { const t = DSD_DURATIONS.find(x => x.value === Number(v)); return (t && t.label) || (v + ' 秒'); }
    function dsdDurShots(v) { const t = DSD_DURATIONS.find(x => x.value === Number(v)); return (t && t.shots) || 5; }
    function dsdTitlePh() { return state.dsd.kind === 'tds' ? '探店短剧 ' + new Date().toLocaleDateString('zh-CN') : '带货短剧 ' + new Date().toLocaleDateString('zh-CN'); }
    // 模式 / 时长 / 行业 / 人设 / 画幅 按业务记忆(localStorage)
    function dsdLoadPrefs() {
      const d = state.dsd;
      try {
        const p = (JSON.parse(localStorage.getItem('dsd_prefs_v1') || '{}')[d.kind]) || {};
        if (p.mode && dsdModeList().some(m => m.value === p.mode)) { d.mode = p.mode; d.prefMode = p.mode; }
        if (p.duration && DSD_DURATIONS.some(t => t.value === Number(p.duration))) d.duration = Number(p.duration);
        if (p.industry) d.industry = String(p.industry).slice(0, DSD2_MAX_INDUSTRY);
        if (p.persona) d.persona = String(p.persona).slice(0, 60);
        if (p.ratio && DSD2_RATIOS.some(r => r.value === p.ratio)) d.ratio = p.ratio;
      } catch (e) { /* 坏数据忽略, 走默认值 */ }
    }
    function dsdSavePrefs() {
      const d = state.dsd;
      try {
        const all = JSON.parse(localStorage.getItem('dsd_prefs_v1') || '{}');
        all[d.kind] = { mode: d.mode, duration: d.duration, industry: d.industry,
                        persona: d.persona, ratio: d.ratio };
        localStorage.setItem('dsd_prefs_v1', JSON.stringify(all));
      } catch (e) { /* 存不进(隐私模式等)不影响主流程 */ }
    }
    // ── 方案参数(第 2 步)→ 传给桥层的参数包 ──
    function dsdPlanParams() {
      const d = state.dsd;
      return {
        kind: d.kind, points: d.points || '', industry: d.industry || '',
        mode: d.mode || '', duration: Number(d.duration) || 30,
        direction: d.direction || '', persona: d.persona || '',
        script: d.scriptText || '', ratio: d.ratio || '9:16',
        hint: d.hint || '', name: d.shopName || '', addr: d.shopAddr || '',
        price: d.priceAnchor || '', link: d.shopLink || '', title: d.title || '',
      };
    }
    // 第 9 参 hint: 商品卡 + 补充线索 + 口播人设
    function dsdParamsHint(p) {
      p = p || {};
      const k = p.kind === 'tds' ? 'tds' : 'dsd';
      const a = [];
      if (p.name) a.push((k === 'tds' ? '店铺名' : '商品名') + ': ' + p.name);
      if (k === 'tds' && p.addr) a.push('地址: ' + p.addr);
      if (p.price) a.push('价格: ' + p.price);
      if (k === 'dsd' && p.link) a.push('商品链接: ' + p.link);
      if (p.hint) a.push('补充线索: ' + p.hint);
      if (p.persona) a.push('口播人设: ' + p.persona);
      return a.join('\n');
    }
    // 第 6 参 direction: 卖点方向 + 口播稿 + 画幅提示
    function dsdParamsDirection(p, vary) {
      p = p || {};
      const a = [];
      if (vary && state.dsd.varyCount > 0) {
        a.push(DSD_VARY_HINTS[(state.dsd.varyCount - 1) % DSD_VARY_HINTS.length]);
      }
      if (p.direction) a.push(p.direction);
      if (p.script) a.push('【用户口播稿】' + p.script);
      a.push('画面按 ' + (p.ratio || '9:16') + ' 构图设计。');
      return a.join('\n');
    }
    function dsdRefText(params) { return dsdParamsHint(params || dsdPlanParams()); }
    function dsdDirectionText(vary) { return dsdParamsDirection(dsdPlanParams(), vary); }
    // 参数体检: 任何超限都**明确提示**, 不静默截断
    function dsdValidatePlan() {
      const d = state.dsd;
      if (d.images.length > DSD2_MAX_IMAGES) {
        return '素材最多 ' + DSD2_MAX_IMAGES + ' 张, 现在有 ' + d.images.length + ' 张 —— 请先删掉多余的(不会自动丢图)';
      }
      if ([15, 30, 45, 60].indexOf(Number(d.duration)) < 0) {
        return '成片时长只能是 15 / 30 / 45 / 60 秒, 当前是 ' + d.duration + ' —— 请重新选一档';
      }
      if (!d.mode) return '还没选叙事风格 —— 选一种再生成';
      if (String(d.industry || '').length > DSD2_MAX_INDUSTRY) {
        return '行业/品类最多 ' + DSD2_MAX_INDUSTRY + ' 字, 当前 ' + d.industry.length + ' 字 —— 请精简(不会自动截断)';
      }
      const hn = dsdRefText().length;
      if (hn > DSD2_MAX_HINT) {
        return '商品/店铺信息 + 补充线索 + 口播人设 合计最多 ' + DSD2_MAX_HINT + ' 字, 当前 ' + hn + ' 字 —— 请精简(不会自动截断)';
      }
      const dn = dsdDirectionText(false).length;
      if (dn > DSD2_MAX_DIRECTION) {
        return '卖点方向 + 口播稿 合计最多 ' + DSD2_MAX_DIRECTION + ' 字, 当前 ' + dn + ' 字 —— 请精简(不会自动截断)';
      }
      const pn = String(d.points || '').trim().length;
      if (pn > DSD2_MAX_POINTS) {
        return '卖点文案最多 ' + DSD2_MAX_POINTS + ' 字, 当前 ' + pn + ' 字 —— 请精简(不会自动截断)';
      }
      if (!d.images.length && !pn) {
        return '还没有素材也没有卖点 —— 先上传图片, 或在第 2 步手填卖点';
      }
      return '';
    }
    // ── 第 1 步: 素材上传 ──
    async function dsdPickImages() {
      const d = state.dsd;
      const left = DSD2_MAX_IMAGES - d.images.length;
      if (left <= 0) return toast('素材最多 ' + DSD2_MAX_IMAGES + ' 张(已到上限) —— 要加新的先删掉一张', 'warn');
      d.imgBusy++;
      try {
        const r = await callApi('pick_ref_images', true);
        if (!r.ok) { toast(r.msg || '选择失败', 'error'); return; }
        const items = (r.data && r.data.items) || [];
        if (!items.length) return;
        let okN = 0, badN = 0, overN = 0;
        for (const it of items) {
          if (d.images.length >= DSD2_MAX_IMAGES) {
            overN++;
            toast('素材最多 ' + DSD2_MAX_IMAGES + ' 张 —— 多出来的 ' + overN + ' 张没有添加(不会静默丢弃, 先删一张再传)', 'warn');
            break;
          }
          const up = await callApi('dsd_upload_image', it.path);
          if (!up.ok) { toast(up.msg || '图片上传失败', 'error'); badN++; continue; }
          const remote = (up.data && up.data.url) || '';
          if (!remote) {
            toast('有一张图没上传成功(服务端没给直链), 已跳过', 'warn');
            badN++;
            continue;
          }
          const rec = { path: it.path, url: '', remote: remote };
          d.images.push(rec);
          okN++;
          loadThumbAt(d.images, d.images.indexOf(rec));
        }
        if (okN) toast('已添加 ' + okN + ' 张素材' + (badN ? ('(' + badN + ' 张失败)') : ''), 'success');
      } finally { d.imgBusy--; }
    }
    function dsdRemoveImage(i) { state.dsd.images.splice(i, 1); }
    // ── 第 2 步: 队列(批量 / 取消 / 单条重试) ──
    function dsdItemFromJob(j, params) {
      // 缩略图用 base64 预览(本机绝对路径浏览器渲染不出来, 也不能直接当 src)
      const src = (state.dsd.images || []).find(x => x.path === (j.image || ''));
      return {
        id: Number(j.id || 0), seq: Number(j.seq || 0),
        label: j.label || ('素材 ' + (j.seq || 0)),
        image: j.image || '', remote: j.remote || '',
        url: (src && src.url) || '',
        status: j.status || 'pending', error: j.error || '',
        points: j.points || '', shots: j.shots || [], charged: j.charged || 0,
        params: params || dsdPlanParams(),
      };
    }
    function dsdItemById(id) { return state.dsd.items.find(x => Number(x.id) === Number(id)) || null; }
    function dsdDoneCount() { return state.dsd.items.filter(x => x.status === 'done').length; }
    function dsdFailedCount() { return state.dsd.items.filter(x => x.status === 'failed').length; }
    function dsdQueuePct() {
      const d = state.dsd;
      const n = d.items.length || 1;
      return Math.round((dsdDoneCount() + dsdFailedCount()) * 100 / n);
    }
    function dsdStatusCn(s) {
      return { pending: '待跑', running: '跑选中', done: '已完成',
               failed: '失败', canceled: '已取消' }[s] || s || '';
    }
    async function dsdBatchStart() {
      const d = state.dsd;
      if (d.batchBusy) return false;
      const err = dsdValidatePlan();
      if (err) { toast(err, 'warn'); return false; }
      const p = dsdPlanParams();
      const items = d.images.map((im, i) => ({ image: im.path, remote: im.remote, label: '素材 ' + (i + 1) }));
      if (!items.length) items.push({ image: '', remote: '', label: '手填卖点' });
      const n = items.length;
      const ok = await askConfirm({
        title: '开始生成 ' + n + ' 条', okText: '开始跑',
        message: '本批 ' + n + ' 条, 每条跑 2 个 AI 步骤(识别卖点 → 生成分镜)。\n'
          + '生成分镜每条扣 1 次算力(' + dsdFee() + '), 本批合计 ' + n + ' 次。\n'
          + '上传 / 排队 / 落库 / 导出 / 历史 都免费。\n'
          + '跑的过程中可以取消, 失败的能单条重试。确认开始?' });
      if (!ok) return false;
      const r = await callApi('dsd_batch_enqueue', d.kind, items, p);
      if (!r.ok) { toast(r.msg || '建队列失败', 'error'); return false; }
      d.batchId = ((r.data && r.data.batch && r.data.batch.id) || 0);
      d.items = ((r.data && r.data.jobs) || []).map(j => dsdItemFromJob(j, p));
      d.cancelFlag = false;
      await dsdBatchLoop();
      return true;
    }
    async function dsdBatchLoop() {
      const d = state.dsd;
      d.batchBusy = true;
      try {
        for (;;) {
          if (d.cancelFlag) break;
          const it = d.items.find(x => x.status === 'pending');
          if (!it) break;
          await dsdGenerate(false, it);
        }
      } finally {
        d.batchBusy = false;
      }
      await dsdRefreshQueue();
      const okN = dsdDoneCount(), badN = dsdFailedCount();
      if (d.cancelFlag) {
        toast('已取消 —— 正在跑的那条跑完就停, 剩下的不再跑', 'info');
      } else if (badN) {
        toast('本批跑完: 成功 ' + okN + ' 条, 失败 ' + badN + ' 条(失败的可单条重试)', 'warn');
      } else {
        toast('本批跑完: 成功 ' + okN + ' 条', 'success');
      }
      d.step = 3;
    }
    async function dsdBatchCancel() {
      const d = state.dsd;
      d.cancelFlag = true;
      d.items.forEach(x => { if (x.status === 'pending') x.status = 'canceled'; });
      const r = await callApi('dsd_batch_cancel', d.batchId);
      if (!r.ok) { toast(r.msg || '取消失败', 'error'); return; }
      toast('已取消 —— 正在跑的那条跑完就停, 剩下的不再跑', 'info');
      await dsdRefreshQueue();
    }
    async function dsdBatchRetry(it) {
      const d = state.dsd;
      if (!it || d.batchBusy) return;
      const r = await callApi('dsd_batch_retry', d.batchId, it.id);
      if (!r.ok) { toast(r.msg || '重置失败', 'error'); return; }
      it.status = 'pending'; it.error = '';
      d.cancelFlag = false;
      await dsdBatchLoop();
    }
    async function dsdBatchClear() {
      const d = state.dsd;
      if (!d.batchId) return;
      const r = await callApi('dsd_batch_clear', d.batchId);
      if (!r.ok) { toast(r.msg || '清不掉队列', 'error'); return; }
      d.batchId = 0; d.items = [];
      toast('队列已清空', 'info');
    }
    async function dsdRefreshQueue() {
      const d = state.dsd;
      if (!d.batchId) return;
      const r = await callApi('dsd_batch_status', d.batchId);
      if (!r.ok) return;
      const jobs = (r.data && r.data.jobs) || [];
      jobs.forEach(j => {
        const it = dsdItemById(j.id);
        if (!it) return;
        it.status = j.status || it.status;
        it.error = j.error || '';
        if (!it.shots || !it.shots.length) it.shots = j.shots || [];
      });
    }
    // ── AI 第 1 步: 识别卖点(预览: 只识别, 不生成分镜) ──
    async function dsdRecognize() {
      const d = state.dsd;
      const remotes = d.images.map(x => x.remote).filter(Boolean);
      if (!remotes.length) { toast('请先上传商品图/店铺图(1-5 张)', 'warn'); return false; }
      if (d.pointsBusy) return false;
      d.pointsBusy = true;
      genLockOpen('正在识别卖点…', '这一步调用云端识别模型, 约 10~60 秒。识别卖点不扣算力, 但要等它出结果才能往下走, 期间请勿重复点击。', 'ai');
      try {
        const r = await callApi('dsd_points', d.kind, remotes, dsdRefText());
        if (!r || !r.ok) { toast((r && r.msg) || '识别失败, 请重试', 'error'); return false; }
        d.points = (r.data && r.data.points) || '';
        toast('卖点识别完成 —— 可以直接改, 或点「开始生成」', 'success');
        return true;
      } finally { d.pointsBusy = false; genLockClose(); }
    }
    // ── AI 两步: 识别卖点 → 生成分镜(单条) ──
    async function dsdGenerate(vary, item) {
      const d = state.dsd;
      const it = item || d.items[0];
      if (!it) { toast('没有可生成的条目', 'warn'); return false; }
      if (it.status === 'running') return false;
      it.status = 'running'; it.error = '';
      const p = it.params || dsdPlanParams();
      const hint = dsdRefText(p);
      const direction = dsdParamsDirection(p, vary);
      let points = '';
      let charged = 0;
      try {
        if (it.remote) {
          const r1 = await callApi('dsd_points', d.kind, [it.remote], hint);
          if (!r1 || !r1.ok) throw new Error((r1 && r1.msg) || '识别卖点失败');
          points = (r1.data && r1.data.points) || '';
          charged += Number((r1.data && r1.data.charged) || 0);
        }
        if (!points) points = String(p.points || d.points || '').trim();
        if (!points) throw new Error('这一条没有卖点(没图也没手填卖点)');
        if (points.length > DSD2_MAX_POINTS) {
          throw new Error('卖点文案最多 ' + DSD2_MAX_POINTS + ' 字, 当前 ' + points.length + ' 字 —— 请精简后再生成');
        }
        const r2 = await callApi('dsd_script', d.kind, points, p.industry, p.mode,
          p.duration, direction, it.remote ? 1 : 0, hint);
        if (!r2 || !r2.ok) throw new Error((r2 && r2.msg) || '生成分镜失败');
        charged += Number((r2.data && r2.data.charged) || 0);
        const shots = ((r2.data && r2.data.shots) || []).map(dsdNormShot);
        const failed = Array.isArray(r2.data && r2.data.failed) ? r2.data.failed : [];
        if (!shots.length) throw new Error('AI 这次没写出分镜 —— 点这条的「重试」再跑一次');
        it.points = points;
        // 部分镜失败(第四十八批的口径, v2 重写时补回来): 失败的那几镜保留原内容,
        // 不要被整份覆盖成空镜; 同时把失败原因攒起来明确提示。
        //   只有新旧镜头数一致才按序号对位(否则会盖错镜 —— 比第四十八批更严)。
        const failMsg = [];
        const sameLen = !!(it.shots && it.shots.length === shots.length);
        for (const f of failed) {
          const msg = String((f && (f.msg || f.error || f.message)) || '').slice(0, 80);
          if (msg) failMsg.push(msg);
          const idx = Number(f && (f.index != null ? f.index : (f.no != null ? f.no : f.i)));
          if (sameLen && Number.isFinite(idx) && idx >= 0 && idx < shots.length && it.shots[idx]) {
            shots[idx] = Object.assign({}, it.shots[idx]);
          }
        }
        it.shots = shots;
        it.failedShots = failed;
        if (failMsg.length) {
          toast('部分镜头生成失败, 已保留这些镜头原来的内容: ' + failMsg.join(' / '), 'warn');
        }
        it.status = 'done';
        it.charged = charged;
        d.varyCount = 0;
        await callApi('dsd_batch_item_done', d.batchId, it.id, points, shots, charged, p.title || dsdTitlePh());
        return true;
      } catch (e) {
        it.status = 'failed';
        it.error = String((e && e.message) || e || '失败');
        await callApi('dsd_batch_item_failed', d.batchId, it.id, it.error);
        toast('第 ' + it.seq + ' 条失败: ' + it.error + '(可以单条重试)', 'warn');
        return false;
      }
    }
    function dsdNormShot(s) {
      // 单镜秒数钳 4~15(豆包引擎实际区间, 落库也会再钳一次)
      return {
        seconds: Math.min(15, Math.max(4, Math.round(Number(s.seconds) || 4))),
        size: s.size || '中景',
        scene: s.scene || '', voiceover: s.voiceover || '', emotion: s.emotion || '',
      };
    }
    // 一键跑完整批(没选过风格时按卖点自动推荐)
    async function dsdOneShot() {
      const d = state.dsd;
      if (!d.images.length) {
        return toast('一键跑完整批前请先上传 1-5 张' + (d.kind === 'tds' ? '店铺/菜品' : '商品') + '图', 'warn');
      }
      if (!d.mode) {
        d.mode = dsdModeRec() || (d.kind === 'tds' ? 'immersive' : 'daily');
        d._autoMode = true;
        toast('未选过叙事风格, 已按卖点自动推荐「' + dsdModeCn(d.mode) + '」', 'info');
      }
      return await dsdBatchStart();
    }
    function dsdBusy() {
      const d = state.dsd;
      return !!(d.pointsBusy || d.genBusy || d.applyBusy || d.autoBusy || d.imgBusy || d.batchBusy);
    }
    // ── 第 3 步: 分镜手编 + 落库 / 发布 / 导出 ──
    function dsdDelShot(i, it) { const t = it || state.dsd.items[0]; if (t) t.shots.splice(i, 1); }
    function dsdAddShot(it) {
      const t = it || state.dsd.items[0];
      if (t) t.shots.push({ seconds: 4, size: '中景', scene: '', voiceover: '', emotion: '' });
    }
    function dsdClampSec(s) {
      const v = Math.round(Number(s.seconds) || 4);
      s.seconds = Math.min(15, Math.max(4, v));
    }
    function dsdBalanceSecs(it) {
      const t = it || state.dsd.items[0];
      if (!t || !t.shots.length) return toast('还没有分镜, 先生成或手动添加', 'warn');
      const n = t.shots.length;
      const target = Math.max(1, Math.min(Number(t.params && t.params.duration) || 30, n * 15));
      let secs = new Array(n).fill(Math.floor(target / n));
      let rem = target - secs.reduce((a, b) => a + b, 0);
      for (let i = n - 1; i >= 0 && rem > 0; i--) { secs[i]++; rem--; }
      let diff = 0;
      secs = secs.map(v => { const nv = Math.min(15, Math.max(4, v)); diff += v - nv; return nv; });
      while (diff !== 0) {
        const idx = secs.findIndex(v => (diff > 0 ? v < 15 : v > 4));
        if (idx < 0) break;
        secs[idx] += diff > 0 ? 1 : -1;
        diff += diff > 0 ? -1 : 1;
      }
      t.shots.forEach((s, i) => { s.seconds = secs[i]; });
      toast('已均衡分配: 共 ' + secs.reduce((a, b) => a + b, 0) + ' 秒 / ' + n + ' 镜(每镜 4~15 秒)', 'success');
    }
    function dsdModeRec() {
      const d = state.dsd;
      const text = [d.points, d.hint, d.direction, d.persona].join(' ');
      if (!text.trim()) return '';
      for (const [re, mode] of (DSD_MODE_HINTS[d.kind] || [])) {
        if (re.test(text) && dsdModeList().some(m => m.value === mode)) return mode;
      }
      return '';
    }
    function dsdPointTpls() { return DSD_POINT_TPL[state.dsd.kind] || []; }
    function dsdAddPoint(t) {
      const d = state.dsd;
      d.points = (String(d.points || '').replace(/\s+$/, '') + '\n' + t).trim();
    }
    function dsdValidateShots(shots) {
      const rows = Array.isArray(shots) ? shots : (state.dsd.shots || []);
      const bad = [];
      rows.forEach((s, i) => {
        if (!String(s.scene || '').trim()) bad.push(i + 1);
      });
      if (!bad.length) return '';
      return '第 ' + bad.join('、') + ' 镜没有画面描述 —— 每镜至少要有画面描述才能出片, 先补上再应用。';
    }
    function dsdVoStat(shots) {
      const rows = Array.isArray(shots) ? shots
        : ((state.dsd.items[0] && state.dsd.items[0].shots) || state.dsd.shots || []);
      let chars = 0, lines = 0, n = 0;
      for (const s of rows) {
        const v = String(s.voiceover || '').trim();
        if (!v) continue;
        n++;
        chars += v.replace(/\s/g, '').length;
        lines += Math.max(1, v.split(/[。！？!?；;]/).filter(x => x.trim()).length);
      }
      return { chars: chars, lines: lines, shots: n };
    }
    function dsdTotalSeconds(shots) {
      const rows = Array.isArray(shots) ? shots
        : ((state.dsd.items[0] && state.dsd.items[0].shots) || state.dsd.shots || []);
      return rows.reduce((a, s) => a + (Number(s.seconds) || 0), 0);
    }
    function dsdCopyVo(shots) {
      const rows = Array.isArray(shots) ? shots
        : ((state.dsd.items[0] && state.dsd.items[0].shots) || state.dsd.shots || []);
      const parts = [];
      rows.forEach((s, i) => {
        const v = String(s.voiceover || '').trim();
        if (v) parts.push('第' + (i + 1) + '镜: ' + v);
      });
      if (!parts.length) return toast('还没有口播台词可以复制', 'warn');
      const txt = parts.join('\n');
      try {
        navigator.clipboard.writeText(txt).then(
          () => toast('已复制 ' + parts.length + ' 条台词', 'success'),
          () => toast('复制失败, 请手动全选复制', 'warn'));
      } catch (e) { toast('复制失败, 请手动全选复制', 'warn'); }
    }
    function dsdExportCsv(shots) {
      const rows = Array.isArray(shots) ? shots
        : ((state.dsd.items[0] && state.dsd.items[0].shots) || state.dsd.shots || []);
      if (!rows.length) return toast('还没有分镜可以导出', 'warn');
      const head = '镜号,秒数,景别,情绪,画面描述,口播台词';
      const body = rows.map((s, i) => [
        i + 1, s.seconds || '', s.size || '', s.emotion || '',
        String(s.scene || '').replace(/[\r\n]+/g, ' '),
        String(s.voiceover || '').replace(/[\r\n]+/g, ' '),
      ].map(x => '"' + String(x).replace(/"/g, '""') + '"').join(','));
      const csv = '\ufeff' + [head].concat(body).join('\r\n');
      try {
        navigator.clipboard.writeText(csv).then(
          () => toast('分镜表已复制到剪贴板(' + rows.length + ' 行)', 'success'),
          () => toast('复制失败, 请手动导出', 'warn'));
      } catch (e) { toast('复制失败, 请手动导出', 'warn'); }
    }
    // 导出 txt 到本机下载目录(桥层新接口, 本步免费)
    async function dsdExportTxt(it) {
      const d = state.dsd;
      const t = it || null;
      const rows = (t && t.shots) || [];
      if (!rows.length) return toast('没有分镜可以导出', 'warn');
      const r = await callApi('dsd_export_txt', d.kind,
        (t && t.title) || d.title || dsdTitlePh(),
        (t && t.points) || '', rows, (t && t.params) || dsdPlanParams());
      if (!r.ok) return toast(r.msg || '导出失败', 'error');
      d.lastExport = (r.data && r.data.path) || '';
      toast('已导出到本机下载目录: ' + d.lastExport, 'success');
      return true;
    }
    // 商品/店铺图随镜挂参考图(让商品出镜)
    function dsdShotLocalImages(it, i) {
      const d = state.dsd;
      const one = (it && it.image) ? [it.image] : [];
      const locals = one.length ? one : d.images.map(x => x.path).filter(Boolean);
      if (!locals.length) return [];
      if (locals.length === 1) return [locals[0]];
      if (i === 0) return locals.slice(0, 9);
      const aux = locals.slice(1);
      return [locals[0], aux[(i - 1) % aux.length]];
    }
    function dsdShotImages(it, i) {
      const d = state.dsd;
      const one = (it && it.remote) ? [it.remote] : [];
      const remotes = one.length ? one : d.images.map(x => x.remote).filter(Boolean);
      if (!remotes.length) return [];
      if (remotes.length === 1) return [remotes[0]];
      if (i === 0) return remotes.slice(0, 9);
      const aux = remotes.slice(1);
      return [remotes[0], aux[(i - 1) % aux.length]];
    }
    function dsdShotPrompt(s) {
      const scene = String(s.scene || '').trim();
      const vo = String(s.voiceover || '').trim();
      return vo ? scene + '\n口播台词: ' + vo : scene;
    }
    // 落「③ 单集工作台」(本步免费 —— 资产走本地推导, 不调 AI 归纳)
    async function dsdApplySb(it) {
      const d = state.dsd;
      const t = it || d.items[0];
      if (!t) return toast('还没有可落库的结果', 'warn');
      if (!t.shots || !t.shots.length) return toast('这一条还没有分镜', 'warn');
      const bad = dsdValidateShots(t.shots);
      if (bad) return toast(bad, 'warn');
      if (d.applyBusy) return;
      d.applyBusy = true;
      try {
        const sbShots = t.shots.map((s, i) => Object.assign({}, s, {
          refs: dsdShotLocalImages(t, i),
        }));
        const r = await callApi('dsd_to_sb', d.kind, t.title || d.title || dsdTitlePh(),
          sbShots, t.points || '', (t.params && t.params.ratio) || d.ratio || '9:16');
        if (!r.ok) return toast(r.msg || '落库失败', 'error');
        const n = (r.data && r.data.shots) || t.shots.length;
        t.applied = (r.data && r.data.id) || t.applied;
        toast((r.data && r.data.msg) || ('已保存到单集工作台(共 ' + n + ' 镜, 本步免费)'), 'success');
        const yes = await askConfirm({ title: '已保存到单集工作台', okText: '直接一键成片',
          message: '作品已创建(共 ' + n + ' 镜)。要现在直接启动一键成片吗?\n全自动: 资产概念图 → 逐镜生成视频 → 导出剪映草稿 + 本地拼接。' });
        goPage('sb');
        await sbOpen((r.data && r.data.id) || 0);
        setHandoff('dsd', dsdKindCn(), n + ' 镜已落成作品《' + (t.title || dsdTitlePh()) + '》',
                   '下一步: 一键成片, 或逐镜生成视频', '一键成片', function () { sbOrchOpen(); });
        if (yes) sbOrchOpen();
      } finally { d.applyBusy = false; }
    }
    // 逐镜发布成视频(豆包 / H3 / 云端模型) —— 实际引擎与金额在确认弹窗里写清
    function dsdPublish(it) {
      const d = state.dsd;
      const t = it || d.items[0];
      if (!t) return toast('还没有可发布的结果', 'warn');
      if (!t.shots || !t.shots.length) return toast('这一条还没有分镜', 'warn');
      const bad = dsdValidateShots(t.shots);
      if (bad) return toast(bad, 'warn');
      const shots = t.shots.map((s, i) => ({
        title: dsdKindCn() + '镜' + String(i + 1).padStart(2, '0'),
        prompt: dsdShotPrompt(s),
        images: dsdShotImages(t, i),
      })).filter(s => s.prompt);
      const nRef = shots.filter(s => s.images.length).length;
      if (!shots.length) return toast('每镜至少要有画面描述才能发布', 'warn');
      const ratio = (t.params && t.params.ratio) || d.ratio || '9:16';
      engSelOpen({
        title: dsdKindCn() + '逐镜发布 · ' + shots.length + ' 镜',
        shots: shots.length,
        prompt: '每镜一条独立任务(画面 + 口播台词), 队列串行生成, 出片自动下载到本机。'
              + (nRef ? '已自动挂 ' + nRef + ' 镜商品/店铺参考图, 商品会出镜。' : '未上传图片, 纯文提示词生成。')
              + '选豆包=占账号额度可选清晰度; 选 H3=按次计费, 提交撞限流自动等待重试。',
        accountModes: true,
        ratio: ratio,
        go: (res, acc) => dsdPublishGo(shots, 'doubao', res, acc, ratio),
        goH3: () => dsdPublishGo(shots, 'h3', '', null, ratio),
        goH3s: () => dsdPublishGo(shots, 'h3s', '', null, ratio),
        goH3s25: () => dsdPublishGo(shots, 'h3s25', '', null, ratio),
        goH3s26: () => dsdPublishGo(shots, 'h3s26', '', null, ratio),
        goHappywan: () => dsdPublishGo(shots, 'happywan', '', null, ratio),
        goPixverse: () => dsdPublishGo(shots, 'pixverse', '', null, ratio),
      });
    }
    async function dsdPublishGo(shots, engine, resolution, acc, ratio) {
      const n = shots.length;
      const ljc = LJ_ENG[engine] || null;
      if (engine === 'h3' || engine === 'h3s' || ljc) {
        const isS = engine === 'h3s';
        const unit = ljc ? powerPrice(ljc.type) : (isS ? powerPrice('ai_h3s') : powerPrice('ai_h3'));
        const nm = ljc ? ljc.label : (isS ? '云端Seedance2.0' : '云端Minimax-H3');
        const dur = ljc ? ljDur(engine)
                    : isS ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
        const cost = (ljc ? (n * unit * dur) : (n * unit)).toFixed(2).replace(/\.00$/, '');
        const billText = ljc ? ('按秒计费 ' + unit + ' 算力/秒 × ' + dur + ' 秒/镜')
                             : ('按次计费 ' + unit + ' 算力/镜');
        const yes = await askConfirm({ title: '逐镜发布(' + nm + ')', okText: '发布 ' + n + ' 镜',
          message: '将逐镜发起 ' + n + ' 镜 ' + nm + ' 视频, ' + billText + ', 预计消耗 ' + cost
                 + ' 算力, 比例 ' + (ratio || '9:16') + ', 每镜固定 ' + dur + ' 秒(成片约 ' + (n * dur) + ' 秒)。\n每镜独立任务, 提交撞限流自动排队重试, 出片落本机 downloads。确认发布?' });
        if (!yes) return;
      } else {
        const accText = engAccModeText(acc, n);
        const yes = await askConfirm({ title: '逐镜发布(豆包)', okText: '发布 ' + n + ' 镜',
          message: '将逐镜发起 ' + n + ' 镜豆包视频任务, 队列串行生成, 清晰度 '
                 + ({ '720p': '720P', '1080p': '1080P', '2k': '2K', '4k': '4K' }[resolution] || '720P')
                 + ', 比例 ' + (ratio || '9:16') + '。' + (accText ? accText + '\n' : '') + '确认发布?' });
        if (!yes) return;
      }
      state.dsd.applyBusy = true;
      try {
        const account = (engine === 'h3' || engine === 'h3s' || ljc) ? '' : engAccKeyOf(acc, '');
        const duration = ljc ? ljDur(engine)
                      : engine === 'h3s25' ? (Number((state.typeForms.ai_h3s25 || {}).duration) || 15)
                      : engine === 'h3s' ? (Number((state.typeForms.ai_h3s || {}).duration) || 15) : 15;
        const r = await callApi('canvas_batch_publish', shots, engine, resolution || '', ratio || '9:16', account, duration);
        toast(r.msg || (r.ok ? '已逐镜入队' : '发布失败'), r.ok ? 'success' : 'error');
        if (r.ok) {
          goPage('home');
          setHandoff('dsd', dsdKindCn(), n + ' 镜已入队, 队列串行生成',
                     '出片会自动下载到本机; 进度看首页「排队 / 生成中」', '打开下载目录', function () { revealDownloads(); });
        }
      } finally { state.dsd.applyBusy = false; }
    }
    function dsdResetFields() {
      const d = state.dsd;
      d.step = 1; d.images = []; d.points = ''; d.hint = ''; d.shots = [];
      d.industry = ''; d.mode = ''; d.direction = ''; d.persona = '';
      d.scriptText = ''; d.title = '';
      d.shopName = ''; d.shopAddr = ''; d.shopLink = ''; d.priceAnchor = '';
      d.items = []; d.batchId = 0; d.histOpen = 0;
      d._prefsLoaded = false;
    }
    // ── 生成历史(本次会话, 可按 kind 筛) ──
    async function dsdHistLoad() {
      const d = state.dsd;
      const r = await callApi('dsd_history_list', d.histKind || '');
      if (!r.ok) { toast(r.msg || '读历史失败', 'error'); return; }
      const items = (r.data && r.data.items) || [];
      d.hist = items.map(x => ({
        id: Number(x.id || 0), kind: x.kind || 'dsd', title: x.title || '',
        points: x.points || '', shots: x.shots || [], image: x.image || '',
        params: x.params || {}, in_session: !!x.in_session,
        created_at: Number(x.created_at || 0),
      }));
    }
    async function dsdHistSetKind(k) {
      const d = state.dsd;
      d.histKind = (d.histKind === k) ? '' : k;
      await dsdHistLoad();
    }
    function dsdHistOpen(h) {
      const d = state.dsd;
      d.histOpen = (Number(d.histOpen) === Number(h.id)) ? 0 : Number(h.id);
      if (d.histOpen) d.step = 3;
    }
    async function dsdHistDelete(h) {
      const d = state.dsd;
      const r = await callApi('dsd_history_delete', h.id);
      if (!r.ok) { toast(r.msg || '删不掉这条历史', 'error'); return; }
      if (Number(d.histOpen) === Number(h.id)) d.histOpen = 0;
      await dsdHistLoad();
      toast('已删除这条历史', 'success');
    }
    async function dsdHistRetry(h) {
      const d = state.dsd;
      const p = Object.assign({}, h.params || {});
      p.kind = h.kind || d.kind;
      let remote = '';
      if (h.image) {
        const up = await callApi('dsd_upload_image', h.image);
        if (!up.ok) {
          return toast('原图已经不在本机了(上传失败: ' + (up.msg || '未知原因') + ') —— 请重新上传素材再跑', 'warn');
        }
        remote = (up.data && up.data.url) || '';
      }
      const items = [{ image: h.image || '', remote: remote, label: h.title || ('历史 ' + h.id) }];
      const r = await callApi('dsd_batch_enqueue', p.kind, items, p);
      if (!r.ok) { toast(r.msg || '重试准备失败', 'error'); return; }
      d.batchId = ((r.data && r.data.batch && r.data.batch.id) || 0);
      d.items = ((r.data && r.data.jobs) || []).map(j => dsdItemFromJob(j, p));
      d.cancelFlag = false;
      d.step = 2;
      await dsdBatchLoop();
    }
    function dsdHistTime(ts) {
      if (!ts) return '';
      try { return new Date(Number(ts) * 1000).toLocaleString('zh-CN'); }
      catch (e) { return ''; }
    }
    // 进「带货/探店短剧」页时套用记忆参数(首次进入也要跑, 不只在切业务时)
    watch(() => state.page, (p) => {
      if (p === 'dsd' || p === 'tds') dsdEnter(p);
    });
    // tOverride: 「一键重试」按**记录的类型**提交(不一定等于当前所在页) —— 其余走当前页。
    // ⚠️ 模板里 @click="addTypeTask" 会把 MouseEvent 传进来 → 只认字符串, 别被事件对象顶掉。
    async function addTypeTask(tOverride) {
      const t = (typeof tOverride === 'string' && tOverride) ? tOverride : state.page;
      const f = state.typeForms[t];
      // 2026-11-13(AI绘图批量出图): 批量 tab 走独立提交流程(参考图整批共用),
      // 「单个出图」的原流程完全不变
      if (t === 'ai_image' && f.batchTab === 'batch') return addAiImageBatch(f);
      // 2026-11-02(AI数字人): 动作描述可选(留空=按音频自然播报), 人像图+音频必选
      if (t === 'ai_dh') {
        if (!f.image || !f.image.path) return toast('请先选择人像图', 'warn');
        if (!f.sound || !f.sound.path) return toast('请先选择音频文件', 'warn');
      } else if (t === 'ai_music') {
        // 2026-11-03(AI音乐): 风格描述与歌词至少填一个(上游规则), 其余都有默认值
        if (!f.prompt.trim() && !f.lyrics.trim()) {
          return toast('音乐风格描述与歌词至少填一个', 'warn');
        }
      } else if (t === 'ai_h3') {
        // 2026-11-23(云端Minimax-H3): 提示词必填; 全能参考可选(图≤8/视频≤3/音频≤3, 上传/计费都在服务端)
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        // 2026-12-25(第五十四批): 云端Minimax-H3 清晰度档位 —— 脏值一律回落 1080p, 绝不让非法档位进队列
        if (!['1080p', '2k', '4k'].includes(f.resolution)) f.resolution = '1080p';
        if (f.refImages.length > 8) return toast('参考图最多 8 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        // 2026-11-25 全能参考: 音频不能单独提交(上游官方规则), 必须搭配 ≥1 张图或 ≥1 段视频
        if (f.refVideos.length > 3) return toast('参考视频最多 3 段, 当前 ' + f.refVideos.length + ' 段', 'warn');
        if (f.refAudios.length > 3) return toast('参考音频最多 3 段, 当前 ' + f.refAudios.length + ' 段', 'warn');
        if (f.refAudios.length && !f.refImages.length && !f.refVideos.length) {
          return toast('参考音频不能单独使用, 请至少搭配 1 张参考图或 1 段参考视频', 'warn');
        }
        // @素材引用校验: 引用了不存在的编号直接阻断, 不让错误提示词浪费一次计费
        const badH3Ref = promptRefValidate(f.prompt, { image: f.refImages.length, video: f.refVideos.length, audio: f.refAudios.length });
        if (badH3Ref) return toast('提示词引用了 ' + badH3Ref + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'ai_h3s') {
        // 2026-11-27(云端Seedance 2.0 fast): 提示词必填, 参考图≤9(不支持视频/音频), 时长档位兜底
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        if (f.refImages.length > 9) return toast('参考图最多 9 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        if (![5, 10, 15].includes(Number(f.duration) || 5)) f.duration = 5;
        const badH3sRef = promptRefValidate(f.prompt, { image: f.refImages.length });
        if (badH3sRef) return toast('提示词引用了 ' + badH3sRef + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'ai_h3s25' || t === 'ai_h3s26' || t === 'ai_happywan' || t === 'ai_pixverse') {
        // 2026-12-20: 云端模型族(2.5/2.6/HappyWan/PixVerse V7)统一校验
        // 提示词必填; 参考素材上限按上游目录; 时长按该模型档位; PixVerse V7 不收参考视频
        const c = LJ_ENG[t.replace('ai_', '')];
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        if (f.refImages.length > c.maxImg) return toast('参考图最多 ' + c.maxImg + ' 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        if ((f.refVideos || []).length > c.maxVid) return toast('参考视频最多 ' + c.maxVid + ' 段, 当前 ' + (f.refVideos || []).length + ' 段', 'warn');
        if (f.refAudios.length > c.maxAud) return toast('参考音频最多 ' + c.maxAud + ' 段, 当前 ' + f.refAudios.length + ' 段', 'warn');
        const d = Number(f.duration) || c.defDur;
        if (d < c.minDur || d > c.maxDur) f.duration = c.defDur;
        const badLjRef = promptRefValidate(f.prompt, {
          image: f.refImages.length, video: (f.refVideos || []).length, audio: f.refAudios.length });
        if (badLjRef) return toast('提示词引用了 ' + badLjRef + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'ai_xcdh') {
        // 2026-12-06(无限量视频专区): 提示词必填; 参考图≤9 / 参考视频≤1 / 参考音频≤1
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        // 档位必填(2026-12-20 视频专区-H3): 档位列表是异步拉的,
        // 用户手快点「提交」会拿到空档位 → 任务进队列后跑到一半才报「请选择档位」,
        // 白占一个队列位。这里补拉一次档位, 还是空就直接拦住。
        if (!f.preset) {
          await loadXcdhPresets(true);
          if (!f.preset) return toast('请先选择档位(档位列表拉取失败, 请稍后再试)', 'warn');
        } else if ((state.xcdhPresets || []).length
                   && !state.xcdhPresets.some(p => p.preset === f.preset)) {
          // 档位 id 可能已被上游下架(「一键重试」旧任务时最常见) → 确认它还在当前列表里。
          // loadXcdhPresets 会把失效档位自动换成第一个可用档位, 这里负责告诉用户换了。
          const _oldPreset = f.preset;
          await loadXcdhPresets(true);
          if (f.preset !== _oldPreset) {
            toast('原来选的档位已失效, 已自动换成当前可用档位, 请确认后再提交', 'warn');
          }
          if (!f.preset) return toast('请先选择档位(档位列表拉取失败, 请稍后再试)', 'warn');
        }
        // 本板块单独按套餐开通(不拦卡密激活): 没开通直接弹购买框
        // (状态超过 60s 就先刷新一次 —— 刚续费完或刚过期, 本地缓存不能当准)
        await loadXcdhSub();
        if (!state.xcdhSub.active) { xcdhSubOpen(); return toast('请先开通无限量专区', 'warn'); }
        // 提交前自动按「写法踩坑」优化提示词(否定词/素材点名),
        // 优化内容进任务记录, 用户在任务里能看到最终发出去的提示词
        // ⚠️ 这里只改 f.prompt: finalPrompt 在下面才声明(let 的暂存区),
        //    提前赋值会抛 ReferenceError → 第一次点提交必然失败(用户实测)。
        {
          const _o = xcdhOptimize(f.prompt, {
            image: (f.refImages || []).length, video: (f.refVideos || []).length,
            audio: (f.refAudios || []).length,
          });
          if (_o.text !== f.prompt) {
            // 2026-12-21(审查): 改写原来是"静默"的 —— fixes 算了却丢掉, 客户永远不知道自己
            //   写的话被改过(提交成功后表单还会清空)。这里明确说改了什么。
            f.prompt = _o.text;
            if (_o.fixes && _o.fixes.length) {
              toast('提交前已自动改写 ' + _o.fixes.length + ' 处否定词('
                    + String(_o.fixes.slice(0, 2).join('; ')).slice(0, 70)
                    + '), 已写进提示词框', 'warn');
            }
          }
          // 原来只弹第一条 warn, 客户看不到其余问题
          if (_o.warns.length) toast(_o.warns.slice(0, 2).join(' / ').slice(0, 140), 'warn');
          // 自动体检(2026-12-07): 有硬伤就提醒去「提示词体检」, 不拦截提交(用户自己决定)
          const _lint = xcdhLint(f.prompt, {
            image: (f.refImages || []).length, video: (f.refVideos || []).length,
            audio: (f.refAudios || []).length,
          }, (xcdhPreset() ? (Number(xcdhPreset().sec) || 15) : 15));
          const _bad = _lint.filter(x => x.lv === 'bad');
          if (_bad.length) {
            toast('提示词有 ' + _bad.length + ' 处不合 H3 官方规则(如标签/镜头时间/否定词), 建议点「提示词体检」看看', 'warn');
          }
        }
        if (!f.preset) return toast('请选择档位', 'warn');
        if (!['720p', '1080p', '2k', '4k'].includes(f.resolution)) f.resolution = '720p';
        const ps = xcdhPreset();
        const maxImg = ps ? (Number(ps.imgs) || 7) : 7;
        if (f.refImages.length > maxImg) return toast('参考图最多 ' + maxImg + ' 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        if (f.refVideos.length > 1) return toast('参考视频最多 1 段, 当前 ' + f.refVideos.length + ' 段', 'warn');
        if (f.refAudios.length > 1) return toast('参考音频最多 1 段, 当前 ' + f.refAudios.length + ' 段', 'warn');
        const badXcdhRef = promptRefValidate(f.prompt, { image: f.refImages.length, video: f.refVideos.length, audio: f.refAudios.length });
        if (badXcdhRef) return toast('提示词引用了 ' + badXcdhRef + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'ai_agnes') {
        // 2026-12-08(视频专区-排队多): 提示词必填; 参考图≤5 / 参考视频≤1 / 参考音频≤3; 时长 4~12 秒
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        // 同一套开通状态(无限量专区套餐): 没开通直接弹购买框
        await loadXcdhSub();
        if (!state.xcdhSub.active) { xcdhSubOpen(); return toast('请先开通无限量专区', 'warn'); }
        const sec = Number(f.seconds) || 12;
        if (sec < 4 || sec > 12) f.seconds = 12;
        if (!['21:9', '16:9', '4:3', '1:1', '3:4', '9:16'].includes(f.ratio)) f.ratio = '16:9';
        if (!['720p', '1080p', '2k', '4k'].includes(f.resolution)) f.resolution = '1080p';
        if (f.refImages.length > 5) return toast('参考图最多 5 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        if (f.refVideos.length > 1) return toast('参考视频最多 1 段, 当前 ' + f.refVideos.length + ' 段', 'warn');
        if (f.refAudios.length > 3) return toast('参考音频最多 3 段, 当前 ' + f.refAudios.length + ' 段', 'warn');
        const badAgnesRef = promptRefValidate(f.prompt, { image: f.refImages.length, video: f.refVideos.length, audio: f.refAudios.length });
        if (badAgnesRef) return toast('提示词引用了 ' + badAgnesRef + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'ai_xcdh_img') {
        // 2026-12-06(无限量图片专区): 提示词必填; 比例固定 5 档
        if (!f.prompt.trim()) return toast('请输入画面描述', 'warn');
        // 同一套开通状态(无限量专区套餐): 没开通直接弹购买框
        // (状态超过 60s 就先刷新一次 —— 刚续费完或刚过期, 本地缓存不能当准)
        await loadXcdhSub();
        if (!state.xcdhSub.active) { xcdhSubOpen(); return toast('请先开通无限量专区', 'warn'); }
        if (!['1:1', '4:3', '3:4', '16:9', '9:16'].includes(f.ratio)) f.ratio = '1:1';
        if (f.refImages.length > 3) return toast('参考图最多 3 张, 当前 ' + f.refImages.length + ' 张', 'warn');
      } else if (t === 'ai_db_guest') {
        // 2026-12-10(视频专区-豆包): 提示词必填; 参考图≤9; 时长 4~15 秒(游客通道硬上限);
        // 比例支持 auto; 清晰度固定 720P(游客通道不出 1080P)
        if (!f.prompt.trim()) return toast('请输入视频画面描述', 'warn');
        if (f.refImages.length > 9) return toast('参考图最多 9 张, 当前 ' + f.refImages.length + ' 张', 'warn');
        const d = Number(f.duration) || 15;
        if (d < 4 || d > 15) f.duration = 15;
        if (!['auto', '9:16', '16:9', '1:1', '3:4', '4:3', '21:9'].includes(f.ratio)) f.ratio = '9:16';
        if (!['auto', 'on', 'off'].includes(f.portrait_stylize)) f.portrait_stylize = 'auto';
        if (!['auto', 'on', 'off'].includes(f.use_proxy)) f.use_proxy = 'auto';
        if (!['account', 'guest'].includes(f.dbg_mode)) f.dbg_mode = 'account';
        const badDbgRef = promptRefValidate(f.prompt, { image: f.refImages.length });
        if (badDbgRef) return toast('提示词引用了 ' + badDbgRef + ', 请删除该引用或补传素材', 'warn');
      } else if (t === 'novel') {
        // 2026-11-16(小说智能体): 风格仿写必须带示例文本(prompt=剧情要点本来就在上面必填)
        if (!f.prompt.trim()) return toast('请输入书名 / 主题 / 剧情要点', 'warn');
        if (f.tpl === 'style' && !f.sample.trim()) return toast('风格仿写请先粘贴示例文本', 'warn');
      } else if (t === 'legal') {
        // 2026-11-16(法务智能体): 合同审查必须粘贴成段合同文本(太短审不出东西)
        if (!f.prompt.trim()) return toast('请按模板填写对应内容', 'warn');
        if (f.tpl === 'contract' && f.prompt.trim().length < 50) {
          return toast('合同审查请粘贴完整的合同条款文本(至少 50 字)', 'warn');
        }
      } else if (t === 'copywriter') {
        // 2026-11-17(文案智能体): 爆款仿写必须粘贴爆款原文案(仿写没有参照就是自由创作)
        if (!f.prompt.trim()) return toast('请按模板填写对应内容', 'warn');
        if (f.tpl === 'style' && !f.sample.trim()) return toast('爆款仿写请先粘贴爆款原文案', 'warn');
      } else if (t === 'ai_h3s' || t === 'ai_h3s25' || t === 'ai_h3s26'
                 || t === 'ai_happywan' || t === 'ai_pixverse') {
        // 2026-12-25(第五十一批): 云端专区清晰度档位 ——
        //   1080P 原生 = 云端出片直接交付(不额外处理) / 2K / 4K = 本机增强到目标清晰度。
        //   脏值一律回落 1080p(原样交付), 绝不让非法档位进队列。
        if (!['1080p', '2k', '4k'].includes(f.resolution)) f.resolution = '1080p';
        if (!f.prompt.trim()) return toast('请输入提示词', 'warn');
      } else if (!f.prompt.trim()) {
        return toast('请输入提示词', 'warn');
      }
      // 2026-11-02(AI绘图/数字人): 云端出图不依赖豆包账号, 无账号也能用
      if (t !== 'ai_image' && t !== 'ai_dh' && t !== 'ai_music' && t !== 'ai_h3' && t !== 'ai_h3s'
          && t !== 'ai_h3s25' && t !== 'ai_h3s26' && t !== 'ai_happywan' && t !== 'ai_pixverse'
          && t !== 'ai_xcdh' && t !== 'ai_xcdh_img' && t !== 'ai_agnes'
          && !(t === 'ai_db_guest' && f.dbg_mode === 'guest')
          && !state.accounts.length && !f.account_key) {
        return toast('请先扫码登录一个豆包账号', 'warn');
      }
      let finalPrompt = f.prompt.trim();
      let params = {};
      if (t === 'image') {
        // 2026-11-26(图生图): i2i 必须带参考图(静默降级文生图会让用户拿到错图),
        // t2i 提交逻辑原样不动; 参考图带本地绝对路径, 引擎发送时逐张挂载
        if (f.mode === 'i2i' && !(f.refImages || []).length) {
          return toast('图生图模式请先添加参考图, 或切换回「文生图」', 'warn');
        }
        params = { ratio: f.ratio || '1:1' };
        if (f.mode === 'i2i') params.ref_images = f.refImages.map(x => x.path);
        // @素材引用校验(2026-12-02): 豆包图片页只有参考图, @视频N/@音频N 一律无效
        if (f.mode === 'i2i') {
          const badImgRef = promptRefValidate(f.prompt, { image: f.refImages.length });
          if (badImgRef) return toast('提示词引用了 ' + badImgRef + ', 请删除该引用或补传素材', 'warn');
        }
      } else if (t === 'video') {
        if (f.subtitle === 'script' && !(f.script || '').trim()) {
          return toast('「按台词上屏」需要先填写台词, 否则豆包只能自己编', 'warn');
        }
        if ((f.script || '').trim() && f.sound === '0') {
          toast('台词上屏但选了静音, 豆包不会念出台词', 'warn');
        }
        // @素材引用校验: 豆包视频页只有参考图, @视频N/@音频N 一律视为无效引用
        const badVidRef = promptRefValidate(f.prompt, { image: f.refImages.length });
        if (badVidRef) return toast('提示词引用了 ' + badVidRef + ', 请删除该引用或补传素材', 'warn');
        // 真人照处理(素绘): 档位兜底, 脏值不能让引擎跳过人脸转换
        if (!['auto', 'on', 'off'].includes(f.portrait_stylize)) f.portrait_stylize = 'auto';
        finalPrompt = composeVideoPrompt(f.prompt, f);
        // 原始稿另存一份: 「编辑重试」回填要的是用户自己写的画面描述,
        // 不是这坨拼装后的机器指令(参考图用途声明/画面比例/配音字幕/成片质量块)
        params = { ratio: f.ratio || '16:9', resolution: f.resolution || '720p',
                   portrait_stylize: f.portrait_stylize || 'auto',
                   _raw_prompt: f.prompt };
        // 参考图: 选中即带本地绝对路径, 引擎发送时逐张挂载
        if (f.refImages.length) params.ref_images = f.refImages.map(x => x.path);
      } else if (t === 'ai_image') {
        // AI绘图: 图生图必须带参考图(静默降级成文生图会让用户拿到错图), 文生图不带
        if (f.mode === 'i2i' && !f.refImages.length) {
          return toast('图生图模式请先添加参考图, 或切换回「文生图」', 'warn');
        }
        params = { ratio: f.ratio || 'auto', mode: f.mode || 't2i',
                   ref_images: f.mode === 'i2i' ? f.refImages.map(x => x.path) : [] };
        // @素材引用校验(2026-12-02): 图生图才有参考图位, 文生图不校验(没有编号可指)
        if (f.mode === 'i2i') {
          const badAiImgRef = promptRefValidate(f.prompt, { image: f.refImages.length });
          if (badAiImgRef) return toast('提示词引用了 ' + badAiImgRef + ', 请删除该引用或补传素材', 'warn');
        }
      } else if (t === 'ai_dh') {
        // AI数字人: 素材带本地绝对路径, 引擎先换本站临时直链再提交(标准模式)
        params = { image: f.image.path, sound: f.sound.path };
      } else if (t === 'ai_music') {
        // AI音乐: 纯文本参数, 引擎直接调 ai/music_submit(计费/退款都在服务端)
        params = { lyrics: f.lyrics.trim(), mv: f.mv || 'v6',
                   make_instrumental: f.instr || 'song', vocal_gender: f.gender || 'auto' };
      } else if (t === 'ai_h3') {
        // 云端Minimax-H3(2026-11-23): ratio=画面比例; 全能参考带本地绝对路径(2026-11-25 加视频/音频),
        // 引擎逐个 ai/h3_ref_upload 换服务端临时文件名(2 小时有效)再提交;
        params = { ratio: f.ratio || '16:9',
                   // 2026-12-25(第五十四批): 清晰度档位只进本机队列(上游档位服务端固定, 不往上传)
                   resolution: f.resolution || '1080p',
                   ref_images: f.refImages.map(x => x.path),
                   ref_videos: f.refVideos.map(x => x.path),
                   ref_audios: f.refAudios.map(x => x.path) };
      } else if (t === 'ai_h3s') {
        // 云端Seedance 2.0 fast(2026-11-27): 同 H3 中转链路, 参考图走同一 ai/h3_ref_upload
        params = { ratio: f.ratio || '16:9',
                   duration: Number(f.duration) || 5,
                   resolution: f.resolution || '1080p',
                   ref_images: f.refImages.map(x => x.path) };
      } else if (t === 'ai_h3s25' || t === 'ai_h3s26' || t === 'ai_happywan' || t === 'ai_pixverse') {
        // 2026-12-20: 云端模型族(2.5/2.6/HappyWan/PixVerse V7): 同 H3 中转链路,
        // 参考图/视频/音频走同一 ai/h3_ref_upload(PixVerse V7 不收参考视频)
        params = { ratio: f.ratio || '16:9',
                   duration: Number(f.duration) || 15,
                   resolution: f.resolution || '1080p',
                   ref_images: f.refImages.map(x => x.path),
                   ref_videos: (f.refVideos || []).map(x => x.path),
                   ref_audios: f.refAudios.map(x => x.path) };
      } else if (t === 'ai_xcdh') {
        // 2026-12-06(无限量视频专区): 参考素材带本地绝对路径, 引擎逐个上传换上游素材标识再提交
        params = { preset: f.preset || '', resolution: f.resolution || '720p',
                   ref_images: f.refImages.map(x => x.path),
                   ref_videos: f.refVideos.map(x => x.path),
                   ref_audios: f.refAudios.map(x => x.path) };
      } else if (t === 'ai_agnes') {
        // 2026-12-08(视频专区-排队多): 参考素材带本地绝对路径, 引擎逐个上传换公网直链再提交
        params = { seconds: String(Number(f.seconds) || 12), ratio: f.ratio || '16:9',
                   resolution: f.resolution || '1080p',
                   ref_images: f.refImages.map(x => x.path),
                   ref_videos: f.refVideos.map(x => x.path),
                   ref_audios: f.refAudios.map(x => x.path) };
      } else if (t === 'ai_xcdh_img') {
        // 2026-12-06(无限量图片专区): 免费档(tier=free) + 画幅比例
        params = { ratio: f.ratio || '1:1', tier: 'free',
                   ref_images: f.refImages.map(x => x.path) };
      } else if (t === 'ai_db_guest') {
        // 2026-12-10(视频专区-豆包): 豆包游客通道, 参考图带本地绝对路径,
        // 引擎逐张上传换豆包附件(identifier + pre_generate_id)再提交
        params = { duration: Number(f.duration) || 15,
                   ratio: f.ratio || '9:16',
                   portrait_stylize: f.portrait_stylize || 'auto',
                   use_proxy: f.use_proxy || 'auto',
                   dbg_mode: f.dbg_mode || 'account',
                   ref_images: f.refImages.map(x => x.path) };
      } else if (t === 'novel') {
        // 2026-11-16(小说智能体): agent_continue=长文自动续写轮数(runner 同会话回「继续」);
        // 一键成书强制=章节数(第一轮人物表+第1章, 续轮逐章写完), 章数上限 20 与模板提示词一致;
        // 其它模板按用户选择 0~4 轮(回复写满自动续接, 短回复不烧轮次)。
        // title/mode 进 .md 产物文件头(标题 + 功能模板名)。
        finalPrompt = composeNovelPrompt(f);
        params = { tpl: f.tpl,
                   mode: (NOVEL_TPLS.find(x => x.value === f.tpl) || {}).label || f.tpl,
                   title: f.prompt.trim().slice(0, 40),
                   agent_continue: f.tpl === 'book'
                     ? Math.max(3, Math.min(Number(f.chapters) || 10, 20))
                     : (Number(f.cont) || 0) };
      } else if (t === 'legal') {
        // 2026-11-16(法务智能体): 回复多为一次写完的分析, 默认不给续写轮;
        // 合同审查给 2 轮(长合同风险表可能被单条长度截断, 自动续接补全)。
        // title/mode 进 .md 产物文件头; 文书生成标题带文书类型便于区分文件。
        finalPrompt = composeLegalPrompt(f);
        params = { tpl: f.tpl,
                   mode: (LEGAL_TPLS.find(x => x.value === f.tpl) || {}).label || f.tpl,
                   title: (f.tpl === 'doc' ? (f.docType || '') + ' · ' : '')
                          + f.prompt.trim().slice(0, 36),
                   agent_continue: f.tpl === 'contract' ? 2 : 0 };
      } else if (t === 'copywriter') {
        // 2026-11-17(文案智能体): 文案回复一次写完, 不给续写轮; 文案提取场景统一 0 轮。
        // title/mode 进 .md 产物文件头(标题 + 功能模板名), 口播稿按 4.5 字/秒折字数约束。
        finalPrompt = composeCopywriterPrompt(f);
        params = { tpl: f.tpl,
                   mode: (COPY_TPLS.find(x => x.value === f.tpl) || {}).label || f.tpl,
                   title: f.prompt.trim().slice(0, 36),
                   agent_continue: 0 };
      }
      // 2026-12-12(用户要求): 豆包视频排队 —— 单豆包号必须等前一个对话成功或失败
      // 再发下一条; 多账号才并发(两个浏览器发起, 互不干扰)。单号时把号钉在这条任务上
      // (队列按号串行), 多号留空给队列 LRU 轮换并发 —— 排队期间又登录了第二个号,
      // 也不会把原来的单号任务打散到两个浏览器。
      // 只影响本次提交(不写回表单): 客户后来加了第二个号, 下一次提交自动回到并发。
      let accKey = f.account_key || '';
      if (t === 'video' && !accKey) {
        const usable = (state.accounts || []).filter(a => accUsable(a.key));
        if (usable.length === 1) accKey = usable[0].key;
      }
      // 2026-11-27(编辑重试): 表单状态快照存进 params._form(本机 sqlite, 不上服务器)。
      // 「编辑重试」按这份快照 1:1 回填上方表单 —— 少了字段就是回填后跟原任务不是一回事。
      params._form = edFormSnapshot(t);
      state.typeAdding = true;
      // 编辑重试(2026-11-27): 上方表单是由「编辑重试」渲染出来的 → 这次提交记来源记录
      // (新建一条记录, 原记录保留; 层数 = 源记录层数+1 → 列表显示 重试×N)
      const erCtx = (state.edRetry && state.edRetry.src && state.edRetry.type === t)
        ? state.edRetry : null;
      try {
        const r = await callApi(erCtx ? 'task_edit_retry' : 'task_add', t, finalPrompt,
                                accKey, params, erCtx ? erCtx.src.id : 0);
        if (!r.ok) return toast(r.msg || '提交失败', 'error');
        if (erCtx) {
          const n = (r.data && r.data.edit_retries) || 0;
          toast('已发起新的生成记录 #' + ((r.data && r.data.id) || '')
                + (erCtx.oneClick ? '(一键重试)' : '(编辑重试第 ' + n + ' 次)') + ', 原记录保留', 'success');
        } else {
          // 2026-12-21(审查): 「任务已加入队列」没告诉客户还要等多久、排在第几位 ——
          //   专区任务本地只有 2 个并发位(视频/排队多)/1 个(图片), 第 3 单起就在本地排队,
          //   客户看着"提交成功"却又 30 分钟没动静, 以为卡死。这里把预期写清楚。
          const _waitTxt = {
            ai_xcdh: '上游出片约 10~30 分钟, 满员自动排队等位',
            ai_xcdh_img: '上游出图约 5~10 分钟, 满员自动排队等位',
            ai_agnes: '上游出片约 5~10 分钟, 满员自动排队等位'
          }[t] || '';
          const _nid = Number((r.data && r.data.id) || 0);
          const _ahead = (state.typeTasks[t] || [])
            .filter(x => x.status === 'pending' && Number(x.id || 0) < _nid).length;
          toast((r.msg || '任务已加入队列')
                + (_waitTxt ? (' · ' + _waitTxt) : '')
                + (_ahead ? (' · 前面还有 ' + _ahead + ' 单在排队') : ''), 'success');
        }
        // 提交成功即清空本单内容(失败不清, 留着改完重试): 提示词 + 参考图 + 台词/歌词/仿写示例。
        // 参考图不清的话下一单会误带上单的图(2026-11-04 用户实测), 且参考图
        // 本来就是临时上传(2 小时后站端自动清理), 留着没有复用价值。
        // 台词/歌词/示例同理是"本单内容": 不清会把上一单的词拼进下一单提示词。
        // 视频/AI绘图共用这套参考图选择器, 两边提交后都清。
        assetClose();                   // 顺手收起「引入素材」浮层(清空后它列的已失效)
        f.prompt = '';
        f.script = '';
        f.lyrics = '';
        f.sample = '';
        f.prev = '';
        f.focus = '';
        if (Array.isArray(f.refImages) && f.refImages.length) f.refImages = [];
        if (Array.isArray(f.refVideos) && f.refVideos.length) f.refVideos = [];
        if (Array.isArray(f.refAudios) && f.refAudios.length) f.refAudios = [];
        // 编辑重试上下文用完即清(下一次提交=普通新单)。
        // 只有"本次提交的引擎"和"编辑重试的引擎"一致才说明这次提交吃掉了上下文;
        // 否则是用户在别的引擎页发了单, 原上下文已与当前页面无关, 顺手清掉避免后面串味。
        if (erCtx || !state.edRetry || state.edRetry.type !== t) {
          state.edRetry = { src: null, type: '', partial: false };
        }
        loadTypeTasks(t);
        // 一键重试可能是"别的引擎"的记录 → 当前页的任务列表也要刷新
        if (t !== state.page) loadTypeTasks(state.page);
      } finally { state.typeAdding = false; }
    }
    // 2026-11-13(AI绘图批量出图): 每行一条提示词 → N 个独立任务(共用模式/比例/参考图)。
    // 参考图由桥层整批只上传一次(直链全批共用), 不逐任务重复上传。
    function aiBatchLines() {
      return String(state.typeForms.ai_image.batchText || '')
        .split('\n').map(s => s.trim()).filter(Boolean);
    }
    async function addAiImageBatch(f) {
      const lines = aiBatchLines();
      if (!lines.length) return toast('请输入批量提示词(每行一个画面描述)', 'warn');
      if (lines.length > 10) return toast('批量最多 10 条, 当前 ' + lines.length + ' 条, 请删减后提交', 'warn');
      const longIdx = lines.findIndex(s => s.length > 2000);
      if (longIdx >= 0) {
        return toast('第 ' + (longIdx + 1) + ' 行提示词超长(超 2000 字), 请精简后提交', 'warn');
      }
      if (f.mode === 'i2i' && !f.refImages.length) {
        return toast('图生图模式请先添加参考图, 或切换回「文生图」', 'warn');
      }
      state.typeAdding = true;
      try {
        const r = await callApi('ai_image_batch_add', lines, f.mode || 't2i', f.ratio || 'auto',
                                f.mode === 'i2i' ? f.refImages.map(x => x.path) : []);
        if (!r.ok) return toast(r.msg || '批量提交失败', 'error');
        toast(r.msg || ('已加入 ' + lines.length + ' 个任务'), 'success');
        // 提交成功即清空批量内容(失败不清, 留着改完重试); 参考图与单个模式同口径:
        // 已上传为临时直链被本批任务消费, 下一批不应误带
        f.batchText = '';
        if (f.refImages.length) f.refImages = [];
        loadTypeTasks('ai_image');
      } finally { state.typeAdding = false; }
    }
    async function cancelTask(row) {
      const r = await callApi('task_cancel', row.id);
      if (r.ok) { toast('已请求取消', 'success'); loadTypeTasks(state.page); loadWorkStats(); }
      else toast(r.msg || '取消失败', 'error');
    }
    async function retryTask(row) {
      const r = await callApi('task_retry', row.id);
      if (r.ok) { toast('已重新排队', 'success'); loadTypeTasks(state.page); loadWorkStats(); }
      else toast(r.msg || '重试失败', 'error');
    }
    async function delAccount(a) {
      const yes = await askConfirm({ title: '删除豆包账号', danger: true, okText: '删除',
        message: '删除账号「' + (a.name || a.key || '') + '」? 仅移除本机登录态, 不影响豆包网页端, 删除后需重新扫码才能再用该号。' });
      if (!yes) return;
      const r = await callApi('doubao_delete_account', a.key);
      if (r.ok) { toast('已删除', 'success'); loadAccounts(); }
      else toast(r.msg || '删除失败', 'error');
    }
    // 2026-12-23(第三十三批 / 第四十批): 浏览器登录豆包账号 —— 弹一个 Chrome 窗口
    //   让客户自己登录(会自动点「登录」把登录框弹出来); 登录成功后**这个窗口直接关闭**,
    //   账号 cookie 已存好, 账号自己的浏览器随后另起一个。
    async function startBrowserLogin() {
      if (state.blLoading) return toast('浏览器登录正在进行中, 请在弹出的窗口里完成登录', 'warn');
      state.blLoading = true;
      state.blMsg = '正在打开浏览器…';
      try {
        const r = await callApi('doubao_browser_login', 300);
        if (!r.ok) {
          state.blMsg = '';
          toast(r.msg || '浏览器登录失败', 'error');
          return;
        }
        state.blMsg = '';
        toast(r.msg || '登录成功 · 登录窗口已关闭, 账号浏览器已启动', 'success');
        loadAccounts();
      } finally {
        state.blLoading = false;
      }
    }
    function startQrLogin() {
      // 防排队风暴(2026-11-03 慢机实测): 引擎侧扫码任务是单线程序列, 弹窗开着/
      // 加载中再点「扫码登录」只会往队列里再压一个 420s 的任务, 全部排队超时。
      // 进行中重复点击 → 只是把弹窗拉回来, 不发起新任务。
      if (state.qrJobRunning || state.qrOpening) {
        state.qrDlg = true;
        if (!state.qrImg && state.qrStage === 'loading') toast('扫码登录正在进行中, 请稍候…', 'warn');
        return;
      }
      state.qrDlg = true; state.qrImg = ''; state.qrMsg = ''; state.qrStage = 'loading'; state.qrWaitSec = 0;
      state.qrLoading = true;
      state.qrJobRunning = true;
      // 成功提示由 confirmed 事件即时弹出(问题5), 这里只兜底
      callApi('doubao_qr_login', false).then(r => {
        state.qrJobRunning = false;
        state.qrLoading = false;
        if (r.ok) {
          if (!state.qrOpening) {
            toast('豆包账号登录成功', 'success');
            state.qrDlg = false;
          }
          loadAccounts();
        } else if (state.qrOpening) {
          state.qrOpening = false;
          toast('登录收尾失败: ' + (r.msg || '未知错误'), 'error');
        } else if (!state.qrDlg) { /* 用户已关弹窗 */ }
        else {
          state.qrStage = ''; state.qrMsg = r.msg || '登录失败, 请重试';
          state.qrImg = '';
        }
      });
    }
    function qrClosed() {
      // 2026-11-09 用户实测: 关窗 ≠ 取消任务(引擎侧还在 60s 等待窗口里等扫码)。
      // 旧逻辑无条件清 qrImg → 关窗后再点「扫码登录」只会被防重入守卫拉回弹窗,
      // 而 ready 事件只发一次, 弹窗永远停在 loading, 要等上一单超时后第三次点击才有码。
      // 任务仍在跑(qrJobRunning/qrOpening)时保留二维码与阶段, 重开弹窗立刻能看到还在等的码。
      if (state.qrJobRunning || state.qrOpening) return;
      state.qrImg = ''; state.qrStage = 'loading'; state.qrMsg = ''; state.qrLoading = false; state.qrWaitSec = 0;
    }
    async function importCookie() {
      const f = state.cookieForm;
      if (!f.json.trim()) return toast('请粘贴 Cookie', 'warn');
      state.busy = true;
      try {
        const r = await callApi('doubao_import_login', f.json.trim(), f.user_agent || '', f.name || '');
        // 2026-11-20 用户要求: 成功或失败表单都要重置 —— 老版只有成功分支清表单,
        // 失败(如格式错误)后旧 cookie 残留在输入框里, 误点导入会把旧号粘进新备注
        state.cookieDlg = false;
        state.cookieForm = { name: '', user_agent: '', json: '' };
        if (!r.ok) return toast(r.msg || '导入失败', 'error');
        toast(r.msg || '导入成功', 'success');
        loadAccounts();
      } finally { state.busy = false; }
    }
    // 2026-12-22(第十三批): 原来失败被静默吞掉 → 点了没反应。补明确报错(不改调用时机/参数)。
    function revealDownloads() {
      callApi('reveal_path', '').then(r => {
        if (!r.ok) toast(r.msg || '打不开下载目录, 请检查文件夹是否还在本机', 'error');
      });
    }
    // 2026-12-23(第四十批): 打开/调屏/全屏三个动作都点名单个账号 —— 之前错误提示
    // 不带账号名, 客户分不清是哪个号出的问题(尤其多账号时)。
    function accLabel(key) {
      const list = state.accounts || [];
      const row = list.find(a => a && a.key === key) || null;
      return (row && (row.name || row.key.slice(0, 8))) || String(key || '').slice(0, 8);
    }
    function openAccount(key) {
      const label = accLabel(key);
      callApi('doubao_open_account', key).then(r => {
        r.ok ? toast('账号「' + label + '」的浏览器已打开(屏幕外), 可正常派发任务', 'success')
             : toast('账号「' + label + '」打开失败: ' + (r.msg || '未知原因'), 'error');
        loadAccounts();
      });
    }
    function toggleAccountScreen(key) {
      const label = accLabel(key);
      callApi('set_window_on_screen', key).then(r => {
        if (r.ok) { toast(r.msg || ('账号「' + label + '」已切换'), 'success'); loadAccounts(); }
        else toast('账号「' + label + '」: ' + (r.msg || '操作失败'), 'error');
      });
    }
    function toggleAccountFull(key) {
      const label = accLabel(key);
      callApi('set_window_fullscreen', key).then(r => {
        if (r.ok) { toast(r.msg || ('账号「' + label + '」已切换'), 'success'); loadAccounts(); }
        else toast('账号「' + label + '」: ' + (r.msg || '操作失败'), 'error');
      });
    }
    // 2026-12-20 九宫格人机校验: 客户点「确定」→ 引擎把该账号的豆包浏览器调到
    // 屏幕并置于本程序之上(打开可能要一两秒, 这期间弹 loading, 打开后自动收)。
    function captchaConfirm() {
      const c = state.captcha;
      if (!c || !c.open || c.stage !== 'confirm') return;
      c.stage = 'opening';
      callApi('captcha_confirm', c.key).then(r => {
        if (!r || !r.ok) {
          c.stage = 'confirm';
          toast((r && r.msg) || '人机校验确认失败, 请重试', 'error');
        }
        // 成功: 等 python 推 captcha_opened 事件再收 loading
      }).catch(() => {
        c.stage = 'confirm';
        toast('人机校验确认失败, 请重试', 'error');
      });
    }
    // 浏览器已打开后客户切回本程序: 允许收起弹窗(引擎那边仍在等校验完成)
    function captchaClose() {
      if (state.captcha) state.captcha.open = false;
    }

    // 2026-12-20 九宫格: 客户点「收回浏览器」→ 把豆包浏览器窗口收回(摘置顶+最小化)。
    // 收回成功才关遮罩: 之前只关弹窗, 浏览器窗口还置顶压着 EXE, 客户照样没法操作。
    function captchaRetract() {
      const c = state.captcha;
      if (!c || !c.open || c.stage === 'retracting') return;
      c.stage = 'retracting';
      callApi('captcha_retract', c.key).then(r => {
        if (r && r.ok) {
          state.captcha = { open: false, key: '', name: '', stage: '', msg: '' };
          toast((r && r.msg) || '浏览器窗口已收回, 可继续操作本程序', 'success');
        } else {
          c.stage = 'opened';
          toast((r && r.msg) || '收回浏览器窗口失败, 请重试', 'error');
        }
      }).catch(() => {
        c.stage = 'opened';
        toast('收回浏览器窗口失败, 请重试', 'error');
      });
    }
    // 2026-11-19 账号健康管理(竞品 JingpinAI 口径): 状态列优先展示健康态 ——
    // 冷却中/今日超限/连续失败/当日用量; 暂停(登录态失效手动暂停)仍最高优先。
    function accHealth(key) {
      const acc = (state.accounts || []).find(a => a.key === key);
      return (acc && acc.health) || null;
    }
    function accStatus(key) {
      if (state.pausedAccounts.includes(key)) return '已暂停';
      const h = accHealth(key);
      if (h) {
        if (h.quota_exhausted) return '今日视频额度已用完';
        if (h.cooling) return '冷却中';
        if (h.daily_limit && h.daily_used >= h.daily_limit) return '今日已达上限';
        if (h.consecutive_failures > 0) return `连续失败${h.consecutive_failures}`;
        if (h.daily_limit && h.daily_used > 0) return `今日 ${h.daily_used}/${h.daily_limit}`;
      }
      return '正常';
    }
    // 状态 chip 悬停提示: 冷却剩余时长/最近失败原因直接可读, 不用翻日志
    function accHealthTip(key) {
      const h = accHealth(key);
      if (!h) return '';
      if (h.quota_exhausted) {
        return `豆包已明确回复额度用完, 该号今日不再派发任务(明天自动恢复)${h.last_error ? ': ' + h.last_error : ''}`;
      }
      if (h.cooling && h.cooldown_until) {
        const m = Math.max(1, Math.ceil((h.cooldown_until * 1000 - Date.now()) / 60000));
        return `冷却中(还剩约 ${m} 分钟): ${h.last_error || '连续失败触发自动冷却'}`;
      }
      if (h.last_error) return `最近失败: ${h.last_error}`;
      return h.daily_limit ? `今日已用 ${h.daily_used}/${h.daily_limit}, 累计 ${h.total_used}` : `累计成功 ${h.total_used}`;
    }
    // 失败任务的"下一步怎么办"(2026-12-21 审查): 只给错误原文等于让客户猜。
    //   这里按错误关键词给一句能直接照做的话(客户看得懂的人话)。
    function failNext(row) {
      const s = String((row && row.error) || '');
      if (!s) return '';
      if (/档位|preset/i.test(s)) return '重新提交前先在上方选一个档位';
      if (/提示词|画面描述|请输入/.test(s)) return '补一句画面描述再提交';
      if (/参考图|参考视频|参考音频/.test(s)) return '删掉超量的参考素材再提交';
      if (/上限|超过|大小|MB/.test(s)) return '把素材压到提示里的体积上限内';
      if (/独立账号/.test(s)) return '独立账号已失效, 联系代理重新配置独立账号';
      if (/共享账号|未配置/.test(s)) return '总后台没配共享账号, 联系代理开通';
      if (/限流|并发位|任务位|排队超时/.test(s)) return '上游满了, 点「收片」继续等位即可';
      if (/超时/.test(s)) return '上游超时, 点「收片」可继续取回成片(不会重新生成)';
      if (/登录|Kicked|失效/.test(s)) return '账号登录态失效, 请重新登录后再提交';
      return '点「查看失败」看完整原因, 改完点「重试」';
    }
    // 「重试」到底会做什么(2026-12-21 审查): 已提交到上游的任务(params 里有 _xcdh_no/_agnes_no)
    //   重试走的是「断点续查」—— 只查状态 + 下载成片, **不重新生成**; 还没提交出去的才是真重新排队。
    //   界面一个"重试"字样, 客户预期不到这两种差别。
    function retryIsCollect(row) {
      try {
        const p = JSON.parse((row && row.params) || '{}') || {};
        return !!(p._xcdh_no || p._agnes_no);
      } catch (e) { return false; }
    }
    function retryLabel(row) { return retryIsCollect(row) ? '收片' : '重试'; }
    function retryHint(row) {
      return retryIsCollect(row)
        ? '上游那一单还在, 这里只查状态并把成片下载到本机(不会重新生成, 通常几分钟)'
        : '这一单还没提交到上游, 点这里会重新排队再生成一次';
    }
    // 云端按秒计费模型的"本次预计消耗"(2026-12-21 审查 B4): 原来只写单价,
    //   客户不知道这一单一共要花多少算力。这里按当前选中的秒数算出来。
    function ljEstCost(type, seconds) {
      // 2026-12-23(第四十三批): 只认服务端价, 不用内置兜底价(兜底价 = 总后台基准价,
      //   代理自定义价可能差好几倍 → 拿兜底价算"本次预计消耗"就是在骗客户)。
      //   服务端价没到位 → 返回空串, 模板那一行 v-if 直接不显示。
      const _t = (state.power.types || []).find(x => x.key === type);
      const price = _t ? (Number(_t.price) || 0) : 0;
      const sec = Number(seconds) || 0;
      if (!price || !sec) return '';
      return String(Math.round(price * sec * 100) / 100);
    }
    function revealFile(p) {
      callApi('reveal_path', p).then(r => {
        if (!r.ok) toast(r.msg || '打不开这个文件, 可能已被移动或删除', 'error');
      });
    }

    // ── 格式化 ──
    // 2026-11-04(问题5修复): 兼容 unix 时间戳(number/数字串) 与 "Y-m-d H:i:s" 字符串
    // (算力流水 ai_balance_logs.created_at 是 PHP 端 datetime 字符串, 直接 *1000 会得到 NaN-NaN-NaN)
    function toTs(v) {
      if (v == null || v === '') return 0;
      if (typeof v === 'number') return v > 1e12 ? Math.floor(v / 1000) : Math.floor(v);
      const s = String(v).trim();
      if (/^\d{10}$/.test(s)) return Number(s);
      if (/^\d{13}$/.test(s)) return Math.floor(Number(s) / 1000);
      const d = new Date(s.includes('T') ? s : s.replace(' ', 'T'));
      return isNaN(d.getTime()) ? 0 : Math.floor(d.getTime() / 1000);
    }
    function fmtTime(ts) {
      if (!ts) return '—';
      const d = new Date(toTs(ts) * 1000);
      if (isNaN(d.getTime())) return String(ts);
      const p = x => String(x).padStart(2, '0');
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    }
    // 2026-12-20 用户要求: 耗时只算 **exe 真正在跑的时间** —— 客户把 exe 关掉的那段时间不算。
    // run_ms = 队列层累加的本机实际运行时间(毫秒); 运行中的任务 = run_ms + 当前这一段。
    // 老记录没有 run_ms → 退回原来的墙钟口径(created_at → finished_at)。
    function fmtDur(row) {
      // 2026-12-20 复查: 退回 pending 的任务(僵死重排 / 自动重试)还没真正开跑,
      // 但它的 started_at 还留着旧值 → 耗时列会一路涨, 重新派发时又突然变小。
      // 这里直接按"没开跑"处理(服务端那两处回队列也会清 started_at, 双保险)。
      if (String((row || {}).status || '') === 'pending') return '未开始';
      // 2026-12-20(视频专区-H3 用户反馈「耗时算得不对」): 之前用 run_ms>0 判断分支,
      // 第一段还没累加(run_ms 还是 0)时退回了墙钟(created_at→now) —— 把「本地队列
      // 等位 + exe 关掉的那段时间」也算进去了, 任务一结束数字还会突然变小。
      // 现在按「有没有开跑」分支: 开了跑 = 累计 run_ms + 当前这一段; 没开跑 = 未开始。
      const started = toTs(row.started_at);
      const finished = toTs(row.finished_at);
      const runMs = Number(row.run_ms || 0);
      let ms = 0;
      if (started) {
        ms = runMs;
        if (!finished) {
          // 还在跑: 已累计的 + 当前这一段(now - started_at), 界面照样实时跳秒
          ms += Math.max(0, Date.now() - started * 1000);
        }
      } else if (finished) {
        // 老记录没有 started_at → 退回原来的墙钟口径(created_at → finished_at)
        const c = toTs(row.created_at);
        ms = c ? Math.max(0, finished - c) * 1000 : 0;
      } else {
        return '未开始';   // 还在本地队列里没开跑, 不该显示耗时
      }
      const s = Math.floor(ms / 1000);
      return s >= 60
        ? (Math.floor(s / 60) + '分' + (s % 60) + '秒')
        : (s + '秒');
    }

    // 排队等位时长(还没开跑的任务): 让客户看得见「排了多久」, 不用猜
    function fmtWait(row) {
      if (String((row || {}).status || '') !== 'pending') return '';
      const c = toTs((row || {}).created_at);
      if (!c) return '';
      const s = Math.max(0, Math.floor(Date.now() / 1000) - c);
      if (s < 60) return '排队等位中 · 已等 ' + s + ' 秒';
      return '排队等位中 · 已等 ' + Math.floor(s / 60) + ' 分钟';
    }

    // 状态列说实话(2026-12-20 视频专区-H3): 上游任务位满时任务是在「等位」,
    // 不是「生成中」—— 客户看到"生成中"会以为已经在出片, 其实还在等位。
    function taskChip(row) {
      const r = row || {};
      const p = String(r.progress || '');
      // 等位中(上游任务位满): 引擎进度文案见 ai_xcdh.py submit_with_queue
      if (r.status === 'running' && (p.indexOf('排队等待') >= 0 || p.indexOf('任务位已满') >= 0
          || p.indexOf('前面还有') >= 0 || p.indexOf('提交排队中') >= 0
          || p.indexOf('并发位已满') >= 0 || p.indexOf('上游限流') >= 0
          || p.indexOf('还在排队') >= 0)) {
        return { cls: 'warn', txt: '等位中' };
      }
      // 提交阶段(还没发出去 / 在重试): 别谎报"生成中" —— 客户会以为已经在出片
      if (r.status === 'running' && (p.indexOf('提交重试中') >= 0
          || p.indexOf('恢复上次任务') >= 0 || p.indexOf('正在提交') >= 0)) {
        return { cls: 'warn', txt: '提交中' };
      }
      if (r.status === 'pending') return { cls: '', txt: '排队等位' };
      return statusChip(r.status);
    }

    // ── 菜单名自定义(2026-11-12): 远程 nav_labels 覆盖左侧菜单/页头文案 ──
    // 空缺键回退 NAV_LABELS 内置名; bridge 启动拉配置后经 get_brand / 推送事件双通道到达
    function applyNavLabels(labels) {
      labels = (labels && typeof labels === 'object') ? labels : {};
      // 2026-11-19(菜单二级化): 分组标题与其子项一并走远程覆盖(代理后台可改 grp_* 组名)
      state.nav.forEach(n => {
        n.label = String(labels[n.key] || NAV_LABELS[n.key] || n.label);
        (n.children || []).forEach(c => {
          c.label = String(labels[c.key] || NAV_LABELS[c.key] || c.label);
        });
      });
      Object.keys(NAV_LABELS).forEach(k => {
        state.pageNames[k] = String(labels[k] || NAV_LABELS[k]);
      });
    }
    // ── 菜单显示/隐藏(2026-12-20): 代理后台「EXE菜单名称自定义」可对客户隐藏菜单 ──
    // 规则: 一级单页被隐藏 → 不显示; 一级分组被隐藏 → 整组不显示;
    //       分组下子项全被隐藏 → 分组也自动消失(不留空壳)
    function applyNavHidden(keys) {
      const arr = Array.isArray(keys) ? keys.map(k => String(k || '')).filter(Boolean) : [];
      state.navHidden = arr;
      // 当前页被隐藏 → 拉回一个可见页(别把客户留在看不见的页面上, 会以为程序坏了)
      if (navPageHidden(state.page)) state.page = navFallbackPage();
    }
    // ── 菜单排序(2026-12-20): 代理后台用上下按钮排好的顺序 ──
    // 结构: { top: [一级key...], groups: { 分组key: [二级key...] } }
    // 排序里没提到的菜单接在后面, 不会被弄丢; 深链/别名不受影响(只改显示顺序)
    function applyNavOrder(order) {
      if (!order || typeof order !== 'object') return;
      const top = Array.isArray(order.top) ? order.top : [];
      if (top.length) {
        const byKey = {};
        state.nav.forEach(n => { byKey[n.key] = n; });
        const ordered = [];
        top.forEach(k => { if (byKey[k]) { ordered.push(byKey[k]); delete byKey[k]; } });
        state.nav.forEach(n => { if (byKey[n.key]) ordered.push(n); });
        state.nav = ordered;
      }
      const groups = (order.groups && typeof order.groups === 'object') ? order.groups : {};
      state.nav.forEach(n => {
        const list = groups[n.key];
        if (!Array.isArray(list) || !list.length || !n.children) return;
        const byC = {};
        n.children.forEach(c => { byC[c.key] = c; });
        const ordered = [];
        list.forEach(k => { if (byC[k]) { ordered.push(byC[k]); delete byC[k]; } });
        n.children.forEach(c => { if (byC[c.key]) ordered.push(c); });
        n.children = ordered;
      });
    }
    // 侧栏实际渲染的菜单: 按 navHidden 过滤后的树(一级/二级都在里面)
    const navVisible = computed(() => {
      const hid = state.navHidden || [];
      return (state.nav || []).map(n => {
        if (!n.children || !n.children.length) {
          return hid.indexOf(n.key) >= 0 ? null : n;
        }
        if (hid.indexOf(n.key) >= 0) return null;            // 整组隐藏
        const kids = (n.children || []).filter(c => hid.indexOf(c.key) < 0);
        if (!kids.length) return null;                        // 子项全隐藏 → 组也消失
        return Object.assign({}, n, { children: kids });
      }).filter(Boolean);
    });
    // 某页是不是被隐藏了(自己被隐藏, 或所在分组被隐藏)
    function navPageHidden(p) {
      if (!p) return false;
      const hid = state.navHidden || [];
      if (hid.indexOf(p) >= 0) return true;
      const parent = NAV_PARENT[p];
      return !!(parent && hid.indexOf(parent) >= 0);
    }
    // 兜底页: 当前页被隐藏时拉回的第一个可见页
    function navFallbackPage() {
      const list = navVisible.value || [];
      for (const n of list) {
        if (!n.children || !n.children.length) return n.key;
        return (n.children[0] || {}).key;
      }
      return 'home';
    }
    // get_brand 吸收: nav_labels / nav_hidden 单独走各自的函数, 不混入 brand 对象
    function absorbBrand(data) {
      const { nav_labels, nav_hidden, nav_order, theme, ...rest } = data || {};
      Object.assign(state.brand, rest);
      applyNavLabels(nav_labels);
      applyNavHidden(nav_hidden);
      applyNavOrder(nav_order);
      // 主题(2026-11-19): get_brand 运行时双保险 —— URL 参数已在首帧设置,
      // 这里兜底同步(brand.json 手改/热更新场景), 仅 light/dark 两个合法值
      if (theme === 'light' || theme === 'dark') applyTheme(theme);
    }
    // 设置 <html data-theme>, t15-theme.css 据此切换浅色/深色变量层
    function applyTheme(t) {
      try { document.documentElement.setAttribute('data-theme', t); } catch (e) { /* noop */ }
    }

    // ── python → 前端事件(逻辑与 v3 完全一致) ──
    window.__onAuthEvent = (ev) => {
      if (!ev) return;
      if (ev.event === 'kicked') {
        // 心跳收到 401: 同样分「被挤」与「令牌失效」, 后者回登录页而不是弹遮罩
        const km = (ev.payload && ev.payload.msg) || '账号已在其它设备登录';
        if (km.indexOf('其它设备') >= 0) {
          state.kicked = km;
        } else {
          state.kicked = '';
          state.view = 'login';
          try { callApi('logout').catch(() => {}); } catch (e) { /* ignore */ }
          toast(km, 'error');
        }
        state.me = null;
      } else if (ev.event === 'membership') {
        if (state.me && state.me.user) state.me.user.membership = ev.payload;
      } else if (ev.event === 'update_progress') {
        // 2026-11-20 可视化升级: python 每阶段推 phase(percent/msg), 前端照单推进,
        // 下载/校验/安装/失败全部实时上屏, 任何一步不再黑盒
        const p = ev.payload || {};
        if (typeof p.percent === 'number') state.dlPct = p.percent;
        if (p.msg) state.upMsg = p.msg;
        if (p.phase === 'download') {
          state.upPhase = 'download';
          state.upMsg = '正在下载新版本安装包…';
          // 下载明细实时上屏: 230MB 的包在慢网下百分比几秒才变一格, 不显示明细
          // 客户会以为卡死而中途关程序, 更新就失败了
          const now = Date.now();
          if (typeof p.received === 'number') {
            if (dlMark.t && now > dlMark.t && p.received >= dlMark.r) {
              const v = (p.received - dlMark.r) * 1000 / (now - dlMark.t);
              state.dlSpeed = state.dlSpeed > 0 ? state.dlSpeed * 0.6 + v * 0.4 : v;
            }
            dlMark.t = now; dlMark.r = p.received; state.dlRecv = p.received;
          }
          if (p.total > 0) state.dlTotal = p.total;
        } else if (p.phase === 'verify') state.upPhase = 'verify';
        else if (p.phase === 'install') state.upPhase = 'install';
        else if (p.phase === 'error') {
          // 失败解锁弹窗留在原地: 显示原因 + 「重试/手动安装/打开目录」出路
          state.upPhase = 'error';
          state.updating = false;
          state.upErr = p.msg || '升级失败, 请稍后重试';
          toast(state.upErr, 'error');
        }
      } else if (ev.event === 'update_available') {
        // 启动更新检查静默失败后的后台重试补推(2026-11-26): 防冷启动网络抖动
        // 导致「有新版本却不提示」, python 拿到新版本经此事件补弹更新对话框
        if (ev.payload) { state.update = ev.payload; state.updateDlg = true; }
      } else if (ev.event === 'update_result') {
        // 2026-11-20 升级结果回执: 新版启动时 python 回读 update_state.json
        // 对照当前版本一次性推送 —— 成功弹庆祝, 失败弹原因+手动安装出路
        const p = ev.payload || {};
        state.upResult = p;
        state.upResultDlg = true;
        state.updateDlg = false;
        state.updating = false;
        state.upPhase = 'idle';
      } else if (ev.event === 'doubao_bl') {
        const p = ev.payload || {};
        state.blMsg = String(p.msg || '');
      } else if (ev.event === 'doubao_qr') {
        const p = ev.payload || {};
        if (p.stage === 'ready' && p.qr) { state.qrStage = 'ready'; state.qrImg = p.qr; state.qrWaitSec = 0; }
        else if (p.stage === 'loading') { state.qrStage = 'loading'; }
        else if (p.stage === 'qr_wait') { state.qrStage = 'loading'; state.qrWaitSec = p.sec || 0; }
        else if (p.stage === 'confirmed') {
          state.qrLoading = false;
          state.qrDlg = false;
          state.qrImg = '';
          state.qrOpening = true;
          toast('豆包账号登录成功' + (p.name ? '(' + p.name + ')' : ''), 'success');
          loadAccounts();
        }
        else if (p.stage === 'done') { state.qrStage = 'ready'; }
        else if (p.stage === 'account_opened') {
          if (state.qrOpening) {
            state.qrOpening = false;
            if (p.ok === false) toast('账号浏览器暂未就绪, 提交任务时会自动重新拉起', 'warn');
          }
          loadAccounts();
        }
        else if (p.stage === 'done_external') {
          state.qrDlg = false;
          state.qrImg = '';
          state.qrOpening = true;
          toast('检测到豆包账号登录成功, 已加入账号列表', 'success');
          loadAccounts();
        } else if (p.stage === 'watch_error') {
          toast('自动补录豆包账号失败: ' + (p.msg || ''), 'error');
        }
      } else if (ev.event === 'engine_status') {
        const p = ev.payload || {};
        if (p.stage === 'ready') {
          state.engineReady = true;
          // 2026-12-21(审查): 「转后台运行」把 prewarmBg 置真后永不复位 →
          //   之后引擎再次 starting(重新扫码加号/引擎重启)时遮罩再也不出现,
          //   客户看不到预热进度。引擎就绪时复位, 下次启动会重新弹遮罩。
          state.prewarmBg = false;
        } else if (typeof p.total === 'number' && p.total > 0) {
          state.engineDone = p.done || 0;
          state.engineTotal = p.total;
          state.engineReady = false;
        } else if (p.stage === 'starting') {
          state.engineReady = false;
          state.engineTotal = 0;   // 不带 total 的 starting: 别拿旧值显示陈旧进度
        }
      } else if (ev.event === 'nav_labels') {
        // 菜单名自定义(2026-11-12): 代理后台改完 → bridge 周期刷新推送 → 运行中热生效
        applyNavLabels(ev.payload);
      } else if (ev.event === 'nav_order') {
        // 菜单排序(2026-12-20): 代理用上下按钮排好顺序 → 左侧栏实时重排
        applyNavOrder(ev.payload);
      } else if (ev.event === 'nav_hidden') {
        // 菜单显示/隐藏(2026-12-20): 代理后台隐藏/恢复菜单 → 左侧栏实时增减
        applyNavHidden(ev.payload);
      } else if (ev.event === 'task_event') {
        // 豆包改写成片级: 跑完自动把结果填回提示词框
        {
          const _t = (ev.payload || {}).task || {};
          if (_t && _t.type === 'ai_xcdh_opt' && _t.id && _t.id === state.xcdhOptTaskId) {
            if (_t.status === 'done') xcdhOptDone(_t);
            else if (_t.status === 'failed') {
              state.xcdhOptTaskId = 0;
              toast('提示词优化失败: ' + (_t.error || '未知原因'), 'error');
            } else if (_t.status === 'canceled') {
              state.xcdhOptTaskId = 0;   // 取消了就把按钮放行(不然永远提示"还在跑")
              toast('提示词优化已取消', 'info');
            }
          }
          // 豆包细化画面: 跑完自动把结果填回提示词框
          if (_t && _t.type === 'ai_xcdh_polish' && _t.id && _t.id === state.xcdhPolishTaskId) {
            if (_t.status === 'done') xcdhPolishDone(_t);
            else if (_t.status === 'failed') {
              state.xcdhPolishTaskId = 0;
              toast('提示词润色失败: ' + (_t.error || '未知原因'), 'error');
            } else if (_t.status === 'canceled') {
              state.xcdhPolishTaskId = 0;
              toast('提示词润色已取消', 'info');
            }
          }
          // RB任务-视频(2026-12-19 从视频专区-H3 搬来): 优化/润色结果填回 RB 表单
          if (_t && _t.type === 'ai_xcdh_opt' && _t.id && _t.id === state.rb.optTaskId) {
            if (_t.status === 'done') rbPromptOptDone(_t);
            else if (_t.status === 'failed') {
              state.rb.optTaskId = 0;
              toast('提示词优化失败: ' + (_t.error || '未知原因'), 'error');
            } else if (_t.status === 'canceled') {
              state.rb.optTaskId = 0;
              toast('提示词优化已取消', 'info');
            }
          }
          if (_t && _t.type === 'ai_xcdh_polish' && _t.id && _t.id === state.rb.polishTaskId) {
            if (_t.status === 'done') rbPromptPolishDone(_t);
            else if (_t.status === 'failed') {
              state.rb.polishTaskId = 0;
              toast('提示词润色失败: ' + (_t.error || '未知原因'), 'error');
            } else if (_t.status === 'canceled') {
              state.rb.polishTaskId = 0;
              toast('提示词润色已取消', 'info');
            }
          }
        }
        if (isTypePage(state.page)) loadTypeTasks(state.page);
        else if (state.page === 'sb') sbTickSoon();   // 分镜视频终态 → 工作台原位刷新
      } else if (ev.event === 'nv_event') {
        // 短剧/漫剧(2026-11-19): 小说编排事件 → 详情原位刷新 + 全局轻提醒
        mnOnEvent(ev.payload);
      } else if (ev.event === 'md_event') {
        // 漫剧工作台(2026-12-24): 四步流水线编排事件 → 原位热更 + 终态提醒
        mdOnEvent(ev.payload);
      } else if (ev.event === 'merge_event') {
        // 拼接进度推送(2026-11-14): bridge 本地 ffmpeg 线程推精简作业视图
        const j = ev.payload || {};
        if (!j.id) return;
        const mg = state.mg;
        mg.runningId = j.status === 'running' ? j.id : (mg.runningId === j.id ? 0 : mg.runningId);
        // 当前列表里有这行就原位热更新(进度条/状态徽章实时动), 没有且是终态就拉列表
        const idx = mg.jobs.findIndex(x => x.id === j.id);
        if (idx >= 0) mg.jobs.splice(idx, 1, Object.assign({}, mg.jobs[idx], j));
        else if (j.status !== 'running') mgJobs();
        // 终态全局提醒(人在哪个页都能知道拼接结果)
        if (j.status === 'done') toast((j.mode === 'enhance' ? '一键成片完成「' : '拼接完成「')
          + (j.name || ('#' + j.id)) + '」, 已保存到下载目录', 'success');
        else if (j.status === 'failed') toast((j.mode === 'enhance' ? '一键成片失败「' : '拼接失败「')
          + (j.name || ('#' + j.id)) + '」: ' + (j.error || '未知原因'), 'error');
        else if (j.status === 'canceled') toast('拼接任务已取消', 'info');
      } else if (ev.event === 'rkx_batch_event') {
        // 批量复刻进度推送(2026-11-16): bridge 后台编排线程推作业视图, 原位热更 + 终态提醒
        const j = ev.payload || {};
        if (!j.id) return;
        const jobs = state.rkx.batchJobs;
        const idx = jobs.findIndex(x => x.id === j.id);
        if (idx >= 0) jobs.splice(idx, 1, j);
        else jobs.unshift(j);
        const nm = j.name || ('#' + j.id);
        if (j.status === 'done') toast('批量复刻完成「' + nm + '」: ' + j.ok + ' 条全部成功, 已进「复刻记录」', 'success');
        else if (j.status === 'partial') toast('批量复刻结束「' + nm + '」: 成功 ' + j.ok + ' 条 · 失败 ' + j.fail + ' 条', 'warn');
        else if (j.status === 'failed') toast('批量复刻失败「' + nm + '」: ' + (j.error || '全部条目处理失败'), 'error');
        else if (j.status === 'canceled') toast('批量复刻已终止「' + nm + '」: 成功 ' + j.ok + ' 条', 'info');
        else if (j.status === 'interrupted') toast('批量作业「' + nm + '」因客户端退出而中断', 'warn');
      } else if (ev.event === 'rkx_job_event') {
        // 后台复刻任务推送(2026-12-25 · P50): 原位热更 + 终态提醒
        const j = ev.payload || {};
        if (!j.id) return;
        const rk = state.rkx;
        const idx = rk.jobs.findIndex(x => x.id === j.id);
        if (idx >= 0) rk.jobs.splice(idx, 1, j); else rk.jobs.unshift(j);
        const nm = j.name || ('#' + j.id);
        if (j.status === 'succeeded') {
          toast('复刻任务「' + nm + '」已完成 · 已存入「复刻记录」', 'success');
          rk.histPage = 1;
          rkxHistory();
          rk.jobId = 0;
        } else if (j.status === 'failed') {
          toast('复刻任务「' + nm + '」失败: ' + (j.error || '未知原因'), 'error');
          rk.jobId = 0;
        } else if (j.status === 'canceled') {
          toast('复刻任务「' + nm + '」已取消', 'info');
          rk.jobId = 0;
        }
      } else if (ev.event === 'vrev_event') {
        // 视频反推剧本进度推送(2026-12-25 第五十批): 桥层后台线程推阶段/进度/结果
        vrevOnEvent(ev.payload || {});
      } else if (ev.event === 'svparse_download_event') {

        // 短视频解析下载推送(2026-11-18): bridge 后台线程逐条推进度, 原位热更 + 收尾提醒
        svpOnDownloadEvent(ev.payload || {});
      } else if (ev.event === 'tool_event') {
        // 本地工具作业推送(2026-11-17): 字幕/文案提取/切片/工具箱/模型下载共用
        const j = ev.payload || {};
        if (!j.id) return;
        const ts = state.ts;
        if (j.status === 'running') ts.runningId = j.id;
        else if (ts.runningId === j.id) ts.runningId = 0;
        // 全局占用热更(发起按钮禁用条件, 人在哪个页都知道有本地任务在跑)
        if (ts.status) {
          ts.status.running = j.status === 'running';
          ts.status.running_kind = j.status === 'running' ? j.kind : '';
        }
        // 当前页列表里有这行 → 原位热更; 没有且终态且属于当前页 kinds → 拉列表
        const idx = ts.jobs.findIndex(x => x.id === j.id);
        if (idx >= 0) ts.jobs.splice(idx, 1, Object.assign({}, ts.jobs[idx], j));
        else if (j.status !== 'running'
                 && (TS_PAGE_KINDS[state.page] || '').split(',').includes(j.kind)) tsJobs();
        const kn = tsKindCn(j.kind);
        const nm = j.name || (kn + ' #' + j.id);
        if (j.kind === 'model' && j.status === 'done') {
          toast('语音识别模型下载完成, 现在可以发起字幕/文案任务了', 'success');
          tsRefreshStatus();
        } else if (j.status === 'done') {
          toast(kn + '完成「' + nm + '」, 已保存到下载目录', 'success');
        } else if (j.status === 'failed') {
          toast(kn + '失败「' + nm + '」: ' + (j.error || '未知原因'), 'error');
        } else if (j.status === 'canceled') {
          toast('本地任务已取消: ' + nm, 'info');
        }
        // 终态(成功/失败/取消)且正选着本作业的源文件 → 清掉"正在处理"标记, 但**保留源文件**
        // (2026-12-24 第四十八批: 原来一完成就清空, 客户想对同一条片子连做几个操作
        //  —— 消音 → 压缩 → 转GIF —— 每做一次都得重选一遍文件, 白白多花时间)
        if (j.status !== 'running' && ts.srcPath && ts.file && ts.file.path === ts.srcPath
            && (!ts.srcPage || ts.srcPage === state.page)) {
          ts.srcPath = '';
          ts.doneTip = '「' + nm + '」已完成 · 源文件已保留, 可直接再跑下一个功能';
        }
        // 批量队列: 推送不可靠时靠轮询兜底(tool_get), 这里只刷列表
        if (ts.queueCurId && j.id === ts.queueCurId) tsJobs();
      } else if (ev.event === 'script_event') {
        // 剧本编排推送(2026-11-18): ScriptOrch 每一步推进都广播(kind=split_done/char_ready/ep_done...)
        scrOnEvent(ev.payload);
      } else if (ev.event === 'sb_event') {
        // 分镜工作台推送(2026-11-18): ai_applied/shot_queued/jy_export/jy_export_done
        sbOnEvent(ev.payload);
      } else if (ev.event === 'bv_event') {
        // 豆包批量视频推送(2026-12-15): card_done/batch_started/task_finished → 清单立即刷新
        // (不靠 2.5s 轮询等, 卡片状态/成片路径当场更新)
        if (state.page === 'bv') bvRefresh(true);
      } else if (ev.event === 'drama_event') {
        // 短剧二创推送(2026-12-11): progress/analyzed/done/failed
        drOnEvent(ev.payload || ev);
      } else if (ev.event === 'captcha_required') {
        // 2026-12-20 豆包九宫格人机校验: 引擎检测到校验 → 弹窗请客户人工处理
        const p = ev.payload || {};
        state.captcha = { open: true, key: p.key || '', name: p.name || '',
                          stage: 'confirm', msg: '' };
      } else if (ev.event === 'captcha_opened') {
        // 客户点了确定, 浏览器已调到屏幕并置于本程序之上 → 收 loading
        const p = ev.payload || {};
        if (state.captcha.open) {
          state.captcha.stage = 'opened';
          state.captcha.msg = p.msg || '';
        }
        toast('已打开豆包浏览器窗口, 请在窗口中完成人机校验', 'info');
      } else if (ev.event === 'captcha_resolved') {
        state.captcha = { open: false, key: '', name: '', stage: '', msg: '' };
        toast('人机校验已完成, 任务继续', 'success');
      } else if (ev.event === 'captcha_failed') {
        const p = ev.payload || {};
        state.captcha = { open: false, key: '', name: '', stage: '', msg: '' };
        toast('人机校验未完成: ' + (p.msg || '请稍后重试'), 'error');
      }
    };

    onMounted(async () => {
      // 二级菜单展开状态恢复(2026-11-19): localStorage 有记录保持用户习惯, 无记录默认全收起
      navRestoreOpen();
      try {
        const b = await callApi('get_brand');
        if (b.ok) absorbBrand(b.data);
      } catch (e) { /* 品牌加载失败不阻断会话恢复 */ }
      // 2026-12-23(第三十三批): 读一下当前下载目录(按钮 title 上显示)
      loadDownloadDir();
      // 会话恢复(2026-11-26): get_state 桥未就绪超 3s 或调用异常时 callApi 返回
      // ok:false, 此前静默跳过 → 明明有本地会话却停在登录页让用户重输账号密码
      // (升级后冷启动复现)。失败按 1s 间隔重试, 最多 12s; 真未登录/被踢(ok:true
      // 且 logged_in:false)直接 break, 不空转。
      for (let i = 0; i < 12; i++) {
        let done = false;
        try {
          const s = await callApi('get_state');
          if (s.ok) {
            state.deviceId = s.data.device_id || '';
            if (s.data.logged_in) {
              state.me = s.data.me;
              state.view = 'work';
              loadWork();
              loadPowerSummary(true);   // 自动登录恢复会话后同步生效单价
            }
            done = true;
          }
        } catch (e) {}
        if (done) break;
        await new Promise(r => setTimeout(r, 1000));
      }
      // 启动公告+更新检查(2026-11-26): ok:false(桥未就绪超 3s/调用异常)时按 1s
      // 间隔重试最多 10 次 —— 此前静默跳过, 冷启动抖动会「有新版本却不提示」;
      // ok:true 后无论 update 是否为空都停(python 侧另有后台重试兜底)
      for (let i = 0; i < 10; i++) {
        let done = false;
        try {
          const r = await callApi('startup_notice');
          if (r.ok && r.data) {
            if (r.data.notice) { state.notice = r.data.notice; state.noticeDlg = true; }
            if (r.data.update && r.data.update.build) { state.update = r.data.update; state.updateDlg = true; }
          }
          if (r.ok) done = true;
        } catch (e) {}
        if (done) break;
        await new Promise(r2 => setTimeout(r2, 1000));
      }
      let tries = 0;
      const t = setInterval(async () => {
        if (bridge() || ++tries > 40) {
          clearInterval(t);
          if (!state.brand.version) {
            try {
              const b = await callApi('get_brand');
              if (b.ok) absorbBrand(b.data);
            } catch (e) {}
          }
        }
      }, 150);
    });

    // fsg 通用动作/字段(声明式, 19 页共用)
    // 账号管理页有**专用布局**(登录方式 + 账号列表), 不走通用动作条/表单
    // —— 否则 Cookie 导入会在页面上出现两遍(通用表单 + 方式二), 看着很怪
    const FSG_CUSTOM_PAGES = ['fsg_accounts'];
    // 自定义排版的页: 不用通用页头/动作条/表单
    function fsgCustomPage(p) { return FSG_CUSTOM_PAGES.indexOf(p) >= 0; }
    const fsgActs = computed(() => (FSG_CUSTOM_PAGES.indexOf(state.page) >= 0
      ? [] : (FSG_ACTIONS[state.page] || [])));
    const fsgFields = computed(() => (FSG_CUSTOM_PAGES.indexOf(state.page) >= 0
      ? [] : (FSG_FIELDS[state.page] || [])));

    // ══════════ 豆包批量视频(2026-12-15 建, 2026-12-24 第四十八批重写) ══════════
    let bvTimer = null;
    const BV_FILTERS = [
      { value: '', label: '全部' },
      { value: 'ready', label: '待跑' },
      { value: 'queued', label: '排队/生成中' },
      { value: 'done', label: '成功' },
      { value: 'failed', label: '失败' },
      { value: 'error', label: '准备失败' },
    ];
    const BV_PRESET_KEY = 't15_bv_presets_v1';
    function bvApply(res) {
      if (!res) return false;
      if (!res.ok) { toast(res.msg || '操作失败', 'error'); return false; }
      const d = res.data || {};
      if (d.summary) {
        const s = d.summary;
        // 换了项目就把集数选择/勾选清掉(原来留着上一部的集数, 直接跑到别的集去了)
        const newRoot = s.root || '';
        if (newRoot && state.bv.lastRoot && newRoot !== state.bv.lastRoot) {
          state.bv.episode = '';
          state.bv.selected = [];
          state.bv.page = 1;
        }
        if (newRoot) state.bv.lastRoot = newRoot;
        Object.assign(state.bv, {
          root: s.root || '', promptsDir: s.prompts_dir || '', assetsDir: s.assets_dir || '',
          promptCount: s.prompt_count || 0, assetCount: s.asset_count || 0,
          episodes: s.episodes || [], skippedDirs: s.skipped_dirs || [], warnings: s.warnings || [],
          assetProblems: s.asset_problems || 0, errorCount: s.error_count || 0,
        });
      }
      if (d.batch) state.bv.batch = d.batch;
      if (d.cards) state.bv.cards = d.cards;
      if (d.counts) state.bv.counts = d.counts;
      state.bv.pendingAll = d.pending_all || '';
      state.bv.pendingRound = d.pending_round || '';
      state.bv.reworkList = d.rework || '';
      state.bv.pendingMerge = d.pending_merge || '';
      state.bv.scanned = !!(state.bv.promptsDir || state.bv.assetsDir || state.bv.root);
      // 提示语原来只在「操作成功」之外才更新 → 旧提示一直挂着不清(第四十八批 B5)
      const msg = (typeof res.msg === 'string') ? res.msg : '';
      state.bv.notice = (!msg || msg === '操作成功') ? '' : msg;
      // 清单重建后卡 id 会变, 勾选里已经不存在的要清掉
      if (state.bv.selected.length && state.bv.cards.length) {
        const ids = state.bv.cards.map(c => c.id);
        state.bv.selected = state.bv.selected.filter(id => ids.indexOf(id) >= 0);
      }
      return true;
    }
    async function bvRefresh(silent) {
      if (state.bv.busy) return;                 // 忙的时候不轮询, 免得把刚提交的状态刷掉(B7)
      const r = await callApi('bv_status');
      if (r && r.ok) bvApply(r);
      else if (!silent) toast((r && r.msg) || '读取批量视频状态失败', 'error');
    }
    function bvEnter() {
      state.bv.inited = true;
      bvLoadPresets();
      bvRefresh(true);
      if (!bvTimer) bvTimer = setInterval(() => {
        if (state.page === 'bv') { bvRefresh(true); return; }
        clearInterval(bvTimer); bvTimer = null;   // 离开页面就把轮询停掉(原来定时器永不停, B10)
      }, 2500);
    }
    async function bvPickProject() {
      if (state.bv.busy) return;
      state.bv.busy = 'pick';
      try {
        const r = await callApi('bv_pick_project');
        if (!r.ok) { if (r.msg && r.msg !== '已取消') toast(r.msg, 'error'); return; }
        if (r.msg === '已取消') return;
        if (bvApply(r)) {
          const s = state.bv;
          if (!s.promptCount && !s.assetCount) toast('已选择文件夹，但未识别到编号提示词或资产图，请查看下方提示', 'warn');
          else toast('已读取项目：' + s.promptCount + ' 条提示词，' + s.assetCount + ' 个编号资产', 'success');
        }
      } finally { state.bv.busy = ''; }
    }
    async function bvPickPrompts() {
      if (state.bv.busy) return;
      state.bv.busy = 'pick';
      try {
        const r = await callApi('bv_pick_prompts');
        if (r.msg === '已取消') return;
        if (r.ok) { if (bvApply(r)) toast('已读取提示词文件夹', 'success'); }
        else if (r.msg) toast(r.msg, 'error');
      } finally { state.bv.busy = ''; }
    }
    async function bvPickAssets() {
      if (state.bv.busy) return;
      state.bv.busy = 'pick';
      try {
        const r = await callApi('bv_pick_assets');
        if (r.msg === '已取消') return;
        if (r.ok) { if (bvApply(r)) toast('已读取资产文件夹', 'success'); }
        else if (r.msg) toast(r.msg, 'error');
      } finally { state.bv.busy = ''; }
    }
    async function bvCreateSample() {
      if (state.bv.busy) return;
      state.bv.busy = 'sample';
      try {
        const r = await callApi('bv_create_sample');
        if (r.msg === '已取消') return;
        if (r.ok) { if (bvApply(r)) toast(r.msg || '示例文件夹已生成', 'success'); }
        else if (r.msg) toast(r.msg, 'error');
      } finally { state.bv.busy = ''; }
    }
    async function bvBuild() {
      if (state.bv.busy) return;
      // 参数先自查一遍(原来直接发给后端, 填错只有后端报一句, 客户不知道该改哪儿)
      if (state.bv.mode === 'count') {
        const n = Math.floor(Number(state.bv.count) || 0);
        if (!(n >= 1 && n <= 500)) return toast('片段数量需在 1 ~ 500 之间', 'warn');
        if (!String(state.bv.startNo || '').trim()) return toast('请先填写起始编号(如 01-01)', 'warn');
      }
      if (!state.bv.ratio) return toast('请选择视频比例', 'warn');
      state.bv.busy = 'build';
      try {
        const r = await callApi('bv_build_plan', {
          mode: state.bv.mode, range: state.bv.range, rework: state.bv.rework,
          start_no: state.bv.startNo, count: Number(state.bv.count) || 20,
          episode: state.bv.episode || '', ratio: state.bv.ratio,
          retry_mode: state.bv.retryMode, max_rounds: Number(state.bv.maxRounds) || 3,
        });
        if (bvApply(r) && r.data && r.data.cards) {
          state.bv.selected = [];
          state.bv.page = 1;
          toast('分镜清单已生成：共 ' + r.data.cards.length + ' 张，请核对后选择「单独跑」或「批量全部跑」', 'success');
        }
      } finally { state.bv.busy = ''; }
    }
    async function bvStart(cardId) {
      if (state.bv.busy) return;
      state.bv.busy = cardId ? ('one-' + cardId) : 'all';
      try {
        const payload = cardId ? { card_id: Number(cardId) } : {};
        const r = await callApi('bv_start', payload);
        if (bvApply(r)) toast(r.msg || '已提交', 'success');
      } finally { state.bv.busy = ''; }
    }
    async function bvStartAll() {                 // 批量提交前二次确认(原来一点就全发了, B12)
      if (state.bv.busy) return;
      const c = state.bv.counts || {};
      const willRun = (c.ready || 0) + (c.failed || 0);
      if (!willRun) return toast('没有待跑或失败的卡了', 'warn');
      const yes = await askConfirm({
        title: '批量提交到豆包队列',
        message: '将把 ' + willRun + ' 条分镜提交到豆包视频队列(复用当前登录的豆包账号)。提交后自动排队, 失败按重试策略补跑, 已成功的卡不会重复提交。确认继续?',
        okText: '确认提交',
      });
      if (!yes) return;
      await bvStart();
    }
    async function bvStop() {
      if (state.bv.busy) return;
      const yes = await askConfirm({
        title: '停止自动重试',
        message: '停止后不再自动补跑失败的分镜, 已经在生成的任务仍会完成并自动收片。确认?',
        okText: '停止',
      });
      if (!yes) return;
      const r = await callApi('bv_stop');
      if (bvApply(r)) toast(r.msg || '已停止自动重试', 'success');
    }
    async function bvRetryPrepare() {
      if (state.bv.busy) return;
      state.bv.busy = 'retry';
      try {
        const r = await callApi('bv_retry_prepare');
        if (bvApply(r)) toast(r.msg || '已重新解析错误卡', 'success');
      } finally { state.bv.busy = ''; }
    }
    async function bvMarkRework() {
      if (state.bv.busy) return;
      if (!String(state.bv.rejectInput || '').trim()) return toast('请先填写不合格编号，例如 01-03,02-01', 'warn');
      const r = await callApi('bv_mark_rework', state.bv.rejectInput);
      if (bvApply(r)) { state.bv.rejectInput = ''; toast(r.msg || '已标记重出', 'success'); }
    }
    async function bvMarkSelected() {            // 勾选后批量标记重出(原来只能手打编号)
      const ids = state.bv.selected || [];
      if (!ids.length) return toast('先在清单里勾选要重出的卡', 'warn');
      const cards = (state.bv.cards || []).filter(c => ids.indexOf(c.id) >= 0);
      const nos = cards.map(c => c.card_no).filter(Boolean);
      if (!nos.length) return toast('勾选的卡没有编号', 'warn');
      const yes = await askConfirm({
        title: '标记勾选为重出',
        message: '把勾选的 ' + nos.length + ' 个编号写入项目的「重出视频编号.txt」: ' + nos.join(', ') + '。这些编号的新成片成功后会自动移除。继续?',
        okText: '标记重出',
      });
      if (!yes) return;
      const r = await callApi('bv_mark_rework', nos.join(','));
      if (bvApply(r)) { state.bv.selected = []; toast(r.msg || '已标记重出', 'success'); }
    }
    function bvExportList() {                    // 导出清单(复制成 CSV, 可直接粘到 Excel)
      const cards = state.bv.cards || [];
      if (!cards.length) return toast('还没有清单可以导出', 'warn');
      const head = '编号,状态,时长(秒),已尝试,参考图,错误,成片路径';
      const rows = cards.map(c => [
        c.card_no || '', c.status_text || c.status || '', c.duration || '',
        c.attempt || 0, (c.refs || []).map(r => r.asset_id).join('|'),
        String(c.error || '').replace(/[\r\n]+/g, ' '), c.video_path || '',
      ].map(x => '"' + String(x).replace(/"/g, '""') + '"').join(','));
      const csv = '\ufeff' + [head].concat(rows).join('\r\n');
      bvCopy(csv);
      toast('清单已复制到剪贴板(' + cards.length + ' 行, 可直接粘进 Excel)', 'success');
    }
    async function bvOpenFolder() {
      const r = await callApi('bv_open_folder');
      if (!r.ok) toast(r.msg || '打开失败', 'warn');
    }
    function bvChip(c) {
      // 注意: 主题里没有 .chip.info(原来用了它 → 卡片状态没颜色), 一律用已存在的样式类
      return { ready: 'violet', error: 'bad', queued: 'warn', running: 'run', done: 'ok',
               failed: 'bad', archive_failed: 'warn' }[c && c.status] || '';
    }
    function bvBatchLabel(b) {
      const m = { none: '尚未生成清单', ready: '清单已生成（待运行）', running: '批量运行中（失败自动重试）',
        single: '单条运行中', stopping: '正在停止自动重试（等待在跑任务收片）', stopped: '已停止自动重试',
        done: '本批运行结束' };
      return m[(b && b.status) || 'none'] || (b && b.status) || '尚未生成清单';
    }
    function bvCopy(text) {
      const t = String(text || '');
      if (!t) { toast('这里是空的, 没有可复制的内容', 'warn'); return; }
      try {
        navigator.clipboard.writeText(t).then(
          () => toast('已复制 ' + t.length + ' 个字', 'success'),
          () => toast('复制失败，请手动全选复制', 'warn'));
      } catch (e) { toast('复制失败，请手动全选复制', 'warn'); }
    }
    // ── 清单筛选 / 分页 / 勾选(第四十八批) ──
    const bvFilteredCards = computed(() => {
      const f = state.bv.filter;
      const cards = state.bv.cards || [];
      if (!f) return cards;
      if (f === 'queued') return cards.filter(c => c.status === 'queued' || c.status === 'running');
      return cards.filter(c => c.status === f);
    });
    const bvPages = computed(() => {
      const ps = Number(state.bv.pageSize) || 50;
      return Math.max(1, Math.ceil(bvFilteredCards.value.length / ps));
    });
    const bvPageCards = computed(() => {
      const ps = Number(state.bv.pageSize) || 50;
      const p = Math.min(Math.max(1, Number(state.bv.page) || 1), bvPages.value);
      return bvFilteredCards.value.slice((p - 1) * ps, p * ps);
    });
    const bvPctDone = computed(() => {
      const c = state.bv.counts || {};
      const t = Number(c.total) || 0;
      if (!t) return 0;
      return Math.round((Number(c.done) || 0) * 100 / t);
    });
    const bvLists = computed(() => ([
      { k: 'pa', t: '未成功编号（项目累计）', v: state.bv.pendingAll || '' },
      { k: 'pm', t: '待重出合并编号', v: state.bv.pendingMerge || '' },
      { k: 'rw', t: '已标记重出编号', v: state.bv.reworkList || '' },
      { k: 'pr', t: '本轮未成功编号', v: state.bv.pendingRound || '' },
    ]));
    const bvAllListsText = computed(() => bvLists.value
      .map(L => L.t + ':\n' + (L.v || '(空)')).join('\n\n'));
    function bvToggle(id) {
      const s = state.bv.selected;
      const i = s.indexOf(id);
      if (i >= 0) s.splice(i, 1); else s.push(id);
    }
    function bvToggleAll() {                     // 全选/取消本页
      const ids = bvPageCards.value.map(c => c.id);
      const s = state.bv.selected;
      const all = ids.length && ids.every(id => s.indexOf(id) >= 0);
      ids.forEach(id => { if (all) { const i = s.indexOf(id); if (i >= 0) s.splice(i, 1); } else if (s.indexOf(id) < 0) s.push(id); });
    }
    function bvFilterPick(k) {
      state.bv.filter = k || '';
      state.bv.page = 1;
    }
    function bvPageGo(p) {
      const max = bvPages.value;
      const n = Math.min(Math.max(1, Number(p) || 1), max);
      if (n === state.bv.page) return;
      state.bv.page = n;
    }
    // ── 参数模板(只存本机 localStorage, 不上服务器) ──
    function bvLoadPresets() {
      let arr = [];
      try { arr = JSON.parse(localStorage.getItem(BV_PRESET_KEY) || '[]'); }
      catch (e) { arr = []; }
      state.bv.presets = (Array.isArray(arr) && arr.length) ? arr : [];
    }
    function bvSavePresets() {
      try { localStorage.setItem(BV_PRESET_KEY, JSON.stringify(state.bv.presets || [])); }
      catch (e) { /* 无痕模式写不了, 忽略 */ }
    }
    function bvPresetSave() {
      const name = String(state.bv.presetName || '').trim();
      if (!name) return toast('先给这个模板起个名字', 'warn');
      const item = { name: name, mode: state.bv.mode, range: state.bv.range, rework: state.bv.rework,
        startNo: state.bv.startNo, count: state.bv.count, ratio: state.bv.ratio,
        retryMode: state.bv.retryMode, maxRounds: state.bv.maxRounds };
      const arr = state.bv.presets;
      const i = arr.findIndex(p => p.name === name);
      if (i >= 0) arr.splice(i, 1, item); else arr.push(item);
      bvSavePresets();
      toast('模板「' + name + '」已保存', 'success');
    }
    function bvPresetApply(p) {
      if (!p) return;
      state.bv.mode = p.mode || 'range';
      state.bv.range = p.range || '';
      state.bv.rework = p.rework || '';
      state.bv.startNo = p.startNo || '';
      state.bv.count = p.count || 20;
      state.bv.ratio = p.ratio || '16:9';
      state.bv.retryMode = p.retryMode || 'manual';
      state.bv.maxRounds = p.maxRounds || 3;
      toast('已套用模板「' + p.name + '」', 'success');
    }
    function bvPresetDel(p) {
      const arr = state.bv.presets;
      const i = arr.findIndex(x => x.name === (p && p.name));
      if (i < 0) return;
      arr.splice(i, 1);
      bvSavePresets();
      toast('模板已删除', 'success');
    }
    // ── 小说内容下载(2026-12-25 第五十二批) ──
    //   参照软件「AIGC工作台」1:1 复刻: 搜索 → 选书 → 列章节 → 下载全书(合并成 1 个 txt)
    //   → 按章拆分成每章一个文件。★ 纯本机下载, 不耗算力, 不产生任何计费项。
    const NV_STATUS_CN = { preparing: '准备中', downloading: '下载中', done: '已完成',
                           error: '失败', cancelled: '已取消' };
    const NV_STATUS_CLS = { preparing: 'warn', downloading: 'run', done: 'ok',
                            error: 'bad', cancelled: '' };
    function nvStatusCn(st) { return NV_STATUS_CN[st] || st || ''; }
    function nvStatusCls(st) { return NV_STATUS_CLS[st] || ''; }
    function nvActive(t) { return t && (t.status === 'preparing' || t.status === 'downloading'); }
    let _nvTimer = null;
    function nvTick() {
      const ts = state.nv.tasks || [];
      for (let i = 0; i < ts.length; i++) { if (nvActive(ts[i])) { nvTasks(); return; } }
    }
    async function nvEnter() {
      if (!_nvTimer) { _nvTimer = setInterval(nvTick, 1500); }
      await nvTasks();
      if (!state.nv.sources.length) {
        const r = await callApi('novel_list_sources');
        if (r && r.ok) {
          const list = (r.data && r.data.sources) || [];
          state.nv.sources = list;
          state.nv.on = list.map(s => s.key);
        }
      }
    }
    async function nvTasks() {
      const r = await callApi('novel_tasks');
      if (r && r.ok) state.nv.tasks = (r.data && r.data.tasks) || [];
      return state.nv.tasks;
    }
    function nvToggleSource(key) {
      const i = state.nv.on.indexOf(key);
      if (i >= 0) state.nv.on.splice(i, 1); else state.nv.on.push(key);
    }
    async function nvSearch() {
      const kw = String(state.nv.kw || '').trim();
      if (!kw) { toast('先填书名或作者', 'warn'); return; }
      state.nv.searching = true;
      state.nv.err = '';
      state.nv.msg = '';
      try {
        const r = await callApi('novel_search', kw, 1, state.nv.on.join(','));
        if (r && r.ok) {
          state.nv.results = (r.data && r.data.items) || [];
          state.nv.sel = [];
          state.nv.msg = state.nv.results.length
            ? ('搜到 ' + state.nv.results.length + ' 条')
            : '没搜到, 换个关键词或换个书源';
        } else {
          state.nv.err = (r && r.msg) || '搜索失败';
        }
      } finally { state.nv.searching = false; }
    }
    function nvToggleResult(i) {
      const s = state.nv.sel;
      const p = s.indexOf(i);
      if (p >= 0) s.splice(p, 1); else s.push(i);
    }
    function nvToggleAllResults() {
      const n = state.nv.results.length;
      state.nv.sel = (state.nv.sel.length === n && n) ? [] : state.nv.results.map((_, i) => i);
    }
    async function nvPickBook(i) {
      const b = state.nv.results[i];
      if (!b) return;
      state.nv.cur = b;
      state.nv.chapters = [];
      state.nv.chSel = [];
      state.nv.preview = null;
      await nvLoadChapters();
    }
    async function nvLoadChapters() {
      const b = state.nv.cur;
      if (!b) return;
      state.nv.chLoading = true;
      state.nv.err = '';
      try {
        const r = await callApi('novel_list_chapters', b.source, b.book_id, b.url || '');
        if (r && r.ok) {
          state.nv.chapters = (r.data && r.data.chapters) || [];
        } else {
          state.nv.err = (r && r.msg) || '取章节失败';
        }
      } finally { state.nv.chLoading = false; }
    }
    function nvToggleChapter(i) {
      const s = state.nv.chSel;
      const p = s.indexOf(i);
      if (p >= 0) s.splice(p, 1); else s.push(i);
    }
    async function nvPreviewChapter(i) {
      const c = state.nv.chapters[i];
      if (!c) return;
      state.nv.previewLoading = true;
      try {
        const r = await callApi('novel_read_chapter', state.nv.cur.source, c);
        if (r && r.ok) {
          state.nv.preview = { title: c.title, text: (r.data && r.data.text) || '' };
        } else {
          state.nv.err = (r && r.msg) || '读章失败';
        }
      } finally { state.nv.previewLoading = false; }
    }
    async function nvStartDownload(list) {
      const b = state.nv.cur;
      if (!b) { toast('先选一本书', 'warn'); return; }
      const chs = Array.isArray(list) && list.length ? list : state.nv.chapters;
      if (!chs.length) { toast('没有可下载的章节', 'warn'); return; }
      const r = await callApi('novel_download', b.source, {
        book_id: b.book_id, title: b.title, author: b.author,
        url: b.url, source_name: b.source_name }, chs);
      if (r && r.ok) {
        state.nv.msg = '下载任务已发起, 进度见下方「下载任务」';
        await nvTasks();
      } else {
        state.nv.err = (r && r.msg) || '发起下载失败';
      }
    }
    function nvDownloadBook() { nvStartDownload(null); }
    function nvDownloadSelectedChapters() {
      const idx = state.nv.chSel;
      if (!idx.length) { toast('先勾选章节', 'warn'); return; }
      const list = idx.map(i => state.nv.chapters[i]).filter(Boolean);
      nvStartDownload(list);
    }
    async function nvDownloadSelected() {
      const idx = state.nv.sel;
      if (!idx.length) { toast('先勾选要下载的书', 'warn'); return; }
      const b = state.nv.results[idx[0]];
      if (!b) return;
      state.nv.cur = b;
      await nvStartDownload(null);
    }
    async function nvCancelTask(id) {
      const r = await callApi('novel_cancel', id);
      if (r && r.ok) { await nvTasks(); } else { toast((r && r.msg) || '取消失败', 'warn'); }
    }
    async function nvRemoveTask(id) {
      const r = await callApi('novel_task_remove', id);
      if (r && r.ok) { await nvTasks(); } else { toast((r && r.msg) || '删除失败', 'warn'); }
    }
    async function nvClearDone() {
      const r = await callApi('novel_tasks_clear_done');
      if (r && r.ok) { await nvTasks(); } else { toast((r && r.msg) || '清空失败', 'warn'); }
    }
    async function nvRevealTask(t) {
      if (!t || !t.file) return;
      const r = await callApi('novel_reveal_file', t.file);
      if (r && !r.ok) toast((r && r.msg) || '打不开这个位置', 'warn');
    }
    async function nvRetryFailed(t) {
      const r = await callApi('novel_task_patch', t.id, 'retry_failed');
      if (r && r.ok) { state.nv.msg = r.msg || '开始补章重试'; await nvTasks(); }
      else { toast((r && r.msg) || '补章重试失败', 'warn'); }
    }
    function nvPickSplitTask(t) {
      state.nv.splitTask = t;
      state.nv.splitPreview = null;
      state.nv.splitStart = '';
      state.nv.splitEnd = '';
    }
    async function nvSplitPreview() {
      const t = state.nv.splitTask;
      if (!t || !t.file) { toast('先选一个已下载的 txt', 'warn'); return; }
      const r = await callApi('novel_split_preview', t.file);
      if (r && r.ok) {
        state.nv.splitPreview = (r.data && r.data.chapters) || [];
        state.nv.msg = '这份 txt 共 ' + state.nv.splitPreview.length + ' 章';
      } else {
        state.nv.err = (r && r.msg) || '读不了这个 txt';
      }
    }
    async function nvSplit() {
      const t = state.nv.splitTask;
      if (!t || !t.file) { toast('先选一个已下载的 txt', 'warn'); return; }
      const r = await callApi('novel_split', t.file,
        Number(state.nv.splitStart) || 0, Number(state.nv.splitEnd) || 0, t.title || '');
      if (r && r.ok) { state.nv.msg = '拆分任务已发起'; await nvTasks(); }
      else { state.nv.err = (r && r.msg) || '发起拆分失败'; }
    }
    // ── 视频反推剧本(2026-12-25, 第五十批) ─────────────────────────────
    // 参照软件 AIGC 工作台同款: 本地视频 → 压缩上传 → 多模态模型反推剧本。
    // 阶段: preparing → probing → compressing → uploading → model → done
    // 限制: 视频 ≤ 50MB, 只支持 mp4/mov/avi/mkv/webm(校验在桥层做)
    const VREV_STAGE_CN = {
      preparing: '准备中', probing: '识别视频', compressing: '压缩视频',
      uploading: '上传视频', model: 'AI 反推剧本', done: '反推完成',
      failed: '反推失败', canceled: '已取消',
    };
    function vrevStageText() {
      return VREV_STAGE_CN[state.vrev.stage] || '处理中';
    }
    // 算力角标: 价没到位时 powerFee 只写「扣算力」, 不写具体金额(项目硬规矩)
    function vrevFee() {
      return powerFee('ai_vrev', 1, '');
    }
    const vrevModelOptions = computed(() => {
      const c = state.vrev.cfg || {};
      const list = c.models || [];
      return list.map(m => ({ value: m, label: m }));
    });
    function vrevFmtSize(bytes) {
      const n = Number(bytes || 0);
      if (!n) return '大小未知';
      return n >= 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
    }
    function vrevFmtDur(sec) {
      return Math.max(0, Math.round(Number(sec || 0))) + ' 秒';
    }
    async function vrevEnter() {
      const v = state.vrev;
      if (!v.inited) {
        v.inited = true;
        try {
          const r = await callApi('vrev_config');
          if (r.ok) {
            v.cfg = r.data || {};
            if (!v.model && v.cfg.default_model) v.model = v.cfg.default_model;
            if (!v.model && v.cfg.models && v.cfg.models.length) v.model = v.cfg.models[0];
          }
        } catch (e) { /* 桥没就绪: 页面照常显示 */ }
        loadPowerSummary();
      }
      vrevHistory();
    }
    async function vrevPickVideo() {
      const v = state.vrev;
      if (v.running) return toast('正在反推中, 先取消再选视频', 'warn');
      const r = await callApi('vrev_pick_video');
      if (!r.ok) return toast(r.msg || '选择视频失败', 'error');
      const it = (r.data && r.data.item) || null;
      if (!it) return;
      const p = await callApi('vrev_probe', it.path);
      if (!p.ok) return toast(p.msg || '视频识别失败', 'error');
      const d = p.data || {};
      v.file = {
        path: it.path, name: it.name, size: it.size,
        duration: d.duration || 0, width: d.width || 0, height: d.height || 0,
      };
      v.result = '';
      v.editId = 0;
      v.err = '';
      toast('已选择「' + it.name + '」', 'success');
    }
    async function vrevRun() {
      const v = state.vrev;
      if (v.running) return toast('已有任务在跑', 'warn');
      if (!v.file || !v.file.path) return toast('请先选择视频', 'warn');
      const r = await callApi('vrev_run', v.file.path, v.model || '');
      if (!r.ok) return toast(r.msg || '发起失败', 'error');
      v.running = true;
      v.stage = 'preparing';
      v.pct = 0;
      v.msg = '正在准备…';
      v.err = '';
      v.result = '';
      v.editId = 0;
    }
    async function vrevCancel() {
      const r = await callApi('vrev_cancel');
      if (!r.ok) return toast(r.msg || '取消失败', 'error');
      state.vrev.running = false;
      toast('已取消', 'info');
    }
    async function vrevStatus() {
      // 兜底轮询: 事件推送丢了也能把进度补回来(页面不在前台时事件可能丢)
      const r = await callApi('vrev_status');
      if (r.ok && r.data) vrevOnEvent(r.data);
    }
    function vrevOnEvent(p) {
      const v = state.vrev;
      if (!p) return;
      if (p.stage) v.stage = p.stage;
      if (typeof p.pct === 'number') v.pct = p.pct;
      if (p.msg) v.msg = p.msg;
      const st = p.status || '';
      if (st === 'done') {
        v.running = false;
        v.stage = 'done';
        v.pct = 100;
        v.result = p.text || '';
        v.resultId = p.id || 0;
        toast('视频反推剧本完成', 'success');
        vrevHistory();
      } else if (st === 'failed') {
        v.running = false;
        v.stage = 'failed';
        v.err = p.msg || '反推失败';
        toast(v.err, 'error');
      } else if (st === 'canceled') {
        v.running = false;
        v.stage = 'canceled';
        toast('已取消', 'info');
      }
    }
    async function vrevHistory() {
      const v = state.vrev;
      v.histLoading = true;
      try {
        const r = await callApi('vrev_history');
        v.hist = (r.ok && r.data && r.data.items) || [];
      } catch (e) {
        v.hist = [];
      }
      v.histLoading = false;
    }
    function vrevHistOpen(rec) {
      const v = state.vrev;
      v.result = rec.text || '';
      v.resultId = rec.id || 0;
      v.editId = rec.id || 0;
      v.file = {
        path: rec.file_path || rec.filePath || '',
        name: rec.file_name || rec.fileName || '',
        size: 0, duration: 0, width: 0, height: 0,
      };
      toast('已载入「' + (v.file.name || '记录') + '」, 可直接改后保存', 'info');
    }
    async function vrevHistSave() {
      const v = state.vrev;
      if (!v.editId) return toast('没有正在编辑的记录', 'warn');
      const r = await callApi('vrev_history_update', v.editId, v.result || '');
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('已保存修改', 'success');
      v.editId = 0;
      vrevHistory();
    }
    function vrevHistCancelEdit() {
      state.vrev.editId = 0;
      state.vrev.result = '';
    }
    async function vrevHistDel(rec) {
      const yes = await askConfirm({
        title: '删除反推记录',
        message: '确定删除「' + (rec.file_name || rec.fileName || '这条记录') + '」?',
        okText: '删除', danger: true,
      });
      if (!yes) return;
      const r = await callApi('vrev_history_remove', rec.id);
      if (!r.ok) return toast(r.msg || '删除失败', 'error');
      if (state.vrev.editId === rec.id) {
        state.vrev.editId = 0;
        state.vrev.result = '';
      }
      vrevHistory();
    }
    async function vrevHistClear() {
      const yes = await askConfirm({
        title: '清空反推记录',
        message: '将清空全部反推记录(不可恢复), 继续?',
        okText: '清空', danger: true,
      });
      if (!yes) return;
      const r = await callApi('vrev_history_clear');
      if (!r.ok) return toast(r.msg || '清空失败', 'error');
      state.vrev.hist = [];
      toast('已清空', 'success');
    }
    async function vrevSaveScript() {
      const v = state.vrev;
      if (!v.result) return toast('没有可保存的剧本', 'warn');
      const r = await callApi('vrev_save_script', v.result, (v.file && v.file.name) || '');
      if (!r.ok) return toast(r.msg || '保存失败', 'error');
      toast('已保存到工作台: ' + ((r.data && r.data.path) || ''), 'success');
    }
    async function vrevCopy() {
      const v = state.vrev;
      if (!v.result) return toast('没有可复制的剧本', 'warn');
      (await copyText(v.result))
        ? toast('剧本已复制', 'success')
        : toast('复制失败, 请手动选中复制', 'warn');
    }
    function vrevAgain() {
      const v = state.vrev;
      v.result = '';
      v.editId = 0;
      if (!v.file || !v.file.path) return toast('请先选择视频', 'warn');
      vrevRun();
    }

    return { ...toRefs(state), memberActive, memberLockOn, memberPerm, dlEta, greeting, freeFeatures, accountOptions, imageRatioOptions, videoRatioOptions, aiRatioOptions,
             // 2026-12-25(第五十二批): 小说内容下载 —— 模板用到的必须在 setup() return 里暴露,
             //   否则模板渲染报错白屏(前端老坑: 2026-12-13 / 12-17 / 12-21 各踩过一次)
             nvEnter, nvTasks, nvStatusCn, nvStatusCls, nvActive, nvToggleSource, nvSearch,
             nvToggleResult, nvToggleAllResults, nvPickBook, nvLoadChapters, nvToggleChapter,
             nvPreviewChapter, nvDownloadBook, nvDownloadSelected, nvDownloadSelectedChapters,
             nvCancelTask, nvRemoveTask, nvClearDone, nvRevealTask, nvRetryFailed,
             nvPickSplitTask, nvSplit, nvSplitPreview,
             xcdhPresetOptions, loadXcdhPresets, loadXcdhSub, xcdhSubOpen, xcdhSubBuy, navLabel, navVisible,
             navBadge, loadNavBadges,
             // 2026-12-23(第三十七批): navGroupClick 以前没挂到 setup 返回值 ——
             //   模板里它是 undefined, 点一级菜单直接 "navGroupClick is not a function",
             //   客户侧表现: 侧栏分组一个都展不开(全站子菜单都进不去)。
             navGroupClick,
             xcdhMaxImg, xcdhOptRun, xcdhOptGoAcc, xcdhOptDone,
             xcdhPolishRun, xcdhPolishDone, xcdhMats, xcdhSixSection, xcdhIsSix,
             xcdhOptOverlay, xcdhOptOverlayBack,
             xcdhLint, xcdhLintRun, xcdhLintFix, xcdhLintFixApply, xcdhLintApplyAll, xcdhAccept,
             xcdhStyleOptions,
             xcdhOptimize, xcdhTplOpen, xcdhTplPick, xcdhTplApply, xcdhPromptFix, xcdhFixApply,
             xcdhTplList: (typeof XCDH_TEMPLATES !== 'undefined' ? XCDH_TEMPLATES : []),
             fsgActs, fsgFields, FSG_ACTIONS, FSG_FIELDS, fsgAct, fsgCustomPage,
             engAccOptions, engHealthyAccCount, engSelAccWarn,
             // 豆包批量视频(2026-12-15, 2026-12-24 重写)
             bvRefresh, bvPickProject, bvPickPrompts, bvPickAssets, bvBuild, bvStart, bvStop, bvRetryPrepare, bvMarkRework, bvOpenFolder, bvCreateSample, bvChip, bvBatchLabel, bvCopy,
             bvStartAll, bvMarkSelected, bvExportList, bvToggle, bvToggleAll, bvFilterPick, bvPageGo,
             bvPresetSave, bvPresetApply, bvPresetDel, bvLoadPresets,
             bvFilters: BV_FILTERS, bvPctDone, bvPages, bvPageCards, bvLists, bvAllListsText,
             aiBatchCount,
             prodNowmFiles, prodWmFiles, prodText, fmtWait, taskChip, localFileUrl,
             toast, toastIcon, toastIcoName, doLogin, doRegister, doLogout, doRedeem, doChangePwd, refreshMe,
             backToLogin, openRedeem, doUpdate, updateOpenInstaller, updateOpenFolder, retryUpdate, exportDiagnose, openTutorial, tutPrev, tutNext, goPage, pageTitle,
             toggleGroup, groupHasOn, navOn,
             openMonitor, openLogFolder, pickDownloadDir, loadDownloadDir,
             startBrowserLogin,
             openAccount, accStatus, accHealthTip, toggleAccountScreen, toggleAccountFull, loadAccounts,
             captchaConfirm, captchaClose, captchaRetract,
             // fsg(豆包飞书账号)模块
             fsgCall, fsgEnter, fsgLoadAccounts, fsgLoadTasks, fsgLoadSettings,
             fsgDo, fsgImportAccount, fsgCheckAccount, fsgDeleteAccount, fsgExportCookies,
             fsgWebLogin, fsgWebCancel, fsgBringFront, fsgSubmitVideo,
             fsgTaskPoll, fsgTaskRescue, fsgOfficeConfirm, fsgOfficeActionBar, fsgMaterialConfirm,
             fsgTaskStatus, fsgAdding,
             fsgOfficeSelectMode,
             fsgSelfCheck, fsgLoadDashboard, fsgLoadProxies, fsgLoadRescue, fsgLoadChat,
             fsgLoadStory, fsgLoadScript, fsgNewChat, fsgSendChat, fsgSubmitImage,
             fsgCanvasExec, fsgProxyFetch, fsgRescueSave, fsgStoryCreate, fsgStoryOrganize,
             fsgStoryApply, fsgScriptSend, fsgLoadBatch, fsgNewBatch, fsgOpenBatch,
             fsgBatchTemplate, fsgBatchAppend, fsgLoadVoice, fsgVoiceSaveRole, fsgLoadLibrary,
             fsgNewLibrary, fsgLoadOffice, fsgOfficeDetect, fsgLoadTutorial,
              fsgLoadStudio, fsgStudioExtract, fsgStudioSaveAsset, fsgVoiceGenerated, fsgLoadCanvasLocal,
             fsgLoadAccounts, fsgLoadTranscript, fsgLoadVoice, fsgLoadStory,
             fsgLoadScript, fsgLoadDashboard,
             fsgCanvasServeStart, fsgCanvasServeStop,
             loadWork, loadTypeTasks, loadMoreTypeTasks, loadWorkStats, addTypeTask, openTaskView,
             openFailView, failSummary, failDoubaoReply, copyFailDetail,
             copyChatView, copyRow, delTask, clearTypeTasks, cancelTask, retryTask, resumeAccount,
             edRetryOpen, edRetryType, edRetryCancel, edRetrySubmit,
             statusChip, accName, fmtResult, resultOf, revealTaskFile, revealWmTask,
             novelTpls, novelGenres, legalTpls, legalDocTypes,
             novelTplDesc, legalTplDesc,
             delAccount, startQrLogin, qrClosed, importCookie, revealDownloads, revealFile,
             pickRefImages, removeRefImage, pickDhAsset, removeDhAsset,
             promptRefPageOn, promptCaretSave,
             // ── 引入素材(2026-12-02) ──
             assetCtxForm, assetCtxCanvas, assetOpen, assetClose, assetInsert,
             assetItems, assetLibLoad, assetLibFiltered, assetPickCur, assetPickLib, assetPickLocal,
             assetAtItems, assetPickAt,
             cvTaSet,
             h3PickMedia, h3RemoveMedia, h3Size,
             // ── RB工作流(2026-12-13): 模板要用到的必须从 setup() return 暴露, 否则渲染报错白屏
             rbPlatformOf, rbPlatformHint, rbNeedsPaste, rbHasBrowser, rbStatusOf, rbClaimGift,
             rbPoolStatus, rbBrowserLogin, rbLogin, rbRemoveAcc, rbSyncAcc,
             rbHealthCheck, rbHealthOf, rbHealthChip, rbRelogin,
             loadRbAccounts, loadRbConfig, rbTaskAccount, rbUsableAccounts, rbAccUsageText, rbAccDailyText, rbSetAccLimit,
             // 2026-12-23: 「健康」两态 + 「每日上限」编辑交互
             //   (新加的模板函数必须在 setup() return 里暴露, 否则渲染报错白屏)
             rbStateText, rbStateCls,
             rbAccLimitEditing, rbAccLimitDraft, rbAccLimitEdit, rbAccLimitDraftSet,
             rbAccLimitCancel, rbAccLimitSave,
             // RB国内版任务画布(2026-12-14) rbSelfcheck, loadRbPresets, rbPreset, rbOptRun, rbCanvasSubmit, rbCanvasTick,
             loadRbPresets,
             // 2026-12-17 修: 模板用到的这些必须在 setup() return 里暴露, 否则渲染报错白屏
             accName, accStatus, assetAtItems, assetCtxCanvas, assetCtxForm, assetItems, assetLibFiltered, assetLibLoad, bvBatchLabel, failDoubaoReply, failSummary, fmtResult, fsgLoadProxies, fsgLoadStudio, fsgTaskStatus, fsgWebCancel, fsgWebLogin, groupHasOn, h3Size, loadRbConfig, navLabel, rbHealthChip, rbHealthOf, rbPlatformHint, rbPreset, rbStateNote, rbStatusOf, resultOf, statusChip, tutNext,
             rbClaimAllGifts, rbProjects, rbSelectProject, rbNewProject, rbRemoveProject,
             rbQualities, rbTaskPreset, rbFormPickImages, rbFormPickVideos, rbFormPickAudios,
             rbFormMaxImages, rbFormMaxVideos, rbFormMaxAudios, rbFormHasPrompt, rbFormMaterialHint,
             // 2026-12-24(第四十七批): 台词化脚本(口播 / 带货)—— 模板要用, 必须从 setup() 暴露
             rbFormScriptFields, rbFormHasScript, rbFormScriptRules, rbScriptSet, rbScriptBuild,
             rbScriptTrim, rbScriptVoice, rbScriptBudget, rbScriptCuts, rbScriptTimeStr,
             rbScriptCutsText, rbScriptMissing, rbScriptOver, rbScriptPromptHasLines, rbFormTemplateBtnText,
             // 2026-12-24(第五十一批): 字幕逐镜句 / 台词实需时长 / 时长贴合
             rbFormSubtitleLine, rbScriptNeedSec, rbScriptFitDuration,
             // 2026-12-24(第四十八批): 字段模板 / 提示词模板库 / 字幕开关
             rbScriptTplOptions, rbScriptTplCurrent, rbScriptTplPick, rbScriptSyncFields,
             rbFormPromptTpls, rbFormPromptTplOptions, rbFormPromptTpl, rbPromptTplPick,
             rbFormSubtitleOn, rbFormSubtitleToggle, rbFormSubtitleText, rbFormSubtitleDefault,
             assetCtxRb, rbFormRemoveAsset,
             rbPageKind, isRbFormPage, isRbVideoPage, rbFormPresets, rbFormPresetSync, rbFormTasks,
             rbFormPlatform, rbFormFree, rbTaskPlatform,
             rbTaskKind, rbPixelEq, rbMpNumber, rbScaleOf, rbFormPresetRows,
             isRbTask, rbFailInfo, failAccName,
             rbFormDurations, rbFormHasAspect, rbFormSyncPreset, rbFormPickRatio,
             rbFormTemplate, rbFormSmartPrompt, rbFormSubmit, rbFormReset, rbEdRetryOpen,
             rbMats, rbPromptFix, rbPromptOptRun, rbPromptPolishRun,
             rbPromptOptDone, rbPromptPolishDone, rbPromptLintRun,
             rbCanvasLoad, rbCanvasSave, rbNewList, rbNewGroup, rbRemoveGroup, rbAssetToGroup,
             rbWs, rbProject, rbItems, rbAssets, rbGroups,
             rbLists, rbGroupsOf, rbFilesOf, rbAddAsset, rbAssetToCanvas, rbNewShot, rbRemoveNode,
             rbSelect, rbNode, rbAsset, rbNodeAssets, rbToggleRef, rbNodeDragStart, rbStageDragStart,
             rbZoom, rbZoomFit, rbSetView, rbPreview, rbPreviewClose, rbPromptTemplate, rbDirectorSend,
             rbDirectorApply,
             RB_RATIOS, RB_RESOLUTIONS, RB_PLATFORM_NAME, RB_RES_TIERS, RB_RES_SHORT,
             scrRbPresetOptions,
             askConfirm, confirmResolve, fmtTime, fmtDur,
             // 2026-12-21(审查): 模板要用到这些, 必须从 setup() return 暴露,
             //   否则模板里绑到 undefined → 点击无反应或渲染报错白屏。
             typePromptMax, xcdhPresetTip, failNext, retryLabel, retryHint, ljEstCost,
             genLockOpen, genLockSet, genLockClose, genLockBack,
             sbStepNow, sbGoPrev, sbSplitCount,
             // 2026-12-22(第十一批): 全站统一的流程条 / 跨页接力
             cvNow, setHandoff, handoffClose, flowPhaseName, flowFee, FLOW_MAIN, pageMain, mainGo,
             // 2026-12-22(第十七批): 算力消耗标识(按钮上写明"本次一共扣多少算力")
             powerUnit, powerCost, powerFee, powerPriceKnown, typePageFee, shortFee,
             sbAiFee, sbImgFee, sbOrchFee, sbShotsTodoCount, sbAssetImgTodo, sbAssetStat, sbAssetsOnly, sbOrchImgTodo, sbFfTodo,
             cvAiFee, cvImgFee, cvImgFeeShort, dsdFeeBadge, dsdOneShotFee, remakeFeeBadge, engSelCost,
             // 2026-12-22(第十二批): 比例统一(画布级全片比例 / 作品级比例锁定)
             cvRatioOpts: CV_RATIO_OPTS, sbRatioLocked, sbRatioCn, sbRatioLockTip,
             rbCanvasSubmit, rbCanvasTick, rbOptRun, loadRbTasks,
             loadPowerSummary, loadPowerLogs, powerLogReset, powerBizText, powerAiText, powerPrice,
             // 2026-12-23(第四十三批): 单价文案(价没到不写金额) / 基准价对比 / 个人中心自动刷新
             powerPriceText, powerEstText, powerBaseNote, powerAutoRefresh,
             // 2026-12-20: 云端视频模型族(时长档位下拉/统一取值)
             ljDurOpts, ljIs, ljDur, ljUnit, LJ_ENG,
             rkxLoading, rkxStageText, rkxFramePct, rkxElapsedText, rkxHistRows, rkxHistPages,
             rkxEnter, rkxHistory, rkxPickVideo, rkxClearSession,
             rkxRunBackground, rkxJobList, rkxJobTimerOn, rkxJobTick,
             rkxJobEngines, rkxJobType, rkxJobStatus, rkxJobElapsed,
             rkxJobBack, rkxJobCancel, rkxJobDelete, rkxJobRetry, rkxJobUse,
             rkxUseAutoSubmit, rkxJobCurrent, rkxJobStageText, rkxJobStageMsg,
             rkxJobProgress, rkxJobElapsedText, rkxJobActive, rkxJobRunningCount,
             rkxFrameStatus, rkxFrameTs, rkxUseOpen, rkxUseGo,
             rkxRecThumb, rkxHistOpen, rkxHistDel, rkxAbandonIfNeeded, rkxToSb,
             // ── 批量复刻(2026-11-16, 2026-11-19 多平台化) ──
             rkxBatchOkCount, rkxBatchFailCount, rkxBatchRunning, rkxBatchHasInput,
             rkxModeSwitch, rkxBatchEnter, rkxBatchList, rkxBatchParse, rkxBatchToggleSel, rkxBatchClear, rkxBatchStart,
             rkxTokenAdd, rkxTokenRemove, rkxTokenPaste,
             rkxBatchCancel, rkxBatchDelete, rkxBatchToggle,
             rkxBatchSec, rkxBatchStatus, rkxBatchItChip, rkxBatchRunningItem,
             // ── 视频反推剧本(2026-12-25, 第五十批) ──
             vrevEnter, vrevPickVideo, vrevRun, vrevCancel, vrevStatus,
             vrevOnEvent, vrevStageText, vrevFee, vrevModelOptions,
             vrevFmtSize, vrevFmtDur,
             vrevHistory, vrevHistOpen, vrevHistSave, vrevHistCancelEdit,
             vrevHistDel, vrevHistClear, vrevSaveScript, vrevCopy, vrevAgain,
             // ── 短视频解析(2026-11-18) ──
             svpPlat, svpParse, svpToggleSel, svpToggleAll, svpClear, svpOnPaste,
             svpDownload, svpCancelDownload, svpOpenFolder,
             svpHist, svpHistGo, svpOpenHist, svpRedownload,
             svpKindOf, svpSec, svpSizeB, svpItChip,
             // ── 无限画布(2026-11-05) ──
             cvEnter, cvStageDown, cvWheel, cvHeadDown, cvZoom, cvZoomReset,
             cvAddNode, cvDelNode, cvDupNode, cvMoveNode, cvFold, cvLayout,
             cvTouch, cvMetaChange, cvSetDuration,
             cvPickImages, cvRemoveImg,
             cvAddChar, cvDelChar, cvPickCharImg, cvRmCharImg, cvTouchChar,
             cvToggleChar, cvCharOn,
             cvUndo, cvRedo, cvMarkDirty, cvSave,
             cvOpenList, cvListOpenItem, cvListDelItem, cvListApplyVideo,
             cvMoreToggle, cvMoreClose,
             cvOpenNew, cvCreateCanvas, cvReady,
             cvAiOpen, cvAiRun, cvAiUse,
             cvPreview, cvLaunch, cvCopyPrompt, cvImgSrc, cvListTime,
             cvBatchPublish,
             cvEdges, cvSegs, cvCanUndo, cvCanRedo, cvStatText, cvImgIndex,
             cvThumbNo, cvBudget,
             cvStyleOpen, cvStylePick, cvStyleSave, CV_STYLES,
             cvShotImage, cvRmShotImage, cvTryShot,
             cvTplOpen, cvTplUse, cvTplDur,
             // ── 视频模板库(2026-11-12) ──
             vtEnter, vtReload, vtRows, vtOpen, vtRewrite, vtGo, vtCoverFail, vtTipsClose,
             engSelClose, engSelPick,
             // ── 视频拼接(2026-11-14) ──
             mgEnter, mgPick, mgThumbOf, mgRemove, mgClear, mgDragStart, mgDrop, mgDragEnd,
             mgStart, mgJobs, mgPageGo, mgCancel, mgDelete, mgPickAsset, mgClearAsset,
             mgFmtSize, mgFmtDur, mgTotalText, mgModeText, mgModeChip, mgStatus, mgHasRunning,
             mgRecipeText,
             // ── 文案智能体(2026-11-17) ──
             copyTpls, copyStyles, copyTplDesc,
             // ── 智能字幕/视频切片/视频工具箱(2026-11-17) ──
             toolKinds: TOOL_KINDS, toolKindCn: TOOL_KIND_CN,
             toolEnter, tsJobs, tsPageGo, tsPick, tsClearFile, tsLoadThumb, tsModelDl,
             tsStart, tsCancel, tsDelete, tsRefreshStatus,
             tsFmtSize, tsStatus, tsResultText, tsOpenOut, tsHasOut, tsOutSize,
             tsCanJy, tsExportJy,
             tsKindCn,
             tsHasRunning, tsRunningCn, tsIsAudio,
             // ── 第四十八批: 视频工具箱重写 ──
             tsFilters: TS_FILTERS, tsMultiRemove, tsMultiClear, tsEngineReady,
             tsBuildParams, tsValidateParams, tsFileIsAudio, tsRetry,
             tsOutDir, tsOpenOutDir, tsTabPick, tsSaveTabMem, tsLoadTabMem,
             tsPresetSave, tsPresetApply, tsPresetDel, tsFilterPick,
             tsQueueStop, tsQueuePoll, tsPollStart, tsPollStop,
             // ── 剧本模式(2026-11-18, 移植 test10) ──
             scrMode, scrPanelOn,
             scrSwitchMode, scrModeHint, scrRows, scrEpSummary, scrList,
             scrOverlay, scrOverlayBack,
             scrScriptStatus, scrEpStatus, scrImgStatus, scrCsText,
             scrOpenDetail, scrCloseDetail, scrCreateAuto, scrCreateManual,
             scrStartSplit, scrStartCharSheet, scrRequeueCharImg, scrSaveGen,
             scrCharVariant, scrCharSetPath,
             scrGenEpisode, scrBatchSubmit, scrTodoCount, scrAddEpisode, scrEditEpOpen, scrEditEpSave,
             scrRowTodo, scrRowBatchSubmit,
             scrDelEpisode, scrMetaOpen, scrMetaSave, scrDelete, scrMerge,
             scrPlayVideo,
             // ── 剧本分镜工作台(2026-11-18) ──
             sbSizes: SB_SIZES, sbCameras: SB_CAMERAS, sbSizeOpts: SB_SIZE_OPTS,
             sbCamOpts: SB_CAM_OPTS, sbKindCn: SB_KIND_CN, sbStatusCn: SB_STATUS_CN,
             sbPrevFrame: SB_PREV_FRAME, sbRatioOpts: SB_RATIO_OPTS,
             sbStylePresets: SB_STYLE_PRESETS, sbAssetTpls: SB_ASSET_TPLS,
             sbSplitOpen, sbSplitGo, sbSplitPreview, sbMatchAssetsAll, sbGenAssetImages,
             sbGenOneAssetImage, sbAssetTplPick, sbCheckGo,
              sbEnter, sbList, sbProjOpen, sbProjSave, sbOpen, sbLoadDetail,
              sbSeriesLoad, sbSeriesFilter, sbSeriesOpen, sbSeriesSave, sbSeriesDel,
              sbSeriesOpts, sbScriptOpts, sbScriptHint, sbScriptsLoad,
              sbSeriesOvLoad, sbSeriesOvOpen, sbSeriesOvBack, sbSeriesOvCreate,
              sbSeriesNext, sbSeriesFocusNew, sbSeriesStats,
              sbSeriesCtx, sbGoSeriesOvCur, sbGoSeriesOv, sbGoSeriesOvNew,
              sbSeriesOvRename, sbSeriesOvRenameSave, sbSeriesOvDel,
              sbSeriesOvNewEp, sbSeriesPct, sbEpOpen, sbEpOrch,
              sbSeriesSpecLoad, sbSeriesSpecSave, sbSeriesSpecChip,
              sbSeriesPickChanged,
              sbSeriesMerge, sbSeriesVideoCount, scrToStoryboard,
              scrToSeriesOpen, scrToSeriesGo,
              sbSeriesOrchStart, sbSeriesOrchStop, sbSeriesOrchPoll,
              sbSeriesExportStart, sbSeriesExportPoll, sbSeriesExportOpenPath,
              sbSiblingsLoad, sbSiblingGo, sbSiblingMove,
             sbBackList, sbDel, sbProjSaveHead, sbScriptOpen,
             sbReverseOpen, sbGridCompose, drEnter, drOnEvent, drPickSrc, drPickOut, drScan, drAnalyze, drPoll, drRun, drCancel,
             drResetOpts, drPickSticker, drOpenPath, drOpenOut, drDur,
             drPickFisFile, drFisPlan, drFisRun, drFilterOpts: DR_FILTERS,
             sbAssetsOf, sbAssetOpen, sbAssetSave, sbAssetDel, sbAssetPickImg,
             sbPromptOpen, sbPromptPick, sbPromptNew, sbPromptSave, sbPromptDel,
             sbPromptApply, sbPromptExport, sbPromptImport,
             sbLoadProfiles, sbPromptGroup, sbPromptRows, sbPromptBuiltin, sbPromptCommonName,
             sbPromptCopy, sbPromptApplySeries, sbSeriesCtxId,
             sbSeriesThemeOpen, sbThemeGroups, sbThemeApplied, sbSeriesThemeApply, sbThemeOpts,
             sbSegOpen, sbSegPreview, sbSegPickFile, sbSegLoadCurrent, sbSegImport,
             sbVariantOpen, sbVariantNew, sbVariantSave, sbVariantEdit, sbVariantDel,
             sbVariantGenImg, sbVariantPickImg, sbVariantLockIdentity, sbVariantRange,
              sbThumb, sbVThumb, sbShotRefsOf, sbNextNo, sbShotAssets, sbViewModeSet,
             sbGridsLoad, sbGridOfShot, sbSeriesStages, sbSeriesTodo,
             sbShotOpen, sbShotSave, sbShotDel, sbShotMove,
             sbShotAssetToggle, sbShotAssetBind,
             sbPickRefField, sbInsertRef, sbShotPickRefs, sbShotRemoveRef,
             sbShotAddRefCard, sbShotRmRefCard,
             sbFirstFrame, sbFfRedo, sbFfClear, sbFfPick, sbFirstFrameAll,
             sbCmItems, sbCmOpen, sbCmDo, sbCmClose,
             sbSelToggle, sbSelCount, sbSelAll, sbSelClear, sbSelFf, sbSelDel,
             sbPromptBatchOpen, sbPromptBatchRun,
             sbLibImportOpen, sbLibFiltered, sbLibToggle, sbLibSelCount, sbLibAll, sbLibImportGo,
             sbAiOpen, sbAiRun, sbAiPick,
             sbShotVideo, sbShotsVideoAll, sbShotPlay, sbRevealShot, sbRevealDraft, sbShotVidLabel,
              sbOrchOpen, sbOrchStart, sbOrchStop, sbOrchPct, sbOrchEngLabel,
              sbOrchCfgOpen, sbOrchCfgClose, sbOrchCfgGo, sbOrchCfgCost,
             sbJyOpen, sbJyPickRoot, sbJySaveRoot, sbJyExport,
             sbTick, sbTickSoon, sbOnEvent,
             sbDurText,
             // ── 短剧/漫剧(2026-11-19, JingpinAI 同源移植) ──
             mnStatusMap: MN_STATUS_CN, mnChMap: MN_CH_CN,
             mnKindMap: MN_KIND_CN, mnPresets: MN_PRESET_OPTS,
             mnEnter, mnNovels, mnNewOpen, mnEditOpen, mnSave,
             mnOpen, mnBack, mnDetail, mnDel,
             mnBlueprint, mnBpOpen, mnBpSave, mnBpReparse, mnPreviewScript,
             mnChOpen, mnChSave, mnChDel, mnChGen,
             mnGenInfo, mnGenHide,
             mnStartAll, mnStopAuto, mnExport, mnMkOpen, mnMkSave,
             mnNextAssets, mnNextClose,
             mnFlowSteps, mnGlossary, mnGoSb, mnGoSplit,
             mnWorks, mnWorksOpen, mnWorksDel,
             mnLib, mnLibOpen, mnLibSave, mnLibDel, mnLibImg,
             mnLibEnter,
             mnLibWorks, mnLibPickWork, libWorkStyle, libWorkName,
             mnLibToggle, mnLibSelCount, mnLibToProjOpen, mnLibToProjGo,
             mnLibImport, mnLibPullOpen, mnLibPull,
             mnLibImgTodo, mnLibGenOne, mnLibGenAll,
             mnStatusCn, mnChCn, mnKindCn, mnNovelOpts, mnPresetName,
             mnTick, mnOnEvent,
             // ── 短剧向导(2026-11-25, 带货/探店短剧 3 步向导) ──
             dsdModes: DSD_MODES, tdsModes: TDS_MODES, dsdDurations: DSD_DURATIONS,
             dsdEnter, dsdKindCn, dsdModeList, dsdModeCn, dsdDurCn, dsdDurShots, dsdTitlePh,
             // 2026-12-22(第十批): 状态条 / 步骤跳转 / 切换与重来的确认
             dsdNow, dsdFee, dsdGoStep, dsdAskSwitch, dsdResetAsk, dsdModePick,
             dsdPickImages, dsdRemoveImage, dsdRecognize,
             dsdGenerate, dsdDelShot, dsdAddShot, dsdShotPrompt,
             dsdClampSec, dsdBalanceSecs, dsdModeRec, dsdPointTpls, dsdAddPoint,
             dsdOneShot,
             dsdTotalSeconds, dsdApplySb, dsdPublish, dsdReset,
             dsdBusy, dsdVoStat, dsdCopyVo, dsdExportCsv, dsdRefText, dsdValidateShots, dsdResetFields,
             // 2026-12-25(第五十三批): 第二代新增(队列 / 历史 / 导出 / 步骤条)
             dsdStepList, dsdStepDone, dsdRatios: DSD2_RATIOS,
             dsdBatchStart, dsdBatchLoop, dsdBatchCancel, dsdBatchRetry, dsdBatchClear,
             dsdRefreshQueue,
             dsdDoneCount, dsdFailedCount, dsdQueuePct, dsdStatusCn, dsdItemById,
             dsdExportTxt, dsdHistLoad, dsdHistSetKind, dsdHistOpen, dsdHistDelete, dsdHistRetry,
             dsdHistTime, dsdValidatePlan, dsdParamsHint, dsdParamsDirection, dsdPlanParams,             cvHasChars, cvDurOf, cvTotal, cvMaxImgs,
             // ── 漫剧工作台(2026-12-24, 四步流水线) ──
             mdStyles, mdStyleName, mdAstCn, mdBatchCn, mdShotCn, mdMergeCn,
             mdRunning, mdRunText, mdEngOpts, mdEngCur, mdEngNote,
             mdEnter, mdOverview, mdOpen, mdBack, mdDetail, mdDetailSoon,
             mdCreateOpen, mdCreateMode, mdPickScriptFile, mdCreate,
             mdKindCn, mdCreateTitle, mdLibSync,
             mdProjectSave, mdProjectDel, mdStopAll,
             mdAssets, mdAstImgStat, mdAnyRun,
             mdAssetsStart, mdAssetsStop, mdAssetsImgStart, mdAssetsImgStop,
             mdAssetPick, mdAssetNeedToggle, mdAssetImgOne, mdAssetDel, mdAssetThumb,
             // 2026-12-25(第五十五批): 分步 Tab / 全局 loading / 豆包闸 / 手动归纳 / 分页
             mdSteps, mdAssetKinds, mdGoStep, mdStepTitle, mdStepDone, mdStepRun,
             mdStepCls, mdStepState, mdImgRunning, mdAssetImgOpts, mdNeedImgCount,
             mdImgDoneCount, mdLockOpen, mdLockSet, mdLockClose, mdLockBack,
             mdDbCheck, mdDbGoBind, mdManualOpen, mdManualSave, mdAccOptions, mdAccKey,
             mdSourceInfo,
             // 2026-12-25(第五十七批): 本镜资产绑定 + 提示词预览 + 忽略缺图
             mdAssetNameSet, mdNameKnown, mdShotBind, mdShotBindText,
             mdShotPromptOpen, mdShotDlgClose, mdShotIgnore,
             mdShotsIgnoreState, mdShotsIgnoreToggle,
             mdPageSize, mdPages, mdProjectsPage,
             mdBatches, mdShots, mdSbStart, mdSbStop, mdSbReset,
             mdPrecheck, mdVideoStart, mdVideoStop, mdShotRetry, mdShotReveal,
             mdMergeHistory, mdDoneShots, mdMergeStart, mdMergeReveal, mdFmtDur,
             mdTick, mdOnEvent };
  },
});

/* ── 自研组件 ─────────────────────────────────────────────── */
// x-ico: 内置线性 SVG 图标(lucide 风, stroke=currentColor)
app.component('x-ico', {
  props: { n: String, s: { type: [Number, String], default: 18 } },
  computed: { markup() { return ICO[this.n] || ''; } },
  template: `<svg class="x-ico" :width="s" :height="s" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"
    v-html="markup"></svg>`,
});

// x-modal: 玻璃对话框(渐变顶条 + 缩放入场)
app.component('x-modal', {
  props: {
    modelValue: Boolean, title: String,
    width: { type: [Number, String], default: 460 },
    topVh: { type: [Number, String], default: '' },
    locked: { type: Boolean, default: false },   // true 时点遮罩/✕ 不可关闭(升级中防误关)
    z: { type: [Number, String], default: '' },  // 遮罩层级(默认 CSS 90; 叠加弹窗传 120+)
  },
  emits: ['update:modelValue', 'closed'],
  computed: {
    styleW() { return { width: (typeof this.width === 'number' ? this.width + 'px' : this.width) }; },
    stylePos() { return this.topVh !== '' ? { alignItems: 'flex-start', paddingTop: this.topVh + 'vh' } : {}; },
    styleZ() { return this.z === '' ? {} : { zIndex: Number(this.z) || 120 }; },
  },
  watch: { modelValue(v) { if (!v) this.$emit('closed'); } },
  // 2026-12-22(第十五批): Esc 关弹窗 —— 全站弹窗统一行为, 不用每次都去够右上角的 ✕。
  //   locked 的弹窗(升级中/跑批中)仍然不关, 防止误触中断正在跑的活。
  mounted() {
    this._onKey = (e) => {
      if (e.key === 'Escape' && this.modelValue && !this.locked) {
        this.$emit('update:modelValue', false);
      }
    };
    document.addEventListener('keydown', this._onKey);
  },
  beforeDestroy() { if (this._onKey) document.removeEventListener('keydown', this._onKey); },
  template: `
  <transition name="v">
    <div v-if="modelValue" class="modal-mask" :style="[stylePos, styleZ]" @mousedown.self="!locked && $emit('update:modelValue', false)">
      <div class="modal" :style="styleW">
        <div class="modal-hd">
          <span class="tt"><slot name="title">{{ title }}</slot></span>
          <button class="modal-x" v-if="!locked" @click="$emit('update:modelValue', false)">✕</button>
        </div>
        <div class="modal-bd"><slot></slot></div>
        <div class="modal-ft" v-if="$slots.footer"><slot name="footer"></slot></div>
      </div>
    </div>
  </transition>`,
});

// x-select: 自定义下拉(单选/多选+上限/可清空)
// 弹层 Teleport 到 body + fixed 视口定位 + 上下自动翻转 + 滚动跟随:
// 根治在 .modal(overflow:hidden)/.panel(backdrop-filter 产生包含块)内下拉被裁剪
// 导致"下拉看不见/读不到数据"的问题(素材库从作品收藏、规划章数等弹窗同根因)。
app.component('x-select', {
  props: {
    modelValue: { type: [String, Number, Array], default: '' },
    options: { type: Array, default: () => [] },
    placeholder: { type: String, default: '请选择' },
    clearable: Boolean,
    multiple: Boolean,
    limit: { type: Number, default: 0 },
  },
  emits: ['update:modelValue'],
  data() { return { open: false, popStyle: null }; },
  computed: {
    singleLabel() {
      const hit = this.options.find(o => String(o.value) === String(this.modelValue));
      return hit ? hit.label : '';
    },
    chips() {
      if (!this.multiple || !Array.isArray(this.modelValue)) return [];
      return this.options.filter(o => this.modelValue.includes(o.value));
    },
    hasValue() { return this.multiple ? (Array.isArray(this.modelValue) && this.modelValue.length > 0)
                                     : !(this.modelValue === '' || this.modelValue == null); },
  },
  methods: {
    async toggle() {
      this.open = !this.open;
      if (this.open) {
        this._doc = (e) => {
          if (!this.$el.contains(e.target) && !(this.$refs.pop && this.$refs.pop.contains(e.target)))
            this.open = false;
        };
        setTimeout(() => document.addEventListener('mousedown', this._doc), 0);
        await this.$nextTick();
        this.placePop();
        this._onRepos = () => this.placePop();
        window.addEventListener('resize', this._onRepos);
        document.addEventListener('scroll', this._onRepos, true);
      } else this.teardown();
    },
    placePop() {
      const pop = this.$refs.pop, btn = this.$el && this.$el.querySelector('.xsel-btn');
      if (!pop || !btn) return;
      const r = btn.getBoundingClientRect();
      const need = pop.scrollHeight + 12;
      const down = window.innerHeight - r.bottom - 8, up = r.top - 8;
      const st = { position: 'fixed', left: r.left + 'px', width: r.width + 'px',
                   right: 'auto', zIndex: 110 };
      if (down >= Math.min(need, 160) || down >= up) {
        st.top = (r.bottom + 6) + 'px';
        st.bottom = 'auto';
        st.maxHeight = Math.max(90, Math.min(262, down)) + 'px';
      } else {
        st.top = 'auto';
        st.bottom = (window.innerHeight - r.top + 6) + 'px';
        st.maxHeight = Math.max(90, Math.min(262, up)) + 'px';
      }
      this.popStyle = st;
    },
    teardown() {
      this.popStyle = null;
      if (this._doc) { document.removeEventListener('mousedown', this._doc); this._doc = null; }
      if (this._onRepos) {
        window.removeEventListener('resize', this._onRepos);
        document.removeEventListener('scroll', this._onRepos, true);
        this._onRepos = null;
      }
    },
    pick(opt) {
      if (this.multiple) {
        const arr = Array.isArray(this.modelValue) ? [...this.modelValue] : [];
        const i = arr.indexOf(opt.value);
        if (i >= 0) arr.splice(i, 1);
        else {
          if (this.limit && arr.length >= this.limit) {
            if (window.__novaToast) window.__novaToast('最多选 ' + this.limit + ' 个', 'warn');
            return;
          }
          arr.push(opt.value);
        }
        this.$emit('update:modelValue', arr);
      } else {
        this.$emit('update:modelValue', opt.value);
        this.open = false;
        this.teardown();
      }
    },
    clear(e) {
      e.stopPropagation();
      this.$emit('update:modelValue', this.multiple ? [] : '');
    },
  },
  unmounted() { this.teardown(); },
  template: `
  <div class="xsel" :class="{open}">
    <button type="button" class="xsel-btn" @click="toggle">
      <template v-if="multiple">
        <template v-if="chips.length">
          <span v-for="c in chips.slice(0, 3)" :key="c.value" class="chip violet">{{ c.label }}</span>
          <span v-if="chips.length > 3" class="val dim">+{{ chips.length - 3 }}</span>
        </template>
        <span v-else class="val ph">{{ placeholder }}</span>
      </template>
      <template v-else>
        <span class="val" :class="{ph: !hasValue}">{{ hasValue ? singleLabel : placeholder }}</span>
      </template>
      <span v-if="clearable && hasValue" class="arw" style="cursor:pointer" @click.stop="clear">✕</span>
      <span v-else class="arw">▼</span>
    </button>
    <teleport to="body">
      <div v-if="open" ref="pop" class="xsel-pop" :style="popStyle">
        <div v-for="o in options" :key="o.value" class="xsel-opt"
             :class="{on: multiple ? (Array.isArray(modelValue) && modelValue.includes(o.value)) : String(o.value)===String(modelValue)}"
             @click="pick(o)">
          <span>{{ o.label }}</span>
        </div>
        <div v-if="!options.length" class="xsel-opt dim" style="cursor:default">暂无可选项</div>
      </div>
    </teleport>
  </div>`,
});

// x-seg: 分段选择(单选胶囊)
app.component('x-seg', {
  props: {
    modelValue: { type: [String, Number], default: '' },
    options: { type: Array, default: () => [] },
  },
  emits: ['update:modelValue'],
  template: `
  <div class="seg">
    <button v-for="o in options" :key="o.value" type="button" class="seg-i"
            :class="{on: String(o.value)===String(modelValue), warm: String(o.value)===String(modelValue) && options.length===2}"
            @click="$emit('update:modelValue', o.value)">{{ o.label }}</button>
  </div>`,
});

// ── 全局异常兜底(2026-12-11) ─────────────────────────────────────
// 竞品有「灰屏自愈」: 检测到页面渲染异常就提示 + 自动修。本项目等价做法:
// ① Vue 组件内异常 → errorHandler 捕获, 弹提示并给「重新加载」按钮
// ② 未捕获的 Promise / 资源异常 → window.onerror / unhandledrejection
// ③ 异常文案落到本机日志(诊断包能带走), 不吞异常只做兜底
let __lastFatal = '';
function __fatal(msg) {
  const s = String(msg || '').slice(0, 300);
  if (!s || s === __lastFatal) return;      // 同一个异常别刷屏
  __lastFatal = s;
  try {
    const v = document.querySelector('#app').__vue_app__;
    const vm = v && v._container && v._container._vnode && v._container._vnode.component
      && v._container._vnode.component.proxy;
    if (vm && vm.toast) vm.toast('界面出了点问题: ' + s.slice(0, 80), 'error');
  } catch (e) { /* 提示不了就算了, 别再抛 */ }
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.log_client_error) {
      window.pywebview.api.log_client_error(s);
    }
  } catch (e) { /* 桥没就绪就算了 */ }
}
app.config.errorHandler = function (err, vm, info) {
  __fatal((err && (err.message || err)) || info || '未知异常');
  // 原样再抛给浏览器控制台, 便于开发期定位(生产环境控制台不可见, 无副作用)
  try { console.error('[vue-error]', err, info); } catch (e) { /* noop */ }
};
window.addEventListener('unhandledrejection', function (ev) {
  const r = ev && ev.reason;
  __fatal((r && (r.message || r)) || '未处理的异步异常');
});
window.addEventListener('error', function (ev) {
  // 资源加载失败(图片/接口)不算致命, 不打断用户
  if (ev && ev.target && ev.target !== window) return;
  __fatal((ev && ev.message) || '脚本异常');
});

app.mount('#app');

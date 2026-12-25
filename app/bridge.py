# -*- coding: utf-8 -*-
"""pywebview js_api 总桥: 前端通过 window.pywebview.api.xxx 调用, 一律返回 dict。

约定: {ok, msg, data} / 失败 {ok:false, msg, kicked?}
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from . import account_health, chain, local_jobs, logcenter, paths, quality, queue_manager, script_orch, video_merge, win_notify
from . import vrev as vrev_mod
from . import asset_library, douyin_parse, manga_presets, novel_orch
from . import batch_video
from . import drama_engine
from . import jianying_draft as jianying_draft_mod
from . import remake_batch as remake_batch_mod
from . import remake_jobs as remake_jobs_mod  # P50-RKJOB
from . import storyboard_store as storyboard_store_mod
from . import sb_orch as sb_orch_mod
from . import sb_series_orch as sb_series_orch_mod
from . import sb_series_export as sb_series_export_mod
from . import sv_parse as sv_parse_mod
from . import svparse_store as svparse_store_mod
from . import md_orch
from . import dsd_batch as dsd_batch_mod
from . import novel_dl as novel_dl_mod
from .api_client import ApiClient, ApiError, KickedError
from .auth_service import AuthService
from .engine import captcha as captcha_mod
from .engine import captcha_gate as captcha_gate_mod
from .engine import ai_image as ai_image_mod
from .engine import collector, doubao_auth, runner as runner_mod
from .engine.manager import AccountManager
from .fail_reporter import FailReporter, summarize
from .machine import device_id, device_name

# 云端视频模型族(2026-12-20): engine → 任务类型 / 显示名 / 参考图上限
#   h3s25=云端Seedance 2.5 / h3s26=云端Seedance 2.6 / happywan=云端HappyWan / pixverse=云端PixVerse V7
#   (与 app/ui/app.js 的 LJ_ENG 表、服务端 t15_ai_lj_cfg 同口径)
LJ_ENGINE_TYPE = {'h3': 'ai_h3', 'h3s': 'ai_h3s', 'h3s25': 'ai_h3s25',
                  'h3s26': 'ai_h3s26', 'happywan': 'ai_happywan', 'pixverse': 'ai_pixverse'}
LJ_ENGINE_NAME = {'h3': 'H3', 'h3s': 'Seedance2.0', 'h3s25': 'Seedance2.5',
                  'h3s26': 'Seedance2.6', 'happywan': 'HappyWan', 'pixverse': 'PixVerseV7'}
LJ_ENGINE_REF_IMG_MAX = {'h3s25': 10, 'h3s26': 10, 'happywan': 50, 'pixverse': 30}


def engine_logger(tag: str):
    """引擎日志通道: stdout + 滚动文件双写(2026-10-28 修复落盘失效)。

    打包版(GUI 子系统)没有控制台, print 全丢 → 排障只能靠这份文件。
    严重 bug(1.0.31 引入, 1.0.36 及之前全部中招): 落盘分支引用了未定义的 msg,
    NameError 被 except 吞掉 → engine.log 从未写过一行, 用户报障时无日志可查。
    现统一走 logcenter 的滚动日志(client.log, 每日轮转留 14 天, 线程安全),
    文件路径 %LOCALAPPDATA%\\doubaoClient\\logs\\client.log。
    """
    file_log = logcenter.log_fn(tag)

    def _log(*args):
        text = ' '.join(str(a) for a in args)
        # 兼容引擎里 (tag, msg) 与 (msg) 两种调用习惯(1.0.31 qr_login 双参调用
        # 曾触发 TypeError 直接打断扫码流程)
        # 2026-10-31(用户实测 1.0.58 问题1): print 在 Windows GBK 控制台遇到 emoji
        # (豆包回复里的 ✅)抛 UnicodeEncodeError 曾把整条任务炸成失败 —— 日志失败
        # 绝不允许影响任务, print 全链路套兜底(main.py 已全局 reconfigure, 这里双保险)
        try:
            print('[%s] %s' % (tag, text), flush=True)
        except Exception:
            try:
                import sys as _sys
                enc = getattr(_sys.stdout, 'encoding', None) or 'ascii'
                _sys.stdout.write(('[%s] %s' % (tag, text)).encode(
                    enc, 'replace').decode(enc, 'replace') + '\n')
            except Exception:
                pass
        try:
            file_log(text)
        except Exception:  # noqa: BLE001 日志失败绝不影响业务
            pass
        # 全链路采集(2026-11-12): 引擎各模块日志 tee 入当前任务链路 —— 排障复盘用。
        # 无任务上下文(调度线程/启动期)时 chain.add 按 thread-local 判空静默丢弃, 零开销
        try:
            chain.thread_log(text)
        except Exception:  # noqa: BLE001 链路采集失败绝不影响业务
            pass
    return _log


# bridge 自身日志(统一进滚动文件, 2026-10-28 排查日志补齐)
bridge_log = logcenter.log_fn('bridge')
# 升级链路独立 tag(2026-11-06): 1.0.89 升级死循环排障时发现整条链路零日志
# —— 下载/校验/拉起/退出全程无痕, 只能靠猜。独立 [update] tag 方便 grep。
update_log = logcenter.log_fn('update')

# AI绘图批量出图单次上限(2026-11-13): 服务端生成 30 次/小时, 留足单发余量
AI_IMAGE_BATCH_MAX = 10

# 启动预热最多打开几个账号的浏览器(2026-11-29 性能):
# 每个账号常驻一个 Chromium(约 150~300MB), 全部打开会把内存/CPU 吃满
# → 客户反馈"账号多起来软件卡、启动慢"。只预热最近用过的这些, 其余账号
# 等任务派发时现开(该路径本来就有兜底), 账号线程与 profile 都保留。
PREWARM_MAX_ACCOUNTS = 6

# ── 升级安装期全局互斥(2026-11-23 修复升级死循环) ──
# 根因(1.0.150 用户真实日志实锤): 安装器拉起后 1~2s 就 taskkill 旧客户端(下载后
# 文件缓存还热, payload 解压极快), 客户端「已写升级标记」之后的日志全部丢失;
# 而 228MB 覆盖安装要 1~3 分钟, 用户见程序"自己关了"就手动重开旧版 exe →
# 旧进程重新锁住 {app}\*.exe → 安装器复制文件失败/被中止 → 重开仍是旧版 →
# 又提示升级, 循环往复。对策: 安装器生命周期内持有一把命名互斥体(setup.iss
# SetupMutex), 旧版客户端启动时(main.py)与再拉安装器前(_install_and_launch)
# 都先探测它, 存在=安装进行中, 明确提示并退出, 绝不产生新的文件锁。
# 名称必须与 installer/setup.iss 的 SetupMutex 完全一致。
SETUP_MUTEX_NAME = 'DoubaoClient-Setup-Mutex-9A6F2C41'


def setup_mutex_held() -> bool:
    """安装器是否正在运行(Inno SetupMutex 存在)。探测失败一律按"未在安装"
    处理(宁可放行, 不能把正常启动挡死)。"""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        SYNCHRONIZE = 0x00100000
        h = ctypes.windll.kernel32.OpenMutexW(SYNCHRONIZE, False, SETUP_MUTEX_NAME)
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
            return True
    except Exception:  # noqa: BLE001 探测异常不阻断启动
        pass
    return False

# ── 菜单名自定义(2026-11-12): 远程配置 nav_labels 覆盖 EXE 左侧菜单文案 ──
# 服务端 settings.client_config(.agent_{id} 覆盖).nav_labels = {菜单key: 自定义名};
# 键白名单与服务端 Clientcfg::NAV_LABEL_KEYS 对齐(2026-11-25 补 dsd/tds/ai_dh 与 5 个
# grp_* 分组键共 30 项), 空缺键前端回退内置默认名。
# 2026-11-25 修复"分组改名不生效": 此表此前漏掉 grp_* 五键 → _sanitize_nav_labels 把
# 代理后台存的分组名当未知键丢弃, 前端永远收不到分组覆盖。
NAV_LABEL_DEFAULTS = {
    'home': '工作台', 'profile': '个人中心', 'accs': '豆包账号', 'chat': '豆包对话',
    'copywriter': '文案智能体', 'novel': '小说智能体', 'legal': '法务智能体',
    'image': '豆包图片', 'video': '豆包视频', 'merge': '视频拼接',
    # 2026-12-20: 豆包批量视频(客户端 2026-12-15 新增)—— 之前漏在白名单外,
    # 代理后台改这个名字会被当未知键丢掉 → "改了名 exe 没生效"
    'bv': '豆包批量视频',
    'subtitle': '智能字幕', 'slice': '视频切片', 'tools': '视频工具箱',
    'drama': '短剧二创',
    'remake': '爆品复刻', 'svparse': '短视频解析', 'canvas': '分镜画布',
    # 2026-12-23(第四十一批): 与服务端 NAV_TREE / 客户端 NAV_LABELS / state.nav 同步
    #   ——「一部剧」立成唯一主线, 组内按流程编号排序
    # 2026-12-25(第五十六批): 「短剧/漫剧制作」组解散, 只留一级项 manga;
    #   ①一部剧总控台 / ③单集工作台 / ④角色场景道具 暂时下线(页面代码保留),
    #   键从白名单移除 = 代理后台改不到这几个名字(它们已不在侧栏里)。
    'manga': '写小说/剧本',
    # 2026-12-25(第五十批): 漫剧工作台从「短剧/漫剧制作」完全拆出, 提为独立顶级菜单 ——
    #   白名单漏键 = 代理后台改这个名字会被 _sanitize_nav_labels 丢掉 → "改了名 exe 没生效"
    #   名字 8 字(≤ _sanitize_nav_labels 的 10 字上限, 不会被静默截断)
    'workbench': '短剧/漫剧工作台',
    'dsd': '带货短剧', 'tds': '探店短剧', 'vtpl': '视频模板', 'vrev': '视频反推剧本',

    # 2026-12-25(第五十二批): 小说内容下载(独立顶级菜单, 不跟 manga 页混)
    'novel_dl': '小说内容下载',
    'ai_image': 'AI绘图', 'ai_dh': 'AI数字人', 'ai_music': 'AI音乐',
    'ai_h3': '云端Minimax-H3', 'ai_h3s': '云端Seedance 2.0 fast',
    'ai_h3s25': '云端Seedance 2.5',
    # 2026-12-20: 云端视频中转新增 3 个视频模型
    'ai_h3s26': '云端Seedance 2.6', 'ai_happywan': '云端HappyWan', 'ai_pixverse': '云端PixVerse V7',
    'grp_create': '豆包创作专区', 'grp_tools': '视频工具',
    'grp_asset': '素材灵感', 'grp_ai': 'AI 应用',
    # 2026-12-06(无限量视频/图片专区): 中转通道
    'ai_xcdh': 'H3 视频专区', 'ai_xcdh_img': 'H3 图片专区', 'grp_xcdh': '云端无限量专区',
    # 2026-12-08(视频专区-排队多): 中转通道
    'ai_agnes': '视频专区-排队多',
    # 2026-12-10(视频专区-豆包): 豆包VIP通道, 直连豆包画布, 不占豆包账号
    'ai_db_guest': '视频专区-豆包',
    # 2026-12-13(RB工作流): 一级分组 + 二级菜单
    # (与服务端 Clientcfg::NAV_LABEL_KEYS 一一对应, 漏键 = 代理后台改这些名字不生效)
    # 2026-12-19: 分组改名「RB无限量专区」; RH国际/爱思/Vidu/工作流库/任务与日志
    #             五个菜单下线 → 白名单同步删键
    #             (前端不认的键留在白名单里 = fsg 菜单改名门禁直接失败, 构建挂)
    'grp_rb': 'RB 工作流专区',
    'rb_cn': 'RB国内版账号',
    # 2026-12-19: RB国内版任务拆成「RB任务-视频 / RB任务-图片」两个菜单
    'rb_video': 'RB任务-视频', 'rb_image': 'RB任务-图片',
    # 2026-12-22: RB国际版(RunningHub 国际版 runninghub.ai)—— 流程与国内版完全一致
    'rb_intl': 'RB国际版账号',
    'rb_intl_video': 'RB国际版-视频', 'rb_intl_image': 'RB国际版-图片',
    # 2026-12-05 补: 飞书账号模块(2026-12-04 才并入菜单)的 21 个键
    # (含 grp_fsg 分组名 / fsg_proxy 代理池 / grp_dsd)——
    # 之前漏在白名单外, 代理后台改了名就被 _sanitize_nav_labels 当未知键丢掉,
    # 前端永远收不到 → "改了名字 exe 没生效"。
    'grp_dsd': '带货/探店短剧',
    # 2026-12-22(第十批 菜单归拢): 「短剧/漫剧制作」分组(组内: 短剧/漫剧 / 剧本分镜 / 剧本资产库)
    'grp_fsg': '飞书账号',
    'fsg_dashboard': '工作台',
    'fsg_accounts': '账号管理',
    'fsg_generate': '视频生成',
    'fsg_generate_image': '图片生成',
    'fsg_tasks': '任务列表',
    'fsg_chat': '豆包对话',
    'fsg_storyboard': '故事工坊',
    'fsg_canvas': '无限画布',
    'fsg_script_chat': '剧本拆分镜',
    'fsg_proxy': '代理池',
    'fsg_rescue': '救援配置',
    'fsg_transcript': '文案提取',
    'fsg_license': '授权',
    'fsg_settings': '设置',
    'fsg_batch': '批量队列',
    'fsg_voice': '配音与口型',
    'fsg_library': '素材库/任务库',
    'fsg_office': '办公(飞书)投递',
    'fsg_tutorial': '使用教程',
}


def _sanitize_nav_labels(raw) -> dict:
    """远程 nav_labels 清洗: 只认已知菜单键的非空字符串值, 单名限 10 字; 无效输入 → {}。"""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        if k in NAV_LABEL_DEFAULTS and isinstance(v, str):
            v = v.strip()
            if v:
                out[k] = v[:10]
    return out


# ── 菜单显示/隐藏(2026-12-20): 代理后台「EXE菜单名称自定义」可对客户隐藏菜单 ──
# 白名单 = 左侧栏菜单键(一级+二级, 51 项), 与服务端 Clientcfg::navSidebarKeys() 一一对应。
# 页头名(fsg_* 等 20 项)不在侧栏, 不能隐藏。
NAV_SIDEBAR_KEYS = frozenset({
    'home', 'profile', 'accs', 'manga',
    'grp_xcdh', 'ai_xcdh', 'ai_agnes', 'ai_xcdh_img',
    'grp_fsg', 'fsg_canvas',
    'grp_rb', 'rb_cn', 'rb_video', 'rb_image',
    'rb_intl', 'rb_intl_video', 'rb_intl_image',
    'grp_dsd', 'dsd', 'tds',
    # 2026-12-25(第五十二批): 小说内容下载(顶级菜单项, 代理后台可隐藏)
    'novel_dl',
    'grp_create', 'chat', 'copywriter', 'novel', 'legal', 'image', 'video', 'bv',
    'canvas',
    # 2026-12-25(第五十批): 短剧/漫剧工作台独立顶级菜单(与服务端 navSidebarKeys 一一对应)
    'workbench',
    'grp_tools', 'merge', 'drama', 'subtitle', 'slice', 'tools',
    'grp_asset', 'remake', 'svparse', 'vtpl', 'vrev',

    'grp_ai', 'ai_image', 'ai_music', 'ai_h3', 'ai_h3s', 'ai_h3s25', 'ai_h3s26',
    'ai_happywan', 'ai_pixverse',
})


# ── 老菜单结构 → 新结构(2026-12-22 第十批 菜单归拢) ──
# 老结构: 顶层有 manga / manga_lib, 另有组 grp_sb(内含 canvas + sb)
# 新结构: manga / sb / manga_lib 都在 grp_drama 组里, canvas 提为顶层
# 代理后台存过的老排序/老隐藏项在这里翻译 —— 不翻译的话会被"陌生键一律丢掉"整个清空,
# 客户侧栏顺序就悄悄恢复默认了(代理 13 / 23 存过老排序)。
def _nav_order_legacy_fix(raw):
    """老 nav_order → 新结构(清洗之前做; 已是新结构则原样返回)"""
    if not isinstance(raw, dict):
        return raw
    top = raw.get('top')
    groups = raw.get('groups')
    if not isinstance(top, (list, tuple)):
        return raw
    tops = [k.strip() for k in top if isinstance(k, str) and k.strip()]
    if 'grp_drama' in tops:
        # 2026-12-25(第五十六批): grp_drama 组已解散(只剩一级项 manga)。
        #   代理后台存过的老排序里组位 → 换成 manga, 位置沿用, 别让老客户侧栏乱序。
        new_top = []
        for k in tops:
            if k == 'grp_drama':
                if 'manga' not in new_top:
                    new_top.append('manga')
                continue
            new_top.append(k)
        out = dict(raw)
        out['top'] = new_top
        groups = raw.get('groups')
        if isinstance(groups, dict):
            ng = {}
            for gk, lst in groups.items():
                if gk == 'grp_drama':
                    continue            # 组没了, 组内子项也不再是子项
                ng[gk] = [x.strip() for x in lst if isinstance(x, str) and x.strip()]
            out['groups'] = ng
        return out
    new_top = []
    for k in tops:
        if k == 'manga':
            new_top.append('manga')     # 老一级项 → 现在仍是一级项(位置沿用)
        elif k == 'manga_lib':
            continue                    # 老一级项 → 已下线
        elif k == 'grp_sb':
            new_top.append('canvas')     # 老分组 → 新一级项(位置沿用)
        else:
            new_top.append(k)
    new_groups = {}
    if isinstance(groups, dict):
        for gk, lst in groups.items():
            if not isinstance(gk, str) or not isinstance(lst, (list, tuple)):
                continue
            gk = gk.strip()
            if gk == 'grp_sb':
                continue                # 老分组的子项(canvas 已在顶层, sb 并进 grp_drama)
            new_groups[gk] = [x.strip() for x in lst if isinstance(x, str) and x.strip()]
    out = dict(raw)
    out['top'] = new_top
    out['groups'] = new_groups
    return out


def _nav_hidden_legacy_fix(raw):
    """老 nav_hidden → 新结构: 老键 grp_sb(整组 canvas+sb 隐藏) → 分别隐藏 canvas 与 sb"""
    if not isinstance(raw, (list, tuple)):
        return raw
    out = []
    for k in raw:
        if not isinstance(k, str):
            continue
        k = k.strip()
        if k == 'grp_sb':
            out.append('canvas')
            out.append('sb')
            continue
        out.append(k)
    return out


def _sanitize_nav_order(raw) -> dict:
    """远程 nav_order 清洗: 顶层顺序 + 各分组子项顺序, 只认侧栏菜单键; 无效输入 → {}."""
    raw = _nav_order_legacy_fix(raw)
    if not isinstance(raw, dict):
        return {}
    out = {'top': [], 'groups': {}}
    top = raw.get('top')
    if isinstance(top, (list, tuple)):
        for k in top:
            if not isinstance(k, str):
                continue
            k = k.strip()
            if k in NAV_SIDEBAR_KEYS and k not in out['top']:
                out['top'].append(k)
    groups = raw.get('groups')
    if isinstance(groups, dict):
        for gk, lst in groups.items():
            if not isinstance(gk, str) or not isinstance(lst, (list, tuple)):
                continue
            g = []
            for k in lst:
                if not isinstance(k, str):
                    continue
                k = k.strip()
                if k in NAV_SIDEBAR_KEYS and k not in g:
                    g.append(k)
            if g:
                out['groups'][gk] = g
    return out if (out['top'] or out['groups']) else {}


def _sanitize_nav_hidden(raw) -> list:
    """远程 nav_hidden 清洗: 只认侧栏菜单键, 去重保序; 非法输入 → []。"""
    raw = _nav_hidden_legacy_fix(raw)
    if not isinstance(raw, (list, tuple)):
        return []
    out = []
    for k in raw:
        if not isinstance(k, str):
            continue
        k = k.strip()
        if k and k in NAV_SIDEBAR_KEYS and k not in out:
            out.append(k)
    return out


_SNIFF_MEDIA_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.avif', '.mp4')


def _url_media_ext(url, default: str = '') -> str:
    """URL 路径后缀 → 扩展名(用于展示名猜测; 无后缀返回 default)。"""
    path = str(url or '').split('?', 1)[0].split('#', 1)[0]
    ext = os.path.splitext(path)[1].lower()
    return ext if ext in _SNIFF_MEDIA_EXTS else default


def _sniff_media_ext(path: str) -> str:
    """按文件头识别真实媒体格式 → 扩展名(小红书图 URL 普遍不带后缀)。"""
    try:
        with open(path, 'rb') as fp:
            head = fp.read(16)
    except OSError:
        return ''
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return '.webp'
    if head[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if head[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if head[:4] == b'GIF8':
        return '.gif'
    if head[4:8] == b'ftyp':
        return '.mp4'
    if head[:4] == b'\x1aE\xdf\xa3':
        return '.webm'
    return ''


# ── 在线升级安装目录(第三十九批): 首次装到哪, 自动升级就装到哪 ──
# 背景: 安装器 setup.iss 里 DefaultDirName={autopf}\doubaoClient 且 UsePreviousAppDir=no
#       → 自动升级永远装到 C:\Program Files\doubaoClient, 不管客户当初装在哪。
#       结果: 客户装在 D 盘, 升级后新版本跑到 C 盘, 快捷方式指哪边全看运气,
#             旧版本还赖在原目录 → 客户说的"升级了怎么还是旧版"。
# 改法: 客户端把"这次要装到哪"告诉安装器(/DIR=...), 目录取自本机记录的首次安装路径。
#   记录: 客户端启动时落盘(LOCALAPPDATA\doubaoClient\install_dir.txt)
#   取值: 当前主 exe 所在目录(客户就是从这儿启动的 = 实际安装目录)
#         → 记录的首次安装目录(当前目录不像安装目录时的兜底)
#         → 都没有就不传 /DIR, 让安装器用默认目录(绝不瞎猜)
INSTALL_DIR_FILE = 'install_dir.txt'


def _client_exe_dir() -> str:
    """当前运行的主 exe 所在目录(打包后 = 安装目录)。"""
    try:
        exe = os.path.abspath(sys.executable)
    except Exception:  # noqa: BLE001
        return ''
    return os.path.dirname(exe)


def _dir_has_exe(d: str) -> bool:
    """这个目录里有没有 exe —— 用它判定"这确实是个程序安装目录"。"""
    if not d or not os.path.isdir(d):
        return False
    try:
        for fn in os.listdir(d):
            if fn.lower().endswith('.exe'):
                return True
    except OSError:
        return False
    return False


def _looks_abs(d: str) -> bool:
    """是不是绝对路径(Windows 盘符/UNC; 非 Windows 上自检台架也认)。"""
    if not d:
        return False
    if os.name == 'nt':
        return os.path.isabs(d)
    # 非 Windows(自检台架)也认 POSIX 绝对路径与 Windows 盘符/UNC
    if d.startswith('/'):
        return True
    if len(d) > 2 and d[1] == ':' and d[2] in ('\\', '/'):
        return True
    return d.startswith('\\\\')


def _norm_install_dir(install_dir: str) -> str:
    """规整安装目录: 去尾部反斜杠(尾部 \ 会把引号吃掉 → Inno 解析错目录)。"""
    d = str(install_dir or '').strip().rstrip('\\')
    return d if _looks_abs(d) else ''


def install_dir_file() -> str:
    """首次安装目录的记录文件路径。"""
    try:
        return os.path.join(paths.data_dir(), INSTALL_DIR_FILE)
    except Exception:  # noqa: BLE001
        return ''


def read_install_dir() -> str:
    """读本机记录的首次安装目录(没有就是空串)。"""
    f = install_dir_file()
    if not f or not os.path.isfile(f):
        return ''
    try:
        with open(f, 'r', encoding='utf-8') as fp:
            return fp.read().strip()
    except OSError:
        return ''


def write_install_dir(d: str) -> None:
    """记录首次安装目录。"""
    d = _norm_install_dir(d)
    f = install_dir_file()
    if not d or not f:
        return
    try:
        with open(f, 'w', encoding='utf-8') as fp:
            fp.write(d)
    except OSError:
        pass


def remember_install_dir() -> str:
    """客户端启动时记下"首次安装目录"(已记且有效就不改)。

    返回记上的目录(空串 = 没记上)。
    """
    rec = read_install_dir()
    if _dir_has_exe(rec):
        return rec
    cur = _client_exe_dir()
    if _dir_has_exe(cur):
        write_install_dir(cur)
        return cur
    return rec


def resolve_install_dir() -> str:
    """自动升级要安装到的目录(空串 = 不指定, 交给安装器默认目录)。

    客户诉求(2026-12-23): 「首次安装到哪, 自动更新就安装到哪」。
    当前 exe 所在目录优先 —— 客户就是从那儿点开程序的, 那儿才是他真正在用的位置。
    """
    cur = _client_exe_dir()
    rec = read_install_dir()
    if _dir_has_exe(cur):
        if not _dir_has_exe(rec):
            write_install_dir(cur)   # 首次记录(或旧记录已失效 → 重新记)
        return cur
    if _dir_has_exe(rec):
        return rec
    return ''


def installer_dir_arg(install_dir: str = '') -> list:
    """只带 /DIR 的参数(手动安装用 —— 要显示完整向导, 不加 /SILENT)。"""
    d = _norm_install_dir(install_dir)
    return ['/DIR=' + d] if d else []


def installer_argv(install_dir: str = '') -> list:
    """静默安装参数(Popen 用; 路径含空格由 list2cmdline 自动加引号)。"""
    return ['/SILENT', '/NORESTART'] + installer_dir_arg(install_dir)


def installer_params(install_dir: str = '') -> str:
    """静默安装参数(ShellExecuteW 用的整串; /DIR 的路径必须自己加引号)。"""
    parts = ['/SILENT', '/NORESTART']
    d = _norm_install_dir(install_dir)
    if d:
        parts.append('/DIR="%s"' % d)
    return ' '.join(parts)


class Bridge:
    def __init__(self, brand: dict, dev_api_base: str = '',
                 dev_id: str = '', dev_name: str = ''):
        self._brand = brand
        # 2026-12-23(第三十九批): 首次启动就记下"安装目录" —— 自动升级要装回这里
        try:
            remember_install_dir()
        except Exception:  # noqa: BLE001 记录失败绝不阻断启动
            pass
        self._dev_id = dev_id or device_id()
        self._api = ApiClient(brand.get('api_base') or dev_api_base,
                              device_id=self._dev_id,
                              # 代理码(2026-12-21 多租户隔离): 启动即带上客户端归属代理,
                              # 之后每个请求头都带 X-Agent-Code, 服务端持续核对。
                              agent_code=str(brand.get('agent_code') or ''))
        self._auth = AuthService(
            self._api, brand, self._dev_id, dev_name or device_name(),
            on_kicked=self._on_kicked, on_membership=self._on_membership)
        self._window = None
        self._mon_window = None        # 「看看浏览器」独立浮窗(pywebview 二级窗口)
        self._mon_closed = True        # 浮窗是否已被用户关闭(关闭后下次点击重建)
        self._scratch_on_screen = False  # scratch 浏览器是否已被调到屏幕上(可操作)
        self._qr_active = False          # 扫码登录进行中(掉队检测让位)
        self._qr_gate = threading.Lock() # 扫码登录并发闸(2026-11-03): 进行中再点登录直接秒回, 不排队
        self._qr_watch_thread = None     # 扫码结束后的掉队检测线程
        self._me_cache = None
        self._me_cache_at = 0.0         # 会员缓存时间戳(60s 内不重复拉, 防过期后刷新不及时)
        self._toast_enabled = True      # 远程配置 toast_enabled 可关(默认开)
        # ── P2-5: 引擎 + 队列(登录后启动) ──
        # 扩展白名单来自品牌配置: bundled.extensions 决定加载哪些,
        # doubao_intl_default_on=False 时剔除豆包国际(默认 True, 行为不变)
        ext_names = [str(n) for n in (
            self._brand.get('extensions') or ['doubao-intl'])]
        if not self._brand.get('doubao_intl_default_on', True):
            ext_names = [n for n in ext_names if n != 'doubao-intl']
        self._engine = AccountManager(log_fn=engine_logger('engine'), ext_names=ext_names,
                                      busy_check=self._has_active_tasks)
        # 2026-11-29 性能: 账号浏览器空闲回收(多账号时每账号常驻一个 Chromium,
        # 账号一多机器内存/CPU 双双吃紧 → 客户反馈"账号多起来软件就卡")。
        # 闲置超时的账号自动释放浏览器内存, 账号线程与 profile 保留, 下次用到重开。
        self._engine.start_idle_gc()
        self._queue = queue_manager.QueueManager(
            paths.db_file(), workers_limit=3,
            log_fn=engine_logger('queue'),
            on_finish=self._on_task_finish)
        # 僵死任务(跑超 1 小时还没拿到视频)判失败后清场(2026-12-18):
        #   删掉 RH 上那条任务(RH 每号只留 ~10 条, 不删会撞建单上限) + 释放账号占位
        self._queue.stale_hook = self._on_rb_stale
        # 豆包批量视频(2026-12-15): 本地项目夹读取/编号资产匹配/分镜清单/批量入队(复用现役 video 队列)
        self._bv = batch_video.BatchEngine(
            paths.db_file(), self._queue, log_fn=engine_logger('bv'), push_fn=self._push)
        # 失败事件上报器(2026-11-09): 任务终态 failed 入队, 周期批量上报服务端,
        # 代理后台「失败数量」点开可看一句话总结 + 豆包原始返回
        self._fail_rep = FailReporter(self._api, version=str(self._brand.get('version') or ''),
                                      log_fn=engine_logger('failrep'))
        # ── 本地视频拼接(2026-11-14): 用户本机 ffmpeg 直拼, 全程不经服务器/不耗算力 ──
        # 与任务队列共用 data.db(独立 merge_jobs 表), 构造即建表+崩溃恢复(running→中断)
        self._merge = video_merge.MergeManager(
            paths.db_file(), log_fn=engine_logger('merge'), push_fn=self._push)
        # ── 本地工具箱(2026-11-17): 音频提取/消音/压缩/倍速/GIF/切片/智能字幕/文案提取
        # 全部用户本机 ffmpeg+whisper 直跑, 与拼接同范式(独立 tool_jobs 表+单并发闸+推送)
        self._tools = local_jobs.LocalJobs(
            paths.db_file(), log_fn=engine_logger('tools'), push_fn=self._push)
        # ── 剧本模式(2026-11-18, 移植 test10): 拆剧/角色归纳/定妆照/逐集生成全链路编排 ──
        # 状态落 data.db(script_scripts/script_episodes), 队列终态回调推进; 拆剧/角色
        # 归纳走 chat 任务、定妆照走 image、每集视频走 video, 全部复用现役引擎纯本地执行
        self._script = script_orch.ScriptOrch(
            paths.db_file(), self._queue,
            log_fn=engine_logger('script'), push_fn=self._push)
        self._script.set_merge(self._merge)
        # ── 短剧/漫剧制作(2026-11-19, JingpinAI 3.3.0 同源移植) ──
        # 分镜库(StoryboardStore): 此前只 import 未实例化, sb_* 接口运行时
        # AttributeError ——「新建作品没反应」的运行时根因, 此处补挂。
        self._sb = storyboard_store_mod.StoryboardStore(
            paths.db_file(), log_fn=engine_logger('sb'))
        # 2026-12-25(第五十三批): 带货/探店短剧 第二代 —— 本地批量队列 + 生成历史
        self._dsd_batch = dsd_batch_mod.DsdBatch(paths.db_file(), log_fn=engine_logger('dsd'))
        # 一键成片编排器(2026-11-24): AI分镜→资产生图→逐镜串行→导出剪映→本地拼接
        self._sb_orch = sb_orch_mod.StoryboardOrch(
            self._sb, self, log_fn=engine_logger('sborch'), push_fn=self._push)
        # 整部剧一键全流程(2026-12-22 第二十六批): 按集排队跑完整链路, 跑完拼整剧
        self._series_orch = sb_series_orch_mod.SeriesOrch(
            self._sb, self._sb_orch, merge_start=self._merge.start,
            log_fn=engine_logger('sbseriesorch'), push_fn=self._push)
        # 整剧交付包导出(2026-12-23 第二十八批): 成片/镜头信息/资产图/剧本 打一个 zip
        self._series_export = sb_series_export_mod.SeriesExport(
            self._sb, log_fn=engine_logger('sbexport'))
        # 小说创作(nv_*): 七要素→大纲蓝图→逐章正文→docx 导出, chat 队列编排,
        # 队列终态经 _on_task_finish 按 novel_role 路由推进, 全链路纯本地
        self._novel = novel_orch.NovelOrch(
            paths.db_file(), self._queue,
            log_fn=engine_logger('novel'), push_fn=self._push)
        # 全局素材库(al_*): 跨作品角色/场景/道具复用, 与 sb_assets/定妆照双向打通
        self._assets = asset_library.AssetLibrary(
            paths.db_file(), paths.data_dir('library'),
            log_fn=engine_logger('assets'))
        # 短剧/漫剧四步流水线(md_*): 全剧资产→15秒分镜→12引擎逐镜→本机拼接,
        # 队列终态经 _on_task_finish 按 md_role 路由推进(2026-12-24)
        self._md = md_orch.MdOrch(
            paths.db_file(), self._queue, self,
            log_fn=engine_logger('md'), push_fn=self._push)
        # ── 批量复刻(2026-11-16): 抖音口令批量解析 + 全自动编排(下载→上传→拆解→
        # 本机截帧→重绘→写历史), 服务端 remake 接口与单条流程同款零改动;
        # core 回调复用单条流程内核(下方 _rkx_*_core), 保证两条链路口径一致 ──
        self._rkx_parse_lock = threading.Lock()
        # ── 短视频解析(2026-11-18, 移植 test10): 抖音/快手/小红书口令批量解析,
        # 解析与爆品复刻共用 _rkx_parse_lock(单 Chromium 会话), 下载走独立
        # 后台线程 + 取消标记, 产物落 data/svparse/ ──
        self._svp_dl_running = False
        self._svp_dl_cancel = threading.Event()
        # 解析记录(2026-11-20): 每条下载产物(成功/失败)落本地 svparse_history,
        # UI「解析记录」分页回查 —— 工作区终态清空后记录仍可追溯
        self._svp_store = svparse_store_mod.SvparseStore(
            paths.db_file(), log_fn=engine_logger('svparse'))
        self._rkxb = remake_batch_mod.RemakeBatch(
            paths.data_dir('remake_batch'), log_fn=engine_logger('rkxbatch'),
            push_fn=self._push,
            cores={
                'upload': self._rkx_upload_core,
                'analyze': self._rkx_analyze_core,
                'frame_save': lambda b64, ts: self._api.remake_frame_save(
                    b64, float(ts or 0)),
                'frame_extract': lambda vf, ts: self._api.remake_frame_extract(
                    str(vf or ''), float(ts or 0)),
                'redraw': self._rkx_redraw_core,
                'finish': lambda token, ok, err='': self._api.remake_finish(
                    str(token or ''), bool(ok), str(err or '')[:300]),
                'cfg': lambda: self._api.remake_config(),
                'hist_load': self._rkx_load_history,
                'hist_save': self._rkx_save_history,
            })
        # ── 后台复刻任务队列(2026-12-25 · P50 第五十批) ──
        # 单条/批量复刻都转入后台任务: 前台不再被全屏遮罩卡住, 复刻页下方常驻
        # 「正在运行中的任务」列表; 进度经 rkx_job_event 实时推送 + 兜底轮询。
        # 终态一律回写 remake/finish → 服务端不再留一堆 analyzed 中间态。
        self._rkxj = remake_jobs_mod.RemakeJobs(
            os.path.join(paths.data_dir('remake_jobs'), 'jobs.db'),
            log_fn=engine_logger('rkxjob'), push_fn=self._push,
            cores={
                'upload': self._rkx_upload_core,
                'analyze': self._rkx_job_analyze_core,
                'frames_local': self._rkx_frame_local_core,
                'frame_save': lambda b64, ts: self._api.remake_frame_save(
                    b64, float(ts or 0)),
                'frame_extract': lambda vf, ts: self._api.remake_frame_extract(
                    str(vf or ''), float(ts or 0)),
                'redraw': self._rkx_job_redraw_core,
                'finish': lambda token, ok, err='': self._api.remake_finish(
                    str(token or ''), bool(ok), str(err or '')[:300]),
                'cfg': lambda: self._api.remake_config(),
                'history': lambda p=1, s=50: self._api.remake_history(
                    int(p or 1), int(s or 50)),
            })
        collector.set_log(engine_logger('collector'))
        runner_mod.set_log(engine_logger('runner'))
        _da_log = engine_logger('doubao_auth')
        doubao_auth.set_log(lambda tag, msg: _da_log('%s: %s' % (tag, msg)))
        captcha_mod.set_log(lambda tag, msg: engine_logger('captcha')('%s: %s' % (tag, msg)))
        # 2026-12-20: 九宫格校验不再自动求解(AI 识图 + 服务端判定接口整体下线),
        # 改为 EXE 弹窗请客户人工处理 —— 客户端不再调用 ai/captcha 与 ai/captcha_shot。
        self._stats_lock = threading.Lock()
        self._stats = {'generated': 0, 'failed': 0}
        self._queue_started = False
        self._force_close = False       # P1 关窗保护: 用户已确认带任务退出
        self._prewarm_started = False   # scratch 浏览器后台预热只做一次/会话
        self._scratch_pinned = False    # 用户显式点过「打开豆包浏览器」= 不自动回收 scratch
        self._nav_labels = {}           # 菜单名自定义(2026-11-12): 远程 nav_labels 最新生效值
        self._nav_hidden = []           # 菜单显示/隐藏(2026-12-20): 远程 nav_hidden 最新生效值
        self._nav_order = {}            # 菜单排序(2026-12-20): 远程 nav_order 最新生效值
        self._chain_keeps = {}          # 终态任务链路快照(2026-11-12): {tid: dump_json} 供
                                        # 前端「查看失败」弹窗回看, 内存上限 30 个(FIFO)
        self._captcha_gates = {}       # account_key → CaptchaGate(人机校验人工处理门闩)
        self._captcha_lock = threading.Lock()
        # ── P0-4: 启动即拉远程配置(免登录接口, 异步不挡窗口) ──
        threading.Thread(target=self._refresh_remote_config,
                         name='t15-remotecfg', daemon=True).start()
        # 周期刷新(2026-11-12): 运行中客户端每 180s 静默重拉, 代理改配置热生效
        threading.Thread(target=self._remote_cfg_loop,
                         name='t15-remotecfg-loop', daemon=True).start()

    # ── 队列生命周期 ──
    def _apply_remote_config(self, cfg) -> str:
        """远程配置落地(P0-4): 引擎超时/重试 + 队列并发/自动重试 + toast 开关。

        只认数值且夹在安全区间(与 runner.apply_config 护栏一致), 服务端手误打不挂引擎。
        返回应用摘要(空串=没有可应用项)。
        """
        if not isinstance(cfg, dict):
            return ''
        applied = []
        try:
            n = runner_mod.apply_config(cfg)
            if n:
                applied.append('runner×%d' % n)
        except Exception:  # noqa: BLE001
            pass
        v = cfg.get('workers_limit')
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = max(1, min(int(v), 8))
            if v != self._queue.workers_limit:
                self._queue.set_workers_limit(v)
                applied.append('workers=%d' % v)
        v = cfg.get('max_auto_retry')
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = max(0, min(int(v), 5))
            if v != self._queue.max_auto_retry:
                self._queue.max_auto_retry = v
                applied.append('auto_retry=%d' % v)
        # 2026-11-19 账号健康管理远程配置(护栏夹紧在 account_health.apply_config 内):
        # health_daily_limit/health_fail_threshold/health_cooldown_base_min/
        # health_cooldown_max_min —— 服务端可按代理策略调冷却与每日配额
        try:
            n = account_health.apply_config({
                'daily_limit': cfg.get('health_daily_limit'),
                'daily_limit_seconds': cfg.get('health_daily_limit_seconds'),
                'fail_threshold': cfg.get('health_fail_threshold'),
                'cooldown_base_min': cfg.get('health_cooldown_base_min'),
                'cooldown_max_min': cfg.get('health_cooldown_max_min'),
            })
            if n:
                applied.append('health×%d' % n)
        except Exception:  # noqa: BLE001
            pass
        v = cfg.get('toast_enabled')
        if isinstance(v, bool):
            self._toast_enabled = v
        # 2026-12-20: 远程配置里的 captcha_llm(九宫格 AI 视觉)已随自动求解下线,
        # 这里不再下发 —— 客户侧改为人工处理校验。
        # 菜单名自定义(2026-11-12): 代理后台改 nav_labels → 推前端事件实时换菜单文案。
        # 与上次不同才推送(周期刷新不重复打扰), get_brand 亦随带供首屏渲染(竞态双保险)。
        # 2026-11-12热修: 推送成功才记录新值 —— 启动拉配置线程先于 main.py 挂载 window
        # 完成, 推送被 _push 静默丢弃但状态已记, 登录补拉/180s 刷新因「值没变」永不重推,
        # 前端一直拿默认菜单名(用户实测复现)。get_brand 附带 nav_labels 兜底首屏。
        labels = _sanitize_nav_labels(cfg.get('nav_labels'))
        if labels != self._nav_labels:
            if self._push('nav_labels', dict(labels)):
                self._nav_labels = labels
                applied.append('nav_labels')
        # 菜单显示/隐藏(2026-12-20): 代理后台把菜单对客户隐藏 → 推前端实时增减左侧栏
        hidden = _sanitize_nav_hidden(cfg.get('nav_hidden'))
        if hidden != self._nav_hidden:
            if self._push('nav_hidden', list(hidden)):
                self._nav_hidden = hidden
                applied.append('nav_hidden')
        # 菜单排序(2026-12-20): 代理用上下按钮排好的顺序 → 推前端重排左侧栏
        order = _sanitize_nav_order(cfg.get('nav_order'))
        if order != self._nav_order:
            if self._push('nav_order', order):
                self._nav_order = order
                applied.append('nav_order')
        return ','.join(applied)

    def _refresh_remote_config(self, log_ok: bool = True):
        """拉取服务器远程配置并落地(失败静默: 拉不到就用本地默认/上次值)。"""
        try:
            cfg = self._api.app_config(self._effective_agent_code())
            info = self._apply_remote_config((cfg or {}).get('config'))
            if info and log_ok:
                bridge_log('远程配置已应用: %s' % info)
        except Exception as e:  # noqa: BLE001 配置通道失败不影响业务
            bridge_log('远程配置拉取失败(忽略): %s' % e)

    def _remote_cfg_loop(self):
        """周期刷新远程配置(2026-11-12): 代理后台改菜单名/并发后, 运行中客户端
        最快 3 分钟热生效, 无需重启。180s 一拉(单次 GET 极轻), 静默模式不刷日志,
        仅 nav_labels 真变化时推送前端。"""
        while True:
            time.sleep(180)
            self._refresh_remote_config(log_ok=False)

    def _on_task_finish(self, task: dict, status: str):
        """任务终态(P2): 前端事件 + Windows toast。异常由队列层兜底, 这里也再兜一层。"""
        try:
            tid = task.get('id')
            # 2026-11-02(AI绘图/AI数字人): 云端类型中文标签, toast 与前端事件共用
            ttype = {'image': '图片', 'video': '视频', 'ai_image': 'AI绘图',
                     'ai_dh': 'AI数字人', 'ai_music': 'AI音乐',
                     'ai_h3': '云端Minimax-H3', 'ai_h3s': '云端Seedance 2.0 fast',
                     'ai_h3s25': '云端Seedance 2.5',
                     'ai_h3s26': '云端Seedance 2.6',
                     'ai_happywan': '云端HappyWan',
                     'ai_pixverse': '云端PixVerse V7'}.get(
                task.get('type') or '', '任务')
            if status == 'done':
                title, msg = '%s生成完成' % ttype, '任务 #%s 已完成, 可在客户端"文件"面板查看' % tid
            else:
                title = '%s生成失败' % ttype
                msg = '任务 #%s: %s' % (tid, (task.get('error') or '未知错误')[:120])
            # 2026-10-31(日志增强): 终态入 bridge 日志(含错误/产物计数), 与 runner 摘要块互相印证
            try:
                import json as _json
                _res = {}
                try:
                    _res = _json.loads(task.get('result') or '{}')
                except Exception:  # noqa: BLE001
                    pass
                bridge_log('任务 #%s 终态=%s type=%s err=%r 产物: nowm=%d wm=%d watermarked=%s'
                           % (tid, status, task.get('type'), (task.get('error') or '')[:160],
                              len(_res.get('files') or []), len(_res.get('files_wm') or []),
                              _res.get('watermarked', '-')))
            except Exception:  # noqa: BLE001
                pass
            # 剧本模式(2026-11-18): script_role 任务(拆剧/角色归纳/定妆照/每集视频)
            # 交编排器按库状态推进下一步(内部全兜底, 绝不影响队列/桥层)
            _params = {}
            try:
                _params = json.loads(task.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001 params 损坏按普通任务
                pass
            _is_script = bool(str(_params.get('script_role') or ''))
            if _is_script:
                self._script.on_task_finish(task, status)
            # 短剧/漫剧(2026-11-19): novel_role 任务(大纲蓝图/章节正文)交小说
            # 编排器按库状态推进(内部全兜底, 绝不影响队列/桥层)
            _is_novel = bool(str(_params.get('novel_role') or ''))
            if _is_novel:
                self._novel.on_task_finish(task, status)
            # 短剧/漫剧四步流水线(2026-12-24): md_role 任务终态 → MdOrch 链式推进
            _is_md = bool(str(_params.get('md_role') or ''))
            if _is_md:
                try:
                    _md_role = str(_params.get('md_role'))
                    _md_ok = status == 'done'
                    if _md_role in ('md_shot', 'md_shot_single'):
                        self._md._on_shot_video_done(task, _md_ok)
                    elif _md_role == 'md_assets_chat':
                        with self._md._runs_lock:
                            _ast = self._md._asset_runs.get(
                                int(_params.get('md_pid') or 0))
                            _ast_pid = _ast or None
                        if _ast_pid is not None:
                            self._md._on_assets_chat_done(task, _ast_pid, _md_ok)
                    elif _md_role == 'md_sb_chat':
                        with self._md._runs_lock:
                            _sbst = self._md._sb_runs.get(
                                int(_params.get('md_pid') or 0))
                        if _sbst is not None:
                            self._md._on_sb_chat_done(task, _sbst, _md_ok)
                    elif _md_role == 'md_asset_img':
                        with self._md._runs_lock:
                            _imgst = self._md._asset_runs.get(
                                int(_params.get('md_pid') or 0))
                        if _imgst is not None:
                            self._md._on_asset_img_done(task, _imgst, _md_ok)
                except Exception as e:  # noqa: BLE001 编排收尾绝不影响队列/桥层
                    bridge_log('漫剧编排终态处理异常(忽略): %s' % e)
            # 豆包批量视频(2026-12-15): bv_role=card 的任务终态 → 回写卡片/归档成片/更新清单
            if str(_params.get('bv_role') or '') == 'card':
                try:
                    self._bv.on_task_finish(task, status)
                except Exception as e:  # noqa: BLE001
                    bridge_log('批量视频终态回写异常(忽略): %s' % e)
            # 分镜工作台(2026-11-18): sb_role=shot_video 的逐镜视频任务终态 →
            # 分镜行回写(产物路径/失败原因/取消回草稿), task_id 不匹配按迟到收尾忽略
            if str(_params.get('sb_role') or '') == 'shot_video':
                try:
                    self._sb.settle_video(int(_params.get('sb_shot_id') or 0),
                                          task.get('id'), status, task)
                except Exception as e:  # noqa: BLE001 回写异常绝不影响队列/桥层
                    bridge_log('分镜视频回写异常(忽略): %s' % e)
                # 一键成片编排(2026-11-24): 终态回调交编排器串行推进下一镜
                try:
                    self._sb_orch.on_task_finish(task, status)
                except Exception as e:  # noqa: BLE001 编排异常绝不影响队列/桥层
                    bridge_log('一键成片终态处理异常(忽略): %s' % e)
            # 首帧图任务终态(2026-11-26 两段式): 产物归位回写 first_frame
            if str(_params.get('sb_role') or '') == 'shot_first_frame':
                try:
                    self._sb.settle_first_frame(int(_params.get('sb_shot_id') or 0),
                                                task.get('id'), status, task)
                    self._push('sb_event', {
                        'event': 'first_frame_settled',
                        'shot_id': int(_params.get('sb_shot_id') or 0),
                        'status': status})
                except Exception as e:  # noqa: BLE001 回写异常绝不影响队列/桥层
                    bridge_log('分镜首帧图回写异常(忽略): %s' % e)
            # 资产基准图异步任务终态(2026-12-08): 产物归位回写 image_path
            if str(_params.get('sb_role') or '') == 'asset_image':
                try:
                    aid = int(_params.get('sb_asset_id') or 0)
                    self._sb.settle_asset_image(aid, task.get('id'), status, task)
                    self._push('sb_event', {
                        'event': 'asset_image_settled',
                        'asset_id': aid,
                        'project_id': int(_params.get('sb_project_id') or 0),
                        'status': status})
                except Exception as e:  # noqa: BLE001 回写异常绝不影响队列/桥层
                    bridge_log('资产基准图回写异常(忽略): %s' % e)
            # 全局素材库基准图任务终态(2026-12-22 第二十一批): 回写 lib_assets.image_path
            if str(_params.get('sb_role') or '') == 'lib_asset_image':
                try:
                    laid = int(_params.get('sb_lib_asset_id') or 0)
                    self._assets.settle_asset_image(laid, task.get('id'), status, task)
                    self._push('sb_event', {
                        'event': 'lib_asset_image_settled',
                        'asset_id': laid,
                        'status': status})
                except Exception as e:  # noqa: BLE001 回写异常绝不影响队列/桥层
                    bridge_log('素材库基准图回写异常(忽略): %s' % e)
            # 资产形态基准图异步任务终态(2026-12-11): 产物归位回写变体 image_path
            if str(_params.get('sb_role') or '') == 'variant_image':
                try:
                    vid = int(_params.get('sb_variant_id') or 0)
                    self._sb.settle_variant_image(vid, task.get('id'), status, task)
                    self._push('sb_event', {
                        'event': 'variant_image_settled',
                        'variant_id': vid,
                        'project_id': int(_params.get('sb_project_id') or 0),
                        'status': status})
                except Exception as e:  # noqa: BLE001 回写异常绝不影响队列/桥层
                    bridge_log('形态基准图回写异常(忽略): %s' % e)
            self._push('task_event', {'task': task, 'status': status})
            # 终态事件入队(2026-11-09 失败专用, 2026-11-19 扩为成功/失败/取消全采):
            # 入队与上报全链路兜底, 绝不影响 toast/前端事件。代理后台用户管理
            # 「豆包视频发起次数」弹窗可分页复盘每次豆包对话链路+会话现场
            self._report_final(task, status)
            # 剧本/小说任务都是批量链路(剧本最多 30 集, 小说最多 100 章), 逐任务
            # toast 会刷屏 —— 进度各自由 script_event/novel_event 实时推送呈现
            if self._toast_enabled and not (_is_script or _is_novel):
                win_notify.toast_async(title, msg,
                                       log=bridge_log)
        except Exception as e:  # noqa: BLE001 通知失败绝不外溢
            bridge_log('任务终态通知异常(忽略): %s' % e)
        finally:
            # 链路收尾(2026-11-12): 终态事件已在 _report_final 导出全链路; 这里快照
            # 一份给前端「查看失败」弹窗(task_chain 接口), 再释放采集内存。快照只留
            # 内存(最近 30 个终态任务), 重启后不可查 —— 代理后台有随失败上报的全量。
            try:
                tid = task.get('id')
                dump = chain.dump(tid)
                if dump:
                    self._chain_keeps.pop(tid, None)
                    self._chain_keeps[tid] = dump
                    while len(self._chain_keeps) > 30:
                        self._chain_keeps.pop(next(iter(self._chain_keeps)), None)
                chain.clear(tid)
            except Exception:  # noqa: BLE001 链路收尾绝不外溢
                pass

    def task_chain(self, task_id: int) -> dict:
        """任务执行链路事件(2026-11-12, 前端「查看失败」弹窗): 返回 [{t,stage,msg}...]。

        数据源 = 终态时快照的链路(内存, 最近 30 个); 运行中任务直接读采集器。
        重启后快照丢失返回空 —— 服务端代理后台存有随失败上报的全量链路。
        """
        def run():
            tid = int(task_id or 0)
            raw = self._chain_keeps.get(tid)
            if not raw:
                raw = chain.dump(tid)          # 运行中/未终态的任务直接读采集器
            try:
                events = json.loads(raw) if raw else []
            except Exception:  # noqa: BLE001 快照损坏按无链路
                events = []
            return {'ok': True, 'data': {'events': events if isinstance(events, list) else []}}
        return self._call(run)

    def _report_final(self, task: dict, status: str):
        """任务终态 → 事件入队(2026-11-19 起成功/失败/取消全采, 后台线程批量
        上报 /api/user/run_report → 服务端 task_runs)。

        代理后台用户管理「豆包视频发起次数」弹窗按此复盘每次豆包对话:
        - failed: error=一句话总结(summarize 把内部异常类名翻成中文, 保留豆包原文
          摘录), detail=原始错误全文+最后进度+账号/耗时
        - done:   error 空, detail=产物摘要+账号/耗时, 链路含豆包会话链接
        - canceled: 用户主动取消, 同样采链路(发起过的对话现场都留档)
        服务端收到 failed 同步镜像 task_failures —— 失败列表口径不变, 旧 EXE 兼容。
        """
        try:
            tid = task.get('id')
            key = task.get('account_key') or ''
            name = ''
            if key:
                for a in doubao_auth.list_accounts():
                    if a.get('key') == key:
                        name = a.get('name') or ''
                        break
            name = name or key
            err_raw = str(task.get('error') or '')
            try:
                prog = str(task.get('progress') or '')
            except Exception:  # noqa: BLE001
                prog = ''
            t0, t1 = task.get('started_at'), task.get('finished_at')
            dur = (int(t1) - int(t0)) if (t0 and t1 and int(t1) > int(t0)) else 0
            dur_txt = (' 耗时%.0fs' % dur) if dur > 0 else ''
            # files_txt 先置空: failed 分支无产物名, 不初始化会 UnboundLocalError
            files_txt = ''
            if status == 'failed':
                detail = ('[原始错误] %s\n[最后进度] %s\n[账号] %s%s'
                          % (err_raw or '(无错误信息)', prog or '-', name, dur_txt))
            elif status == 'done':
                # 产物摘要(2026-11-19 成功全采): 视频文件数/水印版有无, 一眼核对成果
                res = {}
                try:
                    res = json.loads(task.get('result') or '{}') or {}
                except Exception:  # noqa: BLE001
                    pass
                n_files = len(res.get('files') or [])
                n_wm = len(res.get('files_wm') or [])
                # 产物文件名(2026-11-23): 只报名称不回传文件本体, 代理后台成功
                # 列表/详情可直接核对视频名称。最多取 8 个, 总长截 1000(服务端同限)
                _names = [os.path.basename(str(fp)) for fp in (res.get('files') or [])[:8]]
                _names = [n for n in _names if n]
                files_txt = ', '.join(_names)[:1000]
                detail = ('[结果] 成功 · 产物 %d 个文件%s\n[最后进度] %s\n[账号] %s%s'
                          % (n_files, (' · 水印版 %d 个' % n_wm) if n_wm else '',
                             prog or '-', name, dur_txt))
            else:  # canceled
                files_txt = ''
                detail = ('[结果] 用户取消\n[最后进度] %s\n[账号] %s%s'
                          % (prog or '-', name, dur_txt))
            # 全链路(2026-11-12): prompt_full=完整提示词(不再截 500) + chain=整条执行链路
            # 时间线 JSON, 随终态事件一并上报, 代理后台详情可展开逐帧复盘
            self._fail_rep.add(
                biz=str(task.get('type') or ''), task_id=int(tid or 0),
                account_name=name, prompt=str(task.get('prompt') or ''),
                error=err_raw, detail=detail,
                prompt_full=str(task.get('prompt') or '')[:20000],
                chain=chain.dump(tid), status=status, duration=dur,
                files=files_txt)
        except Exception as e:  # noqa: BLE001 终态上报绝不影响任务链路
            bridge_log('终态事件组装异常(忽略): %s' % e)

    def _on_rb_stale(self, task_id: int, params: dict):
        """RB 任务跑超 1 小时被看门狗判失败 → 清场(2026-12-18)。

        判失败只是界面上的事, 真正要收尾的是两件:
          ① 删掉 RH 上那条任务: RH 每个号只留 ~10 条任务历史, 留着迟早撞
             CREATE_MAX_TASKS_LIMIT 建不了单(客户实际踩过)。
          ② 释放账号占位: 工作线程卡死时它自己的 finally 跑不到, 号会一直被占着,
             自动选号永远选不到这个号(界面上看着「这个号一直在跑任务」)。
        """
        from . import rb_guard as guard
        from . import rb_store as rb_store_mod
        from .rb_client import RhClient

        account_name = str((params or {}).get('rb_account_used') or '')
        rh_task_id = str((params or {}).get('_rb_task_id') or '')
        released = guard.release_local_task(int(task_id or 0))
        if account_name:
            guard.clear_inflight(account_name)
        if released:
            bridge_log('RB 僵死任务 %s: 已释放账号 %s 的占位' % (task_id, released))
        if not rh_task_id:
            return
        try:
            plat = str((params or {}).get('rb_platform') or 'rh_cn')
            row = rb_store_mod.find(plat, account_name) if account_name else None
            if not row or not str(row.get('token') or ''):
                bridge_log('RB 僵死任务 %s: 没有 %s 的登录态, RH 任务 %s 留给下次建单前清理'
                           % (task_id, account_name or '-', rh_task_id))
                return
            client = RhClient(str(row.get('platform') or 'rh_cn'),
                              str(row.get('token') or ''))
            try:
                client.cancel_task(rh_task_id)
            except Exception:  # noqa: BLE001 取消失败不影响删除
                pass
            if client.delete_task(rh_task_id):
                bridge_log('RB 僵死任务 %s: 已删除 RH 任务 %s' % (task_id, rh_task_id))
            else:
                bridge_log('RB 僵死任务 %s: RH 任务 %s 删除失败' % (task_id, rh_task_id))
        except Exception as e:  # noqa: BLE001
            bridge_log('RB 僵死任务 %s: 删除 RH 任务失败(忽略): %s' % (task_id, e))

    def _ensure_queue(self):
        """登录后调用: 启动调度器(幂等)。统计上报走 user/report(失败静默)。"""
        if self._queue_started:
            return
        api = self._api

        def report_fn(generated_delta, failed_delta):
            with self._stats_lock:
                self._stats['generated'] += int(generated_delta or 0)
                self._stats['failed'] += int(failed_delta or 0)
            try:
                self._send_report()
            except Exception as e:  # noqa: BLE001 上报失败不打断任务
                bridge_log('统计上报失败(忽略): %s' % e)

        self._queue.start(
            # 2026-11-02(AI绘图): 注入 api, AI绘图任务走服务器接口(文生图/图生图),
            # 不依赖豆包浏览器; 普通豆包任务忽略该参数
            # save_params(2026-11-23): 中转类任务提交成功后把上游 task_id/log_id 落库,
            # 重启断点续查防重复提交重复扣费
            runner_mod.Runner(self._engine, report_fn=report_fn, api=self._api,
                              save_params=self._queue.update_params,
                              captcha_gate_fn=self._captcha_request).run,
            # 账号池 = 本机已落盘的全部豆包账号(未打开的由 Runner 派发时现开);
            # 每账号并发 1 个的约束由队列 busy_accounts 兜底, 不依赖 context 是否已打开
            # 传整条记录(含 name): 队列的健康提示要写"是哪个号出的问题",
            # 账号 key 是 acc+hash, 用户看不懂 —— 2026-12-03
            accounts_free=lambda: doubao_auth.list_accounts())
        self._queue_started = True
        self._fail_rep.start(os.path.join(paths.data_dir(), 'fail_queue.db'))
        # 豆包号明细镜像同步(2026-11-18): 登录后立即 + 每 10 分钟, name+ck → 服务端镜像表
        threading.Thread(target=self._doubao_list_sync_loop,
                         name='t15-dlsync', daemon=True).start()
        self._startup_prewarm()
        # 登录后补拉一次远程配置(覆盖启动时网络未就绪的场景)
        threading.Thread(target=self._refresh_remote_config,
                         name='t15-remotecfg2', daemon=True).start()

    def _send_report(self):
        """统计 + 豆包号明细镜像上报。doubao_list 单独容错: 导出失败本次不带该键,
        服务端只在收到该键时重建镜像, 不带则保持现状(不误删)。"""
        with self._stats_lock:
            stats = dict(self._stats)
        accounts = doubao_auth.list_accounts()
        dl = None
        try:
            dl = doubao_auth.list_accounts_full()
        except Exception as e:  # noqa: BLE001 明镜导出失败不影响计数上报
            bridge_log('豆包号明细导出失败(跳过镜像同步): %s' % e)
        self._api.report(len(accounts), ','.join(a.get('name') or a['key'] for a in accounts),
                         stats['generated'], stats['failed'], doubao_list=dl,
                         client_version=str(getattr(self, '_brand', {}).get('version') or ''))

    def _doubao_list_sync_loop(self):
        """登录后立即 + 每 10 分钟全量同步豆包号明细(name+ck)到 user_doubao_accounts。
        登出/被踢后跳过推送(2026-11-23): 此前登出后线程照跑, 每 10 分钟 401 一条
        ERROR 刷屏数小时(client.log 实锤 11:35→17:07 连续 30+ 条)。"""
        time.sleep(5)  # 等登录态/引擎初始化落稳
        while True:
            if not self._auth.is_logged_in:
                time.sleep(600)
                continue
            try:
                self._send_report()
            except Exception as e:  # noqa: BLE001 周期同步失败静默重试
                bridge_log('豆包号镜像周期同步失败(忽略): %s' % e)
            time.sleep(600)

    def _startup_prewarm(self):
        """登录后启动预热(2026-10-29 问题5): 已保存账号的 chrome 逐个打开,
        全部就绪前 UI 显示全屏「等待中」loading(带进度)。

        2026-10-30(问题1) 收敛: 只在有已保存账号时才启动"对应的"账号 chrome;
        无账号(首次启动)不拉起任何浏览器 —— 登录用 scratch 浏览器也不再后台预热,
        点「扫码登录」时按需现开(profile 缓存仍在, 二次打开很快)。
        2026-10-30(提速): 多账号并发预热(最多 4 个同时开, 每个账号本就是独立
        worker 线程 + 独立 playwright 实例, 并行安全) —— N 个账号从 N×7s 压到
        ≈7s×⌈N/4⌉。
        """
        if self._prewarm_started:
            return
        self._prewarm_started = True

        def run():
            done_lock = threading.Lock()
            state = {'done': 0}
            try:
                time.sleep(1.5)         # 让登录后的 UI 刷新先走完
                accounts = doubao_auth.list_accounts()
                total = len(accounts)
                if not total:
                    # 2026-11-04(用户实测 1.0.78 三连翻车, 1.0.79 根除): 无账号首启
                    # 不再后台预热 scratch 登录浏览器 —— 预热窗口与扫码流程复用同一
                    # scratch, 残留的旧页面/旧 SPA 状态多次干扰首扫(点不开面板/
                    # 出不了码/出码后等不到登录确认)。点「扫码登录」时按需现开 +
                    # 全新 page, 冷启动成本(~6s)由登录流程自身消化, 换取链路确定性。
                    bridge_log('无已保存账号, 不预热浏览器(点「扫码登录」时按需现开)')
                    return

                # 2026-11-29 性能: 限量预热。
                # 原先把**全部**账号的浏览器都开一遍(N 个账号 = N 个常驻 Chromium,
                # 每个 150~300MB, 20 个账号就是 3~6GB 内存 + 20 个进程抢 CPU)
                # → 客户反馈"账号多起来软件特别卡、启动也慢"。
                # 现在只预热最近用过的账号(其余等任务派发时现开, 该路径本来就有),
                # 账号线程与 profile 都保留, 下次用到重开很快。
                lru = {}
                try:
                    lru = self._queue.account_lru()
                except Exception:  # noqa: BLE001 LRU 取不到就按落盘顺序
                    lru = {}
                accounts.sort(key=lambda a: (-lru.get(a['key'], 0), a['key']))
                warm = accounts[:PREWARM_MAX_ACCOUNTS]
                total = len(warm)
                if len(warm) < len(accounts):
                    bridge_log('启动预热: 共 %d 个账号, 只预热最近使用的 %d 个(其余按需现开)'
                               % (len(accounts), total))

                def _open_one(a):
                    try:
                        rec = doubao_auth.load_account(a['key'])
                        self._engine.open_account(rec, timeout=180)
                        bridge_log('启动预热: 账号 %s(%s) 浏览器已就绪'
                                   % (a['key'], a.get('name') or ''))
                    except Exception as e:  # noqa: BLE001 单账号失败不阻塞整体
                        bridge_log('启动预热: 账号 %s 打开失败(继续, 任务派发时兜底): %s'
                                   % (a['key'], e))
                    finally:
                        with done_lock:
                            state['done'] += 1
                            self._push('engine_status', {'stage': 'starting',
                                                         'done': state['done'], 'total': total})

                self._push('engine_status', {'stage': 'starting', 'done': 0, 'total': total})
                from concurrent.futures import ThreadPoolExecutor
                workers = min(4, total)
                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix='t15-prewarm') as ex:
                    list(ex.map(_open_one, warm))
            finally:
                self._push('engine_status', {'stage': 'ready'})
        threading.Thread(target=run, name='t15-prewarm', daemon=True).start()

    def _has_active_tasks(self) -> bool:
        """当前是否有在跑/排队的任务 —— 空闲回收据此避让。

        用户批量跑任务时 LRU 轮换会把各账号依次用一遍, 这时回收账号浏览器
        会让下一个任务撞上冷启动(约 7 秒), 反而拖慢派发。只在真正空闲时回收。
        """
        try:
            c = self._queue.counts() or {}
            return bool(int(c.get('running', 0) or 0) + int(c.get('pending', 0) or 0))
        except Exception:  # noqa: BLE001 判定失败按"忙"处理(保守, 不回收)
            return True

    def _stop_queue(self):
        if self._queue_started:
            try:
                self._queue.stop()
                self._engine.stop_idle_gc()
                self._engine.close_all()
            except Exception:  # noqa: BLE001
                pass
            self._queue_started = False

    # ── P1: 关窗保护(有任务在跑时先确认, 不依赖前端 JS 可用) ──
    def on_closing(self) -> bool:
        """pywebview closing 事件回调: 返回 False = 取消本次关闭(pywebview 约定)。

        - 无在跑任务 / 用户已确认退出: 放行
        - 有在跑任务: 系统级 MessageBox 确认(YES=中止任务并退出 / NO=留下),
          用原生弹框而不是前端 confirm —— UI 线程被挡或 JS 异常时也拦得住
        """
        if self._force_close:
            return True
        try:
            running = int((self._queue.counts() or {}).get('running', 0))
        except Exception:  # noqa: BLE001 计数失败按无任务处理, 不能把用户锁死在窗口里
            running = 0
        # 本地拼接作业同口径纳入关窗确认(退出即断 ffmpeg, 半成品 .part 会被清理)
        merging = 0
        try:
            merging = 1 if self._merge.has_running() else 0
        except Exception:  # noqa: BLE001
            pass
        try:
            if not merging and self._tools.has_running():
                merging = 1   # 工具箱作业(转码/识别)同口径: 退出即中断
        except Exception:  # noqa: BLE001
            pass
        running += merging
        if running <= 0 or os.name != 'nt':
            return True  # 开发机(非 Windows)不弹框, 不妨碍调试
        try:
            import ctypes
            text = ('有 %d 个任务正在执行(含视频拼接), 现在退出将中止任务。\n\n确定退出吗?'
                    % running) if merging else \
                   ('有 %d 个任务正在执行, 现在退出将中止任务。\n\n确定退出吗?' % running)
            r = ctypes.windll.user32.MessageBoxW(
                0, text,
                '退出确认', 0x134)  # MB_YESNO|MB_ICONWARNING|MB_DEFBUTTON2(默认"否", 防手滑)
            if r != 6:  # IDNO
                return False
        except Exception:  # noqa: BLE001 弹框失败: 拦一次, 让用户再点一次关闭
            return False
        self._force_close = True
        try:
            self._stop_queue()  # 停调度器 + 关全部账号 context(线程为 daemon, 随进程退出)
        except Exception:  # noqa: BLE001
            pass
        return True

    # ── 内部: 统一异常转 dict ──
    # 高频轮询类调用成功时不落日志(否则 60s 心跳/me/列表轮询把流水刷爆);
    # 失败(ok=False)或异常慢(>2s)仍会落 —— 出问题一定有迹可查
    _API_NOISE = {
        'me', 'get_state', 'get_brand', 'task_list', 'task_get', 'downloads_list',
        'browser_snapshot', 'paused_accounts', 'doubao_accounts', 'power_summary',
        'power_logs', 'canvas_list', 'canvas_config', 'remake_history', 'remake_config',
        'get_diagnose', 'open_log_folder', 'check_update', 'canvas_templates',
        'merge_list', 'merge_thumb', 'merge_tools', 'merge_pick', 'merge_pick_asset',
        'tool_status', 'tool_list', 'tool_get', 'tool_pick',
        'bv_status', 'bv_build_plan',
        # 2026-12-23(第四十批): nav_badges 前端每 3 秒轮一次, 不加白名单会把
        # client.log 刷成一条一条 "api nav_badges ok(0.0s)" 的噪音。
        'nav_badges',
        # 2026-12-24 漫剧工作台高频轮询: 列表页/详情页刷新
        'md_overview', 'md_project_detail',
    }

    def _call(self, fn, *args, **kwargs) -> dict:
        # 2026-11-06 日志增强: 桥调用统一落 client.log —— 动作名 + 耗时 + 结果。
        # 老版只在"意外异常"时落堆栈, 服务器业务失败(算力不足/参数错等 ok=False)
        # 一个字不留, 用户报障"点了没反应"时无迹可查。
        # qualname 形如 'Bridge.download_update.<locals>.run' → 取第 2 段动作名
        parts = (getattr(fn, '__qualname__', '') or repr(fn)).split('.')
        action = (parts[1] if len(parts) > 1 else parts[0])[:40] or 'unknown'
        t0 = time.time()
        try:
            r = fn(*args, **kwargs)
        except KickedError as e:
            self._on_kicked(str(e) or '账号已在其它设备登录')
            bridge_log('api %s 被踢下线: %s' % (action, e), level='error')
            return {'ok': False, 'kicked': True, 'msg': str(e)}
        except ApiError as e:
            bridge_log('api %s 失败(%.1fs): %s' % (action, time.time() - t0, e), level='error')
            return {'ok': False, 'msg': str(e)}
        except Exception as e:  # noqa: BLE001 兜底不让 pywebview 抛裸异常
            # 2026-10-29: 意外异常必落全堆栈到 client.log —— 老版只把 message 回给
            # UI、日志一个字不留, 用户报障"点了没反应"时无迹可查
            try:
                bridge_log('桥调用异常 %s(%.1fs): %s\n%s'
                           % (action, time.time() - t0, e, traceback.format_exc()),
                           level='error')
            except Exception:  # noqa: BLE001
                pass
            return {'ok': False, 'msg': f'客户端异常: {e.__class__.__name__}: {e}'}
        dt = time.time() - t0
        ok = bool(r.get('ok')) if isinstance(r, dict) else True
        if not ok:
            # ⚠ fsg 模块的错误字段叫 'error', 老模块叫 'msg' —— 只读 msg 会打出 "None",
            #    用户报障时看不到真正原因(2026-12-05 实测: 扫码登录失败全是 None)
            msg = ''
            if isinstance(r, dict):
                msg = r.get('msg') or r.get('error') or ''
            bridge_log('api %s 失败(%.1fs): %s' % (action, dt, msg), level='error')
        elif action not in self._API_NOISE or dt > 2.0:
            # 关键动作/慢调用落成功流水; 高频轮询只在异常慢时才留痕
            bridge_log('api %s ok(%.1fs)%s'
                       % (action, dt, ' [慢]' if dt > 2.0 and action in self._API_NOISE else ''))
        return r

    def _push(self, event: str, payload=None) -> bool:
        """向前端发事件; 返回是否真送达(False=窗口未就绪/JS异常, 调用方可据此不记状态)。"""
        if not self._window:
            return False
        try:
            js = ('window.__onAuthEvent && window.__onAuthEvent(%s)'
                  % json.dumps({'event': event, 'payload': payload}, ensure_ascii=False))
            self._window.evaluate_js(js)
            return True
        except Exception:
            return False

    def _on_kicked(self, msg: str):
        self._me_cache = None
        self._push('kicked', {'msg': msg})

    def _on_membership(self, membership: dict):
        self._push('membership', membership)

    # ── js_api 公开方法(pywebview 暴露全部非下划线方法) ──
    def get_brand(self) -> dict:
        data = {k: v for k, v in self._brand.items() if k != 'logo_ico_b64'}
        data['has_logo'] = bool(self._brand.get('logo_ico_b64'))
        # 菜单名自定义(2026-11-12): 首屏渲染兜底 —— 启动时推送可能因窗口未就绪丢失,
        # 前端 onMounted 先 get_brand 再渲染, 这里附带最新生效值保证自定义名必达。
        data['nav_labels'] = dict(self._nav_labels)
        # 菜单显示/隐藏(2026-12-20): 首屏渲染兜底, 与 nav_labels 同理
        data['nav_hidden'] = list(self._nav_hidden)
        data['nav_order'] = {'top': list(self._nav_order.get('top') or []), 'groups': {k: list(v) for k, v in (self._nav_order.get('groups') or {}).items()}}
        return self._call(lambda: {'ok': True, 'data': data})

    def get_state(self) -> dict:
        """启动状态: 品牌 + 本地会话 + (已登录时)用户信息。"""
        def run():
            logged = self._auth.is_logged_in
            me = None
            if logged:
                try:
                    me = self._api.me()
                except KickedError:
                    self._auth._clear()
                    logged = False
            if logged and me:
                self._ensure_queue()
            # has_session(2026-11-23): 区分"本地无会话(首装)"与"有会话但校验失败
            # (过期/被踢)", 前端据此在 loading 结束后给出「登录已失效, 请重新登录」
            # 提示, 而不是让用户误以为每次打开都要重新登录
            return {'ok': True, 'data': {
                'logged_in': logged and me is not None,
                'has_session': bool(self._auth.is_logged_in),
                'username': self._auth.username,
                'device_id': self._auth.dev_id,
                'me': me,
            }}
        return self._call(run)

    def register(self, username: str, password: str, agent_code: str = '') -> dict:
        def run():
            # agent_code(2026-11-09): 安装包丢品牌时注册页手动输入的代理码, 透传给
            # AuthService(会回写 brand dict, 本对象与 bridge 共享同一引用, 立即生效)
            data = self._auth.register(username.strip(), password,
                                       (agent_code or '').strip())
            self._me_cache = None
            self._ensure_queue()
            return {'ok': True, 'msg': '注册成功', 'data': data}
        return self._call(run)

    def login(self, username: str, password: str, agent_code: str = '') -> dict:
        # agent_code(2026-12-21 多租户隔离): 登录页手填的代理码(丢品牌兜底)优先,
        # 否则用安装包自带的 brand 代理码 —— 服务端据此隔离「每个代理的用户只能用
        # 对应代理的客户端」。
        def run():
            eff = (agent_code or '').strip().upper()
            if eff:
                self._brand['agent_code'] = eff
                try:
                    self._api.set_agent_code(eff)
                except AttributeError:
                    pass
            data = self._auth.login(username.strip(), password,
                                    (agent_code or '').strip().upper())
            self._me_cache = None
            self._ensure_queue()
            return {'ok': True, 'msg': '登录成功', 'data': data}
        return self._call(run)

    def logout(self) -> dict:
        def run():
            self._stop_queue()
            self._auth.logout()
            self._me_cache = None
            return {'ok': True, 'msg': '已退出登录'}
        return self._call(run)

    def change_password(self, old_pwd: str, new_pwd: str) -> dict:
        def run():
            self._auth.change_password(old_pwd, new_pwd)
            return {'ok': True, 'msg': '密码已修改, 其它设备已下线'}
        return self._call(run)

    def redeem(self, code: str) -> dict:
        def run():
            data = self._auth.redeem((code or '').strip())
            self._me_cache = None          # 会员状态已变, 下次任务提交重新校验
            self._me_cache_at = 0.0
            return {'ok': True, 'msg': '激活成功: %s' % data.get('plan_label', ''),
                    'data': {'membership': data.get('membership') or {}}}
        return self._call(run)

    def me(self) -> dict:
        def run():
            data = self._api.me()
            self._me_cache = data
            self._me_cache_at = time.monotonic()
            if data and data.get('user'):
                self._ensure_queue()          # 免登录恢复(get_state 已登录路径也覆盖)
            return {'ok': True, 'data': data}
        return self._call(run)

    # ── 个人中心 · 算力(只读查询, 计费全部在服务端) ──
    def power_summary(self) -> dict:
        def run():
            return {'ok': True, 'data': self._api.power_summary()}
        return self._call(run)

    def xcdh_presets(self) -> dict:
        """无限量视频专区 档位列表(中转下发, 客户端按它渲染档位下拉)"""
        def run():
            return {'ok': True, 'data': self._api.xcdh_presets()}
        return self._call(run)

    def xcdh_sub_info(self) -> dict:
        """无限量视频/图片专区: 开通状态 + 套餐列表 + 账号模式(共享/独立)"""
        def run():
            return {'ok': True, 'data': self._api.xcdh_sub_info()}
        return self._call(run)

    def xcdh_subscribe(self, plan_id: int = 0) -> dict:
        """购买套餐(扣算力 + 开通, 到期时间从开通那刻起算)"""
        def run():
            return {'ok': True, 'data': self._api.xcdh_subscribe(int(plan_id or 0))}
        return self._call(run)

    def power_logs(self, page: int = 1, page_size: int = 10,
                   biz_type: str = '', ai_type: str = '') -> dict:
        def run():
            data = self._api.power_logs(int(page or 1), int(page_size or 10),
                                        str(biz_type or ''), str(ai_type or ''))
            return {'ok': True, 'data': data}
        return self._call(run)

    # ── P2-5: 豆包账号管理(js_api) ──
    def doubao_accounts(self) -> dict:
        """账号列表 + 每账号窗口在屏/全屏状态(2026-10-30 问题4: 「调到屏幕」按钮状态化,
        调起后变「收回屏幕」; 未打开的窗口按屏幕外处理)。"""
        def run():
            states = {}
            try:
                states = self._engine.window_states() or {}
            except Exception:  # noqa: BLE001 状态拿不到就按默认(屏幕外)展示
                states = {}
            accounts = doubao_auth.list_accounts()
            # 2026-12-25(第五十六批): 账号文件在、但读不出来(设备指纹变了 → 解密失败)
            #   的个数一并报上去 —— 界面据此提示"重新导入 Cookie", 而不是笼统说
            #   "没有绑定豆包号"(用户原话"我明明绑定了, 却说我没绑")。
            unreadable = 0
            try:
                adir = doubao_auth.accounts_dir()
                if os.path.isdir(adir):
                    n_all = len([f for f in os.listdir(adir) if f.endswith('.json')])
                    unreadable = max(0, n_all - len(accounts))
            except Exception:  # noqa: BLE001 数不出来不影响列表
                unreadable = 0
            for a in accounts:
                st = states.get(a['key']) or {}
                a['on_screen'] = bool(st.get('on_screen'))
                a['fullscreen'] = bool(st.get('fullscreen'))
                # 2026-12-23(第四十批): 该账号的 Chrome 到底开没开 —— UI 据此决定
                # 「打开浏览器」按钮显不显示(已经开着的账号不该再给这个按钮)。
                a['win_open'] = bool(st.get('open'))
                # 2026-11-19 账号健康管理: 每账号注入健康快照(当日用量/连续失败/冷却)
                try:
                    a['health'] = account_health.state(a['key'])
                except Exception:  # noqa: BLE001 健康快照缺失不影响列表
                    pass
            return {'ok': True, 'data': {'accounts': accounts,
                                         'unreadable': unreadable}}
        return self._call(run)

    def doubao_qr_login(self, visible: bool = False) -> dict:
        """扫码登录(等码最多 ~140s + 扫码等待 60s, pywebview 每调用独立线程, 不会卡 UI)。
        二维码 dataurl 经 __onAuthEvent(event=doubao_qr) 推给前端。
        2026-10-30(问题4/5): 服务端确认登录的瞬间即推 stage=confirmed —— 前端立刻
        提示成功并显示"正在启动豆包浏览器"全局 loading, 不再等 cookie 收尾+落盘
        +账号浏览器打开(老版这条链路让用户扫码后干等 5 秒以上)。"""
        def run():
            # 并发闸(2026-11-03 慢机实测): 扫码任务在引擎侧是 _login 单线程序列,
            # 重复点登录只会排队叠任务(每个最长等 420s), 表现为"一直超时"。
            # 已有扫码进行中 → 秒回明确提示, 不再往队列压任务。
            if not self._qr_gate.acquire(blocking=False):
                bridge_log('扫码登录请求被拒: 已有扫码进行中(并发闸)')
                return {'ok': False,
                        'msg': '已有扫码登录在进行中, 请在弹窗内继续扫码, 或等 1~2 分钟后再试'}
            _tb = time.time()
            try:
                self._qr_active = True
                _ok = False
                try:
                    bridge_log('收到扫码登录请求(visible=%s), 全程耗时将落日志' % visible)
                    self._push('doubao_qr', {'stage': 'loading'})
                    data = self._engine.qr_login(
                        visible=visible,
                        on_qr_png=lambda dataurl: self._push('doubao_qr', {'stage': 'ready', 'qr': dataurl}),
                        on_confirmed=lambda stage, payload: self._push(
                            'doubao_qr', {'stage': str(stage or 'confirmed'), **(payload or {})})
                        if isinstance(payload, dict) else None)
                    _ok = True
                    self._push('doubao_qr', {'stage': 'done'})
                    # 2026-10-28 问题5: 扫码成功后立刻打开该账号自己的浏览器窗口并
                    # "真校验"登录态(带 cookie 属性回放 + 未登录自动重灌), 用户当场就能
                    # 在监控里看到对应窗口已登录; 登录失效也当场报出来, 不拖到发任务才败。
                    threading.Thread(target=self._warm_open_account, args=(data.get('key'),),
                                     name='t15-qr-warmopen', daemon=True).start()
                    return {'ok': True, 'msg': '登录成功', 'data': data}
                finally:
                    self._qr_active = False
                    # 2026-11-04 用户要求多打日志: 请求级耗时 + 成败落 client.log
                    bridge_log('扫码登录流程结束(耗时 %.1fs, ok=%s)'
                               % (time.time() - _tb, bool(_ok)))
                    # 2026-10-27 用户实测: 180s 窗口过后才扫码, 浏览器明明登录了 EXE
                    # 却永远不再检测。失败/超时路径挂掉队检测兜底 10 分钟。
                    # 2026-11-03: 成功路径不再挂 —— 账号已落盘, scratch 里必然还有刚
                    # 登录的会话, 兜底只会"白采一遍 cookie(慢机 16s)才发现已存在",
                    # 还和账号浏览器启动抢 CPU/磁盘(实测 45.7s 启动里 16s 是它拖的)。
                    if not _ok:
                        self._start_qr_watch()
            finally:
                self._qr_gate.release()
        return self._call(run)

    def _warm_open_account(self, key: str):
        """扫码成功后后台预热打开账号窗口(失败静默, 不影响登录结果)。

        2026-10-30(问题4): 无论成败都推 doubao_qr/account_opened 事件 —— 前端的
        全局"启动浏览器"loading 靠它收起(失败也收, 任务派发时会自动现开兜底)。"""
        if not key:
            return
        ok, msg = True, ''
        try:
            _t0 = time.time()
            # 2026-11-03 慢机提速: 先并行回收 scratch 登录浏览器再开账号 chrome ——
            # 慢机上它是一只整 chrome, 原来等账号窗口开完才回收, 启动全程都在
            # 和账号浏览器抢内存/CPU。
            threading.Thread(target=self._maybe_close_scratch,
                             name='t15-scratch-release', daemon=True).start()
            rec = doubao_auth.load_account(key)
            self._engine.open_account(rec, timeout=180, fresh=True)
            bridge_log('账号 %s 已预热打开(fresh 快速通道, %.1fs)' % (key, time.time() - _t0))
        except Exception as e:  # noqa: BLE001 预热失败交任务派发时的打开逻辑兜底
            ok, msg = False, str(e)[:160]
            bridge_log('账号 %s 预热打开失败(任务派发时兜底重开): %s' % (key, e))
        finally:
            self._push('doubao_qr', {'stage': 'account_opened', 'key': key,
                                     'ok': ok, 'msg': msg})

    def _maybe_close_scratch(self):
        """回收 scratch 浏览器(幂等, 用户显式打开过则保留并记日志)。"""
        if self._scratch_pinned:
            bridge_log('保留 scratch 浏览器(用户点过「打开豆包浏览器」)')
            return
        try:
            r = self._engine.close_scratch_idle()
            if r.get('ok') and r.get('closed'):
                self._scratch_on_screen = False
                bridge_log('登录用浏览器已自动释放, 现在只有各账号自己的 chrome 在跑')
        except Exception as e:  # noqa: BLE001 回收只是内存优化, 失败不影响任何功能
            bridge_log('scratch 自动回收异常(忽略): %s' % e)

    def _start_qr_watch(self):
        """扫码后的掉队检测: 轮询 scratch 浏览器的豆包会话, 出现即补录账号并
        通知 UI(系统 toast + 账号列表刷新)。最多盯 10 分钟; 新一轮扫码开始时让位。"""
        if self._qr_watch_thread and self._qr_watch_thread.is_alive():
            return

        def run():
            deadline = time.time() + 600
            while time.time() < deadline:
                if self._qr_active:
                    return
                time.sleep(3)
                try:
                    st = self._engine.scratch_session_state()
                except Exception:  # noqa: BLE001
                    continue
                if not st.get('session') or self._qr_active:
                    continue
                if self._qr_active:
                    return
                try:
                    r = self._engine.collect_scratch_account()
                except Exception as e:  # noqa: BLE001
                    self._push('doubao_qr', {'stage': 'watch_error', 'msg': str(e)[:120]})
                    return
                if r.get('existed'):
                    bridge_log('掉队检测: 账号 %s 已在列表, 跳过补录' % (r.get('key') or ''))
                    return    # 已落盘过的同一账号, 静默退出
                try:
                    win_notify.toast_async('豆包账号登录成功',
                                           '账号 %s 已加入账号列表' % (r.get('name') or r.get('key', '')[:10]),
                                           log=bridge_log)
                except Exception:  # noqa: BLE001
                    pass
                # 与主扫码路径一致: 掉队补录成功后同样预热打开账号窗口并校验登录态
                threading.Thread(target=self._warm_open_account, args=(r.get('key'),),
                                 name='t15-qr-watch-warmopen', daemon=True).start()
                self._push('doubao_qr', {'stage': 'done_external',
                                         'key': r.get('key'), 'name': r.get('name')})
                return

        self._qr_watch_thread = threading.Thread(target=run, daemon=True, name='t15-qr-watch')
        self._qr_watch_thread.start()

    def open_doubao_browser(self) -> dict:
        """常驻打开内置浏览器并停在豆包首页(「看看浏览器」的画面来源;
        扫码登录复用同一窗口, 重试秒开)。2026-10-28 问题1: 不再登录后自动调用,
        只由用户点「打开豆包浏览器」时拉起。
        启动进度经 engine_status 事件推送, UI 显示 loading 直到就绪。"""
        def run():
            self._scratch_pinned = True   # 用户显式打开: 登录收尾不自动回收
            self._push('engine_status', {'stage': 'starting'})
            _t0 = time.time()
            try:
                data = self._engine.open_scratch_browser()
            except Exception:
                # 2026-10-30: 打开失败也要回 ready, 防顶栏"内置浏览器启动中…"常亮不灭
                self._push('engine_status', {'stage': 'ready'})
                raise
            bridge_log('内置浏览器已打开(%.1fs) url=%s' % (time.time() - _t0, data.get('url', '')))
            self._push('engine_status', {'stage': 'ready', 'url': data.get('url', '')})
            return {'ok': True, 'msg': '浏览器已打开', 'data': data}
        return self._call(run)

    def _monitor_url(self) -> str:
        """监控页 file:// 地址(与 main.ui_dir 同规则)。"""
        if getattr(sys, 'frozen', False):
            base = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
            ui = os.path.join(base, 'ui')
            if not os.path.isdir(ui):
                ui = os.path.join(os.path.dirname(sys.executable), 'ui')
        else:
            ui = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'ui')
        return 'file:///' + os.path.abspath(ui).replace('\\', '/') + '/monitor.html'

    def open_monitor(self) -> dict:
        """「看看浏览器」: 打开独立悬浮监控窗(置顶可拖动, 不阻塞主窗口操作)。

        已打开则置前; 用户关掉后下次点按钮会重新创建。
        """
        def run():
            import webview
            if self._mon_window is not None and not self._mon_closed:
                try:
                    self._mon_window.show()
                    return {'ok': True, 'msg': '监控窗口已在前台'}
                except Exception:  # noqa: BLE001 旧窗口异常失效 → 重建
                    self._mon_window = None
            self._mon_closed = False
            self._mon_window = webview.create_window(
                '豆包浏览器监控', url=self._monitor_url(),
                js_api=self, width=520, height=680, min_size=(400, 420),
                resizable=True, on_top=True, background_color='#0b0e1a')
            # pywebview 的 show() 对已关闭窗口不报错(1.0.32 用户实测"关一次就
            # 再也打不开"), 必须用 closed 事件标记死亡, 下次点击走重建
            try:
                self._mon_window.events.closed += lambda: setattr(self, '_mon_closed', True)
            except Exception:  # noqa: BLE001
                pass
            return {'ok': True, 'msg': '监控窗口已打开'}
        return self._call(run)

    def open_log_folder(self) -> dict:
        """打开日志文件夹(%LOCALAPPDATA%\\doubaoClient\\logs)。
        引擎/队列/扫码/验证码全流程日志都在 client.log(每日轮转留 14 天),
        排障时把 logs 目录整包发回来即可。"""
        def run():
            from . import logcenter
            ok = logcenter.open_folder()
            return ({'ok': True, 'msg': '日志文件夹已打开'} if ok
                    else {'ok': False, 'msg': '当前系统不支持自动打开, 目录: '
                          + logcenter.logs_dir()})
        return self._call(run)

    # ── 下载目录(2026-12-23 第三十三批) ──
    #   客户在右上角「卡密」旁边点「下载目录」→ 弹系统文件夹选择框 → 选完存本地,
    #   下次开 EXE 不用再改一次。默认还是原来的 %LOCALAPPDATA%\doubaoClient\downloads。
    def app_download_dir(self) -> dict:
        def run():
            return {'ok': True, 'msg': '', 'data': {
                'path': paths.downloads_dir(),
                'custom': bool(paths.get_download_dir()),
                'default': paths.default_downloads_dir()}}
        return self._call(run)

    def app_download_dir_pick(self) -> dict:
        """弹文件夹选择框; 客户选完立刻生效并记住(下次开 EXE 还在)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口还没准备好, 稍后再试'}
            try:
                res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '打开文件夹选择失败: %s' % str(e)[:120]}
            p = ''
            if res:
                p = str(res[0] if isinstance(res, (list, tuple)) else res).strip()
            if not p:
                return {'ok': False, 'msg': '未选择目录, 下载路径没改',
                        'data': {'path': paths.downloads_dir()}}
            paths.set_download_dir(p)
            bridge_log('下载目录已改为: %s' % p)
            return {'ok': True, 'msg': '下载目录已改为: %s' % p,
                    'data': {'path': paths.downloads_dir(), 'custom': True,
                             'default': paths.default_downloads_dir()}}
        return self._call(run)

    def app_download_dir_reset(self) -> dict:
        def run():
            paths.set_download_dir('')
            bridge_log('下载目录已恢复默认: %s' % paths.downloads_dir())
            return {'ok': True, 'msg': '已恢复默认下载目录',
                    'data': {'path': paths.downloads_dir(), 'custom': False,
                             'default': paths.default_downloads_dir()}}
        return self._call(run)

    def export_diagnose(self) -> dict:
        """一键导出诊断包(logs/*.log + crash.log 打 zip, 升级失败/任何异常都靠它取证)。
        导出后自动打开所在目录, 用户直接把 zip 发回给代理/开发即可排查。"""
        def run():
            from . import logcenter
            try:
                zip_path = logcenter.export_zip()
            except Exception as e:  # noqa: BLE001 导出失败要给人话, 不能静默
                update_log('诊断包导出失败: %s: %s' % (e.__class__.__name__, e), level='error')
                return {'ok': False, 'msg': '导出失败: %s' % e.__class__.__name__}
            update_log('已导出诊断包: %s' % zip_path)
            out_dir = os.path.dirname(zip_path)
            try:
                if os.name == 'nt':
                    os.startfile(out_dir)  # noqa: S606 仅 Windows 打包环境运行
            except Exception:  # noqa: BLE001 打不开目录不影响导出结果
                pass
            return {'ok': True, 'msg': '诊断包已导出: %s (直接把这个 zip 发回来即可排查)' % zip_path}
        return self._call(run)

    def set_scratch_on_screen(self, on: bool = None) -> dict:
        """把豆包浏览器(scratch/扫码窗口)调到屏幕上或收回。不传 on = 取反。
        问题3(2026-10-28)后每个窗口在监控里另有独立按钮, 见 set_window_on_screen。"""
        def run():
            on_v = (not self._scratch_on_screen) if on is None else bool(on)
            r = self._engine.set_scratch_on_screen(on_v)
            if r.get('ok'):
                self._scratch_on_screen = on_v
                return {'ok': True, 'msg': ('浏览器已调到屏幕上, 可直接操作' if on_v
                                            else '浏览器已收回屏幕外'),
                        'data': {'on': on_v}}
            return {'ok': False, 'msg': r.get('msg') or '操作失败'}
        return self._call(run)

    # ── 九宫格人机校验: 人工处理(2026-12-20) ──────────────────────
    # 引擎侧检测到校验 → 这里弹窗请客户动手 → 客户点「确定」→ 引擎把该账号的
    # 豆包浏览器调到屏幕并置于 EXE 之上 → 客户拖完 → 引擎继续。
    def _captcha_request(self, account_key: str, account_name: str = ''):
        """engine 请求弹窗请客户人工过校验; 返回 CaptchaGate(引擎侧等确认)。

        推不动 UI(窗口未就绪)时返回 None —— 引擎会按「校验未处理」判失败,
        绝不在客户不知情的情况下自动绕过校验。
        """
        key = str(account_key or '')
        gate = captcha_gate_mod.CaptchaGate(key, account_name)
        gate.on_event = self._captcha_event
        with self._captcha_lock:
            self._captcha_gates[key] = gate
        if not self._push('captcha_required', {'key': key, 'name': account_name or key}):
            with self._captcha_lock:
                self._captcha_gates.pop(key, None)
            bridge_log('人机校验: UI 未就绪, 无法弹窗(%s)' % (key or '-'), level='error')
            return None
        bridge_log('人机校验: 已弹窗请客户人工处理(%s %s)'
                   % (account_name or key, key))
        return gate

    def _captcha_event(self, stage: str, payload: dict = None) -> None:
        """engine → UI 的校验阶段事件(opened / resolved / failed)。"""
        try:
            self._push('captcha_' + str(stage), dict(payload or {}))
        except Exception:  # noqa: BLE001 推不动也不许影响引擎
            pass

    def captcha_confirm(self, key: str = '') -> dict:
        """UI: 客户在弹窗点了「确定」→ 放开门闩(引擎据此把浏览器调出来)。

        这里只放行 Event, 不碰 playwright 对象 —— 调屏由账号 worker 线程自己做,
        从 UI 线程走 manager 队列会等正在跑任务的 worker → 死锁。
        """
        k = str(key or '')
        with self._captcha_lock:
            gate = self._captcha_gates.get(k)
        if gate is None:
            return {'ok': False, 'msg': '没有待处理的人机校验'}
        gate.confirm()
        bridge_log('人机校验: 客户已确认(%s)' % (k or '-'))
        return {'ok': True}

    def captcha_retract(self, key: str = '') -> dict:
        """UI: 客户在弹窗点了「收回浏览器」→ 把豆包浏览器窗口收回去。

        收回 = 摘掉置顶 + 最小化到任务栏。收回成功后 UI 才关掉遮罩, 客户可以
        继续操作本程序; 还要继续过校验时点任务栏上的浏览器图标唤回即可。

        纯 ctypes, 不经 manager 队列 —— 账号 worker 正忙着跑这个任务, 走队列
        会等那个 worker → 死锁(同 captcha_gate 模块顶部约束①)。
        """
        k = str(key or '')

        def run():
            name = ''
            with self._captcha_lock:
                gate = self._captcha_gates.get(k)
            # ⚠ 2026-12-20 复查: 原来 gate 找不到时 name='' → hint 变成
            #   MARKER + 过期 key, 匹配不到任何窗口 → 会落到"认领任意带标记窗口"的分支,
            #   可能收走**别的账号**正在做的校验窗口。这里直接判定失败。
            if gate is None:
                return {'ok': False, 'msg': '没有待处理的人机校验, 请重新触发'}
            name = getattr(gate, 'account_name', '') or ''
            # 带唯一 key 是为了同名昵称的账号不会互相认错窗口(2026-12-20 复查)
            # 2026-11-02(问题1): 任务列表带发起豆包号昵称(account_key → 账号备注名),
            hint = captcha_gate_mod.CAPTCHA_MARKER + (name or k) + '·' + k
            r = captcha_gate_mod.retract_chromium(hint)
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '收回浏览器窗口失败'}
            bridge_log('人机校验: 客户已收回浏览器窗口(%s)' % (k or '-'))
            return {'ok': True, 'msg': '浏览器窗口已收回, 可继续操作本程序',
                    'data': {'hwnd': r.get('hwnd')}}
        return self._call(run)


    def set_window_on_screen(self, key: str, on: bool = None) -> dict:
        """问题3(2026-10-28): 把"某一个"浏览器窗口调到屏幕上/收回(监控弹窗里
        每个窗口各自的按钮)。key='_scratch' 或账号 key; 不传 on = 取反。"""
        def run():
            r = self._engine.set_window_on_screen(str(key or ''), on)
            if r.get('ok'):
                if str(key or '') in ('_scratch', '_login') and on is not None:
                    self._scratch_on_screen = bool(on)
                on_v = r.get('on')
                # 2026-12-23(第四十批): 文案点名账号 —— 客户要一眼确认调出来的是哪个号
                label = r.get('name') or str(key or '')[:8]
                return {'ok': True,
                        'msg': ('账号「%s」的窗口已调到屏幕上, 可直接操作' % label) if on_v
                               else ('账号「%s」的窗口已收回屏幕外' % label),
                        'data': {'on': on_v}}
            return {'ok': False, 'msg': r.get('msg') or '操作失败'}
        return self._call(run)

    def set_window_fullscreen(self, key: str, on: bool = None) -> dict:
        """2026-10-29 问题3: 把指定浏览器窗口全屏/退出全屏(监控浮窗每窗口按钮)。

        key='_scratch' 或账号 key; 不传 on = 取反。全屏会自动把窗口调到屏幕上;
        退出全屏回到屏幕上的普通窗口(不自动收回屏幕外)。
        """
        def run():
            r = self._engine.set_window_fullscreen(str(key or ''), on)
            if r.get('ok'):
                if str(key or '') in ('_scratch', '_login'):
                    self._scratch_on_screen = True
                fs = bool(r.get('fullscreen'))
                label = r.get('name') or str(key or '')[:8]
                return {'ok': True,
                        'msg': ('账号「%s」的窗口已全屏' % label) if fs
                               else ('账号「%s」的窗口已退出全屏' % label),
                        'data': {'on': True, 'fullscreen': fs}}
            return {'ok': False, 'msg': r.get('msg') or '操作失败'}
        return self._call(run)

    def browser_snapshot(self) -> dict:
        """「看看浏览器」浮动按钮: 返回全部活跃引擎窗口的实时画面(jpeg dataurl)。

        UI 弹窗约 1.2s 轮询一次; 没有引擎窗口时返回空列表(UI 显示引导文案)。
        取图在各自账号属主线程排队执行, 任务进行中画面刷新会偏慢, 属预期。
        """
        def run():
            shots = self._engine.snapshot_all()
            return {'ok': True, 'data': {'shots': shots,
                                         'on_screen': self._scratch_on_screen}}
        return self._call(run)

    def doubao_browser_login(self, timeout: int = 300) -> dict:
        """浏览器登录豆包账号(RB 式, 2026-12-23 第三十三批)。

        弹一个真正的 Chrome 窗口到豆包登录页, 客户在窗口里正常登录(账号密码 /
        抖音 / 手机扫码都行)。打开豆包页后会自动点一下「登录」把登录框弹出来。

        2026-12-23(第四十批, 用户明确要求): 登录成功后**这个 Chrome 直接关闭** ——
        账号 cookie 已经收进账号记录, 随后会另外启动该账号专属的浏览器; 留着
        登录窗口只会让客户看到两个 Chrome。
        """
        def run():
            if not self._qr_gate.acquire(blocking=False):
                return {'ok': False,
                        'msg': '已有登录在进行中, 请先完成或等 1~2 分钟后再试'}
            try:
                self._qr_active = True
                self._push('doubao_bl', {'stage': 'opening',
                                         'msg': '正在打开浏览器…'})
                data = self._engine.browser_login(
                    timeout=int(timeout or 300),
                    on_status=lambda t: self._push('doubao_bl', {'stage': 'waiting',
                                                                 'msg': str(t or '')}))
                # 2026-12-23(第四十批): 登录用的 Chrome 登录成功后**直接关闭**
                # (引擎里已关), 这里不再 pin scratch —— 留着只会多一个 Chrome 占内存。
                self._scratch_pinned = False
                self._scratch_on_screen = False
                self._push('doubao_bl', {'stage': 'done',
                                         'msg': '登录成功 · 登录窗口已关闭, 账号浏览器已启动'})
                # 账号自己的窗口也预热(豆包自动对话走它)
                threading.Thread(target=self._warm_open_account, args=(data.get('key'),),
                                 name='t15-bl-warmopen', daemon=True).start()
                return {'ok': True,
                        'msg': '登录成功 · 登录窗口已关闭, 账号浏览器已启动',
                        'data': data}
            except Exception as e:  # noqa: BLE001 登录失败/超时 → 可读提示
                return {'ok': False, 'msg': str(e)[:200]}
            finally:
                self._qr_active = False
                self._qr_gate.release()
        return self._call(run)

    def doubao_show_login_browser(self, key: str) -> dict:
        """2026-12-23(第四十批): 登录用的 Chrome 登录成功后已自动关闭, 这个入口作废。

        方法保留(不删)是为了让老前端调它也有明确回执, 而不是报"方法不存在"。
        """
        def run():
            return {'ok': False,
                    'msg': '登录用的浏览器窗口已自动关闭(账号浏览器会另外启动); '
                            '要用请点账号行的「打开浏览器」'}
        return self._call(run)

    def doubao_import_login(self, cookie_json: str, user_agent: str = '', name: str = '') -> dict:
        def run():
            # 2026-11-20 用户实测: 代理后台「复制ck」出来的是 Cookie 头串, 老版直接
            # json.loads 必报「Cookie JSON 格式错误」。解析收口到 parse_cookie_payload,
            # Cookie 串 / JSON object / JSON array / storage state 四类格式全兼容,
            # 代理后台 ck 复制 → exe 粘贴即用, 不用改格式。
            cookie_map = doubao_auth.parse_cookie_payload(cookie_json or '')
            if not cookie_map:
                return {'ok': False,
                        'msg': 'Cookie 格式无法识别: 支持代理后台「复制ck」的 a=b; c=d 串, '
                               '或 JSON( {"sessionid":"…"} / [{"name":"…","value":"…"}] )'}
            try:
                data = self._engine.import_login(cookie_map, user_agent=user_agent, name=name)
            except RuntimeError as e:
                # engine 层业务失败(缺 sessionid / cookie 已失效)转干净提示,
                # 不走 _call 的「客户端异常: RuntimeError: …」兜底口径
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '导入成功', 'data': data}
        return self._call(run)

    def doubao_delete_account(self, key: str) -> dict:
        def run():
            self._engine.close(key)
            doubao_auth.delete_account(key)
            return {'ok': True, 'msg': '已删除'}
        return self._call(run)

    def doubao_open_account(self, key: str) -> dict:
        """手动打开账号 context(登录态校验 + 扩展唤醒), 供任务派发前预热。"""
        def run():
            rec = doubao_auth.load_account(key)
            self._engine.open_account(rec)
            return {'ok': True, 'msg': '已打开', 'data': {'key': key}}
        return self._call(run)

    # ── P2-5: 任务队列(js_api) ──
    def _membership_ok(self) -> str:
        """任务提交前的会员闸(P1)。返回空串=放行, 否则返回拒绝原因。

        会员缓存 60s 失效(防"网页续费后客户端一直拦"的陈旧缓存);
        KickedError 交由 _call 统一转互踢。
        """
        def _ms_of(data):
            # 服务端 /user/me 的 membership 在 user.membership(嵌套), 兼容旧顶层
            if not isinstance(data, dict):
                return None
            ms = data.get('membership')
            if not isinstance(ms, dict):
                ms = (data.get('user') or {}).get('membership')
            return ms if isinstance(ms, dict) else None

        ms = _ms_of(self._me_cache)
        fresh = ms is not None and (time.monotonic() - self._me_cache_at) < 60
        if not fresh:
            try:
                data = self._api.me()
            except KickedError:
                raise
            except Exception as e:  # noqa: BLE001 网络异常宁可挡一次, 不白跑任务
                return '会员状态校验失败(网络异常: %s), 请稍后重试' % e.__class__.__name__
            self._me_cache = data
            self._me_cache_at = time.monotonic()
            ms = _ms_of(data)
        if not isinstance(ms, dict) or not ms.get('is_active'):
            return '会员已过期或未激活, 请先在「卡密激活」兑换后再提交任务'
        return ''

    # 2026-12-09(用户要求): 无限量专区三个菜单(视频专区 / 视频专区-排队多 / 图片专区)
    # 不需要卡密会员激活 —— 它们单独卖套餐(专区开通状态由服务端 t15_ai_xcdh_sub_active
    # 校验), 卡密闸只挡豆包那几条吃算力的通道。这三个类型直接放行。
    # 2026-12-10: ai_db_guest(视频专区-豆包) 走豆包VIP通道, 不吃豆包账号算力,
    # 与无限量专区同口径 —— 同样不拦卡密闸。
    _NO_MEMBERSHIP_TYPES = ('ai_xcdh', 'ai_agnes', 'ai_xcdh_img',
                            'ai_xcdh_opt', 'ai_xcdh_polish', 'ai_db_guest',
                            'ai_rb_director')

    def _membership_gate(self, type_: str = '') -> str:
        """按任务类型放行/拦会员闸(空串=放行)。"""
        if type_ in self._NO_MEMBERSHIP_TYPES:
            return ''
        return self._membership_ok()

    def task_add(self, type_: str, prompt: str, account_key: str = '',
                 params: dict = None, src_id: int = 0) -> dict:
        """入队一个新任务。

        src_id: 编辑重试的源记录 id(0 = 普通新单)。UI 统一按 5 个参数调用
        (编辑重试走 task_edit_retry, 普通走这里), 这里显式收下第 5 个参数,
        免得"多传一个 0"直接把整条提交链路打成 TypeError。
        """
        if src_id:
            # 编辑重试: 派生新记录(原记录保留) + 层数+1
            return self.task_edit_retry(type_, prompt, account_key, params, int(src_id))
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_gate(type_)
            if deny:
                return {'ok': False, 'msg': deny}
            # params: 生成参数(JS 传对象 → pywebview 转 dict), 如图片比例 ratio
            tid = self._queue.add_task(type_, prompt, account_key,
                                       params if isinstance(params, dict) else None)
            # 2026-10-31(日志增强): 参数全量入日志(截 400 字), 参考图路径/尾帧配置可回溯
            bridge_log('任务 #%d 入队 type=%s account=%r prompt=%d字 params=%s'
                       % (tid, type_, account_key or '(自动分配)', len(prompt or ''),
                          json.dumps(params or {}, ensure_ascii=False)[:400]))
            return {'ok': True, 'msg': '任务已加入队列', 'data': {'id': tid}}
        return self._call(run)

    def ai_image_batch_add(self, prompts, mode: str = 't2i', ratio: str = 'auto',
                           ref_paths=None) -> dict:
        """AI绘图批量出图(2026-11-13): 多条提示词一次提交, 每条一个独立队列任务。

        - 参考图只上传一次(全批共用临时直链, 经 params.ref_urls 直通执行器 ——
          执行器本来就支持 ref_urls, UI 一直没用上); i2i 批量若逐任务上传,
          10 条 × 9 图必撞服务端参考图 60 次/小时限流
        - 出图限流(3s 间隔)由执行器进程级节流兜住, 任务并发/排队关系不变
        - 单条失败互不影响: 每条是独立任务, 失败语义与单发一致(可单独重试)
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            lines = []
            for p in (prompts if isinstance(prompts, list) else []):
                p = str(p or '').strip()
                if p:
                    lines.append(p[:2000])      # 与单发口径一致(服务端 3000 截断)
            if not lines:
                return {'ok': False, 'msg': '请输入批量提示词(每行一个画面描述)'}
            if len(lines) > AI_IMAGE_BATCH_MAX:
                return {'ok': False, 'msg': '批量最多 %d 条, 当前 %d 条, 请删减后提交'
                        % (AI_IMAGE_BATCH_MAX, len(lines))}
            # 注意: run() 是闭包, 不能对闭包外参数名重新赋值(读自身会 UnboundLocalError)
            gen_mode = 'i2i' if mode == 'i2i' else 't2i'
            gen_ratio = str(ratio or 'auto').strip() or 'auto'
            paths_ = [str(p).strip() for p in (ref_paths if isinstance(ref_paths, list) else [])
                      if str(p or '').strip()]
            ref_urls = []
            if gen_mode == 'i2i':
                if not paths_:
                    return {'ok': False, 'msg': '图生图模式请先添加参考图, 或切换回「文生图」'}
                for p in paths_:
                    if not os.path.isfile(p):
                        return {'ok': False, 'msg': '参考图不存在: %s' % p}
                bridge_log('批量出图开始上传参考图(%d 张, 全批共用)…' % len(paths_))

                def _prog(msg: str):
                    bridge_log('[批量出图] %s' % msg)

                try:
                    ref_urls = ai_image_mod.upload_ref_images(self._api, paths_, _prog)
                except Exception as e:  # noqa: BLE001 上传失败不建任何任务(整批退回)
                    return {'ok': False, 'msg': str(e)}
            ids = []
            for p in lines:
                params = {'ratio': gen_ratio, 'mode': gen_mode, 'ref_urls': ref_urls}
                ids.append(self._queue.add_task('ai_image', p, '', params))
            bridge_log('批量出图入队 %d 条(模式=%s 比例=%s 参考图=%d 张共用直链)'
                       % (len(ids), gen_mode, gen_ratio, len(ref_urls)))
            return {'ok': True, 'msg': '已加入 %d 个任务, 自动排队依次出图' % len(ids),
                    'data': {'ids': ids, 'count': len(ids)}}
        return self._call(run)

    def task_list(self, limit: int = 50, offset: int = 0, status: str = '',
                  type_: str = '') -> dict:
        def run():
            tasks = self._queue.list_tasks(limit, offset, status, type_)
            # 2026-11-02(问题1): 任务列表带发起豆包号昵称(account_key → 账号备注名),
            # '' = 尚未派发(排队中), 前端显示「自动分配」
            try:
                name_map = {a['key']: (a.get('name') or '') for a in doubao_auth.list_accounts()}
            except Exception:  # noqa: BLE001 账号目录异常不阻断任务列表
                name_map = {}
            for t in tasks:
                t['account_name'] = name_map.get(t.get('account_key') or '', '')
            # 2026-12-18: 老任务的 params 里没有「用了哪个号」(旧版引擎没回写),
            #   用服务端流水(rb_free_tasks: 任务号 → 账号)补齐 → 列表「账号」列不留白。
            try:
                self._fill_rb_accounts(tasks)
            except Exception as e:  # noqa: BLE001 补齐失败不影响任务列表
                bridge_log('RB 任务账号补齐失败(忽略): %s' % e, level='warn')
            return {'ok': True,
                    'data': {'tasks': tasks,
                             'counts': self._queue.counts(),
                             'type_counts': self._queue.type_counts(),
                             # 2026-12-23(第三十五批): 菜单角标要「按类型分开」的排队数
                             'type_pending': self._queue.type_pending_counts()}}
        return self._call(run)

    def nav_badges(self) -> dict:
        """左侧菜单角标: 每个菜单自己的「排队中 + 生成中」任务数。

        2026-12-23(第三十五批): 单独开一个轻量接口 —— 只查本地任务库做分组统计,
        不取任务列表、不触发 RB 账号补齐(那步会问服务端), 3 秒轮询一次也不费劲。
        """
        def run():
            return {'ok': True, 'data': {'type_pending': self._queue.type_pending_counts()}}
        return self._call(run)

    def _fill_rb_accounts(self, tasks: list) -> None:
        """RB 老任务补「账号」列: 本地 params 没有就用服务端流水补。

        服务端 rb_free_tasks 记着「任务号 → 账号」(vip通道每次成功都上报),
        旧版本客户端引擎没把账号写回本地任务, 所以这里按任务号问一次服务端,
        补上后写回本地 params —— 之后这条任务就不用再问了。
        """
        need = []
        for t in tasks:
            if not str(t.get('type') or '').startswith('ai_rb'):
                continue
            try:
                p = json.loads(t.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001 坏 JSON 当没有
                p = {}
            if not isinstance(p, dict):
                p = {}
            if str(p.get('rb_account_used') or p.get('rb_account') or ''):
                continue
            tid = int(t.get('id') or 0)
            if tid > 0:
                need.append(tid)
        if not need:
            return
        # 任务列表 UI 每 3 秒轮询一次 → 60 秒内不重复问服务器
        now = time.time()
        if now - float(getattr(self, '_rb_acc_ask_ts', 0) or 0) < 60:
            return
        self._rb_acc_ask_ts = now
        try:
            data = self._api.request('rb/free_task_map', {'task_refs': need[:200]},
                                     auth=True, timeout=15) or {}
        except Exception as e:  # noqa: BLE001 问不到就算了, 不影响任务列表
            bridge_log('RB 任务账号补齐查询失败(忽略): %s' % e, level='warn')
            return
        amap = (data or {}).get('map') or {}
        if not isinstance(amap, dict):
            return
        for t in tasks:
            tid = int(t.get('id') or 0)
            acc = str(amap.get(str(tid)) or '')
            if not acc or tid <= 0:
                continue
            try:
                self._queue.update_params(tid, {'rb_account_used': acc})
            except Exception as e:  # noqa: BLE001 写回失败不影响本次返回
                bridge_log('RB 任务账号写回失败(忽略): %s' % e, level='warn')
                continue
            try:
                p = json.loads(t.get('params') or '{}') or {}
            except Exception:  # noqa: BLE001
                p = {}
            if not isinstance(p, dict):
                p = {}
            p['rb_account_used'] = acc
            t['params'] = json.dumps(p, ensure_ascii=False)

    def task_get(self, task_id: int) -> dict:
        def run():
            row = self._queue.get(task_id)
            return {'ok': bool(row), 'data': row, 'msg': '' if row else '任务不存在'}
        return self._call(run)

    def task_cancel(self, task_id: int) -> dict:
        return self._call(lambda: self._queue.cancel(int(task_id)))

    def task_retry(self, task_id: int) -> dict:
        return self._call(lambda: self._queue.retry(int(task_id)))

    def task_edit_retry(self, type_: str, prompt: str, account_key: str = '',
                        params: dict = None, src_id: int = 0) -> dict:
        """编辑重试(2026-11-27): 客户在任务列表点「编辑重试」→ 弹窗改提示词/素材 →
        发起一条**新记录**(原记录保留), 并把原记录的编辑重试次数 +1、新记录继承计数。

        素材/提示词都在本机(params 里是本地绝对路径), 不落服务器。
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_gate(type_)
            if deny:
                return {'ok': False, 'msg': deny}
            p = params if isinstance(params, dict) else {}
            n = 0
            if src_id:
                r = self._queue.edit_retry_base(int(src_id))
                if not r.get('ok'):
                    return {'ok': False, 'msg': r.get('msg') or '原记录不存在'}
                n = int((r.get('data') or {}).get('edit_retries') or 0) + 1   # 新记录层数 = 源 +1
            if src_id:
                p['_retry_of'] = int(src_id)
            tid = self._queue.add_task(type_, prompt, account_key, p, edit_retries=n)
            bridge_log('编辑重试 #%d → 新任务 #%d (第%d次) type=%s prompt=%d字'
                       % (int(src_id or 0), tid, n, type_, len(prompt or '')))
            return {'ok': True, 'msg': '已发起新的生成记录', 'data': {'id': tid, 'edit_retries': n}}
        return self._call(run)

    def task_delete(self, task_id: int) -> dict:
        """删除单条任务记录(只删终态; 只删库记录, downloads/ 产物文件不动)。"""
        return self._call(lambda: self._queue.delete_task(int(task_id)))

    def task_clear(self, type_: str = '') -> dict:
        """一键清空任务记录(默认按类型; 进行中的保留并提示)。"""
        return self._call(lambda: self._queue.clear_tasks(str(type_ or '')))

    def paused_accounts(self) -> dict:
        """登录态失效被暂停派发的账号列表(P1, UI 顶部横幅用)。"""
        return self._call(lambda: {'ok': True, 'data': {'list': self._queue.paused_accounts()}})

    def resume_account(self, key: str) -> dict:
        return self._call(lambda: self._queue.resume_account(str(key or '')))

    def downloads_list(self) -> dict:
        """列出本地 downloads/ 产物(UI 文件面板用)。"""
        def run():
            d = paths.downloads_dir()
            items = []
            for fn in sorted(os.listdir(d), reverse=True):
                fp = os.path.join(d, fn)
                if os.path.isfile(fp):
                    items.append({'name': fn, 'path': fp, 'size': os.path.getsize(fp),
                                  'mtime': int(os.path.getmtime(fp))})
            return {'ok': True, 'data': {'items': items[:200]}}
        return self._call(run)

    def reveal_path(self, path: str = '') -> dict:
        """资源管理器打开目录/定位文件(Windows only, 其它平台返回路径)。"""
        def run():
            target = str(path or '').strip() or paths.downloads_dir()
            if not os.path.exists(target):
                return {'ok': False, 'msg': '路径不存在: %s' % target}
            if os.name == 'nt':
                if os.path.isdir(target):
                    os.startfile(target)  # noqa: S606
                else:
                    subprocess.Popen(  # noqa: S606 explorer 选中文件
                        ['explorer', '/select,', os.path.normpath(target)])
            return {'ok': True, 'data': {'path': target}}
        return self._call(run)

    # ── 本地视频拼接(2026-11-14): 用户本机 ffmpeg 直拼, 全程不经服务器/不耗算力 ──
    # 链路: 系统对话框选片(本地路径直用) → bridge 起本地 ffmpeg → merge_event 推进度
    # → 成品落 downloads/。唯一的服务端交互是提交前的会员校验(与任务提交同口径)。
    MERGE_PICK_TYPES = ('视频文件 (*.mp4;*.mov;*.webm;*.mkv;*.avi;*.m4v;*.ts;*.flv)',
                        '所有文件 (*.*)')

    def merge_tools(self) -> dict:
        """ffmpeg/ffprobe 可用性诊断(进入拼接页时校验一次, 失败给安装引导文案)。"""
        def run():
            return {'ok': True, 'data': video_merge.tools_ok()}
        return self._call(run)

    def merge_pick(self) -> dict:
        """系统文件选择器多选视频(拼接片段)。本地绝对路径直用, 不上传任何文件。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=True,
                    file_types=self.MERGE_PICK_TYPES)
            except Exception as e:  # noqa: BLE001 取消/异常按空选处理
                bridge_log('拼接选片对话框异常(按取消处理): %s' % e)
                res = None
            items = []
            for p in (res if isinstance(res, (list, tuple)) else ([res] if res else [])):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                if os.path.splitext(p)[1].lower() not in video_merge.VIDEO_EXTS:
                    return {'ok': False,
                            'msg': '不支持的格式「%s」, 仅支持 %s'
                                   % (os.path.basename(p),
                                      ' / '.join(e.lstrip('.').upper()
                                                 for e in video_merge.VIDEO_EXTS))}
                items.append({'path': p, 'name': os.path.basename(p),
                              'size': os.path.getsize(p)})
            if not items:
                return {'ok': True, 'msg': '未选择视频', 'data': {'items': []}}
            return {'ok': True, 'data': {'items': items}}
        return self._call(run)

    def merge_start(self, file_paths, name: str = '', mode: str = 'auto',
                    enhance=None) -> dict:
        """新建拼接作业。同步段做探测+计划(秒级, UI 按钮转圈), 拼接在后台线程跑。

        会员闸与 task_add 同口径 —— 拼接是会员功能, 但纯本地执行不耗算力值。
        enhance: 一键成片参数 {enabled, random, transition, filters, spec, td,
                 title, subtitle, bgm}; 全程本地 ffmpeg, 不上传任何素材。
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            paths_ = [str(p or '').strip()
                      for p in (file_paths if isinstance(file_paths, list) else [])
                      if str(p or '').strip()]
            enh = enhance if isinstance(enhance, dict) else None
            try:
                job = self._merge.start(paths_, name=str(name or '').strip(),
                                        mode=str(mode or 'auto').strip(), enhance=enh)
            except video_merge.MergeError as e:  # 可读失败(片段坏/超限/已有任务在跑)
                return {'ok': False, 'msg': str(e)}
            bridge_log('拼接作业 #%d 开始: %d 段 模式=%s 总时长=%.1fs'
                       % (job['id'], len(job.get('files') or []), job.get('mode'),
                          job.get('total_dur') or 0))
            return {'ok': True, 'msg': '拼接已开始', 'data': {'job': self._merge.view(job)}}
        return self._call(run)

    def merge_list(self, page: int = 1, page_size: int = 10) -> dict:
        """拼接作业分页列表(新→旧)。"""
        def run():
            try:
                data = self._merge.list_jobs(int(page or 1), int(page_size or 10))
            except (TypeError, ValueError):
                data = self._merge.list_jobs(1, 10)
            return {'ok': True, 'data': data}
        return self._call(run)

    def merge_cancel(self, job_id: int) -> dict:
        def run():
            try:
                return self._merge.cancel(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def merge_delete(self, job_id: int) -> dict:
        def run():
            try:
                return self._merge.delete(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def merge_thumb(self, path: str) -> dict:
        """视频抽帧缩略图(dataURL)。带 sha1(路径|mtime) 缓存, 选择网格/成品卡共用。"""
        def run():
            try:
                return self._merge.thumb(str(path or ''))
            except Exception as e:  # noqa: BLE001 缩略图失败不影响功能主体
                return {'ok': False, 'msg': '%s: %s' % (e.__class__.__name__, e)}
        return self._call(run)

    # 一键成片附加素材选择器(kind → 文件类型过滤): 字幕 .srt/.ass/.ssa, 音乐常见音频
    MERGE_ASSET_KINDS = {
        'subtitle': ('字幕文件 (*.srt;*.ass;*.ssa)',
                     '所有文件 (*.*)'),
        'audio': ('音频文件 (*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg)',
                  '所有文件 (*.*)'),
    }
    MERGE_ASSET_EXTS = {
        'subtitle': video_merge.SUB_EXTS,
        'audio': video_merge.AUDIO_EXTS,
    }

    def merge_pick_asset(self, kind: str) -> dict:
        """系统文件选择器单选一键成片附加素材(字幕/BGM)。本地路径直用, 不上传。"""
        kind = str(kind or '').strip().lower()
        if kind not in self.MERGE_ASSET_KINDS:
            return {'ok': False, 'msg': '素材类型错误'}
        exts = self.MERGE_ASSET_EXTS[kind]

        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False,
                    file_types=self.MERGE_ASSET_KINDS[kind])
            except Exception as e:  # noqa: BLE001 取消/异常按空选处理
                bridge_log('拼接素材选择对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择文件', 'data': {'item': None}}
            if os.path.splitext(p)[1].lower() not in exts:
                return {'ok': False,
                        'msg': '不支持的格式「%s」, 仅支持 %s'
                               % (os.path.basename(p),
                                  ' / '.join(e.lstrip('.').upper() for e in exts))}
            return {'ok': True, 'data': {'item': {'path': p, 'name': os.path.basename(p),
                                                  'size': os.path.getsize(p)}}}
        return self._call(run)

    # ── 剧本模式(2026-11-18, 移植 test10 DoubaoScript): js_api 接口面 ──
    # 拆剧/角色归纳/定妆照/逐集生成全部经任务队列复用现役豆包引擎(纯本地执行),
    # 流程推进在 ScriptOrch(队列终态回调按库状态推进), 这里只做 会员闸+参数整形+异常转msg
    def _script_gate(self) -> str:
        """剧本动作的登录闸。

        2026-12-09: 剧本模式已迁进「视频专区」(创作模式), 那三个专区不卡卡密激活 ——
        拆剧走豆包对话(烧用户自己的豆包号), 定妆照走图片专区(有专区套餐闸),
        所以这里不再要卡密会员。
        """
        if not self._auth.is_logged_in:
            return '请先登录'
        return ''

    @staticmethod
    def _script_exec(fn) -> dict:
        """编排器调用收口: ValueError=业务规则(剧本不存在/集数超限等)转 ok:false msg。"""
        try:
            data = fn()
        except ValueError as e:
            return {'ok': False, 'msg': str(e)}
        if isinstance(data, dict):
            data.pop('ok', None)
        return {'ok': True, 'data': data}

    @staticmethod
    def _script_opts(options) -> dict:
        """pywebview 传参整形: JS 端可能传 null/undefined, 一律归一 dict。"""
        return options if isinstance(options, dict) else {}

    def script_list(self) -> dict:
        def run():
            # 走编排器统一收口 → {ok, data: {data: rows}}(UI 取 r.data.data, 与 detail 同构)
            return self._script_exec(lambda: self._script.list_scripts())
        return self._call(run)

    def script_detail(self, script_id) -> dict:
        def run():
            return self._script_exec(lambda: self._script.detail(int(script_id or 0)))
        return self._call(run)

    def script_create_auto(self, title: str, script_text: str,
                           char_bible: str = '', options: dict = None) -> dict:
        """自动剧本模式: 剧本正文一键拆集 → 角色归纳 → 定妆照 → (开关)逐集生成。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            sid = self._script.create_auto(
                str(title or ''), str(script_text or ''), str(char_bible or ''),
                self._script_opts(options))
            return {'ok': True, 'msg': '剧本已创建, 拆剧进行中', 'data': {'id': sid}}
        return self._call(run)

    def script_create_manual(self, title: str, char_bible: str = '',
                             options: dict = None) -> dict:
        """剧本模式: 空剧本手动逐集添加(不发起任务, 不设会员闸)。"""
        def run():
            sid = self._script.create_manual(
                str(title or ''), str(char_bible or ''), self._script_opts(options))
            return {'ok': True, 'msg': '剧本已创建, 可手动添加集', 'data': {'id': sid}}
        return self._call(run)

    def script_split(self, script_id, force: bool = False) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(
                lambda: self._script.start_split(int(script_id or 0), bool(force)))
        return self._call(run)

    def script_char_sheet(self, script_id) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(lambda: self._script.start_char_sheet(int(script_id or 0)))
        return self._call(run)

    def script_char_img_requeue(self, script_id, char_name: str) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(
                lambda: self._script.requeue_char_image(int(script_id or 0),
                                                        str(char_name or '')))
        return self._call(run)

    def script_char_variant(self, script_id, char_name: str) -> dict:
        """定妆照多出一张(2026-11-26 角色卡系统): 锁定形象不动, 新图进候选池。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                r = self._script.requeue_char_image(int(script_id or 0),
                                                    str(char_name or ''), variant=True)
            except ValueError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '候选图生成中, 完成后可在角色卡挑选',
                    'data': {'task_id': r.get('task_id')}}
        return self._call(run)

    def script_char_set_path(self, script_id, char_name: str, path: str) -> dict:
        """挑图锁定(2026-11-26): 把候选池某张设为锁定形象, 原形象回候选池。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                r = self._script.set_char_path(int(script_id or 0),
                                               str(char_name or ''), str(path or ''))
            except ValueError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': r.get('msg') or '已锁定该形象'}
        return self._call(run)

    def script_generate_episode(self, ep_id, gen: dict = None) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(
                lambda: self._script.generate_episode(int(ep_id or 0), self._script_opts(gen)))
        return self._call(run)

    def script_generate_all(self, script_id, gen: dict = None) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(
                lambda: self._script.generate_all(int(script_id or 0), self._script_opts(gen)))
        return self._call(run)

    def script_update(self, script_id, title: str = None, char_bible: str = None,
                      script_text: str = None, options: dict = None, gen: dict = None,
                      auto_prep=None, auto_generate=None) -> dict:
        def run():
            kw = {}
            if title is not None:
                kw['title'] = str(title)
            if char_bible is not None:
                kw['char_bible'] = str(char_bible)
            if script_text is not None:
                kw['script_text'] = str(script_text)
            if isinstance(options, dict):
                kw['options'] = options
            if isinstance(gen, dict):
                kw['gen'] = gen
            if auto_prep is not None:
                kw['auto_prep'] = bool(auto_prep)
            if auto_generate is not None:
                kw['auto_generate'] = bool(auto_generate)
            return self._script_exec(lambda: self._script.update_script(int(script_id or 0), **kw))
        return self._call(run)

    def script_delete(self, script_id) -> dict:
        def run():
            return self._script_exec(lambda: self._script.delete_script(int(script_id or 0)))
        return self._call(run)

    def script_episode_add(self, script_id, content: str, summary: str = '') -> dict:
        def run():
            def _add():
                eid = self._script.add_episode(int(script_id or 0),
                                               str(content or ''), str(summary or ''))
                ep = self._script.store.get_episode(eid) or {}
                return {'id': eid, 'episode_no': ep.get('episode_no') or ''}
            return self._script_exec(_add)
        return self._call(run)

    def script_episode_update(self, ep_id, content: str = None, summary: str = None) -> dict:
        def run():
            kw = {}
            if content is not None:
                kw['content'] = str(content)
            if summary is not None:
                kw['summary'] = str(summary)
            return self._script_exec(lambda: self._script.update_episode(int(ep_id or 0), **kw))
        return self._call(run)

    def script_episode_delete(self, ep_id) -> dict:
        def run():
            return self._script_exec(lambda: self._script.delete_episode(int(ep_id or 0)))
        return self._call(run)

    def script_merge(self, script_id, mode: str = 'auto') -> dict:
        """剧本整片合并: 委托现役本地拼接 MergeManager(纯本地 ffmpeg, 不经服务器)。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            return self._script_exec(
                lambda: self._script.merge(int(script_id or 0), str(mode or 'auto')))
        return self._call(run)

    # ── 本地工具箱(2026-11-17): 音频提取/消音/压缩转格式/倍速/转GIF/视频切片/
    # 智能字幕/文案提取 —— 全部用户本机 ffmpeg + whisper 执行, 不经服务器 ──
    # 文件选择类型: 工具箱整体是"选一个视频/音频文件"的口径
    TOOL_PICK_TYPES = ('媒体文件 (*.mp4;*.mov;*.webm;*.mkv;*.avi;*.m4v;*.ts;*.flv;'
                       '*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg)',
                       '视频文件 (*.mp4;*.mov;*.webm;*.mkv;*.avi;*.m4v;*.ts;*.flv)',
                       '音频文件 (*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg)',
                       '所有文件 (*.*)')

    def tool_status(self) -> dict:
        """组件诊断 + 单并发占用情况(工具箱/字幕/文案页进入时校验)。"""
        def run():
            st = self._tools.tools_status()
            st['running'] = self._tools.has_running()
            st['running_kind'] = self._tools.running_kind()
            return {'ok': True, 'data': st}
        return self._call(run)

    def tool_pick(self) -> dict:
        """系统文件选择器单选视频/音频(工具箱各功能共用)。本地路径直用, 不上传。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False,
                    file_types=self.TOOL_PICK_TYPES)
            except Exception as e:  # noqa: BLE001 取消/异常按空选处理
                bridge_log('工具箱选片对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择文件', 'data': {'item': None}}
            return {'ok': True, 'data': {'item': {'path': p, 'name': os.path.basename(p),
                                                  'size': os.path.getsize(p)}}}
        return self._call(run)

    def tool_start(self, kind: str, params: dict = None) -> dict:
        """新建本地工具作业(单并发闸: 已有作业在跑时 LocalJobs 返回可读失败)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                job = self._tools.start(str(kind or '').strip(),
                                        params if isinstance(params, dict) else {})
            except local_jobs.ToolError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001 参数手误等兜底
                return {'ok': False, 'msg': '发起失败: %s' % str(e)[:200]}
            bridge_log('工具作业 #%d 开始 kind=%s params=%s'
                       % (job['id'], job.get('kind'),
                          str(params or {})[:300]))
            return {'ok': True, 'msg': '任务已开始', 'data': {'job': self._tools.view(job)}}
        return self._call(run)

    def tool_model_download(self) -> dict:
        """手动下载语音识别模型(独立作业, 字幕/文案页"下载模型"按钮)。"""
        def run():
            try:
                r = self._tools.model_download()
            except local_jobs.ToolError as e:
                return {'ok': False, 'msg': str(e)}
            if isinstance(r, dict) and r.get('ok') and r.get('data', {}).get('ready'):
                return r
            return {'ok': True, 'msg': '模型下载已开始', 'data': {'job': self._tools.view(r)}}
        return self._call(run)

    def tool_list(self, page: int = 1, page_size: int = 10, kind: str = '') -> dict:
        """工具作业分页列表(新→旧), kind 可选过滤。"""
        def run():
            try:
                data = self._tools.list_jobs(int(page or 1), int(page_size or 10),
                                             str(kind or '').strip())
            except (TypeError, ValueError):
                data = self._tools.list_jobs(1, 10)
            return {'ok': True, 'data': data}
        return self._call(run)

    def tool_get(self, job_id: int) -> dict:
        def run():
            job = self._tools.get_job(int(job_id or 0))
            if not job:
                return {'ok': False, 'msg': '任务不存在'}
            return {'ok': True, 'data': {'job': self._tools.view(job)}}
        return self._call(run)

    def tool_cancel(self, job_id: int) -> dict:
        def run():
            try:
                return self._tools.cancel(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def tool_delete(self, job_id: int) -> dict:
        def run():
            try:
                return self._tools.delete(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def subtitle_export_jianying(self, job_id) -> dict:
        """字幕任务成果 → 剪映草稿(源视频轨 + SRT 文本轨, 纯本地直写)。

        草稿目录沿用分镜台配置; 未找到时弹系统对话框让用户选一次并记住。
        """
        def run():
            job = self._tools.get_job(int(job_id or 0))
            if not job:
                return {'ok': False, 'msg': '任务不存在'}
            if (str(job.get('kind') or '') != 'subtitle'
                    or job.get('status') != 'done'):
                return {'ok': False, 'msg': '仅已完成的字幕任务可导出剪映草稿'}
            result = job.get('result') or {}
            probe = result.get('probe') or {}
            if not (probe.get('w') and probe.get('h')):
                return {'ok': False,
                        'msg': '该任务是纯音频识别(没有视频画面), 无法导出剪映草稿'}
            srt = ''
            for f in (result.get('files') or []):
                p = str(f.get('path') or '')
                if p.lower().endswith('.srt') and os.path.isfile(p):
                    srt = p
                    break
            if not srt:
                return {'ok': False, 'msg': '该任务的 SRT 字幕文件不存在, 无法导出'}
            src = str(job.get('src_file') or '')
            if not os.path.isfile(src):
                return {'ok': False, 'msg': '源视频已被移动或删除, 无法导出剪映草稿'}
            cfg = self._sb_cfg()
            root = jianying_draft_mod.resolve_draft_root(
                str(cfg.get('jianying_draft_root') or ''))
            if not root.get('path'):
                p = self._pick_draft_root_dialog()
                if not p:
                    return {'ok': False,
                            'msg': '未找到剪映草稿目录, 已取消导出(可先在分镜台设置草稿位置)'}
                self._sb_cfg_set('jianying_draft_root', p)
                root = jianying_draft_mod.resolve_draft_root(p)
            fp = video_merge._locate('ffprobe')
            if not fp:
                return {'ok': False,
                        'msg': '客户端未内置 ffprobe 组件, 请更新客户端后再导出'}
            ratio = '16:9' if (probe.get('w') or 0) > (probe.get('h') or 0) else '9:16'
            title = os.path.splitext(os.path.basename(src))[0] or '字幕草稿'
            bridge_log('剪映字幕导出开始: job=%s src=%s srt=%s'
                       % (job.get('id'), src, srt))
            try:
                r = jianying_draft_mod.export_subtitle_draft(
                    src, srt, title, root['path'], ratio=ratio, ffprobe=fp,
                    log=lambda m: bridge_log('剪映字幕导出: %s' % m))
            except jianying_draft_mod.DraftExportError as e:
                bridge_log('剪映字幕导出失败: %s' % e, level='error')
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001 兜底报用户可读错误
                bridge_log('剪映字幕导出异常: %s\n%s'
                           % (e, traceback.format_exc()), level='error')
                return {'ok': False, 'msg': '导出失败: %s' % e}
            if r.get('ok'):
                data = r.get('data') or {}
                bridge_log('剪映字幕导出完成: %s (字幕 %d 条)'
                           % (data.get('draft_path'), data.get('text_count') or 0))
                return {'ok': True,
                        'msg': '已写入剪映草稿「%s」, 打开剪映即可看到视频+可编辑字幕'
                               % title, 'data': data}
            return r
        return self._call(run)

    # ── 参考图选择(2026-10-31 问题3, test10 #doubao-video 同款) ──
    REF_IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp')   # 服务端 h3_ref_upload 只认 PNG/JPG/WEBP 魔数, 放 .bmp 会在上传时被拒
    REF_IMAGE_MAX_MB = 10

    def pick_ref_images(self, multiple: bool = True) -> dict:
        """系统文件选择器选参考图(视频表单「参考图/尾帧图」用)。

        返回 {ok, data:{items:[{path,name,size}]}}; 单/multiple 双模式共用。
        选中即回本地绝对路径 —— EXE 任务在用户本机跑, 参考图直接从原路径挂载,
        不需要 test10 那套"先传服务器再拿路径"的链路。
        """
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            types = ('图片文件 (*.png;*.jpg;*.jpeg;*.webp)', '所有文件 (*.*)')
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=bool(multiple), file_types=types)
            except Exception as e:  # noqa: BLE001 用户取消/对话框异常都按空选处理
                bridge_log('文件选择对话框异常(按取消处理): %s' % e)
                res = None
            items = []
            for p in (res or []):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                if os.path.splitext(p)[1].lower() not in self.REF_IMAGE_EXTS:
                    continue
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size > self.REF_IMAGE_MAX_MB * 1024 * 1024:
                    # 报错带实测大小: 与 pick_dh_asset 同口径, 用户一眼看清实测值
                    return {'ok': False, 'msg': '「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再选'
                            % (os.path.basename(p), size / 1048576.0, self.REF_IMAGE_MAX_MB)}
                items.append({'path': p, 'name': os.path.basename(p), 'size': size})
            if not items:
                return {'ok': True, 'msg': '未选择图片', 'data': {'items': []}}
            return {'ok': True, 'data': {'items': items}}
        return self._call(run)

    # ── 小说内容下载(2026-12-25 第五十二批) ──
    #   参照软件「AIGC工作台」的「小说内容下载」1:1 复刻:
    #   搜索(书名/作者) → 详情页 → 章节列表 → 读单章正文 → 合并整本 txt → 按章拆分成每章一个文件。
    #   ★ 纯本机下载: 不经服务器、不耗算力、不产生任何计费项(UI 上也不挂算力角标)。
    #   落盘口径复用客户端现有的「下载目录」: <下载目录>/小说/<书名>.txt
    def novel_list_sources(self) -> dict:
        """列出可用书源(七猫专用模式 + 通用站), 供前端多选并行搜索。"""
        def run():
            return {'ok': True, 'msg': '', 'data': {'sources': novel_dl_mod.list_sources()}}
        return self._call(run)

    def novel_search(self, keyword: str = '', page: int = 1, sources: str = '') -> dict:
        """按书名/作者搜索。sources=逗号分隔的书源 key, 空=全部(并行搜)。"""
        def run():
            kw = str(keyword or '').strip()
            if not kw:
                return {'ok': False, 'msg': '请输入书名或作者'}
            keys = [k.strip() for k in str(sources or '').split(',') if k.strip()]
            if not keys:
                keys = novel_dl_mod.list_source_keys()
            try:
                pg = max(1, int(page or 1))
            except (TypeError, ValueError):
                pg = 1
            errs = []

            def on_err(key, msg):
                errs.append('%s: %s' % (key, str(msg)[:120]))

            try:
                items = novel_dl_mod.search_sources(keys, kw, pg, on_err)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '搜索失败: %s' % str(e)[:160]}
            return {'ok': True, 'msg': '搜到 %d 条' % len(items),
                    'data': {'items': items, 'errors': errs, 'sources': keys}}
        return self._call(run)

    def novel_qimao_detail(self, book_id: str = '') -> dict:
        """七猫专用模式的书籍详情(走 api-bc 网关, 失败自动兜底详情页)。"""
        def run():
            bid = str(book_id or '').strip()
            if not bid:
                return {'ok': False, 'msg': '缺少书籍 ID'}
            try:
                d = novel_dl_mod.get_source('qimao').detail(bid)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            return {'ok': True, 'msg': '', 'data': {'detail': d}}
        return self._call(run)

    def novel_list_chapters(self, source: str = '', book_id: str = '', url: str = '') -> dict:
        """列章节(详情 + 章节目录一次拿全, 供预览/下载用)。"""
        def run():
            try:
                src = novel_dl_mod.get_source(source)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            try:
                detail = src.detail(book_id or url)
                chs = src.chapters(detail)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            return {'ok': True, 'msg': '共 %d 章' % len(chs),
                    'data': {'chapters': chs, 'detail': detail}}
        return self._call(run)

    def novel_read_chapter(self, source: str = '', chapter: dict = None) -> dict:
        """读单章正文(预览用)。"""
        def run():
            try:
                src = novel_dl_mod.get_source(source)
                text = src.chapter_text(chapter if isinstance(chapter, dict) else {})
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            return {'ok': True, 'msg': '', 'data': {'text': text}}
        return self._call(run)

    def novel_download(self, source: str = '', book: dict = None, chapters: list = None) -> dict:
        """发起下载任务(整本或选中章节)。后台线程跑, 立刻返回 task id。"""
        def run():
            b = book if isinstance(book, dict) else {}
            try:
                task = novel_dl_mod.get_tasks().start_download(
                    str(source or ''), b, chapters if isinstance(chapters, list) else None)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            return {'ok': True, 'msg': '下载任务已开始', 'data': {'task': task}}
        return self._call(run)

    def novel_progress(self, task_id: int = 0) -> dict:
        """下载任务进度。"""
        def run():
            try:
                t = novel_dl_mod.get_tasks().progress(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
            if not t:
                return {'ok': False, 'msg': '任务不存在'}
            return {'ok': True, 'msg': '', 'data': {'task': t}}
        return self._call(run)

    def novel_cancel(self, task_id: int = 0) -> dict:
        """取消下载任务。"""
        def run():
            try:
                return novel_dl_mod.get_tasks().cancel(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def novel_split(self, path: str = '', start: int = 0, end: int = 0, title: str = '') -> dict:
        """按章拆分: 把整本 txt 拆成每章一个文件(可指定起止章)。"""
        def run():
            try:
                task = novel_dl_mod.get_tasks().start_split(
                    str(path or ''), start, end, title)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
            return {'ok': True, 'msg': '拆分任务已开始', 'data': {'task': task}}
        return self._call(run)

    def novel_split_preview(self, path: str = '') -> dict:
        """拆分预览: 只读文件报章节清单, 不落盘。"""
        def run():
            try:
                return novel_dl_mod.get_tasks().split_preview(str(path or ''))
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)[:200]}
        return self._call(run)

    def novel_split_progress(self, task_id: int = 0) -> dict:
        """拆分任务进度。"""
        def run():
            try:
                t = novel_dl_mod.get_tasks().progress(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
            if not t:
                return {'ok': False, 'msg': '任务不存在'}
            return {'ok': True, 'msg': '', 'data': {'task': t}}
        return self._call(run)

    def novel_split_cancel(self, task_id: int = 0) -> dict:
        """取消拆分任务。"""
        def run():
            try:
                return novel_dl_mod.get_tasks().cancel(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def novel_tasks(self) -> dict:
        """全部下载/拆分任务(新→旧)。"""
        def run():
            return {'ok': True, 'msg': '',
                    'data': {'tasks': novel_dl_mod.get_tasks().list_tasks()}}
        return self._call(run)

    def novel_task_patch(self, task_id: int = 0, action: str = '') -> dict:
        """任务打补丁: 目前只支持 retry_failed(把失败的章节单独重试)。"""
        def run():
            act = str(action or '').strip()
            if act != 'retry_failed':
                return {'ok': False, 'msg': '不支持的操作: %s' % act}
            try:
                return novel_dl_mod.get_tasks().retry_failed(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def novel_task_remove(self, task_id: int = 0) -> dict:
        """删除任务(正在跑的会先取消)。"""
        def run():
            try:
                return novel_dl_mod.get_tasks().remove(int(task_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def novel_tasks_clear_done(self) -> dict:
        """一键清空已完成任务。"""
        def run():
            return novel_dl_mod.get_tasks().clear_done()
        return self._call(run)

    def novel_reveal_file(self, path: str = '') -> dict:
        """在文件管理器里定位文件(Windows 选中文件, 其它平台回路径)。"""
        def run():
            target = str(path or '').strip()
            if not target:
                return {'ok': False, 'msg': '没有文件路径'}
            if not os.path.exists(target):
                return {'ok': False, 'msg': '路径不存在: %s' % target}
            if os.name == 'nt':
                if os.path.isdir(target):
                    os.startfile(target)  # noqa: S606
                else:
                    subprocess.Popen(  # noqa: S606 explorer 选中文件
                        ['explorer', '/select,', os.path.normpath(target)])
            return {'ok': True, 'msg': '', 'data': {'path': target}}
        return self._call(run)

    def check_local_files(self, paths) -> dict:
        """检查本机素材文件是否还在(编辑重试回填时用)。

        素材路径是本机绝对路径, 用户可能已经删掉/移动过。回填前先核对,
        免得渲染出"看着在、提交就报文件不存在"的假成功。
        返回 {ok, data:{exists:[...], missing:[...]}}。
        """
        def run():
            paths_ = [str(p).strip() for p in (paths if isinstance(paths, list) else [])
                      if str(p or '').strip()]
            exists, missing = [], []
            for p in paths_:
                (exists if os.path.isfile(p) else missing).append(p)
            return {'ok': True, 'data': {'exists': exists, 'missing': missing}}
        return self._call(run)

    def read_image_dataurl(self, path: str) -> dict:
        """读本地图片转 dataURL(UI 缩略图预览用 —— file:// 外链在 WebView2 受限)。"""
        def run():
            import base64
            p = str(path or '')
            if not p or not os.path.isfile(p):
                return {'ok': False, 'msg': '文件不存在'}
            ext = os.path.splitext(p)[1].lower().lstrip('.')
            ext = {'jpg': 'jpeg', 'jpeg': 'jpeg', 'png': 'png',
                   'webp': 'webp', 'bmp': 'bmp'}.get(ext, 'png')
            size = os.path.getsize(p)
            if size > self.REF_IMAGE_MAX_MB * 1024 * 1024:
                return {'ok': False, 'msg': '图片实测 %.1fMB, 超过 %dMB 上限'
                        % (size / 1048576.0, self.REF_IMAGE_MAX_MB)}
            with open(p, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('ascii')
            return {'ok': True, 'data': {'url': 'data:image/%s;base64,%s' % (ext, b64)}}
        return self._call(run)

    def ui_log(self, msg: str = '') -> dict:
        """UI 侧诊断日志落 client.log(爆品复刻截帧通道/重绘节点等前端关键事件)。"""
        def run():
            line = str(msg or '').strip()
            if line:
                bridge_log('UI %s' % line[:500])
            return {'ok': True}
        return self._call(run)

    # ── AI数字人素材选择(2026-11-02): 人像图(JPG/PNG ≤10MB) / 音频(MP3/WAV/M4A/AAC ≤5MB) ──
    # 与 pick_ref_images 分开: 数字人是单选 + 不同扩展名/大小口径(服务端魔数权威校验,
    # 这里只做扩展名初筛挡掉明显选错的文件, 减少一次注定失败的上传)。
    DH_ASSET_SPEC = {
        'image': {'label': '人像图',
                  'types': ('图片文件 (*.png;*.jpg;*.jpeg)', '所有文件 (*.*)'),
                  'exts': ('.png', '.jpg', '.jpeg'), 'max_mb': 10},
        'audio': {'label': '音频',
                  'types': ('音频文件 (*.mp3;*.wav;*.m4a;*.aac)', '所有文件 (*.*)'),
                  'exts': ('.mp3', '.wav', '.m4a', '.aac'), 'max_mb': 5},
    }

    def pick_dh_asset(self, kind: str = 'image') -> dict:
        """系统文件选择器选数字人素材(单选), 返回 {ok, data:{item:{path,name,size}}}。"""
        def run():
            import webview
            # 2026-11-11: UI 内部状态键是 sound(素材展示位), 传桥前须归一为 audio ——
            # 1.0.112 及之前 index.html 音频按钮把 'sound' 原样传桥, spec 查不到 → 「未知素材类型」
            kind_ = str(kind or 'image').strip().lower()
            if kind_ == 'sound':
                kind_ = 'audio'
            spec = self.DH_ASSET_SPEC.get(kind_)
            if not spec:
                return {'ok': False, 'msg': '未知素材类型'}
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False, file_types=spec['types'])
            except Exception as e:  # noqa: BLE001 用户取消/对话框异常都按空选处理
                bridge_log('文件选择对话框异常(按取消处理): %s' % e)
                res = None
            # pywebview 单选返回值随版本既可能是 str 也可能是 list, 统一摊平
            paths_ = res if isinstance(res, (list, tuple)) else ([res] if res else [])
            for p in (paths_ or []):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                if os.path.splitext(p)[1].lower() not in spec['exts']:
                    return {'ok': False, 'msg': '%s仅支持 %s 格式'
                            % (spec['label'], '/'.join(e.lstrip('.') for e in spec['exts']))}
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size > spec['max_mb'] * 1024 * 1024:
                    # 报错带实测大小: 用户对照资源管理器一眼看清是误判还是文件真超限
                    return {'ok': False, 'msg': '「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再选'
                            % (os.path.basename(p), size / 1048576.0, spec['max_mb'])}
                return {'ok': True,
                        'data': {'item': {'path': p, 'name': os.path.basename(p), 'size': size}}}
            return {'ok': True, 'msg': '未选择文件', 'data': {'item': None}}
        return self._call(run)

    # ── 云端Minimax-H3 参考视频/音频选择(2026-11-25): 全能参考生视频(上游 ≤3 段视频/≤3 段音频) ──
    # 大小口径与 ai_h3 引擎/服务端 h3_ref_upload 对齐: 视频 ≤25MB(经 base64 走 JSON,
    # PHP memory_limit=128M 折算上限), 音频 ≤15MB(上游官方上限)。
    H3_MEDIA_SPEC = {
        'video': {'label': '参考视频',
                  'types': ('视频文件 (*.mp4;*.webm;*.mov)', '所有文件 (*.*)'),
                  'exts': ('.mp4', '.webm', '.mov'), 'max_mb': 25},   # 上游实测上限 25MB, 与服务端 h3_ref_upload 对齐
        'audio': {'label': '参考音频',
                  'types': ('音频文件 (*.mp3;*.wav)', '所有文件 (*.*)'),
                  'exts': ('.mp3', '.wav'), 'max_mb': 15},
    }

    def pick_h3_media(self, kind: str = 'video') -> dict:
        """系统文件选择器选 H3 参考视频/音频(可多选), 返回 {ok, data:{items:[{path,name,size}]}}。"""
        def run():
            import webview
            spec = self.H3_MEDIA_SPEC.get(str(kind or '').strip().lower())
            if not spec:
                return {'ok': False, 'msg': '未知素材类型'}
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=True, file_types=spec['types'])
            except Exception as e:  # noqa: BLE001 用户取消/对话框异常都按空选处理
                bridge_log('文件选择对话框异常(按取消处理): %s' % e)
                res = None
            items = []
            for p in (res or []):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                if os.path.splitext(p)[1].lower() not in spec['exts']:
                    continue
                try:
                    size = os.path.getsize(p)
                except OSError:
                    continue
                if size > spec['max_mb'] * 1024 * 1024:
                    return {'ok': False, 'msg': '「%s」实测 %.1fMB, 超过 %dMB 上限, 请压缩后再选'
                            % (os.path.basename(p), size / 1048576.0, spec['max_mb'])}
                items.append({'path': p, 'name': os.path.basename(p), 'size': size})
            if not items:
                return {'ok': True, 'msg': '未选择文件', 'data': {'items': []}}
            return {'ok': True, 'data': {'items': items}}
        return self._call(run)

    # ── P2-7: 启动公告 + 版本检查 / 在线升级 ──
    def _effective_agent_code(self) -> str:
        """免登录开放接口用的代理码: brand 实时值优先(手动输入注册后会回写),
        其次本地会话快照 —— 丢品牌安装包手动注册后, 重启客户端 brand 重新读仍为空,
        会话里存着的代理码保证 check_update/config/notice 继续定向到该代理。"""
        return (str(self._brand.get('agent_code') or '')
                or str(self._auth.session.get('agent_code') or ''))

    def startup_notice(self) -> dict:
        """启动公告 + 更新检查(免登录开放接口, 网络/服务端异常一律静默为空)。"""
        def run():
            notice, update = None, None
            try:
                notice = (self._api.app_notice(self._effective_agent_code())
                          or {}).get('notice')
            except Exception:  # noqa: BLE001 公告拉取失败不影响使用
                pass
            try:
                update = self._collect_update()
            except Exception as e:  # noqa: BLE001
                update_log('更新检查失败(静默忽略): %s: %s' % (e.__class__.__name__, e))
                # 2026-11-26: 启动检查失败不再纯静默 —— 冷启动网络抖动会「有新版本
                # 却不提示」(用户实测关两次才提示), 后台延迟重试, 拿到后补推弹窗
                threading.Thread(target=self._update_check_retry, args=(1,),
                                 daemon=True, name='t15-update-retry').start()
            # 兜底7 升级结果回执(2026-11-20): 点升级后客户端自退交给安装器, 成败只有
            # 新进程自己知道 —— 启动时回读落盘状态, 对照当前版本给 UI 明确交代
            # (成功=庆祝弹窗消灭「到底装没装上」的疑虑; 失败=原因+一键手动安装出路),
            # 彻底杜绝「点了升级没反应、重启还一直提示升级」的黑盒循环
            self._update_state_consume()
            # 安装文件静默自检(只写日志, 不弹窗)
            self._kick_integrity_scan()
            return {'ok': True, 'data': {'notice': notice, 'update': update}}
        return self._call(run)

    def _collect_update(self):
        """check_update + 版本守卫 + 本地包检测, 返回可弹窗的 update dict 或 None。

        从 startup_notice 抽出(2026-11-26): 启动检查与失败后台重试共用同一套
        版本守卫/断点检测/日志逻辑, 避免两处维护漂移。
        """
        r = self._api.check_update(str(self._brand.get('version') or ''),
                                   self._effective_agent_code())
        if not r.get('need_update'):
            return None
        # 兜底6 版本守卫(2026-11-13): 目标版本必须严格大于本地版本才受理,
        # 防任何上游误下发同版本/旧版本造成「装完还一直提示更新」的升级循环
        if self._update_target_older(r):
            update_log('已拦截异常更新下发: 目标版本不高于本地 v%s(防升级循环), 忽略'
                       % self._brand.get('version'), level='warning')
            return None
        update = r
        self._update_journal('update_detected',
                             target=str((r.get('build') or {}).get('version') or ''))
        # 兜底4: 启动即检测本地已有完整包/断点(上次升级中断的现场),
        # 上报给 UI 明示「可秒装/可续传」, 用户点升级不再从 0 开始
        try:
            dest, part = self._update_pkg_paths(
                str((r.get('build') or {}).get('download_url') or ''))
            if os.path.isfile(dest):
                update['local_ready'] = True
            elif os.path.isfile(part) and os.path.getsize(part) > 0:
                update['local_part_mb'] = round(
                    os.path.getsize(part) / 1048576.0, 1)
        except Exception:  # noqa: BLE001 本地检测失败不影响升级主链路
            pass
        update_log('发现新版本: 当前 v%s → 目标 v%s (下载地址已就绪%s)'
                   % (self._brand.get('version'),
                      (r.get('build') or {}).get('version', '?'),
                      ', 本地已有完整包' if update.get('local_ready')
                      else (', 本地断点 %.1fMB' % update['local_part_mb']
                            if update.get('local_part_mb') else '')))
        return update

    def _update_check_retry(self, attempt: int):
        """启动更新检查失败后的后台重试(3s/10s 共两次), 成功即推事件补弹窗。

        启动瞬间的网络抖动此前只静默落日志, 用户端表现是「关两次才提示更新」;
        重试拿到新版本经 update_available 事件推给前端, 桥未就绪时 _push 返回
        False 也无妨 —— 前端 mounted 的 startup_notice 重试循环会再取一次。
        """
        if attempt > 2:
            return
        time.sleep(3.0 if attempt == 1 else 10.0)
        try:
            update = self._collect_update()
        except Exception:  # noqa: BLE001 重试本身失败不落终态, 继续下一轮
            self._update_check_retry(attempt + 1)
            return
        if update:
            self._push('update_available', update)

    @staticmethod
    def _shell_execute_runas(path: str, params: str = '') -> bool:
        """以管理员权限拉起安装器(触发 UAC 授权弹窗), params 透传静默安装参数。
        返回是否已成功交给 Shell(≤32 = 用户拒绝了 UAC 或拉起失败)。"""
        try:
            import ctypes
            rc = ctypes.windll.shell32.ShellExecuteW(
                None, 'runas', path, params or None, None, 1)
            return int(rc) > 32
        except Exception:  # noqa: BLE001
            return False

    def _schedule_upgrade_exit(self, delay: float = 4.0) -> None:
        """拉起安装器后客户端自退: 先 destroy 窗口让 webview 正常收尾, 再兜底硬退。
        关窗保护(on_closing)可能取消 destroy, os._exit 保证进程一定让出主 exe 文件锁
        (2026-11-04 定案: 一键更新 = 退出程序再装新包, 不能边跑边装)。"""
        import threading

        def _die():
            try:
                w = getattr(self, '_window', None)
                if w is not None:
                    w.destroy()
            except Exception:  # noqa: BLE001
                pass
            try:
                threading.Timer(1.5, lambda: os._exit(0)).start()
            except Exception:  # noqa: BLE001
                os._exit(0)

        try:
            update_log('已排定 %.1fs 后自退(destroy → 1.5s 兜底 os._exit), 等安装器接管'
                       % delay)
            threading.Timer(delay, _die).start()
        except Exception:  # noqa: BLE001
            update_log('自退排程失败(不阻断升级, 安装器 taskkill 兜底)', level='warning')

    # ── 升级兜底(2026-11-13): 五重保障, 任一环节失败都有退路, 保证能升到最新版 ──
    # 兜底1 本地完整包复用: 上次下载完但安装中断 → 复用秒装, 不重下 185MB
    # 兜底2 断点续传: 中途断网保留 .part → 下次点升级从断点续传
    # 兜底3 下载令牌过期自愈: check_update 直链 10 分钟有效, 过期自动刷新重取
    # 兜底4 启动检测本地包: startup_notice 上报本地已有包/断点, UI 明示可复用/续传
    # 兜底5 手动安装入口: 自动链路全挂时 UI 一键拉起 update 目录安装包/开目录
    @staticmethod
    def _ver_tuple(v: str) -> tuple:
        """版本号 → 逐段数字元组('1.0.119' → (1,0,119), 段数不齐比较前补 0),
        解析不出数字的段按 0 处理。版本守卫与升级结果回执共用同一套解析。"""
        import re
        parts = []
        # lstrip('vV'): 兼容 'v1.0.156' 风格版本串, 防前缀字母段被解析成 0
        for seg in re.split(r'[.\s_-]+', str(v or '').strip().lstrip('vV')):
            m = re.match(r'\d+', seg)
            parts.append(int(m.group(0)) if m else 0)
        return tuple(parts) or (0,)

    @staticmethod
    def _update_target_older(update: dict) -> bool:
        """兜底6 版本守卫: 升级目标版本未严格大于本地版本 → True(丢弃不下发)。

        防升级循环(用户实测: 装完新版本打开仍提示要更新): 服务端正常按
        version_compare 只在目标更新时下发, 但若上游配置异常/缓存脏数据误下发,
        客户端必须本地拦截 —— 同版本号再提示升级 = 永远装不完的假循环。
        逐段取数字比较('1.0.119' > '1.0.99', 段数不齐左侧补 0), 解析不出数字
        的版本按 0 处理, 不阻断正常升级链路。"""
        try:
            target = str(((update or {}).get('build') or {}).get('version') or '')
            local = str((update or {}).get('current') or '')
            if not target or not local:
                return True
            n = max(len(Bridge._ver_tuple(target)), len(Bridge._ver_tuple(local)))
            tv = Bridge._ver_tuple(target) + (0,) * (n - len(Bridge._ver_tuple(target)))
            lv = Bridge._ver_tuple(local) + (0,) * (n - len(Bridge._ver_tuple(local)))
            return tv <= lv
        except Exception:  # noqa: BLE001 守卫自身异常不阻断升级(服务端仍把着关)
            return False

    def _update_pkg_paths(self, download_url: str) -> tuple:
        """由下载直链推导本地安装包/断点(.part)完整路径。

        download_update 与 startup_notice 必须用同一套推导, 否则兜底1/兜底4
        的复用检测对不上文件名; 白名单清洗 + 强制 .exe 与下载落盘规则完全一致。"""
        import re
        name = re.sub(r'[^0-9A-Za-z._-]', '_',
                      str(download_url or '').split('?')[0].rstrip('/').split('/')[-1])
        if not name or name.startswith('.'):
            name = ('doubao-update' + name) if name else 'doubao-update.exe'
        if not name.lower().endswith('.exe'):
            name += '.exe'
        upd_dir = paths.data_dir('update')
        return os.path.join(upd_dir, name), os.path.join(upd_dir, name + '.part')

    def _update_journal(self, event: str, **fields) -> None:
        """升级 journal 追加一条(JSONL, 逐行落 update/update_journal.jsonl)。

        安装链路每个里程碑(发现/验签/下载/校验/拉起/结果)都留痕, 排障时
        一份文件看全链路; 追加失败(磁盘/锁)不阻断任何主流程。"""
        try:
            os.makedirs(paths.data_dir('update'), exist_ok=True)
            rec = {'ev': str(event or ''), 'ts': int(time.time()),
                   'v': str(self._brand.get('version') or '')}
            rec.update({k: v for k, v in (fields or {}).items() if v not in (None, '')})
            with open(self._update_journal_path(), 'a', encoding='utf-8') as fp:
                fp.write(json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception:  # noqa: BLE001 journal 只增不留债, 失败绝不影响升级
            pass

    def _update_journal_path(self) -> str:
        return os.path.join(paths.data_dir('update'), 'update_journal.jsonl')

    # ── 安装文件静默自检(2026-11-25 简化: 只写日志, 永不弹窗) ──
    # 打包期写 files.manifest.json(相对路径 → 字节数), 启动 30 秒后在后台做一次
    # 轻量核对(仅存在性 + 大小), 结果只落日志 —— 远程排障时一眼看出是哪个文件
    # 被安全软件移走/截断。不打扰用户、不阻断功能、不触发修复。
    _integrity_started = False

    def _kick_integrity_scan(self) -> None:
        """安装文件静默自检(每次进程生命周期一次)。延迟 30 秒是为了避开启动期
        (WebView/内核加载)的磁盘争用: 自检只为留日志, 不抢启动速度。"""
        import threading
        if self._integrity_started:
            return
        self._integrity_started = True

        def _scan():
            try:
                from . import integrity
                integrity.scan()
            except Exception as e:  # noqa: BLE001 自检失败不影响任何业务
                try:
                    update_log('安装文件自检异常: %s: %s'
                               % (e.__class__.__name__, e), level='warning')
                except Exception:  # noqa: BLE001
                    pass

        try:
            t = threading.Timer(30.0, _scan)
            t.daemon = True
            t.name = 'integrity-scan'
            t.start()
        except Exception as e:  # noqa: BLE001
            try:
                update_log('安装文件自检线程启动失败: %s' % e.__class__.__name__,
                           level='warning')
            except Exception:  # noqa: BLE001
                pass

    # ── 兜底7 升级结果状态机(2026-11-20): 安装链路全程落盘, 新进程启动回读给交代 ──
    # 用户实测 1.0.142→1.0.144 反复「点了升级没反应、重启还提示升级」: 旧链路在
    # 安装器拉起后客户端就自退了, 装没装上、为什么没装上用户完全无从得知。
    # 现在拉起安装器前把「从哪升到哪、包在哪」写成 update_state.json, 新版启动
    # 时 _update_state_consume() 回读对照当前版本 → 成功弹庆祝、失败弹原因+出路。
    _UPDATE_STATE_NAME = 'update_state.json'

    def _update_state_path(self) -> str:
        return os.path.join(paths.data_dir('update'), self._UPDATE_STATE_NAME)

    def _update_state_write(self, installer: str, target_ver: str) -> None:
        """记录一次升级尝试(拉起安装器前写), 供新版启动时回读给用户交代结果。"""
        try:
            os.makedirs(os.path.dirname(self._update_state_path()), exist_ok=True)
            with open(self._update_state_path(), 'w', encoding='utf-8') as fp:
                json.dump({'phase': 'launched',
                           'from': str(self._brand.get('version') or ''),
                           'target': str(target_ver or ''),
                           'installer': str(installer or ''),
                           'ts': int(time.time())}, fp, ensure_ascii=False, indent=1)
            update_log('已记录升级尝试: 当前 v%s → 目标 v%s (安装包 %s)'
                       % (self._brand.get('version'), target_ver, installer))
        except Exception as e:  # noqa: BLE001 状态落盘失败不阻断安装主链路
            update_log('升级状态写入失败(不阻断安装): %s: %s'
                       % (e.__class__.__name__, e), level='warning')

    def _update_state_consume(self) -> None:
        """启动时回读上次升级尝试, 对照当前版本推送一次性结果回执(update_result 事件)。

        当前版本 ≥ 目标版本 → ok=True(升级成功); 否则 ok=False(未装上, UI 给出
        手动安装/打开目录出路)。reported 标记保证每个安装尝试只交代一次,
        不弹窗刷屏; 文件保留供排障(下次升级尝试会覆盖)。
        2026-11-23: 成功时补落 result_ok, 之后每次启动都重跑磁盘清理 —— 首次
        回执时安装器可能尚未退出(安装包被锁删不掉), 重启后补刀, 185MB 不常驻。"""
        try:
            with open(self._update_state_path(), 'r', encoding='utf-8') as fp:
                st = json.load(fp)
        except Exception:  # noqa: BLE001 无状态文件/损坏 = 没有待交代的事, 直接跳过
            return
        if not isinstance(st, dict) or st.get('phase') != 'launched':
            return
        already = bool(st.get('reported'))
        cur = str(self._brand.get('version') or '')
        tgt = str(st.get('target') or '')
        ok = bool(cur and tgt and self._ver_tuple(cur) >= self._ver_tuple(tgt))
        if not already:
            st['reported'] = True
            st['result_ok'] = ok
            try:
                with open(self._update_state_path(), 'w', encoding='utf-8') as fp:
                    json.dump(st, fp, ensure_ascii=False, indent=1)
            except Exception:  # noqa: BLE001 标记写回失败最多多弹一次, 不阻断
                pass
            update_log('升级结果回执: 目标 v%s, 当前 v%s → %s'
                       % (tgt or '?', cur or '?', '升级成功' if ok else '未安装成功'))
            self._update_journal('result', target=tgt, current=cur, ok=ok)
            self._push('update_result', {'ok': ok, 'from': st.get('from'), 'target': tgt,
                                         'current': cur, 'installer': st.get('installer')})
        if ok:
            self._cleanup_update_dir_after_success()

    def _cleanup_update_dir_after_success(self) -> None:
        """升级成功后清理 update 目录: 安装包(.exe)/断点(.part)/升级标记/遗留坏文件
        全部清掉, 185MB 安装包不常驻磁盘; update_state.json 保留供排障。
        首次回执时安装器可能尚未退出(文件被锁删不掉) → 后台线程 15s/60s/300s
        延迟重试, 每次启动也会随回执补刀, 最终一定清干净。"""
        upd_dir = paths.data_dir('update')

        def _clean_once() -> int:
            kept = 0
            try:
                names = os.listdir(upd_dir)
            except OSError:
                return 0
            for fn in names:
                if fn in (self._UPDATE_STATE_NAME, 'update_journal.jsonl'):
                    continue
                p = os.path.join(upd_dir, fn)
                if not os.path.isfile(p):
                    continue
                if not (fn.lower().endswith('.exe') or fn.endswith('.part')
                        or fn == 'upgrade.flag' or fn == 'download'
                        or fn == 'download.part'):
                    continue
                try:
                    os.remove(p)
                    update_log('升级成功清理: %s' % fn)
                except OSError:
                    kept += 1
            return kept

        import threading

        def _clean_with_retry():
            for delay in (0, 15, 60, 300):
                if delay:
                    time.sleep(delay)
                if _clean_once() == 0:
                    return

        try:
            threading.Thread(target=_clean_with_retry, daemon=True,
                             name='update-cleanup').start()
        except Exception as e:  # noqa: BLE001 清理失败不影响升级结果回执
            update_log('升级产物清理线程启动失败: %s' % e.__class__.__name__,
                       level='warning')

    def update_open_folder(self) -> dict:
        """打开升级包所在目录(升级失败自救: 让用户亲眼看到安装包/断点文件)。"""
        def run():
            upd_dir = paths.data_dir('update')
            try:
                os.makedirs(upd_dir, exist_ok=True)
            except OSError:
                pass
            try:
                if os.name == 'nt':
                    os.startfile(upd_dir)  # noqa: S606 仅 Windows 打包环境运行
                else:
                    subprocess.Popen(['explorer', upd_dir])
            except Exception as e:  # noqa: BLE001 打不开也要给用户明确反馈
                return {'ok': False, 'msg': '打开升级目录失败: %s' % e.__class__.__name__}
            return {'ok': True, 'msg': '升级目录已打开: %s' % upd_dir}
        return self._call(run)

    def _install_and_launch(self, dest: str, target_ver: str = '') -> tuple:
        """校验通过的安装包 → 写升级标记 → /SILENT 拉起 → 确认存活 → 写升级结果
        状态 → 4s 自退。返回 (是否已成功拉起, 给用户看的提示文案)。

        兜底1 的"本地包复用"与正常下载完成走同一条安装链路, 不重复实现。
        2026-11-20 可视化增强: 每个动作前都推 update_progress(phase=install/error)
        让 UI 同步切换阶段文案; Popen 后等 2s 用 poll() 确认安装器真的活着 ——
        被杀毒软件秒杀/包损坏时 Popen 不报错但进程瞬间退出, 旧版在这里静默
        "成功"→自退→重启还提示升级(1.0.144 用户实测死循环), 现在秒退会被抓个
        正着, 明确报错并把控制权交还 UI(不自退, 可重试/手动安装)。"""
        launched_ok = False
        if os.name != 'nt':
            return False, '下载完成: %s' % dest
        # 2026-11-23 安装进行中再拉一份安装器只会互相打架(SetupMutex 互斥弹窗),
        # 明确报错把控制权交还 UI, 等当前安装结束(新版会自动打开)
        if setup_mutex_held():
            update_log('安装器已在运行中(SetupMutex 存在), 本次不再重复拉起', level='warning')
            err = ('检测到新版本正在安装中, 请稍候。\n'
                   '安装完成后新版本会自动打开, 无需手动操作。')
            self._push('update_progress', {'phase': 'error', 'msg': err})
            return False, err
        # 2026-11-06 重做一键升级链路(用户定案: 升级操作不能留给客户,
        # 但要"有感" —— 客户端弹 loading, 安装器 /SILENT 显示进度窗):
        # 1.0.80 曾用 VERYSILENT 边跑边装失败(主 exe 被锁), 1.0.83 改弹
        # 完整向导(客户要点 5 次还会点错/取消 → 1.0.89 升级死循环)。
        # 现在锁的根因已由 PrepareToInstall taskkill(setup.iss)根治,
        # /SILENT 只有进度窗、无向导页零输入, 报错仍会弹窗可见不静默丢。
        # 链路: 写 upgrade.flag → /SILENT 拉起安装器 → 客户端 4s 自退;
        # 安装器 PrepareToInstall 强杀残留旧进程 → 装完自动重启新版。
        # 旧版客户端(≤1.0.92)不带静默参数拉起 GUI 时, 安装器 InitializeSetup
        # 检测到 upgrade.flag 会自动转 /SILENT 重启自身(setup.iss), 老版本
        # 一样全自动。唯一可能的人工操作 = Windows 强制的 UAC 授权点「是」。
        flag_path = os.path.join(paths.data_dir('update'), 'upgrade.flag')
        try:
            os.makedirs(os.path.dirname(flag_path), exist_ok=True)
            with open(flag_path, 'w', encoding='utf-8') as fp:
                fp.write(dest)   # 安装器只看存在性, 内容留档排障
            update_log('已写升级标记: %s' % flag_path)
        except OSError as e:
            update_log('升级标记写入失败(不阻断, 安装器侧 taskkill 兜底): %s' % e)
        # 2026-11-20: 目标版本兜底解析(老 UI 不传 target_ver 时从文件名取),
        # 保证升级结果状态机一定有目标版本可比对; 解析不出则不落状态(退回旧行为)
        tgt = str(target_ver or '').strip()
        if not tgt:
            import re as _re
            m = _re.search(r'\d+(?:\.\d+){1,3}', os.path.basename(dest))
            tgt = m.group(0) if m else ''
        # 2026-11-23 升级结果状态必须先于 Popen 落盘: 安装器 PrepareToInstall 的
        # taskkill 可能在 Popen 后 1~2s 就杀掉本进程(1.0.150 用户日志实锤 ——
        # 「已写升级标记」之后的日志全部丢失), 后置写状态永远轮不到执行,
        # 新版启动时 _update_state_consume() 就没有结果可交代
        self._update_state_write(dest, tgt)
        self._update_journal('install_launched', target=tgt,
                             installer=os.path.basename(dest))
        # 2026-12-23(第三十九批): 安装目录跟着首次安装路径走(安装器默认目录
        #   {autopf}\doubaoClient 是写死的, 客户装在 D 盘时升级会装到 C 盘,
        #   旧版本还赖在原目录 → "升级了怎么还是旧版")
        install_dir = resolve_install_dir()
        update_log('自动安装目标目录: %s' % (install_dir or '(安装器默认目录)'))
        try:
            self._push('update_progress', {'phase': 'install', 'percent': 100,
                                           'msg': '正在启动安装程序…'})
            update_log('正在拉起安装器(/SILENT): %s' % dest)
            flags = 0
            if hasattr(subprocess, 'DETACHED_PROCESS'):
                flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
            proc = subprocess.Popen([dest] + installer_argv(install_dir),
                                    creationflags=flags, close_fds=True)
            # 2026-11-20 存活检测: 等 2s 再 poll, 秒退(杀软拦截/包损坏)当场抓出
            time.sleep(2.0)
            if proc.poll() is not None:
                rc = proc.returncode
                update_log('安装器启动后立即退出(rc=%s): 大概率被杀毒软件拦截或包损坏, '
                           '不安排自退, 控制权交还 UI 让用户重试/手动安装' % rc, level='error')
                err = ('安装程序启动后立即退出(代码 %s), 很可能被杀毒软件拦截: '
                       '请点「手动安装」重新运行安装包, 或把本程序加入杀毒软件白名单后重试'
                       % rc)
                self._push('update_progress', {'phase': 'error', 'msg': err})
                return False, err
            update_log('安装器已以 /SILENT /NORESTART 拉起且 2s 存活确认(全自动静默装), '
                       '客户端 %.1fs 后自退释放文件锁' % 4.0)
            # /SILENT 无向导页, 进度窗无需前台焦点; 留 4s 让用户看清
            # "正在自动安装"提示, 客户端再自退释放主 exe 文件锁
            # (升级结果状态已在 Popen 前落盘, 见上方 _update_state_write)
            self._schedule_upgrade_exit(4.0)
            launched_ok = True
            launched = ('升级包校验通过, 正在自动安装新版本 v%s(全程无需操作); '
                        '客户端即将自动关闭, 安装完成后新版本会自动打开' % (tgt or ''))
        except Exception as e:  # noqa: BLE001 升级边界兜一切异常: 任何失败都必须
            # 把原因+出路推回 UI 并交还控制权, 绝不允许静默自退进升级死循环
            if getattr(e, 'winerror', None) == 740:  # ERROR_ELEVATION_REQUIRED
                # 安装器需要管理员权限: runas 弹 UAC, 点「是」后同样
                # /SILENT 全自动装完自启; 点「否」客户端留在原地可重试
                update_log('安装器需管理员授权(winerror=740), 走 UAC runas 拉起')
                self._push('update_progress',
                           {'phase': 'install', 'percent': 100,
                            'msg': '需要管理员授权: 屏幕中央将弹出授权窗口, 请点「是」…'})
                if self._shell_execute_runas(dest, installer_params(install_dir)):
                    update_log('UAC 授权通过, 安装器已拉起, 客户端 %.1fs 后自退' % 4.0)
                    self._schedule_upgrade_exit(4.0)
                    launched_ok = True
                    launched = ('已获得管理员授权, 正在自动安装新版本 v%s; '
                                '客户端即将自动关闭, 安装完成后新版本会自动打开'
                                % (tgt or ''))
                else:
                    update_log('UAC runas 拉起失败(用户拒绝或 ShellExecute 失败), '
                               '客户端留在原地等待用户重试', level='warning')
                    err = ('升级未开始: 管理员授权弹窗被取消或未通过。'
                           '请点「重试升级」, 并在弹出的授权窗口点「是」')
                    self._push('update_progress', {'phase': 'error', 'msg': err})
                    launched = err
            else:
                update_log('安装器拉起失败(%s: %s), 引导用户手动运行: %s'
                           % (e.__class__.__name__, e, dest), level='error')
                err = ('自动安装启动失败(%s): 请点「手动安装」直接运行安装包, '
                       '或点「打开文件夹」查看已下载的安装包' % e.__class__.__name__)
                self._push('update_progress', {'phase': 'error', 'msg': err})
                launched = err
        return launched_ok, launched

    def update_open_installer(self) -> dict:
        """兜底5: 手动安装入口。自动链路(下载/静默装/UAC)任一环节挂死时, 用户点
        「手动安装」直接拉起 update 目录里最新的完整安装包(完整向导可见可控, 双保险);
        没有完整包则打开 update 文件夹让用户自查断点文件, 升级永远有出路不进死胡同。"""
        def run():
            upd_dir = paths.data_dir('update')
            best, best_mtime = '', 0.0
            try:
                os.makedirs(upd_dir, exist_ok=True)
                for fn in os.listdir(upd_dir):
                    p = os.path.join(upd_dir, fn)
                    if (not os.path.isfile(p) or not fn.lower().endswith('.exe')
                            or fn.endswith('.part')):
                        continue
                    if os.path.getsize(p) < 1024 * 1024:  # 排除误落的小文件
                        continue
                    mt = os.path.getmtime(p)
                    if mt > best_mtime:
                        best, best_mtime = p, mt
            except OSError:
                pass
            if best:
                try:
                    # 手动安装同样把目录预置成首次安装路径(带 /DIR 就不用在向导里改目录)
                    mdir = resolve_install_dir()
                    if mdir:
                        subprocess.Popen([best] + installer_dir_arg(mdir))
                        update_log('手动安装: 已拉起 %s (目标目录=%s)' % (best, mdir))
                    else:
                        os.startfile(best)  # noqa: S606 仅 Windows 打包环境运行
                        update_log('手动安装: 已拉起 %s' % best)
                    return {'ok': True, 'msg': '安装包已启动, 请按安装向导完成升级'
                            '(装完自动打开新版本)', 'data': {'path': best}}
                except Exception as e:  # noqa: BLE001 非 Windows 无 startfile 等一律按失败走目录兜底
                    update_log('手动拉起安装包失败: %s' % e, level='error')
            # 没有完整包/拉起失败: 打开升级目录兜底(explorer 总能开)
            try:
                subprocess.Popen(['explorer', upd_dir])
            except Exception:  # noqa: BLE001 目录打不开也不阻断返回
                pass
            msg = ('未找到可手动安装的完整安装包, 已打开升级目录: %s' % upd_dir if not best
                   else '安装包自动启动失败, 已打开升级目录, 请手动双击运行: %s' % best)
            return {'ok': False, 'msg': msg, 'data': {'path': best or upd_dir}}
        return self._call(run)

    def download_update(self, url: str, sha256: str = '', target_ver: str = '') -> dict:
        """流式下载新版安装包 + sha256 完整性校验(P2), 进度经 update_progress 事件
        推送; 校验通过后写升级标记 → 全自动静默安装(2026-11-06 定案: 升级操作
        不留给客户, 但要"有感"): 安装器以 /SILENT 拉起(只有进度窗, 无任何向导页、
        零输入), 客户端 4s 后自退释放文件锁; 安装器侧 PrepareToInstall taskkill
        兜底强杀旧进程, 装完 ssDone 自动重启新版(setup.iss)。全程客户唯一可能的
        操作 = Windows 强制的 UAC 授权(客户端未提权时)。

        2026-11-13 升级兜底增强(五重保障见上方类注释):
        - 兜底1: 本地已有 sha 校验通过的完整包直接复用, 跳过 185MB 重下
        - 兜底2: 断点续传(对接服务端 Range 206), 中断后重试不再从 0 开始
        - 兜底3: 下载令牌(10 分钟)过期自动重取 check_update 直链再试
        全部失败路径都有明确提示 + 可重试/可手动安装, 无死胡同。"""
        def run():
            import hashlib
            import re
            import urllib.parse

            import requests

            def _safe_name(raw: str) -> str:
                """安装包本地文件名: 白名单字符 + 强制 .exe 后缀。

                2026-11-13 修「内部错误: Cannot respawn self, not named .exe」:
                Inno Setup 6.3+ 非提权启动要 runas 重启自身, 校验安装包原始文件名
                扩展名必须为 .exe —— 服务端旧直链 /api/app/download?id=x 按 URL
                末段落成无扩展名 update\download, CreateProcess 对全路径无扩展名
                PE 照样拉起, 装到 Inno 提权一步必炸内部错误(1.0.116 全量复现)。
                服务端已改 .exe 文件名直链(老客户端也自愈), 这里再兜一层:
                文件名不带 .exe 一律补上, 保证 Inno 任何版本都认。"""
                n = re.sub(r'[^0-9A-Za-z._-]', '_', str(raw or '').strip())
                if not n or n.startswith('.'):
                    n = 'doubao-update' + n if n else 'doubao-update.exe'
                if not n.lower().endswith('.exe'):
                    n += '.exe'
                return n

            def _sha_file(p: str) -> str:
                """流式算文件 sha256(185MB 约百毫秒级), 读不动(被占用等)返回空串。"""
                h = hashlib.sha256()
                try:
                    with open(p, 'rb') as f:
                        for chunk in iter(lambda: f.read(1048576), b''):
                            h.update(chunk)
                except OSError:
                    return ''
                return h.hexdigest()

            # 注意: 不能给参数 url 重新赋值(嵌套函数赋值即局部化 → 右侧读取
            # 直接 UnboundLocalError, 1.0.32 用户实测), 局部改名 dl_url。
            # sha256 同理(1.0.73 用户实测: 点「立即升级」必炸 UnboundLocalError),
            # 局部改名 sha_exp, 只读闭包里的参数; 兜底3 刷新直链时也只改 dl_url。
            dl_url = str(url or '').strip()
            sha_exp = str(sha256 or '').strip().lower()
            if not dl_url.startswith('http'):
                return {'ok': False, 'msg': '无效的下载地址'}
            # 兜底6.1 入口终闸(2026-11-23): 自动下载与启动检查同守卫 —— UI 传参 >
            # 直链文件名解析; 版本缺失或目标不高于本地一律拒绝, 防 UI 残留旧
            # payload / 上游误下发触发 185MB 重下+装旧包的升级循环
            local_v = str(self._brand.get('version') or '').strip()
            tgt_gate = str(target_ver or '').strip()
            if not tgt_gate:
                m_gate = re.search(r'\d+(?:\.\d+){1,3}',
                                   urllib.parse.unquote(dl_url.split('?')[0]))
                tgt_gate = m_gate.group(0) if m_gate else ''
            if not local_v or not tgt_gate:
                update_log('升级终闸: 无法确认目标/本地版本(target=%s, local=%s), 拒绝自动下载'
                           % (tgt_gate or '?', local_v or '?'), level='warning')
                return {'ok': False,
                        'msg': '无法确认升级目标版本, 已取消本次升级, 请重启客户端后重试'}
            if self._update_target_older({'build': {'version': tgt_gate},
                                          'current': local_v}):
                update_log('升级终闸拦截: 目标 v%s 不高于本地 v%s(防升级循环), 拒绝下载'
                           % (tgt_gate, local_v), level='warning')
                return {'ok': False, 'msg': '当前已是最新版本 v%s, 无需升级' % local_v}
            upd_dir = paths.data_dir('update')
            # 1.0.116 及以前直链无 .exe → 本地遗留无扩展名坏包(单包 ~185MB)。
            # 下载前清掉, 避免垃圾常驻; 文件正被残存安装器占用时删除失败不阻断。
            for stale_name in ('download', 'download.part'):
                stale = os.path.join(upd_dir, stale_name)
                if os.path.isfile(stale):
                    try:
                        os.remove(stale)
                        update_log('已清理历史遗留坏文件: %s' % stale_name)
                    except OSError:
                        update_log('遗留坏文件清理失败(被占用, 不阻断): %s' % stale_name)
            # 本地落盘名与服务端直链末段保持一致(_update_pkg_paths 与
            # startup_notice 的兜底4检测共用同一推导, 保证对得上同一个文件)
            dest, part = self._update_pkg_paths(dl_url)
            # 2026-11-20 目标版本三路兜底: UI 传参 > 直链文件名解析 >
            # _install_and_launch 内部再兜一层, 保证升级结果状态机一定有版本可比对
            tgt = str(target_ver or '').strip()
            if not tgt:
                m_t = re.search(r'\d+(?:\.\d+){1,3}',
                                urllib.parse.unquote(dl_url.split('?')[0]))
                tgt = m_t.group(0) if m_t else ''
            update_log('开始下载升级包: %s → %s (目标 v%s, 期望 sha256=%s...)'
                       % (dl_url, dest, tgt or '?',
                          sha_exp[:12] if sha_exp else '未提供'))
            self._update_journal('download_start', target=tgt, expect_sha=sha_exp)
            self._push('update_progress', {'phase': 'download', 'percent': 0,
                                           'received': 0, 'total': 0})
            t_dl = time.time()

            # ── 兜底1: 本地已有完整安装包 → sha 校验通过直接复用, 跳过下载 ──
            if os.path.isfile(dest):
                if sha_exp:
                    got = _sha_file(dest)
                    if got == sha_exp:
                        update_log('本地已有校验通过的完整安装包, 复用跳过下载: %s' % dest)
                        total = os.path.getsize(dest)
                        self._push('update_progress', {'phase': 'verify', 'percent': 100,
                                                       'received': total,
                                                       'total': total,
                                                       'msg': '正在校验本地安装包完整性…'})
                        self._push('update_progress', {'phase': 'verify', 'percent': 100,
                                                       'received': total, 'total': total,
                                                       'done': True,
                                                       'msg': '校验通过, 准备安装…'})
                        launched_ok, launched = self._install_and_launch(
                            dest, tgt)
                        return {'ok': True, 'data': {'path': dest, 'msg': launched,
                                                     'launched': launched_ok}}
                    update_log('本地旧安装包 sha 不匹配(期望=%s... 实际=%s...), 删除后重新下载'
                               % (sha_exp[:12], got[:12] or '空'), level='warning')
                    try:
                        os.remove(dest)
                    except OSError as e:
                        update_log('旧包删除失败(被占用, 改走重新下载覆盖): %s' % e,
                                   level='warning')
                else:
                    # 无 sha 可校验 → 不复用(不可信), 正常下载完成后 os.replace 覆盖
                    update_log('本地存在旧安装包但本次无 sha256, 不复用走重新下载')

            # ── 兜底3: 下载令牌过期(HTTP 401/403)自动重取直链, 最多刷新 2 次 ──
            # ── 兜底2: 每次请求都带 Range: bytes=N-(本地有 .part 断点时) ──
            resp = None
            psize = 0
            refreshes = 0
            while True:
                headers = {'User-Agent': 'doubaoClient-Updater'}
                psize = 0
                if os.path.isfile(part):
                    psize = os.path.getsize(part)
                    if psize > 0:
                        headers['Range'] = 'bytes=%d-' % psize
                try:
                    resp = requests.get(dl_url, stream=True, timeout=30, headers=headers)
                except requests.RequestException as e:
                    update_log('下载连接失败(%s): %s (断点 %.1fMB 已保留, 重试自动续传)'
                               % (e.__class__.__name__, e, psize / 1048576.0), level='error')
                    return {'ok': False,
                            'msg': '下载失败: %s (断点已保留, 点「立即升级」自动续传)'
                            % e.__class__.__name__}
                if resp.status_code in (401, 403) and refreshes < 2:
                    resp.close()
                    refreshes += 1
                    update_log('下载令牌过期(HTTP %d), 自动重取下载地址(第 %d/2 次)'
                               % (resp.status_code, refreshes))
                    try:
                        r = self._api.check_update(str(self._brand.get('version') or ''),
                                                   self._effective_agent_code())
                    except Exception as e:  # noqa: BLE001 刷新失败给出路: 回 UI 重试
                        return {'ok': False, 'msg': '下载链接已过期且刷新失败(%s), 请稍后重试'
                                % e.__class__.__name__}
                    nb = (r or {}).get('build') or {}
                    if not nb.get('download_url'):
                        return {'ok': False, 'msg': '下载链接已过期且未取得新地址, 请稍后重试'}
                    # 兜底6.2 刷新结果同样过版本守卫: 令牌过期窗口内上游若误下发
                    # 旧版本, 不能让客户端装旧包复活升级循环
                    if self._update_target_older(r):
                        update_log('刷新直链时拦截异常下发: 目标版本不高于本地 v%s, '
                                   '放弃本次升级' % self._brand.get('version'), level='warning')
                        return {'ok': False,
                                'msg': '服务端未提供有效的升级目标(当前 v%s 已是最新), '
                                       '请稍后重试' % (self._brand.get('version') or '?')}
                    # 兜底3.1 刷新后状态同步: 直链换了 → sha/落盘名/断点名/目标版本
                    # 必须全部跟着重推, 否则续传写错文件、结果回执比对错版本
                    new_sha = str(nb.get('sha256') or '').strip().lower()
                    if new_sha and sha_exp and new_sha != sha_exp:
                        # 服务端在令牌窗口内换了构建: 旧包/旧断点作废, 按新包干净重来
                        for old_f in (dest, part):
                            if os.path.isfile(old_f):
                                try:
                                    os.remove(old_f)
                                    update_log('直链刷新后构建已更换, 作废旧文件: %s'
                                               % os.path.basename(old_f))
                                except OSError as e2:
                                    update_log('旧文件清理失败(不阻断): %s' % e2,
                                               level='warning')
                    if new_sha:
                        sha_exp = new_sha
                    old_part = part
                    dl_url = str(nb['download_url'])
                    dest, part = self._update_pkg_paths(dl_url)
                    if not tgt:
                        m_t2 = re.search(r'\d+(?:\.\d+){1,3}',
                                         urllib.parse.unquote(dl_url.split('?')[0]))
                        tgt = m_t2.group(0) if m_t2 else tgt
                    if (part != old_part and os.path.isfile(old_part)
                            and not os.path.isfile(part)):
                        try:
                            os.replace(old_part, part)
                            update_log('直链刷新后文件名变化, 断点已迁移: %s → %s'
                                       % (os.path.basename(old_part),
                                          os.path.basename(part)))
                        except OSError as e2:
                            update_log('断点迁移失败(%s), 将按新文件名重新下载'
                                       % e2.__class__.__name__, level='warning')
                    continue
                try:
                    resp.raise_for_status()
                except requests.RequestException as e:
                    update_log('下载失败(HTTP %d): %s' % (resp.status_code, e), level='error')
                    return {'ok': False, 'msg': '下载失败: HTTP %s' % resp.status_code}
                break

            # ── 兜底2: 断点续传对接 ──
            # 206 = 服务端支持 Range, 从 .part 断点续写 + 预灌已有字节的哈希;
            # 200 = 服务端不支持/范围越界, 全量重下('wb' 覆盖, 断点丢弃)。
            # 文件读写模式叫 fmode 不叫 mode: 本函数给闭包参数同名赋值炸过三次
            # UnboundLocalError(url/sha256/mode), 变量名一律避让参数名。
            base, total = 0, 0
            fmode = 'wb'
            h = hashlib.sha256()
            if resp.status_code == 206 and psize > 0:
                m_cr = re.match(r'bytes\s+(\d+)-\d+/(\d+)',
                                str(resp.headers.get('Content-Range') or ''), re.I)
                if m_cr and int(m_cr.group(1)) == psize:
                    base, total = psize, int(m_cr.group(2))
                    fmode = 'ab'
                    with open(part, 'rb') as f:   # 预灌已有字节, 保证整包 sha 可验
                        for chunk in iter(lambda: f.read(1048576), b''):
                            h.update(chunk)
                    update_log('断点续传: 从 %.1fMB 处继续(总 %.1fMB)'
                               % (base / 1048576.0, total / 1048576.0))
            if fmode != 'ab':
                total = int(resp.headers.get('Content-Length') or 0)
            update_log('下载响应 HTTP %d%s, 大小 %.1fMB'
                       % (resp.status_code, '(续传)' if fmode == 'ab' else '',
                          total / 1048576.0))
            # 服务端直链已带 .exe 文件名(URL 末段即正确); 兼容不带扩展名的
            # 旧 URL/第三方镜像: 有 Content-Disposition 文件名且合法则修正落盘名。
            cd = str(resp.headers.get('Content-Disposition') or '')
            m_cd = (re.search(r"filename\*=UTF-8''([^;\s]+)", cd, re.I)
                    or re.search(r'filename="?([^";]+)"?', cd))
            if m_cd:
                cd_name = _safe_name(urllib.parse.unquote(m_cd.group(1)))
                if cd_name != os.path.basename(dest):
                    update_log('按响应头修正安装包文件名: %s → %s'
                               % (os.path.basename(dest), cd_name))
                    new_dest = os.path.join(upd_dir, cd_name)
                    new_part = new_dest + '.part'
                    if fmode == 'ab' and os.path.isfile(part) and new_part != part:
                        # 2026-11-23 续传前缀必须随落盘名一起迁移: 已灌哈希的前缀
                        # 字节若不搬过去, 新文件缺头 → 整包截断损坏(Inno 必炸)
                        try:
                            if os.path.exists(new_part):
                                os.remove(new_part)
                            os.replace(part, new_part)
                            update_log('断点已随文件名修正迁移: %s → %s'
                                       % (os.path.basename(part),
                                          os.path.basename(new_part)))
                        except OSError as e2:
                            update_log('断点迁移失败(%s), 中止本次下载保留原断点'
                                       % e2.__class__.__name__, level='error')
                            resp.close()
                            return {'ok': False,
                                    'msg': '下载文件名修正失败(%s), 点「立即升级」重试'
                                    % e2.__class__.__name__}
                    dest, part = new_dest, new_part
            done = 0
            last = -1
            last_push = 0.0
            try:
                with open(part, fmode) as fp:
                    for chunk in resp.iter_content(262144):
                        if not chunk:
                            continue
                        fp.write(chunk)
                        h.update(chunk)          # 边下边算, 不额外读一遍 185MB
                        done += len(chunk)
                        got = base + done
                        pct = int(got * 100 / total) if total else 0
                        # 按时间节流(≥0.25s 一次)而不是等百分比变化: 230MB 的包 1% 约
                        # 2.3MB, 慢网下按百分比要好几秒才动一格, 看着像卡死; 时间节流
                        # 上限 4 次/秒, 进度条持续在动, 也不会刷爆 JS 桥
                        now = time.time()
                        if now - last_push >= 0.25:
                            last = pct
                            last_push = now
                            self._push('update_progress',
                                       {'phase': 'download', 'percent': pct,
                                        'received': got, 'total': total})
            except requests.RequestException as e:
                # 中途断流: .part 保留 → 下次点「立即升级」自动从断点续传(兜底2核心)
                update_log('下载中断(%s): %s (断点 %.1fMB 已保留)'
                           % (e.__class__.__name__, e, (base + done) / 1048576.0),
                           level='error')
                return {'ok': False,
                        'msg': '下载中断: %s (断点已保留, 点「立即升级」自动续传)'
                        % e.__class__.__name__}
            except OSError as e:
                update_log('下载写盘失败: %s' % e, level='error')
                return {'ok': False, 'msg': '下载写盘失败: %s' % e}
            # 完整性双闸: 先大小(206/200 都可验), 再 sha256(服务端下发时)
            fsize = base + done
            if total and fsize != total:
                update_log('下载不完整(%.1fMB/%.1fMB), 断点保留待续传'
                           % (fsize / 1048576.0, total / 1048576.0), level='error')
                return {'ok': False, 'msg': '下载不完整 (断点已保留, 点「立即升级」自动续传)'}
            got_sha = h.hexdigest()
            if sha_exp and got_sha != sha_exp:
                try:
                    os.remove(part)  # 坏数据不保留断点, 下次干净重下
                except OSError:
                    pass
                update_log('sha256 校验失败! 期望=%s 实际=%s, 已删除坏包放弃安装'
                           % (sha_exp, got_sha), level='error')
                self._update_journal('verify_failed', reason='sha256_mismatch',
                                     expect=sha_exp, got=got_sha, target=tgt)
                return {'ok': False,
                        'msg': '安装包校验失败(sha256 不匹配), 已放弃安装, 请稍后重试'}
            try:
                os.replace(part, dest)
            except OSError as e:
                # 罕见(目标被残存安装器占用): 给出路, 不裸抛
                update_log('安装包就位失败(被占用?): %s' % e, level='error')
                return {'ok': False, 'msg': '安装包就位失败(%s), 请点「手动安装」重试或稍后再试'
                        % e.__class__.__name__}
            update_log('下载完成: %.1fMB 耗时 %.1fs, sha256 校验通过 → %s'
                       % (fsize / 1048576.0, time.time() - t_dl, dest))
            self._update_journal('download_done', target=tgt, size=fsize,
                                 sha256=got_sha)
            self._push('update_progress',
                       {'phase': 'verify', 'percent': 100, 'received': fsize,
                        'total': total or fsize, 'done': True,
                        'msg': '正在校验安装包完整性…'})
            launched_ok, launched = self._install_and_launch(
                dest, tgt)
            return {'ok': True, 'data': {'path': dest, 'msg': launched,
                                         'launched': launched_ok}}
        return self._call(run)

    # ── 爆品复刻(2026-11-04): 视频拆解 → canvas 截帧 → 服务端 AI 重绘 → 本地历史 ──
    # 分工: 计费/Qwen 拆解/image-01 重绘全在服务端(EXE 不接触 AI 密钥);
    # EXE 负责: 选视频 → 流式上传 → 嵌入式 Chromium canvas 截帧上传 →
    # 重绘产物下载落本机 → 历史持久化(用户可随时复用提示词/参考图/重绘图)。
    # EXE 不做音频提取/ASR(test12 同款拆解 prompt 在服务端, 无音频段)。
    RKX_VIDEO_EXTS = ('.mp4', '.mov', '.webm', '.mkv', '.avi')
    RKX_VIDEO_MAX_MB = 100
    RKX_B64_FALLBACK_MB = 16   # multipart 被拦时小视频自动转 base64 兜底的上限

    def _rkx_dir(self) -> str:
        """复刻工作根目录: <data_dir>/remake/(history.json + images/<id>/)。"""
        return paths.data_dir('remake')

    def _rkx_history_path(self) -> str:
        return os.path.join(self._rkx_dir(), 'history.json')

    def _rkx_load_history(self) -> list:
        p = self._rkx_history_path()
        try:
            with open(p, 'r', encoding='utf-8') as f:
                items = json.load(f)
            return items if isinstance(items, list) else []
        except Exception:  # noqa: BLE001 首次无文件/损坏一律按空表起(损坏不阻断使用)
            if os.path.isfile(p):
                bridge_log('复刻本地历史读取失败(按空表继续): %s' % p)
            return []

    def _rkx_save_history(self, items: list):
        p = self._rkx_history_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    def remake_config(self) -> dict:
        """页面初始化: {price,max_mb,max_seconds,frame_count,max_frames}(单价按代理商配置)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            data = self._api.remake_config()
            bridge_log('复刻配置: %s' % json.dumps(data, ensure_ascii=False))
            return {'ok': True, 'data': data}
        return self._call(run)

    def remake_pick_video(self) -> dict:
        """系统文件选择器选爆品视频(单选), 返回 {item:{path,name,size}}。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            types = ('视频文件 (*.mp4;*.mov;*.webm;*.mkv;*.avi)', '所有文件 (*.*)')
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False, file_types=types)
            except Exception as e:  # noqa: BLE001 取消/异常按空选处理
                bridge_log('复刻选视频对话框异常(按取消处理): %s' % e)
                res = None
            paths_ = res if isinstance(res, (list, tuple)) else ([res] if res else [])
            for p in (paths_ or []):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                if os.path.splitext(p)[1].lower() not in self.RKX_VIDEO_EXTS:
                    return {'ok': False, 'msg': '仅支持 MP4/MOV/WEBM/MKV/AVI 视频'}
                size = os.path.getsize(p)
                if size > self.RKX_VIDEO_MAX_MB * 1048576:
                    return {'ok': False, 'msg': '视频实测 %.1fMB, 超过 %dMB 上限, 请压缩后再选'
                            % (size / 1048576, self.RKX_VIDEO_MAX_MB)}
                return {'ok': True,
                        'data': {'item': {'path': p, 'name': os.path.basename(p), 'size': size}}}
            return {'ok': True, 'msg': '未选择视频', 'data': {'item': None}}
        return self._call(run)

    def _rkx_upload_core(self, p: str) -> dict:
        """上传内核(单条/批量共用): multipart 流式上传(文件句柄直传不占内存);
        网络层失败换新连接重试一次 multipart; 小视频(≤16MB)再转 b64 兜底重试一次。
        (2026-11-22 夜间实测: 复用池中半死连接会 SSLError/整段卡死 600s, 且兜底只试
        一次被 SSLError 干掉 → 用户重试 30 分钟才传上; 每次尝试独立新连接 + 自动重试)"""
        size = os.path.getsize(p)
        t0 = time.time()
        bridge_log('复刻上传开始 %s (%.1fMB)' % (os.path.basename(p), size / 1048576))
        small = size <= self.RKX_B64_FALLBACK_MB * 1048576
        try:
            data = self._api.remake_upload(p)
        except ApiError as e:
            if e.code == -1:  # 网络层异常(SSL 断流/连接中断), 换新连接重试 multipart
                bridge_log('复刻 multipart 网络异常(%s), 换新连接重试' % e)
                try:
                    data = self._api.remake_upload(p)
                except ApiError as e2:
                    if not small:
                        raise
                    bridge_log('复刻 multipart 重试仍失败(%s), 转 b64 兜底' % e2)
                    data = self._rkx_b64_with_retry(p)
            elif small:
                bridge_log('复刻 multipart 上传失败(%s), 转 b64 兜底' % e)
                data = self._rkx_b64_with_retry(p)
            else:
                raise
        bridge_log('复刻上传完成 %.1fs file=%s duration=%ss mb=%s'
                   % (time.time() - t0, data.get('file'),
                      data.get('duration'), data.get('mb')))
        return dict(data, local_name=os.path.basename(p))

    def _rkx_b64_with_retry(self, p: str) -> dict:
        """b64 兜底自带一次重试(独立短会话已保证新连接, 2s 退避避开瞬时断流)。"""
        try:
            return self._api.remake_upload_b64(p)
        except ApiError as e:
            bridge_log('复刻 b64 兜底失败(%s), 换新连接重试' % e)
            time.sleep(2)
            return self._api.remake_upload_b64(p)

    def remake_upload_video(self, path: str) -> dict:
        """multipart 流式上传 + b64 兜底 → {file,url,mb,duration,...}。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            p = str(path or '')
            if not p or not os.path.isfile(p):
                return {'ok': False, 'msg': '视频文件不存在'}
            size = os.path.getsize(p)
            if size > self.RKX_VIDEO_MAX_MB * 1048576:
                return {'ok': False, 'msg': '视频实测 %.1fMB, 超过 %dMB 上限'
                        % (size / 1048576, self.RKX_VIDEO_MAX_MB)}
            return {'ok': True, 'data': self._rkx_upload_core(p)}
        return self._call(run)

    def _rkx_analyze_core(self, video_file: str, duration: float,
                         timeout: int = 0) -> dict:  # P50-RKJOB
        """拆解内核(单条/批量共用): Qwen 拆解+选帧(按次计费在服务端, 失败自动退款)。
        长请求(实测 10-60s), 返回 {token,shots,timestamps,prompt_ai,aspect,charged}。"""
        t0 = time.time()
        bridge_log('复刻拆解开始 video=%s duration=%s' % (video_file, duration))
        if timeout:  # P50-RKJOB: 后台任务用长超时(前台 330s < 服务端扣费时长)
            data = self._api.request(
                'remake/analyze',
                {'video_file': str(video_file or ''),
                 'duration': float(duration or 0), 'model': ''},
                timeout=int(timeout))
        else:
            data = self._api.remake_analyze(str(video_file or ''), float(duration or 0))
        bridge_log('复刻拆解完成 %.1fs token=%s 镜头=%s 帧点=%s 扣费=%s'
                   % (time.time() - t0, data.get('token'), data.get('shots'),
                      data.get('timestamps'), data.get('charged')))
        return data

    def remake_analyze_video(self, video_file: str, duration: float = 0) -> dict:
        """Qwen 拆解+选帧(按次计费在服务端, 失败自动退款)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            return {'ok': True, 'data': self._rkx_analyze_core(str(video_file or ''),
                                                               float(duration or 0))}
        return self._call(run)

    def remake_frame_save(self, img_dataurl: str, ts: float) -> dict:
        """canvas 截帧(dataURL)上传落盘 → {file,url,ts}。截不出的时间点走
        remake_frame_extract 服务端 ffmpeg 兜底。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            b64 = str(img_dataurl or '')
            if ',' in b64 and b64.strip().startswith('data:'):
                b64 = b64.split(',', 1)[1]
            if not b64:
                return {'ok': False, 'msg': '截帧数据为空'}
            data = self._api.remake_frame_save(b64, float(ts or 0))
            bridge_log('复刻截帧上传 ts=%s → %s' % (data.get('ts'), data.get('url')))
            return {'ok': True, 'data': data}
        return self._call(run)

    def remake_frame_extract(self, video_file: str, ts: float) -> dict:
        """服务端 ffmpeg 兜底抽帧(canvas 对该时间点截不出来时) → {url,ts}。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            data = self._api.remake_frame_extract(str(video_file or ''), float(ts or 0))
            bridge_log('复刻ffmpeg兜底截帧 ts=%s → %s' % (data.get('ts'), data.get('url')))
            return {'ok': True, 'data': data}
        return self._call(run)

    def _rkx_redraw_core(self, token: str, fr: list, name: str = '',
                         timeout: int = 0) -> dict:  # P50-RKJOB
        """重绘内核(单条/批量共用): image-01 逐张 AI 重绘(长请求 20-90s) +
        产物自动下载落本机 + 写入本地历史(数据/图片都在用户电脑, 可随时复用)。
        fr: [{ts,url}] 已过滤含 url 的帧; 服务端返回 {prompt,images[],varied,failed,dropped,shots}。"""
        t0 = time.time()
        bridge_log('复刻重绘开始 token=%s 帧=%d张' % (token, len(fr)))
        if timeout:  # P50-RKJOB: 后台任务用长超时(前台 180s < 服务端出图时长)
            data = self._api.request(
                'remake/redraw',
                {'token': str(token or ''), 'frames': fr},
                timeout=int(timeout))
        else:
            data = self._api.remake_redraw(str(token or ''), fr)
        # ── 产物落本机: images/<id>/redraw_N.<ext>, 失败仅记录不阻断 ──
        rec_id = 'rkx_%d_%s' % (int(time.time()), token[:6])
        img_dir = os.path.join(self._rkx_dir(), 'images', rec_id)
        local_images = []
        for i, img in enumerate(data.get('images') or [], 1):
            url = str(img.get('url') or '')
            local = ''
            if url.startswith('http'):
                try:
                    import requests as _rq
                    r = _rq.get(url, timeout=60, stream=True)
                    r.raise_for_status()
                    ext = '.png' if 'png' in (r.headers.get('Content-Type') or '') else '.jpg'
                    os.makedirs(img_dir, exist_ok=True)
                    local = os.path.join(img_dir, 'redraw_%d%s' % (i, ext))
                    with open(local, 'wb') as fp:
                        for chunk in r.iter_content(262144):
                            if chunk:
                                fp.write(chunk)
                except Exception as e:  # noqa: BLE001 下载失败保留远程 url 可用
                    bridge_log('复刻重绘图下载失败(%d): %s' % (i, e))
                    local = ''
            local_images.append(dict(img, local=local))
        # 参考帧本地留档(重绘成功才有意义, 一并复制)
        local_frames = []
        for f in fr:
            local = ''
            u = str(f.get('url') or '')
            if u.startswith('http'):
                try:
                    import requests as _rq
                    r = _rq.get(u, timeout=60, stream=True)
                    r.raise_for_status()
                    ext = '.png' if 'png' in (r.headers.get('Content-Type') or '') else '.jpg'
                    os.makedirs(img_dir, exist_ok=True)
                    local = os.path.join(img_dir, 'frame_%s%s'
                                         % (str(f.get('ts') or 0).replace('.', '_'), ext))
                    with open(local, 'wb') as fp:
                        for chunk in r.iter_content(262144):
                            if chunk:
                                fp.write(chunk)
                except Exception as e:  # noqa: BLE001
                    bridge_log('复刻参考帧留档失败 ts=%s: %s' % (f.get('ts'), e))
            local_frames.append(dict(f, local=local))
        record = {
            'id': rec_id,
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'token': str(token or ''),
            # 2026-11-04(问题3): 复刻名称(用户输入, 空则回退原视频名), 列表区分用
            'name': str(name or '').strip()[:60] or str(fr[0].get('rkx_name') or '')
                    or str(fr[0].get('video_name') or ''),
            'video_name': str(fr[0].get('video_name') or ''),
            'prompt': data.get('prompt') or '',
            'shots': data.get('shots') or [],
            'timestamps': [f.get('ts') for f in fr],
            'frames': local_frames,
            'images': local_images,
            'varied': data.get('varied') or 0,
            'failed': data.get('failed') or 0,
            'status': 'done',
        }
        try:
            items = self._rkx_load_history()
            items.insert(0, record)
            self._rkx_save_history(items[:200])   # 本地上限 200 条, 防无限膨胀
        except Exception as e:  # noqa: BLE001 历史写失败不影响本次结果返回
            bridge_log('复刻本地历史写入失败: %s' % e)
        bridge_log('复刻重绘完成 %.1fs varied=%s failed=%s 本地=%s'
                   % (time.time() - t0, data.get('varied'), data.get('failed'), img_dir))
        return dict(data, record=record)

    def remake_redraw_frames(self, token: str, frames: list, name: str = '') -> dict:
        """image-01 逐张 AI 重绘 + 产物自动下载落本机 + 写入本地历史。
        frames: [{ts,url}], name: 爆品复刻名称(用户起的, 列表区分用)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            fr = [f for f in (frames or []) if isinstance(f, dict) and f.get('url')]
            if not fr:
                return {'ok': False, 'msg': '请先截取参考帧'}
            return {'ok': True,
                    'data': self._rkx_redraw_core(str(token or ''), fr, str(name or ''))}
        return self._call(run)

    def remake_finish(self, token: str, ok: bool = False, error: str = '') -> dict:
        """结单回写(EXE 侧提交成功 ok=true / 放弃或失败 ok=false+error)。"""
        def run():
            try:
                self._api.remake_finish(str(token or ''), bool(ok), str(error or '')[:300])
            except Exception as e:  # noqa: BLE001 结单回写失败不影响前端流程
                bridge_log('复刻结单回写失败 token=%s: %s' % (token, e))
            return {'ok': True}
        return self._call(run)

    def remake_history_list(self, page: int = 1, size: int = 20) -> dict:
        """服务端备份历史(分页, 仅概览; 全量含图片在 EXE 本地)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            data = self._api.remake_history(int(page or 1), int(size or 20))
            return {'ok': True, 'data': data}
        return self._call(run)

    def remake_local_list(self) -> dict:
        """EXE 本地复刻历史(全量, 含本机图片路径 —— 断网也能复用)。"""
        def run():
            items = self._rkx_load_history()
            # 顺手清掉图片文件已丢失的死记录(用户手动删目录/清盘后不再占列表)
            alive = []
            dropped = 0
            for it in items:
                imgs = [g for g in (it.get('images') or []) if g.get('local')]
                if imgs and not any(os.path.isfile(g['local']) for g in imgs):
                    dropped += 1
                    continue
                alive.append(it)
            if dropped:
                bridge_log('复刻本地历史清理 %d 条(重绘图已不在本机)' % dropped)
                self._rkx_save_history(alive)
            return {'ok': True, 'data': {'items': alive}}
        return self._call(run)

    def remake_local_fail(self, token: str, name: str = '', video_name: str = '',
                          error: str = '') -> dict:
        """重绘失败也落一条本地历史(status=failed), 列表能看到成功/失败状态
        (2026-11-04 问题3: 提交后进下方列表, 成功失败都有反馈)。"""
        def run():
            rec_id = 'rkx_%d_%s_fail' % (int(time.time()), str(token or '')[:6])
            record = {
                'id': rec_id,
                'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'token': str(token or ''),
                'name': str(name or '').strip()[:60] or str(video_name or '') or '未命名复刻',
                'video_name': str(video_name or ''),
                'prompt': '',
                'shots': [],
                'timestamps': [],
                'frames': [],
                'images': [],
                'varied': 0,
                'failed': 0,
                'status': 'failed',
                'error': str(error or '')[:300],
            }
            try:
                items = self._rkx_load_history()
                items.insert(0, record)
                self._rkx_save_history(items[:200])
            except Exception as e:  # noqa: BLE001 历史写失败不影响前端流程
                bridge_log('复刻失败记录写入失败: %s' % e)
                return {'ok': False, 'msg': '本地记录写入失败'}
            bridge_log('复刻失败已记本地历史 token=%s err=%s' % (token, str(error or '')[:80]))
            return {'ok': True}
        return self._call(run)

    def remake_local_delete(self, rec_id: str) -> dict:
        """删除本地历史(连带本机重绘图/参考帧目录)。"""
        def run():
            rid = str(rec_id or '')
            items = self._rkx_load_history()
            keep, hit = [], None
            for it in items:
                if it.get('id') == rid:
                    hit = it
                else:
                    keep.append(it)
            if hit is None:
                return {'ok': False, 'msg': '记录不存在'}
            img_dir = os.path.join(self._rkx_dir(), 'images', rid)
            try:
                import shutil
                if os.path.isdir(img_dir):
                    shutil.rmtree(img_dir, ignore_errors=True)
            except Exception as e:  # noqa: BLE001 目录删除失败仍删记录
                bridge_log('复刻历史图片目录删除失败 %s: %s' % (img_dir, e))
            self._rkx_save_history(keep)
            bridge_log('复刻本地历史已删除 id=%s' % rid)
            return {'ok': True}
        return self._call(run)

    def remake_to_storyboard(self, rec_id: str) -> dict:
        """复刻记录一键转分镜工作台(建作品+逐镜入库, 与 dsd_to_sb 同范式) → {id,shots}。
        分镜表来自拆解 shots(t0/t1/size/camera/desc), 本机重绘图按 shot 序号挂参考图;
        落库后即拥有逐镜生成/一键成片/剪映导出的完整能力。纯本地操作不扣费。"""
        def run():
            rid = str(rec_id or '')
            rec = next((it for it in self._rkx_load_history()
                        if it.get('id') == rid), None)
            if not rec:
                return {'ok': False, 'msg': '记录不存在'}
            if rec.get('status') != 'done':
                return {'ok': False, 'msg': '仅成功的复刻记录可转分镜台'}
            prompt = str(rec.get('prompt') or '')
            rows = [s for s in (rec.get('shots') or []) if isinstance(s, dict)]
            # 重绘图自带 shot 序号(服务端逐张重绘时随帧标注), 本机文件还在才可挂
            ref_by_shot = {}
            for g in rec.get('images') or []:
                local = str(g.get('local') or '')
                try:
                    si = int(g.get('shot') or 0)
                except (TypeError, ValueError):
                    si = 0
                if local and os.path.isfile(local) and si:
                    ref_by_shot.setdefault(si, local)
            if not rows and not prompt:
                return {'ok': False, 'msg': '这条记录没有提示词和分镜, 无法转换'}
            pid = self._sb.create_project(
                str(rec.get('name') or rec.get('video_name') or '爆品复刻'),
                prompt, '', '9:16', False, 0, 'rkx')
            n = 0
            for s in rows[:30]:   # MAX_SHOTS 同口径, 超出截断
                try:
                    si = int(s.get('i') or 0)
                    self._sb.add_shot(pid, {
                        'shotNo': '%02d' % (si or (n + 1)),
                        'size': str(s.get('size') or '中景'),
                        'duration': max(1.0, round(
                            float(s.get('t1') or 0) - float(s.get('t0') or 0), 2)),
                        'camera': str(s.get('camera') or '固定'),
                        'description': str(s.get('desc') or ''),
                        'visual_prompt': str(s.get('desc') or ''),
                        'refs': ([ref_by_shot[si]] if si in ref_by_shot else []),
                    })
                    n += 1
                except (ValueError, TypeError) as e:  # 单镜超限不阻断整批
                    bridge_log('复刻转分镜台跳过一镜: %s' % e)
            if n == 0:   # 老记录无分镜表: 单镜整条提示词 + 全部重绘图(≤9 张)
                self._sb.add_shot(pid, {
                    'shotNo': '01', 'size': '中景', 'duration': 5.0,
                    'camera': '固定', 'description': prompt[:200],
                    'visual_prompt': prompt,
                    'refs': [str(g.get('local')) for g in (rec.get('images') or [])
                             if g.get('local') and os.path.isfile(g['local'])][:9],
                })
                n = 1
            bridge_log('复刻已转分镜工作台: 作品 #%d「%s」%d 镜'
                       % (pid, rec.get('name') or '', n))
            # 2026-12-22(第二十二批): 转过来的作品「有分镜没资产」——
            # 后台自动归纳一次角色/场景/道具(按次扣算力, 前端已写明扣多少),
            # 别让客户到一键成片才发现资产是空的。
            self._sb_auto_assets_bg(pid, 'remake')
            return {'ok': True, 'msg': '已创建分镜作品(共 %d 镜)' % n,
                    'data': {'id': pid, 'shots': n, 'auto_assets': True}}
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # 视频反推剧本(2026-12-25, 第五十批): 内核在 app/vrev.py, 这里只做薄封装
    # 阶段 preparing → probing → compressing → uploading → 模型调用 → 完成
    # 限制: 视频 ≤ 50MB, 只支持 mp4/mov/avi/mkv/webm
    # 进度走 vrev_event 推送(页面内联显示, 不锁客户端); 失败自动退款在服务端
    # ═══════════════════════════════════════════════════════════════

    def _vrev_eng(self):
        """引擎单例(绑定 api / 事件推送 / 日志)。"""
        eng = getattr(self, '_vrev_engine', None)
        if eng is None:
            eng = vrev_mod.VrevEngine(api=self._api, push=self._push, log=bridge_log)
            self._vrev_engine = eng
        return eng

    def vrev_config(self) -> dict:
        """页面初始化: {price,max_mb,max_bytes,models,default_model,fps,source,block_field}。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                return {'ok': True, 'data': self._vrev_eng().config()}
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '读取配置失败: %s' % e}
        return self._call(run)

    def vrev_pick_video(self) -> dict:
        """系统文件选择器选视频(单选) → {item:{path,name,size}}。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            types = ('视频文件 (*.mp4;*.mov;*.avi;*.mkv;*.webm)', '所有文件 (*.*)')
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False, file_types=types)
            except Exception as e:  # noqa: BLE001 取消/异常按空选处理
                bridge_log('视频反推选视频对话框异常(按取消处理): %s' % e)
                res = None
            paths_ = res if isinstance(res, (list, tuple)) else ([res] if res else [])
            for p in (paths_ or []):
                p = str(p)
                if not p or not os.path.isfile(p):
                    continue
                try:
                    item = self._vrev_eng().check_file(p)
                except Exception as e:  # noqa: BLE001
                    return {'ok': False, 'msg': str(e)}
                return {'ok': True, 'data': {'item': item}}
            return {'ok': True, 'msg': '未选择视频', 'data': {'item': None}}
        return self._call(run)

    def vrev_probe(self, path: str) -> dict:
        """ffprobe 探测 → {duration,width,height,sizeBytes,hasAudio}。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                return {'ok': True, 'data': self._vrev_eng().probe(str(path or ''))}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)}
        return self._call(run)

    def vrev_run(self, path: str, model: str = '') -> dict:
        """起后台线程跑完整条链路(压缩 → 上传 → 模型反推), 进度经 vrev_event 推 UI。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                return {'ok': True, 'data': self._vrev_eng().start(str(path or ''),
                                                                  str(model or ''))}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)}
        return self._call(run)

    def vrev_cancel(self) -> dict:
        """取消当前反推(置取消标记 + 杀 ffmpeg 进程树)。"""
        def run():
            try:
                return {'ok': True, 'data': self._vrev_eng().cancel()}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)}
        return self._call(run)

    def vrev_status(self) -> dict:
        """当前作业状态(事件推送丢失时的兜底轮询)。"""
        def run():
            try:
                return {'ok': True, 'data': self._vrev_eng().status()}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)}
        return self._call(run)

    def vrev_history(self) -> dict:
        """反推记录(服务端存, 可改/可删/可清空) → {items:[...]}。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                items = self._vrev_eng().history()
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '读取记录失败: %s' % e}
            return {'ok': True, 'data': {'items': items}}
        return self._call(run)

    def vrev_history_update(self, rec_id, text: str = '') -> dict:
        """改一条记录的剧本正文。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                self._vrev_eng().history_update(int(rec_id or 0), str(text or ''))
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '保存失败: %s' % e}
            return {'ok': True, 'msg': '已保存修改', 'data': {'id': int(rec_id or 0)}}
        return self._call(run)

    def vrev_history_remove(self, rec_id) -> dict:
        """删一条记录。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                self._vrev_eng().history_remove(int(rec_id or 0))
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '删除失败: %s' % e}
            return {'ok': True, 'msg': '已删除', 'data': {'id': int(rec_id or 0)}}
        return self._call(run)

    def vrev_history_clear(self) -> dict:
        """清空全部记录。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            try:
                self._vrev_eng().history_clear()
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '清空失败: %s' % e}
            return {'ok': True, 'msg': '已清空', 'data': {}}
        return self._call(run)

    def vrev_save_script(self, text: str, name: str = '') -> dict:
        """保存到剧本/工作台(本机工作台目录落 .md) → {path}。"""
        def run():
            try:
                data = self._vrev_eng().save_script(str(text or ''), str(name or ''))
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '已保存', 'data': data}
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # 批量复刻(2026-11-16, 2026-11-19 多平台化): 抖音/快手/小红书分享口令粘贴 →
    # 本机 Chromium 批量解析去重(与「短视频解析」菜单同一套 sv_parse 聚合层,
    # Cookie 按需拉取/平台请求头下载全复用) → 后台线程逐条跑
    # 「下载无水印视频→上传→拆解→本机截帧→AI重绘」全链,
    # 成功记录写入与单条流程相同的本地 history.json(「使用」弹窗无缝复用)。
    # 进度经 rkx_batch_event 实时推送; 解析/下载/截帧全在本机, 服务端接口
    # 与单条流程完全同款, 不新增任何服务端负载类型。
    # ═══════════════════════════════════════════════════════════════

    def remake_batch_parse(self, text: str) -> dict:
        """分享口令(三平台可混粘) → 提取链接/ID 去重 → 本机 Chromium 批量解析。
        返回与候选同序的 results:[{ok,platform,kind,id,title,author,duration_ms,
        cover,url,backup} 或 {ok:false,token,platform,error}](失败逐条隔离,
        前端逐条展示)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            cands = sv_parse_mod.extract_candidates(str(text or ''))
            if not cands:
                return {'ok': False,
                        'msg': '没有识别到支持的链接, 请粘贴抖音/快手/小红书分享口令'}
            if len(cands) > remake_batch_mod.BATCH_MAX_ITEMS:
                return {'ok': False,
                        'msg': '一次最多解析 %d 条(识别到 %d 条), 请分批提交'
                               % (remake_batch_mod.BATCH_MAX_ITEMS, len(cands))}
            # 抖音/小红书候选存在才拉对应 Cookie(与 svparse_parse 同款按需逻辑,
            # 未配置/拉取失败只拦对应平台候选, 不阻塞其它平台)
            cookie, xhs_cookie = '', ''
            douyin_fail, xhs_fail = '', ''
            if any(c.get('platform') == 'douyin' for c in cands):
                try:
                    ck = self._api.svparse_cookie('douyin')
                    cookie = str((ck.get('cookie') if isinstance(ck, dict) else '') or '')
                    if not ck.get('configured'):
                        douyin_fail = '总后台未配置抖音 Cookie, 请联系管理员在「系统配置」里粘贴'
                except ApiError as e:
                    douyin_fail = '获取抖音 Cookie 失败: %s' % str(e)[:120]
                except Exception as e:  # noqa: BLE001 网络类异常不阻塞其它平台
                    douyin_fail = '获取抖音 Cookie 失败: %s' % type(e).__name__
                if douyin_fail:
                    bridge_log('批量复刻抖音 Cookie 不可用: %s' % douyin_fail)
            if any(c.get('platform') == 'xhs' for c in cands):
                try:
                    xk = self._api.svparse_cookie('xhs')
                    xhs_cookie = str((xk.get('cookie') if isinstance(xk, dict) else '') or '')
                    if not xk.get('configured'):
                        xhs_fail = '总后台未配置小红书 Cookie(免登录失败时无法注入重试)'
                except ApiError as e:
                    xhs_fail = '获取小红书 Cookie 失败: %s' % str(e)[:120]
                except Exception as e:  # noqa: BLE001
                    xhs_fail = '获取小红书 Cookie 失败: %s' % type(e).__name__
                if xhs_fail:
                    bridge_log('批量复刻小红书 Cookie 不可用: %s' % xhs_fail)
            if not self._rkx_parse_lock.acquire(blocking=False):
                return {'ok': False, 'msg': '已有解析/复刻在进行中, 请稍候'}
            try:
                # Cookie 拉取失败的抖音候选直接标错, 快手/小红书照常解析
                if douyin_fail:
                    for c in cands:
                        if c.get('platform') == 'douyin':
                            c['preset_error'] = douyin_fail
                t0 = time.time()
                results = sv_parse_mod.parse_many(cands, log=bridge_log,
                                                  douyin_cookie=cookie,
                                                  xhs_cookie=xhs_cookie)
                n_ok = sum(1 for r in results if r and r.get('ok'))
                bridge_log('批量复刻解析完成 %.1fs 候选=%d 成功=%d'
                           % (time.time() - t0, len(cands), n_ok))
                return {'ok': True, 'msg': '解析完成: %d/%d 条可用' % (n_ok, len(cands)),
                        'data': {'results': results}}
            finally:
                self._rkx_parse_lock.release()
        return self._call(run)

    def remake_batch_start(self, items, name: str = '') -> dict:
        """开始批量复刻(items: parse 结果里勾选的 ok=true 子集)。
        会员闸与任务提交同口径; 编排在后台线程, 进度走 rkx_batch_event。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                job = self._rkxb.start(items if isinstance(items, list) else [],
                                       name=str(name or '').strip())
            except remake_batch_mod.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '批量复刻已开始',
                    'data': {'job': remake_batch_mod.RemakeBatch.view(job)}}
        return self._call(run)

    def remake_batch_cancel(self, job_id: int) -> dict:
        """终止进行中的批量作业(当前条目收尾后停止, 已完成条目保留)。"""
        def run():
            try:
                return self._rkxb.cancel(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def remake_batch_list(self) -> dict:
        """批量作业列表(新→旧, 含进行中; 前端进入批量页时拉一次 + 事件热更)。"""
        def run():
            return {'ok': True, 'data': {'jobs': self._rkxb.list_jobs()}}
        return self._call(run)

    def remake_batch_delete(self, job_id: int) -> dict:
        """删除批量作业(连同本机下载的视频目录; 进行中不可删)。"""
        def run():
            try:
                return self._rkxb.delete(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # ── 后台复刻任务专用 core(2026-12-25 · P50 第五十批) ──
    # 前台超时(拆解 330s / 重绘 180s)比服务端实际扣费时长短, 客户端先超时
    # 会被误判成失败; 后台线程不赶时间, 这里给足等待窗口, 终态以服务端为准。
    def _rkx_job_analyze_core(self, video_file: str, duration: float) -> dict:
        """后台任务拆解(默认 900s, 覆盖服务端 Qwen 300s + ffmpeg 场景检测)。"""
        return self._rkx_analyze_core(video_file, duration,
                                      timeout=remake_jobs_mod.ANALYZE_TIMEOUT)

    def _rkx_job_redraw_core(self, token: str, fr: list, name: str = '') -> dict:
        """后台任务重绘(默认 600s); 产物落本机 + 写本地历史(同单条流程口径)。"""
        return self._rkx_redraw_core(token, fr, name,
                                     timeout=remake_jobs_mod.REDRAW_TIMEOUT)

    def _rkx_frame_local_core(self, video: str, ts: float, out_path: str) -> str:
        """本机 ffmpeg 抽帧(与批量复刻同口径): 抽不出返回 '', 由服务端兜底。"""
        import subprocess

        from . import video_merge
        tools = video_merge.tools_ok()
        if not (tools.get('ffmpeg') and video and os.path.isfile(video)):
            return ''
        try:
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
        except OSError:
            pass
        cmd = [tools['ffmpeg'], '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
               '-ss', ('%.3f' % max(0.0, float(ts or 0))), '-i', video,
               '-frames:v', '1', '-q:v', '2', out_path]
        try:
            p = video_merge._popens(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            _, err = p.communicate(timeout=30)
            if (p.returncode == 0 and os.path.isfile(out_path)
                    and os.path.getsize(out_path) > 1024):
                return out_path
            bridge_log('复刻任务本机截帧失败 ts=%s: %s'
                       % (ts, (err or b'').decode('utf-8', 'ignore')[:120].strip()))
        except Exception as e:  # noqa: BLE001 超时/杀软拦截等
            bridge_log('复刻任务本机截帧异常 ts=%s: %s' % (ts, e))
        try:
            if os.path.isfile(out_path):
                os.remove(out_path)
        except OSError:
            pass
        return ''
    # ═══════════════════════════════════════════════════════════════
    # 后台复刻任务队列(2026-12-25 · P50 第五十批): 单条/批量复刻都转入
    # 后台任务(remake_jobs.py)—— 前台不再被全屏遮罩卡住, 复刻页下方常驻
    # 「正在运行中的任务」列表; 进度经 rkx_job_event 实时推送 + 兜底轮询。
    # 终态一律回写 remake/finish(服务端不再留 analyzed 中间态)。
    # ═══════════════════════════════════════════════════════════════

    def remake_job_start(self, video_path: str, video_name: str = '',
                         name: str = '') -> dict:
        """发起一条后台复刻任务(入队即返回, 全链在客户端后台线程跑)。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                job = self._rkxj.start(str(video_path or ''),
                                       str(video_name or '').strip(),
                                       str(name or '').strip())
            except remake_jobs_mod.JobError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001
                bridge_log('复刻任务发起异常: %s' % e)
                return {'ok': False, 'msg': '发起失败: %s' % str(e)[:120]}
            return {'ok': True, 'msg': '已转入后台队列', 'data': {'job': job}}
        return self._call(run)

    def remake_job_list(self) -> dict:
        """后台复刻任务列表(新→旧; 含进行中)。进复刻页拉一次 + 事件热更。"""
        def run():
            try:
                # 顺手把服务端卡在 analyzed 中间态的过期会话关掉(客户端漏回写的兜底)
                self._rkxj.reconcile_stale()
            except Exception as e:  # noqa: BLE001
                bridge_log('复刻任务残留会话清理失败: %s' % e)
            return {'ok': True, 'data': {'jobs': self._rkxj.list_jobs()}}
        return self._call(run)

    def remake_job_cancel(self, job_id: int) -> dict:
        """取消后台复刻任务(排队中直接取消; 执行中当前步骤后停止)。"""
        def run():
            try:
                return self._rkxj.cancel(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def remake_job_delete(self, job_id: int) -> dict:
        """删除后台复刻任务记录(进行中不可删)。"""
        def run():
            try:
                return self._rkxj.delete(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def remake_job_retry(self, job_id: int) -> dict:
        """重试后台复刻任务(同一视频重新入队一条新作业)。"""
        def run():
            try:
                return self._rkxj.retry(int(job_id or 0))
            except (TypeError, ValueError):
                return {'ok': False, 'msg': '参数错误'}
        return self._call(run)

    def remake_job_engines(self) -> dict:
        """引擎 → 任务类型(单一来源: 模块级 LJ_ENGINE_TYPE)。

        前端「用这条任务去生成视频」要按引擎找到对应任务类型页; 历史上 h3s
        引擎因漏分支被静默降级成豆包 video(占豆包账号额度而不是按次计费),
        所以这里直接下发 LJ_ENGINE_TYPE, 前端不许自己另造映射表。
        豆包视频链路是前台已有分支(视频页), 这里只补一个展示用条目。"""
        def run():
            engines = {}
            for eng, ttype in LJ_ENGINE_TYPE.items():
                engines[eng] = {'type': ttype, 'label': LJ_ENGINE_NAME.get(eng, eng)}
            engines['doubao'] = {'type': 'video', 'label': '豆包视频'}
            return {'ok': True, 'data': {'engines': engines}}
        return self._call(run)
    # 短视频解析(2026-11-18): 独立菜单 · 抖音/快手/小红书 口令一站式解析下载。
    # 解析/下载全在用户本机 Chromium/直链进行, 不占服务器 CPU 不经服务器转发;
    # 唯一服务端交互 = 抖音候选存在时按需拉取总后台配置的登录 Cookie
    # (svparse/cookie 登录态接口, 不走 client_config 全局广播防泄露)。
    # 解析与爆品复刻共用 _rkx_parse_lock(同一时刻只起一个 Chromium 会话,
    # 避免两个浏览器并发把用户电脑 CPU 打满)。
    # ═══════════════════════════════════════════════════════════════
    SVPARSE_MAX_ITEMS = 20          # 单批解析上限(与批量复刻同量级)
    SVPARSE_MAX_MB = 200            # 单条视频下载上限(长视频合集兜底)

    def svparse_parse(self, text: str) -> dict:
        """混合口令整段粘贴 → 识别平台 → 本机 Chromium 批量解析。
        返回与候选同序 results:[{ok,platform,id,kind,title,author,duration_ms,
        cover,url,backup,images?} 或 {ok:false,token,platform,error}]。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            cands = sv_parse_mod.extract_candidates(str(text or ''))
            if not cands:
                return {'ok': False,
                        'msg': '没有识别到支持的链接, 请粘贴抖音/快手/小红书分享口令'}
            if len(cands) > Bridge.SVPARSE_MAX_ITEMS:
                return {'ok': False,
                        'msg': '一次最多解析 %d 条(识别到 %d 条), 请分批粘贴'
                               % (Bridge.SVPARSE_MAX_ITEMS, len(cands))}
            # 抖音/小红书候选存在才拉对应 Cookie(按需, 未配置时不阻塞其它平台)
            cookie, xhs_cookie = '', ''
            douyin_fail, xhs_fail = '', ''
            if any(c.get('platform') == 'douyin' for c in cands):
                try:
                    ck = self._api.svparse_cookie('douyin')
                    cookie = str((ck.get('cookie') if isinstance(ck, dict) else '') or '')
                    if not ck.get('configured'):
                        douyin_fail = '总后台未配置抖音 Cookie, 请联系管理员在「系统配置」里粘贴'
                except ApiError as e:
                    douyin_fail = '获取抖音 Cookie 失败: %s' % str(e)[:120]
                except Exception as e:  # noqa: BLE001 网络类异常不阻塞其它平台
                    douyin_fail = '获取抖音 Cookie 失败: %s' % type(e).__name__
                if douyin_fail:
                    bridge_log('svparse 抖音 Cookie 不可用: %s' % douyin_fail)
            if any(c.get('platform') == 'xhs' for c in cands):
                try:
                    xk = self._api.svparse_cookie('xhs')
                    xhs_cookie = str((xk.get('cookie') if isinstance(xk, dict) else '') or '')
                    if not xk.get('configured'):
                        xhs_fail = '总后台未配置小红书 Cookie(免登录失败时无法注入重试)'
                except ApiError as e:
                    xhs_fail = '获取小红书 Cookie 失败: %s' % str(e)[:120]
                except Exception as e:  # noqa: BLE001
                    xhs_fail = '获取小红书 Cookie 失败: %s' % type(e).__name__
                if xhs_fail:
                    bridge_log('svparse 小红书 Cookie 不可用: %s' % xhs_fail)

            if not self._rkx_parse_lock.acquire(blocking=False):
                return {'ok': False, 'msg': '已有解析/复刻在进行中, 请稍候'}
            try:
                # Cookie 拉取失败的抖音候选直接标错, 快手/小红书照常解析
                if douyin_fail:
                    for c in cands:
                        if c.get('platform') == 'douyin':
                            c['preset_error'] = douyin_fail
                t0 = time.time()
                results = sv_parse_mod.parse_many(
                    cands, log=bridge_log, douyin_cookie=cookie,
                    xhs_cookie=xhs_cookie)
                n_ok = sum(1 for r in results if r and r.get('ok'))
                bridge_log('短视频解析完成 %.1fs 候选=%d 成功=%d'
                           % (time.time() - t0, len(cands), n_ok))
                return {'ok': True, 'msg': '解析完成: %d/%d 条可用'
                                          % (n_ok, len(cands)),
                        'data': {'results': results}}
            finally:
                self._rkx_parse_lock.release()
        return self._call(run)

    def _svp_start_download(self, rows) -> dict:
        """公共下载管线(svparse_download / svparse_redownload 共用)。

        rows: [{url,platform,title,id,images?}] — images 存在时视为图文笔记
        逐张落盘。3 并发线程池跑(单线程串行大文件时段空闲明显, 3~4 并发
        可吃满家用带宽又不触发平台限流)。进度经 svparse_download_event 推送
        {idx,total,seq,name,mb,pct,ok,error,file,done}。"""
        if getattr(self, '_svp_dl_running', False):
            return {'ok': False, 'msg': '已有下载在进行中'}
        self._svp_dl_running = True
        self._svp_dl_cancel.clear()
        dest_dir = paths.data_dir('svparse')
        os.makedirs(dest_dir, exist_ok=True)
        total = len(rows)

        def _download_one(idx, it):
            if self._svp_dl_cancel.is_set():
                self._push('svparse_download_event',
                           {'idx': idx, 'total': total, 'ok': False,
                            'error': '已取消', 'done': True})
                return
            plat = str(it.get('platform') or 'douyin')
            title = str(it.get('title') or '')
            fallback = str(it.get('id') or ('%02d' % (idx + 1)))
            urls = ([str(u) for u in (it.get('images') or []) if u]
                    if it.get('images') else [str(it.get('url') or '')])
            is_note = bool(it.get('images'))  # 图文笔记: URL 无后缀, 下载后按文件头定扩展名
            seq = '%02d' % (idx + 1)
            last_err = '未提供下载地址'
            n_ok = 0
            dest = ''
            for j, u in enumerate(urls):
                if self._svp_dl_cancel.is_set():
                    break
                if not u:
                    continue
                suffix = ('_%d' % (j + 1)) if len(urls) > 1 else ''
                base = '%s_%s%s_%s' % (
                    seq, sv_parse_mod.safe_filename(title, fallback, 40),
                    suffix, fallback[:18])
                name = base + (_url_media_ext(u) if is_note else '.mp4')
                dest = os.path.join(dest_dir, name)
                self._push('svparse_download_event',
                           {'idx': idx, 'total': total, 'seq': seq,
                            'name': name, 'mb': 0, 'pct': 0,
                            'ok': False, 'done': False})

                def _pct(done, clen, _idx=idx, _total=total,
                         _seq=seq, _name=name):
                    pct = int(done * 100 / clen) if clen else 0
                    self._push('svparse_download_event',
                               {'idx': _idx, 'total': _total,
                                'seq': _seq, 'name': _name,
                                'mb': round(done / 1048576.0, 1),
                                'pct': min(99, pct),
                                'ok': False, 'done': False})

                try:
                    if is_note:
                        # 先落 .dl 临时文件, 按文件头识别真实格式再改名
                        tmp = os.path.join(dest_dir, base + '.dl')
                        sv_parse_mod.download(
                            u, plat, tmp, log=bridge_log,
                            max_mb=Bridge.SVPARSE_MAX_MB,
                            should_cancel=self._svp_dl_cancel.is_set,
                            done_cb=_pct)
                        ext = _sniff_media_ext(tmp) or '.webp'
                        dest = os.path.join(dest_dir, base + ext)
                        os.replace(tmp, dest)
                    else:
                        sv_parse_mod.download(
                            u, plat, dest, log=bridge_log,
                            max_mb=Bridge.SVPARSE_MAX_MB,
                            should_cancel=self._svp_dl_cancel.is_set,
                            done_cb=_pct)
                    n_ok += 1
                    last_err = ''
                except Exception as e:  # noqa: BLE001 备用链路继续
                    last_err = '%s' % e
                    bridge_log('下载失败[%s]: %s' % (name, e))
            ok = n_ok > 0
            self._push('svparse_download_event',
                       {'idx': idx, 'total': total, 'seq': seq,
                        'name': sv_parse_mod.safe_filename(title, fallback, 40),
                        'mb': 0, 'pct': 100 if ok else 0,
                        'ok': ok,
                        'error': '' if ok else (last_err or '下载失败'),
                        'file': dest_dir, 'done': True})
            # 解析记录落库(2026-11-20): 图文多张记目录, 单件记文件本体
            rec_path = dest_dir if (is_note and n_ok > 1) else dest
            rec_size = 0
            if ok and os.path.isfile(rec_path):
                try:
                    rec_size = os.path.getsize(rec_path)
                except OSError:
                    rec_size = 0
            # 源地址留存(2026-11-26): 失败条目可从记录页一键重下;
            # 图文多 URL 存 JSON 数组, 单视频存直链
            rec_url = json.dumps(urls, ensure_ascii=False) if is_note \
                else (urls[0] if urls else '')
            self._svp_store.record(
                plat, title, str(it.get('id') or ''), rec_path,
                file_size=rec_size,
                status='ok' if ok else 'failed',
                error='' if ok else (last_err or '下载失败'),
                url=rec_url)

        def worker():
            try:
                with ThreadPoolExecutor(max_workers=3,
                                        thread_name_prefix='svp-dl') as pool:
                    futs = [pool.submit(_download_one, idx, it)
                            for idx, it in enumerate(rows)]
                    for f in futs:
                        try:
                            f.result()
                        except Exception as e:  # noqa: BLE001 单条异常不拖垮整批
                            bridge_log('svparse 下载任务异常: %s' % e)
            finally:
                self._svp_dl_running = False
                self._push('svparse_download_event',
                           {'idx': -1, 'total': total, 'done': True,
                            'finished': True})

        threading.Thread(target=worker, daemon=True,
                         name='svparse-download').start()
        return {'ok': True, 'msg': '开始下载 %d 条到本机' % total,
                'data': {'dir': dest_dir, 'total': total}}

    def svparse_download(self, items) -> dict:
        """下载勾选的解析结果到本机(data/svparse/), 后台 3 并发线程池跑。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            rows = items if isinstance(items, list) else []
            if not rows:
                return {'ok': False, 'msg': '请先勾选要下载的视频'}
            rows = rows[:Bridge.SVPARSE_MAX_ITEMS]
            return self._svp_start_download(rows)
        return self._call(run)

    def svparse_redownload(self, rows) -> dict:
        """解析记录失败条目一键重下(2026-11-26): 用记录里留存的源地址重跑管线。

        rows: [{id,url,platform,title,vid}] — url 单视频直链 / 图文为 JSON 数组。"""
        rows = rows if isinstance(rows, list) else []

        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            if not rows:
                return {'ok': False, 'msg': '请先勾选要下载的视频'}
            items = []
            for r in rows[:Bridge.SVPARSE_MAX_ITEMS]:
                if not isinstance(r, dict):
                    continue
                src = str(r.get('url') or '')
                images, url = [], ''
                if src.startswith('['):
                    try:
                        images = [str(u) for u in json.loads(src) if u]
                    except Exception:  # noqa: BLE001 坏 JSON 视为无源地址
                        images = []
                else:
                    url = src
                if not url and not images:
                    continue
                items.append({'url': url, 'images': images,
                              'platform': str(r.get('platform') or ''),
                              'title': str(r.get('title') or ''),
                              'id': str(r.get('vid') or r.get('id') or '')})
            if not items:
                return {'ok': False,
                        'msg': '所选记录没有可用的源地址(旧版本记录不支持重下)'}
            return self._svp_start_download(items)
        return self._call(run)

    def svparse_download_cancel(self) -> dict:
        """终止进行中的批量下载(当前分块收尾后停止)。"""
        self._svp_dl_cancel.set()
        return {'ok': True, 'msg': '已发送取消指令, 正在收尾'}
        # noqa 注: 该方法无需 _call(纯内存标记, 立即返回)

    def svparse_open_folder(self) -> dict:
        """打开解析产物目录(资源管理器)。"""
        d = paths.data_dir('svparse')
        os.makedirs(d, exist_ok=True)
        if os.name == 'nt':
            os.startfile(d)  # noqa: S606 仅 Windows 打包环境运行
        return {'ok': True, 'data': {'path': d}}

    def svparse_history(self, page: int = 1, size: int = 10) -> dict:
        """解析记录分页(2026-11-20): 本机下载历史, 成功/失败都留痕可回查。"""
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            return {'ok': True,
                    'data': self._svp_store.list_page(page, size)}
        return self._call(run)


    # ═══════════════════════════════════════════════════════════════
    # 无限画布(2026-11-05): 图片上传/下载辅助 —— 画布数据 CRUD/AI 分镜/
    # 提示词预览全走 api_client 的 canvas_* 直连, 这里只补 EXE 本机文件桥。
    # ═══════════════════════════════════════════════════════════════

    def canvas_upload_image(self, path: str) -> dict:
        """本机图片 → 站端 ai_ref 临时直链(复用 Ai.image_ref_upload, 魔数校验)。

        画布节点存直链 URL; canvas/save 时服务端自动把 ai_ref 复制进
        upload/canvas/ 持久目录(2h GC 就不会丢图)。"""
        def run():
            p = str(path or '')
            if not p or not os.path.isfile(p):
                return {'ok': False, 'msg': '文件不存在'}
            ext = os.path.splitext(p)[1].lower().lstrip('.')
            if ext not in ('png', 'jpg', 'jpeg', 'webp', 'bmp'):
                return {'ok': False, 'msg': '仅支持 PNG/JPG/WEBP/BMP 图片'}
            if os.path.getsize(p) > Bridge.REF_IMAGE_MAX_MB * 1024 * 1024:
                return {'ok': False, 'msg': '图片实测 %.1fMB, 超过 %dMB 上限, 请压缩后再传'
                        % (os.path.getsize(p) / (1024 * 1024.0), Bridge.REF_IMAGE_MAX_MB)}
            import base64
            with open(p, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('ascii')
            try:
                r = self._api.image_ref_upload(b64)
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except KickedError:
                raise
            except Exception as e:  # noqa: BLE001 网络/超时统一友好提示
                return {'ok': False, 'msg': '参考图上传失败: %s' % e.__class__.__name__}
            bridge_log('画布参考图已上传 %s → %s' % (os.path.basename(p), r.get('file', '')))
            return {'ok': True, 'data': {'url': r.get('url', ''), 'file': r.get('file', '')}}
        return self._call(run)

    def canvas_download_images(self, urls) -> dict:
        """画布参考图(本站直链) → 本机临时文件。

        「发起视频」时豆包视频表单按本机绝对路径挂参考图(引擎提交时再逐张
        传站端临时直链) —— 复用现有引擎链路, 画布不改一行任务代码。"""
        def run():
            import requests
            arr = urls if isinstance(urls, (list, tuple)) else []
            out, dl_dir = [], paths.data_dir('canvas_tmp')
            for u in (arr or []):
                u = str(u or '')
                if not u:
                    continue
                name = os.path.basename(u.split('?')[0]) or 'ref.jpg'
                local = os.path.join(dl_dir, name)
                if not os.path.isfile(local):            # 同名图直接复用缓存
                    try:
                        resp = requests.get(u, timeout=30)
                        resp.raise_for_status()
                        with open(local, 'wb') as f:
                            f.write(resp.content)
                    except Exception as e:  # noqa: BLE001 单张失败不拖垮整组
                        bridge_log('画布参考图下载失败 %s: %s' % (u, e))
                        return {'ok': False, 'msg': '参考图下载失败, 请重试'}
                out.append({'url': u, 'local': local,
                            'name': os.path.splitext(name)[0]})
            return {'ok': True, 'data': {'items': out}}
        return self._call(run)

    # ── 画布数据 CRUD / AI 分镜 / 预览(js_api) ──
    # 前端 callApi 统一走 pywebview 桥: api_client 不能直接暴露给 JS, 必须在
    # Bridge 包一层 —— 否则 window.pywebview.api.canvas_save 不存在,
    # 前端报「客户端调用异常: api[name] is not a function」(2026-11-05 修复)。

    def _canvas_api(self):
        """画布 HTTP 调用前置: 已登录才放行。"""
        if not self._auth.is_logged_in:
            return None, {'ok': False, 'msg': '请先登录'}
        return self._api, None

    def canvas_config(self) -> dict:
        """页面初始化参数: {price_canvas,max_nodes,max_images,total_seconds,max_shots}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_config()}
        return self._call(run)

    def canvas_list(self) -> dict:
        """我的画布列表 → {list:[{id,title,shots,chars,duration,update_time}]}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_list()}
        return self._call(run)

    def canvas_load(self, canvas_id) -> dict:
        """读一个画布 → {canvas:{id,title,nodes,characters,global_prompt}}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_load(canvas_id)}
        return self._call(run)

    def canvas_save(self, payload: dict) -> dict:
        """保存画布 → {canvas:{id,nodes,characters,shots,duration}, dropped}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            data = api.canvas_save(payload if isinstance(payload, dict) else {})
            c = data.get('canvas') or {}
            bridge_log('画布已保存 id=%s shots=%s dur=%s dropped=%s'
                       % (c.get('id', 0), c.get('shots', 0), c.get('duration', 0),
                          data.get('dropped', 0)))
            return {'ok': True, 'data': data}
        return self._call(run)

    def canvas_delete(self, canvas_id) -> dict:
        """删画布(持久图跟随清理)。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_delete(canvas_id)}
        return self._call(run)

    def canvas_preview(self, nodes, global_prompt: str = '', characters=None,
                       style: str = '', mode: str = '') -> dict:
        """拼最终提示词(不建单不扣费) → {prompt,images[],duration,shots,dropped}
        style = 全局画面风格(2026-11-06 P1-2, 服务端拼进全片提示词)。
        mode='per_shot'(2026-11-25 画布逐镜批量发布) → {shots:[...],count}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_preview(
                nodes if isinstance(nodes, list) else [],
                str(global_prompt or ''),
                characters if isinstance(characters, list) else [],
                str(style or ''),
                str(mode or ''))}
        return self._call(run)

    def canvas_shot_image(self, payload) -> dict:
        """AI 概念图(2026-11-06 P1-1): 单镜 → tt-image-2.5 静态概念图, 服务端落
        canvas 持久目录, 仅画布预览(不进提示词/不占 9 张参考图预算)。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            data = api.canvas_shot_image(payload if isinstance(payload, dict) else {})
            bridge_log('画布AI概念图: %s' % (data.get('url') or data.get('msg') or ''))
            return {'ok': True, 'data': data}
        return self._call(run)

    def canvas_templates(self) -> dict:
        """内置分镜模板库(2026-11-06 P1-4) → {list:[{key,name,desc,global,style,nodes[]}]}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.canvas_templates()}
        return self._call(run)

    def canvas_ai_shots(self, idea: str, count=4) -> dict:
        """AI 写分镜(按次扣费, 失败服务端自动退款) → {shots[],charged,power_after}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            try:
                cnt = int(count)
            except (TypeError, ValueError):
                cnt = 4
            data = api.canvas_ai_shots(str(idea or ''), cnt)
            bridge_log('画布AI分镜: %s 镜, 扣 %s' % (len(data.get('shots') or []),
                                                    data.get('charged', 0)))
            return {'ok': True, 'data': data}
        return self._call(run)

    def canvas_batch_publish(self, shots, engine: str = 'h3',
                             resolution: str = '', ratio: str = '16:9',
                             account_key: str = '', duration: int = 15) -> dict:
        """画布逐镜批量发布(2026-11-25, 竞品「无限发布」等价体验): UI 把
        服务端 per_shot 逐镜拆分数据([{title,prompt,images[]}])一次传入, 桥端
        逐镜下载参考图直链 → 逐镜入队(豆包 video / H3 ai_h3), 队列串行消费。
        H3 提交撞服务端限流(30s 间隔/12 次每小时)由引擎自动等待重试, 长批次
        不中断; 终态落 downloads/, 画布节点无视频位不做回写。
        account_key(2026-11-26): 豆包链路账号模式 —— 空=调度器 LRU 多号轮换,
        指定=全部任务固定单号串行排队; H3 不占账号恒传空。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            arr = shots if isinstance(shots, list) else []
            if not arr:
                return {'ok': False, 'msg': '没有可发布的镜头'}
            if len(arr) > 50:            # 防呆上限(服务端画布 max_nodes 内, 理论不可达)
                arr = arr[:50]
            # engine → 任务类型: 2026-11-27 补 h3s(云端Seedance 2.0 fast);
            # 2026-11-30 补 h3s25(云端Seedance 2.5, 按秒计费)。
            # 原来只认 'h3', 'h3s' 落 else → 建出豆包 video 任务(占豆包账号额度,
            # 而用户明明选的是按次计费的 Seedance)—— 静默降级, 必须显式分支。
            eng = str(engine or '').strip().lower()
            is_h3 = eng == 'h3'
            is_h3s = eng == 'h3s'
            # 2026-12-20: 云端模型族扩到 2.5/2.6/HappyWan/PixVerse V7(都按秒计费)
            is_seed = eng in ('h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse')
            ttype = LJ_ENGINE_TYPE.get(eng, 'video')
            try:
                ratio_s = str(ratio or '').strip()
                if ratio_s not in ('16:9', '9:16', '1:1'):
                    ratio_s = '16:9'
                if ratio_s == '1:1' and not is_seed:
                    ratio_s = '16:9'      # 1:1 只有 Seedance 有
            except Exception:  # noqa: BLE001
                ratio_s = '16:9'
            import requests as _rq
            dl_dir = paths.data_dir('canvas_tmp')
            done, errs = 0, []
            for i, s in enumerate(arr, 1):
                s = s if isinstance(s, dict) else {}
                prompt = str(s.get('prompt') or '').strip()
                if not prompt:
                    errs.append('镜%d: 无提示词' % i)
                    continue
                # 参考图下载: 单张失败丢图不毙镜(纯文提示词仍可发布), 与画布
                # 「发起视频」单组全毙的口径不同 —— 批量场景要尽量多镜上车。
                # ⚠ 丢图会让**服务端拼的 @图片N 编号错位**(编号 = 服务端 images 顺序),
                #   所以这里按"实际下载到几张"把提示词里的 @图片N 重排(见 runner)。
                # 参考图上限: ai_h3 8 张, 豆包 9 张, 云端模型族按上游目录(10/10/50/30)
                lj_max = LJ_ENGINE_REF_IMG_MAX.get(eng, 9)
                img_list = list(s.get('images') or [])[:8 if is_h3 else lj_max]
                refs = []
                kept = []
                for j, u in enumerate(img_list):
                    u = str(u or '')
                    if not u:
                        continue
                    name = os.path.basename(u.split('?')[0]) or 'ref.jpg'
                    local = os.path.join(dl_dir, name)
                    if not os.path.isfile(local):
                        try:
                            resp = _rq.get(u, timeout=30)
                            resp.raise_for_status()
                            with open(local, 'wb') as f:
                                f.write(resp.content)
                        except Exception as e:  # noqa: BLE001
                            bridge_log('画布逐镜发布 镜%d 参考图下载失败(丢图继续): %s'
                                       % (i, e))
                            continue
                    refs.append(local)
                    kept.append(j + 1)
                if len(kept) < len([u for u in img_list if str(u or '').strip()]):
                    prompt = runner_mod.renumber_at_images(prompt, kept)
                    bridge_log('画布逐镜发布 镜%d 参考图丢了 %d 张, 提示词里的 @图片N 已重排'
                               % (i, len(img_list) - len(kept)))
                params = {'ratio': ratio_s, 'cv_role': 'batch_shot', 'cv_shot_no': i}
                if not is_h3 and not is_seed:
                    # 豆包链路清晰度档位非法值归一; H3/Seedance 按次计费无档位概念
                    params['resolution'] = quality.normalize(resolution)
                if is_seed:
                    params['duration'] = int(duration or 15)
                if refs:
                    params['ref_images'] = refs
                tid = self._queue.add_task(
                    ttype, prompt,
                    '' if (is_h3 or is_seed) else str(account_key or ''), params)
                done += 1
                bridge_log('画布逐镜发布 镜%d → 任务 #%d (%s, 参考图 %d 张)'
                           % (i, tid, LJ_ENGINE_NAME.get(eng, '豆包'), len(refs)))
            if not done:
                return {'ok': False, 'msg': '没有镜头入队成功: ' + '; '.join(errs[:3])}
            msg = '已逐镜入队 %d 镜, 队列串行生成' % done
            if errs:
                msg += '; %d 镜未入队: %s' % (len(errs), '; '.join(errs[:3]))
            bridge_log('画布逐镜批量发布完成: %s' % msg)
            return {'ok': True, 'msg': msg, 'data': {'queued': done, 'failed': len(errs)}}
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # 剧本分镜工作台(2026-11-18, 竞品协议适配): js_api 接口面
    # 作品/资产/分镜全部落本地 data.db(sb_projects/sb_assets/sb_shots), 纯编辑不设闸;
    # AI 生成走服务端 sb_generate(会员闸+按次扣费都在服务端), 逐镜视频复用现役
    # video 队列 —— 终态回写在 _on_task_finish 按 sb_role=shot_video 分流。
    # 与剧本模式同范式: 这里只做 会员闸+参数整形+异常转msg, 协议细节在
    # StoryboardStore(本地库)/服务端 StoryboardAi(提示词资产防解包)。
    # ═══════════════════════════════════════════════════════════════

    def _sb_gate(self) -> str:
        """AI 生成/发起视频的会员闸(与剧本模式 _script_gate 同口径)。"""
        return self._script_gate()

    # ── 剧集 CRUD(2026-12-11): 剧集库 → 剧集 → 集(每集 = 一个作品) ──
    def sb_series_list(self) -> dict:
        def run():
            return self._script_exec(lambda: {'list': self._sb.list_series()})
        return self._call(run)

    def sb_series_create(self, name: str, ratio: str = '', style: str = '') -> dict:
        """建剧集(2026-12-23 第三十二批): 客户在建剧时自己选画面比例/风格。

        剧集规格是整部剧唯一的规格来源 —— 每一集、每一镜都按它出片,
        跨集再不会出现 9:16 混 16:9 的情况。
        """
        def run():
            sid = self._sb.create_series(str(name or ''), ratio=str(ratio or ''),
                                         style=str(style or ''))
            sr = self._sb.get_series(sid)
            bridge_log('分镜剧集 #%d 已创建: %s · 比例 %s'
                       % (sid, str(name or '')[:30], sr.get('ratio') or ''))
            return {'ok': True, 'msg': '一部剧已创建', 'data': {
                'id': sid, 'ratio': sr.get('ratio') or '9:16',
                'style': sr.get('style') or ''}}
        return self._call(run)

    def sb_series_overview(self) -> dict:
        """剧集总览(2026-12-22 第二十三批): 一部剧的全貌(各集进度/资产/缺图)。"""
        def run():
            return {'ok': True, 'data': {'list': self._sb.series_overview()}}
        return self._call(run)

    def sb_series_spec_get(self, series_id) -> dict:
        """剧集规格 + 整剧一致性体检(2026-12-23 第三十二批)。

        客户在剧集工作台就能看到: 这部剧按什么规格出片、哪几集还没跟上。
        """
        def run():
            r = self._sb.series_spec(int(series_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '一部剧不存在'}
            return {'ok': True, 'msg': '', 'data': r}
        return self._call(run)

    def sb_series_spec_set(self, series_id, ratio: str = '', style: str = '',
                           resolution: str = '', duration: float = 0) -> dict:
        """改剧集规格(2026-12-23 第三十二批): 改完自动把整剧各集拉齐。

        ratio 空=不改; style 按传入值设置(空串=清空风格); resolution 空=用默认;
        duration 0=不改。
        """
        def run():
            sid = int(series_id or 0)
            kw = {}
            if str(ratio or '').strip():
                kw['ratio'] = str(ratio)
            kw['style'] = str(style or '')
            if str(resolution or '').strip():
                kw['resolution'] = str(resolution)
            if duration:
                kw['duration'] = float(duration)
            r = self._sb.update_series_spec(sid, **kw)
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '保存失败'}
            d = r.get('data') or {}
            n = int(d.get('episodes_changed') or 0)
            return {'ok': True,
                    'msg': ('整部剧规格已更新 · 已把 %d 集拉齐' % n) if n
                           else '整部剧规格已更新',
                    'data': d}
        return self._call(run)

    def sb_project_grids(self, project_id) -> dict:
        """某一集的宫格图列表(2026-12-22 第二十四批: 总览表加「宫格图」列)。"""
        def run():
            return {'ok': True,
                    'data': {'list': self._sb.project_grids(int(project_id or 0))}}
        return self._call(run)

    def sb_series_merge(self, series_id) -> dict:
        """整剧成片(2026-12-22 第二十五批): 各集分镜视频按集序拼成一条 mp4。

        纯本地 ffmpeg(和「一键成片」里的本地拼接同一条链路), 不经服务器、不耗算力。
        """
        def run():
            sid = int(series_id or 0)
            sr = self._sb.get_series(sid)
            if not sr:
                return {'ok': False, 'msg': '一部剧不存在'}
            info = self._sb.series_videos(sid)
            vids = []
            for ep in info.get('episodes') or []:
                vids.extend(ep.get('videos') or [])
            if len(vids) < 2:
                return {'ok': False,
                        'msg': '可拼接的视频不足 2 段(现在 %d 段), 先把各集的镜出片' % len(vids)}
            # 2026-12-23(第三十二批): 比例不一致拼起来会黑边 —— 先拦住并说清楚
            spec = self._sb.series_spec(sid) or {}
            mm = spec.get('mismatch') or []
            if mm:
                names = '、'.join([str(x.get('title') or '')[:12] for x in mm[:3]])
                return {'ok': False,
                        'msg': '有 %d 集的画面比例跟整部剧规格(%s)不一样(%s), '
                               '拼起来会出黑边; 请先在「① 一部剧总控台」的「整部剧规格」里统一'
                               % (len(mm), spec.get('ratio') or '', names)}
            # 第二十八批: 成片名带剧集名 + 「全集拼接版」+ 时间戳(竞品同款口径),
            # 客户在下载目录里一眼认得出是哪部剧的哪一版
            name = '%s_全集拼接版_%s' % (str(sr.get('name') or '整剧成片'),
                                       time.strftime('%Y%m%d_%H%M%S'))
            try:
                mr = self._merge.start(vids, name=name, mode='auto')
            except Exception as e:   # noqa: BLE001 拼接参数/ffmpeg 报错 → 可读提示
                return {'ok': False, 'msg': '拼接失败: %s' % e}
            return {'ok': True,
                    'msg': '已开始拼接整部剧(共 %d 段视频, %d 集)'
                           % (len(vids), info.get('ready_eps') or 0),
                    'data': {'id': (mr or {}).get('id'), 'segments': len(vids),
                             'episodes': info.get('ready_eps') or 0,
                             'missing_episodes': info.get('missing_eps') or 0}}
        return self._call(run)

    def sb_series_export_start(self, series_id) -> dict:
        """导出整剧交付包(第二十八批): 成片 + 镜头信息 + 资产图 + 剧本 打一个 zip。

        纯本地打包, 不耗算力、不经服务器; 后台线程跑, 用状态接口轮询。
        """
        def run():
            sid = int(series_id or 0)
            if not self._sb.get_series(sid):
                return {'ok': False, 'msg': '一部剧不存在'}
            return self._series_export.start(sid, paths.downloads_dir())
        return self._call(run)

    def sb_series_export_status(self, series_id) -> dict:
        """整剧交付包导出的进度/结果(客户端退出后也能回来看)。"""
        def run():
            return self._series_export.status(int(series_id or 0))
        return self._call(run)

    def sb_series_from_script(self, script_id, series_name: str = '',
                              profile_id: int = 0, ratio: str = '') -> dict:
        """把一个剧本整本变成一部剧(剧集 + 每集一个分镜作品)。

        竞品没有这一步 —— 只能一集一集「转分镜」, 客户做 12 集短剧要点 12 次;
        这里一次建好: 剧集 + N 集作品, 每集带剧本正文和角色卡定妆照, 接着到
        剧集工作台点「一键跑完整部剧」, 就从剧本一路走到整剧成片。
        """
        def run():
            sid = int(script_id or 0)
            if not sid:
                return {'ok': False, 'msg': '请先选一个剧本'}
            detail = self._script.detail(sid)
            if not isinstance(detail, dict):
                return {'ok': False, 'msg': '剧本读取失败'}
            sc = detail.get('script') or {}
            eps = detail.get('episodes') or []
            if not eps:
                return {'ok': False, 'msg': '这个剧本还没有集 · 先在剧本页写好每一集'}
            name = str(series_name or '').strip() or (str(sc.get('title') or '剧本') + ' · 第一季')
            style = str(sc.get('style') or '').strip()
            # 2026-12-23(第三十二批): 画面比例由客户定 —— 转剧弹窗里选的优先,
            # 没选就继承剧本页早就选好的比例(剧本模式本来就有比例选项),
            # 最后才回落 9:16。这里不再是写死的 9:16。
            gen = detail.get('gen') or (detail.get('options') or {}).get('gen') or {}
            ratio_s = str(ratio or '').strip() or str(gen.get('ratio') or '').strip()
            core = self._sb.create_series_from_episodes(
                name, eps, style, sid, int(profile_id or 0), ratio=ratio_s)
            if not core.get('ok'):
                return {'ok': False, 'msg': core.get('msg') or '建剧失败'}
            data = core.get('data') or {}
            series_id = int(data.get('series_id') or 0)
            pids = list(data.get('projects') or [])
            roles = 0
            for pid in pids:
                imported = self._sb_import_script_chars(pid, sid)
                roles += int(imported.get('roles') or 0)
            data['roles'] = roles
            spec = self._sb.get_series(series_id) or {}
            data['ratio'] = str(spec.get('ratio') or '9:16')
            bridge_log('剧本 #%d 整本转剧: 剧集 #%d · %d 集 · 角色 %d · 比例 %s'
                       % (sid, series_id, len(pids), roles, data['ratio']))
            return {'ok': True,
                    'msg': '已把《%s》建成一部剧: 《%s》· %d 集 · 画面比例 %s'
                           % (sc.get('title') or '剧本', name, len(pids), data['ratio']),
                    'data': data}
        return self._call(run)

    def sb_import_shots_text(self, project_id, text, mode: str = 'replace') -> dict:
        """导入分镜正文(txt)成逐镜分镜(第二十九批)。

        客户自带一份写好的分镜脚本 → 拆段 → 落成分镜表, 后面照常出片。
        已经出过片的镜不会被覆盖(覆盖会把成片弄丢)。
        """
        def run():
            r = self._sb.import_shots_from_text(int(project_id or 0),
                                                str(text or ''),
                                                str(mode or 'replace'))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '导入失败'}
            return r
        return self._call(run)

    def sb_shots_to_text(self, project_id) -> dict:
        """当前分镜导出成分镜正文(全篇编辑用; 与导入同一套格式)。"""
        def run():
            return self._script_exec(
                lambda: {'text': self._sb.shots_to_text(int(project_id or 0))})
        return self._call(run)

    def sb_series_orch_start(self, series_id, engine: str = 'doubao',
                             account_key: str = '', auto_jy: bool = True,
                             auto_merge: bool = True, gen_assets: bool = True,
                             resolution: str = '', duration: int = 15,
                             run_ai: bool = True, merge_series: bool = True) -> dict:
        """一键跑完整部剧(2026-12-22 第二十六批): 按集依次跑完整链路, 跑完拼整剧。

        竞品同款「一键全流程」, 但按整部剧的粒度走: 每一集都跑
        AI分镜 → 资产概念图 → 逐镜视频 → 导出剪映+单集拼接, 跑完再下一集。
        """
        def run():
            return self._series_orch.start(
                int(series_id or 0), engine=str(engine or 'doubao'),
                account_key=str(account_key or ''), auto_jy=bool(auto_jy),
                auto_merge=bool(auto_merge), gen_assets=bool(gen_assets),
                resolution=str(resolution or ''), duration=int(duration or 15),
                run_ai=bool(run_ai), merge_series=bool(merge_series))
        return self._call(run)

    def sb_series_orch_status(self, series_id) -> dict:
        """整部剧一键全流程的进度(第几集 / 什么阶段 / 每集状态)。"""
        def run():
            return self._series_orch.status(int(series_id or 0))
        return self._call(run)

    def sb_series_orch_cancel(self, series_id) -> dict:
        """停止整部剧一键全流程(正在跑的那一集跑完即止)。"""
        def run():
            return self._series_orch.cancel(int(series_id or 0))
        return self._call(run)

    def sb_series_rename(self, series_id, name: str) -> dict:
        def run():
            r = self._sb.rename_series(int(series_id or 0), str(name or ''))
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def sb_series_delete(self, series_id) -> dict:
        def run():
            r = self._sb.delete_series(int(series_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '删除失败'}
            return {'ok': True, 'msg': '一部剧已删除, %d 个作品移回「未归组」' % r.get('released', 0)}
        return self._call(run)

    # ── 通用文本文件读写(2026-12-11: 提示词方案导入导出用) ──
    def save_text_file(self, file_name: str, content: str) -> dict:
        """存一个文本文件到用户选的路径(方案导出)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            fn = str(file_name or 'export.txt').replace('/', '_').replace('\\', '_')
            try:
                res = self._window.create_file_dialog(
                    webview.SAVE_DIALOG, save_filename=fn,
                    file_types=('JSON 文件 (*.json)', '文本文件 (*.txt)'))
            except Exception as e:  # noqa: BLE001 取消按空处理
                bridge_log('文本导出对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p:
                return {'ok': True, 'msg': '已取消', 'data': {'path': ''}}
            try:
                with open(p, 'w', encoding='utf-8') as f:
                    f.write(str(content or ''))
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '写入失败: %s' % str(e)[:80]}
            return {'ok': True, 'msg': '已导出', 'data': {'path': p}}
        return self._call(run)

    def pick_text_file(self) -> dict:
        """读一个文本文件(方案导入)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False,
                    file_types=('JSON 文件 (*.json)', '文本文件 (*.txt)'))
            except Exception as e:  # noqa: BLE001 取消按空处理
                bridge_log('文本导入对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择文件', 'data': {'path': '', 'text': ''}}
            try:
                with open(p, 'r', encoding='utf-8') as f:
                    txt = f.read()
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '读取失败: %s' % str(e)[:80]}
            return {'ok': True, 'msg': '已读取', 'data': {'path': p, 'text': txt}}
        return self._call(run)

    def sb_reverse_from_video(self, video_file: str, duration: float = 0,
                              project_id: int = 0) -> dict:
        """视频反推剧本(2026-12-11): 看片拆解出的关键帧描述 → 落成分镜表。

        复用现役「爆品复刻」拆解链路(remake/analyze, 服务端 Qwen 看片, 失败自动退款),
        不新造一条计费通道:
          ① 上传视频 → ② AI 拆镜(带每帧描述) → ③ 关键帧抽帧落本机
          → ④ 每帧成一镜(描述=画面, 时长按帧间隔均分) → ⑤ 写进作品分镜表
        project_id=0 时新建一个作品。
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_ok()
            if deny:
                return {'ok': False, 'msg': deny}
            src = str(video_file or '')
            if not os.path.isfile(src):
                return {'ok': False, 'msg': '视频文件不存在'}
            # ① 上传(拆解接口按上传后的文件走)
            up = self.remake_upload_video(src)
            if not up.get('ok'):
                return {'ok': False, 'msg': up.get('msg') or '视频上传失败'}
            up_data = up.get('data') or {}
            dur = float(duration or up_data.get('duration') or 0)
            # ② AI 拆镜 —— 注意传的是**服务端文件句柄**(上传接口返回的 file),
            #    不是本地路径(服务端按句柄取已上传的文件)。传本地路径会 404。
            handle = str(up_data.get('file') or '')
            if not handle:
                return {'ok': False, 'msg': '上传没拿到文件句柄, 无法拆解'}
            an = self._rkx_analyze_core(handle, dur)
            stamps = an.get('timestamps') or []
            if not stamps:
                return {'ok': False, 'msg': '没能从视频里拆出镜头, 试试更清晰的素材'}
            # ③ 建作品
            pid = int(project_id or 0)
            if not pid:
                base = os.path.splitext(os.path.basename(src))[0]
                pid = self._sb.create_project('反推剧本 · ' + base[:40], '',
                                              '', '9:16', False, 0, 'reverse')
            else:
                self._sb.clear_shots(pid)
            # ④ 逐帧成一镜
            rows = []
            for i, t in enumerate(stamps):
                ts = float(t.get('ts') or 0)
                desc = str(t.get('desc') or '').strip()
                if not desc:
                    continue
                # 时长按帧间隔均分, 夹在 4~15 秒
                nxt = None
                for t2 in stamps[i + 1:]:
                    if float(t2.get('ts') or 0) > ts:
                        nxt = float(t2.get('ts') or 0)
                        break
                gap = (nxt - ts) if nxt else 8.0
                dur_s = max(4.0, min(15.0, round(gap if gap > 0 else 8.0, 1)))
                rows.append({'shot_no': 'S%d' % (len(rows) + 1), 'size': '中景',
                             'duration': dur_s, 'camera': '固定',
                             'description': desc, 'visual_prompt': '',
                             'dialogue': ''})
            if not rows:
                return {'ok': False, 'msg': '拆解结果里没有可用的镜头描述'}
            for r in rows:
                self._sb.add_shot(pid, r)
            prompt_ai = str(an.get('prompt_ai') or '')
            if prompt_ai:
                self._sb.update_project(pid, script_text=prompt_ai[:10000])
            bridge_log('视频反推剧本: %s → 作品 #%d, %d 镜' % (os.path.basename(src), pid, len(rows)))
            self._push('sb_event', {'event': 'reverse_done', 'project_id': pid,
                                    'shots': len(rows)})
            return {'ok': True, 'msg': '已反推出 %d 镜' % len(rows),
                    'data': {'project_id': pid, 'shots': len(rows),
                             'prompt_ai': prompt_ai[:2000]}}
        return self._call(run)

    def sb_grid_compose(self, project_id) -> dict:
        """四宫格分镜图: 把已出的首帧图按 4 张一组拼成 2x2 宫格(纯本地, 不耗算力)。"""
        def run():
            pid = int(project_id or 0)
            r = self._sb.compose_grids(pid, storyboard_store_mod.locate_ffmpeg())
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '合成失败'}
            return {'ok': True, 'msg': r.get('msg') or '已合成', 'data': {'grids': r.get('grids') or []}}
        return self._call(run)

    # ── 提示词方案(2026-12-11): 一套方案 = 多个 slot, 换题材整套换 ──
    def sb_prompt_profiles(self) -> dict:
        def run():
            return self._script_exec(
                lambda: {'list': self._sb.list_prompt_profiles(),
                         'groups': self._sb.prompt_profile_groups(),
                         'slots': [{'key': k, 'label': lb, 'desc': ds}
                                   for k, lb, ds in storyboard_store_mod.PROMPT_SLOTS],
                         'common': [{'id': cid, 'name': (v or {}).get('name') or cid,
                                     'slots': (v or {}).get('slots') or {}}
                                    for cid, v in
                                    (storyboard_store_mod.PROMPT_COMMON_LIB or {}).items()]})
        return self._call(run)

    def sb_prompt_profile_create(self, name: str, slots=None) -> dict:
        def run():
            pid = self._sb.create_prompt_profile(str(name or ''), slots or {})
            bridge_log('提示词方案 #%d 已创建: %s' % (pid, str(name or '')[:24]))
            return {'ok': True, 'msg': '方案已创建', 'data': {'id': pid}}
        return self._call(run)

    def sb_prompt_profile_save(self, profile_id, name=None, slots=None) -> dict:
        def run():
            self._sb.save_prompt_profile(int(profile_id or 0), name, slots or None)
            return {'ok': True, 'msg': '方案已保存'}
        return self._call(run)

    def sb_prompt_profile_delete(self, profile_id) -> dict:
        def run():
            r = self._sb.delete_prompt_profile(int(profile_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '删除失败'}
            return {'ok': True, 'msg': '方案已删除'}
        return self._call(run)

    def sb_prompt_profile_apply(self, profile_id, project_id) -> dict:
        def run():
            r = self._sb.apply_prompt_profile(int(project_id or 0),
                                              int(profile_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '应用失败'}
            return r
        return self._call(run)

    def sb_prompt_profile_copy(self, profile_id, name=None) -> dict:
        """内置题材不可改 → 复制一份成「我的方案」再改(竞品同名机制)。"""
        def run():
            r = self._sb.copy_prompt_profile(int(profile_id or 0), name)
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '复制失败'}
            bridge_log('提示词方案 #%d 已复制为我的方案' % int(profile_id or 0))
            return r
        return self._call(run)

    def sb_prompt_profile_apply_series(self, series_id, profile_id) -> dict:
        """整部剧套同一套题材 —— 一部剧风格统一的关键一步。"""
        def run():
            r = self._sb.apply_prompt_profile_series(int(series_id or 0),
                                                      int(profile_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '套用失败'}
            bridge_log('剧集 #%d 整剧套用方案 #%d: %s'
                       % (int(series_id or 0), int(profile_id or 0),
                          r.get('msg') or ''))
            return r
        return self._call(run)

    # ── 资产形态变体(2026-12-11): 角色在连续剧里换装, 每段镜用不同形象 ──
    def sb_asset_variants(self, asset_id) -> dict:
        def run():
            return self._script_exec(
                lambda: {'list': self._sb.list_variants(int(asset_id or 0))})
        return self._call(run)

    def sb_add_variant(self, asset_id, name: str, shot_from=0, shot_to=0,
                       visual_prompt: str = '', image_path: str = '',
                       identity_ref: str = '') -> dict:
        def run():
            vid = self._sb.add_variant(int(asset_id or 0), str(name or ''),
                                       int(shot_from or 0), int(shot_to or 0),
                                       str(visual_prompt or ''), str(image_path or ''),
                                       str(identity_ref or ''))
            bridge_log('资产形态 #%d 已创建: %s' % (vid, str(name or '')[:20]))
            return {'ok': True, 'msg': '形态已创建', 'data': {'id': vid}}
        return self._call(run)

    def sb_update_variant(self, variant_id, name=None, shot_from=None,
                          shot_to=None, visual_prompt=None,
                          image_path=None, identity_ref=None) -> dict:
        def run():
            kw = {}
            if name is not None:
                kw['name'] = str(name)
            if shot_from is not None:
                kw['shot_from'] = int(shot_from or 0)
            if shot_to is not None:
                kw['shot_to'] = int(shot_to or 0)
            if visual_prompt is not None:
                kw['visual_prompt'] = str(visual_prompt)
            if image_path is not None:
                kw['image_path'] = str(image_path)
            if identity_ref is not None:
                kw['identity_ref'] = str(identity_ref)
            self._sb.update_variant(int(variant_id or 0), **kw)
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def sb_delete_variant(self, variant_id) -> dict:
        def run():
            self._sb.delete_variant(int(variant_id or 0))
            return {'ok': True, 'msg': '形态已删除'}
        return self._call(run)

    def sb_gen_variant_image(self, variant_id) -> dict:
        """给形态出基准图(按张扣算力, 不占豆包账号)。

        锁身份: identity_ref 指向的图(通常形态1的基准图)作为参考图发给生图模型,
        保证形态2的脸还是同一个人的脸。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            var = self._sb.get_variant(int(variant_id or 0))
            if not var:
                return {'ok': False, 'msg': '形态不存在'}
            if int(var.get('img_task_id') or 0):
                return {'ok': False, 'msg': '该形态基准图正在生成中, 请稍候'}
            if str(var.get('image_path') or '').strip():
                return {'ok': True, 'msg': '该形态已有基准图'}
            if not (var.get('visual_prompt') or '').strip():
                return {'ok': False, 'msg': '请先填写该形态的外貌描述, 再生成基准图'}
            asset = self._sb.get_asset(int(var.get('asset_id') or 0)) or {}
            pid = int(asset.get('project_id') or 0)
            proj = self._sb.get_project(pid) or {}
            params = {'ratio': '1:1',
                      'dest_dir': self._sb.project_dir(paths.downloads_dir(), pid),
                      'sb_role': 'variant_image', 'sb_variant_id': int(var['id']),
                      'sb_project_id': pid}
            idref = str(var.get('identity_ref') or '')
            if idref and os.path.isfile(idref):
                params['ref_images'] = [idref]
            try:
                tid = self._queue.add_task(
                    'ai_image', self._variant_img_prompt(proj, asset, var), '', params)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '入队失败: %s' % str(e)[:80]}
            self._sb.mark_variant_img_queued(int(var['id']), tid)
            bridge_log('形态 %s 基准图 → 任务 #%d' % (var.get('name'), tid))
            self._push('sb_event', {'event': 'variant_image_queued',
                                    'variant_id': int(var['id']),
                                    'project_id': pid, 'count': 1})
            return {'ok': True, 'msg': '形态基准图任务 #%d 已加入队列' % tid,
                    'data': {'task_id': tid}}
        return self._call(run)

    @staticmethod
    def _variant_img_prompt(proj: dict, asset: dict, var: dict) -> str:
        """形态 → 基准图提示词(角色名 + 形态名 + 该形态外貌 + 作品风格)。"""
        base = str(var.get('visual_prompt') or '').strip()
        if not base:
            base = str(asset.get('visual_prompt') or asset.get('description') or '').strip()
        role = str(asset.get('name') or '').strip()
        vname = str(var.get('name') or '').strip()
        prefix = '角色形态基准图: ' if asset.get('kind') == 'role' else '道具形态基准图: '
        p = prefix
        if role:
            p += role + (' · ' + vname if vname else '') + ': '
        p += base
        style = str(proj.get('style') or '').strip()
        if style and style not in p:
            p += '。画面风格: ' + style
        return p.strip()[:3000]

    # ══════════ 短剧二创引擎(2026-12-11) ══════════
    # 把一整部短剧的 N 集原片自动挑高光段拼成片, 再套二创滤镜出多个版本(矩阵去重)。
    # 长任务(静音检测/切片/转码)跑后台线程, 进度经 drama_event 推送 + drama_status 轮询兜底。
    _drama_lock = threading.RLock()
    _drama_job = {'id': 0, 'running': False, 'cancel': False, 'stage': '',
                  'stage_cn': '', 'cur': 0, 'total': 0, 'pct': 0,
                  'items': [], 'silences': {}, 'recap': None, 'spans': [],
                  'results': [], 'error': '', 'out_dir': '', 'src': ''}

    def log_client_error(self, message: str) -> dict:
        """前端未捕获异常落本机日志(诊断包能带走)。2026-12-11。"""
        def run():
            txt = str(message or '')[:500]
            if not txt:
                return {'ok': True}
            bridge_log('前端异常: %s' % txt, level='error')
            return {'ok': True}
        return self._call(run)

    def select_directory(self) -> dict:
        """选一个文件夹(短剧二创素材/输出目录用)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
            except Exception as e:  # noqa: BLE001 取消按空处理
                bridge_log('目录选择对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p:
                return {'ok': True, 'msg': '已取消', 'data': {'path': ''}}
            return {'ok': True, 'msg': '已选择', 'data': {'path': p}}
        return self._call(run)

    def drama_tools_ok(self) -> dict:
        # 注意: 不能走 _script_exec —— 它会把返回 dict 里的 'ok' 键 pop 掉,
        # 而 tools_ok() 自己的 ok 字段就是"组件是否就绪", 被吃掉页面永远显示"组件缺失"。
        def run():
            r = drama_engine.tools_ok()
            return {'ok': True, 'data': r}
        return self._call(run)

    def drama_scan(self, src: str) -> dict:
        """扫素材目录(解析集号 + ffprobe)。"""
        def run():
            ffprobe = drama_engine.locate('ffprobe')
            r = drama_engine.scan_episodes(str(src or ''), ffprobe)
            return {'ok': bool(r.get('ok')), 'msg': r.get('msg') or '',
                    'data': {'items': r.get('items') or [],
                             'warnings': r.get('warnings') or [],
                             'total_sec': r.get('total_sec') or 0}}
        return self._call(run)

    def drama_analyze(self, src: str) -> dict:
        """分析素材: 逐集静音检测 + 片头回顾检测(后台线程, 进度推送)。

        结果缓存到 _drama_job, 之后 drama_start 直接用, 不用重复分析。
        """
        def run():
            with self._drama_lock:
                if self._drama_job.get('running'):
                    return {'ok': False, 'msg': '已有二创任务在跑, 等它完成'}
                self._drama_job.update({
                    'id': int(time.time()), 'running': True, 'cancel': False,
                    'stage': 'analyze', 'stage_cn': '分析素材中', 'cur': 0, 'total': 0,
                    'pct': 0, 'items': [], 'silences': {}, 'recap': None, 'spans': [],
                    'results': [], 'error': '', 'src': str(src or '')})
                job_id = self._drama_job['id']
            threading.Thread(target=self._drama_analyze_thread,
                             args=(job_id, str(src or '')),
                             daemon=True, name='drama-analyze').start()
            return {'ok': True, 'msg': '已开始分析', 'data': {'job_id': job_id}}
        return self._call(run)

    def _drama_analyze_thread(self, job_id: int, src: str) -> None:
        try:
            ffmpeg = drama_engine.locate('ffmpeg')
            ffprobe = drama_engine.locate('ffprobe')
            if not ffmpeg or not ffprobe:
                self._drama_fail('缺少 ffmpeg 组件, 无法分析素材')
                return
            scan = drama_engine.scan_episodes(src, ffprobe)
            if not scan.get('ok'):
                self._drama_fail(scan.get('msg') or '素材扫描失败')
                return
            items = scan.get('items') or []
            with self._drama_lock:
                self._drama_job['items'] = items
                self._drama_job['total'] = len(items)
            sil = {}
            for n, it in enumerate(items, 1):
                if self._drama_canceled(job_id):
                    return
                self._drama_progress('analyze', '检测第 %d/%d 集静音' % (n, len(items)),
                                     n, len(items))
                sil[it['idx']] = drama_engine.detect_silence(ffmpeg, it['path'])
            self._drama_progress('analyze', '检测片头回顾', len(items), len(items))
            recap = drama_engine.detect_all_recaps(ffmpeg, items)
            with self._drama_lock:
                if self._drama_job.get('id') != job_id:
                    return
                self._drama_job['silences'] = sil
                self._drama_job['recap'] = recap
                self._drama_job['running'] = False
                self._drama_job['stage'] = 'analyzed'
                self._drama_job['stage_cn'] = '分析完成'
                self._drama_job['pct'] = 100
            self._push('drama_event', {'event': 'analyzed', 'job_id': job_id,
                                       'episodes': len(items),
                                       'recap_verdict': recap.get('verdict'),
                                       'recap_trim': recap.get('mode_trim')})
        except Exception as e:  # noqa: BLE001 后台线程绝不让桥层炸
            self._drama_fail('分析异常: %s' % str(e)[:120])

    def _drama_canceled(self, job_id: int) -> bool:
        with self._drama_lock:
            return bool(self._drama_job.get('cancel')) or self._drama_job.get('id') != job_id

    def _drama_progress(self, stage: str, msg: str, cur: int = 0, total: int = 0) -> None:
        with self._drama_lock:
            if self._drama_job.get('running'):
                self._drama_job['stage'] = stage
                self._drama_job['cur'] = cur
                self._drama_job['total'] = total
                self._drama_job['pct'] = int(cur * 100 / total) if total else 0
            job_id = self._drama_job.get('id')
        self._push('drama_event', {'event': 'progress', 'job_id': job_id,
                                   'stage': stage, 'msg': msg,
                                   'cur': cur, 'total': total})

    def _drama_fail(self, msg: str) -> None:
        with self._drama_lock:
            self._drama_job['running'] = False
            self._drama_job['stage'] = 'failed'
            self._drama_job['stage_cn'] = '失败'
            self._drama_job['error'] = str(msg)[:300]
            job_id = self._drama_job.get('id')
        self._push('drama_event', {'event': 'failed', 'job_id': job_id, 'msg': str(msg)[:300]})

    def drama_status(self) -> dict:
        def run():
            with self._drama_lock:
                j = dict(self._drama_job)
            # 只回前端要用的字段: items(整部剧的分集表)/silences(每集静音区间)/
            # spans 全量回传的话, 30 集一部剧每次轮询要传几百 KB, UI 线程直接卡住。
            return {'ok': True, 'data': {
                'stage': j.get('stage') or '',
                'stage_cn': j.get('stage_cn') or '',
                'pct': j.get('pct') or 0,
                'cur': j.get('cur') or 0,
                'total': j.get('total') or 0,
                'running': bool(j.get('running')),
                'error': j.get('error') or '',
                'recap': j.get('recap') or None,
                'results': j.get('results') or [],
                'episodes': len(j.get('items') or []),
            }}
        return self._call(run)

    def drama_cancel(self) -> dict:
        with self._drama_lock:
            if not self._drama_job.get('running'):
                return {'ok': False, 'msg': '当前没有进行中的二创任务'}
            self._drama_job['cancel'] = True
            # 2026-12-11: 取消必须落终态。工作线程看到 cancel 会直接 return,
            # 不落终态的话 running 永远 True → 后续每次启动都被"已有任务在跑"挡掉,
            # 页面彻底卡死, 前端还会无限轮询。
            self._drama_job['running'] = False
            self._drama_job['stage'] = 'canceled'
            self._drama_job['stage_cn'] = '已停止'
            self._drama_job['pct'] = 0
            job_id = self._drama_job.get('id')
        self._push('drama_event', {'event': 'canceled', 'job_id': job_id,
                                   'msg': '已停止'})
        return {'ok': True, 'msg': '已停止'}

    def drama_start(self, src: str, out_dir: str, count: int = 3,
                    min_sec: int = 60, max_sec: int = 300,
                    opts: dict = None, use_asr: bool = False) -> dict:
        """选段 → 切片 → 二创版(后台线程)。"""
        def run():
            with self._drama_lock:
                j = dict(self._drama_job)
                if j.get('running'):
                    return {'ok': False, 'msg': '已有二创任务在跑, 等它完成'}
                if not j.get('items'):
                    return {'ok': False, 'msg': '请先「分析素材」'}
                self._drama_job.update({'running': True, 'cancel': False,
                                        'stage': 'run', 'stage_cn': '选段中',
                                        'cur': 0, 'total': 0, 'pct': 0,
                                        'results': [], 'error': '',
                                        'out_dir': str(out_dir or '')})
                job_id = self._drama_job['id']
            threading.Thread(target=self._drama_run_thread,
                             args=(job_id, dict(opts or {}), int(count or 3),
                                   int(min_sec or 60), int(max_sec or 300),
                                   bool(use_asr)),
                             daemon=True, name='drama-run').start()
            return {'ok': True, 'msg': '已开始', 'data': {'job_id': job_id}}
        return self._call(run)

    def _drama_run_thread(self, job_id: int, opts: dict, count: int,
                          min_sec: int, max_sec: int, use_asr: bool) -> None:
        try:
            ffmpeg = drama_engine.locate('ffmpeg')
            ffprobe = drama_engine.locate('ffprobe')
            if not ffmpeg or not ffprobe:
                self._drama_fail('缺少 ffmpeg 组件')
                return
            with self._drama_lock:
                items = list(self._drama_job.get('items') or [])
                silences = dict(self._drama_job.get('silences') or {})
                recap = self._drama_job.get('recap') or {}
                out_dir = self._drama_job.get('out_dir') or ''
            if not items:
                self._drama_fail('没有素材')
                return
            segs_map = {}
            if use_asr:
                self._drama_progress('asr', '语音转写中', 0, len(items))
                try:
                    from . import whisper_asr
                    # 2026-12-11: whisper 二进制改成按需下载(不再随安装包分发),
                    # 新装机器 locate_cli() 必然是空 → 原来整段被静默跳过,
                    # 用户勾了「台词识别」却什么也没发生。这里现下组件。
                    cli = whisper_asr.locate_cli()
                    if not cli:
                        self._drama_progress('asr', '下载语音识别组件…', 0, len(items))
                        cli = whisper_asr.ensure_binary()
                    model = whisper_asr.model_path()
                    if model and not os.path.isfile(model):
                        self._drama_progress('asr', '下载识别模型…', 0, len(items))
                        model = whisper_asr.download_model()
                except Exception as e:  # noqa: BLE001
                    bridge_log('二创台词识别组件准备失败: %s' % e)
                    cli, model = '', ''
                if cli and model and os.path.isfile(model):
                    work = os.path.join(paths.downloads_dir(), 'drama')
                    os.makedirs(work, exist_ok=True)
                    for n, it in enumerate(items, 1):
                        if self._drama_canceled(job_id):
                            return
                        self._drama_progress('asr', '转写第 %d/%d 集' % (n, len(items)),
                                             n, len(items))
                        wav = os.path.join(work, 'ep%d.wav' % it['idx'])
                        base = os.path.join(work, 'ep%d' % it['idx'])
                        try:
                            whisper_asr.extract_audio(ffmpeg, it['path'], wav)
                            res = whisper_asr.transcribe(cli, model, wav, base)
                            srt = (res or {}).get('srt') or ''
                            if srt and os.path.isfile(srt):
                                segs_map[it['idx']] = drama_engine.parse_srt(srt)
                        except Exception:  # noqa: BLE001 单集失败不拦其余
                            pass
            self._drama_progress('score', '挑选高光段', 0, 1)
            spans = drama_engine.score_spans(items, silences, count=count,
                                             min_sec=min_sec, max_sec=max_sec,
                                             segments_map=segs_map)
            spans = drama_engine.snap_spans(spans, items, silences)
            if not spans:
                self._drama_fail('没能选出高光段, 试试放宽单条时长范围')
                return
            trim = float(recap.get('mode_trim') or 0) if recap.get('verdict') == 'uniform' else 0.0
            results = []
            out_root = out_dir or os.path.join(paths.downloads_dir(), 'drama', 'out')
            work = os.path.join(paths.downloads_dir(), 'drama', 'work')
            for n, sp in enumerate(spans, 1):
                if self._drama_canceled(job_id):
                    return
                self._drama_progress('cut', '切第 %d/%d 段' % (n, len(spans)),
                                     n, len(spans))
                cut = drama_engine.cut_span(ffmpeg, ffprobe, sp, items,
                                            out_root, work, recap_trim=trim)
                if not cut.get('ok'):
                    results.append({'no': n, 'ok': False, 'msg': cut.get('msg') or ''})
                    continue
                row = {'no': n, 'ok': True, 'out': cut.get('out'),
                       'seconds': cut.get('seconds'), 'mode': cut.get('mode'),
                       'start_ep': sp.get('start_ep'), 'start_sec': sp.get('start_sec'),
                       'end_ep': sp.get('end_ep'), 'end_sec': sp.get('end_sec'),
                       'total_sec': sp.get('total'), 'score': sp.get('score')}
                if opts.get('no_remix'):
                    row['remix'] = ''
                else:
                    self._drama_progress('remix', '二创第 %d/%d 条' % (n, len(spans)),
                                         n, len(spans))
                    probe = drama_engine.probe_video(ffprobe, cut['out'])
                    has_audio = drama_engine.has_audio_stream(ffprobe, cut['out'])
                    ow, oh = drama_engine.target_size(probe, opts)
                    rim = os.path.join(out_root, '成片_%02d_二创版.mp4' % n)
                    rx = drama_engine.remix_clip(ffmpeg, cut['out'], rim, opts,
                                                ow, oh, has_audio=has_audio)
                    row['remix'] = rim if rx.get('ok') else ''
                    row['remix_err'] = '' if rx.get('ok') else (rx.get('msg') or '')
                results.append(row)
            with self._drama_lock:
                if self._drama_job.get('id') != job_id:
                    return
                self._drama_job['results'] = results
                self._drama_job['spans'] = spans
                self._drama_job['running'] = False
                self._drama_job['stage'] = 'done'
                self._drama_job['stage_cn'] = '完成'
                self._drama_job['pct'] = 100
            self._push('drama_event', {'event': 'done', 'job_id': job_id,
                                       'results': results, 'out_dir': out_root})
        except Exception as e:  # noqa: BLE001
            self._drama_fail('二创异常: %s' % str(e)[:200])

    def drama_fission_plan(self, file_path: str, cut_min: float, cut_max: float,
                           count: int) -> dict:
        """裂变规划: 尾部去掉互不重复的秒数。"""
        def run():
            ffprobe = drama_engine.locate('ffprobe')
            if not ffprobe:
                return {'ok': False, 'msg': '缺少 ffprobe'}
            try:
                info = drama_engine.probe_video(ffprobe, str(file_path or ''))
            except drama_engine.DramaError as e:
                return {'ok': False, 'msg': str(e)}
            r = drama_engine.fission_variants(info.get('dur') or 0,
                                               float(cut_min or 0), float(cut_max or 0),
                                               int(count or 0))
            return {'ok': bool(r.get('ok')), 'msg': r.get('msg') or '',
                    'data': {'cuts': r.get('cuts') or [], 'dur': info.get('dur'),
                             'w': info.get('w'), 'h': info.get('h')}}
        return self._call(run)

    def drama_fission_run(self, file_path: str, cut_min: float, cut_max: float,
                          count: int, out_dir: str = '') -> dict:
        """真出片: 按尾部去重秒数切出 N 条(本机 ffmpeg, 同步跑, 逐条回报)。"""
        def run():
            ffmpeg = drama_engine.locate('ffmpeg')
            ffprobe = drama_engine.locate('ffprobe')
            if not ffmpeg or not ffprobe:
                return {'ok': False, 'msg': '缺少 ffmpeg 组件'}
            src = str(file_path or '')
            if not os.path.isfile(src):
                return {'ok': False, 'msg': '源文件不存在'}
            info = drama_engine.probe_video(ffprobe, src)
            plan = drama_engine.fission_variants(info.get('dur') or 0,
                                                 float(cut_min or 0),
                                                 float(cut_max or 0), int(count or 0))
            if not plan.get('ok'):
                return {'ok': False, 'msg': plan.get('msg') or '无法裂变'}
            root = out_dir or os.path.join(os.path.dirname(src),
                                           os.path.splitext(os.path.basename(src))[0] + '_裂变')
            os.makedirs(root, exist_ok=True)
            base = os.path.splitext(os.path.basename(src))[0]
            made = []
            for n, cut in enumerate(plan.get('cuts') or [], 1):
                out = os.path.join(root, '%s_cut%.1fs.mp4' % (base, cut))
                keep = max(1.0, (info.get('dur') or 0) - cut)
                args = [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', '-nostdin',
                        '-i', src, '-t', '%.3f' % keep, '-c:v', 'libx264',
                        '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', out]
                rc, _o, err = drama_engine._run(args, timeout=1800)
                if rc != 0:
                    continue
                made.append({'cut': cut, 'out': out,
                             'seconds': drama_engine._probe_duration(ffprobe, out)})
            return {'ok': bool(made), 'msg': '裂变完成, 共 %d 条' % len(made),
                    'data': {'items': made, 'out_dir': root}}
        return self._call(run)

    def drama_open_folder(self, path: str) -> dict:
        def run():
            p = str(path or '')
            if not p:
                return {'ok': False, 'msg': '路径为空'}
            try:
                if os.name == 'nt':
                    os.startfile(p)  # noqa: S606
                elif sys.platform == 'darwin':
                    subprocess.Popen(['open', p])
                else:
                    subprocess.Popen(['xdg-open', p])
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '打开失败: %s' % str(e)[:80]}
            return {'ok': True}
        return self._call(run)

    # ── 作品 CRUD ──
    def sb_projects(self, source: str = '', limit: int = 0,
                    series_id: int = -1) -> dict:
        def run():
            # source='manga' → 只拉漫剧入口创建的作品(短剧/漫剧页作品列表);
            # limit>0 → 覆盖默认 50(素材库收藏弹窗要全量作品);
            # series_id>=0 → 只拉某个剧集下的作品(工作台集切换用)
            lim = int(limit) if int(limit or 0) > 0 else 50
            return self._script_exec(
                lambda: {'list': self._sb.list_projects(
                    limit=lim, source=str(source or ''),
                    series_id=int(series_id if series_id is not None else -1))})
        return self._call(run)

    def sb_project_detail(self, project_id) -> dict:
        def run():
            def _d():
                pid = int(project_id or 0)
                proj = self._sb.get_project(pid)
                if not proj:
                    raise ValueError('作品不存在')
                return {'project': proj,
                        'assets': self._sb.list_assets(pid),
                        'shots': self._sb.list_shots(pid),
                        'orch': self._sb_orch.detail_summary(pid)}
            return self._script_exec(_d)
        return self._call(run)

    def sb_create_project(self, title: str, script_text: str = '', style: str = '',
                          ratio: str = '9:16', black_first=False, script_id=0,
                          series_id=0) -> dict:
        """创建作品(纯本地不设闸); script_id 可关联剧本模式的某个剧本。

        2026-12-22(第二十二批): 选了剧本 → 剧本正文自动带入 + 角色卡(定妆照)
        落成作品角色资产 —— 打通「一个剧本」的完整通路:
        剧本(正文+人物设定+定妆照) → 分镜作品(角色/场景/道具) → 成片。
        """
        def run():
            sid = int(series_id or 0)
            eff_ratio = str(ratio or '9:16')
            eff_style = str(style or '')
            spec_note = ''
            # 2026-12-23(第三十二批): 挂到剧集下的作品强制继承剧集规格 ——
            # 一部剧只能有一套规格, 这一集不能跟别的集比例不一样
            if sid:
                sr = self._sb.get_series(sid) or {}
                want = str(sr.get('ratio') or '').strip()
                if want:
                    if want != eff_ratio:
                        spec_note = '已按整部剧规格「%s」创建' % want
                    eff_ratio = want
                wstyle = str(sr.get('style') or '').strip()
                if wstyle:
                    if str(eff_style or '').strip() != wstyle:
                        spec_note = (spec_note + ' · ' if spec_note else '') \
                                   + '画面风格已按整部剧统一'
                    eff_style = wstyle
            pid = self._sb.create_project(str(title or ''), str(script_text or ''),
                                          eff_style, eff_ratio,
                                          bool(black_first), int(script_id or 0),
                                          series_id=sid)
            bridge_log('分镜作品 #%d 已创建: %s · 比例 %s'
                       % (pid, str(title or '')[:30], eff_ratio))
            imported = self._sb_import_script_chars(pid, int(script_id or 0))
            if imported.get('roles'):
                bridge_log('分镜作品 #%d 已带入剧本角色 %d 个(定妆照 %d 张)'
                           % (pid, imported['roles'], imported['images']))
            return {'ok': True,
                    'msg': ('作品已创建' + (' · ' + spec_note if spec_note else '')),
                    'data': {'id': pid, 'script_assets': imported,
                             'ratio': eff_ratio, 'style': eff_style,
                             'inherited_spec': bool(spec_note)}}
        return self._call(run)

    def _sb_import_script_chars(self, project_id: int, script_id: int) -> dict:
        """把某个剧本的角色卡(形象 + 定妆照)落成本作品的角色资产。

        2026-12-22(第二十二批): 剧本模式能产出「角色设定 + 定妆照」,
        但剧本页和分镜页是两条不通的河 —— 客户在剧本页攒了一整套人物形象,
        到分镜页还得让 AI 重新认一遍(角色重新起名、形象重新描述,
        「全片人物不统一」就是这么来的)。这里把剧本角色卡直接落成作品角色资产:
          - 定妆照**复制**进作品目录(不能引用 —— 删剧本会带走文件, 引用过去就悬空);
          - 形象描述直接当角色资产描述(分镜里 @角色名 就能引用);
          - 剧本里没出图的(文字出场)角色也落, 后续可一键补基准图。
        返回 {roles, images, skipped}。
        """
        out = {'roles': 0, 'images': 0, 'skipped': 0}
        sid = int(script_id or 0)
        pid = int(project_id or 0)
        if not sid or not pid:
            return out
        try:
            detail = self._script.detail(sid)
        except Exception as e:  # noqa: BLE001 取不到剧本不阻断建作品
            bridge_log('带入剧本角色失败(忽略): %s' % e)
            return out
        if not isinstance(detail, dict):
            return out
        cs = detail.get('char_sheet') or {}
        chars = cs.get('characters') or []
        if not chars:
            return out
        pdir = self._sb.project_dir(paths.downloads_dir(), pid)
        style = str(cs.get('style') or '').strip()
        for ch in chars:
            if not isinstance(ch, dict):
                continue
            name = str(ch.get('name') or '').strip().lstrip('@').strip()
            if not name:
                continue
            if self._sb.find_asset_by_name(pid, name):
                out['skipped'] += 1
                continue
            appearance = str(ch.get('appearance') or '').strip()
            prompt = appearance
            if style and style not in prompt:
                prompt = (prompt + '。整体画风: ' + style).strip()
            img = ''
            src = str(ch.get('path') or '').strip()
            if src and os.path.isfile(src):
                try:
                    os.makedirs(pdir, exist_ok=True)
                    safe = ''.join(ch2 for ch2 in name if ch2.isalnum() or ch2 in '_-')
                    dst = os.path.join(pdir, 'char_%s_%d%s' % (
                        safe or 'x', int(time.time()),
                        os.path.splitext(src)[1] or '.png'))
                    shutil.copyfile(src, dst)
                    img = dst
                    out['images'] += 1
                except OSError as e:
                    bridge_log('定妆照复制失败(先用文字形象): %s' % e)
            try:
                self._sb.add_asset(pid, 'role', name, appearance, prompt, img)
                out['roles'] += 1
            except ValueError:
                out['skipped'] += 1
        return out

    def _sb_auto_assets_bg(self, project_id: int, tag: str = ''):
        """后台自动归纳资产(2026-12-22 第二十二批)。

        爆品复刻 / 带货短剧转过来的作品「有分镜没资产」—— 角色/场景/道具全空,
        客户点一键成片才发现少了东西。这里在转分镜成功后后台自动归纳一次
        (按次扣算力, 前端已写明本次扣多少), 不阻塞 UI,
        结束推 sb_event 让界面自己刷。
        """

        def work():
            try:
                r = self.sb_ai_generate(project_id, 'assets_only', '')
                st = ((r.get('data') or {}).get('applied') or {}).get('asset_stats') or {}
                bridge_log('自动归纳资产完成(%s 作品 #%d): 新增 %s 沿用 %s 刷新 %s'
                           % (tag, project_id, st.get('added'), st.get('inherited'),
                              st.get('updated')))
                self._push('sb_event', {'event': 'auto_assets',
                                        'project_id': project_id,
                                        'ok': bool(r.get('ok')),
                                        'msg': r.get('msg') or '',
                                        'stats': st})
            except Exception as e:  # noqa: BLE001 后台归纳失败不外溢
                bridge_log('自动归纳资产异常(忽略): %s' % e)
                self._push('sb_event', {'event': 'auto_assets',
                                        'project_id': project_id,
                                        'ok': False, 'msg': str(e)[:120]})

        try:
            th = threading.Thread(target=work, name='sb-auto-assets')
            th.daemon = True
            th.start()
        except Exception as e:  # noqa: BLE001
            bridge_log('自动归纳资产启动失败(忽略): %s' % e)

    def sb_update_project(self, project_id, title=None, script_text=None,
                          style=None, ratio=None, black_first=None,
                          series_id=None) -> dict:
        def run():
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid) or {}
            kw = {}
            if title is not None:
                kw['title'] = str(title)
            if script_text is not None:
                kw['script_text'] = str(script_text)
            if style is not None:
                kw['style'] = str(style)
            if ratio is not None:
                kw['ratio'] = str(ratio)
            if black_first is not None:
                kw['black_first'] = bool(black_first)
            if series_id is not None:
                kw['series_id'] = int(series_id or 0)
            self._sb.update_project(pid, **kw)
            msg = '已保存'
            # 2026-12-23(第三十二批): 剧集是规格的唯一来源 —— 在某一集上改了
            # 比例/风格, 整部剧同步改, 不允许出现"这集竖屏别的集横屏"
            old_sid = int(proj.get('series_id') or 0)
            sid = int(kw.get('series_id', old_sid) or 0)
            if sid and (ratio is not None or style is not None):
                sr = self._sb.get_series(sid) or {}
                if old_sid != sid:
                    # 刚挂进这部剧 → 这一集继承剧集规格, 不反向改写整剧
                    want_r = str(sr.get('ratio') or '9:16')
                    want_s = str(sr.get('style') or '')
                    inherit = {}
                    if want_r and str(kw.get('ratio') or '') != want_r:
                        inherit['ratio'] = want_r
                    if want_s and str(kw.get('style') or '') != want_s:
                        inherit['style'] = want_s
                    if inherit:
                        self._sb.update_project(pid, **inherit)
                        msg = '已按整部剧规格「%s」挂入' % want_r
                else:
                    # 本来就在这部剧里 → 改它就是改剧集规格(整剧一起变)
                    new_ratio = str(kw.get('ratio') or sr.get('ratio') or '9:16')
                    new_style = (str(kw['style']) if style is not None
                                 else str(sr.get('style') or ''))
                    res = self._sb.update_series_spec(
                        sid, ratio=new_ratio, style=new_style, apply_episodes=True)
                    n = int((res.get('data') or {}).get('episodes_changed') or 0)
                    if n:
                        msg += ' · 已按整部剧统一同步 %d 集' % n
            return {'ok': True, 'msg': msg}
        return self._call(run)

    def sb_delete_project(self, project_id) -> dict:
        def run():
            pid = int(project_id or 0)
            n = self._sb.delete_project(pid)
            bridge_log('分镜作品 #%d 已删除(连带 %d 镜)' % (pid, n))
            return {'ok': True, 'msg': '作品已删除', 'data': {'deleted_shots': n}}
        return self._call(run)

    # ── 资产库 CRUD(角色/场景/道具) ──
    def sb_add_asset(self, project_id, kind: str, name: str, description: str = '',
                     visual_prompt: str = '', image_path: str = '') -> dict:
        def run():
            try:
                aid = self._sb.add_asset(int(project_id or 0), str(kind or 'role'),
                                         str(name or ''), str(description or ''),
                                         str(visual_prompt or ''), str(image_path or ''))
            except ValueError as e:   # 同名/类型错/超限 → 用户可读 msg
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '资产已添加', 'data': {'id': aid}}
        return self._call(run)

    def _asset_img_prompt(self, proj: dict, asset: dict) -> str:
        """资产 → 基准图提示词(类型引导 + 视觉描述 + 作品风格)。

        2026-12-11: 提示词方案里的「角色/场景/道具基准图模板」slot 以前存了没人读,
        用户填了模板完全没反应。这里接上: 模板优先, 资产的视觉描述作为补充。
        """
        base = str(asset.get('visual_prompt') or asset.get('description') or '').strip()
        kind = str(asset.get('kind') or 'role')
        tpl = ''
        try:
            # 第二十七批: 用「生效值」(方案原文 + 通用词库)
            pp = self._sb.project_prompt_effective(int(asset.get('project_id') or 0))
            tpl = str(pp.get(kind + '_tpl') or '').strip()
        except Exception:  # noqa: BLE001 取不到模板就按老的走
            tpl = ''
        if tpl:
            base = (tpl + ('。' + base if base else '')) if base else tpl
        # 2026-12-22(第二十批): 三类资产图各走各的口径 ——
        #   角色 → 单人角色设定图(1:1) / 场景 → 环境全景, 空镜无人物主体(16:9)
        #   道具 → 单件道具设定图(1:1)
        # 老口径场景/道具与角色同模板同比例, 场景出的是方形特写, 不是环境全景。
        prefix = {'role': '角色基准图: 单人角色设定图, ',
                  'scene': '场景基准图: 环境全景, 空镜无人物主体, ',
                  'prop': '道具基准图: 单件道具设定图, '}.get(kind, '')
        if prefix and not base.startswith(prefix.strip()[:4]):
            base = prefix + base
        style = str(proj.get('style') or '').strip()
        if style and style not in base:
            base += '。画面风格: ' + style
        # 2026-12-22(第二十批): 结尾统一补一句出图约束。
        # 手动补图走 ai/image_generate, 一键成片走 canvas/shot_image(mode=asset 原样透传),
        # 两边提示词必须一字不差, 出的图才真的是同一种 —— 约束句写在这里, 两条路一起带上。
        base = base.strip()
        if base and '不要出现字幕' not in base:
            base += '。单张静态画面, 构图完整, 高清细节, 不要出现字幕或水印'
        return base[:3000]

    def _enqueue_asset_img(self, proj: dict, asset: dict) -> int:
        """把一个资产基准图任务加入 ai_image 队列(异步, 不占豆包账号)。"""
        pid = int(asset.get('project_id') or proj.get('id') or 0)
        prompt = self._asset_img_prompt(proj, asset)
        # 2026-12-22(第二十批): 画面比例按资产类型走 —— 角色/道具 1:1, 场景 16:9。
        # 老口径三类全 1:1, 场景图出的是方形特写而不是环境全景。
        ratio = sb_orch_mod.ASSET_IMG_RATIO.get(str(asset.get('kind') or 'role'), '1:1')
        params = {'ratio': ratio,
                  'dest_dir': self._sb.project_dir(paths.downloads_dir(), pid),
                  'sb_role': 'asset_image', 'sb_asset_id': int(asset['id']),
                  'sb_project_id': pid}
        tid = self._queue.add_task('ai_image', prompt, '', params)
        self._sb.mark_asset_img_queued(asset['id'], tid)
        bridge_log('资产 @%s 基准图 → 任务 #%d' % (asset.get('name'), tid))
        return tid

    def sb_gen_asset_images(self, project_id) -> dict:
        """批量给「没有基准图」的资产生成基准图(2026-11-29; 2026-12-08 改异步)。

        背景: AI 分镜产出的资产只有文字描述、没有图, 客户点「匹配@素材」无事可做,
        发起视频时也没有参考图可发(客户反馈"提示词发了、素材没跟")。
        旧实现是同步循环逐张调 canvas_shot_image, 一张最长 120s, 十几张要卡十几分钟,
        前端像"点了没反应"。现在逐张加入 ai_image 本地队列异步跑, 完成即回写
        资产图并推送 sb_event, 不阻塞 UI、可关掉对话框继续别的操作。
        """
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            all_assets = self._sb.list_assets(pid)
            inflight = [a for a in all_assets if int(a.get('img_task_id') or 0)]
            pending = [a for a in all_assets
                       if not str(a.get('image_path') or '').strip()
                       and not int(a.get('img_task_id') or 0)
                       and (a.get('visual_prompt') or a.get('description') or '').strip()]
            if not pending:
                if inflight:
                    return {'ok': True, 'msg': '还有 %d 张基准图正在生成中, 请稍候'
                            % len(inflight), 'data': {'queued': 0, 'inflight': len(inflight)}}
                return {'ok': True, 'msg': '所有资产都已有基准图', 'data': {'queued': 0}}
            # 上限与一键成片一致(防烧穿算力); 在途的不重复入队
            pending = pending[:sb_orch_mod.ASSET_IMG_BUDGET]
            queued = 0
            for a in pending:
                try:
                    self._enqueue_asset_img(proj, a)
                    queued += 1
                except Exception as e:  # noqa: BLE001 单个入队失败不拦其余
                    bridge_log('资产 @%s 基准图入队失败: %s' % (a.get('name'), e))
            self._push('sb_event', {'event': 'asset_image_queued',
                                    'project_id': pid, 'count': queued})
            # 2026-12-22(第二十批): 超上限要说清楚「共需几张 / 这次补了几张 / 还差几张」——
            # 老口径只写「超上限的先补这部分」, 客户不知道还差多少、要不要再点一次。
            todo = [a for a in all_assets
                    if not str(a.get('image_path') or '').strip()
                    and not int(a.get('img_task_id') or 0)
                    and (a.get('visual_prompt') or a.get('description') or '').strip()]
            msg = '已加入队列 %d 张资产基准图' % queued
            if len(todo) > len(pending):
                msg += '(共需 %d 张, 本次上限 %d 张, 还差 %d 张 —— 这批出完后点一次即可续补)' \
                       % (len(todo), sb_orch_mod.ASSET_IMG_BUDGET, len(todo) - len(pending))
            return {'ok': queued > 0, 'msg': msg,
                    'data': {'queued': queued, 'inflight': len(inflight),
                             'todo': len(todo), 'left': max(0, len(todo) - len(pending))}}
        return self._call(run)

    def sb_gen_asset_image(self, asset_id) -> dict:
        """单个资产补基准图(2026-12-08): 卡片「补基准图」→ 异步 AI 生成。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            asset = self._sb.get_asset(int(asset_id or 0))
            if not asset:
                return {'ok': False, 'msg': '资产不存在'}
            if int(asset.get('img_task_id') or 0):
                return {'ok': False, 'msg': '该资产基准图正在生成中, 请稍候'}
            if str(asset.get('image_path') or '').strip():
                return {'ok': True, 'msg': '该资产已有基准图'}
            if not (asset.get('visual_prompt') or asset.get('description') or '').strip():
                return {'ok': False, 'msg': '请先填写视觉提示词或描述, 再生成基准图'}
            proj = self._sb.get_project(int(asset.get('project_id') or 0)) or {}
            try:
                tid = self._enqueue_asset_img(proj, asset)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '入队失败: %s' % str(e)[:80]}
            self._push('sb_event', {'event': 'asset_image_queued',
                                    'project_id': int(asset.get('project_id') or 0),
                                    'count': 1})
            return {'ok': True, 'msg': '基准图任务 #%d 已加入队列' % tid,
                    'data': {'task_id': tid}}
        return self._call(run)

    def sb_update_asset(self, asset_id, name=None, description=None,
                        visual_prompt=None, image_path=None) -> dict:
        def run():
            kw = {}
            if name is not None:
                kw['name'] = str(name)
            if description is not None:
                kw['description'] = str(description)
            if visual_prompt is not None:
                kw['visual_prompt'] = str(visual_prompt)
            if image_path is not None:
                kw['image_path'] = str(image_path)
            self._sb.update_asset(int(asset_id or 0), **kw)
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def sb_delete_asset(self, asset_id) -> dict:
        def run():
            self._sb.delete_asset(int(asset_id or 0))
            return {'ok': True, 'msg': '资产已删除'}
        return self._call(run)

    # ── 分镜 CRUD ──
    def sb_add_shot(self, project_id, row) -> dict:
        def run():
            try:
                sid = self._sb.add_shot(int(project_id or 0),
                                        row if isinstance(row, dict) else {})
            except ValueError as e:   # 业务规则(上限等)转用户可读 msg, 不走"客户端异常"壳
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '分镜已添加', 'data': {'id': sid}}
        return self._call(run)

    def sb_update_shot(self, shot_id, fields) -> dict:
        def run():
            f = fields if isinstance(fields, dict) else {}
            self._sb.update_shot(int(shot_id or 0), **f)
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def sb_shots_prompt_batch(self, project_id, shot_ids, mode: str = 'prefix',
                              text: str = '', find: str = '') -> dict:
        """批量改视觉提示词(2026-12-23 第三十一批)。

        纯本地改字, 不调云端、不扣算力。多选几镜统一加前缀/加后缀/整体替换/
        查找替换/清空 —— 竞品没有这个能力, 客户改风格全靠一镜一镜手改。
        """
        def run():
            ids = []
            for x in (shot_ids or []):
                try:
                    ids.append(int(x))
                except Exception:   # noqa: BLE001 脏 id 直接跳过
                    continue
            if not ids:
                return {'ok': False, 'msg': '没有勾选分镜'}
            m = str(mode or 'prefix')
            t = str(text or '')
            f = str(find or '')
            changed = 0
            for sid in ids:
                try:
                    row = self._sb.get_shot(sid)
                except Exception:   # noqa: BLE001 单镜取不到不影响其它镜
                    continue
                if not row:
                    continue
                cur = str(row.get('visual_prompt') or '')
                if m == 'replace':
                    new = t
                elif m == 'clear':
                    new = ''
                elif m == 'suffix':
                    new = (cur + t) if cur else t
                elif m == 'find':
                    if not f:
                        continue
                    new = cur.replace(f, t)
                else:
                    new = (t + cur) if cur else t
                if new == cur:
                    continue
                self._sb.update_shot(sid, visual_prompt=new)
                changed += 1
            return {'ok': True, 'msg': '已改 %d 镜的视觉提示词' % changed,
                    'data': {'changed': changed, 'total': len(ids)}}
        return self._call(run)

    def sb_shot_assets_set(self, shot_id, names) -> dict:
        """设置某镜挂接的资产(2026-12-22 第二十三批·资产↔分镜结构化挂接)。

        竞品同款「AI匹配分段」的手动版: 客户在分镜卡片上点资产名挂到本镜,
        发起视频时该镜自动带上这些资产的基准图/形态图(纯本地, 不扣算力)。
        """
        def run():
            try:
                out = self._sb.set_shot_assets(int(shot_id or 0), names)
            except ValueError as e:   # 不存在 → 用户可读 msg
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '已挂接', 'data': {'assets': out}}
        return self._call(run)

    def sb_delete_shot(self, shot_id) -> dict:
        def run():
            self._sb.delete_shot(int(shot_id or 0))
            return {'ok': True, 'msg': '分镜已删除'}
        return self._call(run)

    def sb_move_shot(self, shot_id, direction: str = 'up') -> dict:
        """分镜上移/下移(时间线顺序重排, 产物跟随内容走)。"""
        def run():
            try:
                self._sb.move_shot(int(shot_id or 0),
                                   'up' if direction == 'up' else 'down')
            except ValueError as e:   # 不存在/队列中禁止 → 用户可读 msg
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '顺序已调整'}
        return self._call(run)

    # ── 逐镜首帧图(2026-11-26 两段式): 先出静态首帧图垫形象, 确认后发起视频
    #    时 expand_refs 自动把首帧钉在参考图第一位(豆包以首图为起始画面) ──

    _FF_DIR = 'sb_first_frames'   # downloads/sb_first_frames/p{pid}/

    def sb_first_frame_compose(self, shot_id, redo: bool = False,
                               _gate: bool = True) -> dict:
        """单镜生成首帧图(image 队列, 不占豆包账号): 已有首帧时需 redo=True 重出。
        _gate=False 供批量链路复用(闸门由批量入口统一过)。"""
        return self._sb_ff_common(shot_id, redo=redo, _gate=_gate)

    def _sb_ff_common(self, shot_id, redo: bool = False, _gate: bool = True) -> dict:
        def run():
            if _gate:
                deny = self._sb_gate()
                if deny:
                    return {'ok': False, 'msg': deny}
            sid = int(shot_id or 0)
            shot = self._sb.get_shot(sid)
            if not shot:
                return {'ok': False, 'msg': '分镜不存在'}
            if int(shot.get('ff_task_id') or 0):
                return {'ok': False, 'msg': '本镜首帧图正在生成中'}
            if str(shot.get('first_frame') or '').strip() and not redo:
                return {'ok': True, 'msg': '本镜已有首帧图', 'data': {'exists': True}}
            if shot['status'] == 'queued':
                return {'ok': False, 'msg': '本镜视频已在生成队列中, 不必先出首帧'}
            pid = int(shot['project_id'])
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '所属作品不存在'}
            if not (shot.get('visual_prompt') or '').strip() \
                    and not (shot.get('description') or '').strip():
                return {'ok': False, 'msg': '本镜还没有画面描述, 请先填写或用 AI 生成'}
            composed = self._sb.compose_first_frame(pid, shot)
            if not composed.get('prompt'):
                return {'ok': False, 'msg': '首帧提示词组装为空, 请检查画面描述'}
            dest = os.path.join(paths.downloads_dir(), self._FF_DIR, 'p%d' % pid)
            os.makedirs(dest, exist_ok=True)
            params = {'ratio': proj.get('ratio') or '9:16',
                      'dest_dir': dest, 'sb_role': 'shot_first_frame',
                      'sb_shot_id': sid, 'sb_project_id': pid}
            if composed.get('ref_images'):
                params['ref_images'] = composed['ref_images'][:9]
            tid = self._queue.add_task('image', composed['prompt'], '', params)
            self._sb.mark_ff_queued(sid, tid)
            bridge_log('分镜 %s #%d 首帧图 → 任务 #%d (参考图 %d 张)'
                       % (shot.get('shot_no'), sid, tid,
                          len(composed.get('ref_images') or [])))
            self._push('sb_event', {'event': 'first_frame_queued',
                                    'project_id': pid, 'shot_id': sid,
                                    'task_id': tid})
            return {'ok': True, 'msg': '首帧图任务 #%d 已加入队列' % tid,
                    'data': {'task_id': tid}}
        return self._call(run)

    def sb_first_frame_compose_all(self, project_id, redo: bool = False) -> dict:
        """批量生成首帧图: 所有有画面描述且未在视频队列的镜逐镜入队。
        已有首帧的镜默认跳过(redo=True 全部重出)。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            pid = int(project_id or 0)
            if not self._sb.get_project(pid):
                return {'ok': False, 'msg': '作品不存在'}
            done = skip_ff = in_video = no_desc = 0
            for s in self._sb.list_shots(pid):
                if int(s.get('ff_task_id') or 0):
                    continue   # 首帧已在生成中
                if s['status'] == 'queued':
                    in_video += 1
                    continue
                if not (s.get('visual_prompt') or '').strip() \
                        and not (s.get('description') or '').strip():
                    no_desc += 1
                    continue
                if str(s.get('first_frame') or '').strip() and not redo:
                    skip_ff += 1
                    continue
                r = self._sb_ff_common(s['id'], redo=redo, _gate=False)
                if r.get('ok'):
                    done += 1
            msg = '已入队 %d 镜首帧图' % done
            if skip_ff:
                msg += '; %d 镜已有首帧跳过' % skip_ff
            if in_video:
                msg += '; %d 镜视频在队列中跳过' % in_video
            if no_desc:
                msg += '; %d 镜无画面描述跳过' % no_desc
            if not done and not (skip_ff or in_video or no_desc):
                msg = '没有可生成的分镜'
            return {'ok': done > 0, 'msg': msg, 'data': {'queued': done}}
        return self._call(run)

    def sb_set_first_frame(self, shot_id, path: str = '') -> dict:
        """首帧图回写/清除: path='' 清除(不用首帧直接生视频); 传入新路径必须存在。"""
        def run():
            sid = int(shot_id or 0)
            if not self._sb.get_shot(sid):
                return {'ok': False, 'msg': '分镜不存在'}
            p = str(path or '').strip()
            if p and not os.path.isfile(p):
                return {'ok': False, 'msg': '首帧图文件不存在'}
            self._sb.set_first_frame(sid, p)
            self._push('sb_event', {'event': 'first_frame_set', 'shot_id': sid})
            return {'ok': True,
                    'msg': ('已清除首帧图, 发起视频将按纯文字+参考图生成' if not p
                            else '首帧图已更新, 发起视频时将以其为起始画面')}
        return self._call(run)

    def sb_shot_refs(self, shot_id, paths) -> dict:
        """分镜参考图覆盖式设置(UI 增删后整列表写回, ≤9 张与豆包预算同口径)。"""
        def run():
            try:
                self._sb.set_refs(int(shot_id or 0),
                                  paths if isinstance(paths, list) else [])
            except ValueError as e:   # 分镜不存在 → 用户可读 msg
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '参考图已更新'}
        return self._call(run)

    # ── AI 生成(服务端计费, 七动作: generate/append/modify/chat + 三类质检) ──
    def sb_ai_generate(self, project_id, action: str = 'generate',
                       instruction: str = '') -> dict:
        """AI 分镜: generate 全量重建 / append 续写追加 / modify 定向修改(targetedPatches) /
        chat 普通对话(可带 targetedPatches 定向修改) / script_check 剧本检测 /
        storyboard_check 分镜检测 / consistency_check 一致性检测(JingpinAI 3.3.0 同款)。
        服务端按次扣 T15_POWER_CANVAS(失败自动退款), 产出 agent_update 落本地库。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            act = str(action or 'generate')
            if act not in ('generate', 'append', 'modify', 'chat', 'assets_only',
                           'script_check', 'storyboard_check', 'consistency_check'):
                act = 'generate'
            has_shots = bool(self._sb.list_shots(pid))
            if act in ('storyboard_check', 'consistency_check') and not has_shots:
                return {'ok': False, 'msg': '还没有分镜, 请先用「全量生成」再检测'}
            if act == 'script_check':
                if not str(proj.get('script_text') or '').strip():
                    return {'ok': False, 'msg': '还没有剧本文案, 先填写后再检测'}
            if act in ('modify', 'chat') and not str(instruction or '').strip():
                return {'ok': False, 'msg': ('请先输入要问 AI 助手的内容' if act == 'chat'
                                             else '请填写本次要修改的内容')}
            if act == 'append' and not str(instruction or '').strip():
                return {'ok': False, 'msg': '请填写本次要修改/续写的内容'}
            if act not in ('generate', 'assets_only') and not has_shots:
                return {'ok': False, 'msg': '还没有分镜, 请先用「全量生成」'}
            if act == 'assets_only' and not has_shots \
                    and not str(proj.get('script_text') or '').strip():
                return {'ok': False, 'msg': '这个作品既没有分镜也没有剧本正文, 无法归纳资产'}
            if act == 'generate':
                # 2026-11-19 防作废闸: 全量生成会清空重写分镜表, 有镜还在视频队列
                # 时先拒绝(在途任务扣费照扣、终态回写找不到行 = 白花), 完成后再来
                queued = sum(1 for s in self._sb.list_shots(pid)
                             if s.get('status') == 'queued')
                if queued:
                    return {'ok': False, 'msg':
                            '有 %d 镜还在视频队列中, 等它们生成完成(或取消)后再全量生成, '
                            '否则在途任务会作废' % queued}
            # 现状上下文: 资产 + 当前分镜(modify/append/chat/质检必需, generate 也带——风格延续)
            assets = [{'kind': a['kind'], 'name': a['name'],
                       'description': a['description'],
                       'visualPrompt': a['visual_prompt']}
                      for a in self._sb.list_assets(pid)]
            # 第二十一批: 把同剧集其它集的资产也喂给模型 —— 不然第 2 集看不见第 1 集的角色,
            # 模型会重新起名、重新描述, 全剧形象就漂了(同名异类乱象也是这么来的)。
            _seen = {a['name'] for a in assets}
            for a in self._sb.list_series_assets(pid):
                if a.get('name') and a['name'] not in _seen:
                    assets.append({'kind': a['kind'], 'name': a['name'],
                                   'description': a['description'],
                                   'visualPrompt': a['visual_prompt']})
                    _seen.add(a['name'])
            shots = [{'shotNo': s['shot_no'], 'size': s['size'],
                      'duration': float(s['duration'] or 8), 'camera': s['camera'],
                      'description': s['description'],
                      'visualPrompt': s['visual_prompt'], 'dialogue': s['dialogue']}
                     for s in self._sb.list_shots(pid)]
            data = self._api.sb_generate(act, proj.get('script_text') or '',
                                         proj.get('style') or '',
                                         proj.get('ratio') or '9:16',
                                         assets, shots, str(instruction or ''),
                                         bool(proj.get('black_first')))
            update = data.get('update') or {}
            text = str(data.get('text') or '')
            issues = data.get('issues')
            applied = {'shots': 0, 'assets': 0, 'patched': 0}
            # chat/质检不落库分镜; chat 带 targetedPatches 时仍按 modify 打点落库
            if act not in ('script_check', 'storyboard_check', 'consistency_check'):
                if act != 'chat' or (update.get('targetedPatches')
                                     or update.get('storyboards')):
                    applied = self._sb.apply_update(
                        pid, update, {'generate': 'replace', 'append': 'append',
                                      'modify': 'modify',
                                      'assets_only': 'assets'}.get(act, 'modify'))
            bridge_log('分镜AI(%s) 作品#%d: +%s镜 +%s资产 patch=%s 扣%s%s'
                       % (act, pid, applied.get('shots'), applied.get('assets'),
                          applied.get('patched'), data.get('charged', 0),
                          (' issues=%s' % len((issues or {}).get('issues') or []))
                          if issues else ''))
            self._push('sb_event', {'event': 'ai_applied', 'project_id': pid,
                                    'applied': applied})
            return {'ok': True, 'data': {'applied': applied,
                                         'text': text,
                                         'issues': issues,
                                         'charged': data.get('charged', 0),
                                         'power_after': data.get('power_after', '')}}
        return self._call(run)

    # ── 发起逐镜视频(2026-11-23 支持引擎选择: doubao=豆包 video 队列,
    #    h3=云端Minimax-H3 ai_h3 队列, 两者均纯本机调度/回写分镜行) ──
    def sb_shot_video(self, shot_id, account_key: str = '',
                      engine: str = 'doubao', resolution: str = '',
                      duration: int = 15) -> dict:
        """单镜 → 视频任务: @引用展开(@资产/@上一镜头尾帧) + 参考图挂载 +
        时长/景别/运镜标注, 终态由 _on_task_finish 回写分镜行。"""
        return self._sb_video_common(shot_id, account_key, engine=engine,
                                     resolution=resolution, duration=duration)

    def sb_shots_video_all(self, project_id, account_key: str = '',
                           engine: str = 'doubao', resolution: str = '',
                           duration: int = 15) -> dict:
        """批量发起: 所有可发(草稿/失败)分镜逐镜入队, 队列自身串行调度。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            pid = int(project_id or 0)
            if not self._sb.get_project(pid):
                return {'ok': False, 'msg': '作品不存在'}
            done = in_queue = 0
            errs = []
            for s in self._sb.list_shots(pid):
                if s['status'] == 'queued':
                    in_queue += 1
                    continue
                r = self._sb_video_common(s['id'], account_key, _gate=False,
                                          engine=engine, resolution=resolution,
                                          duration=duration)
                if r.get('ok'):
                    done += 1
                else:
                    errs.append('S%s: %s' % (s['shot_no'] or s['id'], r.get('msg')))
            msg = '已入队 %d 镜' % done
            if in_queue:
                msg += '(另有 %d 镜在队列中)' % in_queue
            if errs:
                msg += '; 失败: ' + '; '.join(errs[:3])
            return {'ok': done > 0, 'msg': msg, 'data': {'queued': done}}
        return self._call(run)

    def _sb_video_common(self, shot_id, account_key: str = '', _gate=True,
                         engine: str = 'doubao', resolution: str = '',
                         duration: int = 15) -> dict:
        """单镜发起收口(单发/批量/一键成片共用): 会员闸 → 状态校验 → @引用展开
        → 入队 → 回写。engine=h3 走 ai_h3 队列(云端Minimax-H3 服务器中转, 不占豆包
        账号, 无档位概念); 豆包链路 resolution 进 params → runner 分辨率意图 +
        秒数配额档位准入 + 落盘后本机超分, 与手动/剧本任务三处同口径。"""
        def run():
            if _gate:
                deny = self._sb_gate()
                if deny:
                    return {'ok': False, 'msg': deny}
            sid = int(shot_id or 0)
            shot = self._sb.get_shot(sid)
            if not shot:
                return {'ok': False, 'msg': '分镜不存在'}
            if shot['status'] == 'queued':
                return {'ok': False, 'msg': '本镜已在生成队列中'}
            pid = int(shot['project_id'])
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '所属作品不存在'}
            if not (shot.get('visual_prompt') or '').strip() \
                    and not (shot.get('description') or '').strip():
                return {'ok': False, 'msg': '本镜还没有画面描述, 请先填写或用 AI 生成'}
            composed = self._sb.expand_refs(pid, shot)
            if not composed.get('prompt'):
                return {'ok': False, 'msg': '提示词展开为空, 请检查画面描述'}
            # engine → 任务类型(同 canvas_batch_publish): 'h3s' 必须显式分支,
            # 否则落 else 建出豆包 video 任务 —— 引擎错 + 扣错费
            eng = str(engine or '').strip().lower()
            is_h3 = eng == 'h3'
            is_h3s = eng == 'h3s'
            # 2026-12-20: 云端模型族扩到 2.5/2.6/HappyWan/PixVerse V7(都按秒计费)
            is_seed = eng in ('h3s', 'h3s25', 'h3s26', 'happywan', 'pixverse')
            ttype = LJ_ENGINE_TYPE.get(eng, 'video')
            ratio_s = str(proj.get('ratio') or '9:16')
            if ratio_s == '1:1' and not is_seed:
                ratio_s = '16:9'
            params = {'ratio': ratio_s,
                      'sb_role': 'shot_video', 'sb_shot_id': sid,
                      'sb_project_id': pid}
            if not is_h3 and not is_seed:
                # 豆包链路清晰度档位(2026-11-25): 非法值归一, H3/Seedance 按次计费不带
                params['resolution'] = quality.normalize(resolution)
            if is_seed:
                params['duration'] = int(duration or 15)
            if composed.get('ref_images'):
                # ai_h3 引擎参考图上限 8 张(豆包/Seedance 9 张), 入队前截断
                lj_max = LJ_ENGINE_REF_IMG_MAX.get(eng, 9)
                params['ref_images'] = composed['ref_images'][:8 if is_h3 else lj_max]
            tid = self._queue.add_task(ttype, composed['prompt'],
                                       '' if (is_h3 or is_seed) else str(account_key or ''),
                                       params)
            self._sb.mark_video_queued(sid, tid)
            for w in (composed.get('warnings') or []):
                bridge_log('分镜 %s 引用提示: %s' % (shot.get('shot_no'), w))
            bridge_log('分镜 %s #%d → 任务 #%d (参考图 %d 张)'
                       % (shot.get('shot_no'), sid, tid,
                          len(composed.get('ref_images') or [])))
            self._push('sb_event', {'event': 'shot_queued', 'project_id': pid,
                                    'shot_id': sid, 'task_id': tid,
                                    'warnings': composed.get('warnings') or []})
            msg = '任务 #%d 已加入队列' % tid
            if composed.get('warnings'):
                msg += '; ' + '; '.join(composed['warnings'][:2])
            return {'ok': True, 'msg': msg,
                    'data': {'task_id': tid, 'warnings': composed.get('warnings') or []}}
        return self._call(run)

    # ── 剪映草稿直写(2026-11-18, 竞品协议适配): 纯本地文件操作, 不设闸不经服务器 ──
    # 分镜成品视频 → 剪映专业版草稿目录(draft_content/draft_meta_info/key_value
    # 三层 + root_meta_info 注册), 剪映重启即可见; 自定义草稿根目录落
    # data/sb_config.json(按作品粒度不广播)。

    _SB_CFG_FILE = 'sb_config.json'

    def _sb_cfg(self) -> dict:
        try:
            with open(paths.data_dir(self._SB_CFG_FILE), 'r',
                      encoding='utf-8') as f:
                return json.load(f) or {}
        except Exception:  # noqa: BLE001 首次无配置
            return {}

    def _sb_cfg_set(self, key: str, val) -> None:
        cfg = self._sb_cfg()
        if val in (None, ''):
            cfg.pop(key, None)
        else:
            cfg[key] = val
        with open(paths.data_dir(self._SB_CFG_FILE), 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False)

    def sb_jy_check(self, project_id) -> dict:
        """导出预检: 草稿根目录探测 + ffprobe 可用性 + 各镜视频就绪清单。"""
        def run():
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            cfg = self._sb_cfg()
            root = jianying_draft_mod.resolve_draft_root(
                str(cfg.get('jianying_draft_root') or ''))
            fp = video_merge._locate('ffprobe')
            shots = self._sb.list_shots(pid)
            rows = [{'shot_id': s['id'], 'shot_no': s['shot_no'],
                     'status': s['status'],
                     'has_video': bool(str(s.get('video_path') or '').strip())}
                    for s in shots]
            ready = sum(1 for r in rows if r['has_video'])
            return {'ok': True, 'data': {
                'root': root.get('path'), 'root_source': root.get('source'),
                'candidates': root.get('candidates') or [],
                'ffprobe': fp, 'ffprobe_ok': bool(fp and os.path.isfile(fp)),
                'ready': ready, 'total': len(rows), 'shots': rows,
                'custom_root': str(cfg.get('jianying_draft_root') or '')}}
        return self._call(run)

    def _pick_draft_root_dialog(self) -> str:
        """系统对话框选一个目录; 返回有效路径(取消/无效返回空串)。"""
        import webview
        if self._window is None:
            return ''
        try:
            res = self._window.create_file_dialog(webview.FOLDER_DIALOG,
                                                  allow_multiple=False)
        except Exception as e:  # noqa: BLE001 取消/异常按空选处理
            bridge_log('剪映草稿目录选择对话框异常(按取消处理): %s' % e)
            res = None
        p = ''
        if isinstance(res, (list, tuple)) and res:
            p = str(res[0] or '')
        elif isinstance(res, str):
            p = res
        return p if p and os.path.isdir(p) else ''

    def sb_jy_pick_root(self) -> dict:
        """系统对话框选剪映草稿根目录(用户自装在非默认盘/自定义位置时用)。"""
        def run():
            p = self._pick_draft_root_dialog()
            if not p:
                return {'ok': True, 'msg': '未选择目录', 'data': {'path': ''}}
            return {'ok': True, 'data': {'path': os.path.normpath(p)}}
        return self._call(run)

    def sb_jy_set_root(self, path: str = '') -> dict:
        """保存/清空自定义草稿根目录(空串=恢复自动探测)。"""
        def run():
            p = str(path or '').strip()
            if p and not os.path.isdir(p):
                return {'ok': False, 'msg': '目录不存在: %s' % p}
            self._sb_cfg_set('jianying_draft_root', p)
            root = jianying_draft_mod.resolve_draft_root(p)
            bridge_log('剪映草稿根目录更新: %s' % (root.get('path') or '(未找到)'))
            return {'ok': True, 'msg': '已保存', 'data': {'root': root.get('path')}}
        return self._call(run)

    def sb_export_jianying(self, project_id) -> dict:
        """分镜成品视频 → 剪映草稿。纯本地: 复制视频 + 直写草稿 JSON。

        进度经 sb_event{event:'jy_export'} 推送; 完成推 jy_export_done。
        """
        def run():
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            shots = [s for s in self._sb.list_shots(pid)
                     if str(s.get('video_path') or '').strip()]
            if not shots:
                return {'ok': False,
                        'msg': '还没有可导出的分镜视频, 请先完成逐镜视频生成'}
            cfg = self._sb_cfg()
            root = jianying_draft_mod.resolve_draft_root(
                str(cfg.get('jianying_draft_root') or ''))
            if not root.get('path'):
                return {'ok': False,
                        'msg': '未找到剪映草稿目录, 请先安装剪映专业版或手动选择草稿位置'}
            fp = video_merge._locate('ffprobe')
            if not fp:
                return {'ok': False,
                        'msg': '客户端未内置 ffprobe 组件, 请更新客户端后再导出'}

            def _log(m):
                bridge_log('剪映导出: %s' % m)

            total = len(shots)
            self._push('sb_event', {'event': 'jy_export', 'stage': 'start',
                                    'total': total})
            rows = [{'shot_id': s['id'], 'shot_no': s['shot_no'],
                     'video_path': s['video_path']} for s in shots]
            try:
                r = jianying_draft_mod.export_draft(
                    rows, proj.get('title') or '未命名作品', root['path'],
                    ratio=proj.get('ratio') or '9:16', ffprobe=fp, log=_log)
            except jianying_draft_mod.DraftExportError as e:
                bridge_log('剪映导出失败: %s' % e, level='error')
                self._push('sb_event', {'event': 'jy_export_done',
                                        'ok': False, 'msg': str(e)})
                return {'ok': False, 'msg': str(e)}
            except Exception as e:  # noqa: BLE001 兜底报用户可读错误
                bridge_log('剪映导出异常: %s\n%s' % (e, traceback.format_exc()),
                           level='error')
                msg = '导出失败: %s' % e
                self._push('sb_event', {'event': 'jy_export_done',
                                        'ok': False, 'msg': msg})
                return {'ok': False, 'msg': msg}
            if not r.get('ok'):
                self._push('sb_event', {'event': 'jy_export_done', 'ok': False,
                                        'msg': r.get('msg')})
                return r
            data = r.get('data') or {}
            bridge_log('剪映导出完成: %s (%d镜 %.1fs)'
                       % (data.get('draft_path'), data.get('video_count'),
                          data.get('duration_seconds') or 0))
            self._push('sb_event', {'event': 'jy_export_done', 'ok': True,
                                    'draft_path': data.get('draft_path'),
                                    'draft_name': data.get('draft_name'),
                                    'video_count': data.get('video_count'),
                                    'duration_seconds':
                                        data.get('duration_seconds')})
            return {'ok': True, 'msg': r.get('msg'), 'data': data}
        return self._call(run)

    # ── 一键成片(2026-11-24): 消除工作台全部人工断点的全自动编排 ──
    # AI分镜(空表时)→资产概念图→逐镜串行视频(尾帧引用永远有效)→失败自动重试
    # →自动导出剪映草稿→自动本地拼接。状态落 sb_projects.options_json.orch,
    # 进度经 sb_event{event:'orch'} 推送, 3s 轮询 sb_orch_status 兜底。
    def sb_orch_start(self, project_id, engine: str = 'doubao', account_key: str = '',
                      auto_jy=True, auto_merge=True, gen_assets=True,
                      resolution: str = '', duration: int = 15,
                      run_ai=True, retry_img: int = 0,
                      retry_video: int = 1) -> dict:
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            r = self._sb_orch.start(pid, engine=engine,
                                    account_key=str(account_key or ''),
                                    auto_jy=bool(auto_jy), auto_merge=bool(auto_merge),
                                    gen_assets=bool(gen_assets),
                                    resolution=str(resolution or ''),
                                    duration=int(duration or 15),
                                    run_ai=bool(run_ai),
                                    retry_img=int(retry_img or 0),
                                    retry_video=int(retry_video or 1))
            if r.get('ok'):
                bridge_log('一键成片启动: 作品 #%d 引擎=%s' % (pid, engine))
            return r
        return self._call(run)

    def sb_orch_status(self, project_id) -> dict:
        def run():
            return {'ok': True, 'data': self._sb_orch.status(int(project_id or 0))}
        return self._call(run)

    def sb_orch_cancel(self, project_id) -> dict:
        def run():
            return self._sb_orch.cancel(int(project_id or 0))
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # 短剧向导(2026-11-25, 竞品带货/探店短剧 3 步向导同源移植): js_api 接口面
    # 第1步 看图识别卖点(dsd_points, ≤5 张 ai_ref 直链) → 第2步 生成短剧分镜
    # (dsd_script, 按时长/叙事模式) → 第3步 一键应用(dsd_to_sb 落分镜工作台,
    # 白送逐镜生成/一键成片/剪映导出全家桶; 或 engSelOpen 直接选豆包/H3 发起)。
    # AI 两环走服务端 DsdAi(Qwen 中转+T15_POWER_CANVAS 按次, 失败自动退款);
    # 视频生成不在此提交 —— 复用现役引擎链路, 这里只做 登录闸+参数整形+异常转msg。
    # ═══════════════════════════════════════════════════════════════

    # 2026-12-24(第四十八批)后端修复, 本段内改, 段外一行不碰:
    #   P0-1 第3步「保存到单集工作台」界面承诺**不扣算力**, 原来却调到
    #        sb_ai_generate('assets_only') 真扣 T15_POWER_CANVAS → 改走本地资产落库。
    #   P0-2 第1步的 hint(卖点/店铺/风格提示)原来第2步整段丢掉 → 桥端记住并带上。
    #   P0-3 卖点上限 800 字(前端 maxlength=800), 原来服务端静默 [:600] 截断 → 明确报错。
    #   P0-4 落库 source 按业务 kind 写 dsd/tds, 不再写死 'dsd'(探店作品来源标错)。
    #   P1-1 上传成功数 / 界面展示数 / image_count 三者同源(以真实上传成功数为准)。
    # ═══════════════════════════════════════════════════════════════

    #: 卖点/分镜要点上限(与前端输入框 maxlength=800 对齐; 超限报错, 不静默截断)
    DSD_MAX_POINTS = 800
    #: 第1步上传图片上限(与服务端 DsdAi::cleanUrls 同口径)
    DSD_MAX_IMAGES = 5

    def _dsd_ctx(self) -> dict:
        """dsd/tds 会话态(第1步 → 第2步 传递; 图片计数同源)。

        · hint:  第1步用户填的提示词 → 第2步必须带上(P0-2)
        · imgs:  第1步**服务端实际采纳**的图片直链 → 第2步 image_count 同源(P1-1)
        · up:    本次会话真实上传成功的图片(path → 直链) → 上传成功数(P1-1)

        懒初始化, 不动 Bridge.__init__。
        """
        ctx = getattr(self, '_dsd_ctx_data', None)
        if not isinstance(ctx, dict):
            ctx = {'hint': {}, 'imgs': {}, 'up': {}}
            self._dsd_ctx_data = ctx
        return ctx

    def _dsd_image_count(self, kind: str, client_count: int = 0) -> int:
        """图片条数**单一口径**(P1-1): 真实成功上传的条数。

        · 第1步(dsd_points)把服务端实际采纳的直链记进会话态;
        · 第2步界面把它手上的条数传回来 —— 两者取小(客户端多报 = 有一张其实没传成功,
          以服务端采纳数为准; 客户端少报 = 客户自己删过图, 以客户端为准),
          再夹到 1..5 上限。
        """
        try:
            n = max(0, int(client_count or 0))
        except (TypeError, ValueError):
            n = 0
        known = self._dsd_ctx()['imgs'].get(kind)
        if isinstance(known, list):
            n = min(n, len(known))
        return min(n, Bridge.DSD_MAX_IMAGES)

    def dsd_upload_image(self, path: str) -> dict:
        """本机图片 → 站端 ai_ref 临时直链(同画布 canvas_upload_image 范式)。

        2026-12-24(第四十八批) P1-1: 服务端没回直链就算**上传失败** ——
        原来 ok=True 但 url 为空, 前端照样把这一张算进展示条数, 于是
        「上传成功数 / 展示数 / image_count」三个数对不上。
        这里把**真实成功上传的条数**(uploaded)一并回传给界面。
        """
        def run():
            p = str(path or '')
            if not p or not os.path.isfile(p):
                return {'ok': False, 'msg': '文件不存在'}
            ext = os.path.splitext(p)[1].lower().lstrip('.')
            if ext not in ('png', 'jpg', 'jpeg', 'webp', 'bmp'):
                return {'ok': False, 'msg': '仅支持 PNG/JPG/WEBP/BMP 图片'}
            if os.path.getsize(p) > Bridge.REF_IMAGE_MAX_MB * 1024 * 1024:
                return {'ok': False, 'msg': '图片实测 %.1fMB, 超过 %dMB 上限, 请压缩后再传'
                        % (os.path.getsize(p) / (1024 * 1024.0), Bridge.REF_IMAGE_MAX_MB)}
            import base64
            with open(p, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('ascii')
            try:
                r = self._api.image_ref_upload(b64)
            except ApiError as e:
                return {'ok': False, 'msg': str(e)}
            except KickedError:
                raise
            except Exception as e:  # noqa: BLE001 网络/超时统一友好提示
                return {'ok': False, 'msg': '图片上传失败: %s' % e.__class__.__name__}
            url = str((r or {}).get('url') or '').strip()
            if not url:
                # 没拿到直链 = 没真上传成功: 记失败, 不让界面把这一张算进成功数(P1-1)
                return {'ok': False, 'msg': '图片上传失败: 服务端未返回图片地址, 请重试'}
            ctx = self._dsd_ctx()
            ctx['up'][p] = url
            bridge_log('短剧向导图片已上传 %s' % os.path.basename(p))
            return {'ok': True, 'data': {'url': url,
                                        'file': str((r or {}).get('file') or ''),
                                        'uploaded': len(ctx['up'])}}
        return self._call(run)

    def dsd_points(self, kind: str, images: list, hint: str = '') -> dict:
        """第1步: 看图识别卖点(服务端不扣算力) → {points,charged,power_after,image_count}。

        2026-12-24(第四十八批):
          · P0-2 第1步的 hint 记进会话态 → 第2步 dsd_script 原样带上(原来整段丢掉)
          · P1-1 image_count = 这次**服务端实际采纳**的图片数(第2步同源复用)
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            k = str(kind or 'dsd').strip().lower()
            if k not in ('dsd', 'tds'):
                k = 'dsd'
            arr = [str(u or '').strip() for u in (images if isinstance(images, list) else [])
                   if str(u or '').strip()]
            # 只认 http(s) 直链(与服务端 DsdAi::cleanUrls 同口径)
            arr = [u for u in arr if u.lower().startswith('http')][:Bridge.DSD_MAX_IMAGES]
            if not arr:
                return {'ok': False, 'msg': '请先上传商品图/店铺图(最多 5 张)'}
            # 2026-12-25(第五十三批): hint 原来直接 [:200] 静默截断 →
            #   用户写的商品/线索后半段无声消失。现在超限**明确报错**。
            hint_s = str(hint or '').strip()
            if len(hint_s) > Bridge.DSD_MAX_HINT:
                return {'ok': False,
                        'msg': '商品/店铺信息 + 补充线索 + 口播人设 合计最多 '
                               + str(Bridge.DSD_MAX_HINT) + ' 字, 当前 ' + str(len(hint_s))
                               + ' 字 —— 请精简后再提交(不会自动截断)'}
            data = self._api.dsd_points(k, arr, hint_s)
            ctx = self._dsd_ctx()
            ctx['hint'][k] = hint_s        # 第2步要用(P0-2)
            ctx['imgs'][k] = list(arr)     # 本次真实采纳的图片(P1-1)
            bridge_log('短剧向导卖点识别[%s]: %d 字, 扣 %s'
                       % (k, len(str(data.get('points') or '')),
                          data.get('charged', 0)))
            data['image_count'] = len(arr)
            return {'ok': True, 'data': data}
        return self._call(run)

    def dsd_script(self, kind: str, points: str, industry: str = '', mode: str = '',
                   duration: int = 30, direction: str = '', image_count: int = 0,
                   hint: str = '') -> dict:
        """第2步: 生成短剧分镜脚本(按次扣费) → {shots[],charged,power_after}。

        2026-12-24(第四十八批):
          · P0-2 带上第1步的 hint(界面没显式传就用会话态里记住的那份)
          · P0-3 要点上限 800 字: 超限**明确报错**, 不再静默截断
          · P1-1 image_count 与第1步同源(真实成功上传数)
        """
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            pts = str(points or '').strip()
            if not pts:
                return {'ok': False, 'msg': '请先完成卖点识别或手动填写卖点'}
            if len(pts) > Bridge.DSD_MAX_POINTS:
                # P0-3: 原来 pts[:600] 静默截断 → 用户写的后半段无声消失,
                #       出片跟用户输入对不上。现在超限直接报错, 让客户自己精简。
                return {'ok': False, 'msg': '分镜要点最多 %d 字, 请精简后再生成'
                        % Bridge.DSD_MAX_POINTS}
            k = str(kind or 'dsd').strip().lower()
            if k not in ('dsd', 'tds'):
                k = 'dsd'
            try:
                dur = int(duration) if int(duration) in (15, 30, 45, 60) else 30
            except (TypeError, ValueError):
                dur = 30
            ctx = self._dsd_ctx()
            # 第1步的提示词(hint): 界面没显式传就用会话态里记住的(P0-2)
            hint_s = (str(hint or '').strip()
                      or str(ctx['hint'].get(k) or '').strip())[:200]
            # 2026-12-25(第五十三批): direction / industry 原来也是 [:N] 静默截断
            #   → 改成明确报错(第四十八批 P0-3 同一口径: 超限就报错, 不静默丢字)。
            ind_s = str(industry or '').strip()
            if len(ind_s) > Bridge.DSD_MAX_INDUSTRY:
                return {'ok': False,
                        'msg': '行业/品类最多 ' + str(Bridge.DSD_MAX_INDUSTRY)
                               + ' 字, 当前 ' + str(len(ind_s)) + ' 字 —— 请精简(不会自动截断)'}
            dir_s = str(direction or '').strip()
            if len(dir_s) > Bridge.DSD_MAX_DIRECTION:
                return {'ok': False,
                        'msg': '卖点方向 + 口播稿 合计最多 '
                               + str(Bridge.DSD_MAX_DIRECTION) + ' 字, 当前 '
                               + str(len(dir_s)) + ' 字 —— 请精简(不会自动截断)'}
            data = self._api.dsd_script({
                'kind': k, 'points': pts,
                'industry': ind_s, 'mode': str(mode or '')[:20],
                'duration': dur, 'direction': dir_s,
                'image_count': self._dsd_image_count(k, image_count),
                'hint': hint_s})
            bridge_log('短剧向导分镜[%s/%s]: %d 镜, 扣 %s'
                       % (k, mode, len(data.get('shots') or []), data.get('charged', 0)))
            return {'ok': True, 'data': data}
        return self._call(run)

    def dsd_to_sb(self, kind: str, title: str, shots: list, script_text: str = '',
                   ratio: str = '9:16') -> dict:
        """第3步A: AI 分镜一键落进分镜工作台(建作品+逐镜入库) → {id}。
        落库后即拥有逐镜生成视频/一键成片/剪映导出的完整能力。

        2026-12-24(第四十八批):
          · P0-4 source 按业务 kind 写 dsd/tds(探店作品原来被标成 dsd)
          · P0-1 **这一步不扣算力**(界面已白纸黑字承诺): 资产落库走本地推导,
            绝不再调 sb_ai_generate('assets_only')(那条路会真扣 T15_POWER_CANVAS)。
            工作台里用户自己点的 AI 生成仍然照常扣费 —— 区别只在**调用来源**。
          · P1-1 回传真实落库的参考图条数, 与上传成功数/展示数同源
        """
        def run():
            k = str(kind or 'dsd').strip().lower()
            if k not in ('dsd', 'tds'):
                k = 'dsd'
            # 2026-12-25(第五十三批): 画幅白名单 —— 非法值明确报错, 不静默回退
            ratio_s = str(ratio or '').strip()
            if ratio_s not in ('9:16', '16:9', '1:1'):
                return {'ok': False,
                        'msg': '画幅只能是 9:16 / 16:9 / 1:1, 当前是 '
                               + (ratio_s or '(空)') + ' —— 请重新选一个'}
            pid = self._sb.create_project(str(title or ('带货短剧' if k == 'dsd'
                                                        else '探店短剧')),
                                          str(script_text or ''), '',
                                          ratio_s, False, 0, k)
            rows = shots if isinstance(shots, list) else []
            n = 0
            refs = []
            for i, it in enumerate(rows):
                if not isinstance(it, dict):
                    continue
                try:
                    shot_refs = [str(x) for x in (it.get('refs') or [])
                                 if str(x or '').strip()][:9]
                    self._sb.add_shot(pid, {
                        'shotNo': '%02d' % (i + 1),
                        'size': str(it.get('size') or '中景'),
                        'duration': int(it.get('seconds') or 4),
                        'camera': '固定',
                        'description': str(it.get('scene') or ''),
                        'visual_prompt': str(it.get('scene') or ''),
                        'dialogue': str(it.get('voiceover') or ''),
                        # 商品/店铺图落 refs(2026-11-27): 不带图 → 分镜生成时商品不出镜
                        'refs': shot_refs,
                    })
                    n += 1
                    for x in shot_refs:
                        if x not in refs:
                            refs.append(x)
                except ValueError as e:  # 单镜超限不阻断整批
                    bridge_log('短剧向导分镜落库跳过第 %d 镜: %s' % (i + 1, e))
            if n == 0:
                self._sb.delete_project(pid)
                return {'ok': False, 'msg': '没有可入库的分镜数据'}
            bridge_log('短剧向导已落分镜工作台: 作品 #%d「%s」%d 镜' % (pid, title, n))
            # 2026-12-24(第四十八批) P0-1: 「保存到单集工作台」**不扣算力** ——
            #   分镜图是 dsd 自己生成好的(那一步已扣过), 这里只是搬数据 →
            #   资产走**本地推导**落库(_sb_auto_assets_local), 不调 AI 归纳,
            #   也就不会触发 sb_ai_generate('assets_only') 的算力扣费。
            #   ⚠ 不要再把这里改回 AI 自动归纳(会真扣 T15_POWER_CANVAS, 违背界面承诺)。
            assets = self._sb_auto_assets_local(pid, k, refs)
            return {'ok': True, 'msg': '已创建分镜作品(共 %d 镜)' % n,
                    'data': {'id': pid, 'shots': n, 'auto_assets': False,
                             'asset_mode': 'local', 'charged': 0,
                             'image_count': len(refs), 'assets': assets}}
        return self._call(run)

    def _sb_auto_assets_local(self, project_id: int, kind: str = 'dsd',
                              refs: list = None) -> dict:
        """本地推导资产并落库(**不调 AI, 不扣算力**) —— dsd/tds 搬运链路专用。

        2026-12-24(第四十八批) P0-1: 「保存到单集工作台」界面承诺不扣算力,
        而原来的 _sb_auto_assets_bg → sb_ai_generate('assets_only') 会真扣
        T15_POWER_CANVAS。这里改成纯本地推导:
          · 主体道具(商品/门店): 名字取业务主体, 描述/提示词取首镜画面,
            基准图直接用用户实拍图(有 image_path → 一键成片也不用再出这张资产图,
            省一次出图);
          · 角色: 只认分镜文案里**显式写出的 @名字**(模型写了才建, 不瞎猜)。
        落库结构与 AI 归纳版完全一致(同表同字段), 工作台里照常可见/可改。
        """
        out = {'props': 0, 'roles': 0, 'skipped': 0}
        try:
            shots = self._sb.list_shots(project_id)
        except Exception as e:  # noqa: BLE001 资产推导失败不阻断保存
            bridge_log('短剧向导本地资产推导失败(忽略): %s' % e)
            return out
        if not shots:
            return out
        sub = '商品' if kind == 'dsd' else '门店'
        desc = ''
        for s in shots:
            d = str(s.get('description') or '').strip()
            if d:
                desc = d
                break
        imgs = [str(x) for x in (refs or []) if str(x or '').strip()]
        try:
            self._sb.add_asset(project_id, 'prop', sub + '主体',
                               (desc or (sub + '主体'))[:400],
                               (desc or sub)[:600], imgs[0] if imgs else '')
            out['props'] += 1
        except ValueError as e:
            bridge_log('短剧向导本地资产落库跳过(%s主体): %s' % (sub, e))
            out['skipped'] += 1
        for name in self._dsd_ref_names(shots):
            try:
                self._sb.add_asset(project_id, 'role', name, name[:400], name[:600])
                out['roles'] += 1
            except ValueError:
                out['skipped'] += 1
        bridge_log('短剧向导本地资产落库: 作品 #%d 道具 %d 角色 %d(未扣算力)'
                   % (project_id, out['props'], out['roles']))
        return out

    @staticmethod
    def _dsd_ref_names(shots: list) -> list:
        """从分镜文案里挑出显式写出的 @资产名(模型写了才有, 不猜)。"""
        import re
        names = []
        for s in shots or []:
            if not isinstance(s, dict):
                continue
            txt = '%s %s' % (str(s.get('description') or ''),
                             str(s.get('dialogue') or ''))
            for m in re.finditer(r'@([^\s@,，。;；!！?？、:："\'()（）]{1,30})', txt):
                nm = m.group(1).strip()
                if nm and nm not in names:
                    names.append(nm)
        return names[:10]

    # ═══════════════════════════════════════════════════════════════

    # ═══════════════════════════════════════════════════════════════
    # 带货/探店短剧 第二代(2026-12-25): 批量队列 / 生成历史 / txt 导出
    #   队列: 一次多张素材 → 每张素材一项; 前端串行跑(AI 两步), 桥端留底
    #         (可取消 / 可单条重试 / 进度可查)
    #   历史: 生成过的「卖点 + 分镜」存档, 可按 kind 筛, 可打开 / 重试 / 删除
    #   导出: 卖点 + 分镜 + 口播稿 → txt, 落本机下载目录(downloads/dsd/)
    # ⚠ 本段**不调任何云端接口, 不扣算力** —— AI 两步(识别卖点 / 生成分镜)
    #   仍由前端走既有的 dsd_points / dsd_script, 口径与第四十八批完全一致。
    # ⚠ 不碰第四十八批的 4 个 P0: 落库仍走 _sb_auto_assets_local(不扣算力);
    #   hint 第 9 参仍透传; 卖点 800 字上限仍明确报错; source 仍按 kind 写。
    # ═══════════════════════════════════════════════════════════════

    #: 第 9 参 hint 的字数上限(商品名/价格/地址/链接/线索/口播人设 合计)
    DSD_MAX_HINT = 200
    #: 第 6 参 direction 的字数上限(卖点方向 + 口播稿 + 画幅提示 合计)
    DSD_MAX_DIRECTION = 200
    #: 行业/品类 字数上限(与服务端 DsdAi::script 的 mb_substr 一致)
    DSD_MAX_INDUSTRY = 30

    def dsd_batch_enqueue(self, kind: str, items: list, params: dict = None) -> dict:
        """建一个批量队列(只排队, 不跑 AI —— 排队本身不扣算力)。

        items 每项 = 一个素材单元: {image(本机路径), remote(ai_ref 直链), label}。
        返回 {batch: {...}, jobs: [...]}。
        """
        def run():
            k = 'tds' if str(kind or '').strip().lower() == 'tds' else 'dsd'
            p = params if isinstance(params, dict) else {}
            arr = [x for x in (items if isinstance(items, list) else [])
                   if isinstance(x, dict)]
            # 一批最多 DSD_MAX_IMAGES 个素材(与服务端 DsdAi::cleanUrls 同口径)
            arr = arr[:Bridge.DSD_MAX_IMAGES]
            if not arr and not str(p.get('points') or '').strip():
                return {'ok': False, 'msg': '没有可排队的素材 —— 先上传图片, 或手填卖点'}
            st = self._dsd_batch.create_batch(k, arr, p)
            return {'ok': True, 'data': st}
        return self._call(run)

    def dsd_batch_item_done(self, batch_id: int, job_id: int, points: str = '',
                            shots: list = None, charged=0, title: str = '') -> dict:
        """一项跑完(成功): 落队列终态 + 记一条历史。"""
        def run():
            bid = int(batch_id or 0)
            jid = int(job_id or 0)
            st = self._dsd_batch.get_batch(bid)
            if not st.get('batch'):
                return {'ok': False, 'msg': '队列不存在'}
            job = next((x for x in st['jobs'] if int(x.get('id') or 0) == jid), None)
            if not job:
                return {'ok': False, 'msg': '队列里没有这一项'}
            rows = [x for x in (shots if isinstance(shots, list) else [])
                    if isinstance(x, dict)]
            p = st['batch'].get('params') or {}
            hid = self._dsd_batch.add_history(
                st['batch'].get('kind') or 'dsd', points, rows, p,
                title or str(p.get('title') or ''), str(job.get('image') or ''))
            self._dsd_batch.set_job_history(jid, int(hid.get('id') or 0))
            job2 = self._dsd_batch.finish_job(jid, 'done', points=points,
                                              shots=rows, charged=charged)
            return {'ok': True, 'data': {'job': job2, 'history_id': int(hid.get('id') or 0)}}
        return self._call(run)

    def dsd_batch_item_failed(self, batch_id: int, job_id: int, error: str = '') -> dict:
        """一项失败: 落队列终态(可单条重试)。"""
        def run():
            jid = int(job_id or 0)
            job = self._dsd_batch.finish_job(jid, 'failed', error=str(error or '失败'))
            if not job:
                return {'ok': False, 'msg': '队列里没有这一项'}
            return {'ok': True, 'data': {'job': job}}
        return self._call(run)

    def dsd_batch_cancel(self, batch_id: int) -> dict:
        """取消队列: 待跑项直接作废, 已经在跑的那条跑完就停。"""
        def run():
            r = self._dsd_batch.cancel_batch(int(batch_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '队列不存在'}
            return {'ok': True, 'data': r}
        return self._call(run)

    def dsd_batch_retry(self, batch_id: int, job_id: int) -> dict:
        """单条重试: 把一项重置成待跑(失败的 / 已取消的都能重来)。"""
        def run():
            r = self._dsd_batch.retry_job(int(batch_id or 0), int(job_id or 0))
            if not r.get('ok'):
                return {'ok': False, 'msg': r.get('msg') or '重置失败'}
            return {'ok': True, 'data': r}
        return self._call(run)

    def dsd_batch_status(self, batch_id: int) -> dict:
        """查队列状态(进度可见)。"""
        def run():
            st = self._dsd_batch.get_batch(int(batch_id or 0))
            if not st.get('batch'):
                return {'ok': False, 'msg': '队列不存在'}
            return {'ok': True, 'data': st}
        return self._call(run)

    def dsd_batch_clear(self, batch_id: int) -> dict:
        """删掉一个队列(连同它的项)。"""
        def run():
            return {'ok': True, 'data': self._dsd_batch.delete_batch(int(batch_id or 0))}
        return self._call(run)

    def dsd_history_list(self, kind: str = '') -> dict:
        """生成历史(kind 传 dsd / tds / '' = 全部), 可按 kind 筛。"""
        def run():
            k = str(kind or '').strip().lower()
            rows = self._dsd_batch.list_history(k if k in ('dsd', 'tds') else '')
            return {'ok': True, 'data': {'items': rows,
                                        'session_id': self._dsd_batch.session_id}}
        return self._call(run)

    def dsd_history_delete(self, history_id: int) -> dict:
        """删一条历史。"""
        def run():
            r = self._dsd_batch.delete_history(int(history_id or 0))
            return {'ok': bool(r.get('ok')), 'msg': '' if r.get('ok') else '历史不存在',
                    'data': r}
        return self._call(run)

    def dsd_export_txt(self, kind: str, title: str, points: str, shots: list,
                       params: dict = None) -> dict:
        """导出「卖点 + 分镜 + 口播稿」成 txt, 落本机下载目录(不扣算力)。"""
        def run():
            k = 'tds' if str(kind or '').strip().lower() == 'tds' else 'dsd'
            rows = [x for x in (shots if isinstance(shots, list) else [])
                    if isinstance(x, dict)]
            if not rows:
                return {'ok': False, 'msg': '没有分镜可以导出'}
            txt = dsd_batch_mod.export_text(k, title, points, rows, params)
            out_dir = os.path.join(paths.downloads_dir(), 'dsd')
            try:
                os.makedirs(out_dir, exist_ok=True)
            except Exception as e:      # noqa: BLE001 建不了目录就报错, 不静默
                return {'ok': False, 'msg': '建导出目录失败: %s' % e}
            fname = '%s_%s.txt' % (dsd_batch_mod.safe_filename(title or '短剧分镜'),
                                   time.strftime('%Y%m%d_%H%M%S'))
            dst = os.path.join(out_dir, fname)
            try:
                with open(dst, 'w', encoding='utf-8') as fh:
                    fh.write(txt)
                    fh.flush()
                    os.fsync(fh.fileno())
            except Exception as e:      # noqa: BLE001
                return {'ok': False, 'msg': '写文件失败: %s' % e}
            bridge_log('短剧向导已导出 txt: %s' % dst)
            return {'ok': True, 'msg': '已导出到本机下载目录',
                    'data': {'path': dst, 'dir': out_dir, 'bytes': len(txt)}}
        return self._call(run)

    # 短剧/漫剧制作(2026-11-19, JingpinAI 3.3.0 同源移植): js_api 接口面
    # 小说创作(nv_*) + 漫剧风格预设(manga_*) + 全局素材库(al_*)。
    # 编排推进在 NovelOrch(队列终态经 _on_task_finish 按 novel_role 路由);
    # 大纲/正文走 chat 队列复用现役豆包引擎纯本地执行 —— 与剧本模式同口径:
    # 这里只做 会员闸+参数整形+异常转msg, 存储细节全在 NovelStore/AssetLibrary。
    # ═══════════════════════════════════════════════════════════════

    @staticmethod
    def _nv_fields(fields) -> dict:
        """pywebview 传参整形: JS 端编辑面板传来的对象归一成白名单 dict。"""
        if not isinstance(fields, dict):
            return {}
        allow = {'title', 'protagonist', 'personality', 'worldview',
                 'conflict', 'style_pref', 'genre', 'blueprint'}
        return {str(k): fields[k] for k in allow if k in fields}

    # ── 小说 CRUD(纯本地不设闸) ──
    def nv_novels(self) -> dict:
        def run():
            return self._script_exec(
                lambda: {'list': self._novel.store.list_novels()})
        return self._call(run)

    def nv_detail(self, novel_id) -> dict:
        def run():
            def _d():
                nid = int(novel_id or 0)
                nv = self._novel.store.get_novel(nid)
                if not nv:
                    raise ValueError('小说不存在')
                return {'novel': nv, 'chapters': self._novel.store.list_chapters(nid),
                        'stats': self._novel.store.novel_stats(nid),
                        'options': self._novel.store.options(nid)}
            return self._script_exec(_d)
        return self._call(run)

    def nv_create(self, title: str, protagonist: str = '', personality: str = '',
                  worldview: str = '', conflict: str = '', style_pref: str = '',
                  genre: str = '') -> dict:
        def run():
            nid = self._novel.create_novel(
                str(title or ''), protagonist=str(protagonist or ''),
                personality=str(personality or ''), worldview=str(worldview or ''),
                conflict=str(conflict or ''), style_pref=str(style_pref or ''),
                genre=str(genre or ''))
            return {'ok': True, 'msg': '小说已创建', 'data': {'id': nid}}
        return self._call(run)

    def nv_update(self, novel_id, fields) -> dict:
        def run():
            kw = self._nv_fields(fields)
            if not kw:
                return {'ok': False, 'msg': '没有可更新的字段'}
            self._novel.store.update_novel(int(novel_id or 0), **kw)
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def nv_delete(self, novel_id) -> dict:
        def run():
            nid = int(novel_id or 0)
            n = self._novel.delete_novel(nid)
            bridge_log('小说 #%d 已删除(连带 %d 章)' % (nid, n))
            return {'ok': True, 'msg': '小说已删除', 'data': {'deleted_chapters': n}}
        return self._call(run)

    # ── 大纲蓝图(联网 chat → 会员闸) ──
    def _doubao_gate(self) -> str:
        """短剧/漫剧正文类动作的豆包号闸(与豆包对话同口径: 无号直接拦)。"""
        try:
            if not doubao_auth.list_accounts():
                return '请先在「豆包账号」扫码登录豆包账号后再使用短剧/漫剧生成'
        except Exception:  # noqa: BLE001
            pass
        return ''

    def nv_start_blueprint(self, novel_id, chapter_count=12, force=False,
                           account_key: str = '', auto_body: bool = True) -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            deny = self._doubao_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            r = self._novel.start_blueprint(int(novel_id or 0),
                                            int(chapter_count or 12),
                                            bool(force), str(account_key or ''),
                                            bool(auto_body))
            return dict(r, msg='大纲生成已入队, 在豆包里排队执行中'
                             + ('(完成后自动逐章写正文)' if auto_body else ''))
        return self._call(run)

    def nv_reparse_blueprint(self, novel_id) -> dict:
        """从已留档的蓝图全文重新解析章节(手动改完蓝图/解析失败重试)。"""
        def run():
            r = self._novel.reparse_blueprint(int(novel_id or 0))
            return dict(r, msg='蓝图已重新解析')
        return self._call(run)

    def nv_save_blueprint(self, novel_id, blueprint: str, parse=True) -> dict:
        """手动编辑蓝图保存; parse=True 时顺带按章头格式重建章节列表(正文保留)。"""
        def run():
            nid = int(novel_id or 0)
            if not self._novel.store.get_novel(nid):
                raise ValueError('小说不存在')
            self._novel.store.update_novel(nid, blueprint=str(blueprint or ''))
            if parse:
                self._novel.reparse_blueprint(nid)
            return {'ok': True, 'msg': '蓝图已保存'}
        return self._call(run)

    # ── 章节正文(联网 chat → 会员闸) ──
    def nv_add_chapter(self, novel_id, title: str, outline: str = '') -> dict:
        def run():
            cid = self._novel.store.add_chapter(int(novel_id or 0),
                                                str(title or ''), str(outline or ''))
            return {'ok': True, 'msg': '章节已添加', 'data': {'id': cid}}
        return self._call(run)

    def nv_update_chapter(self, chapter_id, fields) -> dict:
        def run():
            if not isinstance(fields, dict):
                return {'ok': False, 'msg': '参数错误'}
            allow = {'title', 'outline', 'content', 'status', 'error'}
            kw = {str(k): fields[k] for k in allow if k in fields}
            if not kw:
                return {'ok': False, 'msg': '没有可更新的字段'}
            self._novel.store.update_chapter(int(chapter_id or 0), **kw)
            return {'ok': True, 'msg': '已保存'}
        return self._call(run)

    def nv_delete_chapter(self, chapter_id) -> dict:
        def run():
            self._novel.store.delete_chapter(int(chapter_id or 0))
            return {'ok': True, 'msg': '章节已删除'}
        return self._call(run)

    def nv_start_chapter(self, chapter_id, account_key: str = '') -> dict:
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            deny = self._doubao_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            r = self._novel.start_chapter(int(chapter_id or 0), str(account_key or ''))
            return dict(r, msg='章节正文生成已入队')
        return self._call(run)

    def nv_start_all_chapters(self, novel_id, account_key: str = '') -> dict:
        """批量逐章(串行自动续章, 失败即停)。"""
        def run():
            deny = self._script_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            deny = self._doubao_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            r = self._novel.start_all_chapters(int(novel_id or 0), str(account_key or ''))
            return dict(r, msg='批量逐章已启动, 完成一章自动接下一章')
        return self._call(run)

    def nv_cancel_auto(self, novel_id) -> dict:
        def run():
            r = self._novel.cancel_auto(int(novel_id or 0))
            return dict(r, msg='已停止自动续章')
        return self._call(run)

    # ── 出口: docx 导出 / 转漫剧分镜作品 ──
    def nv_export_docx(self, novel_id) -> dict:
        """纯本地零依赖 Word 导出(落 data/downloads/novel/)。"""
        def run():
            r = self._novel.export_docx(int(novel_id or 0))
            return dict(r, msg='已导出 Word')
        return self._call(run)

    def nv_compose_script(self, novel_id, chapter_ids=None) -> dict:
        """选定章节拼接成漫剧剧本文案(前端预览用)。"""
        def run():
            ids = chapter_ids if isinstance(chapter_ids, list) else None
            return self._novel.compose_script_text(int(novel_id or 0), ids)
        return self._call(run)

    def nv_to_storyboard(self, novel_id, chapter_ids=None, title: str = '',
                         preset_key: str = '', style_custom: str = '') -> dict:
        """一键转漫剧: 小说章节正文 → 新建分镜作品(source='manga'), 风格由
        漫剧预设+自定义备注合成 → 落 sb_projects.style, 逐镜生成时自动拼提示词。"""
        def run():
            nid = int(novel_id or 0)
            r = self._novel.compose_script_text(nid, chapter_ids)
            pname = self._novel.store.get_novel(nid)['title']
            style = manga_presets.compose_style(preset_key, style_custom)
            pid = self._sb.create_project(
                str(title or '')[:60] or '%s·漫剧' % str(pname or '未命名'),
                r['script_text'], style=style, ratio='9:16', black_first=False,
                source='manga')
            note = ', 附带截断说明' if r.get('truncated') else ''
            bridge_log('小说 #%d 已转漫剧分镜作品 #%d(%d 章%s)'
                       % (nid, pid, r.get('chapters') or 0, note))
            return {'ok': True, 'msg': '已转漫剧作品, 请到「短剧/漫剧」分镜页继续',
                    'data': {'project_id': pid, 'chapters': r.get('chapters') or 0,
                             'truncated': bool(r.get('truncated'))}}
        return self._call(run)

    # ── 漫剧风格预设(JingpinAI 风格库同源) ──
    def manga_presets(self) -> dict:
        def run():
            return self._script_exec(lambda: {'list': manga_presets.PRESETS})
        return self._call(run)

    # ── 全局素材库(al_*): 跨作品角色/场景/道具复用 ──
    def al_list(self, kind: str = '', search: str = '', work: str = '') -> dict:
        """素材列表。work: ''=全部 / 'none'=未归档 / 'sb:12'=某个剧本。"""
        def run():
            # 2026-12-23(第三十四批): _script_exec 的返回是 {'ok':..,'data':{...}},
            #   素材在 data.list 里 —— 原来直接取 rows['list'] 恒为空, 剧本资产库
            #   右栏永远显示"素材库还是空的"(第三十三批加 work 参数时带进来的)。
            res = self._script_exec(
                lambda: {'list': self._assets.list_all(str(kind or ''),
                                                       str(search or ''),
                                                       work=str(work or ''))})
            if not res.get('ok'):
                return res          # 业务错误原样回给界面, 别吞成空列表
            lst = ((res.get('data') or {}).get('list')) or []
            for r in lst:
                wid = int(r.get('work_id') or 0)
                r['work_key'] = ('%s:%d' % (r.get('work_kind') or '', wid)) if wid else ''
            return {'ok': True, 'data': {'list': lst}}
        return self._call(run)

    def al_works(self) -> dict:
        """剧本资产库的"剧本列表"(2026-12-23 第三十三批)。

        客户要的是「先选剧本 → 看/改这个剧本里的参考图和资产」, 所以这里给出
        能挂资产的剧本清单: 分镜作品(每一部剧的每一集都是一个作品) + 库里
        已有归属的其它分组。清单本身不耗算力、不调云端。
        """
        def run():
            out = []
            try:
                projs = self._sb.list_projects(limit=200)
            except Exception:  # noqa: BLE001
                projs = []
            for p in projs:
                pid = int(p.get('id') or 0)
                if not pid:
                    continue
                out.append({'key': 'sb:%d' % pid, 'kind': 'sb', 'id': pid,
                            'title': str(p.get('title') or ('作品 %d' % pid)),
                            'count': self._assets.count_by_work('sb', pid),
                            'shot_count': int(p.get('shot_count') or 0)})
            try:
                groups = self._assets.work_groups()
            except Exception:  # noqa: BLE001
                groups = []
            for g in groups:
                wk = str(g.get('work_kind') or '')
                if wk in ('', 'sb'):
                    continue      # sb 的已经在作品清单里了
                out.append({'key': '%s:%s' % (wk, g.get('work_id') or 0),
                            'kind': wk, 'id': int(g.get('work_id') or 0),
                            'title': str(g.get('work_title') or ('剧本 %s' % g.get('work_id'))),
                            'count': int(g.get('cnt') or 0),
                            'shot_count': 0})
            total = 0
            none_cnt = 0
            try:
                total = len(self._assets.list_all('', '', 500))
                none_cnt = len(self._assets.list_all('', '', 500, work='none'))
            except Exception:  # noqa: BLE001
                pass
            return {'ok': True, 'data': {'list': out, 'total': total,
                                        'none': none_cnt}}
        return self._call(run)

    def al_save(self, kind: str, name: str, description: str = '',
                visual_prompt: str = '', image_path: str = '',
                work: str = '') -> dict:
        """新增素材。work='sb:12' → 归到这个剧本名下(第三十三批)。"""
        def run():
            wk, wid, wtitle = self._al_work(work)
            aid = self._assets.upsert(kind=str(kind or 'role'), name=str(name or ''),
                                      description=str(description or ''),
                                      visual_prompt=str(visual_prompt or ''),
                                      image_path=str(image_path or ''),
                                      source='manual', work_id=wid, work_kind=wk,
                                      work_title=wtitle)
            return {'ok': True, 'msg': '素材已入库', 'data': {'id': aid}}
        return self._call(run)

    def _al_work(self, work: str) -> tuple:
        """work 串 'sb:12' → (kind, id, title); 认不出来的返回空(未归档)。"""
        w = str(work or '').strip()
        if not w or w == 'none' or ':' not in w:
            return ('', 0, '')
        wk, _, wid = w.partition(':')
        try:
            i = int(wid or 0)
        except Exception:  # noqa: BLE001
            return ('', 0, '')
        if not i:
            return ('', 0, '')
        title = ''
        try:
            p = self._sb.get_project(i) or {}
            title = str(p.get('title') or '')
        except Exception:  # noqa: BLE001 作品没了也照样归属
            title = ''
        return (wk, i, title)

    def al_update(self, asset_id, fields) -> dict:
        def run():
            f = fields if isinstance(fields, dict) else {}
            old = self._assets.get(int(asset_id or 0)) or {}
            wk, wid, wtitle = str(old.get('work_kind') or ''), int(old.get('work_id') or 0), \
                str(old.get('work_title') or '')
            if 'work' in f:      # 改了归属 → 跟着改
                wk, wid, wtitle = self._al_work(f.get('work'))
            aid = self._assets.upsert(
                asset_id=int(asset_id or 0),
                kind=str(f.get('kind') or 'role'), name=str(f.get('name') or ''),
                description=str(f.get('description') or ''),
                visual_prompt=str(f.get('visual_prompt') or ''),
                image_path=str(f.get('image_path') or ''),
                work_id=wid, work_kind=wk, work_title=wtitle)
            return {'ok': True, 'msg': '已保存', 'data': {'id': aid}}
        return self._call(run)

    def al_delete(self, asset_id) -> dict:
        def run():
            ok = self._assets.delete(int(asset_id or 0))
            return {'ok': bool(ok), 'msg': '已删除' if ok else '素材不存在'}
        return self._call(run)

    def al_pick_image(self, asset_id=0, kind: str = 'role', name: str = '') -> dict:
        """文件对话框选本地图入库/换图(单张)。asset_id>0 = 给已有素材换图。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            types = ('图片文件 (*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp)',
                     '所有文件 (*.*)')
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False, file_types=types)
            except Exception as e:  # noqa: BLE001 取消按空选处理
                bridge_log('素材库选图对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择图片', 'data': {'path': ''}}
            aid = self._assets.save_image(
                str(kind or 'role'), str(name or '') or
                os.path.splitext(os.path.basename(p))[0], p, source='local')
            item = self._assets.get(aid)
            return {'ok': True, 'msg': '图片已入库', 'data': {'id': aid, 'item': item}}
        return self._call(run)

    def al_import_local(self, kind: str = 'role') -> dict:
        """本地多选图片批量入库(名称取文件名, 后续可编辑补描述/提示词)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            types = ('图片文件 (*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp)',
                     '所有文件 (*.*)')
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=True, file_types=types)
            except Exception as e:  # noqa: BLE001 取消按空选处理
                bridge_log('素材库批量导入对话框异常(按取消处理): %s' % e)
                res = None
            paths_ = res if isinstance(res, (list, tuple)) else ([res] if res else [])
            paths_ = [str(p) for p in (paths_ or []) if p and os.path.isfile(str(p))]
            if not paths_:
                return {'ok': True, 'msg': '未选择图片', 'data': {'count': 0}}
            n = self._assets.import_local(paths_, str(kind or 'role'))
            bridge_log('素材库本地导入: %d/%d 张(kind=%s)' % (n, len(paths_), kind))
            return {'ok': True, 'msg': '已导入 %d 张素材' % n, 'data': {'count': n}}
        return self._call(run)

    def al_pull_from_project(self, project_id) -> dict:
        """分镜作品资产 → 素材库批量收藏(同名同类型只更新不重复建)。

        2026-12-23(第三十三批): 收藏时记下"属于哪个剧本/作品", 这样剧本资产库里
        就能按剧本分组看。
        """
        def run():
            pid = int(project_id or 0)
            assets = self._sb.list_assets(pid)
            title = ''
            try:
                title = str((self._sb.get_project(pid) or {}).get('title') or '')
            except Exception:  # noqa: BLE001
                title = ''
            n = 0
            for a in assets:
                try:
                    self._assets.save_from_sb_asset(a, work_id=pid, work_title=title)
                    n += 1
                except ValueError:  # 名称空/超限跳过, 不中断整批
                    continue
            bridge_log('分镜作品 #%d 资产已收藏入素材库: %d/%d 条' % (pid, n, len(assets)))
            return {'ok': True, 'msg': '已收藏 %d 条素材到《%s》' % (n, title or ('作品 %d' % pid)),
                    'data': {'count': n, 'total': len(assets), 'work': 'sb:%d' % pid}}
        return self._call(run)

    # ── 全局素材库出基准图(2026-12-22 第二十一批) ──
    def _lib_asset_img_prompt(self, asset: dict) -> str:
        """素材库条目 → 基准图提示词(与作品资产同一套类型口径)。

        素材库是全站级的, 没有作品风格/提示词模板上下文, 所以只带类型前缀 +
        资产自己的描述 + 结尾出图约束 —— 与作品资产那条路保持同一套口径。
        """
        base = str(asset.get('visual_prompt') or asset.get('description') or '').strip()
        kind = str(asset.get('kind') or 'role')
        prefix = {'role': '角色基准图: 单人角色设定图, ',
                  'scene': '场景基准图: 环境全景, 空镜无人物主体, ',
                  'prop': '道具基准图: 单件道具设定图, '}.get(kind, '')
        if prefix and not base.startswith(prefix.strip()[:4]):
            base = prefix + base
        base = base.strip()
        if base and '不要出现字幕' not in base:
            base += '。单张静态画面, 构图完整, 高清细节, 不要出现字幕或水印'
        return base[:3000]

    def _enqueue_lib_asset_img(self, asset: dict) -> int:
        """素材库条目基准图 → ai_image 队列(异步, 不占豆包账号)。"""
        aid = int(asset.get('id') or 0)
        prompt = self._lib_asset_img_prompt(asset)
        ratio = sb_orch_mod.ASSET_IMG_RATIO.get(str(asset.get('kind') or 'role'), '1:1')
        params = {'ratio': ratio,
                  'dest_dir': self._assets.img_dir,
                  'sb_role': 'lib_asset_image', 'sb_lib_asset_id': aid}
        tid = self._queue.add_task('ai_image', prompt, '', params)
        self._assets.mark_img_queued(aid, tid)
        bridge_log('素材 @%s 基准图 → 任务 #%d' % (asset.get('name'), tid))
        return tid

    def al_gen_asset_image(self, asset_id) -> dict:
        """素材库单条补基准图(2026-12-22 第二十一批): 异步 ai_image 队列, 按张扣算力。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            aid = int(asset_id or 0)
            item = self._assets.get(aid)
            if not item:
                return {'ok': False, 'msg': '素材不存在'}
            if int(item.get('img_task_id') or 0):
                return {'ok': False, 'msg': '该素材基准图正在生成中, 请稍候'}
            if str(item.get('image_path') or '').strip():
                return {'ok': True, 'msg': '该素材已有基准图'}
            if not (item.get('visual_prompt') or item.get('description') or '').strip():
                return {'ok': False, 'msg': '请先填写视觉提示词或描述, 再生成基准图'}
            try:
                tid = self._enqueue_lib_asset_img(item)
            except Exception as e:  # noqa: BLE001
                return {'ok': False, 'msg': '入队失败: %s' % str(e)[:80]}
            self._push('sb_event', {'event': 'lib_asset_image_queued',
                                    'asset_id': aid, 'count': 1})
            return {'ok': True, 'msg': '基准图任务 #%d 已加入队列' % tid,
                    'data': {'task_id': tid}}
        return self._call(run)

    def al_gen_asset_images(self) -> dict:
        """素材库一键补齐基准图(2026-12-22 第二十一批): 只补没图/不在途/有提示词的。"""
        def run():
            deny = self._sb_gate()
            if deny:
                return {'ok': False, 'msg': deny}
            rows = self._assets.list_all()
            inflight = [a for a in rows if int(a.get('img_task_id') or 0)]
            pending = [a for a in rows
                       if not str(a.get('image_path') or '').strip()
                       and not int(a.get('img_task_id') or 0)
                       and (a.get('visual_prompt') or a.get('description') or '').strip()]
            if not pending:
                if inflight:
                    return {'ok': True,
                            'msg': '还有 %d 张基准图正在生成中, 请稍候' % len(inflight),
                            'data': {'queued': 0, 'inflight': len(inflight)}}
                return {'ok': True, 'msg': '所有素材都已有基准图', 'data': {'queued': 0}}
            pending = pending[:sb_orch_mod.ASSET_IMG_BUDGET]
            queued = 0
            for a in pending:
                try:
                    self._enqueue_lib_asset_img(a)
                    queued += 1
                except Exception as e:  # noqa: BLE001 单个入队失败不拦其余
                    bridge_log('素材 @%s 基准图入队失败: %s' % (a.get('name'), e))
            self._push('sb_event', {'event': 'lib_asset_image_queued', 'count': queued})
            msg = '已加入队列 %d 张素材基准图' % queued
            todo = [a for a in rows
                    if not str(a.get('image_path') or '').strip()
                    and not int(a.get('img_task_id') or 0)
                    and (a.get('visual_prompt') or a.get('description') or '').strip()]
            if len(todo) > len(pending):
                msg += '(共需 %d 张, 本次上限 %d 张, 还差 %d 张 —— 出完后点一次即可续补)' \
                       % (len(todo), sb_orch_mod.ASSET_IMG_BUDGET,
                          len(todo) - len(pending))
            return {'ok': queued > 0, 'msg': msg,
                    'data': {'queued': queued, 'inflight': len(inflight),
                             'todo': len(todo), 'left': max(0, len(todo) - len(pending))}}
        return self._call(run)

    def al_attach_to_project(self, project_id, asset_ids) -> dict:
        """素材库 → 分镜作品批量导入(2026-11-26 角色卡系统闭环): 勾选素材库条目
        落成作品资产, 图随条目走(复制进作品侧, 素材库删除不影响已导入作品)。
        同名同类型已存在则跳过(与 AI 资产落库同口径, 不覆盖已挑定的形象图)。"""
        def run():
            pid = int(project_id or 0)
            proj = self._sb.get_project(pid)
            if not proj:
                return {'ok': False, 'msg': '作品不存在'}
            ids = []
            if isinstance(asset_ids, list):
                for v in asset_ids:
                    try:
                        ids.append(int(v))
                    except (TypeError, ValueError):
                        continue
            if not ids:
                return {'ok': False, 'msg': '请先勾选要导入的素材'}
            added = dup = miss = 0
            for aid in ids:
                a = self._assets.get(aid)
                if not a:
                    miss += 1
                    continue
                img = str(a.get('image_path') or '')
                if img and os.path.isfile(img):
                    # 复制进作品侧目录(downloads/sb_assets/p{pid}/), 作品资产持有独立副本
                    pdir = os.path.join(paths.downloads_dir(), 'sb_assets', 'p%d' % pid)
                    try:
                        os.makedirs(pdir, exist_ok=True)
                        dst = os.path.join(
                            pdir, 'asset_%d_%d%s' % (aid, int(time.time()),
                                                     os.path.splitext(img)[1] or '.png'))
                        shutil.copyfile(img, dst)
                        img = dst
                    except OSError as e:
                        bridge_log('素材库导入 #%d 复制图失败(引用原路径): %s' % (aid, e))
                try:
                    self._sb.add_asset(pid, str(a.get('kind') or 'role'),
                                       str(a.get('name') or ''),
                                       str(a.get('description') or ''),
                                       str(a.get('visual_prompt') or ''), img)
                    added += 1
                except ValueError:
                    dup += 1   # 同名同类型: 跳过不覆盖
            msg = '已导入 %d 条' % added
            if dup:
                msg += '; %d 条同名跳过' % dup
            if miss:
                msg += '; %d 条已失效' % miss
            if added:
                self._push('sb_event', {'event': 'assets_imported',
                                        'project_id': pid, 'count': added})
            bridge_log('素材库 → 分镜作品 #%d: +%d dup=%d miss=%d' % (pid, added, dup, miss))
            return {'ok': added > 0, 'msg': msg, 'data': {'added': added, 'dup': dup}}
        return self._call(run)

    # ═══════════════════════════════════════════════════════════════
    # 漫剧/短剧四步工作台(2026-12-24): ①全剧资产 ②15秒分镜 ③逐镜视频
    # ④本机拼接。编排全在 MdOrch(md_orch), 队列终态经 _on_task_finish
    # 按 md_role 路由回灌; 这里只做参数整形 + 异常转 msg(与 nv_* 同口径)。
    # ═══════════════════════════════════════════════════════════════

    @staticmethod
    def _md_opts(opts) -> dict:
        """pywebview 传参整形: JS 端可能传 null/undefined, 一律归一 dict。"""
        return opts if isinstance(opts, dict) else {}

    @staticmethod
    def _md_ids(lst) -> list:
        """JS 端 id 数组整形: 过滤非数字归一 int。"""
        if not isinstance(lst, list):
            return []
        out = []
        for v in lst:
            try:
                out.append(int(v))
            except (TypeError, ValueError):
                continue
        return out

    def md_overview(self) -> dict:
        def run():
            return self._script_exec(self._md.md_overview)
        return self._call(run)

    def md_project_create(self, title: str, text: str = '', novel_id=0,
                          style_key: str = 'real', style_prompt: str = '',
                          ratio: str = '9:16', chapter_ids=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_project_create(
                str(title or ''), text=str(text or ''), novel_id=int(novel_id or 0),
                style_key=str(style_key or 'real'), style_prompt=str(style_prompt or ''),
                ratio=str(ratio or '9:16'), chapter_ids=self._md_ids(chapter_ids)))
        return self._call(run)

    def md_project_create_file(self, path: str, title: str = '',
                               style_key: str = 'real', style_prompt: str = '',
                               ratio: str = '9:16') -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_project_create_file(
                str(path or ''), title=str(title or ''),
                style_key=str(style_key or 'real'), style_prompt=str(style_prompt or ''),
                ratio=str(ratio or '9:16')))
        return self._call(run)

    def md_pick_script_file(self) -> dict:
        """选一个剧本文本文件(.txt/.md), 只回路径, 解析交给 md_project_create_file。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False,
                    file_types=('文本文件 (*.txt;*.md)', '所有文件 (*.*)'))
            except Exception as e:  # noqa: BLE001 取消按空处理
                bridge_log('剧本文件对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择文件', 'data': {'path': ''}}
            return {'ok': True, 'data': {'path': p}}
        return self._call(run)

    def md_project_detail(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_project_detail(int(pid or 0)))
        return self._call(run)

    def md_project_update(self, pid, fields) -> dict:
        def run():
            f = fields if isinstance(fields, dict) else {}
            return self._script_exec(lambda: self._md.md_project_update(int(pid or 0), **f))
        return self._call(run)

    def md_project_delete(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_project_delete(int(pid or 0)))
        return self._call(run)

    # ── Step1 全剧资产 ──
    def md_assets_start(self, pid, mode: str = 'cloud', opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_assets_start(
                int(pid or 0), str(mode or 'cloud'), self._md_opts(opts)))
        return self._call(run)

    def md_assets_stop(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_assets_stop(int(pid or 0)))
        return self._call(run)

    def md_assets_lib_sync(self, pid) -> dict:
        """工作台资产 → 全局素材库(md_assets → lib_assets, work_kind='manga')。

        2026-12-25(第五十批): 「按剧本整理所有资产图」要成为一步, 就得让工作台资产
        能沉淀进全局素材库(work_kind='manga' 那一档原来没有任何写入方)。
        """
        def run():
            return self._script_exec(lambda: self._md.md_assets_lib_sync(int(pid or 0)))
        return self._call(run)

    def md_assets_img_start(self, pid, engine: str = 'cloud', opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_assets_img_start(
                int(pid or 0), str(engine or 'cloud'), self._md_opts(opts)))
        return self._call(run)

    def md_assets_img_stop(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_assets_img_stop(int(pid or 0)))
        return self._call(run)

    def md_asset_set_image(self, pid, aid, vid=0, image_path: str = '') -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_asset_set_image(
                int(pid or 0), int(aid or 0), int(vid or 0), str(image_path or '')))
        return self._call(run)

    def md_asset_pick_image(self, pid, aid, vid=0) -> dict:
        """本机选一张图手动指定给资产/变体(选完直接落库)。"""
        def run():
            import webview
            if self._window is None:
                return {'ok': False, 'msg': '窗口未就绪, 请稍后再试'}
            try:
                res = self._window.create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=False,
                    file_types=('图片文件 (*.png;*.jpg;*.jpeg;*.webp)', '所有文件 (*.*)'))
            except Exception as e:  # noqa: BLE001 取消按空处理
                bridge_log('资产选图对话框异常(按取消处理): %s' % e)
                res = None
            p = ''
            if isinstance(res, (list, tuple)) and res:
                p = str(res[0] or '')
            elif isinstance(res, str):
                p = res
            if not p or not os.path.isfile(p):
                return {'ok': True, 'msg': '未选择图片', 'data': {'path': ''}}
            return self._script_exec(lambda: self._md.md_asset_set_image(
                int(pid or 0), int(aid or 0), int(vid or 0), p))
        return self._call(run)

    def md_asset_need_image(self, aid, need=True) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_asset_need_image(
                int(aid or 0), bool(need)))
        return self._call(run)

    def md_assets_lib_synced(self, pid) -> dict:
        # 已同步进全局角色库的条数(界面显示用)
        def run():
            return self._script_exec(lambda: self._md.md_assets_lib_synced(int(pid or 0)))
        return self._call(run)

    def md_assets_manual(self, pid, items) -> dict:
        # 手动归纳资产(客户自己报角色/场景/道具名字, 不调 AI、不扣算力)。
        def run():
            return self._script_exec(lambda: self._md.md_assets_manual(
                int(pid or 0), list(items or [])))
        return self._call(run)

    def md_asset_img_one(self, pid, aid, engine: str = 'doubao') -> dict:
        # 单条资产出图(资产卡片上的「生成」按钮)。
        def run():
            return self._script_exec(lambda: self._md.md_asset_img_one(
                int(pid or 0), int(aid or 0), str(engine or 'doubao')))
        return self._call(run)

    def md_asset_delete(self, pid, aid) -> dict:
        # 删除一条资产。
        def run():
            return self._script_exec(lambda: self._md.md_asset_delete(
                int(pid or 0), int(aid or 0)))
        return self._call(run)

    # ── Step2 固定15秒分镜 ──
    def md_storyboard_start(self, pid, mode: str = 'cloud', opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_storyboard_start(
                int(pid or 0), str(mode or 'cloud'), self._md_opts(opts)))
        return self._call(run)

    def md_shot_prompt(self, pid, shot_id, engine_key: str = 'doubao') -> dict:
        """单镜提示词预览(只读 · 不扣费): @图片N 对照表 + 未匹配/缺图警告。"""
        def run():
            return self._script_exec(lambda: self._md.md_shot_prompt(
                int(pid or 0), int(shot_id or 0), str(engine_key or 'doubao')))
        return self._call(run)

    def md_shot_set_ignore_missing(self, shot_id, on: bool = True) -> dict:
        """单镜「忽略缺失参考图」开关。"""
        def run():
            return self._script_exec(lambda: self._md.md_shot_set_ignore_missing(
                int(shot_id or 0), bool(on)))
        return self._call(run)

    def md_shots_set_ignore_missing(self, pid, on: bool = True) -> dict:
        """整片所有镜头统一设/取消「忽略缺失参考图」。"""
        def run():
            return self._script_exec(lambda: self._md.md_shots_set_ignore_missing(
                int(pid or 0), bool(on)))
        return self._call(run)

    def md_storyboard_stop(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_storyboard_stop(int(pid or 0)))
        return self._call(run)

    def md_storyboard_reset(self, pid, batch_ids=None) -> dict:
        def run():
            ids = self._md_ids(batch_ids) if batch_ids else None
            return self._script_exec(lambda: self._md.md_storyboard_reset(
                int(pid or 0), ids))
        return self._call(run)

    # ── Step3 逐镜视频(12 引擎) ──
    def md_video_precheck(self, pid, engine_key: str, opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_video_precheck(
                int(pid or 0), str(engine_key or ''), self._md_opts(opts)))
        return self._call(run)

    def md_video_start(self, pid, engine_key: str, opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_video_start(
                int(pid or 0), str(engine_key or ''), self._md_opts(opts)))
        return self._call(run)

    def md_video_stop(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_video_stop(int(pid or 0)))
        return self._call(run)

    def md_shot_generate(self, sid, engine_key: str, opts=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_shot_generate(
                int(sid or 0), str(engine_key or ''), self._md_opts(opts)))
        return self._call(run)

    def md_shot_use_video(self, sid, vid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_shot_use_video(
                int(sid or 0), int(vid or 0)))
        return self._call(run)

    def md_shot_video_delete(self, vid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_shot_video_delete(int(vid or 0)))
        return self._call(run)

    # ── Step4 本机拼接 ──
    def md_merge_plans(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_merge_plans(int(pid or 0)))
        return self._call(run)

    def md_merge_plan_save(self, pid, name: str, shot_ids=None) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_merge_plan_save(
                int(pid or 0), str(name or ''), self._md_ids(shot_ids)))
        return self._call(run)

    def md_merge_start(self, pid, shot_ids=None, plan_name: str = '') -> dict:
        def run():
            ids = self._md_ids(shot_ids) if shot_ids else None
            return self._script_exec(lambda: self._md.md_merge_start(
                int(pid or 0), ids, str(plan_name or '')))
        return self._call(run)

    def md_merge_stop(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_merge_stop(int(pid or 0)))
        return self._call(run)

    def md_stop_all(self, pid) -> dict:
        def run():
            return self._script_exec(lambda: self._md.md_stop_all(int(pid or 0)))
        return self._call(run)

    # ── 视频模板库(2026-11-12): 短视频带货剧情模板 ──
    # 前端同样经桥: vtpl 列表一次拉全量后前端缓存, 换商品名走服务端确定性替换。

    def vtpl_list(self) -> dict:
        """全量启用模板 → {list:[{id,title,category,duration,product,cover,
        demo,summary,text}],categories[]}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            return {'ok': True, 'data': api.vtpl_list()}
        return self._call(run)

    # ── fsg(豆包飞书账号)模块 ──────────────────────────────────────────────
    # 1:1 复刻 AI视频管家 1.2.6(build 2026112645) 的功能, 独立实现:
    #   独立库 ~/.doubaoclient/fsg/fsg.db + 独立表 fsg_* + 独立账号表
    #   老功能(豆包账号/豆包视频/…)一行未动, 两边零耦合。
    # UI 只认这一个入口: api.fsg(op, payloadJson) —— 加功能只改 app/fsg/api.py 的 OPS。
    def fsg(self, op: str, payload_json: str = '') -> dict:
        """fsg 模块统一入口。op 见 app/fsg/api.py 的 OPS 表。"""
        from .fsg import api as _fsg_api
        return self._call(lambda: _fsg_api.dispatch(op, payload_json))

    def vtpl_rewrite(self, tpl_id, product: str = '') -> dict:
        """商品名占位替换 → {prompt,replaced,product,title,duration}。"""
        def run():
            api, err = self._canvas_api()
            if err:
                return err
            try:
                tid = int(tpl_id)
            except (TypeError, ValueError):
                tid = 0
            data = api.vtpl_rewrite(tid, str(product or ''))
            bridge_log('模板商品名替换: tpl=%s replaced=%s product=%s'
                       % (tid, data.get('replaced'), data.get('product', '')))
            return {'ok': True, 'data': data}
        return self._call(run)

    # ── RB工作流(2026-12-13): 平台账号池(客户自带账号, 本地登录后回传服务器) ──
    def rb_config(self) -> dict:
        """RB 开关/版本/平台放行(前端据此决定「RB工作流」菜单是否显示)。"""
        def run():
            data = {}
            try:
                data = self._api.rb_config()
            except (ApiError, KickedError):
                data = {'enabled': False, 'version': '', 'platforms': [], 'all': []}
            return {'ok': True, 'data': data}
        return self._call(run)

    def rb_models(self, platform: str = '') -> dict:
        """模型/工作流配置(总后台下发)。"""
        def run():
            return {'ok': True, 'data': self._api.rb_models(str(platform or ''))}
        return self._call(run)

    def rb_login(self, platform: str, account: str, password: str) -> dict:
        """本地登录平台账号 → 拿令牌/KEY → 回传服务器账号池 → 本机留档。

        平台: rh_cn(RH国内) / rh_intl(RH国际) / vidu(Vidu, 传 JWT) / aisi(爱思, 传 token)
        """
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        platform = str(platform or '').strip()
        account = str(account or '').strip()
        password = str(password or '')

        def run():
            if platform not in rb_client_mod.PLATFORM_LABELS:
                raise RuntimeError('不支持的平台: %s' % platform)
            if not account:
                raise RuntimeError('请输入账号')

            row = {
                'platform': platform,
                'account_name': account,
                'pwd': password,
                'status': 'idle',
                'device_name': device_name(),
                'client_version': str(self._brand.get('version') or '')[:20],
            }
            if platform in ('rh_cn', 'rh_intl'):
                try:
                    client = rb_client_mod.RhClient.login(platform, account, password)
                    info = client.check_account()
                except rb_client_mod.RbBannedError as e:
                    # ★ 被平台风控封号(登录返回 333「账号违反用户协议, 已被限制登录」)
                    #   照样把这个号登记进账号池并标成封号 ——
                    #   否则它压根不在池里: 体检扫不到、用户以为「检测不出封号」。
                    note = ('登录被拒: %s' % str(e))[:240]
                    row.update({'status': 'banned', 'health': 'banned', 'banned': 1,
                                'banned_note': note, 'health_note': note,
                                'token': '', 'api_key': '', 'key_fingerprint': ''})
                    saved = rb_store_mod.upsert(row)
                    try:
                        self._api.rb_account_login({
                            'platform': saved['platform'],
                            'account_name': saved['account_name'],
                            'email': saved.get('email') or '',
                            'phone': saved.get('phone') or '',
                            'pwd': saved.get('pwd') or '',
                            'token': '', 'api_key': '', 'key_fingerprint': '',
                            'status': 'banned',
                            'credits': 0, 'power_value': 0,
                            'device_name': saved.get('device_name') or '',
                            'client_version': saved.get('client_version') or '',
                        })
                        self._api.rb_account_sync(0, {
                            'id': 0, 'platform': saved['platform'],
                            'account_name': saved['account_name'],
                            'health': 'banned', 'health_note': note,
                            'banned': 1, 'banned_note': note,
                        })
                    except ApiError as e:
                        bridge_log('封号账号上报服务器失败(本机已记录): %s' % e, level='error')
                    return {'ok': False, 'data': {'banned': True}, 'msg': (
                        '这个号已被平台风控封号(%s) —— 已记进账号池并标成「已被平台封号」,'
                        ' 不会再给它派单' % str(e)[:90])}
                token = client.token
                api_key = ''
                try:
                    api_key = client.api_key()
                except rb_client_mod.RbError as e:
                    bridge_log('RB API KEY 获取失败(%s): %s' % (platform, e), level='error')
                row.update({
                    'token': token,
                    'api_key': api_key,
                    'key_fingerprint': hashlib.sha256(api_key.encode('utf-8')).hexdigest()
                    if api_key else '',
                    'email': info.get('email') or '',
                    'phone': account if platform == 'rh_cn' else '',
                    'user_id': info.get('user_id') or '',
                })
            elif platform == 'vidu':
                # 原版: 粘贴 JWT / JWT=... 登录(不是账号密码)
                jwt = password.strip()
                if jwt.startswith('JWT='):
                    jwt = jwt[4:]
                info = rb_client_mod.vidu_credits(jwt)
                if not info.get('credits'):
                    raise RuntimeError('Vidu Cookies 无效或已过期, 请重新获取')
                credits = info['credits'] if isinstance(info.get('credits'), dict) else {}
                row.update({'token': jwt, 'cookie': 'JWT=' + jwt,
                            'credits': int(credits.get('credits') or 0),
                            'email': account})
            else:  # aisi: 浏览器登录后回传的 token/cookie
                if not password.strip():
                    raise RuntimeError('请粘贴爱思登录后的 token / Cookie')
                row.update({'token': password.strip(), 'cookie': password.strip()})

            row = rb_store_mod.upsert(row)
            try:
                self._api.rb_account_login({
                    'platform': row['platform'],
                    'account_name': row['account_name'],
                    'email': row.get('email') or '',
                    'phone': row.get('phone') or '',
                    'pwd': row.get('pwd') or '',
                    'token': row.get('token') or '',
                    'api_key': row.get('api_key') or '',
                    'key_fingerprint': row.get('key_fingerprint') or '',
                    'status': row.get('status') or 'idle',
                    'credits': int(row.get('credits') or 0),
                    'power_value': int(row.get('power_value') or 0),
                    'device_name': row.get('device_name') or '',
                    'client_version': row.get('client_version') or '',
                })
            except ApiError as e:
                bridge_log('RB 凭据回传服务器失败(账号已存本机): %s' % e, level='error')
                return {'ok': False, 'msg': '登录成功, 但凭据回传服务器失败: %s' % e}
            return {'ok': True, 'data': {
                'platform': row['platform'],
                'account_name': row['account_name'],
                'email': row.get('email') or '',
                'has_api_key': bool(row.get('api_key')),
                'credits': row.get('credits') or 0,
            }}
        return self._call(run)

    def rb_accounts(self, platform: str = '') -> dict:
        """本机已登录的 RB 账号列表(带每日上限/今日已用/封号)。"""
        from . import rb_store as rb_store_mod
        from . import rb_guard as guard

        def run():
            rows = rb_store_mod.load()
            if platform:
                rows = [r for r in rows if str(r.get('platform')) == str(platform)]
            for row in rows:
                row.pop('pwd', None)
                row.pop('token', None)
                row.pop('api_key', None)
                # 2026-12-18: 每日次数上限 / 今日已用(跨天归零) / 封号标记
                row['daily_limit'] = guard.limit_of(row)
                row['today_used'] = guard.used_of(row)
                row['daily_left'] = guard.left_of(row)
                row['banned'] = 1 if guard.is_banned(row) else 0
                row['health'] = guard.health_of(row)
            return {'ok': True, 'data': {'list': rows}}
        return self._call(run)

    def rb_account_limit(self, platform: str, account_name: str, limit: int) -> dict:
        """设某个号的每日建单次数上限(客户在 RB 账号列表自己改, 默认 8)。

        写回本机账号池 + 上报服务器(总后台账号池也能看到/改)。
        """
        from . import rb_store as rb_store_mod
        from . import rb_guard as guard

        platform = str(platform or 'rh_cn').strip()
        account_name = str(account_name or '').strip()
        try:
            lim = max(0, int(limit))
        except (TypeError, ValueError):
            return {'ok': False, 'msg': '每日次数要填数字'}
        if lim > 999:
            return {'ok': False, 'msg': '每日次数最大 999'}
        if not account_name:
            return {'ok': False, 'msg': '缺少账号名'}

        def run():
            row = rb_store_mod.find(platform, account_name)
            if not row:
                return {'ok': False, 'msg': '账号不在本机账号池里'}
            row['daily_limit'] = lim
            rb_store_mod.upsert(row)
            try:
                self._api.rb_account_sync(0, {
                    'id': 0, 'platform': platform, 'account_name': account_name,
                    'daily_limit': lim, 'today_used': guard.used_of(row),
                    'today_date': guard.today_str(),
                })
            except ApiError as e:
                bridge_log('每日上限上报服务器失败(本机已生效): %s' % e, level='warn')
            return {'ok': True, 'data': {'platform': platform,
                                         'account_name': account_name,
                                         'daily_limit': lim,
                                         'today_used': guard.used_of(row)}}

        return self._call(run)

    def rb_browser_login(self, platform: str, timeout: int = 300) -> dict:
        """开浏览器让用户人工登录平台(爱思/任何要登录的), 抓到凭据后回传服务器。

        原版是内嵌 QtWebEngine 人工登录; 我们用 Playwright + 内置 Chromium 等价实现。
        """
        from . import rb_browser as rb_browser_mod
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        platform = str(platform or '').strip()

        def run():
            if platform not in rb_browser_mod.PLATFORM_LOGIN:
                raise RuntimeError('该平台不支持浏览器登录')
            found = rb_browser_mod.login(platform, int(timeout or 300),
                                         log=lambda m: bridge_log('RB 浏览器登录: %s' % m))
            token = str(found.get('token') or '')
            cookies = str(found.get('cookies') or '')
            if not token and not cookies:
                raise RuntimeError('未捕获到登录凭据, 请改用手动粘贴')
            # 账号名优先用接口验活读回来的(比 localStorage 里的字段可靠)
            account = str(found.get('account') or '')
            if not account:
                account = str((found.get('raw') or {}).get('email')
                              or (found.get('raw') or {}).get('mobile')
                              or (found.get('raw') or {}).get('username')
                              or ('%s@browser' % platform))
            row = rb_store_mod.upsert({
                'platform': platform,
                'account_name': account,
                'token': token,
                'cookie': cookies,
                # 刷新令牌只留本机(服务器只存短期 access token + 密码),
                # 免得服务器变成长期凭据库
                'refresh_token': str(found.get('refresh_token') or ''),
                'team_id': str(found.get('team_id') or ''),
                'identify': str(found.get('identify') or ''),
                'expires_at': str(found.get('expires_at') or ''),
                'status': 'idle',
                'device_name': device_name(),
                'client_version': str(self._brand.get('version') or '')[:20],
            })
            try:
                self._api.rb_account_login({
                    'platform': row['platform'],
                    'account_name': row['account_name'],
                    'pwd': row.get('pwd') or '',
                    'token': row.get('token') or '',
                    'cookie': row.get('cookie') or '',
                    'status': row.get('status') or 'idle',
                    'device_name': row.get('device_name') or '',
                    'client_version': row.get('client_version') or '',
                })
            except ApiError as e:
                bridge_log('RB 浏览器登录凭据回传服务器失败: %s' % e, level='error')
            return {'ok': True, 'data': {
                'platform': platform, 'account_name': row['account_name'],
                'has_token': bool(token), 'has_cookie': bool(cookies)}}

        return self._call(run)

    def rb_health_check(self, platform: str = '') -> dict:
        """账号池体检: 逐个探 RH 账号的登录态与vip额度, 写回本机并上报服务器。

        体检结果决定账号能不能派单:
          expired → 登录态过期, 需要客户用「浏览器登录」重新抓凭据
          limited → vip额度用尽, 换号即可(不用重新登录)
        """
        from . import rb_health as rb_health_mod
        from . import rb_store as rb_store_mod

        def run():
            accounts = rb_store_mod.load()
            if platform:
                accounts = [a for a in accounts if str(a.get('platform')) == str(platform)]
            if not accounts:
                return {'ok': True, 'data': {'list': []}}
            items = rb_health_mod.check_all(
                accounts, on_progress=lambda m: bridge_log('RB 体检: %s' % m))
            # 上报服务器(总后台账号池按代理商看健康状态)
            for it in items:
                try:
                    # rb_account_sync(account_id, patch) —— 两个位置参数!
                    # 之前只传了 patch → TypeError → 健康/额度永远传不上服务器
                    # (总后台账号池那几列一直是「未检测」)
                    self._api.rb_account_sync(0, {
                        'id': 0, 'platform': it['platform'], 'account_name': it['account_name'],
                        'health': it['health'], 'health_note': it['note'],
                        'activity_point': it.get('activity_point'),
                        'paid_point': it.get('paid_point'),
                        'free_video_left': it.get('free_video_remaining'),
                        # 被封号的号 → 服务器账号池也标封号(总后台看得到, 不再派单)
                        'banned': int(it.get('banned') or 0),
                        'banned_note': str(it.get('banned_note') or '')[:240],
                    })
                except Exception as e:  # noqa: BLE001
                    bridge_log('健康状态上报失败(忽略): %s' % e, level='warn')
            return {'ok': True, 'data': {'list': items}}

        return self._call(run)

    def rb_account_refresh(self, platform: str, account_name: str) -> dict:
        """刷新单个 RH 账号(状态 / vip额度 / 每日赠送)。

        2026-12-15: 账号密码输入框下线后, 账号表里的「刷新」不能再走 rb_login
        (它要账号密码 → 报「请输入账号和密码」)。这里改成用**已存的登录态**
        重新读一次 RH 的额度与健康, 并把结果回传服务器。
        """
        from . import rb_health as rb_health_mod
        from . import rb_store as rb_store_mod
        from .rb_client import RhClient, RbError

        platform = str(platform or 'rh_cn').strip()
        account_name = str(account_name or '').strip()

        def run():
            rows = [a for a in rb_store_mod.load()
                    if str(a.get('platform') or '') == platform
                    and str(a.get('account_name') or '') == account_name]
            if not rows:
                return {'ok': False, 'msg': '本机没有这个账号'}
            account = rows[0]
            probe = rb_health_mod.probe(account)
            client = RhClient(platform, str(account.get('token') or ''),
                              team_id=str(account.get('team_id') or ''))
            gift = {}
            try:
                gift = client.free_snapshot()
            except RbError as e:
                probe.setdefault('note', '')
                probe['gift_error'] = str(e)[:160]
            # 回传服务器(总后台账号池那几列才有数)
            try:
                self._api.rb_account_sync(0, {
                    'id': 0, 'platform': platform, 'account_name': account_name,
                    'health': probe.get('health') or 'unknown',
                    'health_note': str(probe.get('note') or '')[:250],
                    'activity_point': probe.get('activity'),
                    'paid_point': probe.get('paid'),
                    'free_video_left': probe.get('free_video'),
                })
            except Exception as e:  # noqa: BLE001
                bridge_log('健康状态上报失败(忽略): %s' % e, level='warn')
            return {'ok': True, 'data': {'probe': probe, 'gift': gift}}

        return self._call(run)

    def rb_claim_all_gifts(self, platform: str = '') -> dict:
        """一键领积分: 把本机 RH 账号的「每日赠送」全领一遍(逐个领)。

        返回每个号的真实结果: {account_name, granted, amount, message}
        —— 界面直接显示官网给的数额(不再显示「已领 ? 积分」)。
        """
        from . import rb_store as rb_store_mod
        from .rb_client import RhClient, RbError

        platform = str(platform or 'rh_cn').strip()

        def run():
            accounts = [a for a in rb_store_mod.load()
                        if str(a.get('platform') or '') == platform]
            if not accounts:
                return {'ok': True, 'data': {'list': [], 'claimed': 0, 'total': 0}}
            items = []
            claimed = 0
            total = 0.0
            for account in accounts:
                name = str(account.get('account_name') or '')
                token = str(account.get('token') or '')
                row = {'account_name': name, 'granted': False, 'amount': '',
                       'message': ''}
                if not token:
                    row['message'] = '没有登录态, 请先浏览器登录'
                    items.append(row)
                    continue
                client = RhClient(platform, token,
                                  team_id=str(account.get('team_id') or ''))
                try:
                    snap = client.free_snapshot()
                    row['amount'] = str(snap.get('daily_gift_amount') or '')
                    if snap.get('daily_gift_granted'):
                        row['message'] = '今天已经领过了'
                    else:
                        got = client.claim_daily_gift()
                        row['granted'] = bool(got)
                        if got:
                            claimed += 1
                            try:
                                row['amount'] = str((client.free_snapshot() or {}).get('daily_gift_amount') or row['amount'])
                            except RbError:
                                pass
                            row['message'] = '已领 %s 积分' % (row['amount'] or '?')
                        else:
                            row['message'] = '领取失败(可能今天已经领过了)'
                except RbError as e:
                    row['message'] = str(e)[:120]
                except Exception as e:  # noqa: BLE001
                    row['message'] = str(e)[:120]
                try:
                    total += float(row['amount'] or 0)
                except (TypeError, ValueError):
                    pass
                items.append(row)
                bridge_log('[RB领积分] %s → %s' % (name, row['message'] or '-'))
            return {'ok': True, 'data': {'list': items, 'claimed': claimed,
                                         'total': round(total, 2)}}

        return self._call(run)

    def rb_pool_status(self, platform: str = '') -> dict:
        """各账号的积分余额 + vip额度(看哪个号还能跑)。"""
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        def run():
            rows = rb_store_mod.load()
            if platform:
                rows = [r for r in rows if str(r.get('platform')) == str(platform)]
            out = []
            for row in rows:
                item = {'platform': row.get('platform'),
                        'account_name': row.get('account_name'),
                        'balance_point': None, 'free_video_remaining': None,
                        'free_image_remaining': None, 'daily_gift': None, 'error': ''}
                token = str(row.get('token') or '')
                if not token:
                    item['error'] = '无登录态'
                    out.append(item)
                    continue
                try:
                    client = rb_client_mod.RhClient(str(row.get('platform')), token)
                    status = client.pool_status()
                    item['balance_point'] = status.get('points', {}).get('balance_point')
                    item['free_video_remaining'] = (status.get('free_video') or {}).get('remaining')
                    item['free_image_remaining'] = (status.get('free_image') or {}).get('remaining')
                    item['daily_gift'] = (status.get('daily_gift') or {}).get('amount')
                except Exception as e:  # noqa: BLE001 单个号失败不影响其它号
                    item['error'] = str(e)[:120]
                out.append(item)
            return {'ok': True, 'data': {'list': out}}

        return self._call(run)

    def rb_claim_gift(self, platform: str, account_name: str) -> dict:
        """一键领取该账号的每日vip积分(RH /api/welfare/daily-gift/claim)。"""
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        platform = str(platform or 'rh_cn')

        def run():
            rows = [r for r in rb_store_mod.load()
                    if str(r.get('platform')) == platform
                    and (not account_name or str(r.get('account_name')) == account_name)]
            if not rows:
                raise RuntimeError('没有找到该账号')
            account = rows[0]
            token = str(account.get('token') or '')
            if not token:
                raise RuntimeError('账号 %s 没有登录态' % account.get('account_name'))
            client = rb_client_mod.RhClient(platform, token)
            welfare = client.welfare()
            gift = welfare.get('daily_gift') or {}
            if gift.get('granted'):
                return {'ok': True, 'msg': '今日积分已领取过(%s分)' % gift.get('amount'),
                        'data': {'granted': True, 'amount': gift.get('amount'),
                                  'balance': client.point_summary().get('balance_point')}}
            got = client.claim_daily_gift()
            amount = gift.get('amount')
            if got:
                # 2026-12-15: 领之前官网的 dailyGift.amount 是空的 → 显示「已领 ? 积分」。
                # 领完再读一次, 拿官网给的真实数额。
                try:
                    amount = (client.welfare().get('daily_gift') or {}).get('amount') or amount
                except rb_client_mod.RbError:
                    pass
            balance = client.point_summary().get('balance_point')
            return {'ok': True,
                    'msg': ('已领取 %s 积分, 当前余额 %s' % (amount or '?', balance)) if got
                           else ('领取未成功, 当前余额 %s' % balance),
                    'data': {'granted': bool(got), 'balance': balance, 'amount': amount}}

        return self._call(run)

    def rb_free_config(self) -> dict:
        """vip通道策略(总后台下发)。"""
        def run():
            data = self._api.rb_free_config() or {}
            return {'ok': True, 'data': data.get('data') or data}
        return self._call(run)

    def rb_canvas_load(self) -> dict:
        """读本机画布工作区(导演台画布的项目/节点/导航栏/对话)。"""
        from . import rb_canvas

        def run():
            return {'ok': True, 'data': rb_canvas.load()}
        return self._call(run)

    def rb_canvas_save(self, workspace: dict) -> dict:
        """存本机画布工作区(原子写, 断电不留半个文件)。"""
        from . import rb_canvas

        def run():
            if not isinstance(workspace, dict):
                raise RuntimeError('工作区结构不合法')
            return {'ok': True, 'data': rb_canvas.save(workspace)}
        return self._call(run)

    def rb_h3_presets(self) -> dict:
        """H3 三档预设(极速生成 / 文戏 / 武戏)—— 画布上的视频模型选项。

        档位与工作流图都内置在客户端(app/rb_h3.py + app/rb_wf/*.json),
        不走后台下发 —— 换档位不用等后台配置。
        """
        def run():
            from . import rb_h3
            return {'ok': True, 'data': {'presets': rb_h3.presets()}}
        return self._call(run)

    def rb_free_snapshot(self, platform: str = '') -> dict:
        """各 RH 账号的vip额度快照(并回报服务器)。

        2026-12-22: 国际版(runninghub.ai)同样有赠送桶/福利额度, 按平台分别取。

        vip来源三类:
          freeVideo  福利vip视频额度(RH 快速创作模型专用) → 真·0 积分
          dailyGift  每日赠送积分桶(每天 30 分)   → 只扣赠送桶
          newbieTask 新人任务赠送(一次性)
        """
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        def run():
            plat = str(platform or 'rh_cn')
            rows = [r for r in rb_store_mod.load() if str(r.get('platform')) == plat]
            out = []
            for row in rows:
                token = str(row.get('token') or '')
                item = {'platform': plat, 'account_name': row.get('account_name')}
                if not token:
                    item['status'] = 'error'
                    item['error'] = '无登录态'
                    out.append(item)
                    continue
                try:
                    snap = rb_client_mod.RhClient(plat, token).free_snapshot()
                    snap['platform'] = plat
                    snap['account_name'] = row.get('account_name')
                    item = snap
                except Exception as e:  # noqa: BLE001
                    # 限流 ≠ 账号故障(见 0.4.25 的教训): 单独标记, 别让编排器丢号
                    if rb_client_mod._is_rate_limited(e):
                        item['status'] = 'rate_limited'
                        item['error'] = '官网操作频繁, 稍后重试'
                    else:
                        item['status'] = 'error'
                        item['error'] = str(e)[:120]
                out.append(item)
            # 回报服务器(总后台看板用); 失败不影响本地显示
            try:
                self._api.rb_free_snapshot([{
                    k: v for k, v in it.items() if not str(k).startswith('_')}
                    for it in out])
            except Exception as e:  # noqa: BLE001
                bridge_log('vip额度快照回报服务器失败(忽略): %s' % e, level='warn')
            return {'ok': True, 'data': {'list': out}}

        return self._call(run)

    def rb_free_claim_gift(self, account_name: str, platform: str = '') -> dict:
        """领取指定 RH 账号的每日vip积分(并刷新快照)。

        2026-12-22: 国际版(runninghub.ai)同口径。
        """
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        def run():
            name = str(account_name or '')
            plat = str(platform or 'rh_cn')
            rows = [r for r in rb_store_mod.load()
                    if str(r.get('platform')) == plat
                    and (not name or str(r.get('account_name')) == name)]
            if not rows:
                raise RuntimeError('没有找到该账号')
            token = str(rows[0].get('token') or '')
            if not token:
                raise RuntimeError('账号 %s 没有登录态' % rows[0].get('account_name'))
            client = rb_client_mod.RhClient(plat, token)
            gift = (client.welfare().get('daily_gift') or {})
            if gift.get('granted'):
                return {'ok': True, 'msg': '今日积分已领取过(%s分)' % gift.get('amount'),
                        'data': {'granted': True}}
            got = client.claim_daily_gift()
            pts = client.point_summary()
            return {'ok': True,
                    'msg': ('已领取 %s 积分, 赠送桶余额 %s'
                            % (gift.get('amount') or '?', pts.get('activity_point')))
                           if got else '领取未成功',
                    'data': {'granted': bool(got),
                             'activity_point': pts.get('activity_point')}}

        return self._call(run)

    def rb_import_workflow(self, model_id: int) -> dict:
        """把后台配置的「魔改工作流」导入到本地 RH 账号, 记住 workflowId。

        流程: 服务器取 JSON → POST /api/workflow/upload(导入到自己账号) → 本机记住 id。
        导入后网页通道就能直接跑(短 GPU, 扣活动积分)。
        """
        from . import rb_client as rb_client_mod
        from . import rb_store as rb_store_mod

        model_id = int(model_id or 0)

        def run():
            if model_id <= 0:
                raise RuntimeError('缺少模型 ID')
            data = self._api.rb_workflow_json(model_id)
            wf_json = str((data or {}).get('workflow_json') or '')
            if not wf_json.strip():
                raise RuntimeError('该模型没有配置魔改工作流 JSON')
            platform = str((data or {}).get('platform') or 'rh_cn')
            name = str((data or {}).get('name') or 'RB工作流')
            # 取本机该平台的一个账号(要 token 才能导入)
            accounts = [a for a in rb_store_mod.load() if a.get('platform') == platform]
            if not accounts:
                raise RuntimeError('还没有登录 %s 账号, 无法导入工作流' % platform)
            account = accounts[0]
            token = str(account.get('token') or '')
            if not token:
                raise RuntimeError('账号 %s 没有登录态, 请重新登录'
                                   % account.get('account_name'))
            client = rb_client_mod.RhClient(platform, token)
            workflow_id = client.upload_workflow(name, wf_json)
            rb_store_mod.save_workflow_id(model_id, workflow_id, platform)
            bridge_log('RB 导入魔改工作流: model=%s name=%s → workflowId=%s'
                       % (model_id, name, workflow_id))
            return {'ok': True, 'data': {'model_id': model_id, 'workflow_id': workflow_id,
                                         'name': name, 'platform': platform}}

        return self._call(run)

    def rb_remove(self, platform: str, account_name: str) -> dict:
        """删除本机账号(并同步删除服务器记录)。"""
        from . import rb_store as rb_store_mod

        def run():
            rb_store_mod.remove(str(platform or ''), str(account_name or ''))
            try:
                rows = self._api.rb_accounts(str(platform or '')).get('list') or []
                for row in rows:
                    if str(row.get('account_name')) == str(account_name or ''):
                        self._api.rb_account_remove(int(row.get('id') or 0))
                        break
            except (ApiError, KickedError) as e:
                bridge_log('RB 服务器侧账号删除失败: %s' % e, level='error')
            return {'ok': True, 'data': {'list': rb_store_mod.load()}}
        return self._call(run)

    # ══════════════ 豆包批量视频(2026-12-15, 路线A) ══════════════
    # 说明: 解析/清单/进度文件在 app/batch_video.py; 提交复用现役 video 队列
    # (account 自动分配 + 会员闸 + 账号健康 + 并发排队 + 下载/超分全沿用)。
    def bv_pick_project(self) -> dict:
        def run():
            res = self.select_directory()
            if not res.get('ok'):
                return res
            path = str((res.get('data') or {}).get('path') or '').strip()
            if not path:
                return {'ok': True, 'msg': '已取消', 'data': self._bv.status()}
            try:
                self._bv.open_project(path)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            data = self._bv.status()
            return {'ok': True, 'msg': '已选择项目文件夹', 'data': data}
        return self._call(run)

    def bv_pick_prompts(self) -> dict:
        def run():
            res = self.select_directory()
            if not res.get('ok'):
                return res
            path = str((res.get('data') or {}).get('path') or '').strip()
            if not path:
                return {'ok': True, 'msg': '已取消', 'data': self._bv.status()}
            try:
                self._bv.set_prompts_dir(path)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            data = self._bv.status()
            return {'ok': True, 'msg': '已选择提示词文件夹', 'data': data}
        return self._call(run)

    def bv_pick_assets(self) -> dict:
        def run():
            res = self.select_directory()
            if not res.get('ok'):
                return res
            path = str((res.get('data') or {}).get('path') or '').strip()
            if not path:
                return {'ok': True, 'msg': '已取消', 'data': self._bv.status()}
            try:
                self._bv.set_assets_dir(path)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            data = self._bv.status()
            return {'ok': True, 'msg': '已选择资产文件夹', 'data': data}
        return self._call(run)

    def bv_status(self) -> dict:
        def run():
            return {'ok': True, 'data': self._bv.status()}
        return self._call(run)

    def bv_build_plan(self, payload: dict = None) -> dict:
        def run():
            try:
                data = self._bv.build_plan(payload if isinstance(payload, dict) else {})
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': data.get('notice') or '分镜清单已生成', 'data': data}
        return self._call(run)

    def bv_start(self, payload: dict = None) -> dict:
        payload = payload if isinstance(payload, dict) else {}
        def run():
            if not self._auth.is_logged_in:
                return {'ok': False, 'msg': '请先登录'}
            deny = self._membership_gate('video')
            if deny:
                return {'ok': False, 'msg': deny}
            try:
                data = self._bv.start(payload)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            single = bool(payload.get('card_id'))
            msg = '已单独提交该分镜，完成后自动收片' if single else '已批量提交，失败卡按所选模式自动重试'
            return {'ok': True, 'msg': msg, 'data': data}
        return self._call(run)

    def bv_stop(self) -> dict:
        def run():
            try:
                data = self._bv.stop()
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': '已停止自动重试（已在生成中的任务会继续完成并自动收片）', 'data': data}
        return self._call(run)

    def bv_retry_prepare(self) -> dict:
        def run():
            try:
                data = self._bv.retry_prepare()
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': data.get('notice') or '已重新解析', 'data': data}
        return self._call(run)

    def bv_mark_rework(self, numbers: str = '') -> dict:
        def run():
            try:
                data = self._bv.mark_rework(numbers)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            return {'ok': True, 'msg': data.get('notice') or '已标记重出', 'data': data}
        return self._call(run)

    def bv_open_folder(self) -> dict:
        def run():
            p = self._bv._out_root or self._bv._root or ''
            if not p or not os.path.isdir(p):
                return {'ok': False, 'msg': '项目文件夹不可用, 请先选择项目'}
            try:
                if sys.platform == 'win32':
                    os.startfile(p)
                elif sys.platform == 'darwin':
                    subprocess.Popen(['open', p])
                else:
                    subprocess.Popen(['xdg-open', p])
            except Exception as e:
                return {'ok': False, 'msg': '打开文件夹失败: %s' % e}
            return {'ok': True, 'msg': '已打开项目文件夹'}
        return self._call(run)

    def bv_create_sample(self) -> dict:
        """按标准结构生成示例项目文件夹(提示词/资产图 + 示例稿 + 占位图)."""
        def run():
            res = self.select_directory()
            if not res.get('ok'):
                return res
            path = str((res.get('data') or {}).get('path') or '').strip()
            if not path:
                return {'ok': True, 'msg': '已取消', 'data': self._bv.status()}
            try:
                info = batch_video.create_sample_project(path)
            except batch_video.BatchError as e:
                return {'ok': False, 'msg': str(e)}
            except Exception as e:
                return {'ok': False, 'msg': '生成示例文件夹失败: %s' % e}
            try:
                self._bv.open_project(info['root'])
            except Exception as e:
                bridge_log('示例项目读取失败(忽略): %s' % e)
            data = self._bv.status()
            return {'ok': True, 'msg': '已生成示例文件夹：%s（提示词/ + 资产图/，打开看看结构再改名）' % info['root'],
                    'data': data}
        return self._call(run)

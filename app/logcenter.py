# -*- coding: utf-8 -*-
"""日志中心(P0-3): windowed EXE 无控制台, print 全部丢弃 → 统一落滚动文件。

- 文件: data/logs/client.log, 每日 0 点轮转(历史 = client.log.YYYY-MM-DD), 保留 LOG_KEEP_DAYS 天;
  单文件 64MB 护栏(_size_guard, 单日暴涨也强制滚走, 总占用封顶)
- log_fn(tag): 返回带 [tag] 前缀的日志函数, 供 engine/queue/bridge 接管原 print
- tail(n): 读文件尾部文本(诊断页展示); export_zip(): 打包日志+崩溃日志给代理商
- 所有写日志路径都必须吞异常: 日志绝不能反过来弄崩业务线程
"""
import glob
import logging
import logging.handlers
import os
import threading
import time
import zipfile

from . import mask, paths

LOG_KEEP_DAYS = 14
# 单文件上限护栏: TimedRotating 只在跨天首写时轮转, 这里兜底单日暴涨
# (_size_guard 每 60s 抽查, 超 64MB 立即强制轮转)
_MAX_BYTES = 64 * 1024 * 1024

_logger = None
_handler = None
_lock = threading.Lock()
_last_size_check = 0.0


def logs_dir() -> str:
    return paths.data_dir('logs')


def _get_logger():
    global _logger, _handler
    if _logger is not None:
        return _logger
    with _lock:
        if _logger is not None:
            return _logger
        try:
            lg = logging.getLogger('doubaoclient')
            lg.setLevel(logging.INFO)
            if not lg.handlers:
                handler = logging.handlers.TimedRotatingFileHandler(
                    os.path.join(logs_dir(), 'client.log'),
                    when='midnight', backupCount=LOG_KEEP_DAYS, encoding='utf-8')
                handler.setFormatter(logging.Formatter(
                    '%(asctime)s.%(msecs)03d %(levelname)s %(message)s',
                    datefmt='%Y-%m-%d %H:%M:%S'))
                lg.addHandler(handler)
                _handler = handler
                lg.propagate = False
            _logger = lg
        except Exception:  # noqa: BLE001 日志目录不可写等: 退化为空日志函数
            _logger = logging.getLogger('doubaoclient-null')
            _logger.addHandler(logging.NullHandler())
        return _logger


def _prune_old(fp: str) -> None:
    """历史日志份数清理: 按修改时间只留最近 LOG_KEEP_DAYS 份。

    时间戳后缀(client.log.YYYY-MM-DDTHHMMSS) Midnight 轮转自带的
    getFilesToDelete 正则认不出, 统一在这里兜底清理。"""
    try:
        olds = sorted(glob.glob(fp + '.*'), key=os.path.getmtime)
        for old in olds[:-LOG_KEEP_DAYS]:
            try:
                os.remove(old)
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        pass


def _size_guard():
    """单文件大小护栏: 每 60s 抽查一次, 顺带清理历史文件份数。

    TimedRotating 只在跨天首写时轮转, 单日刷爆会无限变大 —— 超
    _MAX_BYTES(64MB)强制轮转。实现: 关旧 handler 流 → 旧文件改名
    (秒级时间戳后缀, 撞名自动追加序号) → 按同参数重建 handler 换入
    logger(跨天轮转/保留天数语义保持不变)。任何失败都只放弃本次
    轮转, 绝不影响业务线程。"""
    global _handler, _last_size_check
    now = time.time()
    if now - _last_size_check < 60:
        return
    _last_size_check = now
    try:
        h = _handler
        fp = getattr(h, 'baseFilename', '') if h is not None else ''
        if not fp:
            return
        _prune_old(fp)
        if not os.path.isfile(fp) or os.path.getsize(fp) <= _MAX_BYTES:
            return
        with _lock:
            h = _handler
            fp = getattr(h, 'baseFilename', '') if h is not None else ''
            if not fp or not os.path.isfile(fp) or os.path.getsize(fp) <= _MAX_BYTES:
                return
            # 1) 关旧流(持 handler 锁, 等在写的 emit 收尾; Windows 下开着流改名必失败)
            h.acquire()
            try:
                if h.stream is not None:
                    try:
                        h.stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    h.stream = None
            finally:
                h.release()
            # 2) 旧文件改名滚走
            dst = '%s.%s' % (fp, time.strftime('%Y-%m-%dT%H%M%S'))
            n = 1
            while os.path.exists(dst):
                dst = '%s.%s_%d' % (fp, time.strftime('%Y-%m-%dT%H%M%S'), n)
                n += 1
            try:
                os.replace(fp, dst)
            except OSError:
                return
            # 3) 同参数重建 handler 换入
            lg = logging.getLogger('doubaoclient')
            newh = logging.handlers.TimedRotatingFileHandler(
                fp, when='midnight', backupCount=LOG_KEEP_DAYS, encoding='utf-8')
            newh.setFormatter(logging.Formatter(
                '%(asctime)s.%(msecs)03d %(levelname)s %(message)s',
                datefmt='%Y-%m-%d %H:%M:%S'))
            try:
                lg.removeHandler(h)
            except Exception:  # noqa: BLE001
                pass
            lg.addHandler(newh)
            _handler = newh
    except Exception:  # noqa: BLE001 护栏失败不影响业务
        pass


def log_fn(tag: str):
    """返回 fn(msg, level='info'): 写 '[tag] msg' 到滚动日志。替代各模块的 print lambda。

    2026-11-06: 支持 level('info'/'warning'/'error') —— 客户端报障排查时
    grep ' ERROR ' 直接定位失败点, 不再淹没在常规流水里。"""
    logger = None

    def _log(msg, level='info', *fmt_args):
        # 2026-12-25(第五十四批): 兼容 printf 式调用 —— 有客户版本把格式参数当位置参数
        #   传给了日志闭包, 直接 TypeError(log0() takes from 1 to 2 positional arguments
        #   but 3 were given)打断启动预热线程 → 弹「程序启动失败」。这里把多余的位置参数
        #   按 % 格式化进正文; 格式化不匹配也只降级成拼接, 绝不抛异常打断业务。
        #   约定: 第 2 个位置参数是 info/warning/error 时按 level 处理(老写法不变);
        #   否则视为 printf 式的第一个格式参数(第 2 个位置参数起算)。
        nonlocal logger
        try:
            if fmt_args or level not in ('info', 'warning', 'error'):
                _args = (level,) + fmt_args
                level = 'info'
                try:
                    msg = msg % _args
                except Exception:  # noqa: BLE001 格式不匹配就拼接, 不抛
                    msg = '%s %s' % (msg, ' '.join(str(a) for a in _args))
            _size_guard()
            if logger is None:
                logger = _get_logger()
            # 2026-12-07: 落盘前统一脱敏(上游域名不能进 client.log —— 客户会转发日志)
            getattr(logger, level if level in ('info', 'warning', 'error') else 'info')(
                '[%s] %s' % (tag, mask.mask_text(msg)))
        except Exception:  # noqa: BLE001 日志失败绝不打断业务
            pass
    return _log


def tail(lines: int = 300) -> str:
    """读取当前日志文件尾部若干行(诊断页展示), 失败返回错误说明文本。"""
    try:
        fp = os.path.join(logs_dir(), 'client.log')
        if not os.path.isfile(fp):
            return '(暂无日志文件)'
        size = os.path.getsize(fp)
        with open(fp, 'rb') as f:
            if size > 512 * 1024:            # 大文件只读尾部 512KB
                f.seek(-512 * 1024, os.SEEK_END)
                f.readline()                  # 丢弃半行
            data = f.read()
        text = data.decode('utf-8', errors='replace').splitlines()
        return '\n'.join(text[-max(10, min(int(lines or 300), 2000)):])
    except Exception as e:  # noqa: BLE001
        return '(读取日志失败: %s)' % e


def export_zip() -> str:
    """打包 logs/*.log + crash.log 到 data/exports/, 返回 zip 路径(诊断一键导出)。"""
    out_dir = paths.data_dir('exports')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 't15-diagnose-%d.zip' % int(time.time()))
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        for fp in sorted(glob.glob(os.path.join(logs_dir(), '*.log*')))[-14:]:
            zf.write(fp, 'logs/' + os.path.basename(fp))
        crash = os.path.join(paths.data_dir(), 'crash.log')
        if os.path.isfile(crash):
            zf.write(crash, 'crash.log')
    return out


def open_folder():
    """资源管理器打开日志目录(Windows 专用, 其它平台返回 False)。"""
    if os.name == 'nt':
        try:
            os.startfile(logs_dir())  # noqa: S606
            return True
        except Exception:  # noqa: BLE001
            pass
    return False

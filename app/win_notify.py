# -*- coding: utf-8 -*-
"""Windows 完成通知(P2): 免依赖系统 Toast(任务完成/失败提醒客户)。

实现: PowerShell 拉起 Windows.UI.Notifications WinRT Toast(零第三方依赖, Win10/11 原生)。
- AUMID 借用系统 PowerShell 的(未注册 AppId 也能弹, 通知来源显示 "Windows PowerShell")
- toast XML 直接内嵌进临时 ps1 的 here-string(经命令行传参会被引号/换行撕碎)
- 子进程 DETACHED + Start-Sleep 3s: toast 压入通知中心后进程才退出, 否则一闪即失
- 失败完全静默(老系统/策略禁用通知): 通知只是锦上添花, 绝不能反向打扰主流程
- 非 Windows: 静默跳过
"""
import glob
import os
import subprocess
import tempfile
import threading
import time

_PS_HEAD = r"""$ErrorActionPreference = 'SilentlyContinue'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
"""
_PS_TAIL = r"""'@)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier(
    '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
).Show($toast)
Start-Sleep -Seconds 3
"""

_xml_escape = lambda s: (str(s or '').replace('&', '&amp;').replace('<', '&lt;')
                         .replace('>', '&gt;').replace('"', '&quot;'))


def _cleanup_old_scripts():
    """清一小时前的临时脚本(每次 toast 独立文件防并发覆写)。"""
    try:
        cutoff = time.time() - 3600
        for fp in glob.glob(os.path.join(tempfile.gettempdir(), 't15_toast_*.ps1')):
            if os.path.getmtime(fp) < cutoff:
                os.remove(fp)
    except OSError:
        pass


def toast(title: str, message: str, log=None) -> bool:
    """弹一条系统 Toast; 调用线程会阻塞 ~0.2s(拉起进程), 任何失败静默。"""
    if os.name != 'nt':
        return False
    title = (title or '').strip()[:64]
    message = (message or '').strip()[:220]
    xml = ('<toast activationType="protocol"><visual><binding template="ToastGeneric">'
           '<text>%s</text><text>%s</text>'
           '</binding></visual></toast>' % (_xml_escape(title), _xml_escape(message)))
    script = ''
    try:
        _cleanup_old_scripts()
        script = os.path.join(tempfile.gettempdir(), 't15_toast_%d.ps1' % time.time_ns())
        with open(script, 'w', encoding='utf-8-sig') as fp:   # PS5 依赖 BOM 识别 UTF-8
            fp.write(_PS_HEAD + xml + _PS_TAIL)
        flags = 0
        if hasattr(subprocess, 'DETACHED_PROCESS'):
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        subprocess.Popen(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
             '-WindowStyle', 'Hidden', '-File', script],
            creationflags=flags,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, close_fds=True)
        return True
    except Exception as e:  # noqa: BLE001 通知失败不影响业务
        if log:
            log('toast 弹出失败(忽略): %s' % e)
        return False


def toast_async(title: str, message: str, log=None):
    """线程版: 保险起见不占用调用线程(队列回调/UI 线程都等不起)。"""
    threading.Thread(target=toast, args=(title, message, log),
                     name='t15-toast', daemon=True).start()

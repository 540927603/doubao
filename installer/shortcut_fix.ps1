# test15 shortcut icon pin (setup.iss ssPostInstall -> UpdateBrandShortcuts)
#   powershell -NoProfile -ExecutionPolicy Bypass -File shortcut_fix.ps1
#     -LnkPath "<desktop or startmenu>.lnk" -Target "<app>\<brand>.exe"
#     -WorkDir "<app>" [-IconPath "<app>\brand.ico"] [-Description "<brand name>"]
# Why not Inno [Code] CreateOleObject: 2026-10-27 GH windows-latest real-install
# evidence -- the PascalScript WScript.Shell variant threw with an EMPTY
# exception message and left the desktop .lnk unreadable (read-back TargetPath
# was empty). PowerShell's COM host is the proven pattern in this project
# (brand_reader.ps1 / icon_patch.ps1 / chromium_setup.ps1).
# Duties: (re)write one .lnk so it points at the final brand exe and pins
# IconLocation to brand.ico; [Icons] created it before the icon patch, so the
# shell may have cached the default icon. A read-back check makes a silently
# empty save impossible to miss (nonzero exit -> installer logs it).
# 2026-10-27 field notes:
#   - WScript.Shell stores ABSOLUTE paths: resolve Target before comparing.
#   - Relative -LnkPath / flaky COM can make Save() throw "Unable to save
#     shortcut": normalize every input to absolute and retry the save once
#     with a fresh object (the installer always passes absolute paths; the
#     retry only covers transient COM flakiness).
# 2026-10-24 HARD REQUIREMENT: this file must stay 100% pure ASCII.
# 2026-11-23 cleanup mode added (renamed-brand upgrade residue): setup.iss
#   powershell -NoProfile -ExecutionPolicy Bypass -File shortcut_fix.ps1
#     -CleanupDir "<desktop or startmenu dir>" -AppDir "<app>"
#     -NewExe "<app>\<brand>.exe" -KeepNames "<brand>.lnk;<uninstall lnk>"
#   KeepNames must cover BOTH fresh [Icons] lnk names: the app lnk (double
#   guard; its target == NewExe is protected anyway) and the uninstall lnk
#   (its target unins000.exe also lives under AppDir, so the AppDir rule
#   alone would delete it -- it survives only via KeepNames).
param(
    [string]$LnkPath = '',
    [string]$Target = '',
    [string]$WorkDir = '',
    [string]$IconPath = '',
    [string]$Description = '',
    [string]$CleanupDir = '',
    [string]$AppDir = '',
    [string]$NewExe = '',
    [string]$KeepNames = ''
)
$ErrorActionPreference = 'Stop'
try {
    if (($LnkPath -eq '') -and ($CleanupDir -eq '')) {
        throw 'nothing to do: pass -LnkPath (fix mode) or -CleanupDir (cleanup mode)'
    }
    if ($CleanupDir -ne '') {
        # Cleanup mode: a renamed-brand upgrade leaves <old-name>.lnk shortcuts
        # on the desktop / start menu, all pointing into the app dir at a stale
        # exe (or an exe we just deleted). Users double-clicking them launch the
        # OLD version, which fires the update prompt again -> "updated but still
        # asks to update" confusion. Rule: inside -CleanupDir, delete *.lnk whose
        # resolved target lives under -AppDir, unless the lnk file name is listed
        # in -KeepNames (our fresh [Icons] entries) or the target equals -NewExe
        # (a user-made shortcut to the current exe survives). Per-file failures
        # are reported but never fatal.
        if (-not (Test-Path -LiteralPath $CleanupDir)) {
            Write-Host ('cleanup dir not present, nothing to clean: ' + $CleanupDir)
            exit 0
        }
        $AppDir = [System.IO.Path]::GetFullPath($AppDir)
        if ($NewExe -ne '') { $NewExe = [System.IO.Path]::GetFullPath($NewExe) }
        $keep = @()
        if ($KeepNames -ne '') {
            foreach ($k in $KeepNames.Split(';')) {
                if ($k -ne '') { $keep += $k.ToLowerInvariant() }
            }
        }
        $wsC = New-Object -ComObject WScript.Shell
        if ($null -eq $wsC) { throw 'WScript.Shell COM unavailable' }
        $deleted = 0
        $kept = 0
        Get-ChildItem -LiteralPath $CleanupDir -Filter '*.lnk' -ErrorAction SilentlyContinue | ForEach-Object {
            try {
                $lnk = $wsC.CreateShortcut($_.FullName)
                if ($null -eq $lnk) { return }
                $tp = [string]$lnk.TargetPath
                if ($tp -eq '') { return }  # unreadable / not ours: leave it alone
                if (-not $tp.StartsWith($AppDir + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
                    return  # points outside the app dir: unrelated shortcut
                }
                if (($NewExe -ne '') -and ($tp -ieq $NewExe)) { $kept++; return }
                $nm = $_.Name.ToLowerInvariant()
                if ($keep -contains $nm) { $kept++; return }
                Remove-Item -LiteralPath $_.FullName -Force
                $deleted++
                Write-Host ('stale shortcut removed: ' + $_.Name + ' -> ' + $tp)
            } catch {
                Write-Host ('stale shortcut check failed (kept): ' + $_.Exception.Message)
            }
        }
        Write-Host ('shortcut cleanup done in ' + $CleanupDir + ': deleted=' + $deleted + ' kept=' + $kept)
        exit 0
    }
    # ---- fix mode (original) ----
    if (-not (Test-Path -LiteralPath $Target)) { throw ('target not found: ' + $Target) }
    # normalize everything to absolute (WScript.Shell stores absolute paths and
    # its Save() is unreliable with relative ones)
    $Target = (Resolve-Path -LiteralPath $Target).Path
    $LnkPath = [System.IO.Path]::GetFullPath($LnkPath)
    $WorkDir = [System.IO.Path]::GetFullPath($WorkDir)
    if (($IconPath -ne '') -and -not [System.IO.Path]::IsPathRooted($IconPath)) {
        $IconPath = [System.IO.Path]::GetFullPath($IconPath)
    }
    $ws = New-Object -ComObject WScript.Shell
    if ($null -eq $ws) { throw 'WScript.Shell COM unavailable' }

    # 2026-10-27 用户实测 1.0.23 回归: WScript.Shell.CreateShortcut/Save 只接受
    # 以 .lnk / .url 结尾的路径 —— 临时文件用 ".lnk.t15new" 会让 Save 直接抛异常,
    # 结果快捷方式永远停在默认图标。临时名必须以 .lnk 结尾; 并且保留"直接写最终
    # 路径"的兜底(1.0.22 真机验证过可行)。
    # 先删旧文件再写入: 全新 .lnk 文件让 Explorer 在"创建时刻"重新解析图标,
    # 桌面快捷方式从出现起就是品牌 logo(而不是装完才变)。
    function Save-Shortcut([string]$path) {
        $o = $ws.CreateShortcut($path)
        $o.TargetPath = $Target
        $o.WorkingDirectory = $WorkDir
        if ($Description -ne '') { $o.Description = $Description }
        if (($IconPath -ne '') -and (Test-Path -LiteralPath $IconPath)) {
            $o.IconLocation = ($IconPath + ',0')
        }
        $o.Save()
    }
    $tmp = $LnkPath + '.t15.lnk'
    $saved = $false
    $lastErr = ''
    for ($att = 1; $att -le 3 -and -not $saved; $att++) {
        try {
            if ($att -le 2) {
                # 首选: 写临时名(以 .lnk 结尾) → 回读 → 删旧 → 原子换入
                if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
                Save-Shortcut $tmp
                $chk = $ws.CreateShortcut($tmp)
                if ($null -eq $chk -or [string]$chk.TargetPath -ine $Target) {
                    throw ('read-back mismatch: TargetPath=' + [string]$chk.TargetPath)
                }
                if (Test-Path -LiteralPath $LnkPath) { Remove-Item -LiteralPath $LnkPath -Force }
                Move-Item -LiteralPath $tmp -Destination $LnkPath -Force
            } else {
                # 兜底(第 3 次): 直接写最终路径(1.0.22 行为)
                if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
                Save-Shortcut $LnkPath
            }
            $saved = $true
        } catch {
            $lastErr = $_.Exception.Message
            Write-Host ('shortcut save attempt ' + $att + ' failed: ' + $lastErr)
            Start-Sleep -Milliseconds 400
        }
    }
    if (-not $saved) { throw ('unable to save shortcut: ' + $LnkPath + ' (' + $lastErr + ')') }
    # final read-back from the swapped-in file (IconLocation check is soft: an
    # environment without the brand ico legitimately keeps the exe icon)
    $chk2 = $ws.CreateShortcut($LnkPath)
    if ($null -eq $chk2 -or [string]$chk2.TargetPath -ine $Target) {
        throw ('final read-back mismatch: TargetPath=' + [string]$chk2.TargetPath)
    }
    Write-Host ('shortcut OK: ' + $LnkPath + ' -> ' + [string]$chk2.TargetPath + ' icon=' + [string]$chk2.IconLocation)
    exit 0
} catch {
    Write-Host ('shortcut fix failed: ' + $_.Exception.Message)
    exit 1
}

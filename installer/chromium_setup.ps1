# test15 Chromium installer extract helper (called by setup.iss)
#   powershell -NoProfile -ExecutionPolicy Bypass -File chromium_setup.ps1
#     -ZipPath "<{tmp}>\chromium.zip" -TargetRoot "<LOCALAPPDATA>\ms-playwright" -Rev 1134
# Duty: extract the bundled chromium zip -> ms-playwright\chromium-<rev>\<inner dir>
#       and write the INSTALLATION_COMPLETE marker (playwright startup checks it,
#       missing marker = treated as incomplete install).
# Compatible with both inner layouts chrome-win / chrome-win64 (new rev naming).
# Exit codes: 0=success; 1=invalid zip / extract failed / no chrome.exe after
#         extract / move into revDir failed after retries; 2=target dir locked
#         after killing own leftover chrome.exe + retries; 3=not enough disk
#         space; 4=script exception.
# Diagnostics: writes <TargetRoot>\doubao_chromium_setup.log the whole way
#       (falls back to %TEMP% same name); the installer failure dialog points
#       the user at this file -- 2026-10-23: user-visible failures only showed
#       a generic message with no way to locate the cause, so every failure
#       must leave a decidable trace (exit code / channel / raw exception /
#       disk level).
#
# 2026-11-06 leftover-install self-heal (user machines with an old version
#       uninstalled halfway): kill our own ms-playwright chrome.exe leftovers,
#       clear read-only attributes, PID-suffixed staging dir (a stale staging
#       dir from a crashed previous install can no longer collide), sweep
#       stale chromium-<other-rev> leftovers to reclaim disk, and retry
#       removal/move a few times before reporting failure. The installer now
#       also retries once after killing leftovers, so exit 2/4 here no longer
#       blocks the user with a scary dialog.
#
# 2026-10-24 HARD REQUIREMENT: this file must stay 100% pure ASCII.
# Windows PowerShell 5.1 reads BOM-less scripts using the system ANSI codepage
# (GBK on zh-CN); UTF-8 Chinese bytes decoded as GBK can swallow quote/brace
# characters and produce parser errors (see brand_reader.ps1 header for the
# 1.0.13 field failure). Pure ASCII decodes identically under every codepage.
param(
    [Parameter(Mandatory = $true)][string]$ZipPath,
    [Parameter(Mandatory = $true)][string]$TargetRoot,
    [Parameter(Mandatory = $true)][int]$Rev
)
$ErrorActionPreference = 'Stop'

# ---------------------------- diagnostic log ----------------------------
$script:LogPath = ''
function Write-Log {
    param([string]$Msg)
    $line = ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Msg)
    try { Write-Host $line } catch { }
    if ($script:LogPath -ne '') {
        try { Add-Content -LiteralPath $script:LogPath -Value $line -Encoding ASCII -ErrorAction Stop } catch { }
    }
}

function Init-Log {
    # Prefer the ms-playwright root (same as the installer dialog hint);
    # if it cannot be created/written fall back to %TEMP%
    $candidates = @()
    try { $candidates += (Join-Path $TargetRoot 'doubao_chromium_setup.log') } catch { }
    try { $candidates += (Join-Path $env:TEMP 'doubao_chromium_setup.log') } catch { }
    foreach ($p in $candidates) {
        try {
            $dir = Split-Path -Parent $p
            if (-not (Test-Path -LiteralPath $dir)) {
                New-Item -ItemType Directory -Path $dir -Force | Out-Null
            }
            # real write probe (guards against read-only dirs / AV blocking a fake-ok dir)
            $probe = Join-Path $dir ('.t15_probe_{0}' -f $PID)
            New-Item -ItemType File -Path $probe -Force | Out-Null
            Remove-Item -LiteralPath $probe -Force
            $script:LogPath = $p
            break
        } catch { }
    }
}

try { $script:PsVer = $PSVersionTable.PSVersion.ToString() } catch { $script:PsVer = 'unknown' }

Init-Log
Write-Log ('==== chromium_setup start rev={0} ps={1} ====' -f $Rev, $script:PsVer)
Write-Log ('log={0}' -f $script:LogPath)
Write-Log ('zip={0}' -f $ZipPath)
Write-Log ('target={0}' -f $TargetRoot)

try {
    if (-not (Test-Path -LiteralPath $ZipPath)) {
        Write-Log 'RESULT: FAIL zip not found (bundled payload extract failed?)'
        exit 1
    }
    try {
        $zipLen = (Get-Item -LiteralPath $ZipPath).Length
        Write-Log ('zip_size={0:N0}' -f $zipLen)
    } catch { }

    $revDir = Join-Path $TargetRoot ('chromium-{0}' -f $Rev)

    # -- 2026-11-06 leftover sweep (install-time cleanup of old versions): --
    # chromium revs other than ours are stale kernels left by previous
    # versions (uninstall keeps ms-playwright by default). Sweeping them
    # reclaims ~500MB each and can rescue low-disk machines that would
    # otherwise fail the 1.5GB precheck below (exit 3). Scoped to chromium-*
    # dirs only -- firefox-*/webkit-*/ffmpeg-* (other playwright stacks) are
    # never touched; locked dirs are skipped with a log line, never fatal.
    try {
        $stale = @(Get-ChildItem -LiteralPath $TargetRoot -Filter 'chromium-*' -Directory -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -ne ('chromium-{0}' -f $Rev) })
        foreach ($d in $stale) {
            try {
                Remove-Item -LiteralPath $d.FullName -Recurse -Force -ErrorAction Stop
                Write-Log ('stale rev swept: {0}' -f $d.Name)
            } catch {
                Write-Log ('stale rev sweep skipped (locked): {0}' -f $d.Name)
            }
        }
        if ($stale.Count -gt 0) { Write-Log ('stale rev sweep: {0} dir(s) processed' -f $stale.Count) }
    } catch {
        Write-Log ('stale rev sweep skipped: {0}' -f $_.Exception.Message)
    }

    # Extraction staging dir on the same drive as TargetRoot: (1) the disk
    # precheck only needs to look at one drive to be accurate, (2) Move-Item
    # becomes a same-drive rename; peak disk usage drops from ~1.25GB
    # (zip + TEMP extract copy + final copy) to ~0.7GB, eliminating the
    # "precheck passed but C: ran out mid-extract" scenario that can only be
    # reported with a generic error.
    # 2026-11-06: suffix with $PID -- a stale staging dir left by a previous
    # crashed/killed install used to make New-Item throw (exit 4); with a
    # PID-unique name it can never collide with this run. Old stale dirs are
    # still swept best-effort as housekeeping.
    $tmpExtract = Join-Path $TargetRoot ('.t15_extract_{0}_{1}' -f $Rev, $PID)

    # -- disk space precheck: this script only writes the drive TargetRoot is
    #    on, require 1.5GB free before starting --
    try {
        $root = [System.IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $TargetRoot -ErrorAction SilentlyContinue).Path)
        if (-not $root) { $root = [System.IO.Path]::GetPathRoot($TargetRoot) }
        $drive = New-Object System.IO.DriveInfo($root)
        Write-Log ('disk={0} free={1:N0}MB' -f $root, ($drive.AvailableFreeSpace / 1MB))
        if ($drive.AvailableFreeSpace -lt 1536MB) {
            Write-Log ('RESULT: FAIL disk space low free={0:N0}MB < 1536MB' -f ($drive.AvailableFreeSpace / 1MB))
            exit 3
        }
    } catch {
        Write-Log ('disk precheck skipped: {0}' -f $_.Exception.Message)  # drive probe failure does not block; real extract errors surface later
    }

    try {
        Get-ChildItem -LiteralPath $TargetRoot -Filter ('.t15_extract_{0}*' -f $Rev) -Directory -ErrorAction SilentlyContinue |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        Write-Log 'stale staging housekeeping done'
    } catch {
        Write-Log ('stale staging housekeeping skipped: {0}' -f $_.Exception.Message)
    }
    New-Item -ItemType Directory -Path $tmpExtract -Force | Out-Null

    # -- three extract channels: tar (Win10 1803+, fast) -> .NET ZipFile
    #    (.NET4.5+, old-PS compatible) -> Expand-Archive (PS5+) --
    # Note: no 2>&1 redirect (with EAP=Stop native stderr becomes a terminating
    # error), only the exit code is recorded
    $extracted = $false
    $tar = Join-Path $env:WINDIR 'System32\tar.exe'
    if (-not $extracted -and (Test-Path -LiteralPath $tar)) {
        try {
            & $tar -xf $ZipPath -C $tmpExtract
            if ($LASTEXITCODE -eq 0) {
                $extracted = $true
                Write-Log 'extract channel: tar ok'
            } else {
                Write-Log ('extract channel: tar fail exit={0}' -f $LASTEXITCODE)
            }
        } catch {
            Write-Log ('extract channel: tar error {0}' -f $_.Exception.Message)
        }
        if (-not $extracted) {
            try { Remove-Item -LiteralPath $tmpExtract -Recurse -Force } catch { }
            New-Item -ItemType Directory -Path $tmpExtract -Force | Out-Null
        }
    }
    if (-not $extracted) {
        try {
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $tmpExtract)
            $extracted = $true
            Write-Log 'extract channel: .NET ZipFile ok'
        } catch {
            Write-Log ('extract channel: .NET ZipFile fail {0}' -f $_.Exception.Message)
            try { Remove-Item -LiteralPath $tmpExtract -Recurse -Force } catch { }
            New-Item -ItemType Directory -Path $tmpExtract -Force | Out-Null
        }
    }
    if (-not $extracted) {
        try {
            Expand-Archive -LiteralPath $ZipPath -DestinationPath $tmpExtract -Force
            $extracted = $true
            Write-Log 'extract channel: Expand-Archive ok'
        } catch {
            Write-Log ('extract channel: Expand-Archive fail {0}' -f $_.Exception.Message)
        }
    }
    if (-not $extracted) {
        Write-Log 'RESULT: FAIL all extract channels failed (zip corrupt / AV blocked / disk exhausted mid-extract)'
        exit 1
    }

    # -- locate the inner dir (chrome-win / chrome-win64); also tolerate the
    #    very old layout where the zip root directly contains the exe --
    $inner = $null
    foreach ($name in @('chrome-win64', 'chrome-win')) {
        $cand = Join-Path $tmpExtract $name
        if (Test-Path -LiteralPath $cand) { $inner = $cand; break }
    }
    if (-not $inner) {
        $exe = Get-ChildItem -LiteralPath $tmpExtract -Recurse -Filter 'chrome.exe' |
            Select-Object -First 1
        if ($exe) { $inner = $exe.DirectoryName } else {
            Write-Log 'RESULT: FAIL extracted but no chrome.exe (bad zip layout)'
            exit 1
        }
    }
    $exeInside = Join-Path $inner 'chrome.exe'
    if (-not (Test-Path -LiteralPath $exeInside)) {
        Write-Log 'RESULT: FAIL inner dir missing chrome.exe (bad zip layout)'
        exit 1
    }

    # -- final placement: revDir\<chrome-win|chrome-win64>\chrome.exe --
    # 2026-10-23 root-cause fix: Move-Item previously renamed the inner dir
    # directly to revDir -- when revDir does not exist Move is a rename, the
    # chrome-win layer is swallowed and chrome.exe lands at the revDir root.
    # The script self-check (pre-move path) passed and exited 0, but both Inno
    # ChromiumReady() and playwright 1.47 look for revDir\chrome-win\chrome.exe
    # -> nothing found -> false "extract failed (code 0)" and the client doubao
    # features dead. Verified npmmirror chromium-1134 zip top level = chrome-win
    # (145,772,031 bytes), playwright registry win convention = ['chrome-win','chrome.exe'].
    $leaf = Split-Path -Leaf $inner
    if (Test-Path -LiteralPath $revDir) {
        # old half-broken dir (1.0.11 and earlier: chrome.exe at revDir root) or
        # old version -> rebuild. 2026-11-06 leftover-install self-heal: a
        # previous uninstall that died midway / a leftover automation browser
        # / an AV hold can keep files locked here. Before giving up: kill our
        # own ms-playwright chrome.exe (paths under ms-playwright only, never
        # the user's own browser), clear read-only attributes, retry 3x.
        $removed = $false
        for ($i = 1; $i -le 3; $i++) {
            try {
                Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
                    Where-Object { $_.Name -eq 'chrome.exe' -and $_.ExecutablePath -like '*ms-playwright*' } |
                    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
                Get-ChildItem -LiteralPath $revDir -Recurse -Force -ErrorAction SilentlyContinue |
                    ForEach-Object { try { $_.Attributes = 'Normal' } catch { } }
                Remove-Item -LiteralPath $revDir -Recurse -Force -ErrorAction Stop
                $removed = $true
                Write-Log ('revDir rebuilt ok (attempt {0})' -f $i)
                break
            } catch {
                Write-Log ('revDir removal attempt {0} failed: {1}' -f $i, $_.Exception.Message)
                Start-Sleep -Seconds $i
            }
        }
        if (-not $removed) {
            # rename-aside fallback (2026-12-21): delete needs every file below
            # unlocked, but renaming the directory itself is a kernel metadata
            # op that usually succeeds even while child files are still open.
            # Park the locked dir out of the way so the fresh extract lands
            # cleanly; the parked dir matches the stale sweep filter and is
            # cleaned up by later runs.
            try {
                $parked = '{0}.old-{1}' -f $revDir, $PID
                Move-Item -LiteralPath $revDir -Destination $parked -Force -ErrorAction Stop
                $removed = $true
                Write-Log ('revDir locked -> renamed aside ok: {0}' -f $parked)
            } catch {
                Write-Log ('revDir rename-aside failed: {0}' -f $_.Exception.Message)
            }
        }
        if (-not $removed) {
            # kernel dir still locked -> do not overwrite, report explicitly
            Write-Log ('RESULT: FAIL revDir locked after kill+retries+rename: {0}' -f $revDir)
            exit 2
        }
    }
    New-Item -ItemType Directory -Path $TargetRoot -Force | Out-Null
    New-Item -ItemType Directory -Path $revDir -Force | Out-Null
    # 2026-11-06: AV real-time scanners routinely hold freshly extracted chrome
    # binaries for a few seconds -> Move-Item can throw transiently (was a one
    # shot, exit 4). Retry with a little backoff before declaring failure.
    $moved = $false
    for ($i = 1; $i -le 3; $i++) {
        try {
            Move-Item -LiteralPath $inner -Destination (Join-Path $revDir $leaf) -Force -ErrorAction Stop
            $moved = $true
            break
        } catch {
            Write-Log ('move attempt {0} failed: {1}' -f $i, $_.Exception.Message)
            Start-Sleep -Seconds $i
        }
    }
    if (-not $moved) {
        Write-Log 'RESULT: FAIL move into revDir failed after retries (AV hold / ACL)'
        exit 1
    }
    # clean staging leftovers (zip root may also carry stray files)
    if (Test-Path -LiteralPath $tmpExtract) {
        try { Remove-Item -LiteralPath $tmpExtract -Recurse -Force } catch {
            Write-Log ('staging cleanup failed (non-fatal): {0}' -f $_.Exception.Message)
        }
    }
    # playwright startup completion marker (written last, only valid once the
    # extract is complete)
    New-Item -ItemType File -Path (Join-Path $revDir 'INSTALLATION_COMPLETE') -Force | Out-Null
    # final placement check: exit 0 must mean "chrome.exe really exists at the
    # path both playwright and the installer agreed on"
    $finalExe = Join-Path $revDir (Join-Path $leaf 'chrome.exe')
    if (-not (Test-Path -LiteralPath $finalExe)) {
        Write-Log ('RESULT: FAIL final check failed, chrome.exe not at agreed path: {0}' -f $finalExe)
        exit 1
    }
    Write-Log ('layout: {0}\{1}\chrome.exe (playwright 1.47 win convention)' -f $revDir, $leaf)
    Write-Log ('RESULT: OK -> {0}' -f $revDir)
    exit 0
} catch {
    Write-Log ('RESULT: FAIL exception: {0}' -f $_.Exception.ToString())
    exit 4
}

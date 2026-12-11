# test15 installer brand reader (installer tail trailer -> brand.ini/brand.json/brand.ico)
# Called by setup.iss: powershell -NoProfile -ExecutionPolicy Bypass -File brand_reader.ps1
#   -ExePath "<installer path>" -OutDir "<{tmp}>" [-AppendToExe "<client exe>"]
# Trailer format is byte-identical with server PHP t15_brand_trailer / client app/brand.py:
#   \n<<<T15BRAND_V1>>>{json}<<<T15BRAND_END>>>{crc32 hex 8}\n
# Exit codes: 0 = valid brand, 1 = no brand / invalid (installer keeps defaults, not an error)
#
# 2026-10-24 HARD REQUIREMENT: this file must stay 100% pure ASCII + UTF-8 BOM
# (see chromium_setup.ps1 header for the 1.0.13 GBK/codepage failure story).
#
# 2026-10-24 PS5.1 ROOT-CAUSE RULE (1.0.14 brand chain death): the previous
# version exited with code 1 under Windows PowerShell 5.1 BEFORE a single line
# of code ran (no trace log created at all) while the two PS5.1-proven helper
# scripts (chromium_setup.ps1, icon_patch.ps1) ran fine. The only construct it
# had that they lack is a backtick line continuation (` at end of line) in an
# LF-only file. RULES for this file from now on:
#   1) ZERO backtick line continuations - every statement on a single line
#   2) trace log initialized before anything else can fail
#   3) whole body inside one try/catch so every failure leaves a trace
#   4) field extraction by regex, not ConvertFrom-Json (PS5.1 JSON parser is
#      slow/quirky on the 160KB base64 logo field)
# Trace log: %LOCALAPPDATA%\ms-playwright\doubao_brand_reader.log
param(
    [Parameter(Mandatory = $true)][string]$ExePath,
    [Parameter(Mandatory = $true)][string]$OutDir,
    # Optional: append the raw brand trailer bytes to this exe tail (second
    # injection channel for the client exe - if brand.json is lost the client
    # brand.py can still parse the brand from its own tail).
    [string]$AppendToExe = ''
)
$ErrorActionPreference = 'Stop'
$MarkV1 = '<<<T15BRAND_V1>>>'
$MarkEnd = '<<<T15BRAND_END>>>'
# PyInstaller CArchive cookie magic bytes: "MEI\014\013\012\013\016"
$script:MeiMagic = [byte[]](0x4D, 0x45, 0x49, 0x0C, 0x0B, 0x0A, 0x0B, 0x0E)

# ---------------------------- trace log (never fatal) ----------------------------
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
    $candidates = @()
    try { $candidates += (Join-Path $env:LOCALAPPDATA 'ms-playwright\doubao_brand_reader.log') } catch { }
    try { $candidates += (Join-Path $env:TEMP 'doubao_brand_reader.log') } catch { }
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

# ---------------------------- helpers ----------------------------
# Minimal JSON string-field extraction by regex: deterministic on PS5.1 and
# immune to ConvertFrom-Json quirks. Only plain string fields are needed here;
# the full JSON still lands on disk byte-identical as brand.json (client parses
# it with python json).
function Get-JsonStrField([string]$Text, [string]$Key) {
    $m = [regex]::Match($Text, ('"' + $Key + '"[ \t]*:[ \t]*"((?:[^"\\]|\\.)*)"'))
    if (-not $m.Success) { return '' }
    $v = $m.Groups[1].Value
    $v = $v.Replace('\"', '"').Replace('\\', '\').Replace('\n', ' ').Replace('\r', ' ')
    return $v
}

# Read the last $MaxBytes of a file (looped read: Stream.Read may return short)
function Get-TailBytes([string]$Path, [int]$MaxBytes) {
    $fs = [System.IO.File]::OpenRead($Path)
    try {
        $len = $fs.Length
        $read = [int][Math]::Min($MaxBytes, $len)
        $fs.Seek($len - $read, 'Begin') | Out-Null
        $buf = New-Object byte[] $read
        $off = 0
        while ($off -lt $read) {
            $n = $fs.Read($buf, $off, $read - $off)
            if ($n -le 0) { break }
            $off = $off + $n
        }
        return ,$buf
    } finally { $fs.Close() }
}

# CRC32 (IEEE 802.3, same as zlib.crc32 / PHP crc32; PowerShell has no builtin)
# 2026-10-24 PS5.1 OVERFLOW FIX (1.0.15 brand chain death): in Windows
# PowerShell 5.1 the hex literal 0xEDB88320 is parsed as a NEGATIVE Int32
# (-306674912) and casting that to [uint32] throws
#   "Cannot convert value "-306674912" to type "System.UInt32""
# which killed the script before brand.ini existed (pwsh 7 silently allows the
# wrapping cast, which is why CI never reproduced it). All arithmetic below is
# done in [uint64] masked to 32 bits and only narrowed when it is guaranteed to
# fit, so it behaves identically on PS5.1 and PS7.
function Get-Crc32Hex([byte[]]$Bytes) {
    $poly = [System.UInt32]::Parse('EDB88320', [System.Globalization.NumberStyles]::HexNumber)
    $mask = [uint64]4294967295
    $table = New-Object 'System.UInt32[]' 256
    for ($i = 0; $i -lt 256; $i++) {
        $c = [uint64]$i
        for ($j = 0; $j -lt 8; $j++) {
            if (($c -band [uint64]1) -eq [uint64]1) {
                $c = (([uint64]$poly -bxor ($c -shr 1)) -band $mask)
            } else {
                $c = (($c -shr 1) -band $mask)
            }
        }
        $table[$i] = [uint32]$c
    }
    $crc = [uint64]4294967295
    foreach ($b in $Bytes) {
        $idx = [int](($crc -bxor [uint64]$b) -band [uint64]255)
        $crc = (([uint64]($table[$idx]) -bxor ($crc -shr 8)) -band $mask)
    }
    $crc = (($crc -bxor $mask) -band $mask)
    return ('{0:x8}' -f [uint32]$crc)
}

# ---------------------------- main ----------------------------
try { $script:PsVer = $PSVersionTable.PSVersion.ToString() } catch { $script:PsVer = 'unknown' }
Init-Log
Write-Log ('==== brand_reader start ps={0} exe={1} out={2} append={3}' -f $script:PsVer, $ExePath, $OutDir, ($AppendToExe -ne ''))

try {
    if (-not (Test-Path -LiteralPath $ExePath)) { Write-Log 'RESULT: FAIL exe not found'; exit 1 }
    $tail = Get-TailBytes -Path $ExePath -MaxBytes 2097152
    Write-Log ('tail read ok bytes={0}' -f $tail.Length)

    # ISO-8859-1: every byte maps to the same codepoint, string index == byte
    # offset, slicing can never drift.
    $encByte = [System.Text.Encoding]::GetEncoding(28591)
    $tailStr = $encByte.GetString($tail)
    $pos = $tailStr.LastIndexOf($MarkV1, [System.StringComparison]::Ordinal)
    if ($pos -lt 0) { Write-Log 'RESULT: FAIL no V1 mark in tail (plain template installer)'; exit 1 }
    $end = $tailStr.IndexOf($MarkEnd, $pos, [System.StringComparison]::Ordinal)
    if ($end -lt 0) { Write-Log 'RESULT: FAIL no END mark after V1'; exit 1 }
    $jsonStart = $pos + $MarkV1.Length
    if (($end + $MarkEnd.Length + 8) -gt $tailStr.Length) { Write-Log 'RESULT: FAIL trailer truncated (crc hex missing)'; exit 1 }
    $crcHex = $tailStr.Substring($end + $MarkEnd.Length, 8)
    $jsonBytes = $encByte.GetBytes($tailStr.Substring($jsonStart, $end - $jsonStart))
    $calc = Get-Crc32Hex -Bytes $jsonBytes
    if ($calc -ne $crcHex.ToLowerInvariant()) {
        Write-Log ('RESULT: FAIL crc mismatch calc={0} file={1}' -f $calc, $crcHex)
        exit 1
    }
    Write-Log ('trailer ok json_bytes={0} crc={1}' -f $jsonBytes.Length, $calc)

    # brand.json FIRST (client brand.py first-priority source): raw trailer JSON
    # bytes, UTF-8 no BOM - never re-serialize (`ConvertTo-Json` would
    # double-serialize, 2026-10-23 bug) and never let later failures eat it.
    [System.IO.File]::WriteAllBytes((Join-Path $OutDir 'brand.json'), $jsonBytes)
    Write-Log 'brand.json written'

    $jsonText = [System.Text.Encoding]::UTF8.GetString($jsonBytes)
    $appName = Get-JsonStrField -Text $jsonText -Key 'app_name'
    $agentCode = Get-JsonStrField -Text $jsonText -Key 'agent_code'
    $brandVersion = Get-JsonStrField -Text $jsonText -Key 'version'
    $iconB64 = Get-JsonStrField -Text $jsonText -Key 'icon_ico_b64'
    Write-Log ('brand parsed app_name_len={0} agent_code={1} version={2} logo_len={3}' -f $appName.Length, $agentCode, $brandVersion, $iconB64.Length)
    if ($agentCode -eq '') { Write-Log 'RESULT: FAIL agent_code empty in trailer'; exit 1 }

    # brand.ini: read by Inno GetIniString (UTF-16 LE, native Windows ini API)
    $ini = "[brand]`r`n" + ('app_name={0}' -f $appName) + "`r`n" + ('agent_code={0}' -f $agentCode) + "`r`n" + ('version={0}' -f $brandVersion) + "`r`n" + ('has_logo={0}' -f ($iconB64.Length -gt 100)) + "`r`n"
    $ini | Out-File -FilePath (Join-Path $OutDir 'brand.ini') -Encoding Unicode
    Write-Log 'brand.ini written'

    # brand.ico: brand icon (shortcuts/uninstall entry + client exe icon patch)
    if ($iconB64.Length -gt 100) {
        [System.IO.File]::WriteAllBytes((Join-Path $OutDir 'brand.ico'), [Convert]::FromBase64String($iconB64))
        Write-Log ('brand.ico written b64_len={0}' -f $iconB64.Length)
    } else {
        Write-Log 'no logo in trailer, brand.ico skipped'
    }

    # Optional: append the raw trailer bytes to the client exe tail.
    # 2026-10-27 PYINSTALLER COOKIE RULE: the bootloader locates its CArchive
    #   COOKIE by searching backwards for magic MEI\014\013\012\013\016
    #   (fields big-endian "!8sIIii64s") and computes archive_start from the
    #   cookie position minus pkglen. (Real-bootloader proof on PyInstaller
    #   6.22.2: a trailer after an INTACT cookie still boots, but a MISSING
    #   cookie reproduces the 1.0.20 field failure "Could not load PyInstaller's
    #   embedded PKG archive from the executable" -- on 1.0.20 the cookie was
    #   gone because icon_patch.ps1's UpdateResource dropped the whole overlay;
    #   see icon_patch.ps1 for that fix.) Keeping a VALID cookie at EOF with
    #   pkglen adjusted for [trailer]+[cookie] is the canonical geometry: the
    #   archive_start math stays exact for the bootloader and for any
    #   filesize-pkglen style tools. All trailer readers (this script, client
    #   app/brand.py, PHP t15_brand_trailer_read) locate the trailer by marker
    #   search, so the extra 88 cookie bytes at EOF are ignored by them.
    #   Idempotent: skip if the target already carries a trailer.
    if ($AppendToExe -ne '') {
        if (-not (Test-Path -LiteralPath $AppendToExe)) { Write-Log 'RESULT: FAIL append target not found'; exit 1 }
        $tail2 = Get-TailBytes -Path $AppendToExe -MaxBytes 2097152
        $tailStr2 = $encByte.GetString($tail2)
        if ($tailStr2.Contains($MarkV1)) {
            Write-Log 'append target already has trailer, idempotent skip'
        } else {
            $bodyLen = ($end + $MarkEnd.Length + 8) - $pos
            $body = New-Object byte[] $bodyLen
            [Array]::Copy($tail, $pos, $body, 0, $bodyLen)
            $tgtLen = [uint64](Get-Item -LiteralPath $AppendToExe).Length
            $cookieLen = 88
            $cookie = Get-TailBytes -Path $AppendToExe -MaxBytes $cookieLen
            $isPyi = $false
            if ($cookie.Length -ge $cookieLen) {
                $isPyi = $true
                for ($k = 0; $k -lt 8; $k++) {
                    if ($cookie[$k] -ne $script:MeiMagic[$k]) { $isPyi = $false; break }
                }
            }
            $newPkg = [uint64]0
            $newCookie = $null
            if ($isPyi) {
                # cookie fields are BIG-endian: pkglen@8, toc@12, toclen@16
                $pkgLen = ([uint64]$cookie[8] -shl 24) -bor ([uint64]$cookie[9] -shl 16) -bor ([uint64]$cookie[10] -shl 8) -bor [uint64]$cookie[11]
                $tocOff = ([uint64]$cookie[12] -shl 24) -bor ([uint64]$cookie[13] -shl 16) -bor ([uint64]$cookie[14] -shl 8) -bor [uint64]$cookie[15]
                $tocLen = ([uint64]$cookie[16] -shl 24) -bor ([uint64]$cookie[17] -shl 16) -bor ([uint64]$cookie[18] -shl 8) -bor [uint64]$cookie[19]
                $appendLen = [uint64](2 + $bodyLen + $cookieLen)
                if ($pkgLen -lt [uint64]$cookieLen -or $pkgLen -gt $tgtLen -or ($tocOff + $tocLen) -gt $pkgLen -or ($pkgLen + $appendLen) -ge [uint64]4294967295) {
                    Write-Log ('PyInstaller cookie sanity failed (pkglen={0} toc={1}+{2} target={3}), plain append fallback' -f $pkgLen, $tocOff, $tocLen, $tgtLen)
                    $isPyi = $false
                } else {
                    $newPkg = $pkgLen + $appendLen
                    $newCookie = New-Object byte[] $cookieLen
                    [Array]::Copy($cookie, $newCookie, $cookieLen)
                    $newCookie[8] = [byte](($newPkg -shr 24) -band 0xFF)
                    $newCookie[9] = [byte](($newPkg -shr 16) -band 0xFF)
                    $newCookie[10] = [byte](($newPkg -shr 8) -band 0xFF)
                    $newCookie[11] = [byte]($newPkg -band 0xFF)
                    Write-Log ('PyInstaller exe detected: pkglen {0} -> {1} (trailer {2}+2, cookie {3})' -f $pkgLen, $newPkg, $bodyLen, $cookieLen)
                }
            } else {
                Write-Log 'append target has no PyInstaller cookie at EOF, plain append'
            }
            $fs3 = [System.IO.File]::Open($AppendToExe, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write)
            try {
                $fs3.WriteByte(0x0A)
                $fs3.Write($body, 0, $body.Length)
                $fs3.WriteByte(0x0A)
                if ($isPyi) { $fs3.Write($newCookie, 0, $newCookie.Length) }
            } finally { $fs3.Close() }
            if ($isPyi) {
                # hard verify: the bootloader-visible cookie must be back at EOF
                $ck = Get-TailBytes -Path $AppendToExe -MaxBytes $cookieLen
                $bad = ''
                if ($ck.Length -ne $cookieLen) { $bad = 'file shorter than cookie' }
                else {
                    for ($k = 0; $k -lt 8; $k++) {
                        if ($ck[$k] -ne $script:MeiMagic[$k]) { $bad = 'cookie magic not at EOF'; break }
                    }
                    if ($bad -eq '') {
                        $got = ([uint64]$ck[8] -shl 24) -bor ([uint64]$ck[9] -shl 16) -bor ([uint64]$ck[10] -shl 8) -bor [uint64]$ck[11]
                        if ($got -ne $newPkg) { $bad = ('cookie pkglen readback {0} != {1}' -f $got, $newPkg) }
                    }
                }
                if ($bad -ne '') { Write-Log ('RESULT: FAIL pyinstaller cookie verify: {0}' -f $bad); exit 1 }
            }
            Write-Log ('trailer appended to client exe bytes={0}' -f (2 + $bodyLen + $(if ($isPyi) { $cookieLen } else { 0 })))
        }
    }
    Write-Log 'RESULT: OK'
    exit 0
} catch {
    Write-Log ('RESULT: FAIL exception: {0}' -f $_.Exception.ToString())
    exit 1
}

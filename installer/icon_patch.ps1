# test15 client exe icon/version-resource brand patcher (setup.iss ssPostInstall)
#   powershell -NoProfile -ExecutionPolicy Bypass -File icon_patch.ps1
#     -ExePath "<app>\<brand>.exe" -IcoPath "<tmp>\brand.ico"
#     [-AppName "<brand name>" -Version "<version>"]
# Duties (two independent tasks, either may fail without failing the other):
#   1) Use Win32 UpdateResource to write every size image of the brand ico into
#      the client exe RT_ICON / RT_GROUP_ICON resources (taskbar / explorer /
#      shortcut icons all become the brand icon);
#   2) When -AppName/-Version given, rewrite RT_VERSION (VS_VERSION_INFO) so the
#      explorer hover tooltip / properties dialog shows brand product name,
#      file description and version (not only the window title).
# Principles: every existing (name, lang) RT_ICON slot is overwritten with a
#   brand image (per-size match by ascending name size, missing sizes fall back
#   to the largest brand image); missing sizes are ADDED only when the brand ico
#   has more images than the exe has names; never delete entries; the group
#   icon is rebuilt for every language slot too. 2026-10-26: PyInstaller output
#   duplicates every icon name under two languages (0 + 1033); patching only
#   one language left default bytes behind (real-Windows install-verify FAIL
#   "missing=7") and the shell could still resolve the default icon.
#   version resource overwrites the (name, lang) slots already present in the
#   exe (PyInstaller output always has them); any failure -> nonzero exit,
#   the installer logs it and continues.
# 3) 2026-10-27: preserve the PE overlay. Win32 UpdateResource drops the data
#    appended after the last PE section -- for a PyInstaller exe that is the
#    whole CArchive (PKG) + cookie, and losing it kills the client on launch
#    ("Could not load PyInstaller's embedded PKG archive from the executable",
#    1.0.14..1.0.20 field failure, proven by the 1.0.20 install-verify
#    forensics artifact where the installed exe had no MEI cookie anywhere).
#    The whole overlay is saved before BeginUpdateResource and re-appended
#    afterwards if it did not survive, followed by a hard cookie-at-EOF check.
#
# 2026-10-24 HARD REQUIREMENT: this file must stay 100% pure ASCII.
# Windows PowerShell 5.1 reads BOM-less scripts using the system ANSI codepage
# (GBK on zh-CN). UTF-8 Chinese bytes decoded as GBK can swallow quote/brace
# characters and produce parser errors -> the script exits before doing any
# work -> client exe keeps default icon and unbranded version resources
# (2026-10-23 1.0.13 field failure). Pure ASCII decodes identically under every
# codepage, so this class of failure is impossible.
param(
    [Parameter(Mandatory = $true)][string]$ExePath,
    [string]$IcoPath = '',
    [string]$AppName = '',
    [string]$Version = ''
)
$ErrorActionPreference = 'Stop'
$RT_ICON = 3
$RT_GROUP_ICON = 14
$RT_VERSION = 16
# PyInstaller CArchive cookie magic bytes: "MEI\014\013\012\013\016"
$script:MeiMagic = [byte[]](0x4D, 0x45, 0x49, 0x0C, 0x0B, 0x0A, 0x0B, 0x0E)

$cs = @"
using System;
using System.Runtime.InteropServices;
public static class DoubaoPeRes {
    public delegate bool EnumResNameProc(IntPtr h, IntPtr type, IntPtr name, IntPtr lp);
    public delegate bool EnumResLangProc(IntPtr h, IntPtr type, IntPtr name, ushort lang, IntPtr lp);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern IntPtr LoadLibraryExW(string fn, IntPtr hFile, uint flags);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern bool FreeLibrary(IntPtr h);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern IntPtr FindResourceW(IntPtr h, IntPtr name, IntPtr type);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern IntPtr FindResourceExW(IntPtr h, IntPtr type, IntPtr name, ushort lang);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern IntPtr LoadResource(IntPtr h, IntPtr res);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern IntPtr LockResource(IntPtr res);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern uint SizeofResource(IntPtr h, IntPtr res);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool EnumResourceNamesW(IntPtr h, IntPtr type, EnumResNameProc cb, IntPtr lp);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool EnumResourceLanguagesW(IntPtr h, IntPtr type, IntPtr name, EnumResLangProc cb, IntPtr lp);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern IntPtr BeginUpdateResourceW(string fn, bool del);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool UpdateResourceW(IntPtr h, IntPtr type, IntPtr name, ushort lang, byte[] data, uint size);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool EndUpdateResourceW(IntPtr h, bool discard);
    [DllImport("version.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    public static extern bool VerQueryValueW(IntPtr pBlock, string lpSubBlock, out IntPtr lplpBuffer, out uint puLen);
}
"@
Add-Type -TypeDefinition $cs | Out-Null

# VS_VERSIONINFO binary builder, implemented in C# on purpose.
# 2026-10-24 root cause of "VersionInfo still default": the old PowerShell
# implementation passed child byte[] through @($st) into an [object[]] parameter.
# PowerShell's array subexpression operator FLATTENS a byte[] into individual
# System.Byte elements, so the container built garbage (or threw), and the
# damaged RT_VERSION blob lost the whole StringFileInfo subtree. Building the
# exact same layout in C# with MemoryStream removes every PowerShell collection
# quirk; the resulting blob is verified with VerQueryValue before it is written.
$csVer = @"
using System;
using System.IO;
using System.Text;

public static class DoubaoVerBlob {
    private static byte[] WStr(string s) { return Encoding.Unicode.GetBytes(s == null ? "" : s); }

    private static void Align4(MemoryStream ms) {
        while ((ms.Length & 3) != 0) ms.WriteByte(0);
    }

    private static byte[] Node(string key, ushort valueLen, ushort type, byte[] tail) {
        byte[] kb = WStr(key);
        using (MemoryStream ms = new MemoryStream()) {
            ms.Write(new byte[6], 0, 6);
            ms.Write(kb, 0, kb.Length);
            ms.Write(new byte[2], 0, 2);
            Align4(ms);
            if (tail != null && tail.Length > 0) ms.Write(tail, 0, tail.Length);
            Align4(ms);
            byte[] buf = ms.ToArray();
            if (buf.Length > 65535) throw new Exception("version node too large: " + buf.Length);
            int total = buf.Length;
            buf[0] = (byte)(total & 0xFF);
            buf[1] = (byte)((total >> 8) & 0xFF);
            buf[2] = (byte)(valueLen & 0xFF);
            buf[3] = (byte)((valueLen >> 8) & 0xFF);
            buf[4] = (byte)(type & 0xFF);
            buf[5] = (byte)((type >> 8) & 0xFF);
            return buf;
        }
    }

    private static byte[] Concat(params byte[][] parts) {
        int n = 0;
        for (int i = 0; i < parts.Length; i++) if (parts[i] != null) n += parts[i].Length;
        byte[] r = new byte[n];
        int o = 0;
        for (int i = 0; i < parts.Length; i++) {
            if (parts[i] == null) continue;
            Buffer.BlockCopy(parts[i], 0, r, o, parts[i].Length);
            o += parts[i].Length;
        }
        return r;
    }

    private static void PutW(byte[] b, int off, ushort v) {
        b[off] = (byte)(v & 0xFF);
        b[off + 1] = (byte)((v >> 8) & 0xFF);
    }

    // keys/values: StringTable entries in display order; ver4: major,minor,build,rev
    public static byte[] Build(ushort lang, ushort charset, string[] keys, string[] values, int[] ver4) {
        byte[][] entries = new byte[keys.Length][];
        for (int i = 0; i < keys.Length; i++) {
            byte[] vb = WStr(values[i]);
            byte[] withNull = new byte[vb.Length + 2];
            Buffer.BlockCopy(vb, 0, withNull, 0, vb.Length);
            // wValueLength for text nodes = WCHAR count INCLUDING the terminating null
            entries[i] = Node(keys[i], (ushort)(withNull.Length / 2), 1, withNull);
        }
        string stKey = lang.ToString("X4") + charset.ToString("X4");
        byte[] st = Node(stKey, 0, 1, Concat(entries));
        byte[] sfi = Node("StringFileInfo", 0, 1, st);

        byte[] tr = new byte[4];
        PutW(tr, 0, lang);
        PutW(tr, 2, charset);
        byte[] var = Node("Translation", 4, 0, tr);
        byte[] vfi = Node("VarFileInfo", 0, 1, var);

        byte[] fx = new byte[52];
        PutW(fx, 0, 0x04BD); PutW(fx, 2, 0xFEEF);      // dwSignature 0xFEEF04BD
        PutW(fx, 4, 0);      PutW(fx, 6, 1);           // dwStrucVersion 1.0
        PutW(fx, 8, (ushort)ver4[1]); PutW(fx, 10, (ushort)ver4[0]);   // fileVersion MS
        PutW(fx, 12, (ushort)ver4[3]); PutW(fx, 14, (ushort)ver4[2]);  // fileVersion LS
        PutW(fx, 16, (ushort)ver4[1]); PutW(fx, 18, (ushort)ver4[0]);  // productVersion MS
        PutW(fx, 20, (ushort)ver4[3]); PutW(fx, 22, (ushort)ver4[2]);  // productVersion LS
        PutW(fx, 24, 0x3F); PutW(fx, 26, 0);           // dwFileFlagsMask
        PutW(fx, 28, 0);     PutW(fx, 30, 0);          // dwFileFlags
        PutW(fx, 32, 4);     PutW(fx, 34, 4);          // dwFileOS VOS_NT_WINDOWS32
        PutW(fx, 36, 1);     PutW(fx, 38, 0);          // dwFileType VFT_APP
        PutW(fx, 40, 0);     PutW(fx, 42, 0);          // dwFileSubtype
        PutW(fx, 44, 0);     PutW(fx, 46, 0);          // dwFileDateMS
        PutW(fx, 48, 0);     PutW(fx, 50, 0);          // dwFileDateLS

        return Node("VS_VERSION_INFO", 52, 0, Concat(fx, sfi, vfi));
    }
}
"@
Add-Type -TypeDefinition $csVer | Out-Null

# ---------- brand ico parsing: returns @{ images = @(@{w;h;planes;bitcount;data}, ...) } ----------
function Read-IcoImages([string]$path) {
    $all = [System.IO.File]::ReadAllBytes($path)
    $count = [BitConverter]::ToUInt16($all, 4)
    if ($count -le 0) { throw 'ico has no image entries' }
    $imgs = @()
    for ($i = 0; $i -lt $count; $i++) {
        $o = 6 + $i * 16
        $w = [int]$all[$o]; if ($w -eq 0) { $w = 256 }
        $h = [int]$all[$o + 1]; if ($h -eq 0) { $h = 256 }
        $planes = [BitConverter]::ToUInt16($all, $o + 4)
        $bpp = [BitConverter]::ToUInt16($all, $o + 6)
        $sz = [BitConverter]::ToUInt32($all, $o + 8)
        $off = [BitConverter]::ToUInt32($all, $o + 12)
        $data = New-Object byte[] $sz
        [Array]::Copy($all, [int]$off, $data, 0, [int]$sz)
        # Keep the raw directory fields: a rebuilt GRPICONDIR must carry the
        # exact width/height/colorCount/planes/bitCount bytes from the ico file.
        $imgs += @{ w = $w; h = $h; planes = $planes; bitcount = $bpp; data = $data;
                    wByte = [int]$all[$o]; hByte = [int]$all[$o + 1]; colorCount = [int]$all[$o + 2] }
    }
    return , $imgs
}

function Pick-BrandImage($imgs, [int]$w, [int]$h) {
    foreach ($im in $imgs) {
        if ($im.w -eq $w -and $im.h -eq $h) { return $im }
    }
    $best = $imgs[0]
    foreach ($im in $imgs) {
        if (($im.w * $im.h) -gt ($best.w * $best.h)) { $best = $im }
    }
    return $best
}

# Build a GRPICONDIR that references the brand image slots. Using the brand
# ico's own directory bytes (width/height/colorCount/planes/bitCount) keeps the
# group directory consistent with the RT_ICON payloads -- the old code kept the
# PyInstaller entry table while swapping payloads for different sizes, which is
# an invalid icon group.
function New-GroupIconData($imgs, [int[]]$ids) {
    $n = $imgs.Count
    if ($n -ne $ids.Count) { throw ('group icon mapping mismatch: images={0} ids={1}' -f $n, $ids.Count) }
    $buf = New-Object byte[] (6 + 14 * $n)
    [BitConverter]::GetBytes([uint16]0).CopyTo($buf, 0)   # idReserved
    [BitConverter]::GetBytes([uint16]1).CopyTo($buf, 2)   # idType = icon
    [BitConverter]::GetBytes([uint16]$n).CopyTo($buf, 4)  # idCount
    for ($i = 0; $i -lt $n; $i++) {
        $im = $imgs[$i]
        $o = 6 + 14 * $i
        $buf[$o] = [byte]$im.wByte
        $buf[$o + 1] = [byte]$im.hByte
        $buf[$o + 2] = [byte]$im.colorCount
        $buf[$o + 3] = 0
        [BitConverter]::GetBytes([uint16]$im.planes).CopyTo($buf, $o + 4)
        [BitConverter]::GetBytes([uint16]$im.bitcount).CopyTo($buf, $o + 6)
        [BitConverter]::GetBytes([uint32]$im.data.Length).CopyTo($buf, $o + 8)
        [BitConverter]::GetBytes([uint16]$ids[$i]).CopyTo($buf, $o + 12)
    }
    return , $buf
}

# ---------- VS_VERSIONINFO binary building (RT_VERSION branding) ----------
# Layout: VS_VERSION_INFO > [StringFileInfo > StringTable(080404b0) > String*]
#                              + [VarFileInfo > Var(Translation=2052/1200)]
# The byte layout is produced by the C# DoubaoVerBlob.Build helper above (PS
# collection semantics are not used for binary assembly any more).
function New-VersionInfoBlob([uint16]$lang, [uint16]$charset, [System.Collections.IDictionary]$strings, [int[]]$ver4) {
    $keys = @()
    $vals = @()
    foreach ($k in $strings.Keys) { $keys += [string]$k; $vals += [string]$strings[$k] }
    return , [DoubaoVerBlob]::Build($lang, $charset, [string[]]$keys, [string[]]$vals, [int[]]$ver4)
}

# Parse one string out of a VS_VERSIONINFO blob (authoritative validation: this
# is exactly the Win32 API Explorer uses, so a successful read = Explorer will
# show the branded value).
function Get-VerString([byte[]]$blob, [string]$sub) {
    $h = [System.Runtime.InteropServices.GCHandle]::Alloc($blob, [System.Runtime.InteropServices.GCHandleType]::Pinned)
    try {
        $p = $h.AddrOfPinnedObject()
        $pb = [IntPtr]::Zero
        $ln = [uint32]0
        if (-not [DoubaoPeRes]::VerQueryValueW($p, $sub, [ref]$pb, [ref]$ln)) { return $null }
        if ($pb -eq [IntPtr]::Zero -or $ln -le 0) { return $null }
        return [System.Runtime.InteropServices.Marshal]::PtrToStringUni($pb)
    } finally {
        $h.Free()
    }
}

# "1.0.13" / "1.0.13.5" -> @(1,0,13,0); non-numeric segments safely become 0,
# missing segments padded with 0
function ConvertTo-Ver4([string]$ver) {
    $parts = @('0', '0', '0', '0')
    $seg = $ver.Split('.')
    for ($i = 0; $i -lt 4 -and $i -lt $seg.Count; $i++) {
        $n = 0
        if ([int]::TryParse($seg[$i], [ref]$n)) {
            if ($n -lt 0) { $n = 0 }
            if ($n -gt 65535) { $n = 65535 }
            $parts[$i] = [string]$n
        }
    }
    return , @([int]$parts[0], [int]$parts[1], [int]$parts[2], [int]$parts[3])
}

# ---------- read existing exe resource data ----------
function Get-ResData([IntPtr]$hMod, [IntPtr]$namePtr, [IntPtr]$type) {
    $hRes = [DoubaoPeRes]::FindResourceW($hMod, $namePtr, $type)
    if ($hRes -eq [IntPtr]::Zero) { return $null }
    return , (Read-ResData $hMod $hRes)
}

# Language-specific read (post-write verification of every RT_VERSION slot)
function Get-ResDataLang([IntPtr]$hMod, [IntPtr]$namePtr, [IntPtr]$type, [uint16]$lang) {
    $hRes = [DoubaoPeRes]::FindResourceExW($hMod, $type, $namePtr, $lang)
    if ($hRes -eq [IntPtr]::Zero) { return $null }
    return , (Read-ResData $hMod $hRes)
}

function Read-ResData([IntPtr]$hMod, [IntPtr]$hRes) {
    $size = [int][DoubaoPeRes]::SizeofResource($hMod, $hRes)
    if ($size -le 0) { return $null }
    $hGlob = [DoubaoPeRes]::LoadResource($hMod, $hRes)
    if ($hGlob -eq [IntPtr]::Zero) { return $null }
    $p = [DoubaoPeRes]::LockResource($hGlob)
    if ($p -eq [IntPtr]::Zero) { return $null }
    $bytes = New-Object byte[] $size
    [System.Runtime.InteropServices.Marshal]::Copy($p, $bytes, 0, $size)
    return , $bytes
}

function Get-Sha256Hex([byte[]]$b) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($b)).Replace('-', '') } finally { $sha.Dispose() }
}

# Overlay start of a PE file = end of the last section's raw data
# (max of PointerToRawData + SizeOfRawData). Everything from there to EOF is
# overlay: the PyInstaller CArchive (PKG) + cookie, any Authenticode table and
# any appended brand trailer. Returns -1 when there is no overlay or the file
# does not look like a PE.
function Get-OverlayStart([byte[]]$b) {
    if ($b.Length -lt 0x40) { return -1 }
    if ($b[0] -ne 0x4D -or $b[1] -ne 0x5A) { return -1 }
    $pe = [int][BitConverter]::ToUInt32($b, 0x3C)
    if (($pe + 24) -gt $b.Length) { return -1 }
    if ($b[$pe] -ne 0x50 -or $b[$pe + 1] -ne 0x45) { return -1 }
    $numSec = [int][BitConverter]::ToUInt16($b, $pe + 6)
    $optSize = [int][BitConverter]::ToUInt16($b, $pe + 20)
    $secOff = $pe + 4 + 20 + $optSize
    $end = [uint64]0
    for ($i = 0; $i -lt $numSec; $i++) {
        $o = $secOff + 40 * $i
        if (($o + 40) -gt $b.Length) { return -1 }
        $raw = [uint64][BitConverter]::ToUInt32($b, $o + 16)
        $ptr = [uint64][BitConverter]::ToUInt32($b, $o + 20)
        if ($raw -gt [uint64]0) {
            $e = $ptr + $raw
            if ($e -gt $end) { $end = $e }
        }
    }
    if ($end -le [uint64]0 -or $end -ge [uint64]$b.Length) { return -1 }
    return [int]$end
}

# Read the last $Bytes of a file (short-read safe).
function Get-TailBytesEx([string]$Path, [int]$Bytes) {
    $fs = [System.IO.File]::OpenRead($Path)
    try {
        $len = $fs.Length
        $read = [int][Math]::Min($Bytes, $len)
        $fs.Seek($len - $read, 'Begin') | Out-Null
        $buf = New-Object byte[] $read
        $off = 0
        while ($off -lt $read) {
            $n = $fs.Read($buf, $off, $read - $off)
            if ($n -le 0) { break }
            $off = $off + $n
        }
        return , $buf
    } finally { $fs.Close() }
}

# Big-endian uint32 read from a byte array (PyInstaller cookie fields are
# packed big-endian, format "!8sIIii64s").
function Get-Be32([byte[]]$b, [int]$off) {
    return ([uint64]$b[$off] -shl 24) -bor ([uint64]$b[$off + 1] -shl 16) -bor ([uint64]$b[$off + 2] -shl 8) -bor [uint64]$b[$off + 3]
}

# Resource name collection (enum callbacks write into script-scope variables)
$script:resNames = New-Object 'System.Collections.Generic.List[object]'
function Add-ResName([IntPtr]$h, [IntPtr]$type, [IntPtr]$name, [IntPtr]$lp) {
    # Integer resource IDs are small positive values; string names are pointers
    # (>= 64KB). Do NOT use -band here: PowerShell operator precedence around
    # bitwise/comparison operators differs between hosts and can silently
    # misclassify every name. A plain range check is unambiguous.
    $v = $name.ToInt64()
    if ($v -ge 0 -and $v -lt 65536) {
        $script:resNames.Add(@{ int = $true; id = [int]$v })
    } else {
        $script:resNames.Add(@{ int = $false; id = [System.Runtime.InteropServices.Marshal]::PtrToStringUni($name) })
    }
    return $true
}

$script:resLangs = New-Object 'System.Collections.Generic.List[int]'
function Add-ResLang([IntPtr]$h, [IntPtr]$type, [IntPtr]$name, [ushort]$lang, [IntPtr]$lp) {
    $script:resLangs.Add([int]$lang)
    return $true
}

# 2026-10-26: language enumeration on a LOAD_LIBRARY_AS_DATAFILE mapping proved
# unreliable under PS 5.1 (1.0.18 real-install evidence: the patch wrote brand
# bytes under lang 0 while the original PyInstaller entries lived under 1033,
# so the enumerated language was wrong/incomplete -- exactly the class of bug
# that hit RT_VERSION in 1.0.16). Rule: NEVER trust enumeration alone; union
# the enumerated languages with the well-known {0, 0x0409} set for every
# per-language decision (read AND write). Callers treat a missing slot as
# "nothing to do for this language", so writing an extra union language merely
# ADDS a branded slot (UpdateResourceW adds), never destroys anything.
function Get-SlotLangs([IntPtr]$hMod, [IntPtr]$type, [IntPtr]$namePtr, [int[]]$wellKnown) {
    $found = @()
    try {
        $script:resLangs.Clear()
        [DoubaoPeRes]::EnumResourceLanguagesW($hMod, $type, $namePtr,
            $script:cbResLang, [IntPtr]::Zero) | Out-Null
        if ($script:resLangs.Count -gt 0) { $found = @($script:resLangs) }
    } catch {
        Write-Host ("language enumeration unavailable, falling back to well-known set: {0}" -f $_.Exception.Message)
    }
    return , @((@($found) + @($wellKnown)) | Sort-Object -Unique)
}

# Long-lived typed delegate instances. PS 5.1 converts a script block literal
# to a delegate at every call site; after dozens of alternating
# EnumResourceLanguagesW / EnumResourceNamesW calls it has been observed
# (2026-10-26 GH run 34, "Build master installer" gate) to DynamicInvoke a
# callback through the WRONG delegate type -> native callback with (IntPtr,
# IntPtr, IntPtr, IntPtr) hits the lang signature (ushort slot) and aborts with
# "Argument types do not match" attributed to the statement after the call.
# One pre-built delegate per callback kind removes every per-call conversion.
$script:cbResName = [DoubaoPeRes+EnumResNameProc]{ param($h, $t, $n, $lp) Add-ResName $h $t $n $lp }
$script:cbResLang = [DoubaoPeRes+EnumResLangProc]{ param($h, $t, $nm, $lg, $lp) Add-ResLang $h $t $nm $lg $lp }

try {
    if (-not (Test-Path -LiteralPath $ExePath)) { throw "client exe not found: $ExePath" }

    # Two independent tasks: icon replace (needs brand ico) / version resource
    # branding (needs AppName or Version)
    $wantIcon = ($IcoPath -ne '') -and (Test-Path -LiteralPath $IcoPath)
    $wantVersion = ($AppName -ne '') -or ($Version -ne '')
    if (-not $wantIcon -and -not $wantVersion) {
        throw 'no brand ico / AppName / Version provided, nothing to do'
    }
    if ($IcoPath -ne '' -and -not $wantIcon) {
        Write-Host ("brand ico not found, skip icon replace: {0}" -f $IcoPath)
    }

    $brandImgs = $null
    if ($wantIcon) {
        $brandImgs = Read-IcoImages $IcoPath
        Write-Host ("brand ico: {0} images ({1})" -f $brandImgs.Count,
            (($brandImgs | ForEach-Object { "{0}x{1}" -f $_.w, $_.h }) -join ','))
    }

    # 1) Map the exe read-only, enumerate existing resources and load all data
    $LOAD_LIBRARY_AS_DATAFILE = 2
    $hMod = [DoubaoPeRes]::LoadLibraryExW($ExePath, [IntPtr]::Zero, $LOAD_LIBRARY_AS_DATAFILE)
    if ($hMod -eq [IntPtr]::Zero) { throw 'LoadLibraryEx(datafile map) failed' }

    $iconNames = @()
    $groupNames = @()
    $verSlots = @()          # existing RT_VERSION (name, lang) slots, overwritten in place
    try {
        if ($wantIcon) {
            $script:resNames.Clear()
            [DoubaoPeRes]::EnumResourceNamesW($hMod, [IntPtr]$RT_ICON, $script:cbResName, [IntPtr]::Zero) | Out-Null
            foreach ($n in $script:resNames) { $iconNames += $n }
            $script:resNames.Clear()
            [DoubaoPeRes]::EnumResourceNamesW($hMod, [IntPtr]$RT_GROUP_ICON, $script:cbResName, [IntPtr]::Zero) | Out-Null
            foreach ($n in $script:resNames) { $groupNames += $n }
            if ($iconNames.Count -eq 0 -or $groupNames.Count -eq 0) { throw 'no icon resources found in exe (not an icon build?)' }
        }

        # RT_VERSION slot enumeration (PyInstaller output always has one: name usually integer 1)
        $script:resNames.Clear()
        [DoubaoPeRes]::EnumResourceNamesW($hMod, [IntPtr]$RT_VERSION, $script:cbResName, [IntPtr]::Zero) | Out-Null
        foreach ($n in $script:resNames) {
            if ($n.int) { $namePtr = [IntPtr]$n.id } else { $namePtr = [System.Runtime.InteropServices.Marshal]::StringToHGlobalUni($n.id) }
            try {
                $script:resLangs.Clear()
                [DoubaoPeRes]::EnumResourceLanguagesW($hMod, [IntPtr]$RT_VERSION, $namePtr,
                    $script:cbResLang, [IntPtr]::Zero) | Out-Null
                if ($script:resLangs.Count -eq 0) {
                    $verSlots += @{ name = $n; lang = 0x0409 }
                } else {
                    foreach ($lg in $script:resLangs) { $verSlots += @{ name = $n; lang = [int]$lg } }
                }
            } finally {
                if (-not $n.int) { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($namePtr) }
            }
        }

        # Existing RT_ICON slots collected per (name, lang) pair.
        # 2026-10-24 field failure: PyInstaller exe carried 14 icon entries while
        # the brand ico only has 7 sizes. Replacing only the size-matched slots
        # left 7 default icons behind -> Explorer could show the old icon, and
        # the byte-level check reported missing=7.
        # 2026-10-26 field failure (1.0.18 real-Windows install-verify): the exe
        # carries EVERY icon name under TWO languages (lang 0 + 1033, 14 slots
        # for 7 names; the RT_GROUP_ICON name=1 is duplicated the same way).
        # Keeping only the first enumerated language per name left the second
        # language slots with their PyInstaller default bytes (byte check:
        # missing=7) -- and the shell's resource language fallback can resolve
        # those, so Explorer may still show the default icon. We now collect
        # every (name, lang) pair and overwrite ALL of them with brand bytes.
        $iconPairs = @()         # @{ nameId; lang; w; h }  (w/h = 0 when the slot does not exist yet)
        $nameInfo = @{}          # icon name id -> @{ name; area } (first real pair wins)
        foreach ($n in $iconNames) {
            if (-not $n.int) { continue }   # GRPICONDIR nID is a WORD: int IDs only
            $namePtr = [IntPtr]$n.id
            $langs = Get-SlotLangs $hMod ([IntPtr]$RT_ICON) $namePtr @(0, 0x0409)
            foreach ($lg in $langs) {
                $data = Get-ResDataLang $hMod $namePtr ([IntPtr]$RT_ICON) ([uint16]$lg)
                $w = 0; $h = 0
                if ($data -ne $null -and $data.Length -ge 40) {
                    # BITMAPINFOHEADER: biWidth@4, biHeight@8(real height = 2x, incl AND mask), biBitCount@14
                    $w = [BitConverter]::ToInt32($data, 4)
                    $h = [int]([BitConverter]::ToInt32($data, 8) / 2)
                }
                # Keep pairs whose slot does not exist yet (w=h=0): the brand
                # image is still WRITTEN for those languages (UpdateResourceW
                # adds them), so no resolvable language can keep default bytes.
                $iconPairs += @{ nameId = $n.id; lang = [int]$lg; w = $w; h = $h }
                if ($w -gt 0 -and -not $nameInfo.ContainsKey($n.id)) {
                    $nameInfo[$n.id] = @{ name = $n; area = $w * $h }
                }
            }
        }
        # ascending pixel size so brand image i lands on the i-th smallest name
        $iconNameOrder = @($nameInfo.Values | Sort-Object @{ Expression = { $_.area } }, @{ Expression = { $_.name.id } })

        # Raw group icon data (needed when rebuilding). Same 2026-10-26 rule as
        # RT_ICON: collect EVERY (name, lang) pair via the union language set --
        # the group icon is also duplicated per language in PyInstaller output,
        # and a stale language slot would keep the pre-patch entry table.
        $groupPlan = @()
        foreach ($g in $groupNames) {
            $namePtr = [IntPtr]::Zero
            $gFree = $false
            if ($g.int) { $namePtr = [IntPtr]$g.id } else { $namePtr = [System.Runtime.InteropServices.Marshal]::StringToHGlobalUni($g.id); $gFree = $true }
            try {
                $langs = Get-SlotLangs $hMod ([IntPtr]$RT_GROUP_ICON) $namePtr @(0, 0x0409)
                foreach ($lg in $langs) {
                    $data = Get-ResDataLang $hMod $namePtr ([IntPtr]$RT_GROUP_ICON) ([uint16]$lg)
                    if ($data -ne $null) {
                        $groupPlan += @{ name = $g; lang = [int]$lg; data = $data }
                    }
                }
            } finally {
                if ($gFree) { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($namePtr) }
            }
        }
    } finally {
        [DoubaoPeRes]::FreeLibrary($hMod) | Out-Null
    }

    if ($wantIcon -and $iconPairs.Count -eq 0) { throw 'failed to read exe icon resources' }

    # 2) Map brand images onto every icon name and write them into EVERY
    #    (name, lang) slot (extra names repeat the largest brand image so no
    #    default icon bytes survive; the group directory lists the first
    #    brandImgs.Count names, which carry the real per-size brand images).
    $iconWrites = @()
    if ($wantIcon) {
        $brandImgs = @($brandImgs | Sort-Object @{ Expression = { $_.w * $_.h } })
        $maxId = 0
        foreach ($ni in $iconNameOrder) { if ($ni.name.id -gt $maxId) { $maxId = $ni.name.id } }
        $need = [Math]::Max($iconNameOrder.Count, $brandImgs.Count)
        for ($i = 0; $i -lt $need; $i++) {
            if ($i -lt $iconNameOrder.Count) {
                $nm = $iconNameOrder[$i].name
                $im = $brandImgs[[Math]::Min($i, $brandImgs.Count - 1)]
            } else {
                $maxId++
                $nm = @{ int = $true; id = $maxId }
                $im = $brandImgs[$brandImgs.Count - 1]
                # new slots have no existing language: reuse the group language
                $gl = $(if ($groupPlan.Count -gt 0) { $groupPlan[0].lang } else { 0x0409 })
                $iconPairs += @{ nameId = $nm.id; lang = [int]$gl; w = 0; h = 0 }
            }
            foreach ($p in ($iconPairs | Where-Object { $_.nameId -eq $nm.id })) {
                $iconWrites += @{ name = $nm; lang = $p.lang; data = $im.data; bw = $im.w; bh = $im.h }
            }
            Write-Host ("RT_ICON name {0}: brand {1}x{2} -> {3} language slot(s) ({4} bytes each)" -f $nm.id, $im.w, $im.h, @($iconPairs | Where-Object { $_.nameId -eq $nm.id }).Count, $im.data.Length)
        }
        # GRPICONDIR references the first brandImgs.Count names (real brand sizes)
        $groupIds = @()
        for ($i = 0; $i -lt [Math]::Min($brandImgs.Count, $iconNameOrder.Count); $i++) { $groupIds += [int]$iconNameOrder[$i].name.id }
        Write-Host ("icon mapping complete: {0} names -> {1} (name,lang) slots written, group lists {2} brand images" -f $iconNameOrder.Count, $iconWrites.Count, $groupIds.Count)
    }

    # 2.5) Brand version resource blob (hover tooltip / properties dialog show
    #      brand name + version)
    $verBlob = $null
    if ($wantVersion) {
        $exeFile = [System.IO.Path]::GetFileName($ExePath)
        $exeBase = [System.IO.Path]::GetFileNameWithoutExtension($ExePath)
        $brand = $AppName; if ($brand -eq '') { $brand = $exeBase }
        $verStr = $Version; if ($verStr -eq '') { $verStr = '1.0.0.0' }
        $ver4 = ConvertTo-Ver4 $verStr
        $strings = [ordered]@{
            CompanyName       = $brand
            FileDescription   = $brand
            FileVersion       = ('{0}.{1}.{2}.{3}' -f $ver4[0], $ver4[1], $ver4[2], $ver4[3])
            InternalName      = $exeBase
            LegalCopyright    = 'Copyright (C) 2026'
            OriginalFilename  = $exeFile
            ProductName       = $brand
            ProductVersion    = $verStr
        }
        $verBlob = New-VersionInfoBlob 2052 1200 $strings $ver4
        # Authoritative self-check before touching the exe: VerQueryValue is the
        # same API Explorer / Get-Item VersionInfo uses. If this cannot read the
        # brand strings back, the blob layout is wrong and we must not write it
        # (a broken blob silently keeps Explorer on the default values).
        $chkName = Get-VerString $verBlob '\StringFileInfo\080404B0\ProductName'
        $chkDesc = Get-VerString $verBlob '\StringFileInfo\080404B0\FileDescription'
        if ($chkName -ne $brand -or $chkDesc -ne $brand) {
            throw ("version blob self-check failed: ProductName='{0}' FileDescription='{1}' expected '{2}'" -f $chkName, $chkDesc, $brand)
        }
        Write-Host ("brand version resource: {0} v{1} ({2} bytes, {3} existing slots) self-check OK" -f $brand, $verStr, $verBlob.Length, $verSlots.Count)
    }

    # 2.9) Save the PE overlay (everything after the last section's raw data)
    #      BEFORE touching the exe. Win32 UpdateResource rewrites the whole PE
    #      image and the overlay region is NOT guaranteed to survive. Ground
    #      truth (2026-10-27, 1.0.20 install-verify forensics artifact +
    #      user's real machine): the installed client exe contained NO
    #      PyInstaller cookie at all -- UpdateResource had dropped the entire
    #      overlay, i.e. the PyInstaller CArchive (PKG) + its cookie, and the
    #      client died on launch with "Could not load PyInstaller's embedded
    #      PKG archive from the executable". The old code only preserved a
    #      brand trailer by marker search, which is useless when the archive
    #      itself is gone. Save the WHOLE overlay (PKG archive + cookie + any
    #      appended brand trailer) and re-append it after the update.
    $savedOverlay = $null
    $hadPyiCookie = $false
    try {
        $allBytes = [System.IO.File]::ReadAllBytes($ExePath)
        $ovStart = Get-OverlayStart $allBytes
        if ($ovStart -ge 0) {
            $savedOverlay = New-Object byte[] ($allBytes.Length - $ovStart)
            [Array]::Copy($allBytes, $ovStart, $savedOverlay, 0, $savedOverlay.Length)
            Write-Host ("overlay saved: start={0} bytes={1}" -f $ovStart, $savedOverlay.Length)
        } else {
            Write-Host 'no overlay detected (file ends at last PE section)'
        }
        if ($allBytes.Length -ge 88) {
            $hadPyiCookie = $true
            for ($k = 0; $k -lt 8; $k++) {
                if ($allBytes[$allBytes.Length - 88 + $k] -ne $script:MeiMagic[$k]) { $hadPyiCookie = $false; break }
            }
        }
        Write-Host ("pre-patch state: hadPyiCookie={0} fileSize={1}" -f $hadPyiCookie, $allBytes.Length)
    } catch {
        Write-Host ("overlay pre-scan failed: {0}" -f $_.Exception.Message)
        $savedOverlay = $null
    }

    # 3) Write resources: BeginUpdate -> replace all RT_ICON -> update group
    #    icon entry bytes -> RT_VERSION brand overwrite -> EndUpdate
    $verTargets = @()
    $hUpd = [DoubaoPeRes]::BeginUpdateResourceW($ExePath, $false)
    if ($hUpd -eq [IntPtr]::Zero) { throw 'BeginUpdateResource failed (file locked / permission?)' }

    $ok = $true
    try {
        foreach ($w in $iconWrites) {
            $namePtr = [IntPtr]$w.name.id
            $nd = $w.data
            $r = [DoubaoPeRes]::UpdateResourceW($hUpd, [IntPtr]$RT_ICON, $namePtr, [uint16]$w.lang, $nd, [uint32]$nd.Length)
            if (-not $r) { throw ("UpdateResource(RT_ICON {0}) failed, Win32 error {1}" -f $w.name.id, [Runtime.InteropServices.Marshal]::GetLastWin32Error()) }
        }
        if ($wantIcon -and $groupPlan.Count -gt 0) {
            $newGroup = New-GroupIconData $brandImgs $groupIds
            foreach ($g in $groupPlan) {
                if ($g.name.int) { $namePtr = [IntPtr]$g.name.id } else { $namePtr = [System.Runtime.InteropServices.Marshal]::StringToHGlobalUni($g.name.id) }
                try {
                    $r = [DoubaoPeRes]::UpdateResourceW($hUpd, [IntPtr]$RT_GROUP_ICON, $namePtr, [uint16]$g.lang, $newGroup, [uint32]$newGroup.Length)
                    if (-not $r) { throw ("UpdateResource(RT_GROUP_ICON) failed, Win32 error {0}" -f [Runtime.InteropServices.Marshal]::GetLastWin32Error()) }
                } finally {
                    if (-not $g.name.int) { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($namePtr) }
                }
            }
        }
        # RT_VERSION branding: write the brand blob into EVERY (name, lang)
        # slot the exe can possibly expose. 2026-10-24 field failure: 1.0.16
        # still reported the DEFAULT ProductName while exit code was 0 -- the exe
        # carried the version resource under a language that our enumeration
        # did not surface (neutral 0 / 1033 / 2052 variants), so we only ADDED
        # a new slot and Windows kept reading the untouched original one.
        # Fix: never rely on enumeration alone. Union of enumerated slots plus
        # the well-known name=1 lang={0,0x0409,0x0804} combinations, deduped.
        # Every slot receives the same branded blob, so whichever one Windows
        # resolves first is branded.
        if ($verBlob -ne $null) {
            $targets = @()
            foreach ($v in @($verSlots)) { $targets += $v }
            foreach ($lg in @(0, 0x0409, 0x0804)) {
                $targets += @{ name = @{ int = $true; id = 1 }; lang = [int]$lg }
            }
            $seen = @{}
            $uniq = @()
            foreach ($t in $targets) {
                $tk = ([string]$t.name.id) + '/' + ([string]$t.lang)
                if ($seen.ContainsKey($tk)) { continue }
                $seen[$tk] = $true
                $uniq += $t
            }
            foreach ($v in $uniq) {
                if ($v.name.int) { $namePtr = [IntPtr]$v.name.id } else { $namePtr = [System.Runtime.InteropServices.Marshal]::StringToHGlobalUni($v.name.id) }
                try {
                    $r = [DoubaoPeRes]::UpdateResourceW($hUpd, [IntPtr]$RT_VERSION, $namePtr, [uint16]$v.lang, $verBlob, [uint32]$verBlob.Length)
                    if (-not $r) { throw ("UpdateResource(RT_VERSION {0}/{1:x4}) failed, Win32 error {2}" -f $v.name.id, $v.lang, [Runtime.InteropServices.Marshal]::GetLastWin32Error()) }
                } finally {
                    if (-not $v.name.int) { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($namePtr) }
                }
            }
            $verTargets = $uniq
            Write-Host ("RT_VERSION slots written: {0}" -f (($uniq | ForEach-Object { '{0}/{1:x4}' -f $_.name.id, $_.lang }) -join ','))
        }
    } catch {
        $ok = $false
        [DoubaoPeRes]::EndUpdateResourceW($hUpd, $true) | Out-Null   # abort and roll back
        throw
    }
    if (-not [DoubaoPeRes]::EndUpdateResourceW($hUpd, $false)) {
        throw ("EndUpdateResource failed, Win32 error {0}" -f [Runtime.InteropServices.Marshal]::GetLastWin32Error())
    }

    # 3.5) Read-back verification: reopen the rewritten exe and prove, through
    #      the same Win32 resource APIs Windows uses, that every RT_VERSION slot
    #      exposes the brand strings and every RT_ICON slot carries brand bytes.
    #      No more "exit 0 but Explorer still shows the default name" outcomes.
    $hChk = [DoubaoPeRes]::LoadLibraryExW($ExePath, [IntPtr]::Zero, 2)
    if ($hChk -eq [IntPtr]::Zero) { throw 'post-write verification: map exe failed' }
    try {
        if ($verBlob -ne $null) {
            $seenSlots = @{}
            foreach ($v in $verTargets) {
                $slotKey = '{0}/{1:x4}' -f $v.name.id, $v.lang
                if ($seenSlots.ContainsKey($slotKey)) { continue }
                $seenSlots[$slotKey] = $true
                $vnPtr = [IntPtr]::Zero
                $vnFree = $false
                if ($v.name.int) { $vnPtr = [IntPtr]$v.name.id }
                else { $vnPtr = [System.Runtime.InteropServices.Marshal]::StringToHGlobalUni([string]$v.name.id); $vnFree = $true }
                try {
                    $read = Get-ResDataLang $hChk $vnPtr ([IntPtr]$RT_VERSION) ([uint16]$v.lang)
                } finally {
                    if ($vnFree) { [System.Runtime.InteropServices.Marshal]::FreeHGlobal($vnPtr) }
                }
                if ($read -eq $null) { throw ("post-write: RT_VERSION {0} missing" -f $slotKey) }
                $pn = Get-VerString $read '\StringFileInfo\080404b0\ProductName'
                $fd = Get-VerString $read '\StringFileInfo\080404b0\FileDescription'
                if ($pn -ne $brand -or $fd -ne $brand) {
                    throw ("post-write: RT_VERSION {0} ProductName='{1}' FileDescription='{2}' expected '{3}'" -f $slotKey, $pn, $fd, $brand)
                }
                Write-Host ("RT_VERSION verified {0}: ProductName={1}" -f $slotKey, $pn)
            }
        }
        if ($wantIcon) {
            # Byte-level completeness proof: re-enumerate EVERY RT_ICON name in
            # the rewritten exe and require every readable (name, lang) slot to
            # carry brand image bytes. 2026-10-26 install-verify finding: the
            # old check only read back the slots we intentionally wrote, so
            # slots under a second language kept PyInstaller default bytes
            # invisibly (real-Windows byte check: exe_icons=14 missing=7).
            $brandHash = @{}
            foreach ($im in $brandImgs) { $brandHash[(Get-Sha256Hex $im.data)] = $true }
            # Use the PRE-update name list: the update only writes brand bytes
            # into existing icon names (plus explicitly created new slots), so
            # re-enumerating names here is unnecessary native-callback work.
            $chkNames = @($iconNames)
            $checked = 0
            foreach ($nm in $chkNames) {
                if (-not $nm.int) { continue }
                $langs = Get-SlotLangs $hChk ([IntPtr]$RT_ICON) ([IntPtr]$nm.id) @(0, 0x0409)
                foreach ($lg in $langs) {
                    $read = Get-ResDataLang $hChk ([IntPtr]$nm.id) ([IntPtr]$RT_ICON) ([uint16]$lg)
                    if ($read -eq $null) { continue }   # language slot absent: nothing to check
                    if (-not $brandHash.ContainsKey((Get-Sha256Hex $read))) {
                        throw ("post-write: RT_ICON {0}/{1:x4} payload is NOT a brand image (stale default bytes)" -f $nm.id, $lg)
                    }
                    $checked++
                }
            }
            if ($checked -lt $brandImgs.Count) { throw ("post-write: only {0} icon slots readable, expected at least {1}" -f $checked, $brandImgs.Count) }
            Write-Host ("RT_ICON verified: {0} slots carry brand image bytes" -f $checked)
        }
    } finally {
        [DoubaoPeRes]::FreeLibrary($hChk) | Out-Null
    }

    # 4) Restore the overlay if the resource update dropped or altered it, then
    #    hard-verify the PyInstaller cookie is back at EOF (the bootloader reads
    #    it from the last 88 bytes and computes archive_start = file_size -
    #    pkglen, so a lost/misplaced cookie = client cannot boot at all).
    if ($savedOverlay -ne $null -and $savedOverlay.Length -gt 0) {
        $tailNow = Get-TailBytesEx $ExePath $savedOverlay.Length
        $same = ($tailNow.Length -eq $savedOverlay.Length) -and ((Get-Sha256Hex $tailNow) -eq (Get-Sha256Hex $savedOverlay))
        if ($same) {
            Write-Host ("overlay preserved by UpdateResource ({0} bytes), no restore needed" -f $savedOverlay.Length)
        } else {
            $done = $false
            for ($att = 1; $att -le 2 -and -not $done; $att++) {
                try {
                    $fs4 = [System.IO.File]::Open($ExePath, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write)
                    try { $fs4.Write($savedOverlay, 0, $savedOverlay.Length) } finally { $fs4.Close() }
                    $done = $true
                } catch {
                    Write-Host ("overlay re-append attempt {0} failed: {1}" -f $att, $_.Exception.Message)
                    Start-Sleep -Milliseconds 800
                }
            }
            if (-not $done) { throw 'overlay re-append failed (file locked?) - PyInstaller PKG would be lost' }
            Write-Host ("overlay re-appended after resource update: {0} bytes" -f $savedOverlay.Length)
        }
    }
    if ($hadPyiCookie) {
        $ck = Get-TailBytesEx $ExePath 88
        $bad = ''
        if ($ck.Length -ne 88) {
            $bad = 'file shorter than a cookie'
        } else {
            for ($k = 0; $k -lt 8; $k++) {
                if ($ck[$k] -ne $script:MeiMagic[$k]) { $bad = 'cookie magic not at EOF'; break }
            }
        }
        if ($bad -eq '') {
            $plen = Get-Be32 $ck 8
            $flen = [uint64](Get-Item -LiteralPath $ExePath).Length
            if ($plen -lt [uint64]88 -or $plen -gt $flen) { $bad = ('cookie pkglen {0} invalid for file size {1}' -f $plen, $flen) }
        }
        if ($bad -ne '') { throw ('PyInstaller PKG cookie check FAILED after patch: ' + $bad) }
        Write-Host 'PyInstaller PKG cookie verified at EOF (archive intact)'
    }
    Write-Host ("client brand resource patch done: icons {0} entries/{1} groups, version resource {2}" -f $(if ($wantIcon) { $iconWrites.Count } else { 'skipped' }), $(if ($wantIcon) { $groupPlan.Count } else { 'skipped' }), $(if ($verBlob -ne $null) { 'written' } else { 'skipped' }))
    exit 0
} catch {
    $ln = 0
    try { $ln = $_.InvocationInfo.ScriptLineNumber } catch { $ln = 0 }
    Write-Host ("brand resource patch failed at line {0}: {1}" -f $ln, $_.Exception.Message)
    exit 1
}

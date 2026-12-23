# test15 客户端安装包分片回传(6 路并发)—— 2026-12-23 第三十八批
#
# 为什么要拆成独立文件(而不是把一大段脚本塞在 workflow 的 run: 里):
#   1) workflow 里内联的脚本一旦有语法错, 要等打包(3 分钟)跑完才发现, 白等;
#      拆成文件后, 构建前有一道 PowerShell 语法闸门(ParseFile), 2 秒就报错并指出行号。
#   2) 踩过的坑: PowerShell 单引号串里如果出现「反斜杠 + 单引号」的组合,
#      词法会把后面一大段当成字符串吞掉 → 花括号不再配对 →
#      "Missing closing '}' in statement block" (报错还指向几行之外, 极难定位)。
#      所以本文件里**一个反斜杠都不写**, 需要反斜杠时用 [char]92。
#
# 参数: -ExePath 安装包路径(默认自动找) / -Api 回传接口前缀 / -Token 回传令牌
#       -Version 版本号 / -ChunkSizeMB 分片大小(MB) / -Throttle 并发路数
param(
    [string]$ExePath = '',
    [string]$Api = '',
    [string]$Token = '',
    [string]$Version = '',
    [int]$ChunkSizeMB = 8,
    [int]$Throttle = 6
)

$ErrorActionPreference = 'Stop'

if (-not $ExePath) {
    $exe = Get-ChildItem 'client-src/installer_out/doubao-*.exe' |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $exe) { throw '未找到安装器产物 client-src/installer_out/doubao-*.exe' }
    $ExePath = $exe.FullName
}
if (-not $Api) { $Api = ($env:SITE_URL.TrimEnd('/')) + '/api/gh_build' }
if (-not $Token) { $Token = $env:UPLOAD_TOKEN }
if (-not $Version) { $Version = $env:VERSION }

$fileInfo = Get-Item -LiteralPath $ExePath
$exeSize = [int64]$fileInfo.Length
$chunkSize = $ChunkSizeMB * 1MB
$total = [int][math]::Ceiling($exeSize / $chunkSize)
$fullSha = (Get-FileHash -LiteralPath $ExePath -Algorithm SHA256).Hash.ToLower()
$uploadId = -join ((1..24) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
$tmpDir = Join-Path $env:TEMP ('t15chunk_' + $uploadId)
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
Write-Host ('artifact: {0} size={1}' -f $fileInfo.Name, $exeSize)
Write-Host ('total chunks = {0} (chunkSize={1}MB, 并发 {2})' -f $total, $ChunkSizeMB, $Throttle)

# 失败片汇总(线程安全, 跨 runspace 共享同一个对象)
$failed = [System.Collections.Concurrent.ConcurrentBag[string]]::new()

# 6 路并发: 每片按文件偏移 Seek 流式读 8MB(不把 273MB 整个读进内存),
# 临时文件名带 index+uploadId(并发不串片), 失败用 ConcurrentBag 汇总,
# 任何一片失败就抛错, **不执行 complete**(避免落库半个安装包)。
0..($total - 1) | ForEach-Object -Parallel {
    $ErrorActionPreference = 'Stop'
    $i = $_
    $api = $using:api
    $uploadId = $using:uploadId
    $token = $using:token
    $exePath = $using:exePath
    $chunkSize = $using:chunkSize
    $total = $using:total
    $exeSize = $using:exeSize
    $tmpDir = $using:tmpDir
    $failed = $using:failed
    $take = [int][math]::Min($chunkSize, $exeSize - $i * $chunkSize)
    $tmp = Join-Path $tmpDir ('c{0}_{1}.bin' -f $i, $uploadId)
    try {
        $buf = New-Object byte[] $take
        $fs = [System.IO.File]::Open($exePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
        try {
            [void]$fs.Seek([int64]$i * $chunkSize, [System.IO.SeekOrigin]::Begin)
            $off = 0
            while ($off -lt $take) {
                $n = $fs.Read($buf, $off, $take - $off)
                if ($n -le 0) { break }
                $off += $n
            }
            if ($off -ne $take) { throw ('短读: {0}/{1}' -f $off, $take) }
        } finally { $fs.Dispose() }
        [System.IO.File]::WriteAllBytes($tmp, $buf)
        $sha = (Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash.ToLower()
        # 反斜杠换成正斜杠: 用 [char]92 / [char]47, 不写字面反斜杠
        $tmpUrl = $tmp.Replace([char]92, [char]47)
        $ok = $false
        for ($a = 1; $a -le 6 -and -not $ok; $a++) {
            try {
                $r = curl.exe -sS --max-time 900 -H ('X-T15-Token: ' + $token) -F ('upload_id=' + $uploadId) -F ('index=' + ($i + 1)) -F ('total=' + $total) -F ('sha256=' + $sha) -F ('file=@' + $tmpUrl) ($api + '/chunk')
                if ($LASTEXITCODE -ne 0) { throw ('curl exit ' + $LASTEXITCODE) }
                if ($r -notmatch '"code":0') { throw ('分片被拒绝: ' + $r) }
                $ok = $true
            } catch {
                Write-Output ('chunk {0}/{1} 第 {2} 次失败: {3}' -f ($i + 1), $total, $a, $_)
                if ($a -lt 6) { Start-Sleep -Seconds (10 * $a) }
            }
        }
        if ($ok) {
            Write-Output ('chunk {0}/{1} ok size={2} sha={3}' -f ($i + 1), $total, $take, $sha.Substring(0, 12))
        } else {
            $failed.Add(('chunk {0}/{1} 重试耗尽' -f ($i + 1), $total))
        }
    } catch {
        $failed.Add(('chunk {0}/{1} 异常: {2}' -f ($i + 1), $total, $_))
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
} -ThrottleLimit $Throttle | Out-Host

if ($failed.Count -gt 0) {
    $failed | ForEach-Object { Write-Host ('FAILED: ' + $_) }
    throw ('分片上传失败 {0} 片 —— 不执行 complete, 避免落库半个安装包' -f $failed.Count)
}

Write-Host 'all chunks uploaded, completing...'
for ($a = 1; $a -le 6; $a++) {
    try {
        $r = curl.exe -sS --max-time 300 -H ('X-T15-Token: ' + $Token) -F ('upload_id=' + $uploadId) -F ('version=' + $Version) -F ('total_chunks=' + $total) -F ('size=' + $exeSize) -F ('sha256=' + $fullSha) -F ('run_url=' + $env:GITHUB_SERVER_URL + '/' + $env:GITHUB_REPOSITORY + '/actions/runs/' + $env:GITHUB_RUN_ID) ($Api + '/complete')
        Write-Host $r
        if ($LASTEXITCODE -ne 0) { throw ('curl exit ' + $LASTEXITCODE) }
        if ($r -notmatch '"code":0') { throw ('合并入库失败: ' + $r) }
        break
    } catch {
        Write-Host ('complete attempt ' + $a + ' failed: ' + $_)
        if ($a -lt 6) { Start-Sleep -Seconds (10 * $a) }
        if ($a -eq 6) { throw '合并入库重试耗尽' }
    }
}
Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
Write-Host 'master template uploaded to server OK'

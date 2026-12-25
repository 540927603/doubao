; ============================================================================
; test15 EXE 客户端 · Inno Setup 6 主模板安装器
; ----------------------------------------------------------------------------
; 编译(Windows 打包机, build_exe.py --installer 自动调用):
;   ISCC /Qp /DAPP_VERSION=1.0.0 /DAPP_PAYLOAD=<绝对路径> setup.iss
; 手动编译:
;   ISCC /DAPP_VERSION=1.0.0 /DAPP_PAYLOAD="..\installer_payload" setup.iss
;
; 品牌机制: 主模板(本脚本产物)不带品牌; 代理端安装器 = 服务端把
;   <<<T15BRAND_V1>>>{json}<<<T15BRAND_END>>>crc32 trailer 追加到本 EXE 尾部,
;   并用 pe_tools 按品牌替换本安装器 EXE 的图标/版本信息(pe_brand.py);
;   安装器 InitializeSetup 用 brand_reader.ps1 读自身尾部 → {tmp}\brand.ini/json/ico。
; 安装期品牌全链路(ssPostInstall, 全部先于 Chromium, 弹窗阻塞不影响品牌落位):
;   1) brand.json/brand.ico 释放到 {app}(客户端 brand.py 优先读)
;   2) 原始 trailer 字节追加到客户端 exe 尾部(双保险, brand.json 失效也能拿到
;      品牌, 注册登录不再出现"安装包缺少代理信息"; brand_reader.ps1 会按
;      PyInstaller cookie 规则回写 pkglen, 保证客户端 exe 仍能启动)
;   3) doubaoClient.exe 按品牌改名 → <品牌名>.exe(资源管理器/桌面/任务栏显示品牌名)
;   4) icon_patch.ps1 替换客户端 exe 图标资源为品牌 logo + 重写 RT_VERSION 版本
;      资源(悬停提示/属性页显示品牌名+版本) + 整段 PE overlay 保存回填(保住
;      PyInstaller PKG 归档, 2026-10-27 修复"Could not load PyInstaller's
;      embedded PKG archive")
;   5) UpdateBrandShortcuts 重写桌面/开始菜单快捷方式并显式钉 IconLocation 到
;      brand.ico + SHChangeNotify 刷新(2026-10-27 修复: [Icons] 在 ssInstall
;      阶段建快捷方式时 exe 还是默认图标, shell 图标缓存让桌面一直显示旧图标)
;   6) BrandSelfCheck 品牌自检(2026-11-09 引入): 双通道(brand.json + exe 尾部
;      trailer)齐 → 静默; 单通道存活 → 只落 {app}\brand_selfcheck.log 不弹窗;
;      双通道全缺(真会报"安装包缺少代理信息")才弹窗。2026-11-10 根因修复: 老
;      ReadTailStr 用 FS.ReadBuffer(S[1],N), Inno 6.4.x PascalScript 下 100% 抛
;      ERROR_NOACCESS 导致 trailer 误判缺失 → 弹窗误报; 改 LoadStringFromFile
;      原生全量读+尾部截取 + PS 兜底读尾(run42 真机实证)。
;
; WebView2 Runtime 检测 + 静默安装(pywebview 渲染层依赖);
; Chromium <CHROMIUM_REV>(playwright 1.47.0 对应版本): 安装包内置
;   (build_exe.py 已用国内源 npmmirror 预下载并打进 payload), 本地解压零联网;
;   内置包缺失/解压失败自动重试+温和提示后继续安装, 绝不联网下载(2026-10-22 用户要求:
;   安装期 100% 离线, 旧主模板请重新上传完整内置版; 2026-11-06 兼容优化: 不再红色
;   错误弹窗卡人, 客户端首启自动校验+联网补装内核)。
; 版本常量必须与 requirements.txt / build_exe.py 三处同步!!
; ============================================================================
#ifndef APP_VERSION
#define APP_VERSION "1.0.0"
#endif
#ifndef APP_PAYLOAD
#define APP_PAYLOAD "..\installer_payload"
#endif
; 编译器目录由 build_exe.py 以 /DISCC_DIR= 传入(ISCC 所在目录);
; 不用 ISPP 预置的 Compiler 变量 —— 部分 Inno 6 版本报 Undeclared identifier
#ifndef ISCC_DIR
#define ISCC_DIR "C:\Program Files (x86)\Inno Setup 6"
#endif

#define CHROMIUM_REV "1134"
#define APP_EXE "doubaoClient.exe"

[Setup]
; 固定 AppId: 所有品牌安装器共用一套安装/升级/卸载身份
AppId={{9A6F2C41-3D7E-4B5A-8F0C-1D2E3B4C5A6B}
AppName={code:GetAppName}
AppVersion={#APP_VERSION}
AppVerName={code:GetAppName} {#APP_VERSION}
; 目录名固定 doubaoClient, 不跟品牌走(路径稳定性/升级覆盖);
; UsePreviousAppDir=no: 旧版(1.0.4-)装在 {autopf}\T15Client, 改名后若沿用
; "上次安装目录" 会装回旧目录导致 exe 名对不上, 这里强制走新默认目录
DefaultDirName={autopf}\doubaoClient
DefaultGroupName=doubaoClient
UsePreviousAppDir=no
; 升级安装期全局互斥(2026-11-23 修复死循环): 安装器全生命周期持有本命名互斥体,
; ① 防两份安装器并发打架; ② 旧版客户端启动时(main.py)与再拉安装器前(bridge)
; 探测到它即视为"安装进行中", 明确提示并退出 —— 否则用户在 1~3 分钟安装期手动
; 重开旧版 exe, 旧进程锁住 {app}\*.exe 把覆盖安装顶失败, 重开仍是旧版死循环。
; 名称必须与 client-src/app/bridge.py 的 SETUP_MUTEX_NAME 完全一致。
SetupMutex=DoubaoClient-Setup-Mutex-9A6F2C41
UninstallDisplayName={code:GetAppName}
UninstallDisplayIcon={app}\{code:GetClientExeName}
; 安装器自身图标(主模板默认品牌; 代理版由服务端 pe_brand.py 按品牌替换)
SetupIconFile=default.ico
SetupLogging=yes
WizardStyle=modern
ShowLanguageDialog=no
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
OutputDir=..\installer_out
OutputBaseFilename=doubao-{#APP_VERSION}

[Languages]
; 中文语言包随源码携带(相对路径=脚本目录), 不依赖打包机是否装了语言包
Name: "chs"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式(&D)"; GroupDescription: "附加任务:"

[Files]
; 主程序 onedir + 双扩展(multi-account / doubao-intl) + brand_reader.ps1 全在 payload
Source: "{#APP_PAYLOAD}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; 安装器自读品牌助手(InitializeSetup 提取到 {tmp} 运行, 主模板无 trailer 时按通用品牌走)
Source: "{#APP_PAYLOAD}\brand_reader.ps1"; DestDir: "{tmp}"; Flags: dontcopy
; Chromium 解压落地助手(内置包本地解压时运行)
Source: "chromium_setup.ps1"; DestDir: "{tmp}"; Flags: dontcopy
; 客户端 exe 图标品牌替换助手(ssPostInstall 运行)
Source: "icon_patch.ps1"; DestDir: "{tmp}"; Flags: dontcopy
; 快捷方式图标钉定助手(ssPostInstall 运行, 走 PowerShell COM + 写后回读)
Source: "shortcut_fix.ps1"; DestDir: "{tmp}"; Flags: dontcopy
; 内置 Chromium(国内源 npmmirror 预下载, build_exe.py 放进 payload) → 打进安装包;
; payload 没有该文件(旧打包流程)时本行自动省略, 转客户端首启补装, 绝不联网下载
#if FileExists(APP_PAYLOAD + "\chromium\chromium-win64.zip")
Source: "{#APP_PAYLOAD}\chromium\chromium-win64.zip"; DestDir: "{tmp}"; Flags: dontcopy
#endif
; 内置 WebView2 引导器(build_exe.py 从官方 fwlink 预下载 ~2MB 放进 payload) → 打进
; 安装包, 安装期离线静默安装; payload 没有该文件(旧打包流程)时本行自动省略, 转联网下载兜底
#if FileExists(APP_PAYLOAD + "\webview2\MicrosoftEdgeWebview2Setup.exe")
Source: "{#APP_PAYLOAD}\webview2\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: dontcopy
#endif

[Icons]
; IconFilename 走 GetIconPath: 有品牌 logo 时快捷方式图标直接钉 {app}\brand.ico
; (.lnk 里存的是路径字符串, Explorer 显示时才解析 —— brand.ico 在 ssPostInstall
;  第一步就落位, 不依赖任何脚本改快捷方式, 安全软件拦 WScript 也不影响);
; 无 logo 的主模板返回 exe 自身路径 = 跟随 exe 图标(默认行为)。
Name: "{group}\{code:GetAppName}"; Filename: "{app}\{code:GetClientExeName}"; IconFilename: "{code:GetIconPath}"; IconIndex: 0
Name: "{group}\卸载 {code:GetAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{code:GetAppName}"; Filename: "{app}\{code:GetClientExeName}"; IconFilename: "{code:GetIconPath}"; Tasks: desktopicon; IconIndex: 0

[Run]
; 2026-11-06: GUI 向导装完由本条拉起新版(完成页勾选项, 默认勾上); 静默一键升级
; 不走 [Run](postinstall 在静默模式下的处理不确定), 改在 ssDone 确定性 Exec 拉起
Filename: "{app}\{code:GetClientExeName}"; Description: "立即运行 {code:GetAppName}"; Flags: nowait postinstall; Check: ShouldAutoLaunch

[Code]
const
  CHROMIUM_REV = '{#CHROMIUM_REV}';
  CHROMIUM_BUNDLED_ZIP = 'chromium-win64.zip';
  WEBVIEW2_REG_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WEBVIEW2_URL = 'https://go.microsoft.com/fwlink/?linkid=2124703';
  // Chromium 一律内置离线解压(2026-10-22 定案): 安装期不允许任何联网下载路径。
  // 2026-11-06 兼容优化: 内置包缺失(旧主模板)或解压失败时不再弹红色错误弹窗卡人
  //  —— 先自动清理自家内核残留进程原地重试一次, 仍失败则温和提示后继续安装,
  // 客户端首启会自动校验内核并联网补装(chromium.py 下载链路), 排障日志照常落盘。
  CHROMIUM_SETUP_PS1 = 'chromium_setup.ps1';
  ICON_PATCH_PS1 = 'icon_patch.ps1';
  BRAND_PS1 = 'brand_reader.ps1';
  BRAND_JSON = 'brand.json';
  BRAND_ICO = 'brand.ico';
  // 品牌自检结论日志(2026-11-10): 安装器 Log() 仅 /LOG 可见, 终端机器出问题无证据;
  // 自检结论落 {app}\brand_selfcheck.log(全 ASCII 行), 卸载时随品牌产物一并补删
  BRAND_SELFCHECK_LOG = 'brand_selfcheck.log';
  DEFAULT_APP_NAME = 'AI工作台';
  // PascalScript 原生品牌解析兜底(2026-11-09): 真机 58.240.170.206 实测安全软件拦截
  // brand_reader.ps1(PowerShell 路径), 整条品牌链路静默死亡 → 客户端注册报
  // "安装包缺少代理信息"。本兜底不依赖任何外部进程, 纯 [Code] 完成 trailer 解析,
  // PowerShell 被拦时品牌照常注入。TAIL_MAX_MS=读取安装器尾部的字节数(品牌
  // trailer 实际 <300KB, 1MB 足够; 与 PS/客户端 brand.py 的 2MB 口径兼容)。
  TAIL_MAX_MS = 1048576;
  // 一键升级标记(相对 {localappdata}): 客户端拉起安装器前写入; 安装器据此把
  // 本次拉起(无论 GUI 还是静默)转成全自动静默安装, 装完自动重启新版
  UPGRADE_FLAG = 'doubaoClient\update\upgrade.flag';

var
  BrandAppName: String;
  BrandAgentCode: String;
  BrandVersion: String;
  BrandHasLogo: Boolean;
  // ── PascalScript 品牌兜底工作区(全部 1-based) ──
  G_Tail: AnsiString;        // {srcexe} 尾部字节缓存(InstallerTailLoad 惰性加载)
  G_TailValid: Boolean;      // G_Tail 已加载
  G_JsonStart: Integer;      // trailer JSON 区间起点(G_Tail 内 1-based)
  G_JsonEnd: Integer;        // trailer JSON 区间终点(含)
  TrailerBody: AnsiString;   // 完整 trailer 段(V1 标记..crc8, 不含外层 \n), 注入客户端 exe 用
  G_HasTrailer: Boolean;     // 安装器带有效品牌 trailer
  PascalFailReason: String;  // Pascal 兜底失败原因(''=未失败, 'NO_MARK'=真主模板)
  G_TailReadErr: Boolean;    // 最近一次 ReadTailStr 是否异常(2026-11-10 加: 异常时触发 PS 兜底读尾)
  G_Ps1Extracted: Boolean;   // brand_reader.ps1 是否已提取到 {tmp}(EnsureBrandPs1 幂等)
  // AnsiString 常量串(标记/MEI magic): 1.0.105 实测 AnsiString('纯字面量') 强转
  // 会被常量折叠丢类型(报 Type mismatch), 含变量表达式的强转才正常(line430 PAT 同款),
  // 所以统一先落 String 变量再 AnsiString() 强转一次, 存全局供各兜底过程复用
  G_MarkV: AnsiString;       // '<<<T15BRAND_V1>>>'
  G_MarkE: AnsiString;       // '<<<T15BRAND_END>>>'
  G_Mk: AnsiString;          // PyInstaller cookie magic 8 字节
  G_MarksReady: Boolean;
  G_CrcTab: array[0..255] of Cardinal;
  G_CrcReady: Boolean;
  // 客户端最终 exe 文件名(品牌有效时 = 品牌名.exe); ssPostInstall 改名后填充,
  // [Icons]/[Run]/卸载显示图标全部经 GetClientExeName 引用它
  ClientExeName: String;
  // 一键升级状态(PrepareToInstall 阶段填充; [Run] ShouldAutoLaunch 与
  // ssDone 静默自动拉起新版都用它判定"本次是升级覆盖安装"):
  // KilledOldClient = 我们 taskkill 过运行中的旧客户端;
  // HadOldClient    = 安装前 {app} 里就已有客户端 exe(= 升级覆盖安装)
  KilledOldClient: Boolean;
  HadOldClient: Boolean;

// ---------- 基础工具 ----------

function ExecHidden(const Exe, Params, WorkDir: String; var ExitCode: Integer): Boolean;
begin
  Result := Exec(Exe, Params, WorkDir, SW_HIDE, ewWaitUntilTerminated, ExitCode);
end;

// Boolean→0/1(日志用)。PascalScript 的 Ord(Boolean) 兼容性未在真机编译验证过,
// 不赌 —— 三行 if/else 任何引擎都认
function BoolToInt(B: Boolean): Integer;
begin
  if B then
    Result := 1
  else
    Result := 0;
end;

// 一键升级"静默转可视"用(2026-11-04): 旧版客户端拉起安装器时写死了
// /VERYSILENT, 无法改客户端代码 —— 由安装器自己以正常模式重启自身。
// 必须声明在 InitializeSetup 之前(PascalScript 先声明后使用)。
function ShellExecuteW(hwnd: LongInt; Operation, FileName, Parameters,
  Directory: String; ShowCmd: Integer): LongInt;
  external 'ShellExecuteW@shell32.dll stdcall';

// 一键升级标记路径: {localappdata}\doubaoClient\update\upgrade.flag
function UpgradeFlagPath(): String;
begin
  Result := ExpandConstant('{localappdata}') + '\' + UPGRADE_FLAG;
end;

// 多源单 URL 下载: 先 curl.exe(Win10 1803+ 自带), 失败回退 PowerShell Invoke-WebRequest
// (仅 WebView2 引导器 ~2MB 小文件使用; Chromium 安装期一律离线解压, 不走下载)
function TryDownloadOne(const Url, DestFile: String): Boolean;
var
  RC: Integer;
  PS: String;
begin
  Result := False;
  if ExecHidden('curl.exe',
      '-L --retry 2 --connect-timeout 20 --max-time 3600 -sS -o "' + DestFile + '" "' + Url + '"',
      '', RC) then begin
    if RC = 0 then begin
      Result := True;
      Exit;
    end;
  end;
  PS := '$ProgressPreference=''SilentlyContinue''; ' +
        '[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; ' +
        'Invoke-WebRequest -UseBasicParsing -Uri ''' + Url + ''' -OutFile ''' + DestFile + '''';
  if ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -Command "' + PS + '"', '', RC) then
    Result := (RC = 0);
end;

// ---------- PascalScript 原生品牌解析兜底(2026-11-09) ----------
// 背景: 真机安全软件拦截 brand_reader.ps1(PowerShell 进程)后, PS 兜底一/二全部
// 失效, brand.ini 永不落盘, 品牌链路静默死亡 → 终端注册报"安装包缺少代理信息"。
// 本兜底 100% 纯 [Code] 实现(无外部进程/无 COM), 拦得住 PowerShell 拦不住安装器本身。
// 字节级口径与 brand_reader.ps1 / 客户端 app/brand.py / PHP t15_brand_trailer_read 一致:
//   \n<<<T15BRAND_V1>>>{json}<<<T15BRAND_END>>>{crc32 hex 8}\n
// 说明: PascalScript 无 Pos(AnsiString)重载/CRC32/base64 内置, 以下全部手写;
//       字面量均经 Ord()/数字比较, 规避 AnsiChar/WideChar 类型歧义。

const
  // PyInstaller CArchive cookie magic "MEI\x0C\x0B\x0A\x0B\x0E"。
  // PascalScript const 段不支持 Delphi typed array 常量(报 '=' expected),
  // 存成 8 字符字符串常量, 比对处先落局部变量再 Ord(Mk[K]) 取字节。
  MEI_MAGIC = #77#69#73#12#11#10#11#14;
  COOKIE_LEN = 88;

// 前向声明顺序: PascalScript 要求先声明后使用, 依赖顺序自上而下排列

// CRC32 多项式(IEEE 802.3, 与 zlib.crc32/PHP crc32 同): $EDB88320 反射形式。
// PascalScript 整数字面量 > $7FFFFFFF 会被当 Int32 负数(PS5.1 同款坑), 拆两段安全赋值。
var
  G_Poly: Cardinal;

function CrcPoly(): Cardinal;
begin
  if G_Poly = 0 then
    G_Poly := ($EDB8 shl 16) or $8320;
  Result := G_Poly;
end;

procedure CrcInit;
var
  I, J: Integer;
  C: Cardinal;
begin
  if G_CrcReady then Exit;
  for I := 0 to 255 do begin
    C := Cardinal(I);
    for J := 1 to 8 do begin
      if (C and 1) <> 0 then
        C := CrcPoly() xor (C shr 1)
      else
        C := C shr 1;
    end;
    G_CrcTab[I] := C;
  end;
  G_CrcReady := True;
end;

// G_Tail[AFrom..AFrom+Count-1] 区间 CRC32(16 进制小写 8 位, 与 PS 版 Get-Crc32Hex 同口径)
function Crc32RangeHex(AFrom, ACount: Integer): String;
var
  I: Integer;
  CRC: Cardinal;
  HX: String;
begin
  CrcInit;
  // 初始值 $FFFFFFFF(超界字面量拆段)
  CRC := $FFFF;
  CRC := (CRC shl 16) or $FFFF;
  for I := AFrom to AFrom + ACount - 1 do
    CRC := G_CrcTab[Integer(CRC and $FF) xor Ord(G_Tail[I])] xor (CRC shr 8);
  CRC := not CRC;
  HX := '0123456789abcdef';
  Result := '';
  for I := 7 downto 0 do
    Result := Result + HX[Integer((CRC shr (I * 4)) and $F) + 1];
end;

// 读文件尾部 MaxN 字节到 S(字节保持原样, AnsiString 承载)。
// 2026-11-10 根因修复(run42 真机实证): 脚本侧 FS.ReadBuffer(S[1], N) 在当前
// Inno 6.4.x PascalScript 下 100% 抛 "Stream read error: Invalid access to
// memory location"(ERROR_NOACCESS 998) —— 安装器尾部与客户端 exe 尾部全都读
// 不出来。这才是 1.0.107 弹窗误报与自检 trailer=0 误判的真根因, 并非瞬时 AV/
// 缓存竞态(300ms 重试救不了)。改用 LoadStringFromFile: Inno 原生支持函数
// (HelperFunc.pas 源码: SetLength+ReadBuffer 在 Delphi 侧完成, 字节原样无转换),
// 全量读入后 AnsiSub 截取尾部 MaxN 字节。注意 Inno PascalScript 没有注册
// LoadStringFromStream(1.0.110 首编 iscc 实证 Unknown identifier), 不要用。
// 开销: 主模板 195MB 全量读 ~1-2s, 仅 PS 被拦时的兜底路径(装后一次性), 可接受。
function ReadTailStr(const Path: String; MaxN: Integer; var S: AnsiString;
  var FSize: Integer): Boolean;
var
  Full: AnsiString;
  L, N, I: Integer;
begin
  Result := False;
  G_TailReadErr := False;
  FSize := 0;
  S := '';
  if not LoadStringFromFile(Path, Full) then begin
    G_TailReadErr := True;
    Log('LoadStringFromFile 失败: ' + Path);
    Exit;
  end;
  try
    L := Length(Full);
    FSize := L;
    if L <= 0 then begin
      Result := True;
      Exit;
    end;
    N := L;
    if N > MaxN then N := MaxN;
    if L > N then begin
      // 截取尾部 N 字节(SetLength+逐字符拷贝 = AnsiSub 同款已编译构造; 就地内联
      // 而非调用 AnsiSub —— AnsiSub 声明在本函数之后, PascalScript 先声明后使用)
      SetLength(S, N);
      for I := 1 to N do
        S[I] := Full[L - N + I];
    end else
      S := Full;
    Result := True;
  except
    G_TailReadErr := True;
    Log('ReadTailStr 失败: ' + Path + ' (' + GetExceptionMessage + ')');
  end;
end;

// AnsiString 常量串初始化(幂等): 纯字面量不能直接 AnsiString() 强转(1.0.105
// line542 Type mismatch 根因 —— 常量折叠丢类型), 先落 String 变量再强转一次,
// 该写法与 JsonFieldRange 的 PAT(line~430, 含变量表达式)同为已验证路径
procedure BrandMarksInit;
var
  S1: String;
begin
  if G_MarksReady then Exit;
  S1 := '<<<T15BRAND_V1>>>';
  G_MarkV := AnsiString(S1);
  S1 := '<<<T15BRAND_END>>>';
  G_MarkE := AnsiString(S1);
  S1 := MEI_MAGIC;
  G_Mk := AnsiString(S1);
  G_MarksReady := True;
end;

// {srcexe} 尾部 → G_Tail(惰性, 全安装期只读一次)
function InstallerTailLoad(): Boolean;
var
  Dummy: Integer;
begin
  BrandMarksInit;
  Result := G_TailValid;
  if G_TailValid then Exit;
  if ReadTailStr(ExpandConstant('{srcexe}'), TAIL_MAX_MS, G_Tail, Dummy) then begin
    G_TailValid := True;
    Result := True;
    Log('Pascal 兜底: 安装器尾部已加载 ' + IntToStr(Length(G_Tail)) + ' 字节');
  end;
end;

// AnsiString 子串查找(正向, 1-based; 0=未找到)
function AnsiStrFind(const H, N: AnsiString; AFrom: Integer): Integer;
var
  I, J, HN, NN: Integer;
  M: Boolean;
begin
  Result := 0;
  HN := Length(H);
  NN := Length(N);
  if (NN = 0) or (HN < NN) or (AFrom < 1) then Exit;
  for I := AFrom to HN - NN + 1 do begin
    if Ord(H[I]) <> Ord(N[1]) then Continue;
    M := True;
    for J := 2 to NN do begin
      if Ord(H[I + J - 1]) <> Ord(N[J]) then begin
        M := False;
        Break;
      end;
    end;
    if M then begin
      Result := I;
      Exit;
    end;
  end;
end;

// AnsiString 子串查找(反向, 1-based; 0=未找到)
function AnsiStrFindLast(const H, N: AnsiString): Integer;
var
  I, J, HN, NN: Integer;
  M: Boolean;
begin
  Result := 0;
  HN := Length(H);
  NN := Length(N);
  if (NN = 0) or (HN < NN) then Exit;
  for I := HN - NN + 1 downto 1 do begin
    if Ord(H[I]) <> Ord(N[1]) then Continue;
    M := True;
    for J := 2 to NN do begin
      if Ord(H[I + J - 1]) <> Ord(N[J]) then begin
        M := False;
        Break;
      end;
    end;
    if M then begin
      Result := I;
      Exit;
    end;
  end;
end;

function AnsiSub(const S: AnsiString; AFrom, ACount: Integer): AnsiString;
var
  I: Integer;
begin
  if ACount > Length(S) - AFrom + 1 then ACount := Length(S) - AFrom + 1;
  if ACount <= 0 then begin
    Result := '';
    Exit;
  end;
  SetLength(Result, ACount);
  for I := 0 to ACount - 1 do
    Result[I + 1] := S[AFrom + I];
end;

// UTF-8 字节区间(G_Tail) → Unicode String(品牌名/代理码等短字段; 4 字节序列以 ? 占位)
function Utf8RangeToStr(AFrom, ATo: Integer): String;
var
  I: Integer;
  B, B2, B3: Cardinal;
begin
  Result := '';
  I := AFrom;
  while I <= ATo do begin
    B := Cardinal(Ord(G_Tail[I]));
    if B < $80 then begin
      Result := Result + Chr(B);
      Inc(I);
    end else if (B and $E0) = $C0 then begin
      if I + 1 > ATo then Break;
      B2 := Cardinal(Ord(G_Tail[I + 1]));
      Result := Result + Chr(((B and $1F) shl 6) or (B2 and $3F));
      I := I + 2;
    end else if (B and $F0) = $E0 then begin
      if I + 2 > ATo then Break;
      B2 := Cardinal(Ord(G_Tail[I + 1]));
      B3 := Cardinal(Ord(G_Tail[I + 2]));
      Result := Result + Chr(((B and $0F) shl 12) or ((B2 and $3F) shl 6) or (B3 and $3F));
      I := I + 3;
    end else begin
      // 4 字节(emoji 等)或非法序列: 占位跳过, 不让品牌解析失败
      Result := Result + '?';
      if (B and $F8) = $F0 then I := I + 4 else Inc(I);
    end;
  end;
end;

// 在 trailer JSON 区间内定位 "key":"value" 的原始字节区间(值不做转义还原, 供 ico 用)
function JsonFieldRange(const Key: String; var AFrom, ACount: Integer): Boolean;
var
  PAT: AnsiString;
  P, I: Integer;
begin
  Result := False;
  if (G_JsonStart <= 0) or (G_JsonEnd < G_JsonStart) then Exit;
  PAT := AnsiString('"' + Key + '":');
  P := AnsiStrFind(G_Tail, PAT, G_JsonStart);
  if (P = 0) or (P + Length(PAT) - 1 > G_JsonEnd) then Exit;
  I := P + Length(PAT);
  while (I <= G_JsonEnd) and ((Ord(G_Tail[I]) = 32) or (Ord(G_Tail[I]) = 9)) do Inc(I);
  if (I > G_JsonEnd) or (Ord(G_Tail[I]) <> 34) then Exit;   // '"'
  Inc(I);
  AFrom := I;
  while I <= G_JsonEnd do begin
    if Ord(G_Tail[I]) = 92 then begin I := I + 2; Continue; end;   // '\'
    if Ord(G_Tail[I]) = 34 then Break;                             // '"'
    Inc(I);
  end;
  if I > G_JsonEnd then Exit;
  ACount := I - AFrom;
  Result := ACount > 0;
end;

// 字符串字段提取: UTF-8 字节区间解码(转义序列为 ASCII, 解码不受影响)后解转义
function JsonFieldStr(const Key: String): String;
var
  F, N: Integer;
begin
  Result := '';
  if not JsonFieldRange(Key, F, N) then Exit;
  Result := Utf8RangeToStr(F, F + N - 1);
  StringChangeEx(Result, '\"', '"', True);
  StringChangeEx(Result, '\\', '\', True);
  StringChangeEx(Result, '\n', ' ', True);
  StringChangeEx(Result, '\r', ' ', True);
  StringChangeEx(Result, '\t', ' ', True);
end;

// base64 单字符 → 6bit 值, 非法字符返回 -1 (PascalScript 不支持嵌套子过程, 平级声明)
function B64V(B: Integer): Integer;
begin
  if (B >= 65) and (B <= 90) then Result := B - 65
  else if (B >= 97) and (B <= 122) then Result := B - 71
  else if (B >= 48) and (B <= 57) then Result := B + 4
  else if B = 43 then Result := 62
  else if B = 47 then Result := 63
  else Result := -1;
end;

// base64 解码 G_Tail 区间(标准字母表, 兼容 '=' 填充) → OutS, 返回解码字节数。
// 全程字符串拼接(不用 SetLength+元素赋值组合, PascalScript 兼容优先; ico≤300KB 可接受)
function B64DecodeRange(AFrom, ACount: Integer; var OutS: AnsiString): Integer;
var
  I, N, Last, V1, V2, V3, V4: Integer;
begin
  Result := 0;
  N := 0;
  Last := AFrom + ACount - 1;
  I := AFrom;
  // SetLength+逐元素写是 1.0.105 编译已验证路径(AnsiSub 同款); 先开容量,
  // 循环后收缩到实际解码字节数 —— WriteAnsiFile 按 Length(S) 落盘, 不能留垃圾尾部
  SetLength(OutS, (ACount div 4 + 1) * 3 + 3);
  while I + 3 <= Last do begin
    V1 := B64V(Ord(G_Tail[I]));
    V2 := B64V(Ord(G_Tail[I + 1]));
    V3 := B64V(Ord(G_Tail[I + 2]));
    V4 := B64V(Ord(G_Tail[I + 3]));
    if (V1 < 0) or (V2 < 0) then Break;
    Inc(N);
    OutS[N] := Chr((V1 shl 2) or ((V2 shr 4) and 3));
    if V3 >= 0 then begin
      Inc(N);
      OutS[N] := Chr(((V2 and 15) shl 4) or ((V3 shr 2) and 15));
      if V4 >= 0 then begin
        Inc(N);
        OutS[N] := Chr(((V3 and 3) shl 6) or V4);
      end;
    end;
    I := I + 4;
  end;
  SetLength(OutS, N);
  Result := N;
end;

// 写盘(覆盖新建): TFileStream.WriteBuffer(S[1], Length(S)) 是 1.0.105 编译已验证
// 组合(line<542 编译通过), 1.0.106 起沿用; SaveStringToFile 的 S 参 AnsiString/
// String 口径在不同 Inno 6 文档里不一致, 不赌
function WriteAnsiFile(const Path: String; const S: AnsiString): Boolean;
var
  FS: TFileStream;
begin
  Result := False;
  try
    FS := TFileStream.Create(Path, fmCreate);
    try
      if Length(S) > 0 then FS.WriteBuffer(S[1], Length(S));
      Result := True;
    finally
      FS.Free;
    end;
  except
    Log('Pascal 兜底: 写文件失败 ' + Path + ' (' + GetExceptionMessage + ')');
  end;
end;

// 主兜底: 解析 {srcexe} 尾部 trailer → brand.json/brand.ico 落 {tmp} + 全局品牌赋值。
// 失败原因记 PascalFailReason(日志/弹窗用), 不抛异常。
procedure PascalParseBrand;
var
  Pos1, PosE, CrcPos, JsonLen, IcoFrom, IcoLen, IcoN, B: Integer;
  CalcHex, FileHex: String;
  I: Integer;
  JsonRaw, IcoRaw: AnsiString;
begin
  BrandMarksInit;
  G_HasTrailer := False;
  TrailerBody := '';
  G_JsonStart := 0;
  G_JsonEnd := 0;
  PascalFailReason := '';
  if not InstallerTailLoad then begin
    PascalFailReason := '无法读取安装器尾部';
    Exit;
  end;
  Pos1 := AnsiStrFindLast(G_Tail, G_MarkV);
  if Pos1 = 0 then begin
    PascalFailReason := 'NO_MARK';   // 真·无品牌主模板, 不是错误
    Exit;
  end;
  PosE := AnsiStrFind(G_Tail, G_MarkE, Pos1 + 17);
  if PosE = 0 then begin
    PascalFailReason := 'trailer 缺少结束标记';
    Exit;
  end;
  G_JsonStart := Pos1 + 17;
  G_JsonEnd := PosE - 1;
  JsonLen := G_JsonEnd - G_JsonStart + 1;
  CrcPos := PosE + 18;
  if CrcPos + 7 > Length(G_Tail) then begin
    PascalFailReason := 'trailer 被截断(缺少 CRC)';
    Exit;
  end;
  CalcHex := Crc32RangeHex(G_JsonStart, JsonLen);
  FileHex := '';
  for I := 0 to 7 do begin
    B := Ord(G_Tail[CrcPos + I]);
    // 大写 hex 归一小写(与 PS 版 ToLowerInvariant 对齐); 全程 Integer 比较,
    // 不经 String 中转(Ord(WideChar) 组合未验证)
    if (B >= 65) and (B <= 70) then
      B := B + 32;
    FileHex := FileHex + Chr(B);
  end;
  if CalcHex <> FileHex then begin
    PascalFailReason := 'CRC 校验失败(包损坏): 计算=' + CalcHex + ' 文件=' + FileHex;
    Exit;
  end;
  G_HasTrailer := True;
  TrailerBody := AnsiSub(G_Tail, Pos1, CrcPos + 8 - Pos1);
  // brand.json: 原始 JSON 字节原样落盘(客户端 brand.py UTF-8 解析, 与 PS 版字节级一致)
  JsonRaw := AnsiSub(G_Tail, G_JsonStart, JsonLen);
  if not WriteAnsiFile(ExpandConstant('{tmp}\') + BRAND_JSON, JsonRaw) then begin
    PascalFailReason := 'brand.json 落盘失败';
    Exit;
  end;
  BrandAgentCode := JsonFieldStr('agent_code');
  BrandAppName := JsonFieldStr('app_name');
  BrandVersion := JsonFieldStr('version');
  if BrandAgentCode = '' then begin
    PascalFailReason := 'trailer 内 agent_code 为空';
    Exit;
  end;
  // brand.ico: icon_ico_b64 原始字节区间直接解码(不经字符串层)
  BrandHasLogo := False;
  IcoRaw := '';
  if JsonFieldRange('icon_ico_b64', IcoFrom, IcoLen) then begin
    IcoN := B64DecodeRange(IcoFrom, IcoLen, IcoRaw);
    if IcoN > 100 then begin
      if WriteAnsiFile(ExpandConstant('{tmp}\') + BRAND_ICO, IcoRaw) then
        BrandHasLogo := True;
    end;
  end;
  Log('Pascal 兜底解析成功: app=' + BrandAppName + ' agent=' + BrandAgentCode +
    ' ver=' + BrandVersion + ' logo=' + IntToStr(BoolToInt(BrandHasLogo)) +
    ' json=' + IntToStr(JsonLen) + 'B');
end;

// Pascal 兜底注入: 把 TrailerBody(\n+trailer+\n[, 新 cookie])追加到目标 exe 尾部。
// 与 brand_reader.ps1 -AppendToExe 同几何: PyInstaller cookie 检测 → pkglen 回写 →
// cookie 保持在 EOF; 非 PyInstaller 直接追加。幂等(目标已带 trailer 则跳过)。
function PascalAppendTrailerTo(const Exe: String): Boolean;
var
  Tail2: AnsiString;
  Body: AnsiString;
  Ck, Mk, CkNew: AnsiString;
  FSize, P, BodyLen, AppendLen, K, N: Integer;
  IsPyi, Bad, OkMagic: Boolean;
  // cookie 长度字段用 Integer 而非 Cardinal: IntToStr/Cardinal 形参组合未经编译
  // 验证(IntToStr 本文件只验证过 Integer 形参), 不赌。字节拼装用 Ord shl 直接落
  // Integer(与 Crc32RangeHex 同款已验证写法); 真 exe 的 pkglen 远小于 2GB 高位字节
  // 不会顶到符号位, 损坏 cookie 高位>=0x80 时变负数 → 走 PkgLen<COOKIE_LEN 兜底
  PkgLen, TocOff, TocLen, NewPkg, Got: Integer;
  Dummy: Integer;
begin
  Result := False;
  if TrailerBody = '' then begin
    Log('Pascal 兜底注入: 无 trailer 缓存, 跳过');
    Exit;
  end;
  BrandMarksInit;   // 幂等; 保证 G_MarkV 已初始化(调用顺序防御)
  Mk := MEI_MAGIC;   // 字符串常量直接下标取字节有兼容疑虑, 先落局部变量
  if not ReadTailStr(Exe, 2 * 1024 * 1024, Tail2, FSize) then Exit;
  // 纯字面量不能直接 AnsiString() 强转(1.0.105/1.0.106 两次 Type mismatch 根因),
  // 复用 BrandMarksInit 预初始化的全局 G_MarkV(与 PascalParseBrand 584 行同款)
  if AnsiStrFindLast(Tail2, G_MarkV) > 0 then begin
    Log('Pascal 兜底注入: 目标已带 trailer, 幂等跳过');
    Result := True;
    Exit;
  end;
  BodyLen := Length(TrailerBody);
  AppendLen := 2 + BodyLen;   // \n + body + \n
  IsPyi := False;
  NewPkg := 0;
  if (FSize >= COOKIE_LEN) and (Length(Tail2) >= COOKIE_LEN) then begin
    P := Length(Tail2) - COOKIE_LEN + 1;
    Bad := False;
    for K := 1 to 8 do begin
      if Ord(Tail2[P + K - 1]) <> Ord(Mk[K]) then begin
        Bad := True;
        Break;
      end;
    end;
    IsPyi := not Bad;
  end;
  if IsPyi then begin
    P := Length(Tail2) - COOKIE_LEN + 1;
    // cookie 字段均为 BIG-endian(0-based 偏移 pkglen@8, toc@12, toclen@16 → 1-based P+8 起);
    // Ord shl 直落 Integer(已验证写法), 不经 Cardinal 类型转换
    PkgLen := (Ord(Tail2[P + 8]) shl 24) or (Ord(Tail2[P + 9]) shl 16) or
              (Ord(Tail2[P + 10]) shl 8) or Ord(Tail2[P + 11]);
    TocOff := (Ord(Tail2[P + 12]) shl 24) or (Ord(Tail2[P + 13]) shl 16) or
              (Ord(Tail2[P + 14]) shl 8) or Ord(Tail2[P + 15]);
    TocLen := (Ord(Tail2[P + 16]) shl 24) or (Ord(Tail2[P + 17]) shl 16) or
              (Ord(Tail2[P + 18]) shl 8) or Ord(Tail2[P + 19]);
    if (PkgLen < COOKIE_LEN) or (PkgLen > FSize) or
       ((TocOff + TocLen) > PkgLen) then begin
      Log('Pascal 兜底注入: cookie 数据校验失败(pkglen=' + IntToStr(PkgLen) + '), 按普通文件追加');
      IsPyi := False;
    end else begin
      NewPkg := PkgLen + AppendLen + COOKIE_LEN;
      AppendLen := AppendLen + COOKIE_LEN;   // 重写后的 cookie 保持在 EOF
      Log('Pascal 兜底注入: PyInstaller 检测到, pkglen ' + IntToStr(PkgLen) + ' → ' + IntToStr(NewPkg));
    end;
  end;
  // 组装追加块(纯拼接, 不用 SetLength+逐元素写): \n + trailer + \n [+ 重写后的 cookie]
  Body := #10 + TrailerBody + #10;
  if IsPyi then begin
    // 原 cookie 整段拷贝, 仅改写 pkglen 字段(big-endian @cookie 第 9..12 字节)
    Ck := AnsiSub(Tail2, Length(Tail2) - COOKIE_LEN + 1, COOKIE_LEN);
    CkNew := AnsiSub(Ck, 1, 8) +
             Chr((NewPkg shr 24) and $FF) + Chr((NewPkg shr 16) and $FF) +
             Chr((NewPkg shr 8) and $FF) + Chr(NewPkg and $FF) +
             AnsiSub(Ck, 13, COOKIE_LEN - 12);
    Body := Body + CkNew;
  end;
  try
    // Inno 内置 SaveStringToFile(Append=True)=EOF 追加, 与 brand_reader.ps1 -AppendToExe 同几何;
    // 避开 TFileStream.WriteBuffer(Body[1]) 未验证组合(两参数 Inc 前车之鉴)
    Result := SaveStringToFile(Exe, Body, True);
    if not Result then
      Log('Pascal 兜底注入: 追加失败(SaveStringToFile=False): ' + Exe);
  except
    Log('Pascal 兜底注入: 追加失败(' + GetExceptionMessage + '): ' + Exe);
  end;
  if not Result then Exit;
  // 终检: PyInstaller 场景必须保证 cookie magic 回到 EOF 且 pkglen 读回一致
  if IsPyi then begin
    Ck := '';
    if not ReadTailStr(Exe, COOKIE_LEN, Ck, Dummy) then Exit;
    OkMagic := Length(Ck) = COOKIE_LEN;
    if OkMagic then begin
      for K := 1 to 8 do begin
        if Ord(Ck[K]) <> Ord(Mk[K]) then begin
          OkMagic := False;
          Break;
        end;
      end;
    end;
    Got := 0;
    if OkMagic then
      Got := (Ord(Ck[9]) shl 24) or (Ord(Ck[10]) shl 16) or
             (Ord(Ck[11]) shl 8) or Ord(Ck[12]);
    if (not OkMagic) or (Got <> NewPkg) then begin
      Log('Pascal 兜底注入: 终检失败(cookie magic/pkglen 不一致), 目标文件保持未注入前状态前请人工检查: ' + Exe);
      Exit;
    end;
  end;
  Log('Pascal 兜底注入完成: ' + Exe + ' (追加 ' + IntToStr(AppendLen) + ' 字节)');
  Result := True;
end;

// brand_reader.ps1 提取到 {tmp}(幂等): PS 兜底读尾/修复共用。InjectClientTrailer
// 在 ssPostInstall 已提取过, 这里兜住更早/独立调用的场合。
function EnsureBrandPs1(): Boolean;
begin
  Result := False;
  if G_Ps1Extracted then begin
    Result := True;
    Exit;
  end;
  try
    ExtractTemporaryFile(BRAND_PS1);
    G_Ps1Extracted := True;
    Result := True;
  except
    Log('brand_reader.ps1 提取失败, PS 兜底不可用');
  end;
end;

// PS 兜底判定目标 exe 尾部是否带有效品牌 trailer(读尾异常时用; brand_reader.ps1
// 完整解析标记+CRC, 退出码 0 = 有且有效)。独立 OutDir tailcheck, 不覆盖 {tmp}
// 主品牌缓存; OutDir 由脚本自行创建。
function TrailerOkViaPs(const Exe: String): Boolean;
var
  RC: Integer;
begin
  Result := False;
  if not EnsureBrandPs1 then Exit;
  RC := -1;
  if ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\brand_reader.ps1') +
      '" -ExePath "' + Exe + '" -OutDir "' + ExpandConstant('{tmp}\tailcheck') + '"',
      '', RC) then begin
    if RC <> 0 then
      Log('PS 兜底读尾: 目标无有效 trailer(退出码 ' + IntToStr(RC) + ')');
  end else
    Log('PS 兜底读尾: powershell 启动失败');
  Result := (RC = 0);
end;

// 目标 exe 尾部是否已带品牌 trailer(品牌自检用)。
// 2026-11-10: 标记查找改 AnsiStrFindLast(反向, 与 client read_brand_tail 同规则
// —— 多段 trailer 时取最后一段; 且 trailer 在文件尾部, 反扫几步即命中)。
// Pascal 读尾异常时再走 PS 兜底判定, 宁可慢 ~500ms 绝不误判。
function ClientHasTrailer(const Exe: String): Boolean;
var
  Tail2: AnsiString;
  FSize: Integer;
begin
  Result := False;
  BrandMarksInit;   // 幂等; PS 路径成功的安装可能从未跑过 PascalParseBrand
  if not ReadTailStr(Exe, 2 * 1024 * 1024, Tail2, FSize) then begin
    Log('Pascal 读尾异常, 走 PS 兜底判定 trailer');
    Result := TrailerOkViaPs(Exe);
    Exit;
  end;
  Result := AnsiStrFindLast(Tail2, G_MarkV) > 0;
end;

// ---------- 品牌读取(安装器自身尾部 trailer) ----------

// 运行 brand_reader.ps1 读 {srcexe} 尾部(LoadBrandFromInstaller 用, 重试时复用);
// 返回脚本退出码(Exec 本身失败返回 -1)
function RunBrandReader: Integer;
var
  RC: Integer;
begin
  RC := -1;
  if not ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\brand_reader.ps1') +
      '" -ExePath "' + ExpandConstant('{srcexe}') + '" -OutDir "' + ExpandConstant('{tmp}') + '"',
      '', RC) then
    RC := -1;
  Result := RC;
end;

procedure LoadBrandFromInstaller;
var
  RC: Integer;
  IniPath, PsAgent: String;
  PsAlive: Boolean;
begin
  BrandAppName := '';
  BrandAgentCode := '';
  BrandVersion := '';
  BrandHasLogo := False;
  TrailerBody := '';
  G_HasTrailer := False;
  PascalFailReason := '';
  // ── 路径 1: brand_reader.ps1(PowerShell) ──
  // 助手脚本随 payload 进包; 万一缺失(异常包)也不能让 InitializeSetup 崩掉,
  // 否则整个安装器直接报"内部错误"无法安装 —— 提取失败自动落路径 2
  // (2026-11-10: 提取统一走 EnsureBrandPs1 幂等入口并记 G_Ps1Extracted)
  PsAlive := EnsureBrandPs1;
  if PsAlive then begin
    // 读安装器自身({srcexe})尾部; 主模板无 trailer → PS 退出码 1,
    // Pascal 兜底同样判 NO_MARK, 两路径行为一致
    RC := RunBrandReader;
    // 2026-10-24 兜底一: 退出码非 0(瞬时 IO/杀软干扰等)重试一次再判死
    if RC <> 0 then begin
      Log('brand_reader.ps1 第 1 次退出码 ' + IntToStr(RC) + ', 重试一次');
      RC := RunBrandReader;
    end;
    // 2026-11-09 收紧: 以"brand.ini 落盘且 agent_code 非空"为成功标准 ——
    // ini 存在但代理码为空, 装出来注册必报"安装包缺少代理信息", 视同失败
    // 立即切 Pascal 兜底, 不再按通用品牌放行
    IniPath := ExpandConstant('{tmp}\brand.ini');
    PsAgent := '';
    if FileExists(IniPath) then
      PsAgent := GetIniString('brand', 'agent_code', '', IniPath);
    if PsAgent <> '' then begin
      BrandAppName := GetIniString('brand', 'app_name', '', IniPath);
      BrandAgentCode := PsAgent;
      BrandVersion := GetIniString('brand', 'version', '', IniPath);
      BrandHasLogo := (GetIniString('brand', 'has_logo', '', IniPath) = 'True');
      // 注意: [Code] 内不能有行首以 [ 开头的行(会被当成 section tag)
      Log('品牌读取(PS 路径): app=' + BrandAppName + ' agent=' + BrandAgentCode +
        ' ver=' + BrandVersion + ' logo=' + IntToStr(BoolToInt(BrandHasLogo)) +
        ' (ps_rc=' + IntToStr(RC) + ')');
      Exit;
    end;
    Log('PS 品牌路径未产出有效代理码(退出码 ' + IntToStr(RC) + ', ini 落盘=' +
      IntToStr(BoolToInt(FileExists(IniPath))) + ') → 切 Pascal 原生兜底');
  end;
  // ── 路径 2: PascalScript 原生兜底(2026-11-09) ──
  // 纯 [Code] 解析 trailer(无外部进程), 安全软件拦截 PowerShell 时品牌照常注入。
  // 真机 58.240.170.206: 杀软拦 brand_reader.ps1 → PS 兜底一/二全灭 → 本兜底接管。
  // 成功时已写 {tmp}\brand.json/brand.ico 并赋值全局品牌变量, 改名/CopyBrandArtifacts/
  // 注入全链路无缝衔接; TrailerBody 同时缓存, 后续注入兜底直接可用。
  PascalParseBrand;
  if G_HasTrailer then
    Log('品牌读取(Pascal 兜底): 成功')
  else if PascalFailReason = 'NO_MARK' then
    Log('安装器无品牌 trailer(主模板), 按通用品牌继续安装')
  else
    Log('品牌读取全面失败(' + PascalFailReason + '), 按通用品牌继续安装');
end;

function GetAppName(Param: String): String;
begin
  if BrandAppName <> '' then
    Result := BrandAppName
  else
    Result := DEFAULT_APP_NAME;
end;

// 品牌名 → 合法 Windows 文件名(替换 \/:*?"<>|, 去首尾空格和点)
function SafeBrandFileName(const S: String): String;
var
  I: Integer;
  C: Char;
begin
  Result := S;
  for I := 1 to Length(Result) do begin
    C := Result[I];
    if (C = '\') or (C = '/') or (C = ':') or (C = '*') or (C = '?') or
       (C = '"') or (C = '<') or (C = '>') or (C = '|') then begin
      Result[I] := '_';
    end;
  end;
  while (Result <> '') and ((Result[1] = ' ') or (Result[1] = '.')) do
    Delete(Result, 1, 1);
  while (Result <> '') and ((Result[Length(Result)] = ' ') or (Result[Length(Result)] = '.')) do
    Delete(Result, Length(Result), 1);
  if Result = '' then
    Result := 'doubaoClient';
end;

// 客户端最终 exe 文件名: 品牌有效时 = <品牌名>.exe(ssPostInstall 改名), 否则
// 保持 doubaoClient.exe。改名前(求值早于 ssPostInstall 的场景)按同一规则预测。
function GetClientExeName(Param: String): String;
begin
  if ClientExeName <> '' then
    Result := ClientExeName
  else if BrandAppName <> '' then
    Result := SafeBrandFileName(BrandAppName) + '.exe'
  else
    Result := '{#APP_EXE}';
end;

// 快捷方式图标来源: 有品牌 logo → {app}\brand.ico(路径稳定, 内容跨版本不变,
// shell 图标缓存永不陈旧); 无 logo → exe 自身路径(跟随 exe 图标, 同默认行为)。
// 注意 [Icons] 在 ssInstall 阶段求值, 此时 brand.ico 尚未复制到 {app} ——
// 但 .lnk 只记录路径字符串, 显示时才读文件, 所以这里按品牌配置预判即可。
function GetIconPath(Param: String): String;
begin
  if BrandHasLogo then
    Result := ExpandConstant('{app}') + '\brand.ico'
  else
    Result := ExpandConstant('{app}') + '\' + GetClientExeName('');
end;

function InitializeSetup(): Boolean;
var
  FlagPath: String;
  RC: Integer;
begin
  LoadBrandFromInstaller;
  Result := True;
  // 一键升级全自动模式(2026-11-06 用户定案: 升级操作不能留给客户点, 但要
  // "有感" —— 客户端弹升级 loading, 安装器以 /SILENT 只显示进度窗、无任何
  // 向导页零输入; 报错仍弹窗可见, 不静默丢)。客户端拉起安装器前写 upgrade.flag:
  // - 客户端带 /SILENT 拉起(1.0.93+): 删标记照常静默装, 装完 ssDone 自动拉新版。
  // - GUI 拉起(旧版客户端 ≤1.0.92 不带静默参数 / 升级中手动双击安装包):
  //   发现标记 → 以 /SILENT /NORESTART 重启自身转全自动静默安装, 当前 GUI
  //   实例退出; 重启失败才退回可见向导继续(保证升级不因转静默失败而中断)。
  // - 全新安装(无标记, 手动双击): 一切照旧, 完整向导。
  FlagPath := UpgradeFlagPath;
  if FileExists(FlagPath) then begin
    DeleteFile(FlagPath);   // 先删再转跳, 重启出的静默实例直接照常装, 防重入
    if not WizardSilent then begin
      RC := ShellExecuteW(0, 'open', ExpandConstant('{srcexe}'), '/SILENT /NORESTART', '', 1);
      if RC > 32 then begin
        Log('升级标记 + GUI 拉起 → 已转静默自动安装(重启自身), 本次 GUI 实例退出');
        Result := False;
      end else begin
        Log('静默重启失败(ShellExecuteW 退出码 ' + IntToStr(RC) + '), 退回当前 GUI 实例继续');
      end;
    end else begin
      Log('升级标记 + 静默拉起 → 删标记后直接静默安装, 装完自动重启新版');
    end;
  end;
end;

// 把 InitializeSetup 解析出的品牌产物释放到 {app}(客户端 brand.py 优先读这里)
// 2026-11-25 真机升级验证抓出的致命语义错误: Inno FileCopy 第 3 参是
// FailIfDestExists(目标存在即返回 False), 不是"覆盖确认"。旧代码传 True 导致
// 静默升级({app} 已有旧 brand.json)时复制必失败且只留一句 Log —— brand.json
// 停在旧版本, 客户端自报版本永远旧 → 服务端永远提示更新 → 升级死循环
// (用户实测"升级完成还一直提示要更新"的真根因)。
// 现改为: 先删目标再复制(FailIfDestExists=False), 复制后与 {tmp} 源做字节级
// 回读比对, 不一致判失败并显式记日志, 不再静默吞掉。
procedure CopyBrandArtifacts;
var
  Src, Dst: String;
  SrcBytes, DstBytes: AnsiString;
  Ok: Boolean;
begin
  // brand.json
  Src := ExpandConstant('{tmp}\' + BRAND_JSON);
  Dst := ExpandConstant('{app}\' + BRAND_JSON);
  if FileExists(Src) then begin
    Ok := False;
    if LoadStringFromFile(Src, SrcBytes) then begin
      // 幂等: {app} 已与源字节一致(前次安装已正确)则零写入直接判过
      if LoadStringFromFile(Dst, DstBytes) then
        Ok := (SrcBytes = DstBytes);
      if not Ok then begin
        DeleteFile(Dst);
        Ok := FileCopy(Src, Dst, False);
        if Ok then begin
          if LoadStringFromFile(Dst, DstBytes) then
            Ok := (SrcBytes = DstBytes)
          else
            Ok := False;
        end;
      end;
    end;
    if Ok then
      Log('brand.json 已落 {app}(与安装器 trailer 字节级一致)')
    else
      Log('brand.json 落 {app} 失败(复制或回读校验未过), 客户端将回退 exe 尾部品牌');
  end;
  // brand.ico
  Src := ExpandConstant('{tmp}\' + BRAND_ICO);
  Dst := ExpandConstant('{app}\brand.ico');
  if FileExists(Src) then begin
    Ok := False;
    if LoadStringFromFile(Src, SrcBytes) then begin
      if LoadStringFromFile(Dst, DstBytes) then
        Ok := (SrcBytes = DstBytes);
      if not Ok then begin
        DeleteFile(Dst);
        Ok := FileCopy(Src, Dst, False);
        if Ok then begin
          if LoadStringFromFile(Dst, DstBytes) then
            Ok := (SrcBytes = DstBytes)
          else
            Ok := False;
        end;
      end;
    end;
    if Ok then
      Log('brand.ico 已落 {app}(与安装器 trailer 字节级一致)')
    else
      Log('brand.ico 落 {app} 失败(复制或回读校验未过)');
  end;
end;

// {app} 的 brand.json 是否与安装器 trailer 解出的源一致(2026-11-25):
// 存在但内容陈旧(旧安装包版本残留)也判不通过, 触发 BrandSelfCheck 重覆盖。
// {tmp} 源不存在(主模板无 trailer)时退化为存在性判定。
function BrandJsonUpToDate(AppDir: String): Boolean;
var
  AppJson, TmpJson: String;
  A, B: AnsiString;
begin
  AppJson := AppDir + '\' + BRAND_JSON;
  Result := FileExists(AppJson);
  if not Result then
    Exit;
  TmpJson := ExpandConstant('{tmp}\') + BRAND_JSON;
  if FileExists(TmpJson) then begin
    if LoadStringFromFile(AppJson, A) and LoadStringFromFile(TmpJson, B) then
      Result := (A = B)
    else
      Result := False;
  end;
end;

// 品牌注入双保险(2026-10-23): 把安装器尾部解析出的【原始品牌 trailer 字节】原样
// 追加到客户端 exe(改名后的最终文件名)尾部(brand_reader.ps1 -AppendToExe)。此后即使
// brand.json 丢失/复制失败/读取失败, 客户端 brand.py 仍能从自身 exe 尾部解析出
// 完整品牌(agent_code/app_name/logo), 注册登录不再出现"安装包缺少代理信息"。
// 主模板(无 trailer)时 BrandAgentCode 为空, 自动跳过。
// !! 必须在 PatchClientIcon 之后执行: UpdateResource 重写 PE 文件, 对 PE 结束后
// 追加的 overlay 数据保留与否无保证 —— trailer 最后追加, 不依赖任何不确定性。
procedure InjectClientTrailer;
var
  RC: Integer;
  TargetExe: String;
  PsAlive: Boolean;
begin
  if BrandAgentCode = '' then begin
    Log('无品牌 trailer, 跳过客户端注入');
    Exit;
  end;
  TargetExe := ExpandConstant('{app}\') + GetClientExeName('');
  RC := -1;
  // ── 路径 1: brand_reader.ps1 -AppendToExe(PowerShell) ──
  // (2026-11-10: 提取改走 EnsureBrandPs1 幂等入口, 与自检/修复共用, 避免
  //  ExtractTemporaryFile 对同一文件二次调用的不确定行为)
  PsAlive := EnsureBrandPs1;
  if PsAlive then begin
    ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\brand_reader.ps1') +
      '" -ExePath "' + ExpandConstant('{srcexe}') +
      '" -OutDir "' + ExpandConstant('{tmp}') +
      '" -AppendToExe "' + TargetExe + '"', '', RC);
    // 2026-10-24: 注入失败重试一次(脚本对已带 trailer 的目标幂等跳过, 重试安全)
    if RC <> 0 then begin
      Log('客户端 trailer 注入第 1 次退出码 ' + IntToStr(RC) + ', 重试一次');
      RC := -1;
      ExecHidden('powershell.exe',
        '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\brand_reader.ps1') +
        '" -ExePath "' + ExpandConstant('{srcexe}') +
        '" -OutDir "' + ExpandConstant('{tmp}') +
        '" -AppendToExe "' + TargetExe + '"', '', RC);
    end;
  end;
  // ── 路径 2: PascalScript 原生兜底注入(2026-11-09) ──
  // PS 被安全软件拦截/提取失败时, 纯 [Code] 按同一几何(pkglen 回写 + cookie 保持
  // EOF)把 TrailerBody 追加到客户端 exe 尾部。PS 读取路径成功时 TrailerBody 未
  // 缓存 → 惰性 PascalParseBrand 一次(重读安装器尾部, 毫秒级)。
  if RC = 0 then
    Log('客户端品牌 trailer 注入完成(PS 路径)')
  else begin
    Log('PS 注入未成功(退出码 ' + IntToStr(RC) + '), 切 Pascal 原生兜底注入');
    if TrailerBody = '' then
      PascalParseBrand;
    if TrailerBody <> '' then begin
      if PascalAppendTrailerTo(TargetExe) then
        Log('Pascal 兜底注入成功, 品牌双保险已就位')
      else
        Log('Pascal 兜底注入也失败, 继续依赖 brand.json');
    end else
      Log('Pascal 兜底注入无 trailer 缓存(' + PascalFailReason + '), 继续依赖 brand.json');
  end;
end;

// 品牌自检结论持久化(2026-11-10): 安装器 Log() 只有 /LOG 时可见, 终端机器装完
// 出问题没有证据可查 —— 自检结论(通过/降级/失败)追加落 {app}\brand_selfcheck.log,
// 远程排障让用户发回这一个文件即可。行内容全 ASCII(agent/路径/0|1), 避开
// AnsiString 代码页坑; 卸载时与 brand.json/brand.ico 一并补删。
procedure SelfCheckLogAppend(const Line: String);
var
  S: String;
  A: AnsiString;
begin
  S := GetDateTimeString('yyyy/mm/dd hh:nn:ss', '-', ':') + ' ' + Line + #13#10;
  A := AnsiString(S);   // 含变量表达式强转(与 BrandMarksInit 同款已验证路径)
  try
    SaveStringToFile(ExpandConstant('{app}\') + BRAND_SELFCHECK_LOG, A, True);
  except
    Log('品牌自检日志写入失败(忽略)');
  end;
end;

// 安装后品牌自检(2026-11-09 引入, 2026-11-10 用户定案改级): 有代理码的品牌包装
// 完后确认 brand.json 已落 {app} 且客户端 exe 尾部带品牌 trailer。客户端注册读
// 品牌是双通道(brand.json 优先, exe 尾部 trailer 兜底), 任一通道存活注册即正常
// —— 只有双通道同时缺失(真会报"安装包缺少代理信息")才弹窗; 单通道缺失只记
// 日志绝不弹窗。1.0.107 用户实测: json 存活 + trailer 读尾误判时也弹窗, 但用户
// 能正常注册登录 → 被感知为"成功注入也弹窗"。真·主模板(无代理码)直接跳过。
procedure BrandSelfCheck;
var
  AppDir, ExePath, Sum: String;
  JsonOk, TrailerOk: Boolean;
  Attempt: Integer;
  RC: Integer;
begin
  if BrandAgentCode = '' then
    Exit;
  AppDir := ExpandConstant('{app}');
  ExePath := AppDir + '\' + GetClientExeName('');
  // 读尾重试(2026-11-10 更新): 1.0.107 自检误报真根因是 PascalScript
  // FS.ReadBuffer(S[1],N) 100% 抛 998(ReadTailStr 内已修复), 重试从"修根因"降级
  // 为"防真实瞬时占用"(AV 扫描句柄等)。双通道齐时首轮即出零开销, 只有读不到
  // 才最多再等 ~600ms。
  JsonOk := False;
  TrailerOk := False;
  for Attempt := 1 to 3 do begin
    // 2026-11-25 升级为字节级判定: {app}\brand.json 存在但内容陈旧(旧安装包
    // 版本残留, FileCopy FailIfDestExists 语义 bug 造成的升级死循环源头)也判
    // 不通过, 走幂等修复重覆盖
    JsonOk := BrandJsonUpToDate(AppDir);
    TrailerOk := ClientHasTrailer(ExePath);
    if JsonOk and TrailerOk then
      Break;
    if Attempt < 3 then
      Sleep(300);
  end;
  // 幂等修复(2026-11-10): 自检不过先自愈再判级 —— trailer 判缺 → 先 PS 幂等
  // 注入(已带 trailer 幂等跳过也判活), 再 Pascal 原生兜底; json 缺 → 再复制一次。
  // 任何一通道被修活都不弹窗。
  if not (JsonOk and TrailerOk) then begin
    Log('品牌自检未通过, 进入幂等修复: brand.json=' + IntToStr(BoolToInt(JsonOk)) +
      ' trailer=' + IntToStr(BoolToInt(TrailerOk)) + ' (' + ExePath + ')');
    if not TrailerOk then begin
      // 修复 1st: PS 幂等注入(brand_reader.ps1 -AppendToExe; 目标已带 trailer
      // 幂等跳过也回 RC=0 判活, 同时覆盖"读尾误判但 trailer 实际完好"与
      // "trailer 真缺失"两种情形, 服务器已实证该脚本在此环境下读/写尾可靠)
      if EnsureBrandPs1 then begin
        RC := -1;
        ExecHidden('powershell.exe',
          '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\brand_reader.ps1') +
          '" -ExePath "' + ExpandConstant('{srcexe}') + '" -OutDir "' + ExpandConstant('{tmp}') +
          '" -AppendToExe "' + ExePath + '"', '', RC);
        if RC = 0 then
          TrailerOk := True
        else
          Log('PS 幂等修复未成功(退出码 ' + IntToStr(RC) + '), 切 Pascal 兜底');
      end;
      // 修复 2nd: Pascal 原生兜底注入(PS 被安全软件拦死时的最后手段)
      if not TrailerOk then begin
        if TrailerBody = '' then
          PascalParseBrand;
        if TrailerBody <> '' then begin
          if PascalAppendTrailerTo(ExePath) then
            TrailerOk := True   // 返回值自带标记检查/终检, 不再重复读尾(避开读竞态)
          else
            Log('修复失败: Pascal 兜底注入未成功(' + ExePath + ')');
        end else
          Log('修复失败: 无可用 trailer 缓存(' + PascalFailReason + ')');
      end;
    end;
    if not JsonOk then begin
      CopyBrandArtifacts;
      JsonOk := BrandJsonUpToDate(AppDir);
    end;
  end;
  // 结论分级: 双通道齐 → PASS 静默; 单通道存活 → DEGRADED 只落日志; 双缺 → FAIL
  // 弹窗(只有此时注册才真会报"安装包缺少代理信息")。
  if JsonOk and TrailerOk then begin
    Log('品牌自检通过: agent=' + BrandAgentCode + ', brand.json 与客户端 trailer 均已就位 (' +
      ExePath + ')');
    SelfCheckLogAppend('PASS agent=' + BrandAgentCode + ' json=1 trailer=1 exe=' + ExePath);
    Exit;
  end;
  Sum := 'agent=' + BrandAgentCode + ' json=' + IntToStr(BoolToInt(JsonOk)) +
    ' trailer=' + IntToStr(BoolToInt(TrailerOk)) + ' exe=' + ExePath;
  if JsonOk or TrailerOk then begin
    Log('品牌自检降级(不弹窗): 双通道剩其一, 注册不受影响 — ' + Sum);
    SelfCheckLogAppend('DEGRADED ' + Sum);
    Exit;
  end;
  Log('品牌自检失败(双通道全缺, 弹窗): ' + Sum);
  SelfCheckLogAppend('FAIL ' + Sum);
  if not WizardSilent then
    MsgBox('安装已完成, 但品牌信息未能写入本机(品牌配置文件与客户端内置品牌数据均缺失), ' +
           '注册时会提示"安装包缺少代理信息"。' + #13#10#13#10 +
           '建议重新从代理处下载安装包再安装一次; 或在注册界面手动输入代理码完成注册。',
           mbError, MB_OK);
end;

// 客户端 exe 按品牌改名: {app}\doubaoClient.exe → {app}\<品牌名>.exe。
// 资源管理器/桌面/任务栏全部显示品牌名; 改名失败(目标被占用等)保持原名, 安装不受影响。
// 换名升级残留 exe 清理(2026-11-23): 旧版本以别的品牌名安装时, {app} 里留着
// "旧品牌名.exe"(升级覆盖不会删它 —— RenameClientExe 只处理本次新名的目标位),
// 桌面/开始菜单旧快捷方式又指向它: 用户点旧图标 = 打开旧版, 旧版再提示更新,
// 造成"升级完打开还提示更新"的困惑与重复下载。旧客户端进程已在
// PrepareToInstall 里 taskkill, 这里枚举 {app}\*.exe, 除本次解压出的
// doubaoClient.exe(即将按品牌改名)与卸载器外全部删除。删不掉(被占用等)
// 只记日志, 绝不阻断安装; 卸载路径另有 {app}\*.exe 枚举兜底。
procedure CleanupStaleClientExes;
var
  AppDir, ExeFound: String;
  FR: TFindRec;
begin
  AppDir := ExpandConstant('{app}');
  if not DirExists(AppDir) then
    Exit;
  if FindFirst(AppDir + '\*.exe', FR) then begin
    try
      repeat
        ExeFound := FR.Name;
        if (CompareText(ExeFound, '{#APP_EXE}') <> 0) and
           (CompareText(ExeFound, 'unins000.exe') <> 0) then begin
          if DeleteFile(AppDir + '\' + ExeFound) then
            Log('已清理旧版残留 exe: ' + ExeFound)
          else
            Log('旧版残留 exe 删除失败(可能被占用, 保留): ' + ExeFound);
        end;
      until not FindNext(FR);
    finally
      FindClose(FR);
    end;
  end;
end;

procedure RenameClientExe;
var
  Src, Dst, SafeName: String;
begin
  ClientExeName := '{#APP_EXE}';
  if BrandAppName = '' then begin
    Log('无品牌名称, 客户端保持 {#APP_EXE}');
    Exit;
  end;
  SafeName := SafeBrandFileName(BrandAppName);
  if SafeName + '.exe' = '{#APP_EXE}' then
    Exit;
  Src := ExpandConstant('{app}\{#APP_EXE}');
  Dst := ExpandConstant('{app}\') + SafeName + '.exe';
  if not FileExists(Src) then begin
    Log('客户端改名源不存在: ' + Src);
    Exit;
  end;
  // 升级重装: 旧品牌名 exe 已在 {app}(可能正被运行中的旧客户端占用) → 先删;
  // 删不掉 = 在运行, 放弃本次改名(旧客户端进程还是旧 exe, 无冲突)
  if FileExists(Dst) then begin
    if not DeleteFile(Dst) then begin
      Log('旧品牌 exe 删除失败(可能运行中), 保持 {#APP_EXE}');
      Exit;
    end;
  end;
  if RenameFile(Src, Dst) then begin
    ClientExeName := SafeName + '.exe';
    Log('客户端 exe 已按品牌改名: ' + ClientExeName);
  end else
    Log('客户端 exe 改名失败(保持 {#APP_EXE}): ' + Src);
end;

// 卸载补删清单(2026-10-24): 品牌名 exe 是 ssPostInstall 运行期改名的、
// brand.json/brand.ico 是运行期复制落盘的 —— 全都不在 [Files] 卸载日志里,
// Inno 卸载时不会动它们, {app} 目录因此残留删不掉。这里把最终 exe 名(改名
// 失败回退的原名)和品牌预期名都写进 {app}\brand.ini 留档。
// 2026-10-26 起 CurUninstallStepChanged 不再按这份清单删(SetIniString 是
// ANSI INI, 非 ASCII 品牌名在非中文系统落成 "???????.exe" 不可靠), 改为
// 枚举 {app}\*.exe 逐个删除; 本清单仅作排障留档, 保留无害。
// 不能在卸载期用 ExpandConstant('{uninstalldisplayname}') 反推 ——
// Inno 6 没有这个常量, 卸载器一进 usUninstall 就弹
// "unknown constant uninstalldisplayname" 错误框中断卸载
// (2026-10-24 用户实测), 名字必须在安装期持久化或运行期枚举。
// 注: 客户端 brand.py 只读 brand.json/exe 尾部, 不读 brand.ini, 无冲突。
procedure SaveUninstallBrandInfo;
var
  IniPath: String;
begin
  IniPath := ExpandConstant('{app}\brand.ini');
  if ClientExeName = '' then
    ClientExeName := '{#APP_EXE}';
  SetIniString('uninstall', 'exe_name', ClientExeName, IniPath);
  // 品牌预期名也记一份: 覆盖"旧品牌 exe 正在运行导致本次改名回退"的场景 ——
  // 旧品牌 exe 仍留在 {app}, 卸载时两个名字都尝试删除(FileExists 兜底)
  if BrandAppName <> '' then
    SetIniString('uninstall', 'brand_exe_name', SafeBrandFileName(BrandAppName) + '.exe', IniPath)
  else
    SetIniString('uninstall', 'brand_exe_name', '', IniPath);
  Log('卸载补删清单已写入: ' + IniPath + ' (exe=' + ClientExeName + ')');
end;

// Windows shell 图标缓存刷新: exe 图标资源已被 icon_patch.ps1 替换, 但资源管理器/
// 桌面快捷方式可能仍显示缓存的旧图标(用户实测"客户端图标没变"的常见原因)。
// 2026-10-27 调整: -show 之外追加 -ClearIconCache(直接清图标缓存库), 并且把本
// 刷新挪到 ssPostInstall【最后一步】—— 之前刷新后还有漫长的 Chromium 解压,
// 期间 shell 重建缓存又把旧图标写了回去。失败不阻塞安装。
procedure RefreshIconCache;
var
  RC: Integer;
begin
  RC := -1;
  ExecHidden(ExpandConstant('{win}\System32\ie4uinit.exe'), '-ClearIconCache', '', RC);
  Log('图标缓存清除退出码: ' + IntToStr(RC));
  RC := -1;
  ExecHidden(ExpandConstant('{win}\System32\ie4uinit.exe'), '-show', '', RC);
  Log('图标缓存刷新退出码: ' + IntToStr(RC));
end;

// ---------- 快捷方式图标钉到品牌 logo(2026-10-27) ----------

// SHChangeNotify: 广播"关联关系变更"让 Explorer 丢弃图标/关联缓存并重新解析。
// 参数按 Win32 原型传 0(NULL); 失败不抛异常(外部 API)。
const
  SHCNE_ASSOCCHANGED = $08000000;
  SHCNF_IDLIST = 0;

procedure SHChangeNotify(wEventId, uFlags, dwItem1, dwItem2: LongInt);
external 'SHChangeNotify@shell32.dll stdcall';

// [Icons] 在 ssInstall 阶段创建快捷方式, 那时客户端 exe 还是默认图标; 即便
// ssPostInstall 里 icon_patch.ps1 替换了 exe 图标资源, 已存在的 .lnk 也常因
// shell 图标缓存继续显示默认图标(2026-10-27 用户实测)。这里在图标替换完成后
// 用 shortcut_fix.ps1(走 PowerShell 的 WScript.Shell COM, 带写后回读)重写
// 桌面/开始菜单快捷方式, 并把 IconLocation 显式钉到 {app}\brand.ico(代理
// logo; 无 logo 时跟随品牌 exe 本身), 最后 SHChangeNotify 刷缓存。
// 2026-10-27 真机教训: 不用 Inno [Code] 的 CreateOleObject —— GH windows
// 真机安装实测它抛空异常且把 .lnk 写坏(读回 TargetPath 为空)。
// 注意: Inno PascalScript 不支持嵌套子过程, FixOneShortcut 独立声明(全部显式传参)。
procedure FixOneShortcut(const LnkDir, AppDir, ExeName, ExtraArgs: String);
var
  Code: Integer;
begin
  Code := -1;
  if ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\shortcut_fix.ps1') +
      '" -LnkPath "' + LnkDir + '\' + GetAppName('') + '.lnk' +
      '" -Target "' + AppDir + '\' + ExeName +
      '" -WorkDir "' + AppDir + '"' + ExtraArgs, '', Code) and (Code = 0) then
    Log('快捷方式已更新: ' + LnkDir + '\' + GetAppName('') + '.lnk')
  else
    Log('快捷方式更新失败(退出码 ' + IntToStr(Code) + '), 保持 [Icons] 原样: ' + LnkDir);
end;

// 换名升级残留快捷方式清理: 旧品牌 <旧名>.lnk 指向 AppDir 下已被
// CleanupStaleClientExes 删除的旧 exe —— 用户双击它仍会看到"程序打不开/旧版
// 还在"的混乱。规则(见 shortcut_fix.ps1 -CleanupDir 模式): 目录内 *.lnk 解析
// 目标在 AppDir 下 → 删除, 除非 ①目标等于本次新 exe(用户自建的新版快捷方式
// 存活) ②文件名在 KeepNames 白名单。KeepNames 必须包含卸载 lnk —— 卸载器
// unins000.exe 也在 AppDir 下, 但它是本次 [Icons] 的合法成员。桌面与 {group}
// (DefaultGroupName 固定 doubaoClient, 新旧版本同目录, 无孤儿分组文件夹问题)。
// 失败只记日志不阻断 —— 清理失败只是旧图标残留, 不影响新快捷方式重写。
procedure CleanupStaleShortcuts(const LnkDir, AppDir, ExeName, KeepNames: String);
var
  Code: Integer;
begin
  Code := -1;
  if ExecHidden('powershell.exe',
      '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\shortcut_fix.ps1') +
      '" -CleanupDir "' + LnkDir +
      '" -AppDir "' + AppDir +
      '" -NewExe "' + AppDir + '\' + ExeName +
      '" -KeepNames "' + KeepNames + '"', '', Code) and (Code = 0) then
    Log('旧品牌快捷方式清理完成: ' + LnkDir)
  else
    Log('旧品牌快捷方式清理未执行成功(退出码 ' + IntToStr(Code) + '), 跳过: ' + LnkDir);
end;

procedure UpdateBrandShortcuts;
var
  AppDir, ExeName, IcoPath, ExtraArgs, BrandName, Keep: String;
begin
  AppDir := ExpandConstant('{app}');
  ExeName := GetClientExeName('');
  IcoPath := AppDir + '\brand.ico';
  if not FileExists(IcoPath) then
    IcoPath := '';
  try
    ExtractTemporaryFile('shortcut_fix.ps1');
  except
    Log('shortcut_fix.ps1 提取失败, 快捷方式保持 [Icons] 原样');
    Exit;
  end;
  // 品牌名进命令行前剔除引号, 防止截断参数(与 PatchClientIcon 同规则)
  BrandName := GetAppName('');
  StringChangeEx(BrandName, '"', '', True);
  ExtraArgs := '';
  if IcoPath <> '' then
    ExtraArgs := ExtraArgs + ' -IconPath "' + IcoPath + '"';
  if BrandName <> '' then
    ExtraArgs := ExtraArgs + ' -Description "' + BrandName + '"';
  // 先清旧品牌残留快捷方式, 再重写本次 [Icons] 的桌面/开始菜单快捷方式。
  // KeepNames 与 [Icons] 三条目对齐: <品牌>.lnk(桌面+分组, 目标=新 exe 本就
  // 受保护, 按名双保险) + 卸载 <品牌>.lnk(目标 unins000.exe 在 AppDir 下,
  // 必须按名保留)。旧品牌的"卸载 <旧名>.lnk"不在白名单 → 一并清掉。
  Keep := BrandName + '.lnk;卸载 ' + BrandName + '.lnk';
  CleanupStaleShortcuts(ExpandConstant('{autodesktop}'), AppDir, ExeName, Keep);
  CleanupStaleShortcuts(ExpandConstant('{group}'), AppDir, ExeName, Keep);
  FixOneShortcut(ExpandConstant('{autodesktop}'), AppDir, ExeName, ExtraArgs);
  FixOneShortcut(ExpandConstant('{group}'), AppDir, ExeName, ExtraArgs);
  SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, 0, 0);
  Log('SHChangeNotify(SHCNE_ASSOCCHANGED) 已广播');
end;

// ---------- 客户端 exe 图标/版本资源品牌替换 ----------

// 用 icon_patch.ps1(Win32 UpdateResource)把品牌 ico 写进客户端 exe(按品牌改名后的
// 最终文件名)的图标资源, 并在传 -AppName/-Version 时重写 RT_VERSION —— 资源管理器
// 悬停提示/右键属性页的产品名/文件说明/版本号全部显示品牌。
// 无品牌(主模板)时跳过; 有品牌名但无 logo 时仍执行(仅版本资源品牌化)。
// 失败只记日志, 不阻塞安装。
procedure PatchClientIcon;
var
  RC: Integer;
  HasIco: Boolean;
  Args, BrandName, BrandVer: String;
begin
  HasIco := FileExists(ExpandConstant('{tmp}\' + BRAND_ICO));
  if (not HasIco) and (BrandAppName = '') then begin
    Log('无品牌 logo 且无品牌名, 客户端保持默认图标/版本资源');
    Exit;
  end;
  try
    ExtractTemporaryFile(ICON_PATCH_PS1);
  except
    Log('icon_patch.ps1 提取失败, 跳过客户端图标/版本资源替换');
    Exit;
  end;
  Args := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\icon_patch.ps1') +
    '" -ExePath "' + ExpandConstant('{app}\') + GetClientExeName('') +
    '" -IcoPath "' + ExpandConstant('{tmp}\' + BRAND_ICO) + '"';
  if BrandAppName <> '' then begin
    // 品牌名/版本进命令行前剔除引号, 防止截断参数
    BrandName := BrandAppName;
    StringChangeEx(BrandName, '"', '', True);
    BrandVer := BrandVersion;
    StringChangeEx(BrandVer, '"', '', True);
    if BrandVer = '' then
      BrandVer := '{#APP_VERSION}';
    Args := Args + ' -AppName "' + BrandName + '" -Version "' + BrandVer + '"';
  end;
  RC := -1;
  ExecHidden('powershell.exe', Args, '', RC);
  if RC = 0 then
    Log('客户端图标/版本资源品牌替换完成')
  else
    Log('客户端图标/版本资源品牌替换退出码: ' + IntToStr(RC));
end;

// ---------- WebView2 Runtime(pywebview 依赖) ----------

function WebView2Installed(): Boolean;
var
  PV: String;
begin
  PV := '';
  Result :=
    (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + WEBVIEW2_REG_GUID, 'pv', PV) and (PV <> '')) or
    (RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WEBVIEW2_REG_GUID, 'pv', PV) and (PV <> '')) or
    (RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + WEBVIEW2_REG_GUID, 'pv', PV) and (PV <> ''));
end;

procedure EnsureWebView2;
var
  RC: Integer;
  TmpExe: String;
  HasBuiltIn, Installed: Boolean;
  I: Integer;
begin
  if WebView2Installed() then begin
    Log('WebView2 已安装, 跳过');
    Exit;
  end;
  TmpExe := ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe');
  // 引导器优先用安装包内置(离线必成, 不受网络/安全软件下载拦截影响);
  // 旧主模板 payload 没有才联网下载官方 Evergreen 引导器(~2MB)兜底。
  HasBuiltIn := True;
  try
    ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
  except
    HasBuiltIn := False;
  end;
  if HasBuiltIn then
    Log('使用安装包内置 WebView2 引导器')
  else begin
    Log('安装包未内置 WebView2 引导器, 联网下载官方引导器兜底');
    if not TryDownloadOne(WEBVIEW2_URL, TmpExe) then begin
      Log('WebView2 引导器下载失败');
      if not WizardSilent then
        MsgBox('WebView2 运行时自动下载失败。' #13#10 +
               '如果安装后客户端无法打开, 请到以下地址手动安装后重试:' #13#10 +
               'https://developer.microsoft.com/microsoft-edge/webview2/', mbError, MB_OK);
      Exit;
    end;
  end;
  // 2026-12-21 白屏根治: Evergreen 引导器在部分系统上先退出、真实安装后台继续,
  // 此前 ExecHidden 返回后立即查注册表 → 误报"安装未完成"。改为: 静默安装 +
  // 装后轮询注册表等生效(90s); 未生效自动重跑一次引导器再轮询(60s)。
  // 三重兜底(内置离线 + 轮询等生效 + 重跑)后仍缺失, 基本只剩真需重启的极端系统。
  Installed := False;
  ExecHidden('"' + TmpExe + '"', '/silent /install', '', RC);
  Log('WebView2 静默安装第 1 次退出码: ' + IntToStr(RC));
  for I := 1 to 45 do begin
    if WebView2Installed() then begin
      Installed := True;
      break;
    end;
    Sleep(2000);
  end;
  if not Installed then begin
    Log('90s 轮询未生效, 自动重跑引导器一次');
    ExecHidden('"' + TmpExe + '"', '/silent /install', '', RC);
    Log('WebView2 静默安装第 2 次退出码: ' + IntToStr(RC));
    for I := 1 to 30 do begin
      if WebView2Installed() then begin
        Installed := True;
        break;
      end;
      Sleep(2000);
    end;
  end;
  if Installed then
    Log('WebView2 安装完成(注册表轮询确认生效)')
  else begin
    Log('WebView2 轮询+重跑后仍未检测到(基本只剩需重启的极端系统)');
    // 客户端首启还有 webview2.py 自动补装兜底, 提示保持温和、不阻断安装
    if not WizardSilent then
      MsgBox('WebView2 运行时安装未完成(可能需要重启系统生效)。' #13#10 +
             '客户端若无法打开, 请重启电脑后再试。', mbInformation, MB_OK);
  end;
end;

// ---------- Chromium(playwright 1.47.0 → rev {#CHROMIUM_REV}) ----------

function ChromiumReady(): Boolean;
begin
  Result :=
    FileExists(ExpandConstant('{localappdata}\ms-playwright\chromium-' + CHROMIUM_REV + '\chrome-win64\chrome.exe')) or
    FileExists(ExpandConstant('{localappdata}\ms-playwright\chromium-' + CHROMIUM_REV + '\chrome-win\chrome.exe'));
end;

// 解压落地: ms-playwright\chromium-<rev>\chrome-win(64)\ + INSTALLATION_COMPLETE 标记
// 退出码: 0=成功 1=zip 无效/解压失败/落地终检失败 2=旧内核目录被占用 3=磁盘空间不足 4=脚本异常;
// 无论成败脚本都写 %LOCALAPPDATA%\ms-playwright\doubao_chromium_setup.log, 失败可据此定位
function ExtractChromiumZip(const ZipFile: String; var ExitCode: Integer): Boolean;
begin
  Result := False;
  ExitCode := -1;
  ExecHidden('powershell.exe',
    '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{tmp}\chromium_setup.ps1') +
    '" -ZipPath "' + ZipFile + '" -TargetRoot "' + ExpandConstant('{localappdata}\ms-playwright') +
    '" -Rev ' + CHROMIUM_REV, '', ExitCode);
  // 2026-10-23: 退出码 0 即成功 —— 脚本内已做"落地终检"(约定路径 chrome.exe 真实存在
  // 才 exit 0, EAP=Stop 任何异常 exit 4), 信任它。此前再叠加 ChromiumReady() 复核,
  // 历史上曾因两侧路径理解不一致把成功解压误报成"错误代码 0"弹窗。
  Result := (ExitCode = 0);
  if not Result then
    Log('Chromium 解压/落地失败(zip=' + ZipFile + ', 退出码 ' + IntToStr(ExitCode) + ')');
end;

// 只清理我们自己内核目录(ms-playwright)下的 chrome.exe 残留进程 —— 这些是客户端
// 自动化浏览器(升级/重装时上次会话没退干净)锁住内核目录的最大来源; 用户自己的
// Chrome/Edge 装在别处, 路径不匹配绝不误杀(2026-11-06 兼容优化, 对应退出码 2)。
procedure KillOurChromium;
var
  RC: Integer;
begin
  // 命令行保持纯 ASCII; 单引号串(PS 层)嵌在双引号 -Command 里, Pascal 字面量里
  // 单引号转义为两个单引号。Stop 后稍候片刻让文件锁释放。
  ExecHidden('powershell.exe',
    '-NoProfile -ExecutionPolicy Bypass -Command ' +
    '"Get-CimInstance Win32_Process | Where-Object { $_.Name -eq ''chrome.exe'' ' +
    '-and $_.ExecutablePath -like ''*ms-playwright*'' } | ' +
    'ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; ' +
    'Start-Sleep -Milliseconds 800"',
    '', RC);
  Log('已自动清理 ms-playwright 下残留的内核进程(如无残留则空跑, rc=' + IntToStr(RC) + ')');
end;

procedure EnsureChromium;
var
  Page: TOutputProgressWizardPage;
  ZipPath: String;
  HasBundled, BundledDone: Boolean;
  RC: Integer;
  FailMsg: String;
begin
  if ChromiumReady() then begin
    Log('Chromium ' + CHROMIUM_REV + ' 已就绪, 跳过');
    Exit;
  end;
  ExtractTemporaryFile(CHROMIUM_SETUP_PS1);
  ZipPath := ExpandConstant('{tmp}\' + CHROMIUM_BUNDLED_ZIP);
  DeleteFile(ZipPath);
  // 解压前先做一次残留进程清理(成本 ~1s): 上次客户端会话的自动化浏览器可能还
  // 锁着内核目录, 提前清掉可以把最常见的"目录被占用"直接消解在失败发生之前。
  KillOurChromium;

  Page := CreateOutputProgressPage('正在安装 Chromium 浏览器内核', '内置离线解压, 全程无需联网');
  Page.Show;
  try
    // 内置包离线解压(唯一路径, 不存在任何联网下载分支): build_exe.py 已把国内源
    // 预下载的 Chromium 打进安装包。安装期绝不联网 —— 失败交客户端首启补装。
    HasBundled := True;
    try
      ExtractTemporaryFile(CHROMIUM_BUNDLED_ZIP);
    except
      HasBundled := False;  // 旧主模板未内置
    end;
    BundledDone := False;
    FailMsg := '';
    RC := -1;
    if not HasBundled then begin
      FailMsg := '本安装包未内置浏览器内核(旧版主模板产物), 安装会继续完成。' #13#10 +
                 '客户端首次启动时会自动联网补装内核; 如补装不成功, 请到代理后台重新下载最新版安装包。';
      Log('安装包未内置 Chromium(旧主模板), 拒绝联网下载, 转客户端首启补装');
    end else begin
      Page.SetText('正在解压内置 Chromium 内核(约 500MB, 无需联网)...', '一次解压, 长期使用');
      Page.SetProgress(0, 1);
      BundledDone := ExtractChromiumZip(ZipPath, RC);
      // 2026-11-06 兼容优化: 首次失败不立即打扰用户 —— 磁盘临时被占/杀软瞬时
      // 拦截/残留进程清理竞态多为一次性问题, 原地重试一次, 大部分电脑就此静默通过。
      // 磁盘空间不足(RC=3)重试无意义, 直接走提示。
      if (not BundledDone) and (RC <> 3) then begin
        Log('解压失败(退出码 ' + IntToStr(RC) + '), 自动重试一次');
        KillOurChromium;
        BundledDone := ExtractChromiumZip(ZipPath, RC);
        if BundledDone then
          Log('重试解压成功(自动兼容修复生效)');
      end;
      // 2026-12-21: 被占用(RC=2)是"客户开着浏览器装新版"场景的常态, 单次重试
      // 碰运气不够 —— 两次重试间把自家内核残留进程清杀 + 缓 2s 让文件锁释放,
      // 配合 chromium_setup.ps1 的"占用目录改名挪走"兜底, 把 RC=2 消化在安装期内。
      if (not BundledDone) and (RC = 2) then begin
        Log('重试后仍报被占用(退出码 2), 二次清杀进程+缓释后再试');
        KillOurChromium;
        Sleep(2000);
        BundledDone := ExtractChromiumZip(ZipPath, RC);
        if BundledDone then
          Log('二次重试解压成功(占用兜底生效)');
      end;
      if BundledDone then
        Page.SetProgress(1, 1)
      else begin
        // 2026-11-06: 提示语从"红色错误警告"降级为"温和说明"(配合 mbInformation):
        // 内核没装上不是致命故障(客户端首启自动校验+补装), 去掉"错误代码 N"式
        // 生硬编号, 按退出码给人话原因; 日志路径保留一行供排查, 不再罗列恐吓清单。
        if RC = 3 then
          FailMsg := '电脑磁盘空间有点紧张, 这次先跳过了浏览器内核安装。' #13#10 +
                     '建议稍后清理一下 C 盘(腾出约 1.5GB), 客户端首次启动时会自动帮您补装。'
        else if RC = 2 then
          FailMsg := '浏览器组件暂时被占用, 这次先跳过了内核安装。' #13#10 +
                     '客户端首次启动时会自动检测并补装; 若补装不成功, 关闭正在运行的浏览器后重开客户端即可。'
        else
          FailMsg := '浏览器内核安装遇到一点小波折, 这次先跳过了。' #13#10 +
                     '不影响本次安装, 客户端首次启动时会自动校验内核并联网补装。';
        Log('内置 Chromium 解压失败(重试后仍未就绪), 转温和提示, 安装继续');
      end;
      DeleteFile(ZipPath);
    end;
  finally
    Page.Hide;
  end;

  if not BundledDone then begin
    Log('Chromium 未就绪(安装继续, 客户端首启会引导处理)');
    // 注意: 变量与字符串拼接必须显式 +, 字面量紧连写法(FailMsg #13#10)ISCC 会报 comma expected
    if not WizardSilent then
      MsgBox(FailMsg + #13#10#13#10 +
             '本次安装会继续完成, 请放心使用。', mbInformation, MB_OK);
  end;
end;

// ---------- 主流程 ----------

// 一键升级自愈(2026-11-04 用户实测 1.0.80 升级"纹丝不动"根因修复):
// 旧客户端(Python/pywebview)不响应 InnoSetup CloseApplications 的优雅关闭请求,
// 运行中的主 exe 被锁; VERYSILENT + SUPPRESSMSGBOXES 把报错弹窗压掉 → 安装
// 静默失败。这里在文件复制前枚举 {app}\*.exe 逐个 taskkill /F /IM, 把旧进程
// 杀干净再装。全新安装({app} 不存在)直接跳过。
// 2026-11-25 致命修复(用户实测 1.0.163→1.0.164 升级必失败): 此前 taskkill 带
// /T 连坐杀整棵进程树 —— 而安装器本身就是旧客户端的子进程(客户端提权运行/
// UAC 关闭时 bridge Popen 直拉成功, 安装器 parent=旧客户端), /T 一开杀把刚
// 拉起的安装器自己一起杀掉 → 客户端与安装器双双退出、什么都没装(用户看到的
// 正是"exe 关了、安装器也关了、没安装"); 非提权客户端走 UAC runas 拉起时
// parent 链断裂才侥幸存活 —— 这就是升级"时好时坏"的真根因。taskkill 按 /IM
// 镜像名匹配本就覆盖全部旧客户端进程(runner 是进程内线程无独立进程, 锁 {app}
// 的只有客户端自身镜像), 改为不带 /T; 浏览器子进程(chrome.exe, 锁 profile/
// 内核目录但绝不锁 {app})改由 KillOurChromium 定向清理(按 ExecutablePath
// 白名单匹配, 绝不误杀其它进程, 更不可能杀到安装器自己)。
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  AppDir, ExeFound: String;
  RCode: Integer;
  FR: TFindRec;
begin
  Result := '';
  NeedsRestart := False;
  KilledOldClient := False;
  HadOldClient := False;

  AppDir := ExpandConstant('{app}');
  if DirExists(AppDir) and FindFirst(AppDir + '\*.exe', FR) then begin
    try
      repeat
        ExeFound := FR.Name;
        if CompareText(ExeFound, 'unins000.exe') <> 0 then begin
          HadOldClient := True;   // {app} 里已有客户端 exe = 本次是升级覆盖
          Exec(ExpandConstant('{cmd}'),
            '/C taskkill /F /IM "' + ExeFound + '" >nul 2>&1', '',
            SW_HIDE, ewWaitUntilTerminated, RCode);
          if RCode = 0 then begin
            KilledOldClient := True;
            Log('已结束运行中的旧客户端: ' + ExeFound);
          end;
        end;
      until not FindNext(FR);
    finally
      FindClose(FR);
    end;
  end;
  // 兼带历史通用名(极旧版本/品牌改名回退场景)
  Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM "doubaoClient.exe" >nul 2>&1', '',
    SW_HIDE, ewWaitUntilTerminated, RCode);
  if RCode = 0 then
    KilledOldClient := True;
  // 旧客户端被强杀后其 playwright 浏览器子进程变孤儿, 锁着浏览器 profile 与
  // ms-playwright 内核目录(新客户端要复用同一 profile) —— 白名单定向清杀
  KillOurChromium;
  // 强杀后给句柄释放留一点时间(通常瞬时, 保险 0.8s)
  if KilledOldClient then
    Sleep(800);
end;

// [Run] 重启新版判定(2026-11-06): [Run] 条目只负责 GUI 向导(完成页勾选项,
// 默认勾上)。静默链路(/SILENT 一键升级)的自动重启不依赖 [Run] postinstall
// 在静默模式下的处理差异, 改在 CurStepChanged(ssDone) 里确定性 Exec 拉起,
// 条件 = 升级覆盖安装(HadOldClient/KilledOldClient); 全新静默安装
// (GH 真机校验等)不自动启动, 保持环境干净。
function ShouldAutoLaunch(): Boolean;
begin
  Result := not WizardSilent;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  RC: Integer;
begin
  if CurStep = ssDone then begin
    // 静默一键升级装完确定性拉起新版(升级判定同 ShouldAutoLaunch 旧逻辑:
    // a) 我们刚 taskkill 过运行中的旧客户端  b) {app} 里本来就有客户端 exe)。
    // ewNoWait: 安装器退出后新进程独立存活。
    if WizardSilent and (KilledOldClient or HadOldClient) then begin
      Exec(ExpandConstant('{app}') + '\' + GetClientExeName(''), '', '',
           SW_SHOW, ewNoWait, RC);
      Log('静默升级完成 → 已自动拉起新版客户端(' + GetClientExeName('') + ')');
    end;
  end;
  if CurStep = ssPostInstall then begin
    // 顺序(2026-10-23 定案): 品牌 json/ico 先落 {app} → exe 按品牌改名 → 图标替换
    // (UpdateResource 重写 PE, 必须在 trailer 注入之前) → trailer 注入改名后的 exe
    // 尾部(双保险, 最后追加不再被后续任何写文件操作破坏) → 图标缓存刷新 →
    // WebView2 → Chromium。品牌链路全部在 Chromium 之前 —— Chromium 失败弹窗
    // 阻塞用户点击"确定"期间, 品牌已经就位, 客户端任何情况下都能拿到品牌。
    CopyBrandArtifacts;   // 品牌 json/ico → {app}
    CleanupStaleClientExes; // 换名升级: 删除旧品牌名残留 exe(必须在改名前, 此刻新 exe 还叫 doubaoClient.exe)
    RenameClientExe;      // doubaoClient.exe → <品牌名>.exe
    SaveUninstallBrandInfo; // 卸载补删清单(改名 exe/品牌产物不在卸载日志里)
    PatchClientIcon;      // 客户端 exe 图标 → 品牌资源 + PE overlay 回填(保 PKG)
    InjectClientTrailer;  // 品牌 trailer → 客户端 exe 尾部(PS 失败自动切 Pascal 兜底)
    BrandSelfCheck;       // 安装后品牌自检(2026-11-09): 缺失明确告知, 绝不静默降级
    UpdateBrandShortcuts; // 桌面/开始菜单快捷方式 IconLocation 钉 brand.ico
    EnsureWebView2;       // 渲染层(小文件, 先装)
    EnsureChromium;       // 内置包本地离线解压(唯一路径), 失败自动重试+温和提示
    RefreshIconCache;     // 图标缓存清除+刷新必须放在最后: 刷新后不能再有会
  end;                    // 触发 shell 重建缓存的大动作, 桌面才停留在品牌图标
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  AppDir, IniPath, Target, ExeFound, DataDir, PWDir, Msg: String;
  RCode: Integer;
  FR: TFindRec;
begin
  if CurUninstallStep = usUninstall then begin
    AppDir := ExpandConstant('{app}');
    // 2026-10-29(用户要求): 卸载前先杀客户端进程, 否则文件被占删不掉/数据目录删不掉。
    // 客户端 exe 已按品牌改名, 名字运行期才确定 —— 枚举 {app}\*.exe 逐个 taskkill,
    // 兼带旧名 doubaoClient.exe(历史版本)。
    if FindFirst(AppDir + '\*.exe', FR) then begin
      try
        repeat
          ExeFound := FR.Name;
          if CompareText(ExeFound, 'unins000.exe') <> 0 then
            Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM "' + ExeFound + '" /T >nul 2>&1', '', SW_HIDE, ewWaitUntilTerminated, RCode);
        until not FindNext(FR);
      finally
        FindClose(FR);
      end;
    end;
    Exec(ExpandConstant('{cmd}'), '/C taskkill /F /IM "doubaoClient.exe" /T >nul 2>&1', '', SW_HIDE, ewWaitUntilTerminated, RCode);
    // 品牌名 exe(运行期改名) + brand.json/brand.ico(运行期落盘)都不在
    // [Files] 卸载日志里, 必须在这里补删。绝不用
    // ExpandConstant('{uninstalldisplayname}') 反推名字 —— Inno 6 无此常量,
    // 卸载器会弹 "unknown constant" 错误框直接中断整个卸载流程
    // (2026-10-24 用户实测, 本函数旧版就是这么写的)。
    //
    // 2026-10-26 真机卸载验证(en-US runner)抓到: 旧版按 {app}\brand.ini
    // 清单删 —— 但 brand.ini 是 ANSI INI, SetIniString 写非 ASCII 品牌名时
    // 在非中文系统落成 "???????.exe", GetIniString 读回后 FileExists 永远
    // 为假 -> 品牌名 exe 残留, {app} 目录删不掉(错误 145)。zh-CN 系统
    // (GBK)碰巧能表示品牌名才显得"正常", 不能依赖这一点。
    // 修复: 不再信任 ini 里的名字 —— 枚举 {app}\*.exe 逐个删除, 只保留
    // 卸载器自身 unins000.exe。能出现在 {app} 根下的非卸载器 exe 一定是
    // 客户端程序(安装期改名/历史升级/回退名), 提前删掉不影响 [Files]。
    if FindFirst(AppDir + '\*.exe', FR) then begin
      try
        repeat
          ExeFound := FR.Name;
          if CompareText(ExeFound, 'unins000.exe') <> 0 then begin
            Target := AppDir + '\' + ExeFound;
            if DeleteFile(Target) then
              Log('已删除客户端 exe: ' + Target)
            else
              Log('客户端 exe 删除失败(可能运行中): ' + Target);
          end;
        until not FindNext(FR);
      finally
        FindClose(FR);
      end;
    end;
    // 运行期落盘的品牌产物同样不在卸载日志里, 一并清理(不存在时静默跳过)
    IniPath := AppDir + '\brand.ini';
    DeleteFile(ExpandConstant('{app}\brand.json'));
    DeleteFile(ExpandConstant('{app}\brand.ico'));
    DeleteFile(ExpandConstant('{app}\') + BRAND_SELFCHECK_LOG);
    DeleteFile(IniPath);
  end;

  // 2026-10-29(用户要求): 卸载完成后可选删除全部本地数据 ——
  //   %LOCALAPPDATA%\doubaoClient  = 任务记录(data.db) + 豆包账号 + 下载的视频图片 + 日志 + 浏览器 profile
  //   %LOCALAPPDATA%\ms-playwright = 内置 Chromium 内核缓存
  // 弹窗让用户选(默认"是"): 下载目录里可能有用户还要的成片, 不能静默删。
  if CurUninstallStep = usPostUninstall then begin
    DataDir := ExpandConstant('{localappdata}') + '\doubaoClient';
    PWDir := ExpandConstant('{localappdata}') + '\ms-playwright';
    if DirExists(DataDir) or DirExists(PWDir) then begin
      // 静默卸载(无人值守/自动化)不能弹 MsgBox —— 会永远阻塞等输入(2026-10-29
      // install-verify 真机实抓: VERYSILENT 卸载卡死在本弹窗)。静默路径一律
      // 保留数据并落日志; GUI 卸载才询问。
      if UninstallSilent then begin
        Log('静默卸载: 保留本地数据(如需清理请手动删除 ' + DataDir + ' 与 ' + PWDir + ')');
      end else begin
        Msg := '是否同时删除本地数据？' + #13#10 + #13#10 + '包括: 任务记录、豆包账号、已下载的视频图片、日志、内置内核缓存。' + #13#10 + '删除后不可恢复, 请确认下载目录里没有你还需要的成片。';
        if MsgBox(Msg, mbInformation, MB_YESNO) = IDYES then begin   // 默认按钮=首个(是)
          // 2026-11-06(残留自愈闭环): 删 ms-playwright 前先清自家内核残留进程 ——
          // 否则孤儿 chrome.exe(上次会话崩溃遗留)锁着文件, DelTree 删一半,
          // 留下半残目录, 下次安装重建时被锁 → 历史上"错误代码 2/4"弹窗的主诱因。
          KillOurChromium;
          DelTree(DataDir, True, True, True);
          DelTree(PWDir, True, True, True);
          Log('已删除本地数据: ' + DataDir + ' 与 ' + PWDir);
        end else
          Log('用户选择保留本地数据');
      end;
    end;
    // 2026-11-26(用户实测卸载残留): [Files] 卸载日志只记录安装期落盘的文件,
    // 运行期写进 _internal 的文件(site.json/缓存等)不在日志里 → 卸载后
    // _internal 删不掉, 整个 {app} 目录残留。这里整树兜底删除; 正在运行的
    // unins000.exe/unins000.dat 被系统锁定, DelTree 自动跳过, 由 Inno 自删
    // 机制(临时副本)在卸载器退出后清掉最后两个文件并移除空目录。
    AppDir := ExpandConstant('{app}');
    DelTree(AppDir, True, True, True);
    Log('已兜底递归删除安装目录: ' + AppDir);
  end;
end;

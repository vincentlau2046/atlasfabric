# Phase 7 Windows 10/11 x64 原生验收脚本（release-plan.md 约定参数）
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance\product-windows.ps1 `
#     -Tarball C:\path\atlaswork-atlasfabric-0.1.81.tgz `
#     -ExpectedSha256 <64hex> `
#     -Stage WIN1 `
#     [-TempRoot C:\temp\af-win-e2e]
param(
  [Parameter(Mandatory = $true)][string]$Tarball,
  [Parameter(Mandatory = $true)][string]$ExpectedSha256,
  [ValidateSet("WIN1", "WIN2", "WIN3", "WIN4", "WIN5")][string]$Stage = "WIN1",
  [string]$TempRoot = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Assert-ExitZero([string]$Step, [int]$Code, [string]$Detail = "") {
  if ($Code -ne 0) {
    throw "FAIL [$Step]: exit=$Code $Detail"
  }
}

$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$nodeVer = (& node -v).Trim()
Assert-ExitZero "node -v" $LASTEXITCODE
$npmVer = (& npm.cmd -v).Trim()
Assert-ExitZero "npm.cmd -v" $LASTEXITCODE

Write-Output "=== AtlasFabric Windows Acceptance ($Stage) ==="
Write-Output ("OS: {0} | Build: {1} | Arch: {2} | RAM: {3} GB | Node: {4} | npm: {5}" -f `
  $os.Caption, $os.BuildNumber, $os.OSArchitecture, [math]::Round($cs.TotalPhysicalMemory / 1GB, 1), $nodeVer, $npmVer)

if (-not (Test-Path -LiteralPath $Tarball)) {
  throw "FAIL [tarball]: file not found: $Tarball"
}
$actualSha = (Get-FileHash -LiteralPath $Tarball -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualSha -ne $ExpectedSha256.ToLowerInvariant()) {
  throw "FAIL [tarball-sha256]: expected=$ExpectedSha256 actual=$actualSha"
}
Write-Output "PASS: 1 tarball sha256 ($actualSha)"

$createdTemp = $false
if ([string]::IsNullOrWhiteSpace($TempRoot)) {
  $TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("af-win-e2e-" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))
  $createdTemp = $true
}
New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null

$results = [ordered]@{}

try {
  $prefix = Join-Path $TempRoot "prefix"
  $npmCache = Join-Path $TempRoot "npm-cache"
  New-Item -ItemType Directory -Path $prefix, $npmCache -Force | Out-Null

  # 离线安装单一 tgz（空缓存，禁用 audit/fund/registry 拉包）
  & npm.cmd install -g --prefix $prefix --cache $npmCache --offline --no-audit --no-fund $Tarball
  Assert-ExitZero "npm install -g --offline" $LASTEXITCODE
  $afCmd = Join-Path $prefix "atlasfabric.cmd"
  if (-not (Test-Path -LiteralPath $afCmd)) {
    throw "FAIL [install]: missing $afCmd"
  }
  Write-Output "PASS: 2 offline npm install -g ($afCmd)"
  $results["offline_install"] = "pass"

  # AC-31c：空根先运行 doctor → 必须零写盘
  $emptyRoot = Join-Path $TempRoot "empty-root"
  $docOut = & $afCmd doctor --root $emptyRoot 2>&1
  Assert-ExitZero "doctor empty root" $LASTEXITCODE ($docOut | Out-String)
  if (Test-Path -LiteralPath $emptyRoot) {
    throw "FAIL [AC-31c]: doctor created empty root directory $emptyRoot"
  }
  $docJson = ($docOut | Out-String) | ConvertFrom-Json
  if ($docJson.runtime -ne "atlasfabric-runtime-win32-x64") {
    throw "FAIL [AC-31c]: unexpected runtime $($docJson.runtime)"
  }
  if ($docJson.python.source -ne "runtime:pending-extract") {
    throw "FAIL [AC-31c]: expected runtime:pending-extract, got $($docJson.python.source)"
  }
  Write-Output "PASS: 3 AC-31c doctor read-only on empty root (zero writes)"
  $results["ac31c_doctor_readonly"] = "pass"

  # AC-31a：中文 + 空格路径下的离线运行时准备、重复幂等与隔离导入自检
  # （PowerShell 5.1 非 BOM 脚本在 CP936 下避免源码字面量乱码，用 Unicode 码点构造真实中文+空格路径）
  $cnDirName = ([string][char]0x4E2D + [char]0x6587 + " " + [char]0x8DEF + [char]0x5F84)
  $cnSubName = ("AtlasFabric " + [char]0x6570 + [char]0x636E + [char]0x6839)
  $cnRoot = Join-Path (Join-Path $TempRoot $cnDirName) $cnSubName
  $prep1Out = & $afCmd runtime prepare --root $cnRoot 2>&1
  Assert-ExitZero "runtime prepare #1 (cn+space)" $LASTEXITCODE ($prep1Out | Out-String)
  $prep1 = ($prep1Out | Out-String) | ConvertFrom-Json
  if (-not $prep1.ok -or -not $prep1.extracted) {
    throw "FAIL [AC-31a]: prepare #1 expected extracted=true"
  }
  $prep2Out = & $afCmd runtime prepare --root $cnRoot 2>&1
  Assert-ExitZero "runtime prepare #2 (idempotent)" $LASTEXITCODE ($prep2Out | Out-String)
  $prep2 = ($prep2Out | Out-String) | ConvertFrom-Json
  if (-not $prep2.ok -or $prep2.extracted -or ($prep2.generation_id -ne $prep1.generation_id)) {
    throw "FAIL [AC-31a]: prepare #2 should hit identical cached generation"
  }
  Write-Output ("PASS: 4 AC-31a runtime prepare idempotent on Chinese+space path (gen={0})" -f $prep1.generation_id)

  # 隔离验证（证明使用的是解包出的 python.exe 而非宿主机 PATH Python）
  $ver1Out = & $afCmd runtime verify --root $cnRoot 2>&1
  Assert-ExitZero "runtime verify (cn+space)" $LASTEXITCODE ($ver1Out | Out-String)
  $ver1 = ($ver1Out | Out-String) | ConvertFrom-Json
  if (-not $ver1.ok -or -not $ver1.executable.ToLowerInvariant().StartsWith($cnRoot.ToLowerInvariant())) {
    throw "FAIL [AC-31a]: python executable leaked outside root: $($ver1.executable)"
  }
  if ([string]::IsNullOrWhiteSpace($ver1.sqlite_version) -or [string]::IsNullOrWhiteSpace($ver1.openssl_version) -or [string]::IsNullOrWhiteSpace($ver1.httpx_version)) {
    throw "FAIL [AC-31a]: missing sqlite/ssl/httpx in verify output"
  }
  if ($ver1.console_bytes -le 1000) {
    throw "FAIL [AC-31a]: console index.html too small: $($ver1.console_bytes)"
  }
  Write-Output ("PASS: 5 AC-31a isolated verify (py={0}, sqlite={1}, httpx={2}, gw={3}, console={4}B)" -f `
    $ver1.python_version, $ver1.sqlite_version, $ver1.httpx_version, $ver1.gateway_version, $ver1.console_bytes)
  $results["ac31a_cn_space_verify"] = "pass"

  # AC-31b：并发解包单写者（2 个并行 prepare 指向同一全新根）
  $concRoot = Join-Path $TempRoot "concurrent-root"
  $j1 = Start-Job -ScriptBlock { param($c, $r) & $c runtime prepare --root $r 2>&1; exit $LASTEXITCODE } -ArgumentList $afCmd, $concRoot
  $j2 = Start-Job -ScriptBlock { param($c, $r) & $c runtime prepare --root $r 2>&1; exit $LASTEXITCODE } -ArgumentList $afCmd, $concRoot
  Wait-Job $j1, $j2 | Out-Null
  $o1 = (Receive-Job $j1 | Out-String)
  $o2 = (Receive-Job $j2 | Out-String)
  if ($j1.State -ne "Completed" -or $j2.State -ne "Completed") {
    throw "FAIL [AC-31b]: concurrent prepare failed: j1=$($j1.State) $o1 | j2=$($j2.State) $o2"
  }
  Remove-Job $j1, $j2 -Force
  $tmpLeft = Get-ChildItem -LiteralPath (Join-Path $concRoot "runtime\versions") -Filter ".tmp-*" -ErrorAction SilentlyContinue
  if ($tmpLeft) {
    throw "FAIL [AC-31b]: orphan temp extraction directories left behind"
  }
  $verConc = (& $afCmd runtime verify --root $concRoot 2>&1 | Out-String) | ConvertFrom-Json
  Assert-ExitZero "runtime verify concurrent" $LASTEXITCODE
  if (-not $verConc.ok) {
    throw "FAIL [AC-31b]: concurrent generation failed verify"
  }
  Write-Output "PASS: 6 AC-31b concurrent runtime prepare single-writer + zero orphan temp dirs"
  $results["ac31b_concurrent_prepare"] = "pass"

  # WIN1 门禁：WIN1 阶段 start 必须显式拒绝（exit 2），等 WIN2 开放
  # （PS 5.1 在 ErrorActionPreference=Stop 下对 2>&1 的 stderr 会抛 NativeCommandError，此处局部切换 Continue）
  if ($Stage -eq "WIN1") {
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
      $startOut = (& $afCmd start --root $cnRoot 2>&1 | Out-String)
      $startRc = $LASTEXITCODE
    } finally {
      $ErrorActionPreference = $prevEap
    }
    if ($startRc -ne 2 -or ($startOut -notmatch "windows_lifecycle_not_open_in_win1")) {
      throw "FAIL [WIN1-gate]: expected start exit=2 + windows_lifecycle_not_open_in_win1, got rc=$startRc out=$startOut"
    }
    Write-Output "PASS: 7 WIN1 capability gate (start returns exit 2 with WIN2 notice)"
    $results["win1_start_gate"] = "pass"
  }

  # AC-31b 续：损坏 VERSION 摘要时拒绝准备且原激活代不受破坏
  $pkgDir = Join-Path $prefix "node_modules\@atlaswork\atlasfabric"
  $verFile = Join-Path $pkgDir "vendor\atlasfabric-runtime-win32-x64\VERSION"
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  $verBackup = [System.IO.File]::ReadAllText($verFile, $utf8NoBom)
  $pkgJsonPath = Join-Path $pkgDir "package.json"
  $pkgBackup = [System.IO.File]::ReadAllText($pkgJsonPath, $utf8NoBom)
  try {
    $badVer = ($verBackup | ConvertFrom-Json)
    $badVer.sha256 = ("0" * 64)
    [System.IO.File]::WriteAllText($verFile, ($badVer | ConvertTo-Json), $utf8NoBom)
    $badPkg = ($pkgBackup | ConvertFrom-Json)
    $badPkg.version = "0.1.999-corrupt"
    [System.IO.File]::WriteAllText($pkgJsonPath, ($badPkg | ConvertTo-Json), $utf8NoBom)
    $prevEap2 = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
      $badOut = (& $afCmd runtime prepare --root $cnRoot 2>&1 | Out-String)
      $badRc = $LASTEXITCODE
    } finally {
      $ErrorActionPreference = $prevEap2
    }
    if ($badRc -eq 0) {
      throw "FAIL [AC-31b]: corrupted sha256 prepare unexpectedly succeeded ($badOut)"
    }
  } finally {
    [System.IO.File]::WriteAllText($verFile, $verBackup, $utf8NoBom)
    [System.IO.File]::WriteAllText($pkgJsonPath, $pkgBackup, $utf8NoBom)
  }
  Write-Output "PASS: 8 AC-31b corrupted SHA-256 rejected without overwriting existing active generation"
  $results["ac31b_corrupt_sha_rejected"] = "pass"

  # AC-31c 续：移走测试 prefix 中除 CLI 外的非 CLI 资产（vendor/、console/）后，已激活代仍独立完整通过自检
  Remove-Item -LiteralPath (Join-Path $pkgDir "vendor") -Recurse -Force
  Remove-Item -LiteralPath (Join-Path $pkgDir "console") -Recurse -Force
  $verDetachedOut = & $afCmd runtime verify --root $cnRoot 2>&1
  Assert-ExitZero "AC-31c verify after removing prefix vendor/console" $LASTEXITCODE ($verDetachedOut | Out-String)
  $verDetached = ($verDetachedOut | Out-String) | ConvertFrom-Json
  if (-not $verDetached.ok) {
    throw "FAIL [AC-31c]: detached generation verification failed"
  }
  Write-Output "PASS: 9 AC-31c active generation self-contained after removing prefix vendor/ and console/"
  $results["ac31c_self_contained"] = "pass"

  $summary = [ordered]@{
    ok = $true
    stage = $Stage
    os = $os.Caption
    build = $os.BuildNumber
    arch = $os.OSArchitecture
    node = $nodeVer
    npm = $npmVer
    tarball_sha256 = $actualSha
    scenarios = $results
    cleaned = $createdTemp
  }
  Write-Output ("SUMMARY_JSON=" + ($summary | ConvertTo-Json -Compress))
} finally {
  if ($createdTemp -and (Test-Path -LiteralPath $TempRoot)) {
    Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
  }
}

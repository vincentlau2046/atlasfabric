# Phase 7 Windows 10/11 x64 原生验收脚本（release-plan.md 约定参数）
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance\product-windows.ps1 `
#     -Tarball C:\path\atlaswork-atlasfabric-0.1.82.tgz `
#     -ExpectedSha256 <64hex> `
#     -Stage WIN2 `
#     [-TempRoot C:\temp\af-win-e2e]
param(
  [Parameter(Mandatory = $true)][string]$Tarball,
  [Parameter(Mandatory = $true)][string]$ExpectedSha256,
  [ValidateSet("WIN1", "WIN2", "WIN3", "WIN4", "WIN5")][string]$Stage = "WIN1",
  [string]$TempRoot = "",
  [string]$PrevTarball = "",
  [string]$PrevExpectedSha256 = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Assert-ExitZero([string]$Step, [int]$Code, [string]$Detail = "") {
  if ($Code -ne 0) {
    throw "FAIL [$Step]: exit=$Code $Detail"
  }
}

function Invoke-NativeCapture([scriptblock]$Block) {
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    $out = (& $Block 2>&1 | Out-String)
    $rc = $LASTEXITCODE
    return [pscustomobject]@{ Code = $rc; Output = $out }
  } finally {
    $ErrorActionPreference = $prev
  }
}

function Invoke-NativeStdout([scriptblock]$Block) {
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    $out = (& $Block 2>$null | Out-String)
    $rc = $LASTEXITCODE
    return [pscustomobject]@{ Code = $rc; Output = $out }
  } finally {
    $ErrorActionPreference = $prev
  }
}

function Get-FreeTcpPort {
  $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
  $listener.Start()
  $p = $listener.LocalEndpoint.Port
  $listener.Stop()
  return $p
}

function Test-TcpPortListening([int]$Port) {
  try {
    $c = New-Object System.Net.Sockets.TcpClient
    $ar = $c.BeginConnect("127.0.0.1", $Port, $null, $null)
    $ok = $ar.AsyncWaitHandle.WaitOne(300, $false)
    if ($ok -and $c.Connected) {
      $c.EndConnect($ar)
      $c.Close()
      return $true
    }
    $c.Close()
    return $false
  } catch {
    return $false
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
$stubProc = $null
$sentinelProc = $null
$startedRoots = New-Object System.Collections.ArrayList
$registeredAutostartRoots = New-Object System.Collections.ArrayList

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

  if ($Stage -eq "WIN1") {
    $resGate = Invoke-NativeCapture { & $afCmd start --root $cnRoot }
    if ($resGate.Code -ne 2 -or ($resGate.Output -notmatch "windows_lifecycle_not_open_in_win1")) {
      throw "FAIL [WIN1-gate]: expected start exit=2 + windows_lifecycle_not_open_in_win1, got rc=$($resGate.Code) out=$($resGate.Output)"
    }
    Write-Output "PASS: 7 WIN1 capability gate (start returns exit 2 with WIN2 notice)"
    $results["win1_start_gate"] = "pass"
  }

  # ================= WIN2+ 实机验收（AC-32a–d） =================
  if ($Stage -in @("WIN2", "WIN3", "WIN4", "WIN5")) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $port1 = Get-FreeTcpPort
    $stubPort = Get-FreeTcpPort
    [void]$startedRoots.Add($cnRoot)

    # 启动本地合成模型桩（纯离线，含快速模型与慢速排空模型）
    $stubPyScript = Join-Path $TempRoot "stub_upstream.py"
    $slowEnteredFile = Join-Path $TempRoot "slow_entered.flag"
    $stubCode = @'
import json, pathlib, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port = int(sys.argv[1])
slow_flag = pathlib.Path(sys.argv[2])

class H(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        model = body.get("model", "")
        if model == "slow-drain-model":
            slow_flag.write_text("in-flight", encoding="utf-8")
            time.sleep(3.5)
        resp = json.dumps({
            "id": "chatcmpl-win2-stub",
            "object": "chat.completion",
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "win2-stub-ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

srv = ThreadingHTTPServer(("127.0.0.1", port), H)
srv.serve_forever()
'@
    [System.IO.File]::WriteAllText($stubPyScript, $stubCode, $utf8NoBom)
    $stubProc = Start-Process -FilePath $prep1.python_path -ArgumentList @("-I", $stubPyScript, "$stubPort", "$slowEnteredFile") -WindowStyle Hidden -PassThru
    $stubReady = $false
    for ($i = 0; $i -lt 30; $i++) {
      if (Test-TcpPortListening $stubPort) { $stubReady = $true; break }
      Start-Sleep -Milliseconds 150
    }
    if (-not $stubReady) { throw "FAIL [WIN2-setup]: synthetic stub upstream failed to start on $stubPort" }

    # AC-32c ①：start → status → 合成上游推理
    $st1Res = Invoke-NativeCapture { & $afCmd start --root $cnRoot --port $port1 }
    Assert-ExitZero "WIN2 start" $st1Res.Code $st1Res.Output
    $st1 = $st1Res.Output | ConvertFrom-Json
    if ($st1.pid -le 0 -or [string]::IsNullOrWhiteSpace([string]$st1.creation_time) -or $st1.control_pipe -ne "reachable") {
      throw "FAIL [AC-32c]: invalid start payload: $($st1Res.Output)"
    }
    if ($st1.tray -ne $false) {
      throw "FAIL [AC-32c]: WIN2/WIN3 must report tray=false"
    }
    if ($Stage -eq "WIN2" -and $st1.supervisor -ne $false) {
      throw "FAIL [AC-32c]: WIN2 must report supervisor=false"
    }
    if ($Stage -in @("WIN3", "WIN4", "WIN5") -and $st1.supervisor -ne $true) {
      throw "FAIL [AC-33]: WIN3+ must report supervisor=true"
    }
    Write-Output ("PASS: 7a AC-32c start (pid={0}, ct={1}, port={2}, ver={3}, pipe=reachable)" -f `
      $st1.pid, $st1.creation_time, $st1.port, $st1.version)

    $stat1Res = Invoke-NativeCapture { & $afCmd status --root $cnRoot }
    Assert-ExitZero "WIN2 status" $stat1Res.Code $stat1Res.Output
    $stat1 = $stat1Res.Output | ConvertFrom-Json
    if ($stat1.state -ne "running" -or $stat1.pid -ne $st1.pid -or $stat1.creation_time -ne $st1.creation_time) {
      throw "FAIL [AC-32c]: status mismatch: $($stat1Res.Output)"
    }
    if ($stat1.capabilities.engine_domain -ne $false) {
      throw "FAIL [AC-32c]: local engine capability must be false on Windows"
    }

    # 配置合成模型上游 + 密钥并完成一次真实推理转发
    $baseUrl = "http://127.0.0.1:$port1"
    $profPayload = @{
      expected_revision = 0
      profiles = @{
        "stub-win2" = @{
          kind = "cloud"
          models = @("win2-demo-model", "slow-drain-model")
          credential_ref = $null
          ingress = @{ openai = $true; anthropic = $false }
          enabled = $true
          source = "user"
          note = "synthetic win2 stub"
        }
      }
    } | ConvertTo-Json -Depth 6
    Invoke-RestMethod -Uri "$baseUrl/admin/profiles" -Method Put -ContentType "application/json" -Body $profPayload | Out-Null
    $bindPayload = @{
      expected_revision = 0
      bindings = @{
        "stub-win2" = @{
          openai_base_url = "http://127.0.0.1:$stubPort/v1"
          host_scope = "this-host"
        }
      }
    } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Uri "$baseUrl/admin/bindings" -Method Put -ContentType "application/json" -Body $bindPayload | Out-Null
    $keyPayload = @{
      expected_revision = 0
      keys = @(
        @{
          id = "win2-test-key"
          name = "win2-test"
          key = "sk-af-win2-synthetic-test-key-0001"
          enabled = $true
        }
      )
    } | ConvertTo-Json -Depth 5
    Invoke-RestMethod -Uri "$baseUrl/admin/keys" -Method Put -ContentType "application/json" -Body $keyPayload | Out-Null

    $chatReq = @{
      model = "win2-demo-model"
      messages = @(@{ role = "user"; content = "hello" })
    } | ConvertTo-Json -Depth 5
    $chatResp = Invoke-RestMethod -Uri "$baseUrl/v1/chat/completions" -Method Post `
      -Headers @{ Authorization = "Bearer sk-af-win2-synthetic-test-key-0001" } `
      -ContentType "application/json" -Body $chatReq
    if ($chatResp.choices[0].message.content -ne "win2-stub-ok") {
      throw "FAIL [AC-32c]: stub inference reply mismatch: $($chatResp | ConvertTo-Json -Compress)"
    }
    Write-Output "PASS: 7b AC-32c status + synthetic upstream inference roundtrip (reply=win2-stub-ok)"
    $results["ac32c_start_status_infer"] = "pass"

    # AC-32b ①：ACL 加固核验（doctor + icacls 零 Users/Everyone + 不安全既有根诊断）
    $docRunRes = Invoke-NativeCapture { & $afCmd doctor --root $cnRoot --port $port1 }
    Assert-ExitZero "WIN2 doctor running" $docRunRes.Code $docRunRes.Output
    $docRun = $docRunRes.Output | ConvertFrom-Json
    $expectedCap = if ($Stage -eq "WIN2") { "win2_manual_lifecycle" } elseif ($Stage -eq "WIN3") { "win3_go_supervisor" } elseif ($Stage -eq "WIN4") { "win4_autostart_tray_proxy" } else { "win" }
    if (($docRun.windows_capability -notlike "$expectedCap*") -or (-not $docRun.root_acl.secure)) {
      throw "FAIL [AC-32b]: doctor ACL or capability check failed: $($docRunRes.Output)"
    }
    if (-not $docRun.control_pipe.reachable) {
      throw "FAIL [AC-32b]: doctor control_pipe not reachable"
    }
    foreach ($secPath in @(
      (Join-Path $cnRoot "secrets"),
      (Join-Path $cnRoot "control.token"),
      (Join-Path $cnRoot "gateway.lock"),
      (Join-Path $cnRoot "launcher.json")
    )) {
      $icOut = (& icacls $secPath 2>&1 | Out-String)
      if ($icOut -match "BUILTIN\\Users|Everyone|\\Users:|Authenticated Users") {
        throw "FAIL [AC-32b]: broad ACL leaked on $secPath : $icOut"
      }
    }
    # 故意构造含宽权限 Everyone 的既有根目录，确认 doctor 只读报错并输出修复指引
    $looseRoot = Join-Path $TempRoot "loose-acl-root"
    New-Item -ItemType Directory -Path (Join-Path $looseRoot "secrets") -Force | Out-Null
    & icacls (Join-Path $looseRoot "secrets") /grant "*S-1-1-0:(OI)(CI)R" | Out-Null
    $auditBootstrap = "import sys; gw=sys.argv.pop(1); sys.path.insert(0, gw); from atlasfabric_gateway.win_platform import cmd_win_ctl; sys.exit(cmd_win_ctl(sys.argv[1:]))"
    $auditLoose = (& $prep1.python_path -I -X utf8 -c $auditBootstrap $prep1.gateway_dir audit-acl $looseRoot | Out-String) | ConvertFrom-Json
    if ($auditLoose.secure -or $auditLoose.issues.Count -lt 1 -or $auditLoose.remediation.Count -lt 1) {
      throw "FAIL [AC-32b]: audit_root_acl failed to flag Everyone ACE on $looseRoot"
    }
    Write-Output "PASS: 7c AC-32b ACL hardening verified (zero Users/Everyone) + insecure existing root remediation reported"
    $results["ac32b_acl_hardening"] = "pass"

    # AC-32b ②：受保护命名管道安全测试（超长帧 > 64 KiB、伪造令牌、错误实例、重放/错误挑战）
    function Invoke-WinCtlPipe([hashtable]$Payload) {
      $jsonIn = $Payload | ConvertTo-Json -Compress -Depth 5
      $prevE = $ErrorActionPreference
      $ErrorActionPreference = "Continue"
      try {
        $out = ($jsonIn | & $prep1.python_path -I -X utf8 -c $auditBootstrap $prep1.gateway_dir pipe-call 2>&1 | Out-String)
        return [pscustomobject]@{ Code = $LASTEXITCODE; Json = ($out | ConvertFrom-Json) }
      } finally {
        $ErrorActionPreference = $prevE
      }
    }
    $rOversize = Invoke-WinCtlPipe @{ root = $cnRoot; action = "status"; override_frame_len = 70000 }
    if ($rOversize.Json.ok -or $rOversize.Json.error -ne "frame_too_large") {
      throw "FAIL [AC-32b]: oversize frame not rejected: $($rOversize.Json | ConvertTo-Json -Compress)"
    }
    $rForgedTok = Invoke-WinCtlPipe @{ root = $cnRoot; action = "shutdown"; control_token = "forged-bad-token" }
    if ($rForgedTok.Json.ok -or $rForgedTok.Json.error -ne "auth_failed") {
      throw "FAIL [AC-32b]: forged control token not rejected: $($rForgedTok.Json | ConvertTo-Json -Compress)"
    }
    $rWrongInst = Invoke-WinCtlPipe @{ root = $cnRoot; action = "shutdown"; target_instance = "wrong-instance-id" }
    if ($rWrongInst.Json.ok -or $rWrongInst.Json.error -ne "instance_mismatch") {
      throw "FAIL [AC-32b]: wrong instance_id not rejected: $($rWrongInst.Json | ConvertTo-Json -Compress)"
    }
    $rBadChall = Invoke-WinCtlPipe @{ root = $cnRoot; action = "shutdown"; override_challenge = "00112233445566778899aabbccddeeff" }
    if ($rBadChall.Json.ok -or ($rBadChall.Json.error -notin @("challenge_mismatch", "replay_detected"))) {
      throw "FAIL [AC-32b]: replayed/mismatched challenge not rejected: $($rBadChall.Json | ConvertTo-Json -Compress)"
    }
    $statAfterAttack = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($statAfterAttack.state -ne "running" -or $statAfterAttack.pid -ne $st1.pid -or $statAfterAttack.creation_time -ne $st1.creation_time) {
      throw "FAIL [AC-32b]: gateway state changed after rejected pipe requests"
    }
    Write-Output "PASS: 7d AC-32b Named Pipe rejected oversize(>64KiB)/forged-token/wrong-instance/replay with zero state change"
    $results["ac32b_pipe_security"] = "pass"

    # AC-32a ①：同根双启（exit 4）+ 异根同端口（exit 3，验证 SO_EXCLUSIVEADDRUSE）
    $dupRes = Invoke-NativeCapture { & $afCmd start --root $cnRoot --port $port1 }
    if ($dupRes.Code -ne 4) {
      throw "FAIL [AC-32a]: double-start same root expected exit=4, got $($dupRes.Code) $($dupRes.Output)"
    }
    $otherRoot = Join-Path $TempRoot "other-port-conflict-root"
    [void]$startedRoots.Add($otherRoot)
    $portConfRes = Invoke-NativeCapture { & $afCmd start --root $otherRoot --port $port1 }
    if ($portConfRes.Code -ne 3) {
      throw "FAIL [AC-32a]: other root same port expected exit=3, got $($portConfRes.Code) $($portConfRes.Output)"
    }
    $statStillOk = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($statStillOk.state -ne "running" -or $statStillOk.pid -ne $st1.pid) {
      throw "FAIL [AC-32a]: original instance degraded after conflict tests"
    }
    Write-Output "PASS: 7e AC-32a same-root double-start(exit 4) & other-root port-conflict(exit 3); original healthy"
    $results["ac32a_exclusivity_port_conflict"] = "pass"

    # AC-32c ②：restart（验证换代新 PID/创建时间、同端口健康）
    $rstRes = Invoke-NativeCapture { & $afCmd restart --root $cnRoot }
    Assert-ExitZero "WIN2 restart" $rstRes.Code $rstRes.Output
    $rst = $rstRes.Output | ConvertFrom-Json
    if (-not $rst.restarted -or $rst.previous_pid -ne $st1.pid -or $rst.port -ne $port1) {
      throw "FAIL [AC-32c]: restart payload unexpected: $($rstRes.Output)"
    }
    if ($rst.pid -eq $st1.pid -and $rst.creation_time -eq $st1.creation_time) {
      throw "FAIL [AC-32c]: restart did not spawn a fresh instance"
    }
    Write-Output ("PASS: 7f AC-32c restart (prev_pid={0} -> new_pid={1}, new_ct={2}, port={3})" -f `
      $st1.pid, $rst.pid, $rst.creation_time, $rst.port)
    $results["ac32c_restart"] = "pass"

    # AC-32d：restart 停止阶段因真实在途请求故意超时 → 启动次数不增加、原进程身份保留
    if (Test-Path -LiteralPath $slowEnteredFile) { Remove-Item -LiteralPath $slowEnteredFile -Force }
    $slowClientPy = Join-Path $TempRoot "slow_client.py"
    $slowClientCode = @'
import sys, urllib.request
req = urllib.request.Request(
    sys.argv[1] + "/v1/chat/completions",
    data=b'{"model":"slow-drain-model","messages":[{"role":"user","content":"wait"}]}',
    headers={"Content-Type": "application/json", "Authorization": "Bearer sk-af-win2-synthetic-test-key-0001"},
    method="POST",
)
with urllib.request.urlopen(req, timeout=15) as r:
    print(r.status)
'@
    [System.IO.File]::WriteAllText($slowClientPy, $slowClientCode, $utf8NoBom)
    $slowProc = Start-Process -FilePath $prep1.python_path -ArgumentList @("-I", $slowClientPy, "$baseUrl") -WindowStyle Hidden -PassThru
    $entered = $false
    for ($i = 0; $i -lt 50; $i++) {
      if (Test-Path -LiteralPath $slowEnteredFile) { $entered = $true; break }
      Start-Sleep -Milliseconds 100
    }
    if (-not $entered) { throw "FAIL [AC-32d]: slow in-flight request never reached stub upstream" }
    $rstTimeoutRes = Invoke-NativeCapture { & $afCmd restart --root $cnRoot --stop-timeout-ms 700 }
    if ($rstTimeoutRes.Code -eq 0 -or ($rstTimeoutRes.Output -notmatch "stop_timeout")) {
      $slowProc.WaitForExit(10000) | Out-Null
      throw "FAIL [AC-32d]: expected restart stop_timeout, got rc=$($rstTimeoutRes.Code) out=$($rstTimeoutRes.Output)"
    }
    $slowProc.WaitForExit(10000) | Out-Null
    $statPreserved = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($statPreserved.pid -ne $rst.pid -or $statPreserved.creation_time -ne $rst.creation_time) {
      throw "FAIL [AC-32d]: original process identity lost after restart timeout"
    }
    Write-Output ("PASS: 7g AC-32d restart stop_timeout preserved original identity (pid={0}, ct={1}, slow_exit={2})" -f `
      $rst.pid, $rst.creation_time, $slowProc.ExitCode)
    $results["ac32d_restart_timeout_preserves"] = "pass"

    # AC-32c ③：stop + 端口释放 + 锁清理 + 零残留进程
    $stopRes = Invoke-NativeCapture { & $afCmd stop --root $cnRoot }
    Assert-ExitZero "WIN2 stop" $stopRes.Code $stopRes.Output
    $stopJson = $stopRes.Output | ConvertFrom-Json
    if (-not $stopJson.stopped -or (-not $stopJson.lock_cleared)) {
      throw "FAIL [AC-32c]: stop did not clear lock: $($stopRes.Output)"
    }
    $statStopped = (& $afCmd status --root $cnRoot 2>&1 | Out-String).Trim()
    if ($statStopped -ne "stopped") {
      throw "FAIL [AC-32c]: expected stopped after stop, got $statStopped"
    }
    if (Test-TcpPortListening $port1) {
      throw "FAIL [AC-32c]: port $port1 still listening after stop"
    }
    if ((Test-Path -LiteralPath (Join-Path $cnRoot "gateway.lock")) -or (Test-Path -LiteralPath (Join-Path $cnRoot "control.token"))) {
      throw "FAIL [AC-32c]: gateway.lock or control.token remained after stop"
    }
    if (Get-Process -Id $rst.pid -ErrorAction SilentlyContinue) {
      throw "FAIL [AC-32c]: gateway process $($rst.pid) still alive after stop"
    }
    Write-Output "PASS: 7h AC-32c stop verified (port released, lock & token cleared, zero leftover process)"
    $results["ac32c_stop_clean"] = "pass"

    # AC-32a ②：哨兵进程防护（陈旧 PID 指向无害哨兵、创建时间不符、伪造锁 → 哨兵始终存活）
    $sentinelProc = Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile", "-Command", "Start-Sleep -Seconds 60") -WindowStyle Hidden -PassThru
    $sentRoot = Join-Path $TempRoot "sentinel-root"
    & $afCmd runtime prepare --root $sentRoot | Out-Null
    Assert-ExitZero "prepare sentinel root" $LASTEXITCODE
    $sidInfo = (& $prep1.python_path -I -X utf8 -c $auditBootstrap $prep1.gateway_dir current-sid | Out-String) | ConvertFrom-Json
    $fakeLockWrongCt = @{
      pid = $sentinelProc.Id
      creation_time = "111111111"
      sid = $sidInfo.sid
      exe_path = $prep1.python_path
      instance_id = "fake-inst-1"
      token = "fake-tok-1"
      port = (Get-FreeTcpPort)
    } | ConvertTo-Json
    [System.IO.File]::WriteAllText((Join-Path $sentRoot "gateway.lock"), $fakeLockWrongCt, $utf8NoBom)
    [System.IO.File]::WriteAllText((Join-Path $sentRoot "launcher.json"), $fakeLockWrongCt, $utf8NoBom)

    $sStop1 = Invoke-NativeCapture { & $afCmd stop --root $sentRoot }
    if ($sStop1.Code -eq 0 -or ($sStop1.Output -notmatch "identity_mismatch")) {
      throw "FAIL [AC-32a-sentinel]: wrong creation_time stop must fail identity_mismatch, got rc=$($sStop1.Code) out=$($sStop1.Output)"
    }
    if ($sentinelProc.HasExited) { throw "FAIL [AC-32a-sentinel]: sentinel process killed on wrong creation_time!" }

    # 伪造锁（launcher.json token 不符）——WIN3+ 下先清理 supervisor 状态后直测 WIN2 路径
    $fakeLauncherBadTok = @{
      pid = $sentinelProc.Id; creation_time = "111111111"; sid = $sidInfo.sid;
      exe_path = $prep1.python_path; token = "different-token"; port = 9999
    } | ConvertTo-Json
    [System.IO.File]::WriteAllText((Join-Path $sentRoot "launcher.json"), $fakeLauncherBadTok, $utf8NoBom)
    $sStop2 = Invoke-NativeCapture { & $afCmd stop --root $sentRoot }
    if ($sStop2.Code -eq 0 -or ($sStop2.Output -notmatch "ownership_unverified")) {
      throw "FAIL [AC-32a-sentinel]: forged lock stop must fail ownership_unverified, got rc=$($sStop2.Code) out=$($sStop2.Output)"
    }
    if ($sentinelProc.HasExited) { throw "FAIL [AC-32a-sentinel]: sentinel process killed on forged lock!" }

    # 缺身份字段的伪造锁上尝试 start → 拒绝接管（exit 4），哨兵存活
    [System.IO.File]::WriteAllText((Join-Path $sentRoot "gateway.lock"), (@{ pid = $sentinelProc.Id; token = "forged-no-id"; port = 9999 } | ConvertTo-Json), $utf8NoBom)
    $sStart = Invoke-NativeCapture { & $afCmd start --root $sentRoot --port (Get-FreeTcpPort) }
    if ($sStart.Code -ne 4) {
      throw "FAIL [AC-32a-sentinel]: start on forged lock without identity expected exit=4, got rc=$($sStart.Code) out=$($sStart.Output)"
    }
    if ($sentinelProc.HasExited) { throw "FAIL [AC-32a-sentinel]: sentinel process killed on start!" }

    # tray 在 WIN2/WIN3 报告能力不可用且不炸
    if ($Stage -in @("WIN2", "WIN3")) {
      $trayRes = Invoke-NativeCapture { & $afCmd tray --root $cnRoot }
      Assert-ExitZero "WIN2/3 tray degrade" $trayRes.Code $trayRes.Output
      $trayJson = $trayRes.Output | ConvertFrom-Json
      if ($trayJson.available -ne $false) {
        throw "FAIL [WIN2/3-tray]: expected available=false, got $($trayRes.Output)"
      }
    }
    Write-Output ("PASS: 7i AC-32a sentinel survival (pid={0} alive through wrong-ct/forged-lock/start) + tray capability notice" -f $sentinelProc.Id)
    $results["ac32a_sentinel_survival"] = "pass"
  }

  # ================= WIN3+ 实机验收（AC-33a–d Go Native Supervisor） =================
  if ($Stage -in @("WIN3", "WIN4", "WIN5")) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $supExeCn = Join-Path $cnRoot "supervisor\af-supervisor.exe"

    # AC-33a ①：关闭发起终端后网关仍存活 + supervisor status/logs 脱敏
    $termPort = Get-FreeTcpPort
    $termCmdText = "& `"$afCmd`" start --root `"$cnRoot`" --port $termPort | Out-Null; exit `$LASTEXITCODE"
    $termEnc = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($termCmdText))
    $termProc = Start-Process -FilePath "powershell.exe" `
      -ArgumentList @("-NoProfile", "-EncodedCommand", $termEnc) `
      -WindowStyle Hidden -PassThru
    $termProc.WaitForExit(35000) | Out-Null
    Assert-ExitZero "WIN3 terminal-child start" $termProc.ExitCode
    Start-Sleep -Milliseconds 600
    $hz = Invoke-RestMethod -Uri "http://127.0.0.1:$termPort/healthz" -TimeoutSec 5
    if (-not $hz.ok) { throw "FAIL [AC-33a]: gateway did not survive terminal exit" }
    $supSt = (& $afCmd supervisor status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if (-not $supSt.running -or $supSt.state -ne "running" -or $supSt.protocol_version -ne 1 -or (-not $supSt.capabilities.maintenance)) {
      throw "FAIL [AC-33a]: unexpected supervisor status: $($supSt | ConvertTo-Json -Compress)"
    }
    $supLogsRaw = (& $afCmd supervisor logs --root $cnRoot --lines 50 2>&1 | Out-String)
    $supTokJson = ([System.IO.File]::ReadAllText((Join-Path $cnRoot "state\supervisor.token"), $utf8NoBom)) | ConvertFrom-Json
    if ($supLogsRaw.Contains($supTokJson.control_token)) {
      throw "FAIL [AC-33c]: supervisor control_token leaked into logs!"
    }
    Write-Output ("PASS: 10a AC-33a terminal-close survival + supervisor status/logs zero-secret (sup_pid={0}, gw_pid={1})" -f $supSt.supervisor_pid, $supSt.child_pid)
    $results["ac33a_terminal_survival"] = "pass"

    # AC-33c ①：超长帧 > 64 KiB 拦截 + request_id 幂等 + 维护期断服 0 普通恢复 + reset 禁清维护
    $overRes = Invoke-NativeCapture { & $supExeCn ctl --root $cnRoot --action status --override-frame-len 70000 }
    if ($overRes.Code -eq 0 -or ($overRes.Output -notmatch "frame_too_large")) {
      throw "FAIL [AC-33c]: supervisor oversize frame not rejected: $($overRes.Output)"
    }
    $maintParams = '{\"job_id\":\"0123456789abcdef\"}'
    $m1 = (& $supExeCn ctl --root $cnRoot --action enter_maintenance --request-id "idem-maint-01" --params $maintParams 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "enter_maintenance #1" $LASTEXITCODE
    $m2 = (& $supExeCn ctl --root $cnRoot --action enter_maintenance --request-id "idem-maint-01" --params $maintParams 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "enter_maintenance #2 (idempotent)" $LASTEXITCODE
    if (-not $m2.replayed) { throw "FAIL [AC-33c]: duplicate request_id did not return replayed=true" }

    $genBeforeMaintCrash = $supSt.launch_generation
    $gwPidBeforeMaint = $supSt.child_pid
    Stop-Process -Id $gwPidBeforeMaint -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    $supDuringMaint = (& $afCmd supervisor status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($supDuringMaint.state -ne "maintenance" -or $supDuringMaint.launch_generation -ne $genBeforeMaintCrash) {
      throw "FAIL [AC-33c]: maintenance allowed unexpected auto-restart: $($supDuringMaint | ConvertTo-Json -Compress)"
    }
    $rstInMaint = Invoke-NativeCapture { & $afCmd supervisor reset --root $cnRoot }
    if ($rstInMaint.Code -eq 0) { throw "FAIL [AC-33c]: reset must be forbidden during maintenance" }
    $exitM = (& $supExeCn ctl --root $cnRoot --action exit_maintenance --request-id "exit-maint-01" --params $maintParams --timeout-ms 35000 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "exit_maintenance" $LASTEXITCODE
    if (-not $exitM.ok -or $exitM.data.state -ne "running" -or $exitM.data.launch_generation -le $genBeforeMaintCrash) {
      throw "FAIL [AC-33c]: exit_maintenance failed to reconcile desired=running: $($exitM | ConvertTo-Json -Compress)"
    }
    Write-Output "PASS: 10b AC-33c oversize(>64KiB) + request_id idempotency + maintenance zero-auto-restart + reset guard"
    $results["ac33c_idempotency_maintenance"] = "pass"

    # 停净 cnRoot 网关并关闭 cnRoot 宿主，继续隔离测试退避与 Job 清理
    & $afCmd stop --root $cnRoot | Out-Null
    Assert-ExitZero "WIN3 stop cnRoot" $LASTEXITCODE
    & $supExeCn ctl --root $cnRoot --action shutdown --request-id "shut-cn-01" | Out-Null
    Start-Sleep -Milliseconds 400

    # AC-33a ② + AC-33b：连续崩溃 6 次进入 failed + 重启宿主不丢 failed + reset 后显式 start + 退避期 stop 零重启
    $crashRoot = Join-Path $TempRoot "win3-crash-root"
    [void]$startedRoots.Add($crashRoot)
    & $afCmd runtime prepare --root $crashRoot | Out-Null
    Assert-ExitZero "prepare crashRoot" $LASTEXITCODE
    New-Item -ItemType Directory -Path (Join-Path $crashRoot "supervisor") -Force | Out-Null
    $crashSupExe = Join-Path $crashRoot "supervisor\af-supervisor.exe"
    Copy-Item -LiteralPath $supExeCn -Destination $crashSupExe -Force
    $crashPort = Get-FreeTcpPort
    $crashSupProc = Start-Process -FilePath $crashSupExe `
      -ArgumentList @("run", "--root", $crashRoot, "--port", "$crashPort", "--backoff-unit-ms", "200", "--health-interval-ms", "500") `
      -WindowStyle Hidden -PassThru
    $hsOk = $false
    for ($i = 0; $i -lt 30; $i++) {
      $h = Invoke-NativeCapture { & $crashSupExe ctl --root $crashRoot --action handshake --timeout-ms 1500 }
      if ($h.Code -eq 0) { $hsOk = $true; break }
      Start-Sleep -Milliseconds 150
    }
    if (-not $hsOk) { throw "FAIL [AC-33a]: crash test supervisor failed handshake" }
    & $crashSupExe ctl --root $crashRoot --action start --request-id "crash-start-0" --params ("{\`"port\`":$crashPort}") --timeout-ms 35000 | Out-Null
    Assert-ExitZero "crashRoot initial start" $LASTEXITCODE

    for ($c = 1; $c -le 6; $c++) {
      $curPid = 0
      for ($w = 0; $w -lt 80; $w++) {
        $stObj = (& $crashSupExe ctl --root $crashRoot --action status 2>&1 | Out-String) | ConvertFrom-Json
        if ($stObj.ok -and $stObj.data.child_pid -gt 0 -and $stObj.data.state -in @("running", "starting")) {
          $curPid = $stObj.data.child_pid
          break
        }
        Start-Sleep -Milliseconds 200
      }
      if ($curPid -le 0) { throw "FAIL [AC-33a]: child did not come back before crash #$c" }
      Stop-Process -Id $curPid -Force -ErrorAction SilentlyContinue
      Start-Sleep -Milliseconds 300
    }
    $failedState = $null
    for ($w = 0; $w -lt 30; $w++) {
      $stObj = (& $crashSupExe ctl --root $crashRoot --action status 2>&1 | Out-String) | ConvertFrom-Json
      if ($stObj.ok -and $stObj.data.state -eq "failed") { $failedState = $stObj.data; break }
      Start-Sleep -Milliseconds 200
    }
    if (-not $failedState) { throw "FAIL [AC-33a]: 6th crash did not enter failed state" }

    # 重启宿主进程不得清除 failed 窗口（AC-33a）
    & $crashSupExe ctl --root $crashRoot --action shutdown --request-id "shut-crash-1" | Out-Null
    $crashSupProc.WaitForExit(5000) | Out-Null
    $crashSupProc2 = Start-Process -FilePath $crashSupExe `
      -ArgumentList @("run", "--root", $crashRoot, "--port", "$crashPort", "--backoff-unit-ms", "1500") `
      -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 30; $i++) {
      $h = Invoke-NativeCapture { & $crashSupExe ctl --root $crashRoot --action handshake --timeout-ms 1500 }
      if ($h.Code -eq 0) { break }
      Start-Sleep -Milliseconds 150
    }
    $stAfterSupRestart = (& $afCmd supervisor status --root $crashRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($stAfterSupRestart.state -ne "failed") {
      throw "FAIL [AC-33a]: restarting supervisor cleared failed state: $($stAfterSupRestart | ConvertTo-Json -Compress)"
    }
    $blockedStart = Invoke-NativeCapture { & $afCmd start --root $crashRoot --port $crashPort }
    if ($blockedStart.Code -eq 0) { throw "FAIL [AC-33a]: start must be rejected while in failed state" }

    # reset 后显式 start 成功，随后崩溃进入退避并在退避期内 stop → 推进时间后拉起次数为 0（AC-33b）
    & $afCmd supervisor reset --root $crashRoot | Out-Null
    Assert-ExitZero "supervisor reset" $LASTEXITCODE
    $restartedAfterReset = (& $afCmd start --root $crashRoot --port $crashPort 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "start after reset" $LASTEXITCODE
    $genBeforeBackoffStop = $restartedAfterReset.launch_generation
    Stop-Process -Id $restartedAfterReset.pid -Force -ErrorAction SilentlyContinue
    for ($w = 0; $w -lt 25; $w++) {
      $stB = (& $afCmd supervisor status --root $crashRoot 2>&1 | Out-String) | ConvertFrom-Json
      if ($stB.state -eq "backoff") { break }
      Start-Sleep -Milliseconds 100
    }
    & $afCmd stop --root $crashRoot | Out-Null
    Assert-ExitZero "stop during backoff" $LASTEXITCODE
    Start-Sleep -Seconds 3
    $stAfterBackoffStop = (& $afCmd supervisor status --root $crashRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($stAfterBackoffStop.state -ne "stopped" -or $stAfterBackoffStop.launch_generation -ne $genBeforeBackoffStop -or $stAfterBackoffStop.child_pid -gt 0) {
      throw "FAIL [AC-33b]: gateway restarted after stop during backoff: $($stAfterBackoffStop | ConvertTo-Json -Compress)"
    }
    & $crashSupExe ctl --root $crashRoot --action shutdown --request-id "shut-crash-2" | Out-Null
    $crashSupProc2.WaitForExit(5000) | Out-Null
    Write-Output "PASS: 10c AC-33a/b 6-crash backoff->failed + survives supervisor restart + reset->start + stop-during-backoff zero restarts"
    $results["ac33ab_backoff_failed_reset_stop"] = "pass"

    # AC-33c ②：强杀宿主进程后 Win32 Job Object 自动回收子网关进程 + 重启对账恢复
    $jobRoot = Join-Path $TempRoot "win3-job-root"
    [void]$startedRoots.Add($jobRoot)
    & $afCmd runtime prepare --root $jobRoot | Out-Null
    $jobPort = Get-FreeTcpPort
    $jSt = (& $afCmd start --root $jobRoot --port $jobPort 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "jobRoot start" $LASTEXITCODE
    Stop-Process -Id $jSt.supervisor_pid -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    if (Get-Process -Id $jSt.pid -ErrorAction SilentlyContinue) {
      throw "FAIL [AC-33c]: child gateway pid=$($jSt.pid) survived supervisor kill (Job Object KILL_ON_JOB_CLOSE failed)!"
    }
    if (Test-TcpPortListening $jobPort) {
      throw "FAIL [AC-33c]: port $jobPort still listening after supervisor kill"
    }
    $jSt2 = (& $afCmd start --root $jobRoot --port $jobPort 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "jobRoot reconcile restart" $LASTEXITCODE
    & $afCmd stop --root $jobRoot | Out-Null
    & (Join-Path $jobRoot "supervisor\af-supervisor.exe") ctl --root $jobRoot --action shutdown --request-id "shut-job-1" | Out-Null
    Write-Output ("PASS: 10d AC-33c Job Object KILL_ON_JOB_CLOSE cleaned child (pid={0}) + clean reconcile restart (pid={1})" -f $jSt.pid, $jSt2.pid)
    $results["ac33c_job_object_cleanup"] = "pass"

    # AC-33d：WIN2 手动实例在场交接（先拒、带 --handoff 排空停净再交接）+ 双会话并发 start 最多一代
    $hoRoot = Join-Path $TempRoot "win3-handoff-root"
    [void]$startedRoots.Add($hoRoot)
    & $afCmd runtime prepare --root $hoRoot | Out-Null
    $hoPort = Get-FreeTcpPort
    $win2St = (& $afCmd start --root $hoRoot --port $hoPort --direct-win2 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-33d direct WIN2 start" $LASTEXITCODE
    if ($win2St.supervisor -ne $false) { throw "FAIL [AC-33d]: expected WIN2 manual instance supervisor=false" }

    $noHo = Invoke-NativeCapture { & $afCmd start --root $hoRoot --port $hoPort }
    if ($noHo.Code -ne 4 -or ($noHo.Output -notmatch "win2_handoff_required")) {
      throw "FAIL [AC-33d]: expected exit 4 + win2_handoff_required, got rc=$($noHo.Code) out=$($noHo.Output)"
    }
    $withHo = (& $afCmd start --root $hoRoot --port $hoPort --handoff 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-33d start --handoff" $LASTEXITCODE
    if ($withHo.supervisor -ne $true -or $withHo.handed_off_from_win2_pid -ne $win2St.pid) {
      throw "FAIL [AC-33d]: handoff payload unexpected: $($withHo | ConvertTo-Json -Compress)"
    }
    if (Get-Process -Id $win2St.pid -ErrorAction SilentlyContinue) {
      throw "FAIL [AC-33d]: old WIN2 pid $($win2St.pid) still alive after handoff"
    }
    # 停净后模拟两个会话同时 start → 最多产出 1 代受管实例
    & $afCmd stop --root $hoRoot | Out-Null
    & (Join-Path $hoRoot "supervisor\af-supervisor.exe") ctl --root $hoRoot --action shutdown --request-id "shut-ho-1" | Out-Null
    Start-Sleep -Milliseconds 500
    $cj1 = Start-Job -ScriptBlock { param($c, $r, $p) & $c start --root $r --port $p 2>&1; exit $LASTEXITCODE } -ArgumentList $afCmd, $hoRoot, $hoPort
    $cj2 = Start-Job -ScriptBlock { param($c, $r, $p) & $c start --root $r --port $p 2>&1; exit $LASTEXITCODE } -ArgumentList $afCmd, $hoRoot, $hoPort
    Wait-Job $cj1, $cj2 -Timeout 45 | Out-Null
    Receive-Job $cj1 | Out-Null
    Receive-Job $cj2 | Out-Null
    Remove-Job $cj1, $cj2 -Force
    $hoFinal = (& $afCmd supervisor status --root $hoRoot 2>&1 | Out-String) | ConvertFrom-Json
    if (-not $hoFinal.running -or $hoFinal.state -ne "running" -or $hoFinal.child_pid -le 0) {
      throw "FAIL [AC-33d]: concurrent start failed to yield healthy instance: $($hoFinal | ConvertTo-Json -Compress)"
    }
    & $afCmd stop --root $hoRoot | Out-Null
    & (Join-Path $hoRoot "supervisor\af-supervisor.exe") ctl --root $hoRoot --action shutdown --request-id "shut-ho-2" | Out-Null
    Write-Output ("PASS: 10e AC-33d WIN2 handoff (old={0} -> sup_gw={1}) + concurrent 2-session start single-instance" -f $win2St.pid, $withHo.pid)
    $results["ac33d_handoff_and_concurrent"] = "pass"
  }

  # ================= WIN4+ 实机验收（AC-34a–d 登录计划任务、原生托盘与 N4 代理对齐） =================
  if ($Stage -in @("WIN4", "WIN5")) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $supExeCn = Join-Path $cnRoot "supervisor\af-supervisor.exe"
    $win4Port = Get-FreeTcpPort
    [void]$registeredAutostartRoots.Add($cnRoot)

    # AC-34a：autostart enable 两次幂等注册单一当前用户任务（中文+空格路径、PT0S 禁超时、LeastPrivilege、零代理凭据）
    $ae1 = (& $afCmd autostart enable --root $cnRoot --port $win4Port 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN4 autostart enable #1" $LASTEXITCODE
    $ae2 = (& $afCmd autostart enable --root $cnRoot --port $win4Port 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN4 autostart enable #2 (idempotent)" $LASTEXITCODE
    if (-not $ae1.enabled -or (-not $ae2.task_registered) -or ($ae1.task_name -ne $ae2.task_name)) {
      throw "FAIL [AC-34a]: autostart enable not idempotent: $($ae2 | ConvertTo-Json -Compress)"
    }
    $as1 = (& $afCmd autostart status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN4 autostart status" $LASTEXITCODE
    if (-not $as1.enabled -or (-not $as1.task_registered) -or (-not $as1.execution_time_limit_disabled) -or (-not $as1.least_privilege)) {
      throw "FAIL [AC-34a]: autostart status verification failed: $($as1 | ConvertTo-Json -Compress)"
    }
    $taskXml = (& schtasks.exe /Query /TN $ae1.task_name /XML 2>&1 | Out-String)
    Assert-ExitZero "schtasks query XML" $LASTEXITCODE
    if (($taskXml -notmatch "<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>") -or ($taskXml -match "HTTP_PROXY|HTTPS_PROXY|WIN4-SYNTHETIC")) {
      throw "FAIL [AC-34a/b]: task XML missing PT0S or leaked proxy"
    }
    Write-Output ("PASS: 11a AC-34a Task Scheduler idempotent enable (task={0}, LeastPrivilege, PT0S, cn+space path)" -f $ae1.task_name)
    $results["ac34a_autostart_task"] = "pass"

    # AC-34d：stop 后重试同会话登录任务（仍停）→ 模拟新登录会话（启动）→ disable 后新登录（仍停）
    & $afCmd start --root $cnRoot --port $win4Port | Out-Null
    Assert-ExitZero "WIN4 start before AC-34d" $LASTEXITCODE
    & $afCmd stop --root $cnRoot | Out-Null
    Assert-ExitZero "WIN4 stop for AC-34d" $LASTEXITCODE

    # ① 同会话重试 logon-start → 必须保持停止
    $lsSame = (& $supExeCn logon-start --root $cnRoot --port $win4Port 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-34d same-session logon-start" $LASTEXITCODE
    if ($lsSame.action -ne "skipped" -or $lsSame.reason -ne "suppressed_by_same_session_stop") {
      throw "FAIL [AC-34d #1]: same-session retry must stay stopped: $($lsSame | ConvertTo-Json -Compress)"
    }
    if (((& $afCmd status --root $cnRoot 2>&1 | Out-String).Trim()) -ne "stopped") {
      throw "FAIL [AC-34d #1]: gateway unexpectedly started on same-session retry"
    }

    # ② 新登录会话（新 LUID）→ 必须启动成功；同新会话重复触发不产二代
    $lsNew1 = (& $supExeCn logon-start --root $cnRoot --port $win4Port --session-id "00000000-00ac34d1" 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-34d new-session logon-start #1" $LASTEXITCODE
    if ($lsNew1.action -ne "started") {
      throw "FAIL [AC-34d #2]: new logon session did not start: $($lsNew1 | ConvertTo-Json -Compress)"
    }
    $stAfterNewLogon = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($stAfterNewLogon.state -ne "running") {
      throw "FAIL [AC-34d #2]: gateway not running after new logon"
    }
    $lsNew2 = (& $supExeCn logon-start --root $cnRoot --port $win4Port --session-id "00000000-00ac34d1" 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-34d new-session repeat idempotent" $LASTEXITCODE
    if ($lsNew2.supervisor.launch_generation -ne $stAfterNewLogon.launch_generation) {
      throw "FAIL [AC-34d #2]: repeated trigger changed launch_generation"
    }

    # ③ stop + autostart disable 后新登录会话 → 必须保持停止且计划任务已撤销
    & $afCmd stop --root $cnRoot | Out-Null
    $ad = (& $afCmd autostart disable --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-34d autostart disable" $LASTEXITCODE
    $asDis = (& $afCmd autostart status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($asDis.enabled -or $asDis.task_registered) {
      throw "FAIL [AC-34d #3]: task still registered after disable: $($asDis | ConvertTo-Json -Compress)"
    }
    $lsAfterDis = (& $supExeCn logon-start --root $cnRoot --port $win4Port --session-id "00000000-00ac34d2" 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "AC-34d logon-start after disable" $LASTEXITCODE
    if ($lsAfterDis.action -ne "skipped" -or $lsAfterDis.reason -ne "autostart_disabled") {
      throw "FAIL [AC-34d #3]: logon-start after disable did not skip: $($lsAfterDis | ConvertTo-Json -Compress)"
    }
    Write-Output "PASS: 11b AC-34d session-stop(stopped) -> new-logon(running, idempotent) -> disable+new-logon(stopped)"
    $results["ac34d_session_vs_logon"] = "pass"

    # AC-34a/c：Windows 原生托盘（有桌面则短暂挂盘退出、无交互桌面优雅降级；退出托盘不影响网关）
    & $afCmd start --root $cnRoot --port $win4Port | Out-Null
    Assert-ExitZero "WIN4 start for tray check" $LASTEXITCODE
    $gwBeforeTray = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    $traySmoke = (& $afCmd tray --root $cnRoot --port $win4Port --smoke-exit-ms 400 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN4 tray smoke" $LASTEXITCODE
    if (-not $traySmoke.ok) { throw "FAIL [AC-34a/c]: tray smoke failed" }
    $prevHl = $env:ATLASFABRIC_TRAY_HEADLESS
    try {
      $env:ATLASFABRIC_TRAY_HEADLESS = "1"
      $trayHl = (& $afCmd tray --root $cnRoot --port $win4Port 2>&1 | Out-String) | ConvertFrom-Json
      Assert-ExitZero "WIN4 tray headless degrade" $LASTEXITCODE
      if (-not $trayHl.ok -or $trayHl.available -ne $false -or $trayHl.reason -ne "no_interactive_desktop") {
        throw "FAIL [AC-34c]: headless tray degrade unexpected: $($trayHl | ConvertTo-Json -Compress)"
      }
    } finally {
      $env:ATLASFABRIC_TRAY_HEADLESS = $prevHl
    }
    & $afCmd tray quit --root $cnRoot | Out-Null
    $gwAfterTray = (& $afCmd status --root $cnRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($gwAfterTray.state -ne "running" -or $gwAfterTray.pid -ne $gwBeforeTray.pid -or $gwAfterTray.creation_time -ne $gwBeforeTray.creation_time) {
      throw "FAIL [AC-34a]: closing tray affected running gateway!"
    }
    Write-Output "PASS: 11c AC-34a/c native tray smoke + headless degrade + tray quit leaves gateway healthy"
    $results["ac34ac_tray_and_degrade"] = "pass"

    # AC-34b：N4 企业代理在 Windows 对齐（environment 缺变量 blocked、临时环境代理、manual 凭据隔离、本机零代理、S1 导出零敏感泄露）
    $win4Base = "http://127.0.0.1:$win4Port"
    # 重建宿主以注入临时 shell 代理环境（验证凭据不进 doctor/logs/task/S1 export，本机健康零代理）
    & $afCmd stop --root $cnRoot | Out-Null
    & $supExeCn ctl --root $cnRoot --action shutdown --request-id "shut-win4-env" | Out-Null
    Start-Sleep -Milliseconds 400

    $proxySecret = "WIN4-SYNTHETIC-PROXY-SECRET-987654"
    # 登记合成外部 provider_id 到 config/cloud.json 供 /admin/network/preview 使用（N4 禁自由 URL）
    $cloudPath = Join-Path $cnRoot "config\cloud.json"
    New-Item -ItemType Directory -Force -Path (Split-Path $cloudPath) | Out-Null
    $cloudObj = @{
      schema_version = 1
      revision = 1
      cloud = @{
        providers = @{
          "win4-ext" = @{
            openai_base = "https://api.example.test/v1"
          }
        }
      }
    }
    [System.IO.File]::WriteAllText($cloudPath, ($cloudObj | ConvertTo-Json -Depth 6), $utf8NoBom)

    $prevPm = $env:ATLASFABRIC_PROXY_MODE
    $prevHp = $env:HTTPS_PROXY
    try {
      # ① environment 缺变量 → preview 报告 blocked
      $env:ATLASFABRIC_PROXY_MODE = "environment"
      Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue
      Remove-Item Env:HTTP_PROXY -ErrorAction SilentlyContinue
      Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
      & $afCmd start --root $cnRoot --port $win4Port | Out-Null
      Assert-ExitZero "WIN4 start env-missing" $LASTEXITCODE
      $prevMiss = Invoke-RestMethod -Uri "$win4Base/admin/network/preview" -Method Post -ContentType "application/json" -Body '{"provider_id":"win4-ext"}'
      if ($prevMiss.route -ne "blocked") {
        throw "FAIL [AC-34b]: environment mode with missing vars must block, got $($prevMiss | ConvertTo-Json -Compress)"
      }

      # ② 临时壳代理 HTTPS_PROXY=P（N1 规范：http://host:port 零 userinfo）→ 重建宿主继承、本机直连零代理
      & $afCmd stop --root $cnRoot | Out-Null
      & $supExeCn ctl --root $cnRoot --action shutdown --request-id "shut-win4-env2" | Out-Null
      Start-Sleep -Milliseconds 400
      $env:HTTPS_PROXY = "http://env-proxy.example.test:8080"
      & $afCmd start --root $cnRoot --port $win4Port | Out-Null
      Assert-ExitZero "WIN4 start env-proxy" $LASTEXITCODE
      $netState = Invoke-RestMethod -Uri "$win4Base/admin/network" -Method Get
      if ($netState.runtime.effective_mode -ne "environment" -or $netState.runtime.mode_source -ne "env") {
        throw "FAIL [AC-34b]: expected effective_mode=environment from env, got $($netState.runtime | ConvertTo-Json -Compress)"
      }
      $prevHit = Invoke-RestMethod -Uri "$win4Base/admin/network/preview" -Method Post -ContentType "application/json" -Body '{"provider_id":"win4-ext"}'
      if ($prevHit.route -ne "proxy" -or $prevHit.proxy_endpoint -ne "http://env-proxy.example.test:8080") {
        throw "FAIL [AC-34b]: expected proxy preview to env-proxy.example.test:8080, got $($prevHit | ConvertTo-Json -Compress)"
      }
      $docWin4Raw = (& $afCmd doctor --root $cnRoot --port $win4Port 2>&1 | Out-String)
      $supLogsWin4 = (& $afCmd supervisor logs --root $cnRoot --lines 50 2>&1 | Out-String)
      # ③ manual 模式 + 凭据落盘 secrets/ + S1 config export 零敏感泄露（不含 SID/任务名/Windows 路径/代理密钥）
      $curRev = $netState.revision
      $putManual = @{
        expected_revision = $curRev
        proxy = @{
          mode = "manual"
          http = "http://corp-proxy.example.test:8080"
          https = "http://corp-proxy.example.test:8080"
          no_proxy = @("localhost", "127.0.0.1")
        }
        credential_action = "replace"
        credential_username = "bob"
        credential_password = $proxySecret
        providers = @{}
      } | ConvertTo-Json -Depth 6
      Invoke-RestMethod -Uri "$win4Base/admin/network" -Method Put -ContentType "application/json" -Body $putManual | Out-Null
      $expRaw = (& $afCmd config export --root $cnRoot 2>&1 | Out-String)
      Assert-ExitZero "WIN4 S1 config export" $LASTEXITCODE
      foreach ($corpus in @($docWin4Raw, $supLogsWin4, $expRaw)) {
        if ($corpus.Contains($proxySecret)) {
          throw "FAIL [AC-34b]: proxy secret leaked into diagnostics/logs/export!"
        }
      }
      if (($expRaw -match "S-1-5-21-") -or ($expRaw -match "AtlasFabric-Logon-") -or ($expRaw -match "C:\\\\Users\\\\")) {
        throw "FAIL [AC-34b]: S1 redacted_export leaked Windows SID, task name, or host path!"
      }
    } finally {
      if ($null -eq $prevPm) { Remove-Item Env:ATLASFABRIC_PROXY_MODE -ErrorAction SilentlyContinue } else { $env:ATLASFABRIC_PROXY_MODE = $prevPm }
      if ($null -eq $prevHp) { Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue } else { $env:HTTPS_PROXY = $prevHp }
      & $afCmd stop --root $cnRoot | Out-Null
      & $supExeCn ctl --root $cnRoot --action shutdown --request-id "shut-win4-end" | Out-Null
      Start-Sleep -Milliseconds 300
    }
    Write-Output "PASS: 11d AC-34b N4 proxy parity (env blocked/env snapshot/manual secrets/zero leakage in doctor+logs+S1 export)"
    $results["ac34b_proxy_parity_zero_leak"] = "pass"
  }

  # ================= WIN5 实机验收（AC-35 / AC-35b / AC-35c 原子升级、故障恢复与卸载重装） =================
  if ($Stage -eq "WIN5") {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $pkgDirMain = Join-Path $prefix "node_modules\@atlaswork\atlasfabric"
    $win5SupSrc = Join-Path $pkgDirMain "vendor\atlasfabric-runtime-win32-x64\supervisor\af-supervisor.exe"
    $win5WorkerDir = Join-Path $pkgDirMain "bin"

    # 12a–12d：隔离双版实机升级、锁定 DLL、AC-35b 旧宿主拒切、AC-35c 双断点与单次回退/recovery_required
    if (-not [string]::IsNullOrWhiteSpace($PrevTarball)) {
      if (-not (Test-Path -LiteralPath $PrevTarball)) {
        throw "FAIL [WIN5]: PrevTarball not found: $PrevTarball"
      }
      $prevSha = (Get-FileHash -LiteralPath $PrevTarball -Algorithm SHA256).Hash.ToLowerInvariant()
      if ((-not [string]::IsNullOrWhiteSpace($PrevExpectedSha256)) -and ($prevSha -ne $PrevExpectedSha256.ToLowerInvariant())) {
        throw "FAIL [WIN5]: PrevTarball sha256 mismatch: expected=$PrevExpectedSha256 actual=$prevSha"
      }

      $upgPrefix = Join-Path $TempRoot "win5-upg-prefix"
      $upgCache = Join-Path $TempRoot "win5-upg-npmcache"
      $upgRoot = Join-Path $TempRoot "win5-upg-root"
      $upgPort = Get-FreeTcpPort
      New-Item -ItemType Directory -Path $upgPrefix, $upgCache -Force | Out-Null
      [void]$startedRoots.Add($upgRoot)

      # 安装真实前一代制品（如 0.1.84）并启动
      & npm.cmd install -g --prefix $upgPrefix --cache $upgCache --offline --no-audit --no-fund $PrevTarball | Out-Null
      Assert-ExitZero "WIN5 install prev tarball" $LASTEXITCODE
      $upgAfCmd = Join-Path $upgPrefix "atlasfabric.cmd"
      $prevVer = ([System.IO.File]::ReadAllText((Join-Path $upgPrefix "node_modules\@atlaswork\atlasfabric\package.json"), $utf8NoBom) | ConvertFrom-Json).version
      $candVer = ([System.IO.File]::ReadAllText((Join-Path $pkgDirMain "package.json"), $utf8NoBom) | ConvertFrom-Json).version
      if ($prevVer -eq $candVer) {
        throw "FAIL [WIN5]: PrevTarball and Tarball must be distinct versions (both $candVer)"
      }

      & $upgAfCmd start --root $upgRoot --port $upgPort | Out-Null
      Assert-ExitZero "WIN5 start prev version" $LASTEXITCODE
      $stBefore = (& $upgAfCmd status --root $upgRoot 2>&1 | Out-String) | ConvertFrom-Json
      if ($stBefore.state -ne "running" -or $stBefore.version -ne $prevVer) {
        throw "FAIL [WIN5]: prev gateway not running cleanly: $($stBefore | ConvertTo-Json -Compress)"
      }

      # 写入隔离测试驱动脚本（仅测试夹具，覆盖 AC-35b / 12b 锁 DLL / AC-35c 双断点 / 12d 回退与 recovery_required）
      $driverJs = Join-Path $TempRoot "win5-upgrade-driver.cjs"
      $driverCode = @'
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const mode = process.argv[2];
const cfg = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const binDir = cfg.win5BinDir;
const { createPlan } = require(path.join(binDir, 'upgrade-plan.cjs'));
const { createJob, loadJob } = require(path.join(binDir, 'upgrade-jobs.cjs'));
const { runJob } = require(path.join(binDir, 'upgrade-worker.cjs'));
const { readActiveGeneration } = require(path.join(binDir, 'lib.cjs'));
const { callSupervisorCtl } = require(path.join(binDir, 'win-supervisor.cjs'));

function preparePlanAndJob(root, prefix, key, sourceVer, targetVer, srcTgz, dstTgz, srcSha, dstSha) {
  const jobsDir = path.join(root, 'upgrade-jobs');
  const cacheDir = path.join(jobsDir, 'cache');
  const compatDir = path.join(jobsDir, 'compat');
  fs.mkdirSync(cacheDir, { recursive: true });
  fs.mkdirSync(compatDir, { recursive: true });
  fs.copyFileSync(srcTgz, path.join(cacheDir, `atlaswork-atlasfabric-${sourceVer}-${srcSha.slice(0, 12)}.tgz`));
  fs.copyFileSync(dstTgz, path.join(cacheDir, `atlaswork-atlasfabric-${targetVer}-${dstSha.slice(0, 12)}.tgz`));
  fs.writeFileSync(path.join(compatDir, `${sourceVer}-${targetVer}.json`), JSON.stringify({
    sourceSha256: srcSha, targetSha256: dstSha, platform: 'win32-x64',
  }));
  const lock = JSON.parse(fs.readFileSync(path.join(root, 'gateway.lock'), 'utf8'));
  const observed = {
    sourceVersion: sourceVer,
    targetVersion: targetVer,
    sourceSha256: srcSha,
    targetSha256: dstSha,
    platform: 'win32-x64',
    prefix: path.resolve(prefix),
    root: fs.realpathSync(root),
    instance: { pid: lock.pid, port: lock.port, token: lock.token },
  };
  const plan = createPlan(observed);
  const job = createJob(jobsDir, plan, plan.id, key, observed);
  return { jobsDir, plan, job };
}

if (mode === 'ac35b_old_sup') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35b-oldsup', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  const out = runJob({ jobsDir, jobId: job.jobId });
  assert.equal(out.exit, 3, `expected exit 3, got ${out.exit}`);
  assert.equal(out.job.state, 'failed_precheck');
  const detail = out.job.steps.map((s) => s.detail).join(';');
  assert.match(detail, /generation_switch|宿主协议不兼容/u);
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, state: out.job.state }));
} else if (mode === 'ac35_happy') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35-happy', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  const out = runJob({ jobsDir, jobId: job.jobId });
  assert.equal(out.exit, 0, `happy upgrade exit=${out.exit} state=${out.job.state} steps=${JSON.stringify(out.job.steps)}`);
  assert.equal(out.job.state, 'succeeded');
  assert.equal(out.job.rollbackCount, 0);
  const act = readActiveGeneration(cfg.root);
  assert.equal(act.valid, true);
  assert.equal(act.version, cfg.candVer);
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, state: out.job.state, activeGen: act.id }));
} else if (mode === 'ac35c_bp1') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35c-bp1', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  let pointerWrites = 0;
  let crashOnce = true;
  const hooks = {
    onAfterPointerWrite: () => { pointerWrites += 1; },
    afterPointerSwitch: () => {
      if (crashOnce) {
        crashOnce = false;
        throw Object.assign(new Error('AC-35c breakpoint1 after pointer switch'), { fatal: true });
      }
    },
  };
  let threw = false;
  try {
    runJob({ jobsDir, jobId: job.jobId, hooks });
  } catch (e) {
    threw = /breakpoint1/.test(String(e.message));
  }
  assert.equal(threw, true, 'expected fatal breakpoint1');
  assert.equal(loadJob(jobsDir, job.jobId).state, 'switching');
  assert.equal(pointerWrites, 1);

  const resumed = runJob({ jobsDir, jobId: job.jobId, hooks });
  assert.equal(resumed.exit, 0);
  assert.equal(resumed.job.state, 'succeeded');
  assert.equal(pointerWrites, 1, 'AC-35c: pointer must not be written twice');
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, pointerWrites, state: resumed.job.state }));
} else if (mode === 'ac35c_bp2') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35c-bp2', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  let failOnce = true;
  const supBin = path.join(cfg.root, 'supervisor', 'af-supervisor.exe');
  const hooks = {
    beforeFinalize: () => {
      // 真实向运行中 Go Supervisor 发起维护期 stop（登记 desired=stopped）
      const stRes = callSupervisorCtl({ binPath: supBin, root: cfg.root, action: 'stop', requestId: 'ac35c-maint-stop' });
      assert.equal(stRes.ok, true, `maintenance stop failed: ${JSON.stringify(stRes)}`);
      if (failOnce) {
        failOnce = false;
        throw new Error('AC-35c breakpoint2 finalize transient failure');
      }
    },
  };
  let threw = false;
  try {
    runJob({ jobsDir, jobId: job.jobId, hooks });
  } catch (e) {
    threw = /breakpoint2/.test(String(e.message));
  }
  assert.equal(threw, true, 'expected finalize failure');
  const mid = loadJob(jobsDir, job.jobId);
  assert.equal(mid.state, 'committed');
  assert.equal(mid.rollbackCount, 0);
  assert.equal(readActiveGeneration(cfg.root).version, cfg.candVer);

  const resumed = runJob({ jobsDir, jobId: job.jobId, hooks });
  assert.equal(resumed.exit, 0);
  assert.equal(resumed.job.state, 'succeeded');
  assert.equal(resumed.job.rollbackCount, 0);
  assert.equal(fs.existsSync(path.join(cfg.root, '.upgrade-maintenance')), false);
  const supAfter = callSupervisorCtl({ binPath: supBin, root: cfg.root, action: 'status' });
  assert.equal(supAfter.ok, true, `supAfter status failed: ${JSON.stringify(supAfter)}`);
  assert.equal(supAfter.data.state, 'stopped', `expected stopped after maintenance stop, got ${supAfter.data.state}`);
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, finalState: resumed.job.state, supState: supAfter.data.state }));
} else if (mode === 'ac35_rollback') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35-rollback', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  const out = runJob({
    jobsDir,
    jobId: job.jobId,
    verifyLiveFn: () => { throw new Error('injected verify failure for rollback drill'); },
  });
  assert.equal(out.exit, 3, `expected exit 3, got ${out.exit} state=${out.job.state}`);
  assert.equal(out.job.state, 'rolled_back');
  assert.equal(out.job.rollbackCount, 1);
  assert.equal(readActiveGeneration(cfg.root).version, cfg.prevVer);
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, state: out.job.state, rollbackCount: out.job.rollbackCount }));
} else if (mode === 'ac35_recovery') {
  const { jobsDir, job } = preparePlanAndJob(
    cfg.root, cfg.prefix, 'ac35-recovery', cfg.prevVer, cfg.candVer,
    cfg.prevTgz, cfg.candTgz, cfg.prevSha, cfg.candSha);
  const out = runJob({
    jobsDir,
    jobId: job.jobId,
    verifyLiveFn: () => {
      fs.writeFileSync(path.join(cfg.root, 'runtime', 'active.json'), '{corrupted-win5-drill');
      throw new Error('injected verify failure + corrupted active.json');
    },
  });
  assert.equal(out.exit, 4, `expected exit 4, got ${out.exit} state=${out.job.state}`);
  assert.equal(out.job.state, 'recovery_required');
  assert.equal(out.job.rollbackCount, 1);
  const gens = fs.readdirSync(path.join(cfg.root, 'runtime', 'versions')).filter((n) => !n.startsWith('.'));
  assert.ok(gens.length >= 2, `must preserve both generations, found ${gens.join(',')}`);
  const supBin = path.join(cfg.root, 'supervisor', 'af-supervisor.exe');
  const supSt = callSupervisorCtl({ binPath: supBin, root: cfg.root, action: 'status' });
  assert.equal(supSt.ok, true);
  assert.equal(supSt.data.state, 'recovery_required');
  const resetTry = callSupervisorCtl({ binPath: supBin, root: cfg.root, action: 'reset', requestId: 'reset-in-rec' });
  assert.equal(resetTry.ok, false, 'reset must be blocked in recovery_required');
  console.log(JSON.stringify({ ok: true, jobId: job.jobId, state: out.job.state, preservedGens: gens.length, supState: supSt.data.state }));
} else {
  throw new Error(`unknown mode: ${mode}`);
}
'@
      [System.IO.File]::WriteAllText($driverJs, $driverCode, $utf8NoBom)

      function Invoke-Win5Driver([string]$ModeName, [string]$TargetRoot, [string]$TargetPrefix) {
        $cfgFile = Join-Path $TempRoot ("win5-cfg-" + $ModeName + ".json")
        $cfgObj = @{
          win5BinDir = $win5WorkerDir
          root = $TargetRoot
          prefix = $TargetPrefix
          prevVer = $prevVer
          candVer = $candVer
          prevTgz = $PrevTarball
          candTgz = $Tarball
          prevSha = $prevSha
          candSha = $actualSha
        }
        [System.IO.File]::WriteAllText($cfgFile, ($cfgObj | ConvertTo-Json -Depth 4), $utf8NoBom)
        $res = Invoke-NativeCapture { & node $driverJs $ModeName $cfgFile }
        Assert-ExitZero "WIN5 driver $ModeName" $res.Code $res.Output
        return ($res.Output.Trim() | ConvertFrom-Json)
      }

      function Start-Win5SupervisorShell([string]$TargetRoot, [int]$TargetPort) {
        New-Item -ItemType Directory -Force -Path (Join-Path $TargetRoot "supervisor") | Out-Null
        $supDst = Join-Path $TargetRoot "supervisor\af-supervisor.exe"
        Copy-Item -LiteralPath $win5SupSrc -Destination $supDst -Force
        $win5ManSrc = Join-Path (Split-Path $win5SupSrc) "manifest.json"
        if (Test-Path -LiteralPath $win5ManSrc) {
          Copy-Item -LiteralPath $win5ManSrc -Destination (Join-Path $TargetRoot "supervisor\manifest.json") -Force
        }
        Start-Process -FilePath $supDst -ArgumentList @("run", "--root", $TargetRoot, "--port", "$TargetPort") -WindowStyle Hidden | Out-Null
        $hsOk = $false
        for ($w = 0; $w -lt 40; $w++) {
          $hs = Invoke-NativeCapture { & $supDst ctl --root $TargetRoot --action handshake --timeout-ms 1000 }
          if ($hs.Code -eq 0) { $hsOk = $true; break }
          Start-Sleep -Milliseconds 150
        }
        if (-not $hsOk) { throw "FAIL [WIN5]: failed to start WIN5 supervisor shell on $TargetRoot" }
      }

      # 12a AC-35b：旧宿主（0.1.84，generation_switch=false）维护前拒切、零停机
      $rOldSup = Invoke-Win5Driver "ac35b_old_sup" $upgRoot $upgPrefix
      $stAfterOld = (& $upgAfCmd status --root $upgRoot 2>&1 | Out-String) | ConvertFrom-Json
      if ($stAfterOld.pid -ne $stBefore.pid -or $stAfterOld.creation_time -ne $stBefore.creation_time) {
        throw "FAIL [AC-35b]: old supervisor precheck rejection caused downtime or PID change!"
      }
      Write-Output ("PASS: 12a AC-35b old supervisor (gen_switch=false) rejected before maintenance with zero downtime (pid={0})" -f $stAfterOld.pid)
      $results["ac35b_old_supervisor_rejected"] = "pass"

      # 离线替换宿主为 WIN5 af-supervisor.exe 并先拉起新壳（防止 0.1.84 CLI start 将停机态壳覆回 0.1.84），保持 0.1.84 运行时代与 0.1.84 CLI 包不变
      & $upgAfCmd stop --root $upgRoot | Out-Null
      & (Join-Path $upgRoot "supervisor\af-supervisor.exe") ctl --root $upgRoot --action shutdown --request-id "shut-upg-old" | Out-Null
      Start-Sleep -Milliseconds 500
      Start-Win5SupervisorShell $upgRoot $upgPort
      & $upgAfCmd start --root $upgRoot --port $upgPort | Out-Null
      Assert-ExitZero "WIN5 restart prev under WIN5 supervisor" $LASTEXITCODE

      # 12b AC-35：在持有旧代 python311.dll 文件锁的情况下执行真实 0.1.84 -> 0.1.85 原子升级 + 合成验证
      $oldAct = ([System.IO.File]::ReadAllText((Join-Path $upgRoot "runtime\active.json"), $utf8NoBom)) | ConvertFrom-Json
      $oldDll = Join-Path $upgRoot ("runtime\versions\" + $oldAct.current.id + "\python\python311.dll")
      $dllLockStream = [System.IO.File]::Open($oldDll, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
      try {
        $rHappy = Invoke-Win5Driver "ac35_happy" $upgRoot $upgPrefix
      } finally {
        $dllLockStream.Close()
        $dllLockStream.Dispose()
      }
      $stAfterHappy = (& $upgAfCmd status --root $upgRoot 2>&1 | Out-String) | ConvertFrom-Json
      if ($stAfterHappy.state -ne "running" -or $stAfterHappy.version -ne $candVer) {
        throw "FAIL [AC-35 happy]: expected live version $candVer, got $($stAfterHappy | ConvertTo-Json -Compress)"
      }
      $verSynRes = Invoke-NativeStdout { & $upgAfCmd upgrade verify --job $rHappy.jobId --root $upgRoot }
      Assert-ExitZero "WIN5 upgrade verify synthetic" $verSynRes.Code $verSynRes.Output
      $verSynOut = $verSynRes.Output | ConvertFrom-Json
      if ($verSynOut.outcome -ne "ok" -or $verSynOut.checks.external_calls -ne 0 -or $verSynOut.checks.status_version -ne $candVer) {
        throw "FAIL [AC-35 happy]: synthetic verify failed: $($verSynOut | ConvertTo-Json -Compress)"
      }
      Write-Output ("PASS: 12b AC-35 real two-version upgrade ({0} -> {1}) with locked old python311.dll untouched + synthetic verify ok (0 ext calls)" -f $prevVer, $candVer)
      $results["ac35_happy_upgrade_locked_dll"] = "pass"
      & $upgAfCmd stop --root $upgRoot | Out-Null
      & $upgAfCmd supervisor shutdown --root $upgRoot | Out-Null

      # 12c AC-35c：双断点注入（断点① 指针切换后零重复写 + 断点② committed 后 finalize 失败仅向前恢复并尊重维护期 stop）
      foreach ($bpMode in @("ac35c_bp1", "ac35c_bp2")) {
        $bpPrefix = Join-Path $TempRoot ("win5-" + $bpMode + "-prefix")
        $bpRoot = Join-Path $TempRoot ("win5-" + $bpMode + "-root")
        $bpPort = Get-FreeTcpPort
        New-Item -ItemType Directory -Path $bpPrefix -Force | Out-Null
        [void]$startedRoots.Add($bpRoot)
        & npm.cmd install -g --prefix $bpPrefix --cache $upgCache --offline --no-audit --no-fund $PrevTarball | Out-Null
        Assert-ExitZero "WIN5 install prev for $bpMode" $LASTEXITCODE
        $bpAf = Join-Path $bpPrefix "atlasfabric.cmd"
        & $bpAf runtime prepare --root $bpRoot | Out-Null
        Start-Win5SupervisorShell $bpRoot $bpPort
        & $bpAf start --root $bpRoot --port $bpPort | Out-Null
        Assert-ExitZero "WIN5 start for $bpMode" $LASTEXITCODE
        $bpRes = Invoke-Win5Driver $bpMode $bpRoot $bpPrefix
        & $bpAf stop --root $bpRoot | Out-Null
        & $bpAf supervisor shutdown --root $bpRoot | Out-Null
      }
      Write-Output "PASS: 12c AC-35c breakpoint1 (pointerWrites=1) + breakpoint2 (committed forward-only, rollbackCount=0, maintenance stop honored)"
      $results["ac35c_breakpoints_and_stop"] = "pass"

      # 12d AC-35：验证失败单次回退（rolled_back -> 旧版健康）+ 指针损坏双重失败（recovery_required 保留两代 + 禁 reset）
      $rbPrefix = Join-Path $TempRoot "win5-rb-prefix"
      $rbRoot = Join-Path $TempRoot "win5-rb-root"
      $rbPort = Get-FreeTcpPort
      New-Item -ItemType Directory -Path $rbPrefix -Force | Out-Null
      [void]$startedRoots.Add($rbRoot)
      & npm.cmd install -g --prefix $rbPrefix --cache $upgCache --offline --no-audit --no-fund $PrevTarball | Out-Null
      Assert-ExitZero "WIN5 install prev for rollback" $LASTEXITCODE
      $rbAf = Join-Path $rbPrefix "atlasfabric.cmd"
      & $rbAf runtime prepare --root $rbRoot | Out-Null
      Start-Win5SupervisorShell $rbRoot $rbPort
      & $rbAf start --root $rbRoot --port $rbPort | Out-Null
      Assert-ExitZero "WIN5 start for rollback" $LASTEXITCODE
      $rRb = Invoke-Win5Driver "ac35_rollback" $rbRoot $rbPrefix
      $stAfterRb = (& $rbAf status --root $rbRoot 2>&1 | Out-String) | ConvertFrom-Json
      if ($stAfterRb.state -ne "running" -or $stAfterRb.version -ne $prevVer) {
        throw "FAIL [AC-35 rollback]: expected restored $prevVer running, got $($stAfterRb | ConvertTo-Json -Compress)"
      }
      $rRec = Invoke-Win5Driver "ac35_recovery" $rbRoot $rbPrefix
      Invoke-NativeCapture { & $rbAf stop --root $rbRoot } | Out-Null
      Invoke-NativeCapture { & (Join-Path $rbRoot "supervisor\af-supervisor.exe") ctl --root $rbRoot --action shutdown --request-id "shut-rb-end" } | Out-Null
      Write-Output ("PASS: 12d AC-35 single rollback ({0} restored healthy) + corrupt pointer recovery_required (preserved {1} gens, reset blocked)" -f $prevVer, $rRec.preservedGens)
      $results["ac35_rollback_and_recovery_required"] = "pass"
    }

    # 12e AC-35：干净卸载与重装保数据演练（autostart disable -> tray quit -> stop -> supervisor shutdown -> status -> npm uninstall -> reinstall）
    $unPrefix = Join-Path $TempRoot "win5-uninst-prefix"
    $unCache = Join-Path $TempRoot "win5-uninst-npmcache"
    $unRoot = Join-Path $TempRoot "win5-uninst-root"
    $unPort = Get-FreeTcpPort
    New-Item -ItemType Directory -Path $unPrefix, $unCache -Force | Out-Null
    [void]$startedRoots.Add($unRoot)
    [void]$registeredAutostartRoots.Add($unRoot)

    & npm.cmd install -g --prefix $unPrefix --cache $unCache --offline --no-audit --no-fund $Tarball | Out-Null
    Assert-ExitZero "WIN5 uninstall drill install" $LASTEXITCODE
    $unAf = Join-Path $unPrefix "atlasfabric.cmd"

    # 写入用户数据哨兵（config/profiles.json）
    New-Item -ItemType Directory -Force -Path (Join-Path $unRoot "config") | Out-Null
    $sentinelMarker = "win5-preserve-profile-sentinel"
    [System.IO.File]::WriteAllText(
      (Join-Path $unRoot "config\profiles.json"),
      ("{`"schema_version`":1,`"revision`":1,`"profiles`":{`"$sentinelMarker`":{`"enabled`":false}}}"),
      $utf8NoBom
    )
    $aeUn = (& $unAf autostart enable --root $unRoot --port $unPort 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN5 uninstall drill autostart enable" $LASTEXITCODE
    & $unAf start --root $unRoot --port $unPort | Out-Null
    Assert-ExitZero "WIN5 uninstall drill start" $LASTEXITCODE

    # 活跃子进程存在时 supervisor shutdown 必须拒绝
    $shutBusy = Invoke-NativeCapture { & $unAf supervisor shutdown --root $unRoot }
    if ($shutBusy.Code -eq 0 -or ($shutBusy.Output -notmatch "shutdown_blocked_child_active")) {
      throw "FAIL [AC-35 uninstall]: supervisor shutdown unexpectedly succeeded while child active: $($shutBusy.Output)"
    }

    # 按 phase-7.md 规范卸载顺序逐项执行与验证
    & $unAf autostart disable --root $unRoot | Out-Null
    Assert-ExitZero "WIN5 uninstall autostart disable" $LASTEXITCODE
    & $unAf tray quit --root $unRoot | Out-Null
    & $unAf stop --root $unRoot | Out-Null
    Assert-ExitZero "WIN5 uninstall stop" $LASTEXITCODE
    $shutOk = (& $unAf supervisor shutdown --root $unRoot 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN5 uninstall supervisor shutdown" $LASTEXITCODE
    if (-not $shutOk.ok -or $shutOk.running -ne $false) {
      throw "FAIL [AC-35 uninstall]: supervisor shutdown unexpected: $($shutOk | ConvertTo-Json -Compress)"
    }
    # 查询状态不得唤醒宿主
    $supAfterShut = (& $unAf supervisor status --root $unRoot 2>&1 | Out-String) | ConvertFrom-Json
    Assert-ExitZero "WIN5 uninstall supervisor status" $LASTEXITCODE
    if ($supAfterShut.running -ne $false) {
      throw "FAIL [AC-35 uninstall]: supervisor status woke supervisor!"
    }
    $asAfterShut = (& $unAf autostart status --root $unRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($asAfterShut.enabled -or $asAfterShut.task_registered) {
      throw "FAIL [AC-35 uninstall]: autostart task still registered!"
    }
    if (Test-TcpPortListening $unPort) {
      throw "FAIL [AC-35 uninstall]: port $unPort still listening after stop!"
    }
    if ((Test-Path -LiteralPath (Join-Path $unRoot "gateway.lock")) -or (Test-Path -LiteralPath (Join-Path $unRoot "state\supervisor.token"))) {
      throw "FAIL [AC-35 uninstall]: lock or supervisor token still present!"
    }

    # 卸载 npm 包并核对默认保留数据根
    & npm.cmd uninstall -g --prefix $unPrefix @atlaswork/atlasfabric | Out-Null
    Assert-ExitZero "WIN5 npm uninstall -g" $LASTEXITCODE
    if (Test-Path -LiteralPath $unAf) {
      throw "FAIL [AC-35 uninstall]: CLI still exists after npm uninstall"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $unRoot "config\profiles.json"))) {
      throw "FAIL [AC-35 uninstall]: user data root was unexpectedly deleted!"
    }

    # 重装并验证原数据完整可读
    & npm.cmd install -g --prefix $unPrefix --cache $unCache --offline --no-audit --no-fund $Tarball | Out-Null
    Assert-ExitZero "WIN5 reinstall after uninstall" $LASTEXITCODE
    & $unAf start --root $unRoot --port $unPort | Out-Null
    Assert-ExitZero "WIN5 start after reinstall" $LASTEXITCODE
    $reRaw = [System.IO.File]::ReadAllText((Join-Path $unRoot "config\profiles.json"), $utf8NoBom)
    if (-not $reRaw.Contains($sentinelMarker)) {
      throw "FAIL [AC-35 reinstall]: preserved user profile data lost!"
    }
    $reSt = (& $unAf status --root $unRoot 2>&1 | Out-String) | ConvertFrom-Json
    if ($reSt.state -ne "running") {
      throw "FAIL [AC-35 reinstall]: gateway failed to run after reinstall"
    }
    & $unAf stop --root $unRoot | Out-Null
    & $unAf supervisor shutdown --root $unRoot | Out-Null
    Write-Output "PASS: 12e AC-35 clean uninstall (0 tasks/pipes/ports/locks, shutdown guard, status non-waking) + reinstall preserved user data"
    $results["ac35_clean_uninstall_reinstall"] = "pass"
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
    $badRes = Invoke-NativeCapture { & $afCmd runtime prepare --root $cnRoot }
    if ($badRes.Code -eq 0) {
      throw "FAIL [AC-31b]: corrupted sha256 prepare unexpectedly succeeded ($($badRes.Output))"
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
  foreach ($ar in $registeredAutostartRoots) {
    if ($afCmd -and (Test-Path -LiteralPath $afCmd) -and (Test-Path -LiteralPath $ar)) {
      Invoke-NativeCapture { & $afCmd autostart disable --root $ar } | Out-Null
    }
  }
  foreach ($r in $startedRoots) {
    if ($afCmd -and (Test-Path -LiteralPath $afCmd) -and (Test-Path -LiteralPath $r)) {
      Invoke-NativeCapture { & $afCmd stop --root $r } | Out-Null
      $supCleanup = Join-Path $r "supervisor\af-supervisor.exe"
      if (Test-Path -LiteralPath $supCleanup) {
        Invoke-NativeCapture { & $supCleanup ctl --root $r --action shutdown --timeout-ms 2000 } | Out-Null
      }
    }
  }
  if ($stubProc -and (-not $stubProc.HasExited)) {
    Stop-Process -Id $stubProc.Id -Force -ErrorAction SilentlyContinue
  }
  if ($sentinelProc -and (-not $sentinelProc.HasExited)) {
    Stop-Process -Id $sentinelProc.Id -Force -ErrorAction SilentlyContinue
  }
  if ($createdTemp -and (Test-Path -LiteralPath $TempRoot)) {
    Start-Sleep -Milliseconds 300
    Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
  }
}

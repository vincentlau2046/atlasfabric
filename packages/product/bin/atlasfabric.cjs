#!/usr/bin/env node
// AtlasFabric 产品启动器（实施计划 Task 4）：start/status/stop/doctor。
// start 后台化网关（detached）并轮询 /healthz ≤15s；stop 以 launcher.json 核验
// lock_token 归属后 SIGTERM（10s 后 SIGKILL）；doctor 只读体检。
'use strict';
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { pickRuntime, isWindowsRuntime, buildStartArgs, ensureRuntime, resolvePython, describePython, readActiveGeneration, detectWindowsRootAmbiguity, gatewaySourceDir, consoleIndexPath, runtimeMarkerVersion, resolveRoot } = require('./lib.cjs');
const { buildWinPythonEnv, resolveWinCtlContext, inspectWinProcess, auditWinRootAcl, restrictWinPathAcl, winPipeCall, identityMatchesJs, createDefaultWinCtl, stopWindowsGateway } = require('./win-ctl.cjs');
const { resolveAvailableSupervisorBin, ensureSupervisorBinary, callSupervisorCtl, checkAndPerformWin2Handoff, ensureSupervisorRunning, newRequestId } = require('./win-supervisor.cjs');
const { listJobs, jobSnapshot } = require('./upgrade-registry.cjs');

const NPM_CMD = process.platform === 'win32' ? 'npm.cmd' : 'npm';

const HOST = '127.0.0.1';
const PACKAGE_MANIFEST = path.resolve(__dirname, '../package.json');
const HEALTHZ_TIMEOUT_MS = process.platform === 'win32' ? 30000 : 15000;
const HEALTHZ_INTERVAL_MS = 250;
const STOP_GRACE_MS = 10000;

function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--port') out.port = Number(argv[++i]);
    else if (argv[i] === '--root') out.root = argv[++i];
    // U3 断线续查：--job <id> 精确任务 / --latest 最近任务（同源查询）。
    else if (argv[i] === '--job') out.job = argv[++i];
    else if (argv[i] === '--latest') out.latest = true;
    // 托盘缺省开启：--tray 仍接受（旧脚本兼容，等同缺省）；--no-tray 显式关闭。
    // 两者同给时以靠后的一个为准。
    else if (argv[i] === '--tray') out.tray = true;
    else if (argv[i] === '--no-tray') out.tray = false;
    else if (argv[i] === '--handoff') out.handoff = true;
    else if (argv[i].startsWith('--')) {
      // 升级族带值旗标（--plan/--confirm/--idempotency-key/--target-version/
      // --source-tgz/--target-tgz/--prefix）：泛式解析，后随非旗标 token 即其值。
      const key = argv[i].slice(2);
      if (i + 1 < argv.length && !argv[i + 1].startsWith('--')) out[key] = argv[++i];
      else out[key] = true;
    } else out._.push(argv[i]);
  }
  return out;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readJson(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch {
    return null;
  }
}

function pidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (e) {
    return e.code === 'EPERM'; // EPERM = 存在但属他人
  }
}

function fail(code, message) {
  process.stderr.write(`${message}\n`);
  process.exit(code);
}

async function portInUse(port) {
  return new Promise((resolve) => {
    const sock = net.connect({ host: HOST, port, timeout: 400 });
    sock.on('connect', () => { sock.destroy(); resolve(true); });
    sock.on('error', () => resolve(false));
    sock.on('timeout', () => { sock.destroy(); resolve(false); });
  });
}

async function fetchOk(url, timeoutMs) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
    return r.ok ? r : null;
  } catch {
    return null;
  }
}

function resolveStopGraceMs(args) {
  const fromFlag = Number(args['stop-timeout-ms']);
  if (Number.isFinite(fromFlag) && fromFlag > 0) return Math.min(120000, Math.floor(fromFlag));
  const fromEnv = Number(process.env.ATLASFABRIC_STOP_GRACE_MS);
  if (Number.isFinite(fromEnv) && fromEnv > 0) return Math.min(120000, Math.floor(fromEnv));
  return STOP_GRACE_MS;
}

function guardWindowsRootAmbiguity(args) {
  const amb = detectWindowsRootAmbiguity(args, process.env);
  if (amb.ambiguous) {
    fail(2, JSON.stringify({
      error: 'ambiguous_windows_root',
      candidates: amb.candidates,
      message: '检测到多个候选数据根，请通过 --root 或 ATLASFABRIC_HOME 显式指定（禁止静默迁移）',
    }));
  }
}

async function cmdRuntimePrepare(args) {
  guardWindowsRootAmbiguity(args);
  let runtime;
  try {
    runtime = pickRuntime(process.platform, process.arch);
  } catch (e) {
    fail(2, String(e.message));
  }
  const root = resolveRoot(args, process.env);
  let res;
  try {
    res = ensureRuntime({ binDir: __dirname, runtime, root });
  } catch (e) {
    fail(1, `运行时准备失败：${e.message}`);
  }
  const out = {
    ok: true,
    platform: process.platform,
    arch: process.arch,
    runtime,
    root,
    version: res.version ?? readJson(PACKAGE_MANIFEST)?.version ?? null,
    generation_id: res.generationId ?? null,
    python_path: res.pythonPath,
    gateway_dir: res.gatewayDir ?? gatewaySourceDir({ binDir: __dirname, runtime, root }),
    console_path: res.consolePath ?? consoleIndexPath({ binDir: __dirname, runtime, root }),
    extracted: Boolean(res.extracted),
  };
  process.stdout.write(`${JSON.stringify(out, null, 2)}\n`);
}

async function cmdRuntimeVerify(args) {
  guardWindowsRootAmbiguity(args);
  let runtime;
  try {
    runtime = pickRuntime(process.platform, process.arch);
  } catch (e) {
    fail(2, String(e.message));
  }
  const root = resolveRoot(args, process.env);
  let pyPath;
  let gwDir;
  let consPath;
  let genId = null;

  if (isWindowsRuntime(runtime)) {
    const active = readActiveGeneration(root);
    if (!active.valid) {
      fail(1, JSON.stringify({
        ok: false,
        error: 'runtime_not_ready',
        reason: active.reason,
        root,
        message: `Windows 活动运行时代未就绪（${active.reason}）；请先执行 atlasfabric runtime prepare`,
      }));
    }
    pyPath = active.pythonPath;
    gwDir = active.gatewayDir;
    consPath = active.consolePath;
    genId = active.id;
  } else {
    const desc = describePython({ binDir: __dirname, env: process.env, runtime, root });
    if (desc.source !== 'runtime:cached' && desc.source !== 'env:ATLASFABRIC_PYTHON') {
      fail(1, JSON.stringify({ ok: false, error: 'runtime_not_ready', source: desc.source, root }));
    }
    pyPath = desc.path;
    gwDir = gatewaySourceDir({ binDir: __dirname, runtime, root });
    consPath = consoleIndexPath({ binDir: __dirname, runtime, root });
  }

  // 严格离线隔离自检（-I 禁用户 site/环境变量污染，显式 sys.path 仅注入本代 gateway + _vendor）
  const probeScript = [
    'import json, pathlib, sqlite3, ssl, sys',
    'gw = pathlib.Path(sys.argv[1])',
    'cons = pathlib.Path(sys.argv[2])',
    'sys.path.insert(0, str(gw))',
    'vendor = gw / "atlasfabric_gateway" / "_vendor"',
    'if vendor.is_dir(): sys.path.insert(0, str(vendor))',
    'import httpx, atlasfabric_gateway',
    'tpl_dir = gw / "atlasfabric_gateway" / "config_templates"',
    'tpls = sorted(p.name for p in tpl_dir.glob("*.json")) if tpl_dir.is_dir() else []',
    'for name in tpls: json.loads((tpl_dir / name).read_text(encoding="utf-8"))',
    'cons_bytes = cons.read_bytes()',
    'print(json.dumps({',
    '  "ok": True,',
    '  "executable": sys.executable,',
    '  "python_version": sys.version.split()[0],',
    '  "sqlite_version": sqlite3.sqlite_version,',
    '  "openssl_version": ssl.OPENSSL_VERSION,',
    '  "httpx_version": getattr(httpx, "__version__", None),',
    '  "gateway_version": atlasfabric_gateway.__version__,',
    '  "templates": tpls,',
    '  "console_bytes": len(cons_bytes),',
    '}))',
  ].join('\n');

  const r = spawnSync(pyPath, ['-I', '-X', 'utf8', '-c', probeScript, gwDir, consPath], {
    encoding: 'utf8',
    env: {
      SystemRoot: process.env.SystemRoot || '',
      WINDIR: process.env.WINDIR || '',
      TEMP: process.env.TEMP || os.tmpdir(),
      TMP: process.env.TMP || os.tmpdir(),
      PYTHONIOENCODING: 'utf-8',
      PYTHONUTF8: '1',
    },
  });
  if (r.status !== 0) {
    fail(1, JSON.stringify({
      ok: false,
      error: 'runtime_verify_failed',
      exit_code: r.status,
      stderr: (r.stderr || '').trim().slice(0, 1000),
      stdout: (r.stdout || '').trim().slice(0, 500),
    }));
  }
  let detail;
  try {
    detail = JSON.parse(r.stdout.trim());
  } catch {
    fail(1, JSON.stringify({ ok: false, error: 'runtime_verify_bad_output', stdout: r.stdout.slice(0, 500) }));
  }
  process.stdout.write(`${JSON.stringify({
    ok: true,
    platform: process.platform,
    arch: process.arch,
    runtime,
    root,
    generation_id: genId,
    ...detail,
  }, null, 2)}\n`);
}

async function startInternal(args) {
  guardWindowsRootAmbiguity(args);
  let runtime;
  try {
    runtime = pickRuntime(process.platform, process.arch);
  } catch (e) {
    fail(2, String(e.message));
  }
  const port = Number.isInteger(args.port) ? args.port : 9200;
  const root = resolveRoot(args, process.env);
  let py;
  try {
    py = resolvePython({ binDir: __dirname, env: process.env, runtime, root });
  } catch (e) {
    fail(2, String(e.message));
  }
  const isWin = isWindowsRuntime(runtime);
  const gwDir = py.gatewayDir || gatewaySourceDir({ binDir: __dirname, runtime, root });
  const consPath = py.consolePath || consoleIndexPath({ binDir: __dirname, runtime, root });
  const genId = py.generationId || (isWin ? (readActiveGeneration(root).id || '') : '');
  const winCtx = isWin ? { pyPath: py.path, gwDir, generationId: genId } : null;

  // Phase 7 WIN3：Windows 默认经 Go Native Supervisor 托管启动（Job Object + 崩溃退避 + 命名管道）；
  // 若检测到 WIN2 手动实例在场，须显式 --handoff 排空停净后才交接（AC-33d）。
  if (isWin && !args['direct-win2']) {
    const availBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    const preHs = availBin
      ? callSupervisorCtl({ binPath: availBin, root, action: 'handshake', timeoutMs: 1500 })
      : { ok: false };
    const handoffRes = await checkAndPerformWin2Handoff({
      root,
      handoff: Boolean(args.handoff),
      supervisorRunning: Boolean(preHs.ok),
      winCtl: createDefaultWinCtl(winCtx),
      portInUseFn: portInUse,
      isWin: true,
    });
    if (!handoffRes.ok) {
      fail(handoffRes.exitCode || 4, JSON.stringify({
        ok: false,
        error: handoffRes.code,
        detail: handoffRes.detail,
        ...(handoffRes.pid ? { pid: handoffRes.pid } : {}),
        ...(handoffRes.creation_time ? { creation_time: handoffRes.creation_time } : {}),
        ...(handoffRes.port ? { port: handoffRes.port } : {}),
      }));
    }
    let sup;
    try {
      sup = await ensureSupervisorRunning({
        binDir: __dirname,
        root,
        port,
        proxyMode: args['proxy-mode'] || '',
        packageManifest: PACKAGE_MANIFEST,
        winCtx,
      });
    } catch (e) {
      fail(1, JSON.stringify({ ok: false, error: 'supervisor_start_failed', detail: String(e.message || e) }));
    }
    const startParams = { port };
    if (args['proxy-mode']) startParams.proxy_mode = String(args['proxy-mode']);
    const sRes = callSupervisorCtl({
      binPath: sup.binPath,
      root,
      action: 'start',
      requestId: newRequestId('start'),
      params: startParams,
      timeoutMs: 38000,
    });
    if (!sRes.ok) {
      let ec = 1;
      if (sRes.error === 'already_running' || sRes.error === 'lock_busy') ec = 4;
      else if (sRes.error === 'port_conflict') ec = 3;
      else if (sRes.error === 'config_error') ec = 2;
      fail(ec, JSON.stringify({
        ok: false,
        error: sRes.error || 'supervisor_start_failed',
        detail: sRes.detail || '',
        ...(sRes.data ? { supervisor: sRes.data } : {}),
      }));
    }
    const d = sRes.data || {};
    return {
      console_url: `http://${HOST}:${d.port || port}/`,
      api_url: `http://${HOST}:${d.port || port}/v1`,
      pid: d.child_pid,
      creation_time: d.child_creation_time,
      instance_id: d.child_instance_id,
      generation_id: d.active_generation_id || genId,
      version: d.running_version || readJson(PACKAGE_MANIFEST)?.version || null,
      root,
      port: d.port || port,
      tray: false,
      tray_available: false,
      supervisor: true,
      supervisor_pid: d.supervisor_pid,
      supervisor_version: d.supervisor_version,
      launch_generation: d.launch_generation,
      control_pipe: 'reachable',
      ...(handoffRes.handedOff ? { handed_off_from_win2_pid: handoffRes.previousPid } : {}),
    };
  }

  const spawnArgs = buildStartArgs({
    root,
    host: HOST,
    port,
    console: consPath,
    tray: isWin ? false : args.tray,
    proxyMode: args['proxy-mode'],
    generationId: genId || undefined,
  });
  const childEnv = isWin
    ? buildWinPythonEnv(process.env, gwDir, { ATLASFABRIC_PACKAGE_MANIFEST: PACKAGE_MANIFEST })
    : { ...process.env, PYTHONPATH: gwDir, PYTHONSAFEPATH: '1', ATLASFABRIC_PACKAGE_MANIFEST: PACKAGE_MANIFEST };

  let logFd = null;
  let startupLogPath = null;
  if (isWin) {
    const rootExisted = fs.existsSync(root);
    const logsDir = path.join(root, 'logs');
    const logsExisted = fs.existsSync(logsDir);
    fs.mkdirSync(logsDir, { recursive: true, mode: 0o700 });
    if (!rootExisted) restrictWinPathAcl(winCtx, root);
    if (!logsExisted) restrictWinPathAcl(winCtx, logsDir);
    startupLogPath = path.join(logsDir, 'gateway.log');
    logFd = fs.openSync(startupLogPath, 'w', 0o600);
    restrictWinPathAcl(winCtx, startupLogPath);
  }

  const child = spawn(py.path, spawnArgs, {
    detached: true,
    windowsHide: true,
    stdio: isWin ? ['ignore', logFd, logFd] : ['ignore', 'pipe', 'pipe'],
    env: childEnv,
  });
  if (logFd !== null) {
    try { fs.closeSync(logFd); } catch { /* ignore */ }
  }
  let out = '';
  let errOut = '';
  if (!isWin) {
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { errOut += d; });
  }
  const readChildOutput = () => {
    if (isWin && startupLogPath) {
      try { return fs.readFileSync(startupLogPath, 'utf8'); } catch { return ''; }
    }
    return `${out}${errOut}`;
  };
  child.on('error', (e) => fail(1, `无法启动网关进程（${py.path}）：${e.message}`));
  child.unref();

  const expectedVersion = readJson(PACKAGE_MANIFEST)?.version ?? null;
  const deadline = Date.now() + HEALTHZ_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      fail(child.exitCode || 1, `网关启动失败（exit=${child.exitCode ?? child.signalCode}）：\n${readChildOutput()}`.trimEnd());
    }
    const r = await fetchOk(`http://${HOST}:${port}/healthz`, 1000);
    if (r) {
      let lock = null;
      for (let i = 0; i < 10 && !lock; i++) {
        lock = readJson(path.join(root, 'gateway.lock'));
        if (!lock) await sleep(100);
      }
      if (lock && lock.pid === child.pid) {
        await sleep(300);
        const lock2 = readJson(path.join(root, 'gateway.lock'));
        const st = await fetchOk(`http://${HOST}:${port}/api/status`, 1000);
        const stJson = st ? await st.json().catch(() => null) : null;
        const stRoot = stJson?.root ?? null;
        const sameRoot = stRoot != null && (stRoot === root || (() => {
          try {
            const a = fs.realpathSync(stRoot);
            const b = fs.realpathSync(root);
            return isWin ? a.toLowerCase() === b.toLowerCase() : a === b;
          } catch { return false; }
        })());
        if (lock2 && lock2.pid === child.pid && lock2.token === lock.token && sameRoot) {
          let pipeVerified = null;
          if (isWin) {
            pipeVerified = winPipeCall(winCtx, {
              root,
              action: 'status',
              target_instance: lock2.instance_id || '',
              target_generation: genId || '',
              timeout_ms: 4000,
            });
            if (!pipeVerified || !pipeVerified.ok || pipeVerified.pid !== child.pid
                || String(pipeVerified.creation_time) !== String(lock2.creation_time)) {
              continue;
            }
          }
          const state = {
            pid: child.pid,
            token: lock.token,
            port,
            root,
            started_at: new Date().toISOString(),
            ...(isWin ? {
              creation_time: lock2.creation_time,
              sid: lock2.sid,
              exe_path: lock2.exe_path,
              instance_id: lock2.instance_id,
              generation_id: genId || lock2.generation_id || '',
              version: stJson?.version ?? expectedVersion,
            } : {}),
          };
          const launcherPath = path.join(root, 'launcher.json');
          try {
            fs.writeFileSync(launcherPath, JSON.stringify(state, null, 2), { mode: 0o600 });
            if (isWin) restrictWinPathAcl(winCtx, launcherPath);
          } catch (e) {
            fail(1, `无法写入 launcher 状态：${e.message}`);
          }
          if (child.stdout) child.stdout.destroy();
          if (child.stderr) child.stderr.destroy();
          child.removeAllListeners();
          return {
            console_url: `http://${HOST}:${port}/`,
            api_url: `http://${HOST}:${port}/v1`,
            pid: child.pid,
            root,
            port,
            tray: isWin ? false : (args.tray !== false),
            ...(isWin ? {
              creation_time: lock2.creation_time,
              instance_id: lock2.instance_id,
              generation_id: genId || lock2.generation_id || '',
              version: stJson?.version ?? expectedVersion,
              tray_available: false,
              supervisor: false,
              control_pipe: 'reachable',
              note: 'WIN2 手动启停模式（无崩溃自动拉起，将在 WIN3 由 Go Supervisor 提供）',
            } : {}),
          };
        }
      }
    }
    await sleep(HEALTHZ_INTERVAL_MS);
  }
  if (isWin && child.pid) {
    const obs = inspectWinProcess(winCtx, child.pid);
    if (obs.state === 'alive') {
      const { terminateVerifiedWinProcess } = require('./win-ctl.cjs');
      terminateVerifiedWinProcess(winCtx, { pid: child.pid, expected: obs, waitMs: 3000 });
    }
  } else {
    try { child.kill('SIGKILL'); } catch { /* 已退出 */ }
  }
  fail(1, `网关启动超时（${HEALTHZ_TIMEOUT_MS / 1000}s 未通过 /healthz）：\n${readChildOutput()}`.trimEnd());
}

async function cmdStart(args) {
  const out = await startInternal(args);
  process.stdout.write(`${JSON.stringify(out)}\n`);
}

async function cmdStatus(args) {
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  const lock = readJson(path.join(root, 'gateway.lock'));
  if (process.platform === 'win32') {
    const supBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    const supStatus = supBin
      ? callSupervisorCtl({ binPath: supBin, root, action: 'status', timeoutMs: 3000 })
      : { ok: false };
    if (supStatus.ok && supStatus.data) {
      const d = supStatus.data;
      if (d.state === 'stopped' && !d.child_pid) {
        process.stdout.write('stopped\n');
        return;
      }
      const port = Number.isInteger(args.port) ? args.port : (d.port || 9200);
      let payload = {};
      let engines = null;
      if (d.state === 'running' || d.state === 'degraded') {
        const r = await fetchOk(`http://${HOST}:${port}/api/status`, 2000);
        if (r) payload = await r.json().catch(() => ({}));
        try {
          const er = await fetchOk(`http://${HOST}:${port}/api/engines`, 2000);
          if (er) {
            const ev = await er.json();
            engines = Object.entries(ev.engines || {}).map(([id, e]) => ({
              id,
              ownership: e.ownership,
              health: e.health,
              spec_match: e.spec_match ?? 'unknown',
            }));
          }
        } catch { engines = null; }
      }
      process.stdout.write(`${JSON.stringify({
        state: d.state,
        ...payload,
        engines,
        port,
        pid: d.child_pid || null,
        creation_time: d.child_creation_time || null,
        instance_id: d.child_instance_id || null,
        generation_id: d.active_generation_id || null,
        control_pipe: 'reachable',
        supervisor: true,
        supervisor_pid: d.supervisor_pid,
        supervisor_version: d.supervisor_version,
        supervisor_state: d.state,
        desired: d.desired,
        launch_generation: d.launch_generation,
        backoff_level: d.backoff_level,
        next_retry_unix: d.next_retry_unix || null,
        last_error_code: d.last_error_code || null,
        root,
      })}\n`);
      return;
    }

    if (!lock) {
      process.stdout.write('stopped\n');
      return;
    }
    const runtime = pickRuntime(process.platform, process.arch);
    const winCtx = resolveWinCtlContext({ binDir: __dirname, env: process.env, runtime, root });
    if (!winCtx) {
      process.stdout.write(`${JSON.stringify({ state: 'unknown', reason: 'runtime_not_prepared', pid: lock.pid, root })}\n`);
      return;
    }
    const obs = inspectWinProcess(winCtx, lock.pid);
    if (obs.state === 'dead') {
      process.stdout.write('stopped\n');
      return;
    }
    if (obs.state !== 'alive') {
      process.stdout.write(`${JSON.stringify({ state: 'unknown', reason: obs.reason || 'access_denied', pid: lock.pid, root })}\n`);
      return;
    }
    const idCheck = identityMatchesJs(obs, lock, true);
    if (!idCheck.ok) {
      process.stdout.write(`${JSON.stringify({ state: 'stopped', stale_lock: true, reason: idCheck.reason, root })}\n`);
      return;
    }
    const pStatus = winPipeCall(winCtx, {
      root,
      action: 'status',
      target_instance: lock.instance_id || '',
      target_generation: lock.generation_id || '',
      timeout_ms: 4000,
    });
    const port = Number.isInteger(args.port) ? args.port : lock.port;
    const r = await fetchOk(`http://${HOST}:${port}/api/status`, 2000);
    if (!r && (!pStatus || !pStatus.ok)) {
      process.stdout.write('stopped\n');
      return;
    }
    const payload = r ? await r.json().catch(() => ({})) : {};
    let engines = null;
    try {
      const er = await fetchOk(`http://${HOST}:${port}/api/engines`, 2000);
      if (er) {
        const ev = await er.json();
        engines = Object.entries(ev.engines || {}).map(([id, e]) => ({
          id,
          ownership: e.ownership,
          health: e.health,
          spec_match: e.spec_match ?? 'unknown',
        }));
      }
    } catch { engines = null; }
    process.stdout.write(`${JSON.stringify({
      state: (pStatus && pStatus.ok && pStatus.state) ? pStatus.state : 'running',
      ...payload,
      engines,
      port,
      pid: lock.pid,
      creation_time: obs.creation_time,
      instance_id: (pStatus && pStatus.ok ? pStatus.instance_id : lock.instance_id) || null,
      generation_id: (pStatus && pStatus.ok ? pStatus.generation_id : lock.generation_id) || null,
      control_pipe: (pStatus && pStatus.ok) ? 'reachable' : 'unreachable',
      supervisor: false,
      root,
    })}\n`);
    return;
  }

  if (!lock || !pidAlive(lock.pid)) {
    process.stdout.write('stopped\n');
    return;
  }
  const port = Number.isInteger(args.port) ? args.port : lock.port;
  const r = await fetchOk(`http://${HOST}:${port}/api/status`, 2000);
  if (!r) {
    process.stdout.write('stopped\n');
    return;
  }
  const payload = await r.json();
  // Q04 D3：引擎摘要投影（/api/engines 开放读面——无新增门禁，凭据不扩散；
  // best-effort：读失败 engines=null 不影响网关级 state 语义）
  let engines = null;
  try {
    const er = await fetchOk(`http://${HOST}:${port}/api/engines`, 2000);
    if (er) {
      const ev = await er.json();
      engines = Object.entries(ev.engines || {}).map(([id, e]) => ({
        id,
        ownership: e.ownership,
        health: e.health,
        spec_match: e.spec_match ?? 'unknown',
      }));
    }
  } catch { engines = null; }
  process.stdout.write(`${JSON.stringify({ state: 'running', ...payload, engines, port, pid: lock.pid, root })}\n`);
}

async function stopInternal(args, { allowForce = true, graceMs = STOP_GRACE_MS } = {}) {
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  if (process.platform === 'win32') {
    const supBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    const supHs = supBin
      ? callSupervisorCtl({ binPath: supBin, root, action: 'handshake', timeoutMs: 1500 })
      : { ok: false };
    if (supHs.ok) {
      const prevSt = callSupervisorCtl({ binPath: supBin, root, action: 'status', timeoutMs: 2500 });
      const prevPid = prevSt.data?.child_pid || null;
      const prevCt = prevSt.data?.child_creation_time || null;
      const prevState = prevSt.data?.state || '';
      const sStop = callSupervisorCtl({
        binPath: supBin,
        root,
        action: 'stop',
        requestId: newRequestId('stop'),
        params: {
          mark_session_stopped: !args._forRestart,
          allow_force: allowForce,
          stop_timeout_ms: graceMs,
        },
        timeoutMs: Math.max(10000, graceMs + 8000),
      });
      if (!sStop.ok) {
        return {
          ok: false,
          code: sStop.error || 'supervisor_stop_failed',
          detail: sStop.detail || '',
          pid: prevPid,
          creation_time: prevCt,
        };
      }
      const alreadyStopped = prevState === 'stopped' && !prevPid;
      return {
        ok: true,
        alreadyStopped,
        stopped: true,
        pid: prevPid,
        creation_time: prevCt,
        port: sStop.data?.port ?? null,
        lock_cleared: !fs.existsSync(path.join(root, 'gateway.lock')),
        supervisor: true,
        supervisor_state: sStop.data?.state || 'stopped',
      };
    }

    let runtime;
    try {
      runtime = pickRuntime(process.platform, process.arch);
    } catch (e) {
      return { ok: false, code: 'unsupported_platform', detail: String(e.message) };
    }
    const lock = readJson(path.join(root, 'gateway.lock'));
    if (!lock) {
      fs.rmSync(path.join(root, 'launcher.json'), { force: true });
      return { ok: true, alreadyStopped: true, stopped: true };
    }
    const winCtx = resolveWinCtlContext({ binDir: __dirname, env: process.env, runtime, root });
    if (!winCtx) {
      return {
        ok: false,
        code: 'runtime_not_prepared',
        detail: 'Windows 活动运行时代未就绪，无法核验进程身份与执行安全停机；请先检查 doctor',
      };
    }
    return stopWindowsGateway({
      root,
      graceMs,
      allowForce,
      winCtl: createDefaultWinCtl(winCtx),
      portInUseFn: portInUse,
      isWin: true,
    });
  }

  const lockPath = path.join(root, 'gateway.lock');
  const statePath = path.join(root, 'launcher.json');
  const lock = readJson(lockPath);
  if (!lock || !pidAlive(lock.pid)) {
    fs.rmSync(statePath, { force: true });
    return { ok: true, alreadyStopped: true, stopped: true };
  }
  const state = readJson(statePath);
  if (!state || !state.token || state.token !== lock.token) {
    return {
      ok: false,
      code: 'ownership_unverified',
      detail: `无法核验实例归属（launcher.json 缺失或 token 不匹配，pid ${lock.pid}）；拒绝停止，请用 doctor 检查`,
      pid: lock.pid,
    };
  }
  try { process.kill(lock.pid, 'SIGTERM'); } catch { /* 已退出 */ }
  const deadline = Date.now() + Math.max(200, graceMs);
  while (Date.now() < deadline && pidAlive(lock.pid)) await sleep(200);
  let forced = false;
  if (pidAlive(lock.pid)) {
    if (!allowForce) {
      return {
        ok: false,
        code: 'stop_timeout',
        detail: `优雅停机超时（${graceMs}ms 内未退出，pid ${lock.pid}）；保留原进程现场`,
        pid: lock.pid,
      };
    }
    try { process.kill(lock.pid, 'SIGKILL'); } catch { /* 已退出 */ }
    forced = true;
    await sleep(300);
  }
  fs.rmSync(statePath, { force: true });
  return { ok: true, stopped: true, forced, pid: lock.pid, port: lock.port };
}

async function cmdStop(args) {
  const graceMs = resolveStopGraceMs(args);
  const allowForce = !args['no-force'];
  const res = await stopInternal(args, { allowForce, graceMs });
  if (!res.ok) {
    fail(1, JSON.stringify({ ok: false, error: res.code, detail: res.detail, ...(res.pid ? { pid: res.pid } : {}) }));
  }
  if (res.alreadyStopped) {
    process.stdout.write('stopped\n');
    return;
  }
  process.stdout.write(`${JSON.stringify(res)}\n`);
}

async function cmdRestart(args) {
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  const prevLock = readJson(path.join(root, 'gateway.lock'));
  const prevState = readJson(path.join(root, 'launcher.json'));
  const port = Number.isInteger(args.port) ? args.port : (prevLock?.port ?? prevState?.port ?? 9200);
  const graceMs = resolveStopGraceMs(args);

  if (process.platform === 'win32') {
    const supBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    const supHs = supBin
      ? callSupervisorCtl({ binPath: supBin, root, action: 'handshake', timeoutMs: 1500 })
      : { ok: false };
    if (supHs.ok) {
      const prevSt = callSupervisorCtl({ binPath: supBin, root, action: 'status', timeoutMs: 2500 });
      const prevPid = prevSt.data?.child_pid ?? prevLock?.pid ?? null;
      const prevCt = prevSt.data?.child_creation_time ?? prevLock?.creation_time ?? null;
      const rRes = callSupervisorCtl({
        binPath: supBin,
        root,
        action: 'restart',
        requestId: newRequestId('restart'),
        params: { port, stop_timeout_ms: graceMs },
        timeoutMs: Math.max(40000, graceMs + 35000),
      });
      if (!rRes.ok) {
        fail(1, JSON.stringify({
          ok: false,
          restarted: false,
          error: rRes.error || 'supervisor_restart_failed',
          detail: rRes.detail || '',
          previous_pid: prevPid,
          previous_creation_time: prevCt,
        }));
      }
      const d = rRes.data || {};
      process.stdout.write(`${JSON.stringify({
        console_url: `http://${HOST}:${d.port || port}/`,
        api_url: `http://${HOST}:${d.port || port}/v1`,
        pid: d.child_pid,
        creation_time: d.child_creation_time,
        instance_id: d.child_instance_id,
        generation_id: d.active_generation_id,
        version: d.running_version,
        root,
        port: d.port || port,
        tray: false,
        supervisor: true,
        supervisor_pid: d.supervisor_pid,
        launch_generation: d.launch_generation,
        restarted: true,
        previous_pid: prevPid,
        previous_creation_time: prevCt,
      })}\n`);
      return;
    }
  }

  // restart 严格先验归属、优雅排空停净旧代，任一阶段失败立即报告原状态并禁止另起第二实例（AC-32d）
  const stopRes = await stopInternal({ ...args, _forRestart: true }, { allowForce: false, graceMs });
  if (!stopRes.ok) {
    fail(1, JSON.stringify({
      ok: false,
      restarted: false,
      error: stopRes.code,
      detail: stopRes.detail,
      previous_pid: prevLock?.pid ?? null,
      previous_creation_time: prevLock?.creation_time ?? null,
    }));
  }

  const startRes = await startInternal({ ...args, port });
  process.stdout.write(`${JSON.stringify({
    ...startRes,
    restarted: true,
    previous_pid: stopRes.pid ?? prevLock?.pid ?? null,
    previous_creation_time: stopRes.creation_time ?? prevLock?.creation_time ?? null,
  })}\n`);
}

function cmdSupervisor(sub, args) {
  if (process.platform !== 'win32') {
    fail(2, JSON.stringify({
      ok: false,
      error: 'windows_only',
      detail: 'atlasfabric supervisor 子命令仅用于 Windows Go Supervisor 托管环境',
    }));
  }
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  const binPath = resolveAvailableSupervisorBin({ binDir: __dirname, root });
  const statePath = path.join(root, 'state', 'supervisor-state.json');

  if (sub === 'status') {
    const res = binPath
      ? callSupervisorCtl({ binPath, root, action: 'status', timeoutMs: 3000 })
      : { ok: false, error: 'supervisor_binary_missing' };
    if (res.ok && res.data) {
      process.stdout.write(`${JSON.stringify({ ok: true, running: true, ...res.data }, null, 2)}\n`);
      return;
    }
    const persisted = readJson(statePath);
    process.stdout.write(`${JSON.stringify({
      ok: true,
      running: false,
      root,
      state: persisted?.state ?? 'stopped',
      desired: persisted?.desired ?? 'stopped',
      launch_generation: persisted?.launch_generation ?? 0,
      backoff_level: persisted?.backoff_level ?? 0,
      failure_window_count: Array.isArray(persisted?.failure_times_unix) ? persisted.failure_times_unix.length : 0,
      last_error_code: persisted?.last_error_code ?? null,
      maintenance_job_id: persisted?.maintenance_job_id ?? null,
      persisted_state_present: Boolean(persisted),
    }, null, 2)}\n`);
    return;
  }

  if (sub === 'logs') {
    const lines = Number.isInteger(Number(args.lines)) && Number(args.lines) > 0 ? Number(args.lines) : 50;
    const res = binPath
      ? callSupervisorCtl({ binPath, root, action: 'logs', params: { lines }, timeoutMs: 3000 })
      : { ok: false };
    if (res.ok && res.data) {
      process.stdout.write(`${JSON.stringify({ ok: true, running: true, ...res.data }, null, 2)}\n`);
      return;
    }
    const logPath = path.join(root, 'logs', 'supervisor.log');
    let tail = [];
    if (fs.existsSync(logPath)) {
      const all = fs.readFileSync(logPath, 'utf8').split(/\r?\n/).filter(Boolean);
      tail = all.slice(-lines).map(redactSecrets);
    }
    process.stdout.write(`${JSON.stringify({ ok: true, running: false, log_path: logPath, lines: tail }, null, 2)}\n`);
    return;
  }

  if (sub === 'reset') {
    const res = binPath
      ? callSupervisorCtl({ binPath, root, action: 'reset', requestId: newRequestId('reset'), timeoutMs: 5000 })
      : { ok: false, error: 'supervisor_not_running' };
    if (res.ok && res.data) {
      process.stdout.write(`${JSON.stringify({ ok: true, running: true, ...res.data }, null, 2)}\n`);
      return;
    }
    if (res.error === 'reset_rejected') {
      fail(1, JSON.stringify({ ok: false, error: res.error, detail: res.detail }));
    }
    // 宿主未运行时离线清理持久化失败窗口（仍严禁清除 maintenance 或 recovery_required）
    const persisted = readJson(statePath);
    if (!persisted) {
      process.stdout.write(`${JSON.stringify({ ok: true, running: false, state: 'stopped', detail: '无待重置故障窗口' }, null, 2)}\n`);
      return;
    }
    if (persisted.state === 'maintenance' || persisted.state === 'recovery_required') {
      fail(1, JSON.stringify({ ok: false, error: `reset_forbidden_in_${persisted.state}`, detail: `状态 ${persisted.state} 禁止由 reset 清除` }));
    }
    persisted.state = 'stopped';
    persisted.desired = 'stopped';
    persisted.backoff_level = 0;
    persisted.failure_times_unix = [];
    persisted.next_retry_unix = 0;
    persisted.updated_at = new Date().toISOString();
    const tmp = `${statePath}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, `${JSON.stringify(persisted, null, 2)}\n`, { mode: 0o600 });
    fs.renameSync(tmp, statePath);
    process.stdout.write(`${JSON.stringify({
      ok: true,
      running: false,
      state: persisted.state,
      last_error_code: persisted.last_error_code || null,
      detail: '离线故障窗口已清空，等待显式 atlasfabric start',
    }, null, 2)}\n`);
    return;
  }

  if (sub === 'shutdown') {
    const res = binPath
      ? callSupervisorCtl({ binPath, root, action: 'shutdown', requestId: newRequestId('shutdown'), timeoutMs: 8000 })
      : { ok: false, error: 'supervisor_binary_missing' };
    if (!res.ok && (res.error === 'supervisor_not_running' || res.error === 'supervisor_binary_missing')) {
      // 只读/幂等：宿主本未运行时绝不唤醒
      process.stdout.write(`${JSON.stringify({ ok: true, running: false, already_stopped: true, root }, null, 2)}\n`);
      return;
    }
    if (!res.ok) {
      fail(1, JSON.stringify({
        ok: false,
        error: res.error || 'supervisor_shutdown_failed',
        detail: res.detail || '',
        ...(res.data ? { state: res.data.state, child_pid: res.data.child_pid || null } : {}),
      }));
    }
    // 等待宿主管道关闭与退出收敛（最多 5s）
    const deadline = Date.now() + 5000;
    let stillRunning = true;
    while (Date.now() < deadline) {
      const probe = callSupervisorCtl({ binPath, root, action: 'handshake', timeoutMs: 500 });
      if (!probe.ok) {
        stillRunning = false;
        break;
      }
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 120);
    }
    if (stillRunning) {
      fail(1, JSON.stringify({ ok: false, error: 'supervisor_shutdown_timeout', detail: '宿主 5s 内未释放控制管道' }));
    }
    process.stdout.write(`${JSON.stringify({ ok: true, shutdown: true, running: false, root }, null, 2)}\n`);
    return;
  }

  fail(2, '用法：atlasfabric supervisor <status|logs|reset|shutdown> [--root R] [--lines N]');
}

function cmdAutostart(sub, args) {
  if (process.platform !== 'win32') {
    fail(2, JSON.stringify({
      ok: false,
      error: 'windows_only',
      detail: 'atlasfabric autostart 子命令用于 Windows 当前用户登录触发计划任务管理',
    }));
  }
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  const port = Number.isInteger(args.port) ? args.port : 9200;

  if (sub === 'enable') {
    const runtime = pickRuntime(process.platform, process.arch);
    let py;
    try {
      py = resolvePython({ binDir: __dirname, env: process.env, runtime, root });
    } catch (e) {
      fail(1, JSON.stringify({ ok: false, error: 'runtime_prepare_failed', detail: String(e.message || e) }));
    }
    const gwDir = py.gatewayDir || gatewaySourceDir({ binDir: __dirname, runtime, root });
    const winCtx = { pyPath: py.path, gwDir, generationId: py.generationId || '' };
    const staged = ensureSupervisorBinary({ binDir: __dirname, root, winCtx });
    const r = spawnSync(staged.binPath, ['autostart', 'enable', '--root', root, '--port', String(port), '--exe', staged.binPath], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 20000,
    });
    if (r.stdout && r.stdout.trim()) process.stdout.write(`${r.stdout.trim()}\n`);
    else if (r.stderr && r.stderr.trim()) process.stderr.write(`${r.stderr.trim()}\n`);
    process.exit(r.status ?? 1);
  }

  if (sub === 'disable' || sub === 'status') {
    const binPath = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    if (!binPath) {
      if (sub === 'status') {
        process.stdout.write(`${JSON.stringify({ ok: true, enabled: false, task_registered: false, root }, null, 2)}\n`);
        return;
      }
      fail(1, JSON.stringify({ ok: false, error: 'supervisor_binary_missing', root }));
    }
    const r = spawnSync(binPath, ['autostart', sub, '--root', root], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 15000,
    });
    if (r.stdout && r.stdout.trim()) process.stdout.write(`${r.stdout.trim()}\n`);
    else if (r.stderr && r.stderr.trim()) process.stderr.write(`${r.stderr.trim()}\n`);
    process.exit(r.status ?? 1);
  }

  fail(2, '用法：atlasfabric autostart <enable|status|disable> [--root R] [--port N]');
}

function cmdWindowsTray(args) {
  guardWindowsRootAmbiguity(args);
  const root = resolveRoot(args, process.env);
  const binPath = resolveAvailableSupervisorBin({ binDir: __dirname, root });
  if (!binPath) {
    process.stdout.write(`${JSON.stringify({ ok: true, available: false, reason: 'supervisor_binary_missing' })}\n`);
    return;
  }
  if (args.quit || args._[0] === 'quit') {
    const r = spawnSync(binPath, ['tray-quit', '--root', root], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 8000,
    });
    if (r.stdout && r.stdout.trim()) process.stdout.write(`${r.stdout.trim()}\n`);
    process.exit(r.status ?? 0);
  }
  const port = Number.isInteger(args.port) ? args.port : (readJson(path.join(root, 'gateway.lock'))?.port ?? 9200);
  const trayArgs = ['tray', '--root', root, '--port', String(port)];
  if (args['smoke-exit-ms']) trayArgs.push('--smoke-exit-ms', String(args['smoke-exit-ms']));
  const r = spawnSync(binPath, trayArgs, {
    encoding: 'utf8',
    windowsHide: true,
    timeout: 60000,
  });
  if (r.stdout && r.stdout.trim()) process.stdout.write(`${r.stdout.trim()}\n`);
  else if (r.stderr && r.stderr.trim()) process.stderr.write(`${r.stderr.trim()}\n`);
  process.exit(r.status ?? 0);
}

function redactProxyEnvUri(raw) {
  if (!raw || typeof raw !== 'string') return null;
  const s = raw.trim();
  if (!s) return null;
  try {
    const u = new URL(s);
    return `${u.protocol}//${u.hostname}${u.port ? ':' + u.port : ''}`;
  } catch {
    return '[invalid]';
  }
}

function readSavedNetworkSummary(root) {
  const p = path.join(root, 'network.json');
  if (!fs.existsSync(p)) {
    return { exists: false, revision: 0, mode: 'direct', credential_set: false, ca_bundle: null, provider_overrides: 0 };
  }
  const j = readJson(p);
  if (!j || typeof j !== 'object') {
    return { exists: true, valid: false, error: 'config_invalid' };
  }
  const pr = (j.proxy && typeof j.proxy === 'object') ? j.proxy : {};
  const provs = (j.providers && typeof j.providers === 'object') ? j.providers : {};
  return {
    exists: true,
    valid: true,
    revision: Number.isInteger(j.revision) ? j.revision : 0,
    mode: typeof pr.mode === 'string' ? pr.mode : 'direct',
    http: redactProxyEnvUri(pr.http),
    https: redactProxyEnvUri(pr.https),
    ca_bundle: typeof pr.ca_bundle === 'string' ? pr.ca_bundle : null,
    credential_set: Boolean(pr.credential_ref),
    provider_overrides: Object.keys(provs).length,
  };
}

async function cmdDoctor(args) {
  const root = resolveRoot(args, process.env);
  let runtime = null;
  let runtimeError = null;
  try {
    runtime = pickRuntime(process.platform, process.arch);
  } catch (e) {
    runtimeError = String(e.message);
  }
  const py = describePython({ binDir: __dirname, env: process.env, runtime, root });
  const lock = readJson(path.join(root, 'gateway.lock'));
  const port = Number.isInteger(args.port) ? args.port : 9200;
  const winActive = isWindowsRuntime(runtime) ? readActiveGeneration(root) : null;
  const winAmb = detectWindowsRootAmbiguity(args, process.env);
  const winCtx = (process.platform === 'win32' && fs.existsSync(root))
    ? resolveWinCtlContext({ binDir: __dirname, env: process.env, runtime, root })
    : null;
  let lockInfo = { present: false };
  let winControlPipe = null;
  if (lock) {
    if (process.platform === 'win32') {
      const obs = winCtx ? inspectWinProcess(winCtx, lock.pid) : { state: 'unknown', reason: 'runtime_not_prepared' };
      const idMatch = obs.state === 'alive' ? identityMatchesJs(obs, lock, true) : { ok: false, reason: obs.state };
      lockInfo = {
        present: true,
        pid: lock.pid,
        port: lock.port,
        creation_time: lock.creation_time ?? null,
        holder_state: obs.state,
        holder_alive: obs.state === 'alive' && idMatch.ok,
        identity_match: idMatch.ok,
        identity_reason: idMatch.reason,
      };
      if (winCtx && obs.state === 'alive' && idMatch.ok) {
        const ps = winPipeCall(winCtx, {
          root,
          action: 'status',
          target_instance: lock.instance_id || '',
          target_generation: lock.generation_id || '',
          timeout_ms: 3000,
        });
        winControlPipe = ps && ps.ok
          ? { reachable: true, state: ps.state, instance_id: ps.instance_id, generation_id: ps.generation_id }
          : { reachable: false, error: ps?.error || 'unreachable' };
      }
    } else {
      lockInfo = { present: true, pid: lock.pid, port: lock.port, holder_alive: pidAlive(lock.pid) };
    }
  }
  const winRootAcl = process.platform === 'win32'
    ? (!fs.existsSync(root)
        ? { state: 'not_created', secure: true, issues: [], remediation: [] }
        : (winCtx ? auditWinRootAcl(winCtx, root) : { state: 'unchecked_runtime_not_prepared', secure: null, issues: [], remediation: [] }))
    : null;

  const winSupDiag = (() => {
    if (process.platform !== 'win32') return null;
    if (!fs.existsSync(root)) return { running: false, state: 'not_created' };
    const supBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    if (supBin) {
      const st = callSupervisorCtl({ binPath: supBin, root, action: 'status', timeoutMs: 2000 });
      if (st.ok && st.data) return { running: true, ...st.data };
    }
    const persisted = readJson(path.join(root, 'state', 'supervisor-state.json'));
    return {
      running: false,
      state: persisted?.state ?? 'stopped',
      desired: persisted?.desired ?? 'stopped',
      last_error_code: persisted?.last_error_code ?? null,
    };
  })();

  const winAutostartDiag = (() => {
    if (process.platform !== 'win32') return null;
    if (!fs.existsSync(root)) return { enabled: false, task_registered: false };
    const supBin = resolveAvailableSupervisorBin({ binDir: __dirname, root });
    if (!supBin) return { enabled: false, task_registered: false };
    const r = spawnSync(supBin, ['autostart', 'status', '--root', root], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 8000,
    });
    try {
      if (r.status === 0 && r.stdout && r.stdout.trim()) return JSON.parse(r.stdout.trim());
    } catch { /* fallback */ }
    return { enabled: false, task_registered: false };
  })();

  const out = {
    installed_version: readJson(PACKAGE_MANIFEST)?.version ?? null,
    platform: process.platform,
    arch: process.arch,
    runtime,
    runtime_error: runtimeError,
    python: { path: py.path, source: py.source, ...(py.generation_id ? { generation_id: py.generation_id } : {}) },
    gateway_source: gatewaySourceDir({ binDir: __dirname, runtime, root }),
    root: { path: root, present: fs.existsSync(root), ...(winAmb.ambiguous ? { ambiguous_candidates: winAmb.candidates } : {}) },
    lock: lockInfo,
    default_port: port,
    default_port_in_use: await portInUse(port),
    runtime_marker_version: runtimeMarkerVersion({ root, runtime }), // Q13 T3（C2）：显式版本戳
    ...(process.platform === 'win32' ? {
      windows_capability: 'win5_full_native_upgrade',
      capabilities: {
        local_engine: false,
        tray: true,
        autostart: true,
        supervisor: true,
        control_pipe: true,
        upgrade: true,
      },
      active_generation: winActive && winActive.valid
        ? { id: winActive.id, version: winActive.version, digest: winActive.digest }
        : { valid: false, reason: winActive ? winActive.reason : 'unsupported' },
      root_acl: winRootAcl,
      supervisor: winSupDiag,
      autostart: winAutostartDiag,
      ...(winControlPipe ? { control_pipe: winControlPipe } : {}),
    } : {}),
  };
  // Q07（0.1.42 T3b）：网关运行时（lock 持有者存活）→ 只读合并
  // /admin/diagnostics（7 域口径单源）；未运行 → next_step 提示保持
  // 离线探测形态（不伪造空域）。
  // Phase 6 N4（AC-30b/c）：只读网络与代理诊断——明确区分当前终端环境、已保存文件与运行实例快照；
  // 运行实例不可达时固定标记 state="unknown"，严禁从当前终端或文件推断已生效，绝不输出任何凭据。
  const envHttp = process.env.HTTP_PROXY || process.env.http_proxy || '';
  const envHttps = process.env.HTTPS_PROXY || process.env.https_proxy || '';
  const envAll = process.env.ALL_PROXY || process.env.all_proxy || '';
  const envNo = process.env.NO_PROXY || process.env.no_proxy || '';
  out.network = {
    current_shell_env: {
      proxy_mode: (process.env.ATLASFABRIC_PROXY_MODE || '').trim() || null,
      http_proxy: redactProxyEnvUri(envHttp),
      https_proxy: redactProxyEnvUri(envHttps),
      all_proxy: redactProxyEnvUri(envAll),
      no_proxy_set: Boolean(envNo.trim()),
      wildcard_bypass: envNo.trim() === '*',
    },
    saved_config: readSavedNetworkSummary(root),
    running_instance: { state: 'unknown', reason: 'gateway_not_running' },
  };
  if (out.lock.present && out.lock.holder_alive) {
    try {
      const r = await fetch(`http://${HOST}:${out.lock.port}/admin/diagnostics`, { signal: AbortSignal.timeout(5000) });
      if (r.ok) {
        out.gateway_diagnostics = await r.json();
      } else {
        out.gateway_diagnostics_error = `HTTP ${r.status}`;
      }
    } catch (e) {
      out.gateway_diagnostics_error = String(e.message || e);
    }
    try {
      const nr = await fetch(`http://${HOST}:${out.lock.port}/admin/network`, { signal: AbortSignal.timeout(5000) });
      if (nr.ok) {
        const nj = await nr.json();
        out.network.running_instance = {
          state: 'reachable',
          revision: nj.revision,
          config_valid: nj.config_valid,
          effective_mode: nj.runtime?.effective_mode ?? null,
          mode_source: nj.runtime?.mode_source ?? null,
          overridden_by: nj.runtime?.overridden_by ?? null,
          restart_required: Boolean(nj.runtime?.restart_required),
          env_snapshot: nj.runtime?.env_snapshot ?? null,
        };
      } else {
        out.network.running_instance = { state: 'unknown', reason: `HTTP ${nr.status}` };
      }
    } catch {
      out.network.running_instance = { state: 'unknown', reason: 'unreachable' };
    }
  } else if (!out.lock.present) {
    out.next_step = '网关未运行——atlasfabric start 起服后重跑 doctor（运行时将合并 /admin/diagnostics 7 域诊断）';
  }
  process.stdout.write(`${JSON.stringify(out, null, 2)}\n`);
}

// 终审 I16：init / config 子命令直通 python 侧（stdio 继承、退出码透传）。
// 这些子命令不伺服端口，无需 lock/healthz 语义；--root 从原始 argv 提取。
function cmdPythonPassthrough(pythonArgs, rest) {
  let runtime;
  try {
    runtime = pickRuntime(process.platform, process.arch);
  } catch (e) {
    fail(2, String(e.message));
  }
  const ri = rest.indexOf('--root');
  const root = resolveRoot({ root: ri >= 0 ? rest[ri + 1] : undefined },
    process.env);
  let py;
  try {
    py = resolvePython({ binDir: __dirname, env: process.env, runtime, root });
  } catch (e) {
    fail(2, String(e.message));
  }
  const gwDir = py.gatewayDir || gatewaySourceDir({ binDir: __dirname, runtime, root });
  const env = isWindowsRuntime(runtime)
    ? buildWinPythonEnv(process.env, gwDir)
    : { ...process.env, PYTHONPATH: gwDir, PYTHONSAFEPATH: '1' };
  const r = spawnSync(py.path, pythonArgs, {
    stdio: 'inherit',
    env,
  });
  process.exit(r.status ?? 1);
}

function isManagedInstanceAlive(root, lock, launcher = null) {
  if (!lock || !Number.isInteger(lock.pid) || lock.pid <= 0) return false;
  if (process.platform === 'win32') {
    const runtime = pickRuntime(process.platform, process.arch);
    const winCtx = resolveWinCtlContext({ binDir: __dirname, env: process.env, runtime, root });
    if (!winCtx) return false;
    const obs = inspectWinProcess(winCtx, lock.pid);
    if (obs.state !== 'alive') return false;
    const expected = {
      pid: lock.pid,
      creation_time: (launcher && launcher.creation_time) ?? lock.creation_time,
      sid: (launcher && launcher.sid) ?? lock.sid,
      exe_path: (launcher && launcher.exe_path) ?? lock.exe_path,
    };
    return identityMatchesJs(obs, expected, true).ok;
  }
  return pidAlive(lock.pid);
}

async function cmdUpgradeCheck(args) {
  const root = resolveRoot(args, process.env);
  const lock = readJson(path.join(root, 'gateway.lock'));
  const launcher = readJson(path.join(root, 'launcher.json'));
  const port = args.port ?? lock?.port;
  if (!Number.isInteger(port) || !isManagedInstanceAlive(root, lock, launcher) || port !== lock.port || port < 1 || port > 65535) {
    fail(1, '升级检查需要本数据根的网关运行中；请先用 doctor 核对');
  }
  const origin = `http://${HOST}:${port}`;
  const status = await fetchOk(`${origin}/api/status`, 2000);
  const live = status ? await status.json() : null;
  if (!live?.root || fs.realpathSync(live.root) !== fs.realpathSync(root)) {
    fail(1, '运行实例归属不明；请先用 doctor 核对');
  }
  const deadline = Date.now() + 10000;
  const readReport = async (action, method) => {
    const response = await fetch(`${origin}/admin/upgrade/${action}`, {
      method,
      signal: AbortSignal.timeout(Math.max(1, deadline - Date.now())),
    });
    if (response.status === 404) {
      const installed = readJson(PACKAGE_MANIFEST)?.version ?? null;
      const runtime = runtimeMarkerVersion({ root, runtime: pickRuntime(process.platform, process.arch) });
      return {
        installed, running: live.version ?? null, runtime, latest: null,
        stale: true, checking: false, eligible: false,
        restart_required: Boolean(installed && live.version && installed !== live.version),
        blockers: ['running_gateway_upgrade_status_unavailable'],
      };
    }
    if (!response.ok) fail(1, `升级检查不可用：HTTP ${response.status}`);
    return response.json();
  };
  let report = await readReport('check', 'POST');
  while (report.checking && Date.now() < deadline - 250) {
    await sleep(250);
    report = await readReport('status', 'GET');
  }
  process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
}

// U3 · T-08 断线续查：CLI 同源查询——直接读任务目录（<root>/upgrade-jobs），
// 不经网关（网关切换/离线期间仍可查，旧版回退后的本地查询指引同源）。
function cmdUpgradeStatus(args) {
  const root = resolveRoot(args, process.env);
  const jobsDir = path.join(root, 'upgrade-jobs');
  let job = null;
  if (args.job) {
    job = listJobs(jobsDir).find((j) => j.jobId === args.job) ?? null;
    if (!job) {
      fail(1, `任务未知或不在册：${args.job}（任务目录 ${jobsDir}）\n`
        + '指引：atlasfabric upgrade check 核对候选；atlasfabric upgrade status --latest 查最近任务');
    }
  } else {
    // 缺省与 --latest 同形：最近一个任务（断线续查找回同一任务的主路径）。
    job = listJobs(jobsDir)[0] ?? null;
    if (!job) {
      fail(1, `尚无在册升级任务（任务目录 ${jobsDir}）\n`
        + '指引：atlasfabric upgrade check 核对候选与前置条件');
    }
  }
  process.stdout.write(`${JSON.stringify(jobSnapshot(job), null, 2)}\n`);
}

// U3 · T-08：计划绑定入口——事实收集→evidence 校验→计划持久化→缓存材料
// 就位。材料路径只来自本地 CLI 参数（HTTP 写口拒绝任意路径）；确认串=计划
// 标识（D1：绑定精确目标版本与摘要）；实例凭据仅进 digest，零明文。
function observedFacts(args, plan = null) {
  const { createHash } = require('node:crypto');
  const { packagedVersion } = require('./lib.cjs');
  const sha = (file) => createHash('sha256').update(fs.readFileSync(file)).digest('hex');
  const root = resolveRoot(args, process.env);
  const launcher = readJson(path.join(root, 'launcher.json'));
  const lock = readJson(path.join(root, 'gateway.lock'));
  // 实例归属双源核验（安全复审）：launcher.json 与 gateway.lock 必须同源
  // （pid/port/token 逐一相符）且记录进程仍在——单文件伪造不足以冒充实例。
  if (!launcher || !Number.isInteger(launcher.pid) || !Number.isInteger(launcher.port) || !launcher.token
      || !lock || launcher.pid !== lock.pid || launcher.port !== lock.port
      || launcher.token !== lock.token || !isManagedInstanceAlive(root, lock, launcher)) {
    fail(4, `缺少可验证的运行实例归属：${root}/launcher.json 与 gateway.lock 不一致或进程不在（网关须在运行）`);
  }
  const prefix = args.prefix ?? (() => {
    // --workspaces=false：monorepo 检出内运行时 npm 拒答 workspace 语境的
    // prefix 查询；cwd 带回主目录双保险；Windows 走 spawnNpmSync（零 shell）。
    const { spawnNpmSync } = require('./upgrade-win.cjs');
    const r = spawnNpmSync(['config', 'get', 'prefix', '--workspaces=false'],
      { encoding: 'utf8', cwd: os.homedir() });
    if (r.status !== 0 || !r.stdout || !r.stdout.trim()) fail(4, '无法取得 npm 全局前缀（npm config get prefix）');
    return r.stdout.trim();
  })();
  return {
    // apply 时绑定事实取自计划（sha 不重复取证——缓存材料完整性
    // 由 rehearse 摘要核验兜底）；live 漂移（版本/前缀/实例）即时校验拒绝。
    sourceVersion: packagedVersion(__dirname),
    targetVersion: plan ? plan.facts.targetVersion : args['target-version'],
    sourceSha256: plan ? plan.facts.sourceSha256 : sha(args['source-tgz']),
    targetSha256: plan ? plan.facts.targetSha256 : sha(args['target-tgz']),
    platform: `${process.platform}-${process.arch}`, // evidence 白名单校验（linux-x64/darwin-arm64）
    prefix: path.resolve(prefix),
    root: fs.realpathSync(root),
    instance: { pid: launcher.pid, port: launcher.port, token: launcher.token },
  };
}

function cmdUpgradePlan(args) {
  for (const key of ['target-version', 'source-tgz', 'target-tgz']) {
    if (!args[key]) fail(2, `upgrade plan 需要 --${key}`);
  }
  const { createPlan } = require('./upgrade-plan.cjs');
  const { savePlan } = require('./upgrade-registry.cjs');
  const root = resolveRoot(args, process.env);
  const jobsDir = path.join(root, 'upgrade-jobs');
  let plan;
  try {
    plan = createPlan(observedFacts(args));
  } catch (e) {
    fail(4, String(e.message));
  }
  savePlan(jobsDir, plan);
  // 缓存材料就位：rehearse 按版本+摘要切片命名取材（复制不移动——原件留给操作者）
  const cache = path.join(jobsDir, 'cache');
  fs.mkdirSync(cache, { recursive: true });
  for (const [ver, dig, file] of [
    [plan.facts.sourceVersion, plan.facts.sourceSha256, args['source-tgz']],
    [plan.facts.targetVersion, plan.facts.targetSha256, args['target-tgz']]]) {
    fs.copyFileSync(file, path.join(cache, `atlaswork-atlasfabric-${ver}-${dig.slice(0, 12)}.tgz`));
  }
  process.stdout.write(`${JSON.stringify({
    plan_id: plan.id,
    confirmation: plan.id, // D1：确认串=计划标识重放
    expires_at: plan.expiresAt,
    source: { version: plan.facts.sourceVersion, sha256: plan.facts.sourceSha256 },
    target: { version: plan.facts.targetVersion, sha256: plan.facts.targetSha256 },
    platform: plan.facts.platform, prefix: plan.facts.prefix, root: plan.facts.root,
    maintenance_impact: '升级期间网关排空停服，控制台断开；终态后新网关自动接管，数据整代备份于任务目录',
    real_call_default: false,
  }, null, 2)}\n`);
}

function cmdUpgradeApply(args) {
  for (const key of ['plan', 'confirm', 'idempotency-key']) {
    if (!args[key]) fail(2, `upgrade apply 需要 --${key}`);
  }
  const { loadPlan } = require('./upgrade-registry.cjs');
  const { createJob } = require('./upgrade-jobs.cjs');
  const { runJob } = require('./upgrade-worker.cjs');
  const { jobSnapshot } = require('./upgrade-registry.cjs');
  const root = resolveRoot(args, process.env);
  const jobsDir = path.join(root, 'upgrade-jobs');
  const plan = loadPlan(jobsDir, args.plan);
  if (!plan) fail(4, `计划未知或已过期：${args.plan}（任务目录 ${jobsDir}）`);
  let job;
  try {
    job = createJob(jobsDir, plan, args.confirm, args['idempotency-key'], observedFacts(args, plan));
  } catch (e) {
    fail(4, String(e.message));
  }
  if (args.handoff) {
    // 交接模式：同步在册（含校验）后 detached 交接 worker（监督服务/网关受理面共用）
    process.stdout.write(`${JSON.stringify({ job_id: job.jobId })}\n`);
    const child = spawn(process.execPath,
      [path.join(__dirname, 'upgrade-worker.cjs'), '--job', job.jobId, '--jobs-dir', jobsDir],
      { detached: true, windowsHide: true, stdio: 'ignore' });
    child.unref();
    return;
  }
  let out;
  try {
    out = runJob({ jobsDir, jobId: job.jobId });
  } catch (e) {
    fail(1, `升级执行失败：${e && e.message ? e.message : e}`);
  }
  process.stdout.write(`${JSON.stringify(jobSnapshot(out.job), null, 2)}\n`);
  process.exit(out.exit);
}

// 账本边界脱敏（与 gateway upgrade_verify._redact 同形——上游错误文本可能
// 回显凭据形态串，入 stderr/账本前统一抹除）。
function redactSecrets(text) {
  return String(text)
    .replace(/sk-[A-Za-z0-9._-]{6,}/g, '[REDACTED]')
    .replace(/Bearer\s+\S+/g, 'Bearer [REDACTED]')
    .replace(/[A-Fa-f0-9]{32,}/g, '[REDACTED]');
}

// 复核目标身份核验（安全复审：向"本实例"发送密钥前 fail-closed）——
// launcher.json × gateway.lock 双源相符 + 持锁进程存活 + /api/status.root
// 归属所选数据根。任何一项不符即拒（陈旧锁/端口复用冒充面）。
function assertVerifyTargetIdentity(root, lock) {
  const launcher = readJson(path.join(root, 'launcher.json'));
  if (!launcher || launcher.pid !== lock.pid || launcher.port !== lock.port
      || launcher.token !== lock.token || !isManagedInstanceAlive(root, lock, launcher)) {
    fail(1, '实例归属核验失败：launcher.json 与 gateway.lock 不一致或进程不在——拒绝发送凭据');
  }
  return true;
}

// U3 · T-09（D3）客户端复核：默认合成验证（零外部模型调用——healthz +
// /api/status 版本对 + pools dry-run 零副作用选择）；--real 走授权面
// （网关单次消费账本）后对本实例发无工具、max_tokens=1 的短请求并回写
// 结果。stdout 只输出结果 JSON，人类诊断全部走 stderr（不污染 JSON）。
async function cmdUpgradeVerify(args) {
  if (!args.job) fail(2, 'upgrade verify 需要 --job <id>');
  const root = resolveRoot(args, process.env);
  const lock = readJson(path.join(root, 'gateway.lock'));
  if (!Number.isInteger(lock?.port) || lock.port < 1 || lock.port > 65535) {
    fail(1, '复核需要本数据根的网关运行中（gateway.lock 缺失或不完整）');
  }
  const base = `http://127.0.0.1:${lock.port}`; // D3：确认实际 base URL 指向本实例
  // 发送任何凭据前先核验对端身份（含 /api/status.root 归属所选数据根）
  assertVerifyTargetIdentity(root, lock);
  const timeoutMs = Number(args['timeout-ms']) || 30000;
  const job = readJson(path.join(root, 'upgrade-jobs', `job-${args.job}.json`));
  if (!job) fail(1, `任务未知或不在册：${args.job}`);
  const jget = async (p, opts = {}) => {
    const r = await fetch(`${base}${p}`, { signal: AbortSignal.timeout(timeoutMs), ...opts });
    return r;
  };
  // 密码学面：HMAC 挑战（/admin/instance/proof）——只有持有锁 token 的
  // 受管实例能给出正确签名；自报 root 的冒充者（陈旧锁/端口复用）在此
  // fail-closed，凭据零出站。
  {
    const nonce = require('node:crypto').randomBytes(16).toString('hex');
    let proof = null;
    try {
      const pr = await jget(`/admin/instance/proof?nonce=${nonce}`);
      proof = (await pr.json()).proof ?? null;
    } catch (e) {
      fail(1, `实例身份挑战不可达：${e && e.message ? e.message : e}`);
    }
    const { createHmac, timingSafeEqual } = require('node:crypto');
    const expected = createHmac('sha256', lock.token).update(nonce).digest('hex');
    const a = Buffer.from(String(proof ?? ''), 'utf8');
    const b = Buffer.from(expected, 'utf8');
    if (a.length !== b.length || !timingSafeEqual(a, b)) {
      fail(1, '实例身份挑战失败（对端非受管实例）——拒绝发送凭据');
    }
  }
  let live = null;
  try {
    live = await (await jget('/api/status')).json();
  } catch (e) {
    fail(1, `实例归属核验不可达：${e && e.message ? e.message : e}`);
  }
  if (!live?.root) {
    fail(1, '运行实例归属不明（/api/status 无 root）——拒绝发送凭据');
  }
  try {
    if (fs.realpathSync(live.root) !== fs.realpathSync(root)) {
      fail(1, '运行实例归属不明（/api/status.root 与所选数据根不符）——拒绝发送凭据');
    }
  } catch {
    fail(1, '运行实例归属不明（/api/status.root 无法解析为实路径）——拒绝发送凭据');
  }
  if (!args.real) {
    // 合成验证：零外部模型流量（检查面本身不含任何 /v1 出口请求）
    const checks = { external_calls: 0 };
    let ok = true;
    try {
      const h = await jget('/healthz');
      checks.healthz = h.ok;
      ok = ok && h.ok;
    } catch (e) { checks.healthz = false; ok = false; checks.healthz_err = String(e.message ?? e); }
    try {
      const s = await (await jget('/api/status')).json();
      checks.status_version = s.version ?? null;
      checks.version_match = s.version === job.target?.version;
      ok = ok && checks.version_match === true;
    } catch (e) { checks.version_match = false; ok = false; checks.status_err = String(e.message ?? e); }
    try {
      const d = await (await jget('/admin/pools/dry-run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).json();
      checks.pools_dryrun = typeof d === 'object' && d !== null;
      ok = ok && checks.pools_dryrun;
    } catch (e) { checks.pools_dryrun = false; ok = false; checks.dryrun_err = String(e.message ?? e); }
    const outcome = ok ? 'ok' : 'failed';
    process.stderr.write(`合成验证（零外部调用）：${outcome}\n`);
    process.stdout.write(`${JSON.stringify({ job_id: args.job, mode: 'synthetic', outcome, checks, retry: false }, null, 2)}\n`);
    process.exit(ok ? 0 : 3);
  }
  // 真实验证：授权面（单次消费，网关账本）
  const grantRes = await jget('/admin/upgrade/verify', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: args.job, mode: 'real' }),
  });
  if (grantRes.status === 409) {
    const body = await grantRes.json().catch(() => ({}));
    fail(4, `授权拒绝：${body.detail ?? body.error ?? 'verify_already_consumed'}`);
  }
  if (!grantRes.ok) fail(1, `授权面不可用：HTTP ${grantRes.status}`);
  const grant = await grantRes.json();
  process.stderr.write(`授权已消费（单次）：${grant.grant}\n`);
  // 短请求：无工具、无会话持久化、max_tokens=1、单条用户消息。
  // 密钥来源（安全复审：argv 可被本机进程枚举——优先 env/stdin）：
  // env ATLASFABRIC_VERIFY_KEY > --key-stdin（读全 stdin）> --key（兼容，stderr 提示迁移）。
  let verifyKey = process.env.ATLASFABRIC_VERIFY_KEY ?? '';
  if (!verifyKey && args['key-stdin']) {
    verifyKey = fs.readFileSync(0, 'utf8').trim();
  } else if (!verifyKey && args.key) {
    verifyKey = String(args.key);
    process.stderr.write('提示：--key 经 argv 传密可被本机进程枚举——建议改用 ATLASFABRIC_VERIFY_KEY 或 --key-stdin\n');
  }
  const inferStart = Date.now();
  let outcome = 'failed', reply = null, requestId = null, detail = '';
  try {
    const res = await fetch(`${base}/v1/chat/completions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${verifyKey}` },
      body: JSON.stringify({ model: args.model, max_tokens: 1, messages: [{ role: 'user', content: 'ping' }] }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 429) {
      outcome = 'rate_limited';
      detail = redactSecrets(`外部限流（429）${body?.error?.message ? `：${body.error.message}` : ''}`);
    } else if (!res.ok) {
      outcome = 'failed';
      detail = redactSecrets(`HTTP ${res.status}${body?.error?.message ? `：${body.error.message}` : ''}`);
    } else {
      reply = body?.choices?.[0]?.message?.content ?? null;
      requestId = typeof body?.id === 'string' ? body.id : null;
      if (typeof reply !== 'string') {
        outcome = 'failed';
        detail = '回复形态不符（choices[0].message.content 非字符串）';
      } else {
        outcome = 'ok';
        detail = `耗时 ${Date.now() - inferStart}ms`;
      }
    }
  } catch (e) {
    if (e?.name === 'TimeoutError' || /timeout|abort/i.test(String(e.message ?? e))) {
      outcome = 'timeout'; // 结果未知态：禁止自动补发，单列待复核
      detail = `上游 ${timeoutMs}ms 无响应`;
    } else {
      outcome = 'failed';
      detail = redactSecrets(String(e.message ?? e));
    }
  }
  await jget('/admin/upgrade/verify/outcome', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: args.job, outcome, detail: redactSecrets(detail) }),
  }).catch(() => {});
  process.stderr.write(`真实验证结果：${outcome}（${redactSecrets(detail)}）\n`);
  process.stdout.write(`${JSON.stringify({
    job_id: args.job, mode: 'real', outcome, retry: false,
    ...(reply !== null ? { reply } : {}), ...(requestId ? { request_id: requestId } : {}),
    detail: redactSecrets(detail),
  }, null, 2)}\n`);
  process.exit(outcome === 'ok' ? 0 : 3);
}

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  const args = parseArgs(rest);
  const raw = rest;
  if (cmd === 'start') return cmdStart(args);
  if (cmd === 'status') return cmdStatus(args);
  if (cmd === 'stop') return cmdStop(args);
  if (cmd === 'restart') return cmdRestart(args);
  if (cmd === 'doctor') return cmdDoctor(args);
  if (cmd === 'runtime' && args._.length === 1 && args._[0] === 'prepare') return cmdRuntimePrepare(args);
  if (cmd === 'runtime' && args._.length === 1 && args._[0] === 'verify') return cmdRuntimeVerify(args);
  if (cmd === 'supervisor' && args._.length === 1) return cmdSupervisor(args._[0], args);
  if (cmd === 'autostart' && args._.length === 1) return cmdAutostart(args._[0], args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'check') return cmdUpgradeCheck(args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'status') return cmdUpgradeStatus(args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'plan') return cmdUpgradePlan(args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'apply') return cmdUpgradeApply(args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'verify') return cmdUpgradeVerify(args);
  if (cmd === 'init') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'init', ...raw], raw);
  if (cmd === 'config') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'config', ...raw], raw);
  // 块12 O6 S3：托盘伴侣 CLI（tray=独立托盘/open=打开控制台）——python 侧
  // 同名子命令直通（stdio 继承、退出码透传，与 init/config 同形）。
  if (cmd === 'tray') {
    if (process.platform === 'win32') return cmdWindowsTray(args);
    return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'tray', ...raw], raw);
  }
  if (cmd === 'open') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'open', ...raw], raw);
  if (cmd === 'preset') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'preset', ...raw], raw);
  if (cmd === 'scene') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'scene', ...raw], raw);
  fail(2, '用法：atlasfabric <start|status|stop|restart|doctor|runtime prepare|runtime verify|supervisor status|supervisor logs|supervisor reset|supervisor shutdown|autostart enable|autostart status|autostart disable|init|config|preset|scene|tray|open|upgrade check|upgrade status> [--port N] [--root R] [--no-tray]'
    + '\n（start 缺省随启托盘伴侣；不需要时用 --no-tray 退出；restart 核验归属并排空停净旧代后重启）'
    + '\n（upgrade status [--job <id>|--latest]：离线读取升级任务目录，断线续查同源）');
}

main().catch((e) => fail(1, `启动器内部错误：${e && e.stack ? e.stack : e}`));

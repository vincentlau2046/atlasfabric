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
const { pickRuntime, buildStartArgs, resolvePython, describePython, gatewaySourceDir, consoleIndexPath, runtimeMarkerVersion, resolveRoot } = require('./lib.cjs');

const HOST = '127.0.0.1';
const PACKAGE_MANIFEST = path.resolve(__dirname, '../package.json');
const HEALTHZ_TIMEOUT_MS = 15000;
const HEALTHZ_INTERVAL_MS = 250;
const STOP_GRACE_MS = 10000;

function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--port') out.port = Number(argv[++i]);
    else if (argv[i] === '--root') out.root = argv[++i];
    // 托盘缺省开启：--tray 仍接受（旧脚本兼容，等同缺省）；--no-tray 显式关闭。
    // 两者同给时以靠后的一个为准。
    else if (argv[i] === '--tray') out.tray = true;
    else if (argv[i] === '--no-tray') out.tray = false;
    else out._.push(argv[i]);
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

async function cmdStart(args) {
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
  const gwDir = gatewaySourceDir({ binDir: __dirname, runtime });

  const child = spawn(py.path, buildStartArgs({ root, host: HOST, port, console: consoleIndexPath({ binDir: __dirname }), tray: args.tray }), {
    detached: true,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONPATH: gwDir, PYTHONSAFEPATH: '1',
      ATLASFABRIC_PACKAGE_MANIFEST: PACKAGE_MANIFEST },
  });
  let out = '';
  let errOut = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { errOut += d; });
  child.on('error', (e) => fail(1, `无法启动网关进程（${py.path}）：${e.message}`));
  child.unref();

  const deadline = Date.now() + HEALTHZ_TIMEOUT_MS;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || child.signalCode !== null) {
      fail(child.exitCode || 1, `网关启动失败（exit=${child.exitCode ?? child.signalCode}）：\n${out}${errOut}`.trimEnd());
    }
    const r = await fetchOk(`http://${HOST}:${port}/healthz`, 1000);
    if (r) {
      // healthz 通 ≠ 本子进程成功：同口可能有别的实例在应答（同 root 重入）。
      // 必须核实 gateway.lock 由本子进程持有，否则继续轮询，
      // 让子进程自己的结局（lock busy exit 4 / bind fail exit 3）浮出来。
      let lock = null;
      for (let i = 0; i < 10 && !lock; i++) {
        lock = readJson(path.join(root, 'gateway.lock'));
        if (!lock) await sleep(100);
      }
      if (lock && lock.pid === child.pid) {
        // 归属二次核验（0.1.4）：子进程先拿锁后绑口——bind 失败的子进程会在
        // 拿锁后毫秒级释放并退出 3，首轮 lock 读取可能撞上释放前的窗口。
        // settle 后重读锁（pid+token 须一致），并核 /api/status 的 root 归属
        // （异 root 同口时 healthz 由外部实例应答，其 root 必不同）。
        await sleep(300);
        const lock2 = readJson(path.join(root, 'gateway.lock'));
        const st = await fetchOk(`http://${HOST}:${port}/api/status`, 1000);
        const stRoot = st ? await st.json().then((j) => j?.root).catch(() => null) : null;
        // root 比对带 realpath 兜底（macOS /var→/private/var 类软链差异）
        const sameRoot = stRoot != null && (stRoot === root || (() => {
          try { return fs.realpathSync(stRoot) === fs.realpathSync(root); } catch { return false; }
        })());
        if (lock2 && lock2.pid === child.pid && lock2.token === lock.token && sameRoot) {
          const state = { pid: child.pid, token: lock.token, port, root, started_at: new Date().toISOString() };
          try {
            fs.writeFileSync(path.join(root, 'launcher.json'), JSON.stringify(state, null, 2), { mode: 0o600 });
          } catch (e) {
            fail(1, `无法写入 launcher 状态：${e.message}`);
          }
          // 后台化收尾：销毁管道引用，让本进程事件循环清空、自然退出
          child.stdout.destroy();
          child.stderr.destroy();
          child.removeAllListeners();
          // Q05（0.1.42 T1）：tray 状态键（additive 兼容既有键）——缺省
          // 随启托盘（tray=true）；--no-tray 显式退出方式（tray=false）。
          // 无头环境网关侧托盘伴侣自检自跳过，此处回显的是启动意图。
          process.stdout.write(`${JSON.stringify({
            console_url: `http://${HOST}:${port}/`,
            api_url: `http://${HOST}:${port}/v1`,
            pid: child.pid,
            root,
            port,
            tray: args.tray !== false,
          })}\n`);
          return;
        }
      }
    }
    await sleep(HEALTHZ_INTERVAL_MS);
  }
  try { child.kill('SIGKILL'); } catch { /* 已退出 */ }
  fail(1, `网关启动超时（${HEALTHZ_TIMEOUT_MS / 1000}s 未通过 /healthz）：\n${out}${errOut}`.trimEnd());
}

async function cmdStatus(args) {
  const root = resolveRoot(args, process.env);
  const lock = readJson(path.join(root, 'gateway.lock'));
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

async function cmdStop(args) {
  const root = resolveRoot(args, process.env);
  const lockPath = path.join(root, 'gateway.lock');
  const statePath = path.join(root, 'launcher.json');
  const lock = readJson(lockPath);
  if (!lock || !pidAlive(lock.pid)) {
    fs.rmSync(statePath, { force: true });
    process.stdout.write('stopped\n');
    return;
  }
  const state = readJson(statePath);
  if (!state || !state.token || state.token !== lock.token) {
    fail(1, `无法核验实例归属（launcher.json 缺失或 token 不匹配，pid ${lock.pid}）；拒绝停止，请用 doctor 检查`);
  }
  try { process.kill(lock.pid, 'SIGTERM'); } catch { /* 已退出 */ }
  const deadline = Date.now() + STOP_GRACE_MS;
  while (Date.now() < deadline && pidAlive(lock.pid)) await sleep(200);
  if (pidAlive(lock.pid)) {
    try { process.kill(lock.pid, 'SIGKILL'); } catch { /* 已退出 */ }
    await sleep(300);
  }
  fs.rmSync(statePath, { force: true });
  process.stdout.write(`${JSON.stringify({ ok: true, stopped: true, pid: lock.pid })}\n`);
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
  const out = {
    installed_version: readJson(PACKAGE_MANIFEST)?.version ?? null,
    platform: process.platform,
    arch: process.arch,
    runtime,
    runtime_error: runtimeError,
    python: { path: py.path, source: py.source },
    gateway_source: gatewaySourceDir({ binDir: __dirname, runtime }),
    root: { path: root, present: fs.existsSync(root) },
    lock: lock ? { present: true, pid: lock.pid, port: lock.port, holder_alive: pidAlive(lock.pid) } : { present: false },
    default_port: port,
    default_port_in_use: await portInUse(port),
    runtime_marker_version: runtimeMarkerVersion({ root, runtime }), // Q13 T3（C2）：显式版本戳
  };
  // Q07（0.1.42 T3b）：网关运行时（lock 持有者存活）→ 只读合并
  // /admin/diagnostics（7 域口径单源）；未运行 → next_step 提示保持
  // 离线探测形态（不伪造空域）。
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
  const gwDir = gatewaySourceDir({ binDir: __dirname, runtime });
  const r = spawnSync(py.path, pythonArgs, {
    stdio: 'inherit',
    env: { ...process.env, PYTHONPATH: gwDir, PYTHONSAFEPATH: '1' },
  });
  process.exit(r.status ?? 1);
}

async function cmdUpgradeCheck(args) {
  const root = resolveRoot(args, process.env);
  const lock = readJson(path.join(root, 'gateway.lock'));
  const port = args.port ?? lock?.port;
  if (!Number.isInteger(port) || !pidAlive(lock?.pid) || port !== lock.port || port < 1 || port > 65535) {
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

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  const args = parseArgs(rest);
  const raw = rest;
  if (cmd === 'start') return cmdStart(args);
  if (cmd === 'status') return cmdStatus(args);
  if (cmd === 'stop') return cmdStop(args);
  if (cmd === 'doctor') return cmdDoctor(args);
  if (cmd === 'upgrade' && args._.length === 1 && args._[0] === 'check') return cmdUpgradeCheck(args);
  if (cmd === 'init') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'init', ...raw], raw);
  if (cmd === 'config') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'config', ...raw], raw);
  // 块12 O6 S3：托盘伴侣 CLI（tray=独立托盘/open=打开控制台）——python 侧
  // 同名子命令直通（stdio 继承、退出码透传，与 init/config 同形）。
  if (cmd === 'tray') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'tray', ...raw], raw);
  if (cmd === 'open') return cmdPythonPassthrough(['-m', 'atlasfabric_gateway', 'open', ...raw], raw);
  fail(2, '用法：atlasfabric <start|status|stop|doctor|init|config|tray|open|upgrade check> [--port N] [--root R] [--no-tray]'
    + '\n（start 缺省随启托盘伴侣；不需要时用 --no-tray 退出）');
}

main().catch((e) => fail(1, `启动器内部错误：${e && e.stack ? e.stack : e}`));

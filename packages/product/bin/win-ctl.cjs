// Phase 7 WIN2：Windows 平台进程身份核验、ACL 审计与受保护命名管道控制面桥接层。
// 全部经参数数组调用本代隔离 python.exe（-I 模式），绝不拼接 shell 命令，绝不调用 process.kill(pid, 0)。
'use strict';
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { readActiveGeneration, gatewaySourceDir } = require('./lib.cjs');

const WIN_CTL_BOOTSTRAP = [
  'import sys',
  'gw = sys.argv.pop(1)',
  'sys.path.insert(0, gw)',
  'from atlasfabric_gateway.win_platform import cmd_win_ctl',
  'sys.exit(cmd_win_ctl(sys.argv[1:]))',
].join('; ');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readJson(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch {
    return null;
  }
}

function buildWinPythonEnv(baseEnv, gwDir, extra = {}) {
  const out = { ...baseEnv };
  // 防止宿主机预装 Python 环境变量污染隔离运行时
  for (const k of ['PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONUSERBASE', 'PYTHONCASEOK', 'PYTHONLEGACYWINDOWSFSENCODING']) {
    delete out[k];
  }
  out.PYTHONPATH = gwDir;
  out.PYTHONSAFEPATH = '1';
  out.PYTHONNOUSERSITE = '1';
  out.PYTHONUTF8 = '1';
  out.PYTHONIOENCODING = 'utf-8';
  return { ...out, ...extra };
}

/** 只读解析用于 _win_ctl 的隔离 Python 与网关目录（严禁触发运行时解包）。 */
function resolveWinCtlContext({ binDir, env = process.env, runtime, root }) {
  const fromEnv = env && env.ATLASFABRIC_PYTHON;
  if (fromEnv) {
    return {
      pyPath: fromEnv,
      gwDir: gatewaySourceDir({ binDir, runtime, root }),
      generationId: null,
    };
  }
  const active = readActiveGeneration(root);
  if (active.valid && active.pythonPath && active.gatewayDir) {
    return {
      pyPath: active.pythonPath,
      gwDir: active.gatewayDir,
      generationId: active.id,
    };
  }
  return null;
}

function runWinCtl(ctx, subcmd, args = [], { stdinObj = null, timeoutMs = 15000 } = {}) {
  if (!ctx || !ctx.pyPath || !ctx.gwDir) {
    return { ok: false, exitCode: 1, error: 'win_ctl_unavailable', data: null, stderr: '缺少可用的 Windows 隔离运行时' };
  }
  const cleanEnv = {
    SystemRoot: process.env.SystemRoot || 'C:\\Windows',
    WINDIR: process.env.WINDIR || 'C:\\Windows',
    TEMP: process.env.TEMP || os.tmpdir(),
    TMP: process.env.TMP || os.tmpdir(),
    USERPROFILE: process.env.USERPROFILE || os.homedir(),
    LOCALAPPDATA: process.env.LOCALAPPDATA || '',
    APPDATA: process.env.APPDATA || '',
    PYTHONIOENCODING: 'utf-8',
    PYTHONUTF8: '1',
  };
  const r = spawnSync(ctx.pyPath, ['-I', '-X', 'utf8', '-c', WIN_CTL_BOOTSTRAP, ctx.gwDir, subcmd, ...args], {
    encoding: 'utf8',
    input: stdinObj != null ? Buffer.from(JSON.stringify(stdinObj), 'utf8') : undefined,
    timeout: timeoutMs,
    windowsHide: true,
    env: cleanEnv,
  });
  let data = null;
  try {
    if (r.stdout && r.stdout.trim()) data = JSON.parse(r.stdout.trim());
  } catch {
    data = null;
  }
  return {
    ok: r.status === 0 && data !== null,
    exitCode: r.status ?? 1,
    data,
    stdout: (r.stdout || '').trim(),
    stderr: (r.stderr || '').trim(),
  };
}

function inspectWinProcess(ctx, pid) {
  const res = runWinCtl(ctx, 'inspect-pid', [String(pid)]);
  if (res.data && typeof res.data.state === 'string') return res.data;
  return { state: 'unknown', reason: res.error || 'inspect_failed', pid };
}

function auditWinRootAcl(ctx, root) {
  const res = runWinCtl(ctx, 'audit-acl', [String(root)]);
  if (res.data && typeof res.data.state === 'string') return res.data;
  return { state: 'unknown', secure: false, issues: [], remediation: [], error: res.error || 'audit_failed' };
}

function restrictWinPathAcl(ctx, targetPath) {
  const res = runWinCtl(ctx, 'restrict-acl', [String(targetPath)]);
  return Boolean(res.ok && res.data && res.data.ok);
}

function terminateVerifiedWinProcess(ctx, { pid, expected, waitMs = 5000 }) {
  const res = runWinCtl(ctx, 'terminate-verified', [], {
    stdinObj: { pid, expected, wait_ms: waitMs },
    timeoutMs: Math.max(10000, waitMs + 5000),
  });
  if (res.data && typeof res.data === 'object') return res.data;
  return { ok: false, code: 'terminate_ctl_failed', detail: res.stderr || res.stdout, terminated: false };
}

function winPipeCall(ctx, payload, { timeoutMs = 8000 } = {}) {
  const res = runWinCtl(ctx, 'pipe-call', [], { stdinObj: payload, timeoutMs });
  if (res.data && typeof res.data === 'object') return res.data;
  return { ok: false, error: 'pipe_ctl_failed', detail: res.stderr || res.stdout };
}

function normalizeExePathJs(p, isWin = process.platform === 'win32') {
  if (!p) return '';
  let s = String(p).trim();
  if (s.startsWith('\\\\?\\')) s = s.slice(4);
  s = path.normalize(s);
  return isWin ? s.toLowerCase() : s;
}

function normalizeCreationTimeJs(val) {
  if (typeof val === 'number' && Number.isSafeInteger(val) && val > 0) return String(val);
  if (typeof val === 'string') {
    const s = val.trim();
    if (/^[1-9][0-9]*$/.test(s)) return s;
  }
  return '';
}

function identityMatchesJs(observed, expected, isWin = process.platform === 'win32') {
  if (!observed || !expected || observed.state !== 'alive') {
    return { ok: false, reason: `not_alive:${observed ? observed.state : 'none'}` };
  }
  if (!Number.isInteger(observed.pid) || observed.pid <= 0 || observed.pid !== expected.pid) {
    return { ok: false, reason: 'pid_mismatch' };
  }
  const expCt = normalizeCreationTimeJs(expected.creation_time);
  const obsCt = normalizeCreationTimeJs(observed.creation_time);
  if (!expCt) {
    return { ok: false, reason: 'missing_expected_creation_time' };
  }
  if (!obsCt || obsCt !== expCt) {
    return { ok: false, reason: 'creation_time_mismatch' };
  }
  const expSid = String(expected.sid || '').trim().toUpperCase();
  const obsSid = String(observed.sid || '').trim().toUpperCase();
  if (!expSid || !obsSid || expSid !== obsSid) {
    return { ok: false, reason: 'sid_mismatch' };
  }
  const expExe = normalizeExePathJs(expected.exe_path, isWin);
  const obsExe = normalizeExePathJs(observed.exe_path, isWin);
  if (!expExe || !obsExe || expExe !== obsExe) {
    return { ok: false, reason: 'exe_path_mismatch' };
  }
  return { ok: true, reason: 'match' };
}

function createDefaultWinCtl(ctx) {
  return {
    inspectProcess: (pid) => inspectWinProcess(ctx, pid),
    pipeCall: (payload, opts) => winPipeCall(ctx, payload, opts),
    terminateVerified: (payload) => terminateVerifiedWinProcess(ctx, payload),
  };
}

/**
 * Windows WIN2 受控停机全流程（可注入 winCtl/portInUse 便于全平台完备单测）：
 *   1. 读取 gateway.lock 与 launcher.json；
 *   2. 受限句柄探测 pid（绝不调 process.kill(pid, 0)）；unknown（如拒绝访问）fail-closed；
 *   3. 严格核对 launcher.json token + (pid, creation_time, sid, exe_path) 全身份匹配；
 *      陈旧 PID 指向哨兵 / 创建时间不符 / 伪造锁一律拒绝并保留现场；
 *   4. 经受保护本机命名管道先 status 核对归属，再 drain + shutdown 排空停机；
 *   5. 轮询句柄等待退出；超时且允许受控清理时，持同一句柄复核全身份后才 TerminateProcess；
 *      超时且禁止强杀（如 restart 保护原状态）或无法证明归属时返回冲突并保留现场；
 *   6. 核对端口释放与锁归属清除。
 */
async function stopWindowsGateway({
  root,
  graceMs = 10000,
  allowForce = true,
  winCtl,
  portInUseFn = async () => false,
  isWin = process.platform === 'win32',
}) {
  const lockPath = path.join(root, 'gateway.lock');
  const statePath = path.join(root, 'launcher.json');
  const tokPath = path.join(root, 'control.token');

  const lock = readJson(lockPath);
  const state = readJson(statePath);
  if (!lock) {
    fs.rmSync(statePath, { force: true });
    return { ok: true, alreadyStopped: true, stopped: true };
  }

  const obs = winCtl.inspectProcess(lock.pid);
  if (obs.state === 'dead') {
    if (state && state.token && state.token === lock.token) {
      fs.rmSync(lockPath, { force: true });
      fs.rmSync(tokPath, { force: true });
    }
    fs.rmSync(statePath, { force: true });
    return { ok: true, alreadyStopped: true, stopped: true, pid: lock.pid };
  }
  if (obs.state !== 'alive') {
    return {
      ok: false,
      code: 'process_state_unknown',
      detail: `无法核验进程状态（pid ${lock.pid}，state=${obs.state}，reason=${obs.reason || 'access_denied'}）；拒绝清理或终止进程`,
      pid: lock.pid,
    };
  }

  // 严格归属核验：launcher.json × gateway.lock 同源 + 全身份四元组匹配
  if (!state || !state.token || state.token !== lock.token || state.pid !== lock.pid) {
    return {
      ok: false,
      code: 'ownership_unverified',
      detail: `无法核验实例归属（launcher.json 缺失或 token/pid 与 gateway.lock 不匹配，pid ${lock.pid}）；拒绝停止并保留现场`,
      pid: lock.pid,
    };
  }

  const expected = {
    pid: lock.pid,
    creation_time: state.creation_time ?? lock.creation_time,
    sid: state.sid ?? lock.sid,
    exe_path: state.exe_path ?? lock.exe_path,
  };
  const idCheck = identityMatchesJs(obs, expected, isWin);
  if (!idCheck.ok) {
    return {
      ok: false,
      code: 'identity_mismatch',
      detail: `目标进程身份不匹配（${idCheck.reason}，pid ${lock.pid}）；拒绝停止并保留现场`,
      pid: lock.pid,
      expected_creation_time: expected.creation_time,
      observed_creation_time: obs.creation_time,
    };
  }

  const targetInstance = state.instance_id || lock.instance_id || '';
  const targetGeneration = state.generation_id || lock.generation_id || '';

  // 通过同用户受保护命名管道再次核验对端实例归属，然后 drain + shutdown
  const pStatus = winCtl.pipeCall({
    root,
    action: 'status',
    target_instance: targetInstance,
    target_generation: targetGeneration,
    timeout_ms: 4000,
  });
  if (!pStatus || !pStatus.ok) {
    return {
      ok: false,
      code: 'control_pipe_unverified',
      detail: `受保护控制管道归属核验失败（${pStatus?.error || 'unreachable'}：${pStatus?.detail || ''}）；拒绝终止并保留现场`,
      pid: lock.pid,
    };
  }
  if (pStatus.pid !== lock.pid
      || normalizeCreationTimeJs(pStatus.creation_time) !== normalizeCreationTimeJs(expected.creation_time)
      || (targetInstance && pStatus.instance_id !== targetInstance)) {
    return {
      ok: false,
      code: 'pipe_identity_mismatch',
      detail: `控制管道返回身份与锁不符（pipe_pid=${pStatus.pid}, lock_pid=${lock.pid}）；拒绝停止并保留现场`,
      pid: lock.pid,
    };
  }

  const deadline = Date.now() + Math.max(200, graceMs);
  if (!allowForce) {
    // 非强杀停机（如 restart）：先排空在途请求，排空超时即保留原进程现场、不进入 shutdown
    while (true) {
      const rem = deadline - Date.now();
      const slice = Math.max(100, Math.min(2000, rem));
      const dr = winCtl.pipeCall({
        root,
        action: 'drain',
        target_instance: targetInstance,
        target_generation: targetGeneration,
        extra: { wait_ms: slice },
        timeout_ms: slice + 3000,
      });
      if (!dr || !dr.ok) {
        return {
          ok: false,
          code: 'drain_failed',
          detail: `控制管道排空失败（${dr?.error || 'unknown'}：${dr?.detail || ''}）；保留原进程现场`,
          pid: lock.pid,
        };
      }
      if (dr.drained || dr.in_flight === 0) break;
      if (Date.now() >= deadline) {
        return {
          ok: false,
          code: 'stop_timeout',
          detail: `优雅排空超时（${graceMs}ms 内仍有 ${dr.in_flight} 个在途请求，pid ${lock.pid}）；已保留原进程现场`,
          pid: lock.pid,
          creation_time: expected.creation_time,
          in_flight: dr.in_flight,
        };
      }
      await sleep(100);
    }
  } else {
    const drainWaitMs = Math.min(2000, Math.max(200, Math.floor(graceMs / 2)));
    winCtl.pipeCall({
      root,
      action: 'drain',
      target_instance: targetInstance,
      target_generation: targetGeneration,
      extra: { wait_ms: drainWaitMs },
      timeout_ms: drainWaitMs + 3000,
    });
  }

  const shutRes = winCtl.pipeCall({
    root,
    action: 'shutdown',
    target_instance: targetInstance,
    target_generation: targetGeneration,
    extra: { drain_timeout_s: Math.max(0.2, Math.min(30, Math.max(200, deadline - Date.now()) / 1000)) },
    timeout_ms: 5000,
  });
  if (!shutRes || !shutRes.ok) {
    return {
      ok: false,
      code: 'shutdown_rejected',
      detail: `控制管道停机请求被拒绝（${shutRes?.error || 'unknown'}：${shutRes?.detail || ''}）`,
      pid: lock.pid,
    };
  }

  const exitDeadline = Math.max(deadline, Date.now() + (allowForce ? 500 : 3000));
  let lastObs = obs;
  while (Date.now() < exitDeadline) {
    lastObs = winCtl.inspectProcess(lock.pid);
    if (lastObs.state === 'dead') break;
    await sleep(150);
  }

  let forced = false;
  if (lastObs.state !== 'dead') {
    if (!allowForce) {
      return {
        ok: false,
        code: 'stop_timeout',
        detail: `优雅停机超时（${graceMs}ms 内未退出，pid ${lock.pid}）；已按策略保留原进程现场`,
        pid: lock.pid,
        creation_time: expected.creation_time,
      };
    }
    const term = winCtl.terminateVerified({
      pid: lock.pid,
      expected,
      waitMs: 5000,
    });
    if (!term || !term.ok) {
      return {
        ok: false,
        code: term?.code || 'terminate_refused',
        detail: `超时受控清理被拒绝或失败（${term?.code || 'unknown'}：${term?.detail || ''}）；保留现场`,
        pid: lock.pid,
      };
    }
    forced = Boolean(term.terminated);
    lastObs = winCtl.inspectProcess(lock.pid);
    if (lastObs.state !== 'dead') {
      return {
        ok: false,
        code: 'process_still_alive',
        detail: `受控清理后进程仍未退出（pid ${lock.pid}，state=${lastObs.state}）`,
        pid: lock.pid,
      };
    }
  }

  // 确认端口释放与锁文件清理
  if (Number.isInteger(lock.port) && lock.port > 0) {
    const portDeadline = Date.now() + 3000;
    while (Date.now() < portDeadline && (await portInUseFn(lock.port))) {
      await sleep(150);
    }
    if (await portInUseFn(lock.port)) {
      return {
        ok: false,
        code: 'port_not_released',
        detail: `进程已退出但端口 ${lock.port} 仍被占用`,
        pid: lock.pid,
        port: lock.port,
      };
    }
  }

  // 仅当 gateway.lock 仍属本实例 token 时清理残留文件
  const curLock = readJson(lockPath);
  if (curLock && curLock.token === lock.token) {
    fs.rmSync(lockPath, { force: true });
  }
  const curTok = readJson(tokPath);
  if (curTok && targetInstance && curTok.instance_id === targetInstance) {
    fs.rmSync(tokPath, { force: true });
  }
  fs.rmSync(statePath, { force: true });

  return {
    ok: true,
    stopped: true,
    forced,
    pid: lock.pid,
    creation_time: expected.creation_time,
    port: lock.port,
    lock_cleared: !fs.existsSync(lockPath),
  };
}

module.exports = {
  buildWinPythonEnv,
  resolveWinCtlContext,
  runWinCtl,
  inspectWinProcess,
  auditWinRootAcl,
  restrictWinPathAcl,
  terminateVerifiedWinProcess,
  winPipeCall,
  identityMatchesJs,
  createDefaultWinCtl,
  stopWindowsGateway,
};

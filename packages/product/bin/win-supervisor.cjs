// Phase 7 WIN3：Windows Go Native Supervisor CLI 控制桥接、部署与 WIN2 交接仲裁层。
// 宿主壳与活动运行时代解耦（部署于 <root>/supervisor/，不占用 npm prefix，不在线覆盖运行中宿主）。
'use strict';
const { spawn, spawnSync } = require('node:child_process');
const { createHash, randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { identityMatchesJs, stopWindowsGateway, restrictWinPathAcl } = require('./win-ctl.cjs');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function readJson(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch {
    return null;
  }
}

function sha256File(p) {
  return createHash('sha256').update(fs.readFileSync(p)).digest('hex');
}

function packagedSupervisorBin(binDir) {
  return path.join(binDir, '..', 'vendor', 'atlasfabric-runtime-win32-x64', 'supervisor', 'af-supervisor.exe');
}

function packagedSupervisorManifest(binDir) {
  return path.join(binDir, '..', 'vendor', 'atlasfabric-runtime-win32-x64', 'supervisor', 'manifest.json');
}

function rootSupervisorDir(root) {
  return path.join(root, 'supervisor');
}

function rootSupervisorBin(root) {
  return path.join(rootSupervisorDir(root), 'af-supervisor.exe');
}

function rootSupervisorManifest(root) {
  return path.join(rootSupervisorDir(root), 'manifest.json');
}

/** 只读查找可用的 af-supervisor.exe（优先 <root>/supervisor/，回退包内原件；零写盘）。 */
function resolveAvailableSupervisorBin({ binDir, root }) {
  const inRoot = root ? rootSupervisorBin(root) : '';
  if (inRoot && fs.existsSync(inRoot)) return inRoot;
  const inPkg = binDir ? packagedSupervisorBin(binDir) : '';
  if (inPkg && fs.existsSync(inPkg)) return inPkg;
  return null;
}

function parsePatchVer(v) {
  const m = typeof v === 'string' && /^0\.1\.(\d+)$/.exec(v.trim());
  return m ? Number(m[1]) : -1;
}

/** 将包内 af-supervisor.exe 部署到独立于 npm prefix 的 <root>/supervisor/；运行中绝不强行覆盖，且绝不用旧版降级新版宿主。 */
function ensureSupervisorBinary({ binDir, root, winCtx = null }) {
  const srcBin = packagedSupervisorBin(binDir);
  const srcMan = packagedSupervisorManifest(binDir);
  const dstDir = rootSupervisorDir(root);
  const dstBin = rootSupervisorBin(root);
  const dstMan = rootSupervisorManifest(root);

  if (!fs.existsSync(srcBin)) {
    if (fs.existsSync(dstBin)) {
      return { binPath: dstBin, staged: false, sha256: sha256File(dstBin) };
    }
    throw new Error(`Windows Go Supervisor 原件缺失：${srcBin}`);
  }
  const srcSha = sha256File(srcBin);
  if (fs.existsSync(dstBin)) {
    const dstSha = sha256File(dstBin);
    if (dstSha === srcSha) {
      return { binPath: dstBin, staged: false, sha256: dstSha };
    }
    // 已有宿主二进制存在且版本不同：若正在运行则严禁在线覆盖（WIN5 规则），复用既有宿主
    const probe = callSupervisorCtl({ binPath: dstBin, root, action: 'handshake', timeoutMs: 1500 });
    if (probe.ok) {
      return { binPath: dstBin, staged: false, sha256: dstSha, keptRunningShell: true };
    }
    // 即使停机态，也绝不用旧版包降级已离线升级的新版宿主
    const dstPatch = parsePatchVer(readJson(dstMan)?.supervisor_version);
    const srcPatch = parsePatchVer(readJson(srcMan)?.supervisor_version);
    if (dstPatch > srcPatch && srcPatch >= 0) {
      return { binPath: dstBin, staged: false, sha256: dstSha, keptNewerShell: true };
    }
  }

  const dirExisted = fs.existsSync(dstDir);
  fs.mkdirSync(dstDir, { recursive: true, mode: 0o700 });
  if (!dirExisted && winCtx) restrictWinPathAcl(winCtx, dstDir);
  const tmpBin = path.join(dstDir, `.af-supervisor.${process.pid}.tmp.exe`);
  fs.copyFileSync(srcBin, tmpBin);
  fs.renameSync(tmpBin, dstBin);
  if (winCtx) restrictWinPathAcl(winCtx, dstBin);
  if (fs.existsSync(srcMan)) {
    fs.copyFileSync(srcMan, dstMan);
    if (winCtx) restrictWinPathAcl(winCtx, dstMan);
  }
  return { binPath: dstBin, staged: true, sha256: srcSha };
}

function callSupervisorCtl({
  binPath,
  root,
  action,
  requestId = '',
  expectedInstance = '',
  params = null,
  timeoutMs = 15000,
  overrideFrameLen = 0,
}) {
  if (!binPath || !fs.existsSync(binPath)) {
    return { ok: false, exitCode: 1, error: 'supervisor_binary_missing', data: null };
  }
  const args = ['ctl', '--root', String(root), '--action', String(action), '--timeout-ms', String(timeoutMs)];
  if (requestId) args.push('--request-id', String(requestId));
  if (expectedInstance) args.push('--expected-instance', String(expectedInstance));
  if (params && Object.keys(params).length > 0) args.push('--params', JSON.stringify(params));
  if (overrideFrameLen > 0) args.push('--override-frame-len', String(overrideFrameLen));

  const r = spawnSync(binPath, args, {
    encoding: 'utf8',
    windowsHide: true,
    timeout: Math.max(5000, timeoutMs + 5000),
  });
  let parsed = null;
  try {
    if (r.stdout && r.stdout.trim()) parsed = JSON.parse(r.stdout.trim());
  } catch {
    parsed = null;
  }
  if (!parsed || typeof parsed !== 'object') {
    return {
      ok: false,
      exitCode: r.status ?? 1,
      error: 'supervisor_ctl_bad_output',
      detail: (r.stderr || r.stdout || '').trim().slice(0, 500),
      data: null,
    };
  }
  return {
    ok: Boolean(parsed.ok) && r.status === 0,
    exitCode: r.status ?? (parsed.ok ? 0 : 1),
    error: parsed.error || null,
    detail: parsed.detail || null,
    replayed: Boolean(parsed.replayed),
    inProgress: Boolean(parsed.in_progress),
    protocolVersion: parsed.protocol_version ?? null,
    supervisorVersion: parsed.supervisor_version ?? null,
    data: parsed.data ?? null,
    raw: parsed,
  };
}

/**
 * AC-33d：检查在场 WIN2 手动实例的交接仲裁（可注入 winCtl 与 ctlFn 便于全平台单测）。
 * - 宿主已在跑并托管本根 → 无需交接；
 * - 存在未知/拒绝访问或身份不符的锁持有人 → fail-closed 拒绝收编；
 * - 存在已核验归属的 WIN2 手动实例且未传 --handoff → 返回 win2_handoff_required；
 * - 传 --handoff → 经 WIN2 受保护管道排空停净并核实退出后才放行宿主启动。
 */
async function checkAndPerformWin2Handoff({
  root,
  handoff = false,
  supervisorRunning = false,
  winCtl,
  portInUseFn = async () => false,
  isWin = process.platform === 'win32',
}) {
  if (supervisorRunning) {
    return { ok: true, handedOff: false };
  }
  const lock = readJson(path.join(root, 'gateway.lock'));
  if (!lock || !Number.isInteger(lock.pid) || lock.pid <= 0) {
    return { ok: true, handedOff: false };
  }
  const obs = winCtl.inspectProcess(lock.pid);
  if (obs.state === 'dead') {
    return { ok: true, handedOff: false };
  }
  if (obs.state !== 'alive') {
    return {
      ok: false,
      exitCode: 4,
      code: 'process_state_unknown',
      detail: `检测到锁持有人（pid ${lock.pid}）状态未知（${obs.reason || 'access_denied'}）；禁止收编或覆盖`,
      pid: lock.pid,
    };
  }
  const idCheck = identityMatchesJs(obs, lock, isWin);
  if (!idCheck.ok) {
    return {
      ok: false,
      exitCode: 4,
      code: 'unverified_existing_pid',
      detail: `既有锁 PID ${lock.pid} 身份不符（${idCheck.reason}）；拒绝收编未知进程`,
      pid: lock.pid,
    };
  }

  // 确认是在场的合法 WIN2 手动实例（非宿主管理）
  if (!handoff) {
    return {
      ok: false,
      exitCode: 4,
      code: 'win2_handoff_required',
      detail: `检测到 WIN2 手动网关实例正在运行（pid ${lock.pid}，port ${lock.port}）；请显式执行 atlasfabric start --handoff 排空交接给 Go Supervisor，或先 atlasfabric stop`,
      pid: lock.pid,
      creation_time: lock.creation_time,
      port: lock.port,
    };
  }

  const stopRes = await stopWindowsGateway({
    root,
    graceMs: 15000,
    allowForce: false,
    winCtl,
    portInUseFn,
    isWin,
  });
  if (!stopRes.ok) {
    return {
      ok: false,
      exitCode: 1,
      code: `handoff_stop_failed:${stopRes.code}`,
      detail: `WIN2 交接停机失败：${stopRes.detail}`,
      pid: lock.pid,
    };
  }
  return { ok: true, handedOff: true, previousPid: lock.pid, previousCreationTime: lock.creation_time };
}

/** 按需启动独立 Go Supervisor 后台进程并完成握手（并发多会话安全：由 OS 互斥体选主）。 */
async function ensureSupervisorRunning({
  binDir,
  root,
  port = 9200,
  proxyMode = '',
  packageManifest = '',
  winCtx = null,
}) {
  const staged = ensureSupervisorBinary({ binDir, root, winCtx });
  const binPath = staged.binPath;

  const existing = callSupervisorCtl({ binPath, root, action: 'handshake', timeoutMs: 2000 });
  if (existing.ok) {
    return { binPath, spawned: false, handshake: existing };
  }

  const runArgs = ['run', '--root', String(root), '--port', String(port)];
  if (proxyMode) runArgs.push('--proxy-mode', String(proxyMode));
  if (packageManifest) runArgs.push('--package-manifest', String(packageManifest));

  const child = spawn(binPath, runArgs, {
    detached: true,
    windowsHide: true,
    stdio: 'ignore',
  });
  child.unref();

  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    const hs = callSupervisorCtl({ binPath, root, action: 'handshake', timeoutMs: 2000 });
    if (hs.ok) {
      return { binPath, spawned: true, handshake: hs };
    }
    await sleep(150);
  }
  throw new Error('Windows Go Supervisor 启动或管道握手超时（8s）');
}

function newRequestId(prefix = 'cli') {
  return `${prefix}-${randomBytes(8).toString('hex')}`;
}

module.exports = {
  packagedSupervisorBin,
  packagedSupervisorManifest,
  rootSupervisorBin,
  rootSupervisorManifest,
  resolveAvailableSupervisorBin,
  ensureSupervisorBinary,
  callSupervisorCtl,
  checkAndPerformWin2Handoff,
  ensureSupervisorRunning,
  newRequestId,
};

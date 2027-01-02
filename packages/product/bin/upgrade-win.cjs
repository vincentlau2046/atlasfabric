'use strict';
// Phase 7 WIN5（FR-35 / T-35 / AC-35 / AC-35b / AC-35c）：
// Windows 原子升级、双代隔离准备、宿主能力门禁、指针单次切换、committed 后仅向前恢复与单次回退。
// 铁律：
// ① 严禁在线覆盖运行中 Python / DLL / EXE / 控制台或运行中 Go Supervisor；
// ② 宿主协议/能力不足（缺 maintenance 或 generation_switch）在进入维护前拒绝，零停机；
// ③ runtime/active.json 携带 transaction_id 原子写入 + fsync + rename；同事务恢复不重复写指针（AC-35c）；
// ④ committed 落盘后不可逆，finalize 失败保留 committed 与新代、rollbackCount=0，续办仅重跑 finalize 并尊重维护期 stop；
// ⑤ 回退前核对上一代与指针完整；指针损坏或回退失败置 Supervisor=recovery_required，保留两代、暂停自动拉起。

const { spawnSync } = require('node:child_process');
const { createHash, randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const {
  auditTarballEntries,
  readActiveGeneration,
} = require('./lib.cjs');
const {
  resolveAvailableSupervisorBin,
  callSupervisorCtl,
} = require('./win-supervisor.cjs');

const WIN_RUNTIME = 'atlasfabric-runtime-win32-x64';

function readJsonSafe(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch {
    return null;
  }
}

function sha256File(p) {
  return createHash('sha256').update(fs.readFileSync(p)).digest('hex');
}

function atomicWriteFsync(filePath, content) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.tmp-${process.pid}-${randomBytes(4).toString('hex')}`;
  const fd = fs.openSync(tmp, 'w', 0o600);
  try {
    fs.writeFileSync(fd, content, 'utf8');
    fs.fsyncSync(fd);
  } finally {
    fs.closeSync(fd);
  }
  fs.renameSync(tmp, filePath);
}

function tarBinary(platform = process.platform) {
  if (platform === 'win32') {
    const sysRoot = process.env.SystemRoot || 'C:\\Windows';
    const sysTar = path.join(sysRoot, 'System32', 'tar.exe');
    if (fs.existsSync(sysTar)) return sysTar;
    return 'tar.exe';
  }
  return 'tar';
}

/**
 * 跨平台安全调用 npm（Windows 绕过 Node 22/26 对 .cmd 无 shell 抛出 EINVAL 的限制，
 * 优先直接以当前 node 执行 npm-cli.js，零 shell 拼接，中文与空格路径全安全）。
 */
function resolveNpmCliJs() {
  const nodeDir = path.dirname(process.execPath);
  const candidates = [
    path.join(nodeDir, 'node_modules', 'npm', 'bin', 'npm-cli.js'),
    path.join(nodeDir, '..', 'lib', 'node_modules', 'npm', 'bin', 'npm-cli.js'),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  return null;
}

function spawnNpmSync(args, opts = {}) {
  if (process.platform === 'win32') {
    const npmCli = resolveNpmCliJs();
    if (npmCli) {
      return spawnSync(process.execPath, [npmCli, ...args], {
        windowsHide: true,
        ...opts,
      });
    }
    const comspec = process.env.ComSpec || 'cmd.exe';
    return spawnSync(comspec, ['/d', '/s', '/c', 'npm.cmd', ...args], {
      windowsHide: true,
      ...opts,
    });
  }
  return spawnSync('npm', args, opts);
}

function isWindowsJob(job) {
  return Boolean(job && job.platform === 'win32-x64');
}

/**
 * 只读核查 Windows Go Supervisor 协议与能力矩阵（绝不唤醒已停宿主）。
 * AC-35b：旧宿主（如 WIN3/WIN4，generation_switch=false 或缺 maintenance）在此于维护前被拒绝，零停机。
 */
function probeWindowsSupervisorCapability({ root, binDir = __dirname, ctlFn = null } = {}) {
  const invoke = ctlFn ?? ((req) => {
    const binPath = resolveAvailableSupervisorBin({ binDir, root });
    if (!binPath) return { ok: false, error: 'supervisor_binary_missing' };
    return callSupervisorCtl({ binPath, root, ...req });
  });

  const hs = invoke({ action: 'handshake', timeoutMs: 3000 });
  if (!hs || !hs.ok) {
    return {
      ok: false,
      reason: hs?.error || 'supervisor_unreachable',
      detail: 'Windows Go Supervisor 未运行或命名管道不可达（禁止在线覆盖运行中宿主，请先启动兼容宿主）',
    };
  }
  const protoVer = hs.protocolVersion ?? hs.data?.protocol_version ?? 0;
  const supVer = hs.supervisorVersion ?? hs.data?.supervisor_version ?? null;
  const caps = hs.data?.capabilities || {};
  const actions = Array.isArray(caps.actions) ? caps.actions : [];

  if (!Number.isInteger(protoVer) || protoVer < 1) {
    return {
      ok: false,
      reason: 'supervisor_protocol_incompatible',
      protocolVersion: protoVer,
      supervisorVersion: supVer,
      detail: `宿主协议版本不兼容（实得 ${protoVer}，要求 >=1）`,
    };
  }
  if (caps.maintenance !== true) {
    return {
      ok: false,
      reason: 'supervisor_missing_maintenance_capability',
      protocolVersion: protoVer,
      supervisorVersion: supVer,
      capabilities: caps,
      detail: '旧宿主缺少受控维护能力（capabilities.maintenance!=true），维护前拒绝切换（零停机）',
    };
  }
  if (caps.generation_switch !== true) {
    return {
      ok: false,
      reason: 'supervisor_missing_generation_switch_capability',
      protocolVersion: protoVer,
      supervisorVersion: supVer,
      capabilities: caps,
      detail: `旧宿主（${supVer || 'unknown'}）缺少 WIN5 切代能力（capabilities.generation_switch!=true）；请先停净旧宿主并完成离线宿主替换后再发起升级`,
    };
  }
  for (const requiredAction of ['enter_maintenance', 'switch_generation', 'exit_maintenance']) {
    if (actions.length > 0 && !actions.includes(requiredAction)) {
      return {
        ok: false,
        reason: `supervisor_missing_action:${requiredAction}`,
        protocolVersion: protoVer,
        supervisorVersion: supVer,
        capabilities: caps,
        detail: `宿主协议不支持必需动作 ${requiredAction}`,
      };
    }
  }
  return {
    ok: true,
    reason: null,
    protocolVersion: protoVer,
    supervisorVersion: supVer,
    capabilities: caps,
    instanceId: hs.data?.instance_id || null,
  };
}

/**
 * 校验指定运行时代目录完整性（<root>/runtime/versions/<genId>/）。只读零写盘。
 */
function verifyGenerationDir(root, genId) {
  if (!genId || typeof genId !== 'string' || !/^[A-Za-z0-9._-]{1,128}$/.test(genId)) {
    return { valid: false, reason: 'invalid_generation_id' };
  }
  const genDir = path.join(root, 'runtime', 'versions', genId);
  if (!fs.existsSync(path.join(genDir, '.complete'))) {
    return { valid: false, reason: 'incomplete_generation' };
  }
  const manifest = readJsonSafe(path.join(genDir, 'manifest.json'));
  if (!manifest || manifest.id !== genId || manifest.platform !== 'win32-x64') {
    return { valid: false, reason: 'manifest_invalid' };
  }
  const pythonPath = path.join(genDir, 'python', 'python.exe');
  const gatewayDir = path.join(genDir, 'gateway');
  const gwServer = path.join(gatewayDir, 'atlasfabric_gateway', 'server.py');
  const consolePath = path.join(genDir, 'console', 'index.html');
  for (const [label, fp] of [
    ['python_missing', pythonPath],
    ['gateway_server_missing', gwServer],
    ['console_missing', consolePath],
  ]) {
    if (!fs.existsSync(fp)) return { valid: false, reason: label };
  }
  if (typeof manifest.console_sha256 === 'string' && manifest.console_sha256) {
    if (sha256File(consolePath) !== manifest.console_sha256.toLowerCase()) {
      return { valid: false, reason: 'console_sha_mismatch' };
    }
  }
  return {
    valid: true,
    id: genId,
    version: manifest.version,
    digest: manifest.digest,
    dir: genDir,
    pythonPath,
    gatewayDir,
    consolePath,
    manifest,
  };
}

/**
 * 同卷隔离准备不可变 Windows 新运行时代目录（<root>/runtime/versions/<version>-<digest>/）。
 * 绝不修改 runtime/active.json，绝不触碰旧运行时代目录（运行中 DLL/EXE 锁定时零冲突）。
 */
function stageWindowsGenerationFromTgz({ root, tgzPath, expectedVersion, expectedSha256 }) {
  // 1. 审计外层 npm tgz 完整性与路径安全（阻断路径穿越、损坏摘要与截断）
  auditTarballEntries(tgzPath, {
    expectedSha256,
    requireEntries: [
      'package/package.json',
      'package/console/index.html',
      `package/vendor/${WIN_RUNTIME}/python.tar.gz`,
      `package/vendor/${WIN_RUNTIME}/VERSION`,
    ],
    maxEntries: 60000,
    maxTotalBytes: 1024 * 1024 * 1024,
    forbidLinks: false, // 内层 Windows python.tar.gz 严禁符号链接/硬链接
  });

  const versionsDir = path.join(root, 'runtime', 'versions');
  fs.mkdirSync(versionsDir, { recursive: true, mode: 0o700 });
  const pkgStage = path.join(versionsDir, `.stage-pkg-${process.pid}-${randomBytes(4).toString('hex')}`);
  let genStage = null;
  fs.mkdirSync(pkgStage, { recursive: true, mode: 0o700 });

  try {
    const extractOuter = spawnSync(tarBinary(), ['-xzf', tgzPath, '-C', pkgStage], {
      encoding: 'utf8',
      stdio: 'pipe',
      windowsHide: true,
    });
    if (extractOuter.status !== 0) {
      throw new Error(`目标产品包解包失败（tar exit ${extractOuter.status}）：${(extractOuter.stderr || '').trim()}`);
    }
    const pkgDir = path.join(pkgStage, 'package');
    const pkgJson = readJsonSafe(path.join(pkgDir, 'package.json'));
    if (!pkgJson || pkgJson.version !== expectedVersion) {
      throw new Error(`目标包内 package.json 版本不符（期望 ${expectedVersion}，实得 ${pkgJson?.version ?? 'missing'}）`);
    }
    const rtDir = path.join(pkgDir, 'vendor', WIN_RUNTIME);
    const pyTgz = path.join(rtDir, 'python.tar.gz');
    const verMeta = readJsonSafe(path.join(rtDir, 'VERSION'));
    const srcGw = path.join(rtDir, 'gateway');
    const srcConsole = path.join(pkgDir, 'console', 'index.html');
    if (!verMeta || typeof verMeta.sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(verMeta.sha256)) {
      throw new Error('目标包 Windows VERSION 摘要缺失或损坏');
    }
    if (!fs.existsSync(path.join(srcGw, 'atlasfabric_gateway', 'server.py'))) {
      throw new Error('目标包 Windows gateway 源码缺失');
    }
    if (!fs.existsSync(srcConsole)) {
      throw new Error('目标包 console/index.html 缺失');
    }

    const consoleSha = sha256File(srcConsole);
    const genDigest = createHash('sha256')
      .update(`${expectedVersion}:${verMeta.sha256.toLowerCase()}:${consoleSha}`)
      .digest('hex')
      .slice(0, 12);
    const genId = `${expectedVersion}-${genDigest}`;

    // 幂等：目标不可变目录已完整存在时直接复核返回，不重复解包、不写盘
    const existing = verifyGenerationDir(root, genId);
    if (existing.valid) {
      return {
        generationId: genId,
        version: expectedVersion,
        digest: genDigest,
        dir: existing.dir,
        consoleSha,
        alreadyStaged: true,
      };
    }

    // 审计内层 Windows python.tar.gz（严禁路径穿越、重解析点、保留设备名、大小写冲突）
    const pyAudit = auditTarballEntries(pyTgz, {
      expectedSha256: verMeta.sha256,
      requireEntries: ['python/python.exe'],
      forbidLinks: true,
    });

    genStage = path.join(versionsDir, `.tmp-${genId}-${process.pid}-${randomBytes(4).toString('hex')}`);
    fs.mkdirSync(genStage, { recursive: true, mode: 0o700 });
    const extractPy = spawnSync(tarBinary(), ['-xzf', pyTgz, '-C', genStage], {
      encoding: 'utf8',
      stdio: 'pipe',
      windowsHide: true,
    });
    if (extractPy.status !== 0 || !fs.existsSync(path.join(genStage, 'python', 'python.exe'))) {
      throw new Error(`目标 Windows 运行时解包失败（tar exit ${extractPy.status}）：${(extractPy.stderr || '').trim()}`);
    }

    fs.cpSync(srcGw, path.join(genStage, 'gateway'), { recursive: true });
    fs.mkdirSync(path.join(genStage, 'console'), { recursive: true });
    fs.copyFileSync(srcConsole, path.join(genStage, 'console', 'index.html'));

    const manifest = {
      schema_version: 1,
      id: genId,
      version: expectedVersion,
      digest: genDigest,
      platform: 'win32-x64',
      python_version: verMeta.python || '3.11.18',
      python_sha256: pyAudit.sha256,
      console_sha256: consoleSha,
      entry_count: pyAudit.entryCount,
      total_bytes: pyAudit.totalBytes,
      python_rel: 'python/python.exe',
      gateway_rel: 'gateway',
      console_rel: 'console/index.html',
    };
    atomicWriteFsync(path.join(genStage, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`);
    atomicWriteFsync(path.join(genStage, '.complete'), `${genId}\n`);

    const finalDir = path.join(versionsDir, genId);
    if (fs.existsSync(finalDir)) {
      // 仅清理未完成的残缺目标目录（绝不删除当前激活代）
      const active = readActiveGeneration(root);
      if (active.valid && active.id === genId) {
        fs.rmSync(genStage, { recursive: true, force: true });
        genStage = null;
      } else {
        fs.rmSync(finalDir, { recursive: true, force: true });
        fs.renameSync(genStage, finalDir);
        genStage = null;
      }
    } else {
      fs.renameSync(genStage, finalDir);
      genStage = null;
    }

    const verified = verifyGenerationDir(root, genId);
    if (!verified.valid) {
      throw new Error(`目标代目录提交后复检失败：${verified.reason}`);
    }
    return {
      generationId: genId,
      version: expectedVersion,
      digest: genDigest,
      dir: verified.dir,
      consoleSha,
      alreadyStaged: false,
    };
  } finally {
    try { fs.rmSync(pkgStage, { recursive: true, force: true }); } catch { /* ignore */ }
    if (genStage && path.basename(genStage).startsWith('.tmp-')) {
      try { fs.rmSync(genStage, { recursive: true, force: true }); } catch { /* ignore */ }
    }
  }
}

/**
 * 读取并严格校验 active.json：存在但 JSON 损坏时 fail-closed 抛错（触发 recovery_required）。
 */
function readActivePointerStrict(root) {
  const activePath = path.join(root, 'runtime', 'active.json');
  if (!fs.existsSync(activePath)) return null;
  let parsed;
  try {
    parsed = JSON.parse(fs.readFileSync(activePath, 'utf8'));
  } catch (e) {
    throw new Error(`active_pointer_corrupted: ${activePath} (${e.message})`);
  }
  if (!parsed || typeof parsed !== 'object' || !parsed.current || typeof parsed.current.id !== 'string') {
    throw new Error(`active_pointer_corrupted: 缺少有效 current 指针 (${activePath})`);
  }
  return parsed;
}

/**
 * 原子切换 runtime/active.json（携 transaction_id，fsync + rename）。
 * AC-35c：若 active.json 已指向同一 targetGenId 且 transaction_id===jobId，零写入直接返回！
 */
function atomicSwitchActivePointer({ root, targetGenId, jobId, onBeforeWrite = null, onAfterWrite = null }) {
  const target = verifyGenerationDir(root, targetGenId);
  if (!target.valid) {
    throw new Error(`目标运行时代不可用（${targetGenId}：${target.reason}）`);
  }
  const cur = readActivePointerStrict(root);
  if (cur && cur.current && cur.current.id === targetGenId && cur.transaction_id === jobId) {
    return { switched: false, alreadySwitched: true, active: cur };
  }

  const nextActive = {
    schema_version: 1,
    transaction_id: jobId,
    current: {
      id: target.id,
      version: target.version,
      digest: target.digest,
      platform: 'win32-x64',
    },
    previous: cur && cur.current && cur.current.id !== target.id
      ? cur.current
      : (cur && cur.previous ? cur.previous : null),
  };

  if (typeof onBeforeWrite === 'function') onBeforeWrite(nextActive);

  const runtimeDir = path.join(root, 'runtime');
  const activePath = path.join(runtimeDir, 'active.json');
  atomicWriteFsync(activePath, `${JSON.stringify(nextActive, null, 2)}\n`);

  const markerDir = path.join(runtimeDir, WIN_RUNTIME);
  fs.mkdirSync(markerDir, { recursive: true, mode: 0o700 });
  atomicWriteFsync(path.join(markerDir, '.extracted'), `${target.version}\n`);

  if (typeof onAfterWrite === 'function') onAfterWrite(nextActive);
  return { switched: true, alreadySwitched: false, active: nextActive };
}

/**
 * 单次回退恢复 runtime/active.json 指向 previous 代（指针损坏或旧代缺失时 fail-closed → recovery_required）。
 */
function atomicRestoreActivePointer({ root, previousGen = null, jobId }) {
  const cur = readActivePointerStrict(root); // 若 active.json 已损坏则直接抛 active_pointer_corrupted
  const prevId = (cur && cur.previous && cur.previous.id) || (previousGen && previousGen.id) || '';
  if (!prevId) {
    throw new Error('rollback_previous_generation_missing: 无可恢复上一代标识');
  }
  const prev = verifyGenerationDir(root, prevId);
  if (!prev.valid) {
    throw new Error(`rollback_previous_generation_invalid: ${prevId} (${prev.reason})`);
  }
  const restored = {
    schema_version: 1,
    transaction_id: jobId,
    rolled_back: true,
    current: {
      id: prev.id,
      version: prev.version,
      digest: prev.digest,
      platform: 'win32-x64',
    },
    previous: null,
  };
  const runtimeDir = path.join(root, 'runtime');
  atomicWriteFsync(path.join(runtimeDir, 'active.json'), `${JSON.stringify(restored, null, 2)}\n`);
  const markerDir = path.join(runtimeDir, WIN_RUNTIME);
  fs.mkdirSync(markerDir, { recursive: true, mode: 0o700 });
  atomicWriteFsync(path.join(markerDir, '.extracted'), `${prev.version}\n`);
  return restored;
}

function winTxnStatePath(jobsDir, jobId) {
  return path.join(jobsDir, `win-txn-${jobId}.json`);
}

function loadWinTxnState(jobsDir, jobId) {
  return readJsonSafe(winTxnStatePath(jobsDir, jobId)) || {};
}

function saveWinTxnState(jobsDir, jobId, patch) {
  const cur = loadWinTxnState(jobsDir, jobId);
  const next = { ...cur, ...patch, updatedAt: Date.now() };
  atomicWriteFsync(winTxnStatePath(jobsDir, jobId), `${JSON.stringify(next, null, 2)}\n`);
  return next;
}

function installedPrefixVersion(prefix) {
  if (!prefix) return null;
  const candidates = [
    path.join(prefix, 'node_modules', '@atlaswork', 'atlasfabric', 'package.json'),
    path.join(prefix, 'lib', 'node_modules', '@atlaswork', 'atlasfabric', 'package.json'),
  ];
  for (const p of candidates) {
    const pkg = readJsonSafe(p);
    if (pkg && typeof pkg.version === 'string') return pkg.version;
  }
  return null;
}

/**
 * 同步本机 HTTP 校验（零外部调用：/healthz + /api/status 版本 + /admin/pools/dry-run）。
 * 在 Windows 同步 handler 中经本代隔离 python.exe 或当前 node 短脚本执行，不依赖任何代理。
 */
function defaultVerifyWindowsLiveInstance({ job, targetGenId, supStatus }) {
  const d = supStatus?.data || {};
  if (!d.child_pid || d.active_generation_id !== targetGenId) {
    throw new Error(`新代进程归属不符（pid=${d.child_pid ?? 'none'}，gen=${d.active_generation_id ?? 'none'}，期望=${targetGenId}）`);
  }
  if (d.running_version && d.running_version !== job.target.version) {
    throw new Error(`新代运行版本不符（实得 ${d.running_version}，期望 ${job.target.version}）`);
  }
  const port = d.port || job.instance?.port || 9200;
  const probeCode = `
    (async () => {
      const base = 'http://127.0.0.1:${port}';
      const h = await fetch(base + '/healthz', { signal: AbortSignal.timeout(4000) });
      if (!h.ok) throw new Error('healthz HTTP ' + h.status);
      const s = await (await fetch(base + '/api/status', { signal: AbortSignal.timeout(4000) })).json();
      if (s.version !== ${JSON.stringify(job.target.version)}) {
        throw new Error('status.version mismatch: ' + s.version);
      }
      const dr = await fetch(base + '/admin/pools/dry-run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
        signal: AbortSignal.timeout(4000),
      });
      if (dr.status >= 500) throw new Error('pools/dry-run HTTP ' + dr.status);
      const dj = await dr.json();
      if (typeof dj !== 'object' || dj === null) throw new Error('pools/dry-run invalid');
      process.stdout.write(JSON.stringify({ ok: true, version: s.version, external_calls: 0 }));
    })().catch((e) => { process.stderr.write(String(e && e.message || e)); process.exit(1); });
  `;
  const r = spawnSync(process.execPath, ['-e', probeCode], {
    encoding: 'utf8',
    timeout: 15000,
    windowsHide: true,
    env: {
      ...process.env,
      HTTP_PROXY: '',
      HTTPS_PROXY: '',
      ALL_PROXY: '',
      http_proxy: '',
      https_proxy: '',
      all_proxy: '',
    },
  });
  if (r.status !== 0) {
    throw new Error(`新代本地健康与合成推理验证失败：${(r.stderr || r.stdout || '').trim()}`);
  }
  return readJsonSafe(r.stdout) || { ok: true };
}

/**
 * 构造 Windows U2 升级事务 handler 集合（接入 Go Supervisor 维护态、双代目录、原子指针与单次回退）。
 * 所有外部依赖均可注入（runner/markerReader/ctlFn/stageFn/verifyLiveFn/hooks），全平台可单测且实机直跑。
 */
function makeWindowsUpgradeHandlers({
  jobsDir,
  job,
  binDir = __dirname,
  runner,
  markerReader,
  cacheDir,
  backupFn,
  ctlFn = null,
  stageFn = null,
  verifyLiveFn = null,
  hooks = {},
}) {
  const run = runner ?? ((cmd, args) => {
    const r = spawnNpmSync(args, { encoding: 'utf8' });
    return r.status ?? 1;
  });
  const invokeSup = ctlFn ?? ((req) => {
    const binPath = resolveAvailableSupervisorBin({ binDir, root: job.root });
    if (!binPath) return { ok: false, error: 'supervisor_binary_missing' };
    return callSupervisorCtl({ binPath, root: job.root, ...req });
  });
  const doStage = stageFn ?? stageWindowsGenerationFromTgz;
  const verifyLive = verifyLiveFn ?? defaultVerifyWindowsLiveInstance;
  const readMarker = markerReader ?? (() => {
    const act = readActiveGeneration(job.root);
    return act.valid ? act.version : null;
  });
  const maintFile = () => path.join(job.root, '.upgrade-maintenance');
  const tgzFor = (version, sha256) => path.join(
    cacheDir ?? path.join(jobsDir, 'cache'),
    `atlaswork-atlasfabric-${version}-${sha256.slice(0, 12)}.tgz`,
  );

  return {
    rehearse() {
      // 1. 核对双方离线缓存原件 SHA-256
      for (const [version, sha256] of [
        [job.source.version, job.source.sha256],
        [job.target.version, job.target.sha256],
      ]) {
        const tgz = tgzFor(version, sha256);
        if (!fs.existsSync(tgz)) throw new Error(`离线材料缺失：${tgz}`);
        const actual = sha256File(tgz);
        if (actual !== sha256) throw new Error(`离线材料摘要不符：${tgz}`);
      }
      // 2. 再次核对宿主能力（旧宿主停机前拒绝，零停机——AC-35b）
      const cap = probeWindowsSupervisorCapability({ root: job.root, binDir, ctlFn: invokeSup });
      if (!cap.ok) {
        throw new Error(`宿主不兼容（${cap.reason}）：${cap.detail}`);
      }
      // 3. 记录当前活跃代（供回退），同卷准备不可变目标目录（不改 active.json、不碰旧代锁文件）
      const curPtr = readActivePointerStrict(job.root);
      const staged = doStage({
        root: job.root,
        tgzPath: tgzFor(job.target.version, job.target.sha256),
        expectedVersion: job.target.version,
        expectedSha256: job.target.sha256,
      });
      saveWinTxnState(jobsDir, job.jobId, {
        previousGeneration: curPtr?.current ?? null,
        targetGenerationId: staged.generationId,
        targetVersion: job.target.version,
        sourceVersion: job.source.version,
      });
      return `rehearsed:${staged.generationId}`;
    },

    drain() {
      atomicWriteFsync(maintFile(), JSON.stringify({ jobId: job.jobId, at: Date.now() }));
      const res = invokeSup({
        action: 'enter_maintenance',
        requestId: `maint-enter-${job.jobId}`,
        params: { job_id: job.jobId, drain_child: true, drain_timeout_ms: 25000 },
        timeoutMs: 35000,
      });
      if (!res || !res.ok) {
        throw new Error(`宿主进入维护排空失败（${res?.error || 'unknown'}）：${res?.detail || ''}`);
      }
      return 'maintenance-drained';
    },

    backup() {
      const ref = backupFn();
      return ref;
    },

    cancel() {
      try {
        invokeSup({
          action: 'exit_maintenance',
          requestId: `maint-cancel-${job.jobId}`,
          params: { job_id: job.jobId, recovery_required: false },
          timeoutMs: 25000,
        });
      } catch { /* 尽力恢复 */ }
      try { fs.unlinkSync(maintFile()); } catch { /* 已清容忍 */ }
      return 'maintenance-cancelled';
    },

    switch() {
      const txn = loadWinTxnState(jobsDir, job.jobId);
      const targetTgz = tgzFor(job.target.version, job.target.sha256);
      if (!fs.existsSync(targetTgz)) throw new Error(`目标包缺失（离线材料不全）：${targetTgz}`);

      let targetGenId = txn.targetGenerationId;
      if (!targetGenId || !verifyGenerationDir(job.root, targetGenId).valid) {
        const staged = doStage({
          root: job.root,
          tgzPath: targetTgz,
          expectedVersion: job.target.version,
          expectedSha256: job.target.sha256,
        });
        targetGenId = staged.generationId;
        saveWinTxnState(jobsDir, job.jobId, { targetGenerationId: targetGenId });
      }

      // 幂等检查：若崩溃恢复时包已装好且指针已指向本事务，则禁止第二次安装与重复写指针（AC-35c）
      const curPtr = readActivePointerStrict(job.root);
      const alreadySwitchedThisJob = Boolean(
        curPtr && curPtr.current && curPtr.current.id === targetGenId && curPtr.transaction_id === job.jobId,
      );

      if (!alreadySwitchedThisJob || installedPrefixVersion(job.prefix) !== job.target.version) {
        const rc = run('npm', ['install', '-g', '--prefix', job.prefix, targetTgz, '--no-audit', '--no-fund']);
        if (rc !== 0) throw new Error(`npm install 退出码 ${rc}`);
        saveWinTxnState(jobsDir, job.jobId, { npmInstalledVersion: job.target.version });
      }

      // 原子替换 active.json（携 transaction_id；同事务恢复零重复写——AC-35c）
      atomicSwitchActivePointer({
        root: job.root,
        targetGenId,
        jobId: job.jobId,
        onBeforeWrite: hooks.onBeforePointerWrite,
        onAfterWrite: hooks.onAfterPointerWrite,
      });

      // AC-35c 断点①注入钩子（指针已替换、迁移至 verifying 之前）
      if (typeof hooks.afterPointerSwitch === 'function') {
        hooks.afterPointerSwitch({ targetGenId, jobId: job.jobId });
      }

      // 经受控宿主管道在维护态内启动并核验目标新代
      const sw = invokeSup({
        action: 'switch_generation',
        requestId: `switch-gen-${job.jobId}-${targetGenId}`,
        params: { job_id: job.jobId, generation_id: targetGenId },
        timeoutMs: 45000,
      });
      if (!sw || !sw.ok) {
        throw new Error(`宿主切代启动失败（${sw?.error || 'unknown'}）：${sw?.detail || ''}`);
      }
      return `switched:${targetGenId}`;
    },

    verify() {
      const txn = loadWinTxnState(jobsDir, job.jobId);
      const targetGenId = txn.targetGenerationId;
      const active = readActiveGeneration(job.root);
      if (!active.valid) {
        throw new Error(`新代指针或清单校验失败：${active.reason}`);
      }
      if (targetGenId && active.id !== targetGenId) {
        throw new Error(`活跃代与事务目标不符（实得 ${active.id}，期望 ${targetGenId}）`);
      }
      const marker = readMarker();
      if (marker !== job.target.version) {
        throw new Error(`marker 版本不符（marker=${marker}，目标=${job.target.version}）——安装事实未达成`);
      }
      const cliVer = installedPrefixVersion(job.prefix);
      if (cliVer && cliVer !== job.target.version) {
        throw new Error(`CLI 包版本不符（实得 ${cliVer}，目标=${job.target.version}）`);
      }
      const supSt = invokeSup({ action: 'status', timeoutMs: 5000 });
      if (!supSt || !supSt.ok) {
        throw new Error(`验证阶段宿主不可达：${supSt?.error || 'unknown'}`);
      }
      verifyLive({ job, targetGenId: active.id, supStatus: supSt });
      return `verified:${active.id}`;
    },

    finalize() {
      // AC-35c 断点②注入钩子（committed 落盘后、finalize 完成前）
      if (typeof hooks.beforeFinalize === 'function') {
        hooks.beforeFinalize({ jobId: job.jobId });
      }
      const res = invokeSup({
        action: 'exit_maintenance',
        requestId: `maint-finalize-${job.jobId}`,
        params: { job_id: job.jobId, recovery_required: false },
        timeoutMs: 35000,
      });
      if (!res || !res.ok) {
        throw new Error(`提交后退出维护失败（${res?.error || 'unknown'}）：${res?.detail || ''}`);
      }
      try { fs.unlinkSync(maintFile()); } catch { /* 已清容忍 */ }
      return `finalized:${res.data?.state || 'ok'}`;
    },

    rollback() {
      const txn = loadWinTxnState(jobsDir, job.jobId);
      const sourceTgz = tgzFor(job.source.version, job.source.sha256);
      try {
        if (!fs.existsSync(sourceTgz)) {
          throw new Error(`回退包缺失：${sourceTgz}`);
        }
        // 1. 恢复 active.json 指向旧代（若指针损坏或旧代缺失则直接抛错 → recovery_required，保留两代）
        const restored = atomicRestoreActivePointer({
          root: job.root,
          previousGen: txn.previousGeneration,
          jobId: job.jobId,
        });
        // 2. 回装旧版 npm 包
        const rc = run('npm', ['install', '-g', '--prefix', job.prefix, sourceTgz, '--no-audit', '--no-fund']);
        if (rc !== 0) throw new Error(`回装退出码 ${rc}`);
        // 3. 启动并复验旧代
        const sw = invokeSup({
          action: 'switch_generation',
          requestId: `rollback-gen-${job.jobId}-${restored.current.id}`,
          params: { job_id: job.jobId, generation_id: restored.current.id },
          timeoutMs: 45000,
        });
        if (!sw || !sw.ok) {
          throw new Error(`回退拉起旧代失败（${sw?.error || 'unknown'}）：${sw?.detail || ''}`);
        }
        const ex = invokeSup({
          action: 'exit_maintenance',
          requestId: `rollback-exit-${job.jobId}`,
          params: { job_id: job.jobId, recovery_required: false },
          timeoutMs: 35000,
        });
        if (!ex || !ex.ok) {
          throw new Error(`回退退出维护失败（${ex?.error || 'unknown'}）：${ex?.detail || ''}`);
        }
        try { fs.unlinkSync(maintFile()); } catch { /* 恢复写入 */ }
        return `rolled-back-to:${restored.current.id}`;
      } catch (err) {
        // 回退失败 → 宿主转 recovery_required（禁止自动拉起与 reset），保留两代与日志供人工恢复
        try {
          invokeSup({
            action: 'exit_maintenance',
            requestId: `recovery-enter-${job.jobId}`,
            params: { job_id: job.jobId, recovery_required: true },
            timeoutMs: 15000,
          });
        } catch { /* 尽力锁定 recovery_required */ }
        throw err;
      }
    },
  };
}

module.exports = {
  WIN_RUNTIME,
  isWindowsJob,
  spawnNpmSync,
  probeWindowsSupervisorCapability,
  verifyGenerationDir,
  stageWindowsGenerationFromTgz,
  readActivePointerStrict,
  atomicSwitchActivePointer,
  atomicRestoreActivePointer,
  makeWindowsUpgradeHandlers,
};

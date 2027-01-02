// 启动器零依赖函数层（实施计划 Task 4 + Task 6 + Phase 7 WIN1）：
// 平台映射、参数构造、安全归档审计、单写者原子运行时解包与版本代管理。
'use strict';
const { spawnSync } = require('node:child_process');
const { createHash, randomBytes } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const zlib = require('node:zlib');

const RUNTIMES = {
  'darwin+arm64': 'atlasfabric-runtime-darwin-arm64',
  'linux+x64': 'atlasfabric-runtime-linux-x64',
  'win32+x64': 'atlasfabric-runtime-win32-x64',
};

const WIN_RESERVED_RE = /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$/i;
const GEN_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;

function isWindowsRuntime(runtime) {
  return runtime === 'atlasfabric-runtime-win32-x64';
}

function pickRuntime(platform, arch) {
  const name = RUNTIMES[`${platform}+${arch}`];
  if (!name) {
    throw new Error(`不支持的平台 ${platform}/${arch}：AtlasFabric 0.1.x 提供 darwin-arm64、linux-x64 与 win32-x64 运行时`);
  }
  return name;
}

// tray：网关子进程是否带 --tray。缺省（undefined）=开启——托盘随 start 默认拉起，
// 显式 false（start --no-tray）才不带。无头环境的跳过归网关侧托盘伴侣自检
//（R-O6-2），launcher 不做平台判断。
function buildStartArgs({ root, host, port, console, tray, proxyMode, generationId }) {
  const args = ['-m', 'atlasfabric_gateway', '--root', String(root), '--host', String(host), '--port', String(port)];
  if (console) args.push('--console', String(console));
  if (tray !== false) args.push('--tray');
  if (proxyMode) args.push('--proxy-mode', String(proxyMode));
  if (generationId) args.push('--generation-id', String(generationId));
  return args;
}

// 控制台单文件：Windows 已激活代优先从 <root>/runtime/versions/<id>/console/index.html 读取
// （AC-31c：运行时代独立完整，不依赖 npm prefix 内非 CLI 资产）；其余沿用包根 console/index.html。
function consoleIndexPath({ binDir, root, runtime } = {}) {
  if (root && isWindowsRuntime(runtime)) {
    const active = readActiveGeneration(root);
    if (active.valid && active.consolePath) return active.consolePath;
  }
  return path.join(binDir, '..', 'console', 'index.html');
}

function packagedRuntimeTarball(binDir, runtime) {
  return path.join(binDir, '..', 'vendor', runtime, 'python.tar.gz');
}

function packagedRuntimeVersionFile(binDir, runtime) {
  return path.join(binDir, '..', 'vendor', runtime, 'VERSION');
}

function extractedPythonPath(root, runtime) {
  if (isWindowsRuntime(runtime)) {
    const active = readActiveGeneration(root);
    if (active.valid && active.pythonPath) return active.pythonPath;
    return path.join(root, 'runtime', runtime, 'python', 'python.exe');
  }
  return path.join(root, 'runtime', runtime, 'python', 'bin', 'python3.11');
}

function packagedVersion(binDir) {
  try {
    return JSON.parse(fs.readFileSync(path.join(binDir, '..', 'package.json'), 'utf8')).version || '';
  } catch {
    return '';
  }
}

function sha256File(filePath) {
  return createHash('sha256').update(fs.readFileSync(filePath)).digest('hex');
}

function parseOctal(buf, start, len) {
  const raw = buf.subarray(start, start + len).toString('utf8').replace(/[\0 ]+$/, '');
  if (!raw) return 0;
  if (!/^[0-7]+$/.test(raw)) {
    throw new Error(`tar 归档头非八进制字段：${JSON.stringify(raw)}`);
  }
  return parseInt(raw, 8);
}

function parsePaxPath(payloadBuf) {
  const text = payloadBuf.toString('utf8');
  let off = 0;
  while (off < text.length) {
    const sp = text.indexOf(' ', off);
    if (sp < 0) break;
    const recLen = parseInt(text.slice(off, sp), 10);
    if (!Number.isInteger(recLen) || recLen <= 0) break;
    const rec = text.slice(sp + 1, off + recLen);
    if (rec.startsWith('path=')) {
      return rec.slice(5).replace(/\n$/, '');
    }
    off += recLen;
  }
  return null;
}

/**
 * 零依赖 tar.gz 安全审计（Phase 7 WIN1 / AC-31b）：
 * - 核对整包 SHA-256（若提供 expectedSha256）；
 * - 逐条目检查 ustar/PAX/GNU-LongName：拒绝路径穿越、绝对路径/盘符、符号链接/硬链接（重解析点）、
 *   Windows 保留设备名、大小写冲突以及条目数/总字节超限；
 * - 核对 requireEntries 必含项。
 */
function auditTarballEntries(tgzPath, {
  expectedSha256 = null,
  requireEntries = [],
  maxEntries = 30000,
  maxTotalBytes = 512 * 1024 * 1024,
  forbidLinks = true,
} = {}) {
  if (!fs.existsSync(tgzPath)) {
    throw new Error(`归档缺失：${tgzPath}`);
  }
  const gzBuf = fs.readFileSync(tgzPath);
  const actualSha = createHash('sha256').update(gzBuf).digest('hex');
  if (expectedSha256 && actualSha !== String(expectedSha256).toLowerCase()) {
    throw new Error(`归档 SHA-256 摘要不符（期望 ${expectedSha256}，实得 ${actualSha}）`);
  }
  let raw;
  try {
    raw = zlib.gunzipSync(gzBuf);
  } catch (e) {
    throw new Error(`归档损坏（gzip 解压失败）：${e.message}`);
  }

  const seenLower = new Map();
  const present = new Set();
  let entryCount = 0;
  let totalBytes = 0;
  let nextPaxPath = null;
  let nextLongName = null;

  for (let off = 0; off + 512 <= raw.length; ) {
    const hdr = raw.subarray(off, off + 512);
    if (hdr.every((b) => b === 0)) break;

    const storedChk = parseOctal(hdr, 148, 8);
    let calcChk = 0;
    for (let i = 0; i < 512; i++) calcChk += (i >= 148 && i < 156) ? 0x20 : hdr[i];
    if (calcChk !== storedChk) {
      throw new Error(`归档头校验和损坏（offset=${off}）`);
    }

    const typeflag = hdr.subarray(156, 157).toString('utf8') || '0';
    const size = parseOctal(hdr, 124, 12);
    const dataStart = off + 512;
    const dataBlocks = Math.ceil(size / 512) * 512;
    if (dataStart + size > raw.length) {
      throw new Error(`归档截断（offset=${off}，size=${size}）`);
    }

    if (typeflag === 'x') {
      nextPaxPath = parsePaxPath(raw.subarray(dataStart, dataStart + size));
      off = dataStart + dataBlocks;
      continue;
    }
    if (typeflag === 'g') {
      off = dataStart + dataBlocks;
      continue;
    }
    if (typeflag === 'L') {
      nextLongName = raw.subarray(dataStart, dataStart + size).toString('utf8').replace(/\0.*$/, '');
      off = dataStart + dataBlocks;
      continue;
    }

    const nameField = hdr.subarray(0, 100).toString('utf8').replace(/\0.*$/, '');
    const prefixField = hdr.subarray(345, 500).toString('utf8').replace(/\0.*$/, '');
    const rawPath = nextLongName || nextPaxPath || (prefixField ? `${prefixField}/${nameField}` : nameField);
    nextPaxPath = null;
    nextLongName = null;

    if (forbidLinks && (typeflag === '1' || typeflag === '2')) {
      throw new Error(`归档含禁止的符号链接或硬链接（重解析点）：${rawPath}`);
    }
    if (typeflag !== '0' && typeflag !== '\0' && typeflag !== '5') {
      throw new Error(`归档含非常规条目类型 ${JSON.stringify(typeflag)}：${rawPath}`);
    }

    const norm = rawPath.replace(/\\/g, '/');
    if (!norm || norm.startsWith('/') || /^[A-Za-z]:/.test(norm)) {
      throw new Error(`归档含非法绝对路径或盘符：${rawPath}`);
    }
    const clean = norm.replace(/^\.\//, '').replace(/\/+$/, '');
    if (!clean) {
      off = dataStart + dataBlocks;
      continue;
    }
    const parts = clean.split('/');
    for (const seg of parts) {
      if (seg === '..') {
        throw new Error(`归档含非法路径穿越（..）：${rawPath}`);
      }
      if (WIN_RESERVED_RE.test(seg)) {
        throw new Error(`归档含 Windows 保留设备名 ${seg}：${rawPath}`);
      }
      if (seg.endsWith(' ') || seg.endsWith('.')) {
        throw new Error(`归档含 Windows 非法尾随空格或点：${rawPath}`);
      }
    }

    const low = clean.toLowerCase();
    const prev = seenLower.get(low);
    if (prev && prev !== clean) {
      throw new Error(`归档存在 Windows 大小写冲突：${prev} vs ${clean}`);
    }
    seenLower.set(low, clean);
    present.add(clean);

    entryCount += 1;
    totalBytes += size;
    if (entryCount > maxEntries) {
      throw new Error(`归档条目数超过安全上限（${maxEntries}）`);
    }
    if (totalBytes > maxTotalBytes) {
      throw new Error(`归档解压总大小超过安全上限（${maxTotalBytes} 字节）`);
    }

    off = dataStart + dataBlocks;
  }

  for (const req of requireEntries) {
    const reqClean = String(req).replace(/\\/g, '/').replace(/^\/+|\/+$/g, '');
    if (!present.has(reqClean)) {
      throw new Error(`归档缺少必需条目：${reqClean}`);
    }
  }
  return { sha256: actualSha, entryCount, totalBytes };
}

function readJsonSafe(p) {
  try {
    return JSON.parse(fs.readFileSync(p, 'utf8'));
  } catch {
    return null;
  }
}

/** 只读校验 Windows 已激活运行时代（runtime/active.json → runtime/versions/<id>/）。零写盘。 */
function readActiveGeneration(root) {
  if (!root) return { valid: false, reason: 'no_root', current: null };
  const activePath = path.join(root, 'runtime', 'active.json');
  const active = readJsonSafe(activePath);
  if (!active || typeof active !== 'object' || !active.current || typeof active.current !== 'object') {
    return { valid: false, reason: 'active_missing', current: null };
  }
  const cur = active.current;
  const id = typeof cur.id === 'string' ? cur.id : '';
  if (!GEN_ID_RE.test(id)) {
    return { valid: false, reason: 'invalid_generation_id', current: cur };
  }
  const genDir = path.join(root, 'runtime', 'versions', id);
  const manifestPath = path.join(genDir, 'manifest.json');
  const completePath = path.join(genDir, '.complete');
  if (!fs.existsSync(completePath)) {
    return { valid: false, reason: 'incomplete_generation', current: cur };
  }
  const manifest = readJsonSafe(manifestPath);
  if (!manifest || manifest.id !== id || manifest.platform !== 'win32-x64') {
    return { valid: false, reason: 'manifest_invalid', current: cur };
  }
  const pythonPath = path.join(genDir, 'python', 'python.exe');
  const gatewayDir = path.join(genDir, 'gateway');
  const gatewayInit = path.join(gatewayDir, 'atlasfabric_gateway', '__init__.py');
  const gatewayServer = path.join(gatewayDir, 'atlasfabric_gateway', 'server.py');
  const consolePath = path.join(genDir, 'console', 'index.html');
  for (const [label, fp] of [
    ['python_missing', pythonPath],
    ['gateway_init_missing', gatewayInit],
    ['gateway_server_missing', gatewayServer],
    ['console_missing', consolePath],
  ]) {
    if (!fs.existsSync(fp)) {
      return { valid: false, reason: label, current: cur };
    }
  }
  if (typeof manifest.console_sha256 === 'string' && manifest.console_sha256) {
    if (sha256File(consolePath) !== manifest.console_sha256) {
      return { valid: false, reason: 'console_sha_mismatch', current: cur };
    }
  }
  return {
    valid: true,
    reason: null,
    id,
    version: manifest.version,
    digest: manifest.digest,
    dir: genDir,
    pythonPath,
    gatewayDir,
    consolePath,
    manifest,
    previous: active.previous ?? null,
  };
}

function pidAliveSimple(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (e) {
    return e && e.code === 'EPERM';
  }
}

function sleepSync(ms) {
  const sab = new SharedArrayBuffer(4);
  Atomics.wait(new Int32Array(sab), 0, 0, ms);
}

function acquireExtractLock(runtimeDir, { timeoutMs = 60000 } = {}) {
  fs.mkdirSync(runtimeDir, { recursive: true, mode: 0o700 });
  const lockPath = path.join(runtimeDir, '.extract.lock');
  const deadline = Date.now() + timeoutMs;
  while (true) {
    try {
      const fd = fs.openSync(lockPath, 'wx', 0o600);
      fs.writeFileSync(fd, JSON.stringify({ pid: process.pid, created_at: new Date().toISOString() }));
      fs.closeSync(fd);
      return lockPath;
    } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      const existing = readJsonSafe(lockPath);
      const staleByAge = existing && existing.created_at
        ? (Date.now() - Date.parse(existing.created_at)) > 120000
        : false;
      const staleByPid = existing && Number.isInteger(existing.pid)
        && process.platform !== 'win32'
        && !pidAliveSimple(existing.pid);
      if (staleByAge || staleByPid) {
        try { fs.rmSync(lockPath, { force: true }); } catch { /* retry */ }
        continue;
      }
      if (Date.now() >= deadline) {
        throw new Error(`并发运行时解包锁等待超时：${lockPath}`);
      }
      sleepSync(120);
    }
  }
}

function releaseExtractLock(lockPath) {
  try {
    const rec = readJsonSafe(lockPath);
    if (!rec || rec.pid === process.pid) {
      fs.rmSync(lockPath, { force: true });
    }
  } catch { /* ignore */ }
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

function ensureWindowsRuntime({ binDir, runtime, root }) {
  const srcTarball = packagedRuntimeTarball(binDir, runtime);
  const srcVersionFile = packagedRuntimeVersionFile(binDir, runtime);
  const srcGateway = path.join(binDir, '..', 'vendor', runtime, 'gateway');
  const srcConsole = path.join(binDir, '..', 'console', 'index.html');

  if (!fs.existsSync(srcTarball)) {
    throw new Error(`打包运行时缺失：${srcTarball}（安装不完整，请重装 @atlaswork/atlasfabric）`);
  }
  const versionMeta = readJsonSafe(srcVersionFile);
  if (!versionMeta || typeof versionMeta.sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(versionMeta.sha256)) {
    throw new Error(`打包运行时 VERSION 摘要元数据缺失或损坏：${srcVersionFile}`);
  }
  if (!fs.existsSync(path.join(srcGateway, 'atlasfabric_gateway', 'server.py'))) {
    throw new Error(`打包网关源码缺失：${srcGateway}`);
  }
  if (!fs.existsSync(srcConsole)) {
    throw new Error(`打包控制台资产缺失：${srcConsole}`);
  }

  const version = packagedVersion(binDir) || '0.0.0-dev';
  const consoleSha = sha256File(srcConsole);
  const genDigest = createHash('sha256')
    .update(`${version}:${versionMeta.sha256.toLowerCase()}:${consoleSha}`)
    .digest('hex')
    .slice(0, 12);
  const genId = `${version}-${genDigest}`;

  // 快速路径：当前激活代已完整且匹配本包版本与摘要
  const curActive = readActiveGeneration(root);
  if (curActive.valid && curActive.id === genId) {
    return {
      pythonPath: curActive.pythonPath,
      gatewayDir: curActive.gatewayDir,
      consolePath: curActive.consolePath,
      generationId: genId,
      version,
      extracted: false,
    };
  }

  // 解包前先离线审计归档完整性、SHA-256、路径穿越、重解析点与保留名（不触碰 root！）
  const audit = auditTarballEntries(srcTarball, {
    expectedSha256: versionMeta.sha256,
    requireEntries: ['python/python.exe'],
    forbidLinks: true,
  });

  const runtimeDir = path.join(root, 'runtime');
  const versionsDir = path.join(runtimeDir, 'versions');
  const lockPath = acquireExtractLock(runtimeDir);
  let stagingDir = null;
  try {
    // 持锁后复检：可能已有并发写者刚提交了同一完整代
    const recheck = readActiveGeneration(root);
    if (recheck.valid && recheck.id === genId) {
      return {
        pythonPath: recheck.pythonPath,
        gatewayDir: recheck.gatewayDir,
        consolePath: recheck.consolePath,
        generationId: genId,
        version,
        extracted: false,
      };
    }

    fs.mkdirSync(versionsDir, { recursive: true, mode: 0o700 });
    const finalDir = path.join(versionsDir, genId);
    const alreadyCommitted = fs.existsSync(path.join(finalDir, '.complete'))
      && fs.existsSync(path.join(finalDir, 'manifest.json'))
      && fs.existsSync(path.join(finalDir, 'python', 'python.exe'));

    if (!alreadyCommitted) {
      const nonce = randomBytes(4).toString('hex');
      stagingDir = path.join(versionsDir, `.tmp-${genId}-${process.pid}-${nonce}`);
      fs.mkdirSync(stagingDir, { recursive: true, mode: 0o700 });

      const r = spawnSync(tarBinary(), ['-xzf', srcTarball, '-C', stagingDir], {
        stdio: 'pipe',
        encoding: 'utf8',
      });
      const stagedPy = path.join(stagingDir, 'python', 'python.exe');
      if (r.status !== 0 || !fs.existsSync(stagedPy)) {
        throw new Error(`Windows 运行时解包失败（tar exit ${r.status}）：${(r.stderr || '').trim() || srcTarball}`);
      }

      fs.cpSync(srcGateway, path.join(stagingDir, 'gateway'), { recursive: true });
      fs.mkdirSync(path.join(stagingDir, 'console'), { recursive: true });
      fs.copyFileSync(srcConsole, path.join(stagingDir, 'console', 'index.html'));

      const manifest = {
        schema_version: 1,
        id: genId,
        version,
        digest: genDigest,
        platform: 'win32-x64',
        python_version: versionMeta.python || '3.11.18',
        python_sha256: audit.sha256,
        console_sha256: consoleSha,
        entry_count: audit.entryCount,
        total_bytes: audit.totalBytes,
        python_rel: 'python/python.exe',
        gateway_rel: 'gateway',
        console_rel: 'console/index.html',
      };
      fs.writeFileSync(path.join(stagingDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 });
      fs.writeFileSync(path.join(stagingDir, '.complete'), `${genId}\n`, { mode: 0o600 });

      // 同卷原子提交到 versions/<genId>（若已有残缺旧目录且非当前激活代才清理）
      if (fs.existsSync(finalDir)) {
        if (curActive.valid && curActive.id === genId) {
          fs.rmSync(stagingDir, { recursive: true, force: true });
          stagingDir = null;
        } else {
          fs.rmSync(finalDir, { recursive: true, force: true });
          fs.renameSync(stagingDir, finalDir);
          stagingDir = null;
        }
      } else {
        fs.renameSync(stagingDir, finalDir);
        stagingDir = null;
      }
    }

    // 原子更新 runtime/active.json（保留 previous 指针供回退审计）
    const activePath = path.join(runtimeDir, 'active.json');
    const prevRec = readJsonSafe(activePath);
    const nextActive = {
      schema_version: 1,
      current: {
        id: genId,
        version,
        digest: genDigest,
        platform: 'win32-x64',
      },
      previous: prevRec && prevRec.current && prevRec.current.id !== genId
        ? prevRec.current
        : (prevRec && prevRec.previous ? prevRec.previous : null),
    };
    const tmpActive = path.join(runtimeDir, `.active.json.${process.pid}.tmp`);
    fs.writeFileSync(tmpActive, `${JSON.stringify(nextActive, null, 2)}\n`, { mode: 0o600 });
    fs.renameSync(tmpActive, activePath);

    // 同步维护 runtime/<runtime>/.extracted 版本戳供既有 runtimeMarkerVersion 读面消费
    const markerDir = path.join(runtimeDir, runtime);
    fs.mkdirSync(markerDir, { recursive: true, mode: 0o700 });
    fs.writeFileSync(path.join(markerDir, '.extracted'), `${version}\n`, { mode: 0o600 });

    const verified = readActiveGeneration(root);
    if (!verified.valid || verified.id !== genId) {
      throw new Error(`Windows 运行时代提交后复检失败：${verified.reason || 'unknown'}`);
    }
    return {
      pythonPath: verified.pythonPath,
      gatewayDir: verified.gatewayDir,
      consolePath: verified.consolePath,
      generationId: genId,
      version,
      extracted: true,
    };
  } catch (err) {
    // 失败只清理本进程已验证归属的临时 staging 目录，绝不破坏既有激活代
    if (stagingDir && path.basename(stagingDir).startsWith('.tmp-')) {
      try { fs.rmSync(stagingDir, { recursive: true, force: true }); } catch { /* ignore */ }
    }
    throw err;
  } finally {
    releaseExtractLock(lockPath);
  }
}

function ensureRuntime({ binDir, runtime, root }) {
  if (isWindowsRuntime(runtime)) {
    return ensureWindowsRuntime({ binDir, runtime, root });
  }
  const src = packagedRuntimeTarball(binDir, runtime);
  if (!fs.existsSync(src)) {
    throw new Error(`打包运行时缺失：${src}（安装不完整，请重装 @atlaswork/atlasfabric）`);
  }
  const dest = path.join(root, 'runtime', runtime);
  const py = extractedPythonPath(root, runtime);
  const marker = path.join(dest, '.extracted');
  const version = packagedVersion(binDir);
  let cached = false;
  try {
    cached = fs.existsSync(py) && fs.readFileSync(marker, 'utf8') === `${version}\n`;
  } catch {
    cached = false;
  }
  if (cached) {
    return { pythonPath: py, extracted: false };
  }
  fs.rmSync(dest, { recursive: true, force: true });
  fs.mkdirSync(dest, { recursive: true, mode: 0o700 });
  const r = spawnSync('tar', ['-xzf', src, '-C', dest], { stdio: 'ignore' });
  if (r.status !== 0 || !fs.existsSync(py)) {
    throw new Error(`运行时解包失败（tar exit ${r.status}）：${src}`);
  }
  fs.writeFileSync(marker, `${version}\n`);
  return { pythonPath: py, extracted: true };
}

// python 解析序：ATLASFABRIC_PYTHON（dev/测试桥）> 打包运行时（首启解包）。
function resolvePython({ binDir, env, runtime, root }) {
  const fromEnv = env && env.ATLASFABRIC_PYTHON;
  if (fromEnv) return { path: fromEnv, source: 'env:ATLASFABRIC_PYTHON' };
  if (runtime && root) {
    const got = ensureRuntime({ binDir, runtime, root });
    return {
      path: got.pythonPath,
      source: got.extracted ? 'runtime:extracted' : 'runtime:cached',
      ...(got.generationId ? { generationId: got.generationId } : {}),
      ...(got.gatewayDir ? { gatewayDir: got.gatewayDir } : {}),
      ...(got.consolePath ? { consolePath: got.consolePath } : {}),
    };
  }
  return { path: 'python3', source: 'path:python3' };
}

// doctor 只读版：报告运行时状态，不做任何写盘/解包副作用（AC-31c）。
function describePython({ binDir, env, runtime, root }) {
  const fromEnv = env && env.ATLASFABRIC_PYTHON;
  if (fromEnv) return { path: fromEnv, source: 'env:ATLASFABRIC_PYTHON' };
  if (runtime && root) {
    if (isWindowsRuntime(runtime)) {
      const active = readActiveGeneration(root);
      if (active.valid) {
        return { path: active.pythonPath, source: 'runtime:cached', generation_id: active.id };
      }
      const src = packagedRuntimeTarball(binDir, runtime);
      return { path: src, source: fs.existsSync(src) ? 'runtime:pending-extract' : 'runtime:missing', generation_id: null };
    }
    const cached = extractedPythonPath(root, runtime);
    if (fs.existsSync(cached)) return { path: cached, source: 'runtime:cached' };
    const src = packagedRuntimeTarball(binDir, runtime);
    return { path: src, source: fs.existsSync(src) ? 'runtime:pending-extract' : 'runtime:missing' };
  }
  return { path: 'python3', source: 'path:python3' };
}

// 网关包源：Windows 已激活代优先从版本代目录派生（独立完整，AC-31c）；
// 其余沿用 ATLASFABRIC_GATEWAY_DIR > vendor/<runtime>/gateway > ../gateway。
function gatewaySourceDir({ binDir, runtime, root } = {}) {
  const fromEnv = process.env.ATLASFABRIC_GATEWAY_DIR;
  if (fromEnv && fs.existsSync(path.join(fromEnv, 'atlasfabric_gateway'))) return fromEnv;
  if (root && isWindowsRuntime(runtime)) {
    const active = readActiveGeneration(root);
    if (active.valid && active.gatewayDir) return active.gatewayDir;
  }
  if (runtime) {
    const packaged = path.join(binDir, '..', 'vendor', runtime, 'gateway');
    if (fs.existsSync(path.join(packaged, 'atlasfabric_gateway'))) return packaged;
  }
  return path.join(binDir, '..', 'gateway');
}

function runtimeMarkerVersion({ root, runtime }) {
  if (!root || !runtime) return null;
  if (isWindowsRuntime(runtime)) {
    const active = readActiveGeneration(root);
    if (active.valid && active.version) return active.version;
  }
  try {
    return fs.readFileSync(path.join(root, 'runtime', runtime, '.extracted'), 'utf8').trim() || null;
  } catch {
    return null;
  }
}

function defaultWindowsRoot(env, homedir = os.homedir()) {
  const localAppData = env && typeof env.LOCALAPPDATA === 'string' ? env.LOCALAPPDATA.trim() : '';
  if (localAppData) return path.resolve(localAppData, 'AtlasFabric');
  return path.resolve(homedir, 'AppData', 'Local', 'AtlasFabric');
}

/** 检测 Windows 默认根与遗留 ~/.atlasfabric 并存歧义（禁止静默迁移，phase-7 WIN1 #4）。 */
function detectWindowsRootAmbiguity(args, env, { platform = process.platform, homedir = os.homedir() } = {}) {
  if (platform !== 'win32') return { ambiguous: false, candidates: [] };
  const flag = args && args.root;
  const envHome = env && typeof env.ATLASFABRIC_HOME === 'string' ? env.ATLASFABRIC_HOME.trim() : '';
  if (flag || envHome) return { ambiguous: false, candidates: [] };
  const primary = defaultWindowsRoot(env, homedir);
  const legacy = path.resolve(homedir, '.atlasfabric');
  if (primary.toLowerCase() !== legacy.toLowerCase() && fs.existsSync(primary) && fs.existsSync(legacy)) {
    return { ambiguous: true, candidates: [primary, legacy] };
  }
  return { ambiguous: false, candidates: [] };
}

// Q14（0.1.47 T3）+ Phase 7 WIN1：数据根解析统一单写口——
// --root 显式 > ATLASFABRIC_HOME > (win32: %LOCALAPPDATA%\AtlasFabric | unix: ~/.atlasfabric)。
function resolveRoot(args, env, opts = {}) {
  const platform = opts.platform || process.platform;
  const homedir = opts.homedir || os.homedir();
  const flag = args && args.root;
  const envHome = env && typeof env.ATLASFABRIC_HOME === 'string'
    ? env.ATLASFABRIC_HOME.trim() : '';
  if (flag) return path.resolve(flag);
  if (envHome) return path.resolve(envHome);
  if (platform === 'win32') return defaultWindowsRoot(env, homedir);
  return path.join(homedir, '.atlasfabric');
}

module.exports = {
  RUNTIMES,
  isWindowsRuntime,
  pickRuntime,
  buildStartArgs,
  auditTarballEntries,
  readActiveGeneration,
  ensureRuntime,
  resolvePython,
  describePython,
  gatewaySourceDir,
  consoleIndexPath,
  runtimeMarkerVersion,
  detectWindowsRootAmbiguity,
  resolveRoot,
  packagedVersion,
};

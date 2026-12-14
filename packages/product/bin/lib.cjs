// 启动器零依赖函数层（实施计划 Task 4；Task 6 打包裁定：python 运行时以原始
// tar.gz 随包——npm pack 丢符号链接，首启由 tar 解包到 <root>/runtime/ 完整还原）。
'use strict';
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const RUNTIMES = {
  'darwin+arm64': 'atlasfabric-runtime-darwin-arm64',
  'linux+x64': 'atlasfabric-runtime-linux-x64',
};

function pickRuntime(platform, arch) {
  const name = RUNTIMES[`${platform}+${arch}`];
  if (!name) {
    throw new Error(`不支持的平台 ${platform}/${arch}：AtlasFabric 0.1.x 提供 darwin-arm64 与 linux-x64 运行时`);
  }
  return name;
}

function buildStartArgs({ root, host, port, console, tray }) {
  const args = ['-m', 'atlasfabric_gateway', '--root', String(root), '--host', String(host), '--port', String(port)];
  if (console) args.push('--console', String(console));
  if (tray) args.push('--tray'); // Bug A（M1 0.1.24 实证）：start --tray 旗标透传，否则 owned 托盘形态不可达
  return args;
}

// 控制台单文件：bin/ 与 console/ 同在包根下（打包态与仓库 dev 态同构）。
// 路径即使暂缺也返回——网关侧报 console_missing 并指名路径，诊断信息更明确。
function consoleIndexPath({ binDir }) {
  return path.join(binDir, '..', 'console', 'index.html');
}

function packagedRuntimeTarball(binDir, runtime) {
  return path.join(binDir, '..', 'vendor', runtime, 'python.tar.gz');
}

function extractedPythonPath(root, runtime) {
  return path.join(root, 'runtime', runtime, 'python', 'bin', 'python3.11');
}

// 首启解包（幂等 + 版本戳）：.extracted 记包版本，与当前包版本不符即重解包。
// 0.1.26 修复（Mac 0.1.25 真机实证）：原实现只认标记在场——npm 升级后网关
// 永驻旧 runtime、控制台资产从新包现读 → 前后端必然 skew（后端 0.1.24 +
// 控制台 0.1.25 → /admin/cloud/* 404）。旧版 'ok' 标记视为陈旧 → 0.1.26
// 首启自动重解包自愈一次（免手动删 runtime）；重解包前拆旧树（升级残留
// 文件 hygiene），权限链保持 0700（0.1.10 ①）。
function packagedVersion(binDir) {
  try {
    return JSON.parse(fs.readFileSync(path.join(binDir, '..', 'package.json'), 'utf8')).version || '';
  } catch {
    return ''; // 无 package.json 环境（合成测试/异常布局）：空戳自洽——同戳缓存
  }
}

function ensureRuntime({ binDir, runtime, root }) {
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
    return { path: got.pythonPath, source: got.extracted ? 'runtime:extracted' : 'runtime:cached' };
  }
  return { path: 'python3', source: 'path:python3' };
}

// doctor 只读版：报告运行时状态，不做解包副作用。
function describePython({ binDir, env, runtime, root }) {
  const fromEnv = env && env.ATLASFABRIC_PYTHON;
  if (fromEnv) return { path: fromEnv, source: 'env:ATLASFABRIC_PYTHON' };
  if (runtime && root) {
    const cached = extractedPythonPath(root, runtime);
    if (fs.existsSync(cached)) return { path: cached, source: 'runtime:cached' };
    const src = packagedRuntimeTarball(binDir, runtime);
    return { path: src, source: fs.existsSync(src) ? 'runtime:pending-extract' : 'runtime:missing' };
  }
  return { path: 'python3', source: 'path:python3' };
}

// 网关包源：打包态在 vendor/<runtime>/gateway，仓库开发态在 ../gateway。
function gatewaySourceDir({ binDir, runtime }) {
  // 开发/测试覆盖（终审 I16）：ATLASFABRIC_GATEWAY_DIR 指向网关源码目录时
  // 优先——出货物解析不变（vendor 优先语义保持）；开发树 vendor 快照滞后于
  // 源码时，启动器测试与本地直跑用此变量对准当前源码。
  const fromEnv = process.env.ATLASFABRIC_GATEWAY_DIR;
  if (fromEnv && fs.existsSync(path.join(fromEnv, 'atlasfabric_gateway'))) return fromEnv;
  if (runtime) {
    const packaged = path.join(binDir, '..', 'vendor', runtime, 'gateway');
    if (fs.existsSync(path.join(packaged, 'atlasfabric_gateway'))) return packaged;
  }
  return path.join(binDir, '..', 'gateway');
}

// Q13 T3（0.1.34 #142 D4）：升级后核验——版本戳+存储域只读体检。
// 版本戳=runtime/<rt>/.extracted（ensureRuntime 落）；存储域=config/*.json
// 可解析 + data/*.db SQLite magic（JS 侧无 sqlite 依赖，深检归网关 doctor 面）。
// expectVersion 缺省=任意在册戳即过（升级后验证通常显式传期望版）。
function postUpgradeCheck({ root, runtime, expectVersion }) {
  const issues = [];
  const stampPath = path.join(root, 'runtime', runtime || '', '.extracted');
  let stamp = null;
  try {
    stamp = fs.readFileSync(stampPath, 'utf8').trim();
  } catch {
    stamp = null; // 缺失=未解包/异常布局——不算升级完成
  }
  const versionOk = stamp !== null && (!expectVersion || stamp === expectVersion);
  if (!versionOk) {
    issues.push(`版本戳不符：${stamp === null ? '缺失' : stamp}（期望 ${expectVersion || '任意在册戳'}）`);
  }
  const cfgDir = path.join(root, 'config');
  if (fs.existsSync(cfgDir)) {
    for (const f of fs.readdirSync(cfgDir).sort()) {
      if (!f.endsWith('.json') || f.startsWith('.')) continue;
      try {
        JSON.parse(fs.readFileSync(path.join(cfgDir, f), 'utf8'));
      } catch (e) {
        issues.push(`config/${f} 不可解析：${e.message}`);
      }
    }
  }
  const dataDir = path.join(root, 'data');
  if (fs.existsSync(dataDir)) {
    for (const f of fs.readdirSync(dataDir).sort()) {
      if (!f.endsWith('.db')) continue;
      const p = path.join(dataDir, f);
      const fd = fs.openSync(p, 'r');
      const buf = Buffer.alloc(16);
      try {
        fs.readSync(fd, buf, 0, 16, 0);
      } finally {
        fs.closeSync(fd);
      }
      if (buf.toString('utf8', 0, 15) !== 'SQLite format 3') {
        issues.push(`data/${f} 非 SQLite 形（magic 不符）`);
      }
    }
  }
  return { ok: issues.length === 0, version: { stamp, ok: versionOk }, issues };
}

module.exports = { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, describePython, gatewaySourceDir, consoleIndexPath, postUpgradeCheck, packagedVersion };

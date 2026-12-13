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

// 首启解包（幂等）：python/bin/python3.11 已存在且带标记 → 缓存命中。
function ensureRuntime({ binDir, runtime, root }) {
  const src = packagedRuntimeTarball(binDir, runtime);
  if (!fs.existsSync(src)) {
    throw new Error(`打包运行时缺失：${src}（安装不完整，请重装 @atlaswork/atlasfabric）`);
  }
  const dest = path.join(root, 'runtime', runtime);
  const py = extractedPythonPath(root, runtime);
  if (fs.existsSync(py) && fs.existsSync(path.join(dest, '.extracted'))) {
    return { pythonPath: py, extracted: false };
  }
  // 加固（0.1.10 ①）：全新 root 由 ensureRuntime 独创——root/runtime/<rt> 链 0700
  // （发布门禁运行面：受管 root 除本身与四个受管子目录外不暴露；既有 root 存量不回溯）。
  fs.mkdirSync(dest, { recursive: true, mode: 0o700 });
  const r = spawnSync('tar', ['-xzf', src, '-C', dest], { stdio: 'ignore' });
  if (r.status !== 0 || !fs.existsSync(py)) {
    throw new Error(`运行时解包失败（tar exit ${r.status}）：${src}`);
  }
  fs.writeFileSync(path.join(dest, '.extracted'), 'ok\n');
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

module.exports = { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, describePython, gatewaySourceDir, consoleIndexPath };

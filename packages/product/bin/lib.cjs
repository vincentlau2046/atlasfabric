// 启动器零依赖函数层（实施计划 Task 4；Task 6 打包裁定：python 运行时以原始
// tar.gz 随包——npm pack 丢符号链接，首启由 tar 解包到 <root>/runtime/ 完整还原）。
'use strict';
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');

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

// tray：网关子进程是否带 --tray。缺省（undefined）=开启——托盘随 start 默认拉起，
// 显式 false（start --no-tray）才不带。无头环境的跳过归网关侧托盘伴侣自检
//（R-O6-2），launcher 不做平台判断。
function buildStartArgs({ root, host, port, console, tray, proxyMode }) {
  const args = ['-m', 'atlasfabric_gateway', '--root', String(root), '--host', String(host), '--port', String(port)];
  if (console) args.push('--console', String(console));
  if (tray !== false) args.push('--tray');
  if (proxyMode) args.push('--proxy-mode', String(proxyMode));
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

// Q13 T3（0.1.34 #142 C2 改判形）：doctor 补 runtime_marker_version 字段——
// 显式版本戳（runtime/<rt>/.extracted，ensureRuntime 落）。升级后验证=
// doctor 对版本戳 + T5 演练断言（存储域深检归网关面/演练，不加 flag）。
function runtimeMarkerVersion({ root, runtime }) {
  if (!root || !runtime) return null;
  try {
    return fs.readFileSync(path.join(root, 'runtime', runtime, '.extracted'), 'utf8').trim() || null;
  } catch {
    return null;
  }
}

// Q14（0.1.47 T3）：数据根解析统一单写口——--root 显式 > ATLASFABRIC_HOME
// （随包 README 承诺；网关侧 config.py 同优先级）> ~/.atlasfabric。
// start/status/stop/doctor 与 init/config/tray/open 共用本口——四生命周期命令
// 不再静默忽略环境变量（0.1.46 随包文档干净环境首通演练实发：export
// ATLASFABRIC_HOME 后 start 仍落 ~/.atlasfabric，数据根指鹿为马）。
function resolveRoot(args, env) {
  const flag = args && args.root;
  const envHome = env && typeof env.ATLASFABRIC_HOME === 'string'
    ? env.ATLASFABRIC_HOME.trim() : '';
  return path.resolve(flag
    || (envHome || null)
    || path.join(os.homedir(), '.atlasfabric'));
}

module.exports = { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, describePython, gatewaySourceDir, consoleIndexPath, runtimeMarkerVersion, resolveRoot, packagedVersion };

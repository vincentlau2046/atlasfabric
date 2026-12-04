// 启动器纯函数层（实施计划 Task 4）：平台映射、子进程参数、python 解析、目录布局。
'use strict';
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

function buildStartArgs({ root, host, port }) {
  return ['-m', 'atlasfabric_gateway', '--root', String(root), '--host', String(host), '--port', String(port)];
}

// python 解析序：ATLASFABRIC_PYTHON（dev/测试桥）> 打包运行时 > PATH 上的 python3。
function resolvePython({ binDir, env, runtime }) {
  const fromEnv = env && env.ATLASFABRIC_PYTHON;
  if (fromEnv) return { path: fromEnv, source: 'env:ATLASFABRIC_PYTHON' };
  if (runtime) {
    const base = path.join(binDir, '..', 'vendor', runtime, 'python', 'bin');
    for (const name of ['python3', 'python3.11']) {
      const candidate = path.join(base, name);
      if (fs.existsSync(candidate)) return { path: candidate, source: `vendor:${runtime}` };
    }
  }
  return { path: 'python3', source: 'path:python3' };
}

// 网关包源：打包态在 vendor/<runtime>/gateway，仓库开发态在 ../gateway。
function gatewaySourceDir({ binDir, runtime }) {
  if (runtime) {
    const packaged = path.join(binDir, '..', 'vendor', runtime, 'gateway');
    if (fs.existsSync(path.join(packaged, 'atlasfabric_gateway'))) return packaged;
  }
  return path.join(binDir, '..', 'gateway');
}

module.exports = { pickRuntime, buildStartArgs, resolvePython, gatewaySourceDir };

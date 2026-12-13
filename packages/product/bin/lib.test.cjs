// 启动器纯函数契约（实施计划 Task 4 + Task 6 打包裁定）：平台映射、参数构造、
// 运行时解包（npm pack 丢符号链接 → python 以原始 tar.gz 随包、首启解包到 root/runtime）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, consoleIndexPath } = require('./lib.cjs');

test('test_pick_runtime_known_platforms', () => {
  assert.equal(pickRuntime('darwin', 'arm64'), 'atlasfabric-runtime-darwin-arm64');
  assert.equal(pickRuntime('linux', 'x64'), 'atlasfabric-runtime-linux-x64');
});

test('test_pick_runtime_unknown_errors', () => {
  assert.throws(() => pickRuntime('win32', 'x64'), /win32\/x64/);
  assert.throws(() => pickRuntime('darwin', 'x64'), /darwin\/x64/);
  assert.throws(() => pickRuntime('linux', 'arm64'), /linux\/arm64/);
});

test('test_build_start_args', () => {
  // console 路径由 launcher 显式传递（打包态 vendored 网关无法从自身位置派生包根）
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200, console: '/pkg/console/index.html' }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200',
     '--console', '/pkg/console/index.html'],
  );
  // 未提供时保持原形（仓库 dev 态由网关默认派生）
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200 }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200'],
  );
  // tray 位（Bug A 修正钉）：请求时追加 --tray，未请求不携带
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200, tray: true }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200', '--tray'],
  );
});

test('test_console_index_path', () => {
  // bin/ 与 console/ 同在包根下（打包态与仓库 dev 态同构）
  const p = consoleIndexPath({ binDir: path.join(__dirname), runtime: 'atlasfabric-runtime-darwin-arm64' });
  assert.equal(p, path.join(__dirname, '..', 'console', 'index.html'));
});

// 合成运行时包：tar.gz 内含 python/bin/python3.11（真实文件，可执行位保留）
function makeFakeRuntimeTarball(vendorDir, runtime) {
  const src = fs.mkdtempSync(path.join(os.tmpdir(), 'af-fakepy-'));
  fs.mkdirSync(path.join(src, 'python', 'bin'), { recursive: true });
  fs.copyFileSync('/bin/echo', path.join(src, 'python', 'bin', 'python3.11'));
  fs.chmodSync(path.join(src, 'python', 'bin', 'python3.11'), 0o755);
  fs.mkdirSync(vendorDir, { recursive: true });
  const tgz = path.join(vendorDir, runtime, 'python.tar.gz');
  fs.mkdirSync(path.dirname(tgz), { recursive: true });
  const r = spawnSync('tar', ['-czf', tgz, '-C', src, 'python']);
  assert.equal(r.status, 0);
  fs.rmSync(src, { recursive: true, force: true });
  return tgz;
}

test('test_ensure_runtime_extracts_tarball_once', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ensure-'));
  try {
    const runtime = 'atlasfabric-runtime-test';
    const tgz = makeFakeRuntimeTarball(path.join(tmp, 'bin', '..', 'vendor'), runtime);
    assert.ok(fs.existsSync(tgz));
    const root = path.join(tmp, 'root');
    const binDir = path.join(tmp, 'bin');
    fs.mkdirSync(binDir, { recursive: true });

    const first = ensureRuntime({ binDir, runtime, root });
    const pyPath = path.join(root, 'runtime', runtime, 'python', 'bin', 'python3.11');
    assert.equal(first.pythonPath, pyPath);
    assert.ok(first.extracted);
    assert.ok(fs.existsSync(pyPath));

    const second = ensureRuntime({ binDir, runtime, root });
    assert.equal(second.pythonPath, pyPath);
    assert.ok(!second.extracted); // 缓存命中，不重复解包
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_ensure_runtime_fresh_root_chain_0700', () => {
  // 加固（0.1.10 ①）：全新 root 由 ensureRuntime 独创时，root/runtime/<rt> 链 0700（umask 022 下不得落 0755）
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ensure-perm-'));
  const oldUmask = process.umask(0o022);
  try {
    const runtime = 'atlasfabric-runtime-test';
    makeFakeRuntimeTarball(path.join(tmp, 'vendor'), runtime);
    const root = path.join(tmp, 'root'); // 不预建：由 ensureRuntime 全新创建
    const binDir = path.join(tmp, 'bin');
    fs.mkdirSync(binDir, { recursive: true });

    ensureRuntime({ binDir, runtime, root });

    assert.equal(fs.statSync(root).mode & 0o777, 0o700, 'root 应为 0700');
    assert.equal(fs.statSync(path.join(root, 'runtime')).mode & 0o777, 0o700, 'runtime 目录应为 0700');
    assert.equal(fs.statSync(path.join(root, 'runtime', runtime)).mode & 0o777, 0o700, 'runtime/<rt> 应为 0700');
  } finally {
    process.umask(oldUmask);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_ensure_runtime_missing_tarball_throws', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ensure-miss-'));
  try {
    assert.throws(
      () => ensureRuntime({ binDir: path.join(tmp, 'bin'), runtime: 'atlasfabric-runtime-nope', root: path.join(tmp, 'root') }),
      /打包运行时缺失/,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_resolve_python_env_bridge_wins', () => {
  const got = resolvePython({ binDir: '/x', env: { ATLASFABRIC_PYTHON: '/opt/py311' }, runtime: 'atlasfabric-runtime-test', root: '/tmp/root' });
  assert.deepEqual(got, { path: '/opt/py311', source: 'env:ATLASFABRIC_PYTHON' });
});

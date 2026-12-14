// 启动器纯函数契约（实施计划 Task 4 + Task 6 打包裁定）：平台映射、参数构造、
// 运行时解包（npm pack 丢符号链接 → python 以原始 tar.gz 随包、首启解包到 root/runtime）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, consoleIndexPath, postUpgradeCheck } = require('./lib.cjs');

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

test('test_ensure_runtime_marker_carries_version', () => {
  // 0.1.26（Mac 0.1.25 真机缺陷修正）：.extracted 载包版本戳（原实现写 'ok'
  // ——升级后永不复解包、前后端必然 skew 的根因面）
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ensure-ver-'));
  try {
    const runtime = 'atlasfabric-runtime-test';
    makeFakeRuntimeTarball(path.join(tmp, 'vendor'), runtime);
    const root = path.join(tmp, 'root');
    const binDir = path.join(tmp, 'bin');
    fs.mkdirSync(binDir, { recursive: true });
    fs.writeFileSync(path.join(tmp, 'package.json'), JSON.stringify({ version: '9.9.8-test' }));

    ensureRuntime({ binDir, runtime, root });
    const marker = path.join(root, 'runtime', runtime, '.extracted');
    assert.equal(fs.readFileSync(marker, 'utf8'), '9.9.8-test\n');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_ensure_runtime_reextracts_stale_marker', () => {
  // Mac 0.1.25 真机实证：旧标记（'ok'）在场即永驻旧 runtime（后端 0.1.24 +
  // 控制台 0.1.25 skew、/admin/cloud/* 404）——版本不符必须重解包（一次
  // 自愈，免手动删 runtime），重解包前拆旧树（升级残留文件 hygiene）
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ensure-stale-'));
  try {
    const runtime = 'atlasfabric-runtime-test';
    makeFakeRuntimeTarball(path.join(tmp, 'vendor'), runtime);
    const root = path.join(tmp, 'root');
    const binDir = path.join(tmp, 'bin');
    fs.mkdirSync(binDir, { recursive: true });
    fs.writeFileSync(path.join(tmp, 'package.json'), JSON.stringify({ version: '9.9.8-test' }));

    ensureRuntime({ binDir, runtime, root });
    const dest = path.join(root, 'runtime', runtime);
    fs.writeFileSync(path.join(dest, '.extracted'), 'ok\n'); // 旧版标记
    fs.writeFileSync(path.join(dest, 'python', 'stale.txt'), 'legacy'); // 升级残留

    const second = ensureRuntime({ binDir, runtime, root });
    assert.ok(second.extracted, '版本不符应重解包');
    assert.equal(fs.readFileSync(path.join(dest, '.extracted'), 'utf8'), '9.9.8-test\n');
    assert.ok(!fs.existsSync(path.join(dest, 'python', 'stale.txt')), '旧树应先拆（残留不存续）');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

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

// ---------- Q13 T3（0.1.34 #142 D4）：doctor --post-upgrade 升级后核验 ----------
// 缺口实证：cmdDoctor 既有面（platform/runtime_error/python/lock/port）无版本戳、
// 无存储域检查——升级后「版本戳==期望 && 配置可解析 && 库 magic 在」为升级完成
// 的第一证据面，postUpgradeCheck 纯函数供 cmdDoctor --post-upgrade 接线。

test('test_post_upgrade_check_ok_root', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-pu-ok-'));
  try {
    const root = path.join(tmp, 'root');
    const rt = path.join(root, 'runtime', 'atlasfabric-runtime-x');
    fs.mkdirSync(path.join(root, 'config'), { recursive: true });
    fs.mkdirSync(path.join(root, 'data'), { recursive: true });
    fs.mkdirSync(rt, { recursive: true });
    fs.writeFileSync(path.join(rt, '.extracted'), '0.1.34\n');
    fs.writeFileSync(path.join(root, 'config', 'pools.json'), '{"revision":1,"pools":{}}');
    const db = Buffer.concat([Buffer.from('SQLite format 3\0'), Buffer.alloc(40, 0)]);
    fs.writeFileSync(path.join(root, 'data', 'requests.db'), db);
    const r = postUpgradeCheck({ root, runtime: 'atlasfabric-runtime-x', expectVersion: '0.1.34' });
    assert.equal(r.ok, true);
    assert.equal(r.version.ok, true);
    assert.equal(r.version.stamp, '0.1.34');
    assert.deepEqual(r.issues, []);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_post_upgrade_check_detects_corrupt_config_and_bad_db', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-pu-bad-'));
  try {
    const root = path.join(tmp, 'root');
    fs.mkdirSync(path.join(root, 'config'), { recursive: true });
    fs.mkdirSync(path.join(root, 'data'), { recursive: true });
    fs.writeFileSync(path.join(root, 'config', 'pools.json'), '{broken json');
    fs.writeFileSync(path.join(root, 'data', 'requests.db'), Buffer.alloc(64, 0x41));
    const r = postUpgradeCheck({ root, runtime: 'atlasfabric-runtime-x', expectVersion: '0.1.34' });
    assert.equal(r.ok, false);
    assert.ok(r.issues.some((i) => i.includes('config/pools.json')), r.issues);
    assert.ok(r.issues.some((i) => i.includes('data/requests.db')), r.issues);
    // 版本戳缺失亦入账（未解包/异常布局不算升级完成）
    assert.ok(r.issues.some((i) => i.includes('版本戳')), r.issues);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_post_upgrade_check_version_mismatch', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-pu-ver-'));
  try {
    const root = path.join(tmp, 'root');
    const rt = path.join(root, 'runtime', 'atlasfabric-runtime-x');
    fs.mkdirSync(rt, { recursive: true });
    fs.writeFileSync(path.join(rt, '.extracted'), '0.1.33\n');
    const r = postUpgradeCheck({ root, runtime: 'atlasfabric-runtime-x', expectVersion: '0.1.34' });
    assert.equal(r.ok, false);
    assert.equal(r.version.ok, false);
    assert.equal(r.version.stamp, '0.1.33');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

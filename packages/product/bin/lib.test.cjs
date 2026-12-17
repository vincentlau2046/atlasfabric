// 启动器纯函数契约（实施计划 Task 4 + Task 6 打包裁定）：平台映射、参数构造、
// 运行时解包（npm pack 丢符号链接 → python 以原始 tar.gz 随包、首启解包到 root/runtime）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { pickRuntime, buildStartArgs, ensureRuntime, resolvePython, consoleIndexPath, runtimeMarkerVersion, resolveRoot } = require('./lib.cjs');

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
     '--console', '/pkg/console/index.html', '--tray'],
  );
  // 未提供 console 时保持原形（仓库 dev 态由网关默认派生）；托盘缺省开启 → 携 --tray
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200 }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200', '--tray'],
  );
  // 托盘缺省开启：不带任何托盘旗标 → 网关子进程 argv 携 --tray
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200, tray: true }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200', '--tray'],
  );
  // --no-tray 显式关闭：不携 --tray（关闭=不发开启旗标，不另传 --no-tray）
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200, tray: false }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200'],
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

// ---------- Q13 T3（0.1.34 #142 C2 改判形）：doctor 补 runtime_marker_version
// 字段（不加 flag——本端实测既有面 runtime_error+python.source 三态够用，缺的
// 只是显式版本戳；升级后验证=doctor 对版本戳+T5 演练断言）。 ----------

test('test_runtime_marker_version_reads_stamp', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-rmv-ok-'));
  try {
    const root = path.join(tmp, 'root');
    const rt = path.join(root, 'runtime', 'atlasfabric-runtime-x');
    fs.mkdirSync(rt, { recursive: true });
    fs.writeFileSync(path.join(rt, '.extracted'), '0.1.33\n');
    assert.equal(runtimeMarkerVersion({ root, runtime: 'atlasfabric-runtime-x' }), '0.1.33');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_runtime_marker_version_missing_returns_null', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-rmv-miss-'));
  try {
    assert.equal(runtimeMarkerVersion({ root: path.join(tmp, 'root'), runtime: 'atlasfabric-runtime-x' }), null);
    assert.equal(runtimeMarkerVersion({ root: path.join(tmp, 'root'), runtime: '' }), null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// Q14（0.1.47 T3）：resolveRoot 数据根解析单写口契约——显式 --root >
// ATLASFABRIC_HOME > ~/.atlasfabric（与网关 config.py 同优先级，随包 README 兑现）。
test('test_resolve_root_explicit_flag_wins_over_env', () => {
  assert.equal(resolveRoot({ root: '/tmp/flag-r' }, { ATLASFABRIC_HOME: '/tmp/env-r' }),
    path.resolve('/tmp/flag-r'));
});

test('test_resolve_root_env_beats_homedir', () => {
  assert.equal(resolveRoot({}, { ATLASFABRIC_HOME: '/tmp/env-r' }), path.resolve('/tmp/env-r'));
  assert.equal(resolveRoot(undefined, { ATLASFABRIC_HOME: '  /tmp/env-r  ' }),
    path.resolve('/tmp/env-r')); // 环境变量带空白仍可用
  assert.equal(resolveRoot({ root: '' }, { ATLASFABRIC_HOME: '/tmp/env-r' }),
    path.resolve('/tmp/env-r')); // 空串 --root 等同未给
});

test('test_resolve_root_defaults_to_homedir', () => {
  const fallback = path.join(os.homedir(), '.atlasfabric');
  assert.equal(resolveRoot({}, {}), fallback);
  assert.equal(resolveRoot({}, { ATLASFABRIC_HOME: '' }), fallback); // 空环境变量视同未设
  assert.equal(resolveRoot({}, { ATLASFABRIC_HOME: '   ' }), fallback);
});

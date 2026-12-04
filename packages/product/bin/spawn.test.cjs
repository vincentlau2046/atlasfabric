// 启动器真实子进程契约（实施计划 Task 4）：端口冲突 exit 3 不改端口、start/status/stop 全链。
// dev python 桥：ATLASFABRIC_PYTHON > uv python find 3.11（Mac 系统 python3 仅 3.9，不满足 3.10+ 契约）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const net = require('node:net');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

function resolveDevPython() {
  if (process.env.ATLASFABRIC_PYTHON) return process.env.ATLASFABRIC_PYTHON;
  for (const cmd of [['uv', ['python', 'find', '3.11']],
                     [path.join(os.homedir(), '.local', 'bin', 'uv'), ['python', 'find', '3.11']]]) {
    const r = spawnSync(cmd[0], cmd[1], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout) return r.stdout.trim();
  }
  return null;
}

function runCli(args, extraEnv = {}) {
  return spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8',
    timeout: 40000,
    env: { ...process.env, ...extraEnv },
  });
}

test('test_port_conflict_exit_3', async () => {
  const blocker = net.createServer();
  await new Promise((resolve) => blocker.listen(9187, '127.0.0.1', resolve));
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-port-'));
  try {
    const r = runCli(['start', '--port', '9187', '--root', tmp],
                     { ATLASFABRIC_PYTHON: resolveDevPython() });
    assert.equal(r.status, 3, `stderr=${r.stderr}`);
    assert.match((r.stderr || '') + (r.stdout || ''), /address already in use/i);
    assert.doesNotMatch(r.stdout || '', /console_url/);  // 不改用其他端口
  } finally {
    await new Promise((resolve) => blocker.close(resolve));
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_start_same_root_busy_exit_4_and_other_root_port_conflict_exit_3', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-busy-'));
  const root1 = path.join(tmp, 'r1');
  const root2 = path.join(tmp, 'r2');
  const py = resolveDevPython();
  try {
    const s1 = runCli(['start', '--port', '9189', '--root', root1], { ATLASFABRIC_PYTHON: py });
    assert.equal(s1.status, 0, `stderr=${s1.stderr}`);
    // 同 root 重入：锁被活实例持有 → exit 4（healthz 由原实例应答，不得误判成功）
    const s2 = runCli(['start', '--port', '9189', '--root', root1], { ATLASFABRIC_PYTHON: py });
    assert.equal(s2.status, 4, `同 root 重入期望 4：stdout=${s2.stdout} stderr=${s2.stderr}`);
    // 异 root 同口：端口被外部监听占用 → exit 3
    const s3 = runCli(['start', '--port', '9189', '--root', root2], { ATLASFABRIC_PYTHON: py });
    assert.equal(s3.status, 3, `异 root 同口期望 3：stdout=${s3.stdout} stderr=${s3.stderr}`);
  } finally {
    runCli(['stop', '--root', root1]);
    runCli(['stop', '--root', root2]);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_start_status_stop_roundtrip', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-rt-'));
  const root = path.join(tmp, 'root');
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  try {
    const started = runCli(['start', '--port', '9188', '--root', root], { ATLASFABRIC_PYTHON: py });
    assert.equal(started.status, 0, `stderr=${started.stderr}`);
    const j = JSON.parse(started.stdout);
    assert.equal(j.port, 9188);
    assert.equal(j.root, root);
    assert.equal(j.console_url, 'http://127.0.0.1:9188/');
    assert.equal(j.api_url, 'http://127.0.0.1:9188/v1');
    assert.ok(Number.isInteger(j.pid) && j.pid > 0);

    const st = runCli(['status', '--root', root]);
    assert.equal(st.status, 0, `stderr=${st.stderr}`);
    const sj = JSON.parse(st.stdout);
    assert.equal(sj.state, 'running');

    const stop = runCli(['stop', '--root', root]);
    assert.equal(stop.status, 0, `stderr=${stop.stderr}`);

    const st2 = runCli(['status', '--root', root]);
    assert.equal(st2.status, 0);
    assert.equal(st2.stdout.trim(), 'stopped');
  } finally {
    runCli(['stop', '--root', root]);  // 清理兜底（幂等）
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

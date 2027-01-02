// Phase 7 WIN2：Windows 受控停机、哨兵保护、超时不重起与跨平台 restart 契约单测。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { stopWindowsGateway, identityMatchesJs } = require('./win-ctl.cjs');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

function writeState(root, { lock, launcher }) {
  if (lock) fs.writeFileSync(path.join(root, 'gateway.lock'), JSON.stringify(lock), 'utf8');
  if (launcher) fs.writeFileSync(path.join(root, 'launcher.json'), JSON.stringify(launcher), 'utf8');
}

test('test_win_stop_refuses_sentinel_pid_reuse_creation_time_mismatch', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-sent-'));
  try {
    const lock = {
      pid: 4321, creation_time: 100001, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-1', token: 'tok-1', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock } });

    const calls = [];
    const res = await stopWindowsGateway({
      root,
      graceMs: 1000,
      allowForce: true,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({
          state: 'alive', pid, creation_time: 999999, sid: 'S-1-5-21-1001',
          exe_path: 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe',
        }),
        pipeCall: (p) => { calls.push(['pipe', p.action]); return { ok: true }; },
        terminateVerified: (p) => { calls.push(['term', p.pid]); return { ok: true, terminated: true }; },
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'identity_mismatch');
    assert.deepEqual(calls, [], '哨兵身份不匹配时严禁发管道停机或终止信号');
    assert.ok(fs.existsSync(path.join(root, 'gateway.lock')), '必须保留现场锁文件');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_win_stop_refuses_access_denied_unknown_process', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-unk-'));
  try {
    const lock = {
      pid: 5432, creation_time: 100001, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-1', token: 'tok-1', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock } });

    const calls = [];
    const res = await stopWindowsGateway({
      root,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({ state: 'unknown', reason: 'access_denied', pid }),
        pipeCall: () => { calls.push('pipe'); return { ok: true }; },
        terminateVerified: () => { calls.push('term'); return { ok: true }; },
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'process_state_unknown');
    assert.deepEqual(calls, []);
    assert.ok(fs.existsSync(path.join(root, 'gateway.lock')));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_win_stop_refuses_forged_lock_missing_matching_launcher', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-forged-'));
  try {
    const lock = {
      pid: 6543, creation_time: 100001, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-1', token: 'forged-tok', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock, token: 'different-tok' } });

    const calls = [];
    const res = await stopWindowsGateway({
      root,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({
          state: 'alive', pid, creation_time: 100001, sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe',
        }),
        pipeCall: () => { calls.push('pipe'); return { ok: true }; },
        terminateVerified: () => { calls.push('term'); return { ok: true }; },
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'ownership_unverified');
    assert.deepEqual(calls, []);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_win_stop_graceful_pipe_drain_and_shutdown_clears_lock_and_port', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-ok-'));
  try {
    const lock = {
      pid: 7654, creation_time: 222222, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-ok', generation_id: '0.1.82-abc',
      token: 'tok-ok', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock } });

    let alive = true;
    const actions = [];
    const res = await stopWindowsGateway({
      root,
      graceMs: 2000,
      allowForce: false,
      isWin: true,
      portInUseFn: async () => alive,
      winCtl: {
        inspectProcess: (pid) => alive
          ? { state: 'alive', pid, creation_time: 222222, sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe' }
          : { state: 'dead', pid },
        pipeCall: (p) => {
          actions.push(p.action);
          if (p.action === 'status') {
            return { ok: true, pid: 7654, creation_time: 222222, instance_id: 'inst-ok', state: 'running' };
          }
          if (p.action === 'drain') return { ok: true, draining: true, in_flight: 0, drained: true };
          if (p.action === 'shutdown') { alive = false; return { ok: true, shutting_down: true }; }
          return { ok: false };
        },
        terminateVerified: () => { throw new Error('must not force terminate on clean shutdown'); },
      },
    });
    assert.equal(res.ok, true);
    assert.equal(res.stopped, true);
    assert.equal(res.forced, false);
    assert.deepEqual(actions, ['status', 'drain', 'shutdown']);
    assert.ok(!fs.existsSync(path.join(root, 'gateway.lock')));
    assert.ok(!fs.existsSync(path.join(root, 'launcher.json')));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_win_stop_timeout_with_no_force_preserves_original_process_ac32d', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-timeout-'));
  try {
    const lock = {
      pid: 8765, creation_time: 333333, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-busy', generation_id: '0.1.82-abc',
      token: 'tok-busy', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock } });

    let forcedCalled = false;
    let shutdownCalled = false;
    const res = await stopWindowsGateway({
      root,
      graceMs: 350,
      allowForce: false,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({
          state: 'alive', pid, creation_time: 333333, sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe',
        }),
        pipeCall: (p) => {
          if (p.action === 'status') {
            return { ok: true, pid: 8765, creation_time: 333333, instance_id: 'inst-busy', state: 'running' };
          }
          if (p.action === 'drain') return { ok: true, draining: true, in_flight: 1, drained: false };
          if (p.action === 'shutdown') { shutdownCalled = true; return { ok: true }; }
          return { ok: false };
        },
        terminateVerified: () => { forcedCalled = true; return { ok: true }; },
      },
    });
    assert.equal(res.ok, false);
    assert.equal(res.code, 'stop_timeout');
    assert.equal(forcedCalled, false);
    assert.equal(shutdownCalled, false);
    assert.ok(fs.existsSync(path.join(root, 'gateway.lock')), '超时必须保留原锁与现场');
    assert.ok(fs.existsSync(path.join(root, 'launcher.json')));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_win_stop_timeout_with_allow_force_uses_verified_termination_only', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win2-force-'));
  try {
    const lock = {
      pid: 8888, creation_time: 444444, sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'inst-stuck', generation_id: '0.1.82-abc',
      token: 'tok-stuck', port: 9200,
    };
    writeState(root, { lock, launcher: { ...lock } });

    let alive = true;
    let verifiedExpected = null;
    const res = await stopWindowsGateway({
      root,
      graceMs: 300,
      allowForce: true,
      isWin: true,
      portInUseFn: async () => false,
      winCtl: {
        inspectProcess: (pid) => alive
          ? { state: 'alive', pid, creation_time: 444444, sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe' }
          : { state: 'dead', pid },
        pipeCall: (p) => {
          if (p.action === 'status') {
            return { ok: true, pid: 8888, creation_time: 444444, instance_id: 'inst-stuck', state: 'running' };
          }
          return { ok: true, draining: true, in_flight: 1, drained: false };
        },
        terminateVerified: (payload) => {
          verifiedExpected = payload.expected;
          alive = false;
          return { ok: true, code: 'terminated', terminated: true };
        },
      },
    });
    assert.equal(res.ok, true);
    assert.equal(res.forced, true);
    assert.equal(verifiedExpected.creation_time, 444444);
    assert.equal(verifiedExpected.sid, 'S-1-5-21-1001');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_cli_restart_roundtrip_and_refuse_on_unverified_ownership', () => {
  const py = process.env.ATLASFABRIC_PYTHON || (() => {
    for (const cmd of [['uv', ['python', 'find', '3.11']],
                       [path.join(os.homedir(), '.local', 'bin', 'uv'), ['python', 'find', '3.11']]]) {
      const r = spawnSync(cmd[0], cmd[1], { encoding: 'utf8' });
      if (r.status === 0 && r.stdout) return r.stdout.trim();
    }
    return null;
  })();
  assert.ok(py, 'dev python 3.11 not found');
  const env = {
    ...process.env,
    ATLASFABRIC_PYTHON: py,
    ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway'),
  };
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-restart-'));
  const root = path.join(tmp, 'root');
  const port = String(9420 + Math.floor(Math.random() * 120));
  try {
    const s1 = spawnSync(process.execPath, [CLI, 'start', '--port', port, '--root', root, '--no-tray'], { encoding: 'utf8', env, timeout: 40000 });
    assert.equal(s1.status, 0, `start failed: ${s1.stderr}`);
    const j1 = JSON.parse(s1.stdout);

    // 破坏 launcher.json token → restart 必须拒绝且不得启动第二实例，原 PID 保持存活
    const lp = path.join(root, 'launcher.json');
    const savedLauncher = fs.readFileSync(lp, 'utf8');
    const bad = JSON.parse(savedLauncher);
    bad.token = 'tampered-token';
    fs.writeFileSync(lp, JSON.stringify(bad), 'utf8');
    const badRestart = spawnSync(process.execPath, [CLI, 'restart', '--root', root, '--no-tray'], { encoding: 'utf8', env, timeout: 40000 });
    assert.notEqual(badRestart.status, 0, '伪造归属时 restart 必须失败');
    const stMid = JSON.parse(spawnSync(process.execPath, [CLI, 'status', '--root', root], { encoding: 'utf8', env }).stdout);
    assert.equal(stMid.pid, j1.pid, 'restart 失败后原进程必须保持存活且未另起新实例');

    // 恢复正常 launcher.json → restart 成功停净旧代并换新 PID 复用同端口
    fs.writeFileSync(lp, savedLauncher, 'utf8');
    const r2 = spawnSync(process.execPath, [CLI, 'restart', '--root', root, '--no-tray'], { encoding: 'utf8', env, timeout: 40000 });
    assert.equal(r2.status, 0, `restart failed: ${r2.stderr}`);
    const j2 = JSON.parse(r2.stdout);
    assert.equal(j2.restarted, true);
    assert.equal(j2.previous_pid, j1.pid);
    assert.equal(j2.port, Number(port));
    assert.notEqual(j2.pid, j1.pid);
  } finally {
    spawnSync(process.execPath, [CLI, 'stop', '--root', root], { encoding: 'utf8', env });
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_identity_matches_case_insensitive_on_windows', () => {
  const obs = { state: 'alive', pid: 10, creation_time: '134433390676053530', sid: 's-1-5-21-1', exe_path: 'C:\\AF\\Python.exe' };
  const exp = { pid: 10, creation_time: '134433390676053530', sid: 'S-1-5-21-1', exe_path: 'c:\\af\\python.exe' };
  assert.equal(identityMatchesJs(obs, exp, true).ok, true);
  // 64 位 FILETIME 末位仅差 1 tick（超过 JS Number.MAX_SAFE_INTEGER）仍须精确判不匹配
  const offByOne = { ...exp, creation_time: '134433390676053531' };
  assert.equal(identityMatchesJs(obs, offByOne, true).ok, false);
});

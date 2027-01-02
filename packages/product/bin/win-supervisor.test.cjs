// Phase 7 WIN3：Windows Go Supervisor 交接仲裁、二进制部署与 CLI 子命令单测。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { checkAndPerformWin2Handoff, ensureSupervisorBinary, resolveAvailableSupervisorBin } = require('./win-supervisor.cjs');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

test('test_win2_handoff_requires_explicit_flag_and_refuses_unknown_pid', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win3-ho-'));
  try {
    const lock = {
      pid: 4444, creation_time: '134433390000000001', sid: 'S-1-5-21-1001',
      exe_path: 'C:\\af\\python.exe', instance_id: 'win2-inst', generation_id: '0.1.83-abc',
      token: 'tok-win2', port: 9200,
    };
    fs.writeFileSync(path.join(root, 'gateway.lock'), JSON.stringify(lock), 'utf8');
    fs.writeFileSync(path.join(root, 'launcher.json'), JSON.stringify(lock), 'utf8');

    // ① 无 --handoff → 拒绝直接覆盖，提示 win2_handoff_required（AC-33d）
    const r1 = await checkAndPerformWin2Handoff({
      root,
      handoff: false,
      supervisorRunning: false,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({
          state: 'alive', pid, creation_time: '134433390000000001',
          sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe',
        }),
        pipeCall: () => { throw new Error('must not call pipe without --handoff'); },
        terminateVerified: () => { throw new Error('must not kill'); },
      },
    });
    assert.equal(r1.ok, false);
    assert.equal(r1.code, 'win2_handoff_required');
    assert.equal(r1.exitCode, 4);

    // ② 身份不符（未知既有 PID）即使带 --handoff 也严禁收编
    const rBad = await checkAndPerformWin2Handoff({
      root,
      handoff: true,
      supervisorRunning: false,
      isWin: true,
      winCtl: {
        inspectProcess: (pid) => ({
          state: 'alive', pid, creation_time: '999999999999999999',
          sid: 'S-1-5-21-1001', exe_path: 'C:\\Windows\\System32\\powershell.exe',
        }),
        pipeCall: () => { throw new Error('must not touch foreign pid'); },
        terminateVerified: () => { throw new Error('must not kill foreign pid'); },
      },
    });
    assert.equal(rBad.ok, false);
    assert.equal(rBad.code, 'unverified_existing_pid');

    // ③ 显式 --handoff + 归属相符 → 经 WIN2 受保护管道排空停净旧代后放行宿主启动
    let alive = true;
    const actions = [];
    const rOk = await checkAndPerformWin2Handoff({
      root,
      handoff: true,
      supervisorRunning: false,
      isWin: true,
      portInUseFn: async () => alive,
      winCtl: {
        inspectProcess: (pid) => alive
          ? { state: 'alive', pid, creation_time: '134433390000000001', sid: 'S-1-5-21-1001', exe_path: 'C:\\af\\python.exe' }
          : { state: 'dead', pid },
        pipeCall: (p) => {
          actions.push(p.action);
          if (p.action === 'status') {
            return { ok: true, pid: 4444, creation_time: '134433390000000001', instance_id: 'win2-inst' };
          }
          if (p.action === 'drain') return { ok: true, drained: true, in_flight: 0 };
          if (p.action === 'shutdown') { alive = false; return { ok: true, shutting_down: true }; }
          return { ok: false };
        },
        terminateVerified: () => { throw new Error('clean handoff should not force kill'); },
      },
    });
    assert.equal(rOk.ok, true);
    assert.equal(rOk.handedOff, true);
    assert.equal(rOk.previousPid, 4444);
    assert.deepEqual(actions, ['status', 'drain', 'shutdown']);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('test_ensure_supervisor_binary_stages_independently_of_prefix', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-win3-stage-'));
  try {
    const binDir = path.join(tmp, 'pkg', 'bin');
    const supSrcDir = path.join(tmp, 'pkg', 'vendor', 'atlasfabric-runtime-win32-x64', 'supervisor');
    const root = path.join(tmp, 'root');
    fs.mkdirSync(binDir, { recursive: true });
    fs.mkdirSync(supSrcDir, { recursive: true });
    fs.writeFileSync(path.join(supSrcDir, 'af-supervisor.exe'), 'MZ-synthetic-pe-bytes');
    fs.writeFileSync(path.join(supSrcDir, 'manifest.json'), '{"supervisor_version":"0.1.83"}');

    const r1 = ensureSupervisorBinary({ binDir, root });
    assert.equal(r1.staged, true);
    assert.ok(fs.existsSync(path.join(root, 'supervisor', 'af-supervisor.exe')));
    assert.ok(fs.existsSync(path.join(root, 'supervisor', 'manifest.json')));

    const r2 = ensureSupervisorBinary({ binDir, root });
    assert.equal(r2.staged, false);
    assert.equal(r2.sha256, r1.sha256);

    // 移走 pkg 侧原件后，root/supervisor 仍独立可读（解耦 npm prefix）
    fs.rmSync(supSrcDir, { recursive: true, force: true });
    assert.equal(resolveAvailableSupervisorBin({ binDir, root }), path.join(root, 'supervisor', 'af-supervisor.exe'));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_supervisor_subcommand_reports_windows_only_on_posix', () => {
  if (process.platform === 'win32') return;
  const r = spawnSync(process.execPath, [CLI, 'supervisor', 'status'], { encoding: 'utf8' });
  assert.equal(r.status, 2);
  assert.match(r.stderr, /windows_only/);
  const ra = spawnSync(process.execPath, [CLI, 'autostart', 'status'], { encoding: 'utf8' });
  assert.equal(ra.status, 2);
  assert.match(ra.stderr, /windows_only/);
});

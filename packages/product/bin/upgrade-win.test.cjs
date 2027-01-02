'use strict';
// Phase 7 WIN5（FR-35 / T-35 / AC-35 / AC-35b / AC-35c）完整单测与故障注入矩阵：
// ① win32-x64 计划放行 + 禁止在 Windows 生成 systemd unit；
// ② AC-35b：旧宿主缺 generation_switch/maintenance 能力 → 维护前拒绝、零停机；
// ③ AC-35 成功路径：双代不可变目录、旧代锁文件零覆写、active.json 携 transaction_id；
// ④ AC-35c 断点①：替换指针后、迁移至 verifying 前崩溃 → 恢复后同一指针写入次数恒为 1（零重复写）、零二次安装；
// ⑤ AC-35c 断点②：committed 落盘后 finalize 失败 → rollbackCount=0、新代保留、零二次安装；修复续办至 succeeded 并尊重维护期 stop；
// ⑥ AC-35 单次回退（rolled_back）与指针损坏/双重失败（recovery_required，保留两代、宿主锁定禁自启）。

const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { createPlan } = require('./upgrade-plan.cjs');
const { createJob, loadJob } = require('./upgrade-jobs.cjs');
const { runJob } = require('./upgrade-worker.cjs');
const { unitFile } = require('./upgrade-supervise.cjs');
const { readActiveGeneration } = require('./lib.cjs');

function sha256(buf) {
  return createHash('sha256').update(buf).digest('hex');
}

function makeFakeWinGeneration(root, version, digest) {
  const id = `${version}-${digest}`;
  const dir = path.join(root, 'runtime', 'versions', id);
  fs.mkdirSync(path.join(dir, 'python'), { recursive: true });
  fs.mkdirSync(path.join(dir, 'gateway', 'atlasfabric_gateway'), { recursive: true });
  fs.mkdirSync(path.join(dir, 'console'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'python', 'python.exe'), `stub-py-${version}`);
  fs.writeFileSync(path.join(dir, 'python', 'python311.dll'), `locked-dll-${version}`);
  fs.writeFileSync(path.join(dir, 'gateway', 'atlasfabric_gateway', '__init__.py'), `__version__ = "${version}"\n`);
  fs.writeFileSync(path.join(dir, 'gateway', 'atlasfabric_gateway', 'server.py'), '# stub\n');
  const consoleHtml = `<html><body>AtlasFabric ${version}</body></html>`;
  fs.writeFileSync(path.join(dir, 'console', 'index.html'), consoleHtml);
  const consoleSha = sha256(Buffer.from(consoleHtml));
  fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify({
    schema_version: 1,
    id,
    version,
    digest,
    platform: 'win32-x64',
    console_sha256: consoleSha,
  }, null, 2));
  fs.writeFileSync(path.join(dir, '.complete'), `${id}\n`);
  return { id, version, digest, dir, consoleSha };
}

function makeWinUpgradeFixture(tag, { sourceVer = '0.1.84', targetVer = '0.1.85' } = {}) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), `af-win5-${tag}-`));
  const root = path.join(tmp, 'root');
  const prefix = path.join(tmp, 'prefix');
  const jobsDir = path.join(root, 'upgrade-jobs');
  const cacheDir = path.join(jobsDir, 'cache');
  const compatDir = path.join(jobsDir, 'compat');
  fs.mkdirSync(path.join(root, 'config'), { recursive: true });
  fs.mkdirSync(path.join(root, 'data'), { recursive: true });
  fs.mkdirSync(cacheDir, { recursive: true });
  fs.mkdirSync(compatDir, { recursive: true });
  fs.mkdirSync(prefix, { recursive: true });

  fs.writeFileSync(path.join(root, 'config', 'profiles.json'), '{"schema_version":1,"profiles":{}}');

  const srcGen = makeFakeWinGeneration(root, sourceVer, '111111111111');
  fs.writeFileSync(path.join(root, 'runtime', 'active.json'), JSON.stringify({
    schema_version: 1,
    current: { id: srcGen.id, version: sourceVer, digest: srcGen.digest, platform: 'win32-x64' },
    previous: null,
  }, null, 2));
  fs.mkdirSync(path.join(root, 'runtime', 'atlasfabric-runtime-win32-x64'), { recursive: true });
  fs.writeFileSync(path.join(root, 'runtime', 'atlasfabric-runtime-win32-x64', '.extracted'), `${sourceVer}\n`);

  const srcPayload = Buffer.from(`synthetic-src-tgz-${tag}-${sourceVer}`);
  const dstPayload = Buffer.from(`synthetic-dst-tgz-${tag}-${targetVer}`);
  const srcSha = sha256(srcPayload);
  const dstSha = sha256(dstPayload);
  fs.writeFileSync(path.join(cacheDir, `atlaswork-atlasfabric-${sourceVer}-${srcSha.slice(0, 12)}.tgz`), srcPayload);
  fs.writeFileSync(path.join(cacheDir, `atlaswork-atlasfabric-${targetVer}-${dstSha.slice(0, 12)}.tgz`), dstPayload);
  fs.writeFileSync(path.join(compatDir, `${sourceVer}-${targetVer}.json`), JSON.stringify({
    sourceSha256: srcSha,
    targetSha256: dstSha,
    platform: 'win32-x64',
  }));

  // 初始 CLI 包版本写入 prefix
  const pkgJsonPath = path.join(prefix, 'node_modules', '@atlaswork', 'atlasfabric', 'package.json');
  fs.mkdirSync(path.dirname(pkgJsonPath), { recursive: true });
  fs.writeFileSync(pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: sourceVer }));

  const observed = {
    sourceVersion: sourceVer,
    targetVersion: targetVer,
    sourceSha256: srcSha,
    targetSha256: dstSha,
    platform: 'win32-x64',
    prefix,
    root,
    instance: { pid: process.pid, port: 9200, token: `tok-${tag}` },
  };
  const plan = createPlan(observed, 1_000_000);
  const job = createJob(jobsDir, plan, plan.id, `idem-${tag}`, observed, 1_000_001);

  const stageFn = ({ root: r, expectedVersion }) => {
    const g = makeFakeWinGeneration(r, expectedVersion, '222222222222');
    return { generationId: g.id, version: g.version, digest: g.digest, dir: g.dir, consoleSha: g.consoleSha };
  };

  return { tmp, root, prefix, jobsDir, cacheDir, srcGen, observed, plan, job, stageFn, pkgJsonPath };
}

function makeFakeSupervisor({
  generationSwitch = true,
  maintenance = true,
  desired = 'running',
  initialGenId = '0.1.84-111111111111',
  initialVer = '0.1.84',
} = {}) {
  const sup = {
    state: 'running',
    desired,
    maintenanceJobId: '',
    activeGenId: initialGenId,
    runningVersion: initialVer,
    childPid: 4001,
    calls: [],
  };
  const ctlFn = ({ action, params = {} }) => {
    sup.calls.push({ action, params });
    if (action === 'handshake') {
      return {
        ok: true,
        protocolVersion: 1,
        supervisorVersion: generationSwitch ? '0.1.85' : '0.1.84',
        data: {
          instance_id: 'sup-test-1',
          capabilities: {
            protocol_range: [1, 1],
            actions: generationSwitch
              ? ['handshake', 'status', 'start', 'stop', 'enter_maintenance', 'switch_generation', 'exit_maintenance', 'shutdown']
              : ['handshake', 'status', 'start', 'stop', 'enter_maintenance', 'exit_maintenance', 'shutdown'],
            maintenance,
            generation_switch: generationSwitch,
            shutdown: true,
          },
        },
      };
    }
    if (action === 'status') {
      return {
        ok: true,
        data: {
          state: sup.state,
          desired: sup.desired,
          port: 9200,
          child_pid: sup.childPid,
          active_generation_id: sup.activeGenId,
          running_version: sup.runningVersion,
          maintenance_job_id: sup.maintenanceJobId,
        },
      };
    }
    if (action === 'enter_maintenance') {
      sup.state = 'maintenance';
      sup.maintenanceJobId = params.job_id;
      if (params.drain_child) sup.childPid = 0;
      return { ok: true, data: { state: sup.state } };
    }
    if (action === 'switch_generation') {
      if (sup.state !== 'maintenance' || sup.maintenanceJobId !== params.job_id) {
        return { ok: false, error: 'maintenance_required' };
      }
      sup.activeGenId = params.generation_id;
      sup.runningVersion = String(params.generation_id).split('-')[0];
      sup.childPid = 5002;
      return { ok: true, data: { state: sup.state, active_generation_id: sup.activeGenId, child_pid: sup.childPid } };
    }
    if (action === 'exit_maintenance') {
      if (sup.state !== 'maintenance' || sup.maintenanceJobId !== params.job_id) {
        return { ok: false, error: 'maintenance_exit_rejected' };
      }
      sup.maintenanceJobId = '';
      if (params.recovery_required) {
        sup.state = 'recovery_required';
        sup.childPid = 0;
      } else if (sup.desired === 'stopped') {
        sup.state = 'stopped';
        sup.childPid = 0;
      } else {
        sup.state = 'running';
      }
      return { ok: true, data: { state: sup.state, desired: sup.desired, child_pid: sup.childPid } };
    }
    return { ok: false, error: 'unknown_action' };
  };
  return { sup, ctlFn };
}

test('test_win5_plan_accepts_win32_x64_and_forbids_systemd_unit', () => {
  const f = makeWinUpgradeFixture('plan');
  try {
    assert.equal(f.plan.facts.platform, 'win32-x64');
    assert.throws(
      () => unitFile({ pkgBin: 'C:\\af\\bin', jobsDir: 'C:\\af\\jobs', platform: 'win32' }),
      /禁止生成 systemd unit/,
    );
  } finally {
    fs.rmSync(f.tmp, { recursive: true, force: true });
  }
});

test('test_win5_ac35b_old_supervisor_missing_generation_switch_rejected_before_maintenance', () => {
  const f = makeWinUpgradeFixture('oldsup');
  try {
    const { sup, ctlFn } = makeFakeSupervisor({ generationSwitch: false });
    const out = runJob({
      jobsDir: f.jobsDir,
      jobId: f.job.jobId,
      ctlFn,
      stageFn: f.stageFn,
      npmRunner: () => { throw new Error('must not install npm package when supervisor incompatible'); },
      verifyLiveFn: () => { throw new Error('must not reach verify'); },
    });
    assert.equal(out.exit, 3);
    assert.equal(out.job.state, 'failed_precheck');
    assert.equal(sup.state, 'running', '旧宿主不得停机或进入维护（零停机）');
    assert.equal(sup.calls.some((c) => c.action === 'enter_maintenance'), false);
    assert.equal(readActiveGeneration(f.root).version, '0.1.84');
  } finally {
    fs.rmSync(f.tmp, { recursive: true, force: true });
  }
});

test('test_win5_ac35_happy_path_preserves_old_generation_and_switches_atomically', () => {
  const f = makeWinUpgradeFixture('happy');
  try {
    const { sup, ctlFn } = makeFakeSupervisor();
    const oldDllPath = path.join(f.srcGen.dir, 'python', 'python311.dll');
    const oldDllStatBefore = fs.statSync(oldDllPath);
    let installs = 0;

    const out = runJob({
      jobsDir: f.jobsDir,
      jobId: f.job.jobId,
      ctlFn,
      stageFn: f.stageFn,
      npmRunner: (cmd, args) => {
        installs += 1;
        assert.ok(args.some((a) => String(a).includes('0.1.85-')));
        fs.writeFileSync(f.pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: '0.1.85' }));
        return 0;
      },
      verifyLiveFn: () => ({ ok: true, external_calls: 0 }),
    });

    assert.equal(out.exit, 0);
    assert.equal(out.job.state, 'succeeded');
    assert.equal(out.job.rollbackCount, 0);
    assert.equal(installs, 1);
    assert.equal(sup.state, 'running');
    assert.equal(fs.existsSync(path.join(f.root, '.upgrade-maintenance')), false);

    // 旧代目录与 DLL 原封不动（严禁就地覆写运行中二进制）
    assert.equal(fs.existsSync(oldDllPath), true);
    assert.equal(fs.readFileSync(oldDllPath, 'utf8'), 'locked-dll-0.1.84');
    assert.equal(fs.statSync(oldDllPath).ino, oldDllStatBefore.ino);

    // 指针携 transaction_id 与 previous
    const activeRaw = JSON.parse(fs.readFileSync(path.join(f.root, 'runtime', 'active.json'), 'utf8'));
    assert.equal(activeRaw.transaction_id, f.job.jobId);
    assert.equal(activeRaw.current.version, '0.1.85');
    assert.equal(activeRaw.previous.id, f.srcGen.id);
  } finally {
    fs.rmSync(f.tmp, { recursive: true, force: true });
  }
});

test('test_win5_ac35c_breakpoint1_crash_after_pointer_switch_zero_duplicate_pointer_write', () => {
  const f = makeWinUpgradeFixture('ac35c-bp1');
  try {
    const { sup, ctlFn } = makeFakeSupervisor();
    let pointerWrites = 0;
    let npmInstalls = 0;
    let crashOnce = true;

    const npmRunner = () => {
      npmInstalls += 1;
      fs.writeFileSync(f.pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: '0.1.85' }));
      return 0;
    };
    const hooks = {
      onAfterPointerWrite: () => { pointerWrites += 1; },
      afterPointerSwitch: () => {
        if (crashOnce) {
          crashOnce = false;
          throw Object.assign(new Error('AC-35c 断点①：替换指针后断电'), { fatal: true });
        }
      },
    };

    assert.throws(() => runJob({
      jobsDir: f.jobsDir, jobId: f.job.jobId, ctlFn, stageFn: f.stageFn, npmRunner,
      verifyLiveFn: () => ({ ok: true }), hooks,
    }), /断点①/);

    const mid = loadJob(f.jobsDir, f.job.jobId);
    assert.equal(mid.state, 'switching');
    assert.equal(pointerWrites, 1);
    assert.equal(npmInstalls, 1);

    // 恢复续办同一任务：对同一指针重复写入次数必须为 0（总计仍为 1），无第二次安装
    const resumed = runJob({
      jobsDir: f.jobsDir, jobId: f.job.jobId, ctlFn, stageFn: f.stageFn, npmRunner,
      verifyLiveFn: () => ({ ok: true }), hooks,
    });
    assert.equal(resumed.exit, 0);
    assert.equal(resumed.job.state, 'succeeded');
    assert.equal(pointerWrites, 1, 'AC-35c：同一指针不得重复写入');
    assert.equal(npmInstalls, 1, 'AC-35c：不得重复安装目标包');
    assert.equal(sup.state, 'running');
  } finally {
    fs.rmSync(f.tmp, { recursive: true, force: true });
  }
});

test('test_win5_ac35c_breakpoint2_committed_finalize_failure_forward_only_and_honors_stop', () => {
  const f = makeWinUpgradeFixture('ac35c-bp2');
  try {
    const { sup, ctlFn } = makeFakeSupervisor();
    let npmInstalls = 0;
    let failFinalizeOnce = true;

    const npmRunner = () => {
      npmInstalls += 1;
      fs.writeFileSync(f.pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: '0.1.85' }));
      return 0;
    };
    const hooks = {
      beforeFinalize: () => {
        // 模拟维护期用户执行了 stop（desired=stopped）
        sup.desired = 'stopped';
        if (failFinalizeOnce) {
          failFinalizeOnce = false;
          throw new Error('AC-35c 断点②：committed 后 finalize 瞬态失败');
        }
      },
    };

    assert.throws(() => runJob({
      jobsDir: f.jobsDir, jobId: f.job.jobId, ctlFn, stageFn: f.stageFn, npmRunner,
      verifyLiveFn: () => ({ ok: true }), hooks,
    }), /断点②/);

    // 断言：committed 不可逆，rollbackCount 恒为 0，新代仍在，无第二次安装
    const afterFail = loadJob(f.jobsDir, f.job.jobId);
    assert.equal(afterFail.state, 'committed');
    assert.equal(afterFail.rollbackCount, 0, 'AC-35c：committed 后失败禁止回退');
    assert.equal(readActiveGeneration(f.root).version, '0.1.85');
    assert.equal(npmInstalls, 1);

    // 修复后同一任务续办至 succeeded：清维护标记、无第二次安装、且尊重维护期 stop（终态 stopped）
    const resumed = runJob({
      jobsDir: f.jobsDir, jobId: f.job.jobId, ctlFn, stageFn: f.stageFn, npmRunner,
      verifyLiveFn: () => ({ ok: true }), hooks,
    });
    assert.equal(resumed.exit, 0);
    assert.equal(resumed.job.state, 'succeeded');
    assert.equal(resumed.job.rollbackCount, 0);
    assert.equal(npmInstalls, 1);
    assert.equal(fs.existsSync(path.join(f.root, '.upgrade-maintenance')), false);
    assert.equal(sup.state, 'stopped', 'AC-35b/c：维护期 stop 必须在提交收尾后得到尊重');
  } finally {
    fs.rmSync(f.tmp, { recursive: true, force: true });
  }
});

test('test_win5_ac35_verify_failure_single_rollback_and_corrupt_pointer_recovery_required', () => {
  // 场景 A：新代健康校验失败 → 单次回退至旧代（rolled_back）
  const f1 = makeWinUpgradeFixture('rb-ok');
  try {
    const { sup, ctlFn } = makeFakeSupervisor();
    const out = runJob({
      jobsDir: f1.jobsDir,
      jobId: f1.job.jobId,
      ctlFn,
      stageFn: f1.stageFn,
      npmRunner: (cmd, args) => {
        const ver = args.some((a) => String(a).includes('0.1.85-')) ? '0.1.85' : '0.1.84';
        fs.writeFileSync(f1.pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: ver }));
        return 0;
      },
      verifyLiveFn: () => { throw new Error('新代健康检查失败'); },
    });
    assert.equal(out.exit, 3);
    assert.equal(out.job.state, 'rolled_back');
    assert.equal(out.job.rollbackCount, 1);
    assert.equal(readActiveGeneration(f1.root).version, '0.1.84');
    assert.equal(sup.state, 'running');
    assert.equal(sup.activeGenId, f1.srcGen.id);
    assert.equal(fs.existsSync(path.join(f1.root, '.upgrade-maintenance')), false);
  } finally {
    fs.rmSync(f1.tmp, { recursive: true, force: true });
  }

  // 场景 B：验证失败且 active.json 损坏 → 进入 recovery_required，保留两代，宿主暂停自动拉起
  const f2 = makeWinUpgradeFixture('rb-corrupt');
  try {
    const { sup, ctlFn } = makeFakeSupervisor();
    const out = runJob({
      jobsDir: f2.jobsDir,
      jobId: f2.job.jobId,
      ctlFn,
      stageFn: f2.stageFn,
      npmRunner: () => {
        fs.writeFileSync(f2.pkgJsonPath, JSON.stringify({ name: '@atlaswork/atlasfabric', version: '0.1.85' }));
        return 0;
      },
      verifyLiveFn: () => {
        fs.writeFileSync(path.join(f2.root, 'runtime', 'active.json'), '{corrupted-pointer');
        throw new Error('新代验证失败且指针损坏');
      },
    });
    assert.equal(out.exit, 4);
    assert.equal(out.job.state, 'recovery_required');
    assert.equal(out.job.rollbackCount, 1);
    assert.equal(sup.state, 'recovery_required', '宿主必须锁定 recovery_required 暂停自动拉起');
    // 保留两代目录供人工恢复
    const gens = fs.readdirSync(path.join(f2.root, 'runtime', 'versions')).filter((n) => !n.startsWith('.'));
    assert.equal(gens.length, 2, `recovery_required 必须保留两代目录，实得 ${gens.join(',')}`);
  } finally {
    fs.rmSync(f2.tmp, { recursive: true, force: true });
  }
});

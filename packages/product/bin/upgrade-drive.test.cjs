'use strict';
// T-05 RED：drive 驱动器（监督服务可测内核，AC-05 本体逻辑）——
// ①happy：prepared→succeeded 逐步调用各 handler 恰一次；
// ②崩溃续办：switching 前进程死亡→重新 drive 从断点继续，已完成步 handler
//   调用计数不增（不重放历史）；③失败分派：rehearse 失败→failed_precheck、
//   drain 失败→cancelled、verify 失败→rolling_back→rolled_back、
//   rollback 失败→recovery_required；④终态后再 drive=幂等空转。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { createPlan } = require('./upgrade-plan.cjs');
const { createJob } = require('./upgrade-jobs.cjs');
const { drive } = require('./upgrade-drive.cjs');

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `af-u2drv-${t}-`));
  const jobsDir = path.join(dir, 'jobs');
  const observed = {
    sourceVersion: '0.1.49', targetVersion: '0.1.50',
    sourceSha256: 'a'.repeat(64), targetSha256: 'b'.repeat(64),
    platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: path.join(dir, 'root'),
    instance: { pid: 1234, port: 9200, token: 'tok-' + t },
  };
  const plan = createPlan(observed, 1_000_000);
  const job = createJob(jobsDir, plan, plan.id, 'idem-' + t, observed, 1_000_001);
  return { dir, jobsDir, job };
}

const OK = {
  rehearse: () => 'rehearsed-ok', drain: () => 'drained',
  backup: () => 'backup-ok', switch: () => 'switched',
  verify: () => 'verified', finalize: () => 'finalized',
  rollback: () => 'rolled-back',
};

test('test_drive_happy_path_calls_each_handler_once', () => {
  const f = fixture('happy');
  const calls = {};
  const h = {};
  for (const k of Object.keys(OK)) h[k] = () => { calls[k] = (calls[k] ?? 0) + 1; return OK[k](); };
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'succeeded');
  assert.deepEqual(calls, { rehearse: 1, drain: 1, backup: 1, switch: 1, verify: 1, finalize: 1 });
});

test('test_drive_resumes_after_crash_without_reexecution', () => {
  const f = fixture('crash');
  const calls = {};
  const h = {};
  for (const k of Object.keys(OK)) {
    h[k] = () => {
      calls[k] = (calls[k] ?? 0) + 1;
      if (k === 'switch' && calls.switch === 1) {
        // 进程死亡模拟：fatal 标记——驱动器不派发失败，状态停在最后持久边界
        throw Object.assign(new Error('进程死亡模拟——切换中断'), { fatal: true });
      }
      return OK[k]();
    };
  }
  // 第一次 drive：switch 首次 fatal → 冒泡，状态停在 backed_up（switch 未完成）
  assert.throws(() => drive(f.jobsDir, f.job.jobId, h), /进程死亡/);
  const after1 = require('./upgrade-jobs.cjs').loadJob(f.jobsDir, f.job.jobId);
  assert.equal(after1.state, 'switching'); // 进入切换已持久化，handler 中断即停在此态
  // 重新 drive（监督服务拉起）：从 backed_up 续办——已完成步不再调用
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'succeeded');
  assert.equal(calls.rehearse, 1, 'rehearse 不得重放');
  assert.equal(calls.drain, 1, 'drain 不得重放');
  assert.equal(calls.backup, 1, 'backup 不得重放');
  assert.equal(calls.switch, 2, 'switch 恰好重试一次');
});

test('test_drive_failure_dispatch_matches_contract', () => {
  // rehearse 失败 → failed_precheck
  let f = fixture('f1');
  let job = drive(f.jobsDir, f.job.jobId, { ...OK, rehearse: () => { throw new Error('试跑失败'); } });
  assert.equal(job.state, 'failed_precheck');
  // drain 失败 → cancelled（旧服务恢复接入）
  f = fixture('f2');
  job = drive(f.jobsDir, f.job.jobId, { ...OK, drain: () => { throw new Error('排空超时'); } });
  assert.equal(job.state, 'cancelled');
  // verify 失败 → rolling_back → rolled_back（D2 受控回退）
  f = fixture('f3');
  job = drive(f.jobsDir, f.job.jobId, { ...OK, verify: () => { throw new Error('页脚校验失败'); } });
  assert.equal(job.state, 'rolled_back');
  // rollback 失败 → recovery_required（仅回退一次，标记救援）
  f = fixture('f4');
  job = drive(f.jobsDir, f.job.jobId, { ...OK, verify: () => { throw new Error('x'); },
    rollback: () => { throw new Error('旧包回装失败'); } });
  assert.equal(job.state, 'recovery_required');
});

test('test_drive_terminal_is_noop', () => {
  const f = fixture('term');
  drive(f.jobsDir, f.job.jobId, OK);
  const calls = {};
  const h = { ...OK, rehearse: () => { calls.r = 1; } };
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'succeeded');
  assert.deepEqual(calls, {});
});

'use strict';
// U2 状态机引擎契约（T-04/05 核心；design.md U2 状态图）：
// ①全序迁移逐跳合法（非法迁移抛错）；②终态锁定；
// ③committed 不可回退（持久化后只允许向前恢复）；
// ④rolling_back 计数回退次数；recovery_required 只能从 rolling_back 进入；
// ⑤重启续办：状态与意图台账持久，resume 不重复已记录步骤。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { createPlan } = require('./upgrade-plan.cjs');
const { createJob, acquireLocks, releaseLocks, loadJob } = require('./upgrade-jobs.cjs');
const { transition, resumeJob } = require('./upgrade-executor.cjs');

function fixture(t, now = 1_000_000) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `af-u2sm-${t}-`));
  const jobsDir = path.join(dir, 'jobs');
  const observed = {
    sourceVersion: '0.1.49', targetVersion: '0.1.50',
    sourceSha256: 'a'.repeat(64), targetSha256: 'b'.repeat(64),
    platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: path.join(dir, 'root'),
    instance: { pid: 1234, port: 9200, token: 'tok-' + t },
  };
  const plan = createPlan(observed, now);
  const job = createJob(jobsDir, plan, plan.id, 'idem-' + t, observed, now + 1);
  return { dir, jobsDir, observed, plan, job };
}

const HAPPY = ['rehearsed', 'draining', 'backed_up', 'switching', 'verifying', 'committed', 'succeeded'];

test('test_happy_path_transitions_record_intent_each_hop', () => {
  const f = fixture('happy');
  let job = f.job;
  for (const to of HAPPY) {
    job = transition(f.jobsDir, job.jobId, to, `step:${to}`);
    assert.equal(job.state, to);
    assert.ok(job.steps.at(-1).step.includes(to)); // 每跳意图在册
  }
  const loaded = loadJob(f.jobsDir, job.jobId);
  assert.equal(loaded.state, 'succeeded');
  assert.equal(loaded.steps.length, HAPPY.length);
});

test('test_illegal_transition_and_terminal_lock', () => {
  const f = fixture('illegal');
  assert.throws(() => transition(f.jobsDir, f.job.jobId, 'switching', 'skip'),
    /非法迁移|illegal/i);
  let job = f.job;
  for (const to of HAPPY) job = transition(f.jobsDir, job.jobId, to, 'x');
  assert.throws(() => transition(f.jobsDir, job.jobId, 'rolling_back', 'late'),
    /终态|terminal/i);
});

test('test_committed_forbids_rollback_forward_only', () => {
  const f = fixture('committed');
  let job = f.job;
  for (const to of ['rehearsed', 'draining', 'backed_up', 'switching', 'verifying', 'committed']) {
    job = transition(f.jobsDir, job.jobId, to, 'x');
  }
  // 持久化 committed 后只允许向前（恢复接入），回退被拒
  assert.throws(() => transition(f.jobsDir, job.jobId, 'rolling_back', 'panic'),
    /committed|向前/i);
  const toSucceeded = transition(f.jobsDir, job.jobId, 'succeeded', '恢复接入');
  assert.equal(toSucceeded.state, 'succeeded');
});

test('test_rollback_counts_and_recovery_entry_only_from_rolling_back', () => {
  const f = fixture('rb');
  let job = f.job;
  for (const to of ['rehearsed', 'draining', 'backed_up', 'switching']) {
    job = transition(f.jobsDir, job.jobId, to, 'x');
  }
  job = transition(f.jobsDir, job.jobId, 'rolling_back', '验证失败');
  assert.equal(job.rollbackCount, 1);
  job = transition(f.jobsDir, job.jobId, 'rolled_back', '旧版复验通过');
  assert.equal(job.state, 'rolled_back');
  // recovery_required 只能从 rolling_back 进入
  assert.throws(() => transition(f.jobsDir, job.jobId, 'recovery_required', '绕过'),
    /非法迁移|illegal/i);
  const f2 = fixture('rb2');
  let j2 = f2.job;
  for (const to of ['rehearsed', 'draining', 'backed_up', 'switching']) j2 = transition(f2.jobsDir, j2.jobId, to, 'x');
  j2 = transition(f2.jobsDir, j2.jobId, 'rolling_back', '验证失败');
  j2 = transition(f2.jobsDir, j2.jobId, 'recovery_required', '旧版复验失败');
  assert.equal(j2.state, 'recovery_required');
  assert.equal(j2.rollbackCount, 1);
});

test('test_resume_after_crash_continues_without_duplicate_steps', () => {
  const f = fixture('resume');
  let job = f.job;
  transition(f.jobsDir, job.jobId, 'rehearsed', 'x');
  transition(f.jobsDir, job.jobId, 'draining', 'x');
  const stepsBefore = loadJob(f.jobsDir, job.jobId).steps.length;
  // 模拟崩溃重启：resume 只读续办（状态/意图不变），随后续跳不重复历史
  const resumed = resumeJob(f.jobsDir, job.jobId);
  assert.equal(resumed.job.state, 'draining');
  assert.equal(resumed.job.steps.length, stepsBefore);
  assert.equal(resumed.nextLegal.sort().join(','), ['backed_up', 'cancelled'].sort().join(','));
  job = transition(f.jobsDir, job.jobId, 'backed_up', '续办');
  assert.equal(loadJob(f.jobsDir, job.jobId).steps.length, stepsBefore + 1);
});

'use strict';
// T-04 RED（U2 · D1 确认与互斥）：任务持久化与双锁契约——
// ①前缀锁+根目录锁依次获取（O_EXCL 原子性；持锁期间二次获取拒绝）
// ②幂等键：同键复用原任务（不重复执行面），同计划异键冲突
// ③过期计划拒绝入册（verifyConfirmation=false 时 createJob 拒绝）
// ④外部动作前意图持久化（recordIntent 原子落盘、重启可读）
// ⑤任务记录形态：jobId/idempotencyKey/planId/planDigest/state/steps/rollbackCount
// 依据 design.md U2 节 + tasks.md T-04 + acceptance.md AC-04。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { createPlan, verifyConfirmation } = require('./upgrade-plan.cjs');
const { createJob, acquireLocks, releaseLocks, recordIntent, loadJob } = require('./upgrade-jobs.cjs');

function tmp(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `af-u2jobs-${t}-`));
  return dir;
}

const OBSERVED = (dir) => ({
  sourceVersion: '0.1.49', targetVersion: '0.1.50',
  sourceSha256: 'a'.repeat(64), targetSha256: 'b'.repeat(64),
  platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: path.join(dir, 'root'),
  instance: { pid: 1234, port: 9200, token: 'tok-' + path.basename(dir) },
});

test('test_create_job_persists_record_with_plan_digest', () => {
  const dir = tmp('create');
  const jobsDir = path.join(dir, 'jobs');
  const observed = OBSERVED(dir);
  const plan = createPlan(observed, 1_000_000);
  const job = createJob(jobsDir, plan, plan.id, 'idem-1', observed, 1_000_001);
  assert.equal(job.state, 'prepared');
  assert.equal(job.idempotencyKey, 'idem-1');
  assert.equal(job.planId, plan.id);
  assert.equal(job.rollbackCount, 0);
  // 落盘可读、形态一致
  const loaded = loadJob(jobsDir, job.jobId);
  assert.equal(loaded.jobId, job.jobId);
  assert.equal(loaded.state, 'prepared');
  assert.ok(loaded.planDigest && loaded.planDigest !== plan.id); // 摘要≠计划 id（脱敏引用）
  // 凭据不落盘：token 原文不得出现在任务目录
  const raw = JSON.stringify(fs.readdirSync(jobsDir)
    .map((f) => fs.readFileSync(path.join(jobsDir, f), 'utf8')));
  assert.ok(!raw.includes(observed.instance.token), '任务目录不得含实例 token 明文');
});

test('test_idempotent_key_reuses_same_job_and_conflict_on_new_key', () => {
  const dir = tmp('idem');
  const jobsDir = path.join(dir, 'jobs');
  const observed = OBSERVED(dir);
  const plan = createPlan(observed, 1_000_000);
  const j1 = createJob(jobsDir, plan, plan.id, 'idem-A', observed, 1_000_001);
  // 同键重放 → 原任务（不新建）
  const j2 = createJob(jobsDir, plan, plan.id, 'idem-A', observed, 1_000_002);
  assert.equal(j2.jobId, j1.jobId);
  // 同计划异键 → 冲突（D1：确认绑定目标，重入需显式新键+新确认）
  assert.throws(() => createJob(jobsDir, plan, plan.id, 'idem-B', observed, 1_000_003),
    /conflict|冲突/i);
});

test('test_expired_or_unconfirmed_plan_rejected', () => {
  const dir = tmp('expire');
  const jobsDir = path.join(dir, 'jobs');
  const observed = OBSERVED(dir);
  const plan = createPlan(observed, 1_000_000);
  // TTL 过期（15 分钟窗）→ 拒绝
  assert.throws(() => createJob(jobsDir, plan, plan.id, 'idem-X', observed,
    plan.expiresAt + 1), /expir|过期/i);
  // 确认串不匹配 → 拒绝（确认绑定精确计划）
  assert.throws(() => createJob(jobsDir, plan, 'confirm-forged', 'idem-Y', observed,
    plan.expiresAt - 1000), /confirm|确认/i);
});

test('test_prefix_and_root_locks_exclusive_and_releasable', () => {
  const dir = tmp('lock');
  const observed = OBSERVED(dir);
  fs.mkdirSync(observed.prefix, { recursive: true });
  fs.mkdirSync(observed.root, { recursive: true });
  const l1 = acquireLocks(observed.prefix, observed.root, 'job-1');
  assert.ok(l1);
  // 持锁期间二次获取拒绝（前缀与根目录任一冲突即拒）
  assert.throws(() => acquireLocks(observed.prefix, observed.root, 'job-2'), /lock|锁/i);
  releaseLocks(l1);
  // 释放后可再取
  const l3 = acquireLocks(observed.prefix, observed.root, 'job-3');
  assert.ok(l3);
  releaseLocks(l3);
});

test('test_record_intent_durable_before_external_action', () => {
  const dir = tmp('intent');
  const jobsDir = path.join(dir, 'jobs');
  const observed = OBSERVED(dir);
  const plan = createPlan(observed, 1_000_000);
  const job = createJob(jobsDir, plan, plan.id, 'idem-I', observed, 1_000_001);
  recordIntent(jobsDir, job.jobId, { step: 'backup', detail: '复制数据根快照', at: 1_000_002 });
  const loaded = loadJob(jobsDir, job.jobId);
  assert.equal(loaded.steps.length, 1);
  assert.equal(loaded.steps[0].step, 'backup');
  // 意图记录独立于任务体（原子小文件）——崩溃后仍可读
  const intentFiles = fs.readdirSync(jobsDir).filter((f) => f.startsWith('intent-'));
  assert.ok(intentFiles.length >= 1);
});

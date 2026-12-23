'use strict';
// T-08 · U3——监督循环 runOnce：扫描在飞任务并接管续办（脱离发起端；
// Mac 评审放行前置）。锁冲突=他人驱动中→跳过不崩；终态幂等空转。
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash, randomUUID } = require('node:crypto');

const { runOnce } = require('./upgrade-supervise.cjs');
const { createJob } = require('./upgrade-jobs.cjs');
const { createPlan } = require('./upgrade-plan.cjs');

function tmp() { return fs.mkdtempSync(path.join(os.tmpdir(), 'af-super-')); }
function sha256(buf) { return createHash('sha256').update(buf).digest('hex'); }

function observed(dir) {
  return {
    sourceVersion: '0.1.51', targetVersion: '0.1.52',
    sourceSha256: sha256(Buffer.from('s')), targetSha256: sha256(Buffer.from('d')),
    platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: path.join(dir, 'root'),
    instance: { pid: process.pid, port: 9200, token: 'tok' },
  };
}

function seedJob(dir, state = 'prepared') {
  const plan = createPlan(observed(dir));
  const jobsDir = path.join(dir, 'upgrade-jobs');
  const job = createJob(jobsDir, plan, plan.id, `k-${randomUUID()}`, observed(dir));
  if (state !== 'prepared') {
    const { transition } = require('./upgrade-executor.cjs');
    transition(jobsDir, job.jobId, state, 'seed');
  }
  return { jobsDir, jobId: job.jobId };
}

test('runOnce——在飞任务接管续办：precheck 阻断即终态 failed_precheck', async () => {
  const dir = tmp();
  try {
    const { jobsDir, jobId } = seedJob(dir);
    const out = runOnce({ jobsDir });
    assert.deepEqual(out.adopted, [jobId]);
    assert.deepEqual(out.skipped, []);
    const { loadJob } = require('./upgrade-jobs.cjs');
    assert.equal(loadJob(jobsDir, jobId).state, 'failed_precheck');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('runOnce——终态任务不重入（幂等空转零接手）', async () => {
  const dir = tmp();
  try {
    const { jobsDir, jobId } = seedJob(dir, 'failed_precheck');
    const out = runOnce({ jobsDir });
    assert.deepEqual(out.adopted, []);
    const { loadJob } = require('./upgrade-jobs.cjs');
    assert.equal(loadJob(jobsDir, jobId).state, 'failed_precheck');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('runOnce——活锁（他人驱动中）跳过不崩；空目录零动作', async () => {
  const dir = tmp();
  try {
    const { jobsDir, jobId } = seedJob(dir);
    const { loadJob, acquireLocks } = require('./upgrade-jobs.cjs');
    const job = loadJob(jobsDir, jobId);
    fs.mkdirSync(job.prefix, { recursive: true });
    fs.mkdirSync(job.root, { recursive: true });
    const locks = acquireLocks(job.prefix, job.root, 'someone-else');
    const out = runOnce({ jobsDir });
    assert.deepEqual(out.adopted, []);
    assert.deepEqual(out.skipped, [jobId], '活主锁=跳过（监督服务不抢活）');
    require('./upgrade-jobs.cjs').releaseLocks(locks);
    // 空目录
    const empty = runOnce({ jobsDir: path.join(dir, 'nope') });
    assert.deepEqual(empty.adopted, []);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

'use strict';
// T-08 · U3 断线续查——任务注册表（计划持久化 + 任务快照投影）单测。
// 同源=任务目录（<root>/upgrade-jobs），CLI 与网关读面共用一份事实。
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash, randomUUID } = require('node:crypto');

const { savePlan, loadPlan, listJobs, jobSnapshot } = require('./upgrade-registry.cjs');
const { TRANSITIONS } = require('./upgrade-executor.cjs');

function tmpDir() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'af-registry-'));
}

function makePlan(now = Date.now()) {
  const facts = {
    sourceVersion: '0.1.51', targetVersion: '0.1.52',
    sourceSha256: 'a'.repeat(64), targetSha256: 'b'.repeat(64),
    platform: 'linux-x64', prefix: '/usr/local', root: '/home/x/.atlasfabric',
    instance: { pid: 4321, port: 9200, tokenDigest: createHash('sha256').update('t').digest('hex') },
  };
  const nonce = randomUUID();
  const expiresAt = now + 15 * 60 * 1000;
  return { id: createHash('sha256').update(JSON.stringify({ facts, nonce, expiresAt })).digest('hex'),
           nonce, expiresAt, facts };
}

function makeJob(jobId, overrides = {}) {
  return {
    jobId, idempotencyKey: `key-${jobId}`, planId: 'plan-' + jobId,
    planDigest: 'd'.repeat(64), state: 'prepared', steps: [], rollbackCount: 0,
    createdAt: 1000, source: { version: '0.1.51', sha256: 'a'.repeat(64) },
    target: { version: '0.1.52', sha256: 'b'.repeat(64) },
    platform: 'linux-x64', prefix: '/usr/local', root: '/home/x/.atlasfabric',
    instance: { pid: 4321, port: 9200 }, ...overrides,
  };
}

function writeJob(dir, job) {
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, `job-${job.jobId}.json`), JSON.stringify(job, null, 2));
}

test('savePlan/loadPlan——计划持久化往返，文件名含计划标识', () => {
  const dir = tmpDir();
  const plan = makePlan();
  savePlan(dir, plan);
  const file = path.join(dir, `plan-${plan.id}.json`);
  assert.equal(fs.existsSync(file), true, '计划文件应落在任务目录');
  const back = loadPlan(dir, plan.id);
  assert.equal(back.id, plan.id);
  assert.equal(back.facts.targetVersion, '0.1.52');
  assert.equal(back.facts.instance.token, undefined, '计划事实不含凭据明文');
});

test('loadPlan——未知计划与损坏文件返回 null，不抛出', () => {
  const dir = tmpDir();
  assert.equal(loadPlan(dir, 'nope'), null);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'plan-bad.json'), '{oops');
  assert.equal(loadPlan(dir, 'bad'), null);
});

test('jobSnapshot——只投影脱敏白名单字段（无幂等键/无 prefix/root/instance 路径）', () => {
  const snap = jobSnapshot(makeJob('abc123'));
  assert.equal(snap.jobId, 'abc123');
  assert.equal(snap.state, 'prepared');
  assert.equal(snap.terminal, false);
  assert.deepEqual(snap.nextLegal, TRANSITIONS.prepared);
  assert.equal(snap.updatedAt, 1000);
  assert.equal(snap.stepsTotal, 0);
  assert.equal(snap.idempotencyKey, undefined, '幂等键是客户端凭据形信息，不入快照');
  assert.equal(snap.planId, undefined);
  assert.equal(snap.planDigest, undefined);
  assert.equal(snap.prefix, undefined, '本机路径不入 HTTP 快照');
  assert.equal(snap.root, undefined);
  assert.equal(snap.instance, undefined);
  assert.deepEqual(snap.target, { version: '0.1.52', sha256: 'b'.repeat(64) });
  assert.deepEqual(snap.source, { version: '0.1.51' }, '源摘要不入快照（回退资格由状态表达）');
});

test('jobSnapshot——updatedAt 取最后一步时间，steps 截尾保留最近 5 条', () => {
  const steps = [];
  for (let i = 1; i <= 7; i++) steps.push({ seq: i, step: `s${i}`, detail: '', at: 1000 + i });
  const snap = jobSnapshot(makeJob('abc', { steps }));
  assert.equal(snap.updatedAt, 1007);
  assert.equal(snap.stepsTotal, 7);
  assert.equal(snap.steps.length, 5);
  assert.equal(snap.steps[0].step, 's3', '截尾后首条是倒数第 5 步');
  assert.equal(snap.steps[4].step, 's7');
});

test('jobSnapshot——终态判定与 TRANSITIONS 一致（succeeded/rolled_back 等为终态）', () => {
  for (const [state, next] of Object.entries(TRANSITIONS)) {
    const snap = jobSnapshot(makeJob('abc', { state }));
    assert.equal(snap.terminal, next.length === 0, `${state} 终态判定应与迁移表一致`);
  }
  const rr = jobSnapshot(makeJob('abc', { state: 'recovery_required' }));
  assert.equal(rr.terminal, true, 'recovery_required 是可交付终态');
});

test('listJobs——按 createdAt 倒序，损坏文件跳过，空目录返回 []', () => {
  const dir = tmpDir();
  assert.deepEqual(listJobs(dir), []);
  writeJob(dir, makeJob('old', { createdAt: 100 }));
  writeJob(dir, makeJob('new', { createdAt: 200 }));
  fs.writeFileSync(path.join(dir, 'job-corrupt.json'), '{broken');
  fs.writeFileSync(path.join(dir, 'intent-x-0001.json'), '{}');
  const jobs = listJobs(dir);
  assert.deepEqual(jobs.map((j) => j.jobId), ['new', 'old']);
});

test('listJobs——并发快照：包含 recovery_required 与在飞状态', () => {
  const dir = tmpDir();
  writeJob(dir, makeJob('rr', { state: 'recovery_required', createdAt: 300 }));
  writeJob(dir, makeJob('fly', { state: 'switching', createdAt: 400 }));
  const jobs = listJobs(dir);
  assert.deepEqual(jobs.map((j) => [j.jobId, j.state]),
    [['fly', 'switching'], ['rr', 'recovery_required']]);
});

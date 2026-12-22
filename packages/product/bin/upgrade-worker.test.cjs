'use strict';
// T-08 · U3——升级 worker 入口（真实 runner 接线）与锁死主接管。
// worker=监督/交接共用执行体：loadJob → makeHandlers(真实 npm runner +
// runtime marker) → acquireLocks(死主锁接管) → drive → 终态退出码。
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash } = require('node:crypto');

const { acquireLocks, createJob } = require('./upgrade-jobs.cjs');
const { makeWorkerHandlers } = require('./upgrade-worker.cjs');

function tmp() { return fs.mkdtempSync(path.join(os.tmpdir(), 'af-worker-')); }

function sha256(buf) { return createHash('sha256').update(buf).digest('hex'); }

const OBSERVED = (dir) => ({
  sourceVersion: '0.1.51', targetVersion: '0.1.52',
  sourceSha256: sha256(Buffer.from('src')), targetSha256: sha256(Buffer.from('dst')),
  platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: path.join(dir, 'root'),
  instance: { pid: process.pid, port: 9200, token: 'tok' },
});

function planFor(dir) {
  const { createPlan } = require('./upgrade-plan.cjs');
  return createPlan(OBSERVED(dir));
}

test('makeWorkerHandlers——真实 runner：npm 退出码 0 通过、非 0 报错', async () => {
  const dir = tmp();
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const job = createJob(jobsDir, plan, plan.id, 'k1', OBSERVED(dir));
    // 缓存材料就位（switch 前置存在性检查的目标包）
    const cacheDir = path.join(jobsDir, 'cache');
    fs.mkdirSync(cacheDir, { recursive: true });
    fs.writeFileSync(path.join(cacheDir, `atlaswork-atlasfabric-0.1.52-${plan.facts.targetSha256.slice(0, 12)}.tgz`), 'dst');
    const calls = [];
    const ok = makeWorkerHandlers({ jobsDir, job, npmRunner: (cmd, args) => { calls.push(args); return 0; } });
    assert.equal(ok.switch(), `installed:0.1.52`);
    assert.deepEqual(calls[0].slice(0, 4), ['install', '-g', '--prefix', job.prefix]);
    assert.match(calls[0][4], /atlaswork-atlasfabric-0\.1\.52/);
    const bad = makeWorkerHandlers({ jobsDir, job, npmRunner: () => 7 });
    assert.throws(() => bad.switch(), /npm install 退出码 7/u);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('makeWorkerHandlers——markerReader 读 runtime marker；缓存 tgzs 就位时 rehearse 通过', async () => {
  const dir = tmp();
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const job = createJob(jobsDir, plan, plan.id, 'k2', OBSERVED(dir));
    const cacheDir = path.join(jobsDir, 'cache');
    fs.mkdirSync(cacheDir, { recursive: true });
    fs.writeFileSync(path.join(cacheDir, `atlaswork-atlasfabric-0.1.51-${plan.facts.sourceSha256.slice(0, 12)}.tgz`), 'src');
    fs.writeFileSync(path.join(cacheDir, `atlaswork-atlasfabric-0.1.52-${plan.facts.targetSha256.slice(0, 12)}.tgz`), 'dst');
    const h = makeWorkerHandlers({ jobsDir, job, npmRunner: () => 0, markerReader: () => '0.1.52' });
    assert.equal(h.rehearse(), 'rehearsed-ok');
    assert.equal(h.verify(), 'marker=0.1.52');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('acquireLocks——死主锁接管（pid 不活则摘除重取），活主锁拒绝', async () => {
  const dir = tmp();
  try {
    const prefix = path.join(dir, 'prefix');
    const root = path.join(dir, 'root');
    fs.mkdirSync(prefix, { recursive: true });
    fs.writeFileSync(path.join(prefix, '.upgrade-prefix.lock'),
      JSON.stringify({ owner: 'dead', pid: 2147483000, at: 1 }));
    const locks = acquireLocks(prefix, root, 'me', { stealDead: true });
    assert.equal(locks.files.length, 2);
    acquireLocks(prefix, root, 'me2', { stealDead: true }); // 再取应拒绝（活锁=本进程）
    assert.fail('活主锁应拒绝');
  } catch (e) {
    assert.match(e.message, /锁冲突（lock held）/u);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('acquireLocks——缺省不接管（U2 语义不变）', async () => {
  const dir = tmp();
  try {
    const prefix = path.join(dir, 'prefix');
    const root = path.join(dir, 'root');
    fs.mkdirSync(prefix, { recursive: true });
    fs.writeFileSync(path.join(prefix, '.upgrade-prefix.lock'),
      JSON.stringify({ owner: 'dead', pid: 2147483000, at: 1 }));
    assert.throws(() => acquireLocks(prefix, root, 'me'), /锁冲突（lock held）/u);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

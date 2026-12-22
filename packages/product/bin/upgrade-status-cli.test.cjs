'use strict';
// T-08 · U3 断线续查——CLI 同源查询：`atlasfabric upgrade status` 直接读
// 任务目录（<root>/upgrade-jobs），不经网关（离线可查=断线续查的本地指引）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

function runCli(args) {
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [CLI, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { err += d; });
    p.on('close', (code) => resolve({ status: code, stdout: out, stderr: err }));
  });
}

function makeRoot() {
  return fs.mkdtempSync(path.join(os.tmpdir(), 'af-upstatus-'));
}

function writeJob(root, job) {
  const dir = path.join(root, 'upgrade-jobs');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, `job-${job.jobId}.json`), JSON.stringify(job));
}

function makeJob(jobId, overrides = {}) {
  return {
    jobId, idempotencyKey: `k-${jobId}`, planId: 'p-' + jobId, planDigest: 'd'.repeat(64),
    state: 'prepared', steps: [{ seq: 1, step: 'rehearsed', detail: '', at: 1500 }],
    rollbackCount: 0, createdAt: 1000,
    source: { version: '0.1.51', sha256: 'a'.repeat(64) },
    target: { version: '0.1.52', sha256: 'b'.repeat(64) },
    platform: 'linux-x64', prefix: '/usr/local', root: '/tmp/af-jobroot', instance: { pid: 1, port: 9200 },
    ...overrides,
  };
}

test('upgrade status --latest——读任务目录最新任务，输出脱敏快照', async () => {
  const root = makeRoot();
  try {
    writeJob(root, makeJob('old1', { createdAt: 100 }));
    writeJob(root, makeJob('new2', { createdAt: 200, state: 'succeeded' }));
    const r = await runCli(['upgrade', 'status', '--latest', '--root', root]);
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    const snap = JSON.parse(r.stdout);
    assert.equal(snap.jobId, 'new2');
    assert.equal(snap.state, 'succeeded');
    assert.equal(snap.terminal, true);
    assert.equal(snap.idempotencyKey, undefined, '幂等键不入 CLI 快照');
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test('upgrade status --job <id>——按 ID 精确查询', async () => {
  const root = makeRoot();
  try {
    writeJob(root, makeJob('abc'));
    const r = await runCli(['upgrade', 'status', '--job', 'abc', '--root', root]);
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    assert.equal(JSON.parse(r.stdout).jobId, 'abc');
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test('upgrade status——零任务退出 1 并给可执行指引（任务目录+check 提示）', async () => {
  const root = makeRoot();
  try {
    const r = await runCli(['upgrade', 'status', '--latest', '--root', root]);
    assert.equal(r.status, 1);
    assert.match(r.stderr, /upgrade-jobs/);
    assert.match(r.stderr, /upgrade check|doctor/u);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

test('upgrade status --job 未知 ID——退出 1 并指明任务未知', async () => {
  const root = makeRoot();
  try {
    const r = await runCli(['upgrade', 'status', '--job', 'zzz', '--root', root]);
    assert.equal(r.status, 1);
    assert.match(r.stderr, /zzz/);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});

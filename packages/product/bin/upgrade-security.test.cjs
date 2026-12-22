'use strict';
// 安全复审修正回归（U3 T-08 追加强化）：
// ①备份有界面（受管成员镜像，无自包含递归/无备份套备份）
// ②请求库三态（absent/unreadable/版本），不可读 fail-closed
// ③目录量测超深 fail-closed
// ④注册表互斥（同计划不同键并发恰一份在册任务）
// ⑤实例归属双源核验（launcher.json × gateway.lock × 活进程）
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFile } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash, randomUUID } = require('node:crypto');

const { makeHandlers } = require('./upgrade-handlers.cjs');
const { createJob, loadJob } = require('./upgrade-jobs.cjs');
const { createPlan } = require('./upgrade-plan.cjs');
const { dbUserVersion, MANAGED_STORES } = require('./upgrade-registry.cjs');
const { gatherPrecheckCtx } = require('./upgrade-worker.cjs');

const PKG = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));
const CHECKOUT_VERSION = PKG.version; // 随 checkout 派生（bump 免疫）
const TARGET_VERSION = `0.1.${Number(PKG.version.split('.')[2]) + 1}`;


function tmp() { return fs.mkdtempSync(path.join(os.tmpdir(), 'af-sec-')); }
function sha256(buf) { return createHash('sha256').update(buf).digest('hex'); }

function observed(dir) {
  return {
    sourceVersion: CHECKOUT_VERSION, targetVersion: TARGET_VERSION,
    sourceSha256: sha256(Buffer.from('s')), targetSha256: sha256(Buffer.from('d')),
    platform: 'linux-x64', prefix: path.join(dir, 'prefix'), root: dir,
    instance: { pid: process.pid, port: 9200, token: 'tok' },
  };
}

function planFor(dir) { return createPlan(observed(dir)); }

test('①备份有界面：jobsDir 在 root 内时备份恰含受管成员，无备份套备份/无缓存卷入', () => {
  const dir = tmp(); // root=dir 本体；jobsDir=dir/upgrade-jobs（默认布局=在 root 内）
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const job = createJob(jobsDir, plan, plan.id, `k-${randomUUID()}`, observed(dir));
    fs.mkdirSync(path.join(dir, 'data'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'config'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'data', 'requests.db'), 'sqlite-body');
    fs.writeFileSync(path.join(dir, 'data', 'requests.db-wal'), 'wal-frames');
    fs.writeFileSync(path.join(dir, 'config', 'profiles.json'), '{"schema_version":1}');
    fs.mkdirSync(path.join(dir, 'secrets', 'upstreams'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'secrets', 'upstreams', 'u1'), 'secret');
    fs.mkdirSync(path.join(dir, 'secrets', 'oauth'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'secrets', 'oauth', 'refresh'), 'oauth-not-in-backup');
    // 预置一代旧备份 + 缓存材料：若备份递归自包含，这些会被卷入新代
    const prev = path.join(dir, 'data', 'backups', 'pre-upgrade-PREV');
    fs.mkdirSync(prev, { recursive: true });
    fs.writeFileSync(path.join(prev, 'x'), 'old');
    fs.mkdirSync(path.join(jobsDir, 'cache'), { recursive: true });
    fs.writeFileSync(path.join(jobsDir, 'cache', 'big.tgz'), 'x'.repeat(1024));

    const h = makeHandlers({ jobsDir, job, markerReader: () => job.target.version });
    const ref = h.backup();
    assert.ok(ref.dir.startsWith(path.join(dir, 'data', 'backups', 'pre-upgrade-')));
    // 受管成员恰好在场
    assert.equal(fs.readFileSync(path.join(ref.dir, 'data', 'requests.db'), 'utf8'), 'sqlite-body');
    assert.equal(fs.existsSync(path.join(ref.dir, 'data', 'requests.db-wal')), true);
    assert.equal(fs.readFileSync(path.join(ref.dir, 'config', 'profiles.json'), 'utf8'), '{"schema_version":1}');
    assert.equal(fs.readFileSync(path.join(ref.dir, 'secrets', 'upstreams', 'u1'), 'utf8'), 'secret');
    assert.equal(fs.existsSync(path.join(ref.dir, 'secrets', 'oauth')), false, 'oauth 域不入备份');
    assert.equal(fs.existsSync(path.join(ref.dir, 'data', 'backups')), false, '旧备份代不卷入');
    assert.equal(fs.existsSync(path.join(ref.dir, 'upgrade-jobs')), false, '任务目录/缓存不卷入');
    // manifest 对账单与 restore_data_root 同形
    const manifest = JSON.parse(fs.readFileSync(path.join(ref.dir, 'manifest.json'), 'utf8'));
    assert.equal(manifest.members['data/requests.db'], true);
    assert.equal(manifest.members['data/requests.db-wal'], true);
    assert.equal(manifest.members['config/profiles.json'], true);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('①b 受管成员表与 gateway upgrade.py 机械同步', () => {
  const py = fs.readFileSync(path.join(__dirname, '..', 'gateway', 'atlasfabric_gateway', 'upgrade.py'), 'utf8');
  const block = py.slice(py.indexOf('MANAGED_STORES = ('), py.indexOf(')', py.indexOf('MANAGED_STORES = (')));
  const pyMembers = [...block.matchAll(/"([^"]+)"/g)].map((m) => m[1]);
  assert.deepEqual(MANAGED_STORES, pyMembers, 'Node 受管成员表必须与 Python 同表');
});

test('②请求库三态：absent 不阻断、unreadable 阻断、v6 阻断、v7 通过、v8 不阻断', () => {
  const dir = tmp();
  try {
    const db = path.join(dir, 'data', 'requests.db');
    fs.mkdirSync(path.join(dir, 'data'), { recursive: true });
    assert.equal(dbUserVersion(db), 'absent');
    const header = Buffer.alloc(64);
    header.write('SQLite format 3\x00', 0, 'binary');
    const ver = (n) => { const b = Buffer.from(header); b.writeUInt32BE(n, 60); return b; };
    fs.writeFileSync(db, ver(7));
    assert.equal(dbUserVersion(db), 7);
    fs.writeFileSync(db, ver(6));
    assert.equal(dbUserVersion(db), 6);
    fs.writeFileSync(db, ver(8));
    assert.equal(dbUserVersion(db), 8);
    fs.writeFileSync(db, Buffer.alloc(30)); // 截断头
    assert.equal(dbUserVersion(db), 'unreadable');
    fs.writeFileSync(db, ver(7));
    fs.chmodSync(db, 0o000); // EACCES（root 进程仍可读时退化为普通三态判定）
    const state = dbUserVersion(db);
    assert.ok(state === 'unreadable' || state === 7, `EACCES 环境差异容忍：${state}`);
    fs.chmodSync(db, 0o644);
    // 聚合到 precheck ctx：unreadable → schemaUnreadable 阻断
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const job = createJob(jobsDir, plan, plan.id, `k-${randomUUID()}`, observed(dir));
    const ctx = gatherPrecheckCtx({ job, jobsDir });
    fs.writeFileSync(db, Buffer.alloc(30));
    const ctxBad = gatherPrecheckCtx({ job, jobsDir });
    assert.equal(ctxBad.schemaUnreadable, true);
    fs.writeFileSync(db, ver(7));
    const ctxOk = gatherPrecheckCtx({ job, jobsDir });
    assert.equal(ctxOk.schemaUnreadable, false);
    assert.equal(ctxOk.crossStoreMigration, false);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('③目录量测超深 fail-closed：precheck 按磁盘 unknown 阻断而非少计放行', () => {
  const dir = tmp();
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const job = createJob(jobsDir, plan, plan.id, `k-${randomUUID()}`, observed(dir));
    let deep = path.join(dir, 'data');
    fs.mkdirSync(deep, { recursive: true });
    for (let i = 0; i < 12; i++) { deep = path.join(deep, 'n'); fs.mkdirSync(deep); }
    fs.writeFileSync(path.join(deep, 'f'), 'x'.repeat(1 << 20));
    const ctx = gatherPrecheckCtx({ job, jobsDir });
    // 超深=量测失败 → diskFreeBytes 置空 → precheck 阻断（不得因少计而放行）
    assert.equal(ctx.diskFreeBytes, null);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

function spawnNode(code) {
  return new Promise((resolve) => {
    execFile(process.execPath, ['-e', code], { timeout: 30000 }, (err, stdout, stderr) => {
      resolve({ err, stdout, stderr });
    });
  });
}

test('④注册表互斥：并发双进程同计划不同键——恰一份在册任务', async () => {
  const dir = tmp();
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    const obs = JSON.stringify(observed(dir));
    const planPath = path.join(dir, 'plan.json');
    fs.writeFileSync(planPath, JSON.stringify(plan));
    const code = (key) => `
      const { createJob } = require('${__dirname}/upgrade-jobs.cjs');
      const plan = require('${planPath}');
      try {
        const job = createJob('${jobsDir}', plan, plan.id, '${key}', ${obs});
        process.stdout.write('ok:' + job.jobId);
      } catch (e) { process.stdout.write('err:' + e.message); }
    `;
    const [a, b] = await Promise.all([spawnNode(code('ka')), spawnNode(code('kb'))]);
    const outs = [a.stdout, b.stdout].sort();
    assert.equal(outs[0].startsWith('err:'), true, `一方必须冲突：${outs[0]}`);
    assert.match(outs[0], /冲突（conflict）/u);
    assert.equal(outs[1].startsWith('ok:'), true, `另一方在册：${outs[1]}`);
    const jobs = fs.readdirSync(jobsDir).filter((f) => f.startsWith('job-'));
    assert.equal(jobs.length, 1, '同计划恰一份在册任务');
    assert.equal(fs.existsSync(path.join(jobsDir, '.upgrade-registry.lock')), false, '锁不残留');
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('④b 注册表锁：活主锁拒绝、死主锁接管、createJob 后不残留', () => {
  const dir = tmp();
  try {
    const plan = planFor(dir);
    const jobsDir = path.join(dir, 'upgrade-jobs');
    fs.mkdirSync(jobsDir, { recursive: true });
    const lockFile = path.join(jobsDir, '.upgrade-registry.lock');
    fs.writeFileSync(lockFile, JSON.stringify({ pid: 2147483000, at: 1 })); // 死主
    const job = createJob(jobsDir, plan, plan.id, `k-${randomUUID()}`, observed(dir));
    assert.equal(loadJob(jobsDir, job.jobId).jobId, job.jobId, '死主锁被接管，任务在册');
    fs.writeFileSync(lockFile, JSON.stringify({ pid: process.pid, at: 1 })); // 活主
    assert.throws(() => createJob(jobsDir, plan, plan.id, `k2-${randomUUID()}`, observed(dir)),
      /注册表忙（registry busy）/u);
    fs.unlinkSync(lockFile);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

test('⑤实例归属双源核验：锁不一致或进程不在即拒', async () => {
  const dir = tmp();
  try {
    const tgz = path.join(dir, 'dst.tgz');
    fs.writeFileSync(tgz, 'dst');
    fs.writeFileSync(path.join(dir, 'launcher.json'),
      JSON.stringify({ pid: process.pid, port: 9200, token: 'tok' }));
    const CLI = path.join(__dirname, 'atlasfabric.cjs');
    const run = (extra = []) => new Promise((resolve) => {
      const { spawn } = require('node:child_process');
      const p = spawn(process.execPath, [CLI, 'upgrade', 'plan', '--root', dir,
        '--target-version', TARGET_VERSION, '--source-tgz', tgz, '--target-tgz', tgz, ...extra],
        { stdio: ['ignore', 'pipe', 'pipe'] });
      let out = '', err = '';
      p.stdout.on('data', (d) => { out += d; });
      p.stderr.on('data', (d) => { err += d; });
      p.on('close', (code) => resolve({ code, err }));
    });
    // 无 gateway.lock → 拒
    let r = await run();
    assert.equal(r.code, 4);
    assert.match(r.err, /不一致或进程不在/u);
    // gateway.lock token 不一致 → 拒
    fs.writeFileSync(path.join(dir, 'gateway.lock'),
      JSON.stringify({ pid: process.pid, port: 9200, token: 'other' }));
    r = await run();
    assert.equal(r.code, 4);
    // 双源一致 + 活进程 → 过（缓存目录可写、evidence 通过）
    fs.writeFileSync(path.join(dir, 'gateway.lock'),
      JSON.stringify({ pid: process.pid, port: 9200, token: 'tok' }));
    r = await run(['--prefix', path.join(dir, 'prefix')]);
    assert.equal(r.code, 0, `stderr=${r.err}`);
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }
});

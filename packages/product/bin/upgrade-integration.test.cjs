'use strict';
// U2 集成收口（T-07 + AC-03/05/07）：drive×makeHandlers 全链注入矩阵——
// AC-07 三例（新进程启动失败/错误页脚/旧包回装失败）经真实 handler 走完整链；
// AC-03 五例 precheck 注入；AC-05 重放（任务日志重放=resumeJob+intent 台账）。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { createPlan } = require('./upgrade-plan.cjs');
const { createJob, loadJob, acquireLocks } = require('./upgrade-jobs.cjs');
const { precheck } = require('./upgrade-executor.cjs');
const { makeHandlers } = require('./upgrade-handlers.cjs');
const { drive } = require('./upgrade-drive.cjs');

function fixture(t, opts = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `af-u2int-${t}-`));
  const root = path.join(dir, 'root'); const prefix = path.join(dir, 'prefix');
  fs.mkdirSync(path.join(root, 'config'), { recursive: true });
  fs.mkdirSync(path.join(root, 'data'), { recursive: true });
  fs.writeFileSync(path.join(root, 'config', 'profiles.json'), '{"schema_version":1}');
  fs.writeFileSync(path.join(root, 'data', 'requests.db'), '');
  const cacheDir = path.join(dir, 'cache');
  let sourceSha256 = 'a'.repeat(64);
  let targetSha256 = 'b'.repeat(64);
  if (opts.cache !== false) {
    fs.mkdirSync(cacheDir, { recursive: true });
    const pkgNew = 'pkg-new-content-' + t;
    const pkgOld = 'pkg-old-content-' + t;
    const crypto = require('node:crypto');
    sourceSha256 = crypto.createHash('sha256').update(pkgOld).digest('hex');
    targetSha256 = crypto.createHash('sha256').update(pkgNew).digest('hex');
    fs.writeFileSync(path.join(cacheDir,
      `atlaswork-atlasfabric-0.1.50-${targetSha256.slice(0, 12)}.tgz`), pkgNew);
    fs.writeFileSync(path.join(cacheDir,
      `atlaswork-atlasfabric-0.1.49-${sourceSha256.slice(0, 12)}.tgz`), pkgOld);
  }
  const jobsDir = path.join(dir, 'jobs');
  const observed = {
    sourceVersion: '0.1.49', targetVersion: '0.1.50',
    sourceSha256, targetSha256,
    platform: 'linux-x64', prefix, root,
    instance: { pid: 1234, port: 9200, token: 'tok-' + t },
  };
  const plan = createPlan(observed, 1_000_000);
  const job = createJob(jobsDir, plan, plan.id, 'idem-' + t, observed, 1_000_001);
  return { dir, jobsDir, job, observed, cacheDir, root, prefix };
}

function handlersFor(f, overrides = {}, markerSeq = null) {
  let marker = f.observed.targetVersion;
  const base = makeHandlers({
    jobsDir: f.jobsDir, job: loadJob(f.jobsDir, f.job.jobId), cacheDir: f.cacheDir,
    runner: () => 0,
    markerReader: () => {
      if (markerSeq) { const v = markerSeq.shift() ?? marker; return v; }
      return marker;
    },
  });
  return { ...base, ...overrides };
}

test('AC-07 例①：新进程启动失败（switch 抛错）→ 回退到旧版', () => {
  const f = fixture('ac07a');
  const h = handlersFor(f, { switch: () => { throw new Error('新进程启动失败'); } });
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'rolled_back');
  assert.equal(job.rollbackCount, 1);
  assert.equal(fs.existsSync(path.join(f.root, '.upgrade-maintenance')), false);
});

test('AC-07 例②：错误页脚（verify 失败）→ 回退到旧版', () => {
  const f = fixture('ac07b');
  const h = handlersFor(f, { verify: () => { throw new Error('页脚校验失败'); } });
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'rolled_back');
});

test('AC-07 例③：旧包回装失败 → 仅回退一次并标记救援', () => {
  const f = fixture('ac07c');
  const h = handlersFor(f, { verify: () => { throw new Error('x'); },
    rollback: () => { throw new Error('旧包回装失败'); } });
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'recovery_required');
  assert.equal(job.rollbackCount, 1); // 仅一次回退尝试
  // 任务日志重放：resumeJob 只读核对终态与救援指引素材
  const r = require('./upgrade-executor.cjs').resumeJob(f.jobsDir, f.job.jobId);
  assert.equal(r.terminal, true);
  assert.equal(r.job.state, 'recovery_required');
});

test('AC-05：发起端死亡→重 drive 续办至成功（零重放）', () => {
  const f = fixture('ac05');
  const calls = {};
  const mk = () => handlersFor(f, {});
  const wrap = (h) => {
    const out = {};
    for (const k of Object.keys(h)) {
      out[k] = (...a) => { calls[k] = (calls[k] ?? 0) + 1; return h[k](...a); };
    }
    return out;
  };
  const first = wrap(mk());
  first.finalize = () => { throw Object.assign(new Error('发起端死亡'), { fatal: true }); };
  // finalize 前的所有步已完成；fatal 冒泡停在 committed
  assert.throws(() => drive(f.jobsDir, f.job.jobId, first), /发起端死亡/);
  const mid = require('./upgrade-executor.cjs').resumeJob(f.jobsDir, f.job.jobId);
  assert.equal(mid.job.state, 'committed');
  // 重 drive（监督拉起）：仅 finalize 补跑，历史零重放
  const job = drive(f.jobsDir, f.job.jobId, wrap(mk()));
  assert.equal(job.state, 'succeeded');
  assert.ok(calls.rehearse === 1 && calls.drain === 1 && calls.backup === 1 && calls.switch === 1 && calls.verify === 1);
});

test('AC-03：五例预检注入——每例具体原因且零状态变更', () => {
  const f = fixture('ac03', { cache: false });
  const before = JSON.stringify(loadJob(f.jobsDir, f.job.jobId));
  // 逐例：未知管理器/空间不足/旧包缺失/兼容证据缺失/跨库迁移
  assert.deepEqual(precheck(f.job, null).length, 4); // null ctx：跨库迁移项不触发
  const b1 = precheck(f.job, { managerAlive: false, diskFreeBytes: 1e9, requiredBytes: 1e8, oldPackageCached: true, compatEvidence: true });
  assert.ok(b1[0].includes('管理器'));
  const b2 = precheck(f.job, { managerAlive: true, diskFreeBytes: 100, requiredBytes: 1e8, oldPackageCached: true, compatEvidence: true });
  assert.ok(b2[0].includes('磁盘空间不足'));
  const b3 = precheck(f.job, { managerAlive: true, diskFreeBytes: 1e9, requiredBytes: 1e8, oldPackageCached: false, compatEvidence: true });
  assert.ok(b3[0].includes('旧包'));
  const b4 = precheck(f.job, { managerAlive: true, diskFreeBytes: 1e9, requiredBytes: 1e8, oldPackageCached: true, compatEvidence: false });
  assert.ok(b4[0].includes('兼容证据'));
  const b5 = precheck(f.job, { managerAlive: true, diskFreeBytes: 1e9, requiredBytes: 1e8, oldPackageCached: true, compatEvidence: true, crossStoreMigration: true });
  assert.ok(b5[0].includes('跨库迁移'));
  // 全绿 ctx → 零阻断
  assert.deepEqual(precheck(f.job, { managerAlive: true, diskFreeBytes: 1e9, requiredBytes: 1e8, oldPackageCached: true, compatEvidence: true }), []);
  // 预检零副作用：任务体逐字节不变（旧 PID 继续服务）
  assert.equal(JSON.stringify(loadJob(f.jobsDir, f.job.jobId)), before);
});

test('双锁贯穿：执行期持锁、终态后释放（互斥面集成）', () => {
  const f = fixture('locks');
  const locks = acquireLocks(f.observed.prefix, f.observed.root, f.job.jobId);
  const h = handlersFor(f, {});
  // 持锁期间 drive 照常推进（同一 job 持有者）；终态后释放
  const job = drive(f.jobsDir, f.job.jobId, h);
  assert.equal(job.state, 'succeeded');
  require('./upgrade-jobs.cjs').releaseLocks(locks);
  const other = acquireLocks(f.observed.prefix, f.observed.root, 'other'); // 释放后可再取
  require('./upgrade-jobs.cjs').releaseLocks(other);
});

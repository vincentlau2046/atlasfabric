'use strict';
// T-08 · U3——CLI 计划与申请入口：
//   upgrade plan   —— 事实收集→计划绑定→缓存材料就位→输出 plan_id/确认串
//   upgrade apply  —— 计划+确认+幂等键→任务在册→前台驱动或 --handoff 交接
// D1 纪律：确认串=计划标识重放（digest 绑定精确目标与摘要）；observed 实时
// 重采——漂移即拒。HTTP 写口拒绝任意路径：材料路径只来自 CLI 本地参数。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { createHash } = require('node:crypto');

const CLI = path.join(__dirname, 'atlasfabric.cjs');
const PKG = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));
const CHECKOUT_VERSION = PKG.version; // 随 checkout 派生（bump 免疫）
const TARGET_VERSION = `0.1.${Number(PKG.version.split('.')[2]) + 1}`;


function runCli(args) {
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [CLI, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { err += d; });
    p.on('close', (code) => resolve({ status: code, stdout: out, stderr: err }));
  });
}

function sha256(buf) { return createHash('sha256').update(buf).digest('hex'); }

function makeFixture() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-plan-'));
  const srcTgz = path.join(root, 'src.tgz');
  const dstTgz = path.join(root, 'dst.tgz');
  fs.writeFileSync(srcTgz, 'source-payload');
  fs.writeFileSync(dstTgz, 'target-payload');
  // launcher.json + gateway.lock：运行实例归属双源核验（evidence 要求）
  fs.writeFileSync(path.join(root, 'launcher.json'),
    JSON.stringify({ pid: process.pid, port: 9200, token: 'synthetic-token' }));
  fs.writeFileSync(path.join(root, 'gateway.lock'),
    JSON.stringify({ pid: process.pid, port: 9200, token: 'synthetic-token' }));
  return { root, srcTgz, dstTgz };
}

test('upgrade plan——输出计划面并落缓存材料（命名按版本+摘要切片）', async () => {
  const f = makeFixture();
  try {
    const r = await runCli(['upgrade', 'plan', '--root', f.root, '--target-version', TARGET_VERSION,
      '--source-tgz', f.srcTgz, '--target-tgz', f.dstTgz, '--prefix', '/tmp/af-plan-prefix']);
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    const plan = JSON.parse(r.stdout);
    assert.match(plan.plan_id, /^[0-9a-f]{64}$/);
    assert.equal(plan.confirmation, plan.plan_id, '确认串=计划标识（D1 重放绑定）');
    assert.equal(plan.target.version, TARGET_VERSION);
    assert.equal(plan.target.sha256, sha256(Buffer.from('target-payload')));
    assert.equal(plan.source.sha256, sha256(Buffer.from('source-payload')));
    assert.ok(plan.expires_at > Date.now());
    assert.equal(JSON.stringify(plan).includes('synthetic-token'), false, '凭据明文不入计划面输出');
    // 缓存材料就位（rehearse 依赖的命名约定——目标版本随 checkout 派生）
    const cache = path.join(f.root, 'upgrade-jobs', 'cache');
    assert.ok(fs.existsSync(path.join(cache,
      `atlaswork-atlasfabric-${plan.target.version}-${plan.target.sha256.slice(0, 12)}.tgz`)));
    // 计划持久化在任务目录
    assert.ok(fs.existsSync(path.join(f.root, 'upgrade-jobs', `plan-${plan.plan_id}.json`)));
  } finally { fs.rmSync(f.root, { recursive: true, force: true }); }
});

test('upgrade apply——确认通过即任务在册并推进到 failed_precheck（缺 manager 证据）', async () => {
  const f = makeFixture();
  try {
    const p = await runCli(['upgrade', 'plan', '--root', f.root, '--target-version', TARGET_VERSION,
      '--source-tgz', f.srcTgz, '--target-tgz', f.dstTgz, '--prefix', '/tmp/af-plan-prefix']);
    const plan = JSON.parse(p.stdout);
    const r = await runCli(['upgrade', 'apply', '--root', f.root, '--plan', plan.plan_id,
      '--confirm', plan.confirmation, '--idempotency-key', 'k1', '--prefix', '/tmp/af-plan-prefix']);
    assert.equal(r.status, 3, `stdout=${r.stdout} stderr=${r.stderr}`); // failed_precheck=3
    const snap = JSON.parse(r.stdout);
    assert.equal(snap.state, 'failed_precheck');
    assert.equal(snap.terminal, true);
    const detail = snap.steps.map((s) => s.detail).join(';');
    assert.match(detail, /^precheck:/u);
    assert.match(detail, /兼容证据缺失/u, 'compat 证据缺省必阻断（版本号不单独证明兼容）');
  } finally { fs.rmSync(f.root, { recursive: true, force: true }); }
});

test('upgrade apply——确认串错即拒（D1），任务不在册', async () => {
  const f = makeFixture();
  try {
    const p = await runCli(['upgrade', 'plan', '--root', f.root, '--target-version', TARGET_VERSION,
      '--source-tgz', f.srcTgz, '--target-tgz', f.dstTgz, '--prefix', '/tmp/af-plan-prefix']);
    const plan = JSON.parse(p.stdout);
    const r = await runCli(['upgrade', 'apply', '--root', f.root, '--plan', plan.plan_id,
      '--confirm', 'f'.repeat(64), '--idempotency-key', 'k2', '--prefix', '/tmp/af-plan-prefix']);
    assert.equal(r.status, 4);
    assert.match(r.stderr, /确认串与计划不匹配（confirmation）/u);
    assert.equal(fs.readdirSync(path.join(f.root, 'upgrade-jobs'))
      .filter((n) => n.startsWith('job-')).length, 0);
  } finally { fs.rmSync(f.root, { recursive: true, force: true }); }
});

test('upgrade apply——未知计划即拒', async () => {
  const f = makeFixture();
  try {
    const r = await runCli(['upgrade', 'apply', '--root', f.root, '--plan', 'a'.repeat(64),
      '--confirm', 'b'.repeat(64), '--idempotency-key', 'k3']);
    assert.equal(r.status, 4);
    assert.match(r.stderr, /计划未知或已过期/u);
  } finally { fs.rmSync(f.root, { recursive: true, force: true }); }
});

test('upgrade apply --handoff——同步在册并输出 job_id，worker 交接退出', async () => {
  const f = makeFixture();
  try {
    const p = await runCli(['upgrade', 'plan', '--root', f.root, '--target-version', TARGET_VERSION,
      '--source-tgz', f.srcTgz, '--target-tgz', f.dstTgz, '--prefix', '/tmp/af-plan-prefix']);
    const plan = JSON.parse(p.stdout);
    const r = await runCli(['upgrade', 'apply', '--root', f.root, '--plan', plan.plan_id,
      '--confirm', plan.confirmation, '--idempotency-key', 'k4', '--handoff',
      '--prefix', '/tmp/af-plan-prefix']);
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    const { job_id } = JSON.parse(r.stdout);
    assert.match(job_id, /^[0-9a-f]{16}$/);
    // 任务在册且仍处 prepared（worker 接管前的合法间隙态）
    const jobFile = path.join(f.root, 'upgrade-jobs', `job-${job_id}.json`);
    assert.ok(fs.existsSync(jobFile));
  } finally {
    // 交接 worker 可能仍在跑（precheck 失败很快退）；清理容忍
    fs.rmSync(f.root, { recursive: true, force: true });
  }
});

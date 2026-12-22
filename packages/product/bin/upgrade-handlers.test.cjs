'use strict';
// T-06 RED（U2 · FR-06 切换与备份）：真实 handler 库（注入 runner/fs 可测）——
// ①drain：维护标志原子落盘（root/.upgrade-maintenance）；
// ②backup：整代备份复制 config+data 到备份目录、记录备份引用、WAL 边文件处理；
// ③switch：经注入 runner 执行 npm install 目标 tgz 到 prefix（参数含精确 tgz 路径）；
// ④verify：runtime marker==目标版本才放行；
// ⑤finalize：清维护标志；⑥rollback：回装旧包（缓存 tgz）+复验 marker==source。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { makeHandlers } = require('./upgrade-handlers.cjs');

function fixture(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), `af-u2h-${t}-`));
  const root = path.join(dir, 'root');
  const prefix = path.join(dir, 'prefix');
  fs.mkdirSync(path.join(root, 'config'), { recursive: true });
  fs.mkdirSync(path.join(root, 'data'), { recursive: true });
  fs.writeFileSync(path.join(root, 'config', 'profiles.json'), '{"schema_version":1}');
  fs.writeFileSync(path.join(root, 'data', 'requests.db'), '');
  return { dir, root, prefix, jobsDir: path.join(dir, 'jobs') };
}

const JOB = (t, f) => ({
  jobId: 'j-' + t, planId: 'p', state: 'prepared', steps: [], rollbackCount: 0,
  source: { version: '0.1.49', sha256: 'a'.repeat(64) },
  target: { version: '0.1.50', sha256: 'b'.repeat(64) },
  prefix: f.prefix, root: f.root, platform: 'linux-x64', instance: { pid: 1, port: 9200 },
});

test('test_drain_sets_maintenance_flag_atomically', () => {
  const f = fixture('drain');
  const h = makeHandlers({ jobsDir: f.jobsDir, job: JOB('drain', f), runner: () => 0 });
  h.drain();
  assert.ok(fs.existsSync(path.join(f.root, '.upgrade-maintenance')), '维护标志缺失');
});

test('test_backup_copies_config_and_records_reference', () => {
  const f = fixture('backup');
  const h = makeHandlers({ jobsDir: f.jobsDir, job: JOB('backup', f), runner: () => 0 });
  const ref = h.backup();
  assert.ok(ref.dir && fs.existsSync(path.join(ref.dir, 'config', 'profiles.json')),
    '备份须含 config 内容');
  assert.ok(ref.createdAt > 0);
  // 备份引用独立落盘（崩溃后可枚举）
  const refs = fs.readdirSync(f.jobsDir).filter((x) => x.startsWith('backup-') && x.endsWith('.ref.json'));
  assert.equal(refs.length, 1);
});

test('test_switch_invokes_runner_with_target_tgz_and_verify_checks_marker', () => {
  const f = fixture('switch');
  const calls = [];
  const cacheDir = path.join(f.dir, 'cache');
  fs.mkdirSync(cacheDir, { recursive: true });
  fs.writeFileSync(path.join(cacheDir, 'atlaswork-atlasfabric-0.1.50-bbbbbbbbbbbb.tgz'), 'pkg');
  const h = makeHandlers({
    jobsDir: f.jobsDir, job: JOB('switch', f), cacheDir,
    runner: (cmd, args) => { calls.push([cmd, ...args]); return 0; },
    markerReader: () => '0.1.50', // 安装后 marker==目标
  });
  h.switch();
  assert.ok(calls.some((c) => c[0] === 'npm' && c.includes('install')
    && c.some((a) => String(a).includes('0.1.50-') && String(a).endsWith('.tgz'))), 'npm install 须指向目标 tgz');
  h.verify(); // marker==0.1.50 → 通过
  // marker 不符 → verify 拒绝
  const h2 = makeHandlers({ jobsDir: f.jobsDir, job: JOB('switch', f), runner: () => 0,
    markerReader: () => '0.1.49' });
  assert.throws(() => h2.verify(), /marker|版本/i);
});

test('test_finalize_clears_maintenance_and_rollback_reinstalls_source', () => {
  const f = fixture('fin');
  const h = makeHandlers({ jobsDir: f.jobsDir, job: JOB('fin', f), runner: () => 0 });
  h.drain();
  assert.ok(fs.existsSync(path.join(f.root, '.upgrade-maintenance')));
  h.finalize();
  assert.ok(!fs.existsSync(path.join(f.root, '.upgrade-maintenance')), 'finalize 须清维护标志');
  // rollback：runner 收到旧包 tgz（缓存路径含 0.1.49）
  const calls = [];
  const cacheDir = path.join(f.dir, 'cache');
  fs.mkdirSync(cacheDir, { recursive: true });
  fs.writeFileSync(path.join(cacheDir, 'atlaswork-atlasfabric-0.1.49-aaaaaaaaaaaa.tgz'), 'pkg-old');
  const h2 = makeHandlers({ jobsDir: f.jobsDir, job: JOB('fin', f), runner: (c, a) => { calls.push([c, ...a]); return 0; },
    markerReader: () => '0.1.49', cacheDir });
  h2.rollback();
  assert.ok(calls.some((c) => c[0] === 'npm' && c.some((a) => String(a).includes('0.1.49-') && String(a).endsWith('.tgz'))),
    '回退须回装旧包');
  assert.ok(!fs.existsSync(path.join(f.root, '.upgrade-maintenance')), '回退后须恢复写入');
});

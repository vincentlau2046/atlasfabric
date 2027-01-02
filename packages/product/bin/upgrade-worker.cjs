'use strict';
// U3 · T-08——升级 worker：监督/交接共用执行体。
// loadJob → makeWorkerHandlers(真实 npm runner + runtime marker 读取) →
// acquireLocks(死主锁接管) → drive → 终态退出码（0=成功，3=计划内失败终态，
// 4=recovery_required，1=fatal）。任务台账只记步骤/摘要，npm 输出走
// worker 日志（任务日志禁止写入凭据——npm 源为本地缓存 tgz，无凭据面）。
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const { loadJob } = require('./upgrade-jobs.cjs');
const { acquireLocks, releaseLocks } = require('./upgrade-jobs.cjs');
const { drive } = require('./upgrade-drive.cjs');
const { transition, precheck } = require('./upgrade-executor.cjs');
const { runtimeMarkerVersion, pickRuntime } = require('./lib.cjs');
const { dbUserVersion, REQUESTLOG_SCHEMA_VERSION } = require('./upgrade-registry.cjs');

// 只读 SQLite user_version 与受管成员表已上收 upgrade-registry（与 gateway
// 同源共享）；此处仅保留目录规模量测与 precheck 取证。

function dirSize(dir, depth = 0) {
  // 深度护栏超限=量测不完整——抛出而非静默少计（安全复审：量测失败必须
  // fail-closed，磁盘预检按 unknown 阻断）。
  if (depth > 8) throw new Error(`目录量测超深：${dir}`);
  let total = 0;
  let entries = [];
  try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return 0; }
  for (const e of entries) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) total += dirSize(p, depth + 1);
    else { try { total += fs.statSync(p).size; } catch { /* 竞争容忍 */ } }
  }
  return total;
}

// AC-03 前置条件实时取证（fail-closed：取证不到=unknown 阻断，绝不默认放行）。
function gatherPrecheckCtx({ job, jobsDir, ctlFn = null }) {
  const ctx = {};
  if (job && job.platform === 'win32-x64') {
    // Phase 7 WIN5：Windows 平台通过 Go Supervisor 握手核验维护与切代能力，禁止调用 systemctl
    const { probeWindowsSupervisorCapability } = require('./upgrade-win.cjs');
    const cap = probeWindowsSupervisorCapability({ root: job.root, binDir: __dirname, ctlFn });
    ctx.managerAlive = cap.ok === true;
    if (!cap.ok) ctx.supervisorIncompatible = cap.detail || cap.reason;
  } else {
    try {
      const r = spawnSync('systemctl', ['--user', 'is-system-running'], { encoding: 'utf8' });
      ctx.managerAlive = r.status === 0 && !(r.stdout || '').trim().startsWith('offline');
    } catch { ctx.managerAlive = null; } // unknown → 阻断
  }
  try {
    const statfs = (d) => {
      const target = fs.existsSync(d) ? d : path.dirname(d);
      const s = fs.statfsSync(target);
      return s.bavail * s.bsize;
    }; // Node StatFs 无 f_ 前缀
    const free = Math.min(statfs(job.prefix), statfs(job.root));
    const managed = dirSize(path.join(job.root, 'data')) + dirSize(path.join(job.root, 'config'));
    ctx.diskFreeBytes = free;
    ctx.requiredBytes = 128 * 1024 * 1024 + 2 * managed; // 新包+解包 + 整代备份+演练副本
  } catch { ctx.diskFreeBytes = null; }
  ctx.oldPackageCached = fs.existsSync(path.join(
    jobsDir, 'cache', `atlaswork-atlasfabric-${job.source.version}-${job.source.sha256.slice(0, 12)}.tgz`));
  // 兼容证据：版本对绑定文件（双向演练产物；缺=阻断——版本号不单独证明兼容）
  ctx.compatEvidence = false;
  try {
    const evFile = path.join(jobsDir, 'compat', `${job.source.version}-${job.target.version}.json`);
    const ev = JSON.parse(fs.readFileSync(evFile, 'utf8'));
    ctx.compatEvidence = ev.sourceSha256 === job.source.sha256
      && ev.targetSha256 === job.target.sha256 && ev.platform === job.platform;
  } catch { /* 缺失/损坏=无证据 */ }
  const uv = dbUserVersion(path.join(job.root, 'data', 'requests.db'));
  if (uv === 'unreadable') {
    ctx.schemaUnreadable = true; // 存在但读不得——fail-closed（安全复审）
    ctx.crossStoreMigration = false;
  } else {
    ctx.schemaUnreadable = false;
    ctx.crossStoreMigration = uv !== 'absent' && uv < REQUESTLOG_SCHEMA_VERSION;
  }
  return ctx;
}

// 真实 runner：npm 单一外部写口（与 handlers 契约一致——返回退出码）。
// stdout/stderr 追加进 worker 日志，供救援面排查（不含凭据）。
function makeWorkerHandlers({ jobsDir, job, npmRunner, markerReader, cacheDir, ctlFn, stageFn, verifyLiveFn, hooks }) {
  const logFile = path.join(jobsDir, `worker-${job.jobId}.log`);
  const log = (line) => {
    try { fs.appendFileSync(logFile, `${new Date().toISOString()} ${line}\n`); } catch { /* 尽力 */ }
  };
  const { spawnNpmSync } = require('./upgrade-win.cjs');
  const run = npmRunner ?? ((cmd, args) => {
    log(`$ ${cmd} ${args.join(' ')}`);
    const r = cmd === 'npm'
      ? spawnNpmSync(args, { encoding: 'utf8' })
      : spawnSync(cmd, args, { encoding: 'utf8', windowsHide: true });
    if (r.stdout) log(r.stdout.trim());
    if (r.stderr) log(r.stderr.trim());
    return r.status ?? 1;
  });
  const runtimeForJob = job && job.platform === 'win32-x64'
    ? 'atlasfabric-runtime-win32-x64'
    : pickRuntime(process.platform, process.arch);
  const readMarker = markerReader ?? (() => runtimeMarkerVersion({
    root: job.root, runtime: runtimeForJob,
  }));
  return {
    rehearse: undefined, // 基础 handlers 已含 rehearse（摘要核验），makeHandlers 提供
    ...require('./upgrade-handlers.cjs').makeHandlers({
      jobsDir, job, runner: run, markerReader: readMarker, cacheDir,
      ctlFn, stageFn, verifyLiveFn, hooks,
    }),
  };
}

// 单任务执行入口：worker/交接/前台 apply 共用。
// 锁 → precheck 实时取证（阻断即 failed_precheck 终态）→ drive 至终态。
function runJob({ jobsDir, jobId, npmRunner, markerReader, cacheDir, ctlFn, stageFn, verifyLiveFn, hooks, precheckCtx }) {
  const job = loadJob(jobsDir, jobId);
  if (!job) throw new Error(`任务未知或不在册：${jobId}`);
  const locks = acquireLocks(job.prefix, job.root, jobId, { stealDead: true });
  try {
    // 仅从 prepared / rehearsed 首次进入时执行 precheck；断电恢复（如 switching / committed）直接从持久边界续办
    if (job.state === 'prepared' || job.state === 'rehearsed') {
      const ctx = precheckCtx ?? gatherPrecheckCtx({ job, jobsDir, ctlFn });
      const blockers = precheck(job, ctx);
      if (blockers.length > 0) {
        transition(jobsDir, jobId, 'failed_precheck', `precheck:${blockers.join(',')}`);
        return { job: loadJob(jobsDir, jobId), exit: 3 };
      }
    }
    const h = makeWorkerHandlers({ jobsDir, job, npmRunner, markerReader, cacheDir, ctlFn, stageFn, verifyLiveFn, hooks });
    const done = drive(jobsDir, jobId, h);
    const terminalExit = { succeeded: 0, rolled_back: 3, failed_precheck: 3, cancelled: 3, recovery_required: 4 };
    return { job: done, exit: terminalExit[done.state] ?? 1 };
  } finally {
    releaseLocks(locks);
  }
}

function main(argv = process.argv.slice(2)) {
  let jobId = null, jobsDir = null;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--job') jobId = argv[++i];
    else if (argv[i] === '--jobs-dir') jobsDir = argv[++i];
  }
  if (!jobId || !jobsDir) {
    process.stderr.write('用法：node upgrade-worker.cjs --job <id> --jobs-dir <dir>\n');
    process.exit(2);
  }
  try {
    const { exit } = runJob({ jobsDir, jobId });
    process.exit(exit);
  } catch (e) {
    process.stderr.write(`升级执行失败：${e && e.message ? e.message : e}\n`);
    process.exit(1);
  }
}

if (require.main === module) main();

module.exports = { makeWorkerHandlers, runJob, gatherPrecheckCtx };

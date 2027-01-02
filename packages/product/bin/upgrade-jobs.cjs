'use strict';
// U2 执行器·任务持久化与前缀/根目录双锁（T-04；docs/sdd/2026-12-20-upgrade-and-routing
// design.md U2 节）。纪律：
// ①外部动作前持久化意图——intent 原子小文件先落盘，任务体 steps 随后登记（崩溃可枚举续办）；
// ②任务目录零凭据明文——instance token 在 plan 侧已摘要化（upgrade-plan.cjs evidence），
//   本模块原样持有摘要，全文落盘不含原文；
// ③锁=O_EXCL 原子创建（前缀锁→根目录锁依次），任一冲突即整体失败并释放已取得锁；
// ④幂等键同键复用原任务（不产生第二执行面），同计划异键=冲突（D1 确认绑定精确目标，
//   重入须显式新键+新确认）；
// ⑤过期/伪造确认一律拒绝（verifyConfirmation 单写口）。

const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { verifyConfirmation } = require('./upgrade-plan.cjs');

function digest(value) { return createHash('sha256').update(value).digest('hex'); }

function atomicWrite(file, data) {
  const tmp = `${file}.tmp-${process.pid}-${Math.random().toString(36).slice(2)}`;
  fs.writeFileSync(tmp, data);
  fs.renameSync(tmp, file);
}

function jobPath(jobsDir, jobId) { return path.join(jobsDir, `job-${jobId}.json`); }

function loadJob(jobsDir, jobId) {
  return JSON.parse(fs.readFileSync(jobPath(jobsDir, jobId), 'utf8'));
}

function lockHolderAlive(stale) {
  if (!stale || !Number.isInteger(stale.pid) || stale.pid <= 0) return false;
  if (process.platform === 'win32') {
    if (stale.pid === process.pid) return true;
    // Windows 禁止用 process.kill(pid, 0) 探活；以受限老化窗防死主锁卡死
    if (Number.isFinite(stale.at) && (Date.now() - stale.at) > 120000) return false;
    return true;
  }
  try { process.kill(stale.pid, 0); return true; } catch (e) { return e.code === 'EPERM'; }
}

// 注册表互斥锁（安全复审：check-then-act 竞态收口）——同计划不同键的
// 并发申请必须恰产出一份在册任务。O_EXCL 独占 + 死主锁接管（与任务锁
// 同语义：持锁进程死亡后续办不被陈旧锁卡死）。
function acquireRegistryLock(jobsDir, ttlMs = 60000) {
  fs.mkdirSync(jobsDir, { recursive: true });
  const file = path.join(jobsDir, '.upgrade-registry.lock');
  const deadline = Date.now() + ttlMs;
  for (;;) {
    let fd;
    try {
      fd = fs.openSync(file, 'wx');
    } catch (e) {
      if (e.code !== 'EEXIST') throw e;
      let stole = false;
      try {
        const stale = JSON.parse(fs.readFileSync(file, 'utf8'));
        if (!lockHolderAlive(stale)) {
          // rename 原子接管：并发接管者恰一成功（rename 对源文件原子独占），
          // 不存在按陈旧读 unlink 掉新一代活主锁的窗口
          try {
            fs.renameSync(file, `${file}.taken-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2)}`);
            stole = true;
          } catch (e2) {
            if (e2.code !== 'ENOENT') throw e2; // ENOENT=他人已接管，继续等待
          }
        }
      } catch (e2) {
        if (e2.code !== 'ENOENT') throw e2;
      }
      if (stole) continue;
      if (Date.now() >= deadline) {
        throw new Error('注册表忙（registry busy）：其他升级登记进行中，稍后重试');
      }
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50);
      continue;
    }
    fs.writeFileSync(fd, JSON.stringify({ pid: process.pid, at: Date.now() }));
    fs.closeSync(fd);
    return file;
  }
}

function createJob(jobsDir, plan, confirmation, idempotencyKey, observed, now = Date.now()) {
  if (!verifyConfirmation(plan, confirmation, observed, now)) {
    if (plan && Number.isFinite(plan.expiresAt) && now >= plan.expiresAt) {
      throw new Error('升级计划已过期（expired），需重新生成计划并确认');
    }
    throw new Error('确认串与计划不匹配（confirmation）：D1 要求确认绑定精确目标版本与摘要');
  }
  const lockFile = acquireRegistryLock(jobsDir);
  try {
    for (const f of fs.readdirSync(jobsDir)) {
      if (!f.startsWith('job-') || !f.endsWith('.json')) continue;
      const j = JSON.parse(fs.readFileSync(path.join(jobsDir, f), 'utf8'));
      if (j.idempotencyKey === idempotencyKey) return j; // 同键幂等复用原任务
      if (j.planId === plan.id) {
        throw new Error('冲突（conflict）：该升级计划已有其他幂等键的在册任务');
      }
    }
    const jobId = digest(`${plan.id}:${idempotencyKey}`).slice(0, 16);
    const job = {
      jobId, idempotencyKey, planId: plan.id,
      // planDigest=计划引用指纹（≠plan.id；用于备份/审计面脱敏关联）
      planDigest: digest(JSON.stringify({ planId: plan.id, nonce: plan.nonce, expiresAt: plan.expiresAt })),
      state: 'prepared', steps: [], rollbackCount: 0, createdAt: now,
      source: { version: plan.facts.sourceVersion, sha256: plan.facts.sourceSha256 },
      target: { version: plan.facts.targetVersion, sha256: plan.facts.targetSha256 },
      platform: plan.facts.platform,
      prefix: plan.facts.prefix, root: plan.facts.root,
      instance: plan.facts.instance,
    };
    atomicWrite(jobPath(jobsDir, jobId), JSON.stringify(job, null, 2));
    return job;
  } finally {
    try { fs.unlinkSync(lockFile); } catch { /* 尽力释放 */ }
  }
}

function acquireLocks(prefix, root, owner, opts = {}) {
  const locks = [];
  const make = (dir, name) => {
    fs.mkdirSync(dir, { recursive: true });
    const file = path.join(dir, `.${name}.lock`);
    let fd;
    try {
      fd = fs.openSync(file, 'wx'); // O_EXCL：原子独占
    } catch (e) {
      if (e.code === 'EEXIST' && opts.stealDead) {
        // U3 worker 重入：死主锁（持锁进程已不存在）接管——rename 原子接管
        // （并发接管者恰一成功）；活主锁一律拒绝（互斥面不变）。
        try {
          const stale = JSON.parse(fs.readFileSync(file, 'utf8'));
          if (!lockHolderAlive(stale)) {
            try {
              fs.renameSync(file, `${file}.taken-${process.pid}-${Date.now()}-${Math.random().toString(36).slice(2)}`);
              fd = fs.openSync(file, 'wx');
            } catch (e2) {
              if (e2.code !== 'ENOENT') throw e2;
            }
          }
        } catch (e2) {
          if (e2.code !== 'ENOENT') throw e2;
        }
        if (fd === undefined) {
          throw new Error(`锁冲突（lock held）：${name} 正在被其他升级任务持有`);
        }
      } else if (e.code === 'EEXIST') {
        throw new Error(`锁冲突（lock held）：${name} 正在被其他升级任务持有`);
      } else {
        throw e;
      }
    }
    fs.writeFileSync(fd, JSON.stringify({ owner, pid: process.pid, at: Date.now() }));
    fs.closeSync(fd);
    return file;
  };
  try {
    locks.push(make(prefix, 'upgrade-prefix'));
    locks.push(make(root, 'upgrade-root'));
  } catch (e) {
    for (const f of locks) { try { fs.unlinkSync(f); } catch { /* 尽力释放 */ } }
    throw e;
  }
  return { files: locks, owner };
}

function releaseLocks(locks) {
  for (const f of locks.files) { try { fs.unlinkSync(f); } catch { /* 已释放容忍 */ } }
}

function recordIntent(jobsDir, jobId, intent) {
  fs.mkdirSync(jobsDir, { recursive: true });
  const seq = fs.readdirSync(jobsDir)
    .filter((f) => f.startsWith(`intent-${jobId}-`)).length + 1;
  const file = path.join(jobsDir, `intent-${jobId}-${String(seq).padStart(4, '0')}.json`);
  atomicWrite(file, JSON.stringify({ jobId, seq, ...intent }, null, 2));
  const jp = jobPath(jobsDir, jobId);
  const job = JSON.parse(fs.readFileSync(jp, 'utf8'));
  job.steps.push({ seq, step: intent.step, detail: intent.detail, at: intent.at });
  atomicWrite(jp, JSON.stringify(job, null, 2));
  return seq;
}

module.exports = { createJob, loadJob, acquireLocks, releaseLocks, recordIntent };

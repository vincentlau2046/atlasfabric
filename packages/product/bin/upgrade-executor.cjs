'use strict';
// U2 状态机引擎（T-04/05 核心；design.md U2 状态图）。
// 纪律：
// ①迁移表全序合法——非法迁移/终态写入一律拒绝；
// ②committed 持久化后只允许向前（恢复接入 succeeded），回退请求显式拒绝
//   （AC-07 后半：committed 后的失败走救援，不走回退）；
// ③每次迁移先经 recordIntent 落意图（外部动作前持久化），再改任务体状态；
// ④进入 rolling_back 递增 rollbackCount（单一持久化回退身份的计数面）；
// ⑤resume 只读续办：返回持久状态与合法后继，不产生任何写入——重启续办由
//   监督服务按 resume 结果继续驱动（AC-05 前置）。

const fs = require('node:fs');
const path = require('node:path');
const { loadJob, recordIntent } = require('./upgrade-jobs.cjs');

const TRANSITIONS = {
  prepared: ['rehearsed', 'failed_precheck'],
  rehearsed: ['draining', 'failed_precheck'],
  draining: ['backed_up', 'cancelled'],
  backed_up: ['switching'],
  switching: ['verifying', 'rolling_back'],
  verifying: ['committed', 'rolling_back'],
  // committed 持久化=不可逆点：之后只允许向前恢复接入（succeeded）。
  committed: ['succeeded'],
  rolling_back: ['rolled_back', 'recovery_required'],
  succeeded: [],
  failed_precheck: [],
  cancelled: [],
  rolled_back: [],
  recovery_required: [],
};

const TERMINAL = new Set(Object.keys(TRANSITIONS).filter((k) => TRANSITIONS[k].length === 0));

function nextLegal(state) { return TRANSITIONS[state] ?? []; }

function transition(jobsDir, jobId, to, detail, now = Date.now()) {
  const job = loadJob(jobsDir, jobId);
  const legal = TRANSITIONS[job.state] ?? [];
  if (!legal.includes(to)) {
    if (TERMINAL.has(job.state)) {
      throw new Error(`非法迁移：任务已终态（${job.state}），不得再变更（terminal）`);
    }
    if (job.state === 'committed' && to === 'rolling_back') {
      throw new Error('committed 已持久化=不可逆点：只允许向前恢复接入，失败走救援（recovery）而非回退');
    }
    throw new Error(`非法迁移（illegal）：${job.state} → ${to}`);
  }
  // 意图先行（原子落盘），随后状态迁移（任务体两处一致）
  recordIntent(jobsDir, jobId, { step: `transition:${to}`, detail: detail ?? '', at: now });
  const jp = path.join(jobsDir, `job-${jobId}.json`);
  const j = JSON.parse(fs.readFileSync(jp, 'utf8'));
  j.state = to;
  if (to === 'rolling_back') j.rollbackCount += 1;
  j.updatedAt = now;
  const tmp = `${jp}.tmp-${process.pid}-${Math.random().toString(36).slice(2)}`;
  fs.writeFileSync(tmp, JSON.stringify(j, null, 2));
  fs.renameSync(tmp, jp);
  return j;
}

function resumeJob(jobsDir, jobId) {
  // 只读：崩溃/接管后核对持久状态与合法后继（监督服务据此续办，绝不重放历史）
  const job = loadJob(jobsDir, jobId);
  return { job, nextLegal: nextLegal(job.state), terminal: TERMINAL.has(job.state) };
}

module.exports = { transition, resumeJob, nextLegal, TRANSITIONS };

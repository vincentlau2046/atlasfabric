'use strict';
// T-08 · U3 断线续查——任务注册表：任务目录（<root>/upgrade-jobs）上的
// 计划持久化与任务快照投影。CLI（upgrade status）与网关 HTTP 读面共用
// 这份事实源；快照按字段白名单投影（FR-17 脱敏：幂等键、计划引用、
// 本机路径与实例归属不入 HTTP 面）。
const fs = require('node:fs');
const path = require('node:path');
const { TRANSITIONS } = require('./upgrade-executor.cjs');

const TERMINAL = new Set(Object.keys(TRANSITIONS).filter((k) => TRANSITIONS[k].length === 0));
const SNAPSHOT_STEP_TAIL = 5;

// 原子小文件写：临时文件同目录落盘后 rename（与 upgrade-jobs 同形，崩溃不留半截 JSON）。
function atomicWrite(file, data) {
  const tmp = `${file}.tmp-${process.pid}-${Date.now()}`;
  fs.writeFileSync(tmp, data);
  fs.renameSync(tmp, file);
}

function jobPath(jobsDir, jobId) {
  return path.join(jobsDir, `job-${jobId}.json`);
}

function savePlan(jobsDir, plan) {
  fs.mkdirSync(jobsDir, { recursive: true });
  atomicWrite(path.join(jobsDir, `plan-${plan.id}.json`), JSON.stringify(plan, null, 2));
}

function loadPlan(jobsDir, planId) {
  try {
    return JSON.parse(fs.readFileSync(path.join(jobsDir, `plan-${planId}.json`), 'utf8'));
  } catch {
    return null; // 未知计划与损坏文件同形：可执行查询指引由调用方给出
  }
}

// 只读投影：任何字段缺失容忍（旧版任务/中断写入）。
function jobSnapshot(job) {
  const steps = Array.isArray(job.steps) ? job.steps : [];
  const tail = steps.slice(-SNAPSHOT_STEP_TAIL)
    .map((s) => ({ seq: s.seq, step: s.step, detail: s.detail ?? '', at: s.at }));
  const updatedAt = steps.reduce((m, s) => (Number.isFinite(s.at) && s.at > m ? s.at : m),
    Number.isFinite(job.createdAt) ? job.createdAt : 0);
  return {
    jobId: job.jobId,
    state: job.state,
    terminal: TERMINAL.has(job.state) ?? false,
    nextLegal: TERMINAL.has(job.state) ? [] : (TRANSITIONS[job.state] ?? []),
    rollbackCount: job.rollbackCount ?? 0,
    createdAt: job.createdAt ?? null,
    updatedAt,
    stepsTotal: steps.length,
    steps: tail,
    source: job.source?.version ? { version: job.source.version } : null,
    target: job.target?.version
      ? { version: job.target.version, ...(job.target.sha256 ? { sha256: job.target.sha256 } : {}) }
      : null,
    platform: job.platform ?? null,
  };
}

function listJobs(jobsDir) {
  let files = [];
  try { files = fs.readdirSync(jobsDir); } catch { return []; } // 无目录=零任务
  const jobs = [];
  for (const f of files) {
    if (!f.startsWith('job-') || !f.endsWith('.json')) continue;
    try { jobs.push(JSON.parse(fs.readFileSync(path.join(jobsDir, f), 'utf8'))); } catch { continue; }
  }
  return jobs.sort((a, b) => (b.createdAt ?? 0) - (a.createdAt ?? 0));
}

module.exports = { savePlan, loadPlan, listJobs, jobSnapshot, jobPath, TERMINAL };

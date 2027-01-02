'use strict';
// U2 T-05 后半：systemd 薄壳生成器 + 独立状态目录 + 本地救援命令。
// 纪律（AC-05）：
// ①监督服务跑在包外用户级 systemd unit——升级切换自身 npm 包时监督进程不死；
// ②任务目录默认 ~/.atlasfabric/upgrade-jobs（独立于安装前缀）；
// ③救援命令只读：枚举 recovery_required（含回退次数/目标版本）与在飞任务，
//   打印人工指引——不替用户做恢复动作；
// ④真实 systemctl 交互由 CLI 入口薄壳完成（单测只测生成器与报告纯逻辑）。

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function defaultJobsDir(env = process.env, platform = process.platform) {
  if (env && env.HOME) return path.join(env.HOME, '.atlasfabric', 'upgrade-jobs');
  if (platform === 'win32') {
    const localAppData = (env && env.LOCALAPPDATA) || path.join(os.homedir(), 'AppData', 'Local');
    return path.join(localAppData, 'AtlasFabric', 'upgrade-jobs');
  }
  return path.join(os.homedir(), '.atlasfabric', 'upgrade-jobs');
}

function unitFile({ pkgBin, jobsDir, platform = process.platform }) {
  if (platform === 'win32') {
    throw new Error('Windows 升级由 Go Supervisor 托管，禁止生成 systemd unit（Phase 7 WIN5）');
  }
  // 用户级 unit：Restart=on-failure 使崩溃可自愈；任务目录包外=升级自身包不死。
  return `[Unit]
Description=AtlasFabric 升级执行器监督服务（U2；任务目录包外，升级自身包不死）
After=default.target

[Service]
Type=simple
ExecStart=${process.execPath} ${path.join(pkgBin, 'upgrade-supervise.cjs')} run --jobs-dir ${jobsDir}
Restart=on-failure
RestartSec=5
# 监督只读任务目录与执行计划所需路径；凭据由受管实例按原路径读取（设计 U2）
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=default.target
`;
}

function rescueReport(jobsDir) {
  // 只读：不创建目录、不写文件——缺失目录=零任务
  const rescue = [];
  const active = [];
  let files = [];
  try { files = fs.readdirSync(jobsDir); } catch { /* 无目录=空 */ }
  for (const f of files) {
    if (!f.startsWith('job-') || !f.endsWith('.json')) continue;
    let job;
    try { job = JSON.parse(fs.readFileSync(path.join(jobsDir, f), 'utf8')); } catch { continue; }
    if (job.state === 'recovery_required') rescue.push(job);
    else if (!['succeeded', 'failed_precheck', 'cancelled', 'rolled_back'].includes(job.state)) {
      active.push(job);
    }
  }
  const lines = ['AtlasFabric 升级救援报告（只读）'];
  if (rescue.length === 0 && active.length === 0) lines.push('无救援/在飞任务。');
  for (const j of rescue) {
    lines.push(`[recovery_required] job=${j.jobId} 目标=${j.target?.version ?? '?'} 回退次数：${j.rollbackCount ?? 0}`);
    lines.push('  指引：①确认旧实例仍在服务（atlasfabric status）②按任务目录内意图台账复核最后边界 '
      + '③使用已验证回退包手工回装（回退包在私有缓存，不得清理活动任务引用）'
      + '④恢复后删除本任务或转交新升级计划——本命令不做任何恢复写操作。');
  }
  for (const j of active) {
    lines.push(`[在飞 ${j.state}] job=${j.jobId} 目标=${j.target?.version ?? '?'}——监督服务续办中，无需人工。`);
  }
  return { rescue: rescue.map((j) => ({ jobId: j.jobId, target: j.target?.version, rollbackCount: j.rollbackCount })),
    active: active.map((j) => j.jobId), text: lines.join('\n') };
}

// U3 · T-08：监督循环内核——扫描在飞任务并接管续办（脱离发起端；评审
// 放行前置）。锁冲突=他人驱动中→跳过不抢；死主锁由 runJob 的 stealDead
// 接管（崩溃续办）；终态任务不重入。真实 handler 经 runJob（T-06 接线）。
function scanActiveJobs(jobsDir) {
  const { listJobs, TERMINAL } = require('./upgrade-registry.cjs');
  return listJobs(jobsDir).filter((j) => !TERMINAL.has(j.state)).map((j) => j.jobId);
}

function runOnce({ jobsDir, npmRunner, markerReader, cacheDir }) {
  const { runJob } = require('./upgrade-worker.cjs');
  const adopted = [];
  const skipped = [];
  const results = [];
  for (const jobId of scanActiveJobs(jobsDir)) {
    try {
      const { job, exit } = runJob({ jobsDir, jobId, npmRunner, markerReader, cacheDir });
      adopted.push(jobId);
      results.push({ jobId, state: job.state, exit });
    } catch (e) {
      if (/锁冲突（lock held）/.test(String(e.message))) skipped.push(jobId);
      else results.push({ jobId, error: String(e.message) }); // fatal 不杀循环——下一轮续办
    }
  }
  return { adopted, skipped, results };
}

module.exports = { unitFile, rescueReport, defaultJobsDir, runOnce, scanActiveJobs };

// CLI 薄壳：rescue 子命令直接可用
if (require.main === module) {
  const argv = process.argv.slice(2);
  if (argv[0] === 'rescue') {
    const jobsDir = argv.includes('--jobs-dir')
      ? argv[argv.indexOf('--jobs-dir') + 1] : defaultJobsDir();
    const report = rescueReport(jobsDir);
    process.stdout.write(report.text + '\n');
    process.exitCode = report.rescue.length > 0 ? 2 : 0;
  } else if (argv[0] === 'run') {
    // U3 接线：监督循环（Type=simple 常驻；--once 单轮扫描退出供测试/巡检）
    const jobsDir = argv.includes('--jobs-dir')
      ? argv[argv.indexOf('--jobs-dir') + 1] : defaultJobsDir();
    const once = argv.includes('--once');
    const intervalS = argv.includes('--interval')
      ? Number(argv[argv.indexOf('--interval') + 1]) || 30 : 30;
    for (;;) {
      const out = runOnce({ jobsDir });
      if (out.adopted.length > 0 || out.skipped.length > 0) {
        process.stdout.write(`${JSON.stringify(out)}\n`);
      }
      if (once) break;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, intervalS * 1000);
    }
  } else {
    process.stderr.write('用法：upgrade-supervise.cjs <run|rescue> [--jobs-dir DIR] [--once] [--interval S]\n');
    process.exitCode = 1;
  }
}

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

function defaultJobsDir(env = process.env) {
  const home = env.HOME || os.homedir();
  return path.join(home, '.atlasfabric', 'upgrade-jobs');
}

function unitFile({ pkgBin, jobsDir }) {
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

module.exports = { unitFile, rescueReport, defaultJobsDir };

// CLI 薄壳：rescue 子命令直接可用（run 子命令由 T-05 监督循环接入）
if (require.main === module) {
  const argv = process.argv.slice(2);
  if (argv[0] === 'rescue') {
    const jobsDir = argv.includes('--jobs-dir')
      ? argv[argv.indexOf('--jobs-dir') + 1] : defaultJobsDir();
    const report = rescueReport(jobsDir);
    process.stdout.write(report.text + '\n');
    process.exitCode = report.rescue.length > 0 ? 2 : 0;
  } else if (argv[0] === 'run') {
    // T-05 监督循环：扫描在飞任务并 drive（真实 handler 由 T-06 接入）
    process.stderr.write('supervise run：监督循环随 T-06 handler 接入后启用\n');
    process.exitCode = 1;
  } else {
    process.stderr.write('用法：upgrade-supervise.cjs <run|rescue> [--jobs-dir DIR]\n');
    process.exitCode = 1;
  }
}

'use strict';
// T-05 RED（后半）：systemd 薄壳+独立状态目录+本地救援命令（AC-05 前半）——
// ①unit 文件生成：ExecStart 指向包内 supervise 入口、Restart=on-failure、
//   任务目录包外（升级切换自身包时监督进程不死）；
// ②救援命令：枚举 recovery_required 任务、打印 job_id/目标/回退次数/救援指引，
//   零写入（只读）；
// ③状态目录默认 ~/.atlasfabric/upgrade-jobs（独立于 npm 包目录）。
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const { unitFile, rescueReport, defaultJobsDir } = require('./upgrade-supervise.cjs');

test('test_unit_file_supervises_out_of_package_jobs_dir', () => {
  const unit = unitFile({ pkgBin: '/opt/pkg/bin', jobsDir: '/home/u/.atlasfabric/upgrade-jobs' });
  assert.ok(unit.includes('ExecStart='), 'unit 缺 ExecStart');
  assert.ok(unit.includes('/opt/pkg/bin/upgrade-supervise.cjs'), 'ExecStart 未指向包内入口');
  assert.ok(unit.includes('/home/u/.atlasfabric/upgrade-jobs'), '任务目录须包外');
  assert.ok(unit.includes('Restart=on-failure'), '崩溃须可自愈拉起');
  assert.ok(/^\[Unit\]/m.test(unit) && /^\[Service\]/m.test(unit) && /^\[Install\]/m.test(unit));
});

test('test_default_jobs_dir_outside_package', () => {
  const d = defaultJobsDir({ HOME: '/home/u' });
  assert.equal(d, '/home/u/.atlasfabric/upgrade-jobs');
  assert.ok(!d.includes('node_modules'), '任务目录不得在 npm 包内');
});

test('test_rescue_report_lists_recovery_required_jobs_readonly', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'af-u2rescue-'));
  const jobsDir = path.join(dir, 'jobs');
  fs.mkdirSync(jobsDir, { recursive: true });
  const mk = (id, state, extra = {}) => fs.writeFileSync(
    path.join(jobsDir, `job-${id}.json`),
    JSON.stringify({ jobId: id, state, target: { version: '0.1.50' },
      rollbackCount: 1, steps: [], ...extra }));
  mk('a1', 'recovery_required');
  mk('b2', 'succeeded');
  mk('c3', 'rolling_back');
  const report = rescueReport(jobsDir);
  assert.equal(report.rescue.length, 1);
  assert.equal(report.rescue[0].jobId, 'a1');
  assert.ok(report.text.includes('a1'), '救援文本须含 job_id');
  assert.ok(report.text.includes('0.1.50'), '救援文本须含目标版本');
  assert.ok(/回退次数[:：]\s*1/.test(report.text), '救援文本须含回退次数');
  assert.ok(report.text.includes('recovery_required'), '须如实标注救援态');
  assert.ok(report.active.includes('c3'), '在飞任务须单列');
});

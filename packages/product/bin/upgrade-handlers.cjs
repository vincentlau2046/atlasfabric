'use strict';
// U2 T-06：切换与备份真实 handler 库（FR-06；注入 runner/markerReader 可测——
// 真实监督 shell 注入 child_process.execFileSync 与 runtime marker 读取器）。
// 纪律：
// ①维护标志=root/.upgrade-maintenance 原子文件（排空开始置位、finalize/回退清除）；
// ②备份=整代复制 config+data 到 jobsDir/backup-<jobId>/，引用独立落盘
//   （崩溃后可枚举）；请求库 .db 连同 -wal/-shm 边文件一并复制（WAL 完整性）；
// ③switch/rollback 经注入 runner 执行 npm install <精确 tgz> --prefix（单一外部
//   写口；tgz 路径由计划摘要对应的私有缓存提供——缓存管理随 AC-03 证据链接入）；
// ④verify=runtime marker==目标版本（不匹配即拒——版本号不单独证明兼容，
//   兼容证据在计划预检，此处只核安装事实）。

const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');

function atomicWrite(file, data) {
  const tmp = `${file}.tmp-${process.pid}-${Math.random().toString(36).slice(2)}`;
  fs.writeFileSync(tmp, data);
  fs.renameSync(tmp, file);
}

function copyDir(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const s = path.join(src, entry.name);
    const d = path.join(dest, entry.name);
    if (entry.isDirectory()) copyDir(s, d);
    else fs.copyFileSync(s, d); // 含 requests.db/-wal/-shm 边文件（WAL 完整性）
  }
}

function makeHandlers({ jobsDir, job, runner, markerReader, cacheDir }) {
  const run = runner ?? ((cmd, args) => {
    throw new Error(`未注入 runner：${cmd} ${args.join(' ')}`);
  });
  const readMarker = markerReader ?? (() => null);
  const maintFile = () => path.join(job.root, '.upgrade-maintenance');
  const tgzFor = (version, sha256) => path.join(
    cacheDir ?? path.join(jobsDir, 'cache'), `atlaswork-atlasfabric-${version}-${sha256.slice(0, 12)}.tgz`);

  return {
    // 离线试跑（rehearse）：新旧包在缓存中存在且 sha256 与计划摘要逐一相符——
    // 版本号/registry 元数据不单独证明兼容，材料完整性是切换前第一道硬检查。
    rehearse() {
      for (const [version, sha256] of [
        [job.source.version, job.source.sha256],
        [job.target.version, job.target.sha256]]) {
        const tgz = tgzFor(version, sha256);
        if (!fs.existsSync(tgz)) throw new Error(`离线材料缺失：${tgz}`);
        const actual = createHash('sha256').update(fs.readFileSync(tgz)).digest('hex');
        if (actual !== sha256) {
          throw new Error(`离线材料摘要不符：${tgz}`);
        }
      }
      return 'rehearsed-ok';
    },
    drain() {
      atomicWrite(maintFile(), JSON.stringify({ jobId: job.jobId, at: Date.now() }));
      return 'maintenance-on';
    },
    backup() {
      const dir = path.join(jobsDir, `backup-${job.jobId}`);
      copyDir(job.root, dir);
      const ref = { jobId: job.jobId, dir, createdAt: Date.now() };
      atomicWrite(path.join(jobsDir, `backup-${job.jobId}.ref.json`), JSON.stringify(ref, null, 2));
      return ref; // 引用对象返回（dir/createdAt）——驱动器记为 handler 结果
    },
    switch() {
      const tgz = tgzFor(job.target.version, job.target.sha256);
      if (!fs.existsSync(tgz)) throw new Error(`目标包缺失（离线材料不全）：${tgz}`);
      const rc = run('npm', ['install', '-g', '--prefix', job.prefix, tgz, '--no-audit', '--no-fund']);
      if (rc !== 0) throw new Error(`npm install 退出码 ${rc}`);
      return `installed:${job.target.version}`;
    },
    verify() {
      const marker = readMarker();
      if (marker !== job.target.version) {
        throw new Error(`marker 版本不符（marker=${marker}，目标=${job.target.version}）——安装事实未达成`);
      }
      return `marker=${marker}`;
    },
    finalize() {
      try { fs.unlinkSync(maintFile()); } catch { /* 已清容忍 */ }
      return 'maintenance-off';
    },
    rollback() {
      const tgz = tgzFor(job.source.version, job.source.sha256);
      if (!fs.existsSync(tgz)) throw new Error(`回退包缺失：${tgz}`);
      const rc = run('npm', ['install', '-g', '--prefix', job.prefix, tgz, '--no-audit', '--no-fund']);
      if (rc !== 0) throw new Error(`回装退出码 ${rc}`);
      try { fs.unlinkSync(maintFile()); } catch { /* 恢复写入 */ }
      return `rolled-back-to:${job.source.version}`;
    },
  };
}

module.exports = { makeHandlers };

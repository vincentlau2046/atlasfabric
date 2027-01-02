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
const { MANAGED_STORES, dbUserVersion } = require('./upgrade-registry.cjs');

function atomicWrite(file, data) {
  const tmp = `${file}.tmp-${process.pid}-${Math.random().toString(36).slice(2)}`;
  fs.writeFileSync(tmp, data);
  fs.renameSync(tmp, file);
}

function fsyncPath(p, isDir = false) {
  if (isDir && process.platform === 'win32') return; // Windows 不支持 POSIX open(dir)+fsync
  const fd = fs.openSync(p, isDir ? 'r' : 'r+');
  try { fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
}

// 整代备份（安全复审修正）：受管成员镜像——与 gateway upgrade.py
// backup_data_root 同形（成员表 MANAGED_STORES + WAL 成对 + secrets 动态
// 成员（oauth 域不入）+ manifest 对账 + 私有 tmpdir 原子改名 + fsync）。
// 目标 data/backups 不在受管集合内、成员逐文件点名拷贝——不存在把任务
// 目录/备份拷进自身的递归面；布局可被 restore_data_root 消费（D2 回退）。
function backupManagedStores(job) {
  const backupsDir = path.join(job.root, 'data', 'backups');
  fs.mkdirSync(backupsDir, { recursive: true });
  const schema = dbUserVersion(path.join(job.root, 'data', 'requests.db'));
  const schemaLabel = typeof schema === 'number' ? schema : 0;
  const label = `pre-upgrade-${new Date().toISOString().replace(/[-:]/g, '').replace(/\..+$/, 'Z')}-schema${schemaLabel}`;
  let final = path.join(backupsDir, label);
  for (let n = 2; fs.existsSync(final); n++) final = path.join(backupsDir, `${label}-${n}`);
  const tmp = `${final}.tmp-${process.pid}`;
  fs.mkdirSync(tmp, { recursive: true });
  try {
    const members = {};
    const copyMember = (rel) => {
      const src = path.join(job.root, rel);
      const dst = path.join(tmp, rel);
      fs.mkdirSync(path.dirname(dst), { recursive: true });
      fs.copyFileSync(src, dst);
      fsyncPath(dst);
      members[rel] = true;
    };
    for (const rel of MANAGED_STORES) {
      const src = path.join(job.root, rel);
      if (!fs.existsSync(src)) { members[rel] = false; continue; }
      copyMember(rel);
      const wal = `${src}-wal`; // SQLite 未 checkpoint 的已提交帧随快照保留
      if (fs.existsSync(wal)) copyMember(`${rel}-wal`);
    }
    const sec = path.join(job.root, 'secrets');
    if (fs.existsSync(sec)) {
      const walk = (dir) => {
        for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
          const p = path.join(dir, e.name);
          if (e.isDirectory()) { walk(p); continue; }
          const rel = path.relative(job.root, p).split(path.sep).join('/');
          if (rel.startsWith('secrets/oauth/')) continue; // 回退丢号可重授权（F-O4-4）
          copyMember(rel);
        }
      };
      walk(sec);
    }
    const manifest = path.join(tmp, 'manifest.json');
    fs.writeFileSync(manifest, JSON.stringify({
      members, created_at: new Date().toISOString(),
    }, null, 1));
    fsyncPath(manifest);
    fsyncPath(tmp, true);
    fs.renameSync(tmp, final); // 原子改名：中途崩溃不留半截备份代
    fsyncPath(backupsDir, true);
  } catch (e) {
    fs.rmSync(tmp, { recursive: true, force: true });
    throw e;
  }
  return final;
}

function makeHandlers({ jobsDir, job, runner, markerReader, cacheDir, ctlFn, stageFn, verifyLiveFn, hooks }) {
  const run = runner ?? ((cmd, args) => {
    throw new Error(`未注入 runner：${cmd} ${args.join(' ')}`);
  });
  const readMarker = markerReader ?? (() => null);
  const maintFile = () => path.join(job.root, '.upgrade-maintenance');
  const tgzFor = (version, sha256) => path.join(
    cacheDir ?? path.join(jobsDir, 'cache'), `atlaswork-atlasfabric-${version}-${sha256.slice(0, 12)}.tgz`);
  const backupFn = () => {
    const dir = backupManagedStores(job);
    const ref = { jobId: job.jobId, dir, createdAt: Date.now() };
    fs.mkdirSync(jobsDir, { recursive: true });
    atomicWrite(path.join(jobsDir, `backup-${job.jobId}.ref.json`), JSON.stringify(ref, null, 2));
    return ref; // 引用对象返回（dir/createdAt）——驱动器记为 handler 结果
  };

  // Phase 7 WIN5：win32-x64 升级任务分派至 Windows 双代隔离与 Go Supervisor 适配层
  if (job && job.platform === 'win32-x64') {
    const { makeWindowsUpgradeHandlers } = require('./upgrade-win.cjs');
    return makeWindowsUpgradeHandlers({
      jobsDir,
      job,
      binDir: __dirname,
      runner: run,
      markerReader: readMarker,
      cacheDir,
      backupFn,
      ctlFn,
      stageFn,
      verifyLiveFn,
      hooks,
    });
  }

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
    backup: backupFn,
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

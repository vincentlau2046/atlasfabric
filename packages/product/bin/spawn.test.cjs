// 启动器真实子进程契约（实施计划 Task 4）：端口冲突 exit 3 不改端口、start/status/stop 全链。
// dev python 桥：ATLASFABRIC_PYTHON > uv python find 3.11（Mac 系统 python3 仅 3.9，不满足 3.10+ 契约）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { execFile, spawnSync } = require('node:child_process');
const net = require('node:net');
const http = require('node:http');
const { promisify } = require('node:util');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

function resolveDevPython() {
  if (process.env.ATLASFABRIC_PYTHON) return process.env.ATLASFABRIC_PYTHON;
  for (const cmd of [['uv', ['python', 'find', '3.11']],
                     [path.join(os.homedir(), '.local', 'bin', 'uv'), ['python', 'find', '3.11']]]) {
    const r = spawnSync(cmd[0], cmd[1], { encoding: 'utf8' });
    if (r.status === 0 && r.stdout) return r.stdout.trim();
  }
  return null;
}

// 安全评审 #11（Mac 验收 F2）：start 类测试全量 pin 网关源码目录——
// gatewaySourceDir vendor 先行，树内旧 vendor 快照会让 start 路径跑旧代码
//（vince-pc 12/12 假绿的根因）；dev 门禁必须对准本分支源码。
function devEnv() {
  return { ATLASFABRIC_PYTHON: resolveDevPython(),
           ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway') };
}

function runCli(args, extraEnv = {}) {
  return spawnSync(process.execPath, [CLI, ...args], {
    encoding: 'utf8',
    timeout: 40000,
    env: { ...process.env, ...extraEnv },
  });
}

test('test_port_conflict_exit_3', async () => {
  const blocker = net.createServer();
  await new Promise((resolve) => blocker.listen(9187, '127.0.0.1', resolve));
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-port-'));
  try {
    const r = runCli(['start', '--port', '9187', '--root', tmp],
                     devEnv());
    assert.equal(r.status, 3, `stderr=${r.stderr}`);
    assert.match((r.stderr || '') + (r.stdout || ''), /address already in use/i);
    assert.doesNotMatch(r.stdout || '', /console_url/);  // 不改用其他端口
  } finally {
    await new Promise((resolve) => blocker.close(resolve));
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_start_same_root_busy_exit_4_and_other_root_port_conflict_exit_3', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-busy-'));
  const root1 = path.join(tmp, 'r1');
  const root2 = path.join(tmp, 'r2');
  const py = resolveDevPython();
  try {
    const s1 = runCli(['start', '--port', '9189', '--root', root1], { ...devEnv() });
    assert.equal(s1.status, 0, `stderr=${s1.stderr}`);
    // 同 root 重入：锁被活实例持有 → exit 4（healthz 由原实例应答，不得误判成功）
    const s2 = runCli(['start', '--port', '9189', '--root', root1], { ...devEnv() });
    assert.equal(s2.status, 4, `同 root 重入期望 4：stdout=${s2.stdout} stderr=${s2.stderr}`);
    // 异 root 同口：端口被外部监听占用 → exit 3
    const s3 = runCli(['start', '--port', '9189', '--root', root2], { ...devEnv() });
    assert.equal(s3.status, 3, `异 root 同口期望 3：stdout=${s3.stdout} stderr=${s3.stderr}`);
  } finally {
    runCli(['stop', '--root', root1]);
    runCli(['stop', '--root', root2]);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_start_status_stop_roundtrip', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-rt-'));
  const root = path.join(tmp, 'root');
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  try {
    const started = runCli(['start', '--port', '9188', '--root', root], { ...devEnv() });
    assert.equal(started.status, 0, `stderr=${started.stderr}`);
    const j = JSON.parse(started.stdout);
    assert.equal(j.port, 9188);
    assert.equal(j.root, root);
    assert.equal(j.console_url, 'http://127.0.0.1:9188/');
    assert.equal(j.api_url, 'http://127.0.0.1:9188/v1');
    assert.ok(Number.isInteger(j.pid) && j.pid > 0);
    // Q05（0.1.42 T1）：start JSON 增 tray 状态键（additive 兼容既有键）——
    // 缺省随启托盘；--no-tray 显式退出方式如实回显
    assert.equal(j.tray, true);

    const st = runCli(['status', '--root', root]);
    assert.equal(st.status, 0, `stderr=${st.stderr}`);
    const sj = JSON.parse(st.stdout);
    assert.equal(sj.state, 'running');

    const stop = runCli(['stop', '--root', root]);
    assert.equal(stop.status, 0, `stderr=${stop.stderr}`);

    const st2 = runCli(['status', '--root', root]);
    assert.equal(st2.status, 0);
    assert.equal(st2.stdout.trim(), 'stopped');
  } finally {
    runCli(['stop', '--root', root]);  // 清理兜底（幂等）
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// Q07 故障注入验收（0.1.42 T3）：端口占用 + 运行时缺失（fresh root）→
// doctor 如实报告 + next_step 指引；全程零用户数据写入。
test('test_doctor_fault_hints_port_occupied_and_runtime_missing', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-fault-'));
  const root = path.join(tmp, 'root');
  fs.mkdirSync(root, { recursive: true });
  const srv = net.createServer();
  await new Promise((resolve) => srv.listen(9193, '127.0.0.1', resolve));
  try {
    const doc = runCli(['doctor', '--port', '9193', '--root', root], { ...devEnv() });
    assert.equal(doc.status, 0, `stderr=${doc.stderr}`);
    const j = JSON.parse(doc.stdout);
    assert.equal(j.default_port_in_use, true);          // 场景①端口占用
    assert.equal(j.runtime_marker_version, null);        // 场景③运行时缺失（fresh root 未起服）
    assert.ok(j.root.present === true);
    assert.equal(j.gateway_diagnostics, undefined);      // 未运行不伪造域
    assert.match(j.next_step || '', /start/);            // 可解决问题的下一步指引
  } finally {
    srv.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// Q07（0.1.42 T3b）：doctor 网关运行时只读合并 /admin/diagnostics——
// 7 域口径对齐；网关未跑时保留离线探测并给 next_step 提示。
test('test_doctor_merges_gateway_diagnostics_when_running', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-doc-'));
  const root = path.join(tmp, 'root');
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  try {
    const started = runCli(['start', '--port', '9191', '--root', root, '--no-tray'], { ...devEnv() });
    assert.equal(started.status, 0, `stderr=${started.stderr}`);
    const doc = runCli(['doctor', '--port', '9191', '--root', root], { ...devEnv() });
    assert.equal(doc.status, 0, `stderr=${doc.stderr}`);
    const dj = JSON.parse(doc.stdout);
    assert.ok(dj.gateway_diagnostics, '运行时应合并 gateway_diagnostics');
    for (const d of ['runtime', 'gateway', 'config_refs', 'engines', 'cloud', 'storage', 'tray']) {
      assert.ok(dj.gateway_diagnostics.domains[d], `缺域 ${d}`);
    }
    const stop = runCli(['stop', '--root', root]);
    assert.equal(stop.status, 0, `stderr=${stop.stderr}`);
    const doc2 = runCli(['doctor', '--port', '9191', '--root', root], { ...devEnv() });
    assert.equal(doc2.status, 0);
    const dj2 = JSON.parse(doc2.stdout);
    assert.equal(dj2.gateway_diagnostics, undefined);
    assert.equal(dj2.lock.present, false);
    assert.ok(dj2.default_port_in_use === false || typeof dj2.default_port_in_use === 'boolean');
  } finally {
    runCli(['stop', '--root', root]);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// Q05（0.1.42 T1）：--no-tray 启动 → start JSON tray=false（退出方式可见）
test('test_start_no_tray_reports_tray_false', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-ntray-'));
  const root = path.join(tmp, 'root');
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  try {
    const started = runCli(['start', '--port', '9190', '--root', root, '--no-tray'], { ...devEnv() });
    assert.equal(started.status, 0, `stderr=${started.stderr}`);
    const j = JSON.parse(started.stdout);
    assert.equal(j.tray, false);
  } finally {
    runCli(['stop', '--root', root]);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// 托盘缺省开启（用户裁决：start 默认带托盘，--no-tray 显式关闭）。
// 断言面=网关子进程真实 argv（ps 实证），与 e2e 36h 同法。
function gatewayArgsOf(pid) {
  const r = spawnSync('ps', ['-o', 'args=', '-p', String(pid)], { encoding: 'utf8' });
  return r.status === 0 ? r.stdout.trim() : '';
}

test('test_tray_default_on_and_no_tray_opt_out', async () => {
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  for (const [label, cliArgs, wantTray] of [
    ['缺省', [], true],
    ['--tray（旧形式仍接受）', ['--tray'], true],
    ['--no-tray', ['--no-tray'], false],
  ]) {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-tray-'));
    const root = path.join(tmp, 'root');
    const port = String(9300 + Math.floor(Math.random() * 300));
    try {
      const started = runCli(['start', '--port', port, '--root', root, ...cliArgs], { ...devEnv() });
      assert.equal(started.status, 0, `${label}: stderr=${started.stderr}`);
      const pid = JSON.parse(started.stdout).pid;
      const args = gatewayArgsOf(pid);
      assert.ok(args, `${label}: 网关子进程 ${pid} 不可见`);
      assert.equal(args.includes('--tray'), wantTray, `${label}: argv=${args}`);
      assert.ok(!args.includes('--no-tray'), `${label}: --no-tray 不应透传给网关`);
    } finally {
      runCli(['stop', '--root', root]);
      fs.rmSync(tmp, { recursive: true, force: true });
    }
  }
});

// 终审 I16：出货 bin 必须放行 init 与 config 子命令（python 侧同名子命令的
// 直通——stdio 继承、退出码透传）。config diff exit 0（无漂移）/ 1（有漂移）。
test('test_init_and_config_subcommands_passthrough', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-cfg-'));
  const root = path.join(tmp, 'root');
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  // 对准当前源码（开发树 vendor 快照滞后于分支代码；出货物仍 vendor 优先）
  const env = { ATLASFABRIC_PYTHON: py,
                ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway') };
  try {
    const init = runCli(['init', '--root', root], env);
    assert.equal(init.status, 0, `stderr=${init.stderr}`);
    const j = JSON.parse(init.stdout);
    assert.equal(j.ok, true);
    assert.ok(fs.existsSync(path.join(root, 'config', 'profiles.json')));

    const diff = runCli(['config', 'diff', '--root', root], env);
    assert.equal(diff.status, 0, `stderr=${diff.stderr} stdout=${diff.stdout}`);
    assert.equal(JSON.parse(diff.stdout).drift.length, 0);

    // 未知字段 → 升级漂移 exit 1（透传 python 退出码，不吞）
    const profPath = path.join(root, 'config', 'profiles.json');
    const prof = JSON.parse(fs.readFileSync(profPath, 'utf8'));
    prof.profiles.legacy = { kind: 'cloud', models: ['m'], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: 'user', note: '', legacy_field: 1 };
    fs.writeFileSync(profPath, JSON.stringify(prof), 'utf8');
    const drift = runCli(['config', 'diff', '--root', root], env);
    assert.equal(drift.status, 1, `stderr=${drift.stderr} stdout=${drift.stdout}`);
    assert.match(drift.stdout, /legacy_field/);

    // help 面可达（CLI 配置文档入口）
    const help = runCli(['config', '--help'], env);
    assert.equal(help.status, 0);
    assert.match(help.stdout, /export/);
    assert.match(help.stdout, /profiles\.json/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('test_version_alignment_package_gateway', () => {
  // 终审 I17：npm 包版本与网关 __version__ 单一对齐（发布链以 package.json 为准）。
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));
  const initPy = fs.readFileSync(
    path.join(__dirname, '..', 'gateway', 'atlasfabric_gateway', '__init__.py'), 'utf8');
  const m = initPy.match(/__version__\s*=\s*"([^"]+)"/);
  assert.ok(m, `gateway __version__ not found: ${initPy.slice(0, 120)}`);
  assert.equal(m[1], pkg.version,
    `gateway __version__ ${m[1]} != package.json ${pkg.version}`);
  // 硬规则：0.1.x 只升 patch 位（次/主位冻结）
  assert.match(pkg.version, /^0\.1\.\d+$/);
});

// 块12 O6 S5：出货 bin 必须放行 tray 与 open 子命令（S3 托盘伴侣 CLI 面——
// python 侧同名子命令直通）。Linux 无头静默退出，macOS 在助手缺席时
// 输出降级信息。open 经 BROWSER=/bin/true 消费 URL。
test('test_tray_and_open_subcommands_passthrough', () => {
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-tray-'));
  const env = { ATLASFABRIC_PYTHON: py,
                ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway'),
                ATLASFABRIC_TRAY_HELPER: path.join(tmp, 'missing-helper'),
                DISPLAY: '', WAYLAND_DISPLAY: '' };
  try {
    const tray = runCli(['tray', '--root', path.join(tmp, 'root')], env);
    assert.equal(tray.status, 0, `stderr=${tray.stderr} stdout=${tray.stdout}`);
    if (process.platform === 'linux') {
      assert.equal(tray.stdout.trim(), '', 'Linux 无头 tray 应零输出');
    } else {
      const result = JSON.parse(tray.stdout);
      assert.equal(result.ok, true);
      assert.match(result.detail, /平台助手缺席/);
    }

    const open = runCli(['open', '--root', path.join(tmp, 'root'), '--port', '59999'],
                        { ...env, BROWSER: '/bin/true' });
    assert.equal(open.status, 0, `stderr=${open.stderr} stdout=${open.stdout}`);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

// 安全评审波第十二批 #2（HIGH）：`python -m` 默认前置 CWD 至 sys.path[0]——
// 用户在含阴影 atlasfabric_gateway/ 包的目录调 CLI ⇒ 阴影包胜出（任意代码
// 执行）。硬化=spawn env 增 PYTHONSAFEPATH: '1'（Python ≥3.11 去 CWD 前置；
// PYTHONPATH=gwDir 注入不受影响）。测试：阴影包带 canary（真包被加载则
// canary 不现身）；红=阴影胜出（rc 42+canary），绿=真包加载（无头 rc 0）。
test('test_shadow_cwd_package_never_wins', () => {
  const py = resolveDevPython();
  assert.ok(py, 'dev python not found (ATLASFABRIC_PYTHON or uv 3.11)');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-shadow-'));
  const shadowDir = path.join(tmp, 'shadow', 'atlasfabric_gateway');
  fs.mkdirSync(shadowDir, { recursive: true });
  const canary = path.join(tmp, 'canary.txt');
  fs.writeFileSync(path.join(shadowDir, '__init__.py'),
                   `open(${JSON.stringify(canary)}, 'w').write('SHADOW-RAN')\n`);
  const env = { ATLASFABRIC_PYTHON: py,
                ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway'),
                DISPLAY: '', WAYLAND_DISPLAY: '' };
  try {
    const r = spawnSync(process.execPath, [CLI, 'tray',
                        '--root', path.join(tmp, 'root')],
                        { encoding: 'utf8', timeout: 40000,
                          cwd: path.join(tmp, 'shadow'), env: { ...process.env, ...env } });
    assert.equal(r.status, 0, `stderr=${r.stderr} stdout=${r.stdout}`);
    assert.ok(!fs.existsSync(canary),
              `阴影包被执行（canary 在场）——PYTHONSAFEPATH 未生效: stderr=${r.stderr}`);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});


test('upgrade check reports the old version when gateway lacks discovery', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-old-gateway-'));
  const server = http.createServer((req, res) => {
    if (req.url === '/api/status') {
      res.setHeader('Content-Type', 'application/json');
      res.end(JSON.stringify({ root, version: '0.1.49' }));
    } else {
      res.writeHead(404).end();
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  try {
    const port = server.address().port;
    fs.writeFileSync(path.join(root, 'gateway.lock'), JSON.stringify({ pid: process.pid, port }));
    const { stdout } = await promisify(execFile)(process.execPath,
      [CLI, 'upgrade', 'check', '--root', root], { timeout: 15000 });
    const status = JSON.parse(stdout);
    assert.equal(status.installed, require('../package.json').version);
    assert.equal(status.running, '0.1.49');
    assert.equal(status.runtime, null);
    assert.equal(status.restart_required, true);
    assert.equal(status.eligible, false);
  } finally {
    await new Promise((resolve) => server.close(resolve));
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// Q04 T4（D3）：cmdStatus 引擎摘要投影契约——/api/engines 开放读面子集
// （id/ownership/health/spec_match；无新增门禁）；best-effort（引擎读失败
// engines=null 不影响网关级 state 语义）。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawn } = require('node:child_process');
const http = require('node:http');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CLI = path.join(__dirname, 'atlasfabric.cjs');

// 异步 spawn（非 spawnSync）：桩服务器与本测试同进程——同步等待会阻塞
// 事件循环令桩无法应答（backlog 挂死→CLI fetch 2s 超时，假 "stopped"）。
function runCli(args) {
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [CLI, ...args], { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { err += d; });
    p.on('close', (code) => resolve({ status: code, stdout: out, stderr: err }));
  });
}

function makeStubServer(enginesPayload, enginesOk = true) {
  return http.createServer((req, res) => {
    res.setHeader('content-type', 'application/json');
    if (req.url === '/api/status') {
      res.end(JSON.stringify({ gateway: 'ok' }));
    } else if (req.url === '/api/engines') {
      if (!enginesOk) { res.statusCode = 500; res.end(JSON.stringify({ error: 'boom' })); return; }
      res.end(JSON.stringify(enginesPayload));
    } else {
      res.statusCode = 404;
      res.end();
    }
  });
}

async function withLockAndServer(t, enginesPayload, enginesOk = true) {
  const srv = makeStubServer(enginesPayload, enginesOk);
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const port = srv.address().port;
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-status-'));
  // gateway.lock：pid=本测试进程（活），port=桩端口
  fs.writeFileSync(path.join(tmp, 'gateway.lock'),
                   JSON.stringify({ pid: process.pid, port }));
  return { srv, port, tmp,
    cleanup() { srv.close(); fs.rmSync(tmp, { recursive: true, force: true }); } };
}

test('test_status_includes_engines_summary', async (t) => {
  const ctx = await withLockAndServer(t, {
    engines: {
      e1: { ownership: 'owned', health: 'healthy', spec_match: 'match' },
      e2: { ownership: 'stopped', health: null, spec_match: 'unknown' },
    },
    switch_target: null,
  });
  try {
    const r = await runCli(['status', '--root', ctx.tmp]);
    assert.equal(r.status, 0, r.stderr);
    const out = JSON.parse(r.stdout.trim());
    assert.equal(out.state, 'running');
    // Q04 D3：引擎摘要投影（排序稳定=键序；id/ownership/health/spec_match）
    assert.deepEqual(out.engines, [
      { id: 'e1', ownership: 'owned', health: 'healthy', spec_match: 'match' },
      { id: 'e2', ownership: 'stopped', health: null, spec_match: 'unknown' },
    ]);
  } finally { ctx.cleanup(); }
});

test('test_status_engines_read_failure_best_effort_null', async (t) => {
  const ctx = await withLockAndServer(t, { engines: {} }, false);
  try {
    const r = await runCli(['status', '--root', ctx.tmp]);
    assert.equal(r.status, 0, r.stderr);
    const out = JSON.parse(r.stdout.trim());
    assert.equal(out.state, 'running');   // 网关级语义不受引擎读失败影响
    assert.equal(out.engines, null);      // best-effort：如实 null
  } finally { ctx.cleanup(); }
});

test('test_doctor_network_distinguishes_shell_saved_and_unknown_instance_zero_secret', async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'af-doc-net-'));
  try {
    fs.writeFileSync(path.join(tmp, 'network.json'), JSON.stringify({
      schema_version: 1,
      revision: 2,
      proxy: { mode: 'manual', https: 'http://corp-proxy.example.test:8080', credential_ref: 'proxies/c1' },
      providers: { p1: { proxy_mode: 'direct' } },
    }));
    const r = await new Promise((resolve) => {
      const p = spawn(process.execPath, [CLI, 'doctor', '--root', tmp], {
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
          ...process.env,
          ATLASFABRIC_PROXY_MODE: 'environment',
          HTTPS_PROXY: 'http://alice:SYNTHETIC-DOCTOR-SECRET-42@env-proxy.example.test:3128',
        },
      });
      let out = '', err = '';
      p.stdout.on('data', (d) => { out += d; });
      p.stderr.on('data', (d) => { err += d; });
      p.on('close', (code) => resolve({ status: code, stdout: out, stderr: err }));
    });
    assert.equal(r.status, 0, r.stderr);
    assert.ok(!r.stdout.includes('SYNTHETIC-DOCTOR-SECRET-42'), 'doctor MUST redact proxy credentials');
    const j = JSON.parse(r.stdout);
    assert.equal(j.network.current_shell_env.proxy_mode, 'environment');
    assert.equal(j.network.current_shell_env.https_proxy, 'http://env-proxy.example.test:3128');
    assert.equal(j.network.saved_config.mode, 'manual');
    assert.equal(j.network.saved_config.revision, 2);
    assert.equal(j.network.running_instance.state, 'unknown');
    assert.equal(j.network.running_instance.reason, 'gateway_not_running');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

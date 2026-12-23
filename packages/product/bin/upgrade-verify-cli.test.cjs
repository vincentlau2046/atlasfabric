'use strict';
// T-09 · U3 D3——CLI 客户端复核：`atlasfabric upgrade verify --job <id>`
//   默认（synthetic）：healthz + /api/status 版本对 + pools dry-run（零副作用
//   选择函数）——零外部模型调用，业务恢复即通过；
//   --real：授权面（单次消费）→ 本实例 /v1 短请求（无工具、max_tokens 1）→
//   结果回写。stdout=结果 JSON（诊断全走 stderr，不污染 JSON）；退出码
//   0=ok / 3=待复核（rate_limited|timeout|failed|unknown）/ 4=授权拒绝 / 1=fatal。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { spawn } = require('node:child_process');
const http = require('node:http');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const CLI = path.join(__dirname, 'atlasfabric.cjs');
const JOB = '1234567890abcdef';

function runCli(args, env = {}) {
  return new Promise((resolve) => {
    const p = spawn(process.execPath, [CLI, ...args], {
      stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, ...env },
    });
    let out = '', err = '';
    p.stdout.on('data', (d) => { out += d; });
    p.stderr.on('data', (d) => { err += d; });
    p.on('close', (code) => resolve({ status: code, stdout: out, stderr: err }));
  });
}

// 桩网关：管理面（healthz/status/dry-run/verify 面）+ 可编程 /v1 行为
function stubGateway({ infer }) {
  return http.createServer((req, res) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => {
      const body = Buffer.concat(chunks).toString();
      const reply = (code, obj) => {
        res.setHeader('content-type', 'application/json');
        res.statusCode = code;
        res.end(JSON.stringify(obj));
      };
      if (req.url.startsWith('/admin/instance/proof')) {
        // 受管实例挑战应答：HMAC(nonce, token)——token='tok'
        const nonce = new URL(req.url, 'http://x').searchParams.get('nonce');
        const { createHmac } = require('node:crypto');
        return reply(200, { proof: createHmac('sha256', 'tok').update(String(nonce)).digest('hex') });
      }
      if (req.url === '/healthz') return reply(200, { ok: true });
      if (req.url === '/api/status') return reply(200, { version: '0.1.53', root: stubGateway.root });
      if (req.url === '/admin/pools/dry-run') return reply(200, { chosen: null, reason: 'no_route' });
      if (req.url === '/admin/upgrade/verify' && req.method === 'POST') {
        const parsed = JSON.parse(body || '{}');
        if (parsed.mode === 'synthetic') return reply(200, { grant: `syn-${JOB.slice(0, 8)}` });
        // real：目录账本语义由网关侧实现；桩内用文件模拟单次消费
        const marker = path.join(stubGateway.root, 'verify-flag');
        if (fs.existsSync(marker)) return reply(409, { error: 'verify_already_consumed', detail: '已发起且结果未知（待复核）——按 D3 禁止自动补发' });
        fs.mkdirSync(stubGateway.root, { recursive: true });
        fs.writeFileSync(marker, '1');
        return reply(200, { grant: `real-${JOB.slice(0, 8)}` });
      }
      if (req.url === '/admin/upgrade/verify/outcome' && req.method === 'POST') {
        return reply(200, { job_id: JOB, outcome: JSON.parse(body || '{}').outcome ?? null });
      }
      if (req.url === '/v1/chat/completions' && req.method === 'POST') return infer(res, reply, body);
      reply(404, {});
    });
  });
}

function withStub(opts, fn) {
  return new Promise((resolve, reject) => {
    const srv = stubGateway(opts);
    stubGateway.root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-vcli-'));
    srv.listen(0, '127.0.0.1', async () => {
      const port = srv.address().port;
      const root = stubGateway.root;
      fs.writeFileSync(path.join(root, 'gateway.lock'),
        JSON.stringify({ pid: process.pid, port, token: 'tok' }));
      fs.writeFileSync(path.join(root, 'launcher.json'),
        JSON.stringify({ pid: process.pid, port, token: 'tok' }));
      fs.mkdirSync(path.join(root, 'upgrade-jobs'), { recursive: true });
      fs.writeFileSync(path.join(root, 'upgrade-jobs', `job-${JOB}.json`),
        JSON.stringify({ jobId: JOB, state: 'succeeded', steps: [], createdAt: 1,
          source: { version: '0.1.52' }, target: { version: '0.1.53' } }));
      try { resolve(await fn({ port, root })); } catch (e) { reject(e); } finally {
        srv.close(); fs.rmSync(root, { recursive: true, force: true });
      }
    });
  });
}

test('synthetic 缺省验证：零外部调用面三检通过 → exit 0 + JSON stdout', async () => {
  await withStub({}, async ({ root }) => {
    const r = await runCli(['upgrade', 'verify', '--job', JOB, '--root', root]);
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    const parsed = JSON.parse(r.stdout); // stdout 必须是纯 JSON（诊断在 stderr）
    assert.equal(parsed.mode, 'synthetic');
    assert.equal(parsed.outcome, 'ok');
    assert.equal(parsed.checks.status_version, '0.1.53');
    assert.equal(parsed.checks.external_calls, 0);
  });
});

test('real 显式验证：授权消费 → 精确短请求 → 结果回写 ok', async () => {
  await withStub({
    infer: (res, reply, body) => {
      const parsed = JSON.parse(body);
      // D3 纪律：无工具、max_tokens 1、单条用户消息
      assert.equal(parsed.max_tokens, 1);
      assert.equal(parsed.tools, undefined);
      assert.equal(parsed.messages.length, 1);
      reply(200, { id: 'chatcmpl-x', choices: [{ message: { content: 'pong' } }] });
    },
  }, async ({ root }) => {
    const r = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root], { ATLASFABRIC_VERIFY_KEY: 'sk-af-verify' });
    assert.equal(r.status, 0, `stderr=${r.stderr}`);
    const parsed = JSON.parse(r.stdout);
    assert.equal(parsed.mode, 'real');
    assert.equal(parsed.outcome, 'ok');
    assert.equal(parsed.reply, 'pong');
    assert.equal(parsed.request_id, 'chatcmpl-x');
  });
});

test('real 二次授权拒绝：exit 4 + 待复核指引在 stderr', async () => {
  await withStub({
    infer: (res, reply) => reply(200, { id: 'chatcmpl-y', choices: [{ message: { content: 'pong' } }] }),
  }, async ({ root }) => {
    const first = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root], { ATLASFABRIC_VERIFY_KEY: 'k' });
    assert.equal(first.status, 0);
    const second = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root], { ATLASFABRIC_VERIFY_KEY: 'k' });
    assert.equal(second.status, 4);
    assert.match(second.stderr, /授权已消费|待复核/u);
  });
});

test('real 429：outcome=rate_limited 待复核 exit 3，不回退不补发', async () => {
  await withStub({ infer: (res, reply) => reply(429, { error: { message: 'rate limited' } }) },
    async ({ root }) => {
      const r = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
        '--root', root], { ATLASFABRIC_VERIFY_KEY: 'k' });
      assert.equal(r.status, 3, `stderr=${r.stderr}`);
      const parsed = JSON.parse(r.stdout);
      assert.equal(parsed.outcome, 'rate_limited');
      assert.equal(parsed.retry, false);
    });
});

test('real 超时：outcome=timeout 待复核 exit 3', async () => {
  await withStub({
    infer: (res) => { /* 不应答——触发客户端超时（verify CLI 超时 2s 可注入） */ },
  }, async ({ root }) => {
    const r = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root, '--timeout-ms', '800'], { ATLASFABRIC_VERIFY_KEY: 'k' });
    assert.equal(r.status, 3, `stderr=${r.stderr}`);
    const parsed = JSON.parse(r.stdout);
    assert.equal(parsed.outcome, 'timeout');
  });
});

test('陈旧锁/端口复用冒充：归属核验 fail-closed，密钥零出站', async () => {
  // 冒充者占据 gateway.lock 记录的端口，但 /api/status.root 指向别处
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'af-vstale-'));
  let sawAuth = null;
  const impostor = http.createServer((req, res) => {
    if (req.url === '/api/status') {
      sawAuth = req.headers.authorization ?? null; // 冒充者不应收到任何凭据
      res.setHeader('content-type', 'application/json');
      res.end(JSON.stringify({ version: '0.1.53', root: '/somewhere/else' }));
      return;
    }
    res.statusCode = 200; res.setHeader('content-type', 'application/json'); res.end('{}');
  });
  try {
    await new Promise((r) => impostor.listen(0, '127.0.0.1', r));
    const port = impostor.address().port;
    fs.writeFileSync(path.join(root, 'gateway.lock'),
      JSON.stringify({ pid: process.pid, port, token: 'tok' }));
    fs.writeFileSync(path.join(root, 'launcher.json'),
      JSON.stringify({ pid: process.pid, port, token: 'tok' }));
    fs.mkdirSync(path.join(root, 'upgrade-jobs'), { recursive: true });
    fs.writeFileSync(path.join(root, 'upgrade-jobs', `job-${JOB}.json`),
      JSON.stringify({ jobId: JOB, state: 'succeeded', steps: [], createdAt: 1,
        source: { version: '0.1.52' }, target: { version: '0.1.53' } }));
    const r = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root], { ATLASFABRIC_VERIFY_KEY: 'sk-af-secret-value' });
    assert.equal(r.status, 1);
    assert.match(r.stderr, /身份挑战失败|归属不明|归属核验失败/u);
    assert.equal(sawAuth, null, '冒充者不得收到 Authorization 头');
  } finally { impostor.close(); fs.rmSync(root, { recursive: true, force: true }); }
});

test('上游错误回显凭据形态串：stdout/stderr/账本全 [REDACTED]', async () => {
  const secretEcho = 'oops your key sk-af-verify-secret-9x was rejected';
  await withStub({
    infer: (res, reply) => reply(500, { error: { message: secretEcho } }),
  }, async ({ root }) => {
    const r = await runCli(['upgrade', 'verify', '--job', JOB, '--real', '--model', 'm1',
      '--root', root], { ATLASFABRIC_VERIFY_KEY: 'sk-af-verify-secret-9x' });
    assert.equal(r.status, 3);
    assert.equal(r.stdout.includes('sk-af-verify-secret'), false, 'stdout 无凭据');
    assert.equal(r.stderr.includes('sk-af-verify-secret'), false, 'stderr 无凭据');
    assert.equal(r.stdout.includes('[REDACTED]'), true, '脱敏标记在场');
    const parsed = JSON.parse(r.stdout);
    assert.equal(parsed.outcome, 'failed');
    assert.equal(parsed.detail.includes('[REDACTED]'), true);
  });
});

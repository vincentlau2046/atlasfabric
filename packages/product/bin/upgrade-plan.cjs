'use strict';

const { createHash, randomUUID } = require('node:crypto');
const path = require('node:path');

const PLAN_TTL_MS = 15 * 60 * 1000;
const SUPPORTED_PLATFORMS = new Set(['darwin-arm64', 'linux-x64', 'win32-x64']);

function patch(version) {
  const match = typeof version === 'string' && /^0\.1\.(0|[1-9]\d{0,8})$/.exec(version);
  if (!match) throw new Error('升级计划仅支持 0.1.x 正式版本');
  return Number(match[1]);
}

function digest(value) {
  return createHash('sha256').update(value).digest('hex');
}

function evidence(observed) {
  const { sourceVersion, targetVersion, sourceSha256, targetSha256,
    platform, prefix, root, instance } = observed;
  if (patch(targetVersion) <= patch(sourceVersion)) throw new Error('目标版本必须高于当前版本');
  if (![sourceSha256, targetSha256].every((value) => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value))) {
    throw new Error('缺少有效的新旧制品 SHA256');
  }
  if (!SUPPORTED_PLATFORMS.has(platform)) throw new Error('升级执行器尚未支持该平台');
  if (![prefix, root].every((value) => typeof value === 'string' && path.isAbsolute(value) && path.resolve(value) === value)) {
    throw new Error('安装前缀与数据根必须是规范的绝对路径');
  }
  if (!instance || !Number.isSafeInteger(instance.pid) || instance.pid <= 0 ||
      !Number.isSafeInteger(instance.port) || instance.port < 1 || instance.port > 65535 ||
      typeof instance.token !== 'string' || !instance.token) {
    throw new Error('缺少可验证的运行实例归属');
  }
  return {
    sourceVersion, targetVersion, sourceSha256, targetSha256, platform, prefix, root,
    instance: { pid: instance.pid, port: instance.port, tokenDigest: digest(instance.token) },
  };
}

function createPlan(observed, now = Date.now()) {
  const facts = evidence(observed);
  const nonce = randomUUID();
  const expiresAt = now + PLAN_TTL_MS;
  const id = digest(JSON.stringify({ facts, nonce, expiresAt }));
  return { id, nonce, expiresAt, facts };
}

function verifyConfirmation(plan, confirmation, observed, now = Date.now()) {
  if (!plan || typeof confirmation !== 'string' || plan.id !== confirmation ||
      !Number.isFinite(plan.expiresAt) || now >= plan.expiresAt) return false;
  try {
    const facts = evidence(observed);
    return digest(JSON.stringify({ facts, nonce: plan.nonce, expiresAt: plan.expiresAt })) === confirmation;
  } catch {
    return false;
  }
}

module.exports = { createPlan, verifyConfirmation };

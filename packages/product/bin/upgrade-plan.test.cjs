'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { createPlan, verifyConfirmation } = require('./upgrade-plan.cjs');

const observed = {
  sourceVersion: '0.1.50', targetVersion: '0.1.51',
  sourceSha256: '1'.repeat(64), targetSha256: '2'.repeat(64),
  platform: 'darwin-arm64', prefix: '/tmp/example-prefix', root: '/tmp/example-root',
  instance: { pid: 1234, port: 9200, token: 'synthetic-token' },
};
const now = 1000;

test('confirmation binds the exact observed source, target, storage and instance', () => {
  const plan = createPlan(observed, now);
  assert.equal(verifyConfirmation(plan, plan.id, observed, now + 1), true);
  for (const changed of [
    { targetSha256: '3'.repeat(64) },
    { sourceVersion: '0.1.49' },
    { root: '/tmp/other-root' },
    { instance: { ...observed.instance, token: 'another-instance' } },
  ]) {
    assert.equal(verifyConfirmation(plan, plan.id, { ...observed, ...changed }, now + 1), false);
  }
  assert.equal(verifyConfirmation(plan, 'unconfirmed', observed, now + 1), false);
  assert.equal(verifyConfirmation(plan, plan.id, observed, plan.expiresAt), false);
  assert.equal(JSON.stringify(plan).includes(observed.instance.token), false);
});

test('planning rejects downgrade, prerelease and incomplete artifact or instance evidence', () => {
  for (const changed of [
    { targetVersion: '0.1.49' },
    { targetVersion: '0.1.51-rc.1' },
    { sourceSha256: null },
    { prefix: 'relative' },
    { instance: { ...observed.instance, token: '' } },
  ]) {
    assert.throws(() => createPlan({ ...observed, ...changed }, now));
  }
});

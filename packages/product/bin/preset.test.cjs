'use strict';
const { describe, it } = require('node:test');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const os = require('node:os');
const path = require('node:path');

const CLI = path.resolve(__dirname, 'atlasfabric.cjs');

function resolveDevPython() {
  if (process.env.ATLASFABRIC_PYTHON) return process.env.ATLASFABRIC_PYTHON;
  for (const [cmd, args] of [
    ['uv', ['python', 'find', '3.11']],
    [path.join(os.homedir(), '.local', 'bin', 'uv'), ['python', 'find', '3.11']],
    ['uv', ['python', 'find', '3.12']],
    ['python3', ['-c', 'import sys; assert sys.version_info >= (3, 11); print(sys.executable)']],
  ]) {
    const r = spawnSync(cmd, args, { encoding: 'utf8' });
    if (r.status === 0 && r.stdout && r.stdout.trim()) return r.stdout.trim();
  }
  return 'python3';
}

describe('atlasfabric preset CLI passthrough', () => {
  it('routes preset list --json and preset validate --json through python gateway', () => {
    const env = {
      ...process.env,
      ATLASFABRIC_PYTHON: resolveDevPython(),
      ATLASFABRIC_GATEWAY_DIR: path.join(__dirname, '..', 'gateway'),
    };
    const rList = spawnSync(process.execPath, [CLI, 'preset', 'list', '--json'], {
      env,
      encoding: 'utf8',
    });
    assert.equal(rList.status, 0, `preset list failed: ${rList.stderr}`);
    const parsed = JSON.parse(rList.stdout);
    assert.equal(parsed.schema_version, 1);
    assert.equal(parsed.presets.length, 8);

    const rVal = spawnSync(process.execPath, [CLI, 'preset', 'validate', '--json'], {
      env,
      encoding: 'utf8',
    });
    assert.equal(rVal.status, 0, `preset validate failed: ${rVal.stderr}`);
    assert.equal(JSON.parse(rVal.stdout).ok, true);
  });
});

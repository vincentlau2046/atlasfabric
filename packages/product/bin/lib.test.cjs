// 启动器纯函数契约（实施计划 Task 4）：平台映射与子进程参数构造。
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const { pickRuntime, buildStartArgs } = require('./lib.cjs');

test('test_pick_runtime_known_platforms', () => {
  assert.equal(pickRuntime('darwin', 'arm64'), 'atlasfabric-runtime-darwin-arm64');
  assert.equal(pickRuntime('linux', 'x64'), 'atlasfabric-runtime-linux-x64');
});

test('test_pick_runtime_unknown_errors', () => {
  assert.throws(() => pickRuntime('win32', 'x64'), /win32\/x64/);
  assert.throws(() => pickRuntime('darwin', 'x64'), /darwin\/x64/);
  assert.throws(() => pickRuntime('linux', 'arm64'), /linux\/arm64/);
});

test('test_build_start_args', () => {
  assert.deepEqual(
    buildStartArgs({ root: '/tmp/r', host: '127.0.0.1', port: 9200 }),
    ['-m', 'atlasfabric_gateway', '--root', '/tmp/r', '--host', '127.0.0.1', '--port', '9200'],
  );
});

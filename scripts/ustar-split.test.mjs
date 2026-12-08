// ustar name/prefix 拆分纯函数回归（发布链修复 0.1.9：vendor 内嵌网关源新增
// config_templates/ 使最长路径 106 字符，旧实现 lastIndexOf("/", len-100) 的
// 搜索窗口排除了窗口外的唯一合法切点 → 误报「路径过长无法 ustar 编码」）。
// 规则：rel ≤100 不拆；否则取最后一条满足 name ≤100 且 prefix ≤155 的「/」切点；
// 无合法切点（总长超 256 或无可用边界）→ null（调用方 fail）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { ustarSplit } from "./ustar-split.mjs";

test("short path is not split", () => {
  const rel = "package/bin/atlasfabric.cjs";
  assert.deepEqual(ustarSplit(rel), { prefix: "", name: rel });
});

test("exactly 100 chars is not split", () => {
  const p100 = "package/" + "b".repeat(92);
  assert.equal(p100.length, 100);
  assert.deepEqual(ustarSplit(p100), { prefix: "", name: p100 });
});

test("0.1.9 regression: 106-char vendor config_templates path splits at last slash", () => {
  const rel =
    "package/vendor/atlasfabric-runtime-darwin-arm64/gateway/atlasfabric_gateway/config_templates/bindings.json";
  assert.equal(rel.length, 106);
  const r = ustarSplit(rel);
  assert.ok(r, "合法切点存在，不应返回 null");
  assert.equal(r.prefix + "/" + r.name, rel);
  assert.ok(r.name.length <= 100, `name ${r.name.length} ≤ 100`);
  assert.ok(r.prefix.length <= 155, `prefix ${r.prefix.length} ≤ 155`);
  assert.ok(r.prefix.endsWith("config_templates"));
  assert.equal(r.name, "bindings.json");
});

test("prefers the last valid slash when the final segment alone fits", () => {
  const rel = "package/vendor/rt/gateway/atlasfabric_gateway/" + "m".repeat(40) + "/" + "f".repeat(20);
  const r = ustarSplit(rel);
  assert.equal(r.prefix + "/" + r.name, rel);
  assert.equal(r.prefix.length, rel.lastIndexOf("/"), "切点取最后一条「/」");
  assert.equal(r.name, "f".repeat(20));
});

test("walks back past long prefixes (prefix > 155) to a valid cut", () => {
  // 前缀构造 >155，末段 ≤100：最后一个「/」的 prefix 超限，须回退到更早切点
  const deep = "d/".repeat(80); // 160 字符前缀区
  const rel = "package/" + deep + "g/" + "f".repeat(30);
  const r = ustarSplit(rel);
  assert.ok(r, "应回退到合法切点");
  assert.equal(r.prefix + "/" + r.name, rel);
  assert.ok(r.prefix.length <= 155 && r.name.length <= 100);
});

test("returns null when no valid split exists", () => {
  // 单段超长：没有任何「/」可切
  const rel = "package/" + "x".repeat(200);
  assert.equal(ustarSplit(rel), null);
  // name 无法 ≤100：仅一个切点且其后段超长
  const rel2 = "package/dir/" + "y".repeat(150);
  assert.equal(ustarSplit(rel2), null);
});

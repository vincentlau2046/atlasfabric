// 块4 T7（R8）：/admin/pools* 类型化客户端——AF 原生池域（区别于 slot-11
// 的 IF 宿主 model-pools）。CAS 裁决形：200 ok{revision} / 409
// revision_conflict{current_revision} / 400 invalid_config{issues} / 其他。
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  catalogKeysOf,
  dryRunPool,
  fetchPoolsCatalog,
  fetchPoolsView,
  localCatalogEntries,
  updatePools,
  HINT_CLICKABLE_ACTIONS,
  parseDryRunHint,
} from "./pools";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("pools api client", () => {
  it("fetchPoolsView 透传 GET /admin/pools", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
      instance: "inst", config_version: "cfg-i-p1-b1-k1-o0", revision: 3,
      pools: { "fabric-a": { enabled: true, strategy: "priority_failover",
                             allowed_locations: ["cloud"], allow_cross_location: false,
                             max_attempts: 3, deadline_ms: 60000, candidates: [] } },
    })));
    const view = await fetchPoolsView();
    expect(view.revision).toBe(3);
    expect(view.pools["fabric-a"].strategy).toBe("priority_failover");
  });

  it("updatePools PUT 带 expected_revision；200 → ok{revision}", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return jsonResponse({ revision: 4 });
    }));
    const v = await updatePools({ "fabric-a": { enabled: false } }, 3);
    expect(v).toEqual({ kind: "ok", revision: 4 });
    const body = JSON.parse(String(calls[0].init.body));
    expect(calls[0].init.method).toBe("PUT");
    expect(body.expected_revision).toBe(3);
    expect(body.pools["fabric-a"].enabled).toBe(false);
  });

  it("409 revision_conflict → conflict{currentRevision}", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "revision_conflict", current_revision: 7 }, 409)));
    const v = await updatePools({}, 3);
    expect(v).toEqual({ kind: "conflict", currentRevision: 7 });
  });

  it("400 invalid_config → invalid{issues}", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "invalid_config", issues: ["a: enabled 必须为 bool"] }, 400)));
    const v = await updatePools({}, 3);
    expect(v).toEqual({ kind: "invalid", error: "invalid_config",
                        issues: ["a: enabled 必须为 bool"] });
  });

  it("dryRunPool POST {pool, protocol}；决策表透传", async () => {
    const calls: Array<{ url: string; init: RequestInit }> = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return jsonResponse({ pool: "fabric-a",
                            decisions: [{ candidate_id: "c1", included: true,
                                          reason: "ok" }],
                            chosen: { id: "c1" }, error: null,
                            ordered: [], compatible_count: 1 });
    }));
    const { data } = await dryRunPool("fabric-a", "anthropic");
    expect(JSON.parse(String(calls[0].init.body))).toEqual(
      { pool: "fabric-a", protocol: "anthropic" });
    expect(data.decisions[0].reason).toBe("ok");
    expect(data.chosen).toEqual({ id: "c1" });
  });

  it("fetchPoolsCatalog 透传 /admin/pools/catalog 并兼容 engines / local 双键", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
      engines: [{ id: "atlasinfer-muse", models: ["muse-glimmer-1.5-30b-nvfp4"], pool_managed: true, task: "llm" }],
      cloud: [{ name: "prov", enabled: true, models: ["c1"], model_spec_ids: [] }],
    })));
    const cat = await fetchPoolsCatalog();
    expect(localCatalogEntries(cat)[0].id).toBe("atlasinfer-muse");
    expect(catalogKeysOf(cat)).toEqual([
      "local:atlasinfer-muse/muse-glimmer-1.5-30b-nvfp4",
      "cloud:prov/c1",
    ]);
    expect(cat?.cloud[0].name).toBe("prov");
  });
});

/* ── 0.1.69 Hint 首期（A03/A04 控制台半边）：dry-run decisions[].hint 的
 * 有界运行时校验 + 可点击动作登记（方案 §2 消费者降级语义）。 ── */
const HINT_VALID = {
  rule_id: "routing.local_not_ready",
  severity: "warning",
  subject: { kind: "pool_candidate", id: "c1", pool: "fabric-a" },
  evidence: {
    kind: "routing_preview", source: "pool_selector",
    reason_code: "local_not_ready", included: false,
    previewed_at: "2026-01-01T00:00:00Z", pool_revision: 7,
  },
  impact: "候选未进入本次预览",
  next_step: { action: "open_local_inference", label: "查看本地推理" },
};

describe("parseDryRunHint（0.1.69 Hint 有界校验）", () => {
  it("有效 hint 通过；未知但有界动作原样透传（可点性由动作表决定）", () => {
    const ok = parseDryRunHint(HINT_VALID, "c1", "fabric-a");
    expect(ok).not.toBeNull();
    expect(ok?.next_step.action).toBe("open_local_inference");
    const future = parseDryRunHint(
      { ...HINT_VALID,
        next_step: { action: "future_action", label: "未来动作" } },
      "c1", "fabric-a");
    expect(future?.next_step.action).toBe("future_action");
  });

  it("无 pool_revision：evidence 缺该键仍有效（修订缺源省略同形）", () => {
    const { pool_revision: _omit, ...rest } = HINT_VALID.evidence;
    const ok = parseDryRunHint({ ...HINT_VALID, evidence: rest }, "c1", "fabric-a");
    expect(ok?.evidence.pool_revision).toBeUndefined();
    expect(ok?.evidence.previewed_at).toBe("2026-01-01T00:00:00Z");
  });

  it("身份错绑 → null：subject.id ≠ 行 candidate_id / subject.pool ≠ 当前池", () => {
    expect(parseDryRunHint(
      { ...HINT_VALID, subject: { ...HINT_VALID.subject, id: "other" } },
      "c1", "fabric-a")).toBeNull();
    expect(parseDryRunHint(
      { ...HINT_VALID, subject: { ...HINT_VALID.subject, pool: "fabric-b" } },
      "c1", "fabric-a")).toBeNull();
  });

  it.each([
    ["非对象", "oops"],
    ["缺字段", {}],
    ["未知 rule_id", { ...HINT_VALID, rule_id: "other.rule" }],
    ["严重度越界", { ...HINT_VALID, severity: "urgent" }],
    ["subject.kind 错", { ...HINT_VALID,
      subject: { ...HINT_VALID.subject, kind: "pool" } }],
    ["evidence 非对象", { ...HINT_VALID, evidence: "nope" }],
    ["evidence.kind 错", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, kind: "other" } }],
    ["evidence.source 错", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, source: "guess" } }],
    ["evidence.reason_code 错", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, reason_code: "cooldown" } }],
    ["evidence.included 非false", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, included: true } }],
    ["pool_revision 负数", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, pool_revision: -1 } }],
    ["pool_revision 非整数", { ...HINT_VALID,
      evidence: { ...HINT_VALID.evidence, pool_revision: 1.5 } }],
    ["impact 空", { ...HINT_VALID, impact: "" }],
    ["next_step 缺 label", { ...HINT_VALID,
      next_step: { action: "open_local_inference" } }],
    ["未知扩展键", { ...HINT_VALID, extra: "x" }],
  ])("畸形降级 → null：%s", (_name, hint) => {
    expect(parseDryRunHint(hint, "c1", "fabric-a")).toBeNull();
  });

  it("字段长度守界：id/impact 128/512 可、129/513 拒（A04 超长字段）", () => {
    const ok = parseDryRunHint(
      { ...HINT_VALID, subject: { ...HINT_VALID.subject, id: "a".repeat(128) },
        impact: "x".repeat(512) },
      "a".repeat(128), "fabric-a");
    expect(ok).not.toBeNull();
    expect(parseDryRunHint(
      { ...HINT_VALID,
        subject: { ...HINT_VALID.subject, id: "a".repeat(129) } },
      "a".repeat(129), "fabric-a")).toBeNull();
    expect(parseDryRunHint(
      { ...HINT_VALID, impact: "x".repeat(513) }, "c1", "fabric-a")).toBeNull();
  });

  it("体积超 4096 字节 → null（A04 限额；守界内通过）", () => {
    // 守界内（每字段 ≤ 上限）：impact 400 CJK = 1200 字节 < 4096 → 有效
    const fat = { ...HINT_VALID, impact: "候".repeat(400) };
    expect(parseDryRunHint(fat, "c1", "fabric-a")).not.toBeNull();
    // 每字段全部守界但全多字节叠加：impact/label/action 512 CJK 各 1536 字节
    // + 固定字段 ≈ 5KB > 4096 → 字节预算整条降级（非长度检查拦截）
    const huge = {
      ...HINT_VALID,
      impact: "候".repeat(512),
      next_step: { action: "候".repeat(512), label: "候".repeat(512) },
    };
    expect(parseDryRunHint(huge, "c1", "fabric-a")).toBeNull();
  });

  it("A03 控制台半边：可点击动作集合 = {open_local_inference: #/local}", () => {
    expect(HINT_CLICKABLE_ACTIONS).toEqual({ open_local_inference: "#/local" });
  });

  it("A03/终审修复：原型链动作名不误判可点击（Object.prototype 旁路负例）", () => {
    for (const a of ["toString", "constructor", "valueOf", "hasOwnProperty"]) {
      expect(parseDryRunHint(
        { ...HINT_VALID, next_step: { action: a, label: "标签" } },
        "c1", "fabric-a")).not.toBeNull();
      expect(HINT_CLICKABLE_ACTIONS[a]).toBeUndefined();
    }
  });
});

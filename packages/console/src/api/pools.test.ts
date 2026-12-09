// 块4 T7（R8）：/admin/pools* 类型化客户端——AF 原生池域（区别于 slot-11
// 的 IF 宿主 model-pools）。CAS 裁决形：200 ok{revision} / 409
// revision_conflict{current_revision} / 400 invalid_config{issues} / 其他。
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  dryRunPool,
  fetchPoolsCatalog,
  fetchPoolsView,
  updatePools,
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

  it("fetchPoolsCatalog 透传 /admin/pools/catalog", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({
      local: [{ id: "e1", models: ["m1"] }],
      cloud: [{ name: "prov", enabled: true, models: ["c1"], model_spec_ids: [] }],
    })));
    const cat = await fetchPoolsCatalog();
    expect(cat?.local[0].id).toBe("e1");
    expect(cat?.cloud[0].name).toBe("prov");
  });
});

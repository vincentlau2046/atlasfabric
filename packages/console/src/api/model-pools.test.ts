/** 模型池类型化客户端测试（P2 槽位11 段2；契约源 = InferFabric api-spec
 * /admin/model-pools 族 11 操作，IF PR #166）。
 * 语义钉死 legacy model-pools.js：五端点合并快照（def/status 硬失败、
 * runtime/latency/events best-effort null）、目录派生键 'local:x'/'cloud:p/m'、
 * CAS verdict（409 revision_conflict → 冲突态 / 400 invalid_config → 业务错 /
 * 其他 HTTP → failed / 网络错 → network）、toggle 只发 {pool,enabled,
 * expected_revision}（绝不做客户端读改写）、update 未知字段保留。 */
import { afterEach, describe, expect, it, vi } from "vitest";
import type { components } from "./schema";
import {
  dryRunModelPool,
  fetchModelPoolsView,
  fetchPoolCatalog,
  fetchRoutingSnapshot,
  setModelPoolStrategy,
  toggleModelPool,
  updateModelPools,
  validateModelPools,
} from "./model-pools";

type ModelPoolsView = components["schemas"]["ModelPoolsView"];

afterEach(() => vi.unstubAllGlobals());

function okRes(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function poolView(name: string, target: string, kind: "local" | "cloud" = "local") {
  return {
    enabled: true,
    strategy: "priority_failover" as const,
    allowed_locations: ["local"],
    accept_declared: false,
    allow_cross_location: false,
    max_attempts: 2,
    deadline_ms: 60000,
    issues: [],
    candidates: [
      { id: `${name}-1`, priority: 1, kind, target, features: [], evidence: {} },
    ],
  };
}

describe("fetchModelPoolsView（共享读取层基点）", () => {
  it("GET /admin/model-pools → 类型化视图透传", async () => {
    const view = { revision: 7, pools: { a: poolView("a", "m1") }, configured: true };
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes(view));
    vi.stubGlobal("fetch", fetchMock);
    const d = await fetchModelPoolsView();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/admin/model-pools");
    expect(d.revision).toBe(7);
    expect(d.pools.a!.candidates[0]!.target).toBe("m1");
  });
});

describe("fetchRoutingSnapshot（五端点合并，legacy renderModelPools 拉取序）", () => {
  const def: ModelPoolsView = { revision: 3, pools: { a: poolView("a", "m1") }, configured: true };
  const status = {
    revision: 3,
    pools: {
      a: {
        enabled: true,
        issues: [],
        protocols: {
          openai: { chosen: "a-1", error: null, decisions: [] },
          anthropic: { chosen: null, error: "pool_disabled", decisions: [] },
        },
      },
    },
  };
  const runtime = { revision: 3, pools: { a: { candidates: [] } } };
  const latency = { pools: { a: { "a-1": [{ age_s: 1, wall_ts: 2, ttft_ms: 30, total_ms: 90 }] } } };
  const events = { pools: { a: [{ age_s: 5, wall_ts: 6, type: "cooldown", candidate_id: "a-1", target: "m1", reason: null }] } };

  it("五端点按 def/status/runtime/latency/events 序拉取并合并", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      const body = { "/admin/model-pools": def, "/admin/model-pools/status": status,
                     "/admin/model-pools/runtime": runtime, "/admin/model-pools/latency": latency,
                     "/admin/model-pools/events": events }[url];
      return okRes(body);
    });
    vi.stubGlobal("fetch", fetchMock);
    const snap = await fetchRoutingSnapshot();
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      "/admin/model-pools", "/admin/model-pools/status", "/admin/model-pools/runtime",
      "/admin/model-pools/latency", "/admin/model-pools/events",
    ]);
    expect(snap).not.toBeNull();   // 无 abort 钩子时快照恒成（段3评审 F1 签名）
    expect(snap!.def.revision).toBe(3);
    expect(snap!.status.pools.a!.protocols.openai.chosen).toBe("a-1");
    expect(snap!.runtime?.pools.a).toBeDefined();
    expect(snap!.latency?.pools.a?.["a-1"]).toHaveLength(1);
    expect(snap!.events?.pools.a).toHaveLength(1);
  });

  it("runtime/latency/events 失败 → best-effort null，不挡面板", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url === "/admin/model-pools") return okRes(def);
      if (url === "/admin/model-pools/status") return okRes(status);
      return new Response("boom", { status: 500 });
    }));
    const snap = await fetchRoutingSnapshot();
    expect(snap).not.toBeNull();   // 无 abort 钩子时快照恒成（段3评审 F1 签名）
    expect(snap!.runtime).toBeNull();
    expect(snap!.latency).toBeNull();
    expect(snap!.events).toBeNull();
    expect(snap!.def.revision).toBe(3);
  });

  it("def 失败 → 抛 ApiError（legacy 整页错误分支）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("denied", { status: 403 })));
    await expect(fetchRoutingSnapshot()).rejects.toMatchObject({ status: 403 });
  });

  it("status 失败 → 抛 ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) =>
      url === "/admin/model-pools" ? okRes(def) : new Response("", { status: 500 })));
    await expect(fetchRoutingSnapshot()).rejects.toMatchObject({ status: 500 });
  });
});

describe("fetchPoolCatalog（legacy fetchCatalog 派生形态）", () => {
  it("派生 localValues/cloudValues/index 键", async () => {
    const body = {
      local: [{ name: "m1", active: true, engine: "vllm", protocols: ["openai" as const], vision: false }],
      cloud: [{ provider: "prov", model_id: "m-2", protocols: ["openai" as const], vision: true, active: true }],
    };
    vi.stubGlobal("fetch", vi.fn(async () => okRes(body)));
    const cat = await fetchPoolCatalog();
    expect(cat?.localValues).toEqual(["local:m1"]);
    expect(cat?.cloudValues).toEqual(["cloud:prov/m-2"]);
    expect(cat?.index["local:m1"]).toMatchObject({ name: "m1" });
    expect(cat?.index["cloud:prov/m-2"]).toMatchObject({ provider: "prov" });
  });

  it("形态不符（local 非 Array）→ null；拉取失败 → null（不抛）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ local: null, cloud: [] })));
    expect(await fetchPoolCatalog()).toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 404 })));
    expect(await fetchPoolCatalog()).toBeNull();
  });
});

describe("toggleModelPool（legacy doMpToggle CAS 契约）", () => {
  it("POST body 只含 pool/enabled/expected_revision（不回传全量）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "updated", revision: 9, pool: "a", enabled: false }));
    vi.stubGlobal("fetch", fetchMock);
    const v = await toggleModelPool("a", false, 8);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/model-pools/toggle");
    expect(init!.method).toBe("POST");
    expect(JSON.parse(String(init!.body))).toEqual({ pool: "a", enabled: false, expected_revision: 8 });
    expect(v).toEqual({ kind: "ok", revision: 9 });
  });

  it("200 但 revision 缺失 → ok + revision:null（legacy 基点不推进）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "updated" })));
    expect(await toggleModelPool("a", true, 1)).toEqual({ kind: "ok", revision: null });
  });

  it("409 revision_conflict → 冲突态 + current_revision", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes(
      { error: "revision conflict", status: "revision_conflict", current_revision: 12 }, 409)));
    expect(await toggleModelPool("a", true, 8))
      .toEqual({ kind: "conflict", currentRevision: 12 });
  });

  it("403 → failed + error 字段人话；非 JSON body → HTTP 状态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "admin required" }), { status: 403 })));
    expect(await toggleModelPool("a", true, 8))
      .toEqual({ kind: "failed", error: "admin required", status: 403 });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("no", { status: 500 })));
    expect(await toggleModelPool("a", true, 8))
      .toEqual({ kind: "failed", error: "HTTP 500", status: 500 });
  });

  it("网络异常 → network verdict", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network down"); }));
    const v = await toggleModelPool("a", true, 8);
    expect(v.kind).toBe("network");
    expect((v as { message: string }).message).toContain("network down");
  });
});

describe("setModelPoolStrategy（WS2 回退路由开关）", () => {
  it("POST body {pool, strategy, expected_revision}；409 → 冲突态", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "updated", revision: 5, pool: "a", strategy: "first_only" }));
    vi.stubGlobal("fetch", fetchMock);
    const v = await setModelPoolStrategy("a", "first_only", 4);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/model-pools/strategy");
    expect(JSON.parse(String(init!.body))).toEqual({ pool: "a", strategy: "first_only", expected_revision: 4 });
    expect(v).toEqual({ kind: "ok", revision: 5 });
    vi.stubGlobal("fetch", vi.fn(async () => okRes(
      { error: "conflict", status: "revision_conflict", current_revision: 6 }, 409)));
    expect(await setModelPoolStrategy("a", "first_only", 4))
      .toEqual({ kind: "conflict", currentRevision: 6 });
  });
});

describe("updateModelPools（legacy doMpInlineApply CAS 契约）", () => {
  it("body = config 展开 + expected_revision 注入（未知字段保留）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "updated", revision: 4 }));
    vi.stubGlobal("fetch", fetchMock);
    const config = { schema_version: 1, pools: { a: { enabled: true } }, future_field: { x: 1 } };
    const v = await updateModelPools(config, 3);
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/model-pools");
    expect(init!.method).toBe("POST");
    expect(JSON.parse(String(init!.body))).toEqual({
      schema_version: 1, pools: { a: { enabled: true } }, future_field: { x: 1 }, expected_revision: 3,
    });
    expect(v).toEqual({ kind: "ok", revision: 4 });
  });

  it("400 invalid_config → invalid verdict + issues", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "bad pools", status: "invalid_config", issues: ["i1", "i2"] }), { status: 400 })));
    expect(await updateModelPools({ pools: {} }, 1))
      .toEqual({ kind: "invalid", error: "bad pools", issues: ["i1", "i2"] });
  });

  it("400 bad_request（无 issues）→ failed verdict", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "malformed", status: "bad_request" }), { status: 400 })));
    expect(await updateModelPools({}, 1))
      .toEqual({ kind: "failed", error: "malformed", status: 400 });
  });

  it("409 → 冲突态", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "c", status: "revision_conflict", current_revision: 20 }), { status: 409 })));
    expect(await updateModelPools({}, 1)).toEqual({ kind: "conflict", currentRevision: 20 });
  });
});

describe("validateModelPools / dryRunModelPool（previewWork 原语）", () => {
  it("validate 200 {valid,issues} 透传（含 valid:false 业务态）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ valid: false, issues: ["pools.a 缺 candidates"] }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await validateModelPools({ pools: {} });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/model-pools/validate");
    expect(init!.method).toBe("POST");
    expect(JSON.parse(String(init!.body))).toEqual({ pools: {} });
    expect(r.data).toEqual({ valid: false, issues: ["pools.a 缺 candidates"] });
  });

  it("validate 非 2xx → 抛 ApiError（绝不冒充空 issues）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "forbidden" }), { status: 403 })));
    await expect(validateModelPools({})).rejects.toMatchObject({ status: 403 });
  });

  it("dry-run POST {pool, protocol, config}；非 2xx 抛 ApiError", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({
      pool: "a", protocol: "openai", chosen: "a-1", error: null, decisions: [],
    }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await dryRunModelPool("a", "openai", { pools: { a: { enabled: true } } });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/model-pools/dry-run");
    expect(JSON.parse(String(init!.body))).toEqual({
      pool: "a", protocol: "openai", config: { pools: { a: { enabled: true } } },
    });
    expect(r.data.chosen).toBe("a-1");
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "invalid", status: "invalid_config", issues: [] }), { status: 400 })));
    await expect(dryRunModelPool("a", "openai", {})).rejects.toMatchObject({ status: 400 });
  });

  it("dry-run 省略 config → body 不带 config 键（预览已发布快照形态）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ pool: "a", protocol: "anthropic", chosen: null, error: "no_ready_target", decisions: [] }));
    vi.stubGlobal("fetch", fetchMock);
    await dryRunModelPool("a", "anthropic");
    expect(JSON.parse(String(fetchMock.mock.calls[0]![1]!.body))).toEqual({ pool: "a", protocol: "anthropic" });
  });
});

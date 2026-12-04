/** 模型工作台类型化客户端测试（P2 槽位8；契约源 = InferFabric api-spec
 * /switch|/stop|/sleep|/wake + /admin/tune/* + /admin/model-pools GET）。
 * 语义钉死 legacy inference.js doModelAction / buildPoolIndex：错误消息
 * 中文原文逐字、refresh 标志、优先级 null → '—'、云端候选绝不进本地索引。 */
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  buildPoolIndex,
  fetchPoolIndex,
  fetchScenarios,
  fetchTunePreview,
  applyTune,
  modelAction,
} from "./models";

afterEach(() => vi.unstubAllGlobals());

function okRes(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("buildPoolIndex（E2-B1 在池索引）", () => {
  it("local 候选 → target 键索引；priority null → '—'", () => {
    const idx = buildPoolIndex({
      revision: 3,
      configured: true,
      pools: {
        alpha: {
          enabled: true, strategy: "priority_failover",
          allowed_locations: ["local"], accept_declared: false,
          allow_cross_location: false, max_attempts: 2, deadline_ms: 60000,
          issues: [],
          candidates: [
            { id: "c1", priority: 10, kind: "local", target: "m-a", features: [], evidence: {} },
            { id: "c2", priority: null as unknown as number, kind: "local", target: "m-b", features: [], evidence: {} },
          ],
        },
        beta: {
          enabled: true, strategy: "first_only",
          allowed_locations: ["cloud"], accept_declared: false,
          allow_cross_location: false, max_attempts: 1, deadline_ms: 5000,
          issues: [],
          candidates: [
            { id: "c3", priority: 1, kind: "cloud", target: "prov/gpt-x", features: [], evidence: {} },
          ],
        },
      },
    });
    expect(idx["m-a"]).toEqual([{ pool: "alpha", priority: 10 }]);
    expect(idx["m-b"]).toEqual([{ pool: "alpha", priority: "—" }]);
    // 云端候选绝不落到本地卡索引
    expect(idx["prov/gpt-x"]).toBeUndefined();
    // 同模型多池 → 多条
  });

  it("同模型出现在多池 → 按池序追加；缺 pools → 空索引", () => {
    const idx = buildPoolIndex({
      revision: 1,
      configured: true,
      pools: {
        p1: {
          enabled: true, strategy: "priority_failover",
          allowed_locations: ["local"], accept_declared: false,
          allow_cross_location: false, max_attempts: 2, deadline_ms: 60000,
          issues: [],
          candidates: [{ id: "c1", priority: 1, kind: "local", target: "m", features: [], evidence: {} }],
        },
        p2: {
          enabled: true, strategy: "priority_failover",
          allowed_locations: ["local"], accept_declared: false,
          allow_cross_location: false, max_attempts: 2, deadline_ms: 60000,
          issues: [],
          candidates: [{ id: "c2", priority: 2, kind: "local", target: "m", features: [], evidence: {} }],
        },
      },
    });
    expect(idx["m"]).toEqual([{ pool: "p1", priority: 1 }, { pool: "p2", priority: 2 }]);
    expect(buildPoolIndex(null)).toEqual({});
    expect(buildPoolIndex({ revision: 0, configured: false, pools: {} })).toEqual({});
  });
});

describe("fetchPoolIndex", () => {
  it("GET /admin/model-pools → 索引", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({
      revision: 1, configured: true,
      pools: {
        pool: {
          enabled: true, strategy: "priority_failover",
          allowed_locations: ["local"], accept_declared: false,
          allow_cross_location: false, max_attempts: 2, deadline_ms: 60000,
          issues: [],
          candidates: [{ id: "c", priority: 7, kind: "local", target: "m1", features: [], evidence: {} }],
        },
      },
    }));
    vi.stubGlobal("fetch", fetchMock);
    const idx = await fetchPoolIndex();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/admin/model-pools");
    expect(idx["m1"]).toEqual([{ pool: "pool", priority: 7 }]);
  });
});

describe("modelAction（legacy doModelAction 契约）", () => {
  it("switch 成功 → {ok:true, message:'X 已切换'}，POST body {model}", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "switched", model: "m1" }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: true, message: "m1 已切换" });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/switch");
    expect(init!.method).toBe("POST");
    expect(JSON.parse(String(init!.body))).toEqual({ model: "m1" });
  });

  it("switch already_active → 'X 已在运行'", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "already_active", model: "m1" })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: true, message: "m1 已在运行" });
  });

  it("switch 受管闸拒绝（200 + 非 switched 状态）→ hint 优先 + 下一步，不刷新", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({
      status: "error", message: "raw", hint: "GPU 被占用", action: "先停止当前模型",
    })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: false, message: "GPU 被占用。下一步：先停止当前模型", refresh: false });
  });

  it("switch 拒绝无 hint → error → message → 缺省文案", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "error", message: "boom" })));
    expect(await modelAction("m1", "switch"))
      .toEqual({ ok: false, message: "boom", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "weird" })));
    expect(await modelAction("m1", "switch"))
      .toEqual({ ok: false, message: "切换结果无效，请刷新状态确认", refresh: false });
  });

  it("switch 回滚成功 → refresh:true + 已恢复文案", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({
      status: "switched", model: "old-m", rollback: "succeeded",
    })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: false, message: "切换到 m1 失败，已恢复 old-m", refresh: true });
  });

  it("switch 回滚成功但无 model 字段 → '原模型'", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "switched", rollback: "succeeded" })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: false, message: "切换到 m1 失败，已恢复 原模型", refresh: true });
  });

  it("switch 落点不符 → refresh:true + 当前模型", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "switched", model: "other" })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: false, message: "切换未完成：当前模型为 other", refresh: true });
  });

  it("switch HTTP 失败 → body error 优先，不刷新", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "unknown model: m1" }), { status: 400 })));
    const r = await modelAction("m1", "switch");
    expect(r).toEqual({ ok: false, message: "unknown model: m1", refresh: false });
  });

  it("stop/sleep/wake 成功 → 基础文案；POST 端点各就位", async () => {
    const cases: Array<["stop" | "sleep" | "wake", string, string]> = [
      ["stop", "/stop", "m1 已停止"],
      ["sleep", "/sleep", "m1 休眠中"],
      ["wake", "/wake", "m1 唤醒中"],
    ];
    for (const [action, url, message] of cases) {
      const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "ok" }));
      vi.stubGlobal("fetch", fetchMock);
      expect(await modelAction("m1", action)).toEqual({ ok: true, message });
      expect(fetchMock.mock.calls[0]?.[0]).toBe(url);
    }
  });

  it("stop 200 内嵌 status:error → message/error 兜底链，不报成功", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "error", message: "未在运行" })));
    expect(await modelAction("m1", "stop"))
      .toEqual({ ok: false, message: "未在运行", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "error" })));
    expect(await modelAction("m1", "stop"))
      .toEqual({ ok: false, message: "操作未成功，请刷新状态确认", refresh: false });
  });

  it("stop 200 但 body 不可解析 → 结果无法确认", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("not-json", { status: 200 })));
    expect(await modelAction("m1", "stop"))
      .toEqual({ ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false });
  });

  it("stop HTTP 失败 → message/error 提取", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ error: "boom" }), { status: 500 })));
    expect(await modelAction("m1", "stop"))
      .toEqual({ ok: false, message: "boom", refresh: false });
  });

  it("未知操作 → 抛错（面板提示未知操作）", async () => {
    await expect(modelAction("m1", "reboot" as "stop")).rejects.toThrow("未知操作");
  });
});

describe("tune 客户端（场景弹窗三阶段）", () => {
  it("fetchScenarios GET query 编码", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ model: "m 1", choices: ["default", "mtp"], active: "" }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await fetchScenarios("m 1");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/admin/tune/scenarios?model=m%201");
    expect(r.choices).toEqual(["default", "mtp"]);
  });

  it("fetchTunePreview GET 双参数", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({
      model: "m1", preset: "mtp", active_preset: "",
      before: {}, after: {}, changed: {}, issues: [], clamp_notes: [],
    }));
    vi.stubGlobal("fetch", fetchMock);
    await fetchTunePreview("m1", "mtp");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/admin/tune/preview?model=m1&preset=mtp");
  });

  it("applyTune POST {model,preset,restart:true}", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => okRes({ status: "applied", active_preset: "mtp" }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await applyTune("m1", "mtp");
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/admin/tune");
    expect(JSON.parse(String(init!.body))).toEqual({ model: "m1", preset: "mtp", restart: true });
    expect(r.status).toBe("applied");
  });

  it("applyTune 失败（500 failed_*）→ Error 携带 error 字段人话", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ status: "failed_rollback_failed", error: "请人工检查" }), { status: 500 })));
    await expect(applyTune("m1", "mtp")).rejects.toThrow("请人工检查");
  });
});

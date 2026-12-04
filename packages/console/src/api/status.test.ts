/** 状态总览类型化客户端测试（P2 槽位9；契约源 = InferFabric api-spec
 * /api/anomalies + /switch|/reconcile|/reload-config|/reset POST）。
 * 语义钉死 legacy overview.js doSystemOps：C 期契约 §C3 严格结果判定
 * （200 业务失败不报成功；body 不可解析 = 结果无法确认；release 白名单
 * 无 status 逃逸）、失败文案中文原文逐字、120 字符截断。 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { SYSTEM_OPS, fetchAnomalyTop, fetchWarnCount, systemOp } from "./status";

afterEach(() => vi.unstubAllGlobals());

function okRes(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("anomalies 客户端（top3 + 已保留警告数）", () => {
  it("fetchAnomalyTop GET /api/anomalies?limit=3", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      okRes({ events: [{ ts: 1, severity: "warning", message: "m" }], count: 1 }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await fetchAnomalyTop();
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/anomalies?limit=3");
    expect(r.events).toHaveLength(1);
  });

  it("fetchWarnCount GET severity=warning&limit=500；count 缺失回退 events.length", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      okRes({ events: [{}, {}, {}], count: 7 }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await fetchWarnCount()).toBe(7);
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ events: [{}, {}] })));
    expect(await fetchWarnCount()).toBe(2);
  });
});

describe("SYSTEM_OPS 元数据（legacy OPS 文案 verbatim）", () => {
  it("release/reset 带确认弹窗文案；四操作端点各就位", () => {
    expect(SYSTEM_OPS.release.confirm?.title).toBe("释放 GPU");
    expect(SYSTEM_OPS.release.confirm?.body)
      .toBe("释放 GPU，停止当前全部在役模型（共享模式下可能是多个）。确定？");
    expect(SYSTEM_OPS.release.confirm?.danger).toBe(true);
    expect(SYSTEM_OPS.reset.confirm?.body).toBe("强制重置 GPU 状态。会 SIGKILL 所有模型进程。确定？");
    expect(SYSTEM_OPS.reconcile.confirm).toBeUndefined();
    expect(SYSTEM_OPS.reload.confirm).toBeUndefined();
    expect(SYSTEM_OPS.release.url).toBe("/switch");
    expect(SYSTEM_OPS.reconcile.url).toBe("/reconcile");
    expect(SYSTEM_OPS.reload.url).toBe("/reload-config");
    expect(SYSTEM_OPS.reset.url).toBe("/reset");
  });
});

describe("systemOp（legacy doSystemOps 严格结果判定）", () => {
  it("release：POST /switch body {model:'idle'}；switched → 成功 + refresh", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      okRes({ status: "switched", model: "idle" }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await systemOp("release");
    expect(r).toEqual({ ok: true, message: "GPU 已释放", refresh: true });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/switch");
    expect(init!.method).toBe("POST");
    expect(JSON.parse(String(init!.body))).toEqual({ model: "idle" });
  });

  it("release already_active → 成功（白名单二值）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "already_active" })));
    expect(await systemOp("release")).toEqual({ ok: true, message: "GPU 已释放", refresh: true });
  });

  it("release 非 idle 落点（如 busy 拒绝）→ 不报成功 + refresh:false", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      okRes({ status: "error", message: "GPU 被占用" })));
    expect(await systemOp("release"))
      .toEqual({ ok: false, message: "GPU 被占用", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "weird" })));
    expect(await systemOp("release"))
      .toEqual({ ok: false, message: "释放未完成（weird）", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "weird", message: "busy" })));
    expect(await systemOp("release")).toEqual({ ok: false, message: "busy", refresh: false });
  });

  it("200 但 body 不可解析 → 结果无法确认（不报成功）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("not-json", { status: 200 })));
    expect(await systemOp("reconcile"))
      .toEqual({ ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false });
  });

  it("200 内嵌 status:error → message/error 兜底链", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "error", message: "boom" })));
    expect(await systemOp("reset")).toEqual({ ok: false, message: "boom", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "error" })));
    expect(await systemOp("reset"))
      .toEqual({ ok: false, message: "操作未成功，请刷新状态确认", refresh: false });
  });

  it("reconcile 成功 → 状态后缀「已重新校准状态（X）」", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "ok", actions: [] })));
    expect(await systemOp("reconcile"))
      .toEqual({ ok: true, message: "已重新校准状态（ok）", refresh: true });
  });

  it("reload 部分失败（failed 非空）→ bare 计数文案 + refresh:true", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      okRes({ status: "reloaded", failed: ["a.yaml", "b.yaml"] })));
    expect(await systemOp("reload"))
      .toEqual({ ok: false, bare: true, message: "配置部分重载失败（2 项）", refresh: true });
  });

  it("reload 全量成功 → 配置已重载", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => okRes({ status: "reloaded" })));
    expect(await systemOp("reload")).toEqual({ ok: true, message: "配置已重载", refresh: true });
  });

  it("HTTP 失败 → error/message 提取；成功文案各就位", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ error: "unknown" }), { status: 500 })));
    expect(await systemOp("reset")).toEqual({ ok: false, message: "unknown", refresh: false });
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 503 })));
    expect(await systemOp("reset")).toEqual({ ok: false, message: "HTTP 503", refresh: false });
  });

  it("失败文案 120 字符截断（trimMsg 同款）", async () => {
    const long = "x".repeat(200);
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify({ error: long }), { status: 500 })));
    const r = await systemOp("reset");
    expect(r.message).toBe("x".repeat(117) + "…");
  });

  it("未知操作 → 抛错（面板提示未知操作）", async () => {
    await expect(systemOp("reboot" as "reset")).rejects.toThrow("未知操作");
  });
});

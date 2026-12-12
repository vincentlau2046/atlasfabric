/* S7-② 模型池控工作台（O5 设计 §3.2）：高密度 Switchboard（搜索/降级筛选/
 * 批量切本地云端/行内启停）+ 行内 1 次点击切主力（候选=池内∪全量目录，CAS
 * PUT）+ 降级琥珀提示 + 右侧编排抽屉（双入口复制/预设/调序增删/三协议
 * dry-run）。 */
import { render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PoolsWorkbench } from "./PoolsWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const POOLS_VIEW = {
  instance: "inst", config_version: "cfg", revision: 7,
  pools: {
    "fabric-a": {
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["local", "cloud"], allow_cross_location: true,
      max_attempts: 3, deadline_ms: 60000,
      candidates: [
        { id: "c1", priority: 1, kind: "local", model_name: "lm-1" },
        { id: "c2", priority: 2, kind: "cloud", provider: "prov", model_id: "cm-1" },
      ],
    },
    "fabric-b": {
      enabled: false, strategy: "first_only",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 2,
      candidates: [
        { id: "c9", priority: 1, kind: "cloud", provider: "prov", model_id: "cm-2" },
      ],
    },
  },
};

const CATALOG = {
  local: [{ id: "e1", models: ["lm-1", "lm-9"] }],
  cloud: [{ name: "prov", enabled: true, models: ["cm-1", "cm-3"], model_spec_ids: [] }],
};

/** 选中态决策表：a=主力直达；b=首选未就绪落 #2（琥珀提示源）。 */
function poolsStatus(degradedB = true) {
  return {
    pools: {
      "fabric-a": {
        openai: { pool: "fabric-a", chosen: { id: "c1" }, error: null,
          ordered: [{ id: "c1" }, { id: "c2" }], decisions: [], compatible_count: 2 },
        anthropic: { pool: "fabric-a", chosen: { id: "c1" }, error: null,
          ordered: [{ id: "c1" }], decisions: [], compatible_count: 1 },
      },
      "fabric-b": {
        openai: degradedB
          ? { pool: "fabric-b", chosen: null, error: "no_ready_target",
              ordered: [], decisions:
                [{ candidate_id: "c9", included: false, reason: "首选未启动" }],
              compatible_count: 0 }
          : { pool: "fabric-b", chosen: { id: "c9" }, error: null,
              ordered: [{ id: "c9" }], decisions: [], compatible_count: 1 },
        anthropic: { pool: "fabric-b", chosen: null, error: "no_ready_target",
          ordered: [], decisions: [], compatible_count: 0 },
      },
    },
  };
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><PoolsWorkbench /></QueryClientProvider>);
}

describe("S7-② Switchboard 高密度表", () => {
  it("行渲染：名称/启停开关/主力下拉候选（池内∪目录）/编排入口", async () => {
    stubBase();
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    expect(within(row).getByTestId("sb-toggle-fabric-a")).toBeInTheDocument();
    const sel = within(row).getByTestId("sb-primary-fabric-a") as HTMLSelectElement;
    // 候选集 = 池内已有（c1/c2 投影）∪ 全量目录（local:e1/lm-9、cloud:prov/cm-3）
    expect(sel.textContent).toContain("local:e1/lm-1");
    expect(sel.textContent).toContain("cloud:prov/cm-1");
    expect(sel.textContent).toContain("local:e1/lm-9");
    expect(sel.textContent).toContain("cloud:prov/cm-3");
    expect(within(row).getByTestId("sb-orchestrate-fabric-a")).toBeInTheDocument();
  });

  it("行内启停 → CAS PUT（enabled 翻转 + expected_revision）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    await user.click(within(row).getByTestId("sb-toggle-fabric-a"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { expected_revision: number; pools: Record<string, { enabled: boolean }> };
    expect(body.expected_revision).toBe(7);
    expect(body.pools["fabric-a"].enabled).toBe(false);
    expect(body.pools["fabric-b"].enabled).toBe(false); // 另一行原样保留
  });

  it("行内 1 次点击切主力：目录新候选置 #1（priority 重编）走 CAS", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    const sel = within(row).getByTestId("sb-primary-fabric-a");
    await waitFor(() => expect(sel.textContent).toContain("cloud:prov/cm-3"));
    await user.selectOptions(sel, "cat:cloud:prov/cm-3");
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { expected_revision: number; pools: Record<string, { candidates: { id: string; priority: number; kind: string; provider?: string; model_id?: string }[] }> };
    const cands = body.pools["fabric-a"].candidates;
    expect(body.expected_revision).toBe(7);
    expect(cands[0]).toMatchObject({ priority: 1, kind: "cloud", provider: "prov", model_id: "cm-3" });
    expect(cands.map((c) => c.priority)).toEqual([1, 2, 3]);
  });

  it("降级琥珀提示：首选未就绪 → 当前由 #2/无就绪目标具体原因", async () => {
    stubBase();
    renderBench();
    const hint = await screen.findByTestId("sb-fallback-hint-fabric-b");
    expect(hint.textContent).toContain("首选未启动");
    const rowA = screen.getByTestId("sb-row-fabric-a");
    expect(within(rowA).queryByTestId("sb-fallback-hint-fabric-a")).toBeNull();
  });

  it("搜索过滤（池名/模型）+ 降级中筛选", async () => {
    stubBase();
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.type(screen.getByTestId("sb-search"), "cm-2");
    expect(screen.queryByTestId("sb-row-fabric-a")).toBeNull();
    expect(screen.getByTestId("sb-row-fabric-b")).toBeInTheDocument();
    await user.clear(screen.getByTestId("sb-search"));
    await user.click(screen.getByTestId("sb-filter-degraded"));
    expect(screen.queryByTestId("sb-row-fabric-a")).toBeNull();
    expect(screen.getByTestId("sb-row-fabric-b")).toBeInTheDocument();
  });

  it("批量切本地：全表池 allowed_locations 置 local 单次 CAS", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-batch-local"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { allowed_locations: string[] }> };
    expect(body.pools["fabric-a"].allowed_locations).toEqual(["local"]);
    expect(body.pools["fabric-b"].allowed_locations).toEqual(["local"]);
  });
});

describe("S7-② 编排抽屉", () => {
  it("双接入复制（统一 /v1 与 /pool/<name>/v1）+ 本地优先·云端兜底预设（CAS）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    const drawer = await screen.findByTestId("orch-drawer");
    expect(drawer.textContent).toContain("/v1");
    expect(drawer.textContent).toContain("/pool/a/v1");  // S7g-2 剥一层
    await user.click(screen.getByTestId("orch-preset-local-first"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { allow_cross_location: boolean; allowed_locations: string[] }> };
    expect(body.pools["fabric-a"].allow_cross_location).toBe(true);
    expect(body.pools["fabric-a"].allowed_locations).toEqual(["local", "cloud"]);
  });

  it("候选 ↑↓/移除/添加 → CAS PUT（priority 重编）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await screen.findByTestId("orch-drawer");
    await user.click(screen.getByTestId("orch-cand-down-fabric-a-c1"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { candidates: { id: string; priority: number }[] }> };
    expect(body.pools["fabric-a"].candidates.map((c) => c.id)).toEqual(["c2", "c1"]);
    expect(body.pools["fabric-a"].candidates.map((c) => c.priority)).toEqual([1, 2]);
  });

  it("dry-run 三协议行（openai/anthropic + responses 桥语义标注）", async () => {
    stubBase({
      dryRun: { pool: "fabric-a", chosen: { id: "c1" }, error: null,
        ordered: [{ id: "c1" }], decisions:
          [{ candidate_id: "c1", included: true, reason: "ready" }],
        compatible_count: 1 },
    });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
    const out = await screen.findByTestId("orch-dryrun-out-fabric-a");
    expect(out.textContent).toContain("openai");
    expect(out.textContent).toContain("anthropic");
    expect(out.textContent).toContain("responses");
  });
});

/* ── stub 基座 ── */
function stubBase(opts: { onPut?: unknown[]; dryRun?: unknown; status?: unknown } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (path === "/admin/pools" && method === "GET") return jsonResponse(POOLS_VIEW);
    if (path === "/admin/pools" && method === "PUT") {
      opts.onPut?.push(JSON.parse(String(init?.body)));
      const body = JSON.parse(String(init?.body)) as { pools: unknown };
      return jsonResponse({ revision: 8, pools: body.pools });
    }
    if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
    if (path === "/admin/pools/status") return jsonResponse(opts.status ?? poolsStatus());
    if (path === "/admin/pools/dry-run") return jsonResponse(opts.dryRun ?? null);
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    return jsonResponse({}, 404);
  }));
}

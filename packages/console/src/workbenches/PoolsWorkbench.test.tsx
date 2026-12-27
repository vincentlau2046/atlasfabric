/* S7-② 模型池控工作台（O5 设计 §3.2）：高密度 Switchboard（搜索/降级筛选/
 * 批量切本地云端/行内启停）+ 行内 1 次点击切主力（候选=池内∪全量目录，CAS
 * PUT）+ 降级琥珀提示 + 右侧编排抽屉（双入口复制/预设/调序增删/三协议
 * dry-run）。 */
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PoolsWorkbench } from "./PoolsWorkbench";

beforeEach(() => window.history.replaceState(null, "", "#/pools"));

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";   // W1：URL 承载筛选状态后，用例间须复位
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
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 2,
      candidates: [
        { id: "c9", priority: 1, kind: "cloud", provider: "prov", model_id: "cm-2" },
        { id: "c10", priority: 2, kind: "cloud", provider: "prov", model_id: "cm-4" },
      ],
    },
    "fabric-c": {
      enabled: false, strategy: "priority_failover",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 2,
      candidates: [
        { id: "c11", priority: 1, kind: "cloud", provider: "prov", model_id: "cm-5" },
      ],
    },
    "fabric-m": {
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 2,
      candidates: [
        { id: "c12", priority: 1, kind: "cloud", provider: "prov" },  // 缺 model_id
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
          ? { pool: "fabric-b", chosen: { id: "c10" }, error: null,
              ordered: [{ id: "c10" }], decisions:
                [{ candidate_id: "c9", included: false, reason: "首选未启动" }],
              compatible_count: 1 }
          : { pool: "fabric-b", chosen: { id: "c9" }, error: null,
              ordered: [{ id: "c9" }], decisions: [], compatible_count: 1 },
        anthropic: { pool: "fabric-b", chosen: { id: "c10" }, error: null,
          ordered: [{ id: "c10" }], decisions:
            [{ candidate_id: "c9", included: false, reason: "首选未启动" }],
          compatible_count: 1 },
      },
    },
  };
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return { ...render(<QueryClientProvider client={qc}><PoolsWorkbench /></QueryClientProvider>), qc };
}

describe("Q10 T1 空池删除（工作台流）", () => {
  function stubPools(putStatus = 200, putBody: unknown = { revision: 8 }) {
    const puts: { body: Record<string, unknown> }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const method = init?.method ?? "GET";
      if (url.pathname === "/admin/pools" && method === "PUT") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        puts.push({ body });
        return jsonResponse(putStatus === 200 ? putBody : { error: "revision_conflict", current: { pools: 8 } }, putStatus);
      }
      if (url.pathname === "/admin/pools" && method === "GET") return jsonResponse(POOLS_VIEW);
      if (url.pathname === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (url.pathname === "/admin/pools/status") return jsonResponse(poolsStatus());
      if (url.pathname === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      return jsonResponse({}, 404);
    }));
    return { puts };
  }

  it("候选清空 → 删除钮启用 → 确认后 PUT pools 集去该池；成功关抽屉", async () => {
    const { puts } = stubPools();
    const user = userEvent.setup();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    await user.click(within(row).getByRole("button", { name: "编辑模型池" }));
    await screen.findByTestId("poledit-save");
    expect(screen.getByTestId("poledit-delete")).toBeDisabled();
    await user.click(screen.getByTestId("poledit-cand-remove-c1"));
    expect(screen.getByTestId("poledit-delete")).toBeDisabled();   // c2 仍在
    await user.click(screen.getByTestId("poledit-cand-remove-c2"));
    expect(screen.getByTestId("poledit-delete")).toBeEnabled();
    // fireEvent 直发（userEvent 指针对本动态 footer 偶发不派发——事件等价，断言面不变）
    fireEvent.click(screen.getByTestId("poledit-delete"));
    await waitFor(() => expect(puts.length).toBe(1));
    expect(Object.keys(puts[0].body.pools as Record<string, unknown>)).toEqual(["fabric-b", "fabric-c", "fabric-m"]);
    expect(puts[0].body.expected_revision).toBe(7);
    await waitFor(() => expect(screen.queryByTestId("poledit-save")).toBeNull());  // 抽屉关
  });

  it("CAS 409 → 抽屉保留 + 冲突提示如实呈现（不静默关）", async () => {
    const { puts } = stubPools(409);
    const user = userEvent.setup();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    await user.click(within(row).getByRole("button", { name: "编辑模型池" }));
    await screen.findByTestId("poledit-save");
    await user.click(screen.getByTestId("poledit-cand-remove-c1"));
    await user.click(screen.getByTestId("poledit-cand-remove-c2"));
    await user.click(screen.getByTestId("poledit-delete"));
    await waitFor(() => expect(puts.length).toBe(1));
    expect(screen.getByTestId("poledit-save")).toBeInTheDocument();   // 抽屉保留
    expect(await screen.findByRole("alert")).toHaveTextContent("删除被拒");
  });
});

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

  it("0.1.29 F03：默认展开完整配置队列（标签/来源/顺位/状态）+ 一键可服务清单", async () => {
    const fetches = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/admin/pools/servable-models") {
        return jsonResponse({ object: "list", data: [{ id: "lm-1" }, { id: "cm-1" }] });
      }
      const method = init?.method ?? "GET";
      if (url.pathname === "/admin/pools" && method === "GET") return jsonResponse(POOLS_VIEW);
      if (url.pathname === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (url.pathname === "/admin/pools/status") return jsonResponse(poolsStatus());
      if (url.pathname === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetches);
    const user = userEvent.setup();
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    const queue = within(row).getByTestId("sb-queue-out-fabric-a");
    expect(within(queue).getByTitle("local:lm-1")).toHaveTextContent("lm-1");
    expect(queue.textContent).toContain("本地");
    expect(within(queue).getByTitle("cloud:prov/cm-1")).toHaveTextContent("cm-1");
    expect(queue.textContent).toContain("首选");
    await user.click(within(row).getByTestId("sb-servable-fabric-a"));
    const out = await screen.findByTestId("sb-servable-out-fabric-a");
    expect(out.textContent).toContain("lm-1");
    expect(out.textContent).toContain("cm-1");
  });

  it("0.1.30 MP03：队列行内排序走共享口 CAS（重编+no-op 免 PUT）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    const row = await screen.findByTestId("sb-row-fabric-a");
    // no-op：c1 已在首 → 上移不发 PUT（D8/D12）
    await user.click(within(row).getByTestId("sb-cand-up-fabric-a-c1"));
    expect(puts.length).toBe(0);
    // 下移 c1 → PUT 候选序 [c2, c1] 且 priority 重编
    await user.click(within(row).getByTestId("sb-cand-down-fabric-a-c1"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { expected_revision: number; pools: Record<string, { candidates: { id: string; priority: number }[] }> };
    expect(body.pools["fabric-a"].candidates.map((c) => c.id)).toEqual(["c2", "c1"]);
    expect(body.pools["fabric-a"].candidates.map((c) => c.priority)).toEqual([1, 2]);
    expect(body.expected_revision).toBe(7);
    // 置首恢复原序（第二次 PUT）
    await user.click(within(row).getByTestId("sb-cand-top-fabric-a-c1"));
    await waitFor(() => expect(puts.length).toBe(2));
  });

  it("0.1.29 F01：缺失候选显式标注（绝不渲染 undefined 字面量）", async () => {
    stubBase();
    renderBench();
    await userEvent.click(await screen.findByTestId("pools-item-fabric-m"));
    const row = await screen.findByTestId("sb-row-fabric-m");
    expect(row.textContent).toContain("候选缺失");
    expect(row.textContent).not.toContain("undefined");
  });

  it("0.1.29 F04：五态健康面（主力直达/自动兜底/已停用/不可用/加载）", async () => {
    stubBase();
    renderBench();
    const rowA = await screen.findByTestId("pools-item-fabric-a");
    expect(await within(rowA).findByText("主力直达")).toBeInTheDocument();
    const rowB = screen.getByTestId("pools-item-fabric-b");
    expect(await within(rowB).findByText("自动兜底")).toBeInTheDocument();   // 首选冷却≠主力直达
    const rowC = screen.getByTestId("pools-item-fabric-c");
    expect(within(rowC).getByText("已停用")).toBeInTheDocument();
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
    expect(body.pools["fabric-b"].enabled).toBe(true); // 另一行原样保留（b 现为启用池）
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
    const rowA = await screen.findByTestId("sb-row-fabric-a");
    expect(within(rowA).queryByTestId("sb-fallback-hint-fabric-a")).toBeNull();
    await userEvent.click(screen.getByTestId("pools-item-fabric-b"));
    expect(await screen.findByTestId("sb-fallback-hint-fabric-b")).toHaveTextContent("首选未启动");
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
    await user.selectOptions(screen.getByTestId("sb-health-filter"), "cooling");
    expect(screen.queryByTestId("sb-row-fabric-a")).toBeNull();
    expect(screen.getByTestId("sb-row-fabric-b")).toBeInTheDocument();
  });

  it("0.1.30 MP07：批量=勾选才生效（预览→确认；未选池零改动；零选中禁用）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    // D9：初始零选中 → 批量按钮禁用
    expect((screen.getByTestId("sb-batch-local") as HTMLButtonElement).disabled).toBe(true);
    // 只勾 a（b 未勾）→ 预览含 a 不含 b
    await user.click(screen.getByTestId("sb-check-fabric-a"));
    expect(screen.getByTestId("sb-batch-count").textContent).toContain("1");
    await user.click(screen.getByTestId("sb-batch-local"));
    const preview = screen.getByTestId("sb-batch-preview");
    expect(preview.textContent).toContain("fabric-a");
    expect(preview.textContent).not.toContain("fabric-b →");
    // 取消零写入
    await user.click(screen.getByTestId("sb-batch-cancel"));
    expect(puts.length).toBe(0);
    // 再走确认：仅 a 变，b 原样
    await user.click(screen.getByTestId("sb-batch-local"));
    await user.click(screen.getByTestId("sb-batch-confirm"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { allowed_locations: string[] }> };
    expect(body.pools["fabric-a"].allowed_locations).toEqual(["local"]);
    expect(body.pools["fabric-b"].allowed_locations).toEqual(["cloud"]); // 未选零改动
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
    expect(within(drawer).queryByTestId("orch-preset-local-first")).toBeNull();
    await user.keyboard("{Escape}");
    await user.click(within(screen.getByTestId("sb-row-fabric-a")).getByRole("button", { name: "编辑模型池" }));
    await user.selectOptions(screen.getByTestId("poledit-preset"), "local_first");
    expect(puts).toHaveLength(0);
    await user.click(screen.getByTestId("poledit-save"));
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
    await user.click(within(screen.getByTestId("sb-row-fabric-a")).getByRole("button", { name: "编辑模型池" }));
    await user.click(screen.getByTestId("poledit-cand-down-c1"));
    expect(puts).toHaveLength(0);
    await user.click(screen.getByTestId("poledit-save"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { candidates: { id: string; priority: number }[] }> };
    expect(body.pools["fabric-a"].candidates.map((c) => c.id)).toEqual(["c2", "c1"]);
    expect(body.pools["fabric-a"].candidates.map((c) => c.priority)).toEqual([1, 2]);
  });

  it("0.1.30 MP04：选择器多选+首位插入 → CAS PUT（已在池标识/取消零写入）", async () => {
    const puts: unknown[] = [];
    stubBase({ onPut: puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(within(screen.getByTestId("sb-row-fabric-a")).getByRole("button", { name: "编辑模型池" }));
    await user.click(screen.getByTestId("poledit-pick"));
    // 已在池中：cloud:prov/cm-1 禁选标注
    expect(screen.getByTestId("poledit-pick-inpool-cloud:prov/cm-1")).toBeInTheDocument();
    const box = screen.getByTestId("poledit-pick-item-cloud:prov/cm-3") as HTMLInputElement;
    expect(box.disabled).toBe(false);
    await user.click(box);
    await user.selectOptions(screen.getByTestId("poledit-pick-insert-mode"), "first");
    // 取消零写入
    await user.click(screen.getByTestId("poledit-pick-cancel"));
    expect(puts.length).toBe(0);
    // 再开 → 选择 → 首位确认 → PUT 新候选在 #1
    await user.click(screen.getByTestId("poledit-pick"));
    await user.click(screen.getByTestId("poledit-pick-item-cloud:prov/cm-3"));
    await user.selectOptions(screen.getByTestId("poledit-pick-insert-mode"), "first");
    await user.click(screen.getByTestId("poledit-pick-confirm"));
    expect(puts).toHaveLength(0);
    await user.click(screen.getByTestId("poledit-save"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { pools: Record<string, { candidates: { id: string; priority: number; kind: string; provider?: string; model_id?: string }[] }> };
    const cands = body.pools["fabric-a"].candidates;
    expect(cands[0]).toMatchObject({ priority: 1, kind: "cloud", provider: "prov", model_id: "cm-3" });
    expect(cands.map((c) => c.priority)).toEqual([1, 2, 3]);
  });

  it("0.1.30 MP08：实发测试显式触发（1-token 费用提示+结果呈现）", async () => {
    stubBase({
      realTest: { status: "ok", http_status: 200, duration_ms: 120, content: "pool-ok" },
    });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await user.click(screen.getByTestId("orch-realtest-fabric-a"));
    const out = await screen.findByTestId("orch-realtest-out-fabric-a");
    expect(out.textContent).toContain("实发 OK");
    expect(out.textContent).toContain("120ms");
    expect(screen.getByTestId("orch-realtest-fabric-a").textContent).toContain("真实调用");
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
function stubBase(opts: { onPut?: unknown[]; dryRun?: unknown; status?: unknown; realTest?: unknown;
                          seedPools?: unknown; catalog?: unknown } = {}) {
  // 0.1.30 MP03：有状态仓——PUT 后 GET 服新态（真服务端契约；重编后续操作的
  // 前置读不再是旧样）。revision 随 PUT 递增。
  let store: { pools: unknown; revision: number } = {
    pools: opts.seedPools !== undefined
      ? JSON.parse(JSON.stringify(opts.seedPools))
      : JSON.parse(JSON.stringify(POOLS_VIEW.pools)),
    revision: POOLS_VIEW.revision,
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (path === "/admin/pools" && method === "GET") {
      return jsonResponse({ ...POOLS_VIEW, revision: store.revision, pools: store.pools });
    }
    if (path === "/admin/pools" && method === "PUT") {
      opts.onPut?.push(JSON.parse(String(init?.body)));
      const body = JSON.parse(String(init?.body)) as { pools: unknown };
      store = { pools: body.pools, revision: store.revision + 1 };
      return jsonResponse({ revision: store.revision, pools: body.pools });
    }
    if (path === "/admin/pools/catalog") return jsonResponse(opts.catalog ?? CATALOG);
    if (path === "/admin/pools/status") return jsonResponse(opts.status ?? poolsStatus());
    if (path === "/admin/pools/dry-run") return jsonResponse(opts.dryRun ?? null);
    if (path === "/admin/pools/real-test") return jsonResponse(opts.realTest ?? { status: "error", detail: "stub" });
    if (path === "/api/status") return jsonResponse({ name: "af", version: "0", started_at: "", upstreams: 0, requests_total: 0 });
    return jsonResponse({}, 404);
  }));
}

it("正式工作台可新建、取消和编辑，调序在保存时只提交一次", async () => {
  const puts: unknown[] = [];
  stubBase({ onPut: puts });
  const user = userEvent.setup();
  renderBench();
  const row = await screen.findByTestId("sb-row-fabric-a");
  await user.click(screen.getByRole("button", { name: "新建模型池" }));
  expect(screen.getByTestId("poledit-name")).toBeVisible();
  await user.click(screen.getByTestId("poledit-cancel"));
  await user.click(within(row).getByRole("button", { name: "编辑模型池" }));
  await user.selectOptions(screen.getByTestId("poledit-preset"), "cloud_first");
  expect(puts).toHaveLength(0);
  await user.click(screen.getByTestId("poledit-save"));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ expected_revision: 7, pools: { "fabric-a": {
    candidates: [{ id: "c2", priority: 1 }, { id: "c1", priority: 2 }],
  } } });
});

it("目录默认选中第一个池，切换时只显示选中池的详情，批量勾选独立", async () => {
  stubBase();
  const user = userEvent.setup();
  renderBench();
  const a = await screen.findByTestId("pools-item-fabric-a");
  const b = screen.getByTestId("pools-item-fabric-b");
  expect(a).toHaveAttribute("aria-pressed", "true");
  expect(b).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByTestId("sb-row-fabric-a")).toBeVisible();
  expect(screen.queryByTestId("sb-row-fabric-b")).not.toBeInTheDocument();

  await user.click(screen.getByTestId("sb-check-fabric-b"));
  expect(a).toHaveAttribute("aria-pressed", "true");
  await user.click(b);
  expect(a).toHaveAttribute("aria-pressed", "false");
  expect(b).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("sb-check-fabric-b")).toBeChecked();
  expect(screen.getByTestId("sb-row-fabric-b")).toBeVisible();
  expect(screen.queryByTestId("sb-row-fabric-a")).not.toBeInTheDocument();
});

it("保存非首个池时保留详情选择，并将焦点还给该池的编辑按钮", async () => {
  stubBase();
  const user = userEvent.setup();
  renderBench();
  await user.click(await screen.findByTestId("pools-item-fabric-b"));
  const edit = within(screen.getByTestId("sb-row-fabric-b")).getByRole("button", { name: "编辑模型池" });
  await user.click(edit);
  await user.click(screen.getByTestId("poledit-enabled"));
  await user.click(screen.getByTestId("poledit-save"));
  await waitFor(() => expect(screen.queryByTestId("poledit-save")).not.toBeInTheDocument());
  expect(screen.getByTestId("pools-item-fabric-b")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("sb-row-fabric-b")).toBeVisible();
  expect(edit).toHaveFocus();
});

it("轮询筛掉原池后，关闭测试抽屉会把焦点还给池目录", async () => {
  stubBase({ status: poolsStatus(false) });
  const user = userEvent.setup();
  const { qc } = renderBench();
  await screen.findByTestId("pools-item-fabric-a");
  await user.selectOptions(screen.getByTestId("sb-health-filter"), "available");
  await user.click(await screen.findByTestId("pools-item-fabric-b"));
  const trigger = screen.getByTestId("sb-orchestrate-fabric-b");
  await user.click(trigger);

  act(() => qc.setQueryData(["af-pools-status"], poolsStatus(true)));
  await waitFor(() => expect(screen.queryByTestId("pools-item-fabric-b")).not.toBeInTheDocument());
  expect(screen.getByTestId("sb-row-fabric-a")).toBeVisible();
  await user.keyboard("{Escape}");
  expect(screen.getByTestId("pools-list-title")).toHaveFocus();
});

it("刷新显式选中的池时保留候选队列折叠偏好", async () => {
  stubBase();
  const user = userEvent.setup();
  const view = renderBench();
  await user.click(await screen.findByTestId("pools-item-fabric-b"));
  await user.click(screen.getByTestId("sb-queue-fabric-b"));
  expect(screen.getByTestId("sb-queue-fabric-b")).toHaveAttribute("aria-expanded", "false");
  view.unmount();
  renderBench();
  expect(await screen.findByTestId("sb-queue-fabric-b")).toHaveAttribute("aria-expanded", "false");
  await user.click(screen.getByTestId("sb-queue-fabric-b"));
});

it("当前池的候选队列可折叠并保留首选，重载记忆", async () => {
  stubBase();
  const user = userEvent.setup();
  const view = renderBench();
  const row = await screen.findByTestId("sb-row-fabric-a");
  await user.click(within(row).getByRole("button", { name: "收起 fabric-a" }));
  expect(row).toHaveTextContent("首选：lm-1");
  expect(within(row).queryByRole("list")).toBeNull();
  view.unmount();
  renderBench();
  expect(await screen.findByTestId("sb-queue-fabric-a")).toHaveAttribute("aria-expanded", "false");
  await user.click(screen.getByRole("button", { name: "展开 fabric-a" }));
  expect(screen.getByTestId("sb-queue-out-fabric-a")).toBeVisible();
});


/* ── Q05/F08 首池空态（0.1.42 T1b） ── */
describe("Q05 首池空态（F08 收口）", () => {
  it("空池+有已配置模型 → 快建首池按钮（预填目录候选打开编辑器，确认保存 PUT）", async () => {
    const user = userEvent.setup();
    const onPut: unknown[] = [];
    stubBase({ seedPools: {}, onPut });
    renderBench();
    await screen.findByTestId("pools-empty-state");
    expect(screen.getByTestId("pools-quick-create")).toBeInTheDocument();
    await user.click(screen.getByTestId("pools-quick-create"));
    // 编辑器抽屉打开（poledit 面在即抽屉开）：候选预填目录 4 键、缺省名可改
    expect(screen.getByTestId("poledit-name")).toBeInTheDocument();
    const putCountBefore = onPut.length;
    // 确认保存（编辑器保存按钮走既有 CAS 写口）
    await user.click(screen.getByTestId("poledit-save"));
    await waitFor(() => expect(onPut.length).toBeGreaterThan(putCountBefore));
    const body = onPut.at(-1) as { pools: Record<string, { candidates: unknown[] }> };
    const created = Object.values(body.pools)[0];
    expect(created.candidates.length).toBe(4);   // 目录 4 键全预填（2 local + 2 cloud）
  });

  it("空池+无模型 → 云端/本地/导入三入口", async () => {
    stubBase({ seedPools: {}, catalog: { local: [], cloud: [] } });
    renderBench();
    await screen.findByTestId("pools-empty-state");
    expect(screen.queryByTestId("pools-quick-create")).toBeNull();
    expect(screen.getByTestId("pools-empty-go-cloud")).toHaveAttribute("href", "#/cloud");
    expect(screen.getByTestId("pools-empty-go-local")).toHaveAttribute("href", "#/local");
    expect(screen.getByTestId("pools-empty-go-import")).toHaveAttribute("href", "#/settings?import=1");
  });
});

// W1 · AC-21（0.1.60）：弹层焦点归还——键盘开抽屉→Esc 关→焦点回触发钮
//（共享 Drawer 既有焦点恢复机制的功能钉，键盘可达路径）。
describe("W1 AC-21 弹层焦点归还", () => {
  it("编排抽屉 Esc 关闭后焦点回触发钮（仅键盘路径）", async () => {
    stubBase();
    const user = userEvent.setup();
    renderBench();
    const trigger = await screen.findByTestId("sb-orchestrate-fabric-a");
    trigger.focus();
    await user.keyboard("{Enter}");
    await screen.findByTestId("orch-drawer");
    expect(document.activeElement).not.toBe(trigger);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("orch-drawer")).toBeNull());
    expect(document.activeElement).toBe(trigger);
  });
});

// W2（AC-22，整体层裁③）：DryRunPreview 零增量证据——挂载/连发只发
// dry-run 端点（请求清单无推理端点），上游调用增量=0。
describe("W2 DryRunPreview 零增量", () => {
  it("连续 3 次预览只发 dry-run 端点（无 /v1|/pool 推理路径）", async () => {
    const paths: string[] = [];
    stubBase({
      dryRun: { pool: "fabric-a", chosen: { id: "c1" }, error: null,
        ordered: [{ id: "c1" }], decisions:
          [{ candidate_id: "c1", included: true, reason: "ready" }],
        compatible_count: 1 },
    });
    // 包一层记录器：转调 stubBase 的 stub（保形状），只旁路记路径
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      paths.push(new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname);
      return inner(input, init);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-row-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
    await screen.findByTestId("orch-dryrun-out-fabric-a");
    for (let i = 0; i < 2; i += 1) {
      await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
      await screen.findByTestId("orch-dryrun-out-fabric-a");
    }
    const inference = paths.filter((p) => p.startsWith("/v1") || p.startsWith("/pool/"));
    expect(inference).toEqual([]);           // 零推理调用（AC-22 增量=0）
    expect(paths.filter((p) => p === "/admin/pools/dry-run").length)
      .toBeGreaterThanOrEqual(3);
  });
});

// W2 续件②（判据表 status 行）：抽屉关闭原行消失 → 兜底聚焦列表标题。
describe("W2 焦点兜底", () => {
  it("抽屉关闭时触发行已被筛选移除 → 焦点落列表标题（不落 body）", async () => {
    stubBase();
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("sb-orchestrate-fabric-a");
    await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
    await screen.findByTestId("orch-drawer");
    await user.type(screen.getByTestId("sb-search"), "nomatch-xyz");  // 触发行被滤掉
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByTestId("orch-drawer")).toBeNull());
    expect(document.activeElement).toBe(screen.getByTestId("pools-list-title"));
  });
});

/* ── 0.1.69 Hint 首期（A01–A04 控制台面）：dry-run decisions[].hint 渲染与
 * 降级——只解释不拦截：有效 hint 显示影响+可展开证据+白名单动作；畸形/错绑/
 * 越界整条降级回落原理由码；未知但有界动作纯文本无跳转。 ── */
const HINT_FIXTURE = {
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

function hintDryRun(decisions: unknown) {
  return {
    pool: "fabric-a", chosen: null, error: "no_ready_target", ordered: [],
    decisions, compatible_count: 2,
    previewed_at: "2026-01-01T00:00:00Z", config_revision: 7,
  };
}

async function openDryrunOut(dryRun: unknown) {
  stubBase({ dryRun });
  const user = userEvent.setup();
  renderBench();
  await screen.findByTestId("sb-row-fabric-a");
  await user.click(screen.getByTestId("sb-orchestrate-fabric-a"));
  await user.click(screen.getByTestId("orch-dryrun-fabric-a"));
  return screen.findByTestId("orch-dryrun-out-fabric-a");
}

describe("0.1.69 Hint 首期（dry-run decisions[].hint 控制台面）", () => {
  it("A01/A03：排除行显示影响文案+证据可展开+白名单动作跳 #/local（原理由保留）", async () => {
    const out = await openDryrunOut(hintDryRun([
      { candidate_id: "c1", included: false, reason: "local_not_ready",
        hint: HINT_FIXTURE },
    ]));
    const hint = within(out).getByTestId("dryrun-hint-c1");
    expect(hint.textContent).toContain("候选未进入本次预览");
    expect(within(out).getByTestId("dryrun-cand-c1").textContent)
      .toContain("本地未就绪");   // 原行理由码展示保留
    const link = within(hint).getByTestId("dryrun-hint-action-c1");
    expect(link.tagName).toBe("A");
    expect(link.getAttribute("href")).toBe("#/local");
    expect(link.textContent).toBe("查看本地推理");
    // 证据按需展开（A02）：details 默认收起，点击后展开显示时点/理由/代次
    //（jsdom 不隐藏关闭 details 的内容，以 open 属性断言展开态）
    const details = within(hint).getByTestId("dryrun-hint-evidence-c1");
    expect(details.hasAttribute("open")).toBe(false);
    await userEvent.click(within(details).getByText("依据"));
    expect(details.hasAttribute("open")).toBe(true);
    expect(within(details).getByText(/代次 7/)).toBeTruthy();
    expect(within(details).getByText(/预览于 2026-01-01T00:00:00Z/)).toBeTruthy();
  });

  it("A01：无 hint 行保持原样（旧网关兼容）", async () => {
    const out = await openDryrunOut(hintDryRun([
      { candidate_id: "c1", included: false, reason: "local_not_ready" },
    ]));
    expect(within(out).queryByTestId("dryrun-hint-c1")).toBeNull();
    expect(within(out).getByTestId("dryrun-cand-c1").textContent)
      .toContain("本地未就绪");
  });

  it.each([
    ["hint 非对象", "oops"],
    ["缺必填字段", {}],
    ["严重度越界", { ...HINT_FIXTURE, severity: "urgent" }],
    ["subject.id 错绑", { ...HINT_FIXTURE,
      subject: { ...HINT_FIXTURE.subject, id: "c2" } }],
    ["subject.pool 错绑", { ...HINT_FIXTURE,
      subject: { ...HINT_FIXTURE.subject, pool: "fabric-b" } }],
    ["evidence 非对象", { ...HINT_FIXTURE, evidence: "nope" }],
    ["impact 超长", { ...HINT_FIXTURE, impact: "x".repeat(513) }],
  ])("A04：畸形降级（%s）——行完整渲染原理由，无证据无动作", async (_name, hint) => {
    const out = await openDryrunOut(hintDryRun([
      { candidate_id: "c1", included: false, reason: "local_not_ready", hint },
    ]));
    expect(within(out).queryByTestId("dryrun-hint-c1")).toBeNull();
    expect(within(out).getByTestId("dryrun-cand-c1").textContent)
      .toContain("本地未就绪");
    expect(within(out).getByTestId("dryrun-cand-c1").textContent)
      .toContain("排除");
  });

  it("A03/终审修复：原型链动作名不渲染为链接（constructor 命中 Object.prototype）", async () => {
    const out = await openDryrunOut(hintDryRun([
      { candidate_id: "c1", included: false, reason: "local_not_ready",
        hint: { ...HINT_FIXTURE,
                next_step: { action: "constructor", label: "构造动作" } } },
    ]));
    const hint = within(out).getByTestId("dryrun-hint-c1");
    const action = within(hint).getByTestId("dryrun-hint-action-c1");
    expect(action.tagName).not.toBe("A");
    expect(action.textContent).toBe("构造动作");
  });

  it("A03：未知但有界动作——纯文本指引保留，跳转隐藏", async () => {
    const out = await openDryrunOut(hintDryRun([
      { candidate_id: "c1", included: false, reason: "local_not_ready",
        hint: { ...HINT_FIXTURE,
                next_step: { action: "future_action", label: "未来动作" } } },
    ]));
    const hint = within(out).getByTestId("dryrun-hint-c1");
    const action = within(hint).getByTestId("dryrun-hint-action-c1");
    expect(action.tagName).not.toBe("A");
    expect(action.textContent).toBe("未来动作");
  });
});

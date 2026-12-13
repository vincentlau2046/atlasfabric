// 块4 T7（R8）页面测试：池卡渲染 / 开关与调序走全量 CAS / dry-run 双协议
// 预览 / 409 冲突横幅 / catalog 候选编辑。无自建定时器（块2 同步层）。
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PoolsPage, poolsPageQueryOptions } from "./PoolsPage";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const POOLS_VIEW = {
  instance: "inst", config_version: "cfg-i-p1-b1-k1-o2", revision: 2,
  pools: {
    "fabric-a": {
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["cloud"], allow_cross_location: false,
      max_attempts: 3, deadline_ms: 60000,
      candidates: [
        { id: "c1", priority: 1, kind: "cloud", provider: "prov", model_id: "m1" },
        { id: "c2", priority: 2, kind: "profile", profile: "u1", model: "pm-1" },
        { id: "c3", priority: 3, kind: "local", model_name: "lm-1" },
        { id: "c4", priority: 4, kind: "cloud", provider: "prov" },  // 缺 model_id
      ],
    },
  },
};

const CATALOG = {
  local: [{ id: "e1", models: ["lm1"] }],
  cloud: [{ name: "prov", enabled: true, models: ["m1", "m3"], model_spec_ids: [] }],
};

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PoolsPage />
    </QueryClientProvider>,
  );
  return qc;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PoolsPage", () => {
  it("0.1.29 F01：三支映射（local/cloud/profile）+ 缺失候选显式标注（无 undefined 字面量）", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      if (path === "/admin/pools") return jsonResponse(POOLS_VIEW);
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      return jsonResponse({}, 404);
    }));
    renderPage();
    const card = await screen.findByTestId("pool-card-fabric-a");
    expect(card.textContent).toContain("cloud:prov/m1");
    expect(card.textContent).toContain("profile:u1/pm-1");
    expect(card.textContent).toContain("local:lm-1");
    expect(card.textContent).toContain("候选缺失");
    expect(card.textContent).not.toContain("undefined");
    expect(screen.getByTestId("cand-missing-fabric-a-c4")).toBeInTheDocument();
  });

  it("0.1.29 F01：斜杠 ID 候选（model_id 含 /）构造与回读不劈叉", async () => {
    // catalog 键 cloud:prov/org.model/v2 → lastIndexOf 拆分：provider=prov/org.model? 
    // 契约=provider 不含斜杠、model_id 可含——键劈分取最后一段为 model_id。
    const { candidateFromCatalogKey } = await import("../../api/pools");
    const c = candidateFromCatalogKey("cloud:prov/org/model", "c9", 1);
    expect(c).toMatchObject({ kind: "cloud", provider: "prov", model_id: "org/model" });
    const p = candidateFromCatalogKey("profile:u1/org/model", "c10", 2);
    expect(p).toMatchObject({ kind: "profile", profile: "u1", model: "org/model" });
  });

  it("导出查询键选项（af- 前缀——同步层失效契约）", () => {
    const opts = poolsPageQueryOptions();
    expect(opts.pools.queryKey[0]).toBe("af-pools");
    expect(opts.catalog.queryKey[0]).toBe("af-pools-catalog");
  });

  it("池卡渲染：名称/开关/策略/预算/候选序", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools") return jsonResponse(POOLS_VIEW);
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    expect(screen.getByTestId("pool-name-fabric-a").textContent).toContain("fabric-a");
    expect(screen.getByTestId("pool-strategy-fabric-a").textContent)
      .toContain("priority_failover");
    expect(screen.getByTestId("pool-budget-fabric-a").textContent).toContain("3");
    const cands = screen.getByTestId("pool-candidates-fabric-a");
    expect(cands.textContent).toContain("prov/m1");
    expect(cands.textContent).toContain("profile:u1/pm-1");
    // 序断言：c1 在 c2 前（0.1.29 夹具：c2=profile 候选）
    expect(cands.textContent.indexOf("prov/m1"))
      .toBeLessThan(cands.textContent.indexOf("profile:u1/pm-1"));
  });

  it("下移候选 → PUT 全量 CAS（priority 互换 + expected_revision）", async () => {
    const user = userEvent.setup();
    const puts: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools" && (!init?.method || init.method === "GET")) {
        return jsonResponse(POOLS_VIEW);
      }
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/pools" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        puts.push(body);
        return jsonResponse({ ...POOLS_VIEW, revision: 3 });
      }
      throw new Error(`unexpected fetch: ${path} ${init?.method}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    await user.click(screen.getByTestId("cand-down-fabric-a-c1"));
    await waitFor(() => expect(puts).toHaveLength(1));
    const body = puts[0] as { expected_revision: number; pools: Record<string, { candidates: Array<{ id: string; priority: number }> }> };
    expect(body.expected_revision).toBe(2);
    const cands = body.pools["fabric-a"].candidates;
    expect(cands.find((c) => c.id === "c1")?.priority).toBe(2);
    expect(cands.find((c) => c.id === "c2")?.priority).toBe(1);
  });

  it("开关翻转 → PUT（enabled=false + expected_revision）", async () => {
    const user = userEvent.setup();
    const puts: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools" && (!init?.method || init.method === "GET")) {
        return jsonResponse(POOLS_VIEW);
      }
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/pools" && init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        return jsonResponse({ ...POOLS_VIEW, revision: 3 });
      }
      throw new Error(`unexpected fetch: ${path} ${init?.method}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    await user.click(screen.getByTestId("pool-toggle-fabric-a"));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect((puts[0] as { pools: Record<string, { enabled: boolean }> })
      .pools["fabric-a"].enabled).toBe(false);
  });

  it("409 revision_conflict → 冲突横幅 + 重取", async () => {
    const user = userEvent.setup();
    let puts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools" && (!init?.method || init.method === "GET")) {
        return jsonResponse({ ...POOLS_VIEW, revision: puts === 0 ? 2 : 9 });
      }
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/pools" && init?.method === "PUT") {
        puts += 1;
        return jsonResponse({ error: "revision_conflict", current_revision: 9 }, 409);
      }
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    await user.click(screen.getByTestId("pool-toggle-fabric-a"));
    await waitFor(() => screen.getByTestId("pools-conflict-banner"));
    expect(screen.getByTestId("pools-conflict-banner").textContent).toContain("9");
  });

  it("dry-run 预览：双协议决策表（chosen + 逐候选 reason）", async () => {
    const user = userEvent.setup();
    const dryruns: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools" && (!init?.method || init.method === "GET")) {
        return jsonResponse(POOLS_VIEW);
      }
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/pools/dry-run" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        dryruns.push(body);
        return jsonResponse({
          pool: body.pool,
          decisions: [{ candidate_id: "c1", included: true, reason: "ok" },
                      { candidate_id: "c2", included: true, reason: "ok" }],
          chosen: { id: "c1" }, error: null, ordered: [], compatible_count: 2,
        });
      }
      throw new Error(`unexpected fetch: ${path}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    await user.click(screen.getByTestId("pool-dryrun-fabric-a"));
    await waitFor(() => expect(dryruns).toHaveLength(2));
    expect(dryruns).toContainEqual({ pool: "fabric-a", protocol: "openai" });
    expect(dryruns).toContainEqual({ pool: "fabric-a", protocol: "anthropic" });
    await waitFor(() => screen.getByTestId("pool-dryrun-result-fabric-a"));
    const out = screen.getByTestId("pool-dryrun-result-fabric-a");
    expect(out.textContent).toContain("c1");
    expect(out.textContent).toContain("ok");
  });

  it("catalog 候选编辑：添加云候选 → PUT 新候选入列", async () => {
    const user = userEvent.setup();
    const puts: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^https?:\/\/[^/]+/, "");
      if (path === "/admin/pools" && (!init?.method || init.method === "GET")) {
        return jsonResponse(POOLS_VIEW);
      }
      if (path === "/admin/pools/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/pools" && init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        return jsonResponse({ ...POOLS_VIEW, revision: 3 });
      }
      throw new Error(`unexpected fetch: ${path} ${init?.method}`);
    }));
    renderPage();
    await waitFor(() => screen.getByTestId("pool-card-fabric-a"));
    await waitFor(() =>
      expect(screen.getByTestId("cand-add-source-fabric-a").querySelectorAll("option"))
        .toHaveLength(4));
    await user.selectOptions(screen.getByTestId("cand-add-source-fabric-a"), "cloud:prov/m3");
    await user.click(screen.getByTestId("cand-add-fabric-a"));
    await waitFor(() => expect(puts).toHaveLength(1));
    const cands = (puts[0] as { pools: Record<string, { candidates: Array<{ id: string; priority: number; kind: string; provider?: string; model_id?: string }> }> })
      .pools["fabric-a"].candidates;
    const added = cands[cands.length - 1];
    expect(added.kind).toBe("cloud");
    expect(added.provider).toBe("prov");
    expect(added.model_id).toBe("m3");
    expect(added.priority).toBe(5);
  });
});

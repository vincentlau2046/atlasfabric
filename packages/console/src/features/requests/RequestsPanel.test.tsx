import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RequestsPanel } from "./RequestsPanel";

/* legacy requests.js（B2 请求工作台）行为契约逐一锚定（P2 槽位7）：
 * - 过滤参数单源 ifRouter：控件变更 → navigate('requests', null, params) →
 *   route_params 发布 → 取数；深链初始参数自 parseHash 解析；
 * - 过滤先于分页：total/failed_total 同快照；分页固定首次响应的 until；
 *   page 1 Live 轮询（5s）不带 until（滚动窗），深页不轮询；
 * - 同键在途去重（保留有效性）+ seq 迟到丢弃 + 离页守卫 + loadedKey 命中不重发；
 * - 列选择 iff_req_cols 持久化（至少一列、损坏偏好过滤）；Live iff_req_live；
 * - 行展开：池安全投影 + 异常关联（模型+状态码+300s 推断，标注推断）；
 * - 窄屏 ≤720px 恒渲染优先级三列；键盘 Enter/Space 翻转展开。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const T = 1700000000;

function row(over: Record<string, unknown> = {}) {
  return {
    timestamp: T, model: "m-a", status: 200, tokens_in: 100, tokens_in_cached: 25,
    tokens_out: 50, ttft_ms: 120, duration_ms: 800.6, route: "local", key_name: "k1",
    agent: "claude-code", error: null, req_id: "r1", pool: null, ...over,
  };
}

const PAGE_OK = {
  logs: [
    row({ req_id: "r1" }),
    row({ req_id: "r2", status: 404, model: "m-b", tokens_in: 0, tokens_in_cached: 0 }),
    row({
      req_id: "r3", status: 500, model: "m-a", agent: "agent-x",
      pool: { name: "pool-a", route_kind: "cloud", target_port: null, retry_count: 1, fallback_count: 0 },
      error: null,
    }),
  ],
  count: 3, total: 120, failed_total: 3, until: T + 3600,
};

type Listener = (p?: unknown) => void;

function stubStore(localModels: unknown = null) {
  const listeners: Record<string, Listener[]> = {};
  vi.stubGlobal("store", {
    get: (k: string) => (k === "local_models" ? localModels : undefined),
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: () => true,
    forceRefresh: vi.fn(),
  });
  return { listeners };
}

function stubRouter(params: Record<string, string> | null = null) {
  vi.stubGlobal("ifRouter", {
    navigate: vi.fn(),
    parseHash: vi.fn(() => (params ? { view: "requests", params } : null)),
  });
  return (window as { ifRouter?: { navigate: ReturnType<typeof vi.fn> } }).ifRouter!;
}

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function okRouter(page: typeof PAGE_OK = PAGE_OK) {
  return fetchRouter((path) => {
    if (path.startsWith("/api/request_log")) return jsonResponse(page);
    if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
    return new Response(null, { status: 404 });
  });
}

function renderPanel(props: { active?: boolean; activeSeq?: number } = {}) {
  return render(
    <RequestsPanel active={props.active ?? true} activeSeq={props.activeSeq ?? 0} />,
  );
}

beforeEach(() => {
  localStorage.clear();
  window.location.hash = "#/requests";
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
  window.location.hash = "";
});

describe("RequestsPanel（P2 槽位7 请求工作台）", () => {
  it("两路落定渲染：计数行 + 分页器 + 默认 7 列表头 + 行单元格", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    renderPanel();
    expect(await screen.findByText(/共 120 条/)).toBeInTheDocument();
    expect(screen.getByText(/3 失败/)).toBeInTheDocument();
    expect(screen.getByText(/第 1 \/ 3 页/)).toBeInTheDocument();
    for (const h of ["时间", "状态", "模型", "客户端", "Tokens", "耗时", "缓存"]) {
      expect(screen.getByRole("columnheader", { name: h })).toBeInTheDocument();
    }
    // 时间单元格 HH:MM:SS；tokens 'in / out'；耗时 801ms（Math.round(800.6)，legacy 同款）
    const timeCell = document.querySelector('td[data-col="time"]');
    expect(timeCell?.textContent).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    // r1/r3 行单元格同值（同 tokens/dur/cache）→ 多重匹配用 getAllByText
    expect(screen.getAllByText("100 / 50").length).toBeGreaterThan(0);
    expect(screen.getAllByText("801ms").length).toBeGreaterThan(0);
    expect(screen.getAllByText("25.0%").length).toBeGreaterThan(0);
  });

  it("状态徽章分级：200 ok / 404 warn / 500 crit；缓存 in=0 → «—»", () => {
    // 同步渲染断言在取数前——骨架态；此处用已落数据直接驱动
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    renderPanel();
    return waitFor(() => {
      const ok = document.querySelector('td[data-col="status"] .badge.ok');
      const warn = document.querySelector('td[data-col="status"] .badge.warn');
      const crit = document.querySelector('td[data-col="status"] .badge.crit');
      expect(ok).not.toBeNull();
      expect(warn).not.toBeNull();
      expect(crit).not.toBeNull();
      // r2 tokens_in=0 → 缓存 —
      const cells = [...document.querySelectorAll('td[data-col="cache"]')];
      expect(cells.some((c) => c.textContent === "—")).toBe(true);
    });
  });

  it("过滤变更 → ifRouter.navigate（空值删参数；仅非空参数携带）", async () => {
    vi.stubGlobal("fetch", okRouter());
    const { listeners } = stubStore();
    const router = stubRouter();
    renderPanel();
    await screen.findByText(/共 120 条/);
    // 状态筛选 5xx
    const st = screen.getByLabelText("状态过滤") as HTMLSelectElement;
    await act(async () => {
      st.value = "5xx";
      st.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(router.navigate).toHaveBeenCalledWith("requests", null, { window: "24h", status: "5xx" });
    // 搜索 q：提交语义 = 原生 change（Enter/失焦，legacy requests.js:586 同款）；
    // 逐键 input 事件不触发 navigate（审查 Important-1：React onChange 逐键
    // navigate = 哈希历史 + 逐键重取）
    const se = screen.getByLabelText("搜索") as HTMLInputElement;
    const navCalls0 = router.navigate.mock.calls.length;
    await act(async () => {
      fireEvent.input(se, { target: { value: "partial" } });
    });
    expect(router.navigate).toHaveBeenCalledTimes(navCalls0);
    await act(async () => {
      fireEvent.change(se, { target: { value: "a=b&c" } });
    });
    expect(router.navigate).toHaveBeenCalledTimes(navCalls0 + 1);
    expect(router.navigate).toHaveBeenLastCalledWith("requests", null, { window: "24h", q: "a=b&c" });
    // route_params 回流（router 发布）→ applyParams + 重取（页 1 + until 清）
    const calls0 = (fetch as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => { listeners.route_params![0]!({ window: "1h", status: "5xx" }); });
    await waitFor(() => {
      const calls = (fetch as ReturnType<typeof vi.fn>).mock.calls;
      expect(calls.length).toBeGreaterThan(calls0);
      expect(calls.some((c) => String(c[0]) === "/api/request_log?window=1h&status=5xx&limit=50&offset=0")).toBe(true);
    });
  });

  it("深链初始参数：parseHash params → 初始取数带筛选 + 搜索框回填", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/api/request_log?window=7d&model=m%20a&q=abc&limit=50&offset=0") return jsonResponse(PAGE_OK);
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
      return new Response(null, { status: 404 });
    }));
    stubStore();
    stubRouter({ window: "7d", model: "m a", q: "abc" });
    renderPanel();
    await screen.findByText(/共 120 条/);
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]).includes("window=7d&model=m%20a"))).toBe(true);
    // 搜索框与深链 q 同步（defaultValue 先于 applyParams 渲染——审查 Minor-3）
    expect((screen.getByLabelText("搜索") as HTMLInputElement).value).toBe("abc");
  });

  it("翻页：until 锚定自 page-1 响应，深页携带；计数行固定窗口标注；边界 disabled", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/共 120 条/);
    // page 1 URL 不带 until
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]) === "/api/request_log?window=24h&limit=50&offset=0")).toBe(true);
    await user.click(screen.getByRole("button", { name: "下一页 ›" }));
    await waitFor(() => {
      expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]) === "/api/request_log?window=24h&limit=50&offset=50&until=1700003600")).toBe(true);
    });
    expect(screen.getByText(/第 2 \/ 3 页/)).toBeInTheDocument();
    expect(screen.getByText(/固定窗口/)).toBeInTheDocument();
    // 翻回沿用锚定 until（同快照语义）
    await user.click(screen.getByRole("button", { name: "‹ 上一页" }));
    await waitFor(() => {
      expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]) === "/api/request_log?window=24h&limit=50&offset=0&until=1700003600")).toBe(true);
    });
    // 边界：page 1 prev disabled（回到 page 1 后）
    await waitFor(() => {
      expect((screen.getByRole("button", { name: "‹ 上一页" }) as HTMLButtonElement).disabled).toBe(true);
    });
  });

  it("Live：默认开，5s tick 强制取数不带 until（滚动窗）；在途单飞；开关持久化", async () => {
    vi.useFakeTimers();
    let release: ((r: Response) => void) | null = null;
    const gate = new Promise<Response>((res) => { release = res; });
    let first = true;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/request_log")) {
        if (first) { first = false; return gate; }
        return jsonResponse(PAGE_OK);
      }
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
      return new Response(null, { status: 404 });
    }));
    stubStore();
    stubRouter();
    renderPanel();
    // 初始在途（gated）→ 5s tick 单飞跳过；释放后再 tick 才取数
    await act(async () => { await Promise.resolve(); });
    const calls0 = (fetch as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => { vi.advanceTimersByTime(5000); await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.length).toBe(calls0); // 单飞：在途跳过
    await act(async () => { release!(jsonResponse(PAGE_OK)); await Promise.resolve(); });
    await act(async () => { vi.advanceTimersByTime(5000); await Promise.resolve(); await Promise.resolve(); });
    const liveCalls = (fetch as ReturnType<typeof vi.fn>).mock.calls
      .filter((c) => String(c[0]).startsWith("/api/request_log") && !String(c[0]).includes("until="));
    expect(liveCalls.length).toBeGreaterThanOrEqual(1); // tick URL 无 until（滚动窗）
    // 关 Live → 持久化 + 停轮询（全程 fake timers；fireEvent 同步点击）
    const calls1 = (fetch as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => { vi.advanceTimersByTime(15000); await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.length).toBeGreaterThan(calls1);
    fireEvent.click(screen.getByRole("button", { name: "Live" }));
    expect(localStorage.getItem("iff_req_live")).toBe("0");
    expect(screen.getByRole("button", { name: "Live" }).getAttribute("aria-pressed")).toBe("false");
    const calls2 = (fetch as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => { vi.advanceTimersByTime(15000); await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.length).toBe(calls2); // 停轮询
  });

  it("同键在途去重（保留有效性）+ loadedKey 命中不重发", async () => {
    let release: ((r: Response) => void) | null = null;
    const gate = new Promise<Response>((res) => { release = res; });
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/request_log")) return gate;
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
      return new Response(null, { status: 404 });
    }));
    const { listeners } = stubStore();
    stubRouter();
    renderPanel();
    await act(async () => { await Promise.resolve(); });
    // 只数 request_log 调用——syncVisibility 每次激活都刷异常环（legacy 奇偶），
    // 去重语义针对同一取数端点
    const reqCalls = () => (fetch as ReturnType<typeof vi.fn>).mock.calls
      .filter((c) => String(c[0]).startsWith("/api/request_log")).length;
    const calls0 = reqCalls();
    // tab_active 进入（syncVisibility → fetchPage 去重守卫 no-op）
    await act(async () => { listeners.tab_active![0]!(); });
    expect(reqCalls()).toBe(calls0);
    // 释放落定后，同参数 route_params 回流 → loadedKey 命中 → 不重发
    await act(async () => { release!(jsonResponse(PAGE_OK)); await Promise.resolve(); });
    const calls1 = reqCalls();
    await act(async () => { listeners.route_params![0]!({ window: "24h" }); });
    expect(reqCalls()).toBe(calls1);
  });

  it("迟到响应丢弃：筛选切换后旧响应不写状态", async () => {
    let releaseOld: ((r: Response) => void) | null = null;
    const gateOld = new Promise<Response>((res) => { releaseOld = res; });
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/api/request_log?window=24h&limit=50&offset=0") return gateOld;
      if (path === "/api/request_log?window=1h&limit=50&offset=0") return jsonResponse({ ...PAGE_OK, total: 7, failed_total: 1 });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
      return new Response(null, { status: 404 });
    }));
    const { listeners } = stubStore();
    stubRouter();
    renderPanel();
    await act(async () => { await Promise.resolve(); });
    await act(async () => { listeners.route_params![0]!({ window: "1h" }); });
    expect(await screen.findByText(/共 7 条/)).toBeInTheDocument();
    // 旧 24h 响应迟到 → 不覆盖 1h 数据
    await act(async () => { releaseOld!(jsonResponse(PAGE_OK)); await Promise.resolve(); });
    expect(screen.getByText(/共 7 条/)).toBeInTheDocument();
  });

  it("错误态 + 重试；加载骨架；空态", async () => {
    let fail = true;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/request_log")) {
        return fail ? jsonResponse({ error: "x" }, 500) : jsonResponse({ ...PAGE_OK, logs: [], total: 0, failed_total: 0 });
      }
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [] });
      return new Response(null, { status: 404 });
    }));
    stubStore();
    stubRouter();
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findByText(/读取失败 — 请求日志暂不可取/)).toBeInTheDocument();
    fail = false;
    await user.click(screen.getByRole("button", { name: "重试" }));
    expect(await screen.findByText(/暂无请求记录 — 经代理发起请求后在此出现/)).toBeInTheDocument();
  });

  it("列选择：菜单开合、toggle 持久化 iff_req_cols、至少一列守卫、损坏偏好过滤", async () => {
    localStorage.setItem("iff_req_cols", JSON.stringify(["time", "time", "bogus", "status"]));
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/共 120 条/);
    // 损坏偏好：去重 + 非法剔除 → 仅 时间/状态 两列表头
    expect(screen.queryByRole("columnheader", { name: "模型" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "列 ▾" }));
    // 时间列 checkbox 取消 → 表头退场 + 持久化
    const timeBox = screen.getByLabelText("时间") as HTMLInputElement;
    await user.click(timeBox);
    expect(screen.queryByRole("columnheader", { name: "时间" })).toBeNull();
    expect(JSON.parse(localStorage.getItem("iff_req_cols")!)).toEqual(["status"]);
    // 至少一列：取消最后一列（状态）→ 守卫保留
    const statusBox = screen.getByLabelText("状态") as HTMLInputElement;
    await user.click(statusBox);
    expect(screen.getByRole("columnheader", { name: "状态" })).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem("iff_req_cols")!)).toEqual(["status"]);
  });

  it("行展开：点击/Enter 翻转、aria-expanded、池投影与池空、收起", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/共 120 条/);
    // 池投影展开
    await user.click(document.querySelector('tr[data-req-id="r3"]')!);
    expect(document.querySelector('tr[data-req-id="r3"]')!.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText(/池 pool-a/)).toBeInTheDocument();
    expect(screen.getByText(/重试 1/)).toBeInTheDocument();
    expect(screen.getByText(/回退 0/)).toBeInTheDocument();
    // 收起
    await user.click(document.querySelector('tr[data-req-id="r3"]')!);
    expect(document.querySelector('tr[data-req-id="r3"]')!.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(/池 pool-a/)).toBeNull();
    // 无池行 → 池 —
    await user.click(document.querySelector('tr[data-req-id="r1"]')!);
    expect(screen.getByText(/池 —/)).toBeInTheDocument();
    // 键盘：聚焦 r1 行按 Enter 翻转（展开→收起）
    const r1 = document.querySelector('tr[data-req-id="r1"]')! as HTMLElement;
    r1.focus();
    await user.keyboard("{Enter}");
    expect(r1.getAttribute("aria-expanded")).toBe("false");
    // Space 翻转 + 阻止滚动
    await user.keyboard(" ");
    expect(r1.getAttribute("aria-expanded")).toBe("true");
  });

  it("异常关联：模型+状态码+±300s 最近匹配 → 推断标注；无匹配 → «异常关联 —»", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path.startsWith("/api/request_log")) return jsonResponse(PAGE_OK);
      if (path.startsWith("/api/anomalies")) {
        return jsonResponse({ events: [
          { ts: T + 100, model: "m-a", status_code: 500, category: "upstream", message: "boom-近" },
          { ts: T + 5000, model: "m-a", status_code: 500, category: "upstream", message: "boom-远" },
          { ts: T + 50, model: "m-b", status_code: 500, category: "upstream", message: "boom-异模型" },
        ] });
      }
      return new Response(null, { status: 404 });
    }));
    stubStore();
    stubRouter();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/共 120 条/);
    await user.click(document.querySelector('tr[data-req-id="r3"]')!);
    // ±300s 内最近 = boom-近（5000s 距离超窗；异模型不参与）
    expect(screen.getByText(/异常关联（按模型\/时间推断）：/)).toBeInTheDocument();
    expect(screen.getByText(/boom-近/)).toBeInTheDocument();
    // 200 行无关联
    await user.click(document.querySelector('tr[data-req-id="r1"]')!);
    expect(screen.getAllByText(/异常关联 —/).length).toBeGreaterThanOrEqual(1);
  });

  it("窄屏 ≤720px：有效列恒为 时间/状态/模型 三列", async () => {
    vi.stubGlobal("matchMedia", vi.fn((q: string) => ({
      matches: q.includes("max-width: 720px"),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    stubRouter();
    renderPanel();
    await screen.findByText(/共 120 条/);
    const heads = [...document.querySelectorAll("th[data-col]")].map((h) => h.getAttribute("data-col"));
    expect(heads).toEqual(["time", "status", "model"]);
  });

  it("模型/客户端选项：local_models 两形兼容 + 选中注入；agent 页内 facet", async () => {
    vi.stubGlobal("fetch", okRouter());
    const { listeners } = stubStore({ discovered: ["m-a"], configured: [{ name: "m-c" }] });
    stubRouter();
    renderPanel();
    await screen.findByText(/共 120 条/);
    const md = screen.getByLabelText("模型过滤") as HTMLSelectElement;
    expect([...md.options].map((o) => o.value)).toEqual(["", "m-a", "m-c"]);
    // agent 页内 facet：claude-code + agent-x 去重
    const ag = screen.getByLabelText("客户端过滤") as HTMLSelectElement;
    expect([...ag.options].map((o) => o.value)).toEqual(["", "claude-code", "agent-x"]);
    // 选中模型不在目录 → 注入 option
    await act(async () => { listeners.route_params![0]!({ window: "24h", model: "m-retired" }); });
    await waitFor(() => {
      const md2 = screen.getByLabelText("模型过滤") as HTMLSelectElement;
      expect([...md2.options].map((o) => o.value)).toContain("m-retired");
    });
    // local_models 事件 → 选项刷新
    await act(async () => { listeners.local_models![0]!(); });
    expect(screen.getByLabelText("模型过滤")).toBeInTheDocument();
  });

  it("tab_active：进入取数+异常环；切离停 Live 不取数", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", okRouter());
    const store = stubStore();
    stubRouter();
    const { rerender } = render(
      <RequestsPanel active={false} activeSeq={0} />,
    );
    // 离页挂载：不取数
    await act(async () => { await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.filter((c) => String(c[0]).startsWith("/api/request_log"))).toHaveLength(0);
    // 进入：activeSeq bump → 取数 + anomalies
    rerender(<RequestsPanel active activeSeq={1} />);
    await act(async () => { await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]).startsWith("/api/request_log"))).toBe(true);
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.some((c) => String(c[0]).startsWith("/api/anomalies"))).toBe(true);
    // 离页：active=false → Live 停（不再有 request_log 新调用）
    const calls = (fetch as ReturnType<typeof vi.fn>).mock.calls.length;
    rerender(<RequestsPanel active={false} activeSeq={2} />);
    await act(async () => { vi.advanceTimersByTime(15000); await Promise.resolve(); });
    expect((fetch as ReturnType<typeof vi.fn>).mock.calls.length).toBe(calls);
    void store;
  });

  it("搜索 maxlength=64；窗口分段 1h/24h/7d（无 30d）", async () => {
    vi.stubGlobal("fetch", okRouter());
    stubStore();
    const router = stubRouter();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/共 120 条/);
    expect((screen.getByLabelText("搜索") as HTMLInputElement).maxLength).toBe(64);
    expect(screen.getByRole("button", { name: "1h" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "24h" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "7d" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "30d" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "7d" }));
    expect(router.navigate).toHaveBeenCalledWith("requests", null, { window: "7d" });
  });
});

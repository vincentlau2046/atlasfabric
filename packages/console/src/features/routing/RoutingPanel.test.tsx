/** 路由页面板测试（P2 槽位11 段2；legacy model-pools.js 行为契约逐一锚定）：
 * - 挂载五端点合并渲染；def/status 硬失败 → 错误页不崩；
 * - 轮询门：5s 周期 + document.hidden / 非本 TAB 跳过 + 在途去重；
 * - 冷却倒计时：runtime 拉取锚点 + 真实流逝秒数递减（非 tick 计数）；
 * - 开关 CAS：body 仅 {pool, enabled|strategy, expected_revision}；ok → note
 *   + revision 推进；409 → 常驻横幅 + 重新拉取 + 重试闭包用新基点；
 *   403 → 服务端 error 原文透出；
 * - 行内会话：替换全流程（目录懒预热 → validate → dry-run×2 → 应用 POST
 *   {...work, expected_revision}）；409 → diff 条保留 + 「重新选择」；
 *   迟到预览不启用新草稿（会话令牌在首个 await 前捕获）；
 * - 键盘流：E 展开/收起焦点池卡参数面板；Esc 一级撤会话、二级收面板；
 * - 目录预热：手势触发一次 + 在途/成功后零重复请求；失败 5s 冷却；
 * - 视图切换：卡片/链路树只翻可见性零取数；未配置卡创建流落 pools.flash。 */
import { act, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Mock } from "vitest";
import { RoutingPanel } from "./RoutingPanel";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const VIEW_CAND = (id: string, target: string, priority: number, over: Record<string, unknown> = {}) => ({
  id, kind: "local", target, priority, features: {}, evidence: { openai: "probe-ok" }, ...over,
});

const RAW_POOLS = () => ({
  schema_version: 1,
  pools: {
    alpha: {
      enabled: true, strategy: "priority_failover",
      allowed_locations: ["local", "cloud"], accept_declared: true,
      allow_cross_location: true, max_attempts: 2, deadline_ms: 60000,
      candidates: [
        { id: "c1", kind: "local", model_name: "m-a", priority: 1, declared_protocols: ["openai"] },
        { id: "c2", kind: "local", model_name: "m-b", priority: 2, declared_protocols: ["openai"] },
      ],
    },
  },
});

const DEF = () => ({
  revision: 7, configured: true, load_error: null, raw: RAW_POOLS(),
  pools: {
    alpha: {
      enabled: true, strategy: "priority_failover", allowed_locations: ["local", "cloud"],
      accept_declared: true, allow_cross_location: true, max_attempts: 2, deadline_ms: 60000,
      issues: [],
      candidates: [VIEW_CAND("c1", "m-a", 1), VIEW_CAND("c2", "m-b", 2)],
    },
  },
});

const STATUS = () => ({
  revision: 7,
  pools: { alpha: { enabled: true, issues: [], protocols: {
    openai: { chosen: "c1", error: null, decisions: [] },
    anthropic: { chosen: "c1", error: null, decisions: [] },
  } } },
});

const RUNTIME = (c2cooling: Record<string, unknown> | null = null) => ({
  pools: { alpha: { candidates: [
    { id: "c1", kind: "local", target: "m-a", fingerprint: "fa", active: true, vision: false,
      cooling: null, last_attempt: { ok: true, status: 200, age_s: 5 } },
    { id: "c2", kind: "local", target: "m-b", fingerprint: "fb", active: false, vision: false,
      cooling: c2cooling, last_attempt: null },
  ] } },
});

const LATENCY = { pools: { alpha: { c1: [{ age_s: 3, wall_ts: 1, ttft_ms: 120, total_ms: 240 }] } } };
const EVENTS = { pools: {} };
const CATALOG = {
  local: [
    { name: "m-a", active: true, engine: "vllm", protocols: ["openai"], vision: false, context_window: 8192 },
    { name: "m-b", active: false, engine: "vllm", protocols: ["openai"], vision: false, context_window: 4096 },
  ],
  cloud: [{ provider: "p1", model_id: "cm-1", protocols: ["openai"], vision: false, active: false }],
};

type MaybeAsync = Response | Promise<Response>;
type Over = {
  def?: unknown; status?: unknown; runtime?: unknown; catalog?: unknown;
  toggle?: (init?: RequestInit) => MaybeAsync;
  strategy?: (init?: RequestInit) => MaybeAsync;
  update?: (init?: RequestInit) => MaybeAsync;
  validate?: (init?: RequestInit) => MaybeAsync;
  dryRun?: (init?: RequestInit) => MaybeAsync;
};

function buildRouter(over: Over = {}) {
  const asRes = (v: unknown, fallback: () => unknown): Response => {
    const x = typeof v === "function" ? (v as () => unknown)() : v;
    if (x instanceof Response) return x;
    return jsonResponse(x ?? fallback());
  };
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    const method = (init?.method ?? "GET").toUpperCase();
    if (path === "/admin/model-pools/toggle") return over.toggle ? over.toggle(init) : jsonResponse({ ok: true, revision: 8 });
    if (path === "/admin/model-pools/strategy") return over.strategy ? over.strategy(init) : jsonResponse({ ok: true, revision: 8 });
    if (path === "/admin/model-pools/validate") return over.validate ? over.validate(init) : jsonResponse({ valid: true, issues: [] });
    if (path === "/admin/model-pools/dry-run") return over.dryRun ? over.dryRun(init) : jsonResponse({ chosen: "c2", error: null });
    if (path === "/admin/model-pools/catalog") return asRes(over.catalog, () => CATALOG);
    if (path === "/admin/model-pools/status") return asRes(over.status, STATUS);
    if (path === "/admin/model-pools/runtime") return asRes(over.runtime, () => RUNTIME());
    if (path === "/admin/model-pools/latency") return jsonResponse(LATENCY);
    if (path === "/admin/model-pools/events") return jsonResponse(EVENTS);
    if (path === "/admin/model-pools") {
      if (method === "POST") return over.update ? over.update(init) : jsonResponse({ ok: true, revision: 8 });
      return asRes(over.def, DEF);
    }
    return new Response(null, { status: 404 });
  });
}

function posts(router: Mock, path: string) {
  return router.mock.calls
    .filter(([u, i]) => String(u) === path
      && ((i as RequestInit | undefined)?.method ?? "GET").toUpperCase() === "POST")
    .map(([, i]) => JSON.parse(String((i as RequestInit).body)));
}

function snapshotGets(router: Mock) {
  return router.mock.calls.filter(([u]) => String(u).startsWith("/admin/model-pools")).length;
}

function catalogGets(router: Mock) {
  return router.mock.calls.filter(([u]) => String(u) === "/admin/model-pools/catalog").length;
}

async function mountPanel(router: Mock, props: { active?: boolean } = {}) {
  vi.stubGlobal("fetch", router);
  const utils = render(<RoutingPanel active={props.active ?? true} activeSeq={0} refreshSeq={0} />);
  await waitFor(() => expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull());
  return utils;
}

/** 预热目录并从 c1 卡替换 select 发起 replace 会话（等三段门完成、应用可用）。 */
async function startReplaceSession(router: Mock) {
  const title = document.querySelector('[data-mp-card="alpha"] .if-card-title')!;
  fireEvent.mouseOver(title);
  await waitFor(() => expect(catalogGets(router)).toBe(1));
  const sel = document.querySelector('[data-mp-inline-replace="alpha|c1"]') as HTMLSelectElement;
  expect(sel).not.toBeNull();
  fireEvent.change(sel, { target: { value: "local:m-b" } });
  await waitFor(() => expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).not.toBeNull());
  const applyBtn = await waitFor(() => {
    const b = [...document.querySelectorAll("button")].find((x) => x.textContent === "应用") as HTMLButtonElement;
    expect(b).toBeDefined();
    return b;
  });
  await waitFor(() => expect(applyBtn.disabled).toBe(false));
}

beforeEach(() => { window.localStorage.clear(); });
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe("RoutingPanel（P2 槽位11 段2）", () => {
  it("挂载五端点合并渲染：卡片、在役 pill、协议灯 ok", async () => {
    await mountPanel(buildRouter());
    const card = document.querySelector('[data-mp-card="alpha"]');
    expect(card).not.toBeNull();
    expect(card!.querySelector('[data-mp-cand-card="c1"] .mp-cand-inuse')).not.toBeNull();
    expect(card!.querySelector('[data-mp-lamp="openai"]')!.className).toContain("mp-lamp-ok");
    expect(card!.querySelector('[data-mp-lamp="anthropic"]')!.className).toContain("mp-lamp-ok");
    expect(card!.querySelector('[data-mp-cand-card="c2"]')).not.toBeNull();
  });

  it("def 硬失败 → 「拉取失败」错误页，不渲染卡也不崩", async () => {
    vi.stubGlobal("fetch", buildRouter({ def: jsonResponse({ error: "boom" }, 500) }));
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(document.querySelector(".mp-empty")?.textContent).toMatch(/拉取失败/));
    expect(document.querySelector('[data-mp-card="alpha"]')).toBeNull();
  });

  it("轮询门：5s 周期；document.hidden 与非本 TAB 跳过；切回恢复", async () => {
    vi.useFakeTimers();
    const router = buildRouter();
    vi.stubGlobal("fetch", router);
    const utils = render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull();
    const base = snapshotGets(router);
    expect(base).toBeGreaterThanOrEqual(5);
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(snapshotGets(router)).toBe(base + 5);
    const hiddenSpy = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(snapshotGets(router)).toBe(base + 5);   // 隐藏页零请求
    hiddenSpy.mockRestore();
    utils.rerender(<RoutingPanel active={false} activeSeq={1} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(snapshotGets(router)).toBe(base + 5);   // 非本 TAB 零请求
    utils.rerender(<RoutingPanel active activeSeq={2} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(snapshotGets(router)).toBeGreaterThan(base + 5);   // 进入视图立即重取
  });

  it("冷却倒计时：以拉取时刻为锚按流逝秒递减（1:30 → 1:28）", async () => {
    vi.useFakeTimers();
    const router = buildRouter({ runtime: RUNTIME({ remaining_s: 90, reason: "cooldown", probing: false }) });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(document.querySelector('[data-mp-cand-card="c2"]')!.textContent).toContain("冷却 1:30 (cooldown)");
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(document.querySelector('[data-mp-cand-card="c2"]')!.textContent).toContain("冷却 1:28 (cooldown)");
  });

  it("冷却环 --p 内联值是无单位数字（routing.css 用 calc(var(--p,100) * 1%) 消费）", async () => {
    vi.useFakeTimers();
    const router = buildRouter({ runtime: RUNTIME({ remaining_s: 90, reason: "cooldown", probing: false }) });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    const ring = document.querySelector<HTMLElement>('[data-mp-ring="alpha|c2"]');
    expect(ring).not.toBeNull();
    // 首帧可以使用样式表的满环默认值；真实倒计时到 88/90 时应给 CSS 无单位的 98。
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(ring!.style.getPropertyValue("--p")).toBe("98");
  });

  it("已载入后必需端点失效：显示失败、不让旧状态继续接受写操作，恢复后卡片重现", async () => {
    vi.useFakeTimers();
    let unavailable = false;
    const router = buildRouter({ status: () => unavailable ? jsonResponse({}, 503) : STATUS() });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(document.querySelector('input[data-mp-pool="alpha"]')).not.toBeNull();
    unavailable = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(document.querySelector('[role="alert"]')?.textContent).toMatch(/拉取失败/);
    expect(document.querySelector('input[data-mp-pool="alpha"]')).toBeNull();
    unavailable = false;
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(document.querySelector('[role="alert"]')).toBeNull();
    expect(document.querySelector('input[data-mp-pool="alpha"]')).not.toBeNull();
  });

  it("接入片段可以在弹窗内核对和手动复制，无需剪贴板权限", async () => {
    await mountPanel(buildRouter());
    fireEvent.click(document.querySelector('[data-mp-snippet="alpha"]')!);
    const snippets = Array.from(document.querySelectorAll('[role="dialog"] pre'), (p) => p.textContent);
    expect(snippets).toHaveLength(2);
    expect(snippets[0]).toContain("client.chat.completions.create(");
    expect(snippets[1]).toContain("client.messages.create(");
    for (const text of snippets) expect(text).toContain('model="fabric-alpha"');
  });

  it("未配置池只有建议模型时可显式预览，撤销后同一模型可重选，不会自动写配置", async () => {
    const router = buildRouter({ catalog: { local: [CATALOG.local[0]], cloud: [] } });
    await mountPanel(router);
    fireEvent.click(screen_tab("fabric-flash"));
    const card = document.querySelector('[data-mp-card="flash"]')!;
    fireEvent.focus(card.querySelector("select")!);
    await waitFor(() => expect(card.querySelector("select")!.value).toBe("local:m-a"));
    const previewSuggested = () => {
      const btn = Array.from(card.querySelectorAll("button")).find((b) => b.textContent === "预览建池");
      expect(btn).toBeDefined();
      fireEvent.click(btn!);
    };
    expect(posts(router, "/admin/model-pools/validate")).toHaveLength(0);
    previewSuggested();
    const enabled = () => expect(card.querySelector<HTMLButtonElement>('[data-mp-inline-apply]')?.disabled).toBe(false);
    await waitFor(enabled);
    fireEvent.click(card.querySelector('[data-mp-inline-cancel]')!);
    expect(card.querySelector('[data-mp-inline-bar]')).toBeNull();
    previewSuggested();
    await waitFor(enabled);
    expect(posts(router, "/admin/model-pools/validate")).toHaveLength(2);
    expect(posts(router, "/admin/model-pools")).toHaveLength(0);
  });

  it("撤销建池会话后下拉回到建议项，可以再选刚撤销的非默认模型", async () => {
    const router = buildRouter();
    await mountPanel(router);
    fireEvent.click(screen_tab("fabric-flash"));
    const card = document.querySelector('[data-mp-card="flash"]')!;
    const select = card.querySelector("select")!;
    fireEvent.focus(select);
    await waitFor(() => expect(select.value).toBe("local:m-a"));
    fireEvent.change(select, { target: { value: "local:m-b" } });
    await waitFor(() => expect(card.querySelector('[data-mp-inline-bar]')?.textContent).toContain("m-b"));
    fireEvent.click(card.querySelector('[data-mp-inline-cancel]')!);
    expect(select.value).toBe("local:m-a");
    fireEvent.change(select, { target: { value: "local:m-b" } });
    await waitFor(() => expect(card.querySelector('[data-mp-inline-bar]')?.textContent).toContain("m-b"));
    expect(posts(router, "/admin/model-pools")).toHaveLength(0);
  });

  it("开关 CAS：body 仅 {pool, enabled, expected_revision}；ok → note + 无横幅", async () => {
    const router = buildRouter();
    await mountPanel(router);
    fireEvent.click(document.querySelector('input[data-mp-pool="alpha"]')!);
    await waitFor(() => expect(posts(router, "/admin/model-pools/toggle")).toHaveLength(1));
    expect(posts(router, "/admin/model-pools/toggle")[0]).toEqual({ pool: "alpha", enabled: false, expected_revision: 7 });
    await waitFor(() => expect(document.querySelector(".af-models-note")?.textContent).toBe("已停用 fabric-alpha"));
    expect(document.querySelector('[data-mp-action-banner="1"]')).toBeNull();
  });

  it("开关 409 → 横幅 + 重拉配置 + 重试用新基点（revision 8）", async () => {
    let toggleCount = 0;
    let defGets = 0;
    const router = buildRouter({
      toggle: () => {
        toggleCount += 1;
        return toggleCount === 1
          ? jsonResponse({ status: "revision_conflict", current_revision: 8 }, 409)
          : jsonResponse({ ok: true, revision: 9 });
      },
      def: () => {
        defGets += 1;
        return { ...DEF(), revision: defGets > 1 ? 8 : 7 };
      },
    });
    await mountPanel(router);
    const defGets0 = defGets;
    fireEvent.click(document.querySelector('input[data-mp-pool="alpha"]')!);
    await waitFor(() => expect(document.querySelector('[data-mp-action-banner="1"]')).not.toBeNull());
    expect(document.querySelector(".af-models-note")?.textContent).toContain("冲突");
    await waitFor(() => expect(defGets).toBeGreaterThan(defGets0));   // 已刷新
    fireEvent.click(document.querySelector('[data-mp-banner-action="1"]')!);
    await waitFor(() => expect(toggleCount).toBe(2));
    expect(posts(router, "/admin/model-pools/toggle")[1]!.expected_revision).toBe(8);
  });

  it("开关 403 → 服务端 error 原文透出（note + 横幅重试）", async () => {
    const router = buildRouter({
      toggle: () => jsonResponse({ error: "API key 未授权此操作" }, 403),
    });
    await mountPanel(router);
    fireEvent.click(document.querySelector('input[data-mp-pool="alpha"]')!);
    await waitFor(() => expect(document.querySelector(".af-models-note")?.textContent).toContain("API key 未授权此操作"));
    expect(document.querySelector('[data-mp-banner-action="1"]')!.textContent).toBe("重试");
  });

  it("回退策略 CAS：body {pool, strategy: first_only, expected_revision}；note 回退路由已关闭", async () => {
    const router = buildRouter();
    await mountPanel(router);
    fireEvent.click(document.querySelector('input[data-mp-strategy="alpha"]')!);
    await waitFor(() => expect(posts(router, "/admin/model-pools/strategy")).toHaveLength(1));
    expect(posts(router, "/admin/model-pools/strategy")[0]).toEqual({
      pool: "alpha", strategy: "first_only", expected_revision: 7,
    });
    await waitFor(() => expect(document.querySelector(".af-models-note")?.textContent).toBe("fabric-alpha 回退路由已关闭"));
  });

  it("替换候选全流程：目录预热 → validate → dry-run×2 → 应用 POST {...work, expected_revision}", async () => {
    const router = buildRouter();
    await mountPanel(router);
    await startReplaceSession(router);
    expect(posts(router, "/admin/model-pools/validate")).toHaveLength(1);
    const dry = posts(router, "/admin/model-pools/dry-run");
    expect(dry).toHaveLength(2);
    expect(dry.map((d) => d.protocol).sort()).toEqual(["anthropic", "openai"]);
    expect(dry[0]!.pool).toBe("alpha");
    fireEvent.click([...document.querySelectorAll("button")].find((b) => b.textContent === "应用")!);
    await waitFor(() => expect(posts(router, "/admin/model-pools")).toHaveLength(1));
    const upd = posts(router, "/admin/model-pools")[0]!;
    expect(upd.expected_revision).toBe(7);
    expect(upd.pools.alpha.candidates[0].model_name).toBe("m-b");   // 替换生效
    expect(upd.pools.alpha.candidates[0].priority).toBe(1);   // D4 继承原优先级
    await waitFor(() => expect(document.querySelector(".af-models-note")?.textContent).toBe("已更新 fabric-alpha"));
    expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).toBeNull();   // 会话清空
  });

  it("应用 409 → 横幅「重新选择」+ diff 条保留；点重新选择后会话清空", async () => {
    const router = buildRouter({
      update: () => jsonResponse({ status: "revision_conflict", current_revision: 9 }, 409),
    });
    await mountPanel(router);
    await startReplaceSession(router);
    fireEvent.click([...document.querySelectorAll("button")].find((b) => b.textContent === "应用")!);
    await waitFor(() => expect(document.querySelector('[data-mp-action-banner="1"]')).not.toBeNull());
    expect(document.querySelector('[data-mp-action-banner="1"]')!.textContent).toContain("重新选择替换目标");
    expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).not.toBeNull();   // diff 条保留供对照
    fireEvent.click(document.querySelector('[data-mp-banner-action="1"]')!);
    await waitFor(() => expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).toBeNull());
  });

  it("迟到预览不启用新草稿：撤销后 validate/dry-run 迟到，会话不复活", async () => {
    let resolveValidate: (r: Response) => void = () => {};
    const router = buildRouter({
      validate: () => new Promise<Response>((res) => { resolveValidate = res; }),
    });
    await mountPanel(router);
    const title = document.querySelector('[data-mp-card="alpha"] .if-card-title')!;
    fireEvent.mouseOver(title);
    await waitFor(() => expect(catalogGets(router)).toBe(1));
    fireEvent.change(document.querySelector('[data-mp-inline-replace="alpha|c1"]') as HTMLSelectElement,
      { target: { value: "local:m-b" } });
    await waitFor(() => expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')?.textContent).toContain("预览中"));
    fireEvent.click(document.querySelector('[data-mp-inline-cancel="1"]')!);
    expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).toBeNull();
    await act(async () => { resolveValidate(jsonResponse({ valid: true, issues: [] })); });
    await act(async () => {});   // 冲干涸 三段门后续 microtask
    expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).toBeNull();
    expect(document.body.textContent).not.toContain("预览中");
    expect(posts(router, "/admin/model-pools")).toHaveLength(0);
  });

  it("键盘流：E 展开焦点池卡参数面板，Esc 收起；Esc 一级先撤会话", async () => {
    const router = buildRouter();
    await mountPanel(router);
    const card = document.querySelector('[data-mp-card="alpha"]')!;
    fireEvent.keyDown(card, { key: "e" });
    expect(document.querySelector('[data-mp-params="alpha"]')).not.toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.querySelector('[data-mp-params="alpha"]')).toBeNull();
    // 一级：会话在场时 Esc 撤会话（面板未展开不受影响）
    await startReplaceSession(router);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.querySelector('[data-mp-inline-bar="alpha|c1"]')).toBeNull();
  });

  it("目录预热：成功手势一次 + 二次手势零重复请求", async () => {
    const router = buildRouter();
    await mountPanel(router);
    const title = document.querySelector('[data-mp-card="alpha"] .if-card-title')!;
    fireEvent.mouseOver(title);
    await waitFor(() => expect(catalogGets(router)).toBe(1));
    fireEvent.mouseOver(title);
    await act(async () => {});
    expect(catalogGets(router)).toBe(1);   // 成功后手势直读缓存
    expect(posts(router, "/admin/model-pools")).toHaveLength(0);   // 预热零写请求
  });

  it("目录预热失败 → 5s 冷却内不重试，冷却后手势可重试", async () => {
    vi.useFakeTimers();
    const router = buildRouter({ catalog: jsonResponse({ error: "x" }, 500) });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(catalogGets(router)).toBe(0);   // 普通渲染/轮询不产生目录请求
    const title = document.querySelector('[data-mp-card="alpha"] .if-card-title')!;
    fireEvent.mouseOver(title);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(catalogGets(router)).toBe(1);
    fireEvent.mouseOver(title);
    await act(async () => { await vi.advanceTimersByTimeAsync(100); });
    expect(catalogGets(router)).toBe(1);   // 冷却内不叠加
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    fireEvent.mouseOver(title);
    await act(async () => { await vi.advanceTimersByTimeAsync(20); });
    expect(catalogGets(router)).toBe(2);
  });

  it("视图切换：卡片/链路树只翻可见性，零取数", async () => {
    const router = buildRouter();
    await mountPanel(router);
    const before = snapshotGets(router);
    fireEvent.click(document.querySelector('[data-mp-view="tree"]')!);
    expect(document.querySelector('[data-mp-tree-pool="alpha"]')).not.toBeNull();
    expect(document.querySelector('[data-mp-cards-view="1"]')!.className).toContain("mp-view-hidden");
    await act(async () => {});
    expect(snapshotGets(router)).toBe(before);
    fireEvent.click(document.querySelector('[data-mp-view="cards"]')!);
    expect(document.querySelector('[data-mp-tree-view="1"]')!.className).toContain("mp-view-hidden");
    expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull();
  });

  it("未配置卡创建流：fabric-flash 选模 → create 会话 → 应用落 pools.flash", async () => {
    const router = buildRouter();
    await mountPanel(router);
    fireEvent.click(screen_tab("fabric-flash"));
    const flashTitle = document.querySelector('[data-mp-card="flash"] .if-card-title')!;
    fireEvent.mouseOver(flashTitle);
    await waitFor(() => expect(catalogGets(router)).toBe(1));
    fireEvent.change(document.querySelector('[data-mp-card="flash"] .mp-config-line select') as HTMLSelectElement,
      { target: { value: "local:m-a" } });
    await waitFor(() => expect(document.querySelector('[data-mp-inline-bar="flash|flash-1"]')).not.toBeNull());
    await waitFor(() => {
      const b = [...document.querySelectorAll("button")].find((x) => x.textContent === "应用") as HTMLButtonElement;
      expect(b.disabled).toBe(false);
    });
    fireEvent.click([...document.querySelectorAll("button")].find((b) => b.textContent === "应用")!);
    await waitFor(() => expect(posts(router, "/admin/model-pools")).toHaveLength(1));
    const upd = posts(router, "/admin/model-pools")[0]!;
    expect(upd.expected_revision).toBe(7);
    expect(upd.pools.flash.candidates[0]).toMatchObject({ id: "flash-1", kind: "local", model_name: "m-a", priority: 1 });
  });
});

function screen_tab(label: string): HTMLElement {
  const tabs = [...document.querySelectorAll('[role="tab"]')] as HTMLElement[];
  const t = tabs.find((x) => x.textContent?.includes(label));
  if (!t) throw new Error(`tab not found: ${label}`);
  return t;
}

describe("RoutingPanel 段3 评审修复（F1/F2/F4/F6）", () => {
  const RAW_BETA = (deadline: number, attempts = 3) => ({
    enabled: true, strategy: "priority_failover", accept_declared: true,
    allow_cross_location: false, max_attempts: attempts, deadline_ms: deadline,
    candidates: [
      { id: "d1", kind: "local", model_name: "m-a", priority: 1, declared_protocols: ["openai"] },
    ],
  });
  const DEF2 = () => ({
    revision: 7, configured: true, load_error: null,
    raw: { ...RAW_POOLS(), pools: { ...RAW_POOLS().pools, beta: RAW_BETA(45000) } },
    pools: {
      ...DEF().pools,
      beta: {
        enabled: true, strategy: "priority_failover", allowed_locations: ["local"],
        accept_declared: true, allow_cross_location: false, max_attempts: 3, deadline_ms: 45000,
        issues: [],
        candidates: [VIEW_CAND("d1", "m-a", 1)],
      },
    },
  });
  const STATUS2 = () => ({
    revision: 7,
    pools: {
      ...STATUS().pools,
      beta: { enabled: true, issues: [], protocols: {
        openai: { chosen: "d1", error: null, decisions: [] },
        anthropic: { chosen: null, error: null, decisions: [] },
      } },
    },
  });
  const RUNTIME2 = () => ({
    pools: {
      ...RUNTIME().pools,
      beta: { candidates: [
        { id: "d1", kind: "local", target: "m-a", fingerprint: "fd", active: true, vision: false,
          cooling: null, last_attempt: null },
      ] },
    },
  });
  const c1Cooling = () => ({ pools: { alpha: { candidates: [
    { id: "c1", kind: "local", target: "m-a", fingerprint: "fa", active: false, vision: false,
      cooling: { remaining_s: 120, reason: "cooldown", probing: false }, last_attempt: null },
    { id: "c2", kind: "local", target: "m-b", fingerprint: "fb", active: true, vision: false,
      cooling: null, last_attempt: null },
  ] } } });
  const c1Healthy = () => ({ pools: { alpha: { candidates: [
    { id: "c1", kind: "local", target: "m-a", fingerprint: "fa", active: true, vision: false,
      cooling: null, last_attempt: null },
    { id: "c2", kind: "local", target: "m-b", fingerprint: "fb", active: false, vision: false,
      cooling: null, last_attempt: null },
  ] } } });

  it("F4 池 tab 点击立即切换选中（不经下一次渲染节拍），存储禁用仍可切", async () => {
    const router = buildRouter({ def: DEF2, status: STATUS2, runtime: RUNTIME2 });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull());
    const selTab = document.querySelector('[role="tab"][aria-selected="true"]') as HTMLElement;
    const other = selTab.textContent!.includes("alpha") ? "beta" : "alpha";
    const setErr = vi.spyOn(Storage.prototype, "setItem")
      .mockImplementation(() => { throw new Error("blocked"); });
    fireEvent.click(screen_tab(`fabric-${other}`));
    setErr.mockRestore();
    expect(document.querySelector(`[data-tab-id="${other}"]`)!.getAttribute("hidden")).toBeNull();
    expect(screen_tab(`fabric-${other}`).getAttribute("aria-selected")).toBe("true");
  });

  it("F4 键盘 ArrowRight 切换选中并移动 roving 焦点", async () => {
    const router = buildRouter({ def: DEF2, status: STATUS2, runtime: RUNTIME2 });
    vi.stubGlobal("fetch", router);
    render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull());
    const tabs = [...document.querySelectorAll('[role="tab"]')] as HTMLElement[];
    expect(tabs.length).toBeGreaterThanOrEqual(2);
    const cur = tabs.findIndex((t) => t.getAttribute("aria-selected") === "true");
    const nxt = Math.min(cur + 1, tabs.length - 1);
    tabs[cur]!.focus();
    fireEvent.keyDown(tabs[cur]!, { key: "ArrowRight" });
    expect(tabs[nxt]!.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(tabs[nxt]);
  });

  it("F2 高级面板每次打开从当前快照取值——轮询后打开不带陈旧字段，预览不覆写他人修改", async () => {
    let defNow: () => unknown = DEF2;
    const router = buildRouter({ def: () => defNow(), status: STATUS2, runtime: RUNTIME2 });
    vi.stubGlobal("fetch", router);
    const utils = render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(document.querySelector('[data-mp-card="alpha"]')).not.toBeNull());
    // 下一轮快照：另一编辑者把 beta deadline 改为 90000（revision 8，raw 同步）
    defNow = () => {
      const d = DEF2();
      return { ...d, revision: 8,
        raw: { ...RAW_POOLS(), pools: { ...RAW_POOLS().pools, beta: RAW_BETA(90000) } },
        pools: { ...d.pools, beta: { ...d.pools.beta!, deadline_ms: 90000 } } };
    };
    utils.rerender(<RoutingPanel active activeSeq={1} refreshSeq={0} />);
    await waitFor(() => expect(snapshotGets(router)).toBeGreaterThanOrEqual(10));
    fireEvent.click(document.querySelector('[data-mp-params-toggle="beta"]')!);
    const dm = document.querySelector('[data-mp-param="deadline_ms"]') as HTMLInputElement;
    expect(dm.value).toBe("90000");
    const ma = document.querySelector('[data-mp-param="max_attempts"]') as HTMLInputElement;
    fireEvent.change(ma, { target: { value: "5" } });
    fireEvent.click([...document.querySelectorAll("button")].find((b) => b.textContent === "预览")!);
    await waitFor(() => expect(document.querySelector('[data-mp-inline-bar="beta|"]')).not.toBeNull());
    const applyBtn = [...document.querySelectorAll("button")]
      .find((b) => b.textContent === "应用") as HTMLButtonElement;
    await waitFor(() => expect(applyBtn.disabled).toBe(false));
    fireEvent.click(applyBtn);
    await waitFor(() => expect(posts(router, "/admin/model-pools")).toHaveLength(1));
    const upd = posts(router, "/admin/model-pools")[0]!;
    expect(upd.expected_revision).toBe(8);
    expect(upd.pools.beta.deadline_ms).toBe(90000);
    expect(upd.pools.beta.max_attempts).toBe(5);
  });

  it("F6 降级 dismiss 在异常态结束后重臂——恢复后再复发横幅重新可见", async () => {
    let rtNow: () => unknown = c1Cooling;
    const router = buildRouter({ runtime: () => rtNow() });
    vi.stubGlobal("fetch", router);
    const utils = render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(document.querySelector('[data-mp-card="alpha"] .mp-degrade')).not.toBeNull());
    fireEvent.click(document.querySelector('[data-mp-card="alpha"] .mp-degrade-x')!);
    expect(document.querySelector('[data-mp-card="alpha"] .mp-degrade')).toBeNull();
    rtNow = c1Healthy;
    utils.rerender(<RoutingPanel active activeSeq={1} refreshSeq={0} />);
    await waitFor(() => expect(snapshotGets(router)).toBeGreaterThanOrEqual(10));
    expect(document.querySelector('[data-mp-card="alpha"] .mp-degrade')).toBeNull();
    rtNow = c1Cooling;
    utils.rerender(<RoutingPanel active activeSeq={2} refreshSeq={0} />);
    await waitFor(() => expect(snapshotGets(router)).toBeGreaterThanOrEqual(15));
    expect(document.querySelector('[data-mp-card="alpha"] .mp-degrade')).not.toBeNull();
  });

  it("F1 首快照在途时离页：中止剩余端点、不为隐藏页写状态", async () => {
    let releaseDef: (() => void) | null = null;
    const defGate = new Promise<Response>((res) => {
      releaseDef = () => res(jsonResponse(DEF()));
    });
    const router = vi.fn(async (url: string | URL) => {
      const path = typeof url === "string" ? url : url.pathname;
      if (path === "/admin/model-pools") return defGate;
      if (path === "/admin/model-pools/status") return jsonResponse(STATUS());
      if (path === "/admin/model-pools/runtime") return jsonResponse(RUNTIME());
      if (path === "/admin/model-pools/latency") return jsonResponse(LATENCY);
      if (path === "/admin/model-pools/events") return jsonResponse(EVENTS);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", router);
    const utils = render(<RoutingPanel active activeSeq={0} refreshSeq={0} />);
    await waitFor(() => expect(router.mock.calls
      .filter(([u]) => String(u) === "/admin/model-pools")).toHaveLength(1));
    const calls = (p: string) => router.mock.calls.filter(([u]) => String(u) === p).length;
    expect(calls("/admin/model-pools/status")).toBe(0);
    utils.rerender(<RoutingPanel active={false} activeSeq={1} refreshSeq={0} />);
    await act(async () => { releaseDef!(); });
    expect(calls("/admin/model-pools/status")).toBe(0);
    expect(document.querySelector('[role="alert"]')).toBeNull();
  });
});

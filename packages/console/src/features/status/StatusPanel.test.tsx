/** 状态总览面板测试（P2 槽位9；legacy overview.js 884 行契约钉死）：
 * §C3 活跃卡无 uptime、引导至模型页；态势卡 F12 数值累加/快捷项/最近五条
 * 口径；F-F 警告数 TTL/陈旧标注；异常 top3 TTL/失败降级；设备遥测能力门控
 * 与新鲜度徽章（F4）；遥测带 shell 级 seam（sync_meta 无条件命令式刷新）；
 * 系统维护确认弹窗与严格结果判定（toast→note 配方）。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StatusPanel } from "./StatusPanel";

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function baseSnap(over: Record<string, unknown> = {}) {
  return {
    models: [
      { name: "m-vllm", type: "vllm", active: true, quantization: "NVFP4",
        context_window: 128000, served_name: "s-vllm" },
      { name: "m-cf", type: "comfyui", mode: "shared", active: true, quantization: null },
    ],
    active_services: ["m-vllm", "m-cf"],
    services_info: {
      "m-vllm": { type: "vllm", port: 8001 },
      "m-cf": { type: "comfyui", port: 8009 },
    },
    sleep_states: {},
    token_stats: {},
    cpu: { pct: 12.3 },
    device: null,
    gpu_util: {},
    gpu: {},
    memory_kind: "unknown",
    history: [],
    request_log: [],
    switch_target: null,
    ...over,
  };
}

type Listener = (p?: unknown) => void;

function stubStore(snap: Record<string, unknown>, opts: { sampleAge?: number | null } = {}) {
  const listeners: Record<string, Listener[]> = {};
  const store = {
    get: (k: string) => snap[k],
    set: vi.fn(),
    on: (key: string, cb: Listener) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: vi.fn(() => true),
    forceRefresh: vi.fn(),
    deviceSampleAge: vi.fn(() => opts.sampleAge ?? null),
  };
  vi.stubGlobal("store", store);
  return { listeners, store };
}

function stubRouter() {
  vi.stubGlobal("ifRouter", { navigate: vi.fn(), parseHash: vi.fn(() => null) });
  return (window as { ifRouter?: { navigate: ReturnType<typeof vi.fn> } }).ifRouter!;
}

type Route = (path: string) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, _init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path);
  });
}

function anomRouter(over: { top?: unknown; warn?: unknown; fail?: boolean } = {}) {
  return fetchRouter((path) => {
    if (path.startsWith("/api/anomalies?limit=3")) {
      if (over.fail) return new Response("boom", { status: 500 });
      return jsonResponse(over.top ?? { events: [
        { ts: 1700000000, severity: "critical", message: "重启失败" },
        { ts: 1700000100, severity: "warning", message: "延迟抖动" },
        { ts: 1700000200, severity: "info", message: "提示" },
      ], count: 3 });
    }
    if (path.startsWith("/api/anomalies?severity=warning")) {
      if (over.fail) return new Response("boom", { status: 500 });
      return jsonResponse(over.warn ?? { events: [{}, {}], count: 7 });
    }
    if (path === "/switch" || path === "/reconcile" || path === "/reload-config" || path === "/reset") {
      return jsonResponse({ status: "ok" });
    }
    return new Response(null, { status: 404 });
  });
}

const RAIL_HTML = `
<div id="telemetryRail">
  <div id="trSegMem"><span class="tr-label"></span><span class="tr-unit"></span></div>
  <div id="trSegUtil"></div><div id="trSegPwr"></div>
  <div id="trSegTemp"></div><div id="trSegClock"></div>
</div>
<span id="trVram"></span><div id="trVramFill" class="tr-fill"></div>
<div id="trMemBudget" class="tr-budget" hidden></div>
<span id="trUtil"></span><div id="trUtilFill" class="tr-fill"></div>
<span id="trPwr"></span><div id="trPwrFill" class="tr-fill"></div>
<span id="trTemp"></span><div id="trTempFill" class="tr-fill"></div>
<span id="trClock"></span><div id="trClockFill" class="tr-fill"></div>`;

function renderPanel(props: { active?: boolean; activeSeq?: number; refreshSeq?: number } = {}) {
  return render(
    <StatusPanel active={props.active ?? true} activeSeq={props.activeSeq ?? 0} refreshSeq={props.refreshSeq ?? 0} />,
  );
}

describe("活跃模型卡（§C3：无 uptime + 引导至模型页）", () => {
  it("快照未到达 → 加载中… skeleton", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ models: undefined }));
    renderPanel();
    expect(screen.getByText("加载中…")).toBeInTheDocument();
    expect(document.querySelectorAll(".skeleton-row").length).toBeGreaterThan(0);
  });

  it("主名 = served_name（内部名进 title）+ 引擎徽标 + 端口 + context/precision", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap());
    renderPanel();
    const title = screen.getByText("s-vllm");
    expect(title).toHaveAttribute("title", "m-vllm");
    expect(screen.getByText("vLLM")).toBeInTheDocument();
    expect(screen.getByText(":8001")).toBeInTheDocument();
    expect(screen.getByText("128K")).toBeInTheDocument(); // fmtCtx 128000
    expect(screen.getByText("NVFP4")).toBeInTheDocument();
  });

  it("运行卡 Wake disabled；休眠卡 Stop/Sleep disabled + wake enabled", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ sleep_states: { "m-cf": "l2" } }));
    renderPanel();
    const stops = screen.getAllByRole("button", { name: /Stop/ });
    const wakes = screen.getAllByRole("button", { name: /Wake/ });
    expect(stops[0]).toBeEnabled();          // m-vllm running
    expect(stops[1]).toBeDisabled();         // m-cf sleeping
    expect(wakes[0]).toBeDisabled();
    expect(wakes[1]).toBeEnabled();
  });

  it("无活跃模型 → 空态 + 前往模型 navigate(models)", () => {
    const router = stubRouter();
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ active_services: [] }));
    renderPanel();
    expect(screen.getByText("无活跃模型")).toBeInTheDocument();
    expect(screen.getByText("GPU 空闲")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /前往模型/ }));
    expect(router.navigate).toHaveBeenCalledWith("models", null);
  });

  it("Stop 引导至模型页 + note「在推理页操作」（read-mostly 纪律）", () => {
    const router = stubRouter();
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getAllByRole("button", { name: /Stop/ })[0]);
    expect(router.navigate).toHaveBeenCalledWith("models", null);
    expect(screen.getByText("在推理页操作")).toBeInTheDocument();
  });
});

describe("态势卡（F12 累加 / 快捷项 / 最近五条口径）", () => {
  it("今日请求 UTC：local+cloud 同日合并、字符串数字按数累加不拼接", () => {
    vi.stubGlobal("fetch", anomRouter());
    // 桶键 = UTC 今日（组件口径）——固定日期在 UTC 跨日后会掉桶（时间炸弹）
    const today = new Date().toISOString().slice(0, 10);
    stubStore(baseSnap({
      token_stats: {
        local: { [today]: { a: { requests: 5 }, b: { requests: "3" } } },
        cloud: { [today]: { c: { requests: 2.9 } } },
      },
    }));
    renderPanel();
    // 选择器钉 KPI dd（尾点 caption <b> 在尾日==今日时合法同值，裸 getByText 会撞）
    expect(screen.getByText("10", { selector: "dd.mono" })).toBeInTheDocument(); // 5+3+floor(2.9)
  });

  it("切换中指示 switch_target；无 target 为空行", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ switch_target: "m-nf" }));
    renderPanel();
    expect(screen.getByText("切换中 → m-nf")).toBeInTheDocument();
  });

  it("空闲快捷项：history 成功 + 在目录去重 ≤3 + served_name 展示", () => {
    const router = stubRouter();
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({
      active_services: [],
      history: [
        { to: "m-vllm", status: "ok" },
        { to: "m-vllm", status: "ok" },              // 去重
        { to: "m-cf", status: "failed" },            // 非成功态
        { to: "m-gone", status: "ok" },              // 不在目录
        { to: "m-nf", status: "switched" },
        { to: "m-x", status: "success" },
        { to: "m-y", status: "ok" },                 // 第 4 个不取
      ],
      models: [
        { name: "m-vllm", served_name: "s-vllm" },
        { name: "m-cf" }, { name: "m-nf" }, { name: "m-x" },
      ],
    }));
    renderPanel();
    expect(screen.getByText("快速切换：")).toBeInTheDocument();
    expect(screen.getByText("s-vllm")).toBeInTheDocument();
    expect(screen.getByText("m-nf")).toBeInTheDocument();
    expect(screen.getByText("m-x")).toBeInTheDocument();
    expect(screen.queryByText("m-y")).not.toBeInTheDocument();
    expect(screen.queryByText("m-gone")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("s-vllm"));
    expect(router.navigate).toHaveBeenCalledWith("models", null);
  });

  it("有活跃服务 → 无快捷项", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({
      history: [{ to: "m-vllm", status: "ok" }],
    }));
    renderPanel();
    expect(screen.queryByText("快速切换：")).not.toBeInTheDocument();
  });

  it("最近五条：状态徽章 ≥500 crit / ≥400 warn / 2xx ok；空态注明 1h 口径", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({
      request_log: [
        { timestamp: 1700000000, model: "a", status: 500 },
        { timestamp: 1700000100, model: "b", status: 404 },
        { timestamp: 1700000200, model: "c", status: 200 },
      ],
    }));
    renderPanel();
    expect(screen.getByText("500").className).toContain("crit");
    expect(screen.getByText("404").className).toContain("warn");
    expect(screen.getByText("200").className).toContain("ok");
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap());
    renderPanel();
    expect(screen.getByText("暂无最近 1 小时请求")).toBeInTheDocument();
  });
});

describe("请求趋势 sparkline（近 7 天 + F12 今日口径）", () => {
  it("8 天取最近 7 桶；尾点=UTC 今日 → 「今日」", () => {
    vi.stubGlobal("fetch", anomRouter());
    const today = new Date().toISOString().slice(0, 10);
    const days = ["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01", today];
    const token_stats: Record<string, Record<string, Record<string, { requests: number }>>> = { local: {} };
    for (const d of days) token_stats.local[d] = { m: { requests: 4 } };
    stubStore(baseSnap({ token_stats }));
    renderPanel();
    expect(document.querySelector("svg.ov-spark polyline")).toBeInTheDocument();
    expect(screen.getByText("req · 今日")).toBeInTheDocument(); // F12 尾点=UTC 今日
    expect(screen.queryByText("2026-11-25")).not.toBeInTheDocument(); // 第 8 桶被裁
  });

  it("无数据 → 空态文案", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap());
    renderPanel();
    expect(screen.getByText(/暂无请求数据/)).toBeInTheDocument();
  });
});

describe("最近异常 top3 + 已保留警告数（TTL / 失败降级）", () => {
  it("top3 行渲染 + 级别徽章；15s TTL 内重取不发新请求", async () => {
    const fetchMock = anomRouter();
    vi.stubGlobal("fetch", fetchMock);
    stubStore(baseSnap());
    const { rerender } = renderPanel();
    await waitFor(() => expect(screen.getByText("重启失败")).toBeInTheDocument());
    expect(screen.getByText("critical")).toBeInTheDocument();
    const callsAfterLoad = fetchMock.mock.calls.length;
    rerender(<StatusPanel active activeSeq={1} refreshSeq={0} />);
    await waitFor(() => expect(screen.getByText("重启失败")).toBeInTheDocument());
    expect(fetchMock.mock.calls.length).toBe(callsAfterLoad); // TTL 命中
  });

  it("异常取数失败且无缓存 → 异常数据暂不可用", async () => {
    vi.stubGlobal("fetch", anomRouter({ fail: true }));
    stubStore(baseSnap());
    renderPanel();
    await waitFor(() => expect(screen.getByText("异常数据暂不可用")).toBeInTheDocument());
  });

  it("警告数失败 ≥2 但无缓存值 → 不标陈旧（legacy：title 只在有上次成功值时授予）", async () => {
    const fail = true; // 恒失败：挂载即失败（第 1 次）；at=0 使下一轮 loadAll 立即重试
    const fetchMock = fetchRouter((path) => {
      if (path.startsWith("/api/anomalies?severity=warning")) {
        if (fail) return new Response("boom", { status: 500 });
        return jsonResponse({ events: [{}, {}], count: 7 });
      }
      if (path.startsWith("/api/anomalies?limit=3")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { listeners } = stubStore(baseSnap());
    const { rerender } = renderPanel();
    await waitFor(() => expect(fetchMock.mock.calls.length).toBe(2)); // top3 + warn
    rerender(<StatusPanel active activeSeq={1} refreshSeq={0} />);
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(2)); // 失败 ≥2
    // 无缓存可保留：如实显示空值，且不授予陈旧标注（dt「警告」相邻的 dd）
    const warnDd = screen.getAllByText("—")
      .find((el) => el.previousElementSibling?.textContent?.startsWith("警告"));
    expect(warnDd).toBeDefined();
    expect(warnDd!.className).not.toContain("muted");
    expect(warnDd!).not.toHaveAttribute("title");
    void listeners;
  });

  it("警告数先成功后双败 → 缓存值 7 保留 + muted/title 陈旧标注", async () => {
    vi.useFakeTimers();
    try {
      let fail = false;
      const fetchMock = fetchRouter((path) => {
        if (path.startsWith("/api/anomalies?severity=warning")) {
          if (fail) return new Response("boom", { status: 500 });
          return jsonResponse({ events: [{}, {}], count: 7 });
        }
        if (path.startsWith("/api/anomalies?limit=3")) return jsonResponse({ events: [], count: 0 });
        return new Response(null, { status: 404 });
      });
      vi.stubGlobal("fetch", fetchMock);
      stubStore(baseSnap());
      const { rerender } = renderPanel();
      await act(async () => { await vi.advanceTimersByTimeAsync(0); }); // 挂载取数落定
      expect(screen.getByText("7")).toBeInTheDocument();
      fail = true;
      await act(async () => { await vi.advanceTimersByTimeAsync(16000); }); // 15s TTL 过期
      rerender(<StatusPanel active activeSeq={1} refreshSeq={0} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(50); }); // 失败 1（at=0）
      rerender(<StatusPanel active activeSeq={2} refreshSeq={0} />);
      await act(async () => { await vi.advanceTimersByTimeAsync(50); }); // 失败 2 → 陈旧
      const warnDd = screen.getByText("7"); // 缓存值保留，不闪「—」
      expect(warnDd.className).toContain("muted");
      expect(warnDd).toHaveAttribute("title", "警告数刷新失败，显示的是上次成功值");
    } finally {
      vi.useRealTimers();
    }
  });

  it("警告数取值后 15s TTL 内不重取（count 保留、不陈旧）", async () => {
    let fail = false;
    const fetchMock = fetchRouter((path) => {
      if (path.startsWith("/api/anomalies?severity=warning")) {
        if (fail) return new Response("boom", { status: 500 });
        return jsonResponse({ events: [{}, {}], count: 7 });
      }
      if (path.startsWith("/api/anomalies?limit=3")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    stubStore(baseSnap());
    const { rerender } = renderPanel();
    await waitFor(() => expect(screen.getByText("7")).toBeInTheDocument());
    fail = true;
    rerender(<StatusPanel active activeSeq={1} refreshSeq={0} />);
    expect(screen.getByText("7").className).not.toContain("muted"); // TTL 内未重取，值不陈旧
    expect(fetchMock.mock.calls.length).toBe(2); // 15s TTL 命中：无新请求
  });

  it("count 缺失 → events.length 兜底", async () => {
    vi.stubGlobal("fetch", anomRouter({ warn: { events: [{}, {}, {}] } }));
    stubStore(baseSnap());
    renderPanel();
    await waitFor(() => expect(screen.getByText("3")).toBeInTheDocument());
  });
});

describe("设备遥测（能力门控 + 新鲜度徽章 F4）", () => {
  it("unified 标签 + used/total + 预算行；null 值 NA；无 device → 不可用文案", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({
      device: {
        capabilities: { memory: true, pressure: true, utilization: true },
        snapshot: {
          memory_kind: "unified", memory_used_mb: 12390.4, memory_total_mb: 24576,
          memory_budget_mb: 16384, pressure_level: 2, utilization_pct: null,
        },
      },
    }));
    renderPanel();
    expect(screen.getByText("统一内存")).toBeInTheDocument();
    expect(screen.getByText(/12.1 \/ 24.0/)).toBeInTheDocument();
    expect(screen.getByText(/16.0/)).toBeInTheDocument(); // 推理预算
    // pressure level 2 → 「警告」值 dd（与态势卡「警告 已保留」dt 同名，按标签区分）
    const warnDd = screen.getAllByText("警告").find((el) => el.tagName === "DD");
    expect(warnDd).toBeDefined();
    expect(screen.getByText("暂不可用")).toBeInTheDocument(); // utilization null
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ device: null }));
    renderPanel();
    expect(screen.getByText(/设备遥测不可用/)).toBeInTheDocument();
  });

  it("device 在但零能力声明 → 未声明可采集文案", () => {
    vi.stubGlobal("fetch", anomRouter());
    stubStore(baseSnap({ device: { capabilities: {}, snapshot: { memory_kind: "vram" } } }));
    renderPanel();
    expect(screen.getByText(/此设备后端未声明可采集的指标/)).toBeInTheDocument();
  });

  it("新鲜度徽章：null → 未确认；>30s → 过期；本地走表 1s 更新", () => {
    vi.useFakeTimers();
    try {
      vi.stubGlobal("fetch", anomRouter());
      let age: number | null = 5;
      stubStore(baseSnap(), { sampleAge: undefined });
      const { store } = { store: (window as { store?: { deviceSampleAge?: () => number | null } }).store! };
      (window as { store?: { deviceSampleAge?: () => number | null } }).store!.deviceSampleAge = () => age;
      renderPanel();
      expect(screen.getByText("采样 5s 前")).toBeInTheDocument();
      age = 45;
      act(() => { vi.advanceTimersByTime(1100); });
      expect(screen.getByText("读数已过期 45s")).toBeInTheDocument();
      void store;
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("遥测带 shell seam（sync_meta 无条件命令式刷新）", () => {
  it("device 供数：VRAM 值 + 填充宽 + 能力门控段显隐 + 预算刻线 over", () => {
    vi.stubGlobal("fetch", anomRouter());
    const { listeners } = stubStore(baseSnap({
      device: {
        capabilities: { memory: true, utilization: true, temperature: true },
        snapshot: {
          memory_kind: "vram", memory_used_mb: 24576, memory_total_mb: 32768,
          memory_budget_mb: 40000, utilization_pct: 55, temperature_c: 63, clock_mhz: 2600,
        },
      },
    }));
    document.body.insertAdjacentHTML("beforeend", RAIL_HTML);
    renderPanel();
    act(() => { listeners.sync_meta.forEach((cb) => cb()); });
    expect(document.getElementById("trVram")!.textContent).toBe("24.0");
    expect(document.getElementById("trSegMem")!.querySelector(".tr-label")!.textContent).toBe("VRAM");
    expect(document.getElementById("trSegMem")!.querySelector(".tr-unit")!.textContent).toBe("/ 32.0");
    expect(document.getElementById("trVramFill")!.style.width).toBe("75%");
    expect(document.getElementById("trSegPwr")!.style.display).toBe("none"); // 能力未声明
    expect(document.getElementById("trSegUtil")!.style.display).toBe("");
    const budget = document.getElementById("trMemBudget")!;
    expect(budget.hidden).toBe(false);
    expect(budget.className).toContain("over"); // 40000 > 32768 物理总量
    expect(document.getElementById("trUtil")!.textContent).toBe("55");
    expect(document.getElementById("trTemp")!.textContent).toBe("63");
    expect(document.getElementById("trClock")!.textContent).toBe("2.60");
  });

  it("无 device → legacy gpu 映射回退（行为不变）", () => {
    vi.stubGlobal("fetch", anomRouter());
    const { listeners } = stubStore(baseSnap({ gpu: { used: 8192, total: 16384 } }));
    document.body.insertAdjacentHTML("beforeend", RAIL_HTML);
    renderPanel();
    act(() => { listeners.sync_meta.forEach((cb) => cb()); });
    expect(document.getElementById("trVram")!.textContent).toBe("8.0");
    expect(document.getElementById("trVramFill")!.style.width).toBe("50%");
  });
});

describe("系统维护（确认弹窗 + 严格结果判定 → note 条）", () => {
  it("release：确认弹窗文案 verbatim；取消零请求", () => {
    const fetchMock = anomRouter();
    vi.stubGlobal("fetch", fetchMock);
    stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getAllByRole("button", { name: /释放 GPU/ })[0]);
    expect(screen.getAllByText("释放 GPU").length).toBe(2); // 按钮 + 弹窗标题
    expect(screen.getByText("释放 GPU，停止当前全部在役模型（共享模式下可能是多个）。确定？")).toBeInTheDocument();
    const callsBefore = fetchMock.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.queryByText("释放 GPU，停止当前全部在役模型（共享模式下可能是多个）。确定？")).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBe(callsBefore);
  });

  it("release 确认 → POST /switch {model:'idle'} → 成功 note + forceRefresh", async () => {
    const fetchMock = fetchRouter((path) => {
      if (path === "/switch") return jsonResponse({ status: "switched", model: "idle" });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const { store } = stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /释放 GPU/ }));
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await waitFor(() => expect(screen.getByText("GPU 已释放")).toBeInTheDocument());
    const [url, init] = fetchMock.mock.calls.find(([u]) => u === "/switch")!;
    expect(url).toBe("/switch");
    expect(JSON.parse(String(init!.body))).toEqual({ model: "idle" });
    expect(store.forceRefresh).toHaveBeenCalled();
  });

  it("release 非 idle 落点 → 操作失败: 释放未完成（weird），不 forceRefresh", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/switch") return jsonResponse({ status: "weird" });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    }));
    const { store } = stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /释放 GPU/ }));
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await waitFor(() => expect(screen.getByText("操作失败: 释放未完成（weird）")).toBeInTheDocument());
    expect(store.forceRefresh).not.toHaveBeenCalled();
  });

  it("reconcile 无确认直接执行 → 状态后缀", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/reconcile") return jsonResponse({ status: "ok", actions: [] });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    }));
    stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /对账/ }));
    await waitFor(() => expect(screen.getByText("已重新校准状态（ok）")).toBeInTheDocument());
  });

  it("reload 部分失败 → bare 计数文案（无操作失败前缀）+ 仍 forceRefresh", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/reload-config") return jsonResponse({ status: "reloaded", failed: ["a.yaml", "b.yaml"] });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    }));
    const { store } = stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /重载配置/ }));
    // legacy toast 原文（overview.js:806-810）无「操作失败: 」前缀
    await waitFor(() => expect(screen.getByText("配置部分重载失败（2 项）")).toBeInTheDocument());
    expect(screen.getByText("配置部分重载失败（2 项）").className).toContain("af-status-note--error");
    expect(store.forceRefresh).toHaveBeenCalled();
  });

  it("reset 确认文案 verbatim；HTTP 失败 → 上游诊断前缀", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/reset") return new Response(JSON.stringify({ error: "SIGKILL 失败" }), { status: 500 });
      if (path.startsWith("/api/anomalies")) return jsonResponse({ events: [], count: 0 });
      return new Response(null, { status: 404 });
    }));
    stubStore(baseSnap());
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /强制重置/ }));
    expect(screen.getByText("强制重置 GPU 状态。会 SIGKILL 所有模型进程。确定？")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确定" }));
    await waitFor(() => expect(screen.getByText("操作失败: SIGKILL 失败")).toBeInTheDocument());
  });
});

describe("active 门控与进入重取", () => {
  it("离页挂载不取数（legacy 网络口径）；进入视图才取数 + 重读快照", async () => {
    const fetchMock = anomRouter();
    vi.stubGlobal("fetch", fetchMock);
    const snap = baseSnap({ active_services: [] });
    stubStore(snap);
    const { rerender } = renderPanel({ active: false, activeSeq: 0 });
    await waitFor(() => expect(screen.getByText("无活跃模型")).toBeInTheDocument());
    expect(fetchMock.mock.calls.length).toBe(0); // 离页挂载零 /api 请求
    // 离页 seq 自增：即便 store 已有新数据也不重读
    snap.active_services = ["m-vllm"];
    rerender(<StatusPanel active={false} activeSeq={1} refreshSeq={0} />);
    expect(screen.getByText("无活跃模型")).toBeInTheDocument();
    expect(fetchMock.mock.calls.length).toBe(0);
    // 进入视图：异常双口径取数 + 重读快照（UI 翻新）
    rerender(<StatusPanel active activeSeq={2} refreshSeq={0} />);
    await waitFor(() => expect(screen.getByText("s-vllm")).toBeInTheDocument());
    expect(fetchMock.mock.calls.length).toBe(2);
  });

  it("__TOKEN_STATS__ 回退：store token_stats 空 → head 烘焙统计兜底（legacy overview.js 同款）", () => {
    vi.stubGlobal("fetch", anomRouter());
    const today = new Date().toISOString().slice(0, 10);
    window.__TOKEN_STATS__ = { local: { [today]: { "m-x": { requests: 9 } } } };
    stubStore(baseSnap({ token_stats: {} }));
    renderPanel();
    const cap = document.querySelector(".spark-caption");
    expect(cap?.textContent).toContain("req · 今日");
    expect(cap?.textContent).toContain("9");
    delete window.__TOKEN_STATS__;
  });
});

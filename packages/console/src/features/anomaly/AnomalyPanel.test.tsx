import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AnomaliesResponse } from "../../api/anomalies";
import { AnomalyPanel, fmtTs } from "./AnomalyPanel";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const ev = (o: Partial<AnomaliesResponse["events"][number]>): AnomaliesResponse["events"][number] => ({
  id: "e1", ts: 1700000000, category: "model", severity: "warning",
  model: null, message: "m", status_code: null, possible_cause: null, detail: null,
  ...o,
});

/** fetch 路由器：按 path 分派 + 记录调用。 */
function fetchRouter(respond: (path: string) => Response) {
  const calls: string[] = [];
  const fn = vi.fn(async (url: string | URL) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    calls.push(path);
    return respond(path);
  });
  return { fn, calls };
}

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AnomalyPanel />
    </QueryClientProvider>,
  );
}

describe("fmtTs（时间契约：本地 MM-DD HH:MM:SS，不随 locale 漂移）", () => {
  it("epoch 秒 → 定宽格式；0/null → —", () => {
    const d = new Date(2026, 11, 2, 9, 5, 3); // 本地 2026-12-02 09:05:03
    expect(fmtTs(d.getTime() / 1000)).toBe("12-02 09:05:03");
    expect(fmtTs(0)).toBe("—");
    expect(fmtTs(null)).toBe("—");
  });
});

describe("AnomalyPanel（P2 槽位1 anomaly 岛）", () => {
  it("默认载荷 + 防御性 ts 降序（服务端乱序到达也最新在上）", async () => {
    const { fn } = fetchRouter(() => jsonResponse({
      events: [
        ev({ id: "old", ts: 1700000000, message: "older" }),
        ev({ id: "new", ts: 1700003600, message: "newer" }),
      ],
      count: 2,
    }));
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await screen.findByText("newer");
    const rows = document.querySelectorAll(".af-anom__row");
    expect(rows[0]?.textContent).toContain("newer");
    expect(rows[1]?.textContent).toContain("older");
    expect(screen.getByText("2 条")).toBeInTheDocument();
  });

  it("类别过滤 → 服务端 query 参数重取；严重度 tile 点击切换 + 再点取消", async () => {
    const { fn, calls } = fetchRouter((_path) => jsonResponse({ events: [], count: 0 }));
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await screen.findByText("暂无异常事件 — 系统正常，性能指标见「监控」TAB");

    await userEvent.selectOptions(screen.getByLabelText("按类别过滤"), "routing");
    await waitFor(() => expect(calls.at(-1)).toBe("/api/anomalies?since=0&limit=100&category=routing"));

    await userEvent.click(screen.getByRole("button", { name: /critical/ }));
    await waitFor(() =>
      expect(calls.at(-1)).toBe("/api/anomalies?since=0&limit=100&category=routing&severity=critical"));

    await userEvent.click(screen.getByRole("button", { name: /critical/ }));
    await waitFor(() =>
      expect(calls.at(-1)).toBe("/api/anomalies?since=0&limit=100&category=routing"));
  });

  it("全文搜索：客户端过滤（200ms debounce，不触发重取）+ 匹配计数", async () => {
    let fetches = 0;
    const { fn } = fetchRouter(() => { fetches += 1; return jsonResponse({
      events: [
        ev({ id: "a", ts: 1700000001, message: "switch timeout", model: "qwen" }),
        ev({ id: "b", ts: 1700000002, message: "unrelated thing" }),
      ],
      count: 2,
    }); });
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await screen.findByText("switch timeout");

    await userEvent.type(screen.getByLabelText("全文搜索"), "switch");
    // debounce 后：只显示匹配行 + 匹配计数
    await waitFor(() => expect(screen.getByText("匹配 1 / 2 条")).toBeInTheDocument(), { timeout: 1500 });
    expect(screen.queryByText("unrelated thing")).not.toBeInTheDocument();
    // 搜索不触发服务端重取（首次 1 次）
    expect(fetches).toBe(1);
  });

  it("严重度双编码（SVG 图标 + 文字）与 critical 行 tint；次级行 model · HTTP", async () => {
    const { fn } = fetchRouter(() => jsonResponse({
      events: [ev({
        id: "c", severity: "critical", message: "boom",
        model: "fabric-max", status_code: 502,
      })],
      count: 1,
    }));
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await waitFor(() => expect(document.querySelector(".af-anom__row--crit")).not.toBeNull());
    const row = document.querySelector(".af-anom__row--crit")!;
    expect(row.querySelector(".af-anom__sev-icon")).not.toBeNull(); // 图标在（双编码）
    expect(row!.textContent).toContain("critical");
    expect(row!.textContent).toContain("fabric-max");
    expect(row!.textContent).toContain("HTTP 502");
  });

  it("双空态措辞分立：被滤空 ≠ 真的没有", async () => {
    const { fn } = fetchRouter(() => jsonResponse({
      events: [ev({ id: "a", message: "only one" })],
      count: 1,
    }));
    vi.stubGlobal("fetch", fn);
    renderPanel();
    await screen.findByText("only one");
    await userEvent.type(screen.getByLabelText("全文搜索"), "不存在的关键词");
    expect(await screen.findByText("无匹配事件 — 清空搜索或调整过滤")).toBeInTheDocument();
  });

  it("加载失败 → 失败行透传服务端 error 字段（非原始 JSON body）", async () => {
    const { fn } = fetchRouter(() => jsonResponse({ error: "anomalies unavailable" }, 500));
    vi.stubGlobal("fetch", fn);
    renderPanel();
    expect(await screen.findByText("加载失败 · anomalies unavailable")).toBeInTheDocument();
    // 原始 body 不上屏（legacy anomaly.js:169-171 同款语义）
    expect(screen.queryByText(/加载失败 · \{/)).not.toBeInTheDocument();
  });
});

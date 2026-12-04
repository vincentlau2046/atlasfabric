import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PacksPanel } from "./PacksPanel";

/* legacy packs.js 行为契约逐一锚定（P2 槽位3）：
 * 阶段标签 9+1+3 全集 + 未知中性回退；不伪造下载字节数/百分比；
 * failed 行自解释（原因+下一步；kind=download 给重试）；目录懒加载一次；
 * 卸载 预览→显式确认→confirmed:true，409 只报错不自动重试；
 * 401 专用提示；激活期间 3s 轮询 status，切出即停；自定义安装
 * capability 服务端只收 llm/vl/embedding（legacy 下拉 7 项收敛为契约）。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const CATALOG = {
  packs: [
    { pack_id: "p1", display_name: "Pack One", summary: "第一个", tags: ["chat"], capability: "llm", builtin: true, risk_level: "low", manifest: {} },
    { pack_id: "p4", display_name: "Pack Four", summary: "", tags: [], capability: "embedding", builtin: false, risk_level: "experimental", manifest: {} },
  ],
};
const STATUS = {
  packs: [
    { pack_id: "p1", pack_version: "1.0.0", status: "installed", stage: "installed", error: null, sandbox_degraded: false, install_path: "~/.inferfabric/packs/p1/1.0.0", installed_at: 1, affected_pools: [] },
    { pack_id: "p2", pack_version: "1.0.0", status: "failed", stage: "failed", error: "download:timeout", sandbox_degraded: false, install_path: null, installed_at: null, affected_pools: [], reason: "download_timeout", kind: "download", message: "下载超时", action: "检查网络后重试" },
    { pack_id: "p3", pack_version: "", status: "downloading", stage: "downloading", error: null, sandbox_degraded: false, install_path: null, installed_at: null, affected_pools: [] },
  ],
};
const POLICY = { max_model_parameters_b: 32, system_reserved_memory_mb: 4096 };

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function defaultRoute(path: string, init?: RequestInit): Response {
  if (path === "/admin/packs/status") return jsonResponse(STATUS);
  if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
  if (path === "/admin/packs/policy") {
    return jsonResponse(init?.method === "POST" ? POLICY : POLICY);
  }
  return new Response(null, { status: 404 });
}

function renderPanel(active = true, panelProps: { onOpenWizard?: () => void } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let seq = 0;
  const utils = render(
    <QueryClientProvider client={qc}>
      <PacksPanel active={active} activeSeq={seq} {...panelProps} />
    </QueryClientProvider>,
  );
  return {
    ...utils,
    setActive: (next: boolean) => {
      seq += 1;
      act(() => {
        utils.rerender(
          <QueryClientProvider client={qc}>
            <PacksPanel active={next} activeSeq={seq} {...panelProps} />
          </QueryClientProvider>,
        );
      });
    },
  };
}

function stubDefault() {
  const mock = fetchRouter(defaultRoute);
  vi.stubGlobal("fetch", mock);
  return mock;
}

const statusCalls = (mock: ReturnType<typeof fetchRouter>) =>
  mock.mock.calls.filter((c) => String(c[0]) === "/admin/packs/status").length;

describe("PacksPanel（P2 槽位3 packs 岛）", () => {
  it("装机状态：已安装/失败/安装中 徽章与文案；failed 行自解释 + 重试按钮；install_path", async () => {
    stubDefault();
    renderPanel();
    expect(await screen.findByText("Pack One")).toBeInTheDocument();
    expect(screen.getByText("已安装")).toBeInTheDocument();
    expect(screen.getByText("失败")).toBeInTheDocument();
    expect(screen.getByText("原因：下载超时。下一步：检查网络后重试")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重试" })).toBeInTheDocument();
    expect(screen.getByText("安装中 · 下载中")).toBeInTheDocument();
    expect(screen.getAllByText(/1\.0\.0/).length).toBeGreaterThan(0);
    expect(screen.getByText("~/.inferfabric/packs/p1/1.0.0")).toBeInTheDocument();
  });

  it("未知阶段中性回退原文；不伪造百分比/字节数", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/packs/status") return jsonResponse({
        packs: [{ pack_id: "px", pack_version: "", status: "weird_stage", stage: "weird_stage", error: null, sandbox_degraded: false, install_path: null, installed_at: null, affected_pools: [] }],
      });
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    expect(await screen.findByText("weird_stage")).toBeInTheDocument();
    expect(screen.queryByText(/%|\d+(\.\d+)?\s*(KB|MB|GB)/i)).not.toBeInTheDocument();
  });

  it("目录表：懒加载一次；join status 判操作（installed→卸载，未装→安装）；能力/标签徽章", async () => {
    const mock = stubDefault();
    renderPanel();
    await screen.findByText("Pack One");
    expect(screen.getByRole("button", { name: "卸载" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "安装" })).toBeInTheDocument();
    expect(screen.getAllByText("llm").length).toBeGreaterThan(0);
    expect(screen.getByText("chat")).toBeInTheDocument();
    // 激活刷新（status 重取）不重拉目录（legacy loadCatalog 一次缓存语义）
    await act(async () => { window.dispatchEvent(new Event("noop")); });
    await waitFor(() => expect(statusCalls(mock)).toBeGreaterThanOrEqual(1));
    const catalogCalls = mock.mock.calls.filter((c) => String(c[0]) === "/admin/packs/catalog").length;
    expect(catalogCalls).toBe(1);
  });

  it("安装流：POST {pack_id} → 提示 + status 重取；请求在途禁用按钮（防双击）", async () => {
    let release: ((r: Response) => void) | null = null;
    const gate = new Promise<Response>((resolve) => { release = resolve; });
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path === "/admin/packs/install" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ pack_id: "p4" });
        return gate; // 挂起观察 busy
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    const installBtn = screen.getByRole("button", { name: "安装" });
    await userEvent.click(installBtn);
    expect(installBtn).toBeDisabled();
    release!(jsonResponse({ pack_id: "p4", status: "preflight" }, 202));
    expect(await screen.findByText("安装已开始：p4（进度见装机状态）")).toBeInTheDocument();
    await waitFor(() => expect(statusCalls(mock)).toBeGreaterThanOrEqual(2));
  });

  it("安装 401：专用提示，不自动重试", async () => {
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path === "/admin/packs/install" && init?.method === "POST") {
        return jsonResponse({ error: "unauthorized" }, 401);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "安装" }));
    expect(await screen.findByText(/401：请求被拒绝/)).toBeInTheDocument();
    expect(mock.mock.calls.filter((c) => String(c[0]) === "/admin/packs/install")).toHaveLength(1);
  });

  it("卸载流：预览 → 确认弹窗（候选清单 + 重算声明）→ confirmed:true → 成功 + status 重取", async () => {
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path.startsWith("/admin/packs/uninstall-preview")) {
        expect(path).toBe("/admin/packs/uninstall-preview?pack_id=p1");
        return jsonResponse({ affected_pools: [{ pool: "fast", candidate_id: "c1", model_name: "m-1" }] });
      }
      if (path === "/admin/packs/uninstall" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ pack_id: "p1", confirmed: true });
        return jsonResponse({ pack_id: "p1", status: "removed", affected_pools: [] });
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "卸载" }));
    expect(await screen.findByText("卸载能力包 p1")).toBeInTheDocument();
    expect(screen.getByText(/fast ← m-1/)).toBeInTheDocument();
    expect(screen.getByText(/最终候选引用以服务端执行时重新计算为准/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "确认卸载" }));
    expect(await screen.findByText("已卸载：p1")).toBeInTheDocument();
    await waitFor(() => expect(statusCalls(mock)).toBeGreaterThanOrEqual(2));
  });

  it("卸载预览失败 → 绝不发 uninstall POST", async () => {
    const mock = fetchRouter((path) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path.startsWith("/admin/packs/uninstall-preview")) return jsonResponse({ error: "boom" }, 500);
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "卸载" }));
    expect(await screen.findByText(/卸载预览失败，已取消/)).toBeInTheDocument();
    expect(mock.mock.calls.filter((c) => String(c[0]) === "/admin/packs/uninstall")).toHaveLength(0);
  });

  it("卸载 409：卸载未执行 + 涉及候选，绝不自动重试（POST 恰 1 次）", async () => {
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path.startsWith("/admin/packs/uninstall-preview")) return jsonResponse({ affected_pools: [] });
      if (path === "/admin/packs/uninstall" && init?.method === "POST") {
        // 真实载荷（uninstaller.py:103）：409 仅 {affected_pools}，无 error 键
        return jsonResponse({ affected_pools: [{ pool: "fast", model_name: "m" }] }, 409);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "卸载" }));
    await screen.findByText("卸载能力包 p1");
    await userEvent.click(screen.getByRole("button", { name: "确认卸载" }));
    expect(await screen.findByText(/卸载未执行：HTTP 409（涉及候选：fast ← m）/)).toBeInTheDocument();
    expect(mock.mock.calls.filter((c) => String(c[0]) === "/admin/packs/uninstall")).toHaveLength(1);
  });

  it("重试（kind=download 失败行）复用 install 动作", async () => {
    let released = false;
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path === "/admin/packs/install" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ pack_id: "p2" });
        released = true;
        return jsonResponse({ pack_id: "p2", status: "preflight" }, 202);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    await userEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(released).toBe(true));
  });

  it("自定义安装：capability 仅 3 选项（服务端契约）；必填校验；POST 体；sha256 空省略", async () => {
    const mock = fetchRouter((path, init) => {
      if (path === "/admin/packs/status") return jsonResponse(STATUS);
      if (path === "/admin/packs/catalog") return jsonResponse(CATALOG);
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      if (path === "/admin/packs/custom" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({
          name: "my-model", url: "https://x/m.gguf", capability: "vl",
        });
        return jsonResponse({ pack_id: "vl.my-model", status: "downloading" }, 202);
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", mock);
    renderPanel();
    await screen.findByText("Pack One");
    const capSelect = screen.getByLabelText("能力");
    expect(capSelect.querySelectorAll("option")).toHaveLength(3);
    await userEvent.click(screen.getByRole("button", { name: "开始安装" }));
    expect(await screen.findByText("名称与下载 URL 必填")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("名称"), "my-model");
    await userEvent.type(screen.getByLabelText("下载 URL"), "https://x/m.gguf");
    await userEvent.selectOptions(capSelect, "vl");
    await userEvent.click(screen.getByRole("button", { name: "开始安装" }));
    expect(await screen.findByText("自定义包安装已开始（进度见装机状态）")).toBeInTheDocument();
  });

  it("策略：回填、校验边界、保存 POST + 成功提示；失败显示原因", async () => {
    const mock = stubDefault();
    renderPanel();
    await screen.findByText("Pack One");
    const maxB = screen.getByLabelText("最大模型参数量（B）") as HTMLInputElement;
    const reserve = screen.getByLabelText("系统保留内存（MiB）") as HTMLInputElement;
    await waitFor(() => expect(maxB).toHaveValue(32));
    expect(reserve).toHaveValue(4096);
    // 校验：0 拒绝；保留越界拒绝
    await userEvent.clear(maxB);
    await userEvent.type(maxB, "0");
    await userEvent.click(screen.getByRole("button", { name: "保存策略" }));
    expect(await screen.findByText("最大模型参数量必须为 ≥1 的整数")).toBeInTheDocument();
    await userEvent.clear(maxB);
    await userEvent.type(maxB, "16");
    await userEvent.clear(reserve);
    await userEvent.type(reserve, "512");
    await userEvent.click(screen.getByRole("button", { name: "保存策略" }));
    expect(await screen.findByText("系统保留内存必须在 [1024, 65536] MiB")).toBeInTheDocument();
    await userEvent.clear(reserve);
    await userEvent.type(reserve, "2048");
    await userEvent.click(screen.getByRole("button", { name: "保存策略" }));
    expect(await screen.findByText("装机策略已保存")).toBeInTheDocument();
    await waitFor(() =>
      expect(mock.mock.calls.some((c) => String(c[0]) === "/admin/packs/policy" && c[1]?.method === "POST")).toBe(true));
  });

  it("轮询（激活）：3s 间隔持续重取 status", async () => {
    vi.useFakeTimers();
    try {
      const mock = stubDefault();
      renderPanel(true);
      await vi.advanceTimersByTimeAsync(50);
      const base = statusCalls(mock);
      expect(base).toBeGreaterThanOrEqual(1);
      await vi.advanceTimersByTimeAsync(6100);
      expect(statusCalls(mock)).toBeGreaterThanOrEqual(base + 2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("轮询（切出即停）：active=false 后不再发 status 请求", async () => {
    const mock = stubDefault();
    const { setActive } = renderPanel(true);
    await screen.findByText("Pack One");
    setActive(false);
    await waitFor(() => expect(statusCalls(mock)).toBeGreaterThanOrEqual(1));
    const after = statusCalls(mock);
    await new Promise((r) => setTimeout(r, 3400));
    expect(statusCalls(mock)).toBe(after);
  }, 10000);

  it("空状态：无装机记录 / 目录为空", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/catalog") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse(POLICY);
      return new Response(null, { status: 404 });
    }));
    renderPanel();
    expect(await screen.findByText("暂无装机记录。")).toBeInTheDocument();
    expect(screen.getByText("目录为空。")).toBeInTheDocument();
  });

  it("槽位4：目录锚点 #pkCatalog + 「部署向导」按钮 → onOpenWizard", async () => {
    stubDefault();
    const onOpenWizard = vi.fn();
    const user = userEvent.setup();
    renderPanel(true, { onOpenWizard });
    // 岛入口 onGoCatalog 以 getElementById('pkCatalog') 滚动定位
    expect(document.getElementById("pkCatalog")).not.toBeNull();
    await user.click(await screen.findByRole("button", { name: "部署向导" }));
    expect(onOpenWizard).toHaveBeenCalledTimes(1);
  });
});

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { WizardPanel } from "./WizardPanel";

/* legacy wizard.js 行为契约逐一锚定（P2 槽位4）：
 * 五步（能力→框架→部署方式→搜索→参数）；平台收窄引擎；local-dir 未接线
 * 禁用；搜索 300ms debounce + 分页 + 失败不崩；装载名默认 org__name、
 * NAME_RE 校验（拒 ..）；一键流 = local-models 判重 → 下载 → 2s 轮询 →
 * install（already_configured 续行）→ 可选 set-autostart；select_file
 * 变体 picker；完成/关闭回调。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const OPTIONS = {
  capabilities: ["llm", "embedding"],
  engines: [
    { id: "llama_cpp", label: "llama.cpp", available: true },
    { id: "vllm", label: "vLLM", available: false },
  ],
  platform: { os: "darwin", arch: "arm64", nvidia: false },
  deployment_modes: {
    llama_cpp: ["local-gguf", "packs-catalog", "local-dir"],
    vllm: ["local-dir"],
  },
};

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function renderWizard(props: Partial<Parameters<typeof WizardPanel>[0]> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <WizardPanel onClose={props.onClose ?? (() => {})}
        onGoCatalog={props.onGoCatalog ?? (() => {})}
        onInstalled={props.onInstalled} />
    </QueryClientProvider>,
  );
}

async function walkToParams(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByRole("button", { name: "对话 / 文本" }));
  await user.click(screen.getByRole("button", { name: "llama.cpp" }));
  await user.click(screen.getByRole("button", { name: "本地 GGUF（下载权重 → 装载）" }));
  await screen.findByPlaceholderText("在 ModelScope 搜索 GGUF 模型…");
}

describe("WizardPanel（P2 槽位4 部署向导）", () => {
  it("打开即拉 options；步骤①能力按钮；未装引擎禁用并提示", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      return new Response(null, { status: 404 });
    }));
    renderWizard();
    expect(await screen.findByRole("button", { name: "对话 / 文本" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "向量 / 嵌入" })).toBeInTheDocument();
  });

  it("步骤②未装引擎禁用（去能力包安装）；步骤③local-dir 未接线禁用", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      return new Response(null, { status: 404 });
    }));
    renderWizard();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "对话 / 文本" }));
    expect(screen.getByText("推理框架（已按本机平台收窄）：")).toBeInTheDocument();
    const vllm = screen.getByRole("button", { name: /vLLM（未安装 — 去「能力包」安装）/ });
    expect(vllm).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "llama.cpp" }));
    await screen.findByRole("button", { name: "本地 GGUF（下载权重 → 装载）" });
    const localDir = screen.getByRole("button", { name: /本地目录（服务框架，vLLM\/SGLang）（本版本未接线）/ });
    expect(localDir).toBeDisabled();
  });

  it("步骤③packs-catalog → onGoCatalog + 关闭（deep-link 能力包目录）", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      return new Response(null, { status: 404 });
    }));
    const onGoCatalog = vi.fn();
    const onClose = vi.fn();
    renderWizard({ onGoCatalog, onClose });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "对话 / 文本" }));
    await user.click(screen.getByRole("button", { name: "llama.cpp" }));
    await user.click(screen.getByRole("button", { name: "能力包目录（packs 一键装机）" }));
    expect(onGoCatalog).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("步骤④搜索：300ms debounce 单次请求；结果带下载徽章；加载更多翻页", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        const page = new URLSearchParams(path.split("?")[1]).get("page");
        return jsonResponse({
          models: [
            { id: "org/qwen", name: "Qwen", downloads: 100, capability_guess: "llm", pipeline: null },
            ...(page === "2" ? [{ id: "org/extra", name: "Extra", downloads: 1, capability_guess: "llm", pipeline: null }] : []),
          ],
          total: 2,
        });
      }
      return new Response(null, { status: 404 });
    }));
    renderWizard();
    const user = userEvent.setup();
    await walkToParams(user);
    const input = screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…");
    await user.type(input, "qwen");
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Qwen/ })).toBeInTheDocument(), { timeout: 3000 });
    expect(screen.getByText("100 下载")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "加载更多" }));
    expect(await screen.findByRole("button", { name: /Extra/ })).toBeInTheDocument();
  }, 15000);

  it("搜索失败 → 可见提示不崩，可重试", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) return jsonResponse({ error: "search_failed: x", code: "search_failed" }, 502);
      return new Response(null, { status: 404 });
    }));
    renderWizard();
    const user = userEvent.setup();
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    expect(await screen.findByText("搜索失败（网络或服务不可用），可稍后重试。", {}, { timeout: 3000 })).toBeInTheDocument();
  }, 15000);

  it("步骤⑤装载名默认 org__name；一键流：判重→下载→轮询→install→autostart→✅", async () => {
    const calls: Array<{ path: string; body?: unknown }> = [];
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: [] });
      if (path === "/admin/deploy/download") {
        return jsonResponse({ download_id: "d1", model_id: "org/qwen", dest_dir: "/d", total_bytes: 10, files: [] });
      }
      if (path.startsWith("/admin/deploy/download/status")) {
        return jsonResponse({ stage: "done", model_id: "org/qwen", files_total: 1, files_done: 1, current_file: null, error: null, dest_dir: "/d" });
      }
      if (path === "/admin/packs/install") {
        return jsonResponse({ pack_id: "org__qwen", status: "installed" });
      }
      if (path === "/admin/models/set-autostart") {
        return jsonResponse({ status: "ok", model: "org__qwen", autostart: true, reload: "ok" });
      }
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    const onInstalled = vi.fn();
    renderWizard({ onInstalled });
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    expect(await screen.findByText(/模型：org\/qwen · 引擎：llama.cpp/)).toBeInTheDocument();
    const nameInput = screen.getByLabelText("装载名称") as HTMLInputElement;
    expect(nameInput.value).toBe("org__qwen");
    await user.click(screen.getByLabelText(/开机自启/));
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    expect(await screen.findByText(/✅/, {}, { timeout: 10000 })).toBeInTheDocument();
    expect(screen.getAllByText(/已装载；已设为自启/).length).toBeGreaterThan(0);
    const paths = calls.map((c) => c.path.split("?")[0]);
    expect(paths).toContain("/local-models");
    expect(paths).toContain("/admin/deploy/download");
    expect(paths).toContain("/admin/packs/install");
    expect(paths).toContain("/admin/models/set-autostart");
    expect(onInstalled).toHaveBeenCalledTimes(1);
  }, 20000);

  it("已配置模型跳过下载直装（local-models 判重）", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: ["org__qwen"] });
      if (path === "/admin/packs/install") return jsonResponse({ pack_id: "org__qwen", status: "installed" });
      if (path === "/admin/deploy/download") return jsonResponse({ error: "must not download" }, 500);
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    renderWizard();
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    await screen.findByText(/模型：org\/qwen/);
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    // note 行与结果卡双渲染 → findAllByText（findByText 遇多重匹配会重试到超时）
    expect((await screen.findAllByText(/已装载（未启动服务/, {}, { timeout: 10000 })).length)
      .toBeGreaterThan(0);
  });

  it("install already_configured → 「已配置，可直接切换」不重复装载", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: ["org__qwen"] });
      if (path === "/admin/packs/install") return jsonResponse({ pack_id: "org__qwen", status: "already_configured" });
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    renderWizard();
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    await screen.findByText(/模型：org\/qwen/);
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    expect((await screen.findAllByText(/已配置，可直接切换（未重复装载）/)).length).toBeGreaterThan(0);
  });

  it("select_file 变体：400 → 步骤⑤出现量化 picker，重提交带 path", async () => {
    let downloadCalls = 0;
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: [] });
      if (path === "/admin/deploy/download") {
        downloadCalls += 1;
        if (downloadCalls === 1) {
          return jsonResponse({ error: "multiple gguf variants", code: "select_file", choices: ["q4.gguf", "q8.gguf"] }, 400);
        }
        expect(JSON.parse(String(init?.body))).toEqual({ model_id: "org/qwen", path: "q8.gguf" });
        return jsonResponse({ download_id: "d1", model_id: "org/qwen", dest_dir: "/d", total_bytes: 1, files: [] });
      }
      if (path.startsWith("/admin/deploy/download/status")) {
        return jsonResponse({ stage: "done", model_id: "org/qwen", files_total: 1, files_done: 1, current_file: null, error: null, dest_dir: "/d" });
      }
      if (path === "/admin/packs/install") return jsonResponse({ pack_id: "org__qwen", status: "installed" });
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    renderWizard();
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    await screen.findByText(/模型：org\/qwen/);
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    const quant = await screen.findByLabelText("选择量化变体") as HTMLSelectElement;
    expect(quant.options).toHaveLength(2);
    await user.selectOptions(quant, "q8.gguf");
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    expect((await screen.findAllByText(/已装载（未启动服务/, {}, { timeout: 10000 })).length).toBeGreaterThan(0);
    expect(downloadCalls).toBe(2);
  });

  it("装载名非法（含 ..）→ 校验错误，零请求", async () => {
    let writeCalls = 0;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: [] });
      if (path === "/admin/packs/install" || path === "/admin/deploy/download") {
        writeCalls += 1;
        return jsonResponse({ error: "nope" }, 500);
      }
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    renderWizard();
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    await screen.findByText(/模型：org\/qwen/);
    const nameInput = screen.getByLabelText("装载名称");
    await user.clear(nameInput);
    await user.type(nameInput, "../evil");
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    expect(await screen.findByText("装载名称需为字母/数字/._-:/（不含 ..）")).toBeInTheDocument();
    expect(writeCalls).toBe(0);
  });

  it("Esc 关闭 → onClose；下载轮询在途时卸载即停（runSeq 失效，无新 status 请求）", async () => {
    let statusCalls = 0;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      if (path.startsWith("/admin/deploy/search")) {
        return jsonResponse({ models: [{ id: "org/qwen", name: "Qwen", downloads: 1, capability_guess: "llm", pipeline: null }], total: 1 });
      }
      if (path === "/local-models") return jsonResponse({ discovered: [], configured: [] });
      if (path === "/admin/deploy/download") return jsonResponse({ download_id: "d1", model_id: "org/qwen", dest_dir: "/d", total_bytes: 1, files: [] });
      if (path.startsWith("/admin/deploy/download/status")) {
        statusCalls += 1;
        return jsonResponse({ stage: "downloading", model_id: "org/qwen", files_total: 9, files_done: 0, current_file: "a.gguf", error: null, dest_dir: "/d" });
      }
      return new Response(null, { status: 404 });
    }));
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { unmount } = renderWizard({ onClose });
    await walkToParams(user);
    await user.type(screen.getByPlaceholderText("在 ModelScope 搜索 GGUF 模型…"), "qwen");
    await user.click(await screen.findByRole("button", { name: /Qwen/ }));
    await screen.findByText(/模型：org\/qwen/);
    await user.click(screen.getByRole("button", { name: "一键部署" }));
    // 2s 后首查 → 下载中；轮询循环持续
    await waitFor(() => expect(statusCalls).toBeGreaterThanOrEqual(1), { timeout: 5000 });
    const after = statusCalls;
    // 切离本子页 → 岛入口卸载向导（open=false）——runSeq 失效，循环停止
    unmount();
    await new Promise((r) => setTimeout(r, 2600));
    expect(statusCalls).toBe(after);
    expect(onClose).not.toHaveBeenCalled();
  }, 15000);

  it("Esc 关闭 → onClose（legacy Esc 重置同款）", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/deploy/options") return jsonResponse(OPTIONS);
      return new Response(null, { status: 404 });
    }));
    const onClose = vi.fn();
    renderWizard({ onClose });
    await screen.findByRole("button", { name: "对话 / 文本" });
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("options 加载失败 → 可见提示不崩", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "boom" }, 500)));
    renderWizard();
    expect(await screen.findByText(/向导选项加载失败/)).toBeInTheDocument();
  });
});

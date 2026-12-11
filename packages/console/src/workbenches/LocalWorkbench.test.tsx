/* S7-③ 本地推理工作台（O5 设计 §3.3）：Master-Detail（实例列表 + 健康徽标 +
 * 需重启徽标）+ 生命周期（启动/停止/休眠释放/重启生效）+ 参数表单
 * （docker 形 params 禁用——惰性字段；argv 硬值并存「需检查」P-O5-4）+
 * 平台过滤能力包目录（platform_note/native_packs 消费）。 */
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LocalWorkbench } from "./LocalWorkbench";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const STATUS_OK = { name: "af", version: "0.1.2", started_at: "", upstreams: 0, requests_total: 0, capabilities: { engine_domain: true, gpu: true } };

const ENGINES_CONFIG = {
  revision: 4,
  engines: {
    e1: {
      type: "generic", models: ["lm-1"], port: 9301, gpu_role: "exclusive",
      launch: { argv: ["llama-server", "-m", "m.gguf", "--port", "{port}"] },
      params: { ctx_size: 8192, batch_size: 128 },
      idle_timeout_s: 1800,
      anthropic_native: true,
      sleep: { enabled: true },
    },
    dkr: {
      type: "docker", models: ["dm-1"], port: 9302, gpu_role: "shared",
      image: "af-synthetic/eng:1", launch: { argv: [] },
      params: { ctx_size: 4096, batch_size: 64 },
    },
  },
};

const RUNTIME = {
  engines: {
    e1: { type: "generic", models: ["lm-1"], port: 9301, gpu_role: "exclusive", ownership: "owned", pid: 111, health: "healthy", error: false, sleep_supported: true, sleeping: false },
    dkr: { type: "docker", models: ["dm-1"], port: 9302, gpu_role: "shared", ownership: "stopped", pid: null, health: null, error: false, sleep_supported: false, sleeping: false },
  },
  switch_target: null,
};

const DEPLOY_OPTIONS = {
  capabilities: ["llm"],
  engines: [{ id: "llama_cpp", label: "llama.cpp", available: true, recommended: true }],
  platform: { os: "linux", arch: "x64", nvidia: true },
  platform_note: "Linux 宿主：检测到 NVIDIA GPU（合成示例）",
  native_packs: ["llm.mlx-synth"],
};

const PACKS_CATALOG = {
  packs: [
    {
      pack_id: "llm.ninfer", display_name: "NInfer（容器占位）", capability: "llm",
      builtin: true, risk_level: "low", platforms: ["linux"], synthetic_placeholder: true,
      manifest: { pack_id: "llm.ninfer", pack_version: "1", capability: "llm", model: { id: "m" }, runtime: { engine: "docker", image: "af-synthetic/x:0" }, resources: {}, lifecycle: {} },
    },
    {
      pack_id: "llm.mlx-synth", display_name: "MLX 原生（合成占位）", capability: "llm",
      builtin: true, risk_level: "low", platforms: ["darwin"], synthetic_placeholder: true,
      manifest: { pack_id: "llm.mlx-synth", pack_version: "1", capability: "llm", model: { id: "m2" }, runtime: { engine: "generic", launch_argv: [] }, resources: {}, lifecycle: {} },
    },
  ],
};

function stubAll(opts: {
  status?: unknown;
  config?: unknown;
  runtime?: unknown;
  catalog?: unknown;
  deploy?: unknown;
  posts?: string[];
  puts?: unknown[];
} = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
    const path = url.pathname;
    const method = init?.method ?? "GET";
    if (path === "/api/status") return jsonResponse(opts.status ?? STATUS_OK);
    if (path === "/admin/engines" && method === "GET") return jsonResponse(opts.config ?? ENGINES_CONFIG);
    if (path === "/admin/engines" && method === "PUT") {
      opts.puts?.push(JSON.parse(String(init?.body)));
      const body = JSON.parse(String(init?.body)) as { engines: unknown };
      return jsonResponse({ revision: 5, engines: body.engines });
    }
    if (path === "/api/engines") return jsonResponse(opts.runtime ?? RUNTIME);
    if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "nvidia-smi", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "nvidia-smi", state: "ok", gpus: [] } });
    if (path === "/admin/deploy/options") return jsonResponse(opts.deploy ?? DEPLOY_OPTIONS);
    if (path === "/admin/packs/catalog") return jsonResponse(opts.catalog ?? PACKS_CATALOG);
    if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
    if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
    if (path.startsWith("/admin/engines/") && method === "POST") {
      opts.posts?.push(path);
      return jsonResponse({ status: "started" });
    }
    if (path === "/admin/packs/install" && method === "POST") {
      opts.posts?.push(path);
      return jsonResponse({ pack_id: "x", status: "preflight" });
    }
    return jsonResponse({}, 404);
  }));
}

function renderBench() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><LocalWorkbench /></QueryClientProvider>);
}

describe("S7-③ 引擎域门控", () => {
  it("engine_domain=false → 「本机未启用」折叠，不挂面板", async () => {
    stubAll({ status: { ...STATUS_OK, capabilities: { engine_domain: false, gpu: false } } });
    renderBench();
    expect(await screen.findByTestId("local-offline")).toHaveTextContent("本机未启用");
    expect(screen.queryByTestId("local-master")).toBeNull();
  });
});

describe("S7-③ Master-Detail", () => {
  it("左列表：名称/模型/端口/ctx/健康徽标；右生命周期四动作", async () => {
    const posts: string[] = [];
    stubAll({ posts });
    const user = userEvent.setup();
    renderBench();
    const master = await screen.findByTestId("local-master");
    expect(master.textContent).toContain("e1");
    expect(master.textContent).toContain("lm-1");
    expect(master.textContent).toContain("9301");
    expect(master.textContent).toContain("8192");
    expect(screen.getByTestId("engine-health-e1")).toHaveTextContent("healthy");
    // 选择实例 → 右侧生命周期
    await user.click(screen.getByTestId("engine-item-e1"));
    expect(screen.getByTestId("engine-detail-e1")).toBeInTheDocument();
    await user.click(screen.getByTestId("engine-action-start"));
    await waitFor(() => expect(posts).toContain("/admin/engines/e1/start"));
    await user.click(screen.getByTestId("engine-action-stop"));
    await waitFor(() => expect(posts).toContain("/admin/engines/e1/stop"));
    await user.click(screen.getByTestId("engine-action-sleep"));
    await waitFor(() => expect(posts).toContain("/admin/engines/e1/sleep"));
    await user.click(screen.getByTestId("engine-action-restart"));
    await waitFor(() => {
      expect(posts.indexOf("/admin/engines/e1/stop")).toBeLessThan(posts.indexOf("/admin/engines/e1/start", posts.indexOf("/admin/engines/e1/stop") + 1));
    });
  });
});

describe("S7-③ 参数表单", () => {
  it("编辑 port/ctx/batch_size → 保存 CAS PUT；运行中实例标需重启", async () => {
    const puts: unknown[] = [];
    stubAll({ puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("local-master");
    await user.click(screen.getByTestId("engine-item-e1"));
    await user.clear(screen.getByTestId("param-port"));
    await user.type(screen.getByTestId("param-port"), "9401");
    await user.clear(screen.getByTestId("param-ctx"));
    await user.type(screen.getByTestId("param-ctx"), "16384");
    await user.click(screen.getByTestId("param-save"));
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as { expected_revision: number; engines: Record<string, { port: number; params: { ctx_size: number } }> };
    expect(body.expected_revision).toBe(4);
    expect(body.engines.e1.port).toBe(9401);
    expect(body.engines.e1.params).toMatchObject({ ctx_size: 16384, batch_size: 128 });
    // 运行中改声明 → 需重启徽标（声明≠运行值契约）
    expect(await screen.findByTestId("engine-restart-flag-e1")).toBeInTheDocument();
  });

  it("docker 形引擎 params 编辑禁用（惰性字段——容器发射参数由 image/env 表达）", async () => {
    stubAll();
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("local-master");
    await user.click(screen.getByTestId("engine-item-dkr"));
    expect(screen.getByTestId("param-ctx")).toBeDisabled();
    expect(screen.getByTestId("param-batch")).toBeDisabled();
    expect(screen.getByTestId("param-port")).not.toBeDisabled();  // port 仍可改
  });

  it("argv 硬值与 params 双源并存 → 「需检查」标注（P-O5-4）", async () => {
    stubAll({
      config: {
        revision: 1,
        engines: {
          e2: {
            type: "generic", models: ["lm-2"], port: 9303, gpu_role: "none",
            launch: { argv: ["llama-server", "--ctx-size", "32768", "--ctx", "{ctx}"] },
            params: { ctx_size: 4096, batch_size: 8 },
          },
        },
      },
      runtime: { engines: {}, switch_target: null },
    });
    renderBench();
    await userEvent.setup().click(await screen.findByTestId("engine-item-e2"));
    expect(await screen.findByTestId("param-hardvalue-flag-e2")).toHaveTextContent("需检查");
  });
});

describe("S7-③ 能力包目录（平台过滤）", () => {
  it("默认仅本机兼容条目 + platform_note + native_packs 标注；复选展开非当前平台", async () => {
    stubAll();
    const user = userEvent.setup();
    renderBench();
    const packs = await screen.findByTestId("packs-panel");
    await waitFor(() => {
      expect(packs.textContent).toContain("NInfer（容器占位）");       // linux 兼容
      expect(screen.getByTestId("platform-note").textContent)
        .toContain("Linux 宿主：检测到 NVIDIA GPU（合成示例）");
    });
    expect(screen.queryByTestId("pack-entry-llm.mlx-synth")).toBeNull();  // darwin 条目被过滤
    await user.click(screen.getByTestId("packs-show-other-platforms"));
    expect(screen.getByTestId("pack-entry-llm.mlx-synth")).toBeInTheDocument();
    expect(screen.getByTestId("pack-native-flag-llm.mlx-synth")).toBeInTheDocument();
  });

  it("安装占位条目：无 override → 后端 400 拒（带 image_override 输入）", async () => {
    const posts: string[] = [];
    const bodies: unknown[] = [];
    stubAll({ posts });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url.pathname === "/admin/packs/install" && init?.method === "POST") {
        posts.push(url.pathname);
        bodies.push(JSON.parse(String(init?.body)));
        return jsonResponse({ error: "catalog_placeholder_requires_override" }, 400);
      }
      const url2 = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      if (url2.pathname === "/api/status") return jsonResponse(STATUS_OK);
      if (url2.pathname === "/admin/engines") return jsonResponse(ENGINES_CONFIG);
      if (url2.pathname === "/api/engines") return jsonResponse(RUNTIME);
      if (url2.pathname === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (url2.pathname === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (url2.pathname === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (url2.pathname === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (url2.pathname === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("packs-panel");
    await waitFor(() => expect(screen.getByTestId("pack-override-llm.ninfer")).toBeInTheDocument());
    await user.type(screen.getByTestId("pack-override-llm.ninfer"), "af-synthetic/custom:9");
    await user.click(screen.getByTestId("pack-install-llm.ninfer"));
    await waitFor(() => expect(bodies.length).toBe(1));
    expect(bodies[0]).toMatchObject({ pack_id: "llm.ninfer", image_override: "af-synthetic/custom:9" });
  });
});

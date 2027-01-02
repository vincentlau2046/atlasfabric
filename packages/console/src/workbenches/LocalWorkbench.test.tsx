/* S7-③ 本地推理工作台（O5 设计 §3.3）：Master-Detail（实例列表 + 健康徽标 +
 * 需重启徽标）+ 生命周期（启动/停止/休眠释放/重启生效）+ 参数表单
 * （docker 形 params 禁用——惰性字段；argv 硬值并存「需检查」P-O5-4）+
 * 平台过滤能力包目录（platform_note/native_packs 消费）。 */
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
    expect(screen.getByTestId("engine-health-e1")).toHaveTextContent("运行正常");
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
    // Q04 T3（D1）：restart=服务端原子动作——单 POST /restart（旧 stop+start 组合退役）
    await waitFor(() => expect(posts).toContain("/admin/engines/e1/restart"));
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

/* ── S7h（安全评审九批）：生命周期 fail-open / 草稿 CAS / argv 无损编辑 ── */

describe("S7h-1 生命周期 fail-open 收口（Q04 T3 改约：restart=服务端原子动作）", () => {
  it("restart 500（启动失败继承）→ 不再发后续请求，需重启警示保留 + 失败信息浮出", async () => {
    const posts: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "POST";
      if (path === "/admin/engines/e1/restart" && method === "POST") {
        posts.push(path);
        return jsonResponse({ error: "engine_start_failed",
                              detail: "引擎进程启动早期退出（exit=3）\n日志尾：\nstub dying" }, 502);
      }
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") return jsonResponse(ENGINES_CONFIG);
      if (path === "/api/engines") return jsonResponse(RUNTIME);
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      return jsonResponse({}, 404);
    }));
    // 预置需重启旗标（重启语义的清除前提）
    window.localStorage.setItem("local-restart-flags", JSON.stringify({ e1: true }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("local-master");
    await user.click(screen.getByTestId("engine-item-e1"));
    await user.click(screen.getByTestId("engine-action-restart"));
    await waitFor(() => expect(posts).toEqual(["/admin/engines/e1/restart"]));  // 单动作
    expect(await screen.findByTestId("engine-restart-note")).toHaveTextContent("重启失败");
    expect(screen.getByTestId("engine-restart-flag-e1").style.display).not.toBe("none");  // 警示保留（display 开关诚实化）
  });
});

describe("Q04 T3 旗标收敛（verdict.ok ∧ spec_match==match 双门）", () => {
  interface Case {
    name: string;
    startStatus: number;
    startBody: Record<string, unknown>;
    specMatch: string | undefined;
    flagKept: boolean;
    note?: string;
  }
  const cases: Case[] = [
    { name: "T3a F03：start 500 → 旗标保留（误清根因钉）", startStatus: 500,
      startBody: { error: "engine_start_failed", detail: "boom" }, specMatch: "match", flagKept: true },
    { name: "T3b start ok+drift → 旗标保留（未接管）", startStatus: 200,
      startBody: { status: "started" }, specMatch: "drift", flagKept: true },
    { name: "T3c 收编②：start ok+unknown → 旗标保留（unknown≠match 防假清）", startStatus: 200,
      startBody: { status: "started" }, specMatch: undefined, flagKept: true },
    { name: "T3d start ok+match → 旗标清（接管钉）", startStatus: 200,
      startBody: { status: "started" }, specMatch: "match", flagKept: false },
  ];
  for (const c of cases) {
    it(c.name, async () => {
      const runtime = {
        engines: { ...RUNTIME.engines, e1: { ...RUNTIME.engines.e1, spec_match: c.specMatch } },
        switch_target: null,
      };
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
        const path = url.pathname;
        const method = init?.method ?? "GET";
        if (path === "/admin/engines/e1/start" && method === "POST") return jsonResponse(c.startBody, c.startStatus);
        if (path === "/api/engines") return jsonResponse(runtime);
        if (path === "/api/status") return jsonResponse(STATUS_OK);
        if (path === "/admin/engines") return jsonResponse(ENGINES_CONFIG);
        if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
        if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
        if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
        if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
        if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
        return jsonResponse({}, 404);
      }));
      window.localStorage.setItem("local-restart-flags", JSON.stringify({ e1: true }));
      const user = userEvent.setup();
      renderBench();
      await screen.findByTestId("local-master");
      await user.click(screen.getByTestId("engine-item-e1"));
      await user.click(screen.getByTestId("engine-action-start"));
      await waitFor(() => {
        const el = screen.getByTestId("engine-restart-flag-e1");
        if (c.flagKept) expect(el.style.display).not.toBe("none");
        else expect(el.style.display).toBe("none");
      });
    });
  }

  it("T3f Review Focus：restart 撞 409（生命周期并发）→ 呈「重启中」非错误横幅", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (path === "/admin/engines/e1/restart" && method === "POST") {
        return jsonResponse({ error: "concurrent_switch", detail: "引擎管理操作进行中" }, 409);
      }
      if (path === "/api/engines") return jsonResponse(RUNTIME);
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") return jsonResponse(ENGINES_CONFIG);
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      return jsonResponse({}, 404);
    }));
    window.localStorage.setItem("local-restart-flags", JSON.stringify({ e1: true }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("local-master");
    await user.click(screen.getByTestId("engine-item-e1"));
    await user.click(screen.getByTestId("engine-action-restart"));
    expect(await screen.findByTestId("engine-restart-note")).toHaveTextContent("重启中（生命周期操作并发");
    expect(screen.getByTestId("engine-restart-flag-e1").style.display).not.toBe("none");
  });
});

describe("S7h-2 草稿 CAS 纪律", () => {
  it("提交体用草稿创建时 revision；409 → 编辑保留 + 冲突提示", async () => {
    const puts: unknown[] = [];
    let gets = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (path === "/admin/engines" && method === "GET") {
        gets += 1;
        return jsonResponse({ revision: gets === 1 ? 4 : 9, engines: ENGINES_CONFIG.engines });
      }
      if (path === "/admin/engines" && method === "PUT") {
        puts.push(JSON.parse(String(init?.body)));
        return jsonResponse({ error: "revision_conflict", current_revision: 9 }, 409);
      }
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/api/engines") return jsonResponse(RUNTIME);
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      return jsonResponse({}, 404);
    }));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={qc}><LocalWorkbench /></QueryClientProvider>);
    await screen.findByTestId("local-master");
    await userEvent.setup().click(screen.getByTestId("engine-item-e1"));
    // 草稿创建（rev 4）后，后台配置视图被他端推进到 rev 9
    await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
    await waitFor(() => expect(screen.getByTestId("local-master").textContent).not.toContain("加载中"));
    const user = userEvent.setup();
    await user.clear(screen.getByTestId("param-port"));
    await user.type(screen.getByTestId("param-port"), "9501");
    await user.click(screen.getByTestId("param-save"));
    await waitFor(() => expect(puts.length).toBe(1));
    // RED：提交体必须用草稿创建时的 revision 4（非保存时的 9）
    expect((puts[0] as { expected_revision: number }).expected_revision).toBe(4);
    // 409 → 编辑保留（输入值仍在）+ 冲突提示
    expect(screen.getByTestId("param-save-note")).toHaveTextContent("冲突");
    expect((screen.getByTestId("param-port") as HTMLInputElement).value).toBe("9501");
  });
});

describe("S7h-3 argv/env 无损编辑（JSON 形态）", () => {
  it("含换行/首尾空白的 argv 元素 JSON 往返无损；非法 JSON 阻断保存", async () => {
    const puts: unknown[] = [];
    const argvNasty = ["a\nb ", " c\t", "x'y\"z"];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      const method = init?.method ?? "GET";
      if (path === "/admin/engines" && method === "GET") {
        return jsonResponse({ revision: 1, engines: { e3: {
          type: "generic", models: ["lm-3"], port: 9304, gpu_role: "none",
          launch: { argv: argvNasty },
        } } });
      }
      if (path === "/admin/engines" && method === "PUT") {
        puts.push(JSON.parse(String(init?.body)));
        return jsonResponse({ revision: 2, engines: {} });
      }
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/api/engines") return jsonResponse({ engines: {}, switch_target: null });
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("local-master");
    await user.click(screen.getByTestId("engine-item-e3"));
    await user.click(screen.getByTestId("param-advanced"));
    // RED：JSON 形态展示结构化真值（join("\n") 形态会破坏含换行元素）
    const argvBox = screen.getByTestId("param-argv") as HTMLTextAreaElement;
    expect(JSON.parse(argvBox.value)).toEqual(argvNasty);
    await user.click(screen.getByTestId("param-save"));
    await waitFor(() => expect(puts.length).toBe(1));
    expect((puts[0] as { engines: Record<string, { launch: { argv: string[] } }> }).engines.e3.launch.argv)
      .toEqual(argvNasty);   // 往返无损
    // 非法 JSON 阻断保存
    fireEvent.change(argvBox, { target: { value: "[not json" } });
    await user.click(screen.getByTestId("param-save"));
    expect(puts.length).toBe(1);   // 不再发 PUT
    expect(screen.getByTestId("param-save-note")).toHaveTextContent("JSON");
  });
});

/* ── K02 宿主事实统一投影（P1）：页面回归证据（F4 复核追补）──
 * 同源链：LocalWorkbench ← /admin/deploy/options ← deploy_options ←
 * device.host_facts ← host_profile（网关侧 HTTP 断言见 gateway
 * test_host_facts.py；页面侧钉「服务端 note 逐字透出 + 旧契约不变」）。 */
describe("K02 宿主事实统一投影：页面回归", () => {
  it("降级画像：未检测到理由逐字渲染 + 安装预检旧契约不变 + 零配置写", async () => {
    const puts: unknown[] = [];
    const posts: string[] = [];
    stubAll({
      deploy: {
        ...DEPLOY_OPTIONS,
        platform: { os: "linux", arch: "x64", nvidia: false },
        platform_note: "Linux 宿主：未检测到可用 NVIDIA GPU——vLLM/SGLang/"
          + "Docker CUDA 容器框架不适配（不推荐），llama.cpp CPU 形态可行",
        native_packs: [],
      },
      puts, posts,
    });
    renderBench();
    await screen.findByTestId("platform-note");
    expect(screen.getByTestId("platform-note").textContent)
      .toContain("未检测到可用 NVIDIA GPU");          // 同源理由逐字透出
    expect(screen.getByText("NInfer（容器占位）")).toBeTruthy();  // 本机兼容集原样
    expect(screen.queryByText("MLX 原生（合成占位）")).toBeNull();
    expect(puts).toEqual([]);                          // 旧配置不变：纯渲染零写
    expect(posts).toEqual([]);
  });

  it("跨平台浏览器仍显示网关宿主：平台过滤来自服务端 options（非浏览器侧）", async () => {
    stubAll({ deploy: { ...DEPLOY_OPTIONS,
      platform: { os: "linux", arch: "x64", nvidia: true } } });
    renderBench();
    await screen.findByTestId("platform-note");
    expect(screen.getByTestId("platform-note").textContent)
      .toContain("Linux 宿主");                        // 服务端宿主真值
    expect(screen.queryByText("MLX 原生（合成占位）")).toBeNull();
  });

  it("P2 展示模型级就绪、管理口降级与 Metal 层卸载只读徽章", async () => {
    stubAll({
      runtime: {
        engines: {
          e1: {
            type: "generic", models: ["m1"], port: 8081, gpu_role: "exclusive",
            ownership: "owned", pid: 42, health: "healthy", error: false,
            sleep_supported: false, sleeping: false, spec_match: "match",
            model_evidence: { state: "matched", served_name: "qwen3-4b-q4km" },
            admin_plane: { state: "degraded", port: 8082 },
            metal_evidence: { verified: true, offloaded_layers: 37, total_layers: 37 },
          },
        },
        switch_target: null,
      },
    });
    renderBench();
    await userEvent.setup().click(await screen.findByTestId("engine-item-e1"));
    const mev = await screen.findByTestId("engine-model-evidence-e1");
    expect(mev.textContent).toContain("模型就绪: qwen3-4b-q4km");
    expect(screen.getByTestId("engine-admin-plane-e1").textContent).toContain("管理口降级");
    expect(screen.getByTestId("engine-metal-evidence-e1").textContent).toContain("Metal 37/37 层");
    // L04：非 AtlasInfer 实例（含 Mac / 通用引擎）绝不展示 RSI 入口
    expect(screen.queryByTestId("engine-rsi-panel-e1")).toBeNull();
  });

  it("P4 L04：仅对 managed_adapter=atlasinfer 展示只读 9 字段 RSI 面板，非 AtlasInfer 实例零请求且隐藏", async () => {
    const rsiCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") {
        return jsonResponse({
          revision: 1,
          engines: {
            ai_linux: {
              type: "docker", managed_adapter: "atlasinfer", models: ["glimmer-30b"],
              port: 18520, gpu_role: "exclusive", image: "atlasinfer:0.2.26-sm120a",
              launch: { argv: [] },
            },
            mac_metal: {
              type: "generic", managed_adapter: "llama_cpp_metal", models: ["qwen-4b"],
              port: 18521, gpu_role: "exclusive", launch: { argv: ["/bin/true"] },
            },
          },
        });
      }
      if (path === "/api/engines") return jsonResponse({ engines: {}, switch_target: null });
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      if (path.startsWith("/admin/diagnostics/rsi/")) {
        rsiCalls.push(path);
        return jsonResponse({
          deployment_id: "ai_linux",
          runtime_generation: 2,
          observed_at: "2026-12-31T10:00:00+00:00",
          collection_state: "ok",
          reason_code: null,
          engine_version: "0.2.26+0015d7881",
          runtime_state: "L0_ACTIVE",
          served_model: "Glimmer-30B-NVFP4",
          queue_depth: 0,
        });
      }
      return jsonResponse({}, 404);
    }));
    const user = userEvent.setup();
    renderBench();
    // 1) 选中 Mac Metal 引擎 -> RSI 面板隐藏，零 RSI 请求
    await user.click(await screen.findByTestId("engine-item-mac_metal"));
    expect(screen.queryByTestId("engine-rsi-panel-mac_metal")).toBeNull();
    // 2) 切换到 AtlasInfer 引擎 -> 渲染只读 9 字段 RSI 面板
    await user.click(screen.getByTestId("engine-item-ai_linux"));
    const fields = await screen.findByTestId("engine-rsi-fields-ai_linux");
    expect(fields.textContent).toContain("0.2.26+0015d7881");
    expect(fields.textContent).toContain("L0_ACTIVE");
    expect(fields.textContent).toContain("Glimmer-30B-NVFP4");
    expect(fields.textContent).toContain("排队：0");
    // 仅向 ai_linux 发过 RSI 请求，对 mac_metal 严格零请求
    expect(rsiCalls.length).toBeGreaterThanOrEqual(1);
    expect(rsiCalls.every((p) => p === "/admin/diagnostics/rsi/ai_linux")).toBe(true);
  });

  it("P4 L04（Mac 纯本地金属实例）：无 AtlasInfer 实例时完全隐藏且零 RSI 请求", async () => {
    const rsiCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      const path = url.pathname;
      if (path === "/api/status") return jsonResponse(STATUS_OK);
      if (path === "/admin/engines") {
        return jsonResponse({
          revision: 1,
          engines: {
            mac_only: {
              type: "generic", managed_adapter: "llama_cpp_metal", models: ["qwen-4b"],
              port: 18521, gpu_role: "exclusive", launch: { argv: ["/bin/true"] },
            },
          },
        });
      }
      if (path === "/api/engines") return jsonResponse({ engines: {}, switch_target: null });
      if (path === "/api/gpu") return jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "s", vram_used_mb: null, vram_total_mb: null, util_pct: null, host: { source: "s", state: "unknown" } });
      if (path === "/admin/deploy/options") return jsonResponse(DEPLOY_OPTIONS);
      if (path === "/admin/packs/catalog") return jsonResponse(PACKS_CATALOG);
      if (path === "/admin/packs/status") return jsonResponse({ packs: [] });
      if (path === "/admin/packs/policy") return jsonResponse({ max_model_parameters_b: 4, system_reserved_memory_mb: 8192 });
      if (path.startsWith("/admin/diagnostics/rsi/")) {
        rsiCalls.push(path);
        return jsonResponse({});
      }
      return jsonResponse({}, 404);
    }));
    renderBench();
    await screen.findByTestId("engine-detail-mac_only");
    expect(screen.queryByTestId("engine-rsi-panel-mac_only")).toBeNull();
    expect(rsiCalls).toEqual([]);
  });
});

describe("0.1.86 本地引擎「纳入模型池管理」开关", () => {
  it("默认未勾选；停机态 docker 引擎勾选保存仅写入 pool_managed=true 且不补 launch、不标需重启", async () => {
    const puts: Array<{ engines: Record<string, Record<string, unknown>> }> = [];
    const cfg = {
      revision: 12,
      engines: {
        "atlasinfer-qwen4": {
          type: "docker",
          managed_adapter: "atlasinfer",
          image: "atlasinfer:0.2.27",
          models: ["qwen4-35b-a3b-nvfp4"],
          port: 18092,
          gpu_role: "exclusive",
          task: "llm",
        },
        "emb-local": {
          type: "vllm",
          models: ["bge-m3"],
          port: 18095,
          gpu_role: "shared",
          task: "embedding",
          launch: { argv: ["vllm", "serve"] },
        },
      },
    };
    const rt = {
      engines: {
        "atlasinfer-qwen4": {
          type: "docker", models: ["qwen4-35b-a3b-nvfp4"], port: 18092,
          gpu_role: "exclusive", ownership: "stopped", pid: null, health: null,
          error: false, sleep_supported: false, sleeping: false,
        },
        "emb-local": {
          type: "vllm", models: ["bge-m3"], port: 18095,
          gpu_role: "shared", ownership: "stopped", pid: null, health: null,
          error: false, sleep_supported: false, sleeping: false,
        },
      },
      switch_target: null,
    };
    stubAll({ config: cfg, runtime: rt, puts });
    const user = userEvent.setup();
    renderBench();
    await screen.findByTestId("engine-detail-atlasinfer-qwen4");

    const box = screen.getByTestId("param-pool-managed") as HTMLInputElement;
    expect(box.checked).toBe(false);
    expect(box.disabled).toBe(false);
    await user.click(box);
    expect(box.checked).toBe(true);
    await user.click(screen.getByTestId("param-save"));

    await waitFor(() => expect(puts.length).toBe(1));
    expect(puts[0].engines["atlasinfer-qwen4"].pool_managed).toBe(true);
    expect(puts[0].engines["atlasinfer-qwen4"].launch).toBeUndefined();
    expect(screen.getByTestId("param-save-note").textContent).toContain("立即生效，无需重启引擎");

    // 切换到非 llm（embedding）引擎：开关禁用且提示仅 task=llm 可开启
    await user.click(screen.getByTestId("engine-item-emb-local"));
    await screen.findByTestId("engine-detail-emb-local");
    const embBox = screen.getByTestId("param-pool-managed") as HTMLInputElement;
    expect(embBox.disabled).toBe(true);
    expect(embBox.checked).toBe(false);
    expect(screen.getByTestId("param-pool-managed-note")).toHaveTextContent("task=llm");
  });
});

/** 云端厂商面板测试（P2 槽位10；legacy cloud.js region-A 行为契约锚定）：
 * - 取数口径：激活页才发 presets+providers（离页挂载零请求）；
 * - Provider 表 7 列保真（状态/协议/可路由/Key/测试/操作）；测试列读
 *   sessionStorage iff.cloud.teststatus；加载失败收起策展面板；空态指路；
 * - 预设流：选择 → env hint + 门禁禁用；测试通过放行；字段变更重置门禁；
 *   model_unavailable 归警告；
 * - 手动流：至少一个 Base URL；测试通过放行；添加后自动发现 + 表单清空；
 * - 策展面板：一次只开一个；勾选=可路由（enable/disable POST）；手填
 *   （add，supports_vision 仅勾选时传）；打标 chip；属性浮窗 diff 语义
 *   （清空=显式 null、0 按数字、非法内联报错、无变更零请求）；别名浮窗
 *   （预填、409 config_conflict 刷新重试、detail 优先）；
 * - 编辑浮窗：留空不改 Key / 移除凭证=none / 连接变更确认弹窗（真实探针
 *   警告文案）/ 409 与 probe 失败族内联；删除/移除模型 danger 确认；
 * - 发现：单个/全部 + R3 自动展开（按刷新后候选判定）；重载计数回执；
 * - UI.toast → 页内 note 条（slot-8 既定 delta 配方）。 */
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { CloudPanel } from "./CloudPanel";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PRESETS = [
  {
    id: "prov-a", display_name: "ProvA", openai_base: "https://a.example/v1",
    env_var: "IFF_PROV_A_KEY", model_count: 12, discovery: true,
  },
  {
    id: "prov-b", display_name: "ProvB", anthropic_base: "https://b.example",
    env_var: "IFF_PROV_B_KEY", model_count: null, discovery: false,
  },
];

const PROVIDER_A = {
  name: "prov-a", enabled: true, display_name: "ProvA", preset_id: "prov-a",
  openai_base: "https://a.example/v1", anthropic_base: "",
  discovery_enabled: true, discovery_interval: 3600,
  enabled_models: ["m-a1"],
  model_specs: [{ id: "m-manual", manual: true, supports_vision: true }],
  routable_caps: { "m-a1": { supports_vision: null } },
  candidates: ["m-a1", "m-a2"],
  routable_count: 2,
  key_env_var: "IFF_PROV_A_KEY", key_env_set: true, key_source: "env",
  aliases: { "a1-alias": "m-a1" },
  config_fingerprint: "fp-a",
};

const REGISTRY_MODELS = [
  { provider: "prov-a", model_id: "m-a1", openai_available: true },
  { provider: "prov-a", model_id: "m-manual", openai_available: true, anthropic_available: true },
];

function stubClipboard() {
  vi.stubGlobal("navigator", {
    ...navigator,
    clipboard: { writeText: vi.fn(async () => undefined) },
  });
}

/* 可变 providerState：策展动作后由测试改写，模拟服务端效果 + invalidate 重取 */
let providerState: Record<string, unknown>;

function makeRouter(log: Array<{ path: string; body: unknown; method: string }>) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    const method = init?.method ?? "GET";
    let body: unknown = null;
    if (typeof init?.body === "string") body = JSON.parse(init.body);
    log.push({ path, body, method });
    if (path === "/admin/cloud/presets") return jsonResponse({ presets: PRESETS });
    if (path === "/admin/cloud/providers" && method === "GET") {
      return jsonResponse({
        providers: [providerState],
        models: REGISTRY_MODELS,
        total_cloud_models: REGISTRY_MODELS.length,
      });
    }
    if (path === "/admin/cloud/providers" && method === "POST") {
      return jsonResponse({ status: "ok", provider: (body as { name?: string }).name });
    }
    if (path === "/admin/cloud/providers" && method === "DELETE") {
      return jsonResponse({ status: "deleted" });
    }
    if (path === "/admin/cloud/test") {
      const b = body as { url?: string; probe_model?: string };
      if (b.url === "https://bad.example") return jsonResponse({ error: "bad url" }, 400);
      if (b.probe_model === "m-gone") {
        return jsonResponse({ status: "model_unavailable", pass: false, message: "探测模型不在套餐内" });
      }
      return jsonResponse({ status: "ok", pass: true, message: "连接正常" });
    }
    if (path === "/admin/cloud/provider-models") return jsonResponse({ status: "ok" });
    if (path === "/admin/cloud/provider-test") {
      return jsonResponse({ ok: true, key_set: true, results: [] });
    }
    if (path === "/admin/cloud/provider-alias") {
      const b = body as { alias?: string };
      if (b.alias === "taken") return jsonResponse({ error: "alias_conflict", detail: "别名已被占用" }, 409);
      if (b.alias === "conflict") return jsonResponse({ error: "config_conflict" }, 409);
      return jsonResponse({ status: "ok" });
    }
    if (path === "/admin/cloud/provider-update") {
      const b = body as { openai_base?: string };
      if (b.openai_base === "https://probe.fail") {
        return jsonResponse({ error: "probe_failed", detail: "探针失败: 401" }, 400);
      }
      if (b.openai_base === "https://conflict.example") {
        return jsonResponse({ error: "config_conflict" }, 409);
      }
      return jsonResponse({ status: "ok" });
    }
    if (path === "/admin/cloud/discover") return jsonResponse({ cloud_models: 2 });
    if (path === "/admin/cloud/reload") return jsonResponse({ providers: 1, cloud_models: 2 });
    return new Response(null, { status: 404 });
  });
}

function makeqc() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
}

function renderPanel(qc: QueryClient, opts: { active?: boolean; activeSeq?: number } = {}) {
  return render(
    <QueryClientProvider client={qc}>
      <CloudPanel active={opts.active ?? true} activeSeq={opts.activeSeq ?? 0} />
    </QueryClientProvider>,
  );
}

async function openCurationPanel() {
  // findByRole 自带重试：providers 未加载完成时行按钮尚不存在
  fireEvent.click(await screen.findByRole("button", { name: "模型" }));
  await waitFor(() =>
    expect(screen.getByText("模型管理：prov-a")).toBeInTheDocument(),
  );
}

/** 同名按钮按容器消歧（legacy 预设/手动卡按钮同文案，DOM 并存） */
function btnIn(containerId: string, name: string) {
  const btn = screen
    .getAllByRole("button", { name })
    .find((b) => b.closest(`#${containerId}`));
  if (!btn) throw new Error(`button "${name}" not found in #${containerId}`);
  return btn;
}

beforeEach(() => {
  providerState = JSON.parse(JSON.stringify(PROVIDER_A));
  vi.stubGlobal(
    "sessionStorage",
    (() => {
      const m = new Map<string, string>();
      return {
        getItem: (k: string) => (m.has(k) ? m.get(k)! : null),
        setItem: (k: string, v: string) => void m.set(k, v),
        removeItem: (k: string) => void m.delete(k),
        clear: () => void m.clear(),
      };
    })(),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("取数口径与 Provider 表", () => {
  it("激活挂载：presets + providers 两 GET；7 列行渲染（状态/协议/可路由/Key/操作）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await waitFor(() => expect(log.length).toBe(2));
    expect(await screen.findByText("prov-a")).toBeInTheDocument();
    expect(screen.getByText("已启用")).toBeInTheDocument();
    expect(screen.getByText("已设置")).toBeInTheDocument();
    expect(screen.getByText("IFF_PROV_A_KEY")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "发现全部" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "重载配置" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "编辑" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "删除" })).toBeInTheDocument();
  });

  it("离页挂载零请求；activeSeq 进入视图才取数", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    const qc = makeqc();
    const view = render(
      <QueryClientProvider client={qc}>
        <CloudPanel active={false} activeSeq={0} />
      </QueryClientProvider>,
    );
    await act(async () => {});
    expect(log.length).toBe(0);
    view.rerender(
      <QueryClientProvider client={qc}>
        <CloudPanel active={true} activeSeq={1} />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(log.length).toBe(2));
  });

  it("加载失败：表内 加载失败 · 原文 + 策展面板不残留", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") return jsonResponse({ error: "配置读失败" });
        if (path === "/admin/cloud/presets") return jsonResponse({ presets: PRESETS });
        return new Response(null, { status: 404 });
      }),
    );
    renderPanel(makeqc());
    expect(await screen.findByText(/加载失败 · 配置读失败/)).toBeInTheDocument();
    expect(screen.queryByText(/模型管理：/)).not.toBeInTheDocument();
  });

  it("空 providers：空态指路（使用预设或手动配置添加）", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string | URL) => {
        const path = typeof url === "string" ? url : url.pathname + url.search;
        if (path === "/admin/cloud/providers") return jsonResponse({ providers: [], models: [] });
        if (path === "/admin/cloud/presets") return jsonResponse({ presets: PRESETS });
        return new Response(null, { status: 404 });
      }),
    );
    renderPanel(makeqc());
    expect(
      await screen.findByText("暂无 Provider — 使用预设或手动配置添加"),
    ).toBeInTheDocument();
  });
});

describe("预设流（测试门禁）", () => {
  it("选择预设：表单出现、env hint、添加按钮禁用（title 请先测试并通过）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.click(screen.getByRole("button", { name: /ProvA/ }));
    expect(screen.getByText("已选预设")).toBeInTheDocument();
    expect(screen.getByText("ProvA", { selector: ".cp-form-value, .cp-form-value *" })).toBeInTheDocument();
    expect(
      screen.getByText("Key 将存为 IFF_PROV_A_KEY，写入 ~/.inferfabric/secrets.env"),
    ).toBeInTheDocument();
    const addBtn = btnIn("presetForm", "添加 Provider");
    expect(addBtn).toBeDisabled();
  });

  it("测试通过 → 添加放行；Key 字段变更 → 门禁重置 + 结果条提示", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.click(screen.getByRole("button", { name: /ProvA/ }));
    const keyInput = screen.getByLabelText("API Key", { selector: "#cpPresetApiKey" });
    fireEvent.change(keyInput, { target: { value: "sk-1" } });
    fireEvent.click(btnIn("presetForm", "测试"));
    const okBar = await screen.findByText("连接正常");
    expect(okBar.className).toContain("ok");
    const addBtn = btnIn("presetForm", "添加 Provider");
    await waitFor(() => expect(addBtn).toBeEnabled());
    // 任一字段变更 → 门禁失效（legacy R1/R2 失效规则）
    fireEvent.change(keyInput, { target: { value: "sk-2" } });
    expect(screen.getByText("配置已变更，请重新测试")).toBeInTheDocument();
    expect(btnIn("presetForm", "添加 Provider")).toBeDisabled();
    // test 请求体：预设 openai_base、protocol openai
    const testCall = log.find((c) => c.path === "/admin/cloud/test");
    expect(testCall?.body).toEqual({
      url: "https://a.example/v1",
      api_key: "sk-1",
      protocol: "openai",
    });
  });

  it("model_unavailable → 结果条警告（连接与鉴权正常）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.click(screen.getByRole("button", { name: /ProvA/ }));
    fireEvent.change(screen.getByLabelText("API Key", { selector: "#cpPresetApiKey" }), { target: { value: "sk-1" } });
    // 预设测试不带 probeModel（legacy preset-test 不读探测模型输入）——
    // 走 manual-test 语义等价：此处用 manual 卡验证警告归类（需先填 Base URL）
    fireEvent.change(screen.getByLabelText("OpenAI Base URL"), {
      target: { value: "https://relay.example/v1" },
    });
    fireEvent.change(screen.getByLabelText("探测模型"), { target: { value: "m-gone" } });
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    const warnBar = await screen.findByText("探测模型不在套餐内");
    expect(warnBar.className).toContain("warn");
  });

  it("预设取消：表单收起（再点已选卡同取消）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.click(screen.getByRole("button", { name: /ProvA/ }));
    expect(screen.getByText("已选预设")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => expect(screen.queryByText("已选预设")).not.toBeInTheDocument());
  });

  it("预设添加：POST {preset, api_key} → 自动发现（preset.discovery）→ 表单收起", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.click(screen.getByRole("button", { name: /ProvA/ }));
    fireEvent.change(screen.getByLabelText("API Key", { selector: "#cpPresetApiKey" }), { target: { value: "sk-1" } });
    fireEvent.click(btnIn("presetForm", "测试"));
    await screen.findByText("连接正常");
    fireEvent.click(btnIn("presetForm", "添加 Provider"));
    await waitFor(() => {
      expect(log.some((c) => c.path === "/admin/cloud/providers" && c.method === "POST")).toBe(true);
      expect(log.some((c) => c.path === "/admin/cloud/discover")).toBe(true);
    });
    expect(log.find((c) => c.path === "/admin/cloud/providers" && c.method === "POST")?.body)
      .toEqual({ preset: "prov-a", api_key: "sk-1" });
    expect(log.find((c) => c.path === "/admin/cloud/discover")?.body).toEqual({ provider: "prov-a" });
    await waitFor(() => expect(screen.queryByText("已选预设")).not.toBeInTheDocument());
    expect(screen.getByText(/ProvA 已添加/)).toBeInTheDocument();
  });
});

describe("手动流（测试门禁）", () => {
  function fillManual(name = "my-relay") {
    fireEvent.change(screen.getByLabelText("Provider 名称"), { target: { value: name } });
    fireEvent.change(screen.getByLabelText("API Key", { selector: "#cpApiKey" }), {
      target: { value: "sk-m" },
    });
    fireEvent.change(screen.getByLabelText("OpenAI Base URL"), {
      target: { value: "https://relay.example/v1" },
    });
  }

  it("无 Base URL：添加前测试提示（请填写至少一个 Base URL）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fireEvent.change(screen.getByLabelText("Provider 名称"), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    expect(screen.getByText("请填写至少一个 Base URL")).toBeInTheDocument();
    expect(log.every((c) => c.path !== "/admin/cloud/test")).toBe(true);
  });

  it("测试失败 → 结果条 fail + 添加禁用；通过后放行；添加 POST 四字段 + 自动发现 + 清空", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fillManual();
    fireEvent.change(screen.getByLabelText("OpenAI Base URL"), {
      target: { value: "https://bad.example" },
    });
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    const failBar = await screen.findByText("bad url");
    expect(failBar.className).toContain("fail");
    expect(btnIn("cpManualCard", "添加 Provider")).toBeDisabled();
    // 修正后通过
    fireEvent.change(screen.getByLabelText("OpenAI Base URL"), {
      target: { value: "https://relay.example/v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    await screen.findByText("连接正常");
    const addBtn = btnIn("cpManualCard", "添加 Provider");
    await waitFor(() => expect(addBtn).toBeEnabled());
    fireEvent.click(addBtn);
    await waitFor(() => {
      expect(log.some((c) => c.path === "/admin/cloud/discover" && (c.body as { provider?: string }).provider === "my-relay")).toBe(true);
    });
    const addCall = log.find((c) => c.path === "/admin/cloud/providers" && c.method === "POST");
    expect(addCall?.body).toEqual({
      name: "my-relay",
      api_key: "sk-m",
      openai_base: "https://relay.example/v1",
      anthropic_base: "",
    });
    await waitFor(() => {
      expect((screen.getByLabelText("Provider 名称") as HTMLInputElement).value).toBe("");
    });
    expect(screen.getByText(/my-relay 已添加/)).toBeInTheDocument();
  });

  it("手动测试字段变更 → 门禁重置（配置已变更，请重新测试）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findAllByText("ProvA");
    fillManual();
    fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
    await screen.findByText("连接正常");
    fireEvent.change(screen.getByLabelText("探测模型"), { target: { value: "m-new" } });
    expect(screen.getByText("配置已变更，请重新测试")).toBeInTheDocument();
    expect(btnIn("cpManualCard", "添加 Provider")).toBeDisabled();
  });
});

describe("策展面板（模型管理）", () => {
  it("模型按钮：面板展开（发现候选 + 已声明 + 注脚）；aria-expanded 翻转；再点收起", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    expect(screen.getByText("发现候选")).toBeInTheDocument();
    expect(screen.getByText("勾选后可路由")).toBeInTheDocument();
    expect(screen.getByText("已声明")).toBeInTheDocument();
    expect(
      screen.getByText("路由只认「已启用」 — 未勾选的候选按未知模型返回 404，不静默兜底"),
    ).toBeInTheDocument();
    expect(screen.getByText("m-a1")).toBeInTheDocument();
    expect(screen.getByText("m-a2")).toBeInTheDocument();
    expect(screen.getByText("m-manual")).toBeInTheDocument();
    expect(screen.getByText("手填")).toBeInTheDocument();
    const toggle = screen.getByRole("button", { name: "模型" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(screen.queryByText(/模型管理：/)).not.toBeInTheDocument(),
    );
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });

  it("勾选候选 m-a2 → enable POST；再点取消 → disable POST；无勾选态误触", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    const cb = screen.getByLabelText("m-a2") as HTMLInputElement;
    expect(cb.checked).toBe(false);
    fireEvent.click(cb);
    await waitFor(() => {
      const call = log.find((c) => c.path === "/admin/cloud/provider-models");
      expect(call?.body).toEqual({ provider: "prov-a", action: "enable", model: "m-a2" });
    });
    expect(screen.getByText("m-a2 已加入可路由")).toBeInTheDocument();
    fireEvent.click(cb);
    await waitFor(() => {
      expect(log.filter((c) => c.path === "/admin/cloud/provider-models")[1]?.body)
        .toEqual({ provider: "prov-a", action: "disable", model: "m-a2" });
    });
    expect(screen.getByText("m-a2 已隐藏")).toBeInTheDocument();
  });

  it("手填模型 + 视觉勾选：add POST 仅勾选时带 supports_vision；成功清空输入", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    const input = screen.getByLabelText("添加模型名");
    fireEvent.change(input, { target: { value: "m-new" } });
    fireEvent.click(screen.getByText("视觉", { selector: "label.cpm-cap *" }));
    fireEvent.click(screen.getByRole("button", { name: "添加" }));
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/provider-models")?.body).toEqual({
        provider: "prov-a",
        action: "add",
        model: "m-new",
        supports_vision: true,
      });
    });
    expect(screen.getByText(/m-new 已添加（恒可路由 · 视觉）/)).toBeInTheDocument();
    expect((input as HTMLInputElement).value).toBe("");
  });

  it("打标 chip：未声明 → 点击声明 supports_vision=true（POST tag）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    // 视觉 chip 同名两枚（m-a1 候选 + m-manual 规格行）——DOM 序候选区在前，[0] = m-a1
    const chip = screen.getAllByRole("button", { name: "视觉" })[0]!;
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(chip);
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/provider-models")?.body).toEqual({
        provider: "prov-a",
        action: "tag",
        model: "m-a1",
        supports_vision: true,
      });
    });
    expect(screen.getByText(/「视觉」已声明/)).toBeInTheDocument();
  });

  it("别名徽标 + 复制（剪贴板成功 → note）；别名浮窗预填/保存/409 冲突刷新", async () => {
    stubClipboard();
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    expect(screen.getByText("a1-alias")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "复制" }));
    await waitFor(() => expect(screen.getByText("已复制调用名：a1-alias")).toBeInTheDocument());
    // 打开别名浮窗（预填当前别名）
    // 别名按钮同名两枚（m-a1 候选 + m-manual 规格行）——[0] = m-a1
    fireEvent.click(screen.getAllByRole("button", { name: "别名" })[0]!);
    const input = screen.getByLabelText("别名") as HTMLInputElement;
    expect(input.value).toBe("a1-alias");
    fireEvent.change(input, { target: { value: "taken" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(await screen.findByText(/别名已被占用/)).toBeInTheDocument();
    // 冲突 → 刷新提示
    fireEvent.change(input, { target: { value: "conflict" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(
      await screen.findByText("配置已被其他修改更新 — 列表将刷新，请重试"),
    ).toBeInTheDocument();
    await waitFor(() => expect(log.filter((c) => c.path === "/admin/cloud/providers").length).toBeGreaterThan(1));
    // 保存请求体：指纹 CAS（两次保存——取最后一次，即 conflict 那次）
    const aliasCall = log.filter((c) => c.path === "/admin/cloud/provider-alias").at(-1);
    expect(aliasCall?.body).toEqual({
      provider: "prov-a",
      model_id: "m-a1",
      alias: "conflict",
      expected_config_fingerprint: "fp-a",
    });
  });

  it("移除已声明模型：danger 确认弹窗 → remove POST", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openCurationPanel();
    fireEvent.click(screen.getAllByRole("button", { name: "移除" })[0]!);
    expect(
      await screen.findByText('从 "已声明" 移除 "m-manual"？它将不再可路由。'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认执行" }));
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/provider-models")?.body).toEqual({
        provider: "prov-a",
        action: "remove",
        model: "m-manual",
      });
    });
    expect(screen.getByText("m-manual 已移除")).toBeInTheDocument();
  });

  it("发现全部 → discover {} → R3 自动展开首个有候选的策展面板", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    fireEvent.click(screen.getByRole("button", { name: "发现全部" }));
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/discover")?.body).toEqual({});
    });
    expect(
      await screen.findByText("模型发现完成 · 可路由 2 个模型 · 有候选则自动打开勾选面板"),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/模型管理：prov-a/)).toBeInTheDocument());
  });

  it("重载配置：POST reload → 计数 note + 重取", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    fireEvent.click(screen.getByRole("button", { name: "重载配置" }));
    expect(
      await screen.findByText("已重新加载: 1 个 provider, 2 个可路由模型"),
    ).toBeInTheDocument();
    expect(log.filter((c) => c.path === "/admin/cloud/reload")).toHaveLength(1);
  });
});

describe("属性浮窗（M2-T4 diff 语义）", () => {
  async function openAttrs() {
    await openCurationPanel();
    fireEvent.click(screen.getAllByRole("button", { name: "属性" })[0]!);
    await screen.findByText("模型属性 — m-a1");
  }

  it("回填 + 变更保存：只发变更字段（整数校验、清空=显式 null、0 按数字）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await openAttrs();
    const ctx = screen.getByLabelText("上下文窗口（tokens，整数）") as HTMLInputElement;
    // 非法输入 → 内联报错、浮窗保持
    fireEvent.change(ctx, { target: { value: "abc" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    expect(screen.getByText("上下文窗口（tokens，整数）：请输入合法整数")).toBeInTheDocument();
    // 合法变更 → tag POST 只带该字段
    fireEvent.change(ctx, { target: { value: "99000" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => {
      expect(log.find((c) => c.path === "/admin/cloud/provider-models")?.body).toEqual({
        provider: "prov-a",
        action: "tag",
        model: "m-a1",
        context_window: 99000,
      });
    });
    expect(screen.getByText("m-a1 属性已保存")).toBeInTheDocument();
  });

  it("无变更保存：零 POST + 关闭 + 无变更提示", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await openAttrs();
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(screen.queryByText(/模型属性 —/)).not.toBeInTheDocument(),
    );
    expect(screen.getByText("无变更 — 未发送请求")).toBeInTheDocument();
    expect(log.every((c) => c.path !== "/admin/cloud/provider-models")).toBe(true);
  });
});

describe("编辑浮窗（PR1 连接编辑）", () => {
  async function openEdit() {
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    await screen.findByText("编辑连接 — prov-a");
  }

  it("无变更保存：关闭 + 零请求提示；Key 留空不改（body 无 api_key）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openEdit();
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(screen.queryByText(/编辑连接 —/)).not.toBeInTheDocument(),
    );
    expect(screen.getByText("无变更 — 未发送请求")).toBeInTheDocument();
    expect(log.every((c) => c.path !== "/admin/cloud/provider-update")).toBe(true);
  });

  it("改 Base URL → 连接变更确认弹窗 → 确认后 POST（指纹 CAS）；probe 失败内联保留输入", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    await openEdit();
    fireEvent.change(screen.getByLabelText("OpenAI 兼容地址"), {
      target: { value: "https://probe.fail" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    // 确认弹窗（真实探针警告文案 verbatim）
    expect(
      await screen.findByText(
        "将用拟变更的值向上游发起真实生成探针（验证鉴权），通过后立即应用。旧凭证不会发送到新地址。",
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认" }));
    await waitFor(() => {
      const call = log.find((c) => c.path === "/admin/cloud/provider-update");
      expect(call?.body).toEqual({
        openai_base: "https://probe.fail",
        name: "prov-a",
        expected_config_fingerprint: "fp-a",
      });
    });
    expect(await screen.findByText(/探针失败: 401/)).toBeInTheDocument();
    expect(screen.getByText(/编辑连接 —/)).toBeInTheDocument(); // 浮窗保持
    // 修正为冲突值 → 409 → 刷新提示 + providers 重取
    fireEvent.change(screen.getByLabelText("OpenAI 兼容地址"), {
      target: { value: "https://conflict.example" },
    });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    fireEvent.click(await screen.findByRole("button", { name: "确认" }));
    expect(
      await screen.findByText(
        "配置已被外部修改（手改 YAML 或另一处编辑）— 请关闭后刷新列表重试",
      ),
    ).toBeInTheDocument();
    await waitFor(() => expect(log.filter((c) => c.path === "/admin/cloud/providers").length).toBeGreaterThan(1));
  });
});

describe("删除 Provider 与测试列状态", () => {
  it("删除：danger 确认（原文案）→ DELETE body {name}", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    await screen.findByText("prov-a");
    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    expect(
      await screen.findByText('确定删除 Provider "prov-a"？其发现的模型将一并移除。'),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "确认执行" }));
    await waitFor(() => {
      const call = log.find((c) => c.path === "/admin/cloud/providers" && c.method === "DELETE");
      expect(call?.body).toEqual({ name: "prov-a" });
    });
    expect(screen.getByText("Provider prov-a 已删除")).toBeInTheDocument();
  });

  it("测试列：sessionStorage 通过态渲染 通过 + 时间；无记录显示 未测试", async () => {
    sessionStorage.setItem(
      "iff.cloud.teststatus",
      // 块3 T6a（S3）：徽标绑配置指纹——种子条目须携当前指纹才有效
      JSON.stringify({ "prov-a": { pass: true, warn: false, ts: Date.now(), msg: "", fingerprint: "fp-a" } }),
    );
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    renderPanel(makeqc());
    expect(await screen.findByText("通过")).toBeInTheDocument();
    // 行内测试按钮：POST provider-test → 状态写回 sessionStorage
    fireEvent.click(btnIn("provTable", "测试"));
    await waitFor(() => {
      const call = log.find((c) => c.path === "/admin/cloud/provider-test");
      expect(call?.body).toEqual({ provider: "prov-a" });
    });
    expect(await screen.findByText("Provider prov-a 测试通过")).toBeInTheDocument();
    const saved = JSON.parse(sessionStorage.getItem("iff.cloud.teststatus")!);
    expect(saved["prov-a"].pass).toBe(true);
    expect(saved["prov-a"].fingerprint).toBe("fp-a"); // 重写回执携当前指纹
  });
});

/* ── 块2 T5：云端页过期修复（§1.2 审视：保存成功即重取；迟到测试不放行新输入） ── */
describe("T5 云端页过期修复", () => {
  it("RED: 别名保存成功 → 立即失效重取 providers（不离页即见新值）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    vi.stubGlobal("fetch", makeRouter(log));
    const qc = makeqc();
    renderPanel(qc);
    await openCurationPanel();
    await userEvent.click(screen.getAllByTitle("设置/修改/移除调用别名")[0]);
    const input = await screen.findByLabelText("别名");
    await userEvent.clear(input);
    await userEvent.type(input, "m-alias-new");
    await userEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(screen.queryByText(/已保存/)).not.toBeNull());
    // 保存 POST 之后必须跟随一次 providers GET（失效重取）
    const postIdx = log.findIndex((l) => l.path === "/admin/cloud/provider-alias" && l.method === "POST");
    const refetch = log.findIndex(
      (l, i) => i > postIdx && l.path === "/admin/cloud/providers" && l.method === "GET",
    );
    expect(postIdx).toBeGreaterThanOrEqual(0);
    expect(refetch).toBeGreaterThan(postIdx);
  });

  it("RED: 连接测试在途改输入 → 迟到通过不放行（结果条作废提示，门禁保持关闭）", async () => {
    const log: Array<{ path: string; body: unknown; method: string }> = [];
    let releaseTest: (v: unknown) => void = () => {};
    const gate = new Promise((resolve) => { releaseTest = resolve; });
    vi.stubGlobal("fetch", vi.fn(async (url: string | URL, init?: RequestInit) => {
      const path = typeof url === "string" ? url : url.pathname + url.search;
      const method = init?.method ?? "GET";
      log.push({ path, body: null, method });
      if (path === "/admin/cloud/presets") return jsonResponse({ presets: PRESETS });
      if (path === "/admin/cloud/providers" && method === "GET") {
        return jsonResponse({ providers: [providerState], models: REGISTRY_MODELS,
                              total_cloud_models: REGISTRY_MODELS.length });
      }
      if (path === "/admin/cloud/test") {
        await gate;
        return jsonResponse({ status: "ok", pass: true, message: "连接正常" });
      }
      return new Response(null, { status: 404 });
    }));
    const qc = makeqc();
    renderPanel(qc);
    // 手动卡：填名称 + URL
    await userEvent.type(await screen.findByLabelText("Provider 名称"), "prov-x");
    const urlInputs = screen.getAllByLabelText(/OpenAI Base URL/);
    await userEvent.type(urlInputs[urlInputs.length - 1], "https://ok.example");
    await userEvent.click(screen.getByRole("button", { name: "测试连接" }));
    // 在途：改 URL（测试快照失效）
    await userEvent.type(urlInputs[urlInputs.length - 1], "/v2");
    releaseTest(undefined);
    await waitFor(() => expect(screen.getByText(/输入已变更/)).toBeInTheDocument());
    // 门禁未放行：添加按钮仍 disabled
    const addBtn = btnIn("cpManualCard", "添加 Provider");
    expect(addBtn).toHaveAttribute("disabled");
  });
});

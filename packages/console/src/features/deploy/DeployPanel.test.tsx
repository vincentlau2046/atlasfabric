import { render, screen, waitFor, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DeployPanel } from "./DeployPanel";

/* legacy deploy.js 行为契约逐一锚定（P2 槽位4，旧版表单折叠区）：
 * - /deploy 与 /pull 逻辑失败经 HTTP 200 返回——必须判 status：
 *   deploy 成功仅 {switched, already_active}；pull 成功仅 {pulled}；
 * - 重型操作显式确认（GPU 资源承诺 / 网络磁盘密集），取消零请求；
 * - in-flight 不定进度消息，响应后替换为结果文本（保留可见）；
 * - 成功 deploy → store.switchTab('tab-inference')；pull 成功 → forceRefresh。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

describe("DeployPanel（P2 槽位4 旧版部署表单）", () => {
  it("空名称 → 请输入模型名称，零请求", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    expect(await screen.findByText("请输入模型名称")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("deploy：确认弹窗（GPU 资源承诺文案）→ 取消零请求；确认后 POST {name,type} → switched → 结果 + 切推理页", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ name: "qwen2.5:7b", type: "vllm" });
      return jsonResponse({ status: "switched", port: 8001 });
    });
    vi.stubGlobal("fetch", fetchMock);
    const switchTab = vi.fn();
    const forceRefresh = vi.fn();
    (window as unknown as { store?: { switchTab?: (t: string) => void; forceRefresh?: () => void } }).store = { switchTab, forceRefresh };
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "qwen2.5:7b");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    expect(await screen.findByRole("dialog", { name: "部署模型" })).toBeInTheDocument();
    expect(screen.getByText(/将占用 GPU 资源，可能耗时数十秒加载权重/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "取消" }));
    expect(fetchMock).not.toHaveBeenCalled();
    // 再次确认 → 放行
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    await user.click(await screen.findByRole("button", { name: "确认部署" }));
    expect((await screen.findAllByText("qwen2.5:7b 部署完成")).length).toBeGreaterThan(0);
    expect(forceRefresh).toHaveBeenCalledTimes(1); // legacy：先 forceRefresh 再切页
    expect(switchTab).toHaveBeenCalledWith("tab-inference");
    // 进度卡保留可见（legacy showResult 保留可见）
    expect(screen.getByText("任务进度")).toBeInTheDocument();
  });

  it("deploy：HTTP 200 逻辑失败（status=error）→ 部署失败 + message；不切页", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ status: "error", message: "Unsupported type for auto-deploy" })));
    const switchTab = vi.fn();
    (window as unknown as { store?: { switchTab?: (t: string) => void } }).store = { switchTab };
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "m1");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    await user.click(await screen.findByRole("button", { name: "确认部署" }));
    // 结果卡 direct-text 含 detail（"m1 部署失败 — <span>…"）→ 精确串匹配不到，用正则
    expect((await screen.findAllByText(/m1 部署失败/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Unsupported type for auto-deploy/).length).toBeGreaterThan(0);
    expect(switchTab).not.toHaveBeenCalled();
  });

  it("deploy：引擎选择 llama_cpp 进确认文案与请求体", async () => {
    let body: unknown = null;
    vi.stubGlobal("fetch", vi.fn(async (_url: string | URL, init?: RequestInit) => {
      body = JSON.parse(String(init?.body));
      return jsonResponse({ status: "already_active" });
    }));
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "m2");
    await user.selectOptions(screen.getByLabelText("引擎类型"), "llama_cpp");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    expect(screen.getByText(/将部署 m2（llama\.cpp）/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "确认部署" }));
    await screen.findAllByText("m2 部署完成");
    expect(body).toEqual({ name: "m2", type: "llama_cpp" });
  });

  it("pull：确认 → POST {name,framework} → status=pulled → 拉取完成；非 pulled → 拉取未完成", async () => {
    const calls: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string | URL, init?: RequestInit) => {
      calls.push(JSON.parse(String(init?.body)));
      if (calls.length === 1) return jsonResponse({ status: "pulled", message: "ollama model m3 pulled" });
      return jsonResponse({ status: "error", message: "vllm pull not supported yet" });
    }));
    const forceRefresh = vi.fn();
    (window as unknown as { store?: { switchTab?: (t: string) => void; forceRefresh?: () => void } }).store = { forceRefresh };
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-pull-name" }), "m3");
    await user.click(screen.getByRole("button", { name: "拉取" }));
    expect(await screen.findByRole("dialog", { name: "拉取模型" })).toBeInTheDocument();
    expect(screen.getByText(/网络与磁盘密集，可能耗时数分钟/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "确认拉取" }));
    expect((await screen.findAllByText("m3 拉取完成")).length).toBeGreaterThan(0);
    expect(forceRefresh).toHaveBeenCalledTimes(1);
    // 第二次：非 pulled → 拉取未完成
    await user.click(screen.getByRole("button", { name: "拉取" }));
    await user.click(await screen.findByRole("button", { name: "确认拉取" }));
    expect((await screen.findAllByText(/m3 拉取未完成/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/vllm pull not supported yet/).length).toBeGreaterThan(0);
    expect(calls[1]).toEqual({ name: "m3", framework: "ollama" });
  });

  it("in-flight 进度消息可见，完成后替换为结果（gate 挂起观察）", async () => {
    let release: ((r: Response) => void) | null = null;
    const gate = new Promise<Response>((resolve) => { release = resolve; });
    vi.stubGlobal("fetch", vi.fn(async () => gate));
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "m4");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    await user.click(await screen.findByRole("button", { name: "确认部署" }));
    expect(await screen.findByText("正在部署 m4…")).toBeInTheDocument();
    release!(jsonResponse({ status: "switched" }));
    await waitFor(() => expect(screen.getAllByText("m4 部署完成").length).toBeGreaterThan(0));
  });

  it("槽位4 审查：确认弹窗 Esc → 取消（零请求，legacy ui.js 同款）", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "m9");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    expect(await screen.findByRole("dialog", { name: "部署模型" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "部署模型" })).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("HTTP 非 2xx → 部署失败（error/message 提取）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "Missing name" }, 400)));
    const user = userEvent.setup();
    render(<DeployPanel />);
    await user.type(screen.getByLabelText("模型名称", { selector: "#af-dep-name" }), "m5");
    await user.click(screen.getByRole("button", { name: "部署并切换" }));
    await user.click(await screen.findByRole("button", { name: "确认部署" }));
    expect((await screen.findAllByText(/m5 部署失败/)).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Missing name").length).toBeGreaterThan(0);
  });
});

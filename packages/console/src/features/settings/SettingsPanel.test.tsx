import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, fireEvent, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SettingsPanel } from "./SettingsPanel";

/* legacy settings.js 行为契约逐一锚定（P2 槽位5）：
 * - 授权设置三态分立（active/policy/enforced），按钮按 policy 渲染；
 *   开关写前确认（文案 verbatim）；全吊销守卫（key_count=0 拒绝开启）；
 * - 一次性 key 明文：只经文本渲染 + 代次守卫（迟到响应/切页/Esc 清空）；
 * - Key 保护密码：pwBytes（UTF-8 字节，4 个汉字=12B 合法）；首设零凭证
 *   console-password；改密两跳 login→password（X-CSRF-Token）；
 * - 网关控制/关于：数据源 legacy store snapshot（local_models/version/
 *   sync_meta），sync_meta 事件重渲染；开关 POST 后 forceRefresh；
 * - 状态加载失败两卡错误态（不留骨架）；
 * - 本机零门槛边界说明每次渲染重申。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { store?: unknown }).store;
});

type StatusT = Record<string, unknown>;
const STATUS_ACTIVE_ALL: StatusT = {
  active: true, policy: "all", enforced: true, key_count: 2, keys: [], password_set: true,
};
const STATUS_ACTIVE_OFF: StatusT = {
  active: true, policy: "off", enforced: false, key_count: 1, keys: [], password_set: false,
};
const STATUS_INACTIVE: StatusT = {
  active: false, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false,
};
const STATUS_POOLS: StatusT = {
  active: true, policy: "pools", enforced: true, key_count: 2, keys: [], password_set: true,
};

type Route = (path: string, init?: RequestInit) => Response | Promise<Response>;

function fetchRouter(route: Route) {
  return vi.fn(async (url: string | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url.pathname + url.search;
    return route(path, init);
  });
}

function stubStore(opts: { localModels?: Record<string, unknown>; version?: string; syncMeta?: Record<string, unknown> } = {}) {
  const listeners: Record<string, Array<() => void>> = {};
  const data = {
    local_models: opts.localModels ?? {},
    version: opts.version,
    sync_meta: opts.syncMeta ?? {},
  };
  vi.stubGlobal("store", {
    get: (k: string) => data[k as keyof typeof data],
    on: (key: string, cb: () => void) => { (listeners[key] ??= []).push(cb); },
    isGroupActive: () => true,
    forceRefresh: vi.fn(),
  });
  return { listeners, store: (window as unknown as { store: { forceRefresh: ReturnType<typeof vi.fn> } }).store };
}

function renderPanel(props: { active?: boolean; activeSeq?: number } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SettingsPanel active={props.active ?? true} activeSeq={props.activeSeq ?? 0} />
    </QueryClientProvider>,
  );
}

function statusRoute(status: StatusT) {
  return (path: string) => {
    if (path === "/admin/security/status") return jsonResponse(status);
    return new Response(null, { status: 404 });
  };
}

describe("SettingsPanel（P2 槽位5 授权设置）", () => {
  it("零门槛边界说明 + policy=all 三态徽章 + 仅「关闭新策略」按钮", async () => {
    vi.stubGlobal("fetch", fetchRouter(statusRoute(STATUS_ACTIVE_ALL)));
    stubStore();
    renderPanel();
    expect(await screen.findByText(/本机控制台不设登录/)).toBeInTheDocument();
    expect(screen.getByText("all — 新策略拦截全部请求")).toBeInTheDocument();
    expect(screen.getByText("实际鉴权：全部请求生效")).toBeInTheDocument();
    expect(screen.getByText(/有效密钥：2 把/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "开启鉴权" })).toBeNull();
    expect(screen.getByRole("button", { name: "关闭新策略" })).toBeInTheDocument();
  });

  it("policy=off：免密徽章 + 仅「开启鉴权」按钮 + enforced=false 未生效徽章", async () => {
    vi.stubGlobal("fetch", fetchRouter(statusRoute(STATUS_ACTIVE_OFF)));
    stubStore();
    renderPanel();
    expect(await screen.findByText("off — 本机免密推理（无 key 门禁）")).toBeInTheDocument();
    expect(screen.getByText("实际鉴权：未生效")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开启鉴权" })).toBeInTheDocument();
    // legacy settings.js:135-151 —— off 态不渲染「关闭新策略」（无可再关）及其恢复 hint
    expect(screen.queryByRole("button", { name: "关闭新策略" })).toBeNull();
    expect(screen.queryByText(/关闭即本机免密推理/)).toBeNull();
  });

  it("未初始化：开启文案 + 未生效徽章 + 开启鉴权；确认文案 verbatim → POST {enforce:true} → 明文回显 + 重取", async () => {
    let statusCalls = 0;
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      if (path === "/admin/security/status") { statusCalls += 1; return jsonResponse(STATUS_INACTIVE); }
      if (path === "/admin/security/enable") {
        expect(JSON.parse(String(init?.body))).toEqual({ enforce: true });
        return jsonResponse({ status: "ok", key: "fabric-test-key-plaintext" });
      }
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findByText("实际鉴权：未生效")).toBeInTheDocument();
    expect(screen.getByText(/密钥存储尚未初始化/)).toBeInTheDocument();
    const before = statusCalls;
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    expect(await screen.findByRole("dialog", { name: "开启推理 API 鉴权" })).toBeInTheDocument();
    expect(screen.getByText(/首次开启会自动生成一个 key（明文仅回显一次）/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "取消" }));
    expect(statusCalls).toBe(before); // 取消零请求（status 初始加载除外）
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    await user.click(await screen.findByRole("button", { name: "确认" }));
    expect(await screen.findByText(/fabric-test-key-plaintext/)).toBeInTheDocument();
    expect(screen.getByText(/明文仅本次显示/)).toBeInTheDocument();
    await waitFor(() => expect(statusCalls).toBe(before + 1)); // 实际鉴权以重读为准
  });

  it("全吊销守卫：active + key_count=0 → 开启鉴权直接拒绝（零请求不弹窗）", async () => {
    const fetchMock = fetchRouter(statusRoute({
      active: true, policy: "off", enforced: false, key_count: 0, keys: [], password_set: false,
    }));
    vi.stubGlobal("fetch", fetchMock);
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("off — 本机免密推理（无 key 门禁）");
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    expect(await screen.findByText(/密钥库已初始化但没有有效 key/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(fetchMock.mock.calls.every((c) => String(c[0]).endsWith("/admin/security/status"))).toBe(true);
  });

  it("一次性明文：Esc 清空；切离子页（active=false+seq）清空；迟到响应按代次丢弃", async () => {
    let statusCalls = 0;
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/security/status") { statusCalls += 1; return jsonResponse(STATUS_ACTIVE_OFF); }
      if (path === "/admin/security/enable") return jsonResponse({ status: "ok", key: "fabric-once-key" });
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    const { rerender } = renderPanel();
    await screen.findByText("off — 本机免密推理（无 key 门禁）");
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    await user.click(await screen.findByRole("button", { name: "确认" }));
    expect(await screen.findByText(/fabric-once-key/)).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByText(/fabric-once-key/)).toBeNull();
    // 再开一次 → 回显 → 切离清空
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    await user.click(await screen.findByRole("button", { name: "确认" }));
    expect(await screen.findByText(/fabric-once-key/)).toBeInTheDocument();
    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <SettingsPanel active={false} activeSeq={1} />
      </QueryClientProvider>,
    );
    expect(screen.queryByText(/fabric-once-key/)).toBeNull();
    expect(statusCalls).toBeGreaterThanOrEqual(2);
  });

  it("密码首设：两次不一致 / <12 字节拒 / 4 个汉字（12 UTF-8 字节）合法并 POST body", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      if (path === "/admin/security/status") return jsonResponse(STATUS_ACTIVE_OFF);
      if (path === "/admin/security/console-password") {
        bodies.push(JSON.parse(String(init?.body)));
        return jsonResponse({ status: "ok", provisioned: true });
      }
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/本机设置无需任何凭证/);
    const p1 = screen.getByLabelText("新密码（至少 12 字符）") as HTMLInputElement;
    const p2 = screen.getByLabelText("再输入一次") as HTMLInputElement;
    // 不一致（校验次序在字节规则前）
    await user.type(p1, "short");
    await user.type(p2, "different");
    await user.click(screen.getByRole("button", { name: "设置密码" }));
    expect(await screen.findByText("两次输入的密码不一致")).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    // 一致但 11 字节 → 字节规则拒（下限）
    await user.clear(p1);
    await user.type(p1, "abcde-fghij"); // 11B
    await user.clear(p2);
    await user.type(p2, "abcde-fghij");
    await user.click(screen.getByRole("button", { name: "设置密码" }));
    expect(await screen.findByText("密码需 12–1024 个 UTF-8 字节（约 12 个字母或 4 个汉字）")).toBeInTheDocument();
    expect(bodies).toHaveLength(0);
    // 4 个汉字 = 12 字节 → 合法（review F8：String.length 会误拒）
    await user.clear(p1);
    await user.type(p1, "一二三四");
    await user.clear(p2);
    await user.type(p2, "一二三四");
    await user.click(screen.getByRole("button", { name: "设置密码" }));
    expect(await screen.findByText("Key 保护密码已设置")).toBeInTheDocument();
    expect(bodies).toEqual([{ new_password: "一二三四" }]);
  });

  it("密码修改两跳：login 401 → 当前密码验证失败（第二跳零请求）；成功携 X-CSRF-Token", async () => {
    const calls: Array<{ path: string; headers?: Headers; body?: unknown }> = [];
    let wrong = true;
    vi.stubGlobal("fetch", fetchRouter((path, init) => {
      calls.push({ path, headers: new Headers(init?.headers), body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (path === "/admin/security/status") return jsonResponse(STATUS_ACTIVE_ALL);
      if (path === "/admin/keys/login") {
        if (wrong) return jsonResponse({ error: "当前密码不正确" }, 401);
        return jsonResponse({ csrf: "tok-9", expires_in: 900 });
      }
      if (path === "/admin/keys/password") return jsonResponse({ status: "ok" });
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText(/修改需控制台会话/);
    await user.type(screen.getByLabelText("当前密码"), "bad-cur");
    await user.type(screen.getByLabelText("新密码（至少 12 字符）"), "next-12-bytes-pw");
    await user.type(screen.getByLabelText("再输入一次"), "next-12-bytes-pw");
    await user.click(screen.getByRole("button", { name: "修改密码" }));
    expect(await screen.findByText(/当前密码验证失败：/)).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/admin/keys/password")).toHaveLength(0);
    // 当前密码正确 → 两跳
    wrong = false;
    await user.clear(screen.getByLabelText("当前密码"));
    await user.type(screen.getByLabelText("当前密码"), "good-cur");
    await user.click(screen.getByRole("button", { name: "修改密码" }));
    expect(await screen.findByText("Key 保护密码已修改")).toBeInTheDocument();
    const pwCall = calls.find((c) => c.path === "/admin/keys/password");
    expect(pwCall?.headers?.get("X-CSRF-Token")).toBe("tok-9");
    expect(pwCall?.body).toEqual({ current_password: "good-cur", new_password: "next-12-bytes-pw" });
  });

  it("网关控制卡：缓存命中标签 + 自动切换来源 + 限流徽章；切换 POST + forceRefresh", async () => {
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/security/status") return jsonResponse(STATUS_ACTIVE_ALL);
      if (path === "/admin/cache/toggle") return jsonResponse({ cache_enabled: false });
      if (path === "/admin/auto-switch/toggle") {
        return jsonResponse({ auto_switch: false, source: "env", env_locked: true, hint: "重启后回到 env 值" });
      }
      return new Response(null, { status: 404 });
    }));
    const { store } = stubStore({
      localModels: {
        cache_enabled: true,
        cache_stats: { hits: 12, size: 3, max: 500 },
        auto_switch: { enabled: true, source: "env" },
        rate_limit: { server_rpm: 60, model_rpm_default: 0, max_concurrent: 8, mode: "reject" },
      },
      version: "7.12.48",
      syncMeta: { rev: "cb5d335b" },
    });
    const user = userEvent.setup();
    renderPanel();
    expect(await screen.findByText("LRU 缓存 · 开 · 命中 12 次 · 在用 3/500 条")).toBeInTheDocument();
    expect(screen.getByText("自动切换 · 开 · 来源 env 锁定")).toBeInTheDocument();
    expect(screen.getByText("并发排队 8 路 · 每分钟限流 ≤ 60 次")).toBeInTheDocument();
    expect(screen.getByText("生效中")).toBeInTheDocument();
    // 关于卡
    expect(screen.getByText("v7.12.48")).toBeInTheDocument();
    expect(screen.getByText("cb5d335b")).toBeInTheDocument();
    // 缓存切换（gw 第一行按钮）
    const toggles = screen.getAllByRole("button", { name: "关闭" });
    expect(toggles).toHaveLength(2); // 缓存开 + 自动切换开（store 静态桩不随刷新变化）
    await user.click(toggles[0]!);
    expect(await screen.findByText("缓存已关闭")).toBeInTheDocument();
    expect(store.forceRefresh).toHaveBeenCalledTimes(1);
    // 自动切换切换（第二行按钮；响应带 env hint）
    await user.click(screen.getAllByRole("button", { name: "关闭" })[1]!);
    expect(await screen.findByText(/自动切换已关闭（重启后回到 env 值）/)).toBeInTheDocument();
    expect(store.forceRefresh).toHaveBeenCalledTimes(2);
  });

  it("rate_limit 字段缺失 → 回退静态标签（不白屏）", async () => {
    vi.stubGlobal("fetch", fetchRouter(statusRoute(STATUS_ACTIVE_ALL)));
    stubStore({ localModels: { cache_enabled: false } });
    renderPanel();
    expect(await screen.findByText("配置见 iff.yaml")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("LRU 缓存 · 关 · 上限 500 条")).toBeInTheDocument();
  });

  it("状态加载失败 → 两卡错误态（含各自恢复路径文案）", async () => {
    vi.stubGlobal("fetch", fetchRouter(() => jsonResponse({ error: "boom" }, 500)));
    stubStore();
    renderPanel();
    expect(await screen.findByText(/状态加载失败：boom（请刷新页面重试；或在本机用 CLI 管理）/)).toBeInTheDocument();
    expect(screen.getByText(/恢复路径：健康库在网关本机运行/)).toBeInTheDocument();
  });

  it("policy=pools（审查 Important-1：fec5325 的目的字面量）——部分生效徽章 + 双按钮并存态", async () => {
    // pools 是唯一 policy∉{all,off} 分支：开启鉴权（policy!=='all'）与
    // 关闭新策略（policy!=='off'）同时在场，两条恢复 hint 同条件并存。
    vi.stubGlobal("fetch", fetchRouter(statusRoute(STATUS_POOLS)));
    stubStore();
    renderPanel();
    expect(await screen.findByText("pools — 仅池化模型要求 key")).toBeInTheDocument();
    expect(screen.getByText("实际鉴权：部分生效（仅池化模型要求 key）")).toBeInTheDocument();
    expect(screen.getByText(/有效密钥：2 把/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "开启鉴权" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "关闭新策略" })).toBeInTheDocument();
    expect(screen.getByText(/开启后所有客户端请求需携带 API key（未携带将 401）。/)).toBeInTheDocument();
    expect(screen.getByText(/关闭即本机免密推理（回环仍限定本机访问），已建 key 全部保留/)).toBeInTheDocument();
  });

  it("一次性明文：迟到响应按代次丢弃（确认后 Esc → enable 迟到返回 key 不回显）", async () => {
    let statusCalls = 0;
    let releaseEnable: ((r: Response) => void) | null = null;
    const enableGate = new Promise<Response>((res) => { releaseEnable = res; });
    vi.stubGlobal("fetch", fetchRouter((path) => {
      if (path === "/admin/security/status") { statusCalls += 1; return jsonResponse(STATUS_ACTIVE_OFF); }
      if (path === "/admin/security/enable") return enableGate;
      return new Response(null, { status: 404 });
    }));
    stubStore();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText("off — 本机免密推理（无 key 门禁）");
    await user.click(screen.getByRole("button", { name: "开启鉴权" }));
    await user.click(await screen.findByRole("button", { name: "确认" }));
    // 弹窗已关、enable 在途 → Esc 清空（gen 自增）→ 迟到响应携 key 到达
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.keyDown(document, { key: "Escape" });
    releaseEnable!(jsonResponse({ status: "ok", key: "fabric-late-key" }));
    await waitFor(() => expect(statusCalls).toBeGreaterThan(1)); // invalidateStatus 仍发生
    expect(screen.queryByText(/fabric-late-key/)).toBeNull();   // 代次不匹配 → 不回显
  });

  it("sync_meta 事件 → 网关控制卡重渲染（cache_stats 实时字段）", async () => {
    vi.stubGlobal("fetch", fetchRouter(statusRoute(STATUS_ACTIVE_ALL)));
    const { listeners } = stubStore({ localModels: { cache_enabled: true } });
    renderPanel();
    expect(await screen.findByText("LRU 缓存 · 开 · 上限 500 条")).toBeInTheDocument();
    // snapshot 到达：store 数据更新 + 事件派发
    act(() => {
      (window as unknown as { store: { get: (k: string) => unknown } }).store.get = (k: string) =>
        k === "local_models"
          ? { cache_enabled: true, cache_stats: { hits: 7, size: 1, max: 500 } }
          : {};
      listeners.sync_meta![0]!();
    });
    expect(await screen.findByText("LRU 缓存 · 开 · 命中 7 次 · 在用 1/500 条")).toBeInTheDocument();
  });
});

describe("C1 命名清理（0.1.9 Task 7）", () => {
  it("关于卡产品标签 = AtlasFabric 网关（自命名不残留 IF）", async () => {
    stubStore();
    vi.stubGlobal("fetch", fetchRouter(() => jsonResponse(STATUS_ACTIVE_ALL)));
    renderPanel();
    expect(await screen.findByText("AtlasFabric 网关")).toBeInTheDocument();
    expect(screen.queryByText("InferFabric 网关")).not.toBeInTheDocument();
  });
});

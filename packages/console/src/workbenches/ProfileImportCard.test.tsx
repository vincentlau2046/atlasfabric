// S2 组件测试（FR-25 UI 面）：导入向导——预检失败不触网/POST 载荷与五组
// 渲染/added 默认不勾选+勾选后 differs=true/seq 序号闸（迟到响应丢弃）/换
// 文件重置空选择。apiFetch 全 mock（零真实网络）；File.text 用原型桩（jsdom
// 缺口，S1 同款）。
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { resetGuardsForTest } from "../lib/useSaveGuard";
import { resetDirtyForTest } from "../lib/dirtyForm";
import { ProfileImportCard } from "./ProfileImportCard";

const apiFetchMock = vi.fn();
vi.mock("../api/client", () => {
  class ApiError extends Error {
    constructor(public status: number, message: string, public body?: string) {
      super(message);
      this.name = "ApiError";
    }
  }
  return {
    ApiError,
    apiFetch: (...args: unknown[]) => apiFetchMock(...args),
    apiErrorMessage: (e: unknown) => `ERR:${String(e)}`,
  };
});

function previewPayload(over: Record<string, unknown> = {}) {
  return {
    preview_id: "pv-test-1",
    expires_in: 900,
    file_meta: { file_sha256: "a".repeat(64), exported_at: "2026-12-26T00:00:00Z",
      source_version: "0.1.64", entry_count: 2 },
    target: { instance: "inst-test", revisions: { profiles: 1, bindings: 0, keys: 0, pools: 0 },
      integrity: { profiles: "ok", pools: "ok" } },
    groups: { added: ["synth-add"], identical: [], conflict: [], blocked: [], local_only: [] },
    impacts: {},
    changeset: {},
    changeset_issues: [],
    differs: false,
    ...over,
  };
}

const VALID_FILE = JSON.stringify({
  atlasfabric_profile_export: 1, schema_version: 1, source_version: "0.1.64",
  exported_at: "2026-12-26T00:00:00Z",
  profiles: [{ id: "synth-add", kind: "cloud", models: ["synth-m1"] }],
});

function pickFile(text: string): void {
  const input = screen.getByTestId("profile-import-file") as HTMLInputElement;
  const file = new File([text], "export.json", { type: "application/json" });
  Object.defineProperty(file, "_text", { value: text });   // text() 桩数据源
  fireEvent.change(input, { target: { files: [file] } });
}

beforeEach(() => {
  cleanup();                 // 模块态污染根治：挂载/guard/dirty 跨测残留
  resetGuardsForTest();
  resetDirtyForTest();
  apiFetchMock.mockReset();
  // jsdom File 无 text()（S1 缺口）——原型桩
  Object.defineProperty(File.prototype, "text", {
    value: function () { return Promise.resolve(this._text ?? ""); },
    configurable: true,
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  delete (File.prototype as unknown as { text?: unknown }).text;
});

  async function page_drive_add_and_submit(): Promise<void> {
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "add" } });
    await waitFor(() => {
      if (screen.queryByTestId("profile-import-alert") != null) {
        throw new Error("ALERT=" + screen.getByTestId("profile-import-alert").textContent);
      }
      expect(screen.getByTestId("profile-import-ack")).toBeTruthy();
    });
    fireEvent.click(screen.getByTestId("profile-import-ack"));
    const submit = screen.getByTestId("profile-import-submit") as HTMLButtonElement;
    await waitFor(() => expect(submit).not.toBeDisabled());
    fireEvent.click(submit);
  }

describe("ProfileImportCard", () => {
  it("预检失败不触网（客户端校验器短路）", async () => {
    render(<ProfileImportCard />);
    pickFile("{not json");
    await waitFor(() => expect(screen.getByTestId("profile-import-alert")).toBeTruthy());
    expect(apiFetchMock).not.toHaveBeenCalled();
  });

  it("有效文件 POST 预览——五组渲染+added 默认不导入+differs=false 禁提交", async () => {
    apiFetchMock.mockResolvedValue({ data: previewPayload() });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    const post = apiFetchMock.mock.calls.find(
      (c) => c[0] === "/admin/config/import/preview") as unknown[] | undefined;
    expect(post).toBeTruthy();
    expect((post![1] as { json: { file_raw: string; selections: unknown[] } }).json.selections)
      .toEqual([]);
    const action = screen.getByTestId("profile-import-action-synth-add") as HTMLSelectElement;
    expect(action.value).toBe("none");                       // 默认不勾选
    const submit = screen.getByTestId("profile-import-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);                      // 空选择禁提交
  });

  it("勾选导入→重发带 selections→differs=true→J6 勾认后提交可用", async () => {
    apiFetchMock
      .mockResolvedValueOnce({ data: previewPayload() })
      .mockResolvedValueOnce({ data: previewPayload({
        differs: true,
        changeset: { "synth-add": { kind: "cloud", models: ["synth-m1"],
          ingress: { openai: false, anthropic: false }, enabled: false,
          source: "user", default_route: false } },
      }) });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "add" } });
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBeGreaterThanOrEqual(2));
    const second = apiFetchMock.mock.calls.at(-1)!;
    expect((second[1] as { json: { selections: { id: string; action: string }[] } })
      .json.selections).toEqual([{ id: "synth-add", action: "add" }]);
    const submit = screen.getByTestId("profile-import-submit") as HTMLButtonElement;
    expect(submit.disabled).toBe(true);                      // 未勾认来源
    fireEvent.click(screen.getByTestId("profile-import-ack"));
    await waitFor(() => expect(
      (screen.getByTestId("profile-import-submit") as HTMLButtonElement).disabled).toBe(false));
  });

  it("seq 序号闸：迟到响应静默丢弃（不吞最后一次点击）", async () => {
    let resolveSecond: (v: { data: unknown }) => void = () => {};
    apiFetchMock
      .mockResolvedValueOnce({ data: previewPayload() })       // ①首次预览即时回
      .mockImplementationOnce(() => new Promise((res) => {     // ②add 后预览挂起
        resolveSecond = res;
      }))
      .mockResolvedValueOnce({ data: previewPayload({          // ③重命名预览即时回
        differs: true,
        groups: { added: ["synth-add"], identical: [], conflict: [],
          blocked: [], local_only: [] },
        changeset: { "synth-a2": { kind: "cloud" } },
      }) });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "add" } });                           // ②挂起
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "rename" } });                        // 空 rename_to 不派发
    fireEvent.change(screen.getByTestId("profile-import-rename-synth-add"),
      { target: { value: "synth-a2" } });                      // ③即时回
    await waitFor(() => expect(
      screen.getByTestId("profile-import-rename-synth-add")).toBeTruthy());
    resolveSecond({ data: previewPayload() });                 // ②迟到 resolve
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBe(3));
    // 迟到的 differs=false 不得覆盖：改名输入框仍在（行态保持最新 seq）
    expect(screen.getByTestId("profile-import-rename-synth-add")).toBeTruthy();
    expect(screen.queryByTestId("profile-import-alert")).toBeNull();
  });

  it("选改名（空 rename_to）不派发预览；填入后重发带合法 rename_to", async () => {
    apiFetchMock.mockResolvedValue({ data: previewPayload() });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    const callsAfterPick = apiFetchMock.mock.calls.length;
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "rename" } });
    expect(screen.getByTestId("profile-import-rename-synth-add")).toBeTruthy();
    expect(apiFetchMock.mock.calls.length).toBe(callsAfterPick);   // 空值不触网
    fireEvent.change(screen.getByTestId("profile-import-rename-synth-add"),
      { target: { value: "synth-renamed" } });
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBe(callsAfterPick + 1));
    const last = apiFetchMock.mock.calls.at(-1)!;
    expect((last[1] as { json: { selections: { action: string; rename_to?: string }[] } })
      .json.selections).toEqual([{ id: "synth-add", action: "rename", rename_to: "synth-renamed" }]);
  });

  it("R3②：预检失败递增 seq——在飞旧 preview 迟到不复活旧分组", async () => {
    let resolveFirst: (v: { data: unknown }) => void = () => {};
    apiFetchMock.mockImplementationOnce(
      () => new Promise((res) => { resolveFirst = res; }));
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);                                     // call1 在飞
    await waitFor(() => expect(screen.getByTestId("profile-import-busy")).toBeTruthy());
    pickFile("{not json");                                    // 预检失败→seq 递增
    await waitFor(() => expect(screen.getByTestId("profile-import-alert")).toBeTruthy());
    resolveFirst({ data: previewPayload() });                 // call1 迟到 resolve
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBe(1));
    expect(screen.queryByTestId("profile-import-groups")).toBeNull();  // 不复活
  });

  it("R4①：400 首错 issues[0] 明示（字段路径进 alert）", async () => {
    apiFetchMock.mockRejectedValue(new ApiError(400, "invalid_file",
      JSON.stringify({ error: "invalid_file",
        issues: ["selections[synth-add].rename_to: 非法 profile id"] })));
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-alert")).toBeTruthy());
    expect(screen.getByTestId("profile-import-alert").textContent)
      .toContain("rename_to");
  });

  it("R4：断网后 status=applied——核验确认呈现回执（不自动重放）", async () => {
    // 路由式 mock：按 URL 确定性应答（无队列偏移脆弱性）
    const applyErr = new (await import("../api/client")).ApiError(
      500, "server error", JSON.stringify({ error: "internal" }));
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path === "/admin/config/import/apply") throw applyErr;
      if (path.includes("/admin/config/import/status")) {
        // 非阻断③：status 回执带真实计数——核验找回呈现真实计数（不假造 -1）
        return { data: { request_id: "req-x-00000001", state: "applied", applied: true,
          receipt: { request_id: "req-x-00000001", result: "applied",
            revisions: { profiles: 8 }, applied_count: 2,
            skipped_identical_count: 1, recoverable: true } } };
      }
      return { data: previewPayload({ differs: true }) };   // preview/重预览/刷新
    });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await page_drive_add_and_submit();
    await waitFor(() => expect(
      screen.getByTestId("profile-import-receipt").textContent).toContain("applied"));
    // 真实计数（来自 status receipt）而非占位 -1
    await waitFor(() => expect(
      screen.getByTestId("profile-import-receipt").textContent).toContain("应用 2 条"));
    await waitFor(() => expect(
      screen.getByTestId("profile-import-receipt").textContent).toContain("跳过 1 条"));
  });

  it("R4：status=pending_reconcile——横幅警示且禁自动重放", async () => {
    const applyErr2 = new (await import("../api/client")).ApiError(
      500, "server error", JSON.stringify({ error: "internal" }));
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path === "/admin/config/import/apply") throw applyErr2;
      if (path.includes("/admin/config/import/status")) {
        return { data: { request_id: "req-x-00000001", state: "pending_reconcile",
          applied: false } };
      }
      return { data: previewPayload({ differs: true }) };
    });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await page_drive_add_and_submit();
    await waitFor(() => expect(
      screen.getByTestId("profile-import-reconcile").textContent)
      .toContain("待人工核对"));
  });

  it("R4：request_in_flight——专属文案引导换键", async () => {
    const flightErr = new (await import("../api/client")).ApiError(
      409, "conflict", JSON.stringify({ error: "request_in_flight",
        issues: ["任务非终态"] }));
    apiFetchMock.mockImplementation(async (path: string) => {
      if (path === "/admin/config/import/apply") throw flightErr;
      return { data: previewPayload({ differs: true }) };
    });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await page_drive_add_and_submit();
    await waitFor(() => expect(
      screen.getByTestId("profile-import-alert").textContent)
      .toContain("换新任务"));
  });

  it("R4：重挂载找回——localStorage 有键则挂载查 status 显回执", async () => {
    apiFetchMock.mockResolvedValue({ data: { request_id: "req-keep-0000001",
      state: "applied", applied: true } });
    const { render: r2 } = await import("@testing-library/react");
    try { localStorage.setItem("af-import-last-request", "req-keep-0000001"); } catch { /* 忽略 */ }
    r2(<ProfileImportCard />);
    await waitFor(() => expect(
      screen.getByTestId("profile-import-receipt").textContent).toContain("applied"));
    // 找回态不假造计数（非阻断③）
    expect(screen.getByTestId("profile-import-receipt").textContent)
      .not.toContain("应用 0 条");
    try { localStorage.removeItem("af-import-last-request"); } catch { /* 忽略 */ }
  });

  it("换文件重置选择并自动重预览（selections 回空）", async () => {
    apiFetchMock.mockResolvedValue({ data: previewPayload() });
    render(<ProfileImportCard />);
    pickFile(VALID_FILE);
    await waitFor(() => expect(screen.getByTestId("profile-import-groups")).toBeTruthy());
    fireEvent.change(screen.getByTestId("profile-import-action-synth-add"),
      { target: { value: "add" } });
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBeGreaterThanOrEqual(2));
    pickFile(VALID_FILE.replace("synth-m1", "synth-m2"));
    await waitFor(() => expect(apiFetchMock.mock.calls.length).toBeGreaterThanOrEqual(3));
    const last = apiFetchMock.mock.calls.at(-1)!;
    expect((last[1] as { json: { selections: unknown[] } }).json.selections).toEqual([]);
  });
});

// S1（FR-24/AC-24）导出卡 UI 行为钉——护栏①③④（同一快照/折叠前置/双禁用
// +取消全勾回禁用/a11y 角色）+blob 内容过校验器+排除标记不泄。
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, afterEach } from "vitest";
import { ProfileExportCard } from "./ProfileExportCard";
import { validateProfileExportFile } from "../lib/profileExport";

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}
const PROFILES = {
  revision: 7,
  config_version: 3,
  profiles: {
    "p-a": { kind: "engine", models: ["m1", "m2"], credential_ref: "CRED-MARK",
      ingress: { openai: true, anthropic: false }, enabled: true, source: "user",
      note: "NOTE-MARK", default_route: true },
    "p-b": { kind: "cloud", models: ["m3"], credential_ref: null,
      ingress: { openai: true, anthropic: true }, enabled: false, source: "builtin", note: "" },
  },
};
function stubProfiles(opts: { fail?: boolean; profiles?: unknown } = {}) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/admin/profiles") {
      if (opts.fail) return jsonResponse({ error: "boom" }, 500);
      return jsonResponse({ ...PROFILES, profiles: opts.profiles ?? PROFILES.profiles });
    }
    return jsonResponse({}, 404);
  }));
}

describe("ProfileExportCard（S1 导出卡）", () => {
  it("载入快照→勾选→模型清单展示→导出：blob 过校验器+排除标记不泄+status 提示", async () => {
    stubProfiles();
    let captured: Blob | null = null;
    // 只钩静态方法（不可 spread 整个 URL——会破坏 new URL 构造器，护栏②相关）
    vi.spyOn(URL, "createObjectURL").mockImplementation(((b: Blob) => { captured = b; return "blob:x"; }) as typeof URL.createObjectURL);
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});   // jsdom 不容 blob 导航
    render(<ProfileExportCard />);
    const checkA = await screen.findByTestId("profile-export-check-p-a");
    await act(async () => { fireEvent.click(checkA); });
    // 模型清单展示（业务信息提示）
    expect(screen.getByTestId("profile-export-models").textContent).toContain("m1、m2");
    // 排除说明固定文案含 default_route（P3-⑤）且不回显 note/credential_ref 值
    const excluded = screen.getByTestId("profile-export-excluded").textContent ?? "";
    expect(excluded).toContain("default_route");
    expect(excluded).not.toContain("CRED-MARK");
    expect(excluded).not.toContain("NOTE-MARK");
    // 导出：blob 内容过校验器+排除标记不泄
    fireEvent.click(screen.getByTestId("profile-export-go"));
    await waitFor(() => expect(captured).not.toBeNull());
    const text = await new Promise<string>((resolve) => {   // jsdom Blob 无 text()——FileReader 读
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result));
      fr.readAsText(captured as unknown as Blob);
    });
    const v = validateProfileExportFile(text);
    expect(v.ok).toBe(true);
    expect(text).not.toContain("CRED-MARK");
    expect(text).not.toContain("NOTE-MARK");
    expect((screen.getByTestId("profile-export-note") as HTMLElement).getAttribute("role")).toBe("status");
  });

  it("未勾选禁用；勾后取消全勾→按钮回禁用（护栏④）", async () => {
    stubProfiles();
    render(<ProfileExportCard />);
    const checkA = await screen.findByTestId("profile-export-check-p-a");
    const go = screen.getByTestId("profile-export-go");
    expect(go).toBeDisabled();                       // 默认全不选
    await act(async () => { fireEvent.click(checkA); });
    expect(go).not.toBeDisabled();
    await act(async () => { fireEvent.click(checkA); });   // 取消勾选
    expect(go).toBeDisabled();                       // 回禁用
  });

  it("GET 失败：显式错误态+无导出钮（护栏①——不冒充空列表）", async () => {
    stubProfiles({ fail: true });
    render(<ProfileExportCard />);
    expect(await screen.findByTestId("profile-export-loaderror")).toBeTruthy();
    expect(screen.queryByTestId("profile-export-go")).toBeNull();
  });

  it("空源列表：empty 提示（非错误态）", async () => {
    stubProfiles({ profiles: {} });
    render(<ProfileExportCard />);
    expect(await screen.findByTestId("profile-export-empty")).toBeTruthy();
  });
});

describe("ProfileExportCard M2 排除清单", () => {
  it("勾选含不支持 kind 条目 → 导出后页面渲染被排除项（id+reason，不静默丢）", async () => {
    stubProfiles({ profiles: {
      "p-a": PROFILES.profiles["p-a"],
      "p-x": { kind: "future-kind", models: ["mx"], credential_ref: null,
        ingress: { openai: true, anthropic: false }, enabled: true, source: "user", note: "" },
    } });
    let captured: Blob | null = null;
    vi.spyOn(URL, "createObjectURL").mockImplementation(((b: Blob) => { captured = b; return "blob:x"; }) as typeof URL.createObjectURL);
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    render(<ProfileExportCard />);
    const checkA = await screen.findByTestId("profile-export-check-p-a");
    await act(async () => { fireEvent.click(checkA); });
    const checkX = await screen.findByTestId("profile-export-check-p-x");
    await act(async () => { fireEvent.click(checkX); });
    fireEvent.click(screen.getByTestId("profile-export-go"));
    const list = await screen.findByTestId("profile-export-excluded-list");
    expect(list.textContent).toContain("p-x");
    expect(list.textContent).toContain("kind 不在支持范围");
    expect((screen.getByTestId("profile-export-note") as HTMLElement).textContent).toContain("已导出 1 条");
    const text = await new Promise<string>((resolve) => {
      const fr = new FileReader();
      fr.onload = () => resolve(String(fr.result));
      fr.readAsText(captured as unknown as Blob);
    });
    expect(text).not.toContain("p-x");   // 被排除项不入包
  });
});

import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import { applyTheme, readStoredTheme } from "../theme";
import { Shell } from "./Shell";

afterEach(() => {
  window.localStorage.clear();
  delete document.documentElement.dataset.theme;
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubGateway() {
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    return jsonResponse({ name: "atlasfabric", version: "0.1.2", started_at: "", upstreams: 0, requests_total: 0 }, path === "/api/status" ? 200 : 404);
  }) as typeof fetch;
}

function renderShell() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><Shell /></QueryClientProvider>);
}

describe("S5 主题系统", () => {
  it("侧栏底部主题切换按钮存在（暖炭黑/暖瓷白）", () => {
    stubGateway();
    renderShell();
    expect(screen.getByTestId("theme-toggle")).toBeInTheDocument();
  });

  it("默认暖炭黑（无 dataset 覆写 = tokens.css :root 暗色默认）", () => {
    expect(readStoredTheme()).toBe("dark");
    applyTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("点击切换到暖瓷白：dataset.theme=light + localStorage 'theme' 持久化", async () => {
    const user = userEvent.setup();
    stubGateway();
    applyTheme("dark");
    renderShell();
    await user.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(window.localStorage.getItem("theme")).toBe("light");
    await user.click(screen.getByTestId("theme-toggle"));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem("theme")).toBe("dark");
  });

  it("存储恢复：localStorage light → applyTheme(readStoredTheme()) 复位浅色", () => {
    window.localStorage.setItem("theme", "light");
    expect(readStoredTheme()).toBe("light");
    applyTheme(readStoredTheme());
    expect(document.documentElement.dataset.theme).toBe("light");
  });

  it("存储值非法时回退 dark（不把任意字符串写上 dataset）", () => {
    window.localStorage.setItem("theme", "sepia");
    expect(readStoredTheme()).toBe("dark");
  });
});

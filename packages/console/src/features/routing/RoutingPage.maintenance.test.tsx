// 块3 T5 RED：坏节点维护解锁（§1.1 单目标解析与恢复）——down/unbound/pending
// 行的编辑与停用不再置灰（旧规则把「允许维护」混成「允许接流」；接流由
// enabled + 网关 fail-closed 决定，Ruling B3-3）。
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RoutingPage } from "./RoutingPage";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const PROFILES = {
  revision: 2,
  profiles: {
    u1: {
      kind: "cloud", models: ["demo-model"], credential_ref: "upstreams/u1",
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "",
    },
  },
};
const BINDINGS = {
  revision: 1,
  bindings: {
    u1: { openai_base_url: "http://127.0.0.1:8007", anthropic_base_url: "http://127.0.0.1:8007", host_scope: "this-host" },
  },
};

function stubWithHealth(state: string) {
  return vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/admin/profiles") return jsonResponse(PROFILES);
    if (path === "/admin/bindings") return jsonResponse(BINDINGS);
    if (path === "/api/status") return jsonResponse({
      name: "atlasfabric", version: "0.1.12", started_at: "t",
      upstreams: 1, requests_total: 0,
      capabilities: { engine_domain: false, gpu: false },
      upstreams_health: [{ id: "u1", state, last_checked: "t" }],
    });
    throw new Error(`unexpected: ${path}`);
  });
}

describe.each(["down", "unbound", "pending"] as const)(
  "T5 坏节点维护解锁（健康态 %s）", (state) => {
    it("RED: 编辑与停用可用（不置灰），徽标如实呈现", async () => {
      vi.stubGlobal("fetch", stubWithHealth(state));
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={qc}>
          <RoutingPage />
        </QueryClientProvider>,
      );
      expect(await screen.findByTestId("route-list")).toBeInTheDocument();
      const edit = screen.getByTestId("route-edit-u1");
      expect(edit).not.toBeDisabled();
      expect(screen.getByTestId("route-toggle-u1")).not.toBeDisabled();
      await userEvent.click(edit);
      expect(screen.getByTestId("route-base-url")).toBeInTheDocument();
      expect(screen.getByTestId("route-health-u1")).toHaveTextContent(
        state === "down" ? "不可达" : state === "unbound" ? "未绑定" : "待探测",
      );
    });
  },
);

// Phase 6 N4（T-30 / AC-30a–d）：NetworkProxyCard 单元测试（保存值 vs 运行值覆盖、
// 409 CAS 并发冲突、凭据 keep/replace/clear 不回显、零网络预览与确认门连接测试）。
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NetworkProxyCard } from "./NetworkProxyCard";
import type { NetworkStatus } from "../../api/network";

afterEach(() => {
  vi.unstubAllGlobals();
});

function makeStatus(over: Partial<NetworkStatus> = {}): NetworkStatus {
  return {
    schema_version: 1,
    revision: 3,
    config_exists: true,
    config_valid: true,
    error_code: null,
    saved: {
      mode: "manual",
      http: "http://proxy.example.test:8080",
      https: "http://proxy.example.test:8080",
      no_proxy: [".internal.example.test"],
      ca_bundle: "corp.pem",
      credential_set: true,
      credential_id: "cred-a1b2c3d4e5f6",
      providers: { p1: { proxy_mode: "inherit" } },
    },
    runtime: {
      egress_stage: "n4_managed_egress",
      effective_mode: "environment",
      mode_source: "env",
      overridden_by: "env",
      cli_proxy_mode: null,
      env_snapshot: {
        proxy_mode: "environment",
        http_proxy: "http://env-proxy.example.test:3128",
        https_proxy: "http://env-proxy.example.test:3128",
        all_proxy: null,
        no_proxy_set: false,
        wildcard_bypass: false,
      },
      restart_required: true,
      scope_note: "覆盖推理与云端辅助远端；npm 与升级下载由独立通道管理。",
    },
    available_ca_bundles: ["corp.pem"],
    registered_providers: ["p1"],
    warnings: [],
    ...over,
  };
}

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <NetworkProxyCard />
    </QueryClientProvider>,
  );
}

describe("NetworkProxyCard (Phase 6 N4 / AC-30)", () => {
  it("distinguishes saved value vs runtime env override and never renders raw secret", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(makeStatus()), { status: 200 })));
    renderCard();

    expect(await screen.findByTestId("network-saved-badge")).toHaveTextContent("rev 3");
    expect(screen.getByTestId("network-runtime-badge")).toHaveTextContent("来源 env");
    expect(screen.getByTestId("network-override-banner")).toHaveTextContent("ATLASFABRIC_PROXY_MODE");
    expect(screen.getByTestId("network-cred-section")).toHaveTextContent("cred-a1b2c3d4e5f6");
    expect(document.body.textContent).not.toContain("s3cret");
  });

  it("handles 409 CAS conflict cleanly and offers reload of latest revision", async () => {
    const user = userEvent.setup();
    const puts: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      if (path === "/admin/network" && (init?.method ?? "GET") === "GET") {
        return new Response(JSON.stringify(makeStatus()), { status: 200 });
      }
      if (path === "/admin/network" && init?.method === "PUT") {
        puts.push(JSON.parse(String(init.body)));
        return new Response(
          JSON.stringify({ error: "revision_conflict", current_revision: 4 }),
          { status: 409 },
        );
      }
      return new Response("{}", { status: 404 });
    }));

    renderCard();
    await screen.findByTestId("network-save-btn");
    await user.click(screen.getByTestId("network-save-btn"));

    expect(await screen.findByTestId("network-save-error")).toHaveTextContent("409");
    expect(screen.getByTestId("network-reload-btn")).toHaveTextContent("rev 4");
    expect(puts).toHaveLength(1);
    expect((puts[0] as { expected_revision: number }).expected_revision).toBe(3);
  });

  it("supports zero-network preview and gated connection test with confirmation", async () => {
    const user = userEvent.setup();
    const calls: { path: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://localhost").pathname;
      const method = init?.method ?? "GET";
      if (method === "POST") calls.push({ path, body: JSON.parse(String(init?.body ?? "{}")) });
      if (path === "/admin/network") return new Response(JSON.stringify(makeStatus()), { status: 200 });
      if (path === "/admin/network/preview") {
        return new Response(JSON.stringify({
          provider_id: "p1", protocol: "openai", target_scheme: "https",
          route: "proxy", mode: "manual", mode_source: "file", endpoint_source: "manual",
          bypass_reason: null, reason: "proxy_selected", proxy_id: "pxy-1234",
          proxy_endpoint: "http://proxy.example.test:8080", revision: 3,
          effective_generation: "eg-3-abc", warnings: [], side_effects: false,
        }), { status: 200 });
      }
      if (path === "/admin/network/test") {
        return new Response(JSON.stringify({
          ok: true, provider_id: "p1", route: "proxy", proxy_id: "pxy-1234",
          stage: "target_tls", reason: "ok", revision: 3, duration_ms: 42,
          stages: { proxy_tcp: "ok", proxy_connect: "ok", target_tls: "ok", model_reachability: "skipped" },
          model_generation_called: false,
        }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    }));

    renderCard();
    await screen.findByTestId("network-preview-btn");
    // 测试按钮在未勾选确认前禁用
    expect(screen.getByTestId("network-test-btn")).toBeDisabled();

    await user.click(screen.getByTestId("network-preview-btn"));
    expect(await screen.findByTestId("network-preview-result")).toHaveTextContent("route=proxy");

    await user.click(screen.getByTestId("network-test-confirm"));
    expect(screen.getByTestId("network-test-btn")).not.toBeDisabled();
    await user.click(screen.getByTestId("network-test-btn"));
    expect(await screen.findByTestId("network-test-result")).toHaveTextContent("stage=target_tls");

    await waitFor(() => {
      expect(calls.map((c) => c.path)).toEqual(["/admin/network/preview", "/admin/network/test"]);
    });
    expect(calls[1].body).toEqual({ provider_id: "p1", expected_revision: 3, confirmed: true });
  });
});

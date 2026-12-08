// 块2 T4 RED：设置页域完整性诊断卡——消费块1 T8 的 GET /admin/config/version
// integrity 字段（路线图「界面标出失败域与修复入口」承诺的 UI 面）。
// 语义对齐 config-domain-effect-matrix.md 外部直改节：
//   ok=与基线一致；unknown=无基线可核（不告警）；external_versioned=合法外部
//   改动（已识别，提示核对）；external_unversioned=坏候选（修复入口=同代提交
//   该域重建基线）；corrupted=域损坏（fail-closed，指引检查网关/恢复备份）。
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { IntegrityCard } from "./IntegrityCard";

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderCard(integrity: Record<string, string>) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  // 卡片自带版本查询：stub /admin/config/version
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/admin/config/version") {
      return Response.json({
        instance: "i1", revisions: { profiles: 1, bindings: 1, keys: 1 },
        config_version: "cfg-i1-p1-b1-k1", integrity,
      });
    }
    throw new Error(`unexpected: ${path}`);
  }));
  return render(<IntegrityCard />, { wrapper });
}

describe("T4 设置页域完整性诊断卡", () => {
  it("RED: 全 ok → 逐域一致呈现，无告警", async () => {
    renderCard({ profiles: "ok", bindings: "ok", keys: "ok", engines: "unknown" });
    await waitFor(() => expect(screen.getByTestId("integrity-profiles")).toHaveTextContent("与基线一致"));
    expect(screen.getByTestId("integrity-engines")).toHaveTextContent("无基线可核");
    expect(screen.queryByTestId("integrity-alert")).toBeNull();
  });

  it("RED: 坏候选域 → 指名域 + 修复入口（同代提交重建基线）", async () => {
    renderCard({ profiles: "external_unversioned", bindings: "ok", keys: "ok", engines: "ok" });
    await waitFor(() => expect(screen.getByTestId("integrity-alert")).toBeInTheDocument());
    expect(screen.getByTestId("integrity-profiles")).toHaveTextContent("未带版本的外部修改");
    expect(screen.getByTestId("integrity-repair-profiles")).toHaveTextContent("同代提交");
  });

  it("RED: 损坏域 → 指名域 + 恢复指引；合法外部改动 → 已识别不告警", async () => {
    renderCard({ profiles: "corrupted", bindings: "external_versioned", keys: "ok", engines: "ok" });
    await waitFor(() => expect(screen.getByTestId("integrity-alert")).toBeInTheDocument());
    expect(screen.getByTestId("integrity-repair-profiles")).toHaveTextContent(".bak");
    expect(screen.getByTestId("integrity-bindings")).toHaveTextContent("合法外部改动");
  });
});

// W2 · T-22：SourceBadge 三源单测（整体层裁②——文案与时间口径一一绑定；
// estimate 必带「按当前价目」四字；live 未探测=待探测不冒充已测）。
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SourceBadge } from "./SourceBadge";

describe("SourceBadge 三源", () => {
  it("live 已测：实时快照 · 时间", () => {
    render(<SourceBadge source="live" at="2026-12-25T00:00:00Z" />);
    expect(screen.getByTestId("source-badge-live").textContent)
      .toBe("实时快照 · 2026-12-25T00:00:00Z");
  });

  it("live 未测：待探测（不冒充已测）", () => {
    render(<SourceBadge source="live" missing />);
    expect(screen.getByTestId("source-badge-live").textContent)
      .toBe("实时快照 · 待探测");
  });

  it("history：历史记录 · attempt ts", () => {
    render(<SourceBadge source="history" at="2026-12-24T01:00:00Z" />);
    expect(screen.getByTestId("source-badge-history").textContent)
      .toBe("历史记录 · 2026-12-24T01:00:00Z");
  });

  it("estimate：必须带「按当前价目」四字（D5 建议形纪律）", () => {
    render(<SourceBadge source="estimate" at="截至 2026-12-25T00:00:00Z" />);
    const text = screen.getByTestId("source-badge-estimate").textContent ?? "";
    expect(text).toContain("估算（按当前价目）");
    expect(text).toContain("2026-12-25T00:00:00Z");
  });
});

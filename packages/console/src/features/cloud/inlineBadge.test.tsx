// 块3 T6a RED（0.1.13 批 S3）：行内 provider 测试徽标绑配置指纹——provider
// 配置变更后旧「通过」徽标失效（sessionStorage 按名键控、只写不清的残留面）。
// 语义：徽标条目记录测试发起时的 config_fingerprint；渲染时与 provider 当前
// 指纹不符 → 不显示通过徽标（显示待重测），编辑/重装不沿用旧结论。
import { afterEach, describe, expect, it, vi } from "vitest";

import { inlineTestEntryValid } from "./CloudPanel";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("T6a 行内测试徽标绑配置指纹（S3）", () => {
  it("RED: 指纹一致 → 徽标有效", () => {
    expect(inlineTestEntryValid(
      { pass: true, fingerprint: "fp-1" }, "fp-1")).toBe(true);
  });

  it("RED: 指纹不符（provider 已被编辑）→ 徽标失效", () => {
    expect(inlineTestEntryValid(
      { pass: true, fingerprint: "fp-1" }, "fp-2")).toBe(false);
  });

  it("RED: 旧条目无指纹（升级前存量）→ 一律失效（fail-closed）", () => {
    expect(inlineTestEntryValid({ pass: true }, "fp-1")).toBe(false);
    expect(inlineTestEntryValid(null, "fp-1")).toBe(false);
  });

  it("RED: 失败条目与指纹无关地保持失败", () => {
    expect(inlineTestEntryValid(
      { pass: false, fingerprint: "fp-1" }, "fp-1")).toBe(false);
  });
});

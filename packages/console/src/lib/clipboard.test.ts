// Q10 T2（0.1.45 工单 39cc，F07）：剪贴板统一口三形钉——真实成功/回退成功/
// 手动回落；绝不假报「已复制」。
import { afterEach, describe, expect, it, vi } from "vitest";
import { copyTextWithFallback } from "./clipboard";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("copyTextWithFallback 三形", () => {
  it("clipboard.writeText 成功 → { ok, via: clipboard }", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const v = await copyTextWithFallback("hello");
    expect(v).toEqual({ ok: true, via: "clipboard" });
    expect(writeText).toHaveBeenCalledWith("hello");
  });

  it("writeText 拒绝 → execCommand 回退成功 → { ok, via: exec-command }（textarea 已清场）", async () => {
    const writeText = vi.fn().mockRejectedValue(new DOMException("denied", "NotAllowedError"));
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    const exec = vi.fn(() => true);
    (document as unknown as { execCommand: unknown }).execCommand = exec;
    const v = await copyTextWithFallback("hello");
    expect(v).toEqual({ ok: true, via: "exec-command" });
    expect(exec).toHaveBeenCalledWith("copy");
    expect(document.querySelector("textarea")).toBeNull();   // 隐藏框已清场
  });

  it("clipboard 缺失且 execCommand 不可用 → { manual: true }（不假报成功）", async () => {
    vi.stubGlobal("navigator", {});
    delete (document as unknown as { execCommand?: unknown }).execCommand;
    const v = await copyTextWithFallback("hello");
    expect(v).toEqual({ ok: false, manual: true });
  });

  it("execCommand 返回 false → manual（不假报）", async () => {
    vi.stubGlobal("navigator", {});
    (document as unknown as { execCommand: unknown }).execCommand = vi.fn(() => false);
    const v = await copyTextWithFallback("hello");
    expect(v).toEqual({ ok: false, manual: true });
  });
});

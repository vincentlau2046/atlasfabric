// W3（FR-23/T-23）useSaveGuard 行为钉：同步 ref 锁（同 tick 双 acquire 互斥）、
// 待核验四分类读回（读回失败=无法确认）、核验期间锁不放、清态恢复。
import { renderHook, act, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { resetGuardsForTest, useSaveGuard, type VerifyOutcome } from "./useSaveGuard";

afterEach(() => resetGuardsForTest());

describe("useSaveGuard 同步锁", () => {
  it("同 tick 双 acquire 同键：第二次 false（React 批处理下 state 闭包漏锁的根钉）", () => {
    const { result } = renderHook(() => useSaveGuard());
    const first = result.current.acquire("engine-save:e1");
    const second = result.current.acquire("engine-save:e1");
    expect(first).toBe(true);
    expect(second).toBe(false);
    expect(result.current.isLocked("engine-save:e1")).toBe(true);
  });

  it("不同键互不相扰（对象×操作粒度）", () => {
    const { result } = renderHook(() => useSaveGuard());
    expect(result.current.acquire("engine-save:e1")).toBe(true);
    expect(result.current.acquire("engine-save:e2")).toBe(true);
    expect(result.current.acquire("cloud-save:p1")).toBe(true);
    expect(result.current.isLocked("engine-save:e1")).toBe(true);
    expect(result.current.isLocked("engine-save:e2")).toBe(true);
    expect(result.current.isLocked("cloud-save:p1")).toBe(true);
  });

  it("release 后可再 acquire", () => {
    const { result } = renderHook(() => useSaveGuard());
    result.current.acquire("cloud-save:p1");
    act(() => result.current.release("cloud-save:p1"));
    expect(result.current.isLocked("cloud-save:p1")).toBe(false);
    expect(result.current.acquire("cloud-save:p1")).toBe(true);
  });

  it("核验进行中锁不放（核验完成才可再写）", async () => {
    const { result } = renderHook(() => useSaveGuard());
    let resolveReadback!: (v: VerifyOutcome) => void;
    result.current.acquire("settings-config:write");
    let promise!: Promise<VerifyOutcome>;
    act(() => {
      promise = result.current.verifyWrite("settings-config:write", "保存结果待核验",
        () => new Promise<VerifyOutcome>((r) => { resolveReadback = r; }));
    });
    expect(result.current.isLocked("settings-config:write")).toBe(true);  // 核验未完成锁不放
    await act(async () => { resolveReadback("applied"); await promise; });
    expect(result.current.verifyOf("settings-config:write")?.outcome).toBe("applied");
  });
});

describe("useSaveGuard 待核验四分类", () => {
  it("读回 applied → outcome=applied", async () => {
    const { result } = renderHook(() => useSaveGuard());
    let outcome: VerifyOutcome | null = null;
    await act(async () => {
      outcome = await result.current.verifyWrite("settings-config:write", "待核验", async () => "applied");
    });
    expect(outcome).toBe("applied");
    expect(result.current.verifyOf("settings-config:write")?.outcome).toBe("applied");
  });

  it("读回抛错 → 无法确认（不冒充任何已确认态）", async () => {
    const { result } = renderHook(() => useSaveGuard());
    let outcome: VerifyOutcome | null = null;
    await act(async () => {
      outcome = await result.current.verifyWrite("settings-config:write", "待核验", async () => {
        throw new Error("network down");
      });
    });
    expect(outcome).toBe("unconfirmed");
    expect(result.current.verifyOf("settings-config:write")?.outcome).toBe("unconfirmed");
  });

  it("unchanged/other_changes 直通", async () => {
    const { result } = renderHook(() => useSaveGuard());
    await act(async () => {
      expect(await result.current.verifyWrite("k1", "a", async () => "unchanged")).toBe("unchanged");
    });
    await act(async () => {
      expect(await result.current.verifyWrite("k1", "b", async () => "other_changes")).toBe("other_changes");
    });
    expect(result.current.verifyOf("k1")?.outcome).toBe("other_changes");
  });

  it("clearVerify 清态（重新核对后恢复可写前提）", async () => {
    const { result } = renderHook(() => useSaveGuard());
    await act(async () => {
      await result.current.verifyWrite("k2", "a", async () => "unconfirmed");
    });
    act(() => result.current.clearVerify("k2"));
    expect(result.current.verifyOf("k2")).toBeNull();
  });
});

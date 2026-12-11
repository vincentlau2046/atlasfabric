// 块6 T2（A10）：test-setup 全局复位的存在性探针。
// 前一用例故意泄漏 spy/mock/定时器；本文件后续用例断言它们已被全局 afterEach 复位。
// 全局复位缺失时本文件必然红——这正是它的职责。
import { describe, expect, it, vi } from "vitest";

describe("global test isolation (test-setup afterEach)", () => {
  it("leaks a spy, a mock and fake timers on purpose", () => {
    vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 200 })));
    vi.useFakeTimers();
  });

  it("finds no leftover spy after the previous case", () => {
    expect(vi.isMockFunction(console.warn)).toBe(false);
  });

  it("finds no leftover global stub after the previous cases", () => {
    expect(vi.isMockFunction(globalThis.fetch)).toBe(false);
  });

  it("finds real timers after the previous cases", async () => {
    const t0 = Date.now();
    await new Promise((r) => setTimeout(r, 5));
    // >0 即证明真实计时器（fake timers 下 elapsed=0）；勿回改为 >=5——
    // setTimeout(5) 在 CI 负载/取整下可于 elapsed=4ms 触发，属毫秒粒度竞态。
    expect(Date.now() - t0).toBeGreaterThan(0);
  });
});

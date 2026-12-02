import { render } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// 边界 mock 在 echarts 库：我们拥有的是封装逻辑（init/setOption/dispose/resize），
// echarts 本体行为是库的（jsdom 里跑真 echarts 反而测不到封装契约）。
const chartInstance = {
  setOption: vi.fn(),
  resize: vi.fn(),
  dispose: vi.fn(),
};
const initMock = vi.fn(() => chartInstance);
vi.mock("echarts", () => ({
  init: (...args: unknown[]) => initMock(...(args as [])),
}));

import { EChart } from "./EChart";

describe("F5 EChart 封装（K3 边界）", () => {
  beforeEach(() => {
    initMock.mockClear();
    chartInstance.setOption.mockClear();
    chartInstance.dispose.mockClear();
    chartInstance.resize.mockClear();
  });

  it("挂载即 init（svg renderer + theme），option 经 notMerge setOption", () => {
    const option = { series: [] };
    const { unmount } = render(<EChart option={option} theme="dark" ariaLabel="延迟环" />);
    expect(initMock).toHaveBeenCalledTimes(1);
    const [dom, theme, opts] = initMock.mock.calls[0] as unknown as [
      HTMLElement, string, { renderer: string },
    ];
    expect(dom).toBeInstanceOf(HTMLElement);
    expect(theme).toBe("dark");
    expect(opts.renderer).toBe("svg");
    expect(chartInstance.setOption).toHaveBeenCalledWith(option, { notMerge: true });
    unmount();
  });

  it("卸载即 dispose（防实例泄漏）+ resize 监听随卸载摘除", () => {
    const addSpy = vi.spyOn(window, "addEventListener");
    const removeSpy = vi.spyOn(window, "removeEventListener");
    const { unmount } = render(<EChart option={{}} />);
    unmount();
    expect(chartInstance.dispose).toHaveBeenCalledTimes(1);
    const added = addSpy.mock.calls.find(([t]) => t === "resize");
    const removed = removeSpy.mock.calls.find(([t]) => t === "resize");
    expect(added).toBeTruthy();
    expect(removed).toBeTruthy();
    // 同一 handler 引用（可被 removeEventListener 真正摘除）
    expect(added![1]).toBe(removed![1]);
    addSpy.mockRestore();
    removeSpy.mockRestore();
  });

  it("option 变更 → 再 setOption（useRef 跨渲染保持实例）；theme 变更 → 重建实例", () => {
    const { rerender } = render(<EChart option={{ a: 1 }} />);
    rerender(<EChart option={{ a: 2 }} />);
    expect(chartInstance.setOption).toHaveBeenCalledTimes(2);
    expect(chartInstance.setOption).toHaveBeenLastCalledWith({ a: 2 }, { notMerge: true });

    initMock.mockClear();
    rerender(<EChart option={{ a: 2 }} theme="light" />);
    expect(initMock).toHaveBeenCalledTimes(1);
    expect((initMock.mock.calls[0] as unknown[])[1]).toBe("light");
  });
});

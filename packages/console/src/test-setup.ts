import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

// 块6 T2（A10）：全局逐用例复位——63 个测试文件已各自清理，此处是公共兜底，
// 覆盖泄漏spy/mock/全局 stub/假定时器/未卸载组件的全部残留面（探针：
// src/test-isolation.probe.test.ts）。各文件自清理与本兜底幂等共存。
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

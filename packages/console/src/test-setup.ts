// Q12 T2（A11，vitest 5）：jest-dom 5.x 兼容形态——/vitest 入口的模块级
// expect.extend 在 vitest 5 每 expect 实例语义下不粘着（实测 Invalid Chai
// property），改官方推荐 /matchers + 显式 extend。
import { expect } from "vitest";
import * as jestDomMatchers from "@testing-library/jest-dom/matchers";

expect.extend(jestDomMatchers);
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

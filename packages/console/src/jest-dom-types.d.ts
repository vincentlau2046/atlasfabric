// Q12 T2（A11，vitest 5）：jest-dom 匹配器类型增强——vitest 5 的 Assertion
// 改双参 <R, T>（jest-dom 内建声明仍单参，接口不合并）。本 d.ts 按正确元数
// 声明合并；运行时走 test-setup.ts 的 /matchers + 显式 extend。
import type { TestingLibraryMatchers } from "@testing-library/jest-dom/matchers";

declare module "vitest" {
  interface Assertion<R = void, T = unknown>
    extends TestingLibraryMatchers<any, T> {}
  interface AsymmetricMatchersContaining
    extends TestingLibraryMatchers<any, any> {}
}

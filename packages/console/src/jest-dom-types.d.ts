// Q12 T2（A11，vitest 5）：jest-dom 匹配器类型增强——vitest 5 的 Assertion
// 改双参 <R, T>（jest-dom 内建声明仍单参，接口不合并）。本 d.ts 按正确元数
// 声明合并；运行时走 test-setup.ts 的 /matchers + 显式 extend。
/* eslint-disable
     @typescript-eslint/no-empty-object-type,
     @typescript-eslint/no-explicit-any,
     @typescript-eslint/no-unused-vars
   -- 声明合并空接口是模块增强的唯一机制（不得加成员，加了反而污染库类型）；
      any=jest-dom 泛型缺省形状；R 双参保名方能与库声明合并，本体不消费。 */
import type { TestingLibraryMatchers } from "@testing-library/jest-dom/matchers";

declare module "vitest" {
  interface Assertion<R = void, T = unknown>
    extends TestingLibraryMatchers<any, T> {}
  interface AsymmetricMatchersContaining
    extends TestingLibraryMatchers<any, any> {}
}

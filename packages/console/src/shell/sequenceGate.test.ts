// W1 · T-21：序号闸单测（phase-4 页面状态契约——只有当前序号可更新，含错误与 finally）。
import { describe, expect, it } from "vitest";
import { createSequenceGate } from "./sequenceGate";

describe("sequenceGate 迟到响应闸", () => {
  it("新读取使旧序号失效（成功路径闸检）", () => {
    const gate = createSequenceGate();
    const a = gate.next();
    expect(gate.isCurrent(a)).toBe(true);
    const b = gate.next();
    expect(gate.isCurrent(a)).toBe(false);   // 迟到响应不可写页面
    expect(gate.isCurrent(b)).toBe(true);
  });

  it("错误路径同样闸检（旧请求的错误不得覆盖新数据）", () => {
    const gate = createSequenceGate();
    const a = gate.next();
    gate.next();
    // 模拟旧请求 catch 分支：isCurrent 为 false → 不更新错误态
    expect(gate.isCurrent(a)).toBe(false);
  });

  it("finally 清理分支同样闸检（旧请求不得清新请求的进行中标记）", () => {
    const gate = createSequenceGate();
    const a = gate.next();
    gate.next();
    expect(gate.isCurrent(a)).toBe(false);   // finally 里先闸检再清理
  });
});

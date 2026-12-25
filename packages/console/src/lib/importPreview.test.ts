// S2 RED（FR-25/AC-25 前端纯函数面）：导入向导选择模型——组×允许动作表、
// 默认动作、行状态→selections 载荷构造（added 取消勾选=从 selections 移除
// ——整体层澄清③钉死语义）。组件行为另见 ProfileImportCard.test.tsx。
import { describe, expect, it } from "vitest";
import {
  allowedActions,
  buildSelections,
  defaultAction,
  type ImportGroup,
  type RowState,
} from "./importPreview";

describe("allowedActions（组×允许动作小表，S2-P2）", () => {
  const cases: [ImportGroup, string[]][] = [
    ["added", ["none", "add", "rename"]],
    ["identical", ["none"]],
    ["conflict", ["keep", "rename", "replace"]],
    ["blocked", ["keep", "rename"]],
    ["local_only", ["none"]],
  ];
  it.each(cases)("组 %s 允许 %j", (group, acts) => {
    expect(allowedActions(group)).toEqual(acts);
  });
});

describe("defaultAction（行默认=保留本机/不导入）", () => {
  it("added 默认不导入（S2-P2：默认不勾选——空选择零变更）", () => {
    expect(defaultAction("added")).toBe("none");
  });
  it("conflict/blocked 默认 keep（默认保留本机配置）", () => {
    expect(defaultAction("conflict")).toBe("keep");
    expect(defaultAction("blocked")).toBe("keep");
  });
});

describe("buildSelections（行状态→请求载荷）", () => {
  it("none 行不进 selections（added 取消勾选=移除——澄清③）", () => {
    const rows: Record<string, RowState> = {
      "synth-a": { action: "none", renameTo: "" },
      "synth-b": { action: "add", renameTo: "" },
    };
    expect(buildSelections(rows)).toEqual([{ id: "synth-b", action: "add" }]);
  });

  it("rename 携带 rename_to；replace/keep 原样", () => {
    const rows: Record<string, RowState> = {
      "synth-a": { action: "rename", renameTo: "synth-a2" },
      "conflict-b": { action: "replace", renameTo: "" },
      "conflict-c": { action: "keep", renameTo: "" },
    };
    expect(buildSelections(rows)).toEqual([
      { id: "synth-a", action: "rename", rename_to: "synth-a2" },
      { id: "conflict-b", action: "replace" },
      { id: "conflict-c", action: "keep" },
    ]);
  });
});

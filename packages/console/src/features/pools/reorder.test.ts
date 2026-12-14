// 0.1.30 MP03（D3/D12）：共享排序单写口单测——四入口同函数；未变化不重编；
// 稀疏优先级保持；边界（首上移/尾下移/越界位/未知 id）原样返回。
import { describe, expect, it } from "vitest";
import { displayOrder, moveCandidate, moveIfChanged, prioritiesContiguous, renumber } from "./reorder";
import type { PoolCandidate } from "../../api/pools";

function c(id: string, priority: number, model: string): PoolCandidate {
  return { id, priority, kind: "cloud", provider: "p", model_id: model };
}

const SPARSE = [c("a", 2, "m1"), c("b", 5, "m2"), c("c", 9, "m3")]; // 历史稀疏优先级

describe("MP03 共享排序单写口", () => {
  it("displayOrder 按 priority 升序稳定排列", () => {
    expect(displayOrder(SPARSE).map((x) => x.id)).toEqual(["a", "b", "c"]);
  });

  it("up/down：相邻互换并重编 1..n", () => {
    const r = moveCandidate(SPARSE, { kind: "down", id: "a" });
    expect(r.map((x) => [x.id, x.priority])).toEqual([["b", 1], ["a", 2], ["c", 3]]);
    const r2 = moveCandidate(SPARSE, { kind: "up", id: "c" });
    expect(r2.map((x) => x.id)).toEqual(["a", "c", "b"]);
  });

  it("top/bottom：置首与置尾", () => {
    expect(moveCandidate(SPARSE, { kind: "top", id: "c" }).map((x) => x.id))
      .toEqual(["c", "a", "b"]);
    expect(moveCandidate(SPARSE, { kind: "bottom", id: "a" }).map((x) => x.id))
      .toEqual(["b", "c", "a"]);
  });

  it("to 指定位置（1 起）+ 越界钳制", () => {
    expect(moveCandidate(SPARSE, { kind: "to", id: "c", position: 1 }).map((x) => x.id))
      .toEqual(["c", "a", "b"]);
    expect(moveCandidate(SPARSE, { kind: "to", id: "a", position: 99 }).map((x) => x.id))
      .toEqual(["b", "c", "a"]); // 钳到末位
    expect(moveCandidate(SPARSE, { kind: "to", id: "a", position: -3 }).map((x) => x.priority))
      .toEqual([2, 5, 9]); // 钳到首位=无实际变化 → D12 不重编
  });

  it("D12：无实际变化不重编——稀疏优先级原样保留", () => {
    const r = moveCandidate(SPARSE, { kind: "up", id: "a" }); // 已在首
    expect(r.map((x) => x.priority)).toEqual([2, 5, 9]); // 原稀疏值不动
    const same = moveCandidate(SPARSE, { kind: "to", id: "b", position: 2 });
    expect(same.map((x) => x.priority)).toEqual([2, 5, 9]);
  });

  it("D12：重编仅在顺序变化时发生，且未动元素相对序保持", () => {
    const r = moveCandidate(SPARSE, { kind: "bottom", id: "a" });
    expect(r.map((x) => [x.id, x.priority])).toEqual([["b", 1], ["c", 2], ["a", 3]]);
  });

  it("边界：未知 id 与单元素池原样返回", () => {
    expect(moveCandidate(SPARSE, { kind: "up", id: "zz" }).map((x) => x.id))
      .toEqual(["a", "b", "c"]);
    const one = [c("a", 3, "m1")];
    expect(moveCandidate(one, { kind: "down", id: "a" }).map((x) => x.priority)).toEqual([3]);
  });

  it("moveIfChanged：无变化 null（调用方免 PUT——D8/D12），有变化给新数组", () => {
    expect(moveIfChanged(SPARSE, { kind: "up", id: "a" })).toBeNull();
    const r = moveIfChanged(SPARSE, { kind: "down", id: "a" });
    expect(r?.map((x) => x.id)).toEqual(["b", "a", "c"]);
  });

  it("renumber/prioritiesContiguous：保存前契约", () => {
    const ordered = displayOrder(SPARSE);
    expect(prioritiesContiguous(ordered)).toBe(false); // 稀疏
    expect(prioritiesContiguous(renumber(ordered))).toBe(true);
  });

  it("拖拽/触摸同归一：to 位移动与鼠标/键盘结果一致（同一函数断言）", () => {
    const viaTo = moveCandidate(SPARSE, { kind: "to", id: "b", position: 3 });
    const viaDown = moveCandidate(moveCandidate(SPARSE, { kind: "down", id: "b" }), { kind: "down", id: "b" });
    expect(viaTo.map((x) => x.id)).toEqual(viaDown.map((x) => x.id));
  });
});

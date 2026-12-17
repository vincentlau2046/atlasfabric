// Q09 T1（0.1.44 工单 39cc）：六态纯状态机 + 域→生效时点映射钉。
import { describe, expect, it } from "vitest";
import { DOMAIN_EFFECT, effectLabel, resolveConfigState, STATE_LABEL } from "./configEffectState";

describe("DOMAIN_EFFECT（matrix 锚定）", () => {
  it("health=需重启 / engines、packs=声明≠运行值 / profiles、bindings、keys、cloud=热生效", () => {
    expect(DOMAIN_EFFECT.health).toBe("restart");
    expect(DOMAIN_EFFECT.engines).toBe("redeploy");
    expect(DOMAIN_EFFECT.packs).toBe("redeploy");
    for (const d of ["profiles", "bindings", "keys", "security", "cloud"]) {
      expect(DOMAIN_EFFECT[d]).toBe("hot");
    }
    expect(effectLabel("health")).toBe("需重启网关进程");
    expect(effectLabel("engines")).toBe("声明≠运行值（需重新部署）");
    expect(effectLabel("profiles")).toBe("热生效");
  });
});

describe("resolveConfigState 六态", () => {
  it("失败/回滚优先（最近动作结果最 actionable）", () => {
    expect(resolveConfigState({ localDirty: true, remoteChanged: true, commitError: "x" })).toBe("failed");
    expect(resolveConfigState({ localDirty: true, remoteChanged: true, rolledBack: true })).toBe("rolled-back");
    expect(STATE_LABEL.failed).toBe("失败");
    expect(STATE_LABEL["rolled-back"]).toBe("已回滚");
  });

  it("冲突 = 远端推进 ∧ 草稿在场；裸草稿 = 未保存", () => {
    expect(resolveConfigState({ localDirty: true, remoteChanged: true })).toBe("conflict");
    expect(resolveConfigState({ localDirty: true, remoteChanged: false })).toBe("dirty");
    expect(resolveConfigState({ localDirty: false, remoteChanged: true })).toBe("applied");
  });

  it("提交成功按涉及域分流：全热生效=已生效；含需重启/重部署域=待生效", () => {
    expect(resolveConfigState({ localDirty: false, remoteChanged: false, committedDomains: ["profiles", "keys"] })).toBe("applied");
    expect(resolveConfigState({ localDirty: false, remoteChanged: false, committedDomains: ["profiles", "health"] })).toBe("pending");
    expect(resolveConfigState({ localDirty: false, remoteChanged: false, committedDomains: ["engines"] })).toBe("pending");
  });

  it("六态标签齐备（plan T1 命名）", () => {
    expect(STATE_LABEL.dirty).toBe("未保存");
    expect(STATE_LABEL.conflict).toBe("冲突（远端已推进）");
    expect(STATE_LABEL.pending).toBe("待生效（需重启/重部署）");
    expect(STATE_LABEL.applied).toBe("已生效");
  });
});

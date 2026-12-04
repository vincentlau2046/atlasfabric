/** 路由页纯逻辑测试（P2 槽位11 段2；语义钉死 legacy model-pools.js 对应函数）：
 * 链路五态、状态灯五态、协议灯三态、光带三态、降级判定（first_only 守卫）、
 * 池页 Tab 默认决胜、未配置卡预填启发式、目录值 → 候选对象、时间轴几何。 */
import { describe, expect, it } from "vitest";
import type { components } from "../../api/schema";
import {
  beamClass,
  candDotClass,
  candFromCatalogValue,
  candProtocols,
  candidateTarget,
  cardDefault,
  fmtRemaining,
  isDegraded,
  lampForProtocol,
  linkState,
  newPoolSkeleton,
  poolDefaultSel,
  roleDesc,
  timelineLeft,
  FLOW_WINDOW_S,
  BEAM_FRESH_S,
} from "./poolLogic";

type ModelPoolDef = components["schemas"]["ModelPoolView"];
type PoolRuntimeCandidate = components["schemas"]["PoolRuntimeCandidate"];

function def(partial: Partial<ModelPoolDef>): ModelPoolDef {
  return {
    enabled: true, strategy: "priority_failover", allowed_locations: ["local"],
    accept_declared: false, allow_cross_location: false, max_attempts: 2,
    deadline_ms: 60000, issues: [], candidates: [], ...partial,
  };
}

function rt(partial: Partial<PoolRuntimeCandidate>): PoolRuntimeCandidate {
  return {
    id: "c1", kind: "local", target: "m1", fingerprint: "f", active: true,
    vision: false, cooling: null, last_attempt: null, ...partial,
  };
}

describe("linkState（链路五态，FLOW_WINDOW_S=60）", () => {
  it("无 def → unconfigured；def.issues 非空 → fail", () => {
    expect(linkState(undefined, undefined)).toEqual({ cls: "unconfigured", label: "未配置" });
    expect(linkState(def({ issues: ["悬空"] }), undefined)).toEqual({ cls: "fail", label: "故障" });
  });

  it("近窗 ok 交换 → flowing（优先于 cooling）；冷却无流动 → cooldown", () => {
    const cooling = rt({ cooling: { remaining_s: 10, reason: null, probing: false } });
    expect(linkState(def({ candidates: [{ id: "c1", priority: 1, kind: "local", target: "m1", features: [], evidence: {} }] }),
      { candidates: [{ ...cooling, last_attempt: { ok: true, status: 200, age_s: 5 } }] }))
      .toEqual({ cls: "flowing", label: "调用中" });
    expect(linkState(def({ candidates: [{ id: "c1", priority: 1, kind: "local", target: "m1", features: [], evidence: {} }] }),
      { candidates: [cooling] })).toEqual({ cls: "cooldown", label: "冷却中" });
  });

  it("近窗失败且无成功 → fail；窗口边界 age_s=60 不算流动；可路由静默 → idle", () => {
    const cands = { candidates: [rt({ last_attempt: { ok: false, status: 500, age_s: 10 } })] };
    expect(linkState(def({ candidates: [{ id: "c1", priority: 1, kind: "local", target: "m1", features: [], evidence: {} }] }), cands))
      .toEqual({ cls: "fail", label: "故障" });
    const edge = { candidates: [rt({ last_attempt: { ok: true, status: 200, age_s: FLOW_WINDOW_S } })] };
    expect(linkState(def({ candidates: [{ id: "c1", priority: 1, kind: "local", target: "m1", features: [], evidence: {} }] }), edge))
      .toEqual({ cls: "idle", label: "空闲" });
    expect(linkState(def({ candidates: [{ id: "c1", priority: 1, kind: "local", target: "m1", features: [], evidence: {} }] }), undefined))
      .toEqual({ cls: "idle", label: "空闲" });
  });
});

describe("candDotClass（状态灯五态：probe>cool>flow>ok>off）", () => {
  it("无 runtime → off；冷却 → cool；半开探测 → probe", () => {
    expect(candDotClass(undefined)).toBe("mp-dot-off");
    expect(candDotClass(rt({ cooling: { remaining_s: 5, reason: null, probing: false } }))).toBe("mp-dot-cool");
    expect(candDotClass(rt({ cooling: { remaining_s: 5, reason: null, probing: true } }))).toBe("mp-dot-probe");
  });

  it("新鲜 ok 交换 → flow（BEAM_FRESH_S=30 窗）；否则 active→ok / 未启动→off", () => {
    expect(candDotClass(rt({ last_attempt: { ok: true, status: 200, age_s: BEAM_FRESH_S - 1 } }))).toBe("mp-dot-flow");
    expect(candDotClass(rt({ last_attempt: { ok: true, status: 200, age_s: BEAM_FRESH_S } }))).toBe("mp-dot-ok");
    expect(candDotClass(rt({}))).toBe("mp-dot-ok");
    expect(candDotClass(rt({ active: false }))).toBe("mp-dot-off");
  });
});

describe("lampForProtocol（协议灯三态）", () => {
  const d = def({ candidates: [
    { id: "first", priority: 1, kind: "local", target: "a", features: [], evidence: {} },
    { id: "second", priority: 2, kind: "local", target: "b", features: [], evidence: {} },
  ] });

  it("chosen=首选 → ok；回退中 → warn；无 chosen → err", () => {
    expect(lampForProtocol(d, { chosen: "first", error: null, decisions: [] })).toBe("mp-lamp-ok");
    expect(lampForProtocol(d, { chosen: "second", error: null, decisions: [] })).toBe("mp-lamp-warn");
    expect(lampForProtocol(d, { chosen: null, error: "pool_disabled", decisions: [] })).toBe("mp-lamp-err");
    expect(lampForProtocol(d, undefined)).toBe("mp-lamp-err");
  });
});

describe("beamClass（光带三态：不可路由优先于新鲜交换）", () => {
  const stOk = { protocols: { openai: { chosen: "c1", error: null, decisions: [] },
                              anthropic: { chosen: null, error: null, decisions: [] } },
                 enabled: true, issues: [] };
  const stDark = { protocols: { openai: { chosen: null, error: "no_ready_target", decisions: [] },
                                anthropic: { chosen: null, error: null, decisions: [] } },
                   enabled: true, issues: [] };

  it("全协议无 chosen → dark（即使 30s 内有交换）", () => {
    const rtP = { candidates: [rt({ last_attempt: { ok: true, status: 200, age_s: 1 } })] };
    expect(beamClass(stDark, rtP)).toBe("mp-beam-dark");
    expect(beamClass(undefined, rtP)).toBe("mp-beam-dark");
  });

  it("有 chosen + 新鲜交换 → flow；有 chosen 无交换 → idle", () => {
    const rtP = { candidates: [rt({ last_attempt: { ok: true, status: 200, age_s: BEAM_FRESH_S - 1 } })] };
    expect(beamClass(stOk, rtP)).toBe("mp-beam-flow");
    expect(beamClass(stOk, { candidates: [rt({})] })).toBe("mp-beam-idle");
  });
});

describe("isDegraded（首候选冷却 && 任一协议有 chosen；first_only 恒 false）", () => {
  const cands = [{ id: "c1", priority: 1, kind: "local" as const, target: "a", features: [], evidence: {} }];
  const stChosen = { protocols: { openai: { chosen: "c2", error: null, decisions: [] },
                                  anthropic: { chosen: null, error: null, decisions: [] } },
                     enabled: true, issues: [] };
  const stNone = { protocols: { openai: { chosen: null, error: null, decisions: [] },
                                anthropic: { chosen: null, error: null, decisions: [] } },
                   enabled: true, issues: [] };

  it("首候选冷却 + 有 chosen → true；无 chosen → false；无冷却 → false", () => {
    const rtP = { candidates: [rt({ cooling: { remaining_s: 8, reason: null, probing: false } })] };
    expect(isDegraded(def({ candidates: cands }), stChosen, rtP)).toBe(true);
    expect(isDegraded(def({ candidates: cands }), stNone, rtP)).toBe(false);
    expect(isDegraded(def({ candidates: cands }), stChosen, { candidates: [rt({})] })).toBe(false);
  });

  it("first_only 策略恒 false（半开 chosen=首选 时不得误报降级）", () => {
    const rtP = { candidates: [rt({ cooling: { remaining_s: 8, reason: null, probing: false } })] };
    expect(isDegraded(def({ candidates: cands, strategy: "first_only" }), stChosen, rtP)).toBe(false);
  });
});

describe("poolDefaultSel / roleDesc / newPoolSkeleton", () => {
  it("默认决胜：首个启用且有候选 → 首个存在 → 首角色位", () => {
    const cand = { id: "c", priority: 1, kind: "local" as const, target: "m", features: [], evidence: {} };
    const pools = { flash: def({ enabled: false }), max: def({ candidates: [cand] }), lite: def({ candidates: [cand] }) };
    expect(poolDefaultSel(pools, ["flash", "max", "lite", "classifier"])).toBe("max");
    // 全部无候选/停用 → 首个存在池（legacy 同款：第二循环只看存在性）
    expect(poolDefaultSel({ flash: def({ enabled: false, candidates: [] }) },
      ["flash", "max", "lite", "classifier"])).toBe("flash");
    expect(poolDefaultSel({}, ["flash", "max", "lite", "classifier"])).toBe("flash");
    expect(poolDefaultSel({}, [])).toBeNull();
  });

  it("roleDesc 四角色表；额外池 null；骨架字段齐全", () => {
    expect(roleDesc("flash")).toBe("快速响应 — 日常对话与轻任务");
    expect(roleDesc("classifier")).toBe("分类判别 — 路由/打标/判别");
    expect(roleDesc("custom")).toBeNull();
    expect(newPoolSkeleton()).toEqual({
      enabled: true, strategy: "priority_failover", allowed_locations: ["local", "cloud"],
      accept_declared: true, allow_cross_location: false, max_attempts: 2, deadline_ms: 60000,
      candidates: [],
    });
  });
});

describe("cardDefault（未配置卡预填启发式：active 优先）", () => {
  const cat = {
    local: [
      { name: "small", active: false, engine: "vllm", protocols: ["openai" as const], vision: false, context_window: 8192 },
      { name: "big-vl", active: false, engine: "ninfer", protocols: ["openai" as const], vision: true, context_window: 262144 },
      { name: "live", active: true, engine: "vllm", protocols: ["openai" as const], vision: false, context_window: 32768 },
    ],
    cloud: [{ provider: "p", model_id: "c1", protocols: ["openai" as const], vision: false, active: true }],
    localValues: [], cloudValues: ["cloud:p/c1"], index: {},
  };

  it("flash/lite = 活跃最小上下文；max = 活跃最大（不选平时不激活的独占 VL）", () => {
    expect(cardDefault("flash", cat)).toBe("local:live");
    expect(cardDefault("lite", cat)).toBe("local:live");
    expect(cardDefault("max", cat)).toBe("local:live");
  });

  it("classifier = 首个活跃；无活跃 local → cloud 兜底；额外池 null", () => {
    expect(cardDefault("classifier", cat)).toBe("local:live");
    const empty = { ...cat, local: [] };
    expect(cardDefault("flash", empty)).toBe("cloud:p/c1");
    expect(cardDefault("custom", cat)).toBeNull();
  });
});

describe("candFromCatalogValue / candidateTarget / candProtocols", () => {
  const catalog = {
    local: [{ name: "m1", active: true, engine: "vllm", protocols: ["openai", "anthropic"] as ("openai" | "anthropic")[], vision: false }],
    cloud: [{ provider: "prov", model_id: "m2", protocols: ["openai"] as ("openai" | "anthropic")[], vision: false, active: true }],
    localValues: ["local:m1"], cloudValues: ["cloud:prov/m2"], index: {},
  };
  (catalog.index as Record<string, unknown>)["local:m1"] = catalog.local[0];
  (catalog.index as Record<string, unknown>)["cloud:prov/m2"] = catalog.cloud[0];

  it("local:/cloud: 值展开；协议来自目录；目录缺失保守只声明 openai", () => {
    const lc = candFromCatalogValue("local:m1", "a-1", catalog);
    expect(lc).toEqual({ id: "a-1", kind: "local", model_name: "m1", declared_protocols: ["openai", "anthropic"] });
    const cc = candFromCatalogValue("cloud:prov/m2", "a-2", catalog);
    expect(cc).toEqual({ id: "a-2", kind: "cloud", provider: "prov", model_id: "m2", declared_protocols: ["openai"] });
    const bare = candFromCatalogValue("local:x", "a-3", catalog);
    expect(bare.declared_protocols).toEqual(["openai"]);
  });

  it("candidateTarget：视图 target 优先；raw 按 kind 展开", () => {
    expect(candidateTarget({ id: "x", priority: 1, kind: "local", target: "t", features: [], evidence: {} })).toBe("t");
    expect(candidateTarget({ id: "x", kind: "local", model_name: "mn", declared_protocols: [] })).toBe("mn");
    expect(candidateTarget({ id: "x", kind: "cloud", provider: "p", model_id: "m", declared_protocols: [] })).toBe("p/m");
    expect(candidateTarget(undefined)).toBe("");
  });

  it("candProtocols：declared 优先，回退 evidence 键", () => {
    expect(candProtocols({ id: "x", priority: 1, kind: "local", target: "t", features: [], evidence: {} })).toEqual([]);
    expect(candProtocols({ id: "x", priority: 1, kind: "local", target: "t", features: [], evidence: { openai: "observed" } })).toEqual(["openai"]);
  });
});

describe("fmtRemaining / timelineLeft", () => {
  it("秒 → m:ss；null/NaN → 空串", () => {
    expect(fmtRemaining(65)).toBe("1:05");
    expect(fmtRemaining(0)).toBe("0:00");
    expect(fmtRemaining(null)).toBe("");
    expect(fmtRemaining(NaN)).toBe("");
  });

  it("时间轴 left% = (1-age/1800)·100 夹紧 [0,100]", () => {
    expect(timelineLeft(0)).toBe(100);
    expect(timelineLeft(450)).toBe(75);
    expect(timelineLeft(1800)).toBe(0);
    expect(timelineLeft(99999)).toBe(0);
    expect(timelineLeft(NaN)).toBe(0);
  });
});

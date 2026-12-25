// S1（FR-24/AC-24/24a）profileExport 纯函数核行为钉——v1.1 §1/§3/§4 矩阵。
import { describe, expect, it } from "vitest";
import {
  buildProfileExport, validateProfileExportFile, utf8ByteLength, PROFILE_EXPORT_LIMITS,
} from "./profileExport";
import type { ProfileSpec } from "../api/af/upstreams";

const META = { sourceVersion: "0.1.64", exportedAt: "2026-12-25T00:00:00Z" };
const spec = (over: Partial<ProfileSpec> & { default_route?: boolean } = {}): ProfileSpec => ({
  kind: "engine", models: ["m1"], credential_ref: null, ingress: { openai: true, anthropic: false },
  enabled: true, source: "user", note: "", ...over,
});
const source: Record<string, ProfileSpec> = {
  "p-a": spec({ models: ["m1", "m2"], credential_ref: "SECRET-MARKER-cred",
    note: "NOTE-MARKER", default_route: true }),
  "p-b": spec({ kind: "cloud", models: ["m3"] }),
};

describe("buildProfileExport 组装器", () => {
  it("白名单三字段：导出不含 credential_ref/note/default_route 等排除域标记（逐键）", () => {
    const r = buildProfileExport(source, ["p-a"], META);
    const text = JSON.stringify(r.file!.profiles);   // 只查条目区（顶层 source_version 是合法键）
    expect(r.file).not.toBeNull();
    for (const marker of ["SECRET-MARKER-cred", "NOTE-MARKER", "default_route",
      "credential_ref", "ingress", "enabled", '"source"']) {
      expect(text).not.toContain(marker);
    }
    expect(r.file!.profiles[0]).toEqual({ id: "p-a", kind: "engine", models: ["m1", "m2"] });
  });

  it("ID 码元字典序排序；models 保源顺序", () => {
    const r = buildProfileExport({ "z-1": spec(), "A-2": spec(), "m-3": spec() }, ["z-1", "A-2", "m-3"], META);
    expect(r.file!.profiles.map((p) => p.id)).toEqual(["A-2", "m-3", "z-1"]);  // 码元序：大写在前
  });

  it("kind 不支持 → 跳过+排除清单展示（组装器不静默丢不报错）", () => {
    const src = { ok: spec(), weird: spec({ kind: "future-kind" as ProfileSpec["kind"] }) };
    const r = buildProfileExport(src, ["ok", "weird"], META);
    expect(r.file!.profiles.map((p) => p.id)).toEqual(["ok"]);
    expect(r.excluded).toEqual([{ id: "weird", kind: "future-kind",
      reason: "kind 不在支持范围（仅 cloud|engine）" }]);
  });

  it("未勾选/勾选全被排除 → 拒绝空包（error 明示，file=null）", () => {
    expect(buildProfileExport(source, [], META).error).toContain("空");
    const r = buildProfileExport({ weird: spec({ kind: "future-kind" as ProfileSpec["kind"] }) },
      ["weird"], META);
    expect(r.error).toContain("空");
    expect(r.file).toBeNull();
  });

  it("条目数上限：500 恰好通过 / 501 整体拒绝", () => {
    const many: Record<string, ProfileSpec> = {};
    for (let i = 0; i < PROFILE_EXPORT_LIMITS.maxEntries; i++) {
      many[`p${String(i).padStart(3, "0")}`] = spec({ models: [`m${i}`] });
    }
    const ids = Object.keys(many);
    expect(buildProfileExport(many, ids, META).file).not.toBeNull();        // 500 恰好
    many.p501 = spec({ models: ["mx"] });
    expect(buildProfileExport(many, [...ids, "p501"], META).error).toContain("超上限");
  });

  it("UTF-8 原始字节限长（TextEncoder）：恰好 1MiB 通过 / +1 字节拒", () => {
    // 构造恰好字节：中文字符 3 字节/字（.length=1 会误判——钉死口径）
    const fill = (n: number) => "x".repeat(n);
    const base = buildProfileExport({ "p-a": spec({ models: [fill(1000)] }) }, ["p-a"], META);
    expect(base.file).not.toBeNull();
    const baseBytes = base.byteLength;
    const head = JSON.stringify({ ...base.file!, profiles: [] }).length;
    // 单模型填充到恰好 1MiB：模型名长度 = maxBytes - (baseBytes - 1000) 逐字节可调
    const target = PROFILE_EXPORT_LIMITS.maxBytes - (baseBytes - fill(1000).length);
    const exact = buildProfileExport({ "p-a": spec({ models: [fill(target)] }) }, ["p-a"], META);
    expect(exact.byteLength).toBe(PROFILE_EXPORT_LIMITS.maxBytes);          // 恰好通过
    expect(exact.file).not.toBeNull();
    const over = buildProfileExport({ "p-a": spec({ models: [fill(target + 1)] }) }, ["p-a"], META);
    expect(over.file).toBeNull();                                           // +1 字节拒
    expect(over.error).toContain("整体拒绝");
    void head;
  });

  it("纯函数无副作用：同一输入两次调用结果逐字一致（revision 不变取证①）", () => {
    const a = buildProfileExport(source, ["p-a", "p-b"], META);
    const b = buildProfileExport(source, ["p-a", "p-b"], META);
    expect(JSON.stringify(a.file)).toBe(JSON.stringify(b.file));
  });
});

describe("validateProfileExportFile 文件校验器（严格拒）", () => {
  const okFile = (over: Record<string, unknown> = {}, profiles?: unknown[]) => JSON.stringify({
    atlasfabric_profile_export: 1, schema_version: 1, source_version: "0.1.64",
    exported_at: "2026-12-25T00:00:00Z",
    profiles: profiles ?? [{ id: "p-a", kind: "engine", models: ["m1"] }],
    ...over,
  });

  it("合法文件通过；整代导出标记 atlasfabric_export 拒（互斥双向）", () => {
    expect(validateProfileExportFile(okFile()).ok).toBe(true);
    const r = validateProfileExportFile(okFile({ atlasfabric_profile_export: undefined,
      atlasfabric_export: 1 }).replace('"atlasfabric_profile_export": 1,', ""));
    expect(r.ok).toBe(false);
    expect((r as { error: string }).error).toContain("atlasfabric_profile_export");
  });

  it("顶层未知字段/条目内嵌额外字段（note/credential_ref）拒（P3-③）", () => {
    expect(validateProfileExportFile(okFile({ extra: 1 })).ok).toBe(false);
    const r = validateProfileExportFile(okFile({}, [
      { id: "p-a", kind: "engine", models: ["m1"], note: "NOTE-MARKER" }]));
    expect(r.ok).toBe(false);
    expect((r as { error: string }).error).toContain("未知字段");
  });

  it("重复 ID 与仅大小写不同 ID 均拒（P3-⑥：用例挂校验器）", () => {
    const dup = okFile({}, [{ id: "p-a", kind: "engine", models: ["m1"] },
      { id: "p-a", kind: "cloud", models: ["m2"] }]);
    expect(validateProfileExportFile(dup).ok).toBe(false);
    const folded = okFile({}, [{ id: "p-a", kind: "engine", models: ["m1"] },
      { id: "P-A", kind: "cloud", models: ["m2"] }]);
    expect(validateProfileExportFile(folded).ok).toBe(false);
  });

  it("id 非法（非法字符/超长）拒", () => {
    const bad = okFile({}, [{ id: "p!/a", kind: "engine", models: ["m1"] }]);
    expect(validateProfileExportFile(bad).ok).toBe(false);
    const long = okFile({}, [{ id: "a".repeat(129), kind: "engine", models: ["m1"] }]);
    expect(validateProfileExportFile(long).ok).toBe(false);
  });

  it("未知 kind 严格拒（校验器方向——区别于组装器跳过）", () => {
    const r = validateProfileExportFile(okFile({}, [{ id: "p-a", kind: "future-kind", models: ["m1"] }]));
    expect(r.ok).toBe(false);
    expect((r as { error: string }).error).toContain("kind");
  });

  it("models 非空字符串数组；同条目内重复模型拒；fabric- 保留前缀拒（P2-④）", () => {
    expect(validateProfileExportFile(okFile({}, [{ id: "p-a", kind: "engine", models: [] }])).ok).toBe(false);
    expect(validateProfileExportFile(okFile({}, [{ id: "p-a", kind: "engine", models: [""] }])).ok).toBe(false);
    const dupModel = validateProfileExportFile(okFile({}, [{ id: "p-a", kind: "engine", models: ["m1", "m1"] }]));
    expect(dupModel.ok).toBe(false);
    expect((dupModel as { error: string }).error).toContain("重复模型");
    // 跨 profile 同名模型合法（D4 口径——P2-④ 防误拒）
    const crossOk = okFile({}, [{ id: "p-a", kind: "engine", models: ["m1"] },
      { id: "p-b", kind: "engine", models: ["m1"] }]);
    expect(validateProfileExportFile(crossOk).ok).toBe(true);
    const reserved = validateProfileExportFile(okFile({}, [{ id: "p-a", kind: "engine", models: ["fabric-x"] }]));
    expect(reserved.ok).toBe(false);
    expect((reserved as { error: string }).error).toContain("保留前缀");
  });

  it("空条目集/未知 schema_version/损坏 JSON/超 500 条 全拒", () => {
    expect(validateProfileExportFile(okFile({}, [])).ok).toBe(false);
    expect(validateProfileExportFile(okFile({ schema_version: 2 })).ok).toBe(false);
    expect(validateProfileExportFile("{not json").ok).toBe(false);
    const many = Array.from({ length: 501 }, (_, i) => ({ id: `p${String(i).padStart(3, "0")}`, kind: "engine", models: ["m"] }));
    expect(validateProfileExportFile(okFile({}, many)).ok).toBe(false);
  });

  it("UTF-8 字节口径：含中文的 JSON 字节断言按 TextEncoder（口径钉）", () => {
    const text = JSON.stringify({ s: "模".repeat(10) });
    expect(utf8ByteLength(text)).toBe(new TextEncoder().encode(text).length);
    expect(utf8ByteLength("模")).toBe(3);   // 非 .length 的 1
  });
});

// S1（FR-24/AC-24/T-24）profile 导出纯函数核——方案 v1.1 §1/§3：
// 组装器（源数据 dict map → 白名单三字段/ID 码元排序/kind 跳过+排除清单/
// TextEncoder UTF-8 字节限检）+ 文件校验器（输入文件五顶层键/标记互斥/
// id 正则+重复+小写折叠/kind 严格拒/models 非空+fabric- 保留前缀/条目级
// 三键白名单/空集拒/UTF-8 限）。两函数均纯函数零副作用（AC-24 revision
// 不变取证之一）；不调 new Date()（meta 传入 exported_at——确定性测试）。
import type { ProfileSpec } from "../api/af/upstreams";

export const PROFILE_EXPORT_LIMITS = { maxBytes: 1_048_576, maxEntries: 500 } as const;
const PROFILE_EXPORT_MARKER = 1;   // atlasfabric_profile_export: 1（与 atlasfabric_export 互斥）
const TOP_LEVEL_KEYS = ["atlasfabric_profile_export", "schema_version", "source_version", "exported_at", "profiles"] as const;
const ENTRY_KEYS = ["id", "kind", "models"] as const;
const SUPPORTED_KINDS = ["cloud", "engine"] as const;
const ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;   // 等价 config.py:467 _SAFE_SEGMENT
const RESERVED_MODEL_PREFIX = "fabric-";              // config_handlers _fabric_namespace_conflicts fail-closed

export interface ProfileExportEntry { id: string; kind: string; models: string[] }
export interface ProfileExportFile {
  atlasfabric_profile_export: number;
  schema_version: number;
  source_version: string;
  exported_at: string;
  profiles: ProfileExportEntry[];
}

export interface BuildResult {
  file: ProfileExportFile | null;      // null=被拒（超限/有效集为空）
  excluded: { id: string; kind: string; reason: string }[];   // 排除清单（只列字段名/原因，不回显敏感值）
  byteLength: number;                  // TextEncoder UTF-8 原始字节
  error: string | null;                // 拒绝原因（超限/空集）
}

export function utf8ByteLength(text: string): number {
  return new TextEncoder().encode(text).length;   // P2-②：禁 .length（UTF-16 码元）
}

/** 组装器：源 dict map（GET /admin/profiles 的 profiles 键）→ 导出文件。
 *  kind 不支持 → 跳过+排除清单（不静默丢）；校验器方向才严格拒（§1 分写）。 */
export function buildProfileExport(
  profiles: Record<string, ProfileSpec>,
  selectedIds: readonly string[],
  meta: { sourceVersion: string; exportedAt: string },
): BuildResult {
  const excluded: BuildResult["excluded"] = [];
  const entries: ProfileExportEntry[] = [];
  for (const id of [...selectedIds].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))) {
    const spec = profiles[id];
    if (!spec) { excluded.push({ id, kind: "（缺失）", reason: "源配置无此条目" }); continue; }
    if (!(SUPPORTED_KINDS as readonly string[]).includes(spec.kind)) {
      excluded.push({ id, kind: spec.kind, reason: "kind 不在支持范围（仅 cloud|engine）" });
      continue;
    }
    const models = (spec.models ?? []).filter((m): m is string => typeof m === "string");
    entries.push({ id, kind: spec.kind, models });
  }
  if (entries.length === 0) {
    return { file: null, excluded, byteLength: 0,
      error: "有效条目集为空（未勾选或勾选项均被排除）——不产出空包。" };
  }
  const file: ProfileExportFile = {
    atlasfabric_profile_export: PROFILE_EXPORT_MARKER,
    schema_version: 1,
    source_version: meta.sourceVersion,
    exported_at: meta.exportedAt,
    profiles: entries,
  };
  if (entries.length > PROFILE_EXPORT_LIMITS.maxEntries) {
    return { file: null, excluded, byteLength: 0,
      error: `条目数 ${entries.length} 超上限 ${PROFILE_EXPORT_LIMITS.maxEntries}——整体拒绝，不截断。` };
  }
  const text = JSON.stringify(file, null, 2);
  const byteLength = utf8ByteLength(text);
  if (byteLength > PROFILE_EXPORT_LIMITS.maxBytes) {
    return { file: null, excluded, byteLength,
      error: `导出字节 ${byteLength} 超上限 ${PROFILE_EXPORT_LIMITS.maxBytes}（UTF-8 原始字节）——整体拒绝，不截断。` };
  }
  return { file, excluded, byteLength, error: null };
}

export type ValidateResult = { ok: true; file: ProfileExportFile } | { ok: false; error: string };

/** 文件校验器：对输入文件**严格拒绝**（与组装器跳过分写——P2-④）。 */
export function validateProfileExportFile(text: string): ValidateResult {
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { return { ok: false, error: "不是合法 JSON（损坏输入）。" }; }
  if (parsed == null || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, error: "顶层必须是 JSON 对象。" };
  }
  const obj = parsed as Record<string, unknown>;
  if (obj.atlasfabric_profile_export !== PROFILE_EXPORT_MARKER) {
    return { ok: false, error: "缺少 atlasfabric_profile_export 标记（这不是 profile 导出文件——整代导出不可用于本面）。" };
  }
  for (const key of Object.keys(obj)) {
    if (!(TOP_LEVEL_KEYS as readonly string[]).includes(key)) {
      return { ok: false, error: `未知顶层字段：${key}。` };
    }
  }
  if (obj.schema_version !== 1) return { ok: false, error: `未知 schema_version：${String(obj.schema_version)}。` };
  if (typeof obj.source_version !== "string") return { ok: false, error: "source_version 缺失或非字符串。" };
  if (typeof obj.exported_at !== "string") return { ok: false, error: "exported_at 缺失或非字符串。" };
  if (!Array.isArray(obj.profiles)) return { ok: false, error: "profiles 缺失或非数组。" };
  const profiles = obj.profiles as unknown[];
  if (profiles.length === 0) return { ok: false, error: "空条目集（profiles: []）——拒绝空包。" };
  if (profiles.length > PROFILE_EXPORT_LIMITS.maxEntries) {
    return { ok: false, error: `条目数 ${profiles.length} 超上限 ${PROFILE_EXPORT_LIMITS.maxEntries}。` };
  }
  const seenExact = new Set<string>();
  const seenFolded = new Set<string>();
  for (const raw of profiles) {
    if (raw == null || typeof raw !== "object" || Array.isArray(raw)) {
      return { ok: false, error: "条目必须是对象。" };
    }
    const entry = raw as Record<string, unknown>;
    for (const key of Object.keys(entry)) {
      if (!(ENTRY_KEYS as readonly string[]).includes(key)) {
        return { ok: false, error: `条目含未知字段：${key}（只许 id/kind/models）。` };
      }
    }
    const id = entry.id;
    if (typeof id !== "string" || !ID_RE.test(id)) {
      return { ok: false, error: `条目 id 非法：${typeof id === "string" ? id : String(id)}。` };
    }
    if (seenExact.has(id) || seenFolded.has(id.toLowerCase())) {
      return { ok: false, error: `重复条目 id：${id}（含仅大小写不同）。` };
    }
    seenExact.add(id);
    seenFolded.add(id.toLowerCase());
    const kind = entry.kind;
    if (typeof kind !== "string" || !(SUPPORTED_KINDS as readonly string[]).includes(kind)) {
      return { ok: false, error: `条目 ${id} 的 kind 不在支持范围（仅 cloud|engine）。` };
    }
    const models = entry.models;
    if (!Array.isArray(models) || models.length === 0
        || !models.every((m) => typeof m === "string" && m !== "")) {
      return { ok: false, error: `条目 ${id} 的 models 须为非空字符串数组。` };
    }
    const seenModels = new Set<string>();
    for (const m of models) {
      if (m.startsWith(RESERVED_MODEL_PREFIX)) {
        return { ok: false, error: `条目 ${id} 的模型 ${m} 占用保留前缀 ${RESERVED_MODEL_PREFIX}（fail-closed）。` };
      }
      if (seenModels.has(m)) {
        return { ok: false, error: `条目 ${id} 的 models 数组内重复模型：${m}。` };
      }
      seenModels.add(m);
    }
  }
  return { ok: true, file: parsed as unknown as ProfileExportFile };
}

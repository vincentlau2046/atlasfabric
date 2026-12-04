/** /admin/packs/* 类型化客户端（P2 槽位3；契约源 = InferFabric api-spec/openapi.yaml）。
 *
 * 契约要点（pack_handlers.py 对齐）：POST 契约体 snake_case + confirmed:true；
 * 错误形态 = issue #49 自解释载荷——error 机器短语必出，message 是人话
 * （422 时优先展示），kind/reason/action/affected_pools/decision 按端点出现。
 * 写操作失败一律不自动重试（消费方职责，本模块不重试）。 */
import { apiFetch, ApiError } from "./client";
import type { components } from "./schema";

export type PacksCatalogEntry = components["schemas"]["PacksCatalogEntry"];
export type PacksCatalogResponse = components["schemas"]["PacksCatalogResponse"];
export type PackStatusRecord = components["schemas"]["PackStatusRecord"];
export type PacksStatusResponse = components["schemas"]["PacksStatusResponse"];
export type PacksPolicy = components["schemas"]["PacksPolicy"];
export type PacksAcceptedResponse = components["schemas"]["PacksAcceptedResponse"];
export type UninstallPreviewResponse = components["schemas"]["UninstallPreviewResponse"];
export type PacksUninstallResponse = components["schemas"]["PacksUninstallResponse"];
export type AffectedPool = components["schemas"]["AffectedPool"];
export type PacksCapability = NonNullable<PacksCustomRequest["capability"]>;

interface PacksCustomRequest {
  name: string;
  url: string;
  capability: "llm" | "vl" | "embedding";
  sha256?: string;
}

export async function fetchPacksCatalog(): Promise<PacksCatalogResponse> {
  const { data } = await apiFetch<PacksCatalogResponse>("/admin/packs/catalog");
  return data;
}

export async function fetchPacksStatus(): Promise<PacksStatusResponse> {
  const { data } = await apiFetch<PacksStatusResponse>("/admin/packs/status");
  return data;
}

export async function fetchPacksPolicy(): Promise<PacksPolicy> {
  const { data } = await apiFetch<PacksPolicy>("/admin/packs/policy");
  return data;
}

export interface PacksPolicyInput {
  maxModelParametersB: number;
  systemReservedMemoryMb: number;
}

export function savePacksPolicy(input: PacksPolicyInput): Promise<PacksPolicy> {
  return apiFetch<PacksPolicy>("/admin/packs/policy", {
    method: "POST",
    json: {
      max_model_parameters_b: input.maxModelParametersB,
      system_reserved_memory_mb: input.systemReservedMemoryMb,
    },
  }).then(({ data }) => data);
}

export function installPack(packId: string): Promise<PacksAcceptedResponse> {
  return apiFetch<PacksAcceptedResponse>("/admin/packs/install", {
    method: "POST",
    json: { pack_id: packId },
  }).then(({ data }) => data);
}

export interface PacksCustomInput {
  name: string;
  url: string;
  capability: PacksCapability;
  sha256?: string;
}

export function customInstallPack(input: PacksCustomInput): Promise<PacksAcceptedResponse> {
  const body: Record<string, string> = {
    name: input.name, url: input.url, capability: input.capability,
  };
  if (input.sha256) body.sha256 = input.sha256;
  return apiFetch<PacksAcceptedResponse>("/admin/packs/custom", {
    method: "POST",
    json: body,
  }).then(({ data }) => data);
}

export function previewUninstall(packId: string): Promise<UninstallPreviewResponse> {
  return apiFetch<UninstallPreviewResponse>(
    `/admin/packs/uninstall-preview?pack_id=${encodeURIComponent(packId)}`,
  ).then(({ data }) => data);
}

export function uninstallPack(packId: string): Promise<PacksUninstallResponse> {
  return apiFetch<PacksUninstallResponse>("/admin/packs/uninstall", {
    method: "POST",
    json: { pack_id: packId, confirmed: true },
  }).then(({ data }) => data);
}

/** issue #49 自解释载荷的结构化透出（legacy packs.js _fetch 回调签名等价）。 */
export interface PacksErrorInfo {
  /** 人话优先：body.message → body.error → 去前缀原文 */
  message: string;
  reason?: string;
  kind?: string;
  action?: string;
  affectedPools?: AffectedPool[];
}

export function packsErrorInfo(err: unknown): PacksErrorInfo {
  if (!(err instanceof ApiError)) return { message: String(err) };
  const stripped = err.message.replace(/^API \d+:\s*/, "");
  let parsed: Record<string, unknown> | null = null;
  try {
    const raw = JSON.parse(err.body ?? stripped) as unknown;
    if (raw !== null && typeof raw === "object") parsed = raw as Record<string, unknown>;
  } catch { /* 非 JSON body：回退原文 */ }
  // legacy packs.js 同款兜底：载荷无 message/error（如 uninstall 409 仅
  // {affected_pools}）→ "HTTP <status>" 短语，绝不把原始 JSON 展给用户
  const message = (parsed && typeof parsed.message === "string" && parsed.message)
    || (parsed && typeof parsed.error === "string" && parsed.error)
    || (parsed ? `HTTP ${err.status}` : stripped);
  const info: PacksErrorInfo = { message };
  if (parsed) {
    if (typeof parsed.reason === "string" && parsed.reason) info.reason = parsed.reason;
    if (typeof parsed.kind === "string" && parsed.kind) info.kind = parsed.kind;
    if (typeof parsed.action === "string" && parsed.action) info.action = parsed.action;
    if (Array.isArray(parsed.affected_pools)) info.affectedPools = parsed.affected_pools as AffectedPool[];
  }
  return info;
}

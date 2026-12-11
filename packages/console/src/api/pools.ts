// 块4 T7（R8）：AF 原生池域类型化客户端（/admin/pools*——区别于 slot-11
// 的 IF 宿主 /admin/model-pools*）。CAS 裁决形与域契约：
//   PUT 200 {revision,...} | 409 {error:"revision_conflict", current_revision}
//      | 400 {error:"invalid_config", issues}
// 全量替换语义（T2）：无 toggle/strategy 子端点——开关/策略/调序/候选编辑
// 一律读当前视图改后整域 PUT（expected_revision 绑定读取代）。
import { ApiError, apiFetch } from "./client";

export interface PoolCandidate {
  id: string;
  priority: number;
  kind: "local" | "cloud";
  model_name?: string;   // local：引擎声明模型
  provider?: string;     // cloud
  model_id?: string;     // cloud
}

export type PoolStrategy = "priority_failover" | "first_only";

export interface PoolDef {
  enabled: boolean;
  strategy: PoolStrategy;
  allowed_locations: string[];
  allow_cross_location: boolean;
  max_attempts: number;
  deadline_ms?: number;
  candidates: PoolCandidate[];
}

export interface PoolsView {
  instance: string;
  config_version: string;
  revision: number;
  pools: Record<string, PoolDef>;
}

export interface CatalogLocalEntry { id: string; models: string[]; }
export interface CatalogCloudEntry {
  name: string; enabled: boolean; models: string[]; model_spec_ids: string[];
}
export interface PoolsCatalog {
  local: CatalogLocalEntry[];
  cloud: CatalogCloudEntry[];
}

export interface DryRunDecision {
  candidate_id: string;
  included: boolean;
  reason: string;
}

export interface DryRunResult {
  pool: string;
  decisions: DryRunDecision[];
  chosen: { id: string } | null;
  error: string | null;
  ordered: unknown[];
  compatible_count: number;
}

export type PoolProtocol = "openai" | "anthropic";

/** CAS 变更裁决（/admin/pools 域形）。 */
export type PoolsMutationVerdict =
  | { kind: "ok"; revision: number }
  | { kind: "conflict"; currentRevision: number | null }
  | { kind: "invalid"; error: string; issues: string[] }
  | { kind: "failed"; error: string; status: number }
  | { kind: "network"; message: string };

/** 共享读取层：GET /admin/pools（失败抛 ApiError，页面错误态接管）。 */
export async function fetchPoolsView(): Promise<PoolsView> {
  const { data } = await apiFetch<PoolsView>("/admin/pools");
  return data;
}

export async function fetchPoolsCatalog(): Promise<PoolsCatalog> {
  const { data } = await apiFetch<PoolsCatalog>("/admin/pools/catalog");
  return data;
}

/** 全量替换（唯一写端点）：pools 为完整下一态，expected_revision 绑定读取代。 */
export async function updatePools(
  pools: Record<string, unknown>,
  expectedRevision: number,
): Promise<PoolsMutationVerdict> {
  try {
    const { data } = await apiFetch<{ revision?: number }>("/admin/pools", {
      method: "PUT",
      json: { pools, expected_revision: expectedRevision },
    });
    return { kind: "ok", revision: typeof data?.revision === "number" ? data.revision : 0 };
  } catch (e) {
    if (!(e instanceof ApiError)) {
      return { kind: "network", message: (e as Error)?.message ?? String(e) };
    }
    let body: { error?: string; issues?: unknown; current_revision?: unknown } = {};
    try {
      body = e.body ? JSON.parse(e.body) as typeof body : {};
    } catch {
      body = {};
    }
    if (e.status === 409) {
      return {
        kind: "conflict",
        currentRevision: typeof body.current_revision === "number"
          ? body.current_revision : null,
      };
    }
    if (body.error === "invalid_config") {
      return {
        kind: "invalid",
        error: typeof body.error === "string" ? body.error : `HTTP ${e.status}`,
        issues: Array.isArray(body.issues) ? body.issues.map(String) : [],
      };
    }
    return {
      kind: "failed",
      error: typeof body.error === "string" && body.error ? body.error : `HTTP ${e.status}`,
      status: e.status,
    };
  }
}

/** 单协议 dry-run（零副差别名——R2；只对已发布快照，无 config 预览）。 */
export async function dryRunPool(pool: string, protocol: PoolProtocol) {
  return apiFetch<DryRunResult>("/admin/pools/dry-run", {
    method: "POST",
    json: { pool, protocol },
  });
}

/* ── S7-②：全池双协议决策表（/admin/pools/status，行内切主琥珀提示数据源）── */

export interface PoolSelectionDecision {
  candidate_id: string;
  included: boolean;
  reason: string;
}

/** 与 dry-run 同形（同一选择函数零副作用面）。 */
export interface PoolSelection {
  pool: string;
  decisions: PoolSelectionDecision[];
  chosen: { id: string } | null;
  error: string | null;
  ordered: { id: string }[];
  compatible_count: number;
}

export interface PoolsStatusView {
  pools: Record<string, { openai: PoolSelection; anthropic: PoolSelection }>;
}

export async function fetchPoolsStatus(): Promise<PoolsStatusView> {
  const { data } = await apiFetch<PoolsStatusView>("/admin/pools/status");
  return data;
}

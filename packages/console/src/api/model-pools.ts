/** 模型池类型化客户端（P2 槽位11 段2；契约源 = InferFabric api-spec
 * /admin/model-pools 族 11 操作，IF PR #166）。
 *
 * 职责（槽位11设计裁决）：
 * - 共享读取层基点：ruling ② —— models.ts（本地索引投影）与 cloud.ts
 *   （云端索引投影）的既有 /admin/model-pools GET 收敛到此，各页保留投影。
 * - 读五端点合并快照：def/status 硬失败（legacy 整页错误分支）、
 *   runtime/latency/events best-effort null（不挡面板）。
 * - CAS verdict：409 revision_conflict → 冲突态、400 invalid_config → 业务错
 *   （issues）、其他 HTTP → failed、网络错 → network。开关/更新绝不做客户端
 *   读改写 —— toggle/strategy 只发 {pool, enabled|strategy, expected_revision}，
 *   update 发 raw 展开 + expected_revision（未知字段保留，服务端整份权威）。
 * - 预览三段原语：validate / dry-run（200 业务态透传，非 2xx 抛 ApiError ——
 *   legacy「绝不冒充空校验未通过」纪律由调用方组合）。
 * 会话语义原 features/routing 面板层已随 0.1.41 旧前端下线（workbenches 壳承接）。 */
import type { components } from "./schema";
import { apiFetch, ApiError } from "./client";

export type ModelPoolsView = components["schemas"]["ModelPoolsView"];
export type ModelPoolDef = components["schemas"]["ModelPoolView"];
export type ModelPoolCandidateView = components["schemas"]["ModelPoolCandidateView"];
export type ModelPoolsStatusView = components["schemas"]["ModelPoolsStatusView"];
export type ModelPoolsRuntimeView = components["schemas"]["ModelPoolsRuntimeView"];
export type PoolRuntimeCandidate = components["schemas"]["PoolRuntimeCandidate"];
export type ModelPoolsLatencyView = components["schemas"]["ModelPoolsLatencyView"];
export type ModelPoolsEventsView = components["schemas"]["ModelPoolsEventsView"];
export type ModelPoolsCatalog = components["schemas"]["ModelPoolsCatalog"];
export type CatalogLocalEntry = components["schemas"]["CatalogLocalEntry"];
export type CatalogCloudEntry = components["schemas"]["CatalogCloudEntry"];
export type PoolStrategy = "priority_failover" | "first_only";
export type PoolProtocol = "openai" | "anthropic";

const POOLS_URL = "/admin/model-pools";
const STATUS_URL = "/admin/model-pools/status";
const RUNTIME_URL = "/admin/model-pools/runtime";
const LATENCY_URL = "/admin/model-pools/latency";
const EVENTS_URL = "/admin/model-pools/events";
const CATALOG_URL = "/admin/model-pools/catalog";
const TOGGLE_URL = "/admin/model-pools/toggle";
const STRATEGY_URL = "/admin/model-pools/strategy";
const VALIDATE_URL = "/admin/model-pools/validate";
const DRYRUN_URL = "/admin/model-pools/dry-run";

/** 共享读取层基点（ruling ②）：GET /admin/model-pools 类型化透传。
 * 失败抛 ApiError（models.ts/cloud.ts 投影层既有 catch 语义不变）。 */
export async function fetchModelPoolsView(): Promise<ModelPoolsView> {
  const { data } = await apiFetch<ModelPoolsView>(POOLS_URL);
  return data;
}

/** 五端点合并快照（legacy renderModelPools 拉取序同款）。 */
export interface RoutingSnapshot {
  def: ModelPoolsView;
  status: ModelPoolsStatusView;
  runtime: ModelPoolsRuntimeView | null;
  latency: ModelPoolsLatencyView | null;
  events: ModelPoolsEventsView | null;
}

/** best-effort 端点：失败/解析失败 → null（legacy rt/lat/ev 同语义）。 */
async function fetchBestEffort<T>(url: string): Promise<T | null> {
  try {
    const { data } = await apiFetch<T>(url);
    return data;
  } catch {
    return null;
  }
}

/** def 或 status 失败 → 抛 ApiError（legacy 整页错误分支；
 * deliberate delta：legacy 横幅带双状态「x/y」，AF note 条取首个失败状态）。
 * shouldAbort（段3评审 F1）：每段 await 落定后检查——视图离页时返回 null
 * 中止剩余端点，调用方丢弃结果不为隐藏页写状态。 */
export async function fetchRoutingSnapshot(
  shouldAbort?: () => boolean,
): Promise<RoutingSnapshot | null> {
  const abort = () => shouldAbort?.() ?? false;
  const def = await fetchModelPoolsView();
  if (abort()) return null;
  const status = await apiFetch<ModelPoolsStatusView>(STATUS_URL).then((r) => r.data);
  if (abort()) return null;
  const [runtime, latency, events] = await Promise.all([
    fetchBestEffort<ModelPoolsRuntimeView>(RUNTIME_URL),
    fetchBestEffort<ModelPoolsLatencyView>(LATENCY_URL),
    fetchBestEffort<ModelPoolsEventsView>(EVENTS_URL),
  ]);
  if (abort()) return null;
  return { def, status, runtime, latency, events };
}

/** 候选目录（legacy fetchCatalog 派生形态）：下拉选择键 'local:<served_name>' /
 * 'cloud:<provider>/<model_id>'；index 供候选生成查协议/能力。 */
export interface PoolCatalog {
  local: CatalogLocalEntry[];
  cloud: CatalogCloudEntry[];
  localValues: string[];
  cloudValues: string[];
  index: Record<string, CatalogLocalEntry | CatalogCloudEntry>;
}

/** 目录拉取：失败/形态不符 → null（legacy 同款 —— 不抛，由调用方走
 * 「目录不可用」四态）；并发去重在面板层（_catPromise 同款）。 */
export async function fetchPoolCatalog(): Promise<PoolCatalog | null> {
  try {
    const { data } = await apiFetch<ModelPoolsCatalog>(CATALOG_URL);
    if (!data || !Array.isArray(data.local) || !Array.isArray(data.cloud)) return null;
    const index: PoolCatalog["index"] = {};
    const localValues: string[] = [];
    const cloudValues: string[] = [];
    for (const e of data.local) {
      const v = `local:${e.name}`;
      localValues.push(v);
      index[v] = e;
    }
    for (const e of data.cloud) {
      const v = `cloud:${e.provider}/${e.model_id}`;
      cloudValues.push(v);
      index[v] = e;
    }
    return { local: data.local, cloud: data.cloud, localValues, cloudValues, index };
  } catch {
    return null;
  }
}

/** CAS 变更裁决（设计表：409 → 冲突态 / 200 业务错 / 其他 HTTP / 网络错）。
 * ok.revision 为 null = 200 但响应缺修订号 —— legacy 基点不推进语义。 */
export type MutationVerdict =
  | { kind: "ok"; revision: number | null }
  | { kind: "conflict"; currentRevision: number | null }
  | { kind: "invalid"; error: string; issues: string[] }
  | { kind: "failed"; error: string; status: number }
  | { kind: "network"; message: string };

interface MutationBody {
  status?: string;
  revision?: number;
  current_revision?: number;
  error?: string;
  issues?: string[];
}

function parseBody(body?: string): MutationBody | null {
  if (!body) return null;
  try {
    const parsed = JSON.parse(body) as unknown;
    return parsed !== null && typeof parsed === "object" ? (parsed as MutationBody) : null;
  } catch {
    return null;
  }
}

async function casMutation(url: string, json: unknown): Promise<MutationVerdict> {
  try {
    const { data } = await apiFetch<MutationBody>(url, { method: "POST", json });
    const rev = typeof data?.revision === "number" ? data.revision : null;
    return { kind: "ok", revision: rev };
  } catch (e) {
    if (!(e instanceof ApiError)) {
      const msg = (e as Error)?.message ?? String(e);
      return { kind: "network", message: msg };
    }
    const d = parseBody(e.body);
    if (e.status === 409) {
      return {
        kind: "conflict",
        currentRevision: typeof d?.current_revision === "number" ? d.current_revision : null,
      };
    }
    if (d?.status === "invalid_config") {
      return {
        kind: "invalid",
        error: typeof d.error === "string" ? d.error : `HTTP ${e.status}`,
        issues: Array.isArray(d.issues) ? d.issues : [],
      };
    }
    return {
      kind: "failed",
      error: typeof d?.error === "string" && d.error ? d.error : `HTTP ${e.status}`,
      status: e.status,
    };
  }
}

/** 池启停（服务端原子翻转）：只发 {pool, enabled, expected_revision} ——
 * GET 视图有损，绝不读改写（legacy 开关契约 verbatim）。 */
export function toggleModelPool(
  pool: string,
  enabled: boolean,
  expectedRevision: number,
): Promise<MutationVerdict> {
  return casMutation(TOGGLE_URL, { pool, enabled, expected_revision: expectedRevision });
}

/** 组级回退路由开关（WS2）：只发 {pool, strategy, expected_revision}。 */
export function setModelPoolStrategy(
  pool: string,
  strategy: PoolStrategy,
  expectedRevision: number,
): Promise<MutationVerdict> {
  return casMutation(STRATEGY_URL, { pool, strategy, expected_revision: expectedRevision });
}

/** 整配置更新（inline 会话应用步）：body = raw 展开 + expected_revision 注入
 * （未知字段保留 —— 编辑器读-改-写基底纪律；注入位在展开之后，防 raw 自带
 * 陈旧基点覆盖调用方基点）。 */
export function updateModelPools(
  config: Record<string, unknown>,
  expectedRevision: number,
): Promise<MutationVerdict> {
  return casMutation(POOLS_URL, { ...config, expected_revision: expectedRevision });
}

/** 静态校验：200 总是 {valid, issues}（valid:false 是业务态非 HTTP 错）；
 * 非 2xx 抛 ApiError（legacy「绝不冒充空校验未通过」——中间层挡 POST 时
 * 真实 HTTP 原因必须透出）。 */
export async function validateModelPools(config: Record<string, unknown>) {
  const { data } = await apiFetch<components["schemas"]["ModelPoolsValidateResult"]>(
    VALIDATE_URL, { method: "POST", json: config });
  return { data };
}

/** 单协议 dry-run：config 省略 = 预览已发布快照；非 2xx 抛 ApiError。 */
export async function dryRunModelPool(pool: string, protocol: PoolProtocol, config?: Record<string, unknown>) {
  const json: Record<string, unknown> = { pool, protocol };
  if (config !== undefined) json.config = config;
  const { data } = await apiFetch<components["schemas"]["ModelPoolsDryRunResult"]>(
    DRYRUN_URL, { method: "POST", json });
  return { data };
}

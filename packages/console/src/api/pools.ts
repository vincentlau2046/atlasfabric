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
  kind: "local" | "cloud" | "profile";
  model_name?: string;   // local：引擎声明模型
  provider?: string;     // cloud
  model_id?: string;     // cloud
  profile?: string;      // profile（S5 D4 对等源）：上游/profile id
  model?: string;        // profile：模型名
  enabled?: boolean;     // MP06①（0.1.30）：候选级启停（缺省=启用；网关侧排除语义）
}

/** 0.1.29 F01（#128 评审）：候选缺失标注（仅本类型必填字段缺失时；绝不渲染 undefined 字面量）。 */
export const CANDIDATE_MISSING = "候选缺失";

/** 0.1.29 F01：三支映射单写口（local→model_name ｜ cloud→provider+model_id ｜
 * profile→profile+model）——显示/搜索/去重/置顶/新增/保存回读共用。 */
export function candidateLabel(c: PoolCandidate): string {
  if (c.kind === "local") return c.model_name ? `local:${c.model_name}` : CANDIDATE_MISSING;
  if (c.kind === "profile") {
    return c.profile && c.model ? `profile:${c.profile}/${c.model}` : CANDIDATE_MISSING;
  }
  return c.provider && c.model_id ? `cloud:${c.provider}/${c.model_id}` : CANDIDATE_MISSING;
}

/** F01：有效候选判定（缺失≠隐藏——标注行保留原行与 ID）。 */
export function candidateComplete(c: PoolCandidate): boolean {
  return candidateLabel(c) !== CANDIDATE_MISSING;
}

/** F01：目录键 → 新候选（profile 支与 catalog profiles 源同构）。 */
export function candidateFromCatalogKey(key: string, id: string, priority: number): PoolCandidate | null {
  const colon = key.indexOf(":");
  const kind = key.slice(0, colon);
  const rest = key.slice(colon + 1);
  if (kind === "local") {
    const model = rest.split("/")[1] ?? rest;
    if (!model) return null;
    return { id, priority, kind: "local", model_name: model };
  }
  if (kind === "profile") {
    // 首斜杠劈分：profile id 无斜杠、model 可含（org/model 形）
    const slash = rest.indexOf("/");
    if (slash <= 0) return null;
    const profile = rest.slice(0, slash);
    const model = rest.slice(slash + 1);
    if (!profile || !model) return null;
    return { id, priority, kind: "profile", profile, model };
  }
  if (kind === "cloud") {
    // 首斜杠劈分：provider 名无斜杠、model_id 可含斜杠（带斜杠 ID 夹具）
    const slash = rest.indexOf("/");
    if (slash <= 0) return null;
    const provider = rest.slice(0, slash);
    const model = rest.slice(slash + 1);
    if (!provider || !model) return null;
    return { id, priority, kind: "cloud", provider, model_id: model };
  }
  return null;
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

export interface CatalogLocalEntry {
  id: string;
  models: string[];
  pool_managed?: boolean;
  task?: string;
}
export interface CatalogCloudEntry {
  name: string; enabled: boolean; models: string[]; model_spec_ids: string[];
}
export interface CatalogProfileEntry { id: string; enabled: boolean; models: string[]; }
export interface PoolsCatalog {
  local?: CatalogLocalEntry[];
  engines?: CatalogLocalEntry[];      // 0.1.86：兼容网关 /admin/pools/catalog 的 engines/local 双键
  cloud: CatalogCloudEntry[];
  profiles?: CatalogProfileEntry[];   // S5 D4：profiles 声明进候选源
}

/** 0.1.86：本地候选目录单读口（优先 local，回落 engines，消除前后端键名失配）。 */
export function localCatalogEntries(cat: PoolsCatalog | undefined): CatalogLocalEntry[] {
  if (!cat) return [];
  return cat.local ?? cat.engines ?? [];
}

/** F01：全量目录键单写口（含 profile 支；带斜杠 ID 用 lastIndexOf 拆）。 */
export function catalogKeysOf(cat: PoolsCatalog | undefined): string[] {
  if (!cat) return [];
  return [
    ...localCatalogEntries(cat).flatMap((e) => e.models.map((m) => `local:${e.id}/${m}`)),
    ...(cat.cloud ?? []).flatMap((e) => e.models.map((m) => `cloud:${e.name}/${m}`)),
    ...(cat.profiles ?? []).flatMap((e) => e.models.map((m) => `profile:${e.id}/${m}`)),
  ];
}

export interface DryRunDecision {
  candidate_id: string;
  included: boolean;
  reason: string;
  /** 0.1.69 Hint 首期（可选扩展，旧网关缺省）：原始形状不经校验不渲染。 */
  hint?: unknown;
}

export interface DryRunResult {
  pool: string;
  decisions: DryRunDecision[];
  chosen: { id: string } | null;
  error: string | null;
  ordered: unknown[];
  compatible_count: number;
  /** R3（0.1.56）：预览标注——旧网关缺省（可选字段兼容）。 */
  previewed_at?: string;
  config_revision?: number;
}

/* ── 0.1.69 Hint 首期（routing.local_not_ready，方案
 * docs/sdd/architecture-hints/plan.md §2）：只解释不拦截——有界运行时校验 +
 * 可点击动作登记；无效扩展整条降级，候选既有理由码展示保留。 ── */

export interface DryRunHint {
  rule_id: string;
  severity: "info" | "warning" | "critical";
  subject: { kind: string; id: string; pool: string };
  evidence: {
    kind: string;
    source: string;
    reason_code: string;
    included: boolean;
    previewed_at: string;
    pool_revision?: number;
  };
  impact: string;
  next_step: { action: string; label: string };
}

/** 0.1.69 控制台动作登记（A03 控制台半边事实源）：可点击动作 → 固定目的地。
 * 白名单外动作不进此表——调用方保留纯文本指引、隐藏跳转（方案 §2）。
 * null 原型：防 action="toString"/"constructor" 等命中 Object.prototype
 * 误判可点击（终审 Important ①修复；查找侧因此无需 hasOwnProperty 门控）。 */
export const HINT_CLICKABLE_ACTIONS: Record<string, string> = Object.assign(
  Object.create(null),
  { open_local_inference: "#/local" },
) as Record<string, string>;

/** 首期规则常量（与网关 HINT_RULE_LOCAL_NOT_READY / af-native 契约登记同源）。 */
const HINT_RULE_ID = "routing.local_not_ready";
const HINT_BYTE_BUDGET = 4096;

function _hintStr(v: unknown, min: number, max: number): v is string {
  return typeof v === "string" && v.length >= min && v.length <= max;
}

function _isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** 有界运行时校验（方案 §2 消费者降级语义）：形状（additionalProperties
 * false）、封闭枚举、身份绑定（subject.id=本行 candidate_id、subject.pool=
 * 当前池）、字段长度与 4096 字节预算任一不满足 → null（调用方回落候选既有
 * 理由码展示）。未知但有界的**动作**不在此拒——可点性由 HINT_CLICKABLE_ACTIONS
 * 决定（未知动作保留纯文本、隐藏跳转）。 */
export function parseDryRunHint(
  raw: unknown,
  candidateId: string,
  pool: string,
): DryRunHint | null {
  if (!_isRecord(raw)) return null;
  if (Object.keys(raw).sort().join(",")
      !== "evidence,impact,next_step,rule_id,severity,subject") return null;
  if (raw.rule_id !== HINT_RULE_ID) return null;
  if (raw.severity !== "info" && raw.severity !== "warning"
      && raw.severity !== "critical") return null;
  if (!_isRecord(raw.subject)
      || Object.keys(raw.subject).sort().join(",") !== "id,kind,pool") return null;
  const s = raw.subject;
  if (s.kind !== "pool_candidate") return null;
  if (!_hintStr(s.id, 1, 128) || !_hintStr(s.pool, 1, 128)) return null;
  if (s.id !== candidateId || s.pool !== pool) return null;   // 身份错绑 → 降级
  if (!_isRecord(raw.evidence)) return null;
  const e = raw.evidence;
  const eKeys = Object.keys(e).sort().join(",");
  if (eKeys !== "included,kind,previewed_at,reason_code,source"
      && eKeys !== "included,kind,pool_revision,previewed_at,reason_code,source") {
    return null;
  }
  if (e.kind !== "routing_preview" || e.source !== "pool_selector") return null;
  if (e.reason_code !== "local_not_ready" || e.included !== false) return null;
  if (!_hintStr(e.previewed_at, 1, 40)) return null;
  if (e.pool_revision !== undefined
      && (typeof e.pool_revision !== "number"
          || !Number.isInteger(e.pool_revision) || e.pool_revision < 0)) {
    return null;
  }
  if (!_hintStr(raw.impact, 1, 512)) return null;
  if (!_isRecord(raw.next_step)
      || Object.keys(raw.next_step).sort().join(",") !== "action,label") return null;
  const n = raw.next_step;
  if (!_hintStr(n.action, 1, 512) || !_hintStr(n.label, 1, 512)) return null;
  const hint: DryRunHint = {
    rule_id: raw.rule_id,
    severity: raw.severity,
    subject: { kind: s.kind, id: s.id, pool: s.pool },
    evidence: {
      kind: e.kind,
      source: e.source,
      reason_code: e.reason_code,
      included: false,
      previewed_at: e.previewed_at,
      ...(e.pool_revision !== undefined
        ? { pool_revision: e.pool_revision as number } : {}),
    },
    impact: raw.impact,
    next_step: { action: n.action, label: n.label },
  };
  if (new TextEncoder().encode(JSON.stringify(hint)).length > HINT_BYTE_BUDGET) {
    return null;
  }
  return hint;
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

/* ── R1 · T-10/T-11：可选 health 投影（/admin/pools/status 附加字段）── */

export type PoolHealthState = "disabled" | "cooling" | "probe_eligible"
  | "unhealthy" | "healthy" | "unknown";

/** 单候选健康证据（同一观察时点一次性派生；准入仍由 select_pool 决定）。 */
export interface PoolCandidateHealth {
  state: PoolHealthState;
  scope: "endpoint" | "target" | null;
  reason_code: string | null;
  evidence: Record<string, unknown> | null;
  observed_at: number;
  last_success_at: number | null;
  remaining_ms: number;
  probe_in_flight: boolean;
}

export interface PoolHealthSummary {
  available: number;
  total: number;
  exclusions: Record<string, number>;
}

export interface PoolHealthView {
  observed_at: number;
  candidates: Record<string, PoolCandidateHealth>;
  summary: Record<string, PoolHealthSummary>;
}

export interface PoolsStatusView {
  pools: Record<string, { openai: PoolSelection; anthropic: PoolSelection;
                          health?: PoolHealthView }>;
}

export async function fetchPoolsStatus(): Promise<PoolsStatusView> {
  const { data } = await apiFetch<PoolsStatusView>("/admin/pools/status");
  return data;
}

/* ── 0.1.29 F03/F05：池可服务模型清单（管理面投影——本机管理不输数据面密钥）── */

export interface PoolServableModel {
  id: string;
  object: string;
  protocols: string[];
  sources: string[];
}

/** 管理面池可服务清单（/admin/pools/servable-models——与数据面发现同视图）。 */
export async function fetchPoolServableModels(pool: string) {
  return apiFetch<{ object: string; data: PoolServableModel[] }>(
    "/admin/pools/servable-models",
    { method: "POST", json: { pool } },
  );
}

/* ── 0.1.30 MP08（D10）：管理面实发测试——显式触发；1-token 强制；全链记账 ── */

export interface PoolRealTestResult {
  status: string;
  http_status?: number;
  duration_ms?: number;
  content?: string;
  usage?: Record<string, unknown>;
  detail?: string;
}

/** 实发测试（管理面内部走池路径全链——结果对照 /api/requests）。 */
export async function realTestPool(pool: string) {
  return apiFetch<PoolRealTestResult>("/admin/pools/real-test", {
    method: "POST",
    json: { pool },
  });
}

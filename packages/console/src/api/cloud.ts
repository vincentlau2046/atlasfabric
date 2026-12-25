/** cloud 类型化客户端（P2 槽位10；契约源 = InferFabric api-spec
 * /admin/cloud/* 九路径 + /admin/model-pools）。语义钉死 legacy cloud.js：
 * - 控制面零凭证（issue #47）：apiFetch 自带 Content-Type 即 legacy
 *   UI.adminHeaders() 等价；
 * - doCloudTest 永不 throw，verdict {ok,pass,data,error}；
 * - provider-alias 冲突判定 = 409 且 error=config_conflict（窄）；
 *   provider-update = 409 或 error=config_conflict（宽）——两处宽窄不同；
 * - 策展语义 v6.1 白名单制：勾选=可路由、取消=隐藏、手填=新增恒可路由；
 *   能力打标 supports_vision（7.9.0 唯一能力 chip）。 */
import { apiFetch, ApiError, apiErrorMessage } from "./client";
import { fetchModelPoolsView, type ModelPoolsView } from "./model-pools";

/* ── 响应类型（legacy 消费字段的超集；error 为 200 业务失败通道） ── */

export interface CloudPreset {
  id: string;
  display_name?: string;
  openai_base?: string;
  anthropic_base?: string;
  env_var?: string;
  model_count?: number | null;
  /** 预设添加成功后是否自动发现（legacy preset.discovery） */
  discovery?: boolean;
  [k: string]: unknown;
}

export interface CloudModelSpec {
  id: string;
  manual?: boolean;
  supports_vision?: boolean | null;
  supports_tools?: boolean | null;
  context_window?: number | null;
  max_output_tokens?: number | null;
  price_input?: number | null;
  price_output?: number | null;
  price_cache_hit?: number | null;
  [k: string]: unknown;
}

export interface CloudProvider {
  name: string;
  enabled?: boolean;
  display_name?: string;
  preset_id?: string;
  openai_base?: string;
  anthropic_base?: string;
  /** Q03 #21：anthropic 面鉴权 scheme（网关投影归一显式；x-api-key|bearer） */
  anthropic_auth?: string;
  discovery_enabled?: boolean;
  discovery_interval?: number;
  enabled_models?: string[];
  model_specs?: CloudModelSpec[];
  /** Q09 #3：provider 级停用集（声明面 spec 模型停用后地板退出、声明保留） */
  disabled_models?: string[];
  routable_caps?: Record<string, { supports_vision?: boolean | null; supports_tools?: boolean | null }>;
  candidates?: string[];
  routable_count?: number;
  key_env_var?: string;
  key_env_set?: boolean;
  key_source?: string;
  /** alias → model_id（legacy aliasOf 反查同向） */
  aliases?: Record<string, string>;
  config_fingerprint?: string;
  [k: string]: unknown;
}

export interface CloudModel {
  provider?: string;
  model_id?: string;
  id?: string;
  openai_available?: boolean;
  anthropic_available?: boolean;
  [k: string]: unknown;
}

export interface CloudProvidersResponse {
  providers?: CloudProvider[];
  models?: CloudModel[];
  total_cloud_models?: number;
  last_discovery?: unknown;
  error?: string;
}

/* ── 查询 ── */

export async function fetchCloudPresets(): Promise<CloudPreset[]> {
  const { data } = await apiFetch<{ presets?: CloudPreset[]; error?: string }>(
    "/admin/cloud/presets",
  );
  return data.presets ?? [];
}

export async function fetchCloudProviders(): Promise<CloudProvidersResponse> {
  const { data } = await apiFetch<CloudProvidersResponse>("/admin/cloud/providers");
  return data;
}

/* ── 添加 / 删除 ── */

export async function addCloudProviderPreset(
  presetId: string,
  apiKey: string,
): Promise<Record<string, unknown>> {
  const { data } = await apiFetch<Record<string, unknown>>("/admin/cloud/providers", {
    method: "POST",
    json: { preset: presetId, api_key: apiKey },
  });
  return data;
}

export async function addCloudProviderManual(input: {
  name: string;
  api_key: string;
  openai_base: string;
  anthropic_base: string;
}): Promise<Record<string, unknown>> {
  const { data } = await apiFetch<Record<string, unknown>>("/admin/cloud/providers", {
    method: "POST",
    json: {
      name: input.name,
      api_key: input.api_key,
      openai_base: input.openai_base,
      anthropic_base: input.anthropic_base,
    },
  });
  return data;
}

export async function deleteCloudProvider(name: string): Promise<Record<string, unknown>> {
  const { data } = await apiFetch<Record<string, unknown>>("/admin/cloud/providers", {
    method: "DELETE",
    json: { name },
  });
  return data;
}

/* ── 策展动作（POST /admin/cloud/provider-models） ──
 * legacy verdict {ok, data, status}；面板按 !ok || !data || data.error 判定。
 * extra 键原样并入 body（add 的 supports_vision 仅勾选时传——未声明不写键）。 */

export type ProviderModelAction = "enable" | "disable" | "add" | "remove" | "tag";

export interface ActionVerdict {
  ok: boolean;
  data: Record<string, unknown> | null;
  status: number;
}

export async function postProviderModels(
  provider: string,
  action: ProviderModelAction,
  model: string,
  extra?: Record<string, unknown>,
): Promise<ActionVerdict> {
  const body: Record<string, unknown> = { provider, action, model };
  if (extra) Object.assign(body, extra);
  try {
    const { data } = await apiFetch<Record<string, unknown> | null>(
      "/admin/cloud/provider-models",
      { method: "POST", json: body },
    );
    return { ok: true, data: (data ?? null) as Record<string, unknown> | null, status: 200 };
  } catch (e) {
    if (e instanceof ApiError) {
      return { ok: false, data: tryParseBody(e.body), status: e.status };
    }
    throw e;
  }
}

function tryParseBody(body?: string): Record<string, unknown> | null {
  try {
    const raw = JSON.parse(body ?? "") as unknown;
    return raw !== null && typeof raw === "object"
      ? (raw as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

/* ── 测试连接（POST /admin/cloud/test，v6.6：允许未注册 provider） ──
 * doCloudTest verdict：永不 throw；base 空零请求；base 去尾斜杠（后端不拼
 * /models）；key 留空后端不带鉴权头；probe_model 有则发 1-token 真实生成；
 * pass = 可添加门禁（后端 CLOUD_TEST_PASS_STATUSES）。 */

export interface CloudTestInput {
  base: string;
  key?: string;
  protocol?: "openai" | "anthropic";
  probeModel?: string;
}

export interface CloudTestVerdict {
  ok: boolean;
  pass: boolean;
  data?: Record<string, unknown>;
  error?: string;
}

export async function cloudTest(input: CloudTestInput): Promise<CloudTestVerdict> {
  const base = String(input.base || "").replace(/\/+$/, "");
  if (!base) return { ok: false, pass: false, error: "请填写 Base URL" };
  const body: Record<string, unknown> = {
    url: base,
    api_key: input.key ? String(input.key) : "",
    protocol: input.protocol || "openai",
  };
  if (input.probeModel) body.probe_model = String(input.probeModel);
  try {
    const { data } = await apiFetch<Record<string, unknown>>("/admin/cloud/test", {
      method: "POST",
      json: body,
    });
    if (!data || typeof data !== "object" || typeof data.error === "string") {
      return {
        ok: false,
        pass: false,
        error:
          data && typeof data === "object" && typeof data.error === "string"
            ? data.error
            : undefined,
        data: (data ?? undefined) as Record<string, unknown> | undefined,
      };
    }
    return { ok: true, pass: !!data.pass, data };
  } catch (e) {
    if (e instanceof ApiError) {
      const parsed = tryParseBody(e.body);
      return {
        ok: false,
        pass: false,
        error: (parsed && typeof parsed.error === "string" && parsed.error) || `HTTP ${e.status}`,
        data: parsed ?? undefined,
      };
    }
    return { ok: false, pass: false, error: (e as Error)?.message || String(e) };
  }
}

/* ── 行内测试列（POST /admin/cloud/provider-test：服务端用已存 key 测全部 base，
 * 前端不传/不回显 key）。summarize = legacy _testStatus 写入同款纯函数。 ── */

export interface ProviderTestResult {
  status?: string;
  pass?: boolean;
  message?: string;
  [k: string]: unknown;
}

export interface ProviderTestResponse {
  ok?: boolean;
  key_set?: boolean;
  results?: ProviderTestResult[];
  error?: string;
  [k: string]: unknown;
}

export interface ProviderTestEntry {
  pass: boolean;
  warn: boolean;
  ts: number;
  msg: string;
  /** 0.1.29 F10（#128 评审）：逐协议分级（grade）+ 总体分级（overall）——
   * 429=limited 非正常；双协议一成一败=部分可用（不得 all(pass) 归整体不可用）。 */
  overall?: string;
  perProtocol?: { base: string; grade: string; status: string; message: string }[];
  /** 块3 T6a（S3）：测试发起时的 provider 配置指纹——渲染时与当前指纹不符
   * 即失效（改配置后旧「通过」不沿用）。升级前存量条目无此字段 → fail-closed。 */
  fingerprint?: string;
}

export async function providerTest(provider: string): Promise<ProviderTestResponse> {
  const { data } = await apiFetch<ProviderTestResponse>("/admin/cloud/provider-test", {
    method: "POST",
    json: { provider },
  });
  return data;
}

const GRADE_ZH: Record<string, string> = {
  available: "可用", limited: "限流", auth_failed: "受限",
  unavailable: "不可用", unconfigured: "未配置", unverified_inference: "推理未验证",
  error: "不可用",
};

export function gradeZh(grade: string | undefined): string {
  return GRADE_ZH[grade ?? "error"] ?? (grade || "不可用");
}

export function summarizeProviderTest(d: ProviderTestResponse): ProviderTestEntry {
  const results = d.results ?? [];
  const statuses = results.map((r) => r.status);
  const anyFail = statuses.some((s) => s === "auth_failed" || s === "error");
  const anyWarn = statuses.some((s) => s === "model_unavailable");
  const ok = !!d.ok;
  const firstBad = results.filter((r) => !r.pass)[0];
  // F10：逐协议分级（grade 服务端新字段；旧响应按 status 映射回退）
  const perProtocol = results.map((r, i) => ({
    base: String(r.base ?? `#${i + 1}`),
    grade: String(r.grade ?? ({ ok: "available", ok_no_listing: "available",
                                rate_limited: "limited", auth_failed: "auth_failed",
                                model_unavailable: "unavailable" } as Record<string, string>)[r.status ?? ""] ?? "error"),
    status: String(r.status ?? "error"),
    message: String(r.message ?? ""),
  }));
  const overall = typeof d.overall === "string"
    ? d.overall
    : (perProtocol.length === 0
        ? "unconfigured"
        : perProtocol.every((x) => x.grade === "available")
          ? "available"
          : perProtocol.some((x) => x.grade === "available") ? "partial" : "unavailable");
  const gradeLine = perProtocol
    .map((x) => `${x.base}：${gradeZh(x.grade)}${x.message ? `（${x.message}）` : ""}`)
    .join("；");
  const overallZh: Record<string, string> = {
    available: "", partial: "（部分可用）", limited: "（限流——非正常）",
    unavailable: "（不可用）", unconfigured: "（未配置任何 base）",
    unverified: "（基础连接通过、推理未验证）",
  };
  return {
    pass: ok,
    warn: !ok && anyWarn && !anyFail,
    ts: Date.now(),
    msg: !d.key_set
      ? `Key 未设置（未带鉴权）${gradeLine ? `；${gradeLine}` : ""}`
      : gradeLine
        ? `${gradeLine}${overallZh[overall] ?? ""}`
        : ok
          ? ""
          : firstBad
            ? firstBad.message || ""
            : "",
    overall,
    perProtocol,
  };
}

/* ── 发现 / 重载 ── */

export interface CloudDiscoverResponse {
  status?: string;
  cloud_models?: number;
  models?: unknown[];
  error?: string;
  [k: string]: unknown;
}

export async function cloudDiscover(provider?: string): Promise<CloudDiscoverResponse> {
  const { data } = await apiFetch<CloudDiscoverResponse>("/admin/cloud/discover", {
    method: "POST",
    json: provider ? { provider } : {},
  });
  return data;
}

export interface CloudReloadResponse {
  providers?: number;
  cloud_models?: number;
  error?: string;
  [k: string]: unknown;
}

export async function cloudReload(): Promise<CloudReloadResponse> {
  const { data } = await apiFetch<CloudReloadResponse>("/admin/cloud/reload", {
    method: "POST",
  });
  return data;
}

/* ── 调用别名（POST /admin/cloud/provider-alias，指纹 CAS；PR2） ──
 * alias 留空 = 移除（幂等）；conflict → 面板刷新列表提示重试。 */

export type AliasResult =
  | { kind: "ok" }
  | { kind: "conflict" }
  | { kind: "error"; message: string };

export async function postProviderAlias(
  provider: string,
  modelId: string,
  alias: string,
  expectedConfigFingerprint: string,
): Promise<AliasResult> {
  let status = 200;
  let data: Record<string, unknown> | null = null;
  try {
    const r = await apiFetch<Record<string, unknown> | null>("/admin/cloud/provider-alias", {
      method: "POST",
      json: {
        provider,
        model_id: modelId,
        alias,
        expected_config_fingerprint: expectedConfigFingerprint,
      },
    });
    data = (r.data ?? null) as Record<string, unknown> | null;
  } catch (e) {
    if (!(e instanceof ApiError)) {
      return { kind: "error", message: (e as Error)?.message || String(e) };
    }
    status = e.status;
    data = tryParseBody(e.body);
  }
  // legacy 判定序：409+config_conflict 先行（仅 409——与 update 宽窄不同）；
  // 其后 !ok || data.error（200 带 error 同样落失败——body.error 在 ok 路径
  // 也是业务失败通道）
  if (status === 409 && data && data.error === "config_conflict") return { kind: "conflict" };
  if (status < 200 || status >= 300 || (data && data.error)) {
    const why =
      (data && ((typeof data.detail === "string" && data.detail) ||
                 (typeof data.error === "string" && data.error))) || `HTTP ${status}`;
    return { kind: "error", message: why };
  }
  return { kind: "ok" };
}

/* ── 编辑连接（POST /admin/cloud/provider-update，指纹 CAS + 服务端真实探针
 * 门禁；PR1）。只发变更字段由面板 _editDiff 等价逻辑负责；conflict 宽判定
 * （409 或 error=config_conflict）；probe 失败族 → 浮窗内联后端 detail。 ── */

export type UpdateResult =
  | { kind: "ok" }
  | { kind: "conflict" }
  | { kind: "probe"; message: string }
  /** W3（P4）：error 附 status 供待核验分流——status=null=网络类（请求未抵
   *  网关）；status>=500=已抵网关可能已写入。两者均应进四分类读回。 */
  | { kind: "error"; message: string; status?: number | null };

const PROBE_ERRORS = new Set([
  "probe_failed",
  "destination_key_unconfirmed",
  "external_key_managed",
  "probe_target_missing",
  "api_key_required",
]);

export async function postProviderUpdate(
  provider: string,
  expectedConfigFingerprint: string,
  changes: Record<string, unknown>,
): Promise<UpdateResult> {
  const body = { ...changes, name: provider, expected_config_fingerprint: expectedConfigFingerprint };
  let status = 200;
  let data: Record<string, unknown> | null = null;
  try {
    const r = await apiFetch<Record<string, unknown> | null>("/admin/cloud/provider-update", {
      method: "POST",
      json: body,
    });
    data = (r.data ?? null) as Record<string, unknown> | null;
  } catch (e) {
    if (!(e instanceof ApiError)) {
      return { kind: "error", status: null, message: (e as Error)?.message || String(e) };
    }
    status = e.status;
    data = tryParseBody(e.body);
  }
  // legacy 判定序（宽 conflict：409 或 error=config_conflict 任意状态）→
  // probe 失败族 → 通用失败（200 带 error 同样落失败）→ ok
  if (status === 409 || (data && data.error === "config_conflict")) return { kind: "conflict" };
  if (data && typeof data.error === "string" && PROBE_ERRORS.has(data.error)) {
    return { kind: "probe", message: (typeof data.detail === "string" && data.detail) || data.error };
  }
  if (status < 200 || status >= 300 || !data || data.error) {
    const why =
      (data && ((typeof data.detail === "string" && data.detail) ||
                 (typeof data.error === "string" && data.error))) || `HTTP ${status}`;
    return { kind: "error", status, message: why };
  }
  return { kind: "ok" };
}

/* ── 已入池提示数据源（GET /admin/model-pools；E2-B2） ── */

export interface PoolCandidate {
  kind?: string;
  target?: string;
  priority?: number | string | null;
}

export interface PoolDef {
  candidates?: PoolCandidate[] | null;
  [k: string]: unknown;
}

export interface ModelPoolsResponse {
  pools?: Record<string, PoolDef> | null;
  [k: string]: unknown;
}

export interface PoolRef {
  pool: string;
  priority: string | number;
}

export type CloudPoolIndex = Record<string, PoolRef[]>;

/** 'provider/model_id' → [{pool, priority}]；只收 kind=cloud 且有 target 的
 * 候选；priority null → '—'（legacy buildCloudPoolIndex 同款）。
 * 输入类型保持容忍形态（pools/candidates/字段可缺——投影对降级数据宽容，
 * null/空容忍由 cloud.test.ts 钉死）；wire 契约见 ModelPoolsView。 */
export function buildCloudPoolIndex(
  def: ModelPoolsResponse | null | undefined,
): CloudPoolIndex {
  const idx: CloudPoolIndex = {};
  const pools = (def && def.pools) || {};
  for (const pname of Object.keys(pools)) {
    const cands = ((pools[pname] || {}).candidates) || [];
    for (const c of cands) {
      if (!c || c.kind !== "cloud" || !c.target) continue;
      (idx[c.target] = idx[c.target] || []).push({
        pool: pname,
        priority: c.priority == null ? "—" : c.priority,
      });
    }
  }
  return idx;
}

/** GET /admin/model-pools —— ruling ②（槽位11段2）：消费收敛到共享读取层
 * model-pools.ts；返回类型升级为契约类型 ModelPoolsView（结构超集兼容，
 * 本页投影与 CloudModelsGroup 消费不变）。 */
export async function fetchModelPools(): Promise<ModelPoolsView> {
  return fetchModelPoolsView();
}

/* ── 模型页云端组行集（legacy cloudRenderModels 同款纯函数）：
 * 行集 = enabled_models ∪ model_specs ∪ 注册表内该厂商模型（保序去重）；
 * 注册表键 = (m.provider || '') + '/' + (m.model_id || m.id || '')；
 * model_specs 兼容字符串形态（(s && s.id) || s）。三源全空 → 空数组（不出空卡）。 */
export function unionCloudModelIds(p: CloudProvider, models: CloudModel[]): string[] {
  const ids: string[] = [];
  const seen: Record<string, 1> = Object.create(null);
  const push = (id: string | undefined) => {
    if (id && !seen[id]) {
      seen[id] = 1;
      ids.push(id);
    }
  };
  for (const id of p.enabled_models ?? []) push(id);
  for (const s of p.model_specs ?? []) {
    const id = (s && (s as CloudModelSpec).id) || (s as unknown as string);
    push(id);
  }
  const prefix = p.name + "/";
  for (const m of models) {
    const key = (m.provider || "") + "/" + (m.model_id || m.id || "");
    if (key.startsWith(prefix)) push(key.slice(prefix.length));
  }
  return ids;
}

/** legacy aliasOf：aliases 反查该模型的调用别名（无 → ''）。 */
export function aliasOf(p: CloudProvider, mid: string): string {
  const aliases = p.aliases || {};
  for (const a of Object.keys(aliases)) {
    if (aliases[a] === mid) return a;
  }
  return "";
}

/** legacy 云端测试结果条归类（renderTestResult 同款）：model_unavailable 归
 * 警告（连接与鉴权正常，仅该模型不在套餐）。 */
export type CloudTestClass = "ok" | "warn" | "fail";

export function classifyCloudTest(r: CloudTestVerdict): {
  cls: CloudTestClass;
  text: string;
} {
  if (!r.ok) return { cls: "fail", text: r.error || "连接失败" };
  const st = (r.data && (r.data as Record<string, unknown>).status) || "";
  if (r.pass) {
    return { cls: "ok", text: (r.data?.message as string) || "连接正常" };
  }
  if (st === "model_unavailable") {
    return {
      cls: "warn",
      text: (r.data?.message as string) || "探测模型不在套餐内（连接与鉴权正常）",
    };
  }
  return { cls: "fail", text: (r.data?.message as string) || "连接失败" };
}

/** 请求失败 → 人话（面板 catch 分支共用；apiErrorMessage 转发）。 */
export { apiErrorMessage };

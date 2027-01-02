/** AF 网关引擎生命周期类型化客户端（③-2；契约源 = AF gateway
 * GET /admin/engines、GET /api/engines、GET /api/gpu、
 * POST /admin/engines/<id>/<action>、POST /admin/engines/switch）。
 * 动作 verdict 沿用 upstreams PUT 四态形（ok/conflict/invalid/failed）：
 * 409 → conflict、400 → invalid、其他非 2xx/网络异常 → failed，不静默重试。 */
import { apiFetch } from "../client";
import type { ModelDirRow } from "./upstreams";

export interface EngineSpec {
  type: string;
  models: string[];
  port: number;
  gpu_role: "exclusive" | "shared" | "none";
  launch: { argv: string[]; env?: Record<string, string> };
  ready_timeout?: number;
  sleep?: { enabled: boolean };
  api_key?: string;
  /** S4（R-O5-3）：结构化推理参数——两键齐备、正 int；docker 形态不消费
   * （惰性字段，工作台编辑禁用）。 */
  params?: { ctx_size?: number; batch_size?: number };
  /** O3（D7②）：空闲自动释放秒数（owned 引擎 reaper 扫描）。 */
  idle_timeout_s?: number;
  /** anthropic /v1/messages verbatim 直通开关。 */
  anthropic_native?: boolean;
  /** 0.1.71 G4：openai /v1/chat/completions 原生直通开关（与 anthropic_native 同开双直通）。 */
  openai_native?: boolean;
  /** 0.1.72 P2：受管适配器类型。 */
  managed_adapter?: "llama_cpp_metal" | "atlasinfer";
  /** 0.1.73 P3：本地引擎任务类型（缺省按 llm；非 llm 不得纳入模型池）。 */
  task?: string;
  /** 0.1.86：是否显式纳入模型池管理（供多 Coding Agent 编排；默认 false，配置与运行态分离）。 */
  pool_managed?: boolean;
  /** 0.1.79：AtlasInfer 典配来源元数据（只读展示用，含 PR #271 防漂移字段）。 */
  preset_meta?: {
    preset_id?: string;
    active_preset_id?: string;
    last_verified_preset_id?: string | null;
    preset_fingerprint?: string;
    available_presets?: string[];
    scenario?: string;
    catalog_schema_version?: number;
    engine_version?: string;
  };
  /** docker 形态镜像（af-synthetic/ 前缀 = 合成保留命名空间）。 */
  image?: string;
}

export interface EnginesConfigView {
  revision: number;
  engines: Record<string, EngineSpec>;
}

export interface EngineRuntime {
  type: string;
  models: string[];
  port: number;
  gpu_role: "exclusive" | "shared" | "none";
  ownership: "owned" | "foreign" | "stopped" | "unknown";
  pid: number | null;
  health: "healthy" | "starting" | "unreachable" | null;
  error: boolean;
  sleep_supported: boolean;
  sleeping: boolean;
  /** Q04 D2：接管证据三值（服务端真值——unknown=升级前存量不假报） */
  spec_match?: "match" | "drift" | "unknown";
  /** 0.1.72 P2：模型级 served_name 就绪证据（matched/mismatch/unverifiable）。 */
  model_evidence?: {
    state: "matched" | "mismatch" | "unverifiable";
    served_name?: string | null;
    served_models?: string[];
    observed_at?: string;
    reason?: string;
  };
  /** 0.1.72 P2：AtlasInfer 管理口独立健康态（降级不影响数据面）。 */
  admin_plane?: {
    state: "ok" | "degraded" | "unconfigured";
    port?: number | null;
    engine_version?: string | null;
    runtime_state?: string | null;
  };
  /** 0.1.72 P2：Mac Metal 层卸载证据。 */
  metal_evidence?: {
    verified: boolean;
    device?: string | null;
    offloaded_layers?: number | null;
    total_layers?: number | null;
  };
}

export interface EnginesRuntimeView {
  engines: Record<string, EngineRuntime>;
  switch_target: string | null;
}

export interface GpuView {
  mode: "idle" | "exclusive" | "shared";
  exclusive: string[];
  shared: string[];
  source: string;
  vram_used_mb: number | null;
  vram_total_mb: number | null;
  util_pct: number | null;
  external_hint?: boolean;
}

/** 宿主双硬件画像（块9 O3 S1 并入 /api/gpu 的 host 键；device.host_profile 形）：
 * darwin-arm64 = chip + 统一内存分段；linux = gpus 数组；降级 = state unknown。 */
export interface HostGpuRow {
  name: string;
  used_mb: number;
  total_mb: number;
  util_pct: number;
}

export interface HostProfile {
  source: string;
  state: "ok" | "unknown";
  chip?: string;
  mem_total_bytes?: number;
  mem_used_bytes?: number;
  inference_budget_bytes?: number;
  gpus?: HostGpuRow[];
  external_hint?: boolean;
}

export type EngineActionName = "start" | "stop" | "restart" | "sleep" | "wake" | "adopt";  // Q04 D1 增 restart

export type EngineActionVerdict =
  | { ok: true; result: Record<string, unknown> }
  | { ok: false; kind: "conflict"; error: string; detail: string | null }
  | { ok: false; kind: "invalid"; error: string; issues: string[] }
  | { ok: false; kind: "failed"; status: number; message: string };

export async function fetchEnginesConfig(): Promise<EnginesConfigView> {
  const { data } = await apiFetch<EnginesConfigView>("/admin/engines");
  return data;
}

export async function fetchEnginesRuntime(): Promise<EnginesRuntimeView> {
  const { data } = await apiFetch<EnginesRuntimeView>("/api/engines");
  return data;
}

export async function fetchGpuView(): Promise<GpuView & { host?: HostProfile }> {
  const { data } = await apiFetch<GpuView & { host?: HostProfile }>("/api/gpu");
  return data;
}

async function actionVerdict(res: Response): Promise<EngineActionVerdict> {
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (res.status === 409) {
    return {
      ok: false,
      kind: "conflict",
      error: typeof body?.error === "string" ? body.error : "conflict",
      detail: typeof body?.detail === "string" ? body.detail : null,
    };
  }
  if (res.status === 400) {
    return {
      ok: false,
      kind: "invalid",
      error: typeof body?.error === "string" ? body.error : "invalid_config",
      issues: Array.isArray(body?.issues) ? body.issues.map(String) : [],
    };
  }
  if (!res.ok) {
    return {
      ok: false,
      kind: "failed",
      status: res.status,
      message: typeof body?.error === "string"
        ? body.error
        : res.statusText || `HTTP ${res.status}`,
    };
  }
  return { ok: true, result: (body ?? {}) as Record<string, unknown> };
}

/** 引擎生命周期动作：POST /admin/engines/<id>/<action>（无请求体）。 */
export async function engineAction(id: string, action: EngineActionName): Promise<EngineActionVerdict> {
  let res: Response;
  try {
    res = await fetch(`/admin/engines/${encodeURIComponent(id)}/${action}`, { method: "POST" });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  return actionVerdict(res);
}

/** 引擎切换（exclusive 换血 / idle 逃生）：POST /admin/engines/switch。 */
export async function switchEngine(target: string): Promise<EngineActionVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/engines/switch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target }),
    });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  return actionVerdict(res);
}

/** 运维：一致性校准（POST /admin/ops/reconcile，R8 仅 AF 自有域）。 */
export async function opsReconcile(): Promise<EngineActionVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/ops/reconcile", { method: "POST" });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  return actionVerdict(res);
}

/** 运维：重置引擎域（POST /admin/ops/reset；降级语义 = 停全部自有引擎 + 清账本，
 * 不含 CUDA 清理——R8）。 */
export async function opsReset(): Promise<EngineActionVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/ops/reset", { method: "POST" });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  return actionVerdict(res);
}

/** 0.1.74 P4（L04）：Linux AtlasInfer 只读 9 字段 RSI 诊断白名单。 */
export interface RsiDiagnostics {
  deployment_id: string;
  runtime_generation: number | null;
  observed_at: string;
  collection_state: "ok" | "degraded" | "unavailable" | "stale_generation" | "ineligible";
  reason_code: string | null;
  engine_version: string | null;
  runtime_state: string | null;
  served_model: string | null;
  queue_depth: number | null;
}

export async function fetchEngineRsi(id: string): Promise<RsiDiagnostics> {
  const { data } = await apiFetch<RsiDiagnostics>(`/admin/diagnostics/rsi/${encodeURIComponent(id)}`);
  return data;
}

/** 引擎配置 → 模型目录投影：模型/来源(source=engine)/标识(engine id)/host。
 * host = 127.0.0.1:port（引擎固定本机监听）。 */
export function aggregateEngineModels(view: EnginesConfigView): ModelDirRow[] {
  const rows: ModelDirRow[] = [];
  for (const [id, spec] of Object.entries(view.engines ?? {})) {
    for (const model of spec.models ?? []) {
      rows.push({ model, source: "engine", origin: id, host: `127.0.0.1:${spec.port}` });
    }
  }
  return rows;
}

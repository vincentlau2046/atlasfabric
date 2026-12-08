/** AF 网关上游类型化客户端（0.1.9 C；契约源 = AF gateway /admin/profiles +
 * /admin/bindings 分层 CAS + GET /api/status upstreams_health）。A1 分层后
 * 旧单域 /admin/upstreams 端点已移除，本客户端改为两域读合 + 分域 CAS 写。
 * CAS verdict 吸收 model-pools 客户端语义（409 → 冲突态、400 invalid_config
 * → 业务错 issues、其他 HTTP → failed），不静默覆盖、不自动重试。
 * 凭据：write-only key 字段仅出现在 PUT 请求体（A2 同则），GET 永不返回明文。 */
import { apiFetch } from "../client";

export interface IngressSpec {
  openai: boolean;
  anthropic: boolean;
}

export interface ProfileSpec {
  kind: "cloud" | "engine";
  models: string[];
  credential_ref: string | null;
  ingress: IngressSpec;
  enabled: boolean;
  source: "builtin" | "if-import" | "user";
  note: string;
  /** write-only：PUT 时可携明文（缺省=保持现值），GET 永不返回 */
  key?: string;
}

export interface BindingSpec {
  openai_base_url: string;
  anthropic_base_url?: string;
  host_scope: string;
}

export interface ProfilesView {
  revision: number;
  profiles: Record<string, ProfileSpec>;
}

export interface BindingsView {
  revision: number;
  bindings: Record<string, BindingSpec>;
}

/** /api/status upstreams_health 行（探测态，Task 5 语义） */
export type UpstreamHealthState = "ok" | "down" | "unbound" | "disabled";

/** 页面上游表一行：profiles ∘ bindings 合并投影（凭据只显有无） */
export interface UpstreamRow {
  id: string;
  /** bindings.openai_base_url（未绑定 null） */
  base_url: string | null;
  /** 双端点直通端点（未声明 null） */
  anthropic_base_url: string | null;
  models: string[];
  enabled: boolean;
  ingress: IngressSpec;
  kind: ProfileSpec["kind"];
  source: ProfileSpec["source"];
  note: string;
  /** credential_ref != null（明文永不出 GET） */
  has_credential: boolean;
}

export type PutVerdict =
  | { ok: true; revision: number }
  | { ok: false; kind: "conflict"; current_revision: number | null }
  | { ok: false; kind: "invalid"; issues: string[] }
  | { ok: false; kind: "failed"; status: number; message: string };

async function putCas(path: string, entries: unknown, expectedRevision: number): Promise<PutVerdict> {
  let res: Response;
  try {
    res = await fetch(path, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, [path === "/admin/profiles" ? "profiles" : "bindings"]: entries }),
    });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (res.status === 409) {
    return {
      ok: false,
      kind: "conflict",
      current_revision: typeof body?.current_revision === "number" ? body.current_revision : null,
    };
  }
  if (res.status === 400) {
    const issues = Array.isArray(body?.issues) ? body.issues.map(String) : [];
    return { ok: false, kind: "invalid", issues };
  }
  if (!res.ok) {
    return {
      ok: false,
      kind: "failed",
      status: res.status,
      message: res.statusText || `HTTP ${res.status}`,
    };
  }
  const revision = typeof body?.revision === "number" ? body.revision : null;
  return revision != null ? { ok: true, revision } : { ok: false, kind: "failed", status: res.status, message: "响应缺 revision" };
}

/** profiles 全集 CAS 写入（AF PUT 为整份替换语义；并发冲突由 409 显式呈现） */
export async function putProfiles(profiles: Record<string, ProfileSpec>, expectedRevision: number): Promise<PutVerdict> {
  return putCas("/admin/profiles", profiles, expectedRevision);
}

/** bindings 全集 CAS 写入 */
export async function putBindings(bindings: Record<string, BindingSpec>, expectedRevision: number): Promise<PutVerdict> {
  return putCas("/admin/bindings", bindings, expectedRevision);
}

function asRecord(v: unknown): Record<string, Record<string, unknown>> {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, Record<string, unknown>>) : {};
}

/** 两域读取 + 合并行（调用方拿 revision 做分域 CAS 写） */
export async function fetchUpstreamsLayered(): Promise<{
  profilesView: ProfilesView;
  bindingsView: BindingsView;
  rows: UpstreamRow[];
}> {
  const [{ data: profilesView }, { data: bindingsView }] = await Promise.all([
    apiFetch<ProfilesView>("/admin/profiles"),
    apiFetch<BindingsView>("/admin/bindings"),
  ]);
  const profiles = asRecord(profilesView?.profiles);
  const bindings = asRecord(bindingsView?.bindings);
  const rows: UpstreamRow[] = Object.entries(profiles).map(([id, spec]) => {
    const bnd = bindings[id] ?? {};
    const ingress = spec.ingress && typeof spec.ingress === "object" ? (spec.ingress as IngressSpec) : { openai: false, anthropic: false };
    return {
      id,
      base_url: typeof bnd.openai_base_url === "string" && bnd.openai_base_url ? bnd.openai_base_url : null,
      anthropic_base_url:
        typeof bnd.anthropic_base_url === "string" && bnd.anthropic_base_url ? bnd.anthropic_base_url : null,
      models: Array.isArray(spec.models) ? spec.models.filter((m): m is string => typeof m === "string") : [],
      enabled: spec.enabled === true,
      ingress: { openai: ingress.openai === true, anthropic: ingress.anthropic === true },
      kind: spec.kind === "engine" ? "engine" : "cloud",
      source: spec.source === "if-import" ? "if-import" : spec.source === "builtin" ? "builtin" : "user",
      note: typeof spec.note === "string" ? spec.note : "",
      has_credential: typeof spec.credential_ref === "string" && spec.credential_ref.length > 0,
    };
  });
  return { profilesView, bindingsView, rows };
}

export interface ModelDirRow {
  model: string;
  /** 目录来源种类：upstream=云/远端上游；engine=AF 自管引擎（③-2 起并入目录） */
  source: "engine" | "upstream";
  /** 来源标识：upstream id 或 engine id */
  origin: string;
  host: string;
}

/** 上游行 → 模型目录投影：模型/来源/source/host（base_url 去协议；未绑定 host 空）。
 * 多上游声明同一模型各保留一行（路由去重是网关语义，目录如实呈现）。 */
export function aggregateModels(rows: UpstreamRow[]): ModelDirRow[] {
  const out: ModelDirRow[] = [];
  for (const row of rows) {
    let host = row.base_url ?? "";
    if (row.base_url) {
      try {
        host = new URL(row.base_url).host;
      } catch {
        /* 非法 URL 保留原文（防御性：AF 校验已保证 http(s) 前缀） */
      }
    }
    for (const model of row.models ?? []) {
      out.push({ model, source: "upstream", origin: row.id, host });
    }
  }
  return out;
}

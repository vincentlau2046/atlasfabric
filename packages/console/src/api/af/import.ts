/** AF 网关显式导入类型化客户端（0.1.6 Task 3；契约源 = AF gateway
 * POST /admin/import/preview | /admin/import/apply）。
 * 语义（delivery §5）：只读预览（响应无密钥值）→ 确认写入 upstreams；
 * 409 冲突清单显式呈现、不自动重试，覆盖须用户显式 overwrite；引擎模型冲突
 * fail-closed 不可旁路；keys 域绝不写入（IF security.db 仅存 digest）。 */
import { apiFetch } from "../client";

export interface ImportUpstreamRow {
  name: string;
  base_url: string;
  models: string[];
  has_key: boolean;
  /** B 导入分类决策字段（终审 I15：确认表显式呈现，网关 0.1.9 B 已发） */
  category?: "engine" | "cloud";
  enabled?: boolean;
  ingress_anthropic?: boolean;
  anthropic_mode?: "passthrough" | "bridge";
  anthropic_base_url?: string | null;
}

export interface ImportKeysInfo {
  count: number;
  migratable: boolean;
  note: string;
}

export interface ImportConflict {
  name: string;
  kind: "upstream" | "engine";
  reason: string;
}

export interface ImportInvalid {
  name: string;
  reason: string;
}

export interface ImportPreview {
  source_fingerprint: string;
  upstreams: ImportUpstreamRow[];
  keys: ImportKeysInfo;
  conflicts: ImportConflict[];
  unparseable: Array<{ file: string; error: string }>;
  /** 无效 provider（无 base/无模型/引用不可解析）——apply 拒写（fail-closed） */
  invalid?: ImportInvalid[];
  /** IF 侧 enabled:false 如实跳过（不在 AF 激活） */
  skipped?: ImportInvalid[];
}

export type ApplyVerdict =
  | { ok: true; status: "applied" | "noop"; imported: string[]; skipped: string[] }
  | { ok: false; kind: "conflict"; conflicts: ImportConflict[] }
  | { ok: false; kind: "invalid_source"; message: string }
  | { ok: false; kind: "failed"; status: number; message: string };

/** 0.1.8 ④：导入域——config=upstreams 配置域；observability=观测数据
 * 聚合台账（metadata-only，不搬原始行）；packs=已装能力包清单（不搬权重、
 * 不写引擎/密钥）。域缺省 config（网关同缺省，兼容旧载荷）。 */
export type ImportDomain = "config" | "observability" | "packs";

/** 观测数据域预览：聚合摘要 + 密钥元数据（security.count/migratable）；
 * partial 列出网关读取时降级的源成员。对齐 importer.preview_observability。
 * request_log 可空（token-stats-only 源合法；网关 partial 会注明缺席）。 */
export interface ImportObservabilityPreview {
  source_fingerprint: string;
  request_log: {
    rows: number;
    first_ts: string | null;
    last_ts: string | null;
    truncated: boolean;
    models: Array<{ model: string; requests: number; tokens_in: number; tokens_in_cached: number; tokens_out: number }>;
  } | null;
  power: { device_rows: number; gpu_rows: number; first_ts: string | null; last_ts: string | null } | null;
  token_stats: { sources: string[]; days: number } | null;
  security: { count: number; migratable: boolean; note: string; present: boolean };
  partial: string[];
  previous: { status: string } | null;
}

/** 已装能力包域预览：包清单（状态徽章）+ AF catalog 比对 guidance。 */
export interface ImportPacksPreview {
  source_fingerprint: string;
  packs: Array<{
    pack_id: string;
    pack_version: string | null;
    status: string;
    stage: string | null;
    installed_at: string | null;
    gpu_devices: number[] | null;
    error: string | null;
  }>;
  catalog_match: Array<{ pack_id: string; in_af_catalog: boolean; guidance: string }>;
  previous: { status: string } | null;
}

function domainField(domain: ImportDomain): Record<string, string> {
  // config 域不携带 domain 字段：载荷与 0.1.6 完全一致（兼容 + 断言稳定）
  return domain === "config" ? {} : { domain };
}

/** 只读预览：候选 upstream（无密钥值）+ keys 元数据 + 冲突 + 不可解析清单。 */
export function previewImport(sourcePath: string, domain: ImportDomain = "config") {
  return apiFetch<ImportPreview>("/admin/import/preview", {
    method: "POST",
    json: { source_path: sourcePath, ...domainField(domain) },
  }).then(({ data }) => data);
}

/** 确认导入：恒带 confirmed:true（网关对缺省确认 400 拒绝）；
 * overwrite 只由用户在看到冲突清单后显式触发（UI 不自动重试）；
 * expectedFingerprint 绑定预览时的源现状（I7）：不符网关 400 拒写。
 * observability/packs 域无冲突语义（overwrite 无效），imported/skipped 恒空。 */
export async function applyImport(
  sourcePath: string,
  overwrite: boolean,
  expectedFingerprint?: string,
  domain: ImportDomain = "config",
  sourceHost?: string,
): Promise<ApplyVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/import/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source_path: sourcePath,
        confirmed: true,
        overwrite,
        ...(expectedFingerprint ? { expected_fingerprint: expectedFingerprint } : {}),
        // 终审 I15：操作者声明来源机器（快照无主机名，引擎条目 note 标注用）；
        // 留空不携带该字段（不伪造来源）
        ...(sourceHost ? { source_host: sourceHost } : {}),
        ...domainField(domain),
      }),
    });
  } catch (e) {
    return { ok: false, kind: "failed", status: 0, message: e instanceof Error ? e.message : String(e) };
  }
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (res.status === 409) {
    const conflicts = Array.isArray(body?.conflicts) ? (body.conflicts as ImportConflict[]) : [];
    return { ok: false, kind: "conflict", conflicts };
  }
  if (res.status === 400) {
    const err = typeof body?.error === "string" ? body.error : "invalid_import_source";
    return {
      ok: false,
      kind: "invalid_source",
      message: typeof body?.detail === "string" ? body.detail : err,
    };
  }
  if (!res.ok) {
    return { ok: false, kind: "failed", status: res.status, message: res.statusText || `HTTP ${res.status}` };
  }
  const status = body?.status === "noop" ? "noop" : "applied";
  const imported = Array.isArray(body?.imported_upstreams) ? body.imported_upstreams.map(String) : [];
  const skipped = Array.isArray(body?.skipped) ? body.skipped.map(String) : [];
  return { ok: true, status, imported, skipped };
}

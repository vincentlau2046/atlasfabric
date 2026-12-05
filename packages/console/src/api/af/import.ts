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

/** 只读预览：候选 upstream（无密钥值）+ keys 元数据 + 冲突 + 不可解析清单。 */
export function previewImport(sourcePath: string) {
  return apiFetch<ImportPreview>("/admin/import/preview", {
    method: "POST",
    json: { source_path: sourcePath },
  }).then(({ data }) => data);
}

/** 确认导入：恒带 confirmed:true（网关对缺省确认 400 拒绝）；
 * overwrite 只由用户在看到冲突清单后显式触发（UI 不自动重试）；
 * expectedFingerprint 绑定预览时的源现状（I7）：不符网关 400 拒写。 */
export async function applyImport(
  sourcePath: string,
  overwrite: boolean,
  expectedFingerprint?: string,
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

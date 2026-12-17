// Q09 T2（0.1.44 工单 39cc）：配置备份/差异/恢复类型化客户端。
// 契约源 = docs/architecture/af-native-api-contract.md /admin/config 族；
// 零明文面（export 只出脱敏形——profiles 明文可携/bindings 形状/指纹）。
import { apiFetch } from "./client";

export interface ConfigExport {
  atlasfabric_export: number;
  version: string;
  profiles: Record<string, unknown>;
  bindings: Record<string, { fields: string[]; host_scope?: string }>;
  keys: { id: string; digest: string; enabled?: boolean }[];
  secrets: Record<string, string>;
  [k: string]: unknown;
}

export async function fetchConfigExport(): Promise<ConfigExport> {
  const { data } = await apiFetch<ConfigExport>("/admin/config/export");
  return data;
}

export async function postConfigDiff(local: ConfigExport, other: ConfigExport): Promise<{ diff: string[] }> {
  const { data } = await apiFetch<{ diff: string[] }>("/admin/config/diff", {
    method: "POST",
    json: { local, other },
  });
  return data;
}

export interface ConfigSnapshot {
  name: string;
  created_at?: string | null;
  revisions?: Record<string, number | null> | null;
  files: string[];
}

export async function fetchConfigSnapshots(): Promise<{ snapshots: ConfigSnapshot[] }> {
  const { data } = await apiFetch<{ snapshots: ConfigSnapshot[] }>("/admin/config/snapshots");
  return data;
}

export type ConfigRestoreVerdict =
  | { ok: true; restored: true; restored_domains: string[]; note: string }
  | { ok: false; kind: "conflict"; conflict: Record<string, { current: number; expected: number }> }
  | { ok: false; kind: "no-such" }
  | { ok: false; kind: "failed"; status: number; message: string };

/** CAS 恢复：expected=快照清单里该份的域 revision 摘要——current 不一致
 * → 409 语义（conflict 逐域 current/expected），不落盘。 */
export async function postConfigRestore(
  snapshot: string,
  expected: Record<string, number>,
): Promise<ConfigRestoreVerdict> {
  try {
    const { data } = await apiFetch<{ restored: boolean; restored_domains?: string[]; note?: string }>(
      "/admin/config/restore", { method: "POST", json: { snapshot, expected } });
    return {
      ok: true, restored: true,
      restored_domains: data.restored_domains ?? [],
      note: data.note ?? "",
    };
  } catch (e) {
    const status = (e as { status?: number }).status ?? 0;
    const raw = (e as { body?: string }).body ?? "";
    if (status === 404) return { ok: false, kind: "no-such" };
    if (status === 409) {
      let conflict: Record<string, { current: number; expected: number }> = {};
      try {
        const parsed = JSON.parse(raw) as { conflict?: Record<string, { current: number; expected: number }> };
        conflict = parsed.conflict ?? {};
      } catch { /* 如实体缺失 → 空 conflict 面 */ }
      return { ok: false, kind: "conflict", conflict };
    }
    return { ok: false, kind: "failed", status, message: raw.slice(0, 160) || `HTTP ${status}` };
  }
}

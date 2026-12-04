/** AF 网关访问密钥客户端（③-1；契约源 = AF gateway /admin/keys GET/PUT CAS）。
 * verdict 与 upstreams 同形；maskKey 供 UI 掩码——完整 key 值绝不渲染。 */
import { apiFetch } from "../client";

export interface KeyEntry {
  id: string;
  key: string;
}

export interface KeysView {
  revision: number;
  keys: KeyEntry[];
}

export type PutVerdict =
  | { ok: true; revision: number }
  | { ok: false; kind: "conflict"; current_revision: number | null }
  | { ok: false; kind: "invalid"; issues: string[] }
  | { ok: false; kind: "failed"; status: number; message: string };

export async function fetchKeysView(): Promise<KeysView> {
  const { data } = await apiFetch<KeysView>("/admin/keys");
  return data;
}

export async function putKeys(view: KeysView, expectedRevision: number): Promise<PutVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/keys", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, keys: view.keys }),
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
    return { ok: false, kind: "failed", status: res.status, message: res.statusText || `HTTP ${res.status}` };
  }
  const revision = typeof body?.revision === "number" ? body.revision : null;
  return revision != null ? { ok: true, revision } : { ok: false, kind: "failed", status: res.status, message: "响应缺 revision" };
}

/** 掩码：仅显示 sk- 前缀与末 4 位；过短值只显示 sk-…。 */
export function maskKey(key: string): string {
  if (key.length <= 8) return "sk-…";
  return `sk-…${key.slice(-4)}`;
}

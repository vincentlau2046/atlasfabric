/** AF 网关 upstreams 类型化客户端（③-1；契约源 = AF gateway /admin/upstreams
 * GET/PUT CAS）。CAS verdict 吸收 model-pools 客户端语义（409 → 冲突态、
 * 400 invalid_config → 业务错 issues、其他 HTTP → failed），不静默覆盖、
 * 不自动重试。 */
import { apiFetch } from "../client";

export interface UpstreamSpec {
  base_url: string;
  api_key: string;
  models: string[];
}

export interface UpstreamsView {
  revision: number;
  upstreams: Record<string, UpstreamSpec>;
}

export type PutVerdict =
  | { ok: true; revision: number }
  | { ok: false; kind: "conflict"; current_revision: number | null }
  | { ok: false; kind: "invalid"; issues: string[] }
  | { ok: false; kind: "failed"; status: number; message: string };

/** 全集 CAS 写入：调用方负责 GET 读最新 → 合并 → 传整份 view + expected_revision
 * （AF PUT 为整份替换语义；并发冲突由 409 显式呈现，绝不静默覆盖）。 */
export async function putUpstreams(view: UpstreamsView, expectedRevision: number): Promise<PutVerdict> {
  let res: Response;
  try {
    res = await fetch("/admin/upstreams", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ expected_revision: expectedRevision, upstreams: view.upstreams }),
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

export async function fetchUpstreamsView(): Promise<UpstreamsView> {
  const { data } = await apiFetch<UpstreamsView>("/admin/upstreams");
  return data;
}

export interface ModelDirRow {
  model: string;
  /** 目录来源种类：upstream=云/远端上游；engine=AF 自管引擎（③-2 起并入目录） */
  source: "engine" | "upstream";
  /** 来源标识：upstream id 或 engine id */
  origin: string;
  host: string;
}

/** upstreams → 模型目录投影：模型/来源/source/host（base_url 去协议）。
 * 多上游声明同一模型各保留一行（路由去重是网关语义，目录如实呈现）。 */
export function aggregateModels(view: UpstreamsView): ModelDirRow[] {
  const rows: ModelDirRow[] = [];
  for (const [id, spec] of Object.entries(view.upstreams ?? {})) {
    let host = spec.base_url ?? "";
    try {
      host = new URL(spec.base_url).host;
    } catch {
      /* 非法 URL 保留原文（防御性：AF 校验已保证 http(s) 前缀） */
    }
    for (const model of spec.models ?? []) {
      rows.push({ model, source: "upstream", origin: id, host });
    }
  }
  return rows;
}

/** /admin/deploy/* + /deploy + /pull + /local-models 类型化客户端
 * （P2 槽位4；契约源 = InferFabric api-spec/openapi.yaml 部署向导段）。
 *
 * 契约要点：向导端点错误形态 = {error, code?, choices?}（select_file
 * 变体选择）；/deploy 与 /pull 逻辑失败经 HTTP 200 {status:"error"}
 * 返回——本模块不判 status、不抛，消费方（DeployPanel）判定。
 * 写操作失败不自动重试（消费方职责）。 */
import { apiFetch, ApiError } from "./client";
import type { components } from "./schema";

export type DeployOptionsResponse = components["schemas"]["DeployOptionsResponse"];
export type DeploySearchResponse = components["schemas"]["DeploySearchResponse"];
export type DeployDownloadResponse = components["schemas"]["DeployDownloadResponse"];
export type DeployDownloadStatusResponse = components["schemas"]["DeployDownloadStatusResponse"];
export type SetAutostartResponse = components["schemas"]["SetAutostartResponse"];
export type DeployResponse = components["schemas"]["DeployResponse"];
export type PullResponse = components["schemas"]["PullResponse"];
export type LocalModelsResponse = components["schemas"]["LocalModelsResponse"];
export type DeployEngineOption = components["schemas"]["DeployEngineOption"];
export type DeploySearchModel = components["schemas"]["DeploySearchModel"];

export async function fetchDeployOptions(): Promise<DeployOptionsResponse> {
  const { data } = await apiFetch<DeployOptionsResponse>("/admin/deploy/options");
  return data;
}

export async function searchDeployModels(q: string, page = 1): Promise<DeploySearchResponse> {
  const { data } = await apiFetch<DeploySearchResponse>(
    `/admin/deploy/search?q=${encodeURIComponent(q)}&page=${page}`,
  );
  return data;
}

export interface DeployDownloadInput {
  modelId: string;
  path?: string;
}

export function startDeployDownload(input: DeployDownloadInput): Promise<DeployDownloadResponse> {
  const body: Record<string, string> = { model_id: input.modelId };
  if (input.path) body.path = input.path;
  return apiFetch<DeployDownloadResponse>("/admin/deploy/download", {
    method: "POST",
    json: body,
  }).then(({ data }) => data);
}

export async function fetchDeployDownloadStatus(
  downloadId: string,
): Promise<DeployDownloadStatusResponse> {
  const { data } = await apiFetch<DeployDownloadStatusResponse>(
    `/admin/deploy/download/status?download_id=${encodeURIComponent(downloadId)}`,
  );
  return data;
}

export function setModelAutostart(input: {
  name: string;
  enabled: boolean;
}): Promise<SetAutostartResponse> {
  return apiFetch<SetAutostartResponse>("/admin/models/set-autostart", {
    method: "POST",
    json: { name: input.name, enabled: input.enabled },
  }).then(({ data }) => data);
}

export async function fetchLocalModels(): Promise<LocalModelsResponse> {
  const { data } = await apiFetch<LocalModelsResponse>("/local-models");
  return data;
}

/** POST /deploy {name, type} — 后端逻辑失败也是 HTTP 200，调用方判 status。 */
export function deployModel(input: { name: string; type: string }): Promise<DeployResponse> {
  return apiFetch<DeployResponse>("/deploy", {
    method: "POST",
    json: { name: input.name, type: input.type },
  }).then(({ data }) => data);
}

/** POST /pull {name, framework} — 同上，status=pulled 才是成功。 */
export function pullModel(input: { name: string; framework: string }): Promise<PullResponse> {
  return apiFetch<PullResponse>("/pull", {
    method: "POST",
    json: { name: input.name, framework: input.framework },
  }).then(({ data }) => data);
}

/** 向导错误形态 {error, code?, choices?} 结构化透出（legacy wizard.js _fetch
 * 回调签名等价：err.message / err.code / err.choices）。install 的 legacy 流
 * （{name, type}，400 失败）载荷是 {status:"error", message}——error 优先、
 * message 兜底，与 legacy `j.error || j.message` 同序。 */
export interface WizardErrorInfo {
  message: string;
  code?: string;
  choices?: string[];
}

export function wizardErrorInfo(err: unknown): WizardErrorInfo {
  if (!(err instanceof ApiError)) {
    const e = err as Error;
    return { message: e?.message ? String(e.message) : String(err) };
  }
  let parsed: Record<string, unknown> | null = null;
  try {
    const raw = JSON.parse(err.body ?? "") as unknown;
    if (raw !== null && typeof raw === "object") parsed = raw as Record<string, unknown>;
  } catch { /* 非 JSON body：回退原文 */ }
  const message = (parsed && typeof parsed.error === "string" && parsed.error)
    || (parsed && typeof parsed.message === "string" && parsed.message)
    || (parsed ? `HTTP ${err.status}` : err.message.replace(/^API \d+:\s*/, ""));
  const info: WizardErrorInfo = { message };
  if (parsed) {
    if (typeof parsed.code === "string" && parsed.code) info.code = parsed.code;
    if (Array.isArray(parsed.choices)) info.choices = parsed.choices as string[];
  }
  return info;
}

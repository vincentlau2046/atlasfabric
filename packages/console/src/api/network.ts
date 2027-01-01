/** Phase 6 N4（T-30）：企业代理管理与诊断 API 契约客户端（/admin/network*）。 */
import { apiFetch } from "./client";

export type GlobalProxyMode = "direct" | "environment" | "manual";
export type ProviderProxyMode = "inherit" | "direct" | "environment" | "manual";
export type CredentialAction = "keep" | "replace" | "clear";

export interface NetworkSavedConfig {
  mode: GlobalProxyMode | "invalid";
  http: string | null;
  https: string | null;
  no_proxy: string[];
  ca_bundle: string | null;
  credential_set: boolean;
  credential_id: string | null;
  providers: Record<string, { proxy_mode: ProviderProxyMode }>;
}

export interface NetworkRuntimeState {
  egress_stage: string;
  effective_mode: string;
  mode_source: string;
  overridden_by: "cli" | "env" | null;
  cli_proxy_mode: string | null;
  env_snapshot: {
    proxy_mode: string | null;
    http_proxy: string | null;
    https_proxy: string | null;
    all_proxy: string | null;
    no_proxy_set: boolean;
    wildcard_bypass: boolean;
  };
  restart_required: boolean;
  scope_note: string;
}

export interface NetworkStatus {
  schema_version: number;
  revision: number;
  config_exists: boolean;
  config_valid: boolean;
  error_code: string | null;
  saved: NetworkSavedConfig;
  runtime: NetworkRuntimeState;
  available_ca_bundles: string[];
  registered_providers: string[];
  warnings: string[];
}

export interface NetworkPutPayload {
  expected_revision: number;
  proxy: {
    mode: GlobalProxyMode;
    http?: string | null;
    https?: string | null;
    no_proxy?: string[];
    ca_bundle?: string | null;
  };
  providers: Record<string, { proxy_mode: ProviderProxyMode }>;
  credential_action: CredentialAction;
  credential_username?: string;
  credential_password?: string;
  confirm_wildcard_bypass?: boolean;
}

export interface NetworkPreviewResult {
  provider_id: string;
  protocol: string;
  target_scheme: string;
  route: "direct" | "proxy" | "blocked";
  mode: string;
  mode_source: string;
  endpoint_source: string | null;
  bypass_reason: string | null;
  reason: string;
  proxy_id: string | null;
  proxy_endpoint: string | null;
  revision: number;
  effective_generation: string;
  warnings: string[];
  side_effects: boolean;
}

export interface NetworkTestResult {
  ok: boolean;
  provider_id: string;
  route: "direct" | "proxy" | "blocked";
  proxy_id?: string | null;
  stage: string;
  reason: string;
  revision: number;
  duration_ms: number;
  stages: Record<string, string>;
  model_generation_called: boolean;
}

export async function fetchNetworkStatus(): Promise<NetworkStatus> {
  const { data } = await apiFetch<NetworkStatus>("/admin/network");
  return data;
}

export async function saveNetworkConfig(payload: NetworkPutPayload): Promise<NetworkStatus> {
  const { data } = await apiFetch<NetworkStatus>("/admin/network", {
    method: "PUT",
    json: payload,
  });
  return data;
}

export async function previewNetworkEgress(
  provider_id: string,
  candidate?: { proxy: NetworkPutPayload["proxy"]; providers: NetworkPutPayload["providers"] },
): Promise<NetworkPreviewResult> {
  const { data } = await apiFetch<NetworkPreviewResult>("/admin/network/preview", {
    method: "POST",
    json: candidate ? { provider_id, candidate } : { provider_id },
  });
  return data;
}

export async function testNetworkConnection(
  provider_id: string,
  expected_revision: number,
): Promise<NetworkTestResult> {
  const { data } = await apiFetch<NetworkTestResult>("/admin/network/test", {
    method: "POST",
    json: { provider_id, expected_revision, confirmed: true },
  });
  return data;
}

/** /admin/security/* 类型化客户端（P1b；契约源 = InferFabric api-spec/openapi.yaml）。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type SecurityStatus = components["schemas"]["SecurityStatusResponse"];
export type SecurityKeyEntry = components["schemas"]["SecurityKeyEntry"];
export type SecurityEnableResponse = components["schemas"]["SecurityEnableResponse"];
export type SecurityCreateKeyResponse = components["schemas"]["SecurityCreateKeyResponse"];
export type SecurityRevokeKeyResponse = components["schemas"]["SecurityRevokeKeyResponse"];

export async function fetchSecurityStatus(): Promise<SecurityStatus> {
  const { data } = await apiFetch<SecurityStatus>("/admin/security/status");
  return data;
}

export function enableSecurity(enforce: boolean, keyName?: string) {
  return apiFetch<SecurityEnableResponse>("/admin/security/enable", {
    method: "POST",
    json: { enforce, ...(keyName ? { key_name: keyName } : {}) },
  });
}

export function createSecurityKey(name?: string) {
  return apiFetch<SecurityCreateKeyResponse>("/admin/security/keys", {
    method: "POST",
    json: name ? { name } : {},
  });
}

export function revokeSecurityKey(id: string) {
  return apiFetch<SecurityRevokeKeyResponse>("/admin/security/keys/revoke", {
    method: "POST",
    json: { id },
  });
}

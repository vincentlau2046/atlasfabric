/** /admin/connect/* 类型化客户端（P2 槽位2；契约源 = InferFabric api-spec/openapi.yaml）。
 *
 * 安全契约（connect_handlers.py 对齐）：写回显式 confirmed:true + expected_revision
 * CAS（409=conflict 须重读重确认，绝不自动重试）；api_key 一次性明文——只经
 * 请求 body 透传，本模块不落任何存储/日志。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type ConnectClientStatus = components["schemas"]["ConnectClientStatus"];
export type ConnectStatusResponse = components["schemas"]["ConnectStatusResponse"];
export type ConnectClientState = ConnectClientStatus["state"];
export type ConnectTarget = ConnectClientStatus["target"];
export type ConnectClient = NonNullable<ConnectClientStatus["client"]>;

export async function fetchConnectStatus(): Promise<ConnectStatusResponse> {
  const { data } = await apiFetch<ConnectStatusResponse>("/admin/connect/status");
  return data;
}

export interface ConnectApplyInput {
  client: ConnectClient;
  expectedRevision: string;
  keyId: string;
  apiKey: string;
}

export function applyConnect(input: ConnectApplyInput) {
  return apiFetch<ConnectClientStatus>("/admin/connect/apply", {
    method: "POST",
    json: {
      client: input.client,
      expected_revision: input.expectedRevision,
      confirmed: true,
      key_id: input.keyId,
      api_key: input.apiKey,
    },
  });
}

export interface ConnectRollbackInput {
  client: ConnectClient;
  expectedRevision: string;
}

export function rollbackConnect(input: ConnectRollbackInput) {
  return apiFetch<ConnectClientStatus>("/admin/connect/rollback", {
    method: "POST",
    json: {
      client: input.client,
      expected_revision: input.expectedRevision,
      confirmed: true,
    },
  });
}

import { afterEach, describe, expect, it, vi } from "vitest";
import { applyConnect, fetchConnectStatus, rollbackConnect } from "./connect";

/* 契约源 = InferFabric api-spec/openapi.yaml /admin/connect/*（PR#156）：
 * 写回必须 expected_revision CAS + confirmed:true；apply 另需 key_id +
 * 一次性 api_key（snake_case 进 body，明文绝不入存储/日志）。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const STATUS = {
  clients: [
    { client: "claude", state: "managed", target: "this_gateway", revision: "r1" },
    { client: "codex", state: "unmanaged", target: "unset", revision: "r2" },
  ],
};

describe("/admin/connect/* 类型化客户端", () => {
  it("status：GET + 解析 clients", async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === "/admin/connect/status" ? jsonResponse(STATUS) : new Response(null, { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);
    const s = await fetchConnectStatus();
    expect(s.clients[0]?.client).toBe("claude");
    expect(s.clients[0]?.state).toBe("managed");
    expect(s.clients[1]?.revision).toBe("r2");
  });

  it("apply：POST {client, expected_revision, confirmed:true, key_id, api_key}", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({ client: "claude", state: "managed", target: "this_gateway", revision: "r3" }));
    vi.stubGlobal("fetch", fetchMock);
    const { data } = await applyConnect({
      client: "claude", expectedRevision: "r1", keyId: "k1", apiKey: "sk-plain",
    });
    expect(data.state).toBe("managed");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/admin/connect/apply");
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      client: "claude", expected_revision: "r1", confirmed: true,
      key_id: "k1", api_key: "sk-plain",
    });
  });

  it("rollback：POST {client, expected_revision, confirmed:true}（无 key 字段）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({ client: "claude", state: "unmanaged", target: "unset", revision: "r4" }));
    vi.stubGlobal("fetch", fetchMock);
    const { data } = await rollbackConnect({ client: "claude", expectedRevision: "r3" });
    expect(data.state).toBe("unmanaged");
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      client: "claude", expected_revision: "r3", confirmed: true,
    });
  });

  it("409 conflict → ApiError(409)（UI 层必须重读状态重新确认，不自动重试）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "claude: changed externally", code: "conflict" }, 409)));
    await expect(rollbackConnect({ client: "claude", expectedRevision: "r9" }))
      .rejects.toMatchObject({ status: 409 });
  });

  it("400 invalid_key → ApiError(400)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "key rejected", code: "invalid_key" }, 400)));
    await expect(applyConnect({
      client: "claude", expectedRevision: "r1", keyId: "k1", apiKey: "sk-bad",
    })).rejects.toMatchObject({ status: 400 });
  });
});

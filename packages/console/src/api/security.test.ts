import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createSecurityKey,
  enableSecurity,
  fetchSecurityStatus,
  revokeSecurityKey,
} from "./security";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

const STATUS = {
  active: true, policy: "all", enforced: true, key_count: 1,
  password_set: false, keys: [{ id: "k1", name: "app", created_at: "2026-12-02" }],
};

describe("/admin/security/* 类型化客户端", () => {
  it("status：GET + 解析三态", async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === "/admin/security/status" ? jsonResponse(STATUS) : new Response(null, { status: 404 }));
    vi.stubGlobal("fetch", fetchMock);
    const s = await fetchSecurityStatus();
    expect(s.active).toBe(true);
    expect(s.policy).toBe("all");
    expect(s.keys[0]?.id).toBe("k1");
  });

  it("enable：POST {enforce, key_name?}（不传名不带字段）", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({ status: "ok", policy: "all", enforced: true, key: "PLAIN", note: null }));
    vi.stubGlobal("fetch", fetchMock);
    const { data } = await enableSecurity(true, "first-key");
    expect(data.key).toBe("PLAIN");
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body)))
      .toEqual({ enforce: true, key_name: "first-key" });
    await enableSecurity(false);
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({ enforce: false });
  });

  it("create key：POST {name?}", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) =>
      jsonResponse({ status: "ok", key: "PLAIN", name: "app", note: "n" }));
    vi.stubGlobal("fetch", fetchMock);
    const { data } = await createSecurityKey("app");
    expect(data.key).toBe("PLAIN");
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ name: "app" });
  });

  it("revoke：POST {id}；404 → ApiError", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ status: "ok" }))
      .mockResolvedValueOnce(jsonResponse({ error: "key nope 不存在" }, 404));
    vi.stubGlobal("fetch", fetchMock);
    await revokeSecurityKey("k9");
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({ id: "k9" });
    await expect(revokeSecurityKey("gone")).rejects.toMatchObject({ status: 404 });
  });

  it("401 → ApiError(401)（统一提示由 UI 层做）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "unauthorized" }, 401)));
    await expect(fetchSecurityStatus()).rejects.toMatchObject({ status: 401 });
  });
});

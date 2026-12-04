import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchRecentRequests } from "./requests";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchRecentRequests", () => {
  it("GET /api/requests?limit=N → 行数组透传", async () => {
    const rows = [
      { ts: "2026-12-04T08:00:00Z", route: "/v1/chat/completions", model: "demo", upstream: "u1", status: 200, duration_ms: 120, request_bytes: 10, response_bytes: 20, error: null },
    ];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(typeof input === "string" ? input : input.toString(), "http://localhost");
      expect(url.pathname).toBe("/api/requests");
      expect(url.searchParams.get("limit")).toBe("50");
      return new Response(JSON.stringify({ requests: rows }), { status: 200 });
    }));
    expect(await fetchRecentRequests(50)).toEqual(rows);
  });

  it("空库 → 空数组", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ requests: [] }), { status: 200 })));
    expect(await fetchRecentRequests(50)).toEqual([]);
  });
});

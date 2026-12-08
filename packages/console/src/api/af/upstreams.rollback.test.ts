// 块2 T6 RED（Mac 评审 S-4）：非 409/400 失败分支透出服务端回执——
// 503 partial_commit_rollback_failed（F2 半代回执）的 message 到 UI，
// 不再只给 statusText。
import { afterEach, describe, expect, it, vi } from "vitest";

import { putConfigCommit, putProfiles } from "./upstreams";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("T6 失败分支透出服务端回执（S-4）", () => {
  it("RED: putConfigCommit 503 半代回执 → message + rollback 携 current", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      error: "partial_commit_rollback_failed",
      current: { profiles: 5, bindings: 4, keys: 2 },
      message: "外部直改与提交竞争致半代且回滚未竟，请以 GET /admin/config/version 核对后处置",
    }, 503)));
    const v = await putConfigCommit({ expected: { profiles: 3, bindings: 2 } });
    expect(v.ok).toBe(false);
    if (!v.ok && v.kind === "failed") {
      expect(v.message).toContain("回滚未竟");
      expect(v.rollback).toEqual({ profiles: 5, bindings: 4, keys: 2 });
    } else {
      expect.unreachable("expected failed verdict");
    }
  });

  it("RED: putProfiles 503 带 message → message 直出（非 statusText）", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      error: "partial_commit_rollback_failed",
      message: "凭据域回滚未竟",
    }, 503)));
    const v = await putProfiles({}, 0);
    expect(v.ok).toBe(false);
    if (!v.ok && v.kind === "failed") {
      expect(v.message).toBe("凭据域回滚未竟");
    } else {
      expect.unreachable("expected failed verdict");
    }
  });

  it("保留：无 message 的 500 → statusText 兜底不变", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("oops", {
      status: 500, statusText: "Internal Server Error",
    })));
    const v = await putProfiles({}, 0);
    expect(v.ok).toBe(false);
    if (!v.ok && v.kind === "failed") {
      expect(v.message).toBe("Internal Server Error");
    } else {
      expect.unreachable("expected failed verdict");
    }
  });
});

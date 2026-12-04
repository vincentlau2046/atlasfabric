import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import {
  fetchPacksCatalog,
  fetchPacksStatus,
  fetchPacksPolicy,
  savePacksPolicy,
  installPack,
  customInstallPack,
  previewUninstall,
  uninstallPack,
  packsErrorInfo,
} from "./packs";

/* /admin/packs/* 类型化客户端契约（P2 槽位3）：
 * POST 契约体 snake_case + confirmed:true；错误自解释载荷（#49）结构化透出。 */

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

afterEach(() => vi.unstubAllGlobals());

describe("packs 类型化客户端（P2 槽位3）", () => {
  it("catalog：GET 解析 packs 数组", async () => {
    const payload = { packs: [{ pack_id: "p1", display_name: "P1", tags: [], capability: "llm", builtin: true, risk_level: "low", manifest: {} }] };
    const fetchMock = vi.fn(async (_url: string | URL) => jsonResponse(payload));
    vi.stubGlobal("fetch", fetchMock);
    const data = await fetchPacksCatalog();
    expect(String(fetchMock.mock.calls[0][0])).toBe("/admin/packs/catalog");
    expect(data.packs[0].pack_id).toBe("p1");
  });

  it("status：GET 解析装机记录", async () => {
    const payload = { packs: [{ pack_id: "p1", pack_version: "1.0.0", status: "installed", stage: "installed", sandbox_degraded: false, install_path: "/x", installed_at: 1, affected_pools: [] }] };
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(payload)));
    const data = await fetchPacksStatus();
    expect(data.packs[0].stage).toBe("installed");
  });

  it("policy GET/POST：POST 体为 snake_case 两字段", async () => {
    const payload = { max_model_parameters_b: 32, system_reserved_memory_mb: 4096 };
    const fetchMock = vi.fn(async (url: string | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({
          max_model_parameters_b: 32,
          system_reserved_memory_mb: 4096,
        });
        return jsonResponse(payload);
      }
      expect(String(url)).toBe("/admin/packs/policy");
      return jsonResponse(payload);
    });
    vi.stubGlobal("fetch", fetchMock);
    const got = await fetchPacksPolicy();
    expect(got.max_model_parameters_b).toBe(32);
    await savePacksPolicy({ maxModelParametersB: 32, systemReservedMemoryMb: 4096 });
  });

  it("install：POST {pack_id}，202 受理解析", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({ pack_id: "p1" });
      return jsonResponse({ pack_id: "p1", status: "preflight" }, 202);
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await installPack("p1");
    expect(data.status).toBe("preflight");
  });

  it("custom：POST {name,url,capability,sha256?}——可省 sha256", async () => {
    const fetchMock = vi.fn(async (_url: string | URL, init?: RequestInit) => {
      expect(JSON.parse(String(init?.body))).toEqual({
        name: "m", url: "https://x/m.gguf", capability: "llm",
      });
      return jsonResponse({ pack_id: "llm.m", status: "downloading" }, 202);
    });
    vi.stubGlobal("fetch", fetchMock);
    const data = await customInstallPack({ name: "m", url: "https://x/m.gguf", capability: "llm" });
    expect(data.pack_id).toBe("llm.m");
  });

  it("preview：GET 带 pack_id query；uninstall：POST confirmed:true", async () => {
    const fetchMock = vi.fn(async (url: string | URL, init?: RequestInit) => {
      if (String(url).startsWith("/admin/packs/uninstall-preview")) {
        expect(String(url)).toBe("/admin/packs/uninstall-preview?pack_id=p1");
        return jsonResponse({ affected_pools: [{ pool: "fast", candidate_id: "c1", model_name: "m" }] });
      }
      expect(JSON.parse(String(init?.body))).toEqual({ pack_id: "p1", confirmed: true });
      return jsonResponse({ pack_id: "p1", status: "removed", affected_pools: [] });
    });
    vi.stubGlobal("fetch", fetchMock);
    const pv = await previewUninstall("p1");
    expect(pv.affected_pools[0].pool).toBe("fast");
    await uninstallPack("p1");
  });

  it("packsErrorInfo：自解释载荷结构化透出（message 人话优先）", () => {
    const err = new ApiError(422, "API 422: admission rejected (install)", JSON.stringify({
      error: "admission rejected (install)", reason: "resource_insufficient",
      kind: "admission", message: "磁盘余量不足", action: "清理磁盘后重试",
    }));
    const info = packsErrorInfo(err);
    expect(info.message).toBe("磁盘余量不足");
    expect(info.kind).toBe("admission");
    expect(info.action).toBe("清理磁盘后重试");
  });

  it("packsErrorInfo：409 卸载真实载荷（无 error 键）→ HTTP 短语兜底，不展原始 JSON", () => {
    // uninstaller.py:103 实际载荷：409, {"affected_pools": [...]}——无 error/message
    const err409 = new ApiError(409, "API 409", JSON.stringify({ affected_pools: [{ pool: "fast" }] }));
    const info = packsErrorInfo(err409);
    expect(info.message).toBe("HTTP 409");
    expect(info.affectedPools).toEqual([{ pool: "fast" }]);
    const raw = new ApiError(500, "boom", "boom");
    expect(packsErrorInfo(raw).message).toBe("boom");
  });
});

// 块2 T1 RED：版本同步层基元——App 级单一版本轮询 + 代变更失效投影 +
// 焦点/重连对账 + 离线标旧。版本源 = 块1 定稿的 GET /admin/config/version
//（instance + revisions + config_version + integrity；no-store、无秘密）。
// 轮询参数以声明式断言钉住（B2-1：2s + focus 重取）；代变更语义以显式
// refetchQueries 驱动（等价于轮询 tick 到达），不依赖假定时器。
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { configVersionQueryOptions, fetchConfigVersion, useConfigDraftGuard, useConfigSync } from "./configSync";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const V1 = {
  instance: "instaaaa",
  revisions: { profiles: 1, bindings: 1, keys: 1 },
  config_version: "cfg-instaaaa-p1-b1-k1",
  integrity: { profiles: "ok", bindings: "ok", keys: "ok", engines: "unknown" },
};
const V2 = { ...V1, revisions: { profiles: 2, bindings: 1, keys: 1 },
             config_version: "cfg-instaaaa-p2-b1-k1" };
const V_RESTART = { ...V2, instance: "instbbbb",
                    config_version: "cfg-instbbbb-p1-b1-k1" };

function makeClient() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  return { qc, wrapper };
}

describe("fetchConfigVersion", () => {
  it("GET /admin/config/version 并解析四字段", async () => {
    const f = vi.fn().mockResolvedValue(jsonResponse(V1));
    vi.stubGlobal("fetch", f);
    const v = await fetchConfigVersion();
    expect(f).toHaveBeenCalledWith("/admin/config/version"); // N3：单参（no-store 属响应侧）
    expect(v.config_version).toBe("cfg-instaaaa-p1-b1-k1");
    expect(v.instance).toBe("instaaaa");
    expect(v.integrity.profiles).toBe("ok");
  });
});

describe("轮询参数（B2-1 声明式钉住）", () => {
  it("2s 轮询 + focus 重取（K1 最小例外）+ 失败不重试到死", () => {
    const opts = configVersionQueryOptions();
    expect(opts.refetchInterval).toBe(2000);
    expect(opts.refetchOnWindowFocus).toBe(true);
    expect(opts.retry).toBe(1);
    expect(opts.queryKey).toEqual(["af-config-version"]);
  });
});

describe("useConfigSync", () => {
  it("RED: 首取成功 → stale=false", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(V1)));
    const { qc, wrapper } = makeClient();
    const { result } = renderHook(() => useConfigSync(), { wrapper });
    await waitFor(() => expect(result.current.data).toBeTruthy());
    expect(result.current.stale).toBe(false);
    expect(qc.getQueryData(["af-config-version"])).toBeTruthy();
  });

  it("RED: 代变更（同实例）→ 失效 af- 投影查询、自身保留", async () => {
    const f = vi.fn()
      .mockResolvedValueOnce(jsonResponse(V1))
      .mockResolvedValue(jsonResponse(V2));
    vi.stubGlobal("fetch", f);
    const { qc, wrapper } = makeClient();
    qc.setQueryData(["af-upstreams"], { seeded: true });
    const { result } = renderHook(() => useConfigSync(), { wrapper });
    await waitFor(() => expect(result.current.data?.config_version).toBe(V1.config_version));
    // 轮询 tick 等价驱动：取到 V2
    await qc.refetchQueries({ queryKey: ["af-config-version"] });
    await waitFor(() => expect(result.current.data?.config_version).toBe(V2.config_version));
    const ups = qc.getQueryState(["af-upstreams"]);
    expect(ups?.isInvalidated).toBe(true);
    // 版本查询自身不被自己失效
    expect(qc.getQueryState(["af-config-version"])?.isInvalidated).toBeFalsy();
  });

  it("RED: 实例变更（重启/回滚）→ 同样失效重取，不比较单调数字", async () => {
    const f = vi.fn()
      .mockResolvedValueOnce(jsonResponse(V2))
      .mockResolvedValue(jsonResponse(V_RESTART)); // revisions 回落也要失效
    vi.stubGlobal("fetch", f);
    const { qc, wrapper } = makeClient();
    qc.setQueryData(["af-upstreams"], { seeded: true });
    const { result } = renderHook(() => useConfigSync(), { wrapper });
    // 先等首取落定（在途期 refetchQueries 会去重合并，驱动不了第二次取数）
    await waitFor(() => expect(result.current.data?.instance).toBe("instaaaa"));
    await qc.refetchQueries({ queryKey: ["af-config-version"] });
    await waitFor(() => expect(result.current.data?.instance).toBe("instbbbb"));
    expect(qc.getQueryState(["af-upstreams"])?.isInvalidated).toBe(true);
  });

  it("RED: 连续失败（离线）→ stale=true；恢复后追平 stale=false", async () => {
    const f = vi.fn()
      .mockRejectedValueOnce(new Error("offline"))
      .mockRejectedValueOnce(new Error("offline")) // retry:1 耗尽才置 isError
      .mockResolvedValue(jsonResponse(V1));
    vi.stubGlobal("fetch", f);
    const { qc, wrapper } = makeClient();
    const { result } = renderHook(() => useConfigSync(), { wrapper });
    await waitFor(() => expect(result.current.stale).toBe(true), { timeout: 3000 });
    await qc.refetchQueries({ queryKey: ["af-config-version"] });
    await waitFor(() => expect(result.current.stale).toBe(false));
  });
});


/* Q09 T1（0.1.44 工单 39cc）：双标签页草稿保护——版本轮询判冲突 + 三动作。
 * 代变更以显式 refetchQueries 驱动（同文件既有惯例，不依赖假定时器）。 */
describe("useConfigDraftGuard 双标签页草稿保护", () => {
  function makeVersion(v: { instance: string; config_version: string }) {
    return { ...v, revisions: { profiles: 1, bindings: 1, keys: 1 }, integrity: {} };
  }

  it("远端推进 ∧ 草稿在场 → 冲突；rebase 清冲突且草稿基线前移；discard 清草稿并失效投影", async () => {
    let cur = makeVersion({ instance: "i1", config_version: "c1" });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(cur)));
    const { qc, wrapper } = makeClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");
    const { result } = renderHook(() => useConfigDraftGuard(), { wrapper });
    await waitFor(() => expect(result.current.latest?.config_version).toBe("c1"));

    // 草稿建立（基线 c1）→ 无冲突
    act(() => { result.current.markDraft("i1", "c1"); });
    expect(result.current.conflict).toBe(false);
    expect(result.current.draft).toEqual({ instance: "i1", baselineVersion: "c1" });

    // 远端推进（c2）→ 冲突态；草稿基线不动（绝不静默覆盖）
    cur = makeVersion({ instance: "i1", config_version: "c2" });
    await act(async () => { await qc.refetchQueries({ queryKey: ["af-config-version"] }); });
    await waitFor(() => expect(result.current.conflict).toBe(true));
    expect(result.current.draft).toEqual({ instance: "i1", baselineVersion: "c1" });

    // [保留草稿重刷基线]：基线 := c2，冲突解除，草稿仍在场
    act(() => { result.current.rebase(); });
    await waitFor(() => expect(result.current.conflict).toBe(false));
    expect(result.current.draft).toEqual({ instance: "i1", baselineVersion: "c2" });

    // [放弃草稿加载最新]：草稿清空 + af- 投影失效
    act(() => { result.current.discard(); });
    await waitFor(() => expect(result.current.draft).toBeNull());
    expect(invalidateSpy).toHaveBeenCalled();
  });

  it("实例更换（重启/回滚）不判冲突——旧实例基线失效走 discard 面", async () => {
    let cur = makeVersion({ instance: "i1", config_version: "c1" });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(cur)));
    const { qc, wrapper } = makeClient();
    const { result } = renderHook(() => useConfigDraftGuard(), { wrapper });
    await waitFor(() => expect(result.current.latest?.instance).toBe("i1"));
    act(() => { result.current.markDraft("i1", "c1"); });
    cur = makeVersion({ instance: "i2", config_version: "c1" });
    await act(async () => { await qc.refetchQueries({ queryKey: ["af-config-version"] }); });
    await waitFor(() => expect(result.current.latest?.instance).toBe("i2"));
    expect(result.current.conflict).toBe(false);   // 实例不同 → 不判冲突
  });
});

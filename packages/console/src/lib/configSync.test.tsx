// 块2 T1 RED：版本同步层基元——App 级单一版本轮询 + 代变更失效投影 +
// 焦点/重连对账 + 离线标旧。版本源 = 块1 定稿的 GET /admin/config/version
//（instance + revisions + config_version + integrity；no-store、无秘密）。
// 轮询参数以声明式断言钉住（B2-1：2s + focus 重取）；代变更语义以显式
// refetchQueries 驱动（等价于轮询 tick 到达），不依赖假定时器。
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";

import { configVersionQueryOptions, fetchConfigVersion, useConfigSync } from "./configSync";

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

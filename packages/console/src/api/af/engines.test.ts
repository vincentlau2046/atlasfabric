import { afterEach, describe, expect, it, vi } from "vitest";
import {
  engineAction,
  fetchEnginesConfig,
  fetchEnginesRuntime,
  fetchGpuView,
  switchEngine,
} from "./engines";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("engines client", () => {
  it("fetchEnginesConfig → revision + engines 配置", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ revision: 2, engines: { e1: { type: "vllm", models: ["m"], port: 8007, gpu_role: "exclusive", launch: { argv: ["x"] } } } })));
    const v = await fetchEnginesConfig();
    expect(v.revision).toBe(2);
    expect(v.engines.e1.port).toBe(8007);
  });

  it("fetchEnginesRuntime → 运行态视图（ownership/health/sleeping/switch_target）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({
        engines: {
          e1: { type: "vllm", models: ["m"], port: 8007, gpu_role: "exclusive",
                ownership: "owned", pid: 42, health: "healthy", error: false,
                sleep_supported: true, sleeping: false },
        },
        switch_target: null,
      })));
    const v = await fetchEnginesRuntime();
    expect(v.engines.e1.ownership).toBe("owned");
    expect(v.switch_target).toBeNull();
  });

  it("fetchGpuView → mode + VRAM 数值", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ mode: "idle", exclusive: [], shared: [], source: "nvidia-smi",
                    vram_used_mb: 512, vram_total_mb: 32768, util_pct: 0 })));
    const v = await fetchGpuView();
    expect(v.mode).toBe("idle");
    expect(v.vram_total_mb).toBe(32768);
  });

  it("engineAction 200 → ok（结果原样）；409 → conflict（error 码透出）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ status: "started", pid: 7 })));
    expect(await engineAction("e1", "start")).toEqual({ ok: true, result: { status: "started", pid: 7 } });
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "engine_port_foreign", detail: "端口被 PID 9 持有" }, 409)));
    expect(await engineAction("e1", "start")).toEqual({
      ok: false, kind: "conflict", error: "engine_port_foreign", detail: "端口被 PID 9 持有",
    });
  });

  it("engineAction 400 → invalid（issues）；502/500 → failed", async () => {
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "sleep_not_supported", detail: "未声明 sleep" }, 400)));
    expect(await engineAction("e1", "sleep")).toEqual({
      ok: false, kind: "invalid", error: "sleep_not_supported", issues: [],
    });
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "engine_start_failed", detail: "超时" }, 502)));
    const v = await engineAction("e1", "start");
    expect(v).toMatchObject({ ok: false, kind: "failed", status: 502 });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("network down"); }));
    const n = await engineAction("e1", "stop");
    expect(n).toMatchObject({ ok: false, kind: "failed", status: 0 });
  });

  it("switchEngine → ok / 409 concurrent_switch → conflict / 400 → invalid", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ status: "started", engine: "e2" })));
    expect(await switchEngine("e2")).toEqual({ ok: true, result: { status: "started", engine: "e2" } });
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "concurrent_switch", detail: "切换进行中" }, 409)));
    expect(await switchEngine("e1")).toEqual({
      ok: false, kind: "conflict", error: "concurrent_switch", detail: "切换进行中",
    });
    vi.stubGlobal("fetch", vi.fn(async () =>
      jsonResponse({ error: "invalid_config", issues: ["target must be…"] }, 400)));
    expect(await switchEngine("")).toEqual({
      ok: false, kind: "invalid", error: "invalid_config", issues: ["target must be…"],
    });
  });
});

/* S7h-4（安全评审九批 #3）：引擎 ID 路由规范——动作 URL 段严格一次
 * encodeURIComponent。网关侧契约（server.py 实核钉住）：动作路由 =
 * `_handle_engine_action` 对 `urlsplit(self.path).path` 做 `path.split("/")`
 * ——**raw 段逐字匹配、无解码**（与 pool 入口同契约）；因此：
 * - 客户端编码一次保证 URL 文法良构（/ 与 % 不破坏路径分段）；
 * - 含 [^/ 之外保留字符] 的引擎 id 在动作路由不可寻址（服务端按 raw 段
 *   逐字比对 engines.json 键，不解码）——与 O1 引擎命名空间约定一致；
 *   引擎 id 常规为 [a-z0-9-_] 形，编码为恒等变换。
 * RED：ID 含 `/` 与字面 `%` 两形态 → 动作 URL 段各编码一次（%2F/%25），
 * 不出现二次编码或漏编码。 */
describe("engineAction ID 路由规范（S7h-4）", () => {
  it("ID 含 / → 段编码为 %2F（严格一次，不破坏路径分段）", async () => {
    let called = "";
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      called = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      return jsonResponse({ status: "started" });
    }));
    await engineAction("a/b", "start");
    expect(called).toBe("/admin/engines/a%2Fb/start");
  });

  it("ID 含字面 % → 段编码为 %25（不出现二次编码）", async () => {
    let called = "";
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      called = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
      return jsonResponse({ status: "started" });
    }));
    await engineAction("a%b", "start");
    expect(called).toBe("/admin/engines/a%25b/start");
  });
});

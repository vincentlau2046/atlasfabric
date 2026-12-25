import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/* cloud 类型化客户端测试（P2 槽位10；契约源 = InferFabric api-spec
 * /admin/cloud/* 九路径 + /admin/model-pools）。语义钉死 legacy cloud.js：
 * - doCloudTest 永不 throw（verdict {ok,pass,data,error}；base 空零请求）；
 * - provider-alias 409 config_conflict → conflict（provider-update 409 或
 *   error=config_conflict 均算 conflict——两处判定宽窄不同，分别钉死）；
 * - provider-update probe 失败族（probe_failed/destination_key_unconfirmed/
 *   external_key_managed/probe_target_missing/api_key_required）→ probe；
 * - buildCloudPoolIndex 只收 kind=cloud 候选、priority null → '—'；
 * - unionCloudModelIds = enabled_models ∪ model_specs ∪ 注册表（保序去重）。 */

import {
  buildCloudPoolIndex,
  cloudDiscover,
  cloudReload,
  cloudTest,
  deleteCloudProvider,
  fetchCloudPresets,
  fetchCloudProviders,
  addCloudProviderManual,
  addCloudProviderPreset,
  postProviderAlias,
  postProviderModels,
  postProviderUpdate,
  providerTest,
  summarizeProviderTest,
  unionCloudModelIds,
  type CloudModel,
  type CloudProvider,
  type ProviderTestResponse,
} from "./cloud";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

type Route = (url: URL, init: RequestInit) => Response | Promise<Response>;

function stubFetch(routes: Array<{ match: string; handle: Route }>) {
  const calls: Array<{ url: string; init: RequestInit }> = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL | Request, init: RequestInit = {}) => {
      const url = new URL(
        typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
        "http://localhost",
      );
      calls.push({ url: url.pathname + url.search, init });
      const route = routes.find((r) => url.pathname === r.match);
      if (!route) return new Response(null, { status: 404 });
      return route.handle(url, init);
    }),
  );
  return calls;
}

function readJson(init: RequestInit): Record<string, unknown> {
  return init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
}

beforeEach(() => {
  vi.stubGlobal(
    "sessionStorage",
    (() => {
      const m = new Map<string, string>();
      return {
        getItem: (k: string) => (m.has(k) ? m.get(k)! : null),
        setItem: (k: string, v: string) => void m.set(k, v),
        removeItem: (k: string) => void m.delete(k),
      };
    })(),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchCloudPresets / fetchCloudProviders", () => {
  it("presets：GET /admin/cloud/presets，返回 presets 数组", async () => {
    const calls = stubFetch([
      {
        match: "/admin/cloud/presets",
        handle: () =>
          jsonResponse({
            presets: [{ id: "p1", display_name: "P1", openai_base: "https://x" }],
          }),
      },
    ]);
    const presets = await fetchCloudPresets();
    expect(calls).toHaveLength(1);
    expect(presets).toHaveLength(1);
    expect(presets[0]!.id).toBe("p1");
  });

  it("providers：GET /admin/cloud/providers，透传完整响应（providers/models/total）", async () => {
    const calls = stubFetch([
      {
        match: "/admin/cloud/providers",
        handle: () =>
          jsonResponse({
            providers: [{ name: "prov1", enabled: true, candidates: ["m-a"] }],
            models: [{ provider: "prov1", model_id: "m-a", openai_available: true }],
            total_cloud_models: 1,
          }),
      },
    ]);
    const resp = await fetchCloudProviders();
    expect(calls).toHaveLength(1);
    expect(resp.providers?.[0]?.name).toBe("prov1");
    expect(resp.models).toHaveLength(1);
    expect(resp.total_cloud_models).toBe(1);
  });
});

describe("add / delete provider", () => {
  it("preset 添加：POST body {preset, api_key}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/providers", handle: () => jsonResponse({ status: "ok", provider: "p1" }) },
    ]);
    await addCloudProviderPreset("p1", "sk-xxx");
    expect(calls[0]!.init.method).toBe("POST");
    expect(readJson(calls[0]!.init)).toEqual({ preset: "p1", api_key: "sk-xxx" });
  });

  it("手动添加：POST body {name, api_key, openai_base, anthropic_base}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/providers", handle: () => jsonResponse({ status: "ok", provider: "hand" }) },
    ]);
    await addCloudProviderManual({
      name: "hand",
      api_key: "k",
      openai_base: "https://o",
      anthropic_base: "https://a",
    });
    expect(readJson(calls[0]!.init)).toEqual({
      name: "hand",
      api_key: "k",
      openai_base: "https://o",
      anthropic_base: "https://a",
    });
  });

  it("删除：DELETE /admin/cloud/providers body {name}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/providers", handle: () => jsonResponse({ status: "deleted" }) },
    ]);
    await deleteCloudProvider("prov1");
    expect(calls[0]!.init.method).toBe("DELETE");
    expect(readJson(calls[0]!.init)).toEqual({ name: "prov1" });
  });
});

describe("postProviderModels（策展动作）", () => {
  it("enable/disable：POST {provider, action, model}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-models", handle: () => jsonResponse({ status: "ok" }) },
    ]);
    await postProviderModels("prov1", "enable", "m-a");
    expect(readJson(calls[0]!.init)).toEqual({ provider: "prov1", action: "enable", model: "m-a" });
    await postProviderModels("prov1", "disable", "m-a");
    expect(readJson(calls[1]!.init)).toEqual({ provider: "prov1", action: "disable", model: "m-a" });
  });

  it("add + 能力声明：extra 键原样并入 body（未声明不写键）", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-models", handle: () => jsonResponse({ status: "ok" }) },
    ]);
    await postProviderModels("prov1", "add", "m-b", { supports_vision: true });
    expect(readJson(calls[0]!.init)).toEqual({
      provider: "prov1",
      action: "add",
      model: "m-b",
      supports_vision: true,
    });
    await postProviderModels("prov1", "add", "m-b", {});
    expect(readJson(calls[1]!.init)).toEqual({
      provider: "prov1",
      action: "add",
      model: "m-b",
    });
  });

  it("tag：extra 带 supports_vision 布尔（解除 = false 显式提交）", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-models", handle: () => jsonResponse({ status: "ok" }) },
    ]);
    await postProviderModels("prov1", "tag", "m-a", { supports_vision: false });
    expect(readJson(calls[0]!.init)).toEqual({
      provider: "prov1",
      action: "tag",
      model: "m-a",
      supports_vision: false,
    });
  });
});

describe("cloudTest（doCloudTest verdict 契约——永不 throw）", () => {
  it("base 为空：零请求，error=请填写 Base URL（legacy 不 trim——表单侧预 trim）", async () => {
    const calls = stubFetch([]);
    const r = await cloudTest({ base: "" });
    expect(calls).toHaveLength(0);
    expect(r).toEqual({ ok: false, pass: false, error: "请填写 Base URL" });
  });

  it("通过：POST {url 去尾斜杠, api_key, protocol}；pass 透传", async () => {
    const calls = stubFetch([
      {
        match: "/admin/cloud/test",
        handle: (_u, init) => {
          expect(readJson(init)).toEqual({
            url: "https://api.x.com",
            api_key: "sk-1",
            protocol: "openai",
          });
          return jsonResponse({ status: "ok", pass: true, message: "连接正常" });
        },
      },
    ]);
    const r = await cloudTest({ base: "https://api.x.com///", key: "sk-1" });
    expect(r).toEqual({
      ok: true,
      pass: true,
      data: { status: "ok", pass: true, message: "连接正常" },
    });
    expect(calls).toHaveLength(1);
  });

  it("probe_model 有则带上；api_key 缺省空串；protocol 缺省 openai", async () => {
    stubFetch([
      {
        match: "/admin/cloud/test",
        handle: (_u, init) => {
          expect(readJson(init)).toEqual({
            url: "https://a.b",
            api_key: "",
            protocol: "anthropic",
            probe_model: "m-1",
          });
          return jsonResponse({ pass: false, status: "model_unavailable" });
        },
      },
    ]);
    const r = await cloudTest({ base: "https://a.b", protocol: "anthropic", probeModel: "m-1" });
    expect(r.ok).toBe(true);
    expect(r.pass).toBe(false);
  });

  it("HTTP 失败：error = body.error || HTTP n；data 原样透传（legacy 同款）", async () => {
    stubFetch([
      { match: "/admin/cloud/test", handle: () => jsonResponse({ error: "bad url" }, 400) },
    ]);
    const r = await cloudTest({ base: "https://x" });
    expect(r).toEqual({
      ok: false,
      pass: false,
      error: "bad url",
      data: { error: "bad url" },
    });
  });

  it("网络异常：error = message（不 throw）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("网络炸了"); }));
    const r = await cloudTest({ base: "https://x" });
    expect(r).toEqual({ ok: false, pass: false, error: "网络炸了" });
  });
});

describe("summarizeProviderTest（行内测试列状态）", () => {
  const base: ProviderTestResponse = { ok: true, key_set: true, results: [] };

  it("通过且 key 已设置：pass=true warn=false msg 空", () => {
    const s = summarizeProviderTest(base);
    expect(s.pass).toBe(true);
    expect(s.warn).toBe(false);
    expect(s.msg).toBe("");
    expect(typeof s.ts).toBe("number");
  });

  it("通过但 key 未设置：msg=Key 未设置（未带鉴权）（表格不渲染，toast 用）", () => {
    const s = summarizeProviderTest({ ...base, key_set: false });
    expect(s.pass).toBe(true);
    // 0.1.29 F10：base 夹具 results 空 → 无分级行可附
    expect(s.msg).toBe("Key 未设置（未带鉴权）");
  });

  it("全 model_unavailable 且无失败：warn=true（连接正常仅模型不在套餐）", () => {
    const s = summarizeProviderTest({
      ok: false,
      key_set: true,
      results: [
        { status: "model_unavailable", pass: false, message: "探测模型不在套餐内" },
      ],
    });
    expect(s.pass).toBe(false);
    expect(s.warn).toBe(true);
    // 0.1.29 F10：逐协议分级格式（#1=legacy 无 base 标签）
    expect(s.msg).toBe("#1：不可用（探测模型不在套餐内）（不可用）");
  });

  it("auth_failed：warn=false，msg=首个失败 result 的 message", () => {
    const s = summarizeProviderTest({
      ok: false,
      key_set: true,
      results: [
        { status: "auth_failed", pass: false, message: "鉴权失败" },
        { status: "model_unavailable", pass: false, message: "不在套餐" },
      ],
    });
    expect(s.pass).toBe(false);
    expect(s.warn).toBe(false);
    // 0.1.29 F10：逐协议分级格式
    expect(s.msg).toBe("#1：受限（鉴权失败）；#2：不可用（不在套餐）（不可用）");
  });
});

describe("providerTest / cloudDiscover / cloudReload", () => {
  it("providerTest：POST body {provider}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-test", handle: () => jsonResponse({ ok: true, key_set: true, results: [] }) },
    ]);
    const r = await providerTest("prov1");
    expect(readJson(calls[0]!.init)).toEqual({ provider: "prov1" });
    expect(r.ok).toBe(true);
  });

  it("discover：全部 {}；单个 {provider}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/discover", handle: () => jsonResponse({ cloud_models: 3 }) },
    ]);
    await cloudDiscover();
    expect(readJson(calls[0]!.init)).toEqual({});
    await cloudDiscover("prov1");
    expect(readJson(calls[1]!.init)).toEqual({ provider: "prov1" });
  });

  it("reload：POST 返回计数", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/reload", handle: () => jsonResponse({ providers: 2, cloud_models: 5 }) },
    ]);
    const r = await cloudReload();
    expect(calls[0]!.init.method).toBe("POST");
    expect(r.providers).toBe(2);
    expect(r.cloud_models).toBe(5);
  });
});

describe("postProviderAlias（指纹 CAS）", () => {
  it("body：{provider, model_id, alias, expected_config_fingerprint}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-alias", handle: () => jsonResponse({ status: "ok" }) },
    ]);
    await postProviderAlias("prov1", "m-a", "m-x1", "fp-1");
    expect(readJson(calls[0]!.init)).toEqual({
      provider: "prov1",
      model_id: "m-a",
      alias: "m-x1",
      expected_config_fingerprint: "fp-1",
    });
  });

  it("409 config_conflict → conflict", async () => {
    stubFetch([
      { match: "/admin/cloud/provider-alias", handle: () => jsonResponse({ error: "config_conflict" }, 409) },
    ]);
    const r = await postProviderAlias("prov1", "m-a", "", "fp-1");
    expect(r).toEqual({ kind: "conflict" });
  });

  it("其他失败 → message = detail || error || HTTP n（detail 优先）", async () => {
    stubFetch([
      {
        match: "/admin/cloud/provider-alias",
        handle: () =>
          jsonResponse({ error: "alias_conflict", detail: "别名已被占用" }, 409),
      },
    ]);
    const r = await postProviderAlias("prov1", "m-a", "x", "fp");
    expect(r).toEqual({ kind: "error", message: "别名已被占用" });
  });

  it("非 409 的 config_conflict 不算 conflict（legacy 判定 = 409 且 error 同名）", async () => {
    stubFetch([
      { match: "/admin/cloud/provider-alias", handle: () => jsonResponse({ error: "config_conflict" }, 500) },
    ]);
    const r = await postProviderAlias("prov1", "m-a", "x", "fp");
    expect(r).toEqual({ kind: "error", message: "config_conflict" });
  });

  it("200 带 error 同样落失败（body.error 在 ok 路径也是业务失败通道）", async () => {
    stubFetch([
      { match: "/admin/cloud/provider-alias", handle: () => jsonResponse({ error: "model_not_routable" }, 200) },
    ]);
    const r = await postProviderAlias("prov1", "m-a", "x", "fp");
    expect(r).toEqual({ kind: "error", message: "model_not_routable" });
  });
});

describe("postProviderUpdate（编辑连接——变更字段 + 指纹 CAS）", () => {
  it("body = {…changes, name, expected_config_fingerprint}", async () => {
    const calls = stubFetch([
      { match: "/admin/cloud/provider-update", handle: () => jsonResponse({ status: "ok" }) },
    ]);
    await postProviderUpdate("prov1", "fp-9", { openai_base: "https://new" });
    expect(readJson(calls[0]!.init)).toEqual({
      openai_base: "https://new",
      name: "prov1",
      expected_config_fingerprint: "fp-9",
    });
  });

  it("409 或 error=config_conflict（任意状态）→ conflict", async () => {
    stubFetch([
      { match: "/admin/cloud/provider-update", handle: () => jsonResponse({ error: "config_conflict" }, 409) },
    ]);
    expect(await postProviderUpdate("p", "f", {})).toEqual({ kind: "conflict" });
    stubFetch([
      { match: "/admin/cloud/provider-update", handle: () => jsonResponse({ error: "config_conflict" }, 200) },
    ]);
    expect(await postProviderUpdate("p", "f", {})).toEqual({ kind: "conflict" });
  });

  it("probe 失败族 → probe（message = detail || error）", async () => {
    for (const err of [
      "probe_failed",
      "destination_key_unconfirmed",
      "external_key_managed",
      "probe_target_missing",
      "api_key_required",
    ]) {
      stubFetch([
        {
          match: "/admin/cloud/provider-update",
          handle: () => jsonResponse({ error: err, detail: `detail:${err}` }, 400),
        },
      ]);
      const r = await postProviderUpdate("p", "f", {});
      expect(r).toEqual({ kind: "probe", message: `detail:${err}` });
    }
  });

  it("普通失败 → error（detail 优先，回退 HTTP n）", async () => {
    stubFetch([
      { match: "/admin/cloud/provider-update", handle: () => new Response("nope", { status: 500 }) },
    ]);
    const r = await postProviderUpdate("p", "f", {});
    // W3（P4）：error 附 status（5xx=已抵网关可能已写入 → 待核验分流）
    expect(r).toEqual({ kind: "error", status: 500, message: "HTTP 500" });
  });
});

describe("buildCloudPoolIndex（已入池提示数据源）", () => {
  it("只收 kind=cloud 且有 target 的候选；priority null → '—'", () => {
    const idx = buildCloudPoolIndex({
      pools: {
        alpha: {
          candidates: [
            { kind: "cloud", target: "prov1/m-a", priority: 2 },
            { kind: "local", target: "local/x", priority: 1 },
            { kind: "cloud", target: "prov1/m-b", priority: null },
          ],
        },
        beta: { candidates: [{ kind: "cloud", target: "prov1/m-a", priority: 7 }] },
      },
    });
    expect(idx["prov1/m-a"]).toEqual([
      { pool: "alpha", priority: 2 },
      { pool: "beta", priority: 7 },
    ]);
    expect(idx["prov1/m-b"]).toEqual([{ pool: "alpha", priority: "—" }]);
    expect(idx["local/x"]).toBeUndefined();
  });

  it("pools 缺失 → 空索引", () => {
    expect(buildCloudPoolIndex(null)).toEqual({});
    expect(buildCloudPoolIndex({})).toEqual({});
    expect(buildCloudPoolIndex({ pools: null })).toEqual({});
  });
});

describe("unionCloudModelIds（模型页云端组行集）", () => {
  const p: CloudProvider = {
    name: "prov1",
    enabled_models: ["m-a", "m-b"],
    model_specs: [{ id: "m-b" }, { id: "m-c", manual: true }],
  };
  const models: CloudModel[] = [
    { provider: "prov1", model_id: "m-a", openai_available: true },
    { provider: "prov1", model_id: "m-d" },
    { provider: "other", model_id: "m-e" },
    { provider: "prov1" }, // 无 id → 不入行集
  ];

  it("enabled_models ∪ model_specs ∪ 注册表，保序去重", () => {
    expect(unionCloudModelIds(p, models)).toEqual(["m-a", "m-b", "m-c", "m-d"]);
  });

  it("三源全空 → 空数组（厂商不出空卡）", () => {
    expect(
      unionCloudModelIds({ name: "p2", enabled_models: [], model_specs: [] }, models),
    ).toEqual([]);
  });

  it("model_specs 兼容字符串形态（legacy (s && s.id) || s）", () => {
    const p2 = {
      name: "p",
      model_specs: ["s-plain"] as unknown as CloudProvider["model_specs"],
    };
    expect(unionCloudModelIds(p2, [])).toEqual(["s-plain"]);
  });
});

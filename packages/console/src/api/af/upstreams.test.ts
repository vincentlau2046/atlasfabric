import { afterEach, describe, expect, it, vi } from "vitest";
import { aggregateModels, fetchUpstreamsLayered, putBindings, putProfiles } from "./upstreams";
import type { ProfilesView, BindingsView } from "./upstreams";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

/** 0.1.9 A1 分层后的网关事实源：/admin/profiles + /admin/bindings（旧
 * /admin/upstreams 单域端点已移除）。凭据只显有无（credential_ref），明文
 * 永不出 GET（A2）。 */
const PROFILES: ProfilesView = {
  revision: 3,
  profiles: {
    u1: {
      kind: "cloud", models: ["m1", "m2"], credential_ref: "upstreams/u1",
      ingress: { openai: true, anthropic: true }, enabled: true,
      source: "user", note: "",
    },
    u2: {
      kind: "cloud", models: ["m3"], credential_ref: null,
      ingress: { openai: true, anthropic: false }, enabled: false,
      source: "if-import", note: "IF 本地引擎（来源：src1；端点为源机回环，目标机需引擎或转发在位）",
    },
  },
};

const BINDINGS: BindingsView = {
  revision: 2,
  bindings: {
    u1: { openai_base_url: "http://127.0.0.1:8007", anthropic_base_url: "http://127.0.0.1:8007", host_scope: "this-host" },
    // u2 无绑定 → unbound
  },
};

function stubLayered(overrides?: { profiles?: unknown; bindings?: unknown }) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname;
    if (path === "/admin/profiles") return jsonResponse(overrides?.profiles ?? PROFILES);
    if (path === "/admin/bindings") return jsonResponse(overrides?.bindings ?? BINDINGS);
    throw new Error(`unexpected fetch: ${path}`);
  }));
}

describe("fetchUpstreamsLayered（profiles ∘ bindings 合并行）", () => {
  it("合并两域：base_url/anthropic 端点/enabled/ingress/has_credential，未绑定 null", async () => {
    stubLayered();
    const { rows, profilesView, bindingsView } = await fetchUpstreamsLayered();
    expect(profilesView.revision).toBe(3);
    expect(bindingsView.revision).toBe(2);
    expect(rows).toEqual([
      {
        id: "u1", base_url: "http://127.0.0.1:8007",
        anthropic_base_url: "http://127.0.0.1:8007",
        models: ["m1", "m2"], enabled: true,
        ingress: { openai: true, anthropic: true },
        kind: "cloud", source: "user", note: "", has_credential: true,
      },
      {
        id: "u2", base_url: null, anthropic_base_url: null,
        models: ["m3"], enabled: false,
        ingress: { openai: true, anthropic: false },
        kind: "cloud", source: "if-import",
        note: "IF 本地引擎（来源：src1；端点为源机回环，目标机需引擎或转发在位）",
        has_credential: false,
      },
    ]);
  });

  it("手改配置防御：profiles/bindings null 不抛，落空行", async () => {
    stubLayered({ profiles: { revision: 1, profiles: null }, bindings: { revision: 1, bindings: null } });
    const { rows } = await fetchUpstreamsLayered();
    expect(rows).toEqual([]);
  });
});

describe("putProfiles / putBindings CAS verdict（旧 putUpstreams 语义平移）", () => {
  it("200 → ok + revision，写 /admin/profiles", async () => {
    const f = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      expect(new URL(typeof _input === "string" ? _input : _input.toString(), "http://localhost").pathname).toBe("/admin/profiles");
      const body = JSON.parse(String(init?.body));
      expect(body.expected_revision).toBe(3);
      return jsonResponse({ revision: 4 });
    });
    vi.stubGlobal("fetch", f);
    const v = await putProfiles(PROFILES.profiles, 3);
    expect(v).toEqual({ ok: true, revision: 4 });
  });

  it("profiles 带 write-only key：明文进请求体（GET 永不回）", async () => {
    const f = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
      const body = JSON.parse(String(init?.body));
      expect(body.profiles.u1.key).toBe("af-synthetic-rot");
      return jsonResponse({ revision: 4 });
    });
    vi.stubGlobal("fetch", f);
    const v = await putProfiles({ u1: { ...PROFILES.profiles.u1, key: "af-synthetic-rot" } }, 3);
    expect(v).toEqual({ ok: true, revision: 4 });
  });

  it("409 → conflict + current_revision", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "revision_conflict", current_revision: 7 }, 409)));
    const v = await putProfiles(PROFILES.profiles, 3);
    expect(v).toEqual({ ok: false, kind: "conflict", current_revision: 7 });
  });

  it("400 invalid_config → invalid + issues 透出", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ error: "invalid_config", issues: ["u1: ingress 必须含 openai/anthropic 两个布尔"] }, 400)),
    );
    const v = await putProfiles(PROFILES.profiles, 3);
    expect(v).toEqual({ ok: false, kind: "invalid", issues: ["u1: ingress 必须含 openai/anthropic 两个布尔"] });
  });

  it("500 → failed + 状态短语", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 500)));
    const v = await putProfiles(PROFILES.profiles, 3);
    expect(v).toMatchObject({ ok: false, kind: "failed", status: 500 });
  });

  it("putBindings 200 → ok + revision，写 /admin/bindings", async () => {
    const f = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(new URL(typeof input === "string" ? input : input.toString(), "http://localhost").pathname).toBe("/admin/bindings");
      const body = JSON.parse(String(init?.body));
      expect(body.expected_revision).toBe(2);
      expect(body.bindings.u1.openai_base_url).toBe("http://127.0.0.1:8007");
      return jsonResponse({ revision: 3 });
    });
    vi.stubGlobal("fetch", f);
    const v = await putBindings(BINDINGS.bindings, 2);
    expect(v).toEqual({ ok: true, revision: 3 });
  });
});

describe("aggregateModels（行投影，适配分层行）", () => {
  it("upstream 行 → 模型目录（模型/来源/source=upstream/host，未绑定 host 空）", () => {
    const { rows } = { rows: [
      { id: "u1", base_url: "http://127.0.0.1:8007", anthropic_base_url: null, models: ["m1", "m2"], enabled: true, ingress: { openai: true, anthropic: true }, kind: "cloud" as const, source: "user" as const, note: "", has_credential: true },
      { id: "u2", base_url: "http://127.0.0.1:11434/v1", anthropic_base_url: null, models: ["m3"], enabled: false, ingress: { openai: true, anthropic: false }, kind: "cloud" as const, source: "user" as const, note: "", has_credential: false },
      { id: "u3", base_url: null, anthropic_base_url: null, models: ["m4"], enabled: true, ingress: { openai: true, anthropic: false }, kind: "cloud" as const, source: "user" as const, note: "", has_credential: false },
    ] };
    expect(aggregateModels(rows)).toEqual([
      { model: "m1", source: "upstream", origin: "u1", host: "127.0.0.1:8007" },
      { model: "m2", source: "upstream", origin: "u1", host: "127.0.0.1:8007" },
      { model: "m3", source: "upstream", origin: "u2", host: "127.0.0.1:11434" },
      { model: "m4", source: "upstream", origin: "u3", host: "" },
    ]);
  });
});

import { afterEach, describe, expect, it, vi } from "vitest";
import { aggregateModels, putUpstreams } from "./upstreams";
import type { UpstreamsView } from "./upstreams";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const VIEW: UpstreamsView = {
  revision: 3,
  upstreams: {
    u1: { base_url: "http://127.0.0.1:8007", api_key: "sk-x", models: ["m1", "m2"] },
    u2: { base_url: "http://127.0.0.1:11434", api_key: "sk-y", models: ["m2", "m3"] },
  },
};

describe("putUpstreams CAS verdict", () => {
  it("200 → ok + revision", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 4 })));
    const v = await putUpstreams(VIEW, 3);
    expect(v).toEqual({ ok: true, revision: 4 });
  });

  it("409 → conflict + current_revision", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "revision_conflict", current_revision: 7 }, 409)));
    const v = await putUpstreams(VIEW, 3);
    expect(v).toEqual({ ok: false, kind: "conflict", current_revision: 7 });
  });

  it("400 invalid_config → invalid + issues 透出", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse({ error: "invalid_config", issues: ["u1: base_url must start with http:// or https://"] }, 400)),
    );
    const v = await putUpstreams(VIEW, 3);
    expect(v).toEqual({ ok: false, kind: "invalid", issues: ["u1: base_url must start with http:// or https://"] });
  });

  it("500 → failed + 状态短语", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({}, 500)));
    const v = await putUpstreams(VIEW, 3);
    expect(v).toMatchObject({ ok: false, kind: "failed", status: 500 });
  });
});

describe("aggregateModels", () => {
  it("upstreams → 模型目录投影（模型名/来源/source=upstream/host，多上游同模型各保留一行）", () => {
    const rows = aggregateModels(VIEW);
    expect(rows).toEqual([
      { model: "m1", source: "upstream", origin: "u1", host: "127.0.0.1:8007" },
      { model: "m2", source: "upstream", origin: "u1", host: "127.0.0.1:8007" },
      { model: "m2", source: "upstream", origin: "u2", host: "127.0.0.1:11434" },
      { model: "m3", source: "upstream", origin: "u2", host: "127.0.0.1:11434" },
    ]);
  });

  it("空 upstreams → 空目录", () => {
    expect(aggregateModels({ revision: 0, upstreams: {} })).toEqual([]);
  });
});

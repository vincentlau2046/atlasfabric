import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchKeysView, maskKey, putKeys } from "./keys";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

describe("keys client", () => {
  it("fetchKeysView → revision + keys", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 1, keys: [{ id: "e2e", key: "sk-e2e-local-0000000000000000" }] })));
    const v = await fetchKeysView();
    expect(v.revision).toBe(1);
    expect(v.keys[0].id).toBe("e2e");
  });

  it("putKeys 200 → ok；409 → conflict（verdict 与 upstreams 同形）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ revision: 2 })));
    expect(await putKeys({ revision: 1, keys: [{ id: "a", key: "sk-1" }] }, 1)).toEqual({ ok: true, revision: 2 });
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({ error: "revision_conflict", current_revision: 5 }, 409)));
    expect(await putKeys({ revision: 1, keys: [] }, 1)).toEqual({ ok: false, kind: "conflict", current_revision: 5 });
  });

  it("maskKey 只留末4位，完整值不出现", () => {
    expect(maskKey("sk-e2e-local-0000000000000000")).toBe("sk-…0000");
    expect(maskKey("sk-e2e-local-0000000000000000")).not.toContain("e2e-local");
    expect(maskKey("short")).toBe("sk-…");
  });
});

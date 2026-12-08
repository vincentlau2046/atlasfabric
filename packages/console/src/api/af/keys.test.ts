import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchKeysView } from "./keys";

afterEach(() => {
  vi.unstubAllGlobals();
});

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

// 块1 T1 RED：GET /admin/keys 真实脱敏形状（server.py 剥离 key/key_digest，
// 条目只有 id/ref 与安全元数据）。旧明文 fixture 掩盖了渲染崩溃与「脱敏列表
// 重组全量 PUT」的死结——本组用例固定真实契约，客户端不再提供明文回读面。
const REDACTED_VIEW = {
  revision: 3,
  keys: [
    { id: "local", ref: "keys/local", name: "local", created_at: "2026-12-08T00:00:00Z" },
    { id: "9a1b", ref: "keys/9a1b" }, // 旧种子条目可能只有 id+ref
  ],
};

describe("keys client（脱敏契约）", () => {
  it("fetchKeysView → revision + 脱敏条目（id/ref 必有，name/created_at 可选，无 key 字段）", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(REDACTED_VIEW)));
    const v = await fetchKeysView();
    expect(v.revision).toBe(3);
    expect(v.keys).toHaveLength(2);
    expect(v.keys[0].id).toBe("local");
    expect(v.keys[0].ref).toBe("keys/local");
    expect(v.keys[0].name).toBe("local");
    expect(v.keys[1].name).toBeUndefined();
    expect("key" in v.keys[0]).toBe(false);
    expect("key_digest" in v.keys[0]).toBe(false);
  });
});

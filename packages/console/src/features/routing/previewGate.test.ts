/** 预览三段门禁测试（P2 槽位11 段2；语义钉死 legacy previewWork :1506-1578）：
 * validate 非 2xx → 绝不冒充空 issues（http_fail 透真实原因）；validate 业务
 * 不通过 → invalid + issues；dry-run×2 任一失败 → http_fail；两协议均无
 * chosen → none_chosen；否则 ok。deps 注入（不碰全局 fetch）。 */
import { describe, expect, it } from "vitest";
import { runPreviewGate } from "./previewGate";
import type { PreviewDeps } from "./previewGate";

const WORK = { schema_version: 1, pools: {} };

function deps(partial: Partial<PreviewDeps>): PreviewDeps {
  return {
    validate: async () => ({ ok: true as const, valid: true, issues: [] }),
    dryRun: async (_pool: string, protocol: "openai" | "anthropic") =>
      ({ ok: true as const, proto: protocol, chosen: "c1", error: null }),
    ...partial,
  };
}

describe("runPreviewGate（validate → dry-run×2 三段门）", () => {
  it("两协议均有 chosen → ok（lines 携带选择）", async () => {
    const out = await runPreviewGate(WORK, "a", deps({}));
    expect(out).toEqual({
      validated: true, code: "ok", issues: [], detail: "",
      lines: [
        { proto: "openai", chosen: "c1", error: null },
        { proto: "anthropic", chosen: "c1", error: null },
      ],
    });
  });

  it("validate 业务不通过 → invalid + issues（绝不发 dry-run）", async () => {
    let dryRuns = 0;
    const out = await runPreviewGate(WORK, "a", deps({
      validate: async () => ({ ok: true as const, valid: false, issues: ["i1", "i2"] }),
      dryRun: async () => { dryRuns += 1; return { ok: true as const, proto: "openai" as const, chosen: null, error: null }; },
    }));
    expect(out.code).toBe("invalid");
    expect(out.validated).toBe(false);
    expect(out.issues).toEqual(["i1", "i2"]);
    expect(dryRuns).toBe(0);
  });

  it("validate 非 2xx → http_fail 透真实 HTTP 原因（绝不冒充空校验）", async () => {
    const out = await runPreviewGate(WORK, "a", deps({
      validate: async () => ({ ok: false as const, status: 403, error: "admin required" }),
    }));
    expect(out.code).toBe("http_fail");
    expect(out.validated).toBe(false);
    expect(out.detail).toContain("403");
    expect(out.detail).toContain("admin required");
  });

  it("validate 网络异常 → error + 异常消息", async () => {
    const out = await runPreviewGate(WORK, "a", deps({
      validate: async () => { throw new TypeError("network down"); },
    }));
    expect(out.code).toBe("error");
    expect(out.validated).toBe(false);
    expect(out.detail).toContain("network down");
  });

  it("dry-run 任一协议失败 → http_fail（failedProtos 进 detail）", async () => {
    const out = await runPreviewGate(WORK, "a", deps({
      dryRun: async (_p, proto) => proto === "openai"
        ? { ok: true as const, proto, chosen: "c1", error: null }
        : { ok: false as const, proto, error: "boom" },
    }));
    expect(out.code).toBe("http_fail");
    expect(out.detail).toContain("anthropic");
    expect(out.lines).toHaveLength(2);
  });

  it("两协议均无 chosen → none_chosen 阻止应用；单协议无候选 = 黄灯合法不阻止", async () => {
    const none: PreviewDeps["dryRun"] = async (_p, proto) =>
      ({ ok: true as const, proto, chosen: null, error: "no_ready_target" });
    const both = await runPreviewGate(WORK, "a", deps({ dryRun: none }));
    expect(both.code).toBe("none_chosen");
    expect(both.validated).toBe(false);
    const one = await runPreviewGate(WORK, "a", deps({
      dryRun: async (_p, proto) => proto === "openai"
        ? { ok: true as const, proto, chosen: "c1", error: null }
        : { ok: true as const, proto, chosen: null, error: "no_ready_target" },
    }));
    expect(one.code).toBe("ok");
    expect(one.validated).toBe(true);
  });

  it("work 引用原样传给 validate 与 dry-run（编辑态预览）", async () => {
    const seen: unknown[] = [];
    await runPreviewGate(WORK, "a", deps({
      validate: async (c) => { seen.push(c); return { ok: true as const, valid: true, issues: [] }; },
      dryRun: async (_p, _proto, c) => { seen.push(c); return { ok: true as const, proto: "openai" as const, chosen: null, error: null }; },
    }));
    expect(seen[0]).toBe(WORK);
    expect(seen[1]).toBe(WORK);
  });
});

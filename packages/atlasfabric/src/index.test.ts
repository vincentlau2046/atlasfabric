// @vitest-environment node —— fs + import.meta.url（file://）语义；jsdom 下 URL scheme 不是 file 会炸。
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { atlasfabricVersion } from "./index";

// 版本行契约（atlasfabric-plan §5 节奏）：@atlaswork/* 固定 0.1.x 只升 patch；
// CI 校验 tag == package.json version 的同源前提——导出身份与包版本一致。
describe("@atlaswork/atlasfabric 版本契约", () => {
  it("导出版本与 package.json 一致", () => {
    const pkg = JSON.parse(
      readFileSync(fileURLToPath(new URL("../package.json", import.meta.url)), "utf-8"),
    ) as { version: string };
    expect(atlasfabricVersion).toBe(pkg.version);
  });
});

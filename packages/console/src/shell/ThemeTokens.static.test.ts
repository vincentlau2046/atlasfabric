// @vitest-environment node —— fs + import.meta.url（file://）语义（jsdom 下
// URL scheme 是 http 会炸，cssIntegrity 同规）。
// S5 视觉系统机械门：shell.css 硬编码浅色色值清扫 + main.tsx 令牌全局引入。
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

describe("S5 令牌贯通机械门", () => {
  it("shell.css 无硬编码浅色色值（tokens 清扫）", () => {
    const css = readFileSync(fileURLToPath(new URL("./shell.css", import.meta.url)), "utf-8");
    const banned = ["#e5e7eb", "#eef2ff", "#f9fafb", "#f3f4f6", "#6b7280", "#b45309", "rgba(127, 127, 127"];
    const hits = banned.filter((hex) => css.toLowerCase().includes(hex.toLowerCase()));
    expect(hits).toEqual([]);
  });

  it("主内容宽使用 var(--main-max)（860px 放开至 1280px）", () => {
    const css = readFileSync(fileURLToPath(new URL("./shell.css", import.meta.url)), "utf-8");
    expect(css).toContain("max-width: var(--main-max)");
    expect(css).not.toContain("max-width: 860px");
  });

  it("main.tsx 全局引入 tokens.css + components.css + theme.css", () => {
    const main = readFileSync(fileURLToPath(new URL("../main.tsx", import.meta.url)), "utf-8");
    expect(main).toContain("@atlaswork/ui-kit/styles/tokens.css");
    expect(main).toContain("@atlaswork/ui-kit/components/components.css");
    expect(main).toContain("./theme.css");
  });

  it("theme.css 只做绑定：无颜色字面量（令牌单一源纪律）", () => {
    const css = readFileSync(fileURLToPath(new URL("../theme.css", import.meta.url)), "utf-8");
    // rgba 黑色投影属Drawer 组件（components.css）——本文件不允许出现 hex/rgba 字面量
    expect(css).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(css).not.toContain("rgba(");
  });
});

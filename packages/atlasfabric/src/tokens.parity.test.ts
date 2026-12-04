// @vitest-environment node —— fs + import.meta.url（file://）语义；jsdom 下 URL scheme 不是 file 会炸。
import { describe, expect, it } from "vitest";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * F1 token parity 钉（D4 附则的机械面）：tokens.css 的 token 集合必须与
 * InferFabric style.css 的 token 块（L1 :root / L2 dark :root / L2 light）
 * 完全一致——防「迁移期改值/加值只改一侧」漂移（plan §7 反问5 附则）。
 *
 * 源文件取自同级仓（双机 workdir 约定：~/Projects|projects/{InferFabric,atlasfabric}）；
 * CI（atlasfabric 仓 runner）无 InferFabric 时 skip——parity 门禁由双端本地验收承担
 * （plan §6「哪端跑什么」矩阵）。
 *
 * 注意：vitest 对 skip 的 describe 仍会执行套件体（收集期注册），故 readFileSync
 * 必须放在 it 体内——skip 的 it 体不执行，CI 上无同级仓也能安全收集。
 */
const IFF_STYLE = resolve(
  fileURLToPath(new URL("../../../../InferFabric/inferfabric/dashboard/fragments/style.css",
    import.meta.url)),
);

const styleExists = existsSync(IFF_STYLE);

/** 抓取 :root / [data-theme="light"] 顶层块内的 --x: 声明名（组件级 [data-theme] 选择器不带 { 紧随，不误中）。 */
function tokenNames(css: string): Set<string> {
  const names = new Set<string>();
  const re = /^(?::root|\[data-theme="light"\])\s*\{([^{}]*)\}/gm;
  let match: RegExpExecArray | null;
  while ((match = re.exec(css)) !== null) {
    for (const t of match[1].matchAll(/(--[a-z0-9-]+)\s*:/g)) names.add(t[1]);
  }
  return names;
}

describe.skipIf(!styleExists)("F1 token parity（tokens.css ↔ style.css）", () => {
  it("token 集合完全一致（双向）", () => {
    const fromStyle = tokenNames(readFileSync(IFF_STYLE, "utf-8"));
    const tokensPath = fileURLToPath(new URL("./styles/tokens.css", import.meta.url));
    const fromTokens = tokenNames(readFileSync(tokensPath, "utf-8"));
    expect([...fromTokens].sort()).toEqual([...fromStyle].sort());
  });

  it("语义层核心 token 在两侧齐备", () => {
    const tokensPath = fileURLToPath(new URL("./styles/tokens.css", import.meta.url));
    const names = tokenNames(readFileSync(tokensPath, "utf-8"));
    for (const t of ["--bg", "--surface", "--border", "--ink", "--accent", "--accent-ink",
                     "--ok", "--warn", "--crit", "--info", "--sp-1", "--radius-card"]) {
      expect(names.has(t)).toBe(true);
    }
  });
});

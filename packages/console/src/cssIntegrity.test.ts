// @vitest-environment node
// 读文件系统的完整性测试不需要 DOM；node 环境下 import.meta.url 才是真实
// 文件 URL（jsdom 环境会被替换成 http:，fileURLToPath 会炸）。
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

// 全仓 CSS 括号平衡门（2026-12-05 裁决）：routing.css 末尾规则曾漏闭合 `}`——
// 浏览器对 EOF 处未闭合块自动补齐，语法破损不报错、不进构建产物 diff，人眼难察。
// 此测试扫仓库全部 .css（排除 node_modules/dist/.git），去块注释后计 {} 深度，
// 深度非 0 即失败并点名文件，防同类破损再进仓。
const REPO_ROOT = fileURLToPath(new URL("../../../", import.meta.url));

function listCssFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) {
      if (name === "node_modules" || name === "dist" || name === ".git") continue;
      out.push(...listCssFiles(p));
    } else if (name.endsWith(".css")) {
      out.push(p);
    }
  }
  return out;
}

/** 去块注释后的 {} 深度；0 = 平衡（content 字符串内的花括号极端罕见，暂不处理）。 */
function unclosedDepth(css: string): number {
  const stripped = css.replace(/\/\*[\s\S]*?\*\//g, "");
  let depth = 0;
  for (const ch of stripped) {
    if (ch === "{") depth += 1;
    else if (ch === "}") depth -= 1;
  }
  return depth;
}

describe("cssIntegrity（全仓 CSS 括号平衡）", () => {
  it("仓库内所有 .css 去块注释后 {} 深度为 0", () => {
    const broken = listCssFiles(REPO_ROOT)
      .map((file) => ({ file, depth: unclosedDepth(readFileSync(file, "utf8")) }))
      .filter((entry) => entry.depth !== 0);
    expect(broken, "以下 CSS 文件 {} 不平衡（去块注释后深度 ≠ 0）").toEqual([]);
  });
});

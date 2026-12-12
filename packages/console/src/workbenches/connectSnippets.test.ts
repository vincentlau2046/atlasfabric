/* S7g（安全评审第八批）：接入片段序列化 + 池段规范映射。
 *
 * S7g-1：插值进生成片段的值按目标上下文序列化——POSIX shell 单引号包裹
 * （内部单引号 '\'' 转义，禁双引号插值形态）、TOML 基本字符串转义
 * （\\ \" 控制符 \uXXXX）、Python repr 形态字面量；三格式各一个往返 RED：
 * 值含引号/反斜杠/换行/;$(...) 元字符 → 粘贴目标解析回原字面量、无逃逸。
 *
 * S7g-2：/pool/<segment>/v1 的 segment = 池键剥**恰好一层** `fabric-` 前缀
 * （无前缀原样）再 encodeURIComponent。
 * 网关侧契约（server.py 实核钉住）：`_POOL_ENTRY_RE =
 * ^/pool/([^/]+)/v1/(chat/completions|messages|models)$`——段为 raw 路径段
 * （[^/]+，**无解码**），服务端 `forced_pool = f"fabric-{segment}"` 恰好补回
 * 一层前缀；两端映射 = 「剥一层 fabric- ↔ 补一层 fabric-」严格对齐。
 * encodeURIComponent 对规范池名空间（字母数字-）为恒等变换；需要百分号编码
 * 的键在 pool 路径入口不可寻址（服务端不解码，路径段含 / 亦不匹配）——
 * 该边界与 fabric-* 命名空间约定一致，在此如实钉住。 */
import { describe, expect, it } from "vitest";
import { buildConnectSnippet } from "./connectSnippets";

const NASTY = "a'b\\c\nd;$(e)\"f";

/* ── 粘贴目标解析器（各格式往返的判读面） ── */

/** TOML 基本字符串解析（RFC 4627 转义子集 + \uXXXX）。 */
function tomlUnquote(literal: string): string {
  if (!literal.startsWith('"') || !literal.endsWith('"')) {
    throw new Error(`非 TOML 基本字符串: ${literal}`);
  }
  const inner = literal.slice(1, -1);
  return inner.replace(/\\(u[0-9a-fA-F]{4}|.)/g, (_, esc: string) => {
    if (esc.startsWith("u")) return String.fromCharCode(parseInt(esc.slice(1), 16));
    const map: Record<string, string> = { "\\": "\\", '"': '"', n: "\n", r: "\r", t: "\t", b: "\b", f: "\f" };
    if (!(esc in map)) throw new Error(`非法 TOML 转义 \\${esc}`);
    return map[esc];
  });
}

/** Python 单引号字符串字面量解析（repr 形态）。 */
function pythonUnquote(literal: string): string {
  if (!literal.startsWith("'") || !literal.endsWith("'")) {
    throw new Error(`非 Python 单引号字面量: ${literal}`);
  }
  const inner = literal.slice(1, -1);
  return inner.replace(/\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)/g, (_, esc: string) => {
    if (esc.startsWith("u") || esc.startsWith("x")) {
      return String.fromCharCode(parseInt(esc.slice(1), 16));
    }
    const map: Record<string, string> = { "\\": "\\", "'": "'", n: "\n", r: "\r", t: "\t" };
    if (!(esc in map)) throw new Error(`非法 Python 转义 \\${esc}`);
    return map[esc];
  });
}

/** 单引号字面量扫描器（跨物理行——值可含换行，POSIX 单引号串合法跨行）。 */
function parseQuoted(s: string, start: number): { value: string; end: number } {
  if (s[start] !== "'") throw new Error(`非单引号起始: ${s.slice(start, start + 12)}`);
  let i = start + 1;
  let buf = "";
  while (i < s.length) {
    if (s[i] === "'") {
      if (s.slice(i, i + 4) === "'\\''") { buf += "'"; i += 4; continue; }
      return { value: buf, end: i + 1 };
    }
    buf += s[i];
    i += 1;
  }
  throw new Error("未闭合单引号字面量");
}

function shellValueOf(text: string, varName: string): string {
  const idx = text.indexOf(`export ${varName}=`);
  if (idx < 0) throw new Error(`缺 export ${varName} 行`);
  const at = idx + `export ${varName}=`.length;
  if (text[at] === "'") return parseQuoted(text, at).value;
  throw new Error(`非单引号包裹形态（双引号插值面禁用）: ${text.slice(at, at + 12)}`);
}

/* ── S7g-1：三格式往返 ── */

describe("S7g-1 片段序列化按目标格式", () => {
  it("POSIX shell：export 行单引号往返（含引号/反斜杠/换行/元字符，无逃逸）", () => {
    const out = buildConnectSnippet({ target: "claude-code", origin: NASTY });
    expect(out.text).toContain("export ANTHROPIC_BASE_URL='");  // 单引号形态（禁双引号插值）
    expect(shellValueOf(out.text, "ANTHROPIC_BASE_URL")).toBe(NASTY);  // 粘贴目标解析回原字面量
    expect(shellValueOf(out.text, "ANTHROPIC_AUTH_TOKEN")).toBe("<your-gateway-key>");
  });

  it("TOML：model/base_url 基本字符串转义往返", () => {
    const out = buildConnectSnippet({ target: "codex", origin: "http://127.0.0.1:9200", model: NASTY });
    const modelLine = out.text.split("\n").find((l) => l.startsWith("model ="));
    expect(modelLine).toBeDefined();
    // model = '<toml 字面量>'
    const literal = (modelLine as string).replace(/^model = /, "").trim();
    expect(literal.startsWith('"')).toBe(true);
    expect(tomlUnquote(literal)).toBe(NASTY);
    const baseUrlLine = out.text.split("\n").find((l) => l.startsWith("base_url ="));
    expect(tomlUnquote((baseUrlLine as string).replace(/^base_url = /, "").trim()))
      .toBe("http://127.0.0.1:9200/v1");
  });

  it("Python：model repr 形态字面量往返", () => {
    const out = buildConnectSnippet({ target: "openai", origin: "http://127.0.0.1:9200", model: NASTY });
    const modelLine = out.text.split("\n").find((l) => l.trim().startsWith("model="));
    expect(modelLine).toBeDefined();
    const literal = (modelLine as string).trim().replace(/^model=/, "").replace(/,$/, "");
    expect(literal.startsWith("'")).toBe(true);
    expect(pythonUnquote(literal)).toBe(NASTY);
  });

  it("插值形态约束：shell 行内不出现裸双引号包裹的插值（含 $()/反引号注入样例）", () => {
    for (const inject of ['x"; rm -rf / #', "x$(reboot)", "x`reboot`"]) {
      const out = buildConnectSnippet({ target: "claude-code", origin: inject });
      expect(shellValueOf(out.text, "ANTHROPIC_BASE_URL")).toBe(inject);
      expect(shellValueOf(out.text, "ANTHROPIC_AUTH_TOKEN")).toBe("<your-gateway-key>");
    }
  });
});

/* ── S7g-2：pool → URL 段规范映射 ── */

describe("S7g-2 pool→URL 段规范映射", () => {
  it("fabric-foo → /pool/foo/v1（剥一层）", () => {
    const out = buildConnectSnippet({ target: "openai", origin: "http://o", pool: "fabric-foo" });
    expect(out.endpoint_base).toBe("http://o/pool/foo/v1");
  });

  it("foo → /pool/foo/v1（无前缀原样）", () => {
    const out = buildConnectSnippet({ target: "openai", origin: "http://o", pool: "foo" });
    expect(out.endpoint_base).toBe("http://o/pool/foo/v1");
  });

  it("fabric-fabric-foo → /pool/fabric-foo/v1（恰好剥一层）", () => {
    const out = buildConnectSnippet({ target: "openai", origin: "http://o", pool: "fabric-fabric-foo" });
    expect(out.endpoint_base).toBe("http://o/pool/fabric-foo/v1");
  });

  it("claude-code 形段到池根（客户端自拼 /v1/messages；服务端补回 fabric- 前缀）", () => {
    const out = buildConnectSnippet({ target: "claude-code", origin: "http://o", pool: "fabric-a" });
    expect(out.endpoint_base).toBe("http://o/pool/a/v1");
    expect(out.base_url).toBe("http://o/pool/a");
  });
});

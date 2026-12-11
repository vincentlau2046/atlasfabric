/** S7-① 一键接入片段生成（O5 设计 §3.1：只读生成并真实复制剪贴板，
 * 不改宿主外部配置文件）。模板与 gateway connect.py build_payload 同源
 * （D3④ 零写盘 + 凭据占位脱敏——真实 key 永不出场，占位符由用户手填）。
 * S4 池独立路径前缀：/pool/<name>/v1 勾选后 base 携带池前缀——claude-code
 * 的 ANTHROPIC_BASE_URL 到池根（客户端自拼 /v1/messages），openai 系到
 * /pool/<name>/v1（chat/completions 直拼）。
 *
 * S7g（安全评审第八批）：
 * - 序列化按目标格式（S7g-1）：插值一律经格式专用字面量构造——POSIX shell
 *   单引号包裹（内部单引号 '\'' 转义，禁双引号插值形态——"$v" 语义面允许
 *   展开/命令替换，注入面不可接受）、TOML 基本字符串转义（\\ \" 控制符
 *   \uXXXX）、Python repr 形态字面量；往返测试钉死（connectSnippets.test.ts）。
 * - 池段规范映射（S7g-2）：segment = 池键剥**恰好一层** `fabric-` 前缀
 *   （无前缀原样）再 encodeURIComponent。网关侧契约（server.py 实核）：
 *   `_POOL_ENTRY_RE = ^/pool/([^/]+)/v1/(…)$` 段为 raw 路径段（无解码），
 *   服务端 forced_pool = `fabric-{segment}` 恰好补回一层前缀——两端
 *   「剥一层 ↔ 补一层」严格对齐；需要百分号编码的键在路径入口不可寻址
 *   （规范池名空间内编码为恒等变换）。 */
export type ConnectTarget = "claude-code" | "codex" | "openai";

export const KEY_PLACEHOLDER = "<your-gateway-key>";
export const MODEL_PLACEHOLDER = "<your-model>";

export interface ConnectSnippetInput {
  target: ConnectTarget;
  /** 网关根地址（控制台同源 origin——dist 由网关伺服） */
  origin: string;
  /** 绑定目标池名（fabric-*；null = 统一 /v1 面） */
  pool?: string | null;
  /** 模型名（池主力候选派生；null = 片段不冒模型行，openai SDK 占位标槽位） */
  model?: string | null;
}

export interface ConnectSnippet {
  target: ConnectTarget;
  base_url: string;
  endpoint_base: string;
  env: Record<string, string>;
  text: string;
}

/* ── S7g-1：目标格式字面量构造（纯函数；往返测试钉死） ── */

/** POSIX shell 单引号字面量：'…'，内部单引号 → '\''（关-转义-开）。 */
export function shQuote(v: string): string {
  return `'${v.replaceAll("'", `'\\''`)}'`;
}

/** TOML 基本字符串字面量：\\ \" 与控制符 \b \f \n \r \t / \uXXXX。 */
export function tomlBasicString(v: string): string {
  let out = "";
  for (const ch of v) {
    switch (ch) {
      case "\\": out += "\\\\"; break;
      case '"': out += '\\"'; break;
      case "\b": out += "\\b"; break;
      case "\f": out += "\\f"; break;
      case "\n": out += "\\n"; break;
      case "\r": out += "\\r"; break;
      case "\t": out += "\\t"; break;
      default: {
        const code = ch.codePointAt(0) ?? 0;
        out += code < 0x20 ? `\\u${code.toString(16).padStart(4, "0")}` : ch;
      }
    }
  }
  return `"${out}"`;
}

/** Python repr 形态单引号字面量：\\ \' 与控制符 \n \r \t / \uXXXX。 */
export function pythonLiteral(v: string): string {
  let out = "";
  for (const ch of v) {
    switch (ch) {
      case "\\": out += "\\\\"; break;
      case "'": out += "\\'"; break;
      case "\n": out += "\\n"; break;
      case "\r": out += "\\r"; break;
      case "\t": out += "\\t"; break;
      default: {
        const code = ch.codePointAt(0) ?? 0;
        out += code < 0x20 ? `\\u${code.toString(16).padStart(4, "0")}` : ch;
      }
    }
  }
  return `'${out}'`;
}

/* ── S7g-2：池键 → 路径段规范映射（剥恰好一层 fabric- 前缀） ── */

export function poolUrlSegment(pool: string): string {
  const stripped = pool.startsWith("fabric-") ? pool.slice("fabric-".length) : pool;
  return encodeURIComponent(stripped);
}

function poolBase(origin: string, pool: string | null | undefined, withV1: boolean): string {
  if (!pool) return withV1 ? `${origin}/v1` : origin;
  const root = `${origin}/pool/${poolUrlSegment(pool)}`;
  return withV1 ? `${root}/v1` : root;
}

/** 生成接入片段（纯函数；文案对齐 connect.py 三目标模板，插值按目标格式序列化）。 */
export function buildConnectSnippet(input: ConnectSnippetInput): ConnectSnippet {
  const { target, origin, model } = input;
  if (target === "claude-code") {
    const base = poolBase(origin, input.pool, false);
    const env: Record<string, string> = {
      ANTHROPIC_BASE_URL: base,
      ANTHROPIC_AUTH_TOKEN: KEY_PLACEHOLDER,
    };
    const lines = [
      `export ANTHROPIC_BASE_URL=${shQuote(base)}`,
      `export ANTHROPIC_AUTH_TOKEN=${shQuote(KEY_PLACEHOLDER)}`,
    ];
    if (model) {
      env.ANTHROPIC_MODEL = model;
      lines.push(`export ANTHROPIC_MODEL=${shQuote(model)}`);
    }
    return {
      target, base_url: base, endpoint_base: `${base}/v1`, env,
      text: lines.join("\n"),
    };
  }
  if (target === "codex") {
    const base = poolBase(origin, input.pool, true);
    const lines = [
      `export ATLASFABRIC_API_KEY=${shQuote(KEY_PLACEHOLDER)}`,
      "",
      "config.toml 片段（手工并入 ~/.codex/config.toml；本控制台只复制不写盘）：",
      "model_provider = \"atlasfabric\"",
      ...(model ? [`model = ${tomlBasicString(model)}`] : []),
      "[model_providers.atlasfabric]",
      "name = \"AtlasFabric Gateway\"",
      `base_url = ${tomlBasicString(base)}`,
      "wire_api = \"chat\"",
      "env_key = \"ATLASFABRIC_API_KEY\"",
    ];
    return {
      target, base_url: origin, endpoint_base: base,
      env: { ATLASFABRIC_API_KEY: KEY_PLACEHOLDER },
      text: lines.join("\n"),
    };
  }
  // openai SDK
  const base = poolBase(origin, input.pool, true);
  const lines = [
    `export ATLASFABRIC_BASE_URL=${shQuote(base)}`,
    `export ATLASFABRIC_API_KEY=${shQuote(KEY_PLACEHOLDER)}`,
    "",
    "import os",
    "",
    "from openai import OpenAI",
    "",
    "client = OpenAI(",
    '    base_url=os.environ["ATLASFABRIC_BASE_URL"],',
    '    api_key=os.environ["ATLASFABRIC_API_KEY"],',
    ")",
    "resp = client.chat.completions.create(",
    `    model=${pythonLiteral(model || MODEL_PLACEHOLDER)},`,
    '    messages=[{"role": "user", "content": "ping"}],',
    ")",
    "print(resp.choices[0].message.content)",
  ];
  return {
    target, base_url: origin, endpoint_base: base,
    env: { ATLASFABRIC_BASE_URL: base, ATLASFABRIC_API_KEY: KEY_PLACEHOLDER },
    text: lines.join("\n"),
  };
}

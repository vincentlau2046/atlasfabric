/** S7-① 一键接入片段生成（O5 设计 §3.1：只读生成并真实复制剪贴板，
 * 不改宿主外部配置文件）。模板与 gateway connect.py build_payload 同源
 * （D3④ 零写盘 + 凭据占位脱敏——真实 key 永不出场，占位符由用户手填）。
 * S4 池独立路径前缀：/pool/<name>/v1 勾选后 base 携带池前缀——claude-code
 * 的 ANTHROPIC_BASE_URL 到池根（客户端自拼 /v1/messages），openai 系到
 * /pool/<name>/v1（chat/completions 直拼）。 */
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

function poolBase(origin: string, pool: string | null | undefined, withV1: boolean): string {
  if (!pool) return withV1 ? `${origin}/v1` : origin;
  const root = `${origin}/pool/${encodeURIComponent(pool)}`;
  return withV1 ? `${root}/v1` : root;
}

/** 生成接入片段（纯函数；文案对齐 connect.py 三目标模板）。 */
export function buildConnectSnippet(input: ConnectSnippetInput): ConnectSnippet {
  const { target, origin, model } = input;
  if (target === "claude-code") {
    const base = poolBase(origin, input.pool, false);
    const env: Record<string, string> = {
      ANTHROPIC_BASE_URL: base,
      ANTHROPIC_AUTH_TOKEN: KEY_PLACEHOLDER,
    };
    const lines = [
      `export ANTHROPIC_BASE_URL="${base}"`,
      `export ANTHROPIC_AUTH_TOKEN="${KEY_PLACEHOLDER}"`,
    ];
    if (model) {
      env.ANTHROPIC_MODEL = model;
      lines.push(`export ANTHROPIC_MODEL="${model}"`);
    }
    return {
      target, base_url: base, endpoint_base: `${base}/v1`, env,
      text: lines.join("\n"),
    };
  }
  if (target === "codex") {
    const base = poolBase(origin, input.pool, true);
    const lines = [
      `export ATLASFABRIC_API_KEY="${KEY_PLACEHOLDER}"`,
      "",
      "config.toml 片段（手工并入 ~/.codex/config.toml；本控制台只复制不写盘）：",
      'model_provider = "atlasfabric"',
      ...(model ? [`model = "${model}"`] : []),
      "[model_providers.atlasfabric]",
      'name = "AtlasFabric Gateway"',
      `base_url = "${base}"`,
      'wire_api = "chat"',
      'env_key = "ATLASFABRIC_API_KEY"',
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
    `export ATLASFABRIC_BASE_URL="${base}"`,
    `export ATLASFABRIC_API_KEY="${KEY_PLACEHOLDER}"`,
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
    `    model="${model || MODEL_PLACEHOLDER}",`,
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

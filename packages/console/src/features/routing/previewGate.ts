/** 预览三段门禁（P2 槽位11 段2；legacy previewWork :1506-1578 的结构化移植）。
 * validate（静态）→ 不通过阻止一切；通过 → dry-run×2 携带编辑态 config。
 * HTTP 失败或两协议均无可用候选 → 阻止应用（单协议无候选 = 黄灯合法态）。
 * 「validate 非 2xx 绝不冒充空校验未通过」纪律：真实 HTTP 原因透出 detail。 */
import type { PoolProtocol } from "../../api/model-pools";

export type PreviewCode = "ok" | "invalid" | "http_fail" | "none_chosen" | "error";

/** 渲染行（legacy `proto → 选择 X / 无可用候选` 结构化形态）。 */
export interface PreviewLine {
  proto: PoolProtocol;
  chosen: string | null;
  error: string | null;
}

export interface PreviewOutcome {
  validated: boolean;
  code: PreviewCode;
  lines: PreviewLine[];
  /** invalid 时 = 服务端静态校验问题列表；其余空。 */
  issues: string[];
  /** http_fail/error 时的人话（HTTP 状态·error / 异常消息）；其余空。 */
  detail: string;
}

/** deps 注入：面板层由 api/model-pools 客户端装配（ApiError → ok:false），
 * 测试直接喂结果。 */
export interface PreviewDeps {
  validate: (config: Record<string, unknown>) => Promise<
    { ok: true; valid: boolean; issues: string[] } | { ok: false; status: number; error: string }
  >;
  dryRun: (pool: string, protocol: PoolProtocol, config?: Record<string, unknown>) => Promise<
    { ok: true; proto: PoolProtocol; chosen: string | null; error: string | null }
    | { ok: false; proto: PoolProtocol; error: string }
  >;
}

export async function runPreviewGate(
  work: Record<string, unknown>,
  pool: string,
  deps: PreviewDeps,
): Promise<PreviewOutcome> {
  let v: Awaited<ReturnType<PreviewDeps["validate"]>>;
  try {
    v = await deps.validate(work);
  } catch (e) {
    return { validated: false, code: "error", lines: [], issues: [],
             detail: (e as Error)?.message ?? String(e) };
  }
  if (!v.ok) {
    return { validated: false, code: "http_fail", lines: [], issues: [],
             detail: `HTTP ${v.status}${v.error ? ` · ${v.error}` : ""}` };
  }
  if (!v.valid) {
    return { validated: false, code: "invalid", lines: [], issues: v.issues || [], detail: "" };
  }
  const lines: PreviewLine[] = [];
  const failedProtos: string[] = [];
  for (const proto of ["openai", "anthropic"] as const) {
    try {
      const r = await deps.dryRun(pool, proto, work);
      if (!r.ok) {
        failedProtos.push(r.proto);
        lines.push({ proto: r.proto, chosen: null, error: r.error });
      } else {
        lines.push({ proto: r.proto, chosen: r.chosen, error: r.error });
      }
    } catch (e) {
      failedProtos.push(proto);
      lines.push({ proto, chosen: null, error: (e as Error)?.message ?? String(e) });
    }
  }
  if (failedProtos.length) {
    return { validated: false, code: "http_fail", lines, issues: [],
             detail: `HTTP ${failedProtos.join("/")}` };
  }
  const noneChosen = lines.every((l) => !l.chosen);
  if (noneChosen) {
    return { validated: false, code: "none_chosen", lines, issues: [], detail: "" };
  }
  return { validated: true, code: "ok", lines, issues: [], detail: "" };
}

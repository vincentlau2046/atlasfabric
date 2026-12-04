/** 状态总览类型化客户端（P2 槽位9；契约源 = InferFabric api-spec
 * /api/anomalies GET + /switch|/reconcile|/reload-config|/reset POST）。
 * 语义钉死 legacy overview.js：C 期契约 §C3 严格结果判定（200 业务失败
 * 不报成功；body 不可解析 = 结果无法确认；release 白名单无 status 逃逸）、
 * 失败文案 verbatim + 120 字符截断（F11）。 */
import { ApiError, apiFetch } from "./client";

export type SystemAction = "release" | "reconcile" | "reload" | "reset";

export interface AnomalyEvent {
  ts?: number;
  severity?: string;
  message?: string;
  [k: string]: unknown;
}

/** legacy OPS 表（文案 verbatim——F8 共享模式停多个在役模型如实覆盖）。 */
export const SYSTEM_OPS: Record<
  SystemAction,
  { url: string; body: unknown; confirm?: { title: string; body: string; danger?: boolean }; ok: string }
> = {
  release: {
    url: "/switch",
    body: { model: "idle" },
    confirm: {
      title: "释放 GPU",
      body: "释放 GPU，停止当前全部在役模型（共享模式下可能是多个）。确定？",
      danger: true,
    },
    ok: "GPU 已释放",
  },
  reconcile: { url: "/reconcile", body: null, ok: "已重新校准状态" },
  reload: { url: "/reload-config", body: null, ok: "配置已重载" },
  reset: {
    url: "/reset",
    body: null,
    confirm: {
      title: "强制重置",
      body: "强制重置 GPU 状态。会 SIGKILL 所有模型进程。确定？",
      danger: true,
    },
    ok: "已强制重置",
  },
};

/** F11：上游诊断原文截断后进提示（去换行、限长），不整段透出。 */
function trimMsg(m: unknown): string {
  const s = String(m == null ? "" : m).replace(/\s+/g, " ").trim();
  return s.length > 120 ? s.slice(0, 117) + "…" : s;
}

export interface AnomalyPage {
  events: AnomalyEvent[];
  count: number;
}

/** 最近异常 top3（legacy renderAnoms 同款载荷；no-store 同 legacy fetch 选项）。 */
export async function fetchAnomalyTop(): Promise<AnomalyPage> {
  const { data } = await apiFetch<AnomalyPage>("/api/anomalies?limit=3", {
    cache: "no-store",
  });
  return data;
}

/** 已保留警告数（severity=warning 环形缓冲；F6 limit=500 取环全量；
 * count 缺失回退 events.length——legacy F-F 同款兜底）。 */
export async function fetchWarnCount(): Promise<number> {
  const { data } = await apiFetch<AnomalyPage>(
    "/api/anomalies?severity=warning&limit=500",
    { cache: "no-store" },
  );
  return data.count != null ? data.count : (data.events?.length ?? 0);
}

export interface OpResult {
  ok: boolean;
  message: string;
  /** true = 面板应触发快照强刷（legacy store.forceRefresh 同款）。 */
  refresh: boolean;
  /** true = message 原样展示（不带「操作失败: 」前缀）——legacy 部分失败
   * toast 同款（配置部分重载失败（N 项）本身已是完整诊断）。 */
  bare?: boolean;
}

/** 系统操作执行（legacy doSystemOps run() 同形；确认弹窗由面板承载——
 * op.confirm 元数据驱动，取消零请求）。
 * - HTTP 失败 → error/message 提取（apiErrorMessage 同序）；
 * - 200 但 body 不可解析 → 「操作结果无法确认」（F8：不报成功）；
 * - 200 内嵌 status:error → message/error 兜底链；
 * - release 白名单：非 switched/already_active 落点不报成功；
 * - reload 部分失败（failed 非空）→ 失败计数文案 + 仍需刷新；
 * - reconcile 成功 → 状态后缀「已重新校准状态（X）」。 */
export async function systemOp(action: SystemAction): Promise<OpResult> {
  const op = SYSTEM_OPS[action];
  if (!op) throw new Error("未知操作: " + action);
  try {
    const { data } = await apiFetch<Record<string, unknown> | null>(op.url, {
      method: "POST",
      body: op.body ? JSON.stringify(op.body) : undefined,
    });
    if (data == null || typeof data !== "object") {
      return { ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false };
    }
    if (data.status === "error") {
      return {
        ok: false,
        message: trimMsg(
          (typeof data.message === "string" && data.message) ||
            (typeof data.error === "string" && data.error) ||
            "操作未成功，请刷新状态确认",
        ),
        refresh: false,
      };
    }
    if (
      action === "release" &&
      data.status !== "switched" &&
      data.status !== "already_active"
    ) {
      return {
        ok: false,
        message: trimMsg(
          (typeof data.message === "string" && data.message) ||
            `释放未完成（${data.status || "无状态"}）`,
        ),
        refresh: false,
      };
    }
    if (action === "reload" && Array.isArray(data.failed) && data.failed.length) {
      return {
        ok: false,
        bare: true, // legacy toast 原文无「操作失败: 」前缀（overview.js:806-810）
        message: `配置部分重载失败（${data.failed.length} 项）`,
        refresh: true,
      };
    }
    let okMsg = op.ok;
    if (action === "reconcile" && data.status) okMsg = `${op.ok}（${String(data.status)}）`;
    return { ok: true, message: okMsg, refresh: true };
  } catch (e) {
    // 200 但 body 不可解析（apiFetch 的 res.json() 抛 SyntaxError）→ 结果
    // 无法确认（legacy F8 同款，不报成功也不透出解析错误原文）
    if (e instanceof SyntaxError) {
      return { ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false };
    }
    const raw = e instanceof ApiError ? apiErrorMessage(e) : (e as Error)?.message;
    return { ok: false, message: trimMsg(raw ?? e), refresh: false };
  }
}

function apiErrorMessage(err: ApiError): string {
  let parsed: Record<string, unknown> | null = null;
  try {
    const raw = JSON.parse(err.body ?? "") as unknown;
    if (raw !== null && typeof raw === "object") parsed = raw as Record<string, unknown>;
  } catch { /* 非 JSON body：走 HTTP 状态短语 */ }
  if (parsed) {
    if (typeof parsed.error === "string" && parsed.error) return parsed.error;
    if (typeof parsed.message === "string" && parsed.message) return parsed.message;
  }
  return `HTTP ${err.status}`;
}

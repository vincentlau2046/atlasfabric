/** 模型工作台类型化客户端（P2 槽位8；契约源 = InferFabric api-spec
 * /switch|/stop|/sleep|/wake（C 期 §C3）+ /admin/tune/*（D5 场景预设）+
 * /admin/model-pools GET（E2-B1 在池索引））。
 *
 * 契约要点（legacy inference.js doModelAction 逐一同形）：
 * - 控制面零凭证（issue #47，无 401 路径）；HTTP 非 2xx → ApiError，body
 *   {error|message} 经 apiErrorMessage 提取人话；
 * - /switch 200 内嵌失败语义（受管闸拒绝 status:error + hint/action；回滚
 *   rollback:succeeded；落点不符 model 不一致）由本模块判定，返回
 *   ModelActionResult（refresh 标志 = 是否需要 forceRefresh 快照）；
 * - /stop|/sleep|/wake 200 内嵌 status:error 不能报成功；body 不可解析 =
 *   结果无法确认；
 * - 在池索引只收 kind=local 候选（云端候选绝不落到本地卡），priority
 *   null → '—'。 */
import { ApiError, apiFetch, apiErrorMessage } from "./client";
import { fetchModelPoolsView } from "./model-pools";
import type { components } from "./schema";

export type SwitchResponse = components["schemas"]["SwitchResponse"];
export type TuneScenariosResponse = components["schemas"]["TuneScenariosResponse"];
export type TunePreviewResponse = components["schemas"]["TunePreviewResponse"];
export type TuneApplyResponse = components["schemas"]["TuneApplyResponse"];
export type ModelPoolsView = components["schemas"]["ModelPoolsView"];

export type ModelAction = "switch" | "stop" | "sleep" | "wake";

export type ModelActionResult =
  | { ok: true; message: string }
  | { ok: false; message: string; refresh: boolean };

/** 「在池」条目：priority null → '—'（legacy buildPoolIndex 同形）。 */
export interface PoolEntry {
  pool: string;
  priority: number | "—";
}

/** /admin/model-pools 视图 → local 模型名 → [{pool, priority}]。
 * kind=cloud 候选不进本索引。 */
export function buildPoolIndex(
  def: ModelPoolsView | null | undefined,
): Record<string, PoolEntry[]> {
  const idx: Record<string, PoolEntry[]> = {};
  const pools = def?.pools ?? {};
  for (const pname of Object.keys(pools)) {
    for (const c of pools[pname]?.candidates ?? []) {
      if (!c || c.kind !== "local" || !c.target) continue;
      (idx[c.target] = idx[c.target] ?? []).push({
        pool: pname,
        priority: c.priority == null ? "—" : c.priority,
      });
    }
  }
  return idx;
}

/** 取池定义并建在池索引（提示性 UI 数据源；失败由消费方静默降级为 {}）。 */
export function fetchPoolIndex(): Promise<Record<string, PoolEntry[]>> {
  // ruling ②（槽位11段2）：GET /admin/model-pools 消费收敛到共享读取层
  // model-pools.ts，本页只保留本地模型投影（kind=local、priority null → '—'）。
  return fetchModelPoolsView().then(buildPoolIndex);
}

const OP_OK: Record<ModelAction, string> = {
  switch: " 已切换",
  stop: " 已停止",
  sleep: " 休眠中",
  wake: " 唤醒中",
};
const OP_URL: Record<ModelAction, string> = {
  switch: "/switch",
  stop: "/stop",
  sleep: "/sleep",
  wake: "/wake",
};

/** 模型生命周期操作。返回结果判据与 legacy 逐字同形（含 refresh 标志）；
 * 仅未知操作抛错（面板显式提示）。 */
export async function modelAction(name: string, action: ModelAction): Promise<ModelActionResult> {
  const url = OP_URL[action];
  if (!url) throw new Error(`未知操作: ${action}`);
  let data: unknown;
  try {
    ({ data } = await apiFetch<unknown>(url, { method: "POST", json: { model: name } }));
  } catch (err) {
    // 200 但响应体不可解析（apiFetch 的 res.json() SyntaxError）：
    // stop/sleep/wake = 结果无法确认（legacy §C3/F8 同款文案）；
    // switch 与 legacy 同形——解析异常直抛（面板通用 catch 兜底）。
    if (!(err instanceof ApiError) && action !== "switch") {
      return { ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false };
    }
    return { ok: false, message: apiErrorMessage(err), refresh: false };
  }
  if (action === "switch") {
    const r = (data ?? {}) as SwitchResponse;
    const status = r.status;
    if (status !== "switched" && status !== "already_active") {
      // issue #49：受管闸拒绝自解释 — hint（人话）优先于 message（英文原文）
      let em = (typeof r.hint === "string" && r.hint)
        || (typeof r.error === "string" && r.error)
        || (typeof r.message === "string" && r.message)
        || "切换结果无效，请刷新状态确认";
      if (r.action) em += `。下一步：${r.action}`;
      return { ok: false, message: em, refresh: false };
    }
    if (r.rollback === "succeeded") {
      return {
        ok: false,
        message: `切换到 ${name} 失败，已恢复 ${r.model || "原模型"}`,
        refresh: true,
      };
    }
    if (r.model && r.model !== name) {
      return { ok: false, message: `切换未完成：当前模型为 ${r.model}`, refresh: true };
    }
    return { ok: true, message: status === "already_active" ? `${name} 已在运行` : `${name}${OP_OK.switch}` };
  }
  // C 期契约 §C3：stop/sleep/wake 200 中的 status:error 不能报成功；
  // 200 但响应体不可解析 = 结果无法确认 → 不报成功
  const body = (data ?? null) as { status?: string; message?: string; error?: string } | null;
  if (body == null) {
    return { ok: false, message: "操作结果无法确认，请刷新状态核对", refresh: false };
  }
  if (body.status === "error") {
    return {
      ok: false,
      message: body.message || body.error || "操作未成功，请刷新状态确认",
      refresh: false,
    };
  }
  return { ok: true, message: `${name}${OP_OK[action]}` };
}

/** 场景弹窗阶段 1：选择集 + 当前生效（D5：后端直读应用层文件）。 */
export function fetchScenarios(model: string): Promise<TuneScenariosResponse> {
  return apiFetch<TuneScenariosResponse>(
    `/admin/tune/scenarios?model=${encodeURIComponent(model)}`,
  ).then(({ data }) => data);
}

/** 场景弹窗阶段 2：差异预览（diff + issues + clamp_notes；不写盘）。 */
export function fetchTunePreview(model: string, preset: string): Promise<TunePreviewResponse> {
  return apiFetch<TunePreviewResponse>(
    `/admin/tune/preview?model=${encodeURIComponent(model)}&preset=${encodeURIComponent(preset)}`,
  ).then(({ data }) => data);
}

/** 场景弹窗阶段 3：应用并重启（失败自动回滚由后端完成；HTTP 500 =
 * failed_* 状态，body 仍为完整结果——错误消息经 apiErrorMessage 提取）。 */
export function applyTune(model: string, preset: string): Promise<TuneApplyResponse> {
  return apiFetch<TuneApplyResponse>("/admin/tune", {
    method: "POST",
    json: { model, preset, restart: true },
  }).then(({ data }) => data);
}

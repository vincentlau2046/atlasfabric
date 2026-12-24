// W1 · T-21（FR-21/AC-21，0.1.60）：公共数据视图六态——首次载入/空结果/
// 刷新中/旧数据/无权限/失败（正常有数为第七隐形态）。纪律：
// - 刷新失败保留最近成功时间（lastSuccessAt，旧数据态如实标注，不闪空）；
// - 权限撤销清空敏感内容由各工作台凭据门承担（本组件只呈现 no-permission
//   相，不做数据清除语义）；
// - 迟到响应丢弃由 react-query queryKey（路由/筛选派生）承担——key 换代后
//   旧代响应不进新代缓存（切路由即换代，FR-21「切换路由后丢弃迟到响应」）。
import { type ReactNode } from "react";

export type AsyncPhase =
  | "loading"        // 首次载入（无数据且在取）
  | "empty"          // 空结果（数据在，谓词判空）
  | "refreshing"     // 刷新中（有数据且在取——旧数据在场不闪空）
  | "stale"          // 旧数据（上次刷新失败但有最近成功数据）
  | "no-permission"  // 无权限（受限段，键位引导）
  | "error"          // 失败（无数据可回退）
  | "ok";            // 正常有数

export interface AsyncViewInput {
  isPending: boolean;
  isError: boolean;
  isFetching: boolean;
  dataUpdatedAt: number;
  data: unknown;
  /** 受限判定（凭据门降级形）；缺省=不受限。消费 restricted_sections
   * （C3 受限骨架先例收编为组件态，不另造判定——评审 W1-3 ②）。 */
  restricted?: boolean;
  /** 空结果谓词（数据在但业务为空）；缺省=undefined/null 判空 */
  isEmpty?: (data: unknown) => boolean;
  /** 配置代次漂移（块2 version 令牌对比结果由调用方传入）——W1-3 ①：
   * 「数据过期」标注的唯一 staleness 源=块2 config_version 令牌，经此入参
   * 消费；本组件禁另建时间窗过期判定（防双真相）。 */
  configVersionDrift?: boolean;
}

export interface AsyncView {
  phase: AsyncPhase;
  /** 最近成功时间（epoch ms；stale 态展示用，无成功取数=null） */
  lastSuccessAt: number | null;
}

export function asyncView(input: AsyncViewInput): AsyncView {
  const { isPending, isError, isFetching, dataUpdatedAt, data,
          restricted = false, isEmpty, configVersionDrift = false } = input;
  const lastSuccessAt = dataUpdatedAt > 0 ? dataUpdatedAt : null;
  if (restricted) return { phase: "no-permission", lastSuccessAt };
  if (isPending) return { phase: "loading", lastSuccessAt };
  if (isError) {
    // 刷新失败保留最近成功数据（stale）≠ 首取失败（error）
    return { phase: lastSuccessAt !== null ? "stale" : "error", lastSuccessAt };
  }
  if (configVersionDrift) {
    // 配置代次漂移=数据相对当前配置已旧（唯一过期判定源=块2 令牌，W1-3 ①）
    return { phase: "stale", lastSuccessAt };
  }
  const hasData = data !== undefined && data !== null;
  if (hasData && isEmpty?.(data)) return { phase: "empty", lastSuccessAt };
  if (isFetching) return { phase: "refreshing", lastSuccessAt };
  if (!hasData) return { phase: "empty", lastSuccessAt };
  return { phase: "ok", lastSuccessAt };
}

export const ASYNC_PHASE_TEXT: Record<Exclude<AsyncPhase, "ok">, string> = {
  loading: "首次载入中…",
  empty: "空结果",
  refreshing: "刷新中…",
  stale: "旧数据（上次刷新失败，显示最近成功结果）",
  "no-permission": "权限不足（此段需钥匙）",
  error: "请求失败",
};

/** 六态占位段（ok 相由调用方渲染数据；非 ok 相统一 testid 供断言）。 */
export function AsyncPlaceholder({ phase, lastSuccessAt, children }: {
  phase: AsyncPhase; lastSuccessAt: number | null; children?: ReactNode;
}) {
  if (phase === "ok") return <>{children}</>;
  const text = ASYNC_PHASE_TEXT[phase];
  const when = lastSuccessAt !== null
    ? `（最近成功 ${new Date(lastSuccessAt).toLocaleTimeString()}）` : "";
  return (
    <p className="af-sb__hint af-product__muted" role="status" aria-live="polite"
       data-testid={`async-${phase}`}>
      {text}
      {phase === "stale" || phase === "refreshing" ? when : ""}
      {children}
    </p>
  );
}

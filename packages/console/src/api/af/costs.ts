// C3 · T-20（FR-20/AC-20，0.1.59）：/api/metrics/costs 窗口成本聚合消费面。
// 金额为网关读时派生的精确十进制字符串（展示层才舍入）；四态语义见
// docs/architecture/af-native-api-contract.md /api/metrics/costs 行。
// 提示不参与选路（D5 裁决）；budget_warning token 口径独立不受影响。
import { apiFetch } from "../client";

export type CostWindowName = "24h" | "7d" | "30d";
/** 四态（整体层 C3-A）：reached≥阈值 / incomplete<阈值且有未知项 / unset 无阈值 / ok<阈值且证据完整。 */
export type CostStatus = "reached" | "incomplete" | "unset" | "ok";

export interface CostGroup {
  provider: string;
  currency: string | null;
  estimated_amount: string | null;
  estimated_count: number;
  unknown_count: number;
  missing_price_count: number;
  unpriced_count: number;
  unsupported_unit_count: number;
  threshold: string | null;
  status: CostStatus;
}

export interface CostsWindow {
  as_of: string;
  window: CostWindowName;
  from: string;
  to: string;
  display_enabled: boolean;
  /** 凭据门内段（整体层裁决 ③：status+threshold 组合可泄漏金额区间） */
  by_currency?: CostGroup[];
  unpriced_count: number;
  unknown_count: number;
  missing_price_count: number;
  unsupported_unit_count: number;
  legacy_unattributed_requests: number;
  coverage_incomplete: boolean;
  metering_failures_total: number;
  restricted_sections?: ("by_currency")[];
}

export async function fetchCostsWithKey(
  window: CostWindowName,
  key: string | null,
): Promise<CostsWindow> {
  const { data } = await apiFetch<CostsWindow>(`/api/metrics/costs?window=${window}`, {
    headers: key ? { Authorization: `Bearer ${key}` } : {},
  });
  return data;
}

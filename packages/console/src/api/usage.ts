/** 用量数据端点类型化客户端（P2 槽位6；契约源 = InferFabric
 * api-spec/openapi.yaml「用量数据」段）。只读双源：monitor-report（同快照
 * 报告，单遍键集扫描，绝不周期轮询）+ device_power（聚合流功耗序列，
 * 聚合区间与报告窗口系统性错位——金额旁必须披露）。 */
import { apiFetch } from "./client";
import type { components } from "./schema";

export type MonitorReportResponse = components["schemas"]["MonitorReportResponse"];
export type MonitorReportTotals = components["schemas"]["MonitorReportTotals"];
export type MonitorReportModelRow = components["schemas"]["MonitorReportModelRow"];
export type MonitorReportAgentRow = components["schemas"]["MonitorReportAgentRow"];
export type MonitorReportSeriesBucket = components["schemas"]["MonitorReportSeriesBucket"];
export type DevicePowerResponse = components["schemas"]["DevicePowerResponse"];

export type UsageWindow = "1h" | "24h" | "7d" | "30d";
export type UsageScope = "all" | "local" | "cloud";
export type PowerGran = "hour" | "day" | "week" | "month";

/** 同快照用量报告。400=window/scope 非法；500=报告暂不可取。 */
export function fetchMonitorReport(window: UsageWindow, scope: UsageScope = "all") {
  return apiFetch<MonitorReportResponse>(
    `/api/monitor-report?window=${window}&scope=${scope}`,
  ).then(({ data }) => data);
}

/** 设备功耗序列（GPU 板卡估算，非整机电费）。窗口→gran 映射由调用方做
 * （legacy usage.js WIN_GRAN：1h→hour、24h→day、7d→week、30d→month）。 */
export function fetchDevicePower(gran: PowerGran) {
  return apiFetch<DevicePowerResponse>(`/api/device_power?gran=${gran}`)
    .then(({ data }) => data);
}

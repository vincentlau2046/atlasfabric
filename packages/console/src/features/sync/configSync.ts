// 块2 T1：版本同步层基元。块1 定稿的 GET /admin/config/version 是唯一版本源
//（instance + revisions + config_version + integrity；no-store、无秘密——
// 服务端契约见 config-domain-effect-matrix.md）。本层职责：
//   ① App 级单一版本轮询（B2-1：2s——5s 端到端验收预算下 5s 轮询必破线；
//      轻量端点无正文，成本可忽略），页面投影一律由版本驱动，不再自建定时器；
//   ② 代变更（同实例 token 前移 或 实例更换=重启/回滚）→ 失效全部 af- 投影
//      缓存（不比较单调数字——Ruling T4-a）；首次取到不算变更；
//   ③ 焦点/重连对账（B2-4：K1 最小例外——仅本 query 开 focus 重取；
//      online 事件显式 refetch）；
//   ④ 离线标旧：取版本失败 = 一切投影可能过期，stale=true 由页面呈现
//      「数据可能已过期」，恢复后自动追平。
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";

export interface ConfigVersionView {
  instance: string;
  revisions: { profiles: number; bindings: number; keys: number };
  config_version: string;
  integrity: Record<string, string>;
}

export async function fetchConfigVersion(): Promise<ConfigVersionView> {
  const res = await fetch("/admin/config/version", {
    headers: { "Cache-Control": "no-store" },
  });
  if (!res.ok) throw new Error(`config/version ${res.status}`);
  return (await res.json()) as ConfigVersionView;
}

export function configVersionQueryOptions() {
  return {
    queryKey: ["af-config-version"] as const,
    queryFn: fetchConfigVersion,
    refetchInterval: 2000,
    refetchOnWindowFocus: true, // B2-4：K1 的最小例外（仅此 query）
    staleTime: 0,
    retry: 1,
    retryDelay: 250, // 本地回环端点：快速重试（测试断言窗 ≤1s）
  };
}

/** 投影失效谓词：af- 前缀的业务投影；版本查询自身除外（不自失效）。 */
function isProjectionKey(key: readonly unknown[]): boolean {
  const head = key[0];
  return typeof head === "string" && head.startsWith("af-")
    && head !== "af-config-version";
}

export function useConfigSync(): { data?: ConfigVersionView; stale: boolean } {
  const qc = useQueryClient();
  const query = useQuery(configVersionQueryOptions());
  // 代变更检测：与上一次成功快照比对（token 或 instance 不同即变更）。
  // 首次成功只登记基线（「重取基线」语义），不触发失效。
  const lastRef = useRef<{ token?: string; instance?: string }>({});
  const data = query.data;
  useEffect(() => {
    if (!data) return;
    const prev = lastRef.current;
    const changed = prev.token !== undefined
      && (prev.token !== data.config_version || prev.instance !== data.instance);
    lastRef.current = { token: data.config_version, instance: data.instance };
    if (changed) {
      void qc.invalidateQueries({ predicate: (q) => isProjectionKey(q.queryKey) });
    }
  }, [data, qc]);
  // 重连对账：网络恢复立即取版本（离线窗内错过的代在最短路径追平）。
  useEffect(() => {
    const onOnline = () => { void qc.refetchQueries({ queryKey: ["af-config-version"] }); };
    window.addEventListener("online", onOnline);
    return () => window.removeEventListener("online", onOnline);
  }, [qc]);
  return { data, stale: query.isError };
}

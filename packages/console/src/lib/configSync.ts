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
import { useEffect, useRef, useState } from "react";

export interface ConfigVersionView {
  instance: string;
  revisions: { profiles: number; bindings: number; keys: number };
  config_version: string;
  integrity: Record<string, string>;
}

export async function fetchConfigVersion(): Promise<ConfigVersionView> {
  // no-store 是响应侧指令（服务端块1 已落实）；请求头语义错位，不发送（N3）
  const res = await fetch("/admin/config/version");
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

/* Q09 T1（0.1.44 工单 39cc）：双标签页草稿保护——版本轮询判冲突。
 * 语义：草稿建立时登记基线（instance+config_version）；此后轮询发现远端代
 * 推进 ∧ 草稿仍在 → 冲突态。**草稿绝不静默覆盖**：冲突不自动丢弃/不自动
 * 应用远端，三动作显式裁决——[对比差异]（POST /admin/config/diff，调用方）
 * / [保留草稿重刷基线]（rebase）/ [放弃草稿加载最新]（discard+失效 af- 投影）。
 * 实例更换（重启/回滚）不判冲突——旧实例的草稿基线失效走 discard 提示面。 */
export interface ConfigDraftGuard {
  /** 冲突态：远端代推进 ∧ 本地草稿在场（同一实例） */
  conflict: boolean;
  latest?: ConfigVersionView;
  /** 草稿在场基线（null=无草稿） */
  draft: { instance: string; baselineVersion: string } | null;
  markDraft(instance: string, baselineVersion: string): void;
  /** 保留草稿重刷基线：基线 := 最新版（草稿内容不动） */
  rebase(): void;
  /** 放弃草稿加载最新：清草稿 + 失效全部 af- 投影 */
  discard(): void;
}

export function useConfigDraftGuard(): ConfigDraftGuard {
  const qc = useQueryClient();
  const { data } = useQuery(configVersionQueryOptions());
  const [draft, setDraft] = useState<{ instance: string; baselineVersion: string } | null>(null);
  const latest = data;
  const conflict = !!(draft && latest
    && latest.instance === draft.instance
    && latest.config_version !== draft.baselineVersion);
  return {
    conflict,
    latest,
    draft,
    markDraft: (instance, baselineVersion) => setDraft({ instance, baselineVersion }),
    rebase: () => {
      if (latest) setDraft({ instance: latest.instance, baselineVersion: latest.config_version });
    },
    discard: () => {
      setDraft(null);
      void qc.invalidateQueries({ predicate: (q) => isProjectionKey(q.queryKey) });
    },
  };
}

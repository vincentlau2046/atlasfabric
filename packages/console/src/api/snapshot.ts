import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ApiError } from "./client";

/**
 * F3 快照轮询（单一轮询源契约，plan §4 F3 必实现项）：
 * - /api/snapshot 为唯一轮询端点（openapi.yaml §/api/snapshot 为契约源）；
 * - ETag（If-None-Match）：304 → 保持现显示数据（等价 legacy store.js:48）；
 * - 乱序守卫（_reqSeq 等价，store.js:130-137）：迟到的旧响应不回写缓存、
 *   不改写 ETag（v7.12.19 F2 修复的语义在类型化客户端延续）；
 * - 轮询间隔 3s = legacy 间隔（N1 轮询语义不降级）。
 */
export type Snapshot = Record<string, unknown>; // P1b：换 openapi 生成的 Snapshot 类型

export const SNAPSHOT_POLL_MS = 3000;

export class SnapshotClient {
  private etag: string | null = null;
  private last: Snapshot | null = null;
  private seq = 0;

  async fetch(force = false): Promise<Snapshot> {
    const seq = ++this.seq;
    const headers: Record<string, string> = {};
    if (this.etag && !force) headers["If-None-Match"] = this.etag;
    const res = await fetch("/api/snapshot", { headers, cache: "no-store" });
    if (res.status === 304) {
      if (this.last) return this.last;
      throw new ApiError(304, "304 without cached snapshot");
    }
    if (!res.ok) {
      const text = await res.text().catch(() => "");
      throw new ApiError(res.status, text.slice(0, 200) || res.statusText, text);
    }
    const data = (await res.json()) as Snapshot;
    // 乱序守卫：本响应已不是最新请求 → 整体丢弃（不写 last、不写 etag）。
    // 极端首拉竞态（无 last 可保）时返回自身数据但不落缓存，待新序结果覆盖。
    if (seq !== this.seq) {
      return this.last ?? data;
    }
    this.last = data;
    this.etag = res.headers.get("ETag");
    return data;
  }

  /** 强制下轮跳过 If-None-Match（用户显式刷新入口）。 */
  force() {
    this.etag = null;
  }

  /** 测试与 P1b 岛注入口。 */
  __test_reset(last: Snapshot | null = null, etag: string | null = null) {
    this.last = last;
    this.etag = etag;
    this.seq = 0;
  }
}

export const snapshotClient = new SnapshotClient();

export function useSnapshot() {
  return useQuery({
    queryKey: ["snapshot"],
    queryFn: () => snapshotClient.fetch(),
    refetchInterval: SNAPSHOT_POLL_MS,
    placeholderData: keepPreviousData,
    staleTime: SNAPSHOT_POLL_MS,
    retry: 1,
  });
}

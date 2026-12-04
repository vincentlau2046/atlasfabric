import { useQuery } from "@tanstack/react-query";
import { Button, Card } from "@atlaswork/ui-kit";
import { fetchRecentRequests } from "../../api/af/requests";

/** 请求页（③-1 首批）：AF /api/requests 最近 N 行滚动窗（元数据账，
 * 无 body 无密钥）。窗口/分页查询随 ③-3 观测块迁移后再扩展。 */
export function RequestsPage() {
  const { data: rows, isError, refetch, isFetching } = useQuery({
    queryKey: ["af-requests"],
    queryFn: () => fetchRecentRequests(50),
    refetchInterval: 5000,
  });

  return (
    <Card title="最近请求">
      <p>
        <Button type="button" data-testid="req-refresh" onClick={() => refetch()}>
          {isFetching ? "刷新中…" : "刷新"}
        </Button>
      </p>
      {isError ? (
        <p className="af-product__muted" data-testid="req-error">读取请求日志失败（/api/requests）</p>
      ) : !rows ? (
        <p className="af-product__muted">加载中…</p>
      ) : rows.length === 0 ? (
        <p className="af-product__muted" data-testid="req-empty">暂无请求记录。</p>
      ) : (
        <table className="af-table" data-testid="req-table">
          <thead>
            <tr><th>时间</th><th>路由</th><th>模型</th><th>上游</th><th>状态</th><th>耗时(ms)</th><th>错误</th></tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} data-testid="req-row">
                <td>{r.ts}</td>
                <td>{r.route}</td>
                <td>{r.model ?? "—"}</td>
                <td>{r.upstream ?? "—"}</td>
                <td>{r.status}</td>
                <td>{r.duration_ms}</td>
                <td>{r.error ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

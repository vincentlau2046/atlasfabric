import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Card } from "@atlaswork/ui-kit";
import { fetchMetrics, type MetricsWindowName } from "../../api/af/metrics";

const WINDOWS: { key: MetricsWindowName; label: string }[] = [
  { key: "1h", label: "近 1 小时" },
  { key: "24h", label: "近 24 小时" },
  { key: "7d", label: "近 7 天" },
  { key: "all", label: "全部" },
];

function fmtInt(n: number): string {
  return n.toLocaleString("zh-CN");
}

/** 用量页（③-3）：KPI + 按模型表 + 状态分布，数据源 = /api/metrics（AF 自有
 * 请求日志聚合）。无伪造纪律：空窗口显示「暂无数据」不画 0；网关失败显示
 * 错误态不用 mock 冒充。历史数据经阶段④显式导入后并入同形聚合。 */
export function UsagePage() {
  const [window, setWindow] = useState<MetricsWindowName>("24h");
  const { data, isError, isFetching } = useQuery({
    queryKey: ["af-metrics", window],
    queryFn: () => fetchMetrics(window),
    refetchInterval: 15000,
  });

  return (
    <div className="af-product">
      <Card title="用量">
        <div className="af-product__actions" data-testid="usage-window-switch" role="tablist">
          {WINDOWS.map((w) => (
            <button
              key={w.key}
              role="tab"
              aria-selected={window === w.key}
              data-testid={`usage-window-${w.key}`}
              className={window === w.key ? "af-btn-on" : undefined}
              style={{
                padding: "6px 12px", fontSize: 13, cursor: "pointer",
                border: "1px solid var(--af-border, #d5d9e0)",
                background: window === w.key ? "var(--af-accent-soft, rgba(37,99,235,.12))" : "transparent",
                color: window === w.key ? "var(--af-accent, #2563eb)" : "inherit",
                fontWeight: window === w.key ? 600 : 400,
              }}
              onClick={() => setWindow(w.key)}
            >
              {w.label}
            </button>
          ))}
          {isFetching && <span className="af-product__muted">刷新中…</span>}
        </div>

        {isError ? (
          <p className="af-product__muted" data-testid="usage-error" role="alert">
            指标聚合读取失败（/api/metrics）
          </p>
        ) : !data ? (
          <p className="af-product__muted">加载中…</p>
        ) : data.totals.requests === 0 ? (
          <p className="af-product__muted" data-testid="usage-empty">
            暂无数据——该窗口内没有经网关的请求。
          </p>
        ) : (
          <>
            <dl className="af-product__kv" data-testid="usage-kpi">
              <div>
                <dt>请求</dt>
                <dd data-testid="usage-kpi-requests">{fmtInt(data.totals.requests)}</dd>
              </div>
              <div>
                <dt>错误</dt>
                <dd data-testid="usage-kpi-errors">
                  {fmtInt(data.totals.errors)}
                  <span className="af-product__muted">
                    （错误率 {(data.totals.error_rate * 100).toFixed(2)}%）
                  </span>
                </dd>
              </div>
              <div>
                <dt>Tokens 输入</dt>
                <dd data-testid="usage-kpi-tokens-in">
                  {fmtInt(data.totals.tokens_in)}
                  {data.totals.tokens_in_cached > 0 && (
                    <span className="af-product__muted">（缓存命中 {fmtInt(data.totals.tokens_in_cached)}）</span>
                  )}
                </dd>
              </div>
              <div>
                <dt>Tokens 输出</dt>
                <dd data-testid="usage-kpi-tokens-out">{fmtInt(data.totals.tokens_out)}</dd>
              </div>
            </dl>

            <table className="af-table" data-testid="usage-model-table">
              <thead>
                <tr>
                  <th>模型</th><th>请求</th><th>错误</th>
                  <th>Tokens 入/出</th><th>耗时 p50/p95</th><th>TTFT p50/p95</th>
                </tr>
              </thead>
              <tbody>
                {(data.by_model ?? []).map((m) => (
                  <tr key={m.model} data-testid={`usage-model-row-${m.model}`}>
                    <td>{m.model}</td>
                    <td>{fmtInt(m.requests)}</td>
                    <td>{m.errors > 0 ? fmtInt(m.errors) : "—"}</td>
                    <td>{fmtInt(m.tokens_in)} / {fmtInt(m.tokens_out)}</td>
                    <td>
                      {m.duration_p50_ms != null ? `${m.duration_p50_ms} / ${m.duration_p95_ms ?? "—"} ms` : "—"}
                    </td>
                    <td>{m.ttft_p50_ms != null ? `${m.ttft_p50_ms} / ${m.ttft_p95_ms ?? "—"} ms` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <p className="af-product__muted" data-testid="usage-status-dist">
              状态分布：
              {Object.entries(data.by_status).filter(([, n]) => n > 0).map(([cls, n]) => ` ${cls}=${fmtInt(n)}`).join(" ·")}
              {Object.values(data.by_status).every((n) => n === 0) && " （无）"}
            </p>
          </>
        )}
      </Card>
    </div>
  );
}

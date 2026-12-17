import { useQuery } from "@tanstack/react-query";
import { Card } from "@atlaswork/ui-kit";
import { aggregateModels, fetchUpstreamsLayered } from "../../api/af/upstreams";
import { aggregateEngineModels, fetchEnginesConfig } from "../../api/af/engines";
import { useConfigSync } from "../../lib/configSync";

/** 模型页（③-2 起；0.1.9 C 换分层事实源）：profiles ∘ bindings + AF 自管引擎
 * → 模型目录只读投影，来源列区分 引擎/上游。引擎运行态（健康/睡眠）在
 * 「状态」页，本页只列目录。 */
/** 查询参数（块2 T2）：投影版本驱动——无自建 interval（App 级同步层
 * useConfigSync 代变更时失效 af- 前缀查询，B2-1/Ruling T4-a）。导出供测试
 * 声明式钉住「无自建轮询」。 */
export function modelsPageQueryOptions() {
  return {
    upstreams: { queryKey: ["af-upstreams"] as const, queryFn: fetchUpstreamsLayered },
    engines: { queryKey: ["af-engines-config"] as const, queryFn: fetchEnginesConfig },
  };
}

export function ModelsPage() {
  const sync = useConfigSync();
  const opts = modelsPageQueryOptions();
  const upQ = useQuery(opts.upstreams);
  const engQ = useQuery(opts.engines);

  const rows = [
    ...(upQ.data ? aggregateModels(upQ.data.rows) : []),
    ...(engQ.data ? aggregateEngineModels(engQ.data) : []),
  ];
  const loading = !upQ.data && !engQ.data && upQ.isPending && engQ.isPending;
  const failed = upQ.isError && engQ.isError;

  return (
    <Card title="模型目录">
      {sync.stale && (
        <p className="af-product__muted" data-testid="model-dir-stale" role="alert">
          连接网关失败——目录可能已过期；恢复后自动追平。
        </p>
      )}
      {failed ? (
        <p className="af-product__muted" data-testid="model-dir-error" role="alert">读取模型目录失败（/admin/profiles、/admin/engines）</p>
      ) : loading ? (
        <p className="af-product__muted">加载中…</p>
      ) : rows.length === 0 ? (
        <p className="af-product__muted" data-testid="model-dir-empty">尚无上游或引擎模型——在「路由」页添加上游、或在「状态」页配置引擎后此处呈现目录。</p>
      ) : (
        <>
          {(upQ.isError || engQ.isError) && (
            <p className="af-product__muted" role="alert">部分来源读取失败——以下目录可能不完整。</p>
          )}
          <table className="af-table" data-testid="model-dir">
            <thead>
              <tr><th>模型</th><th>来源</th><th>标识</th><th>地址</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.source}:${r.origin}:${r.model}`}>
                  <td>{r.model}</td>
                  <td>{r.source === "engine" ? "引擎" : "上游"}</td>
                  <td>{r.origin}</td>
                  <td>{r.host}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Card>
  );
}

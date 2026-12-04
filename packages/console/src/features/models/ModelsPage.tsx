import { useQuery } from "@tanstack/react-query";
import { Card } from "@atlaswork/ui-kit";
import { aggregateModels, fetchUpstreamsView } from "../../api/af/upstreams";

/** 模型页（③-1 首批）：upstreams → 模型目录只读投影（模型/来源/host）。
 * 引擎运行态（装载/显存/吞吐）属阶段③-2 引擎块，不在本页冒充。 */
export function ModelsPage() {
  const { data: view, isError } = useQuery({
    queryKey: ["af-upstreams"],
    queryFn: fetchUpstreamsView,
    refetchInterval: 5000,
  });

  const rows = view ? aggregateModels(view) : [];

  return (
    <Card title="模型目录">
      {isError ? (
        <p className="af-product__muted" data-testid="model-dir-error">读取上游配置失败（/admin/upstreams）</p>
      ) : !view ? (
        <p className="af-product__muted">加载中…</p>
      ) : rows.length === 0 ? (
        <p className="af-product__muted" data-testid="model-dir-empty">尚无上游或模型——在「路由」页添加上游后此处呈现目录。</p>
      ) : (
        <table className="af-table" data-testid="model-dir">
          <thead>
            <tr><th>模型</th><th>来源上游</th><th>地址</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={`${r.upstream}:${r.model}`}>
                <td>{r.model}</td>
                <td>{r.upstream}</td>
                <td>{r.host}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

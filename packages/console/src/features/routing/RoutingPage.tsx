import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card } from "@atlaswork/ui-kit";
import {
  fetchUpstreamsView,
  putUpstreams,
  type PutVerdict,
  type UpstreamsView,
} from "../../api/af/upstreams";

/** 路由页（③-1 首批）：upstreams 全集 CAS 编辑——阶段②「真实管理闭环」的
 * 控制台面。逻辑吸收 UpstreamsCard（读最新→合并→PUT 整份+expected_revision）
 * + model-pools verdict 语义：409 显式冲突（表单输入保留、不静默覆盖）、
 * 400 issues 透出、其他失败 failed 消息。密钥仅写入不回显。 */
export function RoutingPage() {
  const qc = useQueryClient();
  const { data: view, isError } = useQuery({
    queryKey: ["af-upstreams"],
    queryFn: fetchUpstreamsView,
    refetchInterval: 5000,
  });

  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [models, setModels] = useState("");
  const [verdict, setVerdict] = useState<PutVerdict | null>(null);
  const [saving, setSaving] = useState(false);

  async function save() {
    setVerdict(null);
    if (!view) return;
    setSaving(true);
    try {
      // 读最新再合并（并发窗口由 expected_revision CAS 兜底）
      let latest: UpstreamsView;
      try {
        latest = await fetchUpstreamsView();
      } catch {
        setVerdict({ ok: false, kind: "failed", status: 0, message: "读取当前配置失败" });
        return;
      }
      // id 取未占用最小后缀（数量+1 会在删除后撞名静默覆盖现存上游）
      const existing = new Set(Object.keys(latest.upstreams ?? {}));
      let n = existing.size + 1;
      while (existing.has(`u${n}`)) n += 1;
      const id = `u${n}`;
      const merged: UpstreamsView = {
        revision: latest.revision,
        upstreams: {
          ...latest.upstreams,
          [id]: {
            base_url: baseUrl.trim(),
            api_key: apiKey,
            models: models.split(",").map((s) => s.trim()).filter(Boolean),
          },
        },
      };
      const v = await putUpstreams(merged, latest.revision);
      setVerdict(v);
      if (v.ok) {
        setBaseUrl("");
        setApiKey("");
        setModels("");
        await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="af-product">
      <Card title="上游路由">
        {isError ? (
          <p className="af-product__muted" data-testid="route-error">读取上游配置失败（/admin/upstreams）</p>
        ) : !view ? (
          <p className="af-product__muted">加载中…</p>
        ) : Object.keys(view.upstreams).length === 0 ? (
          <p className="af-product__muted" data-testid="route-list-empty">尚无上游——添加第一个。</p>
        ) : (
          <table className="af-table" data-testid="route-list">
            <thead>
              <tr><th>ID</th><th>地址</th><th>模型</th></tr>
            </thead>
            <tbody>
              {Object.entries(view.upstreams).map(([id, spec]) => (
                <tr key={id}>
                  <td>{id}</td>
                  <td>{spec.base_url}</td>
                  <td>{(spec.models ?? []).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="af-product__muted">当前 revision：{view?.revision ?? "—"}</p>
      </Card>

      <Card title="添加上游">
        <form
          className="af-product__form"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <label>
            上游地址
            <input data-testid="route-base-url" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:9101" />
          </label>
          <label>
            上游 API Key
            <input data-testid="route-api-key" type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="sk-…" />
          </label>
          <label>
            模型列表（逗号分隔）
            <input data-testid="route-models" value={models} onChange={(e) => setModels(e.target.value)} placeholder="demo-model, another-model" />
          </label>
          <Button type="submit" variant="primary" data-testid="route-save" disabled={saving}>
            {saving ? "保存中…" : "保存上游"}
          </Button>
        </form>
        {verdict?.ok && <p data-testid="route-ok">已保存（revision {verdict.revision}）</p>}
        {verdict && !verdict.ok && verdict.kind === "conflict" && (
          <p className="af-product__warn" data-testid="route-conflict">
            配置已被他人修改（当前 revision {verdict.current_revision ?? "未知"}）——输入已保留，重试将读取最新配置合并。
          </p>
        )}
        {verdict && !verdict.ok && verdict.kind === "invalid" && (
          <div className="af-product__warn" data-testid="route-invalid">
            配置未通过校验：
            <ul>{verdict.issues.map((s) => <li key={s}>{s}</li>)}</ul>
          </div>
        )}
        {verdict && !verdict.ok && verdict.kind === "failed" && (
          <p className="af-product__warn" data-testid="route-failed">保存失败：{verdict.message}</p>
        )}
      </Card>
    </div>
  );
}

import { useCallback, useEffect, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";

interface UpstreamSpec {
  base_url: string;
  api_key: string;
  models: string[];
}

interface UpstreamsView {
  revision: number;
  upstreams: Record<string, UpstreamSpec>;
}

/** 上游管理卡（Task 5）：全集 CAS 编辑——保存 = GET 读最新 revision →
 * PUT 全集 + expected_revision；409 提示刷新重试，不静默覆盖、不自动重试。 */
export function UpstreamsCard() {
  const [view, setView] = useState<UpstreamsView | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [models, setModels] = useState("");
  const [conflict, setConflict] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const r = await fetch("/admin/upstreams");
      if (r.ok) setView(await r.json());
    } catch {
      /* 列表加载失败静默（表单保存错误单独呈现） */
    }
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  async function save() {
    setConflict(false);
    setSaveError(null);
    try {
      const latestRes = await fetch("/admin/upstreams");
      if (!latestRes.ok) {
        setSaveError(`读取当前配置失败（${latestRes.status}）`);
        return;
      }
      const latest: UpstreamsView = await latestRes.json();
      const id = `u${Object.keys(latest.upstreams ?? {}).length + 1}`;
      const parsedModels = models.split(",").map((s) => s.trim()).filter(Boolean);
      const body = {
        expected_revision: latest.revision,
        upstreams: {
          ...latest.upstreams,
          [id]: { base_url: baseUrl.trim(), api_key: apiKey, models: parsedModels },
        },
      };
      const r = await fetch("/admin/upstreams", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (r.status === 409) {
        setConflict(true);
        return;
      }
      if (!r.ok) {
        setSaveError(`保存失败（${r.status}）`);
        return;
      }
      setBaseUrl("");
      setApiKey("");
      setModels("");
      await reload();
    } catch (e) {
      setSaveError(`保存失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }

  return (
    <Card title="上游">
      {view && Object.keys(view.upstreams).length > 0 ? (
        <ul className="af-product__list">
          {Object.entries(view.upstreams).map(([id, spec]) => (
            <li key={id}>
              <strong>{id}</strong> — {spec.base_url} · {(spec.models ?? []).join(", ")}
            </li>
          ))}
        </ul>
      ) : (
        <p className="af-product__muted">尚无上游，添加第一个：</p>
      )}
      <form
        className="af-product__form"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <label>
          上游地址
          <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:9101" />
        </label>
        <label>
          上游 API Key
          <input type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="sk-…" />
        </label>
        <label>
          模型列表（逗号分隔）
          <input value={models} onChange={(e) => setModels(e.target.value)} placeholder="demo-model, another-model" />
        </label>
        <Button type="submit" variant="primary">保存上游</Button>
      </form>
      {conflict && <p className="af-product__warn">配置已被他人修改，请刷新</p>}
      {saveError && <p className="af-product__warn" data-testid="upstream-save-error">{saveError}</p>}
    </Card>
  );
}

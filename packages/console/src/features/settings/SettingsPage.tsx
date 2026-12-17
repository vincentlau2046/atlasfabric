import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { IntegrityCard } from "../../workbenches/settings/IntegrityCard";
import { Button, Card } from "@atlaswork/ui-kit";
import { fetchKeysView, type KeysView } from "../../api/af/keys";
import { createSecurityKey, revokeSecurityKey } from "../../api/security";
import { apiErrorMessage } from "../../api/client";
import { ImportCard } from "../../workbenches/settings/ImportCard";

/** 配置页（③-1 首批）：连接信息 + 访问密钥 + 配置导入（0.1.6 I4：
 * 与岛设置页共享 ImportCard）+ 请求试验台（TryCard 逻辑吸收）。
 * 块1 T1 契约修正：GET /admin/keys 为脱敏读（条目只出 id/ref + 安全元数据），
 * 列表只渲染安全元数据；新增（服务端生成、一次性回显）与吊销（按 id）走
 * /admin/security/* 意图端点——不再把脱敏列表重组为全量 PUT，既有秘密不回显、
 * 不占位回写；试验台的密钥值由使用者显式填入，不从列表反取明文。 */
export function SettingsPage() {
  const qc = useQueryClient();
  const { data: view, isError } = useQuery({
    queryKey: ["af-keys"],
    queryFn: fetchKeysView,
  });

  const [newName, setNewName] = useState("");
  const [issued, setIssued] = useState<string | null>(null); // 新建密钥的一次性回显
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const keys: KeysView["keys"] = view?.keys ?? [];

  async function refresh() {
    await qc.invalidateQueries({ queryKey: ["af-keys"] });
  }

  async function addKey() {
    if (busy) return; // 在途防抖：双击不产生第二个意图写
    setFailed(null);
    setIssued(null);
    setBusy(true);
    try {
      const { data } = await createSecurityKey(newName.trim() || undefined);
      setIssued(data.key);
      setNewName("");
      await refresh();
    } catch (e) {
      setFailed(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  async function revokeKey(k: KeysView["keys"][number]) {
    if (busy) return;
    setFailed(null);
    setIssued(null);
    const last = keys.length <= 1;
    const msg = `确认吊销密钥 ${k.name ? `${k.name}（${k.id}）` : k.id}？`
      + (last ? "这是最后一把有效密钥——吊销后全部推理请求将 401。" : "");
    if (!window.confirm(msg)) return;
    setBusy(true);
    try {
      await revokeSecurityKey(k.id);
      await refresh();
    } catch (e) {
      setFailed(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const origin = window.location.origin;

  return (
    <div className="af-product">
      <Card title="连接信息">
        <dl className="af-product__kv">
          <div>
            <dt>控制台地址</dt>
            <dd data-testid="conn-console-url">{origin}</dd>
          </div>
          <div>
            <dt>推理 API 基址</dt>
            <dd data-testid="conn-api-url">{origin}/v1</dd>
          </div>
        </dl>
        <p className="af-product__muted">agent 填入 API 基址 + 下方任一访问密钥即可接入。</p>
      </Card>

      {/* 块2 T4：域完整性诊断卡——块1 T8「界面标出失败域与修复入口」承诺 */}
      <IntegrityCard />
      <Card title="访问密钥">
        {isError ? (
          <p className="af-product__muted" data-testid="keys-error">读取密钥配置失败（/admin/keys）</p>
        ) : !view ? (
          <p className="af-product__muted">加载中…</p>
        ) : keys.length === 0 ? (
          <p className="af-product__muted" data-testid="keys-empty">暂无密钥（空密钥表 = 全部推理请求 401）。</p>
        ) : (
          <table className="af-table" data-testid="keys-table">
            <thead>
              <tr><th>ID</th><th>名称</th><th>创建时间</th><th></th></tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} data-testid={`key-row-${k.id}`}>
                  <td>{k.id}</td>
                  <td>{k.name ?? "—"}</td>
                  <td>{k.created_at ?? "—"}</td>
                  <td>
                    <Button
                      type="button"
                      data-testid={`key-del-${k.id}`}
                      onClick={() => void revokeKey(k)}
                    >
                      吊销
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <form
          className="af-product__form"
          onSubmit={(e) => {
            e.preventDefault();
            void addKey();
          }}
        >
          <label>
            密钥名称
            <input data-testid="key-new-name" value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="agent2" />
          </label>
          <Button type="submit" variant="primary" data-testid="key-save" disabled={busy}>
            {busy ? "处理中…" : "生成新密钥"}
          </Button>
        </form>
        {issued && (
          <p className="af-product__warn" data-testid="key-issued" role="status">
            新密钥（仅显示一次，请立即保存，列表不回显）：<code>{issued}</code>
          </p>
        )}
        {failed && (
          <p className="af-product__warn" data-testid="key-failed" role="alert">操作失败：{failed}</p>
        )}
      </Card>

      <Card title="配置导入" actions={<span className="af-packs__count">InferFabric 配置根 → AtlasFabric（预览 → 确认 → 写入；密钥不可迁移）</span>}>
        <ImportCard />
      </Card>

      <TryCard />
    </div>
  );
}

/** 请求试验台：使用者显式填入要试验的密钥值发非流式推理，展示响应。
 * 块1 T1：密钥列表为脱敏读，不再（也无法）从列表反取明文——值只来自输入框。 */
function TryCard() {
  const [apiKey, setApiKey] = useState("");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [output, setOutput] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send() {
    setError(null);
    setOutput(null);
    if (!apiKey.trim()) {
      setError("请先填入要试验的访问密钥值——密钥列表为脱敏读，不保存明文。");
      return;
    }
    setBusy(true);
    try {
      const r = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${apiKey.trim()}` },
        body: JSON.stringify({ model, messages: [{ role: "user", content: prompt }] }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        const detail = body?.error?.message ?? body?.error ?? "";
        setError(`请求失败（${r.status}）${detail ? `：${detail}` : ""}`);
        return;
      }
      const text = body?.choices?.[0]?.message?.content;
      setOutput(typeof text === "string" ? text : JSON.stringify(body));
    } catch (e) {
      // 网关宕机的 fetch 表现为 TypeError("Failed to fetch")——原文透出既不可读也误导
      setError(e instanceof TypeError
        ? "无法连接网关——请确认 AtlasFabric 网关已在本机启动（或地址正确）。"
        : `请求异常：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="请求试验台">
      <form
        className="af-product__form"
        onSubmit={(e) => {
          e.preventDefault();
          send();
        }}
      >
        <label>
          访问密钥值
          <input data-testid="try-key" type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder="sk-…" />
        </label>
        <label>
          模型
          <input data-testid="try-model" value={model} onChange={(e) => setModel(e.target.value)} placeholder="demo-model" />
        </label>
        <label>
          提示
          <input data-testid="try-prompt" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="ping" />
        </label>
        <Button type="submit" variant="primary" data-testid="try-send" disabled={busy}>
          {busy ? "请求中…" : "发送测试请求"}
        </Button>
      </form>
      {error && <p className="af-product__warn" data-testid="try-error" role="alert">{error}</p>}
      {output !== null && <pre data-testid="try-output" className="af-try-output">{output}</pre>}
    </Card>
  );
}

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card } from "@atlaswork/ui-kit";
import {
  fetchKeysView,
  maskKey,
  putKeys,
  type KeysView,
  type PutVerdict,
} from "../../api/af/keys";
import { apiErrorMessage } from "../../api/client";
import { ImportCard } from "./ImportCard";

/** 配置页（③-1 首批）：连接信息 + 访问密钥 CAS 管理 + 配置导入（0.1.6 I4：
 * 与岛设置页共享 ImportCard）+ 请求试验台（TryCard 逻辑吸收）。
 * keys 列表只渲染 id + 掩码，完整值任何路径不出现。 */
export function SettingsPage() {
  const qc = useQueryClient();
  const { data: view, isError } = useQuery({
    queryKey: ["af-keys"],
    queryFn: fetchKeysView,
  });

  const [newId, setNewId] = useState("");
  const [newKey, setNewKey] = useState("");
  const [verdict, setVerdict] = useState<PutVerdict | null>(null);
  const [saving, setSaving] = useState(false);
  const [dupId, setDupId] = useState<string | null>(null);

  async function saveWith(mutate: (v: KeysView) => KeysView) {
    if (saving) return; // 在途防抖：双击不产生第二个 CAS 写（重复凭据风险）
    setVerdict(null);
    setSaving(true);
    try {
      const latest = await fetchKeysView();
      const v = await putKeys(mutate(latest), latest.revision);
      setVerdict(v);
      if (v.ok) {
        setNewId("");
        setNewKey("");
        await qc.invalidateQueries({ queryKey: ["af-keys"] });
      }
    } catch (e) {
      setVerdict({ ok: false, kind: "failed", status: 0, message: apiErrorMessage(e) });
    } finally {
      setSaving(false);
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

      <Card title="访问密钥">
        {isError ? (
          <p className="af-product__muted" data-testid="keys-error">读取密钥配置失败（/admin/keys）</p>
        ) : !view ? (
          <p className="af-product__muted">加载中…</p>
        ) : (view.keys ?? []).length === 0 ? (
          <p className="af-product__muted" data-testid="keys-empty">暂无密钥（空密钥表 = 全部推理请求 401）。</p>
        ) : (
          <table className="af-table" data-testid="keys-table">
            <thead>
              <tr><th>ID</th><th>密钥</th><th></th></tr>
            </thead>
            <tbody>
              {(view.keys ?? []).map((k) => (
                <tr key={k.id} data-testid={`key-row-${k.id}`}>
                  <td>{k.id}</td>
                  <td>{maskKey(k.key)}</td>
                  <td>
                    <Button
                      type="button"
                      data-testid={`key-del-${k.id}`}
                      onClick={() => {
                        const last = (view?.keys ?? []).length <= 1;
                        const msg = `确认删除密钥 ${k.id}？`
                          + (last ? "这是最后一把有效密钥——删除后全部推理请求将 401。" : "");
                        if (window.confirm(msg)) {
                          void saveWith((v) => ({ ...v, keys: v.keys.filter((x) => x.id !== k.id) }));
                        }
                      }}
                    >
                      删除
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
            const id = newId.trim();
            if (id && (view?.keys ?? []).some((k) => k.id === id)) {
              setDupId(id); // 重复 id：不发请求（CAS 全集替换会静默并存两把同 id）
              return;
            }
            setDupId(null);
            saveWith((v) => ({ ...v, keys: [...v.keys, { id, key: newKey.trim() }] }));
          }}
        >
          <label>
            密钥 ID
            <input data-testid="key-new-id" value={newId} onChange={(e) => setNewId(e.target.value)} placeholder="agent2" />
          </label>
          <label>
            密钥值
            <input data-testid="key-new-key" type="password" value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="sk-…" />
          </label>
          <Button type="submit" variant="primary" data-testid="key-save" disabled={saving}>
            {saving ? "保存中…" : "添加密钥"}
          </Button>
        </form>
        {dupId && (
          <p className="af-product__warn" data-testid="key-dup" role="alert">
            密钥 ID「{dupId}」已存在——请换一个 ID（同 id 并存会造成凭据歧义）。
          </p>
        )}
        {verdict?.ok && <p data-testid="key-ok">已保存（revision {verdict.revision}）</p>}
        {verdict && !verdict.ok && verdict.kind === "conflict" && (
          <p className="af-product__warn" data-testid="key-conflict" role="alert">密钥配置已被他人修改（revision {verdict.current_revision ?? "未知"}），请重试。</p>
        )}
        {verdict && !verdict.ok && verdict.kind === "invalid" && (
          <div className="af-product__warn" data-testid="key-invalid" role="alert">
            校验未通过：
            <ul>{verdict.issues.map((s) => <li key={s}>{s}</li>)}</ul>
          </div>
        )}
        {verdict && !verdict.ok && verdict.kind === "failed" && (
          <p className="af-product__warn" data-testid="key-failed" role="alert">保存失败：{verdict.message}</p>
        )}
      </Card>

      <Card title="配置导入" actions={<span className="af-packs__count">InferFabric 配置根 → AtlasFabric（预览 → 确认 → 写入；密钥不可迁移）</span>}>
        <ImportCard />
      </Card>

      <TryCard />
    </div>
  );
}

/** 请求试验台（TryCard 逻辑吸收）：取第一条密钥发非流式推理，展示响应。 */
function TryCard() {
  const { data: view } = useQuery({ queryKey: ["af-keys"], queryFn: fetchKeysView });
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [output, setOutput] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function send() {
    setError(null);
    setOutput(null);
    setBusy(true);
    try {
      const apiKey = view?.keys?.[0]?.key ?? null;
      if (!apiKey) {
        setError("未配置访问密钥（/admin/keys 为空），请先添加");
        return;
      }
      const r = await fetch("/v1/chat/completions", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${apiKey}` },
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

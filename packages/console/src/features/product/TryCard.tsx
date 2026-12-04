import { useEffect, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";

/** 请求试验台（Task 5）：非流式 POST /v1/chat/completions，展示响应文本/错误。
 * 访问密钥从 /admin/keys 取第一条（本机控制台与网关同源，无密码门槛）。 */
export function TryCard() {
  const [apiKey, setApiKey] = useState<string | null>(null);
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [output, setOutput] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    (async () => {
      try {
        const r = await fetch("/admin/keys");
        if (r.ok) {
          const data = await r.json();
          setApiKey(data.keys?.[0]?.key ?? null);
        }
      } catch {
        setApiKey(null);
      }
    })();
  }, []);

  async function send() {
    setError(null);
    setOutput(null);
    setBusy(true);
    try {
      if (!apiKey) {
        setError("未配置访问密钥（/admin/keys 为空），请先配置");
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
      setError(`请求失败：${e instanceof Error ? e.message : String(e)}`);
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
          <input value={model} onChange={(e) => setModel(e.target.value)} placeholder="demo-model" />
        </label>
        <label>
          提示词
          <textarea value={prompt} onChange={(e) => setPrompt(e.target.value)} rows={3} />
        </label>
        <Button type="submit" variant="primary" disabled={busy}>发送</Button>
      </form>
      {error && (
        <p className="af-product__warn" data-testid="try-error" role="alert">{error}</p>
      )}
      {output !== null && <pre data-testid="try-output" className="af-product__output">{output}</pre>}
    </Card>
  );
}

// S7-⑥ 系统设置工作台（O5 设计 §3.6）：
// - 统一鉴权策略（all | off）+ sk-af-* 签发/吊销；签发明文一次性回显 +
//   「一键填入试验台/观测会话」（S7-⑦ 钥匙面同源——内存会话，不落存储）。
// - 三协议免摩擦试验台：Chat（/v1/chat/completions）/ Messages
//   （/v1/messages，anthropic 形）/ Responses（/v1/responses，input 形）。
// - 默认折叠的高级诊断：.integrity.json 六域状态（复用 IntegrityCard）+
//   InferFabric 配置导入（复用 ImportCard）+ reconcile/reset 运维区。
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Button, Card } from "@atlaswork/ui-kit";
import {
  createSecurityKey,
  enableSecurity,
  fetchSecurityStatus,
  revokeSecurityKey,
  type SecurityStatus,
} from "../api/security";
import { apiErrorMessage } from "../api/client";
import { setTelemetryKey } from "./telemetryKey";
import { IntegrityCard } from "./settings/IntegrityCard";
import { ImportCard } from "./settings/ImportCard";
import "./workbenches.css";

type TryProtocol = "chat" | "messages" | "responses";

const PROTOCOLS: { id: TryProtocol; label: string }[] = [
  { id: "chat", label: "Chat（/v1/chat/completions）" },
  { id: "messages", label: "Messages（/v1/messages）" },
  { id: "responses", label: "Responses（/v1/responses）" },
];

export function SettingsWorkbench() {
  const qc = useQueryClient();
  const statusQ = useQuery({ queryKey: ["security-status"], queryFn: fetchSecurityStatus });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issued, setIssued] = useState<string | null>(null);
  // Q05（0.1.42 T1b）：#/settings?import=1 深链 → 高级诊断折叠自动展开
  //（引导卡/池空态三入口的「导入配置」落点）
  const [advancedOpen, setAdvancedOpen] = useState(() => {
    try {
      return new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("import") === "1";
    } catch { return false; }
  });
  // 试验台内存会话密钥（S7-⑦ 同源：显式填入，不落存储）
  const [tryKey, setTryKey] = useState("");

  const s: SecurityStatus | undefined = statusQ.data;

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      await qc.invalidateQueries({ queryKey: ["security-status"] });
    } catch (e) {
      setError(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const onCreate = () => run(async () => {
    const { data } = await createSecurityKey();
    setIssued(data.key);
  });

  const onEnable = (enforce: boolean) => run(async () => {
    const { data } = await enableSecurity(enforce);
    if (data.key) setIssued(data.key);
  });

  const onRevoke = (id: string) => {
    const last = s ? s.key_count <= 1 : false;
    const msg = `确认吊销密钥 ${id}？`
      + (last ? "这是最后一把有效密钥——吊销后全部推理请求将 401。" : "");
    if (!window.confirm(msg)) return;
    void run(async () => { await revokeSecurityKey(id); });
  };

  const fillBench = () => {
    if (!issued) return;
    setTryKey(issued);
    setTelemetryKey(issued);   // 观测工作台内存会话同源（S7-⑦）
  };

  return (
    <div className="af-product" style={{ maxWidth: "none" }} data-testid="workbench-settings">
      {/* Q06/F06（0.1.42 T2）：单一保护状态——矛盾并列（未初始化+已拦截）
          消除；三态枚举：本机免密调用中 / 已启用 API 密钥保护（N 把有效
          密钥）/ 密钥保护已开启 · 暂无有效密钥（即将全拦 warn）；存储可用性
          等事实下沉 detail 行不再并列主态。 */}
      <Card title="鉴权与访问密钥" actions={<span data-testid="settings-auth-badges">
        {s && (
          <span data-testid="settings-protection-status">
            <Badge tone={!s.enforced ? "neutral" : (s.effective_keys ?? 0) > 0 ? "ok" : "warn"}>
              {!s.enforced
                ? "本机免密调用中"
                : (s.effective_keys ?? 0) > 0
                  ? `已启用 API 密钥保护（${s.effective_keys ?? 0} 把有效密钥）`
                  : "密钥保护已开启 · 暂无有效密钥"}
            </Badge>
          </span>
        )}
      </span>}>
        {statusQ.isError && (
          <p className="af-product__muted" role="alert">鉴权状态不可用 — {apiErrorMessage(statusQ.error)}</p>
        )}
        {s && (
          <>
            <div className="af-conn__row">
              {/* Q06：文案改口（语义零变更——同 /admin/security/enable 写口） */}
              <Button variant="primary" disabled={busy} data-testid="settings-protection-enable"
                onClick={() => void onEnable(true)}>启用 API 密钥保护</Button>
              <Button disabled={busy} data-testid="settings-protection-disable"
                onClick={() => void onEnable(false)}>允许本机免密调用</Button>
            </div>
            <p className="af-product__muted">开启前，请先为客户端配置有效密钥，避免调用中断。</p>
            <table className="af-table">
              <thead><tr><th>ID</th><th>名称</th><th>创建时间</th><th></th></tr></thead>
              <tbody>
                {s.keys.map((k) => (
                  <tr key={k.id} data-testid={`settings-key-row-${k.id}`}>
                    <td>{k.id}</td>
                    <td>{k.name ?? "—"}</td>
                    <td>{k.created_at ?? "—"}</td>
                    <td>
                      <Button variant="danger" data-testid={`settings-key-revoke-${k.id}`}
                        disabled={busy} onClick={() => onRevoke(k.id)}>
                        吊销
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="af-conn__row">
              <Button variant="primary" data-testid="settings-key-create" disabled={busy} onClick={() => void onCreate()}>
                创建访问密钥
              </Button>
            </div>
          </>
        )}
        {issued && (
          <div className="af-product__output" role="alert" data-testid="settings-key-reveal">
            {`新密钥（仅显示一次，请立即保存；列表不回显明文）：\n${issued}`}
            <div className="af-conn__row">
              <Button data-testid="settings-key-fill" onClick={fillBench}>
                一键填入试验台/观测会话（内存）
              </Button>
            </div>
          </div>
        )}
        {error && <p className="af-product__warn" role="alert">{error}</p>}
      </Card>

      <TryBench tryKey={tryKey} onKeyChange={setTryKey} />

      {/* Q07（0.1.42 T3）：自助诊断只读状态卡——逐域 ok/items/next_step
          （# 路由提示转链接）；[重新检查] refetch；与手动维护写操作显式分离 */}
      <DiagnosticsCard />
      <Card title="高级诊断">
        <button type="button" className="af-fold__toggle" data-testid="settings-advanced-toggle"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen((v) => !v)}>
          {advancedOpen ? "▾" : "▸"} 检查配置完整性、导入配置或维护引擎
        </button>
        {advancedOpen && (
          <div className="af-fold__body">
            <div data-testid="settings-advanced" className="af-product">
              <IntegrityCard />
              <Card title="配置导入">
                <ImportCard />
              </Card>
              <Card title="手动维护（写操作——reconcile/reset 显式隔离区）">
                <div className="af-conn__row">
                  <Button data-testid="settings-ops-reconcile"
                    onClick={() => void fetch("/admin/ops/reconcile", { method: "POST" }).catch(() => undefined)}>
                    reconcile（一致性校准）
                  </Button>
                  <Button variant="danger" data-testid="settings-ops-reset"
                    onClick={() => {
                      if (window.confirm("确认 reset？降级语义 = 停全部自有引擎 + 清账本。")) {
                        void fetch("/admin/ops/reset", { method: "POST" }).catch(() => undefined);
                      }
                    }}>
                    reset（重置引擎域）
                  </Button>
                </div>
                <p className="af-sb__hint af-product__muted">
                  reconcile = 与能力包/声明对账收敛；reset = 停全部自有引擎 + 清账本（不含 CUDA 清理）。
                </p>
              </Card>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
}

/** 三协议免摩擦试验台（密钥值显式填入；结果与错误如实呈现）。 */
function TryBench({ tryKey, onKeyChange }: {
  tryKey: string;
  onKeyChange: (v: string) => void;
}) {
  const [proto, setProto] = useState<TryProtocol>("chat");
  const [model, setModel] = useState("");
  const [prompt, setPrompt] = useState("");
  const [output, setOutput] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async () => {
    setError(null);
    setOutput(null);
    if (!tryKey.trim()) {
      setError("请先填入要试验的访问密钥值（或经上方签发后一键填入）。");
      return;
    }
    setBusy(true);
    const auth = { "Content-Type": "application/json", Authorization: `Bearer ${tryKey.trim()}` };
    try {
      let res: Response;
      if (proto === "chat") {
        res = await fetch("/v1/chat/completions", {
          method: "POST", headers: auth,
          body: JSON.stringify({ model, messages: [{ role: "user", content: prompt }] }),
        });
      } else if (proto === "messages") {
        res = await fetch("/v1/messages", {
          method: "POST", headers: auth,
          body: JSON.stringify({ model, max_tokens: 256, messages: [{ role: "user", content: prompt }] }),
        });
      } else {
        res = await fetch("/v1/responses", {
          method: "POST", headers: auth,
          body: JSON.stringify({ model, input: prompt }),
        });
      }
      const body = await res.json().catch(() => ({})) as Record<string, unknown>;
      if (!res.ok) {
        const err = body?.error as { message?: string } | string | undefined;
        const detail = typeof err === "string" ? err : err?.message ?? "";
        setError(`请求失败（${res.status}）${detail ? `：${detail}` : ""}`);
        return;
      }
      // 三协议成功形态各自取文本（取不到 → JSON 原样，不粉饰）
      let text: unknown = null;
      if (proto === "chat") {
        text = (body?.choices as [{ message?: { content?: unknown } }])?.[0]?.message?.content;
      } else if (proto === "messages") {
        text = (body?.content as [{ text?: unknown }])?.[0]?.text;
      } else {
        const out = body?.output as [{ content?: [{ text?: unknown }] }] | undefined;
        text = out?.[0]?.content?.[0]?.text;
      }
      setOutput(typeof text === "string" ? text : JSON.stringify(body));
    } catch (e) {
      setError(e instanceof TypeError
        ? "无法连接网关——请确认 AtlasFabric 网关已在本机启动（或地址正确）。"
        : `请求异常：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="三协议试验台">
      <div className="af-conn__row" role="tablist" aria-label="试验协议">
        {PROTOCOLS.map((p) => (
          <button key={p.id} type="button" role="tab"
            aria-selected={proto === p.id}
            className={`af-btn${proto === p.id ? " af-btn--primary" : ""}`}
            data-testid={`try-proto-${p.id}`}
            onClick={() => setProto(p.id)}>
            {p.label}
          </button>
        ))}
      </div>
      <div className="af-product__form">
        <label>
          访问密钥值
          <input className="af-input" data-testid="try-key" type="password" value={tryKey}
            placeholder="sk-…"
            onChange={(e) => onKeyChange(e.target.value)} />
        </label>
        <label>
          模型
          <input className="af-input" data-testid="try-model" value={model} placeholder="demo-model"
            onChange={(e) => setModel(e.target.value)} />
        </label>
        <label>
          提示
          <input className="af-input" data-testid="try-prompt" value={prompt} placeholder="ping"
            onChange={(e) => setPrompt(e.target.value)} />
        </label>
        <Button variant="primary" data-testid="try-send" disabled={busy} onClick={() => void send()}>
          {busy ? "请求中…" : "发送测试请求"}
        </Button>
      </div>
      {error && <p className="af-product__warn" role="alert" data-testid="try-error">{error}</p>}
      {output !== null && <pre className="af-try-output" data-testid="try-output">{output}</pre>}
    </Card>
  );
}


/** Q07（0.1.42 T3）：自助诊断只读状态卡——/admin/diagnostics 7 域呈现；
 * [重新检查] refetch；next_step 以 # 开头者转控制台路由链接，其余为文本。
 * 零写操作（写口在手动维护折叠区）。 */
function DiagnosticsCard() {
  const diagQ = useQuery({ queryKey: ["af-diagnostics"], queryFn: async () => {
    const r = await fetch("/admin/diagnostics");
    if (!r.ok) throw new Error(`API ${r.status}`);
    return r.json() as Promise<{
      generated_at: string;
      ok: boolean;
      domains: Record<string, { ok: boolean; items: { check: string; ok: boolean;
                                          detail: string; next_step?: string }[] }>;
    }>;
  } });

  return (
    <Card title="自助诊断" actions={
      <button type="button" className="af-btn" data-testid="settings-diagnostics-refresh"
        onClick={() => void diagQ.refetch()}>[重新检查]</button>
    }>
      {diagQ.isError && (
        <p className="af-product__muted" role="alert">
          诊断不可用 — {apiErrorMessage(diagQ.error)}（网关未运行时请先 start；bin doctor 保留离线探测）
        </p>
      )}
      {diagQ.data && (
        <div data-testid="settings-diagnostics-card">
          <p className="af-product__muted">
            总体 {diagQ.data.ok ? "正常" : "存在异常项（见各域 next_step）"} ·
            生成于 {diagQ.data.generated_at}
          </p>
          {Object.entries(diagQ.data.domains).map(([name, d]) => (
            <div key={name} style={{ marginBottom: 8 }}>
              <span className="af-md__title">
                <Badge tone={d.ok ? "ok" : "warn"}>{name}</Badge>
              </span>
              {d.items.map((it, i) => {
                const ns = it.next_step ?? "";
                const hash = ns.indexOf("#");
                const route = hash >= 0 ? ns.slice(hash).match(/#\/[a-z]+/)?.[0] : undefined;
                return (
                  <div key={`${name}-${i}`} className="af-conn__row">
                    <span className="af-sb__hint af-product__muted">{it.check}</span>
                    <span className="af-sb__hint">
                      {it.ok ? "✓" : "✗"} {it.detail}
                      {it.next_step && (route
                        ? <>——<a href={route} data-testid={`diag-next-step-${name}`}>{ns.slice(ns.indexOf("#/"), (ns.indexOf("#/") + route.length))}</a>{ns.slice(ns.indexOf("#/") + route.length).replace(/^\)?[，。）]?/, "")}</>
                        : <>——{ns}</>)}
                    </span>
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

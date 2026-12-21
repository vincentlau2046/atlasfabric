// S7-⑥ 系统设置工作台（O5 设计 §3.6）：
// - 统一鉴权策略（all | off）+ sk-af-* 签发/吊销；签发明文一次性回显 +
//   「一键填入试验台/观测会话」（S7-⑦ 钥匙面同源——内存会话，不落存储）。
// - 三协议免摩擦试验台：Chat（/v1/chat/completions）/ Messages
//   （/v1/messages，anthropic 形）/ Responses（/v1/responses，input 形）。
// - 默认折叠的高级诊断：.integrity.json 六域状态（复用 IntegrityCard）+
//   InferFabric 配置导入（复用 ImportCard）+ reconcile/reset 运维区。
import { useEffect, useState } from "react";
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
import { useConfigDraftGuard, useConfigSync } from "../lib/configSync";
import { resolveConfigState } from "../lib/configEffectState";
import { ConfigDiffPreview, ConfigStateBadge } from "../lib/configDiffPreview";
import {
  fetchConfigExport, fetchConfigSnapshots, postConfigDiff, postConfigRestore,
  type ConfigExport, type ConfigSnapshot,
} from "../api/configBackup";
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

      {/* Q09 T2（0.1.44）：配置备份与恢复——脱敏导出/差异预览/快照历史/
          CAS 恢复（二次确认）；草稿守卫三动作（双标签页——绝不静默覆盖） */}
      <ConfigBackupCard />

      {/* Q07（0.1.42 T3）：自助诊断只读状态卡——逐域 ok/items/next_step
          （# 路由提示转链接）；[重新检查] refetch；与手动维护写操作显式分离 */}
      <VersionCard />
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

/** Q09 T2（0.1.44 工单 39cc）：配置备份与恢复卡。
 * - 导出：GET /admin/config/export → 下载脱敏 JSON（零明文——keys/secrets
 *   只含指纹）；
 * - 差异：上传对端导出 → 草稿建立（基线=当前 config_version）→ POST diff
 *   行呈现（带本域生效方式标注）；
 * - 草稿守卫（T1 双标签页）：版本轮询发现远端推进 ∧ 草稿在场 → 冲突态 +
 *   三动作 [对比差异]/[保留草稿重刷基线]/[放弃草稿加载最新]——草稿绝不
 *   静默覆盖；
 * - 快照恢复：最近有效配置快照列表（提交钩子滚动 5 份）→ 恢复（二次确认
 *   + CAS：expected=快照 revision 摘要，不一致 409 逐域如实呈现）。 */
function ConfigBackupCard() {
  const qc = useQueryClient();
  const guard = useConfigDraftGuard();
  useConfigSync();   // 版本轮询驱动（App 级单一版本源——页面不自建定时器）
  const [draft, setDraft] = useState<{ name: string; body: ConfigExport } | null>(null);
  const [diffLines, setDiffLines] = useState<string[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const snapsQ = useQuery({ queryKey: ["af-config-snapshots"], queryFn: fetchConfigSnapshots });

  const state = resolveConfigState({ localDirty: draft != null, remoteChanged: guard.conflict });

  // 版本晚到补登记：上传瞬间版本查询未就绪（本地端点常态毫秒级，竞态仅
  // 理论）——到位后立即补基线（同一渲染代），草稿基线绝不缺锚。
  useEffect(() => {
    if (draft && !guard.draft && guard.latest) {
      guard.markDraft(guard.latest.instance, guard.latest.config_version);
    }
  }, [draft, guard]);

  const runDiff = async (peer: ConfigExport) => {
    const local = await fetchConfigExport();
    const { diff } = await postConfigDiff(local, peer);
    setDiffLines(diff);
  };

  const onExport = async () => {
    setBusy(true); setMsg(null);
    try {
      const exp = await fetchConfigExport();
      const blob = new Blob([JSON.stringify(exp, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `atlasfabric-export-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      setMsg("导出已下载（零明文——keys/secrets 只含指纹，可携他端比差异）。");
    } catch (e) {
      setMsg(`导出失败：${apiErrorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const onUpload = async (file: File) => {
    setBusy(true); setMsg(null); setDiffLines(null);
    try {
      const body = JSON.parse(await file.text()) as ConfigExport;
      if (!body || body.atlasfabric_export !== 1) {
        setMsg("不是有效的 AtlasFabric 脱敏导出文件（atlasfabric_export 标记缺失）。");
        return;
      }
      if (guard.latest) guard.markDraft(guard.latest.instance, guard.latest.config_version);
      setDraft({ name: file.name, body });
      await runDiff(body);
    } catch (e) {
      setMsg(`差异预览失败：${apiErrorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  // 三动作（冲突裁决——草稿绝不静默覆盖）
  const onCompare = async () => {
    if (!draft) return;
    setBusy(true); setMsg(null);
    try {
      await runDiff(draft.body);
      setMsg("已按最新导出重算差异。");
    } catch (e) {
      setMsg(`差异预览失败：${apiErrorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };
  const onRebase = () => {
    guard.rebase();
    setMsg("已保留草稿并把基线重刷到最新版本（草稿内容未改动）。");
  };
  const onDiscard = () => {
    setDraft(null);
    setDiffLines(null);
    guard.discard();
    setMsg("已放弃草稿并加载最新配置投影。");
  };

  const onRestore = async (snap: ConfigSnapshot) => {
    const expected: Record<string, number> = {};
    for (const [k, v] of Object.entries(snap.revisions ?? {})) {
      if (typeof v === "number") expected[k] = v;
    }
    const first = "确认恢复快照 " + snap.name + "？三域声明面将覆盖为快照内容"
      + "（CAS：当前代不一致则拒绝落盘；keys 明文不在快照内，恢复后需重签密钥）。";
    if (!window.confirm(first)) return;
    if (!window.confirm("再次确认：恢复会覆盖当前 profiles/bindings/keys 声明面。继续？")) return;
    setBusy(true); setMsg(null);
    try {
      const v = await postConfigRestore(snap.name, expected);
      if (v.ok) {
        setMsg(`已恢复域：${v.restored_domains.join("、") || "（无文件域）"}。${v.note}`);
        await qc.invalidateQueries({ predicate: (q) =>
          typeof q.queryKey[0] === "string" && q.queryKey[0].startsWith("af-") });
      } else if (v.kind === "conflict") {
        const rows = Object.entries(v.conflict)
          .map(([d, c]) => `${d}: 当前 ${c.current} ≠ 快照 ${c.expected}`).join("；");
        setMsg(`恢复被拒（CAS 冲突，未落盘）：${rows}`);
      } else if (v.kind === "no-such") {
        setMsg("快照不存在（可能已被滚动清理）。");
      } else {
        setMsg(`恢复失败（${v.status}）：${v.message}`);
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="配置备份与恢复" actions={
      <ConfigStateBadge state={state} testid="settings-config-state" />
    }>
      <div className="af-conn__row">
        <Button data-testid="settings-config-export" disabled={busy}
          onClick={() => void onExport()}>导出配置（脱敏）</Button>
        <label className="af-btn" style={{ cursor: "pointer" }}>
          上传对端导出比差异
          <input type="file" accept="application/json,.json" style={{ display: "none" }}
            data-testid="settings-config-upload"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void onUpload(f);
              e.target.value = "";
            }} />
        </label>
        {draft && (
          <Button variant="danger" data-testid="settings-draft-discard"
            disabled={busy} onClick={onDiscard}>放弃草稿加载最新</Button>
        )}
      </div>
      {draft && (
        <p className="af-sb__hint" data-testid="settings-draft-note">
          草稿：{draft.name}（基线 {guard.draft?.baselineVersion ?? "—"}；远端绝不静默覆盖草稿）
        </p>
      )}
      {guard.conflict && draft && (
        <div className="af-product__warn" role="alert" data-testid="settings-draft-conflict">
          <p>远端配置已推进（{guard.latest?.config_version ?? "?"}），本地草稿基于旧版。</p>
          <div className="af-conn__row">
            <Button data-testid="settings-draft-compare" disabled={busy}
              onClick={() => void onCompare()}>对比差异</Button>
            <Button data-testid="settings-draft-rebase" disabled={busy}
              onClick={onRebase}>保留草稿重刷基线</Button>
          </div>
        </div>
      )}
      {msg && <p className="af-sb__hint" data-testid="settings-config-note">{msg}</p>}
      {diffLines !== null && (
        <ConfigDiffPreview lines={diffLines} testid="settings-config-diff" />
      )}
      <h4 className="af-md__title">最近有效配置快照（提交成功自动滚动保留 5 份）</h4>
      {snapsQ.isError && (
        <p className="af-product__muted">快照清单不可用 — {apiErrorMessage(snapsQ.error)}</p>
      )}
      {snapsQ.data && (snapsQ.data.snapshots.length === 0
        ? <p className="af-sb__hint af-product__muted" data-testid="settings-snapshots-empty">
            暂无快照（任一配置提交成功后自动生成）。</p>
        : <table className="af-table" data-testid="settings-config-snapshots">
            <thead><tr><th>快照</th><th>生成时间</th><th>域代</th><th></th></tr></thead>
            <tbody>
              {snapsQ.data.snapshots.map((sn) => (
                <tr key={sn.name}>
                  <td>{sn.name}</td>
                  <td>{sn.created_at ?? "—"}</td>
                  <td>{Object.entries(sn.revisions ?? {})
                    .map(([d, r]) => `${d}=${r ?? "?"}`).join(" ") || "—"}</td>
                  <td><Button variant="danger" disabled={busy}
                    data-testid={`settings-snapshot-restore-${sn.name}`}
                    onClick={() => void onRestore(sn)}>恢复</Button></td>
                </tr>
              ))}
            </tbody>
          </table>)}
      <p className="af-sb__hint af-product__muted">
        导出/差异零明文（keys/secrets 只含指纹）；恢复 = 声明面覆盖 + integrity
        基线重建，keys 明文需重签。
      </p>
    </Card>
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


type VersionReport = {
  installed: string | null;
  running: string | null;
  runtime: string | null;
  latest: string | null;
  checked_at: number | null;
  stale: boolean;
  update_available: boolean;
  restart_required: boolean;
  blockers?: string[];
  release_notes?: string | null;
};

const upgradeBlockerLabels: Record<string, string> = {
  upgrade_executor_unavailable: "当前版本仅支持检查更新",
  running_gateway_upgrade_status_unavailable: "运行中的网关尚未提供升级诊断，请用新版 CLI 检查安装包版本",
  compatibility_unverified: "尚未验证数据兼容性",
  rollback_artifact_unverified: "尚未验证回退包",
  install_prefix_not_writable: "安装目录不可写",
  disk_space_insufficient: "可用磁盘空间不足",
  disk_space_unknown: "无法读取可用磁盘空间",
  install_ownership_unknown: "无法识别安装来源",
  unsupported_platform: "平台暂不支持",
  node_or_npm_unavailable: "未找到 Node.js 或 npm",
  instance_ownership_unknown: "无法确认网关进程归属",
  service_manager_unverified: "尚未验证服务管理器的接管能力",
  configuration_integrity_failed: "配置完整性检查失败",
  database_schema_unknown: "无法读取请求库版本",
  database_schema_mismatch: "请求库版本与运行网关不匹配",
  release_evidence_unavailable: "官方发布信息暂未核实",
  no_newer_release: "没有较新的正式版本",
};

async function fetchVersionReport(check = false): Promise<VersionReport> {
  const path = check ? "check" : "status";
  const response = await fetch(`/admin/upgrade/${path}`, {
    method: check ? "POST" : "GET",
  });
  if (response.status === 404) {
    const legacy = await fetch("/api/status");
    if (!legacy.ok) throw new Error(`HTTP ${legacy.status}`);
    const status = await legacy.json() as { version?: string };
    return {
      installed: null, running: status.version ?? null, runtime: null, latest: null,
      checked_at: null, stale: true, update_available: false, restart_required: false,
      blockers: ["running_gateway_upgrade_status_unavailable"],
    };
  }
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json() as Promise<VersionReport>;
}

function VersionCard() {
  const client = useQueryClient();
  const [checking, setChecking] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);
  const query = useQuery({
    queryKey: ["af-versions"],
    queryFn: () => fetchVersionReport(),
    retry: false,
    refetchInterval: 30_000,
  });
  const report = query.data;
  async function check() {
    setChecking(true);
    setCheckFailed(false);
    try {
      await client.cancelQueries({ queryKey: ["af-versions"] });
      client.setQueryData(["af-versions"], await fetchVersionReport(true));
    } catch {
      setCheckFailed(true);
    } finally {
      setChecking(false);
    }
  }
  return (
    <Card title="产品版本" actions={
      <Button disabled={checking} onClick={() => void check()}>检查更新</Button>
    }>
      {query.isError && <p role="status">无法读取运行版本</p>}
      {checkFailed && <p role="alert">检查更新失败</p>}
      <dl>
        <dt>当前页面</dt><dd>{__APP_VERSION__}</dd>
        <dt>安装包</dt><dd>{report?.installed ?? "未知"}</dd>
        <dt>运行网关</dt><dd>{report?.running ?? "未知"}</dd>
        <dt>运行时标记</dt><dd>{report?.runtime ?? "未知"}</dd>
        <dt>npm 最新版</dt><dd>{report?.latest ?? "未知"}{report?.stale ? "（待核实）" : ""}</dd>
      </dl>
      {report?.checked_at != null && <p>上次检查 {new Date(report.checked_at * 1000).toLocaleString()}</p>}
      {report?.restart_required && <p role="status">安装包与运行网关版本不同，请核对实例后重启网关。</p>}
      {report?.running && report.running !== __APP_VERSION__ && <p role="status">当前页面与网关版本不同，请刷新页面。</p>}
      {report?.update_available && !report.stale && <p role="status">有新版本可用。</p>}
      {report?.release_notes && (
        <details>
          <summary>版本更新日志</summary>
          <p style={{ whiteSpace: "pre-wrap" }}>{report.release_notes}</p>
        </details>
      )}
      {!!report?.blockers?.length && (
        <details>
          <summary>升级准入详情</summary>
          <ul>
            {report.blockers.map((code) => <li key={code}>{upgradeBlockerLabels[code] ?? code}</li>)}
          </ul>
        </details>
      )}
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

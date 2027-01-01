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
import { useSaveGuard, withWriteTimeout } from "../lib/useSaveGuard";
import { setRouteDirty } from "../lib/dirtyForm";
import { ProfileExportCard } from "./ProfileExportCard";
import { ProfileImportCard } from "./ProfileImportCard";
import { ConfigDiffPreview, ConfigStateBadge } from "../lib/configDiffPreview";
import {
  fetchConfigExport, fetchConfigSnapshots, postConfigDiff, postConfigRestore,
  type ConfigExport, type ConfigSnapshot,
} from "../api/configBackup";
import { IntegrityCard } from "./settings/IntegrityCard";
import { ImportCard } from "./settings/ImportCard";
import { NetworkProxyCard } from "./settings/NetworkProxyCard";
import { SectionLinks, WorkbenchSection } from "./WorkbenchSections";
import "./workbenches.css";
import "./workbenchLayout.css";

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
  const opsGuard = useSaveGuard();       // W3（B2）：reconcile/reset 写互斥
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
    <div className="af-product wb-wide" data-testid="workbench-settings">
      <SectionLinks label="系统设置分区" sections={[
        { id: "settings-access", label: "访问与调试" },
        { id: "settings-configuration", label: "配置维护" },
        { id: "settings-diagnose", label: "版本与诊断" },
      ]} />
      <WorkbenchSection id="settings-access" title="访问与调试">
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
      </WorkbenchSection>

      <WorkbenchSection id="settings-configuration" title="配置维护">

        {/* Phase 6 N4（T-30）：企业代理与出站网络策略管理卡 */}
        <NetworkProxyCard />

        {/* Q09 T2（0.1.44）：配置备份与恢复——脱敏导出/差异预览/快照历史/
            CAS 恢复（二次确认）；草稿守卫三动作（双标签页——绝不静默覆盖） */}
        <ConfigBackupCard />

        <Card title="高级诊断与维护">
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
                <ProfileExportCard />
                <ProfileImportCard />
                <Card title="手动维护（写操作——reconcile/reset 显式隔离区）">
                  <div className="af-conn__row">
                    <Button data-testid="settings-ops-reconcile"
                      onClick={() => void (async () => {
                        if (!opsGuard.acquire("settings-config:write")) return;   // W3（B2）
                        try { await fetch("/admin/ops/reconcile", { method: "POST" }); }
                        catch { /* 呈现面走既有错误处理 */ }
                        finally { opsGuard.release("settings-config:write"); }
                      })()}
                      >reconcile（一致性校准）
                    </Button>
                    <Button variant="danger" data-testid="settings-ops-reset"
                      onClick={() => {
                        if (window.confirm("确认 reset？降级语义 = 停全部自有引擎 + 清账本。")) {
                          void (async () => {
                            if (!opsGuard.acquire("settings-config:write")) return;
                            try { await fetch("/admin/ops/reset", { method: "POST" }); }
                            catch { /* 同上 */ }
                            finally { opsGuard.release("settings-config:write"); }
                          })();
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
      </WorkbenchSection>

      <WorkbenchSection id="settings-diagnose" title="版本与诊断">
        {/* Q07（0.1.42 T3）：自助诊断只读状态卡——逐域 ok/items/next_step
            （# 路由提示转链接）；[重新检查] refetch；与手动维护写操作显式分离 */}
        <VersionCard />
        <DiagnosticsCard />
      </WorkbenchSection>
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
  const restoreGuard = useSaveGuard();   // W3：settings-config:write 锁
  useConfigSync();   // 版本轮询驱动（App 级单一版本源——页面不自建定时器）
  const [draft, setDraft] = useState<{ name: string; body: ConfigExport } | null>(null);
  const [diffLines, setDiffLines] = useState<string[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const snapsQ = useQuery({ queryKey: ["af-config-snapshots"], queryFn: fetchConfigSnapshots });

  const state = resolveConfigState({ localDirty: draft != null, remoteChanged: guard.conflict });
  // A1（实现评审）：Settings 脏注册（上传草稿在场=脏——含待比对差异）
  const draftPresent = draft != null;
  useEffect(() => {
    setRouteDirty("settings", "draft", draftPresent);
    return () => setRouteDirty("settings", "draft", false);
  }, [draftPresent]);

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
    if (!restoreGuard.acquire("settings-config:write")) return;   // W3（P3）锁键表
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
      restoreGuard.release("settings-config:write");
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
      {report?.update_available && !report.stale && report.latest
        && <UpgradeFlow target={report.latest} />}
    </Card>
  );
}

/* ---- U3 · T-08 断线续查（FR-08）----
 * 页面只缓存任务 ID（sessionStorage，本页会话）；升级期间网关切换/离线时
 * 仅退避重试读取（绝不重发申请——D3 单次授权纪律的提交面同源约束）；重连
 * 后按任务 ID 找回同一任务展示终态；旧版网关缺任务接口时降级为可执行的
 * CLI 同源查询指引。确认页展示来源/目标/摘要/停服影响/回退资格；真实调用
 * 选项显式禁用（D3 随后续包开放，默认本地合成验证）。 */
type PlanSheet = {
  plan_id: string; confirmation: string; expires_at: number;
  source: { version: string; sha256: string };
  target: { version: string; sha256: string };
  platform: string; prefix: string; root: string;
  maintenance_impact: string; real_call_default: boolean;
};
type JobSnapshot = {
  job_id: string; state: string; terminal: boolean; next_legal: string[];
  rollback_count: number; created_at: number | null; updated_at: number | null;
  steps_total: number; steps: { seq: number; step: string; detail: string; at: number }[];
  source: { version: string } | null; target: { version: string; sha256?: string } | null;
  platform: string | null;
};
const JOB_KEY = "af-upgrade-job";
const upgradeStateLabels: Record<string, string> = {
  prepared: "已受理（准备）", rehearsed: "离线演练通过", draining: "排空中",
  backed_up: "整代备份完成", switching: "切换中", verifying: "安装事实核验中",
  committed: "切换已提交（不可逆点已过）", succeeded: "升级成功",
  failed_precheck: "准入未通过（未动安装）", cancelled: "已取消（旧服务恢复）",
  rolled_back: "已回退到旧版", recovery_required: "需要救援（见指引）",
};
function readStoredJob(): string | null {
  try { return window.sessionStorage.getItem(JOB_KEY); } catch { return null; }
}
function storeJob(id: string): void {
  try { window.sessionStorage.setItem(JOB_KEY, id); } catch { /* 无存储容忍 */ }
}
function clearJob(): void {
  try { window.sessionStorage.removeItem(JOB_KEY); } catch { /* 无存储容忍 */ }
}
async function fetchPlanSheet(target: string): Promise<PlanSheet> {
  const r = await fetch("/admin/upgrade/plan", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target_version: target }),
  });
  if (!r.ok) {
    const body = await r.json().catch(() => ({})) as { detail?: string; error?: string };
    throw new Error(body.detail ?? body.error ?? `HTTP ${r.status}`);
  }
  return r.json() as Promise<PlanSheet>;
}
async function submitJob(plan: PlanSheet): Promise<JobSnapshot> {
  const r = await fetch("/admin/upgrade/jobs", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      plan_id: plan.plan_id, confirmation: plan.confirmation,
      idempotency_key: (globalThis.crypto?.randomUUID?.() ?? `k-${Date.now()}-${Math.random().toString(36).slice(2)}`),
      verify_mode: "synthetic",
    }),
  });
  const body = await r.json().catch(() => ({})) as JobSnapshot & { detail?: string; error?: string };
  if (!r.ok) throw new Error(body.detail ?? body.error ?? `HTTP ${r.status}`);
  return body;
}
async function fetchJob(id: string): Promise<JobSnapshot> {
  const r = await fetch(`/admin/upgrade/jobs/${id}`);
  if (r.status === 404) {
    const err = new Error("job_missing") as Error & { missing?: boolean };
    err.missing = true;
    throw err;
  }
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json() as Promise<JobSnapshot>;
}

function UpgradeFlow({ target }: { target: string }) {
  const guard = useSaveGuard();   // W3：upgrade:submit 同步锁（双击恰一次申请）
  const [sheet, setSheet] = useState<PlanSheet | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [jobId, setJobId] = useState<string | null>(readStoredJob());
  const query = useQuery({
    queryKey: ["af-upgrade-job", jobId],
    queryFn: () => fetchJob(jobId as string),
    enabled: jobId != null,
    // 404（旧版网关缺接口）是确定性结果——不重试，立即降级 CLI 指引；
    // 其余错误（升级维护窗内网关不可达）退避重试 3 次（2s/4s/8s）。
    retry: (failureCount, error) => !(error as { missing?: boolean })?.missing && failureCount < 3,
    retryDelay: (attempt) => Math.min(2000 * 2 ** attempt, 15000),
    refetchInterval: (q) => (q.state.data?.terminal ? false : 2000),
  });
  const job = query.data;
  const missing = Boolean((query.error as { missing?: boolean } | null)?.missing);

  async function openPlan() {
    setPlanError(null);
    try { setSheet(await fetchPlanSheet(target)); } catch (e) { setPlanError(String((e as Error).message)); }
  }
  async function confirm() {
    if (!sheet) return;
    if (!guard.acquire("upgrade:submit")) return;   // W3（P3）：同 tick 双击恰一次申请
    setPlanError(null);
    try {
      // W3（D1，评审口径②）：提交前重拉 plan 比对（plan_id/target.sha256/
      // version）——目标或基线推进 → 确认页失效重出，绝不提交陈旧计划。
      let fresh: PlanSheet;
      try {
        fresh = await fetchPlanSheet(target);
      } catch (e) {
        setPlanError(`确认校验失败（未提交）：${String((e as Error).message)}——请重新查看升级计划。`);
        return;
      }
      if (fresh.plan_id !== sheet.plan_id
          || fresh.target?.sha256 !== sheet.target?.sha256
          || fresh.target?.version !== sheet.target?.version
          || sheet.target.version !== target) {
        setSheet(null);
        setPlanError("升级计划已变化（目标或基线推进）——本次提交已取消，请重新查看升级计划再确认（D1）。");
        return;
      }
      // W3（D1）：确认单过期作废（expires_at 秒/毫秒双单位容忍）
      const expMs = sheet.expires_at > 1e12 ? sheet.expires_at : sheet.expires_at * 1000;
      if (expMs < Date.now()) {
        setSheet(null);
        setPlanError("确认页已过期——请重新查看升级计划再确认（D1）。");
        return;
      }
      setSubmitting(true);
      // W3（A4）：显式写超时——挂起申请超时进 catch 如实浮出，不静默不重发
      const snap = await withWriteTimeout(submitJob(sheet));
      storeJob(snap.job_id);
      setJobId(snap.job_id);
      setSheet(null);
    } catch (e) { setPlanError(String((e as Error).message)); } finally {
      setSubmitting(false);
      guard.release("upgrade:submit");
    }
  }

  if (jobId != null) {
    // 任务面：结果/断线/旧版三态（同源查询只读，绝不重发申请）
    if (missing) {
      return (
        <div data-testid="upgrade-result" style={{ marginTop: 8 }}>
          <p role="status">运行网关暂未提供任务查询接口（旧版或服务未恢复）。</p>
          <p className="af-product__muted" data-testid="upgrade-cli-guide">
            本地同源查询：<code>atlasfabric upgrade status --job {jobId}</code>
            （任务目录 <code>~/.atlasfabric/upgrade-jobs</code>，不经网关可离线查询）
          </p>
        </div>
      );
    }
    if (query.isError) {
      return (
        <div data-testid="upgrade-disconnect" style={{ marginTop: 8 }}>
          <p role="status">网关暂时不可达（升级维护窗口）。正在退避重连，仅重试查询——不会重复提交升级。</p>
          <p className="af-product__muted" data-testid="upgrade-cli-guide">
            也可本地查询：<code>atlasfabric upgrade status --job {jobId}</code>
          </p>
        </div>
      );
    }
    if (job) {
      return (
        <div data-testid="upgrade-result" style={{ marginTop: 8 }}>
          <p role="status" data-testid="upgrade-result-state">
            任务 {job.job_id} · {upgradeStateLabels[job.state] ?? job.state}
            {job.terminal ? "（终态）" : "……"}
          </p>
          {job.state === "succeeded" && (
            <>
              <p>升级完成——新网关已接管。请刷新页面核对新版本。</p>
              <VerifyPanel jobId={job.job_id} targetVersion={job.target?.version ?? null} />
            </>
          )}
          {job.state === "rolled_back" && <p role="alert">已自动回退到 {job.source?.version ?? "旧版"}：旧包恢复服务，可稍后重试升级。</p>}
          {job.state === "failed_precheck" && <p role="alert">准入未通过（安装未发生）：{job.steps.at(-1)?.detail ?? "详见任务台账"}</p>}
          {job.state === "recovery_required" && (
            <p role="alert">回退未完成，需要救援。指引：<code>node upgrade-supervise.cjs rescue</code> 或查看任务目录台账。</p>
          )}
          {job.rollback_count > 0 && <p className="af-product__muted">回退次数：{job.rollback_count}</p>}
          {job.terminal
            ? <Button onClick={() => { clearJob(); setJobId(null); }}>关闭</Button>
            : <p className="af-product__muted">最近步骤：{job.steps.at(-1)?.step ?? "—"}（{job.steps_total} 步）</p>}
        </div>
      );
    }
    return <p className="af-product__muted" data-testid="upgrade-result">正在读取任务状态……</p>;
  }

  if (sheet) {
    const sha12 = (s: string) => s.slice(0, 12);
    return (
      <div data-testid="upgrade-confirm" style={{ marginTop: 8 }}>
        <dl>
          <dt>来源</dt><dd>{sheet.source.version}（sha256 {sha12(sheet.source.sha256)}…）</dd>
          <dt>目标</dt><dd data-testid="upgrade-confirm-target">{sheet.target.version}（sha256 {sha12(sheet.target.sha256)}…）</dd>
          <dt>回退资格</dt><dd>整代备份 + 旧包已缓存，可受控回退（D2）</dd>
        </dl>
        <p className="af-product__muted">{sheet.maintenance_impact}</p>
        <label style={{ display: "block", margin: "6px 0" }}>
          <input type="checkbox" disabled data-testid="upgrade-real-call-opt" />
          {" "}真实 Claude 验证（升级成功后于下方客户端复核面板单次授权发起；本版默认本地合成验证，零外部调用）
        </label>
        {planError && <p role="alert" data-testid="upgrade-error">{planError}</p>}
        <Button disabled={submitting} onClick={() => void confirm()} data-testid="upgrade-confirm-go">
          确认升级到 {sheet.target.version}
        </Button>
      </div>
    );
  }

  return (
    <div style={{ marginTop: 8 }}>
      {planError && <p role="alert" data-testid="upgrade-error">{planError}</p>}
      <Button onClick={() => void openPlan()} data-testid="upgrade-plan-open">查看升级计划</Button>
    </div>
  );
}

/* ---- U3 · T-09（D3）客户端复核面板 ----
 * 升级成功后对「新网关」的复核：默认合成验证（healthz + /api/status 版本对
 * + pools dry-run 零副作用选择）——零外部模型调用；真实 Claude 验证仅在
 * 显式勾选后经网关单次授权账本发起（无工具、max_tokens=1 短请求；结果
 * 未知=待复核，禁止自动补发）。密钥只入内存会话，不落任何存储。 */
type VerifyRec = { job_id: string; mode: string; outcome: string | null; detail?: string };
const verifyOutcomeLabels: Record<string, string> = {
  ok: "复核通过", rate_limited: "外部限流（待复核）", timeout: "超时（待复核，结果未知）",
  failed: "失败（待复核）",
};
function VerifyPanel({ jobId, targetVersion }: { jobId: string; targetVersion: string | null }) {
  const [synthetic, setSynthetic] = useState<{ ok: boolean; checks: Record<string, unknown> } | null>(null);
  const [rec, setRec] = useState<VerifyRec | null>(null);
  const [recLoaded, setRecLoaded] = useState(false);
  const [consent, setConsent] = useState(false);
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      // 合成验证：同源三检——构造上即零外部模型流量
      const checks: Record<string, unknown> = { external_calls: 0 };
      let ok = true;
      try {
        const h = await fetch("/healthz");
        checks.healthz = h.ok; ok = ok && h.ok;
      } catch { checks.healthz = false; ok = false; }
      try {
        const r = await fetch("/api/status");
        const s = await r.json() as { version?: string };
        checks.status_version = r.ok ? s.version ?? null : null;
        // 证据核验（安全复审）：版本必须与升级目标精确一致，缺目标即不通过
        checks.version_match = r.ok && targetVersion != null && s.version === targetVersion;
        ok = ok && checks.version_match === true;
      } catch { checks.version_match = false; ok = false; }
      try {
        const r = await fetch("/admin/pools/dry-run", {
          method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
        });
        const d = await r.json() as { chosen?: unknown; reason?: unknown };
        // 已定义成功形：{chosen, reason} 双键在场且 HTTP ok
        checks.pools_dryrun = r.ok && typeof d === "object" && d !== null
          && "chosen" in d && "reason" in d;
        ok = ok && checks.pools_dryrun === true;
      } catch { checks.pools_dryrun = false; ok = false; }
      if (alive) setSynthetic({ ok, checks });
      try {
        const r = await fetch(`/admin/upgrade/verify/${jobId}`);
        if (alive) {
          if (r.ok) setRec(await r.json() as VerifyRec);
          setRecLoaded(true);
        }
      } catch { if (alive) setRecLoaded(true); }
    })();
    return () => { alive = false; };
  }, [jobId, targetVersion]);

  async function runReal() {
    setError(null);
    setBusy(true);
    try {
      const g = await fetch("/admin/upgrade/verify", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobId, mode: "real" }),
      });
      const gBody = await g.json().catch(() => ({})) as { detail?: string; error?: string };
      if (g.status === 409) { setError(gBody.detail ?? "授权已消费"); return; }
      if (!g.ok) { setError(gBody.detail ?? gBody.error ?? `HTTP ${g.status}`); return; }
      // 短请求：无工具、无会话持久化、max_tokens=1
      let outcome: string, detail = "";
      try {
        const res = await fetch("/v1/chat/completions", {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${key.trim()}` },
          body: JSON.stringify({ model: model.trim(), max_tokens: 1, messages: [{ role: "user", content: "ping" }] }),
        });
        const body = await res.json().catch(() => ({})) as { id?: string; error?: { message?: string } };
        const replyText = (body as { choices?: [{ message?: { content?: unknown } }] })
          ?.choices?.[0]?.message?.content;
        if (res.status === 429) { outcome = "rate_limited"; detail = body?.error?.message ?? "外部限流"; } else if (!res.ok) {
          outcome = "failed"; detail = body?.error?.message ?? `HTTP ${res.status}`;
        } else if (typeof replyText !== "string") {
          // 2xx 但形态不符/带内错误体——fail-closed，不判通过
          outcome = "failed"; detail = "回复形态不符（choices[0].message.content 非字符串）";
        } else { outcome = "ok"; detail = body?.id ? `请求 ${body.id}` : ""; }
      } catch (e) {
        outcome = "timeout"; detail = "结果未知（待复核）";
        void e;
      }
      const o = await fetch("/admin/upgrade/verify/outcome", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobId, outcome, detail }),
      });
      setRec(await o.json() as VerifyRec);
    } catch (e) {
      setError(String((e as Error).message));
    } finally { setBusy(false); }
  }

  return (
    <div data-testid="verify-panel" style={{ marginTop: 8, borderTop: "1px solid rgba(128,128,128,.25)", paddingTop: 8 }}>
      <p className="af-product__muted">客户端复核（D3）</p>
      <p data-testid="verify-synthetic-state" role="status">
        {synthetic === null
          ? "合成验证运行中……（零外部模型调用）"
          : synthetic.ok
            ? `合成验证通过（零外部模型调用）——status ${String(synthetic.checks.status_version ?? "?")}`
            : "合成验证未通过——见下方诊断"}
      </p>
      {recLoaded && rec && (
        <p data-testid="verify-state" role={rec.outcome === "ok" ? "status" : "alert"}>
          真实验证：{verifyOutcomeLabels[rec.outcome ?? ""] ?? "已授权，结果未知（待复核）——按 D3 禁止自动补发"}
          {rec.detail ? `（${rec.detail}）` : ""}
        </p>
      )}
      {error && <p role="alert" data-testid="verify-error">{error}</p>}
      {!rec ? (
        <div>
          <label style={{ display: "block", margin: "4px 0" }}>
            <input type="checkbox" checked={consent} disabled={busy}
              onChange={(e) => setConsent(e.target.checked)} data-testid="verify-real-consent" />
            {" "}发起真实 Claude 验证（将产生少量费用；单次授权，结果未知时不会自动补发）
          </label>
          {consent && (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "4px 0" }}>
              <input type="password" placeholder="访问密钥（仅内存会话）" value={key}
                onChange={(e) => setKey(e.target.value)} data-testid="verify-real-key"
                style={{ minWidth: 200 }} />
              <input type="text" placeholder="模型名" value={model}
                onChange={(e) => setModel(e.target.value)} data-testid="verify-real-model" />
              <button type="button" className="af-btn" disabled={busy || !key.trim() || !model.trim()}
                onClick={() => void runReal()} data-testid="verify-real-go">发起验证（1 token）</button>
            </div>
          )}
        </div>
      ) : null}
    </div>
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

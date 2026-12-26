// S7-④ 云端接入工作台（O5 设计 §3.4）：左右分框 Master-Detail。
// - 左列表：cloud.json 厂商（/admin/cloud/providers）+ O4 OAuth 账号池
//   （/admin/oauth/accounts 掩码清单，绝不含 token 明文 R-O4-2）+ 兼容保留
//   的 profiles/bindings 上游（/admin/profiles，只读呈现）。
// - 预设快添抽屉：/admin/cloud/presets 快添（preset + api_key）与手填形态。
// - 右侧编辑：启用/停用（provider-update CAS 指纹）、探测连通性
//   （provider-test）、保存接入配置（provider-update + expected_config_
//   fingerprint）；api_key|oauth 双凭据表单（OAuth = 掩码账号 + /admin/quota
//   配额摘要 + device flow 绑定新账号）；可路由模型勾选网格（enabled_models
//   ∪ model_specs ∪ 注册表并集——provider-models enable/disable/add；
//   短别名 aliases 展示）。
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card, Drawer } from "@atlaswork/ui-kit";
import {
  addCloudProviderManual,
  addCloudProviderPreset,
  aliasOf,
  deleteCloudProvider,
  cloudDiscover,
  fetchCloudPresets,
  fetchCloudProviders,
  postProviderAlias,
  postProviderModels,
  postProviderUpdate,
  providerTest,
  summarizeProviderTest,
  unionCloudModelIds,
  type CloudProvider,
} from "../api/cloud";
import { fetchUpstreamsLayered } from "../api/af/upstreams";
import { apiErrorMessage } from "../api/client";
import { useSaveGuard, withWriteTimeout, WRITE_CONFIG, type VerifyOutcome } from "../lib/useSaveGuard";
import { setRouteDirty } from "../lib/dirtyForm";
import { SectionLinks } from "./WorkbenchSections";
import "./workbenches.css";
import "./workbenchLayout.css";

interface OAuthAccount {
  account_id: string;
  provider?: string | null;
  expired: boolean;
  expires_at?: number | null;
  has_refresh: boolean;
}

interface QuotaView {
  providers?: Record<string, {
    probe?: unknown;
    accounts?: { account_id?: string; expired?: boolean; window?: Record<string, unknown> }[];
  }>;
}

function fmtExpires(ts?: number | null): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

export function CloudWorkbench() {
  const providersQ = useQuery({ queryKey: ["af-cloud-providers"], queryFn: fetchCloudProviders });
  const oauthQ = useQuery({ queryKey: ["af-oauth-accounts"], queryFn: async () => {
    const { data } = await apiGet<{ accounts: OAuthAccount[] }>("/admin/oauth/accounts");
    return data.accounts ?? [];
  } });
  const quotaQ = useQuery({ queryKey: ["af-quota"], queryFn: async () => {
    const { data } = await apiGet<QuotaView>("/admin/quota");
    return data;
  } });
  const profilesQ = useQuery({ queryKey: ["af-upstreams"], queryFn: fetchUpstreamsLayered });

  const [selected, setSelected] = useState<string | null>(null);   // provider:name | oauth:<provider>
  const [addOpen, setAddOpen] = useState(false);
  const providers = providersQ.data?.providers ?? [];
  const oauthAccounts = oauthQ.data ?? [];
  const oauthProviders = useMemo(
    () => [...new Set((oauthQ.data ?? []).map((a) => a.provider || "(unknown)"))].sort(),
    [oauthQ.data]);

  // 选中缺省 = 第一家厂商
  const active = selected
    ?? (providers[0]?.name ? `provider:${providers[0].name}` : oauthProviders[0] ? `oauth:${oauthProviders[0]}` : null);
  const activeProviderName = active?.startsWith("provider:") ? active.slice(9) : null;
  const activeOAuthProvider = active?.startsWith("oauth:") ? active.slice(6) : null;
  const activeProvider: CloudProvider | undefined = providers.find((p) => p.name === activeProviderName);

  return (
    <div className="af-product wb-wide" data-testid="workbench-cloud">
      <Card
        title="接入源与授权"
        actions={
          <button type="button" className="af-btn af-btn--primary" data-testid="cloud-add-source"
            onClick={() => setAddOpen(true)}>
            + 添加接入源
          </button>
        }
      >
        <div className="wb-status-actions">
          <p className="wb-note">选择接入源查看连接和可路由模型，或查看 OAuth 账号授权和配额。</p>
          <SectionLinks label="云端接入分区" sections={[
            { id: "cloud-providers-title", label: "接入源" },
            { id: "cloud-oauth-title", label: "授权与配额" },
          ]} />
        </div>
        <div className="af-md wb-master">
          <div className="af-md__list" data-testid="cloud-list">
            <h4 className="wb-detail-heading" id="cloud-providers-title" tabIndex={-1}>接入源</h4>
            {providersQ.isError ? <p className="wb-note" role="alert">接入源读取失败。</p>
              : providersQ.isPending ? <p className="wb-note">正在读取接入源…</p>
              : providers.length === 0 && <p className="wb-note">暂无 API 密钥接入源。</p>}
            {providers.map((p) => {
              // Q38/v0.1.40 面板重构：状态灯（启停）+ 认证徽章（API Key/OAuth
              // 可并存——双凭据设计）+ 可路由模型数
              const oauthCount = oauthAccounts.filter(
                (a) => (a.provider || "(unknown)") === p.name).length;
              return (
              <button key={p.name} type="button"
                className={`af-md__item${active === `provider:${p.name}` ? " is-active" : ""}`}
                aria-pressed={active === `provider:${p.name}`}
                data-testid={`cloud-item-${p.name}`}
                onClick={(event) => {
                      setSelected(`provider:${p.name}`);
                      const detail = event.currentTarget.closest(".af-md")?.lastElementChild;
                      if (window.innerWidth <= 900) requestAnimationFrame(() => detail?.scrollIntoView?.({ block: "start" }));
                    }}>
                <span className="af-md__title">
                  {p.display_name || p.name}
                </span>
                <span className="wb-badges">
                  <Badge tone={p.enabled === false ? "neutral" : "ok"}>{p.enabled === false ? "已停用" : "已启用"}</Badge>
                  <Badge tone="info">API 密钥</Badge>
                  {oauthCount > 0 && <Badge tone="info">OAuth ×{oauthCount}</Badge>}
                </span>
                <span className="af-md__meta">{p.routable_count ?? 0} 可路由 · {p.preset_id ?? "手填"}</span>
              </button>
              );
            })}
            <h4 className="wb-detail-heading" id="cloud-oauth-title" tabIndex={-1}>授权与配额</h4>
            {oauthQ.isError ? <p className="wb-note" role="alert">授权账号读取失败。</p>
              : oauthQ.isPending ? <p className="wb-note">正在读取授权账号…</p>
              : oauthProviders.length === 0 && <p className="wb-note">暂无 OAuth 账号。</p>}
            {oauthProviders.map((prov) => (
              <button key={prov} type="button"
                className={`af-md__item${active === `oauth:${prov}` ? " is-active" : ""}`}
                aria-pressed={active === `oauth:${prov}`}
                data-testid={`cloud-oauth-${prov}`}
                onClick={(event) => {
                      setSelected(`oauth:${prov}`);
                      const detail = event.currentTarget.closest(".af-md")?.lastElementChild;
                      if (window.innerWidth <= 900) requestAnimationFrame(() => detail?.scrollIntoView?.({ block: "start" }));
                    }}>
                <span className="af-md__title">{prov} 账号池</span>
                <span className="af-md__meta">
                  {oauthAccounts.filter((a) => (a.provider || "(unknown)") === prov).length} 账号 ·
                  {" "}{oauthAccounts.filter((a) => (a.provider || "(unknown)") === prov && !a.expired).length} 有效
                </span>
              </button>
            ))}
            <details className="af-md__compat" data-testid="cloud-compat">
              <summary className="af-sb__hint af-product__muted">兼容配置（只读折叠）</summary>
              {(profilesQ.data?.rows ?? []).map((row) => (
                <div key={row.id} className="af-md__item" data-testid={`cloud-profile-${row.id}`} style={{ cursor: "default" }}>
                  <span className="af-md__title">{row.id} {row.enabled ? "" : <Badge tone="neutral">停用</Badge>}</span>
                  <span className="af-md__meta">{row.kind} · {(row.models ?? []).join(", ") || "—"} · {row.note}</span>
                </div>
              ))}
              <p className="af-sb__hint af-product__muted">无前缀裸模型名默认优先于云端接入（路由判定序）。</p>
            </details>
          </div>

          <div className="wb-master-detail">
            {activeProvider && <div className="wb-detail-heading">
              <h4>{activeProvider.display_name || activeProvider.name}</h4>
              <span className="wb-note">连接设置与可路由模型</span>
            </div>}
            {activeOAuthProvider && <div className="wb-detail-heading">
              <h4>{activeOAuthProvider}</h4>
              <span className="wb-note">OAuth 账号与配额窗口</span>
            </div>}
            {activeProvider && activeProviderName && (
              <ProviderDetail key={activeProviderName} provider={activeProvider} quota={quotaQ.data}
                onDeleted={() => setSelected(null)} />
            )}
            {activeOAuthProvider && (
              <OAuthDetail provider={activeOAuthProvider}
                accounts={oauthAccounts.filter((a) => (a.provider || "(unknown)") === activeOAuthProvider)}
                quota={quotaQ.data} />
            )}
            {!activeProvider && !activeOAuthProvider && providersQ.isSuccess && oauthQ.isSuccess && (
              <p className="af-product__muted">尚无接入源——点右上角「+ 添加接入源」。</p>
            )}
          </div>
        </div>
      </Card>

      <AddSourceDrawer open={addOpen} onClose={() => setAddOpen(false)} />
    </div>
  );
}

function AddSourceDrawer(props: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const presetsQ = useQuery({ queryKey: ["af-cloud-presets"], queryFn: fetchCloudPresets, enabled: props.open });
  // S7i-2（安全评审十批 #2）：凭据独立态 = per-preset 键控输入——单一共享
  // 输入会被串用到别的预设（跨预设凭据串用）；切换目标即天然隔离，提交
  // 成功清空对应输入；在途防并发重复提交。
  const [presetKeys, setPresetKeys] = useState<Record<string, string>>({});
  const [inFlight, setInFlight] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  // v0.1.40（用户工作单）两步式抽屉：第一步选形态（预设 id 或 "manual"），
  // 第二步才出凭据表单——凭据输入不与形态选择同屏（S7i-2 per-预设键控保留）。
  const [pick, setPick] = useState<string | null>(null);
  const [manual, setManual] = useState({ name: "", openai: "", anthropic: "", key: "" });
  if (!props.open) return null;

  const addPreset = async (presetId: string) => {
    if (inFlight) return;   // 防并发重复提交
    setInFlight(presetId);
    try {
      await addCloudProviderPreset(presetId, presetKeys[presetId] ?? "");
      setNote(`${presetId} 已添加。`);
      setPresetKeys((prev) => ({ ...prev, [presetId]: "" }));   // 成功清空对应凭据
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
    } catch (e) {
      setNote(`添加失败：${apiErrorMessage(e)}`);
    } finally {
      setInFlight(null);
    }
  };
  const addManual = async () => {
    if (inFlight) return;
    setInFlight("manual");
    try {
      await addCloudProviderManual({
        name: manual.name, api_key: manual.key,
        openai_base: manual.openai, anthropic_base: manual.anthropic,
      });
      setNote(`${manual.name} 已添加。`);
      setManual({ name: "", openai: "", anthropic: "", key: "" });
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
    } catch (e) {
      setNote(`添加失败：${apiErrorMessage(e)}`);
    } finally {
      setInFlight(null);
    }
  };

  return (
    <Drawer open onClose={props.onClose} title="添加接入源" ariaLabel="添加接入源">
      <div data-testid="cloud-add-drawer">
        {!pick && (
          <>
            <h4 className="af-md__title">第一步：选择接入形态</h4>
            {(presetsQ.data ?? []).map((p) => (
              <button key={p.id} type="button" className="af-md__item"
                data-testid={`cloud-add-pick-${p.id}`}
                onClick={() => { setPick(p.id); setNote(null); }}>
                <span className="af-md__title">{p.display_name || p.id}</span>
                <span className="af-md__meta">{p.id} · {p.model_count ?? "—"} 模型 · API Key 接入</span>
              </button>
            ))}
            <button type="button" className="af-md__item" data-testid="cloud-add-pick-manual"
              onClick={() => { setPick("manual"); setNote(null); }}>
              <span className="af-md__title">手填接入</span>
              <span className="af-md__meta">自定义 base URL + API Key</span>
            </button>
          </>
        )}
        {pick && (() => {
          const picked = pick === "manual"
            ? null
            : (presetsQ.data ?? []).find((p) => p.id === pick);
          return (
            <>
              <h4 className="af-md__title">第二步：凭据{picked ? `（${picked.display_name || picked.id}）` : "（手填接入）"}</h4>
              {picked ? (
                <div className="af-product__form">
                  <div className="af-sb__hint af-product__muted">{picked.id} · {picked.model_count ?? "—"} 模型</div>
                  <label>API Key
                    <input className="af-input" type="password" style={{ width: 220 }}
                      data-testid={`cloud-add-preset-key-${picked.id}`}
                      placeholder="api_key（只经请求体透传）"
                      value={presetKeys[picked.id] ?? ""}
                      onChange={(e) => setPresetKeys((prev) => ({ ...prev, [picked.id]: e.target.value }))} />
                  </label>
                  <button type="button" className="af-btn af-btn--primary"
                    data-testid={`cloud-add-preset-apply-${picked.id}`}
                    disabled={inFlight !== null}
                    onClick={() => void addPreset(picked.id)}>
                    {inFlight === picked.id ? "添加中…" : "添加"}
                  </button>
                </div>
              ) : (
                <div className="af-product__form">
                  <label>名称<input className="af-input" data-testid="cloud-add-manual-name" value={manual.name}
                    onChange={(e) => setManual((m) => ({ ...m, name: e.target.value }))} /></label>
                  <label>OpenAI Base<input className="af-input" data-testid="cloud-add-manual-openai" value={manual.openai}
                    onChange={(e) => setManual((m) => ({ ...m, openai: e.target.value }))} /></label>
                  <label>Anthropic Base<input className="af-input" data-testid="cloud-add-manual-anthropic" value={manual.anthropic}
                    onChange={(e) => setManual((m) => ({ ...m, anthropic: e.target.value }))} /></label>
                  <label>API Key<input className="af-input" type="password" data-testid="cloud-add-manual-key" value={manual.key}
                    onChange={(e) => setManual((m) => ({ ...m, key: e.target.value }))} /></label>
                  <button type="button" className="af-btn af-btn--primary" data-testid="cloud-add-manual-apply"
                    disabled={inFlight !== null}
                    onClick={() => void addManual()}>添加</button>
                </div>
              )}
              <button type="button" className="af-btn" data-testid="cloud-add-back"
                onClick={() => { setPick(null); setNote(null); }}>← 返回重选</button>
            </>
          );
        })()}
        {note && <p className="af-sb__hint af-product__muted">{note}</p>}
      </div>
    </Drawer>
  );
}

/** 厂商编辑区（api_key 凭据形态）。
 * S7i-3（十批 #3）：草稿 CAS——选定（挂载）即捕获 config_fingerprint；
 * 提交体只带**显式编辑过的字段**（enabled/URL/key 各自 dirty 追踪）；
 * 409 冲突 → 保留编辑 + 提示重载合并；enable 开关失败回滚服务端确认态。
 * S7i-1（#2）：key 替换 payload 带 key_action:"replace"；网关对外部托管
 * key 的报错如实浮出且不清输入；仅服务端确认成功后显示「已保存」并清空。
 * S7i-4（#4）：探测结果绑定探测时 fingerprint，渲染前比对当前版本——
 * 不匹配即丢弃（配置推进/凭据变更后既有结果失效）。
 * S7i-5（#5，核出语义）→ Q09 #3（0.1.44）解锁改判：floor_models =
 * (enabled_models ∪ model_specs 键) − disabled_models（cloud.py 实核）——
 * 声明面模型（spec 键）勾选=地板可达，停用进 disabled_models（声明保留、
 * 地板退出）；user-added 维持 enabled_models 面。徽章标注声明来源。 */
// 0.1.49 前收口（工作单 39cc）：VL 三态视觉字形——眼（已支持）/斜眼（纯文本）/
// 虚瞳眼（未标）；stroke=currentColor 随胶囊 token 着色（theme 纪律：零颜色字面量）。
function VlGlyph({ state }: { state: boolean | null | undefined }) {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {state === false ? (
        <>
          <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
          <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
          <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
          <line x1="1" y1="1" x2="23" y2="23" />
        </>
      ) : (
        <>
          <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8Z" />
          <circle cx="12" cy="12" r="3" strokeDasharray={state === true ? undefined : "2.4 2.2"} />
        </>
      )}
    </svg>
  );
}

function ProviderDetail({ provider, quota, onDeleted }: {
  provider: CloudProvider;
  quota: QuotaView | undefined;
  onDeleted: () => void;
}) {
  const qc = useQueryClient();
  // S7i-3：草稿期锚定（挂载即捕获，key={name} 切换重挂重锚）。
  // S7j-2：fp 即凭据代际（网关轮转 = 配置写 → fp 变更，以 fp 代代际）——
  // 冲突/成功后显式重锚（重试以新代际），编辑不因重锚丢弃。
  const [draftFp, setDraftFp] = useState(provider.config_fingerprint ?? "");
  // S7j-4：最新确认态指纹（查询数据）——enable 开关等立即动作独立于草稿。
  const latestFp = provider.config_fingerprint ?? draftFp;
  const serverEnabled = provider.enabled !== false;
  const [draft, setDraft] = useState({
    enabled: serverEnabled,
    openaiBase: provider.openai_base ?? "",
    anthropicBase: provider.anthropic_base ?? "",
    // Q03 T4b（#21 契约①）：anthropic 面鉴权 scheme（网关投影归一显式）
    anthropicAuth: provider.anthropic_auth ?? "x-api-key",
    apiKey: "",
  });
  const [probe, setProbe] = useState<{ text: string; fp: string } | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  // W3（FR-23）：保存守卫（锁+待核验）+ 冲突态（409 清 apiKey）+ 脏注册
  const guard = useSaveGuard();
  const [conflict, setConflict] = useState<{ currentFp: string | null } | null>(null);
  const [showConflictDiff, setShowConflictDiff] = useState(false);

  const [modelInput, setModelInput] = useState("");
  const [discoverState, setDiscoverState] = useState<{ busy: boolean; msg: string | null }>(
    { busy: false, msg: null });
  const [tagBusy, setTagBusy] = useState<string | null>(null);
  const name = provider.name;
  const verifyCtxRef = useRef<{ fp: string; changes: Record<string, unknown> } | null>(null);
  const cloudVerifyNote = (o: VerifyOutcome): string =>
    o === "applied" ? "核对：已应用（指纹已推进，字段与本次保存一致）。"
    : o === "unchanged" ? "核对：未变化（指纹未推进——本次写入未生效，可重新保存）。"
    : o === "other_changes" ? "核对：其他更改（指纹已推进但字段与本次草稿不一致——请载入最新后编辑）。"
    : "核对：无法确认——保持待核验，保存已禁用；可用「重新核对」（只读）。";
  // W3（§4）：脏表单注册——draft 任一字段偏离 provider 投影即脏
  // A1（实现评审）：按六区 route 名 "cloud" 聚合上报，实例键=provider 名
  //（多 ProviderDetail 各持键，卸载 cleanup 只摘己键不互抹）。
  useEffect(() => {
    const d = draft.openaiBase !== (provider.openai_base ?? "")
      || draft.anthropicBase !== (provider.anthropic_base ?? "")
      || draft.anthropicAuth !== (provider.anthropic_auth ?? "x-api-key")
      || draft.apiKey.trim() !== "";
    setRouteDirty("cloud", name, d);
    return () => setRouteDirty("cloud", name, false);
  }, [draft, provider.openai_base, provider.anthropic_base, provider.anthropic_auth, name]);

  // T0-2（0.1.44 工单 39cc）：刷新远端目录 = 真实发现（POST /admin/cloud/
  // discover）——此前误接 invalidateQueries（零远端请求，列表也不含候选），
  // 回归修复：loading 态 + 结果/报错提示，完成后刷新 providers。
  const doDiscover = async () => {
    setDiscoverState({ busy: true, msg: null });
    try {
      const r = await cloudDiscover(name);
      await refresh();
      const n = r.models?.length ?? r.cloud_models ?? 0;
      setDiscoverState({
        busy: false,
        msg: (r as { status?: string }).status === "ok"
          ? `已发现 ${n} 个远端模型`
          : `发现异常（${(r as { status?: string }).status ?? "?"}）：${r.error ?? ""}`,
      });
    } catch (e) {
      setDiscoverState({ busy: false, msg: `发现失败：${apiErrorMessage(e)}` });
    }
  };

  // T0-3（0.1.44 工单 39cc）：VL（supports_vision）三态打标——未声明→true→
  // false→清除(null)；写口 = provider-models tag（model_specs 声明面）。
  // 与 T4 disabled_models 兼容：打标不改勾选语义（spec 卡勾选读
  // disabled_models，声明保留、地板退出独立可控）。
  const tagVision = async (model: string) => {
    const cur = (provider.model_specs ?? []).find(
      (sp) => sp && sp.id === model)?.supports_vision;
    const next = cur === true ? false : cur === false ? null : true;
    setTagBusy(model);
    try {
      await postProviderModels(name, "tag", model, { supports_vision: next });
      await refresh();
    } finally {
      setTagBusy(null);
    }
  };
  // T0-2（0.1.44 工单 39cc）：模型集 = enabled ∪ specs ∪ candidates
  // （unionCloudModelIds 保序去重；远端发现候选未勾选也渲染为可勾选卡）。
  const models = useMemo(() => {
    const ids = unionCloudModelIds(provider, []);
    for (const c of provider.candidates ?? []) {
      if (c && !ids.includes(c)) ids.push(c);
    }
    return ids;
  }, [provider]);
  const specBacked = useMemo(() => new Set((provider.model_specs ?? [])
    .map((sp) => typeof sp === "string" ? sp : sp.id)), [provider]);
  // 勾选态单写判定（渲染行 checked 与过滤条计数同源——0.1.44 契约：spec 键=
  // 声明并集减 disabled_models；user-added/candidate=enabled_models）。
  const isEnabledModel = (m: string) => specBacked.has(m)
    ? !(provider.disabled_models ?? []).includes(m)
    : (provider.enabled_models ?? []).includes(m);

  const refresh = () => void qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });

  const update = async (changes: Record<string, unknown>,
                        opts?: { cas?: "draft" | "latest"; revertEnabled?: boolean;
                                 lockKey?: string }) => {
    // S7j-4：cas="latest"（立即动作，如 enable 开关）用最新确认态指纹；
    // 缺省 cas="draft"（保存按钮）用草稿期锚定指纹（S7i-3）。
    const fp = opts?.cas === "latest" ? latestFp : draftFp;
    // W3（P3）：同步注册表锁（锁键表：cloud-save / cloud-toggle 分键——
    // 同 tick 双击/双操作恰一次写）；disabled 只作视觉不作守门。
    const lockKey = opts?.lockKey ?? `cloud-save:${name}`;
    if (!guard.acquire(lockKey)) return;   // A2 修订：acquire 后全部路径经单一 finally
    try {
      setPending(true);
      // W3（P4）：预期字段快照（读回比对：fingerprint + 目标 dirty 字段值）
      verifyCtxRef.current = { fp, changes };
      let v: Awaited<ReturnType<typeof postProviderUpdate>>;
      try {
        // A4：显式写超时——超时/网络类/5xx 同入待核验四分类
        v = await withWriteTimeout(postProviderUpdate(name, fp, changes), WRITE_CONFIG.timeoutMs);
      } finally {
        setPending(false);
      }
      await updateApply(v, opts);
    } finally {
      guard.release(lockKey);
    }
  };

  /** A5 修订：结果分派（冲突**不**自动 reanchor——重锚移入用户按钮回调）。 */
  const updateApply = async (
    v: Awaited<ReturnType<typeof postProviderUpdate>>,
    opts?: { cas?: "draft" | "latest"; revertEnabled?: boolean },
  ): Promise<void> => {
    if (v.kind === "error" && (v.status === null || v.status === undefined || v.status >= 500)) {
      // W3（P4）：网络类（status=null，请求未抵网关）或 5xx（已抵可能已写入）
      // → 待核验四分类读回（只读，禁止自动重发）
      const outcome = await guard.verifyWrite(`cloud-save:${name}`, "保存", readbackVerify);
      setNote(`失败：${v.message}——${cloudVerifyNote(outcome)}`);
      return;
    }
    if (v.kind === "ok") {
      // S7i-1：仅服务端确认成功 → 已保存 + 清 key 输入
      setNote("已保存。");
      setDraft((d) => ({ ...d, apiKey: "" }));
      setConflict(null);
      setShowConflictDiff(false);
      guard.clearVerify(`cloud-save:${name}`);
      // S7j-2：成功 = 配置写 = 代际推进 → 草稿基重锚到新代际（编辑保留；
      // await 重取完成后再读缓存，避免重锚到旧代际）
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
      reanchor();
    } else if (v.kind === "conflict") {
      // S7i-3/S7j-2 + W3（P2/A5）：409 冲突——**清空秘密输入**（改现行保留 key
      // 行为），保留非秘密编辑；**不自动 reanchor**（重锚移入「已重锚」按钮）；
      // 冲突未处置期间保存禁用（disabled 绑 conflict）。
      setDraft((d) => ({ ...d, apiKey: "" }));
      setConflict({ currentFp: null });
      setNote("配置冲突：他端已更新——秘密输入已清空，非秘密编辑已保留；请选择处置动作。");
      if (opts?.revertEnabled) setDraft((d) => ({ ...d, enabled: serverEnabled }));
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
    } else {
      // S7i-1：探测族/托管 key 错误如实浮出，key 输入保留
      setNote(`失败：${v.message}`);
      if (opts?.revertEnabled) setDraft((d) => ({ ...d, enabled: serverEnabled }));
    }
  };

  // W3（P4）：Cloud 读回四分类——fingerprint 未推进=未变化；推进后按
  // 目标 dirty 字段值比对=已应用/其他更改；读回失败由 verifyWrite 归无法确认。
  const readbackVerify = async (): Promise<VerifyOutcome> => {
    const ctx = verifyCtxRef.current;
    if (!ctx) return "unconfirmed";
    const ps = await fetchCloudProviders();
    const cur = (ps.providers ?? []).find((x) => x.name === name);
    if (!cur) return "other_changes";
    if ((cur.config_fingerprint ?? "") === ctx.fp) return "unchanged";
    const fieldOf = (p: typeof cur, k: string): unknown =>
      k === "openai_base" ? (p.openai_base ?? null)
      : k === "anthropic_base" ? (p.anthropic_base ?? null)
      : k === "anthropic_auth" ? (p.anthropic_auth ?? "x-api-key")
      : undefined;
    for (const [k, want] of Object.entries(ctx.changes)) {
      const got = fieldOf(cur, k);
      if (got === undefined) continue;   // 非投影字段（api_key 等）不比对
      if (got !== want) return "other_changes";
    }
    return "applied";
  };

  /** S7j-2：从已重取的查询缓存读最新确认指纹并显式重锚草稿基。 */
  const reanchor = () => {
    const fresh = qc.getQueryData<{ providers?: CloudProvider[] }>(["af-cloud-providers"]);
    const freshFp = fresh?.providers?.find((p) => p.name === name)?.config_fingerprint;
    if (freshFp) setDraftFp(freshFp);
  };

  const toggleModel = async (model: string, enable: boolean) => {
    if (!guard.acquire(`cloud-models:${name}`)) return;   // W3（P3）锁键表
    try {
      await postProviderModels(name, enable ? "enable" : "disable", model);
      await refresh();
    } finally {
      guard.release(`cloud-models:${name}`);
    }
  };

  const addModel = async () => {
    const m = modelInput.trim();
    if (!m) return;
    if (!guard.acquire(`cloud-models:${name}`)) return;
    try {
      await postProviderModels(name, "add", m);
      setModelInput("");
      await refresh();
    } finally {
      guard.release(`cloud-models:${name}`);
    }
  };

  const doProbe = async () => {
    // W3（P6+评审①）：探测与保存 provider 级互斥——双键持有（探测持
    // cloud-probe + cloud-save 两键；保存只持 cloud-save）→ 双向互斥。
    if (!guard.acquire(`cloud-probe:${name}`)) return;
    if (!guard.acquire(`cloud-save:${name}`)) { guard.release(`cloud-probe:${name}`); return; }
    try {
      // S7i-4：结果绑定探测时的 fingerprint
      setProbe({ text: "探测中…", fp: draftFp });
      const res = await providerTest(name);
      const s = summarizeProviderTest(res);
      setProbe({ text: s.pass ? (s.msg || "连通正常") : (s.msg || "探测失败"), fp: draftFp });
    } finally {
      guard.release(`cloud-save:${name}`);
      guard.release(`cloud-probe:${name}`);
    }
  };

  // v0.1.40（用户工作单）：删除服务商——两击式二次确认；成功后清选中
  //（onDeleted），失败如实浮出。
  const [deleteArmed, setDeleteArmed] = useState(false);
  const doDelete = async () => {
    try {
      await deleteCloudProvider(name);
      setDeleteArmed(false);
      onDeleted();
    } catch (e) {
      setNote(`删除失败：${apiErrorMessage(e)}`);
      setDeleteArmed(false);
    }
  };

  // v0.1.40（用户工作单）：别名行内编辑——POST /admin/cloud/provider-alias
  //（expected_config_fingerprint=最新确认态）；409 config_conflict → 刷新
  // 快照提示复核（与 S7i-3 保存冲突同语义）。
  const [aliasEdit, setAliasEdit] = useState<{ model: string; value: string } | null>(null);
  // 0.1.49 前收口（工作单 39cc）：模型区状态过滤——全部/已启用/未启用（纯视图态，
  // 不触服务端；计数与筛选同源 isEnabledModel，绝不假报）。
  const [modelFilter, setModelFilter] = useState<"all" | "enabled" | "disabled">("all");
  const saveAlias = async (modelId: string, alias: string) => {
    if (!guard.acquire(`cloud-alias:${name}`)) return;   // W3（P3）锁键表
    try {
      const v = await postProviderAlias(name, modelId, alias, latestFp);
      if (v.kind === "conflict") {
        setNote("配置冲突：他端已更新——别名未保存，请核对合并后重试。");
        await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
        reanchor();
        return;
      }
      setAliasEdit(null);
      await refresh();
    } catch (e) {
      setNote(`别名保存失败：${apiErrorMessage(e)}`);
    } finally {
      guard.release(`cloud-alias:${name}`);
    }
  };

  const probeQuota = quota?.providers?.[name]?.probe;
  // S7i-4：渲染前比对——fingerprint 不匹配即丢弃旧结果
  const probeVisible = probe !== null && probe.fp === (provider.config_fingerprint ?? draftFp);

  return (
    <div className="af-card" data-testid={`cloud-detail-${name}`}>
      <div className="af-detail-head">
        <label className="af-switch" aria-label={`启用 ${name}`}>
          <input type="checkbox" data-testid={`cloud-enabled-${name}`}
            checked={draft.enabled}
            disabled={pending}
            onChange={(e) => {
              const next = e.target.checked;
              setDraft((d) => ({ ...d, enabled: next }));
              // S7j-4：立即动作走最新确认态（独立于草稿 fp）；不夹带草稿的
              // 端点/凭据编辑（提交体只含 enabled）；pending 禁用防并发。
              void update({ enabled: next }, { cas: "latest", revertEnabled: true, lockKey: `cloud-toggle:${name}` });
            }} />
          <span className="af-switch__track"><span className="af-switch__thumb" /></span>
        </label>
        <strong className="af-detail-head__name">{provider.display_name || name}</strong>
        <span className="af-detail-head__spacer" />
        <button type="button" className="af-btn" data-testid={`cloud-probe-${name}`} onClick={() => void doProbe()}>探测连通性</button>
        <button type="button"
          className={"af-btn " + (deleteArmed ? "af-btn--danger" : "af-btn--ghost")}
          data-testid={`cloud-delete-${name}`}
          onClick={() => {
            // 两击式二次确认（与 OAuth 解绑同款）
            if (!deleteArmed) { setDeleteArmed(true); return; }
            void doDelete();
          }}>{deleteArmed ? "确认删除？（不可恢复）" : "删除接入源"}</button>
        {probeVisible && (
          <span className="af-sb__hint" data-testid={`cloud-probe-result-${name}`}>{probe.text}</span>
        )}
      </div>
      <div className="af-product__form">
        <div className="af-form-grid2">
        <label>OpenAI Base URL
          <input className="af-input" data-testid={`cloud-openai-base-${name}`} value={draft.openaiBase}
            onChange={(e) => setDraft((d) => ({ ...d, openaiBase: e.target.value }))} />
        </label>
        <label>Anthropic Base URL
          <input className="af-input" data-testid={`cloud-anthropic-base-${name}`} value={draft.anthropicBase}
            onChange={(e) => setDraft((d) => ({ ...d, anthropicBase: e.target.value }))} />
        </label>
        {/* Q03 T4b（#21 契约①）：anthropic 面鉴权 scheme——仅认 Bearer 的
            MaaS 网关（真实故障 #21）经此置 bearer；缺省 x-api-key=现行为 */}
        <label>Anthropic 鉴权头
          <select className="af-input" data-testid={`cloud-anthropic-auth-${name}`}
            value={draft.anthropicAuth}
            onChange={(e) => setDraft((d) => ({ ...d, anthropicAuth: e.target.value }))}>
            <option value="x-api-key">x-api-key（缺省）</option>
            <option value="bearer">Authorization: Bearer</option>
          </select>
        </label>
        <label>API Key（write-only：留空保持现值，GET 永不回显）
          <input className="af-input" type="password" data-testid={`cloud-api-key-${name}`} value={draft.apiKey}
            placeholder={provider.key_env_set ? "已由 env 配置" : "sk-…"}
            onChange={(e) => setDraft((d) => ({ ...d, apiKey: e.target.value }))} />
        </label>
        </div>
        <p className="af-sb__hint af-product__muted" data-testid={`cloud-confirm-row-${name}`}>
          将写入接入源 {name}（凭据 write-only 掩码不回显；仅 dirty 字段入提交体，D1：换目标重出本行）。
        </p>
        <div className="af-conn__row">
          <button type="button" className="af-btn af-btn--primary" data-testid={`cloud-save-${name}`}
            disabled={conflict != null || guard.isLocked(`cloud-save:${name}`)
              || guard.verifyOf(`cloud-save:${name}`)?.outcome === "unconfirmed"}
            onClick={() => void update({
              // S7i-3：仅 dirty 字段入提交体
              ...(draft.openaiBase !== (provider.openai_base ?? "")
                ? { openai_base: draft.openaiBase || null } : {}),
              // S7j-1：显式清除（置空）≠ 未触碰——提交体带显式 null（网关侧
              // 契约：收 null 即摘除端点，最终端点集在探测/使用前重算，
              // 被移除端点零请求零凭据替换）
              ...(draft.anthropicBase !== (provider.anthropic_base ?? "")
                ? { anthropic_base: draft.anthropicBase || null } : {}),
              // Q03 T4b：scheme dirty-only（缺省=投影归一值——未触碰不携带）
              ...(draft.anthropicAuth !== (provider.anthropic_auth ?? "x-api-key")
                ? { anthropic_auth: draft.anthropicAuth } : {}),
              ...(draft.apiKey.trim()
                // S7i-1：非空替换键 → key_action:"replace"
                ? { api_key: draft.apiKey.trim(), key_action: "replace" } : {}),
              // 块13 #1（评审定见：单写口保留回滚语义）：enabled 不入保存体
              // ——开关（cas=latest 立即路径）是 enabled 唯一写口；草稿镜像
              // 不得骑重锚 fp 覆盖服务端 enabled 态（O5 已知限制①双写口收敛）。
              // 开关失败回滚（revertEnabled）=回滚语义保留。
            })}>
            保存接入配置
          </button>
          <span className="af-sb__hint af-product__muted" data-testid={`cloud-save-note-${name}`}>{note ?? ""}</span>
        </div>
        {guard.verifyOf(`cloud-save:${name}`) && (
          <div className="af-conn__row" data-testid={`cloud-verify-banner-${name}`}>
            <span className={`af-sb__hint ${guard.verifyOf(`cloud-save:${name}`)!.outcome === "unconfirmed" ? "af-product__warn" : "af-product__muted"}`}>
              {guard.verifyOf(`cloud-save:${name}`)!.detail}：{cloudVerifyNote(guard.verifyOf(`cloud-save:${name}`)!.outcome)}
            </span>
            {guard.verifyOf(`cloud-save:${name}`)!.outcome === "unconfirmed" && (
              <button type="button" className="af-btn" data-testid={`cloud-reverify-${name}`}
                onClick={() => void guard.verifyWrite(`cloud-save:${name}`, "重新核对", readbackVerify)}>重新核对</button>
            )}
          </div>
        )}
        {conflict && (
          <div className="af-product__form" data-testid={`cloud-conflict-panel-${name}`}>
            <p className="af-product__warn">冲突处置（三选一，均不自动重发写请求——重提请手动点保存）：</p>
            <div className="af-conn__row">
              <button type="button" className="af-btn" data-testid={`cloud-conflict-reanchor-${name}`}
                onClick={() => void (async () => {
                  // A5：重锚动作在用户点击时执行（刷新缓存→重锚新指纹）
                  await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
                  reanchor();
                  setConflict(null);
                  setShowConflictDiff(false);
                  setNote("已重锚到最新指纹——请核对编辑后重新保存。");
                })()}>
                已重锚，保留编辑</button>
              <button type="button" className="af-btn" data-testid={`cloud-conflict-discard-${name}`}
                onClick={() => { setDraft({ openaiBase: provider.openai_base ?? "", anthropicBase: provider.anthropic_base ?? "",
                  anthropicAuth: provider.anthropic_auth ?? "x-api-key", apiKey: "", enabled: provider.enabled === true }); setConflict(null); setShowConflictDiff(false); setNote("已放弃编辑，载入最新。"); }}>
                放弃编辑，载入最新</button>
              <button type="button" className="af-btn" data-testid={`cloud-conflict-diff-${name}`}
                aria-expanded={showConflictDiff}
                onClick={() => setShowConflictDiff((v) => !v)}>对比差异</button>
            </div>
            {showConflictDiff && (
              <div className="af-fold__body" data-testid={`cloud-conflict-diff-${name}`}>
                <CloudConflictDiff draft={draft} provider={provider} />
              </div>
            )}
          </div>
        )}
        {probeQuota != null && (
          <div className="af-product__form" data-testid={`cloud-probe-quota-${name}`}>
            <strong className="af-sb__hint">余量探针（结构化）</strong>
            {typeof probeQuota === "object" && probeQuota !== null
              ? Object.entries(probeQuota as Record<string, unknown>).map(([k, v]) => (
                <div key={k} className="af-conn__row">
                  <span className="af-sb__hint af-product__muted">{k}</span>
                  <span className="af-num">{typeof v === "object" ? JSON.stringify(v) : String(v)}</span>
                </div>))
              : <span className="af-sb__hint af-product__muted">{String(probeQuota)}</span>}
          </div>
        )}
      </div>
      {/* 0.1.49 前收口（工作单 39cc）：模型区从 quota 卡复用改精密行列表——
          左（勾选+等宽名+徽章）/ 右（能力胶囊+别名，flex-shrink:0 不折行）grid
          两区对齐，名长差异零换行错位；.af-quota__* 归还用量观测独用。
          既有 testid 全保留；label 边界维持 T0-1 契约（只包勾选+名）。 */}
      <h4 className="af-md__title">可路由模型（勾选=地板可达；声明面停用保留声明）</h4>
      <div className="af-model-filter">
        <span className="af-sb__hint" data-testid={`cloud-model-count-${name}`}>
          可路由模型（已启用 {models.filter(isEnabledModel).length} / 共 {models.length}）
        </span>
        <span className="af-model-filter__pills" role="group" aria-label="模型启用态过滤">
          {([["all", "全部"], ["enabled", "已启用"], ["disabled", "未启用"]] as const).map(([k, label]) => (
            <button key={k} type="button"
              className={"af-pill" + (modelFilter === k ? " is-active" : "")}
              data-testid={`cloud-model-filter-${name}-${k}`}
              aria-pressed={modelFilter === k}
              onClick={() => setModelFilter(k)}>{label}</button>
          ))}
        </span>
      </div>
      <div className="af-model-list" data-testid={`cloud-models-${name}`}>
        {models.filter((m) => modelFilter === "all"
          || (modelFilter === "enabled" ? isEnabledModel(m) : !isEnabledModel(m))).map((m) => {
          const alias = aliasOf(provider, m);
          const aliasCell = aliasEdit?.model === m ? (
            <span className="af-conn__row">
              <input className="af-input" style={{ width: 140 }}
                data-testid={`cloud-alias-input-${name}-${m}`}
                value={aliasEdit.value}
                placeholder="短别名（空=清除）"
                onChange={(e) => setAliasEdit({ model: m, value: e.target.value })} />
              <button type="button" className="af-btn"
                data-testid={`cloud-alias-save-${name}-${m}`}
                onClick={() => void saveAlias(m, aliasEdit.value)}>存</button>
              <button type="button" className="af-btn"
                onClick={() => setAliasEdit(null)}>取消</button>
            </span>
          ) : (
            <button type="button" className="af-btn af-btn--ghost"
              data-testid={`cloud-alias-edit-${name}-${m}`}
              onClick={() => setAliasEdit({ model: m, value: alias ?? "" })}>设置别名</button>
          );
          const isSpec = specBacked.has(m);
          // Q09 #3（0.1.44）+ T0-1（工单 39cc）：勾选=地板可达——spec 键恒在
          // 声明并集（停用走 disabled_models，声明保留）；user-added/candidate
          // 面 = enabled_models。label 只包 checkbox+模型名（别名/能力控件在
          // 右侧 actions 区——杜绝点别名/能力控件触发 checkbox 的回归）。
          const checked = isEnabledModel(m);
          const vl = (provider.model_specs ?? []).find(
            (sp) => sp && sp.id === m)?.supports_vision;
          return (
            <div key={m} className="af-model-row">
              <span className="af-model-row__name">
                <label className="af-model-row__check">
                  <input type="checkbox" data-testid={`cloud-model-check-${name}-${m}`}
                    checked={checked} onChange={(e) => void toggleModel(m, e.target.checked)} />
                  <span className="af-model-row__id" title={m}>{m}</span>
                </label>
                {isSpec && <Badge tone="info">声明面</Badge>}
                {alias && <Badge tone="neutral">别名 {alias}</Badge>}
              </span>
              <span className="af-model-row__actions">
                <button type="button"
                  className={"af-vlpill "
                    + (vl === true ? "af-vlpill--yes" : vl === false ? "af-vlpill--no" : "af-vlpill--unset")}
                  data-testid={`cloud-model-vl-${name}-${m}`} disabled={tagBusy === m}
                  title="视觉能力三态：未声明→true→false→清除"
                  onClick={() => void tagVision(m)}>
                  <VlGlyph state={vl} />
                  <span>{vl === true ? "VL 已支持" : vl === false ? "纯文本" : "VL 未标"}</span>
                </button>
                {aliasCell}
              </span>
            </div>
          );
        })}
      </div>
      <div className="af-conn__row">
        <input className="af-input" style={{ width: 220 }} placeholder="手动输入模型 id…"
          data-testid={`cloud-model-add-input-${name}`} value={modelInput}
          onChange={(e) => setModelInput(e.target.value)} />
        <button type="button" className="af-btn" data-testid={`cloud-model-add-${name}`}
          onClick={() => void addModel()}>添加</button>
        <button type="button" className="af-btn" data-testid={`cloud-model-discover-${name}`}
          disabled={discoverState.busy}
          onClick={() => void doDiscover()}>
          {discoverState.busy ? "发现中…" : "刷新远端目录"}</button>
        {discoverState.msg != null && (
          <span className="af-sb__hint af-product__muted"
            data-testid={`cloud-discover-note-${name}`}>{discoverState.msg}</span>
        )}
      </div>
    </div>
  );
}

/** OAuth 凭据形态：掩码账号 + 配额摘要 + device flow 绑定。
 * Q38/v0.1.40（用户工作单 P0）：Device Flow 轮询闭环——POST login 取得
 * flow_id 后按 max(interval_s,2)s 定时轮询 GET /admin/oauth/login/<flow_id>，
 * 状态机 pending（续轮询）→ done（停+刷新三查询）/ expired 或倒计时归零
 * （停，可重新生成）/ gone（404 流失效终止）/ 连续 3 次 502（error=暂停
 * 给重试）；卸载清理定时器（代际序号防串——重生成/重试旧回包一律丢弃）。 */
type FlowPhase = "idle" | "authorizing" | "polling" | "done" | "expired" | "gone" | "error";

const PHASE_TEXT: Record<FlowPhase, string> = {
  idle: "",
  authorizing: "发起授权中…",
  polling: "等待浏览器确认——轮询中…",
  done: "授权完成——账号已入档。",
  expired: "授权已过期——点上方按钮重新生成。",
  gone: "授权流已失效（404）——请重新生成。",
  error: "轮询已暂停——点上方按钮重试。",
};

function OAuthDetail({ provider, accounts, quota }: {
  provider: string;
  accounts: OAuthAccount[];
  quota: QuotaView | undefined;
}) {
  const qc = useQueryClient();
  const [flow, setFlow] = useState<{ flow_id: string; user_code?: string; verification_uri?: string; expires_at?: number } | null>(null);
  const [phase, setPhase] = useState<FlowPhase>("idle");
  const [note, setNote] = useState<string | null>(null);
  const timerRef = useRef<number | null>(null);
  const seqRef = useRef(0);     // 轮询代际：重生成/重试/卸载后旧回包与旧定时器一律失效
  const failRef = useRef(0);    // 连续 502 计数（成功 pending 归零）
  const intervalRef = useRef(2000);

  const clearTimer = () => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  };

  // 卸载清理：代际失效 + 定时器清除（用户工作单 P0 硬性要求）
  useEffect(() => () => {
    seqRef.current += 1;
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
  }, []);

  const finish = (next: FlowPhase, msg?: string) => {
    seqRef.current += 1;
    clearTimer();
    setPhase(next);
    if (msg) setNote(msg);
  };

  const schedule = (flowId: string, seq: number) => {
    timerRef.current = window.setTimeout(
      () => void pollOnce(flowId, seq), intervalRef.current);
  };

  const pollOnce = async (flowId: string, seq: number) => {
    if (seq !== seqRef.current) return;
    if (flow && flow.expires_at && Date.now() / 1000 > flow.expires_at) {
      finish("expired", "授权已过期（倒计时归零）——请重新生成。");
      return;
    }
    try {
      const { data } = await apiGet<{ status?: string }>(
        `/admin/oauth/login/${flowId}`);
      if (seq !== seqRef.current) return;
      if (data.status === "done") {
        finish("done", "授权完成——账号已入档。");
        await qc.invalidateQueries({ queryKey: ["af-oauth-accounts"] });
        await qc.invalidateQueries({ queryKey: ["af-quota"] });
        await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
        return;
      }
      if (data.status === "expired") {
        finish("expired", "授权已过期——请重新生成。");
        return;
      }
      failRef.current = 0;  // pending/在途：连击计数归零
      schedule(flowId, seq);
    } catch (e) {
      if (seq !== seqRef.current) return;
      const msg = apiErrorMessage(e);
      if (msg.includes("API 404")) {
        finish("gone");   // 终态：授权流已被网关回收——非「暂停」
        return;
      }
      if (msg.includes("API 502")) {
        failRef.current += 1;
        if (failRef.current >= 3) {
          finish("error", "网关连续 3 次未应答（502）——轮询已暂停，请稍后重试。");
          return;
        }
      }
      schedule(flowId, seq);  // 瞬时故障：按间隔重试
    }
  };

  const bind = async () => {
    clearTimer();
    seqRef.current += 1;
    const seq = seqRef.current;
    failRef.current = 0;
    setPhase("authorizing");
    setNote(null);
    try {
      const { data } = await apiGet<{ flow_id: string; user_code?: string; verification_uri?: string; interval_s?: number; expires_at?: number }, { provider: string }>(
        "/admin/oauth/login", { method: "POST", json: { provider } });
      setFlow(data);
      intervalRef.current = Math.max(data.interval_s ?? 5, 2) * 1000;
      setPhase("polling");
      schedule(data.flow_id, seq);
    } catch (e) {
      setPhase("error");
      setNote(`发起授权失败：${apiErrorMessage(e)}`);
    }
  };

  const entry = quota?.providers?.[provider];

  // v0.1.40（用户工作单）：配额手动刷新——POST /admin/quota/refresh 后失效
  // af-quota 缓存重取（视图 60s TTL 的即时不等）。
  const [quotaRefreshing, setQuotaRefreshing] = useState(false);
  const refreshQuota = async () => {
    setQuotaRefreshing(true);
    try {
      await apiGet("/admin/quota/refresh", { method: "POST" });
      await qc.invalidateQueries({ queryKey: ["af-quota"] });
    } catch (e) {
      setNote(`配额刷新失败：${apiErrorMessage(e)}`);
    } finally {
      setQuotaRefreshing(false);
    }
  };

  const unbind = async (accountId: string) => {
    try {
      await apiGet(`/admin/oauth/${accountId}`, { method: "DELETE" });
      setNote(`账号 ${accountId} 已解绑。`);
      await qc.invalidateQueries({ queryKey: ["af-oauth-accounts"] });
      await qc.invalidateQueries({ queryKey: ["af-quota"] });
    } catch (e) {
      setNote(`解绑失败：${apiErrorMessage(e)}`);
    }
  };

  return (
    <div data-testid={`cloud-oauth-detail-${provider}`}>
      <p className="af-sb__hint af-product__muted">
        账号池掩码清单（绝不含 token 明文）；转发经选号器注入，双凭据与静态 key 并存。
      </p>
      <table className="af-table">
        <thead><tr><th>账号</th><th>状态</th><th>过期时刻</th><th>可刷新</th><th>操作</th></tr></thead>
        <tbody>
          {accounts.map((a) => (
            <tr key={a.account_id}>
              <td>{a.account_id}</td>
              <td>{a.expired ? <Badge tone="crit">expired</Badge> : <Badge tone="ok">有效</Badge>}</td>
              <td className="af-num">{fmtExpires(a.expires_at)}</td>
              <td>{a.has_refresh ? "是" : "否"}</td>
              <td>
                <button type="button" className="af-btn"
                  data-testid={`cloud-oauth-unbind-${provider}-${a.account_id}`}
                  onClick={(e) => {
                    // 二次确认（两击式：首击武装，再击执行）
                    const btn = e.currentTarget;
                    if (btn.dataset.armed !== "1") {
                      btn.dataset.armed = "1";
                      btn.textContent = "确认解绑？";
                      return;
                    }
                    btn.dataset.armed = "0";
                    btn.textContent = "解绑";
                    void unbind(a.account_id);
                  }}>解绑</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {/* v0.1.40（用户工作单）：配额摘要结构化——每账号一行，窗口百分比
          渲染为配额条，替代原 JSON.stringify 整行 dump。 */}
      <div className="af-conn__row" style={{ justifyContent: "space-between" }}>
        <span className="af-sb__hint af-product__muted">配额摘要（结构化）</span>
        <button type="button" className="af-btn" data-testid={`cloud-oauth-quota-refresh-${provider}`}
          disabled={quotaRefreshing} onClick={() => void refreshQuota()}>
          {quotaRefreshing ? "刷新中…" : "刷新配额"}
        </button>
      </div>
      <div data-testid={`cloud-oauth-quota-${provider}`} className="af-product__form">
        {entry?.accounts?.length
          ? entry.accounts.map((a) => (
            <div key={a.account_id ?? "?"}
              data-testid={`cloud-oauth-quota-acct-${provider}-${a.account_id}`}>
              <span className="af-md__title">{a.account_id ?? "—"}
                {a.expired && <Badge tone="crit">expired</Badge>}
              </span>
              {Object.entries(a.window ?? {}).map(([k, v]) => {
                const pct = k.endsWith("_percent") && typeof v === "number" ? v : null;
                return (
                  <div key={k} className="af-conn__row">
                    <span className="af-sb__hint af-product__muted">{k}</span>
                    {pct !== null && (
                      <span aria-hidden style={{
                        display: "inline-block", width: 120, height: 8,
                        background: "#e7e5e4", borderRadius: 4, overflow: "hidden",
                      }}>
                        <span style={{
                          display: "block", height: "100%",
                          width: `${Math.max(0, Math.min(100, pct))}%`,
                          background: pct >= 90 ? "#dc2626" : pct >= 70 ? "#d97706" : "#16a34a",
                        }} />
                      </span>
                    )}
                    <span className="af-num">{pct !== null ? `${pct}%` : typeof v === "object" ? JSON.stringify(v) : String(v)}</span>
                  </div>
                );
              })}
              {!Object.keys(a.window ?? {}).length && (
                <span className="af-sb__hint af-product__muted">窗口数据缺省</span>
              )}
            </div>
          ))
          : <span className="af-sb__hint af-product__muted">暂无余量数据（视图 60s TTL）</span>}
      </div>
      <button type="button" className="af-btn af-btn--primary" data-testid={`cloud-oauth-bind-${provider}`}
        onClick={() => void bind()}>+ 绑定新账号（device flow）</button>
      {flow && (
        <div className="af-product__output" data-testid="cloud-oauth-flow">
          user_code: {flow.user_code ?? "—"}
          {"\n"}确认地址: {flow.verification_uri ?? "—"}
          {"\n"}过期时刻: {fmtExpires(flow.expires_at)}
          {"\n"}状态: <span data-testid="cloud-oauth-flow-status">{PHASE_TEXT[phase]}</span>
          {"\n"}（前端按 interval 轮询授权态；完成后自动刷新账号/配额/厂商）
        </div>
      )}
      {note && <p className="af-product__warn af-sb__hint">{note}</p>}
    </div>
  );
}

/** 本工作台内的小型 apiFetch（避免与测试无关的类型依赖扩散）。 */
async function apiGet<T, B = never>(path: string, init?: { method?: string; json?: B }): Promise<{ data: T }> {
  const res = await fetch(path, {
    method: init?.method ?? "GET",
    headers: init?.json !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: init?.json !== undefined ? JSON.stringify(init.json) : undefined,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${text.slice(0, 200) || res.statusText}`);
  }
  return { data: (await res.json()) as T };
}

/** W3（P2）：Cloud 冲突差异——投影字段名级呈现；凭据/键不出现（不打印值）。 */
function CloudConflictDiff({ draft, provider }: {
  draft: { openaiBase: string; anthropicBase: string; anthropicAuth: string; apiKey: string; enabled: boolean };
  provider: { openai_base?: string | null; anthropic_base?: string | null; anthropic_auth?: string | null };
}) {
  const rows: string[] = [];
  const curOpenai = provider.openai_base ?? "";
  if (curOpenai !== draft.openaiBase) rows.push(`OpenAI Base URL：远端 ${curOpenai || "—"} / 草稿 ${draft.openaiBase || "—"}`);
  const curAnthropic = provider.anthropic_base ?? "";
  if (curAnthropic !== draft.anthropicBase) rows.push(`Anthropic Base URL：远端 ${curAnthropic || "—"} / 草稿 ${draft.anthropicBase || "—"}`);
  const curAuth = provider.anthropic_auth ?? "x-api-key";
  if (curAuth !== draft.anthropicAuth) rows.push(`Anthropic 鉴权头：远端 ${curAuth} / 草稿 ${draft.anthropicAuth}`);
  if (!rows.length) return <p className="af-product__muted">无投影字段差异（仅指纹推进）。</p>;
  return <ul>{rows.map((r) => <li key={r} className="af-sb__hint">{r}</li>)}</ul>;
}

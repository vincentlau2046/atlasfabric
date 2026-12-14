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
import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card, Drawer } from "@atlaswork/ui-kit";
import {
  addCloudProviderManual,
  addCloudProviderPreset,
  aliasOf,
  fetchCloudPresets,
  fetchCloudProviders,
  postProviderModels,
  postProviderUpdate,
  providerTest,
  summarizeProviderTest,
  unionCloudModelIds,
  type CloudProvider,
} from "../api/cloud";
import { fetchUpstreamsLayered } from "../api/af/upstreams";
import { apiErrorMessage } from "../api/client";
import "./workbenches.css";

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
    () => [...new Set(oauthAccounts.map((a) => a.provider || "(unknown)"))].sort(),
    [oauthAccounts]);

  // 选中缺省 = 第一家厂商
  const active = selected
    ?? (providers[0]?.name ? `provider:${providers[0].name}` : oauthProviders[0] ? `oauth:${oauthProviders[0]}` : null);
  const activeProviderName = active?.startsWith("provider:") ? active.slice(9) : null;
  const activeOAuthProvider = active?.startsWith("oauth:") ? active.slice(6) : null;
  const activeProvider: CloudProvider | undefined = providers.find((p) => p.name === activeProviderName);

  return (
    <div className="af-product" style={{ maxWidth: "none" }} data-testid="workbench-cloud">
      <Card
        title="云端接入"
        actions={
          <button type="button" className="af-btn af-btn--primary" data-testid="cloud-add-source"
            onClick={() => setAddOpen(true)}>
            + 添加接入源
          </button>
        }
      >
        <div className="af-md">
          <div className="af-md__list" data-testid="cloud-list">
            <p className="af-sb__hint af-product__muted">服务商</p>
            {providers.map((p) => (
              <button key={p.name} type="button"
                className={`af-md__item${active === `provider:${p.name}` ? " is-active" : ""}`}
                data-testid={`cloud-item-${p.name}`}
                onClick={(event) => {
                      setSelected(`provider:${p.name}`);
                      const detail = event.currentTarget.closest(".af-md")?.lastElementChild;
                      if (window.innerWidth <= 900) requestAnimationFrame(() => detail?.scrollIntoView?.({ block: "start" }));
                    }}>
                <span className="af-md__title">
                  {p.display_name || p.name}
                  {p.enabled === false && <Badge tone="neutral">停用</Badge>}
                </span>
                <span className="af-md__meta">{p.routable_count ?? 0} 可路由 · {p.preset_id ?? "手填"}</span>
              </button>
            ))}
            <p className="af-sb__hint af-product__muted">OAuth 账号池（掩码）</p>
            {oauthProviders.map((prov) => (
              <button key={prov} type="button"
                className={`af-md__item${active === `oauth:${prov}` ? " is-active" : ""}`}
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
            <p className="af-sb__hint af-product__muted">兼容配置</p>
            {(profilesQ.data?.rows ?? []).map((row) => (
              <div key={row.id} className="af-md__item" data-testid={`cloud-profile-${row.id}`} style={{ cursor: "default" }}>
                <span className="af-md__title">{row.id} {row.enabled ? "" : <Badge tone="neutral">停用</Badge>}</span>
                <span className="af-md__meta">{row.kind} · {(row.models ?? []).join(", ") || "—"} · {row.note}</span>
              </div>
            ))}
          </div>

          <div>
            {activeProvider && activeProviderName && (
              <ProviderDetail key={activeProviderName} provider={activeProvider} quota={quotaQ.data} />
            )}
            {activeOAuthProvider && (
              <OAuthDetail provider={activeOAuthProvider}
                accounts={oauthAccounts.filter((a) => (a.provider || "(unknown)") === activeOAuthProvider)}
                quota={quotaQ.data} />
            )}
            {!activeProvider && !activeOAuthProvider && (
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
        <h4 className="af-md__title">预设快添（每预设独立凭据输入）</h4>
        {(presetsQ.data ?? []).map((p) => (
          <div key={p.id} className="af-sb__row">
            <div>
              <div className="af-sb__name">{p.display_name || p.id}</div>
              <div className="af-sb__hint af-product__muted">{p.id} · {p.model_count ?? "—"} 模型</div>
              <input className="af-input" type="password" style={{ width: 220 }}
                data-testid={`cloud-add-preset-key-${p.id}`}
                placeholder="api_key（只经请求体透传）"
                value={presetKeys[p.id] ?? ""}
                onChange={(e) => setPresetKeys((prev) => ({ ...prev, [p.id]: e.target.value }))} />
            </div>
            <button type="button" className="af-btn af-btn--primary"
              data-testid={`cloud-add-preset-apply-${p.id}`}
              disabled={inFlight !== null}
              onClick={() => void addPreset(p.id)}>
              {inFlight === p.id ? "添加中…" : "添加"}
            </button>
          </div>
        ))}
        <h4 className="af-md__title">手填接入</h4>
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
 * S7i-5（#5，核出语义）：floor_models = enabled_models ∪ model_specs 键
 * （cloud.py 实核）——声明面模型（model_specs 键）恒可路由，disable 对其
 * 无效 → 锁定呈现「可路由（声明面）」不给无效控件；仅 user-added（非
 * spec）模型提供有效 enable/disable。 */
function ProviderDetail({ provider, quota }: {
  provider: CloudProvider;
  quota: QuotaView | undefined;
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
  const [modelInput, setModelInput] = useState("");
  const name = provider.name;
  const models = useMemo(() => unionCloudModelIds(provider, []), [provider]);
  const specBacked = useMemo(() => new Set((provider.model_specs ?? [])
    .map((sp) => typeof sp === "string" ? sp : sp.id)), [provider]);

  const refresh = () => void qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });

  const update = async (changes: Record<string, unknown>,
                        opts?: { cas?: "draft" | "latest"; revertEnabled?: boolean }) => {
    // S7j-4：cas="latest"（立即动作，如 enable 开关）用最新确认态指纹；
    // 缺省 cas="draft"（保存按钮）用草稿期锚定指纹（S7i-3）。
    const fp = opts?.cas === "latest" ? latestFp : draftFp;
    setPending(true);
    let v;
    try {
      v = await postProviderUpdate(name, fp, changes);
    } finally {
      setPending(false);
    }
    if (v.kind === "ok") {
      // S7i-1：仅服务端确认成功 → 已保存 + 清 key 输入
      setNote("已保存。");
      setDraft((d) => ({ ...d, apiKey: "" }));
      // S7j-2：成功 = 配置写 = 代际推进 → 草稿基重锚到新代际（编辑保留；
      // await 重取完成后再读缓存，避免重锚到旧代际）
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
      reanchor();
    } else if (v.kind === "conflict") {
      // S7i-3/S7j-2：保留编辑 + 提示重载合并；重锚到刷新后的新代际（显式
      // 合并语义——重试不再恒 409）；enable 失败回滚服务端确认态
      setNote("配置冲突：他端已更新——编辑已保留，请核对合并后重试。");
      if (opts?.revertEnabled) setDraft((d) => ({ ...d, enabled: serverEnabled }));
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
      reanchor();
    } else {
      // S7i-1：探测族/托管 key 错误如实浮出，key 输入保留
      setNote(`失败：${v.message}`);
      if (opts?.revertEnabled) setDraft((d) => ({ ...d, enabled: serverEnabled }));
    }
  };

  /** S7j-2：从已重取的查询缓存读最新确认指纹并显式重锚草稿基。 */
  const reanchor = () => {
    const fresh = qc.getQueryData<{ providers?: CloudProvider[] }>(["af-cloud-providers"]);
    const freshFp = fresh?.providers?.find((p) => p.name === name)?.config_fingerprint;
    if (freshFp) setDraftFp(freshFp);
  };

  const toggleModel = async (model: string, enable: boolean) => {
    await postProviderModels(name, enable ? "enable" : "disable", model);
    await refresh();
  };

  const addModel = async () => {
    const m = modelInput.trim();
    if (!m) return;
    await postProviderModels(name, "add", m);
    setModelInput("");
    await refresh();
  };

  const doProbe = async () => {
    // S7i-4：结果绑定探测时的 fingerprint
    setProbe({ text: "探测中…", fp: draftFp });
    const res = await providerTest(name);
    const s = summarizeProviderTest(res);
    setProbe({ text: s.pass ? (s.msg || "连通正常") : (s.msg || "探测失败"), fp: draftFp });
  };

  const probeQuota = quota?.providers?.[name]?.probe;
  // S7i-4：渲染前比对——fingerprint 不匹配即丢弃旧结果
  const probeVisible = probe !== null && probe.fp === (provider.config_fingerprint ?? draftFp);

  return (
    <div data-testid={`cloud-detail-${name}`}>
      <div className="af-sb__toolbar">
        <label className="af-switch" aria-label={`启用 ${name}`}>
          <input type="checkbox" data-testid={`cloud-enabled-${name}`}
            checked={draft.enabled}
            disabled={pending}
            onChange={(e) => {
              const next = e.target.checked;
              setDraft((d) => ({ ...d, enabled: next }));
              // S7j-4：立即动作走最新确认态（独立于草稿 fp）；不夹带草稿的
              // 端点/凭据编辑（提交体只含 enabled）；pending 禁用防并发。
              void update({ enabled: next }, { cas: "latest", revertEnabled: true });
            }} />
          <span className="af-switch__track"><span className="af-switch__thumb" /></span>
        </label>
        <strong>{provider.display_name || name}</strong>
        <button type="button" className="af-btn" data-testid={`cloud-probe-${name}`} onClick={() => void doProbe()}>探测连通性</button>
        {probeVisible && (
          <span className="af-sb__hint" data-testid={`cloud-probe-result-${name}`}>{probe.text}</span>
        )}
      </div>
      <div className="af-product__form">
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
        <div className="af-conn__row">
          <button type="button" className="af-btn af-btn--primary" data-testid={`cloud-save-${name}`}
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
        {probeQuota != null && (
          <p className="af-sb__hint af-product__muted">余量探针：{JSON.stringify(probeQuota)}</p>
        )}
      </div>
      <h4 className="af-md__title">可路由模型（声明面锁定；user-added 模型勾选有效）</h4>
      <div className="af-quota__grid" data-testid={`cloud-models-${name}`}>
        {models.map((m) => {
          const alias = aliasOf(provider, m);
          if (specBacked.has(m)) {
            // S7i-5：声明面恒可路由——锁定呈现，不给无效控件
            return (
              <div key={m} className="af-quota__card" data-testid={`cloud-model-locked-${name}-${m}`}>
                <span className="af-conn__row">
                  <span>{m}</span>
                  <Badge tone="info">可路由（声明面）</Badge>
                  {alias && <Badge tone="neutral">别名 {alias}</Badge>}
                </span>
              </div>
            );
          }
          const checked = (provider.enabled_models ?? []).includes(m);
          return (
            <label key={m} className="af-quota__card">
              <span className="af-conn__row">
                <input type="checkbox" data-testid={`cloud-model-check-${name}-${m}`}
                  checked={checked} onChange={(e) => void toggleModel(m, e.target.checked)} />
                <span>{m}</span>
                {alias && <Badge tone="info">别名 {alias}</Badge>}
              </span>
            </label>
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
          onClick={() => void refresh()}>刷新远端目录</button>
      </div>
    </div>
  );
}

/** OAuth 凭据形态：掩码账号 + 配额摘要 + device flow 绑定。 */
function OAuthDetail({ provider, accounts, quota }: {
  provider: string;
  accounts: OAuthAccount[];
  quota: QuotaView | undefined;
}) {
  const qc = useQueryClient();
  const [flow, setFlow] = useState<{ flow_id?: string; user_code?: string; verification_uri?: string } | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const entry = quota?.providers?.[provider];

  const bind = async () => {
    try {
      const { data } = await apiGet<{ flow_id?: string; user_code?: string; verification_uri?: string }, { provider: string }>(
        "/admin/oauth/login", { method: "POST", json: { provider } });
      setFlow(data);
      await qc.invalidateQueries({ queryKey: ["af-oauth-accounts"] });
    } catch (e) {
      setNote(`发起授权失败：${apiErrorMessage(e)}`);
    }
  };

  return (
    <div data-testid={`cloud-oauth-detail-${provider}`}>
      <p className="af-sb__hint af-product__muted">
        账号池掩码清单（绝不含 token 明文）；转发经选号器注入，双凭据与静态 key 并存。
      </p>
      <table className="af-table">
        <thead><tr><th>账号</th><th>状态</th><th>过期时刻</th><th>可刷新</th></tr></thead>
        <tbody>
          {accounts.map((a) => (
            <tr key={a.account_id}>
              <td>{a.account_id}</td>
              <td>{a.expired ? <Badge tone="crit">expired</Badge> : <Badge tone="ok">有效</Badge>}</td>
              <td className="af-num">{fmtExpires(a.expires_at)}</td>
              <td>{a.has_refresh ? "是" : "否"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="af-sb__hint af-product__muted">
        配额摘要：{entry?.accounts?.length
          ? entry.accounts.map((a) => `${a.account_id ?? "—"} 窗口 ${JSON.stringify(a.window ?? {})}`).join("；")
          : "暂无余量数据（视图 60s TTL）"}
      </p>
      <button type="button" className="af-btn af-btn--primary" data-testid={`cloud-oauth-bind-${provider}`}
        onClick={() => void bind()}>+ 绑定新账号（device flow）</button>
      {flow && (
        <div className="af-product__output" data-testid="cloud-oauth-flow">
          user_code: {flow.user_code ?? "—"}
          {"\n"}确认地址: {flow.verification_uri ?? "—"}
          {"\n"}（在浏览器确认后网关自动完成轮询入档）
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

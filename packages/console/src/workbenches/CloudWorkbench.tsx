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
  const qc = useQueryClient();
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
            <p className="af-sb__hint af-product__muted">远程厂商</p>
            {providers.map((p) => (
              <button key={p.name} type="button"
                className={`af-md__item${active === `provider:${p.name}` ? " is-active" : ""}`}
                data-testid={`cloud-item-${p.name}`}
                onClick={() => setSelected(`provider:${p.name}`)}>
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
                onClick={() => setSelected(`oauth:${prov}`)}>
                <span className="af-md__title">{prov} 账号池</span>
                <span className="af-md__meta">
                  {oauthAccounts.filter((a) => (a.provider || "(unknown)") === prov).length} 账号 ·
                  {" "}{oauthAccounts.filter((a) => (a.provider || "(unknown)") === prov && !a.expired).length} 有效
                </span>
              </button>
            ))}
            <p className="af-sb__hint af-product__muted">profiles / bindings 兼容项</p>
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


function AddSourceDrawer(props: { open: boolean; onClose: () => void }) {
  const presetsQ = useQuery({ queryKey: ["af-cloud-presets"], queryFn: fetchCloudPresets, enabled: props.open });
  const [presetKey, setPresetKey] = useState("");
  const [note, setNote] = useState<string | null>(null);
  const [manual, setManual] = useState({ name: "", openai: "", anthropic: "", key: "" });
  if (!props.open) return null;

  const addPreset = async (presetId: string) => {
    try {
      await addCloudProviderPreset(presetId, presetKey);
      setNote(`${presetId} 已添加。`);
      await qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });
    } catch (e) {
      setNote(`添加失败：${apiErrorMessage(e)}`);
    }
  };
  const addManual = async () => {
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
    }
  };

  return (
    <Drawer open onClose={props.onClose} title="添加接入源" ariaLabel="添加接入源">
      <div data-testid="cloud-add-drawer">
        <h4 className="af-md__title">预设快添</h4>
        {(presetsQ.data ?? []).map((p) => (
          <div key={p.id} className="af-sb__row">
            <div>
              <div className="af-sb__name">{p.display_name || p.id}</div>
              <div className="af-sb__hint af-product__muted">{p.id} · {p.model_count ?? "—"} 模型</div>
            </div>
            <button type="button" className="af-btn" onClick={() => void addPreset(p.id)}>添加</button>
          </div>
        ))}
        <label className="af-product__form">
          预设凭据（api_key；只经请求体透传，本控制台不落任何存储）
          <input className="af-input" type="password" data-testid="cloud-add-preset-key"
            value={presetKey} onChange={(e) => setPresetKey(e.target.value)} />
        </label>
        <button type="button" className="af-btn" data-testid="cloud-add-preset-apply"
          onClick={() => { const first = presetsQ.data?.[0]?.id; if (first) void addPreset(first); }}>
          应用首项预设
        </button>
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
            onClick={() => void addManual()}>添加</button>
        </div>
        {note && <p className="af-sb__hint af-product__muted">{note}</p>}
      </div>
    </Drawer>
  );
}
}

/** 厂商编辑区（api_key 凭据形态）。 */
function ProviderDetail({ provider, quota }: {
  provider: CloudProvider;
  quota: QuotaView | undefined;
}) {
  const qc = useQueryClient();
  const [enabled, setEnabled] = useState(provider.enabled !== false);
  const [openaiBase, setOpenaiBase] = useState(provider.openai_base ?? "");
  const [anthropicBase, setAnthropicBase] = useState(provider.anthropic_base ?? "");
  const [apiKey, setApiKey] = useState("");
  const [probe, setProbe] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [modelInput, setModelInput] = useState("");
  const name = provider.name;
  const models = useMemo(() => unionCloudModelIds(provider, []), [provider]);

  const refresh = () => void qc.invalidateQueries({ queryKey: ["af-cloud-providers"] });

  const update = async (changes: Record<string, unknown>) => {
    const v = await postProviderUpdate(name, provider.config_fingerprint ?? "", changes);
    if (v.kind === "ok") {
      setNote("已保存。");
      setApiKey("");
      await refresh();
    } else if (v.kind === "conflict") {
      setNote("配置冲突：他端已更新——已刷新视图，请重做。");
      await refresh();
    } else {
      setNote(`失败：${v.message}`);
    }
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
    setProbe("探测中…");
    const res = await providerTest(name);
    const s = summarizeProviderTest(res);
    setProbe(s.pass ? (s.msg || "连通正常") : (s.msg || "探测失败"));
  };

  const probeQuota = quota?.providers?.[name]?.probe;

  return (
    <div data-testid={`cloud-detail-${name}`}>
      <div className="af-sb__toolbar">
        <label className="af-switch" aria-label={`启用 ${name}`}>
          <input type="checkbox" data-testid={`cloud-enabled-${name}`}
            checked={enabled}
            onChange={(e) => { setEnabled(e.target.checked); void update({ enabled: e.target.checked }); }} />
          <span className="af-switch__track"><span className="af-switch__thumb" /></span>
        </label>
        <strong>{provider.display_name || name}</strong>
        <button type="button" className="af-btn" data-testid={`cloud-probe-${name}`} onClick={() => void doProbe()}>探测连通性</button>
        {probe !== null && (
          <span className="af-sb__hint" data-testid={`cloud-probe-result-${name}`}>{probe}</span>
        )}
      </div>
      <div className="af-product__form">
        <label>OpenAI Base URL
          <input className="af-input" data-testid={`cloud-openai-base-${name}`} value={openaiBase}
            onChange={(e) => setOpenaiBase(e.target.value)} />
        </label>
        <label>Anthropic Base URL
          <input className="af-input" data-testid={`cloud-anthropic-base-${name}`} value={anthropicBase}
            onChange={(e) => setAnthropicBase(e.target.value)} />
        </label>
        <label>API Key（write-only：留空保持现值，GET 永不回显）
          <input className="af-input" type="password" data-testid={`cloud-api-key-${name}`} value={apiKey}
            placeholder={provider.key_env_set ? "已由 env 配置" : "sk-…"}
            onChange={(e) => setApiKey(e.target.value)} />
        </label>
        <div className="af-conn__row">
          <button type="button" className="af-btn af-btn--primary" data-testid={`cloud-save-${name}`}
            onClick={() => void update({
              openai_base: openaiBase,
              ...(anthropicBase ? { anthropic_base: anthropicBase } : {}),
              ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
              enabled,
            })}>
            保存接入配置
          </button>
          {note && <span className="af-sb__hint af-product__muted">{note}</span>}
        </div>
        {probeQuota != null && (
          <p className="af-sb__hint af-product__muted">余量探针：{JSON.stringify(probeQuota)}</p>
        )}
      </div>
      <h4 className="af-md__title">可路由模型（勾选即开放给 /v1/models 与池候选）</h4>
      <div className="af-quota__grid" data-testid={`cloud-models-${name}`}>
        {models.map((m) => {
          const checked = (provider.enabled_models ?? []).includes(m);
          const alias = aliasOf(provider, m);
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

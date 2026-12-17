import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Card } from "@atlaswork/ui-kit";
import {
  fetchUpstreamsLayered,
  putConfigCommit,
  putProfiles,
  type BindingSpec,
  type ProfileSpec,
  type PutVerdict,
  type UpstreamHealthState,
  type UpstreamRow,
} from "../../api/af/upstreams";
import { fetchGatewayStatus } from "../../api/af/status";
import { useConfigSync } from "../../lib/configSync";

/** 查询参数（块2 T2）：无自建 interval（版本驱动），导出供测试钉住。 */
export function routingPageQueryOptions() {
  return {
    upstreams: { queryKey: ["af-upstreams"] as const, queryFn: fetchUpstreamsLayered },
    status: { queryKey: ["af-status"] as const, queryFn: fetchGatewayStatus },
  };
}

/** 健康徽标（块1 T5）：ok=已验证 / down=已探测失败 / pending=待探测（未测
 * 不冒充已测失败）/ unbound / disabled；维护动作（编辑/停用）对非 ok 态开放
 * （块3 T5），接流与否由 enabled 与网关 fail-closed 承担（B3-3）。 */
const HEALTH_LABEL: Record<UpstreamHealthState, string> = {
  ok: "正常",
  pending: "待探测",
  down: "不可达",
  unbound: "未绑定",
  disabled: "已停用",
};

/** 接入声明派生模式（ingress.anthropic × anthropic_base_url）：关闭/直通/桥接 */
function anthropicMode(declared: boolean, endpoint: string): string {
  if (!declared) return "关闭";
  return endpoint.trim() ? "直通" : "桥接";
}

/** 路由页（0.1.9 C）：上游 = profiles ∘ bindings 分层事实源（A1 后旧单域
 * /admin/upstreams 已移除）。健康徽标取 /api/status upstreams_health；
 * 接入声明语义：支持 Anthropic 客户端开关 + 可选 anthropic 端点（双端点
 * 直通）+ 派生模式显示。CAS verdict 语义不变（409 冲突/400 issues/failed）。
 * 密钥仅写入不回显（write-only key 通道，编辑留空=保持原值）。 */
export function RoutingPage() {
  const qc = useQueryClient();
  // 块2 T2：投影版本驱动——不再自建 5s 轮询；代变更由 App 级同步层
  //（useConfigSync，B2-1）失效 af- 前缀查询后在此重取。参数经工厂导出，
  // 测试声明式钉住「无自建轮询」。
  const opts = routingPageQueryOptions();
  const { data: view, isError } = useQuery(opts.upstreams);
  const { data: status } = useQuery(opts.status);
  // 同步层状态：离线标旧 + 编辑中代变更横幅（B2-2：只提示、不覆盖、不重存）
  const sync = useConfigSync();
  // 健康映射：未在册的活跃上游 → down（fail-closed：未探测不冒充健康）
  const health = new Map(
    (status?.upstreams_health ?? []).map((h) => [h.id, h.state]),
  );

  const [editingId, setEditingId] = useState<string | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [models, setModels] = useState("");
  const [anthEnabled, setAnthEnabled] = useState(true);
  const [anthBase, setAnthBase] = useState("");
  const [verdict, setVerdict] = useState<PutVerdict | null>(null);
  const [saving, setSaving] = useState(false);
  // 编辑快照（安全评审 #8-2）：表单打开时的 profile 原文——保存时与最新值
  // 比对，条目已被他人修改（如 ingress 收紧）即拒绝写入（fail-closed），
  // 防 stale 编辑静默回滚他人变更。binding 同测（块1 T3）：防旧草稿 URL
  // 覆盖另一页刚写入的较新端点。
  const [editSnap, setEditSnap] = useState<string | null>(null);
  const [bindSnap, setBindSnap] = useState<string | null>(null);
  // 横幅判定：表单持草稿期间代前移 → 提示（干净态持续重置基线；保存成功后
  // 基线置空 = 下个代到达时重新登记，不因自己的保存触发横幅）。
  const draftDirty = baseUrl !== "" || apiKey !== "" || models !== "" || anthBase !== "";
  const lastCleanTokenRef = useRef<string | null>(null);
  const [genConflict, setGenConflict] = useState(false);
  const [saveStale, setSaveStale] = useState(false);
  const receiptRef = useRef<{ instance: string; p: number; b: number; k: number } | null>(null);
  const curToken = sync.data?.config_version ?? null;
  useEffect(() => {
    if (!draftDirty) {
      lastCleanTokenRef.current = curToken;
      setGenConflict(false);
      return;
    }
    if (!curToken) return;
    if (!lastCleanTokenRef.current) {
      lastCleanTokenRef.current = curToken; // 草稿先于首版到达：以此为基线
      return;
    }
    if (curToken !== lastCleanTokenRef.current) setGenConflict(true);
  }, [curToken, draftDirty]);
  useEffect(() => {
    const rec = receiptRef.current;
    if (!rec || !sync.data) return;
    const poll = sync.data.revisions;
    if (sync.data.instance !== rec.instance) { setSaveStale(true); return; }
    if (poll.profiles === rec.p && poll.bindings === rec.b && poll.keys === rec.k) {
      setSaveStale(false); // 追平：我们的提交即最新代
      return;
    }
    if (poll.profiles > rec.p || poll.bindings > rec.b || poll.keys > rec.k) {
      setSaveStale(true); // 他人已再提交
    }
    // 落后（追平中）：不判定
  }, [sync.data]);

  const anthMode = anthropicMode(anthEnabled, anthBase);
  const parsedModels = () =>
    models.split(",").map((s) => s.trim()).filter(Boolean);

  function loadRow(row: UpstreamRow) {
    setEditingId(row.id);
    const spec = view?.profilesView.profiles?.[row.id];
    setEditSnap(spec ? JSON.stringify(spec) : null);
    const bnd = view?.bindingsView.bindings?.[row.id];
    setBindSnap(JSON.stringify(bnd ?? null));
    setBaseUrl(row.base_url ?? "");
    setApiKey("");
    setModels(row.models.join(", "));
    setAnthEnabled(row.ingress.anthropic);
    setAnthBase(row.anthropic_base_url ?? "");
    setVerdict(null);
  }

  function resetForm() {
    setEditingId(null);
    setEditSnap(null);
    setBindSnap(null);
    setBaseUrl("");
    setApiKey("");
    setModels("");
    setAnthEnabled(true);
    setAnthBase("");
  }

  function nextFreeId(existing: Set<string>): string {
    let n = existing.size + 1;
    while (existing.has(`u${n}`)) n += 1;
    return `u${n}`;
  }

  async function save() {
    setVerdict(null);
    setSaveStale(false);
    setSaving(true);
    try {
      // 读最新再合并（并发窗口由 expected_revision CAS 兜底）
      let latest: Awaited<ReturnType<typeof fetchUpstreamsLayered>>;
      try {
        latest = await fetchUpstreamsLayered();
      } catch {
        setVerdict({ ok: false, kind: "failed", status: 0, message: "读取当前配置失败" });
        return;
      }
      const existingProfiles = latest.profilesView.profiles ?? {};
      const existingBindings = latest.bindingsView.bindings ?? {};
      const id = editingId ?? nextFreeId(new Set(Object.keys(existingProfiles)));
      const prior = editingId ? existingProfiles[id] : undefined;
      if (editingId) {
        // 安全评审 #8-2：stale 编辑防御——表单打开后条目已被他人改动
        //（含被删除、ingress 被收紧）→ 拒绝写入，强制重读后再编辑。
        if (!prior || JSON.stringify(prior) !== editSnap) {
          setVerdict({ ok: false, kind: "conflict", current_revision: latest.profilesView.revision });
          return;
        }
        // 块1 T3：binding 纳入同一快照防御——表单打开后 binding 被他人改动
        //（典型：另一页只改端点）→ 拒绝，防旧草稿 URL 覆盖较新端点（B5 丢写）。
        const freshBinding = existingBindings[id] ?? null;
        if (JSON.stringify(freshBinding) !== bindSnap) {
          setVerdict({ ok: false, kind: "conflict", current_revision: latest.bindingsView.revision });
          return;
        }
      }
      const spec: ProfileSpec = {
        kind: prior?.kind ?? "cloud",
        models: parsedModels(),
        credential_ref: prior?.credential_ref ?? null,
        ingress: {
          openai: prior?.ingress?.openai ?? true,
          anthropic: anthEnabled,
        },
        enabled: prior?.enabled ?? true,
        source: prior?.source ?? "user",
        note: prior?.note ?? "",
        ...(apiKey ? { key: apiKey } : {}), // write-only：留空=保持原值
      };
      const priorBinding: BindingSpec | undefined = existingBindings[id];
      const binding: BindingSpec = {
        ...priorBinding,
        openai_base_url: baseUrl.trim(),
        host_scope: priorBinding?.host_scope ?? "this-host",
        ...(anthEnabled && anthBase.trim()
          ? { anthropic_base_url: anthBase.trim() }
          : { anthropic_base_url: undefined }),
      };
      if (!binding.anthropic_base_url) delete binding.anthropic_base_url;
      // 块1 T2/T3：profiles+bindings 一次组合提交（同 expected 同代生效）——
      // 第二域失败零部分写入，失败重试不产生重复 ID，拆分双 PUT 的部分成功
      // 面移除。toggle（单域声明）仍走 putProfiles。
      const cv = await putConfigCommit({
        expected: { profiles: latest.profilesView.revision, bindings: latest.bindingsView.revision },
        profiles: { ...existingProfiles, [id]: spec },
        bindings: { ...existingBindings, [id]: binding },
      });
      setVerdict(
        cv.ok
          ? { ok: true, revision: cv.revisions.profiles }
          : cv.kind === "conflict"
            ? { ok: false, kind: "conflict", current_revision: cv.current.bindings ?? cv.current.profiles }
            : cv,
      );
      if (cv.ok) {
        // 块2 T3（B2-3 + Mac 评审 S1 修订）：登记回执代快照，由 effect 对轮询
        // 代响应式判定——提交回执天然新于轮询缓存（滞后毫秒级），一次性比对
        // 必误报。规则：追平=无他人提交（清）；任一域前进=他人已再提交（诚实
        // 提示）；落后=追平中不判定；实例更换=环境已变（提示）。
        receiptRef.current = { instance: cv.instance, p: cv.revisions.profiles,
                               b: cv.revisions.bindings, k: cv.revisions.keys };
        resetForm();
        await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
        await qc.invalidateQueries({ queryKey: ["af-status"] });
      }
    } finally {
      setSaving(false);
    }
  }

  async function toggle(row: UpstreamRow) {
    setVerdict(null);
    setSaving(true);
    try {
      // 安全评审 #8-3：目标态取自点击时所见（!row.enabled），不从最新值
      // 反转——否则并发停用会被本次操作静默重新启用。目标态已被他人达成
      // → no-op 成功（幂等）；期间任何其他并发改动由 CAS 409 拒绝。
      const target = !row.enabled;
      let latest: Awaited<ReturnType<typeof fetchUpstreamsLayered>>;
      try {
        latest = await fetchUpstreamsLayered();
      } catch {
        setVerdict({ ok: false, kind: "failed", status: 0, message: "读取当前配置失败" });
        return;
      }
      const existing = latest.profilesView.profiles ?? {};
      const prior = existing[row.id];
      if (!prior) {
        setVerdict({ ok: false, kind: "conflict", current_revision: latest.profilesView.revision });
        return;
      }
      if (prior.enabled === target) {
        setVerdict({ ok: true, revision: latest.profilesView.revision }); // no-op：目标态已达成
        return;
      }
      const pv = await putProfiles(
        { ...existing, [row.id]: { ...prior, enabled: target } },
        latest.profilesView.revision,
      );
      setVerdict(pv);
      if (pv.ok) {
        lastCleanTokenRef.current = null; // 自己的保存不触发横幅（下代重登记）
        setGenConflict(false);
        await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
      }
    } finally {
      setSaving(false);
    }
  }

  const rows = view?.rows ?? [];
  // 行状态单源：/api/status 在册值优先；status 缺失时客户端降级派生
  //（enabled→pending fail-closed（未探测不冒充已测失败），disabled→disabled
  // 不置灰可再启用）。
  const rowState = (row: UpstreamRow): UpstreamHealthState =>
    health.get(row.id) ?? (row.enabled ? "pending" : "disabled");

  return (
    <div className="af-product">
      <Card title="上游路由">
        {sync.stale && (
          <p className="af-product__muted" data-testid="route-stale">
            连接网关失败——以下数据可能已过期；恢复后自动追平。
          </p>
        )}
        {!sync.stale && genConflict && (
          <p className="af-product__muted" data-testid="route-gen-conflict">
            配置已在别处更新（代 {sync.data?.config_version}）——保存将按快照核对，
            冲突会拒写；请核对后手动保存。
          </p>
        )}
        {isError ? (
          <p className="af-product__muted" data-testid="route-error">读取上游配置失败（/admin/profiles、/admin/bindings）</p>
        ) : !view ? (
          <p className="af-product__muted">加载中…</p>
        ) : rows.length === 0 ? (
          <p className="af-product__muted" data-testid="route-list-empty">尚无上游——添加第一个。</p>
        ) : (
          <table className="af-table" data-testid="route-list">
            <thead>
              <tr><th>ID</th><th>地址</th><th>模型</th><th>健康</th><th>操作</th></tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const state = rowState(row);
                // 块3 T5（§1.1 坏节点维护解锁，Ruling B3-3）：编辑/停用对非 ok
                // 态开放——「允许维护」≠「允许接流」（接流由 enabled 与网关
                // fail-closed 决定）；健康徽标如实呈现，不再替维护把关。
                return (
                  <tr key={row.id}>
                    <td>{row.id}</td>
                    <td>{row.base_url ?? "—"}</td>
                    <td>{row.models.join(", ")}</td>
                    <td>
                      <span data-testid={`route-health-${row.id}`}>
                        {HEALTH_LABEL[state]}
                      </span>
                    </td>
                    <td>
                      <Button
                        variant="ghost"
                        data-testid={`route-edit-${row.id}`}
                        disabled={saving}
                        onClick={() => loadRow(row)}
                      >
                        编辑
                      </Button>{" "}
                      <Button
                        variant="ghost"
                        data-testid={`route-toggle-${row.id}`}
                        disabled={saving}
                        onClick={() => toggle(row)}
                      >
                        {row.enabled ? "停用" : "启用"}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <p className="af-product__muted">
          当前 revision：profiles {view?.profilesView.revision ?? "—"} / bindings {view?.bindingsView.revision ?? "—"}
        </p>
        {status?.health_probe && (
          <p className="af-product__muted" data-testid="route-health-beat">
            健康节拍：每 {status.health_probe.interval_s}s 探测一次
            （{status.health_probe.note}）
          </p>
        )}
      </Card>

      <Card title={editingId ? `编辑上游 ${editingId}` : "添加上游"}>
        <form
          className="af-product__form"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <label>
            上游地址
            <input data-testid="route-base-url" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:9101" />
          </label>
          <label>
            上游 API Key
            <input data-testid="route-api-key" type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} placeholder={editingId ? "留空保持原值" : "sk-…"} />
          </label>
          <label>
            模型列表（逗号分隔）
            <input data-testid="route-models" value={models} onChange={(e) => setModels(e.target.value)} placeholder="demo-model, another-model" />
          </label>
          <fieldset>
            <legend>Anthropic 接入声明</legend>
            <label>
              <input
                data-testid="route-anthropic-enabled"
                type="checkbox"
                checked={anthEnabled}
                onChange={(e) => setAnthEnabled(e.target.checked)}
              />{" "}
              支持 Anthropic 客户端（Claude Code）
            </label>
            {anthEnabled && (
              <label>
                Anthropic 端点（可选——双端点直通；留空则桥接翻译）
                <input data-testid="route-anthropic-base-url" value={anthBase} onChange={(e) => setAnthBase(e.target.value)} placeholder="http://127.0.0.1:9101" />
              </label>
            )}
            <p className="af-product__muted">
              派生模式：<span data-testid="route-anthropic-mode">{anthMode}</span>
              {anthMode === "直通" && "（该端点原样转发，不经翻译）"}
              {anthMode === "桥接" && "（经网关 OpenAI→Anthropic 翻译）"}
              {anthMode === "关闭" && "（/v1/messages 显式 404）"}
            </p>
          </fieldset>
          <Button type="submit" variant="primary" data-testid="route-save" disabled={saving}>
            {saving ? "保存中…" : "保存上游"}
          </Button>
        </form>
        {verdict?.ok && <p data-testid="route-ok">已保存（revision {verdict.revision}）</p>}
        {verdict?.ok && saveStale && (
          <p className="af-product__muted" data-testid="route-save-stale">
            已保存，但配置已有新变更（他人已再提交）——列表已按最新代刷新。
          </p>
        )}
        {verdict && !verdict.ok && verdict.kind === "conflict" && (
          <p className="af-product__warn" data-testid="route-conflict">
            配置已被他人修改（当前 revision {verdict.current_revision ?? "未知"}）——输入已保留，重试将读取最新配置合并。
          </p>
        )}
        {verdict && !verdict.ok && verdict.kind === "invalid" && (
          <div className="af-product__warn" data-testid="route-invalid">
            配置未通过校验：
            <ul>{verdict.issues.map((s) => <li key={s}>{s}</li>)}</ul>
          </div>
        )}
        {verdict && !verdict.ok && verdict.kind === "failed" && (
          <p className="af-product__warn" data-testid="route-failed">保存失败：{verdict.message}</p>
        )}
      </Card>
    </div>
  );
}

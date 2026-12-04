/** 云端模型组（P2 槽位10 region-B；legacy cloud.js cloudRenderModels 保真移植
 * + inference.js cpm-toggle 委托收编）。语义锚定：
 * - 计数徽章 #cloudModelCount 是壳接缝（models.html 表头保留）——命令式写，
 *   缺失静默跳过（岛外挂载/测试环境 fail-soft）；
 * - 行集 = enabled_models ∪ model_specs ∪ 注册表（unionCloudModelIds，保序
 *   去重）；勾选态 = 是否在可路由注册表（勾选即路由，与策展语义一致）；
 * - checkbox 非受控（defaultChecked）：重取不回滚用户点击（legacy 原生
 *   checkbox 同款观感；inference.js 的 ev.target===ckc 双触发守卫在 React
 *   onChange 模型下天然不需要）；
 * - #103：身份（模型 ID）只放名称行；池归属/协议证据降级 details 详情
 *   （meta 非空或 id>24 才出，原生键盘可达）；
 * - P1a 厂商 chips：>1 厂商才出现；roving 键盘（UITabs.bind 同款）；
 *   选中态持久化 iff_cloud_provider，切换零取数；
 * - 数据与 region-A 共享 query key（['cloud-providers']）——任一侧策展动作
 *   invalidate 后两侧同刷（同一 bundle 同一 QueryClient）。 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  apiErrorMessage,
  buildCloudPoolIndex,
  fetchCloudProviders,
  fetchModelPools,
  postProviderModels,
  unionCloudModelIds,
  type CloudProvider,
} from "../../api/cloud";

function fmtNum(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString();
}

function icon(name: string, size = 12) {
  return <svg width={size} height={size}><use href={`#s-${name}`} /></svg>;
}

type NoteKind = "ok" | "warn" | "error" | "info";
interface Note {
  id: number;
  kind: NoteKind;
  text: string;
}

export function CloudModelsGroup({ active, activeSeq }: { active: boolean; activeSeq: number }) {
  const qc = useQueryClient();
  const providersQ = useQuery({
    queryKey: ["cloud-providers"],
    queryFn: fetchCloudProviders,
    enabled: active,
  });
  const poolsQ = useQuery({
    queryKey: ["cloud-pools"],
    queryFn: fetchModelPools,
    enabled: active,
  });

  /* note（UI.toast 有意 delta：页内状态条；doCpmToggle 回执） */
  const [notes, setNotes] = useState<Note[]>([]);
  const nextNoteId = useRef(1);
  const pushNote = useCallback((kind: NoteKind, text: string) => {
    setNotes((ns) => [...ns.slice(-4), { id: nextNoteId.current++, kind, text }]);
  }, []);

  const models = providersQ.data?.models ?? [];
  const providers = providersQ.data?.providers ?? [];

  /* 壳接缝：#cloudModelCount 徽章命令式刷新（legacy cloudRenderModels 同款；
   * 元素在 models.html 表头，岛 snippet 不含——缺失时静默跳过） */
  useEffect(() => {
    if (!providersQ.data) return;
    const el = document.getElementById("cloudModelCount");
    if (el) el.textContent = fmtNum(models.length) + " 个可路由";
  }, [models.length, providersQ.data]);

  /* 进入视图 → 已有缓存才重取（legacy tab_active → cloudLoadProviders 同款；
   * 首次挂载由 enabled 翻转自然取数）。enabled 翻转已在途的取数不叠加
   * invalidate（staleTime 0 下重入恒有一次 mount 重取，effect 再 invalidate
   * 即双发——legacy 每次进入只取一遍，评审 M1） */
  useEffect(() => {
    if (!active) return;
    for (const key of [["cloud-providers"], ["cloud-pools"]]) {
      if (qc.getQueryData(key) === undefined) continue;
      if (qc.getQueryState(key)?.fetchStatus === "fetching") continue;
      void qc.invalidateQueries({ queryKey: key });
    }
  }, [active, activeSeq, qc]);

  /* P1a：chips 选中态（持久化 iff_cloud_provider；组集变化时回落首组） */
  const groupNames = providers
    .map((p) => p.name)
    .filter((name) => unionCloudModelIds(providers.find((p) => p.name === name)!, models).length > 0);

  const [provSel, setProvSel] = useState<string | null>(null);
  useEffect(() => {
    if (!groupNames.length) return;
    setProvSel((cur) => {
      if (cur && groupNames.includes(cur)) return cur;
      let stored: string | null = null;
      try {
        stored = localStorage.getItem("iff_cloud_provider");
      } catch { /* 存储禁用不致命 */ }
      if (stored && groupNames.includes(stored)) return stored;
      return groupNames[0]!;
    });
  }, [groupNames.join("\n")]); // eslint-disable-line react-hooks/exhaustive-deps

  const pickProv = useCallback(
    (id: string) => {
      setProvSel(id);
      try {
        localStorage.setItem("iff_cloud_provider", id);
      } catch { /* 存储禁用不致命 */ }
    },
    [],
  );

  const tablistKeyDown = useCallback(
    (ev: ReactKeyboardEvent) => {
      const key = ev.key;
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) return;
      const cur = groupNames.indexOf(provSel ?? "");
      if (cur < 0) return;
      let next = cur;
      if (key === "ArrowRight") next = Math.min(cur + 1, groupNames.length - 1);
      else if (key === "ArrowLeft") next = Math.max(cur - 1, 0);
      else if (key === "Home") next = 0;
      else next = groupNames.length - 1;
      ev.preventDefault();
      if (next !== cur) {
        pickProv(groupNames[next]!);
        // 焦点跟随（legacy UITabs.bind 同款 roving 契约）
        document.getElementById(`cloudprov-tab-${groupNames[next]}`)?.focus();
      }
    },
    [groupNames, pickProv, provSel],
  );

  /* cpm-toggle（收编 inference.js 委托）：enable|disable + note + 共享缓存失效 */
  const toggleModel = useCallback(
    async (provider: string, model: string, checked: boolean) => {
      try {
        const r = await postProviderModels(provider, checked ? "enable" : "disable", model);
        if (!r.ok || !r.data || r.data.error) {
          pushNote("error", `操作失败 · ${(r.data?.error as string) || `HTTP ${r.status}`}`);
          return;
        }
        pushNote("ok", checked ? `${model} 已加入可路由` : `${model} 已隐藏`);
        await qc.invalidateQueries({ queryKey: ["cloud-providers"] });
      } catch (e) {
        pushNote("error", `操作失败: ${apiErrorMessage(e)}`);
      }
    },
    [pushNote, qc],
  );

  const gotoConnect = useCallback(() => {
    // 云端模型组 → 厂商连接与密钥（E2-B2：模型页只管"模型"，配置区只管"连接"）
    if (typeof window !== "undefined") {
      const router = (window as unknown as { ifRouter?: { navigate: (v: string, s: string | null) => void } }).ifRouter;
      router?.navigate("config", "cloud");
    }
  }, []);

  /* ── 渲染分支（legacy cloudRenderModels 同序） ── */
  if (!providers.length) {
    return (
      <GroupRoot notes={notes}>
        <div className="if-empty">
          暂无云端模型 — 到「连接与密钥」添加 Provider 并勾选模型
          <div style={{ marginTop: 8 }}>
            <button type="button" className="btn btn-sec btn-sm" onClick={gotoConnect}>
              前往连接与密钥
            </button>
          </div>
        </div>
      </GroupRoot>
    );
  }

  if (!groupNames.length) {
    return (
      <GroupRoot notes={notes}>
        <div className="if-empty">
          云端 Provider 尚未勾选任何模型 — 到「连接与密钥」的 Provider 行点「模型」勾选候选
        </div>
      </GroupRoot>
    );
  }

  const poolIndex = buildCloudPoolIndex(poolsQ.data);

  return (
    <GroupRoot notes={notes}>
      {groupNames.length > 1 && (
        <div className="pg-tabs" role="tablist" id="cloudProvChips" aria-label="云端厂商" onKeyDown={tablistKeyDown}>
          {groupNames.map((name) => {
            const sel = name === provSel;
            return (
              <button
                key={name}
                type="button"
                className={`pg-tab${sel ? " on" : ""}`}
                role="tab"
                id={`cloudprov-tab-${name}`}
                aria-controls={`cloudprov-panel-${name}`}
                aria-selected={sel ? "true" : "false"}
                tabIndex={sel ? 0 : -1}
                data-tab-id={name}
                onClick={() => pickProv(name)}
              >
                {name}
              </button>
            );
          })}
        </div>
      )}
      {groupNames.map((name) => {
        const p = providers.find((x) => x.name === name)!;
        return (
          <div
            key={name}
            hidden={groupNames.length > 1 ? name !== provSel : false}
            data-provider-grp={name}
            id={`cloudprov-panel-${name}`}
            aria-labelledby={`cloudprov-tab-${name}`}
          >
            <ProviderGroupCard p={p} models={models} poolIndex={poolIndex} onToggle={toggleModel} onGoto={gotoConnect} />
          </div>
        );
      })}
    </GroupRoot>
  );
}

function GroupRoot({ notes, children }: { notes: Note[]; children: React.ReactNode }) {
  return (
    <>
      {notes.map((n) => (
        <div key={n.id} className={`af-cloud-note af-cloud-note--${n.kind}`} role="status">
          {n.text}
        </div>
      ))}
      {children}
    </>
  );
}

/* ── 厂商分组卡（标题 + 连接徽章 + 跳转 + 行清单） ── */
function ProviderGroupCard(props: {
  p: CloudProvider;
  models: Array<{ provider?: string; model_id?: string; id?: string; openai_available?: boolean; anthropic_available?: boolean }>;
  poolIndex: Record<string, Array<{ pool: string; priority: string | number }>>;
  onToggle: (provider: string, model: string, checked: boolean) => void | Promise<void>;
  onGoto: () => void;
}) {
  const { p, models, poolIndex } = props;
  const ids = unionCloudModelIds(p, models);
  const reg: Record<string, { openai_available?: boolean; anthropic_available?: boolean }> = {};
  for (const m of models) {
    reg[(m.provider || "") + "/" + (m.model_id || m.id || "")] = m;
  }
  const connected = !!p.key_env_set;
  return (
    <div className="if-card cp-cloud-grp">
      <div className="if-card-hdr">
        <span className="if-card-title">{p.name}</span>
        <span className={`badge ${connected ? "ok" : "warn"}`}>{connected ? "已连接" : "未连接"}</span>
        <span style={{ marginLeft: "auto" }}>
          <button type="button" className="btn btn-sec btn-sm" onClick={props.onGoto}>
            连接与密钥
          </button>
        </span>
      </div>
      <div className="if-card-body">
        <div className="cpm-list">
          {ids.map((id) => {
            const key = p.name + "/" + id;
            const inReg = !!reg[key];
            const m = reg[key];
            const chips = (
              <>
                {m && m.openai_available ? (
                  <span className="cp-chip on">{icon("check")}OpenAI</span>
                ) : null}
                {m && m.anthropic_available ? (
                  <span className="cp-chip on">{icon("check")}Anthropic</span>
                ) : null}
              </>
            );
            const pl = poolIndex[key] || [];
            const poolChips = pl.length ? (
              <>
                {pl.map((ref, i) => (
                  <span
                    key={i}
                    className="badge mp-chip"
                    title={`在池 ${ref.pool} · 优先级 P${ref.priority}`}
                  >
                    {`池 ${ref.pool} · P${ref.priority}`}
                  </span>
                ))}
              </>
            ) : null;
            const meta = (
              <>
                {poolChips}
                {chips}
              </>
            );
            const hasMeta = pl.length > 0 || !!(m && (m.openai_available || m.anthropic_available));
            const longId = typeof id === "string" && id.length > 24;
            return (
              <div className={`cp-model-line${inReg ? "" : " cpm-off"}`} key={id}>
                <label
                  className="cpm-item cp-model-name"
                  data-provider={p.name}
                  data-model={id}
                >
                  {/* 非受控 + key 携带服务端真值：点击即时生效（POST 在途不回滚）；
                      重取后服务端翻转才重挂载复位——legacy 每次重建 innerHTML
                      的「重取即对齐服务端」语义（评审 I1） */}
                  <input
                    key={`${id}:${inReg ? "1" : "0"}`}
                    type="checkbox"
                    defaultChecked={inReg}
                    onChange={(ev) => void props.onToggle(p.name, id, ev.target.checked)}
                  />
                  <span className="cp-model-id mono">{id}</span>
                </label>
                {hasMeta || longId ? (
                  <details className="cp-model-meta">
                    <summary>详情</summary>
                    <div className="cp-model-stack">
                      <code className="mono">{p.name}/{id}</code>
                      {meta}
                    </div>
                  </details>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

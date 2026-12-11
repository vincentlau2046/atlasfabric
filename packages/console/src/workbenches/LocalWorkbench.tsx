// S7-③ 本地推理工作台（O5 设计 §3.3）：专职管理本机硬件推理。
// - Master-Detail：左列实例（名称/模型/端口/ctx/健康徽标/需重启徽标）；
//   右侧生命周期（启动/停止/休眠释放/重启生效——映射既有
//   POST /admin/engines/<id>/{start,stop,sleep} 零新生命周期语义）。
// - 参数表单：port / ctx（params.ctx_size）/ batch_size / gpu_role /
//   idle_timeout_s / 模型库（只读）/ anthropic_native；高级 launch.argv +
//   Docker env 折叠。保存 = PUT /admin/engines 域级 CAS（声明≠运行值契约：
//   只写 engines.json 不打断在途流，运行中实例标「需重启」引导显式重启）。
//   docker 形 params 编辑禁用（惰性字段——容器发射参数由 image/env 表达）。
//   argv 含对应硬值与 params 双源并存 → 「需检查」标注（P-O5-4）。
// - 能力包目录平台过滤：默认仅本机兼容条目 +「显示非当前平台」复选；
//   消费 /admin/deploy/options platform_note / native_packs；占位条目安装
//   带 image_override 输入（R-O3-2 真镜像不落公开 catalog）。
import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  engineAction,
  fetchEnginesConfig,
  fetchEnginesRuntime,
  type EngineRuntime,
  type EngineSpec,
} from "../api/af/engines";
import { fetchGatewayStatus } from "../api/af/status";
import { fetchPacksCatalog } from "../api/packs";
import { apiErrorMessage } from "../api/client";
import "./workbenches.css";

type PacksCatalogEntry = {
  pack_id: string;
  display_name?: string;
  capability?: string;
  platforms?: string[];
  synthetic_placeholder?: boolean;
  summary?: string;
  manifest?: { runtime?: { engine?: string }; model?: { id?: string } };
};

/** P-O5-4：argv 硬值旗标清单（params 双源并存 → 「需检查」）。 */
const CTX_HARD_FLAGS = ["--ctx-size", "--ctx_size", "--max-model-len", "--max_model_len", "--ctx", "-c"];
const BATCH_HARD_FLAGS = ["--batch-size", "--batch_size", "--max-batch-size", "-b"];

function argvHasHardFlag(argv: string[], flags: string[]): boolean {
  return argv.some((a) => flags.includes(a));
}

const RESTART_FLAGS_KEY = "local-restart-flags";

function readRestartFlags(): Record<string, boolean> {
  try {
    return JSON.parse(window.localStorage.getItem(RESTART_FLAGS_KEY) ?? "{}") as Record<string, boolean>;
  } catch {
    return {};
  }
}

function writeRestartFlags(flags: Record<string, boolean>): void {
  try {
    window.localStorage.setItem(RESTART_FLAGS_KEY, JSON.stringify(flags));
  } catch { /* 会话内仍生效 */ }
}

export function LocalWorkbench() {
  const qc = useQueryClient();
  const statusQ = useQuery({ queryKey: ["af-status"], queryFn: fetchGatewayStatus, refetchInterval: 5000 });
  const configQ = useQuery({ queryKey: ["af-engines-config"], queryFn: fetchEnginesConfig });
  const runtimeQ = useQuery({ queryKey: ["af-engines-runtime"], queryFn: fetchEnginesRuntime, refetchInterval: 5000 });
  const deployQ = useQuery({ queryKey: ["af-deploy-options"], queryFn: async () => {
    return await fetch("/admin/deploy/options").then((r) => r.json()) as {
      platform_note?: string; native_packs?: string[]; platform?: { os?: string };
    };
  } });
  const packsQ = useQuery({ queryKey: ["af-packs-catalog"], queryFn: fetchPacksCatalog });

  const engineDomain = statusQ.data?.capabilities ? statusQ.data.capabilities.engine_domain : null;

  const [selected, setSelected] = useState<string | null>(null);
  const [restartFlags, setRestartFlags] = useState<Record<string, boolean>>(() => readRestartFlags());
  const [draft, setDraft] = useState<{ port: string; ctx: string; batch: string; idle: string; gpuRole: string; anthropicNative: boolean; argv: string; env: string } | null>(null);
  const [saveNote, setSaveNote] = useState<string | null>(null);
  const [showOtherPlatforms, setShowOtherPlatforms] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [installNote, setInstallNote] = useState<string | null>(null);

  const specs = configQ.data?.engines ?? {};
  const runtime = runtimeQ.data?.engines ?? {};
  const ids = useMemo(() => Object.keys(specs).sort(), [specs]);
  const activeId = selected && specs[selected] ? selected : ids[0] ?? null;

  useEffect(() => {
    // 引擎被删/未选 → 草稿复位
    setDraft(null);
    setSaveNote(null);
  }, [activeId]);

  if (engineDomain === false) {
    return (
      <div className="af-product" data-testid="workbench-local">
        <Card title="本地推理">
          <p className="af-product__muted" data-testid="local-offline">
            本机未启用——引擎域未启用，实例与能力包面板折叠。
          </p>
        </Card>
      </div>
    );
  }

  const spec: EngineSpec | null = activeId ? specs[activeId] ?? null : null;
  const rt: EngineRuntime | undefined = activeId ? runtime[activeId] : undefined;
  const running = !!rt && rt.ownership !== "stopped" && rt.ownership !== "unknown";

  const loadDraft = () => {
    if (!spec) return;
    setDraft({
      port: String(spec.port ?? ""),
      ctx: spec.params?.ctx_size != null ? String(spec.params.ctx_size) : "",
      batch: spec.params?.batch_size != null ? String(spec.params.batch_size) : "",
      idle: spec.idle_timeout_s != null ? String(spec.idle_timeout_s) : "",
      gpuRole: spec.gpu_role ?? "none",
      anthropicNative: spec.anthropic_native === true,
      argv: (spec.launch?.argv ?? []).join("\n"),
      env: Object.entries(spec.launch?.env ?? {}).map(([k, v]) => `${k}=${v}`).join("\n"),
    });
  };
  // 选中即装载草稿（无草稿时）
  if (spec && !draft) loadDraft();

  const save = async () => {
    if (!draft || !activeId || !configQ.data) return;
    const next = JSON.parse(JSON.stringify(configQ.data.engines)) as Record<string, EngineSpec>;
    const target = next[activeId];
    if (!target) return;
    target.port = Number(draft.port);
    if (target.type === "docker") {
      // 惰性字段：docker 不消费 params——表单禁用且不落写
    } else {
      const ctx = Number(draft.ctx);
      const batch = Number(draft.batch);
      if (draft.ctx.trim() && draft.batch.trim() && Number.isInteger(ctx) && ctx > 0
          && Number.isInteger(batch) && batch > 0) {
        target.params = { ctx_size: ctx, batch_size: batch };
      } else {
        delete target.params;
      }
    }
    target.gpu_role = draft.gpuRole as EngineSpec["gpu_role"];
    if (draft.idle.trim()) target.idle_timeout_s = Number(draft.idle);
    else delete target.idle_timeout_s;
    target.anthropic_native = draft.anthropicNative;
    const argv = draft.argv.split("\n").map((l) => l.trim()).filter((l) => l);
    if (target.type !== "docker") target.launch = { ...target.launch, argv };
    const env: Record<string, string> = {};
    for (const line of draft.env.split("\n")) {
      const t = line.trim();
      if (!t) continue;
      const eq = t.indexOf("=");
      if (eq > 0) env[t.slice(0, eq)] = t.slice(eq + 1);
    }
    if (Object.keys(env).length) target.launch = { ...target.launch, env };
    else if (target.launch) delete target.launch.env;
    try {
      const res = await fetch("/admin/engines", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ engines: next, expected_revision: configQ.data.revision }),
      });
      const body = await res.json().catch(() => ({})) as { issues?: string[]; error?: string };
      if (!res.ok) {
        setSaveNote(body.issues?.length ? `校验拒绝：${body.issues.join("；")}` : `保存失败（HTTP ${res.status}）`);
        return;
      }
      setSaveNote("已保存（声明≠运行值——运行中实例需重启生效）。");
      const flags = { ...readRestartFlags() };
      if (running) flags[activeId] = true;
      else delete flags[activeId];
      writeRestartFlags(flags);
      setRestartFlags(flags);
      await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
      await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
    } catch (e) {
      setSaveNote(`网络错误：${apiErrorMessage(e)}`);
    }
  };

  const act = async (action: "start" | "stop" | "sleep") => {
    if (!activeId) return;
    await engineAction(activeId, action);
    if (action === "start" || action === "stop") {
      const flags = { ...readRestartFlags() };
      delete flags[activeId];   // 显式重启/停止后新配置已接管，旗标清
      writeRestartFlags(flags);
      setRestartFlags(flags);
    }
    await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
    await qc.invalidateQueries({ queryKey: ["af-gpu"] });
  };

  const restart = async () => {
    if (!activeId) return;
    const stopped = await engineAction(activeId, "stop");
    if (stopped.ok || true) {  // stop 409（未运行）不阻断 start——重启语义
      await engineAction(activeId, "start");
    }
    const flags = { ...readRestartFlags() };
    delete flags[activeId];
    writeRestartFlags(flags);
    setRestartFlags(flags);
    await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
  };

  const hostOs = deployQ.data?.platform?.os ?? "";
  const nativePacks = new Set(deployQ.data?.native_packs ?? []);
  const entries = (packsQ.data?.packs ?? []) as PacksCatalogEntry[];
  const compatible = (e: PacksCatalogEntry) =>
    !e.platforms?.length || (hostOs && e.platforms.includes(hostOs));
  const visiblePacks = entries.filter((e) => showOtherPlatforms || compatible(e));

  return (
    <div className="af-product" style={{ maxWidth: "none" }} data-testid="workbench-local">
      <Card title="本机引擎实例" actions={<Badge tone="neutral">{ids.length} 实例</Badge>}>
        {configQ.isError ? (
          <p className="af-product__muted" role="alert">读取引擎配置失败：{apiErrorMessage(configQ.error)}</p>
        ) : ids.length === 0 ? (
          <p className="af-product__muted">
            尚无引擎声明——经能力包安装或 PUT /admin/engines 建立；能力包目录见下方。
          </p>
        ) : (
          <div className="af-md" data-testid="local-master">
            <div className="af-md__list">
              {ids.map((id) => {
                const s = specs[id];
                const r = runtime[id];
                return (
                  <button
                    key={id}
                    type="button"
                    className={`af-md__item${activeId === id ? " is-active" : ""}`}
                    data-testid={`engine-item-${id}`}
                    onClick={() => setSelected(id)}
                  >
                    <span className="af-md__title">
                      {id}
                      {restartFlags[id] && <Badge tone="warn">需重启</Badge>}
                    </span>
                    <span className="af-md__meta">
                      {(s.models ?? []).join(", ") || "—"} · 端口 {s.port}
                      {s.params?.ctx_size ? ` · ctx ${s.params.ctx_size}` : ""}
                    </span>
                    <span data-testid={`engine-health-${id}`}>
                      <HealthBadge runtime={r} />
                    </span>
                  </button>
                );
              })}
            </div>
            {spec && activeId && (
              <div data-testid={`engine-detail-${activeId}`}>
                <div className="af-sb__toolbar">
                  <button type="button" className="af-btn af-btn--primary" data-testid="engine-action-start" onClick={() => void act("start")}>启动</button>
                  <button type="button" className="af-btn" data-testid="engine-action-stop" onClick={() => void act("stop")}>停止</button>
                  {rt?.sleep_supported && (
                    <button type="button" className="af-btn" data-testid="engine-action-sleep" onClick={() => void act("sleep")}>休眠释放</button>
                  )}
                  <button type="button" className="af-btn" data-testid="engine-action-restart" onClick={() => void restart()}>重启生效</button>
                  {restartFlags[activeId] && <Badge tone="warn" title="声明已改，运行值待重启接管">需重启</Badge>}
                </div>
                <span data-testid={`engine-restart-flag-${activeId}`} style={{ display: restartFlags[activeId] ? undefined : "none" }} />
                <div className="af-product__form">
                  <label>
                    监听端口 (port)
                    <input className="af-input" data-testid="param-port" type="number" value={draft?.port ?? ""}
                      onChange={(e) => setDraft((d) => d ? { ...d, port: e.target.value } : d)} />
                  </label>
                  <label>
                    上下文长度 (ctx / max_model_len)
                    <input className="af-input" data-testid="param-ctx" type="number"
                      disabled={spec.type === "docker"}
                      value={draft?.ctx ?? ""}
                      onChange={(e) => setDraft((d) => d ? { ...d, ctx: e.target.value } : d)} />
                  </label>
                  <label>
                    批处理大小 (batch_size)
                    <input className="af-input" data-testid="param-batch" type="number"
                      disabled={spec.type === "docker"}
                      value={draft?.batch ?? ""}
                      onChange={(e) => setDraft((d) => d ? { ...d, batch: e.target.value } : d)} />
                  </label>
                  <label>
                    资源角色 (gpu_role)
                    <select className="af-select" data-testid="param-gpu-role" value={draft?.gpuRole ?? "none"}
                      onChange={(e) => setDraft((d) => d ? { ...d, gpuRole: e.target.value } : d)}>
                      <option value="exclusive">exclusive（独占）</option>
                      <option value="shared">shared（共享）</option>
                      <option value="none">none（无 GPU）</option>
                    </select>
                  </label>
                  <label>
                    空闲自动释放 (idle_timeout_s)
                    <input className="af-input" data-testid="param-idle" type="number" value={draft?.idle ?? ""}
                      onChange={(e) => setDraft((d) => d ? { ...d, idle: e.target.value } : d)} />
                  </label>
                  <label className="af-conn__check af-conn__row">
                    <input type="checkbox" data-testid="param-anthropic-native"
                      checked={draft?.anthropicNative ?? false}
                      onChange={(e) => setDraft((d) => d ? { ...d, anthropicNative: e.target.checked } : d)} />
                    anthropic_native（/v1/messages verbatim 直通）
                  </label>
                  <p className="af-sb__hint af-product__muted">
                    模型库（只读）：{(spec.models ?? []).join("、") || "—"}
                    {spec.type === "docker" && spec.image ? ` · 镜像 ${spec.image}` : ""}
                  </p>
                  {spec.type === "docker" && (
                    <p className="af-sb__hint af-product__muted" data-testid="param-lazy-note">
                      docker 形引擎推理参数为惰性字段（本版本容器发射参数由 image/env 表达）——ctx/batch 编辑禁用。
                    </p>
                  )}
                  {spec.type !== "docker" && spec.params
                    && ((spec.params.ctx_size != null && argvHasHardFlag(spec.launch?.argv ?? [], CTX_HARD_FLAGS))
                        || (spec.params.batch_size != null && argvHasHardFlag(spec.launch?.argv ?? [], BATCH_HARD_FLAGS))) && (
                    <p className="af-product__warn af-sb__hint" data-testid={`param-hardvalue-flag-${activeId}`}>
                      需检查：launch.argv 含硬值旗标，与 params 双源并存（占位符替换不碰硬值，P-O5-4）。
                    </p>
                  )}
                  <button type="button" className="af-fold__toggle" data-testid="param-advanced"
                    aria-expanded={advancedOpen}
                    onClick={() => setAdvancedOpen((v) => !v)}>
                    {advancedOpen ? "▾" : "▸"} 高级：launch.argv / Docker 环境变量
                  </button>
                  {advancedOpen && (
                    <div className="af-fold__body">
                      <label>
                        launch.argv（每行一个参数；{"{port}/{ctx}/{batch_size}"} 占位符在发射沿替换）
                        <textarea className="af-input" data-testid="param-argv" rows={5} value={draft?.argv ?? ""}
                          onChange={(e) => setDraft((d) => d ? { ...d, argv: e.target.value } : d)} />
                      </label>
                      <label>
                        Docker 环境变量（每行 KEY=VALUE）
                        <textarea className="af-input" data-testid="param-env" rows={3} value={draft?.env ?? ""}
                          onChange={(e) => setDraft((d) => d ? { ...d, env: e.target.value } : d)} />
                      </label>
                    </div>
                  )}
                  <div className="af-conn__row">
                    <button type="button" className="af-btn af-btn--primary" data-testid="param-save" onClick={() => void save()}>保存配置</button>
                    {saveNote && <span className="af-sb__hint af-product__muted">{saveNote}</span>}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}
      </Card>

      <Card title="能力包目录">
        {deployQ.data?.platform_note && (
          <p className="af-sb__hint af-product__muted" data-testid="platform-note">{deployQ.data.platform_note}</p>
        )}
        <label className="af-conn__check af-conn__row">
          <input type="checkbox" data-testid="packs-show-other-platforms"
            checked={showOtherPlatforms}
            onChange={(e) => setShowOtherPlatforms(e.target.checked)} />
          显示非当前平台条目（{hostOs || "—"}）
        </label>
        <div className="af-sb" data-testid="packs-panel">
          {visiblePacks.length === 0 ? (
            <p className="af-product__muted">目录为空。</p>
          ) : visiblePacks.map((e) => (
            <div key={e.pack_id} className="af-sb__row" data-testid={`pack-entry-${e.pack_id}`}>
              <div>
                <div className="af-sb__name">
                  {e.display_name ?? e.pack_id}
                  {nativePacks.has(e.pack_id) && (
                    <span data-testid={`pack-native-flag-${e.pack_id}`}>
                      <Badge tone="info">原生推荐</Badge>
                    </span>
                  )}
                  {e.synthetic_placeholder && <Badge tone="warn">占位条目（须 image_override）</Badge>}
                </div>
                <div className="af-sb__hint af-product__muted">
                  {e.pack_id} · 平台 {(e.platforms ?? ["全平台"]).join("/")} · {e.summary ?? ""}
                </div>
              </div>
              <input
                className="af-input"
                style={{ width: 200 }}
                placeholder="image_override（占位条目必填）"
                aria-label={`image_override ${e.pack_id}`}
                data-testid={`pack-override-${e.pack_id}`}
                value={overrides[e.pack_id] ?? ""}
                onChange={(ev) => setOverrides((prev) => ({ ...prev, [e.pack_id]: ev.target.value }))}
              />
              <button
                type="button"
                className="af-btn af-btn--primary"
                data-testid={`pack-install-${e.pack_id}`}
                onClick={() => void installPack(e)}
              >
                安装
              </button>
            </div>
          ))}
        </div>
        {installNote && <p className="af-sb__hint af-product__muted" role="alert">{installNote}</p>}
      </Card>
    </div>
  );

  async function installPack(e: PacksCatalogEntry) {
    const body: Record<string, unknown> = { pack_id: e.pack_id };
    const override = overrides[e.pack_id]?.trim();
    if (override) body.image_override = override;
    try {
      const res = await fetch("/admin/packs/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const out = await res.json().catch(() => ({})) as { error?: string; message?: string; status?: string };
      if (!res.ok) {
        setInstallNote(`安装被拒：${out.message ?? out.error ?? `HTTP ${res.status}`}`);
        return;
      }
      setInstallNote(`${e.pack_id}：${out.status ?? "preflight"}——状态见 /admin/packs/status。`);
      await qc.invalidateQueries({ queryKey: ["af-packs-status"] });
      await qc.invalidateQueries({ queryKey: ["af-engines-config"] });
    } catch (err) {
      setInstallNote(`网络错误：${apiErrorMessage(err)}`);
    }
  }
}

function HealthBadge({ runtime }: { runtime?: EngineRuntime }) {
  if (!runtime || runtime.ownership === "stopped") return <Badge tone="neutral">stopped</Badge>;
  if (runtime.ownership === "unknown") return <Badge tone="neutral">unknown</Badge>;
  if (runtime.sleeping) return <Badge tone="info">sleeping</Badge>;
  if (runtime.health === "healthy") return <Badge tone="ok">healthy</Badge>;
  if (runtime.health === "starting") return <Badge tone="info">starting</Badge>;
  if (runtime.health === "unreachable") return <Badge tone="crit">unreachable</Badge>;
  return <Badge tone="neutral">{runtime.ownership}</Badge>;
}

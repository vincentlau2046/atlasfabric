// S7-① 网关总览工作台（O5 设计 §3.1）：
// - 平台自适应硬件遥测条：消费 /api/gpu host（device.host_profile）——
//   darwin-arm64 芯片铭牌 + 统一内存分段（推理预算/系统活跃/安全预留）+ 跳转
//   本地推理；linux-x64 GPU 型号 + VRAM 条 + 利用率 + 独占/共享 + external_hint
//   外部占卡告警与一键释放（释放 = 停全部 AF 自有引擎，映射既有生命周期 API）；
//   降级 unknown 如实呈现（不伪造数值）。
// - 一键接入卡：connect.py build_payload 同源模板（connectSnippets.ts）——
//   Claude Code / Codex CLI / OpenAI SDK 切换 + 绑定目标池 + /pool/<name>/v1
//   前缀勾选；只读生成 + 真实剪贴板复制，绝不改宿主外部配置文件。
// - 流量与趋势：近 1h 流量卡 + 近 7 天四窗柱状趋势 + 今日活跃模型分布
//   （day 自然窗本地锚 R-O5-7；by_model 凭据门内段——无钥匙降级引导 S7-⑦）。
import { useMemo, useState, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  engineAction,
  fetchEnginesRuntime,
  fetchGpuView,
  type HostProfile,
} from "../api/af/engines";
import {
  catalogKeysOf,
  fetchPoolsCatalog,
  fetchPoolsView,
  type PoolCandidate,
  fetchPoolsStatus,
} from "../api/pools";
import { fetchMetricsDaily } from "../api/af/metrics";
import { fetchAnomalies } from "../api/af/anomalies";

import { fetchMetricsWithKey } from "../api/af/metrics";
import {
  buildConnectSnippet,
  type ConnectTarget,
} from "./connectSnippets";
import {
  getTelemetryKey,
  subscribeTelemetryKey,
} from "./telemetryKey";
import { copyTextWithFallback } from "../lib/clipboard";
import { poolDetailsHref } from "./pools/poolLinks";
import { SectionLinks } from "./WorkbenchSections";
import "./workbenches.css";
import "./workbenchLayout.css";

const GIB = 1024 ** 3;

function fmtGiB(bytes: number): string {
  return `${Math.round(bytes / GIB)} GB`;
}

function pct(part: number, total: number): string {
  if (!total) return "0%";
  return `${Math.min(100, Math.round((part / total) * 100))}%`;
}

/** 池主力候选（priority 最小者）：local → model_name；cloud → provider/model。 */
function primaryCandidate(cands: PoolCandidate[] | undefined): string | null {
  if (!cands?.length) return null;
  const first = [...cands].sort((a, b) => a.priority - b.priority)[0];
  if (first.kind === "local") return first.model_name ?? null;
  return first.provider && first.model_id ? `${first.provider}/${first.model_id}` : null;
}

const CONNECT_TARGETS: { id: ConnectTarget; label: string }[] = [
  { id: "claude-code", label: "Claude Code" },
  { id: "codex", label: "Codex CLI" },
  { id: "openai", label: "OpenAI SDK" },
];

const TREND_WINDOWS: { window: "1h" | "24h" | "day" | "7d"; label: string }[] = [
  { window: "1h", label: "近1h" },
  { window: "24h", label: "近24H" },
  { window: "day", label: "今日" },
  { window: "7d", label: "近7天" },
];

export function StatusWorkbench() {
  const qc = useQueryClient();
  const key = useSyncExternalStore(subscribeTelemetryKey, getTelemetryKey);

  const gpuQ = useQuery({
    queryKey: ["af-gpu"],
    queryFn: fetchGpuView,
    refetchInterval: 5000,
  });
  const poolsQ = useQuery({ queryKey: ["af-pools"], queryFn: fetchPoolsView });
  // R1 · T-11：健康投影异常入口（与 PoolsWorkbench 同 key 共享缓存，5s 轮询）
  const anomaliesQ = useQuery({
    queryKey: ["af-status-anomalies", key ?? ""],
    queryFn: () => fetchAnomalies(5, { key: key }),
    refetchInterval: 15000,
    retry: 1,
  });
  const healthQ = useQuery({
    queryKey: ["af-pools-status"],
    queryFn: fetchPoolsStatus,
    refetchInterval: 5000,
  });
  const unhealthyPools = Object.entries(healthQ.data?.pools ?? {})
    .map(([name, entry]) => ({
      name,
      abnormal: Object.entries(entry.health?.candidates ?? {})
        .filter(([, c]) => c.state === "unhealthy" || c.state === "cooling"),
    }))
    .filter((p) => p.abnormal.length > 0);
  // Q05（0.1.42 T1b）：首次接入引导——已配置模型目录（云端/本地/导入三源并集）
  const catalogQ = useQuery({ queryKey: ["af-pools-catalog"], queryFn: fetchPoolsCatalog });
  const runtimeQ = useQuery({
    queryKey: ["af-engines-runtime"],
    queryFn: fetchEnginesRuntime,
    refetchInterval: 5000,
  });
  // 趋势四窗 + 今日分布（key 在场时请求携带 Bearer——双表段解锁）。
  // 四窗钩子显式展开（rules-of-hooks：不在回调里调 hook；窗位为模块常量）。
  const m1h = useQuery({
    queryKey: ["af-metrics", "1h", key ?? ""],
    queryFn: () => fetchMetricsWithKey("1h", key),
    refetchInterval: 15000,
  });
  const m24h = useQuery({
    queryKey: ["af-metrics", "24h", key ?? ""],
    queryFn: () => fetchMetricsWithKey("24h", key),
    refetchInterval: 15000,
  });
  const mDay = useQuery({
    queryKey: ["af-metrics", "day", key ?? ""],
    queryFn: () => fetchMetricsWithKey("day", key),
    refetchInterval: 15000,
  });
  const m7d = useQuery({
    queryKey: ["af-metrics", "7d", key ?? ""],
    queryFn: () => fetchMetricsWithKey("7d", key),
    refetchInterval: 15000,
  });
  const trendQs = { "1h": m1h, "24h": m24h, day: mDay, "7d": m7d };
  // Q08 T2（0.1.43，#1 收口）：逐日趋势序列（本地自然日桶，空日补 0）
  const dailyQ = useQuery({
    queryKey: ["af-metrics-daily", 7],
    queryFn: () => fetchMetricsDaily(7),
  });

  const [target, setTarget] = useState<ConnectTarget>("claude-code");
  const [poolName, setPoolName] = useState("");
  const [poolPrefix, setPoolPrefix] = useState(false);
  // Q10 T2（0.1.45，F07）：复制三形 verdict——clipboard/exec 回落/手动；
  // navigator.clipboard 缺失时旧实现 await undefined 假报「已复制」，本钉消除。
  const [copyState, setCopyState] = useState<"idle" | "copied" | "manual">("idle");
  const [trafficWindow, setTrafficWindow] = useState<(typeof TREND_WINDOWS)[number]["window"]>("1h");
  const [dailyMeasure, setDailyMeasure] = useState<"requests" | "errors">("requests");
  const [releaseNote, setReleaseNote] = useState<string | null>(null);

  const poolNames = Object.keys(poolsQ.data?.pools ?? {}).sort();
  const model = useMemo(() => {
    if (!poolName) return null;
    const pool = poolsQ.data?.pools[poolName];
    return primaryCandidate(pool?.candidates);
  }, [poolName, poolsQ.data]);

  const snippet = useMemo(() => buildConnectSnippet({
    target,
    origin: window.location.origin,
    pool: poolPrefix && poolName ? poolName : null,
    model,
  }), [target, poolName, poolPrefix, model]);

  const host: HostProfile | undefined = gpuQ.data?.host;
  const mode = gpuQ.data?.mode ?? "idle";
  const modeLabel = mode === "exclusive" ? "独占" : mode === "shared" ? "共享" : "空闲";

  const copy = async () => {
    const v = await copyTextWithFallback(snippet.text);
    if (v.ok) {
      setCopyState("copied");
      setTimeout(() => setCopyState((cur) => (cur === "copied" ? "idle" : cur)), 2000);
    } else {
      setCopyState("manual");   // 绝不假报——展开只读选中框引导手动复制
    }
  };

  const releaseAf = async () => {
    const engines = runtimeQ.data?.engines ?? {};
    const owned = Object.entries(engines).filter(([, e]) => e.ownership === "owned");
    if (!owned.length) {
      setReleaseNote("无 AF 自有引擎在跑——显存无 AF 占用可释放。");
      return;
    }
    const results = await Promise.all(owned.map(([id]) => engineAction(id, "stop")));
    const ok = results.filter((r) => r.ok).length;
    setReleaseNote(`已停止 ${ok}/${owned.length} 个自有引擎，释放 AF 显存。`);
    await qc.invalidateQueries({ queryKey: ["af-gpu"] });
    await qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
  };

  const selectedTraffic = trendQs[trafficWindow];
  const one = selectedTraffic.data;
  const today = trendQs["day"].data;
  // restricted_sections 键缺省 = 特权响应（全脸）；仅显式标注受限才降级。
  const todayRestricted = today?.restricted_sections?.includes("by_model") ?? false;
  const cacheHit = one && one.totals.tokens_in > 0
    ? Math.round((one.totals.tokens_in_cached / one.totals.tokens_in) * 100)
    : null;
  const successRate = one?.totals.requests ? Math.round((1 - one.totals.error_rate) * 100) : null;
  // Q08 T2（F05-a 收口）：TTFT p50 直消费 totals 全局分位（0.1.43 起后端
  // 全样本直算；by_model 加权平均的统计错误废止）。四态严格区分：
  // 请求失败（isError）/权限不足（restricted_sections 显式）/空数据
  // （requests===0 或无有效 ttft 样本 → 「—」绝不显示「需钥匙」）/正常有数。
  const metricsPhase: "error" | "restricted" | "empty" | "ok" | "loading" | "stale"
    = selectedTraffic.isPending ? "loading"
    : selectedTraffic.isError ? (one ? "stale" : "error")
    : (one?.restricted_sections?.length ?? 0) > 0 ? "restricted"
    : !one || one.totals.requests === 0 ? "empty"
    : "ok";
  const PHASE_TEXT: Record<typeof metricsPhase, string> = {
    error: "请求失败", restricted: "权限不足（部分段需钥匙）",
    empty: "空数据", ok: "正常有数", loading: "正在读取统计", stale: "刷新失败 · 上次统计" };
  const ttftLabel = useMemo(() => {
    if (metricsPhase === "error") return "请求失败";
    const t = one?.totals;
    if (!t || t.requests === 0 || t.ttft_samples === 0 || t.ttft_p50_ms == null) {
      return "—";   // 空数据：绝不显示「需钥匙」（totals 无凭据门）
    }
    return `${Math.round(t.ttft_p50_ms)}ms（${t.ttft_samples} 样本）`;
  }, [one, metricsPhase]);
  const dailyMax = Math.max(1, ...(dailyQ.data?.days ?? []).map((day) => day[dailyMeasure]));
  const trendMax = Math.max(1, ...TREND_WINDOWS.map(({ window }) => trendQs[window].data?.totals.requests ?? 0));

  // Q05 引导卡：空目录（无已配置模型）且空池才出现；跳过后本浏览器不再出现
  const [onboardGone, setOnboardGone] = useState(() => {
    try { return localStorage.getItem("af-onboarding-dismissed") === "1"; }
    catch { return false; }
  });
  const showOnboarding = !onboardGone
    && catalogKeysOf(catalogQ.data).length === 0
    && Object.keys(poolsQ.data?.pools ?? {}).length === 0;
  const dismissOnboarding = () => {
    try { localStorage.setItem("af-onboarding-dismissed", "1"); } catch { /* 便利性存储失败静默 */ }
    setOnboardGone(true);
  };

  return (
    <div className="af-product wb-wide" data-testid="workbench-status">
      <div className="wb-status-actions">
        <span className="wb-note">查看网关的请求表现、宿主资源和路由状态。</span>
        <SectionLinks label="总览快捷入口" sections={[
          { id: "status-routes", label: "路由状态" },
          { id: "status-connect", label: "一键接入" },
        ]} />
      </div>
      {showOnboarding && (
        <div data-testid="onboarding-card">
        <Card title="首次接入">
          <p className="af-product__muted">
            三步开始：配置云端或本地模型 → 创建模型池 → 从客户端接入。先把模型接进来：
          </p>
          <div className="af-conn__row">
            <a className="af-btn af-btn--primary" href="#/cloud" data-testid="onboard-go-cloud">云端接入</a>
            <a className="af-btn" href="#/local" data-testid="onboard-go-local">本地推理</a>
            <a className="af-btn" href="#/settings?import=1" data-testid="onboard-go-import">导入已有配置</a>
            <button type="button" className="af-btn" data-testid="onboard-skip"
              onClick={dismissOnboarding}>跳过</button>
          </div>
        </Card>
        </div>
      )}
      {anomaliesQ.data && anomaliesQ.data.length > 0 && (
        <Card title="异常事件（最近）">
          <div data-testid="status-anomaly-entry">
          <ul className="af-sb__hint">
            {anomaliesQ.data.slice(0, 5).map((e) => (
              <li key={e.id}>
                {e.model ?? e.category}{" — "}{e.message}
                {/* 裁①白名单映射键：model/routing→usage outcome=failed；
                    auth/cloud/config 无对应域=显式无下钻（不产死链） */}
                {(e.category === "model" || e.category === "routing") && (
                  <a href="#/usage?outcome=failed"
                     data-testid={`status-anomaly-go-usage-${e.id}`}>
                    用量（仅失败）
                  </a>
                )}
                {!(e.category === "model" || e.category === "routing") && (
                  <span className="af-product__muted">（{e.category} 域无下钻）</span>
                )}
              </li>
            ))}
          </ul>
          </div>
        </Card>
      )}
      {healthQ.isError && (
        <Card title="候选健康">
          <p className="af-product__muted" role="status" data-testid="status-health-readfail">
            健康数据读取失败——池决策表暂不可用。
          </p>
        </Card>
      )}
      {!healthQ.isError && unhealthyPools.length > 0 && (
        <Card title="候选异常（健康证据）">
          <div data-testid="status-health-entry">
          <p className="af-product__muted">
            以下池存在冷却/异常候选（只读证据；准入仍由路由决定）：
          </p>
          <ul className="af-sb__hint">
            {unhealthyPools.map((p) => (
              <li key={p.name}>
                <a href={poolDetailsHref(p.name)} data-testid={`status-health-go-${p.name}`}>{p.name}</a>
                {" — "}{p.abnormal.map(([cid, c]) =>
                  `${cid} ${c.state === "cooling" ? "冷却" : "异常"}${c.scope === "endpoint" ? "（端点级）" : c.scope === "target" ? "（仅该模型）" : ""}`).join("；")}
              </li>
            ))}
          </ul>
          </div>
        </Card>
      )}
      <Card title="流量概况" actions={
        <div className="af-seg" role="group" aria-label="流量窗口">
          {TREND_WINDOWS.map(({ window, label }) => (
            <button key={window} type="button" aria-pressed={trafficWindow === window}
              className={`af-seg__btn${trafficWindow === window ? " is-active" : ""}`}
              onClick={() => setTrafficWindow(window)}>{label}</button>
          ))}
        </div>
      }>
        <span data-testid="metrics-phase">
          <Badge tone={metricsPhase === "error" ? "crit" : metricsPhase === "empty" ? "neutral" : "info"}>
            {PHASE_TEXT[metricsPhase]}
          </Badge>
        </span>
        {one ? (
          <dl className="wb-kpis" data-testid="traffic-1h">
            <div><dt>请求</dt><dd className="af-num">{one.totals.requests}</dd></div>
            <div><dt>成功率</dt><dd className="af-num">{successRate == null ? "—" : `${successRate}%`}</dd></div>
            <div><dt>Token 缓存命中率</dt><dd className="af-num">{cacheHit === null ? "—" : `${cacheHit}%`}</dd></div>
            <div><dt>首字延迟中位数</dt><dd className="af-num" data-testid="ttft-p50">{ttftLabel}</dd></div>
            <div><dt>错误率</dt><dd className="af-num">{one.totals.requests ? `${(one.totals.error_rate * 100).toFixed(1)}%` : "—"}</dd></div>
          </dl>
        ) : (
          <p className="af-product__muted">{metricsPhase === "error" ? "暂时无法读取流量。" : "正在读取流量…"}</p>
        )}
      </Card>

      <div className="wb-status-grid">
        <Card title="近 7 日逐日趋势" actions={
          <label className="wb-field">
            <span className="wb-note">趋势指标</span>
            <select className="af-input" value={dailyMeasure}
              onChange={(event) => setDailyMeasure(event.target.value === "errors" ? "errors" : "requests")}>
              <option value="requests">请求量</option>
              <option value="errors">失败数</option>
            </select>
          </label>
        }>
          <div data-testid="trend-daily-wrap">
            {dailyQ.isPending ? <p className="wb-note">正在读取逐日统计…</p> : dailyQ.isError ? (
              <p className="af-product__muted" role="alert">逐日趋势请求失败（/api/metrics/daily）。</p>
            ) : (dailyQ.data?.days ?? []).length === 0 ? (
              <p className="af-product__muted">空数据。</p>
            ) : (
              <div className="af-trend" data-testid="trend-daily">
                {(dailyQ.data?.days ?? []).map((d) => {
                  const value = d[dailyMeasure];
                  return (
                    <div key={d.date} className="af-trend__col"
                      data-testid={`trend-daily-${d.date}`}>
                      <div className="af-trend__barbox">
                        <div className="af-trend__bar"
                          style={{ height: `${(value / dailyMax) * 100}%` }} />
                      </div>
                      <span className="af-num af-trend__n">{value}</span>
                      <span className="af-trend__label">{d.date.slice(5)}</span>
                    </div>
                  );
                })}
              </div>
            )}
            <p className="wb-note">按网关本地时间逐日统计。今天的数据累计至当前。</p>
          </div>
        </Card>
        <Card title="宿主硬件" actions={<Badge tone="neutral">{gpuQ.data?.source ?? "—"}</Badge>}>
          <HardwareStrip host={host} mode={modeLabel}
            externalHint={host?.external_hint === true || gpuQ.data?.external_hint === true}
            releaseNote={releaseNote}
            onRelease={() => void releaseAf()}
            releasePending={runtimeQ.isFetching} />
        </Card>
      </div>

      <section id="status-routes" tabIndex={-1} aria-label="路由状态">
        <Card title="路由状态" actions={<a href="#/pools" className="af-btn">查看全部路由池</a>}>
          {poolsQ.isPending ? <p className="wb-note">正在读取路由池…</p>
            : poolsQ.isError && !poolsQ.data ? <p className="wb-note">无法读取路由池。</p>
            : poolNames.length === 0 ? <p className="wb-note">尚未创建路由池。</p>
            : <ul className="wb-status-routes">{poolNames.map((name) => {
              const pool = poolsQ.data?.pools[name];
              const snapshot = healthQ.data?.pools[name];
              const primary = pool?.candidates?.slice().sort((a, b) => a.priority - b.priority)[0];
              const chosen = healthQ.isError || pool?.enabled === false || snapshot?.openai?.error ? undefined
                : pool?.candidates?.find((candidate) => candidate.id === snapshot?.openai?.chosen?.id);
              const candidate = chosen?.model_name || chosen?.model_id || chosen?.model || chosen?.id;
              const status = pool?.enabled === false ? "已停用" : healthQ.isError ? "读取失败"
                : snapshot?.openai?.error ? "不可用" : chosen ? chosen.id === primary?.id ? "首选直达" : "自动兜底" : "暂无预估";
              return (
                <li key={name}>
                  <a href={poolDetailsHref(name)}>
                    <strong>{name}</strong>
                    <span className="wb-note">{status}</span>
                    <span>{candidate ? `预计命中 ${candidate}` : "—"}</span>
                    <span aria-hidden="true">→</span>
                  </a>
                </li>
              );
            })}</ul>}
        </Card>
      </section>

      <section id="status-connect" tabIndex={-1} aria-label="一键接入">
        <Card title="一键接入">
          <div className="af-conn__targets" role="tablist" aria-label="接入目标">
            {CONNECT_TARGETS.map((t) => (
              <button
                key={t.id}
                type="button"
                data-testid={`connect-target-${t.id}`}
                className={`af-btn${target === t.id ? " af-btn--primary" : ""}`}
                aria-pressed={target === t.id}
                onClick={() => setTarget(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
          <label className="af-conn__row">
            绑定目标池
            <select
              className="af-select"
              data-testid="connect-pool-select"
              value={poolName}
              onChange={(e) => { setPoolName(e.target.value); setPoolPrefix(false); }}
            >
              <option value="">统一 /v1 面（全池路由）</option>
              {poolNames.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label className="af-conn__row af-conn__check">
            <input
              type="checkbox"
              data-testid="connect-pool-prefix"
              disabled={!poolName}
              checked={poolPrefix && !!poolName}
              onChange={(e) => setPoolPrefix(e.target.checked)}
            />
            使用 /pool/{poolName || "<name>"}/v1 独立路径前缀（池锁定路由）
          </label>
          <pre className="af-try-output" data-testid="connect-snippet">{snippet.text}</pre>
          {copyState === "manual" && (
            <div className="af-product__warn" role="alert" data-testid="connect-copy-manual">
              剪贴板不可用（权限或浏览器限制）——请在下方框内手动复制（内容已全选）：
              <textarea readOnly className="af-input" style={{ width: "100%", minHeight: 120 }}
                value={snippet.text} data-testid="connect-copy-manual-text"
                autoFocus onFocus={(e) => e.currentTarget.select()} />
            </div>
          )}
          <div className="af-conn__row">
            <button type="button" className="af-btn af-btn--primary" data-testid="connect-copy" onClick={() => void copy()}>
              {copyState === "copied" ? "已复制" : copyState === "manual" ? "重试复制" : "复制片段"}
            </button>
            <span className="af-product__muted">
              只读生成，凭据为占位符（真实 key 请自行填入）；不改宿主任何配置文件。
            </span>
          </div>
        </Card>

      </section>

      <Card title="各时间窗请求总数">
        <div className="af-trend" data-testid="trend-strip">
          {TREND_WINDOWS.map(({ window, label }) => {
            const n = trendQs[window].data?.totals.requests;
            return (
              <div key={window} className="af-trend__col">
                <div className="af-trend__barbox">
                  <div className="af-trend__bar" style={{ height: `${((n ?? 0) / trendMax) * 100}%` }} />
                </div>
                <span className="af-num af-trend__n">{n ?? "—"}</span>
                <span className="af-trend__label">{label}</span>
              </div>
            );
          })}
        </div>
        <p className="af-product__muted">每栏为独立时间窗的累计请求数。</p>
      </Card>

      <Card title="今日活跃模型分布">
        <div data-testid="today-models">
          {today && !todayRestricted && (today.by_model?.length ?? 0) > 0 ? (
            <table className="af-table">
              <thead>
                <tr><th>模型（物理落点）</th><th>调用</th><th>Tokens 出</th></tr>
              </thead>
              <tbody>
                {(today.by_model ?? []).slice(0, 8).map((m) => (
                  <tr key={m.model}>
                    <td>{m.model}</td>
                    <td className="af-num">{m.requests}</td>
                    <td className="af-num">{m.tokens_out}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : today && !todayRestricted ? (
            <p className="af-product__muted">今日暂无模型调用。</p>
          ) : (
            <p className="af-product__muted" data-testid="today-models-restricted">
              接入钥匙后可见——模型级分布属受限明细（系统设置可签发 sk-af-* 并填入会话钥匙）。
            </p>
          )}
        </div>
      </Card>
    </div>
  );
}

/** 平台自适应硬件遥测条（三形态：darwin 统一内存 / linux GPU / 降级）。 */
function HardwareStrip(props: {
  host?: HostProfile;
  mode: string;
  externalHint: boolean;
  releaseNote: string | null;
  onRelease: () => void;
  releasePending: boolean;
}) {
  const { host } = props;
  if (!host || host.state !== "ok") {
    return (
      <div data-testid="hw-strip">
        <p className="af-product__muted">
          宿主画像不可用（source={host?.source ?? "—"}）——采集失败时降级呈现，不伪造数值。
        </p>
      </div>
    );
  }
  if (typeof host.chip === "string" && host.mem_total_bytes) {
    // darwin：统一内存分段 = 已用压力 / 系统安全预留 / 可用余量
    const total = host.mem_total_bytes;
    const used = host.mem_used_bytes ?? 0;
    const budget = host.inference_budget_bytes ?? total;
    const reserve = Math.max(0, total - budget);
    const free = Math.max(0, total - used - 0);
    return (
      <div data-testid="hw-strip">
        <p>
          <strong>{host.chip}</strong>
          <Badge tone="info">Apple Silicon · 统一内存</Badge>
        </p>
        <div className="af-progress" role="img"
          aria-label={`统一内存已用 ${pct(used, total)}`}>
          <div className="af-progress__bar is-ok" style={{ width: pct(used, total) }} />
        </div>
        <dl className="af-product__kv">
          <div><dt>统一内存总量</dt><dd className="af-num">{fmtGiB(total)}</dd></div>
          <div><dt>系统活跃占用</dt><dd className="af-num">{fmtGiB(used)}</dd></div>
          <div><dt>推理预算（总量−预留）</dt><dd className="af-num">{fmtGiB(budget)}</dd></div>
          <div><dt>系统安全预留</dt><dd className="af-num">{fmtGiB(reserve)}</dd></div>
          <div><dt>当前可用估计</dt><dd className="af-num">{fmtGiB(Math.min(free, budget))}</dd></div>
        </dl>
        <a href="#/local" data-testid="hw-local-link" className="af-conn__link">前往本地推理管理 →</a>
      </div>
    );
  }
  if (host.gpus?.length) {
    return (
      <div data-testid="hw-strip">
        <p>
          <strong>GPU</strong>
          <Badge tone="info">NVIDIA CUDA · {props.mode}</Badge>
          {props.externalHint && (
            <span data-testid="gpu-external-hint">
              <Badge tone="warn">外部进程占卡</Badge>
            </span>
          )}
        </p>
        {host.gpus.map((g) => (
          <div key={g.name} className="af-conn__gpu">
            <span>{g.name}</span>
            <div className="af-progress" role="img"
              aria-label={`VRAM 已用 ${pct(g.used_mb, g.total_mb)}`}>
              <div className={`af-progress__bar${g.used_mb / g.total_mb > 0.9 ? " is-crit" : g.used_mb / g.total_mb > 0.75 ? " is-warn" : ""}`}
                style={{ width: pct(g.used_mb, g.total_mb) }} />
            </div>
            <span className="af-num">{g.used_mb} / {g.total_mb} MB · 利用率 {g.util_pct}%</span>
          </div>
        ))}
        {props.externalHint && (
          <div className="af-conn__row">
            <button type="button" className="af-btn" data-testid="gpu-release-af"
              disabled={props.releasePending}
              onClick={props.onRelease}>
              一键释放 AF 显存（停自有引擎）
            </button>
            {props.releaseNote && <span className="af-product__muted">{props.releaseNote}</span>}
          </div>
        )}
      </div>
    );
  }
  return (
    <div data-testid="hw-strip">
      <p className="af-product__muted">宿主画像不可用（source={host.source}）。</p>
    </div>
  );
}

// S7-⑤ 用量观测工作台（O5 设计 §3.5）：
// - 三窗联动：近 24H | 今日(天窗) | 本月(月窗)——day/month 为**本地自然窗**
//   语义（网关本地时区锚 R-O5-7），如实注明。
// - 余量卡片矩阵：探针余额（preset quota_probe）/ OAuth 5h·周窗口余量 /
//   第二层头捕获（captures 白名单字段）+ 一键刷新（POST /admin/quota/refresh
//   绕 60s TTL）。
// - 双独立统计表（R-O5-6 严禁合并）：by_pool（池聚合·用户视角：总请求/
//   端到端成功率/主力直达 vs 自动兜底/耗时 p50|p95/TTFT p50/Tokens）与
//   by_model（物理落点·模型视角：调用/错误/Tokens/耗时/TTFT 分位）。
// - 异常事件 + 请求行 pool_summary 逐跳轨迹展开（detail 门内——钥匙面解锁）。
// - S7-⑦ 钥匙面：受限降级（restricted_sections）→ 「接入钥匙后可见」引导 +
//   内存会话钥匙输入（不落浏览器持久层；对齐 _telemetry_detail_allowed 判据）。
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Card } from "@atlaswork/ui-kit";
import {
  fetchMetricsWithKey,
  type MetricsWindow,
  type PoolUsageRow,
} from "../api/af/metrics";
import {
  fetchRecentRequestsWithKey,
  type RequestRow,
} from "../api/af/requests";
import { fetchPoolsView } from "../api/pools";
import { fetchAnomalies } from "../api/af/anomalies";
import { useFaceQuery } from "../shell/HashRouter";
import { asyncView } from "../shell/AsyncSection";
import { SourceBadge } from "../shell/SourceBadge";
import {
  fetchCostsWithKey,
  type CostGroup,
  type CostWindowName,
} from "../api/af/costs";
import {
  getTelemetryKey,
  setTelemetryKey,
  subscribeTelemetryKey,
} from "./telemetryKey";
import "./workbenches.css";
import "./usageWorkbench.css";

type UsageWindow = "24h" | "day" | "month";
type UsageSection = "breakdown" | "requests" | "billing";

const SECTIONS: { id: UsageSection; label: string }[] = [
  { id: "breakdown", label: "用量明细" },
  { id: "requests", label: "请求排查" },
  { id: "billing", label: "成本与余量" },
];

const COST_WINDOWS: { id: CostWindowName; label: string }[] = [
  { id: "24h", label: "近24H" },
  { id: "7d", label: "近7天" },
  { id: "30d", label: "近30天" },
];

const COST_STATUS: Record<CostGroup["status"], { label: string; tone: "ok" | "warn" | "crit" | "neutral" }> = {
  reached: { label: "已达阈值", tone: "warn" },
  incomplete: { label: "证据不足", tone: "crit" },
  unset: { label: "未设置阈值", tone: "neutral" },
  ok: { label: "低于阈值", tone: "ok" },
};

const WINDOWS: { id: UsageWindow; label: string }[] = [
  { id: "24h", label: "近 24 小时" },
  { id: "day", label: "今日" },
  { id: "month", label: "本月" },
];

interface QuotaView {
  generated_at?: string;
  window_ttl_s?: number;
  providers?: Record<string, {
    preset_id?: string | null;
    probe?: unknown;
    accounts?: { account_id?: string; expired?: boolean; window?: Record<string, unknown> }[];
  }>;
  captures?: {
    provider: string;
    key: string;
    fields: Record<string, number>;
    captured_at: string;
  }[];
}

export function UsageWorkbench() {
  const qc = useQueryClient();
  const key = useSyncExternalStore(subscribeTelemetryKey, getTelemetryKey);
  const [keyInput, setKeyInput] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [quotaFeedback, setQuotaFeedback] = useState<"refreshing" | "failed" | "done" | null>(null);
  const quotaRefreshInFlight = useRef(false);
  const sessionRef = useRef<HTMLDetailsElement>(null);
  const sectionsRef = useRef<HTMLDivElement>(null);
  // W1-1（整体层必钉）：URL 筛选按维度分名——`window`=主用量窗维
  // （24h|day|month；day/month=本地自然窗，深链只编码窗名、自然窗边界渲染
  // 时算）；`cost_window`=C3 成本滚动窗维（24h|7d|30d，两族独立不混名）。
  // face 作用域 hook（Mac 终审钉 N1）：写侧白名单越界拒写、读侧未知键/
  // 非法值清理地址；非法枚举=静默回退默认（URL 用户可手改不报错）；
  // 密码/查询原文/草稿不入 URL（FR-21）。
  const [face, patchFace] = useFaceQuery({
    window: ["24h", "day", "month"],
    cost_window: ["24h", "7d", "30d"],
    outcome: ["all", "failed"],   // W2-1（:41 首批示例值域；failed=既有 error 面）
  }, "usage");
  const win: UsageWindow = (face.window ?? "24h") as UsageWindow;
  const costWin: CostWindowName = (face.cost_window ?? "24h") as CostWindowName;
  const setWin = (w: UsageWindow) => patchFace({ window: w });
  const setCostWin = (w: CostWindowName) => patchFace({ cost_window: w });

  const metricsQ = useQuery({
    queryKey: ["af-metrics", win, key ?? ""],
    queryFn: () => fetchMetricsWithKey(win, key),
    refetchInterval: 15000,
  });
  const requestsQ = useQuery({
    queryKey: ["af-requests", key ?? ""],
    queryFn: () => fetchRecentRequestsWithKey(50, key),
    refetchInterval: 15000,
  });
  // R3（0.1.56）：当前池配置代次——与轨迹摘要当时代次对照，标识配置已变化
  //（历史事实保留，不补算）。
  const poolsMetaQ = useQuery({
    queryKey: ["af-pools-meta"],
    queryFn: () => fetchPoolsView(),
    refetchInterval: 60000,
    retry: 1,
  });
  const anomaliesQ = useQuery({
    queryKey: ["af-anomalies", key ?? ""],
    queryFn: () => fetchAnomalies(20, { key }),
    refetchInterval: 15000,
  });
  // C3（0.1.59）：窗口成本聚合——窗口独立 {24h,7d,30d} 滚动枚举（FR-20，
  // 与顶部三窗段独立：day/month 是本地自然窗语义，不混入滚动金额窗）；
  // display_enabled=false 仅隐藏金额展示（C3-B），token 预警不受影响。
  // W1：costWin 经 `?cost_window=` 深链（W1-1 维度分名，见上）。
  const costsQ = useQuery({
    queryKey: ["af-costs", costWin, key ?? ""],
    queryFn: () => fetchCostsWithKey(costWin, key),
    refetchInterval: 15000,
    retry: 1,
  });
  const quotaQ = useQuery({
    queryKey: ["af-quota"],
    queryFn: async () => {
      const { data } = await apiGet<QuotaView>("/admin/quota");
      return data;
    },
    refetchInterval: quotaFeedback === "refreshing" ? false : 60000,
  });

  const metrics: MetricsWindow | undefined = metricsQ.data;
  const restricted = (metrics?.restricted_sections ?? []).includes("by_pool")
    || (metrics?.restricted_sections ?? []).includes("by_model");
  // Q08 T2（0.1.43）：四态严格区分——请求失败/权限不足/空数据/统计已就绪
  //（空数据 ≠ 需钥匙：受限与空是两件事）。
  // W1：四态收敛到 asyncView 六态（旧四标签保留兼容，新增 stale/refreshing/
  // loading 三相——旧数据带最近成功时间，刷新中不闪空；序号闸由 queryKey
  // 派生换代承担）。
  const usageView = asyncView({
    isPending: metricsQ.isPending,
    isError: metricsQ.isError,
    isFetching: metricsQ.isFetching,
    dataUpdatedAt: metricsQ.dataUpdatedAt,
    data: metrics,
    isEmpty: (d) => (d as MetricsWindow | undefined)?.totals?.requests === 0,
  });
  const usagePhase: "error" | "restricted" | "empty" | "ok"
                  | "stale" | "loading"
    = usageView.phase === "error" ? "error"
    : restricted && usageView.phase !== "stale" ? "restricted"
    : usageView.phase === "empty" ? "empty"
    : usageView.phase === "ok" || usageView.phase === "refreshing" ? "ok"
    : usageView.phase === "no-permission" ? "restricted" : usageView.phase;
  const USAGE_PHASE_TEXT = {
    error: "请求失败", restricted: "权限不足（明细段需钥匙）",
    empty: "空数据", ok: "统计已就绪", loading: "首次载入中…",
    refreshing: "刷新中…", stale: "旧数据（上次刷新失败）" } as const;
  const requestsAll: RequestRow[] = requestsQ.data?.requests ?? [];
  const outcomeFilter = face.outcome ?? "all";
  const [section, setSection] = useState<UsageSection>(() =>
    outcomeFilter === "failed" ? "requests" : face.cost_window ? "billing" : "breakdown");
  useEffect(() => {
    if (face.cost_window) setSection("billing");
  }, [face.cost_window]);
  useEffect(() => {
    if (outcomeFilter === "failed") setSection("requests");
  }, [outcomeFilter]);
  useEffect(() => setExpanded(null), [outcomeFilter, key]);

  // W2-1（FR-22）：实际尝试区 outcome 筛选（:41 示例 outcome=failed 的落点；
  // 无 pool_summary 旧行按既有 error 列/状态码归 failed，不引入新值域）
  const requests = outcomeFilter === "failed"
    ? requestsAll.filter(requestFailed) : requestsAll;
  const showFailedRequests = () => {
    setSection("requests");
    patchFace({ outcome: "failed" });
    sectionsRef.current?.querySelector<HTMLButtonElement>('[aria-controls="usage-requests"]')?.focus();
  };
  const openSession = () => {
    if (sessionRef.current) {
      sessionRef.current.open = true;
      sessionRef.current.querySelector("input")?.focus();
    }
  };
  const setOutcome = (o: "all" | "failed") => patchFace({ outcome: o === "all" ? undefined : o });
  const requestRestricted = requestsQ.data?.restricted_sections?.includes("requests.detail") ?? false;
  const costs = costsQ.data;
  const costsRestricted = (costs?.restricted_sections ?? []).includes("by_currency");

  const applyKey = () => {
    setTelemetryKey(keyInput);
    setKeyInput("");
    void qc.invalidateQueries({ queryKey: ["af-metrics"] });
    void qc.invalidateQueries({ queryKey: ["af-requests"] });
    void qc.invalidateQueries({ queryKey: ["af-anomalies"] });
  };
  const clearKey = () => {
    setTelemetryKey(null);
    void qc.invalidateQueries({ queryKey: ["af-metrics"] });
    void qc.invalidateQueries({ queryKey: ["af-requests"] });
    void qc.invalidateQueries({ queryKey: ["af-anomalies"] });
  };

  const refreshQuota = async () => {
    if (quotaRefreshInFlight.current) return;
    quotaRefreshInFlight.current = true;
    setQuotaFeedback("refreshing");
    try {
      await qc.cancelQueries({ queryKey: ["af-quota"] });
      const { data } = await apiGet<QuotaView>("/admin/quota/refresh", { method: "POST" });
      qc.setQueryData(["af-quota"], data);
      setQuotaFeedback("done");
    } catch {
      setQuotaFeedback("failed");
    } finally {
      quotaRefreshInFlight.current = false;
    }
  };

  const captures = quotaQ.data?.captures ?? [];

  return (
    <div className="af-product usage-workbench" data-testid="workbench-usage">
      <section className="usage-overview" aria-labelledby="usage-overview-title">
        <div className="usage-heading">
          <div>
            <h2 id="usage-overview-title">用量概况</h2>
            <p className="usage-note" data-testid="usage-window-note">
              近 24 小时滚动统计。今日和本月按网关本地时间的自然窗统计。
            </p>
          </div>
          <div className="af-seg" data-testid="usage-window-seg" role="group" aria-label="观测窗口">
            {WINDOWS.map((w) => (
              <button key={w.id} type="button"
                aria-pressed={win === w.id}
                className={`af-seg__btn${win === w.id ? " is-active" : ""}`}
                data-testid={`usage-win-${w.id}`}
                onClick={() => setWin(w.id)}>
                {w.label}
              </button>
            ))}
          </div>
        </div>
        <div className="usage-status">
          <span data-testid="usage-phase" className={usageView.phase === "ok" ? "usage-sr-only" : undefined}><Badge tone={usagePhase === "error" ? "crit" : "neutral"}>
            {USAGE_PHASE_TEXT[usageView.phase === "refreshing" ? "refreshing" : usagePhase]}
          </Badge></span>
          {usageView.phase === "stale" && usageView.lastSuccessAt !== null && (
            <span className="usage-note">最近成功更新 {new Date(usageView.lastSuccessAt).toLocaleString()}</span>
          )}
        </div>
        {usagePhase === "error" ? (
          <p role="alert" data-testid="usage-metrics-error" className="usage-message">
            无法读取用量指标。<button className="af-btn" type="button" onClick={() => void metricsQ.refetch()}>重试</button>
          </p>
        ) : metrics && (
          <UsageSummary totals={metrics.totals} onShowFailures={showFailedRequests} />
        )}
        {metrics?.totals.requests === 0 && (
          <p className="usage-note" data-testid="usage-empty-note">所选时间段内没有请求（非权限问题）。</p>
        )}
      </section>

      <details className="usage-session" ref={sessionRef}>
        <summary>{key ? "管理会话钥匙" : "使用会话钥匙查看受限明细"}</summary>
        <form className="af-conn__row" onSubmit={(event) => { event.preventDefault(); applyKey(); }}>
          <label className="usage-field">
            <span>会话钥匙</span>
            <input className="af-input" type="password" placeholder="sk-af-…"
              data-testid="usage-key-input" value={keyInput} onChange={(event) => setKeyInput(event.target.value)} />
          </label>
          <button type="submit" className="af-btn" data-testid="usage-key-apply" disabled={!keyInput.trim()}>
            应用钥匙
          </button>
          {key && (
            <button type="button" className="af-btn" data-testid="usage-key-clear" onClick={clearKey}>
              清除会话钥匙
            </button>
          )}
        </form>
        <p className="usage-note">钥匙仅在本次页面会话中有效。可在系统设置签发。</p>
      </details>

      <div className="usage-sections" ref={sectionsRef} role="group" aria-label="用量工作区">
        {SECTIONS.map(({ id, label }) => (
          <button key={id} className="af-btn" type="button" aria-controls={`usage-${id}`}
            aria-pressed={section === id} onClick={() => setSection(id)}>
            {label}
          </button>
        ))}
      </div>

      <div id="usage-breakdown" className="usage-section" hidden={section !== "breakdown"}>
        {metrics && (restricted ? (
          <Card title="池与模型明细">
            <div className="usage-message" data-testid="usage-degraded">
              池聚合与物理模型明细接入钥匙后可见。
              <button type="button" className="af-btn" onClick={openSession}>输入会话钥匙</button>
            </div>
          </Card>
        ) : (
          <>
            <Card title={<span data-testid="by-pool-title">模型池聚合性能</span>}>
              <p className="usage-note">按入口池统计。主力直达是未切换目标且发起调用的请求数，自动兜底统计切换次数。</p>
              <div className="usage-scroll" tabIndex={0}><table className="af-table usage-records" role="table" aria-label="模型池聚合性能" data-testid="by-pool-table">
                <thead role="rowgroup">
                  <tr>
                    <th>池</th><th>总请求</th><th>成功率</th><th>主力直达</th><th>自动兜底</th>
                    <th>总耗时 p50 / p95</th><th>首字延迟 p50</th><th>Tokens 入/出</th>
                  </tr>
                </thead>
                <tbody role="rowgroup">
                  {(metrics?.by_pool ?? []).map((p) => (
                    <PoolRow key={p.pool} row={p} />
                  ))}
                  {(metrics?.by_pool?.length ?? 0) === 0 && (
                    <tr><td colSpan={8}>窗口内无池路由请求（{metrics?.by_pool_note ?? "仅统计已记录池路由轨迹的请求"}）。</td></tr>
                  )}
                </tbody>
              </table></div>
            </Card>

            <Card title={<span data-testid="by-model-title">物理模型用量</span>}>
              <p className="usage-note">按实际执行的模型统计调用和消耗。</p>
              <div className="usage-scroll" tabIndex={0}><table className="af-table usage-records" role="table" aria-label="物理模型用量" data-testid="by-model-table">
                <thead role="rowgroup">
                  <tr>
                    <th>模型（物理落点）</th><th>调用</th><th>错误</th>
                    <th>Tokens 入/缓存/出</th><th>总耗时 p50 / p95</th><th>首字延迟 p50</th>
                  </tr>
                </thead>
                <tbody role="rowgroup">
                  {(metrics?.by_model ?? []).map((m) => (
                    <tr key={m.model} className="usage-record" role="row">
                      <th scope="row" className="usage-record-name">{m.model}</th>
                      <td role="cell" data-label="调用" className="af-num">{formatCount(m.requests)}</td>
                      <td role="cell" data-label="错误" className="af-num">{formatCount(m.errors)}</td>
                      <td role="cell" data-label="Token 入 / 缓存 / 出" className="af-num">{formatCount(m.tokens_in)} / {formatCount(m.tokens_in_cached)} / {formatCount(m.tokens_out)}</td>
                      <td role="cell" data-label="总耗时 p50 / p95" className="af-num">{fmtMs(m.duration_p50_ms)} / {fmtMs(m.duration_p95_ms)}</td>
                      <td role="cell" data-label="首字延迟 p50" className="af-num">{fmtMs(m.ttft_p50_ms)}</td>
                    </tr>
                  ))}
                  {(metrics?.by_model?.length ?? 0) === 0 && (
                    <tr><td colSpan={6}>窗口内无模型调用。</td></tr>
                  )}
                </tbody>
              </table></div>
            </Card>
          </>
        ))}
      </div>

      <div id="usage-requests" className="usage-section" hidden={section !== "requests"}>
        <Card title="最近请求">
          <p className="usage-note">以最近 50 条请求为范围。展开「轨迹」查看当时的候选和尝试。</p>
          <SourceBadge source="history" at={requests[0]?.ts ?? null} />
          {/* W2-1（FR-22）：实际尝试区 outcome 筛选段控（URL 可分享；
              清除筛选=回 all 并从地址移除键，:41/:42 纪律）。 */}
          <div className="af-conn__row" data-testid="usage-outcome-seg"
               role="group" aria-label="结果筛选">
            {(["all", "failed"] as const).map((o) => (
              <button key={o} type="button"
                aria-pressed={outcomeFilter === o}
                className={`af-seg__btn${outcomeFilter === o ? " is-active" : ""}`}
                data-testid={`usage-outcome-${o}`}
                onClick={() => setOutcome(o)}>
                {o === "all" ? "全部" : "仅失败"}
              </button>
            ))}
            {outcomeFilter === "failed" && (
              <button type="button" className="af-btn"
                data-testid="usage-outcome-clear"
                onClick={() => setOutcome("all")}>
                清除筛选（本页）
              </button>
            )}
          </div>
          {requestRestricted && (
            <p className="usage-note" data-testid="requests-degraded">
              模型身份和路由轨迹需要会话钥匙。
            </p>
          )}
          {requestsQ.isError && requests.length > 0 && <p className="usage-note">刷新失败，当前显示上次成功读取的记录。</p>}
          <div className="usage-scroll" tabIndex={0}><table className="af-table usage-records" role="table" aria-label="最近请求" data-testid="requests-table">
            <thead role="rowgroup">
              <tr><th scope="col">轨迹</th><th>时间</th><th>路由</th><th>状态</th><th>耗时</th><th>首字延迟</th><th>Tokens 入/出</th><th>物理模型（落点）</th><th>方向</th></tr>
            </thead>
            <tbody role="rowgroup">
              {requests.map((row, index) => {
                // Polling can prepend new requests. Keep the open trace on its original record.
                const identity = row.id == null ? `legacy-${row.ts}-${row.route}-${index}` : `id-${row.id}`;
                return (
                  <RequestTraceRow key={identity} index={index} row={row}
                    currentRevision={poolsMetaQ.data?.revision ?? null}
                    expanded={expanded === identity}
                    onToggle={() => setExpanded((open) => open === identity ? null : identity)}
                  />
                );
              })}
              {requests.length === 0 && (
                <tr><td colSpan={9}>{requestsQ.isError ? "请求记录读取失败。"
                  : requestsQ.isPending ? "正在读取请求记录…"
                  : outcomeFilter === "failed" ? "最近记录中没有失败请求。" : "暂无请求记录。"}</td></tr>
              )}
            </tbody>
          </table></div>
        </Card>

        <Card title="异常事件">
          <div className="af-product__list" data-testid="anomaly-list">
            {(anomaliesQ.data ?? []).map((ev) => (
              <p key={ev.id} className="af-sb__hint">
                <Badge tone={ev.severity === "error" || ev.severity === "critical" ? "crit" : ev.severity === "warning" ? "warn" : "neutral"}>
                  {ev.severity}
                </Badge>
                {" "}{ev.ts} · {ev.category}
                {ev.message ? ` — ${ev.message}` : ""}
                {ev.possible_cause ? `（${ev.possible_cause}）` : ""}
              </p>
            ))}
            {!anomaliesQ.data?.length && (
              <p className="usage-note">{anomaliesQ.isError ? "异常事件读取失败。"
                : anomaliesQ.isPending ? "正在读取异常事件…" : "近期无异常事件。"}</p>
            )}
            {anomaliesQ.isError && !!anomaliesQ.data?.length && (
              <p className="usage-note">刷新失败，当前显示上次成功读取的事件。</p>
            )}
          </div>
        </Card>
      </div>

      <div id="usage-billing" className="usage-section" hidden={section !== "billing"}>
        {/* C3（0.1.59）：成本核对（FR-20）——金额组进凭据门（裁决 ③）；
            display_enabled 仅控制台金额展示开关（C3-B）；提示不参与选路。 */}
        <Card
          title="成本估算"
          actions={
            <div className="af-seg" data-testid="usage-cost-window-seg" role="group" aria-label="成本窗口">
              {COST_WINDOWS.map((w) => (
                <button key={w.id} type="button"
                  aria-pressed={costWin === w.id}
                  className={`af-seg__btn${costWin === w.id ? " is-active" : ""}`}
                  data-testid={`usage-cost-win-${w.id}`}
                  onClick={() => setCostWin(w.id)}>
                  {w.label}
                </button>
              ))}
            </div>
          }
        >
          <div data-testid="usage-costs">
            <SourceBadge source="estimate" at={costs?.as_of ?? null} />
            {costsQ.isError && costs && <p className="usage-note">刷新失败，当前显示上次成功估算。</p>}
            {costsQ.isPending ? (
              <p className="usage-note">正在读取成本估算…</p>
            ) : costsQ.isError && !costs ? (
              <p className="usage-note">成本读取失败。<button type="button" className="af-btn" onClick={() => void costsQ.refetch()}>重试</button></p>
            ) : costsRestricted ? (
              <p className="af-sb__hint af-product__muted" data-testid="usage-costs-note">
                成本金额与阈值状态需钥匙。
              </p>
            ) : !costs?.display_enabled ? (
              <p className="af-sb__hint af-product__muted" data-testid="usage-costs-note">
                成本展示未开启。
              </p>
            ) : (
              <>
                <div className="usage-scroll" tabIndex={0}><table className="af-table usage-records" role="table" aria-label="成本估算明细" data-testid="usage-cost-table">
                  <thead role="rowgroup">
                    <tr>
                      <th>供应方</th><th>币种</th><th>已估金额</th><th>已估笔数</th>
                      <th>状态</th><th>未知/缺价/未定价</th>
                    </tr>
                  </thead>
                  <tbody role="rowgroup">
                    {(costs.by_currency ?? []).map((g, i) => (
                      <tr className="usage-record" role="row" key={`${g.provider}/${g.currency ?? "none"}`}
                        data-testid={`usage-cost-row-${i}`}>
                        <th scope="row" className="usage-record-name">{g.provider}</th>
                        <td role="cell" data-label="币种">{g.currency ?? "（未定价）"}</td>
                        <td role="cell" data-label="已估金额">{g.estimated_amount ?? "—"}</td>
                        <td role="cell" data-label="已估笔数">{g.estimated_count}</td>
                        <td role="cell" data-label="状态"><Badge tone={COST_STATUS[g.status].tone}>{COST_STATUS[g.status].label}</Badge></td>
                        <td role="cell" data-label="未知 / 缺价 / 未定价">{g.unknown_count}/{g.missing_price_count}/{g.unpriced_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
                <p className="af-sb__hint af-product__muted" data-testid="usage-costs-note">
                  窗口 [{costs.from}, {costs.to})；as_of {costs.as_of}。未归属旧行 {costs.legacy_unattributed_requests} 笔（无计量明细，不补算）；
                  {costs.coverage_incomplete ? "窗口日志覆盖不完整（旧行无明细或计量写失败）。" : "日志覆盖完整。"}
                  {costs.unknown_count + costs.missing_price_count + costs.unpriced_count > 0
                    ? `存在证据缺口（未知 ${costs.unknown_count}/缺价 ${costs.missing_price_count}/未定价 ${costs.unpriced_count}，见各组分项）。` : ""}
                </p>
              </>
            )}
          </div>
        </Card>

        <Card title="云端余量" actions={
          <button type="button" className="af-btn" data-testid="quota-refresh" disabled={quotaFeedback === "refreshing"} onClick={() => void refreshQuota()}>
            刷新余量
          </button>
        }>
          <p className="usage-note">余量按上游报告展示，不折算实付金额。</p>
          {quotaFeedback && <p role="status" className="usage-note">
            {quotaFeedback === "failed" ? "刷新失败，请重试。"
              : quotaFeedback === "refreshing" ? "正在刷新余量…" : "余量已刷新。"}
          </p>}
          {quotaQ.isError && <p className="usage-note">{quotaQ.data
            ? "自动刷新失败，当前显示上次成功读取的余量。" : "余量读取失败。"}</p>}
          {quotaQ.isPending && <p className="usage-note">正在读取余量…</p>}
          <div className="af-quota__grid" data-testid="quota-cards">
            {Object.entries(quotaQ.data?.providers ?? {}).map(([name, entry]) => (
              <div key={name} className="af-quota__card" data-testid={`quota-card-${name}`}>
                <span className="af-quota__title">{name}</span>
                {entry.probe != null && (
                  <div><p className="usage-note">探针余额（依据=上游探针）</p><QuotaFields value={entry.probe} /></div>
                )}
                {entry.probe == null && !entry.accounts?.length && <p className="usage-note">暂无余量样本。</p>}
                {(entry.accounts ?? []).map((a) => (
                  <div key={a.account_id}>
                    <strong>{a.account_id}</strong>{" "}
                    <Badge tone={a.expired ? "crit" : "ok"}>{a.expired ? "OAuth 已过期" : "OAuth 有效"}</Badge>
                    <p className="usage-note">OAuth 配额窗口</p>
                    <QuotaFields value={a.window} />
                  </div>
                ))}
              </div>
            ))}
            {captures.map((c) => (
              <div key={`${c.provider}/${c.key}/${c.captured_at}`} className="af-quota__card">
                <span className="af-quota__title">{c.provider} · 请求速率额度</span>
                <QuotaFields value={c.fields} />
                <span className="af-sb__hint af-product__muted">{c.captured_at}</span>
              </div>
            ))}
            {quotaQ.data && Object.keys(quotaQ.data.providers ?? {}).length === 0 && captures.length === 0 && (
              <p className="af-product__muted">暂无上游余量样本。</p>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

const countFormat = new Intl.NumberFormat("zh-CN");
const rateFormat = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 2 });
const formatCount = (value: number) => countFormat.format(value);

function UsageSummary({ totals, onShowFailures }: { totals: MetricsWindow["totals"]; onShowFailures: () => void }) {
  const hasRequests = totals.requests > 0;
  const failureShare = hasRequests ? totals.errors / totals.requests : null;
  const successShare = failureShare === null ? null : 1 - failureShare;
  const cachedShare = totals.tokens_in > 0 && Number.isFinite(totals.tokens_in_cached)
    ? totals.tokens_in_cached / totals.tokens_in : null;
  return (
    <div className="usage-summary">
      <div className="usage-stat">
        <h3>请求总数</h3>
        <div className="usage-number">{formatCount(totals.requests)}<small>次</small></div>
        <span className="usage-note">失败 {formatCount(totals.errors)} 次</span>
        {totals.errors > 0 && (
          <button type="button" className="af-btn usage-link" onClick={onShowFailures}>
            查看最近失败请求 <span aria-hidden="true">→</span>
          </button>
        )}
      </div>
      <div className="usage-stat">
        <h3>请求成功率</h3>
        <div className="usage-number">{successShare === null ? "—" : rateFormat.format(successShare)}</div>
        {successShare !== null && failureShare !== null ? (
          <>
            <ShareBar share={successShare} kind="success" />
            <span className="usage-note">失败率 {rateFormat.format(failureShare)}</span>
          </>
        ) : <span className="usage-note">暂无请求</span>}
      </div>
      <div className="usage-stat">
        <h3>Token 消耗</h3>
        <dl className="usage-token-counts">
          <div><dt>输入</dt><dd>{formatCount(totals.tokens_in)}</dd></div>
          <div><dt>输出</dt><dd>{formatCount(totals.tokens_out)}</dd></div>
        </dl>
        {cachedShare !== null ? (
          <>
            <ShareBar share={cachedShare} kind="cache" />
            <span className="usage-note">输入缓存命中 {rateFormat.format(cachedShare)}</span>
          </>
        ) : <span className="usage-note">{totals.tokens_in > 0 ? "暂无缓存计量" : "暂无输入 Token"}</span>}
      </div>
      <div className="usage-stat">
        <h3>首字延迟中位数</h3>
        <div className="usage-number">{totals.ttft_p50_ms == null ? "—" : fmtMs(totals.ttft_p50_ms)}</div>
        <span className="usage-note">
          {totals.ttft_p50_ms == null ? "暂无首段响应计时" : `半数样本在此时间内收到首段响应 · ${formatCount(totals.ttft_samples)} 个样本`}
        </span>
      </div>
    </div>
  );
}

function ShareBar({ share, kind }: { share: number; kind: "success" | "cache" }) {
  const width = Math.max(0, Math.min(100, share * 100));
  return <div className={`usage-share usage-share--${kind}`} aria-hidden="true">
    <span style={{ width: `${width}%` }} />
  </div>;
}

const QUOTA_LABELS: Record<string, string> = {
  total: "总额度", used: "已用额度", remaining: "剩余额度", currency: "币种",
  balance: "余额", five_hour: "5 小时窗口", weekly: "周窗口",
  rate_limit: "配额", primary_window: "主窗口", secondary_window: "次窗口",
  primary_used_percent: "主窗口已用", remaining_percent: "剩余比例", used_percent: "已用比例",
  reset_at: "重置时间", reset_after_seconds: "距重置时间（秒）",
  requests_remaining: "剩余请求数", requests_limit: "请求数上限", requests_reset: "请求额度重置值",
  tokens_remaining: "剩余 Token", tokens_limit: "Token 上限", tokens_reset: "Token 额度重置值",
};

function QuotaFields({ value }: { value: unknown }) {
  if (value == null) return <span className="usage-note">暂无数据</span>;
  if (typeof value !== "object") return <span>{String(value)}</span>;
  const entries = Object.entries(value).filter(([, item]) => item != null);
  if (entries.length === 0) return <span className="usage-note">暂无数据</span>;
  return (
    <dl className="usage-quota-fields">
      {entries.map(([field, item]) => (
        <div key={field} className={typeof item === "object" ? "usage-quota-group" : undefined}>
          <dt>{QUOTA_LABELS[field] ?? field}</dt>
          <dd>{typeof item === "number" && field.endsWith("_percent")
            ? `${formatCount(item)}%` : <QuotaFields value={item} />}</dd>
        </div>
      ))}
    </dl>
  );
}

function fmtMs(v: number | null | undefined): string {
  return v == null ? "—" : `${Math.round(v)}ms`;
}

function PoolRow({ row }: { row: PoolUsageRow }) {
  return (
    <tr className="usage-record" role="row">
      <th scope="row" className="usage-record-name">{row.pool}</th>
      <td role="cell" data-label="总请求" className="af-num">{formatCount(row.requests)}</td>
      <td role="cell" data-label="成功率" className="af-num">{rateFormat.format(row.success_rate)}</td>
      <td role="cell" data-label="主力直达" className="af-num">{formatCount(row.primary_direct)}</td>
      <td role="cell" data-label="自动兜底" className="af-num">{formatCount(row.fallbacks)}</td>
      <td role="cell" data-label="总耗时 p50 / p95" className="af-num">{fmtMs(row.duration_p50_ms)} / {fmtMs(row.duration_p95_ms)}</td>
      <td role="cell" data-label="首字延迟 p50" className="af-num">{fmtMs(row.ttft_p50_ms)}</td>
      <td role="cell" data-label="Token 入 / 出" className="af-num">{formatCount(row.tokens_in)} / {formatCount(row.tokens_out)}</td>
    </tr>
  );
}

/** 请求行 + 轨迹展开（pool_summary 逐跳；detail 门内数据）。
 * R3（0.1.56，FR-15）：按当时的选择与尝试解释——关联号/当时代次/候选顺序/
 * 重试等待/切换原因/总耗时/截断标志；旧记录缺字段显「历史未记录」，禁止用
 * 当前配置补算；配置代次差异如实标注。 */
const SWITCH_LABELS: Record<string, string> = {
  retry_same_target: "等待后同目标重试",
  retry_5xx: "5xx 同目标重试",
  prev_cooldown_skip: "前候选冷却跳过",
  prev_not_admitted: "前候选未准入",
  prev_connect_failure: "前候选连接失败",
  prev_rate_limited: "前候选限流切换",
  prev_upstream_5xx: "前候选 5xx 切换",
  prev_auth_rejected: "前候选鉴权拒绝",
  prev_incompatible: "前候选能力不匹配",
  prev_unclassified: "前候选未归类失败",
};
const DISPOSITION_LABELS: Record<string, string> = {
  attempted: "已尝试", blocked: "受阻", skipped: "跳过",
};
const HISTORY_NA = "历史未记录";

function fmtOrNa(v: number | null | undefined, unit = "ms"): string {
  return v == null ? HISTORY_NA : `${Math.round(v)}${unit}`;
}

function requestFailed(row: RequestRow): boolean {
  const outcome = row.pool_summary?.outcome;
  return row.error != null || row.status >= 400
    || (outcome !== undefined && FAILED_OUTCOMES.has(outcome));
}

const FAILED_OUTCOMES = new Set(["failed", "committed_error", "upstream_error", "pool_unavailable"]);
const OUTCOME_LABELS: Record<string, string> = {
  ok: "成功", failed: "失败", upstream_error: "上游错误",
  committed_error: "响应开始后中断", pool_unavailable: "无可用候选",
};
const DIRECTION_LABELS: Record<string, string> = {
  chat: "Chat", anthropic: "Messages", responses_native: "Responses 原生", responses_bridge: "Responses 桥接",
};
const timeFormat = new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

function readableTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : timeFormat.format(date);
}

function RequestTraceRow({ index, row, currentRevision, expanded, onToggle }: {
  index: number;
  row: RequestRow;
  currentRevision: number | null;
  expanded: boolean;
  onToggle: () => void;
}) {
  const ps = row.pool_summary;
  const revisionChanged = ps?.config_revision != null
    && currentRevision != null && ps.config_revision !== currentRevision;
  return (
    <>
      <tr className="usage-record" role="row">
        <td role="cell" className="usage-request-action">
          {ps && (
            <button type="button" className="af-btn" data-testid={`request-row-expand-${index}`}
              aria-expanded={expanded} onClick={onToggle}>
              {expanded ? "收起轨迹" : "查看轨迹"}
            </button>
          )}
        </td>
        <td role="cell" className="af-num" data-label="时间"><time dateTime={row.ts} title={row.ts}>{readableTime(row.ts)}</time></td>
        <td role="cell" data-label="路由">{row.route}</td>
        <td role="cell" data-label="结果">
          <span className={requestFailed(row) ? "usage-failed" : undefined}>
            {requestFailed(row) ? "失败" : row.status >= 200 && row.status < 300 ? "成功" : "HTTP"} · {row.status}
          </span>
        </td>
        <td role="cell" className="af-num" data-label="总耗时">{fmtMs(row.duration_ms)}</td>
        <td role="cell" className="af-num" data-label="首字延迟">{fmtMs(row.ttft_ms)}</td>
        <td role="cell" className="af-num" data-label="Token 入 / 出">{row.tokens_in ?? "—"} / {row.tokens_out ?? "—"}</td>
        <td role="cell" data-label="模型">{row.model ?? "—"}</td>
        <td role="cell" data-label="方向" title={row.direction ?? undefined}>{row.direction ? DIRECTION_LABELS[row.direction] ?? row.direction : "—"}</td>
      </tr>
      {expanded && ps && (
        <tr className="usage-trajectory-row">
          <td colSpan={9}>
            <div className="usage-trajectory" data-testid={`request-trajectory-${index}`}>
              <div className="usage-heading">
                <h4>路由轨迹 · {ps.pool ?? "—"}</h4>
                <Badge tone={requestFailed(row) ? "crit" : "neutral"}>
                  {ps.outcome ? OUTCOME_LABELS[ps.outcome] ?? ps.outcome : HISTORY_NA}
                </Badge>
              </div>
              <p className="usage-note">
                关联号 #{row.id ?? HISTORY_NA} · 当时代次 {ps.config_revision ?? HISTORY_NA}
                {revisionChanged && `（当前 ${currentRevision}，配置已变化）`}
              </p>
              <p className="usage-note">
                尝试 {ps.attempt_count ?? HISTORY_NA} · 重试 {ps.retry_count ?? HISTORY_NA} · 兜底 {ps.fallback_count ?? HISTORY_NA}
                {" · "}总耗时 {fmtOrNa(ps.total_elapsed_ms)} · 等待合计 {fmtOrNa(ps.retry_wait_ms)}
              </p>
              {ps.truncated && <p className="usage-note">
                轨迹已截断（记录前 {ps.attempts_total ?? "?"} 跳，显示前 {ps.attempts?.length ?? 0} 跳）
              </p>}
              <h5>候选顺序（当时）</h5>
              {ps.candidate_order?.some(Boolean) ? (
                <ol className="usage-candidate-order">
                  {ps.candidate_order.map((candidate, i) => candidate && (
                    <li key={i} data-testid={`request-cand-${index}-${i}`}>
                      <strong>{candidate.candidate_id ?? "—"}</strong>{" · "}
                      {DISPOSITION_LABELS[candidate.disposition ?? ""] ?? candidate.disposition ?? HISTORY_NA}
                      {candidate.reason && `（${candidate.reason}）`}
                    </li>
                  ))}
                </ol>
              ) : <p className="usage-note">{HISTORY_NA}</p>}
              {ps.attempts?.some(Boolean) && (
                <>
                  <h5 id={`usage-attempts-${index}`}>实际尝试</h5>
                  <ol className="usage-attempt-list" aria-labelledby={`usage-attempts-${index}`}>
                    {ps.attempts.map((attempt, i) => attempt && (
                      <li key={i} value={attempt.ordinal ?? i + 1}>
                        <strong>{attempt.candidate_id ?? "—"}</strong>
                        {" · "}{attempt.ok === true ? "成功" : attempt.ok === false ? "失败" : HISTORY_NA}
                        {attempt.status != null && ` · HTTP ${attempt.status}`}
                        {attempt.committed && " · 已开始向客户端响应"}
                        <p className="usage-note">
                          路径 {attempt.route ?? "—"} · 耗时 {fmtMs(attempt.duration_ms)} · 等待 {fmtOrNa(attempt.wait_ms)}
                        </p>
                        <p className="usage-note">
                          切换原因 {attempt.switch ? SWITCH_LABELS[attempt.switch] ?? attempt.switch : HISTORY_NA}
                        </p>
                      </li>
                    ))}
                  </ol>
                </>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

async function apiGet<T>(path: string, init?: { method?: string }): Promise<{ data: T }> {
  const res = await fetch(path, { method: init?.method ?? "GET" });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${text.slice(0, 200) || res.statusText}`);
  }
  return { data: (await res.json()) as T };
}

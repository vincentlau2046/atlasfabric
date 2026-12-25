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
import { useMemo, useState, useSyncExternalStore } from "react";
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

type UsageWindow = "24h" | "day" | "month";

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
  { id: "24h", label: "近 24H" },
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
  const [expanded, setExpanded] = useState<number | null>(null);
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
  });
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
    refetchInterval: 60000,
  });

  const metrics: MetricsWindow | undefined = metricsQ.data;
  const restricted = (metrics?.restricted_sections ?? []).includes("by_pool")
    || (metrics?.restricted_sections ?? []).includes("by_model");
  // Q08 T2（0.1.43）：四态严格区分——请求失败/权限不足/空数据/正常有数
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
    restricted,
    isEmpty: (d) => (d as MetricsWindow | undefined)?.totals?.requests === 0,
  });
  const usagePhase: "error" | "restricted" | "empty" | "ok"
                  | "stale" | "loading"
    = usageView.phase === "error" ? "error"
    : usageView.phase === "no-permission" ? "restricted"
    : usageView.phase === "empty" ? "empty"
    : usageView.phase === "ok" || usageView.phase === "refreshing" ? "ok"
    : usageView.phase;   // stale/loading 直通（六态新增相）
  const USAGE_PHASE_TEXT = {
    error: "请求失败", restricted: "权限不足（明细段需钥匙）",
    empty: "空数据", ok: "正常有数", loading: "首次载入中…",
    refreshing: "刷新中…", stale: "旧数据（上次刷新失败）" } as const;
  const requestsAll: RequestRow[] = requestsQ.data?.requests ?? [];
  const outcomeFilter = face.outcome ?? "all";
  const rowFailed = (r: RequestRow): boolean =>
    r.error != null || r.status >= 400
    || (r as unknown as { pool_summary?: { outcome?: string } }).pool_summary?.outcome === "failed";
  // W2-1（FR-22）：实际尝试区 outcome 筛选（:41 示例 outcome=failed 的落点；
  // 无 pool_summary 旧行按既有 error 列/状态码归 failed，不引入新值域）
  const requests = outcomeFilter === "failed"
    ? requestsAll.filter(rowFailed) : requestsAll;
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
    try {
      const { data } = await apiGet<QuotaView>("/admin/quota/refresh", { method: "POST" });
      qc.setQueryData(["af-quota"], data);
    } catch { /* 刷新失败下一 TTL 周期自然重试（不误报成功） */ }
  };

  const captures = quotaQ.data?.captures ?? [];

  return (
    <div className="af-product" style={{ maxWidth: "none" }} data-testid="workbench-usage">
      <Card
        title="用量观测"
        actions={
          <div className="af-seg" data-testid="usage-window-seg" role="tablist" aria-label="观测窗口">
            {WINDOWS.map((w) => (
              <button key={w.id} type="button" role="tab"
                aria-selected={win === w.id}
                className={`af-seg__btn${win === w.id ? " is-active" : ""}`}
                data-testid={`usage-win-${w.id}`}
                onClick={() => setWin(w.id)}>
                {w.label}
              </button>
            ))}
          </div>
        }
      >
        <p className="af-sb__hint af-product__muted" data-testid="usage-window-note">
          今日/本月为本地自然窗（本地零点/月首起算，网关本地时区锚）；近 24H 为滚动窗。
        </p>
        {/* S7-⑦ 钥匙面：内存会话凭据 */}
        <div className="af-conn__row">
          <input
            className="af-input" style={{ width: 260 }} type="password"
            placeholder="会话钥匙 sk-af-…（仅内存，不落存储）"
            data-testid="usage-key-input"
            value={keyInput}
            onChange={(e) => setKeyInput(e.target.value)}
          />
          <button type="button" className="af-btn" data-testid="usage-key-apply"
            onClick={() => void applyKey()} disabled={!keyInput.trim()}>
            应用钥匙
          </button>
          {key && (
            <button type="button" className="af-btn" data-testid="usage-key-clear" onClick={clearKey}>
              清除会话钥匙
            </button>
          )}
          <Badge tone={key ? "ok" : "neutral"}>{key ? "会话钥匙已设置" : "降级态（受限明细不可见）"}</Badge>
        </div>
      </Card>

      {/* C3（0.1.59）：成本核对（FR-20）——金额组进凭据门（裁决 ③）；
          display_enabled 仅控制台金额展示开关（C3-B）；提示不参与选路。 */}
      <Card
        title="成本核对（仅提示，不参与选路）"
        actions={
          <div className="af-seg" data-testid="usage-cost-window-seg" role="tablist" aria-label="成本窗口">
            {COST_WINDOWS.map((w) => (
              <button key={w.id} type="button" role="tab"
                aria-selected={costWin === w.id}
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
          {costsRestricted ? (
            <p className="af-sb__hint af-product__muted" data-testid="usage-costs-note">
              成本组明细（金额/阈值/状态）需钥匙——接入会话钥匙后可见；未定价等窗口级计数不受限。
            </p>
          ) : !costs?.display_enabled ? (
            <p className="af-sb__hint af-product__muted" data-testid="usage-costs-note">
              成本展示未开启（经 /admin/costs/budgets 设 display_enabled 后此处显示分币种金额与阈值状态；token 预警不受影响）。
            </p>
          ) : (
            <>
              <table className="af-table" data-testid="usage-cost-table">
                <thead>
                  <tr>
                    <th>供应方</th><th>币种</th><th>已估金额</th><th>已估笔数</th>
                    <th>状态</th><th>未知/缺价/未定价</th>
                  </tr>
                </thead>
                <tbody>
                  {(costs.by_currency ?? []).map((g, i) => (
                    <tr key={`${g.provider}/${g.currency ?? "none"}`}
                      data-testid={`usage-cost-row-${i}`}>
                      <td>{g.provider}</td>
                      <td>{g.currency ?? "（未定价）"}</td>
                      <td>{g.estimated_amount ?? "—"}</td>
                      <td>{g.estimated_count}</td>
                      <td><Badge tone={COST_STATUS[g.status].tone}>{COST_STATUS[g.status].label}</Badge></td>
                      <td>{g.unknown_count}/{g.missing_price_count}/{g.unpriced_count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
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
        <button type="button" className="af-btn" data-testid="quota-refresh" onClick={() => void refreshQuota()}>
          一键刷新
        </button>
      }>
        <div className="af-quota__grid" data-testid="quota-cards">
          {Object.entries(quotaQ.data?.providers ?? {}).map(([name, entry]) => (
            <div key={name} className="af-quota__card" data-testid={`quota-card-${name}`}>
              <span className="af-quota__title">{name}</span>
              {entry.probe != null && (
                <span>探针余额（依据=上游探针）：{typeof entry.probe === "object" ? JSON.stringify(entry.probe) : String(entry.probe)}</span>
              )}
              {(entry.accounts ?? []).map((a) => (
                <span key={a.account_id} className="af-num">
                  {a.account_id} {a.expired ? <Badge tone="crit">expired</Badge> : <Badge tone="ok">OAuth 有效</Badge>}
                  {a.window ? ` · 窗口（依据=OAuth 窗口视图）${JSON.stringify(a.window)}` : ""}
                </span>
              ))}
            </div>
          ))}
          {captures.map((c) => (
            <div key={`${c.provider}/${c.key}/${c.captured_at}`} className="af-quota__card">
              <span className="af-quota__title">{c.provider} · 头捕获 <Badge tone="warn">告警</Badge></span>
              <span className="af-num">{JSON.stringify(c.fields)}</span>
              <span className="af-sb__hint af-product__muted">{c.captured_at}</span>
            </div>
          ))}
          {Object.keys(quotaQ.data?.providers ?? {}).length === 0 && captures.length === 0 && (
            <p className="af-product__muted">暂无余量数据（探针/OAuth/头捕获均无样本；视图 60s TTL）。</p>
          )}
        </div>
      </Card>

      <div className="af-conn__row" style={{ justifyContent: "space-between" }}>
        <span data-testid="usage-phase">
          <Badge tone={usagePhase === "error" ? "crit" : usagePhase === "empty" ? "neutral" : "info"}>
            {USAGE_PHASE_TEXT[usagePhase]}
          </Badge>
        </span>
        <span className="af-sb__hint af-product__muted">
          余额为阈值/余量口径（依据=上游探针或 OAuth 窗口视图）——无单价依据，
          不折算实付金额。
        </span>
      </div>
      {usagePhase === "error" ? (
        <Card title="池聚合与模型分布">
          <p className="af-product__muted" role="alert" data-testid="usage-metrics-error">
            指标请求失败（/api/metrics）——请重试或检查网关。
          </p>
        </Card>
      ) : restricted ? (
        <Card title="池聚合与模型分布">
          <p className="af-product__muted" data-testid="usage-degraded">
            接入钥匙后可见——池聚合（by_pool）与物理模型分布（by_model）属受限明细：
            在上方输入会话钥匙（系统设置可签发 sk-af-*）即解锁。
          </p>
        </Card>
      ) : (
        <>
          {usagePhase === "empty" && (
            <p className="af-product__muted" data-testid="usage-empty-note">
              空数据：窗口内无请求（非权限问题——by_pool/by_model 明细在钥匙面照常可见）。
            </p>
          )}
          <Card title={<span data-testid="by-pool-title">模型池聚合性能（by_pool · 用户视角）</span>}>
            <div className="usage-scroll" tabIndex={0}><table className="af-table" data-testid="by-pool-table">
              <thead>
                <tr>
                  <th>池</th><th>总请求</th><th>成功率</th><th>主力直达</th><th>自动兜底</th>
                  <th>p50 / p95</th><th>TTFT p50</th><th>Tokens 入/出</th>
                </tr>
              </thead>
              <tbody>
                {(metrics?.by_pool ?? []).map((p) => (
                  <PoolRow key={p.pool} row={p} />
                ))}
                {(metrics?.by_pool?.length ?? 0) === 0 && (
                  <tr><td colSpan={8}>窗口内无池路由请求（{metrics?.by_pool_note ?? "口径：仅 pool_summary 在场行"}）。</td></tr>
                )}
              </tbody>
            </table></div>
          </Card>

          <Card title={<span data-testid="by-model-title">物理模型用量（by_model · 模型本身）</span>}>
            <div className="usage-scroll" tabIndex={0}><table className="af-table" data-testid="by-model-table">
              <thead>
                <tr>
                  <th>模型（物理落点）</th><th>调用</th><th>错误</th>
                  <th>Tokens 入/缓存/出</th><th>p50 / p95</th><th>TTFT p50</th>
                </tr>
              </thead>
              <tbody>
                {(metrics?.by_model ?? []).map((m) => (
                  <tr key={m.model}>
                    <td>{m.model}</td>
                    <td className="af-num">{m.requests}</td>
                    <td className="af-num">{m.errors}</td>
                    <td className="af-num">{m.tokens_in} / {m.tokens_in_cached} / {m.tokens_out}</td>
                    <td className="af-num">{fmtMs(m.duration_p50_ms)} / {fmtMs(m.duration_p95_ms)}</td>
                    <td className="af-num">{fmtMs(m.ttft_p50_ms)}</td>
                  </tr>
                ))}
                {(metrics?.by_model?.length ?? 0) === 0 && (
                  <tr><td colSpan={6}>窗口内无模型调用。</td></tr>
                )}
              </tbody>
            </table></div>
          </Card>
        </>
      )}

      <Card title="最近请求（展开看池路由轨迹）">
        <SourceBadge source="history" at={requests[0]?.ts ?? null} />
        {/* W2-1（FR-22）：实际尝试区 outcome 筛选段控（URL 可分享；
            清除筛选=回 all 并从地址移除键，:41/:42 纪律）。 */}
        <div className="af-conn__row" data-testid="usage-outcome-seg"
             role="tablist" aria-label="结果筛选">
          {(["all", "failed"] as const).map((o) => (
            <button key={o} type="button" role="tab"
              aria-selected={outcomeFilter === o}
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
          <p className="af-product__muted" data-testid="requests-degraded">
            行骨架计数面（ts/route/status/耗时/tokens）——逐跳轨迹与身份列接入钥匙后可见。
          </p>
        )}
        <div className="usage-scroll" tabIndex={0}><table className="af-table" data-testid="requests-table">
          <thead>
            <tr><th></th><th>时间</th><th>路由</th><th>状态</th><th>耗时</th><th>TTFT</th><th>Tokens 入/出</th><th>物理模型（落点）</th><th>方向</th></tr>
          </thead>
          <tbody>
            {requests.map((r, i) => (
              <FragmentRow
                key={`${r.ts}-${i}`}
                index={i}
                row={r}
                currentRevision={poolsMetaQ.data?.revision ?? null}
                expanded={expanded === i}
                onToggle={() => setExpanded((e) => (e === i ? null : i))}
              />
            ))}
            {requests.length === 0 && <tr><td colSpan={9}>窗口内暂无请求。</td></tr>}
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
          {(anomaliesQ.data ?? []).length === 0 && <p className="af-product__muted">近期无异常事件。</p>}
        </div>
      </Card>
    </div>
  );
}

function fmtMs(v: number | null | undefined): string {
  return v == null ? "—" : `${Math.round(v)}ms`;
}

function PoolRow({ row }: { row: PoolUsageRow }) {
  return (
    <tr>
      <td>{row.pool}</td>
      <td className="af-num">{row.requests}</td>
      <td className="af-num">{Math.round(row.success_rate * 100)}%</td>
      <td className="af-num">{row.primary_direct}</td>
      <td className="af-num">{row.fallbacks}</td>
      <td className="af-num">{fmtMs(row.duration_p50_ms)} / {fmtMs(row.duration_p95_ms)}</td>
      <td className="af-num">{fmtMs(row.ttft_p50_ms)}</td>
      <td className="af-num">{row.tokens_in} / {row.tokens_out}</td>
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

function FragmentRow({ index, row, currentRevision, expanded, onToggle }: {
  index: number;
  row: RequestRow;
  currentRevision: number | null;
  expanded: boolean;
  onToggle: () => void;
}) {
  const ps = row.pool_summary;
  const revisionChanged = ps?.config_revision != null
    && currentRevision != null && ps.config_revision !== currentRevision;
  return useMemo(() => (
    <>
      <tr>
        <td>
          {ps && (
            <button type="button" className="af-fold__toggle" data-testid={`request-row-expand-${index}`}
              aria-expanded={expanded} onClick={onToggle}>
              {expanded ? "▾" : "▸"}
            </button>
          )}
        </td>
        <td className="af-num">{row.ts}</td>
        <td>{row.route}</td>
        <td className="af-num">{row.status}</td>
        <td className="af-num">{fmtMs(row.duration_ms)}</td>
        <td className="af-num">{fmtMs(row.ttft_ms)}</td>
        <td className="af-num">{row.tokens_in ?? "—"} / {row.tokens_out ?? "—"}</td>
        <td>{row.model ?? "—"}</td>
        <td>{row.direction ?? "—"}</td>
      </tr>
      {expanded && ps && (
        <tr>
          <td colSpan={7}>
            <div className="af-product__output" data-testid={`request-trajectory-${index}`}>
              {`关联号 #${row.id ?? HISTORY_NA} · 池 ${ps.pool ?? "—"} · outcome=${ps.outcome ?? "—"}`
                + ` · 当时代次 ${ps.config_revision ?? HISTORY_NA}`
                + (revisionChanged ? `（当前 ${currentRevision}，配置已变化）` : "")
                + ` · 尝试 ${ps.attempt_count ?? 0}（重试 ${ps.retry_count ?? 0}/兜底 ${ps.fallback_count ?? 0}）`
                + ` · 总耗时 ${fmtOrNa(ps.total_elapsed_ms)}`
                + ` · 等待合计 ${fmtOrNa(ps.retry_wait_ms)}`
                + (ps.truncated
                  ? ` · 轨迹已截断（记录前 ${ps.attempts_total ?? "?"} 跳，显示前 ${ps.attempts?.length ?? 0} 跳）`
                  : "") + "\n"}
              <span>候选顺序（当时）：
                {(ps.candidate_order ?? []).length
                  ? (ps.candidate_order ?? []).map((o, i) => o && (
                    <span key={i} data-testid={`request-cand-${index}-${i}`}>
                      {`${o.candidate_id ?? "—"}=${DISPOSITION_LABELS[o.disposition ?? ""] ?? o.disposition ?? HISTORY_NA}${o.reason ? `(${o.reason})` : ""} `}
                    </span>
                  ))
                  : HISTORY_NA}
              </span>
              {(ps.attempts ?? []).map((a, i) => a && (
                <span key={i}>
                  {`#${a.ordinal ?? i + 1} ${a.candidate_id ?? "—"} route=${a.route ?? "—"}`
                    + ` status=${a.status ?? "—"} ${a.ok ? "ok" : "fail"}`
                    + `${a.committed ? " [committed]" : ""} ${fmtMs(a.duration_ms ?? null)}`
                    + ` 等待=${fmtOrNa(a.wait_ms)}`
                    + ` 切换=${a.switch ? (SWITCH_LABELS[a.switch] ?? a.switch) : HISTORY_NA}\n`}
                </span>
              ))}
            </div>
          </td>
        </tr>
      )}
    </>
  ), [index, row, currentRevision, expanded, onToggle, ps, revisionChanged]);
}

async function apiGet<T>(path: string, init?: { method?: string }): Promise<{ data: T }> {
  const res = await fetch(path, { method: init?.method ?? "GET" });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`API ${res.status}: ${text.slice(0, 200) || res.statusText}`);
  }
  return { data: (await res.json()) as T };
}

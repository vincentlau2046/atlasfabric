import { useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/atlasfabric";
import {
  fetchDevicePower,
  fetchMonitorReport,
  type DevicePowerResponse,
  type MonitorReportAgentRow,
  type MonitorReportModelRow,
  type MonitorReportResponse,
  type UsageWindow,
} from "../../api/usage";
import "./usage.css";

/* P2 槽位6 — 用量页岛（legacy usage.js D2 契约逐一延续）：
 * - 一个报告窗口驱动整页：/api/monitor-report + /api/device_power 两路都
 *   落定才渲染（settle 语义）；report 失败 → 整页失效（I2：上一窗口数据
 *   不挂新窗口名下，电费/云费同步失效）；power 失败单独降级（同覆盖不足
 *   渲染，不拖垮整页）；无周期轮询，刷新 = 激活/切窗/认领成功/重试；
 * - M1 同窗在途去重（30s 兜底）+ seq 迟到响应丢弃 + 离页守卫；切窗先清
 *   数据（在途期不得把旧窗口数字挂在新窗口标签下）；
 * - KPI 语义：无计价证据 → 「未计价」不冒认 ¥0；partial → 下界标注；
 *   cache_share 分母无数据 → 「暂无数据」不画 0%；加载态 → 「—」占位；
 * - 趋势：本地 #2563eb / 云 #b45309（IFCharts 调色板固定序，dark/light 同
 *   hex），堆叠柱；unknown 不入图，另作覆盖说明；7d 4 桶/组合成日图、
 *   30d 桶已是 24h 日粒度（等分合成，不冒称本地自然日）；
 * - 模型分解：location=unknown 不进表（2026-11-29 裁决）；客户端分解：
 *   unknown=待认领（识别按钮只带 data-claim="unknown"——认领流 document
 *   级委托与 iff-agents-changed 派发由在役 legacy monitor.js 承载），
 *   unidentified=历史（只标注，宁缺毋错）；认领成功 → 强制重取；
 * - 电费卡：设备功耗估算（非整机电费）；来源/聚合覆盖区间披露（与所选
 *   报告窗口系统性错位）；缺测桶如实标注；云费（报告窗口）与电费（聚合
 *   区间）单列来源，不求和不伪造完整合计。 */

const WINDOWS: UsageWindow[] = ["1h", "24h", "7d", "30d"];
const WIN_GRAN: Record<UsageWindow, "hour" | "day" | "week" | "month"> = {
  "1h": "hour", "24h": "day", "7d": "week", "30d": "month",
};
const WIN_LABEL: Record<UsageWindow, string> = {
  "1h": "近 1 小时", "24h": "近 24 小时", "7d": "近 7 天", "30d": "近 30 天",
};
const GRAN_LABEL: Record<string, string> = { hour: "小时", day: "天", week: "周", month: "月" };
/* device_power 各 gran 的实际聚合覆盖区间（power_stats/bucketing 契约），
 * 与所选报告窗口系统性错位——金额旁必须披露，否则不可核对 */
const GRAN_COVER: Record<string, string> = {
  hour: "近 24 小时", day: "近 30 天", week: "近 91 天（13 周）", month: "自最早采样起",
};
/* IFCharts 调色板固定序 [0]=蓝 [1]=琥珀（dark/light 同 hex，charts.js v7.0）。
 * 显式取值钉住「本地/云用指定蓝/琥珀」，颜色跟随实体不跟随排序。 */
const COLOR_LOCAL = "#2563eb";
const COLOR_CLOUD = "#b45309";
const M1_DEDUPE_MS = 30000;

function fmtNum(n: number | null | undefined): string {
  if (n == null || Number.isNaN(Number(n))) return "0";
  return Number(n).toLocaleString("en-US");
}
function fmtYuan(n: number | null | undefined): string | null {
  if (n == null || !Number.isFinite(Number(n))) return null;
  const v = Number(n);
  // 极小成本保留 6 位（0.0002 → ¥0.000200），否则两位
  return "¥" + (v > 0 && v < 0.01 ? v.toFixed(6) : v.toFixed(2));
}
function fmtPct(x: number | null | undefined): string | null {
  if (x == null || Number.isNaN(Number(x))) return null;
  return (Number(x) * 100).toFixed(1) + "%";
}
function fmtMs(v: number | null | undefined): string {
  return v == null || Number.isNaN(Number(v)) ? "—" : Math.round(Number(v)) + "ms";
}
function p2(n: number): string {
  return (n < 10 ? "0" : "") + n;
}
function dayLabel(ts: number | null | undefined): string {
  const d = new Date(Number(ts) * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  return p2(d.getMonth() + 1) + "-" + p2(d.getDate());
}
function timeLabel(ts: number | null | undefined, win: UsageWindow): string {
  const d = new Date(Number(ts) * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  // 终审 I3：30d 桶 = 24h 粒度，时刻全部相同 → 必须用日期标签
  return win === "30d" ? `${p2(d.getMonth() + 1)}-${p2(d.getDate())}`
    : win === "1h" ? `${p2(d.getHours())}:${p2(d.getMinutes())}`
      : `${p2(d.getHours())}:00`;
}

interface TrendGroup { label: string; local: number; cloud: number; unknown: number }

function buildTrend(report: MonitorReportResponse | null, win: UsageWindow): {
  groups: TrendGroup[]; unkReq: number; unkTok: number;
} {
  const groups: TrendGroup[] = [];
  let unkReq = 0;
  let unkTok = 0;
  // 形状偏离防御（legacy 同款）：版本错位的 200 可能缺子桶/字段——按
  // Partial 读、缺视为 0，不让一次坏响应把整岛 React 卸载成白页。
  type Side = Partial<MonitorReportResponse["series"][number]>;
  const series = (report?.series ?? []) as Side[];
  const acc = (b: Side | undefined) => {
    unkReq += b?.unknown?.requests ?? 0;
    unkTok += b?.unknown?.tokens_in ?? 0;
    return { lo: b?.local?.requests ?? 0, cl: b?.cloud?.requests ?? 0, uk: b?.unknown?.requests ?? 0 };
  };
  if (win === "7d") {
    for (let i = 0; i < series.length; i += 4) {
      const grp = series.slice(i, i + 4);
      let lr = 0, cr = 0, ur = 0;
      for (const g of grp) {
        const v = acc(g);
        lr += v.lo; cr += v.cl; ur += v.uk;
      }
      groups.push({ label: dayLabel(grp[0]?.bucket_start), local: lr, cloud: cr, unknown: ur });
    }
  } else {
    for (const b of series) {
      const v = acc(b);
      groups.push({
        label: timeLabel(b?.bucket_start, win),
        local: v.lo, cloud: v.cl, unknown: v.uk,
      });
    }
  }
  return { groups, unkReq, unkTok };
}

/* 堆叠柱趋势图（自包含 SVG，替代 legacy IFCharts/echarts——岛 bundle 不依赖
 * 全局图表库）。本地/云堆叠、柱宽 70%、Y 网格 + 轴名、X 标签抽样、悬停
 * 逐桶读数（分桶读数 details 表为可访问数据表）。颜色固定 hex。 */
function TrendChart({ groups }: { groups: TrendGroup[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 220;
  const M = { left: 44, right: 12, top: 24, bottom: 26 };
  const max = Math.max(1, ...groups.map((g) => g.local + g.cloud));
  const iw = W - M.left - M.right;
  const ih = H - M.top - M.bottom;
  const slot = groups.length ? iw / groups.length : iw;
  const barW = slot * 0.7;
  const yTicks = 4;
  const labelEvery = Math.max(1, Math.ceil(groups.length / 10));
  return (
    <div className="af-use__chartwrap">
      <svg id="af-use-trend-chart" className="af-use__chart" viewBox={`0 0 ${W} ${H}`}
        role="img" aria-label="请求趋势堆叠图（本地/云端）">
        {Array.from({ length: yTicks + 1 }, (_, i) => {
          const v = (max / yTicks) * (yTicks - i);
          const y = M.top + (ih / yTicks) * i;
          return (
            <g key={i}>
              <line x1={M.left} x2={W - M.right} y1={y} y2={y} className="af-use__grid" />
              <text x={M.left - 6} y={y + 3} textAnchor="end" className="af-use__tick">{fmtNum(Math.round(v))}</text>
            </g>
          );
        })}
        <text x={M.left - 6} y={M.top - 8} textAnchor="end" className="af-use__tick">请求</text>
        {groups.map((g, i) => {
          const x = M.left + slot * i + (slot - barW) / 2;
          const hL = ih * (g.local / max);
          const hC = ih * (g.cloud / max);
          const yC = M.top + ih - hL - hC;
          const yL = M.top + ih - hL;
          const showLabel = groups.length <= 10 || i % labelEvery === 0;
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={M.left + slot * i} y={M.top} width={slot} height={ih} className="af-use__hit" />
              {g.local > 0 && (
                <rect data-series="local" x={x} y={yL} width={barW} height={hL} fill={COLOR_LOCAL} rx={1}>
                  <title>{`${g.label} · 本地 ${fmtNum(g.local)}`}</title>
                </rect>
              )}
              {g.cloud > 0 && (
                <rect data-series="cloud" x={x} y={yC} width={barW} height={hC} fill={COLOR_CLOUD} rx={1}>
                  <title>{`${g.label} · 云端 ${fmtNum(g.cloud)}`}</title>
                </rect>
              )}
              {showLabel && (
                <text x={M.left + slot * i + slot / 2} y={H - 8} textAnchor="middle" className="af-use__tick">
                  {g.label}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {hover != null && groups[hover] && (
        <div className="af-use__tooltip" role="status">
          {groups[hover].label} · 本地 {fmtNum(groups[hover].local)} · 云端 {fmtNum(groups[hover].cloud)}
        </div>
      )}
      <div className="af-use__legend" aria-hidden="true">
        <span><i style={{ background: COLOR_LOCAL }} /> 本地</span>
        <span><i style={{ background: COLOR_CLOUD }} /> 云端</span>
      </div>
    </div>
  );
}

function Skeleton() {
  return (
    <div className="af-use__skeleton">
      <div /><div />
    </div>
  );
}

export function UsagePanel({ active = true, activeSeq = 0 }: {
  active?: boolean;
  /** 岛侧 tab_active/tabRenderer 事件序号——激活即重取（legacy syncVisibility）。 */
  activeSeq?: number;
}) {
  const [win, setWin] = useState<UsageWindow>("24h");
  const [report, setReport] = useState<MonitorReportResponse | null>(null);
  const [power, setPower] = useState<DevicePowerResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seqRef = useRef(0);
  const pendingRef = useRef<{ win: UsageWindow; at: number } | null>(null);
  const activeRef = useRef(active);
  activeRef.current = active;
  const winRef = useRef(win);
  winRef.current = win;

  function fetchAll(force = false, targetWin?: UsageWindow) {
    // targetWin：切窗路径显式传入——setWin 后 render 前的闭包里 winRef 仍是
    // 旧窗口，靠 ref 对齐会竞态重取旧窗（seq/去重全错位）。
    const curWin = targetWin ?? winRef.current;
    // M1：装载回放 + 显式触发会让同一窗口并发两次取数；在途即复用（30s
    // 兜底）。force=事件驱动的语义刷新（认领成功）：在途报告是认领前快照。
    if (!force && pendingRef.current && pendingRef.current.win === curWin &&
        Date.now() - pendingRef.current.at < M1_DEDUPE_MS) return;
    pendingRef.current = { win: curWin, at: Date.now() };
    const seq = ++seqRef.current;
    let gotReport: MonitorReportResponse | null | undefined;
    let gotPower: DevicePowerResponse | null | undefined;
    const settle = () => {
      if (gotReport === undefined || gotPower === undefined) return;
      if (seq === seqRef.current) pendingRef.current = null;
      if (seq !== seqRef.current || !activeRef.current) return;   // 迟到/离页：整组丢弃
      if (gotReport == null) {
        setError("读取失败 — 用量报告暂不可取");
        // 终审 I2：旧窗口数据整体失效——不把上一窗口的趋势/金额挂到新窗口
        // 名下；成功抵达的功耗响应同样不展示（整页窗口驱动，半新半旧比空更糟）
        setReport(null);
        setPower(null);
      } else {
        setError(null);
        setReport(gotReport);
        setPower(gotPower);   // 功耗失败降级为不可用态，不拖垮整页
      }
    };
    fetchMonitorReport(curWin).then(
      (d) => { gotReport = d; settle(); },
      () => { gotReport = null; settle(); },
    );
    fetchDevicePower(WIN_GRAN[curWin]).then(
      (d) => { gotPower = d; settle(); },
      () => { gotPower = null; settle(); },
    );
  }

  // 初始：激活才取（legacy isActive() → fetchAll()）
  useEffect(() => {
    if (active) fetchAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // 激活/回页即取（无轮询；去重由 M1 语义承担）；离页不动
  useEffect(() => {
    if (activeSeq > 0 && active) fetchAll();
  }, [activeSeq, active]);
  // 认领/删除成功（legacy monitor.js 派发）→ 报告强制重取（绕过 M1 去重）
  useEffect(() => {
    const onAgents = () => { if (activeRef.current) fetchAll(true); };
    window.addEventListener("iff-agents-changed", onAgents);
    return () => window.removeEventListener("iff-agents-changed", onAgents);
  }, []);

  function switchWindow(w: UsageWindow) {
    if (w === win) return;
    // I2：在途期不得把旧窗口数字挂在新窗口标签下——先清数据画加载态；
    // winRef 立即对齐 + 目标窗显式下传（见 fetchAll 注）。
    winRef.current = w;
    setWin(w);
    setReport(null);
    setPower(null);
    setError(null);
    fetchAll(false, w);
  }

  const loading = !report && !error;
  const t = report?.totals ?? null;
  // 形状偏离防御：coverage 缺失时按缺省渲染（meta 0 行、无截断横幅），
  // 不抛错卸岛（legacy `_report.coverage && ...` 同款）
  const cov = report ? report.coverage : undefined;
  const cost = t ? fmtYuan(t.cost_estimate) : null;
  const cache = t ? fmtPct(t.cache_share) : null;
  const { groups, unkReq, unkTok } = buildTrend(report, win);
  const hasBuckets = !!report && !error && groups.length > 0;

  return (
    <>
      <Card title="用量总览">
        <div className="af-use__winrow">
          <div className="af-use__seg" role="group" aria-label="统计窗口">
            {WINDOWS.map((w) => (
              <button key={w} type="button"
                className={`af-use__segbtn${w === win ? " af-use__segbtn--on" : ""}`}
                aria-pressed={w === win}
                onClick={() => switchWindow(w)}>
                {w === "1h" ? "1 小时" : w === "24h" ? "24 小时" : w === "7d" ? "7 天" : "30 天"}
              </button>
            ))}
          </div>
          <span className="af-use__meta" id="af-use-meta">
            {error ? (
              <>
                <span className="af-use__bad">{error}</span>{" "}
                <Button variant="ghost" onClick={() => fetchAll()}>重试</Button>
              </>
            ) : loading ? `${WIN_LABEL[win]} · 正在读取…`
              : `${WIN_LABEL[win]} · 请求 ${fmtNum(cov?.rows_scanned)} 行 · 报告 ` +
                new Date((report?.collected_at ?? 0) * 1000).toLocaleTimeString("zh-CN", { hour12: false })}
          </span>
        </div>
        {cov?.truncated && (
          <p className="af-use__bad af-use__trunc">
            报告不完整：达到扫描安全上限，统计可能少于实际（如实标注，不冒认完整）
          </p>
        )}
        <dl className="af-use__kpis" aria-label="本窗口用量摘要">
          <div>
            <dt>请求数</dt>
            <dd className="af-use__kpival" data-kpi="req">
              {t ? <>{fmtNum(t.requests)} <span className="af-use__sub">成功率 {t.success_rate != null ? (Number(t.success_rate) * 100).toFixed(1) + "%" : "—"}</span></> : "—"}
            </dd>
          </div>
          <div>
            <dt>Tokens</dt>
            <dd className="af-use__kpival" data-kpi="tok">
              {t ? <>{fmtNum(t.tokens_in)} <span className="af-use__sub">/ out {fmtNum(t.tokens_out)} · cached {fmtNum(t.tokens_in_cached)}</span></> : "—"}
            </dd>
          </div>
          <div>
            <dt>估算成本</dt>
            <dd className="af-use__kpival" data-kpi="cost">
              {t
                ? (cost != null
                  ? <>{cost}{t.cost_coverage === "partial" && <span className="af-use__badge af-use__badge--warn">部分未计价 · 下界</span>}</>
                  : <span className="af-use__badge af-use__badge--warn">未计价</span>)
                : "—"}
            </dd>
          </div>
          <div>
            <dt>KV 前缀缓存命中</dt>
            <dd className="af-use__kpival" data-kpi="cache">
              {t
                ? (cache != null
                  ? <>{cache} <span className="af-use__sub">{fmtNum(t.tokens_in_cached)} / {fmtNum(t.tokens_in)} tokens</span></>
                  : "暂无数据")
                : "—"}
            </dd>
            <dd className="af-use__sub">KV 前缀缓存命中 token 份额 · 非响应缓存命中率</dd>
          </div>
        </dl>
      </Card>

      <Card title="请求趋势" actions={<span className="af-use__sub">本地 / 云端 · 报告桶</span>}>
        <div className="af-use__chartwrap">
          {!error && report && groups.length > 0 && <TrendChart groups={groups} />}
          {!error && report && (t?.requests ?? 0) === 0 && (
            <div className="af-use__empty">窗口内暂无请求</div>
          )}
        </div>
        {error ? null : report && unkReq > 0 ? (
          <p className="af-use__sub">
            另有 <b>{fmtNum(unkReq)}</b> 请求（{fmtNum(unkTok)} tokens）路由未知，未计入图——可在请求页按「状态/模型」排查 route 缺失行
          </p>
        ) : null}
        {hasBuckets && (
          <details className="af-use__details">
            <summary>查看分桶读数</summary>
            <div role="region" tabIndex={0} aria-label="请求趋势分桶读数">
              <table className="af-use__tbl">
                <caption>每个报告桶的请求数</caption>
                <thead><tr><th scope="col">窗口</th><th scope="col" className="af-use__num">本地</th><th scope="col" className="af-use__num">云端</th><th scope="col" className="af-use__num">归属未知</th></tr></thead>
                <tbody id="af-use-trend-rows">
                  {groups.map((g, i) => (
                    <tr key={i}>
                      <th scope="row">{g.label}</th>
                      <td className="af-use__num">{fmtNum(g.local)}</td>
                      <td className="af-use__num">{fmtNum(g.cloud)}</td>
                      <td className="af-use__num">{fmtNum(g.unknown)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </Card>

      <Card title="模型分解" actions={<span className="af-use__sub">按实际目标归集；份额按输入 Tokens</span>}>
        {/* 错误只在 meta 行报（legacy 同款）；卡内呈现中性空态，避免错误文案
            重复出现让断言/读屏失焦。 */}
        {error ? (
          <div className="af-use__empty">—</div>
        ) : !report ? (
          <Skeleton />
        ) : (
          <ModelTable report={report} />
        )}
      </Card>

      <Card title="客户端分解" actions={<span className="af-use__sub">未识别客户端可认领</span>}>
        {error ? (
          <div className="af-use__empty">—</div>
        ) : !report ? (
          <Skeleton />
        ) : (
          <AgentTable agents={report.agents} />
        )}
      </Card>

      <Card title="设备电费估算" actions={<span className="af-use__sub" id="af-use-power-sub">
        {/* 电价 sub 仅覆盖可用时展示（legacy usage.js:466 有价即示——岛侧
            有意偏差：覆盖不足旁挂电价易被误读为有效计费；CHANGELOG 已记） */}
        {power && power.available && power.price_yuan_per_kwh != null ? `¥${power.price_yuan_per_kwh}/度` : ""}
      </span>}>
        <PowerCard report={report} power={power} error={error} loading={loading} win={win} />
      </Card>
    </>
  );
}

function ModelTable({ report }: { report: MonitorReportResponse }) {
  // 2026-11-29 用户裁决：池逻辑名（fabric-*）与未知路由不进模型分解
  const models = (report.models ?? []).filter((m: MonitorReportModelRow) => m.location !== "unknown");
  if (!models.length) return <div className="af-use__empty">窗口内暂无模型用量</div>;
  const totalIn = report.totals?.tokens_in ?? 0;
  return (
    <div className="af-use__tblwrap" tabIndex={0} role="region" aria-label="模型分解表">
      <table className="af-use__tbl">
        <thead><tr>
          <th scope="col">模型 / 位置</th><th scope="col" className="af-use__num">份额</th>
          <th scope="col" className="af-use__num">Tokens in/out</th><th scope="col" className="af-use__num">请求</th>
          <th scope="col" className="af-use__num">估算成本</th><th scope="col" className="af-use__num">TTFT P50</th>
          <th scope="col" className="af-use__num">P95</th>
        </tr></thead>
        <tbody>
          {models.map((m, i) => {
            const share = (totalIn > 0 && m.tokens_in != null) ? fmtPct(m.tokens_in / totalIn) : "—";
            const pos = m.location === "local" ? "本地"
              : m.location === "cloud" ? `云端 · ${m.provider || "—"}` : "未知路由";
            const cost = m.cost_estimate != null
              ? `${fmtYuan(m.cost_estimate)}${m.cost_coverage === "partial" ? "（下界）" : ""}`
              : "未计价";
            return (
              <tr key={i}>
                <td>
                  <span className="af-use__mono">{m.model || "—"}</span>
                  <span className="af-use__sub">{pos}</span>
                </td>
                <td className="af-use__num">{share}</td>
                <td className="af-use__num">{fmtNum(m.tokens_in)} / {fmtNum(m.tokens_out)}</td>
                <td className="af-use__num">{fmtNum(m.requests)}</td>
                <td className="af-use__num">{cost}</td>
                <td className="af-use__num">{fmtMs(m.p50_ttft_ms)}</td>
                <td className="af-use__num">{fmtMs(m.p95_ttft_ms)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function AgentTable({ agents }: { agents: MonitorReportAgentRow[] }) {
  if (!agents.length) {
    return <div className="af-use__empty">窗口内暂无客户端数据——经代理发起请求后在此统计</div>;
  }
  return (
    <div className="af-use__tblwrap">
      <table className="af-use__tbl">
        <thead><tr>
          <th>客户端</th><th className="af-use__num">请求</th>
          <th className="af-use__num">Tokens in/out</th><th className="af-use__num">KV 份额</th>
          <th className="af-use__num">估算成本</th><th></th>
        </tr></thead>
        <tbody>
          {agents.map((a, i) => {
            // 终审 I1：未识别两键分流——"unknown"（分类器未命中，生产键）可认领
            // （monitor.js 专用分支预填 unassigned 真 UA）；"unidentified"（agent
            // 空串历史/漏点行，无可靠信号）只标注不出按钮，宁缺毋错。
            const isUnk = a.agent === "unidentified" || a.agent === "unknown";
            const isClaimable = a.agent === "unknown";
            const cost = a.cost_estimate != null
              ? `${fmtYuan(a.cost_estimate)}${a.cost_coverage === "partial" ? "（下界）" : ""}`
              : "未计价";
            const cache = a.cache_share != null ? fmtPct(a.cache_share) : "—";
            return (
              <tr key={i} className={isUnk ? "af-use__unkrow" : undefined}>
                <td>
                  {isUnk
                    ? <>未识别 <span className="af-use__unktag">{isClaimable ? "待认领" : "历史"}</span></>
                    : a.agent}
                </td>
                <td className="af-use__num">{fmtNum(a.requests)}</td>
                <td className="af-use__num">{fmtNum(a.tokens_in)} / {fmtNum(a.tokens_out)}</td>
                <td className="af-use__num">{cache}</td>
                <td className="af-use__num">{cost}</td>
                <td>
                  {isClaimable && (
                    // 认领流：legacy monitor.js 的 document 级 data-claim 委托
                    // 仍在役（跨岛换装可达），点击由它开弹窗；成功派发
                    // iff-agents-changed → 本面板强制重取。
                    <button type="button" className="af-use__minibtn" data-claim="unknown" title="识别/认领">识别</button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function PowerCard({ report, power, error, loading, win }: {
  report: MonitorReportResponse | null;
  power: DevicePowerResponse | null;
  error: string | null;
  loading: boolean;
  win: UsageWindow;
}) {
  if (loading) {
    // I2/M4：首报/切窗在途 → 加载态，不得声称「功耗不可用/覆盖不足」
    return (
      <>
        <div className="af-use__powerhero af-use__mono">—</div>
        <p className="af-use__sub">正在读取…</p>
      </>
    );
  }
  if (error) {
    // 终审 I2：取数失败 → 电费/云费整体失效，不保留上一窗口金额错挂窗口
    return (
      <>
        <div className="af-use__powerhero af-use__mono">—</div>
        <p className="af-use__bad">取数失败 — 电费未更新（窗口数据已失效）</p>
        <p className="af-use__bad">取数失败 — 云费未更新</p>
      </>
    );
  }
  const p = power;
  const missing = p?.available
    ? (p.buckets ?? []).filter((b) => b.avg_w == null).length
    : 0;
  // 云费（报告窗口）与电费（device_power 聚合区间）单列来源，不求和
  const ct = report?.totals ?? null;
  const costHtml = !report
    ? "—"
    : ct?.cost_estimate != null
      ? <>{fmtYuan(ct.cost_estimate)}{ct.cost_coverage === "partial" && "（部分未计价，下界）"}</>
      : <span className="af-use__badge af-use__badge--warn">未计价</span>;
  return (
    <>
      <div className="af-use__powerhero af-use__mono">
        {(p?.available && p.totals && p.totals.yuan != null)
          ? <>{fmtYuan(p.totals.yuan)} <span className="af-use__sub">{fmtNum(p.totals.kwh)} 度 · 平均 {p.totals.avg_w != null ? p.totals.avg_w + "W" : "—"}</span></>
          : "—"}
      </div>
      <p className="af-use__sub" id="af-use-cloudcost">
        云费（{WIN_LABEL[win]}报告）：{costHtml} · 电费见上（聚合区间与报告窗口可不同，不与云费求和）
      </p>
      {p?.available ? (
        <p className="af-use__sub">
          来源：/api/device_power · GPU 板卡功耗估算（非整机电费）· 按{GRAN_LABEL[p.gran] || p.gran || "—"}聚合 · 覆盖
          {GRAN_COVER[p.gran] || "未知区间"}
          （≠ 所选{WIN_LABEL[win]}窗口）
          {missing > 0 && <> · <span className="af-use__bad">缺测 {missing} 桶</span></>}
        </p>
      ) : (
        <>
          <p className="af-use__bad">功耗数据暂不可用（覆盖不足）</p>
          <p className="af-use__sub">——采样每 60s 进行，覆盖不足时不计入合计，不把缺测当免费</p>
        </>
      )}
    </>
  );
}

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Card } from "@atlaswork/atlasfabric";
import { ApiError } from "../../api/client";
import {
  fetchAnomalies,
  type AnomalyEvent,
  type AnomalySeverity,
} from "../../api/anomalies";
import "./anomaly.css";

/* P2 槽位1 — anomaly 岛（legacy anomaly.js 行为契约逐一延续）：
 * - 服务端过滤（category/severity → query 参数，减小载荷）；
 * - 严重度摘要 tile：当前（服务端过滤后）事件分布；点击 = 应用/取消该严重度过滤；
 * - 全文搜索：客户端 ~200ms debounce，匹配 message/model/category；
 * - 防御性 ts 降序（服务端已倒序，客户端不信任顺序）；
 * - 严重度图标 + 文字标签双编码（不得仅用颜色表达）；critical 行整行 tint；
 * - 双空态：无匹配事件（有数据被滤空）≠ 暂无异常事件（真的没有）。
 */

const SEVERITIES: AnomalySeverity[] = ["critical", "error", "warning", "info"];

/** 失败行文案：透传服务端 error 字段（legacy anomaly.js 同款），非原始 JSON body。 */
function serverErrorText(err: unknown): string {
  if (!(err instanceof ApiError)) return String(err);
  const stripped = err.message.replace(/^API \d+:\s*/, "");
  try {
    const parsed: unknown = JSON.parse(err.body ?? stripped);
    const msg = (parsed as { error?: unknown }).error;
    if (typeof msg === "string" && msg) return msg;
  } catch { /* 非 JSON body：保留去前缀原文 */ }
  return stripped;
}

function SevIcon({ sev }: { sev: AnomalySeverity }) {
  // 零 emoji：SVG 图标（alert/bolt/message，legacy UI.icon 同形）
  if (sev === "warning") {
    return (
      <svg className="af-anom__sev-icon" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
        <path d="M9 1 2 13h4l1 2 6-12H9zM8 5v4M8 10.5v.5" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
      </svg>
    );
  }
  if (sev === "info") {
    return (
      <svg className="af-anom__sev-icon" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
        <path d="M2 3h12v8H6l-3 3V3z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
      </svg>
    );
  }
  return (
    <svg className="af-anom__sev-icon" viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
      <path d="M8 2 1.5 13h13L8 2z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
      <path d="M8 6.5v3M8 11v.5" stroke="currentColor" strokeWidth="1.4" />
    </svg>
  );
}

/** epoch 秒（浮点）→ MM-DD HH:MM:SS 本地时间（等宽 + tabular-nums，不随 locale 漂移）。 */
export function fmtTs(ts: number | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  const p = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/** 200ms debounce（legacy onSearchInput 同间隔）。 */
function useDebouncedValue<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

function matchesSearch(e: AnomalyEvent, q: string): boolean {
  const hay = `${e.message || ""} ${e.model || ""} ${e.category || ""}`.toLowerCase();
  return hay.includes(q);
}

export function AnomalyPanel() {
  const [category, setCategory] = useState("");
  const [severity, setSeverity] = useState("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 200);

  const query = useQuery({
    queryKey: ["anomalies", category, severity],
    queryFn: () => fetchAnomalies({ category, severity }),
  });

  const events = useMemo(() => {
    const list = query.data?.events ?? [];
    // 防御性：按 ts 降序（最新在上；不信任服务端顺序）
    return list.slice().sort((a, b) => (Number(b.ts) || 0) - (Number(a.ts) || 0));
  }, [query.data]);

  const q = debouncedSearch.trim().toLowerCase();
  const filtered = useMemo(
    () => (q ? events.filter((e) => matchesSearch(e, q)) : events),
    [events, q],
  );

  const sevCounts = useMemo(() => {
    const counts: Record<AnomalySeverity, number> = { critical: 0, error: 0, warning: 0, info: 0 };
    for (const e of events) {
      const s = e.severity as AnomalySeverity;
      if (s in counts) counts[s] += 1;
    }
    return counts;
  }, [events]);

  const toggleSeverity = (sev: AnomalySeverity) => {
    setSeverity((cur) => (cur === sev ? "" : sev));
  };

  const countText = q
    ? `匹配 ${filtered.length} / ${events.length} 条`
    : `${events.length} 条`;

  return (
    <Card
      title="异常"
      actions={<span className="af-anom__count">{countText}</span>}
    >
      <p className="af-anom__sub">环缓冲 · 结构化事件表</p>

      {/* 过滤栏：类别/严重度（服务端 query 参数）+ 全文搜索（客户端 200ms debounce） */}
      <div className="af-anom__filterbar">
        <select
          className="af-anom__select"
          aria-label="按类别过滤"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
        >
          <option value="">全部类别</option>
          {["routing", "model", "auth", "config", "cloud"].map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
        <select
          className="af-anom__select"
          aria-label="按严重度过滤"
          value={severity}
          onChange={(e) => setSeverity(e.target.value)}
        >
          <option value="">全部严重度</option>
          {SEVERITIES.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
        <input
          className="af-anom__search"
          type="search"
          placeholder="搜索 消息 / 模型 / 类别…"
          aria-label="全文搜索"
          autoComplete="off"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {/* 严重度摘要：服务端过滤后分布；点击 = 应用/取消该严重度过滤 */}
      <div className="af-anom__summary">
        {SEVERITIES.map((sev) => (
          <button
            key={sev}
            type="button"
            className={`af-anom__tile af-anom__tile--${sev}${severity === sev ? " af-anom__tile--on" : ""}`}
            onClick={() => toggleSeverity(sev)}
          >
            <span className="af-anom__tile-n">{events.length ? sevCounts[sev] : "—"}</span>
            <span className="af-anom__tile-l">{sev}</span>
          </button>
        ))}
      </div>

      {/* 事件表：时间 / 严重度 / 类别 / 消息（model + status_code 次级行） */}
      <div className="af-anom__tablewrap">
        <table className="af-anom__table">
          <thead>
            <tr><th>时间</th><th>严重度</th><th>类别</th><th>消息</th></tr>
          </thead>
          <tbody>
            {query.isPending && (
              <tr className="af-anom__skel">
                <td colSpan={4}><div className="af-anom__skel-row" /></td>
              </tr>
            )}
            {!query.isPending && query.error && (
              <tr><td colSpan={4}>
                <div className="af-anom__empty">
                  加载失败 · {serverErrorText(query.error)}
                </div>
              </td></tr>
            )}
            {!query.isPending && !query.error && filtered.length === 0 && (
              <tr><td colSpan={4}>
                <div className="af-anom__empty">
                  {events.length
                    ? "无匹配事件 — 清空搜索或调整过滤"
                    : "暂无异常事件 — 系统正常，性能指标见「监控」TAB"}
                </div>
              </td></tr>
            )}
            {!query.isPending && !query.error && filtered.map((e) => (
              <tr
                key={e.id}
                className={`af-anom__row${e.severity === "critical" ? " af-anom__row--crit" : ""}`}
              >
                <td className="af-anom__ts">{fmtTs(e.ts)}</td>
                <td>
                  <span className={`af-anom__sev af-anom__sev--${e.severity}`}>
                    <SevIcon sev={(e.severity as AnomalySeverity) ?? "info"} />
                    {e.severity}
                  </span>
                </td>
                <td><span className="af-anom__cat">{e.category}</span></td>
                <td>
                  <div className="af-anom__msgcell">
                    <span className="af-anom__msg" title={e.message}>{e.message}</span>
                    {(e.model || e.status_code) && (
                      <span className="af-anom__subline">
                        {e.model || ""}{e.model && e.status_code ? " · " : ""}
                        {e.status_code ? `HTTP ${e.status_code}` : ""}
                      </span>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

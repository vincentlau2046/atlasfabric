/* P2 槽位9 — 状态总览面板：legacy overview.js（884 行）React 化契约保真。
 *
 * 契约钉死（legacy 行号注释对照）：
 * - 遥测带 renderRail（overview.js:102）是 **shell 级全局元素**（base.html
 *   #telemetryRail，全 tab 可见）→ 岛侧 sync_meta 无条件命令式更新（不进
 *   JSX——DOM 归壳）；device 快照供数（F5）+ 能力门控段显隐 + 推理预算
 *   刻线（超物理总量 over 样式）+ 无额定上限 no-scale 空条；
 * - 活跃模型卡（§C3）：**无 uptime**（后端未暴露可信启动时刻，不把浏览器
 *   打开时间冒充运行时长）；主名 = served_name、内部名进 title；Stop/Sleep/
 *   Wake 一律引导至模型页执行（read-mostly 纪律，overview.js:846）；
 * - 请求趋势 sparkline：__TOKEN_STATS__（store 优先、head 烘焙回退）按日
 *   聚合 local+cloud 双 scope，取最近 7 个日期桶；F12 尾点 == UTC 今日才写
 *   「今日」；后端仅按日聚合，标题如实「近 7 天」非 24h；
 * - 态势卡（§C3）：UTC 当天请求数（数值强制按数累加，F12）、已保留警告
 *   （F-F：15s TTL + 在途去重 + 30s 接管 + 失败≥2 陈旧标注不闪「—」）、
 *   切换中指示（switch_target）、空闲快捷项（history 成功 + 在目录去重≤3）、
 *   最近五条（状态 ≥500 crit / ≥400 warn；F13 空态注明 1h 口径）；
 * - 最近异常 top3（15s TTL 缓存；失败展示缓存否则「异常数据暂不可用」）；
 * - 系统维护四动作（doSystemOps 同形）：release/reset 显式确认（文案
 *   verbatim）；严格结果判定 §C3 在 api/status.ts systemOp；结果 toast →
 *   页内 note 条（toast→inline note 既定配方）；成功 forceRefresh；
 * - 设备遥测卡（§C1 能力门控）：真 0 照实、null「暂不可用」、memory_kind
 *   决定标签、新鲜度徽章本地走表（F4：1s 间隔，active 门控，>30s 过期）。 */
import { useCallback, useEffect, useRef, useState, type ReactElement, type ReactNode } from "react";
import {
  SYSTEM_OPS,
  fetchAnomalyTop,
  fetchWarnCount,
  systemOp,
  type AnomalyEvent,
  type SystemAction,
} from "../../api/status";
import "./status.css";

/* ── legacy 小工具（overview.js 同名同行为）── */

function fmtClock(mhz: unknown): string {
  if (mhz == null || mhz === "" || mhz === "—" || isNaN(Number(mhz))) return "—";
  return (Number(mhz) / 1000).toFixed(2);
}

function fmtCtx(n: unknown): string {
  if (n == null || n === "" || isNaN(Number(n))) return "—";
  const v = Number(n);
  if (v >= 1e6) return (v / 1e6).toFixed(1).replace(/\.0$/, "") + "M";
  if (v >= 1000) return (v / 1000).toFixed(1).replace(/\.0$/, "") + "K";
  return String(v);
}

const ENGINE_LABEL: Record<string, string> = {
  vllm: "vLLM", sglang: "SGLang", ninfer: "NInfer",
  ollama: "Ollama", llama_cpp: "llama.cpp", comfyui: "ComfyUI",
  tts_server: "TTS", asr_server: "ASR", ollama_daemon: "Ollama",
};

function engineLabel(type: string): string {
  return ENGINE_LABEL[type] ?? (type ? type.charAt(0).toUpperCase() + type.slice(1) : "—");
}

/** 填充条状态类：>90% crit、>75% warn、否则正常（走 --accent） */
function fillClass(pct: number): string {
  if (pct > 90) return "crit";
  if (pct > 75) return "warn";
  return "";
}

/** 数值 → 量级百分比（0–100 钳制）；非数字（—/null）→ 0。 */
function numPct(v: unknown, denom: number): number {
  const n = Number(v);
  if (!isFinite(n) || n <= 0 || !denom) return 0;
  return Math.max(0, Math.min(100, (n / denom) * 100));
}

function utcToday(): string {
  return new Date().toISOString().slice(0, 10);
}

function fmtTimeOfDay(ts: unknown): string {
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return "—";
  return d.toISOString().slice(11, 19);
}

function sevClass(sev: unknown): string {
  const s = String(sev ?? "info").toLowerCase();
  if (s === "critical" || s === "error") return "crit";
  if (s === "warning") return "warn";
  return "info";
}

function sevIcon(sev: unknown): string {
  const s = String(sev ?? "info").toLowerCase();
  if (s === "error" || s === "critical") return "xmark";
  if (s === "warning") return "alert";
  return "bolt";
}

function pressureLabel(lv: unknown): string | null {
  if (lv === 1) return "正常";
  if (lv === 2) return "警告";
  if (lv === 3) return "严重";
  return null;
}

function fmtNum(n: unknown): string {
  if (n == null || n === "" || isNaN(Number(n))) return "—";
  return Number(n).toLocaleString();
}

function fmtGB(mb: unknown): string {
  if (mb == null || isNaN(Number(mb))) return "—";
  return (Number(mb) / 1024).toFixed(1);
}

function icon(name: string, size: number): ReactElement {
  return <svg width={size} height={size}><use href={`#s-${name}`} /></svg>;
}

/* ── 快照镜像类型（store 松散读 → 本地面）── */

interface ModelRow {
  name?: string;
  type?: string;
  mode?: string;
  active?: boolean;
  quantization?: string | null;
  context_window?: number | null;
  served_name?: string;
}
interface ServiceInfo { type?: string; port?: number | null }
interface DeviceSnapshot {
  memory_kind?: string;
  memory_used_mb?: number | null;
  memory_total_mb?: number | null;
  memory_budget_mb?: number | null;
  utilization_pct?: number | null;
  power_w?: number | null;
  temperature_c?: number | null;
  clock_mhz?: number | null;
  pressure_level?: number | null;
}
interface DeviceEnvelope {
  snapshot?: DeviceSnapshot | null;
  capabilities?: Record<string, boolean>;
}
interface StatsBucket { requests?: unknown }
type TokenStats = Record<string, Record<string, Record<string, StatsBucket>>>;
interface HistRow { to?: string; model?: string; name?: string; status?: string }
interface LogRow { timestamp?: number; model?: string; status?: number | string | null }

interface Snap {
  models: ModelRow[] | undefined; // undefined = 快照未到达（skeleton）
  active: string[];
  info: Record<string, ServiceInfo>;
  sleep: Record<string, string>;
  tokenStats: TokenStats;
  cpu: { pct?: number | null } | null;
  device: DeviceEnvelope | null;
  gpuUtil: { pct?: number | null; power?: number | null; temp?: number | null; clock?: number | null };
  gpu: { used?: number | null; total?: number | null };
  memoryKind: string;
  history: HistRow[];
  reqLog: LogRow[];
  switchTarget: string | null;
}

function readSnapshot(): Snap {
  const g = window.store?.get?.bind(window.store) ?? (() => undefined);
  const dev = (g("device") ?? null) as DeviceEnvelope | null;
  return {
    models: g("models") as ModelRow[] | undefined,
    active: (g("active_services") as string[] | undefined) ?? [],
    info: (g("services_info") as Record<string, ServiceInfo> | undefined) ?? {},
    sleep: (g("sleep_states") as Record<string, string> | undefined) ?? {},
    tokenStats: (g("token_stats") as TokenStats | undefined) ?? {},
    cpu: (g("cpu") as { pct?: number | null } | null) ?? null,
    device: dev,
    gpuUtil: (g("gpu_util") as Snap["gpuUtil"] | undefined) ?? {},
    gpu: (g("gpu") as Snap["gpu"] | undefined) ?? {},
    memoryKind: (g("memory_kind") as string | undefined) ?? "unknown",
    history: (g("history") as HistRow[] | undefined) ?? [],
    reqLog: (g("request_log") as LogRow[] | undefined) ?? [],
    switchTarget: (g("switch_target") as string | null | undefined) ?? null,
  };
}

function findModelDetail(name: string, models: ModelRow[] | undefined): ModelRow | null {
  if (!models) return null;
  for (const m of models) if (m && m.name === name) return m;
  return null;
}

/* ── 遥测带（shell 级接缝：命令式更新，DOM 归 base.html 壳）── */

function setFill(id: string, pct: number): void {
  const el = document.getElementById(id);
  if (!el) return;
  const cls = fillClass(pct);
  el.className = "tr-fill" + (cls ? " " + cls : "");
  el.style.width = Math.max(0, Math.min(100, pct)) + "%";
}

/** renderRail（overview.js:102）逐行移植：device 快照供数（F5）+ 能力门控 +
 * 预算刻线（over 物理总量可区分）+ 无额定上限 no-scale。 */
function renderRail(): void {
  const g = window.store?.get?.bind(window.store) ?? (() => undefined);
  const util = (g("gpu_util") ?? {}) as Snap["gpuUtil"];
  const dev = g("device") as DeviceEnvelope | null;
  const devSnap = dev && dev.snapshot;
  const caps = (dev && dev.capabilities) ?? (g("capabilities") as Record<string, boolean> | undefined) ?? {};
  const kind = (devSnap && devSnap.memory_kind) || (g("memory_kind") as string | undefined) || "unknown";
  const snapFed = !!(devSnap && typeof devSnap === "object");

  let used: number | null | undefined, total: number | null | undefined;
  if (snapFed) {
    used = devSnap!.memory_used_mb;
    total = devSnap!.memory_total_mb;
  } else {
    const gpu = (g("gpu") ?? {}) as Snap["gpu"];
    used = gpu.used;
    total = gpu.total;
  }

  const vram = document.getElementById("trVram");
  if (vram) {
    vram.textContent = used == null ? "—" : fmtGB(used);
    const segMem = document.getElementById("trSegMem");
    if (segMem) {
      const lbl = segMem.querySelector(".tr-label");
      if (lbl) lbl.textContent = kind === "unified" ? "统一内存" : kind === "vram" ? "VRAM" : "内存";
      const unit = segMem.querySelector(".tr-unit");
      if (unit) unit.textContent = total != null && total > 0 ? `/ ${fmtGB(total)}` : "";
    }
  }
  setFill("trVramFill", used != null && Number(total) > 0 ? (Number(used) / Number(total)) * 100 : 0);
  const budgetEl = document.getElementById("trMemBudget");
  if (budgetEl) {
    const budget = snapFed ? devSnap!.memory_budget_mb : null;
    const showBudget = budget != null && Number(total) > 0 && budget >= 0;
    budgetEl.hidden = !showBudget;
    budgetEl.style.display = showBudget ? "" : "none";
    if (showBudget) {
      const over = Number(budget) > Number(total);
      budgetEl.style.left = Math.min(100, (Number(budget) / Number(total)) * 100) + "%";
      budgetEl.className = "tr-budget" + (over ? " over" : "");
      budgetEl.title = "推理预算 " + fmtGB(budget) + " GB（相对物理内存；非可用容量）" +
        (over ? "；超出物理总量" : "");
    }
  }

  const segs: Record<string, string> = {
    trSegMem: "memory", trSegUtil: "utilization", trSegPwr: "power",
    trSegTemp: "temperature", trSegClock: "clock",
  };
  let visibleSegs = 0;
  const samples: Record<string, unknown> = {
    trSegMem: devSnap ? devSnap.memory_used_mb : null,
    trSegUtil: devSnap && devSnap.utilization_pct,
    trSegPwr: devSnap && devSnap.power_w,
    trSegTemp: devSnap && devSnap.temperature_c,
    trSegClock: devSnap && devSnap.clock_mhz,
  };
  for (const id of Object.keys(segs)) {
    const seg = document.getElementById(id);
    if (!seg) continue;
    const value = samples[id];
    const show = !snapFed || (!!caps[segs[id]] && value != null && value !== "" && isFinite(Number(value)));
    (seg as HTMLElement).style.display = show ? "" : "none";
    if (show) visibleSegs++;
  }
  const rail = document.getElementById("telemetryRail");
  if (rail) {
    (rail as HTMLElement).style.display = visibleSegs ? "" : "none";
    if (visibleSegs && rail.style.setProperty) {
      rail.style.setProperty("--visible-tracks", String(visibleSegs));
    }
  }

  // 显示值：设备采样优先（真 0 保真），store gpu_util 兜底旧响应；
  // 两者皆无 → null（不可用），绝不反推 0。
  const pick = (devValue: unknown, storeValue: unknown) =>
    devValue != null ? devValue : storeValue;
  const utilPct = pick(samples.trSegUtil, util.pct);
  const utilPower = pick(samples.trSegPwr, util.power);
  const utilTemp = pick(samples.trSegTemp, util.temp);
  const utilClock = pick(samples.trSegClock, util.clock);
  const utilEl = document.getElementById("trUtil");
  if (utilEl) utilEl.textContent = utilPct == null ? "—" : fmtNum(Math.round(Number(utilPct)));
  setFill("trUtilFill", Number(utilPct) || 0);

  const pwr = document.getElementById("trPwr");
  if (pwr) pwr.textContent = utilPower == null ? "—" : fmtNum(Math.round(Number(utilPower)));
  setFill("trPwrFill", 0); // 无额定上限数据 → 不填充量级条（no-scale 空态）

  const temp = document.getElementById("trTemp");
  if (temp) temp.textContent = utilTemp == null || utilTemp === "" ? "—" : fmtNum(Math.round(Number(utilTemp)));
  setFill("trTempFill", numPct(utilTemp, 90)); // 90°C 通用热上限，非设备额定值

  const clk = document.getElementById("trClock");
  if (clk) clk.textContent = fmtClock(utilClock);
  setFill("trClockFill", 0); // 无额定上限数据 → no-scale
}

function freshBadgeText(): string {
  const age = window.store?.deviceSampleAge?.() ?? null;
  if (age == null) return "新鲜度未确认";
  if (age > 30) return `读数已过期 ${Math.floor(age)}s`;
  return `采样 ${Math.floor(age)}s 前`;
}

/* ── 请求趋势（近 7 天）── */

/** 双 scope local+cloud 按日聚合 → 最近 7 桶升序；空桶列表 = 暂无数据。 */
function sparkSeries(tokenStats: TokenStats): Array<{ date: string; total: number }> {
  const baked = (window as { __TOKEN_STATS__?: TokenStats }).__TOKEN_STATS__;
  const stats = tokenStats && Object.keys(tokenStats).length
    ? tokenStats
    : (baked && (baked.local || baked.cloud) ? baked : {});
  const byDate: Record<string, number> = {};
  for (const scope of Object.keys(stats)) {
    const scopeData = stats[scope];
    if (!scopeData || typeof scopeData !== "object") continue;
    for (const date of Object.keys(scopeData)) {
      const models = scopeData[date] ?? {};
      let total = 0;
      for (const m of Object.keys(models)) {
        const q = models[m] && Number(models[m].requests);
        if (Number.isFinite(q) && q > 0) total += Math.floor(q);
      }
      byDate[date] = (byDate[date] ?? 0) + total;
    }
  }
  return Object.keys(byDate)
    .map((date) => ({ date, total: byDate[date] }))
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))
    .slice(-7);
}

/* ── 面板 ── */

interface Note { kind: "ok" | "error" | "info"; text: string }

export function StatusPanel(props: { active: boolean; activeSeq: number; refreshSeq: number }) {
  const { active, activeSeq, refreshSeq } = props;
  const activeRef = useRef(active);
  activeRef.current = active;

  const [snap, setSnap] = useState<Snap>(() => readSnapshot());
  const [anomEvents, setAnomEvents] = useState<AnomalyEvent[] | null | undefined>(undefined);
  const [warnCount, setWarnCount] = useState<number | null>(null);
  const [warnStale, setWarnStale] = useState(false);
  const [freshText, setFreshText] = useState(() => freshBadgeText());
  const [note, setNote] = useState<Note | null>(null);
  const [confirmOp, setConfirmOp] = useState<SystemAction | null>(null);

  // legacy 模块级缓存（F-F / 15s TTL）→ refs（跨渲染保活）
  const anomRef = useRef<{ events: AnomalyEvent[] | null; at: number }>({ events: null, at: 0 });
  const warnRef = useRef<{ count: number | null; at: number; inflight: boolean; since: number; failures: number }>(
    { count: null, at: 0, inflight: false, since: 0, failures: 0 });

  const loadAnoms = useCallback(() => {
    const now = Date.now();
    if (anomRef.current.events && now - anomRef.current.at < 15000) {
      setAnomEvents(anomRef.current.events);
      return;
    }
    fetchAnomalyTop()
      .then((p) => {
        anomRef.current = { events: p.events ?? [], at: Date.now() };
        setAnomEvents(p.events ?? []);
      })
      .catch(() => {
        // 失败：展示缓存（若有），否则空态（legacy renderAnoms catch 同款）
        if (anomRef.current.events) setAnomEvents(anomRef.current.events);
        else setAnomEvents(null);
      });
  }, []);

  const loadWarn = useCallback(() => {
    const nowMs = Date.now();
    const w = warnRef.current;
    // 30s 接管：请求挂死（服务端接受但不回包）不得让计数永久冻结
    if (w.inflight && nowMs - w.since > 30000) {
      w.inflight = false;
      w.at = 0;
    }
    // 已取值先回填（F-F：警告数不闪「—」）
    if (w.count != null) setWarnCount(w.count);
    if (!w.inflight && nowMs - w.at > 15000) {
      w.at = nowMs;
      w.inflight = true;
      w.since = nowMs;
      fetchWarnCount()
        .then((c) => {
          w.inflight = false;
          w.failures = 0;
          w.count = c;
          setWarnCount(c);
          setWarnStale(false);
        })
        .catch(() => {
          w.inflight = false;
          w.failures += 1;
          w.at = 0; // 下一轮重试；保留已缓存值，不闪「—」
          if (w.failures >= 2) setWarnStale(true);
        });
    }
  }, []);

  const loadAll = useCallback(() => {
    setSnap(readSnapshot());
    loadAnoms();
    loadWarn();
  }, [loadAnoms, loadWarn]);

  // 激活页才读（legacy renderOverview 仅在总览页渲染时取数同款——离页挂载
  // 不发 /api/anomalies 请求）；activeSeq 自增 = 进入视图重取（legacy
  // tab_active → renderOverview 同款）；离页 seq 自增不重取
  useEffect(() => {
    if (!active) return;
    loadAll();
  }, [active, activeSeq, loadAll]);

  // 头部刷新 / forceRefresh 渲染器触发：强刷（不受 active 门限）
  useEffect(() => {
    if (refreshSeq > 0) loadAll();
  }, [refreshSeq, loadAll]);

  // store 订阅：sync_meta → 遥测带无条件刷新（shell 级元素）+ 总览页活跃时
  // 重读快照；tab_active → activeRef 翻转（isGroupActive 主路径 + 壳 id 兜底：
  // store A2 载荷 = tab-<view>，状态区壳 id = tab-status）
  useEffect(() => {
    const onSync = () => {
      renderRail();
      if (activeRef.current) loadAll();
    };
    const onTabActive = (tabId: string) => {
      const next = typeof window.store?.isGroupActive === "function"
        ? window.store.isGroupActive("tab-overview")
        : tabId === "tab-status";
      activeRef.current = next;
      // F4: 进入总览页立即对表（legacy renderOverview 同款；平时 1s 走表）
      if (next) setFreshText(freshBadgeText());
    };
    window.store?.on?.("sync_meta", onSync);
    window.store?.on?.("tab_active", onTabActive);
  }, [loadAll]);

  // 遥测带初值：挂载即刷（legacy 由首个 sync_meta 驱动；岛挂载点之后的
  // 首个快照事件前保持壳内初值，这里补一次无害对齐）
  useEffect(() => {
    renderRail();
  }, []);

  // F4: 新鲜度徽章本地走表（1s）—— 只在状态页可见时重算，且只碰文本
  useEffect(() => {
    const t = window.setInterval(() => {
      if (activeRef.current) setFreshText(freshBadgeText());
    }, 1000);
    return () => window.clearInterval(t);
  }, []);

  const gotoModels = useCallback(() => {
    window.ifRouter?.navigate?.("models", null);
  }, []);
  const gotoAnomalies = useCallback(() => {
    window.ifRouter?.navigate?.("requests", "anomalies");
  }, []);

  const runOp = useCallback(async (action: SystemAction) => {
    setConfirmOp(null);
    try {
      const r = await systemOp(action);
      if (r.ok) {
        setNote({ kind: "ok", text: r.message });
      } else if (r.bare) {
        // 部分失败类：message 本身是完整诊断（legacy toast 原文无前缀）
        setNote({ kind: "error", text: r.message });
      } else {
        setNote({ kind: "error", text: `操作失败: ${r.message}` });
      }
      if (r.refresh) window.store?.forceRefresh?.();
    } catch (e) {
      setNote({ kind: "error", text: `操作失败: ${String((e as Error)?.message ?? e)}` });
    }
  }, []);

  const onSysAction = useCallback((action: string) => {
    if (action !== "release" && action !== "reconcile" && action !== "reload" && action !== "reset") {
      setNote({ kind: "error", text: `操作失败: 未知操作: ${action}` });
      return;
    }
    if (SYSTEM_OPS[action].confirm) setConfirmOp(action);
    else void runOp(action);
  }, [runOp]);

  // 活跃模型卡快捷操作：一律引导至模型页执行（read-mostly 纪律）
  const onModelAction = useCallback(() => {
    gotoModels();
    setNote({ kind: "info", text: "在推理页操作" });
  }, [gotoModels]);

  /* ── 派生块 ── */

  const models = snap.models;
  const loading = models === undefined;

  // 空闲快捷项：history 成功到达、仍在目录的最近三个去重模型（F1）
  const shortcuts: Array<{ name: string; disp: string }> = [];
  if (!snap.active.length && !loading) {
    const seen = new Set<string>();
    for (const h of snap.history) {
      if (shortcuts.length >= 3) break;
      const name = h?.to || h?.model || h?.name || "";
      const st = String(h?.status ?? "").toLowerCase();
      if (!name || seen.has(name)) continue;
      if (!st || (st !== "ok" && st !== "success" && st !== "switched")) continue;
      const inCat = snap.models?.find((m) => m?.name === name);
      if (!inCat) continue;
      seen.add(name);
      const served = inCat.served_name ?? "";
      shortcuts.push({ name, disp: served && served !== name ? served : name });
    }
  }

  // 最近五条（状态徽章：≥500 crit / ≥400 warn / 其余 ok）
  const recent5 = (snap.reqLog ?? []).slice(0, 5).map((r, i) => {
    const stNum = r.status == null ? null : Number(r.status);
    const cls = stNum == null || !isFinite(stNum) ? ""
      : stNum >= 500 ? "crit" : stNum >= 400 ? "warn" : "ok";
    return {
      key: `${i}-${r.timestamp ?? "—"}-${r.model ?? ""}-${r.status ?? ""}`,
      time: fmtTimeOfDay(r.timestamp),
      model: r.model || "—",
      status: r.status == null || r.status === "" ? "—" : String(r.status),
      cls,
    };
  });

  // UTC 当天请求数（F12：数值强制按数累加，字符串数字不得拼接）
  let reqToday = 0;
  {
    const today = utcToday();
    const stats = snap.tokenStats ?? {};
    for (const scope of Object.keys(stats)) {
      const day = (stats[scope] ?? {})[today];
      if (day && typeof day === "object") {
        for (const m of Object.keys(day)) {
          const q = day[m] && Number(day[m].requests);
          if (Number.isFinite(q) && q > 0) reqToday += Math.floor(q);
        }
      }
    }
  }

  // spark 序列 + SVG 点位（W=240 H=60 pad=6，legacy 同值）
  const series = sparkSeries(snap.tokenStats);
  const sparkMax = Math.max(1, ...series.map((d) => d.total));
  const W = 240, H = 60, PAD = 6;
  const sparkPts = series.map((d, i) => {
    const x = series.length === 1 ? W / 2 : PAD + (i / (series.length - 1)) * (W - 2 * PAD);
    const y = H - PAD - (d.total / sparkMax) * (H - 2 * PAD);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  const lastDay = series.length ? series[series.length - 1] : null;
  const capLabel = lastDay ? (lastDay.date === utcToday() ? "今日" : lastDay.date) : "";

  // 设备遥测行（能力门控；NA_HTML 语义 = 「暂不可用」）
  const NA = <span className="muted">暂不可用</span>;
  const devSnap = snap.device?.snapshot;
  const caps = snap.device?.capabilities ?? ({} as Record<string, boolean>);
  const teleRows: Array<{ label: ReactNode; value: ReactNode }> = [];
  const hostLoad = snap.cpu?.pct;
  teleRows.push({
    label: <>1 分钟负载（按核归一）</>,
    value: hostLoad != null && isFinite(Number(hostLoad)) && Number(hostLoad) >= 0
      ? <>{fmtNum(hostLoad)}%</>
      : <span className="muted">不可用</span>,
  });
  let deviceRows = 0;
  if (devSnap && typeof devSnap === "object") {
    if (caps.memory) {
      const kind = devSnap.memory_kind;
      const memLabel = kind === "unified" ? "统一内存" : kind === "vram" ? "VRAM" : "设备内存";
      const used = devSnap.memory_used_mb, total = devSnap.memory_total_mb;
      // 7.12.20 (F-E): total 未知时 used 也要带单位
      teleRows.push({
        label: memLabel,
        value: used == null ? NA
          : <>{fmtGB(used)}{(total != null && total > 0) ? <> / {fmtGB(total)} <span className="muted">GB</span></> : <> <span className="muted">GB</span></>}</>,
      });
      const budget = devSnap.memory_budget_mb;
      teleRows.push({
        label: <>推理预算</>,
        value: budget == null ? NA : <>{fmtGB(budget)} <span className="muted">GB</span></>,
      });
      deviceRows += 2;
    }
    if (caps.pressure) {
      const pl = pressureLabel(devSnap.pressure_level);
      teleRows.push({ label: <>内存压力</>, value: pl == null ? NA : <>{pl}</> });
      deviceRows++;
    }
    if (caps.utilization) {
      const u = devSnap.utilization_pct;
      teleRows.push({ label: <>利用率</>, value: u == null ? NA : <>{fmtNum(Math.round(Number(u)))}%</> });
      deviceRows++;
    }
    if (caps.power) {
      const p = devSnap.power_w;
      teleRows.push({ label: <>功耗</>, value: p == null ? NA : <>{fmtNum(Math.round(Number(p)))} <span className="muted">W</span></> });
      deviceRows++;
    }
    if (caps.temperature) {
      const t = devSnap.temperature_c;
      teleRows.push({ label: <>温度</>, value: t == null ? NA : <>{fmtNum(Math.round(Number(t)))} <span className="muted">°C</span></> });
      deviceRows++;
    }
    if (caps.clock) {
      const c = devSnap.clock_mhz;
      teleRows.push({ label: <>频率</>, value: c == null ? NA : <>{fmtNum(Math.round(Number(c)))} <span className="muted">MHz</span></> });
      deviceRows++;
    }
  }

  const anomTop = (anomEvents ?? []).slice(0, 3);

  return (
    <>
      {note && (
        <div className={`af-status-note af-status-note--${note.kind}`} role="status">
          {note.text}
        </div>
      )}

      {/* 首读：现在跑什么、设备还有多少空间。 */}
      <div className="if-grid">
        <div className="col-8">
          <div className={`if-card${!loading && !snap.active.length ? " ov-active-empty" : ""}`}>
            <div className="if-card-hdr">
              <span className="status-dot" />
              {loading ? (
                <span className="if-card-title muted">加载中…</span>
              ) : !snap.active.length ? (
                <>
                  <span className="if-card-title">无活跃模型</span>
                  <span className="if-card-sub">GPU 空闲</span>
                </>
              ) : null}
            </div>
            {loading ? (
              <div className="if-card-body">
                <div className="skeleton">
                  <div className="skeleton-row" /><div className="skeleton-row" /><div className="skeleton-row" />
                </div>
              </div>
            ) : !snap.active.length ? (
              <>
                <div className="if-card-body">
                  <p className="muted">当前无模型在运行。切换模型请前往模型页。</p>
                </div>
                <div className="if-card-actions">
                  <button type="button" className="btn btn-sec btn-sm" onClick={gotoModels}>
                    {icon("cube", 14)}前往模型
                  </button>
                </div>
              </>
            ) : (
              <div className="if-card-body ov-active-list">
                {snap.active.map((name) => {
                  const info = snap.info[name];
                  const detail = findModelDetail(name, snap.models);
                  const sleepState = snap.sleep[name];
                  const sleeping = !!sleepState;
                  const type = info?.type || detail?.type || "";
                  const port = info?.port ? info.port : null;
                  const quant = detail?.quantization ?? "";
                  const ctx = detail?.context_window ?? null;
                  const dispName = detail?.served_name && detail.served_name !== name
                    ? detail.served_name : name;
                  return (
                    <div className="ov-model" key={name}>
                      <div className="if-card-hdr">
                        <span className={`status-dot ${sleeping ? "warn" : "ok"}`} title={sleeping ? `sleeping ${String(sleepState).toUpperCase()}` : "running"} />
                        <span className="if-card-title" title={dispName !== name ? name : undefined}>{dispName}</span>
                        <span className="badge">{engineLabel(type)}</span>
                        {port != null && (
                          <span className="if-card-sub">端口 <span className="mono">:{port}</span></span>
                        )}
                      </div>
                      <dl className="ov-stats">
                        <div className="ov-stat"><dt>context</dt><dd className="mono">{fmtCtx(ctx)} <span className="muted">tokens</span></dd></div>
                        <div className="ov-stat"><dt>precision</dt><dd className="mono">{quant || "—"}</dd></div>
                      </dl>
                      <div className="if-card-actions">
                        <button type="button" className="btn btn-sec btn-sm" disabled={sleeping} onClick={onModelAction}>
                          {icon("stop", 14)}Stop
                        </button>
                        <button type="button" className="btn btn-sec btn-sm" disabled={sleeping} onClick={onModelAction}>
                          {icon("sleep", 14)}Sleep
                        </button>
                        <button type="button" className="btn btn-sec btn-sm" disabled={!sleeping} onClick={onModelAction}>
                          {icon("wake", 14)}Wake
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
        <div className="col-4">
          <div className="if-card">
            <div className="if-card-hdr">
              <span className="if-card-title">设备遥测</span>
              <span className="if-card-sub">{freshText}</span>
            </div>
            <div className="if-card-body">
              <dl className="ov-stats ov-tele">
                {teleRows.map((r, i) => (
                  <div className="ov-stat" key={i}><dt>{r.label}</dt><dd className="mono">{r.value}</dd></div>
                ))}
              </dl>
              {!devSnap || typeof devSnap !== "object" ? (
                <p className="muted">设备遥测不可用（旧接口或资料未知）。连接与健康状态不受影响。</p>
              ) : deviceRows === 0 ? (
                <p className="muted">此设备后端未声明可采集的指标。连接与健康状态不受影响。</p>
              ) : null}
            </div>
          </div>
        </div>
      </div>

      <div className="if-grid">
        <div className="col-8">
          <div className="if-card">
            <div className="if-card-hdr">
              <span className="if-card-title">近期调用</span>
              <a className="if-card-link" href="#/requests" onClick={(ev) => { ev.preventDefault(); window.ifRouter?.navigate?.("requests", null); }}>查看全部请求</a>
            </div>
            <div className="if-card-body">
              <dl className="ov-stats ov-sit">
                <div className="ov-stat"><dt>今日请求 <span className="muted">UTC</span></dt><dd className="mono">{fmtNum(reqToday)}</dd></div>
                <div className="ov-stat">
                  <dt>警告 <span className="muted">已保留</span></dt>
                  {/* F-F：陈旧标注只在有缓存值时授予（无「上次成功值」时不冒充） */}
                  <dd className={`mono${warnCount != null && warnStale ? " muted" : ""}`}
                    title={warnCount != null && warnStale ? "警告数刷新失败，显示的是上次成功值" : undefined}>
                    {warnCount != null ? fmtNum(warnCount) : "—"}
                  </dd>
                </div>
                <div className="ov-stat"><dt>最近请求</dt><dd className="mono">最近 5 条</dd></div>
              </dl>
              <div className="muted">{snap.switchTarget ? `切换中 → ${snap.switchTarget}` : ""}</div>
              <div className="ov-shortcuts">
                {!snap.active.length && shortcuts.length > 0 && (
                  <>
                    <span className="muted">快速切换：</span>
                    {shortcuts.map((p) => (
                      <button type="button" key={p.name} className="btn btn-sec btn-sm" title={p.name} onClick={gotoModels}>
                        {p.disp}
                      </button>
                    ))}
                  </>
                )}
              </div>
              <ul className="ov-req5">
                {recent5.length ? recent5.map((r) => (
                  <li className="ov-req-row" key={r.key}>
                    <span className="mono">{r.time}</span> <span>{r.model}</span>{" "}
                    <span className={`badge${r.cls ? ` ${r.cls}` : ""}`}>{r.status}</span>
                  </li>
                )) : <li className="muted">暂无最近 1 小时请求</li>}
              </ul>
            </div>
          </div>
        </div>
        <div className="col-4">
          <div className="if-card">
            <div className="if-card-hdr">
              <span className="if-card-title">请求趋势</span>
              <span className="if-card-sub">近 7 天</span>
            </div>
            <div className="if-card-body ov-spark-body">
              {!series.length ? (
                <div className="spark-empty muted">暂无请求数据 — 经代理发起请求后生成趋势</div>
              ) : (
                <>
                  <svg className="ov-spark" viewBox="0 0 240 60" preserveAspectRatio="none" aria-label="请求趋势 sparkline">
                    <polyline className="spark-line" points={sparkPts} />
                  </svg>
                  <div className="spark-caption"><b>{fmtNum(lastDay!.total)}</b> <span className="muted">req · {capLabel}</span></div>
                </>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="if-grid">
        <div className="col-12">
          <div className="if-card">
            <div className="if-card-hdr">
              <span className="if-card-title">最近异常</span>
              <a className="if-card-link" href="#" onClick={(ev) => { ev.preventDefault(); gotoAnomalies(); }}>查看全部</a>
            </div>
            <div className="if-card-body">
              {anomEvents === undefined ? (
                <div className="skeleton">
                  <div className="skeleton-row" /><div className="skeleton-row" /><div className="skeleton-row" />
                </div>
              ) : anomEvents === null ? (
                <p className="muted ov-anom-empty">异常数据暂不可用</p>
              ) : !anomTop.length ? (
                <p className="muted ov-anom-empty">无异常事件</p>
              ) : (
                <table className="if-table ov-anom">
                  <thead><tr><th>时间</th><th>级别</th><th>消息</th></tr></thead>
                  <tbody>
                    {anomTop.map((e, i) => {
                      const sev = e.severity ?? "info";
                      return (
                        <tr key={i}>
                          <td className="mono">{e.ts ? new Date(e.ts * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }) : "—"}</td>
                          <td><span className={`badge ${sevClass(sev)}`}>{icon(sevIcon(sev), 12)}{sev}</span></td>
                          <td>{e.message ?? ""}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 维护不与读数竞争；确认弹窗与严格结果判定接管 legacy doSystemOps。 */}
      <details className="status-maintenance">
        <summary>系统维护</summary>
        <div className="if-row sys-ops">
          <button type="button" className="btn btn-sec" onClick={() => onSysAction("release")}>
            <svg><use href="#s-release" /></svg>释放 GPU
          </button>
          <button type="button" className="btn btn-sec" onClick={() => onSysAction("reconcile")}>
            <svg><use href="#s-refresh" /></svg>对账
          </button>
          <button type="button" className="btn btn-sec" onClick={() => onSysAction("reload")}>
            <svg><use href="#s-gear" /></svg>重载配置
          </button>
          <button type="button" className="btn btn-danger" onClick={() => onSysAction("reset")}>
            <svg><use href="#s-alert" /></svg>强制重置
          </button>
        </div>
      </details>

      {confirmOp && SYSTEM_OPS[confirmOp].confirm && (
        <div
          className="if-modal-backdrop"
          onClick={(ev) => { if (ev.target === ev.currentTarget) setConfirmOp(null); }}
        >
          <div className="if-modal" role="dialog" aria-modal="true" aria-label={SYSTEM_OPS[confirmOp].confirm!.title}>
            <div className="if-modal-title">{SYSTEM_OPS[confirmOp].confirm!.title}</div>
            <div className="if-modal-body">{SYSTEM_OPS[confirmOp].confirm!.body}</div>
            <div className="if-modal-actions">
              <button type="button" className="btn btn-sec btn-sm" onClick={() => setConfirmOp(null)}>
                取消
              </button>
              <button
                type="button"
                className={`btn btn-sm ${SYSTEM_OPS[confirmOp].confirm!.danger ? "btn-danger" : "btn-pri"}`}
                onClick={() => void runOp(confirmOp)}
              >
                确定
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

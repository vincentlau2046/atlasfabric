import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";
import { ApiError } from "../../api/client";
import { applyImport, previewImport, type ApplyVerdict, type ImportPreview } from "../../api/af/import";
import { enableSecurity, fetchSecurityStatus, type SecurityStatus } from "../../api/security";
import {
  changeConsolePassword,
  consoleLogin,
  setConsolePassword,
  toggleAutoSwitch,
  toggleCache,
} from "../../api/settings";
import "../packs/packs.css";
import "./settings.css";

/* P2 槽位5 — 授权设置页岛（legacy settings.js 行为契约逐一延续）：
 * - 本机零门槛边界（issue #47）：设置页不设登录；开关只影响推理 API
 *   客户端与 Key 敏感操作——边界说明每次渲染重申；
 * - 授权设置三态分立（active / policy / enforced），按钮按 policy 渲染；
 *   开关写前 UI.confirm 同款弹窗（文案 verbatim）；全吊销守卫（active +
 *   key_count=0 拒绝开启，先引导建替换 key）；成功后实际鉴权以重读为准；
 * - 一次性 key 明文：只经 React 文本渲染（等价 textContent），代次守卫
 *   丢弃迟到响应；Esc / 切页（activeSeq）即清空；复制走 clipboard；
 * - Key 保护密码：pwBytes 用 TextEncoder（UTF-8 字节，4 个汉字=12B 合法，
 *   String.length 是码元数会误拒——review F8）；首设零凭证
 *   console-password；改密两跳 login（当前密码换会话+CSRF）→ password
 *   （X-CSRF-Token 头）；密码只进三个请求体，绝不入 GET/URL/存储；
 * - 网关控制 + 关于（E2 数据源不变）：legacy store snapshot
 *   （local_models / version / sync_meta），sync_meta 事件重渲染；
 *   缓存/自动切换开关 POST 后 forceRefresh；速率限制只读徽章
 *   （reject=生效中 / observe=观察中 / 缺失回退静态标签）；
 * - 状态加载失败两卡错误态（不留骨架，各自恢复路径文案）。 */

const CACHE_MAXSIZE = 500;

function pwBytes(s: string): number {
  try { return new TextEncoder().encode(s).length; } catch { return s.length; }
}

function errMessage(err: unknown): string {
  if (!(err instanceof ApiError)) {
    const e = err as Error;
    return e?.message ? String(e.message) : String(err);
  }
  try {
    const raw = JSON.parse(err.body ?? "") as unknown;
    if (raw !== null && typeof raw === "object") {
      const o = raw as Record<string, unknown>;
      if (typeof o.error === "string" && o.error) return o.error;
      if (typeof o.message === "string" && o.message) return o.message;
    }
  } catch { /* 非 JSON body：回退原文 */ }
  return err.message.replace(/^API \d+:\s*/, "");
}

interface StoreLike {
  get?: (k: string) => unknown;
  on?: (k: string, cb: () => void) => void;
  forceRefresh?: () => void;
}

function storeApi(): StoreLike {
  return (window as unknown as { store?: StoreLike }).store ?? {};
}

interface GwSnapshot {
  localModels: Record<string, unknown>;
  version: string | undefined;
  syncMeta: Record<string, unknown>;
}

function readStore(): GwSnapshot {
  const s = storeApi();
  const lm = s.get?.("local_models");
  const sm = s.get?.("sync_meta");
  return {
    localModels: (lm !== null && typeof lm === "object" ? lm : {}) as Record<string, unknown>,
    version: typeof s.get?.("version") === "string" ? s.get?.("version") as string : undefined,
    syncMeta: (sm !== null && typeof sm === "object" ? sm : {}) as Record<string, unknown>,
  };
}

type NoteTone = "ok" | "error" | "info";
interface NoteState { text: string; tone: NoteTone }

function fmtNum(n: number): string {
  return Number(n).toLocaleString();
}

export function SettingsPanel({ active = true, activeSeq = 0 }: {
  active?: boolean;
  /** 岛侧 tab_active 事件序号——进/出本子页都清一次性明文（legacy 同款）。 */
  activeSeq?: number;
}) {
  const qc = useQueryClient();
  const statusQ = useQuery({
    queryKey: ["settings-status"],
    queryFn: fetchSecurityStatus,
    refetchOnWindowFocus: false,   // 重试策略跟随应用级 QueryClient 默认（与 security 岛一致）
  });
  const [note, setNote] = useState<NoteState | null>(null);
  const [confirmEnforce, setConfirmEnforce] = useState<{ enforce: boolean; gen: number } | null>(null);
  const [reveal, setReveal] = useState<string | null>(null);
  const revealGen = useRef(0);
  const [pw, setPw] = useState({ cur: "", p1: "", p2: "" });
  const [gw, setGw] = useState<GwSnapshot>(() => readStore());
  // 0.1.6 显式导入卡：预览（只读）→ 确认导入 → 冲突显式呈现不自动重试
  const [importPath, setImportPath] = useState("");
  const [importPreview, setImportPreview] = useState<ImportPreview | null>(null);
  const [importPreviewErr, setImportPreviewErr] = useState<string | null>(null);
  const [importBusy, setImportBusy] = useState<"" | "preview" | "apply">("");
  const [importVerdict, setImportVerdict] = useState<ApplyVerdict | null>(null);

  function clearReveal() {
    revealGen.current += 1;   // 代次自增：迟到响应按代次丢弃
    setReveal(null);
  }

  // 进/出本子页都清明文（legacy：tabRenderers 与 tab_active 两路 clearReveal）
  useEffect(() => {
    if (activeSeq > 0) clearReveal();
  }, [activeSeq, active]);

  // Esc 清空回显（legacy 全局监听同款）
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") { clearReveal(); setConfirmEnforce(null); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // snapshot 到达 → 网关控制/关于卡重渲染（cache_stats 命中数等实时字段）
  useEffect(() => {
    storeApi().on?.("sync_meta", () => setGw(readStore()));
  }, []);

  function invalidateStatus(): Promise<void> {
    return qc.invalidateQueries({ queryKey: ["settings-status"] }).then(() => undefined);
  }

  function requestEnable(enforce: boolean) {
    const s = statusQ.data;
    // 全吊销 ≠ 首次启用：库在但无有效 key 时，开启会拒绝全体客户端
    if (enforce && s && s.active && s.key_count === 0) {
      setNote({ text: "密钥库已初始化但没有有效 key — 请先在「鉴权」页创建替换 key，再开启鉴权", tone: "error" });
      return;
    }
    // gen 在确认请求时捕获（legacy doEnable 同点位）：确认期间清空过 → 迟到明文被代次拦下
    setConfirmEnforce({ enforce, gen: revealGen.current });
  }

  async function runEnable(enforce: boolean, gen: number) {
    setConfirmEnforce(null);
    try {
      const { data: j } = await enableSecurity(enforce);   // ApiResult 解包（security 岛同款）
      if (typeof j.key === "string" && j.key && gen === revealGen.current) {
        setReveal(j.key);   // 明文仅本次回显（textContent 等价；不入状态存储）
      }
      await invalidateStatus();   // 实际鉴权以重读的 status 为准
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setNote({ text: "401：请求被拒绝 — 请刷新页面后重试", tone: "error" });
        return;
      }
      setNote({ text: `操作失败：${errMessage(err)}`, tone: "error" });
    }
  }

  function checkPwRules(p1: string, p2: string): string | null {
    if (p1 !== p2) return "两次输入的密码不一致";
    const b = pwBytes(p1);
    if (b < 12 || b > 1024) return "密码需 12–1024 个 UTF-8 字节（约 12 个字母或 4 个汉字）";
    return null;
  }

  async function doConsoleSet() {
    const bad = checkPwRules(pw.p1, pw.p2);
    if (bad) { setNote({ text: bad, tone: "error" }); return; }
    try {
      await setConsolePassword(pw.p1);
      setNote({ text: "Key 保护密码已设置", tone: "ok" });
      setPw((p) => ({ ...p, p1: "", p2: "" }));
      await invalidateStatus();
    } catch (err) {
      setNote({ text: `设置失败：${errMessage(err)}`, tone: "error" });
    }
  }

  async function doPasswordChange() {
    const bad = checkPwRules(pw.p1, pw.p2);
    if (bad) { setNote({ text: bad, tone: "error" }); return; }
    try {
      const j = await consoleLogin(pw.cur);   // 第一跳：当前密码换会话 + CSRF
      try {
        await changeConsolePassword(pw.cur, pw.p1, j.csrf);   // 第二跳：X-CSRF-Token
      } catch (err) {
        setNote({ text: `修改失败：${errMessage(err)}`, tone: "error" });
        return;
      }
      setNote({ text: "Key 保护密码已修改", tone: "ok" });
      setPw((p) => ({ ...p, cur: "", p1: "", p2: "" }));
      await invalidateStatus();
    } catch (err) {
      setNote({ text: `当前密码验证失败：${errMessage(err)}`, tone: "error" });
    }
  }

  async function runToggleCache() {
    try {
      const j = await toggleCache();
      setNote({ text: j.cache_enabled ? "缓存已开启" : "缓存已关闭", tone: "ok" });
      storeApi().forceRefresh?.();
    } catch (err) {
      setNote({ text: `缓存切换失败: ${errMessage(err)}`, tone: "error" });
    }
  }

  async function runToggleAutoSwitch() {
    try {
      const j = await toggleAutoSwitch();
      const msg = j.auto_switch ? "自动切换已开启" : "自动切换已关闭";
      setNote(j.hint ? { text: `${msg}（${j.hint}）`, tone: "info" } : { text: msg, tone: "ok" });
      storeApi().forceRefresh?.();
    } catch (err) {
      setNote({ text: `自动切换切换失败: ${errMessage(err)}`, tone: "error" });
    }
  }

  const noteLine = (extra: string = "") => (
    <p className="af-packs__note" role="status" aria-live="polite">
      {note ? note.text : extra}
    </p>
  );

  const status = statusQ.data as SecurityStatus | undefined;
  const loadErrMsg = statusQ.error ? errMessage(statusQ.error) : null;

  function renderAuthCard() {
    if (loadErrMsg) {
      return <p className="af-packs__hint">状态加载失败：{loadErrMsg}（请刷新页面重试；或在本机用 CLI 管理）</p>;
    }
    if (!status) return <p className="af-packs__hint">加载中…</p>;
    return (
      <>
        <p className="af-packs__hint">
          本机控制台不设登录 — 能力包安装、部署、切换模型、打开本页均不需要密码。
          以下开关只影响推理 API 客户端与 Key 敏感操作，不改变本机零门槛。
        </p>
        {noteLine()}
        {!status.active ? (
          <>
            <p className="af-packs__hint">
              密钥存储尚未初始化。开启鉴权将初始化密钥库并生成首个 API key（明文仅回显一次）。
              开启后所有客户端请求需携带 API key，未携带将 401。
            </p>
            <p><span className="af-badge af-badge--warn">实际鉴权：未生效</span></p>
            <div className="af-wiz__actions">
              <Button variant="primary" onClick={() => requestEnable(true)}>开启鉴权</Button>
            </div>
          </>
        ) : (
          <>
            <p>
              <span className={`af-badge ${status.policy === "all" ? "af-badge--ok" : status.policy === "off" ? "af-badge--warn" : "af-badge--info"}`}>
                {status.policy === "all" ? "all — 新策略拦截全部请求"
                  : status.policy === "off" ? "off — 本机免密推理（无 key 门禁）"
                    : "pools — 仅池化模型要求 key"}
              </span>{" "}
              {status.policy === "all"
                ? <span className="af-badge af-badge--ok">实际鉴权：全部请求生效</span>
                : status.policy === "pools"
                  ? <span className="af-badge af-badge--info">实际鉴权：部分生效（仅池化模型要求 key）</span>
                  : (status.enforced
                    ? <span className="af-badge af-badge--ok">实际鉴权：生效（legacy 鉴权在拦）</span>
                    : <span className="af-badge af-badge--warn">实际鉴权：未生效</span>)}
            </p>
            <p className="af-packs__hint">有效密钥：{status.key_count} 把 — 在「鉴权」页管理</p>
            <div className="af-wiz__actions">
              {status.policy !== "all" && (
                <Button variant="primary" onClick={() => requestEnable(true)}>开启鉴权</Button>
              )}
              {status.policy !== "off" && (
                <Button variant="ghost" onClick={() => requestEnable(false)}>关闭新策略</Button>
              )}
            </div>
            {status.policy !== "all" && (
              <p className="af-packs__hint">
                开启后所有客户端请求需携带 API key（未携带将 401）。
                {status.key_count === 0 ? "当前没有有效 key — 请先在「鉴权」页创建替换 key。" : ""}
              </p>
            )}
            {status.policy !== "off" && (
              <p className="af-packs__hint">关闭即本机免密推理（回环仍限定本机访问），已建 key 全部保留；可随时再开启。</p>
            )}
          </>
        )}
      </>
    );
  }

  function renderPasswordCard() {
    if (loadErrMsg) {
      return (
        <p className="af-packs__hint">
          状态加载失败：{loadErrMsg}（请刷新页面重试。恢复路径：健康库在网关本机运行
          {" "}"iff keys set-password"（保留全部 API key）；仅库损坏才 "iff keys recover"）
        </p>
      );
    }
    if (!status) return <p className="af-packs__hint">加载中…</p>;
    if (!status.password_set) {
      return (
        <>
          <p className="af-packs__hint">
            本机设置无需任何凭证（issue #47 零门槛）。
            忘记密码可在网关本机运行 "iff keys set-password"（保留全部 API key）。
          </p>
          <div className="af-set__pwrow">
            <input id="st-new-pw" type="password" className="af-packs__input" aria-label="新密码（至少 12 字符）"
              placeholder="新密码（至少 12 字符）" autoComplete="new-password"
              value={pw.p1} onChange={(e) => setPw((p) => ({ ...p, p1: e.target.value }))} />
            <input id="st-new-pw2" type="password" className="af-packs__input" aria-label="再输入一次"
              placeholder="再输入一次" autoComplete="new-password"
              value={pw.p2} onChange={(e) => setPw((p) => ({ ...p, p2: e.target.value }))} />
            <Button variant="primary" onClick={() => void doConsoleSet()}>设置密码</Button>
          </div>
        </>
      );
    }
    return (
      <>
        <p className="af-packs__hint">
          修改需控制台会话 — 提交时先用当前密码换取会话，再携 CSRF 提交。
          忘记密码：网关本机运行 "iff keys set-password"（保留全部 API key）。
        </p>
        <div className="af-set__pwrow">
          <input id="pw-current" type="password" className="af-packs__input" aria-label="当前密码"
            placeholder="当前密码" autoComplete="current-password"
            value={pw.cur} onChange={(e) => setPw((p) => ({ ...p, cur: e.target.value }))} />
        </div>
        <div className="af-set__pwrow">
          <input id="pw-new" type="password" className="af-packs__input" aria-label="新密码（至少 12 字符）"
            placeholder="新密码（至少 12 字符）" autoComplete="new-password"
            value={pw.p1} onChange={(e) => setPw((p) => ({ ...p, p1: e.target.value }))} />
          <input id="pw-new2" type="password" className="af-packs__input" aria-label="再输入一次"
            placeholder="再输入一次" autoComplete="new-password"
            value={pw.p2} onChange={(e) => setPw((p) => ({ ...p, p2: e.target.value }))} />
          <Button variant="primary" onClick={() => void doPasswordChange()}>修改密码</Button>
        </div>
      </>
    );
  }

  function renderGatewayCard() {
    const lm = gw.localModels;
    const cacheOn = !!lm.cache_enabled;
    const stats = (lm.cache_stats !== null && typeof lm.cache_stats === "object")
      ? lm.cache_stats as { hits?: number; size?: number; max?: number } : null;
    const cacheLabel = cacheOn && stats
      ? `LRU 缓存 · 开 · 命中 ${fmtNum(stats.hits ?? 0)} 次 · 在用 ${stats.size ?? 0}/${stats.max ?? CACHE_MAXSIZE} 条`
      : `LRU 缓存 · ${cacheOn ? "开" : "关"} · 上限 ${CACHE_MAXSIZE} 条`;
    const as = (lm.auto_switch !== null && typeof lm.auto_switch === "object")
      ? lm.auto_switch as { enabled?: boolean; source?: string } : null;
    const asOn = !!as?.enabled;
    const asSrcLabel = ({ env: "env 锁定", file: "iff.yaml", default: "默认" } as Record<string, string>)[as?.source ?? ""] ?? "默认";
    const rl = (lm.rate_limit !== null && typeof lm.rate_limit === "object")
      ? lm.rate_limit as { server_rpm?: number; model_rpm_default?: number; max_concurrent?: number; mode?: string } : null;
    const rpmText = (rl?.server_rpm ?? 0) > 0 ? `每分钟限流 ≤ ${rl?.server_rpm} 次`
      : (rl?.model_rpm_default ?? 0) > 0 ? `每分钟限流 ≤ ${rl?.model_rpm_default} 次（每模型）`
        : "每分钟限流 关";
    const concText = (rl?.max_concurrent ?? 0) > 0 ? `并发排队 ${rl?.max_concurrent} 路` : "并发排队 关";
    const isReject = rl?.mode === "reject";
    return (
      <>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">LRU 响应缓存</p>
            <p className="af-packs__hint af-packs__mono">{cacheLabel}</p>
          </div>
          <Button variant={cacheOn ? "ghost" : "primary"} aria-pressed={cacheOn}
            onClick={() => void runToggleCache()}>{cacheOn ? "关闭" : "开启"}</Button>
        </div>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">自动切换</p>
            <p className="af-packs__hint af-packs__mono">自动切换 · {asOn ? "开" : "关"} · 来源 {asSrcLabel}</p>
          </div>
          <Button variant={asOn ? "ghost" : "primary"} aria-pressed={asOn}
            onClick={() => void runToggleAutoSwitch()}>{asOn ? "关闭" : "开启"}</Button>
        </div>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">速率限制</p>
            <p className="af-packs__hint af-packs__mono">
              {rl ? `${concText} · ${rpmText}` : "配置见 iff.yaml"}
            </p>
          </div>
          <span className={`af-badge ${rl ? (isReject ? "af-badge--ok" : "af-badge--warn") : ""}`}
            title="配置：~/.inferfabric/iff.yaml 的 rate_limit 段（改动需重启 proxy，无热加载）">
            {rl ? (isReject ? "生效中" : "观察中") : "—"}
          </span>
        </div>
      </>
    );
  }

  async function runImportPreview() {
    if (!importPath.trim() || importBusy) return;
    setImportBusy("preview");
    setImportVerdict(null);
    setImportPreviewErr(null);
    try {
      setImportPreview(await previewImport(importPath.trim()));
    } catch (err) {
      setImportPreview(null);   // 失败不留旧预览
      setImportPreviewErr(errMessage(err));
    } finally {
      setImportBusy("");
    }
  }

  async function runImportApply(overwrite: boolean) {
    if (importBusy) return;
    setImportBusy("apply");
    try {
      const v = await applyImport(importPath.trim(), overwrite);
      setImportVerdict(v);
      if (v.ok) await qc.invalidateQueries({ queryKey: ["af-upstreams"] });
    } finally {
      setImportBusy("");
    }
  }

  function renderImportCard() {
    const p = importPreview;
    return (
      <>
        <p className="af-packs__hint">
          输入 InferFabric 配置根目录路径（含 cloud_provider.yaml 与 security.db），
          先预览候选 upstream 与冲突，确认后写入 AF upstreams。密钥明文不可迁移（IF 仅存摘要）。
        </p>
        <div className="af-set__pwrow">
          <input className="af-packs__input" aria-label="IF 配置根路径"
            placeholder="/path/to/inferfabric 配置根目录"
            value={importPath} onChange={(e) => setImportPath(e.target.value)} />
          <Button variant="ghost" disabled={!importPath.trim() || importBusy !== ""}
            onClick={() => void runImportPreview()}>预览</Button>
        </div>
        {importPreviewErr && (
          <p className="af-packs__note" role="status">预览失败：{importPreviewErr}</p>
        )}
        {p && (
          <>
            <p className="af-packs__hint">
              候选 {p.upstreams.length} 个 upstream · 冲突 {p.conflicts.length} ·
              密钥 {p.keys.count} 把（不可迁移）
            </p>
            <table className="af-set__import">
              <tbody>
                {p.upstreams.map((u) => (
                  <tr key={u.name}>
                    <td>{u.name}</td>
                    <td className="af-packs__mono">{u.base_url}</td>
                    <td>{u.models.length} 模型</td>
                    <td>{u.has_key
                      ? <span className="af-badge af-badge--ok">有密钥</span>
                      : <span className="af-badge">无密钥</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {p.unparseable.length > 0 && (
              <p className="af-packs__note" role="status">
                源不可解析：{p.unparseable.map((u) => `${u.file}（${u.error}）`).join("；")}
              </p>
            )}
            <div className="af-wiz__actions">
              <Button variant="primary" disabled={importBusy !== ""}
                onClick={() => void runImportApply(false)}>确认导入</Button>
            </div>
          </>
        )}
        {importVerdict?.ok && (
          <p className="af-packs__note" role="status">
            {importVerdict.status === "applied"
              ? `已导入：${importVerdict.imported.join("、") || "（无变更）"} — 密钥不可迁移，请在 AF 重新发放`
              : "源未变化 — 已是最新（无副本写入）"}
          </p>
        )}
        {importVerdict && !importVerdict.ok && importVerdict.kind === "conflict" && (
          <>
            <p className="af-packs__note" role="status">存在冲突 — 已停止，不自动重试：</p>
            <ul className="af-packs__hint">
              {importVerdict.conflicts.map((c, i) => (
                <li key={`${c.name}-${i}`}><strong>{c.name}</strong>（{c.kind}）：{c.reason}</li>
              ))}
            </ul>
            {importVerdict.conflicts.every((c) => c.kind === "upstream") ? (
              <div className="af-wiz__actions">
                <Button variant="primary" disabled={importBusy !== ""}
                  onClick={() => void runImportApply(true)}>覆盖导入</Button>
              </div>
            ) : (
              <p className="af-packs__hint">含引擎模型冲突 — 覆盖导入不可旁路（fail-closed）。</p>
            )}
          </>
        )}
        {importVerdict && !importVerdict.ok && importVerdict.kind !== "conflict" && (
          <p className="af-packs__note" role="status">导入失败：{importVerdict.message}</p>
        )}
      </>
    );
  }

  function renderAboutCard() {
    const rev = typeof gw.syncMeta.rev === "string" ? gw.syncMeta.rev : "";
    return (
      <>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">版本</p>
            <p className="af-packs__hint af-packs__mono">{gw.version ? `v${gw.version}` : "—"}</p>
          </div>
        </div>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">快照 rev</p>
            <p className="af-packs__hint af-packs__mono">{rev || "—"}</p>
          </div>
        </div>
        <div className="af-set__gwrow">
          <div>
            <p className="af-set__gwtitle">API 规范</p>
            <a className="af-set__link" href="/api/openapi.json" target="_blank" rel="noopener">OpenAPI 3.1（/api/openapi.json）</a>
          </div>
        </div>
      </>
    );
  }

  return (
    <>
      <Card title="授权设置" actions={<span className="af-packs__count">本机控制台零门槛是默认且不变的行为 — 本页只管理两类需主动启用的授权</span>}>
        {renderAuthCard()}
      </Card>

      <Card title="Key 保护密码" actions={<span className="af-packs__count">仅保护 API Key 敏感操作（如重看 key 明文）— 与本机控制台登录无关</span>}>
        {renderPasswordCard()}
      </Card>

      <Card title="网关控制" actions={<span className="af-packs__count">响应缓存 · 自动切换 · 速率限制</span>}>
        {renderGatewayCard()}
      </Card>

      <Card title="配置导入" actions={<span className="af-packs__count">InferFabric 配置根 → AtlasFabric（预览 → 确认 → 写入；密钥不可迁移）</span>}>
        {renderImportCard()}
      </Card>

      <Card title="关于" actions={<span className="af-packs__count">InferFabric 网关</span>}>
        {renderAboutCard()}
      </Card>

      {reveal && (
        <Card title="一次性密钥回显" className="af-set__reveal">
          <p className="af-packs__hint">⚠ 明文仅本次显示 — 请立即复制保存，关闭后无法找回：</p>
          <p className="af-packs__mono af-set__token">{reveal}</p>
          <div className="af-wiz__actions">
            <Button variant="ghost" onClick={() => {
              navigator.clipboard?.writeText(reveal).then(
                () => setNote({ text: "已复制到剪贴板（明文仍在页面上，保存后请关闭）", tone: "ok" }),
                () => setNote({ text: "复制失败 — 请手动选择文本复制", tone: "error" }),
              );
            }}>复制</Button>
            <Button variant="ghost" onClick={clearReveal}>已保存，关闭</Button>
          </div>
        </Card>
      )}

      {confirmEnforce && (
        <div className="af-packs__modal" role="dialog" aria-modal="true"
          aria-label={confirmEnforce.enforce ? "开启推理 API 鉴权" : "关闭推理 API 鉴权"}>
          <Card title={confirmEnforce.enforce ? "开启推理 API 鉴权" : "关闭推理 API 鉴权"}>
            <p className="af-packs__hint">
              {confirmEnforce.enforce
                ? "开启后所有客户端请求需携带 API key，未携带将 401。首次开启会自动生成一个 key（明文仅回显一次）。"
                : "关闭后本机推理免密（无 key 门禁）；已建 key 全部保留，可随时再开启。"}
            </p>
            <div className="af-packs__modal-actions">
              <Button variant="primary" onClick={() => void runEnable(confirmEnforce.enforce, confirmEnforce.gen)}>确认</Button>
              <Button variant="ghost" onClick={() => setConfirmEnforce(null)}>取消</Button>
            </div>
          </Card>
        </div>
      )}
    </>
  );
}

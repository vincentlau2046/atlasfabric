import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/ui-kit";
import { apiFetch, ApiError } from "../../api/client";
import {
  fetchDeployOptions,
  searchDeployModels,
  startDeployDownload,
  fetchDeployDownloadStatus,
  setModelAutostart,
  fetchLocalModels,
  wizardErrorInfo,
  type DeployOptionsResponse,
  type DeploySearchModel,
} from "../../api/wizard";
import "./wizard.css";

/* P2 槽位4 — 部署向导（legacy wizard.js 行为契约逐一延续）：
 * 五步（能力→框架→部署方式→搜索→参数一键）；引擎/部署方式平台收窄
 * （Python 侧不可绕过，local-dir 本版本未接线禁用并明示）；搜索 300ms
 * debounce + 陈旧回调不写状态 + 分页；装载名默认 org__name（与下载落盘
 * 目录 org__name 一一对应，install_yaml glob 恰命中产物）、NAME_RE 校验
 * （拒 ..）；一键流 = /local-models 判重（已配置跳过下载）→ 下载 → 2s
 * 轮询（done→装载 / error→失败）→ /admin/packs/install（legacy 流=
 * install_model：装载不启动服务，不走 /deploy）→ 可选 set-autostart；
 * select_file 变体 picker（400 choices）；在途序列 token（重置/关闭即
 * 失效旧回调）；Esc/关闭重置。open 由岛入口控制（条件渲染=关闭即重置，
 * 等价 legacy resetWizard；切出子页卸载即停轮询）。 */

const STEP_LABELS = ["能力", "框架", "部署方式", "搜索", "参数"];
const CAP_LABELS: Record<string, string> = {
  llm: "对话 / 文本", embedding: "向量 / 嵌入",
  tts: "语音合成", asr: "语音识别", ocr: "视觉 / 图像",
};
const MODE_LABELS: Record<string, string> = {
  "local-gguf": "本地 GGUF（下载权重 → 装载）",
  "packs-catalog": "能力包目录（packs 一键装机）",
  "local-dir": "本地目录（服务框架，vLLM/SGLang）",
};
const NAME_RE = /^(?!.*\.\.)[\w.\-:/]+$/;   // pull_model 白名单同形态
const POLL_MS = 2000;
const SEARCH_DEBOUNCE = 300;

interface WizParams {
  name: string;
  port: string;
  quant: string;
  autostart: boolean;
}

interface WizState {
  step: 1 | 2 | 3 | 4 | 5;
  capability: string | null;
  engine: string | null;
  mode: string | null;
  model: { id: string; name: string } | null;
  params: WizParams;
}

const INITIAL_WIZ: WizState = {
  step: 1, capability: null, engine: null, mode: null, model: null,
  params: { name: "", port: "", quant: "", autostart: false },
};

export interface WizardPanelProps {
  onClose: () => void;
  /** 部署方式=packs-catalog：关闭向导并滚到能力包目录（legacy deep-link）。 */
  onGoCatalog: () => void;
  /** 装载成功（✅ 结果卡出现）后回调——岛入口刷新装机状态。 */
  onInstalled?: () => void;
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

export function WizardPanel({ onClose, onGoCatalog, onInstalled }: WizardPanelProps) {
  const [options, setOptions] = useState<DeployOptionsResponse | null>(null);
  const [optionsError, setOptionsError] = useState("");
  const [wiz, setWiz] = useState<WizState>(INITIAL_WIZ);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [choices, setChoices] = useState<string[] | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [progress, setProgress] = useState<{ done: number; total: number; file: string | null } | null>(null);

  // 搜索状态（legacy _searchQ/_searchPage/_searchItems/_searchTotal/_searchState）
  const [searchQ, setSearchQ] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [searchItems, setSearchItems] = useState<DeploySearchModel[]>([]);
  const [searchTotal, setSearchTotal] = useState(0);
  const [searchState, setSearchState] = useState<"" | "empty" | "failed">("");
  const searchSeq = useRef(0);
  const searchPage = useRef(1);
  // 合并后条数镜像（审查 Minor-4：doSearch 是 useCallback([])——直接读
  // searchItems 永远是首帧 0，死守卫；以 ref 承载合并结果判空态）
  const searchItemsRef = useRef<DeploySearchModel[]>([]);

  // 在途序列 token（评审 F4 同款）：重置/关闭即失效旧回调
  const runSeq = useRef(0);

  useEffect(() => {
    let alive = true;
    fetchDeployOptions()
      .then((o) => { if (alive) setOptions(o); })
      .catch((err) => { if (alive) setOptionsError(`向导选项加载失败：${wizardErrorInfo(err).message}`); });
    return () => { alive = false; };
  }, []);

  // 卸载（关闭/切出子页）→ 在途回调全部失效（等价 legacy resetWizard 的 _runSeq+=1）
  useEffect(() => () => { runSeq.current += 1; }, []);

  // Esc 关闭重置（legacy 同款；组件仅 open 时挂载）
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  // 搜索 300ms debounce（legacy SEARCH_DEBOUNCE 同值）
  useEffect(() => {
    if (wiz.step !== 4) return;
    const q = searchInput.trim();
    const t = setTimeout(() => {
      setSearchQ(q);
      searchPage.current = 1;
      searchItemsRef.current = [];
      setSearchItems([]);
      setSearchTotal(0);
      if (q) void doSearch(q, 1);
      else { setSearchState(""); }
    }, SEARCH_DEBOUNCE);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchInput, wiz.step]);

  const doSearch = useCallback(async (q: string, page: number) => {
    const seq = ++searchSeq.current;   // 新搜索使旧回调失效
    try {
      const j = await searchDeployModels(q, page);
      if (seq !== searchSeq.current) return;   // 陈旧回调不写状态
      const models = j.models ?? [];
      const merged = page > 1 ? [...searchItemsRef.current, ...models] : models;
      searchItemsRef.current = merged;
      setSearchItems(merged);
      setSearchTotal(j.total ?? 0);
      setSearchState(merged.length ? "" : "empty");
    } catch (err) {
      if (seq !== searchSeq.current) return;
      setSearchState("failed");
      setNote(`搜索失败：${wizardErrorInfo(err).message}`);
    }
  }, []);

  function pick(cap: Partial<WizState> & { step: WizState["step"] }) {
    setWiz((w) => ({ ...w, ...cap }));
  }

  /** 一键流终态（legacy _finishOneClick）：失败可重试，成功出结果卡。 */
  function finish(ok: boolean, msg: string, run: number) {
    if (run !== runSeq.current) return;   // 陈旧收尾不覆盖新状态
    setBusy(false);
    setProgress(null);
    if (!ok) { setNote(msg); return; }
    setResult(msg);
    setNote(msg);
    onInstalled?.();
  }

  function writeErr(err: unknown, prefix: string): string {
    if (err instanceof ApiError && err.status === 401) {
      return "401：请求被拒绝 — 请刷新页面后重试";
    }
    return prefix + wizardErrorInfo(err).message;
  }

  async function installModel(run: number, name: string, engine: string, autostart: boolean) {
    try {
      // legacy 流：{name, type} 载荷走 /admin/packs/install 的 install_model
      // 分支（装载不启动服务，不走 /deploy）；失败 = HTTP 400 {status:"error",message}
      const j = await apiFetch<Record<string, unknown>>("/admin/packs/install", {
        method: "POST",
        json: { name, type: engine },
      }).then(({ data }) => data);
      if (run !== runSeq.current) return;
      const status = String(j.status ?? "");
      if (status === "already_configured") {
        // Review Focus 3：已配置可继续（提示 + 允许 switch/自启），不是失败
        if (autostart) { await setAutostart("已配置（可直接切换）", run, name); return; }
        finish(true, "已配置，可直接切换（未重复装载）", run);
        return;
      }
      if (status !== "installed") {
        finish(false, `装载失败：${String(j.message ?? status)}`, run);
        return;
      }
      if (autostart) { await setAutostart("已装载", run, name); return; }
      finish(true, "已装载（未启动服务 — 首请求唤醒或手动切换）", run);
    } catch (err) {
      if (run !== runSeq.current) return;
      finish(false, writeErr(err, "装载失败："), run);
    }
  }

  async function setAutostart(prefix: string, run: number, name: string) {
    try {
      await setModelAutostart({ name, enabled: true });
      if (run !== runSeq.current) return;
      finish(true, prefix + "；已设为自启", run);
    } catch (err) {
      if (run !== runSeq.current) return;
      // 装载已成功：自启失败不回滚结果（legacy 同款 ok=true）
      finish(true, prefix + "；自启设置失败：" + wizardErrorInfo(err).message, run);
    }
  }

  async function submitOneClick() {
    if (busy) return;   // 防双击
    const name = wiz.params.name.trim();
    if (!name || !NAME_RE.test(name)) {
      setNote("装载名称需为字母/数字/._-:/（不含 ..）");
      return;
    }
    const engine = wiz.engine ?? "";
    const autostart = wiz.params.autostart;
    const modelId = wiz.model?.id ?? "";
    const run = ++runSeq.current;
    setBusy(true);
    setNote("");
    setResult(null);
    try {
      // 评审 F8：已配置模型先查 /local-models——configured 含该名称时
      // 直接走 install（already_configured 续行），不重复下载
      let configured: string[] = [];
      try {
        configured = (await fetchLocalModels()).configured ?? [];
      } catch { /* 判重查询失败不阻断（legacy 同款容错） */ }
      if (run !== runSeq.current) return;
      if (!configured.includes(name)) {
        // 下载：select_file 变体分支——序列未失败，复位防双击锁
        const chosen = choices
          ? (choices.includes(wiz.params.quant) ? wiz.params.quant : choices[0])
          : undefined;
        let dl;
        try {
          dl = await startDeployDownload({ modelId, path: chosen });
        } catch (err) {
          if (run !== runSeq.current) return;
          const info = wizardErrorInfo(err);
          if (info.code === "select_file") {
            setChoices(info.choices ?? []);
            setBusy(false);
            return;
          }
          finish(false, writeErr(err, "下载启动失败："), run);
          return;
        }
        if (run !== runSeq.current) return;
        setChoices(null);
        // 2s 轮询（legacy pollStatus 同值；关闭/切出 → runSeq 失效即停）
        for (;;) {
          await sleep(POLL_MS);
          if (run !== runSeq.current) return;
          let st;
          try {
            st = await fetchDeployDownloadStatus(dl.download_id);
          } catch (err) {
            finish(false, writeErr(err, "下载状态查询失败："), run);
            return;
          }
          if (run !== runSeq.current) return;
          setProgress({ done: st.files_done, total: st.files_total, file: st.current_file });
          if (st.stage === "done") break;
          if (st.stage === "error") {
            finish(false, `下载失败：${st.error ?? ""}`, run);
            return;
          }
        }
        if (run !== runSeq.current) return;
      }
      await installModel(run, name, engine, autostart);
    } catch (err) {
      if (run !== runSeq.current) return;
      finish(false, writeErr(err, "一键部署失败："), run);
    }
  }

  const stepBar = (
    <div className="af-wiz__steps" aria-label={`向导步骤：${STEP_LABELS[wiz.step - 1]}`}>
      {STEP_LABELS.map((label, i) => {
        const n = i + 1;
        const cls = n === wiz.step ? "af-badge af-badge--info"
          : (n < wiz.step ? "af-badge af-badge--ok" : "af-badge");
        return (
          <span key={label} className={cls}>{n}. {label}</span>
        );
      })}
    </div>
  );

  function handleModelPick(m: DeploySearchModel) {
    setWiz((w) => ({
      ...w,
      model: { id: m.id, name: m.name },
      // 评审 F2：装载名默认 org__name——与下载落盘目录 org__name 一一对应
      params: { ...w.params, name: m.id.replace("/", "__") },
      step: 5,
    }));
  }

  function renderBody() {
    if (result) {
      return (
        <>
          {stepBar}
          <p className="af-wiz__result" role="status">✅ {result}</p>
          <div className="af-wiz__actions">
            <Button variant="primary" onClick={onClose}>完成</Button>
            <Button variant="ghost" onClick={() => { setResult(null); pick({ step: 1 }); }}>再部署一个</Button>
          </div>
        </>
      );
    }
    if (progress) {
      return (
        <>
          {stepBar}
          <p className="af-wiz__progress">
            下载中 {progress.file ?? "…"} {progress.total ? `${progress.done}/${progress.total}` : ""}
            （切换页面不会中断下载，但本页不再跟踪进度）
          </p>
        </>
      );
    }
    switch (wiz.step) {
      case 1:
        return (
          <>
            {stepBar}
            <p className="af-packs__hint">这个模型用来做什么？</p>
            <div className="af-wiz__options">
              {(options?.capabilities ?? []).map((cap) => (
                <Button key={cap} variant="primary" onClick={() => pick({ capability: cap, step: 2 })}>
                  {CAP_LABELS[cap] ?? cap}
                </Button>
              ))}
            </div>
          </>
        );
      case 2:
        return (
          <>
            {stepBar}
            <p className="af-packs__hint">推理框架（已按本机平台收窄）：</p>
            <div className="af-wiz__options">
              {(options?.engines ?? []).map((e) => (
                <Button key={e.id} variant="primary" disabled={!e.available}
                  onClick={() => pick({ engine: e.id, step: 3 })}>
                  {e.label}{e.available ? "" : "（未安装 — 去「能力包」安装）"}
                </Button>
              ))}
            </div>
            {options && options.engines.length > 0 && !options.engines.some((e) => e.available) ? (
              <div className="af-wiz__options">
                <Button variant="primary" onClick={() => { onClose(); onGoCatalog(); }}>
                  打开能力包
                </Button>
              </div>
            ) : null}
            <p className="af-packs__hint">未安装的引擎可在「能力包」一键安装。</p>
          </>
        );
      case 3:
        return (
          <>
            {stepBar}
            <p className="af-packs__hint">部署方式：</p>
            <div className="af-wiz__options">
              {(options?.deployment_modes?.[wiz.engine ?? ""] ?? []).map((m) => {
                // 评审 F3：向导不出走不通的通道——local-dir 本期未接线，
                // 禁用并明示，不得点了才失败
                const wired = m === "local-gguf" || m === "packs-catalog";
                return (
                  <Button key={m} variant="primary" disabled={!wired}
                    onClick={() => {
                      if (m === "packs-catalog") { onClose(); onGoCatalog(); return; }
                      pick({ mode: m, step: 4 });
                    }}>
                    {MODE_LABELS[m] ?? m}{wired ? "" : "（本版本未接线）"}
                  </Button>
                );
              })}
            </div>
          </>
        );
      case 4:
        return (
          <>
            {stepBar}
            <input
              type="text"
              className="af-packs__input af-wiz__search"
              aria-label="搜索 GGUF 模型"
              placeholder="在 ModelScope 搜索 GGUF 模型…"
              value={searchInput}
              autoFocus
              onChange={(e) => setSearchInput(e.target.value)}
            />
            <div className="af-wiz__results">
              {searchState === "failed" && (
                <p className="af-packs__hint">搜索失败（网络或服务不可用），可稍后重试。</p>
              )}
              {searchState !== "failed" && searchItems.length === 0 && (
                <p className="af-packs__hint">{searchQ ? "无结果。" : "输入关键词开始搜索。"}</p>
              )}
              {searchItems.map((m) => (
                <div key={m.id} className="af-wiz__row">
                  <Button variant="primary" onClick={() => handleModelPick(m)}>{m.name}</Button>
                  <span className="af-badge">{m.downloads} 下载</span>
                  {m.capability_guess ? <span className="af-badge af-badge--info">{m.capability_guess}</span> : null}
                </div>
              ))}
              {searchItems.length > 0 && searchItems.length < searchTotal && (
                <div className="af-wiz__row">
                  <Button variant="ghost" onClick={() => {
                    searchPage.current += 1;
                    void doSearch(searchQ, searchPage.current);
                  }}>加载更多</Button>
                </div>
              )}
            </div>
          </>
        );
      case 5: {
        const m = wiz.model;
        const engineLabel = wiz.engine === "llama_cpp" ? "llama.cpp" : wiz.engine;
        return (
          <>
            {stepBar}
            <p className="af-packs__hint">模型：{m?.id ?? ""} · 引擎：{engineLabel}</p>
            {choices && (
              <>
                <p className="af-packs__hint">选择量化变体：</p>
                <select
                  aria-label="选择量化变体"
                  className="af-packs__input"
                  value={wiz.params.quant}
                  onChange={(e) => setWiz((w) => ({ ...w, params: { ...w.params, quant: e.target.value } }))}
                >
                  {choices.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
              </>
            )}
            <div className="af-packs__grid af-wiz__params">
              <div>
                <label className="af-packs__label" htmlFor="af-wiz-name">装载名称</label>
                <input id="af-wiz-name" type="text" className="af-packs__input"
                  placeholder="models.d 中的名称" value={wiz.params.name}
                  onChange={(e) => setWiz((w) => ({ ...w, params: { ...w.params, name: e.target.value } }))} />
              </div>
              <div>
                <label className="af-packs__label" htmlFor="af-wiz-port">端口</label>
                <input id="af-wiz-port" type="text" className="af-packs__input"
                  placeholder="留空自动分配" value={wiz.params.port}
                  onChange={(e) => setWiz((w) => ({ ...w, params: { ...w.params, port: e.target.value } }))} />
              </div>
            </div>
            <label className="af-wiz__check">
              <input type="checkbox" checked={wiz.params.autostart}
                onChange={(e) => setWiz((w) => ({ ...w, params: { ...w.params, autostart: e.target.checked } }))} />
              {" "}开机自启（显式勾选；默认关）
            </label>
            <p className="af-packs__hint">装载不启动服务（Mac 语义）：启动留给首请求唤醒或手动切换。</p>
            <div className="af-wiz__actions">
              <Button variant="primary" disabled={busy} onClick={() => void submitOneClick()}>
                {busy ? "处理中…" : "一键部署"}
              </Button>
            </div>
          </>
        );
      }
    }
  }

  return (
    <Card title="部署向导"
      actions={<Button variant="ghost" onClick={onClose}>关闭</Button>}>
      <p className="af-packs__note" role="status" aria-live="polite">{note || optionsError}</p>
      {renderBody()}
    </Card>
  );
}

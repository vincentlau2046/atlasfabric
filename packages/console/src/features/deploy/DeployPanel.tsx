import { useEffect, useState } from "react";
import { Button, Card } from "@atlaswork/atlasfabric";
import { deployModel, pullModel, wizardErrorInfo } from "../../api/wizard";
import "../packs/packs.css";
import "./deploy.css";

/* P2 槽位4 — 旧版部署表单（legacy deploy.js 行为契约逐一延续；折叠区承载）：
 * - /deploy 与 /pull 后端对逻辑失败也返回 HTTP 200——必须判 status：
 *   deploy 成功仅 {switched, already_active}（其余为失败，含
 *   Unsupported type / Unknown model / Invalid transition）；pull 成功仅
 *   {pulled}。HTTP 非 2xx 同样失败（error || message 提取）。
 * - 重型操作显式确认：deploy=GPU 资源承诺；pull=网络与磁盘密集；取消零请求。
 * - in-flight 不定进度消息（不伪造百分比），响应后替换为结果文本（保留可见）。
 * - 成功 deploy → store.switchTab('tab-inference')；pull 成功 → forceRefresh。
 * 静态表单无 snapshot 依赖——legacy deploy.js 同款（无 tabRenderers 注册）。 */

const ENGINE_LABELS: Record<string, string> = {
  vllm: "vLLM", llama_cpp: "llama.cpp",
};

interface ProgressState {
  kind: "progress" | "result";
  text: string;
  detail?: string;
  ok?: boolean;
}

type ConfirmState = {
  title: string;
  body: string;
  confirmLabel: string;
  action: () => Promise<void>;
} | null;

function storeApi(): { switchTab?: (t: string) => void; forceRefresh?: () => void } {
  return (window as unknown as {
    store?: { switchTab?: (t: string) => void; forceRefresh?: () => void };
  }).store ?? {};
}

export function DeployPanel() {
  const [depName, setDepName] = useState("");
  const [depType, setDepType] = useState("vllm");
  const [pullName, setPullName] = useState("");
  const [pullFw, setPullFw] = useState("ollama");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<"deploy" | "pull" | null>(null);
  const [progress, setProgress] = useState<ProgressState | null>(null);
  const [confirmState, setConfirmState] = useState<ConfirmState>(null);

  // 确认弹窗 Esc 取消（legacy ui.js 同款；打开期间挂监听）
  useEffect(() => {
    if (!confirmState) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setConfirmState(null);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [confirmState]);

  async function runDeploy() {
    const name = depName.trim();
    setConfirmState(null);
    setBusy("deploy");
    setProgress({ kind: "progress", text: `正在部署 ${name}…` });
    try {
      const j = await deployModel({ name, type: depType }) as Record<string, unknown>;
      // 后端对逻辑失败也返回 HTTP 200——必须查 status
      const st = typeof j.status === "string" ? j.status : "";
      if (st !== "switched" && st !== "already_active") {
        // legacy 同式：j.message 优先，无 message → 未知状态短语
        throw new Error(typeof j.message === "string" && j.message ? j.message : `未知状态: ${st || "(空)"}`);
      }
      setProgress({ kind: "result", text: `${name} 部署完成`, detail: ENGINE_LABELS[depType] ?? depType, ok: true });
      setNote(`${name} 部署完成`);
      // legacy 顺序：先 forceRefresh（推理页快照含新模型）再切页
      storeApi().forceRefresh?.();
      storeApi().switchTab?.("tab-inference");
    } catch (err) {
      // HTTP 非 2xx：wizardErrorInfo 提取 body.error||message（legacy 同序）
      const msg = wizardErrorInfo(err).message;
      setProgress({ kind: "result", text: `${name} 部署失败`, detail: msg, ok: false });
      setNote(`部署失败：${msg}`);
    } finally {
      setBusy(null);
    }
  }

  async function runPull() {
    const name = pullName.trim();
    setConfirmState(null);
    setBusy("pull");
    setProgress({ kind: "progress", text: `正在拉取 ${name}…` });
    try {
      const j = await pullModel({ name, framework: pullFw }) as Record<string, unknown>;
      const st = typeof j.status === "string" ? j.status : "";
      if (st === "pulled") {
        setProgress({ kind: "result", text: `${name} 拉取完成`, detail: typeof j.message === "string" ? j.message : "", ok: true });
        setNote(`${name} 拉取完成`);
        storeApi().forceRefresh?.();
      } else {
        const emsg = typeof j.message === "string" && j.message ? j.message : "未知结果";
        setProgress({ kind: "result", text: `${name} 拉取未完成`, detail: emsg, ok: false });
        setNote(`拉取未完成：${emsg}`);
      }
    } catch (err) {
      const msg = wizardErrorInfo(err).message;
      setProgress({ kind: "result", text: `${name} 拉取失败`, detail: msg, ok: false });
      setNote(`拉取失败：${msg}`);
    } finally {
      setBusy(null);
    }
  }

  function requestDeploy() {
    const name = depName.trim();
    if (!name) { setNote("请输入模型名称"); return; }
    setConfirmState({
      title: "部署模型",
      body: `将部署 ${name}（${ENGINE_LABELS[depType] ?? depType}）。后端自动生成 YAML 并切换，将占用 GPU 资源，可能耗时数十秒加载权重。确定？`,
      confirmLabel: "确认部署",
      action: runDeploy,
    });
  }

  function requestPull() {
    const name = pullName.trim();
    if (!name) { setNote("请输入模型名称"); return; }
    setConfirmState({
      title: "拉取模型",
      body: `将拉取 ${name}（${pullFw}）。网络与磁盘密集，可能耗时数分钟。确定？`,
      confirmLabel: "确认拉取",
      action: runPull,
    });
  }

  return (
    <details className="af-deploy__ext">
      <summary>
        <span className="af-deploy__ext-title">扩展 · 部署（旧版表单）</span>
        <span className="af-badge" title="部署 = 能力包的扩展形态：模型获取进入统一底座后由引擎适配器接管">旧版</span>
      </summary>
      <p className="af-packs__note" role="status" aria-live="polite">{note}</p>

      <div className="af-packs__grid">
        <Card title="部署模型" actions={<span className="af-packs__count">生成 YAML 并切换</span>}>
          <div>
            <label className="af-packs__label" htmlFor="af-dep-name">模型名称</label>
            <input id="af-dep-name" type="text" className="af-packs__input af-packs__mono"
              placeholder="如 qwen2.5:7b" autoComplete="off" spellCheck={false}
              value={depName} onChange={(e) => setDepName(e.target.value)} />
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-dep-type">引擎类型</label>
            <select id="af-dep-type" className="af-packs__input" aria-label="引擎类型"
              value={depType} onChange={(e) => setDepType(e.target.value)}>
              <option value="vllm">vLLM</option>
              <option value="llama_cpp">llama.cpp</option>
            </select>
          </div>
          <p className="af-packs__hint">后端自动生成 YAML 并分配端口与显存。其他引擎（SGLang / NInfer / Ollama 服务）请在 models.d/ 手动编写 YAML 后用 switch 加载。</p>
          <div className="af-wiz__actions">
            <Button variant="primary" disabled={busy !== null} onClick={requestDeploy}>部署并切换</Button>
          </div>
        </Card>

        <Card title="拉取模型" actions={<span className="af-packs__count">下载权重到本地磁盘</span>}>
          <div>
            <label className="af-packs__label" htmlFor="af-pull-name">模型名称</label>
            <input id="af-pull-name" type="text" className="af-packs__input af-packs__mono"
              placeholder="如 qwen2.5:7b" autoComplete="off" spellCheck={false}
              value={pullName} onChange={(e) => setPullName(e.target.value)} />
          </div>
          <div>
            <label className="af-packs__label" htmlFor="af-pull-fw">框架</label>
            <select id="af-pull-fw" className="af-packs__input" aria-label="框架"
              value={pullFw} onChange={(e) => setPullFw(e.target.value)}>
              <option value="ollama">ollama</option>
              <option value="vllm">vllm</option>
              <option value="llama_cpp">llama_cpp</option>
            </select>
          </div>
          <p className="af-packs__hint">仅 ollama 框架支持拉取；vllm / llama_cpp 需手动下载。</p>
          <div className="af-wiz__actions">
            <Button variant="ghost" disabled={busy !== null} onClick={requestPull}>拉取</Button>
          </div>
        </Card>
      </div>

      {progress && (
        <Card title="任务进度">
          {progress.kind === "progress" ? (
            <p className="af-deploy__progress" role="status">{progress.text}</p>
          ) : (
            <p className={`af-deploy__result ${progress.ok ? "af-deploy__result--ok" : "af-packs__error"}`}>
              {progress.text}
              {progress.detail ? <> — <span className="af-packs__hint">{progress.detail}</span></> : null}
            </p>
          )}
        </Card>
      )}

      {confirmState && (
        <div className="af-packs__modal" role="dialog" aria-modal="true" aria-label={confirmState.title}>
          <Card title={confirmState.title}>
            <p className="af-packs__hint">{confirmState.body}</p>
            <div className="af-packs__modal-actions">
              <Button variant="primary" onClick={() => void confirmState.action()}>{confirmState.confirmLabel}</Button>
              <Button variant="ghost" onClick={() => setConfirmState(null)}>取消</Button>
            </div>
          </Card>
        </div>
      )}
    </details>
  );
}

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button, Card } from "@atlaswork/atlasfabric";
import { ApiError } from "../../api/client";
import {
  fetchConnectStatus,
  applyConnect,
  rollbackConnect,
  type ConnectClient,
} from "../../api/connect";
import { fetchSecurityStatus } from "../../api/security";
import "./connect.css";

/* P2 槽位2 — connect 岛（legacy connect.js 行为契约逐一延续）：
 * - 进入页面只 GET（status + security 元数据），不改配置；
 * - 托管/回退显式确认（confirmed:true）+ expected_revision CAS；
 * - 409 → 专用提示 + 关弹窗 + 重读状态，绝不自动重试；
 * - 401 专用提示，不被通用错误覆盖；
 * - api_key 一次性：请求发出即清空、弹窗关闭/切页即清空，不进任何存储；
 * - 成功/回退提示需重启客户端；不展示原配置正文或旧 URL。
 * active prop（岛入口经 store.tab_active 派发）：false = 已切离本子页
 * ——关弹窗、清一次性输入（legacy「切页不留一次性输入」同语义）。 */

const CLIENT_LABEL: Record<string, string> = { claude: "Claude Code", codex: "Codex" };

const STATE_COPY: Record<string, string> = {
  managed: "已托管",
  unmanaged: "未托管（现有配置将保留）",
  missing_file: "未创建配置文件",
  missing_directory: "客户端目录不存在（首次接入将创建）",
  conflict: "状态冲突 — 配置被外部修改，需人工处理后重试",
};

const TARGET_COPY: Record<string, string> = {
  this_gateway: "本机网关",
  other: "指向其他服务",
  unset: "未配置",
  unknown: "未知",
};

interface ModalState {
  action: "apply" | "rollback";
  client: ConnectClient;
  revision: string;
}

export function ConnectPanel({ active = true, activeSeq = 0 }: {
  active?: boolean;
  /** 岛侧 tab_active 事件序号——每次事件 +1，保证「切离清一次性输入」在同值
   * active 下也必跑一次 effect（legacy connect.js 每事件无条件 closeModal）。 */
  activeSeq?: number;
}) {
  const qc = useQueryClient();
  const statusQ = useQuery({
    queryKey: ["connect-status"],
    queryFn: fetchConnectStatus,
    retry: 1,
    refetchOnWindowFocus: false,
  });
  // 密钥元数据（仅 id/名称；明文永不回显）——与「鉴权」页共享同一 query 缓存
  const keysQ = useQuery({
    queryKey: ["security-status"],
    queryFn: fetchSecurityStatus,
    retry: 1,
    refetchOnWindowFocus: false,
  });
  const [modal, setModal] = useState<ModalState | null>(null);
  const [keyId, setKeyId] = useState("");
  const [keyPlain, setKeyPlain] = useState("");
  const [modalMsg, setModalMsg] = useState("");
  const [note, setNote] = useState("");          // 动作反馈（toast 等价面）
  const [copyNote, setCopyNote] = useState("");  // 示例复制状态（connExampleStatus）
  const openaiRef = useRef<HTMLElement>(null);
  const anthropicRef = useRef<HTMLElement>(null);

  // 切页不留一次性输入（legacy connect.js:275-281 tab_active else 分支同语义；
  // 以 activeSeq 触发——同值 active 的重复切离事件也要清）
  useEffect(() => {
    if (!active) {
      setModal(null);
      setKeyId("");
      setKeyPlain("");
      setModalMsg("");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- activeSeq 是事件信号，active 是其时的判定值
  }, [activeSeq]);

  // Esc 关弹窗（legacy 同款；一次性输入随关即清，不留组件态内存）
  useEffect(() => {
    if (!modal) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        setModal(null);
        setModalMsg("");
        setKeyId("");
        setKeyPlain("");
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [modal]);

  function openModal(action: "apply" | "rollback", client: ConnectClient, revision: string) {
    setModal({ action, client, revision });
    setKeyId("");
    setKeyPlain("");
    setModalMsg("");
  }

  function close() {
    setModal(null); // 一次性输入随 state 卸载，不残留
    setModalMsg("");
    // 内存面也清（legacy 关闭即销毁 DOM input；React 态里不留明文副本）
    setKeyId("");
    setKeyPlain("");
  }

  async function submit() {
    if (!modal) return;
    const m = modal;
    // legacy 同款：下拉无空选项，首个 key 默认生效（openModal 构建 opts 无空白项）
    const effectiveKeyId = keyId || keys[0]?.id || "";
    if (m.action === "apply" && (!effectiveKeyId || !keyPlain)) {
      setModalMsg("请选择密钥并粘贴明文");
      return;
    }
    setModalMsg("");
    // 一次性明文：请求发出即清空（legacy submit 末尾同语义）
    const sentKeyPlain = keyPlain;
    setKeyPlain("");
    try {
      if (m.action === "apply") {
        await applyConnect({
          client: m.client, expectedRevision: m.revision,
          keyId: effectiveKeyId, apiKey: sentKeyPlain,
        });
      } else {
        await rollbackConnect({ client: m.client, expectedRevision: m.revision });
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        // 401 专用提示，不被通用错误覆盖
        setNote("401：请求被拒绝 — 请刷新页面后重试");
        return;
      }
      if (err instanceof ApiError && err.status === 409) {
        // 状态已变：重读重确认，绝不自动重试
        setNote("配置已在外部变化（409）— 已重读状态，请重新确认");
        close();
        await qc.invalidateQueries({ queryKey: ["connect-status"] });
        return;
      }
      const message = err instanceof ApiError ? serverErrorText(err) : String(err);
      setNote(`操作失败：${message}`);
      setModalMsg(`失败：${message}`);
      return;
    }
    const verb = m.action === "apply" ? "已写入" : "已回退";
    setNote(`${verb} — 需重启 ${CLIENT_LABEL[m.client] ?? m.client} 生效`);
    close();
    // 成功后重读 status（不凭变更响应推断实际状态——legacy loadStatus 同款）
    await qc.invalidateQueries({ queryKey: ["connect-status"] });
  }

  const clients = statusQ.data?.clients ?? [];
  const keys = keysQ.data?.keys ?? [];
  const origin = window.location?.origin ?? "";

  return (
    <>
      <Card
        title="本机客户端接入"
        actions={<span className="af-conn__count">写前确认 + 备份回退</span>}
      >
        <p className="af-conn__sub">把 Claude Code / Codex 指向本网关 — 进入本页不修改任何配置</p>
        <p className="af-conn__note" role="status" aria-live="polite">{note}</p>
        {statusQ.isPending && (
          <div className="af-conn__skeleton"><div className="af-conn__skeleton-row" /></div>
        )}
        {statusQ.error && (
          <p className="af-conn__hint">状态读取失败 — {serverErrorText(statusQ.error)}</p>
        )}
        {!statusQ.isPending && !statusQ.error && clients.length === 0 && (
          <p className="af-conn__hint">暂无客户端状态</p>
        )}
        {clients.length > 0 && (
          <>
            <p className="af-conn__hint">托管会把客户端配置指向本网关（保留其余设置；写入前自动备份，可一键回退）。配置写入后需重启对应客户端生效。</p>
            {clients.map((c) => (
              <div className="af-conn__row" key={c.client}>
                <div className="af-conn__row-label">
                  <b>{CLIENT_LABEL[c.client] ?? c.client}</b>
                  <span className="af-conn__hint">
                    {STATE_COPY[c.state] ?? c.state} · 指向：{TARGET_COPY[c.target] ?? c.target}
                  </span>
                </div>
                <div>
                  {c.state === "managed" ? (
                    <Button variant="ghost" onClick={() => openModal("rollback", c.client, c.revision)}>回退</Button>
                  ) : c.state !== "conflict" ? (
                    <Button variant="primary" onClick={() => openModal("apply", c.client, c.revision)}>托管到本网关</Button>
                  ) : null}
                </div>
              </div>
            ))}
          </>
        )}
      </Card>

      {modal && (
        <div className="af-conn__modal" role="dialog" aria-modal="true"
          aria-label={modal.action === "apply" ? "托管确认" : "回退确认"}>
          <Card
            title={modal.action === "apply"
              ? `托管 ${CLIENT_LABEL[modal.client] ?? modal.client} 到本网关`
              : `回退 ${CLIENT_LABEL[modal.client] ?? modal.client} 配置`}
            actions={<span className="af-conn__count">点击确认才写入；写入前自动备份原配置</span>}
          >
            {modal.action === "apply" && (
              <>
                <label className="af-conn__hint" htmlFor="af-conn-key-id">使用已有 API 密钥（仅名称可选；明文不回显）</label>
                <select id="af-conn-key-id" className="af-conn__select" aria-label="使用已有 API 密钥"
                  value={keyId || keys[0]?.id || ""} onChange={(e) => setKeyId(e.target.value)}>
                  {keys.map((k) => (
                    <option key={k.id} value={k.id}>{k.name}</option>
                  ))}
                </select>
                <label className="af-conn__hint" htmlFor="af-conn-key-plain">粘贴该密钥的明文（仅本次写入使用，关闭即清空）</label>
                <input id="af-conn-key-plain" type="password" className="af-conn__input" aria-label="粘贴该密钥的明文"
                  autoComplete="off" placeholder="sk-…" value={keyPlain}
                  onChange={(e) => setKeyPlain(e.target.value)} />
                <p className="af-conn__hint">遗失明文请在「鉴权」页重建密钥；接入不生成新密钥、不找回明文。</p>
              </>
            )}
            <p className="af-conn__hint">确认后需要重启客户端加载新配置。</p>
            <div className="af-conn__modal-actions">
              <Button variant={modal.action === "apply" ? "primary" : "ghost"}
                onClick={() => void submit()}>
                确认{modal.action === "apply" ? "写入" : "回退"}
              </Button>
              <Button variant="ghost" onClick={close}>取消</Button>
            </div>
            <p className="af-conn__hint">{modalMsg}</p>
          </Card>
        </div>
      )}

      <Card title="手动接入">
        <p className="af-conn__hint">以下地址使用当前控制台的网关地址；只复制 Base URL，不含密钥。</p>
        <div className="af-conn__example">
          <b>OpenAI Base URL</b>
          <code ref={openaiRef}>{origin}/v1</code>
          <Button variant="ghost"
            onClick={() => void copyExample(openaiRef, setCopyNote)}
            aria-label="复制 OpenAI Base URL">复制</Button>
        </div>
        <div className="af-conn__example">
          <b>Anthropic Base URL</b>
          <code ref={anthropicRef}>{origin}</code>
          <Button variant="ghost"
            onClick={() => void copyExample(anthropicRef, setCopyNote)}
            aria-label="复制 Anthropic Base URL">复制</Button>
        </div>
        <p className="af-conn__hint" role="status">{copyNote}</p>
      </Card>
    </>
  );
}

/** 复制 Base URL（legacy copyExample 同款回退链：clipboard → selection 选中 → 提示手动）。 */
async function copyExample(
  elRef: React.RefObject<HTMLElement | null>,
  setNote: (s: string) => void,
) {
  const el = elRef.current;
  if (!el) return;
  try {
    await navigator.clipboard.writeText(el.textContent ?? "");
    setNote("已复制 Base URL");
  } catch {
    const selection = window.getSelection && window.getSelection();
    if (!selection || !document.createRange || !el.textContent) {
      setNote("剪贴板不可用，请手动复制地址。");
      return;
    }
    const range = document.createRange();
    range.selectNodeContents(el);
    selection.removeAllRanges();
    selection.addRange(range);
    setNote("已选中地址，请使用系统复制。");
  }
}

/** 服务端错误信息提取（error 字段优先；与 AnomalyPanel.serverErrorText 同式）。 */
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

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Button, Card } from "@atlaswork/ui-kit";
import { ApiError } from "../../api/client";
import {
  createSecurityKey,
  enableSecurity,
  fetchSecurityStatus,
  revokeSecurityKey,
  type SecurityStatus,
} from "../../api/security";

function errText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 401) return "401：请求被拒绝 — 请刷新页面后重试";
    return e.message.replace(/^API \d+:\s*/, "") || `HTTP ${e.status}`;
  }
  return String(e);
}

/** 三态分立（legacy security.js 行为契约）：active=存储可用 / policy=新策略 /
 * enforced=实际拦截。policy off = 本机免密推理（诚实呈现，不粉饰）。 */
function statusBadges(s: SecurityStatus) {
  return (
    <div className="af-sec__badges">
      <Badge tone={s.active ? "ok" : "crit"}>
        {s.active ? "密钥存储可用" : "未初始化"}
      </Badge>
      {s.policy === "all" && <Badge tone="info">策略 all（新请求需 key）</Badge>}
      {s.policy === "off" && <Badge tone="warn">策略 off（本机免密推理，无 key 门禁）</Badge>}
      {s.policy === null && <Badge tone="neutral">策略未设置</Badge>}
      <Badge tone={s.enforced ? "ok" : "neutral"}>{s.enforced ? "已拦截" : "未拦截"}</Badge>
    </div>
  );
}

export function SecurityPanel() {
  const qc = useQueryClient();
  const status = useQuery({
    queryKey: ["security-status"],
    queryFn: fetchSecurityStatus,
  });
  const { data: s, isPending } = status;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 查询失败与变更失败统一呈现（401 → 统一提示，legacy 行为契约）。
  const queryError = status.error ? errText(status.error) : null;
  const shownError = error ?? queryError;
  const [reveal, setReveal] = useState<string | null>(null);
  const [keyName, setKeyName] = useState("");

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      // 策略/密钥变更后重读 status，不凭变更响应推断实际鉴权（legacy 契约）。
      await qc.invalidateQueries({ queryKey: ["security-status"] });
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  }

  const onEnable = () =>
    run(async () => {
      const { data } = await enableSecurity(true);
      if (data.key) setReveal(data.key);
    });
  const onDisable = () => run(async () => { await enableSecurity(false); });
  const onCreate = () =>
    run(async () => {
      const { data } = await createSecurityKey(keyName.trim() || undefined);
      setReveal(data.key);
      setKeyName("");
    });
  const onRevoke = (id: string) => {
    // 最后一把有效 key：吊销即删除，先警告（legacy 行为契约）。
    if (s && s.key_count <= 1 && !window.confirm("这是最后一把有效 key — 吊销即删除，继续？")) {
      return;
    }
    void run(async () => { await revokeSecurityKey(id); });
  };

  if (isPending) {
    return (
      <Card title="鉴权">
        <p className="af-sec__pending">加载中…</p>
      </Card>
    );
  }
  if (!s) {
    return (
      <Card title="鉴权">
        <p className="af-sec__pending">鉴权状态不可用{shownError ? ` — ${shownError}` : ""}</p>
      </Card>
    );
  }

  return (
    <>
      <Card
        title="鉴权状态"
        actions={<span className="af-sec__count">
          {s.effective_keys ?? s.key_count} 把有效 key{s.effective_keys != null && s.effective_keys !== s.key_count ? `（共 ${s.key_count} 把）` : ""}
        </span>}
      >
        {statusBadges(s)}
        {s.active && (s.effective_keys ?? s.key_count) === 0 && (
          <p className="af-sec__hint">已初始化但无有效 key — 开启鉴权将生成首个 key。</p>
        )}
        <div className="af-sec__actions">
          <Button variant="primary" disabled={busy} onClick={onEnable}>开启鉴权</Button>
          <Button disabled={busy} onClick={onDisable}>关闭新策略</Button>
        </div>
        {error && <p className="af-sec__error" role="alert">{error}</p>}
      </Card>

      <Card title="API 密钥">
        <p className="af-sec__hint">库内只存摘要 — 明文仅在创建时回显一次。</p>
        {s.keys.length === 0 ? (
          <p className="af-sec__pending">暂无有效 key。</p>
        ) : (
          <ul className="af-sec__keys">
            {s.keys.map((k) => (
              <li key={k.id} className="af-sec__key-row">
                <span className="af-sec__key-name">{k.name}</span>
                <span className="af-sec__key-date">{k.created_at}</span>
                <Button variant="danger" disabled={busy} onClick={() => onRevoke(k.id)}>
                  吊销
                </Button>
              </li>
            ))}
          </ul>
        )}
        <div className="af-sec__actions">
          <input
            type="text"
            className="af-sec__input"
            placeholder="key 名称（默认 inferfabric-app）"
            value={keyName}
            onChange={(e) => setKeyName(e.target.value)}
          />
          <Button variant="primary" disabled={busy} onClick={onCreate}>创建密钥</Button>
        </div>
        {reveal && (
          <div className="af-sec__reveal" role="alert">
            <p className="af-sec__hint">⚠ 明文仅本次显示 — 请立即复制保存，关闭后无法找回：</p>
            <p className="af-sec__token">{reveal}</p>
            <div className="af-sec__actions">
              <Button onClick={() => void navigator.clipboard?.writeText(reveal)}>
                复制
              </Button>
              <Button onClick={() => setReveal(null)}>已保存，关闭</Button>
            </div>
          </div>
        )}
        {error && <p className="af-sec__error" role="alert">{error}</p>}
      </Card>
    </>
  );
}

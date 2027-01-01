// Phase 6 N4（T-30 / AC-30a–d）：企业代理与出站网络管理卡。
// 严格区分「已保存配置（network.json）」与「运行实例生效快照（CLI/环境优先）」；
// 凭据永不回显明文、保存采用 keep/replace/clear 显式意图；CAS expected_revision 并发保护；
// 预览零副作用、连接测试须用户确认且零模型生成。
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Badge, Button, Card } from "@atlaswork/ui-kit";
import {
  fetchNetworkStatus,
  previewNetworkEgress,
  saveNetworkConfig,
  testNetworkConnection,
  type CredentialAction,
  type GlobalProxyMode,
  type NetworkPreviewResult,
  type NetworkStatus,
  type NetworkTestResult,
  type ProviderProxyMode,
} from "../../api/network";
import { ApiError, apiErrorMessage } from "../../api/client";

const MODE_LABELS: Record<string, string> = {
  direct: "直连（direct）",
  environment: "进程环境变量（environment）",
  manual: "手动代理（manual）",
  invalid: "配置无效",
};

export function NetworkProxyCard() {
  const qc = useQueryClient();
  const netQ = useQuery({ queryKey: ["network-status"], queryFn: fetchNetworkStatus });
  const data: NetworkStatus | undefined = netQ.data;

  const [mode, setMode] = useState<GlobalProxyMode>("direct");
  const [httpProxy, setHttpProxy] = useState("");
  const [httpsProxy, setHttpsProxy] = useState("");
  const [noProxyText, setNoProxyText] = useState("");
  const [caBundle, setCaBundle] = useState("");
  const [providers, setProviders] = useState<Record<string, { proxy_mode: ProviderProxyMode }>>({});
  const [credAction, setCredAction] = useState<CredentialAction>("keep");
  const [credUser, setCredUser] = useState("");
  const [credPass, setCredPass] = useState("");
  const [confirmWildcard, setConfirmWildcard] = useState(false);

  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [conflictRev, setConflictRev] = useState<number | null>(null);

  const [selectedProv, setSelectedProv] = useState("");
  const [previewRes, setPreviewRes] = useState<NetworkPreviewResult | null>(null);
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  const [testConfirmed, setTestConfirmed] = useState(false);
  const [testBusy, setTestBusy] = useState(false);
  const [testRes, setTestRes] = useState<NetworkTestResult | null>(null);
  const [testErr, setTestErr] = useState<string | null>(null);

  useEffect(() => {
    if (!data) return;
    const savedMode = data.saved.mode === "invalid" ? "direct" : data.saved.mode;
    setMode(savedMode);
    setHttpProxy(data.saved.http ?? "");
    setHttpsProxy(data.saved.https ?? "");
    setNoProxyText((data.saved.no_proxy ?? []).join(", "));
    setCaBundle(data.saved.ca_bundle ?? "");
    setProviders(data.saved.providers ?? {});
    setCredAction("keep");
    setCredUser("");
    setCredPass("");
    setConfirmWildcard(false);
    setSelectedProv((prev) => prev || data.registered_providers[0] || "");
  }, [data]);

  const parsedNoProxy = noProxyText
    .split(/[,\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
  const hasWildcard = parsedNoProxy.includes("*");

  const onSave = async () => {
    if (!data) return;
    setSaving(true);
    setSaveMsg(null);
    setSaveErr(null);
    setConflictRev(null);
    try {
      const updated = await saveNetworkConfig({
        expected_revision: data.revision,
        proxy: {
          mode,
          http: httpProxy.trim() || null,
          https: httpsProxy.trim() || null,
          no_proxy: parsedNoProxy,
          ca_bundle: caBundle.trim() || null,
        },
        providers,
        credential_action: credAction,
        ...(credAction === "replace"
          ? { credential_username: credUser, credential_password: credPass }
          : {}),
        ...(hasWildcard ? { confirm_wildcard_bypass: confirmWildcard } : {}),
      });
      setCredAction("keep");
      setCredUser("");
      setCredPass("");
      setSaveMsg(`已保存网络策略（revision ${updated.revision}）`);
      await qc.invalidateQueries({ queryKey: ["network-status"] });
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        try {
          const j = JSON.parse(e.body ?? "{}") as { current_revision?: number };
          setConflictRev(j.current_revision ?? null);
        } catch {
          setConflictRev(null);
        }
        setSaveErr("检测到并发修改冲突（409），请重新加载最新配置后再提交。");
      } else {
        setSaveErr(apiErrorMessage(e));
      }
    } finally {
      setSaving(false);
    }
  };

  const onPreview = async () => {
    if (!selectedProv) return;
    setPreviewErr(null);
    try {
      const res = await previewNetworkEgress(selectedProv, {
        proxy: {
          mode,
          http: httpProxy.trim() || null,
          https: httpsProxy.trim() || null,
          no_proxy: parsedNoProxy,
          ca_bundle: caBundle.trim() || null,
        },
        providers,
      });
      setPreviewRes(res);
    } catch (e) {
      setPreviewErr(apiErrorMessage(e));
    }
  };

  const onTest = async () => {
    if (!data || !selectedProv || !testConfirmed) return;
    setTestBusy(true);
    setTestErr(null);
    setTestRes(null);
    try {
      const res = await testNetworkConnection(selectedProv, data.revision);
      setTestRes(res);
    } catch (e) {
      setTestErr(apiErrorMessage(e));
    } finally {
      setTestBusy(false);
    }
  };

  return (
    <Card
      title="企业代理与出站网络"
      actions={
        data ? (
          <span className="af-conn__row" data-testid="network-status-badges">
            <span data-testid="network-saved-badge">
              <Badge tone={data.config_valid ? "ok" : "warn"}>
                已保存：{MODE_LABELS[data.saved.mode] ?? data.saved.mode}（rev {data.revision}）
              </Badge>
            </span>
            <span data-testid="network-runtime-badge">
              <Badge tone={data.runtime.overridden_by ? "warn" : "neutral"}>
                运行实例：{MODE_LABELS[data.runtime.effective_mode] ?? data.runtime.effective_mode}
                （来源 {data.runtime.mode_source}）
              </Badge>
            </span>
          </span>
        ) : null
      }
    >
      {netQ.isError && (
        <p className="af-product__muted" role="alert" data-testid="network-load-error">
          网络配置暂不可用 — {apiErrorMessage(netQ.error)}
        </p>
      )}
      {data && (
        <div className="af-product" data-testid="network-proxy-panel">
          {!data.config_valid && (
            <p className="af-product__warn" role="alert" data-testid="network-invalid-banner">
              本地 network.json 配置异常（{data.error_code ?? "config_invalid"}），外部推理已 fail-closed 保护；请修正后重新保存。
            </p>
          )}
          {data.runtime.overridden_by && (
            <p className="af-product__warn" role="alert" data-testid="network-override-banner">
              当前运行实例由 {data.runtime.overridden_by === "cli" ? "启动参数 --proxy-mode" : "启动环境 ATLASFABRIC_PROXY_MODE"} 覆盖为
              「{data.runtime.effective_mode}」，高于已保存值「{data.saved.mode}」。修改启动环境或参数需重启网关生效。
            </p>
          )}
          <p className="af-product__muted" data-testid="network-scope-note">
            {data.runtime.scope_note}
          </p>

          <div className="af-conn__row">
            <label htmlFor="network-mode-select">保存模式</label>
            <select
              id="network-mode-select"
              data-testid="network-mode-select"
              value={mode}
              onChange={(e) => setMode(e.target.value as GlobalProxyMode)}
            >
              <option value="direct">直连（direct）</option>
              <option value="environment">进程环境变量（environment）</option>
              <option value="manual">手动代理（manual）</option>
            </select>
          </div>

          {mode === "manual" && (
            <>
              <div className="af-conn__row">
                <label htmlFor="network-http-proxy">HTTP 代理</label>
                <input
                  id="network-http-proxy"
                  data-testid="network-http-input"
                  type="text"
                  placeholder="http://proxy.example.test:8080"
                  value={httpProxy}
                  onChange={(e) => setHttpProxy(e.target.value)}
                />
              </div>
              <div className="af-conn__row">
                <label htmlFor="network-https-proxy">HTTPS 代理</label>
                <input
                  id="network-https-proxy"
                  data-testid="network-https-input"
                  type="text"
                  placeholder="http://proxy.example.test:8080"
                  value={httpsProxy}
                  onChange={(e) => setHttpsProxy(e.target.value)}
                />
              </div>
              <div className="af-conn__row">
                <label htmlFor="network-no-proxy">NO_PROXY 绕行</label>
                <input
                  id="network-no-proxy"
                  data-testid="network-noproxy-input"
                  type="text"
                  placeholder="localhost, .internal.example.test, 10.20.0.0/16"
                  value={noProxyText}
                  onChange={(e) => setNoProxyText(e.target.value)}
                />
              </div>
              {hasWildcard && (
                <label className="af-conn__row" data-testid="network-wildcard-confirm">
                  <input
                    type="checkbox"
                    checked={confirmWildcard}
                    onChange={(e) => setConfirmWildcard(e.target.checked)}
                  />
                  确认独立 * 将绕行全部外部目标（关闭代理生效）
                </label>
              )}
              <div className="af-conn__row">
                <label htmlFor="network-ca-select">企业 CA 证书</label>
                <select
                  id="network-ca-select"
                  data-testid="network-ca-select"
                  value={caBundle}
                  onChange={(e) => setCaBundle(e.target.value)}
                >
                  <option value="">（使用系统默认根证书）</option>
                  {data.available_ca_bundles.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="af-conn__row" data-testid="network-cred-section">
                <span>代理 Basic 凭据：{data.saved.credential_set ? `已配置（${data.saved.credential_id}）` : "未配置"}</span>
                <select
                  aria-label="凭据变更意图"
                  data-testid="network-cred-action"
                  value={credAction}
                  onChange={(e) => setCredAction(e.target.value as CredentialAction)}
                >
                  <option value="keep">保留现有凭据</option>
                  <option value="replace">设置/轮换新凭据</option>
                  <option value="clear">清除凭据</option>
                </select>
              </div>
              {credAction === "replace" && (
                <div className="af-conn__row" data-testid="network-cred-inputs">
                  <input
                    type="text"
                    placeholder="代理用户名"
                    data-testid="network-cred-user"
                    value={credUser}
                    onChange={(e) => setCredUser(e.target.value)}
                  />
                  <input
                    type="password"
                    placeholder="代理密码（不回显）"
                    data-testid="network-cred-pass"
                    value={credPass}
                    onChange={(e) => setCredPass(e.target.value)}
                  />
                </div>
              )}
            </>
          )}

          {data.registered_providers.length > 0 && (
            <div data-testid="network-provider-overrides">
              <p className="af-product__muted">按供应商覆盖策略（缺省 inherit 跟随全局）：</p>
              {data.registered_providers.map((pid) => {
                const cur = providers[pid]?.proxy_mode ?? "inherit";
                return (
                  <div key={pid} className="af-conn__row">
                    <span>{pid}</span>
                    <select
                      aria-label={`供应商 ${pid} 代理模式`}
                      data-testid={`network-provider-mode-${pid}`}
                      value={cur}
                      onChange={(e) =>
                        setProviders((prev) => ({
                          ...prev,
                          [pid]: { proxy_mode: e.target.value as ProviderProxyMode },
                        }))
                      }
                    >
                      <option value="inherit">跟随全局（inherit）</option>
                      <option value="direct">直连（direct）</option>
                      <option value="environment">环境（environment）</option>
                      <option value="manual">手动（manual）</option>
                    </select>
                  </div>
                );
              })}
            </div>
          )}

          <div className="af-conn__row">
            <Button variant="primary" disabled={saving} data-testid="network-save-btn" onClick={() => void onSave()}>
              保存网络配置
            </Button>
            {conflictRev !== null && (
              <Button
                data-testid="network-reload-btn"
                onClick={() => {
                  setConflictRev(null);
                  setSaveErr(null);
                  void qc.invalidateQueries({ queryKey: ["network-status"] });
                }}
              >
                重新加载最新代（rev {conflictRev}）
              </Button>
            )}
          </div>
          {saveMsg && <p className="af-product__muted" data-testid="network-save-ok">{saveMsg}</p>}
          {saveErr && <p className="af-product__warn" role="alert" data-testid="network-save-error">{saveErr}</p>}

          {data.registered_providers.length > 0 && (
            <div className="af-conn__row" data-testid="network-diag-tools">
              <select
                aria-label="选择诊断供应商"
                data-testid="network-diag-provider"
                value={selectedProv}
                onChange={(e) => setSelectedProv(e.target.value)}
              >
                {data.registered_providers.map((pid) => (
                  <option key={pid} value={pid}>{pid}</option>
                ))}
              </select>
              <Button data-testid="network-preview-btn" onClick={() => void onPreview()}>
                预览出口（零网络）
              </Button>
              <label>
                <input
                  type="checkbox"
                  data-testid="network-test-confirm"
                  checked={testConfirmed}
                  onChange={(e) => setTestConfirmed(e.target.checked)}
                />
                确认仅测连接阶段
              </label>
              <Button
                disabled={!testConfirmed || testBusy}
                data-testid="network-test-btn"
                onClick={() => void onTest()}
              >
                测试连接（已保存 rev {data.revision}）
              </Button>
            </div>
          )}
          {previewRes && (
            <div className="af-product__output" data-testid="network-preview-result">
              {`预览（rev ${previewRes.revision}，零副作用）：route=${previewRes.route} mode=${previewRes.mode} source=${previewRes.mode_source} reason=${previewRes.reason}`}
            </div>
          )}
          {previewErr && <p className="af-product__warn" role="alert">{previewErr}</p>}
          {testRes && (
            <div className="af-product__output" data-testid="network-test-result">
              {`连接诊断（rev ${testRes.revision}，零模型生成）：ok=${String(testRes.ok)} route=${testRes.route} stage=${testRes.stage} reason=${testRes.reason} (${testRes.duration_ms}ms)`}
            </div>
          )}
          {testErr && <p className="af-product__warn" role="alert">{testErr}</p>}
        </div>
      )}
    </Card>
  );
}

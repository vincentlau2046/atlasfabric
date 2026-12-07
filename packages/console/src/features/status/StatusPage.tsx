import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Button, Card } from "@atlaswork/ui-kit";
import { fetchGatewayStatus } from "../../api/af/status";
import { fetchAnomalies, type AnomalyEventView } from "../../api/af/anomalies";
import { fetchMetrics } from "../../api/af/metrics";
import {
  engineAction,
  fetchEnginesRuntime,
  fetchGpuView,
  opsReconcile,
  opsReset,
  type EngineActionVerdict,
  type EngineRuntime,
} from "../../api/af/engines";

const OWNERSHIP_LABEL: Record<string, string> = {
  owned: "自有", foreign: "外部", stopped: "未运行", unknown: "未知",
};
const OWNERSHIP_TONE: Record<string, "ok" | "warn" | "neutral" | "info"> = {
  owned: "ok", foreign: "warn", stopped: "neutral", unknown: "info",
};
const MODE_LABEL: Record<string, string> = { idle: "空闲", exclusive: "独占", shared: "共享" };

const SEVERITY_LABEL: Record<string, string> = {
  info: "信息", warning: "警告", error: "错误", critical: "严重",
};
const SEVERITY_TONE: Record<string, "ok" | "warn" | "neutral" | "info"> = {
  info: "neutral", warning: "warn", error: "warn", critical: "warn",
};
const CATEGORY_LABEL: Record<string, string> = {
  routing: "路由", model: "模型", auth: "鉴权", config: "配置", cloud: "云端",
};

function anomalyKey(e: AnomalyEventView): string {
  return e.id;
}

function verdictText(v: EngineActionVerdict): string {
  if (v.ok) return "";
  if (v.kind === "conflict") return `冲突（${v.error}${v.detail ? `：${v.detail}` : ""}）`;
  if (v.kind === "invalid") return `无效请求（${v.error}${v.issues.length ? `：${v.issues.join("；")}` : ""}）`;
  return `失败（${v.message}${v.status ? `，HTTP ${v.status}` : ""}）`;
}

function actionLabel(e: EngineRuntime): "wake" | "sleep" | "stop" | "start" | null {
  if (e.ownership === "foreign") return null; // 零信号红线：外部持有进程不发任何信号
  if (e.sleeping) return "wake";
  if (e.ownership === "owned") return "stop";
  if (e.ownership === "stopped") return "start";
  return null;
}

/** 状态页（③-3）：网关状态 + 引擎生命周期 + GPU + 运维操作 + 异常事件 + 指标
 * 实卡。不伪造数值：VRAM 读不到显示「不可用」而非 0；异常缓冲空显示
 * 「暂无异常事件」；外部持有引擎零信号（只读徽标）。 */
export function StatusPage() {
  const qc = useQueryClient();
  const { data: status, isError } = useQuery({
    queryKey: ["af-status"],
    queryFn: fetchGatewayStatus,
    refetchInterval: 5000,
  });
  const enginesQ = useQuery({
    queryKey: ["af-engines-runtime"],
    queryFn: fetchEnginesRuntime,
    refetchInterval: 5000,
  });
  const gpuQ = useQuery({
    queryKey: ["af-gpu"],
    queryFn: fetchGpuView,
    refetchInterval: 5000,
  });
  const anomaliesQ = useQuery({
    queryKey: ["af-anomalies"],
    queryFn: () => fetchAnomalies(20),
    refetchInterval: 10000,
  });
  const metricsQ = useQuery({
    queryKey: ["af-metrics-1h"],
    queryFn: () => fetchMetrics("1h"),
    refetchInterval: 15000,
  });
  const [opsOut, setOpsOut] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["af-engines-runtime"] });
    void qc.invalidateQueries({ queryKey: ["af-gpu"] });
  };

  async function doAction(id: string, action: "start" | "stop" | "sleep" | "wake", confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return;
    setActionErr(null);
    const v = await engineAction(id, action);
    if (!v.ok) setActionErr(`${id} ${action}：${verdictText(v)}`);
    invalidate();
  }

  async function doReconcile() {
    setActionErr(null);
    const v = await opsReconcile();
    setOpsOut(v.ok
      ? (v.result.actions as string[] | undefined)?.join("\n") ?? JSON.stringify(v.result)
      : `一致性校准失败：${verdictText(v)}`);
  }

  async function doReset() {
    if (!window.confirm("确认重置引擎域？将停止全部 AF 自有引擎并清空运行账本；不含 CUDA 清理。")) return;
    setActionErr(null);
    const v = await opsReset();
    setOpsOut(v.ok
      ? `已重置；停止引擎：${(v.result.stopped as string[] | undefined)?.join("、") || "（无）"}`
      : `重置失败：${verdictText(v)}`);
  }

  const vram = gpuQ.data;
  const vramText = vram && vram.vram_used_mb != null && vram.vram_total_mb != null
    ? `${vram.vram_used_mb} / ${vram.vram_total_mb} MB · 利用率 ${vram.util_pct ?? "—"}%`
    : "不可用";

  return (
    <div className="af-product">
      <Card title="网关状态">
        {isError ? (
          <p className="af-product__muted" data-testid="status-error" role="alert">无法连接网关（/api/status）</p>
        ) : !status ? (
          <p className="af-product__muted">加载中…</p>
        ) : (
          <dl className="af-product__kv">
            <div>
              <dt>版本</dt>
              <dd data-testid="status-version">{status.version}</dd>
            </div>
            <div>
              <dt>数据根</dt>
              <dd data-testid="status-root">{status.root || "—"}</dd>
            </div>
            <div>
              <dt>上游数</dt>
              <dd data-testid="status-upstreams">{status.upstreams}</dd>
            </div>
            <div>
              <dt>累计请求</dt>
              <dd data-testid="status-requests">{status.requests_total}</dd>
            </div>
          </dl>
        )}
      </Card>

      {/* 能力门控（0.1.9 C）：无能力折叠不渲染空壳——引擎/GPU 面板按
          /api/status capabilities 渲染；capabilities 缺失（旧网关形）维持现状。 */}
      <div data-testid="engine-block">
        {status?.capabilities?.engine_domain === false ? (
          <Card title="引擎生命周期">
            <p className="af-product__muted" data-testid="engine-block-offline">
              本机未启用——引擎域未启用（engines.json 无实例），引擎面板折叠。
            </p>
          </Card>
        ) : (
        <Card title="引擎生命周期">
        {enginesQ.isError ? (
          <p className="af-product__muted" data-testid="engine-block-error" role="alert">引擎视图读取失败（/api/engines）</p>
        ) : !enginesQ.data ? (
          <p className="af-product__muted">加载中…</p>
        ) : (
          <>
            {enginesQ.data.switch_target != null && (
              <p className="af-product__muted" data-testid="engine-switching" role="status">
                引擎切换进行中（目标：{enginesQ.data.switch_target}）——期间对非目标模型的请求返回 503，30 秒后可重试。
              </p>
            )}
            {Object.keys(enginesQ.data.engines).length === 0 ? (
              <p className="af-product__muted" data-testid="engine-block-empty">
                尚未配置引擎——引擎是 AF 自管的本机推理进程（启动/停止/睡眠/切换均经 AF 账本管理）。
              </p>
            ) : (
              <table className="af-table" data-testid="engine-table">
                <thead>
                  <tr><th>引擎</th><th>模型</th><th>端口</th><th>归属</th><th>健康</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {Object.entries(enginesQ.data.engines).map(([id, e]) => {
                    const act = actionLabel(e);
                    return (
                      <tr key={id} data-testid={`engine-row-${id}`}>
                        <td>{id}</td>
                        <td>{e.models.join("、")}</td>
                        <td>{e.port}</td>
                        <td><Badge tone={OWNERSHIP_TONE[e.ownership] ?? "neutral"}>{OWNERSHIP_LABEL[e.ownership] ?? e.ownership}</Badge></td>
                        <td>
                          {e.health ?? "—"}
                          {e.error && <span className="af-product__muted">（连续健康失败）</span>}
                          {e.sleeping && <Badge tone="info">睡眠中</Badge>}
                        </td>
                        <td>
                          {e.ownership === "foreign" ? (
                            <span className="af-badge af-badge--warn" data-testid={`engine-readonly-${id}`}
                                  title="端口由非 AF 账本进程持有：AF 不对其发送任何信号，仅只读观测。">
                              只读（外部持有）
                            </span>
                          ) : act === "start" ? (
                            <Button data-testid={`engine-start-${id}`} onClick={() => void doAction(id, "start")}>启动</Button>
                          ) : act === "wake" ? (
                            <Button variant="primary" data-testid={`engine-wake-${id}`}
                                    onClick={() => void doAction(id, "wake", `确认唤醒引擎 ${id}？唤醒 = 停止并重新部署（权重重载，需重新就绪）。`)}>
                              唤醒
                            </Button>
                          ) : act === "stop" ? (
                            <>
                              <Button variant="danger" data-testid={`engine-stop-${id}`}
                                      onClick={() => void doAction(id, "stop", `确认停止引擎 ${id}？将终止其进程组（SIGTERM → SIGKILL）。`)}>
                                停止
                              </Button>
                              {e.sleep_supported && (
                                <Button data-testid={`engine-sleep-${id}`} onClick={() => void doAction(id, "sleep")}>睡眠</Button>
                              )}
                            </>
                          ) : null}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
            {actionErr && <p className="af-product__muted" role="alert">{actionErr}</p>}
          </>
        )}
        </Card>
        )}
      </div>

      <div data-testid="gpu-block">
        {status?.capabilities?.gpu === false ? (
          <Card title="GPU 状态">
            <p className="af-product__muted" data-testid="gpu-block-offline">
              本机未启用——未检出可用 GPU（/api/gpu source 为唯一事实源），GPU 面板折叠。
            </p>
          </Card>
        ) : (
        <Card title="GPU 状态">
        {gpuQ.isError ? (
          <p className="af-product__muted" data-testid="gpu-block-error" role="alert">GPU 视图读取失败（/api/gpu）</p>
        ) : !gpuQ.data ? (
          <p className="af-product__muted">加载中…</p>
        ) : (
          <dl className="af-product__kv">
            <div>
              <dt>模式</dt>
              <dd data-testid="gpu-mode">{MODE_LABEL[gpuQ.data.mode] ?? gpuQ.data.mode}</dd>
            </div>
            <div>
              <dt>显存</dt>
              <dd data-testid="gpu-vram">{vramText}</dd>
            </div>
            {(gpuQ.data.exclusive.length > 0 || gpuQ.data.shared.length > 0) && (
              <div>
                <dt>占用引擎</dt>
                <dd>
                  {gpuQ.data.exclusive.length > 0 && <span>独占：{gpuQ.data.exclusive.join("、")} </span>}
                  {gpuQ.data.shared.length > 0 && <span>共享：{gpuQ.data.shared.join("、")}</span>}
                </dd>
              </div>
            )}
          </dl>
        )}
        {gpuQ.data?.external_hint && (
          <p className="af-product__muted" data-testid="gpu-external-hint" role="status">
            AF 空闲但显存占用较高——可能有 AF 之外的进程在使用 GPU（AF 不管理外部进程，仅提示）。
          </p>
        )}
        </Card>
        )}
      </div>

      <div data-testid="ops-block">
        <Card title="运维操作">
        <p className="af-product__muted" data-testid="ops-note">
          重置为降级运维：仅停止 AF 自有引擎并清空运行账本（运行态可再生成）；
          不含 CUDA 清理——显存碎片清理需在宿主机手动执行（如 nvidia-smi --gpu-reset）。
        </p>
        <div className="af-product__actions">
          <Button data-testid="ops-reconcile" onClick={() => void doReconcile()}>一致性校准</Button>
          <Button variant="danger" data-testid="ops-reset" onClick={() => void doReset()}>重置引擎域</Button>
        </div>
        {opsOut && <pre data-testid="ops-reconcile-result" className="af-product__muted">{opsOut}</pre>}
        </Card>
      </div>

      <div data-testid="anomaly-block">
        <Card title="异常事件">
          {anomaliesQ.isError ? (
            <p className="af-product__muted" data-testid="anomaly-block-error" role="alert">
              异常事件读取失败（/api/anomalies）
            </p>
          ) : !anomaliesQ.data ? (
            <p className="af-product__muted">加载中…</p>
          ) : anomaliesQ.data.length === 0 ? (
            <p className="af-product__muted" data-testid="anomaly-block-empty">
              暂无异常事件——环形缓冲保留最近 500 条（纯内存，重启即清）。
            </p>
          ) : (
            <table className="af-table" data-testid="anomaly-table">
              <thead>
                <tr><th>级别</th><th>类别</th><th>事件</th><th>可能原因</th><th>时间</th></tr>
              </thead>
              <tbody>
                {anomaliesQ.data.map((e) => (
                  <tr key={anomalyKey(e)} data-testid={`anomaly-row-${e.id}`}>
                    <td><Badge tone={SEVERITY_TONE[e.severity] ?? "neutral"}>{SEVERITY_LABEL[e.severity] ?? e.severity}</Badge></td>
                    <td>{CATEGORY_LABEL[e.category] ?? e.category}</td>
                    <td>
                      {e.message}
                      {e.model && <span className="af-product__muted">（{e.model}）</span>}
                      {e.status_code != null && <span className="af-product__muted"> HTTP {e.status_code}</span>}
                    </td>
                    <td className="af-product__muted">{e.possible_cause ?? "—"}</td>
                    <td className="af-product__muted">{e.ts}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <div data-testid="metrics-block">
        <Card title="指标（近 1 小时）">
          {metricsQ.isError ? (
            <p className="af-product__muted" data-testid="metrics-block-error" role="alert">
              指标聚合读取失败（/api/metrics）
            </p>
          ) : !metricsQ.data ? (
            <p className="af-product__muted">加载中…</p>
          ) : (
            <dl className="af-product__kv" data-testid="metrics-kpi">
              <div>
                <dt>请求</dt>
                <dd data-testid="metrics-requests">{metricsQ.data.totals.requests}</dd>
              </div>
              <div>
                <dt>错误</dt>
                <dd data-testid="metrics-errors">{metricsQ.data.totals.errors}</dd>
              </div>
              <div>
                <dt>Tokens 入/出</dt>
                <dd data-testid="metrics-tokens">
                  {metricsQ.data.totals.tokens_in} / {metricsQ.data.totals.tokens_out}
                </dd>
              </div>
            </dl>
          )}
          <p className="af-product__muted">
            <a href="#/usage" data-testid="metrics-usage-link">查看用量 →</a>
          </p>
        </Card>
      </div>
    </div>
  );
}

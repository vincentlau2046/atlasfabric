import { useCallback, useEffect, useState } from "react";
import { StatusCard, type GatewayStatus } from "./StatusCard";
import { UpstreamsCard } from "./UpstreamsCard";
import { TryCard } from "./TryCard";
import "./product.css";

/** 产品控制台单页（Task 5）：网关状态（5s 轮询）+ 上游管理（CAS）+ 请求试验台。
 * 六区壳是后续阶段，不在本切片。 */
export function ProductPage() {
  const [status, setStatus] = useState<GatewayStatus | null>(null);
  const [statusError, setStatusError] = useState(false);

  const refreshStatus = useCallback(async () => {
    try {
      const r = await fetch("/api/status");
      if (!r.ok) throw new Error(String(r.status));
      setStatus(await r.json());
      setStatusError(false);
    } catch {
      setStatusError(true);
    }
  }, []);

  useEffect(() => {
    refreshStatus();
    const t = setInterval(refreshStatus, 5000);
    return () => clearInterval(t);
  }, [refreshStatus]);

  return (
    <div className="af-product">
      <StatusCard status={status} hasError={statusError} />
      <UpstreamsCard />
      <TryCard />
    </div>
  );
}

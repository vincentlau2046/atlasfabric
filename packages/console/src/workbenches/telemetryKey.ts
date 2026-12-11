/** S7-⑦ 控制台钥匙面——观测明细内存会话凭据。
 *
 * 事实链（0.1.7 安全域 + S3c/S3e 收口核实）：
 * - console 现有凭据机制 = 脱敏读 + write-only 签发（/admin/security/*），
 *   明文仅签发时一次性回显、不落任何浏览器存储；
 * - 网关受限明细判定 = _telemetry_detail_allowed：policy 非 off 时按数据面
 *   同一钥匙库校验 Authorization Bearer / x-api-key（enabled + expires_at
 *   同规）；off 模式恒放行。
 * 因此钥匙面 = **内存会话**（模块级变量，不进 localStorage/sessionStorage——
 * 明文不落浏览器持久层）；持钥匙时观测明细 fetch 携带 Bearer 头，未持有
 * 保持降级引导（restricted_sections 驱动）。 */

let sessionKey: string | null = null;
const listeners = new Set<() => void>();

/** 当前会话钥匙（未设置 → null = 降级态）。 */
export function getTelemetryKey(): string | null {
  return sessionKey;
}

/** 设置/清除会话钥匙（清除传 null）；变更通知订阅者（useSyncExternalStore 消费）。 */
export function setTelemetryKey(key: string | null): void {
  const trimmed = key?.trim() ? key.trim() : null;
  if (trimmed === sessionKey) return;
  sessionKey = trimmed;
  for (const fn of listeners) fn();
}

/** 订阅变更（返回退订函数）。 */
export function subscribeTelemetryKey(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

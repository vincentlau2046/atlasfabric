// Q09 T1（0.1.44 工单 39cc）：配置生效六态纯状态机 + 域→生效时点映射。
// 语义锚定 docs/architecture/config-domain-effect-matrix.md（热生效/需重启/
// 声明≠运行值）；组件层 ConfigStateBadge 见同目录 configDiffPreview.tsx。

/** 域 → 生效时点（matrix 文档硬编码锚——域清单与该文档同源演进）。
 * hot=热生效（提交成功后首个新请求即新代）；restart=需重启网关进程；
 * redeploy=声明≠运行值（显式重新部署后才成运行值）。 */
export const DOMAIN_EFFECT: Record<string, "hot" | "restart" | "redeploy"> = {
  profiles: "hot",
  bindings: "hot",
  keys: "hot",
  security: "hot",
  cloud: "hot",
  health: "restart",
  engines: "redeploy",
  packs: "redeploy",
};

export function effectLabel(domain: string): string {
  const e = DOMAIN_EFFECT[domain] ?? "hot";
  return e === "restart" ? "需重启网关进程"
    : e === "redeploy" ? "声明≠运行值（需重新部署）"
      : "热生效";
}

/** 六态（plan T1）：未保存 / 冲突 / 待生效（需重启或待重部署）/ 已生效 /
 * 失败 / 已回滚。 */
export type ConfigEffectState =
  | "dirty"        // 未保存（本地草稿在场）
  | "conflict"     // 远端 version 变化 ∩ 本地草稿在场
  | "pending"      // 提交成功，但涉及域需重启/待重部署
  | "applied"      // 热生效域提交成功
  | "failed"       // 提交错误
  | "rolled-back"; // 409/503 回滚回执

export const STATE_LABEL: Record<ConfigEffectState, string> = {
  dirty: "未保存",
  conflict: "冲突（远端已推进）",
  pending: "待生效（需重启/重部署）",
  applied: "已生效",
  failed: "失败",
  "rolled-back": "已回滚",
};

export const STATE_TONE: Record<ConfigEffectState, "neutral" | "warn" | "ok" | "crit" | "info"> = {
  dirty: "info",
  conflict: "warn",
  pending: "warn",
  applied: "ok",
  failed: "crit",
  "rolled-back": "crit",
};

export interface ConfigStateInput {
  localDirty: boolean;
  /** 远端代变化 ∧ 本地草稿在场（由 configSync 草稿守卫判定） */
  remoteChanged: boolean;
  commitError?: string | null;
  rolledBack?: boolean;
  /** 最近一次成功提交涉及的域——决定 applied vs pending */
  committedDomains?: string[];
}

/** 优先级：失败 > 已回滚 > 冲突 > 未保存 > 待生效 > 已生效。
 * 失败/回滚是最近一次动作的结果，最 actionable，居首；冲突依赖草稿在场，
 * 先于裸 dirty；提交成功后按涉及域的生效时点分流（全热生效=已生效，
 * 任一需重启/重部署=待生效）。 */
export function resolveConfigState(input: ConfigStateInput): ConfigEffectState {
  if (input.commitError) return "failed";
  if (input.rolledBack) return "rolled-back";
  if (input.remoteChanged && input.localDirty) return "conflict";
  if (input.localDirty) return "dirty";
  const domains = input.committedDomains ?? [];
  if (domains.length === 0) return "applied";
  return domains.some((d) => DOMAIN_EFFECT[d] !== "hot") ? "pending" : "applied";
}

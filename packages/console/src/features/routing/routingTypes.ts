/** 路由页共享会话类型（P2 槽位11 段2）。
 * InlineSession 对应 legacy _inline :368-374 —— 单动作内联编辑会话：
 * kind ∈ replace|add|move|delete|param|create；base = raw 深拷贝基底
 * （服务端权威读-改-写基底，未知字段保留）；work = 编辑态整配置；
 * base_revision = 选中时捕获的 CAS 基点（后台刷新推进 revision 不得让
 * 陈旧 work 借新基点覆盖他人修改）；validated/preview = 三段门结果；
 * rev = 预览完成计数（进 legacy structSig 启用应用按钮 —— React 下驱动重渲染）。 */
import type { PreviewOutcome } from "./previewGate";

export type InlineKind = "replace" | "add" | "move" | "delete" | "param" | "create";

export interface InlineSession {
  pool: string;
  /** 受影响候选 id；null = 池级动作（add/param）→ diff 条落池底 */
  anchor: string | null;
  kind: InlineKind;
  /** 人读变更标签（替换「旧→新」/ 新增候选 X / 删除候选 X / …） */
  summary: string;
  base: Record<string, unknown>;
  work: Record<string, unknown>;
  baseRevision: number;
  validated: boolean;
  preview: PreviewOutcome | null;
  rev: number;
}

/** 池参数面板输入（legacy doMpInlineParams overrides 形态）。 */
export interface ParamsInput {
  max_attempts: string;
  deadline_ms: string;
  accept_declared: boolean;
}

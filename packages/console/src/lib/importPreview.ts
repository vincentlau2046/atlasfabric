// S2（FR-25）：导入向导选择模型纯函数面——组×允许动作小表（S2-P2 静态归属
// 的 UI 投影）+行状态→selections 载荷。服务端为唯一权威（行级可行性以
// preview.impacts 为准，本文件只做表达层）。added 取消勾选=从 selections
// 移除该 id（整体层澄清③钉死语义；服务端 keep 不允许于 added 组）。
export type ImportGroup = "added" | "identical" | "conflict" | "blocked" | "local_only";
export type RowAction = "none" | "add" | "keep" | "rename" | "replace";

export interface ImportPreviewResponse {
  preview_id: string;
  expires_in: number;
  file_meta: {
    file_sha256: string;
    exported_at: string;
    source_version: string;
    entry_count: number;
  };
  target: {
    instance: string;
    revisions: Record<string, number | null>;
    integrity: Record<string, string>;
  };
  groups: Record<ImportGroup, string[]>;
  impacts: Record<string, {
    default_action: string;
    replace_allowed: boolean;
    pools_refs: { pool: string; candidate: string | null; model: string | null }[];
  }>;
  changeset: Record<string, Record<string, unknown>>;
  changeset_issues: string[];
  skipped_identical: string[];
  differs: boolean;
}

export interface ApplyResponse {
  request_id: string;
  result: string;
  revisions: Record<string, number | null>;
  applied_count: number;
  skipped_identical_count: number;
  recoverable: boolean;
  note?: string;
}

export interface StatusResponse {
  request_id: string;
  state: "applied" | "restored" | "failed_no_write" | "written_unverified"
    | "pending_reconcile" | "unknown";
  applied: boolean;
  /** applied/restored 态回执（核验找回时填真实计数——非阻断③整体层票） */
  receipt?: ApplyResponse | null;
}

export interface RowState { action: RowAction; renameTo: string }

export interface SelectionPayload {
  id: string;
  action: "add" | "keep" | "rename" | "replace";
  rename_to?: string;
}

const GROUP_ACTIONS: Record<ImportGroup, RowAction[]> = {
  added: ["none", "add", "rename"],
  identical: ["none"],
  conflict: ["keep", "rename", "replace"],
  blocked: ["keep", "rename"],
  local_only: ["none"],
};

export function allowedActions(group: ImportGroup): RowAction[] {
  return [...GROUP_ACTIONS[group]];
}

export function defaultAction(group: ImportGroup): RowAction {
  return group === "added" ? "none" : "keep";
}

export function buildSelections(rows: Record<string, RowState>): SelectionPayload[] {
  const out: SelectionPayload[] = [];
  for (const [id, row] of Object.entries(rows)) {
    if (row.action === "none") continue;   // 取消勾选=从 selections 移除
    if (row.action === "rename") {
      out.push({ id, action: "rename", rename_to: row.renameTo });
      continue;
    }
    out.push({ id, action: row.action });
  }
  return out;
}

export function groupOfId(preview: ImportPreviewResponse, id: string): ImportGroup | null {
  for (const g of Object.keys(preview.groups) as ImportGroup[]) {
    if (preview.groups[g]?.includes(id)) return g;
  }
  return null;
}

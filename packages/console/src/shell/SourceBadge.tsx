// W2 · T-22（FR-22，0.1.61）：数据来源徽章——live|history|estimate 三源
// （整体层裁②）：live=实时快照（最近探测/成功刷新时间，未测=待探测，块1
// 三态纪律不冒充已测）；history=历史记录（attempt ts；legacy 缺失显原因
// 不推算沿 C1）；estimate=估算（按当前价目）+窗口/as_of——**必须带「按
// 当前价目」四字**（读时按当前价目重算非历史事实，D5 建议形纪律：不加
// 用户会把估算当账单）。badge 只标来源+时间，不另造金额。
import { Badge } from "@atlaswork/ui-kit";

export type SourceKind = "live" | "history" | "estimate";

const SOURCE_META: Record<SourceKind, { label: string; tone: "info" | "neutral" | "warn" }> = {
  live: { label: "实时快照", tone: "info" },
  history: { label: "历史记录", tone: "neutral" },
  estimate: { label: "估算（按当前价目）", tone: "warn" },
};

export function SourceBadge({ source, at, missing }: {
  source: SourceKind;
  /** 时间口径：live=最近探测/成功刷新；history=attempt ts；estimate=截至 as_of */
  at?: string | null;
  /** live 未探测=待探测（不冒充已测） */
  missing?: boolean;
}) {
  const meta = SOURCE_META[source];
  const when = source === "live" && missing ? "待探测" : (at ?? "—");
  return (
    <span data-testid={`source-badge-${source}`}>
      <Badge tone={meta.tone}>{meta.label} · {when}</Badge>
    </span>
  );
}

// Q09 T1/T2（0.1.44 工单 39cc）：ConfigStateBadge 六态徽章 + ConfigDiffPreview
// 差异预览（diff_export 行呈现 + 本域生效方式标注——matrix 锚定）。
import { Badge } from "@atlaswork/ui-kit";
import { STATE_LABEL, STATE_TONE, effectLabel, type ConfigEffectState } from "./configEffectState";

export function ConfigStateBadge({ state, testid }: { state: ConfigEffectState; testid?: string }) {
  return <span data-testid={testid}><Badge tone={STATE_TONE[state]}>{STATE_LABEL[state]}</Badge></span>;
}

/** 差异行呈现：行形 `profiles: 新增 p2` / `profiles: <pid> 变更（note）` /
 * `bindings: …` / `keys: …` / `secrets: …`。域前缀抽出来源域 → 生效方式
 * 标注（DOMAIN_EFFECT；未知域按热生效回落实——与网关只读面一致）。 */
export function ConfigDiffPreview({ lines, testid }: { lines: string[]; testid?: string }) {
  if (lines.length === 0) {
    return <p className="af-sb__hint af-product__muted" data-testid={testid}>无差异</p>;
  }
  return (
    <div data-testid={testid}>
      {lines.map((ln, i) => {
        const domain = ln.split(":")[0]?.trim() ?? "";
        const known = ["profiles", "bindings", "keys", "secrets"].includes(domain);
        return (
          <div key={i} className="af-conn__row" data-testid={testid ? `${testid}-line-${i}` : undefined}>
            <span className="af-sb__hint">{ln}</span>
            {known && <Badge tone="neutral">{effectLabel(domain)}</Badge>}
          </div>
        );
      })}
    </div>
  );
}

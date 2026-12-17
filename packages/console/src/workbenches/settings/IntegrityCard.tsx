// 块2 T4：域完整性诊断卡——设置页呈现块1 T8 的逐域 integrity 诊断
//（GET /admin/config/version），「失败域 + 修复入口」的界面承诺落地。
// 语义与 docs/architecture/config-domain-effect-matrix.md 外部直改节一致；
// 本卡片只读不写——修复动作走既有管理 API（同代提交该域），不在卡内造
// 第二个写入者。
import { useQuery } from "@tanstack/react-query";
import { Card } from "@atlaswork/ui-kit";

import { configVersionQueryOptions } from "../../lib/configSync";

const DOMAIN_LABEL: Record<string, string> = {
  profiles: "路由档案（profiles）",
  bindings: "端点绑定（bindings）",
  keys: "访问密钥（keys）",
  engines: "引擎声明（engines）",
  cloud: "云端 Provider（cloud）",
};

const STATE_LABEL: Record<string, string> = {
  ok: "与基线一致",
  unknown: "无基线可核",
  external_versioned: "合法外部改动（已识别，版本已前移）",
  external_unversioned: "未带版本的外部修改（坏候选）",
  corrupted: "域文件损坏（fail-closed 拒读）",
};

const REPAIR: Record<string, string> = {
  external_unversioned: "修复入口：在对应页将该域同代提交一次（全量替换）即重建基线。",
  corrupted: "修复入口：检查网关日志与磁盘文件；如最近合法操作留下 .bak，恢复后经管理 API 重提交。",
  external_versioned: "提示：外部工具写入已被识别；请在页内核对当前值符合预期。",
};

export function IntegrityCard() {
  const { data, isError } = useQuery(configVersionQueryOptions());
  const integrity = data?.integrity ?? {};
  const domains = Object.keys(DOMAIN_LABEL);
  const alerted = domains.filter((d) => integrity[d] === "external_unversioned"
    || integrity[d] === "corrupted");

  return (
    <Card title="配置完整性">
      <div data-testid="integrity-card">
        {isError && (
          <p className="af-product__muted" role="alert">版本源不可达——完整性诊断暂不可用（其余页功能不受影响，数据可能已过期）。</p>
        )}
        {alerted.length > 0 && (
          <p className="af-product__warn" data-testid="integrity-alert" role="alert">
            {alerted.length} 个域存在异常，需处置（见各行修复入口）。
          </p>
        )}
        <table className="af-table" data-testid="integrity-table">
          <thead>
            <tr><th>域</th><th>诊断</th><th>处置</th></tr>
          </thead>
          <tbody>
            {domains.map((d) => {
              const state = integrity[d] ?? "unknown";
              return (
                <tr key={d} data-testid={`integrity-${d}`}>
                  <td>{DOMAIN_LABEL[d]}</td>
                  <td>{STATE_LABEL[state] ?? state}</td>
                  <td data-testid={`integrity-repair-${d}`}>
                    {REPAIR[state] ?? "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

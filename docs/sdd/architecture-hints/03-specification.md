# 03 · Hint 规格设计

预计产品 patch **`0.1.69`** · 规划基线 `main@47b58e1` / 产品 `0.1.68`

[功能定义](01-functions.md) · [特性定义](02-features.md) · [测试驱动](04-test-driven.md)

## 设计边界

沿用 [方案 v0.2](plan.md) 的字段级 JSON Schema、兼容分支和动作白名单。首期只新增现有池预览响应里的可选对象。实施中在 [AF 原生 API 契约](../../architecture/af-native-api-contract.md) 登记这个增量、字段形状和动作。现有 IF 冻结接口、存量理由码和配置格式沿用既有定义。

| 顺序 | 接点与职责 | 输入与输出 |
| --- | --- | --- |
| 1. 网关投影 | [池预览 HTTP 模块](../../../packages/product/gateway/atlasfabric_gateway/pools_http.py) 已完成一次选择与响应组装。在同一序列化出口读取已求值的候选。 | 读取候选 ID、理由与纳入结果，以及响应里的池、`previewed_at`、`config_revision`。仅 `reason=local_not_ready` 且 `included=false` 的行可能增加 `decisions[].hint`。 |
| 2. 控制台消费 | 扩展 [路由池 API 读取](../../../packages/console/src/api/pools.ts) 和 [候选预览](../../../packages/console/src/workbenches/PoolsWorkbench.tsx)。运行时验证来自响应的可选对象。 | 当前池和候选绑定后，展示理由和动作，证据可展开。无效扩展回落到原行和理由。保留请求身份守卫、原有排序和重新预览交互。 |
| 3. 行为断言及 PR 报告 | [选择器断言](../../../packages/product/gateway/tests/test_pools_selector.py#L129) 独立验证排除行为。报告器消费断言结果与本次 Git 信息。 | 同一 `rule_id`，记录目标与基线完整 SHA、测试入口、预期/实际、影响和下一步。唯一且属于当前 diff 的位置用行注释，其余用摘要。 |

## 生产者规则

1. 使用现有决策序列。规则成立时填充六项必填字段。证据只来自本次预览，字段缺失或无效时保留已有响应。
2. `subject.id` 等于本行 `candidate_id`，`subject.pool` 等于响应池。证据的 `reason_code` 和 `included` 取自本行。
3. `evidence.previewed_at` 和 `evidence.pool_revision` 分别映射到顶层 `previewed_at` 和 `config_revision`。后者原值投影，源字段缺失即省略，契约测试核对相等。预览时间和池配置代都按本义展示。
4. 生产者按 [方案 schema](plan.md#首条运行时-json-schema-草案) 校验允许字段、类型、枚举与长度。整条紧凑 JSON 按 UTF-8 编码，最多 4096 字节，超限省略可选扩展。沿用现有脱敏投影。
5. 首条规则的等级为 `warning`，契约枚举仅 `info`、`warning` 和 `critical`。网关继续按选择器结果判断是否纳入候选。

## 消费者和失败语义

| 输入 | 显示及动作 |
| --- | --- |
| 有效 Hint，动作已知 | 显示当前候选证据。仅允许 `open_local_inference`，固定指向 `#/local`。保留原确认流程。 |
| 有效 Hint，动作标识有界但未知 | 保留安全纯文本指引，跳转隐藏。 |
| 无 Hint、形状异常、身份错绑、不支持的严重度或超过限额 | 保留原候选、入选/排除状态和理由。跳过该 Hint 的证据渲染和动作。 |
| 上一个池、草稿或请求的迟到结果 | 现有请求守卫丢弃迟到结果，当前预览保持原值。 |
| 报告器找不到有效改动行 | 摘要记录实际证据和断言位置。 |
| 报告生成失败或关闭 | 保留原断言的退出状态。报告故障单独可见。 |

## 兼容、回退和交付

网关和控制台可以独立验收新旧组合。新控制台能显示旧响应。旧控制台继续读取原有字段。实现及恢复都无配置迁移或新持久状态。若后续撤回可选投影或展示，继续通过原路由准入与预览的回归断言。PR 报告按原有 CI 结论保留。

首次交付顺序为网关契约、控制台降级、CI 证据、双端签收。使用同一候选提交和制品贯通三处。正式发布按仓内四个产品版本位和双 CHANGELOG 的版本纪律执行，预计 patch 以实际合入序核定。

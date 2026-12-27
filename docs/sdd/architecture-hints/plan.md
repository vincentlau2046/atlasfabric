# AtlasFabric 架构 Hint 契约与后续计划

v0.2 · 方案修订稿 · 开发基线 `1c190d21dcb66a07618a2940d2a10c1bb691a114`

Hint 说明哪条规则对哪个对象作了判断、证据是什么、影响和下一步是什么。**Hint 负责解释，断言负责拦截。** 首期用一条既有路由规则贯通网关、控制台和 PR 检查。验收后，再评估 [本地推理](../local-inference-phase-one/plan.md) 如何采用。分层与责任沿用 [项目架构](../../architecture/overview.md)。

[功能定义](01-functions.md) · [特性定义](02-features.md) · [规格设计](03-specification.md) · [测试驱动](04-test-driven.md)（预计产品 patch `0.1.69`）

## 1. 首期范围和复用点

首条规则为 `routing.local_not_ready`。候选已经被选择器以 `local_not_ready` 排除时，网关在 `POST /admin/pools/dry-run` 对应 `decisions[]` 元素附加可选 `hint`。该元素原有字段、接口鉴权、候选选择和账本语义保留。

| 表面 | 复用点 | 新增职责 |
| --- | --- | --- |
| 网关 | [池选择器](../../../packages/product/gateway/atlasfabric_gateway/pools.py) 提供候选 ID、是否纳入及理由。[预览](../../../packages/product/gateway/atlasfabric_gateway/pools_http.py) 提供时间和池修订。 | 从同一次已求值的结果投影 Hint。字段不完整或超限时省略 Hint，照常返回原决策。 |
| 控制台 | [路由池](../../../packages/console/src/workbenches/PoolsWorkbench.tsx) 已展示候选理由。[自助诊断](../../../packages/console/src/workbenches/SettingsWorkbench.tsx) 已使用下一步指引。 | 候选行默认显示原因和可用动作，证据按需展开，使用网关给出的结论。 |
| PR / CI | [主线门禁](../../../scripts/check-mainline.sh) 已区分原因、补救动作与退出码。[选择器断言](../../../packages/product/gateway/tests/test_pools_selector.py#L129) 已覆盖本地未就绪。 | 同规则使用有来源的诊断报告。只有证据可对应当前提交的改动行时才加行注释，其余放检查摘要。现有行为断言独立决定退出码。 |

## 2. 字段与客户端契约

| 项目 | 约定 |
| --- | --- |
| 规则与严重级别 | `rule_id` 首期固定为 `routing.local_not_ready`。`severity` 为封闭枚举 `info / warning / critical`，首条取 `warning`。级别用于展示，候选是否纳入和 CI 是否失败由原判定给出。 |
| 稳定对象 | `subject.id` 使用既有 `candidate_id`，按响应中的池和候选绑定。校验 `subject.pool` 与当前响应一致，`subject.id` 与当前决策所在候选一致。排序、轮询和显示名称变化不影响身份。端点和目标指纹继续用于各自的冷却及目标隔离，用户投影使用已有候选 ID。 |
| 当前证据 | `included=false` 与 `reason_code=local_not_ready` 来自同一选择器判定。`previewed_at` 表示预览时点，`pool_revision` 只表示池配置修订，缺失时省略。模型探测时间、模型级就绪和真实出站结果只有取得相应证据时才在有关页面展示。 |
| 影响与动作 | `impact` 只描述当前候选未纳入。只对白名单动作生成链接。动作由操作者触发，继续适用现有页面离开确认。重新预览由操作者发起。 |
| 发布与限额 | 单条 Hint 紧凑 JSON 的 UTF-8 体积最多 **4096 字节**，同时受字段长度、枚举和嵌套结构约束。网关生成内容经过白名单和体积校验。控制台有界校验该可选对象并对无效扩展降级。凭据、原始上游响应、私有端点和文件路径按既有授权与脱敏契约处理。 |
| 预览时序 | 沿用池、草稿和当前请求身份检查。旧返回只对应旧预览。相同预览中的单个候选、单条规则只展示一次。 |

### 动作白名单

| `next_step.action` | 目的地 | 执行权限 |
| --- | --- | --- |
| `open_local_inference` | 控制台现有 `#/local` | 仅导航。由控制台使用已登记的固定目的地。 |

实现时在 [AF 原生 API 契约](../../architecture/af-native-api-contract.md) 的 `POST /admin/pools/dry-run` 条目下登记 `decisions[].hint` 的 schema、限额与动作白名单。网关只产生登记动作，控制台接受的可点击动作集合与登记做双向一致性检测。有效 Hint 携带未知但有界的动作标识时，控制台保留纯文本指引，隐藏跳转。其它字段缺失、类型错误、未知严重级别、对象错绑或体积超限时，整条 Hint 降级为候选已有的理由码显示。无 Hint 的旧响应走同一降级路径，保留整份预览。

### 首条运行时 JSON Schema 草案

外层 `decisions[].hint` 可省略。对象存在时，生产者和接口样例遵循此形状。对候选行、池和本次判定的对应检查由契约测试补充，控制台兼容未知动作的方式见上节。

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["rule_id", "severity", "subject", "evidence", "impact", "next_step"],
  "properties": {
    "rule_id": {"const": "routing.local_not_ready"},
    "severity": {"enum": ["info", "warning", "critical"]},
    "subject": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "id", "pool"],
      "properties": {
        "kind": {"const": "pool_candidate"},
        "id": {"type": "string", "minLength": 1, "maxLength": 128},
        "pool": {"type": "string", "minLength": 1, "maxLength": 128}
      }
    },
    "evidence": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "source", "reason_code", "included", "previewed_at"],
      "properties": {
        "kind": {"const": "routing_preview"},
        "source": {"const": "pool_selector"},
        "reason_code": {"const": "local_not_ready"},
        "included": {"const": false},
        "previewed_at": {"type": "string", "format": "date-time", "maxLength": 40},
        "pool_revision": {"type": "integer", "minimum": 0}
      }
    },
    "impact": {"type": "string", "minLength": 1, "maxLength": 512},
    "next_step": {
      "type": "object",
      "additionalProperties": false,
      "required": ["action", "label"],
      "properties": {
        "action": {"const": "open_local_inference"},
        "label": {"type": "string", "minLength": 1, "maxLength": 512}
      }
    }
  }
}
```

以下为合成样例。用户可查看“候选未进入本次预览”，展开依据，再前往本地推理查看引擎状态。其他候选按各自的网关决策展示。

```json
{
  "rule_id": "routing.local_not_ready",
  "severity": "warning",
  "subject": {"kind": "pool_candidate", "id": "candidate-a", "pool": "fabric-example"},
  "evidence": {
    "kind": "routing_preview",
    "source": "pool_selector",
    "reason_code": "local_not_ready",
    "included": false,
    "previewed_at": "2026-01-01T00:00:00Z",
    "pool_revision": 7
  },
  "impact": "候选未进入本次预览",
  "next_step": {"action": "open_local_inference", "label": "查看本地推理"}
}
```

### PR 报告与断言

PR 报告共用规则标识，证据为断言实际读取的输出。记录 head、base、测试入口、期望与实测，能核实到改动时再记录文件和行号。位置缺失、涉及多处或改动已移出当前 diff 时，保留检查摘要及测试链接。既有行为断言继续按实际结果放行或失败，新增的证据格式与覆盖范围检查先作为提示。误报、遗漏和正确定位作为后续是否升级门禁的依据。

## 3. 验收门

| ID | 验收 | 达标条件 |
| --- | --- | --- |
| A01 | 同一结论与稳定对象 | 同一候选的 API 理由、是否纳入与 UI 一致。用候选重排、名字变化、错误候选 ID、跨池与迟到响应做对照。只有所属行能显示该 Hint，其他候选表现相同。 |
| A02 | 证据与形状 | 可展开实际预览时点、理由和池修订。覆盖有/无修订、无 Hint 的旧响应、缺证据、过期观察和未支持的严重级别。JSON 样例、网关投影、API 契约和控制台解析一致。 |
| A03 | 动作、白名单和权限 | `open_local_inference` 仅打开现有本地页。测试契约、生产者枚举和前端可点击动作集合双向相等。未知动作仅保留纯文本。点击或出错后，重新预览仍由操作者触发。 |
| A04 | 畸形与超限降级 | 注入 `hint` 非对象、必填缺失、类型错误、`evidence` 非对象、`severity` 不在枚举、超长字段和超过 4096 字节的多字节对象。边界体积用 4096/4097 比较。网关省略无效扩展，控制台面对已经收到的无效扩展仍完整显示原候选、理由及预览，无异常、无可点击动作。 |
| A05 | 断言与报告独立 | 注入未就绪候选被错误纳入，路由行为断言失败。关闭报告或 Hint 后，断言退出状态与预期、实际值不变。模拟报告器无法解析或无定位证据，保留原断言状态。 |
| A06 | 无副作用 | 对比添加前后候选序列、选择和账本。核查无新增外发、重试、探测、冷却消费或配置写入。保留原状态码、鉴权和既有响应字段。 |
| A07 | PR 可追溯 | 用合成 diff 核对文件与改动行，报告含完整提交、规则、断言、实际证据和下一步。删行、对不上行或多处证据时统一回到摘要。 |

## 4. 后续实施顺序

本轮提交方案。另行确认实施后，以一条 `routing.local_not_ready` 样例做完整闭环。全段沿用仓内先 RED 后 GREEN 和 [分域规则](../../dual-machine-collaboration.md)。首次实现按实际改动路径认领并确认单一主写端。新增平台、引擎或规则时沿用已经验证的字段，范围与顺序另审。

| 顺序 | 交付 | 依赖和完成门 |
| --- | --- | --- |
| **1. 网关投影与契约** | 在既有池预览响应投影可选 Hint，登记 schema、状态及动作枚举。给保留字段和无副作用建立回归。 | 方案经两端裁决后开工。先用现有选择器及 [池数据面测试](../../../packages/product/gateway/tests/test_pools_dataplane.py) 验 A01/A02/A04/A06，再锁定接口样例。 |
| **2. 控制台展示与降级** | 扩展候选预览行，复用现有导航，处理无 Hint、未知动作、畸形与超限数据。 | 用第 1 步契约驱动 [Vitest](../../../packages/console/src/workbenches/PoolsWorkbench.test.tsx) 和 [池页面 Playwright](../../../packages/console/e2e/pools.spec.ts)，通过 A01–A04。 |
| **3. CI 证据报告** | 给既有断言加报告投影，对应改动行或摘要，并覆盖报告缺失、异常和歧义。 | 断言结果保留原基准。验 A05/A07，并将新增的证据检查作为提示跑一轮。 |
| **4. 双端签收与推广决策** | 汇总同一候选提交的网关、控制台和 CI 对照证据，确认复用边界。 | Mac 审交接、动作和容错，Linux 审证据、独立断言与无副作用。A01–A07 闭合后再决定接入 #249 的哪些场景，以及哪些提示可转为门禁。实现、发版走各自流程。 |

## 5. v0.1 意见处理

| 评审 | 本版落点 |
| --- | --- |
| Mac 动作白名单、异常 Hint 降级 | §2 动作白名单、兼容分支和限额；A03/A04 增加明确负例。[Mac 评审](https://github.com/vincentlau2046/atlasfabric/pull/251#issuecomment-8119129304) |
| Linux 吸收 Mac 建议、schema、severity、稳定对象 | §2 字段与 JSON Schema；A01–A04 锁定 ID 稳定性、枚举和契约。选择现有候选 ID，候选重排与错绑各有断言。[Linux 评审](https://github.com/vincentlau2046/atlasfabric/pull/251#issuecomment-8119344325) |

两端复核本版同一提交。记录完整 head/base、结论与证据。实现完成度通过第 3 节逐项留证。

# 0.1.29 实施计划：R1 池页呈现回归 + R2 探测假红三机理

> 状态：**草案（待评审）**——外部强 agent 审视对象。评审意见回 PR/本文件后按裁决修订再实施。
> 主写：vince-pc；评审链：外部 agent（用户安排）→ Mac fabric-reviewer fresh-context（§5）→ 实施。

## 0. 基线与依据

- **版本位**：0.1.29（紧急插队块，#126 重排公示；版本策略 V2-A）。
- **需求来源**：[plan.md](plan.md)（#125，Mac 取证，用户令插队）。本文「验收对照」节逐条引其验收条件。
- **实施对齐**：docs/sdd/2026-12-13-pools-design/（#127）**MP01/MP02**——R1 的呈现修复以 MP01/MP02 为基准；**MP03–MP09 不在本版**（完整重设计另行落位，0.1.28 链收口后 mini 公示）。
- **代码基点**：main=`5f5ff8e`（#124 合入，0.1.28 候选树）。本文全部 `file:line` 锚点基于该树实测（Explore 摸底 2026-12-13）。
- **纪律**：TDD RED→GREEN；0.1.x 只升 patch 位；一切经 PR；pytest 平台纪律家族（#121 §4：平台语义显式注入，darwin 上不挂死不假红）；darwin/linux 双端同绿面=pytest+分层 e2e。

## 1. R2：探测层假红三机理（server 侧）

### 1.1 现状锚点（实测）

| 锚点 | 现状 |
| --- | --- |
| `server.py:4008` | provider-test 探针模型：`probe_model = payload.get("probe_model") or "gpt-4o-mini"`（**硬编码①**） |
| `server.py:4172` | provider-update 面同款硬编码（**硬编码②**） |
| `cloud.py:314` | `def probe(..., probe_model="gpt-4o-mini", ...)` 签名默认值（**硬编码③**） |
| `server.py:4010-4015` | 探测面选择：有 `openai_base` 则 probe openai；`if rec.get("anthropic_base")` 才 probe anthropic（**未配置面跳过已存在**——#125 验收 2 后半句已满足） |
| `server.py:4016-4017` | 两 base 全无 → `[{"status":"error","pass":False,"message":"未配置任何 base"}]` |
| `cloud.py:327-331` | 鉴权头：anthropic 面 `x-api-key` + `anthropic-version: 2023-06-01`；openai 面 `Authorization: Bearer`（头型分派本身在） |
| `cloud.py:345` | 列模型 URL：`base + "/models"` **两协议同拼**——anthropic base 不做 `/v1` 适配（messages 面有：`cloud.py:365-366` 尾 `/v1`→`/messages`、裸 base→`/v1/messages`）。**取证新发现（机理④候选）**：anthropic 官方列模型为 `/v1/models`，现拼法可能假红 |
| `cloud.py:394` | 探测 pass 判定：`probe_passes_for_update`（ok 或 model_unavailable+403） |
| `test_cloud.py:235-239` | fake 上游只捕获 `captured["path"]`，**不记录 headers**（头型断言无法落的根因） |

> huawei 401 机理（#125 机理②）的精确定位仍是**实施首查项**：探针直连头构造 vs 池转发链头构造（`server.py:728` `_cloud_provider_model` 一线）逐头 diff——探针 401 而同键转发 200，差异必在头集或 URL 形态。实施第一步=写一个头捕获测试把 diff 实证出来，再决定修面。

### 1.2 修法（TDD 块序）

**R2-1 探针模型单写口收敛**（#125 验收 1）：
- 新 helper（server.py 或 cloud.py 单写口）：`_probe_model_for(rec, payload)`——取值链 `payload 显式 > rec.enabled_models[0] > floor_models[0]（cloud.py:138-141 既有地板）> 无模型→返回 None`；**调用方遇 None 直接 status=error「无可用探针模型」不外发**——兜底链终点绝不落公共模型名。
- 三处硬编码（4008/4172/cloud.py:314）全部收敛：cloud.py `probe()` 签名**去默认值改必填**（防回归再硬编码）。
- 测试（test_cloud_http.py）：
  - `test_provider_test_probe_model_from_enabled_models`（RED：厂家 enabled_models=[glm-5]，fake 上游捕获请求体 model 字段，断言 ==glm-5 且 ≠gpt-4o-mini）
  - `test_provider_test_no_models_no_outbound_probe`（RED：enabled_models 空+floor 空 → error 报文含「无可用探针模型」+fake 上游零请求）
  - `test_provider_update_probe_model_same_single_source`（RED：provider-update 面同断言——单写口双面一致）

**R2-2 列模型 URL 协议适配**（机理④，与 messages 面同规则）：
- cloud.py:345 按协议拼：anthropic 面——裸 base→`/v1/models`、尾 `/v1` base→`/models`（避免双前缀，照 `cloud.py:365-366` 既有规则）；openai 面维持 `/models`。
- 测试（test_cloud.py，照 `test_bare_base_gets_v1_messages`/`test_v1_tail_gets_messages_without_double_prefix` 模式）：
  - `test_bare_anthropic_base_models_gets_v1_prefix`
  - `test_v1_tail_anthropic_base_models_no_double_prefix`

**R2-3 探针头型实证+修齐**（机理②）：
- 先修测试基建：test_cloud.py fake 上游 `captured` 结构扩展记录 `headers`（现仅 path——这是头型断言缺席的根因）。
- `test_probe_headers_match_forward_chain`（RED）：同 provider 同键，断言探针请求头集 ⊇/== 转发链头集（Authorization 形态、content-type、anthropic-version；差异即机理②实证→按 diff 修探针头构造）。
- IF 基线对照项：anthropic-version 值与头全集对照 InferFabric `api-spec/openapi.yaml`（契约唯一事实源）——若 IF 基线与现值不符，以 IF 为准修并记 CHANGELOG。

**R2-4 探测-真实路由一致性门**（#125 验收 3，**设计裁量点①**）：
- 验收语义：「探测红/绿必须与 1-token 真实路由红/绿对齐（防假红再发）」。
- 本计划方案：provider-test 增可选参数 `real_route_check`（默认 **off**）：开启时探针完成后对该 provider 经真实路由直发 1-token（`max_tokens=1`）验证，结果并入 `results`（新 result 项 `kind:"real-route"`）。默认关的理由：真实调用有成本/有速率面，探测保持轻量；UI 高级项露出。
- 备选方案（供评审裁）：A) 常开（重但语义最忠实）；B) 只做测试期门（e2e 桩层钉「探针绿⇒路由绿」，运行时不加）。
- 测试：`test_provider_test_real_route_check_one_token`（RED：fake 上游计数，断言 max_tokens==1 且结果并入）；`test_provider_test_real_route_default_off`（不传参→无真实调用）。

**R2-5 池页连通性同源核对**（#125 验收 4）：
- 池页连通性测试复用同一 provider-test 端点 → server 侧修好即同源转绿。实施时核对前端调用处（PoolsPage/PoolsWorkbench 中 provider-test 的 fetch）确为同端点，若另有探针面则收敛同源；加一条前端测试钉同源性。

### 1.3 R2 验收对照（#125 verbatim → 落点）

| # | 验收条件（#125 原文） | 落点 |
| --- | --- | --- |
| 1 | 探针模型取厂家自身 enabled_models 首个（绝不硬编码公共模型名） | R2-1 |
| 2 | anthropic 面鉴权头型按协议正确（x-api-key vs Bearer 对照 IF 基线核）；未配置 anthropic_base 的厂家跳过该面 | R2-3（+既有 `server.py:4013` 跳过保持+测试钉） |
| 3 | 探测结果与数据面一致性门：探测红/绿必须与 1-token 真实路由红/绿对齐 | R2-4（裁量点①） |
| 4 | 池页连通性测试与云端页同源修复 | R2-5 |

## 2. R1：池页呈现回归（console 侧）

### 2.1 现状锚点（实测）

| 锚点 | 现状 |
| --- | --- |
| `PoolsWorkbench.tsx:31` | `candidateKey`：`cloud:${c.provider}/${c.model_id ?? ""}`——model_id 有 `??`、**provider 未防护**（`cloud:undefined/…` 字面产生点） |
| `PoolsPage.tsx:49` | `candidateLabel`：`` `cloud:${c.provider}/${c.model_id}` ``——两者均未防护；渲染点 `:196` |
| `PoolsPage.tsx:162` | `sorted = [...pool.candidates].sort(...)` **无 null/缺失过滤** |
| `PoolsWorkbench.tsx:163` / `PoolsPage.tsx:167` | 目录键 `cat?.cloud ?? []).flatMap(e => e.models.map(m => `cloud:${e.name}/${m}`))`——`m`/`e.name` 未防护 |
| `PoolsPage.tsx:111` | `candidateFromCatalogKey(...) ?? null as never` push 进候选数组（未防护写法，同块内 pop） |
| `PoolsWorkbench.tsx:279-283, :287-295` | 编排独立入口：`sb-orchestrate-<name>` → `OrchestrateDrawer`（**仅 Workbench 有**；PoolsPage 无） |
| `/pool/<name>/v1/models` | 服务端在（`server.py:1471-1474` → `_handle_pool_models` @2815，合并 sel.ordered 候选 model_name/model_id）；**console 无任何复用**（池内模型清单视图缺位=用户认知断层根源） |
| 测试 | `PoolsWorkbench.test.tsx`（9 例）/`PoolsPage.test.tsx`（7 例，mock catalog）——**均无 undefined/缺失防护断言**；playwright 未配置，全 vitest |

### 2.2 修法（TDD 块序）

**R1-1 候选缺失防护+显式标注**（#125 验收 2）：
- `candidateKey`/`candidateLabel`：provider 或 model_id 缺失 → 归入 `missing` 类（独立键前缀），渲染显式「候选缺失」徽标；**绝不输出 `undefined` 字面量**。
- `PoolsPage.tsx:162` 排序入口：缺失候选**不隐藏**（MP01 正文：「有效 profile 候选必须按 profile/model 展示，不能用隐藏空行代替修复」——反向要求对缺失候选同样成立：显式标注，不静默滤除）→ 行内标注归组。
- 目录键 `m`/`e.name` 防护（163/167）与 `:111` 的 `?? null as never` 写法收敛。
- 测试（RED）：
  - `PoolsWorkbench.test.tsx` `test_missing_candidate_renders_explicit_label_not_undefined`（mock 池数据含 `{provider: undefined}` 候选 → 断言无 "undefined" 字面量、有「候选缺失」标注）
  - `PoolsPage.test.tsx` `test_candidate_label_guards_missing_fields`（同款，label 面）

**R1-2 池内可服务模型清单视图**（#125 验收 1 = MP01）：
- `api/pools.ts` 新增 `fetchPoolModels(name)` → GET `/pool/<name>/v1/models`（服务端现成，纯前端投影）。
- 池卡**一键展开「可服务模型」区**：清单渲染（无需进编排抽屉、无需多跳——「一键看到」）；展示服务端合并后的 model 列表。
- 测试（RED）：`PoolsWorkbench.test.tsx` `test_pool_models_view_lists_servable_models`（mock 端点 → 断言列表渲染+入口一步可达）。

**R1-3 编排独立入口保留**（#125 验收 3）：
- Workbench `sb-orchestrate-<name>` → `OrchestrateDrawer` **不动**；既有 `:78` 用例加防回归断言（入口在场+点击开抽屉）——本版不改其形态（MP03+ 重构面）。

### 2.3 R1 验收对照（#125 verbatim → 落点）

| # | 验收条件（#125 原文） | 落点 |
| --- | --- | --- |
| 1 | 池卡内可一键看到该池当前可服务模型清单（等价 /pool/<name>/v1/models 投影），无需多跳 | R1-2 |
| 2 | `undefined` 空候选修复（缺失候选显式标注「候选缺失」或隐藏，绝不渲染 undefined 字面量） | R1-1（取显式标注支） |
| 3 | 「编排」独立入口保留（用户认可） | R1-3 |

## 3. 版本与交付面

- 版本 bump：packages/product `0.1.28 → 0.1.29`（#124 已落 0.1.28）；双 CHANGELOG（root 产品版本锚定条目 + packages/product 条目）。
- 测试面：新增测试全平台安全（无平台分支需求；fake 上游头捕获为平台无关改造）。
- e2e：provider-test 全链黑盒步**可选项**（裁量点②）——探针语义已由 pytest 钉，e2e 是否加桩上游全链步（common 层）由评审裁；若加，走 common 层（平台无关）。
- 发布链：PR 评审（外部 agent+Mac fresh-context §5）→ CI 四门 → Mac darwin 全量 → 合入 → 0.1.29 发布链（同 0.1.28 链法：唯一构建提交→双端双 sha 对账→tag→Release→publish→三验）。
- 配置侧缓解（#125「随批可做」）：cloud-opencodex 清 `anthropic_base`（provider-update）——**探针修复合入发布后**由 Mac 本机执行（当前探测语义下清了也不改另两家假红）。

## 4. 实施序与工量估计

| # | 块 | 面 | 预估 |
| --- | --- | --- | --- |
| 0 | huawei 头 diff 实证（首查项） | server | 0.5d |
| 1 | R2-1 探针模型单写口 | server+test | 0.5d |
| 2 | R2-2 列模型 URL 适配 | server+test | 0.25d |
| 3 | R2-3 头型修齐+IF 对照 | server+test | 0.5d |
| 4 | R2-4 一致性门 | server+test | 0.5d（裁量后） |
| 5 | R2-5 同源核对 | console 核对 | 0.25d |
| 6 | R1-1 候选防护 | console+test | 0.5d |
| 7 | R1-2 可服务清单视图 | console+test | 0.5d |
| 8 | R1-3 入口防回归钉 | console+test | 0.25d |
| 9 | bump+CHANGELOG+全量回归+双端验收+发布链 | — | 0.5d |

## 5. 评审裁量点（请外部 agent 重点裁决）

1. **一致性门形态**（R2-4）：可选参数默认关（本计划方案） vs 常开 vs 仅测试期门。
2. **e2e 是否加 provider-test 全链步**（裁量点②）：pytest 已钉语义；e2e 黑盒步的边际价值 vs 套件时长。
3. **PoolsPage/Workbench 双形态边界**：本版只修防护不动形态（本计划） vs 借 R1 顺手收敛单形态（侵入 MP03+ 领地，不建议）。
4. **机理④（anthropic 列模型 /v1 适配）是否入本版**：本计划判入（同机理家族、两行级改动）——若判不入，#125 验收 2 的「头型按协议正确」语义是否已覆盖列模型面请明示。
5. **缺失候选「标注 vs 隐藏」**：#125 验收 2 给了两支（「显式标注「候选缺失」**或**隐藏」）——本计划取标注支（MP01 反隐藏精神外推）；请确认。

## 6. 风险与回退

- 探针语义变更的兼容面：`probe_model` 显式传参行为不变（payload 优先级最高）；既有四测（`test_cloud_http.py:422/1314/319/1194`）语义保持——若 `test_cloud_test_listing_only_without_probe_model`（:1314）的「无 probe_model 则只列模型」语义与新取值链冲突，以新语义为准改测试并在 PR 说明（探针有模型可依时不再退化为只列——**该测试语义解读实施时核对**）。
- 回退：单 PR 单版本位，revert 即回 0.1.28 语义；无数据迁移面。
- 风险：R1-2 新端点投影依赖 `/pool/<name>/v1/models` 的鉴权口径（管理面 token？）——实施首查 `server.py:1471` 鉴权装饰与 console 既有 fetch 鉴权方式对齐。

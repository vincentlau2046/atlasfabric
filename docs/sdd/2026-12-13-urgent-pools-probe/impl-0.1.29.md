# 0.1.29 实施计划：R1 池页呈现回归 + R2 探测假红三机理（r2 修订稿）

> 状态：**修订稿 r2**——已收编外部评审（PR #128 review 6320613690，F01–F10 全采纳；五裁量点已裁决；用户确认）。每项标注评审编号与落实位置；与评审的差异处标「待复核」。等待 Mac 复核新 SHA 后实施。
> 主写：vince-pc；基点 main=`5f5ff8e`；锚点均该树实测。

## 0. 基线与依据

- **版本位**：0.1.29（紧急插队块，#126 重排公示；V2-A）。
- **需求来源**：[plan.md](plan.md)（#125）。实施对齐 #127 **MP01/MP02**；MP03–09 另排（0.1.28 收口后 mini 公示）。
- **评审依据**：PR #128 review 6320613690（10 发现+5 裁决+夹具/验收补充）。承重点已实测核验：F01（`PoolCandidate` 无 profile 字段——`pools.ts:8-42` 确认）、F06（probe 有模型时**已直发 `max_tokens=1`**——`cloud.py:355-377` 确认，初稿 R2-4 运行时方案前提错误，已改）、F09（池页走 `dryRunPool` 双协议+status——`PoolsWorkbench.tsx:148-156` 确认，初稿「同源」前提错误，已改）。
- **纪律**：TDD RED→GREEN；0.1.x patch 位；一切经 PR；pytest 平台纪律；夹具**脱敏合成**（§4）。

## 1. R1：池页呈现回归（console+server 侧）

### 1.1 候选类型与映射统一（评审 F01/F03③）

**现状**：`pools.ts:8-15` `PoolCandidate` 仅 `model_name?/provider?/model_id?`——**无 profile 字段**；有效 profile 候选在此类型下必然呈现为「缺 provider/model_id」，绝不能标成缺失。

**修法**：
- `PoolCandidate` 扩展 profile 支（`profile?: string; model?: string`，与网关配置结构对齐）；三支映射：`local → model_name`、`cloud → provider+model_id`、`profile → profile+model`。
- 两页面（PoolsPage/PoolsWorkbench）**共用一套候选类型与转换**（裁决③：保留双页面、共享类型）——提取到 `api/pools.ts`（或共用 utils），覆盖**显示、搜索、去重、置顶、新增、保存回读**六面（`PoolsWorkbench.tsx:31/163`、`PoolsPage.tsx:49/111/167` 全部收敛到单写口）。
- 「候选缺失」语义收窄：**仅本类型必填字段缺失**才标注；标注行**保留原行与 ID**（不重建）。

**测试（Vitest，先红）**：
- `test_candidate_mapping_covers_three_kinds`（local/cloud/profile 三支各一条 → label/key 正确）
- `test_missing_required_field_labels_explicitly`（cloud 候选缺 model_id → 「候选缺失」标注+原行在+无 `undefined` 字面量）
- `test_shared_mapping_no_undefined_anywhere`（六面过一遍：显示/搜索/去重/置顶/新增/保存回读）

### 1.2 服务端池模型发现补 profile（评审 F02）

**现状**：`server.py:2862-2876` 池模型发现只取 `model_name/model_id`——**漏 profile.model**。

**修法**：复用 `pools.py:444-448` `physical_model` 三类解析语义（local/cloud/profile）补齐发现面；**服务端真实 HTTP 断言**（不起前端 mock）：
- pytest：`test_pool_models_discovery_includes_profile_models`（纯 profile 池）、`test_pool_models_discovery_mixed_pool`（混合池三类齐全）——真实起网关+配置写入+HTTP GET 断言（**只 mock 前端成功响应会漏此回归**——评审明示，遵守）。

### 1.3 首页默认=完整配置队列；可服务清单独立（评审 F03，=MP01/MP02 对齐）

- 池卡默认按 `priority` 展开 `/admin/pools` **完整配置队列**（模型、来源、顺位、状态）——这是用户认知的「模型列表」。
- **一键「可服务模型」**独立提供（发现接口 `/pool/<name>/v1/models` 投影，按模型名合并、排序）——**发现接口只作清单，不替代配置队列**。
- 编排独立入口保留（`PoolsWorkbench.tsx:279-283` 不动+防回归钉）。
- Vitest：`test_default_view_shows_full_config_queue`、`test_servable_models_view_uses_discovery_endpoint`（两视图数据源分离断言）。

### 1.4 降级判断按协议对照（评审 F04）

**现状**：`PoolsWorkbench.tsx:76-81` 用**已过滤** `ordered[0]` 与 `chosen` 比较——首选冷却、次选命中时仍显示「主力直达」（假降级语义）。

**修法**：按协议（openai/anthropic 面）分别对照：**配置首选、策略排除原因（冷却/停用/不可用）、预计命中**三行齐备；「实际命中」只取请求记录（不猜）。状态分型：降级/停用/不可用/加载/未知 五态显式。
- Vitest：`test_downgrade_judgment_uses_configured_first_with_cooling`（首选冷却+次选命中 → 显示降级+原因，不显示主力直达）、`test_status_five_states_displayed`。

### 1.5 池模型端点鉴权与客户端可见性（评审 F05）

**现状**：`server.py:2825-2834` `/pool/<name>/v1/models` 受数据面密钥控制；路径参数去一次 `fabric-` 前缀。

**修法**：**不放宽鉴权**。本机管理面复用已有内存凭据/管理配置；前端验证客户端可见性时区分 **401 / 未知池 / 不可用 / 空结果** 四态报错面（不新增登录、不反复输密钥）。
- pytest：`test_pool_models_auth_four_error_states`（四态各一断言）；前端：`test_pool_models_error_states_surfaced`。

## 2. R2：探测语义（server 侧）

### 2.1 探针模型取值链（评审 F08）

- 保留**显式参数优先**（`payload.probe_model` 最高）；默认=**协议兼容的已启用模型**：`enabled_models[0]` 起，经**别名与 model_specs 短名解析到实际 model_id**（复用 `server.py:2540-2620` 解析链/`cloud_mod.resolve_cloud_model`）；无模型 → **区分「基础连接已验证（列模型）」与「推理未验证」**两态返回（不落硬编码、不谎报推理面）。
- **保留既有 listing-only 测试**（`test_cloud_http.py:1314`：无 probe_model 只列清单——I-E6 语义，评审明示保留；初稿 §6 担心的冲突按此裁决消除：取值链解析不出模型时维持 listing-only，不硬凑）。
- `cloud.py:314` 签名默认值移除（三处硬编码收敛单写口，调用方显式传）。
- **provider-update 回归组**（评审明示）：单列换密钥、移除 base、校验失败**零写入**三回归钉；**展示分级不直接当写入许可**（probe 结果分级≠写入门——`server.py:1569` 写入门独立）。
- pytest：`test_probe_model_resolves_alias_and_spec_short_name`、`test_no_model_listing_only_vs_inference_unverified_distinct`、`test_provider_update_key_swap_single_column_zero_write_on_invalid` 等。

### 2.2 401 根因取证分阶段记录（评审 F07，机理②）

- 401 原因**仍待证**：`cloud.py:333-354` 显示发现阶段 401/403 提前返回、**429 会 pass=true**——不能仅凭头集差异认定根因。
- 探测结果**分阶段记录**：发现 vs 补全、路径（拼法）、协议、**脱敏头型**（ Authorization: Bearer ****last4 / x-api-key: ****last4 + anthropic-version 值）。
- **合成桩独立验证矩阵**（每格一测试，先红）：
  | 场景 | 发现 | 推理 | 预期 |
  | --- | --- | --- | --- |
  | a | 401 | 200 | 发现失败，报告阶段=发现/401 |
  | b | 403 | 200 | 同上 403 |
  | c | 404 | 200 | 发现 404（URL 机理④候选） |
  | d | 200 | 403 | 补全失败，不谎报整体可用 |
  | e | 200 | 404 | 同上 |
  | f | 200 | 429 | **受限非正常**（与 F10 分级联动） |
  | g | 超时 | — | 超时态 |
  | h | 未配置协议 | — | 跳过面显式 |
- **不为诊断默认追加外部请求**（裁决①联动）。

### 2.3 列模型 URL 协议适配（评审裁决④，机理④入版）

- `cloud.py:345`：anthropic 裸 base → `/v1/models`；已有 `/v1` 尾 → `/models`（免双前缀，同 messages 面 `cloud.py:365-366` 规则）；**OpenAI 面不变**。
- pytest：`test_bare_anthropic_base_models_gets_v1_prefix`、`test_v1_tail_anthropic_base_models_no_double_prefix`、`test_openai_models_path_unchanged`。

### 2.4 一致性对照=测试期强制（裁决①=方案 B）

- **运行时不隐式追加第二次推理**（F06 实测：probe 有模型时已直发 `max_tokens=1`——初稿 real_route_check 方案作废）。
- 测试期强制：合成桩下断言「探测绿 ⇔ 同（实际服务商、模型、协议）1-token 路由绿」——**对照锁定同一实际服务商/模型/协议，避免回落掩盖失败**（解析链回落会让假绿通过对照——断言三者同源）。
- pytest：`test_probe_pass_implies_same_target_route_pass`（含回落掩盖反例：桩 B 服务商绿、A 红 → 对照必须红）。

### 2.5 云端页与池页语义共享、接口分立（评审 F09，裁决③）

- **现状修正**：云端工作台调 `provider-test`；池工作台调 **dry-run 双协议+status**（`PoolsWorkbench.tsx:148-156`）——不是同端点。
- 修法：**共享模型解析与状态语义**（同一解析函数/状态分型表），**保留不同接口**；池模拟**必须零上游推理**（dry-run 语义保持）；**另定位原始 400 的实际调用入口**（#125 R2「池页连通性测试 400」的入口=fish 出具体请求，实施首查）。
- pytest/Vitest：`test_dryrun_zero_upstream_inference`、`test_shared_resolution_semantics_cloud_and_pool`、池页 400 入口回归一例。

### 2.6 逐协议分级展示（评审 F10）

- provider-test/dry-run 结果 UI 按**协议**展示：可用/受限/限流/未配置/未验证 五级；双协议一成一败=**部分可用**（不得 all(pass) 归整体不可用；**429 不得提示为正常**——与 §2.2 f 格联动）。
- Vitest：`test_per_protocol_grades_partial_available`、`test_429_shows_limited_not_ok`。

## 3. §5 裁决落位（全采纳）

| # | 裁决 | 落实位置 |
| --- | --- | --- |
| ① | 方案 B：测试期强制对照，运行时不隐式追加 | §2.4 |
| ② | **必须**增加 common 层打包态 provider-test 黑盒回归 | §5 e2e |
| ③ | 保留双页面，共享候选类型与转换 | §1.1 |
| ④ | anthropic 列模型路径修正入版（裸 base/已有 /v1/OpenAI 不变） | §2.3 |
| ⑤ | 真缺失显式标注，**禁止隐藏有效 profile** | §1.1（profile 候选永标可用态） |

## 4. 夹具要求（评审明示，脱敏合成）

合成夹具覆盖：**4 池、11 候选、10 个 profile**；**同名异源**（同名候选跨 provider）、**带斜杠 ID**（`model_id` 含 `/` 的解析/键构造）、**首选冷却**（F04 降级判断）、**未提供额外密钥的配置管理**（F05/F08 边界）。全部脱敏（无真实模型名/价格/provider 组合/密钥——fixture 红线）。Vitest 与 pytest **共用同一份夹具规格**（JSON 单源，两端各自加载）。

## 5. 测试与验收面

- **Vitest/pytest 先红后绿**：§1/§2 各测试名即红清单。
- **补 Playwright 首页队列与异常态**（console 现无 playwright 配置——本版新建，4 视口×双主题基线中先落池页两场景：首页配置队列展开、异常态四报错面）。
- **双机分层 E2E 验收**：common 层新增打包态 provider-test 黑盒回归步（裁决②，平台无关；桩上游=§2.2 矩阵最小集）——darwin/linux 双端同绿+SKIP(platform) 口径不变。
- 既有测试保持：`test_cloud_http.py:422/319/1194`、`test_cloud.py:261/266`、Pools 两文件既有 16 例语义不回退。

## 6. 实施序与工量（评审建议 5–7 人日，采纳）

| # | 块 | 评审项 | 预估 |
| --- | --- | --- | --- |
| 0 | 夹具单源规格（4 池/11 候选/10 profile+特殊态） | §4 | 0.75d |
| 1 | 候选类型三支映射+六面收敛 | F01 | 1d |
| 2 | 服务端发现补 profile+真实 HTTP 断言 | F02 | 0.75d |
| 3 | 首页队列/可服务清单双视图 | F03 | 0.75d |
| 4 | 降级判断按协议对照+五态 | F04 | 0.75d |
| 5 | 池端点四态+鉴权保持 | F05 | 0.5d |
| 6 | 探针取值链+别名解析+provider-update 回归组 | F08 | 1d |
| 7 | 分阶段记录+合成桩矩阵 8 格 | F07 | 0.75d |
| 8 | 列模型 /v1 适配三例 | ④ | 0.25d |
| 9 | 测试期对照（同源锁定+回落反例） | F06① | 0.5d |
| 10 | 池页 400 入口定位+dry-run 零推理钉 | F09 | 0.5d |
| 11 | 分级展示五级+部分可用 | F10 | 0.5d |
| 12 | Playwright 新建+两场景 | §5 | 0.75d |
| 13 | e2e common provider-test 黑盒步 | ② | 0.5d |
| 14 | bump+CHANGELOG+全量回归+双端验收+发布链 | — | 0.5d |

合计 ~9.5 人日上限口径（含发布链）——**按评审建议 5–7 人日压缩执行：7/8/11 可与 6 合并流水，裁至 7 人日**；超支即回报用户不顺延他块。

## 7. 风险与回退

- `/admin/cloud/test` listing-only 语义与取值链共存（§2.1 已裁决）。
- Playwright 新建配置面（视口/主题基线对齐 CLAUDE.md 门禁口径）——首版仅池页两场景，不扩全站。
- 回退：单 PR 单版本位 revert 即回 0.1.28；无数据迁移面。
- MP03–09 完整交互**不在此版**（另排 mini 公示）。

## 8. 待复核差异（对评审的仅有一处口径请复核）

- 工量：评审建议 5–7 人日 vs 本分解合计 ~9.5 上限——本稿以**流水合并压至 7**（§6 注）；若 Mac 复核认为须按 9.5 排，则 0.1.30 Q01/Q02 顺延一位需用户裁决。

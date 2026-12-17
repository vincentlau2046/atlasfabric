# 路由专项下：/v1/responses 形直发（Q38）— 方案草案 v1

> 设计状态：**获准（2026-12-17 用户三裁全落——D-Q38-1 传输分流/D-Q38-2 不降级/
> D-Q38-3 探活随 3b；评审链 altasfabric-review+Mac 终审随链吸收）**｜拟稿
> 2026-12-17｜负责端 vince-pc（线 B routing 域）｜排期依据 dual-line-schedule P2
> 「路由专项下：/v1/responses 形直发（独立迁前审视小节；limitations #2 处置升
> 级）」｜评审链=altasfabric-review（整体层）→Mac fabric-main（跨端终审）。

## 0. 迁前审视（先审视，不设计实现）

### 基线与范围

- 源=目标仓 AF `main@d1f4eea`（0.1.39 已发布，双端三验闭环）；生产=两端现网
  0.1.38（Mac 生产 0.1.39 随升获批，操作用户自理）。
- **用户操作一句话定义边界**：带 `responses_native` 声明的云候选收到
  `/v1/responses` 请求时，网关按原形直发上游（不再映射为 chat）；无声明候选一律
  现状桥语义，逐字不变。
- 输入：`/v1/responses` 入站体（现有 S2 状态门禁不动）；输出：上游原生 responses
  流/对象（原形透传）或既有桥回退；状态写入者：requestlog（direction 新值）、
  无配置写（本块零配置写路径——声明面归 3b）；外部依赖：上游 Responses API。
- 必须保留的失败行为：S2 状态门禁 fail-closed（unsupported_stateful_response）、
  桥信封契约（OpenAI error 对象形）、记账 route 列=/v1/responses 真实入站。

### 逐项过清单（migration-baseline 开放项 × 本块）

| 清单 ID | 代码／可复现证据 | 本次处置 | 理由/影响 | 验收证据/重审窗口 |
|---|---|---|---|---|
| A07 存量数据 | 无交集（本块零配置写、零迁址） | 不适用 | 声明面写路径归 3b（Mac 线），本块只读 | — |
| A08 网关接管（冻结核心） | `server.py` S2 段 :2336-2350「一律映射」+ 桥泵分支（pools_http :1540-1580） | **保留现状+新增分支**：chat/anthropic 转发核心与既有桥分支逐字不动，native 直发为新增独立分支 | 转发冻结路径不优化；S2 是 0.1.19 适配层非冻结核心，激活预留字段=加法不改既有行为 | parity 钉：无 native 候选时 responses 入站全链与 d1f4eea 逐字同（单测对拍） |
| A10/A11 测试隔离/依赖审计 | 无交集（console islands/npm dev 面） | 不适用 | — | — |
| A12 能力包交付 | 无交集 | 不适用 | — | — |
| **新发现 N-1** | `pools_http.py:41-313` 桥函数族（responses_to_chat 等 11 个符号）+ `server.py` R-O2-2 注记「responses_native 声明字段预留未用」 | **纳入**（激活预留读口） | 预留字段即本块的挂点；证据=契约 v1.6「responses 预留位」行 | 单测矩阵（见验收） |
| **新发现 N-2** | limitations #2（池控 dry-run responses 形复用 openai 形，处置 0.1.32 保留，重审窗口=本块） | **纳入**（处置升级） | 直发后 dry-run/explain 面补 transport 标注（native/bridge 逐候选），选择语义不变则「同 openai 形选择」前提部分保留、部分升格 | #2 行回填新处置+验收 SHA |
| **新发现 N-3** | `_SPEC_ATTRS`（cloud_handlers.py，Mac 域）七项白名单无 responses_native——**本块不触** | **延期（归属 3b/3c）** | responses_native 的声明写口=模型发现面统一管理（D2' 裁决域）；我线只读 model_specs（消费红线 R3-② 走既有读口）。跨域零 file-touch | 3b/3c 落声明面时按契约 v1.7 行接 |

**停止条件检查**：不改对外既有契约（加法）；不触生产数据/冻结路径（parity 钉）；可隔离测试（合成上游桩）；回退=制品级（native 分支回退=声明星空时自动全桥，功能回退零配置）。无阻塞。

## 1. 方案（草案）

**推荐做法（传输分流，选择不变）**：

1. **候选资格（v1.1 修正——按 P0-1 契约原文）**：provider 记录级
   `native_responses: bool`（缺省 false；D4'/0.1.38 预留位激活，**非** model_specs
   cap——原草案此处误设，已按契约原文纠正）。读口=`build_runtime_view` 新增
   `responses_native` 集合（native_responses=true 的 enabled provider 名集；
   读失败=空集 fail-closed 回桥）。契约事实注记：原预留条款声称的「零行为契约
   测试钉」实际未落测试（结构性未引用），v1.7 激活行直接以激活语义新钉替换。
2. **分派**：responses 入站过 S2 门禁后，若**选中候选** ∈ responses_native →
   原形直发（upstream_face_path 四面单写口加 responses 面；SSE 原生透传免
   ChatSseToResponses 链）；否则现状桥逐字不变。
   **池选择算法零改动**（openai 形选择同序同集）——桥语义「同选择」前提保留。
   **记账（评审 Q38-3 修正）**：req_route 恒记 /v1/responses 真实入站；native
   不经桥转换器、无 direction 值（撞名结构性消除——`responses` 值仍专属既有
   桥枚举）；ledger 传输区分=upstream 列（/responses vs /chat/completions）+
   pool_summary 身份段+管理面 `responses_transport` 标注。**等价性边界（评审
   Q38-5）**：native 集 ⊆ openai 兼容集——选择仍按 openai 形协议证据；
   responses-only 上游不在本块（属被否备选「优选集」语义）。
3. **探活/dry-run/explain**：dry-run/explain 决策行补 `responses_transport`
   （native|bridge）标注；**探活第五面随 3b（D-Q38-3，评审 Q38-1 定稿——本
   节原第五面句撤）**。
4. **契约**：providers-contract.md「responses 预留位」激活为实体行（v1.7）——
   声明字段/读投影/消费者/失败码；声明写口行标注「归属 3b 统一配置面」。

**可行备选**：native 候选构成 responses 优选集（responses 入站时 native 集优先
选择，空则回桥集）——选择语义变更，dry-run/explain/记账全链分叉，且与桥语义
「同选择」等价性论证冲突。**不推荐**为本轮范围；若用户裁优选集语义，单列裁决
改设计。

**归属与兼容边界**：本块全部触面=pools_http.py（分派/泵/探活）+server.py（分支
表一行）+pools.py（读口集）+tests/**+契约 docs——零交叠 Mac 3b（cloud_handlers/
统一配置面）；contract 行先合方写（我线，Mac rebase-only）。

**失败语义**：native 直发上游报错原形透传（不降级桥重试——**失真暴露面
（评审 Q38-1 改口，探活随 3b）**=dry-run/explain `responses_transport` 标注
+人工声明纪律+客户端原形报错（D-Q38-2 不降级使失真显性），自动回退掩盖
漂移）；SSE 中途断=既有泵收场纪律。**能力盖帽（评审 Q38-4）**：S2 无状态
门禁不动 ⇒ native 候选本期同样只服务 stateless responses（stateful 体仍
unsupported_stateful_response）——native ≠ 全量 Responses API 能力，
stateful 解锁须独立审视。

**验收与回退**：单测矩阵（native×{json,SSE}×{流式,非流式}+记账 direction+
无 native parity 对拍逐字同+探活第五面+dry-run/explain transport 标注）；
product-e2e 增 responses native 案；全量绿+双端验收后随下一 patch 位发布。
回退：声明星空即全桥（代码级零回退需求）；制品级回退按发布 SOP。

## 2. 裁决清单（待用户）

| ID | 事项 | 裁决（2026-12-17 用户） |
|---|---|---|
| D-Q38-1 | 池选择语义：传输分流 vs native 优选集 | **传输分流**——选择算法零改动，选中候选∈native 集则直发，否则现状桥 |
| D-Q38-2 | native 直发失败降级与否 | **不降级**——上游报错原形透传，声明失真由探活面暴露 |
| D-Q38-3 | 探活第五面本轮纳入与否 | **随 3b 延后**——本轮探活只验既有四面，native 声明以人工 tag 为准 |

## 3. 任务账（草案，裁决后细化）

| # | 任务 | 依赖 |
|---|---|---|
| T1 | 契约 v1.7 行+读口集 RED（build_runtime_view responses_native_yes 双键） | D-Q38-1 |
| T2 | 分派分支+native 泵（json/SSE）+记账 direction | T1 |
| T3 | dry-run/explain transport 标注+limitations #2 回填 | T2 |
| T4 | parity 钉（无 native 全链逐字同）+全量 | T2 |
| T4-注记 | e2e native 案**随 3b 声明面补**：e2e 云桩当前仅 chat 形，native 案需手填配置夹具声明 native_responses——待 3b 统一声明面落地后以产品面写声明再补案（避免夹具先于写口被迭代淘汰）；33 桥案续钉 responses 入站现状 | D-Q38-3 |
| T5 | bump（版本按合入序）+发布链 | T4 |

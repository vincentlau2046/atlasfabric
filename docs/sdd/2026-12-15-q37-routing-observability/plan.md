# 0.1.37 块计划 — 路由专项（上）：解析解释面 + N13 视觉软偏好

> SDD 计划（基点 main 8e7e488）。主写 vince-pc（线 B）。评审链：altasfabric-review
> （预审六发现已收）→ **Mac 强模型外部审视（#151 ea2c404 审计：需要修订——R1-R5
> 本稿已修订）** → altasfabric-review 正式审 → Mac fabric-reviewer 终审 → 双批准
> 才进 TDD。
> 状态：**修订稿 v2.1（D1′-D4′ 已裁落盘；altasfabric-review 整体层回执 Q37-1/2/3
> 吸收；Mac fabric-main 终审待其席位）**。
> **前置依赖（更新）**：P0-1 契约已入主线（7d541eb）、P0-2 分域门禁已入（1cd6983）、
> #152 已入（8ded822）；**T1 开工门=P0-3 拆分落地（0.1.37，实施中）**——路由专项
> 在拆分后的 cloud_handlers/pools_http 形态上开工。
> **基线入口注**：packages/product/gateway/atlasfabric_gateway 下；P0-3 拆分后按
> 函数名查找；先以真实请求路径写特征测试，再复用实现，不复制判断树（#151 指令）。

## 迁前审视（migration-review.md 规则；裁决先于实施）

**基线与范围**：AF=main `8e7e488`（0.1.36 闭环）。本次边界（一句用户操作）：用户
问「这个模型名会路由到哪、为什么」→ 一个管理读面给出与真实路由**同锁同代**的解析
解释（直路由判定序逐层 ⊕ 池 dry-run 决策表）；带图请求在同优先级候选内优先派给
**已知支持视觉**的云候选（排除语义不动——Q03 裁 a）。输入：model 名+protocol；
输出：解释 JSON（零秘密）。状态写入者：无（纯读面+排序键派生）。必须保留的失败
行为：select_pool 全部既有 reason 族/409 互斥/dry-run 零副作用/确定性排序唯一可
预期（B2 bar）。

| 清单 ID | 代码/可复现证据 | 本次处置 | 理由/影响 | 验收/重审 |
|---|---|---|---|---|
| A02 · 路由契约 | 解释面=新增 admin 读端点（不写不删）；既有 11 操作+AF 原生域不动 | **纳入（新读面；AF 原生域契约源裁决仍留 Q09/Q12——本面契约以测试钉**） | 读面无 OpenAPI 写义务 | T1 契约测试 |
| A09 · 路由页验证 | 解释面 console 消费**不在本块**（Q08 池归属核对消费——评审指名先做观测后消费防返工） | **延期 Q08** | 零新路由语义，观测面先行 | Q08 |
| N13 · 视觉软偏好 | Q03 落排除族（vision_known_no，裁 a）；排序偏好仍延期——本次落**排序键对偶**（vision_known_yes） | **纳入（评审裁定形）** | 同优先级内软优先；已知无视觉已被排除；unknown（无 caps 元数据）不参与偏好（与 IF None 同构）；**行为可观测变化**→e2e+矩阵补例随行 | T3/T4 |
| 确定性内核（B2 bar） | pools.select_pool 排序 (priority, id) 确定性；selector docstring 明文排除时间依赖 | **保留+边界声明** | 软偏好键=确定性派生（caps 元数据非时间量）；策略扩展（时延感知）**不进本块**——独立审视+用户裁决归 Q12 治理窗口（评审指名） | 排序确定性测试 |
| 块1 S2 · 同锁同代 | 快照读纪律（S5b #2 单一事务快照先例） | **纳入（设计约束）** | 解释面读配置/运行态须与真实路由同一 `_ADMIN_WRITE_LOCK` 段快照，防「解释说 A 实走 B」 | T1 契约测试 |
| 记账脱敏纪律 | _telemetry_detail_allowed/固定码族 | **纳入（设计约束）** | 解释响应零秘密（无 key/无上游原文；脱敏同门） | T1 |
| R3-② · providers 消费红线 | 排期台账 v2 | **纳入（全局约束）** | 本块消费 providers 只走既有读口+apply_upstream_auth；禁裸 dict 直读 | 契约测试 |
| P0 依赖 | 排期台账 P0-1..4 | **前置门** | P0 未合不开 T1（评审 R5） | 台账勾 |
| known-limitations #2 | responses 形经桥 | **不适用（0.1.38）** | 本块不触 responses 形 | 0.1.38 |

**停止条件核查**：零新路由语义（解释=既有判定序透出；软偏好=既有 caps 元数据的
确定性排序键）；不触冻结转发核心；读面无凭据扩散；回退=单面+单排序键，单 PR
revert。无阻塞。

## D 决策（修订稿 v2——R1-R5 收编；D1-D4 新裁决项见台账）

- **D1（解释面形状·R1 修订）**：`GET /admin/routing/explain?model=<name>&protocol=<openai|anthropic>&vision=<true|false>`
  ——**增 vision 查询参（布尔，缺省 false；非布尔/非法协议/空 model=400，字符串
  "false" 不当真）**；响应 `{model, protocol, resolution, pools}`：
  - `resolution`（直路由）：判定序逐层透出——engine 命中（id/ownership/health 快照）、
    default_route profile、字典序首启用源、cloud 解析（provider/别名→规范形/可达地板
    命中）；每层 `{tier, hit, evidence}`；未命中层如实 `hit:false`+原因；
  - `pools`（fabric-* 命中时）：`select_pool(...).as_dict()` 决策表（零副作用的真实
    选择函数）+candidates_view 摘要；
  - 错误契约：未知池管理面 404、数据面 400 unknown_pool（既有不变）；未知直路由
    **管理面 404（按 #151 D1 草案）**、数据面 no_route 保持；
  - **dry-run 同步补参（R1）**：`POST /admin/pools/dry-run` 增布尔 `vision`（缺省
    false）——当前 dry-run 只构造 `RequestRequirements(protocol)` 而实发用
    `request_needs_vision(payload)`，两入口必须同步补齐。
- **D2（同代纪律·R2 修订——原稿声明过强作废）**：基线 `_handle_inference` 分段
  读 upstreams/engines/cloud、`_handle_pools_dry_run` 锁外读池和候选、
  `_cloud_mutate` 独立 CAS——**只给 explain 加锁不能证明同代**。修订：①先列读写者
  与锁序（协调 Mac 凭据事务）；②**提取一次加载的解析输入结构**，显式传给
  `_resolve_direct_target`/`build_runtime_view`/`build_candidates_view`/
  `select_pool`（含有效上游/池/引擎/provider/运行态/冷却）；③解释与真实路由共享
  判定函数（不复制判断树）；④锁内不发上游请求；⑤**无法统一写入纪律时如实报告，
  禁止声称跨域原子快照**；⑥**引擎运行态分层（Q37-1）**：配置域（profiles/
  bindings/keys/engines 声明/pools/cloud 配置）锁内同代快照——**引擎运行态 tier
  （classify=端口探测、健康快照）本质是时点观测，解释面在锁外 classify**
  （_handle_inference 真实路由自身即锁外 classify，:4685/:4804 同源）；持
  _ADMIN_WRITE_LOCK 做 socket I/O=管理面卡顿+违背④；解释 evidence 标
  「运行态时点观测」（与 D7 解释≠承诺同构）。并发修改测试：事件屏障在读过程中
  改配置，断言只出现完整旧代或新代——**用例只钉配置域（Q37-1）**。
- **D3（零秘密·R2 修订）**：解释只输出**白名单字段**——禁回传原始配置/请求头/凭据/
  上游错误体/完整 URL；合成哨兵遍历响应与日志；沿用管理面 Host/Origin 校验；
  **不得触发推理/扣额/账号切换/冷却更新**（禁止在解释接口实际选号——#151 A2）。
- **D4（软偏好·R3 修订——原稿全局罚分缺陷作废，保守方案待 D3 裁决）**：原稿
  「unknown 云候选全局罚 1」会把无视觉证据的 local/profile 候选提前（全局排序
  侧通道）。修订（保守方案）：**保持旧排序确定策略边界——仅同优先级、同位置、已
  纳入尝试链的 cloud 槽位内稳定排列 yes→unknown**；非云槽位/原 home/first_only
  截断/全部排除原因不动。**预期 V1-V8 逐例（#151 R3 表为准）**：V1 同优先级 B-Y
  先于 A-U（改文本恢复 id 序）/V2 优先级压过视觉/V3 known-no 排除+unknown 递补/
  V4 home 不动+跨位置排除照旧/V5 profile 与云的既有序不动（C-Y 在时云内重排）/
  V6 **first_only 截断机制不动（排序→截断序保持），截断结果随软偏好变化**——实码
  pools.py:211 截断在确定性排序之后，软偏好排序在截断前，存活候选会变；**V6 用例
  显式断言存活者是谁**（Q37-2 钉死，防期望值歧义）/V7 冷却/停用/缺失/协议不可用原因族不受影响/V8 同能力
  按 id+双键一致+缺失视为未知（**双键冲突先报契约裁决**）。
- **D5（行为变化面·R4 修订）**：**联合验收 V1-V8 逐项核对**选择器/dry-run/explain/
  真实请求首站/记录；**至少 V1、V4、V6 做产品 e2e（文本+带图都跑）**；验证真实图片
  结构触发 vision、桩记录请求次序；首站失败另测回退；Linux 全量+Mac 同制品核 SHA；
  console 消费留 Q08、responses 留 0.1.38。
- **D6（解释面落位·R5）**：server.py 拆分后落对应域文件；管理读面同 Face 不新增
  门禁（Host/Origin 门既有）；**bump=合入前最后一次 rebase 后**（R5：#149/拆分补丁
  /双线均可能先合，Q37 是任务标识非版本号）。
- **D7（解释≠承诺·R2）**：解释给出当时首选及回退顺序；真实首选失败时核对尝试链与
  最终记账；**禁止承诺后续请求必然命中首选**（解释与实发的差异本身入解释面文档）。

## 任务分解（R1-R5 修订版）

| # | 任务 | 测试先行 | 交付 |
| --- | --- | --- | --- |
| T1 | 解释面契约出证（RED·R1/R2） | 判定序九例（就绪引擎/default_route/字典序 profile/cloud 别名与规范名/未就绪回落/字面斜杠与显式寻址碰撞/入口禁用/原生与桥接/未知模型）每例断言命中来源+规范模型+未选原因+可服务性；vision 参/dry-run vision 参/错误契约 400 族；零秘密哨兵遍历；并发修改事件屏障（完整旧代或新代） | 契约测试（先红） |
| T2 | 解释面实现（GREEN·R2） | 解析输入单次加载结构显式传递+判定函数共享（不复制判断树）+白名单序列化 | 网关读面 |
| T3 | 软偏好契约出证（RED·R3） | **V1-V8 逐例（#151 R3 表）**——每例断言完整尝试序与排除原因 | 契约测试（先红） |
| T4 | 保守软偏好实现（GREEN·R3，待 D3 裁决） | 同优先级+同位置+cloud 槽位内 yes→unknown 稳定排；旧序边界全保留 | 选择层 |
| T5 | 联合验收（R4） | V1-V8 逐项核对选择器/dry-run/explain/真实首站/记录；V1/V4/V6 产品 e2e 文本+带图；首站失败回退另测 | 出证 |
| T6 | Mac 跨端验收+评审回执 | darwin 同件核 SHA+交互 | 回执 |
| T7 | bump+双 CHANGELOG（R5） | bump=合入前最后一次 rebase 后（#149/拆分补丁/双线均可能先合——Q37 是任务标识非版本号） | 发布件 |

**每任务回执按 #151 progress.md 模板**：任务 ID/执行端/分支/基点/SHA/触及文件/
前置裁决链接；RED 命令+退出码+失败断言+预期实测；GREEN 最小改动+通过失败跳过分列；
联合验证的配置代际/选择结果/桩实际请求/记录/重启/回退；后合方 rebase SHA+复验项。
**失败/跳过/环境缺失/没跑分列；禁止删除断言、以 200 代生效、改版本抢位、跳过评审。**

## 必验平台与隔离方式

- Linux（vince-pc）全量单测+e2e；Mac darwin 同件（T6）；桩引擎/桩上游仿真。
- 回退：解释面为新增只读端点；软偏好为排序键增量（req.vision=false 恒旧序）——
  单 PR revert。

---

## 附：与 Q03 矩阵的衔接（D5 补例格）

| 面 | 视觉软偏好格 | 锚 |
|---|---|---|
| 选择 | 同优先级 yes→unknown 序（T3/T4） | 新 |
| 试算 | dry-run 决策表反映软偏好序（零副作用） | 新 |
| 实发 | 带图请求首选 yes 候选（known-no 仍排除） | 新 |
| 解释 | 解释面 pools 决策与实发落点一致（同代钉） | 新（T1） |

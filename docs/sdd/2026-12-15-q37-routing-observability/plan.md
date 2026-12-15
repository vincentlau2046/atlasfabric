# 0.1.37 块计划 — 路由专项（上）：解析解释面 + N13 视觉软偏好

> SDD 计划（spec=altasfabric-review 2026-12-15 评审收编+用户三批准；基点 main
> 8e7e488）。主写 vince-pc（线 B）。评审链：**altasfabric-review（本端席，先审）
> → Mac fabric-reviewer（跨端终审）→ 双批准才进 TDD**。
> 状态：**草案（送审中）**。**前置依赖：P0 四件（排期台账
> docs/sdd/2026-12-15-dual-line-schedule.md）合入前不得开 T1**。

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

## D 决策（草案——双评审定稿）

- **D1（解释面形状）**：`GET /admin/routing/explain?model=<name>&protocol=<openai|anthropic>`
  ——响应 `{model, protocol, resolution: {...}, pools: {...}}`：
  - `resolution`（直路由）：判定序逐层透出——engine 命中（id/ownership/health 快照）、
    default_route profile、字典序首启用源、cloud 解析（provider/别名→规范形/可达地板
    命中）；每层 `{tier, hit, evidence}`；未命中层如实 `hit:false`+原因；
  - `pools`（fabric-* 命中时）：`select_pool(...).as_dict()` 决策表（零副作用的真实
    选择函数——R2 既有语义复用）+candidates_view 摘要；
  - 404 unknown_model 形态与数据面 unknown_pool 同族信封。
- **D2（同锁同代）**：解释读走 `_ADMIN_WRITE_LOCK` 段内一次快照（pools/engines/
  providers/有效上游+mgr 运行态同代）——块1 S2 教训；读实现复用
  `_engine_runtime_states`/`build_runtime_view`/`build_candidates_view` 既有取数链
  （不另写平行读）。
- **D3（零秘密）**：响应序列化过既有脱敏门（无 api_key/无上游原始错误体；provider
  名/模型 id/端口类标识可现——与 /api/engines 同面）。
- **D4（软偏好排序键）**：`RuntimeView` 增 `vision_known_yes: frozenset`
  （model_specs caps supports_vision===true，spec 键+model_id 双键——Q03 对偶写法）；
  select_pool 排序键 `(priority, vision_penalty, id)`，`vision_penalty = req.vision ∧
  kind==cloud ∧ target ∉ vision_known_yes ∧ target ∉ vision_known_no ? 1 : 0`
  ——**仅 unknown 受罚**（known-no 已被排除族剔除；known-yes penalty=0）；`req.vision
  =false 时 penalty 恒 0`（排序与现行为逐字节同）。local/profile 候选不参与（无 caps
  元数据源——D1 同 Q03）。
- **D5（行为变化面）**：软偏好改变同优先级选择序=可观测变化——e2e（80-pools 增步）
  +六核对面矩阵补例（选择/试算/实发三格）+确定性钉（同输入两次解释逐字同）。
- **D6（解释面落位）**：server.py 池/路由 admin 读面旁（P0-3 拆分后落对应域文件）；
  复用 `require key 门禁？`——/admin/engines 等管理读现无 key 门（_guard_local
  Origin/Host 门）——**同面不新增门禁**（凭据不扩散）。

## 任务分解

| # | 任务 | 测试先行 | 交付 |
| --- | --- | --- | --- |
| T1 | 解释面契约出证（RED） | 直路由四层判定序各一例+池命中决策表+unknown 404 形+零秘密断言+同代性钉 | 契约测试（先红） |
| T2 | 解释面实现（GREEN） | D1-D3/D6 | 网关读面 |
| T3 | 软偏好契约出证（RED） | 同优先级 yes 先于 unknown/req.vision=false 序不变/确定性两次逐字同 | 契约测试（先红） |
| T4 | vision_known_yes+排序键（GREEN） | D4 | 选择层 |
| T5 | e2e+矩阵补例 | D5（80-pools 增步+矩阵三格） | 出证 |
| T6 | Mac 跨端验收+评审回执 | darwin 同件+交互 | 回执 |
| T7 | bump 0.1.37+双 CHANGELOG | bump=合入前最后一次 rebase 后（R4） | 发布件 |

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

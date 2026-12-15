# #150 独立审计与执行顺序

审计基线为 main `8e7e488`（0.1.36），送审稿为 [#150 的 ea2c404](https://github.com/vincentlau2046/atlasfabric/tree/ea2c404/docs/sdd)。结论为需要修订。本次是外部审视，Mac 终审、双方契约签认和用户决策仍各自有效。这里只提交文档，不授权实现、发布或改变分工。

## vince-pc 接单后先做什么

1. 读 inbox、AGENTS.md 和 [协同协议](../../dual-machine-collaboration.md)。fetch 后核对 #150 最新 SHA、认领板、工作区和评审回执。若已有修订，逐项核对差异，保留新结论。不要把本文基线覆盖到新稿。
2. 本轮只在自己拥有的 #150 更新三份文档。排期台账补 G1–G5 和版本规则，路由 plan 补 R1–R5、T1–T7，progress 按 [回执模板](progress.md) 登记对应段落、待决项和新 SHA。回复 #150，送原定双评审。不要改 Mac 分支或领取云端实现。
3. 可先写 P0-1 契约草案。D1–D4 逐项记录裁决来源。未定项只写现状、选项和推荐，涉及该项的行为变更等待结论。已有批准的双线、按域拆分、路由解释及 N13 范围保持。
4. 按原机制依次完成前置件，再开双线。每次只执行一张已解锁任务卡。每张卡先写失败测试，确认失败原因，再做最小实现，复跑并记录。失败、跳过、环境缺失和没跑必须分列。

## 需要补入台账的裁决

| ID | 待决定 | 推荐及备选 | 未定时的边界 |
|---|---|---|---|
| D1 | 云端专项的交付边界 | 推荐覆盖 [A1–A6](cloud.md)，可分批合入。备选先修发现与 URL，其余另开明确挂账 | 不得将发现恢复写成整条链路验收通过 |
| D2 | 声明模型能否关闭、手填后是否发布和入池 | 推荐属性与启用分离，手填明确选择启用，停用同时退出发布、直路由和池。备选保留声明恒可直调并清晰标出发布和池限制 | 保持现有 floor，先补现状测试。旧声明迁移、别名和存量池引用须另列兼容及回退方案，禁止自动启用或删除存量 |
| D3 | 视觉偏好能否改变位置、首选及回退 | 推荐 R3 的保守方案。备选按原稿全局重排，须逐例确认位置和 first_only 行为改变 | 维持原排序与排除规则，不把推荐当裁决 |
| D4 | 联合矩阵是否升级为长期门禁 | 推荐把 G5 纳入 P0-1 文档和后续两线测试，U01–U07 作为云端发布阻断项。备选先人工逐项出证 | 不增加未获批准的 CI 阻断，不把暂缺证据记为通过 |

## 前置件与完成标准

| 编号 | vince-pc 交付 | 验收证据 |
|---|---|---|
| G1 / P0-1 | providers 契约。逐字段列持久化类型、缺省、缺失/null/false/0、写入口、读投影、消费者和失败码。按下表填齐状态。定义双协议 URL、鉴权、OAuth、模型寻址、缓存代际、凭据提交边界及 responses 预留位 | 每行链接代码符号和目标用例，双方对同一 SHA 签认。核对 InferFabric OpenAPI 已有字段，AF 原生新增项单列，不手改生成类型 |
| G2 / P0-2 | 分域门禁及协同文档同 PR。明确共享文件唯一写者和豁免记录 | 双线不相交通过、相交失败并列路径、draft 计入、既有豁免保持。核对 scripts/check-impl-lines.sh 和 scripts/acceptance/impl-lines-gate.sh |
| G3 / P0-3 | server.py 仅抽取 cloud_handlers、pools_http，保留入口、锁和错误信封。列抽取前后符号对照，指定共享 URL、快照、契约测试文件的写者 | 同一合成请求抽取前后核对状态码、响应体、上游请求和副作用。动态字段固定时钟或单列差异。已有缺陷单列，禁止借拆分改语义 |
| G4 / P0-4 | 拆分 scripts/acceptance/product-e2e.sh，保留统一入口和失败传播 | 比对用例清单，注入一个失败子项验证非零退出且无成功末行，正常跑同时核实退出码和 PRODUCT-E2E PASS |
| G5 / 建议随 G1 | 共同签认 [U01–U12](cloud.md#联合验收)。标出两线责任及复验时点 | P0 验收看用例定义和基线，功能实现后才验目标结果。后合方 rebase 后再跑双方共享用例及池引用校验 |

### G1 必填状态表

| 状态 | 基线事实 | 必填验证 |
|---|---|---|
| 发现 | 进程内 candidates，按 provider 名缓存 | 空、失败、过期、改地址、删除同名重建、重启 |
| 声明 | model_specs 键进入 floor，tag 也可创建 spec | 短名与 model_id、别名、仅修改属性、移除声明 |
| 启用 | enabled_models 与 provider.enabled 分层 | 用户关闭、provider 关闭、重开、缺省字段 |
| 发布 | _merged_model_view 云端枚举 enabled_models | /v1/models、同名、含斜杠、协议入口 |
| 直路由 | resolve_cloud_model 使用别名、规范形与 floor | 显式寻址、未命中、被高优先源遮蔽 |
| 入池 | build_runtime_view 云端集合依赖 enabled_models | 目录、写池、重读、试算、实发、日志逐格核对 |
| 可用 | 列目录成功只证明目录可读 | 分开记录连接、列模型、指定模型推理、时间和配置代际 |

## 路由专项修订及执行卡

基线入口在 packages/product/gateway/atlasfabric_gateway 下。拆分后按函数名查找。先以真实请求路径写特征测试，再复用实现，不复制判断树。

### R1 / T1–T2 请求条件

建议 GET /admin/routing/explain 增加 vision=true|false，POST /admin/pools/dry-run 增加布尔 vision，缺省 false。非法协议、非布尔和空模型约定 400，禁止把字符串 false 当真。当前 dry-run 只构造 RequestRequirements(protocol)，实发用 request_needs_vision(payload)。两个入口必须同步补齐。未知池管理面 404、数据面 400 unknown_pool 保持。未知直路由管理面按 D1 草案 404，保留已有数据面 no_route。

### R2 / T1–T2 共享快照与解释

- 基线直路由 _handle_inference 分段读取 upstreams、engines、cloud。_handle_pools_dry_run 锁外读池和候选，_cloud_mutate 有独立 CAS。先列读写者和锁序，协调 Mac 的凭据事务。只给 explain 加锁不能证明同代。
- 建议提取一次加载的解析输入，显式传给 _resolve_direct_target、build_runtime_view、build_candidates_view、select_pool。包含有效上游、池、引擎、provider、运行态和冷却。解释和真实路由共享判定函数。锁内不发上游请求。无法统一写入纪律时先报告，禁止声称跨域原子快照。
- T1 分别覆盖就绪引擎、default_route、字典序 profile、cloud 别名和规范名、未就绪引擎回落、字面含斜杠与显式寻址碰撞、入口禁用、原生与桥接、未知模型。每例断言命中来源、规范模型、未选原因及可服务性。
- 解释只输出白名单字段。禁止回传原始配置、请求头、凭据、上游错误体和完整 URL。合成哨兵遍历响应与日志。沿用管理面 Host/Origin 校验。不得触发推理、扣额、账号切换或冷却更新。
- 用事件屏障在读取过程中并发修改配置，断言只出现完整旧代或新代。固定运行态和时钟后比较稳定字段。解释给出当时首选及回退顺序，真实首选失败时核对尝试链和最终记账，禁止承诺后续请求必然命中首选。

### R3 / T3–T4 视觉排序

基线 pools.select_pool 先按 priority、id 排序，再 first_only 截断、确定 home、过滤就绪及冷却。原稿只给未知云候选加罚，会把无视觉证据的 local/profile 提前。推荐先保持旧顺序确定策略边界，只在同优先级、同位置、已纳入尝试链的 cloud 槽位中稳定排列 yes 再 unknown。保留非云槽位、原 home、first_only 截断和所有排除原因。决策表与实际尝试序均需可解释。此方案等 D3 裁决。

以下为推荐方案的预期。A、B、C 按 id 升序，默认同优先级、带图、允许回退且就绪。Y/U/N 分别代表视觉 true、未知、false。

| 用例 | 输入 | 预期 |
|---|---|---|
| V1 | 云 A-U、B-Y | B、A。改为文本恢复 A、B |
| V2 | 云 A-U 优先级高于 B-Y | A、B |
| V3 | 云 A-N、B-U | A 排除 vision_unsupported，选 B |
| V4 | 云 A-U、本地 B，禁止跨位置 | home 仍为云，B 排除 cross_location_disabled |
| V5 | 云 A-U、profile B、云 C-Y | C、B、A。去掉 C 后 A、B |
| V6 | first_only，云 A-U、B-Y | 仅 A。若 A 冷却则 fallback_disabled |
| V7 | 云 A-U、B-Y，B 分别冷却、停用、缺失、协议不可用 | A 命中，B 原因分别为 cooldown、candidate_disabled、cloud_model_missing、no_evidence |
| V8 | 同能力并列、短名与规范名、缺失 caps | 同能力按 id，双键一致，缺失视为未知。双键冲突先报契约裁决 |

### R4 / T5–T6 联合验收

V1–V8 逐项核对选择器、dry-run、explain、真实请求首站和记录。至少 V1、V4、V6 做产品 e2e，文本及带图都跑。验证真实图片结构触发 vision，桩记录请求次序。首站失败另测回退。Linux 全量与 Mac 同制品核对 SHA。控制台消费解释仍留 Q08，responses 留下块。

### R5 / T7 版本与交接

Q37 是任务标识。#149、拆分补丁和双线均可能先合。按合入序在最后一次 rebase 后分配 0.1.x patch，同步版本镜像和双 CHANGELOG。发布窗口串行，记录回退制品。文档 PR 不占版本。不得自行进入 0.2.0。

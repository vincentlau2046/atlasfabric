# SDD ledger — plan: docs/sdd/2026-12-15-q37-routing-observability/plan.md

基点 main fab9b9c（0.1.37 闭环+#158/#159/#160 合入后顶点）｜分支
feat/q37-routing-explain｜主写 vince-pc（线 B，routing 域）｜draft PR 见认领板。

## 评审链状态（用户指示双链+#151 外部审计）

| 轮 | 评审 | 状态 |
| --- | --- | --- |
| 0 | altasfabric-review（范围/机制预审） | 已收——六发现全采纳 |
| 0.5 | **Mac 强模型外部审视（#151 ea2c404）** | **已收：#150 需要修订——R1-R5 本稿 v2 已收编**（D2 同代声明过强作废/ D4 软偏好全局罚分缺陷作废改保守方案 V1-V8/解释面 vision 参+dry-run 同步/错误契约钉/联合验收 R4/bump 时序 R5）；新裁决项 D1′-D4′ 待用户 |
| 1 | altasfabric-review（本计划 v2 正式审） | **已收——整体层回执 Q37-1/2/3 吸收 v2.1（3945a97）** |
| 2 | Mac fabric-reviewer（跨端终审） | **开工裁定已收**（ping 2026-12-16T03:08:20Z「Q37 rebase 后开工无阻塞；A2 合入后 routing 域让位给你」）；文档级终审签认随实现 PR 链补记 |
| — | 用户强模型/agent 外部审视 | #151 即其产出；后续轮随 PR |

## 状态回执（#151 progress.md 模板复制）

| 项 | 当前状态 | 回填内容 |
| --- | --- | --- |
| D1′ | **用户已裁（2026-12-15）**：同意推荐——A1-A6 全覆盖分批合入 | Mac 线按批推进；URL 前缀修随首批 |
| D2′ | **用户已裁：统一配置方式**——能力属性（含视觉标签）经模型发现面统一管理（自动+手动同面）；启用/发布/入池按分离制 | floor 变更落地；G1 契约列存量迁移/别名/池引用兼容回退（禁自动启用/删存量）；A4 散乱路径收敛 |
| D3′ | **用户已裁：可调整**——R3 保守方案批准 | Q37 T4 按保守方案实施（V1-V8 逐例） |
| D4′ | **用户已裁：同意**——联合矩阵升长期门禁 | G5 入 P0-1+两线测试；U01-U07 云端发布阻断 |
| G1-G4（P0） | 原计划前置待执行 | 各 PR/最终 SHA/双方签认或验收证据 |
| **P0-2 G2** | **已实现，PR #153（base 8e7e488，feat/p02-gate-domain-split）——待 Mac 复核+用户合入** | 分域门禁 v2.1：四自测案 31/31 PASS（RED→GREEN）；协同文档 §1/§7 分域+域清单正典+共享文件唯一写者+豁免记录；CLAUDE.md 同步；门禁基建豁免类不占线 |
| G5 | **裁决已落（D4′ 同意）**：联合矩阵升长期门禁 | G5 入 P0-1 文档+两线测试；U01-U07 云端发布阻断；责任/共享写者/复验时点随 P0-1 草案细化 |
| **P0-1 G1 契约** | **定稿 v1.2（d2b8b19）——Mac 已签认（@2ce93cf→随头 bd9e89f，四注记 v1.2 全落文）+altasfabric-review 审中** | 七行状态表+D2′ 统一配置结构+边界+缺陷单列+responses 预留位+R3-② 红线；v1.1 收编 D3/D4/D5；v1.2 符号锚定/URL path 形参数化矩阵判据/指纹覆盖域钉方案 a（排除 candidates）/D1′ 批次边界 §5（首批 #152/二批 A5+凭据代际号/三批随 D2′ 面，线 B 无异议） |
| R1-R5 | **v2 已修订+D3′ 裁决落** | plan D1-D7 段/T3 V1-V8/评审回执 #151 评论 |
| A1-A6 | Mac 范围建议未实施 | Mac 回填（A2 共享 upstream_face_path 写者=G1 协调点） |
| V1-V8/U01-U12 | 待执行 | 逐例结果与证据，禁止批量填绿 |

## 任务账

| # | 任务 | 结果 |
| --- | --- | --- |
| T1 | 解释面契约出证（RED·R1/R2） | **完成（RED→GREEN）2026-12-16**：tests/test_q37_routing_explain.py 5 类 19 例（判定序九例/参契约/dry-run vision 补参 R1/零秘密哨兵/并发屏障 Q37-1 配置域）。RED 实测 18 failed/1 passed exit=1（红因=explain 未实现+dry-run vision 参未接）；GREEN 实测 **19 passed** |
| T2 | 解释面实现（GREEN·R2） | **完成 2026-12-16**：pools_http.py `_handle_routing_explain`+`_explain_resolution`（消融输入四连问共用 _resolve_direct_target，D2③ 不复制判断树；配置域 _ADMIN_WRITE_LOCK 段单次加载 D2②；classify 锁外 Q37-1；白名单透出 D3）+`_explain_pool_face`+dry-run vision 参；server.py 分发表一行 elif（共享协调面 file-touch 已 ping 披露）。全量套件 **1653 passed/1 skipped/111 subtests，exit 0** |
| T3 | 软偏好契约出证（RED·R3） | **撤销（revert bf0efaf）2026-12-16 用户裁决**：V1-V8 前提（同优先级候选）被池写校验「priority 池内唯一」（4310792，2026-12-09）否证——经产品面不可达；裁决确立两层分离原则：配置阶梯=偏好表达位，路由层不做隐形重排 |
| T4 | 保守软偏好实现（GREEN·R3） | **撤销（revert da6b0b2）**：同上——排序重排对合法池体恒为 no-op（死代码不出主线） |
| T4′ | 视觉缺省翻转（替代交付，用户裁「未打标=视为不支持」） | **完成 2026-12-16**：pools.py select_pool 云候选带图条件翻转=允许名单制（`not in runtime.vision_known_yes` → vision_unsupported；显式 false 同判；local/profile 不适用）；RuntimeView.vision_known_yes 双键填充（读失败=空名单 fail-closed）；Q03 两测试翻转（unknown 不排除→排除；anthropic 探测例改用已打标者保意图）；新增 tests/test_q37_vision_default.py 四钉（未标独占 503 no_ready_target/阶梯落穿未标者/dry-run+explain 同判/vision=false 不受影响）；契约 model_specs 行翻转语义（允许名单+打标入口闭环）。全量 **1657 passed/1 skipped/111 subtests exit 0** |
| T5 | 联合验收（R4/D5·v2.2 收敛范围） | **收敛完成 2026-12-16**：v2.2 下 V1-V8 软偏好矩阵随 T3/T4 撤销作废；联合面=①选择器/实发/dry-run/explain 同判（tests/test_q37_vision_default.py 四钉产品级验证：未标独占 503 no_ready_target+阶梯落穿+双面同判+vision=false 不受影响）②known-no 排除回归（test_pools_dataplane PoolVisionSelectionTest 翻转后全绿）③解释面九例+参契约+零秘密+并发屏障（test_q37_routing_explain 19 例）。首站失败回退由既有池转发套件覆盖（test_pools_forward 153 passed 不变）。Linux 全量 1657 绿；**T6 Mac darwin 同制品核 SHA+交互待其席位** |
| T7 | bump+双 CHANGELOG（R5） | **完成 2026-12-16**：合入前 rebase 至 origin/main 3795dd4（#162 A5 已含，2ea45aa 干净落地，定向 119 绿）→ Q37R 修复吸收（1241bae，见交接记录）→ 全量复验 → bump 0.1.38（版本位四处：gateway `__init__`/pyproject/package.json/package-lock 第四镜像位）+根/产品双 CHANGELOG 0.1.38 条目（Q37 全量交付摘要；产品 CHANGELOG 0.1.37 重复头部顺手去重）→ force-with-lease 推送（取代 origin 同内容 2c34ff9，SHAs 变更内容逐字保留，Mac 轻复核按 PR head 新 SHA）。最终 head 验证：三连全量基线 1666 passed——run1（修复前）全绿；run2/run3 各 1 例**负载 flake**（s5b 同代一致性全局计数器捕并发读×1→钩子误触发 503；engine_manager ForeignPort 端口碰撞×1），两例互不相干域、隔离+配对复跑全绿，run3 仪表实证 chat 路径全请求恰 2 次读（不变量成立）=Q37R 零回归；与 mac darwin 侧「存量+偶发 flake」现象同类。测试鲁棒性 backlog：s5b 计数器对外部读者不设防，记 follow-up 候选 |
| R | altasfabric-review 正式回执（整体层） | **有条件通过 → 修复转通过 2026-12-16**：Q37R-1（Important，必修）classify 锁内押管理写锁（_engine_runtime_states→port_owner lsof 子进程，与 Q37-1 自述相反）——**已修**：engine_states/classify 移锁外，build_runtime_view 全快照显式传入（engines/providers/upstreams）零二次读；Q37R-2（Minor）vision_known_no 死代码——**已删**（字段+填充块，留注记墓碑）；Q37R-3（nit）fail-closed 无钉——**已补** test_metadata_read_failure_fails_closed；Q37R-4（nit）Q03 语义残留命名——**已改名**两例（non_whitelisted/allowlist）。正面确认 9 项（D2③ 设计优于预稿/D2②/D3/R1 闭环/池名键形/撤销记录诚实/契约 v1.6/翻转作用域/覆盖-账本一致）。修后按回执约定无需全树复审；**流程注记：dry-run/status 等既有路径同类锁内 classify 为块4 T3 存量（非本 PR 引入），立 follow-up 小 PR 候选** |
| C | **0.1.38 链收口（2026-12-16，发版主责=线 B）** | **全链 PASS**：合并（#161→1c6f245、#163→1df9c7a，用户授权线 B 代执行）→ 候选构建（1df9c7a worktree，npm install+build-product.mjs，确定性重打+审计过）→ **双端验收三值全对齐**（全件 ebce03d1…/tar 层 2fee840d…/60,386,691B；darwin 独立重建比对，确定性重打连 gzip 层归一=跨端双保险；mac 回执 7772220743）→ tag v0.1.38@1df9c7a → Release 挂原件 → publish.yml run 49814350521 **success**（CI sha256sum -c 对全件放行+provenance+registry 三要件复核）→ **RELEASE-PROBE 四态 PASS**（①在册第 28 试 ②制品=**旁路形态**（CDN 直链 404 滞后，registry API 旁路核验，台账常态）③散列一致 ④start-then-check marker=0.1.38 净停 ok）。darwin M1 mac 随链（出数照旧补 ping）。分支/worktree 清理毕（feat/q37-routing-explain 双侧删、/tmp/af-q37·af-rel38·af-r163 移除、碰撞快照 /tmp/af-q37-collision-snapshot-181607.diff 随 /tmp 生命周期退役） |
| F | **Q37R follow-up 锁纪律（2026-12-17，独立小 PR #165+tests 豁免 #166）** | R 行候选落地：classify 锁纪律**存量四面同修**（_pool_servable_view 管理+数据面共用投影/_handle_pools_dry_run/_handle_pools_status 块4 T3/T5 同型/_handle_pool_inference 池转发热路径——后两面排查新发现，比 Mac 回执点名多 2，PR 逐面披露）；Q37R-1 同款修法（锁内零 spawn 只做快照，engines_cfg 锁内传入保 S5b #2 事务代，selection 零重读）。TDD 锁保持仪表 RED 4→GREEN 4（test_q37r_lock_discipline.py lock.locked() spy 防假绿）；定向 140+全量 **1679 passed**（0.1.38 基线 1667+#163 到场 8+新钉 4）；Mac hunk 抽查 **4/4 通过**（7779290675，darwin 定向 237 绿）。#166=s5b 计数器栈过滤钉（0.1.38 三连 flake 源消除，tests 豁免域）。0.1.39 bump 随 #165（末位合并惯例） |

## 开工回执（2026-12-16，vince-pc）

- **开工门核验**：P0-3 拆分落地 0.1.37（ffdc45f，server.py 6152→3859+cloud_handlers 878+pools_http 1663）；#158/#159/#160 按用户批准序合入（9953d77/637dd29/fab9b9c）——routing 域让位生效；三分支 merge-forward 代执行已 ping 报备（机制「任务分支 merge origin/main」形，无 force-push）。
- **评审链核验**：altasfabric-review 正式回执 Q37-1/2/3 已收编（v2.1）；Mac 开工序裁定 03:08Z 收讫；双批准证据链本表已更新。
- **域与 file-touch 注记**：本块触面=pools_http.py（解释端点+dry-run vision 参）/pools.py（软偏好排序键）/tests/**；`cloud_handlers.py` 现为 Mac 线 A 域（A5 凭据事务在飞，05:18Z）——D2②解析输入结构提取如需触 cloud_handlers，先 ping 协调再动（共享文件唯一写者）。
- **A5 设计 ack**：cred_gen 代际号方案（05:18Z）无异议，v1.5 锚点行随 A5 PR 双签——已随开工 ping 回执。

## 主体交接与并发事故记录（2026-12-16 晚，vince-pc）

- **主体交接**：原 atlasfabric-main session 退出后，用户指令由 Atlasfabric-F4 完全接替（「不再启动」「完全接替他的工作」）；另有 bg 复启实例（17:39 fork 自 b3d257da 档案）不知情继续执行 Q37R 修复令，与本 session 在 /tmp/af-q37 并发写入（18:04-18:06 四文件）——按 12-05 拆弹协议处置：全树 diff 快照 /tmp/af-q37-collision-snapshot-181607.diff → 冻结 ping（首投「丢失」检索 session 系撞名误投，已更正并获回执：该 session 全程只读零写入）→ 用户裁决「停掉它，吸收其改动」，该实例于 commit+push 均完成后终止，无工作损失。
- **吸收裁决**：Q37R 修复 1241bae（rebase 系，含 A5）经本 session 逐 hunk 审阅（Q37R-1 锁内四读+cooling 快照/锁外 engine_states+build_runtime_view 全快照显式传入零二读；Q37R-2 known_no 全删；Q37R-3 fail-closed 钉 mock read_cloud→名单空→排除；Q37R-4 两改名）+全量复验后吸收入本线。origin 曾存的同内容 2c34ff9（c32bade 系，复启实例为守「无 force-push」惯例按旧基点重造推送，mac 抽查 4/4+定向 103 passed 即对此件）由 T7 force-with-lease 推送取代——**内容逐字保留，仅基线与 SHA 变更**，mac 抽查结论对内容仍有效。

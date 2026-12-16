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
| T3 | 软偏好契约出证（RED·R3） | **RED 已出证 2026-12-16**：tests/test_q37_vision_soft_order.py V1-V8 逐例（#151 R3 表）+vision_known_yes 双键填充测。RED 实测 **5 failed / 5 passed**（红因=v1/v5/v6 软偏好排序缺失+两填充测 AttributeError 字段缺失；绿=V2 优先级/V3 known-no 排除/V4 home 锚定/V7 原因族/V8 缺失未知五枚回归钉） |
| T4 | 保守软偏好实现（GREEN·R3） | **完成（RED→GREEN）2026-12-16**：pools.py ①RuntimeView.vision_known_yes 字段（双键同 known_no 构：spec 键+spec.model_id；caps 缺失不入集）②build_runtime_view 填充 ③select_pool 保守重排（req.vision=true 时同优先级 cloud 槽位内 yes→unknown 稳定组排；非云 solo 组序不变；vision=false 恒旧序=回退键；重排先于 first_only 截断=V6/Q37-2）。Q37 两套件 **29 passed**；池回归 5 文件 153 passed；全量 **1663 passed/1 skipped/111 subtests exit 0** |

## 开工回执（2026-12-16，vince-pc）

- **开工门核验**：P0-3 拆分落地 0.1.37（ffdc45f，server.py 6152→3859+cloud_handlers 878+pools_http 1663）；#158/#159/#160 按用户批准序合入（9953d77/637dd29/fab9b9c）——routing 域让位生效；三分支 merge-forward 代执行已 ping 报备（机制「任务分支 merge origin/main」形，无 force-push）。
- **评审链核验**：altasfabric-review 正式回执 Q37-1/2/3 已收编（v2.1）；Mac 开工序裁定 03:08Z 收讫；双批准证据链本表已更新。
- **域与 file-touch 注记**：本块触面=pools_http.py（解释端点+dry-run vision 参）/pools.py（软偏好排序键）/tests/**；`cloud_handlers.py` 现为 Mac 线 A 域（A5 凭据事务在飞，05:18Z）——D2②解析输入结构提取如需触 cloud_handlers，先 ping 协调再动（共享文件唯一写者）。
- **A5 设计 ack**：cred_gen 代际号方案（05:18Z）无异议，v1.5 锚点行随 A5 PR 双签——已随开工 ping 回执。

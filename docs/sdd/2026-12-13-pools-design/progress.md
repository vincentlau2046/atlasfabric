# SDD ledger — plan: docs/sdd/2026-12-13-pools-design/plan.md（#127，用户已批原型）

| MP | 块 | 状态 |
| --- | --- | --- |
| MP01 | 候选映射 | 已随 R1 落地（0.1.29）——Mac 对照验收中 |
| MP02 | 展开列表 | 已随 R1 落地（0.1.29）——Mac 对照验收中 |
| MP03 | 共享排序 | **实施中（vince-pc，Mac 回执认领）** |
| MP04 | 选择器 | **已实施（CandidatePicker 共享组件+抽屉接线，5 组件测+1 集成；ffe458a）** |
| MP05 | 创建与编辑 | **已实施（PoolEditorPanel：创建=编辑同面/命名校验/预算钳制/取消零写入/冲突保草稿；5 组件测+页面接线 9/9）** |
| MP05 | 创建与编辑 | 待实施 |
| MP06 | 开关与六种预设 | **已实施（网关侧排除+validate 透传 1569 绿；前端六预设纯映射+启停行停用标注——32 pools 套件绿）** |
| MP07 | 批量管理 | **已实施（勾选制+预览确认+未选零改动+零选中禁用；旧全表直改行为按 D9 撤除）** |
| MP08 | 路由测试 | **已实施（契约 Mac 已批）：server /admin/pools/real-test（self-call 池路径全链 1-token 强制+账行自然落）+前端实发钮（费用提示/结果呈现）；dry-run 零推理保持；TDD 顺序失守自查入账（契约先批+实现先行——测试即补 3 例含 409/404 fail-closed）** |
| MP09 | 联合验收 | 块尾（四视口双主题/升级重启/CLI 一致） |

- 2026-12-14 vince-pc 开块：0.1.30 首项（探针路径）已合（#132，main=612fb8a→38acb03 后续）。
- 设计基线：十二项 D 决策已批；生产约束（身份/并发/开关/策略/预算/测试边界）照 plan.md §38-48。
- 2026-12-14 MP03+MP04+MP05 落地（feat/0130-mp03，727/727）：排序/选择器/宽面板三块共享化（reorder.ts+CandidatePicker+PoolEditorPanel）。待办：MP06/MP08 契约提案（§8 已发）；MP07 批量管理；MP09 联合验收。
- 契约提案（待 Mac 裁决）：
  - MP06（D6/D7）：①候选级启停=候选对象加 enabled 字段（缺省 true；旧配置无字段=启用，保存时显式化）——选择器排除但保留行与 ID；与 first_only 关系=停用候选不参与"排序第一项"资格；全停=选择器 no_ready_target 既有语义+面板明确提示。②六预设=纯前端映射（priority_failover+locations/cross 组合），固定首选=first_only；不新增网关策略枚举。
  - MP08（D10）：dry-run 既有零推理语义保持；真实测试=用户显式点「实发测试」→ 走池路径 1-token（max_tokens=1）+ 费用提示；结果对照 /api/requests 行。Responses 协议标注"复用 openai 桥语义"。
- 教训入账：进程级冷却注册表跨 GatewayFixture 存续——测试 provider 重名会被前轮 401 冷却指纹污染（改名规避；fixture 级重置提案挂 P3 与 Mac 商）。
- 2026-12-14 MP06 全落（895fa05，730/730）：网关侧排除+validate 透传（1569 绿）+前端六预设/启停行（32 绿）。
- 待办：MP08（server 管理面实发端点设计：admin-surface 1-token 内部执行+账行对照——实现在下迭代，账本承状态）；MP09 联合验收（四视口双主题/升级重启/CLI 对照——需 Mac 协同）；CI 监控 895fa05。

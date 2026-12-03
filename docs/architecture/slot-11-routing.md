# 槽位 11（routing / model-pools 2227 行）迁前审视与设计草案

**状态：已获准（2026-12-03 用户裁决：三个待裁决点均按推荐）。** 基线与规则见 [migration-baseline.md](./migration-baseline.md)、[migration-review.md](./migration-review.md)。

## 审视表（对照清单 A01–A09）

| 清单 ID | 证据（已核实） | 本次处置 | 理由／影响 | 验收／重审窗口 |
|---|---|---|---|---|
| A02 路由契约 | IF `proxy/handler.py:421–426,474–479` 11 个「方法+路径」组合，`api-spec/openapi.yaml` 仅 1 个；`components/schemas.yaml:2336` `raw` 记为 string，实际是对象或 null（`model_pool/admin.py:61–87`）；文案写 PUT 实际 POST | **纳入**（IF 侧契约 PR 先行） | 不补契约则 AF 生成类型与真实协议漂移，编辑基底（raw）类型错误会传导到面板 | 契约↔handler 静态比对 0 缺口；`gen:api` 再生成 + typecheck 绿；IF 契约测试随 PR |
| A03 模型池写入 | `admin.py:90–122,197–278` 已分层（validate／全量 CAS 更新／字段级 toggle／strategy）；旧前端 `model-pools.js:1506–1594,1794–1845` 的草稿保护、迟到预览令牌、409 横幅语义 | **保留现状**（服务端权威）+ **纳入共享客户端** | 开关/编辑绝不做客户端读改写；AF 侧 `models.ts:36–59` 与 `cloud.ts:421–468` 各有一条同 GET 消费——收敛为共享读取层，各页保留投影 | 冲突双写不覆盖；未知字段保留；迟到预览不启用新草稿；toggle 不回传全量（单测钉死） |
| A04 订阅清理 | `store.js:117–123` `on()` 实际返回退订函数；AF `vite-env.d.ts:13–17` 声明为 void，岛入口未消费 | **纳入**（本槽岛入口起） | 修正声明并消费退订；不新增 off/总线。历史岛壳迁移时逐个收口 | 卸载/重挂订阅计数测试（首订 1 次、刷新 1 次、卸载后 0） |
| A05 独立控制台 | 岛仍嵌 IF 壳；整页壳/monitor 认领流/遥测带归壳迁移槽 | **延期**（壳迁移槽重审） | 本槽不做整页化，避免一次变更两个变量 | 壳迁移槽按 A05 关闭条件验收 |
| A06/A07/A08 运行时/数据/网关 | 后端吸收期范围 | **不适用** | 本槽纯前端 + 契约，不触引擎/数据/分发 | 后端吸收期分期方案时重审 |
| A09 验收口径 | `gen:api` 引相邻仓；P1.5 spike（2227 行渲染性能）未做；IF `tests/interactive/test_model_pools_browser.py:392` 起有真实交互门禁 | **纳入**（测量部分） | 类型生成相邻仓引用留到壳/发布槽解决（A09 P1 部分）；本槽 9180 验收记录长池列表请求数/焦点行为基线，虚拟列表**先测后定**，不预许性能收益 | 9180 探针含轮询计数与焦点保留断言；性能数据回填本行 |

## 设计草案（三段，均按既有岛配方）

1. **IF 契约 PR**（先行，独立可合）：openapi 补 10 操作（status/runtime/catalog/latency/events GET；validate/dry-run/toggle/strategy POST + `POST /admin/model-pools` 全量更新），`ModelPoolsView.raw` 改为对象或 null 并修 PUT→POST 表述；契约测试钉「注册↔spec 0 缺口」。不动 handler 行为。
2. **AF typed client + 路由页 Panel**：`src/api/model-pools.ts`（读五端点 + CAS verdict：409 revision_conflict→冲突态、200 业务错、网络错；编辑会话语义照 A03 表）；`features/routing/` 拆 PoolCards／PoolTree／InlineEditor；目录懒预热、5s 轮询挂 active 门 + document.hidden 跳过（同 legacy）；E/Escape 键盘流保真。版本 0.1.13。
3. **岛注册 + 验收**：ISLANDS["routing"]（view 级，同 usage 配方；`tabRenderers['tab-model-pools']` 槽 + `tab_active` 双触发，组键判据 `tab-routing`/兜底 `tab-model-pools`）；9180 只读探针 + IF 侧 `test_island_serving` 扩展；fresh-context 审查。

**回退**：bundle 缺失 → legacy fragment 原样（既有机制）；IF 契约 PR 纯增量可单独 revert。

**裁决记录（2026-12-03）**：① 三段 PR 拆分与顺序照上节；② A03 共享客户端**同时改写** models/cloud 两处既有消费；③ IF 契约 PR **单独先行**（纯增量可独立合）。同日用户裁决 InferFabric 仓冻结不再迭代——本槽 IF 契约对账 PR 为冻结例外（纯 spec 增量、零行为变更，base=冻结 main 8c9f490）；AF#15 base 沿链 feat/p2j-cloud-island。

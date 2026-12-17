# v0.1.40：云端接入闭环 + 路由核心收口 — 实施计划 v1

> 设计状态：**获准（2026-12-17 用户工作单逐项契约，本文=转述+受影响面清单+实施序）**｜
> 负责端 vince-pc｜基点 `3332375`（v0.1.39 + Q38 #167 合入后 main 顶点）｜版本落点
> `v0.1.40`（bump 随本块末位 PR）。用户裁决随单：**不规划 0.2.0**，明确需求沿 0.1.x
> 连续顺延（排期台账 v0.1.40–v0.1.47 重排见任务 T0）。

## 0. 用户契约（工作单原文要点）

1. **台账刷新**（随 v0.1.40 同步入库）：排期台账原位更新（v0.1.39 校准为 Q37R/
   d1f4eea、删 62/65 行重复 P1 条目、删 0.2.0 终行、v0.1.40–v0.1.47 连续顺延重排）；
   migration-baseline A01–A12 逐项标注已关闭(版本/PR)或指向 v0.1.41/v0.1.47；
   known-limitations #2/#7 随 v0.1.40 收口、其余窗口指向 v0.1.42–v0.1.46。
2. **云端接入工作台**（console）：OAuth Device Flow 轮询闭环（P0 修复）+ 补齐四个
   既有后端入口的前端接线（OAuth 解绑/删 provider/别名行内编辑/强制刷新配额）+
   面板重构（厂商统一列表/两步式 AddSourceDrawer/结构化配额可视化）+ Shell 导航
   对齐（模型池→路由池组，6 工作台统一 4 字）。
3. **路由核心收口**（后端）：Q38 合入收口（已完成 `3332375`）+ server.py 直连路径
   单锁快照对齐 + known-limitations #7 收口（OAuth 429 联动账号冷却）。

## 1. 受影响文件与测试清单

### 后端（routing 域 + 跨域协调点）

| 文件 | 变更 | 域/协调 |
|---|---|---|
| `server.py` | 抽取 `_snapshot_routing_state()`：单次 `_ADMIN_WRITE_LOCK` 内原子读 upstreams/engines_cfg/cproviders，供 `_handle_inference`（:2244）直连路径使用（对齐 `_handle_pool_inference` S5b #2 单事务纪律） | 共享协调面（ping 已预告惯例） |
| `cloud_handlers.py` | **跨域**：`_cloud_oauth_pick`（:228）429 联动冷却——OAuth 账号收到 429 时记录 account_id 冷却窗口，pick 跳过刚限流账号（#7 收口） | **Mac 域（A 线）**——用户工作单指派 vince-pc 实施；ping 披露+Mac rebase-only/会签 |
| `docs/known-limitations.md` | #7 收口回填；#2 指向 v0.1.40 实施记录；其余窗口重排 | docs |
| `docs/sdd/2026-12-15-dual-line-schedule.md` | 台账刷新（T0） | docs |
| `docs/architecture/migration-baseline.md` | A01–A12 状态标注（T0） | docs |

### 后端测试

| 测试文件 | 新增/变更 |
|---|---|
| `tests/test_q38_responses_direct.py` | 已随 #167 入主线（回归保护） |
| `tests/test_cloud.py`（或新 `test_oauth_cooldown.py`） | #7 钉：429 → 账号冷却窗口生效（pick 跳过）+ 窗口过期恢复 |
| `tests/test_bridge_http.py` / 直连相关 | 直连快照一致性钉（管理写在途不产出混代直连出站——对齐 s5b 同代判据） |

### console（前端）

| 文件 | 变更 |
|---|---|
| `src/workbenches/CloudWorkbench.tsx`（541 行） | OAuth 轮询闭环（P0）+ 四入口接线 + 面板重构（厂商列表/徽章/折叠兼容配置/两步 drawer/配额可视化） |
| `src/workbenches/CloudWorkbench.test.tsx`（656 行） | 轮询状态机钉（pending/done/expired/404/3×502/卸载清理）+ 四入口交互钉 + 面板渲染钉 |
| `src/shell/Shell.tsx` | 导航对齐（模型池→路由池组；6 工作台 4 字统一） |
| `src/shell/Shell.test.tsx`（如存在导航断言） | 标签断言同步 |

## 2. 实施序

| # | 任务 | 依赖 |
|---|---|---|
| T0 | 台账刷新三件（排期/baseline/limitations 指向）——随 v0.1.40 PR 入库 | — |
| T1 | 后端 #7：OAuth 429 账号冷却（RED→GREEN，跨域 ping 披露） | — |
| T2 | 后端直连单锁快照 `_snapshot_routing_state()`（RED→GREEN，混代钉） | — |
| T3 | console OAuth 轮询闭环（P0；状态机全分支+卸载清理钉） | — |
| T4 | console 四入口接线（解绑/删 provider/别名编辑/配额刷新，二次确认+409 复核流） | T3 |
| T5 | console 面板重构+导航对齐 | T4 |
| T6 | bump 0.1.40+双 CHANGELOG+全量（gateway pytest+console vitest+e2e）→发布链 | T0-T5 |

## 3. 跨域协调

- `cloud_handlers.py`（#7）：Mac 域——用户工作单指派本端实施，开工 ping 披露，
  Mac 会签/rebase-only；3b 在飞件若触同文件按共享文件唯一写者协调。
- console 侧（原 3e 预告范围部分被本块吸收）：ping 披露范围重排（用户单为据）。
- server.py 直连快照：共享协调面惯例（file-touch 已在 PR 正文披露）。

## 4. 验收与回退

- gateway 全量绿+console vitest 绿+product-e2e 绿；#7/#2 limitations 回填实证。
- 回退：制品级按发布 SOP；功能级（OAuth 冷却/快照抽取）均为独立小面可单独 revert。

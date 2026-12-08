# AGENTS.md — AtlasFabric

Atlas 家族前端产品线：InferFabric 控制台（app）+ 可复用 UI 包（`@atlaswork/atlasfabric`，npmjs 公网）。
产品规划（需求/特性/路线）与 InferFabric 侧的联动机制见
[InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)。

## 硬规则

- **版本**：`@atlaswork/*` 固定 `0.1.x` 只升 patch 位（0.1.0 → 0.1.1 → …），次/主位冻结；
  每轮修改一个 patch，PR 内 bump + CHANGELOG 加行；
- **发布**：合入 main → 打 tag → CI build + test + publish；首发前必须 `npm publish --dry-run`；
- **一切经 PR**，main 直推禁止；commit 用 conventional commits；
- **token 红线**：npm token 在 `~/.ssh/npmjs-atlas-token.txt`（用法
  `npm --userconfig ~/.ssh/npmrc-atlas <cmd>`）；内容永不打印、永不入库，文件 600；
- **测试**：TDD RED→GREEN；单测 Vitest，e2e 门禁 Playwright（4 视口 × 双主题，语义对齐
  InferFabric 的 `tests/interactive/dashboard_*.cjs`）；不吞退出码（管道 tail 会吞）；
- **双机**：Mac（darwin-arm）+ vince-pc（Linux）交替开发，与 InferFabric 同一套
  开工/收工交接清单（fetch 对齐 main、WIP 先推、一切经 PR）；
  workdir：Mac `/Users/Apple/Projects/atlasfabric`，vince-pc `/home/vince/projects/atlasfabric`；
- **双机协同机制 v2**（2026-12-07 两端协商定稿，收编原三查）——唯一机制文档：
  [docs/dual-machine-collaboration.md](docs/dual-machine-collaboration.md)，要点：
  全仓同时至多一个**实现 PR**（按 diff 路径判定 `packages/**`、`scripts/**`，
  draft 计入；release 位/门禁基建豁免；CI `impl-line-gate` 机器强制）；
  **认领板 = PR 本身**（首 WIP 即推分支 + 开 draft PR，正文头部
  `owner | block | base` 认领块）；分支按块命名不带版本号，版本合入时按合入序
  分配；**SDD ledger 入仓** `docs/sdd/<plan>/progress.md` 随实现分支走；
  **主体切换**按文档 §4 协议（用户一句话随时切：推全部 WIP → ledger 交接行 →
  PR handover → 同分支 worktree 接手）；无认领 = **支援角色**（评审/验证/docs PR，
  不向实现分支直推）；**通知协议 §8**（2026-12-08：协议节点主动 ping 对侧写收端
  inbox `~/.local/state/atlasfabric/ping-inbox.log`，开工/复工第一步读 inbox，
  不可达走 PR 评论 + 报告用户）。当前分工见认领板。
- **方案评审**：fresh-context cross-review 惯例（docs/dual-machine-collaboration.md §5）——
  方案由 Mac 端独立 session `fabric-reviewer` 评审，重大 PR 用 fresh-context subagent 交叉；
- **fixture 脱敏**：公开仓 fixture 不夹带真实模型名/价格/provider 组合/密钥；
- **联动 InferFabric**：控制台构建产物经发布流同步进 InferFabric 仓（网关伺服 dist）；
  API 契约以 InferFabric 的 `api-spec/openapi.yaml` 为唯一事实源，前端类型由此生成。

## 布局（P0 定稿后回填）

```
packages/atlasfabric/   # 可复用包（token/组件/hooks）→ npm @atlaswork/atlasfabric
packages/console/       # InferFabric 控制台 app → 构建产物 dist/（网关伺服，不发 npm）
```

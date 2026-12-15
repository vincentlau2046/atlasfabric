# CLAUDE.md — AtlasFabric

当前仓内是控制台与 UI 库；目标交付是一个 AtlasFabric npm 产品：控制台和有状态网关一起安装、启动，不要求用户另装或检出 InferFabric。分期吸收旧实现，不把前端 `console-v*` tag 或 dist-sync 视为端到端发布；旧仓归档须在完整替代、兼容与回退验收后单独裁决。

**每次迁移先审视，再设计**：按[迁前审视规则](docs/architecture/migration-review.md)逐项对照[架构基线和优化清单](docs/architecture/migration-baseline.md)，注明本次纳入、保留、延期或不适用的理由，再写方案；裁决落盘后才实施。既有前端阶段的范围、兼容与联动机制仍见 [InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)。

## 硬规则

- **版本**：`@atlaswork/*` 固定 `0.1.x` 只升 patch 位（0.1.0 → 0.1.1 → …），次/主位冻结；
  每轮修改一个 patch，PR 内 bump + CHANGELOG 加行；
- **发布**：每个产品版本只有一位发版主责，统筹版本位、CHANGELOG、tag 和发布。指定已合入 `main` 的提交构建唯一最终 tgz；双端对同一 SHA256 验收后才给该提交打 tag（跨平台判据 = tar 层同 sha：`gzip -dc X.tgz | sha256sum`——gzip 头 OS 字节由平台 zlib 写入，tgz 全件同 sha 仅同平台可比；0.1.15 验收实证）按当次授权触发 `publish.yml`，只校验并发布验收原件、不重打；首发前必须 `npm publish --dry-run`；
- **唯一主线**：`origin/main` 是唯一长期开发主线；一切经目标为 `main` 的 PR，禁直推、强推或删除 `main`。发布 tag 不另开主线；任务分支合入后清理；commit 用 conventional commits；
- **token 红线**：npm token 在 `~/.ssh/npmjs-atlas-token.txt`（用法
  `npm --userconfig ~/.ssh/npmrc-atlas <cmd>`）；内容永不打印、永不入库，文件 600；
- **测试**：TDD RED→GREEN；单测 Vitest，e2e 门禁 Playwright（4 视口 × 双主题，语义对齐
  InferFabric 的 `tests/interactive/dashboard_*.cjs`）；不吞退出码（管道 tail 会吞）；
- **双机**：Mac（darwin-arm）+ vince-pc（Linux）沿用开工/收工交接清单。每项任务只有一位主写；双方用同一 PR 和仓内计划记录范围、基点 SHA、分支、验收人、发版主责和「交出/接手/受阻」回执。会话消息或 SSH 只读回执仅提醒，不改变归属；
  workdir：Mac `/Users/Apple/Projects/atlasfabric`，vince-pc `/home/vince/projects/atlasfabric`；
- **双机协同机制 v2.1**（2026-12-07 定稿 v2；2026-12-15 v2.1 分域双线）——唯一机制文档：
  [docs/dual-machine-collaboration.md](docs/dual-machine-collaboration.md)，要点：
  **分域双线**：实现 PR 按 diff 路径判域（`packages/**`、`scripts/**`；cloud/routing
  两域并行各持一条，共享/未收编路径=general 全局线互斥；draft 计入；release 位/
  门禁基建/tests 豁免；CI `impl-line-gate` 机器强制；域清单与门禁脚本同源同步见
  机制文档 §7）；
  **认领板 = PR 本身**（首 WIP 即推分支 + 开 draft PR，正文头部
  `owner | block | base` 认领块）；分支按块命名不带版本号，版本合入时按合入序
  分配；**SDD ledger 入仓** `docs/sdd/<plan>/progress.md` 随实现分支走；
  **主体切换**按文档 §4 协议（用户一句话随时切：推全部 WIP → ledger 交接行 →
  PR handover → 同分支 worktree 接手）；无认领 = **支援角色**（评审/验证/docs PR，
  不向实现分支直推）；**通知协议 §8**（2026-12-08：协议节点主动 ping 对侧写收端
  inbox，不可达走 PR 评论 + 报告用户）。当前分工见认领板。
  - **开工/复工**：**读 ping inbox**（`~/.local/state/atlasfabric/ping-inbox.log`，机制 §8）；`git fetch --prune origin`，从最新 `origin/main` 的明确 SHA 开短分支，续做时重新核对；不拿本地滞后的 `main`、运行版本或 npm `latest` 当开发基点。
  - **合入前**：重新 fetch，核对 `git merge-base --is-ancestor origin/main HEAD`。落后时由主写端在任务分支 `git merge origin/main`，更新 PR 并按新 head 复验受影响项。逐条合入；前一条改变 `main` 后，下一条重核。合并由用户执行，或按该次明确授权由指定端执行。
  - **平台门禁**：`af-mainline` 用 PR 的实际 head（不是 GitHub 合成合并提交）对照当次拉取的 `origin/main`。门禁脚本入主线后使用主线副本；引入门禁的 PR 先自测。检查在 `main` 可用后设为必过，并在分支保护开启「合入前必须与基线同步」以覆盖检查结束到点击合入之间的变化。这个 Git 检查不代替评审或双端验收。
- **新 session 一律 worktree 隔离**：接手即 `git worktree add /tmp/<dir> <branch> <显式基点>`，
  绝不切共享树 HEAD、绝不在共享树新增未提交改动；worktree 放 /tmp（禁共享树内建目录，
  会被对方 `add -A` 扫入）；`git add` 只用显式路径；共享树遗留 M 文件先快照+diff 落 /tmp
  再拆弹（2026-12-05 单 worktree 双 session 事故裁决）；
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

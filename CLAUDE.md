# CLAUDE.md — AtlasFabric

当前仓内是控制台与 UI 库；目标交付是一个 AtlasFabric npm 产品：控制台和有状态网关一起安装、启动，不要求用户另装或检出 InferFabric。分期吸收旧实现，不把前端 `console-v*` tag 或 dist-sync 视为端到端发布；旧仓归档须在完整替代、兼容与回退验收后单独裁决。

**每次迁移先审视，再设计**：按[迁前审视规则](docs/architecture/migration-review.md)逐项对照[架构基线和优化清单](docs/architecture/migration-baseline.md)，注明本次纳入、保留、延期或不适用的理由，再写方案；裁决落盘后才实施。既有前端阶段的范围、兼容与联动机制仍见 [InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)。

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
- **双机协同三查**（2026-12-07 事故裁决：0.1.8④ 与 0.1.10 并行开发，两线同改
  `scripts/acceptance/product-e2e.sh` 第 26 步相撞，Mac 线整体撤下）——
  ①开工查在途：列 open PR/分支并扫其触碰的文件清单，与自己的改动面求交；相交则
  先对齐合序再动手（版本号大者让位或避让）；
  ②收工对齐：长任务收工推 PR 前 `git fetch` + `git merge-tree` 试合 origin/main，
  冲突当场解决或 rebase，不带陈旧基点合入；
  ③同文件让号：两条版本线改同一文件（尤其 e2e 步骤号、目录、schema 这类顺序敏感
  区），先合者占号，后开工者顺延或拆文件，绝不按自己分支的旧编号写死；
- **新 session 一律 worktree 隔离**：接手即 `git worktree add /tmp/<dir> <branch> <显式基点>`，
  绝不切共享树 HEAD、绝不在共享树新增未提交改动；worktree 放 /tmp（禁共享树内建目录，
  会被对方 `add -A` 扫入）；`git add` 只用显式路径；共享树遗留 M 文件先快照+diff 落 /tmp
  再拆弹（2026-12-05 单 worktree 双 session 事故裁决）；
- **方案评审**：fresh-context cross-review 惯例移植（dual-machine-collaboration.md §4）——
  方案由 Mac 端独立 session `fabric-reviewer` 评审，重大 PR 用 fresh-context subagent 交叉；
- **fixture 脱敏**：公开仓 fixture 不夹带真实模型名/价格/provider 组合/密钥；
- **联动 InferFabric**：控制台构建产物经发布流同步进 InferFabric 仓（网关伺服 dist）；
  API 契约以 InferFabric 的 `api-spec/openapi.yaml` 为唯一事实源，前端类型由此生成。

## 布局（P0 定稿后回填）

```
packages/atlasfabric/   # 可复用包（token/组件/hooks）→ npm @atlaswork/atlasfabric
packages/console/       # InferFabric 控制台 app → 构建产物 dist/（网关伺服，不发 npm）
```

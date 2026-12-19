# AGENTS.md — AtlasFabric

本仓交付一个 npm 产品 `@atlaswork/atlasfabric`：有状态网关与控制台打包在同一个包里，一次安装、一条命令启动。
产品能力分期吸收自 InferFabric（基线 v7.12.47；IF 的 7.12.x 已收束于 v7.12.50，不再迭代）。

开发命令、目录布局与网关模块分工见 [CLAUDE.md](CLAUDE.md) 的「布局」「开发命令」两节；本文件只列规则，两处不一致时以 `CLAUDE.md` 为准。

## 硬规则

- **版本**：产品包 `@atlaswork/atlasfabric` 固定 `0.1.x` 只升 patch 位（0.1.0 → 0.1.1 → …），次/主位冻结；
  每轮修改一个 patch，PR 内 bump（四个版本位一起改，见 CLAUDE.md）+ 双 CHANGELOG 加行；
- **发布**：每个产品版本只有一位发版主责。指定已合入 `main` 的提交构建唯一最终 tgz；双端对同一 SHA256 验收后
  才给该提交打 tag（跨平台判据是 tar 层散列一致，不是 tgz 全件）；`publish.yml` 只能手动触发，且只校验并发布
  已验收的原件，不重新打包；首发前必须 `npm publish --dry-run`；
- **唯一主线**：`origin/main` 是唯一长期开发主线；一切经目标为 `main` 的 PR，禁直推、强推或删除 `main`；
  任务分支合入后清理；commit 用 conventional commits；
- **token 红线**：npm token 在 `~/.ssh/npmjs-atlas-token.txt`（用法
  `npm --userconfig ~/.ssh/npmrc-atlas <cmd>`）；内容永不打印、永不入库，文件 600；
- **测试**：TDD RED→GREEN；不吞退出码（管道 tail 会吞）。控制台与 UI 库单测用 Vitest，网关单测用 pytest，
  启动器单测用 `node --test`；控制台 e2e 用 Playwright（4 视口 × 双主题）；产品包端到端验收用
  `scripts/acceptance/product-e2e.sh`；
- **双机**：Mac（darwin-arm）+ vince-pc（Linux）协作，每项任务只有一位主写；
  workdir：Mac `/Users/Apple/Projects/atlasfabric`，vince-pc `/home/vince/projects/atlasfabric`；
- **双机协同机制 v2.1**（2026-12-07 定稿 v2；2026-12-15 v2.1 分域双线）——唯一机制文档：
  [docs/dual-machine-collaboration.md](docs/dual-machine-collaboration.md)，要点：
  **分域双线**：实现 PR 按 diff 路径判域（`packages/**`、`scripts/**`），cloud 与 routing 两域可并行各持一条，
  其余路径属全局线、与任何实现线互斥；draft 计入；release 位、门禁基建、tests 豁免；CI `impl-line-gate` 机器强制；
  **认领板 = PR 本身**（首 WIP 即推分支 + 开 draft PR，正文头部 `owner | block | base` 认领块）；
  分支按块命名不带版本号，版本合入时按合入序分配；**SDD ledger 入仓** `docs/sdd/<plan>/progress.md` 随实现分支走；
  **主体切换**按文档 §4 协议（推全部 WIP → ledger 交接行 → PR handover → 同分支 worktree 接手）；
  无认领 = **支援角色**（评审 / 验证 / docs PR，不向实现分支直推）；
  **通知协议 §8**：协议节点主动 ping 对侧收端 inbox `~/.local/state/atlasfabric/ping-inbox.log`，
  开工 / 复工第一步读 inbox，不可达走 PR 评论 + 报告用户。当前分工见认领板；
- **开工与合入**：从刚 fetch 的 `origin/main` 的明确提交开分支，不拿本地滞后的 `main` 当基点；
  合入前重新 fetch 并确认分支包含最新 `origin/main`，落后时由主写端合并后更新 PR 并复验。
  新 session 一律在独立 worktree 里工作，不切换共享检出的分支；合并由用户执行，或按该次明确授权由指定端执行；
- **方案评审**：两链平行各审一维——`altasfabric-review`（vince-pc 上的 Linux session）审方案整体层，
  Mac 端 `fabric-main` 负责跨端交接面终审；重大 PR 另用 fresh-context subagent 交叉；
- **fixture 脱敏**：公开仓 fixture 不夹带真实模型名 / 价格 / provider 组合 / 密钥；
- **API 契约的事实源在本仓**：迁移自 InferFabric 的端点族以仓内 `api-spec/openapi.yaml` 为准，
  `packages/console/src/api/schema.ts` 由它生成，不得手改；AtlasFabric 原生端点族登载在
  `docs/architecture/af-native-api-contract.md`，新增端点必须同步登载。

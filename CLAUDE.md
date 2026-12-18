# CLAUDE.md — AtlasFabric

本仓交付一个 npm 产品 `@atlaswork/atlasfabric`：有状态网关与控制台打包在同一个包里，用户只需 Node，一条命令安装、一条命令启动，不需要另装 Python，也不需要检出 InferFabric。网关是纯标准库的 Python 服务，打包时内嵌 CPython 3.11 运行时；控制台是 React 单页应用，构建产物随包分发、由网关静态伺服。

产品能力分期吸收自 InferFabric（基线 v7.12.47）。InferFabric 的 7.12.x 版本线已收束于 v7.12.50，不再迭代；后续产品迭代在本仓进行。不把前端 `console-v*` tag 或 `scripts/dist-sync.sh` 视为端到端发布；旧仓归档须在完整替代、兼容与回退验收后单独裁决。

**每次迁移先审视，再设计**：按[迁前审视规则](docs/architecture/migration-review.md)逐项对照[架构基线和优化清单](docs/architecture/migration-baseline.md)，注明本次纳入、保留、延期或不适用的理由，再写方案；裁决落盘后才实施。既有前端阶段的范围、兼容与联动机制仍见 [InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)。

## 硬规则

- **版本**：发布到 npm 的产品包 `@atlaswork/atlasfabric` 固定 `0.1.x` 只升 patch 位（0.1.0 → 0.1.1 → …），次/主位冻结；
  每轮修改一个 patch，PR 内 bump + CHANGELOG 加行（版本位共四处，见「布局」）；
- **发布**：每个产品版本只有一位发版主责，统筹版本位、CHANGELOG、tag 和发布。指定已合入 `main` 的提交构建唯一最终 tgz；双端对同一 SHA256 验收后才给该提交打 tag（跨平台判据 = tar 层同 sha：`gzip -dc X.tgz | sha256sum`——gzip 头 OS 字节由平台 zlib 写入，tgz 全件同 sha 仅同平台可比；0.1.15 验收实证）按当次授权触发 `publish.yml`，只校验并发布验收原件、不重打；首发前必须 `npm publish --dry-run`；
- **唯一主线**：`origin/main` 是唯一长期开发主线；一切经目标为 `main` 的 PR，禁直推、强推或删除 `main`。发布 tag 不另开主线；任务分支合入后清理；commit 用 conventional commits；
- **token 红线**：npm token 在 `~/.ssh/npmjs-atlas-token.txt`（用法
  `npm --userconfig ~/.ssh/npmrc-atlas <cmd>`）；内容永不打印、永不入库，文件 600；
- **测试**：TDD RED→GREEN；不吞退出码（管道 tail 会吞）。
  控制台与 UI 库单测用 Vitest；网关单测用 pytest（纯标准库，无 GPU）；启动器单测用 `node --test`。
  控制台 e2e 门禁用 Playwright（4 视口 × 双主题，语义对齐 InferFabric 的 `tests/interactive/dashboard_*.cjs`）；
  产品包端到端验收用 `scripts/acceptance/product-e2e.sh`（见「开发命令」）；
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
- **方案评审**：fresh-context cross-review（docs/dual-machine-collaboration.md §5），两链平行各审一维（用户裁决 2026-12-15）：
  `altasfabric-review`（vince-pc 上的 Linux session）审方案的**整体层**；Mac 端 `fabric-main`（早期台账写作 `fabric-reviewer`）
  负责跨端**交接面**终审。重大 PR 另用 fresh-context subagent 交叉；
- **fixture 脱敏**：公开仓 fixture 不夹带真实模型名/价格/provider 组合/密钥；
- **API 契约的事实源在本仓**：迁移自 InferFabric 的端点族以仓内 `api-spec/openapi.yaml`（IF 冻结快照）为准，
  `packages/console/src/api/schema.ts` 由它生成，不得手改；AtlasFabric 原生端点族以
  [docs/architecture/af-native-api-contract.md](docs/architecture/af-native-api-contract.md) 为单一事实源，
  新增原生端点必须同步登载（`tests/test_af_native_contract.py` 双向比对，漏登即红）。其余契约按域见
  `docs/architecture/` 下的 `providers-contract.md`、`slot-11-routing.md`、`slot-12-config.md`。
  `scripts/dist-sync.sh` 只是把控制台产物送进 InferFabric 仓的过渡工具，不是发布路径。

## 布局

npm workspaces monorepo，三个 workspace，只有第一个发布到 npm：

```
packages/product/     # 正式产品 @atlaswork/atlasfabric（发布到 npm）
  bin/                #   Node 启动器 atlasfabric.cjs（子命令、平台映射、首次启动解包运行时）
  gateway/            #   Python 网关 atlasfabric_gateway/（stdlib-only）+ tests/
  console/ vendor/    #   构建时生成，不入库（控制台单页 + 双平台 CPython 运行时）
packages/console/     # 控制台应用 @atlaswork/atlasfabric-console（私有）：Vite + React + TS，e2e/
packages/atlasfabric/ # 内部 UI 库 @atlaswork/ui-kit（私有）：设计 token、基础组件、图表封装
api-spec/             # OpenAPI 契约快照 → 生成 packages/console/src/api/schema.ts
scripts/              # build-product.mjs（打包）、acceptance/（e2e 与门禁）、check-*.sh（CI 门禁）
docs/architecture/    # 契约、设计、基线文档；docs/sdd/<plan>/progress.md 为入仓的实施台账
contrib/              # 双平台托盘原生 helper（源码 + 构建信息 + sha256 白名单）
```

**版本位**：产品版本分散在四处，升版本时必须一起改——
`packages/product/package.json`、`packages/product/gateway/pyproject.toml`、
`packages/product/gateway/atlasfabric_gateway/__init__.py` 的 `__version__`、`package-lock.json` 内嵌的产品版本；
根 `CHANGELOG.md` 与 `packages/product/CHANGELOG.md` 同时加行。构建脚本会校验打包进运行时的 `__version__`
与 `package.json` 一致，其余几处没有机器校验，漏改会造成版本脱钩。`packages/console` 与 `packages/atlasfabric`
各有独立版本线，不随产品版本升。

**网关模块分工**（`packages/product/gateway/atlasfabric_gateway/`）：`server.py` 是 HTTP 分派入口；
Handler 方法按域拆在 `cloud_handlers.py`（云端 provider / OAuth）、`config_handlers.py`（配置）、
`engine_handlers.py`（引擎 / 能力包）、`security_handlers.py`（鉴权 / 密钥 / 导入），后三者经 `ServerDeps`
取依赖。`pools.py` 是逻辑模型池的选择器内核，`pools_http.py` 是池的 HTTP 处理域；`cloud.py` 是云端 provider
的配置与模型面；`engines.py` 是本地引擎生命周期。协议转换：`translate.py`（Anthropic Messages 与 OpenAI
Chat 互转）、`anthropic_reverse.py`（OpenAI Chat → Anthropic）、`responses.py`（Responses 协议族）。
改某一域前先按协同机制确认该域当前由哪条实现线持有。

## 开发命令

在仓库根执行。Node 取 `.nvmrc` 指定的版本（当前 22）。

```bash
npm ci                                   # 按 lockfile 安装全部 workspace
npm run lint                             # ESLint（各 workspace）
npm test                                 # Vitest 单测（各 workspace）
npm run typecheck                        # tsc --noEmit
npm run build                            # 构建控制台 → packages/console/dist/
npm run gen:api -w @atlaswork/atlasfabric-console   # 由 api-spec 重生成 schema.ts
git diff --exit-code -- packages/console/src/api/schema.ts   # 有差异 = 契约漂移（CI 必过）

# 网关 pytest —— 必须在完整检出里跑：有测试读取 docs/architecture/ 下的契约文档
# 网关要求 Python >= 3.11；系统默认 python3 可能更旧，先 `python3 --version` 确认
cd packages/product/gateway && python3 -m pytest tests -q

# 启动器单测 —— Node 22 下 `--test` 的目录参数会被当作模块执行而报错，必须给出测试文件
node --test packages/product/bin/*.test.cjs

# 控制台 e2e（本机需装 Chrome；CI 不跑，属本地门禁）
npm run e2e:playwright -w @atlaswork/atlasfabric-console

# 产品包：构建候选包 → 端到端验收（隔离 root + 桩引擎，不碰生产实例）
node scripts/build-product.mjs           # 产物 .product-cache/*.tgz 及旁置 .sha256；会下载并校验双平台运行时
bash scripts/acceptance/product-e2e.sh   # 末行须为 PRODUCT-E2E PASS

# 合入前门禁（PR 的实际 head 对照刚 fetch 的 origin/main）
bash scripts/check-mainline.sh <PR head 的 40 位 SHA>
```

CI（`.github/workflows/ci.yml`）必过项：`impl-line-gate`、lint + test + typecheck、API 契约漂移检查、
build、网关 pytest（无 GPU 核心用例）、`product-e2e`；`mainline.yml` 另跑 `af-mainline`。
新增网关 dev 依赖时，`pyproject.toml` 的 `[dependency-groups] dev` 与 `ci.yml` 的安装行要同步改。

**平台注意**（2026-12-18 darwin 实测）：网关 pytest 全量在 macOS 上有 5 个存量环境失败
（docker bind-mount 用例 ×4、`/api/status` capabilities 的 `engine_domain` 断言 ×1），
启动器测试有 1 个（tray 无头用例——用例以 X11 形态模拟无头，darwin 侧托盘伴侣走「助手缺席降级」分支）。
均为平台前提不满足，不是回归信号；涉及这些域的验证以 Linux 侧为准（CI 的网关 pytest 跑在 ubuntu 上）。

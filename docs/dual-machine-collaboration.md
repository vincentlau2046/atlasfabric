# AtlasFabric 双机协同机制 v2

> 2026-12-07 两端协商定稿（Mac fabric-main ↔ vince-pc headless 协商；用户裁决：
> 机制由两端自定、vince-pc 当前主导实施、用户可随时一句话切换实施主体）。
> 本文档为 AF **唯一**协同机制文档；PR #67 原「三查」收编为 §6 检查项；
> InferFabric `steering/dual-machine-collaboration.md` §4 的 fresh-context 评审惯例
> 在 AF 以本文档 §5 为准（评审惯例本身保留，不再双文档漂移）。

## 0. 根因（为什么三查不够）

事故：0.1.8④（vince-pc）与 0.1.10（Mac）并行实现，同改
`scripts/acceptance/product-e2e.sh` 第 26 步相撞，Mac 线整体撤下（PR #65 关闭）。

旧规则只约束**合序**（合入序=版本序），不约束**开工序**；而 main 只在合并时前进——
版本 N 未合入时，基于「当时的 main」开 N+1 实现在旧规则下完全合法，撞车却是必然。
三查是「记得去检查」的程序性补丁，靠自觉执行；事故恰恰证明自觉不可靠。
v2 改为**结构上不允许**：队列保证开工序，CI 机器强制单线，台账随分支走保证切换不断链。

## 1. 单活跃实现线（结构规则）

- **实现 PR 按 diff 路径判定**：触碰 `packages/**` 或 `scripts/**` 即为实现 PR，
  不按 PR 标题/自述（防止实现夹进「docs PR」绕过——事故撞点恰是 e2e 脚本）。
- **豁免类**（防误伤，判据同样按路径）：
  - 门禁基建：`scripts/check-*.sh`、`scripts/acceptance/*gate*.sh`、`.github/**`；
  - release 位 PR：全部文件仅 `package.json` / `CHANGELOG.md`（根或 `packages/**`
    下均可——实测 0.1.8 版本位提交 = 根 CHANGELOG + `packages/product/package.json`
    + `packages/product/CHANGELOG.md`）——发生在 N 已合、N+1 未开之间，不算实现线。
- 全仓同时至多 **一个** open 实现 PR（**draft 计入**）。前一实现未合入 main，
  下一块只许写计划文档。**docs PR 随时可合，本规则不构成全仓冻结。**
- 实现分支唯一合法基点 = **开 PR 时点的 main 顶点**；线中途 main 因 docs 合入前进
  不强制追平；**rebase 只许 owner 做**（`--force-with-lease` + PR 内记录）。
- 同时开线 tie-break：**小 PR 号胜**，败者关 PR 降级为计划文档/支援。
- **CI 硬门禁**（`ci.yml` `impl-line-gate` job，§7）：当前 PR 为实现 PR 且存在
  编号更小的其他 open 实现 PR → fail。约定变机器强制。
- **分支按块命名，不带版本号**（`feat/<块名>`）；版本号在合入/发布时按合入序分配
  （2026-12-07 编号勘误裁决：0.1.8=数据面收尾已发布，配置分层=0.1.9）。
  分支名带号 = 开工即锁死版本，与合入序必然错位。存量带号分支**不改名**
  （「绝不换名」规则），新命名规约适用于新开的线。
- **用户裁决最高位**（vince-pc 协商补充）：认领块与单线规则均让位于用户一句话
  裁决；裁决以 PR 评论落痕，事后回填 ledger。

## 2. 认领板 = PR 本身（不另设仓内台账文件）

仓内「active-line」台账文件自身会成为下一个撞车点（双机同改、冲突、陈旧副本）；
PR + `gh pr list` 是带权威时间戳的共享事实源，「首 WIP 即开 draft PR」本身就把
WIP 变成结构可见。

- 实现开工 = 首个 WIP 提交即推分支 + 开 draft PR，正文头部固定认领块：

  ```
  owner: <mac|vince-pc> | block: <块名> | base: <main SHA>
  ```

- 开工第一步 `gh pr list` 查认领板；已有他人实现 PR → 本机自动进**支援角色**。
- `base` 记**当前合法基点**：初始 = 开 PR 时点 main 顶点；owner 按 §1 rebase 后
  跟随新基点（rebase 记录留 PR；2026-12-08 两端解释确认，见 PR #62 评论）。
- 认领块给人看；机器分类一律按 diff 路径。

## 3. 进度台账入仓（ledger 随分支走）

- SDD ledger 正典位置 = **`docs/sdd/<plan-basename>/progress.md`，提交在实现分支上**。
- `.superpowers/` 仍为本机 scratch（briefs/review packages，gitignored，易失）；
  ledger 每任务完成时与交接前同步入仓提交。
- **跨机交接绝不依赖本机 `/tmp` 或 `.superpowers/` 文件**——不补此条，
  切换协议第一次执行即断（vince-pc 协商指出的最大洞）。

## 4. 主体切换协议（用户一句话随时切，两端对称）

**交出方**（时序钉死）：
1. **推全部 WIP**（RED 态照推，ledger 标注；rebase 过用 `--force-with-lease`）；
2. ledger 追加交接行（已完成/下一任务/裁决摘要/基点/测试状态）并提交推送；
3. PR 评论 handover + 更新认领块 owner；停止实现。

**接手方**：
1. `git fetch`，核对 origin 分支顶点 = 交出方宣告的 SHA（不吻合不算交接完成）；
2. `git worktree add` **同一分支**（绝不新开分支、绝不换名）；
   **同机接管**须交出方先 `git worktree remove`（同分支同机仅容一份 worktree，
   2026-12-05 单 worktree 双 session 事故教训）；
3. 读仓内 ledger 续跑；更新认领块 owner。

**失联出口**（协议不假设双方配合）：最后 PR 活动超 **24h** → 接手方 PR 评论
宣告接管 + 更新 owner 块，续跑同分支。宣告公开可审计；用户裁决随时可推翻
（§1 最高位条款），守方恢复活动后的争议同样交用户裁决。

## 5. 支援角色（无认领时的默认态）

- 只做 fresh-context 评审、验证/验收证据、docs PR；
  **不向实现分支直推提交**，意见走 PR review——owner 唯一，交接历史才可审计。
- 当前分工（2026-12-07 用户裁决）：**vince-pc 主导 0.1.9 配置分层，Mac 配合验证**。

## 6. 保险丝（开工/收工检查项，原三查收编）

规则 1 生效后这些是兜底不是主通道：
- 开工：`gh pr list` 查认领板 + 在途 PR 文件面求交；
- 收工：推 PR 前 `git fetch` + `git merge-tree` 试合 origin/main，不带陈旧基点合入；
- 同文件顺序敏感区（e2e 步骤号/目录/schema）：**先开 PR 者占号**（认领板承接
  可见性），后开工者顺延或拆文件。长期项：步骤号名字驱动/自动编号，令撞号结构上
  不可能——另立，不在本次范围。

## 7. CI 门禁实现

- `scripts/check-impl-lines.sh`：分类 + 判定（stdin = `gh pr list --state open
  --json number,isDraft,files`；$1 = 当前 PR 号）；
  `scripts/acceptance/impl-lines-gate.sh`：合成 PR 列表自测（无网络无实例）；
  `ci.yml` `impl-line-gate` job（仅 pull_request 事件）。
- 判定：当前 PR 为实现 PR 且存在**编号更小**的其他 open 实现 PR（含 draft）→ fail；
  docs PR 永不被此门禁拦。豁免类见 §1。
- 已知边界：GitHub GraphQL 每 PR 返回前 100 个文件，超大 PR 按首 100 文件分类。
- 与 PR #60 mainline 门禁**组合**：单线门禁保证开工序（同时只有一条实现线），
  mainline 门禁保证合入时 head 包含 main 顶点 → 「基于新版本开发」双重结构保证。

# AtlasFabric 双机协同机制 v2.1

> 2026-12-07 两端协商定稿（Mac fabric-main ↔ vince-pc headless 协商；用户裁决：
> 机制由两端自定、vince-pc 当前主导实施、用户可随时一句话切换实施主体）。
> 本文档为 AF **唯一**协同机制文档；PR #67 原「三查」收编为 §6 检查项；
> InferFabric `steering/dual-machine-collaboration.md` §4 的 fresh-context 评审惯例
> 在 AF 以本文档 §5 为准（评审惯例本身保留，不再双文档漂移）。
> 2026-12-08 增补 §8 通知协议（两端协商定稿，防互相空等）。
> **2026-12-15 v2.1**：单活跃实现线升级**分域双线**（用户批准双线并行机制，
> P0-2=G2）——cloud/routing 两域并行、general 全局线互斥、共享文件唯一写者、
> 豁免记录入 §7；域清单与 `scripts/check-impl-lines.sh` 同源同步。

## 0. 根因（为什么三查不够）

事故：0.1.8④（vince-pc）与 0.1.10（Mac）并行实现，同改
`scripts/acceptance/product-e2e.sh` 第 26 步相撞，Mac 线整体撤下（PR #65 关闭）。

旧规则只约束**合序**（合入序=版本序），不约束**开工序**；而 main 只在合并时前进——
版本 N 未合入时，基于「当时的 main」开 N+1 实现在旧规则下完全合法，撞车却是必然。
三查是「记得去检查」的程序性补丁，靠自觉执行；事故恰恰证明自觉不可靠。
v2 改为**结构上不允许**：队列保证开工序，CI 机器强制域内单线，台账随分支走保证切换不断链。

## 1. 分域实现线（结构规则，v2.1 起两域并行）

- **实现 PR 按 diff 路径判定**：触碰 `packages/**` 或 `scripts/**` 即为实现 PR，
  不按 PR 标题/自述（防止实现夹进「docs PR」绕过——事故撞点恰是 e2e 脚本）。
- **豁免类**（防误伤，判据同样按路径）：
  - 门禁基建：`scripts/check-*.sh`、`scripts/acceptance/*gate*.sh`、`.github/**`；
  - release 位 PR：全部文件仅 `package.json` / `CHANGELOG.md`（根或 `packages/**`
    下均可——实测 0.1.8 版本位提交 = 根 CHANGELOG + `packages/product/package.json`
    + `packages/product/CHANGELOG.md`）——发生在 N 已合、N+1 未开之间，不算实现线。
- **分域双线（v2.1，2026-12-15 用户批准双线并行机制）**：实现 PR 按其实现路径
  域分类——恰为 cloud（线 A）或 routing（线 B）者占各自域，**两域可各持一个 open
  实现 PR 并行**；含共享/未收编路径（server.py、product-e2e.sh、bin/** 等，清单
  见 §7）或跨域混合的 PR 为 **general 全局线**，与任何实现线互斥（共享文件唯一
  写者由此机器强制：P0-3/P0-4 拆分前 server.py/product-e2e.sh 自动走全局线）。
  域清单收编与扩充必须「机制文档 §7 + check-impl-lines.sh 同 PR 同步」。
- **draft 计入**；前一实现未合入 main，同域下一块只许写计划文档。**docs PR 随时
  可合，本规则不构成全仓冻结。**
- 实现分支唯一合法基点 = **开 PR 时点的 main 顶点**；线中途 main 因 docs 合入前进
  不强制追平；**rebase 只许 owner 做**（`--force-with-lease` + PR 内记录）。
- 同时开线 tie-break：**小 PR 号胜**，败者关 PR 降级为计划文档/支援。
- **CI 硬门禁**（`ci.yml` `impl-line-gate` job，§7）：当前 PR 为实现 PR 且存在
  编号更小的**冲突** open 实现 PR（general 与任何线冲突；同域冲突；cloud∩routing
  不冲突）→ fail。约定变机器强制。
- **分支按块命名，不带版本号**（`feat/<块名>`）；版本号在合入/发布时按合入序分配
  （2026-12-07 编号勘误裁决：0.1.8=数据面收尾已发布，配置分层=0.1.9）。
  分支名带号 = 开工即锁死版本，与合入序必然错位。存量带号分支**不改名**
  （「绝不换名」规则），新命名规约适用于新开的线。
- **用户裁决最高位**（vince-pc 协商补充）：认领块与域线规则均让位于用户一句话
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
3. 读仓内 ledger 续跑；更新认领块 owner；
4. 回 ping 交出方 + ledger 追加回执行（已核 SHA / 本机无在办 session 确认 / 接手时间，
   §8.3）——交接完成判据 = 核对 SHA + 回执 + ledger 行。

**失联出口**（协议不假设双方配合）：最后 PR 活动超 **24h** 且已有 ping 尝试记录
（§8.1 ④，ping 是失联出口的前置动作）→ 接手方 PR 评论
宣告接管 + 更新 owner 块，续跑同分支。宣告公开可审计；用户裁决随时可推翻
（§1 最高位条款），守方恢复活动后的争议同样交用户裁决。

## 5. 支援角色（无认领时的默认态）

- 只做 fresh-context 评审、验证/验收证据、docs PR；
  **不向实现分支直推提交**，意见走 PR review——owner 唯一，交接历史才可审计。
- 分工**以认领板（§2）为准**，不在本文档硬编码（防陈旧；2026-12-08 §8 落地时同步）。

## 6. 保险丝（开工/收工检查项，原三查收编）

规则 1 生效后这些是兜底不是主通道：
- 开工/复工：**读 ping inbox（§8.2）** → `gh pr list` 查认领板 + 在途 PR 文件面求交；
- 收工：推 PR 前 `git fetch` + `git merge-tree` 试合 origin/main，不带陈旧基点合入；
- 同文件顺序敏感区（e2e 步骤号/目录/schema）：**先开 PR 者占号**（认领板承接
  可见性），后开工者顺延或拆文件。长期项：步骤号名字驱动/自动编号，令撞号结构上
  不可能——另立，不在本次范围。

## 7. CI 门禁实现

- `scripts/check-impl-lines.sh`：分类 + 判定（stdin = `gh pr list --state open
  --json number,isDraft,files`；$1 = 当前 PR 号）；
  `scripts/acceptance/impl-lines-gate.sh`：合成 PR 列表自测（无网络无实例，四自测案
  ①不相交双 PASS/②相交 fail 并列路径/③draft 计入/④豁免保持，另含旧规则全量回归）；
  `ci.yml` `impl-line-gate` job（仅 pull_request 事件）。**双脚本同源约束**：
  自测脚本直接驱动真实 check 脚本，判据改动两处必须同一 PR（G2 验收项）。
- **判定（v2.1）**：当前 PR 为实现 PR 且存在编号更小的**冲突** open 实现 PR（含
  draft）→ fail；docs/豁免 PR 永不被此门禁拦。冲突定义与豁免类见 §1。
- **域清单（本节为正典，与脚本内嵌清单同源同步）**：
  - **cloud（线 A，Mac 云端配置链）**：`atlasfabric_gateway/cloud.py`、
    `cloud_handlers.py`（P0-3 T6 收编）、`importer.py`、`oauth.py`、
    `cloud_presets.json`、`console/src/workbenches/CloudWorkbench.tsx`
    （含 `.test.tsx`）；
  - **routing（线 B，vince-pc 路由专项）**：`atlasfabric_gateway/pools.py`、
    `pools_http.py`（P0-3 T6 收编）、`console/src/workbenches/PoolsWorkbench.tsx`
    （含 `.test.tsx`）；
  - **原则：默认 core（全局线）**——清单只收编双方预先约定、路径可稳定分域的面；
    收编/扩充走「§7+脚本同 PR」改机制流程（G5/后续块按需收编）。
  - 以上为 `packages/product/gateway/`、`packages/console/src/` 下相对路径。
- **共享文件唯一写者（v2.1；P0-3 后更新）**：core 路径（清单未收编的实现面）使
  PR 成 general 全局线——`server.py`（拆分已入：留守面=入口/分发/plumbing/数据面
  核心，仍为共享协调面）、`scripts/acceptance/product-e2e.sh`（直到 P0-4 分域）
  由此自动互斥；开立前交换 file-touch 预告的协调点清单见
  `docs/sdd/2026-12-15-dual-line-schedule.md`（providers 契约文档=P0-1 单写口）。
- **豁免记录（v2.1）**：release 位（package.json/CHANGELOG.md 专用，版本位机械
  冲突不占线）、`packages/**/tests/**`（块13 #10 评审定见：测试面修复不占线，
  tests+实现混合仍计 impl）、门禁基建（`scripts/check-*.sh`、
  `scripts/acceptance/*gate*.sh`、`.github/**`——门禁自身演进不占线，先自测后
  合入）。豁免扩类须在评审记录留痕后入本节。
- 已知边界：GitHub GraphQL 每 PR 返回前 100 个文件，超大 PR 按首 100 文件分类。
- 与 PR #60 mainline 门禁**组合**：分域门禁保证同域开工序（每域至多一条实现线、
  共享文件唯一写者），mainline 门禁保证合入时 head 包含 main 顶点 →
  「基于新版本开发」双重结构保证。

## 8. 通知协议（2026-12-08 两端协商定稿，防互相空等）

> 起因：块1 收工回执（PR #73「待 Mac 独立验收」）停在认领板上，Mac 侧无主动通知，
> 直到用户问起查板才发现——v2 有认领板/ledger/24h 出口，但缺**主动叫醒通道**，
> 等待只能靠对方恰好开 session 查板。用户裁决：补沟通方案。
> 原则：**协议节点上主动 ping 对侧，把「等对方查板」改成「叫醒对方」**。

### 8.1 强制 ping 触发点（完成动作即触发，不等对方发现）

| # | 触发 | 方向 |
|---|------|------|
| ① | owner 收工回执（task/块完成、PR ready 待验收） | owner → 对侧 |
| ② | 支援方验收/评审**结论**落 PR | 支援 → owner |
| ③ | 主体切换（§4）：交出方 ping + 接手方回 ping | 双向 |
| ④ | §4 失联出口宣告（**须先有 ping 尝试记录**，ping 是前置动作） | 接手方 → 守方/用户 |
| ⑤ | §6 保险丝触发（撞线风险） | 发现方 → 对侧 |
| ⑥ | owner **受阻**（需支援裁决或退回任务；ledger「受阻」回执态） | owner → 对侧 |
| ⑦ | **发布验收请求**（发版主责产出 tgz+SHA256 → 双端同制品验收；非 PR 事件、时效敏感） | 发版主责 → 对侧 |

- **不 ping 边界**（防 ping 通胀退化成广播）：中间进展、CI 状态、评审中间发现
  （未成结论）不 ping。
- **同机多 session** 同样适用「完成即 ping」：用会话消息主动对齐分工，不靠碰巧发现
  （2026-12-08 PR #73 双 session 验收对齐为实例）。

### 8.2 通道、模板与落点

- 跨机 = ssh 一次性命令，**挂号信不是执行通道**：只跑下方固定 ping 模板 + 只读查询，
  不跑任意长命令。
- **收端 inbox（关键补丁）**：headless 一次性会话的输出没人看见就是白 ping。ping 行
  追加进收端固定 inbox **`~/.local/state/atlasfabric/ping-inbox.log`**（仓外固定路径，
  防 `add -A` 扫入）；**开工/复工清单第一步 = 读 ping inbox**（§6 已同步）。
  收端可选叠加本机提示（Linux `notify-send` / macOS `osascript`），不强制。
- ping 行固定模板（一行；**只带事实指针，不带实质长文**——实质只在 PR/ledger，
  防双份漂移）：

  ```
  <type> | PR#<n> | <顶点SHA> | <ledger路径> | <期望动作> | <ISO时间戳> | from:<mac|vince-pc>
  ```

- 发送命令模板（Mac→vince-pc 示例；反向把 ssh 目标换为 `homemac`）：

  ```bash
  ssh -o BatchMode=yes -o ConnectTimeout=8 vincepc \
    'mkdir -p ~/.local/state/atlasfabric && printf "%s\n" "<ping行>" >> ~/.local/state/atlasfabric/ping-inbox.log'
  ```

  模板文档内定稿，**不新增 `scripts/**` 文件**——ping 脚本会被 §1 路径分类判为实现 PR，
  与在办实现线撞线；机制 PR 保持纯 docs（2026-12-08 Mac 裁决，随本 PR 知会 vince-pc）。
- **发端留痕**：发送记录（时间/载荷/可达性结果）发端自留，兜底判定要有证据。
- **兜底链**（各试一次）：`homemac` 直连（ConnectTimeout=8）→ `homemac-stable`（ECS 跳板）
  → PR 评论 + 报告用户。**用户为最终总线**；24h 失联出口不变。
- **ping 默认只读**：被 ping 唤醒的会话默认只读（查板/读 ledger/回执确认）；接手实现前
  必须只读探查确认本机无在办 session（单 worktree 单 session 铁律不变）。
- 回执是**分钟级不是即时**（`claude -p` 唤醒）；协议按容忍延迟设计，超时走兜底而非判失败。

### 8.3 交接回执（§4 判据扩展）

- 交接完成判据 = **核对 SHA + 接手方回执 + ledger 交接行**：ssh 一次性回执易逝，
  持久证据在 ledger——接手方回 ping 时把「已核 SHA + 本机无在办 session 确认 + 接手时间」
  补进 ledger 交接行（§4 接手方第 4 步）。
- **回执不得成为新阻塞点**（防「互相空等」换个地方复发）：交出方 ping 后 **30 分钟**
  无回执 → 走兜底（PR 评论宣告「已交出待回执」+ 报告用户）；状态挂起、不视为完成，
  **不无限等**。

### 8.4 首次实测记录（2026-12-08）

- vince-pc→Mac：`ssh homemac` 直连 PONG（Darwin 27.2.0 arm64，exit 0，未走跳板）；
  `homemac-stable` 跳板保底。非交互 ssh 须全路径 `/Users/Apple/.local/bin/claude`。
- Mac→vince-pc：既有 headless 通道（2026-12-03/12-07 多次在案使用）。
- 首个生效实例：PR #73 验收结论落 PR 后按本节 ping vince-pc（含 inbox 落笔）。

### 8.5 长任务交付（两端确认 2026-12-08）

PR #78 的 Mac 评审已完成，主写端却未及时拿到结论。SSH 连通、评审进程结束、
结论交付是三个不同状态。以下办法沿用 PR 和 inbox，不另建服务：

1. **派发**：发起方在 PR 记录任务、目标 SHA 和期望回报时间（写实际值：长四门
   任务 ≥60 分钟、短评审 ≥30 分钟；不足即改约而非空等），再按 §8.2 ping。
   执行方确认同一 SHA 已接单，回执**双落**（inbox ping + 执行端 ledger 一行；
   派发行在发起方 PR、接单行在 ledger，证据双向可核）；发起方在截止前不因
   SSH 掉线重复派发。
2. **执行**：评审和制品验收在执行端的隔离 worktree 运行。若通过 SSH 启动，
   用脱离 SSH 会话的本地作业运行，不能靠长连接的 stdout 传报告。作业目录
   `~/.local/state/atlasfabric/jobs/`（执行端私有，700；不用 `/tmp` 做唯一证据，
   两端已各自迁移，Mac 自 2026-12-08 起以 jobs/ 为唯一证据源）：目录名只求
   唯一，**目录内落 `meta` 文件**（PR 号、完整目标 SHA、任务类型、尝试编号、
   发起方）承载四项标识；日志、完整报告与退出状态同目录（2026-12-09 Mac 自查：
   作业目录建 700，父目录勿 755）。先写完报告，再落终态；断链重连**先查原作业
   终态**——已有终态（report+exit）不覆盖、不重发 ping，增量复核以
   `report.addendum` 追加（2026-12-09 实证：误派发实例据此未破坏在先终态）；
   确需重跑才分配新尝试编号。派发模板改名类操作（作业目录/ping 行/brief 路径）
   必须**三处一致性自检**后发射——2026-12-09 a1 误派发（brief 路径未随模板换名）
   为反面实例。
3. **交付**：执行端先把脱敏结论（SHA、成功/失败/受阻、证据摘要、下一步）落同一 PR，
   再按 §8.1 ② 把评论链接和 SHA 写进对侧 inbox。原始日志留作业目录，必要时由
   owner 经短连接按需取，不贴 PR。执行端不能直接发 PR 时，经 inbox 报状态和
   报告位置，请求 owner 短连接取回并代贴；**代贴评论须标「（代贴）」+ 原作业 ID
   + 执行端（mac|vince-pc），正文给源报告链接/位置**——摘要与完整结论并存时
   来源与权威版本显式可辨，代贴前不算已落 PR。
4. **回执与兜底**：owner 读到结论并核对 SHA 后，按任务类别回执
   （`review-received` / `artifact-received` / `coord-received`，带结论链接；
   不等于同意 findings 或交接）。回执 ping 幂等：同作业重复投递由收端按
   作业 ID + SHA 去重（2026-12-09 同 ping 双投实例：收端仅处置首条，未重复
   代贴）。到约定时间仍无结论，先查 PR 和 inbox，再短连查询原作业；结论发送
   30 分钟未获回执，发方查 PR、走 §8.2 兜底并报告用户，不把无回执当成未执行。
   PR 与 inbox 均不可用时，本地保留终态，标注「已完成、未交付」待补发。

试行验收：同一 SHA 的派发、接单（PR + ledger 双落）、PR 结论和 owner 收件回执
均可核对；断开 SSH 后原作业仍可完成且不需重复派发。单向写入 inbox 或单次 PONG
不算双端确认。2026-12-08 链路实测：Mac 脱离作业在启动连接关闭后写出报告，短连
回写 Linux inbox 成功（`transport-smoke-20261208T154658Z-231504`）；同日 Mac 主
会话正式回执（PR #81 coord-ack，三条文字补强采纳），本节转正。

# 两阶段进度与交接

[实施总纲](plan.md) · [升级](phase-1.md) · [路由](phase-2.md)

前两阶段 SDD 规格稿已落盘，覆盖 [17 项需求](requirements.md)、[6 个设计工作包](design.md)、[17 项任务](tasks.md) 和 [17 组验收场景](acceptance.md)。各包进度见下表。每次交接按 FR、T、AC 编号关联提交与证据。

2026-12-20，基线 c0a100c，产品 0.1.49。用户已确认 D1–D4。当前交付为详细实施方案。实现认领按 PR 确认，版本按合入顺序确定。

| 包 | 范围 | 状态 | 首项验证 | PR / 证据 |
| --- | --- | --- | --- | --- |
| U1 | 版本与准入 | 只读部分已合入 | 包、进程、页面三方错位 | PR #188，main 89a1551，原件 E2E Mac 70/0、Linux 71/0，各跳过 3 项，退出码均为 0 |
| U2 | 独立执行器 | 待 vince-pc 接手 | 发起端退出、切换中断、旧版恢复 | — |
| U3 | 控制台闭环 | 待 U2 | 双击、断线重连、默认零真实调用 | — |
| R1 | 健康读面 | 待阶段一验收 | 读前读后状态相同 | — |
| R2 | 并发恢复 | 待 R1 | 同键单次试探与迟到成功 | — |
| R3 | 轨迹和兼容 | 待 R2 | 预览与历史分离、鉴权矩阵 | — |

## 2026-12-21 Mac → vince-pc 交接

用户指定 vince-pc 主写后续五包。基点为 #188 合入提交 `89a1551`。完整规格见 #186 和本目录，任务、需求和验收按编号对应。接手端核对远端 SHA 后，在实现 PR 登记 owner 和接手回执。

| 工作包 | [任务](tasks.md) / [验收](acceptance.md) | 进入下一步的条件 |
| --- | --- | --- |
| U2 | 03 遗留、04–07 | 切换前核实管理器归属、双制品配置语义兼容、跨存储迁移和回退证据。证据缺失时阻止切换。D1 确认绑定精确目标，D2 验证回退 |
| U3 | 08–09 | 断线可续查，D3 默认仅本地模拟。双端升级验收通过后进入阶段二 |
| R1 | 10–11 | 只读快照和预览无副作用，D4 仅真实请求可触发半开试探 |
| R2 | 12–14 | 验证并发单次试探、代次保护、预算与流式提交边界 |
| R3 | 15–17 | 核验历史轨迹、协议鉴权及兼容性。T-17 脱敏贯穿全部工作包 |

Mac 的 T-04 初稿已推至 `codex/upgrade-executor`，提交 `2414f6f6473f0e6d40d841bbe60d5ab00ae3725c`。仅计划绑定辅助函数和单测，缺模块时 RED，随后 node --test 通过 2/2。持久化、互斥和执行链待实现。接手时先复核 AC-03，按协作协议更新基线并开实现 PR。

## 2026-12-21 vince-pc 接手回执

基点 #188 合入提交 `89a1551` 复核一致，交接台账与远端 SHA 无漂移。0.1.50 发布收尾回执：tag `v0.1.50`@`89a1551`、Release 原件 digest 一致（730cc726…f4a0f）、publish.yml run `50817556500` success、RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗旁路，registry API 面散列一致）、vince-pc 生产随升 0.1.50 全验（healthz/console 200、marker 0.1.50）。用户**整体发布预授权**：五阶段全部规划版本（U2/U3、R1–R3 及阶段三至五 C/W/S 各包，0.1.x patch 按合入序分配）——每包完成即走 PR→全门禁→bump→发布→生产随升整链，不再逐版请示。主写转移登记：U2（AC-03 复核完成，T-04 起自 `codex/upgrade-executor` 2414f6f 接手）自本回执起主写=vince-pc，发布主责与三验同步转移；阶段三至五规格（T-18–26、D5–D7）接手待审，随各包开工复核。

## 2026-12-22 U2（0.1.51）实现回执（vince-pc）

T-03 遗留复核（AC-03 五例注入已实现 precheck 单写口）+ T-04/05/06/07 全片落地：

- 模块：upgrade-plan.cjs（计划绑定，Mac 初稿）→ upgrade-jobs.cjs（任务持久化+前缀/根目录双锁+幂等键+意图落盘，零凭据明文）→ upgrade-executor.cjs（状态机全序迁移/committed 不可逆/续办只读/precheck）→ upgrade-drive.cjs（监督内核：断点续办零重放+失败四态分派+fatal 冒泡）→ upgrade-handlers.cjs（维护标志/整代备份含 WAL 边文件/受控 npm 写口/marker 核验/离线材料摘要试跑）→ upgrade-supervise.cjs（systemd unit 生成/独立状态目录/只读救援命令）
- 测试：bin 全套 **58/58**（integration 6 例：AC-07 三注入全走真实 handler 链、AC-05 fatal 续办零重放、AC-03 五例+零副作用、双锁贯穿）
- 待办：AC-05 真机 systemd 实跑（Linger 预检在案）随阶段放行双端演练执行；后续 handler 真实 npm/systemtcl 注入接线已预留单写口

### 0.1.51 发布回执（vince-pc，2026-12-22）

实现 PR #190（合入 `9b31dab`）→ 发版 PR #193（合入 `b851dd4`，四位版本位+双 CHANGELOG+排期行）。tag `v0.1.51`@`b851dd4`；GitHub Release 公开（isDraft=false，原件 sha256 `15b24868…9743d1` 与本地构建一致）；publish.yml run `51006148815` success；RELEASE-PROBE 四态 PASS（②=CDN 直链传播窗，D6 旁路经 registry API 面 npm pack 散列核验一致；④ start-then-check marker=0.1.51 净停 ok）。vince-pc 生产随升 0.1.50→0.1.51（官方 registry；stop→install→start）全验：healthz ok、console 200、marker 0.1.51、installed=running=latest、restart_required=false。AC-05 真机 systemd 实跑保持随阶段放行双端演练执行（本版不含）。

## 评审与基线

- Mac fabric-main 已审 b16e4a6，总体同意进入实施，指出监督状态目录隔离和 Linux 脱离发起端两项放行前置。修订内容已落阶段一方案，待复核。

- PR #186 的独立交叉审查覆盖升级提交点、启动写屏障、冻结快照兼容证据、可重入回退和双端事务门禁。修订已落文档，等待两端指定评审复核。
- Mac 基线 launcher 测试 27/28 通过。现有 tray 测试在 macOS 返回助手缺席提示，而用例期待 Linux 无头静默。记录为先于 U1 的平台差异。

- Linux altasfabric-review 对 1f658bc 给出放行意见，确认 D1–D4 和依赖链。确认绑定、官方 registry、回退包保留和兼容证据已补入规格。
- Linux 平台预检确认用户 manager 正常且 Linger=yes。临时 unit 在发起 SSH 退出后写入终态，随后自动回收。该证据覆盖监督生命周期预检，完整 AC-05 随 U2 实现验证。
- 启动器测试平台差异修复见 PR #187，Mac 和 Linux 各 28/28 通过。

## 交接记录要求

每次更新记录日期、主写与验收端、基点和提交、PR、RED 与 GREEN 证据、测试退出码、阻塞项、下一动作。阶段放行记录双端原件校验、功能结果、发布回执和回退路径。平台跳过项单列。

实施前评审关注 Linux 启动归属与独立监督方式、兼容版本对的证明材料、账户和端点隔离范围、历史摘要容量。跨端移交遵循[协作协议](../../dual-machine-collaboration.md)。

## 阶段三至五 · 规格交接

基点 89a1551，文档 PR #189。用户指定 vince-pc 后续开发。先评审 [D5–D7 和任务矩阵](phase-3-5-tasks.md)，实施时逐包补齐主写、PR、RED/GREEN 及双端证据。

| 阶段 | 任务 | 当前状态 | 下一步 |
| --- | --- | --- | --- |
| [三](phase-3.md) | T-18–20 | 规格待审 | 核对 R3 尝试级用量与 D5 |
| [四](phase-4.md) | T-21–23 | 规格待审 | 确认 D6 和六工作台交互基线 |
| [五](phase-5.md) | T-24–26 | 规格待审 | 确认 D7 和两端字段可移植性 |

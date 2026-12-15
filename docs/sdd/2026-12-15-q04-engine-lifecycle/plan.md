# 0.1.36 块计划 — Q04 引擎状态及 start/restart 契约

> SDD 计划（spec=roadmap-review.md 80f28cf 裁决版 Q04 行+风险表「引擎操作失败后
> 三方不同状态」行；基点 main 25d6f1c）。主写 vince-pc（生命周期+Linux 实机路径）；
> Mac 验本地引擎、CLI、控制面与原生托盘。
> 状态：**获准（2026-12-15，Mac fabric-reviewer PR #147 回执）**｜范围=本计划全部
> 纳入项｜裁决=三裁决点全按推荐（restart 服务端原子/spec_match unknown 缺省防假报/
> 托盘维持网关级三态+R-O 用户反馈重开）｜收编=①T1 RED 首钉 restart×sleeping 继承
> ②T3 钉 unknown 恒存时旗标保留（unknown≠match 防假清）③T6 旁路 PASS 记「直链/
> 旁路」形态字样（三例序列防台账漂移）｜Review Focus=restart 长窗撞 5s 轮询 409→
> UI 呈「重启中」非错误横幅（T3 钉）｜T7 Mac 承接｜必验=Linux 全量+Mac darwin 同件
> +本地引擎/托盘交互｜回退=新增动作/只读字段单 PR revert｜负责端=vince-pc。

## 迁前审视（migration-review.md 规则；裁决先于实施）

**基线与范围**：AF=main `25d6f1c`（0.1.35 已发布闭环）。本次边界（一句用户操作）：
用户在控制台改引擎声明→保存（运行中引擎出现「需重启」提示）→点重启→**新配置实际
接管后**提示才消失；重启中途任何失败（停止成功启动失败/超时/异常退出）提示保留且
状态三方（控制台/CLI/托盘）可对账。输入：/admin/engines 写+动作 POST、/api/engines
读；输出：引擎运行态+账本+异常事件。状态写入者：engines-state.json（StateStore 唯一
写者 mgr）+控制台 localStorage（本块收敛其清除条件）。必须保留的失败行为：409
concurrent_switch/invalid_gpu_transition、foreign 拒停拒启、秒退快失败带日志尾、
switch 回滚拉起旧引擎、packs removing 窗 503、声明漂移事件（不自动重启）。

| 清单 ID | 代码/可复现证据 | 本次处置 | 理由/影响 | 验收/重审 |
|---|---|---|---|---|
| A08 · P0 网关接管 | 生命周期内核 60 测试锚（block5/6 30+manager 18+lifecycle 12）：互斥锁/回滚/秒退/就绪门/漂移全在位 | **保留现状+出证补强** | 不动调度内核与设备锁语义；本块失败路径矩阵逐格出证+缺口补例 | T5 矩阵 |
| F03/plan.md:29 · 待重启标志误清 | LocalWorkbench.tsx:222-230（act() start/stop 后**无条件删**）+:251-256（restart() start 后不查 verdict 即删）——停止成功启动 500 时提示消失=用户误判新配置已接管；标志仅存 localStorage 跨端不同步 | **纳入（块核心）** | 清除条件改「动作 verdict.ok ∧ 服务端接管证据」；服务端 view 增接管证据派生字段（D2） | T2/T3 TDD |
| restart 契约缺位 | server.py:3753 `_ENGINE_ACTIONS=("start","stop","sleep","wake","adopt")` 无 restart——「重启」=控制台组合 stop+start（非原子，中途态可见，失败窗口大） | **纳入（裁决点交评审）** | 推荐服务端原子 restart 动作（D1：stop 幂等→start 既有回滚语义，单一 verdict）；备选=维持控制台组合+verdict 门 | T1/T2 |
| 三方状态不同源 | CLI cmdStatus 仅网关级（/api/status，无引擎字段）；托盘轮询 /api/status+/admin/pools/status 不调 /api/engines；引擎级 ownership/health 仅控制台可见 | **纳入（CLI 面；托盘面裁决点交 Mac）** | CLI status 增引擎摘要投影（D3）；托盘维持网关级三态（D4 备选：引擎错误纳入 degraded 映射——Mac 域裁决） | T4 |
| 失败路径六态（roadmap 验收句） | 停止失败/启动失败/超时/回滚/异常退出/正常就绪——60 例已覆盖大半（T1-T9 族）；e2e 20-engines.sh 步 11-17 | **出证矩阵补例（D5）** | 逐态标既有锚/缺口/不适用；缺口 TDD（预计少量：restart 中途态+CLI 面断言） | T5 |
| known-limitations #5 托盘凭据面 | :45-51 保留（设计内接受；roadmap「持续关注」行指名重审块=Q06/Q11） | **保留** | 不在本块窗口；重审窗口=Q06/Q11（指名收编 roadmap 持续关注行） | Q06/Q11 |
| known-limitations #6 轮询 deadline 上界 | :53-59 保留（≈2×timeout 有界；重审块=Q11 读面换可取消传输） | **保留** | 不在本块窗口 | Q11 |
| A07 · 持久配置/状态写入者 | StateStore（engines.py:248）仍为 engines-state.json 唯一写者——本块 spec 指纹随 StateStore 既有写点落（D2①），无新写路径 | **不适用** | 唯一读写者不变，无新配置域 | — |
| 探针随行件（Mac T7 建议+Q13 backlog） | release-probe CDN 404 超窗无旁路（0.1.35 实证 45min+/87 试）；④判据 fresh-root marker 恒红 | **纳入随行件** | probe 增 npm-pack 旁路 fallback（超窗自动核验）+④改 start-then-check（D6）；SOP 注记 | T6 |
| PoolsPage.tsx 保留 | Q03 裁决（P2 岛页面壳） | **不适用** | 已裁决 | — |

**停止条件核查**：不改转发核心冻结路径；不触生产数据/冻结路径；测试可隔离（桩引擎
既有形制 _stub_engine.py）；回退=动作枚举新增字段对旧客户端不可见（无破坏）；编辑
基底明确（engines.py/server.py 引擎分支/LocalWorkbench/CLI）。无阻塞。

## D 决策（草案——评审定稿）

- **D1（restart 契约落点）**：服务端原子动作——`_ENGINE_ACTIONS` 增 `"restart"`：
  **语义=mgr 内 stop→start 组合**（评审必修②——docker/foreign/sleeping/回滚语义全
  靠既有路径继承，不另写平行动作）：stop 幂等（already_stopped 继续）→start（就绪门/
  秒退快失败/回滚全继承）；单一 verdict 返回；start 失败=既有 StartFailed 契约（含
  日志尾）；互斥锁全程持有（与 switch 同门）。备选：控制台组合 stop+start+verdict 门
  （不留服务端契约，CLI/托盘无法复用）。
- **D2（接管证据）**：`mgr.view` 增派生字段 `spec_match: "match"|"drift"|"unknown"`——
  **指纹写点三处**（fresh-context 评审必修①）：①start 进程形态（engines.py:568 区域
  就绪后入账时）②docker 形态（_start_docker :690 入账）③adopt 收编（:892,:934 两口）
  ——StateStore entry 增 `spec_fp`（启动/收编当时声明摘要指纹）；view 派生=entry 有
  `spec_fp` 且 ≠ 当前声明指纹 → `"drift"`（需重启）；无 `spec_fp`（升级前存量运行
  引擎）→ **`"unknown"`（不假报 drift——升级后存量/adopted/docker 引擎不全量假
  「需重启」）**；相等 → `"match"`。控制台标志清除条件=「start/restart verdict.ok ∧
  轮询到 spec_match=="match"」；**localStorage 陈旧旗标降级为提示性**（UI 触发器），
  服务端 spec_match 为自愈真值（清不清存档不产生假态）。drift 事件（server.py:3721）
  同源判定函数复用。
- **D3（CLI 面对齐）**：`cmdStatus` 增 `engines` 摘要数组（id/ownership/health/
  spec_match——/api/engines 投影子集）；`state` 语义不变（网关级）。**鉴权事实
  （评审必修③）**：CLI fetchOk 无鉴权头（atlasfabric.cjs:63-70），/api/engines 为
  do_GET 开放读面（server.py:1356）——本投影**无新增门禁**（读面已开放，不含凭据）。
- **D4（托盘面）**：维持网关级三态映射（引擎级状态不进托盘菜单——信息密度与凭据面
  不扩散）；备选：`engine health failing` 事件纳入 degraded 映射（交 Mac 裁决）。
- **D5（失败路径矩阵法）**：六态（停止失败/启动失败/超时/回滚/异常退出/正常就绪）×
  （进程/就绪/资源归属/重试入口）逐格标「已有锚（file:test）/缺口（补例）/不适用」，
  缺口 TDD；不重写既有 59 例（评审勘误：manager 17 例，四文件合计 59）。
  **增格：restart×IdleReaper**——restart 持锁期 reaper stop 自取锁 409（engines.py:
  1141 自取锁语义），下轮 reaper 重试自然收敛（出证）；restart×adopt/docker/sleeping
  组合态入格（sleep 引擎 restart 经 stop 清 sleeping :775-806 自然继承——出证）。
- **D6（探针随行件）**：release-probe.sh 制品态超窗→自动 npm-pack 旁路核验（散列
  仍比对门槛值，旁路成功=制品态过）；④装机判据改 start-then-check（起服后 marker
  比对，fresh-root null 语义如实呈现）；SOP 注记升级（runbook/upgrade.md）。

## 任务分解

| # | 任务 | 测试先行 | 交付 |
| --- | --- | --- | --- |
| T1 | restart+spec_match 契约出证（RED） | restart 中途失败态/spec_match 漂移翻转/CLI 面断言全红 | 契约测试（先红） |
| T2 | 服务端 restart 动作+spec_match 字段（GREEN） | D1/D2 实现（_ENGINE_ACTIONS 扩+StateStore spec 指纹+view 派生） | 网关实现（转绿） |
| T3 | console 标志清除条件收敛 | verdict.ok∧spec_match 双门（RED→GREEN）；F03 场景回归钉 | 控制台实现 |
| T4 | CLI status 引擎摘要 | D3（RED→GREEN） | CLI 面 |
| T5 | 失败路径矩阵补例 | D5 逐缺口 TDD | 矩阵出证表 |
| T6 | 探针随行件 | D6（旁路 RED→GREEN+④判据修） | probe+runbook 注记 |
| T7 | Mac 评审面 | 本地引擎/CLI/控制面/原生托盘+D4 裁决 | 评审回执 |
| T8 | bump 0.1.36+双 CHANGELOG | — | 发布件 |

## 必验平台与隔离方式

- Linux（vince-pc）全量单测+e2e（20-engines/c0-tray 既有+新增）；Mac darwin 同件
  验收+本地引擎/托盘交互（T7）；桩引擎仿真（不依赖真模型/GPU——真容器/GPU 单列
  如实标注）。
- 回退：restart 为新增动作（旧客户端零感知）；spec_match 为新增只读字段（unknown
  缺省不改变既有消费）；单 PR revert。
- 协同承诺：SDD ledger（progress.md）随本实现分支入仓（CLAUDE.md 双机协同 v2）。

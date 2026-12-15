# SDD ledger — plan: docs/sdd/2026-12-15-q04-engine-lifecycle/plan.md

基点 main 25d6f1c｜分支 feat/q04-engine-lifecycle｜主写 vince-pc｜draft PR #147。

## 评审与裁决

- 2026-12-15 fresh-context subagent 交叉：需修订后通过——五必修（spec 指纹写点三处+
  unknown 缺省防升级假报/restart=mgr 内 stop→start 组合+reaper-409 格/CLI 鉴权事实
  写明/localStorage 降级提示性/审视表 A07 不适用+#5/#6 指名 Q06/Q11+ledger 入仓承诺）
  全数修订入稿。
- 2026-12-15 Mac fabric-reviewer（#147 回执）：**批准实施**——三裁决点全按推荐；
  三收编（①T1 首钉 restart×sleeping 继承 ②T3 钉 unknown 恒存旗标保留 ③T6 旁路
  PASS 记「直链/旁路」形态字样）；Review Focus=restart 长窗撞 409 UI 呈「重启中」
  非错误横幅；T7 Mac 承接。

## 任务账

| # | 任务 | 结果 |
| --- | --- | --- |
| T1 | restart+spec_match 契约出证（RED） | **完成**：7 红（restart×sleeping 醒转/running/stopped/start 失败继承/spec_match match·drift·adopted）全因 404+缺字段正确红。 |
| T2 | 服务端 restart+spec_match（GREEN） | **完成**：EngineManager.restart（stop 幂等→start，RLock 重入，语义全继承；verdict status=restarted+previous）；_ENGINE_ACTIONS 增 restart；_spec_fp 写点三处（进程/docker/adopt）；view.spec_match 三值（unknown 缺省防假报——手术钉升级前存量形态）。契约 7/7；全量 1611 passed 零回归。 |
| T3 | console 旗标收敛 | **完成**：act(start) 双门（verdict.ok ∧ spec_match==match）+restart() 单动作分流（conflict→「重启中」Review Focus/failed→警示保留）；clearFlagIfTakenOver 显式读 runtime（localStorage 降级提示性）。RED 6→GREEN；console 740 passed。 |
| T4 | CLI status 引擎摘要 | **完成**：cmdStatus 增 engines 投影（id/ownership/health/spec_match，best-effort null）；status.test.cjs 2 例。现场教训：桩同进程时 spawnSync 阻塞事件循环→桩无法应答（backlog 挂死假 stopped）——runCli 改异步 spawn。bin 21 passed。 |
| T5 | 失败路径矩阵补例 | **完成**：restart×IdleReaper（跨线程持锁 409 被吞+锁放收敛——RLock 同线程重入故须跨线程模拟）+restart×并发动作 409（die 引擎拉长窗）；其余格既有锚盘点见下表。契约 16/16+生命周期族 77 passed。 |
| T6 | 探针随行件 | 待做。 |
| T7 | Mac 评审面 | Mac 承接（本地引擎/CLI/控制面/原生托盘）。 |
| T8 | bump 0.1.36+双 CHANGELOG | 待 T6/T7。 |

## 失败路径矩阵（D5 终表）

| 态 | 进程 | 就绪 | 资源归属 | 重试入口 | 锚 |
|---|---|---|---|---|---|
| 停止失败 | ✅ foreign 拒停（engine_manager:refuses_foreign） | 不适用 | ✅ docker_stop_failed 502 | ✅ 幂等 already_stopped | block5/6+manager |
| 启动失败 | ✅ 秒退快失败带日志尾（block6 T8） | ✅ 就绪门失败回滚杀进程组 | ✅ 端口抢注回滚（manager:rechecks_port） | ✅ restart 继承（T2 契约） | 同上+T2 |
| 超时 | ✅ ready_timeout 60s（manager:not_ready_timeout 回滚杀） | ✅ 探针预算钳剩余窗（block6 T9） | 不适用 | ✅ 重试入口同 | 同上 |
| 回滚 | ✅ switch 失败回拉旧引擎（block5 T1+manager:oserror_rolls_back） | ✅ unhealthy 回滚（block6 T7） | ✅ 账本无残留（manager:no_ledger_residue） | ✅ reconcile 收敛 | 同上 |
| 异常退出 | ✅ classify owned→stopped 漂移 | ✅ 503 engine_unavailable（lifecycle:inference_stopped） | ✅ stale ledger reconcile（manager） | ✅ start 重入 | 同上 |
| 正常就绪 | ✅ healthy 门（block5 T2 agree） | ✅ 单一预算门 _ROUTE_READY_BUDGET_S | ✅ lock 重入 exit 4/异 root exit 3（20-engines 步 1-10） | ✅ restart 单动作 | 同上+T4 |
| 增格 reaper-409 | ✅ 持锁窗 409 被吞+锁放收敛（T5） | — | — | ✅ 下轮重试 | T5 |
| 增格 restart×sleeping | ✅ 醒转继承（T1 收编①） | — | — | — | T1 |

## 裁定记录（Ruling）

- T2 Ruling: adopt 写 spec_fp=接管基线（adopt 时点声明）→ match 而非 unknown——
  unknown 仅「无指纹存量」形态（升级前 entry/adopted 前代）；契约测试以手术摘除
  spec_fp 钉升级兼容语义。
- T4 Ruling: CLI 引擎摘要 best-effort（/api/engines 读失败 engines=null）——status
  网关级语义（state=running）不因引擎读失败降级；三方对齐=同源投影而非强一致。
- T5 Ruling: reaper-409 出证须跨线程持锁（RLock 同线程重入——同线程 with mgr.lock
  内调 reap 会重入成功假绿）；并发动作 409 例用 die 引擎拉长 restart 窗确定性化。

## T6 完成补账（2026-12-15）

- release-probe.sh D6 改造实测：对真实 registry 0.1.35 全链 PASS——①在册 ②CDN
  404（10 试）→npm-pack 旁路自动核验 ③散列一致 ④start-then-check（起服就绪+
  marker=0.1.35+净停 ok）；PASS 报文记「②形态=旁路」（收编③台账口径）。
- 直链正路（FORM=直链）与旁路同码径共享 ③④——0.1.36 发布时自然演练。
- D3 全角邻接扫描净+bash -n OK。
- SOP 注记落 #144（docs/runbooks/upgrade.md §4——该 PR 原载升级 SOP）。

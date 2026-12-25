# S3 实施方案 v1 · 应用与恢复（FR-26 / AC-26 / AC-26a / T-26）

[phase-5.md §S3](phase-5.md) · [S2 方案](s2-diff-preview-design.md)（已收束，0.1.65——preview 标识消费面已预留：内存表存完整变更集+四域基线，apply 仅凭 preview_id 取用、禁信前端回传）· D7 裁决权威行不变（主向 Mac→Linux；合成双向注入保留）。

S3 = 把 S2 预览的 `skipped`/`changeset` **真正写入**目标实例（只动 profiles 域），并提供**导入恢复**（回滚到应用前 profiles 内容）。全链在既有配置写锁与 CAS 纪律内；断线后状态可判定、禁止自动重放。

## 迁前审视（按 migration-review.md；家族审视承 S1/S2，S2 修复轮+放行票顺带项一并收口）

- **A 清单**：A01–A12 关闭不重开；A07 只引用边界继续成立——apply 只写 profiles 域声明面，不触碰模型库文件/keys/secrets（**导入流程禁止创建或覆盖秘密值**——phase-5 §恢复）。
- **纳入**：两个新端点登载 af-native-api-contract（`POST /admin/config/import/apply`、`GET /admin/config/import/status`；路由字面落 `server.py` do_POST/do_GET 体内——S2-P4 同款硬约束）；导入任务状态文件（持久化准备记录，S3-3）。
- **复用**（不新造）：S2 `ImportPreviewStore`（标识取用+消费语义扩展）；`config_snapshots.capture/restore_snapshot/snapshot_last_good`（快照读取与校验）；三域 CAS 提交（`PUT /admin/config` 同款 expected 纪律）；`_validate_profiles`+命名空间互斥（apply 锁内重验）；W3 `useSaveGuard`（S2 残留键 `import-preview` 此处正式启用——apply 取锁防双击）+`dirtyForm`。
- **保留**：S2 导出卡/导入向导原形态；`skipped_identical` 文案修正（S2 放行票顺带项③：「无差异（目标已存在且无差异）」）。
- **延期**：跨机自动传输（D7 手动文件交换恒定）；secrets/凭据迁移（永不在导入链）。
- **不适用**：整代覆盖/回拨 revision（phase-5 §S3-4 显式禁止）。

## 设计（七钉）

### P1 端点定形：POST /admin/config/import/apply + GET /admin/config/import/status

- **apply** 请求体：`{"preview_id": "<S2 标识>", "request_id": "<客户端幂等键，UUID 形>"}`。鉴权 `_guard_local`+admin（同 preview）；`useSaveGuard("import-apply")` 锁防双击（**apply 是真写**——与 preview 的 seq 闸区分，S2 澄清②的锁键在此启用）。
- **锁内重验序**（全部在 `_ADMIN_WRITE_LOCK` 内，S3-1）：①`store.peek(preview_id)`→None=预览过期/重启失效→409 `preview_expired`；②四元组核对：instance+config_version+digests 与当前实读一致→漂移 409 `baseline_changed`（**重做预览**语义，UI 引导回 S2）；③重建 target_map 核对摘要（store 内 target_profiles 与 changeset 一致性）→不符 409 `intent_mismatch`；④`_validate_profiles`+`case_collisions`+`_fabric_namespace_conflicts` 终验；⑤**幂等回执**：`request_id` 已有回执→直接返回原回执（不重复执行——S3-1「相同键相同意图优先查已有回执」）；同 preview_id 已消费且 request_id 不同→409 `preview_consumed`（重做预览）。
- **写路径**（仍在锁内）：⑥维护/备份门禁：升级维护期或 `snapshot_last_good`=None 且无既有 profiles→503 `maintenance`/`backup_unavailable`（S3-3：基线可能 None——首次空配置仅当显式记录缺失状态并通过还原测试后开放，本期**空 root 拒 apply**→503，AC-26a「快照 None」例覆盖）；⑦快照捕获：同锁内 `config_snapshots` 捕获三域完整内容+版本+摘要=**本次恢复点**（恢复窗口至回执落盘结束）；捕获失败→503 `snapshot_failed` 零写；⑧**CAS 只写 profiles**：expected=基线 profiles revision，写 target_profiles 的 profiles 域（bindings/keys/pools **零触碰**）；CAS 冲突→409 `revision_conflict` 零写；⑨写后读回：profiles 内容+revision+integrity 三域核对（bindings/keys/pools revision 与 digest 必须与基线一致→漂移 409 `post_write_drift`，fail-visible 不静默）；⑩任务记录落盘→响应。
- 响应体：`{"request_id", "result": "applied", "revisions": {profiles: <新>, bindings, keys, pools（未变）}, "applied_count", "skipped_identical_count", "recoverable_snapshot": <name>, "integrity": {...}}`。
- 错误码总表：400 `invalid_request`（体形/缺字段）；409 `preview_expired|baseline_changed|intent_mismatch|preview_consumed|revision_conflict|post_write_drift`；503 `maintenance|backup_unavailable|snapshot_failed`。**409 一律零写**（冲突无覆盖——AC-26）。
- **status**：`GET /admin/config/import/status?request_id=<...>`——仅本机授权（`_guard_local`）；读任务记录：`{request_id, state: "applied"|"pending_reconcile"|"failed_no_write"|"unknown", applied: bool, revisions: {...}, expected_digest, snapshot_name, created_at}`。**禁止暴露原文件内容**（记录不含 file_raw/changeset 全文——只含摘要与计数）。

### P2 任务记录（持久化准备记录，S3-3 断线判定核）

- 落点：`<root>/config/import-jobs/<request_id>.json`（产品可写根内，不落包目录——A07 纪律）。**两段式写**：CAS 写 profiles **前**写 `{"state": "pending", expected: {profiles_digest, revisions}, snapshot_name, ...}`（O_DSYNC 落盘）；**读回核验后**改写 `{"state": "applied"|"failed_no_write", result: {...}}`。进程中断时判定（S3-3）：读 profiles 现内容=旧内容旧代→`failed_no_write`（未写入）；=预期新内容新代→`applied`（已应用）；其他→`pending_reconcile`（待人工核对，**禁止自动重放**——UI 显式提示人工核对）。
- 审计口径（FR-26）：记录仅含时间、变更数量（applied/skipped 计数）、结果、本机版本标识与摘要——**不含文件内容**。

### P3 恢复（导入恢复语义，S3-4）

- **`POST /admin/config/import/restore`**（独立端点——不复用 `/admin/config/restore` 整代语义，显式区分导入恢复）：请求体 `{"request_id": "<apply 的幂等键>"}`（或 `{"snapshot_name": <apply 回执 recoverable_snapshot>}`）。
- 序：锁内→读任务记录（无记录 404）→`state=applied` 才可恢复（pending_reconcile 禁止自动恢复，400 `not_reconciled`）→恢复前比较**当前 profiles 代 vs 应用后代**：存在后续编辑（当前 revision > 应用后 revision，或 digest 与应用后不符）→409 `edited_since_apply` 展示冲突（AC-26「恢复前再次编辑」）；→只对 **profiles 域**以**新 revision**提交旧内容（复用快照读取与校验；`restore_snapshot` 的逐域覆盖/旧 revision 语义**不复用**——自行实现单域恢复，禁止回拨 revision/整代覆盖）；→恢复后核对：三域版本+摘要（bindings/keys/pools 必须全程未动）、integrity；漂移 409。响应：`{"result": "restored", "revisions": {profiles: <更新后新代>, ...}}`（AC-26a：应用 7→8，恢复后**内容=7 且版本=9**——旧客户端持 7/8 均冲突）。
- 恢复操作同样写任务记录（state=restored）+幂等（同 request_id 恢复重复调用=幂等返回原回执；重复操作无额外变化——AC-26）。

### P4 前端：向导提交激活+断线恢复 UI

- S2 向导提交按钮接 apply（`useSaveGuard("import-apply")` 取锁+withWriteTimeout；J6 勾认保持前置）：成功→`role=status` 回执（applied_count/skipped 计数+revisions+「可恢复基线快照名」）；409→按码分文案（`baseline_changed`/`preview_expired`/`preview_consumed`→引导「重新预览」按钮；`revision_conflict`→提示并发编辑并保留预览可重试）；503→维护/备份文案。
- **断线恢复**：向导挂载时查最近任务（status 端点 by request_id——localStorage 存最近 request_id，per-viewer 便利）；`pending_reconcile`→显式警示横幅「上次应用状态不明——请人工核对后重试或恢复」，**不自动重放**（FR-26 红线）；`applied`→显示上次回执摘要+「恢复到应用前」按钮（接 P3 restore）。
- skipped_identical 文案修正（S2 顺带项③）：differs=false 且 skipped 非空→「无差异（目标已存在且无差异）——无可提交变更」。
- dirtyForm/离开守卫沿用 S2 注册；apply 成功后清 dirty（草稿已落盘）。

### P5 契约与测试归属

- 契约：af-native-api-contract.md 登载 apply/status/restore 三端点+test_af_native_contract 双向（路由字面 server.py 体内）；api-spec/openapi.yaml 不动。
- 网关 pytest（TDD RED→GREEN，沿 S2 套件扩展 test_import_apply.py）：①锁内重验矩阵（过期/漂移/意图不符/已消费 409 各例+幂等回执复用）；②门禁（维护 503/快照 None 503/快照失败零写）；③事务（CAS 冲突零写/写后读回+漂移 fail-visible/两段式记录）；④断线判定三分支（注入中断=手工制造 pending 记录+内容态组合→status 三态各例）；⑤恢复（AC-26a 版本 7→8→9 序列/恢复前编辑 409/幂等恢复/其他域漂移 409/快照 None 拒）；⑥apply 后再预览无差异（AC-26a 首句）；⑦bindings/keys/pools 全程未动断言（每例磁盘字节+revision 双核）。
- console vitest：提交激活与锁/回执渲染/409 分文案引导重预览/断线横幅三态/恢复按钮链/skipped 文案修正。
- e2e（Playwright，AC-26 全链）：种子→预览→apply→读回+再预览无差异（AC-26a 首句）→恢复→内容回到应用前且版本 +1（7→8→9 序列以真实种子演绎）→恢复前编辑 409→并发写 409 零覆盖→413/503 文案链沿用注桩手法→**全程零写断言口径改为「除 preview/apply/restore 自身 POST 外非 GET=0」**。
- 双端验收：AC-26「两方向分别注入」按 D7 合成双向注入保留（代码无方向概念）；真实跨机验收主向 Mac→Linux，Linux 侧记录 SHA256+字节长+脱敏摘录（J1 同款）；记录两端平台/产品版本/前后 revision/恢复结果/退出码入台账。

### P6 D7 对齐与取证

- apply/restore 无方向概念（文件+目标态为唯一输入），本地合成双向注入照常；主向 Mac→Linux 生产验收留脱敏摘录。
- 快照不含 secrets；导入链禁止创建/覆盖秘密值（keys 域零触碰断言即门禁）。

### P7 进入实现的最小记录（P6-③）

设计状态=方案 v1 待两链送审｜裁决日期与范围=D7 2026-12-25+本方案全域｜保留项=A07 只引用边界/合成双向注入/空 root 拒 apply（snapshot_last_good=None→503，首次空配置开放前须显式记录缺失状态+还原测试）｜必验平台与隔离方式=vince-pc Linux（chrome e2e 隔离 root+vitest 隔离 jsdom+网关 pytest 隔离临时 root）+Mac darwin 终审｜回退动作=apply/restore 路由不挂载+任务记录目录残留无害（前端入口隐藏）；恢复链独立于旧 /admin/config/restore 零耦合｜负责端=vince-pc Atlasfabric-F4（core+console 并集→general 全局线认领）。

## AC-26 / AC-26a 归属表

| AC 条 | 归属 | 取证 |
| --- | --- | --- |
| 预览后并发写（冲突无覆盖） | pytest+e2e | CAS 409 零写+磁盘字节双核 |
| 快照失败（无半代） | pytest | 503+零写断言 |
| 写入中断（断线判定三分支） | pytest | 任务记录+status 三态 |
| 成功后丢响应（幂等回执） | pytest | 同 request_id 复用回执零重复执行 |
| 恢复前再次编辑 | pytest+e2e | 409 edited_since_apply 冲突展示 |
| 重复操作无额外变化 | e2e | 幂等恢复+revision 单调 |
| AC-26a 7→8→9 序列 | pytest+e2e | 固定初代演绎，恢复后内容=7 版本=9 |
| AC-26a apply 后再预览无差异 | e2e | skipped_identical 全量+differs=false |

## 交付与回退

- 交付：gateway（server.py 路由字面+config_handlers apply/restore 核+任务记录两段式+ImportPreviewStore 消费语义扩展）+ console（提交激活+断线 UI+skipped 文案）+ 契约登载 + 三层测试。版本位=0.1.66 发版位。
- 回退：apply/restore 路由不挂载即整体回退（S2 预览链不受影响）；任务记录目录残留无害；恢复链独立于旧 /admin/config/restore（零耦合——旧端点行为一字不动）。

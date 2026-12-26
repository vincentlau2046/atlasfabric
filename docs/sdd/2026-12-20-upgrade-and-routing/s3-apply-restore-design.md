# S3 实施方案 v1.1 · 应用与恢复（FR-26 / AC-26 / AC-26a / T-26）

[phase-5.md §S3](phase-5.md) · [S2 方案](s2-diff-preview-design.md)（已收束，0.1.65——preview 标识消费面已预留）· D7 裁决权威行不变（主向 Mac→Linux；合成双向注入保留）。

> **v1.1 修订**（吸收两链方案票，纯文档修订）：Mac J8-J10——空 root 拒 apply 验收前提落取证段/apply 回执明示禁用态待配置/失败重试换新 request_id。整体层 M1-M7——M1 幂等回执提为锁内第一步（按 request_id 查任务记录；preview_consumed 判据=store 消费标记扩展）；M2 锁内直调不持锁的 `config.write_profiles`（`_handle_put_config` 内部自取 `_ADMIN_WRITE_LOCK`+snapshot_hook，锁内调它同线程死锁——threading.Lock 非重入），写后核对只含 bindings/keys 且 drift 不标零写不落 failed_no_write；M3 `config_snapshots.capture` 不存在——`snapshot_last_good` 即创建滚动快照（KEEP=5 物理淘汰，回执靠名恢复会扑空），改为锁内一次调用+三域齐全显式校验（返 None 一律 503 零写）+恢复点另持久化 0600 应用前 profiles 单域文件；M4 恢复序四修（restored 幂等短路第一分支/bindings-keys 先比 409 零写/权限维护检查补/删 snapshot_name 备选入参）；M5 任务记录用 `config._atomic_write(mode=0o600)`/断线三分支只比 profiles digest+revision（不用四域 config_version）/request_id 正则 fullmatch 拒穿越/status 补 restored 枚举+无记录 200 unknown+no-store；M6 AC-26a 五项具名进矩阵+apply 后再预览须带同一 rename 映射 selections（skipped_identical 仅 rename 产生且 rename 不删原 pid）；M7 维护判据锚点（upgrade-jobs 非 terminal 任务）/`useSaveGuard()` 无参+`guard.acquire("import-apply")`+`guard.verifyWrite`/契约 gate 列 `_guard_local`。

## 迁前审视（按 migration-review.md；家族审视承 S1/S2，S2 修复轮+放行票顺带项一并收口）

- **A 清单**：A01–A12 关闭不重开；A07 只引用边界继续成立——apply 只写 profiles 域声明面，不触碰模型库文件/keys/secrets（**导入流程禁止创建或覆盖秘密值**——phase-5 §恢复）。
- **纳入**：三个新端点登载 af-native-api-contract（`POST /admin/config/import/apply`、`GET /admin/config/import/status`、`POST /admin/config/import/restore`；路由字面落 `server.py` do_POST/do_GET 体内——S2-P4 同款硬约束；gate 列统一 `_guard_local`，do_GET 以 `urlsplit(self.path).path` 分派已核实支持 query）；导入任务状态文件（持久化准备记录，P2）。
- **复用**（不新造）：S2 `ImportPreviewStore`（标识取用+**消费标记扩展**——peek 后标 consumed，apply 成功或 409 消费类错误时置位；`preview_consumed` 判据来源）；`config_snapshots.snapshot_last_good`（创建滚动快照）+`list_snapshots`；`config.write_profiles`（**不持锁版本**，config.py:254——M2）；`config._atomic_write`（mkstemp+fsync+replace，M5①）；`_validate_profiles`+`case_collisions`+`_fabric_namespace_conflicts`（apply 锁内终验）；W3 `useSaveGuard()` 无参+`guard.acquire("import-apply")`+断线核验复用 `guard.verifyWrite`（M7②——与 S2 preview 的 seq 闸区分，apply 是真写取锁）+`dirtyForm`。
- **保留**：S2 导出卡/导入向导原形态；`skipped_identical` 文案修正（「无差异（目标已存在且无差异）」）。
- **延期**：跨机自动传输（D7 手动文件交换恒定）；secrets/凭据迁移（永不在导入链）。
- **不适用**：整代覆盖/回拨 revision（phase-5 §S3-4 显式禁止）；`config_snapshots.capture`（不存在，M3）。

## 设计（七钉）

### P1 端点定形：POST /admin/config/import/apply + GET /admin/config/import/status

- **apply** 请求体：`{"preview_id": "<S2 标识>", "request_id": "<客户端幂等键>"}`；`request_id` 落盘前严格正则 `fullmatch`（`^[A-Za-z0-9._-]{8,64}$`——拒 `/`、`..` 路径穿越，M5③，`_SNAP_NAME_RE` 先例+穿越 pytest）。鉴权 `_guard_local`；`useSaveGuard()`+`guard.acquire("import-apply")`+`withWriteTimeout`（M7②——双击恰一次写）。
- **锁内重验序**（全部在 `_ADMIN_WRITE_LOCK` 内；**M1：幂等第一步**）：
  1. **幂等回执（N1）**：任务记录存在且 `state∈{applied,restored}` 且持久化 `preview_id`+`intent_digest` 与请求一致→**直接返原回执零新写**（S3-1「相同键相同意图优先查已有回执」——成功后丢响应重试唯一通路）；记录存在且意图不同→409 `intent_mismatch_request`（与下述 store 自洽核对的 `intent_mismatch` 区分命名）；**同 request_id 非终态记录（pending/written_unverified/failed_no_write）→409 `request_in_flight`（换新 request_id 重试——J10）**。
  2. `store.peek(preview_id)`→None=预览过期/重启失效→409 `preview_expired`（重做预览）；消费标记已置→409 `preview_consumed`（重做预览）。**消费标记置位收紧（N1）：只在 CAS 已执行后（applied/post_write_drift）置位——写前 409/503（revision_conflict/maintenance/backup_unavailable 等）不置位，preview_id 保持可复用（P4「失败可复用」承诺）**。
  3. 四元组核对：instance+`config_version`+digests 与当前实读一致→漂移 409 `baseline_changed`（重做预览语义）；**实读域体现算 `config._content_digest`（不读 `.integrity.json` 缓存——N4①：`_cas_write` 只比数字 revision 不看内容，外部同 revision 改内容的唯一防线在此现算比对）**；重建 target_map 核对摘要（`intent_digest = config._content_digest({"preview_id":..., "changeset":...})`——N1 定义）→不符 409 `intent_mismatch`。
  4. `_validate_profiles`+`case_collisions`+`_fabric_namespace_conflicts` 终验→400 `invalid_config`。
  5. 门禁（M7①）：**维护判据=`<root>/upgrade-jobs/job-*.json` 存在非终态任务（terminal≠true）**（可代码定位锚点；pytest 注入=写假 job 文件）→503 `maintenance`；**快照捕获（M3）**：锁内调一次 `snapshot_last_good(root)` 并**显式校验**——返 None **一律 503 `backup_unavailable` 零写**（无「已有 profiles 放行」洞）+三域文件齐全+`metadata.json` 存在+其内 revisions 与实读吻合（检 AC-26a「少一域」）——任一不符 503 `backup_unavailable` 零写；**空 root 判据（N2）：`profiles.json` 未部署或（profiles 空 map 且 `profiles.revision==0`）→503 `backup_unavailable` 零写**（`snapshot_last_good` 对已初始化 config/ 目录会生成快照，三域齐全+metadata 吻合挡不住空 profiles rev0——显式拒，pytest 用例）。
  6. **恢复点固化（M3）**：应用前 profiles 单域内容+revision 持久化到任务记录旁 `<root>/config/import-jobs/<request_id>.before.json`（`config._atomic_write(mode=0o600)`——非导入文件、无密钥明文、A07 只引用边界），**恢复从该固定文件读，不押滚动快照存活**（KEEP=5 淘汰免疫）；回执内 `recoverable: true`（不再回 snapshot 名）。
  7. **CAS 只写 profiles（M2）**：锁内直调 `config.write_profiles(root, target_profiles, expected=<基线 revision>)`（该函数不持锁——绝不可调 `_handle_put_config`）；CAS 冲突→409 `revision_conflict` 零写。
  8. **写后读回（M2）**：profiles 内容 digest+revision 读回与预期核对；**bindings/keys revision+digest 与基线核对**（pools 不入写后 409 集——对齐 S3-4「确认 bindings 与 keys 未变」）；任一漂移→**不标 409 零写、不落 failed_no_write**（profiles 已落盘）——落 `written_unverified` 任务态+409 `post_write_drift` fail-visible（UI 引导人工核对，status 端点可查）。
  9. 任务记录终态落盘→响应。
- 响应体：`{"request_id", "result": "applied", "revisions": {profiles: <新>, bindings, keys, pools（未变）}, "applied_count", "skipped_identical_count", "recoverable": true, "integrity": {...}, "note": "导入条目均为禁用态（enabled=false），待本机配置 ingress/凭据/启用后再启用——本端点不自动启用"}`（J9）。
- 错误码：400 `invalid_request|invalid_config`；409 `intent_mismatch_request|request_in_flight|preview_expired|preview_consumed|baseline_changed|intent_mismatch|revision_conflict|post_write_drift`；503 `maintenance|backup_unavailable`。**409/503 中仅 `post_write_drift`（apply）与 `post_restore_drift`（restore——P3 步骤 8，漂移时记录 state 落 `written_unverified`）发生在落盘后**（其余一律零写——AC-26「冲突无覆盖」；N3①③：`written_unverified` 是任务 state 不是 error 码）。
- **status**：`GET /admin/config/import/status?request_id=<...>`——`_guard_local`+`no-store`（M5④）；记录不存在→200 `{"state": "unknown"}`（前端按引导处理——M5④定死）；盘上 `pending` 记录按**断线判定规则现算**（P2）；枚举 `applied|restored|failed_no_write|written_unverified|pending_reconcile|unknown`。**禁止暴露原文件内容**（记录只含摘要与计数）。

### P2 任务记录（持久化准备记录；断线判定核）

- 落点：`<root>/config/import-jobs/<request_id>.json`（产品可写根内；A07）。**两段式**（M5①）：CAS 写 profiles **前** `config._atomic_write(..., mode=0o600)` 写 `{"state": "pending", request_id, preview_id, intent_digest, before: {profiles_digest, profiles_revision}, expected: {profiles_digest, profiles_revision}, after: {profiles/bindings/keys 的 revision+digest——pending 先填预期值、终态落实测值（N1：P3 步骤 5/6 比对源）}, applied_count, skipped_count, created_at}`；写后读回核验完成后终态改写（`applied`/`written_unverified`/`failed_no_write`）。
- **断线判定（M5②——只比 profiles 域）**：读当前 profiles `content digest`+`revision` 对照记录：=before（旧内容旧代）→`failed_no_write`（未写入）；=expected（预期新内容新代）→`applied`；其他→`pending_reconcile`（待人工核对，**禁止自动重放**）。**不用含 pools/keys 的四域 config_version**（他人改池不得把未写入误判 pending_reconcile）。
- 审计口径（FR-26）：仅时间、变更数量、结果、本机版本标识与摘要——**不含文件内容**。

### P3 恢复（导入恢复语义，S3-4/5）

- **`POST /admin/config/import/restore`**（独立端点；**只收 `request_id`**——M4④删 snapshot_name 备选入参）。锁内序（M4①②）：
  1. `request_id` 正则 fullmatch→读任务记录（无→404）。
  2. **`state=="restored"` 幂等短路（第一分支）**→返原回执零写。
  3. `state!=applied`（含 pending_reconcile/written_unverified）→400 `not_reconciled`（禁自动恢复）。
  4. **维护/权限检查**（M4③：`_guard_local`+维护判据同 P1-5）→503。
  5. **bindings/keys 先比（M4②/S3-5）**：当前 revision+digest vs 记录 applied 后值→不符 409 `edited_since_apply` 零写（AC-26a「恢复前其他域更新」）。
  6. **profiles 后续编辑比对**：当前 profiles digest/revision vs 记录 applied 后值→有后续编辑→409 `edited_since_apply` 展示冲突（AC-26「恢复前再次编辑」）。
  7. **只对 profiles 以新 revision 提交旧内容**：从 `<request_id>.before.json`（0600 固定文件）读应用前内容，`config.write_profiles(root, before_content, expected=<当前 revision>)`——**禁回拨 revision、禁整代覆盖**（AC-26a：应用 7→8，恢复后**内容=7 且版本=9**，旧客户端持 7/8 均冲突）；CAS 冲突 409 零写。
  8. 恢复后核对：bindings/keys 未动+integrity（三域核对漂移→409 `post_restore_drift` fail-visible）；任务记录 `state=restored` 落盘。
- 响应：`{"request_id", "result": "restored", "revisions": {profiles: <新代>, bindings, keys, pools}}`；重复恢复=幂等短路（AC-26「重复操作无额外变化」）。

### P4 前端：向导提交激活+断线恢复 UI

- S2 向导提交按钮接 apply（`useSaveGuard()`+`guard.acquire("import-apply")`+`withWriteTimeout`；J6 勾认前置）：成功→`role=status` 回执（applied/skipped 计数+revisions+J9「导入条目均为禁用态，待本机配置」明示）；409 分文案（`baseline_changed|preview_expired|preview_consumed|intent_mismatch*`→「重新预览」按钮；`revision_conflict`→并发编辑提示+预览可重试；`post_write_drift`→人工核对警示——N3③）；503→维护/备份文案。
- **断线恢复**：挂载查最近任务（localStorage 存最近 request_id）；`pending_reconcile`→警示横幅「上次应用状态不明——请人工核对配置实况后，重新预览生成新任务」（**不提供恢复入口、不自动重放**——N3②：该态下 P3 恢复本就 400 禁止，文案须自洽）；`applied`→回执摘要+「恢复到应用前」按钮（接 restore）。
- **重试语义（J10）**：失败后重试**一律换新 request_id**（UI 生成新 UUID 键）；preview_id 仍有效可复用（免重选），过期回 S2 重预览。
- skipped_identical 文案修正保留；dirtyForm 守卫沿用；apply 成功清 dirty。

### P5 契约与测试归属

- 契约：af-native-api-contract.md 登载 apply/status/restore 三端点+test_af_native_contract 双向（路由字面 server.py 体内）；api-spec/openapi.yaml 不动。
- 网关 pytest（TDD RED→GREEN，新 test_import_apply.py）：①幂等回执（成功后丢响应重试=原回执零新写——M1 顺序实证；不同 request_id 同 preview→preview_consumed；同 request_id 不同意图→intent_mismatch_request）；②锁序（apply 全程单锁一次获取——并发 apply/PUT 交错无死锁 pytest）；③门禁（假 upgrade-job 文件→503 maintenance；snapshot_last_good None→503 零写；少一域→503 零写；metadata revisions 不符→503）；④事务（CAS 冲突零写/写后 bindings-keys 漂移→written_unverified+409 fail-visible/pools 改动不触发写后 409）；⑤断线三分支（手工 pending 记录+内容组合→status 三态；他人改池不误判）；⑥穿越（request_id 带 `/`、`..`、超长→400）；⑦恢复（**restored 幂等短路第一分支**/AC-26a 7→8→9 序列/恢复前 bindings-keys 更新 409 零写/恢复前 profiles 编辑 409/重复恢复幂等/before.json 0600 权限断言）；⑧apply 后再预览（M6 口径：带同一 rename 映射 selections→skipped_identical+空 changeset+differs=false；空 selections 下 differs=false 不绑 skipped）。
- console vitest：提交激活与锁/回执渲染含 J9 明示/409 分文案+重试换新 request_id（J10）/断线横幅三态+status unknown/skipped 文案。
- e2e（AC-26 全链）：种子→预览→apply→读回+带同映射再预览无差异（M6 口径）→恢复→内容回应用前且版本 +1（真实种子演绎 7→8→9）→恢复前编辑 409→并发写 409 零覆盖→503 文案注桩链→**零写断言口径=「除 preview/apply/restore 自身 POST 外非 GET=0」**。
- 双端验收：AC-26 合成双向注入保留；真实跨机主向 Mac→Linux，**验收前提（J8）=Linux 侧预置本机基线配置（生产形态本非空 root）——空 root 503 红线只挡「全新无基线实例」**；记录两端平台/产品版本/前后 revision/恢复结果/退出码入台账。

### P6 D7 对齐与取证

- apply/restore 无方向概念（文件+目标态为唯一输入），本地合成双向注入照常；keys 域零触碰即门禁（pytest 每例磁盘字节+revision 双核 bindings/keys/pools）。
- 快照/任务记录/before.json 均无 secrets；导入链禁止创建或覆盖秘密值。

### P7 进入实现的最小记录（P6-③）

设计状态=两链方案票修订中（本 v1.1 待增量点核）｜裁决日期与范围=D7 2026-12-25+本方案全域｜保留项=A07 只引用边界/合成双向注入/**空 root 拒 apply（snapshot_last_good None 一律 503）——真实跨机验收前提=Linux 预置本机基线（J8）**｜必验平台与隔离方式=vince-pc Linux（chrome e2e 隔离 root+vitest 隔离 jsdom+网关 pytest 隔离临时 root）+Mac darwin 终审｜回退动作=三路由不挂载+任务记录目录残留无害；恢复链独立于旧 /admin/config/restore 零耦合｜负责端=vince-pc Atlasfabric-F4（general 全局线认领）。

## AC-26 / AC-26a 具名矩阵（M6）

| AC 条 | 归属 | 预期码/写入次数 |
| --- | --- | --- |
| 快照 None | pytest | 503 backup_unavailable，写 0 次 |
| 少一域（快照校验） | pytest | 503 backup_unavailable，写 0 次 |
| 写完未回执（断线） | pytest | pending 记录+内容态判定→applied/failed_no_write/pending_reconcile 三态各例 |
| 外部同 revision 改写（apply 前——`_cas_write` 只比数字不看内容，防线=步骤 3 实读现算 `_content_digest`） | pytest | 409 baseline_changed，写 0 次（N4①） |
| 外部同 revision 改写（恢复前） | pytest | 409 edited_since_apply，恢复写 0 次 |
| 恢复前其他域更新（bindings/keys） | pytest | 409 edited_since_apply，恢复写 0 次（e2e 只演绎 profiles 编辑） |
| 预览后并发写（冲突无覆盖） | pytest+e2e | 409 revision_conflict，写 0 次 |
| 成功后丢响应（幂等回执） | pytest | 同 request_id 复用原回执，写 1 次后 0 次 |
| 重复操作无额外变化 | e2e | 幂等返回原回执零新写；revision 保持 9 不回退也不新增（N4②） |
| AC-26a 7→8→9 序列 | pytest+e2e | 应用+1/恢复内容=7 版本=9；旧客户端持 7/8 均冲突 |
| AC-26a apply 后再预览无差异 | pytest+e2e | **带同一 rename 映射 selections**→skipped_identical+空 changeset+differs=false |

## 交付与回退

- 交付：gateway（server.py 三路由字面+config_handlers apply/restore 核+任务记录两段式+before.json 恢复点+ImportPreviewStore 消费标记）+ console（提交激活+断线 UI+J9 明示+J10 重试键）+ 契约登载 + 三层测试。版本位=0.1.66 发版位。
- 回退：三路由不挂载即整体回退（S2 预览链不受影响）；任务记录/before.json 残留无害（0600）；恢复链独立于旧 /admin/config/restore 零耦合。

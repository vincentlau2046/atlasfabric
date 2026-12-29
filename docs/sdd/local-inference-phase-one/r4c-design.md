# R4c 设计：回收 verifier、旧入口归一、Mac 统一内存域（设计票送审件 v2）

> 状态：**v2.1**（v2 + 整体层 8189936780 预算净口径统一+恢复两态定形；
> v1 + 整体层 8188568499 三点明确 + F4 8188592136 五点增量；
> 实现开工=R4b 补充票三项必修点核 + 本稿双席点核 + CI/Mac 同头门）。
> 送审：整体层（语义/边界）+ Mac（交接面/平台）。不直接生产回收。
> 依据：plan.md §3、acceptance.md、R4a 契约六边界、R4b 强制清单六项。

## 0. 分段与验收

| 段 | 内容 | 验收 |
|---|---|---|
| **R4c-a** | 回收 verifier 完整化（契约层，零接线）：`reclaim_verdict` 双独立证据定形、同源 reader 注入面、`resolve_pending` 语义收紧（API 形不变） | 契约/txn 单测；旧 exited 单证据删行被替换的负例 |
| **R4c-b** | 旧入口归一接线：stop/uninstall/adopt/reconcile/orphan 收敛全部走同一 verifier；pending_reclaim 处置面三态（通过→正常 stop 完成保留身份记录/恢复 CAS
  阻断/显式孤儿处置独立路径；不通过→保留阻断）；B 零写零信号 | wiring/engine_manager/packs 用例；静态断言 `allow_reclaim=True` 生产零字面 |
| **R4c-c** | Mac 统一内存域机制面：域键+预算账本（峰值/系统保留/实际预算；首期至多一个重任务）、darwin reader 同源 | 机制单测（注入）；**真机证据 M01/M02/M03/L03 另窗**，不在本段宣称 |
| —— | 真机分端证据（Metal 实测/AtlasInfer 真卡/跨端浏览器） | 验收窗口，独立票 |

与 Mac 三红取证（_capture_popen/env 判据）**分开提交/票**。

## 1. 同源 reader 贯穿（强制清单①）

**原则**：一次发射会话内，holder 证据（start_time）、占用证据（compute-apps）、
预算证据（darwin 内存）由**同一组注入面**采集，launch 记录与 resolve/reconcile
不换源（跨 reader 对读=证据不可比）。

```
EngineManager(root, *, stat_reader=None, occupancy_prober=None,
              budget_reader=None, platform=None, ...)   # R4b 已有形 + budget_reader 新增
  self._stat_reader      # device_contract.stat_start_time（Linux /proc 22 | darwin ps lstart LC_ALL=C）
  self.occupancy_prober  # 缺省 nvidia-smi compute-apps（畸形→None）
  self._budget_reader    # R4c-c：darwin 统一内存画像（缺省 device.py 画像面；Linux None）
```

接线变更（R4c-b）：
- `launch_txn.resolve_pending(..., stat_reader=None, occupancy_prober=None)` 与
  `reconcile_pending(..., 同参)`：liveness 从 `_default_liveness`（PID-only，显式
  不完整）升级为 **holder_verdict(pid, recorded_start_time, stat_reader=注入)**
  ——回读账内 holder 与现进程双核；engines 调用点传 `self._stat_reader`/
  `self.occupancy_prober`（同发射会话同源）。
- `host_leases.release/回收面` 不新增原语（Mac 冻结维持）：删行只出现在
  R4c-b 的 verifier 通过路径（见 §3）。

**Ruling 候补**：resolve/reconcile 的 reader 参数为显式 kwargs（不埋全局）——
测试注入与生产同形；缺省 None=调用方未提供 reader 时 verifier 降 unknown 保留
（**失败关闭**：无 reader 不构成回收证据）。

## 2. 回收 verifier（R4c-a 契约层）

`device_contract.reclaim_verdict` 完整化定形（替换 R4a 雏形的放宽形）：

```
reclaim_verdict(*, holder, resource, identity) -> {"verdict", "reasons"}
  holder   = {"verdict": holder_verdict(...),        # exited（双核：PID+start_time 一致且进程不在）
              "detail": ...}
  resource = external_occupancy_verdict(compute 观测)  # clear（无任何 compute 行，含非受管）
             ∧ resource_available_verdict(≥2 独立探针一致)   # False 先于 unknown
  identity = {"instance_id", "generation", "device_key"/容器四元组}
             # 与待回收行完全一致；不一致→unknown（B 零写）
```

**回收仅当**：`holder.exited ∧ resource.clear ∧ identity.match` 三者**同时成立**
（R4a 边界⑤：两独立证据；单探针/单证据不足）。任一 unknown → 保留阻断（零写）。
reasons 逐项列出未成立面（运营可见）。

状态迁移（lease 行）：

```
reserve ──launcher ok──▶ lease ──stop/reconcile 命中受管──▶ pending_reclaim(逻辑态，账面仍 lease+阻断)
   │                        │
   │ launcher 失败可证       │ 就绪失败/提交冲突/现场不足
   ▼                        ▼
 (撤销,零账)            pending_verify ──resolve verifier──┬─ 三证据齐→ 可恢复收口
                                   │  （正常 stop=租约解除+身份记录保留；
                                   │   显式孤儿处置=独立可见路径）
                                   └─ 任一 unknown→ 保留（零写）
```

- `pending_verify`/`pending_reclaim` 是**运营可见阻断态**，不是删除队列；
  删除只经 verifier。
- 旧 `resolve_pending` 的「exited 单证据删行」**替换**为 verifier 双证据：
  **API 兼容明示**——函数签名不变（kwargs 增量可选），返回形不变；行为收紧：
  exited∧unknown 资源从「删行」变「保留」。HTTP 面无直接暴露（内部事务函数）；
  changelog 于 0.1.70 CHANGELOG 登记。

## 3. 旧入口归一（R4c-b 接线）

统一入口：`EngineManager._managed_reclaim_face(engine_id, spec, *, actor)`：
1. `is_managed_object`（R4b 票③统一判定，哨兵语义不变）不成立→旧路径逐字；
2. 取实例记录+租约行（记录不可读/行缺→pending_reclaim 阻断，不猜）；
3. `reclaim_verdict`（同源 reader）；
4. 三证据齐 → **可恢复事务收口**（§3.1）+ 按入口语义继续，三态：
   **正常 stop 完成**（租约解除，**身份记录/声明保留**——停机≠弃权）、
   **恢复 CAS 阻断**（标记冲突/新代→零写留证）、**显式孤儿处置**
   （§5 独立可见路径——**无 lease 无 entry 有记录不自动当 orphan**，
   记录可能是崩溃恢复中的合法中间态，须先核无同代 CAS 才入孤儿面）；
   uninstall→removed；reconcile→defer 解除）；
5. 不齐 → 现状维持：EngineOpError(pending_reclaim, 409)/managed_deferred/
   failed+pending_reclaim（各入口既有 R4b 形），**B 零写零信号**。

**adopt 恒拒（F4 8188592136② 落实，整体层 8188568499① 同意）**：受管对象
adopt **零写零信号恒拒**——接管与回收语义独立，verifier 通过也**不隐式清孤儿
记录**；孤儿记录处置走 §5 显式路径（orphan_record 动作可见，默认保留）。

入口覆盖矩阵（每格一个用例）：stop / sleep(维持阻断) / wake / uninstall worker /
converge_orphan_uninstalls / reconcile 进程面 / reconcile docker 面 / adopt(恒拒) /
idle reaper。**静态断言**（CI 门）：生产模块 `allow_reclaim=True` 零字面（R4a 票⑥）；
测试注入出口仅 `tests/`。

### 3.1 可恢复回收事务（F4 8188592136①）

**不可先删唯一租约后写账失败**。序（单文件域内原子）：
1. 行内 CAS 标记 `reclaiming`（state==lease/pending_* 且身份匹配才置位；
   同键并发=LeaseConflict 零写）；
2. 写收据（reclaim 收据：时间/verdict reasons/actor）与引擎账面变更
   （stop→entry 摘除；uninstall→removed）——顺序=先收据后账面，各自原子写；
   任一失败→重试幂等（收据在即可恢复，行不丢）；
3. 收据+账面落定后物理删租约行；
4. 孤儿实例记录清理为**独立显式动作**（§5），不在本事务内隐式执行。
崩溃恢复定形（Mac 8190175564③+F4——**每次恢复重核，不凭收据推断**）：
恢复路径每次重核四件——**同代身份**（记录/账/租约同源一致）+**实际退出**
（holder 双核现核）+**资源可用**（≥2 异源探针现核）+**同代 CAS**（reclaiming
标记仍属本代，未被新代覆盖）；四件齐→完成账面删行，任一不齐→撤销标记保留
阻断（**原 lease 行不删**）。action/attempt 收据三态：**未发**（信号未发出，
可撤位）/ **结果不明**（信号已发、退场未证，恢复重核退场）/ **已核退场**
（退出已证，恢复只做账面完成）——不凭收据推断信号结果。无收据：可撤位或
保留阻断，**绝不删除、绝不重发许可**（kill/rm 等信号只随首次裁决发生，
恢复不重复、不补发信号）。

**五项对齐（Mac v1 设计票 8189293667 + F4，逐项入规）**：
- **先验归属再信号**：verifier 序=identity 归属核（is_managed+记录/账/租约
  同源一致）**先行**，通过后才发生任何信号（kill/rm/删行）——归属未证不发
  任何破坏性动作；
- **stop 不删声明**：stop 经 verifier 只解除租约与进程面（entry 摘除），
  device 声明与实例记录**保留**（声明摘除属 uninstall/reconcile 面）——
  停机≠弃权，防误回收后无法追溯；
- **CAS 后最后解阻断**：`reclaiming` 标记（CAS）置位后，物理删行/解阻断是
  **最后一步**（收据与账面写均在其前）——阻断解除之前一切可恢复；
- **多次同信号不算独立证据**：resource_available 的「≥2 独立探针」之
  「独立」=**异源**（不同命令/机制，如端口探针+compute-apps+设备级查询）；
  同一探针重复 N 次不构成 ≥2（R4a 边界⑤的定形细化）；
- **净 budget 不重复扣 reserved（与 §4 同式）**：闸=
  `requested + observed occupancy + uncounted commitments ≤ net budget`
  （net budget=已扣系统预留的推理可用预算）；承诺**不重复计**（同一名目
  只入一项），账本登记与回收对账均用净口径，system_reserved 不二次扣减
  （§4 预算面与 holder 面独立对账）。
- **reclaiming 置位前完成双前置（整体层 8190058714 定稿必落）**：
  ①identity 双核（记录/账/租约同源一致）先验通过才置位 `reclaiming`；
  ②**信号前状态持久化**——置位同一原子写内落 action/attempt 与资源观测
  （compute/端口/预算快照），恢复面可凭收据判读首次裁决进展。
- **恢复不得仅凭收据假定 stop/rm 已发/对象已退**：恢复路径**先核「退出+
  资源可用」两独立证据**（同 §2 标准），再只做账面完成（删行/收据落定）；
  任一 unknown → 撤销标记保留阻断（原 lease 不删）——信号只随首次裁决，
  恢复不重复信号、不补发信号。

### 3.2 一次性 commit 重排（F4 8188592136②/整体层②，小设计票）

现结构：reserve→launcher(spawn→holder→onsite)→commit(lease)→ready 门
（就绪失败=pending_reclaim）。**问题**：租约先于就绪（lease 时服务未证实）；
证据窗拉长后与 TTL 关系含混。

新序（launcher 统一预创建→有界证据+ready→一次性 commit）：

```
reserve(pending 行,持续阻断) → launcher[锁外]: spawn → holder 双核
  → onsite 有界证据（窗≤min(ready_timeout, TTL 裕量)；definite 即断）
  → ready 门 → [重取锁] commit(lease)  ← 一次性
```

- **launcher 未返回前不持宿主锁等待 ready/CUDA**（避免全局死锁）——等待全程
  在 launcher（锁外），pending 行持续阻断他发射；无第二 phase。
- **ready/证据失败同身份转 pending_verify 留证**（对象在跑保留，不 kill）；
  进程退出/设备/端口/预算残局由 R4c verifier 回收（§2）——不再有 post-commit
  就绪失败面。
- **超 ready_timeout 或 TTL 的迟到 commit 不晋升**：commit 时校验预留年龄
  ≤TTL 且证据时间戳在窗内，超限→CommitConflict（post-spawn→pending_reclaim
  409 保留对象），不静默晋升。
- **迁移负例（不得以「语义等价」略过）**：旧「就绪失败 pending_reclaim」用例
  显式迁移为「就绪失败 pre-commit pending_verify+对象/声明/账面/预留行保留」
  面；新增「迟到 commit 不晋升」「等待期进程退出留证」负例。
- API 兼容：launch_txn.launch 形不变（launcher 内部承担等待）；HTTP 面无暴露。

### 3.3 进程 identity 面（整体层 8188568499②）

进程形回收 identity=**device_key + instance_id + generation + 端口一致 +
配置指纹一致**（防同 instance 漂移后误回收新代）；容器形=四元组+DeviceRequests
（已足）。指纹比对用 R4b normalized 指纹（`entry.spec_fp`/记录 `config_fingerprint`）。

## 4. Mac 统一内存域（R4c-c 机制面；真机另窗）

- 资源键：`darwin-unified-memory` 单域（R4a 常量）；**显式声明形**
  （整体层 8188568499 同意）：darwin spec `device: {"domain": "darwin-unified-memory"}`；
  无 uuid/index selector（R4b 失败关闭维持）。
- 预算账本（M02，**净口径全链只扣一次**——整体层 8189936780 定形）：
  launch 前 `budget_reader()` → `{"total_bytes", "system_reserved_bytes",
  "budget_bytes"}`，其中 `budget_bytes` = 可用推理预算（总量−系统预留，
  **已含 reserved 扣减**）；闸：`requested + 同域已有占用 + 在途承诺 ≤
  budget_bytes`。毛→净换算（total−reserved）只在 budget_reader 内部一次，
  不外泄；账本登记与回收对账均用净口径，**不再二次减 system_reserved**
  （「净 budget 不重复扣 reserved」的正形）。预算未知→拒发射（失败关闭）。
- **holder 退出与预算释放独立对账（F4 8188592136④）**：回收 verifier 的
  holder 面（ps lstart 双核 exited）与 resource 面（预算释放证据）**两独立
  证据**——不得以「进程存活+内存行」当退出后可用；darwin 现场证据最低充分集
  =holder 双核+预算释放证据+实例/代标签（**待 Mac 票定稿**）。
- 预算行入租约账（同 resource key）；回收 verifier 同 §2。

## 5. 断链残留运营处置路径

残留形态（R4b 实证窗口）：a) Popen OSError 后孤儿实例记录+已撤销预留；
b) inspect/run 异常的 pending_verify+容器在；c) 提交冲突的 pending_verify+进程在。
处置：R4c-b verifier 为**唯一删行面**（§3.1 可恢复事务）；孤儿实例记录清理为
独立显式动作，**默认保留**、不随 adopt/回收隐式清理（F4②）。

**孤儿归类前置（Mac 8191445106②）**：「记录在+无 lease+无 entry」**不自动当
orphan**——先按状态归类三桶：
a) **同代完成记录**（正常 stop 完成/verifier 收据在）= 合法终态，非孤儿；
b) **同代恢复中**（`reclaiming` 标记在 = 待恢复）= 不触碰，归 §3.1 恢复面；
c) **未核实且不在 a/b** = 入显式 orphan 面——`reconcile` 输出
   `orphan_record: <id>` 动作（可见不静默），人工或后续票裁决是否清理。
§3 步骤 4 三态与 §5 归类同源同词汇（正常完成/恢复中/orphan 未核实）。

### 5.1 reader 与不完整 liveness（F4 8188592136⑤）

同源 reader（§1）替换的是 `_default_liveness`（PID-only，显式不完整）——
**裸 exited 判定不用于生产回收**：resolve/reconcile 的 liveness 注入参数保留
仅作测试 seam，生产路径一律走完整 verifier（holder 双核+资源+identity 三面）；
测试须含「注入 liveness=exited 但资源/identity 不齐→仍不回收」负例。

## 6. 测试面与不变量

- 不变量（负例矩阵）：单证据不删行 / unknown 保留 / 身份不符零写 / B 零信号 /
  verifier 通过才删 / 可恢复事务（删行前收据在）/ API 形不变语义收紧回归
  （旧 exited 删行测试 RED 迁移）/ 静态 allow_reclaim 断言 / 迟到 commit 不晋升。
- **恢复负例三类**（action/attempt 三态各一）：未发（撤位后原 lease 保留、
  零信号）/ 结果不明（信号已发退场未证→恢复重核退场，不齐保留阻断）/
  已核退场（恢复只做账面完成，不重发信号）；**CAS 冲突负例**（标记被新代
  覆盖→恢复零写）；**新代负例**（同 instance 漂移后旧代恢复不得动新代账）。
- 每段 RED→GREEN；最终树全量固定门+真实退出码；Mac 同头复验（含三红清零）。

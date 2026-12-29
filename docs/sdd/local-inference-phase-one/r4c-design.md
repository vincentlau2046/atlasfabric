# R4c 设计：回收 verifier、旧入口归一、Mac 统一内存域（设计票送审件）

> 状态：**设计稿 v1**（F4 8188… 授权设计阶段；不直接生产回收）。
> 送审：整体层（语义/边界）+ Mac（交接面/平台）。实现开工等双席设计票 + 当前 CI/Mac 同头门。
> 依据：plan.md §3（宿主资源事务/受管对象旧入口归一）、acceptance.md、R4a 契约六边界、
> R4b 强制清单六项（progress.md）。

## 0. 分段与验收

| 段 | 内容 | 验收 |
|---|---|---|
| **R4c-a** | 回收 verifier 完整化（契约层，零接线）：`reclaim_verdict` 双独立证据定形、同源 reader 注入面、`resolve_pending` 语义收紧（API 形不变） | 契约/txn 单测；旧 exited 单证据删行被替换的负例 |
| **R4c-b** | 旧入口归一接线：stop/uninstall/adopt/reconcile/orphan 收敛全部走同一 verifier；pending_reclaim 处置面（通过→删租约行+孤儿记录清理；不通过→保留阻断）；B 零写零信号 | wiring/engine_manager/packs 用例；静态断言 `allow_reclaim=True` 生产零字面 |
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
 (撤销,零账)            pending_verify ──resolve verifier──┬─ 三证据齐→ 删行+孤儿记录清理（R4c-b）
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
4. 三证据齐 → 删租约行 + 孤儿实例记录清理（原子，先账后记录）+ 按入口语义继续
   （stop→停机完成回执；uninstall→removed；adopt→仍拒（受管不接管，语义独立）；
   reconcile→defer 解除）；
5. 不齐 → 现状维持：EngineOpError(pending_reclaim, 409)/managed_deferred/
   failed+pending_reclaim（各入口既有 R4b 形），**B 零写零信号**。

入口覆盖矩阵（每格一个用例）：stop / sleep(维持阻断) / wake / uninstall worker /
converge_orphan_uninstalls / reconcile 进程面 / reconcile docker 面 / adopt /
idle reaper。adopt 语义裁决候补：受管对象 adopt 恒拒（接管语义与回收独立）——
verifier 通过也不接管，仅解除「孤儿记录」残留（**请整体层确认**）。

**静态断言**（CI 门）：`scripts/` 或测试内 grep 生产模块 `allow_reclaim=True`
零字面（R4a 票⑥）；测试注入出口仅 `tests/`。

## 4. Mac 统一内存域（R4c-c 机制面；真机另窗）

- 资源键：`darwin-unified-memory` 单域（R4a 常量）；**无 uuid/index selector**
  （R4b 已失败关闭）。声明选入面：darwin spec 增 `device: {"domain": "darwin-unified-memory"}`
  （**请双席确认声明形**；亦可为「darwin+heavy 类引擎自动入域」——与「不得自动
  选卡」裁决不冲突，因域唯一无选择，但仍倾向显式声明）。
- 预算账本（M02）：launch 前 `budget_reader()` → `{"peak_bytes", "system_reserved_bytes",
  "budget_bytes"}`；闸：`requested ≤ budget − system_reserved` 且域级互斥
  （首期同域至多一个重任务=单 lease 行自然互斥）；预算未知→拒发射（失败关闭，
  「内存探测未知拒绝重负载启动」）。
- holder：PID+ps lstart 双核（R4b reader 已就位）；现场证据面：darwin 无 compute-apps，
  改「进程存活+内存行」口径（**请 Mac 票确认 darwin 现场证据的最低充分集**）。
- 预算行入租约账（同 resource key）；回收 verifier 同 §2（resource 面=预算释放证据）。

## 5. 断链残留运营处置路径

残留形态（R4b 实证窗口）：a) Popen OSError 后孤儿实例记录+已撤销预留；
b) inspect/run 异常的 pending_verify+容器在；c) 提交冲突的 pending_verify+进程在。
处置：R4c-b verifier 为**唯一删行面**；孤儿记录清理仅随 verifier 通过执行；
`reconcile` 显式收敛时对「记录在+无行+无 entry」孤儿记录输出
`orphan_record: <id>` 动作（可见不静默），人工或后续票裁决是否清理（**默认保留**，
不猜）。

## 6. 测试面与不变量

- 不变量（负例矩阵）：单证据不删行 / unknown 保留 / 身份不符零写 / B 零信号 /
  verifier 通过才删 / API 形不变语义收紧回归 / 静态 allow_reclaim 断言。
- 每段 RED→GREEN；最终树全量固定门+真实退出码；Mac 同头复验（含三红清零）。

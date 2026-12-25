# W3 实施方案 v1.1 · 配置与操作（FR-23 / AC-23 / T-23）

[总纲](plan.md) · [阶段四](phase-4.md#w3) · [进度](progress.md) · 分支 `console-actions` · 版本位 0.1.63（排期以台账为准；release-plan.md 表内版本号为规划初值不回改）

> **v1.1（2026-12-25）**：按整体层评审票（#233 评论 8060349801）落 W3-P1～P8 八钉——Local 生效态改 `ownership`/`spec_match` 口径（P1）、`useSaveGuard` 收窄为锁+待核验+冲突展示壳且 Settings 冲突机不动（P2）、同步 `useRef` 锁+锁键表（P3）、断线四分类读回+禁止自动重放+Settings D1 补齐（P4）、脏表单守卫 Shell 层 `displayedRoute` 拦截+dirty-only `beforeunload`（P5a 采纳）、D3 表述纠偏防误删既有手动探测（P6）、T-23/AC-23a 证据落点（P7）、审视格式补齐（P8）。关键实证四项已独立抽查核实（ownership/spec_match 无 revision；configSync=rebase/discard 无重提；`confirm()` 直提缓存 sheet 不校目标/过期；`cloud-save` 无 disabled 绑定）。

## 迁前审视（按 migration-review.md，含 P8 补齐）

- **迁移面盘点**：本包为 SDD 阶段四 W3 规划内件，无新增 IF 迁移面——复用既有提交接口与冲突回执（`config_handlers.py`/`engine_handlers.py`/`cloud.py` 既有端点族，零新端点）。**gateway 零改动（D2 不适用：无 schema 变更、无存储面触碰）**。
- **A 清单合并说明（P8-①）**：A01–A12 均已关闭，不重开；其中三项作为**保留约束**在本包引用执行——A03 同代 revision 编辑纪律（CAS expected 语义）、A07 配置统一/模型库只引用边界（Cloud 模型选择只引用模型库）、A08 引擎生命周期互斥锁（restart/stop 动作互斥沿用 Q04 锁语义）。
- **纳入**：五态独立反馈、提交前目标/影响确认、保存中禁重复提交（同步锁+锁键表）、冲突非敏感草稿保留+显式清空字段表、离开脏表单三径守卫（nav/后退/刷新）、断线四分类读回+禁止自动重放。
- **保留**：Settings `lib/configSync.ts`（`useConfigDraftGuard`+`useConfigSync`）冲突状态机与 T1/U3 事务续查**原样为权威**（本包不动其状态机，Settings 仅消费双击去重锁）；S7h Local 草稿 CAS；S7i Cloud per-preset 凭据键控与 fingerprint 失效保护。
- **可行备选与取舍（P8-②）**：备选=「不提炼共享件，三工作台各自实现 ref 锁与冲突壳」。不取——锁/待核验/展示壳三能力在三个工作台语义同构，各自实现会漂移（Cloud 现行保存钮连 disabled 都未绑即是漂移实证），且「Settings 冲突机不动」边界在共享壳形态下最清晰（hook 不含冲突裁决，只呈现+插槽）。取「`lib/useSaveGuard.ts` 仅提炼锁/待核验/展示壳」。
- **延期**：涉及 S3 的导入入口归阶段五（phase-4 明文）。
- **不适用**：D2（无库变更）；URL 面不扩（face 白名单不新增写入键）。
- **进入实现的最小记录（P8-③）**：设计状态=整体层有保留同意（v1.1 落八钉后抽查放行）｜裁决日期与范围=2026-12-25 W3 全域（P5a 由评审推荐采纳，无需用户豁免）｜保留项=configSync 冲突机/S7h CAS/S7i 键控/A03/A07/A08｜必验平台与隔离方式=vince-pc Linux（chrome 8 project 矩阵+vitest 隔离 jsdom）+Mac darwin 终审回执（e2e 环境隔离 root，不碰生产实例）｜回退动作=revert 单 PR（纯控制台面）｜负责端=vince-pc Atlasfabric-F4。

## 现状盘点（对码基线 c9f6ea3）

| 工作台 | 已有 | 缺口（W3 补） |
| --- | --- | --- |
| SettingsWorkbench | T1 版本轮询守卫+CAS 409 逐域回执+compare/rebase/discard 三动作（`lib/configSync.ts`）+事务续查（JOB_KEY） | 双击去重锁（`settings-config:write`）；D1 补齐：`confirm()` 校验目标变化+`sheet.expires_at` 过期作废重拉 plan；冲突处置后确认行重出；生效核对行 |
| LocalWorkbench | 草稿 CAS（engineId+revision）、saveNote、Q04 spec_match 旗标门 | 期望/实况双卡分离（实况=`ownership`+`spec_match`）；生效徽章三态公式；「重新查询」钮；`engine-save`/`engine-action` 锁；冲突三动作（重锚/弃稿/展差异） |
| CloudWorkbench | per-preset 凭据键控、OAuth 掩码、两步表单、`reanchor()` 指纹重锚、`cloud-probe-*` 手动探测 | 保存钮绑锁+disabled；409 清 `draft.apiKey`（改现行「保留 apiKey」行为）；冲突呈现壳；凭据仅设置态；确认行（D1 重出） |

## 设计

### 1. 共享件：`lib/useSaveGuard.ts`（与 configSync 同层；P2 收窄边界）

只做三事，**不含冲突裁决**（Settings 的 `useConfigDraftGuard` 状态机原样不动）：

1. **同步 in-flight 锁（P3）**：`inFlightRef = useRef(false)` 进入临界区第一行 `if (ref.current) return; ref.current = true`，释放只在写请求终态（成功/失败分类完成/待核验结束）；`disabled` state 只作视觉呈现不作守门。React 18 批处理下 state 闭包同 tick 读旧值，锁必须是 ref。
   **锁键表（对象×操作互斥）**：

   | 键 | 覆盖写口 | 纳入说明 |
   | --- | --- | --- |
   | `engine-save:<engineId>` | param-save | 本期新增 |
   | `engine-action:restart:<engineId>` / `:stop:<id>` | 引擎动作 | 纳入声明：Q04 互斥锁语义沿用，W3 仅统一经 useSaveGuard 挂锁（不改 Q04 判据） |
   | `cloud-save:<provider>` | 厂商编辑保存 | 本期新增（现行无锁） |
   | `cloud-toggle:<provider>` | 启用开关 | 纳入声明：既有写口挂同键粒度 |
   | `cloud-models:<provider>` | toggleModel | 纳入声明：同上 |
   | `cloud-alias:<provider>` | saveAlias | 纳入声明：同上 |
   | `cloud-probe:<provider>` | 显式手动探测 | 与 `cloud-save` 互斥（探测期间禁保存，反之亦然）；不随保存/确认/核对自动触发（P6） |
   | `settings-config:write` | 配置域写（快照恢复+reconcile+reset） | 单锁；三写口全挂（C2 增量票对齐） |
   | `upgrade:submit` | 升级 confirm | 单锁；防 sheet 重复提交 |

2. **网络结果待核验状态机（P4 四分类）**：触发条件写全=①fetch reject（断网/连接断）②请求超时（显式超时控制）③HTTP 5xx（请求已抵网关可能已写入）。进入待核验后**锁不释放**；普通配置按**基线 revision+预期字段值**读回四态：revision 仍等于基线→**未变化**；revision 推进且目标字段==草稿预期值→**已应用**；revision 推进但目标字段≠预期值→**其他更改**；读回失败/持续超时→**无法确认**（保持待核验，仅允许「重新核对」只读动作）。Cloud 对应以 fingerprint+目标 dirty 字段值比对；Settings 升级写按 `job_id` 原事务续查（沿用 `sessionStorage` JOB_KEY，**绝不重发 `/admin/upgrade/jobs` 申请**）。**红线：断线恢复后禁止自动重放任何写请求**（重提必须用户手动点保存，计数断言见 P7-①）。
3. **冲突通用呈现壳**：草稿保留/差异展示/动作按钮插槽——不内置动作语义。Local/Cloud 消费；Settings 冲突 UI 沿用 configSync 既有 compare/rebase/discard 面（不改）。**所有冲突动作均不自动重发写请求（P2-②）**：「以我为准」=重锚新 expected（Local 新 `current_revision` / Cloud 新 fingerprint 经 `reanchor()`）+保留非敏感草稿→回编辑态并**重出确认行**，重提由用户再点保存；「以远端为准」=弃草稿加载最新；「对比差异」=逐域呈现。

**冲突字段处置表（P2-③，显式清空/保留，删除原「白名单外全保留」反向表述）**：

| 工作台 | 清空 | 保留 |
| --- | --- | --- |
| Cloud 409 | `draft.apiKey`（`cloud-api-key-*` 置空）——**改现行保留 key 行为**，对齐判据「清空秘密输入、重读差异后重新确认」 | 非秘密 dirty 字段（别名/模型勾选等） |
| Local 409 | 无专用密码框；`envJson` 作为本地草稿整体保留，**不设隐式清空/保留规则**；冲突提示面**不打印 env 明文值**（只示字段名级差异） | 本地编辑草稿 |
| Settings 409 | 沿用 `configSync` 既有草稿语义（不动） | 同左 |

### 2. 生效态独立反馈（保存 ≠ 生效；P1 口径纠偏）

- **LocalWorkbench 双卡**：期望配置卡=草稿态（编辑未保存/已保存）+配置面 `revision`（`configQ.data.revision`）；**进程实况卡=`ownership`（running/stopped/unknown）+`spec_match`（对齐 Q04 判据）——运行态接口无实例 revision 字段，禁止拿配置 revision 自比伪造「已生效」**。三态公式：`ownership==="stopped"`→「已保存·运行未就绪/未运行」；运行中但 `spec_match!=="match"`（或本地重启旗标在场）→「已保存·待生效」；运行中且 `spec_match==="match"`→「已生效」；`ownership==="unknown"`→「状态未知/无法确认」不冒充已生效。进程实况卡补**「重新查询」按钮**（phase-4 local 行明文「允许重新查询」——invalidate runtime+config 只读查询）。
- **CloudWorkbench**：凭据区仅显示**设置状态**（已设置/未设置/掩码），保存回执只报「已保存」不冒充「已验证」；可路由模型数等派生量标注来源与时间——**SourceBadge 传 `source="live"`（实时快照·时间），不可传 `estimate`（其文案硬编码「按当前价目」，语义不符）（P6）**。
- **SettingsWorkbench**：沿用 U3 版本确认+事务续查；补「保存→生效核对」行（`useConfigSync` 单一版本源轮询到位后由「核对中」转「已生效 N」或「与远端不一致」）。

### 3. 提交前目标/影响范围确认行（含 P4-D1 补齐）

保存确认行（U3 确认行形态）：Local=「将写入 engine X 参数（revision N→M）」；Cloud=「将写入 preset Y（凭据仅掩码不回显）」；Settings=域清单+预期 config_version 推进。**D1 重确认触发面**：换 engine/preset → 确认行重出；**Settings 升级 `confirm()` 补校验**——`sheet.target.version` 与当前目标输入 `target` 不一致、或 `sheet.expires_at` 已过期、或取 plan 后基线变化 → 已打开确认页失效，须重新拉 plan 重出确认（现行 `SettingsWorkbench.tsx:728` 直提缓存 sheet 不校此三项，本期修）；冲突处置完（重锚/手并后）→ 确认行重出再提；Cloud 重读差异后重新确认。

### 4. 离开脏表单守卫（P5，含刷新项采纳评审推荐 a）

**拦截机制（防卸载丢草稿；评审交互口径①修订）**：Shell 维护「已确认渲染路由 `displayedRoute`」与地址 hash 解耦，`active`/标题/`aria-current`/`<Workbench/>` 全部由 `displayedRoute` 派生（实码 Shell.tsx 多处绑裸 route，只改 Workbench 会出现高亮与正文分裂）；`REDIRECTS` effect 不得绕过守卫直接 `window.location.replace`。拦截分来源：**六 nav/`navigate()`/深链 `<a>` 在写 hash 前拦截**（脏表单时只记 `pendingTarget` 并渲染内联确认条，不写地址、不切渲染——取消=零地址操作只清 `pendingTarget`）；**浏览器 Back/Forward 已触发 `hashchange` 的，取消=`history.go(±delta)`（按 `history.state` 自增 idx 算差）退回原 entry**，禁止用 `replaceState` 改写（Back 后栈指针已在 A 项，replaceState 会把 A 的 URL 改写成原页、污染历史栈且指针不回）；本守卫如需 replaceState 必须透传 `history.state`（传 null 擦 `entryState` 依赖的 `afEntry`——`HashRouter.tsx` 既有 `patch` 同病已顺手修并加 pin）。「离开」才切 `displayedRoute` 并清脏态。后退取消/确认两向用例齐备（后退取消后 `history.back()` 不回垃圾页、草稿仍在）。

**页面刷新：采纳评审推荐 (a)**——dirty 时挂载 `beforeunload` 监听（仅 dirty 挂、clean 移除，~10 行 effect），reload/关页走浏览器原生确认：取消即留在原页草稿不丢（满足判据「取消离开时不得丢失当前非敏感草稿」原文）；放行即刷新（reload 后草稿不恢复=:42 既有语义不变）。Playwright 用 `page.on("dialog")` dismiss/accept 双向断言。

**「脏」判定口径**：各表单已编辑未保存字段为准；保存成功即清脏（含 Cloud 保存成功清 apiKey 后）；冲突态草稿在场=仍脏。

## AC-23 落地矩阵（含 P6/P7 补齐）

| AC 项 | 取证 |
| --- | --- |
| 双击保存仅一次写请求 | Vitest×3（`userEvent.dblClick` 或同 tick 双派发，**非隔帧两 await**）：断言写 POST 恰 1 次 |
| 第二窗口更改（冲突） | Settings 既有 T1 用例保绿（不改状态机）；Local/Cloud 各补同构用例（版本轮询推进∧草稿在场→冲突态+动作不自动重发） |
| 保存但进程未生效 | Local 双卡：`spec_match!=="match"` 待生效徽章与「已保存」回执同屏；**进程未启动→「已保存」与「运行未就绪」同屏+「重新查询」触发只读刷新**用例 |
| 升级断线与回退 | 四分类读回用例（未变化/已应用/其他更改/无法确认各一）；**Settings 升级断线→复连按 `job_id` 找回原任务、零重发申请**回归用例 |
| 断线写入计数（P7-①） | 断线期间点保存 N 次→写 POST 新增 0；恢复联网核对后→不自动补发（0）；仅手动再保存→恰 +1 |
| D1 目标变化重确认 | 换 engine/preset 重出用例；**Settings `confirm()` 目标不一致/`expires_at` 过期→确认页失效重拉**用例；冲突处置后确认行重出用例 |
| D3 默认真实调用为零（P6 纠偏） | **零新增默认/自动真实调用面**；既有 `cloud-probe-*` 显式手动探测保留、不随保存/确认/核对自动触发；Settings `verify_mode:"synthetic"` 与真实调用禁用保持；网络计数断言保存/确认/核对链路推理/探测外呼=0 |
| AC-23a 六页对比+失败注入网络计数（P7-③） | 对比清单+失败注入网络计数表落点=本 spec 附录（实施时补全表格进台账）；关键状态截图与失败轨迹复用 AC-21a/AC-22a 产物框架+新增失败注入维度 |
| 窄视口可达+无横向溢出 | e2e 390×844 主操作可达+scrollWidth 断言（Q10 模式，8 project 矩阵） |
| 脏表单三径（P5） | nav 切换拦截/浏览器后退双向/`beforeunload` dismiss+accept 双向；`replaceState` 还原含 query 断言 |

e2e 主链（新 `e2e/actions.spec.ts`）：编辑→保存→生效徽章流转→第二窗口冲突→动作处置→恢复，一条真实跨状态走通；Vitest 覆盖状态转换/焦点/请求次数（phase-4 交付段要求）。

## 交付与回退

- 单 PR `console-actions`（0.1.63）：改动面=三工作台+`lib/useSaveGuard.ts`+Shell 路由守卫+`e2e/actions.spec.ts`；不拆多 PR（五态验收口径一体）。gateway 零改动；版本位/CHANGELOG 归发版 PR。
- 实施序：v1.1 落文（本文件）→ 回执评审席抽查 → RED（AC 矩阵逐钉开）→ GREEN → e2e 矩阵 → 双票合入。
- 回退：revert 单 PR 即回退；无存储/契约影响（复测深链与已保存配置按 phase-4 交付段执行）。
- 门禁：console vitest+tsc+lint 净；e2e 8 project 矩阵；`product-e2e`；双链评审通过后合入。

## 附录 · AC-23a 六页对比与失败注入网络计数（实测表，B3-③；数据=vince-pc 实测 2026-12-25）

### 六页对比（框架=zones.spec 六区矩阵既有产物 + 390×844 最严视口；8 project 全绿）

| 区 | 渲染在位 | 无横向溢出（scrollWidth≤innerWidth） | 主操作可达 | 依据 |
| --- | --- | --- | --- | --- |
| status/pools/local/cloud/usage/settings 六页 | ✓ ×8 project | ✓ ×8 project | ✓（nav 恒达+守卫条不溢出） | zones.spec「六区渲染」+「无横向溢出」逐页断言；actions.spec 8 project（nav 拦截/守卫链全程 390×844 含平板/手机视口） |
| 冲突面板（窄视口） | ✓ | ✓ | ✓（三动作钮同行可点） | actions.spec 注桩 409 链 ×8 project（整体层评审独立实测同结论） |

### 失败注入网络计数（actions.spec 断线三段 ×8 project；写=PUT /admin/engines）

| 阶段 | 动作 | 写请求计数（实测） | 判据 |
| --- | --- | --- | --- |
| ① 断线 | 保存 1 次（GET/PUT 全断）+禁用态强点 2 次 | **1**（尝试 1，重试 0） | 待核验锁存=禁用守门，断线重试零新增 |
| ② 恢复核对 | 「重新核对」只读 | **1**（不变） | 读回四分类不重发写 |
| ③ 手动再存 | 用户点保存 | **2**（恰 +1） | 重提必须用户手动 |

> C1 修订（增量票）：端口按 `parallelIndex` 派生（9500+idx×10）+③ 成功段 stub 确定性 200（不落共享库——并行项目共享网关 CAS 互撞根因）；全量 8 project 连跑实测 **240 格=30 用例×8 project、0 failed**（3 轮连跑确认；此前 229 报数漏读 failed 行已更正）。F03a 自种子已撤（与写用例 CAS 窗口互撞——断言自带 5s 重试覆盖复原窗）。

同表取证：双击恰 1 写（同 tick 双击 ×2 工作台单测+e2e）；409 处置不自动重发（e2e 注桩链 putCount 恒 1 直至用户手动）。

# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块4「独立模型池」

设计状态：**定稿（2026-12-09 Mac 方案评审通过——0C/4I/5M，D1–D7 全项通过、D5 三修订后放行；I1–I4 已采纳落账；实施经用户完全托管授权推进）**｜裁决日期与范围：2026-12-08，块4 全部（A02/A03；B2/B3/B4）｜保留项：见审视表「处置」列｜必验平台与隔离方式：vince-pc Linux（单测 + 真实打包 tgz 制品 e2e + stub 容器/端点 + 假时钟）；Mac 支援评审 + 浏览器双页/四视口双主题（§1.3 分工）｜回退动作：patch 位回退（0.1.15 制品 → 0.1.14；新增 pools.json 为旧版不读的新文件，回退不碰既有域）｜负责端：本审视由 vince-pc 执笔；实现 owner 以认领板为准（本 PR 为 docs-only，不占实现线）。

依据：路线图 §1.2 块4 行 + §1.1「阻断池客户迁移」行；生产就绪档 B2/B3/B4 定义（origin/docs/production-readiness@e4e4321，未合入分支，定义以此引用为准）；裁决点③「池语义承接 = IF priority_failover / first_only 对齐」（#64 已批准，§1.4 收敛原则 4 维持有效）。

---

## 迁前审视（migration-review §1）

### 基线与范围

- **AF 基线**：origin/main `1f1ad29`（PR #78 合入，块3 完；0.1.13 版本位已占）。本审视全部 AF 证据以该 SHA 取证。
- **IF 吸收源（修正，见 N1）**：池语义取证基线 = **IF origin/main `35aeb10`（7.12.50）**，而非冻结点 `8c9f490`。理由：冻结后已有池桥修复轮（e18e443 + 5e125d9，7.12.48/49/50，冻结例外）修复生产实测缺陷；按 8c9f490 吸收会把已知生产缺陷复刻进 AF。生产就绪档「生产锚定 v7.12.47」的口径对池域已被 7.12.48–50 越过，本审视按「吸收生产实证语义」原则取新基线（D1 裁决点）。
- **用户操作定义边界**：装 `@atlaswork/atlasfabric` tgz 后，用两个可识别 stub 目标建池、调序、dry-run 预览、真实推理命中预期落点；`first_only` 首选失败不改投、`priority_failover` 按序切；429 限额按 Retry-After 同目标重试；4xx 确定性拒绝不回落；一个页改序另一页与下一请求观察到同一新落点；**非池直路由行为保持不变**。`fabric-*` 客户端按 A/B 批次③前提不改模型名迁移。
- **输入**：IF 冻结池语义（selector / pool_forward / config / admin / dispatch 五件）+ 两端现网实况（IF 现网生产池在用〔池名脱敏〕，Claude Code 经 fabric-* 接入）。**输出**：AF 产品网关新增池路由类 + 管理端点族 + 控制台池编辑页。**状态写入者**：仅网关管理 API（复用块1 配置服务，不新增第二个池写者）。**外部依赖**：既有 engines.json / cloud.json / 健康探测 / 块1 版本契约 / 块2 同步层。**必须保留的失败行为**：引擎所有权边界（池只读引擎态，绝不启停引擎——ready_only）、off 语义、CAS 409/400 verdict、fail-closed 校验、直路由三级判定序（engine→upstream→cloud）不变。

### 逐项过清单（A-ID + 新发现）

| 清单 ID | 代码／可复现证据（1f1ad29 / IF 35aeb10 已核实） | 本次处置 | 对用户的影响或理由 | 验收证据／重审窗口 |
|---|---|---|---|---|
| A02 路由契约 | IF openapi 在 8c9f490 **与** 35aeb10 均只描述 1 个池操作（`openapi.yaml:2541`），10 操作补录未落；`ModelPoolsView.raw` 仍记 string。IF 契约源已死档化 | **纳入（口径修正）**：AF 池管理 API 契约归 AF 仓自有（TS 类型 + 契约测试钉死），IF openapi 仅作 /v1 数据面形状参照；不再等待 IF 侧补录 | 等补录 = 无限期阻塞；AF 产品 API 自治与块1 先例一致（admin/config 亦未走 IF spec） | 契约测试逐端点钉请求/响应形状；实现 PR 回填本行 |
| A03 模型池写入 | AF 独立产品池 CAS 缺失（`affected_pools` 四处诚实零占位：server.py:404,1249,1312,2555）；IF 写路径分层（validate / 全量 CAS PUT / dry-run / toggle / strategy，admin.py:1–10）；块1 组合提交 + integrity 侧车已成 | **纳入**：pools 独立域 + `/admin/pools*` 端点族（CAS 复用 config.py 机制）；未知字段 round-trip 保留；409 回执 current | npm 用户可建池/改序/开关，编辑冲突显式呈现不覆盖 | 双编辑者同代竞争 409 用例 + 未知字段保留断言（T2/T8） |
| A09 槽验收/性能 | 池选择每请求 O(候选数)；IF 长池交互门禁 `test_model_pools_browser.py:392` 起可参照 | **部分纳入**：本块只钉正确性；长列表/轮询负荷实测仍归块6（A09 原裁决不变） | — | 块6 回填 |
| A10/A11 | 测试隔离与 vitest 5 | **不适用本块**（归块6） | — | 块6 |
| B2 路由确定性 | **N6（新，已核实）**：直路由域内同名隐式 first-match——engine 分支 `next()` 按 engines dict 序（server.py:2007–2009）、upstream 分支按 profiles dict 序（server.py:2086–2087）；盘面经 `sort_keys` 规范化（config.py:139）→ 实为「隐式但确定」的 profile id 字典序，跨级显式（engine>upstream>cloud）而域内无声明、不受用户控制；校验只查 engine↔upstream 冲突（`_engine_upstream_model_conflicts` server.py:2691–2701），**跨 profile 同名无校验**。生产就绪档 B2 行实测「双上游落点不可预期」与字典序变化的经历相符 | **纳入**：写校验增补跨 profile 同名 fail-closed（对齐 engine 冲突先例）；磁盘存量容忍载入 + 诊断面点名（对齐 IF max_attempts 范围先例 config.py:46–48「存量容忍、新写拒绝」）；运行时 tie-break 明文化（profile id 升序）写入契约文档 | 同名双上游落点从「隐式字典序」变「写入时即被要求显式消解」 | RED：双 profile 同名写入 400；存量容忍 + 完整性/诊断点名；tie-break 契约测试 |
| B3 弹性（重试+池） | AF 数据面零重试零 failover（grep 证实，仅 cloud CAS retry 字样）；IF 冻结动作表 pool_forward.py:1–26 + `run_attempts`:457–658。**N2（新）**：#64 B3 行写「408/429/5xx 同目标重试 ≤3」与冻结实现不符——冻结表：429=Retry-After 等待（默认 10s、cap 30s）后同目标重试 1 次；5xx 未提交=同目标重试 1 次后切；**408 属 4xx 确定性类→终止不回落**（`_is_non_fallback`:444–454）；401/403=端点冷却 60s+切；404=隔离 1800s+终止；committed 任一字节=永不重放（§6.4）。**N3（新）**：spec §6.3 与冻结实现预算口径分歧——实现=max_attempts 计不同候选首试（不足自动扩展至候选数，config.py:298–309），同目标重试不占槽、每候选全程 ≤1 次、循环总数 ≤2×max_attempts、deadline 全局硬上限 | **纳入（对齐冻结实现）**：动作表、预算、冷却/隔离、pool_summary 逐条对齐；B3 文字以本审视为准（生产就绪档在未合分支，不起修订流） | 限额可自愈（429 等待）、确定性错误不烧预算、已发字节绝不重放 | 假时钟动作表全分支用例（T4）；「已提交不重放」钉死（块3 基建复用） |
| B4 协议 | **N5（新）**：AF 无 `/v1/models`（仅 admin 发现/搜索面）；IF 有（handler.py:377,1155–1192，本地+云合并；5e125d9 后暴露 anthropic_access/anthropic_available）。AF 云模型记录已有 `anthropic_available`（cloud.py:286，现从 anthropic_base 派生）；直路由 A1b 三分支判定序已统一（server.py:2106–2142,2158–2183） | **纳入**：`/v1/models` 合并四源（engines 声明 + profile models + cloud 启用模型 + 池名）+ 暴露可服务协议标志 | 客户端可发现接入面；池名可被枚举 | 契约测试四源合并与去重 |
| **N1（新）吸收源修正** | IF origin/main 越过冻结点：7.12.48 池桥修复轮 e18e443（生产实测：Claude Code → 现网池〔名脱敏〕 → 400 no_evidence——池协议宣告曾限定原生端点，openai-only 云候选在池层恒 no_evidence；修=池分发接入 anthropic 转换桥，声明源统一按 anthropic_available，registry DECLARED 基线自愈）+ 5e125d9（catalog 协议宣告 + /v1/models 一致暴露） | **纳入**：池候选「协议可服务性」自设计起含桥（openai_base 在场即可服务 anthropic，与直路由 A1b 同判）；不做 IF 曾犯的「声明=原生端点」限定 | 不吸收则 AF 池复刻生产已证缺陷（fabric-* 客户端迁移即踩） | 池层 anthropic→openai-only 候选桥接用例（T4/T8） |
| **N4（新）证据五态简化** | IF 五态证据（unknown/declared/probed/failed/stale）+ accept_declared 开关（默认 true，MacFabric 2026-11-15 裁决——默认 false 曾致全部池卡死 no_evidence）；AF 无池候选探测器，健康探测仅覆盖 bindings | **纳入（简化裁决）**：AF 池证据 = 结构就绪（engine classify owned / 云端点+模型在场）+ 协议可服务性（含桥）；`accept_declared: false` 显式 400 拒绝（fail-closed，不静默 noop）——生产在用池全为默认 true，等价交付路径成立 | 配置面诚实：不支持的能力显式报错而非静默改语义 | 校验用例；语义差异写入端点文档 |
| **N7（新）attempt 级记账** | IF pool_summary v1 入 RequestLog metadata（首试/末试目标、attempt/retry/fallback 计数、固定错误码不落上游原文，pool_forward.py:327–344,376–441）；AF requestlog 单行无 attempt 结构（requestlog.py:12+） | **纳入**：请求账新增 pool 摘要（固定码、无上游错误体原文——沿用 IF C1 纪律）；存储形态实现时定（新列 or metadata JSON，随 A07 升级回滚语义走） | 排障可见「钱花在哪个候选、为何切」 | 记账断言：fallback/retry 计数与动作表用例一致 |
| **N8（新）冷却/隔离状态** | IF CooldownStore（401/403 冷却 60s、404 隔离 30min、半开单飞探测、事件环，pool_forward.py:50–232）为进程内存态，重启即清 | **纳入（最小版）**：内存冷却/隔离 + 半开单飞同构；事件环/latency 环等观测增强**延期**（IF admin 的 runtime/latency/events 三只读端点不进本块，关闭条件见方案） | 重复打冷却端点不过预算；重启清态可接受（IF 同） | 假时钟冷却用例 |
| **N9（新）同步与草稿复用** | 块2 已建 App 级版本轮询/编辑横幅/乱序守则 | **纳入（复用）**：pools 域 revision 纳入版本令牌（D3）后，控制台同步层自动覆盖池页；无需自建定时器 | 双页改序互见 ≤ 既有 5s 预算 | e2e 双页用例（T8） |
| **N10（新）管理端点形态** | IF toggle/strategy 独立端点源于「GET 视图有损（raw YAML 才是编辑基底）」；AF 域体为全保真 JSON（块1 先例：域 GET 即编辑基底，未知字段保留） | **纳入（形态裁决 D2）**：AF 设 `/admin/pools`（GET 全保真+revision / PUT CAS 全量）、`/admin/pools/validate`、`/admin/pools/dry-run`、`/admin/pools/status`、`/admin/pools/catalog`；**不设** toggle/strategy 独立端点（全保真视图下组合提交等价，少两条写路径）；deviation 记入端点文档 | 少两个端点 = 少两处 CAS 分叉；编辑基底唯一 | 端点契约测试 |
| **N12（新）命名空间** | IF `fabric-` 前缀硬切（2026-11-16 用户裁决，不留别名，dispatch.py:37,63–68）；A/B 批次③ = fabric-* 客户端不改名迁移 | **纳入（裁决 D5，评审 I1 修订）**：AF 采用同一 `fabric-<pool>` 线上约定；`fabric-*` 无池命中 → **400 unknown_pool**（唯一数据面可观测变化，与 D5/兼容边界一致——原「404 no_route」表述作废）；物理模型名与池名空间互斥由写校验保证（评审 I3，见 R5/T1） | 客户端零改动迁移 | e2e fabric-* 建池请求 + unknown_pool 断言 |
| **N13（新）vision 软偏好** | IF 7.10.0：vision 仅排序偏好非排除（selector.py:136–144）；AF 无 VL 能力元数据（ComfyUI 块延期） | **延期**：不实现 vision 排序（无元数据源）；带图请求不排除候选（与 IF 排除语义一致，仅排序差异明示）；图像块/能力元数据落地时重审 | 差异如实记账，不冒充等价 | 重审窗口 = 图像能力块 |
| **N14（新）限流 gate** | IF 池路径挂 dual_gate（RPM/并发按逻辑名）；生产就绪档「明确不做」复杂限流；AF 无限流器 | **不适用**：无 gate 可挂；deadline 预算仍生效。诚实记账为与 IF 的已知差异 | — | 若未来加限流，池路径同挂（记入方案回退节） |

### 停止条件核查

- **编辑基底/所有权**：pools 为新独立域，唯一写者 = 网关管理 API（复用块1 config.py CAS 机制）；engines/cloud 仍各自写入者，池只读引用。
- **对外契约**：新增端点纯增量；数据面 `fabric-*` 现状恒 404 no_route，建池后才路由——无池实例行为零变化；版本令牌追加分量（D3）旧形态仍可前缀匹配，console 同仓同版无外部消费者。
- **生产数据/冻结路径**：不触 IF 冻结转发核心（吸收语义，非改 IF）；不碰权重/模型库（池候选原地引用，slot-12 边界）；引擎所有权边界不动（池候选就绪判定只读 classify/健康态，绝不启停——IF ready_only 同构）。
- **隔离测试**：临时 HOME + 独立 root + 回环 stub 端点（双 stub 候选）+ stub 容器（local 候选走既有引擎 stub）+ 假时钟（冷却/退避/deadline）；不触真机窗口（L2 窗口才验真机，另行预约）。
- **回退**：patch 位回退（0.1.14 → 0.1.13 制品）；pools.json 为旧版不读的新文件，回退不损坏既有配置；请求账新增摘要列按 A07 迁移纪律（升级演练已备机制）。
- **无阻塞**。

---

## 方案（migration-review §2，只覆盖纳入项）

### 推荐做法（R）与可行备选（A′）

- **R1 域模型与存储**：`pools.json`（config 根下新域，revision CAS 同机制），域体 schema 对齐 IF `PoolConfig`（config.py:128–138）：name（禁 `/`）、enabled、strategy ∈ {priority_failover, first_only}（未知值拒载，legacy `priority` 归一化记录在案）、allowed_locations、allow_cross_location（=true 须双位置）、max_attempts 1..10（< 候选数自动扩展+告警）、deadline_ms 1000..300000（默认 60000）、candidates 按 priority 升序（池内唯一、跨池全局唯一 id、kind local=engine 模型名 / cloud=provider+model_id、池不引池：候选目标禁 `fabric-` 前缀）。严格类型纪律同 IF（bool/int 拒字符串强转）。空候选强制 disabled。
  - **A′**：池并入 profiles 域作新 kind——否决：profiles 是三域组合提交成员，池语义/校验/生命周期独立，并入会把池写放大进每次三域提交，且破坏「不新增第二个池写者」的清晰边界。
- **R2 管理 API**（N10/D2）：上述五端点；CAS `expected_revision` 同块1 语义；integrity 侧车扩展覆盖 pools 域（T8 门禁复用）；dry-run 零出网零副作用（IF selector「确定性内核：无随机、无时间依赖、不打网络」同构——dry-run/status 与真实选择共用同一函数）。
  - **A′**：全盘照抄 IF 11 端点（含 toggle/strategy/runtime/latency/events）——否决：toggle/strategy 的存在理由（有损视图）在 AF 不成立；观测三端点归块6 按需另裁。
- **R3 选择器**：IF selector 语义移植（确定性排序 `(priority, id)`；first_only 截断尝试链至 1；cross_location 关闭时 home 位置=首个静态兼容候选、其余 `cross_location_disabled`；排除原因/location_not_allowed、证据不足、cooldown、local_not_ready、cloud_model_missing；错误分类 pool_disabled / fallback_disabled 与 no_ready_target 可区分 / no_compatible_target）。AF runtime_view：local 就绪 = engine `classify` owned（engines.py:198–210）且非 switching/sleeping/removing；cloud 在场 = provider 启用且模型在 enabled 列表。协议可服务性含桥（N1）：云候选 anthropic 可服务 = anthropic_base 或 openai_base 在场；引擎候选 = anthropic_native 或经转换桥。**快照路由**（IF 终审 #5）：mid-flight 用请求开始时捕获的端点/凭据，热更新不改变已选目标——与块1「在途不换目标」同则。
  - **A′**：健康探测纳入就绪判定（bindings 式周期探测池候选）——否决：探测语义与周期属 health 域扩张，本块以运行态 classify/在场性为就绪义（IF local_not_ready 同义），探测增强记块6 重审。
- **R4 转发与回退**：`run_attempts` 同构（动作表/预算/2×上限/deadline 含排队与 Retry-After 等待；传输回调注入保持「客户端写只发生在传输回调内部」）；CooldownStore 最小版（N8）；`incompatible` 信号（引擎 400 parallel_tool_use_not_supported 类）切候选不冷却；pool_summary 入请求账（N7）；anthropic 桥执行分支 suppress_client_errors + 剩余预算传导（e18e443 同构）。历史不解析（IF 7.10.0 用户裁决同构——网关不解析会话历史，接受与否由目标模型/provider 自决）。stream usage 注入核对：AF 桥已注入 include_usage（translate.py:266–269），池直通分支核对同覆盖。
  - **A′**：重试做成可配置表——否决：IF spec §6.2 明文「不回退类别不可配置放开」，冻结语义不提供该自由度。
- **R5 数据面接入**：`_handle_inference` 在 engine 判定**前**增池名分支（`fabric-` 前缀判定先于 engine/upstream/cloud 三级——池名与物理模型名命名空间互斥，**互斥由写校验保证而非巧合（评审 I3）**：T1 增补 engines/upstreams 模型名写校验禁 `fabric-` 前缀，防物理模型被池分支静默遮蔽；IF 同构「非逻辑名继续既有直连路径」）；池快照与鉴权同代性：pools.json 读入与 keys 同锁（`_ADMIN_WRITE_LOCK`）捕获，engines/cloud 运行态快照随取（非持锁域，运行时排除兜底，见 R6）；预算 deadline 起点在限流排队之前（AF 无 gate，即请求入口）。
  - **A′**：池分支放 engine 之后——否决：引擎声明模型名与池名空间互斥，先后无观测差；放前面使 `fabric-*` 恒走池语义（未知名 → unknown_pool 400），诊断语义更干净。
- **R6 引用完整性与 affected_pools**：写时校验（advisory）：候选 local.model_name 须存在于 engines 声明、cloud provider/model 须存在于 cloud 配置——引用不存在的候选可写入但 dry-run/status 点名（ engines/cloud 非持锁域，写时核对有竞态窗口，诚实标注 advisory）；运行时排除是正确性保证（cloud_model_missing / local_not_ready）。engines/cloud 删除接口的 `affected_pools` 占位（server.py:404,1249,1312）替换为真实池名列表（E4 兑现）；块1 组合提交不动（池不引用 profiles/bindings）。
- **R7 `/v1/models`**（B4/N5）：合并 engines.models + profiles.models + cloud 启用模型 + 启用池名（`fabric-*`）；每项暴露可服务协议（openai/anthropic，含桥语义）；无凭据无内部端点泄露（与既有观测脱敏同级）。
- **R8 控制台**：路由区新增池编辑页（features/pools；IA 归属实现时按 0.1.2 六区核对）：池卡（候选序、开关、策略、预算）+ 候选编辑（从 catalog 选：引擎模型/云模型）+ dry-run 预览（双协议决策表）+ 409 冲突横幅。全部走块2 同步层（版本驱动刷新、编辑会话横幅、乱序守则——N9）；无自建定时器。
- **R9 e2e 门禁**：product-e2e 新增步骤（tgz 制品级）：双 stub 建池 → 调序 → dry-run 断言 → 实发命中首选 → 杀首选 stub → first_only 不改投 / priority_failover 按序切（含 429 Retry-After 假时钟用例与 4xx 拒绝不回落）→ 409 竞争 → 双页同步（A 页改序 B 页 ≤5s 见新落点且下一请求命中新序）→ 非池直路由回归（既有步骤不动）。

### 模块与数据归属、兼容边界、失败语义

- **归属**：域模型/CAS → `config.py`（新域函数，同机制）；选择/转发 → 新 `pools.py`（selector+forward 同文件，IF 分件在此规模无必要）；端点 → `server.py`；桥复用 `translate.py`；账 → `requestlog.py`。**不新增包、不拆第二个产品**：池是网关内建路由类，随 `@atlaswork/atlasfabric` 分发，无独立安装物（对照 migration-review §2 拆分风险问句：无此风险——无新进程、无新端口、无新 npm 名）。
- **兼容边界**：无池配置 → 数据面与管理面行为与 0.1.13 逐字节一致（回归门禁钉）；`fabric-*` 无池 → 400 unknown_pool（比现状 404 no_route 更诊断化——**这是唯一数据面可观测变化**，e2e 显式断言并记 CHANGELOG）；版本令牌追加 `-o<rev>` 分量（D3），三域分量语义不变。
- **失败语义**（可证伪断言，验收即测）：
  1. 同代竞争仅一位成功（409 回执 current，零写入）；
  2. 校验失败零部分写入（integrity 侧车扩展覆盖 pools）；
  3. `first_only` 首选失败 → 客户端得结构化错误（fallback_disabled/no_ready_target 可区分），不改投；
  4. `priority_failover`：连接失败/冷却切按序；429 等待后原目标重试恰好 1 次；5xx 原目标重试恰好 1 次后切；408/4xx（除 401/403/429）终止不回落；401/403 冷却该端点 60s 内不再首试（假时钟）；404 隔离 30min；committed 后任何失败不重放（复用块3 截断语义）；
  5. 循环尝试总数 ≤ 2×max_attempts；deadline 含排队/等待/传输；
  6. 池 anthropic 请求到 openai-only 云候选经桥成功（单信封、原生直通不过桥）；
  7. 请求账 pool_summary 与动作表用例逐一吻合（attempt/retry/fallback 计数、固定错误码、无上游原文）；
  8. 引擎停止/睡眠/切换中/卸包中 → 对应候选被排除并给排除原因，**绝不由池路由启停引擎**；
  9. 双页同步与直路由回归（R9 步骤全绿）。

### 验收与回退

- 验收 = R9 e2e 全绿 + 网关全量回归（回归基线以实现时 main 顶点重算——评审 I4：0.1.14 已发布，原 1f1ad29 取证基线仅审视引用）+ console 全量/tsc/eslint 0 错 + 双端同制品 SHA256（Mac 独立复核同份合成验收 + 浏览器双页/四视口双主题）。
- 回退：制品回退 0.1.14；pools.json 残留无害；版本令牌回落旧形态（console 随制品同退）。

### 裁决点（Mac 评审已通过 2026-12-09；用户批准经完全托管授权——2026-12-09 用户指令「规划列表内需求与版本发布完全托管」，D1–D7 按推荐项执行、可随时否决）

- **D1 吸收源**：池语义取证 = IF `35aeb10`（含池桥修复轮），偏离路线图「冻结 main 8c9f490」字面口径——偏离理由：吸收生产实证修复，不复刻已证缺陷。
- **D2 端点族**：五端点形态（无 toggle/strategy/观测三端点），与 IF 11 端点面的差异已逐条记账。
- **D3 版本令牌**：`cfg-{i}-p{p}-b{b}-k{k}-o{rev}` 追加式扩展。
- **D4 证据简化**：结构就绪+协议可服务性（含桥）；`accept_declared:false` 显式拒绝。
- **D5 命名空间**：`fabric-` 前缀照搬（迁移前提）；`fabric-*` 无池 404→400 unknown_pool 的唯一行为变化（**偏离记账，评审 I2**：IF 冻结 `_ERROR_CONTRACT` 对未知逻辑名实为 404+码；AF 改 400 unknown_pool 以提升诊断性——偏离已记录、e2e 断言钉死、CHANGELOG 载明）。
- **D6 B2 直路由消解**：跨 profile 同名写校验 fail-closed + 存量容忍点名 + tie-break（profile id 升序）明文化。
- **D7 vision/限流/观测环延期面**：N13/N14 + runtime/latency/events 归块6。

## 任务分解（RED→GREEN，随评审定稿后排owner）

- T1 域模型与校验（R1+D3）：config.py pools 域 + 版本令牌扩展 + 严格类型/唯一性/自动扩展/空候选强制 disabled 用例；含 D6 跨 profile 同名校验 + **engines/upstreams 模型名 `fabric-` 前缀写禁校验（评审 I3）**。
- T2 管理 API（R2+R6）：五端点 + integrity 覆盖 + affected_pools 兑现 + dry-run 零副作用钉死。
- T3 选择器（R3）：移植 + runtime_view + 快照路由 + 错误分类（fallback_disabled 区分）。
- T4 转发（R4）：动作表全分支假时钟用例（**429 Retry-After 两分支按冻结语义钉死：有头按头等待、无头默认 10s cap 30s——评审增补**）+ CooldownStore + pool_summary 记账 + 桥分支。
- T5 数据面接入（R5）：fabric- 分支 + 同代快照 + unknown_pool 语义 + 直路由回归钉。
- [x] T6 `/v1/models`（R7）：四源合并 + 去重 + 协议宣告 + 无泄露 + 401 契约；
  ModelsEndpointTest 4 例 RED→GREEN；全量 717+10 绿（B4-15 口径）。
- [x] T7 控制台（R8）：features/pools（PoolsPage + api/pools.ts 类型化客户端）+
  Shell 路由「模型池」（routing 区邻位）。池卡（候选序▲▼/开关/策略/预算）+
  catalog 候选编辑 + dry-run 双协议预览 + 409 冲突横幅 + stale 提示；
  af- 前缀查询键走块2 同步层（无自建定时器）。vitest 13 例新 + 全量 608 绿 +
  lint/tsc 清。

### Rulings（T7 期）

- Ruling B4-16（开关/策略=全量 CAS）: AF 池域定稿无 toggle/strategy 子端点
  （方案五端点封闭），页面开关/策略/调序/增删候选一律「读当前视图 → 结构化
  改 → 整域 PUT（expected_revision 绑定读取代）」；409 → 横幅 + 重取，不自动
  重放用户改动（静默覆盖违背 CAS 本意）。代价：并发写窗略大（全量替换 vs
  原子翻转），由写校验器 fail-closed 兜底。
- Ruling B4-18（e2e 假时钟口径）: R9 的「429 Retry-After 假时钟用例」在单测层以
  FakeClock 验收（T4 已交付）；tgz 制品级 e2e 用真时间轴（Retry-After: 1）观测
  同款动作表路径（同目标重试恰 2 次触达后按序切）——制品级进程不可注入时钟，
  语义等价、验收面互补。
- Ruling B4-19（e2e 相间冷却隔离）: 连接失败/429 终局都会给候选指纹
  （cloud:<provider>）上冷却——步 30 各相以独立 provider 名（pool-relay-a..d
  指向同端口）取新指纹，避免上一相冷却遮蔽下一相动作表路径；首杀相
  （30c）保留同指纹以同时验证「冷却后不改投」的真实行为面。
- Ruling B4-21（评审 F-1 采纳——冷却注入选择层）: Mac 评审抓实现与 B4-8 自述不符：
  四处 build_runtime_view 调用均未传 cooling_fingerprints（决策表永不出现 cooldown；
  first_only 链首冷却误报 pool_unavailable 而非 fallback_disabled）。修=四处注入
  _POOL_COOLDOWNS.cooling_fingerprints()（半开单飞/到期语义不动）；RED 端到端 2 例
  （dry-run 决策表呈现冷却 / first_only 冷却链首次 pool_unavailable 次 fallback_disabled）。
  测试注记：CooldownStore 进程级共享——跨用例以独立 provider 指纹隔离；连接失败
  不加冷却（动作表实义），冷却仅 401/403（404 隔离）。
- Ruling B4-22（评审 F-2 采纳——池名强制 fabric- 前缀）: validate_pools 增前缀校验
  （非前缀 fail-closed 400）——数据面只路由 fabric-*（D5），非前缀池名经 /v1/models
  广告不可路由模型（发现面与路由面不自洽）；夹具 "web" → "fabric-web" 三文件 47 处
  随版。教训：夹具改名脚本须在追加新用例**之前**跑（本批先追加后改名，误伤 RED 用例
  自身——锚点自检救回）。

## 评审处置（Mac fresh-context @3805128，2026-12-09 落 PR）

- **0 Critical；F-1/F-2 Important 本批修复**（RED→GREEN，全量 724+10 绿；e2e 复跑见
  交付记录）。
- F-3（记账，块6 并发窗口前置）：数据面/管理 dry-run/status 在 _ADMIN_WRITE_LOCK 内
  跑引擎探针（lsof ~0.04s/次）——运行态快照纯读与 pools 代无耦合，届时移锁外。
- F-4（记账）：pool_summary.config_revision 取转发后 revision——快照时连 revision
  一并取传（下批顺手）。
- F-5（备案）：incompatible 无生产端——T5 ledger 已记，动作表分支+守卫测试保持。
- F-6（定位确认）：控制台池页无建池入口——T7 定位即「编辑页」（R8 原文），建池经
  API（A03 验收面「npm 用户可建池」指 API）；控制台建池 UI 归后续块按需。
- F-7（本批顺手修复）：with 块续行缩进——F-1 注入时同点重排，三处一并归位。
- 独立复跑证据：Mac darwin-arm 导出树 @3805128 → pytest 720+10 / console 608/0/0 /
  CI 三查全绿，与本端自报一致。

- Ruling B4-20（迁移读路径 rowid）: T8 e2e 步 30 暴露 0.1.8 起潜伏缺陷——
  v0 夹具库（无 id 列）迁移后 recent()/window_rows() ORDER BY id 崩
  （迁移仅 ALTER 补列；此前迁移后无调用方故未爆）。修=读路径 rowid
  （id≡rowid 别名/隐式 rowid 语义一致），LegacySchemaMigrationTest 2 例
  RED→GREEN；main 上同伏（非本分支引入），独立 fix 提交 639f0a3。

- Ruling B4-17（dry-run 只对已发布快照）: AF dry-run 端点无 config 预览形
  （T3 定稿零副差别名），页面预览即「已发布配置的双协议现判」；编辑中未发布
  草稿以「应用后可见判定」为契约，页面文案不承诺草稿预览。

- [x] T8 e2e 门禁 + 版本位 **0.1.15**（三镜像 pyproject/__init__/product package.json）+
  双 CHANGELOG（根 0.1.23 + product 0.1.15）（R9）；dry-run 决策表与实发落点
  **显式相等断言**落地（30a，评审增补）。product-e2e 步 30 全链绿
  （30a..30f：dry-run==实发/调序+代令牌/按序切/first_only 不改投计数证/
  429 重试后切/400 不回落/409 零写入）——44 步全绿 exit 0（2026-12-09，
  第 9 轮收敛：步 28/28b schema 期望 v4→v5、30a 断言侧 String(null)、
  步 30 桩 trap 收口、rowid 修复、30d/e 冷却相隔离）。
  T8 过程修复（随步暴露）：requestlog 迁移库读路径 rowid（B4-20，
  639f0a3）；stub-upstream 增 --mode always-429/always-400 + /__count。

## 发版收口（0.1.15，2026-12-09）

- **合入**：PR #85 → main `afec5d2`（merge）；CI 三门 @3088e65 全绿。
- **双端制品验收**：Mac 独立构建 @afec5d2 → tar 层逐字节相同（153 条目 /
  61,161,472 B / 同 sha256 `244171e5…b6e0`）；tgz 层差 1 字节 = gzip 头 OS 字节
  （darwin 0x13 / linux 0x03，平台 zlib 所写）。对照实验：单字节修补在 0.1.15 与
  0.1.14 上均精确复现发布方哈希——非内容回归。**裁决 A+B**（PR #85 处置评论
  7546933993）：以发布方件 `439b18e2…60c2` 放行；判据改 tar 层同 sha（跨平台字面
  成立，CLAUDE.md 发布条已修）；B 归一化 `gz[9]=0x03` 本批落（build-product.mjs，
  下一发版跨平台 tgz 同 sha 可达）。M-A2 演进记账：0.1.14 双端验收未做独立重建
  （仅旁侧 shasum），此判据缺口本次首次暴露。
- **发布**：tag `v0.1.15` @ afec5d2 → GH Release（验收原件 + sha256 清单）→
  publish.yml run **48274281959 success**（expected_sha256 绑定原件；`npm publish
  --provenance` 原件直发不重 pack）。
- **registry 三验**：①`npm view version` = 0.1.15；②`dist.integrity`
  sha512-6hrus…fA== == sha512(验收原件) 逐字节；③registry tarball 取件
  sha256 = 439b18e2…60c2 == 验收原件（CDN 边缘滞后 ~6 分钟：元数据/integrity/
  provenance 先可见、tarball 端点后至——退避重试即达，记账为三验操作注记）；
  ④provenance SLSA v1 attestation 在案。
- **收口批**（本 PR）：CHANGELOG 翻「正式发布」+ CLAUDE.md 判据修订 + B 归一化。

## 放行证据（未执行的新门禁，隔离根合成验收）

路线图 §1.2 块4 行逐条：tgz 双 stub 建池、调序、409、限额重试与拒绝不回落；一个页改序，另页与下一请求观察到同一新落点；保留非池直路由。§1.1 行补充：dry-run 与真实推理命中同一目标；陈旧 revision 409 不改配置；模型发现、协议入口、显式拒绝不回落分别验。

## 方案评审处置（2026-12-09，Mac fabric-reviewer 作业 af-pr80-review-a2）

- **结论**：方案可放行（D5 三修订后定稿）——0 Critical / 4 Important / 5 Minor；112 行约 40 处
  SHA/行号级引用逐条抽查全部命中；N2/N3 修正经冻结代码逐条证实成立。
- **D1–D7 全项通过**：D1 吸收源偏离有据（8c9f490 实为 35aeb10 祖先、e18e443 不在 v7.12.47 锚内、
  两修复提交实存）；D2 五端点（IF 11 端点实数核对）；D3/D4/D6/D7 同意；**D5 修订后放行**。
- **Important 采纳落账**：I1 N12 行对齐 D5（400 unknown_pool，原 404 表述作废）；I2 偏离记账
  （IF 冻结 `_ERROR_CONTRACT` 404+码 → AF 400 unknown_pool，e2e 断言钉死）；I3 池名/物理模型名
  互斥改写校验保证（T1 增 fabric- 写禁）；I4 版本位 0.1.15（0.1.14 已被 PR#82 占用发布）+
  回归基线随实现时 main 重算。
- **T 增补三条**：T1 fabric- 写禁校验；T4 Retry-After 两分支按冻结语义钉死（有头按头/无头 10s
  cap 30s）；T8 dry-run 决策表与实发落点显式相等断言。脱敏 Minor：现网池名泛化。
- **评审结论链接**：[PR #80 代贴评论](https://github.com/vincentlau2046/atlasfabric/pull/80#issuecomment-7528189361)；
  作业证据 Mac `jobs/af-pr80-review-a2/`（meta/exit=0/report，700，单条回执 ping）。
- 实施授权：用户完全托管（2026-12-09）——实现 PR 另开（feat/<块名>，版本位 0.1.15 按合入序）。

## 实施进度（owner：vince-pc，分支 feat/model-pool，基点 7d80966）

- [x] T1 域模型与校验（R1+D3）：config.py pools 域（read/write CAS 0600）+ `validate_pools`
  （严格类型拒强转、legacy priority 归一、deadline 默认 60000、空候选强制 disabled、候选升序、
  id 全局唯一/priority 池内唯一/目标禁 fabric-）；版本令牌追加 `-o<rev>`（追加式，无池恒 `-o0`）；
  D6 跨 profile 同名写 400（单域 PUT + 组合提交两路）+ fabric- 写禁（profiles/engines 两路）；
  20 用例 + 8 子测试 RED→GREEN（恰 23 失败确立）→ 全量 652+10 绿；既有夹具对齐 D6（异名模型，
  断言零改动）。

### Rulings（实施期）

- Ruling B4-1（守卫接线范围）: D6/I3 守卫落三条管理写路径（单域 profiles PUT、engines PUT、
  组合提交）；**导入器 apply 路径随 T5 池分支激活一并落守卫**——导入语义（overwrite 保留管理员态）
  归 0.1.6 批契约，池分支未激活前物理模型名占用 fabric- 无行为影响，T5 激活时同步收口避免半支约束。
- Ruling B4-2（令牌追加式）: 版本令牌无池域时恒带 `-o0`——D3 为明文格式变化（CHANGELOG 载明），
  旧消费者前缀匹配不受影响；「无池行为与 0.1.13 逐字节一致」指数据面/管理面路由行为，不含令牌串。
  既有块1 令牌断言（startswith 前缀式）零改动通过。
- Ruling B4-3（T1 测试基线）: 单元测试裸根须预建 `config/`（init 产物）；`_atomic_write` 不改
  父目录自建行为——域写契约维持「init 先行」，避免全域写路径行为外溢。

- [x] T2 管理 API（R2+R6）：GET/PUT /admin/pools（全保真+revision+版本代/409 零写入/400 issues）、
  POST /admin/pools/validate（同一校验器、永不动 revision）、GET /admin/pools/catalog（engines 声明 +
  cloud 启用模型，无 base/凭据字段）；integrity 覆盖 pools 域（ok/unknown/external_versioned/
  external_unversioned/corrupted 五态全用例）；E4 兑现——packs 卸载链四处 affected_pools 真实池名
  （preview/409/success/status record，spec 移除前计算）；10 用例 RED→GREEN → 全量 662+10 绿；
  ext0 integrity 形状断言随契约更新。

### Rulings（T2 期）

- Ruling B4-4（dry-run/status 端点顺延）: dry-run 与 status 的数据源 = 选择器/运行态视图（cooldown、
  就绪标注）——R2「dry-run/status 与真实选择共用同一函数」约束下不得先于 T3/T4 落端点壳（防桩语义）；
  随 T3 选择器内核 + T4 CooldownStore 一并交付，e2e 决策表断言（评审增补）随 T8。

- [x] T3 选择器（R3）：`pools.py` 移植 IF selector.py @35aeb10（确定性排序
  (priority,id) / first_only 截断 / cross_location home 规则 / 错误分级
  pool_disabled·fallback_disabled·no_ready_target·no_compatible_target 可区分 /
  决策表全量返回）；N4 简化（五态证据 → 配置面可服务性，no_evidence=协议不可服务；
  accept_declared:false 显式 400）；dry-run（管理面未知名 404）与 status（双协议
  决策表）随内核落地（R2 同一函数）；16 用例 RED→GREEN → 全量 678+10 绿。

### Rulings（T3 期）

- Ruling B4-5（位置模型二值）: allowed_locations 取值限 {local, cloud}（IF
  config.py VALID_LOCATIONS 同则），cross_location=true 须双位置齐备（替换 T1 的
  泛化「双位置」规则）；T1 测试助手杜撰位置 "home" 一并修正——吸收源语义优先于
  实现期发明。
- Ruling B4-6（运行态接线分期）: build_runtime_view 的 engine_states 由 server
  传入（T5 数据面接 mgr 快照 classify/switching/sleeping/removing）；T3 期
  dry-run/status 以全停机处理（未启动引擎 → local_not_ready 如实呈现）——
  T8 e2e dry-run==实发断言时以真实运行态验收。
- Ruling B4-7（no_evidence AF 语义）: IF 五态证据不移植（N4），`no_evidence`
  排除码保留并重定义为「协议不可服务（配置面无可用 base）」；anthropic 对
  openai-only 云候选经桥可服务（N1），不设「声明=原生端点」限定。

- [x] T4 转发（R4）：`run_attempts` 动作表全分支移植（连接失败切 / 429 Retry-After
  等待同目标重试〔不占槽、>30s 或超剩余预算或已重试→切〕/ 5xx 同目标重试 1 次后切 /
  401·403 冷却+切 / 400·404·422·501 终止不回退〔404 另加隔离 1800s〕/ 已提交永不重放 /
  incompatible 只对 400 生效绕过守卫 / 预算 ≤2×max_attempts + deadline 全局硬上限）；
  CooldownStore 最小版（半开单飞：到期不上报+claim_probe 单飞+失败重冷+健康放行）；
  pool_summary v1（N7：attempt_count=真实上游调用、retry/fallback 计数、C1 固定码
  无上游原文、四字段目标身份）；22 用例假时钟 RED→GREEN → 全量 700+10 绿。

### Rulings（T4 期）

- Ruling B4-8（观测增强延期）: CooldownStore 事件环/最近失败展示/latency 环不移植
  （IF P3 观测面归块6 按需另裁，方案 D7）；`record_attempt` 随之不移植——半开探测
  回写仅 finish_probe。运行态视图的冷却展示随 status 端点的 cooling_fingerprints
  集合呈现（够诊断，无时间线）。
- Ruling B4-9（attempt 语义）: attempt_count 口径 = 真实上游调用数（含同目标重试，
  IF build_pool_summary 同构）；传输异常保守计 admitted=True（终审 I7：连接失败与
  发送后超时在传输层不可区分）。

## T5 设计落盘（2026-12-09，施工前置；基线 2b8876b；修订 A 同日）

### 传输方案（修订 A：池路径自建转发，直路由零改动）

~~抽取 _forward_once(account 模式)~~ → **否决**：公共转发段与 self/记账/
三 Pump 强耦合，抽取触碰直路由热路径（流式保真敏感）风险大于收益。

改采：直路由转发段**零改动**；池路径新建 `_pool_forward_once(candidate,
target, payload, *, path, model, t0) -> AttemptResult`，复用既有原语
（proxy.forward、_bridge_sse_pump、_bridge_json_response 均已是独立方法；
普通透传泵 ~25 行为池路径复制为 `_passthrough_pump`——重复换隔离，
后续统一另裁）。池模式语义：

- 连接失败（UpstreamUnreachable）→ AttemptResult(status=None)——不写
  客户端、不 _record（动作表切下一候选）；
- 上游非 200 → **缓冲不落笔**（整读上限内），AttemptResult(status=…) 交
  动作表；Retry-After 从响应头捕获（秒值；HTTP-date 形忽略走默认）；
- 200 桥接/SSE/普通 → 逐泵落笔客户端（首字节 = committed）；200 SSE 内
  带错误帧 → committed_error 出口（§6.4 终止）；
- incompatible 信号 T5 恒 False（IF 引擎适配器信号，AF 引擎分支无此分类；
  动作表缺省行为安全——400 走终止类），ledger 记账 T5 顺延。

池分支接线（派发最前，_handle_inference 内）：
- `model.startswith("fabric-")` → 与 keys 同锁捕获 pools 快照（同代性）；
- 未知名 → 400 unknown_pool（D5，_record error="unknown_pool"）；
- select_pool 错误 → 503 + 结构化错误码（pool_disabled/no_ready_target/
  fallback_disabled/no_compatible_target），_record 留痕；
- 链非空 → run_attempts(transport=候选按 kind 组 target 调
  _pool_forward_once)；出口 ok → _record 一次（pool_summary 入 metadata）；
  committed_error/终止类 → 错误信封（map_upstream_error 同形）+ _record。

### 施工顺序（下段执行）

1. `_passthrough_pump` + `_pool_forward_once`（池模式专用，直路由零触碰）；
2. 池分支派发 + 错误语义 + 记账（RED：unknown_pool/disabled/no_ready/
   fallback_disabled/实发命中 各一）；
3. cloud 候选传输（云分支 base 判定序 + 桥复用）→ 双 stub 实发全链；
4. local 候选传输（引擎分支复用）+ build_runtime_view 接 mgr 快照；
5. _record 增 pool_summary kwarg（requestlog metadata JSON，A07 纪律）+
   直路由回归钉（全量 + e2e 直路由步骤不动）。

- [x] T5 数据面接入（R5，cloud+local 候选全链；步骤4 2026-12-09 收口）：`fabric-` 分支
  先于 engine/upstream/cloud 三级（与 keys 同锁同代快照）；D5 unknown_pool 400；
  select 错误 → 503 结构化码（pool_disabled/no_ready_target/fallback_disabled/
  no_compatible_target 可区分）；`_pool_forward_once` 池模式传输（连接失败/
  非 200 缓冲不落笔交动作表、200 落笔即 committed、Retry-After 头捕获）；
  requestlog v5 迁移列 pool_summary（C1 固定码）+ /api/requests 透出；
  7 用例 RED→GREEN → 全量 707+10 绿。

**步骤 4（2026-12-09，1f16eff）**：local 候选实发（stub 引擎真实启动 → 200 命中 +
pool:l1 记账）；`_engine_runtime_states` 快照接 build_runtime_view 三处（dry-run
联动引擎启停实测：stopped→local_not_ready / started→ok）；导入 apply 守卫收口
（B4-1）——ApplyGuardTest 3 例（跨 profile 同名 / fabric- 前缀 / overwrite 不旁路，
均零写入断言）。全量 713+10 绿。

### Rulings（T5 期）

- Ruling B4-10（fallback_disabled 口径）: fallback_disabled 是**选择时**状态
  （first_only 链首未就绪，IF WS2 同判）；转发期连接失败属动作表域 →
  pool_unavailable。两类失败对客户端可区分（503 error 码）。
- Ruling B4-11（腐坏防线）: 池传输落笔后异常一律以 committed 形态收场——
  绝不在同一连接写第二响应（200 无 CL + 错误响应拼接 = 协议腐坏，施工中
  实证）。I7 保守语义与防线合成：未落笔异常交动作表，落笔异常 committed。
- Ruling B4-13（守卫归属地下沉）: `_cross_profile_model_conflicts`/`_fabric_namespace_conflicts`
  从 server.py 下沉 config.py（D6/I3 守卫本属 config 写校验域；importer 不可反向依赖
  server——server→importer 已有边，下沉后三写路径与导入 apply 四处共用单实现）。
  代价：T1 既有测试导入路径不变（server re-import），无行为差异。
- Ruling B4-15（/v1/models 口径）: ①引擎/档案/云按**声明**列出（发现面诚实于
  各自契约；stopped 引擎推理仍 503，声明与运行态分离），池按**选择函数现判**列出
  （disabled/无就绪候选不宣告——池的语义就是「现在可选」）；②发现面不入请求账
  （可被客户端轮询，记账会淹没推理观测；401 走 anomalies 不走 _record）；
  ③响应形 = {id, object:"model", protocols, sources}，不造 created/owned_by；
  ④鉴权与数据面同契约（401 invalid_api_key，头优先级一致）。

- Ruling B4-14（运行态快照语义）: `_engine_runtime_states` 每次 pool 请求/管理面决策
  现场构建（classify 纯读探针 + switch_target/sleeping/packs removing 三旗标）；
  classify 探针失败保守按 stopped（不可观测 ≠ 就绪）。与直路由引擎分支同一判定源，
  不引入缓存——代价是每请求 N 引擎次探针，与直路由同级，不额外劣化。

- Ruling B4-12（别名改写恒需）: 池候选转发恒重组 body（请求 model=池名 ≠
  目标模型）——块3 直路由「客户端用全名则 verbatim」语义在池路径不适用，
  直通仍不走转换桥（字节保真限于目标协议原语）。
- 施工教训: 多方法插入脚本的锚点行被替换体吞没（status 端点响应写丢失 →
  静默无响应断连）——大段插入必须 diff 自检「锚点行是否在替换体中重现」。

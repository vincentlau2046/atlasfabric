# T1 冻结基线对标审计 — 配置分层 + 引擎生命周期（0.1.17 块6）

- 基线：IF 冻结 main `8c9f490`（池参照另注 `35aeb10` = v7.12.48，池域详表归 pools 审计员，本档只取其配置校验语义）。
- 被审：AF worktree `/tmp/af-b5b` = origin/main `1ce544e`（0.1.16 之后、0.1.17 冻结基线）。
- 方法：IF 侧全部经 `git -C <IF仓> show 8c9f490:<path>` 对象级只读取证（未 checkout/未建 worktree/未运行/未触端口）。
- 路径约定：IF 路径 = 仓根相对路径 `@8c9f490:行`；AF 路径 = `packages/product/gateway/atlasfabric_gateway/` 相对路径 `:行`。
- 判定口径：**等价**（语义一致，机制差异注明）/ **有意差异**（有明确裁决出处，逐条引用）/ **缺口→补**：**A** = 已实现但与基线语义不一致（0.1.17 闭合候选）；**B** = 基线有而 AF 完全没有（0.1.18+ 队列，F-3 边界）。
- 脱敏：本档不含真实模型名/价格/provider 组合/密钥；IF 侧样例一律以「本地引擎/云候选」泛称。

## 域 1 · 配置分层

**1.1 数据根解析与环境隔离 — 有意差异**
IF `inferfabric/config.py@8c9f490:40-47`：`IFF_STATE_DIR > MACFABRIC_STATE_DIR > ~/.inferfabric`（旧名兼容链）。AF `config.py:29-43`：`--root > ATLASFABRIC_HOME > ~/.atlasfabric`，docstring 显式声明 IF 系环境变量一律不参与解析。
理由：npm 产品换名换根是布局定稿（CLAUDE.md 布局节、completion §4）的有意边界；AF 另加全骨架 0700（`config.py:50-62`）为加固非背离。

**1.2 配置域模型（可携带⨝机器绑定⨝凭据 三域 vs 自述 YAML 单文件）— 有意差异**
IF `inferfabric/config.py@8c9f490:722-974`：models.d 每模型一 YAML 自述（mode/type/引擎块），无 CAS、无域拆分。AF `config.py:1-5,221-253`：profiles（可携带）⨝ bindings（机器绑定）分域、凭据只存 `secrets/<ref>` 0600、0.1.7 旧表自动拆分 `.bak` 回滚（`config.py:576-637`）。
理由：0.1.9 A1 分层裁决（`docs/sdd/2026-12-07-atlasfabric-0.1.9-config-layering/progress.md` Task 1 Rulings：未知字段 fail-closed、.bak 字节保真、崩溃窗口重切分），AF 结构性重设计而非逐点吸收。

**1.3 校验 fail-closed 面 — 等价（AF 超集）**
IF `inferfabric/config.py@8c9f490:752-756,776-782`：YAML name↔文件名不符 ValueError；extra_env 保护键（PATH/HOME 等）ConfigError；但空/坏 YAML 跳过仅告警（:741-749）。AF `config.py:81-88,65-79`：任何 config/*.json 损坏/形态非法 → 拒启动；health.json 未知字段拒读（`config.py:538-553`）；pools 严格类型拒 bool/字符串强转（`config.py:286-349`）。
理由：AF 把 IF 的部分 fail-closed 提升为全域 fail-closed，方向一致、更严；completion §1 审计行明示 fail-closed 校验是必须保留的失败行为。

**1.4 revision+digest CAS 与外部直改诊断 — 等价（AF 超集）**
IF `inferfabric/model_pool/registry.py@8c9f490:1-8,167-243`（语义参照）：expected_revision CAS + 临时文件原子写 + 三态热加载（True/None/False 保留上一好快照）+ 外部编辑 revision 拾取防回退。AF `config.py:111-121`（进程内锁+域 revision CAS+RevisionConflict 带当前值）、`config.py:124-204`（`.integrity.json` 写基线 + digest = 规范 JSON sha256，五态诊断 ok/unknown/external_versioned/external_unversioned/corrupted）。
理由：IF 池域 CAS 语义被吸收并推广到全部配置域；AF 增 digest 基线与「内容变 revision 未变=坏候选」诊断，无语义背离。

**1.5 重载语义（信号热重载 vs 提交即生效）— 有意差异**
IF `inferfabric/config_reloader.py@8c9f490:57-149`：SIGHUP 全量/SIGUSR1 仅模型、5s cooldown、分域失败清单如实返回、池重载最后执行（依赖序）。AF：无信号通道——profiles/bindings/keys/security/cloud 热生效（每请求同锁同代读，`config-domain-effect-matrix.md` 矩阵行）；health.json 构造时读一次且 `/api/status` 回执 `hot_reload:false`；engines 声明≠运行值（T7）。
理由：块1「配置提交及生效」定稿裁决（`docs/sdd/2026-12-08-config-commit-and-effect/progress.md` T2/T4/T6/T8 + 版本令牌 `cfg-<inst>-p-b-k`），以显式提交代替隐式信号，三态生效结果可区分——与 IF 的冷却式热重载为两套契约，属设计裁决。

**1.6 iff.yaml 运行时配置域（限流/日志保留）— 缺口 B**
IF `iff.yaml.example@8c9f490:1-36`：rate_limit（observe/reject、server_rpm、model_rpm_default、max_concurrent、timeout）+ access_log_jsonl + request_log_retention_days。AF：全仓无限流配置面（pools 的 429 处理只是上游动作表 `pools.py:421,551`）、无日志保留配置（grep 无 retention）。
理由：基线有而 AF 完全没有；B 类，0.1.18+ 队列（服务级限流属新能力块）。

**1.7 场景预设三层/tune overlay — 缺口 B**
IF `inferfabric/config.py@8c9f490:513-526,961-1050`：模型 YAML 内联 presets → scenarios.yaml 侧车（同名覆盖内联）→ active_scenarios.yaml 应用层 overlay（只设已知字段），config_hash 排除预设/应用层字段；`config_watcher.py@8c9f490:13-25`。AF：无任何对应物（引擎参数即声明全集，无预设/覆盖层）。
理由：基线有而 AF 完全没有；B 类（依赖 iff tune 工具链整体，外拆队列）。

**1.8 池名规则与跨档冲突检测 — 等价（核心规则）+ 三处有意收紧（均有裁决）**
- 等价核心：IF `inferfabric/model_pool/config.py@8c9f490:39,42,175-182,215,247-283`（VALID_LOCATIONS 二值 local/cloud、策略枚举 priority_failover|first_only、候选目标禁 `fabric-` 池名空间、池名禁 `/`、allowed_locations 越界拒、cross_location 须同时含 local+cloud、max_attempts 1..10 / deadline_ms 1000..300000 新写范围）↔ AF `config.py:291-423` validate_pools 逐条同构（含 `_POOL_LOCATIONS`、策略 legacy 归一、候选 id 跨池全局唯一 + priority 池内唯一为 AF 增严）。
- 有意差异 a（fabric- 前缀写面强制）：IF 写面不校验池名前缀（仅数据面约定 fabric-*）；AF `config.py:306-310` 写入强制 `fabric-` 起头——块4 评审 F-2（发现面/路由面自洽）。
- 有意差异 b（accept_declared）：IF `model_pool/config.py@8c9f490:254-258` 默认 true、可 false（五态证据机制 `model_pool/evidence.py`）；AF `config.py:342-346` `accept_declared=false` 显式 400 拒绝——N4 简化裁决（pool SDD :29、B4-7），证据五态不移植、不静默 noop。
- 有意差异 c（跨 profile 同名模型）：IF `inferfabric/manager.py@8c9f490:283-292` served_name 隐式 first-match 容忍；AF `config.py:795-823` 写入 fail-closed（D6：存量容忍点名 + tie-break 明文化；engines/物理模型名占 `fabric-` 空间同拒，I3）——pool SDD :26,96,B4-1,B4-13。

## 域 2 · 引擎生命周期

**2.1 GPU 三态与状态机 — 等价**
IF `inferfabric/state.py@8c9f490:34-99`（GPUMode idle/exclusive/shared + validate_transition 表 + ServiceState SWITCHING/HEALTHY/IDLE/ERROR）；gpu_mode 由 active_services 实时推导（:219-244）。AF `engines.py:563-592` derive_gpu_mode：三态只从 classify owned 派生、不引入第四态、外部占用 external_hint 展示（`engines.py:589-592`）。
理由：R3 裁决（`docs/superpowers/plans/2026-12-05-console-3-2-engine-lifecycle.md` :19）明确吸收三态、拒绝第四态；IF「垂死进程毒写 gpu_mode」面在 AF 被每拍现实重探收窄（见 2.13）。

**2.2 切换转移表（exclusive→shared/none）— 缺口 A**
IF `inferfabric/state.py@8c9f490:47-60` + `inferfabric/manager.py@8c9f490:492-505`：exclusive→shared 拒绝并提示「先 switch idle」；gpu_role=none 走独立路径不动 GPU 状态机（`manager.py@8c9f490:478-480`）。AF `engines.py:461-484`：switch 到**任何**非自有目标（含 gpu_role=shared/none 声明）都先停掉全部自有 exclusive 再启动。
理由：语义不一致且**无裁决出处**（0.1.3 计划 RED 行只覆盖 exclusive 换血；`test_engine_manager.py` 无 exclusive→shared 用例）。闭合方向二选一：对齐 IF——非 exclusive 目标在存在自有 exclusive 时拒绝并提示先 idle；或补明确设计裁决（原子 idle+start）入档。

**2.3 switch 编排 + 回滚 + 并发门 — 等价**
IF `inferfabric/model_lifecycle.py@8c9f490:356-424`（_switch_exclusive：停旧→部署→失败重部署旧模型，rollback succeeded/failed 如实）；`inferfabric/manager.py@8c9f490:536-560`（switching_target 门 + GPU lock + 锁内受管复核）。AF `engines.py:437-503`：互斥先于锁等待（409 concurrent_switch）、idle 永远逃生（阻塞等锁）、foreign 目标短路不停旧（评审 F2/F3）、失败按回滚列表重启旧引擎并如实报 failed 项；`server.py:2624-2631` 切换中数据面 503+Retry-After（R5 Switch Guard）。
理由：5a T1 回滚矩阵钉死（SDD block5-local-delivery 交付记录 T1）；AF 增 foreign 短路属增强。

**2.4 就绪三态门（切换提交判据）— 缺口 A**
IF `inferfabric/config.py@8c9f490:63-64`（HEALTH_CHECK_TIMEOUT）+ `inferfabric/health_checker.py@8c9f490:28-35`（wait=HTTP 健康轮询到 deadline）+ `inferfabric/model_lifecycle.py@8c9f490:219-247`（start 结果非 healthy/started/ok 即失败→清态→回滚）：**就绪 = HTTP 健康，超时即部署失败**。AF `engines.py:247-254`（_wait_ready = **TCP 端口监听**即就绪）+ `engines.py:233-245`（start/switch 在 probe_health=starting 时照常提交成功）；三态探针（healthy/starting/unreachable，`engines.py:257-271`）只用于呈现与池选择呈现。
理由：§1.1 审计行关闭条件原话「在时限内就绪才提交切换，超时恢复旧模型」按 IF 健康口径未闭合；5a 的 stub `starting=slowbind` 钉的是「慢监听」，未覆盖「端口已监听、HTTP 未就绪」。闭合：_wait_ready 后追加 probe_health==healthy 门（ready_timeout 内等健康，超时 StartFailed 走既有回滚）。

**2.5 配置漂移处理 — 有意差异**
IF `inferfabric/manager.py@8c9f490:443-456` + `inferfabric/config_watcher.py@8c9f490:28-51`：已在跑 vLLM 的 config_hash 变化 → 自动 switch_to_idle 重启（drift=应重启）。AF `server.py:1901-1929`：PUT engines 对 owned 引擎声明变更/删除**不重启**，发对称漂移诊断事件（engine_spec_drift / engine_spec_removed_drift）；实发按旧进程直至显式 stop/start；stop 按账本 pid 防孤儿（`engines.py:274-302`）。
理由：Ruling B5-4（SDD block5-local-delivery :49）「配置变更不自动重启为产品语义而非缺陷」+ 块1 T7 三代可见事实钉死。

**2.6 锁语义 — 等价**
IF `inferfabric/manager.py@8c9f490:536-544`（GPU lock + switching_target 拒并发）。AF `engines.py:163-192`（_LifecycleMutex 非阻塞 409、RLock 同线程重入）+ `engines.py:441-442`（idle 阻塞逃生）+ `locking.py:42-79`（gateway.lock O_EXCL 单写者、死进程 pid 探测接管、释放核验 token）。
理由：R4 裁决（plan :20）——IF 三层锁的 flock 层由 gateway.lock 覆盖，switching_target 仅存内存由 reconcile 自愈；语义保持。

**2.7 孤儿/陈旧账本收敛 — 等价（机制差异注记）**
IF `inferfabric/manager.py@8c9f490:746-750`（reconcile/cleanup_dead_services）+ `inferfabric/health_monitor.py@8c9f490:57-86`（**周期 60s** 后台 reconcile + 手动停记录清理）+ `inferfabric/watchdog.py@8c9f490:221-262`（重启路径清 stale 条目）。AF `engines.py:373-390`（reconcile 清死账本/foreign 点名/confirmed）+ `packs.py:132-190`（converge_orphan_uninstalls：removing 孤儿按「engines CAS→落账→落盘」收敛 removed/failed，CAS 耗尽显式 converge_incomplete）+ `server.py:1959-1964`。
理由：决策面等价——AF classify 每拍探实况（pid 存活∧端口归属，`engines.py:198-210`），陈旧账本不授予所有权；差异仅在 IF 周期化而 AF 按需（视图/显式端点触发），记 hygiene 注记非语义缺口。

**2.8 watchdog 自动重启 — 有意差异（延期裁决；B6-5 后回 0.1.18+ 队列）**
IF `inferfabric/watchdog.py@8c9f490:16-58,154-197`：周期健康检查、连续 3 次告警置 ERROR、5 次自动重启（指数退避封顶 300s、max_restarts=3、关停围栏 fence）。AF `engines.py:528-556`：无 watchdog——连续 5 次失败仅标 `error` 展示 + anomaly 事件。
理由：R7 裁决（plan :23）「watchdog 不进 0.1.3……重启编排依赖 start/stop 原语，后续增量低风险」。属延期裁决非永久拒绝；0.2.x 不开裁决（B6-5）下该能力回 0.1.18+ 队列，不在 0.1.17 A 类（非「已实现但不一致」）。

**2.9 sleep/wake — 等价**
IF `inferfabric/model_lifecycle.py@8c9f490:660-773`（单模型睡眠互斥、exclusive 睡眠→GPU idle、wake 校验转移 + 停+重部署）。AF `engines.py:393-434`（单睡眠槽 409 sleep_slot_busy、exclusive 睡眠不进 derive、wake=清态→stop→start，注释直引 IF wake_vllm 同语义）；未声明 sleep 支持显式 400（R6）。
理由：R6 裁决（plan :21）逐条对齐，且 AF 把「不可睡」显式化（IF 侧为 YAML 无配置即不可睡）。

**2.10 停止/进程组/僵尸回收 — 等价**
IF `inferfabric/process_manager/base.py@8c9f490:42-149`（SIGTERM→SIGKILL、fuser/lsof 端口清理、_reap_zombies）+ `inferfabric/model_lifecycle.py@8c9f490:586-597`（停后 GPU 实际释放校验 + 定向端口兜底）。AF `engines.py:304-358`（killpg TERM grace→KILL 5s、EPERM 回退直杀、waitpid 收尸）+ `engines.py:296-302`（停后端口释放核验，探针失败 fail-visible 记 note）。
理由：停止语义一致；AF 探针 fail-visible 对齐 IF「吞异常会把在跑引擎误报 stopped」教训（`engines.py:1-3` 红线注释）。停后 VRAM 归还校验差异归 2.11。

**2.11 VRAM 准入与归还校验 — 缺口 B**
IF `inferfabric/model_lifecycle.py@8c9f490:29-80`（check_vram_budget：遥测缺失/无快照 fail-closed 拒批、97% 预算、peak/pct 双口径、unified 内存账本让渡）+ `:586-597`（停后 GPU free 校验）。AF `engines.py:582-618`：仅 nvidia-smi 尽力读展示 + idle 高占用 external_hint，无启动准入/停后归还校验；packs.admit 只查参数量/磁盘（`packs.py:232-244`）。
理由：基线有而 AF 完全没有；B 类（依赖设备遥测抽象，与 5b 真机/L1 验收面联动，外拆队列）。

**2.12 parent_watch 孤儿自退 — 缺口 B**
IF `inferfabric/parent_watch.py@8c9f490:33-107`：opt-in（env 门）ppid 轮询、父亡自退、/health 报实际武装状态。AF：无等价物（grep 无 ppid/parent watch）；gateway.lock 只防双实例、不防孤儿驻留占锁/端口。
理由：基线有而 AF 完全没有；B 类（npm 产品的验收实例孤儿防护，外拆队列）。

**2.13 状态库关停封印（seal）— 等价（机制差异）**
IF `inferfabric/state.py@8c9f490:21-29,126-154`：seal 后写方法 no-op——垂死进程不得毒写 gpu_mode/active_services（2026-10-27 误判事件驱动）。AF：无 seal；`engines.py:112-124`（engines-state 损坏按空账本降级）+ classify 双因子（pid 存活∧端口归属一致才判 owned）+ `locking.py:32-39,61-67`（死 holder 接管）。
理由：AF 状态决策每拍重探现实，被 IF seal 防的「毒写状态被下一进程继承」面结构性收窄；残余面（垂死进程写脏运行账本）由 classify 现实探测兜住——语义等价、机制不同。

**2.14 引擎声明校验面 — 等价（附注记）**
IF `inferfabric/config.py@8c9f490:752-756`（name↔文件名 fail-closed）+ `:776-782`（extra_env 保护键拒）。AF `server.py:3266-3310`（_validate_engines：id 非空/`idle` 保留字/models 非空/引擎间模型冲突 fail-closed/端口 1024-65535/端口冲突 fail-closed/gpu_role 枚举）+ `server.py:1884-1893`（三重校验链：schema→跨域模型冲突→fabric- 空间）。
理由：声明校验同级且 AF 更严（端口/模型冲突显式化）。注记（非 A）：① AF `launch.env` 无 IF _PROTECTED_ENV_KEYS 等价保护（argv/env 全声明制，影响面=子进程自身，见 A3）；② 「port 字段与 launch.argv 内端口自相矛盾」校验缺为块1 T7 在案记账项。

## 缺口汇总

### A 类（已实现但与基线语义不一致 → 0.1.17 闭合候选）

- **A1 切换转移表**：AF switch 对任意非自有目标（shared/none 声明）先停全部自有 exclusive；IF 拒绝 exclusive→shared 并要求显式先 idle、none 目标不触碰 GPU 状态机。证据：`engines.py:461-484` vs `state.py@8c9f490:47-60` + `manager.py@8c9f490:478-505`。闭合：对齐 IF（拒绝并提示）或补设计裁决入档；需补 exclusive→shared 用例。
- **A2 就绪门判据**：AF start/switch 以 TCP 端口监听为就绪（`engines.py:247-254`），health=starting 照常提交；IF 以 HTTP 健康就绪、超时即失败回滚（`health_checker.py@8c9f490:28-35`、`model_lifecycle.py@8c9f490:219-247`）。§1.1 关闭条件（「在时限内就绪才提交切换」）按健康口径未闭合。闭合：ready_timeout 内等 probe_health==healthy，超时 StartFailed 走既有回滚；stub 补「端口已监听 HTTP 未就绪」形态。
- **A3 引擎 env 保护键**：IF 引擎进程 env 注入禁覆盖 PATH/HOME/CUDA_VISIBLE_DEVICES/PYTHONPATH/LD_LIBRARY_PATH（`config.py@8c9f490:30,776-782` ConfigError）；AF `engines.py:222` `{**os.environ, **spec.env}` 无保护。低危（全声明制、影响面=子进程）；闭合：_validate_engines 或 start 前拒绝保护键覆盖，或落「全声明制无需保护」裁决入档。

### B 类（基线有而 AF 完全没有 → 0.1.18+ 队列，F-3 边界不入 0.1.17）

- **B1 iff.yaml 运行时域**：服务级限流（observe/reject、RPM、并发）、访问日志开关、请求日志保留期（`iff.yaml.example@8c9f490:1-36`）。
- **B2 场景预设三层/tune overlay**：内联 presets→侧车→应用层（`config.py@8c9f490:513-526,961-1050`）。
- **B3 VRAM 准入/归还校验**：fail-closed 预算守卫 + 停后释放校验（`model_lifecycle.py@8c9f490:29-80,586-597`）。
- **B4 parent_watch 孤儿自退**（`parent_watch.py@8c9f490:33-107`）。

## 三态计数

| 判定 | 条目 |
|---|---|
| 等价 | 11（1.3、1.4、1.8 核心、2.1、2.3、2.6、2.7、2.9、2.10、2.13、2.14） |
| 有意差异 | 8（1.1、1.2、1.5、1.8a、1.8b、1.8c、2.5、2.8） |
| 缺口 A | 3（A1、A2、A3） |
| 缺口 B | 4（B1、B2、B3、B4） |

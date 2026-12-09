# 冻结基线对标审计 — 域5 模型池（pools）+ 域6 存储与导入（0.1.17 T1）

- 日期：2026-12-09｜执行端：vince-pc（块6 T1 分域审计）
- 基线：IF `8c9f490`（冻结 main）；池域按 D1 裁决用 `35aeb10`（7.12.50，含池桥修复轮）
- AF 侧：worktree `/tmp/af-b5b` = origin/main `e4987a3`（0.1.16 收口后）
- 方法：IF 仓对象级只读（`git show/ls-tree`，未 checkout/未运行）；AF 直接读文件；逐语义点三态判定
- 三态：**等价**（语义一致）／**有意差异**（有裁决出处）／**缺口**（A=已实现但与基线语义不一致，0.1.17 闭合候选；B=基线有而 AF 完全没有，外拆 0.1.18+，F-3 边界）
- 依据：块6 SDD T1/F-3（缺口闭合边界）、B6-5（0.2.x 不开 → 全量对标）；池域吸收裁决见 `docs/sdd/2026-12-08-independent-model-pool/progress.md`（下称「池 SDD」）
- 脱敏：本文不含真实模型名/价格/provider 组合/密钥；示例一律 `provider_a`/`model_a`/`fabric-<池名>`

## 域5 模型池

### 5.0 吸收源（D1）与两 SHA 差异
- **有意差异（D1，池 SDD「N1/裁决点 D1」）**：池语义取证用 `35aeb10` 而非冻结点 `8c9f490`。两 SHA 差异一句话：`model_pool/` 仅 catalog/dispatch/registry 三件变化（+77/−15），即 7.12.48–50 池桥修复轮——云候选协议声明统一到 `catalog.cloud_protocols_for`（anthropic 经桥可服务）、registry 云候选 DECLARED 基线按实时能力重铸自愈（IF `catalog.py@35aeb10:65-88`、`registry.py@35aeb10:113-119,444-450`）。
- **等价**：AF 池候选「协议可服务性」自设计含桥（AF `pools.py:77-84`，openai-only 云候选 anthropic 可服务），未复刻 IF 曾犯的「声明=原生端点」缺陷（池 SDD N1）。

### 5.1 配置域模型与校验
- **等价**：域模型字段与静态校验逐项对齐——name 禁 `/`（IF `config.py@35aeb10:214` ↔ AF `config.py:303`）、strategy 枚举+legacy `priority` 归一（IF `:265-278` ↔ AF `:318-324`）、位置二值+cross 需双位置（IF `:279-282` ↔ AF `:330-341`）、max_attempts 1..10 / deadline 1000..300000（IF `:44-48` ↔ AF `:347-354`）、空候选强制 disabled（IF `:284-286` ↔ AF `:413`）、候选按 priority 升序（IF `:320` ↔ AF `:419`）、id 跨池全局唯一+priority 池内唯一（IF `:232-240,351-365` ↔ AF `:369-378`）、候选目标禁 `fabric-`（IF `:175-182` ↔ AF `:385-401`）、严格类型拒 bool/字符串强转（IF `:51-111` ↔ AF `:286-288`）。
- **有意差异（B4-22）**：AF 池名**强制** `fabric-` 前缀写校验（AF `config.py:306-309`）；IF 仅靠 dispatch 前缀判定、池键可非前缀（IF `dispatch.py@35aeb10:40,66-78`）。出处：池 SDD Ruling B4-22（发现面/路由面自洽）。
- **有意差异（D4/N4）**：`accept_declared` 不移植——IF 默认 true、显式 false 尊重（IF `config.py@35aeb10:254-259`）；AF 显式 `false` 400 拒收（AF `config.py:342-346`，池 SDD N4/D4）。候选 `declared_protocols/features` 键随之不存（AF 候选规范化只留 id/priority/kind/target，AF `config.py:388-403`；IF features 已退役仅读容忍，IF `config.py@35aeb10:151-154`）。
- **缺口 A-6**：`max_attempts < 候选数` 自动扩展未吸收——IF 解析层自动扩展有效槽位至候选数并告警（IF `config.py@35aeb10:298-309`，2026-11-24 用户裁决、fabric-max 事故修复「不得绑定配置迁移」；池 SDD R1 亦明文「< 候选数自动扩展+告警」）；AF `validate_pools` 只验 1..10、`run_attempts` 按原值用（AF `config.py:347-350`、`pools.py:447,467`）→ 超出 max_attempts 的候选结构性不可达且无告警。
- **有意差异（块1 配置域通用语义）**：存储形态与损坏语义——IF `model_pools.yaml`（schema_version:1）+ registry 快照热更新、损坏保留最后有效快照并报 `load_error` 三态、外部编辑无 revision 键时 revision+1 自愈（IF `registry.py@35aeb10:121-137,168-228`）；AF `config/pools.json` 每请求读盘、损坏 `ConfigError` fail-loud 拒启不清空（AF `config.py:81-84,265-270`）、外部变更经 integrity 侧车诊断（AF `config.py:124-135`）。出处：池 SDD R1/N10（pools.json 新域、CAS 复用块1）＋完成档「损坏不发布半代」。

### 5.2 选择器
- **等价**：`select_pool` 为 IF `selector.py@35aeb10:124-215` 忠实移植——确定性排序 `(priority, id)`、first_only 排序后截断、home 位置=首个静态兼容候选（就绪/冷却过滤之前）、排除原因六码同名同义（location_not_allowed/no_evidence/local_not_ready/cloud_model_missing/cooldown/cross_location_disabled）、错误四码可区分（pool_disabled/no_ready_target/fallback_disabled/no_compatible_target）、协议兼容未就绪才计 no_ready_target 面（AF `pools.py:129-220` ↔ IF `:136-210`）；dry-run/status 与真实选择共用同一函数（IF `:2-5` ↔ AF `pools.py:4-5`，e2e 30a dry-run==实发断言）。
- **有意差异（N13/D7）**：vision 软偏好不实现——IF 带图请求 vision-capable 候选软优先（IF `selector.py@35aeb10:91-104,140-144`）；AF `vision` 恒 False、不排序不排除（AF `pools.py:30-32`）。出处：池 SDD N13（无 VL 元数据源；重审窗口=图像能力块，B6-6 已解封）。
- **有意差异（N4/D4）**：证据五态（unknown/declared/probed/failed/stale + accept_declared）简化为「结构在场+协议可服务性」，`no_evidence` 重定义为「协议不可服务」（IF `selector.py@35aeb10:79-88`+`evidence.py@35aeb10:3-13` ↔ AF `pools.py:8-11,145-149`）。出处：池 SDD N4/D4。
- **等价**：local 就绪=引擎 owned 且非 switching/sleeping/removing（IF ready_only 同义，绝不由池启停引擎：IF `selector.py@35aeb10:18` ↔ AF `pools.py:223-259`、`server.py:1428-1450`）；cloud 在场=provider enabled 且模型在 enabled 列表（池 SDD R3 裁决，替代 IF 发现制）。

### 5.3 转发与动作表/预算
- **等价**：`run_attempts` 动作表全分支移植——连接失败切、429 Retry-After 等待同目标重试（不占槽、>30s 或超剩余或已重试→切）、5xx 同目标重试 1 次后切、401/403 冷却+切、400/404/422/501 终止不回退（404 另加隔离 1800s）、已提交永不重放、传输异常保守计 admitted（I7）、预算=首试槽位+同目标重试不占槽+循环 ≤2×max_attempts+deadline 全局硬上限、传输耗时后重算 remaining（IF `pool_forward.py@35aeb10:3-25,457-658` ↔ AF `pools.py:430-588`）。
- **等价**：池候选恒重组 body（请求 model=池名≠目标模型）、快照路由（mid-flight 持捕获目标不随热更新漂移）（IF `dispatch.py@35aeb10:665-681` ↔ AF `server.py:1641-1690`＋池 SDD R3/Ruling B4-12）。
- **有意差异（N14）**：IF 池路径挂 dual_gate 限流（逻辑名 gate+物理目标 acquire_target，等待计入预算，IF `dispatch.py@35aeb10:333-343,546,687`）；AF 无限流器、deadline_start=请求入口（AF `server.py:1831-1834`）。出处：池 SDD N14「不适用（无 gate 可挂）；若未来加限流，池路径同挂」。
- **等价（记账项）**：`incompatible` 信号 T5 恒 False（AF 引擎分支无该分类，动作表缺省安全——400 走终止类；IF `pool_forward.py@35aeb10:595-607` ↔ AF `pools.py:542-546`+池 SDD F-5 备案）。
- **缺口 A-4**：池 openai 直通分支（引擎候选 verbatim、云 openai 候选）SSE 未注入 `stream_options.include_usage`——IF 池路径对 openai 流式 setdefault 注入（IF `dispatch.py@35aeb10:326-329`，PR-G2 直连对齐），AF 桥分支已注入（AF `translate.py:266-269`）但 `_pool_forward_once` 直通分支无注入（AF `server.py:1657-1661,1688-1690,1700-1701`）→ 客户端未显式 opt-in 的池 openai 流 usage 记 0，记账口径劣于基线（直路由是否同缺归双协议桥域审计，此处只钉池路径）。

### 5.4 冷却/熔断
- **等价**：CooldownStore 核心语义同构——401/403 冷却 60s、404 隔离 1800s、半开单飞（到期不上报 cooling_fingerprints、claim_probe 单飞、失败重冷全 TTL、成功完全恢复、健康端点放行不注册）、探测权异常释放不误记失败（IF `pool_forward.py@35aeb10:36-47,50-232` ↔ AF `pools.py:267-270,345-414`）；冷却注入选择层四处到位（Ruling B4-21 已修，AF `server.py:1529-1531,1573-1575,1586-1588,1792-1794`）。
- **有意差异（B4-19）**：冷却指纹粒度更粗——IF 指纹=kind|provider|base|model_id（IF `evidence.py@35aeb10:46-49`）；AF local=`engine:<engine_id>`、cloud=`cloud:<provider>`（AF `pools.py:83-84`）。出处：池 SDD Ruling B4-19（冷却按端点聚合；一次 401 冷却同引擎/同 provider 全部候选，影响面大于基线）。
- **缺口 B-1（有延期裁决，窗口已到）**：观测增强未移植——IF 事件环/最近失败展示/latency 环 + `/admin/model-pools/runtime|latency|events` 三只读端点（IF `admin.py@35aeb10:292-390`、`history.py@35aeb10:1-57`、`pool_forward.py@35aeb10:176-232`）；AF 无（池 SDD D7/B4-8 延期，「归块6 按需另裁」——块6 工作分解未拾取，需显式再裁或入 0.1.18 队列）。

### 5.5 数据面接入与错误契约
- **等价**：`fabric-` 分支先于 engine/upstream/cloud 三级、池快照与 keys 同锁同代、鉴权同一契约（IF `dispatch.py@35aeb10:3-9,274-367` ↔ AF `server.py:2575-2608`）；本地候选 ready_only（select 后竞态→不自动启动）；引擎运行态三旗标快照与直路由同判定源（Ruling B4-14）。
- **有意差异（D5/I2）**：`fabric-*` 未命中池 → AF 400 `unknown_pool`（AF `server.py:1783-1790`）；IF 冻结 `_ERROR_CONTRACT` 为 404+码（IF `dispatch.py@35aeb10:47-56`）。出处：池 SDD D5/评审 I2（诊断性提升，e2e 断言钉死、CHANGELOG 载明）。
- **缺口 A-1**：池 select 错误与 unknown_pool 的错误信封**未按入站协议成形**——IF 双协议信封（OpenAI `{"error",status}` / Anthropic `{"type":"error","error":{type,message}}`，IF `dispatch.py@35aeb10:249-256,373-392`）；AF `/v1/messages` 上同样返回通用 JSON `{"error","pool"}`（AF `server.py:1789,1805`），仅最终 upstream_error 分支走了 `map_upstream_error`（AF `server.py:1866-1868`）→ anthropic 客户端（fabric-* 迁移面）收到非协议形错误。
- **缺口 A-2**：池 503/400 错误缺 `Retry-After: 10` 头——IF `_ERROR_CONTRACT` 对 pool_disabled/no_ready_target/fallback_disabled/pool_unavailable 附 Retry-After（IF `dispatch.py@35aeb10:47-58`）；AF 同类 503 无头（AF `server.py:1805,1864-1870`；直路由 switching 有 `Retry-After: 30` 先例 `server.py:2630`）。另：`no_compatible_target` IF=400、AF 随 select 错误一律 503（池 SDD T5 设计如此，随 A-1/A-2 一并核对信封契约）。

### 5.6 管理 API
- **有意差异（D2/B4-16）**：端点族五端点（GET/PUT `/admin/pools` 全保真+revision CAS、validate、dry-run、status、catalog，AF `server.py:417-444,1386-1426,1552-1599`）vs IF 11 端点（含 toggle/strategy 字段级端点与 raw 编辑基底，IF `admin.py@35aeb10:1-13`）。出处：池 SDD D2/N10＋Ruling B4-16（全保真视图下组合提交等价，少两条写路径）。
- **有意差异（B4-17）**：dry-run 无编辑态 config 预览形——IF `POST dry-run` 可传完整配置预览编辑后判定（IF `admin.py@35aeb10:163-177`）；AF 只对已发布快照判定（AF `server.py:1552-1581`）。出处：池 SDD Ruling B4-17。
- **等价**：validate 永不动 revision、CAS stale 409 零写入+current_revision 回执、400 issues 逐条、catalog 无 base/凭据字段、dry-run/status 零副作用且与真实选择同函数（IF `admin.py@35aeb10:90-122,135-194,281-289` ↔ AF `server.py:1386-1426,428-445`）；版本令牌含 `-o<rev>` 分量（D3，AF `server.py:146,150`）。
- **等价**：`affected_pools` 兑现——IF 引擎/云删除联动 purge（见 5.7）；AF packs 卸载链四处披露真实池名（AF `server.py:404-414,1313-1323,3155-3175`，池 SDD E4/R6）。

### 5.7 池与引擎/云上游边界
- **等价**：池只读引擎态、绝不启停（IF ready_only ↔ AF classify owned 快照）；悬空候选运行时排除（local_not_ready/cloud_model_missing/no_evidence）+写时校验 advisory（池 SDD R6：engines/cloud 非持锁域，写时核对有竞态窗口——两域同构诚实标注）。
- **缺口 B-2**：引用级联清理 `purge_candidates` 未吸收——IF 卸模型/删云模型自动从池配置摘除引用候选（CAS 走 update 全路径，IF `registry.py@35aeb10:467-497`）；AF 仅披露 affected_pools、不清理（云 provider 删除响应硬编码 `pool_candidates_purged: 0`，AF `server.py:2158-2161`）。安全性由运行时排除保住，但池配置残留悬空候选（dry-run/status 可见），与基线的配置收敛语义不一致。

### 5.8 池记账（pool_summary）
- **等价**：pool_summary v1 结构与口径同构——attempt_count 只数真实上游调用、retry/fallback 计数、first/final 目标身份（candidate_id/provider/requested/actual）、outcome 四态、C1 固定错误码不落上游原文（IF `pool_forward.py@35aeb10:327-344,376-441` ↔ AF `pools.py:591-673`）；存储形态 AF 取独立列 v5 迁移（池 SDD N7「新列 or metadata JSON 实现时定」），/api/requests 透出（AF `requestlog.py:39-41`、`server.py:2002`）。
- **缺口 A-3**：池请求请求账 `model` 列记**池逻辑名**、`upstream` 列记 `pool:<candidate_id>`（AF `server.py:1840-1848`）；IF 终审 #15 记**物理目标**（model=served_name/model_id、cloud_provider=provider，逻辑名只进 route——费用归属按物理模型计价，IF `pool_forward.py@35aeb10:302-317`、`dispatch.py@35aeb10:723-735`）。后果：AF by_model/token 聚合把池流量归到 `fabric-*`，与直路由物理名聚合不同轴；物理身份仅在 pool_summary JSON 内。闭合方式（改列 vs 聚合层展开）需小裁决。

## 域6 存储与导入

### 6.1 schema 版本与迁移
- **等价（机制同构）**：PRAGMA user_version + 有序迁移 + 幂等 ALTER（table_info 判列）——IF 分模块注册表 v001–v012（IF `db.py@8c9f490:126-149`、`migrations/__init__.py`）↔ AF 列式迁移表 v2–v5（AF `requestlog.py:31-48,68-78`）；老库缺列补 ALTER 的同型缺陷基线由 v012 处理（IF `migrations/v012@8c9f490:1-25`）。
- **等价（重点核验：rowid 缺陷）**：基线**不存在**该缺陷形态——IF request_log 自 v002 恒有 `id INTEGER PRIMARY KEY AUTOINCREMENT`，读路径直接 `ORDER BY timestamp DESC, id DESC`（IF `migrations/v002@8c9f490:7`、`db.py@8c9f490:406-408,468`）；AF 的同型缺陷（v0 夹具库无显式 id 列、迁移仅 ALTER 补列、读路径 `ORDER BY id` 崩）已按 Ruling B4-20 修为读路径 rowid——首列 PK 库形 id≡rowid 别名、无 id 库形用隐式 rowid，两种表形排序语义一致（AF `requestlog.py:119-129,143-155`，fix 639f0a3 在 main）。

### 6.2 请求账存储与查询
- **等价（核心）**：SQLite 元数据账——无请求体、无密钥、无上游错误原文；token/TTFT 存储钳制防 INTEGER 溢出丢行（IF `db.py@8c9f490:338-378` ↔ AF `requestlog.py:80-112`＋observability `_as_int`）；账本与 data/ 同隐私类 0600。
- **有意差异（加固裁决）**：WAL/连接形态——IF WAL+synchronous=NORMAL+每线程连接池+busy_timeout（IF `db.py@8c9f490:96-113`）；AF 默认回滚日志+单连接+写锁（AF `requestlog.py:54-66`）。出处：`docs/sdd/2026-12-08-atlasfabric-hardening-followups/progress.md:19`（「-wal/-shm 不在加固面内」裁决）。
- **缺口 B-3**：查询面未吸收——IF `[since,until)` 半开窗契约、`(timestamp,id)` 键集分页、status_class/agent/model 过滤、q 子串检索（instr）、页与 total/failed_total 同事务单快照（IF `db.py@8c9f490:380-493`）；AF `recent()`=rowid DESC LIMIT、`window_rows()`=ts 下界窗（ISO 字符串比较）、无游标/过滤/检索（AF `requestlog.py:119-155`、`server.py:459-460,2002`）。另 IF `req_id UNIQUE`+INSERT OR IGNORE 去重键（IF `db.py@8c9f490:366-377`），AF 无请求身份列。
- **缺口 B-4**：保留/清理面未吸收——IF `prune_request_log`/`prune_device_power_samples` 按时间删旧（IF `db.py@8c9f490:531-542,596-602`）；AF requests.db 无 prune（单调增长）。

### 6.3 聚合口径
- **等价（核心口径）**：tokens_in（含缓存命中部分）/tokens_in_cached/tokens_out 分列累计、缓存命中率=cached/in 双协议统一、错误=status≥400 或 error 非空、2xx/4xx/5xx/other 分桶（IF `token_stats.py@8c9f490:194-228`＋`agent_stats.py@8c9f490:84-93` ↔ AF `requestlog.py:157-194`、`observability.py:44-92`）；TTFT 仅成功行、缺失明确 null 不伪造（IF `agent_stats.py@8c9f490:90-92` ↔ AF `observability.py:74-75`）。
- **缺口 B-5**：看板聚合域未吸收——IF ①墙钟对齐固定窗分桶（整 5min/整点/本地零点/周一，左闭右开，`bucketing.py@8c9f490:1-101`）与按桶序列；②客户端 Agent 归因域（agent/ua/x_app 列、v008–v010 诚实化迁移 historical/unknown、reclassify、`agent_stats.py` 聚合与 unknown 置顶）；③token 按日双 scope（local/cloud 按 cloud_provider 拆）持久聚合 token-stats.json+30 天自校正重建（`token_stats.py@8c9f490:22-403`）；④费用归因（cost 列+价格表 cost_of_row）。AF 为按需 by_model 聚合（1h/24h/7d/all 滚动窗，AF `observability.py:13-24,44-92`），无 agent 维度/按日持久/费用。fixture 脱敏规则与「观测导入 metadata-only」裁决（0.1.8）需在吸收时一并核对价格表是否入产品。

### 6.4 导入域拆分（观测数据/已装包清单/升级回滚）
- **等价**：三域拆分与 IF 源形态消费忠实——①配置域（0.1.6）：cloud_provider.yaml+security.db(+wal)+secrets.env 单读快照→指纹绑定→预览（无密钥值）→确认 CAS 写入；digest 密钥如实 migratable=false 不伪造；回环端点分类默认禁用；冲突 overwrite 保留管理员态、引擎模型冲突 fail-closed 永不旁路（AF `importer.py:1-29,261-511,570-867`）。②观测数据域（0.1.8①）：request_log.db(+wal) 字节快照→0700 私有目录 SQL 聚合（行数/时间范围/模型聚合 ≤200 条）+token-stats.json+device/gpu_power_samples 计数+security.db 计数 → metadata-only 台账，绝不含原始行/密钥；快照一致性复核（main/wal 摘要比对）不一致拒收（AF `importer.py:870-1187`）。③已装包清单域（0.1.8②）：packs/state.json 只读预览（id/版本/status/GPU ownership）→catalog 比对处置指引；不搬权重、不复制 runtime、不写 engines/keys（AF `importer.py:1190-1319`）。与完成档 §0.1.8 范围行及 delivery §2/§5 裁决一致。
- **等价（防重放/防半写）**：同指纹+台账 applied→noop；expected_fingerprint 绑定预览；confirmed=true 显式确认；状态台账原子替换（AF `importer.py:783-867,1152-1187,1294-1319`）。

### 6.5 升级/回滚演练
- **等价（机制）**：整代备份（受管存储镜像副本+manifest 对账单+fsync 持久+原子改名）→迁移前置钩子 fail-closed（备份失败宁可不起）→回退按 manifest 对账（缺席成员移除防混代、sidecar 摘除防旧库配陈旧 wal、secrets 世代对账、成员名越界拒绝）（AF `upgrade.py:25-263`、`server.py:101` 启动钩子）。
- **缺口 A-5**：`MANAGED_STORES` 缺 `config/pools.json`——0.1.14/0.1.15 新增的池域文件不在整代备份与回退对账清单（AF `upgrade.py:25-40`；池域已是第一类配置域：版本令牌分量、integrity 覆盖、CAS 写入均含 pools）→ 升级/回退演练对池域不成立「整代可恢复」，回退后 pools.json 停留新版形态（混代）。

### 6.6 遥测通道
- **缺口 B-6**：IF 遥测管线三通道中的两条未吸收——JSONL 请求流水（`telemetry.py@8c9f490:4-7`）与功耗/设备时序采集（PowerSampler+device_power_samples/gpu_power_samples 写入查询，IF `telemetry.py@8c9f490:29-33`、`db.py@8c9f490:544-631`）；AF 仅 SQLite 账+Prometheus+异常环。观测数据的**导入面**已按 0.1.8 裁决 metadata-only 收口（6.4），本条指 AF 自身采集面。
- **等价**：Prometheus 文本导出与异常事件环（IF metrics 家族 ↔ AF `observability.py:99-136,163-228`；AF counter/gauge 语义分明——totals 生命周期累计不随环形驱逐回落）。

## 汇总

| 判定 | 条目 |
|---|---|
| 等价 | 5.1 核心校验、5.2 选择器内核、5.3 动作表/预算、5.4 冷却核心、5.6 CAS/validate/dry-run/status 语义、5.7 就绪边界、5.8 pool_summary 结构、6.1 迁移机制+rowid、6.2 账本核心、6.3 核心口径、6.4 导入三域、6.5 备份/回退机制、6.6 Prometheus/异常环 |
| 有意差异 | D1 吸收源、B4-22 池名前缀、D4/N4 证据简化、块1 损坏语义/存储形态、N13 vision、N14 限流、B4-19 指纹粒度、D5/I2 unknown_pool 400、D2/B4-16 端点族、B4-17 dry-run、WAL/连接形态 |
| 缺口 A（0.1.17 闭合候选） | A-1 池错误信封未按协议成形；A-2 池错误缺 Retry-After 头；A-3 池请求 model 列逻辑名（基线=物理目标）；A-4 池 openai 直通 SSE 未注入 include_usage；A-5 MANAGED_STORES 缺 pools.json；A-6 max_attempts<候选数无自动扩展+告警 |
| 缺口 B（0.1.18+ 外拆） | B-1 池观测三端点+冷却观测增强（D7 延期窗口已到）；B-2 purge_candidates 引用级联清理；B-3 请求账查询面（半开窗/键集分页/过滤/检索/req_id）；B-4 prune 保留策略；B-5 看板聚合域（墙钟分桶/agent 归因/token 按日双 scope/费用归因）；B-6 JSONL+功耗时序采集 |

## A 类缺口清单（0.1.17 实施输入，逐条一行）

1. **A-1** 池 select 错误/unknown_pool 信封按入站协议成形（Anthropic error 信封），对齐 IF `dispatch.py@35aeb10:249-256,373-392`；AF `server.py:1789,1805`。
2. **A-2** 池 503 错误附 `Retry-After: 10`（并核对 no_compatible_target 400/503 归位），对齐 IF `_ERROR_CONTRACT`；AF `server.py:1800-1806,1864-1870`。
3. **A-3** 池请求请求账 model 列记物理目标+provider（或聚合层从 pool_summary 展开并升 by_model 口径）——闭合方式需小裁决；对齐 IF 终审 #15；AF `server.py:1840-1848`。
4. **A-4** 池 openai 直通分支注入 `stream_options.include_usage`（setdefault 不覆盖客户端显式值），对齐 IF `dispatch.py@35aeb10:326-329`；AF `server.py:1657-1661,1688-1701`。
5. **A-5** `upgrade.MANAGED_STORES` 增 `config/pools.json`（备份/回退对账+T4 回退演练复验）；AF `upgrade.py:25-40`。
6. **A-6** `validate_pools` 对 `max_attempts < 候选数` 自动扩展有效槽位+告警（写侧归一，磁盘存量容忍），对齐 IF `config.py@35aeb10:298-309` 与池 SDD R1；AF `config.py:347-354`。

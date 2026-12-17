# providers 域契约（P0-1 / G1）——双线共享面单写口

> 状态：**定稿 v1.3（vince-pc 起草；Mac 线 A 签认 + altasfabric-review 整体层通过，
> PC-1..5 吸收稿待双方增认）**。
> v1.1（2026-12-15）：收编 Mac 线审计 D3/D4/D5——写路径联动/候选行持久化位置/
> 探活按模型聚合。
> v1.2（2026-12-15）：Mac 签认注记定稿吸收（符号锚定/URL 双形判据/指纹方案 a/
> D1′ 批次边界）。
> v1.5（2026-12-16，A5 随 PR 双签）：**cred_gen 凭据代际号落地**——记录内
> 独立无秘密版本号（指纹排除该字段）+ 事务重排（凭据写移入 CAS 成功后提交段）
> + probe 代际快照与 CAS 闭包 gen 复查。
> v1.4（2026-12-16，P0-3 T5）：**锚点随拆分同步**（_resolve_direct_target/
> _handle_cloud_discover/_merged_model_view/路径 helper 迁 cloud_handlers.py/
> pools_http.py——仅锚点零语义，Mac 终审④轻量签认面）。
> v1.3（2026-12-15）：altasfabric-review 整体层回执（四件全过）吸收——**PC-1 两态
> 改制（回归 D2′ 裁决原文）**、PC-2 candidates 老化操作语义钉死+手填行豁免
> （source 字段位）、PC-3 迁移显式标记（不复活用户停用）、PC-4 A2 池半边记名、
> PC-5 fixture 唯一工厂；行号修正（probe :397/_resolve_direct_target :2605/
> discover :4106）。
> 裁决来源：D1′-D4′（2026-12-15 用户四裁，排期台账）；D1 裁决（拆分先行，拆分=
> 0.1.37、双线 0.1.38 起步）；#151 外部审计（A2/A5 实测缺陷按目标形收编，现状
> 缺陷单列不掩盖）。基线 main 8e7e488。
> **引用约定**：`符号 @ 模块`为锚；括注行号仅为基线参考值，评审与实现一律以符号
> 检索定位，行号漂移不构成契约变更。
> 本契约=线 A（Mac 云端配置链）与线 B（vince-pc 路由专项）的**共享读面合同**：
> 双方实现皆以本文为准；改本文=改契约=双方签认（§8 通知+PR 双 approve）。
> **消费红线（R3-②）**：线 B 消费 providers 只走本文列出的读口函数，禁裸 dict
> 直读——契约测试钉死（线 A schema 升级时线 B 测试即红）。**机制化（PC-5）**：
> 线 B 测试的 provider 记录构造只经 fixture 唯一工厂单点——「线 A schema 升级→
> 线 B 测试即红」从约定变机制。

## 1. provider 记录 schema 全形（持久化=cloud.json，写口=cloud_mod.write_cloud CAS）

| 字段 | 类型/缺省 | 缺失/null/false/0 形态 | 写入口 | 读投影/消费者 | 失败码 |
|---|---|---|---|---|---|
| enabled | bool/缺省 true | 缺省=启用；false=整 provider 停 | cloud_add/update | floor_models 过滤、resolve_cloud_model @ cloud.py（:198）跳过、build_runtime_view @ pools.py（:310）跳过 | — |
| display_name | str/null | null=回退 name | cloud_add(preset)/update | providers 视图 | — |
| preset_id | str/null | null=手填 | cloud_add preset 分支 | 视图回显 | — |
| openai_base | str/null | null=无 openai 形端点 | cloud_add/update（http(s) 校验 :4300） | upstream_face_path、探针、直路由/池转发 base | invalid_base 400 |
| anthropic_base | str/null | null=仅 openai（anthropic 入站经正向桥） | 同上 | 原生直通面 base（_anthropic_messages_path 双约定） | 同上 |
| **anthropic_auth** | "x-api-key"缺省\|"bearer" | 缺失=x-api-key（逐字节兼容） | cloud_add/update（枚举 fail-closed @ server.py :4310 族）；binding 面 _BINDING_KEYS | apply_upstream_auth 单写口（四站）、probe D4 | invalid_config 400 |
| timeout | int/缺省 600 | — | cloud_add/update | 探针 timeout=min(timeout,60)（server.py :4195/:4404）；**discover 另有 30 上限（:4138）**——两值并存如实 | — |
| discovery_enabled | bool/缺省 true | false=跳过手动发现（A3 现状如实：无后台轮询） | cloud_add/update | _handle_cloud_discover（@ cloud_handlers.py，P0-3 迁入）门 | — |
| discovery_interval | int/3600 | — | 同上 | 视图（预留，现无轮询消费——A3 如实） | — |
| include_pattern | str/null | null=不过滤 | cloud_add/update | 发现过滤 | — |
| key_env_var | str（C3 正则 ^[A-Z][A-Z0-9_]*$） | — | cloud_add（env_key_for_provider @ server.py :4008 派生+槽独占 :4040） | key_source_of/凭据解析 | secret_slot_conflict 400 |
| enabled_models | list[str] | 空=floor 仅 model_specs 键 | provider-models（enable/disable） | **发布面 _merged_model_view、build_runtime_view cloud_models、floor_models** | — |
| model_specs | map[short→spec] | 空=无声明面 | provider-models（tag 建 spec）、手填 add | floor=enabled_models∪specs 键（floor_models @ cloud.py :146）；routable_caps（supports_vision/tools）；**视觉元数据唯一源——Q03 排除族；Q37 允许名单翻转（2026-12-16 用户裁：带图请求云候选未标 supports_vision=true=视为不支持，未打标不参与；打标入口=console 视觉勾选/provider-models tag；local/profile 面不适用）** | — |
| aliases | map[alias→target] | — | provider-alias | resolve_cloud_model :200（target∈floor 才命中） | — |
| **spec_fp**（Q04） | str（StateStore，非本文件） | 缺失=unknown（升级前存量不假报） | 三写点 @ engines.py（:579 start/:702 _start_docker/:905 adopt） | view.spec_match 三值（engines.py :1242 派生） | — |
| **cred_gen**（A5/v1.5） | int/缺省 0=未知代际（存量记录兼容） | 0/缺失=未知（探测代际比对按通配处理不误拦） | add 有 key=1；provider-update replace/clear 在 CAS 闭包内 +1 | provider_fingerprint **排除该字段**（管理语义指纹不随凭据变）；probe 结果 stages/结果体附 gen 快照（D5 聚合消费面） | 409 cred_generation_conflict |
| retired_aliases | map（顶层） | — | alias 删除 | 视图 | — |

**已知缺陷单列（现状≠目标形；修复归属见右）**：
- A5 凭据事务：_handle_cloud_provider_update 在最终 CAS **之前** secrets_set/delete
  ——409 config_conflict 时凭据实际已变（#151 实测）。目标形=凭据写移入 CAS 成功
  后提交段+探测前重验版本；**独立凭据代际号**（provider_fingerprint 只哈希配置
  记录不覆盖密钥——推荐无秘密版本号）。归属线 A（A5，D1′ 首批）。
- A2 URL 路径：池 POST 对裸 base 拼出 /v1/v1 双前缀（#151 实测表）。目标形=
  upstream_face_path 单写口全调用方对齐（探测/保存/发现/直发/池发/双向桥）。
  归属线 A（A2 首批，fix/cloud-face-v1-prefix 已挂）。
- A4 属性写：tag 仅处理两布尔、context_window=null 不清除、0/false 不区分
  （#151 A4 实测）。目标形=**D2′ 统一配置面（§3）**。归属线 A（A4）。

## 2. 发现面（进程内候选缓存）与 D2′ 统一配置结构

**现状**：`_cloud_candidates: dict[str, list]`（server.py make_server 内（CloudRuntimeState 投影，P0-3），进程内存，重启即失
——按需重发现）；`_cloud_last_discovery`；_handle_cloud_discover 逐 provider 调
发现（:4117）、`:4133 _cloud_candidates[name] = ids`；providers 视图 candidates 投影
（cloud.py:284）。**候选≠启用**：候选进 enabled_models 需显式 enable（provider-models）。

**D2′ 目标形（用户裁决 2026-12-15：统一配置方式）**：
1. **能力属性唯一管理面=发现候选行**：自动发现（上游声明能力时随候选行带入
   caps）+手动覆盖（同一候选行编辑）——tag/add/AttrsModal 散路径收敛至候选行
   单写口 `POST /admin/cloud/provider-models`（扩展：caps 全字段可写、显式清除、
   0/false 区分——A4 缺陷目标形）；
2. **启用=三面单开关（v1.3 两态制，PC-1 钉死）**：候选行两态
   `candidate → enabled`——enable 写 enabled_models 即同时是**发布（/v1/models
   可见）+直路由+入池的同源开关**，无独立 published 态。依据：D2′ 裁决原文
   「启用/发布/入池按分离制（手填明确选择启用、停用同退发布/直路由/池）」中的
   分离制=候选↔启用的分离+停用三面同退，非三独立开关；三态系 v1.x 过度形式化
   （altasfabric-review 复核确认无异议）。**停用同退三面**（D2′ 裁决）；手填模型
   =add 候选行+显式选择启用（不自动发布）；
3. **floor 语义随之变更**：floor=enabled_models（specs 键仅作候选登记，不再自动
   可路由）——**存量迁移（PC-3 钉死）**：升级时 enabled_models ∪ specs 键快照进
   enabled_models；**显式迁移标记**（cloud.json schema 版本位/migration marker）
   执行一次为准，非仅靠幂等——防「用户手动停用 specs 源模型后被重启重跑并集
   复活」（违反禁自动启用精神）；**迁移不复活用户停用**写进实现判据；迁移前后
   /v1/models 与池引用 diff 报告入 PR；**别名/存量池引用兼容**：别名指向保留、
   池候选按 id 保留（引用失效如实 cloud_model_missing 不静默删）；
4. **缓存代际**：候选行带 `discovered_at`+配置代际；切地址/换凭据/删除重建同名
   provider 后旧候选不覆盖新代（A3 目标形）；**现状如实**：进程内缓存重启即失、
   无持久化（目标形见 §2.5，落地前两形态并存不并轨）；
5. **候选行持久化位置（D4 目标形，Mac 审计收编；PC-2 操作语义钉死）**：候选行
   形状 `{id, source, caps, discovered_at, gen}` 入契约——**`source: "discovered" |
   "user_added"` 字段位（v1.3）**；持久化落 cloud.json provider 记录 `candidates`
   区（write_cloud CAS 单写口管理）；进程内 `_cloud_candidates` 降为运行投影——
   重启后从持久层回放，不再整表易失。**老化操作语义（一句话钉死）**：每次
   discover 重跑整体覆盖候选区——未再现行淘汰，**仅作用于 `source=discovered`
   行；`source=user_added` 行（手填）只随显式 delete 移除，discover 永不淘汰**
   （防上游模型列表不含的手填候选被覆盖静默删除）；无后台定时器、无 TTL 字段；
6. **指纹覆盖域（v1.2 钉，Mac 增注采纳方案 a）**：config_fingerprint 为**管理
   语义指纹，覆盖域排除 `candidates` 区**——discovery 写不 bump 管理指纹：
   ① 不与并发管理编辑互挤 409（expected_config_fingerprint 失效面不扩大）；
   ② 探针「配置代际」不因发现漂移（发现≠管理变更）。双指纹方案（拆管理/发现
   两号）否决——保持单指纹契约面，仅收窄覆盖域；发现代际由候选行自带
   `discovered_at`/`gen` 承载。

**responses 直发声明位（v1.7 激活；原 D4′/0.1.38 预留位）**：provider 记录
`native_responses: bool`（缺省 false）——/v1/responses 形直发可服务性声明。
读投影=`RuntimeView.responses_native`（build_runtime_view：native_responses=true
且 enabled 的 provider 名集；读失败=空集 fail-closed——全量回桥语义）；
写口=模型发现统一配置面（归属 3b/3c，D2′ 域；激活过渡期配置文件手填为合法
声明形）；消费者=池转发分派（native 候选原形直发，D-Q38-1 传输分流——池
选择算法零改动）+dry-run/explain `responses_transport` 标注；
失败语义=直发上游错误原形透传不降级（D-Q38-2，声明失真暴露面=transport
标注+人工声明纪律+客户端原形报错，探活第五面随 3b，D-Q38-3）。
**能力盖帽（评审 Q38-4）**：S2 无状态门禁不动——native 候选本期同样只服务
stateless responses（stateful 体仍 400 unsupported_stateful_response），
native ≠ 全量 Responses API 能力，stateful 解锁须独立审视。
0.1.38-0.1.39 预留窗口的「零读取」为结构性未引用（原条款声称的契约测试钉
未落测试，v1.1 Q38 方案已注记）。

## 3. 双协议 URL/鉴权/OAuth/寻址/凭据边界

| 面 | 契约 |
|---|---|
| URL 规范化 | `upstream_face_path`（cloud.py:324）为 **URL 形单写口**：裸 base→拼 /v1+suffix；尾 /v1→直拼。转发拼接走 `_upstream_url` prefix+path 形，**path 形衍生 helper（`_anthropic_messages_path`、#152 `_openai_chat_path`（均 @ cloud_handlers.py，P0-3 迁入））为同一双约定规则的视图**——「单逻辑写口」非字面单函数。契约测试以 base×suffix 参数化矩阵钉对齐：**URL 形 path 段 == path 形 helper+suffix**（Mac 注记②判据）。全部调用方（探测/发现/直发/池发/双向桥）必须经此双形——A2 双前缀/少前缀缺陷（含池半边）的修复判据 |
| 鉴权 | `apply_upstream_auth`（cloud.py:365）单写口四站（池/直路/OAuth 切号/探针）；anthropic_auth 缺省 x-api-key；**探测/保存/实发同有效方案**（A2：update 探测传拟应用方案） |
| OAuth | `_cloud_credential`→`_cloud_oauth_pick`（字典序首可用）：OAuth token 覆盖静态 key；账号冷却=quota.AccountCooldownLedger（直路 429 唯一写口；池 429 不联动=#7）；**解释面禁实际选号**（#151 R2） |
| 寻址 | 直路由：`_resolve_direct_target`（@ cloud_handlers.py，P0-3 拆分迁入；profile 层先 cloud 层）；cloud 内 `resolve_cloud_model`（cloud.py:196：别名→spec 规范形→floor 命中）；`<source>/<model>` 显式寻址与字面碰撞=S5b #3 序（发现/路由同源） |
| 凭据提交 | secrets 唯一写口=cloud_mod.secrets_set/delete（C3 正则+模板拒收双门）；**已按目标形落地（v1.5 随 A5）**：凭据写移入 CAS 成功后提交段——预检 409/probe 400/CAS 复查 409 全部零凭据副作用（#151：被拒请求不得轮换活跃凭据）；**cred_gen 代际复查**：probe 时快照 gen、CAS 闭包内复查——probe 窗口内他方轮转凭据（仅 gen 变、指纹不变）→ 409 cred_generation_conflict，我方写不得覆盖他方轮转 |
| 发布面 | `_merged_model_view`（@ pools_http.py，P0-3 迁入）四源合并（engines/profiles/cloud 启用/池名）；S5b #3 碰撞消歧；无凭据/内部端点字段（脱敏） |
| 配置源联动（D3 目标形，Mac 审计收编） | **模型启用唯一事实源=cloud.json**（enabled_models/model_specs/aliases）；profiles.json（models 列表）与 bindings.json（单/双 base_url）为派生视图——加模型/启用动作必须联动写（profiles models 同步；bindings 缺 anthropic_base_url 时经 `PUT /admin/bindings` 回填）；直路由层序 `_resolve_direct_target` profile 先 cloud，派生漂移=联动缺陷非静默 |
| 缓存代际 | 候选=进程内（重启清）；持久=enabled_models/model_specs（cloud.json CAS）；config_fingerprint=**管理语义指纹（v1.2：覆盖域排除 candidates 区，见 §2.6）**；凭据代际号独立无秘密（A5） |

## 4. 七行状态表（G1 必填——逐行符号+目标用例）

| 行 | 现状符号 | 目标用例（现存/新增） |
|---|---|---|
| 发现 | _cloud_candidates @ server.py（:906 缓存/:4133 写点）、_handle_cloud_discover @ cloud_handlers.py（P0-3 迁入）、candidates 投影 @ cloud.py（:284） | test_cloud_http（发现族）+**新增**：A3 九场景（成功/空/部分/401/超时/过滤空/未知 provider/禁用/仅 anthropic）+代际覆盖 |
| 声明 | model_specs 经 provider-models tag 建 spec；floor_models @ cloud.py（:146） | test_cloud.py（specs 族）+新增：D2′ 候选行统一写（caps 全字段/显式清除/0/false） |
| 启用 | enabled_models+provider.enabled 分层 | test_cloud_http（enable/disable）+新增：停用同退三面（发布/直路由/池——D2′） |
| 发布 | _merged_model_view @ pools_http.py（P0-3 迁入） | test_models_endpoint+新增：同名/含斜杠/协议入口/D2′ 停用即隐 |
| 直路由 | resolve_cloud_model cloud.py:196、_resolve_direct_target @ cloud_handlers.py（P0-3 迁入） | test_d4_source_addressing 27 例+新增：floor 变更后未命中如实 |
| 入池 | build_runtime_view @ pools.py（:310）cloud_models=enabled_models | test_pools_dataplane 49+新增：D2′ 停用→cloud_model_missing 如实 |
| 可用 | probe @ cloud.py（:397，stages/grade 分级） | test_0129_pools_probe+新增：连接/列模型/指定推理/时间/配置代际**分列记录**（A3 目标形）+**按模型聚合（D5 目标形，Mac 审计收编）**：探活取启用模型全集逐个试、任一通过即 provider available；per-model 明细入 stages（现状 enabled_models[0] 单点偏差=auth_failed 误报根因） |

## 5. D1′ 批次边界（Mac 注记③收编，2026-12-15；PC-4 池半边记名 v1.3）

| 批 | 内容 | 归属/载体 |
|---|---|---|
| 首批 | D1+D2（URL /v1 前缀，直路半边：discover+云端分支两处） | **PR #152（已合入 main 8ded822）** |
| 首批（续） | **A2 池半边（PC-4 记名，不留「谁顺手谁修」）**：池转发分支 URL 归一——触 pools_http.py（P0-3 拆分后=共享协调面）或 server.py 池分支 | **独立小 PR（P0-3 合入后）**，线 A 主写+file-touch 预告先行（协调点清单） |
| 二批 | A5 凭据事务+**凭据代际号（独立无秘密版本号）**同步落地 | Mac，设计入本契约 §1/§3 行 |
| 三批 | A1/A3/A4/A6 随 §2 D2′ 统一配置面实施（两态制+source 字段位+迁移标记按本契约执行） | Mac |

线 B（vince-pc）对批次序**无异议**（D1′ 已批「A1-A6 全覆盖分批合入」框架内的执行
序；A2 池半边载体文件为共享协调面，file-touch 预告先行）。用户如重排序以用户裁决为准。

## 6. 签认

| 方 | 状态 | 日期/SHA |
|---|---|---|
| vince-pc（起草） | ✅ | acbcab4 后本稿 |
| Mac（线 A 签认） | ✅ **@2ce93cf → v1.1 随头 @bd9e89f → v1.2 增认 @d2b8b19（08:50Z）**；v1.3=PC 吸收稿，**增认待办**（delta：两态制+source 字段位+迁移标记+池半边记名+行号修正，零语义面新增） | 2026-12-15 |
| altasfabric-review（整体层） | ✅ **v1.2 通过（2026-12-15 四件回执）**；v1.3 即其 PC-1..5 吸收稿（PC-1 两态复核无异议） | 2026-12-15 |

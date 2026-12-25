# S2 实施方案 v1.1 · 差异预览与冲突处置（FR-25 / AC-25 / AC-25a / T-25）

[phase-5.md §S2](phase-5.md) · [S1 方案](s1-profile-export-design.md)（已收束，0.1.64）· D7 裁决（progress.md 权威行）：手动文件交换、部署事实单向 Mac→Linux、合成双向注入用例保留、主向验证 Mac→Linux。

> **v1.1 修订**（吸收两链方案票）：Mac 交接面 #239 comment-8073235755 四钉——J4 对账四元组实现位=P1 服务端内存权威表；J5 排除域回显口径=P3 字段缺省+UI 明示（不引占位串）；J6 适用性职责显式化一句（见 P6 末）；J7（400 首错格式）随实现 RED 前定形。整体层 #239 comment-8073247540 五钉——S2-P1 integrity 五态字典 `unknown` 为正常态仅 corrupted/external_unversioned 409+revisions 含 pools 四域；S2-P2 悬空依赖源=pools kind=profile 候选 `model` 字段非 bindings+五组静态唯一归属行级禁用+added 默认不勾选并补 action `add`；S2-P3 413 按解析后 file_raw UTF-8 字节判（锁外）+e2e 计数豁免 preview 自身 POST；S2-P4 内存表惰性清理/上限/存完整变更集+路由字面落 server.py do_POST 体内+general 线认领；S2-P5 preview 基线漂移返 200 新代不 409+selections 400 矩阵+models 条目内重复拒+`_validate_profiles` 双 false 已核实（删「若届时」）。
>
> **v1.2 修订**（Mac v1.1 复核 #239 comment-8073365640：J5/J6 达设定稿；J4 补展示面——v1.1 误将 J4 映射为服务端权威表，那只是标识绑定权威性，对账四元组的**用户展示面**未落文）：**J4 展示面选定=服务端 `file_meta` 回显**（选项 A）——preview 响应加 `file_meta: {file_sha256, exported_at, source_version, entry_count}`，SHA256 为服务端计算值（与标识绑定同源，用户所见即所绑）；向导确认行并排展示**对账四元组**：文件 SHA256（前 12 位+可展开全文）+`exported_at`+`source_version`+目标实例标识与四域 revision（J6 勾认同区），UI 不再自行解析文件头展示（单权威来源）。补充实现期澄清（整体层同意实施票 4 条）：J5 不回显仅 UI 投影层——内存权威变更集替换条目**保留本机真实 credential_ref**（防 S3 apply 覆盖丢凭据引用），内存 dict 存独立未裁剪对象；preview 重发**不取 useSaveGuard 锁**只走 seq 闸（锁键留 S3 apply）；`config_version` 字符串与内容摘要**分字段存**；`added` 取消勾选=从 selections 移除该 id（RED 钉死）。

## 迁前审视（按 migration-review.md；家族审视承 S1 方案同款，此处只列 S2 增量项）

- **A 清单合并说明（P6-①）**：A01–A12 均已关闭不重开；**A07 配置统一与「模型库原地只引用」边界**为本包保留约束——S2 导入与 S1 导出同口径：只含模型标识字符串引用，不携带模型文件路径、模型库文件内容或包目录引用；导入预览不新建任何模型库文件。
- **纳入**：新增受保护端点 `POST /admin/config/import/preview`——登载 `docs/architecture/af-native-api-contract.md` + `tests/test_af_native_contract.py` 双向比对同步（**S2-P4：路由字面 `elif path == "/admin/config/import/preview":` 必须写在 `server.py` 的 `do_POST` 体内**——契约提取只扫该处字面，二级分发会报幽灵行红）。标识仅驻内存（惰性清理+容量上限，S2-P4），不引入持久化面。
- **复用**（不新造）：`_validate_profiles`（config_handlers.py）/`config.profile_id_valid`/`config.case_collisions`/保留命名空间/模型校验；`GET /admin/config/version`（实例+**四域 revision（profiles/bindings/keys/pools）**+完整性）为预览基线来源；W3 `useSaveGuard`/`dirtyForm`/Shell 离开守卫。
- **保留**：S1 导出卡与校验器原样；导入向导为 SettingsWorkbench 新增区。
- **延期**：S3 apply/status/恢复链全部后置（本方案仅落 preview 契约与标识，apply 侧只写明消费约束）；Linux→Mac 回向按 D7 收窄为重审窗口。
- **不适用**：自动传输（D7 手动文件交换）；凭据迁移（禁按源机名自动认领凭据——新增条目默认无凭据引用）。
- **fixture 脱敏红线**：公开仓 fixture 只用 synth-*/e2e-* 合成名；跨端真实样本只进 SHA256+字节长+脱敏摘录（J1 同款），本体不进公开仓、不进评论附件。
- **实现线归属（S2-P4）**：本实现文件归 core（gateway）与 console 并集 → **general 全局线**（当前 open PR 仅 #239，无冲突）。

## 设计（六钉）

### P1 端点定形：POST /admin/config/import/preview（受保护，零写）

- 请求体：`{"file_raw": "<原始文件全文，UTF-8 字符串>", "selections": [{"id": "<文件内 ID>", "action": "add"|"keep"|"rename"|"replace", "rename_to": "<新 ID，仅 rename 时>"}]}`；`selections` 缺省=空选择（首次预览；`add`=added 条目勾选导入）。
- 处理序（**S2-P3：原始解析+文件校验在 `_ADMIN_WRITE_LOCK` 之外**——锁内只做读版本+分组+标识，缩短写锁占用）：① `file_raw` 按**解析后 UTF-8 字节**限长判定（413；HTTP `Content-Length` 因 JSON 转义膨胀 1.2–2 倍不可作准）；② 服务端原始校验**先于任何本机配置读取**（严格拒：五顶层键白名单/schema_version 未知/atlasfabric_export 旧名互斥/重复对象键（`object_pairs_hook` 拒）/条目级白名单/ID 规则+`case_collisions`+保留命名空间/**models 同条目数组内重复拒**（S1 对齐，`object_pairs_hook` 管不到数组）/1 MiB+500 条上限/空集拒）；③ 锁内读 `GET /admin/config/version` 同源数据（目标实例+**四域 revisions（含 pools）**+内容摘要+`read_integrity` 相关域态）与本机 profiles；④ 五类分组（P2）+selections 处置（P3）产最终变更集；⑤ 生成预览标识返回。
- 响应体：`{"preview_id": "<opaque>", "expires_in": 900, "file_meta": {file_sha256, exported_at, source_version, entry_count}（v1.2 J4 展示面）, "target": {instance, revisions: {profiles, bindings, keys, pools}, integrity: {<相关域>: <态>}}, "groups": {added|identical|conflict|blocked|local_only: [...]}, "impacts": {<替换项>: {pools_refs: [...], ...}}, "changeset": {...最终候选对象（含本机补全后全字段，排除域按 J5 口径缺省）...}, "differs": <bool>}`。
- 错误码：400 非法文件/非法 selections（首错格式 {code, field_path, message}——**J7 随实现 RED 前定形**）；413 超限（按解析后字节）；**409 仅当相关域完整性=corrupted 或 external_unversioned**（S2-P1：`read_integrity` 六域×五态，`unknown`=文件未部署/无基线的**正常态**——新实例照常预览，不得挡死）。
- 预览标识（**J4/S2-P4 选定=服务端内存权威表**）：config_handlers 域模块级 dict，preview_id → {目标实例标识, 原始文件 SHA256, **完整 config_version（四域 revision+内容摘要）**, 依赖代, selections 全量, **完整服务端最终变更集**（S2-P4：S3 apply 仅凭 preview_id 取用，**禁信前端回传 changeset**）}；**惰性清理过期项+容量上限 256 条+`time.monotonic()` 计时**（S2-P4：只判不删会无限涨）；有效期 15 分钟，重启失效；每次调用生成新标识（同文件同选择幂等同变更集新标识）；任一输入变化=新调用=新预览。
- 基线漂移语义（S2-P5）：**preview 是只读重算，预览间基线变化返回 200+新代数据**（新 revision 进新标识），不做 409（409 留给 S3 apply 的锁内重验）；UI 以 revision 变化判「预览已失效」提示重预览。
- 零写断言（S2-P3 修正口径）：e2e **「除 preview 自身 POST 外其余非 GET 请求=0」**（S1 全局计数会把 preview 自身计入恒失败）+ **服务端隔离临时 root pytest 直接断言四域 revision 与磁盘配置字节严格不变**。

### P2 五类分组（FR-25 服务端核；S2-P2 静态唯一归属）

分组按**客观关系唯一静态归属**（条目落哪组与用户后续点击无关，杜绝点击跳组/重复出现）；动作可行性用**行级 `action_block`/`replace_allowed`** 表达。仅比较 id/kind/models 三个可移植字段（本机字段差异不计入）：

| 组（静态判定） | 判定 | 允许 action（行级禁用表达） |
| --- | --- | --- |
| `added` | 文件有、本机无同 id | `add`（默认**不勾选**）/`rename` |
| `identical` | 同 id+kind+models | 无（只读「无差异」；重复导入禁用提交的底座） |
| `conflict` | 同 id+kind、models 不同 | `keep`（默认）/`rename`/`replace`（`replace_allowed=false` 时行级禁用） |
| `blocked` | 同 id 但 kind 不同，或本机 `source=="builtin"`（受保护内置） | `keep`/`rename`（禁原位替换） |
| `local_only` | 本机有、文件无 | 无（原样保留展示——**不构成删除指令**） |

- **悬空依赖源（S2-P2 硬纠偏）**：bindings 实码只绑 URL→profile ID（**无 models 字段，不引用模型**）；真正引用模型的是 **pools 中 `kind=="profile"` 候选**：`c["profile"]==pid and c["model"] in removed_models`（字段名 `model`，config.py:415-427）；**启用池内**启用候选引用被删模型=悬空（候选 `enabled` 缺省继承池），禁替换。
- 改名目标新 ID 过全量冲突检查（`profile_id_valid`+`case_collisions`+保留命名空间+与本机及本批改名互撞）；rename_to 已存在入行级禁用+提示（不跳组）。
- 默认全保留本机（空选择/无差异=`differs=false` 禁用提交）。

### P3 本地补全（目标端组装→`_validate_profiles`）

- 新增/改名（action=add/rename）：组装完整候选——`source=user`、`enabled=false`、`default_route=false`、`ingress.openai=false`+`ingress.anthropic=false` 均显式、无凭据引用（credential_ref 缺省）；组装后调 `_validate_profiles`（**S2-P5：:563-569 已核实 enabled=false+双 ingress=false 完全合法——「若届时校验要求启用协议」括号删除，本期不做协议选择 UI**）。
- **J5 回显口径**：changeset 新增/改名条目**不含** `credential_ref` 字段，UI 显示「无（待本机配置）」；显式替换条目标注「沿用本机（值不回显）」——不回显任何占位串（防误复制进配置/日志；与 S1 排除键不回显同源）。
- identical：跳过保留全部本机字段。显式替换（action=replace）：**只变更 models**；本机 ingress/enabled/source/note/credential_ref/default_route 全保留；替换前核对 **pools 引用**（P2 口径）列影响清单，悬空依赖时该行 `replace_allowed=false` 拒绝。
- 文案（S2-P5）：预览阶段新增条目提示「**将导入为禁用条目（未写入）**」——不得用「已导入」（写入归 S3）。
- 地址属 bindings 域不入 profile；需要额外配置引导回本机编辑器独立完成再重新预览。

### P4 前端导入向导（SettingsWorkbench「Profile 导入（跨机恢复）」区）

- 流：选文件→客户端预检（S1 `validateProfileExportFile` 复用，bytes/限值/结构先行拒不触网；**换文件=重置为空选择+自动重预览**）→POST preview→五组渲染（P2 表控件）→逐条选择→确认行（影响范围+pools 引用清单+「可恢复基线=当前四域 revision」+J6 并排勾认）→提交仅当 `differs=true` 且标识有效。
- **重发并发语义（S2-P6 硬纠偏）**：每次选择变更即重发 preview，**不得用 in-flight 锁直接 return**（会吞掉最后一次点击致勾选态与预览不一致）——改**递增 seq 序号闸**：请求带自增 seq，响应仅最新 seq 生效，迟到响应静默丢弃。
- 失效语义：文件更换（自动重预览）/目标实例或 revision 变化（/admin/config/version 轮询发现）/15 分钟过期→显式「预览已失效，请重新预览」并禁用提交；「重新预览」一键重跑当前选择。
- 守卫：挂载即 `dirtyForm` 注册+Shell 离开守卫；`useSaveGuard` 注册 `import-preview` 键；取消/离开/刷新=零写零上游。可达性：五组 role=group+aria-label；错误 role=alert（400/409/413 分文案）；确认行 role=status；双禁用（请求中+无有效标识）。

### P5 契约与测试归属

- 契约：`af-native-api-contract.md` 登载 preview 端点；`test_af_native_contract.py` 双向同步（**路由字面落 `server.py` do_POST 体内**——S2-P4 硬约束）；`api-spec/openapi.yaml` 不动。
- 网关 pytest（TDD RED→GREEN）：①服务端原始校验矩阵（S1 客户端 15 例对齐+服务端独有：重复对象键拒/413 按 file_raw 字节/409 仅 corrupted+external_unversioned/`unknown` 正常态可预览/selections 非法 400 矩阵/models 条目内重复拒）；②五组静态归属每类≥2 例（identical 不因本机字段差异误报；builtin/kind 异入 blocked）；③悬空依赖=pools 候选 `model` 字段口径+enabled 阻断；④补全表逐行+`_validate_profiles` 双 false 合法回归；⑤改名冲突/互撞/保留命名空间；⑥标识表（过期惰性清理/256 上限/monotonic/存完整变更集）；⑦**基线漂移确定性用例**（两次 preview 间注入 PUT→第二次返回 200 新代新标识）；⑧隔离临时 root 四域 revision+磁盘字节零变断言。
- console vitest：状态机（空→预览中→已预览→已失效）/seq 闸（慢响应迟到丢弃、最后一次点击生效）/换文件重置+自动预览/`differs` 禁用/失效三触发/客户端预检失败不触网/added 默认不勾选。
- e2e（AC-25a 链）：种子合成夹具→空选择预览（differs=false 提交禁用）→added 勾选（action=add）+改名（新对象禁用+无凭据+**除 preview 自身 POST 外非 GET=0**）→「已存在改名后对象」夹具同映射再预览→identical 无差异。附取消零写与 413 文案链。冷空 root 复跑沿 S1 M1 教训（种子 PUT 后无条件重读）。
- 双端验收：AC-25 两端各建同名异值/同名同值/独有条目——用例本体合成夹具；真实形态核对按脱敏摘录形式（SHA256+字节长）记录，本体不进仓。

### P6 取证、D7 对齐与审视记录

- 主向验证=Mac→Linux（D7 条款①）：真实样本传递路径验证在双端验收时，Linux 侧记录 SHA256+字节长+脱敏摘录入台账。
- 合成双向注入保留（D7 条款②）：preview 无方向概念（文件内容+目标本机状态为唯一输入），本地合成双向注入用例照常。
- 审计：预览仅服务端访问日志，不新增持久化记录。
- **适用性职责显式化（J6=J3 闭环）**：文件可读性（schema_version 校验、source_version 仅诊断）由预览端点校验层负责；**来源与目标实例的匹配核对由用户在向导确认行显式完成**——UI 将文件 `source_version` 与目标实例版本并排展示并要求勾认，系统不做自动匹配、不代判适用性（phase-5 §S1「来源由用户核对」的 S2 落点）。
- **进入实现的最小记录（P6-③）**：设计状态=两链有保留同意（本 v1.1 落文后增量抽查放行）｜裁决日期与范围=D7 2026-12-25 同步方式+本方案全域｜保留项=A07 只引用边界/合成双向注入用例保留/J7 400 首错格式随 RED 定形｜必验平台与隔离方式=vince-pc Linux（chrome e2e 隔离 root+vitest 隔离 jsdom+网关 pytest 隔离临时 root）+Mac darwin 终审（不碰生产）｜回退动作=revert 单 PR（预览链零写零持久化，回退不破坏既有端点）｜负责端=vince-pc Atlasfabric-F4（general 全局线认领）。

## AC-25 / AC-25a 归属表

| AC 条 | 归属 | 取证 |
| --- | --- | --- |
| 默认保留（空选择零变更/提交禁用） | e2e+vitest | differs=false+零写计数（豁免 preview 自身 POST） |
| 改名碰撞 | pytest+vitest | rename_to 已存在行级禁用+提示 |
| AC-25a 尾段（同映射再预览无差异——R2 幂等：rename_to 本机已存在同内容非 builtin→skipped_identical 不入变更集；撞不同内容才冲突） | pytest+e2e | 夹具用例（归属 S2——整体层实现票裁定，不依赖 S3 apply） |
| 缺引用（悬空依赖阻断替换） | pytest+e2e | pools 候选 `model` 引用清单+enabled 阻断 |
| 取消 | e2e | 离开守卫+零写计数 |
| 替换影响清单 | pytest+vitest | pools 引用逐条 |
| 两次相同导入（重复无差异禁用） | e2e | 第二次 identical+提交禁用 |
| 修改文件/切换实例后旧确认失效 | vitest | 失效三触发+seq 闸 |
| AC-25a 空选择→add+改名→禁用+无凭据+零写→同映射再预览无差异 | e2e | 全链断言（P5） |

## 交付与回退

- 交付：gateway（server.py 路由字面+config_handlers preview 处理器+分组/补全纯函数核+内存标识表，纯标准库）+ console（导入向导+复用件）+ 契约登载 + 三层测试。版本位=0.1.65 发版位（实现评审通过后走发版 SOP）。
- 回退：预览链零写零持久化——网关回退=不挂载 preview 路由（前端入口随特性位隐藏）；契约登载为追加行，回退不破坏既有端点。客户端预检失败即短路；网关不可用时向导显式报错不降级写。

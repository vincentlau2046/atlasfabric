# S2 实施方案 v1 · 差异预览与冲突处置（FR-25 / AC-25 / AC-25a / T-25）

[phase-5.md §S2](phase-5.md) · [S1 方案](s1-profile-export-design.md)（已收束，0.1.64）· D7 裁决（progress.md 权威行）：手动文件交换、部署事实单向 Mac→Linux、合成双向注入用例保留、主向验证 Mac→Linux。

S2 = 目标端（Linux 生产机）把 S1 导出文件解析为**五类差异**，逐条处置（保留/改名/显式替换），产出可被 S3 应用链消费的**预览标识**。本方案只做预览与选择，**零配置写入、零上游请求**（写入归 S3 apply）。

## 迁前审视（按 migration-review.md；家族审视承 S1 方案同款，此处只列 S2 增量项）

- **纳入**：新增受保护端点 `POST /admin/config/import/preview`——登载 `docs/architecture/af-native-api-contract.md`（原生端点族单一事实源）+ `tests/test_af_native_contract.py` 双向比对同步（S1 零新端点，本项为 S2 最大契约增量）。标识仅驻内存（单实例语义，重启失效），不引入持久化面（持久化准备记录归 S3，按 phase-5 §S3-1 边界）。
- **复用**（不新造）：`_validate_profiles`（config_handlers.py:533）/`config.profile_id_valid`/`config.case_collisions`/保留命名空间/模型校验=目标端组装后调用现有校验器（phase-5 §S2 本地补全表）；`GET /admin/config/version`（实例+三域 revision+完整性）为预览基线来源；W3 `useSaveGuard`/`dirtyForm`/Shell 离开守卫照常接入导入向导。
- **保留**：S1 导出卡与其校验器原样；导入向导为 SettingsWorkbench 新增区，不改动导出卡行为。
- **延期**：S3 apply/status/恢复链全部后置（本方案不给 apply 预留行为，仅落 preview 契约）；Linux→Mac 回向按 D7 收窄为重审窗口。
- **不适用**：自动传输（D7 裁决手动文件交换）；凭据迁移（S1 已排除，S2 禁止按源机名自动认领凭据——新增条目默认无凭据引用）。
- **fixture 脱敏红线**：公开仓 fixture 只用 synth-*/e2e-* 合成名；跨端真实样本只进 SHA256+字节长+脱敏摘录（J1 同款），文件本体不进公开仓、不进评论附件。

## 设计（六钉）

### P1 端点定形：POST /admin/config/import/preview（受保护，零写）

- 请求体：`{"file_raw": "<原始文件全文，UTF-8 字符串>", "selections": [{"id": "<文件内 ID>", "action": "keep"|"rename"|"replace", "rename_to": "<新 ID，仅 rename 时>"}]}`；`selections` 缺省=空选择（首次预览）。
- 处理序（单配置锁内完成，保证分组与标识同代）：① 服务端原始字节校验**先行**（严格拒：五顶层键白名单/schema_version 未知/atlasfabric_export 旧名互斥/重复对象键（`object_pairs_hook` 拒——浏览器 JSON.parse 会静默覆盖，服务端必须对原始文本执行）/条目级白名单/ID 规则+`case_collisions`+保留命名空间/models 校验/1 MiB+500 条上限/空集拒）——文件校验先于任何本机配置读取比对；② 锁内读 `GET /admin/config/version` 同源数据（目标实例标识+三域 revision+内容摘要+完整性）与本机 profiles；③ 五类分组（P2）；④ 按 selections 应用处置（P3）产出最终变更集；⑤ 生成预览标识返回。
- 响应体：`{"preview_id": "<opaque>", "expires_in": 900, "target": {instance, profiles_revision, bindings_revision, keys_revision, integrity_ok}, "groups": {added|identical|conflict|blocked|local_only: [...]}, "impacts": {...替换项引用影响...}, "changeset": {...最终候选对象（含本机补全后全字段）...}, "differs": <bool 最终变更集是否非空>}`。
- 错误：400 非法文件（服务端校验拒，附首错+字段路径）；409 完整性异常（integrity_ok=false 时拒绝预览——异常基线上做差异无意义）；413 超限（与 400 分列，便于 UI 文案区分整体拒因）。
- 预览标识绑定：目标实例+原始文件 SHA256+三域 revision 与内容摘要+依赖代+selections 全量+最终变更集摘要；有效期 15 分钟；**仅内存** dict（重启即失效）；每次调用生成新标识（旧标识不主动吊销，过期自然失效；同文件同选择重复调用幂等返回同变更集、新标识）。任一输入变化=新调用=新预览（UI 层旧确认随之失效）。
- 零写断言：处理器不触任何配置 PUT/写锁升级；e2e 以全局非 GET 请求计数取证（S1 M3 同款口径）；无上游 fetch（不 fetchUpstreamsLayered）。

### P2 五类分组（FR-25 服务端核）

单读本机 profiles 快照后，对文件内每条目分组（仅比较 id/kind/models 三个可移植字段——**禁止因本机字段不同计入差异**）：

| 组 | 判定 | UI 处置 |
| --- | --- | --- |
| `added` 新增 | 文件有、本机无同 id | 勾选导入（默认勾选）；或 rename |
| `identical` 相同 | 同 id+kind+models | 只读展示「无差异」，不可选（重复导入无差异禁用提交的底座） |
| `conflict` 同名差异 | 同 id+kind、models 不同 | 三选：保留本机（默认）/改名导入/显式替换 |
| `blocked` 缺本机依赖 | 替换/改名后存在悬空依赖（现有绑定或池引用指向将删除的模型；受保护内置对象；kind 不同的同 id 条目） | 禁原位替换，二选：保留/改名；替换项列出引用它的本机绑定与池清单 |
| `local_only` 仅本机存在 | 本机有、文件无 | 原样保留展示「本机独有」——**不构成删除指令**，不可选 |

改名目标新 ID 过全量冲突检查（`profile_id_valid`+`case_collisions`+保留命名空间+与本机及本批改名互撞）；改名碰撞（rename_to 已存在）入 `blocked` 提示。默认全保留本机配置（空选择=零变更，`differs=false` 禁用提交）。

### P3 本地补全（目标端组装→`_validate_profiles`，phase-5 §S2 补全表逐行落）

- 新增/改名导入：目标端组装完整候选——`source=user`、`enabled=false`、`default_route=false`、`ingress.openai=false`+`ingress.anthropic=false` 均显式、无凭据引用（credential_ref 缺省）；组装后调 `_validate_profiles`（若届时校验要求启用协议，该要求在预览 UI 显式暴露由用户选择，不得静默代选）。
- identical：跳过，保留全部本机字段（仅比 id/kind/models，本机字段差异不构成重复导入理由）。
- 显式替换（conflict 内用户选 replace）：**只变更 models**；本机 ingress/enabled/source/note/credential_ref/default_route 全保留；替换前核对该 id 现有绑定与池引用，列出删除模型影响清单，存在悬空依赖时该选择入 `blocked` 拒绝。
- 地址属 bindings 域：不入 profile（S1 已排除地址形键）；需要额外配置时 UI 引导回本机编辑器独立完成再重新预览，不在向导内代做。
- 新增禁用条目确认行显示「已导入，待本机配置」，不得报告已可推理（S3 应用后亦同口径）。

### P4 前端导入向导（SettingsWorkbench「Profile 导入（跨机恢复）」区，W3 守卫接入）

- 流：选择文件→**客户端预检**（复用 S1 `validateProfileExportFile`，bytes/限值/结构先行拒，不触网）→POST preview（file_raw+空选择）→五类分组渲染（上表处置控件）→用户逐条选择（每次变更即重发 preview 换新标识，请求内联防抖）→确认行（影响范围+「可恢复基线=当前三域 revision」提示+S3 前瞻：实际应用在下一步）→提交按钮仅当 `differs=true` 且标识未过期可用。
- 守卫：向导挂载即 `dirtyForm` 注册、离开经 Shell displayedRoute 守卫（W3 口径）；`useSaveGuard` 注册 `import-preview` 键防双击重发；取消/离开/刷新=零写入零上游请求。
- 失效语义：文件更换/目标实例切换（/admin/config/version 轮询发现 revision 变化或实例变更）/15 分钟过期→UI 显式标「预览已失效，请重新预览」并禁用提交（旧确认不静默复用）；「重新预览」按钮一键重跑当前选择。
- 可达性：分组区 role=group+aria-label 五类分列；错误走 role=alert（400/409/413 分文案）；确认行 role=status。与 S1 导出卡同款双禁用（请求中+无有效标识）。

### P5 契约与测试归属

- 契约：`af-native-api-contract.md` 登载 `POST /admin/config/import/preview`（请求/响应/错误码/零写语义）；`test_af_native_contract.py` 双向比对同步；`api-spec/openapi.yaml` 不动（InferFabric 冻结快照，本端点为 AtlasFabric 原生族）。
- 网关 pytest（TDD RED→GREEN）：服务端原始校验矩阵（复用 S1 客户端 15 例对齐+服务端独有：重复对象键拒/413/409 integrity 异常拒预览）；五类分组每类至少 2 例（含 identical 不因本机字段差异误报）；补全表逐行 1 例；改名冲突/互撞/保留命名空间；标识绑定与过期（可注入短 TTL）；锁内同代断言（预览期间并发 PUT 后 revision 不匹配→409 或新代重算，取「拒绝并要求重预览」）。
- console vitest：向导状态机（空→预览中→已预览→已失效）/选择→重预览刷新/`differs` 禁用条件/失效语义三触发/客户端预检失败不触网。
- e2e（Playwright，AC-25a 链）：种子合成夹具→空选择预览（differs=false 提交禁用）→选改名（新对象禁用+无凭据+**写入零次**=全局非 GET 计数 0）→「已存在改名后对象」夹具同映射再预览→无差异（identical）。附取消零写与 413 文案两链。冷空 root 复跑口径沿 S1（M1 教训：种子 PUT 后无条件重读）。
- 双端验收：AC-25 两端各建同名异值/同名同值/独有条目——用例本体合成夹具；Mac/Linux 生产实例真实形态核对按脱敏摘录形式记录（SHA256+字节长），本体不进仓。

### P6 取证与 D7 对齐

- 主向验证=Mac→Linux（D7 条款①）：跨端真实样本的传递路径验证发生在 Mac（导出）→Linux（导入预览）双端验收时，Linux 侧记录文件 SHA256+字节长+脱敏摘录入台账。
- 合成双向注入保留（D7 条款②）：preview 实现不按方向硬编码（无「源机/目标机」概念入代码——文件内容与目标本机状态是唯一输入），本地合成夹具双向（A→B/B→A 文本形）注入用例照常。
- 审计：预览操作仅记服务端访问日志（现有 admin 鉴权日志），不新增持久化记录（S3 apply 才有审计语义）。

## AC-25 / AC-25a 归属表（P3-① 同款）

| AC 条 | 归属 | 取证 |
| --- | --- | --- |
| 默认保留（空选择零变更/提交禁用） | e2e+vitest | differs=false 断言+零写计数 |
| 改名碰撞 | pytest+vitest | rename_to 已存在入 blocked |
| 缺引用（悬空依赖阻断替换） | pytest+e2e | 绑定/池引用影响清单+拒绝 |
| 取消 | e2e | 离开守卫+零写计数 |
| 替换影响清单 | pytest+vitest | 引用绑定与池列表逐条 |
| 两次相同导入（重复无差异禁用） | e2e | 第二次 identical+提交禁用 |
| 修改文件/切换实例后旧确认失效 | vitest | 失效三触发 |
| AC-25a 空选择→改名→禁用+无凭据+零写→同映射再预览无差异 | e2e | 全链断言（上 P5） |

## 交付与回退

- 交付：gateway（config_handlers 域：preview 处理器+分组/补纯函数核+内存标识表，纯标准库）+ console（导入向导+复用件）+ 契约登载 + 三层测试。版本位=0.1.65 发版位（随实现 PR 评审通过后走发版 SOP）。
- 回退：预览链零写零持久化——网关回退=不挂载 preview 处理器（前端向导入口随特性位隐藏）；契约登载为追加行，回退不破坏既有端点。客户端预检失败即短路，网关不可用时向导显式报错不降级写。

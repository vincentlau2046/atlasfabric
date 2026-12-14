# 0.1.35 块计划 — Q03 模型池与路由（#21 两契约出证+六核对面+三持续项复审）

> SDD 计划（spec=roadmap-review.md 80f28cf 裁决版第二批+风险表；基点 main 88a9d39）。
> 主写 vince-pc（网关与协议回归）；Mac 评审交互与契约、验候选顺序/开关/真实用户路径；
> 跨域测试改动由对应验收端复核（裁决④）。
> 状态：**获准（2026-12-15，Mac fabric-reviewer PR #145 回执）**｜范围=本计划全部
> 纳入项｜裁决=三裁决点全按推荐（A02-延伸延期 Q09/Q12、N13 裁 a 云面最小实现、
> #3 保留+契约钉死）+T4b 裁纳入最小实现+PoolsPage.tsx 保留不删（P2 岛页面壳）｜
> 收编=T1 RED 加「OAuth 切号×bearer 不回写」专例；Review Focus=anthropic-version
> 断言须钉**桩上游显式收到该头**（防桩宽松假绿）｜必验=Linux 全量+Mac darwin
> 同件+交互实测｜回退=字段缺省即旧行为，单 PR revert｜负责端=vince-pc。

## 迁前审视（migration-review.md 规则；裁决先于实施）

**基线与范围**：AF=main `88a9d39`（0.1.34 已发布闭环）；IF=冻结快照（v7.12.47 锚定，
api-spec/openapi.yaml=6e72775 快照）。本次边界（一句用户操作）：用户把一个仅认
Bearer 的 Anthropic 协议 MaaS 上游配进池/直路，请求完整走通且形状正确；池六核对
面（选择/写入/重读/试算/实发/请求记录）在失效候选、媒体回落、含斜杠 ID、同名跨
源/池、开关与策略组合下行为可追溯。输入：/v1/messages、/v1/chat/completions、
/v1/responses 入站；池配置 CAS 写；输出：上游转发+响应/信封+请求账。状态写入者：
pools/providers/upstreams 配置域（既有 CAS）+请求账（只增）。外部依赖：真实上游
鉴权面（桩仿真）。必须保留的失败行为：409 零写入、400 终止不回落、429 目标级冷
却、no_route 404、畸形信封 I18 双协议。

| 清单 ID | 代码/可复现证据 | 本次处置 | 理由/影响 | 验收/重审 |
|---|---|---|---|---|
| A02 · P0 路由契约 | api-spec 11 操作全注册+契约测试钉零缺口（test_openapi_contract）；console model-pools.ts 11 消费齐 | **保留现状** | IF 宿主族契约对账已闭环；`raw` 生成型 `Record<string,never>` 为裸 object 生成缺陷，消费层已按 `Record<string,unknown>` 投影无行为影响 | 生成器改进延期 Q12（旧 API/类型对齐窗口），本块不动 |
| A02-延伸 · AF 原生 /admin/pools* 域未入 openapi | pools.ts 8 端点（GET/PUT pools、catalog、validate、dry-run、status、servable-models、real-test）不在 spec；spec 头注=IF 冻结快照语义 | **延期（裁决点交评审）** | 补录需先裁「AF 自有域契约源」归属（IF 快照≠AF 自有域源，混入破坏快照语义）——推荐 Q09/Q12 以独立 AF 契约源处理；本块契约出证以**测试为证**（不写 openapi.yaml） | Q09/Q12 重审；Mac 评审可提前裁决 |
| A03 · P0 模型池写入 | CAS 全量替换+字段级开关（块4）；validate_pools 未知字段 round-trip；real-test/dry-run/409 零写入测试在位（test_pools_admin 10、dataplane 40） | **保留现状+出证补强** | 四验收（冲突不覆盖/未知字段保留/旧预览不启用/开关不回传全量）已有测试锚；本块在六核对面矩阵中按缺口补例 | T5 矩阵出证 |
| A08 · P0 网关接管 | 池面转发复用 run_attempts+CooldownStore+动作表（MP03-09 交付） | **保留现状** | 本块不触生命周期/设备锁 | 不适用 |
| A09 · P1 路由页验证 | e2e pools.spec F03 三断言+异常态两景（0.1.34 T6 终修态） | **保留现状** | F04/F05/F03a-c 已覆盖首页队列与异常态 | Mac 交互评审按需补例 |
| N13（池 SDD）· 媒体回落 | pools.py:33 `vision 恒 False`（无 VL 元数据源不排除）——**前提部分过时**：cloud.py routable_caps 已有 supports_vision 元数据（0.1.30 model_specs caps） | **纳入（裁决点交评审）** | 推荐云面最小实现：带图请求排除无 supports_vision 云候选（仅排除、无排序偏好；local 面保持不排除——引擎无能力元数据）；备选：维持延期+契约测试钉现状 | T4 TDD；Mac 评审裁决 a/b |
| 已知限制 #3 · 声明面模型不可 UI 停用 | known-limitations :28-34（floor=enabled_models∪model_specs 恒可路由；MP06 候选级 enabled 已交付） | **保留+契约钉死（裁决点交评审）** | 推荐：floor 语义变更（声明面排除）涉及数据模型+双端 UI，收益/成本不配——本块以契约测试钉「可路由（声明面）」语义+候选级 enabled 覆盖路径，floor 变更留 Q09；备选：纳入 disabled_models 排除面 | Mac 评审裁决；Q09 重审 |
| 已知限制 #7 · 池 429 不联动 OAuth 冷却 | known-limitations :60-66（R-O4-1 账号冷却独立为设计裁决） | **保留+出证** | 429 目标级冷却（CooldownStore 指纹级）语义独立正确；账号级联动会跨池误伤——契约测试钉 429 目标级记账+账号冷却互不串扰 | T5 出证；roadmap Q03 关闭后标已验 |
| 已知限制 #2 · responses 形 dry-run 复用 openai 形 | known-limitations :20-26（标注在位；引用行号 611 已漂移至 575） | **保留+行号修正** | 等价性由桥语义单写口保证——本块顺手修引用行号 | T6 文档修 |
| #21 契约① · 鉴权 scheme | 头构造四站按入站协议/bridge 推导硬编码：池面 server.py:3286-3304、直路面 :4955-4975、探针面 cloud.py:364-370、**OAuth 切号改写站 _set_auth_header :3917-3927（fresh-context 评审发现）**——anthropic 原生面恒 x-api-key，Bearer-only MaaS 不可用（#21 实验证据表）；bearer×OAuth 切号会把 Bearer 改写回 x-api-key | **纳入（块核心）** | per-provider 可选 `anthropic_auth: x-api-key(缺省)|bearer`；缺省=现行为逐字节不变；四站抽取单写口 | T1-T3 TDD |
| #21 契约② · 响应形状 | 双向桥已在（translate.py 45 用例+bridge_http 26+reverse 11+anthropic_reverse 36）；passthrough 面形状契约（非流式+SSE×双 scheme）无独立出证 | **纳入（块核心）** | 形状契约矩阵测试：passthrough×双 scheme×流/非流；**anthropic-version 头在 bearer 下保留（协议版本头非鉴权头，三面+探针断言钉死）**；桥两向引用既有测试盘点 | T3 |
| 控制台编辑/展示面缺位 | anthropic_auth 无 console 消费——CloudWorkbench.tsx provider 编辑器（openai_base/anthropic_base 表单所在）无该字段 | **纳入最小实现（裁决点交评审）** | 推荐：CloudWorkbench provider 编辑器加一个下拉（缺省 x-api-key，两枚举）+providers 视图投影展示；备选：经 API/CAS 配置、UI 延期声明（则边界句改「配置经 API/CAS」） | T4b TDD；Mac 交互评审（T7） |
| PoolsPage.tsx 零引用 | Explore 勘察：仅 PoolsPage.test.tsx 导入；Shell 挂 PoolsWorkbench | **待核（交 Mac 交互评审定性）** | 死代码 or 未来挂载位——删除属控制台域裁决，本块网关面不动 | Mac 评审回填 |

**停止条件核查**：不改对外转发核心冻结路径（IF constitution——鉴权头选择属配置适配
面非转发语义变更，bridge 判定序不动）；不触生产数据/冻结路径；测试可隔离（桩上游）；
回退=单字段缺省即回旧行为。编辑基底明确（cloud.py/server.py/config.py 既有域）。
无阻塞。

## D 决策（草案——评审定稿）

- **D1（字段落点）**：`anthropic_auth` 放 **provider 记录级**（cloud providers 域），
  不放候选级——候选引用 provider，一个上游一个真实鉴权面；upstream/profile 绑定
  记录（anthropic_base_url 面）同字段同语义随 T2b 纳入（**点名扩
  _PROFILE_KEYS/_BINDING_KEYS 白名单 server.py:5565-5567**）；引擎候选不纳入
  （本地引擎非 MaaS 鉴权面）。**语义覆盖凭据来源**：OAuth 注入凭据（access_token）
  同受 anthropic_auth 管辖——缺省 x-api-key 保持现行为（含 OAuth 切号后）逐字节
  不变；bearer 时静态 key 与 OAuth token 均走 Bearer（切号不改写回 x-api-key）。
- **D2（单写口）**：头构造抽共享函数——**四站**同源：池面 3286-3304、直路面
  4955-4975、**OAuth 切号 _set_auth_header 3917-3927**（fresh-context 评审收编）、
  探针面 cloud.py probe 364-370（探测语境独立调用）；bridge 判定序不变；
  **anthropic-version 头在 bearer 下保留**（协议版本头非鉴权头——#21 实验证据
  ：同一上游 /v1/messages Bearer 200 无涉 version 头；两 scheme 恒发）。
- **D3（缺省兼容）**：字段缺省=x-api-key=现行为逐字节不变（旧配置零变化；OAuth
  切号行为同）；非枚举值 fail-closed 拒写（_known 白名单+enum 校验+fingerprint
  全 record hash 自动覆盖）。
- **D4（探针面同源）**：cloud.py probe protocol=anthropic 时按 anthropic_auth
  选头——探测⇔路由一致（R2 判据路径层前提的鉴权层延伸）。
- **D5（出证落地面）**：契约测试=tests/test_pools_forward.py+test_proxy.py 族
  （新增 contract 类），不动 api-spec/openapi.yaml（A02-延伸延期理由）；桩上游
  复用 tests/_stub.py 形制扩 bearer 断言。
- **D6（六核对面矩阵法）**：六面×五覆盖项逐格标「已有锚（file:test）/缺口（补
  例）/不适用（理由）」入 plan 附表，缺口逐格 TDD；不重写已有 189 池用例。
- **D7（预设面处置）**：cloud_presets.json 含 anthropic_base 预设（:7,:57）不携带
  新字段——导入后缺省 x-api-key=现行为；bearer-only 预设用户导入后手动置字段
  （预设字段扩展不做——预设=厂商事实面，字段属用户接入面）；风险行入计划记录。

## 任务分解

| # | 任务 | 测试先行 | 交付 |
| --- | --- | --- | --- |
| T1 | #21 契约①出证（RED） | bearer-only anthropic 原生桩：passthrough/reverse 桥/直路三面+probe 面+**OAuth 切号面**全红；**anthropic-version 恒发断言** | 契约测试（先红） |
| T2 | #21 契约①实现（GREEN） | D1-D3：anthropic_auth 字段（写面白名单+enum+投影）+D2 **四站**单写口抽取（含 _set_auth_header） | 网关实现（转绿） |
| T2b | upstream/profile 绑定记录同字段 | 同 T1 形（binding 面桩）；**_PROFILE_KEYS/_BINDING_KEYS 白名单扩项（D1）** | 面齐 |
| T3 | #21 契约②出证 | 形状矩阵：passthrough×双 scheme×流/非流+**anthropic-version 去留钉死（D2）**+桥两向盘点引用 | 形状契约锚 |
| T4 | N13 媒体回落（评审裁 a 则做） | 带图请求×无 vision 云候选→排除（RED→GREEN）；裁 b 则钉现状 | 择一 |
| T4b | console 最小编辑/展示面（评审裁「纳入」则做） | CloudWorkbench provider 编辑器下拉（两枚举，缺省 x-api-key）+投影展示（RED→GREEN）；裁 API-only 则边界句改写并声明延期 | 择一 |
| T5 | 六核对面矩阵补例 | D6 矩阵逐缺口 TDD（含 #7 429 独立性出证） | 矩阵出证表 |
| T6 | 三持续项文档收口 | #3 契约钉死+#2 行号修+#7 标记 | known-limitations 更新 |
| T7 | Mac 交互与契约评审 | Mac 跨域：候选顺序/开关/真实用户路径+PoolsPage 定性+console 面复核 | 评审回执 |
| T8 | bump 0.1.35+双 CHANGELOG | — | 发布件 |

## 风险记录（评审收编）

- **预设面（D7）**：cloud_presets.json 含 anthropic_base 预设不带 anthropic_auth
  ——导入后缺省 x-api-key=现行为零变化；bearer-only 用户导入后置字段（UI/API）。
- **OAuth×bearer**：切号改写站入单写口后行为受字段管辖（T1 契约测试钉）；
  账号冷却语义（R-O4-1）不动。
- **回退**：字段缺省即回旧行为；单 PR 可 revert。

## 必验平台与隔离方式

- Linux（vince-pc）全量单测+e2e（80-pools/90-pooladv 既有+新增）；Mac darwin 同件
  验收+交互评审；桩上游仿真（不依赖真实 MaaS）。
- 回退：字段缺省即回旧行为；单 PR 可 revert。

---

## 附：六核对面矩阵（D6——T5 终表）

| 面 | 失效候选 | 媒体回落 | 含斜杠 ID | 同名跨源/池 | 开关×策略 |
|---|---|---|---|---|---|
| 选择 | ✅ 杀首选切投（80-pools 30c）+冷却排除（selector 19） | ✅ vision_unsupported 排除（T4 dataplane 4 例） | ✅ 选择器以 model_id 透传（T5 实发例同面） | ✅ D4 寻址 12+ 例（test_d4_source_addressing：引擎>profile>cloud 层序/显式寻址/跨源同名 accepted） | ✅ pf/fo（selector+80-pools 30c） |
| 写入 | ✅ 409 零写入（admin 10） | 不适用（caps 为 provider 声明面） | ✅ 池名拒斜杠+候选 model_id 收斜杠 round-trip（T5 config 例） | ✅ 跨 profile 同名 accepted（d4 :84） | ✅ CAS+开关语义（MP06） |
| 重读 | ✅ round-trip 保留（config） | 不适用 | ✅ round-trip 保留（同 T5 config 例） | ✅ read 视图跨源并存（d4 same-generation :106） | ✅ status 双协议（selector http） |
| 试算 | ✅ dry-run=实发落点相等（80-pools 30a）+零上游请求（probe 38） | ✅ dry-run 零副作用同选择函数（T4 面共享 select_pool） | ✅ dry-run 决策表斜杠 ID（T5 dataplane 例） | ✅ 决策表按池（dry-run decision table selector http） | ✅ 决策表（dry-run decision table） |
| 实发 | ✅ 动作表 20 例（forward 41） | ✅ 带图排除实发（T4） | ✅ body 逐字携带（T5 dataplane 例） | ✅ D4 裸名层序实发（d4 :155-265） | ✅ max_attempts/deadline/cooldown |
| 请求记录 | ✅ 物理目标列（dataplane） | 不适用 | ✅ 物理目标列含 /（T5 dataplane 例） | ✅ 逻辑名恒记（dataplane 池不可用行） | ✅ 记账语义（include_usage 4） |

T5 附加出证：#7 池 429 双零痕迹（账号账本+跨请求冷却面，Pool429OAuthNonLinkageTest 2 例）。

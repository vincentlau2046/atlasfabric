# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块3「网关正确性」

设计状态：**草案（审视落盘，TDD 逐任务推进）**｜裁决日期与范围：2026-12-08，块3（B1/B3/B7）+ 0.1.13 修复批（Mac 评审 PR#76 记账项 S3/S4/N1）｜保留项：E7 路由按账本地址、单域 bindings PUT 跨域校验、port/argv 跨字段校验（均沿既往记账，归块5 引擎 UI 落地块）｜必验平台与隔离方式：vince-pc Linux（pytest/vitest/e2e 隔离根）；Mac 支援评审｜回退动作：patch 位回退｜负责端：vince-pc（owner）。

## 迁前审视（migration-review §1，基线 5a04500 = 0.1.12 顶点）

边界：网关数据面正确性（§1.1 两个「优先修」行）+ 测试基建 + 0.1.13 记账批。不触碰：池化（块4）、引擎生命周期（块5）、IF 冻结转发核心语义。

| 清单 ID | 代码／可复现证据（5a04500 现状核实） | 本次处置 | 对用户的影响或理由 | 验收证据 |
|---|---|---|---|---|
| §1.1 单目标解析 | `cloud.py:184-205 resolve_cloud_model`：别名环返回 spec 短名（floor 命中即返），直连环返回 model_id——同一逻辑模型两个转发名，供应商可能 404 短名 | **纳入 T4**：别名目标经 model_specs 规范化为 model_id；记账保留客户端请求名（_record 用原 model，已核实） | 短名与别名转发同一规范 ID | T4 单测 |
| §1.1 流式首帧 | `proxy.py:26 iter_chunks` 用 `read(8192)`——close-delimited 响应（HTTP/1.0 式）下小首帧等满缓冲或 EOF 才交付；TTFT 同步失真 | **纳入 T1**：改 `read1`（单次系统调用，到什么交什么）；raw-socket 桩测「首帧早于对端关闭」 | 双协议首帧早于结束；TTFT 可信 | T1 单测 |
| §1.1 流内失败记账 | 桥接截断（EOF 无 finish_reason）下发 event:error 但 `_record` error=None、status=200（server.py:2269-2278 判定只看 client/upstream_broken）；透传 SSE 的带内 event:error/data.error 无记账 | **纳入 T2**：SseUsageScanner 增带内错误侦测；桥接泵回报截断/带内标志；_record 分类 `stream_truncated`/`inband_error`（一次请求一条记录，保留已发状态与已观测用量）；不重放钉住（中途断流仅一次上游连接） | 账本/指标与客户端终态一致；已送数据不重放 | T2 单测 |
| §1.1 包装响应 token | `observability.py:261 parse_usage` 只读顶层 usage；`translate.openai_to_anthropic` 对客户端解 `{"data":{…}}` 信封——两端口径不一致 | **纳入 T3**：parse_usage 顶层缺 usage 时按同规则解 data 信封 | 客户端与账本 token 口径一致 | T3 单测 |
| §1.1 坏节点维护 | `RoutingPage.tsx:307 greyed = state!=="ok"&&state!=="disabled"`——down/unbound/pending 行编辑与停用全灰，坏目标无法从页上修复/摘除 | **纳入 T5**：维护动作（编辑/停用）对非 ok 态开放（接流控制由 enabled + 网关 fail-closed 承担，不把「允许维护」混成「允许接流」） | 坏节点可修复或停用 | T5 单测 |
| 0.1.13-S3（Mac 评审 PR#76） | 行内 provider 测试徽标 sessionStorage 按名键控、只写不清——改配置后旧「通过」残留 | **纳入 T6a**：徽标绑 provider 配置指纹（或编辑即失效） | 不再以旧测试放行新配置 | T6a 单测 |
| 0.1.13-S4（Mac 评审 PR#76） | cloud.json 无版本令牌——但云写已经走 `_cas_write(cloud_path,"cloud",…)`（核实），侧车基线已自动记录，仅诊断面未接 | **纳入 T6b**：`read_integrity` 增 cloud 域（诊断面）；IntegrityCard 域表补行；云提交门禁不扩展（指纹 CAS 自有保护，与单域门禁缓议同则） | 外部直改 cloud.json 可诊断 | T6b 单测 |
| 0.1.13-N1（Mac 评审 PR#76） | product-e2e Mac 不可跑：BSD `wc -l` 前导空格（:655,714,778）+ 28b 硬编码 linux 运行时路径（:735,737） | **纳入 T6c**：`wc -l | tr -d ' '` 规范化；28b 运行时目录按平台推导 | Mac 支援可独立复核同份验收 | T6c 脚本级（Mac 复核） |
| §1.2 块3「无 GPU 核心用例纳入 CI」 | `ci.yml test-build` 仅 npm test（console）——**网关 pytest 不在 CI** | **纳入 T7**：ci.yml 增网关 pytest 步骤（ubuntu 无 GPU 即可跑全量） | 网关回归进必过门禁 | CI run 绿 |
| 入站/出站凭据分离 | A2 既有裁决（keys 值外移 secrets、GET 不回显、模型字段脱敏） | **保留现状**（§1.1 明言保留；T2/T4 不得引入新明文面） | — | 既有测试钉住 |
| E7 路由按账本地址 | T7-a 记账（块1） | **延期**（引擎 UI/重部署块再裁） | — | 块5 |
| 单域 bindings PUT 跨域校验 | 块1 记账 | **延期**（归后续块统一讨论） | — | 后续块 |
| port/argv 跨字段校验 | T7 记录（块1） | **延期**（引擎 UI 落地块必须先补——块5b） | — | 块5b |

停止条件核查：不改对外契约（新增记账 error 枚举值为扩展非破坏）；不触生产/冻结路径；可隔离测试；回退=patch 位。无阻塞。

## 任务

- [x] T1 首帧早于结束（read1；close-delimited 桩测 RED 迟滞 3.00s → GREEN <0.5s）
- [x] T2 流内失败记账一条（3 用例 + 扫描器加固 4 用例；两轮自动安全评审处置：空 data fail-open、超长行审计逃逸、子串启发式废除→完整文法增量消费 + overflow fail-closed；全量 619 绿）
- [x] T3 包装响应 token 口径一致（3 用例；顶层优先）
- [x] T4 别名/短名同一规范 ID（3 用例；记账保留客户端请求名）
- [x] T5 坏节点维护解锁（3 用例 + 4 旧契约迁移；路由 84 绿）
- [x] T6 0.1.13 批（S3 4 用例 + 变异验证 + 1 存量迁移；S4 网关 2 用例 + ext0 迁移 + 卡补行；N1 wc×3 + 28b 平台推导）
- [x] T7 CI 网关 pytest 纳入（test-build 增步骤；PR CI run 为证）
- [x] T8 版本位 0.1.13 三镜像 + 双 CHANGELOG；全量回归见收工回执

## Rulings

- Ruling B3-1（记账 error 枚举扩展）: `_record` error 新增 `stream_truncated`（桥接 EOF 无 finish_reason）与 `inband_error`（带内错误帧）；既定值不动——观测消费端（/api/metrics、异常页）按「status≥400 或 error 非空计失败」聚合（已核实 observability.py:54），新值自动计入，无需改聚合。
- Ruling B3-2（S4 只做诊断面）: cloud 提交自有指纹 CAS 保护，不叠加 T8 写门禁（与单域门禁缓议同则）；integrity 诊断覆盖即达成「外部直改可识别」。
- Ruling B3-3（T5 不改接流语义）: 维护解锁只动前端灰置；数据面本来按模型匹配路由、健康仅提示——「允许接流与否」由 enabled 与网关既有 fail-closed 决定，本块不引入健康态阻断路由（那是行为变更，非修复）。
- Ruling B3-4（T1 用 read1 而非 readline）: 字节透传契约（双协议 verbatim）优先——read1 保持字节流语义，不引入按行重组；对 chunked 与 close-delimited 两种上游形态均到帧即交。

## 证据
（随任务追加）


## 收工回执（2026-12-08，vince-pc 主写端）

- **块3 全部交付**（T1–T8 全勾）；版本位 0.1.13 + 双 CHANGELOG 入 PR。
- **安全评审两轮处置**（自动评审，均判真已修）：一轮 = 空 data 行 fail-open +
  超长行审计逃逸；二轮 = 子串启发式三缺陷（第二弱文法/跨丢弃界漏检/误报）——
  终方案 = 完整行按完整文法增量消费、超限未完成行 fail-closed
  （sse_line_overflow 显式降级态）。教训：结构性修复优于启发式补丁；
  python 批量编辑必须 assert 锚文本存在（本轮三次静默 no-op 均被 assert/测试拦下）。
- **PR #78 ready**：CI 三查绿后按用户既定授权合入发版（与块2 同流程）。
- 待办交接：Mac 支援评审 + 独立复核（e2e 现已 Mac 可跑——N1 修复后可直接复验）。

## Mac 独立评审处置（2026-12-08，PR #78 head `11e5ff8`）

[Mac 完整评审结论（权威版）](https://github.com/vincentlau2046/atlasfabric/pull/78#issuecomment-7522946549)；[主写端收件代贴摘要](https://github.com/vincentlau2046/atlasfabric/pull/78#issuecomment-7522361750)。
Mac 独立评审与 Mac 主会话交叉核对一致：无 Critical。网关 621 passed + 2 subtests；
console Vitest 595 passed、TypeScript 和 ESLint 均通过；Mac 自建制品以原版 e2e 脚本
跑得 37 PASS（验证 N1，不是发版制品的同哈希验收）；CI run `48082942509` 网关步骤
通过（M-4 闭环）。首帧、无重放和别名规范通过；账本与客户端终态一致性仍有两类过报，
保留 `v0.1.13`，分流下一 patch。

| 项 | 处置 |
|---|---|
| I-1 | 0.1.14 首批：OpenAI 兼容直通流有有效 `finish_reason`、无 `[DONE]` 时不误记 `premature_eof`；补无 `[DONE]` 的 RED→GREEN 用例，同时保留真正提前 EOF 与已有错误优先级。 |
| I-2 | 0.1.14 首批：回归测试须分片喂入合法大行；评审建议直通扫描上限对齐 bridge 的 1 MiB，保留超限显式降级，不能因后来看到完成标记就抹去 overflow。 |
| M-1 | 随下一修复批更正 `RoutingPage.tsx` 的旧灰置注释。 |
| M-2 | 随下一修复批核对并统一 `cloud_path`，不改变布局。 |
| M-3 | 保留 28b 的单平台运行时假设；若安装器开始保留多平台运行时，按平台显式选择，不取首行。 |
| M-4 | CI 实证闭环：同 SHA run `48082942509` 网关 pytest 步骤 success（评审门 4）。 |
| M-5 | 记账：provider 配置指纹不覆盖独立的密钥轮换，旧徽标可能残留；后续设计轮换失效令牌，不暴露密钥材料。 |

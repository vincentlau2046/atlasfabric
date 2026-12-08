# SDD ledger — plan: docs/architecture/atlasfabric-0.1.x-completion.md §1.2 块3 评审修复批（0.1.14 首批）

设计状态：**审视落盘（来源 = PR #78 Mac 独立评审处置，2026-12-08，PR 评论 7522361750）**｜裁决日期与范围：2026-12-09，I-1/I-2（Important，0.1.14 首批）+ M-1/M-2（Minor 顺手清）；M-3/M-5 记账不动码｜保留项：M-3 单平台运行时假设、M-5 指纹不含密钥轮换（后续另裁）｜必验平台与隔离方式：vince-pc Linux（pytest/vitest/tsc/eslint 隔离）；Mac 支援评审（§8.5 新通道首试）｜回退动作：patch 位回退｜负责端：vince-pc（owner）。

## 迁前审视（migration-review §1，基线 ea959b9 = 0.1.13 顶点）

边界：块3 评审 findings 的账本口径修复，无新能力面。不触碰：池化（块4）、引擎生命周期（块5）、IF 冻结转发核心语义。

| 清单 ID | 代码／可复现证据（ea959b9 现状核实） | 本次处置 | 对用户的影响或理由 | 验收证据 |
|---|---|---|---|---|
| I-1（Mac 评审 PR#78） | observability.py `_consume_line`：`_completed` 仅由 [DONE]/message_stop 置位，OpenAI 分支不读 `choices[].finish_reason`；server.py 据 completed 判 premature_eof——与 translate `_finish_seen` 判据不一致（同一上游流 bridge 记成功、直通报失败） | **纳入 T1**：scanner 对 truthy finish_reason 置 completed；null/缺席仍不置位 | 合规上游发完 finish_reason 即关闭不再误记失败；账本/指标与客户端终态一致 | T1 RED→GREEN（scanner + e2e 各一条） |
| I-2（Mac 评审 PR#78） | `_MAX_LINE_BYTES=65536` 作用于 feed() 无换行缓冲——read1 使分片成常态，跨片合法大行误报 sse_line_overflow 且 usage 丢失；与 bridge 行 cap 1<<20 不对称 | **纳入 T2**：cap 提至 1<<20 对齐 bridge；超限未完成行仍 fail-closed；不以 completed 压制（防审计逃逸重开）；存量钉 64KiB 用例更新至新边界 | 分片大行不误报、usage 不丢；真超限仍显式降级 | T2 RED→GREEN（分片用例） |
| M-1 | RoutingPage.tsx 健康徽标注释仍写「非 ok 态操作置灰」，与 T5 交付行为相反 | **纳入 T3**：注释订正（纯注释，无行为变更） | 文档与行为一致 | vitest/tsc/eslint |
| M-2 | cloud_path 于 config.py 与 cloud.py 双定义（同体并存），路径漂移隐患 | **纳入 T4**：单点定义于 config（与 keys/security 域路径同处）；cloud 导入复用（`cloud.cloud_path` 引用面不变） | 消除漂移隐患 | 全量 pytest |
| M-3 | product-e2e 28b `ls runtime-* \| head -1` 单平台假设 | **记账保留**：启动器只解包匹配平台运行时、单条入盘 fail-loud；若未来双运行时落盘再按平台显式选择 | — | — |
| M-5 | provider_fingerprint 不含密钥轮换（key_source 独立呈现），换 key 后旧「通过」徽标残留 | **记账保留**：轮换失效令牌归后续设计（不暴露密钥材料），不占本 patch | — | — |

停止条件核查：不改对外契约（完成判定为账本口径修正，error 枚举不变）；不触生产/冻结路径；可隔离测试；回退 = patch 位。无阻塞。

## 任务

- [x] T1 I-1 finish_reason 终态判定（scanner 1 + 透传 e2e 1；RED 恰 3 失败 → GREEN）
- [x] T2 I-2 行上限对齐 1MiB（分片合法大行不误报 + 跨片超限 fail-closed 守卫；两条存量 64KiB 边界用例随裁决更新载荷）
- [x] T3 M-1 注释订正（纯 docs-in-code）
- [x] T4 M-2 cloud_path 单点化（config 正典，cloud 导入复用）
- [x] T5 版本位 0.1.14 三镜像 + 双 CHANGELOG（test_version_mirror 钉住）
- [x] T6 安全评审补强：多 choice 终态捷径须全部 observed choice 已 finish（自动安全评审 MEDIUM 采纳；scanner + 透传 e2e 各一条 RED→GREEN）
- [x] T7 安全评审二轮补强：完成态即时计算不落闩 + 形状含糊/超限禁用捷径 + tracked 上限 256（自动安全评审 3×MEDIUM 采纳；5 用例 RED→GREEN）

## Rulings

- Ruling F1-1（I-1 判据方向）: 采用评审建议「scanner 对 finish_reason 置 completed，两者皆无仍记 premature_eof」——与 bridge `_finish_seen`（translate.py fr truthy 即置位）同判据，消除双路径分歧；不引入「无 [DONE] 即失败」的强文法要求（合规 OpenAI 兼容上游不保证发 [DONE]）。错置代价：若某上游用 finish_reason 语义表达非终态（无此文法先例），账本会少记一次提前 EOF——与 bridge 侧一致，方向正确。
- Ruling F1-2（I-2 边界更新）: cap 上调使两条存量用例载荷越过新边界（`test_unfinished_overlimit_line_fail_closed` 200KB→2MiB、`test_long_line_capped_and_recovers` 300KB→2MiB）——用例意图（未完成行超限 fail-closed / 无界累积防线）不变，仅边界随裁决移动；1MiB 以下未完成行现在合法缓存（与 bridge 同规格的内存界）。
- Ruling F1-3（M-2 方向）: config 保留正典定义（与 keys_path/security_path 同处、config 自用两处零改动）；cloud.py 导入复用（既有模块级 config 依赖，无新环）；`cloud.cloud_path` 测试引用面不变。
- Ruling F1-4（I-1 多 choice 补强，自动安全评审 MEDIUM 采纳）: finish_reason 终态捷径对多 choice 流收紧——按 choice index 逐个跟踪 observed/finished 集合，全部 observed choice 已 finish 才置 completed；仅部分 choice finish 即 EOF 仍记 premature_eof（终态捷径不得掩盖其余 choice 的截断，与「空 data 行不得置完成态」同一防线）。单 choice 流与 bridge `_finish_seen` 同判据；bridge 侧行为不在本批范围（其 finish 语义仅产事件，账本不经 premature_eof），记账后续块对齐。缺 index 的帧按单隐式 choice 归并（无法区分时从宽，不虚构截断）。
- Ruling F1-5（I-1 二轮补强，自动安全评审 3×MEDIUM 采纳）: ①完成态不落粘性闩——`completed` 改为哨兵（粘性）∨ 捷径（按当前 observed/finished 集合即时计算），后到新 choice 未完成时完成态回落 False（闩锁漂移防线：choice 0 先 finish 落闩、随后新 choice 截断不得被掩盖）；②流形状含糊（同帧多 choice 缺 index、显隐 index 混用）、非法 index 类型或 distinct index 超 `_MAX_TRACKED_CHOICES=256` 即永久禁用捷径、回落仅认哨兵（含糊流账本方向为过报而非漏报）；③非法 index 类型不再归并为合法 choice 0。备选「按请求 n 传入期望 choice 集合」不采纳：扫描器为请求无关旁路，256 上限 + fail-closed 已覆盖内存界与语义界；bridge 侧对齐仍归后续块（F1-4 同）。F1-4 中「缺 index 归单隐式 choice」收窄为「仅单 choice 帧的隐式 choice 归并 index 0」。
- Ruling F1-6（评审作业 a1 作废）: 自动安全评审二轮使目标 head 移动（80190ff → 二轮顶点），a1 评审锚定的 SHA 不再是合入对象——按 §8.5「确需重跑才分配新尝试编号」杀停 a1（作业目录留 SUPERSEDED 注记），以 a2 重派至最终 head；a1 无结论产出，不算评审交付。
- Ruling F1-7（R-1 处置，Anthropic 半支不做；采纳 fabric-main 自审修正方向，PR #82 评论 7524480596）: `message_delta{stop_reason}` 无 `message_stop` **不置**完成态——message_stop 是 Anthropic 协议强制收尾事件（客户端 SDK 以它为流终态信号），缺失即流不完整、客户端同样未收终态，按 B3-1 记 `premature_eof` 是正确记账（账本与客户端终态一致；过报方向可接受）。与 OpenAI 半支的差异是协议性的：OpenAI `finish_reason` 是协议内嵌终结符（`[DONE]` 仅为指示性哨兵，兼容实现常省略），故 I-1 捷径适用于 OpenAI；Anthropic 无在案省略 message_stop 的兼容中转（触发面今日无对象），若日后出现再裁（届时补实现 + 双向 RED）。记录级、不入合入阻断，收工回执带本处置。

## 证据

- RED：`/tmp/af-014-red.log`（3 failed, 11 passed——恰为 T1×2 + T2×1，失败理由与预期一致）
- RED（安全评审轮）：`/tmp/af-014-red2.log`（2 failed, 14 passed——恰为 T6×2）
- RED（安全评审二轮）：`/tmp/af-014-red3.log`（5 failed, 16 passed——恰为 T7×5）
- GREEN 全量：网关 pytest **632 passed + 2 subtests**（GW_EXIT=0，/tmp/af-014-full3.log）；console vitest 595 + tsc 0 错 + eslint 0 错（/tmp/af-014-vitest2.log 等，npm ci 后正规入口）；制品 build EXIT=0 + product-e2e 37 步 PASS（80190ff 制品；二轮顶点复跑见收工回执）

## 收工回执（2026-12-09，vince-pc 主写端）

- **0.1.14 全部交付**（T1–T7 全勾）；两轮自动安全评审 4×MEDIUM 全采纳：多 choice
  全完成、闩锁漂移（即时计算不落闩）、集合无界（256 上限）、非法 index 归并。
- **Mac 独立复核无合入阻断**（PR #82 评论 7524480596：导出树独立复跑 632+2 一致、
  CI 三查绿、脱敏干净、无 fail-open 残留面）；R-1 → Ruling F1-7（Anthropic 半支
  不做，协议性差异论证，收工回执带处置）。
- **合入与发版**：#82 merge `9338d67`；协同机制 #81 同批合入（§8.5 转正「两端确认
  2026-12-08」）；tag `v0.1.14` @ `8b523cf`；制品 SHA256
  `5eb56243b7a1d721fc400150ab934a28aa0350a77f4eacd9007ae7cad8d177d5` **双端验收**
  （Mac 独立 shasum 字节级一致，不采信旁车清单）；publish run `48116921301` success；
  registry 三验 = latest `0.1.14` + `dist.integrity` 与本地验收件 sha512 逐字节一致 +
  SLSA v1 provenance 在位。
- **§8.5 首试复盘**：a2 全流程走通（派发 PR 记录 → 脱离作业 → 执行端直接落 PR 结论
  → inbox 指针 → 收件处置）；a1 因目标 SHA 移动作废（F1-6）——「同 SHA 接单、
  截止前不重派、确需重跑才换号」规则实证有效。教训：评审批次在代码终态后锚定派发；
  自动安全评审与人工评审并行时，先收敛自动轮再锁评审 SHA。

## 复核补录（2026-12-09，发布后第三方复核与 §8.5 首试复盘）

- **三方一致**：0.1.14 终码 `6f6dc51` 的网关 632+2 由 owner（full3）、Mac a2 评审
  （独立复跑）、Mac 误派发实例（独立复核）三方独立得出，console 三查同绿；I-1/I-2
  实现对 F1-4/F1-5 逐条一致，「n=2 部分 choice 从宽」经查属 Ruling 明文方向非缺陷。
- **新增 Minor 记账（顺延）**：`completed_via=sentinel|finish_shortcut` 审计位——
  使「捷径放行」在指标可见（Mac 误派发实例 addendum 建议）；归下一个触及扫描器的
  patch 或块 6 质量批，不入已发布 0.1.14。
- **§8.5 a1 误派发**：runner 模板 sed 未换 brief 路径（作业目录/ping 行已换）——
  会话实拿 #82 brief，产出为 #82 独立复核 addendum（终态未破坏、F-1 维持原判定、
  候选 findings 均不改判定）；处置 = 作业目录 MISDISPATCHED 注记 + #80 方案评审
  a2 重派（brief 路径显式自检）+ 规约收编（§8.5 执行节三处一致性自检、回执幂等
  去重）。误派发会话对「接手先查终态」的遵守为该规则提供了实证。
- **Mac 自报复盘收编**：同 ping 双投 ×2（收端幂等去重即应对）、作业目录 755→700、
  F1-7 读码核毕 R-1 正式收口（PR #83 评论）。

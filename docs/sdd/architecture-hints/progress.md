
### 版本预排与预授权（2026-12-27，用户确认；双席广播）

用户按两方案双票结果确认版本预排表并预授权。本轨槽位：**首期贯通（§4 第 1-3 步单实现票）=0.1.69**，A01–A07 全闭+第 4 步双端签收随本版收口（非代码）；实现票须带 6 条归档建议（Mac 2+Linux 4，含 pool_revision/config_revision 命名对齐或投影注记）。若本地推理先认领 general 则整体顺移一位，号段不重排。预授权范围与串行前提、不预排项同 local-inference-phase-one/progress.md 预排节。

### 实施票（feat/arch-hints，PR #254；vince-pc 主写）

按方案 §4 第 1-3 步单实现票执行（TDD RED→GREEN 全程留证；分域：pools_http.py/PoolsWorkbench.tsx=routing 线 B，pools.ts/门禁报告=未收编/豁免面，PR 按 general 口径与两轨串行）。

- **步1 网关投影与契约**（c1b55c1）：`pools_http._project_local_not_ready_hints`——仅 `reason=local_not_ready && included=false` 行投影可选 `hint`；subject/evidence 绑定本行与顶层 `previewed_at`/`config_revision`（严格相等；revision 缺源整字段省略）；身份/时点超限或紧凑 UTF-8 >4096 字节 → 整条省略（原决策照常）；零副作用语义不变。af-native 契约登记 dry-run hint 节（schema 指针 plan §2 为单一事实源、限额、动作白名单 `open_local_inference`）；A03 网关半边契约断言（登载白名单/rule_id ↔ `HINT_ACTION_WHITELIST`/`HINT_RULE_LOCAL_NOT_READY` 双向一致）。测试：PoolDryRunHintTest + HintProjectionUnitTest 12 例 + 契约 2 例；网关全量 pytest 1973 passed/1 skipped。
- **步2 控制台展示与降级**（1a8c10f）：pools.ts `parseDryRunHint` 有界运行时校验（形状/封闭枚举/身份绑定/字段长度/4096 字节预算）+ `HINT_CLICKABLE_ACTIONS`（A03 控制台半边事实源）；DryRunPreview 有效 hint=影响文案+`<details>` 证据（时点/理由/代次）+白名单动作锚点；未知但有界动作纯文本无跳转；畸形/错绑/越界整条降级回落原理由码；旧响应同形。测试：pools.test.ts 21 例新增（6 it + 15 it.each 参数化，27/27）+ PoolsWorkbench.test.tsx 10 例（38/38）+ e2e 真网关全链 1 例×8 project（64/64）+ typecheck/lint 干净。
- **步3 CI 证据报告**：`scripts/hint-report.sh`（断言退出码原样透传=A05 独立；唯一 hunk 含新增行才标 file:line，多处/删行/域外/无 diff/git 故障 → 摘要=A07）+ `scripts/acceptance/hint-report-gate.sh` 自测（合成历史三态独立性+定位矩阵，AF-HINT-REPORT-E2E PASS）+ mainline.yml 建议性步骤（断言=选择器 local_not_ready 排除断言，报告入 $GITHUB_STEP_SUMMARY；行为门禁仍为 ci.yml 全量 pytest）。
- **归档建议落点**（预排表 6 条）：①pool_revision/config_revision 双名同义→af-native 契约节显式写投影关系（evidence.pool_revision 严格等于顶层 config_revision）；②severity 封闭枚举→契约节+网关/控制台双端常量封闭；③subject.id=candidate_id→契约节+网关投影绑定+控制台错绑降级；④action 白名单随原生契约登记→af-native dry-run hint 节+A03 双向断言（网关半边+控制台 `HINT_CLICKABLE_ACTIONS`）；⑤畸形载荷容错负例入验收门→A04 参数化（网关 12 例+控制台 15 例+e2e）；⑥schema 定形登载→契约节指向 plan §2。
- **裁决记录**：4096/4097 字节边界网关侧仅纯函数面可诚实触达（schema 字段上限使合法输入远小于预算；HTTP 面负例=身份超限），控制台侧全字段守界内多字节叠加可达——两侧各自以可达形态落边界用例；jsdom 不隐藏关闭 details 内容→展开态以 open 属性断言、真可见性由 e2e（真 Chrome toBeHidden）补齐。

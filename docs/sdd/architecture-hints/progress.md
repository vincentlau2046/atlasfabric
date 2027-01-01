
### 版本预排与预授权（2026-12-27，用户确认；双席广播）

用户按两方案双票结果确认版本预排表并预授权。本轨槽位：**首期贯通（§4 第 1-3 步单实现票）=0.1.69**，A01–A07 全闭+第 4 步双端签收随本版收口（非代码）；实现票须带 6 条归档建议（Mac 2+Linux 4，含 pool_revision/config_revision 命名对齐或投影注记）。若本地推理先认领 general 则整体顺移一位，号段不重排。预授权范围与串行前提、不预排项同 local-inference-phase-one/progress.md 预排节。

### 实施票（feat/arch-hints，PR #254；vince-pc 主写）

按方案 §4 第 1-3 步单实现票执行（TDD RED→GREEN 全程留证；分域：pools_http.py/PoolsWorkbench.tsx=routing 线 B，pools.ts/门禁报告=未收编/豁免面，PR 按 general 口径与两轨串行）。

- **步1 网关投影与契约**（c1b55c1）：`pools_http._project_local_not_ready_hints`——仅 `reason=local_not_ready && included=false` 行投影可选 `hint`；subject/evidence 绑定本行与顶层 `previewed_at`/`config_revision`（严格相等；revision 缺源整字段省略）；身份/时点超限或紧凑 UTF-8 >4096 字节 → 整条省略（原决策照常）；零副作用语义不变。af-native 契约登记 dry-run hint 节（schema 指针 plan §2 为单一事实源、限额、动作白名单 `open_local_inference`）；A03 网关半边契约断言（登载白名单/rule_id ↔ `HINT_ACTION_WHITELIST`/`HINT_RULE_LOCAL_NOT_READY` 双向一致）。测试：PoolDryRunHintTest + HintProjectionUnitTest 12 例 + 契约 2 例；网关全量 pytest 1973 passed/1 skipped。
- **步2 控制台展示与降级**（1a8c10f）：pools.ts `parseDryRunHint` 有界运行时校验（形状/封闭枚举/身份绑定/字段长度/4096 字节预算）+ `HINT_CLICKABLE_ACTIONS`（A03 控制台半边事实源）；DryRunPreview 有效 hint=影响文案+`<details>` 证据（时点/理由/代次）+白名单动作锚点；未知但有界动作纯文本无跳转；畸形/错绑/越界整条降级回落原理由码；旧响应同形。测试：pools.test.ts 21 例新增（6 it + 15 it.each 参数化，27/27）+ PoolsWorkbench.test.tsx 10 例（38/38）+ e2e 真网关全链 1 例×8 project（64/64）+ typecheck/lint 干净。
- **步3 CI 证据报告**：`scripts/hint-report.sh`（断言退出码原样透传=A05 独立；唯一 hunk 含新增行才标 file:line，多处/删行/域外/无 diff/git 故障 → 摘要=A07）+ `scripts/acceptance/hint-report-gate.sh` 自测（合成历史三态独立性+定位矩阵，AF-HINT-REPORT-E2E PASS）+ mainline.yml 建议性步骤（断言=选择器 local_not_ready 排除断言，报告入 $GITHUB_STEP_SUMMARY；行为门禁仍为 ci.yml 全量 pytest）。
- **归档建议落点**（预排表 6 条）：①pool_revision/config_revision 双名同义→af-native 契约节显式写投影关系（evidence.pool_revision 严格等于顶层 config_revision）；②severity 封闭枚举→契约节+网关/控制台双端常量封闭；③subject.id=candidate_id→契约节+网关投影绑定+控制台错绑降级；④action 白名单随原生契约登记→af-native dry-run hint 节+A03 双向断言（网关半边+控制台 `HINT_CLICKABLE_ACTIONS`）；⑤畸形载荷容错负例入验收门→A04 参数化（网关 12 例+控制台 15 例+e2e）；⑥schema 定形登载→契约节指向 plan §2。
- **裁决记录**：4096/4097 字节边界网关侧仅纯函数面可诚实触达（schema 字段上限使合法输入远小于预算；HTTP 面负例=身份超限），控制台侧全字段守界内多字节叠加可达——两侧各自以可达形态落边界用例；jsdom 不隐藏关闭 details 内容→展开态以 open 属性断言、真可见性由 e2e（真 Chrome toBeHidden）补齐。

### 0.1.69 发布回执（2026-12-28；vince-pc 代行发布链+AtlasFabric-coding 实施）

实现 PR #254 合入 `24dbe62`（三席链：整体层实现票有保留同意 2 Important→修复单 7301b7c9 单提交→放行通过 A01-A07 全闭；Mac 交接面通过+delta 延展；CI 四门绿；draft→ready 转正后合入）。**发版链（vince-pc 代行执行，用户两次直接授权在案：12-27 预排表确认「确认，按此表预授权并向两席广播」+12-28 弹窗「授权，立即发布（推荐）」）**：候选 darwin 重建@24dbe62 预登（Mac）→vince-pc 对拍四值逐字一致（tar 层 `f24033ab…cb94`/60753066B/sri `sha512-VV+jQ0zG…`）+AtlasFabric-coding 独立重建双验证→tag `v0.1.69`@`24dbe62`→Release isDraft=false asset 60753066B→publish run `52201965897` success（expected_sha256=a25b873f…2715 已钉）。**约束性解释经此轮确立并广播两席**：预排表预授权=发布执行授权，表内版本双票+CI+对拍齐即自动进 tag/publish，publish.yml 注释惯例不得作为停等依据（Mac 席按其侧惯例停等 ~1h 由 vince-pc 弹窗直授解锁——流程教训：预授权链中机械步骤以对拍+双票为闸，任何席位不再向用户二次请示）。**生产随升**：vince-pc 端=AtlasFabric-coding 执行（备份 bak-before-up0169→官方源直装→stop/start）五验全过（doctor/runtime marker 0.1.69、healthz 200、console 200、/api/status 0.1.69、9200 tray:true pid 3415311）+vince-pc 独立后验全过；Mac 端随升照常自办。**Hint 首期（0.1.69）收束；下一槽位 0.1.70=本地推理 P1（方案 #249 双票在基线）**。

### 第 4 步保留裁决（2026-12-31；随 `0.1.74` P4 收口签收）

- **结论**：**`keep`（保留并定型）**。
- **复核证据（跨 `0.1.69 → 0.1.73` 四版生产与 CI 连续验证）**：
  1. `routing.local_not_ready` 在 `0.1.73`（P3 三入口统一受管资格）下与受管引擎 `model_evidence` / `admission_ready` 自然联动（`test_p3_unified_eligibility.py` 验证 `local-only` 池受管证据失配时 dry-run 自动带出合法 `hint`），无需任何 schema 扩张或破坏性改动；
  2. A03 双向契约门禁（`HintContractRegistrationTest` + 控制台 `HINT_CLICKABLE_ACTIONS`）与 `scripts/hint-report.sh` 建议性报告持续全绿，零误报、零副作用；
  3. 4096 字节体积上限与降级兜底保持不变，维持「只解释不拦截」原则。后续新增 hint 规则直接按本契约登记即可，本计划全四步闭环完成。

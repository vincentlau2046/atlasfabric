# plan — v0.1.41 清理与 responses 剥离（feat/v0141-cleanup-responses-split）

发版主责/主写：vince-pc（线 B，routing 域）；基点 `origin/main` = `58fa0dc`（v0.1.40 合入提交，已发布）。
域界：不触碰 `cloud_handlers.py` 的 provider-models/CAS 写口区与 `cloud.py`（Mac 线 A 3b/3c/3d 文件互斥）。

## 0. 用户契约（工作单要点）

T1 安全下线旧前端 `features/*`+`islands/*`（先迁 6 个活跃被依赖文件→tsc/vitest 绿→删剩余→清理构建链）；
T2 从 `pools_http.py` 剥离 Responses 协议转换族→`responses.py`（严格单向依赖，parity-only 零行为变更）；
T3 Q38-7 挂账按方案 (a) 实现化（native 非 200 原形透传+失败语义+记账 direction 枚举钉，RED→GREEN）；
T4 陈旧 PR 清理（#144 核实补落/关闭，#141/#151 留痕关闭）+台账同步（排期 0.1.40 已发/0.1.41 本块，baseline 核销 A04 尾/A10）；最后 bump 0.1.41。

## 1. 迁前审视（migration-review §1）

**基线与范围**：源=AF 仓 `58fa0dc`（已发布 v0.1.40，生产态）；目标=同仓同包内收敛。边界一句话：把控制台旧双前端面（features/islands）与 pools_http 内 responses 转换族安全拆除/剥离，并补齐 Q38 直发失败语义。输入=现有模块与测试；输出=新 `src/lib`、`src/workbenches/pools|settings`、`atlasfabric_gateway/responses.py`；状态写入者=无新增（不触任何持久配置写路径，A07 不适用）；外部依赖=IF 宿主岛外链接缝（下线处置见审视表）；必须保留的失败行为=网关全部错误语义除 T3 明示收口面。

### 审视表

| 清单 ID | 代码／证据 | 本次处置 | 对用户的影响或不改的理由 | 验收证据／重审窗口 |
|---|---|---|---|---|
| A04 尾 | `src/islands/*` 退订尾巴（baseline 行 24/43：重挂残留回调风险） | **纳入**（随下线消） | 旧岛整目录删除，退订面不复存在；IF 旧宿主交互面收敛由用户工作单裁决 | 删后全链绿+grep 零残留；PR #169 |
| A10 | 岛测试隔离债（baseline 行 30/49：①–④） | **纳入**（下线即债消） | 债主体=岛测试 teardown/注册时序，目录删除即核销；`test-setup.ts` 保持 jest-dom 现状 | 关闭条件=合入后全链（单测+e2e）连续三轮绿（本轮第一轮，发布链两轮复核） |
| A11 | vitest5 dev 面暴露（baseline 行 31/50） | **不适用**（→0.1.47 Q12） | 与本块无交集；下线不减 dev 依赖 | 0.1.47 重审 |
| A02/A06/A07/A09/A12 | 配置面/依赖审计/文档/治理（→0.1.44/0.1.46/0.1.47） | **不适用** | 本块零配置写路径、零新依赖（删除净减）；A07 唯一读写者面不动 | 各自窗口 |
| A01/A03/A05/A08 | 已关闭（0.1.39/0.1.40 校准） | **不适用** | — | — |
| 对外接缝（非 A-ID） | AF 岛 bundle 契约：`vite.islands.config.ts` 逐岛自包含产物 → IF 宿主 `/dist/islands/<name>.js` 外链；`api/schema.ts:1850` 伺服路由契约（事实源=IF openapi） | **纳入裁决面**：AF 停产岛 bundle；网关 `/dist/islands/{file}` 路由与 schema 契约**保留不动**（继续伺服 dist-sync 目录既有内容） | IF 旧宿主引用 AF 产岛将 404——用户工作单明示下线（IF 归档节奏内收敛）；网关路由契约面不变 | e2e+schema 测试不动即证契约保留；IF 侧影响随双端交接回执 |
| 新发现问题 | `src/vite-env.d.ts:5-40` 全部 Window 桥声明（doAnomRefresh/doCpmToggle/tabRenderers/store/__TOKEN_STATS__/ifRouter）消费者**仅在** islands/features（grep 实证零岛外消费） | **纳入**（随岛删除） | 纯死声明；保留 `vite/client`+`__APP_VERSION__` | tsc 零错 |

**停止条件检查**：编辑基底=已合 main（明）；所有权=console+pool_http 本端域，`cloud_handlers.py`/`cloud.py` 零触碰（明）；对外契约=islands 停产单列如上（用户工作单裁决）；生产数据/冻结路径=不触；测试可隔离=全链工具齐备；回退=整 PR revert（T1/T2/T3 独立 commit 可单独 revert）。

## 2. 设计（仅覆盖纳入项）

### T1 迁移与删除

**迁移（连同单测，改 import 即可零逻辑变更）**：
| 源 | 目标 | 消费者与改点 |
|---|---|---|
| `src/features/sync/configSync.ts`(+`.test.tsx`) | `src/lib/configSync.ts` | `App.tsx:2` →`./lib/configSync`；`IntegrityCard.tsx:9`（随迁后）→`../../lib/configSync` |
| `src/features/pools/{PoolEditorPanel,CandidatePicker,reorder}`(+3 测试) | `src/workbenches/pools/` | `PoolsWorkbench.tsx:1,22` →`./pools/…`；PoolEditorPanel↔CandidatePicker 同目录相对导入不变 |
| `src/features/settings/{IntegrityCard,ImportCard}`(+IntegrityCard 测试) | `src/workbenches/settings/` | `SettingsWorkbench.tsx:20,21` →`./settings/…`；ImportCard 无独立测试（经 SettingsWorkbench 面覆盖，如实记录） |

**删除**：其余 `features/*`（anomaly/cloud/connect/deploy/models/packs/requests/routing/security/status/usage/wizard/PoolsPage/SettingsPage/SettingsPanel 及各自 css/测试）与 `islands/*` 全部 21 文件。消费者普查实证：目录外仅 App/PoolsWorkbench/SettingsWorkbench 三处真实 import（+注释性引用 3 处，见下）。

**构建链**：`package.json` `"build"`→`"vite build"`、删 `"build:islands"`；删 `vite.islands.config.ts`+`scripts/build-islands.mjs`；`Shell.tsx:12-13` R-O5-2 注释改「islands 已于 0.1.41 下线」；`vite-env.d.ts` 删 Window 桥死声明块；`api/model-pools.ts:15` 注释 features/routing 改口（语义已随旧面下线）；本地历史 `dist/islands` 产物清除（gitignore 内，不涉库）。

### T2 responses.py 剥离（parity-only）

新 `atlasfabric_gateway/responses.py`，迁入 12 符号：`responses_to_chat`、`chat_to_responses`、`ChatSseToResponses`、`ResponsesSseChain`、`responses_state_reject`、`_responses_error_envelope`、`_responses_count`、`_responses_message_to_chat`、`chat_usage_to_responses`、`_responses_status_of`、`_new_responses_id`、`_openai_responses_path`。依赖纪律：**只向下**（stdlib+共享底层；禁 import `server.py`/`pools_http.py`；若符号体引用 pools_http 内共享常量则随迁为 responses 局部或下沉第三共享件，实现时按实核定并记录）。消费点改导入：`pools_http.py`（:635-1746 桥链+直发面）、`server.py:30-41`（改自 responses 导入）；测试 `test_responses_adapter.py`、`test_q38_responses_direct.py:73` 改导入门。归属/兼容：同包内模块拆分，非第二产品（无新包名/无运行时分发/无数据迁址/无公开 API 变更）。

### T3 Q38-7 实现化（(a) 原形透传）

**失败语义**：native 候选收到上游非 200 → **该候选终态原形透传（不切发、不桥回）**：客户端收上游状态码+合规 JSON 错误体（≤64KB 既有采样上限内、`content-type: application/json`）；非 JSON/超长/读异常 → 同上游状态码+**脱敏错误信封**（固定 responses 错误形，不回显上游体内容）。429 的账号冷却写口保留（`note_429` 选号面状态，与响应整形正交，0.1.40 T1 同口）；上游 `Retry-After` 头随终态透传（直路 M5 终态头先例）。桥候选/网络级失败（unreachable/OSError）行为不变（动作表照旧）。
**记账 direction 钉**：`RequestLog.requests` 表 ALTER 补 `direction` 列（既有启动迁移 ALTER 形态），`RequestLog.record`/`server._record` 增参透传。**枚举钉死**：`"chat"`（chat completions 入站）｜`"anthropic"`（messages 入站）｜`"responses_native"`（responses 入站 × native 直发，Q38-3 定名避让 shaping 值 `responses`）｜`"responses_bridge"`（responses 入站 × 桥候选）；直路与池路径全部行写值，旧行 NULL。ledger 面 native/桥自此可区分（Q38-7 记账残留收口）。
**测试**：`test_q38_responses_direct.py` 补 RED→GREEN（原形透传 200 形/脱敏兜底形/Retry-After 透传/不切发钉/记账 direction 两值钉）。

### T4 台账与 PR 卫生

- `#144` 核实「--tray→--no-tray」是否落 runbook（`docs/`+产品 README/`--help` 文案 grep）；未落补落，落则留痕关闭。
- `#141`/`#151` 留痕「已吸收至主干台账（排期 v3/baseline 校准）」后关闭。
- `docs/sdd/2026-12-15-dual-line-schedule.md`：0.1.40 行标**已发**（58fa0dc+RELEASE-PROBE PASS 四态回执）；0.1.41 行标本块 PR 并记 Q38-7 收口。
- `docs/architecture/migration-baseline.md`：A04/A10 核销行回填（实现 PR/SHA+证据+关闭条件进度）。

## 3. 测试计划（受影响文件清单）

- **console 迁移面**：`configSync.test.tsx`、`reorder.test.ts`、`CandidatePicker.test.tsx`、`PoolEditorPanel.test.tsx`、`IntegrityCard.test.tsx`（改 import 随迁）；删除目录内测试随目录消（约 40 文件）；`Shell.test.tsx`/workbench 测试不动作回归面。
- **console 全量门**：`tsc --noEmit` + `vitest run` + `vite build`（build 链收敛后跑通）+ Playwright e2e 8-project。
- **gateway 迁移面**：`test_responses_adapter.py`、`test_q38_responses_direct.py`（导入门+T3 RED→GREEN 新钉）；全量 pytest（含 parity/s5b/q37r 锁纪律回归）。
- **记账面**：requestlog 表迁移测试（旧行 NULL/新行枚举值）。

## 4. 实施序与验收

| # | 任务 | 依赖 |
|---|---|---|
| T1a | 迁 6 文件+5 测试+3 消费者 import→tsc/vitest 绿 | — |
| T1b | 删 features/* islands/* 残余+构建链收敛（build 纯 vite+tsc+vitest+build 绿） | T1a |
| T2 | responses.py 剥离+导入改+全量 pytest 绿（parity-only） | — |
| T3 | Q38-7 (a) RED→GREEN+direction 列迁移 | T2（同文件族） |
| T4 | PR 留痕/关闭+台账回填 | T1-T3 |
| T5 | bump 0.1.41 四版本位+双 CHANGELOG+全量（pytest/vitest/tsc/build/e2e）→ 发布链 | T0-T4 |

验收：gateway 全量+console vitest/tsc/build+e2e 8-project 全绿；A04 尾/A10 核销证据回填 baseline；Q38-7 随 T3 GREEN 关账（Mac 抽查随链）。回退：T1a/T1b/T2/T3 独立 commit，整 PR 或单 commit revert；无持久数据面（direction 列 ALTER 为加列兼容，旧版读忽略新列——回退零动作）。

**设计状态**：草案（按用户工作单契约转写；实施随 PR 进展回填）｜裁决日期 2026-12-17（工作单 39cc）｜保留项：网关 /dist/islands 路由与 schema 契约不动｜必验平台：Linux 本端全链+CI 门（darwin 由 Mac 抽查/会签随链）｜回退动作：见上｜负责端：vince-pc（Atlasfabric-F4）。

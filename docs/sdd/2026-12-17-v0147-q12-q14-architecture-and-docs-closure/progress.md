# v0.1.47 progress——Q12+Q14 终版回执

分支 feat/v0147-q12-q14-architecture-and-docs-closure（基点 9da3034）。
工作单 39cc 三版串行（0.1.45→46→47）第三棒。

## 遗留（纪律注记，如实）

- **plan.md 落盘滞后**：「plan.md 先行」未在 T1 开工前落盘（设计在会话内完成并
  按此执行），T4 补登（plan.md 补登注记）——下版恢复先落盘再动手。

## T1——server.py 三步拆分（parity-only）✅

| 步 | 提交 | 迁出 | pytest |
|---|---|---|---|
| 1 | c2291a3 | config_handlers.py（4 方法+校验/键助手+常量族） | 1729 passed, 1 skipped（与拆分前逐位等值） |
| 2 | ed2df94 | security_handlers.py（10 方法） | 同上 |
| 3 | 1e5b4af | engine_handlers.py（10 方法+6 助手+_ENGINE_ACTIONS 类属性） | 同上 |

- server.py 4030→2521 行；Handler 基类 = Engine→Security→Config→Cloud→Pools→Base；
- 新模块零反向 import server；config_diff.py 既有反向引用改指 config_handlers；
- 中途修复（步骤内闭环）：方法/模块级函数拼接错位重做、_validate_keys 文件尾
  off-by-one 还原、_ENGINE_ACTIONS 归位（类属性非 deps）、缺失 import 逐个补齐。

## T2——A11/A07/A06/A12 收口 ✅（2f50f01 + f86cbe5）

- Vitest 5.1.2：jest-dom /matchers + 显式 expect.extend（5.x 模块级 extend 不
  粘着）+ Assertion 双参 d.ts；**vitest 387 passed**；
- npm audit 0 漏洞（--registry=registry.npmjs.org——npmmirror 不实现 audit）；
- A07 双根隔离演练测试 3 例（幂等 noop/掩蔽可用/回滚还原零触碰 models/）；
- baseline A06/A07/A11/A12 四行核销；
- 门禁 lint 红灯（jest-dom-types.d.ts 6 error）→ 定向豁免+理由注释（f86cbe5），
  lint 0 error 收口。

## T3——Q14 文档与限制终审 ✅（f67c71a）

- bind-mount denylist 验证钉 6 例（#9 收口）；九条 limitations sweep 全数有主；
- README 六区行对齐现行控制台；AGENTS.md 核查无陈旧结构/--tray 声明；
- **干净环境首通+卸载演练**（隔离 npm prefix/HOME/数据根，随包 README SOP）：
  首演抓出两缺陷，随版修复并复验（演练 v2 全绿）：
  1. doctor config_integrity 聚合偏离 config-domain-effect-matrix.md 外部直改节
     （unknown/external_versioned 误告警「外部直改域」，干净首启顶层 ok:false）
     → 告警集合对齐控制台 IntegrityCard={external_unversioned, corrupted}，
     +4 测试（HTTP/单元混钉）；
  2. ATLASFABRIC_HOME 被 start/status/stop/doctor 静默忽略 → lib.cjs resolveRoot
     单写口（--root > ATLASFABRIC_HOME > ~/.atlasfabric）五处接线，+3 node:test；
  演练 v2：install/start(root 兑现)/status/doctor(integrity ok:true)/healthz 200/
  console 200/stop/uninstall/数据根保留 全绿。

## T4——台账与发布 ✅（e1854d2）

- plan 补登 + 排期 0.1.41–46 已发标注 + 0.1.47 本块重写 + 挂账索引终审计更新；
- 随包 CHANGELOG 补录 0.1.44/45/46（发布时漏行，本版补齐并标注）+ 两账 0.1.47 条目；
- bump 四版本位 0.1.46→0.1.47。

## 全量门禁（终版，全绿）

| 门 | 结果 |
|---|---|
| gateway pytest（全量） | **1742 passed, 1 skipped, 111 subtests**（632.51s；基线 1729+本版新增 13=1742 自洽） |
| console vitest | 387 passed（44 files） |
| console tsc --noEmit | exit 0 |
| console eslint | 0 error（2 存量 warning 不拦门禁） |
| console build | dist/index.html 1,547.66 kB（单文件离线形态保持） |
| Playwright e2e | 128 passed（4 视口×双主题，zones 含 0.1.45 矩阵） |
| bin node:test | 28/28 |
| 干净环境演练 v2 | 全绿（见 T3） |

## 遗留注记（供完成度审计）

1. cloud 域损坏时 /admin/diagnostics 500（server.py 兜底 except 把被诊断对象损坏
   同归「诊断自身故障」）——server.py 本版红线面不行动，待裁决（config_version
   诊断面契约「永不 500」未覆盖此端点，属设计歧义）。
2. 时延感知：预设裁决不引入——维持确定性路由内核（plan/CHANGELOG/排期行三处落档）。
3. raw 生成器：未纳入本版工作单，挂账未排期。
4. 随包 CHANGELOG 0.1.44/45/46 缺行为历史事实，0.1.47 补录（根账当时已有）。

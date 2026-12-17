# plan — v0.1.43 Q08 指标可信度与观测增强（feat/v0143-q08-metrics-credibility）

主写：vince-pc（线 B；用户工作单 39cc）。基点：origin/main = 620ed06（v0.1.42 发布点）。

## 0. 用户契约要点

T1 后端真实全局分位数（/api/metrics totals 增 p50_ms/p95_ms/ttft_p50_ms/ttft_samples，
无身份标签不受凭据门隐藏；F05-a 收口）+ 逐日趋势端点（GET /api/metrics/daily?days=7，
1..30 非法回退 7，no-store，本地时区自然日桶+空日补 0；#1 收口）。
T2 前端四态区分（请求失败/权限不足/空数据/正常有数）+ TTFT 直消费 totals（删加权
平均）+ 双趋势视图分离（逐日 vs 多窗累计）+ UsageWorkbench 归属核对（by_pool/
by_model 独立透明、direction v7 列、预算依据显式标注）。
T3 《指标字典》docs/architecture/metrics-dictionary.md + limitations #1 标 0.1.43
收口 + 台账同步 + bump 0.1.43。

## 0.5 T0：v0.1.42-1 修复（排期裁决带入——Mac 抽查发现，从紧首项）

v0.1.42 诊断 handler `holder_alive` 用 `/proc/<pid>`（Linux-only）——darwin 恒
False → 假「陈旧锁」+next_step 诱导清活锁（Mac 生产 start 形态必现）。修法
（Mac 建议采纳）：复用 engines.py `pid_alive`（os.kill(pid,0) 跨端）+ 跨端钉
（fake /proc 缺失环境仿真 darwin：monkeypatch Path.exists 或抽 helper 注入）。
随本块先落（0.1.43 候选首项）。

## 1. 迁前审视（migration-review §1 摘要）

**基线与范围**：基点 620ed06 已合代码；边界一句话=观测面数字可信度（真全局分位/
逐日序列/四态呈现）与口径文档化。输入=window_rows 原始样本/requests 表；输出=
totals 四字段、新只读端点、控制台呈现重构、字典文档；状态写入者=**零新增**（两个
读端点 + 纯聚合；requestlog 增只读查询方法）；必须保留的失败行为=凭据门语义
（restricted_sections 降级非 401）、no-store、by_pool/by_model 独立红线（R-O5-6）。

| 清单 ID | 证据 | 处置 | 理由 |
|---|---|---|---|
| F05-a | StatusWorkbench.tsx:165-175 by_model 加权平均 TTFT（统计错误：90×100+10×1000→190≠真值 100） | **纳入**（T1/T2） | totals 全局分位直算；前端删加权逻辑 |
| #1（limitations） | 无逐日序列端点（趋势靠 7d 窗口累计） | **纳入**（T1/T2，0.1.43 收口） | daily 端点+双趋势分离 |
| A09 | 池归属消费（baseline 行） | **纳入**（T2 UsageWorkbench，按工作单） | direction v7 列+pool_summary 逐跳核对呈现 |
| v0.1.42-1 | 诊断 holder_alive /proc Linux-only | **纳入**（T0 首项，Mac 从紧挂账） | pid_alive 跨端复用+钉 |
| A01–A12 其余 | — | 无交集（A07 持久配置零触碰；A11→0.1.47） | — |
| 新发现问题 | window_stats（/metrics 抓取 SQL 快路径）与 aggregate_metrics 形状漂移风险 | **保留现状+字典注明** | 两面消费者不同（Prometheus 抓取 vs 控制台）；字典单列形状防误读 |

**停止条件检查**：所有权=observability/requestlog/server+console 本端域；对外契约=
/additive（totals 增键、新端点）；冻结路径/生产数据=不触（只读 SQL）；测试可隔离=
黄金数学样本直钉；回退=单 commit revert。

## 2. 设计

### T1a 真实全局分位（observability.py）
`aggregate_metrics`：循环内累计全局 `durations`/`ttfts` 数组（与 by_model 累计并行）；
输出 totals 增 `p50_ms`/`p95_ms`（全样本 duration 分位）、`ttft_p50_ms`（有值行
分位，缺失→null 不伪造 0——既有纪律）、`ttft_samples`（有值样本数）。by_model
凭据门剥离不受影响（totals 无身份标签）。/metrics 抓取 SQL 快路径（window_stats）
不动（形状漂移风险→字典单列）。

### T1b 逐日序列（requestlog.py + server.py）
`RequestLog.daily_series(days, today_local)`：SQL `WHERE ts >= :cutoff` +
`SELECT substr(ts,1,10) …`？——**本地时区自然日**：Python 侧分桶（SQL 取窗口原始
行 ts/status/tokens，按 `datetime.fromisoformat(ts).astimezone().date()` 分桶；
行量=days 天全量——7 天量级可控，30 天上限有界）；返回连续 days 天
`[{date, requests, errors, tokens_in, tokens_in_cached, tokens_out}]`，空日补 0。
`GET /api/metrics/daily?days=N`：days 解析 1..30，非法/越界回退 7；no-store；
只读零副作用；**不涉凭据段**（无身份标签——任何遥测权限形态可见，与 totals 同权）。

### T2 控制台
- StatusWorkbench：`ttftLabel` 直消费 `one.totals.ttft_p50_ms`（null→「—」，样本
  0→「—」；删加权平均块）；四态判定器（fetchError→请求失败；restricted_sections
  显式→权限不足；totals.requests===0 或 ttft_samples===0→空数据「—」；否则正常）；
  趋势区拆分：「近 7 日逐日趋势」（新 /api/metrics/daily?days=7 柱状，date 轴）与
  「多窗口累计对比」（既有 1h/24h/今日/7d 四窗保留）。
- UsageWorkbench：四态同构；by_pool/by_model 双表独立呈现（既有红线保持）+请求行
  pool_summary 逐跳轨迹与 `direction`（v7 列）列呈现（/api/requests 行已带——
  受限面白名单外？direction 已入 SAFE_FIELDS ✓）；预算/余额区显式依据标注
  （Token 阈值/上游探针来源；无单价依据不显示实付金额——现状核对后钉）。

### T3 字典与台账
- `docs/architecture/metrics-dictionary.md`：五端点（/api/metrics、/api/metrics/daily、
  /api/metrics/providers、/api/requests、/metrics）逐面记录窗口/样本/单位/刷新/
  缺失-受限-失败语义/费用估算规则（Token 阈值与探针口径；无单价依据不标金额）。
- limitations #1 标 0.1.43 收口；schedule 0.1.42 已发/0.1.42-1 挂账状态/0.1.43
  本块；quality progress Q08 行更新。

## 3. 测试计划（TDD）

- **黄金数学样本**（test_metrics_api.py）：A 90×100ms+B 10×1000ms →
  totals.p50_ms==100、p95_ms==1000、ttft_p50_ms==100、ttft_samples 合计；
  by_model 凭据门剥离后 totals 四字段仍在场。
- **逐日序列**：跨多日+中间空日+本地午夜边界（ts 注入多日 UTC 值，本地桶断言）
  +days 非法回退 7+no-store。
- **归属**：pool_summary/direction 行呈现；by_pool/by_model 独立数字可不同。
- **前端**：四态四例（失败/受限/空/正常——空窗不误报「需钥匙」）+TTFT 直消费+
  双趋势渲染；UsageWorkbench 预算依据标注钉。
- **T0**：诊断 holder_alive 跨端钉（fake 环境无 /proc → 存活 pid 仍判活）。
- 全量：pytest + vitest/tsc/build + Playwright e2e + bin。

## 4. 实施序

| # | 任务 | 依赖 |
|---|---|---|
| T0 | v0.1.42-1 holder_alive 跨端修复（RED→GREEN） | — |
| T1a | totals 全局分位（黄金样本 RED→GREEN） | — |
| T1b | /api/metrics/daily（RED→GREEN：序列/空日/边界/days 钳制） | — |
| T2 | StatusWorkbench 四态+双趋势+TTFT 直消费；UsageWorkbench 四态+归属核对呈现+预算依据（RED→GREEN） | T1a/T1b |
| T3 | 指标字典+limitations #1+台账+bump 0.1.43+全量 | T0-T2 |

**设计状态**：草案（工作单 39cc 转写+T0 排期带入）｜裁决 2026-12-17｜保留项：凭据
门语义/no-store/by_pool-by_model 红线/window_stats 形状｜必验平台：Linux 全量+CI
（darwin 随 Mac 抽查）｜回退：单 commit revert｜负责端：vince-pc。

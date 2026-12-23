# 指标字典（Q08，0.1.43）

观测面五端点的窗口、样本、单位、刷新周期与缺失/受限/失败语义的单一定义源。
前端消费面（StatusWorkbench/UsageWorkbench）与本字典冲突时，以字典+测试钉为准。

## 通用语义

- **样本**：一行 `requests` 账（RequestLog.record 写入；ts=UTC ISO+00:00 存储）。
- **窗口**：服务端按 `window` 参数解析锚点（`resolve_window`；day/month=本地时区
  自然边界 R-O5-7；1h/24h/7d=回看窗）。
- **凭据门（受限降级）**：policy 非 off 且无有效凭据 → 明细段**不返回**（非 401），
  响应带 `restricted_sections` 数组标注缺失段；行骨架/无身份聚合照常返回。
- **no-store**：差异化响应（受限/特权两态）一律 `Cache-Control: no-store`。
- **缺失语义**：TTFT 只对有值行取分位（缺失不伪造 0；无有效样本 → `null`）；
  Token 缺列按 0 计（legacy 行）。
- **费用估算规则**：预算/余额面只呈现**阈值与余量口径**（依据=上游探针或 OAuth
  窗口视图或 Token 阈值 `budget_warning`）；**无单价数据，不折算实付金额**。
- **direction**（v7 记账列）：`chat`｜`anthropic`｜`responses_native`｜
  `responses_bridge`；未达传输的 responses 行与存量行 NULL。

## GET /api/metrics

- 参数：`window`（白名单 1h/24h/day/7d/month/all；非法回退缺省窗）。
- 聚合：`observability.aggregate_metrics(window_rows(from_ts))`——窗口内**全部
  有效原始样本**的 Python 内存聚合（非 SQL 近似）。
- `totals`（无身份标签——凭据门不影响）：
  `requests`/`errors`（status≥400 或 error 非空）/`error_rate`（6 位舍入）/
  `tokens_in`/`tokens_in_cached`/`tokens_out`；
  **0.1.43 起增全局真实分位**：`p50_ms`/`p95_ms`（duration 全样本；空窗=0）、
  `ttft_p50_ms`（有值行分位；无样本=null）、`ttft_samples`（有值样本数）。
- `by_model`（凭据门内段）：model 列=**物理落点**；每模型
  requests/errors/tokens_*/duration_sum_ms/duration_p50_ms/duration_p95_ms/
  ttft_p50_ms/ttft_p95_ms。
- `by_pool`（凭据门内段；R-O5-6 与 by_model 独立红线）：pool_summary 列聚合；
  用户视角（池路由请求）；存量 NULL summary 行不计入口径（`by_pool_note` 固定
  说明；不做 (direct) 组）；行上限超限 `by_pool_truncated=true` 诚实降级。
- 刷新：控制台 react-query 主动拉取（无服务端推送）。

## GET /api/metrics/daily（0.1.43 新增）

- 参数：`days` 整数 1..30；非法/越界**回退 7**。
- 序列：连续 `days` 天**网关本地时区自然日**桶（行 ts → 本地日期归置）；
  空日补 0（`date`/`requests`/`errors`/`tokens_in`/`tokens_in_cached`/
  `tokens_out`）； oldest→newest。
- 无身份标签（任何遥测权限形态可见——与 totals 同权）；no-store；只读。
- 边界：本地午夜切桶（UTC 存储轴换算）；畸形 ts 行如实丢弃不炸序列。

## GET /api/metrics/providers

- 参数：`window` ∈ {24h, 7d, 30d}；非法回退 24h。
- `providers[]`：provider 身份聚合（v6 provider 记账列；SQL 直聚）——
  requests/errors/tokens_*/rate_limited 等；`(unknown)` 组收编 NULL 行。
- **整段凭据门**：受限 → `providers: []` + `restricted_sections:["providers"]`。
- `budget_warning`：`{threshold, observed}`（observed=tokens_in+tokens_out 超过
  provider 配置 `budget_warning` Token 阈值时携带）——**Token 阈值口径，非金额**。

## GET /api/requests

- 参数：`limit` 1..500（缺省 50）；ORDER BY rowid DESC。
- `id`：行 id（0.1.56 R3 起）——请求关联号，与 `pool_summary.request_id` 同源
  （落账回戳）；跳转主键，非身份字段，受限面同样可见。
- **受限行白名单**（无钥匙）：id/ts/route/status/duration_ms/request_bytes/
  response_bytes/error（C1 固定码面）/ttft_ms/tokens_in/tokens_in_cached/
  tokens_out/direction；响应带 `restricted_sections:["requests.detail"]`。
- **detail 门**（有钥匙）增身份列：model（物理落点）/upstream/provider/key_name/
  pool_summary。
- `pool_summary`（v1 形白名单投影）：逐跳轨迹（attempts[]：ordinal/candidate_id/
  route/status/ok/committed/duration_ms/**wait_ms/switch**（0.1.56 R3：重试等待与
  切换原因固定码）**/tokens_in/tokens_out/cache_read/cache_creation/usage_known/
  provider/physical_model**（0.1.57 C1：逐尝试计量随行——tokens_in 恒总输入含
  两缓存分量；cache_creation 写价与 cache_read 读价分列不压扁；usage 未知行
  tokens 为 null 不冒认零））+ pool/outcome/attempt_count/retry_count/fallback_count/
  requested_model（净化展示字段）+ **candidate_order**（选择代候选全序：
  disposition=attempted|blocked|skipped + 固定码 reason）/ **retry_wait_ms** /
  **total_elapsed_ms** / **truncated**+**attempts_total**（轨迹截断） /
  **request_id**（关联号）。旧摘要行缺新键 = 历史未记录（读面不补算）。
- 配置面字符串（candidate_id/provider/model 等）写面与读面双层长度钳制
  （120 字符）；凭据与上游原文不入账（C1）。
- **计量明细（0.1.57 C1 · T-18）**：每次真实发送一条，落库 `request_attempts`
  表（UNIQUE(request_id, ordinal)+INSERT OR IGNORE——幂等=同投影重放，迁移
  回填/写重试不叠加；跨行不合并）。跳过候选不计费；失败尝试保留上游报告
  用量（缓存分列）；流中断/旧行缺证据=unknown（tokens NULL + unknown_reason
  =stream_no_tail|no_usage_evidence），明确零=已知零；摘要截断行 truncated=1。
  与 requests 行同事务写入、同事务清理（forget）；读面经 C3 /api/metrics/costs
  聚合暴露（C1 无独立读端点）。
- 控制台消费：UsageWorkbench 请求表「物理模型（落点）/方向」列 + 展开轨迹。

## GET /api/requests/{id}

- **单行详情**（0.1.56 R3）：按关联号取行——UsageWorkbench「按关联号跳转」
  数据源。投影与列表同构（受限态行骨架 + `restricted_sections`，明细态全行）；
  两态 `Cache-Control: no-store`。`id` 非数字或行不存在 → 404（不区分缺失形态）。
- **读时估值 `cost.attempts[]`**（0.1.58 C2 · T-19，仅明细态）：逐计量行按其
  自身时点匹配 `config/prices.json` 价目区间（键=provider/actual_model/币种，
  UTC ISO 左闭右开，命中取 from 最晚），返回 `amount`（精确十进制字符串，
  展示层才舍入）/`currency`/`price_version`（估值所用**价目文件 revision**
  ——区间命中时点价的载体文件版本，非条目级序号）/`missing`/`clamped`
  （普通分量被钳 0=tokens_in < read+creation 的上游报数异常，显式可见）。
  公式 (输入−cache_read−cache_creation)×普通价 + read×读价 + creation×写价
  + 输出×输出价，/1e6。缺价只阻断非零分量，非零分量缺价 → amount=null +
  missing=<价列名>（不做部分估算）；无区间匹配 → missing="input"；用量未知 →
  missing="usage_unknown:<C1 unknown_reason>" 直通；已知零估 "0"。同键多币种
  各自成行（按币种独立核对，禁混加）；C1 前旧行无计量明细 → attempts 空表
  不虚构。金额不落库——改价后历史事件按区间语义自然复查（修正=新增更正区间）。
  价目维护面 PUT/GET `/admin/prices`（af-native-api-contract.md 登载）；
  控制台编辑面在 W 块（本版仅 CLI/API）。

## GET /api/metrics/costs（C3 · T-20，0.1.59）

- **窗口成本聚合**（读时派生，金额不落库）：窗口 {24h,7d,30d} **独立枚举**
  （未知值 400 invalid_window——显式预算语义不静默回退，与 /api/metrics
  展示面回退不同则）；`as_of` 显式可选（缺省 now，分页/汇总共用同一截止
  时点）；窗=[from, to) 半开含头不含尾（固定时钟可测）。
- `by_currency[]`（凭据门内段——status+threshold 组合可泄漏金额区间，整体
  层裁决 ③）：组键 (provider, currency) 升序、null 殿后；每组
  `estimated_amount`（Decimal 字符串精确直和）/`estimated_count`/四态
  `status`（reached≥阈值｜incomplete<阈值且有未知项｜unset 无阈值｜
  ok<阈值且证据完整）/`threshold`（仅管理门 `/admin/costs/budgets` 可读，
  聚合面 detail 态随组返回）。
- **分原因计数（T19-X1）两级口径**（C3-F/X2 收口）：**组级=币种平行视图**
  （同键多币种下一笔可入多组）；**顶层=尝试级唯一分类**（unknown→1；
  无任何币种区间命中→unpriced 1；否则命中区间但任何视图都估不出→
  missing_price 1——禁叠加各组笔数，#195 契约）。missing_price（区间命中
  但价列缺）与 unpriced（无价目键或时点无区间命中）分列；
  unsupported_unit_count（C2 原因码尚无生产者，契约位恒 0）；
  null 币种组（无价目键）笔数作为**供应方级证据缺口**传播进该供应方所有
  币种组的 status 判定——AC-20a 语义，不改各组计数。
- `legacy_unattributed_requests`（窗内父行数−计量行覆盖去重父行数；旧行/
  缺口不归属不推算）+ `coverage_incomplete`（**日志覆盖语义**，C3-G 收窄：
  legacy 或 metering_failures>0——证据缺口不入此字段，留组内计数+status）
  + `metering_failures_total`（C1 fail-visible 计数
  回显，进程生命周期）。**秒粒度半开窗注记（出口评审 F1）**：as_of=now 时
  同秒写入行被 `to=as_of` 的 `<` 排除——「刚发完就查」少算最后一秒，下一秒
  自愈（attempts/requests 两查同轴一致）；已知语义，不改代码。受限态=providers 面先例：窗口级总量骨架 +
  `restricted_sections:["by_currency"]`。聚合不携带账号/密钥/原始请求/错误
  文本；display_enabled 仅控制台金额展示开关（C3-B），API 按门独立返回；
  提示不参与选路（D5 裁决）。

## GET /metrics（Prometheus 抓取）
- 文本 0.0.4；**SQL 直聚快路径**（window_stats：不物化全史行、**不含分位数**）。
- totals 计数族 + by_status + engines_owned/version/anomalies；
  `include_model_series=False`（受限面）→ 模型标签序列剔除+固定注释行。
- 与 /api/metrics 形状**有意不同**（抓取面无分位字段）——消费方勿混用。

## 控制台四态（消费侧语义）

| 态 | 判定 | 呈现 |
|---|---|---|
| 请求失败 | fetch isError（5xx/网络） | 「请求失败」Badge/卡，不显示数字 |
| 权限不足 | `restricted_sections` 非空（显式） | 「权限不足（明细段需钥匙）」；无身份标签段照常 |
| 空数据 | `totals.requests===0` 或相关样本数 0 | 「—」；**绝不显示「需钥匙」**（空≠无权） |
| 正常有数 | 其余 | 数字+样本数注记 |

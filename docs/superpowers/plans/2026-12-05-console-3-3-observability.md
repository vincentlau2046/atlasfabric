# ③-3 观测块（0.1.4）+ 架构增量改造 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** AF 网关获得自有观测能力（异常环形缓冲 + Prometheus /metrics + JSON /api/metrics + token/TTFT 采集），控制台用量页与状态页异常/指标块实装；同时对 0.1.3 过程暴露的架构问题做增量改造（请求日志 schema 版本化、观测面模块拆分、构建确定性）。

**Architecture:** 观测面从 server.py 拆出独立 `observability.py`（AnomalyCollector + 聚合 + Prometheus 文本 + SSE 旁路扫描器）；requestlog 引入极简 schema_version 迁移；采集零新依赖（stdlib + 现有 http.client iter_chunks 旁路）。控制台新 api client `metrics.ts`/`anomalies.ts`，用量页与状态页两块实装。

**Tech Stack:** Python 3.11 stdlib-only（网关既定纪律）、React 19 + Vitest（控制台既定）。

**Spec:** 交付文档 §6 版本节奏（0.1.4 = ③-3 观测块 + 本轮新增架构增量改造授权）；IF `.47` 基线语义 = anomaly_collector.py（R9）/ prometheus.py / proxy/metrics_exporter.py（R6）/ request_log_db.py；控制台对照 = `.47` dashboard 用量页 + 异常看板（数据逻辑吸收，形态重构既定裁决）。

## Global Constraints

- 网关零新依赖（stdlib only）；不碰转发核心路径（PR-14 冻结 + #42 例外范围不变）
- 观测失败不扰数据面：usage 解析失败 → token 记 0 继续透传，不发异常事件
- 脱敏红线：请求日志/异常事件不含请求体、不含密钥（key_name 不进异常事件）
- 无伪造纪律延续：无数据 → 「暂无数据」，不画 0
- 版本 0.1.4（patch+1）；e2e 扩步保持全 PASS 链

## Review Focus

- 流式 SSE 旁路扫描不得破坏透传字节序/边界（畸形 chunk、跨 chunk 截断的 data: 行、无 usage 的流）
- token 解析面对 OpenAI/Anthropic 双协议 + 各家 usage 形态差异（prompt_tokens_details.cached_tokens vs prompt_tokens_cached vs cache_read_input_tokens）——解析失败记 0 不抛
- 聚合窗口边界：窗口起点 = now-window；空窗口返回零值结构而非 404/空对象
- 迁移幂等：老库（无新列）升级、新库直建、重复启动均不改坏数据
- Prometheus 文本转义：model 标签值含引号/反斜杠时的转义

---

### Task 1: 请求日志 schema 版本化 + token/TTFT 列（M-A1）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/requestlog.py`
- Test: `packages/product/gateway/tests/test_requestlog_migration.py`（新建）

**Interfaces:**
- Consumes: 现有 `RequestLog.record(...)` 签名（向后兼容：新参数 ttft_ms/tokens_in/tokens_in_cached/tokens_out 均关键字参数默认 0）
- Produces: `RequestLog.record(..., ttft_ms=0, tokens_in=0, tokens_in_cached=0, tokens_out=0)`；`RequestLog.SCHEMA_VERSION = 2`；内部 `_MIGRATIONS: list[tuple[int, str]]` 有序迁移表 + `PRAGMA user_version` 守卫

- [ ] **Step 1: 失败测试**——(a) 老库（手工建 v1 表无新列）插入带 token 行后可查回新列；(b) 新库直建即含新列且 user_version=2；(c) 同一实例重复初始化（模拟重启）幂等不报错不重复加列；(d) 旧行（迁移前 NULL）聚合查询按 0 处理（由 Task 4 消费，本任务只断言 NULL 行存在且新列可空）

- [ ] **Step 2: 运行确认失败**（`python -m unittest tests.test_requestlog_migration -v`，AttributeError/OperationalError 形态）

- [ ] **Step 3: 实现**——`SCHEMA_VERSION=2`；`_MIGRATIONS=[(2, "ALTER TABLE requests ADD COLUMN ttft_ms INTEGER"), ...×4 列]`；init 时 `PRAGMA user_version` < 2 则逐条执行（ALTER 不幂等 → 先查 `PRAGMA table_info` 判列存在）后 `PRAGMA user_version = 2`；record 扩参

- [ ] **Step 4: 运行确认通过 + 全套件不回归**

- [ ] **Step 5: Commit** `feat(③-3): 请求日志 schema v2（token/TTFT 列 + user_version 迁移）`

### Task 2: 采集层——usage 解析 + SSE 旁路扫描器（M-A4 并入 observability.py 首块）

**Files:**
- Create: `packages/product/gateway/atlasfabric_gateway/observability.py`（先只含采集层）
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（转发路径接旁路扫描器：非流式解析响应体 usage；流式 iter_chunks 旁路 tee）
- Test: `packages/product/gateway/tests/test_usage_capture.py`（新建）

**Interfaces:**
- Produces: `parse_usage(body: bytes, content_type: str) -> tuple[int,int,int]`（tokens_in, tokens_in_cached, tokens_out；失败/无 usage → (0,0,0)）；`SseUsageScanner` 类：`feed(chunk: bytes) -> None`、`.result -> tuple[int,int,int]`、`.ttft_ms -> int | None`、`mark_first_byte()`；线程无关（每请求一实例）
- Server 集成：`_proxy_inference` 成功路径调用后把四值传入 `_record(...)`

- [ ] **Step 1: 失败测试**——(a) OpenAI 非流式 `{"usage":{"prompt_tokens":10,"completion_tokens":5,"prompt_tokens_details":{"cached_tokens":4}}}` → (10,4,5)；(b) IF 风格 `{"usage":{"prompt_tokens":10,"completion_tokens":5,"prompt_tokens_cached":4}}` → (10,4,5)；(c) Anthropic `{"usage":{"input_tokens":7,"output_tokens":3,"cache_read_input_tokens":2}}` → (7,2,3)；(d) 无 usage/畸形 JSON/空体 → (0,0,0) 不抛；(e) SSE 跨 chunk 截断的 `data: {"usage":...}` 拼接后可解析（feed 两次）；(f) OpenAI 流含 usage chunk → 结果取该 chunk；(g) Anthropic 流 `message_delta` usage 累加 output_tokens（start→delta 两事件）；(h) 纯文本流无 usage → (0,0,0)；(i) ttft：mark_first_byte 在 feed 前后时序正确（用注入时钟或 time.monotonic 宽松断言 ≥0）

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**——`parse_usage` 按 content-type 分支（json → usage dict 提取；其余 (0,0,0)）；`SseUsageScanner` 行缓冲按 `\n` 切、`data:` 前缀行 JSON 解析、OpenAI 取首个含 usage 对象、Anthropic 识别 `message_start`(input/cache) 与 `message_delta`(output 累加)；透传字节零改动（扫描器只读旁路）

- [ ] **Step 4: 运行确认通过 + 全套件**

- [ ] **Step 5: Commit** `feat(③-3): usage/TTFT 采集层（双协议 + SSE 旁路扫描）`

### Task 3: AnomalyCollector + 发射点 + /api/anomalies（M-A3 模块落位）

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/observability.py`（追加 AnomalyCollector）
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（错误信封各发射点接线 + 路由 `GET /api/anomalies`；观测路由与聚合移出 server.py 直连 observability）
- Test: `packages/product/gateway/tests/test_anomalies.py`（新建）

**Interfaces:**
- Produces: `AnomalyEvent` dataclass（同 IF R9 字段）；`AnomalyCollector(maxsize=500)`：`.record(**fields)`（id 生成 hex(ts_ms)-counter）、`.query(since=0.0, limit=100, category=None, severity=None) -> list[AnomalyEvent]`（时间倒序）、`.count() -> int`；server 侧 `_emit_anomaly(category, severity, model, status_code, message, possible_cause, detail=None)`
- HTTP: `GET /api/anomalies?since=&limit=&category=&severity=` → `{"events":[...], "count":n}`（limit ≤ 500 封顶）

- [ ] **Step 1: 失败测试**——(a) 环形缓冲溢出淘汰最旧（600 条 → count=500 且最旧 id 为第 101 条）；(b) query 过滤 category/severity/since 组合 + 倒序；(c) HTTP 层：401 invalid_api_key 请求 → /api/anomalies 出现 auth/warning 事件（model=请求体 model，message 含 invalid_api_key，status_code=401）；(d) 404 no_route → routing/warning；(e) 503 engine_unavailable → routing/warning；(f) 502 upstream_unreachable → model/error；(g) 503 switching → routing/warning 且 model=被请求模型；(h) limit 封顶 500（limit=9999 → 服务端按 500 处理）；(i) 异常事件 JSON 不含 key/请求体字段（脱敏断言：序列化文本中不含请求体 content）

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**——collector 照 R2/R3；发射点接线 server.py 现有错误路径（401/404/400/409/502/503 各一）；collector 实例挂 `srv.anomalies`

- [ ] **Step 4: 运行确认通过 + 全套件**

- [ ] **Step 5: Commit** `feat(③-3): AnomalyCollector 环形缓冲 + 错误信封发射点 + /api/anomalies`

### Task 4: /api/metrics 聚合 + /metrics Prometheus 文本

**Files:**
- Modify: `packages/product/gateway/atlasfabric_gateway/observability.py`（聚合 + 文本导出）
- Modify: `packages/product/gateway/atlasfabric_gateway/requestlog.py`（只读查询方法：`window_rows(window) -> list[dict]`）
- Modify: `packages/product/gateway/atlasfabric_gateway/server.py`（路由 `GET /api/metrics`、`GET /metrics`）
- Test: `packages/product/gateway/tests/test_metrics_api.py`（新建）

**Interfaces:**
- Produces: `aggregate_metrics(rows: list[dict], window: str, from_ts: str, to_ts: str) -> dict`（纯函数）；`render_prometheus(stats: dict, anomalies_count: int, engines_owned: int, version: str) -> str`（纯函数）；HTTP `GET /api/metrics?window=1h|24h|7d|all`、`GET /metrics`（text/plain; version=0.0.4）
- 聚合形状：`{window, from_ts, to_ts, totals:{requests, errors, error_rate, tokens_in, tokens_in_cached, tokens_out}, by_model:[{model, requests, errors, tokens_in, tokens_in_cached, tokens_out, duration_p50_ms, duration_p95_ms, ttft_p50_ms, ttft_p95_ms}], by_status:{"2xx":n,"4xx":n,"5xx":n}}`

- [ ] **Step 1: 失败测试**——(a) 预置混合行（多模型/多状态/含 token 列）→ 聚合数值精确断言（含 p50/p95 内插与 IF quantile 同语义）；(b) 空行集 → 零值结构（totals 全 0、by_model=[]、by_status 全 0）不抛；(c) window 非法 → 回退 24h；(d) NULL token 旧行按 0；(e) /metrics 文本含全部指标族 + 标签转义（model 值带引号 → `\"`）；(f) /metrics 内容类型 `text/plain; version=0.0.4; charset=utf-8`；(g) HTTP 集成：发 2 个请求（1 成功 1 401）后 /api/metrics totals.requests=2 errors=1

- [ ] **Step 2: 运行确认失败**

- [ ] **Step 3: 实现**——聚合纯函数（p50/p95 用 Task 2 同款 quantile 语义，从 duration_ms/ttft_ms 列现算）；Prometheus 文本渲染（计数器累计自 requests 表全历史 + anomalies count/类别计数 + engines_owned 从 mgr.view 派生 + build_info{version}）

- [ ] **Step 4: 运行确认通过 + 全套件**

- [ ] **Step 5: Commit** `feat(③-3): /api/metrics 聚合 + /metrics Prometheus 文本导出`

### Task 5: 控制台——用量页实装 + 状态页异常/指标块

**Files:**
- Create: `packages/console/src/api/af/metrics.ts`、`packages/console/src/api/af/anomalies.ts`
- Modify: `packages/console/src/features/usage/UsagePage.tsx`（替换 UnderConstruction → 实装面板，可复用本目录 usage.css 基建；IF 岛 UsagePanel.tsx 保持不动不路由）
- Modify: `packages/console/src/features/status/StatusPage.tsx`（uc-anomaly/uc-metrics 占位 → 实装）
- Test: `packages/console/src/features/usage/UsagePage.test.tsx` 更新 + `packages/console/src/features/status/StatusPage.test.tsx` 扩展

**Interfaces:**
- Consumes: 网关 `GET /api/metrics?window=`、`GET /api/anomalies?limit=20`（verdict 形状与 0.1.3 engines.ts 一致：{ok,result}/{kind:failed,...}）
- Produces: `fetchMetrics(window) -> MetricsResult`、`fetchAnomalies(limit) -> AnomaliesResult`；用量页 UI：窗口切换（1h/24h/7d/all）+ KPI 行（请求/错误率/tokens in·out）+ 按模型表 + 状态分布；状态页：异常块（severity 徽标 + message + possible_cause + 相对时间）、指标块（1h KPI 摘要 + 「查看用量」链到 #/usage）

- [ ] **Step 1: 失败测试**——(a) 用量页渲染聚合 KPI/表（stub fetchMetrics 固定样例）；(b) 空数据 → 「暂无数据」且不出现 0 冒充；(c) 窗口切换重取；(d) 网关失败 → 错误态（不用 mock 数据冒充）；(e) 状态页异常块渲染 severity 徽标与 possible_cause；(f) 指标块渲染 1h KPI + 用量页链接；(g) tsc --noEmit 干净

- [ ] **Step 2: 运行确认失败**（`npx vitest run src/features/usage src/features/status --reporter=dot`）

- [ ] **Step 3: 实现**——api client（fetchVerdict 模式沿用）；UsagePage 重写（Card+表格沿用 ui-kit；IFCharts 调色板不用——本轮无图表，纯 KPI/表，图表属后续视觉轮）；StatusPage 两块实装

- [ ] **Step 4: vitest 全绿 + npx tsc --noEmit + 全 console 套件**

- [ ] **Step 5: Commit** `feat(console): 用量页实装 + 状态页异常/指标块（③-3）`

### Task 6: 构建确定性（M-A2）+ e2e 扩步 + 版本 0.1.4

**Files:**
- Modify: `scripts/build-product.mjs`（确定性 tar：条目排序 + 固定 mtime=epoch/uid=0/gid=0/mode 规整 + gzip 无时间戳——若 npm pack 层引入时间戳则在 pack 后重打 tar）
- Modify: `scripts/acceptance/product-e2e.sh`（步 15：401 请求 → /api/anomalies 出 auth 事件；步 16：/api/metrics totals ≥ 步 7 请求数 + /metrics 文本含 atlasfabric_requests_total；步 17：流式请求后请求日志含 tokens_out>0）
- Modify: `packages/product/package.json`（0.1.4）、`packages/product/CHANGELOG.md`（0.1.4 条目）、网关 `__version__` 派生不变（构建时从 package.json 取）

**Interfaces:**
- Produces: 同内容两次构建 sha256 一致（验收硬指标）；e2e 17 步全 PASS

- [ ] **Step 1: 失败验证**——连续两次 `node scripts/build-product.mjs` sha 不同（记录现状，已有 0.1.3 证据，可复跑留档）

- [ ] **Step 2: 实现确定性打包**——重打 tar：entries 排序、mtime/uid/gid/mode 固定、gzip mtime=0；pack 产物解包后重打（npm pack 的 tar 不受控）

- [ ] **Step 3: 验证**——连续两次构建 sha256 相同；解包 diff 内容与单次构建一致（文件集合与内容 hash 相同）

- [ ] **Step 4: e2e 扩步 + 版本/CHANGELOG**——bash -n 通过；本地 e2e 17 步全 PASS

- [ ] **Step 5: Commit** `feat(product): 构建确定性 + e2e 17 步 + 版本 0.1.4`

### Task 7: 终审 + 双端验收 + 发布

- [ ] fresh-context 终审（子代理，模型显式指定；子代理路由不可用时自审并标注）→ FIX-FIRST → 单轮修复（TDD RED→GREEN）
- [ ] Ubuntu（vince-pc）同 harness e2e 17 步（观测块无 GPU 依赖，不占真机窗口；用 vincepc-stable 通道）
- [ ] 制品冻结 + Mac e2e + CHANGELOG 终稿
- [ ] PR → merge → release v0.1.4 → publish.yml（tag+sha）→ registry 三重复核 + 安装冒烟 → 交付文档回填

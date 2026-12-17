# v0.1.46 — Q11 性能基线 + 托盘 #5/#6 收口 + A09（工作单 39cc，三版串行第二棒）

**模式**：0.1.45 已合入打 tag（main=f22998b）后启动（串行纪律）。
**边界红线（工单）**：不改路由核心选路/冷却逻辑；不改前端业务功能；不破坏
单文件 HTML 与离线安装能力。本版网关源码改动面=仅 tray_state 读面测试钉
（T3），前端零改动。

## 0. 迁前审视

| 项 | 纳入/保留/延期 | 理由 |
|---|---|---|
| perf-baseline.py（T1） | 纳入 | 工单明确；stdlib-only（随包运行时可跑，不引入 pip 依赖） |
| 1h soak 门禁（T2） | 纳入（预设裁决） | 8h/24h 命令写报告供异步补跑，不阻塞发版 |
| 托盘慢头真回环测试（T3） | 纳入 | #6 重审窗口条件（「读面换可取消传输时随带真回环慢头回归」）本版主动兑现：不动实现、补真实 socket 钉 |
| read_bearer_key 复核（T3） | 纳入（仅复核） | 状态读面已不调用（S4b-1 保留体），复核结论落报告；不改语义 |
| 路由内核 | 不适用 | 红线：零选路/冷却改动 |
| 前端 | 不适用 | 红线：零业务功能改动（perf 报告含包体对照，不改产物） |

## 1. 设计

### T1/T2 scripts/perf-baseline.py（stdlib-only，实报实 measurement）
指标与口径（报告=docs/architecture/perf-baseline-0.1.46.md，原始数据随附）：
1. **包体大小**：`packages/product/console/index.html` 字节数（对照基线
   1,495,516=0.1.40 记录值；增长归因逐条列出）。
2. **首屏 API 请求数**（对照 9）：模拟控制台首挂载查询集（/api/status、
   /admin/pools、/admin/pools/catalog、/admin/pools/status、/admin/cloud/providers、
   /admin/oauth/accounts、/admin/quota、/admin/profiles、/admin/bindings、
   /admin/config/version）逐一实测 200 并计数——口径注记：模拟装载序列实测
   （非浏览器 network 实测）；浏览器侧精确计数随 e2e 可加注（不阻塞）。
3. **60s 轮询开销**：/admin/config/version 60s 连打计次 + 单请求耗时分布
   （p50/max）+ 响应字节数（轻量端点成本核算）。
4. **长列表**：向 requests.db 灌 1k/10k 行（经 /v1 真实请求打桩上游）→
   /api/requests?limit=100 载荷字节/序列化耗时/SQLite 查询耗时（sqlite3 直读）。
5. **RSS 内存**：/proc/<gw pid>/status 采样（soak 期每 10s）；增长上界判据
   （soak 内 RSS 净增长 < 32MB 视为无泄漏形态；原始曲线全量落报告）。
6. **代理/SSE 转发额外延迟**：脚本内 stdlib 起最小 SSE 上游（真实流形）→
   同请求直连 vs 经网关 TTFB 差值（ns 级计时，多次取中位）。
7. **SQLite 1k/10k**：行数/库字节/查询耗时三点（0/1k/10k）。
- **T2 soak 门禁**：`--soak-seconds 3600`（1h）——零 5xx + FD 数稳定（净增
  < 10）+ RSS 判据内；原始采样逐条落盘。8h/24h 异步命令写入报告。

### T3 托盘 #5/#6（真回环慢头钉 + read_bearer_key 复核）
- 新增 `tests/test_tray_state_slowpeer.py`：**真实本地回环 socket**——
  ① 慢头服务器（accept 后 stall，永不回响应头）→ `_fetch_json(timeout=t)`
  有界返回（实测墙钟 ≤ 2×t + 裕量；断言 ≤ 2×t×1.5 容差，无无界挂死）；
  ② 慢体服务器（头即回、体逐字节拖延迟）→ deadline 总预算有界（≤ 2×t 裕量）；
  ③ read_bearer_key 复核钉（policy=off/无 key/异常→None 三态，S4b-1 语义
  不变的真函数钉——此前测试为 mock 形，本版补真函数直调钉）。
- known-limitations #5/#6 收口行 + migration-baseline A09 关闭（性能记录
  尾巴随本版 perf 报告落盘）。

## 2. 实施序（TDD/证据序）

| # | 任务 | 依赖 |
|---|---|---|
| T3 | 慢头/慢体真回环钉 + read_bearer_key 真函数钉（RED→GREEN） | — |
| T1 | perf-baseline.py 短 soak 自检（--soak-seconds 20 形态）+ 报告骨架 | — |
| T2 | 1h 门禁实跑（--soak-seconds 3600）+ 报告落盘（原始数据+8h/24h 命令） | T1 |
| T4 | 台账（limitations #5/#6 收口行、baseline A09 关闭、schedule 0.1.45 已发+0.1.46 本块）+CHANGELOG+bump 0.1.46 | 全部 |

**验收**：gateway pytest 全量（含新钉）+ console vitest/tsc/build/lint + e2e +
bin；perf 1h 门禁 PASS → bump → tag v0.1.46 → 合入 main。红灯即停。

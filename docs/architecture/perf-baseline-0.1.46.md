# 0.1.46 性能基线报告（Q11，perf-baseline.py 实测）

- **产品版本**：0.1.45｜**运行日期**：2026-12-18｜**工具**：`scripts/perf-baseline.py`（仅 Python 标准库；原始数据全量：`perf-baseline-0.1.46.raw.json`）

## ① 包体大小

- index.html = **1,547,664 B**（0.1.40 基线 1,495,516，Δ+52,148）
- 单文件 HTML 形态不变；增长=Q05–Q10 各版功能面追加（引导卡/诊断/备份恢复/六区矩阵等）。离线安装能力不受影响（单文件自包含）。

## ② 首屏 API 请求数

- 控制台首挂载查询集实测 **9/9 ok**（0.1.40 基线 9——装载面零增长）
- 口径注记：口径=控制台首挂载查询集模拟实测（Shell+首区 GET 面）；非浏览器 network 计数

  - `/api/status` → 200（454B，0.76ms）
  - `/admin/pools` → 200（166B，0.86ms）
  - `/admin/pools/catalog` → 200（44B，0.82ms）
  - `/admin/pools/status` → 200（13B，0.73ms）
  - `/admin/cloud/providers` → 200（80B，0.62ms）
  - `/admin/oauth/accounts` → 200（16B，0.68ms）
  - `/admin/quota` → 200（95B，0.7ms）
  - `/admin/profiles` → 200（101B，0.68ms）
  - `/admin/config/version` → 200（275B，0.84ms）

## ③ 60s 轮询开销（/admin/config/version）

- 60 次 @1s 间隔：ok=60，**p50=4.431ms**，max=5.341ms，平均响应 275B
- 控制台实际 2s 间隔（B2-1）——本测量 1s 间隔取保守值；轻量端点成本可忽略。

## ⑥ 代理/SSE 转发额外延迟

- 经网关 TTFB p50=9.1ms vs 直连上游 p50=1.35ms → **额外延迟 p50=7.75ms**（30 轮中位；首 token 即出形+心跳滴流）
- 结论：转发面延迟在毫秒级（远低于任何上游 RTT），不构成选路瓶颈。

## ④⑦ 长列表与 SQLite（0/1k/10k）

| 阶段 | 行数 | 库字节 | last100 查询 p50 | /api/requests?limit=100 |
|---|---|---|---|---|
| 0（种子） | 30 | 49,152 | 0.147ms | — |
| 1k | 1,030 | 905,216 | 0.256ms | — |
| 10k | 10,030 | 8,638,464 | 0.078ms | — |
| api_1k | — | — | — | 8.26ms（25,658B，status 200） |
| api_10k | — | — | — | 2.46ms（25,658B，status 200） |

- **A09 结论**：10k 行下 limit=100 查询 2.46ms（SQLite 索引序扫描）——路由长列表无需虚拟化（实测依据落盘，不预先许诺收益）。

## ⑤ T2 1h soak 门禁（发版门禁，预设裁决）

- `--soak-seconds 3600`：**GATE PASS**——RSS 49.27→49.27MB（Δ0.0MB，判据 <32）；FD 5→5（Δ0，判据 <10）；HTTP 5xx=0（判据 =0）；采样 362 点全量落 raw json。

### 8h/24h 异步补跑命令（不阻塞本版发版）

```
python3 scripts/perf-baseline.py --soak-seconds 28800 --port 9541
python3 scripts/perf-baseline.py --soak-seconds 86400 --port 9542
```

## 红线核验

- 路由核心选路/冷却逻辑：零改动（本版唯一网关源码改动=tray_state 读面 deadline 钳制，#6 收口本体）；
- 前端业务功能：零改动；单文件 HTML 与离线安装：形态不变（①实测在案）。

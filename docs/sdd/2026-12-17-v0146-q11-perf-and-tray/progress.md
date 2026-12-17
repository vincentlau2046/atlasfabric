# progress — v0.1.46 Q11 性能基线+托盘 #5/#6 收口（三版串行第二棒）

owner: vince-pc（用户工作单 39cc）
base: f22998b（origin/main = v0.1.45 合入点）
plan: docs/sdd/2026-12-17-v0146-q11-perf-and-tray/plan.md

| # | 任务 | 状态 | 提交/证据 |
|---|---|---|---|
| plan | plan.md 落盘（红线+审视表+设计） | 完成 | 首提交 |
| T3 | 托盘真回环慢对端钉+滴流界洞修复（read1）+read_bearer_key 真函数钉 | 完成 | 3075266（slowpeer 6 passed；存量 tray 42 passed） |
| T1 | perf-baseline.py 七节实测（stdlib-only） | 完成 | 随 T5（自检三轮红灯自修记录见注记） |
| T2 | 1h soak 门禁实跑 | 完成（回执） | GATE PASS（见验证回执） |
| T4 | 台账（#5/#6 关闭行、A09 关闭、schedule）+报告+bump 0.1.46 | 完成 | 本提交 |
| 终验 | 全量门禁 | 见验证回执 | — |

## 验证回执

- perf 七节实测（--soak-seconds 3600 终版运行，原始数据 perf-baseline-0.1.46.raw.json，39,922B）：
  - 包体 index.html = **1547664 B**（基线 1495516，Δ=+52148——Q05-Q10 功能面追加，单文件形态不变）
  - 首屏 API = **9/9 ok**（对照基线 9——首屏装载面零增长）
  - 60s 轮询 = 60/60 ok，**p50=4.431ms**/请求（1s 间隔保守口径）
  - SSE 经网关 vs 直连 TTFB 差 **p50=7.75ms**（30 轮中位）
  - SQLite 0/1k/10k：**api100@10k=2.46ms**（长列表无需虚拟化的实测依据，A09 收口）
  - 1h soak：**GATE PASS**——RSS 49.27→49.27MB（Δ0.0，判据 <32）；FD 5→5（Δ0，判据 <10）；5xx=0；采样点全量 raw json
- 报告：docs/architecture/perf-baseline-0.1.46.md（实测数字+8h/24h 异步命令+红线核验）
- gateway 全量：**1729 passed, 1 skipped**（645.03s，含 slowpeer 新钉与 tray 读面修复回归）。
- console：vitest 44 文件 **387 passed** + tsc 0 + build 绿 + **lint 0 error**（0.1.45 门禁补遗纳入）；
  e2e **128 passed**（16×8）。

## 红灯记录（全部红灯即停→修复→复绿）

1. 慢体首版缺 chunk 分帧（畸形流误报）→ 修分帧后真滴流形验证；
2. 滴流形实证越过 2×timeout 上界（1.6s@0.5s 超时，真实缺陷非测试问题）→
   read1 修复（tray_state 读面，语义不变），42 存量测试兼容；
3. perf 脚本三轮自检红灯（裸 socket 缺 body/桩 shutdown 后 backlog 悬挂/
   非流式桩形 8s 滴流×重试超窗）→ 各自修复，产品零触碰。

## 8h/24h 异步补跑命令（不阻塞本版发版）

```
python3 scripts/perf-baseline.py --soak-seconds 28800 --port 9541
python3 scripts/perf-baseline.py --soak-seconds 86400 --port 9542
```

## 注记

- 边界红线遵守：路由核心/冷却零改动（唯一网关源码改动=tray_state 读面
  deadline 钳制修复，属 #6 收口本体）；前端零业务改动；单文件 HTML 形态
  不变（包体实测入报告）。
- read_bearer_key 复核结论：S4b-1 保留体语义不变，状态读面不调用；
  真函数三态钉替代既往 mock 形（#5 收口）。

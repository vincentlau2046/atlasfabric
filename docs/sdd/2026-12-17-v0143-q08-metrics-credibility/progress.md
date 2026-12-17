# progress — v0.1.43 Q08 指标可信度与观测增强（PR #171）

owner: vince-pc / Atlasfabric-F4（线 B，工作单 39cc）
base: 620ed06（origin/main = v0.1.42 发布点）
plan: docs/sdd/2026-12-17-v0143-q08-metrics-credibility/plan.md

| # | 任务 | 状态 | 提交/证据 |
|---|---|---|---|
| T0 | v0.1.42-1 holder_alive 跨端修复（/proc→pid_alive 复用+接线钉） | 完成 | 6698e79（test_diagnostics 5 passed） |
| T1a | totals 真实全局分位（黄金数学样本：90×100+10×1000→p50=100 绝非加权 190；F05-a 收口） | 完成 | 6698e79（test_metrics_api 56 passed） |
| T1b | GET /api/metrics/daily（本地自然日桶+空日补 0+days 钳制五态；#1 收口） | 完成 | 783c87c（59 passed） |
| T2 | StatusWorkbench 四态+TTFT 直消费（删加权）+双趋势分离；UsageWorkbench 四态+direction/物理模型列+余额依据标注 | 完成 | 839807b（console 363 例+tsc 0+build） |
| T3 | 《指标字典》五端点单源+limitations #1 收口+台账（0.1.42 已发/0.1.42-1 挂账/0.1.43 本块/quality Q08）+bump 0.1.43 | 完成 | 58fb1b8+4808da4 |
| 终验 | gateway 全量+console 全量+e2e 8-project | 完成 | gateway **1704 passed, 1 skipped**（0.1.43 终版）；e2e **48 passed** |

## 验证回执

- gateway：定向 test_diagnostics 5/test_metrics_api 59（含黄金样本）passed；
  全量 **1704 passed, 1 skipped**（0.1.43 终版，626.68s）。
- console：vitest 363 例全绿+tsc 0 错+vite build 纯单文件；e2e **48 passed**（8-project，worktree 网关+0.1.43 构建件）。
- 旧钉更新：AggregateMetricsTest 空窗形状（Q08 增键）/StatusWorkbench「需钥匙」
  语义归位（TTFT totals 无门；by_model 段保持）。

## 跨域声明回执

- window_stats（/metrics 抓取 SQL 快路径）形状不动（字典单列防误读）。
- 凭据门语义/no-store/by_pool-by_model 独立红线保留；direction 已在受限
  白名单（0.1.42 收录，非身份字段）。
- v0.1.42-1 修法=Mac 建议采纳（engines.py pid_alive 跨端+钉）；darwin 钉
  以 mock pid_alive 接线钉形式落地（本端无 darwin 环境，darwin 实跑随 Mac
  抽查/会签）。

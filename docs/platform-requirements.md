# 平台侧需求台账（Ubuntu x86+NVIDIA / vince-pc）

> 状态口径：`proposed` 待受理 · `accepted` 已受理 · `landed` 已落地 · `dropped` 已撤销
> 事实源：[InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)（定稿 v1.1，2026-12-02）

## 流程约定

- 本台账 = AtlasFabric 线对平台侧（InferFabric / vince-pc 环境）需求的**唯一登记处**
  （2026-12-03 用户指示：需求落本仓，不在 InferFabric 仓开需求 issue）；
- **识别即登记，不等阻塞**；具体落地以 InferFabric 侧实现 PR 为准，落地后回填链接与状态；
- 台账变更一律经 PR。

## 清单

| # | 需求 | 依据（plan §） | 状态 | 落地物 |
|---|---|---|---|---|
| R1 | dashboard 伺服路由开关：`get_html()`/`_serve_dashboard` 支持 dist 优先 + fragments 回退（P0 验收前置） | §5.1.3 | proposed | — |
| R2 | 9180 隔离实例配合：`EDGE_PROXY_PORT=9180` 独立实例伺服候选 dist，金丝雀语义先行；**不为空 dist 单独重启生产** | §5 P0 验收、§2 端口表 | proposed | — |
| R3 | 端口落位确认：生产 9200 / dev 9173 / preview 9174 / 隔离 9180–9189 在 vince-pc 排查占用（避开 7890 系统代理 · 8007 NInfer · 24678 HMR · 3000/5173/4173/8080 常见默认） | §2 D9/D12 | proposed | — |
| R4 | Node 版本钉：vince-pc v24.22.1 vs `engines >=22` + `.nvmrc 22` 双钉，本地 dev/单测环境就绪 | §6 风险表 | proposed | — |
| R5 | Vitest 双端证据口径：vince-pc 侧单测输出留档进 PR（Playwright 门禁按 plan 定 Mac 端跑） | §6 矩阵 | proposed | — |

## 备注

- CI 的 ubuntu runner（Node 门禁）按 plan §6 落本仓 Actions，不扩 InferFabric workflow——不另立需求项；
- 后续识别到的 vince-pc / InferFabric 侧依赖**随识别随追加**，保持"及时提、不积压"。

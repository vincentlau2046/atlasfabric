# Progress Ledger — AtlasInfer 分模型全长上下文典配、规范与 CLI 导入

- **Proposal Type**: docs-only SDD + 规范 + CLI/API 契约 + 预置目录原件（零 `packages/**` / `scripts/**` / 版本位变更）
- **Base SHA**: `90a66f72d61fb3d1a7621241c61d4581731a0e67` (`v0.1.78`)
- **Workload Scope**: 长上下文 Coding Agent（`256K / 512K / 1M`），零短序列，分模型独立场景

| 日期 | 阶段 | 状态 | 说明 |
|---|---|---|---|
| 2027-01-02 | 初版 SDD + 典配提案（PR #270） | Superseded | 初版含 `32K/64K` 历史档位，经用户裁决不符合长上下文 Coding Agent 定位 |
| 2027-01-02 | 修订版：全长上下文分模型独立场景（8 档全经 5090 D 实测 0 Swap） | Merged (PR #270 / `0857362`) | 清除全部 `32K/64K` 短序列；Muse（`256K×16 / 512K×6 / 512K×8 / 1M×2`）与 Qwen4（`256K×12 / 512K×4 / 512K×6 / 1M×2`）各自独立场景表，全部在 RTX 5090 D 32 GB / 61 GiB RAM 实机冷启与推理验证通过 |
| 2027-01-02 | `0.1.79` 全栈实现（网关典配/规划/API/一键切换启动 + CLI `preset` + 控制台 `#/local` 场景化切换导入） | Implementing (PR #271) | 网关 `engine_presets.py` + `atlasinfer_presets.json` + 5 条 `/admin/engines/presets*` 原生契约端点 + `atlasfabric preset` CLI + 控制台 `LocalPresetPanels` + 全量单测与 8 矩阵 Playwright E2E 全绿 |

# Progress Ledger — AtlasInfer 分模型典配、规范与 CLI 导入

- **Proposal Type**: docs-only SDD + 规范 + CLI/API 契约 + 预置目录原件（零 `packages/**` / `scripts/**` / 版本位变更）
- **Base SHA**: `90a66f72d61fb3d1a7621241c61d4581731a0e67` (`v0.1.78`)
- **Upstream Source**: `vincentlau2046/AtlasInfer@5f2e8df26` (`v0.2.27`, `configs/atlasinfer/presets/catalog.json` + `docs/atlasinfer-model-presets-spec.md`)

| 日期 | 阶段 | 状态 | 说明 |
|---|---|---|---|
| 2027-01-02 | SDD 需求、配置规范、CLI/API 契约与双模型预置目录提案 | Ready for Review | 覆盖 Muse Glimmer 1.5（4 档）与 Qwen4-35B-A3B（4 档）架构隔离典配、端侧三层内存配比公式（`1:2.5:10`）、`0600` Layer-2 安全契约与 `atlasfabric preset` CLI/API 契约；待 `altasfabric-review`（整体层）与 `fabric-main`（跨端交接面）评审后由实现线认领落地 |

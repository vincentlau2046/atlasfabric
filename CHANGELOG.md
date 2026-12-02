# Changelog

所有对外可见变更记录于此。格式参照 Keep a Changelog；版本遵循
`@atlaswork/*` **0.1.x 只升 patch 位**（次/主位冻结；确需大改走 D11 出口——
届时单次破例升 minor 须用户明示裁决）。`BREAKING` 变更顶格标记。

## [0.1.0] - 2026-12-02

### Added

- P0 脚手架：npm workspaces（`packages/atlasfabric` 可复用包 + `packages/console` 控制台 app）；
- Vite + React 19 + TypeScript + ESLint(flat) + Vitest；
- dev 9173（strictPort）/ preview 9174（D9 端口裁决）；
- 单文件构建（vite-plugin-singlefile）——对齐 InferFabric 网关单 HTML 伺服与 token 注入契约；
- `packages/console` 独立 0.1.x 版本行：tag `console-vX.Y.Z` 为 dist-sync 触发源；
- `scripts/dist-sync.sh`：dist → InferFabric `dist-sync/auto` 固定分支幂等 PR（本地 gh 凭证，§5.2）；
- GitHub Actions CI：npm ci + lint + test + build（actions SHA pin）；
- footer 常显 dist 版本（`__APP_VERSION__` 构建注入，§5.2 版本可见）。

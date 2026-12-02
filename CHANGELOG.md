# Changelog

所有对外可见变更记录于此。格式参照 Keep a Changelog；版本遵循
`@atlaswork/*` **0.1.x 只升 patch 位**（次/主位冻结；确需大改走 D11 出口——
届时单次破例升 minor 须用户明示裁决）。`BREAKING` 变更顶格标记。

## [0.1.4] - 2026-12-02

### Added（P2 槽位2：connect 页岛迁移，plan §5 smallest-first 第二槽）

- connect feature（`src/features/connect/`）：ConnectPanel——本机客户端接入
  （Claude Code / Codex 配置托管）：只读状态行（managed/unmanaged/
  missing_file/missing_directory/conflict × target 四态文案）+ 托管/回退
  显式确认弹窗（expected_revision CAS；key 下拉取 security 元数据首个默认，
  一次性明文 password 输入——请求发出即清空、关弹窗/切页即清空、绝不回显）+
  409 专用提示重读重确认（绝不自动重试）+ 401 专用提示不被通用错误覆盖 +
  写入后提示需重启客户端 + 手动接入示例（origin 派生 Base URL + 剪贴板
  复制含 selection 回退链）；
- `/admin/connect/*` 类型化客户端（status/apply/rollback；confirmed:true +
  snake_case 契约体，契约源 = InferFabric openapi）；
- 岛入口 `src/islands/connect.tsx`：挂载点 `af-island-connect` + legacy 双
  触发器接管（forceRefresh 槽 + tab_active：进页重取、切离经 activeSeq
  事件序号清一次性输入——同值切离事件也不漏）；
- 岛构建清单扩至三岛（security + anomaly + connect）。

## [0.1.3] - 2026-12-02

### Added（P2 槽位1：anomaly 页岛迁移，plan §5 smallest-first）

- anomaly feature（`src/features/anomaly/`）：AnomalyPanel——服务端
  category/severity 过滤（query 参数重取，legacy `/api/anomalies` 同款）+
  汇总 tile（服务端过滤结果的严重度分布，点击切换过滤）+ 客户端全文搜索
  （200ms debounce，匹配 message/model/category，不触发重取）+ 防御性 ts
  降序 + 严重度双编码（SVG 图标 + 文字，零 emoji）+ critical 行低透明度
  tint + 双空态分立（被滤空 ≠ 真的没有）；
- `/api/anomalies` 类型化客户端（since=0&limit=100 默认载荷，可选过滤参数）；
- 岛入口 `src/islands/anomaly.tsx`（挂载点 `#af-island-anomaly`）+ legacy
  头部刷新按钮桥接 `window.doAnomRefresh`（invalidateQueries）；
- 岛构建清单扩至两岛（`build-islands.mjs` ISLANDS = security + anomaly），
  逐岛独立 bundle 契约不变（dist/islands/{security,anomaly}.{js,css}）。

## [0.1.2] - 2026-12-02

### Added（P1b：security 页全链路——接缝首例，plan §5.1）

- security feature（K2 `src/features/security/`）：三态分立徽章（active/policy/
  enforced，off 恒标注「迁移宽限，非无需鉴权」）/ 密钥清单 + 吊销（最后一把
  confirm 警告）/ 创建密钥 + 一次性明文回显（关闭即从 DOM 清除，不入存储）/
  401 统一提示；变更后一律重读 status（不凭变更响应推断实际鉴权）；
- `/admin/security/*` 类型化客户端（apiFetch + openapi 生成 schema 类型）；
- 岛入口 `src/islands/security.tsx`（挂载点 `#af-island-security`，岛内自持
  QueryClient）+ 岛构建 `vite.islands.config.ts`（ES 自包含 bundle →
  `dist/islands/security.js(+css)`，emptyOutDir=false 与整页构建并存）；
- console 依赖 `@atlaswork/atlasfabric` workspace 接线（shared Badge/Button/Card
  首个真实消费方）。

## [0.1.1] - 2026-12-02

### Added（P1a：F1–F5 共享层骨架，plan §4）

- F1 token 单一源：`src/styles/tokens.css`（自 InferFabric fragments/style.css 逐字拷贝 +
  溯源头，D4 迁移期「新增 token 只进包内单一源」规则）+ 双向 parity 测试
  （`:root`/`[data-theme="light"]` token 集合与旧 style.css 严格相等）；
- F2 基础组件：Button（af-btn primary/ghost/danger）/ Badge（ok/warn/crit/info/neutral 语义色调）/
  Card（head/title/actions/body 结构区）+ BEM-lite components.css（全部 token 驱动，K5）+ 组件测试；
- F3 类型化客户端（console）：`apiFetch`（ApiError 封套 + ETag 透出）+ `SnapshotClient`
  （If-None-Match 条件请求 / 304 保持现显示 / 乱序守卫不回写——legacy store.js:48/:130 语义等价）+
  `useSnapshot()`（TanStack Query，3s 轮询 = legacy 间隔，keepPreviousData）；
- F5 EChart 封装：实例生命周期归封装所有（K3）——init/dispose/resize/setOption(notMerge)，
  svg renderer，主题切换重建；
- 契约代码生成接线：console `gen:api`（openapi-typescript，源 = InferFabric
  `api-spec/openapi.yaml`，产物 `src/api/schema.ts` 入库，CI 不重生成）。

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

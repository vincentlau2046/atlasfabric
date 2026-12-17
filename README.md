# AtlasFabric

**AtlasFabric — AI inference fabric frontend product line**（Atlas 家族前端产品：AI 推理底座的控制台与组件库）。

Atlas 家族：[AtlasCode](https://www.npmjs.com/package/@atlaswork/atlascode)（Coding Agent）· AtlasWeb（统一 Web 平台）· **AtlasFabric**（AI 推理底座前端）· AtlasOffice（规划中）。

AtlasFabric 承接 [InferFabric](https://github.com/vincentlau2046/InferFabric)（本地 AI 工作站推理平台 + 有状态网关，NVIDIA Blackwell GPU）的控制台前端与可复用 UI 件：

- **console** — AtlasFabric 控制台（六区：网关总览 / 路由池组 / 本地推理 / 云端接入 / 用量观测 / 系统设置；npm 产品形态：网关+控制台一次安装启动），构建产物由网关静态伺服；
- **@atlaswork/atlasfabric** — 设计 token、基础组件、数据层 hooks（发布到 npmjs，`0.1.x` patch-only）。

## 状态

🚧 **bootstrap 阶段**：产品规划见 [InferFabric/steering/atlasfabric-plan.md](https://github.com/vincentlau2046/InferFabric/blob/main/steering/atlasfabric-plan.md)；P0 脚手架进行中。

## 工程约定（摘要）

- npm workspaces monorepo；Vite + React + TypeScript（P0 落地，随 D1 裁决生效）；
- 版本：`@atlaswork/*` 固定 `0.1.x` 只升 patch 位；
- 发布：PR 内 bump + CHANGELOG → 合入 → 打 tag → CI build + test + publish；
- 测试：Vitest 单测 + Playwright 门禁（多视口 × 双主题）；
- 一切经 PR；token 红线：凭证只走本地 600 文件 / CI secrets，永不入库。

## License

[Apache License 2.0](LICENSE)

# @atlaswork/atlasfabric 更新日志

格式参照 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)；版本号遵循 semver，`0.1.x` 期间只升 patch 位。

## [0.1.3] — 2026-12-05（正式发布）

### 新增（③-2 引擎生命周期块）
- 引擎配置域 `/admin/engines`：CAS 修订写入、形态校验（argv/env/端口/ready_timeout 类型化）、引擎间与引擎↔上游模型冲突 fail-closed（`model_conflict` 400）、引擎端口冲突、损坏配置拒启动；引擎 id 保留字 `idle` 拒绝（switch 逃生）。
- 引擎生命周期管理：三类归属判定（owned/foreign/stopped，账本 PID + 端口归属双证）；`start/stop/sleep/wake/adopt` 动作；`switch` 独占换血（先停后起 + 失败回滚旧引擎 + 已运行目标 `already_active` + `idle` 逃生）；`_LifecycleMutex` 非阻塞互斥——切换进行中并发操作显式 `409 concurrent_switch`，`idle` 逃生保留。
- Switch Guard：切换期间非目标模型推理请求 `503 switching` + `Retry-After: 30`。
- 数据面引擎路由：owned 引擎直连转发；stopped/foreign/sleeping 分别 `503 engine_unavailable/engine_foreign/engine_sleeping`，外部持有引擎零信号（只读，不探测、不写入）。
- GPU 视图 `/api/gpu`：模式由 AF 自有引擎派生（idle/exclusive/shared）+ 独立 `nvidia-smi` 读数 + 外部占用提示；不采信外部进程归属。
- 降级运维 `/admin/ops/reconcile|reset`：仅 AF 自有范围（reconcile 对账确认、reset 停自有引擎）；显式不含 CUDA 清理与外部进程处置。
- 控制台：状态页新增引擎生命周期块（归属/健康/动作按钮 + sleeping/切换提示）、GPU 块（模式/显存/槽位）、运维块（reconcile/reset，含降级边界说明）；模型目录并入引擎来源（来源列：引擎/上游）。
- 引擎失败仅置错误标记（连续 5 次健康失败），无自动重启 watchdog；adopt 为显式人工交接端点。

### 质量
- fresh-context 终审 FIX-FIRST → 4 项 Important（读路径副作用、switch 外部/已运行目标、切换互斥）全部 TDD 修复（RED→GREEN），gateway 套件 82/82、PRODUCT-E2E 14/14、NVIDIA 真机签收（RTX 5090 D，ollama llama3.2 实机链）。

## [0.1.2] — 2026-12-04（正式发布）

0.1.2-rc.1 候选经 Mac e2e 14/14、NVIDIA 真机签收（vince-pc 11 步 PASS）、fresh-context 评审 SHIP 后，按同内容转正（仅版本戳与新增 repository 字段差异，字段为 npm provenance 所需）。本次发布经一次性 GitHub Actions run（`.github/workflows/publish.yml`）对已验收 tgz 原件执行 `npm publish --provenance`，SHA256 链不断（§6⑥ 纪律）。

## [0.1.2-rc.1] — 2026-12-04

### 新增（③-1 控制台首批）
- 新栈导航壳：六区侧边栏（状态/模型/请求/用量/路由/配置，对齐 .47 dashboard 能力对照）+ hash 深链路由 + 次级区显式「建设中」徽标。
- 首批 4 页：状态（块级建设中语义）、模型目录、请求日志、路由 CAS 管理闭环（409 显式冲突呈现）。
- 配置页：连接信息 + 访问密钥 CAS 管理（掩码渲染）+ 请求试验台；用量整页建设中（阶段③-3）。
- 网关零改动；未迁能力不以旧网关或 mock 冒充。

## [0.1.1-rc.2] — 2026-12-04（候选，未发布）

### 修复（0.1.1 发布缺陷回溯，正式修复随 0.1.2）
- 网关 `GET /` 伺服单文件控制台——0.1.1 的 `start` 打印 console_url 但路由缺失，控制台 404；e2e 步骤 3 已补 `GET /` 断言防复发。
- vendored 网关 `__version__` 改为构建时从 package.json 派生并纳入审计——0.1.1 运行时显示陈旧版本串 `0.1.1rc1`。

## [0.1.1] — 2026-12-04（正式首发）

rc.1 候选经双平台（macOS arm64 / Ubuntu x64）同一制品 e2e 验收与终审修复后，按同内容转正发布。

### 新增（第一条端到端纵切，行为基线 = InferFabric v7.12.47）
- `atlasfabric start/status/stop/doctor`——零依赖 Node 启动器：平台运行时选择、单实例锁、健康轮询、端口占用明确报错（不改号）。
- 随包网关（stdlib-only Python 3.11）：管理 API（上游/密钥 CAS 修订）、双协议推理代理（`/v1/chat/completions`、`/v1/messages`，SSE 流式透传）、请求日志（SQLite，无请求体/无密钥）、单文件控制台同源伺服。
- 产品控制台页：状态卡、上游管理（CAS 编辑 + 冲突提示）、请求试验台。
- 数据根 `~/.atlasfabric/`（`ATLASFABRIC_HOME` 可覆盖）；显式忽略旧 InferFabric 环境变量；安装不启动服务、不导入配置。
- 双平台运行时（darwin-arm64 / linux-x64）装配与单一 tarball 打包（`scripts/build-product.mjs`，白名单审计）。
- Mac/Ubuntu 同一制品 e2e 验收 harness（隔离 HOME/prefix/端口）。

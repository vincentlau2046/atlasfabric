# 块 11 O5：Console 工作台重塑与双硬件平台感知补全设计

**状态：定稿（2026-12-11，基于 Mac 端交互式视觉样机经用户逐项确认）**  
**基线**：AF `origin/main` `597efe3`（`v0.1.20`，已合入 O1/O2/O3）；承接在途 **PR #101（块 10 O4）** 收口后由 `vince-pc` 认领 `feat/console-workbench-ux` 单线实施。  
**上位裁决**：[gateway-pool-ux-optimization.md](./gateway-pool-ux-optimization.md)（D1–D7）

> 注：遵守公开仓脱敏红线，文中所有模型名、厂商名、额度数值均为合成占位示例。

---

## 1. 设计目标与信息架构（6 个等长四字任务工作台）

针对当前控制台「12 张后端配置表堆砌、浅色硬编码与暗色令牌割裂、O1–O4 新能力未呈现、多硬件与能力包在 UI 与向导层无平台感知」的问题，按用户高频工作流收敛为 **6 个整齐四字短标题工作台**（旧 Hash 路由自动重定向兼容；供旧 IF 宿主使用的 `src/islands/*` 暂留不删）：

| 顺序 | 导航名称（4 字） | 路由 | 合并与承接范围 | 核心用户任务 |
|---|---|---|---|---|
| 1 | **网关总览** | `#/status` | 原状态页 + 连接片段 | 自动感知宿主硬件态势条、一键接入 Coding Agent（含 `/pool/<name>/v1`）、近 1h 流量、**近 7 天调用趋势与今日活跃模型分布** |
| 2 | **模型池控** | `#/pools` | 原模型池页 | 高密度 Switchboard 切换台：行内下拉 **1 次点击直切 `#1` 主力模型**、降级回退高亮、批量切本地/云端、右侧编排抽屉（策略/`↑↓`调序/增删/Dry-Run）与 `+ 新建模型池` |
| 3 | **本地推理** | `#/local` | 原模型引擎部分 + 能力包 + 向导 | **专职管理本机硬件推理**：自动适配 Apple Silicon 统一内存 vs NVIDIA VRAM、左列表右参数配置（`port`/`ctx`/`batch_size`/`gpu_role`/`idle_timeout_s`/`anthropic_native` + 高级 `argv` 折叠）、平台过滤能力包目录 |
| 4 | **云端接入** | `#/cloud` | 原云端页 + 路由上游（profiles/bindings） | **左右分框 Master-Detail**：左选厂商/远程节点/Codex OAuth 账号池（支持 `+ 添加接入源` 预设快添抽屉），右编辑 Base URL / API Key / OAuth 绑定，并勾选可路由模型（同步 `/v1/models` 与模型池候选） |
| 5 | **用量观测** | `#/usage` | 原用量 + 请求 + 异常 + O4 余量 | 顶部 **`近 24H` \| `今日(天窗)` \| `本月(月窗)`** 三窗联动；置顶云端余量与 OAuth 窗口卡片；**拆分为两张独立统计表**——① **模型池聚合性能（用户视角）** vs ② **物理模型用量（模型本身）**；下方为异常事件与可展开 `pool_summary` 回退轨迹的请求日志 |
| 6 | **系统设置** | `#/settings` | 原配置页 + 安全页 | 合并重复的密钥管理（`all\|off` + `sk-af-*` 一键填入试验台）、三协议免摩擦试验台、默认折叠的高级诊断（`.integrity.json`、IF 导入、`reconcile/reset`） |

**旧路由兼容重定向**：`#/models`、`#/packs`、`#/wizard` → `#/local`；`#/routing` → `#/cloud`；`#/requests`、`#/anomaly` → `#/usage`；`#/security` → `#/settings`。

---

## 2. 视觉系统与交互规范（`packages/atlasfabric` + `packages/console`）

1. **主题令牌贯通**：
   - `packages/console/src/main.tsx` 全局引入 `@atlaswork/ui-kit` 的 `tokens.css`（暖炭黑 `#16130e` 默认 / 暖瓷白 `#f5f3ee` 亮色），绑定 `body` 背景/前景/字体令牌与自定义滚动条、选区色、`focus-visible` 铜琥珀聚焦环（`--accent`）。
   - 彻底清除 `shell.css` 中的硬编码浅色色值（`#e5e7eb` / `#eef2ff` / `#f9fafb`），主内容区宽度由 `860px` 放开至 `var(--main-max)`（`1280px`）。
   - 侧栏底部提供 **暖炭黑 / 暖瓷白** 主题切换按钮（持久化到 `localStorage`，写 `document.documentElement.dataset.theme`）。
2. **标准基础控件**：在 `@atlaswork/ui-kit` 补齐 `.af-input`、`.af-select`、`.af-switch`、`.af-drawer`（支持 `Esc` 关闭）与统一表格/进度条样式，全面采用 `tabular-nums` 对齐所有延迟、Token 与显存/内存读数。
3. **不新增全局硬件切换**：宿主硬件由网关 `/api/gpu`（`device.py`）自动识别，绝不在全局侧栏放无关的平台切换按钮。

---

## 3. 各工作台详细契约与 O5 必补后端小缺口

### 3.1 网关总览（`#/status`）
- **平台自适应硬件遥测条**：消费 `/api/gpu`（含 O3 新增的 `host_profile`）：
  - `darwin-arm64`（`AppleSiliconAdapter`）：渲染芯片铭牌（`chip`）、统一内存分段占用条（推理/系统活跃/系统安全预留 `DARWIN_MEM_RESERVE_BYTES`）、可用推理预算（`inference_budget_bytes`），跳转 `本地推理`；
  - `linux-x64`（`NvidiaCudaAdapter`）：渲染 GPU 型号、VRAM 已用/总量条、利用率、独占/共享模式、`external_hint` 外部占卡告警及一键释放 AF 显存。
- **一键接入 Coding Agent**：支持 `Claude Code` / `Codex CLI` / `OpenAI SDK` 切换与绑定目标池选择，勾选支持 `/pool/<name>/v1` 独立路径前缀（只读生成并真实复制剪贴板，不改宿主外部配置文件）。
- **流量与模型趋势**：展示近 1h 请求/成功率/TTFT/Token 缓存命中率，以及 **近 7 天调用柱状趋势** 与 **今日活跃模型分布**（消费 `/api/metrics` 与 `token_stats`）。

### 3.2 模型池控（`#/pools`）
- **高密度 Switchboard 表**：支持按池名/模型搜索、`全部 / 降级中` 筛选、批量切本地/切云端、行内启停开关。
- **行内一键切主力**：每行提供主力模型 `<select>`（候选集 = 池内已有候选 ∪ 全量可用目录），选定即把目标置为 `#1` 走 CAS `PUT /admin/pools` 原子提交；若当前实际接流因首选未就绪而落到备用，行内以琥珀色提示具体原因（如 `首选未启动 → 当前由 #2 接流`）。
- **右侧滑出编排抽屉**：展示统一 `/v1` 与 `/pool/<name>/v1` 两种接入复制、策略预设（`本地优先·云端兜底` 自动置 `allow_cross_location: true`）、候选链 `↑`/`↓`/移除/添加、三协议 `dry-run` 模拟。

### 3.3 本地推理（`#/local`）+ 后端平台感知补漏
- **前端 Master-Detail（左列表 + 右参数配置）**：
  - 左侧列示本机引擎实例（名称、模型、端口、`ctx`、健康徽标；若已改配置未重启则标 **`需重启`**）。
  - 右侧顶部为 `启动 / 停止 / 休眠释放 / 重启生效` 生命周期操作；下方为结构化常用参数表单：**监听端口 (`port`)**、**上下文长度 (`ctx` / `max_model_len`)**、**批处理大小 (`batch_size`)**、**资源角色 (`gpu_role`: `exclusive` / `shared`)**、**空闲自动释放 (`idle_timeout_s`)**、**只读模型库路径**、**`anthropic_native` 开关**，底部折叠高级 `launch.argv` / Docker 环境变量。
  - 保存配置沿用「声明 ≠ 运行值」契约：只写 `engines.json` 不强行打断在途流，对 `owned` 实例标 `需重启` 引导显式重启生效。
- **O5 必补后端平台感知缺口（实测 `origin/main` `597efe3` 确认存在）**：
  1. **`packs_catalog.json` 双平台能力包补全**：当前 `darwin` 仅有一条 `docker` 占位 `llm.darwin-stub`。需为 `darwin` 补充原生进程形态条目（如 `MLX` / `llama.cpp Metal` 合成占位条目，标注 `platforms: ["darwin"]` 与内存预算），与 `linux` 的 CUDA Docker 条目（`llm.ninfer` / `vLLM`）清晰区隔；前端默认仅展示本机兼容条目，提供「显示非当前平台条目」复选框。
  2. **`deploy_wizard.py` 平台感知**：当前 `deploy_options()` 仅探测 `nvidia-smi -L` 并恒列 `llama_cpp/vllm/sglang/docker`。需接入 `device.py` 宿主画像：识别 `darwin-arm64` 返回 Apple Silicon 统一内存可用状态，并对引擎选项按当前 OS 标注/过滤适配性（如 Mac 端突出 `llama_cpp` / `mlx` 原生，屏蔽仅 Linux CUDA 的容器框架推荐）。
  3. **结构化推理参数同步**：`engines.json` spec 容许并透传可选 `params: {ctx_size, batch_size}`（或启动器模板占位符 `{ctx}` / `{batch_size}`），保证表单修改可真实落盘并传导到下次启动。

### 3.4 云端接入（`#/cloud`）
- **左右分框 Master-Detail**：
  - 左侧列表：展示全部远程源（含原 `cloud.json` 厂商、O4 `Codex OAuth` 账号池、以及兼容保留的 `profiles/bindings` 上游），支持右上角 **`+ 添加接入源`** 打开内置预设快添抽屉。
  - 右侧编辑区：顶部提供 `启用/停用` 开关、`探测连通性`、`保存接入配置`；中间按 `api_key`（OpenAI Base / Anthropic Base / 只写 API Key）或 `oauth`（已绑 Codex 账号池配额摘要 + `+ 绑定新账号`）切换凭据表单；下方为**可路由模型勾选网格**（支持拉取远端模型、手动输入添加、短别名展示），勾选即同步开放给 `/v1/models` 发现与模型池候选。

### 3.5 用量观测（`#/usage`）+ 后端分窗/池聚合补漏
- **三窗联动切换**：顶部提供 **`近 24H` \| `今日(天窗)` \| `本月(月窗)`** 分段控件（对应 `GET /api/metrics?window=24h|day|month`，并兼容保留原有 `1h|7d|all`）。
- **云端余量卡片矩阵**：置顶展示 O4 采集的厂商余额（API 探针）、OAuth 5h/周窗口余量、响应头实时配额告警及一键刷新。
- **两张独立统计表（严禁混为一谈）**：
  1. **模型池聚合性能与可用性（用户视角，`by_pool`）**：基于 `requests.db` 的 `pool_summary` 列在 `/api/metrics` 新增 `by_pool` 聚合——统计每个 `fabric-*` 池的 `总请求 / 端到端成功率`、`主力直达率 vs 自动兜底次数`、`聚合耗时 p50/p95`、`聚合 TTFT p50`、`聚合 Tokens 入/出`。
  2. **物理模型用量与性能（模型本身，`by_model`）**：统计每个实际物理落点（`<source>/<model>`）的 `调用次数 / 错误数`、`Tokens 入/缓存/出`、`单模型耗时 p50/p95`、`TTFT p50`。
- **异常与请求轨迹**：展示最近异常事件（`/api/anomalies`）及可点击展开 `pool_summary` 逐跳执行轨迹的最近请求表。

### 3.6 系统设置（`#/settings`）
- 统一鉴权策略（`all | off`）与 `sk-af-*` 密钥签发/吊销（支持一键填入下方试验台内存会话）；三协议（Chat / Messages / Responses）免摩擦试验台；默认折叠的 `.integrity.json` 六域状态、InferFabric 配置导入与 `reconcile/reset` 运维区。

---

## 4. 验收门禁（O5 完成判据）

1. **后端增量**：`/api/metrics` `window=day|month` 与 `by_pool` 聚合单测全绿；`packs_catalog.json` / `deploy_wizard.py` 双平台感知单测覆盖 `darwin-arm64` 与 `linux-x64`。
2. **前端工程**：Console `vitest` 全量绿（含旧路由重定向、Master-Detail 编辑、Switchboard 切主、三窗切换）、`tsc --noEmit` 0 错、`eslint` 0 错、`cssIntegrity` 括号平衡通过。
3. **Mac 端 Playwright 视觉与交互门禁**：**四视口 × 暖炭黑/暖瓷白双主题**全量通过，确认无溢出、对比度达标、Esc 关闭抽屉与剪贴板功能正常。
4. **双端同制品 e2e**：打包单一 tarball 后在 Mac 与 Linux 隔离环境通过完整 `product-e2e.sh` 回归。

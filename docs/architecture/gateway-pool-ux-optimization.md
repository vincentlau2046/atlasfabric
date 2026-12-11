# AtlasFabric 网关强化、对等路由池、双硬件引擎与人性化 UI 演进方案

**状态：定稿 v1（2026-12-09 用户确认推荐路线 D1–D7）**

**取证基线**：AF `origin/main` `e4987a3`（`v0.1.16` 已发布，块 5 `5a` 已合入；同时已核对在途 PR #91 `0.1.17` 冻结夯实范围以避免重复建设）；IF 冻结基线 `8c9f490`（池域参考 `35aeb10`）。

**双机职责分工（按 [dual-machine-collaboration.md](../dual-machine-collaboration.md)）**：
- **实施主体**：`vince-pc`（Linux x86_64 + NVIDIA GPU）——按单活跃实现线逐块认领 `feat/<块名>`、维护分支内 `docs/sdd/<块名>/progress.md` 台账、执行 Linux 全量测试与 NVIDIA 真机窗口签收；
- **支援复核与 Mac 验证端**：`Mac`（macOS arm64 Apple Silicon）——负责本 `docs PR` 落盘、`fabric-reviewer` 方案/代码评审、Playwright 四视口 × 双主题门禁、Darwin 同制品验收及 Apple Silicon（Metal / 统一内存）真机签收。

> 注：遵守公开仓脱敏红线，本文所有模型名、厂商名与额度示例均使用合成占位标识（如 `local-model-a`、`provider-a/model-x`、`fabric-coding`），不夹带真实生产配置、价格或密钥。

---

## 0. 已锁定架构与产品裁决（2026-12-09）

| 裁决 ID | 主题 | 已定方案（克制边界） |
|---|---|---|
| **D1** | **网关依赖边界微调** | 解除运行时 `stdlib-only` 教条，但**严禁引入含 C/Rust 原生编译扩展（`.so`/`.dylib`/`.pyd`）的包**以保护单 tarball 双平台确定性 `ustar` 构建（58MB 级体积与跨端逐字节 SHA256 一致性）：<br>① **运行时**准许随包装配纯 Python（`py3-none-any`）HTTP 客户端 **`httpx`**（及其纯 Python 传递依赖），替代裸 `http.client`，获得上游 Keep-Alive 连接池复用与四段超时（`connect/read/write/pool`）；转发包体保持无损 JSON 字典 + 协议转换层，不套 `Pydantic` 强模型以免剥离扩展字段。<br>② **开发与 CI 测试层**（`pyproject.toml` `dev` 依赖，不打入 npm 产物）引入 **`openai` 与 `anthropic` 官方最新 Python SDK**，用官方 SDK 客户端直打本地网关做端到端真协议兼容门禁。 |
| **D2** | **双凭据接入（`api_key` + 合规公开 `oauth`）** | 模型源凭据层正式拆分为 `api_key`（静态密钥）与 `oauth`（带进程内单飞 `refresh_token` 轮转锁、过期预刷新、落 `secrets/oauth/` `0600`）双模式。<br>**克制红线**：`oauth` 首期**仅接入官方开源公开协议的 OpenAI Codex OAuth**（对齐 OpenCodex：PKCE/Device 登录、多账号池化、原生 5h/周滚动配额窗口读取与按余量选号）；**明确不做**未获官方公开授权的私有客户端订阅接入。 |
| **D3** | **双向协议全桥 + `/v1/responses`** | 吸收 CC-Switch 与 OpenCodex 协议能力，将 `translate.py` 从单向桥升级为**星型双向薄适配**：<br>① 保留并加固既有 `Anthropic /v1/messages → OpenAI Chat`；<br>② 新增 **`OpenAI Chat → Anthropic /v1/messages` 反向桥**（含 `tool_calls` ↔ `tool_use`、`reasoning_effort` ↔ `thinking`、相邻角色合并、SSE chunk 状态机）；<br>③ 新增 **`POST /v1/responses` 无状态入站适配**（原生支持的上游如 Codex OAuth 直通，普通上游双向映射至 Chat/Messages；对带 `previous_response_id` 且非原生支持的上游显式返 `400 unsupported_stateful_response` fail-closed，网关绝不建会话状态库）；<br>④ 新增只读 `atlasfabric connect <claude-code\|codex\|openai>` 与控制台一键复制接入片段，**绝不越界篡改 `~/.atlasfabric` 之外的宿主配置文件**。 |
| **D4** | **本地 == 云端一等公民对等化** | **磁盘存储兼容演进，路由与 UI 层彻底拉平**：<br>① 磁盘保留现有 `engines.json`、`profiles.json/bindings.json`、`cloud.json` 格式不变，100% 保护 `0.1.9–0.1.15` 组合提交、完整性侧车与 `upgrade.py` 整代回滚链；<br>② 网关内部将 `profiles/bindings` 与 `cloud` 收敛进统一模型源视图——本地引擎与所有远程源**同等进入 `/v1/models`、同等进入模型池 `catalog`、同等支持短别名与协议互译**；<br>③ 解除跨源同名物理模型硬写禁（升级原 D6），支持 **`<source>/<model>` 显式寻址**（如 `local/model-a`、`provider-a/model-a`），裸模型名直连按「本地就绪引擎 > 显式默认远程源 > 稳定字典序」确定性解析，多源容灾走模型池。 |
| **D5** | **模型池单端口双入口 + 总控切换台 + 路由加固** | ① **端口与 URL**：**不开设独立端口**（维持 `:9200` 单端口单监听）；保留 `/v1` + `model="fabric-*"` 为主入口，**同端口新增 `/pool/<pool_name>/v1/...` 路径前缀入口**（自动将请求路由至对应池并保留原请求模型名记账，解决写死 `model` 名的客户端接入）；<br>② **路由健壮性**：修复 `404` 隔离指纹过粗连坐整个厂商 30 分钟的缺陷（拆分为端点级冷却 vs `<endpoint_fp>/<physical_model>` 目标级隔离）；补连续断连/`5xx` 阶梯短熔断（`15s→30s→60s`，复用 `claim_probe` 半开单飞恢复）；补池转发 `remaining` 预算下传与 `400 incompatible` 跨模型能力回退；<br>③ **总控台 UI**：面向「多模型池统一配置进所有 Agent、日常高频切换底层主力模型」场景，重塑为**高密度模型池总控台（Switchboard Matrix）**（一屏 15–20 池、单次点击切换 `#1` 主力候选、实时降级落点高亮、新建/克隆池、人话跨本地/云混合策略、右侧抽屉精调回退链）。 |
| **D6** | **云端 Provider 用量与余量专页** | 对标 OpenCodex 与 CC-Switch，建设按 Provider / 账号池维度的**「用量与余量（Quota & Balance）」**专门视图，三层数据合一：<br>① **内置声明式余额 API 探针**：在 `cloud_presets.json` 为支持查账的预设类型内置纯数据 JSON 点号路径提取规则（纯 Python 字典取值，**禁 eval 或执行外部脚本**）与 Codex OAuth 原生 5h/周配额窗口读取；<br>② **响应头实时余量零成本捕获**：转发时自动提取 `anthropic-ratelimit-*` / `x-ratelimit-*` 剩余额度与重置时间；<br>③ **本地 Provider 账本与预算线**：`requests.db` 增补按 Provider 聚合的 Token 消耗/429 计数，支持可选参考预算线并联动模型池预警。 |
| **D7** | **双硬件自适应本地引擎工作台 + 五区 UI 收敛** | ① **双硬件同页自适应**：不拆 Apple Silicon 与 NVIDIA 两套重复菜单；采用**单一「本地引擎」工作台 + 启动自动检测宿主硬件画像（`AppleSiliconAdapter` 芯片型号/统一内存水位/系统安全预留 vs `NvidiaCudaAdapter` 显卡型号/VRAM/利用率/外部占卡检测）+ 按平台动态过滤专属部署目录**（Mac 仅呈 Metal/MLX 原生进程能力包；Linux 呈 CUDA Docker 容器与原生进程）；修复 `0.1.9` 起全新 Mac `engine_domain=false` 误折叠；<br>② **五区人性化 UI**：清扫 `shell.css` 硬编码浅色色值，全面接入 `tokens.css` 暖炭黑/暖瓷白双主题并放开 `1280px` 宽屏；将 **12 个后端表碎片页收敛为 5 个用户任务工作台**（旧 Hash 路由自动跳转兼容，工程字段收进「高级诊断」折叠区；旧 IF 宿主 `*Panel.tsx` 暂留至切流归档后再删）。 |

---

## 1. 迁前审视记录（对照 [migration-baseline.md](./migration-baseline.md) A01–A12 与 [块 5 SDD](../sdd/2026-12-09-block5-local-delivery/progress.md)）

| 清单 ID | `df1dafe` 现状证据 | 本方案处置 | 影响与验收口径 |
|---|---|---|---|
| **A01 产品发布**（baseline:21） | 已闭环（确定性 `ustar` + provenance） | **保留守住**（块 O1 扩展审计） | 引入纯 Python `httpx` vendor 后，`build-product.mjs` 双端复建 SHA256 逐字节一致，新增禁 `.so`/`.dylib`/`.pyd` 断言全绿 |
| **A02/A03 模型池契约与写入**（baseline:22–23） | `0.1.15` 已落地 `/admin/pools*` 与 `fabric-*` 数据面，但 `profiles` 未入池、无 UI 新建池、有 `404` 连坐 Bug | **纳入增强**（块 O1/O5） | 保持 `pools.json` CAS 向后兼容；扩展 `profile` 候选、`/pool/<name>/v1/...` 路径入口与总控切换台 UI |
| **A05 独立控制台**（baseline:25） | 12 路由壳已运行，但 `shell.css` 未接 `tokens.css` 暗色令牌，12 页按后端表割裂 | **纳入重整**（块 O5） | 收敛为 5 个任务工作台（旧 `#/route` 重定向兼容），Playwright 四视口 × 暗/亮双主题全绿 |
| **A06/A08/A12 引擎与能力包**（baseline:26,28,32） | PR #87 已定稿块 5 `5a`（stub 生命周期硬化）与 `5b`（Docker 发射 + 真实 catalog）；但全新 Mac `server.py:327` 仍置 `engine_domain=false`，且无 Apple Silicon 统一内存遥测与 `build_runtime_view` HTTP `healthy` 池联动 | **与块 5 无缝衔接（块 O3）** | 不改动 `5a/5b` 已定边界（`B5-1..8` 原样履行）；在 `5a/5b` 之上增量补齐 `AppleSiliconAdapter`、Mac `engine_domain=true`、双平台 catalog 过滤、池 `healthy` 联动与 `OSError` 回滚补漏 |
| **A07 存量数据与配置分层**（baseline:27） | `0.1.8–0.1.12` 已完成分层 CAS、组合提交与 `upgrade.py` 整代备份 | **保留现状**（D4 磁盘兼容） | 不破坏既有 JSON 域结构；新增 `oauth` 凭据落 `secrets/oauth/<id>.json`（`0600`），`requests.db` 演进走 `PRAGMA user_version` v6 顺序迁移 |
| **A09–A11 测试隔离与性能**（baseline:29–31） | 路由/多池大列表实测与测试隔离收口 | **纳入块 O5 联验** | 20+ 模型池总控台渲染与单次切主交互流畅度实测 + 测试隔离三轮全绿 |

**停止条件核查**：不触冻结的 InferFabric 仓、不越权触碰非 AF 自有进程/容器、不修改 `~/.atlasfabric` 之外的宿主文件、不破坏 `0.1.15` 既有配置与 `upgrade.py` 整代回滚链。真机签收（Linux L1/L2、Mac M1）仍按 [atlasfabric-0.1.x-completion.md](./atlasfabric-0.1.x-completion.md) §1.3 预约当次授权。无阻塞。

---

## 2. 核心模块与契约设计细则

### 2.1 网络底座与路由健壮性加固（`proxy.py` + `pools.py` + `server.py`）

1. **`httpx` 连接池与四段超时（替换 `proxy.py` 裸 `http.client`）**：
   - `GatewayServer` 持有进程级 `httpx.Client`（随 `server_close()` 释放），默认 `Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30.0)`。
   - **四段超时契约**：
     - `connect`: 远程默认 `5.0s`、回环 `2.0s`（死端点秒级切流）；
     - `write`: `30.0s`；
     - `read`：直路由默认 `120.0s`；池路径在**响应提交前**取 `min(remaining, 120.0)`，预算耗尽不发起尝试；池路径在**响应已提交后**沿用 #91 `A-B2` 的独立帧间空闲超时 `max(remaining, 300.0)`，不以尝试预算截断或重放已提交的流；
     - `pool`: `5.0s`。
   - **流式首帧零缓冲保持**：用 `resp.iter_raw()` 不指定固定分块大小，避免小帧等待凑满缓冲；验收钉住小首帧在后续帧到达前已交付、字节透传不变，TTFT 沿用 #91 首内容 delta 口径。
   - **构建与白名单审计**：在 `scripts/build-product.mjs` 装配 SHA256 固定的纯 Python wheel 树（`httpx`, `httpcore`, `h11`, `certifi`, `idna`, `anyio`, `sniffio`）至 vendored gateway `_vendor`，并在白名单门禁追加禁止原生二进制扩展（`.so`/`.dylib`/`.pyd`）断言。

2. **`CooldownStore` 粒度拆分与被动阶梯短熔断（`pools.py`）**：
   - **双指纹模型**：`AttemptCandidate` 同时携带 `endpoint_fingerprint`（`engine:<id>` / `cloud:<provider>` / `profile:<id>`）与 `target_fingerprint`（`<endpoint_fp>/<physical_model>`）。
   - **故障映射**：
     - `404` → 仅隔离 **`target_fingerprint`**（`1800s`），修复单个失效模型 ID 连坐封杀同 Provider 全部正常模型的问题；
     - `401 / 403` → 冷却 **`endpoint_fingerprint`**（`60s`）；
     - **连续瞬态失败短熔断**：同一 `endpoint_fingerprint` 连续 2 次连接失败/超时，或连续 3 次 `502/503/504`，触发阶梯短冷却 `15s → 30s → 60s`（封顶 `60s`），到期后走既有 `claim_probe()` 半开单飞验证恢复，成功即清零计数。
   - **`400 incompatible` 能力回退扩展**：复用 #91 `A-B5` 已落的有界错误体采样及 `incompatible=True` 切候选不冷却机制，不重接路由。O1 任务分解钉死采样上限与明确的能力不匹配码（图像/多模态、`thinking`/`reasoning_effort`、并行工具调用等）；普通 400 不回退。

3. **模型池同端口双入口（`server.py`）**：
   - 维持 `:9200` 单端口：
     - **入口 1（既有）**：`POST /v1/{chat/completions,messages,responses}` + `model="fabric-<pool>"`；
     - **入口 2（新增路径前缀）**：`POST /pool/<pool_name>/v1/{chat/completions,messages,responses}`（及 `GET /pool/<pool_name>/v1/models`）。`<pool_name>` 自动归一至 `fabric-<pool_name>`；无视客户端请求体写死的 `model` 名强制进该池选路并改写上游目标模型名，`requests.db` 保留原请求模型名与 `pool_summary`。

---

### 2.2 双向协议全桥、`/v1/responses` 与双凭据体系（`translate.py` + `oauth.py`）

1. **`translate.py` 星型双向转换**：
   - **原生直通短路**：入站协议与目标上游原生支持协议匹配时原样字节直通（仅在别名/池路由需替换 `model` 时做最小改写）。
   - **`OpenAI Chat → Anthropic /v1/messages` 反向桥**：
     - 请求：首段 `system`/`developer` 合入顶层 `system`；`user`/`assistant`/`tool` 转换并合并相邻同角色块以满足 Anthropic 严格交替约束（`tool` 结果聚合为 `user` 消息内 `tool_result` 块）；`tools` 转 `input_schema`；`tool_choice` 与 `reasoning_effort → thinking.budget_tokens` 映射；缺省 `max_tokens` 安全兜底。
     - 响应与 SSE：Anthropic `thinking`/`text`/`tool_use` 与 `stop_reason` 双向转回 OpenAI `choices[0].message` 与 `chat.completion.chunk` SSE 流 + `usage` 三桶恒等映射。
   - **`POST /v1/responses` 无状态入站适配**：
     - 状态门禁：含非空 `previous_response_id` 且目标未声明 `responses_native: true` 时显式返回 `400 unsupported_stateful_response`。
     - 协议映射：`instructions` + `input` items（`message` / `function_call` / `function_call_output` / `input_image`）与扁平 function tools 双向映射至内部调用与 `response.created` → `response.output_item.*` → `response.completed` 标准 SSE 事件流，统一接入 `SseUsageScanner` 记账。
   - **官方 SDK 测试门禁**：在 `tests/test_official_sdk_compat.py` 使用 `openai.OpenAI`（`chat.completions` + `responses`）与 `anthropic.Anthropic`（`messages`）官方客户端跑跨协议流式/工具调用/Thinking 回归。

2. **对等模型源视图与 `<source>/<model>` 寻址**：
   - 聚合 `engines`、`profiles∘bindings`、`cloud` 构建统一目录与池候选源（`profiles` 纳入 `/admin/pools/catalog`、`select_pool` 与 `_pool_forward_once`）。
   - 解除跨源同名物理模型写禁（仅保留 `fabric-` 前缀写禁与单源内唯一）：`model` 含 `<source>/<model>`（含 `local/<model>`）时精确命中指定源；裸名按「本地就绪引擎 > 显式 `default_route: true` 远程源 > 字典序首个启用源」确定性解析。

3. **双凭据层与 OpenAI Codex OAuth 账号池（`oauth.py`）**：
   - 凭据存储于 `secrets/oauth/<account_id>.json`（`0600`，不出管理 GET 明文，全量注册进出站错误脱敏集）。
   - 实现官方 Codex CLI 公开的 OAuth 2.0 PKCE 授权流、进程内单飞刷新锁（距过期 `<120s` 单线程刷新并原子落盘 `refresh_token`）及多账号池化（优先选未冷却且 5h/周配额余量最高的账号，遇 `429` 按重置窗口自动冷却切号）。

---

### 2.3 云端 Provider「用量与余量」三层采集（`quota.py` + `requestlog.py`）

1. **第一层：声明式余额/配额探针（`GET /admin/quota` / `POST /admin/quota/refresh`）**：
   - `cloud_presets.json` 支持纯数据 `quota_probe` 声明（请求路径 + 受限点号字段路径映射 `total/used/remaining/currency`，**零动态代码执行**）+ Codex OAuth 原生 5h/周配额窗口查询，带 60s TTL 缓存。
2. **第二层：响应头实时配额被动捕获**：
   - 转发层零额外请求提取 `anthropic-ratelimit-*` 与 `x-ratelimit-*` 剩余配额及重置时间，写入内存 `QuotaHeaderStore`。
3. **第三层：本地持久化 Provider 账本（`requestlog.py` schema v6）**：
   - `requests.db` 顺序迁移至 `v6`（启动前走既有 `upgrade.py` 整代备份），新增 `provider` 归属列与 `GET /api/metrics/providers?window=24h|7d|30d` 聚合（请求数、Token 入/缓存/出、429 计数），支持可选本地参考额度警戒线。

---

### 2.4 双硬件自适应本地推理引擎增量（在块 5 `5a/5b` 之上衔接）

1. **`device.py` 双硬件画像与 Mac 宿主恢复**：
   - `darwin-arm64` 与 `linux-x64` 均置 `capabilities.engine_domain = True`（修复全新 Mac 上引擎/能力包/向导被折叠为「本机未启用」的问题）；
   - **`AppleSiliconAdapter`（`darwin-arm64`）**：`sysctl` + `vm_stat` 读取芯片型号、统一内存总量/已用压力及扣除 `system_reserved_memory_mb` 后的推理可用预算；
   - **`NvidiaCudaAdapter`（`linux-x64`）**：`nvidia-smi` 读取型号、VRAM 已用/总量、利用率与 `external_hint`。
2. **与块 5 `5a/5b` 的补充衔接**：
   - 补齐 `engines.py` `switch()` 对 `OSError`（如可执行文件缺失）的捕获回滚；
   - 在块 5 `5a` 钉死 `probe_health` 三态后，于 O3 将 `pools.py` `build_runtime_view` 升级为 `owned and health == "healthy"`（加载权重 `starting` 期间不误吸池流量，自动切云端备用）；以 #91 的 `excluded A-2` 落账为前置，验证非默认健康端点也能进入 healthy 后再启用联动；
   - `packs_catalog.json` 增加 `platforms` 与内存预算字段，`/admin/packs/catalog` 按当前宿主平台过滤或标注兼容性；引擎可选支持 `idle_timeout_s` 空闲自动 `sleep/stop` 归还显存/内存。

---

### 2.5 控制台 UI 人性化重塑：五区工作台与主题贯通（`packages/console` + `packages/atlasfabric`）

1. **设计系统贯通**：
   - `console/src/main.tsx` 引入 `@atlaswork/ui-kit` 的 `tokens.css` 并绑定全局 `body` 背景/字体令牌；清扫 `shell.css` 全部裸浅色十六进制色值，主内容区放宽至 `var(--main-max)`（`1280px`），侧栏底部提供 **暗色（暖炭黑）/ 亮色（暖瓷白）主题切换**；补齐 `.af-input` / `.af-select` / `.af-switch` / `.af-drawer` 基础控件样式。
2. **12 页收敛为 5 个用户任务工作台**（旧 Hash 路由自动跳转兼容，旧 IF 岛 `*Panel.tsx` 暂留不删）：
   - **① 总览（`#/status`）**：平台自适应硬件遥测条（Apple Silicon 统一内存条 / NVIDIA VRAM 条 + 一键释放显存）+ 一键接入 Agent 配置复制卡（Claude Code / Codex CLI / OpenAI SDK）+ 近 1h 健康态势。
   - **② 模型池总控（`#/pools`）**：**高密度总控切换台（Switchboard Matrix）**——同屏展示 15–20 个池、实时接流落点与降级高亮、**行内下拉框 1 次点击切换 `#1` 主力模型**、`+ 新建/克隆模型池`（人话混合策略自动映射 `allow_cross_location`）、右侧抽屉精调回退序与双协议模拟。
   - **③ 模型与接入源（`#/models`）**：本地引擎（就地启停/休眠 + 平台专属能力包/容器部署入口）与云端/远程源（预设发现、`API Key`、Codex `OAuth` 登录、自定义 URL 统一入口）对等并列，合并原「模型 / 云端 / 路由 / 能力包 / 向导」。
   - **④ 用量与观测（`#/usage`）**：置顶**「云端余量与配额」卡片矩阵** + 请求日志（点击池请求展开 `pool_summary` 回退时间线）+ 模型分位指标与异常过滤。
   - **⑤ 设置与安全（`#/settings`）**：合并原配置页与安全页重复的密钥管理 + `/v1/models` 分组下拉三协议免摩擦试验台 + 默认折叠的「高级运维与诊断」区（收纳 `revision`、`.integrity.json`、IF 导入、`reconcile/reset`）。

---

## 3. 单活跃实现线分块排期（衔接在途 PR #91 `0.1.17` 与块 5 `5b`，自 `0.1.18+` 顺序推进）

> **与在途 PR #91（`0.1.17` 冻结夯实）的去重对齐**：PR #91 已纳入 `A-ENG2`（就绪门升级 HTTP `healthy`）、`A-B2`（`remaining` 传输超时传导与 idle 解耦）、`A-B5`（池 `400 incompatible` 接线）及 `A10`（前端测试隔离复位）。下述 `O1–O5` 在 PR #91 合入后仅承接**净增量能力**，不重复开发 PR #91 已覆盖项。

为与在途 PR #91（`0.1.17`）及挂起的 **块 5 `5b`** 零撞线推进，建议按以下单线顺序由 `vince-pc` 自 `0.1.18+` 逐块认领（用户可按实际优先级调整块序）：

1. **先行合入在途 PR #91（`0.1.17` 冻结夯实）并按需收完块 5 `5b`**（按 [2026-12-09-block5-local-delivery/progress.md](../sdd/2026-12-09-block5-local-delivery/progress.md) 落地 Docker 发射器与首版真实 catalog，或将 `5b` 与块 `O3` 双硬件工作台同块合并）；
2. **块 O1 `feat/httpx-and-pool-hardening`**：纯 Python `httpx` 连接池 + 四段超时 + `pools.py` `404` 目标级隔离与连续失败短熔断 + `/pool/<name>/v1/...` 同端口路径入口 + `profiles` 进池与 `<source>/<model>` 寻址；
3. **块 O2 `feat/protocol-full-bridge`**：`OpenAI → Anthropic` 反向桥 + Stateless `/v1/responses` + dev 官方 `openai`/`anthropic` SDK 契约测试集 + `atlasfabric connect` CLI；
4. **块 O3 `feat/dual-hardware-workbench`**：`device.py`（`AppleSiliconAdapter` + `NvidiaCudaAdapter`）+ 修复 Mac `engine_domain=true` + 池 `healthy` 就绪联动 + `switch()` `OSError` 补漏 + 双平台 catalog 过滤与 `idle_timeout_s`（预约 L1/L2 与 Mac M1 真机签收）；
5. **块 O4 `feat/oauth-and-provider-quota`**：`oauth.py`（合规公开 Codex OAuth 账号池 + 单飞刷新）+ `quota.py` 三层余量采集 + `requests.db` v6 Provider 账本；
6. **块 O5 `feat/console-workbench-ux`**：详见正式交互与前端设计稿 [o5-webui-workbench-design.md](./o5-webui-workbench-design.md)——`tokens.css` 双主题全壳贯通 + **6 大四字任务工作台**（网关总览含 7 天趋势、高密度模型池控切换台、专职本地推理参数与双平台能力包、云端接入左右分框 Master-Detail、用量观测三窗切换与池/模型双维独立统计、系统设置密钥合一与试验台）+ `deploy_wizard`/`packs_catalog` 平台感知补漏 + Mac Playwright 四视口 × 双主题终验；
7. **块 O6 `feat/desktop-tray-companion`（独立轻块，不阻塞 O5）**：增加跨双端极简系统状态栏托盘伴侣（不引入 Electron/PyQt 重依赖，保持单包体积克制）：
   - **CLI 入口**：新增 `atlasfabric open`（默认浏览器打开控制台）、`atlasfabric tray`（独立启动状态栏小图标）与 `atlasfabric start --tray`；
   - **macOS (`darwin-arm64`)**：轻量原生 Swift `AppKit.NSStatusBar` 单文件助手（< 200KB，支持模板图标自适应深/浅菜单栏）；
   - **Linux (`linux-x64`)**：走桌面标准 D-Bus `StatusNotifierItem` (SNI) / AppIndicator3 协议；在无图形界面或 SSH 终端（无 `DISPLAY`/`WAYLAND_DISPLAY`）环境下自动安全跳过，绝不阻塞网关启动；
   - **托盘菜单能力**：实时状态指示（运行中 / 池降级 / 已停止，轮询 `/api/status` 与 `/admin/pools/status`）、一键打开 WebUI、复制 API 基址（`http://127.0.0.1:9200/v1`）、网关启动/停止/重启，以及「退出托盘（不杀网关）」。

---

## 4. 进入实现的最小记录（[migration-review.md](./migration-review.md) §2）

`设计状态：定稿（用户 2026-12-09 确认 D1–D7）｜基线：origin/main e4987a3（v0.1.16）｜保留项：单端口 :9200、单 tarball 确定性 SHA256（禁原生二进制 wheel）、既有 JSON 配置域向后兼容与 upgrade.py 整代备份回滚、引擎/容器自有账本零越权红线、不修改宿主外部配置文件、旧 IF 岛文件暂留｜必验平台与隔离方式：双端（Ubuntu x64 + macOS arm64）隔离 HOME/root e2e + dev 官方 SDK 契约门禁 + Playwright 四视口双主题 + 预约真机（Linux NVIDIA L1/L2 与 Mac Metal M1）｜回退动作：按块独立 patch 版本回退 + v6 数据库启动前整代备份恢复｜负责端：vince-pc 主导实现，Mac 负责 docs PR 落盘、fabric-reviewer 评审、Playwright 门禁与 Apple Silicon 真机验证`

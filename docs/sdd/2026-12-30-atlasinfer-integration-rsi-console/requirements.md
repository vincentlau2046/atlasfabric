# AtlasInfer `0.2.x`（候选 `v0.2.26`）对接、标准 `:8081` RSI 控制面与推理部署/监控界面需求提案

> **文档状态**：纯文档需求提案（docs-only，供整体层 `altasfabric-review` 与跨端交接面 `fabric-main` 评审）。本提案仅提供需求与候选输入，**不批准实现、不裁定 P2 默认模型/范围、不放行真机或发布**。
>
> **AtlasFabric 基线**：`origin/main@3a76c98`（`v0.1.70`，PR #256 P1 Linux 优先与收口 PR #260 已合入并发布；按 2026-12-31 用户裁决无 `0.3.0` 版本线，PR #257 已关闭归档，统一沿 AtlasInfer `0.2.x` patch 线持续迭代）。本 PR 零代码改动、零版本位变更、不触碰 `packages/**` / `scripts/**` / `af-native-api-contract.md`。
>
> **AtlasInfer 候选参考基线**：`AtlasInfer v0.2.26`（引擎侧回执提交 [`b9d690ddc`](https://github.com/vincentlau2046/AtlasInfer/tree/v0.2.26) / `0015d7881` + `4aa6fbbef`，候选离线 OCI 镜像 `atlasinfer:0.2.26-sm120a`，配套机器契约见 [interface-contract.md](./interface-contract.md)）。**所有引擎侧性能、验收与闭环声明均标为「AtlasInfer 侧回执 / 待 AF 独立核验」，不构成 AF 侧签收。**
>
> **P4 只读窗口与表外写面硬隔离声明**：
> - **`#249` 首期 P4（原预排只读窗口）严格限定为既定 9 字段只读白名单**（`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`），**不因本提案扩大 P4 采集范围或新增任何写操作**。
> - 本提案中除既定 P2/P3/P4 范围外的新增 `GET` 读面（`/v1/rsi/status`、`/v1/rsi/workload-profile`、`/debug/*`、40 项 `/metrics` 全量面板）、**全部 `PUT`/`PATCH`/`POST` 写面**（热参写入、窗口重置、RSI 策略/审批/触发/回滚/NVMe 标定、Class B 维护窗重启、RSI 守护伴随启停）均属**表外远期候选（Phase 2/3）**，须经独立设计、安全/权限/故障与双端评审并明确排期后方可实施。

---

## 1. 背景、口径对齐与边界裁决

### 1.1 AtlasInfer `0.2.x` 演进摘要（AtlasInfer 侧回执，待 AF 独立核验）

根据 AtlasInfer 仓库发布记录与回执（`v0.2.22`–`v0.2.26`，提交 `b9d690ddc`，单卡 RTX 5090 D 32 GB 环境声明，**尚未经 AF 独立复测签收**）：

1. **候选统一离线镜像与版本注入（`v0.2.22`–`v0.2.26`）**：
   - 候选镜像 `atlasinfer:0.2.26-sm120a`（本地 ID `sha256:a6394e33e37899c27b9798b46a4280e2119618615767726b4472bed46755243d`，归档声明 `559.4 MiB`）；AF 侧已静态检查镜像 `ORIGIN.json`（`version: "0.2.26"`, `cuda_arch: "120a"`）与 `atlasinfer-serve --version`（`0.2.26+0015d7881`），其余 `/healthz`、`X-NInfer-Version` 与 `/v1/status.build_version` 待 AF P2 真机独立核验。
   - 上游报告两款单卡 RTX 5090 / 5090 D 32 GB 候选模型：**Meta Muse Glimmer 1.5 30B NVFP4**（单文件 v4，17.98 GiB，无外置 PLE；上游宣称 EvalPlus HumanEval+ `92.68%` / MBPP+ `76.19%` / BFCL v3 `92.10%`）与 **Qwen4-35B-A3B NVFP4**（v3 + 38.15 GiB 外置 PLE 表）。上述模型与默认选型均作为 **P2 候选输入**，具体默认推荐待 P2 增量复核与 L01 实机验收定案。
   - **硬件认证边界**：仅面向 **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）** 候选验证；其他卡代际、多卡与 Windows 均不宣称支持。
2. **容器只读基线与令牌威胁边界**：
   - 候选容器运行形态含 `--read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop=ALL`、`--disk-kv-gib 32`。
   - **令牌安全威胁边界（P2 独立安全设计前置）**：镜像入口 `/usr/local/bin/atlasinfer-entrypoint` 虽支持读取环境变量 `ATLASINFER_ADMIN_TOKEN` / `ATLASINFER_API_KEY` 经进程替换写入临时 `--config`，但**`docker run -e` 仍会将明文令牌暴露在 Docker 守护进程元数据（`docker inspect Config.Env`）及宿主 `docker` 调用参数中**，因此**不满足零明文泄漏要求**。AF 已核实 `atlasinfer-serve` 原生支持 `--config FILE`（INI/平铺 JSON）；P2 须完成独立安全设计并在真机验证基于受控只读秘钥文件（例如宿主 `0600` 文件只读挂载 `--config` 或更强隔离通道）的无环境变量令牌传递方案，不在本文档提案中将未验证机制视为定案。
   - 引擎侧另声明 15 分钟耐力烤机、满盘/坏块自愈、取消回收（`83–120 ms`）及 `22/22` 指标匹配（均为 AtlasInfer 侧回执，待 AF 独立核验）。
3. **RSI 架构分工（远期 Phase 2/3 候选输入）**：
   - 引擎侧回执声明 `v0.2.25`–`v0.2.26` 已内置 11 项无锁 Class A 热参（`/admin/runtime-knobs`）、零 Prompt 负载画像（`/v1/rsi/workload-profile`）、鉴权探针（`X-Atlas-Rsi-Probe: 1`）、前台抢占（`/v1/rsi/preempt-watch`，上游声明 5090 D `2.93–4.83 ms`）及经 `/cache/rsi/control.sock` 桥接至 `:8081` 的 `/v1/rsi/*` 端点。
   - 若经 AF 独立核验成立，远期 Phase 2/3 控制台只需作为瘦 HTTP 消费端对接 `:8081`，无需在 AtlasFabric 重复实现搜索器或拼接 CLI 子进程；但所有表外读/写端点均不进入 P4。

### 1.2 与现有 SDD / PR 的口径对齐

| 对齐项 | 现状引用 | 本提案定位（不越权修改既定裁决） |
| --- | --- | --- |
| AtlasInfer 版本线 | `#249` 引用 `v0.2.9`；`#257`（`0.3.0`）已按用户裁决关闭 | 沿 `0.2.x` patch 线以 **`v0.2.26`** 作为 P2 候选输入（最终固定摘要与版本以 L01 登记及 P2 增量复核为准）。 |
| 双平台模型差异 | `#258` 裁决 Mac 默认约 4B SOTA 聊天模型，Linux 采用所选 AtlasInfer 默认模型 | 严格遵守 `#258`；`muse-glimmer-1.5-30b-nvfp4` 与 `qwen4-35b-a3b-nvfp4` 仅为 Linux 侧**候选模型输入**，本提案不直接裁定 P2 默认模型，禁止自动下载或静默覆盖现有服务。 |
| 实施分期与闸门 | `#253` 预排 P1–P4；`#258` 规定 P1 发版后需完成 P2 增量复核、双端资产登记与独立安全设计 | **严格遵守既有闸门**：P1（`0.1.70`）已发布；P2 须在双端资产登记（M01/L01）、令牌安全设计与增量复核闭环后开工；**P4 仅保留既定 9 字段只读白名单**；表中标为 `Phase 2/3（表外候选）` 的监控扩展与 RSI 写面须独立立项排期。 |
| 控制台信息架构 | `o5-webui-workbench-design.md` 固定 6 个四字工作台 | **不新增第 7 个顶级侧栏入口**；所有本地推理界面均收口到 **`#/local`**。Mac 无符合条件的 Linux AtlasInfer 实例时隐藏专属面板。 |

### 1.3 双仓候选职责边界

| 职责域 | AtlasInfer（引擎容器 + 候选 RSI 守护） | AtlasFabric（网关与 `#/local` 控制台） |
| --- | --- | --- |
| 容器与宿主资源仲裁 | 单实例只读根容器、24 GiB Cgroup 约束、异步落盘与自愈 | `device.py` 宿主硬件探测、P1 `host_leases.py` 跨根锁与 GPU 租约、容器标签归属/运行代、`-t 90` 优雅停机、P2 安全令牌传递 |
| 协议入口与路由 | `:8080` OpenAI `/v1/chat/completions` + Anthropic `/v1/messages` + 取消端点 | 统一代理入口（`:9200`）、API Key 鉴权、模型池调度与零出站兜底、协议透传与剥离外部伪造 `X-Atlas-*` 头 |
| 监控与诊断 | `:8081` 只读状态与遥测源 | **P4**：严格 9 字段只读白名单投影（失联绝不污染路由健康）；**Phase 2/3 表外候选**：四面板全量遥测与窗口重置 |
| RSI 控制面（**Phase 2/3 表外候选**） | 引擎侧热参、探针、抢占、看门狗及 `:8081/v1/rsi/*` 桥接 | **不入 P4**；远期经独立安全与架构评审后，作为瘦 HTTP 消费端对接审批/策略界面，Class B 重启交由 P1 `host_leases.py` 编排 |

---

## 2. 需求总览与分期隔离矩阵

> **阶段硬约束**：`P2` / `P3` / `P4` 对应 `#249` 首期范围（仍须各自增量设计与验收签收）；所有标为 **`Phase 2/3（表外候选）`** 的项**不得混入 P2/P4 范围或验收**。

| 需求 ID | 所属域 | 需求摘要 | 目标阶段 | 隔离边界与验收前置 |
| --- | --- | --- | --- | --- |
| **REQ-AI-INT-01** | 对接与协议 | AtlasInfer `0.2.x`（候选 `v0.2.26`）离线 OCI 镜像双核验与候选模型制品注册 | P2 候选输入 | 校验本地镜像 ID + `ORIGIN.json` + `/healthz` + 制品 SHA-256；缺失或漂移拒绝发射 |
| **REQ-AI-INT-02** | 对接与协议 | 数据口/管理口双回环分离、加载/就绪分层门禁、独立安全令牌传递 | P2 候选输入 | 双异回环端口；**令牌传递须先通过 P2 独立安全设计（禁 `-e` 明文暴露）**；`/readyz` + `/v1/models` 判路由资格 |
| **REQ-AI-INT-03** | 对接与协议 | OpenAI & Anthropic 扩展字段透传、无密钥/Bearer/`x-api-key` 兼容与伪造头剥离 | P2 / P3（含 #21/G4） | 透传扩展字段与取消信号；修复 #21 鉴权头；转发前剥离外部伪造 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` |
| **REQ-AI-INT-04** | 对接与协议 | 模型驻留三态（`L0_ACTIVE` / `L1_SLEEP` / `L2_UNLOADED`）与 `-t 90` 优雅停机 | P2 候选输入 | 识别 `effective_level=2` 与 `409 model_busy`；未证实退出前保留 P1 租约 |
| **REQ-AI-DEP-01** | 部署管理 | Linux Blackwell 前置预检（复用 `device.py` 与 L01 兼容台账） | P2 候选输入 | 缺项逐项明示原因，同盘 PLE 给出建议提示；不替代 L01 实机台账 |
| **REQ-AI-DEP-02** | 部署管理 | 候选模型档位预设与只读根容器参数模板（**不含 RSI 守护伴随启停**） | P2 候选输入 | 固化 `--read-only --cap-drop=ALL`、`--disk-kv-gib 32`；RSI 守护开关剥离至 Phase 3 表外候选 |
| **REQ-AI-DEP-03** | 部署管理 | 主机缓存配置、目录隔离与只读模型挂载约束 | P2 候选输入 | 模型目录 `:ro`、缓存目录独立可写 `0700` 且不嵌套 |
| **REQ-AI-DEP-04** | 部署管理 | 受管配置 CAS 编辑、声明≠运行提示与安全重启/销毁闭环 | P2 候选输入 | 拓扑修改标「需重启生效」；销毁/停机走 P1 归属与回收闭环（**不含热参直写**） |
| **REQ-AI-OBS-01** | 监控界面 | **P4 既定只读 9 字段白名单诊断投影（对齐 `#249` L04）** | **P4（既定范围）** | **仅读 `:admin/v1/status` 映射既定 9 字段**；无重定向、超时 ≤2s、响应 ≤256 KiB、运行代校验、不写路由健康 |
| **REQ-AI-OBS-02** | 监控界面 | 四大运行监控面板（计算/KV、Cgroup 内存、存储 I/O、Agent 加速与负载画像） | **Phase 2/3（表外候选）** | 新增 `/metrics`、`/debug/*`、`/v1/rsi/workload-profile` 采集；独立评审排期，**不入 P4** |
| **REQ-AI-OBS-03** | 监控界面 | 运行期告警分级、观测窗口重置（`POST /admin/metrics/reset`）与排障包指引 | **Phase 2/3（表外候选）** | 含管理写操作，须独立权限与安全评审，**不入 P4** |
| **REQ-AI-OBS-04** | 监控界面 | `#/status` 与 `#/usage` 跨工作台联动 | **Phase 2/3（表外候选）** | 独立排期，**不入 P4** |
| **REQ-AI-RSI-01** | RSI 控制面 | 新增只读采集 `/v1/rsi/status`（`DETACHED`/`attached`）与 `/v1/rsi/workload-profile` | **Phase 2/3（表外候选）** | 属表外新增读面，**不入 P4**；须独立设计及契约登记 |
| **REQ-AI-RSI-02** | RSI 控制面 | 闲时策略写面（`GET/PUT /v1/rsi/policy`）与 RSI 守护启停伴随 | **Phase 3（表外候选）** | 写面 + 宿主机守护控制，须独立安全/权限/故障评审 |
| **REQ-AI-RSI-03** | RSI 控制面 | Class A 热参写面（`PATCH/POST /admin/runtime-knobs*`）、NVMe 标定与手动触发 | **Phase 3（表外候选）** | 写面 + 磁盘探针，须独立安全/故障评审 |
| **REQ-AI-RSI-04** | RSI 控制面 | 提案审批/拒绝/回滚、24h 灰度状态展示与 Class B 维护窗重启交接 | **Phase 3（表外候选）** | 写面 + 维护窗重启联动 `host_leases.py`，须独立评审 |
| **REQ-AI-RSI-05** | RSI 控制面 | 不可变审计账本时间线（`GET /v1/rsi/ledger`） | **Phase 3（表外候选）** | 表外新增读面，随审批控制面独立排期 |
| **REQ-AI-UI-01** | 控制台交互 | `#/local` 本地推理工作台演进蓝图（远期目标示意） | P2→Phase 3 分期 | P2/P4 仅实现对应既定切片，远期按钮/页签不得作为 P4 验收或开工依据 |

---

## 3. 详细需求规格

### 3.1 域 A：AtlasInfer ↔ AtlasFabric 对接与协议契约（P2/P3 候选输入）

#### `REQ-AI-INT-01`：离线 OCI 镜像核验与候选模型制品注册
1. 强制使用本地已加载 OCI 镜像 ID（`sha256:...`）与 `--pull=never`，禁止隐式联网拉取；启动后由 AF 独立核验 `ORIGIN.json`、`/healthz` 版本串与 `/v1/status.build_version` 一致。
2. 支持两类本地制品只读登记（禁止复制或自动下载）：
   - **单文件 v4 候选**：如 `muse-glimmer-1.5-30b-nvfp4`（17.98 GiB）；
   - **双文件 v3 + 外置 PLE 候选**：如 `qwen4-35b-a3b-nvfp4`（主权重 + 38.15 GiB PLE 表）。
3. 发射前执行可读性、格式与 SHA-256 核验；缺失或漂移硬阻断发射。

#### `REQ-AI-INT-02`：双回环端口分离、独立令牌安全传递与分层就绪门禁
1. 强制绑定两个互异回环端口（`-p 127.0.0.1:<data>:8080 -p 127.0.0.1:<admin>:8081`）；路由表仅登记数据口，严禁管理口入池。
2. **管理令牌传递安全前置（P2 独立安全设计）**：
   - **威胁边界**：任何经 `docker run -e ATLASINFER_ADMIN_TOKEN=...` 或命令行 `--admin-token ...` 传递的令牌，都会暴露在 Docker 守护进程 `Config.Env` / `Config.Cmd` 或宿主进程参数（`ps` / `/proc/*/cmdline`）中，本提案**不承认 `-e` 为零明文泄漏方案**。
   - **P2 设计要求**：在 P2 实施前另出独立安全设计并在真实镜像验证无环境变量、无命令行明文的凭据传递机制（候选方向：AF 在受控凭据目录生成 `0600` 配置文件并只读挂载进容器，经 `atlasinfer-serve --config <ro-file>` 读取，确保 `docker inspect` 的 `Config.Cmd` 与 `Config.Env` 以及宿主 `ps` 均无令牌明文；具体机制以 P2 安全评审与实测为准）。
3. **分层就绪**：数据面路由资格严格由 `GET :data/readyz == 200`（`state == "L0_ACTIVE"`）+ `GET :data/v1/models` 包含目标 `model_id` 决定；管理口 `:admin` 失联仅降级诊断，不得反向熔断路由。

#### `REQ-AI-INT-03`：Coding Agent 双协议透传、鉴权修复与伪造头剥离
1. **OpenAI（`POST /v1/chat/completions`）**：透传 `tools`、`tool_choice`、`parallel_tool_calls`、`chat_template_kwargs`、`stream_options`、`response_format`、`x_atlas_final_turn`，保留 `reasoning_content`、`tool_calls`、`usage.prompt_tokens_details.cached_tokens` 及扩展指标。
2. **Anthropic（`POST /v1/messages`）**：透传 `tools`、`tool_choice`、`thinking`（`enabled` 时校验 `budget_tokens >= 1024`）、`x_atlas_final_turn`，保持 SSE 块序与 `usage.cache_read_input_tokens`。
3. **上游鉴权与无密钥兼容（关联 Issue #21 / G4）**：上游鉴权方案支持可配置（`x-api-key` / `bearer` / 无密钥），指向本地无密钥引擎时不得发送伪造 `x-api-key` 占位头；透传客户端取消信号至 `POST /v1/requests/:id/cancel`（待 AF 实测核验）。
4. **安全隔离红线**：网关代理转发外部用户流量至本地推理端口前，**必须剥离外部客户端传入的 `X-Atlas-Rsi-Probe` 与 `X-Atlas-Admin-Token` 请求头**，防止外部请求绕过统计或伪造管理/探针身份。

#### `REQ-AI-INT-04`：三态驻留与安全优雅停机
1. 停机强制 `--stop-timeout 90` / `docker stop -t 90`，未证实容器退出前保留 P1 宿主租约与运行账。
2. 休眠/唤醒/卸载/清缓存（`:8081/admin/{model/{sleep,wake,unload},cache/evict}`）属管理写接口，须在 P2 令牌安全设计通过后接入，正确处理 `effective_level=2` 与 `409 model_busy`。

---

### 3.2 域 B：推理部署管理需求（P2 候选输入）

#### `REQ-AI-DEP-01`：Linux Blackwell 前置自检
1. 硬前置（红灯阻断）：Linux `x86_64`、Docker Engine + NVIDIA Container Toolkit、单卡 Blackwell `sm_120a`（32 GB 显存）、Cgroup v2、P1 GPU 独占租约空闲、本地 OCI 镜像 ID 与制品 SHA-256 校验通过、双回环端口空闲。
2. 建议提示（黄灯）：宿主机 `memlock` 上限、外置 PLE 模型与 `/cache` 同盘 NVMe 竞争提示。

#### `REQ-AI-DEP-02`：候选预设与安全容器基线
- 预设结构支持候选档位（具体默认模型与档位清单在 P2 增量设计确定），强制固化只读安全基线：`--read-only --tmpfs /tmp:rw,nosuid,nodev,size=256m --cap-drop=ALL`、`--disk-kv-gib 32`、`--host-weight-policy evict`、`--memory=24g --memory-swap=24g`、`--ulimit memlock=-1:-1`、`--health-cmd="curl -fsS http://127.0.0.1:8080/readyz"`。
- **RSI Sidecar 伴随开关不进入 P2**：守护进程启停属于 Phase 3 表外候选，需独立安全与运维设计。

#### `REQ-AI-DEP-03` & `REQ-AI-DEP-04`：目录隔离、配置 CAS 与重启闭环
- 模型目录 `:ro`、缓存目录独立可写 `0700` 且互不嵌套。
- P2 受管配置变更走 CAS 保存并标「配置已更新 · 需重启生效」，经优雅排空 + `-t 90` + P1 事务重启生效。Class A 热参直写属于 Phase 3 表外候选，不混入 P2。

---

### 3.3 域 C：运行监控与可观测界面需求

#### `REQ-AI-OBS-01`（**P4 既定只读范围**）
- 严格对齐 `#249` 方案 §3 P4：仅以登记实例 ID 和运行代只读访问固定回环管理口 `/v1/status`，无重定向、超时 ≤ 2s、响应体 ≤ 256 KiB，仅投影既定 **9 字段白名单**（`deployment_id`、`runtime_generation`、`observed_at`、`collection_state`、`reason_code`、`engine_version`、`runtime_state`、`served_model`、`queue_depth`），未核实字段标未知，不透传原始配置/凭据/路径，失联不写入路由健康账本。

#### `REQ-AI-OBS-02` / `03` / `04`（**Phase 2/3 表外候选，不入 P4**）
- 四大专业运行监控面板（计算与 KV / Cgroup v2 内存 / 存储 I/O 与自愈 / Agent 加速与负载画像）、健康告警分级、观测窗口重置写操作（`POST /admin/metrics/reset`）、脱敏排障包引导以及 `#/status` / `#/usage` 跨工作台联动，均作为 **Phase 2/3 表外候选需求**，在 P4 验收后独立评审排期。

---

### 3.4 域 D：标准 `:8081` RSI 控制面需求（**全部为 Phase 2/3 表外候选，不入 P4**）

> **边界重申**：本节全部 5 项（`REQ-AI-RSI-01`–`05`）均在 `#249` 首期 P4 既定 9 字段只读白名单之外，仅作远期架构对齐储备，**不构成 P4 范围扩张、验收项或实施授权**。

- **`REQ-AI-RSI-01`（Phase 2/3 读面候选）**：扩展读取 `:admin/v1/rsi/status`（兼容 `DETACHED`/`attached`）与 `/v1/rsi/workload-profile`。
- **`REQ-AI-RSI-02`（Phase 3 写面候选）**：`GET/PUT /v1/rsi/policy` 自治策略治理（`off`/`observe_only`/`propose_and_approve`/`auto_hot_only`、闲时窗与目标）及宿主机 RSI 守护进程伴随启停。
- **`REQ-AI-RSI-03`（Phase 3 写面候选）**：`GET/PATCH/POST /admin/runtime-knobs*` 11 项 Class A 热参读写、`POST /v1/rsi/calibrate-nvme` 磁盘标定与 `POST /v1/rsi/trigger` 可抢占演练。
- **`REQ-AI-RSI-04`（Phase 3 写面候选）**：`/v1/rsi/proposals*` 提案审批/拒绝/回滚、24h 灰度看门狗状态展示，及 `requires_restart: true` 的 Class B 提案交由 P1 `host_leases.py` 维护窗重启。
- **`REQ-AI-RSI-05`（Phase 3 读面候选）**：`GET /v1/rsi/ledger` 不可变审计账本时间线。

---

### 3.5 域 E：控制台演进示意（远期目标，非 P4 授权）

> **示意边界**：下方布局展示了从 P2 → P4 → Phase 3 演进后的远期目标形态。标有 `[Phase 2/3 表外候选]` 的页签与写操作按钮**不属于 P2/P4 交付或验收项**，未经独立评审与排期不得实施。

```text
#/local（本地推理工作台，Master-Detail）
├── 顶部：宿主硬件能力态势条（Linux 单卡 Blackwell / Mac 统一内存与 llama.cpp）
├── 左栏：本机受管与存量引擎实例列表
│   ├── [+ 新建本地推理部署] → 右侧抽屉（P2：平台预检 → 候选模型 SHA-256 校验 → 预设 → 创建）
│   └── 实例行：名称 / 模型 ID / 端口 / 驻留态 / 健康灯 / 「需重启」徽标（提案角标属 Phase 3 表外）
└── 右栏：选中 AtlasInfer 实例详情
    ├── [页签 1：概览与生命周期]（P2 既定范围）
    │   ├── 动作栏：[启动] [优雅停止(-t 90)] [重启生效]（休眠/唤醒/清缓存与热参快览视令牌安全设计与分期另定）
    │   ├── 身份与制品卡：OCI ID / 版本 / 制品 SHA-256 / 只读根与安全凭据状态 / 运行代 / 宿主租约
    │   └── 结构化配置表单（CAS 保存，需重启生效）
    ├── [页签 2：只读诊断（P4）→ 运行监控（Phase 2/3 表外候选）]
    │   ├── P4 既定：严格 9 字段只读白名单诊断卡片（无写操作、失联不污染路由）
    │   └── [Phase 2/3 表外候选]：四面板全量遥测 + [重置观测窗口] 写操作
    └── [页签 3：RSI 自优化与审批]（全部为 Phase 2/3 表外候选，不入 P4）
        └── [Phase 2/3 表外候选]：挂载态 / 策略写面 / NVMe 标定 / 提案审批与回滚 / 审计账本
```

---

## 4. 跨仓契约对齐缺口状态（严格区分上游回执与 AF 核验）

| # | 缺口位置 | 引擎侧回执状态 | AF 侧独立核验状态 |
| --- | --- | --- | --- |
| **G1** | `AtlasInfer` `/debug/config` & 热参白名单 | AtlasInfer 侧回执称 `v0.2.22`/`v0.2.25` 已改（提交 `b9d690ddc`） | **待 AF 独立核验**（P2/Phase 2 实机复测） |
| **G2** | `AtlasInfer` RSI 探针 `/readyz` 与影子基准 | AtlasInfer 侧回执称 `v0.2.22`/`v0.2.26` 已改 | **待 AF 独立核验**（Phase 3 实机复测） |
| **G3** | `AtlasInfer` RSI 存储 I/O 硬回归门禁 | AtlasInfer 侧回执称 `v0.2.22`/`v0.2.26` 已改 | **待 AF 独立核验**（Phase 3 实机复测） |
| **G4** | `AtlasFabric` Anthropic `/v1/messages` 上游鉴权与本地无密钥代理（[#21](https://github.com/vincentlau2046/atlasfabric/issues/21)）及伪造头剥离 | 需 AtlasFabric 侧实施 | **待 AF 实施并双协议联验**（G4 并非唯一待核项，G1–G3/G5 同样待 AF 独立核验） |
| **G5** | `AtlasInfer` `/v1/status` 结构化字段 | AtlasInfer 侧回执称 `v0.2.22`–`v0.2.26` 已输出 | **待 AF 独立核验**（P4 9 字段映射以真机实测为准） |

---

## 5. 非目标与安全/合规红线

1. **本 PR 范围**：纯需求与候选契约文档，不修改 `packages/**`、`scripts/**`、`package.json`、`CHANGELOG.md` 或 `docs/architecture/af-native-api-contract.md`；不批准任何实现开工或真机操作。
2. **绝不自动下载权重或拉取远程镜像**：所有模型制品与离线交付包均由用户就地准备并核验 SHA-256。
3. **令牌安全与防伪造头红线**：禁止将 `-e ATLASINFER_ADMIN_TOKEN=...` 或 `--admin-token ...` 宣称为零明文泄漏；令牌传递须通过 P2 独立安全设计（目标：`docker inspect` 的 `Config.Cmd`/`Config.Env` 与宿主 `ps` 均无明文令牌）；网关代理外部流量前必须剥离 `X-Atlas-Rsi-Probe` / `X-Atlas-Admin-Token` 头。
4. **绝不污染路由健康与脱敏红线**：管理口诊断/RSI 接口失败永不写入路由健康账本；公开仓 fixture 不夹带真实 GPU UUID、密钥或用户路径。
5. **诚实硬件与验证边界**：当前仅作 **单卡 NVIDIA Blackwell（RTX 5090 / RTX 5090 D 32 GB，`sm_120a`，Linux x86_64）** 候选输入；未经 AF 独立验证的性能、兼容与闭环结论均不得表述为 AF 已签收。

---

## 6. 关联文档

- [AtlasInfer `v0.2.26` 候选接口、遥测与 `/v1/rsi/*` 参考契约](./interface-contract.md)
- [本地推理首期实施方案 v0.2.1](../local-inference-phase-one/plan.md)
- [本地推理双端验收清单](../local-inference-phase-one/acceptance.md)
- [本地推理评审与版本预排台账](../local-inference-phase-one/progress.md)
- [Console 六工作台设计与交互规范](../../architecture/o5-webui-workbench-design.md)
